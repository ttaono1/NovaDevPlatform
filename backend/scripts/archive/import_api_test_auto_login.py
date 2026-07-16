"""
导入 api-test 的项目自动登录配置(projects.yaml 的 auto_login 部分)到 project_auto_login_configs 表

只有2个api-test项目(3d模型系统管理、mdp_api)配了auto_login,其余项目没有这个能力,不导入空记录。

project_id 全部留空——api-test 的项目id(如"mdp_api")和 AI-TestOps 真实的 Project 不是
自动可映射的关系(见决策文档"project_generation_config外键设计"那条结论,颗粒度是N:1),
必须由人工在配置维护页面确认每条记录该关联到哪个真实项目,脚本不猜测这个映射关系。

3d模型系统管理这条的 body 里 username/password 是明文demo账号(admin/admin123)和一个
验证码绕过值,不是生产密钥,按明文导入;mdp_api这条用的是{{变量}}占位符引用环境变量,
不是明文,原样保留占位符(真实账号密码走EnvironmentManager配置,不在这张表里存)。
"""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.models.api_test_integration_config import ProjectAutoLoginConfig
from app.models import *  # noqa: F401,F403

AUTO_LOGIN_CONFIGS = [
    {
        "source_project_key": "3d模型系统管理",
        "api_name": "登录",
        "request_body": {
            "username": "admin",
            "password": "admin123",
            "captchaCode": "UG@Test#2026$Bypass!",
            "captchaUuid": "test",
        },
        "token_path": "data.token",
        "token_var": "auth_token",
        "device_id": None,
        "overseas_override": None,
    },
    {
        "source_project_key": "mdp_api",
        "api_name": "密码登录",
        "request_body": {
            "account": "{{phone_login_account}}",
            "password": "{{phone_login_password}}",
        },
        "token_path": "data.token",
        "token_var": "auth_token",
        "device_id": "regression_runner_device",
        "overseas_override": {
            "body": {
                "account": "{{email_login_account}}",
                "password": "{{email_login_password}}",
            }
        },
    },
]


async def import_auto_login():
    engine = create_async_engine(settings.database_url, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        for cfg in AUTO_LOGIN_CONFIGS:
            result = await session.execute(
                select(ProjectAutoLoginConfig).where(
                    ProjectAutoLoginConfig.source_project_key == cfg["source_project_key"]
                )
            )
            existing = result.scalars().first()
            if existing:
                for k, v in cfg.items():
                    setattr(existing, k, v)
                print(f"✅ 更新: {cfg['source_project_key']}")
            else:
                session.add(ProjectAutoLoginConfig(**cfg))
                print(f"✅ 新建: {cfg['source_project_key']}(project_id留空,待人工确认映射到哪个真实项目)")

        await session.commit()

    await engine.dispose()
    print("🎉 自动登录配置导入完成,注意 project_id 全部为空,需要在配置维护页面人工确认映射")


if __name__ == "__main__":
    asyncio.run(import_auto_login())
