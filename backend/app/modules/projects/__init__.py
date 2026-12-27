"""
项目管理域模块入口（projects）

挂载 `/projects` 与 `/versions` 全量现代项目管理路由：
- 注册真实 Redis 缓存版 `ProjectScopeResolver`（全域 5 模块 + AI 检索数据隔离收口）
- 注册领域事件订阅者（权限缓存失效 / 异步指标刷新 / 特批放行飞书通知）
- 向 `infra` 仪表盘注册项目/版本概览卡片 Provider
- 向 `ai_platform` 注册增强版 PROJECT_PROVIDER
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.core.module_registry import ModuleManifest


def _register_routes(api_router: APIRouter) -> None:
    from app.modules.projects.api import register_projects_routes
    from app.modules.projects.facade import register_project_scope_resolver
    from app.modules.projects.scope import resolve_user_visible_projects

    # 正式激活全平台项目数据权限域裁决器（Redis 快路径，全 open 时零额外 SQL 开销）
    register_project_scope_resolver(resolve_user_visible_projects)
    register_projects_routes(api_router)


def _register_events(bus: Any) -> None:
    from app.core.module_registry import module_registry
    from app.modules.projects.events import (
        fetch_project_due_reminders,
        fetch_project_open_digest,
        register_project_events,
    )
    from app.modules.projects.facade import register_project_scope_resolver
    from app.modules.projects.scope import resolve_user_visible_projects

    # Worker 进程不走 _register_routes，在这里同样确保 Resolver 激活
    register_project_scope_resolver(resolve_user_visible_projects)
    register_project_events(bus)

    if module_registry.is_enabled("notification_center"):
        from app.modules.notification_center.facade import register_reminder_source
        from app.modules.notification_center.types import ReminderSourceProvider

        register_reminder_source(
            ReminderSourceProvider(
                source_code="projects",
                fetch_due_items=fetch_project_due_reminders,
                fetch_open_digest_items=fetch_project_open_digest,
            )
        )


def _register_dashboard_providers() -> None:
    from app.modules.infra.dashboard_registry import DashboardWidgetProvider, register_dashboard_provider
    from app.modules.projects.facade import get_project_dashboard_stats

    register_dashboard_provider(
        DashboardWidgetProvider(
            code="projects.overview",
            module_code="projects",
            title="项目与版本概览",
            order=10,
            fetch=get_project_dashboard_stats,
        )
    )


def _register_ai_adapters() -> None:
    from app.modules.projects.ai_adapter import register_projects_ai_adapters

    register_projects_ai_adapters()


def _register_schedulers(scheduler_svc: Any) -> None:
    from app.core.module_registry import module_registry
    from app.modules.projects.events import (
        reconcile_projects_metrics_cache_job,
        snapshot_active_sprints_burndown_job,
    )

    # 每日 23:55（东八区）冻结进行中迭代燃尽快照并执行燃尽滞后预警
    scheduler_svc.scheduler.add_job(
        snapshot_active_sprints_burndown_job,
        trigger="cron",
        hour=23,
        minute=55,
        timezone="Asia/Shanghai",
        id="projects_daily_sprint_burndown",
        replace_existing=True,
    )
    # 每 30 分钟轻量刷新活跃项目指标快照，防止跨自然日逾期状态陈旧
    scheduler_svc.scheduler.add_job(
        reconcile_projects_metrics_cache_job,
        trigger="interval",
        minutes=30,
        id="projects_reconcile_metrics_cache",
        replace_existing=True,
    )
    # 每 60 分钟轻量刷新已克隆代码仓近 7 日活跃度快照
    if module_registry.is_enabled("ai_platform"):
        from app.modules.ai_platform.facade import reconcile_code_repos_activity_job

        scheduler_svc.scheduler.add_job(
            reconcile_code_repos_activity_job,
            trigger="interval",
            minutes=60,
            id="projects_reconcile_code_repo_activity",
            replace_existing=True,
        )


MODULE_MANIFEST = ModuleManifest(
    code="projects",
    name="项目管理",
    version="2.0.0",
    required=False,
    depends_on=("infra", "iam"),
    optional_depends_on=("config_center", "notification_center", "ai_platform", "work_items", "test_management"),
    register_routes=_register_routes,
    register_events=_register_events,
    register_ai_adapters=_register_ai_adapters,
    register_schedulers=_register_schedulers,
    register_dashboard_providers=_register_dashboard_providers,
)

__all__ = ["MODULE_MANIFEST"]
