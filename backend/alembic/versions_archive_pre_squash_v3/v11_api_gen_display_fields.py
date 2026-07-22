"""api generation task display fields: AI模型/提示词/来源文档名称快照

"AI生成记录"列表页需要展示AI模型、提示词、来源文档这几个字段,创建时快照落定
(而不是每次列表查询时关联查询),这样模型/提示词后续被改名或删除也不影响历史
记录的展示,和 ai_generate.py 里 AICaseGenerationRecord.model_name/prompt_name
的做法保持一致。

Revision ID: v11_api_gen_display_fields
Revises: v10_api_generation_task_progress
Create Date: 2026-07-13

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v11_api_gen_display_fields'
down_revision: Union[str, Sequence[str], None] = 'v10_api_generation_task_progress'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("""
        ALTER TABLE api_generation_tasks
            ADD COLUMN IF NOT EXISTS prompt_id VARCHAR(64),
            ADD COLUMN IF NOT EXISTS model_name VARCHAR(200),
            ADD COLUMN IF NOT EXISTS prompt_name VARCHAR(200),
            ADD COLUMN IF NOT EXISTS document_name VARCHAR(200);
    """))


def downgrade() -> None:
    op.execute(sa.text("""
        ALTER TABLE api_generation_tasks
            DROP COLUMN IF EXISTS prompt_id,
            DROP COLUMN IF EXISTS model_name,
            DROP COLUMN IF EXISTS prompt_name,
            DROP COLUMN IF EXISTS document_name;
    """))
