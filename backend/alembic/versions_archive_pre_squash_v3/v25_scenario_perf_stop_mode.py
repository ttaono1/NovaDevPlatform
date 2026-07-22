"""test_scenarios 加压测停止条件字段:perf_stop_mode/ramp_up_seconds/duration_seconds

之前压测只有"并发数+总迭代次数"，是"一次性建好N个任务、受并发上限限制同时跑几个"的
模式，没有常见压测工具(JMeter/k6/Locust)那种"渐进加压"和"按时长持续压测"的能力。
加这三个字段：perf_stop_mode 显式记录用户选的是"按迭代数"还是"按时长"(单选，不是
靠猜哪个字段有值来推断)；ramp_up_seconds 渐进加压秒数；duration_seconds 按时长模式
下的压测持续时间。默认值保证现存压测场景配置的行为不变(等价于原来"一次性拉满并发,
跑固定迭代数"的模式)。

Revision ID: v25_scenario_perf_stop_mode
Revises: v24_test_execution_mode
Create Date: 2026-07-14

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v25_scenario_perf_stop_mode'
down_revision: Union[str, Sequence[str], None] = 'v24_test_execution_mode'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE test_scenarios ADD COLUMN IF NOT EXISTS perf_stop_mode VARCHAR(20) NOT NULL DEFAULT 'iterations';"
    ))
    op.execute(sa.text(
        "ALTER TABLE test_scenarios ADD COLUMN IF NOT EXISTS ramp_up_seconds INTEGER NOT NULL DEFAULT 0;"
    ))
    op.execute(sa.text(
        "ALTER TABLE test_scenarios ADD COLUMN IF NOT EXISTS duration_seconds INTEGER;"
    ))


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE test_scenarios DROP COLUMN IF EXISTS duration_seconds;"))
    op.execute(sa.text("ALTER TABLE test_scenarios DROP COLUMN IF EXISTS ramp_up_seconds;"))
    op.execute(sa.text("ALTER TABLE test_scenarios DROP COLUMN IF EXISTS perf_stop_mode;"))
