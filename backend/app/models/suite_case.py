"""
测试套件-用例关联模型

实现测试套件与测试用例的多对多关联，以及执行状态跟踪
"""

import uuid
from enum import Enum
from datetime import datetime
from sqlalchemy import ForeignKey, String, DateTime, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing import TYPE_CHECKING

from app.models.base import BaseModel

if TYPE_CHECKING:
    from app.models.test_case import TestCase
    from app.models.user import User


class ExecutionStatus(str, Enum):
    """
    执行状态枚举
    
    Attributes:
        NOT_EXECUTED: 未执行
        EXECUTED: 已执行
        BLOCKED: 阻塞
        NEXT_VERSION: 下一版本执行
    """
    NOT_EXECUTED = "not_executed"
    EXECUTED = "executed"
    BLOCKED = "blocked"
    NEXT_VERSION = "next_version"
    FAILED = "failed"


class SuiteCase(BaseModel):
    """
    测试套件-用例关联表
    
    管理测试套件中包含的用例及其执行状态
    
    Attributes:
        id: UUID 主键
        suite_id: 测试套件 ID
        case_id: 测试用例 ID
        execution_status: 执行状态
        assignee_id: 执行责任人 ID
        executed_at: 执行时间
    """
    
    __tablename__ = "suite_cases"
    
    suite_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("execution_suites.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="测试套件 ID",
    )
    
    case_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="测试用例 ID",
    )
    
    execution_status: Mapped[ExecutionStatus] = mapped_column(
        String(20),
        default=ExecutionStatus.NOT_EXECUTED,
        nullable=False,
        comment="执行状态",
    )
    
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="执行责任人 ID",
    )
    
    executed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="执行时间",
    )
    
    bug_url: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="关联 Bug 地址",
    )
    
    remarks: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="执行备注",
    )
    
    # 关联关系
    case: Mapped["TestCase"] = relationship(
        "TestCase",
        foreign_keys=[case_id],
    )
    
    assignee: Mapped["User | None"] = relationship(
        "User",
        foreign_keys=[assignee_id],
    )
    
    def __repr__(self) -> str:
        return f"<SuiteCase(suite_id={self.suite_id}, case_id={self.case_id}, status={self.execution_status})>"
