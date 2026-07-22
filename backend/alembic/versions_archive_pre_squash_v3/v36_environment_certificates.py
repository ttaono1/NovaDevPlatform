"""新建 environment_certificates 表，支撑「接口测试 → 环境变量」页面的证书变量管理。

一个环境下可以配置多个命名的证书变量（variable_key），每个证书变量下可以挂多个
证书文件，其中一个标记为默认。给「专项测试」的 E2EE 功能用——证书里存的是服务端
公钥证书（X.509），是公开信息，明文存储没有敏感性问题。

Revision ID: v36_environment_certificates
Revises: v35_specialized_test_runs
Create Date: 2026-07-15

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v36_environment_certificates'
down_revision: Union[str, Sequence[str], None] = 'v35_specialized_test_runs'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS environment_certificates (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            is_deleted BOOLEAN NOT NULL DEFAULT false,
            deleted_at TIMESTAMP WITH TIME ZONE,
            environment_id UUID NOT NULL REFERENCES environments(id) ON DELETE CASCADE,
            variable_key VARCHAR(255) NOT NULL,
            filename VARCHAR(255) NOT NULL,
            content TEXT NOT NULL,
            is_default BOOLEAN NOT NULL DEFAULT false
        );
    """))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_environment_certificates_environment_id "
        "ON environment_certificates (environment_id);"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_environment_certificates_variable_key "
        "ON environment_certificates (variable_key);"
    ))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS environment_certificates;"))
