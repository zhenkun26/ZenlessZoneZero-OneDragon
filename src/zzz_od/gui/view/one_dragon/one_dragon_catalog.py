"""一条龙重构：纯数据任务目录与执行顺序计算（不依赖 Qt）。

映射 ZZZ-Gamer 现有 `DEFAULT_GROUP = True` 应用模块，保持底层
`ApplicationGroupManager`、`ApplicationFactory`、`app_id` 与配置格式零破坏兼容。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

GROUP_ORDER: tuple[str, ...] = (
    '总控',
    '每日 · 体力',
    '每日 · 常规',
    '每日 · 领奖与整理',
    '每周',
    '收尾',
    '工具',
)

# 明确不在新任务目录中单独展示、但仍保留在底层 AppGroupManager 与全局执行顺序中的旧模块
HIDDEN_LEGACY_APP_IDS: tuple[str, ...] = ('life_on_line',)


@dataclass(frozen=True)
class OneDragonTaskSpec:
    """一条龙左侧任务列表的单条任务定义。"""

    id: str
    name: str
    group: str
    description: str
    app_ids: tuple[str, ...] = ()
    non_default_app_ids: tuple[str, ...] = ()
    collapsed_app_ids: tuple[str, ...] = ()
    icon_name: str = 'APPLICATION'
    is_runner: bool = False
    is_tool: bool = False
    help_url: str = ''

    @property
    def default_app_ids(self) -> tuple[str, ...]:
        """返回属于一条龙默认分组（可参与启停开关与覆盖率校验）的 app_id。"""
        excluded = set(self.non_default_app_ids)
        return tuple(app_id for app_id in self.app_ids if app_id not in excluded)

    @property
    def switch_app_ids(self) -> tuple[str, ...]:
        """打开整组开关时启用的 app_id。折叠的旧版玩法只能由用户单独打开。"""
        collapsed = set(self.collapsed_app_ids)
        return tuple(app_id for app_id in self.default_app_ids if app_id not in collapsed)

    @property
    def has_switch(self) -> bool:
        return bool(self.default_app_ids) and not self.is_runner and not self.is_tool


ONE_DRAGON_TASKS: tuple[OneDragonTaskSpec, ...] = (
    OneDragonTaskSpec(
        id='one_dragon_run',
        name='一条龙运行',
        group='总控',
        description='管理全局执行顺序，启动或暂停一条龙任务并查看运行日志。',
        icon_name='PLAY_SOLID',
        is_runner=True,
        help_url='https://one-dragon.com/zzz/zh/feat/feat_one_dragon/onedragon.html',
    ),
    OneDragonTaskSpec(
        id='charge_and_growth',
        name='电量与养成',
        group='每日 · 体力',
        description='收拢咖啡店补电量、多倍活动与体力计划（含恢复电量与循环策略）。',
        app_ids=('coffee', 'charge_plan'),
        icon_name='CALENDAR',
        help_url='https://one-dragon.com/zzz/zh/feat/feat_one_dragon/charge_plan.html',
    ),
    OneDragonTaskSpec(
        id='daily_routine',
        name='签到与日常',
        group='每日 · 常规',
        description='处理每日抽签（含刮刮卡）、邮件、兑换码、录像店、随便观与情报板。',
        app_ids=(
            'daily_signin',
            'email',
            'redemption_code',
            'random_play',
            'suibian_temple',
            'intel_board',
        ),
        icon_name='CHECKBOX',
    ),
    OneDragonTaskSpec(
        id='rewards_cleanup',
        name='奖励与清理',
        group='每日 · 领奖与整理',
        description='领取活跃度与丽都城募奖励，执行驱动盘拆解与锄大地。',
        app_ids=(
            'engagement_reward',
            'city_fund',
            'drive_disc_dismantle',
            'world_patrol',
        ),
        icon_name='GIFT',
    ),
    OneDragonTaskSpec(
        id='notorious_hunt',
        name='恶名狩猎',
        group='每周',
        description='每周挑战恶名狩猎并获取奖励。',
        app_ids=('notorious_hunt',),
        icon_name='GAME',
    ),
    OneDragonTaskSpec(
        id='hollow_zero',
        name='零号空洞',
        group='每周',
        description='主区包含迷失之地与零号业绩速刷；旧版枯萎之都默认折叠。',
        app_ids=('lost_void', 'hollow_eval_speed', 'withered_domain'),
        collapsed_app_ids=('withered_domain',),
        icon_name='GLOBE',
    ),
    OneDragonTaskSpec(
        id='shiyu_defense',
        name='式舆防卫战',
        group='每周',
        description='挑战式舆防卫战并获取周期奖励。',
        app_ids=('shiyu_defense',),
        icon_name='COMMAND_PROMPT',
    ),
    OneDragonTaskSpec(
        id='ridu_weekly',
        name='丽都周纪',
        group='每周',
        description='领取丽都周纪奖励。',
        app_ids=('ridu_weekly',),
        icon_name='DOCUMENT',
    ),
    OneDragonTaskSpec(
        id='notify',
        name='运行通知',
        group='收尾',
        description='在一条龙结束时发送运行结果通知。',
        app_ids=('notify',),
        icon_name='RINGER',
    ),
    OneDragonTaskSpec(
        id='predefined_team',
        name='预备编队',
        group='工具',
        description='管理可被体力计划与多倍活动引用的预备编队。',
        icon_name='PEOPLE',
        is_tool=True,
    ),
    OneDragonTaskSpec(
        id='mouse_sensitivity',
        name='鼠标灵敏度',
        group='工具',
        description='校验游戏内视角转动灵敏度。',
        icon_name='MOVE',
        is_tool=True,
    ),
)

TASKS_BY_ID: dict[str, OneDragonTaskSpec] = {task.id: task for task in ONE_DRAGON_TASKS}

# 面向用户的中文名称与一句话说明（避免界面直接暴露底层 app_id）
APP_META: dict[str, tuple[str, str]] = {
    'coffee': ('咖啡店', '每天前往咖啡店喝咖啡补充每日电量。'),
    'charge_plan': ('体力刷本', '按计划列表、多倍活动与恢复策略自动消耗电量。'),
    'daily_signin': ('每日抽签', '选择吼吼饼铺盲盒、阿朔占卜或报刊亭刮刮卡，三者共享每日次数。'),
    'email': ('邮件', '自动领取游戏内邮件附件奖励。'),
    'redemption_code': ('兑换码', '自动兑换已配置的可用兑换码。'),
    'random_play': ('录像店营业', '自动上架录像带并完成当日营业结算。'),
    'suibian_temple': ('随便观', '自动处理随便观日常委托与相关奖励。'),
    'intel_board': ('情报板', '检查并领取情报板中的每日委托与奖励。'),
    'engagement_reward': ('活跃度奖励', '领取每日活跃度达标奖励与菲林。'),
    'city_fund': ('丽都城募', '自动领取丽都城募已完成等级的奖励。'),
    'drive_disc_dismantle': ('驱动盘拆解', '按筛选规则自动拆解不需要的驱动盘。'),
    'world_patrol': ('锄大地', '按路线自动清理大世界敌人获取素材与丁尼。'),
    'notorious_hunt': ('恶名狩猎', '每周挑战恶名狩猎首领，获取养成材料与奖励。'),
    'lost_void': ('迷失之地', '零号空洞主线周常玩法，获取每周积分与奖励。'),
    'hollow_eval_speed': ('零号业绩速刷', '快速刷取零号空洞业绩，辅助达成周常目标。'),
    'withered_domain': ('枯萎之都', '旧版零号空洞玩法，默认折叠收起。'),
    'shiyu_defense': ('式舆防卫战', '定期挑战式舆防卫战，获取周期性奖励。'),
    'ridu_weekly': ('丽都周纪', '自动领取每周丽都周纪进度奖励。'),
    'notify': ('运行通知', '在一条龙结束时通过已配置渠道推送运行结果。'),
}


def app_display_info(app_id: str) -> tuple[str, str]:
    """返回面向用户的 (中文名称, 简短描述)。"""
    return APP_META.get(app_id, (app_id, ''))


def all_catalog_default_app_ids() -> frozenset[str]:
    """返回目录中所有归属默认分组的 app_id 集合。"""
    result: set[str] = set()
    for task in ONE_DRAGON_TASKS:
        result.update(task.default_app_ids)
    return frozenset(result)


@dataclass(frozen=True)
class OrderStep:
    """执行顺序条中的单个步骤状态（参考 March7thAssistant OrderState）。"""

    id: str
    title: str
    kind: str  # 'first' | 'then' | 'skip' | 'warning'
    text: str
    detail: str


def charge_order(
    *,
    coffee_enabled: bool,
    charge_plan_enabled: bool,
    double_reward: bool,
    plan_list: list[Any] | tuple[Any, ...],
    loop: bool = False,
    coffee_first: bool = True,
    coffee_runs_charge_plan: bool = False,
    reset_pending: bool = False,
) -> tuple[OrderStep, OrderStep, OrderStep]:
    """按实际执行顺序返回「电量与养成」的三个步骤。

    先后由用户在一条龙里排的顺序决定；体力计划内部固定先处理多倍活动。

    Args:
        coffee_first: 一条龙顺序中咖啡店是否排在体力计划之前。
        coffee_runs_charge_plan: 咖啡店结束后是否接着运行体力计划，与体力计划自身的开关无关。
        reset_pending: 下次运行前是否会清零已运行次数（每日重置）。
    """
    coffee_triggers = coffee_enabled and coffee_runs_charge_plan
    # 体力计划自身未启用时，只会在咖啡店之后被带着运行
    coffee_leads = coffee_first or (coffee_triggers and not charge_plan_enabled)
    charge_active = charge_plan_enabled or coffee_triggers

    if not coffee_enabled:
        coffee_step = OrderStep('coffee', '咖啡店补电量', 'skip', '已跳过', '未加入一条龙运行')
    elif coffee_leads or not charge_active:
        coffee_step = OrderStep('coffee', '咖啡店补电量', 'first', '先执行', '先领取每日咖啡电量')
    else:
        coffee_step = OrderStep(
            'coffee', '咖啡店补电量', 'then', '最后执行',
            '喝完咖啡后再运行一次体力计划' if coffee_triggers
            else '在体力计划之后，补充的电量本次不会用掉',
        )
    coffee_ahead = coffee_enabled and coffee_leads

    if not charge_active:
        double_step = OrderStep('double_reward', '多倍活动', 'skip', '已跳过', '体力计划未启用')
    elif double_reward:
        double_step = OrderStep(
            'double_reward', '多倍活动',
            'then' if coffee_ahead else 'first',
            '随后执行' if coffee_ahead else '优先刷取',
            '识别实战模拟室与区域巡防多倍活动',
        )
    else:
        double_step = OrderStep('double_reward', '多倍活动', 'skip', '未开启', '可在本页展开区启用多倍活动')

    pending_count = sum(
        1
        for item in plan_list
        if (0 if reset_pending else getattr(item, 'run_times', 0)) < getattr(item, 'plan_times', 0)
    )
    total = len(plan_list)
    if not charge_active:
        plan_step = OrderStep('charge_plan', '体力计划', 'skip', '已跳过', '未加入一条龙运行')
    elif not plan_list:
        plan_step = OrderStep('charge_plan', '体力计划', 'warning', '暂无计划', '请点击下方「新增体力计划」添加')
    elif pending_count:
        plan_step = OrderStep(
            'charge_plan', '体力计划',
            'then' if (coffee_ahead or double_reward) else 'first',
            f'待执行 {pending_count} 项',
            f'共 {total} 项计划，按列表顺序执行',
        )
    elif loop:
        plan_step = OrderStep(
            'charge_plan', '体力计划', 'then', '循环重置后执行', f'共 {total} 项已完成，已开启循环执行',
        )
    else:
        plan_step = OrderStep(
            'charge_plan', '体力计划', 'skip', '已全部完成', f'共 {total} 项已完成，可开启每日重置或循环',
        )

    if coffee_leads:
        return coffee_step, double_step, plan_step
    return double_step, plan_step, coffee_step
