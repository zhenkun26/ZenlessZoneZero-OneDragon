"""复用原有的键位表、按键账本和任务生命周期，只实现前台桌面输入。"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from threading import current_thread, local
from typing import TYPE_CHECKING
from weakref import ref

import ApplicationServices as ax
import Quartz as cg
from pynput import keyboard

from one_dragon.base.controller.controller_base import ControllerBase
from one_dragon.base.controller.drag_timing import DragTiming
from one_dragon.base.controller.pc_button import pc_button_utils
from one_dragon.base.controller.pc_button.keyboard_mouse_controller import (
    KeyboardMouseController,
)
from one_dragon.base.geometry.point import Point
from one_dragon.utils.log_utils import log
from zzz_od.macos.input_gate import (
    Action,
    InputGate,
    InputUnavailable,
    ReleaseUnconfirmed,
    input_action,
    pointer_action,
)
from zzz_od.macos.window import CloudWindow, Viewport, cloud_text_editor

if TYPE_CHECKING:
    from threading import Event

    from cv2.typing import MatLike

    from zzz_od.macos.input_gate import BattleLease


class _CloudKeyboard(keyboard.Controller):
    """业务操作可直接调用 keyboard.type，每个字符都核对前台。"""

    def __init__(self, buttons: MacButtons) -> None:
        super().__init__()
        self.buttons = buttons
        self.require_view = buttons.require_view
        self.gate = buttons.gate

    def _write(self, send: Callable, key: object, native: object) -> None:
        # pynput 的 type/tap 内部可能已按下才失败。先锁死输入，再尝试补偿松键。
        with self.gate.commit():
            if (False, native) in self.buttons._owners:
                raise InputUnavailable('文本输入与当前持有的键冲突')
            try:
                send(key)
                return
            except Exception as exc:
                self.gate.faulted = True
                self.buttons._owners[False, native] = self.gate.current
                cause = exc
        self.buttons.suspend()
        raise ReleaseUnconfirmed('文本输入结果未确认') from cause

    @input_action
    def type(self, string: str, interval: float = 0) -> None:
        if not string:
            return
        editor = cloud_text_editor(self.require_view())

        def require_target():
            view = self.require_view()
            if cloud_text_editor(view) != editor:
                raise InputUnavailable('原生编辑器焦点已变化，输入中断')

        for char in string:
            require_target()
            self._write(super().type, char, pc_button_utils.get_keyboard_button(char))
            if interval:
                time.sleep(interval)
        if editor is not None:
            # Return 将原生编辑器中的文字送回当前游戏输入框。
            require_target()
            self._write(self.tap, keyboard.Key.enter, keyboard.Key.enter)


class MacButtons(KeyboardMouseController):
    """按设备键码登记所有者，拒绝同键重叠。无令牌的显式按住仍由原调用方配对。"""

    def __init__(self, window: CloudWindow, on_reset: Callable[[], None]):
        super().__init__()
        self.window = window
        self._on_reset = on_reset
        self.gate = InputGate()
        self.keyboard = _CloudKeyboard(self)
        self._explicit = local()
        self._owners: dict[tuple[bool, object], Action] = {}

    @property
    def faulted(self) -> bool:
        with self.gate.lock:
            return self.gate.faulted

    @staticmethod
    def _code(key: str) -> tuple[bool, object]:
        native = pc_button_utils.get_button(key)
        if isinstance(native, str):
            raise InputUnavailable('无效按键')
        return pc_button_utils.is_mouse_button(key), native

    def is_held(self, key: str) -> bool:
        with self.gate.lock:
            return self._code(key) in self._owners

    @property
    def has_held_inputs(self) -> bool:
        with self.gate.lock:
            return bool(self._owners)

    def _up(self, code: tuple[bool, object]) -> None:
        """仅在设备返回成功后删除账目，失败项留给下一次清理。"""
        mouse, native = code
        device = self.mouse if mouse else self.keyboard
        device.release(native)
        if mouse and self._owners[code] is self.gate.pointer and self._owners[code].owns_button_pointer:
            self.gate.pointer = None
        del self._owners[code]

    def release_battle(self, lease: BattleLease, command: Event | None = None) -> None:
        """清理只能松开这次移交实际按下的键，禁止旧执行器按键名释放新持有者。"""
        with self.gate.lock:
            try:
                for code, owner in reversed(tuple(self._owners.items())):
                    if owner.lease is lease and (command is None or owner.command is command):
                        self._up(code)
                        held = getattr(self._explicit, 'held', {})
                        if held.get(code) is owner:
                            del held[code]
                return
            except Exception as exc:
                self.gate.faulted = True
                failure = exc
        self._drain(suspend=True)
        raise ReleaseUnconfirmed('战斗按键释放失败，输入已锁定') from failure

    def _drain(self, *, suspend: bool = False, close: bool = False,
               expected: int | None = None) -> bool:
        errors = []
        with self.gate.lock:
            if expected is not None and self.gate.generation != expected:
                return False
            self.gate.generation += 1
            if self.gate.battle is not None:
                self.gate.battle.revoke()
                self.gate.battle = None
            self.gate.cleaning += 1
            self.gate.pointer = None
            self.gate.suspended |= suspend
            self.gate.closed |= close
            for code in reversed(tuple(self._owners)):
                try:
                    self._up(code)
                except Exception as exc:
                    errors.append(exc)
            if errors:
                self.gate.faulted = True
        # 清理移动标记和窗口缓存时不持设备锁，清理完成前仍禁止新动作。
        try:
            self._on_reset()
        except Exception:
            with self.gate.lock:
                self.gate.faulted = True
            raise
        finally:
            with self.gate.lock:
                self.gate.cleaning -= 1
        if errors:
            raise ReleaseUnconfirmed(f'{len(errors)} 个按键未确认释放，禁止接管') from errors[0]
        return True

    def reset(self) -> None:
        self._drain()

    def reset_if_current(self, generation: int) -> bool:
        return self._drain(expected=generation)

    def suspend_if_generation(self, expected: int) -> bool:
        return self._drain(suspend=True, expected=expected)

    def suspend(self) -> None:
        self._drain(suspend=True)

    def shutdown(self) -> None:
        self._drain(close=True)

    def resume(self) -> None:
        with self.gate.lock:
            if self._owners or self.gate.faulted or self.gate.closed or self.gate.cleaning:
                raise ReleaseUnconfirmed('输入未清理或控制器已关闭，不能恢复')
            # 暂停期间发起的预览也不能在恢复后清理新按键。
            self.gate.generation += 1
            self.gate.resume_generation = self.gate.generation
            self.gate.suspended = False

    def require_view(self) -> Viewport:
        with self.gate.action() as action:
            try:
                if action.lease is None:
                    view = self.window.input_view()
                else:
                    # 战斗线程只消费任务线程已确认的画面，不能用隐式截图自行延长许可。
                    target = self.window.layout(foreground=True)
                    view = action.lease.view if target == action.lease.target else None
            except Exception:
                self._drain(expected=action.generation)
                raise
            with self.gate.commit():
                if view is not None and (action.view is None or action.view == view):
                    action.view = view
                    return view
            self._drain(expected=action.generation)
            raise InputUnavailable('云·绝区零不在前台或窗口已变化，已停止输入')

    def press(
        self, key: str, press_time: float | None = None, *,
        target: tuple[int, int] | None = None,
    ) -> None:
        # 跨调用的显式按住按发起线程保存令牌，旧线程不能释放接管者的同名键。
        outer = self.gate.current
        with self.gate.action() as action:
            view = self.require_view()
            code = self._code(key)
            mouse, native = code
            device = self.mouse if mouse else self.keyboard
            try:
                with self.gate.commit():
                    if code in self._owners:
                        raise InputUnavailable('按键已由其他动作持有')
                    if mouse:
                        if self.gate.pointer is not None and self.gate.pointer is not action:
                            raise InputUnavailable('指针正在执行其他操作')
                        x, y = self.mouse.position
                        r = view.content
                        if not (r.x1 <= x < r.x2 and r.y1 <= y < r.y2):
                            raise InputUnavailable('鼠标在云游戏内容区之外')
                        # require_view 可能等待新帧。用最终按下前的位置重验同一目标。
                        if target is not None and not _at_target((x, y), target):
                            raise InputUnavailable('鼠标已离开云游戏目标位置')
                    if press_time is None and outer is None:
                        action.explicit = True
                        if not hasattr(self._explicit, 'held'):
                            self._explicit.held = {}
                        self._explicit.held[code] = action
                    if mouse and self.gate.pointer is None:
                        self.gate.pointer = action
                        action.owns_button_pointer = True
                    self._owners[code] = action
                    device.press(native)
            except InputUnavailable:
                raise
            except Exception:
                self._drain(expected=action.generation)
                raise
            if press_time is not None:
                try:
                    if action.command is None:
                        time.sleep(press_time)
                    else:
                        action.command.wait(press_time)
                finally:
                    if action.lease is not None and action.command is not None and action.command.is_set():
                        self.release_battle(action.lease, action.command)
                    else:
                        self.release(key)
                # 暂停时按键可能已被提前释放，不能继续执行依赖完整按压时长的交互。
                with self.gate.lock:
                    self.gate.check()

    def release(self, key: str) -> None:
        code = self._code(key)
        with self.gate.lock:
            owner = self._owners.get(code)
            # 运行槽已同步松键后，退出线程仍会逐键清理。空账目无需访问设备。
            if owner is None:
                getattr(self._explicit, 'held', {}).pop(code, None)
                return
            self.gate.check_worker()
            token = self.gate.current
            if token is None:
                token = getattr(self._explicit, 'held', {}).pop(code, None)
            if token is not owner and (token is not None or not owner.explicit):
                return
            if token is None:
                # 无配对按下的跨线程释放无法证明归属，进入故障清理，避免永久卡键。
                failure = RuntimeError('显式释放缺少同线程按下凭据')
            else:
                try:
                    self._up(code)
                    return
                except Exception as exc:
                    failure = exc
            self.gate.faulted = True
        self._drain(suspend=True)
        raise ReleaseUnconfirmed('设备首次松键失败，禁止自动恢复') from failure

    def tap(self, key: str) -> None:
        self.press(key, self.key_press_time)

    @input_action
    def tap_combo(self, keys: list[str]) -> None:
        # 父类的 finally 会吞掉松键失败，Mac 必须向运行层报告。
        with ExitStack() as stack:
            for index, key in enumerate(keys):
                if key is None:
                    continue
                self.press(key)
                stack.callback(self.release, key)
                if index < len(keys) - 1:
                    time.sleep(self.combo_press_time)
            if keys:
                time.sleep(self.key_press_time)


def _at_target(position: tuple[int, int], target: tuple[int, int]) -> bool:
    return abs(position[0] - target[0]) <= 3 and abs(position[1] - target[1]) <= 3


class MacController(ControllerBase):
    # 大世界会锁定鼠标。N 打开普通传送列表，M 打开另一个立体地图。
    _world_shortcuts = {
        'menu': 'esc',
        'map': 'n',
        'map_3d': 'm',
        'minimap': 'tab',
        'compendium': 'f2',
        'function_menu': '`',
    }
    supports_clipboard = False
    # 台前调度可能短暂移除云窗口。游戏节点须等到新帧才能识别和操作。
    retry_on_missing_frame = True
    background_mode = False
    screenshot_method = 'screencapture'

    def __init__(
        self, screenshot_method: str, standard_width: int, standard_height: int
    ):
        super().__init__()
        self.standard_width, self.standard_height = standard_width, standard_height
        self.game_win = CloudWindow(standard_width, standard_height)
        self.keyboard_controller = MacButtons(self.game_win, self._on_input_reset)
        self.btn_controller = self.keyboard_controller
        self._last_shortcut = None
        self._start_press_unconfirmed: bool = False
        self._battle_frame: tuple[ref[MatLike], int, int] | None = None

    @property
    def gate(self) -> InputGate:
        return self.btn_controller.gate

    def _on_input_reset(self) -> None:
        # 前进键随账本一起释放，下次 start_moving_forward 必须重新按下。
        self.is_moving = False
        self._battle_frame = None
        self.game_win.invalidate_capture()

    @property
    def cloud_window(self) -> CloudWindow:
        return self.game_win

    def set_window_title(self, new_title: str):
        """云游戏按应用标识定位，现有项目的本地窗口标题不适用。"""

    def init_game_win(self) -> bool:
        return self.game_win.is_win_valid

    def init_before_context_run(self) -> bool:
        self.run_start_error = None
        if (
            not ax.AXIsProcessTrusted()
            or not cg.CGPreflightPostEventAccess()
            or not cg.CGPreflightScreenCaptureAccess()
        ):
            self.run_start_error = '缺少辅助功能或屏幕录制权限，请给启动一条龙的应用授权'
            log.error(self.run_start_error)
            return False
        self.btn_controller.reset()
        self._last_shortcut = None
        self._start_press_unconfirmed = False
        if not self.game_win.is_win_valid:
            if self.game_win.is_client_absent:
                return True
            self.run_start_error = '云·绝区零已运行，窗口已最小化或无法确认，未启动任务'
        elif not self.game_win.active():
            self.run_start_error = '无法激活云·绝区零，请确认游戏窗口在当前桌面可见且没有弹窗'
        else:
            return True
        log.error(self.run_start_error)
        return False

    @property
    def is_game_window_ready(self) -> bool:
        return self.game_win.is_win_valid

    def active_window(self) -> None:
        # 恢复通知与手动输入可能晚于失焦。只有显式启动或入场能激活已确认的窗口。
        if self.game_win.layout(foreground=True) is None:
            raise InputUnavailable('云·绝区零不在前台，请手动切回游戏')

    def cleanup_after_app_shutdown(self):
        self.btn_controller.shutdown()

    def close_game(self):
        self.btn_controller.reset()
        self.game_win.close()

    def screenshot(self, independent: bool = False) -> tuple[float, MatLike | None]:
        """只关联运行线程刚得到的脱敏 RGB 帧。预览、复制或历史截图都不能转授战斗输入。"""
        generation = self.gate.generation
        stamp, frame = super().screenshot(independent)
        if self.gate.worker is current_thread():
            ticket = self.game_win.published_frame() if frame is not None else None
            self._battle_frame = (ref(frame), generation, ticket[0]) if ticket is not None else None
        return stamp, frame

    def battle_target(self, frame: MatLike) -> tuple[int, Viewport, Viewport, float]:
        """核对当前 RGB 对象和两次采样间的窗口身份。不得在此处隐式刷新或激活。"""
        saved = self._battle_frame
        ticket = self.game_win.published_frame()
        if (
            saved is None or saved[0]() is not frame or ticket is None or ticket[0] != saved[2]
            or self.game_win.layout(foreground=True) != ticket[1]
            or self.game_win.published_frame() != ticket
        ):
            raise InputUnavailable('当前窗口没有与战斗识别对应的有效画面')
        with self.gate.lock:
            if self.gate.worker is not current_thread() or saved[1] != self.gate.generation:
                raise InputUnavailable('战斗画面不属于当前运行线程')
            return saved[1], ticket[1], ticket[2], ticket[3]

    def get_screenshot(self, independent: bool = False):
        generation = self.gate.generation
        image = self.game_win.capture()
        if generation != self.gate.generation:
            return None
        if image is None:
            if not self.btn_controller.reset_if_current(generation):
                return None
            generation += 1
            if not self.game_win.is_win_valid:
                return None
            # 台前调度切换和窗口动画会短暂撤下画面；业务节点需要一帧新的截图。
            deadline = time.monotonic() + 2
            while image is None and time.monotonic() < deadline:
                time.sleep(0.15)
                image = self.game_win.capture()
                if generation != self.gate.generation:
                    return None
        if image is not None:
            # 云大厅顶部的通行证标识位于游戏内 UID 遮罩之外。
            image[:24, 1680:] = 0
        return image

    def enable_keyboard(self):
        self.btn_controller = self.keyboard_controller

    def enable_foreground_mode(self):
        self.enable_keyboard()

    def enable_background_mode(self, gamepad_type='xbox'):
        raise RuntimeError('macOS 云游戏仅支持前台键鼠，请关闭后台模式')

    def enable_xbox(self):
        self.enable_background_mode()

    def enable_ds4(self):
        self.enable_background_mode()

    def btn_tap(self, key: str):
        self.btn_controller.tap(key)

    def btn_press(self, key: str, press_time: float | None = None):
        self.btn_controller.press(key, press_time)

    def btn_release(self, key: str):
        self.btn_controller.release(key)

    @property
    def center_point(self) -> Point:
        return Point(self.standard_width // 2, self.standard_height // 2)

    def _target(self, view: Viewport, pos: Point | None):
        if pos is not None:
            return view.point(pos)
        x, y = self.btn_controller.mouse.position
        r = view.content
        return (x, y) if r.x1 <= x < r.x2 and r.y1 <= y < r.y2 else None

    @contextmanager
    def _mouse_down(self, view, point):
        device = self.btn_controller.mouse
        if self.btn_controller.require_view() != view:
            raise InputUnavailable('移动前窗口发生变化')
        with self.gate.commit():
            device.position = point
        time.sleep(0.035)
        if self.btn_controller.require_view() != view:
            raise InputUnavailable('鼠标按下前窗口发生变化')
        if not _at_target(device.position, point):
            raise InputUnavailable('鼠标没有到达云游戏目标位置')
        self.btn_controller.press('mouse_left', target=point)
        try:
            yield
        finally:
            self.btn_release('mouse_left')

    def click(self, pos=None, press_time=0.1, pc_alt=False, gamepad_key=None) -> bool:
        try:
            return self._click(pos, press_time, pc_alt, gamepad_key)
        except InputUnavailable as exc:
            log.debug('云游戏未执行点击：%s', exc)
            return False

    def _press_cloud_start(self, view: Viewport, pos: Point, point: tuple[int, int]) -> bool | None:
        """仅在云大厅已识别的开始区域使用 AX。None 表示其余操作沿用游戏输入。"""
        session = getattr(self, 'cloud_session', None)
        if session is None:
            return None
        loader = session.ctx.screen_loader
        if loader.current_screen_name != '云绝区零-首页':
            return None
        area = loader.get_area('云绝区零-首页', '开始游戏')
        if area is None:
            return False
        rect = area.rect
        if not (rect.x1 <= pos.x < rect.x2 and rect.y1 <= pos.y < rect.y2):
            return None
        if self._start_press_unconfirmed:
            return False
        button = self.game_win.native_button(view, point, area.text)
        if button is None:
            log.warning('无法核对云客户端开始按钮，已取消本次点击')
            return False
        # AX 超时也可能已经生效。此时禁止补发鼠标或再次提交，下一帧由云会话判定去向。
        with self.gate.commit():
            self._start_press_unconfirmed = True
            error = ax.AXUIElementPerformAction(button, 'AXPress')
            if error:
                log.warning('云客户端开始按钮未确认，辅助功能返回 %s', error)
                return False
            self._start_press_unconfirmed = False
        log.info('已通过辅助功能请求开始游戏，等待云会话画面')
        return True

    @pointer_action
    def _click(self, pos, press_time, pc_alt, gamepad_key) -> bool:
        view = self.btn_controller.require_view()
        target = self._target(view, pos)
        if target is None:
            return False
        if pos is not None and not pc_alt and gamepad_key is None and press_time == 0.1:
            pressed = self._press_cloud_start(view, pos, target)
            if pressed is not None:
                return pressed
        if pc_alt and gamepad_key in self._world_shortcuts:
            now = time.monotonic()
            previous = self._last_shortcut
            if previous is None or previous[0] != gamepad_key or now - previous[1] > 8:
                self.btn_press(self._world_shortcuts[gamepad_key], 0.1)
                with self.gate.commit():
                    self._last_shortcut = (gamepad_key, now)
                return True
            # 同一 HUD 入口仍然可见。使用匹配到的按钮重新聚焦云画面。
            self._last_shortcut = None
        if pc_alt:
            self.btn_press('alt')
        try:
            if pc_alt:
                time.sleep(0.2)
            with self._mouse_down(view, target):
                time.sleep(max(0.04, press_time or 0))
        finally:
            if pc_alt:
                self.btn_release('alt')
        return True

    @pointer_action
    def drag_to(
        self, end: Point, start=None, duration=0.5, *, timing: DragTiming | None = None
    ):
        view = self.btn_controller.require_view()
        a, b = self._target(view, start), view.point(end)
        if a is None or b is None:
            raise ValueError('拖动位置超出云游戏内容区')
        t = timing or DragTiming(0, max(0.1, duration - 0.2), 0.2)
        try:
            self._drag(view, a, b, t)
        except InputUnavailable as exc:
            raise InputUnavailable('拖动期间窗口发生变化或操作已取消') from exc

    def _drag(self, view: Viewport, a: tuple[int, int], b: tuple[int, int], t: DragTiming) -> None:
        with self._mouse_down(view, a):
            time.sleep(t.press_wait)
            begin = time.monotonic()
            while True:
                if (
                    not self.btn_controller.is_held('mouse_left')
                    or self.btn_controller.require_view() != view
                ):
                    raise RuntimeError('拖动期间窗口发生变化')
                ratio = min(1, (time.monotonic() - begin) / max(0.1, t.move_duration))
                with self.gate.commit():
                    self.btn_controller.mouse.position = (
                        round(a[0] + (b[0] - a[0]) * ratio),
                        round(a[1] + (b[1] - a[1]) * ratio),
                    )
                if ratio == 1:
                    break
                time.sleep(0.01)
            time.sleep(t.release_wait)
            if not self.btn_controller.is_held('mouse_left'):
                raise RuntimeError('拖动结束前鼠标已松开，拖动中断')

    @pointer_action
    def mouse_move(self, game_pos: Point):
        point = self.btn_controller.require_view().point(game_pos)
        if point is None:
            raise ValueError('鼠标位置超出云游戏内容区')
        with self.gate.commit():
            self.btn_controller.mouse.position = point

    @pointer_action
    def move_mouse_relative(self, dx: float, dy: float):
        # 云客户端读取每帧的相对位移。绝对光标到达窗口边界后仍须允许继续转向。
        dx, dy = round(dx), round(dy)
        steps = math.ceil(max(abs(dx), abs(dy)) / 30)
        if not steps:
            return
        view = self.btn_controller.require_view()
        center = view.point(self.center_point)
        last_x = last_y = 0
        for i in range(1, steps + 1):
            if i > 1:
                time.sleep(1 / 60)
                if self.btn_controller.require_view() != view:
                    raise RuntimeError('转向期间云游戏窗口发生变化')
            x, y = round(dx * i / steps), round(dy * i / steps)
            event = cg.CGEventCreateMouseEvent(None, cg.kCGEventMouseMoved, center, 0)
            cg.CGEventSetIntegerValueField(event, cg.kCGMouseEventDeltaX, x - last_x)
            cg.CGEventSetIntegerValueField(event, cg.kCGMouseEventDeltaY, y - last_y)
            with self.gate.commit():
                cg.CGEventPost(cg.kCGHIDEventTap, event)
            last_x, last_y = x, y

    @pointer_action
    def scroll(self, down: int, pos=None):
        view = self.btn_controller.require_view()
        target = self._target(view, pos)
        if target is None:
            raise ValueError('滚动位置超出云游戏内容区')
        with self.gate.commit():
            self.btn_controller.mouse.position = target
        # iOS 云窗口把正的滚轮行位移解释为向列表下方浏览。
        # 每个事件代表一格。云窗口会把单个大位移合并为一格。
        for index in range(abs(down)):
            if index:
                time.sleep(0.05)
            if self.btn_controller.require_view() != view:
                raise RuntimeError('滚动期间云游戏窗口发生变化')
            event = cg.CGEventCreateScrollWheelEvent(
                None,
                cg.kCGScrollEventUnitLine,
                1,
                1 if down > 0 else -1,
            )
            cg.CGEventSetLocation(event, target)
            with self.gate.commit():
                cg.CGEventPost(cg.kCGHIDEventTap, event)

    def input_str(self, to_input: str, interval: float = 0.1):
        self.keyboard_controller.keyboard.type(to_input, interval=interval)

    @input_action
    def delete_all_input(self):
        self.btn_controller.require_view()
        self.btn_controller.tap_combo(['cmd', 'a'])
        self.btn_tap('backspace')
