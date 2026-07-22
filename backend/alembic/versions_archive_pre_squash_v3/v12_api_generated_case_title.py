"""api generated case title+description: 用例标题/描述字段

AI返回的每条用例本来就带"name"(用例标题,如"批量新建-单个文件夹-基础字段")和
"description"(用例描述),但此前解析代码只把name当兜底的接口名在用,description
完全没接,导致审查页看不到标题和描述。这里补上title/description字段承接。

Revision ID: v12_api_generated_case_title
Revises: v11_api_gen_display_fields
Create Date: 2026-07-13

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v12_api_generated_case_title'
down_revision: Union[str, Sequence[str], None] = 'v11_api_gen_display_fields'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("""
        ALTER TABLE api_generated_cases
            ADD COLUMN IF NOT EXISTS title VARCHAR(255),
            ADD COLUMN IF NOT EXISTS description TEXT;
    """))


def downgrade() -> None:
    op.execute(sa.text("""
        ALTER TABLE api_generated_cases
            DROP COLUMN IF EXISTS title,
            DROP COLUMN IF EXISTS description;
    """))
