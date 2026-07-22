"""api_assets.case_name + case_type

支撑"一个接口的多条AI生成用例(正向/反向/边界/异常)都能各自采纳成独立接口资产"
之后:
- "用例名称"(case_name)区分同一个接口下的多条资产(接口名称本身保持不变,仍是
  接口本身的名字)。
- "用例类型"(case_type)把生成时的 positive/negative/boundary/exception 分类也带过来,
  用纯字符串存(不是 api_case_type_kw 那个严格枚举类型),因为手工创建的接口资产没有
  这个概念,允许为空。
"用例描述"直接复用 api_assets 表已有的 description 列,之前一直没在前端暴露,不需要新增列。

Revision ID: v16_api_asset_case_name
Revises: v15_env_auth_case_prescript
Create Date: 2026-07-13

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v16_api_asset_case_name'
down_revision: Union[str, Sequence[str], None] = 'v15_env_auth_case_prescript'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("""
        ALTER TABLE api_assets
            ADD COLUMN IF NOT EXISTS case_name VARCHAR(255),
            ADD COLUMN IF NOT EXISTS case_type VARCHAR(20);
    """))


def downgrade() -> None:
    op.execute(sa.text("""
        ALTER TABLE api_assets
            DROP COLUMN IF EXISTS case_name,
            DROP COLUMN IF EXISTS case_type;
    """))
