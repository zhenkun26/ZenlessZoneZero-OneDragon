from PySide6.QtCore import QSize, Signal
from PySide6.QtGui import QIcon, Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    FluentIconBase,
    Pivot,
    SearchLineEdit,
    SubtitleLabel,
    isDarkTheme,
    qconfig,
    qrouter,
)

from one_dragon_qt.common.card_state import filter_master_items
from one_dragon_qt.common.design_tokens import (
    CARD_RADIUS,
    CONTROL_RADIUS,
    current_palette,
)
from one_dragon_qt.widgets.base_interface import BaseInterface
from one_dragon_qt.widgets.page_stack_wrapper import PageStackWrapper


class PivotNavigatorInterface(BaseInterface):
    """多子页面容器基类，默认使用 Master-Detail 布局。

    兼容性约定：
    - 保留 `self.pivot`（在 Master-Detail 模式下隐藏但保持状态同步），
      保证既有外部调用与路由逻辑零破坏。
    - 保留 `self.stacked_widget`、`PageStackWrapper`、`push_setting_interface`、
      `pop_setting_interface`、`reset_all_setting_interfaces`、`secondary_state_changed`。
    - 当子页面数量 `< 2`（例如单页的 `ResourceManagerInterface`）时自动隐藏左侧列表栏，
      避免浪费横向空间；数量 `>= 4` 时自动显示筛选搜索框。
    """

    # 当二级页面状态变化时发射：True=有二级页面, False=无
    secondary_state_changed = Signal(bool)

    MASTER_PANEL_WIDTH = 216
    SHOW_PANEL_MIN_ITEMS = 2
    SHOW_SEARCH_MIN_ITEMS = 4
    # 与首页「总览」保持一致：背景叠加 15% 蒙版，面板表面 60% 不透明
    BACKDROP_PANEL_ALPHA = 0.6

    def __init__(
        self,
        object_name: str,
        nav_text_cn: str,
        nav_icon: FluentIconBase | QIcon | str,
        parent=None,
        layout_mode: str = 'master_detail',
    ):
        BaseInterface.__init__(
            self,
            object_name=object_name,
            parent=parent,
            nav_text_cn=nav_text_cn,
            nav_icon=nav_icon,
        )
        self.layout_mode = layout_mode
        self._last_stack_idx: int = 0
        self._page_wrappers: dict[str, PageStackWrapper] = {}
        self._route_widgets: dict[str, QWidget] = {}
        self._route_items: list[tuple[str, str]] = []
        self._route_interfaces: dict[str, BaseInterface] = {}

        # 保留 pivot 引用（Master-Detail 模式下隐藏但保持同步）
        self.pivot = Pivot(self)
        self.stacked_widget = QStackedWidget(self)

        self.v_box_layout = QVBoxLayout(self)
        self.v_box_layout.setSpacing(0)
        self.v_box_layout.setContentsMargins(0, 0, 0, 0)

        self._master_panel: QWidget | None = None
        self._master_search: SearchLineEdit | None = None
        self._master_list: QListWidget | None = None
        self._body_layout: QHBoxLayout | None = None
        self._backdrop_mode: bool = False

        if self.layout_mode == 'master_detail':
            self.pivot.hide()
            body_layout = QHBoxLayout()
            body_layout.setContentsMargins(0, 0, 0, 0)
            body_layout.setSpacing(0)

            self._master_panel = QWidget(self)
            self._master_panel.setObjectName('MasterSidePanel')
            self._master_panel.setFixedWidth(self.MASTER_PANEL_WIDTH)
            panel_layout = QVBoxLayout(self._master_panel)
            panel_layout.setContentsMargins(12, 16, 12, 12)
            panel_layout.setSpacing(10)

            title_label = SubtitleLabel(self.nav_text, self._master_panel)
            panel_layout.addWidget(title_label)

            self._master_search = SearchLineEdit(self._master_panel)
            self._master_search.setPlaceholderText(f'筛选{self.nav_text}')
            self._master_search.textChanged.connect(self._on_master_filter_changed)
            self._master_search.hide()
            panel_layout.addWidget(self._master_search)

            self._master_list = QListWidget(self._master_panel)
            self._master_list.setObjectName('MasterNavList')
            self._master_list.setFrameShape(QListWidget.Shape.NoFrame)
            self._master_list.setIconSize(QSize(16, 16))
            self._master_list.currentItemChanged.connect(self._on_master_item_changed)
            panel_layout.addWidget(self._master_list, 1)

            self._body_layout = body_layout
            body_layout.addWidget(self._master_panel)
            body_layout.addWidget(self.stacked_widget, 1)
            self.v_box_layout.addLayout(body_layout, 1)
            self._apply_master_theme()
            qconfig.themeChanged.connect(self._apply_master_theme)
        else:
            self.v_box_layout.addWidget(self.pivot, 0, Qt.AlignmentFlag.AlignLeft)
            self.v_box_layout.addWidget(self.stacked_widget)

        self.create_sub_interface()
        self._update_master_chrome()
        if self.stacked_widget.currentWidget() is not None:
            qrouter.setDefaultRouteKey(
                self.stacked_widget,
                self.stacked_widget.currentWidget().objectName(),
            )
            self._sync_master_selection(self.stacked_widget.currentWidget().objectName())
        self.stacked_widget.currentChanged.connect(self.on_current_index_changed)

    def _apply_master_theme(self, *_args) -> None:
        if self._master_panel is None or self._master_list is None:
            return
        # FluentIcon 生成 QIcon 时就固定了明暗版本，切换主题后需要重新生成
        for row in range(self._master_list.count()):
            item = self._master_list.item(row)
            sub_interface = self._route_interfaces[item.data(Qt.ItemDataRole.UserRole)]
            item.setIcon(self._icon_for_sub_interface(sub_interface))
        palette = current_palette(isDarkTheme())
        if self._backdrop_mode:
            dark = isDarkTheme()
            card_bg = 'rgba(39, 39, 39, 153)' if dark else 'rgba(255, 255, 255, 153)'
            card_border = 'rgba(255, 255, 255, 13)' if dark else 'rgba(0, 0, 0, 13)'
            panel_style = (
                f'background-color: {card_bg};'
                f'border: 1px solid {card_border}; border-radius: {CARD_RADIUS}px;'
            )
            self.stacked_widget.setStyleSheet(f'QStackedWidget#PivotContent {{ {panel_style} }}')
        else:
            panel_style = f'background-color: {palette.surface_subtle}; border-right: 1px solid {palette.border};'
            self.stacked_widget.setStyleSheet('')
        self._master_panel.setStyleSheet(
            f"""
            QWidget#MasterSidePanel {{ {panel_style} }}
            QListWidget#MasterNavList {{
                background: transparent;
                outline: none;
            }}
            QListWidget#MasterNavList::item {{
                padding: 8px 10px;
                margin-bottom: 2px;
                border-radius: {CONTROL_RADIUS}px;
                color: {palette.text_primary};
            }}
            QListWidget#MasterNavList::item:hover {{
                background-color: {palette.surface};
            }}
            QListWidget#MasterNavList::item:selected {{
                background-color: {palette.surface};
                color: {palette.accent_ink};
                font-weight: 600;
            }}
            """
        )

    def set_backdrop_mode(self, enabled: bool) -> None:
        """下层有背景图时改用半透明面板，保证左侧列表和内容文字可读。"""
        if self._body_layout is None:
            return
        self._backdrop_mode = enabled
        self.stacked_widget.setObjectName('PivotContent')
        self._body_layout.setSpacing(CARD_RADIUS if enabled else 0)
        self._body_layout.setContentsMargins(0, 0, 0, 11 if enabled else 0)
        self._apply_master_theme()

    def _update_master_chrome(self) -> None:
        if self._master_panel is None or self._master_search is None:
            return
        count = len(self._route_items)
        self._master_panel.setVisible(count >= self.SHOW_PANEL_MIN_ITEMS)
        self._master_search.setVisible(count >= self.SHOW_SEARCH_MIN_ITEMS)

    def _on_master_filter_changed(self, text: str) -> None:
        if self._master_list is None:
            return
        visible_keys = set(filter_master_items(self._route_items, text))
        for row in range(self._master_list.count()):
            item = self._master_list.item(row)
            key = item.data(Qt.ItemDataRole.UserRole)
            item.setHidden(key not in visible_keys)

    def _on_master_item_changed(
        self,
        current: QListWidgetItem | None,
        _previous: QListWidgetItem | None = None,
    ) -> None:
        if current is None:
            return
        route_key = current.data(Qt.ItemDataRole.UserRole)
        widget = self._route_widgets.get(route_key)
        if widget is not None and self.stacked_widget.currentWidget() is not widget:
            self.stacked_widget.setCurrentWidget(widget)

    def _sync_master_selection(self, route_key: str) -> None:
        if self._master_list is None:
            return
        for row in range(self._master_list.count()):
            item = self._master_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == route_key:
                self._master_list.blockSignals(True)
                self._master_list.setCurrentRow(row)
                self._master_list.blockSignals(False)
                break

    @staticmethod
    def _icon_for_sub_interface(sub_interface: BaseInterface) -> QIcon:
        nav_icon = getattr(sub_interface, 'nav_icon', None)
        if isinstance(nav_icon, QIcon):
            return nav_icon
        if nav_icon is not None and hasattr(nav_icon, 'icon'):
            try:
                return nav_icon.icon()
            except Exception:
                return QIcon()
        return QIcon()

    def add_sub_interface(
        self,
        sub_interface: BaseInterface,
        enable_page_stack: bool = False,
    ) -> None:
        if enable_page_stack:
            wrapper = PageStackWrapper(sub_interface, self.stacked_widget)
            self._page_wrappers[sub_interface.objectName()] = wrapper
            actual_widget = wrapper
        else:
            actual_widget = sub_interface

        route_key = sub_interface.objectName()
        self._route_widgets[route_key] = actual_widget
        self._route_interfaces[route_key] = sub_interface
        self._route_items.append((route_key, sub_interface.nav_text))
        self.stacked_widget.addWidget(actual_widget)

        self.pivot.addItem(
            routeKey=route_key,
            text=sub_interface.nav_text,
            onClick=lambda _checked=False, w=actual_widget: self.stacked_widget.setCurrentWidget(w),
        )

        if self._master_list is not None:
            item = QListWidgetItem(
                self._icon_for_sub_interface(sub_interface),
                sub_interface.nav_text,
            )
            item.setData(Qt.ItemDataRole.UserRole, route_key)
            self._master_list.addItem(item)

        if self.stacked_widget.currentWidget() is None:
            self.stacked_widget.setCurrentWidget(actual_widget)
        if self.pivot.currentItem() is None:
            self.pivot.setCurrentItem(route_key)
        self._update_master_chrome()

    def create_sub_interface(self):
        """
        创建下面的子页面
        :return:
        """
        pass

    def on_current_index_changed(self, index: int) -> None:
        if index != self._last_stack_idx:
            last_widget = self.stacked_widget.widget(self._last_stack_idx)
            if isinstance(last_widget, PageStackWrapper | BaseInterface):
                last_widget.on_interface_hidden()
            self._last_stack_idx = index

        current_widget = self.stacked_widget.widget(index)
        route_key = current_widget.objectName()
        self.pivot.setCurrentItem(route_key)
        self._sync_master_selection(route_key)
        qrouter.push(self.stacked_widget, route_key)

        # 通知二级页面状态
        if isinstance(current_widget, PageStackWrapper):
            self.secondary_state_changed.emit(current_widget.is_secondary_shown)
        else:
            self.secondary_state_changed.emit(False)

        if isinstance(current_widget, PageStackWrapper | BaseInterface):
            current_widget.on_interface_shown()

    def on_interface_shown(self) -> None:
        """子界面显示时 进行初始化"""
        current_widget = self.stacked_widget.currentWidget()
        if isinstance(current_widget, PageStackWrapper | BaseInterface):
            current_widget.on_interface_shown()

    def on_interface_hidden(self) -> None:
        """子界面隐藏时的回调"""
        current_widget = self.stacked_widget.currentWidget()
        if isinstance(current_widget, PageStackWrapper | BaseInterface):
            current_widget.on_interface_hidden()

    def push_setting_interface(self, title: str, content: QWidget) -> None:
        """在当前子页面的 PageStackWrapper 中推入二级设置界面。"""
        current_widget = self.stacked_widget.currentWidget()
        if isinstance(current_widget, PageStackWrapper):
            current_widget.push_setting(title, content)
            self.secondary_state_changed.emit(True)

    def pop_setting_interface(self) -> None:
        """重置当前子页面的 PageStackWrapper 到根页面。"""
        current_widget = self.stacked_widget.currentWidget()
        if isinstance(current_widget, PageStackWrapper):
            current_widget.reset_to_root()
            self.secondary_state_changed.emit(False)

    def reset_all_setting_interfaces(self) -> None:
        """把所有子页面的二级设置界面重置回根页面。"""
        current_wrapper: QWidget | None = (
            self.stacked_widget.currentWidget() if self.isVisible() else None
        )
        reset_any: bool = False
        for wrapper in self._page_wrappers.values():
            if wrapper.is_secondary_shown:
                wrapper.reset_to_root(notify_shown=wrapper is current_wrapper)
                reset_any = True
        if reset_any:
            self.secondary_state_changed.emit(False)
