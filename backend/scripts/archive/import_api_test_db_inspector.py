"""
导入 api-test 的业务数据库探查器配置(db_inspector.yaml)到 sys_db_inspectors 表

host/白名单/黑名单/查询限制这些是真实配置,直接导入。
db_password 源文件是 ${DB_INSPECTOR_PASSWORD} 环境变量引用,没有真实密钥可迁移,
留空,需要用户在配置维护页面手动填入(填入时前端/接口要调用 encrypt_secret 加密后存)。

project_id 留空(松散关联),因为 db_inspector.yaml 里这份配置是"多库共用同一个host/账号",
不是按项目区分的,导入时无法(也不需要)映射到某个具体AI-TestOps项目。
"""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.models.api_test_integration_config import SysDbInspector
from app.models import *  # noqa: F401,F403

CONFIG = {
    "host": "39.108.232.22",
    "port": 3306,
    "db_user": "readonly_user",
    "db_password": "",  # 源文件是 ${DB_INSPECTOR_PASSWORD} 环境变量引用,没有真实值可迁移,需手动填入并加密
    "charset": "utf8mb4",
    "connect_timeout": 5,
    "read_timeout": 5,
    "database_whitelist": [
        "ug_account", "ug_admin", "ug_sys", "ug_community", "ug_print3d", "ug_paint", "ug_app", "ug_note",
    ],
    "table_blacklist": ["ug_account.app_secret"],
    "field_blacklist_patterns": [
        "password", "passwd", "pwd", "secret", "_token", "access_token",
        "refresh_token", "private_key", "id_card", "id_number",
    ],
    "query_default_limit": 10,
    "query_max_limit": 100,
    "enum_distinct_limit": 20,
    "enum_distinct_min_count": 1,
    "schema_ttl_seconds": 3600,
    "enum_sample_ttl_seconds": 600,
    "host_blacklist_keywords": ["prod", "production", "master"],
    "audit_enabled": True,
    "audit_log_query_results": False,
}


async def import_db_inspector():
    engine = create_async_engine(settings.database_url, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        result = await session.execute(
            select(SysDbInspector).where(SysDbInspector.host == CONFIG["host"], SysDbInspector.db_user == CONFIG["db_user"])
        )
        existing = result.scalars().first()

        if existing:
            print(f"⚠️  已存在同host+账号的配置({existing.id}),跳过,不覆盖(避免覆盖用户已手填的密码)")
        else:
            session.add(SysDbInspector(**CONFIG))
            await session.commit()
            print(f"✅ 已创建 DB探查器配置: {CONFIG['host']}")
            print("⚠️  db_password 为空,请到「接口测试配置」页面手动填入真实密码后再使用")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(import_db_inspector())
