"""
现代项目管理域核心领域模型（projects 模块专属）

Phase A 表清单（v88_project_modern_core）：
- ProjectMember       (project_members)         项目成员与 4 级权限角色 + 多选业务职能标签
- ProjectMilestone    (project_milestones)      DAG 节点流里程碑与阶段门禁
- ProjectTemplate     (project_templates)       项目开箱模板（支持自定义保存）
- ProjectStatusUpdate (project_status_updates)  Linear 风格每周健康脉冲 + 不可变指标快照
- ProjectActivity     (project_activities)      Append-Only 9 类高价值治理与排期审计流
- ProjectComment      (project_comments)        项目域专属轻量 @提及 评论（milestone/pulse/risk）
- ProjectFavorite     (project_favorites)       用户星标置顶项目
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, SoftDeleteMixin, utc_now


PROJECT_ROLE_RANK: dict[str, int] = {
    "viewer": 10,
    "member": 20,
    "project_admin": 30,
    "project_owner": 40,
}

VALID_PROJECT_ROLES = tuple(PROJECT_ROLE_RANK.keys())
VALID_PROJECT_TITLES = ("pm", "po", "dev_lead", "test_lead")


class ProjectMember(BaseModel):
    """项目成员与权限角色（权限等级与业务职能标签解耦）"""

    __tablename__ = "project_members"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属项目 ID",
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="成员用户 ID",
    )
    role: Mapped[str] = mapped_column(
        String(24),
        default="member",
        nullable=False,
        comment="项目权限角色: project_owner / project_admin / member / viewer",
    )
    titles: Mapped[list[str]] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
        comment="多选业务职能标签: pm / po / dev_lead / test_lead",
    )
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
        comment="加入时间",
    )
    added_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="添加操作人 ID",
    )

    user = relationship("User", foreign_keys=[user_id], lazy="selectin")

    __table_args__ = (
        UniqueConstraint("project_id", "user_id", name="uq_project_member"),
        Index("ix_project_members_tenant_user", "tenant_id", "user_id"),
    )


class ProjectMilestone(BaseModel, SoftDeleteMixin):
    """项目节点流里程碑与阶段门禁（支持 DAG 依赖、多端并行、三时间轴与飞书催办）"""

    __tablename__ = "project_milestones"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属项目 ID",
    )
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("versions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="关联版本 ID（可空）",
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False, comment="节点/里程碑名称")
    description: Mapped[str | None] = mapped_column(Text, nullable=True, comment="节点说明与交付目标")
    stage_type: Mapped[str] = mapped_column(
        String(32),
        default="custom",
        nullable=False,
        comment="阶段类型: kickoff / prd_review / tech_design / dev / submit_test / qa_regression / freeze / release / custom",
    )
    parallel_group: Mapped[str | None] = mapped_column(
        String(80),
        nullable=True,
        comment="并行泳道分组名（如 多端开发，DAG 视图同列并行展示）",
    )
    platform_tags: Mapped[list[str]] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
        comment="所属端标签: web / android / ios / backend / api / all",
    )
    depends_on_ids: Mapped[list[str]] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
        comment="前置依赖里程碑 UUID 字符串列表（保存时做 DAG 环检测）",
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default="pending",
        nullable=False,
        index=True,
        comment="节点状态: pending / in_progress / completed / delayed",
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="节点负责人 ID（支持本人更新本节点状态与 Checklist）",
    )
    planned_start: Mapped[date | None] = mapped_column(Date, nullable=True, comment="计划开始日期")
    planned_end: Mapped[date | None] = mapped_column(Date, nullable=True, comment="计划结束日期")
    baseline_end: Mapped[date | None] = mapped_column(Date, nullable=True, comment="锁定基线结束日期")
    actual_start: Mapped[date | None] = mapped_column(Date, nullable=True, comment="实际开始日期")
    actual_end: Mapped[date | None] = mapped_column(Date, nullable=True, comment="实际完成日期")
    planned_hours: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
        comment="规划阶段预计投入工时(h)，用于未实例化测试/开发节点的排期与人员负载预估",
    )
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False, comment="展示排序")
    checklist_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
        comment="交付物检查清单 [{id, title, required, done, link_url, checked_by, checked_at}]",
    )
    deliverables_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
        comment="关联交付文档/链接列表 [{title, url, doc_type}]",
    )
    gate_binding_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="阶段准入/准出业务绑定 {self_test_id, test_plan_id, report_id}",
    )
    last_nudged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="上次一键飞书催办时间（4 小时冷却防骚扰）",
    )
    status_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=True,
        comment="最近状态变更时间（用于计算节点停留时长）",
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    owner = relationship("User", foreign_keys=[owner_id], lazy="selectin")

    __table_args__ = (
        Index("ix_project_milestones_proj_sort", "project_id", "sort_order"),
    )


class ProjectTemplate(BaseModel, SoftDeleteMixin):
    """项目模板（内置 4 套开箱模板，支持从已有项目一键另存）"""

    __tablename__ = "project_templates"

    name: Mapped[str] = mapped_column(String(120), nullable=False, comment="模板名称")
    description: Mapped[str | None] = mapped_column(Text, nullable=True, comment="模板说明")
    management_mode: Mapped[str] = mapped_column(
        String(20),
        default="scrum",
        nullable=False,
        comment="默认管理模式: scrum / milestone / kanban",
    )
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, comment="是否系统预置模板")
    default_milestones_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
        comment="默认阶段里程碑定义（含相对偏移天数、依赖下标与 Checklist）",
    )
    default_gate_config_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        nullable=False,
        comment="默认发布门禁配置建议",
    )
    default_checklist_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
        comment="默认版本发布 Checklist",
    )
    default_automation_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        nullable=False,
        comment="默认开关式自动化规则",
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    __table_args__ = (
        Index("ix_project_templates_tenant", "tenant_id"),
    )


class ProjectStatusUpdate(BaseModel):
    """Linear 风格项目健康脉冲流（周报 + 不可变指标快照）"""

    __tablename__ = "project_status_updates"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属项目 ID",
    )
    author_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="发布人 ID",
    )
    health_status: Mapped[str] = mapped_column(
        String(16),
        default="green",
        nullable=False,
        comment="当期健康灯: green / yellow / red",
    )
    system_health_status: Mapped[str | None] = mapped_column(
        String(16),
        nullable=True,
        comment="当刻系统客观评估健康灯（与人工标定透明并列）",
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False, comment="脉冲标题（如 第 52 周项目进展）")
    content_md: Mapped[str] = mapped_column(Text, nullable=False, comment="脉冲正文（Markdown）")
    metrics_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        nullable=False,
        comment="发布瞬间冻结的不可变项目指标快照",
    )
    pushed_feishu_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="同步推送飞书时间",
    )

    author = relationship("User", foreign_keys=[author_id], lazy="selectin")

    __table_args__ = (
        Index("ix_project_updates_proj_created", "project_id", "created_at"),
    )


class ProjectActivity(BaseModel):
    """项目高价值变更审计流（Append-Only，只追加不修改）"""

    __tablename__ = "project_activities"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属项目 ID",
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="操作人 ID",
    )
    action_type: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
        comment="高价值动作枚举: schedule_changed / baseline_locked / baseline_reset / milestone_status_changed / sprint_started / sprint_completed / version_published / gate_overridden / gate_config_changed / member_updated / visibility_changed / project_status_changed / health_overridden / risk_updated",
    )
    target_type: Mapped[str | None] = mapped_column(String(40), nullable=True, comment="目标实体类型")
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="目标实体 ID")
    summary: Mapped[str] = mapped_column(String(500), nullable=False, comment="人类可读变更摘要")
    detail_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        nullable=False,
        comment="结构化变更前后 Diff 与原因 {before, after, reason, slip_days}",
    )

    actor = relationship("User", foreign_keys=[actor_id], lazy="selectin")

    __table_args__ = (
        Index("ix_project_activities_proj_created", "project_id", "created_at"),
    )


class ProjectComment(BaseModel, SoftDeleteMixin):
    """项目域专属轻量 @提及 评论表（仅承载 milestone / pulse / risk，绝不越界存工作项评论）"""

    __tablename__ = "project_comments"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    entity_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        comment="评论挂载对象: milestone / pulse / risk",
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("project_comments.id", ondelete="SET NULL"),
        nullable=True,
    )
    author_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    content: Mapped[str] = mapped_column(Text, nullable=False, comment="评论正文（支持 Markdown 与 @提及）")
    mentioned_user_ids: Mapped[list[str]] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
        comment="被 @提及 的用户 UUID 列表",
    )

    author = relationship("User", foreign_keys=[author_id], lazy="selectin")

    __table_args__ = (
        Index("ix_project_comments_entity", "tenant_id", "entity_type", "entity_id", "created_at"),
    )


class ProjectFavorite(BaseModel):
    """用户星标置顶项目"""

    __tablename__ = "project_favorites"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint("project_id", "user_id", name="uq_project_favorite"),
        Index("ix_project_favorites_user", "tenant_id", "user_id"),
    )


class ProjectSprint(BaseModel, SoftDeleteMixin):
    """敏捷迭代周期（Sprint / Cycle，含启动冻结承诺 Scope Creep 与每日燃尽快照）"""

    __tablename__ = "project_sprints"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("versions.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    goal: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), default="planned", nullable=False, index=True, comment="planned / active / completed"
    )
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    capacity_points: Mapped[int | None] = mapped_column(Integer, nullable=True, default=40)
    committed_scope_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, nullable=False, comment="启动瞬间冻结的承诺单据 ID 与点数，用于 Scope Creep 计算"
    )
    daily_burndown_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, nullable=False, comment="每日燃尽序列 [{date, ideal, remaining, added, completed}]"
    )
    summary_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, nullable=False, comment="结束复盘不可变快照（计划/完成点数、结转清单）"
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        Index("ix_project_sprints_proj_status", "project_id", "status"),
    )


class ProjectRisk(BaseModel, SoftDeleteMixin):
    """RAID 风险 / 阻塞 / 决策台账（含停留时长与 4 小时冷却催办）"""

    __tablename__ = "project_risks"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    milestone_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_milestones.id", ondelete="SET NULL"), nullable=True
    )
    sprint_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("project_sprints.id", ondelete="SET NULL"), nullable=True
    )
    item_type: Mapped[str] = mapped_column(String(20), default="risk", nullable=False, comment="risk / blocker / decision")
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    level: Mapped[str] = mapped_column(String(16), default="medium", nullable=False, comment="high / medium / low")
    status: Mapped[str] = mapped_column(
        String(20), default="open", nullable=False, index=True, comment="open / mitigating / resolved / closed"
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    mitigation_plan: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_nudged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    owner = relationship("User", foreign_keys=[owner_id], lazy="selectin")

    __table_args__ = (
        Index("ix_project_risks_proj_status", "project_id", "status"),
    )


class ProjectSavedView(BaseModel):
    """自定义保存视图（个人 / 团队共享）"""

    __tablename__ = "project_saved_views"

    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    scope: Mapped[str] = mapped_column(String(32), default="project_list", nullable=False, comment="project_list / roadmap / work_items")
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    is_shared: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    filters_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    columns_json: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    __table_args__ = (
        Index("ix_project_saved_views_tenant", "tenant_id", "scope"),
    )


__all__ = [
    "PROJECT_ROLE_RANK",
    "VALID_PROJECT_ROLES",
    "VALID_PROJECT_TITLES",
    "ProjectMember",
    "ProjectMilestone",
    "ProjectTemplate",
    "ProjectStatusUpdate",
    "ProjectActivity",
    "ProjectComment",
    "ProjectFavorite",
    "ProjectSprint",
    "ProjectRisk",
    "ProjectSavedView",
]
