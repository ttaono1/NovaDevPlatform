"""prompt_templates 加 category 字段,支持提示词分类管理

之前"哪个模块能选哪些提示词"完全靠前端各处硬编码的 type 白名单数组(比如
AiParseFallbackModal.vue 的 promptTypes prop),提示词管理页面(PromptConfig.vue)的
类型下拉框也写死只有 generate/review/ui_automation 三个选项,导致 self_healing_diagnose
等7种接口测试相关的type在管理页面里完全没法创建/查看归属。这里先加 category 字段,
用于管理页面按分类浏览/筛选,不改动任何现有 type 字段的语义或前端按 type 过滤的运行时逻辑
(那部分逻辑不动,避免影响现有AI生成效果)。

Revision ID: v32_prompt_category
Revises: v9_generation_config_rules
Create Date: 2026-07-15

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v32_prompt_category'
down_revision: Union[str, Sequence[str], None] = 'v31_self_healing_merged_steps'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE prompt_templates ADD COLUMN IF NOT EXISTS category VARCHAR(50);"
    ))


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE prompt_templates DROP COLUMN IF EXISTS category;"))
