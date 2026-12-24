"""一条龙重构：视图模型层（桥接目录与底层 AppGroupManager）。

仅做视图状态聚合与转发，不修改底层 `AppGroupManager`、`ApplicationFactory`、
现有 `app_id` 与配置文件格式。
"""

from __future__ import annotations

from typing import Any

from one_dragon.base.operation.application import application_const
from one_dragon.base.operation.application_run_record import AppRunRecord
from zzz_od.application.charge_plan import charge_plan_const
from zzz_od.application.coffee import coffee_app_const
from zzz_od.gui.view.one_dragon.one_dragon_catalog import (
    GROUP_ORDER,
    ONE_DRAGON_TASKS,
    TASKS_BY_ID,
    OneDragonTaskSpec,
    OrderStep,
    charge_order,
)


class OneDragonTaskModel:
    """为分组 Master-Detail 一条龙界面提供统一的任务状态与启停接口。"""

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    def tasks(self) -> tuple[OneDragonTaskSpec, ...]:
        return ONE_DRAGON_TASKS

    def task(self, task_id: str) -> OneDragonTaskSpec | None:
        return TASKS_BY_ID.get(task_id)

    def grouped_tasks(self) -> list[tuple[str, list[OneDragonTaskSpec]]]:
        """按 GROUP_ORDER 返回 (分组名, 任务列表)。"""
        buckets: dict[str, list[OneDragonTaskSpec]] = {group: [] for group in GROUP_ORDER}
        for spec in ONE_DRAGON_TASKS:
            buckets.setdefault(spec.group, []).append(spec)
        return [(group, buckets[group]) for group in GROUP_ORDER if buckets.get(group)]

    def _get_group_config(self):
        if not getattr(self.ctx, 'ready_for_application', True):
            return None
        manager = getattr(self.ctx, 'app_group_manager', None)
        if manager is None:
            return None
        return manager.get_one_dragon_group_config(self.ctx.current_instance_idx)

    def _app_map(self) -> dict[str, Any]:
        config = self._get_group_config()
        if config is None:
            return {}
        return {item.app_id: item for item in getattr(config, 'app_list', ())}

    def is_app_enabled(self, app_id: str) -> bool:
        item = self._app_map().get(app_id)
        return bool(getattr(item, 'enabled', False)) if item is not None else False

    def set_app_enabled(self, app_id: str, enabled: bool) -> bool:
        config = self._get_group_config()
        manager = getattr(self.ctx, 'app_group_manager', None)
        if config is None or manager is None:
            return False
        manager.set_one_dragon_app_enable(
            config=config,
            app_id=app_id,
            enabled=bool(enabled),
        )
        return True

    def is_task_enabled(self, task_id: str) -> bool:
        spec = self.task(task_id)
        if spec is None or not spec.default_app_ids:
            return False
        return any(self.is_app_enabled(app_id) for app_id in spec.default_app_ids)

    def set_task_enabled(self, task_id: str, enabled: bool) -> bool:
        spec = self.task(task_id)
        if spec is None or not spec.default_app_ids:
            return False
        ok = False
        # 关闭时连折叠项一起关，否则整组显示已关闭却仍有任务会跑
        for app_id in spec.switch_app_ids if enabled else spec.default_app_ids:
            ok = self.set_app_enabled(app_id, enabled) or ok
        return ok

    def task_status(self, task_id: str) -> tuple[str, str]:
        """返回左侧列表与页头共用的状态徽章 (kind, text)。"""
        spec = self.task(task_id)
        if spec is None:
            return ('unknown', '未知')
        if spec.is_runner:
            return ('runner', '总控')
        if spec.is_tool:
            return ('tool', '工具')
        app_ids = spec.default_app_ids
        if not app_ids:
            return ('unknown', '未映射')
        enabled_count = sum(1 for app_id in app_ids if self.is_app_enabled(app_id))
        if enabled_count == 0:
            return ('disabled', '已关闭')
        if all(self.is_app_enabled(app_id) for app_id in spec.switch_app_ids):
            return ('enabled', '已启用')
        return ('partial', f'{enabled_count}/{len(app_ids)} 已启用')

    def progress(self, task_ids: tuple[str, ...]) -> list[tuple[str, bool]]:
        """返回这些任务中已启用的 (app_id, 当前周期是否已完成)，完成状态取自运行记录。"""
        result: list[tuple[str, bool]] = []
        for task_id in task_ids:
            spec = self.task(task_id)
            if spec is None:
                continue
            for app_id in spec.default_app_ids:
                if not self.is_app_enabled(app_id):
                    continue
                record = self.ctx.run_context.get_run_record(
                    app_id=app_id, instance_idx=self.ctx.current_instance_idx,
                )
                done = record is not None and record.run_status_under_now == AppRunRecord.STATUS_SUCCESS
                result.append((app_id, done))
        return result

    def get_charge_plan_config(self) -> Any | None:
        if not getattr(self.ctx, 'ready_for_application', True):
            return None
        return self.ctx.run_context.get_config(
            app_id=charge_plan_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )

    def get_coffee_config(self) -> Any | None:
        if not getattr(self.ctx, 'ready_for_application', True):
            return None
        return self.ctx.run_context.get_config(
            app_id=coffee_app_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )

    def _charge_reset_pending(self, config: Any) -> bool:
        """与体力计划启动时的每日重置判断一致。"""
        if not getattr(config, 'daily_reset_plan_times', False):
            return False
        record = self.ctx.run_context.get_run_record(
            app_id=charge_plan_const.APP_ID, instance_idx=self.ctx.current_instance_idx,
        )
        return record is not None and config.last_daily_reset_dt != record.get_current_dt()

    def charge_order(self) -> tuple[OrderStep, OrderStep, OrderStep]:
        cp_cfg = self.get_charge_plan_config()
        order = list(self._app_map())
        coffee_first = True
        if coffee_app_const.APP_ID in order and charge_plan_const.APP_ID in order:
            coffee_first = order.index(coffee_app_const.APP_ID) < order.index(charge_plan_const.APP_ID)
        return charge_order(
            coffee_enabled=self.is_app_enabled(coffee_app_const.APP_ID),
            charge_plan_enabled=self.is_app_enabled(charge_plan_const.APP_ID),
            double_reward=bool(getattr(cp_cfg, 'double_reward', False)),
            plan_list=getattr(cp_cfg, 'plan_list', ()) or (),
            loop=bool(getattr(cp_cfg, 'loop', False)),
            coffee_first=coffee_first,
            coffee_runs_charge_plan=bool(
                getattr(self.get_coffee_config(), 'run_charge_plan_afterwards', False)
            ),
            reset_pending=self._charge_reset_pending(cp_cfg),
        )
