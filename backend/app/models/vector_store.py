"""
向量存储模型

定义 pgvector 相关的数据表，用于存储文档向量。
"""

import uuid
from datetime import datetime, timezone

from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.requirement_document import RequirementDocument


class DocumentChunk(Base):
    """
    文档分块表
    
    存储需求文档的分块内容及其向量表示。
    
    Attributes:
        id: UUID 主键
        document_id: 所属文档 ID
        project_id: 所属项目 ID
        chunk_index: 分块索引
        content: 分块文本内容
        embedding: 向量表示 (pgvector)
        metadata: 扩展元数据
    """
    
    __tablename__ = "document_chunks"
    
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        comment="主键 ID",
    )
    
    # ============== 文档关联 ==============
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
        comment="所属文档 ID",
    )
    
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
        comment="所属项目 ID",
    )
    
    # ============== 分块信息 ==============
    chunk_index: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        comment="分块索引（从 0 开始）",
    )
    
    content: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment="分块文本内容",
    )
    
    # ============== 向量存储 (pgvector) ==============
    # 使用 1536 维向量（OpenAI text-embedding-3-small 默认维度）
    # 可通过配置调整
    embedding: Mapped[list[float]] = mapped_column(
        Vector(1536),
        nullable=True,
        comment="文本向量 (pgvector)",
    )
    
    # ============== 元数据 ==============
    source_file: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="源文件名",
    )
    
    page_number: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="页码（PDF 适用）",
    )
    
    # ============== 时间戳 ==============
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )
    
    def __repr__(self) -> str:
        return f"<DocumentChunk(id={self.id}, doc={self.document_id}, index={self.chunk_index})>"


