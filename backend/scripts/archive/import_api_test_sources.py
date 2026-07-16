"""
导入 api-test 的飞书文档批量导入源配置(import_sources.yaml)到 sys_import_sources 表

**诚实说明**:源文件里三条记录的 file_token 全部是空字符串(""),这是一份"待填模板",
不是真实数据——用户还没有实际配置过这几个飞书文档源。导入这份数据的价值只是把
"项目A/项目B/项目C 分别要接一份yaml/md/docx格式的飞书文档"这个**意图**留痕,
具体的 file_token 和真实项目归属都需要用户在配置维护页面手动补全,不是脚本能自动解决的。
"""

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy import select

from app.core.config import settings
from app.models.api_test_integration_config import SysImportSource
from app.models import *  # noqa: F401,F403

SOURCES = [
    {"source_project_label": "项目A", "file_token": "", "file_type": "yaml", "name": "AsyncAPI/OpenAPI YAML文档"},
    {"source_project_label": "项目B", "file_token": "", "file_type": "md", "name": "Markdown接口文档"},
    {"source_project_label": "项目C", "file_token": "", "file_type": "docx", "name": "Word接口文档"},
]


async def import_sources():
    engine = create_async_engine(settings.database_url, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        for src in SOURCES:
            result = await session.execute(
                select(SysImportSource).where(SysImportSource.source_project_label == src["source_project_label"])
            )
            if result.scalars().first():
                print(f"⚠️  跳过(已存在): {src['source_project_label']}")
                continue
            session.add(SysImportSource(**src))
            print(f"✅ 新建占位记录: {src['source_project_label']} ({src['file_type']})")

        await session.commit()

    await engine.dispose()
    print("🎉 导入源占位记录已创建,file_token 均为空,需用户手动补全飞书文件token和真实项目归属")


if __name__ == "__main__":
    asyncio.run(import_sources())
