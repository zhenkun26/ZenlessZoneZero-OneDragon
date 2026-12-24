"""「一条龙」分组 Master-Detail 主界面（Phase 5）。

左侧按「总控 / 每日 · 体力 / 每日 · 常规 / 每日 · 领奖与整理 / 每周 / 收尾 / 工具」分组，
每项显示状态标签与启停开关；右侧使用懒加载字典按需创建任务页。

所有模块行均显示面向用户的中文名称与简洁说明（不暴露底层 app_id），并支持直接打开
对应模块的现有设置弹窗/页面；旧版零号空洞「枯萎之都」默认折叠收起。
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    FluentIcon,
    PrimaryPushButton,
    SubtitleLabel,
    SwitchButton,
    ToolButton,
    isDarkTheme,
    qconfig,
)

from one_dragon.base.config.config_item import ConfigItem
from one_dragon.base.operation.application import application_const
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from one_dragon_qt.common.design_tokens import (
    CARD_PADDING,
    CARD_RADIUS,
    CARD_SPACING,
    CONTROL_RADIUS,
    current_palette,
)
from one_dragon_qt.utils.config_utils import get_prop_adapter
from one_dragon_qt.widgets.base_interface import BaseInterface
from one_dragon_qt.widgets.combo_box import ComboBox
from one_dragon_qt.widgets.page_stack_wrapper import PageStackWrapper
from one_dragon_qt.windows.main_app_window_base import MainAppWindowBase
from zzz_od.application.daily_signin import daily_signin_const
from zzz_od.context.zzz_context import ZContext
from zzz_od.gui.view.one_dragon.charge_and_growth_interface import (
    ChargeAndGrowthInterface,
)
from zzz_od.gui.view.one_dragon.mouse_sensitivity_checker_interface import (
    MouseSensitivityCheckerInterface,
)
from zzz_od.gui.view.one_dragon.one_dragon_catalog import (
    TASKS_BY_ID,
    OneDragonTaskSpec,
    app_display_info,
)
from zzz_od.gui.view.one_dragon.one_dragon_task_model import OneDragonTaskModel
from zzz_od.gui.view.one_dragon.predefined_team_interface import PredefinedTeamInterface
from zzz_od.gui.view.one_dragon.zzz_one_dragon_run_interface import (
    ZOneDragonRunInterface,
)


def _fluent_icon(name: str) -> FluentIcon:
    return getattr(FluentIcon, name, FluentIcon.APPLICATION)


class _TaskGroupNavRow(QFrame):
    """左侧分组列表中的单个任务行（图标 + 名称 + 状态 + 可选开关）。"""

    clicked = Signal(str)
    toggled = Signal(str, bool)

    def __init__(self, spec: OneDragonTaskSpec, parent=None) -> None:
        super().__init__(parent)
        self.spec = spec
        self.setObjectName('OneDragonNavRow')
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._selected = False

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 7, 8, 7)
        layout.setSpacing(8)

        self._icon_lbl = QLabel(self)
        self._icon_lbl.setFixedSize(16, 16)
        layout.addWidget(self._icon_lbl)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)
        self._name_lbl = QLabel(gt(spec.name), self)
        self._name_lbl.setObjectName('OneDragonNavName')
        self._status_lbl = QLabel('', self)
        self._status_lbl.setObjectName('OneDragonNavStatus')
        text_col.addWidget(self._name_lbl)
        text_col.addWidget(self._status_lbl)
        layout.addLayout(text_col, 1)

        self._switch: SwitchButton | None = None
        if spec.has_switch:
            self._switch = SwitchButton(self)
            self._switch.setOnText('')
            self._switch.setOffText('')
            self._switch.checkedChanged.connect(
                lambda checked, tid=spec.id: self.toggled.emit(tid, checked)
            )
            layout.addWidget(self._switch)

        self.refresh_theme()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.spec.id)
        super().mousePressEvent(event)

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        self.refresh_theme()

    def set_state(self, enabled: bool, status_text: str) -> None:
        self._status_lbl.setText(gt(status_text))
        if self._switch is not None:
            self._switch.blockSignals(True)
            self._switch.setChecked(enabled)
            self._switch.blockSignals(False)

    def refresh_theme(self) -> None:
        dark = isDarkTheme()
        palette = current_palette(dark)
        self._icon_lbl.setPixmap(_fluent_icon(self.spec.icon_name).icon().pixmap(16, 16))
        bg = palette.surface if self._selected else 'transparent'
        name_color = palette.accent_ink if self._selected else palette.text_primary
        weight = '600' if self._selected else '500'
        hover_bg = 'rgba(255, 255, 255, 16)' if dark else 'rgba(0, 0, 0, 8)'
        self.setStyleSheet(
            f"""
            QFrame#OneDragonNavRow {{
                background-color: {bg};
                border-radius: {CONTROL_RADIUS}px;
                border: none;
            }}
            QFrame#OneDragonNavRow:hover {{
                background-color: {bg if self._selected else hover_bg};
            }}
            QLabel {{ background: transparent; border: none; }}
            QLabel#OneDragonNavName {{
                color: {name_color};
                font-size: 13px;
                font-weight: {weight};
            }}
            QLabel#OneDragonNavStatus {{
                color: {palette.text_secondary};
                font-size: 11px;
            }}
            """
        )


class _BatchTaskPage(BaseInterface):
    """分组任务详情页：展示面向用户的模块名称、说明、实时启停开关与直达设置入口。"""

    task_state_changed = Signal()
    open_runner_requested = Signal()

    def __init__(
        self,
        spec: OneDragonTaskSpec,
        model: OneDragonTaskModel,
        parent=None,
    ) -> None:
        self.spec = spec
        self.model = model
        super().__init__(
            object_name=f'zzz_od_task_{spec.id}',
            nav_text_cn=spec.name,
            nav_icon=_fluent_icon(spec.icon_name),
            parent=parent,
        )
        self._app_switches: dict[str, SwitchButton] = {}
        self._setting_btns: dict[str, ToolButton] = {}
        self._daily_signin_combo: ComboBox | None = None
        self._collapsed_container: QWidget | None = None
        self._collapsed_toggle: QLabel | None = None
        self._collapsed_expanded: bool = False
        self._build_ui()
        self._apply_theme()
        qconfig.themeChanged.connect(self._apply_theme)

    def _build_module_row(self, parent_widget: QWidget, app_id: str) -> QFrame:
        non_default_set = set(self.spec.non_default_app_ids)
        display_name, display_desc = app_display_info(app_id)

        row = QFrame(parent_widget)
        row.setObjectName('BatchModuleRow')
        rl = QHBoxLayout(row)
        rl.setContentsMargins(14, 10, 12, 10)
        rl.setSpacing(10)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)
        name_lbl = QLabel(gt(display_name), row)
        name_lbl.setObjectName('BatchModuleName')
        text_col.addWidget(name_lbl)
        if display_desc:
            desc_lbl = QLabel(gt(display_desc), row)
            desc_lbl.setObjectName('BatchDesc')
            desc_lbl.setWordWrap(True)
            text_col.addWidget(desc_lbl)
        rl.addLayout(text_col, 1)

        if app_id == daily_signin_const.APP_ID:
            # 直接内联抽签方式下拉框，避免在 macOS TeachingTip(Qt.Tool) 内弹出 ComboBoxMenu 触发崩溃
            combo = ComboBox(row)
            combo.setMinimumWidth(190)
            combo.set_items(
                [
                    ConfigItem('吼吼饼铺（零食盲盒）', 'hou_hou_bakery'),
                    ConfigItem('卦象集录（阿朔占卜）', 'trigrams_collection'),
                    ConfigItem('报刊亭（刮刮卡）', 'scratch_card'),
                ]
            )
            self._daily_signin_combo = combo
            rl.addWidget(combo)
        else:
            setting_btn = ToolButton(FluentIcon.SETTING, row)
            setting_btn.setToolTip(gt('打开设置'))
            setting_btn.setVisible(False)
            setting_btn.clicked.connect(
                lambda _checked=False, aid=app_id, btn=setting_btn: self._open_app_setting(aid, btn)
            )
            self._setting_btns[app_id] = setting_btn
            rl.addWidget(setting_btn)

        if app_id not in non_default_set:
            sw = SwitchButton(row)
            sw.setOnText('')
            sw.setOffText('')
            sw.checkedChanged.connect(
                lambda checked, aid=app_id: self._on_app_toggled(aid, checked)
            )
            self._app_switches[app_id] = sw
            rl.addWidget(sw)
        else:
            note = QLabel(gt('随日常自动执行'), row)
            note.setObjectName('BatchDesc')
            rl.addWidget(note)

        return row

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setStyleSheet('QScrollArea { background: transparent; border: none; }')
        self._scroll.viewport().setObjectName(f'BatchViewport_{self.spec.id}')
        self._scroll.viewport().setStyleSheet(
            f'QWidget#BatchViewport_{self.spec.id} {{ background: transparent; }}'
        )

        self._container = QWidget()
        self._container.setObjectName('BatchCanvas')
        layout = QVBoxLayout(self._container)
        layout.setContentsMargins(20, 18, 20, 24)
        layout.setSpacing(CARD_SPACING)

        # 页头
        self._header = QFrame(self._container)
        self._header.setObjectName('BatchCard')
        hl = QHBoxLayout(self._header)
        hl.setContentsMargins(CARD_PADDING, 14, CARD_PADDING, 14)
        hl.setSpacing(12)

        icon_lbl = QLabel(self._header)
        icon_lbl.setPixmap(_fluent_icon(self.spec.icon_name).icon().pixmap(24, 24))
        hl.addWidget(icon_lbl)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QLabel(gt(self.spec.name), self._header)
        title_lbl.setObjectName('BatchTitle')
        desc_lbl = QLabel(gt(self.spec.description), self._header)
        desc_lbl.setObjectName('BatchDesc')
        desc_lbl.setWordWrap(True)
        title_col.addWidget(title_lbl)
        title_col.addWidget(desc_lbl)
        hl.addLayout(title_col, 1)

        join_lbl = QLabel(gt('加入一条龙'), self._header)
        join_lbl.setObjectName('BatchDesc')
        self._join_switch = SwitchButton(self._header)
        self._join_switch.setOnText('')
        self._join_switch.setOffText('')
        self._join_switch.checkedChanged.connect(self._on_group_toggled)
        hl.addWidget(join_lbl)
        hl.addWidget(self._join_switch)

        jump_btn = PrimaryPushButton(FluentIcon.PLAY_SOLID, gt('前往一条龙运行'), self._header)
        jump_btn.clicked.connect(self.open_runner_requested.emit)
        hl.addWidget(jump_btn)
        layout.addWidget(self._header)

        # 主任务列表卡片
        collapsed_set = set(self.spec.collapsed_app_ids)
        main_apps = [aid for aid in self.spec.app_ids if aid not in collapsed_set]
        collapsed_apps = [aid for aid in self.spec.app_ids if aid in collapsed_set]

        main_card = QFrame(self._container)
        main_card.setObjectName('BatchCard')
        ml = QVBoxLayout(main_card)
        ml.setContentsMargins(CARD_PADDING, 14, CARD_PADDING, 14)
        ml.setSpacing(8)
        section_lbl = QLabel(gt('任务项目'), main_card)
        section_lbl.setObjectName('BatchSectionTitle')
        ml.addWidget(section_lbl)

        for app_id in main_apps:
            ml.addWidget(self._build_module_row(main_card, app_id))

        self._tip_lbl = QLabel(
            gt('开启后的项目会在一条龙运行时自动执行；有齿轮按钮的项目可直接调整详细设置。'),
            main_card,
        )
        self._tip_lbl.setObjectName('BatchDesc')
        self._tip_lbl.setWordWrap(True)
        ml.addWidget(self._tip_lbl)
        layout.addWidget(main_card)

        # 可选折叠区（例如零号空洞中的旧版「枯萎之都」）
        if collapsed_apps:
            fold_card = QFrame(self._container)
            fold_card.setObjectName('BatchCard')
            fl = QVBoxLayout(fold_card)
            fl.setContentsMargins(CARD_PADDING, 12, CARD_PADDING, 12)
            fl.setSpacing(8)

            fold_header = QFrame(fold_card)
            fold_header.setCursor(Qt.CursorShape.PointingHandCursor)
            fold_header.mousePressEvent = self._toggle_collapsed_section
            fhl = QHBoxLayout(fold_header)
            fhl.setContentsMargins(0, 0, 0, 0)
            fold_title = QLabel(gt('更多 / 旧版玩法（默认折叠）'), fold_header)
            fold_title.setObjectName('BatchSectionTitle')
            self._collapsed_toggle = QLabel(gt('展开 ▾'), fold_header)
            self._collapsed_toggle.setObjectName('BatchDesc')
            fhl.addWidget(fold_title)
            fhl.addStretch(1)
            fhl.addWidget(self._collapsed_toggle)
            fl.addWidget(fold_header)

            self._collapsed_container = QWidget(fold_card)
            cl = QVBoxLayout(self._collapsed_container)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(8)
            for app_id in collapsed_apps:
                cl.addWidget(self._build_module_row(self._collapsed_container, app_id))
            self._collapsed_container.setVisible(False)
            fl.addWidget(self._collapsed_container)
            layout.addWidget(fold_card)

        layout.addStretch(1)
        self._scroll.setWidget(self._container)
        outer.addWidget(self._scroll)

    def _toggle_collapsed_section(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._collapsed_container is None:
            return
        self._collapsed_expanded = not self._collapsed_expanded
        self._collapsed_container.setVisible(self._collapsed_expanded)
        if self._collapsed_toggle is not None:
            self._collapsed_toggle.setText(gt('收起 ▴' if self._collapsed_expanded else '展开 ▾'))

    def _apply_theme(self, *_args) -> None:
        dark = isDarkTheme()
        palette = current_palette(dark)
        card_bg = 'rgba(39, 39, 39, 153)' if dark else 'rgba(255, 255, 255, 153)'
        card_border = 'rgba(255, 255, 255, 13)' if dark else 'rgba(0, 0, 0, 13)'
        row_bg = 'rgba(255, 255, 255, 12)' if dark else 'rgba(0, 0, 0, 8)'
        self._container.setStyleSheet(
            f"""
            QWidget#BatchCanvas {{ background: transparent; }}
            QFrame#BatchCard {{
                background-color: {card_bg};
                border: 1px solid {card_border};
                border-radius: {CARD_RADIUS}px;
            }}
            QFrame#BatchModuleRow {{
                background-color: {row_bg};
                border: none;
                border-radius: 6px;
            }}
            QLabel {{ background: transparent; border: none; color: {palette.text_primary}; }}
            QLabel#BatchTitle {{ font-size: 18px; font-weight: 700; }}
            QLabel#BatchSectionTitle {{ font-size: 14px; font-weight: 600; }}
            QLabel#BatchModuleName {{ font-size: 13px; font-weight: 600; }}
            QLabel#BatchDesc {{ font-size: 12px; color: {palette.text_secondary}; }}
            """
        )

    def _update_setting_buttons(self) -> None:
        window = self.window()
        if not isinstance(window, MainAppWindowBase):
            return
        settable = window.app_setting_manager.settable_app_ids
        has_any = self._daily_signin_combo is not None
        for app_id, btn in self._setting_btns.items():
            visible = app_id in settable
            btn.setVisible(visible)
            if visible:
                has_any = True
        self._tip_lbl.setText(
            gt('开启后的项目会在一条龙运行时自动执行；点击齿轮按钮可直接调整详细设置。')
            if has_any
            else gt('该任务无需额外参数配置，开启后即可随一条龙自动执行。')
        )

    def _open_app_setting(self, app_id: str, target: QWidget) -> None:
        window = self.window()
        if not isinstance(window, MainAppWindowBase):
            return
        window.app_setting_manager.show_app_setting(
            app_id=app_id,
            parent=self,
            group_id=application_const.DEFAULT_GROUP_ID,
            target=target,
        )

    def refresh(self) -> None:
        self._join_switch.blockSignals(True)
        self._join_switch.setChecked(self.model.is_task_enabled(self.spec.id))
        self._join_switch.blockSignals(False)
        for app_id, sw in self._app_switches.items():
            sw.blockSignals(True)
            sw.setChecked(self.model.is_app_enabled(app_id))
            sw.blockSignals(False)
        if self._daily_signin_combo is not None and getattr(self.model.ctx, 'ready_for_application', True):
            daily_cfg = self.model.ctx.run_context.get_config(
                app_id=daily_signin_const.APP_ID,
                instance_idx=self.model.ctx.current_instance_idx,
                group_id=application_const.DEFAULT_GROUP_ID,
            )
            if daily_cfg is not None:
                self._daily_signin_combo.init_with_adapter(
                    get_prop_adapter(daily_cfg, 'selected_sign')
                )
        self._update_setting_buttons()

    def _on_group_toggled(self, checked: bool) -> None:
        self.model.set_task_enabled(self.spec.id, checked)
        self.refresh()
        self.task_state_changed.emit()

    def _on_app_toggled(self, app_id: str, checked: bool) -> None:
        self.model.set_app_enabled(app_id, checked)
        self.refresh()
        self.task_state_changed.emit()

    def on_interface_shown(self) -> None:
        super().on_interface_shown()
        self.refresh()


class ZOneDragonInterface(BaseInterface):
    """分组 Master-Detail 一条龙主界面，提供与 PivotNavigatorInterface 相同的二级页面栈接口。"""

    secondary_state_changed = Signal(bool)
    MASTER_PANEL_WIDTH = 248

    def __init__(self, ctx: ZContext, parent=None) -> None:
        self.ctx: ZContext = ctx
        super().__init__(
            object_name='one_dragon_interface',
            parent=parent,
            nav_text_cn='一条龙',
            nav_icon=FluentIcon.BUS,
        )
        self.task_model = OneDragonTaskModel(ctx)
        self._active: bool = False  # 本界面是否是主窗口当前页
        self._backdrop_mode: bool = False
        self._current_task_id: str = 'one_dragon_run'
        self._nav_rows: dict[str, _TaskGroupNavRow] = {}
        self._page_wrappers: dict[str, PageStackWrapper] = {}
        self._built_pages: dict[str, QWidget] = {}
        self._page_builders: dict[str, Callable[[], QWidget]] = {}

        self.stacked_widget = QStackedWidget(self)
        self.stacked_widget.setObjectName('PivotContent')

        self._body_layout = QHBoxLayout(self)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(0)

        self._master_panel = QWidget(self)
        self._master_panel.setObjectName('MasterSidePanel')
        self._master_panel.setFixedWidth(self.MASTER_PANEL_WIDTH)
        panel_layout = QVBoxLayout(self._master_panel)
        panel_layout.setContentsMargins(12, 16, 10, 12)
        panel_layout.setSpacing(8)
        panel_layout.addWidget(SubtitleLabel(gt('一条龙'), self._master_panel))

        self._nav_scroll = QScrollArea(self._master_panel)
        self._nav_scroll.setWidgetResizable(True)
        self._nav_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._nav_scroll.setStyleSheet('QScrollArea { background: transparent; border: none; }')
        self._nav_scroll.viewport().setObjectName('OneDragonNavViewport')
        self._nav_scroll.viewport().setStyleSheet(
            'QWidget#OneDragonNavViewport { background: transparent; }'
        )

        nav_container = QWidget()
        nav_container.setObjectName('OneDragonNavCanvas')
        nav_container.setStyleSheet('QWidget#OneDragonNavCanvas { background: transparent; }')
        self._nav_layout = QVBoxLayout(nav_container)
        self._nav_layout.setContentsMargins(0, 0, 4, 0)
        self._nav_layout.setSpacing(4)
        self._group_labels: list[QLabel] = []

        for group_name, specs in self.task_model.grouped_tasks():
            glbl = QLabel(gt(group_name), nav_container)
            glbl.setObjectName('OneDragonGroupHeader')
            self._group_labels.append(glbl)
            self._nav_layout.addWidget(glbl)
            for spec in specs:
                row = _TaskGroupNavRow(spec, nav_container)
                row.clicked.connect(self.show_task)
                row.toggled.connect(self._on_nav_row_toggled)
                self._nav_rows[spec.id] = row
                self._nav_layout.addWidget(row)
        self._nav_layout.addStretch(1)
        self._nav_scroll.setWidget(nav_container)
        panel_layout.addWidget(self._nav_scroll, 1)

        self._body_layout.addWidget(self._master_panel)
        self._body_layout.addWidget(self.stacked_widget, 1)

        self._register_page_builders()
        self._apply_master_theme()
        qconfig.themeChanged.connect(self._apply_master_theme)

        # 默认仅预建「一条龙运行」页，其余页懒加载
        self._select_page('one_dragon_run')
        window = self.window()
        if isinstance(window, MainAppWindowBase):
            window.app_setting_manager.ready.connect(self._on_apps_ready)

    def _register_page_builders(self) -> None:
        self._page_builders = {
            'one_dragon_run': self._build_runner_page,
            'charge_and_growth': self._build_charge_and_growth_page,
            'predefined_team': lambda: PredefinedTeamInterface(self.ctx, self.stacked_widget),
            'mouse_sensitivity': lambda: MouseSensitivityCheckerInterface(
                self.ctx, self.stacked_widget
            ),
        }
        for spec in self.task_model.tasks():
            if spec.id not in self._page_builders:
                self._page_builders[spec.id] = lambda s=spec: self._build_batch_page(s)

    def _build_runner_page(self) -> QWidget:
        runner = ZOneDragonRunInterface(self.ctx)
        runner.task_state_changed.connect(self.refresh_nav_states)
        wrapper = PageStackWrapper(runner, self.stacked_widget)
        self._page_wrappers[runner.objectName()] = wrapper
        return wrapper

    def _build_charge_and_growth_page(self) -> QWidget:
        page = ChargeAndGrowthInterface(self.ctx, self.task_model, self.stacked_widget)
        page.task_state_changed.connect(self.refresh_nav_states)
        page.run_requested.connect(self._on_run_single_app)
        return page

    def _build_batch_page(self, spec: OneDragonTaskSpec) -> QWidget:
        page = _BatchTaskPage(spec, self.task_model, self.stacked_widget)
        page.task_state_changed.connect(self.refresh_nav_states)
        page.open_runner_requested.connect(lambda: self.show_task('one_dragon_run'))
        # 使用 PageStackWrapper 包装，确保兑换码/随便观/恶名狩猎/零号空洞/锄大地等二级设置页可正常推入并返回
        wrapper = PageStackWrapper(page, self.stacked_widget)
        self._page_wrappers[page.objectName()] = wrapper
        return wrapper

    def _ensure_page(self, task_id: str) -> QWidget | None:
        if task_id in self._built_pages:
            return self._built_pages[task_id]
        builder = self._page_builders.get(task_id)
        if builder is None:
            return None
        widget = builder()
        self._built_pages[task_id] = widget
        self.stacked_widget.addWidget(widget)
        return widget

    def _current_page(self) -> BaseInterface | None:
        """当前任务的根页面，不受页面栈包装影响。"""
        widget = self._built_pages.get(self._current_task_id)
        root = widget.root_interface if isinstance(widget, PageStackWrapper) else widget
        return root if isinstance(root, BaseInterface) else None

    def _select_page(self, task_id: str) -> QWidget | None:
        """只切换显示和左侧选中项，不触发页面的显示/隐藏回调。"""
        target = self._ensure_page(task_id)
        if target is None:
            return None
        self._current_task_id = task_id
        for tid, row in self._nav_rows.items():
            row.set_selected(tid == task_id)
        self.stacked_widget.setCurrentWidget(target)
        self.secondary_state_changed.emit(
            isinstance(target, PageStackWrapper) and target.is_secondary_shown
        )
        return target

    def show_task(self, task_id: str) -> bool:
        """切换到指定任务页。

        显示回调里会注册按键和运行事件监听，本界面不在前台时不能触发，
        否则在其他页面按下启动键也会从这里开始运行。
        """
        if task_id not in TASKS_BY_ID:
            return False
        previous = self._built_pages.get(self._current_task_id)
        if previous is not None and task_id == self._current_task_id:
            self.pop_setting_interface()
            return True

        if self._active and isinstance(previous, PageStackWrapper | BaseInterface):
            previous.on_interface_hidden()
        target = self._select_page(task_id)
        if target is None:
            return False
        if self._active and isinstance(target, PageStackWrapper | BaseInterface):
            target.on_interface_shown()
        self.refresh_nav_states()
        return True

    def locate(self, item: str) -> bool:
        """供统一导航链接 `page:one_dragon_interface#<task_id>` 定位任务页。"""
        return self.show_task(item)

    def search_items(self) -> list[tuple[str, str]]:
        """全局搜索条目。任务页是懒加载的，不能靠遍历已创建的页面得到。"""
        return [(spec.id, gt(spec.name)) for spec in self.task_model.tasks()]

    def _refresh_current_page(self) -> None:
        refresh = getattr(self._current_page(), 'refresh', None)
        if callable(refresh):
            refresh()

    def _on_apps_ready(self) -> None:
        """应用注册完成或插件变更后，补上就绪前读不到的状态。"""
        self.refresh_nav_states()
        page = self._current_page()
        # 一条龙运行页自己监听了就绪信号
        if self._active and page is not None and not isinstance(page, ZOneDragonRunInterface):
            page.on_interface_shown()

    def _on_nav_row_toggled(self, task_id: str, checked: bool) -> None:
        self.task_model.set_task_enabled(task_id, checked)
        self.refresh_nav_states()
        self._refresh_current_page()

    def _on_run_single_app(self, app_id: str) -> None:
        if not self.ctx.run_context.is_context_stop:
            log.error('已有应用在运行中，请先停止后再运行')
            return
        self.show_task('one_dragon_run')
        page = self._current_page()
        if isinstance(page, ZOneDragonRunInterface):
            page._on_app_card_run(app_id)

    def refresh_nav_states(self) -> None:
        for tid, row in self._nav_rows.items():
            enabled = self.task_model.is_task_enabled(tid)
            _kind, text = self.task_model.task_status(tid)
            row.set_state(enabled, text)

    def set_backdrop_mode(self, enabled: bool) -> None:
        self._backdrop_mode = enabled
        self._body_layout.setSpacing(CARD_RADIUS if enabled else 0)
        self._body_layout.setContentsMargins(0, 0, 0, 11 if enabled else 0)
        self._apply_master_theme()

    def _apply_master_theme(self, *_args) -> None:
        dark = isDarkTheme()
        palette = current_palette(dark)
        if self._backdrop_mode:
            card_bg = 'rgba(39, 39, 39, 153)' if dark else 'rgba(255, 255, 255, 153)'
            card_border = 'rgba(255, 255, 255, 13)' if dark else 'rgba(0, 0, 0, 13)'
            panel_style = (
                f'background-color: {card_bg};'
                f'border: 1px solid {card_border}; border-radius: {CARD_RADIUS}px;'
            )
            self.stacked_widget.setStyleSheet(f'QStackedWidget#PivotContent {{ {panel_style} }}')
        else:
            panel_style = (
                f'background-color: {palette.surface_subtle};'
                f'border-right: 1px solid {palette.border};'
            )
            self.stacked_widget.setStyleSheet('')

        self._master_panel.setStyleSheet(
            f"""
            QWidget#MasterSidePanel {{ {panel_style} }}
            QLabel#OneDragonGroupHeader {{
                color: {palette.text_secondary};
                font-size: 11px;
                font-weight: 600;
                padding: 8px 6px 2px 6px;
                background: transparent;
                border: none;
            }}
            """
        )
        for row in self._nav_rows.values():
            row.refresh_theme()

    def on_interface_shown(self) -> None:
        if self.ctx.signal.start_onedragon:
            wrapper = self._select_page('one_dragon_run')
            if isinstance(wrapper, PageStackWrapper):
                wrapper.reset_to_root(notify_shown=False)
                self.secondary_state_changed.emit(False)
        self._active = True
        current_widget = self.stacked_widget.currentWidget()
        if isinstance(current_widget, PageStackWrapper | BaseInterface):
            current_widget.on_interface_shown()
        self.refresh_nav_states()

    def on_interface_hidden(self) -> None:
        self._active = False
        current_widget = self.stacked_widget.currentWidget()
        if isinstance(current_widget, PageStackWrapper | BaseInterface):
            current_widget.on_interface_hidden()

    def push_setting_interface(self, title: str, content: QWidget) -> None:
        current_widget = self.stacked_widget.currentWidget()
        if isinstance(current_widget, PageStackWrapper):
            current_widget.push_setting(title, content)
            self.secondary_state_changed.emit(True)

    def pop_setting_interface(self) -> None:
        current_widget = self.stacked_widget.currentWidget()
        if isinstance(current_widget, PageStackWrapper):
            current_widget.reset_to_root()
            self.secondary_state_changed.emit(False)

    def reset_all_setting_interfaces(self) -> None:
        current_wrapper = self.stacked_widget.currentWidget() if self.isVisible() else None
        reset_any = False
        for wrapper in self._page_wrappers.values():
            if wrapper.is_secondary_shown:
                wrapper.reset_to_root(notify_shown=wrapper is current_wrapper)
                reset_any = True
        if reset_any:
            self.secondary_state_changed.emit(False)
