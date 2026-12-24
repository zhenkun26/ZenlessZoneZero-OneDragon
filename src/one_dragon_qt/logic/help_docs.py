"""内嵌帮助文档扫描、Markdown 目录解析与检索逻辑（纯 Python，无 Qt 依赖）。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_HEADING_RE = re.compile(r'^(#{1,3})\s+(.+?)\s*$')
_FENCE_RE = re.compile(r'^```')
_FRONT_MATTER_RE = re.compile(r'\A---\r?\n.*?\r?\n---[ \t]*(?:\r?\n|\Z)', re.DOTALL)
_SLUG_STRIP_RE = re.compile(r'[^\w\u4e00-\u9fff\- ]+')


@dataclass(frozen=True)
class HelpDoc:
    """单篇帮助文档元数据。"""

    doc_id: str
    title: str
    path: Path
    group: str = '通用'


@dataclass(frozen=True)
class DocSection:
    """Markdown 文档中的单个标题小节。"""

    anchor: str
    level: int
    title: str
    body: str


@dataclass(frozen=True)
class DocSearchHit:
    """文档搜索命中结果。"""

    doc: HelpDoc
    section: DocSection | None
    snippet: str
    score: int


def read_doc_text(path: Path) -> str | None:
    """读取文档正文并去掉开头的 YAML 元数据，无法读取或不是 UTF-8 时返回 None。"""
    try:
        text = path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        return None
    return _FRONT_MATTER_RE.sub('', text, count=1)


def slugify_anchor(title: str) -> str:
    """将标题转换为稳定锚点 ID。"""
    cleaned = _SLUG_STRIP_RE.sub('', title.strip().lower())
    return re.sub(r'\s+', '-', cleaned).strip('-') or 'section'


def unique_anchor(title: str, used: dict[str, int]) -> str:
    """生成文档内唯一的锚点，重复标题依次追加 -1、-2。used 由调用方在同一篇文档内复用。"""
    base = slugify_anchor(title)
    count = used.get(base, 0)
    used[base] = count + 1
    return base if count == 0 else f'{base}-{count}'


def find_anchor(target: str, headings: list[tuple[str, str]]) -> int | None:
    """在 `(锚点, 标题)` 列表中查找目标，返回下标。

    依次按锚点和标题原文比较。GitHub 生成的锚点会保留连续的连字符，比较时合并。
    """
    wanted = target.strip()
    slug = re.sub(r'-+', '-', slugify_anchor(wanted)).strip('-')
    for index, (anchor, _title) in enumerate(headings):
        if re.sub(r'-+', '-', anchor).strip('-') == slug:
            return index
    for index, (_anchor, title) in enumerate(headings):
        if title.strip() == wanted:
            return index
    return None


def extract_doc_title(text: str, fallback: str) -> str:
    """优先提取首个一级标题，否则回退为文件名。"""
    in_fence = False
    for line in text.splitlines():
        if _FENCE_RE.match(line.strip()):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = _HEADING_RE.match(line)
        if match and len(match.group(1)) == 1:
            return match.group(2).strip()
    return fallback


def parse_markdown_sections(text: str) -> list[DocSection]:
    """解析 Markdown 中的 #/##/### 标题小节，自动跳过代码块内伪标题。"""
    sections: list[DocSection] = []
    current_level = 0
    current_title = ''
    current_anchor = ''
    current_lines: list[str] = []
    used_anchors: dict[str, int] = {}
    in_fence = False

    def flush() -> None:
        if current_title:
            sections.append(
                DocSection(
                    anchor=current_anchor,
                    level=current_level,
                    title=current_title,
                    body='\n'.join(current_lines).strip(),
                )
            )

    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if _FENCE_RE.match(stripped):
            in_fence = not in_fence
            if current_title:
                current_lines.append(raw_line)
            continue

        if not in_fence:
            match = _HEADING_RE.match(raw_line)
            if match:
                flush()
                current_level = len(match.group(1))
                current_title = match.group(2).strip()
                current_anchor = unique_anchor(current_title, used_anchors)
                current_lines = []
                continue

        if current_title:
            current_lines.append(raw_line)

    flush()
    return sections


def _group_for_relative_path(rel_path: Path) -> str:
    parts = rel_path.parts
    if len(parts) <= 1:
        return '通用'
    top = parts[0]
    group_map = {
        'develop': '开发文档',
        'game': '游戏资料',
        '运维指南': '运维指南',
    }
    return group_map.get(top, top)


def discover_docs(docs_root: str | Path) -> list[HelpDoc]:
    """扫描 docs_root 下所有 Markdown 文档，返回稳定排序后的文档列表。"""
    root = Path(docs_root)
    if not root.is_dir():
        return []

    docs: list[HelpDoc] = []
    for path in sorted(root.rglob('*.md')):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        doc_id = rel.with_suffix('').as_posix()
        text = read_doc_text(path)
        if text is None:
            continue
        title = extract_doc_title(text, path.stem)
        group = _group_for_relative_path(rel)
        docs.append(HelpDoc(doc_id=doc_id, title=title, path=path, group=group))

    group_order = {'通用': 0, '运维指南': 1, '游戏资料': 2, '开发文档': 3}
    docs.sort(key=lambda d: (group_order.get(d.group, 9), d.doc_id.lower()))
    return docs


def _make_snippet(text: str, needle: str, radius: int = 36) -> str:
    single = ' '.join(text.split())
    if not single:
        return ''
    idx = single.lower().find(needle)
    if idx < 0:
        return single[: radius * 2]
    start = max(0, idx - radius)
    end = min(len(single), idx + len(needle) + radius)
    prefix = '…' if start > 0 else ''
    suffix = '…' if end < len(single) else ''
    return f'{prefix}{single[start:end]}{suffix}'


def search_docs(
    docs: list[HelpDoc],
    query: str,
    limit: int = 20,
) -> list[DocSearchHit]:
    """按文档标题 > 小节标题 > 正文命中的权重检索帮助文档。"""
    needle = query.strip().lower()
    if not needle or limit <= 0:
        return []

    hits: list[DocSearchHit] = []
    for doc in docs:
        text = read_doc_text(doc.path)
        if text is None:
            continue

        best_hit: DocSearchHit | None = None
        if needle in doc.title.lower():
            score = 0 if doc.title.lower().startswith(needle) else 1
            best_hit = DocSearchHit(
                doc=doc,
                section=None,
                snippet=_make_snippet(text, needle),
                score=score,
            )

        for section in parse_markdown_sections(text):
            if needle in section.title.lower():
                candidate = DocSearchHit(
                    doc=doc,
                    section=section,
                    snippet=section.title,
                    score=2,
                )
            elif needle in section.body.lower():
                candidate = DocSearchHit(
                    doc=doc,
                    section=section,
                    snippet=_make_snippet(section.body, needle),
                    score=3,
                )
            else:
                continue

            if best_hit is None or candidate.score < best_hit.score:
                best_hit = candidate

        if best_hit is not None:
            hits.append(best_hit)

    hits.sort(key=lambda h: (h.score, h.doc.title.lower()))
    return hits[:limit]
