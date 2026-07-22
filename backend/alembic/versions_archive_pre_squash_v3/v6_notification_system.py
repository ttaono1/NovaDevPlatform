"""add in-app notification system

Revision ID: v6_notification_system
Revises: v5_add_folder_support
Create Date: 2026-06-04

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'v6_notification_system'
down_revision: Union[str, Sequence[str], None] = 'v5_add_folder_support'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ========== 1. 站内通知表 ==========
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS in_app_notifications (
            id UUID NOT NULL DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            recipient_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            sender_id UUID REFERENCES users(id) ON DELETE SET NULL,
            source VARCHAR(50) NOT NULL,
            type VARCHAR(50) NOT NULL,
            title VARCHAR(200) NOT NULL,
            content TEXT NOT NULL,
            is_read BOOLEAN NOT NULL DEFAULT FALSE,
            link_type VARCHAR(50),
            link_id VARCHAR(100),
            extra_data JSONB,
            PRIMARY KEY (id)
        );
    """))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_notif_recipient_read ON in_app_notifications (recipient_id, is_read);"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_notif_recipient_created ON in_app_notifications (recipient_id, created_at);"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_notif_source_type ON in_app_notifications (source, type);"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_notif_tenant ON in_app_notifications (tenant_id);"
    ))

    # ========== 2. 用户通知偏好表 ==========
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS user_notification_settings (
            id UUID NOT NULL DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            preferences JSONB NOT NULL DEFAULT '{}',
            PRIMARY KEY (id)
        );
    """))
    op.execute(sa.text(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_user_notif_setting_tenant_user "
        "ON user_notification_settings (tenant_id, user_id);"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_user_notif_setting_user_id "
        "ON user_notification_settings (user_id);"
    ))



def downgrade() -> None:
    # 按依赖顺序删除
    op.drop_index('ix_user_notif_setting_user_id', table_name='user_notification_settings')
    op.drop_index('ix_user_notif_setting_tenant_user', table_name='user_notification_settings')
    op.drop_table('user_notification_settings')

    op.drop_index('ix_notif_tenant', table_name='in_app_notifications')
    op.drop_index('ix_notif_source_type', table_name='in_app_notifications')
    op.drop_index('ix_notif_recipient_created', table_name='in_app_notifications')
    op.drop_index('ix_notif_recipient_read', table_name='in_app_notifications')
    op.drop_table('in_app_notifications')
