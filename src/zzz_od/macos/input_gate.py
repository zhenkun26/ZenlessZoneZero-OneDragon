"""执行中的组合动作共用同一个许可。失效后旧动作不能取得新许可。"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from functools import wraps
from threading import Event, RLock, Thread, current_thread, local
from time import monotonic
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from zzz_od.macos.window import Viewport


class InputUnavailable(RuntimeError):
    """调用方应停止当前动作，不能把被取消的动作接到新窗口。"""


class ReleaseUnconfirmed(RuntimeError):
    """设备状态未知。即使后续清理成功，也不能自动开启新一轮。"""


@dataclass(eq=False)
class BattleLease:
    """任务线程每次确认战斗帧后更新证据。只有本轮串行执行线程可使用。"""

    generation: int
    target: Viewport
    view: Viewport
    expires: float
    valid: Callable[[], bool]
    worker: Thread | None = None
    command: Event | None = None
    enabled: bool = False

    def revoke(self) -> None:
        self.enabled = False
        if self.command is not None:
            self.command.set()


@dataclass(eq=False)
class Action:
    generation: int
    view: Viewport | None = None
    explicit: bool = False
    owns_button_pointer: bool = False
    lease: BattleLease | None = None
    command: Event | None = None


class InputGate:
    """窗口查询和等待均在锁外。每次设备调用和失效操作在同一把锁上排序。"""

    def __init__(self) -> None:
        self.lock = RLock()
        self.generation = 0
        self.suspended = False
        self.closed = False
        self.cleaning = 0
        self.pointer: Action | None = None
        self.faulted = False
        # 运行槽绑定任务线程。战斗只有本轮专用线程能提交指令，线程池复用的数字 ID 不可信。
        self._worker: Thread | None = None
        self.run_id: object = object()
        self.resume_generation: int = -1
        self.battle: BattleLease | None = None
        self._local = local()

    @property
    def worker(self) -> Thread | None:
        return self._worker

    @worker.setter
    def worker(self, value: Thread | None) -> None:
        # MacRunContext._open 只在 START 时绑定。线程池复用同一线程也是不同的一次运行。
        self._worker = value
        self.run_id = object()

    def check_worker(self) -> None:
        battle = self.battle
        if battle is not None:
            if (
                battle.worker is not current_thread() or self.generation != battle.generation
                or not battle.enabled or battle.command is None or battle.command.is_set()
                or monotonic() >= battle.expires or not battle.valid()
            ):
                raise InputUnavailable('战斗输入已撤销或没有近期画面')
            return
        if self.worker is not None and self.worker is not current_thread():
            raise InputUnavailable('未绑定任务代次的线程不能发送输入')

    @property
    def current(self) -> Action | None:
        return getattr(self._local, 'action', None)

    def check(self) -> None:
        """持锁调用。故障不能被上层当成一次普通的未命中。"""
        if self.faulted:
            raise ReleaseUnconfirmed('按键释放结果未知，输入已锁定')
        if self.closed or self.suspended or self.cleaning:
            raise InputUnavailable('输入已停止')
        self.check_worker()
        action = self.current
        if action and action.generation != self.generation:
            raise InputUnavailable('暂停、重置或换窗已取消当前动作')

    @contextmanager
    def action(self) -> Iterator[Action]:
        previous = self.current
        with self.lock:
            self.check()
            current = previous or Action(
                self.generation, lease=self.battle, command=self.battle.command if self.battle else None,
            )
            self._local.action = current
        try:
            yield current
        finally:
            self._local.action = previous

    @contextmanager
    def commit(self) -> Iterator[None]:
        with self.lock:
            self.check()
            yield


def input_action(method: Callable) -> Callable:
    """让逐步发送的操作跨越 sleep 后仍携带原有许可。"""
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self.gate.action():
            result = method(self, *args, **kwargs)
            with self.gate.commit():
                return result
    return wrapped


def pointer_action(method: Callable) -> Callable:
    """先取得指针所有权再移动，防止第二次点击把第一次点击变成拖动。"""
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        gate = self.gate
        with gate.action() as action:
            with gate.commit():
                if gate.pointer is not None:
                    raise InputUnavailable('指针正在执行其他操作')
                gate.pointer = action
            try:
                result = method(self, *args, **kwargs)
                with gate.commit():
                    return result
            finally:
                with gate.lock:
                    if gate.pointer is action:
                        gate.pointer = None
    return wrapped
