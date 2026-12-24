"""总览页面，应用默认首页（参考 March7thAssistant OverviewInterface 重构）。

左侧主卡展示真实的「一条龙执行清单」（直连 OneDragonTaskModel），
顶部为 Hero 状态卡 + 四栏 KPI 概览卡（电量与养成含实时回满推算 / 日常进度 / 本周周常 / 当前环境），
右侧为快捷操作 2×2 与动态建议检查（macOS 权限直跳系统设置 + 拖动授权指引）。
背景由窗口的 PageBackdrop 统一提供。
"""

from __future__ import annotations

import math
import sys
from datetime import datetime, timedelta

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    Action,
    DropDownPushButton,
    FluentIcon,
    PrimaryPushButton,
    PushButton,
    RoundMenu,
    isDarkTheme,
    qconfig,
)

from one_dragon.utils.i18_utils import gt
from one_dragon_qt.common.design_tokens import (
    CARD_PADDING,
    CARD_RADIUS,
    CARD_SPACING,
    HERO_RADIUS,
    current_palette,
)
from one_dragon_qt.widgets.base_interface import BaseInterface
from zzz_od.application.charge_plan import charge_plan_const
from zzz_od.application.charge_plan.charge_plan_run_record import ChargePlanRunRecord
from zzz_od.context.zzz_context import ZContext
from zzz_od.gui.dialog.pre_flight_check_dialog import (
    PreFlightCheckDialog,
    check_pre_flight,
)
from zzz_od.gui.view.one_dragon.one_dragon_catalog import app_display_info
from zzz_od.gui.view.one_dragon.one_dragon_task_model import OneDragonTaskModel

_DAILY_TASK_IDS: tuple[str, ...] = ('daily_routine', 'rewards_cleanup')
_WEEKLY_TASK_IDS: tuple[str, ...] = (
    'notorious_hunt',
    'hollow_zero',
    'shiyu_defense',
    'ridu_weekly',
)
_WIDE_LAYOUT_WIDTH = 900
_SECONDS_PER_CHARGE = 6 * 60
_PRIVACY_PANES: dict[str, str] = {
    '辅助功能': 'Privacy_Accessibility',
    '屏幕录制': 'Privacy_ScreenCapture',
    '模拟输入': 'Privacy_Accessibility',
    '输入监控': 'Privacy_ListenEvent',
}


def _resolve_icon(name: str) -> FluentIcon:
    return getattr(FluentIcon, name, FluentIcon.APPLICATION)


def _format_when(target: datetime, now: datetime) -> str:
    day_diff = (target.date() - now.date()).days
    hm = target.strftime('%H:%M')
    if day_diff == 0:
        return f'今天 {hm}'
    if day_diff == 1:
        return f'明天 {hm}'
    if day_diff == -1:
        return f'昨天 {hm}'
    return target.strftime('%m-%d %H:%M')


class _ThinBar(QFrame):
    """单段或分段细进度条（无文字，配合 KPI 卡使用）。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(5)
        self.setObjectName('OverviewThinBar')
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(3)
        self._segments: list[bool] = []
        self._fraction: float | None = None

    def set_fraction(self, fraction: float) -> None:
        self._segments = []
        self._fraction = max(0.0, min(1.0, fraction))
        self._rebuild()

    def set_segments(self, states: list[bool]) -> None:
        self._fraction = None
        self._segments = list(states)
        self._rebuild()

    def set_blank(self) -> None:
        self._fraction = None
        self._segments = []
        self._rebuild()

    def _rebuild(self) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        dark = isDarkTheme()
        palette = current_palette(dark)
        track = 'rgba(255, 255, 255, 24)' if dark else 'rgba(0, 0, 0, 18)'
        fill = palette.accent_ink

        if self._fraction is not None:
            self.setStyleSheet(f'QFrame#OverviewThinBar {{ background: {track}; border-radius: 2px; border: none; }}')
            if self._fraction > 0:
                active = QFrame(self)
                active.setStyleSheet(f'background: {fill}; border-radius: 2px; border: none;')
                pct = max(1, round(self._fraction * 100))
                self._layout.addWidget(active, pct)
                if pct < 100:
                    spacer = QWidget(self)
                    spacer.setStyleSheet('background: transparent;')
                    self._layout.addWidget(spacer, 100 - pct)
            return

        if self._segments:
            self.setStyleSheet('QFrame#OverviewThinBar { background: transparent; border: none; }')
            for done in self._segments:
                seg = QFrame(self)
                seg.setStyleSheet(
                    f'background: {fill if done else track}; border-radius: 2px; border: none;'
                )
                self._layout.addWidget(seg, 1)
            return

        self.setStyleSheet('QFrame#OverviewThinBar { background: transparent; border: none; }')


class OverviewInterface(BaseInterface):
    """应用默认首页：对齐 March7thAssistant 仪表盘层次与真实任务数据。"""

    def __init__(self, ctx: ZContext, parent=None):
        self.ctx: ZContext = ctx
        self._model = OneDragonTaskModel(ctx)
        super().__init__(
            object_name='overview_interface',
            nav_text_cn='总览',
            nav_icon=FluentIcon.VIEW,
            parent=parent,
        )
        self._saved_area_margins = None
        self._wide: bool | None = None
        self._kpi_values: dict[str, QLabel] = {}
        self._kpi_hints: dict[str, QLabel] = {}
        self._kpi_bars: dict[str, _ThinBar] = {}
        self._kpi_cards: list[QFrame] = []
        self._kpi_icons: list[tuple[QLabel, FluentIcon]] = []
        self._plan_rows: dict[str, tuple[QPushButton, QLabel, QLabel, FluentIcon]] = {}
        self._charge_snapshot: tuple[int, int] | None = None

        self._charge_timer = QTimer(self)
        self._charge_timer.setInterval(1000)
        self._charge_timer.timeout.connect(self._tick_charge_card)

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
        self._scroll.viewport().setObjectName('OverviewScrollViewport')
        self._scroll.viewport().setStyleSheet(
            'QWidget#OverviewScrollViewport { background: transparent; }'
        )

        container = QWidget()
        container.setObjectName('OverviewCanvas')
        self._container = container
        layout = QVBoxLayout(container)
        layout.setContentsMargins(28, 30, 28, 24)
        layout.setSpacing(CARD_SPACING)

        # 1. Hero 状态卡
        self._hero = QFrame(container)
        self._hero.setObjectName('OverviewHero')
        hero_layout = QVBoxLayout(self._hero)
        hero_layout.setContentsMargins(28, 22, 28, 22)
        hero_layout.setSpacing(6)

        self._hero_pill = QLabel(gt('● 总览 · 准备就绪'), self._hero)
        self._hero_pill.setObjectName('OverviewHeroPill')
        self._hero_pill.setFixedHeight(22)

        self._hero_title = QLabel(gt('当前实例：01'), self._hero)
        self._hero_title.setObjectName('OverviewHeroTitle')

        self._hero_subtitle = QLabel(
            gt('点击「启动一条龙」直接开始自动任务，或在下方查看本次将执行的任务清单。'),
            self._hero,
        )
        self._hero_subtitle.setObjectName('OverviewHeroSubtitle')
        self._hero_subtitle.setWordWrap(True)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 8, 0, 0)
        btn_row.setSpacing(10)
        self._start_btn = PrimaryPushButton(FluentIcon.PLAY_SOLID, gt('启动一条龙'), self._hero)
        self._start_btn.setFixedHeight(34)
        self._start_btn.clicked.connect(self._on_start_one_dragon)
        self._manage_btn = PushButton(FluentIcon.BUS, gt('调整一条龙'), self._hero)
        self._manage_btn.setFixedHeight(34)
        self._manage_btn.clicked.connect(lambda: self._navigate('page:one_dragon_interface'))
        self._single_run_menu = RoundMenu(parent=self)
        self._single_run_menu.aboutToShow.connect(self._populate_single_run_menu)
        self._single_run_btn = DropDownPushButton(FluentIcon.APPLICATION, gt('运行单项'), self._hero)
        self._single_run_btn.setFixedHeight(34)
        self._single_run_btn.setMenu(self._single_run_menu)
        btn_row.addWidget(self._start_btn)
        btn_row.addWidget(self._manage_btn)
        btn_row.addWidget(self._single_run_btn)
        btn_row.addStretch(1)

        hero_layout.addWidget(self._hero_pill, 0, Qt.AlignmentFlag.AlignLeft)
        hero_layout.addSpacing(4)
        hero_layout.addWidget(self._hero_title)
        hero_layout.addWidget(self._hero_subtitle)
        hero_layout.addLayout(btn_row)
        layout.addWidget(self._hero)

        # 2. 四栏 KPI 概览卡
        self._kpi_grid = QGridLayout()
        self._kpi_grid.setSpacing(CARD_SPACING)
        kpi_specs = (
            ('charge', '电量与养成', f'— / {ChargePlanRunRecord.MAX_CHARGE_POWER}', '运行一次体力计划后显示', FluentIcon.CALENDAR),
            ('daily', '日常进度', '—', '签到与日常 · 奖励与清理', FluentIcon.CHECKBOX),
            ('weekly', '本周周常', '—', '恶名 / 空洞 / 防卫战 / 周纪', FluentIcon.DATE_TIME),
            ('env', '当前环境', 'macOS' if sys.platform == 'darwin' else 'Windows', '定时启动：后续规划', FluentIcon.INFO),
        )
        self._charge_badge = QLabel('', container)
        self._charge_badge.setObjectName('OverviewChargeBadge')
        self._charge_badge.setFixedHeight(22)
        self._charge_badge.hide()

        for col, (key, title, default_val, hint, icon) in enumerate(kpi_specs):
            card = QFrame(container)
            card.setObjectName('OverviewKpiCard')
            self._kpi_cards.append(card)
            v = QVBoxLayout(card)
            v.setContentsMargins(CARD_PADDING, 14, CARD_PADDING, 14)
            v.setSpacing(6)

            hdr = QHBoxLayout()
            hdr.setSpacing(6)
            icon_lbl = QLabel(card)
            icon_lbl.setFixedSize(14, 14)
            self._kpi_icons.append((icon_lbl, icon))
            title_lbl = QLabel(gt(title), card)
            title_lbl.setObjectName('OverviewKpiTitle')
            hdr.addWidget(icon_lbl)
            hdr.addWidget(title_lbl)
            hdr.addStretch(1)
            v.addLayout(hdr)

            val_row = QHBoxLayout()
            val_row.setSpacing(6)
            val_label = QLabel(default_val, card)
            val_label.setObjectName('OverviewKpiValue')
            val_row.addWidget(val_label)
            val_row.addStretch(1)
            if key == 'charge':
                self._charge_badge.setParent(card)
                val_row.addWidget(self._charge_badge, 0, Qt.AlignmentFlag.AlignVCenter)
            v.addLayout(val_row)

            bar = _ThinBar(card)
            v.addWidget(bar)

            hint_label = QLabel(gt(hint), card)
            hint_label.setObjectName('OverviewKpiHint')
            hint_label.setWordWrap(True)
            v.addWidget(hint_label)

            self._kpi_values[key] = val_label
            self._kpi_hints[key] = hint_label
            self._kpi_bars[key] = bar
            self._kpi_grid.addWidget(card, 0, col)
        layout.addLayout(self._kpi_grid)

        # 3. 主体两栏：左「一条龙执行清单」、右「快捷操作 2×2 + 动态建议检查」
        self._body_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._body_layout.setSpacing(CARD_SPACING)

        # 左侧：真实一条龙执行清单
        self._list_card = QFrame(container)
        self._list_card.setObjectName('OverviewListCard')
        list_layout = QVBoxLayout(self._list_card)
        list_layout.setContentsMargins(CARD_PADDING, 14, CARD_PADDING, 12)
        list_layout.setSpacing(4)

        list_hdr = QHBoxLayout()
        list_title = QLabel(gt('一条龙执行清单'), self._list_card)
        list_title.setObjectName('OverviewSectionTitle')
        self._list_summary = QLabel('', self._list_card)
        self._list_summary.setObjectName('OverviewSectionSub')
        list_hdr.addWidget(list_title)
        list_hdr.addSpacing(8)
        list_hdr.addWidget(self._list_summary)
        list_hdr.addStretch(1)
        edit_link = QPushButton(gt('管理 ›'), self._list_card)
        edit_link.setObjectName('OverviewTipAction')
        edit_link.setCursor(Qt.CursorShape.PointingHandCursor)
        edit_link.setFlat(True)
        edit_link.clicked.connect(lambda: self._navigate('page:one_dragon_interface'))
        list_hdr.addWidget(edit_link)
        list_layout.addLayout(list_hdr)
        list_layout.addSpacing(4)

        for spec in self._model.tasks():
            if spec.is_runner or spec.is_tool:
                continue
            icon = _resolve_icon(spec.icon_name)
            row_btn = QPushButton(self._list_card)
            row_btn.setObjectName('OverviewFeatureRow')
            row_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            row_btn.setFixedHeight(44)
            row_btn.clicked.connect(
                lambda _=False, tid=spec.id: self._navigate(f'page:one_dragon_interface#{tid}')
            )

            rl = QHBoxLayout(row_btn)
            rl.setContentsMargins(10, 0, 10, 0)
            rl.setSpacing(12)

            i_lbl = QLabel(row_btn)
            i_lbl.setFixedSize(16, 16)
            rl.addWidget(i_lbl)

            name_lbl = QLabel(gt(spec.name), row_btn)
            name_lbl.setObjectName('OverviewRowTitle')
            name_lbl.setFixedWidth(84)
            rl.addWidget(name_lbl)

            desc_lbl = QLabel(gt(spec.description), row_btn)
            desc_lbl.setObjectName('OverviewRowDesc')
            rl.addWidget(desc_lbl, 1)

            status_lbl = QLabel('', row_btn)
            status_lbl.setObjectName('OverviewRowPill')
            status_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            status_lbl.setFixedHeight(20)
            rl.addWidget(status_lbl)

            chevron = QLabel('›', row_btn)
            chevron.setObjectName('OverviewRowChevron')
            rl.addWidget(chevron)

            self._plan_rows[spec.id] = (row_btn, i_lbl, status_lbl, icon)
            list_layout.addWidget(row_btn)

        # 右侧：快捷操作（2×2）+ 动态建议检查
        self._side_col = QWidget(container)
        self._side_col.setFixedWidth(308)
        side_v = QVBoxLayout(self._side_col)
        side_v.setContentsMargins(0, 0, 0, 0)
        side_v.setSpacing(CARD_SPACING)

        self._quick_card = QFrame(self._side_col)
        self._quick_card.setObjectName('OverviewQuickCard')
        ql = QVBoxLayout(self._quick_card)
        ql.setContentsMargins(CARD_PADDING, 14, CARD_PADDING, 14)
        ql.setSpacing(10)

        quick_title = QLabel(gt('快捷操作'), self._quick_card)
        quick_title.setObjectName('OverviewSectionTitle')
        ql.addWidget(quick_title)

        qgrid = QGridLayout()
        qgrid.setSpacing(8)
        quick_specs = (
            (FluentIcon.SEARCH, '⌘K 搜索' if sys.platform == 'darwin' else 'Ctrl+K 搜索', self._open_search),
            (FluentIcon.DOCUMENT, '查看日志', self._open_logs),
            (FluentIcon.PHOTO, '更换背景', lambda: self._navigate('page:app_setting_interface#setting_custom_interface')),
            (FluentIcon.GAME, '游戏设置', lambda: self._navigate('page:app_setting_interface#setting_game_interface')),
        )
        for idx, (qicon, qtext, qcb) in enumerate(quick_specs):
            qbtn = PushButton(qicon, gt(qtext), self._quick_card)
            qbtn.setFixedHeight(34)
            qbtn.clicked.connect(qcb)
            qgrid.addWidget(qbtn, idx // 2, idx % 2)
        ql.addLayout(qgrid)
        side_v.addWidget(self._quick_card)

        self._checks_card = QFrame(self._side_col)
        self._checks_card.setObjectName('OverviewChecksCard')
        self._checks_layout = QVBoxLayout(self._checks_card)
        self._checks_layout.setContentsMargins(CARD_PADDING, 14, CARD_PADDING, 14)
        self._checks_layout.setSpacing(8)

        checks_hdr = QHBoxLayout()
        checks_title = QLabel(gt('建议检查'), self._checks_card)
        checks_title.setObjectName('OverviewSectionTitle')
        checks_refresh = QPushButton(gt('刷新'), self._checks_card)
        checks_refresh.setObjectName('OverviewTipAction')
        checks_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        checks_refresh.setFlat(True)
        checks_refresh.clicked.connect(self.refresh_snapshot)
        checks_hdr.addWidget(checks_title)
        checks_hdr.addStretch(1)
        checks_hdr.addWidget(checks_refresh)
        self._checks_layout.addLayout(checks_hdr)

        self._checks_items_layout = QVBoxLayout()
        self._checks_items_layout.setSpacing(8)
        self._checks_layout.addLayout(self._checks_items_layout)
        side_v.addWidget(self._checks_card)
        side_v.addStretch(1)

        self._body_layout.addWidget(self._list_card, 1, Qt.AlignmentFlag.AlignTop)
        self._body_layout.addWidget(self._side_col, 0)
        layout.addLayout(self._body_layout)
        layout.addStretch(1)

        self._scroll.setWidget(container)
        outer.addWidget(self._scroll)
        self._apply_responsive_layout(1024)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_responsive_layout(self._scroll.viewport().width())

    def _apply_responsive_layout(self, width: int) -> None:
        wide = width >= _WIDE_LAYOUT_WIDTH
        if wide == self._wide:
            return
        self._wide = wide
        for card in self._kpi_cards:
            self._kpi_grid.removeWidget(card)
        cols = 4 if wide else 2
        for idx, card in enumerate(self._kpi_cards):
            self._kpi_grid.addWidget(card, idx // cols, idx % cols)
        for col in range(4):
            self._kpi_grid.setColumnStretch(col, 1 if col < cols else 0)
        self._body_layout.setDirection(
            QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.BottomToTop
        )
        if wide:
            self._side_col.setFixedWidth(308)
        else:
            self._side_col.setMinimumWidth(0)
            self._side_col.setMaximumWidth(16777215)

    def _pill_colors(self, kind: str) -> tuple[str, str]:
        dark = isDarkTheme()
        palette = current_palette(dark)
        if kind == 'enabled':
            return (
                'rgba(108, 203, 95, 42)' if dark else 'rgba(16, 124, 16, 26)',
                '#6ccb5f' if dark else '#107c10',
            )
        if kind == 'partial':
            return (
                'rgba(96, 205, 255, 42)' if dark else 'rgba(0, 120, 212, 26)',
                palette.accent_ink,
            )
        if kind == 'warning':
            return (
                'rgba(255, 153, 164, 38)' if dark else 'rgba(197, 15, 31, 22)',
                '#ff99a4' if dark else '#c50f1f',
            )
        return (
            'rgba(255, 255, 255, 18)' if dark else 'rgba(0, 0, 0, 12)',
            palette.text_secondary,
        )

    def _apply_theme(self, *_args) -> None:
        dark = isDarkTheme()
        palette = current_palette(dark)

        # 卡片表面 60% 不透明，边框 95% 透明
        card_bg = 'rgba(39, 39, 39, 153)' if dark else 'rgba(255, 255, 255, 153)'
        card_border = 'rgba(255, 255, 255, 13)' if dark else 'rgba(0, 0, 0, 13)'
        row_hover = 'rgba(255, 255, 255, 18)' if dark else 'rgba(0, 0, 0, 10)'
        pill_bg = 'rgba(96, 205, 255, 42)' if dark else 'rgba(0, 120, 212, 26)'
        hero_grad_end = 'rgba(48, 56, 70, 153)' if dark else 'rgba(235, 245, 255, 153)'

        self._container.setStyleSheet(
            f"""
            QWidget#OverviewCanvas {{ background: transparent; }}
            QFrame#OverviewHero {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 {card_bg}, stop:1 {hero_grad_end});
                border: 1px solid {card_border};
                border-radius: {HERO_RADIUS}px;
            }}
            QFrame#OverviewKpiCard,
            QFrame#OverviewListCard,
            QFrame#OverviewQuickCard,
            QFrame#OverviewChecksCard {{
                background-color: {card_bg};
                border: 1px solid {card_border};
                border-radius: {CARD_RADIUS}px;
            }}
            QLabel {{
                background: transparent;
                border: none;
            }}
            QLabel#OverviewHeroPill {{
                color: {palette.accent_ink};
                background-color: {pill_bg};
                border-radius: 11px;
                padding: 0 10px;
                font-size: 12px;
                font-weight: 500;
            }}
            QLabel#OverviewHeroTitle {{
                color: {palette.text_primary};
                font-size: 26px;
                font-weight: 700;
            }}
            QLabel#OverviewHeroSubtitle {{
                color: {palette.text_secondary};
                font-size: 13px;
            }}
            QLabel#OverviewKpiTitle,
            QLabel#OverviewKpiHint,
            QLabel#OverviewSectionSub,
            QLabel#OverviewRowDesc,
            QLabel#OverviewTipDesc {{
                color: {palette.text_secondary};
                font-size: 12px;
            }}
            QLabel#OverviewKpiValue {{
                color: {palette.text_primary};
                font-size: 20px;
                font-weight: 700;
            }}
            QLabel#OverviewSectionTitle {{
                color: {palette.text_primary};
                font-size: 14px;
                font-weight: 600;
            }}
            QLabel#OverviewRowTitle,
            QLabel#OverviewTipTitle {{
                color: {palette.text_primary};
                font-size: 13px;
                font-weight: 600;
            }}
            QLabel#OverviewRowChevron {{
                color: {palette.text_secondary};
                font-size: 16px;
            }}
            QPushButton#OverviewFeatureRow {{
                background: transparent;
                border: none;
                border-radius: 6px;
                text-align: left;
            }}
            QPushButton#OverviewFeatureRow:hover {{
                background-color: {row_hover};
            }}
            QPushButton#OverviewTipAction {{
                color: {palette.accent_ink};
                background: transparent;
                border: none;
                font-size: 12px;
                font-weight: 600;
                padding: 2px 4px;
            }}
            QPushButton#OverviewTipAction:hover {{
                text-decoration: underline;
            }}
            """
        )

        for lbl, icon in self._kpi_icons:
            lbl.setPixmap(icon.icon().pixmap(14, 14))
        for _row, i_lbl, _status, icon in self._plan_rows.values():
            i_lbl.setPixmap(icon.icon().pixmap(16, 16))
        self.refresh_snapshot()

    def _open_privacy_pane(self, pane: str) -> None:
        QDesktopServices.openUrl(QUrl(f'x-apple.systempreferences:com.apple.preference.security?{pane}'))

    def _collect_checks(self) -> list[dict[str, str]]:
        """返回动态检查项：macOS 权限直接跳转系统设置，附拖动授权提示。"""
        checks: list[dict[str, str]] = []
        if sys.platform == 'darwin':
            try:
                from zzz_od.macos.permissions import read_permissions

                perms = read_permissions()
                for name, granted in perms.items():
                    if granted:
                        continue
                    # 模拟输入与辅助功能同属 Privacy_Accessibility，避免重复提示
                    if name == '模拟输入' and not perms['辅助功能']:
                        continue
                    pane = _PRIVACY_PANES.get(name, '')
                    desc = '未授权。点击「去系统设置」后打开开关；若列表没有本应用，请点 + 号或将本应用拖入列表勾选。'
                    checks.append({
                        'kind': 'warning',
                        'title': gt(f'{name}权限待授权'),
                        'desc': gt(desc),
                        'action_text': gt('去系统设置'),
                        'pane': pane,
                        'link': '',
                    })
            except Exception:
                pass

            try:
                from zzz_od.macos.window import cloud_client_url

                if cloud_client_url() is None:
                    checks.append({
                        'kind': 'warning',
                        'title': gt('未检测到云·绝区零'),
                        'desc': gt('未在系统中找到客户端，请先安装官方应用。'),
                        'action_text': gt('去查看'),
                        'pane': '',
                        'link': 'page:app_accounts_interface',
                    })
            except Exception:
                pass

        if not checks:
            checks.append({
                'kind': 'enabled',
                'title': gt('环境检查通过'),
                'desc': gt('当前平台所需的权限与客户端状态正常，可以直接启动一条龙。'),
                'action_text': '',
                'pane': '',
                'link': '',
            })
        return checks

    def _rebuild_checks(self, checks: list[dict[str, str]]) -> None:
        while self._checks_items_layout.count():
            item = self._checks_items_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        dark = isDarkTheme()
        warn_bg = 'rgba(255, 153, 164, 28)' if dark else 'rgba(197, 15, 31, 16)'
        ok_bg = 'rgba(108, 203, 95, 28)' if dark else 'rgba(16, 124, 16, 18)'

        for entry in checks:
            strip = QFrame(self._checks_card)
            strip.setObjectName('OverviewTipStrip')
            bg = warn_bg if entry['kind'] == 'warning' else ok_bg
            strip.setStyleSheet(
                f'QFrame#OverviewTipStrip {{ background-color: {bg}; border: none; border-radius: 6px; }}'
            )
            sl = QHBoxLayout(strip)
            sl.setContentsMargins(12, 10, 10, 10)
            sl.setSpacing(8)
            text_col = QVBoxLayout()
            text_col.setSpacing(2)
            tt = QLabel(entry['title'], strip)
            tt.setObjectName('OverviewTipTitle')
            td = QLabel(entry['desc'], strip)
            td.setObjectName('OverviewTipDesc')
            td.setWordWrap(True)
            text_col.addWidget(tt)
            text_col.addWidget(td)
            sl.addLayout(text_col, 1)

            action_text = entry['action_text']
            pane = entry['pane']
            link = entry['link']
            if action_text and pane:
                action_btn = QPushButton(action_text, strip)
                action_btn.setObjectName('OverviewTipAction')
                action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                action_btn.setFlat(True)
                action_btn.clicked.connect(lambda _=False, p=pane: self._open_privacy_pane(p))
                sl.addWidget(action_btn, 0, Qt.AlignmentFlag.AlignVCenter)
            elif action_text and link:
                action_btn = QPushButton(action_text, strip)
                action_btn.setObjectName('OverviewTipAction')
                action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                action_btn.setFlat(True)
                action_btn.clicked.connect(lambda _=False, target=link: self._navigate(target))
                sl.addWidget(action_btn, 0, Qt.AlignmentFlag.AlignVCenter)
            self._checks_items_layout.addWidget(strip)

    def _read_charge_snapshot(self) -> tuple[int, int] | None:
        """读取上次在游戏中识别到的 (电量, unix时间戳)。"""
        if not getattr(self.ctx, 'ready_for_application', False):
            return None
        try:
            run_record = self.ctx.run_context.get_run_record(
                app_id=charge_plan_const.APP_ID,
                instance_idx=self.ctx.current_instance_idx,
            )
            if isinstance(run_record, ChargePlanRunRecord):
                power, record_time = run_record.charge_power_snapshot
                if record_time and record_time > 0:
                    return int(power), int(record_time)
        except Exception:
            pass
        return None

    def _tick_charge_card(self) -> None:
        cap = ChargePlanRunRecord.MAX_CHARGE_POWER
        snapshot = self._charge_snapshot
        if snapshot is None:
            self._charge_timer.stop()
            self._charge_badge.hide()
            self._kpi_values['charge'].setText(f'— / {cap}')
            self._kpi_bars['charge'].set_fraction(0.0)
            plan_count = 0
            if getattr(self.ctx, 'ready_for_application', False):
                cp_cfg = self._model.get_charge_plan_config()
                plan_count = len(getattr(cp_cfg, 'plan_list', ()) or ())
            hint = f'运行一次体力计划后显示 · 当前 {plan_count} 项计划' if plan_count else '运行一次体力计划后显示'
            self._kpi_hints['charge'].setText(gt(hint))
            return

        saved_power, record_ts = snapshot
        now = datetime.now()
        read_at = datetime.fromtimestamp(record_ts)
        elapsed = max(0.0, (now - read_at).total_seconds())
        gained = int(elapsed // _SECONDS_PER_CHARGE)
        estimated = max(saved_power, min(saved_power + gained, cap))

        self._kpi_values['charge'].setText(f'{estimated} / {cap}')
        self._kpi_bars['charge'].set_fraction(estimated / cap)

        read_note = f'{_format_when(read_at, now)} 时为 {saved_power}'
        if estimated >= cap:
            self._kpi_hints['charge'].setText(gt(f'已回满 · {read_note}'))
            bg, fg = self._pill_colors('enabled')
            self._charge_badge.setText(gt('已回满'))
            self._charge_badge.setStyleSheet(
                f'background-color: {bg}; color: {fg}; border-radius: 11px; '
                'padding: 0 8px; font-size: 11px; font-weight: 600;'
            )
            self._charge_badge.show()
            self._charge_timer.stop()
            return

        full_at = read_at + timedelta(seconds=max(0, cap - saved_power) * _SECONDS_PER_CHARGE)
        left_sec = math.ceil(_SECONDS_PER_CHARGE - (elapsed % _SECONDS_PER_CHARGE))
        mins, secs = divmod(max(0, left_sec), 60)
        bg, fg = self._pill_colors('partial')
        self._charge_badge.setText(f'+1 · {mins}:{secs:02d}')
        self._charge_badge.setStyleSheet(
            f'background-color: {bg}; color: {fg}; border-radius: 11px; '
            'padding: 0 8px; font-size: 11px; font-weight: 600;'
        )
        self._charge_badge.show()
        self._kpi_hints['charge'].setText(gt(f'约{_format_when(full_at, now)} 回满 · {read_note}'))
        if self.isVisible() and not self._charge_timer.isActive():
            self._charge_timer.start()

    def _refresh_progress_card(self, key: str, task_ids: tuple[str, ...], period: str) -> None:
        """进度 = 已完成 / 已启用，完成状态取自运行记录。"""
        if not getattr(self.ctx, 'ready_for_application', False):
            self._kpi_values[key].setText('—')
            self._kpi_bars[key].set_blank()
            return
        items = self._model.progress(task_ids)
        remaining = [app_display_info(app_id)[0] for app_id, done in items if not done]
        self._kpi_values[key].setText(f'{len(items) - len(remaining)} / {len(items)}')
        self._kpi_bars[key].set_segments([done for _, done in items])
        if not items:
            hint = f'没有启用{period}任务'
        elif not remaining:
            hint = f'{period}任务都完成了'
        else:
            names = '、'.join(remaining[:3])
            hint = f'剩余：{names}' + (f' 等 {len(remaining)} 项' if len(remaining) > 3 else '')
        self._kpi_hints[key].setText(gt(hint))

    def _on_start_one_dragon(self) -> None:
        """运行前检查客户端与模型；通过后直接跳转到日志页并启动一条龙。"""
        issues = check_pre_flight(self.ctx)
        if issues:
            dialog = PreFlightCheckDialog([message for message, _, _ in issues], self.window())
            if dialog.exec():
                _, page, sub_page = issues[0]
                self._navigate(f'page:{page}#{sub_page}' if sub_page else f'page:{page}')
                return
        log_page = getattr(self.window(), 'log_interface', None)
        if log_page is not None:
            self._navigate('page:log_interface')
            QTimer.singleShot(0, log_page.run_one_dragon)
            return
        self.ctx.signal.start_onedragon = True
        self._navigate('page:one_dragon_interface')

    def _populate_single_run_menu(self) -> None:
        self._single_run_menu.clear()
        if not getattr(self.ctx, 'ready_for_application', False):
            placeholder = Action(gt('正在初始化…'), parent=self._single_run_menu)
            placeholder.setEnabled(False)
            self._single_run_menu.addAction(placeholder)
            return
        run_ctx = self.ctx.run_context
        apps = list(getattr(run_ctx, 'standalone_apps', ()))
        if not apps:
            placeholder = Action(gt('暂无可运行单项'), parent=self._single_run_menu)
            placeholder.setEnabled(False)
            self._single_run_menu.addAction(placeholder)
            return
        seen: set[str] = set()
        for app_id in apps:
            if app_id in seen:
                continue
            seen.add(app_id)
            name = run_ctx.get_application_name(app_id) or app_id
            action = Action(FluentIcon.PLAY, gt(name), parent=self._single_run_menu)
            action.triggered.connect(lambda _=False, aid=app_id: self._on_run_single_app(aid))
            self._single_run_menu.addAction(action)
        self._single_run_menu.addSeparator()
        more_action = Action(FluentIcon.COMMAND_PROMPT, gt('打开「日志」页'), parent=self._single_run_menu)
        more_action.triggered.connect(lambda: self._navigate('page:log_interface'))
        self._single_run_menu.addAction(more_action)

    def _on_run_single_app(self, app_id: str) -> None:
        cfg = getattr(self.ctx, 'standalone_app_config', None)
        if cfg is not None:
            cfg.active_app_id = app_id
        self._navigate('page:log_interface')
        win = self.window()
        log_page = getattr(win, 'log_interface', None)
        if log_page is not None and hasattr(log_page, 'run_single_app'):
            QTimer.singleShot(0, lambda aid=app_id: log_page.run_single_app(aid))

    def _navigate(self, link: str) -> None:
        win = self.window()
        nav = getattr(win, 'navigate', None)
        if callable(nav):
            nav(link)

    def _open_search(self) -> None:
        win = self.window()
        opener = getattr(win, 'open_search', None)
        if callable(opener):
            opener()

    def _open_logs(self) -> None:
        self._navigate('page:log_interface')

    def refresh_snapshot(self) -> None:
        """从 ctx、ChargePlanRunRecord 与 OneDragonTaskModel 刷新总览全部区域。"""
        self._populate_single_run_menu()
        instance = getattr(getattr(self.ctx, 'one_dragon_config', None), 'current_active_instance', None)
        instance_name = getattr(instance, 'name', '—') if instance is not None else '—'
        self._hero_title.setText(gt(f'当前实例：{instance_name}'))

        # 动态检查项与 Hero 胶囊
        checks = self._collect_checks()
        self._rebuild_checks(checks)
        warn_count = sum(1 for entry in checks if entry['kind'] == 'warning')
        if warn_count > 0:
            bg, fg = self._pill_colors('warning')
            self._hero_pill.setText(gt(f'● 总览 · 待检查 {warn_count} 项'))
        else:
            bg, fg = self._pill_colors('enabled')
            self._hero_pill.setText(gt('● 总览 · 准备就绪'))
        self._hero_pill.setStyleSheet(
            f'background-color: {bg}; color: {fg}; border-radius: 11px; '
            'padding: 0 10px; font-size: 12px; font-weight: 500;'
        )

        # KPI: 电量与养成（复用 ChargePlanRunRecord 快照 + 每 6 分钟恢复 1 点倒计时）
        self._charge_snapshot = self._read_charge_snapshot()
        self._tick_charge_card()

        # KPI: 日常进度、本周周常
        self._refresh_progress_card('daily', _DAILY_TASK_IDS, '今日')
        self._refresh_progress_card('weekly', _WEEKLY_TASK_IDS, '本周')

        # KPI: 当前环境（定时启动标注为后续规划）
        win = self.window()
        tb = getattr(win, 'titleBar', None)
        code_ver = getattr(tb, 'code_version', '')
        platform_label = 'macOS · 云绝' if sys.platform == 'darwin' else 'Windows'
        self._kpi_values['env'].setText(platform_label)
        self._kpi_hints['env'].setText(
            gt(f'版本 {code_ver} · 定时启动：后续规划') if code_ver else gt('定时启动：后续规划')
        )
        self._kpi_bars['env'].set_blank()

        # 左侧「一条龙执行清单」实时刷新
        enabled_tasks = 0
        total_tasks = len(self._plan_rows)
        for task_id, (_row, _icon_lbl, status_lbl, _icon) in self._plan_rows.items():
            kind, text = self._model.task_status(task_id)
            if kind in ('enabled', 'partial'):
                enabled_tasks += 1
            bg, fg = self._pill_colors(kind)
            status_lbl.setText(gt(text))
            status_lbl.setStyleSheet(
                f'background-color: {bg}; color: {fg}; border-radius: 10px; '
                'padding: 0 9px; font-size: 11px; font-weight: 600;'
            )
        if getattr(self.ctx, 'ready_for_application', False):
            self._list_summary.setText(gt(f'已启用 {enabled_tasks} / {total_tasks} 组任务'))
        else:
            self._list_summary.setText(gt('等待上下文初始化'))

    def on_interface_shown(self) -> None:
        super().on_interface_shown()
        win = self.window()
        if win is not None and hasattr(win, 'areaLayout') and self._saved_area_margins is None:
            self._saved_area_margins = win.areaLayout.contentsMargins()
            win.areaLayout.setContentsMargins(0, 0, 0, 0)
        self.refresh_snapshot()

    def on_interface_leave(self) -> None:
        self._charge_timer.stop()
        win = self.window()
        if win is not None and hasattr(win, 'areaLayout') and self._saved_area_margins is not None:
            win.areaLayout.setContentsMargins(self._saved_area_margins)
            self._saved_area_margins = None
