"""api generation task progress: 逐接口生成进度存储

"接口用例生成"改成逐接口单独发起AI请求(减少token压力和超时风险),需要一个
字段记录每个接口当前处于 pending/parsing/generating/completed/failed 哪个阶段,
供前端轮询展示"N/M 当前接口 当前阶段"这种实时进度。

Revision ID: v10_api_generation_task_progress
Revises: v9_generation_config_rules
Create Date: 2026-07-13

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v10_api_generation_task_progress'
down_revision: Union[str, Sequence[str], None] = 'v9_generation_config_rules'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE api_generation_tasks ADD COLUMN IF NOT EXISTS progress JSONB;"
    ))


def downgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE api_generation_tasks DROP COLUMN IF EXISTS progress;"
    ))
