"""吼吼饼铺已领取分支的画面证据。只在对应步骤解析下一步所需的控件。"""

from __future__ import annotations

from typing import TYPE_CHECKING

import cv2

from one_dragon.base.screen import screen_utils
from one_dragon.utils import cv2_utils
from zzz_od.macos.background import Action, Blocked, Observation
from zzz_od.macos.background_travel import (
    TravelVision,
    inside_area,
    read_label,
    unique_point,
)

if TYPE_CHECKING:
    from one_dragon.base.geometry.point import Point
    from one_dragon.base.matcher.ocr.ocr_match_result import OcrMatchResult
    from zzz_od.macos.background import Frame

_DISTRICT = '布亚斯特城区'
_BAKERY = '吼吼饼铺'


class SignInVision(TravelVision):
    destination = Action.BAKERY

    def _map_point(self, hits: list[OcrMatchResult], step: Action) -> Point:
        # 云端区域的同名角标和底栏传送点不可混用。先从主区换算所属卡片，再核对底栏。
        loader = self.vision.screen_loader
        area = loader.get_area('地图', '主区域名称')
        district = unique_point(hits, area, _DISTRICT, 'district_unconfirmed')
        if step == Action.DISTRICT:
            point = area.matched_click_point(district)
        else:
            row = loader.get_area('地图', '传送点名称')
            labels = {read_label(hit) for hit in hits if inside_area(hit, row)}
            registered = self.vision.map_service.area_name_map[_DISTRICT].tp_list
            if len(labels.intersection(registered)) < 3:
                raise Blocked('district_unconfirmed')
            point = unique_point(hits, row, _BAKERY, 'bakery_unconfirmed')
            if self.clipped_bottom:
                # 底部被裁切时，文字靠近卡片下缘。点击同一列卡片中央，避开边沿。
                point = self._card_center(point, 'bakery_unconfirmed')
        return point

    def _baker(self, frame: Frame, hits: list[OcrMatchResult]) -> Observation:
        """在 sRGB 大世界帧核对姓名和签到标志。标志用于识别，不作为点击点。"""
        loader = self.vision.screen_loader
        name = loader.get_area('大世界-普通', '交互-吼吼先生')
        unique_point(hits, name, name.text, 'baker_unconfirmed')
        badge = loader.get_area('大世界-普通', '饼铺签到标志')
        local = [hit for hit in hits if inside_area(hit, badge) and read_label(hit) == badge.text]
        if not local:
            # 连写的 IN 在整图 OCR 中易误读为 LN。用实拍落地帧校准的放大倍率复核完整文字。
            crop, _ = cv2_utils.crop_image(frame.image, badge.rect)
            enlarged = cv2.resize(crop, None, fx=1.75, fy=1.75, interpolation=cv2.INTER_CUBIC)
            local = [hit for hit in self.vision.ocr_service.get_ocr_result_list(image=enlarged)
                     if read_label(hit) == badge.text]
        if len(local) != 1:
            raise Blocked('baker_unconfirmed')
        return Observation('baker')

    def _at_destination(
        self, frame: Frame, hits: list[OcrMatchResult], step: Action, seen: Observation,
    ) -> Observation:
        loader = self.vision.screen_loader
        if step == Action.INTERACT and seen.page == 'world':
            return self._baker(frame, hits)
        if step == Action.LEAVE and seen.page == 'unknown':
            # 「集卡兑换」只作界面锚点。不能把「每日可领取一次」或其他签到方式的提示当作完成。
            text = ''.join(read_label(hit) for hit in hits)
            if any(token in text for token in ('每日可领取一次', '查看今天', '点击盲盒', '确认', '确定')):
                raise Blocked('claim_not_verified')
            if not screen_utils.is_target_screen(self.vision, frame.image, _BAKERY):
                raise Blocked('bakery_screen_unconfirmed')
            for name in ('集卡兑换', '今日已领取'):
                area = loader.get_area(_BAKERY, name)
                unique_point(hits, area, area.text, 'claim_not_verified')
            return Observation('already_claimed', point=self._back(frame, _BAKERY, 'bakery_exit_unconfirmed'))
        return seen
