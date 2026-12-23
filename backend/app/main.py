"""
NovaDev Backend Application

FastAPI 应用入口文件
"""

from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_v1_router
from app.core.config import settings
from app.core.crypto import install_log_redaction
from app.modules.ai_platform.router import gateway_protocol_router
import logging

# Configure logging & install sensitive credential redaction filter
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
install_log_redaction()
logger = logging.getLogger(__name__)

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """
    应用生命周期管理
    
    - 启动时：初始化数据库连接、缓存等
    - 关闭时：清理资源
    """
    # 启动时执行
    print(f"🚀 Starting {settings.app_name} v{settings.app_version}")
    print(f"📦 Environment: {settings.environment}")
    
    # 初始化数据库连接与数据
    from app.core.database import async_session_factory, init_db
    from app.core.init_db import init_data
    from app.services.scheduler import scheduler_service
    
    # 确保数据库表已创建 (加固启动：捕获初始化异常以防进程崩溃)
    try:
        await init_db()
        async with async_session_factory() as db:
            await init_data(db)
        # 仅在单节点(all)或后台守护(worker)角色下启动调度器，防止多 API Worker 重复触发
        if settings.ai_worker_role in ("all", "worker"):
            await scheduler_service.start()
        print("✅ DB and Scheduler initialized.")
    except Exception as e:
        print(f"⚠️ Startup error (Database/Scheduler): {e}")
        print("🚀 Server starting in degraded mode without DB/Scheduler.")
    
    yield
    
    # 关闭时执行
    print(f"👋 Shutting down {settings.app_name}")
    from app.services.scheduler import scheduler_service
    from app.core.redis import redis_manager
    await scheduler_service.shutdown()
    await redis_manager.close()


def create_app() -> FastAPI:
    """
    创建 FastAPI 应用实例
    
    Returns:
        配置好的 FastAPI 应用
    """
    import mimetypes
    mimetypes.add_type('video/mp4', '.dt')
    mimetypes.add_type('video/mp4', '.qt')

    app = FastAPI(
        title=settings.app_name,
        description="NovaDev: AI 原生研发工程与质量效能平台",
        version=settings.app_version,
        docs_url="/docs" if settings.debug else None,
        openapi_url="/openapi.json" if settings.debug else None,
        lifespan=lifespan,
    )
    
    # 配置 CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"] if settings.debug else [settings.frontend_url],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    
    # 宿主业务域向 AI 中台注册默认适配器（IoC 依赖反转，不写死在 ai_platform 核心）
    from app.domains.ai_adapters import register_novadev_ai_domains

    register_novadev_ai_domains()

    # 注册路由（含统一 LLM 网关协议入口 /gw/v1/*）
    app.include_router(api_v1_router)
    app.include_router(gateway_protocol_router, prefix="/gw")
    
    # 静态文件服务 (用于 UI 测试截图和视频)
    from fastapi.staticfiles import StaticFiles
    import os
    if not os.path.exists("static"):
        os.makedirs("static")
    app.mount("/static", StaticFiles(directory="static"), name="static")

    # 缺陷附件独立目录服务
    if not os.path.exists("media"):
        os.makedirs("media")
    app.mount("/media", StaticFiles(directory="media"), name="media")
    
    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request, exc):
        print(f"❌ Validation Error at {request.url.path}: {exc.errors()}")
        return JSONResponse(
            status_code=422,
            content={"detail": exc.errors(), "body": str(exc.body)[:1000]},
        )
    
    # 根路由
    @app.get("/")
    async def root() -> dict:
        return {
            "app": settings.app_name,
            "version": settings.app_version,
            "docs": "/docs" if settings.debug else "Disabled in production",
        }
    
    return app


# 创建应用实例
app = create_app()


if __name__ == "__main__":
    import uvicorn
    
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=settings.debug,
    )
