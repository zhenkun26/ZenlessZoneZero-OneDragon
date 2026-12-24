"""用本地存档回放已营业路线。不创建真实窗口、输入设备或云会话。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from one_dragon.base.geometry.rectangle import Rect
from zzz_od.macos.background import Action, BackgroundRun, Blocked, Frame, Task
from zzz_od.macos.background_random_play import RandomPlayVision
from zzz_od.macos.window import Viewport

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cv2.typing import MatLike

    from one_dragon.base.screen.screen_area import ScreenArea
    from zzz_od.macos.background_vision import BackgroundVision


@dataclass(frozen=True)
class _Scene:
    sample: tuple[str, str]
    action: Action | None = None
    target: str | None = None


_WORLD = ('大世界', '普通')
_SCENES = (
    _Scene(_WORLD, Action.MAP),
    _Scene(('地图', '区域选择'), Action.DISTRICT, '主区域名称'),
    _Scene(('地图', '选传送点'), Action.VIDEO_STORE, '传送点卡片'),
    _Scene(('地图', '传送确认弹窗'), Action.TELEPORT, '确认'),
    _Scene(_WORLD, Action.TALK_TO_CLERK),
    _Scene(('影像店营业', '查看经营状况-选项'), Action.VIEW_BUSINESS, '查看经营状况'),
    _Scene(('影像店营业', '经营状况'), Action.LEAVE_STORE, '返回'),
    _Scene(_WORLD),
)


class StoreReplay:
    """只有当前画面收到预期操作才换图，反复观察不能自行推进业务。"""

    def __init__(
        self, load: Callable[[str, str], MatLike | None], get_area: Callable[[str, str], ScreenArea | None],
    ) -> None:
        self._load: Callable[[str, str], MatLike | None] = load
        self._get_area: Callable[[str, str], ScreenArea | None] = get_area
        self._images: dict[tuple[str, str], MatLike] = {}
        self._scenes: Iterator[_Scene] = iter(_SCENES)
        self._scene: _Scene = next(self._scenes)
        self._last: Frame | None = None
        self._time: float = 0.0
        bounds = Rect(0, 0, 1920, 1080)
        self._view: Viewport = Viewport(0, bounds, bounds, 1920, 1080)

    def capture(self) -> Frame:
        """只从固定样本读取 sRGB 帧。到店前及返回后缺少实拍，均用普通大世界代替。"""
        sample = self._scene.sample
        if sample not in self._images:
            image = self._load(*sample)
            if image is None or image.shape != (1080, 1920, 3):
                raise Blocked('replay_fixture_unavailable')
            self._images[sample] = image
        image = self._images[sample].copy()
        if sample == _WORLD and self._last is not None:
            # 静态样本没有云帧动画。只模拟场景中部的光照变化，保留全部 HUD 识别条件。
            h, w = image.shape[:2]
            image[3 * h // 8:h // 2, 3 * w // 8:w // 2] ^= 64
        self._time += 0.01
        self._last = Frame(image, self._view, self._time)
        return self._last

    def pause(self, seconds: float) -> None:
        self._time += seconds

    def check(self, frame: Frame | None) -> None:
        if frame is not None and frame is not self._last:
            raise Blocked('stale_frame')

    def at_store(self, frame: Frame) -> bool:
        """只在模拟传送已提交后提供占位证据，不把通用大世界误标为真实营业点。"""
        return self._scene.action == Action.TALK_TO_CLERK and frame is self._last

    def send(self, frame: Frame, action: Action, point: tuple[int, int] | None) -> None:
        self.check(frame)
        if action != self._scene.action or self._scene.action is None:
            raise Blocked('replay_unexpected_action')
        if self._scene.target is None:
            if point is not None:
                raise Blocked('replay_unexpected_target')
        else:
            # 动作名不能代替实际落点。例如「暂时不用」也在右侧选项总区内。
            area = self._get_area(self._scene.sample[0], self._scene.target)
            rect = self._view.visible_area(area.rect) if area is not None else None
            if point is None or rect is None or not (rect.x1 <= point[0] < rect.x2 and rect.y1 <= point[1] < rect.y2):
                raise Blocked('replay_unexpected_target')
        self._last = None
        self._scene = next(self._scenes)


def replay_random_play(
    load: Callable[[str, str], MatLike | None],
    make_vision: Callable[[], BackgroundVision],
) -> dict[str, object]:
    """仅返回回放证据，不能将模拟终点当成用户账号的状态或实机干扰统计。"""
    simulation: dict[str, object] = {
        'simulated': ['world_motion', 'store_arrival', 'input', 'screen_transitions', 'world_return'],
        'actions': [], 'last_screen': 'unverified',
    }
    output: dict[str, object] = {
        'task': Task.RANDOM_PLAY.value, 'mode': 'replay', 'status': 'blocked',
        'input_pairs': 0, 'simulation': simulation,
    }
    run = None
    try:
        vision = make_vision()
        try:
            device = StoreReplay(load, vision.screen_loader.get_area)
            route = RandomPlayVision(vision, at_store=device.at_store)
            run = BackgroundRun(
                device.capture, vision.read, device.send, device.check, device.pause,
                read_random_play=route.read,
            )
            result = run.execute(Task.RANDOM_PLAY)
        finally:
            vision.ocr.cleanup()
        simulation.update(result)
        output['status'] = 'replayed'
    except Blocked as exc:
        output['reason'] = str(exc)
    except Exception as exc:
        output['reason'] = f'replay_failure_{type(exc).__name__}'
    if run is not None:
        simulation.update(actions=run.actions, last_screen=run.page)
    return output
