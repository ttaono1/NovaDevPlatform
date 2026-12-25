"""L0-A 租户、账号、组织与统一权限中心（iam）"""

from __future__ import annotations

from fastapi import APIRouter

from app.core.module_registry import ModuleManifest


def _register_routes(api_router: APIRouter) -> None:
    from app.modules.iam.api import router as iam_router

    api_router.include_router(iam_router, prefix="/iam", tags=["IAM"])


MODULE_MANIFEST = ModuleManifest(
    code="iam",
    name="租户账号与权限中心",
    version="1.0.0",
    required=True,
    depends_on=("infra",),
    register_routes=_register_routes,
)

__all__ = ["MODULE_MANIFEST"]
