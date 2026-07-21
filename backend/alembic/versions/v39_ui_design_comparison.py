"""Figma 设计稿采集 + UI 比对测试：新增 7 张表

对应模型 app/models/ui_design_comparison.py，方案见
需求文档/Figma设计稿UI比对测试_实施方案.md。挂在「UI 自动化测试」模块下的子功能，
一期(DOM精确比对模式)+二期(App视觉比对模式)一次性建表。

Revision ID: v39_ui_design_comparison
Revises: v38_gen_rule_unique_fix
Create Date: 2026-07-17

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'v39_ui_design_comparison'
down_revision: Union[str, Sequence[str], None] = 'v38_gen_rule_unique_fix'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'ui_figma_configs',
        sa.Column('encrypted_token', sa.Text(), nullable=True, comment='加密后的 Figma Personal Access Token'),
        sa.Column('status', sa.String(length=20), nullable=False, comment='连通性状态: unknown/connected/invalid'),
        sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
        sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
        sa.PrimaryKeyConstraint('id'),
    )

    op.create_table(
        'ui_design_sources',
        sa.Column('name', sa.String(length=200), nullable=False, comment='用户自定义名称'),
        sa.Column('figma_file_key', sa.String(length=100), nullable=False, comment='Figma file_key'),
        sa.Column('figma_file_url', sa.Text(), nullable=False, comment='原始链接'),
        sa.Column('project_id', sa.UUID(), nullable=True, comment='关联的平台项目'),
        sa.Column('last_synced_at', sa.String(length=50), nullable=True, comment='上次同步时间(ISO 8601)'),
        sa.Column('sync_status', sa.String(length=20), nullable=False, comment='pending/syncing/synced/error'),
        sa.Column('sync_error', sa.Text(), nullable=True, comment='同步失败原因'),
        sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
        sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
        sa.Column('created_by_id', sa.UUID(), nullable=True, comment='创建人 ID'),
        sa.Column('updated_by_id', sa.UUID(), nullable=True, comment='更新人 ID'),
        sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['updated_by_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_ui_design_sources_figma_file_key'), 'ui_design_sources', ['figma_file_key'], unique=False)
    op.create_index(op.f('ix_ui_design_sources_project_id'), 'ui_design_sources', ['project_id'], unique=False)

    op.create_table(
        'ui_design_frames',
        sa.Column('source_id', sa.UUID(), nullable=False),
        sa.Column('figma_node_id', sa.String(length=100), nullable=False, comment='Figma 内的 node id'),
        sa.Column('frame_name', sa.String(length=200), nullable=False, comment='画板名称'),
        sa.Column('version', sa.Integer(), nullable=False, comment='版本号,每次重新同步+1'),
        sa.Column('is_latest', sa.Boolean(), nullable=False, comment='是否为该frame最新版本'),
        sa.Column('design_width', sa.Float(), nullable=False, comment='设计宽度(pt)'),
        sa.Column('design_height', sa.Float(), nullable=False, comment='设计高度(pt)'),
        sa.Column('reference_image_path', sa.String(length=500), nullable=True, comment='导出的高清参考图本地存储路径'),
        sa.Column('layer_tree', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='精简后的递归图层树'),
        sa.Column('theme_group_key', sa.String(length=200), nullable=True, comment='主题分组标识'),
        sa.Column('theme_label', sa.String(length=50), nullable=True, comment='主题展示名'),
        sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
        sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
        sa.ForeignKeyConstraint(['source_id'], ['ui_design_sources.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_ui_design_frames_source_id'), 'ui_design_frames', ['source_id'], unique=False)
    op.create_index(op.f('ix_ui_design_frames_theme_group_key'), 'ui_design_frames', ['theme_group_key'], unique=False)

    op.create_table(
        'ui_comparison_profiles',
        sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目,为空=公共模板'),
        sa.Column('name', sa.String(length=100), nullable=False, comment='模板名称'),
        sa.Column('is_default', sa.Boolean(), nullable=False),
        sa.Column('rules', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='各测试点容差阈值配置'),
        sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
        sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_ui_comparison_profiles_project_id'), 'ui_comparison_profiles', ['project_id'], unique=False)

    op.create_table(
        'ui_comparison_tests',
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('design_frame_id', sa.UUID(), nullable=False),
        sa.Column('frame_version_locked', sa.Boolean(), nullable=False, comment='是否锁定版本,否则跟随最新'),
        sa.Column('source_type', sa.String(length=20), nullable=False, comment='ui_scenario/manual_upload'),
        sa.Column('ui_scenario_id', sa.UUID(), nullable=True),
        sa.Column('profile_id', sa.UUID(), nullable=False),
        sa.Column('scale_mode', sa.String(length=10), nullable=False, comment='auto/manual'),
        sa.Column('scale_value', sa.Float(), nullable=True, comment='手动模式下的缩放倍数'),
        sa.Column('design_region', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='设计稿框选局部区域'),
        sa.Column('actual_region', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='截图框选局部区域'),
        sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
        sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
        sa.Column('created_by_id', sa.UUID(), nullable=True, comment='创建人 ID'),
        sa.Column('updated_by_id', sa.UUID(), nullable=True, comment='更新人 ID'),
        sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['updated_by_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['design_frame_id'], ['ui_design_frames.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['ui_scenario_id'], ['test_scenarios.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['profile_id'], ['ui_comparison_profiles.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_ui_comparison_tests_design_frame_id'), 'ui_comparison_tests', ['design_frame_id'], unique=False)

    op.create_table(
        'ui_comparison_executions',
        sa.Column('test_id', sa.UUID(), nullable=True, comment='一次性比对(未保存为测试)此字段为空'),
        sa.Column('design_frame_id', sa.UUID(), nullable=False, comment='冗余记录本次实际用的frame'),
        sa.Column('status', sa.String(length=20), nullable=False, comment='pending/running/passed/warning/failed/error'),
        sa.Column('comparison_mode', sa.String(length=10), nullable=False, comment='dom / visual'),
        sa.Column('actual_screenshot_path', sa.String(length=500), nullable=True),
        sa.Column('actual_dom_snapshot', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='模式A下采集的实际DOM元素树'),
        sa.Column('design_region', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('actual_region', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('overall_similarity', sa.Float(), nullable=True, comment='SSIM等整体相似度,0-100'),
        sa.Column('summary', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='{total,passed,warning,failed}'),
        sa.Column('ai_analysis', sa.Text(), nullable=True, comment='三期功能预留字段'),
        sa.Column('trigger_type', sa.String(length=20), nullable=False, comment='manual/scheduled'),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('duration_ms', sa.Integer(), nullable=True),
        sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
        sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
        sa.ForeignKeyConstraint(['test_id'], ['ui_comparison_tests.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['design_frame_id'], ['ui_design_frames.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_ui_comparison_executions_test_id'), 'ui_comparison_executions', ['test_id'], unique=False)

    op.create_table(
        'ui_comparison_points',
        sa.Column('execution_id', sa.UUID(), nullable=False),
        sa.Column('design_layer_id', sa.String(length=100), nullable=True, comment='对应Figma图层node_id'),
        sa.Column('design_layer_name', sa.String(length=200), nullable=True),
        sa.Column('point_type', sa.String(length=20), nullable=False, comment='position/size/font_size/text/color/spacing/overall/font_style'),
        sa.Column('expected_value', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('actual_value', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('diff_value', sa.Float(), nullable=True, comment='差值或相似度'),
        sa.Column('is_estimated', sa.Boolean(), nullable=False, comment='视觉模式下的估算值标记'),
        sa.Column('verdict', sa.String(length=10), nullable=False, comment='passed/warning/failed'),
        sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
        sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
        sa.ForeignKeyConstraint(['execution_id'], ['ui_comparison_executions.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_ui_comparison_points_execution_id'), 'ui_comparison_points', ['execution_id'], unique=False)


def downgrade() -> None:
    op.drop_table('ui_comparison_points')
    op.drop_table('ui_comparison_executions')
    op.drop_table('ui_comparison_tests')
    op.drop_table('ui_comparison_profiles')
    op.drop_table('ui_design_frames')
    op.drop_table('ui_design_sources')
    op.drop_table('ui_figma_configs')
