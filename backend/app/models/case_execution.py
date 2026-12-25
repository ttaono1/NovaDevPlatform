"""
用例执行记录模型

记录测试用例的执行历史和结果
"""

import uuid
from enum import Enum
from datetime import datetime
from sqlalchemy import ForeignKey, String, Integer, Text, DateTime
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing import TYPE_CHECKING, Any

from app.models.base import BaseModel

if TYPE_CHECKING:
    from app.models.test_case import TestCase
    from app.models.execution_suite import ExecutionSuite
    from app.models.user import User


class ExecutionResult(str, Enum):
    """
    执行结果枚举
    
    Attributes:
        PASS: 通过
        FAIL: 失败
        BLOCKED: 阻塞
        SKIP: 跳过
    """
    PASS = "pass"
    FAIL = "fail"
    BLOCKED = "blocked"
    SKIP = "skip"


class CaseExecutionRecord(BaseModel):
    """
    用例执行记录
    
    记录每次测试用例的执行详情和结果
    
    Attributes:
        id: UUID 主键
        suite_id: 所属测试套件 ID
        case_id: 测试用例 ID
        result: 执行结果
        executor_id: 执行人 ID
        executed_at: 执行时间
        duration_ms: 执行耗时(毫秒)
        comments: 备注说明
        attachments: 附件信息(截图、日志等)
    """
    
    __tablename__ = "case_execution_records"
    
    suite_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("execution_suites.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属测试套件 ID",
    )
    
    case_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_cases.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="测试用例 ID（删用例置空保留审计流水）",
    )

    suite_case_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("suite_cases.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="关联套件执行项 ID",
    )

    snap_case_number: Mapped[str | None] = mapped_column(String(50), nullable=True, comment="执行时用例编号快照")
    snap_title: Mapped[str | None] = mapped_column(String(200), nullable=True, comment="执行时用例标题快照")
    from_status: Mapped[str | None] = mapped_column(String(20), nullable=True, comment="变更前状态")
    to_status: Mapped[str | None] = mapped_column(String(20), nullable=True, comment="变更后状态")
    step_results_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True, comment="逐步骤打标结果")
    env_label: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="执行环境/端型标签")

    result: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        comment="执行结果",
    )
    
    executor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        comment="执行人 ID",
    )
    
    executed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=datetime.utcnow,
        comment="执行时间",
    )
    
    duration_ms: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="执行耗时(毫秒)",
    )
    
    comments: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="备注说明",
    )
    
    attachments: Mapped[list[Any] | dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
        default=list,
        comment="附件信息(截图、日志文件路径等，兼容历史 dict 与新 list)",
    )
    
    # 关联关系
    suite: Mapped["ExecutionSuite"] = relationship(
        "ExecutionSuite",
        foreign_keys=[suite_id],
    )
    
    case: Mapped["TestCase"] = relationship(
        "TestCase",
        foreign_keys=[case_id],
    )
    
    executor: Mapped["User"] = relationship(
        "User",
        foreign_keys=[executor_id],
    )
    
    @property
    def case_title(self) -> str:
        if self.snap_title:
            return self.snap_title
        return self.case.title if self.case else "已删除用例"
        
    @property
    def executor_name(self) -> str:
        if not self.executor:
            return "Unknown User"
        return self.executor.full_name or self.executor.username

    def __repr__(self) -> str:
        return f"<CaseExecutionRecord(id={self.id}, case_id={self.case_id}, result={self.result})>"
