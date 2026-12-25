"""
通用跨实体关联表模型（work_item_links）

v2.3 建表硬规范：
- source_id / target_id 严格采用 String(128)（兼容 36 位 UUID、40 位 Git Commit SHA 及外部文档 ID）；
- 携带 source_project_id / target_project_id（可空 UUID）供后期开启 members_only 时过滤快照防跨项目标题泄密；
- 唯一约束 uq_work_item_links + 正反向双复合索引保障秒级双向检索。
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class WorkItemLink(BaseModel):
    """跨模块通用工作项关联关系（支持 需求 ↔ 任务 ↔ 缺陷 ↔ 测试用例 ↔ 执行记录 ↔ Git Commit）"""

    __tablename__ = "work_item_links"

    source_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="源实体类型（如 defect / requirement / task / test_case / execution / commit）",
    )
    source_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="源实体标识（String(128) 兼容 UUID 与 40 位 Commit SHA）",
    )
    source_project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        index=True,
        comment="源实体所属项目 ID（可空，供项目数据权限域过滤防泄密）",
    )
    relation_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="relates_to",
        comment="关系类型（found_in / blocks / relates_to / generated_from / fixes）",
    )
    target_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="目标实体类型（如 defect / test_case / test_plan / execution / commit / document）",
    )
    target_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="目标实体标识（String(128) 兼容 UUID 与 40 位 Commit SHA）",
    )
    target_project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        index=True,
        comment="目标实体所属项目 ID（可空，供项目数据权限域过滤防泄密）",
    )
    target_meta: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
        default=dict,
        comment="轻量目标快照（title/code/url_path 等，目标模块关闭时仍可安全展示）",
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="创建人 ID",
    )

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "source_type",
            "source_id",
            "relation_type",
            "target_type",
            "target_id",
            name="uq_work_item_links",
        ),
        Index("ix_work_item_links_source", "tenant_id", "source_type", "source_id"),
        Index("ix_work_item_links_target", "tenant_id", "target_type", "target_id"),
    )


__all__ = ["WorkItemLink"]
