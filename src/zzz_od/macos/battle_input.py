"""Mac 前台战斗的设备移交。场景和识别仍可并行，所有实际按键使用同一个线程。"""

from __future__ import annotations

from concurrent.futures import CancelledError, ThreadPoolExecutor
from threading import Event, RLock, current_thread
from time import monotonic
from typing import TYPE_CHECKING

from one_dragon.base.conditional_operation.atomic_op import interruptible
from one_dragon.base.conditional_operation.operation_executor import OperationExecutor
from zzz_od.macos.input_gate import BattleLease, InputUnavailable, ReleaseUnconfirmed

if TYPE_CHECKING:
    from collections.abc import Callable

    from cv2.typing import MatLike

    from one_dragon.base.conditional_operation.atomic_op import AtomicOp
    from zzz_od.auto_battle.auto_battle_context import AutoBattleContext
    from zzz_od.auto_battle.auto_battle_operator import AutoBattleOperator
    from zzz_od.auto_battle.battle_checks import BattleChecks, Evidence
    from zzz_od.macos.controller import MacButtons
    from zzz_od.macos.input_gate import InputGate
    from zzz_od.macos.window import Viewport


class BattleLane:
    """只有持有当前任务截图的线程能移交。撤销、换帧和设备提交均在输入锁上排序。"""

    def __init__(
        self, buttons: MacButtons, ticket: tuple[int, Viewport, Viewport, float], evidence: Evidence, stamp: float,
    ) -> None:
        self._buttons: MacButtons = buttons
        self._lease: BattleLease = BattleLease(*ticket, evidence.valid)
        self._evidence: Evidence = evidence
        self._stamp: float = stamp
        self._batch: object = object()
        self._closed: bool = False
        self._failure: Exception | None = None
        gate = buttons.gate
        with gate.lock:
            gate.check()
            if (
                gate.worker is not current_thread() or gate.generation != self._lease.generation
                or gate.current is not None or gate.pointer is not None or buttons.has_held_inputs
                or monotonic() >= self._lease.expires or not evidence.valid()
            ):
                raise InputUnavailable('输入仍有持有者或当前帧不允许移交')
            self._pool: ThreadPoolExecutor = ThreadPoolExecutor(1, thread_name_prefix='od_mac_battle')
            self._lease.enabled = evidence.phase != 'other'
            gate.battle = self._lease

    def _bound(self) -> bool:
        gate = self._buttons.gate
        return (
            not self._closed and gate.battle is self._lease and gate.generation == self._lease.generation
            and not (gate.closed or gate.suspended or gate.cleaning or gate.faulted)
        )

    def ready(self) -> bool:
        with self._buttons.gate.lock:
            return (
                self._bound() and self._lease.enabled and self._evidence.valid()
                and monotonic() < self._lease.expires
            )

    def _revoke(self) -> None:
        # 在同一输入锁下先作废旧队列，再排清理。下一次按下不可能排到清理前。
        self._batch = object()
        self._lease.revoke()
        self._pool.submit(self._buttons.release_battle, self._lease)

    def observe(
        self, ticket: tuple[int, Viewport, Viewport, float], evidence: Evidence, stamp: float,
    ) -> bool:
        """更新最近证据，返回是否需要中断旧场景。无普攻的后续帧须重新确认连携。"""
        generation, target, view, expires = ticket
        gate = self._buttons.gate
        with gate.lock:
            if (
                not self._bound() or gate.worker is not current_thread()
                or generation != self._lease.generation or target != self._lease.target
                or expires <= monotonic() or stamp <= self._stamp or not evidence.valid()
            ):
                raise InputUnavailable('战斗代次、窗口或画面已失效') from self._failure
            changed = (
                self._evidence is not evidence or view != self._lease.view
                or monotonic() >= self._lease.expires
                or (evidence.phase == 'other' and self._lease.enabled)
            )
            if changed:
                self._revoke()
            self._evidence, self._stamp = evidence, stamp
            self._lease.valid = evidence.valid
            self._lease.view, self._lease.expires = view, expires
            self._lease.enabled = evidence.phase != 'other'
            return changed

    def confirm_chain(self, stamp: float) -> bool:
        with self._buttons.gate.lock:
            if (
                not self._bound() or self._evidence.phase != 'other' or not self._evidence.valid()
                or stamp != self._stamp or monotonic() >= self._lease.expires
            ):
                return False
            self._lease.enabled = True
            return True

    def disarm(self) -> None:
        with self._buttons.gate.lock:
            if self._bound():
                self._revoke()

    def interrupt(self, command: Event) -> None:
        with self._buttons.gate.lock:
            command.set()
            if not self._closed:
                self._pool.submit(self._buttons.release_battle, self._lease, command)

    def _invoke(self, batch: object, command: Event, work: Callable[[], None]) -> bool:
        gate = self._buttons.gate
        with gate.lock:
            if batch is not self._batch or command.is_set() or not self.ready():
                return False
            lease, evidence = self._lease, self._evidence
            if lease.worker is None:
                lease.worker = current_thread()
            if lease.worker is not current_thread():
                raise InputUnavailable('战斗输入线程已更换')
            lease.command = command
        try:
            with evidence.bind(command), interruptible(command):
                work()
            return not command.is_set()
        except (InputUnavailable, CancelledError) as exc:
            if command.is_set():
                return False
            self._fail(exc)
            return False
        except Exception as exc:
            self._fail(exc)
            raise
        finally:
            with gate.lock:
                lease.command = None

    def _fail(self, error: Exception) -> None:
        with self._buttons.gate.lock:
            self._failure = error
            self._lease.revoke()
        self._buttons.reset_if_current(self._lease.generation)

    def execute(
        self, work: Callable[[], None], command: Event | None = None, batch: object | None = None,
        *, chain_stamp: float | None = None, periodic: bool = False,
    ) -> bool:
        """顺序提交短动作。不得持有场景锁、识别锁或设备锁等候结果。"""
        with self._buttons.gate.lock:
            if not self.ready() or (periodic and self._evidence.phase != 'combat'):
                return False
            if chain_stamp is not None and (chain_stamp != self._stamp or self._evidence.phase != 'other'):
                return False
            future = self._pool.submit(self._invoke, batch or self._batch, command or Event(), work)
        return future.result()

    def executor(self, ops: list[AtomicOp], trigger_time: float) -> OperationExecutor:
        return _BattleExecution(ops, trigger_time, self, self._batch)

    def close(self) -> None:
        """先封闭入口，锁外等待同线程清账。清账不确定时阻止下一场接管。"""
        gate = self._buttons.gate
        with gate.lock:
            if self._closed:
                return
            self._closed = True
            self._lease.revoke()
            drained = self._pool.submit(self._buttons.release_battle, self._lease)
        try:
            drained.result(5)
        except Exception as exc:
            with gate.lock:
                gate.faulted = True
            raise ReleaseUnconfirmed('战斗输入线程尚未完成清理') from exc
        finally:
            self._pool.shutdown(wait=False, cancel_futures=True)
            with gate.lock:
                if gate.battle is self._lease:
                    gate.battle = None


class _BattleExecution(OperationExecutor):
    """沿用场景执行器的启动与完成协议。打断只撤销本串指令，不在其他线程直接松键。"""

    def __init__(self, ops: list[AtomicOp], trigger_time: float, lane: BattleLane, batch: object) -> None:
        super().__init__(ops, trigger_time)
        self._lane: BattleLane = lane
        self._batch: object = batch
        self._cancelled: Event = Event()

    def _run(self) -> bool:
        try:
            for op in self.op_list:
                if self._cancelled.is_set() or not self._lane.execute(op.execute, self._cancelled, self._batch):
                    break
        finally:
            with self._op_lock:
                finished, self.running = self.running, False
        return finished

    def stop(self) -> bool:
        with self._op_lock:
            if not self.running:
                return True
            self.running = False
            self._lane.interrupt(self._cancelled)
            return False


class BattleSession:
    """设备运行代次是恢复依据。异步暂停和恢复通知可能晚到，通知本身不授予输入。"""

    def __init__(self, checks: BattleChecks) -> None:
        self.checks: BattleChecks = checks
        self.lane: BattleLane | None = None
        self._operator: AutoBattleOperator | None = None
        self._gate: InputGate | None = None
        self._run: object | None = None
        self._generation: int = -1
        self._transition: RLock = RLock()

    def accepts_frame(self) -> bool:
        """战斗已请求时，预览和其他线程传来的空图也不能撤销当前任务。"""
        with self._transition:
            return self._gate is None or self._gate.worker is current_thread()

    def start(self, battle: AutoBattleContext, operator: AutoBattleOperator) -> None:
        with self._transition:
            gate = battle.ctx.controller.gate
            with gate.lock:
                # 巡逻的异步恢复通知也会调用启动。只能由任务线程替换已存在的战斗请求。
                if gate.worker is not current_thread():
                    return
            self._retire(battle)
            self._operator = None
            with gate.lock:
                gate.check()
                if gate.worker is not current_thread():
                    raise InputUnavailable('只能由当前任务请求战斗')
                self._gate, self._run, self._generation = gate, gate.run_id, gate.generation
            battle.auto_ultimate_enabled = True
            battle.init_battle_context()
            battle.clear_all_states()
            self._operator = operator

    def cancel_pending(self) -> None:
        """先发出取消信号再撤销画面，避免正在复核焦点的指令把正常撤销当成设备故障。"""
        with self.checks.condition:
            if self.lane is not None:
                self.lane.disarm()
            self.checks.cancel()

    def _retire(self, battle: AutoBattleContext) -> None:
        """先封闭写回与执行，再等输入和识别归还资源。等待期间不持有设备和场景锁。"""
        self.cancel_pending()
        if self._operator is not None:
            self._operator.stop_running()
        if self.lane is not None:
            self.lane.close()
            self.lane = None
            battle.dodge_context.stop_context()
        self.checks.wait()

    def stop(self, battle: AutoBattleContext, *, shutdown: bool = False) -> None:
        with self._transition:
            gate = self._gate
            paused = False
            if gate is not None and not shutdown:
                with gate.lock:
                    paused = gate.worker is not current_thread()
                    if paused and not (gate.suspended or gate.closed or gate.faulted):
                        # 延迟到达的 PAUSE 不能停止已经恢复的设备。
                        return
            self._retire(battle)
            if not paused:
                self._gate = self._operator = self._run = None

    def observe(
        self, battle: AutoBattleContext, frame: MatLike, stamp: float, phase: str,
        publish: Callable[[bool], None],
    ) -> bool:
        """任务线程复核本帧 RGB 后才开执行循环。只读识别无需输入许可。"""
        with self._transition:
            if self._operator is None:
                with self.checks.condition:
                    publish(self.checks.enter(phase))
                return True
            controller = battle.ctx.controller
            gate = controller.gate
            try:
                ticket = controller.battle_target(frame)
                if gate is not self._gate or gate.run_id is not self._run or self._operator is not battle.auto_op:
                    raise InputUnavailable('战斗不属于当前任务')
                if self._generation != ticket[0]:
                    if gate.resume_generation != ticket[0]:
                        raise InputUnavailable('当前战斗输入已重置，禁止自动接管')
                    self._retire(battle)
                    battle.init_battle_context()
                    battle.clear_all_states()
                    self._generation = ticket[0]
                with self.checks.condition:
                    previous = self.checks.current
                    if self.lane is not None and (previous is None or previous.phase != phase):
                        # 此时旧场景可能仍握着匹配锁。先撤销设备提交，再等待它交还场景锁。
                        self.lane.disarm()
                    changed = self.checks.enter(phase)
                    evidence = self.checks.current
                    if evidence is None:
                        raise InputUnavailable('战斗已停止')
                    # 先让旧识别与设备凭据失效，再依次取场景锁、设备锁。即使旧场景
                    # 正在匹配，也只能创建旧批次的执行器，不能读到新批次的输入许可。
                    with self._operator.execution_boundary():
                        if self.lane is None:
                            self.lane = BattleLane(controller.btn_controller, ticket, evidence, stamp)
                            self._operator.last_trigger_time.clear()
                            self._operator.last_lock_time = self._operator.last_turn_time = 0
                            if not self._operator.start_running_async():
                                raise InputUnavailable('无法启动战斗指令')
                            battle.start_context_async()
                        else:
                            changed = self.lane.observe(ticket, evidence, stamp) or changed
                            if changed:
                                self._operator.invalidate_executions()
                        publish(changed)
                    return True
            except Exception as exc:
                with gate.lock:
                    paused = (
                        isinstance(exc, InputUnavailable) and gate is self._gate and gate.run_id is self._run
                        and not (gate.faulted or gate.closed) and (
                            gate.suspended or (self._generation != gate.generation == gate.resume_generation)
                        )
                    )
                self._retire(battle)
                # 暂停前的迟到帧不能取消同一任务的后续恢复。只保留请求，新帧须重新核验。
                if paused:
                    return False
                self._operator = None
                raise
