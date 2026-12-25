"""
项目管理域路由聚合入口（projects）

挂载 `/projects` 与 `/versions`，100% 保持原前缀不变。
"""

from __future__ import annotations

from fastapi import APIRouter


def register_projects_routes(api_router: APIRouter) -> None:
    from app.modules.projects.api import projects, versions

    api_router.include_router(projects.router, prefix="/projects", tags=["Projects"])
    api_router.include_router(versions.router, prefix="/versions", tags=["Versions"])


__all__ = ["register_projects_routes"]
