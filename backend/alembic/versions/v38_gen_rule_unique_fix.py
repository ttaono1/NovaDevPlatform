"""补齐 project_generation_config_rules 缺失的去重唯一约束

真实bug复盘: 全局去重靠 flatten_and_upsert_rules 里的
`ON CONFLICT (rule_type, content_hash) DO NOTHING`，这要求数据库上真的存在覆盖
这两列的唯一约束/索引，否则 Postgres 直接报错「there is no unique or exclusion
constraint matching the ON CONFLICT specification」。这个唯一索引以前只在
v9_generation_config_rules 迁移里用裸 SQL 建过（CREATE UNIQUE INDEX
ux_generation_config_rules_dedupe），从来没有同步声明回 GenerationConfigRule
模型——squash 版迁移(initial_squashed_v3)是纯按模型生成的，漏掉了这个约束，
导致全新部署一保存"接口测试配置"、AI解析出规则要落库时就报 500。

已经同步把这个约束补回模型的 __table_args__，这里再单独发一个迁移把数据库层面
补齐，两条腿走路：新装的环境（squash + 这个迁移）和已经跑在旧v9链条上的环境
（这个约束已存在，这里是 IF NOT EXISTS 空操作）都能收敛到同一个正确状态。

Revision ID: v38_gen_rule_unique_fix
Revises: 3b600e8a4d29
Create Date: 2026-07-16

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v38_gen_rule_unique_fix'
down_revision: Union[str, Sequence[str], None] = '3b600e8a4d29'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("""
        CREATE UNIQUE INDEX IF NOT EXISTS ux_generation_config_rules_dedupe
        ON project_generation_config_rules (rule_type, content_hash);
    """))


def downgrade() -> None:
    op.execute(sa.text("DROP INDEX IF EXISTS ux_generation_config_rules_dedupe;"))
