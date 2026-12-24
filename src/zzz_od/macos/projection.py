"""只用本帧建档证据选择取景。图像与可逆的坐标分界同时交给窗口缓存。"""

from __future__ import annotations

from dataclasses import replace
from itertools import pairwise
from typing import TYPE_CHECKING

import cv2
import numpy as np

from one_dragon.base.screen import screen_utils
from one_dragon.utils import cv2_utils

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext
    from zzz_od.macos.window import Viewport

_TABS = frozenset(('目标', '日常', '训练', '作战', '战术'))


def _selected_tabs(ctx: ZContext, image: np.ndarray) -> int | None:
    """返回 sRGB 候选图中命中的子页数量。资源栏或标签组缺失时不能推断手册存在。"""
    if screen_utils.find_template_coord_in_area(ctx, image, '快捷手册', '以太电池') is None:
        return None
    tabs = ctx.screen_loader.get_area('快捷手册', 'TAB列表')
    if tabs is None:
        return None
    words = ctx.ocr_service.get_ocr_result_list(image=image, rect=tabs.rect)
    labels = {''.join(word.data.split()) for word in words} & _TABS
    if len(labels) < 2:
        return None
    return sum(screen_utils.is_target_screen(ctx, image, f'快捷手册-{tab}') for tab in labels)


def _battle(ctx: ZContext, bottom: np.ndarray) -> bool:
    """在底部锚定的 sRGB 候选图上复核战斗按钮。连携时普攻消失，改用建档的连携条。"""
    area = ctx.screen_loader.get_area('战斗画面', '按键-普通攻击')
    if area is None:
        return False
    if ctx.tm.crop_and_match_template(
        bottom, area.rect, area.template_sub_dir, area.template_id, threshold=0.9,
    ).max is not None:
        return True
    part = cv2_utils.crop_image_only(bottom, area.rect)
    gray = cv2.cvtColor(part, cv2.COLOR_RGB2GRAY)
    if ctx.tm.match_template(
        gray, 'battle', 'btn_ban_normal_attack', template_type='gray', threshold=0.9,
    ).max is not None:
        return True
    op = ctx.auto_battle_context.auto_op
    if op is None or not op.is_running:
        return False
    bar = ctx.cv_service.run_pipeline('战斗-连携条', bottom, debug_mode=False, timeout=1.0)
    return bar is not None and bar.is_success and len(bar.contours) > 0


def _combat_frame(view: Viewport, tall: np.ndarray) -> tuple[Viewport, np.ndarray]:
    """将等比 sRGB 长图的上、中、下三段无拉伸地放回标准图，间隔连续缩放。"""
    h, w = view.height, view.width
    extra = tall.shape[0] - h
    # battle.yml 的头像和倒计时在上四分之一，终结技、连携与普攻在下三成。
    # 中央保留闪光判定区域。只缩放间隔，避免拼接边缘丢失场景或产生重复坐标。
    rows = (0, h // 4, 3 * h // 8, 5 * h // 8, 7 * h // 10, h)
    offsets = (0, 0, extra // 2, extra // 2, extra, extra)
    mapping = tuple((y, y + d) for y, d in zip(rows, offsets, strict=True))
    result = np.empty((h, w, 3), dtype=np.uint8)
    for (lo, a), (hi, b) in pairwise(mapping):
        if hi - lo == b - a:
            result[lo:hi] = tall[a:b]
        else:
            cv2.resize(tall[a:b], (w, hi - lo), dst=result[lo:hi])
    return replace(view, row_map=mapping), result


def project_frame(ctx: ZContext, view: Viewport, image: np.ndarray) -> tuple[Viewport, np.ndarray]:
    """取前台标准 sRGB 图，返回控制器使用的同帧坐标映射和标准 sRGB 图。"""
    panel = view.centered_panel()
    if view.clipped_bottom or panel is None or view.row_map:
        return view, image
    r = view.content
    fitted = round(view.width * r.height / r.width)
    if fitted <= view.height:
        return view, image
    tall = cv2.resize(image, (view.width, fitted))
    if _battle(ctx, tall[-view.height:]):
        return _combat_frame(view, tall)

    # 暗底手册露出两条世界画面，没有地图的纯黑留边。按逻辑点取整与后台路径一致。
    top = round((panel.content.y1 - r.y1) * view.height / r.height)
    bottom = round((panel.content.y2 - r.y1) * view.height / r.height)
    centered = cv2.resize(image[top:bottom], (view.width, view.height))
    selected = _selected_tabs(ctx, centered)
    if selected == 0:
        # 小窗二次线性缩放可能冲淡选中标签的黄色细笔画。只在资源栏与多项标签都已
        # 确认、却缺失选中标志时重采样，重验同一组证据。多项同时命中仍视为歧义。
        centered = cv2.resize(image[top:bottom], (view.width, view.height), interpolation=cv2.INTER_LANCZOS4)
        selected = _selected_tabs(ctx, centered)
    if selected == 1:
        return panel, centered
    return view, image
