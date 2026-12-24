"""「电量与养成」聚合任务页（Phase 5 第一批）。

收拢：
- 咖啡店补电量 (`coffee`)
- 多倍活动 / 体力计划 (`charge_plan`，含恢复电量/循环/跳过/每日重置)

以执行顺序条（仿 March7thAssistant PowerOrderView）直观展示当前配置下的执行顺序。
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    FluentIcon,
    PrimaryPushButton,
    SwitchButton,
    isDarkTheme,
    qconfig,
)

from one_dragon.utils.i18_utils import gt
from one_dragon_qt.common.design_tokens import (
    CARD_PADDING,
    CARD_RADIUS,
    CARD_SPACING,
    current_palette,
)
from one_dragon_qt.utils.config_utils import get_prop_adapter
from one_dragon_qt.widgets.base_interface import BaseInterface
from one_dragon_qt.widgets.setting_card.combo_box_setting_card import (
    ComboBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.switch_setting_card import SwitchSettingCard
from zzz_od.application.charge_plan import charge_plan_const
from zzz_od.application.coffee import coffee_app_const
from zzz_od.application.coffee.coffee_config import CoffeeTransportPoint
from zzz_od.context.zzz_context import ZContext
from zzz_od.gui.view.one_dragon.charge_plan_interface import ChargePlanInterface
from zzz_od.gui.view.one_dragon.one_dragon_catalog import OrderStep
from zzz_od.gui.view.one_dragon.one_dragon_task_model import OneDragonTaskModel


class ChargeOrderStrip(QFrame):
    """执行顺序条：咖啡店补电量 → 多倍活动 → 体力计划。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName('ChargeOrderStrip')
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(CARD_PADDING, 12, CARD_PADDING, 12)
        self._layout.setSpacing(10)
        self._steps: tuple[OrderStep, ...] = ()
        self._apply_theme()
        qconfig.themeChanged.connect(self._apply_theme)

    def set_steps(self, steps: tuple[OrderStep, ...]) -> None:
        self._steps = steps
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        dark = isDarkTheme()
        palette = current_palette(dark)
        badge_styles = {
            'first': ('rgba(0, 120, 212, 34)' if not dark else 'rgba(96, 205, 255, 48)', palette.accent_ink),
            'then': ('rgba(16, 124, 16, 28)' if not dark else 'rgba(108, 203, 95, 42)', '#107c10' if not dark else '#6ccb5f'),
            'skip': ('rgba(0, 0, 0, 14)' if not dark else 'rgba(255, 255, 255, 18)', palette.text_secondary),
            'warning': ('rgba(197, 15, 31, 24)' if not dark else 'rgba(255, 153, 164, 38)', '#c50f1f' if not dark else '#ff99a4'),
        }

        for idx, step in enumerate(steps):
            chip = QFrame(self)
            chip.setObjectName('ChargeOrderStep')
            chip_layout = QVBoxLayout(chip)
            chip_layout.setContentsMargins(12, 8, 12, 8)
            chip_layout.setSpacing(3)

            top = QHBoxLayout()
            top.setSpacing(6)
            title = QLabel(gt(step.title), chip)
            title.setObjectName('ChargeOrderTitle')
            bg, fg = badge_styles.get(step.kind, badge_styles['skip'])
            pill = QLabel(gt(step.text), chip)
            pill.setStyleSheet(
                f'background-color: {bg}; color: {fg}; border-radius: 9px; '
                'padding: 1px 8px; font-size: 11px; font-weight: 600;'
            )
            top.addWidget(title)
            top.addWidget(pill)
            top.addStretch(1)
            chip_layout.addLayout(top)

            detail = QLabel(gt(step.detail), chip)
            detail.setObjectName('ChargeOrderDetail')
            detail.setWordWrap(True)
            chip_layout.addWidget(detail)

            self._layout.addWidget(chip, 1)
            if idx < len(steps) - 1:
                arrow = QLabel('→', self)
                arrow.setObjectName('ChargeOrderArrow')
                self._layout.addWidget(arrow, 0, Qt.AlignmentFlag.AlignVCenter)

    def _apply_theme(self, *_args) -> None:
        dark = isDarkTheme()
        palette = current_palette(dark)
        card_bg = 'rgba(39, 39, 39, 153)' if dark else 'rgba(255, 255, 255, 153)'
        card_border = 'rgba(255, 255, 255, 13)' if dark else 'rgba(0, 0, 0, 13)'
        step_bg = 'rgba(255, 255, 255, 12)' if dark else 'rgba(0, 0, 0, 8)'
        self.setStyleSheet(
            f"""
            QFrame#ChargeOrderStrip {{
                background-color: {card_bg};
                border: 1px solid {card_border};
                border-radius: {CARD_RADIUS}px;
            }}
            QFrame#ChargeOrderStep {{
                background-color: {step_bg};
                border: none;
                border-radius: 8px;
            }}
            QLabel {{ background: transparent; border: none; }}
            QLabel#ChargeOrderTitle {{ color: {palette.text_primary}; font-size: 13px; font-weight: 600; }}
            QLabel#ChargeOrderDetail {{ color: {palette.text_secondary}; font-size: 11px; }}
            QLabel#ChargeOrderArrow {{ color: {palette.text_secondary}; font-size: 16px; font-weight: 600; }}
            """
        )
        if self._steps:
            self.set_steps(self._steps)


class ChargeAndGrowthInterface(BaseInterface):
    """「电量与养成」聚合任务页。"""

    task_state_changed = Signal()
    run_requested = Signal(str)

    def __init__(
        self,
        ctx: ZContext,
        model: OneDragonTaskModel,
        parent=None,
    ) -> None:
        self.ctx: ZContext = ctx
        self.model: OneDragonTaskModel = model
        super().__init__(
            object_name='zzz_charge_and_growth_interface',
            nav_text_cn='电量与养成',
            nav_icon=FluentIcon.CALENDAR,
            parent=parent,
        )
        self._build_ui()
        self._apply_theme()
        qconfig.themeChanged.connect(self._apply_theme)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setStyleSheet('QScrollArea { background: transparent; border: none; }')
        # 注意：限定 objectName，避免冲掉子卡片背景色
        self._scroll.viewport().setObjectName('ChargeGrowthViewport')
        self._scroll.viewport().setStyleSheet(
            'QWidget#ChargeGrowthViewport { background: transparent; }'
        )

        self._container = QWidget()
        self._container.setObjectName('ChargeGrowthCanvas')
        layout = QVBoxLayout(self._container)
        layout.setContentsMargins(20, 18, 20, 24)
        layout.setSpacing(CARD_SPACING)

        # 1. 页头卡片
        self._header = QFrame(self._container)
        self._header.setObjectName('ChargeGrowthHeader')
        hl = QHBoxLayout(self._header)
        hl.setContentsMargins(CARD_PADDING, 14, CARD_PADDING, 14)
        hl.setSpacing(12)

        self._icon_lbl = QLabel(self._header)
        self._icon_lbl.setFixedSize(28, 28)
        hl.addWidget(self._icon_lbl)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self._title_lbl = QLabel(gt('电量与养成'), self._header)
        self._title_lbl.setObjectName('ChargeGrowthTitle')
        self._status_pill = QLabel('', self._header)
        self._status_pill.setObjectName('ChargeGrowthStatusPill')
        title_row.addWidget(self._title_lbl)
        title_row.addWidget(self._status_pill)
        title_row.addStretch(1)
        title_col.addLayout(title_row)

        self._desc_lbl = QLabel(
            gt('集中管理咖啡店、多倍活动与体力计划，下方按一条龙的实际顺序显示。'),
            self._header,
        )
        self._desc_lbl.setObjectName('ChargeGrowthDesc')
        title_col.addWidget(self._desc_lbl)
        hl.addLayout(title_col, 1)

        self._join_label = QLabel(gt('加入一条龙'), self._header)
        self._join_label.setObjectName('ChargeGrowthDesc')
        self._join_switch = SwitchButton(self._header)
        self._join_switch.setOnText('')
        self._join_switch.setOffText('')
        self._join_switch.checkedChanged.connect(self._on_join_toggled)
        self._run_btn = PrimaryPushButton(FluentIcon.PLAY_SOLID, gt('立即运行'), self._header)
        self._run_btn.clicked.connect(lambda: self.run_requested.emit(charge_plan_const.APP_ID))
        hl.addWidget(self._join_label)
        hl.addWidget(self._join_switch)
        hl.addWidget(self._run_btn)
        layout.addWidget(self._header)

        # 2. 执行顺序条
        self._order_strip = ChargeOrderStrip(self._container)
        layout.addWidget(self._order_strip)

        # 3. 咖啡店补电量分区
        self._coffee_card = QFrame(self._container)
        self._coffee_card.setObjectName('ChargeGrowthSectionCard')
        cl = QVBoxLayout(self._coffee_card)
        cl.setContentsMargins(CARD_PADDING, 14, CARD_PADDING, 14)
        cl.setSpacing(8)
        coffee_title = QLabel(gt('咖啡店补电量'), self._coffee_card)
        coffee_title.setObjectName('ChargeGrowthSectionTitle')
        cl.addWidget(coffee_title)

        self._coffee_enable_opt = SwitchSettingCard(
            icon=FluentIcon.CAFE,
            title='启用咖啡店',
            content='前往咖啡店领取每日电量，先后顺序在「一条龙运行」中拖动调整',
        )
        self._coffee_enable_opt.value_changed.connect(self._on_coffee_enabled_changed)
        cl.addWidget(self._coffee_enable_opt)

        self._coffee_transport_opt = ComboBoxSettingCard(
            icon=FluentIcon.MOVE,
            title='传送地点',
            content='选择前往的咖啡店',
            options_enum=CoffeeTransportPoint,
        )
        cl.addWidget(self._coffee_transport_opt)

        self._coffee_after_opt = SwitchSettingCard(
            icon=FluentIcon.HISTORY,
            title='结束后运行体力计划',
            content='若咖啡店被调整到体力计划之后运行，可开启此项',
        )
        self._coffee_after_opt.value_changed.connect(lambda _value: self._refresh_order())
        cl.addWidget(self._coffee_after_opt)
        layout.addWidget(self._coffee_card)

        # 4. 复用现有 ChargePlanInterface（体力计划、循环/跳过、每日重置、恢复电量、多倍活动）
        self._plan_wrapper = QFrame(self._container)
        self._plan_wrapper.setObjectName('ChargeGrowthSectionCard')
        pl = QVBoxLayout(self._plan_wrapper)
        pl.setContentsMargins(8, 8, 8, 8)
        pl.setSpacing(6)
        plan_title = QLabel(gt('多倍活动与体力计划'), self._plan_wrapper)
        plan_title.setObjectName('ChargeGrowthSectionTitle')
        pl.addWidget(plan_title)

        self.charge_plan_interface = ChargePlanInterface(
            self.ctx, parent=self._plan_wrapper, embedded=True
        )
        self.charge_plan_interface.setObjectName('embedded_charge_plan_interface')
        self.charge_plan_interface.config_changed.connect(self._refresh_order)
        pl.addWidget(self.charge_plan_interface)
        layout.addWidget(self._plan_wrapper)

        layout.addStretch(1)
        self._scroll.setWidget(self._container)
        outer.addWidget(self._scroll)

    def _apply_theme(self, *_args) -> None:
        dark = isDarkTheme()
        palette = current_palette(dark)
        card_bg = 'rgba(39, 39, 39, 153)' if dark else 'rgba(255, 255, 255, 153)'
        card_border = 'rgba(255, 255, 255, 13)' if dark else 'rgba(0, 0, 0, 13)'
        pill_bg = 'rgba(96, 205, 255, 42)' if dark else 'rgba(0, 120, 212, 26)'

        self._container.setStyleSheet(
            f"""
            QWidget#ChargeGrowthCanvas {{ background: transparent; }}
            QFrame#ChargeGrowthHeader,
            QFrame#ChargeGrowthSectionCard {{
                background-color: {card_bg};
                border: 1px solid {card_border};
                border-radius: {CARD_RADIUS}px;
            }}
            QLabel {{ background: transparent; border: none; }}
            QLabel#ChargeGrowthTitle {{
                color: {palette.text_primary};
                font-size: 18px;
                font-weight: 700;
            }}
            QLabel#ChargeGrowthSectionTitle {{
                color: {palette.text_primary};
                font-size: 14px;
                font-weight: 600;
                padding-left: 4px;
            }}
            QLabel#ChargeGrowthDesc {{
                color: {palette.text_secondary};
                font-size: 12px;
            }}
            QLabel#ChargeGrowthStatusPill {{
                color: {palette.accent_ink};
                background-color: {pill_bg};
                border-radius: 10px;
                padding: 2px 9px;
                font-size: 11px;
                font-weight: 600;
            }}
            """
        )
        self._icon_lbl.setPixmap(FluentIcon.CALENDAR.icon().pixmap(24, 24))

    def refresh(self) -> None:
        enabled = self.model.is_task_enabled('charge_and_growth')
        self._join_switch.blockSignals(True)
        self._join_switch.setChecked(enabled)
        self._join_switch.blockSignals(False)

        _kind, status_text = self.model.task_status('charge_and_growth')
        self._status_pill.setText(gt(status_text))

        coffee_enabled = self.model.is_app_enabled(coffee_app_const.APP_ID)
        self._coffee_enable_opt.blockSignals(True)
        self._coffee_enable_opt.setValue(coffee_enabled)
        self._coffee_enable_opt.blockSignals(False)

        coffee_cfg = self.model.get_coffee_config()
        if coffee_cfg is not None:
            self._coffee_transport_opt.init_with_adapter(
                get_prop_adapter(coffee_cfg, 'transport_point')
            )
            self._coffee_after_opt.init_with_adapter(
                get_prop_adapter(coffee_cfg, 'run_charge_plan_afterwards')
            )

        self._refresh_order()

    def _refresh_order(self) -> None:
        self._order_strip.set_steps(self.model.charge_order())

    def _on_join_toggled(self, checked: bool) -> None:
        self.model.set_task_enabled('charge_and_growth', checked)
        self.refresh()
        self.task_state_changed.emit()

    def _on_coffee_enabled_changed(self, checked: bool) -> None:
        self.model.set_app_enabled(coffee_app_const.APP_ID, checked)
        self.refresh()
        self.task_state_changed.emit()

    def on_interface_shown(self) -> None:
        super().on_interface_shown()
        # 初始化完成前应用尚未注册，读取体力计划配置会抛异常；就绪后由主界面再次触发
        if self.ctx.ready_for_application:
            self.charge_plan_interface.on_interface_shown()
        self.refresh()

    def on_interface_hidden(self) -> None:
        self.charge_plan_interface.on_interface_hidden()
        super().on_interface_hidden()
