"""
通知中心语义载荷与可插拔通道协议（严禁导入任何业务域或 ai_platform 模型）
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Protocol

from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class NotificationField:
    label: str
    value: str


@dataclass
class NotificationMessage:
    """
    渠道无关的标准通知语义载荷：
    业务模块只负责填充业务字段，由各通道 Provider 渲染为对应格式（站内信 / 飞书卡片 / 企微 / 钉钉 / 邮件）。
    高定制场景（如飞书审批交互卡、现有缺陷精细模板卡）可通过 channel_overrides 透传。
    """

    tenant_id: uuid.UUID
    source: str
    event_type: str
    title: str
    summary: str = ""
    recipients: list[uuid.UUID] = field(default_factory=list)
    actor_id: uuid.UUID | None = None
    channels: tuple[str, ...] = ("in_app",)
    fields: list[NotificationField] = field(default_factory=list)
    link_type: str | None = None
    link_id: str | None = None
    action_url: str | None = None
    dedup_key: str | None = None
    extra_data: dict[str, Any] = field(default_factory=dict)
    channel_overrides: dict[str, Any] = field(default_factory=dict)


class ChannelProvider(Protocol):
    async def send(self, db: AsyncSession, message: NotificationMessage) -> Any: ...


@dataclass(frozen=True)
class DueReminderItem:
    """供定时到期/逾期扫描使用的领域无关待办条目"""

    entity_type: str
    entity_id: str
    display_num: str
    title: str
    status: str
    priority: str
    due_at: datetime | None
    recipient_user_ids: tuple[uuid.UUID, ...]
    detail_path: str
    project_id: uuid.UUID | None = None


@dataclass(frozen=True)
class DigestTodoItem:
    """供每日个人待办汇总使用的领域无关条目"""

    entity_type: str
    entity_id: str
    code: str
    title: str
    status: str
    due_at: datetime | None
    assignee_user_ids: tuple[uuid.UUID, ...]


DueItemsFetcher = Callable[[AsyncSession, uuid.UUID], Awaitable[list[DueReminderItem]]]
DigestItemsFetcher = Callable[[AsyncSession, uuid.UUID], Awaitable[list[DigestTodoItem]]]


@dataclass(frozen=True)
class ReminderSourceProvider:
    """业务模块向提醒引擎注册的只读待办数据源（避免 Worker 硬查业务表）"""

    source_code: str
    fetch_due_items: DueItemsFetcher | None = None
    fetch_open_digest_items: DigestItemsFetcher | None = None
