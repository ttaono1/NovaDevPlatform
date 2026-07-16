"""merged_v4_updates

Revision ID: v4_merged_updates
Revises: 8fab1f1504aa
Create Date: 2026-04-18 18:10:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'v4_merged_updates'
down_revision: Union[str, Sequence[str], None] = '8fab1f1504aa'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema and fix all missing components for Projects and Defects."""
    
    # 1. Create missing primary tables
    op.create_table('defect_severities',
        sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
        sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
        sa.Column('name', sa.String(length=50), nullable=False, comment='等级名称 (P0, P1...)'),
        sa.Column('weight', sa.Float(), nullable=False, server_default='0.0', comment='DI 计算系数'),
        sa.Column('color', sa.String(length=20), nullable=False, server_default='#1890ff', comment='显示颜色'),
        sa.Column('sort_order', sa.Integer(), nullable=False, server_default='0', comment='排序'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False, comment='创建时间'),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False, comment='更新时间'),
        sa.PrimaryKeyConstraint('id')
    )

    op.create_table('defect_notification_configs',
        sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
        sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
        sa.Column('event_type', sa.String(length=50), nullable=False, comment='事件类型: manual_notify / status_changed / defect_created'),
        sa.Column('template_content', sa.Text(), nullable=True, comment='通知模版内容'),
        sa.Column('enabled', sa.Boolean(), nullable=False, server_default='true', comment='是否启用'),
        sa.Column('extra_config', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='额外配置 (如定时时间、展示格式等)'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False, comment='创建时间'),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False, comment='更新时间'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_defect_notification_tenant_event', 'defect_notification_configs', ['tenant_id', 'event_type'], unique=True)

    # 2. Create missing secondary tables (Many-to-Many Roles)
    # Project Roles
    project_role_tables = ['project_managers', 'project_product_owners', 'project_dev_leads', 'project_test_leads']
    for table in project_role_tables:
        op.create_table(table,
            sa.Column('project_id', sa.UUID(), nullable=False),
            sa.Column('user_id', sa.UUID(), nullable=False),
            sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('project_id', 'user_id')
        )

    # Defect Roles
    defect_role_tables = ['defect_project_managers', 'defect_product_managers', 'defect_assignees', 'defect_testers', 'defect_developers']
    for table in defect_role_tables:
        op.create_table(table,
            sa.Column('defect_id', sa.UUID(), nullable=False),
            sa.Column('user_id', sa.UUID(), nullable=False),
            sa.ForeignKeyConstraint(['defect_id'], ['defects.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('defect_id', 'user_id')
        )

    # 3. Add missing columns to existing tables
    op.add_column('defect_states', sa.Column('weight', sa.Float(), nullable=False, server_default='0.0', comment='DI 权重系数 (deprecated)'))
    op.add_column('defect_states', sa.Column('include_in_di', sa.Boolean(), nullable=False, server_default='true', comment='是否纳入 DI 统计'))
    op.add_column('defect_states', sa.Column('responsible_role', sa.String(length=50), nullable=True, comment='当前责任人对应角色'))
    op.add_column('defect_states', sa.Column('is_unsolved', sa.Boolean(), nullable=False, server_default='false', comment='是否属于活跃/未解决状态'))
    op.add_column('defect_field_configs', sa.Column('is_filterable', sa.Boolean(), nullable=False, server_default='false', comment='是否支持高级筛选'))

    # 4. Alter existing columns from V3
    op.alter_column('defects', 'defect_num',
               existing_type=sa.VARCHAR(length=50),
               comment='业务缺陷编号 (DTS202604110001)',
               existing_nullable=True)
    op.alter_column('defects', 'severity',
               existing_type=sa.VARCHAR(length=20),
               comment='严重级别（对应 DefectSeverity 名称）',
               existing_comment='严重级别: critical/major/minor/trivial',
               existing_nullable=False)
    
    # 5. Safe Column Drops (Postgres-safe via IF EXISTS)
    def drop_column_safe(table, column):
        op.execute(sa.text(f'ALTER TABLE {table} DROP COLUMN IF EXISTS {column}'))

    cols_to_drop_defects = ['project_manager', 'product_manager', 'project_manager_id', 'product_manager_id']
    for col in cols_to_drop_defects:
        drop_column_safe('defects', col)
        
    cols_to_drop_projects = [
        'project_manager_id', 'project_manager', 'dev_lead_id', 'product_owner_id',
        'test_lead', 'dev_lead', 'product_owner', 'test_lead_id'
    ]
    for col in cols_to_drop_projects:
        drop_column_safe('projects', col)

    # 6. Create User Preferences Table
    op.create_table('user_defect_preferences',
        sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
        sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
        sa.Column('user_id', sa.UUID(), nullable=False),
        sa.Column('todo_reminder_enabled', sa.Boolean(), nullable=False, comment='是否开启每日待办汇总提醒'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_user_defect_pref_tenant_user', 'user_defect_preferences', ['tenant_id', 'user_id'], unique=True)
    op.create_index(op.f('ix_user_defect_preferences_user_id'), 'user_defect_preferences', ['user_id'], unique=False)

    # 7. Project Fields
    op.add_column('projects', sa.Column('priority', sa.String(length=10), nullable=False, server_default='P2', comment='项目优先级 (P0-P3)'))
    op.add_column('projects', sa.Column('product_module', sa.String(length=100), nullable=True, comment='所属产品模块'))
    op.add_column('projects', sa.Column('product_category', sa.String(length=100), nullable=True, comment='产品分类'))
    op.add_column('projects', sa.Column('related_requirements', sa.Text(), nullable=True, comment='相关需求'))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('projects', 'related_requirements')
    op.drop_column('projects', 'product_category')
    op.drop_column('projects', 'product_module')
    op.drop_column('projects', 'priority')
    
    op.drop_table('user_defect_preferences')
    
    op.drop_column('defect_field_configs', 'is_filterable')
    op.drop_column('defect_states', 'is_unsolved')
    op.drop_column('defect_states', 'responsible_role')
    op.drop_column('defect_states', 'include_in_di')
    op.drop_column('defect_states', 'weight')
    
    defect_role_tables = ['defect_project_managers', 'defect_product_managers', 'defect_assignees', 'defect_testers', 'defect_developers']
    for table in defect_role_tables:
        op.drop_table(table)
        
    project_role_tables = ['project_managers', 'project_product_owners', 'project_dev_leads', 'project_test_leads']
    for table in project_role_tables:
        op.drop_table(table)

    op.drop_table('defect_notification_configs')
    op.drop_table('defect_severities')
