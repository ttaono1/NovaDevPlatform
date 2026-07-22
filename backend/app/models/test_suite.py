"""
测试集合模型

实现测试集合（Test Suite）的管理
"""

import uuid
from enum import Enum
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, SoftDeleteMixin

if TYPE_CHECKING:
    from app.models.project import Project
    from app.models.test_scenario import TestScenario
    from app.models.user import User


class SuiteType(str, Enum):
    """
    测试集合类型枚举
    
    Attributes:
        API: 接口自动化集合（可包含 HTTP + MQTT）
        UI: UI 自动化集合（独立，不可与 API 混合）
        LOAD: 性能/压力测试集合
    """
    API = "api"
    UI = "ui"
    LOAD = "load"


class TestSuite(BaseModel, SoftDeleteMixin):
    """
    测试集合（Test Suite）
    
    **核心设计理念**：
    Suite 是测试场景（Scenario）的容器，用于组织和管理相关的测试场景。
    
    **重要规则**：
    - API 类型 Suite 允许混合 HTTP 和 MQTT 步骤
    - UI 类型 Suite 只能包含 UI 步骤，不允许与 API 混合
    - LOAD 类型 Suite 用于并发/压力测试
    
    Attributes:
        id: UUID 主键
        name: 集合名称
        code: 集合编码（项目内唯一）
        description: 集合描述
        suite_type: 集合类型
        tags: 标签列表
        environment_config: 环境配置（JSONB）
        project_id: 所属项目 ID
    
    Relationships:
        project: 所属项目
        scenarios: 包含的测试场景
    """
    
    __tablename__ = "test_suites"
    
    # ============== 基本信息 ==============
    name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        comment="集合名称",
    )
    
    code: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        index=True,
        comment="集合编码（项目内唯一）",
    )
    
    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="集合描述",
    )
    
    # ============== 类型与配置 ==============
    suite_type: Mapped[SuiteType] = mapped_column(
        String(20),
        default=SuiteType.API,
        nullable=False,
        comment="集合类型（api/ui/load）",
    )
    
    tags: Mapped[list[str] | None] = mapped_column(
        JSONB,
        nullable=True,
        default=list,
        comment="标签列表",
    )
    
    # 环境配置（包含默认 base_url、broker 等）
    environment_config: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        default=dict,
        comment="环境配置（base_url, mqtt_broker 等）",
    )
    
    # ============== 项目关联 ==============
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="所属项目 ID",
    )
    
    project: Mapped["Project"] = relationship(
        "Project",
        back_populates="test_suites",
    )
    
    # 包含的测试场景
    scenarios: Mapped[list["TestScenario"]] = relationship(
        "TestScenario",
        back_populates="suite",
        order_by="TestScenario.order_index",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    
    # ============== 创建人与更新人 ==============
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="创建人 ID",
    )
    
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="更新人 ID",
    )

    created_by: Mapped["User"] = relationship(
        "User",
        foreign_keys=[created_by_id],
    )
    
    updated_by: Mapped["User"] = relationship(
        "User",
        foreign_keys=[updated_by_id],
    )

    def __repr__(self) -> str:
        return f"<TestSuite(id={self.id}, code={self.code}, type={self.suite_type})>"
