"""可视化运行日志页（仿照 March7thAssistant 运行页风格）。

左侧导航独立入口「日志」，统一展示当前运行任务状态、循环次数控制、
启停按钮与三栏结构化 LogDisplayCard，并保留打开 `.log` 文件夹入口。
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (
    FluentIcon,
    PrimaryPushButton,
    PushButton,
    SpinBox,
    SubtitleLabel,
    isDarkTheme,
    qconfig,
)

from one_dragon.base.config.one_dragon_config import AfterDoneOpEnum
from one_dragon.base.operation.application import application_const
from one_dragon.base.operation.application.application_run_context import (
    ApplicationRunContextStateEventEnum,
)
from one_dragon.base.operation.context_event_bus import ContextEventItem
from one_dragon.base.operation.one_dragon_context import ContextKeyboardEventEnum
from one_dragon.base.operation.one_dragon_finalizer import (
    AfterDoneRequest,
    execute_after_done,
)
from one_dragon.utils import os_utils
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from one_dragon_qt.common.design_tokens import (
    CARD_PADDING,
    CARD_RADIUS,
    current_palette,
)
from one_dragon_qt.widgets.base_interface import BaseInterface
from one_dragon_qt.widgets.log_display_card import LogDisplayCard
from zzz_od.context.zzz_context import ZContext
from zzz_od.gui.view.standalone.zzz_standalone_app_run_interface import _LoopAppRunner


class LogInterface(BaseInterface):
    """独立可视化日志页：实时承接任意入口发起的运行输出。"""

    _run_event = Signal()
    _start_key_pressed = Signal()

    def __init__(self, ctx: ZContext, parent: QWidget | None = None):
        self.ctx: ZContext = ctx
        self._current_app_id: str = ''
        super().__init__(
            object_name='log_interface',
            nav_text_cn='日志',
            nav_icon=FluentIcon.COMMAND_PROMPT,
            parent=parent,
        )
        self._runner = _LoopAppRunner(self.ctx)
        self._runner.state_changed.connect(self._refresh_state)
        self._runner.finished.connect(self._on_runner_finished)
        self._build_ui()
        self._apply_theme()
        self._run_event.connect(self._refresh_state)
        self._start_key_pressed.connect(self._on_start_clicked)
        # 不随页面隐藏解除：从一条龙页等入口发起运行时本页尚未打开，否则会缺掉开头的日志
        for event in (
            ApplicationRunContextStateEventEnum.START,
            ApplicationRunContextStateEventEnum.PAUSE,
            ApplicationRunContextStateEventEnum.RESUME,
            ApplicationRunContextStateEventEnum.STOP,
        ):
            self.ctx.run_context.event_bus.listen_event(event, self._on_run_state_event)
        qconfig.themeChanged.connect(self._apply_theme)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)

        # 顶部运行状态卡
        self._header_card = QFrame(self)
        self._header_card.setObjectName('LogHeaderCard')
        header = QHBoxLayout(self._header_card)
        header.setContentsMargins(CARD_PADDING, 14, CARD_PADDING, 14)
        header.setSpacing(12)

        title_col = QVBoxLayout()
        title_col.setSpacing(4)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self._title_label = SubtitleLabel(gt('运行日志'), self._header_card)
        self._status_pill = QLabel(gt('空闲'), self._header_card)
        self._status_pill.setObjectName('LogStatusPill')
        self._status_pill.setFixedHeight(22)
        self._status_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_row.addWidget(self._title_label)
        title_row.addWidget(self._status_pill)
        title_row.addStretch(1)
        title_col.addLayout(title_row)

        self._sub_label = QLabel(
            gt('从总览「启动一条龙」或「运行单项」启动后，这里会实时显示结构化运行日志。'),
            self._header_card,
        )
        self._sub_label.setObjectName('LogHeaderSub')
        self._sub_label.setWordWrap(True)
        title_col.addWidget(self._sub_label)
        header.addLayout(title_col, 1)

        # 循环次数控制
        self._loop_label = QLabel(gt('循环'), self._header_card)
        self._loop_label.setObjectName('LogHeaderSub')
        self.loop_spin = SpinBox(self._header_card)
        self.loop_spin.setRange(1, 99)
        self.loop_spin.setValue(1)
        self.loop_spin.setFixedWidth(108)
        header.addWidget(self._loop_label)
        header.addWidget(self.loop_spin)

        self._start_btn = PrimaryPushButton(FluentIcon.PLAY, gt('开始'), self._header_card)
        self._start_btn.setFixedHeight(32)
        self._start_btn.clicked.connect(self._on_start_clicked)
        header.addWidget(self._start_btn)

        self._stop_btn = PushButton(FluentIcon.CLOSE, gt('停止'), self._header_card)
        self._stop_btn.setFixedHeight(32)
        self._stop_btn.clicked.connect(self._on_stop_clicked)
        header.addWidget(self._stop_btn)

        self._folder_btn = PushButton(FluentIcon.FOLDER, gt('打开日志文件夹'), self._header_card)
        self._folder_btn.setFixedHeight(32)
        self._folder_btn.clicked.connect(self._open_log_folder)
        header.addWidget(self._folder_btn)

        root.addWidget(self._header_card)

        # 主体：结构化日志卡片
        self.log_card = LogDisplayCard(self)
        root.addWidget(self.log_card, 1)

    def _apply_theme(self, *_args) -> None:
        dark = isDarkTheme()
        palette = current_palette(dark)
        card_bg = 'rgba(39, 39, 39, 153)' if dark else 'rgba(255, 255, 255, 153)'
        card_border = 'rgba(255, 255, 255, 13)' if dark else 'rgba(0, 0, 0, 13)'
        self._header_card.setStyleSheet(
            f"""
            QFrame#LogHeaderCard {{
                background-color: {card_bg};
                border: 1px solid {card_border};
                border-radius: {CARD_RADIUS}px;
            }}
            QLabel#LogHeaderSub {{
                color: {palette.text_secondary};
                font-size: 12px;
                background: transparent;
                border: none;
            }}
            """
        )
        self._refresh_state()

    def _open_log_folder(self) -> None:
        log_dir = Path(os_utils.get_path_under_work_dir('.log'))
        log_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_dir)))

    def _refresh_state(self) -> None:
        dark = isDarkTheme()
        palette = current_palette(dark)
        run_ctx = self.ctx.run_context
        if run_ctx.is_context_pause:
            bg = 'rgba(96, 205, 255, 42)' if dark else 'rgba(0, 120, 212, 26)'
            fg = palette.accent_ink
            self._status_pill.setText(gt('暂停中'))
            self._start_btn.setText(gt('继续'))
            self._start_btn.setIcon(FluentIcon.PLAY)
            if not self.log_card.is_pause:
                self.log_card.pause()
        elif run_ctx.is_context_running or self._runner.isRunning():
            bg = 'rgba(108, 203, 95, 42)' if dark else 'rgba(16, 124, 16, 26)'
            fg = '#6ccb5f' if dark else '#107c10'
            self._status_pill.setText(gt('运行中'))
            self._start_btn.setText(gt('暂停'))
            self._start_btn.setIcon(FluentIcon.PAUSE)
            if not self.log_card.is_running:
                self.log_card.start()
        else:
            bg = 'rgba(255, 255, 255, 18)' if dark else 'rgba(0, 0, 0, 12)'
            fg = palette.text_secondary
            self._status_pill.setText(gt('空闲'))
            self._start_btn.setText(gt('开始'))
            self._start_btn.setIcon(FluentIcon.PLAY)
            if self.log_card.is_running or self.log_card.is_pause:
                self.log_card.stop()

        self._status_pill.setStyleSheet(
            f'background-color: {bg}; color: {fg}; border-radius: 11px; '
            'padding: 0 10px; font-size: 11px; font-weight: 600;'
        )

        # 其他入口发起的运行也记为当前任务，结束后标题和「开始」仍指向它
        if not run_ctx.is_context_stop and not self._runner.isRunning() and run_ctx.current_app_id:
            self._current_app_id = run_ctx.current_app_id
        active_id = run_ctx.current_app_id or self._current_app_id
        if active_id and run_ctx.is_app_registered(active_id):
            name = run_ctx.get_application_name(active_id) or active_id
            self._title_label.setText(gt(f'运行日志 · {name}'))
        else:
            self._title_label.setText(gt('运行日志'))

    def _on_runner_finished(self) -> None:
        self._refresh_state()
        if self._runner.app_id != application_const.ONE_DRAGON_APP_ID:
            return
        after_done = self.ctx.one_dragon_config.after_done
        if after_done == AfterDoneOpEnum.NONE.value.value:
            return
        execute_after_done(
            self.ctx,
            self._runner.run_result,
            AfterDoneRequest(
                close_game=after_done == AfterDoneOpEnum.CLOSE_GAME.value.value,
                shutdown_seconds=(
                    60 if after_done == AfterDoneOpEnum.SHUTDOWN.value.value else None
                ),
                hibernate=after_done == AfterDoneOpEnum.HIBERNATE.value.value,
                sleep=after_done == AfterDoneOpEnum.SLEEP.value.value,
            ),
        )

    def run_one_dragon(self) -> None:
        """从总览「启动一条龙」直接跳转并启动一条龙，实时显示日志。"""
        app_id = application_const.ONE_DRAGON_APP_ID
        self._current_app_id = app_id
        if not self.ctx.run_context.is_context_stop:
            log.error('已有应用在运行中，请先停止后再运行')
            self._refresh_state()
            return
        if self._runner.isRunning():
            log.error('已有应用在运行中')
            return
        self._runner.app_id = app_id
        self._runner.loop_count = 1
        self.log_card.start(clear_log=True)
        log.info('正在启动：一条龙…')
        self._runner.start()
        self._refresh_state()

    def run_single_app(self, app_id: str, loop_count: int | None = None) -> None:
        """从总览「运行单项」或其他入口触发单项运行并实时显示日志。"""
        if not app_id:
            return
        self._current_app_id = app_id
        cfg = getattr(self.ctx, 'standalone_app_config', None)
        if cfg is not None:
            cfg.active_app_id = app_id
        if not self.ctx.run_context.is_context_stop:
            log.error('已有应用在运行中，请先停止后再运行')
            self._refresh_state()
            return
        if self._runner.isRunning():
            log.error('已有应用在运行中')
            return
        name = app_id
        if self.ctx.run_context.is_app_registered(app_id):
            name = self.ctx.run_context.get_application_name(app_id) or app_id
        self._runner.app_id = app_id
        self._runner.loop_count = loop_count if loop_count is not None else self.loop_spin.value()
        self.log_card.start(clear_log=True)
        log.info(f'正在启动：{name}…')
        self._runner.start()
        self._refresh_state()

    def _on_start_clicked(self) -> None:
        run_ctx = self.ctx.run_context
        if run_ctx.is_context_running or run_ctx.is_context_pause:
            run_ctx.switch_context_pause_and_run()
            return
        target = self._current_app_id or getattr(
            getattr(self.ctx, 'standalone_app_config', None), 'active_app_id', ''
        )
        if not target:
            log.error('请先在总览「运行单项」中选择一个任务')
            return
        if target == application_const.ONE_DRAGON_APP_ID:
            self.run_one_dragon()
            return
        self.run_single_app(target)

    def _on_stop_clicked(self) -> None:
        self.ctx.run_context.stop_running()

    def _on_run_state_event(self, _event: ContextEventItem) -> None:
        """事件回调不在界面线程，通过信号转回界面线程刷新。"""
        self._run_event.emit()

    def _on_key_press(self, event: ContextEventItem) -> None:
        if event.data == self.ctx.key_start_running and self.ctx.run_context.is_context_stop:
            self._start_key_pressed.emit()

    def on_interface_shown(self) -> None:
        super().on_interface_shown()
        self.ctx.listen_event(ContextKeyboardEventEnum.PRESS.value, self._on_key_press)
        self._refresh_state()

    def set_backdrop_mode(self, enabled: bool) -> None:
        """与主窗口共用背景图时保持页面底色透明。"""
        self.setStyleSheet('QWidget#log_interface { background: transparent; }' if enabled else '')

    def on_interface_hidden(self) -> None:
        super().on_interface_hidden()
        self.ctx.unlisten_all_event(self)
