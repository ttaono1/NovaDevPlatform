"""L0-A 租户、账号、组织与统一权限中心（iam）"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.core.module_registry import ModuleManifest


def _register_routes(api_router: APIRouter) -> None:
    from app.modules.iam import auth_api, sys_admin_api, users_api
    from app.modules.iam.api import router as iam_router

    api_router.include_router(iam_router, prefix="/iam", tags=["IAM"])
    api_router.include_router(auth_api.router, prefix="/auth", tags=["Auth"])
    api_router.include_router(users_api.router, prefix="/users", tags=["Users"])
    api_router.include_router(sys_admin_api.router, prefix="/sys", tags=["System Admin"])


def _register_config_sections() -> list[dict[str, Any]]:
    return [
        {
            "key": "settings-users",
            "module_code": "iam",
            "title": "团队成员",
            "route": "/sys/users",
            "permission": "sys:user:view",
            "order": 40,
        },
        {
            "key": "settings-groups",
            "module_code": "iam",
            "title": "职能团队",
            "route": "/sys/groups",
            "permission": "sys:group:view",
            "order": 45,
        },
    ]


MODULE_MANIFEST = ModuleManifest(
    code="iam",
    name="租户账号与权限中心",
    version="1.0.0",
    required=True,
    depends_on=("infra",),
    register_routes=_register_routes,
    register_config_sections=_register_config_sections,
)

__all__ = ["MODULE_MANIFEST"]
