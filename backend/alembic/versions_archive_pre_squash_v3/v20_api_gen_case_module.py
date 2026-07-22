"""api_generated_cases.module

AI用例生成时,来源接口(文档解析出来的)本来就带着"所属模块"这个分类信息
(如"个人中心模块"),之前生成用例时这个字段被丢掉了,采纳成接口资产后也
没法归到对应的模块目录里,还得手动整理。这里把它带过来落库,采纳时按
名称匹配/新建对应的 ApiModule,直接归类。

Revision ID: v20_api_gen_case_module
Revises: v19_api_doc_parsing_async
Create Date: 2026-07-13

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v20_api_gen_case_module'
down_revision: Union[str, Sequence[str], None] = 'v19_api_doc_parsing_async'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("""
        ALTER TABLE api_generated_cases
            ADD COLUMN IF NOT EXISTS module VARCHAR(100);
    """))


def downgrade() -> None:
    op.execute(sa.text("""
        ALTER TABLE api_generated_cases
            DROP COLUMN IF EXISTS module;
    """))
