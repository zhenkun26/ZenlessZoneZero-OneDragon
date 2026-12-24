"""用同掩码模板组筛选头像，再用原匹配器确认胜者及其位置。"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from one_dragon.base.screen.template_info import TemplateInfo
    from zzz_od.context.zzz_context import ZContext
    from zzz_od.game_data.agent import Agent


@dataclass(frozen=True)
class _Group:
    mask: np.ndarray
    vectors: np.ndarray
    # 对应建组时传入的当前优先级候选表，零基。与屏幕头像的物理位置无关。
    indices: np.ndarray


def _unit(rgb: np.ndarray, mask: np.ndarray) -> np.ndarray | None:
    """将 RGB 裁片的掩码区按通道去均值，再合并归一化，对应二值掩码 TM_CCOEFF_NORMED。"""
    pixels = rgb[mask].astype(np.float32)
    if not pixels.size:
        return None
    pixels -= pixels.mean(axis=0)
    vector = pixels.ravel()
    length = np.sqrt(np.dot(vector, vector))
    return vector / length if length > 0 else None


@lru_cache(maxsize=8)
def _groups(templates: tuple[TemplateInfo, ...]) -> tuple[_Group, ...]:
    """缓存当前模板对象组合的 RGB 特征。加载器替换任一模板后重新建组。"""
    grouped: dict[tuple[int, int, bytes], list[int]] = {}
    for i, template in enumerate(templates):
        mask = template.mask
        if mask is None or mask.ndim != 2 or mask.dtype != np.uint8 or template.raw is None:
            return ()
        h, w = mask.shape
        if template.raw.shape != (h, w, 3) or template.raw.dtype != np.uint8:
            return ()
        grouped.setdefault((h, w, mask.tobytes()), []).append(i)
    result: list[_Group] = []
    for indices in grouped.values():
        region = templates[indices[0]].mask != 0
        vectors = []
        valid = []
        for i in indices:
            vector = _unit(templates[i].raw, region)
            # 无方差模板的归一化相关系数无定义。与 cv2_utils.match_template 的
            # isfinite 过滤一致，排除该模板，保留同一掩码下的其余候选。
            if vector is not None:
                vectors.append(vector)
                valid.append(i)
        if valid:
            result.append(_Group(region, np.stack(vectors), np.asarray(valid)))
    return tuple(result)


# 上游 ZenlessZoneZero-OneDragon #3171 的模板在建档裁片内的相对落位。
# 前台采集框有两种尺寸。定点只用于筛选，平移或低分都交回整块滑动匹配。
_POSITIONS = {
    '头像-3-1': {(51, 134): (24, 10), (50, 150): (10, 10)},
    '头像-3-2': {(31, 83): (10, 10)},
    '头像-3-3': {(31, 83): (9, 10)},
    '头像-2-2': {(31, 83): (9, 10)},
}


def match_aligned_avatar(
    ctx: ZContext, rgb: np.ndarray, area_name: str, prefix: str, candidates: list[tuple[Agent, str]],
) -> tuple[Agent, str] | None:
    """从当前优先级的 RGB 头像中选出唯一高分候选，无法确认时返回 None 让调用方完整匹配。"""
    positions = _POSITIONS.get(area_name)
    if not candidates or not positions or rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8:
        return None
    templates = tuple(ctx.template_loader.get_template('battle', prefix + name) for _, name in candidates)
    if any(t is None for t in templates):
        return None
    groups = _groups(templates)
    if not groups:
        return None
    scores = np.full(len(candidates), -np.inf, dtype=np.float32)
    for group in groups:
        shape = group.mask.shape
        if shape not in positions:
            return None
        x, y = positions[shape]
        h, w = shape
        crop = rgb[y:y + h, x:x + w]
        if crop.shape[:2] != shape:
            return None
        unit = _unit(crop, group.mask)
        if unit is None:
            return None
        scores[group.indices] = np.einsum('ij,j->i', group.vectors, unit)
    best = int(scores.argmax())
    # 这里只控制是否省略其余滑动搜索，实际录用仍由原匹配器的阈值与最优位置决定。
    if scores[best] < 0.86 or np.count_nonzero(scores > scores[best] - 0.08) != 1:
        return None
    agent, name = candidates[best]
    hit = ctx.tm.match_template(rgb, 'battle', prefix + name, threshold=0.8).max
    if hit is None or (hit.x, hit.y) != positions[templates[best].mask.shape]:
        return None
    return agent, name
