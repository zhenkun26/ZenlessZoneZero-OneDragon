"""经单独授权后，短时观测一个云游戏窗口，不触发输入或修改权限。

需要 macOS 14.2 或更高版本，以及 ScreenCaptureKit、CoreMedia 等 PyObjC 桥。
先用 --observe --list-target 获取目标编号，再显式指定 --observe --pid PID
--window-id WID --state minimized 或 restored。两种状态都要求游戏不在前台。
采样只说明窗口合成结果，不能由此推断 Space 归属、游戏进度或后台输入能力。
"""

import argparse
import hashlib
import json
import math
import sys
import time
from collections.abc import Callable
from typing import Any, NamedTuple

# 独立进程不导入游戏控制器、监听器或推送服务。与 zzz_od.macos.window 一致。
BUNDLE_ID = 'com.miHoYo.cloudgames.Nap'


class Blocked(Exception):
    """固定原因码，避免输出系统错误中的窗口名、账号和路径。"""


class Target(NamedTuple):
    pid: int
    window_id: int
    minimized: bool


class Sample(NamedTuple):
    pts: float
    tag: bytes


def _reply(request: Callable) -> Any:
    """原生回调可能回到主队列。泵送当前线程的事件，超时后不重试。"""
    from Foundation import NSDate, NSRunLoop

    pending: list[tuple[Any, Any]] = []
    deadline = time.monotonic() + 3
    request(lambda result, error: pending.append((result, error)))
    loop = NSRunLoop.currentRunLoop()
    while not pending and time.monotonic() < deadline:
        loop.runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.01))
    if not pending or time.monotonic() >= deadline:
        raise Blocked('callback_timeout')
    value, error = pending[0]
    if error is not None or value is None:
        raise Blocked('capture_api_unavailable')
    return value


def _windows() -> list[Any]:
    import ApplicationServices as ax
    import Quartz as cg
    import ScreenCaptureKit as sc

    if not cg.CGPreflightScreenCaptureAccess() or not ax.AXIsProcessTrusted():
        raise Blocked('missing_permission')
    # 请求包含离屏窗口的元数据。像素采样始终使用单窗口过滤器。
    query = sc.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_
    content = _reply(lambda done: query(True, False, done))
    return [window for window in content.windows() if _owner(window) is not None]


def _owner(window: Any) -> int | None:
    app = window.owningApplication()
    if app is None or app.bundleIdentifier() != BUNDLE_ID or window.windowLayer() != 0:
        return None
    return int(app.processID())


def _select(windows: list[Any], target: Target) -> Any:
    owned = [w for w in windows if _owner(w) == target.pid]
    matches = [w for w in owned if w.windowID() == target.window_id]
    if len(matches) != 1 or sum(w.frame() == matches[0].frame() for w in owned) != 1:
        raise Blocked('target_unavailable_or_ambiguous')
    return matches[0]


def _resolve(target: Target) -> tuple[Any, tuple]:
    import ApplicationServices as ax

    def attr(element: Any, name: str) -> Any:
        error, value = ax.AXUIElementCopyAttributeValue(element, name, None)
        if error or value is None:
            raise Blocked('ax_unavailable')
        return value

    window = _select(_windows(), target)
    app = ax.AXUIElementCreateApplication(target.pid)
    ax.AXUIElementSetMessagingTimeout(app, 0.5)
    if attr(app, 'AXFrontmost'):
        raise Blocked('target_in_foreground')
    # 离屏也可能发生于切换桌面，必须单独确认 AXMinimized。
    frame = window.frame()
    matches = []
    for candidate in attr(app, 'AXWindows'):
        ok, rect = ax.AXValueGetValue(attr(candidate, 'AXFrame'), ax.kAXValueCGRectType, None)
        if ok and rect == frame:
            matches.append(candidate)
    if len(matches) != 1 or bool(attr(matches[0], 'AXMinimized')) != target.minimized:
        raise Blocked('window_state_unconfirmed')
    if frame.size.width < 480 or frame.size.height < 270:
        raise Blocked('window_too_small')
    return window, (matches[0], frame, bool(window.isOnScreen()))


def _pixel_tag(buffer: Any) -> bytes:
    import Quartz as cg

    if buffer is None or cg.CVPixelBufferGetPixelFormatType(buffer) != cg.kCVPixelFormatType_32BGRA:
        raise Blocked('unsupported_frame')
    if cg.CVPixelBufferLockBaseAddress(buffer, cg.kCVPixelBufferLock_ReadOnly):
        raise Blocked('buffer_unavailable')
    try:
        width = cg.CVPixelBufferGetWidth(buffer)
        height = cg.CVPixelBufferGetHeight(buffer)
        stride = cg.CVPixelBufferGetBytesPerRow(buffer)
        if (width, height) != (320, 180) or stride < width * 4:
            raise Blocked('unexpected_frame_size')
        # 只比较中间区域，排除窗框、标题和行尾填充。摘要不离开进程。
        raw = cg.CVPixelBufferGetBaseAddress(buffer).as_buffer(stride * height)
        digest = hashlib.sha256()
        for row in range(height // 4, 3 * height // 4):
            digest.update(raw[row * stride + width : row * stride + 3 * width])
        return digest.digest()
    finally:
        cg.CVPixelBufferUnlockBaseAddress(buffer, cg.kCVPixelBufferLock_ReadOnly)


def _capture(window: Any) -> Sample:
    import CoreMedia as cm
    import Quartz as cg
    import ScreenCaptureKit as sc

    config = sc.SCStreamConfiguration.alloc().init()
    config.setShowsCursor_(False)
    config.setCapturesAudio_(False)
    config.setIncludeChildWindows_(False)
    config.setPixelFormat_(cg.kCVPixelFormatType_32BGRA)
    config.setWidth_(320)
    config.setHeight_(180)
    scope = sc.SCContentFilter.alloc().initWithDesktopIndependentWindow_(window)
    if scope is None:
        raise Blocked('missing_window_filter')
    scope.setIncludeMenuBar_(False)
    capture = sc.SCScreenshotManager.captureSampleBufferWithFilter_configuration_completionHandler_
    sample = _reply(lambda done: capture(scope, config, done))
    attachments = cm.CMSampleBufferGetSampleAttachmentsArray(sample, False)
    if not attachments or attachments[0].get(sc.SCStreamFrameInfoStatus) != sc.SCFrameStatusComplete:
        raise Blocked('frame_not_complete')
    pts = cm.CMTimeGetSeconds(cm.CMSampleBufferGetPresentationTimeStamp(sample))
    return Sample(pts, _pixel_tag(cm.CMSampleBufferGetImageBuffer(sample)))


def observe(
    target: Target,
    resolve: Callable[[Target], tuple[Any, tuple]],
    capture: Callable[[Any], Sample],
    pause: Callable[[float], None],
) -> dict:
    """分开记录媒体时间与本机观测区间，不把两者相减计算帧龄。"""
    samples = []
    initial = None
    previous = None
    for _ in range(3):
        if previous is not None:
            pause(0.4)
        window, identity = resolve(target)
        if initial is None:
            initial = identity
        if identity != initial:
            raise Blocked('window_changed')
        start = time.monotonic_ns()
        frame = capture(window)
        end = time.monotonic_ns()
        if resolve(target)[1] != identity:
            raise Blocked('window_changed')
        if not math.isfinite(frame.pts) or frame.pts < 0:
            raise Blocked('invalid_presentation_time')
        if previous is not None and frame.pts <= previous.pts:
            raise Blocked('non_advancing_presentation_time')
        samples.append({
            'start_ns': start,
            'end_ns': end,
            'media_pts_s': frame.pts,
            'center_changed': None if previous is None else frame.tag != previous.tag,
        })
        previous = frame
    return {
        'status': 'sampled_only',
        'minimized': target.minimized,
        'on_screen': initial[2],
        'space': 'unverified',
        'samples': samples,
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--observe', action='store_true', required=True)
    parser.add_argument('--list-target', action='store_true')
    parser.add_argument('--pid', type=int)
    parser.add_argument('--window-id', type=int)
    parser.add_argument('--state', choices=['minimized', 'restored'])
    args = parser.parse_args(argv)
    if args.list_target:
        if any(value is not None for value in (args.pid, args.window_id, args.state)):
            parser.error('列出目标时不得同时指定采样参数')
    elif not args.state or (args.pid or 0) <= 0 or (args.window_id or 0) <= 0:
        parser.error('采样需要 --pid、--window-id 和 --state')
    try:
        if sys.platform != 'darwin':
            raise Blocked('requires_macos')
        if args.list_target:
            targets = [{'pid': _owner(w), 'window_id': int(w.windowID())} for w in _windows()]
            print(json.dumps({'targets': targets}))
        else:
            target = Target(args.pid, args.window_id, args.state == 'minimized')
            print(json.dumps(observe(target, _resolve, _capture, time.sleep)))
        return 0
    except Blocked as exc:
        reason = str(exc)
    except ImportError:
        reason = 'missing_framework'
    except Exception as exc:
        reason = f'bridge_error_{type(exc).__name__}'
    print(json.dumps({'status': 'blocked', 'reason': reason}))
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
