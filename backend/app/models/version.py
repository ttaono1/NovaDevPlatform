"""
版本模型

实现项目版本管理，记录版本号、负责人、关联产品等信息
"""

import uuid
from datetime import date
from sqlalchemy import Date, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, SoftDeleteMixin

class Version(BaseModel, SoftDeleteMixin):
    """
    版本模型
    
    Attributes:
        id: UUID 主键
        version_number: 版本号 (如: v1.0.0)
        version_name: 版本名称 (如: 2024年春季大版本)
        project_id: 所属项目 ID
        product_name: 关联产品名称
        project_manager: 项目经理
        dev_manager: 开发经理
        test_manager: 测试经理
        created_by_id: 创建人 ID
    """
    
    __tablename__ = "versions"
    
    version_number: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="版本号",
    )
    
    version_name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        comment="版本名称",
    )
    
    product_name: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="关联产品",
    )
    
    project_manager: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="项目经理",
    )
    
    dev_manager: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="开发经理",
    )
    
    test_manager: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="测试经理",
    )
    
    status: Mapped[str] = mapped_column(
        String(20),
        default="new",
        nullable=False,
        comment="版本状态: new(新建), in_progress(进行中), published(已发布)",
    )
    
    product_manager: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="产品经理",
    )

    # ============== v88 版本发布治理扩展字段 ==============
    target_release_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
        comment="计划发版日期",
    )
    baseline_release_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
        comment="基线锁定发版日期",
    )
    actual_release_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
        comment="实际发版日期",
    )
    git_tag: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="关联 Git Tag / 发布分支",
    )
    release_notes: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="版本发布说明（Markdown）",
    )
    quality_gate_override: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="相对项目/租户 tm.quality_gate.default 的差异覆盖",
    )
    bound_automation_json: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="版本级确定性可选绑定自动化配置",
    )
    release_checklist: Mapped[list | None] = mapped_column(
        JSONB,
        nullable=True,
        default=list,
        comment="发布检查清单 [{id, title, required, done, checked_by, checked_at}]",
    )
    release_snapshot_json: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="正式发布瞬间冻结的质量门禁与指标不可变快照",
    )
    gate_override_json: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="红灯特批放行冻结快照（原因/特批人/时间/红灯明细）",
    )
    pm_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="项目经理用户 ID",
    )
    po_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="产品负责人用户 ID",
    )
    dev_lead_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="研发负责人用户 ID",
    )
    test_lead_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="测试负责人用户 ID",
    )
    
    # ============== 关联关系 ==============
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        comment="所属项目 ID",
    )
    
    project: Mapped["Project"] = relationship(
        "Project",
        back_populates="versions",
    )
    
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=False,
        comment="创建人 ID",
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

    def __repr__(self) -> str:
        return f"<Version(id={self.id}, number={self.version_number})>"

# 避免循环导入
from app.models.project import Project
from app.models.user import User
