"""
导入 api-test 的 AI 模型结构化配置到 AIModelConfig 表

api-test/config/settings.yaml 里的 api_key 是环境变量引用(`${AI_API_KEY}`),
不是明文密钥,源码里本来就没有真实密钥可迁移——这个脚本只把已知的结构化信息
(base_url/model/max_tokens/temperature)建成一条记录,api_key 留空,
需要用户在"统一配置中心"界面里手动填入真实密钥。

**注意**:这个 api_key 明文存储问题(AIModelConfig.api_key 目前没加密)是独立于本脚本的
已知问题,加密改造是切片6单独的任务,不在这个导入脚本的范围内,顺序上建议先做完
加密改造,再让用户填入真实密钥,不要反过来。
"""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.models.config import AIModelConfig
from app.models import *  # noqa: F401,F403

# 对应 api-test/config/settings.yaml 里 ai 段落的已知结构化信息,api_key 留空待手填
MODEL_CONFIG = {
    "name": "api-test迁移-阿里云MaaS(qwen3.7-max)",
    "provider": "custom",
    "model": "qwen3.7-max",
    "base_url": "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
    "api_key": "",  # 源文件里是 ${AI_API_KEY} 环境变量引用,没有真实密钥可迁移,需手动填入
    "max_tokens": 4096,
    "temperature": 0.3,
}


async def import_model_config():
    engine = create_async_engine(settings.database_url, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        result = await session.execute(
            select(AIModelConfig).where(AIModelConfig.name == MODEL_CONFIG["name"])
        )
        existing = result.scalars().first()

        if existing:
            print(f"⚠️  已存在同名配置 {MODEL_CONFIG['name']}({existing.id}),跳过,不覆盖(避免覆盖用户已手填的api_key)")
        else:
            cfg = AIModelConfig(**MODEL_CONFIG)
            session.add(cfg)
            await session.commit()
            print(f"✅ 已创建 AI 模型配置: {MODEL_CONFIG['name']}")
            print("⚠️  api_key 为空,请到「统一配置中心」界面手动填入真实密钥后再使用")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(import_model_config())
