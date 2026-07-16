"""项目生成配置解析规则 Pydantic Schemas"""

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict


class GenerationConfigRuleRead(BaseModel):
    id: uuid.UUID
    rule_type: str
    content: dict[str, Any]
    project_id: Optional[uuid.UUID] = None
    is_public: bool = False
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class GenerationConfigRuleUpdate(BaseModel):
    """列表页行内编辑:修正解析出错的规则内容,和/或改归属(公共/未分配/具体项目)"""
    content: Optional[dict[str, Any]] = None
    project_id: Optional[uuid.UUID] = None
    is_public: Optional[bool] = None
