"""
项目模型

实现项目管理与多租户隔离
"""

import uuid
from datetime import date, datetime
from enum import Enum

from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, String, Table, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from typing import TYPE_CHECKING

from app.models.base import BaseModel, SoftDeleteMixin, UserTrackingMixin

if TYPE_CHECKING:
    from app.models.user import User
    from app.models.test_suite import TestSuite
    from app.models.test_case import TestCase
    from app.models.case_config import CaseStatusConfig, CaseModuleConfig
    from app.models.test_plan import TestPlan
    from app.models.certificate import Certificate
    from app.models.version import Version
    from app.models.version import Version
    from app.models.execution_suite import ExecutionSuite
    from app.models.requirement_document import RequirementDocument
 
# ============== 关联表 (多选角色) ==============

project_managers = Table(
    "project_managers",
    BaseModel.metadata,
    Column("project_id", UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)

project_product_owners = Table(
    "project_product_owners",
    BaseModel.metadata,
    Column("project_id", UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)

project_dev_leads = Table(
    "project_dev_leads",
    BaseModel.metadata,
    Column("project_id", UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)

project_test_leads = Table(
    "project_test_leads",
    BaseModel.metadata,
    Column("project_id", UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)


class ProjectStatus(str, Enum):
    """
    项目状态枚举
    """
    NEW = "new"              # 新建
    PLANNED = "planned"      # 规划中
    IN_PROGRESS = "in_progress" # 进行中
    PUBLISHED = "published"  # 已发布
    SUSPENDED = "suspended"  # 暂停
    TERMINATED = "terminated" # 终止
    ARCHIVED = "archived"    # 已归档


class ProjectPriority(str, Enum):
    """
    项目优先级枚举
    """
    P0 = "P0"
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


class Project(BaseModel, SoftDeleteMixin, UserTrackingMixin):
    """
    项目模型
    
    项目是测试资产的顶层容器，支持多租户隔离。
    一个项目包含多个测试集合（Suite）、测试用例（TestCase）、测试计划等。
    
    Attributes:
        id: UUID 主键
        name: 项目名称
        code: 项目编码（唯一，用于 URL 和 API）
        description: 项目描述
        status: 项目状态
        priority: 项目优先级 (P0-P3)
        product_module: 关联产品
        product_category: 产品分类
        related_requirements: 相关需求
        owner_id: 项目拥有者 ID
        tenant_id: 租户 ID（多租户隔离）
    
    Relationships:
        owner: 项目拥有者
        test_suites: 项目下的测试集合
        test_cases: 项目下的测试用例
        test_plans: 项目下的测试计划
        certificates: 项目下的证书
    """
    
    __tablename__ = "projects"
    
    # ============== 基本信息 ==============
    name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        comment="项目名称",
    )
    
    code: Mapped[str] = mapped_column(
        String(50),
        index=True,
        nullable=False,
        comment="项目编码（租户内未删除唯一，用于 URL）",
    )
    
    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="项目描述",
    )
    
    status: Mapped[ProjectStatus] = mapped_column(
        String(20),
        default=ProjectStatus.NEW,
        nullable=False,
        comment="项目状态",
    )

    priority: Mapped[ProjectPriority] = mapped_column(
        String(10),
        default=ProjectPriority.P2,
        nullable=False,
        comment="项目优先级 (P0-P3)",
    )

    product_module: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="关联产品",
    )

    product_category: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="产品分类",
    )

    related_requirements: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="相关需求",
    )
    
    # 人员角色 ID 字段已移除，改为多对多关联
    
    duration: Mapped[int | None] = mapped_column(
        nullable=True,
        comment="工期 (天)",
    )
    
    start_date: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
        comment="开始时间",
    )
    
    end_date: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
        comment="结束时间",
    )
    
    is_reviewed: Mapped[bool] = mapped_column(
        default=True,
        nullable=False,
        comment="是否已通过评审",
    )

    # ============== v88 现代项目管理扩展字段 ==============
    management_mode: Mapped[str] = mapped_column(
        String(20),
        default="scrum",
        nullable=False,
        comment="管理模式: scrum / milestone / kanban",
    )
    visibility: Mapped[str] = mapped_column(
        String(20),
        default="open",
        nullable=False,
        index=True,
        comment="数据可见性: open(全租户公开) / members_only(仅项目成员可见)",
    )
    health_status: Mapped[str] = mapped_column(
        String(16),
        default="green",
        nullable=False,
        comment="项目健康灯: green / yellow / red",
    )
    health_override_mode: Mapped[str] = mapped_column(
        String(16),
        default="auto",
        nullable=False,
        comment="健康灯模式: auto(系统自动) / manual(管理员手工标定)",
    )
    health_reasons_json: Mapped[list | None] = mapped_column(
        JSONB,
        nullable=True,
        default=list,
        comment="健康度根因胶囊列表（含可点击跳转目标）",
    )
    health_summary: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="健康度一句话说明或手工覆写理由",
    )
    metrics_cache_json: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        default=dict,
        comment="列表聚合指标快照缓存（防列表 N+1 跨模块实时查询）",
    )
    metrics_refreshed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="聚合指标缓存刷新时间",
    )
    planned_start_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
        comment="计划开始日期",
    )
    planned_end_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
        comment="计划结束日期",
    )
    baseline_end_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
        comment="锁定基线结束日期",
    )
    baseline_locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="基线锁定时间（晚于该时间新增需求自动标记范围变更）",
    )
    actual_start_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
        comment="实际开始日期",
    )
    actual_end_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
        comment="实际结束日期",
    )
    progress_mode: Mapped[str] = mapped_column(
        String(20),
        default="auto_milestone",
        nullable=False,
        comment="进度计算模式: auto_milestone / auto_work_items / manual",
    )
    progress_pct: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="项目整体进度 0-100",
    )
    template_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        comment="创建来源项目模板 ID",
    )
    bound_automation_json: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        default=dict,
        comment="确定性可选绑定自动化配置 {api_plan_ids, ui_task_ids, ui_comparison_ids}",
    )
    automation_config_json: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        default=dict,
        comment="开关式项目自动化规则配置",
    )

    # webtmux 侧项目 ID，接口测试搬进 ai-work-testing 后的"影子同步"匹配键（见
    # app/services/webtmux_sync.py）。本地原生项目（不是从 webtmux 同步来的）此列为空。
    webtmux_project_id: Mapped[str | None] = mapped_column(
        String(64),
        unique=True,
        nullable=True,
        index=True,
        comment="webtmux 侧项目 ID，影子同步匹配键；本地原生项目此列为空",
    )

    # ============== 多租户隔离 ==============
    
    # ============== 关联关系 ==============
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,  # 改为可空，支持无认证模式
        comment="项目拥有者 ID",
    )
    
    owner: Mapped["User"] = relationship(
        "User",
        foreign_keys=[owner_id],
        back_populates="projects",
    )

    # 多对多角色关联
    project_managers: Mapped[list["User"]] = relationship(
        "User",
        secondary=project_managers,
        lazy="selectin",
    )

    product_owners: Mapped[list["User"]] = relationship(
        "User",
        secondary=project_product_owners,
        lazy="selectin",
    )

    dev_leads: Mapped[list["User"]] = relationship(
        "User",
        secondary=project_dev_leads,
        lazy="selectin",
    )

    test_leads: Mapped[list["User"]] = relationship(
        "User",
        secondary=project_test_leads,
        lazy="selectin",
    )
    
    # 项目下的测试集合
    test_suites: Mapped[list["TestSuite"]] = relationship(
        "TestSuite",
        back_populates="project",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    
    # 项目下的测试用例
    test_cases: Mapped[list["TestCase"]] = relationship(
        "TestCase",
        back_populates="project",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    
    # 用例配置
    case_status_configs: Mapped[list["CaseStatusConfig"]] = relationship(
        "CaseStatusConfig",
        back_populates="project",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    
    case_module_configs: Mapped[list["CaseModuleConfig"]] = relationship(
        "CaseModuleConfig",
        back_populates="project",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    
    # 项目下的测试计划
    test_plans: Mapped[list["TestPlan"]] = relationship(
        "TestPlan",
        back_populates="project",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    
    # 项目下的证书
    certificates: Mapped[list["Certificate"]] = relationship(
        "Certificate",
        back_populates="project",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    
    # 项目下的版本
    versions: Mapped[list["Version"]] = relationship(
        "Version",
        back_populates="project",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    
    # 项目下的执行套件
    execution_suites: Mapped[list["ExecutionSuite"]] = relationship(
        "ExecutionSuite",
        back_populates="project",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    
    # 项目下的需求文档
    requirement_documents: Mapped[list["RequirementDocument"]] = relationship(
        "RequirementDocument",
        back_populates="project",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    
    def __repr__(self) -> str:
        return f"<Project(id={self.id}, code={self.code})>"



