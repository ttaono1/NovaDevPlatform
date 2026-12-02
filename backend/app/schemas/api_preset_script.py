"""接口预设脚本 Pydantic Schema"""

from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field


class ApiPresetScriptCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120, description="脚本名称")
    script_type: Literal["pre", "post"] = Field("pre", description="pre=前置脚本, post=后置脚本")
    language: str = Field("python", min_length=1, max_length=32, description="脚本语言: python / javascript / java 等")
    description: Optional[str] = Field(None, description="用途说明")
    content: str = Field(..., min_length=1, description="脚本内容")
    space: Literal["dev", "test"] = Field("dev", description="所属空间: dev / test")


class ApiPresetScriptUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=120)
    script_type: Optional[Literal["pre", "post"]] = None
    language: Optional[str] = Field(None, min_length=1, max_length=32)
    description: Optional[str] = None
    content: Optional[str] = Field(None, min_length=1)


class ApiPresetScriptCopyRequest(BaseModel):
    target_space: Literal["dev", "test"] = Field(..., description="目标空间: dev(我的开发空间) / test(测试公共空间)")
    name: Optional[str] = Field(None, min_length=1, max_length=120, description="自定义副本名称")


class ApiPresetScriptResponse(BaseModel):
    id: UUID
    name: str
    script_type: str
    language: str = "python"
    description: Optional[str] = None
    content: str
    space: str
    owner_id: Optional[UUID] = None
    owner_name: Optional[str] = None
    can_edit: bool = False
    is_mine: bool = False
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True
