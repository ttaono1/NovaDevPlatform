"""新增外部 OpenAPI/Mock 同步与版本演进表，以及 environments.env_tier 字段。

Revision ID: v66_add_api_sync
Revises: v65_add_api_preset_scripts
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v66_add_api_sync"
down_revision: Union[str, Sequence[str], None] = "v65_add_api_preset_scripts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(conn, table: str) -> bool:
    row = conn.execute(
        sa.text(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name = :t"
        ),
        {"t": table},
    ).first()
    return row is not None


def _column_exists(conn, table: str, column: str) -> bool:
    row = conn.execute(
        sa.text(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
        ),
        {"t": table, "c": column},
    ).first()
    return row is not None


def upgrade() -> None:
    conn = op.get_bind()

    if _table_exists(conn, "environments") and not _column_exists(conn, "environments", "env_tier"):
        op.add_column(
            "environments",
            sa.Column("env_tier", sa.String(20), nullable=False, server_default="shared_test"),
        )

    if not _table_exists(conn, "api_sync_sources"):
        op.create_table(
            "api_sync_sources",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=False,
                server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
            ),
            sa.Column("name", sa.String(150), nullable=False),
            sa.Column("source_type", sa.String(32), nullable=False, server_default="openapi_url"),
            sa.Column("spec_url", sa.Text(), nullable=True),
            sa.Column("meta_url", sa.Text(), nullable=True),
            sa.Column("target_space", sa.String(20), nullable=False, server_default="test"),
            sa.Column(
                "target_project_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("projects.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("subscribed_services", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("subscribed_sides", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("default_generate_options", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("sync_cron", sa.String(64), nullable=True),
            sa.Column("auto_notify", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("current_version_seq", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_spec_hash", sa.String(64), nullable=True),
            sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("updated_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_api_sync_sources_target_project_id", "api_sync_sources", ["target_project_id"])

    if not _table_exists(conn, "api_sync_versions"):
        op.create_table(
            "api_sync_versions",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=False,
                server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
            ),
            sa.Column(
                "source_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("api_sync_sources.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("version_seq", sa.Integer(), nullable=False),
            sa.Column("version_label", sa.String(120), nullable=True),
            sa.Column("spec_hash", sa.String(64), nullable=False),
            sa.Column("git_commit", sa.String(64), nullable=True),
            sa.Column("raw_file_path", sa.String(500), nullable=True),
            sa.Column("endpoint_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("service_summary", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("global_mock_cases", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("diff_from_prev_summary", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("diff_payload", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("status", sa.String(32), nullable=False, server_default="pending_review"),
            sa.Column("applied_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("updated_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("source_id", "version_seq", name="uq_api_sync_versions_source_seq"),
        )
        op.create_index("ix_api_sync_versions_source_id", "api_sync_versions", ["source_id"])
        op.create_index("ix_api_sync_versions_spec_hash", "api_sync_versions", ["spec_hash"])
        op.create_index("ix_api_sync_versions_source_created", "api_sync_versions", ["source_id", "created_at"])

    if not _table_exists(conn, "api_asset_sync_bindings"):
        op.create_table(
            "api_asset_sync_bindings",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=False,
                server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
            ),
            sa.Column(
                "asset_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("api_assets.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "source_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("api_sync_sources.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("operation_key", sa.String(400), nullable=False),
            sa.Column("operation_id", sa.String(255), nullable=True),
            sa.Column("case_variant", sa.String(80), nullable=False, server_default="positive_200"),
            sa.Column("service_name", sa.String(120), nullable=False, server_default=""),
            sa.Column("side", sa.String(40), nullable=False, server_default=""),
            sa.Column("domain", sa.String(150), nullable=False, server_default=""),
            sa.Column("auth_mode", sa.String(32), nullable=False, server_default="required"),
            sa.Column("sign_mode", sa.String(32), nullable=False, server_default="none"),
            sa.Column("safety_tier", sa.String(32), nullable=False, server_default="isolated_only"),
            sa.Column("synced_version_seq", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("base_schema_snapshot", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("base_sample_snapshot", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("mock_cases", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("is_deprecated", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("asset_id", name="uq_api_asset_sync_bindings_asset"),
        )
        op.create_index("ix_api_asset_sync_bindings_asset_id", "api_asset_sync_bindings", ["asset_id"])
        op.create_index("ix_api_asset_sync_bindings_source_id", "api_asset_sync_bindings", ["source_id"])
        op.create_index(
            "ix_api_asset_sync_bindings_source_op",
            "api_asset_sync_bindings",
            ["source_id", "operation_key", "case_variant"],
        )

    if not _table_exists(conn, "api_asset_revisions"):
        op.create_table(
            "api_asset_revisions",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=False,
                server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
            ),
            sa.Column(
                "asset_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("api_assets.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "sync_version_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("api_sync_versions.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("sync_version_seq", sa.Integer(), nullable=True),
            sa.Column("revision_no", sa.Integer(), nullable=False),
            sa.Column("change_type", sa.String(32), nullable=False),
            sa.Column("change_summary", sa.Text(), nullable=True),
            sa.Column("field_diffs", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("config_snapshot", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("operator_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_api_asset_revisions_asset_id", "api_asset_revisions", ["asset_id"])
        op.create_index("ix_api_asset_revisions_asset_rev", "api_asset_revisions", ["asset_id", "revision_no"])


def downgrade() -> None:
    conn = op.get_bind()
    for tbl in ("api_asset_revisions", "api_asset_sync_bindings", "api_sync_versions", "api_sync_sources"):
        if _table_exists(conn, tbl):
            op.drop_table(tbl)
    if _table_exists(conn, "environments") and _column_exists(conn, "environments", "env_tier"):
        op.drop_column("environments", "env_tier")
