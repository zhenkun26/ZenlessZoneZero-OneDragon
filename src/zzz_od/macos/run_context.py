"""只在 Mac 上将输入通道的开关与运行槽的状态变化串行化。"""

from __future__ import annotations

from contextlib import contextmanager
from threading import RLock, current_thread, get_ident
from typing import TYPE_CHECKING

from one_dragon.base.operation.application.application_run_context import (
    ApplicationRunContext,
    ApplicationRunContextStateEventEnum,
    ApplicationRunResult,
    RunFinishReason,
)
from one_dragon.base.operation.context_event_bus import ContextEventBus
from one_dragon.utils import thread_utils
from one_dragon.utils.log_utils import log

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from zzz_od.controller.zzz_pc_controller import ZPcController
    from zzz_od.macos.context import MacCloudContext


class _RunEvents(ContextEventBus):
    """共享事件池可能先于执行中的任务退出，禁止晚到的 FINISHED 向已关池提交。"""

    def __init__(self) -> None:
        super().__init__()
        self._lock = RLock()
        self._closed = False
        self._before_run: Callable[[], bool] | None = None

    @contextmanager
    def opening(self, before_run: Callable[[], bool]) -> Iterator[None]:
        # 父类先更新状态再派发通知。仅在本次同步调用内开门，异步回调无权恢复输入。
        with self._lock:
            self._before_run = before_run
            try:
                yield
            finally:
                self._before_run = None

    def dispatch_event(self, event_id: str, event_obj: object = None) -> None:
        with self._lock:
            if self._closed:
                return
            if self._before_run is not None and event_id in (
                ApplicationRunContextStateEventEnum.START,
                ApplicationRunContextStateEventEnum.RESUME,
            ):
                if not self._before_run():
                    return
            try:
                super().dispatch_event(event_id, event_obj)
            except RuntimeError:
                # 执行器为进程级共享；其他上下文提前退出也可能使本次提交失败。
                self._closed = True
                log.exception('运行通知已不可用，禁止继续运行')

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    def close(self) -> None:
        with self._lock:
            self._closed = True


class MacRunContext(ApplicationRunContext):
    """事件只通知观察者，输入清理在发出 PAUSE 和 STOP 之前完成。"""

    def __init__(self, ctx: MacCloudContext) -> None:
        super().__init__(ctx)
        self.event_bus = _RunEvents()
        self._transition = RLock()
        self._closed = False
        self._failed = False
        self._changing = False
        self._reserved = False
        self._cancelled = False
        self._worker: int | None = None
        self._resume_request: tuple[ZPcController, int] | None = None

    def _blocked(self) -> bool:
        controller = self.ctx.controller
        return self._closed or self.event_bus.closed or self._failed or self._changing or (
            controller is not None and controller.btn_controller.faulted
        )

    @contextmanager
    def controller_change(self) -> Iterator[None]:
        """与启动共用同步点，旧设备未确认松开时不得替换控制器。"""
        with self._transition:
            if self._blocked() or not self.is_context_stop or (
                self._reserved and self.ctx.controller is not None
            ):
                raise RuntimeError('运行槽未释放或输入故障，无法更换控制器')
            self._changing = True
        # MacDesktopContext 可能等待主线程构造控制器，不能持锁等待 Qt。
        try:
            yield
        finally:
            with self._transition:
                self._changing = False
                if self._closed and self.ctx.controller is not None:
                    self.ctx.controller.btn_controller.shutdown()

    def _pause(self, generation: int | None = None) -> bool:
        self._resume_request = None
        try:
            buttons = self.ctx.controller.btn_controller
            if generation is None:
                buttons.suspend()
            elif not buttons.suspend_if_generation(generation):
                return False
            self._failed |= self.ctx.controller.btn_controller.faulted
        except Exception:
            self._failed = True
            log.exception('无法确认释放全部输入，停止运行并禁止接管')
        super().switch_context_pause_and_run()
        self._failed |= self.event_bus.closed
        return True

    def pause_if_running(self, expected_controller: ZPcController, expected_generation: int) -> bool:
        """桌面通知可能晚于重新启动，校验后只允许向暂停方向切换。"""
        with self._transition:
            if self.ctx.controller is not expected_controller:
                return False
            if not self.is_context_running:
                # 已暂停时也可能正在锁外复核窗口。再次失焦须撤销那次复核。
                request = self._resume_request
                if (request is not None and request[0] is expected_controller
                        and request[1] == expected_generation):
                    self._resume_request = None
                return False
            if not self._pause(expected_generation):
                return False
            if self._blocked():
                self.stop_running()
            return True

    def _open(self, generation: int | None = None) -> bool:
        try:
            buttons = self.ctx.controller.btn_controller
            with buttons.gate.lock:
                if generation is not None and buttons.gate.generation != generation:
                    raise RuntimeError('恢复过程中目标已失效')
                if generation is None:
                    # 只有 START 能绑定任务线程，UI 的恢复通知不能获得发键权。
                    buttons.gate.worker = current_thread()
                buttons.resume()
        except Exception:
            self._failed = True
            log.exception('无法打开输入通道，已停止运行')
            self.stop_running()
            return False
        return True

    def _published(self) -> bool:
        if self.event_bus.closed:
            self._failed = True
            self.stop_running()
        return self.is_context_running

    def start_running(self) -> bool:
        with self._transition:
            if self._blocked() or (
                self._reserved and (self._worker != get_ident() or self._cancelled)
            ):
                return False
            with self.event_bus.opening(self._open):
                return super().start_running() and self._published()

    def switch_context_pause_and_run(self) -> None:
        with self._transition:
            if self.is_context_running:
                self._pause()
                if self._blocked():
                    self.stop_running()
                return
            if not self.is_context_pause or self._blocked():
                return
            if self._resume_request is not None:
                self._resume_request = None
                log.info('已取消恢复请求')
                return
            controller = self.ctx.controller
            self._resume_request = (controller, controller.btn_controller.gate.generation)
        if not self.resume_if_requested() and self._resume_request is not None:
            log.info('已请求恢复，请切回游戏。再次点击可取消')

    def resume_if_requested(self) -> bool:
        """只有明确的恢复请求能在切回游戏后生效。观察到激活本身不构成授权。"""
        with self._transition:
            request = self._resume_request
            if request is None:
                return False
            controller, generation = request
        # 窗口复核可能阻塞，允许停止或再次点击取消；回到锁内须重验原请求。
        try:
            view = controller.game_win.input_view()
        except Exception:
            log.exception('无法确认游戏窗口，取消本次恢复')
            with self._transition:
                if self._resume_request is request:
                    self._resume_request = None
            return False
        with self._transition:
            if self._resume_request is not request:
                return False
            if (self.ctx.controller is not controller or not self.is_context_pause
                    or self._blocked() or controller.btn_controller.gate.generation != generation):
                self._resume_request = None
                return False
            if view is None:
                return False
            self._resume_request = None
            with self.event_bus.opening(lambda: self._open(generation)):
                super().switch_context_pause_and_run()
            return self._published()

    def _finish_running(
        self, result: ApplicationRunResult, dispatch_event: bool = True,
    ) -> ApplicationRunResult:
        with self._transition:
            self._resume_request = None
            if self.is_context_running:
                self._pause()
            if self._failed:
                result = self._create_run_result(RunFinishReason.FAILED)
            return super()._finish_running(result, dispatch_event)

    def stop_running(self) -> ApplicationRunResult:
        with self._transition:
            self._cancelled = self._reserved
            return super().stop_running()

    def _reserve(self) -> bool:
        # STOP 先于任务 finally，只有执行线程退出才可复用。初始化占锁时勿排队。
        if not self._transition.acquire(blocking=False):
            return False
        try:
            if self._reserved or self._blocked() or not self.is_context_stop:
                return False
            self._reserved = True
            self._cancelled = False
            return True
        finally:
            self._transition.release()

    def _run_reserved(
        self, app_id: str, instance_idx: int, group_id: str, init_timeout: int,
    ) -> ApplicationRunResult:
        try:
            with self._transition:
                if self._cancelled or self._closed:
                    return self._create_run_result(
                        RunFinishReason.NOT_STARTED, app_id, instance_idx, group_id
                    )
                self._worker = get_ident()
            return super().run_application(app_id, instance_idx, group_id, init_timeout)
        finally:
            with self._transition:
                self._worker = None
                self._reserved = False

    def run_application(
        self, app_id: str, instance_idx: int, group_id: str, init_timeout: int = 60,
    ) -> ApplicationRunResult:
        if not self._reserve():
            return self._create_run_result(
                RunFinishReason.NOT_STARTED, app_id, instance_idx, group_id
            )
        return self._run_reserved(app_id, instance_idx, group_id, init_timeout)

    def run_application_async(
        self, app_id: str, instance_idx: int, group_id: str, init_timeout: int = 60,
    ) -> bool:
        if not self.is_app_registered(app_id) or not self._reserve():
            return False
        with self._transition:
            if self._closed or self._cancelled:
                self._reserved = False
                return False
            try:
                future = self._executor.submit(
                    self._run_reserved, app_id, instance_idx, group_id, init_timeout
                )
            except Exception:
                self._reserved = False
                raise
            future.add_done_callback(thread_utils.handle_future_result)
        return True

    def after_app_shutdown(self) -> None:
        with self._transition:
            if self._closed:
                return
            self._closed = True
            self._cancelled = True
            try:
                super().after_app_shutdown()
            finally:
                self.event_bus.close()
                if self.ctx.controller is not None:
                    self.ctx.controller.btn_controller.shutdown()
