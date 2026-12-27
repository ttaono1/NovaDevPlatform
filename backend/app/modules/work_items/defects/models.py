"""
缺陷管理模型

包含:
- DefectModule: 缺陷模块树
- DefectFieldConfig: 自定义字段配置
- DefectState: 状态字典
- DefectWorkflowRule: 工作流规则（防扯皮核心）
- DefectTemplate: 描述模板
- Defect: 缺陷主表
- DefectHistory: 缺陷流转历史
"""

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship, column_property

from app.models.base import BaseModel, TimestampMixin, utc_now
from app.core.database import Base
from datetime import datetime

if TYPE_CHECKING:
    from app.models.user import User
    from app.models.project import Project
    from app.models.version import Version
 
# ============== 关联表 (缺陷多选角色) ==============

defect_project_managers = Table(
    "defect_project_managers",
    BaseModel.metadata,
    Column("defect_id", UUID(as_uuid=True), ForeignKey("defects.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)

defect_product_managers = Table(
    "defect_product_managers",
    BaseModel.metadata,
    Column("defect_id", UUID(as_uuid=True), ForeignKey("defects.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)

defect_assignees = Table(
    "defect_assignees",
    BaseModel.metadata,
    Column("defect_id", UUID(as_uuid=True), ForeignKey("defects.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)

defect_testers = Table(
    "defect_testers",
    BaseModel.metadata,
    Column("defect_id", UUID(as_uuid=True), ForeignKey("defects.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)

defect_developers = Table(
    "defect_developers",
    BaseModel.metadata,
    Column("defect_id", UUID(as_uuid=True), ForeignKey("defects.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)


# ---------------------------------------------------------------------------
# 模块一: 配置管理
# ---------------------------------------------------------------------------

class DefectModule(BaseModel):
    """缺陷模块树（用于统计归类）"""
    __tablename__ = "defect_modules"

    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="模块名称")

    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("defect_modules.id", ondelete="CASCADE"),
        nullable=True,
        comment="父级模块 ID（支持树形）",
    )

    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False, comment="排序")

    # 自引用关系
    children: Mapped[list["DefectModule"]] = relationship(
        "DefectModule",
        back_populates="parent",
        cascade="all, delete-orphan",
    )
    parent: Mapped["DefectModule | None"] = relationship(
        "DefectModule",
        remote_side="DefectModule.id",
        back_populates="children",
        lazy="selectin",
    )


class DefectFieldConfig(BaseModel):
    """自定义字段配置引擎"""
    __tablename__ = "defect_field_configs"

    field_key: Mapped[str] = mapped_column(
        String(100), nullable=False, comment="字段标识符（如 phone_model）"
    )
    field_name: Mapped[str] = mapped_column(
        String(100), nullable=False, comment="字段显示名称"
    )
    field_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="input",
        comment="字段类型: input/select/multi_select/date/textarea",
    )
    options: Mapped[dict | None] = mapped_column(
        JSONB, nullable=True, comment="选项值列表（如 ['必现', '偶现']）"
    )
    is_filterable: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, comment="是否支持高级筛选"
    )
    is_required: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, comment="是否必填"
    )
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False, comment="排序")


class DefectState(BaseModel):
    """缺陷状态字典"""
    __tablename__ = "defect_states"

    name: Mapped[str] = mapped_column(String(50), nullable=False, comment="状态名称")
    color: Mapped[str] = mapped_column(
        String(20), default="#1890ff", nullable=False, comment="前端颜色（十六进制）"
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, comment="是否为初始状态"
    )
    is_closed: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, comment="是否代表终态（已关闭）"
    )
    weight: Mapped[float] = mapped_column(Float, default=0.0, nullable=False, comment="DI 权重系数 (deprecated)")
    include_in_di: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False, comment="是否纳入 DI 统计"
    )
    responsible_role: Mapped[str | None] = mapped_column(
        String(50), nullable=True, comment="当前责任人对应角色 (tester/developer/reporter/project_manager/product_manager)"
    )
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False, comment="排序")
    is_unsolved: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, comment="是否属于活跃/未解决状态"
    )


class DefectSeverity(BaseModel):
    """缺陷严重程度字典"""
    __tablename__ = "defect_severities"

    name: Mapped[str] = mapped_column(String(50), nullable=False, comment="等级名称 (P0, P1...)")
    weight: Mapped[float] = mapped_column(Float, default=0.0, nullable=False, comment="DI 计算系数")
    color: Mapped[str] = mapped_column(
        String(20), default="#1890ff", nullable=False, comment="显示颜色"
    )
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False, comment="排序")



class DefectWorkflowRule(BaseModel):
    """工作流规则表（防扯皮核心）"""
    __tablename__ = "defect_workflow_rules"

    from_state: Mapped[str] = mapped_column(
        String(50), nullable=False, comment="原状态名"
    )
    to_state: Mapped[str] = mapped_column(
        String(50), nullable=False, comment="目标状态名"
    )
    allowed_group_codes: Mapped[list] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        comment="允许操作的角色组编码，如 ['QA', 'ADMIN']",
    )


class DefectTemplate(BaseModel):
    """缺陷描述模板"""
    __tablename__ = "defect_templates"

    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="模板名称")
    content: Mapped[str] = mapped_column(Text, nullable=False, comment="Markdown 模板内容")
    is_default: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, comment="是否为默认模板"
    )


# ---------------------------------------------------------------------------
# 模块二: 缺陷主表 & 历史
# ---------------------------------------------------------------------------

class Defect(BaseModel):
    """缺陷主表"""
    __tablename__ = "defects"

    defect_num: Mapped[str | None] = mapped_column(
        String(50), 
        unique=True, 
        index=True, 
        nullable=True, 
        comment="业务缺陷编号 (DTS202604110001)"
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属项目",
    )

    module_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("defect_modules.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="所属缺陷模块（用于度量统计）",
    )

    title: Mapped[str] = mapped_column(String(500), nullable=False, comment="缺陷标题")
    description: Mapped[str | None] = mapped_column(Text, nullable=True, comment="缺陷详情")

    status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="新建",
        index=True,
        comment="当前状态",
    )

    severity: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="P1",
        comment="严重级别（对应 DefectSeverity 名称）",
    )

    # 人员关联已迁移至多对多表 (assignees, testers, developers, project_managers, product_managers)
    reporter_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="报告人（创建人）",
    )

    # 版本关联
    affected_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("versions.id", ondelete="SET NULL"),
        nullable=True,
        comment="影响版本",
    )
    fix_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("versions.id", ondelete="SET NULL"),
        nullable=True,
        comment="修复版本",
    )

    # 项目/产品经理字段已移除，改为多对多关联

    # 附件
    attachments: Mapped[list] = mapped_column(
        JSONB, default=list, nullable=False, comment="附件列表（存储 URL）"
    )

    # 分析字段
    root_cause: Mapped[str | None] = mapped_column(Text, nullable=True, comment="问题原因")
    commit_records: Mapped[str | None] = mapped_column(Text, nullable=True, comment="代码提交记录")
    fix_suggestion: Mapped[str | None] = mapped_column(Text, nullable=True, comment="修复方法及测试建议")

    # 度量关键字段
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="修复完成时间（用于统计折线图）",
    )

    due_date: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
        comment="截止时间（用于临近到期与逾期 1v1 飞书私聊提醒）",
    )

    # 自定义字段数据容器
    custom_data: Mapped[dict] = mapped_column(
        JSONB, default=dict, nullable=False, comment="自定义字段数据（如 {'重现概率': '必现'}）"
    )
    # v89 轻量跨模块弱引用列（严禁建强级联删除外键，删除迭代/里程碑时经 EventBus 置空）
    sprint_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True, comment="关联迭代 ID（弱引用）")
    milestone_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True, comment="关联里程碑 ID（弱引用）")
    requirement_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True, comment="关联需求 ID（弱引用）")

    # 关系
    module: Mapped["DefectModule | None"] = relationship("DefectModule", lazy="selectin")
    assignees: Mapped[list["User"]] = relationship(
        "User", secondary=defect_assignees, lazy="selectin"
    )
    testers: Mapped[list["User"]] = relationship(
        "User", secondary=defect_testers, lazy="selectin"
    )
    developers: Mapped[list["User"]] = relationship(
        "User", secondary=defect_developers, lazy="selectin"
    )
    reporter: Mapped["User | None"] = relationship(
        "User", foreign_keys=[reporter_id], lazy="selectin"
    )
    project_managers: Mapped[list["User"]] = relationship(
        "User", secondary=defect_project_managers, lazy="selectin"
    )
    product_managers: Mapped[list["User"]] = relationship(
        "User", secondary=defect_product_managers, lazy="selectin"
    )

    # 属性 (用于 Pydantic 序列化兼容)
    @property
    def assignee_ids(self) -> list[uuid.UUID]:
        return [u.id for u in self.assignees]

    @property
    def tester_ids(self) -> list[uuid.UUID]:
        return [u.id for u in self.testers]

    @property
    def developer_ids(self) -> list[uuid.UUID]:
        return [u.id for u in self.developers]

    @property
    def project_manager_ids(self) -> list[uuid.UUID]:
        return [u.id for u in self.project_managers]

    @property
    def product_manager_ids(self) -> list[uuid.UUID]:
        return [u.id for u in self.product_managers]

    affected_version: Mapped["Version | None"] = relationship(
        "Version", foreign_keys=[affected_version_id], lazy="selectin"
    )
    fix_version: Mapped["Version | None"] = relationship(
        "Version", foreign_keys=[fix_version_id], lazy="selectin"
    )
    histories: Mapped[list["DefectHistory"]] = relationship(
        "DefectHistory",
        back_populates="defect",
        cascade="all, delete-orphan",
        order_by="DefectHistory.created_at",
        lazy="selectin",
    )
    comments: Mapped[list["DefectComment"]] = relationship(
        "DefectComment",
        back_populates="defect",
        cascade="all, delete-orphan",
        order_by="DefectComment.created_at",
        lazy="selectin",
    )
    project: Mapped["Project"] = relationship("Project", foreign_keys=[project_id], lazy="selectin")

    # 聚合属性：评论数量
    # 注意：这里使用延迟加载，默认不加载，除非被显式要求或序列化
    @property
    def comment_count(self) -> int:
        return len(self.comments) if self.comments else 0

    __table_args__ = (
        Index("ix_defects_project_status", "project_id", "status"),
        Index("ix_defects_project_module", "project_id", "module_id"),
    )


class DefectHistory(Base, TimestampMixin):
    """缺陷状态流转历史"""
    __tablename__ = "defect_histories"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        comment="主键",
    )

    defect_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("defects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="关联缺陷",
    )

    operator_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="操作人",
    )

    from_status: Mapped[str | None] = mapped_column(String(50), nullable=True, comment="变更前状态")
    to_status: Mapped[str] = mapped_column(String(50), nullable=False, comment="变更后状态")
    comment: Mapped[str | None] = mapped_column(Text, nullable=True, comment="操作备注")

    # 关系
    defect: Mapped["Defect"] = relationship("Defect", back_populates="histories")
    operator: Mapped["User | None"] = relationship("User", foreign_keys=[operator_id], lazy="selectin")


class DefectComment(Base, TimestampMixin):
    """缺陷交流备注"""
    __tablename__ = "defect_comments"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        comment="主键",
    )

    defect_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("defects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="关联缺陷",
    )

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="发表人",
    )

    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("defect_comments.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="父评论 ID（支持评论回复线程层级）",
    )

    content: Mapped[str] = mapped_column(Text, nullable=False, comment="评论内容（支持富文本）")

    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, comment="是否已软删除")
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, comment="删除时间")
    deleted_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="删除人",
    )
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, comment="最后修改时间")
    edited_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="最后修改人",
    )

    # 关系
    defect: Mapped["Defect"] = relationship("Defect", back_populates="comments")
    user: Mapped["User | None"] = relationship("User", foreign_keys=[user_id], lazy="selectin")
    deleted_by: Mapped["User | None"] = relationship("User", foreign_keys=[deleted_by_id], lazy="selectin")
    edited_by: Mapped["User | None"] = relationship("User", foreign_keys=[edited_by_id], lazy="selectin")

class DefectNotificationConfig(BaseModel):
    """缺陷通知模版配置"""
    __tablename__ = "defect_notification_configs"

    event_type: Mapped[str] = mapped_column(
        String(50), 
        nullable=False, 
        comment="事件类型: manual_notify / status_changed / defect_created"
    )
    template_content: Mapped[str | None] = mapped_column(
        Text, 
        nullable=True, 
        comment="通知模版支(内容持 {{xxx}} 变量)"
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, 
        default=True, 
        nullable=False, 
        comment="是否启用此通知事件"
    )
    extra_config: Mapped[dict | None] = mapped_column(
        JSONB, 
        nullable=True, 
        comment="额外配置 (如定时时间、展示格式等)"
    )

    __table_args__ = (
        Index("ix_defect_notification_tenant_event", "tenant_id", "event_type", unique=True),
    )

class UserDefectPreference(BaseModel):
    """个人缺陷偏好设置"""
    __tablename__ = "user_defect_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), 
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )
    # 待办提醒开关，默认开启
    todo_reminder_enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
        comment="是否开启每日待办汇总提醒"
    )
    # 自定义视图排序与文件夹配置，为 JSONB 格式
    custom_views_config: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="自定义视图排序与文件夹配置"
    )

    __table_args__ = (
        Index("ix_user_defect_pref_tenant_user", "tenant_id", "user_id", unique=True),
    )


class UserDefectView(BaseModel):
    """个人自定义缺陷视图"""
    __tablename__ = "user_defect_views"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), 
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )
    name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        comment="视图名称"
    )
    filter_query: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        comment="筛选条件 JSON"
    )
    is_public: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
        comment="是否为公共视图"
    )

    user: Mapped["User"] = relationship("User", foreign_keys=[user_id], lazy="selectin")

    @property
    def creator_name(self) -> str | None:
        return self.user.full_name or self.user.username if self.user else None


    __table_args__ = (
        Index("ix_user_defect_view_tenant_user_name", "tenant_id", "user_id", "name", unique=True),
    )

