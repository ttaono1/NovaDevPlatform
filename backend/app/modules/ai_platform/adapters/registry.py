"""
NovaDev AI 中台领域插件注册中心（DomainRegistry）

所有业务域（缺陷、项目、测试计划、需求、执行记录、套件，以及未来的项目计划、Wiki、外部平台 Webhook）
统一通过本注册中心向 AI 中台声明：
1. EntityContextProvider：实体上下文快照（含实时 RBAC 校验、project_id、url_path）、Claude 派发模板与终态回写钩子
2. DraftResourceHandler：草稿编辑校验/预览重建与采纳落库执行
3. KnowledgeSourceProvider：面向统一权限隔离 RAG 索引的文档源声明（Phase 3 预留）
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.modules.ai_platform.models.assistant import AIIntent


@dataclass
class EntityContextSnapshot:
    """面向内置助手、悬浮抽屉、内嵌面板与跨平台 SDK 的标准实体上下文契约"""

    entity_type: str
    entity_id: str
    title: str
    project_id: str | None = None
    project_name: str = ""
    url_path: str = ""
    summary_md: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity_type": self.entity_type,
            "entity_id": self.entity_id,
            "title": self.title,
            "project_id": self.project_id,
            "project_name": self.project_name,
            "url_path": self.url_path,
            "summary_md": self.summary_md,
            "meta": self.meta,
        }


@dataclass
class EntityContextProvider:
    """业务域实体上下文 + Claude 派发钩子协议"""

    entity_type: str
    display_label: str
    get_snapshot: Callable[[AsyncSession, User, str], Awaitable[EntityContextSnapshot]]
    render_dispatch_prompt: Callable[[AsyncSession, uuid.UUID, str], Awaitable[tuple[str, str]]]
    url_path: Callable[[str], str]
    aliases: tuple[str, ...] = ()
    on_dispatch_started: Callable[[AsyncSession, User, str, uuid.UUID], Awaitable[None]] | None = None
    on_dispatch_finished: Callable[[AsyncSession, uuid.UUID, uuid.UUID, str, str], Awaitable[None]] | None = None


@dataclass
class DraftResourceHandler:
    """统一草稿资源处理器协议（新增业务草稿类型无需修改 assistant/api.py）"""

    intent_type: str
    display_label: str
    validate_and_merge: Callable[[AsyncSession, User, AIIntent, dict[str, Any]], Awaitable[AIIntent]]
    execute_confirm: Callable[[AsyncSession, User, AIIntent], Awaitable[dict[str, Any]]]


@dataclass
class KnowledgeSourceProvider:
    """
    统一知识检索文档源协议（IoC 可插拔，零改动支持未来项目 Wiki 等新模块接入）

    - `search_documents(db, user, query, project_id, limit)`：轻量零成本 PG 全文/关键词直查（推荐首期实现）
    - `fetch_documents(db, tenant_id)`：供后续增量向量化建索引使用
    - `filter_visible_ids(db, user, entity_ids)`：中台强制 Fail-Closed 二次权限过滤（绝不泄露越权文档）
    """

    source_type: str
    display_label: str
    fetch_documents: Callable[[AsyncSession, uuid.UUID], Awaitable[list[dict[str, Any]]]]
    filter_visible_ids: Callable[[AsyncSession, User, list[str]], Awaitable[set[str]]]
    search_documents: Callable[
        [AsyncSession, User, str, uuid.UUID | None, int], Awaitable[list[dict[str, Any]]]
    ] | None = None
    description: str = ""


class DomainRegistry:
    """全平台唯一领域插件注册表"""

    def __init__(self) -> None:
        self._entity_providers: dict[str, EntityContextProvider] = {}
        self._entity_aliases: dict[str, str] = {}
        self._draft_handlers: dict[str, DraftResourceHandler] = {}
        self._kb_providers: dict[str, KnowledgeSourceProvider] = {}

    def clear(self) -> None:
        self._entity_providers.clear()
        self._entity_aliases.clear()
        self._draft_handlers.clear()
        self._kb_providers.clear()

    def register_entity_provider(self, provider: EntityContextProvider) -> None:
        canonical = provider.entity_type.strip().lower()
        self._entity_providers[canonical] = provider
        self._entity_aliases[canonical] = canonical
        for alias in provider.aliases:
            a = alias.strip().lower()
            if a:
                self._entity_aliases[a] = canonical

    def register_draft_handler(self, handler: DraftResourceHandler) -> None:
        self._draft_handlers[handler.intent_type.strip()] = handler

    def register_kb_provider(self, provider: KnowledgeSourceProvider) -> None:
        self._kb_providers[provider.source_type.strip().lower()] = provider

    def normalize_entity_type(self, raw: str) -> str:
        key = str(raw or "").strip().lower()
        return self._entity_aliases.get(key, key)

    def is_supported_entity_type(self, raw: str) -> bool:
        key = str(raw or "").strip().lower()
        return key in self._entity_aliases

    def supported_entity_types(self) -> list[str]:
        return sorted(self._entity_providers.keys())

    def supported_entity_tokens(self) -> list[str]:
        return sorted(self._entity_aliases.keys())

    def get_entity_provider(self, raw: str) -> EntityContextProvider | None:
        canonical = self.normalize_entity_type(raw)
        return self._entity_providers.get(canonical)

    def get_draft_handler(self, intent_type: str) -> DraftResourceHandler | None:
        return self._draft_handlers.get(str(intent_type or "").strip())

    def list_draft_handlers(self) -> list[DraftResourceHandler]:
        return list(self._draft_handlers.values())

    def get_kb_provider(self, source_type: str) -> KnowledgeSourceProvider | None:
        return self._kb_providers.get(str(source_type or "").strip().lower())

    def list_kb_providers(self) -> list[KnowledgeSourceProvider]:
        return list(self._kb_providers.values())

    def register_external_webhook_domain(
        self,
        *,
        entity_type: str,
        display_label: str,
        context_url: str,
        auth_header: str = "",
        url_template: str = "",
        aliases: tuple[str, ...] = (),
    ) -> None:
        """
        外部平台免写 Python 接入入口：通过标准 HTTP Webhook 端点动态注册业务域上下文与派发模板。
        外部端点约定：GET {context_url}?entity_id=<id>&user_id=<uid> 返回标准 EntityContextSnapshot JSON。
        """
        import httpx

        headers = {"Authorization": auth_header} if auth_header else {}

        async def _remote_snapshot(_db: AsyncSession, user: User, entity_id: str) -> EntityContextSnapshot:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    context_url,
                    params={"entity_type": entity_type, "entity_id": str(entity_id), "user_id": str(user.id), "username": user.username},
                    headers=headers,
                )
                if resp.status_code == 403:
                    raise PermissionError("外部平台拒绝访问该实体")
                if resp.status_code == 404:
                    raise ValueError(f"外部实体不存在: {entity_id}")
                resp.raise_for_status()
                data = resp.json()
                return EntityContextSnapshot(
                    entity_type=entity_type,
                    entity_id=str(data.get("entity_id") or entity_id),
                    title=str(data.get("title") or f"{display_label} {entity_id}"),
                    project_id=data.get("project_id"),
                    project_name=str(data.get("project_name") or ""),
                    url_path=str(data.get("url_path") or (url_template.format(id=entity_id) if url_template else "")),
                    summary_md=str(data.get("summary_md") or "")[:2400],
                    meta=data.get("meta") if isinstance(data.get("meta"), dict) else {},
                )

        async def _remote_dispatch(_db: AsyncSession, _tid: uuid.UUID, entity_id: str) -> tuple[str, str]:
            title = f"{display_label}:{str(entity_id)[:12]}"
            block = f"### 外部平台{display_label} (`{entity_id}`)\n- 来源端点：`{context_url}`\n"
            return title, block

        self.register_entity_provider(
            EntityContextProvider(
                entity_type=entity_type,
                display_label=display_label,
                aliases=aliases,
                get_snapshot=_remote_snapshot,
                render_dispatch_prompt=_remote_dispatch,
                url_path=lambda eid: url_template.format(id=eid) if url_template else "",
            )
        )


domain_registry = DomainRegistry()
