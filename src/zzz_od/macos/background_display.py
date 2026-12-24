"""后台任务的扩展显示器选择。仅读取 Quartz 全局坐标，绝不更改显示设置。"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from one_dragon.base.geometry.rectangle import Rect
from zzz_od.macos.background import Blocked

if TYPE_CHECKING:
    from collections.abc import Callable

    from zzz_od.macos.window import Viewport


def valid_selector(value: str) -> bool:
    """编号为当前系统提供的 CGDirectDisplayID，不是枚举顺序或硬件序列号。"""
    return value == 'secondary' or (
        1 <= len(value) <= 10 and value.isascii() and value.isdecimal()
        and value[0] != '0' and int(value) <= 0xFFFFFFFF
    )


@dataclass(frozen=True)
class Edges:
    """全局逻辑点，右下为开区间。原生窗口可能含有半点，归属判断前禁止舍入。"""

    left: float
    top: float
    right: float
    bottom: float

    @classmethod
    def xywh(cls, x: float, y: float, width: float, height: float) -> Edges:
        if not all(math.isfinite(n) for n in (x, y, width, height, x + width, y + height)):
            raise ValueError('invalid_geometry')
        if width <= 0 or height <= 0:
            raise ValueError('invalid_geometry')
        return cls(x, y, x + width, y + height)

    def encloses(self, other: Edges) -> bool:
        return (
            self.left <= other.left < other.right <= self.right
            and self.top <= other.top < other.bottom <= self.bottom
        )

    def overlaps(self, other: Edges) -> bool:
        return (
            max(self.left, other.left) < min(self.right, other.right)
            and max(self.top, other.top) < min(self.bottom, other.bottom)
        )

    def values(self) -> tuple[float, float, float, float]:
        return self.left, self.top, self.right, self.bottom


@dataclass(frozen=True)
class Display:
    display_id: int
    bounds: Edges
    primary: bool
    mirrored: bool
    active: bool
    asleep: bool
    # 缩放、旋转和模式参与变更检测。像素尺寸不能代替 AX 和 Quartz 的全局逻辑坐标。
    pixels: tuple[int, int]
    rotation: float
    mode_id: int

    def exclusion(self, displays: tuple[Display, ...]) -> str | None:
        if self.primary:
            return 'display_is_primary'
        if self.mirrored:
            return 'display_mirrored'
        if self.asleep or not self.active:
            return 'display_inactive'
        if any(d.display_id != self.display_id and d.bounds.overlaps(self.bounds) for d in displays):
            return 'display_overlap'
        return None

    def describe(self, displays: tuple[Display, ...]) -> dict[str, object]:
        reason = self.exclusion(displays)
        b = self.bounds
        return {
            'id': self.display_id, 'primary': self.primary, 'mirrored': self.mirrored,
            'active': self.active, 'asleep': self.asleep, 'eligible': reason is None, 'reason': reason,
            'bounds': {'x': b.left, 'y': b.top, 'width': b.right - b.left, 'height': b.bottom - b.top},
        }


def _flag(value: int) -> bool:
    if value not in (0, 1):
        raise ValueError('invalid_flag')
    return bool(value)


def _display(cg: Any, number: int, main: int) -> Display:
    rect = cg.CGDisplayBounds(number)
    bounds = Edges.xywh(rect.origin.x, rect.origin.y, rect.size.width, rect.size.height)
    if not all(edge == int(edge) for edge in bounds.values()) or not _flag(cg.CGDisplayIsOnline(number)):
        raise ValueError('invalid_display')
    active = _flag(cg.CGDisplayIsActive(number))
    asleep = _flag(cg.CGDisplayIsAsleep(number))
    mirrored = (
        _flag(cg.CGDisplayIsInMirrorSet(number)) or _flag(cg.CGDisplayIsInHWMirrorSet(number))
        or cg.CGDisplayMirrorsDisplay(number) != 0
    )
    rotation = float(cg.CGDisplayRotation(number))
    if not math.isfinite(rotation) or _flag(cg.CGDisplayIsMain(number)) != (number == main):
        raise ValueError('invalid_display')
    pixels, mode_id = (0, 0), 0
    if active and not asleep:
        mode = cg.CGDisplayCopyDisplayMode(number)
        if mode is None:
            raise ValueError('missing_mode')
        pixels = (int(cg.CGDisplayModeGetPixelWidth(mode)), int(cg.CGDisplayModeGetPixelHeight(mode)))
        mode_id = int(cg.CGDisplayModeGetIODisplayModeID(mode))
        if min(pixels) <= 0:
            raise ValueError('invalid_mode')
    return Display(number, bounds, number == main, mirrored, active, asleep, pixels, rotation, mode_id)


def read_displays(cg: Any) -> tuple[Display, ...]:
    """在线列表包含镜像从屏。多取一项用于识别截断，不得用不完整列表选唯一副屏。"""
    try:
        limit = 65
        err, numbers, count = cg.CGGetOnlineDisplayList(limit, None, None)
        if err != 0 or not 0 < count < limit or len(numbers) != count:
            raise ValueError('invalid_count')
        main = cg.CGMainDisplayID()
        if main not in numbers or len(set(numbers)) != count:
            raise ValueError('invalid_topology')
        if any(type(n) is not int or not 0 < n <= 0xFFFFFFFF for n in numbers):
            raise ValueError('invalid_number')
        return tuple(_display(cg, number, main) for number in sorted(numbers))
    except Exception as exc:
        raise Blocked('display_query_failed') from exc


def select_display(displays: tuple[Display, ...], selector: str) -> Display:
    if not valid_selector(selector):
        raise Blocked('invalid_display')
    if selector == 'secondary':
        options = [d for d in displays if d.exclusion(displays) is None]
        if not options:
            raise Blocked('no_secondary_display')
        if len(options) > 1:
            raise Blocked('ambiguous_display')
        return options[0]
    for display in displays:
        if display.display_id == int(selector):
            if reason := display.exclusion(displays):
                raise Blocked(reason)
            return display
    raise Blocked('display_not_found')


def read_window_edges(cg: Any, ax: Any, view: Viewport, window: Any) -> tuple[Edges, Edges]:
    """独立复核已锁定的 AX 主窗与指定的在屏窗口号。不能依赖整数外框发现半点越界。"""
    try:
        error, owner = ax.AXUIElementGetPid(window, None)
        if error or owner != view.pid or not view.window_id:
            raise ValueError('invalid_owner')
        error, value = ax.AXUIElementCopyAttributeValue(window, 'AXFrame', None)
        if error or value is None:
            raise ValueError('missing_frame')
        ok, rect = ax.AXValueGetValue(value, ax.kAXValueCGRectType, None)
        if not ok:
            raise ValueError('invalid_frame')
        actual = Edges.xywh(rect.origin.x, rect.origin.y, rect.size.width, rect.size.height)
        rows = cg.CGWindowListCopyWindowInfo(cg.kCGWindowListOptionIncludingWindow, view.window_id)
        if len(rows) != 1:
            raise ValueError('ambiguous_window')
        row = rows[0]
        if (
            row['kCGWindowOwnerPID'] != view.pid or row['kCGWindowNumber'] != view.window_id
            or row['kCGWindowLayer'] != 0 or not _flag(row['kCGWindowIsOnscreen'])
        ):
            raise ValueError('wrong_window')
        b = row['kCGWindowBounds']
        visible = Edges.xywh(b['X'], b['Y'], b['Width'], b['Height'])
        return actual, visible
    except Exception as exc:
        raise Blocked('display_window_unconfirmed') from exc


class DisplayBinding:
    """显式选屏的一次性约束。只比较初始快照，不在原屏消失时改绑剩下的屏幕。"""

    def __init__(
        self, selector: str, read: Callable[[], tuple[Display, ...]],
        edges: Callable[[Viewport, Any], tuple[Edges, Edges]],
    ) -> None:
        self._read = read
        self._edges = edges
        self._initial = read()
        self.display = select_display(self._initial, selector)
        self._raw: tuple[Edges, Edges] | None = None

    def check(self, view: Viewport, window: Any) -> None:
        if self._read() != self._initial:
            raise Blocked('display_changed')
        raw = self._edges(view, window)
        frame = view.frame
        bounds = Edges(frame.x1, frame.y1, frame.x2, frame.y2)
        if not all(self.display.bounds.encloses(box) for box in (bounds, *raw)):
            raise Blocked('window_outside_display')
        # 对照 window._frame 的四舍五入与 _window_id 的整数转换，再冻结两套原始边界。
        if (
            tuple(map(round, raw[0].values())) != bounds.values()
            or tuple(map(int, raw[1].values())) != bounds.values()
            or (self._raw is not None and self._raw != raw)
        ):
            raise Blocked('display_window_changed')
        self._raw = raw

    def input_view(self, view: Viewport) -> Viewport:
        if self._raw is None:
            raise Blocked('display_window_unconfirmed')
        # 整数点 x 满足 left <= x < right 时，上下界都取 ceil。只缩小可用范围，不平移内容。
        a, b = self._raw
        frame = view.frame
        safe = Rect(
            max(frame.x1, math.ceil(a.left), math.ceil(b.left)),
            max(frame.y1, math.ceil(a.top), math.ceil(b.top)),
            min(frame.x2, math.ceil(a.right), math.ceil(b.right)),
            min(frame.y2, math.ceil(a.bottom), math.ceil(b.bottom)),
        )
        return replace(view, frame=safe)
