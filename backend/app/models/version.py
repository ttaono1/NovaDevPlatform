"""
版本模型

实现项目版本管理，记录版本号、负责人、关联产品等信息
"""

import uuid
from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, SoftDeleteMixin

class Version(BaseModel, SoftDeleteMixin):
    """
    版本模型
    
    Attributes:
        id: UUID 主键
        version_number: 版本号 (如: v1.0.0)
        version_name: 版本名称 (如: 2024年春季大版本)
        project_id: 所属项目 ID
        product_name: 关联产品名称
        project_manager: 项目经理
        dev_manager: 开发经理
        test_manager: 测试经理
        created_by_id: 创建人 ID
    """
    
    __tablename__ = "versions"
    
    version_number: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="版本号",
    )
    
    version_name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        comment="版本名称",
    )
    
    product_name: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="关联产品",
    )
    
    project_manager: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="项目经理",
    )
    
    dev_manager: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="开发经理",
    )
    
    test_manager: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="测试经理",
    )
    
    status: Mapped[str] = mapped_column(
        String(20),
        default="new",
        nullable=False,
        comment="版本状态: new(新建), in_progress(进行中), published(已发布)",
    )
    
    product_manager: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="产品经理",
    )
    
    # ============== 关联关系 ==============
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        comment="所属项目 ID",
    )
    
    project: Mapped["Project"] = relationship(
        "Project",
        back_populates="versions",
    )
    
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=False,
        comment="创建人 ID",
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

    def __repr__(self) -> str:
        return f"<Version(id={self.id}, number={self.version_number})>"

# 避免循环导入
from app.models.project import Project
from app.models.user import User
