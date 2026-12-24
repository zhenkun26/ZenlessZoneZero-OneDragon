"""全局命令搜索弹窗（Cmd+K / Ctrl+K）。

提供纯 Python 可测的 `SearchEntry` / `filter_entries` 以及轻量化弹窗 `SearchPopup`，
选中条目后调用主窗口的 `navigate(entry.link)` 完成跳转。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QKeyEvent
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)
from qfluentwidgets import SearchLineEdit, isDarkTheme

from one_dragon_qt.common.design_tokens import (
    CARD_RADIUS,
    DIALOG_RADIUS,
    current_palette,
)


@dataclass(frozen=True)
class SearchEntry:
    """一条可搜索的导航/功能条目。"""

    title: str
    link: str
    subtitle: str = ''
    keywords: tuple[str, ...] = ()


def filter_entries(
    entries: Iterable[SearchEntry],
    query: str,
    limit: int = 20,
) -> list[SearchEntry]:
    """按标题前缀 > 标题包含 > 副标题/关键词包含排序过滤搜索条目。"""
    text = (query or '').strip().casefold()
    items = list(entries)
    if not text:
        return items[:limit]

    ranked: list[tuple[int, int, SearchEntry]] = []
    for index, entry in enumerate(items):
        title_cf = entry.title.casefold()
        subtitle_cf = entry.subtitle.casefold()
        keywords_cf = ' '.join(k.casefold() for k in entry.keywords)

        if title_cf.startswith(text):
            score = 0
        elif text in title_cf:
            score = 1
        elif text in subtitle_cf:
            score = 2
        elif text in keywords_cf:
            score = 3
        else:
            continue
        ranked.append((score, index, entry))

    ranked.sort(key=lambda item: (item[0], item[1]))
    return [entry for _score, _idx, entry in ranked[:limit]]


class SearchPopup(QDialog):
    """无边框圆角全局搜索弹窗。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedWidth(520)

        self._entries: list[SearchEntry] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)

        self._panel = QFrame(self)
        self._panel.setObjectName('searchPopupPanel')
        shadow = QGraphicsDropShadowEffect(self._panel)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 64))
        self._panel.setGraphicsEffect(shadow)

        panel_layout = QVBoxLayout(self._panel)
        panel_layout.setContentsMargins(12, 12, 12, 12)
        panel_layout.setSpacing(8)

        self.input = SearchLineEdit(self._panel)
        self.input.setPlaceholderText('搜索页面、任务、设置…')
        self.input.textChanged.connect(self._refresh)
        self.input.installEventFilter(self)

        self.list_widget = QListWidget(self._panel)
        self.list_widget.setMaximumHeight(320)
        self.list_widget.setUniformItemSizes(False)
        self.list_widget.itemActivated.connect(self._activate_item)
        self.list_widget.itemClicked.connect(self._activate_item)

        panel_layout.addWidget(self.input)
        panel_layout.addWidget(self.list_widget)
        outer.addWidget(self._panel)

        self._apply_style()

    def _apply_style(self) -> None:
        dark = isDarkTheme()
        palette = current_palette(dark)
        hover_bg = 'rgba(255, 255, 255, 18)' if dark else 'rgba(0, 0, 0, 12)'
        selected_bg = 'rgba(96, 205, 255, 42)' if dark else 'rgba(0, 120, 212, 26)'
        self._panel.setStyleSheet(
            f"""
            QFrame#searchPopupPanel {{
                background-color: {palette.surface};
                border: 1px solid {palette.border};
                border-radius: {DIALOG_RADIUS}px;
            }}
            QListWidget {{
                background: transparent;
                border: none;
                outline: none;
                color: {palette.text_primary};
                font-size: 13px;
            }}
            QListWidget::item {{
                padding: 8px 10px;
                border-radius: {CARD_RADIUS - 2}px;
            }}
            QListWidget::item:hover {{
                background: {hover_bg};
            }}
            QListWidget::item:selected {{
                background: {selected_bg};
                color: {palette.text_primary};
            }}
            """
        )

    def set_entries(self, entries: Sequence[SearchEntry]) -> None:
        """设置候选搜索条目。"""
        self._entries = list(entries)

    def open_popup(self, initial_text: str = '') -> None:
        """定位到父窗口中上部并打开搜索弹窗。"""
        self._apply_style()
        self.input.blockSignals(True)
        self.input.setText(initial_text)
        self.input.blockSignals(False)
        self._refresh(initial_text)

        parent = self.parentWidget()
        if parent is not None:
            center = parent.mapToGlobal(parent.rect().center())
            top_y = parent.mapToGlobal(parent.rect().topLeft()).y() + 84
            self.move(center.x() - self.width() // 2, top_y)

        self.show()
        self.input.setFocus()
        self.input.selectAll()

    def _refresh(self, query: str) -> None:
        self.list_widget.clear()
        matches = filter_entries(self._entries, query)
        for entry in matches:
            label = f'{entry.title}  —  {entry.subtitle}' if entry.subtitle else entry.title
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, entry)
            self.list_widget.addItem(item)
        if matches:
            self.list_widget.setCurrentRow(0)

    def _activate_item(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        entry = item.data(Qt.ItemDataRole.UserRole)
        self.close()
        parent = self.parentWidget()
        if entry is not None and parent is not None and hasattr(parent, 'navigate'):
            parent.navigate(entry.link)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.input and isinstance(event, QKeyEvent) and event.type() == event.Type.KeyPress:
            key = event.key()
            if key == Qt.Key.Key_Down:
                row = self.list_widget.currentRow()
                if row < self.list_widget.count() - 1:
                    self.list_widget.setCurrentRow(row + 1)
                return True
            if key == Qt.Key.Key_Up:
                row = self.list_widget.currentRow()
                if row > 0:
                    self.list_widget.setCurrentRow(row - 1)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._activate_item(self.list_widget.currentItem())
                return True
            if key == Qt.Key.Key_Escape:
                self.close()
                return True
        return super().eventFilter(watched, event)
