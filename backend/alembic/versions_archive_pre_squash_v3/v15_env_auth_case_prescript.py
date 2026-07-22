"""environments.auth_config + api_generated_cases.pre_script

支撑两个功能:
1. 环境变量模块的"认证配置"(登录请求+token提取规则),用于调试/执行前
   一键生成token 并回写到该环境的变量里。
2. AI生成记录页面的"批量注入前置脚本",用于往生成用例里写入
   计算时间戳/nonce/签名之类的 Python 前置脚本,采纳时随 config 一起
   写入 ApiAsset,ApiAsset 同步到 TestStep 的逻辑本来就已经支持
   pre_script/post_script 字段(见 api_asset.py 的 sync_asset_to_steps)。

Revision ID: v15_env_auth_case_prescript
Revises: v14_fix_doc_category_enum
Create Date: 2026-07-13

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v15_env_auth_case_prescript'
down_revision: Union[str, Sequence[str], None] = 'v14_fix_doc_category_enum'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("""
        ALTER TABLE environments
            ADD COLUMN IF NOT EXISTS auth_config JSONB;
    """))
    op.execute(sa.text("""
        ALTER TABLE api_generated_cases
            ADD COLUMN IF NOT EXISTS pre_script TEXT;
    """))


def downgrade() -> None:
    op.execute(sa.text("""
        ALTER TABLE api_generated_cases
            DROP COLUMN IF EXISTS pre_script;
    """))
    op.execute(sa.text("""
        ALTER TABLE environments
            DROP COLUMN IF EXISTS auth_config;
    """))
