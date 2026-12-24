"""侧栏顶部的搜索入口。

参考 March7thAssistant 的 `app/pages/nav_search.py`：
- 侧栏展开时显示圆角搜索框与快捷键提示（macOS 显示 `⌘K`，其他平台显示 `Ctrl K`）。
- 侧栏收起时自动收缩为居中放大镜图标。
点击后由主窗口打开 `SearchPopup`。
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen
from qfluentwidgets import FluentIcon, getFont, isDarkTheme
from qfluentwidgets.components.navigation.navigation_widget import NavigationWidget

from one_dragon_qt.common.design_tokens import CONTROL_RADIUS, current_palette


class NavigationSearchBox(NavigationWidget):
    """可自适应展开/收起状态的侧栏搜索入口。"""

    def __init__(self, parent=None) -> None:
        super().__init__(isSelectable=False, parent=parent)
        self._text = '搜索功能、设置'
        self._short = '搜索'
        self._shortcut = '⌘K' if sys.platform == 'darwin' else 'Ctrl K'
        shortcut_tip = '⌘K' if sys.platform == 'darwin' else 'Ctrl+K'
        self.setToolTip(f'搜索（{shortcut_tip}）')
        self.setFixedHeight(36)

    def setText(self, text: str) -> None:
        self._text = text
        self.update()

    def text(self) -> str:
        return self._text

    def _rects(self) -> tuple[QRectF, QRectF, QRectF]:
        """计算搜索框外框、快捷键键帽和文本区域矩形。"""
        box = QRectF(4, 2, self.width() - 8, self.height() - 4)
        key_width = QFontMetricsF(getFont(11)).horizontalAdvance(self._shortcut) + 12
        key = QRectF(box.right() - key_width - 6, box.center().y() - 9, key_width, 18)
        if key.left() - 38 < QFontMetricsF(getFont(12)).horizontalAdvance(self._short):
            key = QRectF()
        right = key.left() - 4 if not key.isEmpty() else box.right() - 8
        text_rect = QRectF(32, 0, max(0.0, right - 32), self.height())
        return box, key, text_rect

    def _shown_text(self, available: float) -> str:
        metrics = QFontMetricsF(getFont(12))
        if metrics.horizontalAdvance(self._text) <= available:
            return self._text
        if metrics.horizontalAdvance(self._short) <= available:
            return self._short
        return ''

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
        )
        dark = isDarkTheme()
        palette = current_palette(dark)
        text_color = QColor(palette.text_secondary)

        if self.isCompacted:
            if self.isEnter or self.isPressed:
                painter.setPen(Qt.PenStyle.NoPen)
                alpha = 26 if self.isPressed else 16
                c = 255 if dark else 0
                painter.setBrush(QColor(c, c, c, alpha))
                painter.drawRoundedRect(QRectF(self.rect()).adjusted(2, 2, -2, -2), CONTROL_RADIUS, CONTROL_RADIUS)
            icon_rect = QRectF((self.width() - 16) / 2, (self.height() - 16) / 2, 16, 16)
            FluentIcon.SEARCH.render(painter, icon_rect, fill=QColor(palette.text_primary).name())
            return

        box, key_rect, text_rect = self._rects()
        border_color = QColor(255, 255, 255, 28) if dark else QColor(0, 0, 0, 26)
        bg_color = (
            QColor(255, 255, 255, 20 if self.isEnter else 12)
            if dark
            else QColor(255, 255, 255, 235 if self.isEnter else 195)
        )
        painter.setPen(QPen(border_color, 1))
        painter.setBrush(bg_color)
        painter.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), CONTROL_RADIUS + 1, CONTROL_RADIUS + 1)

        icon_rect = QRectF(12, (self.height() - 14) / 2, 14, 14)
        FluentIcon.SEARCH.render(painter, icon_rect, fill=text_color.name())

        if not key_rect.isEmpty():
            painter.setFont(getFont(11))
            key_border = QColor(255, 255, 255, 40) if dark else QColor(0, 0, 0, 38)
            painter.setPen(QPen(key_border, 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(key_rect, 4, 4)
            painter.setPen(text_color)
            painter.drawText(key_rect, Qt.AlignmentFlag.AlignCenter, self._shortcut)

        shown = self._shown_text(text_rect.width())
        if shown:
            painter.setFont(getFont(12))
            painter.setPen(text_color)
            painter.drawText(
                text_rect,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                shown,
            )
