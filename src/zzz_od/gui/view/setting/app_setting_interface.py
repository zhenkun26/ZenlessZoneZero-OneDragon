"""设置主界面（参考 March7thAssistant SettingInterface 重构）。

左侧：标题 + 搜索设置 + 分类列表（消息推送带「已启用 / 未设置」提示）+ 底部「前往一条龙」提示条。
右侧：面包屑（设置 › 分类名）+ 大标题 + 一句话说明 + 现有设置页内容。

保持 `stacked_widget`、`about_interface`、`set_backdrop_mode` 与所有子页面
`objectName` 路由（如 `page:app_setting_interface#setting_custom_interface`）零破坏兼容。
"""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    FluentIcon,
    SearchLineEdit,
    SubtitleLabel,
    isDarkTheme,
    qconfig,
)

from one_dragon.utils.i18_utils import gt
from one_dragon_qt.common.design_tokens import (
    CARD_PADDING,
    CARD_RADIUS,
    CONTROL_RADIUS,
    current_palette,
)
from one_dragon_qt.view.setting.setting_custom_interface import SettingCustomInterface
from one_dragon_qt.view.setting.setting_push_interface import SettingPushInterface
from one_dragon_qt.widgets.base_interface import BaseInterface
from zzz_od.context.zzz_context import ZContext
from zzz_od.gui.view.setting.setting_about_interface import SettingAboutInterface

if sys.platform == 'darwin':
    from zzz_od.macos.desktop import MacSettingEnvInterface as SettingEnvInterface
    from zzz_od.macos.desktop import MacSettingGameInterface as SettingGameInterface
else:
    from one_dragon_qt.view.setting.setting_env_interface import SettingEnvInterface
    from zzz_od.gui.view.setting.setting_game_interface import SettingGameInterface

_CATEGORY_DESCRIPTIONS: dict[str, str] = {
    'game': '系统权限、启动方式以及运行期间的画面与操作参数。',
    'env': '配置运行环境、Python 依赖、代理与基础工具路径。',
    'push': '任务完成或失败时发送通知，启用后可前往各渠道进行测试。',
    'custom': '调整界面语言、明暗主题、自定义背景图与蒙版效果。',
    'about': '查看版本信息、下载队列、项目链接与问题反馈入口。',
}


class _SettingCategoryRow(QFrame):
    """左侧设置分类行（图标 + 名称 + 可选右侧状态提示）。"""

    clicked = Signal(str)

    def __init__(
        self,
        route_key: str,
        title: str,
        icon: FluentIcon,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.route_key = route_key
        self.title = title
        self._icon = icon
        self._selected = False
        self.setObjectName('SettingCategoryRow')
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(10)

        self._icon_lbl = QLabel(self)
        self._icon_lbl.setFixedSize(16, 16)
        layout.addWidget(self._icon_lbl)

        self._title_lbl = QLabel(gt(title), self)
        self._title_lbl.setObjectName('SettingCategoryTitle')
        layout.addWidget(self._title_lbl, 1)

        self._hint_lbl = QLabel('', self)
        self._hint_lbl.setObjectName('SettingCategoryHint')
        self._hint_lbl.setVisible(False)
        layout.addWidget(self._hint_lbl)

        self.refresh_theme()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.route_key)
        super().mousePressEvent(event)

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        self.refresh_theme()

    def set_hint(self, text: str) -> None:
        self._hint_lbl.setText(gt(text) if text else '')
        self._hint_lbl.setVisible(bool(text))

    def refresh_theme(self) -> None:
        dark = isDarkTheme()
        palette = current_palette(dark)
        self._icon_lbl.setPixmap(self._icon.icon().pixmap(16, 16))
        bg = palette.surface if self._selected else 'transparent'
        color = palette.accent_ink if self._selected else palette.text_primary
        weight = '600' if self._selected else '500'
        hover_bg = 'rgba(255, 255, 255, 16)' if dark else 'rgba(0, 0, 0, 8)'
        self.setStyleSheet(
            f"""
            QFrame#SettingCategoryRow {{
                background-color: {bg};
                border-radius: {CONTROL_RADIUS}px;
                border: none;
            }}
            QFrame#SettingCategoryRow:hover {{
                background-color: {bg if self._selected else hover_bg};
            }}
            QLabel {{ background: transparent; border: none; }}
            QLabel#SettingCategoryTitle {{
                color: {color};
                font-size: 13px;
                font-weight: {weight};
            }}
            QLabel#SettingCategoryHint {{
                color: {palette.text_secondary};
                font-size: 11px;
            }}
            """
        )


class _SettingPageHost(BaseInterface):
    """右侧设置页容器：顶部面包屑 + 标题 + 说明，下方挂载现有设置页面。"""

    def __init__(
        self,
        sub_interface: BaseInterface,
        description: str,
        parent=None,
    ) -> None:
        self.sub_interface = sub_interface
        super().__init__(
            object_name=sub_interface.objectName(),
            nav_text_cn=sub_interface.nav_text,
            nav_icon=sub_interface.nav_icon,
            parent=parent,
        )
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(24, 18, 24, 12)
        self._layout.setSpacing(6)

        self._breadcrumb = QLabel(f'{gt("设置")}  ›  {gt(sub_interface.nav_text)}', self)
        self._breadcrumb.setObjectName('SettingBreadcrumb')
        self._title_lbl = QLabel(gt(sub_interface.nav_text), self)
        self._title_lbl.setObjectName('SettingPageTitle')
        self._desc_lbl = QLabel(gt(description), self)
        self._desc_lbl.setObjectName('SettingPageDesc')
        self._desc_lbl.setWordWrap(True)

        self._layout.addWidget(self._breadcrumb)
        self._layout.addWidget(self._title_lbl)
        self._layout.addWidget(self._desc_lbl)
        self._layout.addSpacing(4)
        self._layout.addWidget(sub_interface, 1)

        self._apply_theme()
        qconfig.themeChanged.connect(self._apply_theme)

    def _apply_theme(self, *_args) -> None:
        palette = current_palette(isDarkTheme())
        self._breadcrumb.setStyleSheet(
            f'color: {palette.text_secondary}; font-size: 12px; background: transparent; border: none;'
        )
        self._title_lbl.setStyleSheet(
            f'color: {palette.text_primary}; font-size: 22px; font-weight: 700; background: transparent; border: none;'
        )
        self._desc_lbl.setStyleSheet(
            f'color: {palette.text_secondary}; font-size: 13px; background: transparent; border: none;'
        )

    def on_interface_shown(self) -> None:
        super().on_interface_shown()
        self.sub_interface.on_interface_shown()

    def on_interface_hidden(self) -> None:
        self.sub_interface.on_interface_hidden()
        super().on_interface_hidden()


class AppSettingInterface(BaseInterface):
    """参考 March7thAssistant 的分组设置主界面。"""

    SIDE_PANEL_WIDTH = 232

    def __init__(self, ctx: ZContext, parent=None) -> None:
        self.ctx: ZContext = ctx
        super().__init__(
            object_name='app_setting_interface',
            parent=parent,
            nav_text_cn='设置',
            nav_icon=FluentIcon.SETTING,
        )
        self._backdrop_mode: bool = False
        self._rows: dict[str, _SettingCategoryRow] = {}
        self._row_meta: dict[str, tuple[str, str]] = {}
        self._hosts: dict[str, _SettingPageHost] = {}

        self._shown_host: _SettingPageHost | None = None  # 已触发显示回调、尚未隐藏的子页
        self.stacked_widget = QStackedWidget(self)
        self.stacked_widget.setObjectName('SettingContentStack')

        self._body_layout = QHBoxLayout(self)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(0)

        # 左侧导航栏
        self._side_panel = QWidget(self)
        self._side_panel.setObjectName('SettingSidePanel')
        self._side_panel.setFixedWidth(self.SIDE_PANEL_WIDTH)
        side = QVBoxLayout(self._side_panel)
        side.setContentsMargins(16, 16, 14, 16)
        side.setSpacing(10)

        side.addWidget(SubtitleLabel(gt('设置'), self._side_panel))

        self._search = SearchLineEdit(self._side_panel)
        self._search.setPlaceholderText(gt('搜索设置'))
        self._search.textChanged.connect(self._on_filter_changed)
        side.addWidget(self._search)

        self._list_layout = QVBoxLayout()
        self._list_layout.setContentsMargins(0, 4, 0, 0)
        self._list_layout.setSpacing(2)
        side.addLayout(self._list_layout)
        side.addStretch(1)

        # 底部提示条（仿 March7thAssistant：「每个任务做什么，在『一条龙』页设置。」）
        self._tip_card = QFrame(self._side_panel)
        self._tip_card.setObjectName('SettingTaskTip')
        tl = QVBoxLayout(self._tip_card)
        tl.setContentsMargins(CARD_PADDING - 4, 10, CARD_PADDING - 4, 10)
        tl.setSpacing(6)
        self._tip_text = QLabel(gt('每个任务做什么，在「一条龙」页设置。'), self._tip_card)
        self._tip_text.setObjectName('SettingTipText')
        self._tip_text.setWordWrap(True)
        self._tip_btn = QPushButton(gt('前往一条龙 ›'), self._tip_card)
        self._tip_btn.setObjectName('SettingTipAction')
        self._tip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._tip_btn.setFlat(True)
        self._tip_btn.clicked.connect(self._open_one_dragon)
        tl.addWidget(self._tip_text)
        tl.addWidget(self._tip_btn, 0, Qt.AlignmentFlag.AlignLeft)
        side.addWidget(self._tip_card)

        self._body_layout.addWidget(self._side_panel)
        self._body_layout.addWidget(self.stacked_widget, 1)

        self.create_sub_interface()
        self.stacked_widget.currentChanged.connect(self._on_stack_changed)
        self._apply_theme()
        qconfig.themeChanged.connect(self._apply_theme)

        if self._hosts:
            first_key = next(iter(self._hosts))
            self._select_category(first_key)
        self._refresh_hints()

    def create_sub_interface(self) -> None:
        """注册全部设置子页面，保留既有 objectName 以便搜索与外链跳转。"""
        game_page = SettingGameInterface(ctx=self.ctx)
        env_page = SettingEnvInterface(ctx=self.ctx)
        push_page = SettingPushInterface(ctx=self.ctx)
        custom_page = SettingCustomInterface(ctx=self.ctx)
        self.about_interface = SettingAboutInterface(ctx=self.ctx)

        items = (
            ('game', game_page, FluentIcon.GAME, _CATEGORY_DESCRIPTIONS['game']),
            ('env', env_page, FluentIcon.COMMAND_PROMPT, _CATEGORY_DESCRIPTIONS['env']),
            ('push', push_page, FluentIcon.RINGER, _CATEGORY_DESCRIPTIONS['push']),
            ('custom', custom_page, FluentIcon.PALETTE, _CATEGORY_DESCRIPTIONS['custom']),
            ('about', self.about_interface, FluentIcon.INFO, _CATEGORY_DESCRIPTIONS['about']),
        )
        for key, page, icon, desc in items:
            self._add_setting_page(key, page, icon, desc)

    def _add_setting_page(
        self,
        key: str,
        sub_interface: BaseInterface,
        icon: FluentIcon,
        description: str,
    ) -> None:
        route_key = sub_interface.objectName()
        host = _SettingPageHost(sub_interface, description, parent=self.stacked_widget)
        self._hosts[route_key] = host
        self._row_meta[route_key] = (sub_interface.nav_text, description)
        self.stacked_widget.addWidget(host)

        row = _SettingCategoryRow(route_key, sub_interface.nav_text, icon, self._side_panel)
        row.setProperty('setting_key', key)
        row.clicked.connect(self._select_category)
        self._rows[route_key] = row
        self._list_layout.addWidget(row)

    def _select_category(self, route_key: str) -> None:
        host = self._hosts.get(route_key)
        if host is None:
            return
        for key, row in self._rows.items():
            row.set_selected(key == route_key)
        if self.stacked_widget.currentWidget() is not host:
            self.stacked_widget.setCurrentWidget(host)

    def _on_stack_changed(self, index: int) -> None:
        widget = self.stacked_widget.widget(index)
        if widget is None:
            return
        route_key = widget.objectName()
        for key, row in self._rows.items():
            row.set_selected(key == route_key)
        # 只有本界面在前台时才触发子页回调，切走的子页必须收到隐藏通知
        if self._shown_host is not None and self._shown_host is not widget:
            self._shown_host.on_interface_hidden()
            self._show_host(widget)
        self._refresh_hints()

    def _show_host(self, widget: QWidget | None) -> None:
        self._shown_host = widget if isinstance(widget, _SettingPageHost) else None
        if self._shown_host is not None:
            self._shown_host.on_interface_shown()

    def _on_filter_changed(self, text: str) -> None:
        query = text.strip().lower()
        for route_key, row in self._rows.items():
            title, desc = self._row_meta.get(route_key, ('', ''))
            visible = not query or query in title.lower() or query in desc.lower()
            row.setVisible(visible)

    def _refresh_hints(self) -> None:
        # 本页配置的是推送渠道；「应用通知」总开关默认打开，不能说明渠道可用
        enabled = self.ctx.ready_for_application and self.ctx.push_service.has_configured_channel()
        for row in self._rows.values():
            if row.property('setting_key') == 'push':
                row.set_hint('已启用' if enabled else '未设置')

    def _open_one_dragon(self) -> None:
        win = self.window()
        nav = getattr(win, 'navigate', None)
        if callable(nav):
            nav('page:one_dragon_interface')

    def set_backdrop_mode(self, enabled: bool) -> None:
        self._backdrop_mode = enabled
        self._body_layout.setSpacing(CARD_RADIUS if enabled else 0)
        self._body_layout.setContentsMargins(0, 0, 0, 11 if enabled else 0)
        self._apply_theme()

    def _apply_theme(self, *_args) -> None:
        dark = isDarkTheme()
        palette = current_palette(dark)
        tip_bg = 'rgba(31, 43, 58, 178)' if dark else 'rgba(232, 243, 255, 196)'

        if self._backdrop_mode:
            card_bg = 'rgba(39, 39, 39, 153)' if dark else 'rgba(255, 255, 255, 153)'
            card_border = 'rgba(255, 255, 255, 13)' if dark else 'rgba(0, 0, 0, 13)'
            side_style = (
                f'background-color: {card_bg};'
                f'border: 1px solid {card_border}; border-radius: {CARD_RADIUS}px;'
            )
            self.stacked_widget.setStyleSheet(f'QStackedWidget#SettingContentStack {{ {side_style} }}')
        else:
            side_style = (
                f'background-color: {palette.surface_subtle};'
                f'border-right: 1px solid {palette.border};'
            )
            self.stacked_widget.setStyleSheet('')

        self._side_panel.setStyleSheet(
            f"""
            QWidget#SettingSidePanel {{ {side_style} }}
            QFrame#SettingTaskTip {{
                background-color: {tip_bg};
                border: none;
                border-radius: 8px;
            }}
            QLabel#SettingTipText {{
                color: {palette.text_primary};
                font-size: 12px;
                background: transparent;
                border: none;
            }}
            QPushButton#SettingTipAction {{
                color: {palette.accent_ink};
                background: transparent;
                border: none;
                padding: 0;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton#SettingTipAction:hover {{
                text-decoration: underline;
            }}
            """
        )
        for row in self._rows.values():
            row.refresh_theme()

    def on_interface_shown(self) -> None:
        super().on_interface_shown()
        self._refresh_hints()
        self._show_host(self.stacked_widget.currentWidget())

    def on_interface_hidden(self) -> None:
        if self._shown_host is not None:
            self._shown_host.on_interface_hidden()
            self._shown_host = None
        super().on_interface_hidden()
