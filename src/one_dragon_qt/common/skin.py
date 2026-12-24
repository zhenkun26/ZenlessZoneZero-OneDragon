"""首页封面皮肤配置与从上到下渐变透明度计算（纯 Python，可单测）。"""

from __future__ import annotations

from dataclasses import dataclass


def clamp_opacity(value: float) -> float:
    """将图片不透明度裁剪到 [0.0, 1.0]。"""
    return max(0.0, min(1.0, float(value)))


@dataclass(frozen=True)
class SkinConfig:
    """首页封面皮肤配置。

    约定：
    - `top_opacity`：顶部位置的图片不透明度（默认 0.85，角色区域清晰）
    - `bottom_opacity`：底部位置的图片不透明度（默认 0.25，越往下越通透淡出）
    - 后续接入自定义皮肤/角色背景时，只需替换此配置对象即可。
    """

    name: str = '默认皮肤'
    background_path: str = ''
    top_opacity: float = 0.85
    bottom_opacity: float = 0.25
    theme_color: tuple[int, int, int] | None = None

    def normalized(self) -> SkinConfig:
        """返回不透明度已裁剪到合法范围的配置副本。"""
        return SkinConfig(
            name=self.name,
            background_path=self.background_path,
            top_opacity=clamp_opacity(self.top_opacity),
            bottom_opacity=clamp_opacity(self.bottom_opacity),
            theme_color=self.theme_color,
        )


DEFAULT_SKIN = SkinConfig()


def image_opacity_at(position: float, skin: SkinConfig = DEFAULT_SKIN) -> float:
    """计算纵向相对位置 position ∈ [0, 1] 处的图片不透明度。"""
    pos = clamp_opacity(position)
    top = clamp_opacity(skin.top_opacity)
    bottom = clamp_opacity(skin.bottom_opacity)
    return top + (bottom - top) * pos


def overlay_alpha_at(position: float, skin: SkinConfig = DEFAULT_SKIN) -> int:
    """计算纵向相对位置处遮罩层的 Alpha 值（0–255）。

    图片不透明度越低（越透明），叠加的底色遮罩越浓，从而形成
    「顶部清晰、从上到下逐渐通透融入底色」的视觉过渡。
    """
    opacity = image_opacity_at(position, skin)
    return int(round((1.0 - opacity) * 255))
