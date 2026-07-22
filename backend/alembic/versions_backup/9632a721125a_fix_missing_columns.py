"""fix_missing_columns

Revision ID: 9632a721125a
Revises: 7c7f02dd15de
Create Date: 2026-03-14 17:10:01.536595

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9632a721125a'
down_revision: Union[str, Sequence[str], None] = '7c7f02dd15de'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Redundant: all changes in this migration are already present in the initial squashed migration 7c7f02dd15de
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
