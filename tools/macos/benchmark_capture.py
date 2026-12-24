"""只测本进程的合成测试面板。无应用选择器、输入设备或游戏运行入口。"""

from __future__ import annotations

import argparse
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import partial
from typing import TYPE_CHECKING, Any

import AppKit as ak
import numpy as np
import objc
import Quartz as cg

from one_dragon.base.geometry.rectangle import Rect
from zzz_od.macos.native_capture import NativeCapture, StaticWindow
from zzz_od.macos.screen_stream import ScreenStream, host_time
from zzz_od.macos.window import CloudWindow, Viewport

if TYPE_CHECKING:
    from collections.abc import Iterator

_COLORS = ((33, 102, 203), (217, 55, 93), (63, 189, 64), (252, 171, 40))


def _pump(seconds: float) -> None:
    ak.NSRunLoop.currentRunLoop().runUntilDate_(ak.NSDate.dateWithTimeIntervalSinceNow_(seconds))


def _front() -> int:
    return ak.NSWorkspace.sharedWorkspace().frontmostApplication().processIdentifier()


def _paint(panel: Any, color: tuple[int, int, int]) -> None:
    panel.setBackgroundColor_(ak.NSColor.colorWithSRGBRed_green_blue_alpha_(*(v / 255 for v in color), 1))
    panel.contentView().setNeedsDisplay_(True)
    panel.displayIfNeeded()


def _verify(panel: Any, foreground: int) -> Viewport:
    """查询仅本进程创建的窗口号，避免基准退化成通用窗口选择器。"""
    wid = panel.windowNumber()
    if wid <= 0 or panel.isKeyWindow() or _front() != foreground or foreground == os.getpid():
        raise RuntimeError('前台发生变化，终止测试')
    items = cg.CGWindowListCopyWindowInfo(cg.kCGWindowListOptionIncludingWindow, wid)
    if (
        not items or len(items) != 1 or items[0]['kCGWindowOwnerPID'] != os.getpid()
        or items[0]['kCGWindowNumber'] != wid or not items[0].get('kCGWindowIsOnscreen')
        or items[0]['kCGWindowLayer'] != cg.CGWindowLevelForKey(cg.kCGDesktopWindowLevelKey) - 1
    ):
        raise RuntimeError('测试窗口身份不符')
    bounds = items[0]['kCGWindowBounds']
    x, y, w, h = (round(bounds[key]) for key in ('X', 'Y', 'Width', 'Height'))
    box = Rect(x, y, x + w, y + h)
    return Viewport(os.getpid(), box, box, 1920, 1080, wid, False)


@contextmanager
def _panel(small: bool) -> Iterator[tuple[Any, int]]:
    if not cg.CGPreflightScreenCaptureAccess():
        raise RuntimeError('缺少屏幕录制权限，未创建测试窗口')
    foreground = _front()
    app = ak.NSApplication.sharedApplication()
    app.setActivationPolicy_(ak.NSApplicationActivationPolicyProhibited)
    if app.activationPolicy() != ak.NSApplicationActivationPolicyProhibited or app.isActive():
        raise RuntimeError('无法禁止激活测试进程')
    panel = ak.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        ((0, 0), (900, 564) if small else (1659, 1041)),
        ak.NSWindowStyleMaskBorderless | ak.NSWindowStyleMaskNonactivatingPanel,
        ak.NSBackingStoreBuffered, False,
    )
    panel.setReleasedWhenClosed_(False)
    try:
        panel.setHidesOnDeactivate_(False)
        panel.setIgnoresMouseEvents_(True)
        panel.setHasShadow_(False)
        # 透明面板会预乘 RGB 并影响误差比较，改放在壁纸之下。
        panel.setLevel_(cg.CGWindowLevelForKey(cg.kCGDesktopWindowLevelKey) - 1)
        _paint(panel, _COLORS[0])
        panel.orderWindow_relativeTo_(ak.NSWindowBelow, 0)
        _pump(0.1)
        yield panel, foreground
    finally:
        panel.orderOut_(None)
        panel.close()
        _pump(0.1)
        if panel.isVisible() or _front() != foreground:
            raise RuntimeError('测试收尾时窗口或前台状态发生变化')


def _summary(values: list[float]) -> dict[str, float | int]:
    return {
        'n': len(values), 'median_ms': round(float(np.median(values)), 2),
        'p95_ms': round(float(np.percentile(values, 95)), 2),
    }


def benchmark(*, small: bool = False) -> dict[str, object]:
    """两条路径均从同一个面板读取并输出标准 sRGB 图。计时包含裁剪与缩放。"""
    with _panel(small) as (panel, foreground), ThreadPoolExecutor(1) as pool:
        view = _verify(panel, foreground)
        native = NativeCapture(partial(ScreenStream, own_panel=True), host_time)
        sizes: set[tuple[int, int]] = set()

        def read(legacy: bool) -> tuple[np.ndarray | None, float]:
            """在工作线程计时，返回 sRGB 图和耗时。"""
            with objc.autorelease_pool():
                start = time.perf_counter()
                if legacy:
                    pair = CloudWindow.capture_png(view, view.window_id)
                    rgb = pair[1] if pair is not None else None
                else:
                    pixels = native.read(view, lambda: True)
                    if pixels is not None:
                        sizes.add((pixels.shape[1], pixels.shape[0]))
                    rgb = view.frame_view(pixels).crop(pixels) if pixels is not None else None
                return rgb, (time.perf_counter() - start) * 1000

        def sample(color: tuple[int, int, int], *, legacy: bool = False) -> float:
            if _verify(panel, foreground) != view:
                raise RuntimeError('合成面板几何发生变化')
            _paint(panel, color)
            if legacy:
                _pump(0.04)
            job = pool.submit(read, legacy)
            while not job.done():
                _pump(0.002)
            rgb, elapsed = job.result()
            if rgb is None or _verify(panel, foreground) != view or rgb.shape != (1080, 1920, 3):
                raise RuntimeError('未收到完整的合成图')
            if np.abs(rgb[100:-100:120, 100:-100:120].astype(float) - color).max() > 2:
                raise RuntimeError('合成面板颜色或新鲜度校验失败')
            return elapsed

        try:
            cold = sample(_COLORS[0])
            hot = [sample(_COLORS[n % 4]) for n in range(1, 41)]
            _pump(0.25)
            static = []
            for _ in range(5):
                if _verify(panel, foreground) != view:
                    raise RuntimeError('静止测试面板发生变化')
                try:
                    still, elapsed = pool.submit(read, False).result(3)
                except StaticWindow:
                    break
                if _verify(panel, foreground) != view or still is None or tuple(still[540, 960]) != _COLORS[0]:
                    raise RuntimeError('静止窗口重绘未返回完整新帧')
                static.append(elapsed)
            native.close()
            restart = sample(_COLORS[1])
        finally:
            native.close()
        png = [sample(_COLORS[n % 4], legacy=True) for n in range(8)]
        if len(sizes) != 1:
            raise RuntimeError('采样期间有效分辨率发生变化')
        return {
            'logical_size': [view.frame.width, view.frame.height], 'synthetic_solid_colors': True,
            'pixel_size': sizes.pop(),
            'native': _summary(hot), 'png': _summary(png), 'cold_ms': round(cold, 2),
            'restart_ms': round(restart, 2), 'static_native': _summary(static) if static else None,
            'static_png_required': len(static) < 5,
            'focus_preserved': True, 'panel_closed': True,
        }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--self-test', action='store_true', required=True, help='仅采集自建的非激活测试面板')
    parser.add_argument('--small', action='store_true', help='用小尺寸面板复核 Retina 像素')
    args = parser.parse_args()
    print(json.dumps(benchmark(small=args.small), ensure_ascii=False))
