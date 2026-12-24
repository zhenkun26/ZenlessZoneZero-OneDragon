try:
    import sys

    from PySide6.QtCore import Qt, QThread, QTimer, Signal
    from PySide6.QtGui import QCloseEvent
    from PySide6.QtWidgets import QApplication
    from qfluentwidgets import (
        NavigationItemPosition,
        Theme,
        setTheme,
    )

    from one_dragon.base.operation.one_dragon_context import ContextInstanceEventEnum
    from one_dragon.utils import app_utils, os_utils
    from one_dragon.utils.i18_utils import gt
    from one_dragon_qt.services.styles_manager import OdQtStyleSheet
    from one_dragon_qt.view.context_event_signal import ContextEventSignal
    from one_dragon_qt.windows.main_app_window_base import MainAppWindowBase
    from one_dragon_qt.windows.window import PhosTitleBar
    from zzz_od.context.zzz_context import ZContext

    _init_error = None


    class CtxInitRunner(QThread):
        initialized = Signal()

        def __init__(self, ctx: ZContext, window: MainAppWindowBase, parent=None):
            super().__init__(parent)
            self.ctx = ctx
            # 插件扫描在后台执行，设置缓存和导航栈由窗口线程更新。
            self.initialized.connect(window.app_setting_manager.discover_async)

        def run(self):
            self.ctx.init()
            self.initialized.emit()


    class CheckVersionRunner(QThread):

        get = Signal(tuple)

        def __init__(self, ctx: ZContext, parent=None):
            super().__init__(parent)
            self.ctx = ctx

        def run(self):
            launcher_version = app_utils.get_launcher_version()
            code_version = self.ctx.git_service.get_current_version()

            # 区分启动器类型：集成启动器（exe 打包运行）与源码启动器
            launch_tag = '集成' if os_utils.run_in_exe() else '源码'

            versions = (launcher_version, code_version, launch_tag)
            self.get.emit(versions)

    # 定义应用程序的主窗口类
    class AppWindow(MainAppWindowBase):
        titleBar: PhosTitleBar

        def __init__(self, ctx: ZContext, parent=None):
            """初始化主窗口类，设置窗口标题和图标"""
            self.ctx: ZContext = ctx

            # 记录应用启动时间
            import time
            self._app_start_time = time.time()

            MainAppWindowBase.__init__(
                self,
                ctx=ctx,
                win_title=(
                    f'{gt(ctx.project_config.project_name)} '
                    f'{ctx.one_dragon_config.current_active_instance.name}'
                ),
                project_config=ctx.project_config,
                app_icon="logo.ico",
                parent=parent,
            )
            # 主窗口精简标题栏：隐藏左上角标题与右上角版本/下载/反馈（已移至「设置 → 关于与工具」）
            self.titleBar.set_compact_chrome(True)
            self.ctx.listen_event(ContextInstanceEventEnum.instance_active.value, self._on_instance_active_event)
            self._context_event_signal: ContextEventSignal = ContextEventSignal()
            self._context_event_signal.instance_changed.connect(self._on_instance_active_signal)

            self._check_version_runner = CheckVersionRunner(self.ctx)
            self._check_version_runner.get.connect(self._update_version)

            # 延迟发送应用启动事件，等待窗口完全显示
            self._launch_timer = QTimer()
            self._launch_timer.setSingleShot(True)
            self._launch_timer.timeout.connect(self._after_app_launch)
            self._launch_timer.start(2000)  # 2秒后发送，确保UI完全渲染

            if sys.platform == 'win32':
                from one_dragon_qt.overlay.overlay_manager import OverlayManager

                self.overlay_manager = OverlayManager.create(self.ctx, parent=self)
                if self.overlay_manager is not None:
                    self.overlay_manager.start()

        # 继承初始化函数
        def init_window(self):
            screen = QApplication.primaryScreen()
            geometry = screen.availableGeometry()
            w, h = geometry.width(), geometry.height()
            # 默认 16:9 宽屏尺寸以完整展示背景图，同时不超过当前屏幕可用区域
            win_w = min(1280, w)
            win_h = min(720, h)
            self.resize(win_w, win_h)
            self.move(geometry.left() + (w - win_w) // 2, geometry.top() + (h - win_h) // 2)

            # 设置配置ID
            self.setObjectName("PhosWindow")
            self.navigationInterface.setObjectName("NavigationInterface")
            self.stackedWidget.setObjectName("StackedWidget")
            self.titleBar.setObjectName("TitleBar")

            # 布局样式调整
            self.hBoxLayout.setContentsMargins(0, 0, 0, 0)
            self.navigationInterface.setContentsMargins(0, 0, 0, 0)

            # 配置样式
            OdQtStyleSheet.NAVIGATION_INTERFACE.apply(self.navigationInterface)
            OdQtStyleSheet.STACKED_WIDGET.apply(self.stackedWidget)
            OdQtStyleSheet.AREA_WIDGET.apply(self.areaWidget)
            OdQtStyleSheet.TITLE_BAR.apply(self.titleBar)

        def create_sub_interface(self):
            """创建和添加各个子界面"""
            super().create_sub_interface()

            # 主要页面放在导航栏可滚动的中段，否则全部入口的高度会成为窗口的最小高度
            # 首页即「总览」（原「仪表盘」已移除）
            from zzz_od.gui.view.overview.overview_interface import OverviewInterface
            self.overview_interface = OverviewInterface(self.ctx, parent=self)
            self.add_sub_interface(self.overview_interface, position=NavigationItemPosition.SCROLL)

            # 游戏助手
            from zzz_od.gui.view.game_assistant.game_assistant_interface import (
                GameAssistantInterface,
            )
            self.game_assistant_interface = GameAssistantInterface(self.ctx, parent=self)
            self.add_sub_interface(self.game_assistant_interface, position=NavigationItemPosition.SCROLL)

            # 一条龙
            from zzz_od.gui.view.one_dragon.zzz_one_dragon_interface import (
                ZOneDragonInterface,
            )
            self.one_dragon_interface = ZOneDragonInterface(self.ctx, parent=self)
            self.add_sub_interface(self.one_dragon_interface, position=NavigationItemPosition.SCROLL)

            # 应用运行
            from zzz_od.gui.view.standalone.zzz_standalone_app_interface import (
                ZStandaloneAppInterface,
            )
            self.standalone_interface = ZStandaloneAppInterface(self.ctx, parent=self)
            self.add_sub_interface(self.standalone_interface, position=NavigationItemPosition.SCROLL)

            # 画中画
            if sys.platform == 'win32':
                from one_dragon_qt.widgets.pip_button import PipButton
                self.pip_btn = PipButton(self.ctx, parent=self)
                self.add_nav_widget(self.pip_btn, position=NavigationItemPosition.SCROLL)

            # 帮助文档（内嵌三栏阅读器）
            from one_dragon_qt.view.help_interface import HelpInterface
            self.help_interface = HelpInterface(
                self.ctx,
                parent=self,
                guides=('tools/macos/README.md',) if sys.platform == 'darwin' else (),
                public_docs=('game/gameplay/',),
            )
            self.add_sub_interface(
                self.help_interface,
                position=NavigationItemPosition.BOTTOM,
            )

            # 点赞
            from one_dragon_qt.view.like_interface import LikeInterface
            self.add_sub_interface(
                LikeInterface(self.ctx, parent=self),
                position=NavigationItemPosition.BOTTOM,
            )

            # 开发工具
            from zzz_od.gui.view.devtools.app_devtools_interface import (
                AppDevtoolsInterface,
            )
            self.devtools_interface = AppDevtoolsInterface(self.ctx, parent=self)
            self.add_sub_interface(
                self.devtools_interface,
                position=NavigationItemPosition.BOTTOM,
            )

            # 插件总入口，紧挨在资源管理上面
            from one_dragon_qt.view.plugin.plugin_interface import (
                PluginInterface,
            )
            self.plugin_interface = PluginInterface(self.ctx, self.plugin_cover_service, parent=self)
            self.add_sub_interface(
                self.plugin_interface,
                position=NavigationItemPosition.BOTTOM,
            )

            # 资源管理
            from one_dragon_qt.view.resource_manager_interface import (
                ResourceManagerInterface,
            )
            self.add_sub_interface(
                ResourceManagerInterface(
                    self.ctx,
                    self.download_queue,
                    parent=self,
                ),
                position=NavigationItemPosition.BOTTOM,
            )

            # 多账号管理
            from zzz_od.gui.view.accounts.app_accounts_interface import (
                AccountsInterface,
            )
            self.add_sub_interface(
                AccountsInterface(self.ctx, parent=self),
                position=NavigationItemPosition.BOTTOM,
            )

            # 设置
            from zzz_od.gui.view.setting.app_setting_interface import (
                AppSettingInterface,
            )
            self.add_sub_interface(
                AppSettingInterface(self.ctx, parent=self),
                position=NavigationItemPosition.BOTTOM,
            )

            self._init_backdrop()

            # 连接导航变化信号
            self.stackedWidget.currentChanged.connect(self._on_navigation_changed)

        def _init_backdrop(self) -> None:
            """总览、游戏助手、一条龙与应用运行共用同一份背景。"""
            from zzz_od.gui.background_download import BackgroundImageDownloader
            from zzz_od.gui.page_backdrop import PageBackdrop

            task_pages = (self.game_assistant_interface, self.one_dragon_interface, self.standalone_interface)
            for page in task_pages:
                page.set_backdrop_mode(True)
            self._backdrop_pages = (self.overview_interface, *task_pages)
            self.page_backdrop = PageBackdrop(
                self.ctx, self.areaWidget, self.stackedWidget, BackgroundImageDownloader,
            )
            self.page_backdrop.set_active(self.stackedWidget.currentWidget() in self._backdrop_pages)

        def _on_navigation_changed(self, index):
            """导航变化时的处理"""
            self._last_stack_idx = index
            current = self.stackedWidget.currentWidget()
            self.page_backdrop.set_active(current in self._backdrop_pages)
            if current is self.overview_interface:
                self.check_resource_updates()

        def _apply_developer_mode_visibility(self) -> None:
            """刷新绝区零开发工具导航和通用高级控件。"""
            super()._apply_developer_mode_visibility()
            if hasattr(self, 'devtools_interface'):
                nav_widget = self.navigationInterface.widget(
                    self.devtools_interface.objectName()
                )
                if nav_widget is not None:
                    nav_widget.setVisible(self.ctx.env_config.developer_mode)

        def _on_instance_active_event(self, event) -> None:
            """
            切换实例后 更新title 这是context的事件 不能更新UI
            :return:
            """
            self._context_event_signal.instance_changed.emit()

        def _on_instance_active_signal(self) -> None:
            """
            切换实例后 更新title 这是Signal 可以更新UI
            :return:
            """
            project_name = gt(self.ctx.project_config.project_name)
            instance_name = self.ctx.one_dragon_config.current_active_instance.name
            self.setWindowTitle(f'{project_name} {instance_name}')

        def _update_version(self, versions: tuple[str, str, str]) -> None:
            """
            更新版本显示
            @param versions: (启动器版本, 代码版本, 启动器类型tag)
            @return:
            """
            self.titleBar.setLauncherVersion(versions[0])
            self.titleBar.setCodeVersion(versions[1])
            self.titleBar.setLaunchTag(versions[2])
            self.overview_interface.refresh_snapshot()

        def _check_first_run(self):
            """首次运行时显示防倒卖弹窗"""
            if self.ctx.env_config.is_first_run:
                from one_dragon_qt.widgets.welcome_dialog import WelcomeDialog
                dialog = WelcomeDialog(self, gt('欢迎使用绝区零一条龙'))
                if dialog.exec():
                    self.ctx.env_config.is_first_run = False

        def _after_app_launch(self):
            """异步处理应用启动后需要处理的事情"""
            self._check_version_runner.start()
            self._check_first_run()
            self.check_resource_updates(force=True)
            self.on_welcome_dialog_closed()

        def closeEvent(self, event: QCloseEvent) -> None:
            """窗口关闭事件"""
            super().closeEvent(event)
            if not event.isAccepted():
                return
            self.page_backdrop.shutdown()
            if hasattr(self, 'plugin_interface') and self.plugin_interface is not None:
                self.plugin_interface.shutdown()
            if hasattr(self, 'pip_btn') and self.pip_btn:
                self.pip_btn.dispose()

            if hasattr(self, "overlay_manager") and self.overlay_manager is not None:
                self.overlay_manager.shutdown()

except Exception:
    import ctypes
    import traceback
    import webbrowser

    stack_trace = traceback.format_exc()
    _init_error = f"启动一条龙失败，报错信息如下:\n{stack_trace}"


# 初始化应用程序，并启动主窗口
def main() -> None:
    if _init_error is not None:
        if sys.platform != 'win32':
            sys.exit(_init_error)
        # 显示错误弹窗，询问用户是否打开排障文档
        error_message = f"启动一条龙失败,报错信息如下:\n{stack_trace}\n\n是否打开排障文档查看解决方案?"
        # MB_ICONERROR | MB_OKCANCEL = 0x10 | 0x01 = 0x11
        # 返回值: IDOK = 1, IDCANCEL = 2
        result = ctypes.windll.user32.MessageBoxW(0, error_message, "错误", 0x11)

        # 如果用户点击确定，则打开排障文档
        if result == 1:  # IDOK
            webbrowser.open("https://docs.qq.com/doc/p/7add96a4600d363b75d2df83bb2635a7c6a969b5")

        sys.exit(1)

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setAttribute(Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings)

    if sys.platform == 'darwin':
        from qfluentwidgets import setFontFamilies

        from one_dragon_qt.common.design_tokens import platform_font_families
        from zzz_od.macos.desktop import MacDesktopContext

        setFontFamilies(platform_font_families())
        _ctx = MacDesktopContext()
        app.setApplicationName('绝区零一条龙')
    else:
        _ctx = ZContext()

    # 设置主题
    setTheme(Theme[_ctx.custom_config.theme.upper()])

    # 创建并显示主窗口
    w = AppWindow(_ctx)

    # 默认最大化打开（保留 1280×720 作为取消最大化时的窗口尺寸）
    w.showMaximized()
    w.activateWindow()

    # 加载配置
    init_runner = CtxInitRunner(_ctx, w)
    init_runner.initialized.connect(w.overview_interface.refresh_snapshot)
    init_runner.start()

    # 启动应用程序事件循环
    quit_code = app.exec()

    _ctx.after_app_shutdown()

    sys.exit(quit_code)


if __name__ == "__main__":
    main()
