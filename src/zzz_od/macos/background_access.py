"""重连时只在同一游戏窗口内核对原生按钮和时长，不读取输入框或其他应用。"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import ApplicationServices as ax

from one_dragon.base.geometry.rectangle import Rect
from zzz_od.macos.background import Action, Blocked
from zzz_od.macos.window import _attr, _frame

if TYPE_CHECKING:
    from collections.abc import Callable

    from one_dragon.base.screen.screen_loader import ScreenContext
    from zzz_od.macos.window import Viewport

_MIN_MINUTES = 25
_BUTTONS = {
    Action.DISMISS_IDLE: ('云绝区零-闲置断开', '退出游戏'),
    Action.START: ('云绝区零-首页', '开始游戏'),
}


def _inside(rect: Rect, x: int, y: int) -> bool:
    return rect.x1 <= x < rect.x2 and rect.y1 <= y < rect.y2


def _covers_session(items: list[tuple[str, Rect]], free_area: Rect) -> bool:
    """只接受同一列内完整、无歧义的时长证据。付费时长与免费时长在不同的行。"""
    free = [(text, r) for text, r in items if _inside(free_area, r.center.x, r.center.y)]
    labels = [r for text, r in free if text == '免费时长']
    minutes = [(int(t[:-2]), r) for t, r in free if re.fullmatch(r'[0-9]{1,4}分钟', t)]
    if len(labels) == len(minutes) == 1:
        label, (value, r) = labels[0], minutes[0]
        if value >= _MIN_MINUTES and r.y1 >= label.y2 and label.x1 <= r.center.x < label.x2:
            return True

    # 客户端 3.4 的会员卡是开始按钮同组的静态文本。卡名、状态和有效期都在免费栏左边。
    column = [(t, r) for t, r in items if r.x2 <= free_area.x1]
    if any(word in t for t, _ in column for word in ('未开通', '已过期', '未生效', '已失效')):
        return False
    rows: list[Rect] = []
    for label in ('畅玩卡', '已开通', '剩余生效时间'):
        matches = [r for t, r in column if t == label]
        if len(matches) != 1:
            return False
        rows.append(matches[0])
    durations = [(t, r) for t, r in column if re.fullmatch(r'[0-9]{1,4}天[0-9]{1,2}小时', t)]
    if len(durations) != 1:
        return False
    text, rect = durations[0]
    rows.append(rect)
    if any(a.y2 > b.y1 for a, b in zip(rows[:-1], rows[1:], strict=True)):
        return False
    if max(r.x1 for r in rows) >= min(r.x2 for r in rows):
        return False
    days, hours = map(int, text[:-2].split('天'))
    return hours < 24 and (days * 24 + hours) * 60 >= _MIN_MINUTES


class CloudAccess:
    def __init__(
        self, root: Any, window: Any, loader: ScreenContext, perform: Callable[[Any, str], int],
    ) -> None:
        self.root = root
        self.window = window
        self.loader = loader
        self.perform = perform
        self.attempted: set[Action] = set()
        self.accepted: set[Action] = set()

    def _hit(self, x: int, y: int) -> Any:
        error, element = ax.AXUIElementCopyElementAtPosition(self.root, x, y, None)
        return element if not error else None

    def _visible(self, element: Any) -> bool:
        return (
            _attr(element, 'AXWindow') == self.window
            and _attr(element, 'AXVisible') is True
            and _attr(element, 'AXHidden') is False
        )

    def _button(self, view: Viewport, action: Action) -> Any:
        area = self.loader.get_area(*_BUTTONS[action])
        point = view.point(area.center)
        button = self._hit(*point) if point else None
        if (
            button is None or _attr(button, 'AXRole') != 'AXButton'
            or not self._visible(button) or _attr(button, 'AXEnabled') is not True
            or _attr(button, 'AXDescription') != _BUTTONS[action][1]
        ):
            raise Blocked('native_button_unconfirmed')
        bounds = _frame(button)
        if bounds is None or not view.contains(bounds.center.x, bounds.center.y):
            raise Blocked('native_button_unconfirmed')
        group = _attr(button, 'AXParent')
        siblings = _attr(group, 'AXChildren') if group is not None else None
        if not siblings or len(siblings) > 96:
            raise Blocked('native_button_ambiguous')
        candidates = [
            item for item in siblings
            if _attr(item, 'AXRole') == 'AXButton'
            and _attr(item, 'AXDescription') == _BUTTONS[action][1]
            and _attr(item, 'AXEnabled') is True and self._visible(item)
        ]
        if len(candidates) != 1 or candidates[0] != button:
            raise Blocked('native_button_ambiguous')
        error, actions = ax.AXUIElementCopyActionNames(button, None)
        if error or 'AXPress' not in (actions or ()):
            raise Blocked('native_action_unavailable')
        return button

    def _eligible(self, button: Any, view: Viewport) -> bool:
        group = _attr(button, 'AXParent')
        if group is None or _attr(group, 'AXRole') != 'AXGroup':
            return False
        region = view.visible_area(self.loader.get_area('云绝区零-首页', '免费时长').rect)
        if region is None:
            return False
        texts: list[tuple[str, Rect]] = []
        siblings = _attr(group, 'AXChildren') or ()
        if len(siblings) > 96:
            return False
        for item in siblings:
            if _attr(item, 'AXRole') != 'AXStaticText' or not self._visible(item):
                continue
            rect = _frame(item)
            if rect is None or not view.contains(rect.center.x, rect.center.y):
                continue
            if _attr(item, 'AXParent') != group or self._hit(rect.center.x, rect.center.y) != item:
                continue
            text = ''.join(str(_attr(item, 'AXDescription') or '').split())
            texts.append((text, rect))
        return _covers_session(texts, region)

    def press(self, view: Viewport, action: Action, verify: Callable[[], None]) -> None:
        if action not in _BUTTONS or action in self.attempted:
            raise Blocked('reconnect_not_repeatable')
        button = self._button(view, action)
        if action == Action.START and not self._eligible(button, view):
            raise Blocked('allowance_unconfirmed')
        if self._button(view, action) != button:
            raise Blocked('native_button_changed')
        verify()
        # AX 的消息超时无法排除客户端已开始计时，必须在跨进程调用前登记。
        self.attempted.add(action)
        if self.perform(button, 'AXPress') != 0:
            raise Blocked('native_press_unconfirmed')
        self.accepted.add(action)
