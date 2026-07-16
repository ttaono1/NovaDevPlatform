"""
导入 api-test 的 Apifox 集成配置(apifox.yaml)到 apifox_integration_configs 表

excluded_scenarios(回归排除清单)、environments.test(测试环境ID=44170254)是真实数据,直接导入。
access_token 和 project_mapping 里的 project_id 源文件都是 ${APIFOX_ACCESS_TOKEN} /
${APIFOX_PROJECT_ID} 这类环境变量引用,没有真实值,留空需要用户手动填入(access_token加密存储)。
"""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.models.api_test_integration_config import ApifoxIntegrationConfig
from app.models import *  # noqa: F401,F403

CONFIG = {
    "access_token": "",  # 源文件是 ${APIFOX_ACCESS_TOKEN} 环境变量引用,没有真实值,需手动填入并加密
    "project_mapping": {
        "note": {"project_id": "", "project_name": "笔记项目"},  # 源project_id是${APIFOX_PROJECT_ID}引用,留空待填
        "mdp": {"project_id": "", "project_name": "MDP项目"},   # 源project_id是${APIFOX_PROJECT_ID_MDP}引用,留空待填
    },
    "environments": {"test": 44170254, "prod": None},  # test是真实环境ID,prod待上线前从Apifox环境设置页获取
    "excluded_scenarios": [
        {"id": 8158200, "name": "文生图→幂等验证"},
        {"id": 8158359, "name": "局部重绘完整流程"},
        {"id": 8158364, "name": "图生图风格转换"},
        {"id": 8158365, "name": "提交后立即取消"},
        {"id": 8158368, "name": "异常参数→服务恢复验证"},
        {"id": 8158372, "name": "三种能力串行验证"},
        {"id": 8158375, "name": "跨接口幂等隔离"},
        {"id": 8158384, "name": "提交→取消→重新提交"},
        {"id": 8158388, "name": "边界尺寸组合验证"},
        {"id": 8158394, "name": "不同用户隔离验证"},
        {"id": 8175274, "name": "验证码注册-手机号"},
        {"id": 8175283, "name": "验证码注册-邮箱"},
        {"id": 8175654, "name": "修改手机号（含发送验证码）"},
    ],
    "open_api_base_url": "https://api.apifox.com/api/v1",
    "open_api_timeout": 60,
}


async def import_apifox_config():
    engine = create_async_engine(settings.database_url, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        result = await session.execute(select(ApifoxIntegrationConfig).limit(1))
        existing = result.scalars().first()

        if existing:
            existing.project_mapping = CONFIG["project_mapping"]
            existing.environments = CONFIG["environments"]
            existing.excluded_scenarios = CONFIG["excluded_scenarios"]
            existing.open_api_base_url = CONFIG["open_api_base_url"]
            existing.open_api_timeout = CONFIG["open_api_timeout"]
            print(f"✅ 更新已有Apifox配置({existing.id}),access_token 不动(避免覆盖用户已手填的token)")
        else:
            session.add(ApifoxIntegrationConfig(**CONFIG))
            print("✅ 已创建 Apifox 集成配置")
            print("⚠️  access_token 和 project_mapping 里的 project_id 为空,请到「接口测试配置」页面手动填入")

        await session.commit()

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(import_apifox_config())
