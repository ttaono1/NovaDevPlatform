"""api_generation_tasks 加 include_public_rules

之前只能按 project_id 关联单个项目的规则(GenerationConfigRule.project_id 匹配),
标记为 is_public=true 但未被任何项目认领的公共规则从未被生成任务用到。加一个
布尔开关,允许生成任务在"项目专属规则"之外叠加"公共规则"。

Revision ID: v21_api_gen_task_public_rules
Revises: v20_api_gen_case_module
Create Date: 2026-07-14

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v21_api_gen_task_public_rules'
down_revision: Union[str, Sequence[str], None] = 'v20_api_gen_case_module'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE api_generation_tasks "
        "ADD COLUMN IF NOT EXISTS include_public_rules BOOLEAN NOT NULL DEFAULT FALSE;"
    ))


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE api_generation_tasks DROP COLUMN IF EXISTS include_public_rules;"))
