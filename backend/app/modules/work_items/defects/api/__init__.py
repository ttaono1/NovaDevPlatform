"""
缺陷子域聚合路由（严格保持静态路径先于 /{defect_id} 注册，URL 100% 兼容 /api/v1/defects 与 /api/v1/defects/config）
"""

from fastapi import APIRouter, status

from app.modules.work_items.defects.api import comments, config, crud, links, metrics, transitions, views
from app.modules.work_items.defects.schemas import DefectListRead, DefectRead

defects_router = APIRouter()
# 根路径 GET "" / POST "" 直接挂在 defects_router 上，避免 FastAPI 禁止 include_router(空前缀+空路径)
defects_router.add_api_route("", crud.list_defects, methods=["GET"], response_model=DefectListRead)
defects_router.add_api_route(
    "",
    crud.create_defect,
    methods=["POST"],
    response_model=DefectRead,
    status_code=status.HTTP_201_CREATED,
)
# 静态路由优先，防止与 /{defect_id} 碰撞
defects_router.include_router(views.router)
defects_router.include_router(metrics.router)
defects_router.include_router(crud.static_router)
# 动态 /{defect_id} 路由
defects_router.include_router(crud.item_router)
defects_router.include_router(transitions.router)
defects_router.include_router(comments.router)
defects_router.include_router(links.router)

config_router = config.router

__all__ = ["defects_router", "config_router"]
