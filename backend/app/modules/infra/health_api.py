"""
健康检查路由
"""

from fastapi import APIRouter

from app.core.config import settings

router = APIRouter()


@router.get("")
async def health_check() -> dict:
    """
    健康检查接口
    
    Returns:
        服务状态信息
    """
    return {
        "status": "healthy",
        "app_name": settings.app_name,
        "version": settings.app_version,
        "environment": settings.environment,
    }


@router.get("/ready")
async def readiness_check() -> dict:
    """
    就绪检查接口
    
    用于 K8s 探针检测服务是否就绪
    """
    # TODO: 添加数据库连接检查
    return {"status": "ready"}
