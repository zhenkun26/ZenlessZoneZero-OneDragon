"""UI 设计令牌（Design Tokens）。

参考 March7thAssistant 的 `app/common/design_tokens.py`，集中管理浅/深色语义色板、
4px 基准栅格、圆角与平台字体族，避免在业务控件和 QSS 中散落硬编码数值。
"""

from __future__ import annotations

import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Palette:
    """语义色板。"""

    brand: str
    accent_ink: str
    success: str
    warning: str
    error: str
    info: str
    surface: str
    surface_subtle: str
    border: str
    text_primary: str
    text_secondary: str


LIGHT = Palette(
    brand='#0078d4',
    accent_ink='#005a9e',
    success='#0f7b0f',
    warning='#9d5d00',
    error='#c42b1c',
    info='#005fb8',
    surface='#ffffff',
    surface_subtle='#f8f9fc',
    border='#e5e7eb',
    text_primary='#1a1a1a',
    text_secondary='#5f6368',
)

DARK = Palette(
    brand='#60cdff',
    accent_ink='#8cdbff',
    success='#6ccb5f',
    warning='#fce100',
    error='#ff99a4',
    info='#99c9ff',
    surface='#272727',
    surface_subtle='#1e2227',
    border='#3a3d42',
    text_primary='#f3f4f6',
    text_secondary='#a1a7b3',
)


def current_palette(dark: bool) -> Palette:
    """根据当前主题明暗返回对应语义色板。"""
    return DARK if dark else LIGHT


def translucent(color: str, alpha: float) -> str:
    """把 `#rrggbb` 转成 QSS 的 rgba 写法，alpha 取 0 到 1。"""
    red, green, blue = (int(color[index:index + 2], 16) for index in (1, 3, 5))
    return f'rgba({red}, {green}, {blue}, {round(alpha * 255)})'


def platform_font_families(platform: str | None = None) -> list[str]:
    """返回当前平台的默认 UI 字体优先级列表。

    Args:
        platform: 可选平台标识，默认取 `sys.platform`。
    """
    target = sys.platform if platform is None else platform
    if target == 'darwin':
        return ['PingFang SC', 'Helvetica Neue', 'Arial']
    if target == 'win32':
        return ['Segoe UI', 'Microsoft YaHei']
    return ['Noto Sans CJK SC', 'Sans']


# 4px 基准栅格与布局常量
GRID = 4
PAGE_MARGIN = 32
CARD_SPACING = 12
CARD_PADDING = 16
SETTING_ROW_MIN_HEIGHT = 52

# 窗口外壳尺寸。侧栏两档宽度供可开合侧栏使用，当前窄栏布局尚未引用
TITLE_BAR_HEIGHT = 32
SIDEBAR_COMPACT_WIDTH = 48
SIDEBAR_EXPANDED_WIDTH = 240

# 圆角常量
CARD_RADIUS = 8
HERO_RADIUS = 12
CONTROL_RADIUS = 5
PILL_RADIUS_MIN = 11
PILL_RADIUS_MAX = 16
DIALOG_RADIUS = 12
