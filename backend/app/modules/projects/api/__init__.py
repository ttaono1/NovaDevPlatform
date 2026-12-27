"""项目管理域路由汇总挂载"""

from __future__ import annotations

from fastapi import APIRouter

from app.modules.projects.api.members import router as members_router
from app.modules.projects.api.milestones import router as milestones_router
from app.modules.projects.api.portfolio import router as portfolio_router
from app.modules.projects.api.projects import router as projects_router
from app.modules.projects.api.risks import router as risks_router
from app.modules.projects.api.sprints import router as sprints_router
from app.modules.projects.api.updates import router as updates_router
from app.modules.projects.api.versions import router as versions_router


def register_projects_routes(api_router: APIRouter) -> None:
    # 静态路径优先注册（/portfolio/* 与 /saved-views 必须在 /{project_id} 之前）
    api_router.include_router(portfolio_router, prefix="/projects", tags=["Project Portfolio & Views"])
    api_router.include_router(projects_router, prefix="/projects", tags=["Projects"])
    api_router.include_router(members_router, prefix="/projects", tags=["Project Members"])
    api_router.include_router(milestones_router, prefix="/projects", tags=["Project Milestones"])
    api_router.include_router(sprints_router, prefix="/projects", tags=["Project Sprints"])
    api_router.include_router(risks_router, prefix="/projects", tags=["Project Risks"])
    api_router.include_router(updates_router, prefix="/projects", tags=["Project Updates & Audit"])
    api_router.include_router(versions_router, prefix="/versions", tags=["Versions"])


__all__ = ["register_projects_routes"]
