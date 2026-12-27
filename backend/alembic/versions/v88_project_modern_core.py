"""add modern project management core tables and extensions (Phase A)

Revision ID: v88_project_modern_core
Revises: v87_plan_suite_actual_times
Create Date: 2026-12-26 16:15:00
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import date
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v88_project_modern_core"
down_revision: Union[str, None] = "v87_plan_suite_actual_times"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_DATE_RE = re.compile(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})")


def _table_exists(table_name: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return table_name in insp.get_table_names()


def _column_exists(table_name: str, column_name: str) -> bool:
    insp = sa.inspect(op.get_bind())
    if table_name not in insp.get_table_names():
        return False
    return any(col["name"] == column_name for col in insp.get_columns(table_name))


def _index_exists(table_name: str, index_name: str) -> bool:
    insp = sa.inspect(op.get_bind())
    if table_name not in insp.get_table_names():
        return False
    return any(idx["name"] == index_name for idx in insp.get_indexes(table_name))


def _parse_date_safe(raw: str | None) -> date | None:
    if not raw:
        return None
    m = _DATE_RE.search(str(raw).strip())
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def upgrade() -> None:
    bind = op.get_bind()

    # 1. 增量扩列 projects 表
    project_cols = [
        ("management_mode", sa.Column("management_mode", sa.String(20), nullable=False, server_default="scrum")),
        ("visibility", sa.Column("visibility", sa.String(20), nullable=False, server_default="open")),
        ("health_status", sa.Column("health_status", sa.String(16), nullable=False, server_default="green")),
        ("health_override_mode", sa.Column("health_override_mode", sa.String(16), nullable=False, server_default="auto")),
        ("health_reasons_json", sa.Column("health_reasons_json", postgresql.JSONB, nullable=True, server_default=sa.text("'[]'::jsonb"))),
        ("health_summary", sa.Column("health_summary", sa.String(500), nullable=True)),
        ("metrics_cache_json", sa.Column("metrics_cache_json", postgresql.JSONB, nullable=True, server_default=sa.text("'{}'::jsonb"))),
        ("metrics_refreshed_at", sa.Column("metrics_refreshed_at", sa.DateTime(timezone=True), nullable=True)),
        ("planned_start_date", sa.Column("planned_start_date", sa.Date, nullable=True)),
        ("planned_end_date", sa.Column("planned_end_date", sa.Date, nullable=True)),
        ("baseline_end_date", sa.Column("baseline_end_date", sa.Date, nullable=True)),
        ("baseline_locked_at", sa.Column("baseline_locked_at", sa.DateTime(timezone=True), nullable=True)),
        ("actual_start_date", sa.Column("actual_start_date", sa.Date, nullable=True)),
        ("actual_end_date", sa.Column("actual_end_date", sa.Date, nullable=True)),
        ("progress_mode", sa.Column("progress_mode", sa.String(20), nullable=False, server_default="auto_milestone")),
        ("progress_pct", sa.Column("progress_pct", sa.Integer, nullable=False, server_default="0")),
        ("template_id", sa.Column("template_id", postgresql.UUID(as_uuid=True), nullable=True)),
        ("bound_automation_json", sa.Column("bound_automation_json", postgresql.JSONB, nullable=True, server_default=sa.text("'{}'::jsonb"))),
        ("automation_config_json", sa.Column("automation_config_json", postgresql.JSONB, nullable=True, server_default=sa.text("'{}'::jsonb"))),
    ]
    for col_name, col_def in project_cols:
        if not _column_exists("projects", col_name):
            op.add_column("projects", col_def)

    if not _index_exists("projects", "ix_projects_visibility"):
        op.create_index("ix_projects_visibility", "projects", ["visibility"])

    # 将全局 projects.code 唯一约束/唯一索引迁移为租户内未删部分唯一索引
    insp = sa.inspect(bind)
    for uc in insp.get_unique_constraints("projects"):
        if uc.get("column_names") == ["code"] and uc.get("name"):
            op.drop_constraint(uc["name"], "projects", type_="unique")
    for idx in insp.get_indexes("projects"):
        if idx.get("unique") and idx.get("column_names") == ["code"] and idx.get("name"):
            op.drop_index(idx["name"], table_name="projects")
    if not _index_exists("projects", "uq_projects_tenant_code"):
        op.execute(
            sa.text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_projects_tenant_code "
                "ON projects (tenant_id, code) WHERE is_deleted = false"
            )
        )

    # 幂等解析存量 projects.start_date / end_date 回填标准 Date 列
    rows = bind.execute(
        sa.text(
            "SELECT id, start_date, end_date, planned_start_date, planned_end_date "
            "FROM projects WHERE (start_date IS NOT NULL AND planned_start_date IS NULL) "
            "OR (end_date IS NOT NULL AND planned_end_date IS NULL)"
        )
    ).fetchall()
    for pid, s_raw, e_raw, ps, pe in rows:
        new_ps = ps or _parse_date_safe(s_raw)
        new_pe = pe or _parse_date_safe(e_raw)
        if new_ps != ps or new_pe != pe:
            bind.execute(
                sa.text(
                    "UPDATE projects SET planned_start_date = :ps, planned_end_date = :pe WHERE id = :pid"
                ),
                {"ps": new_ps, "pe": new_pe, "pid": pid},
            )

    # 2. 增量扩列 versions 表
    version_cols = [
        ("target_release_date", sa.Column("target_release_date", sa.Date, nullable=True)),
        ("baseline_release_date", sa.Column("baseline_release_date", sa.Date, nullable=True)),
        ("actual_release_date", sa.Column("actual_release_date", sa.Date, nullable=True)),
        ("git_tag", sa.Column("git_tag", sa.String(100), nullable=True)),
        ("release_notes", sa.Column("release_notes", sa.Text, nullable=True)),
        ("quality_gate_override", sa.Column("quality_gate_override", postgresql.JSONB, nullable=True)),
        ("bound_automation_json", sa.Column("bound_automation_json", postgresql.JSONB, nullable=True)),
        ("release_checklist", sa.Column("release_checklist", postgresql.JSONB, nullable=True, server_default=sa.text("'[]'::jsonb"))),
        ("release_snapshot_json", sa.Column("release_snapshot_json", postgresql.JSONB, nullable=True)),
        ("gate_override_json", sa.Column("gate_override_json", postgresql.JSONB, nullable=True)),
        ("pm_id", sa.Column("pm_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)),
        ("po_id", sa.Column("po_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)),
        ("dev_lead_id", sa.Column("dev_lead_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)),
        ("test_lead_id", sa.Column("test_lead_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)),
    ]
    for col_name, col_def in version_cols:
        if not _column_exists("versions", col_name):
            op.add_column("versions", col_def)

    # 3. 建表 project_members
    if not _table_exists("project_members"):
        op.create_table(
            "project_members",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("role", sa.String(24), nullable=False, server_default="member"),
            sa.Column("titles", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("added_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("project_id", "user_id", name="uq_project_member"),
        )
        op.create_index("ix_project_members_project_id", "project_members", ["project_id"])
        op.create_index("ix_project_members_user_id", "project_members", ["user_id"])
        op.create_index("ix_project_members_tenant_user", "project_members", ["tenant_id", "user_id"])

    # 幂等回填旧项目 owner 与 4 张领队关联表至 project_members（跳过历史脏数据中已不存在的孤儿 user_id）
    valid_user_ids = {r[0] for r in bind.execute(sa.text("SELECT id FROM users")).fetchall()}
    proj_rows = bind.execute(
        sa.text("SELECT id, tenant_id, owner_id, created_by_id FROM projects WHERE is_deleted = false")
    ).fetchall()
    proj_tenant_map = {r[0]: r[1] for r in proj_rows}
    member_acc: dict[tuple[uuid.UUID, uuid.UUID], dict] = {}

    role_rank = {"viewer": 10, "member": 20, "project_admin": 30, "project_owner": 40}

    def _merge(pid: uuid.UUID, uid: uuid.UUID | None, role: str, title: str | None = None) -> None:
        if not uid or uid not in valid_user_ids or pid not in proj_tenant_map:
            return
        key = (pid, uid)
        cur = member_acc.get(key)
        if cur is None:
            cur = {"tenant_id": proj_tenant_map[pid], "role": role, "titles": set()}
            member_acc[key] = cur
        elif role_rank.get(role, 0) > role_rank.get(cur["role"], 0):
            cur["role"] = role
        if title:
            cur["titles"].add(title)

    for pid, _tid, owner_id, created_by_id in proj_rows:
        _merge(pid, owner_id or created_by_id, "project_owner")

    legacy_tables = [
        ("project_managers", "project_admin", "pm"),
        ("project_product_owners", "member", "po"),
        ("project_dev_leads", "member", "dev_lead"),
        ("project_test_leads", "member", "test_lead"),
    ]
    for tbl, role, title in legacy_tables:
        if _table_exists(tbl):
            for pid, uid in bind.execute(sa.text(f"SELECT project_id, user_id FROM {tbl}")).fetchall():
                _merge(pid, uid, role, title)

    for (pid, uid), info in member_acc.items():
        bind.execute(
            sa.text(
                "INSERT INTO project_members (id, tenant_id, project_id, user_id, role, titles, joined_at, created_at, updated_at) "
                "VALUES (:id, :tid, :pid, :uid, :role, CAST(:titles AS jsonb), now(), now(), now()) "
                "ON CONFLICT (project_id, user_id) DO NOTHING"
            ),
            {
                "id": uuid.uuid4(),
                "tid": info["tenant_id"],
                "pid": pid,
                "uid": uid,
                "role": info["role"],
                "titles": json.dumps(sorted(info["titles"])),
            },
        )

    # 4. 建表 project_milestones
    if not _table_exists("project_milestones"):
        op.create_table(
            "project_milestones",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("version_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("versions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("name", sa.String(200), nullable=False),
            sa.Column("description", sa.Text, nullable=True),
            sa.Column("stage_type", sa.String(32), nullable=False, server_default="custom"),
            sa.Column("parallel_group", sa.String(80), nullable=True),
            sa.Column("platform_tags", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("depends_on_ids", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
            sa.Column("owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("planned_start", sa.Date, nullable=True),
            sa.Column("planned_end", sa.Date, nullable=True),
            sa.Column("baseline_end", sa.Date, nullable=True),
            sa.Column("actual_start", sa.Date, nullable=True),
            sa.Column("actual_end", sa.Date, nullable=True),
            sa.Column("sort_order", sa.Integer, nullable=False, server_default="0"),
            sa.Column("checklist_json", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("deliverables_json", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("gate_binding_json", postgresql.JSONB, nullable=True),
            sa.Column("last_nudged_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("status_changed_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("is_deleted", sa.Boolean, nullable=False, server_default=sa.text("false")),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_project_milestones_proj_sort", "project_milestones", ["project_id", "sort_order"])
        op.create_index("ix_project_milestones_version_id", "project_milestones", ["version_id"])
        op.create_index("ix_project_milestones_owner_id", "project_milestones", ["owner_id"])

    # 5. 建表 project_templates
    if not _table_exists("project_templates"):
        op.create_table(
            "project_templates",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("description", sa.Text, nullable=True),
            sa.Column("management_mode", sa.String(20), nullable=False, server_default="scrum"),
            sa.Column("is_system", sa.Boolean, nullable=False, server_default=sa.text("false")),
            sa.Column("default_milestones_json", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("default_gate_config_json", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("default_checklist_json", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("default_automation_json", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("is_deleted", sa.Boolean, nullable=False, server_default=sa.text("false")),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_project_templates_tenant", "project_templates", ["tenant_id"])

    # 6. 建表 project_status_updates
    if not _table_exists("project_status_updates"):
        op.create_table(
            "project_status_updates",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("author_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("health_status", sa.String(16), nullable=False, server_default="green"),
            sa.Column("system_health_status", sa.String(16), nullable=True),
            sa.Column("title", sa.String(200), nullable=False),
            sa.Column("content_md", sa.Text, nullable=False),
            sa.Column("metrics_snapshot_json", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("pushed_feishu_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_project_updates_proj_created", "project_status_updates", ["project_id", "created_at"])

    # 7. 建表 project_activities
    if not _table_exists("project_activities"):
        op.create_table(
            "project_activities",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("actor_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("action_type", sa.String(64), nullable=False),
            sa.Column("target_type", sa.String(40), nullable=True),
            sa.Column("target_id", sa.String(64), nullable=True),
            sa.Column("summary", sa.String(500), nullable=False),
            sa.Column("detail_json", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_project_activities_proj_created", "project_activities", ["project_id", "created_at"])
        op.create_index("ix_project_activities_action", "project_activities", ["action_type"])

    # 8. 建表 project_comments（仅项目域实体评论）
    if not _table_exists("project_comments"):
        op.create_table(
            "project_comments",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("entity_type", sa.String(32), nullable=False),
            sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("parent_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("project_comments.id", ondelete="SET NULL"), nullable=True),
            sa.Column("author_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("content", sa.Text, nullable=False),
            sa.Column("mentioned_user_ids", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("is_deleted", sa.Boolean, nullable=False, server_default=sa.text("false")),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index(
            "ix_project_comments_entity",
            "project_comments",
            ["tenant_id", "entity_type", "entity_id", "created_at"],
        )

    # 9. 建表 project_favorites
    if not _table_exists("project_favorites"):
        op.create_table(
            "project_favorites",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False, index=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("project_id", "user_id", name="uq_project_favorite"),
        )
        op.create_index("ix_project_favorites_user", "project_favorites", ["tenant_id", "user_id"])


def downgrade() -> None:
    op.execute(sa.text("DROP INDEX IF EXISTS uq_projects_tenant_code"))
    for tbl in (
        "project_favorites",
        "project_comments",
        "project_activities",
        "project_status_updates",
        "project_templates",
        "project_milestones",
        "project_members",
    ):
        if _table_exists(tbl):
            op.drop_table(tbl)

    for col in (
        "test_lead_id",
        "dev_lead_id",
        "po_id",
        "pm_id",
        "gate_override_json",
        "release_snapshot_json",
        "release_checklist",
        "bound_automation_json",
        "quality_gate_override",
        "release_notes",
        "git_tag",
        "actual_release_date",
        "baseline_release_date",
        "target_release_date",
    ):
        if _column_exists("versions", col):
            op.drop_column("versions", col)

    for col in (
        "automation_config_json",
        "bound_automation_json",
        "template_id",
        "progress_pct",
        "progress_mode",
        "actual_end_date",
        "actual_start_date",
        "baseline_locked_at",
        "baseline_end_date",
        "planned_end_date",
        "planned_start_date",
        "metrics_refreshed_at",
        "metrics_cache_json",
        "health_summary",
        "health_reasons_json",
        "health_override_mode",
        "health_status",
        "visibility",
        "management_mode",
    ):
        if _column_exists("projects", col):
            op.drop_column("projects", col)
