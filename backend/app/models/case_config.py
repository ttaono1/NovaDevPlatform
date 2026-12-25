"""
测试用例配置模型

实现用例状态和模块的可配置管理
"""

import uuid
from sqlalchemy import ForeignKey, Integer, String, Boolean
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing import TYPE_CHECKING

from app.models.base import BaseModel

if TYPE_CHECKING:
    from app.models.project import Project


class CaseStatusConfig(BaseModel):
    """
    用例状态配置
    
    支持项目级别的自定义用例状态配置
    
    Attributes:
        id: UUID 主键
        project_id: 所属项目 ID
        status_name: 状态名称
        color: 状态颜色 (用于UI展示)
        is_default: 是否为默认状态
        sort_order: 排序顺序
    """
    
    __tablename__ = "case_status_configs"
    
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="所属项目 ID",
    )
    
    status_name: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="状态名称",
    )
    
    color: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
        default="#1890ff",
        comment="状态颜色",
    )
    
    is_default: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
        comment="是否为默认状态",
    )
    
    sort_order: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="排序顺序",
    )
    
    # 关联关系
    project: Mapped["Project"] = relationship(
        "Project",
        back_populates="case_status_configs",
    )
    
    def __repr__(self) -> str:
        return f"<CaseStatusConfig(id={self.id}, project_id={self.project_id}, status={self.status_name})>"


class CaseModuleConfig(BaseModel):
    """
    用例模块配置
    
    支持项目级别的用例模块分类配置，支持树形层级结构
    
    Attributes:
        id: UUID 主键
        project_id: 所属项目 ID
        module_name: 模块名称
        parent_id: 父模块 ID (支持树形层级)
        sort_order: 排序顺序
    """
    
    __tablename__ = "case_module_configs"
    
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="所属项目 ID（为空表示公共/跨项目模块树）",
    )
    
    module_name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        comment="模块名称",
    )
    
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("case_module_configs.id", ondelete="CASCADE"),
        nullable=True,
        comment="父模块 ID",
    )
    
    sort_order: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="排序顺序",
    )
    
    # 关联关系
    project: Mapped["Project"] = relationship(
        "Project",
        back_populates="case_module_configs",
    )
    
    # 子模块
    children: Mapped[list["CaseModuleConfig"]] = relationship(
        "CaseModuleConfig",
        back_populates="parent",
        cascade="all, delete-orphan",
    )
    
    # 父模块
    parent: Mapped["CaseModuleConfig | None"] = relationship(
        "CaseModuleConfig",
        back_populates="children",
        remote_side="CaseModuleConfig.id",
    )
    
    def __repr__(self) -> str:
        return f"<CaseModuleConfig(id={self.id}, project_id={self.project_id}, module={self.module_name})>"
