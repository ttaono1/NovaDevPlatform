"""
测试执行套件模型

实现测试执行套件管理,用于组织和跟踪测试用例的执行
"""

import uuid
from datetime import datetime
from sqlalchemy import DateTime, Float, ForeignKey, String, Text, Integer, inspect as sa_inspect
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing import TYPE_CHECKING, Any

from app.models.base import BaseModel, SoftDeleteMixin

if TYPE_CHECKING:
    from app.models.version import Version
    from app.models.user import User
    from app.models.suite_case import SuiteCase


class ExecutionSuite(BaseModel, SoftDeleteMixin):
    """
    测试执行套件
    
    用于组织测试用例的执行集合，可跨项目选择用例
    
    Attributes:
        id: UUID 主键
        name: 套件名称
        description: 套件描述
        version_id: 关联版本 ID
        owner_id: 版本负责人 ID
        created_by_id: 创建人 ID
    
    Relationships:
        version: 关联版本
        owner: 版本负责人
        created_by: 创建人
        suite_cases: 套件中的用例
    """
    
    __tablename__ = "execution_suites"
    
    # ============== 基本信息 ==============
    suite_id: Mapped[int] = mapped_column(
        Integer,
        index=True,
        unique=True,
        nullable=True, # Allow null for now to avoid insert errors if DB handles it
        comment="套件编号 (自增 ID)",
    )
    
    name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        comment="套件名称",
    )
    
    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="套件描述",
    )
    
    status: Mapped[str] = mapped_column(
        String(20),
        default="pending",
        nullable=False,
        comment="套件/轮次状态: waiting_build, pending, in_progress, closed（兼容历史 planned/completed）",
    )

    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tm_test_plans.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="所属测试计划 ID（为空表示独立轻量执行套件）",
    )

    milestone_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        index=True,
        comment="关联的项目规划测试节点 ID（如第一轮/第二轮测试节点，弱引用）",
    )

    sprint_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        index=True,
        comment="关联的开发迭代 ID（弱引用）",
    )

    requirement_ids: Mapped[list[str]] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
        comment="本轮测试验证的需求 ID 列表",
    )

    estimated_hours: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
        comment="本轮预计执行工时(h)",
    )

    round_no: Mapped[int] = mapped_column(
        Integer,
        default=1,
        nullable=False,
        comment="计划下轮次序号（默认 1）",
    )

    suite_kind: Mapped[str] = mapped_column(
        String(20),
        default="standalone",
        nullable=False,
        comment="套件类型: smoke / full / regression / standalone",
    )

    platform_type: Mapped[str] = mapped_column(
        String(20),
        default="web",
        nullable=False,
        comment="测试端类型: web / android / ios / api / mixed",
    )

    target_context_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="测试靶标上下文（Web URL/浏览器、Android APK/设备、iOS IPA/TF/设备）",
    )

    parent_suite_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("execution_suites.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="复测派生来源轮次 ID",
    )

    ai_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        index=True,
        comment="关联的 Claude 自动执行会话 ID",
    )

    ai_batch_task_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        comment="关联的 Claude 批量派发任务 ID",
    )

    ai_dispatch_generation: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="AI 派发/强停代次号（每次派发或 ai-stop 自增 1，防僵尸回包覆写）",
    )

    env_matrix: Mapped[list[Any] | dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="可选多端兼容执行矩阵配置",
    )

    start_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="计划开始时间",
    )

    end_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="计划结束时间",
    )

    actual_start_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="实际开始时间",
    )

    actual_end_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="实际结束时间",
    )

    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="结轮锁定时间",
    )
    
    # ============== 关联信息 ==============
    # version_id: Mapped[uuid.UUID | None] = mapped_column(...)  # Removed
    
    responsible_person_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="套件责任人 ID",
    )
    
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="套件负责人 ID",
    )
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        comment="创建人 ID",
    )
    
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="所属项目 ID",
    )
    
    # 关联关系
    # version: Mapped["Version | None"] = relationship(...) # Removed
    
    versions: Mapped[list["Version"]] = relationship(
        "Version",
        secondary="suite_versions",
        lazy="selectin",
    )
    
    responsible_person: Mapped["User | None"] = relationship(
        "User",
        foreign_keys=[responsible_person_id],
    )

    owner: Mapped["User | None"] = relationship(
        "User",
        foreign_keys=[owner_id],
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
    
    project: Mapped["Project"] = relationship(
        "Project",
        back_populates="execution_suites",  # Need to add this to Project model too
    )
    
    # 套件中的用例（改为 lazy="select" 防止列表查 50 条套件时一次性把全量 suite_cases 拉进内存 OOM）
    suite_cases: Mapped[list["SuiteCase"]] = relationship(
        "SuiteCase",
        cascade="all, delete-orphan",
        lazy="select",
    )

    def __repr__(self) -> str:
        return f"<ExecutionSuite(id={self.id}, name={self.name})>"

    @property
    def statistics(self):
        """计算统计信息（安全处理异步未加载关系；分离执行进度与真实有效通过率）"""
        override = getattr(self, "_statistics_override", None)
        if override is not None:
            return override

        insp = sa_inspect(self)
        if "suite_cases" in insp.unloaded:
            return {
                "total": 0,
                "passed": 0,
                "failed": 0,
                "blocked": 0,
                "skipped": 0,
                "na": 0,
                "deprecated": 0,
                "not_executed": 0,
                "next_version": 0,
                "execution_rate": 0.0,
                "pass_rate": 0.0,
                "ai_pending_pass_rate": 0.0,
            }

        total = len(self.suite_cases)
        confirmed_passed = 0
        ai_pending_passed = 0
        failed = 0
        blocked = 0
        na = 0
        deprecated = 0
        not_executed = 0

        for sc in self.suite_cases:
            raw_status = str(
                sc.execution_status.value if hasattr(sc.execution_status, "value") else sc.execution_status
            ).lower()
            review_st = str(getattr(sc, "review_status", "none") or "none").lower()
            src = str(getattr(sc, "source", "manual") or "manual").lower()
            if raw_status in ("pass", "executed", "passed"):
                if src == "ai" and review_st == "pending":
                    ai_pending_passed += 1
                else:
                    confirmed_passed += 1
            elif raw_status in ("fail", "failed"):
                failed += 1
            elif raw_status == "blocked":
                blocked += 1
            elif raw_status in ("na", "next_version", "skip", "skipped"):
                na += 1
            elif raw_status == "deprecated":
                deprecated += 1
            else:
                not_executed += 1

        executed_total = total - not_executed
        effective_total = max(total - na - deprecated, 0)
        execution_rate = (executed_total / total * 100) if total > 0 else 0.0
        pass_rate = (confirmed_passed / effective_total * 100) if effective_total > 0 else 0.0
        ai_est_pass_rate = (
            ((confirmed_passed + ai_pending_passed) / effective_total * 100)
            if effective_total > 0
            else 0.0
        )

        return {
            "total": total,
            "passed": confirmed_passed,
            "ai_pending_passed": ai_pending_passed,
            "failed": failed,
            "blocked": blocked,
            "skipped": na,
            "na": na,
            "deprecated": deprecated,
            "not_executed": not_executed,
            "next_version": na,
            "execution_rate": round(execution_rate, 1),
            "pass_rate": round(pass_rate, 1),
            "ai_pending_pass_rate": round(ai_est_pass_rate, 1),
        }
