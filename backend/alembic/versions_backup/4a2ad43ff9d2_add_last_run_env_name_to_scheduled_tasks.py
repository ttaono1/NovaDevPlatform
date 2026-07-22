"""add last_run_env_name to scheduled_tasks

Revision ID: 4a2ad43ff9d2
Revises: da5282f9062e
Create Date: 2026-03-23 19:05:39.014206

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '4a2ad43ff9d2'
down_revision: Union[str, Sequence[str], None] = 'da5282f9062e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('scheduled_tasks', sa.Column('last_run_env_name', sa.String(length=100), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('scheduled_tasks', 'last_run_env_name')
