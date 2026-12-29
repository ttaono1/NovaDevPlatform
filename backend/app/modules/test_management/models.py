"""
测试管理域新增领域 ORM 模型（v2.6：6 张 tm_* 轻量领域表）

与存量演进表（test_cases / case_module_configs / execution_suites / suite_cases / case_execution_records）
协同构成完整闭环：
- TMTestPlan       (tm_test_plans)      测试计划（版本/迭代统筹容器）
- TMCaseSet        (tm_case_sets)       动态/静态回归用例集（兼用例库保存视图）
- TMTestDevice     (tm_test_devices)    测试侧自有设备台账（QA 自主维护，不依赖系统设置权限）
- TMSelfTest       (tm_self_tests)      开发自测 / 提测门禁主表
- TMSelfTestItem   (tm_self_test_items) 开发自测清单项
- TMTestReport     (tm_test_reports)    NovaDev 原生发布质量报告（不可变冻结快照）
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, SoftDeleteMixin


class TMTestPlan(BaseModel, SoftDeleteMixin):
    """测试计划（版本/迭代多端统筹容器）"""

    __tablename__ = "tm_test_plans"

    seq: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        index=True,
        comment="人类可读自增序号（展示为 TP-001）",
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="所属项目 ID（可空，支持跨项目计划）",
    )
    version_ids: Mapped[list[str]] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
        comment="关联版本 ID 列表",
    )
    milestone_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        index=True,
        comment="关联的项目规划里程碑节点 ID（弱引用）",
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
        comment="本测试计划覆盖的需求 ID 列表",
    )
    estimated_hours: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
        comment="预计总测试投入工时(h)",
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False, comment="测试计划名称")
    description: Mapped[str | None] = mapped_column(Text, nullable=True, comment="计划目标与说明")
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="测试负责人 ID",
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default="planned",
        nullable=False,
        index=True,
        comment="计划状态: planned / in_progress / completed / archived",
    )
    lightweight: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
        comment="是否轻量模式（创建即连建第 1 轮）",
    )
    require_self_test: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
        comment="是否开启开发自测提测门禁提醒",
    )
    quality_gate_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="相对 config_center tm.quality_gate.default 的差异覆盖项（为空自动继承）",
    )
    start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, comment="计划开始时间")
    end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, comment="计划结束时间")
    actual_start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, comment="实际开始时间")
    actual_end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, comment="实际结束时间")
    entry_criteria: Mapped[str | None] = mapped_column(Text, nullable=True, comment="准入标准")
    exit_criteria: Mapped[str | None] = mapped_column(Text, nullable=True, comment="准出标准")
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    @property
    def plan_code(self) -> str:
        return f"TP-{int(self.seq or 0):03d}"


class TMCaseSet(BaseModel, SoftDeleteMixin):
    """动态/静态回归用例集（兼用例库保存视图）"""

    __tablename__ = "tm_case_sets"

    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="所属项目 ID（可空表示公共回归集）",
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False, comment="用例集名称")
    kind: Mapped[str] = mapped_column(
        String(20),
        default="filter",
        nullable=False,
        comment="filter（动态筛选条件集） | snapshot（固定用例 ID 快照集）",
    )
    filter_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        nullable=False,
        comment="动态筛选条件（module_id/platforms/priorities/review_status/tags/source_defect_only 等）",
    )
    case_ids_json: Mapped[list[str]] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
        comment="静态快照用例 ID 列表",
    )
    scope: Mapped[str] = mapped_column(
        String(20),
        default="shared",
        nullable=False,
        comment="shared（团队共享） | personal（个人私有）",
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )


class TMTestDevice(BaseModel, SoftDeleteMixin):
    """测试侧自有实体设备台账（QA 自主维护，不依赖系统设置权限）"""

    __tablename__ = "tm_test_devices"
    __table_args__ = (
        Index(
            "uq_tm_test_devices_tenant_uid_active",
            "tenant_id",
            "device_uid",
            unique=True,
            postgresql_where=text("is_deleted = false AND device_uid IS NOT NULL AND device_uid <> ''"),
        ),
    )

    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    alias: Mapped[str] = mapped_column(String(120), nullable=False, comment="设备易读别名")
    platform: Mapped[str] = mapped_column(
        String(20),
        default="android",
        nullable=False,
        index=True,
        comment="android / ios / hardware / desktop",
    )
    model: Mapped[str | None] = mapped_column(String(120), nullable=True, comment="设备型号")
    os_version: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="系统版本")
    device_uid: Mapped[str] = mapped_column(
        String(160),
        nullable=False,
        index=True,
        comment="设备唯一标识（ADB serial / iOS UDID / 资产编号）",
    )
    register_mode: Mapped[str] = mapped_column(
        String(24),
        default="manual",
        nullable=False,
        comment="host_discovered | manual",
    )
    host_server_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        index=True,
        comment="挂载的 AIServer 宿主机 ID",
    )
    connection_uri: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="可选远程连接地址（如局域网 adb_server 172.16.x.x:5037 或 WDA endpoint）",
    )
    scope: Mapped[str] = mapped_column(
        String(20),
        default="shared",
        nullable=False,
        comment="shared（团队共享） | personal（个人专属）",
    )
    custodian_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="保管人 ID",
    )
    status: Mapped[str] = mapped_column(
        String(24),
        default="manual_only",
        nullable=False,
        comment="online | offline | manual_only",
    )
    tags: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class TMSelfTest(BaseModel, SoftDeleteMixin):
    """开发自测 / 提测门禁主表（严禁匿名可写外链）"""

    __tablename__ = "tm_self_tests"

    seq: Mapped[int] = mapped_column(Integer, nullable=False, index=True, comment="ST-001 序号")
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tm_test_plans.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    suite_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("execution_suites.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("versions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    requirement_ids: Mapped[list[str]] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
        comment="本次提测包含的需求 ID 列表",
    )
    platform_type: Mapped[str] = mapped_column(
        String(20),
        default="web",
        nullable=False,
        comment="web / android / ios / api / mixed",
    )
    delivery_artifact_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="三端提测交付物快照（Web URL/分支、Android APK/包名、iOS IPA/TestFlight）",
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24),
        default="pending",
        nullable=False,
        index=True,
        comment="pending / in_progress / submitted / accepted / rejected / abandoned",
    )
    assignee_ids: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    build_ref: Mapped[str | None] = mapped_column(String(200), nullable=True, comment="提测分支/构建号")
    submit_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    reject_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    items: Mapped[list["TMSelfTestItem"]] = relationship(
        "TMSelfTestItem",
        back_populates="self_test",
        cascade="all, delete-orphan",
        lazy="select",
    )

    @property
    def self_test_code(self) -> str:
        return f"ST-{int(self.seq or 0):03d}"


class TMSelfTestItem(BaseModel):
    """开发自测清单项"""

    __tablename__ = "tm_self_test_items"

    self_test_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tm_self_tests.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    case_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_cases.id", ondelete="SET NULL"),
        nullable=True,
    )
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    snap_title: Mapped[str] = mapped_column(String(240), nullable=False)
    snap_steps: Mapped[str | None] = mapped_column(Text, nullable=True)
    snap_steps_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    snap_expected: Mapped[str | None] = mapped_column(Text, nullable=True)
    snap_priority: Mapped[str | None] = mapped_column(String(10), nullable=True)
    result: Mapped[str] = mapped_column(
        String(20),
        default="untested",
        nullable=False,
        comment="untested / pass / fail / na",
    )
    executor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    attachments: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    self_test: Mapped["TMSelfTest"] = relationship("TMSelfTest", back_populates="items")


class TMTestReport(BaseModel, SoftDeleteMixin):
    """NovaDev 原生发布质量报告（不可变冻结快照 + 受控外链分享）"""

    __tablename__ = "tm_test_reports"

    seq: Mapped[int] = mapped_column(Integer, nullable=False, index=True, comment="TR-001 序号")
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tm_test_plans.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    suite_ids: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("versions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        default="draft",
        nullable=False,
        index=True,
        comment="draft / published",
    )
    release_decision: Mapped[str] = mapped_column(
        String(24),
        default="conditional_go",
        nullable=False,
        comment="go / conditional_go / no_go",
    )
    platform_decisions_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        nullable=False,
        comment="按 Web/Android/iOS 分端放行结论与靶标/机型摘要",
    )
    gate_results_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        default=list,
        nullable=False,
        comment="质量门禁逐项体检结果",
    )
    snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        nullable=False,
        comment="发布冻结全量四维融合快照",
    )
    extra_defect_ids: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    auto_ref_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    conclusion_md: Mapped[str | None] = mapped_column(Text, nullable=True)
    risks_md: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_actions_md: Mapped[str | None] = mapped_column(Text, nullable=True)
    share_token: Mapped[str | None] = mapped_column(String(96), nullable=True, unique=True, index=True)
    share_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    share_passcode_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    archived_knowledge_doc_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    @property
    def report_code(self) -> str:
        return f"TR-{int(self.seq or 0):03d}"


__all__ = [
    "TMTestPlan",
    "TMCaseSet",
    "TMTestDevice",
    "TMSelfTest",
    "TMSelfTestItem",
    "TMTestReport",
]
