"""Cocoa 桌面进程的权限展示和前台生命周期。"""

from concurrent.futures import Future
from threading import Lock, current_thread, main_thread

import AppKit
from PySide6.QtCore import QCoreApplication, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QWidget
from qfluentwidgets import FluentIcon, PushButton, SettingCardGroup

from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from one_dragon_qt.view.setting.setting_env_interface import SettingEnvInterface
from one_dragon_qt.widgets.column import Column
from one_dragon_qt.widgets.setting_card.combo_box_setting_card import (
    ComboBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.expand_setting_card_group import (
    ExpandSettingCardGroup,
)
from one_dragon_qt.widgets.setting_card.push_setting_card import PushSettingCard
from one_dragon_qt.widgets.setting_card.spin_box_setting_card import SpinBoxSettingCard
from one_dragon_qt.widgets.setting_card.switch_setting_card import SwitchSettingCard
from zzz_od.config.game_config import LauncherTypeEnum
from zzz_od.gui.view.setting.setting_game_interface import SettingGameInterface
from zzz_od.macos.context import MacCloudContext
from zzz_od.macos.focus_watch import FocusWatch
from zzz_od.macos.permissions import describe_permissions, read_permissions
from zzz_od.macos.window import BUNDLE_ID

_PRIVACY_PANES = {
    '辅助功能': 'Privacy_Accessibility',
    '屏幕录制': 'Privacy_ScreenCapture',
    '模拟输入': 'Privacy_Accessibility',
    '输入监控': 'Privacy_ListenEvent',
}


class MacDesktopContext(MacCloudContext):
    def __init__(self):
        super().__init__()
        self._listener_lock = Lock()
        self._focus_watch: FocusWatch | None = None

    def init_controller(self) -> None:
        # 父类在启动常规监听器前就会发布 ready，先完成失焦保护注册。
        self._ensure_focus_watch()
        super().init_controller()

    def _ensure_focus_watch(self) -> None:
        with self._listener_lock:
            if self._btn_listener_closed:
                raise RuntimeError('应用已退出，拒绝重新注册观察器')
            if self._focus_watch is None:
                self._focus_watch = FocusWatch(AppKit, self.run_context, BUNDLE_ID)

    def create_pc_controller(self):
        # 仅 pynput 构造时读取 Carbon 键盘布局需要主线程。OCR 下载确认必须在后台等待。
        create = super().create_pc_controller
        if current_thread() is main_thread():
            return create()
        app = QCoreApplication.instance()
        if app is None or app.closingDown():
            raise RuntimeError('桌面应用未运行，无法初始化键盘控制器')

        result = Future()

        def build():
            if not result.set_running_or_notify_cancel():
                return
            try:
                result.set_result(create())
            except Exception as exc:
                result.set_exception(exc)

        QTimer.singleShot(0, app, build)
        try:
            return result.result(timeout=30)
        except TimeoutError:
            # 界面已退出时不再执行排队中的构造请求。
            result.cancel()
            raise

    def _start_btn_listener(self):
        # Cocoa 启动时尝试建立一个未授权的系统事件监听会弹出系统对话框。
        permissions = read_permissions()
        log.info('桌面界面权限　%s', describe_permissions(permissions))
        if not self._btn_listener_closed:
            self._ensure_focus_watch()

    @staticmethod
    def can_record_key(permissions: dict[str, bool]) -> bool:
        # 只允许用户点选具体键位时临时录制，刷新权限不能启动常驻监听。
        return permissions['辅助功能'] and permissions['输入监控']

    def _stop_btn_listener(self) -> None:
        with self._listener_lock:
            if self._focus_watch is not None:
                self._focus_watch.close()
                self._focus_watch = None
            super()._stop_btn_listener()


class MacSettingEnvInterface(SettingEnvInterface):
    def get_content_widget(self) -> QWidget:
        content = super().get_content_widget()
        self.screenshot_method_opt.hide()  # 云客户端固定使用原生截图。
        self._python_group.hide()  # Conda 依赖由项目安装脚本管理。
        return content

    def _init_python_group(self) -> SettingCardGroup:
        self._python_group = super()._init_python_group()
        return self._python_group

    def _init_key_group(self) -> SettingCardGroup:
        self.key_group = super()._init_key_group()
        return self.key_group

    def on_interface_shown(self) -> None:
        super().on_interface_shown()
        self.key_group.setEnabled(False)
        self.key_group.hide()
        self.help_opt.setContent('全局快捷键已关闭。请用应用内按钮暂停或停止。点击恢复后请切回游戏，再次点击可取消。')


class MacSettingGameInterface(SettingGameInterface):
    def get_content_widget(self) -> QWidget:
        content = Column()

        # 系统权限
        perm_group = SettingCardGroup(gt('系统权限'))
        self.permissions = DesktopPermissionCard(self.ctx)
        perm_group.addSettingCard(self.permissions)
        content.add_widget(perm_group)

        # 启动器与更新（待验证）
        compat_group = SettingCardGroup(gt('兼容预留'))
        self._launcher_group = ExpandSettingCardGroup(
            icon=FluentIcon.UPDATE,
            title='通过启动器更新游戏',
            content='待验证（目前还在开发）',
        )
        self.update_via_launcher_switch = SwitchSettingCard(
            icon=FluentIcon.UPDATE,
            title='通过启动器更新游戏',
        )
        self._launcher_group.addHeaderWidget(self.update_via_launcher_switch.btn)

        self.launcher_path_card = PushSettingCard(
            icon=FluentIcon.FOLDER,
            title='启动器路径',
            text='选择',
            content='未设置',
        )
        self.launcher_path_card.clicked.connect(self._choose_launcher_path)
        self._launcher_group.addSettingCard(self.launcher_path_card)

        self.launcher_type_opt = ComboBoxSettingCard(
            icon=FluentIcon.GAME,
            title='启动器类型',
            options_enum=LauncherTypeEnum,
        )
        self._launcher_group.addSettingCard(self.launcher_type_opt)

        self.update_game_timeout_opt = SpinBoxSettingCard(
            icon=FluentIcon.STOP_WATCH,
            title='更新游戏超时时间（时）',
            minimum=1,
            maximum=24,
        )
        self._launcher_group.addSettingCard(self.update_game_timeout_opt)
        compat_group.addSettingCard(self._launcher_group)
        content.add_widget(compat_group)

        # 按键设置
        key_group = SettingCardGroup(gt('按键设置'))
        self._keyboard_group = self._get_keyboard_group()
        self.permissions.key_recording_available.connect(self._keyboard_group.setEnabled)
        key_group.addSettingCard(self._keyboard_group)
        content.add_widget(key_group)

        content.add_stretch(1)
        return content

    def _bind_game_settings(self) -> None:
        cfg = self.ctx.game_config
        self.update_via_launcher_switch.init_with_adapter(cfg.get_prop_adapter('update_via_launcher'))
        self.launcher_type_opt.init_with_adapter(cfg.get_prop_adapter('launcher_title_name'))
        self.update_game_timeout_opt.init_with_adapter(cfg.get_prop_adapter('update_game_timeout'))

        self.launcher_path_card.setContent(cfg.launcher_path or gt('未设置'))
        self._bind_keyboard_settings()
        self.permissions.refresh()

    def _choose_launcher_path(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            gt('选择启动器路径'),
            '',
            gt('应用或脚本 (*.app *.exe *.bat *.cmd *.ps1)'),
        )
        if not path:
            return
        self.ctx.game_config.launcher_path = path
        self.launcher_path_card.setContent(path)


class DesktopPermissionCard(PushSettingCard):
    key_recording_available = Signal(bool)

    def __init__(self, ctx: MacDesktopContext):
        super().__init__(icon=FluentIcon.SETTING, title='当前桌面应用的系统权限', text='刷新')
        self.ctx = ctx
        self.pane = None
        self.privacy_button = PushButton('打开系统设置', self)
        self.hBoxLayout.insertWidget(self.hBoxLayout.indexOf(self.button), self.privacy_button)
        self.privacy_button.clicked.connect(self._open_privacy)
        self.clicked.connect(self.refresh)

    def refresh(self):
        permissions = read_permissions()
        self.setContent(describe_permissions(permissions))
        self.pane = next((_PRIVACY_PANES[k] for k, v in permissions.items() if not v), None)
        self.privacy_button.setVisible(self.pane is not None)
        self.key_recording_available.emit(self.ctx.can_record_key(permissions))

    def _open_privacy(self):
        if self.pane:
            QDesktopServices.openUrl(QUrl(f'x-apple.systempreferences:com.apple.preference.security?{self.pane}'))
