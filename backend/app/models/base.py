"""
基础模型模块

提供所有模型共用的基类、Mixin 和工具函数
"""

import uuid
from datetime import datetime, timezone
from typing import Any, TYPE_CHECKING

from sqlalchemy import DateTime, text, ForeignKey
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, declared_attr

if TYPE_CHECKING:
    from app.models.user import User

from app.core.database import Base


def utc_now() -> datetime:
    """获取当前 UTC 时间"""
    return datetime.now(timezone.utc)


class TimestampMixin:
    """
    时间戳 Mixin
    
    提供 created_at 和 updated_at 字段
    """
    
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
        comment="创建时间",
    )
    
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
        comment="更新时间",
    )


class SoftDeleteMixin:
    """
    软删除 Mixin
    
    提供 is_deleted 和 deleted_at 字段，实现软删除功能
    """
    
    is_deleted: Mapped[bool] = mapped_column(
        default=False,
        nullable=False,
        comment="是否已删除",
    )
    
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        default=None,
        nullable=True,
        comment="删除时间",
    )

    def soft_delete(self) -> None:
        """统一软删除方法（避免不同模块重复手写或缺失调用报错）"""
        self.is_deleted = True
        self.deleted_at = datetime.now(timezone.utc)
class UserTrackingMixin:
    """
    用户追踪 Mixin
    
    提供 created_by_id 和 updated_by_id 字段
    """
    
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="创建人 ID",
    )
    
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="更新人 ID",
    )

    @declared_attr
    def created_by(cls) -> Mapped["User"]:
        return relationship(
            "User",
            foreign_keys=[cls.created_by_id],
            lazy="selectin",
        )
    
    @declared_attr
    def updated_by(cls) -> Mapped["User"]:
        return relationship(
            "User",
            foreign_keys=[cls.updated_by_id],
            lazy="selectin",
        )



class BaseModel(Base, TimestampMixin):
    """
    模型基类
    
    所有业务模型都应继承此基类，提供：
    - UUID 主键
    - 创建时间 / 更新时间
    - 租户 ID (多租户隔离)
    
    Attributes:
        id: UUID 主键
        tenant_id: 租户 ID
        created_at: 创建时间
        updated_at: 更新时间
    """
    
    __abstract__ = True
    
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        comment="主键 ID",
    )
    
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        default=uuid.UUID("00000000-0000-0000-0000-000000000000"),
        comment="租户 ID (多租户隔离约束)",
    )
    
    def to_dict(self) -> dict[str, Any]:
        """将模型转换为字典"""
        return {
            column.name: getattr(self, column.name)
            for column in self.__table__.columns
        }
