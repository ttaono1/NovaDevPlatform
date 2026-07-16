"""api_documents 解析改异步: status加PARSING + error_message列

接口文档"解析"/"AI兜底解析"之前是同步的,前端一直转圈等HTTP响应
(AI兜底那条能到5分钟),期间整个列表都锁死。现在改成后台任务:
接口立即返回,文档状态先置为 PARSING,后台跑完再落 PARSED/FAILED,
error_message 落库(之前只在响应体里传一次,刷新页面就没了)。

Revision ID: v19_api_doc_parsing_async
Revises: v18_api_gen_task_partial
Create Date: 2026-07-13

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v19_api_doc_parsing_async'
down_revision: Union[str, Sequence[str], None] = 'v18_api_gen_task_partial'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 同 v18 的问题：api_documents 表建表时 status 列同样是普通 VARCHAR（见
    # v7_api_generation_closed_loop.py），没有任何迁移真正 CREATE TYPE 过
    # api_document_status_kw，这里的 ALTER TYPE 在全新空库上会直接报错。
    # 对已经在跑的环境无影响（这一列同样一直是 varchar，不会被这段新加的 DO 块影响）。
    op.execute(sa.text("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'api_document_status_kw') THEN
                CREATE TYPE api_document_status_kw AS ENUM ('pending', 'parsed', 'failed');
            END IF;
        END$$;
    """))
    op.execute(sa.text("ALTER TYPE api_document_status_kw ADD VALUE IF NOT EXISTS 'PARSING';"))
    op.execute(sa.text("""
        ALTER TABLE api_documents
            ADD COLUMN IF NOT EXISTS error_message TEXT;
    """))


def downgrade() -> None:
    op.execute(sa.text("""
        ALTER TABLE api_documents
            DROP COLUMN IF EXISTS error_message;
    """))
    # Postgres 不支持直接删除枚举值,降级不处理这一步
