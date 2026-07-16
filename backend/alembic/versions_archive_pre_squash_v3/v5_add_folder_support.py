"""add folder support to requirement documents

Revision ID: v5_add_folder_support
Revises: v4_merged_updates
Create Date: 2026-05-19 21:15:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'v5_add_folder_support'
down_revision: Union[str, Sequence[str], None] = 'v4_merged_updates'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 增加 requirement_documents 表字段，支持文件夹层级
    op.execute(sa.text("ALTER TABLE requirement_documents ADD COLUMN IF NOT EXISTS is_folder BOOLEAN NOT NULL DEFAULT FALSE;"))
    op.execute(sa.text("ALTER TABLE requirement_documents ADD COLUMN IF NOT EXISTS parent_id UUID REFERENCES requirement_documents(id) ON DELETE CASCADE;"))
    op.execute(sa.text("ALTER TABLE requirement_documents ADD COLUMN IF NOT EXISTS sort_order INTEGER NOT NULL DEFAULT 0;"))


def downgrade() -> None:
    # 移除字段
    op.execute(sa.text("ALTER TABLE requirement_documents DROP COLUMN IF EXISTS sort_order;"))
    op.execute(sa.text("ALTER TABLE requirement_documents DROP COLUMN IF EXISTS parent_id;"))
    op.execute(sa.text("ALTER TABLE requirement_documents DROP COLUMN IF EXISTS is_folder;"))
