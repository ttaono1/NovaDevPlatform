"""test_management v2.6: evolve 5 legacy tables + add 6 tm_* domain tables

Revision ID: v86_test_mgmt_v2
Revises: v85_prompt_tenant_id
Create Date: 2026-12-25 16:30:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v86_test_mgmt_v2"
down_revision: Union[str, None] = "v85_prompt_tenant_id"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    return table_name in sa.inspect(bind).get_table_names()


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if table_name not in insp.get_table_names():
        return False
    return any(col["name"] == column_name for col in insp.get_columns(table_name))


def _index_exists(table_name: str, index_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if table_name not in insp.get_table_names():
        return False
    return any(idx["name"] == index_name for idx in insp.get_indexes(table_name))


def _drop_case_id_cascade_fks(table_name: str) -> None:
    """安全替换 suite_cases / case_execution_records 上指向 test_cases(id) 的旧外键"""
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if table_name not in insp.get_table_names():
        return
    for fk in insp.get_foreign_keys(table_name):
        if fk.get("referred_table") == "test_cases" and fk.get("constrained_columns") == ["case_id"]:
            fk_name = fk.get("name")
            if fk_name:
                op.drop_constraint(fk_name, table_name, type_="foreignkey")


def upgrade() -> None:
    # 1. PostgreSQL 原子自增序列（消灭并发撞号）
    for seq_sql in (
        "CREATE SEQUENCE IF NOT EXISTS seq_tm_case_number START WITH 1 INCREMENT BY 1",
        "CREATE SEQUENCE IF NOT EXISTS seq_tm_test_plans_seq START WITH 1 INCREMENT BY 1",
        "CREATE SEQUENCE IF NOT EXISTS seq_tm_self_tests_seq START WITH 1 INCREMENT BY 1",
        "CREATE SEQUENCE IF NOT EXISTS seq_tm_test_reports_seq START WITH 1 INCREMENT BY 1",
        "CREATE SEQUENCE IF NOT EXISTS seq_execution_suites_suite_id START WITH 10001 INCREMENT BY 1",
    ):
        op.execute(sa.text(seq_sql))

    if _table_exists("execution_suites"):
        op.execute(
            sa.text(
                "SELECT setval('seq_execution_suites_suite_id', "
                "GREATEST(COALESCE((SELECT MAX(suite_id) FROM execution_suites), 10000), 10000), true)"
            )
        )

    # 2. 新增 6 张 tm_* 轻量领域表
    if not _table_exists("tm_test_plans"):
        op.create_table(
            "tm_test_plans",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=False,
                server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
            ),
            sa.Column("seq", sa.Integer(), nullable=False),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
            sa.Column("version_ids", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("name", sa.String(200), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="planned"),
            sa.Column("lightweight", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("require_self_test", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("quality_gate_json", postgresql.JSONB(), nullable=True),
            sa.Column("start_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("end_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("entry_criteria", sa.Text(), nullable=True),
            sa.Column("exit_criteria", sa.Text(), nullable=True),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_tm_test_plans_tenant_id", "tm_test_plans", ["tenant_id"])
        op.create_index("ix_tm_test_plans_project_id", "tm_test_plans", ["project_id"])
        op.create_index("ix_tm_test_plans_status", "tm_test_plans", ["status"])

    if not _table_exists("tm_case_sets"):
        op.create_table(
            "tm_case_sets",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=False,
                server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
            ),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
            sa.Column("name", sa.String(160), nullable=False),
            sa.Column("kind", sa.String(20), nullable=False, server_default="filter"),
            sa.Column("filter_json", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("case_ids_json", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("scope", sa.String(20), nullable=False, server_default="shared"),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_tm_case_sets_tenant_id", "tm_case_sets", ["tenant_id"])
        op.create_index("ix_tm_case_sets_project_id", "tm_case_sets", ["project_id"])

    if not _table_exists("tm_test_devices"):
        op.create_table(
            "tm_test_devices",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=False,
                server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
            ),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
            sa.Column("alias", sa.String(120), nullable=False),
            sa.Column("platform", sa.String(20), nullable=False, server_default="android"),
            sa.Column("model", sa.String(120), nullable=True),
            sa.Column("os_version", sa.String(64), nullable=True),
            sa.Column("device_uid", sa.String(160), nullable=False),
            sa.Column("register_mode", sa.String(24), nullable=False, server_default="manual"),
            sa.Column("host_server_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("connection_uri", sa.String(255), nullable=True),
            sa.Column("scope", sa.String(20), nullable=False, server_default="shared"),
            sa.Column("custodian_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("status", sa.String(24), nullable=False, server_default="manual_only"),
            sa.Column("tags", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_tm_test_devices_tenant_id", "tm_test_devices", ["tenant_id"])
        op.create_index("ix_tm_test_devices_platform", "tm_test_devices", ["platform"])
        op.execute(
            sa.text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_tm_test_devices_tenant_uid_active "
                "ON tm_test_devices (tenant_id, device_uid) "
                "WHERE is_deleted = false AND device_uid IS NOT NULL AND device_uid <> ''"
            )
        )

    if not _table_exists("tm_self_tests"):
        op.create_table(
            "tm_self_tests",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=False,
                server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
            ),
            sa.Column("seq", sa.Integer(), nullable=False),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
            sa.Column("plan_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tm_test_plans.id", ondelete="SET NULL"), nullable=True),
            sa.Column("suite_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("execution_suites.id", ondelete="SET NULL"), nullable=True),
            sa.Column("version_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("versions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("platform_type", sa.String(20), nullable=False, server_default="web"),
            sa.Column("delivery_artifact_json", postgresql.JSONB(), nullable=True),
            sa.Column("name", sa.String(200), nullable=False),
            sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
            sa.Column("assignee_ids", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("build_ref", sa.String(200), nullable=True),
            sa.Column("submit_note", sa.Text(), nullable=True),
            sa.Column("reject_reason", sa.Text(), nullable=True),
            sa.Column("reject_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_tm_self_tests_tenant_status", "tm_self_tests", ["tenant_id", "is_deleted", "status"])

    if not _table_exists("tm_self_test_items"):
        op.create_table(
            "tm_self_test_items",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=False,
                server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
            ),
            sa.Column("self_test_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tm_self_tests.id", ondelete="CASCADE"), nullable=False),
            sa.Column("case_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("test_cases.id", ondelete="SET NULL"), nullable=True),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("snap_title", sa.String(240), nullable=False),
            sa.Column("snap_steps", sa.Text(), nullable=True),
            sa.Column("snap_steps_json", postgresql.JSONB(), nullable=True),
            sa.Column("snap_expected", sa.Text(), nullable=True),
            sa.Column("snap_priority", sa.String(10), nullable=True),
            sa.Column("result", sa.String(20), nullable=False, server_default="untested"),
            sa.Column("executor_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("remarks", sa.Text(), nullable=True),
            sa.Column("attachments", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_tm_self_test_items_self_test_id", "tm_self_test_items", ["self_test_id"])

    if not _table_exists("tm_test_reports"):
        op.create_table(
            "tm_test_reports",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "tenant_id",
                postgresql.UUID(as_uuid=True),
                nullable=False,
                server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"),
            ),
            sa.Column("seq", sa.Integer(), nullable=False),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
            sa.Column("plan_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tm_test_plans.id", ondelete="SET NULL"), nullable=True),
            sa.Column("suite_ids", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("version_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("versions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("title", sa.String(240), nullable=False),
            sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
            sa.Column("release_decision", sa.String(24), nullable=False, server_default="conditional_go"),
            sa.Column("platform_decisions_json", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("gate_results_json", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("snapshot_json", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("extra_defect_ids", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("auto_ref_json", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("conclusion_md", sa.Text(), nullable=True),
            sa.Column("risks_md", sa.Text(), nullable=True),
            sa.Column("next_actions_md", sa.Text(), nullable=True),
            sa.Column("share_token", sa.String(96), nullable=True, unique=True),
            sa.Column("share_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("share_passcode_hash", sa.String(255), nullable=True),
            sa.Column("archived_knowledge_doc_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_tm_test_reports_tenant_id", "tm_test_reports", ["tenant_id"])
        op.create_index("ix_tm_test_reports_status", "tm_test_reports", ["status"])

    # 3. 存量表零破坏演进
    # 3.1 case_module_configs: project_id 放宽可空
    if _table_exists("case_module_configs"):
        op.alter_column("case_module_configs", "project_id", existing_type=postgresql.UUID(as_uuid=True), nullable=True)

    # 3.2 test_cases: 增量扩列 + 一次性回填老状态与老文本模块
    if _table_exists("test_cases"):
        tc_cols = [
            ("module_id", sa.Column("module_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("case_module_configs.id", ondelete="SET NULL"), nullable=True)),
            ("review_status", sa.Column("review_status", sa.String(20), nullable=False, server_default="pending")),
            ("review_comment", sa.Column("review_comment", sa.Text(), nullable=True)),
            ("reviewed_by_id", sa.Column("reviewed_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)),
            ("reviewed_at", sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True)),
            ("steps_json", sa.Column("steps_json", postgresql.JSONB(), nullable=True)),
            ("platforms", sa.Column("platforms", postgresql.JSONB(), nullable=False, server_default=sa.text("'[\"web\"]'::jsonb"))),
            ("tags", sa.Column("tags", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb"))),
            ("applicable_version", sa.Column("applicable_version", sa.String(100), nullable=True)),
            ("source_defect_id", sa.Column("source_defect_id", postgresql.UUID(as_uuid=True), nullable=True)),
        ]
        for cname, col in tc_cols:
            if not _column_exists("test_cases", cname):
                op.add_column("test_cases", col)
        if not _index_exists("test_cases", "ix_test_cases_module_id"):
            op.create_index("ix_test_cases_module_id", "test_cases", ["module_id"])
        if not _index_exists("test_cases", "ix_test_cases_source_defect_id"):
            op.create_index("ix_test_cases_source_defect_id", "test_cases", ["source_defect_id"])
        if not _index_exists("test_cases", "ix_test_cases_tenant_review_status"):
            op.create_index("ix_test_cases_tenant_review_status", "test_cases", ["tenant_id", "is_deleted", "review_status"])

        # 一次性回填老状态（已评审→approved+active；draft/待评审→active；已废弃→deprecated）
        op.execute(
            sa.text(
                "UPDATE test_cases SET review_status = 'approved', status = 'active' "
                "WHERE status IN ('已评审', '评审通过', 'approved')"
            )
        )
        op.execute(
            sa.text(
                "UPDATE test_cases SET status = 'deprecated' "
                "WHERE status IN ('已废弃', '废弃')"
            )
        )
        op.execute(
            sa.text(
                "UPDATE test_cases SET status = 'active' "
                "WHERE status IS NULL OR status IN ('', 'draft', '待评审', '未评审', '生效', '正常')"
            )
        )

        # 一次性按存量文本 module 建一级模块节点并回填 test_cases.module_id
        if _table_exists("case_module_configs"):
            op.execute(
                sa.text(
                    """
                    INSERT INTO case_module_configs (id, tenant_id, project_id, module_name, parent_id, sort_order, created_at, updated_at)
                    SELECT
                        gen_random_uuid(),
                        src.tenant_id,
                        src.project_id,
                        src.mod_name,
                        NULL,
                        0,
                        CURRENT_TIMESTAMP,
                        CURRENT_TIMESTAMP
                    FROM (
                        SELECT DISTINCT tenant_id, project_id, TRIM(module) AS mod_name
                        FROM test_cases
                        WHERE is_deleted = false
                          AND module IS NOT NULL
                          AND TRIM(module) <> ''
                          AND module_id IS NULL
                    ) src
                    WHERE NOT EXISTS (
                        SELECT 1 FROM case_module_configs cm
                        WHERE cm.tenant_id = src.tenant_id
                          AND cm.parent_id IS NULL
                          AND cm.module_name = src.mod_name
                          AND (
                                (cm.project_id IS NULL AND src.project_id IS NULL)
                                OR cm.project_id = src.project_id
                              )
                    )
                    """
                )
            )
            op.execute(
                sa.text(
                    """
                    UPDATE test_cases tc
                    SET module_id = cm.id
                    FROM case_module_configs cm
                    WHERE tc.module_id IS NULL
                      AND tc.module IS NOT NULL
                      AND TRIM(tc.module) <> ''
                      AND cm.tenant_id = tc.tenant_id
                      AND cm.parent_id IS NULL
                      AND cm.module_name = TRIM(tc.module)
                      AND (
                            (cm.project_id IS NULL AND tc.project_id IS NULL)
                            OR cm.project_id = tc.project_id
                          )
                    """
                )
            )

    # 3.3 execution_suites: 演进为计划轮次/独立套件
    if _table_exists("execution_suites"):
        es_cols = [
            ("plan_id", sa.Column("plan_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tm_test_plans.id", ondelete="SET NULL"), nullable=True)),
            ("round_no", sa.Column("round_no", sa.Integer(), nullable=False, server_default="1")),
            ("suite_kind", sa.Column("suite_kind", sa.String(20), nullable=False, server_default="standalone")),
            ("platform_type", sa.Column("platform_type", sa.String(20), nullable=False, server_default="web")),
            ("target_context_json", sa.Column("target_context_json", postgresql.JSONB(), nullable=True)),
            ("parent_suite_id", sa.Column("parent_suite_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("execution_suites.id", ondelete="SET NULL"), nullable=True)),
            ("ai_session_id", sa.Column("ai_session_id", postgresql.UUID(as_uuid=True), nullable=True)),
            ("ai_batch_task_id", sa.Column("ai_batch_task_id", postgresql.UUID(as_uuid=True), nullable=True)),
            ("ai_dispatch_generation", sa.Column("ai_dispatch_generation", sa.Integer(), nullable=False, server_default="0")),
            ("env_matrix", sa.Column("env_matrix", postgresql.JSONB(), nullable=True)),
            ("start_at", sa.Column("start_at", sa.DateTime(timezone=True), nullable=True)),
            ("end_at", sa.Column("end_at", sa.DateTime(timezone=True), nullable=True)),
            ("closed_at", sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True)),
        ]
        for cname, col in es_cols:
            if not _column_exists("execution_suites", cname):
                op.add_column("execution_suites", col)
        if not _index_exists("execution_suites", "ix_execution_suites_plan_id"):
            op.create_index("ix_execution_suites_plan_id", "execution_suites", ["plan_id"])
        if not _index_exists("execution_suites", "ix_execution_suites_parent_suite_id"):
            op.create_index("ix_execution_suites_parent_suite_id", "execution_suites", ["parent_suite_id"])
        if not _index_exists("execution_suites", "ix_execution_suites_ai_session_id"):
            op.create_index("ix_execution_suites_ai_session_id", "execution_suites", ["ai_session_id"])

        op.execute(sa.text("UPDATE execution_suites SET status = 'pending' WHERE status = 'planned'"))
        op.execute(sa.text("UPDATE execution_suites SET status = 'closed' WHERE status = 'completed'"))

    # 3.4 suite_cases: 外键改 ON DELETE SET NULL + 快照与 AI 溯源列 + 存量快照回填 + 部分唯一索引
    if _table_exists("suite_cases"):
        _drop_case_id_cascade_fks("suite_cases")
        op.alter_column("suite_cases", "case_id", existing_type=postgresql.UUID(as_uuid=True), nullable=True)
        op.create_foreign_key(
            "fk_suite_cases_case_id_set_null",
            "suite_cases",
            "test_cases",
            ["case_id"],
            ["id"],
            ondelete="SET NULL",
        )
        sc_cols = [
            ("snap_case_number", sa.Column("snap_case_number", sa.String(50), nullable=True)),
            ("snap_title", sa.Column("snap_title", sa.String(200), nullable=True)),
            ("snap_module", sa.Column("snap_module", sa.String(100), nullable=True)),
            ("snap_priority", sa.Column("snap_priority", sa.String(10), nullable=True)),
            ("snap_precondition", sa.Column("snap_precondition", sa.Text(), nullable=True)),
            ("snap_steps", sa.Column("snap_steps", sa.Text(), nullable=True)),
            ("snap_steps_json", sa.Column("snap_steps_json", postgresql.JSONB(), nullable=True)),
            ("snap_expected", sa.Column("snap_expected", sa.Text(), nullable=True)),
            ("executor_id", sa.Column("executor_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)),
            ("prev_result", sa.Column("prev_result", sa.String(20), nullable=True)),
            ("step_results_json", sa.Column("step_results_json", postgresql.JSONB(), nullable=True)),
            ("attachments", sa.Column("attachments", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb"))),
            ("env_label", sa.Column("env_label", sa.String(64), nullable=True)),
            ("needs_retest", sa.Column("needs_retest", sa.Boolean(), nullable=False, server_default=sa.text("false"))),
            ("source", sa.Column("source", sa.String(20), nullable=False, server_default="manual")),
            ("ai_exec_status", sa.Column("ai_exec_status", sa.String(20), nullable=False, server_default="none")),
            ("ai_skip_reason", sa.Column("ai_skip_reason", sa.Text(), nullable=True)),
            ("review_status", sa.Column("review_status", sa.String(20), nullable=False, server_default="none")),
            ("ai_session_id", sa.Column("ai_session_id", postgresql.UUID(as_uuid=True), nullable=True)),
            ("ai_run_id", sa.Column("ai_run_id", postgresql.UUID(as_uuid=True), nullable=True)),
        ]
        for cname, col in sc_cols:
            if not _column_exists("suite_cases", cname):
                op.add_column("suite_cases", col)

        # 回填存量老套件快照
        op.execute(
            sa.text(
                """
                UPDATE suite_cases sc
                SET snap_case_number = tc.case_number,
                    snap_title = tc.title,
                    snap_module = tc.module,
                    snap_priority = tc.priority,
                    snap_precondition = tc.precondition,
                    snap_steps = tc.steps,
                    snap_steps_json = tc.steps_json,
                    snap_expected = tc.expected_result
                FROM test_cases tc
                WHERE sc.case_id = tc.id
                  AND sc.snap_title IS NULL
                """
            )
        )
        # 归一化老状态值
        op.execute(sa.text("UPDATE suite_cases SET execution_status = 'pass' WHERE execution_status IN ('executed', 'passed')"))
        op.execute(sa.text("UPDATE suite_cases SET execution_status = 'fail' WHERE execution_status = 'failed'"))
        op.execute(sa.text("UPDATE suite_cases SET execution_status = 'na' WHERE execution_status IN ('next_version', 'skip', 'skipped')"))

        # 防同轮同端重复入轮的部分唯一索引（清理潜在历史重复行后建索引）
        op.execute(
            sa.text(
                """
                DELETE FROM suite_cases a
                USING suite_cases b
                WHERE a.id < b.id
                  AND a.suite_id = b.suite_id
                  AND a.case_id IS NOT NULL
                  AND a.case_id = b.case_id
                  AND COALESCE(a.env_label, '') = COALESCE(b.env_label, '')
                """
            )
        )
        op.execute(
            sa.text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_suite_cases_suite_case_env "
                "ON suite_cases (suite_id, case_id, COALESCE(env_label, '')) "
                "WHERE case_id IS NOT NULL"
            )
        )
        if not _index_exists("suite_cases", "ix_suite_cases_tenant_assignee_status"):
            op.create_index(
                "ix_suite_cases_tenant_assignee_status",
                "suite_cases",
                ["tenant_id", "assignee_id", "execution_status"],
            )
        if not _index_exists("suite_cases", "ix_suite_cases_tenant_suite_retest"):
            op.create_index(
                "ix_suite_cases_tenant_suite_retest",
                "suite_cases",
                ["tenant_id", "suite_id", "needs_retest"],
            )
        if not _index_exists("suite_cases", "ix_suite_cases_tenant_suite_ai"):
            op.create_index(
                "ix_suite_cases_tenant_suite_ai",
                "suite_cases",
                ["tenant_id", "suite_id", "ai_exec_status", "review_status"],
            )

    # 3.5 case_execution_records: 外键改 ON DELETE SET NULL + 审计扩展列
    if _table_exists("case_execution_records"):
        _drop_case_id_cascade_fks("case_execution_records")
        op.alter_column("case_execution_records", "case_id", existing_type=postgresql.UUID(as_uuid=True), nullable=True)
        op.create_foreign_key(
            "fk_case_exec_records_case_id_set_null",
            "case_execution_records",
            "test_cases",
            ["case_id"],
            ["id"],
            ondelete="SET NULL",
        )
        cer_cols = [
            ("suite_case_id", sa.Column("suite_case_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("suite_cases.id", ondelete="SET NULL"), nullable=True)),
            ("snap_case_number", sa.Column("snap_case_number", sa.String(50), nullable=True)),
            ("snap_title", sa.Column("snap_title", sa.String(200), nullable=True)),
            ("from_status", sa.Column("from_status", sa.String(20), nullable=True)),
            ("to_status", sa.Column("to_status", sa.String(20), nullable=True)),
            ("step_results_json", sa.Column("step_results_json", postgresql.JSONB(), nullable=True)),
            ("env_label", sa.Column("env_label", sa.String(64), nullable=True)),
        ]
        for cname, col in cer_cols:
            if not _column_exists("case_execution_records", cname):
                op.add_column("case_execution_records", col)
        if not _index_exists("case_execution_records", "ix_case_execution_records_tenant_id"):
            op.create_index("ix_case_execution_records_tenant_id", "case_execution_records", ["tenant_id"])
        if not _index_exists("case_execution_records", "ix_case_execution_records_suite_case_id"):
            op.create_index("ix_case_execution_records_suite_case_id", "case_execution_records", ["suite_case_id"])


def downgrade() -> None:
    for idx, tbl in (
        ("ix_suite_cases_tenant_suite_ai", "suite_cases"),
        ("ix_suite_cases_tenant_suite_retest", "suite_cases"),
        ("ix_suite_cases_tenant_assignee_status", "suite_cases"),
        ("uq_suite_cases_suite_case_env", "suite_cases"),
        ("ix_test_cases_tenant_review_status", "test_cases"),
        ("ix_case_execution_records_tenant_id", "case_execution_records"),
        ("ix_case_execution_records_suite_case_id", "case_execution_records"),
    ):
        if _index_exists(tbl, idx):
            op.drop_index(idx, table_name=tbl)

    for tbl in (
        "tm_test_reports",
        "tm_self_test_items",
        "tm_self_tests",
        "tm_test_devices",
        "tm_case_sets",
        "tm_test_plans",
    ):
        if _table_exists(tbl):
            op.drop_table(tbl)
