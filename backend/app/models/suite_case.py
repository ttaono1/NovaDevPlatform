"""
测试套件-用例关联模型

实现测试套件与测试用例的多对多关联，以及执行状态跟踪
"""

import uuid
from enum import Enum
from datetime import datetime
from sqlalchemy import Boolean, ForeignKey, String, DateTime, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing import TYPE_CHECKING, Any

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
    PASS = "pass"
    FAIL = "fail"
    BLOCKED = "blocked"
    NA = "na"
    DEPRECATED = "deprecated"
    # 兼容历史枚举名
    EXECUTED = "executed"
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
    
    case_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_cases.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="测试用例 ID（删用例时置空保留快照）",
    )

    execution_status: Mapped[str] = mapped_column(
        String(20),
        default="not_executed",
        nullable=False,
        comment="执行状态: not_executed / pass / fail / blocked / na / deprecated",
    )

    # ============== 入轮冻结快照 ==============
    snap_case_number: Mapped[str | None] = mapped_column(String(50), nullable=True, comment="入轮快照编号")
    snap_title: Mapped[str | None] = mapped_column(String(200), nullable=True, comment="入轮快照标题")
    snap_module: Mapped[str | None] = mapped_column(String(100), nullable=True, comment="入轮快照模块")
    snap_priority: Mapped[str | None] = mapped_column(String(10), nullable=True, comment="入轮快照优先级")
    snap_precondition: Mapped[str | None] = mapped_column(Text, nullable=True, comment="入轮快照前置条件")
    snap_steps: Mapped[str | None] = mapped_column(Text, nullable=True, comment="入轮快照步骤 HTML/文本")
    snap_steps_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True, comment="入轮快照结构化步骤")
    snap_expected: Mapped[str | None] = mapped_column(Text, nullable=True, comment="入轮快照预期结果")

    assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="执行责任人 ID（应执行人）",
    )

    executor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="实际执行记录人 ID",
    )

    prev_result: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
        comment="上一轮执行结果快照",
    )

    step_results_json: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="逐步骤打标结果 [{step_no, status, actual, attachments}]",
    )

    attachments: Mapped[list[Any]] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
        comment="执行截图/日志证据列表",
    )

    env_label: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment="端型/兼容环境标签（多端矩阵可选）",
    )

    needs_retest: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
        comment="关联缺陷全部修复后标记待复测",
    )

    # ============== AI 自主执行与复核溯源 ==============
    source: Mapped[str] = mapped_column(
        String(20),
        default="manual",
        nullable=False,
        comment="执行来源: manual / ai",
    )

    ai_exec_status: Mapped[str] = mapped_column(
        String(20),
        default="none",
        nullable=False,
        comment="AI 执行态: none / queued / running / done / unrunnable / error",
    )

    ai_skip_reason: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="AI 判定无法自动执行（unrunnable）的原因说明",
    )

    review_status: Mapped[str] = mapped_column(
        String(20),
        default="none",
        nullable=False,
        comment="AI 结果人工复核状态: none / pending / confirmed / rejected",
    )

    ai_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        comment="关联 Claude 会话 ID",
    )

    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        comment="关联 Claude 执行 Run ID",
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
    case: Mapped["TestCase | None"] = relationship(
        "TestCase",
        foreign_keys=[case_id],
    )
    
    assignee: Mapped["User | None"] = relationship(
        "User",
        foreign_keys=[assignee_id],
    )

    executor: Mapped["User | None"] = relationship(
        "User",
        foreign_keys=[executor_id],
    )
    
    def __repr__(self) -> str:
        return f"<SuiteCase(suite_id={self.suite_id}, case_id={self.case_id}, status={self.execution_status})>"
