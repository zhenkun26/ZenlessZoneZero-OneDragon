"""ScreenCaptureKit 的单窗口桥接。只在 Mac 真实运行入口按需加载。"""

from __future__ import annotations

import math
import os
from threading import Event, Lock
from typing import TYPE_CHECKING, Any

import CoreMedia as cm
import cv2
import dispatch
import numpy as np
import objc
import Quartz as cg
import ScreenCaptureKit as sc
from Foundation import NSObject

from zzz_od.macos.native_capture import FrameRequest, NativeCapture
from zzz_od.macos.window import BUNDLE_ID

if TYPE_CHECKING:
    from zzz_od.macos.window import Viewport

_START_TIMEOUT = 1.5


def host_time() -> float:
    """SCStream 的 PTS 使用宿主时钟，不能与墙钟或另一个纪元的单调时间比较。"""
    return cm.CMTimeGetSeconds(cm.CMClockGetTime(cm.CMClockGetHostTimeClock()))


def _select(data: Any, view: Viewport, own_panel: bool) -> Any | None:
    """生产窗口必须匹配应用身份。基准只认本进程自建的壁纸下方窗口。"""
    if not view.window_id or (own_panel and view.pid != os.getpid()):
        return None
    selected = None
    level = cg.CGWindowLevelForKey(cg.kCGDesktopWindowLevelKey) - 1 if own_panel else 0
    for window in data.windows():
        if window.windowID() != view.window_id:
            continue
        owner = window.owningApplication()
        r = view.frame
        frame = window.frame()
        if (
            selected is not None or not window.isOnScreen() or window.windowLayer() != level
            or owner is None or owner.processID() != view.pid
            or (not own_panel and owner.bundleIdentifier() != BUNDLE_ID)
            or tuple(round(v) for v in (*frame.origin, *frame.size)) != (r.x1, r.y1, r.width, r.height)
        ):
            return None
        selected = window
    return selected


def _read_pixels(sample: Any, info: Any, view: Viewport, density: int = 1) -> np.ndarray:
    """验证原始窗口尺寸和有效像素区域，在解锁前将带行填充的 BGRA 复制成 sRGB。"""
    px = cm.CMSampleBufferGetImageBuffer(sample)
    r = view.frame
    w, h = r.width * density, r.height * density
    if (
        px is None or cg.CVPixelBufferGetPixelFormatType(px) != cg.kCVPixelFormatType_32BGRA
        or (cg.CVPixelBufferGetWidth(px), cg.CVPixelBufferGetHeight(px)) != (w, h)
    ):
        raise ValueError('单窗口像素格式或尺寸不符')
    screen = info[sc.SCStreamFrameInfoScreenRect]
    content = info[sc.SCStreamFrameInfoContentRect]
    scale = float(info[sc.SCStreamFrameInfoScaleFactor])
    keys = ('X', 'Y', 'Width', 'Height')
    if (
        tuple(round(screen[k]) for k in keys) != (r.x1, r.y1, r.width, r.height)
        or tuple(round(content[k] * scale) for k in keys) != (0, 0, w, h)
    ):
        raise ValueError('窗口位置或有效像素域已改变')
    stride = cg.CVPixelBufferGetBytesPerRow(px)
    flag = cg.kCVPixelBufferLock_ReadOnly
    if stride < 4 * w or cg.CVPixelBufferLockBaseAddress(px, flag):
        raise ValueError('窗口像素不可读')
    try:
        raw = cg.CVPixelBufferGetBaseAddress(px).as_buffer(stride * h)
        bgra = np.ndarray((h, w, 4), dtype=np.uint8, buffer=raw, strides=(stride, 4, 1))
        return cv2.cvtColor(bgra, cv2.COLOR_BGRA2RGB)
    finally:
        cg.CVPixelBufferUnlockBaseAddress(px, flag)


class _WindowOutput(
    NSObject, protocols=[objc.protocolNamed('SCStreamOutput'), objc.protocolNamed('SCStreamDelegate')],
):
    request: FrameRequest
    view: Viewport
    density: int

    def stream_didStopWithError_(self, stream: Any, error: Any) -> None:
        self.request.close()

    def stream_didOutputSampleBuffer_ofType_(self, stream: Any, sample: Any, kind: int) -> None:
        """系统回调期间样本才有效。闲置通知不含 RGB 像素，不能复用上一次的图。"""
        try:
            if self.request.closed or kind != sc.SCStreamOutputTypeScreen:
                return
            info = cm.CMSampleBufferGetSampleAttachmentsArray(sample, False)[0]
            status = info[sc.SCStreamFrameInfoStatus]
            if status == sc.SCFrameStatusStarted:
                return
            pts = cm.CMTimeGetSeconds(cm.CMSampleBufferGetPresentationTimeStamp(sample))
            if not math.isfinite(pts) or pts > host_time() or not cm.CMSampleBufferIsValid(sample):
                self.request.close()
            elif status == sc.SCFrameStatusIdle:
                self.request.idle(pts)
            elif status == sc.SCFrameStatusComplete:
                self.request.deliver(pts, lambda: _read_pixels(sample, info, self.view, self.density))
            else:
                self.request.close()
        except Exception:
            # 异常不能穿越 Objective-C 的回调边界。损坏的帧也不能触发静止回退。
            self.request.close()


def _stop(stream: Any, sink: _WindowOutput) -> None:
    def remove(_error: Any) -> None:
        stream.removeStreamOutput_type_error_(sink, sc.SCStreamOutputTypeScreen, None)

    stream.stopCaptureWithCompletionHandler_(remove)


class ScreenStream:
    """启动和停止分离。撤销未完成的启动时只唤醒等待者，迟到的成功回调负责停流。"""

    def __init__(self, view: Viewport, request: FrameRequest, *, own_panel: bool = False) -> None:
        self._view: Viewport = view
        self._request: FrameRequest = request
        self._own_panel: bool = own_panel
        self._ready: Event = Event()
        self._lock: Lock = Lock()
        self._active: tuple[Any, _WindowOutput] | None = None
        self._config: Any | None = None
        self._fps: int = 60

    def start(self) -> bool:
        if self._request.closed or not cg.CGPreflightScreenCaptureAccess():
            return False
        found: list[Any] = []

        def selected(data: Any, error: Any) -> None:
            try:
                if error is None and not self._request.closed:
                    window = _select(data, self._view, self._own_panel)
                    if window is not None:
                        found.append(window)
            except Exception:
                self._request.close()
            finally:
                self._ready.set()

        sc.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
            not self._own_panel, True, selected,
        )
        if not self._ready.wait(_START_TIMEOUT) or not found:
            return False
        self._ready.clear()
        if self._request.closed:
            return False

        window_filter = sc.SCContentFilter.alloc().initWithDesktopIndependentWindow_(found[0])
        # 小窗在 Retina 上可直接保留双倍像素，避免先降采样再放大。大窗限制缓冲区开销。
        density = 2 if (
            self._view.frame.width * 2 <= self._view.width and window_filter.pointPixelScale() >= 2
        ) else 1
        cfg = sc.SCStreamConfiguration.alloc().init()
        cfg.setWidth_(self._view.frame.width * density)
        cfg.setHeight_(self._view.frame.height * density)
        cfg.setShowsCursor_(False)
        cfg.setIncludeChildWindows_(False)
        cfg.setCapturesAudio_(False)
        cfg.setIgnoreShadowsSingleWindow_(True)
        cfg.setColorSpaceName_(cg.kCGColorSpaceSRGB)
        cfg.setPixelFormat_(cg.kCVPixelFormatType_32BGRA)
        cfg.setMinimumFrameInterval_(cm.CMTimeMake(1, self._fps))
        self._config = cfg
        cfg.setQueueDepth_(3)
        sink = _WindowOutput.alloc().init()
        sink.request, sink.view, sink.density = self._request, self._view, density
        queue = dispatch.dispatch_queue_create(b'one.dragon.window.rgb', None)
        stream = sc.SCStream.alloc().initWithFilter_configuration_delegate_(window_filter, cfg, sink)
        added, _error = stream.addStreamOutput_type_sampleHandlerQueue_error_(
            sink, sc.SCStreamOutputTypeScreen, queue, None,
        )
        if not added:
            return False

        def started(error: Any) -> None:
            with self._lock:
                abandoned = self._request.closed
                if error is None and not abandoned:
                    self._active = stream, sink
            self._ready.set()
            if error is None and abandoned:
                _stop(stream, sink)
            elif error is not None:
                stream.removeStreamOutput_type_error_(sink, sc.SCStreamOutputTypeScreen, None)

        stream.startCaptureWithCompletionHandler_(started)
        return self._ready.wait(_START_TIMEOUT) and self._active is not None

    def refresh(self) -> None:
        """静止面板可用流采样间隔的变化请求重绘，不改变屏幕刷新率和取景。

        系统不保证重绘，仍要求收到通过时间戳与几何校验的完整新样本。
        """
        with self._lock:
            if self._active is None or self._request.closed:
                return
            stream, _ = self._active
            self._fps = 59 if self._fps == 60 else 60
            self._config.setMinimumFrameInterval_(cm.CMTimeMake(1, self._fps))

        def updated(error: Any) -> None:
            if error is not None:
                self._request.close()

        stream.updateConfiguration_completionHandler_(self._config, updated)

    def close(self) -> None:
        self._request.close()
        self._ready.set()
        with self._lock:
            active, self._active = self._active, None
        if active is not None:
            _stop(*active)


def create_capture() -> NativeCapture:
    """缺少子窗口隔离和样本几何信息时，不降低单窗验证要求。"""
    if not hasattr(sc.SCStreamConfiguration, 'setIncludeChildWindows_') or not hasattr(sc, 'SCStreamFrameInfoScreenRect'):
        raise AttributeError('系统不支持单窗口隔离')
    return NativeCapture(ScreenStream, host_time)
