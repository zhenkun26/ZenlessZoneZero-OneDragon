"""单窗口请求与异步交付的边界。系统流只负责报告同一宿主时钟上的样本。"""

from __future__ import annotations

import math
import os
from functools import partial
from threading import Condition, Lock
from typing import TYPE_CHECKING, Protocol

from one_dragon.utils.log_utils import log

if TYPE_CHECKING:
    from collections.abc import Callable

    import numpy as np

    from zzz_od.context.zzz_context import ZContext
    from zzz_od.macos.window import CloudWindow, Viewport


class StaticWindow(Exception):
    """收到新的 idle 回调但没有完整像素。调用方可用独立单窗口截图重新取证。"""


class FrameRequest:
    """一个流一个请求槽。撤销后永久关闭，让旧回调无法找到下一个窗口的槽。"""

    def __init__(self) -> None:
        self._ready: Condition = Condition()
        self._after: float | None = None
        self._rgb: np.ndarray | None = None
        self._idle: bool = False
        self.closed: bool = False

    def arm(self, after: float) -> bool:
        with self._ready:
            if self.closed or not math.isfinite(after):
                return False
            self._after = after
            self._idle = False
            self._rgb = None
            return True

    def idle(self, timestamp: float) -> None:
        with self._ready:
            if self._after is not None and self._after < timestamp < math.inf:
                self._idle = True

    def deliver(self, timestamp: float, decode: Callable[[], np.ndarray]) -> None:
        """仅在请求之后解码完整样本。decode 必须在返回前复制出独立的 sRGB 图。"""
        with self._ready:
            after = self._after
            if after is None or not after < timestamp < math.inf:
                return
        image = decode()
        with self._ready:
            if self._after != after:
                return
            self._rgb = image
            self._after = None
            self._ready.notify_all()

    def wait(self, timeout: float, refresh: Callable[[], None] | None = None) -> np.ndarray | None:
        """只交付一次独立 RGB 图。拒绝将无回调、错误或已撤销请求视为静止窗口。"""
        def finished() -> bool:
            return self.closed or self._rgb is not None

        if refresh is not None and timeout > 0:
            # 给正常流三个 60 Hz 周期。只有收到静止通知才要求系统重新渲染一次。
            first = min(0.05, timeout)
            with self._ready:
                retry = not self._ready.wait_for(finished, first) and self._idle
            if retry:
                refresh()
            timeout -= first
        with self._ready:
            self._ready.wait_for(finished, timeout)
            image, self._rgb = self._rgb, None
            self._after = None
            if self.closed:
                return None
            if image is None and self._idle:
                raise StaticWindow
            return image

    def close(self) -> None:
        with self._ready:
            self.closed = True
            self._after = None
            self._rgb = None
            self._ready.notify_all()


class WindowStream(Protocol):
    def start(self) -> bool: ...
    def refresh(self) -> None: ...
    def close(self) -> None: ...


class NativeCapture:
    """由窗口串行提交请求。关闭不能等待打开、解码或帧超时。"""

    def __init__(
        self,
        build: Callable[[Viewport, FrameRequest], WindowStream],
        clock: Callable[[], float],
        timeout: float = 0.15,
    ) -> None:
        self._build = build
        self._clock = clock
        self._timeout = timeout
        self._lock: Lock = Lock()
        self._target: Viewport | None = None
        self._request: FrameRequest | None = None
        self._stream: WindowStream | None = None

    def read(self, view: Viewport, valid: Callable[[], bool]) -> np.ndarray | None:
        """返回新鲜的 sRGB 窗口原图。只有静止样本能触发另一次独立取图。"""
        if self._target != view:
            self.close()
        started = self._clock()
        with self._lock:
            if not valid():
                return None
            opening = self._stream is None
            if opening:
                request = FrameRequest()
                self._stream = self._build(view, request)
                self._target, self._request = view, request
            stream, request = self._stream, self._request
        if request is None or stream is None or not request.arm(started):
            self.close()
            return None
        try:
            if opening and not stream.start():
                self.close()
                return None
            image = request.wait(self._timeout, stream.refresh)
        except StaticWindow:
            if valid():
                raise
            return None
        except Exception:
            self.close()
            raise
        if image is None or not valid():
            self.close()
            return None
        return image

    def close(self) -> None:
        with self._lock:
            if self._request is not None:
                self._request.close()
            stream, self._stream = self._stream, None
            self._target = self._request = None
        if stream is not None:
            stream.close()


def install_capture(window: CloudWindow, ctx: ZContext | None = None) -> None:
    """仅由真实运行入口装配系统 IO。未安装 ScreenCaptureKit 的环境仍可用单窗 PNG。"""
    import Quartz as cg

    from zzz_od.macos.window import CloudWindow

    source = None
    if os.getenv('OD_MAC_CAPTURE', '').strip().lower() != 'png':
        try:
            from zzz_od.macos.screen_stream import create_capture
            source = create_capture()
        except (ImportError, AttributeError):
            log.warning('系统缺少单窗口流接口，使用单窗口 PNG')
    projection = None
    if ctx is not None:
        from zzz_od.macos.projection import project_frame
        projection = partial(project_frame, ctx)
    window.configure_capture(
        source, CloudWindow.capture_png, cg.CGPreflightScreenCaptureAccess,
        running=None if ctx is None else lambda: ctx.run_context.is_context_running,
        project=projection,
    )
