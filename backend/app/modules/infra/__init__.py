"""L0-D 精简技术内核与平台聚合壳（infra）"""

from __future__ import annotations

from fastapi import APIRouter

from app.core.module_registry import ModuleManifest
from app.modules.infra.system_api import router as system_router


def _register_routes(api_router: APIRouter) -> None:
    from app.modules.infra import dashboard_api, health_api, public_api

    api_router.include_router(system_router, prefix="/system", tags=["System Modules"])
    api_router.include_router(health_api.router, prefix="/health", tags=["Health"])
    api_router.include_router(dashboard_api.router, prefix="/dashboard", tags=["Dashboard"])
    api_router.include_router(public_api.router, prefix="/public", tags=["Public"])


MODULE_MANIFEST = ModuleManifest(
    code="infra",
    name="技术内核与基础设施",
    version="1.0.0",
    required=True,
    register_routes=_register_routes,
)

__all__ = ["MODULE_MANIFEST"]
