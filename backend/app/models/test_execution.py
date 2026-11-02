"""
测试执行模型

实现测试执行实例（Test Execution）的管理
"""

import uuid
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel

if TYPE_CHECKING:
    from app.models.test_plan import TestPlan
    from app.models.test_scenario import TestScenario
    from app.models.environment import Environment


class ExecutionStatus(str, Enum):
    """
    执行状态枚举
    
    Attributes:
        PENDING: 等待执行
        RUNNING: 执行中
        PASSED: 执行通过
        FAILED: 执行失败
        ERROR: 执行错误（系统异常）
        CANCELLED: 已取消
        TIMEOUT: 超时
    """
    PENDING = "pending"
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"


class TestExecution(BaseModel):
    """
    测试执行实例（Test Execution）
    
    **核心设计理念**：
    每次测试执行都会生成一个 Execution 记录，包含：
    - 执行的计划信息
    - 执行的 Agent 信息
    - 执行结果与详细日志
    - 性能指标（压测场景）
    
    **执行结果绑定**：
    - 执行结果绑定到具体的 CaseRevision，确保历史结果不失真
    - report_data 存储完整的执行报告数据
    
    Attributes:
        id: UUID 主键
        execution_number: 执行编号（Plan 内自增）
        status: 执行状态
        started_at: 开始时间
        finished_at: 结束时间
        duration_ms: 执行耗时（毫秒）
        agent_id: 执行 Agent ID
        trigger_by: 触发者（用户 ID 或 "scheduler"、"ci"）
        report_data: 执行报告数据（JSONB）
        error_message: 错误信息
        plan_id: 所属测试计划 ID
    
    Relationships:
        plan: 所属测试计划
    """
    
    __tablename__ = "test_executions"
    
    # ============== 执行标识 ==============
    execution_number: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="执行编号（Plan 内自增）",
    )
    
    # ============== 执行状态 ==============
    status: Mapped[ExecutionStatus] = mapped_column(
        String(20),
        default=ExecutionStatus.PENDING,
        nullable=False,
        index=True,
        comment="执行状态",
    )
    
    # ============== 时间信息 ==============
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="开始时间",
    )
    
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="结束时间",
    )
    
    duration_ms: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="执行耗时（毫秒）",
    )
    
    # ============== Agent 信息 ==============
    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        index=True,
        comment="执行 Agent ID",
    )
    
    agent_name: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="执行 Agent 名称",
    )

    # ============== UI 自动化多端信息（审计缺口补充：之前执行记录追溯不到平台/设备）==============
    platform: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
        comment="执行平台快照：web/android/ios，来自 TestScenario.platform，仅 UI 自动化场景有意义",
    )

    device_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        comment="实际使用的设备 ID（对应 app.modules.ui_automation.models.UIDevice.id，不建外键，"
                "跟 UIDevice.agent_id 同样理由——可观测性字段，不做级联约束）",
    )

    # ============== 触发信息 ==============
    trigger_by: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="触发者（用户 ID 或 scheduler/ci）",
    )
    
    trigger_source: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="触发来源（manual/scheduled/ci）",
    )

    scheduled_task_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("scheduled_tasks.id", ondelete="SET NULL"),
        nullable=True,
        comment="关联的定时任务 ID",
    )
    
    # ============== 执行统计 ==============
    total_steps: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="总步骤数",
    )
    
    passed_steps: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="通过步骤数",
    )
    
    failed_steps: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="失败步骤数",
    )
    
    skipped_steps: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="跳过步骤数",
    )

    total_scenarios: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="总场景数",
    )
    
    passed_scenarios: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="通过场景数",
    )
    
    failed_scenarios: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="失败场景数",
    )

    # ============== 执行模式快照 ==============
    # 触发执行那一刻,按场景(或计划里的场景)配置判定的模式,固定不变,不随
    # 后续场景配置被修改而改变历史记录的展示口径。取值: normal/data_driven/perf_test。
    # 注意:不叫 execution_mode,是因为 PlanItem.execution_mode 是另一个语义
    # (inherit/serial/parallel,执行顺序),避免同名不同义混淆。
    test_mode: Mapped[str] = mapped_column(
        String(20),
        default="normal",
        nullable=False,
        comment="执行模式快照: normal/data_driven/perf_test",
    )

    # ============== 空间快照 ==============
    # 触发执行那一刻,从计划/场景冻结空间归属,后续计划或场景切换空间
    # 也不影响历史执行记录的归属口径。
    space: Mapped[str] = mapped_column(
        String(20),
        default="baseline",
        server_default="baseline",
        nullable=False,
        comment="空间快照: baseline/test",
    )

    avg_iteration_duration_ms: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="各迭代平均耗时(毫秒),压测模式下用于展示平均响应时间",
    )

    # ============== 执行报告（JSONB） ==============
    # report_data 结构示例：
    # {
    #     "summary": {"total": 10, "passed": 8, "failed": 2},
    #     "scenarios": [
    #         {
    #             "id": "uuid",
    #             "name": "场景名",
    #             "status": "passed",
    #             "steps": [
    #                 {"id": "uuid", "name": "步骤名", "status": "passed", "duration_ms": 100}
    #             ]
    #         }
    #     ],
    #     "metrics": {"avg_response_time": 150, "tps": 100},  # 压测指标
    #     "errors": []
    # }
    report_data: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        default=dict,
        comment="执行报告数据",
    )
    
    # ============== 错误信息 ==============
    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="错误信息",
    )
    
    error_stack: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="错误堆栈",
    )
    
    # ============== 环境快照 ==============
    # 记录执行时的环境配置，便于回溯
    environment_snapshot: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        default=dict,
        comment="执行时的环境配置快照",
    )
    
    # ============== 关联关系 ==============
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_plans.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="所属测试计划 ID",
    )

    environment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("environments.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="执行环境 ID",
    )

    scenario_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_scenarios.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="关联测试场景 ID",
    )
    
    plan: Mapped["TestPlan"] = relationship(
        "TestPlan",
        back_populates="executions",
    )

    scenario: Mapped["TestScenario | None"] = relationship(
        "TestScenario"
    )
    
    environment: Mapped["Environment | None"] = relationship(
        "Environment"
    )
    
    def __repr__(self) -> str:
        return f"<TestExecution(id={self.id}, number={self.execution_number}, status={self.status})>"
    
    @property
    def pass_rate(self) -> float:
        """计算通过率"""
        if self.total_steps == 0:
            return 0.0
        return (self.passed_steps / self.total_steps) * 100
    
    @property
    def is_success(self) -> bool:
        """是否执行成功"""
        return self.status == ExecutionStatus.PASSED
