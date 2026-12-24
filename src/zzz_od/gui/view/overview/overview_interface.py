"""总览页面，应用默认首页。背景由窗口的 PageBackdrop 统一提供。"""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    FluentIcon,
    PrimaryPushButton,
    PushButton,
    isDarkTheme,
    qconfig,
)

from one_dragon.utils.i18_utils import gt
from one_dragon_qt.common.design_tokens import (
    CARD_PADDING,
    CARD_RADIUS,
    CARD_SPACING,
    HERO_RADIUS,
    current_palette,
)
from one_dragon_qt.widgets.base_interface import BaseInterface
from zzz_od.context.zzz_context import ZContext
from zzz_od.gui.dialog.pre_flight_check_dialog import (
    PreFlightCheckDialog,
    check_pre_flight,
)

_FEATURE_ROWS: tuple[tuple[str, str, str, str, FluentIcon], ...] = (
    ('一条龙', '按顺序自动完成日常、体力与周常任务', '核心', 'page:one_dragon_interface', FluentIcon.BUS),
    ('游戏助手', '战斗辅助、自动闪避与技能等实用工具', '辅助', 'page:game_assistant_interface', FluentIcon.GAME),
    ('应用运行', '单独运行指定模块，方便调试或补跑', '单跑', 'page:standalone_interface', FluentIcon.APPLICATION),
    ('插件', '管理已安装插件或浏览市场扩展', '扩展', 'page:plugin_interface', FluentIcon.ZIP_FOLDER),
    ('资源管理', '检查与更新模型及游戏资源包', '资源', 'page:resource_manager_interface', FluentIcon.SYNC),
    ('账号管理', '切换多个游戏实例与独立配置', '多账号', 'page:app_accounts_interface', FluentIcon.PEOPLE),
    ('帮助', '使用指南、更新详情与官方链接', '文档', 'page:help_interface', FluentIcon.HELP),
    ('设置', '外观主题、背景图、版本信息与反馈', '配置', 'page:app_setting_interface', FluentIcon.SETTING),
)


class OverviewInterface(BaseInterface):
    """应用默认首页：对齐 March7thAssistant 仪表盘层次与留白。"""

    def __init__(self, ctx: ZContext, parent=None):
        self.ctx: ZContext = ctx
        super().__init__(
            object_name='overview_interface',
            nav_text_cn='总览',
            nav_icon=FluentIcon.VIEW,
            parent=parent,
        )
        self._saved_area_margins = None
        self._kpi_values: dict[str, QLabel] = {}
        self._kpi_hints: dict[str, QLabel] = {}
        self._row_widgets: list[QPushButton] = []
        self._row_icons: list[tuple[QLabel, FluentIcon]] = []
        self._kpi_icons: list[tuple[QLabel, FluentIcon]] = []
        self._tip_cards: list[QFrame] = []

        self._build_ui()
        self._apply_theme()
        qconfig.themeChanged.connect(self._apply_theme)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setStyleSheet('QScrollArea { background: transparent; border: none; }')
        self._scroll.viewport().setObjectName('OverviewScrollViewport')
        self._scroll.viewport().setStyleSheet('QWidget#OverviewScrollViewport { background: transparent; }')

        container = QWidget()
        container.setObjectName('OverviewCanvas')
        self._container = container
        layout = QVBoxLayout(container)
        layout.setContentsMargins(28, 36, 28, 24)
        layout.setSpacing(CARD_SPACING)

        # 1. Hero 状态卡（参考三月七顶部圆角横幅卡）
        self._hero = QFrame(container)
        self._hero.setObjectName('OverviewHero')
        hero_layout = QVBoxLayout(self._hero)
        hero_layout.setContentsMargins(28, 22, 28, 22)
        hero_layout.setSpacing(6)

        self._hero_pill = QLabel(gt('● 总览 · 准备就绪'), self._hero)
        self._hero_pill.setObjectName('OverviewHeroPill')
        self._hero_pill.setFixedHeight(22)

        self._hero_title = QLabel(gt('当前实例：01'), self._hero)
        self._hero_title.setObjectName('OverviewHeroTitle')

        self._hero_subtitle = QLabel(
            gt('点击「启动一条龙」直接开始自动任务，或在下方快速进入各个功能模块。'),
            self._hero,
        )
        self._hero_subtitle.setObjectName('OverviewHeroSubtitle')

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 8, 0, 0)
        btn_row.setSpacing(10)
        self._start_btn = PrimaryPushButton(FluentIcon.PLAY_SOLID, gt('启动一条龙'), self._hero)
        self._start_btn.setFixedHeight(34)
        self._start_btn.clicked.connect(self._on_start_one_dragon)
        btn_row.addWidget(self._start_btn)
        btn_row.addStretch(1)

        hero_layout.addWidget(self._hero_pill, 0, Qt.AlignmentFlag.AlignLeft)
        hero_layout.addSpacing(4)
        hero_layout.addWidget(self._hero_title)
        hero_layout.addWidget(self._hero_subtitle)
        hero_layout.addLayout(btn_row)
        layout.addWidget(self._hero)

        # 2. 四栏 KPI 概览卡（无嵌套边框）
        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(CARD_SPACING)
        kpi_specs = (
            ('instance', '当前实例', '—', '切换账号请前往「账号管理」', FluentIcon.PEOPLE),
            ('apps', '一条龙应用', '—', '可在「一条龙」中启停任务', FluentIcon.CHECKBOX),
            ('downloads', '下载队列', '空闲', '在「设置 → 关于与工具」查看', FluentIcon.DOWNLOAD),
            ('env', '运行环境', 'macOS' if sys.platform == 'darwin' else 'Windows', '当前桌面运行平台', FluentIcon.INFO),
        )
        self._kpi_cards: list[QFrame] = []
        for col, (key, title, default_val, hint, icon) in enumerate(kpi_specs):
            card = QFrame(container)
            card.setObjectName('OverviewKpiCard')
            self._kpi_cards.append(card)
            v = QVBoxLayout(card)
            v.setContentsMargins(CARD_PADDING, 14, CARD_PADDING, 14)
            v.setSpacing(6)

            hdr = QHBoxLayout()
            hdr.setSpacing(6)
            icon_lbl = QLabel(card)
            icon_lbl.setFixedSize(14, 14)
            self._kpi_icons.append((icon_lbl, icon))
            title_lbl = QLabel(gt(title), card)
            title_lbl.setObjectName('OverviewKpiTitle')
            hdr.addWidget(icon_lbl)
            hdr.addWidget(title_lbl)
            hdr.addStretch(1)
            v.addLayout(hdr)

            val_label = QLabel(default_val, card)
            val_label.setObjectName('OverviewKpiValue')
            v.addWidget(val_label)

            hint_label = QLabel(gt(hint), card)
            hint_label.setObjectName('OverviewKpiHint')
            v.addWidget(hint_label)

            self._kpi_values[key] = val_label
            self._kpi_hints[key] = hint_label
            kpi_grid.addWidget(card, 0, col)
        layout.addLayout(kpi_grid)

        # 3. 主体两栏：左「功能列表单卡」、右「快捷操作 2×2 + 建议检查」
        body = QHBoxLayout()
        body.setSpacing(CARD_SPACING)

        # 左侧：单一白底卡片容器 + 紧凑行列表（仿三月七「完整运行将执行」）
        self._list_card = QFrame(container)
        self._list_card.setObjectName('OverviewListCard')
        list_layout = QVBoxLayout(self._list_card)
        list_layout.setContentsMargins(CARD_PADDING, 14, CARD_PADDING, 10)
        list_layout.setSpacing(4)

        list_hdr = QHBoxLayout()
        list_title = QLabel(gt('功能总览'), self._list_card)
        list_title.setObjectName('OverviewSectionTitle')
        list_sub = QLabel(gt('点击任意一行即可快速跳转'), self._list_card)
        list_sub.setObjectName('OverviewSectionSub')
        list_hdr.addWidget(list_title)
        list_hdr.addSpacing(8)
        list_hdr.addWidget(list_sub)
        list_hdr.addStretch(1)
        list_layout.addLayout(list_hdr)
        list_layout.addSpacing(4)

        for title, desc, tag, link, icon in _FEATURE_ROWS:
            row_btn = QPushButton(self._list_card)
            row_btn.setObjectName('OverviewFeatureRow')
            row_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            row_btn.setFixedHeight(42)
            row_btn.clicked.connect(lambda _=False, target=link: self._navigate(target))

            rl = QHBoxLayout(row_btn)
            rl.setContentsMargins(10, 0, 10, 0)
            rl.setSpacing(12)

            i_lbl = QLabel(row_btn)
            i_lbl.setFixedSize(16, 16)
            self._row_icons.append((i_lbl, icon))
            rl.addWidget(i_lbl)

            name_lbl = QLabel(gt(title), row_btn)
            name_lbl.setObjectName('OverviewRowTitle')
            name_lbl.setFixedWidth(76)
            rl.addWidget(name_lbl)

            desc_lbl = QLabel(gt(desc), row_btn)
            desc_lbl.setObjectName('OverviewRowDesc')
            rl.addWidget(desc_lbl, 1)

            tag_lbl = QLabel(gt(tag), row_btn)
            tag_lbl.setObjectName('OverviewRowPill')
            tag_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            tag_lbl.setFixedHeight(20)
            rl.addWidget(tag_lbl)

            chevron = QLabel('›', row_btn)
            chevron.setObjectName('OverviewRowChevron')
            rl.addWidget(chevron)

            self._row_widgets.append(row_btn)
            list_layout.addWidget(row_btn)

        # 右侧：快捷操作（2×2）+ 建议检查（淡蓝提示条）
        side_col = QWidget(container)
        side_col.setFixedWidth(296)
        side_v = QVBoxLayout(side_col)
        side_v.setContentsMargins(0, 0, 0, 0)
        side_v.setSpacing(CARD_SPACING)

        self._quick_card = QFrame(side_col)
        self._quick_card.setObjectName('OverviewQuickCard')
        ql = QVBoxLayout(self._quick_card)
        ql.setContentsMargins(CARD_PADDING, 14, CARD_PADDING, 14)
        ql.setSpacing(10)

        quick_title = QLabel(gt('快捷操作'), self._quick_card)
        quick_title.setObjectName('OverviewSectionTitle')
        ql.addWidget(quick_title)

        qgrid = QGridLayout()
        qgrid.setSpacing(8)
        quick_specs = (
            (FluentIcon.SEARCH, '⌘K 搜索' if sys.platform == 'darwin' else 'Ctrl+K 搜索', self._open_search),
            (FluentIcon.DOWNLOAD, '下载队列', self._open_downloads),
            (FluentIcon.PHOTO, '更换背景', lambda: self._navigate('page:app_setting_interface#setting_custom_interface')),
            (FluentIcon.INFO, '关于版本', lambda: self._navigate('page:app_setting_interface#setting_about_interface')),
        )
        for idx, (qicon, qtext, qcb) in enumerate(quick_specs):
            qbtn = PushButton(qicon, gt(qtext), self._quick_card)
            qbtn.setFixedHeight(34)
            qbtn.clicked.connect(qcb)
            qgrid.addWidget(qbtn, idx // 2, idx % 2)
        ql.addLayout(qgrid)
        side_v.addWidget(self._quick_card)

        self._checks_card = QFrame(side_col)
        self._checks_card.setObjectName('OverviewChecksCard')
        cl = QVBoxLayout(self._checks_card)
        cl.setContentsMargins(CARD_PADDING, 14, CARD_PADDING, 14)
        cl.setSpacing(8)
        checks_title = QLabel(gt('建议检查'), self._checks_card)
        checks_title.setObjectName('OverviewSectionTitle')
        cl.addWidget(checks_title)

        tips = (
            (
                '录屏权限',
                '首次在 macOS 运行自动任务前，请在系统设置中勾选授权。',
                '帮助',
                'page:help_interface',
            )
            if sys.platform == 'darwin'
            else (
                '更新详情已迁移',
                '原首页公告已作为「更新详情」移入帮助中心。',
                '去查看',
                'page:help_interface',
            ),
            (
                '自定义背景图',
                '当前背景叠加 15% 蒙版，可在设置中随时更换。',
                '去设置',
                'page:app_setting_interface#setting_custom_interface',
            ),
        )
        for t_title, t_desc, t_action, t_link in tips:
            strip = QFrame(self._checks_card)
            strip.setObjectName('OverviewTipStrip')
            sl = QHBoxLayout(strip)
            sl.setContentsMargins(12, 10, 10, 10)
            sl.setSpacing(8)
            text_col = QVBoxLayout()
            text_col.setSpacing(2)
            tt = QLabel(gt(t_title), strip)
            tt.setObjectName('OverviewTipTitle')
            td = QLabel(gt(t_desc), strip)
            td.setObjectName('OverviewTipDesc')
            td.setWordWrap(True)
            text_col.addWidget(tt)
            text_col.addWidget(td)
            sl.addLayout(text_col, 1)
            action_btn = QPushButton(gt(t_action), strip)
            action_btn.setObjectName('OverviewTipAction')
            action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            action_btn.setFlat(True)
            action_btn.clicked.connect(lambda _=False, target=t_link: self._navigate(target))
            sl.addWidget(action_btn, 0, Qt.AlignmentFlag.AlignVCenter)
            self._tip_cards.append(strip)
            cl.addWidget(strip)

        side_v.addWidget(self._checks_card)
        side_v.addStretch(1)

        body.addWidget(self._list_card, 1)
        body.addWidget(side_col)
        layout.addLayout(body)
        layout.addStretch(1)

        self._scroll.setWidget(container)
        outer.addWidget(self._scroll)

    def _apply_theme(self, *_args) -> None:
        dark = isDarkTheme()
        palette = current_palette(dark)

        # 卡片表面 60% 不透明，边框 95% 透明（柔和若隐若现），杜绝粗重框感
        card_bg = 'rgba(39, 39, 39, 153)' if dark else 'rgba(255, 255, 255, 153)'
        card_border = 'rgba(255, 255, 255, 13)' if dark else 'rgba(0, 0, 0, 13)'
        row_hover = 'rgba(255, 255, 255, 18)' if dark else 'rgba(0, 0, 0, 10)'
        pill_bg = 'rgba(96, 205, 255, 42)' if dark else 'rgba(0, 120, 212, 26)'
        tip_bg = 'rgba(31, 43, 58, 178)' if dark else 'rgba(232, 243, 255, 178)'
        hero_grad_end = 'rgba(48, 56, 70, 153)' if dark else 'rgba(235, 245, 255, 153)'

        # 仅按 objectName 精确命中卡片容器，避免子 QLabel 继承边框
        # 直接作用在滚动内容容器上，避免被 QScrollArea viewport 样式截断
        self._container.setStyleSheet(
            f"""
            QWidget#OverviewCanvas {{ background: transparent; }}
            QFrame#OverviewHero {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 {card_bg}, stop:1 {hero_grad_end});
                border: 1px solid {card_border};
                border-radius: {HERO_RADIUS}px;
            }}
            QFrame#OverviewKpiCard,
            QFrame#OverviewListCard,
            QFrame#OverviewQuickCard,
            QFrame#OverviewChecksCard {{
                background-color: {card_bg};
                border: 1px solid {card_border};
                border-radius: {CARD_RADIUS}px;
            }}
            QFrame#OverviewTipStrip {{
                background-color: {tip_bg};
                border: none;
                border-radius: 6px;
            }}
            QLabel {{
                background: transparent;
                border: none;
            }}
            QLabel#OverviewHeroPill {{
                color: {palette.accent_ink};
                background-color: {pill_bg};
                border-radius: 11px;
                padding: 0 10px;
                font-size: 12px;
                font-weight: 500;
            }}
            QLabel#OverviewHeroTitle {{
                color: {palette.text_primary};
                font-size: 26px;
                font-weight: 700;
            }}
            QLabel#OverviewHeroSubtitle {{
                color: {palette.text_secondary};
                font-size: 13px;
            }}
            QLabel#OverviewKpiTitle,
            QLabel#OverviewKpiHint,
            QLabel#OverviewSectionSub,
            QLabel#OverviewRowDesc,
            QLabel#OverviewTipDesc {{
                color: {palette.text_secondary};
                font-size: 12px;
            }}
            QLabel#OverviewKpiValue {{
                color: {palette.text_primary};
                font-size: 22px;
                font-weight: 700;
            }}
            QLabel#OverviewSectionTitle {{
                color: {palette.text_primary};
                font-size: 14px;
                font-weight: 600;
            }}
            QLabel#OverviewRowTitle,
            QLabel#OverviewTipTitle {{
                color: {palette.text_primary};
                font-size: 13px;
                font-weight: 600;
            }}
            QLabel#OverviewRowPill {{
                color: {palette.accent_ink};
                background-color: {pill_bg};
                border-radius: 10px;
                padding: 0 9px;
                font-size: 11px;
            }}
            QLabel#OverviewRowChevron {{
                color: {palette.text_secondary};
                font-size: 16px;
            }}
            QPushButton#OverviewFeatureRow {{
                background: transparent;
                border: none;
                border-radius: 6px;
                text-align: left;
            }}
            QPushButton#OverviewFeatureRow:hover {{
                background-color: {row_hover};
            }}
            QPushButton#OverviewTipAction {{
                color: {palette.accent_ink};
                background: transparent;
                border: none;
                font-size: 12px;
                font-weight: 600;
                padding: 2px 4px;
            }}
            QPushButton#OverviewTipAction:hover {{
                text-decoration: underline;
            }}
            """
        )

        # 主题感知刷新图标
        for lbl, icon in self._kpi_icons:
            lbl.setPixmap(icon.icon().pixmap(14, 14))
        for lbl, icon in self._row_icons:
            lbl.setPixmap(icon.icon().pixmap(16, 16))

    def _on_start_one_dragon(self) -> None:
        """运行前检查客户端与模型。用户可以前往配置，也可以选择仍然继续。"""
        issues = check_pre_flight(self.ctx)
        if issues:
            dialog = PreFlightCheckDialog([message for message, _, _ in issues], self.window())
            if dialog.exec():
                _, page, sub_page = issues[0]
                self._navigate(f'page:{page}#{sub_page}' if sub_page else f'page:{page}')
                return
        self.ctx.signal.start_onedragon = True
        self._navigate('page:one_dragon_interface')

    def _navigate(self, link: str) -> None:
        win = self.window()
        nav = getattr(win, 'navigate', None)
        if callable(nav):
            nav(link)

    def _open_search(self) -> None:
        win = self.window()
        opener = getattr(win, 'open_search', None)
        if callable(opener):
            opener()

    def _open_downloads(self) -> None:
        win = self.window()
        opener = getattr(win, 'show_download_queue', None)
        if callable(opener):
            opener()

    def refresh_snapshot(self) -> None:
        """从 ctx 与主窗口刷新 KPI 数值（全字段做安全读取）。"""
        instance = getattr(getattr(self.ctx, 'one_dragon_config', None), 'current_active_instance', None)
        instance_name = getattr(instance, 'name', '—') if instance is not None else '—'
        self._kpi_values['instance'].setText(str(instance_name))
        self._hero_title.setText(gt(f'当前实例：{instance_name}'))

        # 应用在上下文初始化时注册，提前读取会缓存一份空的应用列表
        if self.ctx.ready_for_application:
            group = self.ctx.app_group_manager.get_one_dragon_group_config(self.ctx.current_instance_idx)
            enabled = sum(app.enabled for app in group.app_list)
            self._kpi_values['apps'].setText(f'{enabled} / {len(group.app_list)}')
        else:
            self._kpi_values['apps'].setText('—')

        win = self.window()
        dq = getattr(win, 'download_queue', None)
        if dq is not None:
            active = dq.active_count()
            failed = dq.failed_count()
            if active > 0:
                self._kpi_values['downloads'].setText(f'进行中 {active}')
            elif failed > 0:
                self._kpi_values['downloads'].setText(f'失败 {failed}')
            else:
                self._kpi_values['downloads'].setText('空闲')

        tb = getattr(win, 'titleBar', None)
        code_ver = getattr(tb, 'code_version', '')
        os_name = 'macOS' if sys.platform == 'darwin' else 'Windows'
        self._kpi_values['env'].setText(f'{os_name} · {code_ver}' if code_ver else os_name)

    def on_interface_shown(self) -> None:
        super().on_interface_shown()
        win = self.window()
        if win is not None and hasattr(win, 'areaLayout') and self._saved_area_margins is None:
            self._saved_area_margins = win.areaLayout.contentsMargins()
            win.areaLayout.setContentsMargins(0, 0, 0, 0)
        self.refresh_snapshot()
        self._apply_theme()

    def on_interface_leave(self) -> None:
        win = self.window()
        if win is not None and hasattr(win, 'areaLayout') and self._saved_area_margins is not None:
            win.areaLayout.setContentsMargins(self._saved_area_margins)
            self._saved_area_margins = None
