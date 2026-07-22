"""api_generation_tasks 加 concurrency(按任务可配置并发数)

之前接口用例生成的并发度只能靠 ai_settings.api_generation_concurrency 这个全局
环境变量设置,所有任务共用同一个值。加一列让用户在发起任务时按需选择(1-5,默认3),
不同模型/供应商的限流承受能力不同,交给用户自己判断更合适。

Revision ID: v22_api_gen_task_concurrency
Revises: v21_api_gen_task_public_rules
Create Date: 2026-07-14

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v22_api_gen_task_concurrency'
down_revision: Union[str, Sequence[str], None] = 'v21_api_gen_task_public_rules'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE api_generation_tasks "
        "ADD COLUMN IF NOT EXISTS concurrency INTEGER NOT NULL DEFAULT 3;"
    ))
    op.execute(sa.text(
        "ALTER TABLE api_generation_tasks "
        "ADD CONSTRAINT ck_api_generation_tasks_concurrency_range "
        "CHECK (concurrency BETWEEN 1 AND 5);"
    ))


def downgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE api_generation_tasks DROP CONSTRAINT IF EXISTS ck_api_generation_tasks_concurrency_range;"
    ))
    op.execute(sa.text("ALTER TABLE api_generation_tasks DROP COLUMN IF EXISTS concurrency;"))
