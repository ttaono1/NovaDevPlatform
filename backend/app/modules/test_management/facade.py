"""
测试管理域对外门面（test_management Facade）

- 对 `infra` 仪表盘提供租户隔离的用例/手工套件统计（修正为统计 `ExecutionSuite`）；
- 对 `projects` 版本发布准出提供 `get_version_test_gate_metrics`（单一质量门禁真源）；
- 提供跨模块质量汇总聚合（按 `ENABLED_MODULES` 动态聚合 `api_testing` / `ui_testing` / `specialized_testing`）。
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.module_registry import module_registry
from app.models.execution_suite import ExecutionSuite
from app.models.suite_case import SuiteCase
from app.models.test_case import TestCase


def normalize_execution_status(raw: Any) -> str:
    """统一归一化执行状态口径：not_executed / pass / fail / blocked / na / deprecated"""
    val = str(raw.value if hasattr(raw, "value") else (raw or "not_executed")).strip().lower()
    if val in ("executed", "passed", "pass"):
        return "pass"
    if val in ("failed", "fail"):
        return "fail"
    if val == "blocked":
        return "blocked"
    if val in ("next_version", "skip", "skipped", "na"):
        return "na"
    if val == "deprecated":
        return "deprecated"
    return "not_executed"


def normalize_suite_status(raw: Any) -> str:
    """统一归一化套件/轮次状态：waiting_build / pending / in_progress / closed"""
    val = str(raw or "pending").strip().lower()
    if val == "planned":
        return "pending"
    if val == "completed":
        return "closed"
    if val in ("waiting_build", "pending", "in_progress", "closed"):
        return val
    return "pending"


async def compute_suites_statistics_batch(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    suite_ids: list[uuid.UUID],
) -> dict[uuid.UUID, dict[str, Any]]:
    """使用单次 SQL GROUP BY 批量计算多套件统计（避免 lazy='selectin' OOM，严格分离执行率与真实通过率）"""
    out: dict[uuid.UUID, dict[str, Any]] = {}
    if not suite_ids:
        return out

    rows = (
        await db.execute(
            select(
                SuiteCase.suite_id,
                SuiteCase.execution_status,
                SuiteCase.source,
                SuiteCase.review_status,
                func.count(SuiteCase.id),
            )
            .where(SuiteCase.suite_id.in_(suite_ids), SuiteCase.tenant_id == tenant_id)
            .group_by(
                SuiteCase.suite_id,
                SuiteCase.execution_status,
                SuiteCase.source,
                SuiteCase.review_status,
            )
        )
    ).all()

    buckets: dict[uuid.UUID, dict[str, int]] = {
        sid: {
            "total": 0,
            "confirmed_passed": 0,
            "ai_pending_passed": 0,
            "failed": 0,
            "blocked": 0,
            "na": 0,
            "deprecated": 0,
            "not_executed": 0,
        }
        for sid in suite_ids
    }
    for sid, raw_st, src, rev, cnt in rows:
        b = buckets.setdefault(
            sid,
            {
                "total": 0,
                "confirmed_passed": 0,
                "ai_pending_passed": 0,
                "failed": 0,
                "blocked": 0,
                "na": 0,
                "deprecated": 0,
                "not_executed": 0,
            },
        )
        n = int(cnt or 0)
        b["total"] += n
        st = normalize_execution_status(raw_st)
        if st == "pass":
            if (src or "manual") == "ai" and (rev or "none") == "pending":
                b["ai_pending_passed"] += n
            else:
                b["confirmed_passed"] += n
        elif st == "fail":
            b["failed"] += n
        elif st == "blocked":
            b["blocked"] += n
        elif st == "na":
            b["na"] += n
        elif st == "deprecated":
            b["deprecated"] += n
        else:
            b["not_executed"] += n

    for sid, b in buckets.items():
        total = b["total"]
        executed_total = total - b["not_executed"]
        effective_total = max(total - b["na"] - b["deprecated"], 0)
        execution_rate = round((executed_total / total) * 100, 1) if total > 0 else 0.0
        pass_rate = round((b["confirmed_passed"] / effective_total) * 100, 1) if effective_total > 0 else 0.0
        ai_est_pass_rate = (
            round(((b["confirmed_passed"] + b["ai_pending_passed"]) / effective_total) * 100, 1)
            if effective_total > 0
            else 0.0
        )
        out[sid] = {
            "total": total,
            "passed": b["confirmed_passed"],
            "ai_pending_passed": b["ai_pending_passed"],
            "failed": b["failed"],
            "blocked": b["blocked"],
            "skipped": b["na"],
            "na": b["na"],
            "deprecated": b["deprecated"],
            "not_executed": b["not_executed"],
            "next_version": b["na"],
            "execution_rate": execution_rate,
            "pass_rate": pass_rate,
            "ai_pending_pass_rate": ai_est_pass_rate,
        }
    return out


async def get_test_case_stats(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
) -> dict[str, Any]:
    """获取当前租户测试用例与手工测试套件/轮次数量"""
    case_count = (
        await db.execute(
            select(func.count(TestCase.id)).where(
                TestCase.tenant_id == tenant_id,
                TestCase.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar() or 0
    suite_count = (
        await db.execute(
            select(func.count(ExecutionSuite.id)).where(
                ExecutionSuite.tenant_id == tenant_id,
                ExecutionSuite.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar() or 0
    return {
        "case_count": int(case_count),
        "suite_count": int(suite_count),
    }


async def get_plan_quality_summary(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    days: int = 7,
) -> dict[str, Any]:
    """聚合当前租户各已启用测试域的质量执行概览（PlanSummary 轻量聚合）"""
    summary: dict[str, Any] = {
        "days": days,
        "test_management": await get_test_case_stats(db, tenant_id=tenant_id),
    }
    if module_registry.is_enabled("api_testing"):
        from app.modules.api_testing.facade import get_api_execution_summary

        summary["api_testing"] = await get_api_execution_summary(db, tenant_id=tenant_id, days=days)
    if module_registry.is_enabled("ui_testing"):
        from app.modules.ui_testing.facade import get_ui_execution_summary

        summary["ui_testing"] = await get_ui_execution_summary(db, tenant_id=tenant_id, days=days)
    if module_registry.is_enabled("specialized_testing"):
        from app.modules.specialized_testing.facade import get_recent_runs_summary

        summary["specialized_testing"] = await get_recent_runs_summary(db, tenant_id=tenant_id, days=days)
    return summary


async def get_version_test_gate_metrics(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    version_id: uuid.UUID,
) -> dict[str, Any]:
    """供 projects 版本发布准出卡消费的单一真源质量指标"""
    from app.models.version import Version

    suites = list(
        (
            await db.execute(
                select(ExecutionSuite).where(
                    ExecutionSuite.tenant_id == tenant_id,
                    ExecutionSuite.is_deleted == False,  # noqa: E712
                    ExecutionSuite.versions.any(Version.id == version_id),
                )
            )
        )
        .scalars()
        .all()
    )
    suite_ids = [s.id for s in suites]
    stats_map = await compute_suites_statistics_batch(db, tenant_id=tenant_id, suite_ids=suite_ids)
    total = sum(v["total"] for v in stats_map.values())
    passed = sum(v["passed"] for v in stats_map.values())
    failed = sum(v["failed"] for v in stats_map.values())
    blocked = sum(v["blocked"] for v in stats_map.values())
    na = sum(v["na"] for v in stats_map.values())
    deprecated = sum(v["deprecated"] for v in stats_map.values())
    not_executed = sum(v["not_executed"] for v in stats_map.values())
    eff = max(total - na - deprecated, 0)
    return {
        "version_id": str(version_id),
        "suite_count": len(suite_ids),
        "total_cases": total,
        "passed": passed,
        "failed": failed,
        "blocked": blocked,
        "not_executed": not_executed,
        "execution_rate": round(((total - not_executed) / total) * 100, 1) if total > 0 else 0.0,
        "pass_rate": round((passed / eff) * 100, 1) if eff > 0 else 0.0,
    }


__all__ = [
    "normalize_execution_status",
    "normalize_suite_status",
    "compute_suites_statistics_batch",
    "get_test_case_stats",
    "get_plan_quality_summary",
    "get_version_test_gate_metrics",
]
