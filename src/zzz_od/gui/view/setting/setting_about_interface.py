"""关于与工具设置子页：承接原标题栏右上角的版本信息、下载队列与问题反馈入口。"""

from __future__ import annotations

import time

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QWidget
from qfluentwidgets import (
    FluentIcon,
    InfoBar,
    InfoBarPosition,
    PrimaryPushButton,
    PushButton,
    SettingCardGroup,
)

from one_dragon.utils.i18_utils import gt
from one_dragon_qt.widgets.column import Column
from one_dragon_qt.widgets.setting_card.help_card import HelpCard
from one_dragon_qt.widgets.vertical_scroll_interface import VerticalScrollInterface
from zzz_od.context.zzz_context import ZContext


class SettingAboutInterface(VerticalScrollInterface):
    """收纳从标题栏移出的运行形态、版本号、下载队列与问题反馈。"""

    def __init__(self, ctx: ZContext, parent=None):
        self.ctx: ZContext = ctx
        self._code_version_click_times: list[float] = []
        super().__init__(
            object_name='setting_about_interface',
            content_widget=None,
            parent=parent,
            nav_text_cn='关于与工具',
        )

    def get_content_widget(self) -> QWidget:
        content = Column(self)

        self._version_group = SettingCardGroup(gt('版本与运行信息'))
        self._code_version_card = HelpCard(
            title='代码版本',
            content='正在读取…',
        )
        self._copy_version_btn = PushButton(FluentIcon.COPY, gt('复制版本号'), self._code_version_card)
        self._copy_version_btn.clicked.connect(self._on_copy_version)
        self._code_version_card.hBoxLayout.addWidget(self._copy_version_btn)
        self._code_version_card.hBoxLayout.addSpacing(16)
        self._version_group.addSettingCard(self._code_version_card)

        self._launcher_version_card = HelpCard(
            title='启动方式',
            content='正在读取…',
        )
        self._version_group.addSettingCard(self._launcher_version_card)
        content.add_widget(self._version_group)

        self._tools_group = SettingCardGroup(gt('工具与反馈'))
        self._download_card = HelpCard(
            title='下载队列',
            content='查看当前正在进行或失败的资源下载任务',
        )
        self._download_btn = PrimaryPushButton(FluentIcon.DOWNLOAD, gt('打开下载队列'), self._download_card)
        self._download_btn.clicked.connect(self._on_open_downloads)
        self._download_card.hBoxLayout.addWidget(self._download_btn)
        self._download_card.hBoxLayout.addSpacing(16)
        self._tools_group.addSettingCard(self._download_card)

        self._feedback_card = HelpCard(
            title='问题反馈',
            content='遇到异常或有功能建议？前往 GitHub Issues 提交反馈',
        )
        self._feedback_btn = PushButton(FluentIcon.FEEDBACK, gt('前往反馈'), self._feedback_card)
        self._feedback_btn.clicked.connect(self._on_open_feedback)
        self._feedback_card.hBoxLayout.addWidget(self._feedback_btn)
        self._feedback_card.hBoxLayout.addSpacing(16)
        self._tools_group.addSettingCard(self._feedback_card)
        content.add_widget(self._tools_group)

        content.add_stretch(1)
        return content

    def _title_bar(self):
        return getattr(self.window(), 'titleBar', None)

    def refresh_status(self) -> None:
        tb = self._title_bar()
        code_ver = getattr(tb, 'code_version', '') or '未知'
        launcher_ver = getattr(tb, 'launcher_version', '')
        launch_tag = getattr(tb, 'launch_tag', '') or '源码'
        self._code_version_card.setContent(f'{code_ver}（点击「复制版本号」或连点 7 次可开启开发者模式）')
        if launcher_ver:
            self._launcher_version_card.setContent(f'{launch_tag} · 启动器版本 {launcher_ver}')
        else:
            self._launcher_version_card.setContent(launch_tag)

        win = self.window()
        dq = getattr(win, 'download_queue', None)
        if dq is not None:
            active = dq.active_count()
            failed = dq.failed_count()
            if active > 0 or failed > 0:
                self._download_card.setContent(f'进行中 {active} 项 · 失败 {failed} 项')
            else:
                self._download_card.setContent('当前无进行中的下载任务')

    def on_interface_shown(self) -> None:
        super().on_interface_shown()
        self.refresh_status()

    def _on_copy_version(self) -> None:
        tb = self._title_bar()
        ver = getattr(tb, 'code_version', '') or ''
        if ver:
            QApplication.clipboard().setText(ver)
            InfoBar.success(
                title=gt('已复制版本号'),
                content=ver,
                position=InfoBarPosition.TOP_RIGHT,
                duration=2000,
                parent=self.window(),
            )
        # 保留原标题栏「连点 7 次代码版本开启开发者模式」的彩蛋
        now = time.monotonic()
        self._code_version_click_times = [
            t for t in self._code_version_click_times if now - t <= 5
        ]
        self._code_version_click_times.append(now)
        if len(self._code_version_click_times) >= 7:
            self._code_version_click_times.clear()
            if tb is not None and hasattr(tb, 'developer_mode_requested'):
                tb.developer_mode_requested.emit()

    def _on_open_downloads(self) -> None:
        win = self.window()
        opener = getattr(win, 'show_download_queue', None)
        if callable(opener):
            opener()

    def _on_open_feedback(self) -> None:
        tb = self._title_bar()
        url = getattr(tb, 'issue_url', '') or ''
        if not url and hasattr(self.ctx, 'project_config'):
            homepage = getattr(self.ctx.project_config, 'github_homepage', '')
            if homepage:
                url = f'{homepage.rstrip("/")}/issues'
        if url:
            QDesktopServices.openUrl(QUrl(url))
