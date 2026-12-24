"""统一页面导航路由与卡片高亮。

参考 March7thAssistant 的 `app/navigation.py`，提供：
1. URI 风格的链接解析（`parse_link`），为全局搜索（Cmd/Ctrl+K）、
   设置卡「说明 ↗」跳内嵌帮助文档、总览卡内联跳转提供统一协议。
2. 安全的界面跳转分发（`navigate`），支持切换到一级页面、二级子页面并定位高亮控件。
3. 零侵入透明覆盖层高亮（`CardHighlight` / `highlight_widget`），不破坏 Fluent QSS 归属。
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QStackedWidget, QWidget
from qfluentwidgets import isDarkTheme

from one_dragon.utils.log_utils import log
from one_dragon_qt.common.design_tokens import CARD_RADIUS, current_palette

SUPPORTED_KINDS = frozenset({
    'page',
    'task',
    'special',
    'category',
    'setting',
    'doc',
    'run',
    'tool',
})


@dataclass(frozen=True)
class NavigationLink:
    """解析后的统一跳转目标。"""

    kind: str
    page: str
    item: str | None = None
    anchor: str = ''


def parse_link(raw: str | None) -> NavigationLink | None:
    """解析 URI 风格跳转链接。

    支持格式：
    - `page:<object_name>`
    - `task:<task_id>` / `task:<task_id>#<item_id>`
    - `special:<task_id>`
    - `category:<category_id>`
    - `setting:<page_or_section>` / `setting:<page_or_section>#<item_id>`
    - `doc:<doc_id>` / `doc:<doc_id>#<anchor>`
    - `run:<sub_page>`（如 `run:schedule`、`run:history`、`run:downloads`）
    - `tool:<tool_id>`

    非法格式或不支持的协议返回 None。
    """
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if ':' not in text:
        return None
    kind, rest = text.split(':', 1)
    kind = kind.strip().lower()
    if kind not in SUPPORTED_KINDS:
        return None

    target_part = rest.strip()
    fragment = ''
    if '#' in target_part:
        target_part, fragment = target_part.split('#', 1)
        target_part = target_part.strip()
        fragment = fragment.strip()

    if not target_part:
        return None

    if kind == 'doc':
        return NavigationLink(kind=kind, page=target_part, anchor=fragment)
    return NavigationLink(kind=kind, page=target_part, item=fragment or None)


class CardHighlight(QWidget):
    """在目标卡片上方叠加透明边框闪烁层，不修改目标控件自身的样式表。"""

    def __init__(self, target: QWidget, duration_ms: int = 1200) -> None:
        super().__init__(target)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setGeometry(target.rect())
        target.installEventFilter(self)
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(duration_ms)
        self.animation.setStartValue(1.0)
        self.animation.setKeyValueAt(0.35, 0.2)
        self.animation.setKeyValueAt(0.65, 1.0)
        self.animation.setEndValue(0.0)
        self.animation.valueChanged.connect(lambda _v: self.update())
        self.animation.finished.connect(self.deleteLater)
        self.show()
        self.raise_()
        self.animation.start()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
        return False

    def paintEvent(self, event) -> None:
        palette = current_palette(isDarkTheme())
        color = QColor(palette.brand)
        color.setAlphaF(float(self.animation.currentValue()))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(color, 3))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(
            QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5),
            CARD_RADIUS,
            CARD_RADIUS,
        )


def highlight_widget(widget: QWidget) -> CardHighlight:
    """触发一次卡片描边闪烁高亮，并清理同窗口内未结束的旧高亮层。"""
    target = getattr(widget, 'card', widget)
    host_window = widget.window()
    if host_window is not None:
        for previous in host_window.findChildren(CardHighlight):
            previous.hide()
            previous.deleteLater()
    return CardHighlight(target)


def _find_in_stacked(stacked: QStackedWidget | None, object_name: str) -> QWidget | None:
    if stacked is None:
        return None
    for idx in range(stacked.count()):
        widget = stacked.widget(idx)
        if widget is not None and widget.objectName() == object_name:
            return widget
    return None


def navigate(window, link: str) -> bool:
    """在 UI 线程安全地分发跳转链接，失败只记日志不中断主流程。"""
    try:
        target = parse_link(link)
        if target is None:
            log.warning(f'无法识别的界面链接：{link}')
            return False

        stacked = getattr(window, 'stackedWidget', None)
        if target.kind == 'doc':
            page = _find_in_stacked(stacked, 'help_interface') or getattr(window, 'help_interface', None)
        else:
            page = _find_in_stacked(stacked, target.page)
            if page is None:
                attr_page = getattr(window, target.page, None)
                if isinstance(attr_page, QWidget):
                    page = attr_page
        if page is None:
            log.debug(f'界面链接目标不存在：{link}')
            return False

        switch_to = getattr(window, 'switchTo', None)
        if callable(switch_to):
            switch_to(page)
        elif stacked is not None:
            stacked.setCurrentWidget(page)

        if target.kind == 'doc' and hasattr(page, 'show_document'):
            return bool(page.show_document(target.page, target.anchor))

        if target.item:
            # 自带定位能力的页面优先：它的子页可能尚未创建，直接切页面栈也会漏掉左侧选中状态
            locate = getattr(page, 'locate', None)
            if callable(locate) and locate(target.item):
                return True
            sub_stacked = getattr(page, 'stacked_widget', None)
            sub_page = _find_in_stacked(sub_stacked, target.item)
            if sub_page is not None and sub_stacked is not None:
                sub_stacked.setCurrentWidget(sub_page)
                return True
            child = page.findChild(QWidget, target.item)
            if child is not None:
                highlight_widget(child)
                return True
            return False

        return True
    except Exception as exc:
        log.warning(f'界面链接跳转失败：{link}，{exc}')
        return False
