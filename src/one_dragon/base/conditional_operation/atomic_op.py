from __future__ import annotations

import time
from concurrent.futures import CancelledError
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator
    from threading import Event


_interrupt: ContextVar[Event | None] = ContextVar('atomic_interrupt', default=None)


@contextmanager
def interruptible(cancelled: Event) -> Iterator[None]:
    """取消凭据属于这次执行，不能保存在跨场景复用的原子指令对象上。"""
    token = _interrupt.set(cancelled)
    try:
        yield
    finally:
        _interrupt.reset(token)


def wait_interruptible(seconds: float, fallback: Event | None = None) -> None:
    cancelled = _interrupt.get()
    if cancelled is not None:
        if cancelled.wait(seconds):
            raise CancelledError
    elif fallback is not None:
        fallback.wait(seconds)
    else:
        time.sleep(seconds)


class AtomicOp:

    def __init__(self, op_name: str, async_op: bool = False):
        """
        一个原子指令，没有任何判断，执行后上抛事件
        :param op_name: 指令名称
        :param async_op: 是否一个异步操作。
        """
        self.op_name: str = op_name
        self.async_op: bool = async_op

    def execute(self):
        """
        执行指令 必要时上抛状态事件
        """
        pass

    def dispose(self) -> None:
        """
        销毁时 解除事件监听
        :return:
        """
        pass

    def stop(self) -> None:
        """
        停止运行
        """
        pass
