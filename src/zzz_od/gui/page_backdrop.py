"""首页与任务页共用的背景。

整个窗口只有一份媒体，铺在页面栈下层，切换页面时不重新解码图片或视频。
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt
from qfluentwidgets import setCustomStyleSheet

from one_dragon.base.config.custom_config import BackgroundTypeEnum
from one_dragon.utils import os_utils
from one_dragon_qt.common.skin import SkinConfig
from one_dragon_qt.services.theme_manager import ThemeManager
from one_dragon_qt.widgets.banner import Banner

if TYPE_CHECKING:
    from collections.abc import Callable

    from PySide6.QtWidgets import QWidget

    from zzz_od.context.zzz_context import ZContext
    from zzz_od.gui.background_download import BackgroundImageDownloader

# 背景叠加 15% 底色，即底图保留 85% 不透明度
BACKDROP_SKIN = SkinConfig(name='页面背景', top_opacity=0.85, bottom_opacity=0.85)

_BACKGROUND_FILES: dict[str, str] = {
    BackgroundTypeEnum.VERSION_POSTER.value.value: 'version_poster.webp',
    BackgroundTypeEnum.STATIC.value.value: 'static_background.webp',
    BackgroundTypeEnum.DYNAMIC.value.value: 'dynamic_background.webm',
}


def choose_background_media(ctx: ZContext) -> str:
    """按「自定义 > 背景类型 > 默认封面」选择背景文件，文件不存在时取下一级。"""
    config = ctx.custom_config
    ui_dir = Path(os_utils.get_path_under_work_dir('assets', 'ui'))
    if config.custom_banner:
        custom = Path(os_utils.get_path_under_work_dir('custom', 'assets', 'ui')) / 'banner'
        if custom.is_file():
            return str(custom)
    file_name = _BACKGROUND_FILES.get(config.background_type)
    if file_name is not None and (ui_dir / file_name).is_file():
        return str(ui_dir / file_name)
    return str(ui_dir / 'index.png')


class PageBackdrop(QObject):
    """管理背景的选图、更新、播放和主题色。只在界面线程使用。"""

    def __init__(
        self,
        ctx: ZContext,
        area: QWidget,
        stacked_widget: QWidget,
        create_downloader: Callable[[ZContext, str, QObject], BackgroundImageDownloader] | None = None,
    ) -> None:
        """
        Args:
            ctx: 应用上下文。
            area: 背景铺满的区域，也是页面栈的父组件。
            stacked_widget: 页面栈。深色主题默认有不透明底色，会盖住背景，这里改为透明。
            create_downloader: 创建背景下载线程，由应用入口传入。不传时不访问网络。
        """
        super().__init__(area)
        self._ctx: ZContext = ctx
        self._area: QWidget = area
        self._create_downloader = create_downloader
        self._downloaders: dict[str, BackgroundImageDownloader] = {}
        self._path: str = choose_background_media(ctx)
        self._banner: Banner = Banner(self._path, parent=area, skin=BACKDROP_SKIN, show_edge_shadows=False)
        self._banner.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._banner.setGeometry(area.rect())
        self._banner.lower()
        self._banner.pause_media()
        self._banner.hide()
        transparent = f'#{stacked_widget.objectName()} {{ background-color: transparent; }}'
        setCustomStyleSheet(stacked_widget, transparent, transparent)
        area.installEventFilter(self)
        self._apply_theme_color()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize:
            self._banner.setGeometry(self._area.rect())
        return False

    def set_active(self, active: bool) -> None:
        """切换到使用背景的页面时显示并检查更新，离开时隐藏并暂停视频。"""
        if active:
            self.refresh()
            self._start_download()
            if self._banner.isHidden():
                self._banner.show()
                self._banner.lower()
                self._banner.resume_media()
        elif not self._banner.isHidden():
            self._banner.pause_media()
            self._banner.hide()

    def refresh(self) -> None:
        """背景设置变化后重新加载。自定义背景会覆盖同一个文件，因此还要看刷新标记。"""
        path = choose_background_media(self._ctx)
        if path != self._path or self._ctx.signal.reload_banner:
            self._path = path
            self._banner.set_media(path)
            self._banner.lower()
            self._ctx.signal.reload_banner = False
        self._apply_theme_color()

    def shutdown(self) -> None:
        """窗口关闭时停止下载并释放视频。"""
        for downloader in self._downloaders.values():
            downloader.stop()
        self._banner.release_media()

    def _apply_theme_color(self) -> None:
        """未启用自定义主题色时跟随背景。"""
        config = self._ctx.custom_config
        if not config.custom_theme_color and config.theme_color != self._banner.theme_color:
            config.theme_color = self._banner.theme_color
        ThemeManager.set_theme_color(config.theme_color)

    def _start_download(self) -> None:
        if self._create_downloader is None:
            return
        background_type = self._ctx.custom_config.background_type
        if background_type not in _BACKGROUND_FILES:
            return
        downloader = self._downloaders.get(background_type)
        if downloader is None:
            downloader = self._create_downloader(self._ctx, background_type, self)
            downloader.image_downloaded.connect(self._on_downloaded, Qt.ConnectionType.QueuedConnection)
            if background_type == BackgroundTypeEnum.DYNAMIC.value.value:
                # Windows 不能覆盖正在播放的文件，下载线程须等播放器释放后再继续
                downloader.download_starting.connect(
                    self._on_video_download_starting, Qt.ConnectionType.BlockingQueuedConnection,
                )
                downloader.finished.connect(self._on_video_download_finished)
            self._downloaders[background_type] = downloader
        if not downloader.isRunning():
            downloader.start()

    def _on_downloaded(self, _success: bool) -> None:
        self._ctx.signal.reload_banner = True
        # 不可见时留给下次显示处理，避免后台播放视频
        if not self._banner.isHidden():
            self.refresh()

    def _on_video_download_starting(self) -> None:
        if self._path.endswith(_BACKGROUND_FILES[BackgroundTypeEnum.DYNAMIC.value.value]):
            self._banner.release_media()
            self._path = ''

    def _on_video_download_finished(self) -> None:
        # 下载失败时没有 image_downloaded，需要把释放掉的原视频重新加载
        if not self._path and not self._banner.isHidden():
            self.refresh()
