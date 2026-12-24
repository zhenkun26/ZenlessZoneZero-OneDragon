"""结构化日志面板（参考 March7thAssistant LogPanel / LogView 重构）。

保留原有 LogDisplayCard 公开 API（start / pause / stop / update_logs / clear），
升级为：
- 直接读取 logging.LogRecord 的时间、级别与消息三列对齐排版（换行对齐消息列）
- 顶部筛选胶囊：全部 / 重要信息 / 警告和错误 N（实时计数角标）
- 操作按钮：打开日志文件夹、复制、滚动离开底部时浮现「回到最新」
- 5000 行上限与 120ms 批量刷新，隐藏时仅攒队列不逐行重排
"""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetricsF,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextOption,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)
from qfluentwidgets import (
    FluentIcon,
    PushButton,
    TransparentPushButton,
    isDarkTheme,
    qconfig,
)

from one_dragon.utils import os_utils
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log as od_log
from one_dragon.yolo.log_utils import log as yolo_log
from one_dragon_qt.common.design_tokens import (
    CARD_RADIUS,
    current_palette,
)

MAX_LINES = 5000
_TIME_WIDTH = 82
_LEVEL_GAP = 14

_LEVEL_LABELS: dict[str, str] = {
    'debug': '调试',
    'info': '信息',
    'warning': '警告',
    'error': '错误',
}

_IMPORTANT_KEYWORDS: tuple[str, ...] = (
    '开始',
    '完成',
    '结束',
    '停止',
    '失败',
    '错误',
    '异常',
    '警告',
    '启动',
    '切换',
    '进入',
    '体力',
    '电量',
    '领取',
    '签到',
    '重试',
    '跳过',
)


@dataclass(frozen=True)
class LogEntry:
    """单条结构化日志记录。"""

    time: str
    level: str  # 'debug' | 'info' | 'warning' | 'error'
    text: str
    important: bool = False


def _normalize_level(levelno: int) -> str:
    if levelno >= logging.ERROR:
        return 'error'
    if levelno >= logging.WARNING:
        return 'warning'
    if levelno >= logging.INFO:
        return 'info'
    return 'debug'


def _is_important(level: str, text: str) -> bool:
    if level in ('warning', 'error'):
        return True
    return any(kw in text for kw in _IMPORTANT_KEYWORDS)


def _mono_font(size: int = 12) -> QFont:
    font = QFont()
    font.setFamilies(['SF Mono', 'Menlo', 'Monaco', 'Consolas', 'Courier New'])
    font.setPointSize(size)
    return font


class LogReceiver(logging.Handler):
    """线程安全的日志接收器，直接保留 LogRecord 结构化字段。"""

    def __init__(self) -> None:
        super().__init__()
        self.log_list: deque[LogEntry] = deque(maxlen=MAX_LINES)
        self.new_logs: list[LogEntry] = []
        self.update: bool = False

    def emit(self, record: logging.LogRecord) -> None:
        if not self.update:
            return
        try:
            text = record.getMessage()
        except Exception:
            text = self.format(record)
        level = _normalize_level(record.levelno)
        ts = datetime.fromtimestamp(record.created).strftime('%H:%M:%S')
        entry = LogEntry(
            time=ts,
            level=level,
            text=text,
            important=_is_important(level, text),
        )
        self.log_list.append(entry)
        self.new_logs.append(entry)

    def get_new_logs(self) -> list[LogEntry]:
        items = self.new_logs.copy()
        self.new_logs.clear()
        return items

    def clear_logs(self) -> None:
        self.log_list.clear()
        self.new_logs.clear()


class _LogFilterChip(QPushButton):
    """顶部日志筛选胶囊按钮。"""

    def __init__(self, key: str, label: str, parent=None) -> None:
        super().__init__(parent)
        self.key = key
        self._base_label = label
        self._count = 0
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(26)
        self.set_count(0)
        self.refresh_theme()

    def set_count(self, count: int) -> None:
        self._count = count
        if count > 0:
            self.setText(f'{gt(self._base_label)}  {count}')
        else:
            self.setText(gt(self._base_label))

    def refresh_theme(self) -> None:
        dark = isDarkTheme()
        palette = current_palette(dark)
        if self.isChecked():
            bg = 'rgba(96, 205, 255, 42)' if dark else 'rgba(0, 120, 212, 26)'
            fg = palette.accent_ink
            weight = '600'
        else:
            bg = 'rgba(255, 255, 255, 16)' if dark else 'rgba(0, 0, 0, 10)'
            fg = palette.text_secondary
            weight = '500'
        hover = 'rgba(255, 255, 255, 24)' if dark else 'rgba(0, 0, 0, 16)'
        self.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {bg};
                color: {fg};
                border: none;
                border-radius: 13px;
                padding: 0 12px;
                font-size: 12px;
                font-weight: {weight};
            }}
            QPushButton:hover {{
                background-color: {bg if self.isChecked() else hover};
            }}
            """
        )


class _LogTextView(QTextEdit):
    """三列对齐只读日志视图：时间 / 级别 / 消息（换行自动对齐消息列）。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)
        self.setAcceptRichText(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setMaximumBlockCount(MAX_LINES)
        self.document().setDocumentMargin(12)
        self._count = 0
        self.restyle()

    def restyle(self) -> None:
        dark = isDarkTheme()
        palette = current_palette(dark)
        self.setFont(_mono_font(12))
        sel_bg = 'rgba(96, 205, 255, 72)' if dark else 'rgba(0, 120, 212, 48)'
        self.setStyleSheet(
            f"""
            QTextEdit {{
                background: transparent;
                border: none;
                color: {palette.text_primary};
                selection-background-color: {sel_bg};
            }}
            """
        )

    def _columns(self) -> tuple[float, float]:
        metrics = QFontMetricsF(self.font())
        time_w = max(_TIME_WIDTH, metrics.horizontalAdvance('00:00:00') + 14)
        level_w = max(metrics.horizontalAdvance(gt(name)) for name in _LEVEL_LABELS.values())
        return time_w, time_w + level_w + _LEVEL_GAP

    @staticmethod
    def _char_format(color: str, *, bold: bool = False) -> QTextCharFormat:
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        if bold:
            fmt.setFontWeight(600)
        return fmt

    def _insert_entry(self, cursor: QTextCursor, entry: LogEntry, cols: tuple[float, float]) -> None:
        time_w, msg_x = cols
        block = QTextBlockFormat()
        block.setLineHeight(150, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        block.setLeftMargin(msg_x)
        block.setTextIndent(-msg_x)
        block.setTabPositions([
            QTextOption.Tab(time_w, QTextOption.TabType.LeftTab),
            QTextOption.Tab(msg_x, QTextOption.TabType.LeftTab),
        ])
        if self._count:
            cursor.insertBlock(block)
        else:
            cursor.setBlockFormat(block)
        self._count += 1

        dark = isDarkTheme()
        palette = current_palette(dark)
        time_color = '#8d96a0' if dark else '#8c959f'
        info_level_color = palette.text_secondary
        warn_color = '#e3b341' if dark else '#9a6700'
        err_color = '#ff7b72' if dark else '#cf222e'
        debug_color = '#8b949e' if dark else '#6e7781'

        level_color = {
            'debug': debug_color,
            'info': info_level_color,
            'warning': warn_color,
            'error': err_color,
        }.get(entry.level, info_level_color)

        msg_color = err_color if entry.level == 'error' else debug_color if entry.level == 'debug' else palette.text_primary
        msg_bold = entry.level == 'error'

        cursor.insertText(entry.time + '\t', self._char_format(time_color))
        cursor.insertText(gt(_LEVEL_LABELS.get(entry.level, '')) + '\t', self._char_format(level_color, bold=entry.level in ('warning', 'error')))
        cursor.insertText(entry.text, self._char_format(msg_color, bold=msg_bold))

    def at_bottom(self) -> bool:
        bar = self.verticalScrollBar()
        return bar.value() >= bar.maximum() - 8

    def to_bottom(self) -> None:
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())

    def set_entries(self, entries: list[LogEntry]) -> None:
        self.setUpdatesEnabled(False)
        try:
            self.clear()
            self._count = 0
            cols = self._columns()
            cursor = QTextCursor(self.document())
            cursor.beginEditBlock()
            for entry in entries[-MAX_LINES:]:
                self._insert_entry(cursor, entry, cols)
            cursor.endEditBlock()
        finally:
            self.setUpdatesEnabled(True)
        self.to_bottom()

    def append_entries(self, entries: list[LogEntry]) -> bool:
        follow = self.at_bottom()
        cols = self._columns()
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.beginEditBlock()
        for entry in entries[-MAX_LINES:]:
            self._insert_entry(cursor, entry, cols)
        cursor.endEditBlock()
        if follow:
            self.to_bottom()
        return follow


class LogDisplayCard(QFrame):
    """对齐小三月 LogPanel 的结构化实时日志卡片，兼容原有 start / pause / stop 接口。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName('LogDisplayCard')

        self._entries: list[LogEntry] = []
        self._dirty: bool = False
        self.is_running: bool = False
        self.is_pause: bool = False
        self.auto_scroll: bool = True

        self.receiver = LogReceiver()
        od_log.addHandler(self.receiver)
        yolo_log.addHandler(self.receiver)

        self.update_timer = QTimer(self)
        self.update_timer.setInterval(120)
        self.update_timer.timeout.connect(self.update_logs)

        self._build_ui()
        self._apply_theme()
        qconfig.themeChanged.connect(self._apply_theme)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 6)
        layout.setSpacing(0)

        # 顶部工具栏
        head = QHBoxLayout()
        head.setContentsMargins(14, 10, 10, 8)
        head.setSpacing(8)

        self._title_lbl = QLabel(gt('日志'), self)
        self._title_lbl.setObjectName('LogPanelTitle')
        head.addWidget(self._title_lbl)

        self._filter_group = QButtonGroup(self)
        self._chips: dict[str, _LogFilterChip] = {}
        for key, label in (('important', '重要信息'), ('all', '全部'), ('problems', '警告和错误')):
            chip = _LogFilterChip(key, label, self)
            chip.setChecked(key == 'all')
            chip.clicked.connect(self._rebuild_view)
            self._filter_group.addButton(chip)
            self._chips[key] = chip
            head.addWidget(chip)

        head.addStretch(1)

        self._folder_btn = TransparentPushButton(FluentIcon.FOLDER, gt('打开日志文件夹'), self)
        self._folder_btn.clicked.connect(self._open_log_folder)
        self._copy_btn = TransparentPushButton(FluentIcon.COPY, gt('复制'), self)
        self._copy_btn.clicked.connect(self._copy_all)
        head.addWidget(self._folder_btn)
        head.addWidget(self._copy_btn)
        layout.addLayout(head)

        self._divider = QFrame(self)
        self._divider.setFixedHeight(1)
        self._divider.setObjectName('LogPanelDivider')
        layout.addWidget(self._divider)

        self._view = _LogTextView(self)
        self._view.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        layout.addWidget(self._view, 1)

        self._latest_btn = PushButton(FluentIcon.DOWN, gt('回到最新'), self)
        self._latest_btn.clicked.connect(self._view.to_bottom)
        self._latest_btn.hide()

    def _apply_theme(self, *_args) -> None:
        dark = isDarkTheme()
        palette = current_palette(dark)
        card_bg = 'rgba(39, 39, 39, 153)' if dark else 'rgba(255, 255, 255, 153)'
        card_border = 'rgba(255, 255, 255, 13)' if dark else 'rgba(0, 0, 0, 13)'
        divider_color = 'rgba(255, 255, 255, 18)' if dark else 'rgba(0, 0, 0, 14)'

        self.setStyleSheet(
            f"""
            QFrame#LogDisplayCard {{
                background-color: {card_bg};
                border: 1px solid {card_border};
                border-radius: {CARD_RADIUS}px;
            }}
            QLabel#LogPanelTitle {{
                color: {palette.text_primary};
                font-size: 13px;
                font-weight: 600;
                background: transparent;
                border: none;
            }}
            QFrame#LogPanelDivider {{
                background-color: {divider_color};
                border: none;
            }}
            """
        )
        for chip in self._chips.values():
            chip.refresh_theme()
        self._view.restyle()
        self._rebuild_view()

    def _active_filter(self) -> str:
        return next((key for key, chip in self._chips.items() if chip.isChecked()), 'all')

    def _matches(self, entry: LogEntry) -> bool:
        key = self._active_filter()
        if key == 'all':
            return True
        if key == 'problems':
            return entry.level in ('warning', 'error')
        return entry.important

    def _update_chips(self) -> None:
        problems = sum(1 for entry in self._entries if entry.level in ('warning', 'error'))
        self._chips['problems'].set_count(problems)
        for chip in self._chips.values():
            chip.refresh_theme()

    def _rebuild_view(self, *_args) -> None:
        if not self.isVisible():
            self._dirty = True
            self._update_chips()
            return
        self._dirty = False
        self._update_chips()
        filtered = [entry for entry in self._entries if self._matches(entry)]
        self._view.set_entries(filtered)
        self._on_scrolled()

    def _on_scrolled(self, *_args) -> None:
        away = not self._view.at_bottom()
        self.auto_scroll = not away
        if self._latest_btn.isVisible() != away:
            self._latest_btn.setVisible(away)
            self._place_latest_btn()

    def _place_latest_btn(self) -> None:
        self._latest_btn.adjustSize()
        self._latest_btn.move(
            max(0, self.width() - self._latest_btn.width() - 18),
            max(0, self.height() - self._latest_btn.height() - 16),
        )
        self._latest_btn.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_latest_btn()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._dirty:
            self._rebuild_view()

    def _open_log_folder(self) -> None:
        log_dir = Path(os_utils.get_path_under_work_dir('.log'))
        log_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_dir)))

    def _copy_all(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._view.toPlainText())

    # ---------- 兼容旧接口 ----------

    def clear(self) -> None:
        self.receiver.clear_logs()
        self._entries.clear()
        self._dirty = False
        self._update_chips()
        self._view.set_entries([])

    def start(self, clear_log: bool = False) -> None:
        if clear_log or not self.is_pause:
            self.clear()
        self.receiver.update = True
        self.is_running = True
        self.is_pause = False
        self.auto_scroll = True
        self.update_timer.start()

    def pause(self) -> None:
        self.is_running = False
        self.is_pause = True
        self.auto_scroll = False
        self.update_timer.stop()
        self.receiver.update = False

    def stop(self) -> None:
        self.is_running = False
        self.is_pause = False
        self.auto_scroll = False
        self.update_timer.stop()
        self.update_logs()
        self.receiver.update = False

    def update_logs(self) -> None:
        new_entries = self.receiver.get_new_logs()
        if not new_entries:
            return
        self._entries.extend(new_entries)
        if len(self._entries) > MAX_LINES:
            del self._entries[:-MAX_LINES]
        if not self.isVisible():
            self._dirty = True
            self._update_chips()
            return
        batch = [entry for entry in new_entries if self._matches(entry)]
        self._update_chips()
        if batch:
            self._view.append_entries(batch)
