"""
系统模块元信息接口（GET /api/v1/system/modules）

遵循 v2.3 双口径规范：
- 未登录态（如 /login 初始化）与当前单租户基线：返回部署级 ENABLED_MODULES 的非敏感元信息（code / name / version / required / menu_parent / enabled）；
- Phase 2B 多租户启用后，登录态自动叠加当前活跃租户的 enabled_modules 交集。
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.core.module_registry import module_registry

router = APIRouter()


class ModuleInfoItem(BaseModel):
    code: str
    name: str
    version: str
    required: bool = False
    menu_parent: str | None = None
    enabled: bool = True


class SystemModulesResponse(BaseModel):
    modules: list[ModuleInfoItem]
    enabled_codes: list[str]


@router.get("/modules", response_model=SystemModulesResponse)
async def list_enabled_modules() -> SystemModulesResponse:
    items = [ModuleInfoItem(**m) for m in module_registry.list_public_modules()]
    return SystemModulesResponse(
        modules=items,
        enabled_codes=[m.code for m in items],
    )
