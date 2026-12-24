"""内嵌帮助文档中心（纯原生 Qt 6 三栏布局，零 WebEngine 依赖）。"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
    QTextTable,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    FluentIcon,
    HyperlinkButton,
    PushButton,
    SearchLineEdit,
    StrongBodyLabel,
    SubtitleLabel,
    isDarkTheme,
    qconfig,
)

from one_dragon.utils import os_utils
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from one_dragon_qt.common.design_tokens import (
    CONTROL_RADIUS,
    current_palette,
)
from one_dragon_qt.logic.help_docs import (
    HelpDoc,
    discover_docs,
    extract_doc_title,
    find_anchor,
    read_doc_text,
    search_docs,
    unique_anchor,
)
from one_dragon_qt.widgets.base_interface import BaseInterface

# 标题级别对应的 (字号, 上边距, 下边距)，单位像素。更深的标题沿用三级样式
_HEADING_STYLE: dict[int, tuple[int, int, int]] = {1: (26, 8, 14), 2: (19, 24, 10), 3: (16, 18, 8)}


@dataclass(frozen=True)
class _Heading:
    """当前文档渲染后的一个标题。"""

    anchor: str
    title: str
    level: int
    block: int
    """标题在当前 QTextDocument 中的文本块序号，零基。渲染后读取，换文档即失效。"""


class HelpInterface(BaseInterface):
    """对齐三月七小助手风格的内嵌帮助中心。

    与主窗口左侧导航栏共同构成三栏阅读体验：
    - 中间 228px 边栏：标题、实时搜索框、文档列表、本页目录、问题反馈入口
    - 右侧阅读区：顶部官方链接条（官网 / GitHub / 官方频道 / 更新详情 / 在官网查看）+ 居中限宽排版正文
    """

    SIDE_PANEL_WIDTH = 228
    READING_WIDTH = 720

    def __init__(
        self,
        ctx=None,
        docs_root: str | Path | None = None,
        parent=None,
        guides: Sequence[str] = (),
        public_docs: Sequence[str] = (),
    ):
        super().__init__(
            object_name='help_interface',
            nav_text_cn='帮助',
            nav_icon=FluentIcon.HELP,
            parent=parent,
        )
        self.ctx = ctx
        self._docs_root = Path(docs_root) if docs_root is not None else Path(os_utils.get_path_under_work_dir('docs'))
        self._guides: tuple[str, ...] = tuple(guides)
        self._public_docs: tuple[str, ...] = tuple(public_docs)
        self._all_docs: list[HelpDoc] = []
        self._docs: list[HelpDoc] = []
        self._doc_by_id: dict[str, HelpDoc] = {}
        self._current_doc: HelpDoc | None = None
        self._headings: list[_Heading] = []
        self._loaded = False
        self._notice_card = None

        self._build_ui()
        self._apply_theme_styles()
        qconfig.themeChanged.connect(self._on_theme_changed)

    def _project_url(self, attr: str, fallback: str = '') -> str:
        if self.ctx is not None and hasattr(self.ctx, 'project_config'):
            value = getattr(self.ctx.project_config, attr, '')
            if value:
                return str(value)
        return fallback

    def _build_ui(self) -> None:
        root_layout = QHBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # 中间边栏（228px）
        self._side_panel = QWidget(self)
        self._side_panel.setObjectName('HelpSidePanel')
        self._side_panel.setFixedWidth(self.SIDE_PANEL_WIDTH)
        side_layout = QVBoxLayout(self._side_panel)
        side_layout.setContentsMargins(14, 16, 12, 12)
        side_layout.setSpacing(10)

        title_label = SubtitleLabel(gt('帮助'), self._side_panel)
        side_layout.addWidget(title_label)

        self._search_edit = SearchLineEdit(self._side_panel)
        self._search_edit.setPlaceholderText(gt('搜索帮助文档'))
        self._search_edit.textChanged.connect(self._on_search_changed)
        side_layout.addWidget(self._search_edit)

        self._doc_list = QListWidget(self._side_panel)
        self._doc_list.setObjectName('HelpDocList')
        self._doc_list.setFrameShape(QListWidget.Shape.NoFrame)
        self._doc_list.currentItemChanged.connect(self._on_doc_item_selected)
        # 点击已选中的文档不会触发 currentItemChanged，从「更新详情」返回正文要靠 itemClicked
        self._doc_list.itemClicked.connect(lambda _item: self._content_stack.setCurrentIndex(0))
        side_layout.addWidget(self._doc_list, 3)

        toc_label = StrongBodyLabel(gt('本页目录'), self._side_panel)
        side_layout.addWidget(toc_label)

        self._toc_list = QListWidget(self._side_panel)
        self._toc_list.setObjectName('HelpTocList')
        self._toc_list.setFrameShape(QListWidget.Shape.NoFrame)
        self._toc_list.currentItemChanged.connect(self._on_toc_item_selected)
        side_layout.addWidget(self._toc_list, 2)

        homepage = self._project_url('github_homepage', 'https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon')
        feedback_url = f'{homepage.rstrip("/")}/issues'
        self._feedback_btn = HyperlinkButton(
            url=feedback_url,
            text=gt('没找到答案？上报问题'),
            parent=self._side_panel,
            icon=FluentIcon.CHAT,
        )
        side_layout.addWidget(self._feedback_btn)

        # 右侧阅读区
        self._reader_panel = QWidget(self)
        self._reader_panel.setObjectName('HelpReaderPanel')
        reader_root = QVBoxLayout(self._reader_panel)
        reader_root.setContentsMargins(0, 0, 0, 0)
        reader_root.setSpacing(0)

        # 顶部快捷入口条（官网 / GitHub / 官方频道 / 更新详情 / 在官网查看）
        self._top_bar = QWidget(self._reader_panel)
        self._top_bar.setObjectName('HelpTopBar')
        top_layout = QHBoxLayout(self._top_bar)
        top_layout.setContentsMargins(28, 12, 28, 10)
        top_layout.setSpacing(8)

        home_url = self._project_url('home_page_link')
        github_url = self._project_url('github_homepage')
        chat_url = self._project_url('qq_link')
        doc_url = self._project_url('doc_link', home_url)
        notice_url = self._project_url('notice_url')

        for label, url, icon in (
            ('官网', home_url, FluentIcon.HOME),
            ('GitHub', github_url, FluentIcon.GITHUB),
            ('官方频道', chat_url, FluentIcon.CHAT),
        ):
            if not url:
                continue
            btn = PushButton(icon, gt(label), self._top_bar)
            btn.setFixedHeight(30)
            btn.clicked.connect(lambda _=False, target=url: QDesktopServices.openUrl(QUrl(target)))
            top_layout.addWidget(btn)

        if notice_url:
            self._updates_btn = PushButton(FluentIcon.UPDATE, gt('更新详情'), self._top_bar)
            self._updates_btn.setFixedHeight(30)
            self._updates_btn.clicked.connect(self._show_updates_panel)
            top_layout.addWidget(self._updates_btn)
        else:
            self._updates_btn = None

        top_layout.addStretch(1)

        self._website_doc_btn = PushButton(FluentIcon.GLOBE, gt('在官网查看'), self._top_bar)
        self._website_doc_btn.setFixedHeight(30)
        self._website_doc_btn.setVisible(bool(doc_url))
        self._website_doc_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(doc_url)))
        top_layout.addWidget(self._website_doc_btn)

        reader_root.addWidget(self._top_bar)

        # 内容栈：文档阅读页 + 更新详情页（原首页公告）
        self._content_stack = QStackedWidget(self._reader_panel)

        doc_page = QWidget(self._content_stack)
        body_outer = QHBoxLayout(doc_page)
        body_outer.setContentsMargins(32, 16, 32, 16)
        body_outer.setSpacing(0)
        body_outer.addStretch(1)

        self._reading_column = QWidget(doc_page)
        self._reading_column.setMaximumWidth(self.READING_WIDTH)
        column_layout = QVBoxLayout(self._reading_column)
        column_layout.setContentsMargins(0, 0, 0, 0)
        column_layout.setSpacing(10)

        self._breadcrumb_label = QLabel('', self._reading_column)
        self._breadcrumb_label.setObjectName('HelpBreadcrumb')
        column_layout.addWidget(self._breadcrumb_label)

        self._browser = QTextBrowser(self._reading_column)
        self._browser.setObjectName('HelpContentBrowser')
        self._browser.setOpenLinks(False)
        self._browser.anchorClicked.connect(self._on_anchor_clicked)
        self._browser.setFrameShape(QTextBrowser.Shape.NoFrame)
        self._browser.document().setDocumentMargin(4)
        column_layout.addWidget(self._browser, 1)

        body_outer.addWidget(self._reading_column, 100)
        body_outer.addStretch(1)
        self._content_stack.addWidget(doc_page)

        self._updates_page = QWidget(self._content_stack)
        updates_layout = QVBoxLayout(self._updates_page)
        updates_layout.setContentsMargins(32, 20, 32, 20)
        updates_layout.setSpacing(12)
        updates_title = SubtitleLabel(gt('更新详情'), self._updates_page)
        updates_layout.addWidget(updates_title)
        self._updates_container = updates_layout
        updates_layout.addStretch(1)
        self._content_stack.addWidget(self._updates_page)

        reader_root.addWidget(self._content_stack, 1)

        root_layout.addWidget(self._side_panel)
        root_layout.addWidget(self._reader_panel, 1)

    def _show_updates_panel(self) -> None:
        notice_url = self._project_url('notice_url')
        if self._notice_card is None and notice_url:
            from one_dragon_qt.widgets.notice_card import NoticeCard

            self._notice_card = NoticeCard(notice_url)
            self._updates_container.insertWidget(1, self._notice_card, 0, Qt.AlignmentFlag.AlignLeft)
        self._content_stack.setCurrentWidget(self._updates_page)

    def _render_markdown(self, markdown_text: str) -> None:
        """渲染 Markdown 并设置排版。

        Qt 导入 Markdown 时不使用 QTextDocument 的默认样式表，字号、行距和底色只能
        在导入后写到文本格式上。设置格式不增减文本块，标题的块序号保持有效。
        """
        dark = isDarkTheme()
        palette = current_palette(dark)
        document = self._browser.document()
        document.setMarkdown(markdown_text)

        mono = ['Menlo', 'PingFang SC'] if sys.platform == 'darwin' else ['Cascadia Mono', 'Consolas']
        inline_code = QTextCharFormat()
        inline_code.setFontFamilies(mono)
        inline_code.setBackground(QColor('#2c2b33' if dark else '#f0f2f5'))
        fence_text = QTextCharFormat()
        fence_text.setFontFamilies(mono)
        fence_text.setForeground(QColor('#e9e6ef'))
        link = QTextCharFormat()
        link.setForeground(QColor(palette.accent_ink))
        link.setFontUnderline(False)

        # 先收集片段再改格式，修改会使正在遍历的迭代器失效
        fragments: list[tuple[int, int, QTextCharFormat]] = []
        blocks: list[tuple[int, QTextBlockFormat, QTextCharFormat | None]] = []
        block = document.begin()
        while block.isValid():
            source = block.blockFormat()
            level = source.headingLevel()
            is_fence = source.hasProperty(QTextFormat.Property.BlockCodeFence)
            block_format = QTextBlockFormat()
            char_format: QTextCharFormat | None = None
            if level:
                size, top, bottom = _HEADING_STYLE.get(level, _HEADING_STYLE[3])
                block_format.setTopMargin(top)
                block_format.setBottomMargin(bottom)
                char_format = QTextCharFormat()
                # 组件样式表已指定像素字号，标题上只有磅值能覆盖它
                char_format.setFontPointSize(size * 72 / self._browser.logicalDpiY())
                char_format.setFontWeight(QFont.Weight.DemiBold)
            elif is_fence:
                block_format.setBackground(QColor('#1a181e' if dark else '#1f1d24'))
                block_format.setLeftMargin(8)
                block_format.setRightMargin(8)
                char_format = fence_text
            else:
                block_format.setLineHeight(160, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
                if source.property(QTextFormat.Property.BlockQuoteLevel):
                    block_format.setBackground(QColor('#1f2b3a' if dark else '#eef5fc'))
            blocks.append((block.position(), block_format, char_format))

            iterator = block.begin()
            while not iterator.atEnd():
                fragment = iterator.fragment()
                if fragment.charFormat().isAnchor():
                    fragments.append((fragment.position(), fragment.length(), link))
                elif fragment.charFormat().fontFixedPitch() and not is_fence:
                    fragments.append((fragment.position(), fragment.length(), inline_code))
                iterator += 1
            block = block.next()

        cursor = QTextCursor(document)
        cursor.beginEditBlock()
        for position, block_format, char_format in blocks:
            cursor.setPosition(position)
            cursor.mergeBlockFormat(block_format)
            if char_format is not None:
                cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                cursor.mergeCharFormat(char_format)
        for position, length, char_format in fragments:
            cursor.setPosition(position)
            cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
            cursor.mergeCharFormat(char_format)
        self._style_tables(palette.border, '#2a2d34' if dark else '#f3f5f8')
        cursor.endEditBlock()

    def _style_tables(self, border_color: str, header_color: str) -> None:
        for frame in self._browser.document().rootFrame().childFrames():
            if not isinstance(frame, QTextTable):
                continue
            table_format = frame.format()
            table_format.setBorder(1)
            table_format.setBorderBrush(QColor(border_color))
            table_format.setBorderCollapse(True)
            table_format.setCellSpacing(0)
            table_format.setCellPadding(8)
            table_format.setTopMargin(10)
            table_format.setBottomMargin(16)
            frame.setFormat(table_format)
            for column in range(frame.columns()):
                cell = frame.cellAt(0, column)
                cell_format = cell.format()
                cell_format.setBackground(QColor(header_color))
                cell.setFormat(cell_format)

    def _apply_theme_styles(self) -> None:
        palette = current_palette(isDarkTheme())
        self._side_panel.setStyleSheet(
            f"""
            QWidget#HelpSidePanel {{
                background-color: {palette.surface_subtle};
                border-right: 1px solid {palette.border};
            }}
            QListWidget#HelpDocList, QListWidget#HelpTocList {{
                background: transparent;
                outline: none;
            }}
            QListWidget#HelpDocList::item, QListWidget#HelpTocList::item {{
                padding: 5px 8px;
                border-radius: {CONTROL_RADIUS}px;
                color: {palette.text_primary};
            }}
            QListWidget#HelpDocList::item:selected, QListWidget#HelpTocList::item:selected {{
                background-color: {palette.surface};
                color: {palette.accent_ink};
            }}
            """
        )
        self._top_bar.setStyleSheet(
            f"""
            QWidget#HelpTopBar {{
                background-color: transparent;
                border-bottom: 1px solid {palette.border};
            }}
            """
        )
        self._breadcrumb_label.setStyleSheet(
            f'color: {palette.text_secondary}; font-size: 12px;'
        )
        self._browser.setStyleSheet(
            f"""
            QTextBrowser#HelpContentBrowser {{
                background-color: transparent;
                color: {palette.text_primary};
                font-size: 14px;
            }}
            """
        )

    def _on_theme_changed(self, *_args) -> None:
        self._apply_theme_styles()
        if self._current_doc is not None:
            scroll_val = self._browser.verticalScrollBar().value()
            markdown_text = read_doc_text(self._current_doc.path)
            if markdown_text is not None:
                self._render_markdown(markdown_text)
                self._headings = self._read_headings()
                self._browser.verticalScrollBar().setValue(scroll_val)

    def on_interface_shown(self) -> None:
        self._apply_theme_styles()
        if not self._loaded:
            self.reload_docs()
        elif self._visible_docs() != self._docs:
            self._docs = self._visible_docs()
            self._on_search_changed(self._search_edit.text())

    def _load_guides(self) -> list[HelpDoc]:
        guides: list[HelpDoc] = []
        for relative in self._guides:
            path = Path(os_utils.get_work_dir()) / relative
            text = read_doc_text(path)
            if text is None:
                log.warning(f'使用指南无法读取：{relative}')
                continue
            guides.append(HelpDoc(
                doc_id=Path(relative).with_suffix('').as_posix(),
                title=extract_doc_title(text, path.stem),
                path=path,
                group=gt('使用指南'),
            ))
        return guides

    def _visible_docs(self) -> list[HelpDoc]:
        if not self._guides and not self._public_docs:
            return self._all_docs
        env_config = getattr(self.ctx, 'env_config', None)
        if env_config is not None and env_config.developer_mode:
            return self._all_docs
        guide_ids = {Path(relative).with_suffix('').as_posix() for relative in self._guides}
        return [
            doc for doc in self._all_docs
            if doc.doc_id in guide_ids
            or (doc.doc_id.startswith(self._public_docs) and doc.path.name != 'README.md')
        ]

    def reload_docs(self) -> None:
        self._all_docs = self._load_guides() + discover_docs(self._docs_root)
        self._docs = self._visible_docs()
        self._doc_by_id = {doc.doc_id: doc for doc in self._all_docs}
        self._loaded = True
        self._populate_doc_list(self._docs)

        if self._docs:
            self.show_document(self._docs[0].doc_id)
        else:
            self._breadcrumb_label.setText(gt('帮助'))
            self._browser.document().setMarkdown(
                f'### {gt("暂无本地文档")}\n\n`{self._docs_root}`'
            )

    def _populate_doc_list(self, docs: list[HelpDoc], snippets: dict[str, str] | None = None) -> None:
        self._doc_list.blockSignals(True)
        self._doc_list.clear()
        for doc in docs:
            label = f'[{doc.group}] {doc.title}' if doc.group != '通用' else doc.title
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, doc.doc_id)
            if snippets and doc.doc_id in snippets:
                item.setToolTip(snippets[doc.doc_id])
            self._doc_list.addItem(item)
        self._doc_list.blockSignals(False)

    def _read_headings(self) -> list[_Heading]:
        headings: list[_Heading] = []
        used: dict[str, int] = {}
        block = self._browser.document().begin()
        while block.isValid():
            level = block.blockFormat().headingLevel()
            title = block.text().strip()
            if 1 <= level <= 3 and title:
                headings.append(_Heading(unique_anchor(title, used), title, level, block.blockNumber()))
            block = block.next()
        return headings

    def _populate_toc(self) -> None:
        self._toc_list.blockSignals(True)
        self._toc_list.clear()
        for heading in self._headings:
            indent = '  ' * (heading.level - 1)
            item = QListWidgetItem(f'{indent}{heading.title}')
            item.setData(Qt.ItemDataRole.UserRole, heading.block)
            self._toc_list.addItem(item)
        self._toc_list.blockSignals(False)

    def show_document(self, doc_id: str, anchor: str = '') -> bool:
        if not self._loaded:
            self.reload_docs()

        doc = self._doc_by_id.get(doc_id)
        if doc is None:
            return False

        markdown_text = read_doc_text(doc.path)
        if markdown_text is None:
            return False

        self._content_stack.setCurrentIndex(0)
        self._current_doc = doc
        self._breadcrumb_label.setText(f'{gt("帮助")}  ›  {doc.group}  ›  {doc.title}')
        self._render_markdown(markdown_text)
        self._browser.moveCursor(QTextCursor.MoveOperation.Start)
        self._headings = self._read_headings()
        self._populate_toc()
        self._select_in_doc_list(doc_id)

        if anchor:
            self._scroll_to_anchor(anchor)
        return True

    def _select_in_doc_list(self, doc_id: str) -> None:
        selected = -1
        for row in range(self._doc_list.count()):
            if self._doc_list.item(row).data(Qt.ItemDataRole.UserRole) == doc_id:
                selected = row
                break
        self._doc_list.blockSignals(True)
        self._doc_list.setCurrentRow(selected)
        self._doc_list.blockSignals(False)

    def _scroll_to_anchor(self, anchor: str) -> bool:
        index = find_anchor(anchor, [(heading.anchor, heading.title) for heading in self._headings])
        if index is None:
            return False
        self._scroll_to_block(self._headings[index].block)
        return True

    def _scroll_to_block(self, block_number: int) -> None:
        document = self._browser.document()
        block = document.findBlockByNumber(block_number)
        if not block.isValid():
            return
        self._browser.setTextCursor(QTextCursor(block))
        top = document.documentLayout().blockBoundingRect(block).top()
        self._browser.verticalScrollBar().setValue(int(top))

    def _on_search_changed(self, text: str) -> None:
        query = text.strip()
        if not query:
            self._populate_doc_list(self._docs)
            return

        hits = search_docs(self._docs, query, limit=40)
        docs = [hit.doc for hit in hits]
        snippets = {hit.doc.doc_id: hit.snippet for hit in hits if hit.snippet}
        self._populate_doc_list(docs, snippets=snippets)

    def _on_doc_item_selected(self, current: QListWidgetItem | None, _previous=None) -> None:
        if current is None:
            return
        doc_id = current.data(Qt.ItemDataRole.UserRole)
        if doc_id:
            self.show_document(doc_id)

    def _on_toc_item_selected(self, current: QListWidgetItem | None, _previous=None) -> None:
        if current is None:
            return
        self._content_stack.setCurrentIndex(0)
        self._scroll_to_block(current.data(Qt.ItemDataRole.UserRole))

    def _on_anchor_clicked(self, url: QUrl) -> None:
        if url.scheme() in ('http', 'https', 'mailto'):
            QDesktopServices.openUrl(url)
            return
        decoded = QUrl.ComponentFormattingOption.FullyDecoded
        fragment = url.fragment(decoded)
        relative = url.path(decoded)
        if not relative:
            self._scroll_to_anchor(fragment)
            return

        target = self._find_linked_doc(relative)
        if target is not None:
            self.show_document(target.doc_id, fragment)
            return
        self.show_info_bar(gt('无法在帮助中心打开'), relative, duration=3000)

    def _find_linked_doc(self, relative: str) -> HelpDoc | None:
        if self._current_doc is None:
            return None
        path = (self._current_doc.path.parent / relative).resolve()
        if path.is_dir():
            path = path / 'README.md'
        return next((doc for doc in self._all_docs if doc.path.resolve() == path), None)
