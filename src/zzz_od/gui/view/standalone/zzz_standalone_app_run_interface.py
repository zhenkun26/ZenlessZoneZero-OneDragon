from __future__ import annotations

import contextlib

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (
    FluentIcon,
    PushButton,
    SearchLineEdit,
    SpinBox,
    TransparentToolButton,
    isDarkTheme,
    qconfig,
    themeColor,
)

from one_dragon.base.operation.application import application_const
from one_dragon.base.operation.application.application_run_context import (
    ApplicationRunContextStateEventEnum,
    RunFinishReason,
)
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from one_dragon_qt.common.design_tokens import current_palette
from one_dragon_qt.view.app_run_interface import AppRunner, SplitAppRunInterface
from one_dragon_qt.widgets.setting_card.help_card import HelpCard
from one_dragon_qt.windows.main_app_window_base import MainAppWindowBase
from zzz_od.context.zzz_context import ZContext


class _LoopAppRunner(AppRunner):
    """支持按循环次数连续执行单个应用的运行线程。"""

    def __init__(self, ctx: ZContext):
        super().__init__(ctx)
        self.loop_count: int = 1

    def run(self) -> None:
        bus = self.ctx.run_context.event_bus
        bus.listen_event(ApplicationRunContextStateEventEnum.START, self._on_state_changed)
        bus.listen_event(ApplicationRunContextStateEventEnum.PAUSE, self._on_state_changed)
        bus.listen_event(ApplicationRunContextStateEventEnum.STOP, self._on_state_changed)
        bus.listen_event(ApplicationRunContextStateEventEnum.RESUME, self._on_state_changed)
        try:
            total = max(1, self.loop_count)
            app_name = self.app_id
            if self.ctx.run_context.is_app_registered(self.app_id):
                app_name = self.ctx.run_context.get_application_name(self.app_id) or self.app_id
            for idx in range(1, total + 1):
                if total > 1:
                    log.info(f'单一运行：开始执行「{app_name}」第 {idx}/{total} 次')
                self.run_result = self.ctx.run_context.run_application(
                    app_id=self.app_id,
                    instance_idx=self.ctx.current_instance_idx,
                    group_id=application_const.DEFAULT_GROUP_ID,
                )
                if self.run_result is None or self.run_result.finish_reason != RunFinishReason.COMPLETED:
                    break
        finally:
            bus.unlisten_all_event(self)


class _SingleActionRow(QFrame):
    """单一行为展开行：点击选中，点击右侧「运行」按循环次数执行。"""

    selected_signal = Signal(str)
    run_signal = Signal(str)
    setting_signal = Signal(str)

    def __init__(self, app_id: str, app_name: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.app_id = app_id
        self.app_name = app_name
        self._selected = False
        self.setObjectName('SingleActionRow')
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 10, 8)
        row.setSpacing(8)

        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(16, 16)
        row.addWidget(self.icon_label)

        self.title_label = QLabel(gt(app_name), self)
        self.title_label.setObjectName('SingleActionTitle')
        row.addWidget(self.title_label, 1)

        self.setting_btn = TransparentToolButton(FluentIcon.SETTING, self)
        self.setting_btn.setToolTip(gt('打开设置'))
        self.setting_btn.clicked.connect(lambda: self.setting_signal.emit(self.app_id))
        row.addWidget(self.setting_btn)

        self.run_btn = PushButton(FluentIcon.PLAY, gt('运行'), self)
        self.run_btn.setFixedHeight(28)
        self.run_btn.clicked.connect(lambda: self.run_signal.emit(self.app_id))
        row.addWidget(self.run_btn)

        self._apply_style()

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        self._apply_style()

    def set_setting_visible(self, visible: bool) -> None:
        self.setting_btn.setVisible(visible)

    def _apply_style(self) -> None:
        dark = isDarkTheme()
        palette = current_palette(dark)
        if self._selected:
            bg = 'rgba(255, 255, 255, 190)' if not dark else 'rgba(55, 55, 55, 190)'
            border = themeColor().name()
            self.icon_label.setPixmap(FluentIcon.GAME.icon(color=themeColor()).pixmap(16, 16))
        else:
            bg = 'rgba(255, 255, 255, 153)' if not dark else 'rgba(39, 39, 39, 153)'
            border = 'rgba(0, 0, 0, 13)' if not dark else 'rgba(255, 255, 255, 13)'
            self.icon_label.setPixmap(FluentIcon.GAME.icon().pixmap(16, 16))

        self.setStyleSheet(
            f"""
            QFrame#SingleActionRow {{
                background-color: {bg};
                border: 1px solid {border};
                border-radius: 8px;
            }}
            QLabel#SingleActionTitle {{
                color: {palette.text_primary};
                font-size: 13px;
                font-weight: {'600' if self._selected else '400'};
                background: transparent;
                border: none;
            }}
            """
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.selected_signal.emit(self.app_id)
        super().mousePressEvent(event)


class ZStandaloneAppRunInterface(SplitAppRunInterface):
    """单一运行界面：直接展开所有可单独执行的行为，支持点击运行与循环次数。"""

    def __init__(self, ctx: ZContext, parent=None):
        self.ctx: ZContext = ctx
        self._rows: list[_SingleActionRow] = []
        self._row_map: dict[str, _SingleActionRow] = {}
        self._rows_layout: QVBoxLayout | None = None
        self._empty_label: QLabel | None = None
        self._loop_bar: QFrame | None = None

        SplitAppRunInterface.__init__(
            self,
            ctx=ctx,
            app_id='',
            object_name='standalone_app_run_interface',
            nav_text_cn='单一运行',
            nav_icon=FluentIcon.APPLICATION,
            parent=parent,
            left_stretch=1,
            right_stretch=1,
        )
        # 用支持循环次数的运行器替换默认 AppRunner
        self.app_runner = _LoopAppRunner(self.ctx)
        self.app_runner.state_changed.connect(self.on_context_state_changed)
        qconfig.themeChanged.connect(self._apply_theme)
        self._apply_theme()

    def get_widget_at_top(self) -> QWidget:
        return HelpCard(
            url='https://one-dragon.com/zzz/zh/feat/feat_standalone_app.html',
            title='单一运行说明',
            content='所有单一行为已全部展开，点击「运行」即可立即执行，可在左侧调整循环次数。',
        )

    def get_left_widget(self) -> QWidget:
        left = QWidget()
        layout = QVBoxLayout(left)
        layout.setContentsMargins(0, 0, 12, 12)
        layout.setSpacing(8)

        # 搜索框
        self.search_edit = SearchLineEdit(left)
        self.search_edit.setPlaceholderText(gt('搜索单一行为...'))
        self.search_edit.textChanged.connect(self._filter_rows)
        layout.addWidget(self.search_edit)

        # 循环次数小设置
        self._loop_bar = QFrame(left)
        self._loop_bar.setObjectName('SingleLoopBar')
        loop_layout = QHBoxLayout(self._loop_bar)
        loop_layout.setContentsMargins(12, 8, 12, 8)
        loop_layout.setSpacing(8)

        loop_icon = QLabel(self._loop_bar)
        loop_icon.setPixmap(FluentIcon.SYNC.icon().pixmap(15, 15))
        loop_layout.addWidget(loop_icon)

        loop_text_col = QVBoxLayout()
        loop_text_col.setSpacing(1)
        self._loop_title = QLabel(gt('循环次数'), self._loop_bar)
        self._loop_title.setObjectName('SingleLoopTitle')
        self._loop_desc = QLabel(gt('点击「运行」或「开始」时连续执行'), self._loop_bar)
        self._loop_desc.setObjectName('SingleLoopDesc')
        loop_text_col.addWidget(self._loop_title)
        loop_text_col.addWidget(self._loop_desc)
        loop_layout.addLayout(loop_text_col, 1)

        self.loop_spin = SpinBox(self._loop_bar)
        self.loop_spin.setRange(1, 99)
        self.loop_spin.setValue(1)
        self.loop_spin.setFixedWidth(120)
        loop_layout.addWidget(self.loop_spin)
        layout.addWidget(self._loop_bar)

        # 展开的行为列表容器
        rows_host = QWidget(left)
        self._rows_layout = QVBoxLayout(rows_host)
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(6)
        layout.addWidget(rows_host)

        self._empty_label = QLabel(gt('未找到匹配的单一行为'), left)
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.hide()
        layout.addWidget(self._empty_label)

        layout.addStretch(1)
        return left

    def _apply_theme(self, *_args) -> None:
        dark = isDarkTheme()
        palette = current_palette(dark)
        if self._loop_bar is not None:
            bg = 'rgba(39, 39, 39, 153)' if dark else 'rgba(255, 255, 255, 153)'
            border = 'rgba(255, 255, 255, 13)' if dark else 'rgba(0, 0, 0, 13)'
            self._loop_bar.setStyleSheet(
                f"""
                QFrame#SingleLoopBar {{
                    background-color: {bg};
                    border: 1px solid {border};
                    border-radius: 8px;
                }}
                QLabel#SingleLoopTitle {{
                    color: {palette.text_primary};
                    font-size: 13px;
                    font-weight: 600;
                    background: transparent;
                    border: none;
                }}
                QLabel#SingleLoopDesc {{
                    color: {palette.text_secondary};
                    font-size: 11px;
                    background: transparent;
                    border: none;
                }}
                """
            )
        if self._empty_label is not None:
            self._empty_label.setStyleSheet(
                f'color: {palette.text_secondary}; font-size: 12px; padding: 16px;'
            )
        for row in self._rows:
            row._apply_style()

    def _get_all_apps(self) -> list[tuple[str, str]]:
        result: list[tuple[str, str]] = []
        seen: set[str] = set()
        for app_id in self.ctx.run_context.standalone_apps:
            if app_id in seen:
                continue
            seen.add(app_id)
            name = self.ctx.run_context.get_application_name(app_id) or app_id
            result.append((app_id, name))
        return result

    def _rebuild_rows(self) -> None:
        if self._rows_layout is None:
            return
        while self._rows_layout.count():
            item = self._rows_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._rows.clear()
        self._row_map.clear()

        apps = self._get_all_apps()
        for app_id, app_name in apps:
            row = _SingleActionRow(app_id, app_name, self)
            row.selected_signal.connect(self._on_app_selected)
            row.run_signal.connect(self._on_app_run_clicked)
            row.setting_signal.connect(self._on_app_setting_clicked)
            self._rows_layout.addWidget(row)
            self._rows.append(row)
            self._row_map[app_id] = row

        self._update_setting_btn_visibility()
        self._filter_rows(self.search_edit.text() if hasattr(self, 'search_edit') else '')

        active_id = getattr(getattr(self.ctx, 'standalone_app_config', None), 'active_app_id', '')
        valid_ids = [aid for aid, _ in apps]
        target = active_id if active_id in valid_ids else (valid_ids[0] if valid_ids else '')
        if target:
            self._select_app(target)

    def _filter_rows(self, keyword: str) -> None:
        query = keyword.strip().lower()
        visible = 0
        for row in self._rows:
            matched = not query or query in row.app_name.lower() or query in gt(row.app_name).lower()
            row.setVisible(matched)
            if matched:
                visible += 1
        if self._empty_label is not None:
            self._empty_label.setVisible(bool(self._rows) and visible == 0)

    def _select_app(self, app_id: str) -> None:
        self.app_id = app_id
        cfg = getattr(self.ctx, 'standalone_app_config', None)
        if cfg is not None:
            cfg.active_app_id = app_id
        for row in self._rows:
            row.set_selected(row.app_id == app_id)

    def _on_app_selected(self, app_id: str) -> None:
        self._select_app(app_id)

    def _on_app_run_clicked(self, app_id: str) -> None:
        self._select_app(app_id)
        if self.ctx.run_context.is_context_stop:
            self.run_app()
        else:
            log.error('已有应用在运行中，请先停止后再运行')

    def _on_app_setting_clicked(self, app_id: str) -> None:
        window = self.window()
        if not isinstance(window, MainAppWindowBase):
            return
        row = self._row_map.get(app_id)
        target = row.setting_btn if row is not None else self
        window.app_setting_manager.show_app_setting(
            app_id=app_id,
            parent=self,
            group_id=application_const.DEFAULT_GROUP_ID,
            target=target,
        )

    def _update_setting_btn_visibility(self) -> None:
        window = self.window()
        if not isinstance(window, MainAppWindowBase):
            return
        settable = window.app_setting_manager.settable_app_ids
        for row in self._rows:
            row.set_setting_visible(row.app_id in settable)

    def run_app(self) -> None:
        if not self.app_id:
            log.error('请先选择要运行的单一行为')
            return
        if self.app_runner.isRunning():
            log.error('已有应用在运行中')
            return
        self.app_runner.app_id = self.app_id
        self.app_runner.loop_count = self.loop_spin.value()
        self.app_runner.start()

    def on_interface_shown(self) -> None:
        SplitAppRunInterface.on_interface_shown(self)
        self._rebuild_rows()
        window = self.window()
        if isinstance(window, MainAppWindowBase):
            window.app_setting_manager.ready.connect(self._update_setting_btn_visibility)

    def on_interface_hidden(self) -> None:
        SplitAppRunInterface.on_interface_hidden(self)
        window = self.window()
        if isinstance(window, MainAppWindowBase):
            with contextlib.suppress(RuntimeError):
                window.app_setting_manager.ready.disconnect(self._update_setting_btn_visibility)
