"""新建 specialized_test_runs 表，支撑「专项测试」（SSE 流式压测 / 离线 ASR 压测）模块。

每次压测跑完写一行汇总记录，供历史列表查看；逐请求明细/失败样本/AI建议/
报告文本都塞进 report_summary（JSONB），不单独建明细表——压测结果只用于
人工排查性能问题，不需要接口测试执行记录那种逐步骤下钻。

Revision ID: v35_specialized_test_runs
Revises: v34_project_rule_extraction
Create Date: 2026-07-15

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v35_specialized_test_runs'
down_revision: Union[str, Sequence[str], None] = 'v34_project_rule_extraction'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS specialized_test_runs (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            test_type VARCHAR(20) NOT NULL,
            api_name VARCHAR(100) NOT NULL,
            env VARCHAR(20) NOT NULL,
            region VARCHAR(10) NOT NULL,
            concurrency INTEGER NOT NULL,
            count INTEGER NOT NULL,
            e2ee BOOLEAN NOT NULL DEFAULT false,
            status VARCHAR(20) NOT NULL DEFAULT 'running',
            total_requests INTEGER NOT NULL DEFAULT 0,
            success_rate DOUBLE PRECISION,
            rate_limited_count INTEGER NOT NULL DEFAULT 0,
            p50_ms DOUBLE PRECISION,
            p95_ms DOUBLE PRECISION,
            p99_ms DOUBLE PRECISION,
            report_summary JSONB,
            started_at TIMESTAMP WITH TIME ZONE NOT NULL,
            finished_at TIMESTAMP WITH TIME ZONE
        );
    """))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_specialized_test_runs_test_type "
        "ON specialized_test_runs (test_type);"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_specialized_test_runs_started_at "
        "ON specialized_test_runs (started_at DESC);"
    ))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS specialized_test_runs;"))
