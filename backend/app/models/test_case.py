"""
测试用例模型（简化版）

实现测试用例的直接存储管理，支持富文本和自动编号
"""

import uuid
from enum import Enum
from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing import TYPE_CHECKING

from app.models.base import BaseModel, SoftDeleteMixin

if TYPE_CHECKING:
    from app.models.project import Project
    from app.models.project import Project
    from app.models.user import User
    from app.models.requirement_document import RequirementDocument


class CasePriority(str, Enum):
    """
    用例优先级枚举
    
    Attributes:
        P0: 最高优先级
        P1: 高优先级
        P2: 中优先级
        P3: 低优先级
    """
    P0 = "P0"
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


class TestCase(BaseModel, SoftDeleteMixin):
    """
    测试用例
    
    直接存储用例的所有信息，包含6位自动生成的用例编号
    
    Attributes:
        id: UUID 主键
        project_id: 所属项目 ID
        case_number: 用例编号 (6位，自动生成，格式: TC0001)
        title: 用例标题
        precondition: 前置条件
        steps: 操作步骤 (富文本/HTML)
        expected_result: 期望结果 (富文本/HTML)
        priority: 优先级
        status: 用例状态 (从配置表获取)
        module: 所属模块 (从配置表获取，可空)
        created_by_id: 创建人 ID
    """
    
    __tablename__ = "test_cases"
    
    # ============== 基本信息 ==============
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="所属项目 ID",
    )
    
    case_number: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        index=True,
        comment="用例编号 (6位，项目内唯一，如: TC0001)",
    )
    
    title: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        comment="用例标题",
    )
    
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("requirement_documents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="所属需求文档 ID",
    )
    
    # ============== 用例内容 ==============
    precondition: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="前置条件",
    )
    
    steps: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment="操作步骤 (支持富文本/HTML)",
    )
    
    expected_result: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment="期望结果 (支持富文本/HTML)",
    )
    
    # ============== 管理属性 ==============
    priority: Mapped[CasePriority] = mapped_column(
        String(10),
        default=CasePriority.P2,
        nullable=False,
        comment="优先级",
    )
    
    status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="用例状态 (关联配置表)",
    )
    
    module: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="所属模块 (关联配置表)",
    )

    case_type: Mapped[str] = mapped_column(
        String(50),
        default="功能测试",
        nullable=True,
        comment="用例类型 (功能测试/异常测试/安全测试/性能测试)",
    )

    case_type: Mapped[str] = mapped_column(
        String(50),
        default="功能测试",
        nullable=True,
        comment="用例类型 (功能测试/异常测试/安全测试/性能测试)",
    )
    
    # ============== 创建人 ==============
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        comment="创建人 ID",
    )
    
    # ============== 关联关系 ==============
    project: Mapped["Project"] = relationship(
        "Project",
        back_populates="test_cases",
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
    
    requirement_document: Mapped["RequirementDocument"] = relationship(
        "RequirementDocument",
        back_populates="test_cases",
    )
    
    def __repr__(self) -> str:
        return f"<TestCase(id={self.id}, number={self.case_number}, title={self.title})>"
