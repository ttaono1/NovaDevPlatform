"""知识库 Pydantic 契约"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field


class SpaceCreate(BaseModel):
    name: str = Field(default="", max_length=120)
    space_type: Literal["global", "department", "project"] = "global"
    description: str | None = None
    icon: str | None = None
    visibility: str | None = None
    default_tenant_role: Literal["commenter", "viewer", "none"] | None = None
    department_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    default_publish_mode: Literal["auto", "manual"] | None = None
    code: str | None = None


class SpaceUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    description: str | None = None
    icon: str | None = None
    visibility: str | None = None
    default_tenant_role: Literal["commenter", "viewer", "none"] | None = None
    default_publish_mode: Literal["auto", "manual"] | None = None
    watermark_enabled: bool | None = None
    allow_export: bool | None = None
    allow_share: bool | None = None
    is_archived: bool | None = None
    home_doc_id: uuid.UUID | None = None


class MemberSet(BaseModel):
    subject_type: Literal["user", "department", "group"]
    subject_id: uuid.UUID
    role: Literal["space_admin", "editor", "commenter", "viewer"]
    include_sub_depts: bool = True


class DocCreate(BaseModel):
    space_id: uuid.UUID
    parent_id: uuid.UUID | None = None
    title: str = Field(default="无标题文档", max_length=300)
    doc_type: Literal["doc", "folder"] = "doc"
    template: str | None = None
    content_json: dict[str, Any] | None = None
    source_type: str | None = None
    source_ref: str | None = None


class DocMetaUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    icon: str | None = None
    is_pinned: bool | None = None
    publish_mode: Literal["auto", "manual"] | None = None
    maintainer_id: uuid.UUID | None = None
    tags: list[str] | None = None
    review_cycle_days: int | None = None
    doc_settings: dict[str, Any] | None = None


class DraftSave(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    content_json: dict[str, Any] | None = None
    base_epoch: int | None = None
    finalize: bool = False
    change_summary: str | None = Field(default=None, max_length=300)


class PublishReq(BaseModel):
    change_summary: str | None = Field(default=None, max_length=300)


class MoveReq(BaseModel):
    parent_id: uuid.UUID | None = None
    before_id: uuid.UUID | None = None
    target_space_id: uuid.UUID | None = None


class RevertReq(BaseModel):
    version_no: int
