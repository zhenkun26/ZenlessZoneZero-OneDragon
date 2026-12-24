"""云游戏使用应用内的运行按钮，不注册全局键鼠监听。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from zzz_od.context.zzz_context import ZContext
from zzz_od.macos.run_context import MacRunContext

if TYPE_CHECKING:
    from zzz_od.controller.zzz_pc_controller import ZPcController


class MacCloudContext(ZContext):
    fixed_cloud_client = True
    supports_gpu_inference = False
    mac_native_battle: bool = True
    run_context: MacRunContext

    def _create_run_context(self) -> MacRunContext:
        return MacRunContext(self)

    def init_others(self) -> None:
        """无需初始化遥测。松键必须同步完成，不能交给异步状态通知。"""

    def _start_btn_listener(self) -> None:
        """保留应用内运行和停止按钮，避免编辑器快捷键触发截图或修改剪贴板。"""

    @property
    def key_start_running(self) -> str:
        return ''

    @property
    def key_stop_running(self) -> str:
        return ''

    def _release_inputs(self, _event: object) -> None:
        """仅供直接请求临时清理；延迟到达的历史事件不得操作当前控制器。"""
        if _event is None:
            self.controller.btn_controller.reset()

    def create_pc_controller(self) -> ZPcController:
        # 在父类把新控制器公布给其他线程之前关闭输入。
        controller = super().create_pc_controller()
        controller.btn_controller.suspend()
        return controller

    def init_controller(self) -> None:
        with self.run_context.controller_change():
            super().init_controller()
            if self.controller is None:
                raise RuntimeError('请使用国服 PC 配置运行云游戏')

    def after_app_shutdown(self) -> None:
        # 父类在运行槽之前关闭事件池，先使输入失效并封闭尚未到达的结束通知。
        try:
            self.run_context.after_app_shutdown()
        finally:
            super().after_app_shutdown()
