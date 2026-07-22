"""
测试执行套件模型

实现测试执行套件管理,用于组织和跟踪测试用例的执行
"""

import uuid
from sqlalchemy import ForeignKey, String, Text, Integer, Identity, FetchedValue
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing import TYPE_CHECKING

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
        default="planned",
        nullable=False,
        comment="套件状态: planned, pending, completed",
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
    
    # 套件中的用例 (通过关联表)
    suite_cases: Mapped[list["SuiteCase"]] = relationship(
        "SuiteCase",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    

    def __repr__(self) -> str:
        return f"<ExecutionSuite(id={self.id}, name={self.name})>"
        
    @property
    def statistics(self):
        """计算统计信息"""
        total = len(self.suite_cases)
        passed = 0
        failed = 0
        blocked = 0
        skipped = 0
        not_executed = 0
        next_version = 0
        
        for sc in self.suite_cases:
            # Normalize to string if enum
            status = str(sc.execution_status.value if hasattr(sc.execution_status, 'value') else sc.execution_status).lower()
            if status == 'executed':
                passed += 1
            elif status == 'failed':
                failed += 1
            elif status == 'blocked':
                blocked += 1
            elif status == 'skipped':
                skipped += 1
            elif status == 'next_version':
                next_version += 1
            else:
                not_executed += 1
                
        # 总体进度的统计维度修改为 非未执行状态的 / 总用例树
        executed_total = total - not_executed
        pass_rate = (executed_total / total * 100) if total > 0 else 0.0
        
        return {
            "total": total,
            "passed": passed,
            "failed": failed,
            "blocked": blocked,
            "skipped": skipped,
            "not_executed": not_executed,
            "next_version": next_version,
            "pass_rate": round(pass_rate, 1)
        }
