"""knowledge base full suite: acl, assets, comments, backlinks, chunks, shares, requests, search logs

Revision ID: v94_knowledge_full_suite
Revises: v93_knowledge_base_core
Create Date: 2026-12-31 14:30:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v94_knowledge_full_suite"
down_revision: Union[str, None] = "v93_knowledge_base_core"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)


def _exists(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def _base_cols() -> list[sa.Column]:
    return [
        sa.Column("id", UUID, primary_key=True),
        sa.Column("tenant_id", UUID, nullable=False),
        sa.Column("created_at", TS, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    ]


def upgrade() -> None:
    if not _exists("kb_document_acl"):
        op.create_table(
            "kb_document_acl",
            *_base_cols(),
            sa.Column("document_id", UUID, sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False),
            sa.Column("subject_type", sa.String(16), nullable=False),
            sa.Column("subject_id", UUID, nullable=False),
            sa.Column("include_sub_depts", sa.Boolean, nullable=False, server_default=sa.true()),
            sa.Column("perm_level", sa.String(12), nullable=False, server_default="view"),
            sa.UniqueConstraint("document_id", "subject_type", "subject_id", name="uq_kb_doc_acl_subj"),
        )
        op.create_index("ix_kb_doc_acl_doc", "kb_document_acl", ["document_id"])

    if not _exists("kb_assets"):
        op.create_table(
            "kb_assets",
            *_base_cols(),
            sa.Column("space_id", UUID, sa.ForeignKey("kb_spaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("document_id", UUID, sa.ForeignKey("kb_documents.id", ondelete="SET NULL"), nullable=True),
            sa.Column("file_name", sa.String(260), nullable=False),
            sa.Column("mime_type", sa.String(120), nullable=False, server_default="application/octet-stream"),
            sa.Column("file_size", sa.BigInteger, nullable=False, server_default="0"),
            sa.Column("width", sa.Integer, nullable=True),
            sa.Column("height", sa.Integer, nullable=True),
            sa.Column("storage_key", sa.String(500), nullable=False),
            sa.Column("sha256", sa.String(64), nullable=False),
            sa.Column("ref_count", sa.Integer, nullable=False, server_default="1"),
            sa.Column("uploaded_by_id", UUID, nullable=True),
            sa.Column("is_orphan", sa.Boolean, nullable=False, server_default=sa.false()),
        )
        op.create_index("ix_kb_assets_space_doc", "kb_assets", ["space_id", "document_id"])
        op.create_index("ix_kb_assets_tenant_sha", "kb_assets", ["tenant_id", "sha256"])

    if not _exists("kb_document_assets"):
        op.create_table(
            "kb_document_assets",
            *_base_cols(),
            sa.Column("document_id", UUID, sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False),
            sa.Column("asset_id", UUID, sa.ForeignKey("kb_assets.id", ondelete="CASCADE"), nullable=False),
            sa.UniqueConstraint("document_id", "asset_id", name="uq_kb_doc_asset"),
        )
        op.create_index("ix_kb_doc_assets_asset", "kb_document_assets", ["asset_id"])

    if not _exists("kb_doc_comments"):
        op.create_table(
            "kb_doc_comments",
            *_base_cols(),
            sa.Column("document_id", UUID, sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False),
            sa.Column("parent_id", UUID, sa.ForeignKey("kb_doc_comments.id", ondelete="CASCADE"), nullable=True),
            sa.Column("anchor_version_no", sa.Integer, nullable=True),
            sa.Column("quote_text", sa.Text, nullable=True),
            sa.Column("prefix_text", sa.String(120), nullable=True),
            sa.Column("suffix_text", sa.String(120), nullable=True),
            sa.Column("content", sa.Text, nullable=False),
            sa.Column("author_id", UUID, nullable=False),
            sa.Column("mentions_json", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("is_resolved", sa.Boolean, nullable=False, server_default=sa.false()),
            sa.Column("resolved_by_id", UUID, nullable=True),
            sa.Column("is_deleted", sa.Boolean, nullable=False, server_default=sa.false()),
            sa.Column("deleted_at", TS, nullable=True),
        )
        op.create_index("ix_kb_comments_doc", "kb_doc_comments", ["document_id", "is_deleted"])

    if not _exists("kb_document_links"):
        op.create_table(
            "kb_document_links",
            *_base_cols(),
            sa.Column("source_doc_id", UUID, sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False),
            sa.Column("target_type", sa.String(24), nullable=False),
            sa.Column("target_id", sa.String(64), nullable=False),
            sa.Column("target_label", sa.String(200), nullable=True),
            sa.UniqueConstraint("source_doc_id", "target_type", "target_id", name="uq_kb_doc_link"),
        )
        op.create_index("ix_kb_doc_links_source", "kb_document_links", ["source_doc_id"])
        op.create_index("ix_kb_doc_links_target", "kb_document_links", ["tenant_id", "target_type", "target_id"])

    if not _exists("kb_document_chunks"):
        op.create_table(
            "kb_document_chunks",
            *_base_cols(),
            sa.Column("space_id", UUID, sa.ForeignKey("kb_spaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("document_id", UUID, sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False),
            sa.Column("project_id", UUID, nullable=True),
            sa.Column("chunk_index", sa.Integer, nullable=False, server_default="0"),
            sa.Column("heading_path", sa.String(500), nullable=False, server_default=""),
            sa.Column("content", sa.Text, nullable=False),
            sa.Column("search_tokens", sa.Text, nullable=True),
            sa.Column("token_count", sa.Integer, nullable=False, server_default="0"),
            sa.Column("content_hash", sa.String(64), nullable=False),
            sa.Column("embedding_json", postgresql.JSONB, nullable=True),
        )
        op.create_index("ix_kb_chunks_doc", "kb_document_chunks", ["document_id"])
        op.create_index("ix_kb_chunks_tenant_space", "kb_document_chunks", ["tenant_id", "space_id"])

    if not _exists("kb_share_links"):
        op.create_table(
            "kb_share_links",
            *_base_cols(),
            sa.Column("document_id", UUID, sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False),
            sa.Column("share_scope", sa.String(16), nullable=False, server_default="tenant"),
            sa.Column("token", sa.String(64), nullable=False),
            sa.Column("passcode_hash", sa.String(200), nullable=True),
            sa.Column("allow_comment", sa.Boolean, nullable=False, server_default=sa.false()),
            sa.Column("expires_at", TS, nullable=True),
            sa.Column("is_revoked", sa.Boolean, nullable=False, server_default=sa.false()),
            sa.Column("created_by_id", UUID, nullable=True),
            sa.UniqueConstraint("token", name="uq_kb_share_token"),
        )
        op.create_index("ix_kb_share_doc", "kb_share_links", ["document_id"])

    if not _exists("kb_access_requests"):
        op.create_table(
            "kb_access_requests",
            *_base_cols(),
            sa.Column("space_id", UUID, sa.ForeignKey("kb_spaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("document_id", UUID, sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=True),
            sa.Column("applicant_id", UUID, nullable=False),
            sa.Column("requested_role", sa.String(16), nullable=False, server_default="viewer"),
            sa.Column("reason", sa.String(400), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
            sa.Column("reviewer_id", UUID, nullable=True),
            sa.Column("reviewed_at", TS, nullable=True),
        )
        op.create_index("ix_kb_access_req_space", "kb_access_requests", ["space_id", "status"])
        op.create_index("ix_kb_access_req_applicant", "kb_access_requests", ["applicant_id", "status"])

    if not _exists("kb_search_logs"):
        op.create_table(
            "kb_search_logs",
            *_base_cols(),
            sa.Column("user_id", UUID, nullable=True),
            sa.Column("query_text", sa.String(200), nullable=False),
            sa.Column("hit_count", sa.Integer, nullable=False, server_default="0"),
        )
        op.create_index("ix_kb_search_logs_tenant", "kb_search_logs", ["tenant_id", "hit_count", "created_at"])


def downgrade() -> None:
    for t in (
        "kb_search_logs",
        "kb_access_requests",
        "kb_share_links",
        "kb_document_chunks",
        "kb_document_links",
        "kb_doc_comments",
        "kb_document_assets",
        "kb_assets",
        "kb_document_acl",
    ):
        if _exists(t):
            op.drop_table(t)
