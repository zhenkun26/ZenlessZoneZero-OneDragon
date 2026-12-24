"""按应用身份和辅助功能内容区匹配 Quartz 窗口。所有桌面坐标均为逻辑点。"""

from __future__ import annotations

import io
import os
import subprocess
import tempfile
import threading
import time
from contextlib import nullcontext
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Any

import AppKit
import ApplicationServices as ax
import cv2
import numpy as np
import objc
import Quartz as cg
from PIL import Image, ImageCms

from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect

if TYPE_CHECKING:
    from collections.abc import Callable

    from zzz_od.macos.native_capture import NativeCapture

BUNDLE_ID = 'com.miHoYo.cloudgames.Nap'
FRAME_LIFETIME = 0.6


def cloud_client_url():
    return AppKit.NSWorkspace.sharedWorkspace().URLForApplicationWithBundleIdentifier_(BUNDLE_ID)


@lru_cache(maxsize=4)
def _display_to_srgb(profile: bytes):
    """系统截屏的像素采用当前显示器的 ICC，游戏模板采用 sRGB。"""
    return ImageCms.buildTransformFromOpenProfiles(
        ImageCms.ImageCmsProfile(io.BytesIO(profile)),
        ImageCms.createProfile('sRGB'),
        'RGB',
        'RGB',
    )


def _attr(element, name):
    err, value = ax.AXUIElementCopyAttributeValue(element, name, None)
    return value if err == 0 else None


def _frame(element) -> Rect | None:
    value = _attr(element, 'AXFrame')
    if value is None:
        return None
    ok, frame = ax.AXValueGetValue(value, ax.kAXValueCGRectType, None)
    if not ok:
        return None
    x, y = frame.origin
    w, h = frame.size
    return Rect(round(x), round(y), round(x + w), round(y + h))


@dataclass(frozen=True)
class Viewport:
    """窗口外框和可见内容区使用桌面逻辑点，截图和输入共用同一映射。"""

    pid: int
    frame: Rect
    content: Rect
    width: int
    height: int
    # AX 只提供布局。采集和输入另绑定 Quartz 窗口号，使同位置换窗也能使旧动作失效。
    window_id: int | None = None
    # 切换全屏后，即使系统暂时仍报告原外框，也需重新采集。
    fullscreen: bool | None = None
    # 退出全屏后原生内容组可能比可见部分更高。缺失的逻辑点只影响画面比例，不可点击。
    clipped_bottom: int = 0
    # 仅分区取景使用。每个分界点给出标准图的行边界及等比长图中的对应行边界。
    row_map: tuple[tuple[int, int], ...] = ()

    @property
    def full_content(self) -> Rect:
        r = self.content
        return Rect(r.x1, r.y1, r.x2, r.y2 + self.clipped_bottom)

    def contains(self, x: int, y: int) -> bool:
        """设备与坐标映射各自检查真实窗口和可见内容区，禁止把越界目标平移到边沿。"""
        return all(r.x1 <= x < r.x2 and r.y1 <= y < r.y2 for r in (self.frame, self.content))

    def visible_area(self, area: Rect) -> Rect | None:
        """识别框可取交集。框的右下界是开区间端点，不能用点击点代替。"""
        start = self.point(area.left_top)
        if start is None or not (area.x1 < area.x2 <= self.width and area.y1 < area.y2 <= self.height):
            return None
        r = self.full_content
        x2 = min(r.x1 + area.x2 * r.width // self.width, self.content.x2, self.frame.x2)
        y2 = min(self._desktop_y(area.y2), self.content.y2, self.frame.y2)
        return Rect(*start, x2, y2) if x2 > start[0] and y2 > start[1] else None

    def _desktop_y(self, row: int) -> int:
        """映射标准图的行边界。与分区缩放共用端点，最后一步才向下取整为逻辑点。"""
        r = self.full_content
        if self.row_map:
            for (lo, a), (hi, b) in pairwise(self.row_map):
                if row <= hi:
                    src = a * (hi - lo) + (row - lo) * (b - a)
                    return r.y1 + src * r.height // ((hi - lo) * self.row_map[-1][1])
            raise ValueError('分区取景缺失下边界')
        return r.y1 + row * r.height // self.height

    def point(self, pos: Point) -> tuple[int, int] | None:
        if not (0 <= pos.x < self.width and 0 <= pos.y < self.height):
            return None
        r = self.full_content
        x = r.x1 + pos.x * r.width // self.width
        y = self._desktop_y(pos.y)
        return (x, y) if self.contains(x, y) else None

    def centered_panel(self) -> Viewport | None:
        """按完整内容组推导居中面板。下方至少保留三分之一真实留边，以便在补黑前核验取景。"""
        r = self.full_content
        height = round(r.width * self.height / self.width)
        gap = (r.height - height) // 2
        if gap < 2 or gap - self.clipped_bottom < gap / 3:
            return None
        top = r.y1 + gap
        if not self.contains(r.x1, top) or not self.contains(r.x2 - 1, top + height - 1):
            return None
        return replace(self, content=Rect(r.x1, top, r.x2, top + height), clipped_bottom=0)

    def frame_view(self, image: np.ndarray) -> Viewport:
        """从原始 RGB 窗口截图选择本帧内容区，返回与输入共用的逻辑点映射。"""
        panel = self.centered_panel()
        if panel is None:
            return self

        # 同一窗口内大世界铺满内容区，地图按 16:9 居中。仅检查两条候选留边，
        # 跳过边界混色。两侧都近黑才收窄，允许云浮标覆盖少量像素。
        r = self.full_content
        gap = panel.content.y1 - r.y1
        sx = image.shape[1] / self.frame.width
        sy = image.shape[0] / self.frame.height
        x1, x2 = round((r.x1 - self.frame.x1) * sx), round((r.x2 - self.frame.x1) * sx)
        y1, y2 = round((r.y1 - self.frame.y1) * sy), round((r.y2 - self.frame.y1) * sy)
        band = round((gap - 1) * sy)
        if band <= 0:
            return self
        for start in (y1, y2 - band):
            strip = image[start:start + band:4, x1:x2:4, :3]
            if not strip.size or np.mean(strip.max(axis=2) <= 16) < 0.95:
                return self
        return panel

    def crop(
        self, image: np.ndarray, profile: bytes | None = None
    ) -> np.ndarray | None:
        """将 RGB 截图裁成与动作坐标对齐的标准 sRGB 图。"""
        h, w = image.shape[:2]
        sx, sy = w / self.frame.width, h / self.frame.height
        if abs(sx - sy) > 0.02:
            return None
        f, r = self.frame, self.content
        x1, x2 = round((r.x1 - f.x1) * sx), round((r.x2 - f.x1) * sx)
        y1, y2 = round((r.y1 - f.y1) * sy), round((r.y2 - f.y1) * sy)
        roi = image[y1:y2, x1:x2]
        if not roi.size or roi[::12, ::12, :3].max() < 9:
            return None
        if self.clipped_bottom:
            # 留边判定时只看真实像素。直接拉伸可见部分会让所有下方控件的识别位置偏移。
            missing = round((r.y2 + self.clipped_bottom - f.y1) * sy) - y2
            if missing <= 0 or y2 != h:
                return None
            roi = cv2.copyMakeBorder(roi, 0, missing, 0, 0, cv2.BORDER_CONSTANT, value=0)
        frame = cv2.resize(roi, (self.width, self.height))
        if profile:
            frame = np.array(
                ImageCms.applyTransform(
                    Image.fromarray(frame), _display_to_srgb(profile)
                )
            )
        return frame


def cloud_text_editor(view: Viewport):
    """iOS 云客户端在游戏文本框上打开覆盖内容区的原生编辑器。"""
    app = ax.AXUIElementCreateApplication(view.pid)
    focused = _attr(app, 'AXFocusedUIElement')
    if focused is None or _attr(focused, 'AXRole') != 'AXTextArea':
        return None
    rect = _frame(focused)
    if (
        rect
        and rect.width >= view.content.width * 0.8
        and rect.height >= view.content.height * 0.8
    ):
        return focused
    return None


def _applications() -> tuple[AppKit.NSRunningApplication, ...]:
    return tuple(AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(BUNDLE_ID))


def _application() -> AppKit.NSRunningApplication | None:
    apps = _applications()
    return apps[0] if len(apps) == 1 else None


def _window_id(view: Viewport) -> int | None:
    # 台前调度会给同一个窗口号返回变形缩略图。外框也必须和 AX 匹配。
    flags = cg.kCGWindowListOptionOnScreenOnly | cg.kCGWindowListExcludeDesktopElements
    match: int | None = None
    for item in cg.CGWindowListCopyWindowInfo(flags, 0) or ():
        if item['kCGWindowOwnerPID'] != view.pid or item['kCGWindowLayer'] != 0:
            continue
        b = item['kCGWindowBounds']
        if (
            Rect(b['X'], b['Y'], b['X'] + b['Width'], b['Y'] + b['Height'])
            == view.frame
        ):
            # 同位置存在多个候选时，列表顺序无法证明哪个窗口对应 AX 的内容区。
            if match is not None:
                return None
            match = int(item.get('kCGWindowNumber') or 0)
            if match <= 0:
                return None
    return match


def _identified(view: Viewport | None) -> Viewport | None:
    if view is None or (wid := _window_id(view)) is None:
        return None
    return replace(view, window_id=wid)


class CloudWindow:
    win_title = '云·绝区零'
    _capture_png: Callable[[Viewport, int], tuple[Viewport, np.ndarray] | None] | None = None

    def __init__(self, width: int, height: int) -> None:
        self.width, self.height = width, height
        self._source: NativeCapture | None = None
        self._permitted: Callable[[], bool] | None = None
        self._running: Callable[[], bool] | None = None
        self._project: Callable[[Viewport, np.ndarray], tuple[Viewport, np.ndarray]] | None = None
        self._serial: threading.RLock = threading.RLock()
        self._revocation: int = 0
        self._frame_lock: threading.Lock = threading.Lock()
        self._frame_epoch: int = 0
        # 帧过期或正在刷新时，旧目标仍约束输入，只有成功取到新窗口的帧才能切换。
        self._confirmed_view: Viewport | None = None
        # AX 布局不变时，菜单与大世界仍可能使用不同的有效画面。仅发布与帧配对的坐标。
        self._frame_view: Viewport | None = None
        self._captured_at: float | None = None
        self._publisher: threading.Thread | None = None
        self._awaiting_capture: bool = False

    def configure_capture(
        self, source: NativeCapture | None,
        png: Callable[[Viewport, int], tuple[Viewport, np.ndarray] | None],
        permitted: Callable[[], bool], running: Callable[[], bool] | None = None,
        project: Callable[[Viewport, np.ndarray], tuple[Viewport, np.ndarray]] | None = None,
    ) -> None:
        """由运行入口注入单窗采集器。无运行任务的预览不能遗留后台流。"""
        self.invalidate_capture()
        self._source = source
        self._capture_png = png
        self._permitted = permitted
        self._running = running
        self._project = project

    def _clipped_group(self, pid: int, window: Any, group: Any, frame: Rect, rect: Rect) -> Viewport | None:
        """核对退出全屏后重复的标题栏高度。其他方向越界或没有足够可见留边时拒绝。"""
        title = frame.height - rect.height
        if (
            title <= 0 or rect.y1 != frame.y1 + 2 * title or rect.y2 != frame.y2 + title
            or rect.x1 != frame.x1 or rect.x2 != frame.x2
            or _attr(window, 'AXSubrole') != 'AXStandardWindow'
            or _attr(window, 'AXFullScreen') is not False
            or _attr(group, 'AXParent') != window or _attr(group, 'AXWindow') != window
        ):
            return None
        close = _attr(window, 'AXCloseButton')
        if (
            close is None or _attr(close, 'AXSubrole') != 'AXCloseButton'
            or _attr(close, 'AXWindow') != window
        ):
            return None
        for control in (window, group, close):
            err, owner = ax.AXUIElementGetPid(control, None)
            if err or owner != pid:
                return None
        button = _frame(close)
        if (
            button is None or button.center.y != frame.y1 + title // 2
            or not (frame.x1 <= button.x1 < button.x2 <= frame.x2)
            or not (frame.y1 <= button.y1 < button.y2 <= frame.y1 + title)
        ):
            return None
        visible = Rect(rect.x1, rect.y1, rect.x2, frame.y2)
        view = Viewport(pid, frame, visible, self.width, self.height, fullscreen=False, clipped_bottom=title)
        return view if view.centered_panel() is not None else None

    def _layout(self, *, foreground: bool = False, allow_clipped: bool = False) -> Viewport | None:
        app = _application()
        if app is None:
            return None
        pid = app.processIdentifier()
        root = ax.AXUIElementCreateApplication(pid)
        ax.AXUIElementSetMessagingTimeout(root, 0.7)
        if foreground:
            if not _attr(root, 'AXFrontmost'):
                return None
            focused_element = _attr(root, 'AXFocusedUIElement')
            if focused_element is not None and _attr(focused_element, 'AXRole') in (
                'AXMenu', 'AXMenuItem', 'AXMenuBarItem',
            ):
                return None
        windows = _attr(root, 'AXWindows') or ()
        focused = _attr(root, 'AXFocusedWindow') if foreground else None
        for window in windows:
            if foreground and (
                window != focused
                or _attr(window, 'AXSheets')
                or _attr(window, 'AXModal')
            ):
                continue
            frame = _frame(window)
            # AX 查询失败时 _attr 返回 None，无法据此确认窗口已还原。
            if not frame or frame.width < 480 or _attr(window, 'AXMinimized') is not False:
                continue
            children = _attr(window, 'AXChildren') or ()
            candidates: list[tuple[Any, Rect]] = []
            for child in children:
                if _attr(child, 'AXRole') != 'AXGroup':
                    continue
                rect = _frame(child)
                if rect is None or rect.width < frame.width * 0.85 or rect.height < 270:
                    continue
                candidates.append((child, rect))
            # 正常大小的第二组也会造成歧义，不能让 AXChildren 顺序决定是否进入裁切路径。
            if allow_clipped and len(candidates) != 1:
                continue
            for child, rect in candidates:
                if not (
                    frame.x1 <= rect.x1 < rect.x2 <= frame.x2
                    and frame.y1 <= rect.y1 < rect.y2 <= frame.y2
                ):
                    if allow_clipped and not foreground and _attr(root, 'AXFrontmost') is False and len(windows) == 1:
                        return self._clipped_group(pid, window, child, frame, rect)
                    continue
                fullscreen = _attr(window, 'AXFullScreen')
                # 较高的内容组中，留边取决于具体画面，交给 frame_view 在取帧时判断。
                if fullscreen is not None and rect.width * self.height <= rect.height * self.width:
                    return Viewport(pid, frame, rect, self.width, self.height, fullscreen=fullscreen)
                # 超宽屏两侧可能留黑。未报告显示模式的客户端也沿用等比映射。
                scale = min(rect.width / self.width, rect.height / self.height)
                w, h = round(self.width * scale), round(self.height * scale)
                if abs(w - rect.width) <= 1 and abs(h - rect.height) <= 1:
                    return Viewport(pid, frame, rect, self.width, self.height, fullscreen=fullscreen)
                x = rect.x1 + (rect.width - w) // 2
                y = rect.y1 + (rect.height - h) // 2
                return Viewport(
                    pid, frame, Rect(x, y, x + w, y + h), self.width, self.height, fullscreen=fullscreen
                )
        return None

    def layout(self, *, foreground: bool = False, allow_clipped: bool = False) -> Viewport | None:
        with objc.autorelease_pool():
            if allow_clipped and not foreground:
                return self._layout(allow_clipped=True)
            view = self._layout(foreground=foreground)
            return _identified(view) if foreground else view

    def native_button(
        self, view: Viewport, point: tuple[int, int], label: str,
    ) -> Any | None:
        """在已识别区域的实际点击点核对原生按钮，避免遍历或读取无关控件。"""
        if view.window_id is None or not label:
            return None
        x, y = point
        with objc.autorelease_pool():
            root = ax.AXUIElementCreateApplication(view.pid)
            ax.AXUIElementSetMessagingTimeout(root, 0.5)
            error, button = ax.AXUIElementCopyElementAtPosition(root, x, y, None)
            if error or button is None or _attr(button, 'AXRole') != 'AXButton':
                return None
            if _attr(button, 'AXDescription') != label or _attr(button, 'AXEnabled') is not True:
                return None
            rect = _frame(button)
            if rect is None or not (rect.x1 <= x < rect.x2 and rect.y1 <= y < rect.y2):
                return None
            error, actions = ax.AXUIElementCopyActionNames(button, None)
            if error or 'AXPress' not in (actions or ()):
                return None
            # AXWindow 标识控件的宿主，Quartz 窗口号防止焦点复核时发生原位换窗。
            window = _attr(button, 'AXWindow')
            if window is None or window != _attr(root, 'AXFocusedWindow') or _frame(window) != view.frame:
                return None
            return button if self.layout(foreground=True) == view else None

    def _invalidate_locked(self) -> None:
        # 截图进程可能阻塞。只锁缓存，失焦时不等进程退出就能撤销在途截图。
        self._captured_at = None
        self._frame_epoch += 1

    def invalidate_capture(self) -> None:
        """暂停和停止时撤销缓存及在途截图，保留上次窗口身份以防原位换窗。"""
        with self._frame_lock:
            self._invalidate_locked()
            self._revocation += 1
        if self._source is not None:
            self._source.close()

    def _recent_locked(self) -> bool:
        # 本机取图成功的时间只能限制缓存时长，不能证明云端视频仍在更新。
        return self._captured_at is not None and time.monotonic() - self._captured_at < FRAME_LIFETIME

    def published_frame(self) -> tuple[int, Viewport, Viewport, float] | None:
        """仅向取帧线程返回最新画面的代次、物理窗口、内容映射与许可截止时刻。"""
        with self._frame_lock:
            if (
                self._publisher is not threading.current_thread() or self._captured_at is None
                or self._confirmed_view is None or self._frame_view is None or not self._recent_locked()
            ):
                return None
            return self._frame_epoch, self._confirmed_view, self._frame_view, self._captured_at + FRAME_LIFETIME

    def input_view(self) -> Viewport | None:
        """系统焦点、内容区和近期有效画面同时匹配时，允许注入动作。"""
        if self._source is None:
            return self._input_view()
        with self._frame_lock:
            revocation = self._revocation
            previous = self._confirmed_view, self._frame_view
            acquired = self._serial.acquire(blocking=False)
        if acquired:
            try:
                return self._input_view()
            finally:
                self._serial.release()
        # 失焦不等采集。仍在前台时等正在进行的取图发布，避免再次刷新相互撤销。
        observed = self.layout(foreground=True)
        if observed is None:
            self.invalidate_capture()
            return None
        with self._serial:
            with self._frame_lock:
                # 等待中的旧动作不可借用另一张业务图的窗口或取景，也不能抹掉新图。
                if (
                    revocation != self._revocation or observed != self._confirmed_view
                    or (previous[0] is not None and previous != (self._confirmed_view, self._frame_view))
                ):
                    return None
            return self._input_view()

    def _input_view(self) -> Viewport | None:
        with self._frame_lock:
            epoch = self._frame_epoch
        view = self.layout(foreground=True)
        with self._frame_lock:
            if epoch != self._frame_epoch:
                return None
            if view is None:
                self._invalidate_locked()
                return None
            if self._awaiting_capture:
                return None
            if self._confirmed_view is not None and self._confirmed_view != view:
                # 先让业务层重新取图，不能在旧动作校验期间无声切换目标。
                self._invalidate_locked()
                self._awaiting_capture = True
                return None
            if self._recent_locked():
                return self._frame_view
        if self.capture(refresh=(view, epoch)) is None:
            return None
        current = self.layout(foreground=True)
        with self._frame_lock:
            # 本次刷新只推进一次代次。迟到的校验不得使用或清空其他批次的帧。
            if self._frame_epoch != epoch + 1:
                return None
            if current != view or not self._recent_locked():
                self._invalidate_locked()
                return None
            return self._frame_view

    @property
    def is_win_active(self) -> bool:
        app = _application()
        if app is None:
            return False
        # 服务线程没有 AppKit 事件循环，NSRunningApplication.isActive 可能仍是旧值。
        return bool(
            _attr(
                ax.AXUIElementCreateApplication(app.processIdentifier()), 'AXFrontmost'
            )
        )

    @property
    def win_rect(self) -> Rect | None:
        view = self.layout()
        return view.content if view else None

    @property
    def is_win_valid(self) -> bool:
        return self.win_rect is not None

    @property
    def is_client_absent(self) -> bool:
        """只有进程列表为空才能冷启动。窗口不可读或进程不唯一时禁止拉起。"""
        return not _applications()

    @property
    def is_win_scale(self) -> bool:
        rect = self.win_rect
        return bool(rect and (rect.width, rect.height) != (self.width, self.height))

    def _activation_target(self) -> tuple[AppKit.NSRunningApplication, Any, Viewport]:
        """只允许激活已还原、可见且与内容区对应的云客户端主窗。"""
        app = _application()
        view = _identified(self._layout())
        if app is None or view is None or app.processIdentifier() != view.pid:
            raise RuntimeError('云·绝区零窗口不可见或无法唯一确认，已取消激活')
        root = ax.AXUIElementCreateApplication(view.pid)
        ax.AXUIElementSetMessagingTimeout(root, 0.7)
        window = _attr(root, 'AXMainWindow') or _attr(root, 'AXFocusedWindow')
        if (
            window is None
            or _frame(window) != view.frame
            or _attr(window, 'AXMinimized') is not False
            or _window_id(view) != view.window_id
        ):
            raise RuntimeError('云·绝区零主窗口已最小化或状态不明，已取消激活')
        return app, window, view

    def open(self) -> None:
        if cloud_client_url() is None:
            raise FileNotFoundError('未找到已安装的云·绝区零客户端，请先安装并登录国服客户端')
        # 入场节点也能直接调用 open。不能沿用任务启动时的判断，窗口可能已经最小化。
        if self.is_client_absent:
            subprocess.run(['/usr/bin/open', '-b', BUNDLE_ID], check=True, timeout=10)
        elif not self.active():
            raise RuntimeError('云·绝区零已运行，无法确认可用的前台窗口')

    def restore_foreground(self) -> bool:
        """仅供用户主动还原现有客户端。系统接受打开请求后仍须验证前台主窗。"""
        app = _application()
        if app is None:
            return False
        pid = app.processIdentifier()
        foreground = self.layout(foreground=True)
        if foreground is not None:
            return foreground.pid == pid
        # 最小化后云客户端可能不响应 AX 查询，先由 Launch Services 唤回已知进程。
        subprocess.run(['/usr/bin/open', '-b', BUNDLE_ID], check=True, timeout=10)
        for _ in range(40):
            current = _application()
            if current is None or current.processIdentifier() != pid:
                return False
            foreground = self.layout(foreground=True)
            if foreground is not None:
                return foreground.pid == pid
            time.sleep(0.1)
        return False

    def recover_entry_focus(self) -> bool:
        """仅在启动任务的桌面应用占据前台时恢复云窗口。"""
        launcher = ax.AXUIElementCreateApplication(os.getpid())
        if not _attr(launcher, 'AXFrontmost') or not self.is_win_valid:
            return False
        return self.active()

    def active(self) -> bool:
        """仅激活已确认的可见窗口，激活期间窗口被替换时拒绝接管。"""
        if self.layout(foreground=True) is not None:
            return True
        try:
            with objc.autorelease_pool():
                app, window, target = self._activation_target()
                app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
                ax.AXUIElementPerformAction(window, 'AXRaise')
        except (OSError, RuntimeError):
            return False
        for _ in range(40):
            current = self.layout(foreground=True)
            if current is not None:
                return current == target
            time.sleep(0.1)
        return False

    def close(self) -> None:
        app = _application()
        if app is not None and not app.terminate():
            raise RuntimeError('云客户端拒绝了退出请求')

    @staticmethod
    def capture_png(view: Viewport, wid: int) -> tuple[Viewport, np.ndarray] | None:
        """读取单窗口 RGB 图，返回实际取景和标准 sRGB 帧。系统截屏停滞时超时退出。"""
        with tempfile.TemporaryDirectory(prefix='onedragon-frame-') as folder:
            path = Path(folder) / 'window.png'
            try:
                subprocess.run(
                    [
                        '/usr/sbin/screencapture',
                        '-x',
                        '-o',
                        '-l',
                        str(wid),
                        '-t',
                        'png',
                        str(path),
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=True,
                    timeout=2,
                )
                with Image.open(path) as image:
                    rgb = np.asarray(image.convert('RGB'))
                    target = view.frame_view(rgb)
                    frame = target.crop(rgb, image.info.get('icc_profile'))
                    return (target, frame) if frame is not None else None
            except (subprocess.SubprocessError, OSError, ImageCms.PyCMSError):
                return None

    def _read_frame(self, view: Viewport, epoch: int) -> tuple[Viewport, np.ndarray] | None:
        """原生与 PNG 统一返回实际取景和标准 sRGB 图。无新像素的静止回调不能续期。"""
        if view.window_id is None or (self._permitted is not None and not self._permitted()):
            return None

        def valid() -> bool:
            with self._frame_lock:
                return epoch == self._frame_epoch

        if self._source is not None and (self._running is None or self._running()):
            from zzz_od.macos.native_capture import StaticWindow

            try:
                rgb = self._source.read(view, valid)
            except StaticWindow:
                if (
                    not valid() or _identified(self._layout(allow_clipped=bool(view.clipped_bottom))) != view
                    or (self._permitted is not None and not self._permitted())
                ):
                    return None
            except Exception:
                self._source.close()
                return None
            else:
                if rgb is None:
                    return None
                target = view.frame_view(rgb)
                frame = target.crop(rgb)
                return (target, frame) if frame is not None else None
        if self._capture_png is None or not valid():
            return None
        return self._capture_png(view, view.window_id)

    def capture_pinned(self, expected: Viewport) -> tuple[Viewport, np.ndarray] | None:
        """仅采集指定窗口并返回同帧取景与 sRGB 图，不发布到前台输入的缓存。"""
        if expected.window_id is None:
            return None
        revocation = self._revocation
        with self._serial if self._source is not None else nullcontext(), objc.autorelease_pool():
            if revocation != self._revocation:
                return None
            clipped = expected.clipped_bottom > 0
            if _identified(self._layout(allow_clipped=clipped)) != expected:
                if self._source is not None:
                    self._source.close()
                return None
            epoch = self._frame_epoch
            frame = self._read_frame(expected, epoch)
            if frame is None or _identified(self._layout(allow_clipped=clipped)) != expected:
                if self._source is not None:
                    self._source.close()
                return None
            return frame if self._frame_epoch == epoch else None

    def capture(self, *, refresh: tuple[Viewport, int] | None = None) -> np.ndarray | None:
        """输入自刷新沿用前台目标与代次。原生单窗流每次只响应一个 sRGB 请求。"""
        revocation = self._revocation
        with self._serial if self._source is not None else nullcontext():
            return self._capture(refresh) if revocation == self._revocation else None

    def _capture(self, refresh: tuple[Viewport, int] | None) -> np.ndarray | None:
        """仅发布同一取景与代次的标准 sRGB 图。"""
        with self._frame_lock:
            if refresh is not None and self._frame_epoch != refresh[1]:
                return None
            self._invalidate_locked()
            epoch = self._frame_epoch
        with objc.autorelease_pool():
            view = _identified(self._layout())
            if view is None or view.window_id is None:
                if self._source is not None:
                    self._source.close()
                return None
            # AXWindows 排在最前面的窗口未必是 AXFocusedWindow。
            if refresh is not None and view != refresh[0]:
                return None
            captured = self._read_frame(view, epoch)
            if captured is not None and self._project is not None:
                captured = self._project(*captured)
            if captured is None or _identified(self._layout()) != view:
                if self._source is not None:
                    self._source.close()
                return None
            target, frame = captured
        with self._frame_lock:
            if self._frame_epoch != epoch:
                return None
            if refresh is not None and self._frame_view is not None and target != self._frame_view:
                # 旧图上识别的位置不能用于刚切换的内容区。等待业务节点重新识别。
                self._awaiting_capture = True
                return None
            self._confirmed_view = view
            self._frame_view = target
            self._captured_at = time.monotonic()
            self._publisher = threading.current_thread()
            self._awaiting_capture = False
            return frame
