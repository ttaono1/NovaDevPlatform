"""L0-B 统一配置与基础数据中心（config_center）"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.core.module_registry import ModuleManifest
from app.modules.config_center.models import FeishuIntegrationConfig


def _register_routes(api_router: APIRouter) -> None:
    from app.modules.config_center import sections_api, settings_api

    api_router.include_router(settings_api.router, prefix="/settings_api", tags=["Settings"])
    api_router.include_router(sections_api.router, prefix="/config-center", tags=["Config Center"])


def _register_config_sections() -> list[dict[str, Any]]:
    return [
        {
            "key": "settings-config-center",
            "module_code": "config_center",
            "title": "系统参数与字典",
            "route": "/settings/config-center",
            "permission": "config:ai:view",
            "order": 5,
        },
        {
            "key": "settings-ai",
            "module_code": "config_center",
            "title": "AI 模型配置",
            "route": "/settings/ai-models",
            "permission": "config:ai:view",
            "order": 10,
        },
        {
            "key": "settings-prompts",
            "module_code": "config_center",
            "title": "提示词管理",
            "route": "/settings/prompts",
            "permission": "config:prompt:view",
            "order": 20,
        },
        {
            "key": "settings-feishu-bot",
            "module_code": "config_center",
            "title": "飞书自建应用",
            "route": "/settings/feishu-bot",
            "permission": "config:notify:view",
            "order": 30,
        },
        {
            "key": "settings-notifications",
            "module_code": "notification_center",
            "title": "通知管理",
            "route": "/settings/notifications",
            "permission": "config:notify:view",
            "order": 35,
        },
    ]


MODULE_MANIFEST = ModuleManifest(
    code="config_center",
    name="统一配置与数据中心",
    version="1.0.0",
    required=True,
    depends_on=("infra", "iam"),
    register_routes=_register_routes,
    register_config_sections=_register_config_sections,
)

__all__ = ["MODULE_MANIFEST", "FeishuIntegrationConfig"]
