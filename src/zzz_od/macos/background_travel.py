"""后台传送路线共用的地图与弹窗核验。目标由各条固定路线指定。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, ClassVar

import cv2
import numpy as np

from one_dragon.base.geometry.point import Point
from one_dragon.base.screen import screen_utils
from zzz_od.macos.background import Action, Blocked, Observation

if TYPE_CHECKING:
    from one_dragon.base.geometry.rectangle import Rect
    from one_dragon.base.matcher.ocr.ocr_match_result import OcrMatchResult
    from one_dragon.base.screen.screen_area import ScreenArea
    from zzz_od.macos.background import Frame
    from zzz_od.macos.background_vision import BackgroundVision

_MAP_PRINT = ('NEWERIDUSETTLERSGUIDE', 'SURVIVEINAHOLLOW', 'LAREPRODUCE', 'THEINTERNALSP')


def read_label(hit: OcrMatchResult) -> str:
    return ''.join(hit.data.split()).replace('?', '？')


def inside_area(hit: OcrMatchResult, area: ScreenArea) -> bool:
    p, r = hit.center, area.rect
    return r.x1 <= p.x < r.x2 and r.y1 <= p.y < r.y2


def unique_point(hits: list[OcrMatchResult], area: ScreenArea, label: str, reason: str) -> Point:
    matches = [hit.center for hit in hits if inside_area(hit, area) and read_label(hit) == label]
    if len(matches) != 1:
        raise Blocked(reason)
    return matches[0]


class TravelVision(ABC):
    """传送前的同窗、双帧和步骤顺序由 BackgroundRun 约束。"""

    destination: ClassVar[Action]
    allow_map_print: ClassVar[bool] = False

    def __init__(self, vision: BackgroundVision, *, clipped_bottom: int = 0) -> None:
        self.vision = vision
        # 布局取自绑定时的原生窗口。地图有留边，单看归一化后的帧无法区分两种布局。
        self.clipped_bottom = clipped_bottom

    @abstractmethod
    def _map_point(self, hits: list[OcrMatchResult], step: Action) -> Point:
        """只从普通地图的对应区域选取本路线的唯一目标。"""

    @abstractmethod
    def _at_destination(
        self, frame: Frame, hits: list[OcrMatchResult], step: Action, seen: Observation,
    ) -> Observation:
        """按已选路线核实到店、交互及离开前的业务画面。"""

    def _card_center(self, point: Point, reason: str) -> Point:
        card = self.vision.screen_loader.get_area('地图', '传送点卡片').rect
        if not (card.x1 <= point.x < card.x2 and card.y1 <= point.y < card.y2):
            raise Blocked(reason)
        return Point(point.x, card.center.y)

    def _back(self, frame: Frame, screen: str, reason: str) -> tuple[int, int]:
        back = screen_utils.find_template_coord_in_area(self.vision, frame.image, screen, '返回')
        if back is None:
            raise Blocked(reason)
        point = back.center
        if self.clipped_bottom:
            # 双标题栏布局下只接受已验证的图标内部落点，不能将坐标挪到可见边缘。
            area = self.vision.screen_loader.get_area(screen, '返回').rect
            point = Point(back.center.x, area.y1 + area.height // 4)
            if not back.y <= point.y < back.y + back.h:
                raise Blocked(reason)
        pos = frame.view.point(point)
        if pos is None:
            raise Blocked(reason)
        return pos

    def read(self, frame: Frame, step: Action, map_source: Frame | None = None) -> Observation:
        if step == Action.TELEPORT:
            return self._teleport(frame, map_source)
        seen = self.vision.read(frame)
        if seen.page in ('idle', 'lobby', 'login'):
            raise Blocked('session_unavailable')
        hits = self.vision.ocr_service.get_ocr_result_list(image=frame.image)
        if step in (Action.DISTRICT, self.destination):
            if seen.page != 'map':
                return seen
            point = self._map_point(hits, step)
            return Observation('map', point=frame.view.point(point))
        return self._at_destination(frame, hits, step, seen)

    def _decoration(self, hit: OcrMatchResult, frame: Frame, source: Frame, line_height: int) -> bool:
        """只剔除有独立图像证据的暗纹。帧均为 sRGB，校准样本见测试仓地图的两张传送确认图。"""
        x, y = int(hit.x), int(hit.y)
        right, bottom = x + int(hit.w), y + int(hit.h)
        loader = self.vision.screen_loader
        body = loader.get_area('地图', '主区域名称').rect
        if not (body.x1 <= x < right <= body.x2 and body.y1 <= y < bottom <= body.y2):
            return False
        value = read_label(hit)
        art = loader.get_area('地图', '传送装饰区').rect
        if art.x1 <= x and right <= art.x2 and art.y1 <= y and bottom <= art.y2:
            if not (self.clipped_bottom or self.allow_map_print):
                return False
            patch = frame.image[y:bottom, x:right]
            fragment = value.replace('"', '')
            return bool(
                patch.size and patch.max() <= 40 and len(fragment) >= 3
                and any(fragment in line for line in _MAP_PRINT)
            )
        # 同一徽标的相同像素会被读成不同字符。只有在已标定位置才能用选点前的图案复核。
        logo = loader.get_area('地图', '传送背景徽标').rect
        if (
            value not in ('0', '口', '20') or y < loader.get_area('地图', '确认').rect.y2
            or x < logo.x1 or right > logo.x2 or y < logo.y1 or bottom > logo.y2
            or hit.h < 2 * line_height
        ):
            return False
        if not self._same_badge(frame, source, hit.rect):
            return False
        if self.clipped_bottom or self.allow_map_print:
            return True
        # 普通饼铺弹窗只接受覆盖徽标主体的候选。窄片段可能避开同一图案其他位置的新提示。
        return (
            x <= logo.center.x < right and y <= logo.center.y < bottom
            and 2 * hit.w >= logo.width and 2 * hit.h >= logo.height
            and self._same_badge(frame, source, logo)
        )

    def _same_badge(self, frame: Frame, source: Frame, rect: Rect) -> bool:
        """比较传送弹窗与选点前同处的 sRGB 徽标。普通窗口还要求有真实遮暗，避免同图副本自证。"""
        patch = frame.image[rect.y1:rect.y2, rect.x1:rect.x2]
        previous = source.image[rect.y1:rect.y2, rect.x1:rect.x2]
        if not patch.size or patch.shape[:2] != (rect.height, rect.width) or patch.max() > 110:
            return False
        if not (self.clipped_bottom or self.allow_map_print) and patch.mean() >= previous.mean():
            return False
        now = cv2.GaussianBlur(patch.astype(np.float32), (0, 0), 3)
        then = cv2.GaussianBlur(previous.astype(np.float32), (0, 0), 6)
        # 去掉各通道的空间均值。同色纯色块只有通道间差异，不能据此证明是同一幅图案。
        for sample in (now, then):
            sample -= sample.mean(axis=(0, 1), keepdims=True)
            deviation = sample.std()
            if deviation < 1:
                return False
            sample /= deviation
        # 整体相似仍可能藏有局部新文字，所以还要检查最大的像素偏差。
        return bool(np.mean(now * then) >= 0.98 and np.max(np.abs(now - then)) < 1)

    def _dialog_points(self, hits: list[OcrMatchResult]) -> dict[str, Point]:
        loader = self.vision.screen_loader
        points: dict[str, Point] = {}
        for name in ('传送询问', '传送取消', '确认'):
            area = loader.get_area('地图', name)
            points[area.text] = unique_point(hits, area, area.text, 'teleport_unconfirmed')
        confirm = loader.get_area('地图', '确认')
        # 地图的搜索框高于按钮，点击还须位于通用对话框的确认行。
        unique_point(hits, loader.get_area('大世界', '对话框确认'), confirm.text, 'teleport_unconfirmed')
        return points

    def _teleport(self, frame: Frame, source: Frame | None) -> Observation:
        # 传送弹窗无地点名。只在本次刚选过目的地时核验，前后取景不可改变。
        self.vision.check_teleport_obstructions(frame.image)
        if (
            source is None or source.started >= frame.started or source.view != frame.view
            or source.image.shape != frame.image.shape or source.image is frame.image
        ):
            raise Blocked('teleport_unconfirmed')
        hits = self.vision.ocr_service.get_ocr_result_list(image=frame.image)
        points = self._dialog_points(hits)
        if len(hits) != 3:
            single_badge = self.destination == Action.BAKERY and len(hits) == 4
            if not (self.clipped_bottom or self.allow_map_print or single_badge):
                raise Blocked('teleport_unconfirmed')
            labels = [h for h in hits if read_label(h) in points]
            if len(labels) != 3:
                raise Blocked('teleport_unconfirmed')
            line_height = max(int(h.h) for h in labels)
            for hit in hits:
                if read_label(hit) not in points and not self._decoration(hit, frame, source, line_height):
                    raise Blocked('teleport_unconfirmed')
            # 原图已逐项核验，再独立提取亮色字，避免仅通过删除 OCR 结果放行。
            bright = self.vision.ocr_service.get_ocr_result_list(image=frame.image, color_range=[[145] * 3, [255] * 3])
            if len(bright) != 3:
                raise Blocked('teleport_unconfirmed')
            other = self._dialog_points(bright)
            if any(
                abs(other[text].x - point.x) > 6 or abs(other[text].y - point.y) > 6
                for text, point in points.items()
            ):
                raise Blocked('teleport_unconfirmed')
        target = frame.view.point(points[self.vision.screen_loader.get_area('地图', '确认').text])
        if target is None:
            raise Blocked('teleport_unconfirmed')
        if self.clipped_bottom:
            target = self._confirm_inset(frame, target)
        return Observation('teleport', point=target)

    def _confirm_inset(self, frame: Frame, target: tuple[int, int]) -> tuple[int, int]:
        """双标题栏下只用两个候选落点都在同一确认按钮内的交集，禁止全局修正坐标。"""
        loader = self.vision.screen_loader
        regions = (loader.get_area('地图', '确认'), loader.get_area('大世界', '对话框确认'))
        x, center = target
        y = center - self.clipped_bottom // 2
        for area in regions:
            rect = frame.view.visible_area(area.rect)
            if (
                rect is None or not rect.x1 + 5 < x < rect.x2 - 5
                or y < rect.y1 + 2 or y + self.clipped_bottom > rect.y2 - 2
            ):
                raise Blocked('teleport_unconfirmed')
        return x, y
