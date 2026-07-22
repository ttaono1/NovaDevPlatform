"""
导入 api-test 的飞书集成配置(settings.yaml 的 feishu 部分)到 feishu_integration_configs 表

**重要提醒,不是空话**:bot_webhook 和 bitable_web_url 这两个字段在源文件里是**真实的活凭证**,
不是 ${VAR} 占位符——bot_webhook 是能直接对飞书群机器人推送消息的真实Webhook地址,
泄露后任何人都能拿它发垃圾消息到这个群。其余字段(bot_secret/app_id/app_secret/
bitable_app_token/bitable_table_id/doc_folder_token)才是 ${VAR} 环境变量引用,没有真实值。

本脚本对 bot_webhook 做加密存储(即便它不是传统意义的密码,泄露后果也是真实的),
其余占位符字段留空,需要用户手动填入。**导入前请确认这个webhook是否还在使用,
如果这份配置已经过期/需要轮换,不建议直接导入旧值,应该让用户重新生成一个新的webhook。**
"""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.security import encrypt_secret
from app.models.api_test_integration_config import FeishuIntegrationConfig
from app.models import *  # noqa: F401,F403

# ⚠️ bot_webhook 是源文件里的真实值,不是占位符,已加密存储;导入前请确认该webhook仍然有效
REAL_BOT_WEBHOOK = "https://open.feishu.cn/open-apis/bot/v2/hook/376d46a8-a633-40ad-b688-cc930e2c0032"
REAL_BITABLE_WEB_URL = "https://v1uw36mubro.feishu.cn/wiki/PKJowhrZxiRgdwksWVYcm7ZlnJF"


async def import_feishu_config():
    engine = create_async_engine(settings.database_url, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        result = await session.execute(select(FeishuIntegrationConfig).limit(1))
        existing = result.scalars().first()

        if existing:
            print(f"⚠️  已存在飞书集成配置({existing.id}),跳过,不覆盖")
        else:
            session.add(FeishuIntegrationConfig(
                bot_webhook=encrypt_secret(REAL_BOT_WEBHOOK),
                bot_secret=None,  # 源文件 ${FEISHU_BOT_SECRET},无真实值
                app_id=None,      # 源文件 ${FEISHU_APP_ID},无真实值
                app_secret=None,  # 源文件 ${FEISHU_APP_SECRET},无真实值
                bitable_app_token=None,  # 源文件 ${FEISHU_BITABLE_APP_TOKEN},无真实值
                bitable_table_id=None,   # 源文件 ${FEISHU_BITABLE_TABLE_ID},无真实值
                bitable_web_url=REAL_BITABLE_WEB_URL,
                doc_folder_token=None,   # 源文件 ${FEISHU_DOC_FOLDER_TOKEN},无真实值
            ))
            await session.commit()
            print("✅ 已创建飞书集成配置,bot_webhook 已加密存储(这是真实凭证,不是占位符)")
            print("⚠️  请确认该webhook是否仍在使用;bot_secret/app_id/app_secret等仍需手动填入")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(import_feishu_config())
