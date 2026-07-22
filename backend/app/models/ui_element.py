"""
UI 元素库模型
"""

import uuid
from enum import Enum
from typing import TYPE_CHECKING, List

from sqlalchemy import ForeignKey, String, Integer, Text, Float
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, SoftDeleteMixin, UserTrackingMixin

if TYPE_CHECKING:
    from app.models.project import Project


class LocatorType(str, Enum):
    """定位方式枚举"""
    XPATH = "xpath"
    CSS = "css"
    ID = "id"
    NAME = "name"
    TEXT = "text"
    AI_PROMPT = "ai_prompt"         # AI 语义描述
    VISUAL = "visual"               # 视觉特征/截图特征


class UIElement(BaseModel, SoftDeleteMixin, UserTrackingMixin):
    """
    UI 元素定义
    """
    __tablename__ = "ui_elements"

    name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        comment="元素名称",
    )
    
    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="元素语义描述/AI 提示词参考",
    )
    
    module_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_modules.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="所属模块（复用 API 模块树）",
    )

    page_url: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="推荐页面 URL",
    )

    # Relationships
    locators: Mapped[List["UIElementLocator"]] = relationship(
        "UIElementLocator",
        back_populates="element",
        cascade="all, delete-orphan",
        order_by="UIElementLocator.priority.desc()",
    )


class UIElementLocator(BaseModel):
    """
    UI 元素定位器（一个元素可有多个定位器，支持 AI 自愈）
    """
    __tablename__ = "ui_element_locators"

    element_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ui_elements.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    
    type: Mapped[LocatorType] = mapped_column(
        String(30),
        nullable=False,
        comment="定位类型",
    )
    
    value: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment="定位值（内容）",
    )
    
    priority: Mapped[int] = mapped_column(
        Integer,
        default=1,
        comment="优先级（越大越优先）",
    )
    
    confidence: Mapped[float | None] = mapped_column(
        Float,
        default=1.0,
        comment="可信度（AI 自动维护）",
    )
    
    last_success_at: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="最近一次定位成功的时间记录",
    )

    # Relationships
    element: Mapped["UIElement"] = relationship("UIElement", back_populates="locators")
