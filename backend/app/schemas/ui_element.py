"""
UI 元素 Schema
"""

import uuid
from typing import List, Optional
from pydantic import Field

from app.models.ui_element import LocatorType
from app.schemas.base import BaseSchema, IDMixin, TimestampMixin


class UIElementLocatorBase(BaseSchema):
    """元素定位器基础字段"""
    type: LocatorType = Field(..., description="定位类型")
    value: str = Field(..., min_length=1, description="定位值")
    priority: int = Field(default=1, description="优先级")
    confidence: float | None = Field(default=1.0, description="可信度")


class UIElementLocatorCreate(UIElementLocatorBase):
    """创建定位器"""
    pass


class UIElementLocatorRead(UIElementLocatorBase, IDMixin):
    """读取定位器"""
    element_id: uuid.UUID
    last_success_at: str | None = None


class UIElementBase(BaseSchema):
    """UI 元素基础字段"""
    name: str = Field(..., min_length=1, max_length=200, description="元素名称")
    description: str | None = Field(None, description="元素描述")
    module_id: uuid.UUID | None = Field(None, description="所属模块 ID")
    page_url: str | None = Field(None, description="推荐页面 URL")


class UIElementCreate(UIElementBase):
    """创建 UI 元素"""
    locators: List[UIElementLocatorCreate] = Field(default_factory=list, description="初始定位器列表")


class UIElementUpdate(BaseSchema):
    """更新 UI 元素"""
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    description: Optional[str] = None
    module_id: Optional[uuid.UUID] = None
    page_url: Optional[str] = None


class UIElementRead(UIElementBase, IDMixin, TimestampMixin):
    """读取 UI 元素"""
    locators: List[UIElementLocatorRead] = Field(default_factory=list)
    module_name: Optional[str] = Field(None, description="所属模块名称")
