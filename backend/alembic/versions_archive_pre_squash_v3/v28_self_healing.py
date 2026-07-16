"""执行自愈:enable_self_healing开关字段 + self_healing_attempts/ai_patch_decisions/scenario_revisions三张表

场景/计划执行失败后,AI诊断失败原因并提出候选补丁,人工审批合并后写回
TestStep.step_config,并生成一条场景配置版本快照(scenario_revisions)供diff/回滚。
人工审批是唯一最后防线,不做全自动接受——所有写库动作只在人工确认合并时发生。

新增两个布尔开关字段默认false,保证历史场景/计划行为不变;三张新表都是纯新增,
不修改任何现有表结构,对现有执行记录/报告生成逻辑零影响。

Revision ID: v28_self_healing
Revises: v27_scenario_perf_mode
Create Date: 2026-07-15

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v28_self_healing'
down_revision: Union[str, Sequence[str], None] = 'v27_scenario_perf_mode'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE test_scenarios ADD COLUMN IF NOT EXISTS enable_self_healing BOOLEAN NOT NULL DEFAULT false;"
    ))
    op.execute(sa.text(
        "ALTER TABLE test_plans ADD COLUMN IF NOT EXISTS enable_self_healing BOOLEAN NOT NULL DEFAULT false;"
    ))

    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS self_healing_attempts (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            execution_id UUID NOT NULL REFERENCES test_executions(id) ON DELETE CASCADE,
            round_no INTEGER NOT NULL DEFAULT 1,
            target_step_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            failure_type VARCHAR(20) NOT NULL,
            patch_json JSONB,
            verify_result JSONB,
            status VARCHAR(20) NOT NULL DEFAULT 'pending',
            synced_asset_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            revalidation_execution_id UUID REFERENCES test_executions(id) ON DELETE SET NULL
        );
    """))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_self_healing_attempts_execution_id ON self_healing_attempts(execution_id);"
    ))

    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS ai_patch_decisions (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            attempt_id UUID NOT NULL REFERENCES self_healing_attempts(id) ON DELETE CASCADE,
            patch_key VARCHAR(255) NOT NULL,
            decision VARCHAR(20) NOT NULL,
            decided_by_id UUID REFERENCES users(id) ON DELETE SET NULL
        );
    """))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_ai_patch_decisions_attempt_id ON ai_patch_decisions(attempt_id);"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_ai_patch_decisions_patch_key ON ai_patch_decisions(patch_key);"
    ))

    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS scenario_revisions (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            scenario_id UUID NOT NULL REFERENCES test_scenarios(id) ON DELETE CASCADE,
            revision_number INTEGER NOT NULL,
            config_snapshot JSONB NOT NULL,
            source_type VARCHAR(20) NOT NULL,
            source_attempt_id UUID REFERENCES self_healing_attempts(id) ON DELETE SET NULL,
            change_summary TEXT
        );
    """))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_scenario_revisions_scenario_id ON scenario_revisions(scenario_id);"
    ))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS scenario_revisions;"))
    op.execute(sa.text("DROP TABLE IF EXISTS ai_patch_decisions;"))
    op.execute(sa.text("DROP TABLE IF EXISTS self_healing_attempts;"))
    op.execute(sa.text("ALTER TABLE test_plans DROP COLUMN IF EXISTS enable_self_healing;"))
    op.execute(sa.text("ALTER TABLE test_scenarios DROP COLUMN IF EXISTS enable_self_healing;"))
