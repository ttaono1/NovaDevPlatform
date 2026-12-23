"""Skill/Agent 三端生效标签 surfaces 与 Claude 会话级载体模式/专属指令。

Revision ID: v77_ai_surfaces_carrier
Revises: v76_ai_server_shared_users
Create Date: 2026-12-23
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v77_ai_surfaces_carrier"
down_revision: Union[str, Sequence[str], None] = "v76_ai_server_shared_users"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _col_exists(conn, table_name: str, col_name: str) -> bool:
    return (
        conn.execute(
            sa.text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
            ),
            {"t": table_name, "c": col_name},
        ).first()
        is not None
    )


def upgrade() -> None:
    conn = op.get_bind()

    if not _col_exists(conn, "ai_agents", "surfaces"):
        op.add_column(
            "ai_agents",
            sa.Column(
                "surfaces",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=False,
                server_default=sa.text("'[\"assistant\",\"claude\",\"terminal\"]'::jsonb"),
            ),
        )
        conn.execute(
            sa.text("UPDATE ai_agents SET surfaces = '[\"assistant\"]'::jsonb WHERE layer = 'main'")
        )

    if not _col_exists(conn, "ai_skills", "surfaces"):
        op.add_column(
            "ai_skills",
            sa.Column(
                "surfaces",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=False,
                server_default=sa.text("'[\"assistant\",\"claude\",\"terminal\"]'::jsonb"),
            ),
        )
        conn.execute(
            sa.text(
                "UPDATE ai_skills SET surfaces = '[\"assistant\"]'::jsonb WHERE claude_enabled IS FALSE"
            )
        )

    if not _col_exists(conn, "ai_claude_sessions", "mcp_carrier_mode"):
        op.add_column(
            "ai_claude_sessions",
            sa.Column(
                "mcp_carrier_mode",
                sa.String(16),
                nullable=False,
                server_default="inherit",
            ),
        )

    if not _col_exists(conn, "ai_claude_sessions", "custom_instructions"):
        op.add_column(
            "ai_claude_sessions",
            sa.Column(
                "custom_instructions",
                sa.Text(),
                nullable=False,
                server_default="",
            ),
        )


def downgrade() -> None:
    conn = op.get_bind()
    for tbl, col in (
        ("ai_claude_sessions", "custom_instructions"),
        ("ai_claude_sessions", "mcp_carrier_mode"),
        ("ai_skills", "surfaces"),
        ("ai_agents", "surfaces"),
    ):
        if _col_exists(conn, tbl, col):
            op.drop_column(tbl, col)
