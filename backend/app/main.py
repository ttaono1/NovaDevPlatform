"""
NovaDev Backend Application

FastAPI 应用入口文件（统一经由 ModuleRegistry 按 ENABLED_MODULES 装配）
"""

from contextlib import asynccontextmanager
import logging
import os
from typing import AsyncGenerator

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import app.models  # noqa: F401  ORM 元数据始终全量注册，避免关闭模块时双向 relationship 报错
from app.api.router import build_legacy_api_v1_router
from app.core.config import settings
from app.core.crypto import install_log_redaction
from app.core.event_bus import event_bus
from app.core.module_registry import module_registry
from app.modules.registry_bootstrap import register_all_modules

# Configure logging & install sensitive credential redaction filter
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
install_log_redaction()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """应用生命周期管理（启动 DB/调度器；停机时优雅等待 EventBus 后台任务）"""
    print(f"🚀 Starting {settings.app_name} v{settings.app_version}")
    print(f"📦 Environment: {settings.environment}")

    from app.core.database import async_session_factory, init_db
    from app.core.init_db import init_data
    from app.services.scheduler import scheduler_service

    try:
        await init_db()
        async with async_session_factory() as db:
            await init_data(db)
        if settings.ai_worker_role in ("all", "worker"):
            await scheduler_service.start()
        print("✅ DB and Scheduler initialized.")
    except Exception as e:
        print(f"⚠️ Startup error (Database/Scheduler): {e}")
        print("🚀 Server starting in degraded mode without DB/Scheduler.")

    yield

    print(f"👋 Shutting down {settings.app_name}")
    from app.core.redis import redis_manager
    from app.services.scheduler import scheduler_service

    await event_bus.drain(timeout=5.0)
    await scheduler_service.shutdown()
    await redis_manager.close()


def create_app(*, enabled_modules: str | None = None, reset_registry: bool = False) -> FastAPI:
    """
    创建 FastAPI 应用实例：
    - `enabled_modules` 默认为 None（读取 settings.enabled_modules）；单测可传入显式模块串验证关停隔离。
    """
    import mimetypes

    mimetypes.add_type("video/mp4", ".dt")
    mimetypes.add_type("video/mp4", ".qt")

    register_all_modules(enabled_modules=enabled_modules, reset=reset_registry)

    app = FastAPI(
        title=settings.app_name,
        description="NovaDev: AI 原生研发工程与质量效能平台",
        version=settings.app_version,
        docs_url="/docs" if settings.debug else None,
        openapi_url="/openapi.json" if settings.debug else None,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"] if settings.debug else [settings.frontend_url],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 统一装配传统路由 + 已启用模块化路由 / 事件订阅 / AI 适配器
    v1_router = build_legacy_api_v1_router()
    module_registry.bootstrap_api(v1_router)
    app.include_router(v1_router)

    if module_registry.is_enabled("ai_platform"):
        from app.modules.ai_platform.router import gateway_protocol_router

        app.include_router(gateway_protocol_router, prefix="/gw")

    from fastapi.staticfiles import StaticFiles

    if not os.path.exists("static"):
        os.makedirs("static")
    app.mount("/static", StaticFiles(directory="static"), name="static")

    if not os.path.exists("media"):
        os.makedirs("media")
    app.mount("/media", StaticFiles(directory="media"), name="media")

    _SAFE_INLINE_MEDIA_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".mp4", ".webm", ".mov")

    @app.middleware("http")
    async def harden_media_attachment_headers(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/media/work-item-attachments/"):
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            low_path = request.url.path.lower()
            if not low_path.endswith(_SAFE_INLINE_MEDIA_EXTS):
                response.headers.setdefault("Content-Disposition", "attachment")
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request, exc):
        print(f"❌ Validation Error at {request.url.path}: {exc.errors()}")
        return JSONResponse(
            status_code=422,
            content={"detail": exc.errors(), "body": str(exc.body)[:1000]},
        )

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
