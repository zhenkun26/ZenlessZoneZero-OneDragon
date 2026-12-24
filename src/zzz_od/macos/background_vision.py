"""只用内置区域、模板和本地 OCR 读取云游戏，不初始化键鼠、插件或应用运行记录。"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import cv2

from one_dragon.base.debug.debug_trace_bus import DebugTraceBus
from one_dragon.base.matcher.ocr.ocr_service import OcrService
from one_dragon.base.matcher.ocr.onnx_ocr_matcher import OnnxOcrMatcher, OnnxOcrParam
from one_dragon.base.matcher.template_matcher import TemplateMatcher
from one_dragon.base.screen import screen_utils
from one_dragon.base.screen.template_loader import TemplateLoader
from one_dragon.base.web.common_downloader import CommonDownloader
from zzz_od.cloud.screens import CloudCvService, CloudScreenContext
from zzz_od.game_data.map_area import MapAreaService
from zzz_od.macos.background import Blocked, Frame, Observation

if TYPE_CHECKING:
    from cv2.typing import MatLike

    from one_dragon.base.geometry.point import Point
    from one_dragon.base.geometry.rectangle import Rect
    from one_dragon.base.matcher.match_result import MatchResultList
    from one_dragon.base.matcher.ocr.ocr_match_result import OcrMatchResult
    from zzz_od.macos.window import Viewport

_TABS = ('目标', '日常', '训练', '作战', '战术')
_CONFIRM_AREAS = (
    ('大世界', '对话框确认'),
    ('地图', '确认'),
    ('快捷手册', '传送确认'),
)
_OVERLAYS = (
    ('云绝区零-闲置断开', '连接中断'),
    ('快捷手册', '活跃度奖励-确认'),
    ('快捷手册', '活跃度奖励-奖励预览'),
)


def _panel(frame: Frame) -> Frame:
    """手册叠加在暗化的大世界上。按宽度还原居中的 16:9 面板及其对应的 sRGB 取景。"""
    v = frame.view
    panel = v.centered_panel()
    if panel is None:
        return frame
    r = v.full_content
    top = round((panel.content.y1 - r.y1) * v.height / r.height)
    bottom = round((panel.content.y2 - r.y1) * v.height / r.height)
    image = cv2.resize(frame.image[top:bottom], (v.width, v.height))
    return Frame(image, panel, frame.started)


def _clipped_point(
    view: Viewport, center: Point, depth: int, area: Rect, *bounds: Rect,
) -> tuple[int, int] | None:
    """双标题栏下，原落点和客户端按缺失高度修正后的落点都必须在同一可见控件内。"""
    pos = view.point(center)
    if pos is None or depth <= 0:
        return None
    x, y = pos
    y -= depth // 2
    if not view.contains(x, y) or not view.contains(x, y + depth):
        return None
    # 取图的左上界允许向下取整，点击不能借此多出半点。按原比例比较，保留右下开边界。
    panel = view.full_content
    col = (x - panel.x1) * view.width
    top = (y - panel.y1) * view.height
    bottom = top + depth * view.height
    for rect in (area, *bounds):
        if not (
            rect.x1 * panel.width <= col < rect.x2 * panel.width
            and rect.y1 * panel.height <= top <= bottom < rect.y2 * panel.height
        ):
            return None
    return x, y


def _resources(words: dict[str, MatchResultList]) -> tuple[int, int, int] | None:
    """手册资源栏从左至右为电量、储蓄电量、以太电池。缺项与真实零值必须可区分。"""
    fields = sorted(
        (hit.center.x, ''.join(word.split()))
        for word, hits in words.items()
        for hit in hits
        if any(c.isdigit() for c in word)
    )
    if len(fields) != 3:
        return None
    (_, charge), (_, reserve), (_, batteries) = fields
    if not re.fullmatch(r'[0-9]{1,3}/240', charge):
        return None
    if not re.fullmatch(r'[0-9]{1,4}', reserve) or not re.fullmatch(r'[0-9]{1,3}', batteries):
        return None
    # 资源栏约定见 docs/game/screens/快捷手册.md，重复读到同一个超限值也不可信。
    if int(reserve) > 2400:
        return None
    return int(charge.split('/')[0]), int(reserve), int(batteries)


class _InstalledOcr(OnnxOcrMatcher):
    """模型加载器内部会再次调用下载入口。即使文件在两次检查之间消失也不联网或解压。"""

    def download(self, *args: object, **kwargs: object) -> bool:
        return CommonDownloader.is_file_existed(self)


class BackgroundVision:
    def __init__(self, ocr: OnnxOcrMatcher) -> None:
        self.ocr = ocr
        self.ocr_service = OcrService(ocr)
        self.screen_loader = CloudScreenContext()
        self.screen_loader.reload()
        self.template_loader = TemplateLoader()
        self.tm = TemplateMatcher(self.template_loader)
        self.map_service = MapAreaService()
        self.map_service.reload()
        self.debug_trace_bus = DebugTraceBus()
        self.cv_service = CloudCvService(self)

    @classmethod
    def local(cls) -> BackgroundVision:
        ocr = _InstalledOcr(OnnxOcrParam(use_gpu=False, det_limit_side_len=1920))
        # ZipDownloader 也会把仅有压缩包当成就绪，后台检查只接受已解压的本地文件。
        if not CommonDownloader.is_file_existed(ocr) or not ocr.init_model():
            raise Blocked('ocr_unavailable')
        return cls(ocr)

    def _words(self, image: MatLike, page: str, area: str) -> list[OcrMatchResult]:
        """只在已建档区域读取 sRGB 图，返回标准图坐标的 OCR 结果。"""
        rect = self.screen_loader.get_area(page, area).rect
        return self.ocr_service.get_ocr_result_list(image=image, rect=rect)

    def _obstructed(self, image: MatLike, *, disconnected: bool = False, teleport: bool = False) -> bool:
        """从 sRGB 图上检查会覆盖底层标志的断开、确认和奖励弹窗。"""
        areas = _OVERLAYS if teleport else (*_OVERLAYS, *_CONFIRM_AREAS)
        for page, name in areas:
            if disconnected and page == '云绝区零-闲置断开':
                continue
            label = self.screen_loader.get_area(page, name).text
            if any(label in ''.join(hit.data.split()) for hit in self._words(image, page, name)):
                return True
        return False

    def check_teleport_obstructions(self, image: MatLike) -> None:
        """全图 OCR 可能漏字。对 sRGB 传送帧独立检查未与地图确认按钮重叠的提示。"""
        if self.check_cloud_screens(image) or screen_utils.is_target_screen(self, image, '云绝区零-首页'):
            raise Blocked('session_unavailable')
        if self._obstructed(image, teleport=True):
            raise Blocked('overlay_detected')
        title = self.screen_loader.get_area('打开游戏', '点击进入游戏')
        if any(title.text in ''.join(hit.data.split()) for hit in self._words(image, '打开游戏', '点击进入游戏')):
            raise Blocked('session_unavailable')

    def _entry(self, frame: Frame, idle: bool, *, guard_title: bool = False) -> Observation:
        """从 sRGB 入场画面排除遮挡，支付或排队弹窗可能完全盖住大厅。"""
        image = frame.image
        # 登录成功和登录游戏服务器中都属于过渡；只有明确的干预提示才中断。
        words = [''.join(hit.data.split()) for hit in self.ocr_service.get_ocr_result_list(image=image)]
        text = ''.join(words)
        if (
            '登录' in words or '确认' in words or '确定' in words
            or any(token in text for token in (
                '请先登录', '登录已失效', '登录状态已过期', '输入手机号', '验证码', '密码登录',
                '登录其他账号', '扫码登录', '扫码成功', '保留登录记录', '排队', '前方人数',
                '时长不足', '支付', '费用确认', '付费', '购买时长', '确认购买', '立即充值',
            ))
        ):
            raise Blocked('manual_confirmation_required')
        if any(value in text for value in ('登录游戏服务器中', '登录成功', '加载配置数据中')):
            return Observation('loading')
        if idle:
            return Observation('idle')
        if screen_utils.is_target_screen(self, image, '云绝区零-首页'):
            return Observation('lobby')
        title = self.screen_loader.get_area('打开游戏', '点击进入游戏').text
        hits = self._words(image, '打开游戏', '点击进入游戏')
        labels = [''.join(item.data.split()) for item in hits]
        titles = [hit.center for hit, label in zip(hits, labels, strict=True) if label == title]
        # 入场需要唯一的区域命中。菜单上即使只有整图提示、重复字样或片段也不能继续操作。
        if guard_title and (
            (title in text and not titles) or len(titles) > 1 or any(title in s and s != title for s in labels)
        ):
            raise Blocked('session_unavailable')
        if len(titles) == 1:
            return Observation('login', point=frame.view.point(titles[0]))
        return Observation('unknown')

    def _book(self, frame: Frame, clipped_menu: Viewport | None) -> Observation | None:
        panel = _panel(frame)
        hits = self._words(panel.image, '快捷手册', 'TAB列表')
        labels = {''.join(hit.data.split()) for hit in hits} & set(_TABS)
        if len(labels) < 2:
            return None
        selected = [
            tab for tab in labels
            if screen_utils.is_target_screen(self, panel.image, f'快捷手册-{tab}')
        ]
        if len(selected) != 1:
            return Observation('unknown')
        if clipped_menu is not None and panel.view != clipped_menu.centered_panel():
            raise Blocked('daily_tab_unconfirmed')
        if panel is not frame:
            if self._obstructed(panel.image):
                raise Blocked('overlay_detected')
            # 暗底手册复原后才读清的入场、付费和奖励提示只能阻断动作，不能用来重连。
            if clipped_menu is not None and (
                self.check_cloud_screens(panel.image) or self._entry(panel, False, guard_title=True).page != 'unknown'
            ):
                raise Blocked('session_unavailable')
        if selected[0] != '日常':
            targets = [hit.center for hit in hits if ''.join(hit.data.split()) == '日常']
            if len(targets) != 1:
                return Observation('handbook')
            if clipped_menu is None:
                point = panel.view.point(targets[0])
            else:
                row = self.screen_loader.get_area('快捷手册', 'TAB列表').rect
                point = _clipped_point(panel.view, targets[0], clipped_menu.clipped_bottom, row)
            return Observation('handbook', point=point)
        result = self.cv_service.run_pipeline('电量检测', panel.image)
        mark = screen_utils.find_template_coord_in_area(self, panel.image, '快捷手册', '活跃度奖励-4')
        return Observation('daily', resources=_resources(result.ocr_result or {}), final_mark=mark is not None)

    def check_cloud_screens(self, image: MatLike) -> bool:
        """从 sRGB 图识别闲置断开，云端赠送和月卡提示始终阻断后续操作。"""
        if any(screen_utils.is_target_screen(self, image, page) for page in (
            '云绝区零-每日登录赠送', '打开游戏-月卡到账',
        )):
            raise Blocked('reward_overlay')
        return screen_utils.is_target_screen(self, image, '云绝区零-闲置断开')

    def read(self, frame: Frame, *, clipped_menu: Viewport | None = None) -> Observation:
        image = frame.image
        idle = self.check_cloud_screens(image)
        if self._obstructed(image, disconnected=idle):
            raise Blocked('overlay_detected')
        # 登录与支付浮层可能保留原来的 HUD 或手册标签，先做否决检查再承认底层画面。
        entry = self._entry(frame, idle, guard_title=clipped_menu is not None)
        if entry.page != 'unknown':
            return entry
        book = self._book(frame, clipped_menu)
        if book is not None:
            return book
        back = screen_utils.find_template_coord_in_area(self, image, '地图', '左上角返回')
        if back is not None:
            # 地图无独占锚点。排除底部传送点，同名 OCR 命中只计一次。
            names = {''.join(hit.data.split()) for hit in self._words(image, '地图', '主区域名称')}
            count = len(names & self.map_service.area_name_map.keys())
            if count >= 3:
                if clipped_menu is None:
                    point = frame.view.point(back.center)
                else:
                    # 地图只信任原始窗口的黑边证据，不对铺满内容组的截图猜测偏移。
                    if frame.view != clipped_menu.centered_panel():
                        raise Blocked('map_unconfirmed')
                    area = self.screen_loader.get_area('地图', '左上角返回')
                    point = _clipped_point(frame.view, back.center, clipped_menu.clipped_bottom, area.rect, back.rect)
                    if point is None:
                        raise Blocked('map_unconfirmed')
                return Observation('map', point=point, regions=count)
        if screen_utils.is_target_screen(self, image, '大世界-普通'):
            return Observation(
                'world',
                can_open_map=screen_utils.find_template_coord_in_area(self, image, '大世界', '地图') is not None,
                can_open_book=screen_utils.find_template_coord_in_area(self, image, '大世界-普通', '快捷手册') is not None,
            )
        return Observation('unknown')
