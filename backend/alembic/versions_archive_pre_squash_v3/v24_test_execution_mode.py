"""test_executions 加 test_mode(执行模式快照)和 avg_iteration_duration_ms

执行记录目前只有 total_steps/passed_steps/failed_steps,三个字段在压测模式下
(is_perf_test=true,多次迭代并发跑同一批步骤)语义会错——"1个接口跑1000次压测"
会被算成"1000条用例通过/失败"。加 test_mode 把触发执行那一刻场景的
真实模式(normal/data_driven/perf_test)永久快照下来,前端才能按类型分别展示
"用例数"或"压测指标",不随后续场景配置被修改而改变历史记录的展示。

命名用 test_mode 而不是 execution_mode,是因为 PlanItem 已经有一个语义完全不同的
execution_mode 字段(inherit/serial/parallel,执行顺序控制),避免同名不同义混淆。

avg_iteration_duration_ms 是压测模式下"平均耗时"指标要用的,原来引擎内部
IterationExecutionResult 有算但没往 TestExecution 这层汇总。

Revision ID: v24_test_execution_mode
Revises: v23_env_var_unique_key
Create Date: 2026-07-14

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v24_test_execution_mode'
down_revision: Union[str, Sequence[str], None] = 'v23_env_var_unique_key'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE test_executions ADD COLUMN IF NOT EXISTS test_mode VARCHAR(20) NOT NULL DEFAULT 'normal';"
    ))
    op.execute(sa.text(
        "ALTER TABLE test_executions ADD COLUMN IF NOT EXISTS avg_iteration_duration_ms INTEGER;"
    ))


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE test_executions DROP COLUMN IF EXISTS avg_iteration_duration_ms;"))
    op.execute(sa.text("ALTER TABLE test_executions DROP COLUMN IF EXISTS test_mode;"))
