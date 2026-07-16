"""
版本 Pydantic 模型
"""

import uuid
from datetime import datetime
from pydantic import BaseModel, Field
from app.schemas.user import UserSimple

class VersionBase(BaseModel):
    version_number: str = Field(..., description="版本号", example="v1.0.0")
    version_name: str = Field(..., description="版本名称", example="2024年春季大版本")
    product_name: str | None = Field(None, description="关联产品")
    project_manager: str | None = Field(None, description="项目经理")
    product_manager: str | None = Field(None, description="产品经理")
    dev_manager: str | None = Field(None, description="开发经理")
    test_manager: str | None = Field(None, description="测试经理")
    project_id: uuid.UUID = Field(..., description="项目 ID")
    status: str | None = Field("active", description="版本状态")

class VersionCreate(VersionBase):
    pass

class VersionUpdate(BaseModel):
    version_number: str | None = None
    version_name: str | None = None
    product_name: str | None = None
    project_manager: str | None = None
    product_manager: str | None = None
    dev_manager: str | None = None
    test_manager: str | None = None
    project_id: uuid.UUID | None = None
    status: str | None = None

class Version(VersionBase):
    id: uuid.UUID
    created_by_id: uuid.UUID | None = None
    updated_by_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime
    created_by: UserSimple | None = None
    updated_by: UserSimple | None = None

    class Config:
        from_attributes = True
