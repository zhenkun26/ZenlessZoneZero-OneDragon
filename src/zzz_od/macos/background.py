"""后台任务。只接受有画面证据的有限操作，不接入前台控制器或领奖流程。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from collections.abc import Callable

    from zzz_od.macos.window import Viewport


class Blocked(RuntimeError):
    """仅使用固定原因码，避免将系统错误中的窗口信息写入命令输出。"""


class Task(StrEnum):
    STATUS = 'status'
    DAILY = 'daily'
    MAP = 'map'
    SIGNIN = 'signin'
    RANDOM_PLAY = 'random_play'


class Action(StrEnum):
    DISMISS_IDLE = 'dismiss_idle'
    START = 'start_cloud'
    ENTER = 'enter_world'
    MAP = 'open_map'
    BACK = 'map_back'
    BOOK = 'toggle_handbook'
    DAILY = 'select_daily'
    DISTRICT = 'select_district'
    BAKERY = 'select_bakery'
    TELEPORT = 'confirm_teleport'
    INTERACT = 'interact_baker'
    LEAVE = 'leave_bakery'
    VIDEO_STORE = 'select_video_store'
    TALK_TO_CLERK = 'interact_video_clerk'
    VIEW_BUSINESS = 'view_business'
    LEAVE_STORE = 'leave_video_store'


@dataclass(frozen=True)
class Frame:
    """单窗口 sRGB 截图，取景和采集起点随帧传递，OCR 耗时也计入帧龄。"""

    image: np.ndarray
    view: Viewport
    started: float


@dataclass(frozen=True)
class Observation:
    page: str
    # 仅在对应画面识别到唯一的目标时生成，已按该帧的实际取景映射到桌面逻辑点。
    point: tuple[int, int] | None = None
    regions: int = 0
    resources: tuple[int, int, int] | None = None
    final_mark: bool = False
    can_open_map: bool = False
    can_open_book: bool = False


def _changed(first: Frame, second: Frame) -> bool:
    """比较相同取景的 sRGB 内区，排除窗口边沿和微小压缩噪声，仅用作拒绝静帧的条件。"""
    if first.view != second.view or first.image.shape != second.image.shape:
        return False
    h, w = first.image.shape[:2]
    region = np.s_[h // 8:7 * h // 8:5, w // 8:7 * w // 8:5, :3]
    delta = first.image[region].astype(np.int16) - second.image[region]
    return bool(delta.size and np.mean(np.abs(delta) > 8) >= 0.0003)


if TYPE_CHECKING:
    RouteReader = Callable[[Frame, Action, Frame | None], Observation]


class BackgroundRun:
    """单次有限任务。无法确认去向时只观察，不在新的目标上补发旧动作。"""

    def __init__(
        self,
        capture: Callable[[], Frame],
        read: Callable[[Frame], Observation],
        send: Callable[[Frame, Action, tuple[int, int] | None], None],
        check: Callable[[Frame | None], None],
        pause: Callable[[float], None],
        read_signin: RouteReader | None = None,
        read_random_play: RouteReader | None = None,
    ) -> None:
        self._capture = capture
        self._read = read
        self._send = send
        self._check = check
        self._pause = pause
        self._routes: dict[Task, RouteReader | None] = {
            Task.SIGNIN: read_signin, Task.RANDOM_PLAY: read_random_play,
        }
        self._task: Task = Task.STATUS
        self.actions: list[str] = []
        self.page: str = 'unverified'
        self.reconnected: bool = False

    def _observe(
        self, step: Action | None = None, map_source: Frame | None = None,
    ) -> tuple[Frame, Observation]:
        self._check(None)
        frame = self._capture()
        if step is None:
            result = self._read(frame)
        else:
            reader = self._routes.get(self._task)
            if reader is None:
                raise Blocked(f'{self._task.value}_unavailable')
            result = reader(frame, step, map_source)
        self._check(frame)
        self.page = result.page
        return frame, result

    def _act(self, frame: Frame, action: Action, point: tuple[int, int] | None = None) -> None:
        self._check(frame)
        self._send(frame, action, point)
        self.actions.append(action.value)

    def _wait(self, *pages: str) -> tuple[Frame, Observation]:
        for _ in range(6):
            self._pause(0.45)
            frame, result = self._observe()
            if result.page in pages:
                return frame, result
            if result.page in ('idle', 'lobby', 'login'):
                raise Blocked('session_unavailable')
        raise Blocked('transition_unconfirmed')

    def _reconnect(self, page: str) -> tuple[Frame, Observation]:
        """只允许在任务开始时恢复一次。闲置、首页和串流标题各自使用独立证据。"""
        frame, current = self._observe()
        if current.page != page:
            raise Blocked('source_changed')
        if page == 'idle':
            self._act(frame, Action.DISMISS_IDLE)
            self._pause(1.0)
            self._wait('lobby')
            frame, current = self._observe()
        if current.page != 'lobby':
            raise Blocked('lobby_unconfirmed')
        self._act(frame, Action.START)
        entered = False
        for _ in range(45):
            self._pause(0.65)
            frame, current = self._observe()
            if current.page == 'world':
                return frame, current
            if current.page == 'login' and not entered:
                self._pause(0.35)
                fresh, title = self._observe()
                if title.page != 'login' or title.point is None or not _changed(frame, fresh):
                    raise Blocked('title_unconfirmed')
                self._act(fresh, Action.ENTER, title.point)
                entered = True
            elif current.page in ('idle', 'daily', 'handbook', 'map'):
                raise Blocked('unexpected_session')
        raise Blocked('reconnect_timeout')

    def _world(self, task: Task, reconnect: bool) -> Frame:
        first, source = self._observe()
        restoring = reconnect and source.page in ('idle', 'lobby')
        if restoring:
            first, source = self._reconnect(source.page)
        for _ in range(5):
            if source.page != 'world':
                raise Blocked('world_required')
            self._pause(0.35)
            second, current = self._observe()
            if current.page != 'world' or second.view != first.view:
                raise Blocked('source_changed')
            if task in self._routes and (second.started <= first.started or second.image is first.image):
                raise Blocked('source_changed')
            if _changed(first, second):
                self.reconnected = restoring
                if (task == Task.MAP or task in self._routes) and current.can_open_map and source.can_open_map:
                    return second
                if task == Task.DAILY and current.can_open_book and source.can_open_book:
                    return second
                raise Blocked('shortcut_unconfirmed')
            first, source = second, current
        raise Blocked('no_visual_change')

    def _route_pair(
        self, step: Action, page: str, *, map_source: Frame | None = None,
    ) -> tuple[Frame, tuple[int, int] | None]:
        """两次独立采集必须连续命中。仅在传送落地前允许只观察加载画面。"""
        first, before = self._observe(step, map_source)
        interaction = step in (Action.INTERACT, Action.TALK_TO_CLERK)
        if interaction:
            for _ in range(8):
                if before.page not in ('loading', 'unknown'):
                    break
                self._pause(0.55)
                first, before = self._observe(step)
        if before.page != page:
            raise Blocked(f'{step.value}_unconfirmed')
        if map_source is not None and (
            map_source.view != first.view or map_source.started >= first.started
        ):
            raise Blocked('map_source_changed')
        self._pause(0.32)
        second, after = self._observe(step, map_source)
        if (
            second.view != first.view or second.started <= first.started
            or second.image is first.image or after.page != page
        ):
            raise Blocked(f'{self._task.value}_source_changed')
        if interaction:
            # 名字随待机动作浮动。交互用 F，不按名字的坐标点击。
            if not _changed(first, second):
                raise Blocked('no_visual_change')
            return second, None
        if before.point is None or after.point is None:
            raise Blocked(f'{step.value}_unconfirmed')
        # 保守限制每轴的逻辑点漂移，避免菜单还在滚动时沿用旧的点击位置。
        if any(abs(a - b) > 6 for a, b in zip(before.point, after.point, strict=True)):
            raise Blocked(f'{self._task.value}_target_moved')
        return second, after.point

    def _travel(self, world: Frame, destination: Action) -> None:
        """弹窗没有地点名称，必须由本次连续选区、选点引出。"""
        self._act(world, Action.MAP)
        self._pause(1.4)
        district, point = self._route_pair(Action.DISTRICT, 'map')
        self._act(district, Action.DISTRICT, point)
        self._pause(1.4)
        selected, point = self._route_pair(destination, 'map', map_source=district)
        self._act(selected, destination, point)
        self._pause(1.2)
        dialog, point = self._route_pair(Action.TELEPORT, 'teleport', map_source=selected)
        self._act(dialog, Action.TELEPORT, point)
        self._pause(3.5)

    def _signin(self, world: Frame) -> dict[str, object]:
        self._travel(world, Action.BAKERY)
        arrival, _ = self._route_pair(Action.INTERACT, 'baker')
        self._act(arrival, Action.INTERACT)
        self._pause(3.5)
        counter, point = self._route_pair(Action.LEAVE, 'already_claimed')
        self._act(counter, Action.LEAVE, point)
        self._wait('world')
        return {'screen': 'world', 'signin': 'already_claimed', 'reward_claimed': False}

    def _random_play(self, world: Frame) -> dict[str, object]:
        """只核验已营业分支。模拟到店由回放设备注入，不能沿用抽签或通用大世界识别。"""
        self._travel(world, Action.VIDEO_STORE)
        arrival, _ = self._route_pair(Action.TALK_TO_CLERK, 'video_store')
        self._act(arrival, Action.TALK_TO_CLERK)
        self._pause(1.0)
        dialog, point = self._route_pair(Action.VIEW_BUSINESS, 'business_dialog')
        self._act(dialog, Action.VIEW_BUSINESS, point)
        self._pause(1.0)
        counter, point = self._route_pair(Action.LEAVE_STORE, 'already_open')
        self._act(counter, Action.LEAVE_STORE, point)
        self._wait('world')
        return {'screen': 'world', 'business': 'already_open'}

    def execute(self, task: Task, *, reconnect: bool = False) -> dict[str, object]:
        self._task = task
        if task == Task.STATUS:
            if reconnect:
                raise Blocked('status_is_observation_only')
            _, current = self._observe()
            return {'screen': current.page}
        if task == Task.RANDOM_PLAY and reconnect:
            raise Blocked('replay_no_reconnect')
        if task in self._routes and self._routes[task] is None:
            raise Blocked(f'{task.value}_unavailable')
        world = self._world(task, reconnect)
        if task == Task.SIGNIN:
            return self._signin(world)
        if task == Task.RANDOM_PLAY:
            return self._random_play(world)
        data: dict[str, object]
        if task == Task.MAP:
            self._act(world, Action.MAP)
            frame, result = self._wait('map')
            if result.point is None or result.regions < 3:
                raise Blocked('map_unconfirmed')
            data = {'visible_regions': result.regions}
            self._act(frame, Action.BACK, result.point)
        elif task == Task.DAILY:
            self._act(world, Action.BOOK)
            frame, book = self._wait('handbook', 'daily')
            if book.page != 'daily':
                if book.point is None:
                    raise Blocked('daily_tab_unconfirmed')
                self._act(frame, Action.DAILY, book.point)
                frame, book = self._wait('daily')
            self._pause(0.3)
            last, confirmed = self._observe()
            if confirmed.page != 'daily' or frame.view != last.view:
                raise Blocked('daily_changed')
            if book.resources is None or book.resources != confirmed.resources:
                raise Blocked('resources_unconfirmed')
            charge, reserve, batteries = confirmed.resources
            data = {
                'charge': charge, 'reserve_charge': reserve, 'ether_batteries': batteries,
                'last_activity_mark': 'observed' if book.final_mark and confirmed.final_mark else 'unverified',
            }
            self._act(last, Action.BOOK)
        else:
            raise Blocked('unknown_task')
        self._wait('world')
        return {**data, 'screen': 'world'}
