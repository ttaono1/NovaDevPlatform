"""补齐迁移历史缺口: 缺失的表/字段/索引

真实bug复盘: 为了验证"全新空库能不能只靠 alembic upgrade head 跑通部署"，
拿一个真正全新的空库跑了一遍完整迁移链条，再用 alembic revision --autogenerate
跟当前 SQLAlchemy 模型定义做了一次逐字段比对。除了 v18/v19 那两个枚举类型缺失
(已在那两个文件里单独修)，还发现这些结构性差异，本迁移只处理其中"确定安全、
不涉及现有数据类型转换"的部分：

- user_defect_views 表整个从没被任何迁移创建过（缺陷"自定义视图"功能用的表，
  全新部署跑完 alembic upgrade head 后这张表会不存在，相关接口直接 500）。
- user_defect_preferences.custom_views_config 字段缺失，同一个功能用的。
- 一批 CREATE TABLE 用手写裸 SQL 建表时漏加的索引（模型里都声明了 index=True，
  但那些迁移用 op.execute(裸SQL) 建表，没有一起补 CREATE INDEX），不影响功能，
  只影响这些表数据量大了以后的查询性能，顺手补上。
- defects.developer_id/assignee_id/tester_id 三个废弃列——现在 172.16.14.121
  这台线上库上这三列已经不存在了(之前人工/repair_schema.py清理过)，这里补上
  对应的 DROP COLUMN IF EXISTS，让"全新装的库"和"线上已经跑了很久的库"最终
  结构一致，不会因为都没人管这三列而在两条环境上一直有差异。

**没有包含的部分**（有意跳过，不在这次修复范围内）：
- api_documents.status / api_generation_tasks.status / api_generated_cases.status
  等几个"模型定义是原生 Postgres 枚举、但实际列一直是 varchar"的类型不一致——
  现在线上这几列全部都是 varchar 在稳定跑，Python 侧用的是 str 混入的枚举类型，
  兼容良好；把已有数据的列做类型转换是单独一件更大、更有风险的事（要保证列上
  每一个已有值都能对上目标枚举的成员），不属于"让全新部署跑通"这个目标，等
  需要的时候再单独评估处理。
- 一大批 column comment 差异（纯文档性质的 COMMENT ON COLUMN，不影响任何行为），
  跟本次目标无关，没有纳入。

Revision ID: v37_migration_gap_fixes
Revises: v36_environment_certificates
Create Date: 2026-07-16

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'v37_migration_gap_fixes'
down_revision: Union[str, Sequence[str], None] = 'v36_environment_certificates'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'user_defect_views',
        sa.Column('user_id', sa.UUID(), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False, comment='视图名称'),
        sa.Column('filter_query', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='筛选条件 JSON'),
        sa.Column('is_public', sa.Boolean(), nullable=False, comment='是否为公共视图'),
        sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
        sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        if_not_exists=True,
    )
    op.create_index('ix_user_defect_view_tenant_user_name', 'user_defect_views', ['tenant_id', 'user_id', 'name'], unique=True, if_not_exists=True)
    op.create_index(op.f('ix_user_defect_views_user_id'), 'user_defect_views', ['user_id'], unique=False, if_not_exists=True)

    op.add_column('user_defect_preferences', sa.Column('custom_views_config', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='自定义视图排序与文件夹配置'))

    op.execute(sa.text('ALTER TABLE defects DROP COLUMN IF EXISTS developer_id;'))
    op.execute(sa.text('ALTER TABLE defects DROP COLUMN IF EXISTS assignee_id;'))
    op.execute(sa.text('ALTER TABLE defects DROP COLUMN IF EXISTS tester_id;'))

    op.create_index(op.f('ix_in_app_notifications_recipient_id'), 'in_app_notifications', ['recipient_id'], unique=False, if_not_exists=True)
    op.create_index(op.f('ix_in_app_notifications_source'), 'in_app_notifications', ['source'], unique=False, if_not_exists=True)
    op.create_index(op.f('ix_in_app_notifications_type'), 'in_app_notifications', ['type'], unique=False, if_not_exists=True)
    op.create_index(op.f('ix_project_generation_config_rules_project_id'), 'project_generation_config_rules', ['project_id'], unique=False, if_not_exists=True)
    op.create_index(op.f('ix_project_generation_config_rules_rule_type'), 'project_generation_config_rules', ['rule_type'], unique=False, if_not_exists=True)
    op.create_index(op.f('ix_requirement_documents_parent_id'), 'requirement_documents', ['parent_id'], unique=False, if_not_exists=True)
    op.create_index(op.f('ix_user_notification_settings_user_id'), 'user_notification_settings', ['user_id'], unique=False, if_not_exists=True)


def downgrade() -> None:
    # 只处理"新增缺失结构"，不做反向操作（defects 那三列已经是历史废弃列，
    # 降级不应该重新造出来；索引/表/字段降级到旧版本收益也不大）——参考
    # v18/v19 同样的处理方式。
    pass
