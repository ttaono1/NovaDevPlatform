"""
版本 Pydantic 模型
"""

import uuid
from datetime import date, datetime
from typing import Any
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
    project_id: uuid.UUID | None = Field(None, description="项目 ID")
    status: str | None = Field("new", description="版本状态")
    target_release_date: date | None = Field(None, description="计划发版日期")
    baseline_release_date: date | None = Field(None, description="基线发版日期")
    actual_release_date: date | None = Field(None, description="实际发版日期")
    git_tag: str | None = Field(None, description="关联 Git Tag")
    release_notes: str | None = Field(None, description="发布说明")
    quality_gate_override: dict[str, Any] | None = Field(None, description="门禁差异覆盖")
    bound_automation_json: dict[str, Any] | None = Field(None, description="版本级确定性绑定自动化")
    release_checklist: list[dict[str, Any]] | None = Field(None, description="发布检查清单")
    pm_id: uuid.UUID | None = Field(None, description="项目经理 ID")
    po_id: uuid.UUID | None = Field(None, description="产品负责人 ID")
    dev_lead_id: uuid.UUID | None = Field(None, description="开发负责人 ID")
    test_lead_id: uuid.UUID | None = Field(None, description="测试负责人 ID")

class VersionCreate(VersionBase):
    project_id: uuid.UUID = Field(..., description="项目 ID")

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
    target_release_date: date | None = None
    baseline_release_date: date | None = None
    actual_release_date: date | None = None
    git_tag: str | None = None
    release_notes: str | None = None
    quality_gate_override: dict[str, Any] | None = None
    bound_automation_json: dict[str, Any] | None = None
    release_checklist: list[dict[str, Any]] | None = None
    pm_id: uuid.UUID | None = None
    po_id: uuid.UUID | None = None
    dev_lead_id: uuid.UUID | None = None
    test_lead_id: uuid.UUID | None = None

class Version(VersionBase):
    id: uuid.UUID
    created_by_id: uuid.UUID | None = None
    updated_by_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime
    created_by: UserSimple | None = None
    updated_by: UserSimple | None = None
    release_snapshot_json: dict[str, Any] | None = None
    gate_override_json: dict[str, Any] | None = None
    requirement_metrics: dict[str, Any] | None = None

    class Config:
        from_attributes = True
