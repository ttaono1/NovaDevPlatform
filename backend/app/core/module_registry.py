"""
轻量可插拔模块注册表（ModuleRegistry）

设计规范（v2.3）：
1. 严控精简（<150 行）：ModuleManifest 预留全量标准字段，Phase 0 激活当下立即可用的 6 个核心钩子：
   `register_routes`、`register_events`、`register_ai_adapters`、`register_schedulers`、`register_worker_loops`、`menu_parent`。
2. `ENABLED_MODULES` 仅控运行时装配边界（HTTP 路由、事件订阅、AI 适配器、定时调度、Worker 协程、前端菜单），
   严禁跳过 SQLAlchemy ORM 模型元数据注册，避免跨模型双向 relationship 导致 mapper 崩溃或 Alembic 误删表。
3. 同步接管 API 入口（`main.py`）与独立后台守护进程（`worker_main.py`）。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from fastapi import APIRouter

logger = logging.getLogger(__name__)

WorkerLoopFactory = Callable[[asyncio.Event], Awaitable[None]]


@dataclass(frozen=True)
class ModuleManifest:
    code: str
    name: str
    version: str = "1.0.0"
    required: bool = False
    menu_parent: str | None = None
    depends_on: tuple[str, ...] = ()
    optional_depends_on: tuple[str, ...] = ()
    # Phase 0 立即激活的 6 个核心运行时钩子（含 menu_parent）
    register_routes: Callable[[APIRouter], None] | None = None
    register_events: Callable[[Any], None] | None = None
    register_ai_adapters: Callable[[], None] | None = None
    register_schedulers: Callable[[Any], None] | None = None
    register_worker_loops: Callable[[], list[tuple[str, WorkerLoopFactory]]] | None = None
    # 后续阶段按需激活的预留槽位
    register_dashboard_providers: Callable[[], None] | None = None
    register_config_sections: Callable[[], list[dict[str, Any]]] | None = None
    register_storage_providers: Callable[[], list[dict[str, Any]]] | None = None
    on_tenant_created: Callable[[Any, Any], Any] | None = None
    permissions_seed: Callable[[], list[dict[str, Any]]] | None = None


class ModuleRegistry:
    """全平台模块化注册与装配中心"""

    def __init__(self) -> None:
        self._manifests: dict[str, ModuleManifest] = {}
        self._order: list[str] = []
        self._enabled_codes: set[str] | None = None

    def register(self, manifest: ModuleManifest) -> None:
        if manifest.code not in self._manifests:
            self._order.append(manifest.code)
        self._manifests[manifest.code] = manifest

    def clear(self) -> None:
        self._manifests.clear()
        self._order.clear()
        self._enabled_codes = None

    def configure(self, enabled_modules_raw: str | None = None) -> set[str]:
        """解析 ENABLED_MODULES 并校验硬依赖拓扑"""
        if enabled_modules_raw is None:
            from app.core.config import settings

            enabled_modules_raw = settings.enabled_modules

        raw = (enabled_modules_raw or "*").strip()
        if not raw or raw == "*":
            enabled = set(self._manifests.keys())
        else:
            requested = {item.strip() for item in raw.split(",") if item.strip()}
            enabled = {code for code in requested if code in self._manifests}
            unknown = requested - enabled
            if unknown:
                logger.warning("ENABLED_MODULES contains unknown module code(s): %s", sorted(unknown))

        # 必选 L0 基础模块始终强制启用
        for code, mf in self._manifests.items():
            if mf.required:
                enabled.add(code)

        # 校验硬依赖：缺失硬依赖时明确报错阻止畸形启动
        for code in sorted(enabled):
            mf = self._manifests[code]
            missing = [dep for dep in mf.depends_on if dep not in enabled]
            if missing:
                raise RuntimeError(
                    f"Module '{code}' requires disabled or missing dependencies: {missing}"
                )

        self._enabled_codes = enabled
        return set(enabled)

    def _ensure_configured(self) -> set[str]:
        if self._enabled_codes is None:
            return self.configure()
        return self._enabled_codes

    def is_enabled(self, code: str) -> bool:
        return code in self._ensure_configured()

    def get_manifest(self, code: str) -> ModuleManifest | None:
        return self._manifests.get(code)

    def get_enabled_manifests(self) -> list[ModuleManifest]:
        enabled = self._ensure_configured()
        return [self._manifests[c] for c in self._order if c in enabled]

    def list_public_modules(self) -> list[dict[str, Any]]:
        """返回供 GET /api/v1/system/modules 使用的非敏感模块元信息"""
        return [
            {
                "code": mf.code,
                "name": mf.name,
                "version": mf.version,
                "required": mf.required,
                "menu_parent": mf.menu_parent,
                "enabled": True,
            }
            for mf in self.get_enabled_manifests()
        ]

    def bootstrap_api(self, api_router: APIRouter) -> None:
        """API 进程装配：仅对已启用模块注册路由、事件订阅、AI 适配器、仪表盘卡片与配置中心分区"""
        from app.core.event_bus import event_bus
        from app.modules.config_center.section_registry import register_config_sections

        for mf in self.get_enabled_manifests():
            if mf.register_routes is not None:
                mf.register_routes(api_router)
            if mf.register_events is not None:
                mf.register_events(event_bus)
            if mf.register_ai_adapters is not None:
                mf.register_ai_adapters()
            if mf.register_dashboard_providers is not None:
                mf.register_dashboard_providers()
            if mf.register_config_sections is not None:
                sections = mf.register_config_sections() or []
                if sections:
                    register_config_sections(sections)

    def bootstrap_schedulers(self, scheduler_svc: Any) -> None:
        """调度器装配：仅对已启用模块注册定时任务"""
        for mf in self.get_enabled_manifests():
            if mf.register_schedulers is not None:
                mf.register_schedulers(scheduler_svc)

    def bootstrap_worker(self) -> list[tuple[str, WorkerLoopFactory]]:
        """独立 Worker 进程装配：注册已启用模块的事件、AI 适配器，并收集常驻后台协程"""
        from app.core.event_bus import event_bus

        loops: list[tuple[str, WorkerLoopFactory]] = []
        for mf in self.get_enabled_manifests():
            if mf.register_events is not None:
                mf.register_events(event_bus)
            if mf.register_ai_adapters is not None:
                mf.register_ai_adapters()
            if mf.register_worker_loops is not None:
                loops.extend(mf.register_worker_loops())
        return loops


# 全局模块注册表单例
module_registry = ModuleRegistry()
