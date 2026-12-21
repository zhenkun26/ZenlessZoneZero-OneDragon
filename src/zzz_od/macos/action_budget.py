"""Mac 离线原型。只演练提交和回执，不接入客户端或任务执行器。

同一账号的一次授权共用一个持久库，重启须重开原库，禁止按入口另建。
上层负责核实画面、库存、结果及授权，传入脱敏的业务标识，不传截图。
"""

import json
import sqlite3
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from enum import Enum


class BudgetStop(RuntimeError):
    """拒绝本次提交，调用者必须停发。"""


class Result(Enum):
    APPLIED = '已生效'
    NOT_APPLIED = '确认未生效'


@dataclass(frozen=True)
class Step:
    """计划中的一次提交，target 是奖励或关卡标识，与咖啡、活动、再战等入口无关。"""

    task: str
    target: str
    charge: int = 0
    batteries: int = 0

    def required_cost(self) -> str:
        """只列允许的副作用，不能根据缺少购买弹窗推定免费。"""
        if not isinstance(self.target, str) or not self.target.strip():
            raise BudgetStop('目标缺失')
        if any(type(n) is not int or n < 0 for n in (self.charge, self.batteries)):
            raise BudgetStop('资源数量不明')
        if self.task == '刷本' and self.charge and not self.batteries:
            return '仅扣电量'
        if (
            self.task == '补给'
            and self.target == '以太电池'
            and self.batteries
            and not self.charge
        ):
            return '仅用库存以太电池'
        if self.task in ('抽签', '录像店', '咖啡', '邮件', '活跃度') and not (
            self.charge or self.batteries
        ):
            return '免费'
        raise BudgetStop('未知操作或费用与任务不匹配')


@dataclass(frozen=True)
class Limits:
    """直接接收 ChargePlanConfig.restore_charge，储蓄电量和混合档不在授权范围内。"""

    seconds: int
    submissions: int
    charge: int
    batteries: int = 0
    restore_charge: str = '不使用'

    def validate(self, plan: tuple[Step, ...]) -> None:
        counts = self.seconds, self.submissions, self.charge, self.batteries
        if any(type(n) is not int or n < 0 for n in counts) or not self.seconds:
            raise BudgetStop('预算必须有限且时长为正')
        if self.restore_charge != ('使用以太电池' if self.batteries else '不使用'):
            raise BudgetStop('上游补给档位与授权不符')
        # 同一奖励不能通过复制计划项重复领取。多场战斗则由次数与总电量约束。
        claims: set[Step] = set()
        for step in plan:
            if step.required_cost() == '免费':
                if step in claims:
                    raise BudgetStop('计划重复领取同一目标')
                claims.add(step)
        if (
            not plan
            or len(plan) > self.submissions
            or sum(step.charge for step in plan) > self.charge
            or sum(step.batteries for step in plan) > self.batteries
        ):
            raise BudgetStop('计划为空或超出预算')


@dataclass(frozen=True)
class Attempt:
    token: str
    position: int  # 冻结计划中从零开始的位置，提交前写入，重试沿用同一位置。
    result: Result | None


def _clocks() -> tuple[int, int]:
    return time.monotonic_ns(), time.time_ns()


class ActionBudget:
    """先持久化待核实记录。崩溃、超时和断线均不会自动清空它。"""

    def __init__(
        self,
        connect: Callable[[], sqlite3.Connection],
        limits: Limits,
        plan: tuple[Step, ...],
        clocks: Callable[[], tuple[int, int]] = _clocks,
    ) -> None:
        self._connect: Callable[[], sqlite3.Connection] = connect
        self._clocks: Callable[[], tuple[int, int]] = clocks
        self._limits: Limits = limits
        self._plan: tuple[Step, ...] = tuple(plan)
        limits.validate(self._plan)
        self._contract: str = json.dumps([asdict(limits), [asdict(s) for s in self._plan]])

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        # 各工作线程独立连接。先取写锁再查预算，防止两条路线同时读到空闲。
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.execute('COMMIT')

    def start(self) -> None:
        """仅在明确开始新授权时调用，已有库禁止重新计时或丢弃未确认项。"""
        with self._transaction() as db:
            db.execute('CREATE TABLE budget (contract TEXT, monotonic_ns INT, wall_ns INT)')
            db.execute('INSERT INTO budget VALUES (?, ?, ?)', (self._contract, *self._clocks()))
            db.execute('CREATE TABLE attempts (token TEXT UNIQUE, position INT, result TEXT)')

    def _check_contract(self, db: sqlite3.Connection) -> tuple[int, int]:
        contract, monotonic_ns, wall_ns = db.execute('SELECT * FROM budget').fetchone()
        if contract != self._contract:
            raise BudgetStop('重启后授权或计划发生变化')
        return monotonic_ns, wall_ns

    def history(self) -> list[Attempt]:
        with self._transaction() as db:
            self._check_contract(db)
            return [
                Attempt(token, position, Result(result) if result is not None else None)
                for token, position, result in db.execute('SELECT * FROM attempts ORDER BY rowid')
            ]

    def reserve(
        self,
        position: int,
        observed: Step,
        cost: str,
        stock: int | None = None,
    ) -> str:
        """position 是本次提交在冻结计划中的零基位置。返回值只供关联回执。"""
        with self._transaction() as db:
            started = self._check_contract(db)
            if type(position) is not int or not 0 <= position < len(self._plan):
                raise BudgetStop('未授权的计划位置')
            if observed != self._plan[position] or cost != observed.required_cost():
                raise BudgetStop('目标或费用不符，购买、兑换和未知界面一律停止')
            if observed.batteries and (type(stock) is not int or stock < observed.batteries):
                raise BudgetStop('未确认库存充足')

            # 只有确认未生效才保持当前位置。每个位置最多生效一次，整份计划已校验总成本。
            applied = submissions = misses = 0
            group = ('刷本', '补给') if observed.task in ('刷本', '补给') else (observed.task,)
            for previous, result in db.execute('SELECT position, result FROM attempts'):
                submissions += 1
                if result == Result.APPLIED.value:
                    applied += 1
                elif result == Result.NOT_APPLIED.value:
                    if self._plan[previous].task in group:
                        misses += 1
                else:
                    raise BudgetStop('前次提交未核实，禁止继续')
            if position != applied or submissions >= self._limits.submissions or misses > 1:
                raise BudgetStop('顺序、提交次数或任务重试预算不符')

            # 休眠和进程重启不能延长期限。任一时钟倒退到启动前也拒绝提交。
            for now, start in zip(self._clocks(), started, strict=True):
                if not 0 <= now - start < self._limits.seconds * 1_000_000_000:
                    raise BudgetStop('时钟异常或授权到期')
            token = uuid.uuid4().hex
            db.execute('INSERT INTO attempts VALUES (?, ?, NULL)', (token, position))
        return token

    def resolve(self, token: str, result: Result) -> None:
        """允许到期后对账。缺少可靠读回证据时保留待核实状态。"""
        if not isinstance(result, Result):
            raise BudgetStop('结果不明')
        with self._transaction() as db:
            self._check_contract(db)
            changed = db.execute(
                'UPDATE attempts SET result = ? WHERE token = ? AND result IS NULL',
                (result.value, token),
            )
            if changed.rowcount != 1:
                raise BudgetStop('回执已处理或不属于本次提交')
