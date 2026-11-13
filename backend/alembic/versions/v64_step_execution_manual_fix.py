"""StepExecution 增加人工调试改写标记与原始失败快照列。

Revision ID: v64_step_execution_manual_fix
Revises: v63_space_isolation
Create Date: 2026-11-13
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v64_step_execution_manual_fix"
down_revision: Union[str, Sequence[str], None] = "v63_space_isolation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _col_exists(conn, table: str, column: str) -> bool:
    row = conn.execute(
        sa.text(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
        ),
        {"t": table, "c": column},
    ).fetchone()
    return row is not None


def upgrade() -> None:
    conn = op.get_bind()
    cols = [
        ("manually_debugged", sa.Column("manually_debugged", sa.Boolean(), server_default="false", nullable=False)),
        ("debugged_by_id", sa.Column("debugged_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)),
        ("debugged_at", sa.Column("debugged_at", sa.DateTime(timezone=True), nullable=True)),
        ("original_status", sa.Column("original_status", sa.String(length=20), nullable=True)),
        ("original_duration_ms", sa.Column("original_duration_ms", sa.Integer(), nullable=True)),
        ("original_request_data", sa.Column("original_request_data", postgresql.JSONB(astext_type=sa.Text()), nullable=True)),
        ("original_response_data", sa.Column("original_response_data", postgresql.JSONB(astext_type=sa.Text()), nullable=True)),
        ("original_extracted_vars", sa.Column("original_extracted_vars", postgresql.JSONB(astext_type=sa.Text()), nullable=True)),
        ("original_assertions_result", sa.Column("original_assertions_result", postgresql.JSONB(astext_type=sa.Text()), nullable=True)),
        ("original_error_message", sa.Column("original_error_message", sa.Text(), nullable=True)),
    ]
    for col_name, col_def in cols:
        if not _col_exists(conn, "step_executions", col_name):
            op.add_column("step_executions", col_def)


def downgrade() -> None:
    conn = op.get_bind()
    for col_name in [
        "original_error_message",
        "original_assertions_result",
        "original_extracted_vars",
        "original_response_data",
        "original_request_data",
        "original_duration_ms",
        "original_status",
        "debugged_at",
        "debugged_by_id",
        "manually_debugged",
    ]:
        if _col_exists(conn, "step_executions", col_name):
            op.drop_column("step_executions", col_name)

