"""api document category: 接口文档/规则文档 类别字段

"接口文档管理"里的文档现在混着两种用途:一种是真正给"AI用例生成"解析出接口列表用的
接口文档,另一种其实是项目级公共规范(错误码/响应壳/签名规则/公共请求头),这类应该走
"接口测试配置"页的AI提取,不该走这里的"解析接口列表"逻辑。这里加 doc_category 字段
区分两者,默认 api_document 保持历史文档行为不变。

Revision ID: v13_api_document_category
Revises: v12_api_generated_case_title
Create Date: 2026-07-13

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v13_api_document_category'
down_revision: Union[str, Sequence[str], None] = 'v12_api_generated_case_title'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("""
        DO $$ BEGIN
            CREATE TYPE api_document_category_kw AS ENUM ('api_document', 'common_rule');
        EXCEPTION
            WHEN duplicate_object THEN null;
        END $$;
    """))
    op.execute(sa.text("""
        ALTER TABLE api_documents
            ADD COLUMN IF NOT EXISTS doc_category api_document_category_kw NOT NULL DEFAULT 'api_document';
    """))


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE api_documents DROP COLUMN IF EXISTS doc_category;"))
    op.execute(sa.text("DROP TYPE IF EXISTS api_document_category_kw;"))
