"""按应用身份和辅助功能内容区匹配 Quartz 窗口。所有桌面坐标均为逻辑点。"""

from __future__ import annotations

import io
import os
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

import AppKit
import ApplicationServices as ax
import cv2
import numpy as np
import objc
import Quartz as cg
from PIL import Image, ImageCms

from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect

BUNDLE_ID = 'com.miHoYo.cloudgames.Nap'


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
    """窗口外框、可操作的 16:9 内容区和框架分辨率来自同一次布局。"""

    pid: int
    frame: Rect
    content: Rect
    width: int
    height: int
    # AX 只提供布局。采集和输入另绑定 Quartz 窗口号，使同位置换窗也能使旧动作失效。
    window_id: int | None = None

    def point(self, pos: Point) -> tuple[int, int] | None:
        if not (0 <= pos.x < self.width and 0 <= pos.y < self.height):
            return None
        r = self.content
        return (
            r.x1 + pos.x * r.width // self.width,
            r.y1 + pos.y * r.height // self.height,
        )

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


def _application():
    apps = AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(
        BUNDLE_ID
    )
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

    def __init__(self, width: int, height: int):
        self.width, self.height = width, height
        self._frame_lock: threading.Lock = threading.Lock()
        self._frame_epoch: int = 0
        # 帧过期或正在刷新时，旧目标仍约束输入，只有成功取到新窗口的帧才能切换。
        self._confirmed_view: Viewport | None = None
        self._captured_at: float | None = None
        self._awaiting_capture: bool = False

    def _layout(self, *, foreground=False) -> Viewport | None:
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
            if not frame or frame.width < 480 or _attr(window, 'AXMinimized'):
                continue
            for child in _attr(window, 'AXChildren') or ():
                if _attr(child, 'AXRole') != 'AXGroup':
                    continue
                rect = _frame(child)
                if rect is None or rect.width < frame.width * 0.85 or rect.height < 270:
                    continue
                if not (
                    frame.x1 <= rect.x1 < rect.x2 <= frame.x2
                    and frame.y1 <= rect.y1 < rect.y2 <= frame.y2
                ):
                    continue
                # 全屏时系统可能在两侧或上下居中留黑。沿用客户端的等比缩放。
                scale = min(rect.width / self.width, rect.height / self.height)
                w, h = round(self.width * scale), round(self.height * scale)
                if abs(w - rect.width) <= 1 and abs(h - rect.height) <= 1:
                    return Viewport(pid, frame, rect, self.width, self.height)
                x = rect.x1 + (rect.width - w) // 2
                y = rect.y1 + (rect.height - h) // 2
                return Viewport(
                    pid, frame, Rect(x, y, x + w, y + h), self.width, self.height
                )
        return None

    def layout(self, *, foreground=False) -> Viewport | None:
        with objc.autorelease_pool():
            view = self._layout(foreground=foreground)
            return _identified(view) if foreground else view

    def _invalidate_locked(self) -> None:
        # 截图进程可能阻塞。只锁缓存，失焦时不等进程退出就能撤销在途截图。
        self._captured_at = None
        self._frame_epoch += 1

    def _recent_locked(self) -> bool:
        # 本机取图成功的时间只能限制缓存时长，不能证明云端视频仍在更新。
        return self._captured_at is not None and time.monotonic() - self._captured_at < 0.6

    def input_view(self) -> Viewport | None:
        """系统焦点、内容区和近期有效画面同时匹配时，允许注入动作。"""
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
                return view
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
            return view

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
    def is_win_scale(self) -> bool:
        rect = self.win_rect
        return bool(rect and (rect.width, rect.height) != (self.width, self.height))

    def open(self) -> None:
        if self.layout(foreground=True) is not None:
            return
        if cloud_client_url() is None:
            raise FileNotFoundError('未找到已安装的云·绝区零客户端，请先安装并登录国服客户端')
        subprocess.run(['/usr/bin/open', '-b', BUNDLE_ID], check=True, timeout=10)
        # open 成功仅代表 Launch Services 接受请求。台前调度有时仍把已经运行的
        # 客户端收在侧栏，需要将它的实际窗口移到前台，再由 layout 确认转场完成。
        app = _application()
        if app is not None:
            app.unhide()
            app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
            root = ax.AXUIElementCreateApplication(app.processIdentifier())
            window = _attr(root, 'AXMainWindow') or _attr(root, 'AXFocusedWindow')
            if window is not None:
                ax.AXUIElementPerformAction(window, 'AXRaise')

    def recover_entry_focus(self) -> bool:
        """仅在启动任务的桌面应用占据前台时恢复云窗口。"""
        launcher = ax.AXUIElementCreateApplication(os.getpid())
        if not _attr(launcher, 'AXFrontmost') or not self.is_win_valid:
            return False
        self.open()
        return True

    def active(self) -> bool:
        if _application() is None:
            return False
        try:
            self.open()
        except (OSError, subprocess.SubprocessError):
            return False
        for _ in range(40):
            if self.layout(foreground=True):
                return True
            time.sleep(0.1)
        return False

    def close(self) -> None:
        app = _application()
        if app is not None and not app.terminate():
            raise RuntimeError('云客户端拒绝了退出请求')

    @staticmethod
    def _capture_png(view: Viewport, wid: int) -> np.ndarray | None:
        """无损保留控件暗部和文字边缘，子进程的超时也适用于系统截屏停滞。"""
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
                    return view.crop(
                        np.asarray(image.convert('RGB')), image.info.get('icc_profile')
                    )
            except (subprocess.SubprocessError, OSError, ImageCms.PyCMSError):
                return None

    def capture(self, *, refresh: tuple[Viewport, int] | None = None) -> np.ndarray | None:
        """输入校验触发的刷新必须沿用 input_view 采样的前台目标与代次。"""
        with self._frame_lock:
            if refresh is not None and self._frame_epoch != refresh[1]:
                return None
            self._invalidate_locked()
            epoch = self._frame_epoch
        with objc.autorelease_pool():
            view = _identified(self._layout())
            if view is None or view.window_id is None:
                return None
            # AXWindows 排在最前面的窗口未必是 AXFocusedWindow。
            if refresh is not None and view != refresh[0]:
                return None
            frame = self._capture_png(view, view.window_id)
            if frame is None or _identified(self._layout()) != view:
                return None
        with self._frame_lock:
            if self._frame_epoch != epoch:
                return None
            self._confirmed_view = view
            self._captured_at = time.monotonic()
            self._awaiting_capture = False
            return frame
