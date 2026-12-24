"""设置卡状态装饰器：• 已修改 / 本账号独有 / 悬停恢复默认 / 说明 ↗。

对齐 March7thAssistant 的 `app/pages/decorations.py` 交互体验，
以零侵入方式增强任意含 `titleLabel` 的 SettingCard / BaseSettingCard。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QBoxLayout, QHBoxLayout, QLabel, QPushButton, QWidget
from qfluentwidgets import isDarkTheme, qconfig

from one_dragon_qt.common.card_state import BadgeState, CardMeta, compute_badge_state
from one_dragon_qt.common.design_tokens import current_palette


def _find_layout_containing(layout, widget: QWidget):
    if layout is None:
        return None
    if layout.indexOf(widget) >= 0:
        return layout
    for index in range(layout.count()):
        item = layout.itemAt(index)
        child_layout = item.layout() if item is not None else None
        found = _find_layout_containing(child_layout, widget)
        if found is not None:
            return found
    return None


def _header_of(card: QWidget) -> QWidget:
    return getattr(card, 'card', card)


class CardBadge(QObject):
    """在单张设置卡标题旁挂载徽章、悬停恢复按钮与说明链接按钮。"""

    def __init__(
        self,
        card: QWidget,
        meta: CardMeta,
        *,
        get_value: Callable[[], Any],
        on_reset: Callable[[], Any] | None = None,
        on_open_doc: Callable[[str], Any] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent or card)
        self.meta = meta
        self._get_value = get_value
        self._on_reset = on_reset
        self._on_open_doc = on_open_doc
        self._hover = False
        self._state: BadgeState = compute_badge_state(None, meta)

        self.target = _header_of(card)
        title_label = getattr(self.target, 'titleLabel', None)
        if title_label is None:
            raise LookupError(f'Card has no titleLabel: {meta.key}')
        layout = _find_layout_containing(self.target.layout(), title_label)
        if not isinstance(layout, QBoxLayout):
            raise LookupError(f'Card titleLabel not in QBoxLayout: {meta.key}')

        idx = layout.indexOf(title_label)
        alignment = layout.itemAt(idx).alignment()
        layout.removeWidget(title_label)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(title_label)

        self.pill = QLabel(self.target)
        self.pill.setFixedHeight(18)

        self.reset_button = QPushButton(self.target)
        self.reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_button.setFlat(True)
        self.reset_button.clicked.connect(self._handle_reset)
        self.reset_button.hide()

        self.doc_button = QPushButton('说明 ↗', self.target)
        self.doc_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.doc_button.setFlat(True)
        self.doc_button.setToolTip('在帮助中心查看该项说明')
        self.doc_button.setVisible(bool(meta.doc_link))
        self.doc_button.clicked.connect(self._handle_open_doc)

        for widget in (self.pill, self.reset_button, self.doc_button):
            row.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addStretch(1)

        layout.insertLayout(idx, row)
        if alignment:
            layout.setAlignment(row, alignment)

        self.target.installEventFilter(self)
        self.refresh()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Enter:
            self._hover = True
            self._update_reset_visibility()
        elif event.type() == QEvent.Type.Leave:
            self._hover = False
            self._update_reset_visibility()
        return False

    def _update_reset_visibility(self) -> None:
        self.reset_button.setVisible(
            self._hover and self._state.can_reset and self._on_reset is not None
        )

    def _handle_reset(self) -> None:
        if self._on_reset is not None:
            self._on_reset()
        self.refresh()

    def _handle_open_doc(self) -> None:
        if not self._state.doc_link:
            return
        if self._on_open_doc is not None:
            self._on_open_doc(self._state.doc_link)
            return
        window = self.target.window()
        nav = getattr(window, 'navigate', None)
        if callable(nav):
            nav(self._state.doc_link)

    def refresh(self) -> None:
        try:
            current = self._get_value()
        except Exception:
            current = self.meta.default_value
        self._state = compute_badge_state(current, self.meta)
        self.pill.setVisible(self._state.show_pill)
        self.pill.setText(f'• {self._state.pill_text}' if self._state.show_pill else '')
        self.pill.setToolTip(self._state.tooltip)
        self.reset_button.setText(self._state.reset_label)
        self.doc_button.setVisible(bool(self._state.doc_link))
        self.restyle()
        self._update_reset_visibility()

    def restyle(self) -> None:
        palette = current_palette(isDarkTheme())
        pill_color = palette.info if self._state.pill_tone == 'info' else palette.accent_ink
        self.pill.setStyleSheet(
            f"""
            QLabel {{
                color: {pill_color};
                background-color: {palette.surface_subtle};
                border: 1px solid {palette.border};
                border-radius: 9px;
                padding: 0 7px;
                font-size: 11px;
            }}
            """
        )
        link_style = (
            f'QPushButton {{ color: {palette.accent_ink}; font-size: 12px; '
            'border: none; background: transparent; padding: 0 2px; }'
            f'QPushButton:hover {{ color: {palette.brand}; text-decoration: underline; }}'
        )
        self.reset_button.setStyleSheet(link_style)
        self.doc_button.setStyleSheet(link_style)


def attach_card_decoration(
    card: QWidget,
    meta: CardMeta,
    *,
    get_value: Callable[[], Any],
    on_reset: Callable[[], Any] | None = None,
    on_open_doc: Callable[[str], Any] | None = None,
    parent: QObject | None = None,
) -> CardBadge | None:
    """安全挂载设置卡徽章；控件结构不兼容时静默跳过并返回 None。"""
    try:
        return CardBadge(
            card,
            meta,
            get_value=get_value,
            on_reset=on_reset,
            on_open_doc=on_open_doc,
            parent=parent,
        )
    except LookupError:
        return None


class CardDecorations(QObject):
    """页面级设置卡装饰管理器，统一响应主题切换与批量刷新。"""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.badges: dict[str, CardBadge] = {}
        qconfig.themeChanged.connect(self.restyle)

    def register(
        self,
        card: QWidget,
        meta: CardMeta,
        *,
        get_value: Callable[[], Any],
        on_reset: Callable[[], Any] | None = None,
        on_open_doc: Callable[[str], Any] | None = None,
    ) -> CardBadge | None:
        badge = attach_card_decoration(
            card,
            meta,
            get_value=get_value,
            on_reset=on_reset,
            on_open_doc=on_open_doc,
            parent=self,
        )
        if badge is not None:
            self.badges[meta.key] = badge
        return badge

    def refresh_key(self, key: str) -> None:
        badge = self.badges.get(key)
        if badge is not None:
            badge.refresh()

    def refresh_all(self) -> None:
        for badge in self.badges.values():
            badge.refresh()

    def restyle(self, *_args) -> None:
        for badge in self.badges.values():
            badge.restyle()
