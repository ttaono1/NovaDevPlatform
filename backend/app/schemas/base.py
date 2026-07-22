"""
基础 Schema 模块

提供所有 Schema 共用的基类和 Mixin
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class BaseSchema(BaseModel):
    """
    Pydantic Schema 基类
    
    配置说明：
    - from_attributes: 允许从 ORM 模型创建 Schema
    - populate_by_name: 允许使用字段别名
    """
    
    model_config = ConfigDict(
        from_attributes=True,
        populate_by_name=True,
        str_strip_whitespace=True,
    )


class IDMixin(BaseSchema):
    """ID Mixin，包含 UUID 主键"""
    id: UUID


class TimestampMixin(BaseSchema):
    """时间戳 Mixin"""
    created_at: datetime | None = None
    updated_at: datetime | None = None


class UserSimple(BaseSchema):
    """简单用户信息"""
    id: UUID
    username: str


class UserTrackingReadMixin(BaseSchema):
    """用户追踪读取 Mixin"""
    created_by: UserSimple | None = None
    updated_by: UserSimple | None = None
