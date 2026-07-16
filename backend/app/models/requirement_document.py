"""
需求文档模型

用于组织测试用例，替代原来的直接项目关联
"""

import uuid
from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import ForeignKey, String, Text, Integer, DateTime
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing import TYPE_CHECKING, List
from datetime import datetime, timezone

from app.models.base import BaseModel, SoftDeleteMixin

if TYPE_CHECKING:
    from app.models.project import Project
    from app.models.test_case import TestCase
    from app.models.user import User

class RequirementDocument(BaseModel, SoftDeleteMixin):
    """
    需求文档
    
    Attributes:
        id: UUID 主键
        project_id: 所属项目 ID
        name: 文档名称
        link: 文档链接 (可选)
        code: 文档编码 (4位，项目内唯一，用于生成用例编号)
        created_by_id: 创建人 ID
    """
    
    __tablename__ = "requirement_documents"
    
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="所属项目 ID",
    )
    
    name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        comment="文档名称",
    )
    
    link: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="文档链接",
    )
    
    code: Mapped[str] = mapped_column(
        String(10), # Allow some flexibility, but logic will enforce 4 chars
        nullable=False,
        comment="文档编码 (用于ID生成)",
    )
    
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="创建人 ID",
    )

    # ============== 扩展字段 (兼容 RAG/文件上传) ==============
    filename: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="文件名 (如果是上传的文件)",
    )
    
    version: Mapped[int] = mapped_column(
        Integer,
        default=1,
        nullable=False,
        comment="版本号",
    )
    
    file_hash: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment="文件 SHA256 哈希",
    )
    
    file_size: Mapped[int | None] = mapped_column(
        Integer,
        default=0,
        nullable=True,
        comment="文件大小(Bytes)",
    )
    
    @property
    def created_by_name(self):
        if self.is_ai and not self.created_by_id:
            return "Auto"
        return self.created_by.username if self.created_by else "Unknown"
        
    @property
    def updated_by_name(self):
        return self.updated_by.username if self.updated_by else "Unknown"
    
    status: Mapped[str] = mapped_column(
        String(20),
        default="pending",
        nullable=False,
        comment="处理状态 (pending/processing/completed/failed)",
    )
    
    chunk_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="分块数量",
    )
    
    uploader_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        comment="上传者 ID",
    )
    
    source: Mapped[str] = mapped_column(
        String(20),
        default="library",
        nullable=False,
        comment="文档来源 (ai/library)",
    )
    
    is_ai: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="是否为 AI 生成/采纳的文档",
    )
    
    is_folder: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="是否为文件夹",
    )
    
    sort_order: Mapped[int] = mapped_column(
        default=0,
        nullable=False,
        comment="排序顺序",
    )
    
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("requirement_documents.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="父级目录 ID",
    )
    
    children: Mapped[List["RequirementDocument"]] = relationship(
        "RequirementDocument",
        back_populates="parent",
        cascade="all, delete-orphan",
    )
    
    parent: Mapped["RequirementDocument"] = relationship(
        "RequirementDocument",
        back_populates="children",
        remote_side="RequirementDocument.id",
    )
    
    # 兼容 vector_store 的 content 字段 (如果存在)
    # 暂时不需要
    
    # Relationships
    project: Mapped["Project"] = relationship(
        "Project",
        back_populates="requirement_documents",
    )
    
    test_cases: Mapped[List["TestCase"]] = relationship(
        "TestCase",
        back_populates="requirement_document",
        cascade="all, delete-orphan",
    )
    
    created_by: Mapped["User"] = relationship(
        "User",
        foreign_keys=[created_by_id],
    )
    
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="更新人 ID",
    )
    
    updated_by: Mapped["User"] = relationship(
        "User",
        foreign_keys=[updated_by_id],
    )
