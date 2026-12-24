"""录像店已营业分支的存档画面识别，不提供营业、上架或收取收益的操作。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from one_dragon.base.geometry.point import Point
from zzz_od.macos.background import Action, Blocked, Observation
from zzz_od.macos.background_travel import (
    TravelVision,
    inside_area,
    read_label,
    unique_point,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from one_dragon.base.matcher.ocr.ocr_match_result import OcrMatchResult
    from zzz_od.macos.background import Frame
    from zzz_od.macos.background_vision import BackgroundVision

_DISTRICT = '澄辉坪'
_STORE = '录像店营业点'
_PAGE = '影像店营业'


class RandomPlayVision(TravelVision):
    """录像店模拟到店证据与菜单识别分开。普通大世界的 F 提示不能证明当前交互对象。"""

    destination = Action.VIDEO_STORE
    # 测试仓「地图/传送确认弹窗」的左侧有暗色印刷字，仍须经过底图位置及亮字复核。
    allow_map_print = True

    def __init__(self, vision: BackgroundVision, *, at_store: Callable[[Frame], bool]) -> None:
        super().__init__(vision)
        self._at_store = at_store
        areas = vision.map_service.area_name_map
        self._local: set[str] = set(areas[_DISTRICT].tp_list)
        self._other: set[str] = {
            name for area, data in areas.items() if area != _DISTRICT for name in data.tp_list
        }

    def _map_point(self, hits: list[OcrMatchResult], step: Action) -> Point:
        loader = self.vision.screen_loader
        area = loader.get_area('地图', '主区域名称')
        # 角标和卡面都可能印着「澄辉坪」，只允许它们指向同一张卡片。
        cards = {
            area.matched_click_point(hit.center).tuple()
            for hit in hits if inside_area(hit, area) and read_label(hit) == _DISTRICT
        }
        if len(cards) != 1:
            raise Blocked('district_unconfirmed')
        if step == Action.DISTRICT:
            return Point(*next(iter(cards)))

        # 布亚斯特城区也有同名营业点。必须有本区独有的相邻地名，换区动画中不能混入异区选项。
        row = loader.get_area('地图', '传送点名称')
        labels = {read_label(hit) for hit in hits if inside_area(hit, row)}
        neighbors = (labels & self._local) - self._other - {_STORE}
        if len(neighbors) < 2 or (labels & self._other) - self._local:
            raise Blocked('district_unconfirmed')
        point = unique_point(hits, row, _STORE, 'video_store_unconfirmed')
        return self._card_center(point, 'video_store_unconfirmed')

    def _choice(self, frame: Frame, hits: list[OcrMatchResult]) -> Observation:
        loader = self.vision.screen_loader
        question = loader.get_area(_PAGE, '经营问题')
        punctuation = str.maketrans({',': '，', '(': '（', ')': '）'})
        prompts = [read_label(h).translate(punctuation) for h in hits if inside_area(h, question)]
        if len(prompts) != 1 or prompts[0] not in (question.text, f'嗯呢，嗯呢呢？（{question.text}）'):
            raise Blocked('business_dialog_unconfirmed')

        options = loader.get_area(_PAGE, '右侧选项区域')
        choices = [h for h in hits if inside_area(h, options)]
        if len(choices) != 2:
            raise Blocked('business_options_unconfirmed')
        view = loader.get_area(_PAGE, '查看经营状况')
        leave = loader.get_area(_PAGE, '暂时不用')
        first, second = sorted(choices, key=lambda hit: hit.center.y)
        for hit, area in ((first, view), (second, leave)):
            r = area.rect
            if (
                read_label(hit) != area.text or not inside_area(hit, area)
                or not (r.x1 <= hit.x < hit.x + hit.w <= r.x2 and r.y1 <= hit.y < hit.y + hit.h <= r.y2)
            ):
                raise Blocked('business_options_unconfirmed')
        if first.y + first.h >= second.y:
            raise Blocked('business_options_unconfirmed')
        return Observation('business_dialog', point=frame.view.point(first.center))

    def _at_destination(
        self, frame: Frame, hits: list[OcrMatchResult], step: Action, seen: Observation,
    ) -> Observation:
        if frame.view.clipped_bottom or self.clipped_bottom:
            raise Blocked('store_view_unconfirmed')
        labels = [read_label(hit) for hit in hits]
        if any(label in ('取消', '继续', '退出', '放弃') or label.startswith('是否') for label in labels):
            raise Blocked('business_intervention_required')
        text = ''.join(labels)
        if any(token in text for token in (
            '昨日账本', '开始营业', '准备营业', '选择宣传员', '上架筛选', '推荐上架',
            '确认', '确定', '领取', '购买', '结算', '咨询中', '昨日总收益',
        )):
            raise Blocked('business_intervention_required')
        if step == Action.TALK_TO_CLERK:
            if seen.page in ('unknown', 'loading'):
                return seen
            if seen.page != 'world' or not self._at_store(frame):
                raise Blocked('store_arrival_unverified')
            return Observation('video_store')
        if seen.page != 'unknown':
            raise Blocked('unexpected_store_screen')
        if step == Action.VIEW_BUSINESS:
            return self._choice(frame, hits)
        if step == Action.LEAVE_STORE:
            # 宣传员和录像带子页也会出现「正在营业」，不得用这个词单独决定返回。
            for name in ('经营状况', '正在营业', '留言信息'):
                area = self.vision.screen_loader.get_area(_PAGE, name)
                unique_point(hits, area, area.text, 'business_unconfirmed')
            return Observation('already_open', point=self._back(frame, _PAGE, 'store_exit_unconfirmed'))
        raise Blocked('unknown_store_action')
