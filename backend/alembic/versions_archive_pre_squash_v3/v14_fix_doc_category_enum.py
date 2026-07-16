"""fix doc_category enum labels: 改成大写,对齐本表其它枚举的既有约定

v13 建 api_document_category_kw 时用了小写label('api_document'/'common_rule'),
但 ApiDocument 表里其它枚举(file_type/source_type/status)在Postgres里存的都是
大写label(对应Python枚举的成员名而不是值,比如 ApiDocumentStatus.PENDING 存的是
'PENDING' 不是 'pending')。SQLAlchemy默认按成员名绑定,导致v13插入'COMMON_RULE'
时因为Postgres枚举类型里只有小写label而报错。这里改成大写,和同表其它枚举保持一致。

Revision ID: v14_fix_doc_category_enum
Revises: v13_api_document_category
Create Date: 2026-07-13

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v14_fix_doc_category_enum'
down_revision: Union[str, Sequence[str], None] = 'v13_api_document_category'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("ALTER TYPE api_document_category_kw RENAME VALUE 'api_document' TO 'API_DOCUMENT';"))
    op.execute(sa.text("ALTER TYPE api_document_category_kw RENAME VALUE 'common_rule' TO 'COMMON_RULE';"))
    op.execute(sa.text("ALTER TABLE api_documents ALTER COLUMN doc_category SET DEFAULT 'API_DOCUMENT';"))


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE api_documents ALTER COLUMN doc_category SET DEFAULT 'api_document';"))
    op.execute(sa.text("ALTER TYPE api_document_category_kw RENAME VALUE 'COMMON_RULE' TO 'common_rule';"))
    op.execute(sa.text("ALTER TYPE api_document_category_kw RENAME VALUE 'API_DOCUMENT' TO 'api_document';"))
