"""执行中的组合动作共用同一个许可。失效后旧动作不能取得新许可。"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from functools import wraps
from threading import RLock, Thread, current_thread, local
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from zzz_od.macos.window import Viewport


class InputUnavailable(RuntimeError):
    """调用方应停止当前动作，不能把被取消的动作接到新窗口。"""


class ReleaseUnconfirmed(RuntimeError):
    """设备状态未知。即使后续清理成功，也不能自动开启新一轮。"""


@dataclass(eq=False)
class Action:
    generation: int
    view: Viewport | None = None
    explicit: bool = False
    owns_button_pointer: bool = False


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
        # 运行槽暂只信任同步执行任务的线程。线程池复用数字 ID，必须比较线程对象。
        self.worker: Thread | None = None
        self._local = local()

    def check_worker(self) -> None:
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
            current = previous or Action(self.generation)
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
