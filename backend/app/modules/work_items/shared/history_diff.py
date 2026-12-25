"""
工作项通用字段变更 Diff 展示格式化工具（人名 / 版本 / 自定义字段）
"""

from __future__ import annotations

from typing import Any, Iterable

from app.models.user import User


def format_user_names(users: Iterable[User] | None) -> str:
    if not users:
        return "无"
    names = sorted((u.full_name or u.username or str(u.id)[:8]) for u in users)
    return "、".join(names) if names else "无"


def format_version_label(v: Any) -> str:
    if not v:
        return "无"
    return getattr(v, "version_number", None) or getattr(v, "version_name", None) or str(getattr(v, "id", ""))[:8]


def format_cf_val(val: Any) -> str:
    if val is None or val == "" or val == []:
        return "空"
    if isinstance(val, list):
        return "、".join(str(x) for x in val)
    return str(val)
