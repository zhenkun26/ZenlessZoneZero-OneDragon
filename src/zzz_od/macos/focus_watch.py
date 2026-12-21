"""仅订阅运行目标的激活变化和会话中断，不读取键鼠、标题或其他应用的内容。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from types import ModuleType

    from zzz_od.macos.run_context import MacRunContext


class FocusWatch:
    def __init__(self, kit: ModuleType, run: MacRunContext, bundle_id: str) -> None:
        self._kit = kit
        self._run = run
        self._target = bundle_id
        self._center = kit.NSWorkspace.sharedWorkspace().notificationCenter()
        self._tokens: list[object] = []
        self._closed = False
        try:
            for name in (
                kit.NSWorkspaceDidDeactivateApplicationNotification,
                kit.NSWorkspaceDidActivateApplicationNotification,
                kit.NSWorkspaceSessionDidResignActiveNotification,
                kit.NSWorkspaceWillSleepNotification,
            ):
                token = self._center.addObserverForName_object_queue_usingBlock_(
                    name, None, None, self._changed,
                )
                if token is None:
                    raise RuntimeError('无法订阅桌面焦点变化')
                self._tokens.append(token)
        except Exception:
            self.close()
            raise

    def _changed(self, note) -> None:
        if self._closed:
            return
        kit = self._kit
        if note.name() in (kit.NSWorkspaceSessionDidResignActiveNotification,
                           kit.NSWorkspaceWillSleepNotification):
            self._run.stop_running()
            return
        app = (note.userInfo() or {}).get(kit.NSWorkspaceApplicationKey)
        if app is None or app.bundleIdentifier() != self._target:
            return
        if note.name() == kit.NSWorkspaceDidActivateApplicationNotification:
            # 用户主动请求恢复后才复核窗口，纯粹的切回不自动发键。
            self._run.resume_if_requested()
        else:
            controller = self._run.ctx.controller
            if controller is not None:
                self._run.pause_if_running(controller, controller.btn_controller.gate.generation)

    def close(self) -> None:
        self._closed = True
        while self._tokens:
            self._center.removeObserver_(self._tokens.pop())
