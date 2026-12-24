from typing import ClassVar

from one_dragon.base.operation.application.application_group_config import (
    ApplicationGroupConfig,
)
from one_dragon.base.operation.application_base import Application
from one_dragon.base.operation.one_dragon_context import OneDragonContext
from one_dragon.base.operation.operation import Operation
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log


class GroupApplication(Application):

    STATUS_ALL_DONE: ClassVar[str] = '全部结束'
    STATUS_NEXT: ClassVar[str] = '下一个'

    def __init__(
        self,
        ctx: OneDragonContext,
        group_id: str,
        op_to_enter_game: Operation | None = None,
        op_to_recover: Operation | None = None,
    ) -> None:
        """
        Args:
            op_to_recover: 某个应用失败后，跑下一个应用前把画面恢复到通用起点（如大世界）的指令。
                恢复失败则停止整组：画面处于未知状态时继续跑，后续应用会从错误画面开始接连失败。
                不传则失败后直接跑下一个应用。
        """
        Application.__init__(
            self,
            ctx=ctx,
            app_id=f'group_{group_id}',
            op_name=f'{gt("执行应用组")} {group_id}',
            op_to_enter_game=op_to_enter_game,
            use_factory_run_record=False,
        )
        self._group_id: str = group_id
        self._op_to_recover: Operation | None = op_to_recover

        self._group_config: ApplicationGroupConfig | None = None
        self._current_app_idx: int = 0  # 当前运行的app 下标
        self._fail_app_idx_list: list[int] = []  # 失败的app下标 未实现重试功能

    @operation_node(name='获取应用组配置', is_start_node=True)
    def get_group_config(self) -> OperationRoundResult:
        """
        找出需要运行的app
        """
        self._group_config = self.ctx.app_group_manager.get_group_config(
            instance_idx=self.ctx.current_instance_idx,
            group_id=self._group_id,
        )
        if self._group_config is None:
            return self.round_fail(status=f"未找到应用组 {self._group_id}")

        self._current_app_idx = 0
        return self.round_success()

    @node_from(from_name='获取应用组配置')
    @node_from(from_name='执行应用')  # STATUS_ALL_DONE 以外的情况，都需要继续循环
    @operation_node(name='执行应用')
    def run_app(self) -> OperationRoundResult:
        """
        运行任务
        :return:
        """

        if self._current_app_idx < 0 or self._current_app_idx >= len(self._group_config.app_list):
            return self.round_success(status=GroupApplication.STATUS_ALL_DONE)

        config_item = self._group_config.app_list[self._current_app_idx]
        app = self.ctx.run_context.get_application(
            app_id=config_item.app_id,
            instance_idx=self.ctx.current_instance_idx,
            group_id=self._group_id,
        )
        self._current_app_idx += 1
        if app is None:
            return self.round_fail(status=f"未找到应用 {config_item.app_id}")
        if not config_item.enabled:
            return self.round_success(status=f'应用未启用 {app.op_name}')
        run_record = self.ctx.run_context.get_run_record(
            app_id=app.app_id,
            instance_idx=self.ctx.current_instance_idx,
        )
        # 一条龙应用默认有每日记录；非一条龙应用可以没有记录。
        if run_record is not None:
            run_record.check_and_update_status()
            if run_record.is_done:
                return self.round_success(status=f'应用已完成 {app.op_name}')

        old_group_id = self.ctx.run_context.current_group_id
        old_app_id = self.ctx.run_context.current_app_id
        self.ctx.run_context.current_group_id = self._group_id
        self.ctx.run_context.current_app_id = app.app_id

        app_result = app.execute()

        self.ctx.run_context.current_group_id = old_group_id
        self.ctx.run_context.current_app_id = old_app_id

        if not app_result.success:
            self._fail_app_idx_list.append(self._current_app_idx - 1)
            if not self._recover_after_fail():
                return self.round_fail(status=f'{app.op_name} 失败后无法恢复画面，停止运行')

        return self.round_success(status=GroupApplication.STATUS_NEXT)

    def _recover_after_fail(self) -> bool:
        """应用失败后恢复画面。用户手动停止时不恢复，交给执行循环按停止收尾。"""
        if self._op_to_recover is None or self.ctx.run_context.is_context_stop:
            return True
        result = self._op_to_recover.execute()
        if not result.success:
            log.error('应用失败后无法恢复画面，停止本轮 %s', result.status)
        return result.success

    @node_from(from_name='执行应用', status=STATUS_ALL_DONE)
    @operation_node(name='所有应用完成后')
    def after_all_done(self) -> OperationRoundResult:
        return self.round_success(status=GroupApplication.STATUS_ALL_DONE)
