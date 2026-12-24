"""Mac 云客户端的定向输入。只对已绑定的进程投递菜单事件，不移动或还原系统指针。"""

from __future__ import annotations

import signal
import time
from contextlib import ExitStack, contextmanager
from functools import partial
from typing import TYPE_CHECKING, Any

import AppKit
import ApplicationServices as ax
import Quartz as cg

from zzz_od.macos.background import Action, BackgroundRun, Blocked, Frame, Task
from zzz_od.macos.background_access import CloudAccess
from zzz_od.macos.background_display import (
    DisplayBinding,
    read_displays,
    read_window_edges,
)
from zzz_od.macos.background_signin import SignInVision
from zzz_od.macos.background_vision import BackgroundVision
from zzz_od.macos.window import (
    BUNDLE_ID,
    CloudWindow,
    _application,
    _attr,
    _frame,
    _identified,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from zzz_od.macos.window import Viewport

_DESKTOP = 'com.onedragon.zzz.macos'
_KEYS = {Action.MAP: 0x2D, Action.BOOK: 0x78, Action.INTERACT: 0x03}  # HIToolbox/Events.h 的 N、F2 和 F。
_CLICKS = (Action.BACK, Action.DAILY, Action.ENTER, Action.DISTRICT, Action.BAKERY, Action.TELEPORT, Action.LEAVE)
_FRAME_TTL = 3.0
_RUN_LIMIT = 60.0
_SIGNIN_LIMIT = 120.0


def _pump() -> None:
    # 命令行没有 Qt 事件循环，窗口激活又失焦的通知也必须被处理。
    AppKit.NSRunLoop.currentRunLoop().runUntilDate_(
        AppKit.NSDate.dateWithTimeIntervalSinceNow_(0.005)
    )


def _front_pid() -> int:
    app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
    if app is None or app.processIdentifier() <= 0:
        raise Blocked('unknown_focus')
    return int(app.processIdentifier())


def _cursor() -> tuple[float, float]:
    return tuple(cg.CGEventGetLocation(cg.CGEventCreate(None)))


def _session_ready() -> bool:
    info = cg.CGSessionCopyCurrentDictionary()
    return bool(
        info and info.get(cg.kCGSessionOnConsoleKey) and info.get(cg.kCGSessionLoginDoneKey)
        and not info.get('CGSSessionScreenIsLocked')
    )


def _mouse_event(kind: int, point: tuple[int, int], window_id: int) -> Any:
    # Quartz 使用全局逻辑点，坐标已经经由同帧 Viewport.point 映射。窗口号决定接收窗口。
    event = cg.CGEventCreateMouseEvent(None, kind, point, cg.kCGMouseButtonLeft)
    if event is None:
        raise Blocked('event_unavailable')
    cg.CGEventSetFlags(event, 0)
    if kind != cg.kCGEventMouseMoved:
        cg.CGEventSetIntegerValueField(event, cg.kCGMouseEventClickState, 1)
    for field in (cg.kCGMouseEventWindowUnderMousePointer, cg.kCGMouseEventWindowUnderMousePointerThatCanHandleThisEvent):
        cg.CGEventSetIntegerValueField(event, field, window_id)
    return event


class BackgroundInput:
    def __init__(
        self, window: CloudWindow, busy: Callable[[], bool],
        post: Callable[[int, Any], None], clock: Callable[[], float], sleep: Callable[[float], None],
        *, task: Task = Task.STATUS, bind_display: Callable[[], DisplayBinding] | None = None,
    ) -> None:
        self.window = window
        self.busy = busy
        self.post = post
        self.clock = clock
        self.sleep = sleep
        self.deadline = clock() + (_SIGNIN_LIMIT if task == Task.SIGNIN else _RUN_LIMIT)
        self.task = task
        self._bind_display = bind_display
        self._display: DisplayBinding | None = None
        self.unconfirmed_action: Action | None = None
        self.stopped: str | None = None
        self.target: Viewport
        self.menu_panel: Viewport | None = None
        self.app: Any
        self.root: Any
        self.ax_window: Any
        self.activation_count: int = 0
        self.activated: bool = False
        self.pairs: int = 0
        self.last: Frame | None = None
        self.access: CloudAccess | None = None
        self.metrics: dict[str, bool | int] = {}

    def _cancel(self, _signum: int, _frame_obj: object) -> None:
        self.stopped = 'cancelled'

    def _screen_change(self, _note: Any) -> None:
        # 即使经过切换后屏幕编号及几何均复原，也不能授权已有截图。
        self.stopped = self.stopped or 'display_changed'

    def _notice(self, note: Any) -> None:
        if note.name() != AppKit.NSWorkspaceDidActivateApplicationNotification:
            self.stopped = 'session_interrupted'
            return
        self.activation_count += 1
        app = (note.userInfo() or {}).get(AppKit.NSWorkspaceApplicationKey)
        if app is None:
            self.stopped = 'unknown_focus'
        elif app.bundleIdentifier() == BUNDLE_ID:
            self.activated = True
            self.stopped = 'game_activated'

    def _layout(self) -> Viewport | None:
        allow_clipped = self.task in (Task.SIGNIN, Task.STATUS, Task.MAP, Task.DAILY)
        return _identified(self.window.layout(allow_clipped=allow_clipped))

    def _pin(self) -> None:
        self.app = _application()
        if self.app is None:
            raise Blocked('client_missing_or_ambiguous')
        target = self._layout()
        if target is None or target.pid != self.app.processIdentifier() or not target.window_id:
            raise Blocked('window_not_visible')
        self.target = target
        self.menu_panel = None
        if target.clipped_bottom and self.task in (Task.MAP, Task.DAILY):
            # 地图的黑边和手册的暗底都可能消失。只信任从同一原窗推导的完整面板。
            self.menu_panel = target.centered_panel()
            if self.menu_panel is None:
                raise Blocked('window_not_visible')
        self.root = ax.AXUIElementCreateApplication(target.pid)
        if ax.AXUIElementSetMessagingTimeout(self.root, 0.5):
            raise Blocked('ax_unavailable')
        self.ax_window = self._main_window()

    def _main_window(self) -> Any:
        windows = _attr(self.root, 'AXWindows') or ()
        if any(
            _attr(w, 'AXModal')
            or _attr(w, 'AXRole') in ('AXSheet', 'AXDialog')
            or _attr(w, 'AXSubrole') in ('AXDialog', 'AXSystemDialog', 'AXSheet')
            for w in windows
        ):
            raise Blocked('window_dialog')
        # 菜单栏也可能出现在 AXWindows 中，只允许一个普通游戏主窗口。
        main = [w for w in windows if _attr(w, 'AXSubrole') == 'AXStandardWindow']
        if len(main) != 1 or _frame(main[0]) != self.target.frame:
            raise Blocked('ambiguous_window')
        return main[0]

    def _original_process_alive(self) -> bool:
        # 另一个同名实例出现须拒绝新动作，仍可向未退出的原进程释放按键。
        return (
            not self.app.isTerminated()
            and self.app == AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(self.target.pid)
        )

    def check(self, frame: Frame | None) -> None:
        _pump()
        if self.stopped:
            raise Blocked(self.stopped)
        if not _session_ready() or not ax.AXIsProcessTrusted() or not cg.CGPreflightScreenCaptureAccess():
            raise Blocked('session_or_permission_lost')
        if self.busy() or AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(_DESKTOP):
            raise Blocked('another_runner')
        if not self._original_process_alive() or self.app != _application() or self.app.isHidden():
            raise Blocked('client_changed')
        front = _attr(self.root, 'AXFrontmost')
        if _front_pid() == self.target.pid or front is True:
            self.activated = True
            raise Blocked('game_not_in_background')
        if front is not False:
            raise Blocked('game_not_in_background')
        if (
            self._main_window() != self.ax_window
            or _attr(self.ax_window, 'AXMinimized') is not False
            or _attr(self.ax_window, 'AXSheets')
            or _attr(self.ax_window, 'AXModal')
            or self._layout() != self.target
            or (self.menu_panel is not None and frame is not None and frame.view not in (self.target, self.menu_panel))
        ):
            raise Blocked('target_changed')
        if self._display is not None:
            self._display.check(self.target, self.ax_window)
            if frame is not None:
                view = frame.view
                rect = view.content
                if (
                    view.pid != self.target.pid or view.window_id != self.target.window_id
                    or view.frame != self.target.frame or view.fullscreen != self.target.fullscreen
                    or not self.target.contains(rect.x1, rect.y1)
                    or not self.target.contains(rect.x2 - 1, rect.y2 - 1)
                ):
                    raise Blocked('display_window_changed')
        _pump()
        if self.stopped:
            raise Blocked(self.stopped)
        now = self.clock()
        if now >= self.deadline:
            raise Blocked('deadline')
        if frame is not None and (frame is not self.last or now - frame.started >= _FRAME_TTL):
            raise Blocked('stale_frame')

    @contextmanager
    def watch(self) -> Iterator[None]:
        if self.task == Task.RANDOM_PLAY:
            raise Blocked('replay_only')
        if not ax.AXIsProcessTrusted() or not cg.CGPreflightScreenCaptureAccess():
            raise Blocked('permission_missing')
        center = AppKit.NSWorkspace.sharedWorkspace().notificationCenter()
        with ExitStack() as stack:
            for sig in (signal.SIGINT, signal.SIGTERM):
                old = signal.signal(sig, self._cancel)
                stack.callback(signal.signal, sig, old)
            for name in (
                AppKit.NSWorkspaceDidActivateApplicationNotification,
                AppKit.NSWorkspaceSessionDidResignActiveNotification,
                AppKit.NSWorkspaceWillSleepNotification,
            ):
                token = center.addObserverForName_object_queue_usingBlock_(name, None, None, self._notice)
                if token is None:
                    raise Blocked('observer_unavailable')
                stack.callback(center.removeObserver_, token)
            if self._bind_display is not None:
                # 屏幕配置属于 NSApplication 通知，不会送到工作空间通知中心。
                notifications = AppKit.NSNotificationCenter.defaultCenter()
                observer = notifications.addObserverForName_object_queue_usingBlock_(
                    AppKit.NSApplicationDidChangeScreenParametersNotification, None, None, self._screen_change,
                )
                if observer is None:
                    raise Blocked('display_observer_unavailable')
                stack.callback(notifications.removeObserver_, observer)
                self._display = self._bind_display()
            self._pin()
            self.check(None)
            if self._display is not None:
                self.metrics['display_id'] = self._display.display.display_id
            front, cursor = _front_pid(), _cursor()
            clipboard = AppKit.NSPasteboard.generalPasteboard()
            count = clipboard.changeCount()
            try:
                yield
                self.check(None)
            finally:
                _pump()
                self.metrics.update(
                    game_activation_observed=self.activated,
                    app_activations=self.activation_count,
                    same_front_app=front == _front_pid(),
                    same_cursor_position=cursor == _cursor(),
                    same_clipboard_count=count == clipboard.changeCount(),
                )
                if self.stopped:
                    raise Blocked(self.stopped)

    def capture(self) -> Frame:
        self.last = None
        if self._display is not None:
            self.check(None)
        start = self.clock()
        captured = self.window.capture_pinned(self.target)
        if captured is None:
            raise Blocked('capture_failed')
        view, image = captured
        self.last = Frame(image, view, start)
        self.check(self.last)
        return self.last

    def send(self, frame: Frame, action: Action, point: tuple[int, int] | None) -> None:
        if self.task == Task.RANDOM_PLAY or action in (
            Action.VIDEO_STORE, Action.TALK_TO_CLERK, Action.VIEW_BUSINESS, Action.LEAVE_STORE,
        ):
            raise Blocked('replay_only')
        if action in (Action.DISTRICT, Action.BAKERY, Action.TELEPORT, Action.INTERACT, Action.LEAVE):
            if self.task != Task.SIGNIN:
                raise Blocked('signin_disabled')
        if not cg.CGPreflightPostEventAccess():
            raise Blocked('input_permission_missing')
        view = frame.view
        if self._display is not None:
            self.check(frame)
            view = self._display.input_view(view)
        if action in (Action.START, Action.DISMISS_IDLE):
            if self.access is None:
                raise Blocked('reconnect_disabled')

            def verify() -> None:
                self.check(frame)
                if not cg.CGPreflightPostEventAccess():
                    raise Blocked('input_permission_lost')

            verify()
            self.access.press(view, action, verify)
            self.last = None
            self.check(None)
            return
        if action == Action.ENTER and (self.access is None or Action.START not in self.access.accepted):
            raise Blocked('reconnect_disabled')
        if action in _KEYS and point is None:
            down, up = (cg.CGEventCreateKeyboardEvent(None, _KEYS[action], pressed) for pressed in (True, False))
            if down is None or up is None:
                raise Blocked('event_unavailable')
            for event in (down, up):
                cg.CGEventSetFlags(event, 0)
        elif action in _CLICKS and point is not None:
            wid = self.target.window_id
            if not wid or not view.contains(*point) or not self.target.contains(*point):
                raise Blocked('invalid_point')
            move = _mouse_event(cg.kCGEventMouseMoved, point, wid)
            down = _mouse_event(cg.kCGEventLeftMouseDown, point, wid)
            up = _mouse_event(cg.kCGEventLeftMouseUp, point, wid)
            self.check(frame)
            if not cg.CGPreflightPostEventAccess():
                raise Blocked('input_permission_lost')
            self.post(self.target.pid, move)
            self.sleep(0.15)
        else:
            raise Blocked('unsupported_action')
        self.check(frame)
        if not cg.CGPreflightPostEventAccess():
            raise Blocked('input_permission_lost')
        # 一帧只授权一次按下。即使发生取消也要松开，但绝不能向复用 PID 的新进程补发。
        self.last = None
        self.unconfirmed_action = action
        try:
            self.post(self.target.pid, down)
            # 与 HouHouBakeryApp 的交互时长一致，短按可能被云端合并丢弃。
            self.sleep(0.2 if action == Action.INTERACT else 0.085)
        finally:
            if self._original_process_alive():
                self.post(self.target.pid, up)
                self.pairs += 1
        self.check(None)
        self.unconfirmed_action = None


def run_background(
    task: Task, busy: Callable[[], bool], *, reconnect: bool = False, display: str | None = None,
    configure: Callable[[CloudWindow], None] | None = None,
) -> dict[str, object]:
    """独立命令的装配入口。只在此处注入真实设备，错误只返回受控原因码。"""
    if task == Task.RANDOM_PLAY:
        # 到店交互提示未经实机确认，不能为了回放而查询游戏、窗口权限或云会话。
        return {'task': task.value, 'status': 'blocked', 'reason': 'replay_only', 'input_pairs': 0}

    def bind() -> DisplayBinding:
        if display is None:
            raise Blocked('invalid_display')
        return DisplayBinding(
            display, lambda: read_displays(cg), lambda view, window: read_window_edges(cg, ax, view, window),
        )

    window = CloudWindow(1920, 1080)
    driver = BackgroundInput(
        window, busy, cg.CGEventPostToPid, time.monotonic, time.sleep,
        task=task, bind_display=bind if display is not None else None,
    )
    run = None
    output: dict[str, object] = {'task': task.value, 'status': 'blocked'}
    try:
        if configure is not None:
            configure(window)
        AppKit.NSApplication.sharedApplication().setActivationPolicy_(AppKit.NSApplicationActivationPolicyProhibited)
        with driver.watch():
            vision = BackgroundVision.local()
            try:
                if reconnect:
                    driver.access = CloudAccess(
                        driver.root, driver.ax_window, vision.screen_loader, ax.AXUIElementPerformAction,
                    )
                signin = SignInVision(vision, clipped_bottom=driver.target.clipped_bottom) if task == Task.SIGNIN else None
                read = vision.read
                if driver.menu_panel is not None:
                    read = partial(vision.read, clipped_menu=driver.target)
                run = BackgroundRun(
                    driver.capture, read, driver.send, driver.check, time.sleep,
                    read_signin=signin.read if signin else None,
                )
                data = run.execute(task, reconnect=reconnect)
            finally:
                vision.ocr.cleanup()
        output.update(status='completed', **data)
    except Blocked as exc:
        output['reason'] = str(exc)
    except Exception as exc:
        output['reason'] = f'failure_{type(exc).__name__}'
    finally:
        if configure is not None:
            window.invalidate_capture()
    if run is not None:
        output.update(actions=run.actions, last_screen=run.page)
    if driver.unconfirmed_action is not None:
        output['unconfirmed_action'] = driver.unconfirmed_action.value
    if reconnect:
        attempted = driver.access is not None and Action.START in driver.access.attempted
        # 此命令可能沿用已连接的会话。未提交「开始游戏」也不能推断云端已经停止计时。
        active = attempted or (run is not None and (
            Action.MAP.value in run.actions or run.page in ('world', 'daily', 'handbook', 'map', 'login')
        ))
        output.update(
            start_attempted=attempted,
            start_acknowledged=driver.access is not None and Action.START in driver.access.accepted,
            reconnected=bool(run and run.reconnected),
            session_may_be_running=True if active else None,
        )
    output.update(input_pairs=driver.pairs, **driver.metrics)
    return output
