"""test_scenarios 加压测模式字段:perf_mode

原来压测只有"链路混合压测"一种模式：场景内所有被测接口打包成一个整体，
由并发 worker 反复整体执行，多个接口的流量混在一起，看不清单个接口自己
能扛多少并发/TPS。新增 perf_mode 字段区分：
- link: 链路混合压测(原有逻辑，默认值，保证历史场景行为不变)
- individual: 独立单接口依次压测(登录等前置步骤跑完后，对每个接口依次
  单独拉满并发压测)

Revision ID: v27_scenario_perf_mode
Revises: v26_ai_reports
Create Date: 2026-07-14

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v27_scenario_perf_mode'
down_revision: Union[str, Sequence[str], None] = 'v26_ai_reports'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE test_scenarios ADD COLUMN IF NOT EXISTS perf_mode VARCHAR(20) NOT NULL DEFAULT 'link';"
    ))


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE test_scenarios DROP COLUMN IF EXISTS perf_mode;"))
