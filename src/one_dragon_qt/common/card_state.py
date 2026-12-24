"""设置卡状态标记与 Master-Detail 列表过滤纯逻辑（无 Qt 依赖，可单测）。"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CardMeta:
    """单个设置卡的状态与文档元数据。"""

    key: str
    title: str
    doc_link: str = ''
    default_value: Any = None
    has_default: bool = True
    is_account_override: bool = False
    shared_text: str = ''
    reset_reason: str = ''


@dataclass(frozen=True)
class BadgeState:
    """渲染设置卡徽章与悬停操作所需的计算结果。"""

    show_pill: bool
    pill_text: str
    pill_tone: str
    can_reset: bool
    reset_label: str
    tooltip: str
    doc_link: str


def compute_badge_state(current_value: Any, meta: CardMeta) -> BadgeState:
    """根据当前值与元数据计算卡片徽章与「恢复默认 / 恢复共享 / 说明 ↗」状态。"""
    if meta.is_account_override:
        if meta.shared_text:
            tip = f'共享方案：{meta.shared_text}。悬停卡片可恢复共享'
        else:
            tip = '本账号独有配置，悬停卡片可恢复共享'
        return BadgeState(
            show_pill=True,
            pill_text='本账号独有',
            pill_tone='info',
            can_reset=True,
            reset_label='恢复共享',
            tooltip=tip,
            doc_link=meta.doc_link,
        )

    is_modified = meta.has_default and current_value != meta.default_value
    if is_modified:
        tip = meta.reset_reason or '与默认值不同，悬停卡片可恢复默认'
        return BadgeState(
            show_pill=True,
            pill_text='已修改',
            pill_tone='accent',
            can_reset=not bool(meta.reset_reason),
            reset_label='恢复默认',
            tooltip=tip,
            doc_link=meta.doc_link,
        )

    return BadgeState(
        show_pill=False,
        pill_text='',
        pill_tone='',
        can_reset=False,
        reset_label='恢复默认',
        tooltip='',
        doc_link=meta.doc_link,
    )


def filter_master_items(
    items: Iterable[tuple[str, str]],
    query: str,
) -> list[str]:
    """按关键字过滤 Master-Detail 左侧列表项，保持原始顺序。

    Args:
        items: `(route_key, display_text)` 序列。
        query: 搜索关键字，为空时返回全部 `route_key`。
    """
    needle = query.strip().lower()
    if not needle:
        return [key for key, _text in items]
    return [
        key
        for key, text in items
        if needle in text.lower() or needle in key.lower()
    ]
