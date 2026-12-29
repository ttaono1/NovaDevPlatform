"""align project milestones, dev/qa tasks, and test plans/rounds scope & workload (v2.5)

Revision ID: v91_project_dev_qa_alignment
Revises: v90_project_sprints_risks
Create Date: 2026-12-28 10:40:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v91_project_dev_qa_alignment"
down_revision: Union[str, None] = "v90_project_sprints_risks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def _column_exists(tbl: str, col: str) -> bool:
    insp = sa.inspect(op.get_bind())
    if tbl not in insp.get_table_names():
        return False
    return any(c["name"] == col for c in insp.get_columns(tbl))


def _index_exists(tbl: str, idx_name: str) -> bool:
    insp = sa.inspect(op.get_bind())
    if tbl not in insp.get_table_names():
        return False
    return any(ix["name"] == idx_name for ix in insp.get_indexes(tbl))


def _relax_project_fk_to_set_null(tbl: str) -> None:
    """将 wi_requirements / wi_tasks 的 project_id 放宽为可空并将 CASCADE 外键替换为 SET NULL"""
    if not _table_exists(tbl) or not _column_exists(tbl, "project_id"):
        return
    op.alter_column(tbl, "project_id", existing_type=postgresql.UUID(as_uuid=True), nullable=True)
    insp = sa.inspect(op.get_bind())
    for fk in insp.get_foreign_keys(tbl):
        if fk.get("referred_table") == "projects" and fk.get("constrained_columns") == ["project_id"]:
            fk_name = fk.get("name")
            ondelete = (fk.get("options") or {}).get("ondelete", "")
            if fk_name and str(ondelete).upper() != "SET NULL":
                op.drop_constraint(fk_name, tbl, type_="foreignkey")
                op.create_foreign_key(
                    f"fk_{tbl}_project_id_projects",
                    tbl,
                    "projects",
                    ["project_id"],
                    ["id"],
                    ondelete="SET NULL",
                )


def upgrade() -> None:
    # 1. project_milestones: 规划阶段预计投入工时
    if _table_exists("project_milestones") and not _column_exists("project_milestones", "planned_hours"):
        op.add_column("project_milestones", sa.Column("planned_hours", sa.Float(), nullable=True))

    # 2. wi_requirements & wi_tasks: project_id 可空 + SET NULL（支持全局未立项需求池与无项目公共任务）
    _relax_project_fk_to_set_null("wi_requirements")
    _relax_project_fk_to_set_null("wi_tasks")

    # 3. tm_test_plans: 绑定规划里程碑 / 迭代 / 覆盖需求范围 / 预估工时
    if _table_exists("tm_test_plans"):
        if not _column_exists("tm_test_plans", "milestone_id"):
            op.add_column("tm_test_plans", sa.Column("milestone_id", postgresql.UUID(as_uuid=True), nullable=True))
        if not _column_exists("tm_test_plans", "sprint_id"):
            op.add_column("tm_test_plans", sa.Column("sprint_id", postgresql.UUID(as_uuid=True), nullable=True))
        if not _column_exists("tm_test_plans", "requirement_ids"):
            op.add_column(
                "tm_test_plans",
                sa.Column("requirement_ids", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            )
        if not _column_exists("tm_test_plans", "estimated_hours"):
            op.add_column("tm_test_plans", sa.Column("estimated_hours", sa.Float(), nullable=True))
        if not _index_exists("tm_test_plans", "ix_tm_test_plans_milestone_id"):
            op.create_index("ix_tm_test_plans_milestone_id", "tm_test_plans", ["milestone_id"])
        if not _index_exists("tm_test_plans", "ix_tm_test_plans_sprint_id"):
            op.create_index("ix_tm_test_plans_sprint_id", "tm_test_plans", ["sprint_id"])

    # 4. execution_suites（测试轮次）: 绑定规划节点（如第一轮/第二轮测试） / 迭代 / 覆盖需求 / 预估工时
    if _table_exists("execution_suites"):
        if not _column_exists("execution_suites", "milestone_id"):
            op.add_column("execution_suites", sa.Column("milestone_id", postgresql.UUID(as_uuid=True), nullable=True))
        if not _column_exists("execution_suites", "sprint_id"):
            op.add_column("execution_suites", sa.Column("sprint_id", postgresql.UUID(as_uuid=True), nullable=True))
        if not _column_exists("execution_suites", "requirement_ids"):
            op.add_column(
                "execution_suites",
                sa.Column("requirement_ids", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
            )
        if not _column_exists("execution_suites", "estimated_hours"):
            op.add_column("execution_suites", sa.Column("estimated_hours", sa.Float(), nullable=True))
        if not _index_exists("execution_suites", "ix_execution_suites_milestone_id"):
            op.create_index("execution_suites", ["milestone_id"]) if False else op.create_index(
                "ix_execution_suites_milestone_id", "execution_suites", ["milestone_id"]
            )
        if not _index_exists("execution_suites", "ix_execution_suites_sprint_id"):
            op.create_index("ix_execution_suites_sprint_id", "execution_suites", ["sprint_id"])

    # 5. tm_self_tests: 提测单包含的需求范围
    if _table_exists("tm_self_tests") and not _column_exists("tm_self_tests", "requirement_ids"):
        op.add_column(
            "tm_self_tests",
            sa.Column("requirement_ids", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        )

    # 6. test_cases: 关联结构化需求 WIRequirement（弱引用，不跨模块强外键）
    if _table_exists("test_cases"):
        if not _column_exists("test_cases", "requirement_id"):
            op.add_column("test_cases", sa.Column("requirement_id", postgresql.UUID(as_uuid=True), nullable=True))
        if not _index_exists("test_cases", "ix_test_cases_requirement_id"):
            op.create_index("ix_test_cases_requirement_id", "test_cases", ["requirement_id"])


def downgrade() -> None:
    if _table_exists("test_cases") and _column_exists("test_cases", "requirement_id"):
        if _index_exists("test_cases", "ix_test_cases_requirement_id"):
            op.drop_index("ix_test_cases_requirement_id", table_name="test_cases")
        op.drop_column("test_cases", "requirement_id")
    if _table_exists("tm_self_tests") and _column_exists("tm_self_tests", "requirement_ids"):
        op.drop_column("tm_self_tests", "requirement_ids")
    if _table_exists("execution_suites"):
        for idx in ("ix_execution_suites_milestone_id", "ix_execution_suites_sprint_id"):
            if _index_exists("execution_suites", idx):
                op.drop_index(idx, table_name="execution_suites")
        for col in ("estimated_hours", "requirement_ids", "sprint_id", "milestone_id"):
            if _column_exists("execution_suites", col):
                op.drop_column("execution_suites", col)
    if _table_exists("tm_test_plans"):
        for idx in ("ix_tm_test_plans_milestone_id", "ix_tm_test_plans_sprint_id"):
            if _index_exists("tm_test_plans", idx):
                op.drop_index(idx, table_name="tm_test_plans")
        for col in ("estimated_hours", "requirement_ids", "sprint_id", "milestone_id"):
            if _column_exists("tm_test_plans", col):
                op.drop_column("tm_test_plans", col)
    if _table_exists("project_milestones") and _column_exists("project_milestones", "planned_hours"):
        op.drop_column("project_milestones", "planned_hours")
