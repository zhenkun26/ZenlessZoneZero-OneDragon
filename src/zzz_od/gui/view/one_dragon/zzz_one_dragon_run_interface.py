from PySide6.QtCore import Signal

from one_dragon.base.operation.application.application_group_config import (
    ApplicationGroupConfigItem,
)
from one_dragon_qt.view.one_dragon.one_dragon_run_interface import OneDragonRunInterface
from zzz_od.context.zzz_context import ZContext


class ZOneDragonRunInterface(OneDragonRunInterface):

    task_state_changed = Signal()  # 用户在本页改了启停或顺序

    def __init__(self, ctx: ZContext, parent=None):
        self.ctx: ZContext = ctx
        OneDragonRunInterface.__init__(
            self,
            ctx=ctx,
            parent=parent,
            help_url='https://one-dragon.com/zzz/zh/feat/feat_one_dragon/onedragon.html',
        )

    def refresh(self) -> None:
        """其他入口改了启停后同步应用列表。首次显示前还没有列表，无需处理。"""
        if self.config is not None:
            self._refresh_app_config()

    def on_app_switch_run(self, app_id: str, value: bool) -> None:
        super().on_app_switch_run(app_id, value)
        self.task_state_changed.emit()

    def _on_app_list_changed(self, new_app_list: list[ApplicationGroupConfigItem]) -> None:
        super()._on_app_list_changed(new_app_list)
        self.task_state_changed.emit()
