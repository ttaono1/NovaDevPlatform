"""
系统知识库（knowledge）完整领域模型（v93 + v94）

v93 核心表：
- KbSpace, KbSpaceMember, KbDocument, KbCollabState, KbDocumentRevision, KbDocFavorite, KbDocUserState
v94 全量扩展表（K1A-2 / K1B / K2 / K3）：
- KbDocumentAcl      (kb_document_acl)       目录/单页精细权限覆写（页面保护锁 / 私密子树）
- KbAsset            (kb_assets)             受控图片与附件台账（SHA-256 去重、宽高防 CLS）
- KbDocumentAsset    (kb_document_assets)    文档-附件多对多引用（跨空间复制防 403、孤儿回收）
- KbDocComment       (kb_doc_comments)       全文评论与 W3C TextQuoteSelector 防漂移划词批注
- KbDocumentLink     (kb_document_links)     [[ 站内双链反向引用（Backlinks）与 # 业务胶囊关联
- KbDocumentChunk    (kb_document_chunks)    按标题树切片、content_hash 增量去重与混合检索块
- KbShareLink        (kb_share_links)        租户内/外部公开脱敏加密分享链
- KbAccessRequest    (kb_access_requests)    403 一键申请权限审批闭环
- KbSearchLog        (kb_search_logs)        搜索日志与知识缺口洞察（Knowledge Gaps）
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, deferred, mapped_column

from app.models.base import BaseModel, SoftDeleteMixin, utc_now

SPACE_TYPES = ("global", "department", "project", "personal")
SPACE_ROLE_RANK: dict[str, int] = {"viewer": 10, "commenter": 20, "editor": 30, "space_admin": 40}
VALID_SPACE_ROLES = tuple(SPACE_ROLE_RANK.keys())
VALID_SUBJECT_TYPES = ("user", "department", "group")
VALID_DOC_TYPES = ("doc", "folder", "shortcut", "template")
VALID_PUBLISH_MODES = ("auto", "manual")
VALID_ACL_MODES = ("inherit", "edit_restricted", "view_and_edit_restricted")
ACL_PERM_RANK: dict[str, int] = {"view": 10, "comment": 20, "edit": 30}


class KbSpace(BaseModel, SoftDeleteMixin):
    __tablename__ = "kb_spaces"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_kb_space_tenant_code"),
        Index("ix_kb_spaces_project", "project_id"),
        Index("ix_kb_spaces_dept", "department_id"),
    )

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    code: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    icon: Mapped[str | None] = mapped_column(String(32), nullable=True)
    space_type: Mapped[str] = mapped_column(String(16), nullable=False, default="global")
    visibility: Mapped[str] = mapped_column(String(24), nullable=False, default="tenant_open")
    default_tenant_role: Mapped[str] = mapped_column(String(16), nullable=False, default="commenter")
    department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("iam_departments.id", ondelete="SET NULL"), nullable=True
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    home_doc_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    default_publish_mode: Mapped[str] = mapped_column(String(10), nullable=False, default="auto")
    watermark_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_export: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    allow_share: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    settings_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class KbSpaceMember(BaseModel):
    __tablename__ = "kb_space_members"
    __table_args__ = (
        UniqueConstraint("space_id", "subject_type", "subject_id", name="uq_kb_space_subject"),
        Index("ix_kb_space_members_subj", "tenant_id", "subject_type", "subject_id"),
    )

    space_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_spaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subject_type: Mapped[str] = mapped_column(String(16), nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    include_sub_depts: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="editor")
    granted_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class KbDocument(BaseModel, SoftDeleteMixin):
    __tablename__ = "kb_documents"
    __table_args__ = (
        Index("ix_kb_docs_space_parent", "space_id", "parent_id", "sort_order"),
        Index("ix_kb_docs_path", "tenant_id", "materialized_path"),
        Index("ix_kb_docs_space_status", "space_id", "status", "is_deleted"),
    )

    space_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_spaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_documents.id", ondelete="SET NULL"), nullable=True
    )
    materialized_path: Mapped[str] = mapped_column(String(1000), nullable=False, default="/")
    doc_type: Mapped[str] = mapped_column(String(12), nullable=False, default="doc")
    shortcut_target_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False, default="无标题文档")
    icon: Mapped[str | None] = mapped_column(String(32), nullable=True)
    cover_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    content_md: Mapped[str | None] = deferred(mapped_column(Text, nullable=True))
    content_json: Mapped[dict[str, Any] | None] = deferred(mapped_column(JSONB, nullable=True))
    summary: Mapped[str | None] = mapped_column(String(500), nullable=True)
    doc_settings_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="draft")
    has_unpublished_changes: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    acl_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="inherit")
    publish_mode: Mapped[str | None] = mapped_column(String(10), nullable=True)
    source_type: Mapped[str] = mapped_column(String(24), nullable=False, default="manual")
    source_ref: Mapped[str | None] = mapped_column(String(300), nullable=True)
    tags: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    is_pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_order: Mapped[float] = mapped_column(Float, nullable=False, default=1024.0)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    view_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    helpful_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    author_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    maintainer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_cycle_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    superseded_by_doc_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    index_status: Mapped[str] = mapped_column(String(12), nullable=False, default="pending")
    search_tokens: Mapped[str | None] = deferred(mapped_column(Text, nullable=True))


class KbDocumentAcl(BaseModel):
    """目录/单文档精细权限覆写白名单（编辑保护锁 / 私密子树）"""

    __tablename__ = "kb_document_acl"
    __table_args__ = (
        UniqueConstraint("document_id", "subject_type", "subject_id", name="uq_kb_doc_acl_subj"),
        Index("ix_kb_doc_acl_doc", "document_id"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False
    )
    subject_type: Mapped[str] = mapped_column(String(16), nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    include_sub_depts: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    perm_level: Mapped[str] = mapped_column(String(12), nullable=False, default="view")


class KbCollabState(BaseModel):
    """Yjs 实时协同高频状态表（与主表物理分离，防 MVCC 膨胀）"""

    __tablename__ = "kb_collab_states"
    __table_args__ = (UniqueConstraint("document_id", name="uq_kb_collab_document"),)

    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False
    )
    collab_epoch: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    yjs_state: Mapped[bytes | None] = deferred(mapped_column(LargeBinary, nullable=True))
    draft_title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    draft_content_md: Mapped[str | None] = deferred(mapped_column(Text, nullable=True))
    draft_content_json: Mapped[dict[str, Any] | None] = deferred(mapped_column(JSONB, nullable=True))
    last_editor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class KbDocumentRevision(BaseModel):
    __tablename__ = "kb_document_revisions"
    __table_args__ = (UniqueConstraint("document_id", "version_no", name="uq_kb_doc_rev"),)

    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    content_md: Mapped[str | None] = deferred(mapped_column(Text, nullable=True))
    content_json: Mapped[dict[str, Any] | None] = deferred(mapped_column(JSONB, nullable=True))
    change_summary: Mapped[str | None] = mapped_column(String(300), nullable=True)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    editor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class KbAsset(BaseModel):
    """受控图片与附件台账（HMAC 短期时间桶签名 URL 访问，严禁静态裸露）"""

    __tablename__ = "kb_assets"
    __table_args__ = (
        Index("ix_kb_assets_space_doc", "space_id", "document_id"),
        Index("ix_kb_assets_tenant_sha", "tenant_id", "sha256"),
    )

    space_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_spaces.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_documents.id", ondelete="SET NULL"), nullable=True
    )
    file_name: Mapped[str] = mapped_column(String(260), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(120), nullable=False, default="application/octet-stream")
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    ref_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    uploaded_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    is_orphan: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class KbDocumentAsset(BaseModel):
    """文档与受控资产多对多引用表（跨空间复制防 403 裂图与孤儿回收依据）"""

    __tablename__ = "kb_document_assets"
    __table_args__ = (
        UniqueConstraint("document_id", "asset_id", name="uq_kb_doc_asset"),
        Index("ix_kb_doc_assets_asset", "asset_id"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_assets.id", ondelete="CASCADE"), nullable=False
    )


class KbDocComment(BaseModel, SoftDeleteMixin):
    """全文评论与 W3C TextQuoteSelector 无侵入划词批注"""

    __tablename__ = "kb_doc_comments"
    __table_args__ = (Index("ix_kb_comments_doc", "document_id", "is_deleted"),)

    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_doc_comments.id", ondelete="CASCADE"), nullable=True
    )
    anchor_version_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quote_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    prefix_text: Mapped[str | None] = mapped_column(String(120), nullable=True)
    suffix_text: Mapped[str | None] = mapped_column(String(120), nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    author_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    mentions_json: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    is_resolved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    resolved_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class KbDocumentLink(BaseModel):
    """[[ 站内文档双链与 # 业务对象实时关联表（反向引用 Backlinks 数据源）"""

    __tablename__ = "kb_document_links"
    __table_args__ = (
        UniqueConstraint("source_doc_id", "target_type", "target_id", name="uq_kb_doc_link"),
        Index("ix_kb_doc_links_target", "tenant_id", "target_type", "target_id"),
    )

    source_doc_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    target_type: Mapped[str] = mapped_column(String(24), nullable=False)
    target_id: Mapped[str] = mapped_column(String(64), nullable=False)
    target_label: Mapped[str | None] = mapped_column(String(200), nullable=True)


class KbDocumentChunk(BaseModel):
    """按标题树智能切片 + content_hash 增量去重混合检索块"""

    __tablename__ = "kb_document_chunks"
    __table_args__ = (
        Index("ix_kb_chunks_doc", "document_id"),
        Index("ix_kb_chunks_tenant_space", "tenant_id", "space_id"),
    )

    space_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_spaces.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    heading_path: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    search_tokens: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding_json: Mapped[list[float] | None] = deferred(mapped_column(JSONB, nullable=True))


class KbShareLink(BaseModel):
    """三级受控分享链（租户内 / 外部脱敏加密分享）"""

    __tablename__ = "kb_share_links"
    __table_args__ = (
        UniqueConstraint("token", name="uq_kb_share_token"),
        Index("ix_kb_share_doc", "document_id"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False
    )
    share_scope: Mapped[str] = mapped_column(String(16), nullable=False, default="tenant")
    token: Mapped[str] = mapped_column(String(64), nullable=False)
    passcode_hash: Mapped[str | None] = mapped_column(String(200), nullable=True)
    allow_comment: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class KbAccessRequest(BaseModel):
    """友好 403 一键申请访问/编辑权限审批表"""

    __tablename__ = "kb_access_requests"
    __table_args__ = (
        Index("ix_kb_access_req_space", "space_id", "status"),
        Index("ix_kb_access_req_applicant", "applicant_id", "status"),
    )

    space_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_spaces.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=True
    )
    applicant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    requested_role: Mapped[str] = mapped_column(String(16), nullable=False, default="viewer")
    reason: Mapped[str | None] = mapped_column(String(400), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class KbSearchLog(BaseModel):
    """知识库搜索与缺口洞察日志"""

    __tablename__ = "kb_search_logs"
    __table_args__ = (Index("ix_kb_search_logs_tenant", "tenant_id", "hit_count", "created_at"),)

    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    query_text: Mapped[str] = mapped_column(String(200), nullable=False)
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class KbDocFavorite(BaseModel):
    __tablename__ = "kb_doc_favorites"
    __table_args__ = (UniqueConstraint("user_id", "document_id", name="uq_kb_fav_user_doc"),)

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False
    )


class KbDocUserState(BaseModel):
    __tablename__ = "kb_doc_user_states"
    __table_args__ = (UniqueConstraint("user_id", "document_id", name="uq_kb_user_state"),)

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False
    )
    last_read_version_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    is_helpful: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


__all__ = [
    "SPACE_TYPES",
    "SPACE_ROLE_RANK",
    "VALID_SPACE_ROLES",
    "VALID_SUBJECT_TYPES",
    "VALID_DOC_TYPES",
    "VALID_PUBLISH_MODES",
    "VALID_ACL_MODES",
    "ACL_PERM_RANK",
    "KbSpace",
    "KbSpaceMember",
    "KbDocument",
    "KbDocumentAcl",
    "KbCollabState",
    "KbDocumentRevision",
    "KbAsset",
    "KbDocumentAsset",
    "KbDocComment",
    "KbDocumentLink",
    "KbDocumentChunk",
    "KbShareLink",
    "KbAccessRequest",
    "KbSearchLog",
    "KbDocFavorite",
    "KbDocUserState",
]
