"""
平台仪表盘卡片插件注册中心（infra DashboardWidgetRegistry）

遵循 v2.3 定稿 J：
- 首页 `dashboard` 归属 `infra` 聚合壳，不硬编码查询业务表；
- 各启用模块通过 `ModuleManifest.register_dashboard_providers` 向本注册表注入自己的统计卡片 Provider；
- 某模块被 `ENABLED_MODULES` 关闭时，其卡片自动消失且单卡片异常相互隔离。
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

DashboardFetchFn = Callable[..., Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class DashboardWidgetProvider:
    code: str
    module_code: str
    title: str
    order: int
    fetch: DashboardFetchFn


class DashboardWidgetRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, DashboardWidgetProvider] = {}

    def register(self, provider: DashboardWidgetProvider) -> None:
        self._providers[provider.code] = provider

    def clear(self) -> None:
        self._providers.clear()

    def list_providers(self, *, enabled_only: bool = True) -> list[DashboardWidgetProvider]:
        items = list(self._providers.values())
        if enabled_only:
            from app.core.module_registry import module_registry

            items = [p for p in items if module_registry.is_enabled(p.module_code)]
        return sorted(items, key=lambda p: (p.order, p.code))

    async def collect_widgets(self, db: AsyncSession, *, tenant_id: uuid.UUID) -> list[dict[str, Any]]:
        from app.core.module_registry import module_registry

        widgets: list[dict[str, Any]] = []
        for p in self.list_providers():
            if not module_registry.is_enabled(p.module_code):
                continue
            try:
                data = await p.fetch(db, tenant_id=tenant_id)
                widgets.append(
                    {
                        "code": p.code,
                        "module_code": p.module_code,
                        "title": p.title,
                        "order": p.order,
                        "data": data,
                    }
                )
            except Exception as exc:
                logger.warning("Dashboard widget '%s' failed: %s", p.code, exc)
                widgets.append(
                    {
                        "code": p.code,
                        "module_code": p.module_code,
                        "title": p.title,
                        "order": p.order,
                        "data": {},
                        "error": str(exc),
                    }
                )
        return widgets


dashboard_widget_registry = DashboardWidgetRegistry()


def register_dashboard_provider(provider: DashboardWidgetProvider) -> None:
    dashboard_widget_registry.register(provider)


def clear_dashboard_providers() -> None:
    dashboard_widget_registry.clear()


__all__ = [
    "DashboardWidgetProvider",
    "DashboardWidgetRegistry",
    "dashboard_widget_registry",
    "register_dashboard_provider",
    "clear_dashboard_providers",
]
