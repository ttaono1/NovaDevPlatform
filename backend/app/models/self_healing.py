"""
执行自愈模型

场景/计划执行失败后，AI 诊断失败原因并提出候选补丁（SelfHealingAttempt），
人工审批(AiPatchDecision)合并后写回 TestStep.step_config，并生成一条场景
配置版本快照(ScenarioRevision)供 diff/回滚。

人工审批是唯一最后防线，不做全自动接受——所有写库动作只在 /approve 时发生。
"""

import uuid

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class SelfHealingAttempt(BaseModel):
    """
    一次自愈诊断尝试。批量诊断时一次尝试可能同时覆盖多个失败步骤(target_step_ids)，
    不拆成多条记录，方便前端把"多个失败同一根因"的补丁作为一个整体审批。
    """

    __tablename__ = "self_healing_attempts"

    execution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_executions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="对应的执行记录 ID",
    )

    round_no: Mapped[int] = mapped_column(
        Integer, default=1, nullable=False, comment="第几轮尝试(同一执行可能多轮诊断)"
    )

    target_step_ids: Mapped[list] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
        comment="本次尝试覆盖的所有失败 step_id(字符串UUID列表)，批量诊断时可能不止一个",
    )

    is_batch: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
        comment="是否由'批量AI诊断'触发(覆盖本次执行所有失败步骤);false表示'单独诊断'某个/某几个指定步骤。"
                "前端按这个字段区分展示范围,不能靠target_step_ids数量猜(单独诊断也可能一次选中多个步骤,"
                "批量诊断在只有1个失败时target_step_ids长度也可能是1,数量本身不能唯一确定诊断范围)",
    )

    failure_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        comment="失败分类: server_bug/env_issue/platform_case/platform_data/unknown",
    )

    patch_json: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="AI提出的候选补丁，{step_id: patch}结构，每个patch含field/target/new_value/reason等证据",
    )

    verify_result: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="沙盒验证结果：补丁后断言/提取器是否通过 + no-regression对比(原通过步骤是否仍通过)",
    )

    status: Mapped[str] = mapped_column(
        String(20),
        default="pending",
        nullable=False,
        comment="pending(待诊断)/verified(沙盒验证通过待人工审批)/partially_applied(批量诊断里部分步骤已单条合并,"
                "还有步骤未合并)/applied(已全部合并)/rejected(已拒绝)/rolled_back(已回滚)",
    )

    merged_step_ids: Mapped[list] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
        comment="批量诊断时支持逐条合并:已经单独合并进TestStep的step_id列表。"
                "当这个集合覆盖了所有带补丁的目标step时status才置为applied,否则是partially_applied",
    )

    synced_asset_ids: Mapped[list] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
        comment="用户显式点击'同步到资产库'后同步过的 ApiAsset id 列表，默认空数组(未同步)",
    )

    revalidation_execution_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_executions.id", ondelete="SET NULL"),
        nullable=True,
        comment="合并后触发的局部重跑验证产生的新执行记录ID，不影响原始失败的执行记录",
    )


class AiPatchDecision(BaseModel):
    """人工审批决定，含跨会话拒绝集：同一 patch_key 被拒绝过就不再重复生成候选。"""

    __tablename__ = "ai_patch_decisions"

    attempt_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("self_healing_attempts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="对应的自愈尝试 ID",
    )

    patch_key: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        index=True,
        comment="补丁内容特征hash，用于跨会话拒绝集去重",
    )

    decision: Mapped[str] = mapped_column(
        String(20), nullable=False, comment="accepted/rejected"
    )

    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="审批人",
    )


class ScenarioRevision(BaseModel):
    """
    场景配置版本快照，只在 /approve 合并成功后生成，供 diff/回滚。和执行记录无关——
    执行记录(TestExecution/StepExecution)永远不被自愈修改，这张表是"场景配置"的版本历史。
    """

    __tablename__ = "scenario_revisions"

    scenario_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_scenarios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属场景 ID",
    )

    revision_number: Mapped[int] = mapped_column(
        Integer, nullable=False, comment="该场景的版本号，从1递增"
    )

    config_snapshot: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        comment="TestScenario本身列 + 所有关联TestStep配置的完整快照",
    )

    source_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        comment="manual_edit/ai_self_healing/import",
    )

    source_attempt_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("self_healing_attempts.id", ondelete="SET NULL"),
        nullable=True,
        comment="若来源是AI自愈补丁，关联对应的尝试记录",
    )

    change_summary: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="本次变更摘要，人工可读"
    )
