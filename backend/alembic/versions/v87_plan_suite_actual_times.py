"""add actual_start_at and actual_end_at to tm_test_plans and execution_suites

Revision ID: v87_plan_suite_actual_times
Revises: v86_test_mgmt_v2
Create Date: 2026-12-26 14:25:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "v87_plan_suite_actual_times"
down_revision: Union[str, None] = "v86_test_mgmt_v2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if table_name not in insp.get_table_names():
        return False
    return any(col["name"] == column_name for col in insp.get_columns(table_name))


def upgrade() -> None:
    if not _column_exists("tm_test_plans", "actual_start_at"):
        op.add_column(
            "tm_test_plans",
            sa.Column("actual_start_at", sa.DateTime(timezone=True), nullable=True, comment="实际开始时间"),
        )
    if not _column_exists("tm_test_plans", "actual_end_at"):
        op.add_column(
            "tm_test_plans",
            sa.Column("actual_end_at", sa.DateTime(timezone=True), nullable=True, comment="实际结束时间"),
        )
    if not _column_exists("execution_suites", "actual_start_at"):
        op.add_column(
            "execution_suites",
            sa.Column("actual_start_at", sa.DateTime(timezone=True), nullable=True, comment="实际开始时间"),
        )
    if not _column_exists("execution_suites", "actual_end_at"):
        op.add_column(
            "execution_suites",
            sa.Column("actual_end_at", sa.DateTime(timezone=True), nullable=True, comment="实际结束时间"),
        )


def downgrade() -> None:
    if _column_exists("execution_suites", "actual_end_at"):
        op.drop_column("execution_suites", "actual_end_at")
    if _column_exists("execution_suites", "actual_start_at"):
        op.drop_column("execution_suites", "actual_start_at")
    if _column_exists("tm_test_plans", "actual_end_at"):
        op.drop_column("tm_test_plans", "actual_end_at")
    if _column_exists("tm_test_plans", "actual_start_at"):
        op.drop_column("tm_test_plans", "actual_start_at")
