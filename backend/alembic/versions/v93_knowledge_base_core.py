"""knowledge base core: spaces, members, documents, collab states, revisions, favorites

Revision ID: v93_knowledge_base_core
Revises: v92_req_task_rich_work_items
Create Date: 2026-12-31 13:00:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v93_knowledge_base_core"
down_revision: Union[str, None] = "v92_req_task_rich_work_items"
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


def _soft_cols() -> list[sa.Column]:
    return [
        sa.Column("is_deleted", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("deleted_at", TS, nullable=True),
    ]


def upgrade() -> None:
    if not _exists("kb_spaces"):
        op.create_table(
            "kb_spaces",
            *_base_cols(),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("code", sa.String(80), nullable=False),
            sa.Column("description", sa.Text, nullable=True),
            sa.Column("icon", sa.String(32), nullable=True),
            sa.Column("space_type", sa.String(16), nullable=False, server_default="global"),
            sa.Column("visibility", sa.String(24), nullable=False, server_default="tenant_open"),
            sa.Column("default_tenant_role", sa.String(16), nullable=False, server_default="commenter"),
            sa.Column("department_id", UUID, sa.ForeignKey("iam_departments.id", ondelete="SET NULL"), nullable=True),
            sa.Column("project_id", UUID, nullable=True),
            sa.Column("owner_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("home_doc_id", UUID, nullable=True),
            sa.Column("default_publish_mode", sa.String(10), nullable=False, server_default="auto"),
            sa.Column("watermark_enabled", sa.Boolean, nullable=False, server_default=sa.false()),
            sa.Column("allow_export", sa.Boolean, nullable=False, server_default=sa.true()),
            sa.Column("allow_share", sa.Boolean, nullable=False, server_default=sa.true()),
            sa.Column("is_archived", sa.Boolean, nullable=False, server_default=sa.false()),
            sa.Column("settings_json", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
            *_soft_cols(),
            sa.UniqueConstraint("tenant_id", "code", name="uq_kb_space_tenant_code"),
        )
        op.create_index("ix_kb_spaces_project", "kb_spaces", ["project_id"])
        op.create_index("ix_kb_spaces_dept", "kb_spaces", ["department_id"])

    if not _exists("kb_space_members"):
        op.create_table(
            "kb_space_members",
            *_base_cols(),
            sa.Column("space_id", UUID, sa.ForeignKey("kb_spaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("subject_type", sa.String(16), nullable=False),
            sa.Column("subject_id", UUID, nullable=False),
            sa.Column("include_sub_depts", sa.Boolean, nullable=False, server_default=sa.true()),
            sa.Column("role", sa.String(16), nullable=False, server_default="editor"),
            sa.Column("granted_by_id", UUID, nullable=True),
            sa.UniqueConstraint("space_id", "subject_type", "subject_id", name="uq_kb_space_subject"),
        )
        op.create_index("ix_kb_space_members_space_id", "kb_space_members", ["space_id"])
        op.create_index("ix_kb_space_members_subj", "kb_space_members", ["tenant_id", "subject_type", "subject_id"])

    if not _exists("kb_documents"):
        op.create_table(
            "kb_documents",
            *_base_cols(),
            sa.Column("space_id", UUID, sa.ForeignKey("kb_spaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("parent_id", UUID, sa.ForeignKey("kb_documents.id", ondelete="SET NULL"), nullable=True),
            sa.Column("materialized_path", sa.String(1000), nullable=False, server_default="/"),
            sa.Column("doc_type", sa.String(12), nullable=False, server_default="doc"),
            sa.Column("shortcut_target_id", UUID, nullable=True),
            sa.Column("title", sa.String(300), nullable=False, server_default="无标题文档"),
            sa.Column("icon", sa.String(32), nullable=True),
            sa.Column("cover_url", sa.String(500), nullable=True),
            sa.Column("content_md", sa.Text, nullable=True),
            sa.Column("content_json", postgresql.JSONB, nullable=True),
            sa.Column("summary", sa.String(500), nullable=True),
            sa.Column("doc_settings_json", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("status", sa.String(12), nullable=False, server_default="draft"),
            sa.Column("has_unpublished_changes", sa.Boolean, nullable=False, server_default=sa.false()),
            sa.Column("acl_mode", sa.String(32), nullable=False, server_default="inherit"),
            sa.Column("publish_mode", sa.String(10), nullable=True),
            sa.Column("source_type", sa.String(24), nullable=False, server_default="manual"),
            sa.Column("source_ref", sa.String(300), nullable=True),
            sa.Column("tags", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("is_pinned", sa.Boolean, nullable=False, server_default=sa.false()),
            sa.Column("sort_order", sa.Float, nullable=False, server_default="1024"),
            sa.Column("version_no", sa.Integer, nullable=False, server_default="0"),
            sa.Column("word_count", sa.Integer, nullable=False, server_default="0"),
            sa.Column("view_count", sa.Integer, nullable=False, server_default="0"),
            sa.Column("helpful_count", sa.Integer, nullable=False, server_default="0"),
            sa.Column("author_id", UUID, nullable=True),
            sa.Column("maintainer_id", UUID, nullable=True),
            sa.Column("updated_by_id", UUID, nullable=True),
            sa.Column("published_at", TS, nullable=True),
            sa.Column("review_cycle_days", sa.Integer, nullable=True),
            sa.Column("last_reviewed_at", TS, nullable=True),
            sa.Column("superseded_by_doc_id", UUID, nullable=True),
            sa.Column("index_status", sa.String(12), nullable=False, server_default="pending"),
            sa.Column("search_tokens", sa.Text, nullable=True),
            *_soft_cols(),
        )
        op.create_index("ix_kb_documents_space_id", "kb_documents", ["space_id"])
        op.create_index("ix_kb_docs_space_parent", "kb_documents", ["space_id", "parent_id", "sort_order"])
        op.create_index("ix_kb_docs_path", "kb_documents", ["tenant_id", "materialized_path"])
        op.create_index("ix_kb_docs_space_status", "kb_documents", ["space_id", "status", "is_deleted"])

    if not _exists("kb_collab_states"):
        op.create_table(
            "kb_collab_states",
            *_base_cols(),
            sa.Column("document_id", UUID, sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False),
            sa.Column("collab_epoch", sa.Integer, nullable=False, server_default="1"),
            sa.Column("yjs_state", sa.LargeBinary, nullable=True),
            sa.Column("draft_title", sa.String(300), nullable=True),
            sa.Column("draft_content_md", sa.Text, nullable=True),
            sa.Column("draft_content_json", postgresql.JSONB, nullable=True),
            sa.Column("last_editor_id", UUID, nullable=True),
            sa.UniqueConstraint("document_id", name="uq_kb_collab_document"),
        )

    if not _exists("kb_document_revisions"):
        op.create_table(
            "kb_document_revisions",
            *_base_cols(),
            sa.Column("document_id", UUID, sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False),
            sa.Column("version_no", sa.Integer, nullable=False),
            sa.Column("title", sa.String(300), nullable=False),
            sa.Column("content_md", sa.Text, nullable=True),
            sa.Column("content_json", postgresql.JSONB, nullable=True),
            sa.Column("change_summary", sa.String(300), nullable=True),
            sa.Column("word_count", sa.Integer, nullable=False, server_default="0"),
            sa.Column("editor_id", UUID, nullable=True),
            sa.UniqueConstraint("document_id", "version_no", name="uq_kb_doc_rev"),
        )
        op.create_index("ix_kb_document_revisions_document_id", "kb_document_revisions", ["document_id"])

    if not _exists("kb_doc_favorites"):
        op.create_table(
            "kb_doc_favorites",
            *_base_cols(),
            sa.Column("user_id", UUID, nullable=False),
            sa.Column("document_id", UUID, sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False),
            sa.UniqueConstraint("user_id", "document_id", name="uq_kb_fav_user_doc"),
        )
        op.create_index("ix_kb_doc_favorites_user_id", "kb_doc_favorites", ["user_id"])

    if not _exists("kb_doc_user_states"):
        op.create_table(
            "kb_doc_user_states",
            *_base_cols(),
            sa.Column("user_id", UUID, nullable=False),
            sa.Column("document_id", UUID, sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False),
            sa.Column("last_read_version_no", sa.Integer, nullable=False, server_default="0"),
            sa.Column("last_read_at", TS, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("is_helpful", sa.Boolean, nullable=False, server_default=sa.false()),
            sa.UniqueConstraint("user_id", "document_id", name="uq_kb_user_state"),
        )
        op.create_index("ix_kb_doc_user_states_user_id", "kb_doc_user_states", ["user_id"])


def downgrade() -> None:
    for t in (
        "kb_doc_user_states",
        "kb_doc_favorites",
        "kb_document_revisions",
        "kb_collab_states",
        "kb_documents",
        "kb_space_members",
        "kb_spaces",
    ):
        if _exists(t):
            op.drop_table(t)
