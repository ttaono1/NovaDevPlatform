"""project_generation_config_rules.is_public

之前"所属项目"为空(project_id IS NULL)在前端一律显示成"公共",把
"这条规则还没人认领"和"这条规则本来就该对所有项目生效"两种完全不同的
状态混在一起了。加一个 is_public 布尔列把它们分开:

- is_public=true                       -> 公共(所有项目都适用)
- is_public=false, project_id IS NULL  -> 未分配(还没人认领,需要人工归类)
- is_public=false, project_id=<uuid>   -> 归属某个具体项目

Revision ID: v17_gen_rule_is_public
Revises: v16_api_asset_case_name
Create Date: 2026-07-13

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v17_gen_rule_is_public'
down_revision: Union[str, Sequence[str], None] = 'v16_api_asset_case_name'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("""
        ALTER TABLE project_generation_config_rules
            ADD COLUMN IF NOT EXISTS is_public BOOLEAN NOT NULL DEFAULT false;
    """))


def downgrade() -> None:
    op.execute(sa.text("""
        ALTER TABLE project_generation_config_rules
            DROP COLUMN IF EXISTS is_public;
    """))
