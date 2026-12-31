"""
系统知识库模块入口（knowledge）

- 路由 `/api/v1/knowledge/*`
- 向 ai_platform 注册 `wiki` 知识源（WIKI_KB_PROVIDER，唯一对外检索链路）
- 即使关闭 projects / work_items / test_management / ai_platform，知识库仍可作为纯 Wiki 独立运行
"""

from __future__ import annotations

from fastapi import APIRouter

from app.core.module_registry import ModuleManifest


def _register_routes(api_router: APIRouter) -> None:
    from app.modules.knowledge.api import register_knowledge_routes

    register_knowledge_routes(api_router)


def _register_events(event_bus) -> None:
    from app.modules.knowledge.events import register_knowledge_events

    register_knowledge_events(event_bus)


def _register_ai_adapters() -> None:
    from app.modules.knowledge.ai_adapter import register_knowledge_ai_adapters

    register_knowledge_ai_adapters()


MODULE_MANIFEST = ModuleManifest(
    code="knowledge",
    name="系统知识库",
    version="1.0.0",
    required=False,
    depends_on=("infra", "iam"),
    optional_depends_on=("projects", "work_items", "test_management", "ai_platform", "notification_center"),
    register_routes=_register_routes,
    register_events=_register_events,
    register_ai_adapters=_register_ai_adapters,
)

__all__ = ["MODULE_MANIFEST"]
