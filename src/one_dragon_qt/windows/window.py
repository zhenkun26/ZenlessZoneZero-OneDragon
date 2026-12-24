import sys

from PySide6.QtCore import QRect, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QWidget,
)
from qfluentwidgets import (
    FluentIcon,
    FluentStyleSheet,
    InfoBar,
    InfoBarPosition,
    MSFluentWindow,
    NavigationBar,
    SplitTitleBar,
    isDarkTheme,
    qconfig,
)
from qfluentwidgets.common.animation import BackgroundAnimationWidget
from qfluentwidgets.components.widgets.frameless_window import FramelessWindow
from qfluentwidgets.window.stacked_widget import StackedWidget
from qframelesswindow import TitleBarBase

from one_dragon_qt.common.design_tokens import TITLE_BAR_HEIGHT
from one_dragon_qt.utils.layout_utils import apply_shadow


# 伪装父类 (替换 FluentWindowBase 初始化)
class PhosFluentWindowBase(BackgroundAnimationWidget, FramelessWindow):
    """Fluent window base class"""

    def __init__(self, parent=None):
        super().__init__(parent=parent)


# 主窗口类 (继承自 MSFluentWindow )
class PhosWindow(MSFluentWindow, PhosFluentWindowBase):

    def __init__(self, parent=None):

        # 预配置
        self._isMicaEnabled = False

        self._lightBackgroundColor = QColor(248, 249, 252)
        self._darkBackgroundColor = QColor(39, 39, 39)

        # 父类初始化
        PhosFluentWindowBase.__init__(self, parent=parent)

        # 变量
        self.hBoxLayout = QHBoxLayout(self)
        self.stackedWidget = PhosStackedWidget(self)
        self.navigationInterface = NavigationBar(self)
        self.areaWidget = QWidget()
        self.areaWidget.setObjectName("areaWidget")
        self.areaLayout = QHBoxLayout(self.areaWidget)

        # 关系
        self.hBoxLayout.addWidget(self.navigationInterface)
        self.hBoxLayout.addWidget(self.areaWidget)
        self.areaLayout.addWidget(self.stackedWidget)
        self.setTitleBar(PhosTitleBar(self))

        # 配置
        self.hBoxLayout.setSpacing(0)
        self.hBoxLayout.setContentsMargins(0, 0, 0, 0)
        self.hBoxLayout.setStretchFactor(self.areaWidget, 1)
        self.areaLayout.setContentsMargins(11, TITLE_BAR_HEIGHT, 11, 0)
        self.titleBar.raise_()
        self.titleBar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)

        # macOS 使用原生红黄绿窗口按钮（NSWindow / AX 控件）并预留侧栏顶部空间
        if sys.platform == 'darwin':
            self.navigationInterface.vBoxLayout.setContentsMargins(0, TITLE_BAR_HEIGHT, 0, 5)
            self.setSystemTitleBarButtonVisible(True)
            self._hide_custom_title_bar_buttons(self.titleBar)

        # 样式
        FluentStyleSheet.FLUENT_WINDOW.apply(self.stackedWidget)

        # 函数
        qconfig.themeChangedFinished.connect(self._onThemeChangedFinished)

    @staticmethod
    def _hide_custom_title_bar_buttons(titleBar) -> None:
        """在 macOS 上隐藏 qframelesswindow 自绘的 Windows 风格最小化/最大化/关闭按钮。"""
        if isinstance(titleBar, TitleBarBase):
            titleBar.minBtn.hide()
            titleBar.maxBtn.hide()
            titleBar.closeBtn.hide()

    def setTitleBar(self, titleBar):
        super().setTitleBar(titleBar)
        if sys.platform == 'darwin' and self.isSystemButtonVisible():
            self._hide_custom_title_bar_buttons(titleBar)

    def systemTitleBarRect(self, size: QSize) -> QRect:
        """macOS 原生红黄绿按钮区域：居中对齐左侧导航栏顶部。"""
        return QRect(0, 0 if self.isFullScreen() else 2, 72, size.height())

    # 根据主题获取对应的背景色
    def _normalBackgroundColor(self):
        if isDarkTheme():
            return self._darkBackgroundColor
        else:
            return self._lightBackgroundColor

    def update_title_bar_geometry(self) -> None:
        """根据左侧导航栏可见性动态调整标题栏位置与宽度。"""
        # 首次 resize 早于子控件显示，此时 isVisible() 恒为 False，只能看导航栏是否被主动隐藏
        if self.navigationInterface.isHidden():
            offset_x = 0
        else:
            offset_x = max(88, self.navigationInterface.width())
        self.titleBar.move(offset_x, 0)
        self.titleBar.resize(max(0, self.width() - offset_x), self.titleBar.height())

    # 调整标题栏位置
    def resizeEvent(self, e):
        self.update_title_bar_geometry()


class PhosTitleBar(SplitTitleBar):
    """One Dragon 自定义标题栏

    跳过 SplitTitleBar.__init__ 以完全自定义布局（图标、标题、版本号、问题反馈按钮）。
    注意: 若 SplitTitleBar/TitleBar 新增属性，需在此处手动同步。
    """

    download_queue_requested = Signal()
    developer_mode_requested = Signal()

    def __init__(self, parent=None):
        # 跳过 SplitTitleBar.__init__，直接调用 TitleBar.__init__
        super(SplitTitleBar, self).__init__(parent)

        # 设置标题栏的固定高度
        self.setFixedHeight(TITLE_BAR_HEIGHT)

        # 窗口图标
        self.iconLabel = QLabel(self)
        self.iconLabel.setFixedSize(18, 18)
        self.hBoxLayout.insertSpacing(0, 0)
        self.hBoxLayout.insertWidget(
            1, self.iconLabel, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom
        )
        self.window().windowIconChanged.connect(self.setIcon)

        # 窗口标题
        self.titleLabel = QLabel(self)
        self.titleLabel.setObjectName("titleLabel")
        self.hBoxLayout.insertWidget(
            2, self.titleLabel, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom
        )
        self.window().windowTitleChanged.connect(self.setTitle)

        # 版本号与问题反馈按钮
        btn_layout = QHBoxLayout()
        btn_layout.setContentsMargins(0, 0, 0, 0)

        # 启动器类型 tag（集成/源码），灰色底框
        self.launchTagLabel = QLabel(self)
        self.launchTagLabel.setObjectName("launchTagLabel")
        self.launchTagLabel.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.launchTagLabel.setVisible(False)
        btn_layout.addWidget(
            self.launchTagLabel,
            0,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
        )

        self.launcherVersionButton = QPushButton("ⓘ 启动器版本 未知")
        self.launcherVersionButton.setObjectName("launcherVersionButton")
        self.launcherVersionButton.clicked.connect(lambda: self.copy_version(self.launcher_version))
        self.launcherVersionButton.setVisible(False)
        btn_layout.addWidget(
            self.launcherVersionButton,
            0,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
        )

        self.codeVersionButton = QPushButton("ⓘ 代码版本 未知")
        self.codeVersionButton.setObjectName("codeVersionButton")
        self.codeVersionButton.clicked.connect(lambda: self.copy_version(self.code_version))
        self.codeVersionButton.setVisible(False)
        btn_layout.addWidget(
            self.codeVersionButton,
            0,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
        )

        self.downloadQueueButton = QPushButton("下载")
        self.downloadQueueButton.setObjectName("downloadQueueButton")
        self.downloadQueueButton.setIcon(FluentIcon.DOWNLOAD.icon())
        self.downloadQueueButton.setIconSize(QSize(12, 12))
        self.downloadQueueButton.setToolTip("下载队列")
        self.downloadQueueButton.clicked.connect(self.download_queue_requested.emit)
        btn_layout.addWidget(
            self.downloadQueueButton,
            0,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
        )

        self.questionButton = QPushButton("ⓘ 问题反馈")
        self.questionButton.setObjectName("questionButton")
        self.questionButton.clicked.connect(self.open_github)
        btn_layout.addWidget(
            self.questionButton,
            0,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
        )

        self.hBoxLayout.insertLayout(4, btn_layout)

        if sys.platform == 'darwin':
            # 隐藏 Windows 风格右侧按钮后，给最右侧反馈按钮保留边距
            self.hBoxLayout.setContentsMargins(0, 0, 8, 0)

        self.issue_url: str = ""
        self.launcher_version: str = ""
        self.code_version: str = ""
        self.launch_tag: str = ""

        # 首页模式下需要添加阴影的控件列表
        self._home_shadow_targets: list[QWidget] = [
            self.titleLabel,
            self.launcherVersionButton,
            self.codeVersionButton,
            self.downloadQueueButton,
            self.questionButton,
        ]
        if sys.platform != 'darwin':
            self._home_shadow_targets.extend([
                self.minBtn,
                self.maxBtn,
                self.closeBtn,
            ])
        self._is_home_mode: bool = False
        self._compact_chrome: bool = False
        self._code_version_click_times: list[float] = []

        self.codeVersionButton.clicked.connect(self._record_code_version_click)

        self.setProperty("homeMode", "false")

    def set_compact_chrome(self, enable: bool) -> None:
        """精简标题栏：隐藏左上角图标/标题与右上角版本、下载、反馈按钮（移入设置页）。"""
        self._compact_chrome = enable
        for widget in (
            self.iconLabel,
            self.titleLabel,
            self.launchTagLabel,
            self.launcherVersionButton,
            self.codeVersionButton,
            self.downloadQueueButton,
            self.questionButton,
        ):
            if enable:
                widget.hide()
        if not enable:
            self.iconLabel.show()
            self.titleLabel.show()
            self.downloadQueueButton.show()
            self.questionButton.show()
            self.launchTagLabel.setVisible(bool(self.launch_tag))
            self.launcherVersionButton.setVisible(bool(self.launcher_version))
            self.codeVersionButton.setVisible(bool(self.code_version))

    def setIcon(self, icon: QIcon):
        self.iconLabel.setPixmap(icon.pixmap(18, 18))

    def setTitle(self, title: str):
        self.titleLabel.setText(title)

    def setLauncherVersion(self, version: str) -> None:
        """
        设置启动器版本号 会更新UI
        @param version: 版本号
        @return:
        """
        self.launcher_version = version
        self.launcherVersionButton.setText(f"ⓘ 启动器版本 {version}")
        if version and not self._compact_chrome:
            self.launcherVersionButton.setVisible(True)

    def setCodeVersion(self, version: str) -> None:
        """
        设置代码版本号 会更新UI
        @param version: 版本号
        @return:
        """
        self.code_version = version
        self.codeVersionButton.setText(f"ⓘ 代码版本 {version}")
        if version and not self._compact_chrome:
            self.codeVersionButton.setVisible(True)

    def setLaunchTag(self, tag: str) -> None:
        """
        设置启动器类型 tag（集成/源码） 会更新UI
        @param tag: 启动器类型
        @return:
        """
        self.launch_tag = tag
        if tag and not self._compact_chrome:
            self.launchTagLabel.setText(tag)
            self.launchTagLabel.setVisible(True)
        else:
            self.launchTagLabel.setVisible(False)

    def set_download_queue_counts(self, active: int, failed: int) -> None:
        """更新标题栏下载队列数量。"""
        if active > 0:
            self.downloadQueueButton.setText(f"下载 {active}")
        elif failed > 0:
            self.downloadQueueButton.setText(f"下载 {failed}")
        else:
            self.downloadQueueButton.setText("下载")
        self.downloadQueueButton.setProperty("hasError", failed > 0)
        self.downloadQueueButton.setStyleSheet('color: #d13438;' if failed > 0 else '')

    def _record_code_version_click(self) -> None:
        """连续点击代码版本七次时请求开启开发者模式。"""
        import time

        now = time.monotonic()
        self._code_version_click_times = [
            click_time for click_time in self._code_version_click_times
            if now - click_time <= 5
        ]
        self._code_version_click_times.append(now)
        if len(self._code_version_click_times) >= 7:
            self._code_version_click_times.clear()
            self.developer_mode_requested.emit()

    def setInstallerVersion(self, version: str) -> None:
        """
        设置安装器版本号 会更新UI
        @param version: 版本号
        @return:
        """
        self.launcher_version = version
        self.launcherVersionButton.setText(f"ⓘ 安装器版本 {version}")
        if version:
            self.launcherVersionButton.setVisible(True)

    def setVersion(self, version: str) -> None:
        """
        设置程序版本号 会更新UI
        @param version: 版本号
        @return:
        """
        self.launcher_version = version
        self.launcherVersionButton.setText(f"ⓘ 程序版本 {version}")
        if version:
            self.launcherVersionButton.setVisible(True)

    def set_home_mode(self, enable: bool) -> None:
        """首页模式切换：通过动态属性 homeMode 选择 QSS 规则，配合阴影效果。"""
        if enable:
            if not self._is_home_mode:
                self._is_home_mode = True
            self.setProperty("homeMode", "true")
            self.setStyleSheet(self.styleSheet())
            self._apply_home_shadows()
        else:
            if not self._is_home_mode:
                return
            self._is_home_mode = False
            self._clear_home_shadows()
            self.setProperty("homeMode", "false")
            self.setStyleSheet(self.styleSheet())

    def _apply_home_shadows(self) -> None:
        """给首页标题栏的文字和按钮补硬阴影，提升海报背景上的可读性。"""
        for widget in self._home_shadow_targets:
            apply_shadow(widget, offset_x=1, offset_y=1)

    def _clear_home_shadows(self) -> None:
        """清除首页标题栏的阴影效果。"""
        for widget in self._home_shadow_targets:
            widget.setGraphicsEffect(None)

    # 定义打开GitHub网页的函数
    def open_github(self):
        url = QUrl(self.issue_url)
        QDesktopServices.openUrl(url)

    def copy_version(self, text: str):
        """
        将版本号复制到粘贴板
        @return:
        """
        clipboard = QApplication.clipboard()
        clipboard.setText(text)
        InfoBar.success(
            title="已复制版本号",
            content="",
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP_RIGHT,
            duration=2000,
            parent=self.window(),
        ).setCustomBackgroundColor("white", "#202020")


class PhosStackedWidget(StackedWidget):
    """Stacked widget"""

    currentChanged = Signal(int)
    beforeCurrentChanged = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent=parent)

    def setCurrentWidget(self, widget, popOut=True):
        if isinstance(widget, QAbstractScrollArea):
            widget.verticalScrollBar().setValue(0)
        old_idx = self.view.currentIndex()
        new_idx = self.view.indexOf(widget)
        if old_idx != new_idx:
            self.beforeCurrentChanged.emit(old_idx, new_idx)
        self.view.setCurrentWidget(widget, duration=0)
