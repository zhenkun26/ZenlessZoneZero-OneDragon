"""战斗识别按检测类型并行，每类最多保留一个尚未开始的最新请求。"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import partial
from threading import Condition
from typing import TYPE_CHECKING, Any

from one_dragon.utils import gpu_executor
from one_dragon.utils.log_utils import log

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from concurrent.futures import Executor
    from threading import Event

_current: ContextVar[Evidence | None] = ContextVar('battle_evidence', default=None)
_cancelled: ContextVar[Event | None] = ContextVar('battle_cancelled', default=None)


@dataclass(frozen=True)
class Evidence:
    checks: BattleChecks
    phase: str

    @contextmanager
    def bind(self, cancellation: Event | None = None) -> Iterator[None]:
        token = _current.set(self)
        action = _cancelled.set(cancellation)
        try:
            yield
        finally:
            _cancelled.reset(action)
            _current.reset(token)

    def valid(self) -> bool:
        return self.checks.current is self


@contextmanager
def committing_result() -> Iterator[bool]:
    """分支切换与写回在同一同步点排序。未接入限流的调用方保持同步写入。"""
    evidence = _current.get()
    if evidence is None:
        yield True
    else:
        with evidence.checks.condition:
            cancelled = _cancelled.get()
            if not evidence.valid() or (cancelled is not None and cancelled.is_set()):
                yield False
                return
            if cancelled is None:
                yield True
                return
            # 同一动作只在最外层决定是否提交。名单重排后即使出现打断，内层记录器
            # 仍须写完这一组状态。退出后恢复原取消事件，后续指令不能继续借用许可。
            token = _cancelled.set(None)
            try:
                yield True
            finally:
                _cancelled.reset(token)


@dataclass(frozen=True)
class _Job:
    evidence: Evidence
    work: Callable[[], Any]
    inference: bool

    def run(self) -> None:
        with self.evidence.bind():
            if self.evidence.valid():
                self.work()


class BattleChecks:
    """并行池内不排历史帧。结束时先撤销写回，再等待已经开始的计算退出。"""

    def __init__(self, pool: Executor) -> None:
        self.condition: Condition = Condition()
        self._pool: Executor = pool
        self._active: set[str] = set()
        self._pending: dict[str, _Job] = {}
        self.current: Evidence | None = None
        self._failure: Exception | None = None

    def enter(self, phase: str) -> bool:
        """普攻、封招和连携候选各自持有独立凭据，即使回到同名分支也不复用。"""
        with self.condition:
            if self.current is not None and self.current.phase == phase:
                return False
            self.current = Evidence(self, phase)
            self._pending.clear()
            return True

    def post(self, name: str, fn: Callable[..., Any], *args: Any, inference: bool = False) -> None:
        with self.condition:
            if self.current is None:
                return
            job = _Job(self.current, partial(fn, *args), inference)
            if name in self._active:
                self._pending[name] = job
                return
            self._active.add(name)
            try:
                self._pool.submit(self._consume, name, job)
            except Exception:
                self._active.discard(name)
                self.condition.notify_all()
                raise

    def _consume(self, name: str, job: _Job) -> None:
        while True:
            try:
                if job.inference:
                    # 调度者在识别池等待，不能把等待自身的任务提交给单线程推理池。
                    gpu_executor.submit(job.run).result()
                else:
                    job.run()
            except Exception as exc:
                log.exception('战斗检测失败 %s', name)
                with self.condition:
                    if job.evidence.valid():
                        self._failure = exc
            with self.condition:
                newer = self._pending.pop(name, None)
                if newer is None:
                    self._active.remove(name)
                    self.condition.notify_all()
                    return
                job = newer

    def cancel(self) -> None:
        with self.condition:
            self.current = None
            self._pending.clear()
            self._failure = None

    def wait(self, timeout: float = 5.0) -> None:
        with self.condition:
            if not self.condition.wait_for(lambda: not self._active, timeout):
                raise TimeoutError('战斗检测尚未退出，不能复用状态')
            if self._failure is not None:
                error, self._failure = self._failure, None
                raise error
