"""
测试管理域对外门面（test_management Facade）

- 对 `infra` 仪表盘提供租户隔离的用例/手工套件统计（修正为统计 `ExecutionSuite`）；
- 对 `projects` 版本发布准出提供 `get_version_test_gate_metrics`（单一质量门禁真源）；
- 提供跨模块质量汇总聚合（按 `ENABLED_MODULES` 动态聚合 `api_testing` / `ui_testing` / `specialized_testing`）。
"""

from __future__ import annotations

import uuid
from typing import Any

from datetime import date
from sqlalchemy import Text, cast, func, or_, select, update
from sqlalchemy.dialects.postgresql import ARRAY as PG_ARRAY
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


async def compute_deduped_latest_statistics(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    suite_ids: list[uuid.UUID],
) -> dict[str, Any]:
    """
    多轮次按用例去重取最新轮次最终态统计（v2.5 关键门禁纠偏）：
    - 单轮次自身统计仍使用 compute_suites_statistics_batch 保留当轮历史快照；
    - 测试计划级与版本发布门禁级聚合时，同一 (platform, case_id/标题, env_key) 在 R1 失败、R2 复测通过后，
      以最新轮次结果为准，避免把 R1 历史失败数累加进分母导致复测全过仍卡 83% 红灯。
    """
    empty = {
        "total": 0,
        "passed": 0,
        "ai_pending_passed": 0,
        "failed": 0,
        "blocked": 0,
        "skipped": 0,
        "na": 0,
        "deprecated": 0,
        "not_executed": 0,
        "execution_rate": 0.0,
        "pass_rate": 0.0,
        "ai_pending_pass_rate": 0.0,
    }
    if not suite_ids:
        return empty

    suite_rows = (
        await db.execute(
            select(
                ExecutionSuite.id,
                ExecutionSuite.round_no,
                ExecutionSuite.platform_type,
                ExecutionSuite.created_at,
            ).where(
                ExecutionSuite.tenant_id == tenant_id,
                ExecutionSuite.id.in_(suite_ids),
                ExecutionSuite.is_deleted == False,  # noqa: E712
            )
        )
    ).all()
    if not suite_rows:
        return empty

    suite_order: dict[uuid.UUID, tuple[int, float, str]] = {}
    suite_plat: dict[uuid.UUID, str] = {}
    for sid, r_no, p_type, c_at in suite_rows:
        ts = c_at.timestamp() if c_at else 0.0
        suite_order[sid] = (int(r_no or 1), ts, str(sid))
        suite_plat[sid] = (p_type or "web").lower()

    sc_rows = (
        await db.execute(
            select(
                SuiteCase.suite_id,
                SuiteCase.case_id,
                SuiteCase.snap_case_number,
                SuiteCase.snap_title,
                SuiteCase.env_label,
                SuiteCase.execution_status,
                SuiteCase.source,
                SuiteCase.review_status,
            ).where(
                SuiteCase.tenant_id == tenant_id,
                SuiteCase.suite_id.in_(list(suite_order.keys())),
            )
        )
    ).all()

    latest_by_key: dict[tuple[str, str, str], tuple[tuple[int, float, str], Any, Any, Any]] = {}
    for sid, cid, s_num, s_title, env_k, raw_st, src, rev in sc_rows:
        ord_tuple = suite_order.get(sid, (1, 0.0, str(sid)))
        case_key = str(cid) if cid else f"snap:{(s_num or '').strip()}:{(s_title or '').strip()}"
        dedup_key = (suite_plat.get(sid, "web"), case_key, (env_k or "").strip())
        prev = latest_by_key.get(dedup_key)
        if prev is None or ord_tuple >= prev[0]:
            latest_by_key[dedup_key] = (ord_tuple, raw_st, src, rev)

    b = {
        "total": 0,
        "confirmed_passed": 0,
        "ai_pending_passed": 0,
        "failed": 0,
        "blocked": 0,
        "na": 0,
        "deprecated": 0,
        "not_executed": 0,
    }
    for _, raw_st, src, rev in latest_by_key.values():
        b["total"] += 1
        st = normalize_execution_status(raw_st)
        if st == "pass":
            if (src or "manual") == "ai" and (rev or "none") == "pending":
                b["ai_pending_passed"] += 1
            else:
                b["confirmed_passed"] += 1
        elif st == "fail":
            b["failed"] += 1
        elif st == "blocked":
            b["blocked"] += 1
        elif st == "na":
            b["na"] += 1
        elif st == "deprecated":
            b["deprecated"] += 1
        else:
            b["not_executed"] += 1

    total = b["total"]
    executed = total - b["not_executed"]
    eff = max(total - b["na"] - b["deprecated"], 0)
    return {
        "total": total,
        "passed": b["confirmed_passed"],
        "ai_pending_passed": b["ai_pending_passed"],
        "failed": b["failed"],
        "blocked": b["blocked"],
        "skipped": b["na"],
        "na": b["na"],
        "deprecated": b["deprecated"],
        "not_executed": b["not_executed"],
        "execution_rate": round((executed / total) * 100, 1) if total > 0 else 0.0,
        "pass_rate": round((b["confirmed_passed"] / eff) * 100, 1) if eff > 0 else 0.0,
        "ai_pending_pass_rate": (
            round(((b["confirmed_passed"] + b["ai_pending_passed"]) / eff) * 100, 1) if eff > 0 else 0.0
        ),
    }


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


async def _find_suites_for_version(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    version_id: uuid.UUID,
) -> tuple[list[ExecutionSuite], list[Any]]:
    """双保险查找某版本关联的所有测试轮次与测试计划（suite_versions M2M 命中 OR 所属 TMTestPlan.version_ids 命中）"""
    from sqlalchemy import or_
    from sqlalchemy.orm import selectinload
    from app.models.version import Version
    from app.modules.test_management.models import TMTestPlan

    ver_str = str(version_id)
    all_plans = list(
        (
            await db.execute(
                select(TMTestPlan).where(
                    TMTestPlan.tenant_id == tenant_id,
                    TMTestPlan.is_deleted == False,  # noqa: E712
                )
            )
        )
        .scalars()
        .all()
    )
    plan_ids_by_ver = {p.id for p in all_plans if ver_str in [str(x) for x in (p.version_ids or [])]}

    where_clause = ExecutionSuite.versions.any(Version.id == version_id)
    if plan_ids_by_ver:
        where_clause = or_(where_clause, ExecutionSuite.plan_id.in_(list(plan_ids_by_ver)))

    suites = list(
        (
            await db.execute(
                select(ExecutionSuite)
                .where(
                    ExecutionSuite.tenant_id == tenant_id,
                    ExecutionSuite.is_deleted == False,  # noqa: E712
                    where_clause,
                )
                .options(selectinload(ExecutionSuite.responsible_person))
                .order_by(ExecutionSuite.round_no.asc(), ExecutionSuite.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    plan_ids_from_suites = {s.plan_id for s in suites if getattr(s, "plan_id", None)}
    matched_plans = [p for p in all_plans if p.id in (plan_ids_by_ver | plan_ids_from_suites)]
    return suites, matched_plans


async def get_version_test_gate_metrics(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    version_id: uuid.UUID,
) -> dict[str, Any]:
    """供 projects 版本发布准出卡消费的单一真源质量指标（按用例去重取最新轮次最终结论）"""
    suites, _ = await _find_suites_for_version(db, tenant_id=tenant_id, version_id=version_id)
    suite_ids = [s.id for s in suites]
    dedup = await compute_deduped_latest_statistics(db, tenant_id=tenant_id, suite_ids=suite_ids)
    return {
        "version_id": str(version_id),
        "suite_count": len(suite_ids),
        "total_cases": dedup["total"],
        "passed": dedup["passed"],
        "ai_pending_passed": dedup["ai_pending_passed"],
        "failed": dedup["failed"],
        "blocked": dedup["blocked"],
        "not_executed": dedup["not_executed"],
        "execution_rate": dedup["execution_rate"],
        "pass_rate": dedup["pass_rate"],
    }


# ===================== 统一质量门禁真源（config_center） =====================

QUALITY_GATE_KV_KEY = "tm.quality_gate.default"

DEFAULT_QUALITY_GATE: dict[str, Any] = {
    "max_open_p0": 0,
    "max_open_p1": 0,
    "min_pass_rate": 95.0,
    "min_execution_rate": 100.0,
    "require_self_test_accepted": False,
    "max_blocked_cases": 0,
    "min_api_pass_rate": 98.0,
}


async def get_quality_gate_config(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    plan_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """单一质量门禁真源：config_center(project > tenant > platform) + 计划差异覆盖"""
    cfg = dict(DEFAULT_QUALITY_GATE)
    try:
        from app.modules.config_center.kv_service import resolve_kv

        res = await resolve_kv(
            db,
            QUALITY_GATE_KV_KEY,
            tenant_id=tenant_id,
            project_id=project_id,
            default=None,
        )
        val = res.get("value") if isinstance(res, dict) else None
        if isinstance(val, dict):
            for k, v in val.items():
                if v is not None:
                    cfg[k] = v
    except Exception:
        pass
    if isinstance(plan_override, dict):
        for k, v in plan_override.items():
            if v is not None:
                cfg[k] = v
    return cfg


# ===================== 统一物理设备排他锁（跨模块互通） =====================

def device_lock_key(tenant_id: uuid.UUID, platform: str, device_uid: str) -> str:
    return f"lock:device:uid:{tenant_id}:{(platform or 'android').strip().lower()}:{(device_uid or '').strip()}"


def stale_ai_callback_key(suite_id: uuid.UUID) -> str:
    return f"tm:suite:stale_ai_ignored:{suite_id}"


async def get_device_lock_info(tenant_id: uuid.UUID, platform: str, device_uid: str) -> dict[str, Any] | None:
    import json
    from app.core.redis import redis_client

    if not device_uid or not redis_client:
        return None
    try:
        raw = await redis_client.get(device_lock_key(tenant_id, platform, device_uid))
        if not raw:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        return json.loads(raw)
    except Exception:
        return None


async def acquire_device_lock(
    tenant_id: uuid.UUID,
    platform: str,
    device_uid: str,
    holder_info: dict[str, Any],
    ttl_seconds: int = 3600,
) -> tuple[bool, dict[str, Any] | None]:
    import json
    from app.core.redis import redis_client

    if not device_uid or not redis_client:
        return True, None
    key = device_lock_key(tenant_id, platform, device_uid)
    payload = json.dumps(holder_info, ensure_ascii=False)
    try:
        ok = await redis_client.set(key, payload, ex=ttl_seconds, nx=True)
        if ok:
            return True, None
        existing = await get_device_lock_info(tenant_id, platform, device_uid)
        return False, existing
    except Exception:
        return True, None


async def release_device_lock(
    tenant_id: uuid.UUID,
    platform: str,
    device_uid: str,
    *,
    expected_suite_id: str | None = None,
) -> bool:
    """释放统一物理设备锁；指定 expected_suite_id 时执行归属校验防误删其他轮次/模块的新锁"""
    from app.core.redis import redis_client

    if not device_uid or not redis_client:
        return False
    key = device_lock_key(tenant_id, platform, device_uid)
    try:
        if expected_suite_id:
            info = await get_device_lock_info(tenant_id, platform, device_uid)
            if info is None:
                return False
            if str(info.get("suite_id") or "") != str(expected_suite_id):
                return False
        deleted = await redis_client.delete(key)
        return bool(deleted)
    except Exception:
        return False


async def release_suite_ai_dispatch_resources(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    suite_id: uuid.UUID,
    unfinished_reason: str = "Claude 执行会话已结束，该用例尚未回报结果，待续跑或人工接管",
) -> dict[str, Any]:
    """Claude 批量派发终态回调（on_dispatch_finished）：释放本轮真机锁、清空锁标记并收敛遗留 queued/running 项"""
    suite = (
        await db.execute(
            select(ExecutionSuite)
            .where(
                ExecutionSuite.id == suite_id,
                ExecutionSuite.tenant_id == tenant_id,
                ExecutionSuite.is_deleted == False,  # noqa: E712
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if suite is None:
        return {"unlocked": False, "converged_cases": 0}

    unlocked = False
    ctx = dict(suite.target_context_json or {})
    locked_dev = ctx.get("locked_device")
    if isinstance(locked_dev, dict) and locked_dev.get("device_uid"):
        unlocked = await release_device_lock(
            tenant_id,
            str(locked_dev.get("platform") or "android"),
            str(locked_dev.get("device_uid")),
            expected_suite_id=str(suite.id),
        )
        ctx.pop("locked_device", None)
        suite.target_context_json = ctx

    stuck_rows = list(
        (
            await db.execute(
                select(SuiteCase).where(
                    SuiteCase.suite_id == suite.id,
                    SuiteCase.tenant_id == tenant_id,
                    SuiteCase.ai_exec_status.in_(("queued", "running")),
                )
            )
        )
        .scalars()
        .all()
    )
    for sc in stuck_rows:
        sc.ai_exec_status = "error"
        sc.ai_skip_reason = unfinished_reason[:500]

    await db.flush()
    return {"unlocked": unlocked, "converged_cases": len(stuck_rows)}


async def record_stale_ai_callback_ignored(suite_id: uuid.UUID) -> int:
    from app.core.redis import redis_client

    if not redis_client:
        return 0
    try:
        k = stale_ai_callback_key(suite_id)
        val = await redis_client.incr(k)
        await redis_client.expire(k, 86400 * 7)
        return int(val or 0)
    except Exception:
        return 0


async def get_stale_ai_callback_count(suite_id: uuid.UUID) -> int:
    from app.core.redis import redis_client

    if not redis_client:
        return 0
    try:
        raw = await redis_client.get(stale_ai_callback_key(suite_id))
        return int(raw or 0)
    except Exception:
        return 0


# ===================== AI 复核 4 级风险分桶 & 两轮次精准 Diff =====================

def classify_ai_review_bucket(sc: SuiteCase) -> str | None:
    """将待复核 AI 执行项归入 4 级风险桶：conflict > failed > evidence_missing > normal"""
    if (sc.source or "manual") != "ai" or (sc.review_status or "none") != "pending":
        return None
    st = normalize_execution_status(sc.execution_status)
    if st == "not_executed":
        return None
    steps = sc.step_results_json or []
    has_step_fail = any(
        isinstance(s, dict) and normalize_execution_status(s.get("status") or s.get("result")) == "fail"
        for s in steps
    )
    if st == "pass" and has_step_fail:
        return "conflict"
    if st in ("fail", "blocked"):
        return "failed"
    has_evidence = bool(sc.attachments) or any(
        isinstance(s, dict) and bool(s.get("attachments") or s.get("evidence"))
        for s in steps
    )
    if st == "pass" and not has_evidence:
        return "evidence_missing"
    return "normal"


def compute_ai_review_buckets(suite_cases: list[SuiteCase]) -> dict[str, Any]:
    buckets: dict[str, list[dict[str, Any]]] = {
        "conflict": [],
        "failed": [],
        "evidence_missing": [],
        "normal": [],
    }
    unrunnable: list[dict[str, Any]] = []
    for sc in suite_cases:
        if sc.ai_exec_status == "unrunnable" and normalize_execution_status(sc.execution_status) == "not_executed":
            unrunnable.append(
                {
                    "suite_case_id": str(sc.id),
                    "case_id": str(sc.case_id) if sc.case_id else None,
                    "case_number": sc.snap_case_number or "",
                    "title": sc.snap_title or "",
                    "priority": sc.snap_priority or "P2",
                    "ai_skip_reason": sc.ai_skip_reason or "需人工接管执行",
                }
            )
            continue
        b = classify_ai_review_bucket(sc)
        if b is None:
            continue
        buckets[b].append(
            {
                "suite_case_id": str(sc.id),
                "case_id": str(sc.case_id) if sc.case_id else None,
                "case_number": sc.snap_case_number or "",
                "title": sc.snap_title or "",
                "priority": sc.snap_priority or "P2",
                "execution_status": normalize_execution_status(sc.execution_status),
                "remarks": sc.remarks or "",
                "attachments": sc.attachments or [],
                "step_results_json": sc.step_results_json or [],
                "ai_run_id": str(sc.ai_run_id) if sc.ai_run_id else None,
                "bucket": b,
            }
        )
    return {
        "counts": {
            "conflict": len(buckets["conflict"]),
            "failed": len(buckets["failed"]),
            "evidence_missing": len(buckets["evidence_missing"]),
            "normal": len(buckets["normal"]),
            "unrunnable": len(unrunnable),
            "total_pending_review": sum(len(v) for v in buckets.values()),
        },
        "buckets": buckets,
        "unrunnable": unrunnable,
    }


async def compute_suite_compare(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    current_suite_id: uuid.UUID,
    base_suite_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """两轮次精准 Diff 对比（v2.6 默认自动选择同计划同端上一轮作基准）"""
    cur_suite = (
        await db.execute(
            select(ExecutionSuite).where(
                ExecutionSuite.id == current_suite_id,
                ExecutionSuite.tenant_id == tenant_id,
                ExecutionSuite.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if cur_suite is None:
        return {"error": "当前轮次不存在"}

    base_suite: ExecutionSuite | None = None
    if base_suite_id:
        base_suite = (
            await db.execute(
                select(ExecutionSuite).where(
                    ExecutionSuite.id == base_suite_id,
                    ExecutionSuite.tenant_id == tenant_id,
                    ExecutionSuite.is_deleted == False,  # noqa: E712
                )
            )
        ).scalar_one_or_none()
    else:
        # 优先取 parent_suite_id，其次同计划同端上一轮
        if cur_suite.parent_suite_id:
            base_suite = (
                await db.execute(
                    select(ExecutionSuite).where(
                        ExecutionSuite.id == cur_suite.parent_suite_id,
                        ExecutionSuite.tenant_id == tenant_id,
                        ExecutionSuite.is_deleted == False,  # noqa: E712
                    )
                )
            ).scalar_one_or_none()
        if base_suite is None and cur_suite.plan_id:
            base_suite = (
                await db.execute(
                    select(ExecutionSuite)
                    .where(
                        ExecutionSuite.tenant_id == tenant_id,
                        ExecutionSuite.plan_id == cur_suite.plan_id,
                        ExecutionSuite.platform_type == cur_suite.platform_type,
                        ExecutionSuite.id != cur_suite.id,
                        ExecutionSuite.is_deleted == False,  # noqa: E712
                        ExecutionSuite.created_at < cur_suite.created_at,
                    )
                    .order_by(ExecutionSuite.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()

    if base_suite is None:
        return {
            "current_suite": {"id": str(cur_suite.id), "name": cur_suite.name, "round_no": cur_suite.round_no},
            "base_suite": None,
            "summary": {
                "regression": 0,
                "fixed": 0,
                "new": 0,
                "removed": 0,
                "changed": 0,
                "snapshot_changed": 0,
                "incomparable": 0,
                "unchanged": 0,
            },
            "items": [],
        }

    cur_cases = list(
        (
            await db.execute(
                select(SuiteCase).where(SuiteCase.suite_id == cur_suite.id, SuiteCase.tenant_id == tenant_id)
            )
        )
        .scalars()
        .all()
    )
    base_cases = list(
        (
            await db.execute(
                select(SuiteCase).where(SuiteCase.suite_id == base_suite.id, SuiteCase.tenant_id == tenant_id)
            )
        )
        .scalars()
        .all()
    )

    def _key(sc: SuiteCase) -> str:
        cid = str(sc.case_id) if sc.case_id else (sc.snap_case_number or str(sc.id))
        return f"{cid}::{sc.env_label or ''}"

    cur_map = {_key(sc): sc for sc in cur_cases}
    base_map = {_key(sc): sc for sc in base_cases}
    all_keys = list(dict.fromkeys(list(cur_map.keys()) + list(base_map.keys())))

    summary = {
        "regression": 0,
        "fixed": 0,
        "new": 0,
        "removed": 0,
        "changed": 0,
        "snapshot_changed": 0,
        "incomparable": 0,
        "unchanged": 0,
    }
    diff_items: list[dict[str, Any]] = []
    order_rank = {
        "regression": 0,
        "failed": 1,
        "snapshot_changed": 2,
        "changed": 3,
        "incomparable": 4,
        "new": 5,
        "fixed": 6,
        "removed": 7,
        "unchanged": 8,
    }

    for k in all_keys:
        c = cur_map.get(k)
        b = base_map.get(k)
        if c and not b:
            diff_type = "new"
        elif b and not c:
            diff_type = "removed"
        else:
            assert c is not None and b is not None
            cst = normalize_execution_status(c.execution_status)
            bst = normalize_execution_status(b.execution_status)
            c_pending_ai = (c.source == "ai" and c.review_status == "pending")
            b_pending_ai = (b.source == "ai" and b.review_status == "pending")
            snap_diff = (c.snap_title != b.snap_title) or (c.snap_steps != b.snap_steps) or (c.snap_expected != b.snap_expected)
            if c_pending_ai or b_pending_ai:
                diff_type = "incomparable"
            elif bst == "pass" and cst in ("fail", "blocked"):
                diff_type = "regression"
            elif bst in ("fail", "blocked") and cst == "pass":
                diff_type = "fixed"
            elif bst != cst:
                diff_type = "changed"
            elif snap_diff:
                diff_type = "snapshot_changed"
            else:
                diff_type = "unchanged"

        summary[diff_type] += 1
        if diff_type == "unchanged":
            continue
        ref = c or b
        assert ref is not None
        diff_items.append(
            {
                "diff_type": diff_type,
                "suite_case_id": str(c.id) if c else None,
                "case_id": str(ref.case_id) if ref.case_id else None,
                "case_number": ref.snap_case_number or "",
                "title": ref.snap_title or "",
                "priority": ref.snap_priority or "P2",
                "module": ref.snap_module or "",
                "base_status": normalize_execution_status(b.execution_status) if b else None,
                "current_status": normalize_execution_status(c.execution_status) if c else None,
                "remarks": c.remarks if c else (b.remarks if b else ""),
            }
        )

    diff_items.sort(key=lambda x: (order_rank.get(x["diff_type"], 9), x["case_number"]))
    return {
        "current_suite": {"id": str(cur_suite.id), "name": cur_suite.name, "round_no": cur_suite.round_no, "platform_type": cur_suite.platform_type},
        "base_suite": {"id": str(base_suite.id), "name": base_suite.name, "round_no": base_suite.round_no, "platform_type": base_suite.platform_type},
        "summary": summary,
        "items": diff_items,
    }


# ===================== 供 ai_platform MCP 消费的纯服务方法 =====================

async def get_suite_cases_for_ai(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    suite_id: uuid.UUID,
    only_unexecuted: bool = False,
    only_queued: bool = False,
) -> dict[str, Any]:
    suite = (
        await db.execute(
            select(ExecutionSuite).where(
                ExecutionSuite.id == suite_id,
                ExecutionSuite.tenant_id == tenant_id,
                ExecutionSuite.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if suite is None:
        raise ValueError(f"测试轮次/套件不存在: {suite_id}")

    filtered_by_queued = False
    if only_queued:
        q_rows = list(
            (
                await db.execute(
                    select(SuiteCase)
                    .where(
                        SuiteCase.suite_id == suite.id,
                        SuiteCase.tenant_id == tenant_id,
                        SuiteCase.ai_exec_status.in_(("queued", "running")),
                    )
                    .order_by(SuiteCase.created_at)
                )
            )
            .scalars()
            .all()
        )
        if q_rows:
            rows = q_rows
            filtered_by_queued = True
        else:
            stmt = select(SuiteCase).where(SuiteCase.suite_id == suite.id, SuiteCase.tenant_id == tenant_id)
            if only_unexecuted:
                stmt = stmt.where(SuiteCase.execution_status == "not_executed")
            rows = list((await db.execute(stmt.order_by(SuiteCase.created_at))).scalars().all())
    else:
        stmt = select(SuiteCase).where(SuiteCase.suite_id == suite.id, SuiteCase.tenant_id == tenant_id)
        if only_unexecuted:
            stmt = stmt.where(SuiteCase.execution_status == "not_executed")
        rows = list((await db.execute(stmt.order_by(SuiteCase.created_at))).scalars().all())

    return {
        "suite_id": str(suite.id),
        "suite_name": suite.name,
        "platform_type": suite.platform_type,
        "target_context": suite.target_context_json or {},
        "ai_dispatch_generation": int(suite.ai_dispatch_generation or 0),
        "filtered_by_queued": filtered_by_queued,
        "total": len(rows),
        "cases": [
            {
                "suite_case_id": str(sc.id),
                "case_id": str(sc.case_id) if sc.case_id else None,
                "case_number": sc.snap_case_number or "",
                "title": sc.snap_title or "",
                "priority": sc.snap_priority or "P2",
                "module": sc.snap_module or "",
                "precondition": sc.snap_precondition or "",
                "steps": sc.snap_steps or "",
                "steps_json": sc.snap_steps_json or [],
                "expected": sc.snap_expected or "",
                "execution_status": normalize_execution_status(sc.execution_status),
                "ai_exec_status": sc.ai_exec_status,
            }
            for sc in rows
        ],
    }


async def record_ai_execution_result(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    operator_id: uuid.UUID,
    suite_id: uuid.UUID | None,
    target_id: str,
    result: str,
    notes: str = "",
    step_results: list[dict[str, Any]] | None = None,
    attachments: list[Any] | None = None,
    ai_skip_reason: str | None = None,
    dispatch_generation: int | None = None,
    ai_session_id: uuid.UUID | None = None,
    ai_run_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """
    真实持久化 AI 测试执行结论：
    - 强校验 ai_dispatch_generation 防僵尸回包；
    - 支持 result='unrunnable' 标记不可执行转人工接管队列；
    - 强制落 source='ai', review_status='pending' 复核闸门。
    """
    from datetime import datetime, timezone
    from app.models.case_execution import CaseExecutionRecord

    try:
        tid_uuid = uuid.UUID(str(target_id))
    except ValueError as exc:
        raise ValueError(f"无效的 suite_case_id / case_id: {target_id}") from exc

    stmt = select(SuiteCase).where(
        SuiteCase.tenant_id == tenant_id,
        (SuiteCase.id == tid_uuid) | (SuiteCase.case_id == tid_uuid),
    )
    if suite_id is not None:
        stmt = stmt.where(SuiteCase.suite_id == suite_id)
    sc = (await db.execute(stmt.order_by(SuiteCase.updated_at.desc()).limit(1))).scalar_one_or_none()
    if sc is None:
        raise ValueError(f"未找到对应轮次用例项: {target_id}")

    suite = (
        await db.execute(
            select(ExecutionSuite)
            .where(
                ExecutionSuite.id == sc.suite_id,
                ExecutionSuite.tenant_id == tenant_id,
                ExecutionSuite.is_deleted == False,  # noqa: E712
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if suite is None:
        raise ValueError("所属测试轮次不存在")
    if normalize_suite_status(suite.status) == "closed":
        raise ValueError("该测试轮次已结轮锁定，拒绝 AI 写入")

    cur_gen = int(suite.ai_dispatch_generation or 0)
    if cur_gen > 0 and (dispatch_generation is None or int(dispatch_generation) != cur_gen):
        ignored = await record_stale_ai_callback_ignored(suite.id)
        return {
            "recorded": False,
            "ignored_stale": True,
            "stale_ignored_count": ignored,
            "expected_generation": cur_gen,
            "received_generation": dispatch_generation,
            "notice": f"检测到旧派发代次({dispatch_generation} != {cur_gen})或缺失代次的回包，已安全丢弃避免覆写当前任务。",
        }

    # 保护人工已执行或已人工签收确认的结论不被 AI 误覆写
    cur_st_norm = normalize_execution_status(sc.execution_status)
    if cur_st_norm != "not_executed" and (
        (sc.source or "manual") == "manual" or (sc.review_status or "none") == "confirmed"
    ):
        raise ValueError("该用例已由人工执行或已完成人工复核确认，禁止 AI 覆写")

    now = datetime.now(timezone.utc)
    raw_res = str(result or "").strip().lower()
    allowed_ai_results = {"pass", "passed", "executed", "fail", "failed", "blocked", "na", "skip", "skipped", "unrunnable"}
    if raw_res not in allowed_ai_results:
        raise ValueError(f"非法的 AI 执行结果值: {result}，仅支持 pass / fail / blocked / na / unrunnable")
    if raw_res == "unrunnable":
        sc.source = "ai"
        sc.ai_exec_status = "unrunnable"
        sc.ai_skip_reason = (ai_skip_reason or notes or "AI 判定需人工执行").strip()[:1000]
        sc.review_status = "none"
        if ai_session_id:
            sc.ai_session_id = ai_session_id
        if ai_run_id:
            sc.ai_run_id = ai_run_id
        await db.commit()
        return {
            "recorded": True,
            "suite_id": str(suite.id),
            "suite_case_id": str(sc.id),
            "ai_exec_status": "unrunnable",
            "ai_skip_reason": sc.ai_skip_reason,
            "notice": "已标记为 AI 不可执行（unrunnable），自动转入人工接管/复测队列。",
        }

    prev = normalize_execution_status(sc.execution_status)
    norm_res = normalize_execution_status(raw_res)
    sc.execution_status = norm_res
    sc.source = "ai"
    sc.ai_exec_status = "done"
    sc.review_status = "pending"
    sc.executor_id = operator_id
    sc.executed_at = now
    if notes:
        sc.remarks = notes[:2000]
    if step_results is not None:
        sc.step_results_json = step_results
    if attachments:
        existing_atts = list(sc.attachments or [])
        for a in attachments:
            if a not in existing_atts:
                existing_atts.append(a)
        sc.attachments = existing_atts
    if ai_session_id:
        sc.ai_session_id = ai_session_id
    if ai_run_id:
        sc.ai_run_id = ai_run_id

    db.add(
        CaseExecutionRecord(
            tenant_id=tenant_id,
            suite_id=suite.id,
            suite_case_id=sc.id,
            case_id=sc.case_id,
            snap_case_number=sc.snap_case_number,
            snap_title=sc.snap_title,
            from_status=prev,
            to_status=norm_res,
            result=norm_res,
            step_results_json=step_results,
            comments=f"[AI 待复核] {notes}"[:2000] if notes else "[AI 待复核]",
            attachments=sc.attachments or [],
            executor_id=operator_id,
            executed_at=now,
        )
    )
    if normalize_suite_status(suite.status) in ("waiting_build", "pending"):
        suite.status = "in_progress"
    await db.commit()
    return {
        "recorded": True,
        "suite_id": str(suite.id),
        "suite_case_id": str(sc.id),
        "source": "ai",
        "review_status": "pending",
        "execution_status": norm_res,
        "risk_bucket": classify_ai_review_bucket(sc),
        "notice": "结果已持久化并标记为 AI 待人工复核（review_status=pending），请测试负责人在执行台人工签收。",
    }


async def attach_suite_case_evidence(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    suite_case_id: uuid.UUID,
    attachment: dict[str, Any] | str,
) -> dict[str, Any]:
    url_val = attachment.get("url", "") if isinstance(attachment, dict) else str(attachment or "")
    url_clean = str(url_val).strip()
    if not (
        url_clean.startswith("/media/")
        or url_clean.startswith("/static/")
        or url_clean.startswith("https://")
        or url_clean.startswith("http://")
    ):
        raise ValueError("非法的证据附件 URL（仅允许 /media/、/static/ 或 http(s):// 地址）")

    sc = (
        await db.execute(
            select(SuiteCase).where(SuiteCase.id == suite_case_id, SuiteCase.tenant_id == tenant_id)
        )
    ).scalar_one_or_none()
    if sc is None:
        raise ValueError(f"轮次用例项不存在: {suite_case_id}")
    suite = (
        await db.execute(
            select(ExecutionSuite).where(
                ExecutionSuite.id == sc.suite_id,
                ExecutionSuite.tenant_id == tenant_id,
                ExecutionSuite.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if suite is None:
        raise ValueError("所属测试轮次不存在")
    if normalize_suite_status(suite.status) == "closed":
        raise ValueError("该测试轮次已结轮锁定，无法追加证据附件")
    atts = list(sc.attachments or [])
    atts.append(attachment)
    sc.attachments = atts
    await db.commit()
    return {"suite_case_id": str(sc.id), "attachments_count": len(atts), "attachment": attachment}


_MCP_EVIDENCE_ALLOWED_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".txt", ".log", ".json", ".har", ".pdf"}
_MCP_EVIDENCE_MAX_BYTES = 10 * 1024 * 1024


async def save_and_attach_suite_case_evidence(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    suite_case_id: uuid.UUID,
    url: str | None = None,
    content_base64: str | None = None,
    content_text: str | None = None,
    filename: str | None = None,
    name: str | None = None,
    kind: str = "screenshot",
) -> dict[str, Any]:
    """
    支持 Claude MCP 直接上传真实证据文件（base64 图片 / 文本日志）落盘到 /media/test-evidence/ 并挂载至轮次用例，
    同时兼容已有安全 URL 挂载。
    """
    import base64
    from datetime import datetime, timezone
    import os

    final_url = (url or "").strip()
    display_name = (name or filename or "evidence").strip()

    if content_base64 or content_text is not None:
        raw_fn = (filename or name or ("evidence.png" if content_base64 else "evidence.log")).strip()
        ext = os.path.splitext(raw_fn)[1].lower()
        if not ext:
            ext = ".png" if content_base64 else ".log"
        if ext not in _MCP_EVIDENCE_ALLOWED_EXTS:
            raise ValueError(f"不支持的证据文件扩展名: {ext}")

        if content_base64:
            b64_clean = content_base64.strip()
            if "," in b64_clean and b64_clean.lower().startswith("data:"):
                b64_clean = b64_clean.split(",", 1)[1]
            try:
                raw_bytes = base64.b64decode(b64_clean, validate=True)
            except Exception as exc:
                raise ValueError(f"content_base64 解码失败: {exc}") from exc
        else:
            raw_bytes = str(content_text or "").encode("utf-8")

        if len(raw_bytes) == 0:
            raise ValueError("证据内容为空")
        if len(raw_bytes) > _MCP_EVIDENCE_MAX_BYTES:
            raise ValueError("单个证据文件超过 10MB 限制")

        month_dir = datetime.now(timezone.utc).strftime("%Y%m")
        rel_dir = os.path.join("media", "test-evidence", month_dir)
        os.makedirs(rel_dir, exist_ok=True)
        safe_name = f"{uuid.uuid4().hex}{ext}"
        full_path = os.path.join(rel_dir, safe_name)
        with open(full_path, "wb") as fp:
            fp.write(raw_bytes)
        final_url = f"/media/test-evidence/{month_dir}/{safe_name}"
        display_name = raw_fn

    if not final_url:
        raise ValueError("必须提供 url、content_base64 或 content_text 之一")

    return await attach_suite_case_evidence(
        db,
        tenant_id=tenant_id,
        suite_case_id=suite_case_id,
        attachment={"name": display_name, "url": final_url, "kind": kind or "screenshot"},
    )


async def create_round_from_ai_draft(
    db: AsyncSession,
    *,
    actor: Any,
    name: str,
    plan_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    platform_type: str = "web",
    suite_kind: str = "regression",
    case_ids: list[uuid.UUID] | None = None,
    target_context_json: dict[str, Any] | None = None,
    auto_commit: bool = True,
) -> dict[str, Any]:
    """经 AIIntent 人工确认后创建测试轮次并固化快照（严格租户归属校验，支持调用方统一事务提交）"""
    from app.models.project import Project
    from app.modules.test_management.api.execution_suites import _build_snapshot_fields, _next_suite_id
    from app.modules.test_management.models import TMTestPlan

    if plan_id is not None:
        plan_obj = (
            await db.execute(
                select(TMTestPlan).where(
                    TMTestPlan.id == plan_id,
                    TMTestPlan.tenant_id == actor.tenant_id,
                    TMTestPlan.is_deleted == False,  # noqa: E712
                )
            )
        ).scalar_one_or_none()
        if plan_obj is None:
            raise ValueError("目标测试计划不存在或无权访问")
        if project_id is None:
            project_id = plan_obj.project_id

    if project_id is not None:
        proj_obj = (
            await db.execute(
                select(Project.id).where(
                    Project.id == project_id,
                    Project.tenant_id == actor.tenant_id,
                    Project.is_deleted == False,  # noqa: E712
                )
            )
        ).scalar_one_or_none()
        if proj_obj is None:
            raise ValueError("目标项目不存在或无权访问")

    next_sid = await _next_suite_id(db)
    round_no = 1
    plat = (platform_type or "web").strip().lower()
    if plan_id:
        max_r = (
            await db.execute(
                select(func.max(ExecutionSuite.round_no)).where(
                    ExecutionSuite.tenant_id == actor.tenant_id,
                    ExecutionSuite.plan_id == plan_id,
                    ExecutionSuite.platform_type == plat,
                    ExecutionSuite.is_deleted == False,  # noqa: E712
                )
            )
        ).scalar()
        round_no = int(max_r or 0) + 1

    suite = ExecutionSuite(
        tenant_id=actor.tenant_id,
        suite_id=next_sid,
        name=name[:200],
        project_id=project_id,
        plan_id=plan_id,
        round_no=round_no,
        suite_kind=suite_kind,
        platform_type=platform_type or "web",
        target_context_json=target_context_json,
        status="pending",
        owner_id=actor.id,
        responsible_person_id=actor.id,
        created_by_id=actor.id,
    )
    db.add(suite)
    await db.flush()

    added = 0
    if case_ids:
        cases = list(
            (
                await db.execute(
                    select(TestCase).where(
                        TestCase.tenant_id == actor.tenant_id,
                        TestCase.is_deleted == False,  # noqa: E712
                        TestCase.id.in_(case_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        cmap = {c.id: c for c in cases}
        seen: set[uuid.UUID] = set()
        for cid in case_ids:
            if cid in seen or cid not in cmap:
                continue
            seen.add(cid)
            tc = cmap[cid]
            db.add(
                SuiteCase(
                    tenant_id=actor.tenant_id,
                    suite_id=suite.id,
                    case_id=tc.id,
                    execution_status="not_executed",
                    **_build_snapshot_fields(tc),
                )
            )
            added += 1

    if auto_commit:
        await db.commit()
    else:
        await db.flush()
    return {
        "suite_id": str(suite.id),
        "name": suite.name,
        "round_no": suite.round_no,
        "platform_type": suite.platform_type,
        "case_count": added,
        "url_path": f"/testing/suites/{suite.id}",
    }


async def get_version_full_quality_metrics(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    version_id: uuid.UUID,
) -> dict[str, Any]:
    """
    供 projects 版本发布质量门禁与「测试与发布」Tab 消费的完整测试质量聚合：
    含手工用例执行率/通过率/阻塞/AI待复核、关联测试计划与多端轮次、自测准入单状态、最新已签发测试报告结论。
    """
    from app.modules.test_management.models import TMSelfTest, TMTestReport

    base = await get_version_test_gate_metrics(db, tenant_id=tenant_id, version_id=version_id)
    suites, matched_plans = await _find_suites_for_version(db, tenant_id=tenant_id, version_id=version_id)
    suite_ids = [s.id for s in suites]
    stats_map = await compute_suites_statistics_batch(db, tenant_id=tenant_id, suite_ids=suite_ids)
    ai_pending_review = int(base.get("ai_pending_passed", 0) or 0)

    # 研发自测单状态
    self_tests = list(
        (
            await db.execute(
                select(TMSelfTest)
                .where(
                    TMSelfTest.tenant_id == tenant_id,
                    TMSelfTest.is_deleted == False,  # noqa: E712
                    TMSelfTest.version_id == version_id,
                )
                .order_by(TMSelfTest.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    self_test_accepted = bool(self_tests) and all(st.status == "accepted" for st in self_tests)

    # 最新已签发测试报告
    latest_report = (
        await db.execute(
            select(TMTestReport)
            .where(
                TMTestReport.tenant_id == tenant_id,
                TMTestReport.is_deleted == False,  # noqa: E712
                TMTestReport.version_id == version_id,
                TMTestReport.status == "published",
            )
            .order_by(TMTestReport.published_at.desc(), TMTestReport.created_at.desc())
            .limit(1)
        )
    ).scalars().first()

    return {
        **base,
        "ai_pending_review": ai_pending_review,
        "plan_count": len(matched_plans),
        "plans": [
            {
                "id": str(p.id),
                "plan_code": p.plan_code,
                "name": p.name,
                "status": p.status,
                "start_at": p.start_at.isoformat() if p.start_at else None,
                "end_at": p.end_at.isoformat() if p.end_at else None,
                "actual_start_at": p.actual_start_at.isoformat() if p.actual_start_at else None,
                "actual_end_at": p.actual_end_at.isoformat() if p.actual_end_at else None,
            }
            for p in matched_plans
        ],
        "suites": [
            {
                "id": str(s.id),
                "plan_id": str(s.plan_id) if getattr(s, "plan_id", None) else None,
                "name": s.name,
                "round_no": getattr(s, "round_no", 1),
                "platform_type": getattr(s, "platform_type", "web"),
                "status": normalize_suite_status(s.status),
                "responsible_name": (
                    (s.responsible_person.full_name or s.responsible_person.username)
                    if getattr(s, "responsible_person", None)
                    else None
                ),
                "start_at": s.start_at.isoformat() if getattr(s, "start_at", None) else None,
                "end_at": s.end_at.isoformat() if getattr(s, "end_at", None) else None,
                "actual_start_at": s.actual_start_at.isoformat() if getattr(s, "actual_start_at", None) else None,
                "actual_end_at": s.actual_end_at.isoformat() if getattr(s, "actual_end_at", None) else None,
                "stats": stats_map.get(s.id, {}),
            }
            for s in suites
        ],
        "self_tests": [
            {
                "id": str(st.id),
                "code": st.self_test_code,
                "name": st.name,
                "status": st.status,
                "platform_type": st.platform_type,
                "reject_count": st.reject_count,
            }
            for st in self_tests
        ],
        "self_test_count": len(self_tests),
        "self_test_accepted": self_test_accepted,
        "latest_report": (
            {
                "id": str(latest_report.id),
                "report_code": latest_report.report_code,
                "title": latest_report.title,
                "release_decision": latest_report.release_decision,
                "published_at": latest_report.published_at.isoformat() if latest_report.published_at else None,
            }
            if latest_report
            else None
        ),
    }


async def get_project_master_plan_testing_track(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    version_ids: list[uuid.UUID] | None = None,
) -> dict[str, Any]:
    """
    供 projects「综合计划三轨甘特」拉取测试计划轨数据（只读展示）：
    按 TMTestPlan.project_id == project_id OR version_ids 命中本项目版本联合去重拉取，
    同时装配每个测试计划下的研发自测单与多端轮次（含计划/实际起止时间、负责人与通过率）。
    """
    from sqlalchemy.orm import selectinload
    from app.models.user import User
    from app.modules.test_management.models import TMSelfTest, TMTestPlan, TMTestReport

    ver_str_set = {str(v) for v in (version_ids or [])}
    plan_filter = TMTestPlan.project_id == project_id
    if ver_str_set:
        plan_filter = or_(
            plan_filter,
            func.jsonb_exists_any(TMTestPlan.version_ids, cast(list(ver_str_set), PG_ARRAY(Text))),
        )
    matched_plans = list(
        (
            await db.execute(
                select(TMTestPlan)
                .where(
                    TMTestPlan.tenant_id == tenant_id,
                    TMTestPlan.is_deleted == False,  # noqa: E712
                    plan_filter,
                )
                .order_by(TMTestPlan.start_at.asc().nullslast(), TMTestPlan.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    plan_ids = [p.id for p in matched_plans]

    owner_ids = {p.owner_id for p in matched_plans if p.owner_id}
    owner_map: dict[uuid.UUID, str] = {}
    if owner_ids:
        urows = (await db.execute(select(User.id, User.full_name, User.username).where(User.id.in_(owner_ids)))).all()
        owner_map = {uid: (fn or un) for uid, fn, un in urows}

    suites: list[ExecutionSuite] = []
    if plan_ids:
        suites = list(
            (
                await db.execute(
                    select(ExecutionSuite)
                    .where(
                        ExecutionSuite.tenant_id == tenant_id,
                        ExecutionSuite.is_deleted == False,  # noqa: E712
                        ExecutionSuite.plan_id.in_(plan_ids),
                    )
                    .options(selectinload(ExecutionSuite.responsible_person))
                    .order_by(ExecutionSuite.round_no.asc(), ExecutionSuite.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
    suite_ids = [s.id for s in suites]
    stats_map = await compute_suites_statistics_batch(db, tenant_id=tenant_id, suite_ids=suite_ids)
    suites_by_plan: dict[uuid.UUID, list[ExecutionSuite]] = {}
    for s in suites:
        if s.plan_id:
            suites_by_plan.setdefault(s.plan_id, []).append(s)

    self_tests = list(
        (
            await db.execute(
                select(TMSelfTest).where(
                    TMSelfTest.tenant_id == tenant_id,
                    TMSelfTest.is_deleted == False,  # noqa: E712
                    (TMSelfTest.project_id == project_id)
                    | (TMSelfTest.plan_id.in_(plan_ids) if plan_ids else False),
                )
            )
        )
        .scalars()
        .all()
    )
    st_by_plan: dict[uuid.UUID, list[TMSelfTest]] = {}
    for st in self_tests:
        if st.plan_id:
            st_by_plan.setdefault(st.plan_id, []).append(st)

    reports = list(
        (
            await db.execute(
                select(TMTestReport)
                .where(
                    TMTestReport.tenant_id == tenant_id,
                    TMTestReport.is_deleted == False,  # noqa: E712
                    (TMTestReport.project_id == project_id)
                    | (TMTestReport.plan_id.in_(plan_ids) if plan_ids else False),
                )
                .order_by(TMTestReport.created_at.desc())
            )
        )
        .scalars()
        .all()
    )

    plan_items: list[dict[str, Any]] = []
    all_project_suite_ids: list[uuid.UUID] = []
    today_d = date.today()
    for p in matched_plans:
        p_suites = suites_by_plan.get(p.id, [])
        p_sids = [s.id for s in p_suites]
        all_project_suite_ids.extend(p_sids)
        p_dedup = await compute_deduped_latest_statistics(db, tenant_id=tenant_id, suite_ids=p_sids)
        p_tot = p_dedup["total"]
        p_exec_rate = p_dedup["execution_rate"]
        p_pass_rate = p_dedup["pass_rate"]
        p_failed = int(p_dedup.get("failed", 0) or 0)
        p_blocked = int(p_dedup.get("blocked", 0) or 0)

        # 若计划未填计划/实际起止，按子轮次派生
        p_start = p.start_at
        p_end = p.end_at
        p_act_start = p.actual_start_at
        p_act_end = p.actual_end_at
        if not p_start:
            cands = [s.start_at for s in p_suites if getattr(s, "start_at", None)]
            if cands:
                p_start = min(cands)
        if not p_end:
            cands = [s.end_at for s in p_suites if getattr(s, "end_at", None)]
            if cands:
                p_end = max(cands)
        if not p_act_start:
            cands = [s.actual_start_at for s in p_suites if getattr(s, "actual_start_at", None)]
            if cands:
                p_act_start = min(cands)
        if not p_act_end and p_suites and all(normalize_suite_status(s.status) == "closed" for s in p_suites):
            cands = [s.actual_end_at for s in p_suites if getattr(s, "actual_end_at", None)]
            if cands:
                p_act_end = max(cands)

        round_items: list[dict[str, Any]] = []
        max_round_delay = 0
        for s in p_suites:
            st_norm = normalize_suite_status(s.status)
            r_end_d = s.end_at.date() if getattr(s, "end_at", None) else None
            r_delay = max(0, (today_d - r_end_d).days) if (r_end_d and st_norm != "closed" and today_d > r_end_d) else 0
            if r_delay > max_round_delay:
                max_round_delay = r_delay
            round_items.append(
                {
                    "id": str(s.id),
                    "name": s.name,
                    "round_no": getattr(s, "round_no", 1),
                    "platform_type": getattr(s, "platform_type", "web"),
                    "status": st_norm,
                    "milestone_id": str(s.milestone_id) if getattr(s, "milestone_id", None) else None,
                    "sprint_id": str(s.sprint_id) if getattr(s, "sprint_id", None) else None,
                    "requirement_ids": [str(x) for x in (getattr(s, "requirement_ids", None) or [])],
                    "estimated_hours": float(s.estimated_hours) if getattr(s, "estimated_hours", None) is not None else None,
                    "owner_id": str(s.responsible_person_id) if getattr(s, "responsible_person_id", None) else None,
                    "owner_name": (
                        (s.responsible_person.full_name or s.responsible_person.username)
                        if getattr(s, "responsible_person", None)
                        else None
                    ),
                    "planned_start": s.start_at.date().isoformat() if getattr(s, "start_at", None) else None,
                    "planned_end": r_end_d.isoformat() if r_end_d else None,
                    "actual_start": s.actual_start_at.date().isoformat() if getattr(s, "actual_start_at", None) else None,
                    "actual_end": s.actual_end_at.date().isoformat() if getattr(s, "actual_end_at", None) else None,
                    "execution_rate": stats_map.get(s.id, {}).get("execution_rate", 0.0),
                    "pass_rate": stats_map.get(s.id, {}).get("pass_rate", 0.0),
                    "failed": stats_map.get(s.id, {}).get("failed", 0),
                    "blocked": stats_map.get(s.id, {}).get("blocked", 0),
                    "delay_days": r_delay,
                    "total_cases": stats_map.get(s.id, {}).get("total", 0),
                }
            )

        p_end_d = p_end.date() if p_end else None
        p_delay = max(
            max_round_delay,
            max(0, (today_d - p_end_d).days)
            if (p_end_d and p.status not in ("completed", "archived") and today_d > p_end_d)
            else 0,
        )

        plan_items.append(
            {
                "id": str(p.id),
                "code": p.plan_code,
                "name": p.name,
                "status": p.status,
                "version_ids": [str(x) for x in (p.version_ids or [])],
                "milestone_id": str(p.milestone_id) if getattr(p, "milestone_id", None) else None,
                "sprint_id": str(p.sprint_id) if getattr(p, "sprint_id", None) else None,
                "requirement_ids": [str(x) for x in (getattr(p, "requirement_ids", None) or [])],
                "estimated_hours": float(p.estimated_hours) if getattr(p, "estimated_hours", None) is not None else None,
                "owner_id": str(p.owner_id) if p.owner_id else None,
                "owner_name": owner_map.get(p.owner_id) if p.owner_id else None,
                "planned_start": p_start.date().isoformat() if p_start else None,
                "planned_end": p_end_d.isoformat() if p_end_d else None,
                "actual_start": p_act_start.date().isoformat() if p_act_start else None,
                "actual_end": p_act_end.date().isoformat() if p_act_end else None,
                "execution_rate": p_exec_rate,
                "pass_rate": p_pass_rate,
                "failed": p_failed,
                "blocked": p_blocked,
                "delay_days": p_delay,
                "total_cases": p_tot,
                "self_tests": [
                    {
                        "id": str(st.id),
                        "code": st.self_test_code,
                        "name": st.name,
                        "status": st.status,
                        "platform_type": st.platform_type,
                        "requirement_ids": [str(x) for x in (getattr(st, "requirement_ids", None) or [])],
                        "created_at": st.created_at.date().isoformat() if st.created_at else None,
                        "accepted_at": st.accepted_at.date().isoformat() if st.accepted_at else None,
                    }
                    for st in st_by_plan.get(p.id, [])
                ],
                "rounds": round_items,
            }
        )

    proj_dedup = await compute_deduped_latest_statistics(db, tenant_id=tenant_id, suite_ids=all_project_suite_ids)
    return {
        "plan_count": len(plan_items),
        "total_cases": proj_dedup["total"],
        "execution_rate": proj_dedup["execution_rate"],
        "pass_rate": proj_dedup["pass_rate"],
        "plans": plan_items,
        "reports_count": len(reports),
        "latest_report": (
            {
                "id": str(reports[0].id),
                "code": reports[0].report_code,
                "title": reports[0].title,
                "status": reports[0].status,
                "release_decision": reports[0].release_decision,
            }
            if reports
            else None
        ),
    }


async def get_projects_test_summary_batch(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_ids: list[uuid.UUID],
) -> dict[uuid.UUID, dict[str, Any]]:
    """批量统计多个项目的测试计划数与执行/通过率（供项目列表刷新快照，零 N+1）"""
    from app.modules.test_management.models import TMTestPlan

    out: dict[uuid.UUID, dict[str, Any]] = {
        pid: {"plan_count": 0, "execution_rate": 0.0, "pass_rate": 0.0, "total_cases": 0}
        for pid in project_ids
    }
    if not project_ids:
        return out

    plans = list(
        (
            await db.execute(
                select(TMTestPlan.id, TMTestPlan.project_id).where(
                    TMTestPlan.tenant_id == tenant_id,
                    TMTestPlan.is_deleted == False,  # noqa: E712
                    TMTestPlan.project_id.in_(project_ids),
                )
            )
        ).all()
    )
    plan_to_proj = {pid_plan: proj_id for pid_plan, proj_id in plans if proj_id}
    for proj_id in plan_to_proj.values():
        out[proj_id]["plan_count"] += 1

    suite_scope = ExecutionSuite.project_id.in_(project_ids)
    if plan_to_proj:
        suite_scope = or_(suite_scope, ExecutionSuite.plan_id.in_(list(plan_to_proj.keys())))

    suites = list(
        (
            await db.execute(
                select(
                    ExecutionSuite.id,
                    ExecutionSuite.project_id,
                    ExecutionSuite.plan_id,
                    ExecutionSuite.round_no,
                    ExecutionSuite.platform_type,
                    ExecutionSuite.created_at,
                ).where(
                    ExecutionSuite.tenant_id == tenant_id,
                    ExecutionSuite.is_deleted == False,  # noqa: E712
                    suite_scope,
                )
            )
        ).all()
    )
    if not suites:
        return out

    suite_meta: dict[uuid.UUID, tuple[uuid.UUID, str, tuple[int, float, str]]] = {}
    for sid, s_proj_id, s_plan_id, r_no, p_type, c_at in suites:
        target_pid = s_proj_id or plan_to_proj.get(s_plan_id)
        if target_pid not in out:
            continue
        ts = c_at.timestamp() if c_at else 0.0
        suite_meta[sid] = (target_pid, (p_type or "web").lower(), (int(r_no or 1), ts, str(sid)))

    if not suite_meta:
        return out

    sc_rows = (
        await db.execute(
            select(
                SuiteCase.suite_id,
                SuiteCase.case_id,
                SuiteCase.snap_case_number,
                SuiteCase.snap_title,
                SuiteCase.env_label,
                SuiteCase.execution_status,
                SuiteCase.source,
                SuiteCase.review_status,
            ).where(
                SuiteCase.tenant_id == tenant_id,
                SuiteCase.suite_id.in_(list(suite_meta.keys())),
            )
        )
    ).all()

    latest_per_proj: dict[uuid.UUID, dict[tuple[str, str, str], tuple[tuple[int, float, str], Any, Any, Any]]] = {
        pid: {} for pid in project_ids
    }
    for sid, cid, s_num, s_title, env_k, raw_st, src, rev in sc_rows:
        meta = suite_meta.get(sid)
        if not meta:
            continue
        t_pid, plat, ord_tuple = meta
        case_key = str(cid) if cid else f"snap:{(s_num or '').strip()}:{(s_title or '').strip()}"
        d_key = (plat, case_key, (env_k or "").strip())
        p_dict = latest_per_proj[t_pid]
        prev = p_dict.get(d_key)
        if prev is None or ord_tuple >= prev[0]:
            p_dict[d_key] = (ord_tuple, raw_st, src, rev)

    for pid, p_dict in latest_per_proj.items():
        if not p_dict:
            continue
        tot = len(p_dict)
        passed = 0
        not_ex = 0
        na_dep = 0
        for _, raw_st, src, rev in p_dict.values():
            st = normalize_execution_status(raw_st)
            if st == "pass":
                if not ((src or "manual") == "ai" and (rev or "none") == "pending"):
                    passed += 1
            elif st in ("na", "deprecated"):
                na_dep += 1
            elif st == "not_executed":
                not_ex += 1
        eff = max(tot - na_dep, 0)
        out[pid]["total_cases"] = tot
        out[pid]["execution_rate"] = round(((tot - not_ex) / tot) * 100, 1) if tot > 0 else 0.0
        out[pid]["pass_rate"] = round((passed / eff) * 100, 1) if eff > 0 else 0.0
    return out


async def get_test_report_brief(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    report_id: uuid.UUID,
) -> dict[str, Any] | None:
    """跨模块门面：按 report_id 查询测试报告所属项目与标题（供 projects 自动化规则消费，零直查内部表）"""
    from app.modules.test_management.models import TMTestReport

    rep = (
        await db.execute(
            select(TMTestReport).where(
                TMTestReport.id == report_id,
                TMTestReport.tenant_id == tenant_id,
                TMTestReport.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if not rep:
        return None
    return {
        "id": str(rep.id),
        "project_id": rep.project_id,
        "title": rep.title,
        "release_decision": rep.release_decision,
    }


async def get_milestone_bound_testing_progress_batch(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    milestone_ids: list[uuid.UUID],
    gate_bindings: dict[uuid.UUID, dict[str, Any]] | None = None,
) -> dict[uuid.UUID, dict[str, Any]]:
    """
    批量解析里程碑节点绑定的测试轮次 / 测试计划真实进度（v2.5 消灭节点进度死卡 30%）：
    同时识别 ExecutionSuite.milestone_id、TMTestPlan.milestone_id 与 milestone.gate_binding_json.{suite_id,test_plan_id}。
    """
    from app.modules.test_management.models import TMTestPlan

    if not milestone_ids:
        return {}
    bindings = gate_bindings or {}
    bound_suite_ids: set[uuid.UUID] = set()
    bound_plan_ids: set[uuid.UUID] = set()
    for b in bindings.values():
        if not isinstance(b, dict):
            continue
        for sk in ("suite_id", "round_id"):
            if b.get(sk):
                try:
                    bound_suite_ids.add(uuid.UUID(str(b[sk])))
                except ValueError:
                    pass
        if b.get("test_plan_id"):
            try:
                bound_plan_ids.add(uuid.UUID(str(b["test_plan_id"])))
            except ValueError:
                pass

    from sqlalchemy import or_

    plan_conds = [TMTestPlan.milestone_id.in_(milestone_ids)]
    if bound_plan_ids:
        plan_conds.append(TMTestPlan.id.in_(list(bound_plan_ids)))
    plans = list(
        (
            await db.execute(
                select(TMTestPlan).where(
                    TMTestPlan.tenant_id == tenant_id,
                    TMTestPlan.is_deleted == False,  # noqa: E712
                    or_(*plan_conds),
                )
            )
        )
        .scalars()
        .all()
    )
    all_plan_ids = {p.id for p in plans} | bound_plan_ids

    suite_conds = [ExecutionSuite.milestone_id.in_(milestone_ids)]
    if bound_suite_ids:
        suite_conds.append(ExecutionSuite.id.in_(list(bound_suite_ids)))
    if all_plan_ids:
        suite_conds.append(ExecutionSuite.plan_id.in_(list(all_plan_ids)))

    suites = list(
        (
            await db.execute(
                select(ExecutionSuite).where(
                    ExecutionSuite.tenant_id == tenant_id,
                    ExecutionSuite.is_deleted == False,  # noqa: E712
                    or_(*suite_conds),
                )
            )
        )
        .scalars()
        .all()
    )
    stats_map = await compute_suites_statistics_batch(db, tenant_id=tenant_id, suite_ids=[s.id for s in suites])
    plan_by_id = {p.id: p for p in plans}
    suite_by_id = {s.id: s for s in suites}

    out: dict[uuid.UUID, dict[str, Any]] = {}
    for mid in milestone_ids:
        b = bindings.get(mid) or {}
        direct_suites = [s for s in suites if getattr(s, "milestone_id", None) == mid]
        if not direct_suites and isinstance(b, dict):
            raw_sid = b.get("suite_id") or b.get("round_id")
            if raw_sid:
                try:
                    sobj = suite_by_id.get(uuid.UUID(str(raw_sid)))
                    if sobj:
                        direct_suites = [sobj]
                except ValueError:
                    pass

        matched_plan = next((p for p in plans if getattr(p, "milestone_id", None) == mid), None)
        if matched_plan is None and isinstance(b, dict) and b.get("test_plan_id"):
            try:
                matched_plan = plan_by_id.get(uuid.UUID(str(b["test_plan_id"])))
            except ValueError:
                pass
        if matched_plan is None and direct_suites and direct_suites[0].plan_id:
            matched_plan = plan_by_id.get(direct_suites[0].plan_id)

        target_suites = direct_suites or (
            [s for s in suites if s.plan_id == matched_plan.id] if matched_plan else []
        )
        if not target_suites and not matched_plan:
            continue

        if len(target_suites) > 1:
            dedup_m = await compute_deduped_latest_statistics(
                db, tenant_id=tenant_id, suite_ids=[s.id for s in target_suites]
            )
            tot = int(dedup_m["total"])
            exec_rate = round(float(dedup_m["execution_rate"]))
            pass_rate = float(dedup_m["pass_rate"])
        else:
            tot = sum(int(stats_map.get(s.id, {}).get("total", 0) or 0) for s in target_suites)
            not_ex = sum(int(stats_map.get(s.id, {}).get("not_executed", 0) or 0) for s in target_suites)
            passed = sum(int(stats_map.get(s.id, {}).get("passed", 0) or 0) for s in target_suites)
            na = sum(int(stats_map.get(s.id, {}).get("na", 0) or 0) for s in target_suites)
            dep = sum(int(stats_map.get(s.id, {}).get("deprecated", 0) or 0) for s in target_suites)
            eff = max(tot - na - dep, 0)
            exec_rate = round(((tot - not_ex) / tot) * 100) if tot > 0 else 0
            pass_rate = round((passed / eff) * 100, 1) if eff > 0 else 0.0
        all_closed = bool(target_suites) and all(normalize_suite_status(s.status) == "closed" for s in target_suites)
        primary_suite = direct_suites[0] if direct_suites else (target_suites[0] if len(target_suites) == 1 else None)

        out[mid] = {
            "instantiated": True,
            "test_plan_id": str(matched_plan.id) if matched_plan else (str(primary_suite.plan_id) if primary_suite and primary_suite.plan_id else None),
            "test_plan_code": matched_plan.plan_code if matched_plan else None,
            "test_plan_name": matched_plan.name if matched_plan else None,
            "suite_id": str(primary_suite.id) if primary_suite else None,
            "suite_name": primary_suite.name if primary_suite else None,
            "round_no": primary_suite.round_no if primary_suite else None,
            "total_cases": tot,
            "execution_rate": 100 if all_closed else exec_rate,
            "pass_rate": pass_rate,
            "all_closed": all_closed,
        }
    return out


async def get_member_testing_workload_matrix(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_ids: list[uuid.UUID],
) -> dict[uuid.UUID, dict[str, Any]]:
    """
    聚合每位测试成员在活跃项目未结轮测试轮次中的真实待测负载（v2.5 修复热力图测试人员 0 负荷失真）：
    - 未执行用例数（优先按 SuiteCase.assignee_id 归属，未指派用例归属轮次 responsible_person_id/owner_id）
    - 待测折算工时（若轮次填了 estimated_hours 按剩余比例分摊，否则按 0.1h/条即 10条/小时保守折算）
    - 待验收研发自测单数（submitted 态）
    """
    from app.modules.test_management.models import TMSelfTest, TMTestPlan

    if not project_ids:
        return {}
    suites = list(
        (
            await db.execute(
                select(ExecutionSuite).where(
                    ExecutionSuite.tenant_id == tenant_id,
                    ExecutionSuite.is_deleted == False,  # noqa: E712
                    ExecutionSuite.project_id.in_(project_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    active_suites = [s for s in suites if normalize_suite_status(s.status) != "closed"]
    out: dict[uuid.UUID, dict[str, Any]] = {}

    def _bucket(uid: uuid.UUID) -> dict[str, Any]:
        return out.setdefault(
            uid,
            {"pending_cases": 0, "testing_hours": 0.0, "pending_self_tests": 0, "by_project": {}},
        )

    def _p_bucket(b: dict[str, Any], pid: uuid.UUID) -> dict[str, Any]:
        return b["by_project"].setdefault(
            str(pid),
            {"pending_cases": 0, "testing_hours": 0.0, "pending_self_tests": 0},
        )

    if active_suites:
        suite_map = {s.id: s for s in active_suites}
        sc_rows = (
            await db.execute(
                select(
                    SuiteCase.suite_id,
                    SuiteCase.assignee_id,
                    SuiteCase.execution_status,
                    func.count(SuiteCase.id),
                )
                .where(
                    SuiteCase.tenant_id == tenant_id,
                    SuiteCase.suite_id.in_(list(suite_map.keys())),
                )
                .group_by(SuiteCase.suite_id, SuiteCase.assignee_id, SuiteCase.execution_status)
            )
        ).all()

        suite_totals: dict[uuid.UUID, int] = {}
        pending_rows: list[tuple[uuid.UUID, uuid.UUID | None, int]] = []
        for sid, aid, raw_st, cnt in sc_rows:
            n = int(cnt or 0)
            suite_totals[sid] = suite_totals.get(sid, 0) + n
            if normalize_execution_status(raw_st) == "not_executed":
                pending_rows.append((sid, aid, n))

        for sid, aid, p_cnt in pending_rows:
            s_obj = suite_map.get(sid)
            if not s_obj or not s_obj.project_id:
                continue
            target_uid = aid or s_obj.responsible_person_id or s_obj.owner_id
            if not target_uid:
                continue
            tot_in_suite = max(1, suite_totals.get(sid, p_cnt))
            if getattr(s_obj, "estimated_hours", None):
                hrs = round(float(s_obj.estimated_hours) * (p_cnt / tot_in_suite), 1)
            else:
                hrs = round(p_cnt * 0.1, 1)
            b = _bucket(target_uid)
            pb = _p_bucket(b, s_obj.project_id)
            b["pending_cases"] += p_cnt
            b["testing_hours"] = round(b["testing_hours"] + hrs, 1)
            pb["pending_cases"] += p_cnt
            pb["testing_hours"] = round(pb["testing_hours"] + hrs, 1)

    # 待验收研发自测单归属对应测试计划负责人
    sub_sts = list(
        (
            await db.execute(
                select(TMSelfTest.project_id, TMSelfTest.plan_id).where(
                    TMSelfTest.tenant_id == tenant_id,
                    TMSelfTest.is_deleted == False,  # noqa: E712
                    TMSelfTest.project_id.in_(project_ids),
                    TMSelfTest.status == "submitted",
                )
            )
        ).all()
    )
    if sub_sts:
        pids_plan = {pl_id for _, pl_id in sub_sts if pl_id}
        plan_owners: dict[uuid.UUID, uuid.UUID] = {}
        if pids_plan:
            p_rows = (
                await db.execute(
                    select(TMTestPlan.id, TMTestPlan.owner_id).where(
                        TMTestPlan.id.in_(list(pids_plan)), TMTestPlan.owner_id.is_not(None)
                    )
                )
            ).all()
            plan_owners = {pid_p: oid for pid_p, oid in p_rows if oid}
        for proj_id, pl_id in sub_sts:
            if not proj_id or not pl_id or pl_id not in plan_owners:
                continue
            uid = plan_owners[pl_id]
            b = _bucket(uid)
            pb = _p_bucket(b, proj_id)
            b["pending_self_tests"] += 1
            b["testing_hours"] = round(b["testing_hours"] + 1.0, 1)
            pb["pending_self_tests"] += 1
            pb["testing_hours"] = round(pb["testing_hours"] + 1.0, 1)

    return out


async def instantiate_test_from_milestone(
    db: AsyncSession,
    *,
    actor: Any,
    project_id: uuid.UUID,
    milestone_id: uuid.UUID,
    milestone_name: str,
    version_id: uuid.UUID | None = None,
    owner_id: uuid.UUID | None = None,
    planned_start: Any = None,
    planned_end: Any = None,
    planned_hours: float | None = None,
    mode: str = "auto",
    plan_id: uuid.UUID | None = None,
    suite_id: uuid.UUID | None = None,
    name: str | None = None,
    suite_kind: str = "full",
    platforms: list[str] | None = None,
    requirement_ids: list[str] | None = None,
    case_set_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """
    从项目规划测试阶段节点（如「第一轮测试」「第二轮测试」）延迟实例化具体测试计划与执行轮次：
    - mode="bind_existing": 绑定已有测试计划或测试轮次到该规划节点；
    - mode="auto": 若该项目/版本尚无 TMTestPlan 则自动新建 TMTestPlan + R1 轮次；若已有 TMTestPlan 则直接在其下新增下一轮 Rn 绑定到该节点！
    - 自动带入 requirement_ids 关联的有效用例与 case_set_id 回归集用例。
    """
    from datetime import datetime, time, timezone
    from app.models.version import Version
    from app.modules.test_management.api.execution_suites import _build_snapshot_fields, _next_suite_id
    from app.modules.test_management.models import TMCaseSet, TMTestPlan
    from app.modules.test_management.service import next_atomic_seq, resolve_case_set_preview

    tid = actor.tenant_id

    def _to_dt(d_val: Any, end_of_day: bool = False) -> datetime | None:
        if d_val is None:
            return None
        if isinstance(d_val, datetime):
            return d_val
        t_part = time(23, 59, 0) if end_of_day else time(9, 0, 0)
        return datetime.combine(d_val, t_part, tzinfo=timezone.utc)

    start_dt = _to_dt(planned_start, False)
    end_dt = _to_dt(planned_end, True)
    req_id_strs = [str(x) for x in (requirement_ids or []) if x]

    # 1. 直接绑定既有轮次/计划（严守同项目边界，防止跨项目越权改绑）
    if mode == "bind_existing" and (suite_id or plan_id):
        target_plan = None
        target_suite = None
        if suite_id:
            target_suite = (
                await db.execute(
                    select(ExecutionSuite).where(
                        ExecutionSuite.id == suite_id,
                        ExecutionSuite.tenant_id == tid,
                        ExecutionSuite.is_deleted == False,  # noqa: E712
                    )
                )
            ).scalar_one_or_none()
            if not target_suite:
                raise ValueError("要绑定的测试轮次不存在")
            if target_suite.project_id is not None and target_suite.project_id != project_id:
                raise ValueError("要绑定的测试轮次不属于当前项目")
            if target_suite.plan_id:
                plan_id = target_suite.plan_id
        if plan_id:
            target_plan = (
                await db.execute(
                    select(TMTestPlan).where(
                        TMTestPlan.id == plan_id,
                        TMTestPlan.tenant_id == tid,
                        TMTestPlan.is_deleted == False,  # noqa: E712
                    )
                )
            ).scalar_one_or_none()
            if not target_plan:
                raise ValueError("要绑定的测试计划不存在")
            if target_plan.project_id is not None and target_plan.project_id != project_id:
                raise ValueError("要绑定的测试计划不属于当前项目")
            if target_plan.project_id is None:
                raise ValueError("跨项目公共测试计划不允许直接改绑单项目里程碑")
        if target_suite:
            if target_suite.project_id is None and (target_plan is None or target_plan.project_id != project_id):
                raise ValueError("要绑定的测试轮次未归属当前项目")
            target_suite.milestone_id = milestone_id
        if target_plan and not target_suite and not target_plan.milestone_id:
            target_plan.milestone_id = milestone_id
        await db.flush()
        return {
            "test_plan_id": str(target_plan.id) if target_plan else None,
            "test_plan_code": target_plan.plan_code if target_plan else None,
            "suite_id": str(target_suite.id) if target_suite else None,
            "suite_name": target_suite.name if target_suite else None,
            "round_no": target_suite.round_no if target_suite else None,
            "case_count": 0,
        }

    # 2. 查找或创建所属 TMTestPlan
    target_plan: TMTestPlan | None = None
    if plan_id:
        target_plan = (
            await db.execute(
                select(TMTestPlan).where(
                    TMTestPlan.id == plan_id,
                    TMTestPlan.tenant_id == tid,
                    TMTestPlan.project_id == project_id,
                    TMTestPlan.is_deleted == False,  # noqa: E712
                )
            )
        ).scalar_one_or_none()
        if target_plan is None:
            raise ValueError("指定的测试计划不存在或不属于当前项目")
    elif mode != "new_plan":
        existing_plans = list(
            (
                await db.execute(
                    select(TMTestPlan)
                    .where(
                        TMTestPlan.tenant_id == tid,
                        TMTestPlan.project_id == project_id,
                        TMTestPlan.is_deleted == False,  # noqa: E712
                        TMTestPlan.status.in_(("planned", "in_progress")),
                    )
                    .order_by(TMTestPlan.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        if version_id:
            ver_s = str(version_id)
            target_plan = next((p for p in existing_plans if ver_s in [str(v) for v in (p.version_ids or [])]), None)
        if target_plan is None and existing_plans:
            target_plan = existing_plans[0]

    ver_objs: list[Version] = []
    if version_id:
        v_obj = (
            await db.execute(select(Version).where(Version.id == version_id, Version.tenant_id == tid))
        ).scalar_one_or_none()
        if v_obj:
            ver_objs = [v_obj]

    if target_plan is None:
        seq = await next_atomic_seq(
            db,
            "seq_tm_test_plans_seq",
            fallback_query=select(func.coalesce(func.max(TMTestPlan.seq), 0)).where(TMTestPlan.tenant_id == tid),
        )
        target_plan = TMTestPlan(
            tenant_id=tid,
            seq=seq,
            project_id=project_id,
            version_ids=[str(version_id)] if version_id else [],
            milestone_id=milestone_id,
            requirement_ids=req_id_strs,
            estimated_hours=planned_hours,
            name=(name or milestone_name).strip()[:200],
            description=f"由项目规划阶段节点「{milestone_name}」实例化生成",
            owner_id=owner_id or actor.id,
            status="in_progress",
            start_at=start_dt,
            end_at=end_dt,
            created_by_id=actor.id,
        )
        db.add(target_plan)
        await db.flush()
    else:
        if version_id and str(version_id) not in [str(x) for x in (target_plan.version_ids or [])]:
            target_plan.version_ids = [*(target_plan.version_ids or []), str(version_id)]
        if req_id_strs:
            merged_reqs = list(dict.fromkeys([*(target_plan.requirement_ids or []), *req_id_strs]))
            target_plan.requirement_ids = merged_reqs

    # 3. 在 target_plan 下创建对应本规划节点的测试轮次
    raw_plats = list(dict.fromkeys([p.strip().lower() for p in (platforms or ["web"]) if str(p or "").strip()])) or ["web"]
    plat = "mixed" if len(raw_plats) > 1 else raw_plats[0]
    max_r = (
        await db.scalar(
            select(func.max(ExecutionSuite.round_no)).where(
                ExecutionSuite.tenant_id == tid,
                ExecutionSuite.plan_id == target_plan.id,
                ExecutionSuite.platform_type == plat,
                ExecutionSuite.is_deleted == False,  # noqa: E712
            )
        )
    ) or 0
    next_r = int(max_r) + 1
    sid_num = await _next_suite_id(db)
    round_title = (name or milestone_name or f"第 {next_r} 轮测试").strip()[:200]
    ctx = {"platforms": raw_plats} if len(raw_plats) > 1 else None

    suite = ExecutionSuite(
        tenant_id=tid,
        suite_id=sid_num,
        project_id=project_id,
        plan_id=target_plan.id,
        milestone_id=milestone_id,
        requirement_ids=req_id_strs,
        estimated_hours=planned_hours,
        round_no=next_r,
        suite_kind=suite_kind or ("regression" if next_r > 1 else "full"),
        platform_type=plat,
        target_context_json=ctx,
        name=round_title,
        description=f"绑定项目阶段节点「{milestone_name}」",
        status="pending",
        owner_id=owner_id or target_plan.owner_id or actor.id,
        responsible_person_id=owner_id or target_plan.owner_id or actor.id,
        start_at=start_dt or target_plan.start_at,
        end_at=end_dt or target_plan.end_at,
        created_by_id=actor.id,
    )
    if ver_objs:
        suite.versions = list(ver_objs)
    db.add(suite)
    await db.flush()

    # 4. 自动圈选关联需求（requirement_ids）与回归集（case_set_id）下的有效用例入轮（严守当前项目/公共库范围）
    candidate_ids: list[uuid.UUID] = []
    if req_id_strs:
        req_uuids = []
        for rs in req_id_strs:
            try:
                req_uuids.append(uuid.UUID(rs))
            except ValueError:
                pass
        if req_uuids:
            req_cids = (
                await db.execute(
                    select(TestCase.id).where(
                        TestCase.tenant_id == tid,
                        TestCase.is_deleted == False,  # noqa: E712
                        TestCase.status != "deprecated",
                        or_(TestCase.project_id == project_id, TestCase.project_id.is_(None)),
                        TestCase.requirement_id.in_(req_uuids),
                    )
                )
            ).scalars().all()
            candidate_ids.extend(req_cids)

    if case_set_id:
        cs = (
            await db.execute(
                select(TMCaseSet).where(
                    TMCaseSet.id == case_set_id,
                    TMCaseSet.tenant_id == tid,
                    or_(TMCaseSet.project_id == project_id, TMCaseSet.project_id.is_(None)),
                    TMCaseSet.is_deleted == False,  # noqa: E712
                )
            )
        ).scalar_one_or_none()
        if cs:
            pv = await resolve_case_set_preview(db, tenant_id=tid, case_set=cs, target_platform=plat)
            for cid_s in pv.get("case_ids") or []:
                try:
                    candidate_ids.append(uuid.UUID(cid_s))
                except ValueError:
                    pass

    added = 0
    if candidate_ids:
        tcs = (
            await db.execute(
                select(TestCase).where(
                    TestCase.tenant_id == tid,
                    TestCase.is_deleted == False,  # noqa: E712
                    or_(TestCase.project_id == project_id, TestCase.project_id.is_(None)),
                    TestCase.id.in_(list(set(candidate_ids))),
                )
            )
        ).scalars().all()
        for tc in tcs:
            db.add(
                SuiteCase(
                    tenant_id=tid,
                    suite_id=suite.id,
                    case_id=tc.id,
                    execution_status="not_executed",
                    **_build_snapshot_fields(tc),
                )
            )
            added += 1

    await db.flush()
    return {
        "test_plan_id": str(target_plan.id),
        "test_plan_code": target_plan.plan_code,
        "test_plan_name": target_plan.name,
        "suite_id": str(suite.id),
        "suite_name": suite.name,
        "round_no": suite.round_no,
        "case_count": added,
    }


async def get_sprints_testing_rounds_batch(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    sprint_ids: list[uuid.UUID],
) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """批量查询关联到指定开发迭代（sprint_id）的测试计划轮次（供项目迭代面板展示产研测同频闭环）"""
    from sqlalchemy import or_
    from app.modules.test_management.models import TMTestPlan

    if not sprint_ids:
        return {}
    plans = list(
        (
            await db.execute(
                select(TMTestPlan).where(
                    TMTestPlan.tenant_id == tenant_id,
                    TMTestPlan.is_deleted == False,  # noqa: E712
                    TMTestPlan.sprint_id.in_(sprint_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    plan_sprint_map = {p.id: p.sprint_id for p in plans if p.sprint_id}
    s_conds = [ExecutionSuite.sprint_id.in_(sprint_ids)]
    if plan_sprint_map:
        s_conds.append(ExecutionSuite.plan_id.in_(list(plan_sprint_map.keys())))
    suites = list(
        (
            await db.execute(
                select(ExecutionSuite)
                .where(
                    ExecutionSuite.tenant_id == tenant_id,
                    ExecutionSuite.is_deleted == False,  # noqa: E712
                    or_(*s_conds),
                )
                .order_by(ExecutionSuite.round_no.asc(), ExecutionSuite.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    if not suites:
        return {}
    stats_map = await compute_suites_statistics_batch(db, tenant_id=tenant_id, suite_ids=[s.id for s in suites])
    out: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for s in suites:
        sp_id = getattr(s, "sprint_id", None) or (plan_sprint_map.get(s.plan_id) if s.plan_id else None)
        if not sp_id:
            continue
        st = stats_map.get(s.id, {})
        out.setdefault(sp_id, []).append(
            {
                "id": str(s.id),
                "name": s.name,
                "round_no": s.round_no or 1,
                "platform_type": s.platform_type or "web",
                "status": normalize_suite_status(s.status),
                "total_cases": int(st.get("total", 0) or 0),
                "execution_rate": float(st.get("execution_rate", 0.0) or 0.0),
                "pass_rate": float(st.get("pass_rate", 0.0) or 0.0),
            }
        )
    return out


async def get_my_project_testing_todos(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    project_id: uuid.UUID,
    limit: int = 10,
) -> dict[str, list[dict[str, Any]]]:
    """查询当前用户在指定项目下的测试与自测待办（待我验收/待我自测的自测单 + 我负责或有未执行用例的活跃测试轮次）"""
    from app.modules.test_management.models import TMSelfTest, TMTestPlan

    uid_str = str(user_id)
    # 1. 查询用户是 owner 的测试计划 ID（用于判定待验收自测单归属）
    my_plan_ids = set(
        (
            await db.execute(
                select(TMTestPlan.id).where(
                    TMTestPlan.tenant_id == tenant_id,
                    TMTestPlan.project_id == project_id,
                    TMTestPlan.owner_id == user_id,
                    TMTestPlan.is_deleted == False,  # noqa: E712
                )
            )
        )
        .scalars()
        .all()
    )

    st_rows = list(
        (
            await db.execute(
                select(TMSelfTest)
                .where(
                    TMSelfTest.tenant_id == tenant_id,
                    TMSelfTest.project_id == project_id,
                    TMSelfTest.is_deleted == False,  # noqa: E712
                    TMSelfTest.status.in_(("pending", "in_progress", "submitted", "rejected")),
                )
                .order_by(TMSelfTest.updated_at.desc())
            )
        )
        .scalars()
        .all()
    )
    self_tests_out: list[dict[str, Any]] = []
    for st in st_rows:
        is_assignee_or_creator = uid_str in [str(x) for x in (st.assignee_ids or [])] or st.created_by_id == user_id
        is_plan_reviewer = st.status == "submitted" and (st.plan_id in my_plan_ids)
        if st.status == "submitted" and is_plan_reviewer:
            self_tests_out.append(
                {
                    "id": str(st.id),
                    "code": st.self_test_code,
                    "name": st.name,
                    "status": st.status,
                    "platform_type": st.platform_type,
                    "todo_role": "review",
                }
            )
        elif st.status in ("pending", "in_progress", "rejected") and is_assignee_or_creator:
            self_tests_out.append(
                {
                    "id": str(st.id),
                    "code": st.self_test_code,
                    "name": st.name,
                    "status": st.status,
                    "platform_type": st.platform_type,
                    "todo_role": "submit",
                }
            )
        if len(self_tests_out) >= limit:
            break

    # 2. 活跃测试轮次待办（未结轮且用户是轮次负责人，或指派有未执行/待复测用例）
    suites = list(
        (
            await db.execute(
                select(ExecutionSuite)
                .where(
                    ExecutionSuite.tenant_id == tenant_id,
                    ExecutionSuite.project_id == project_id,
                    ExecutionSuite.is_deleted == False,  # noqa: E712
                )
                .order_by(ExecutionSuite.round_no.asc(), ExecutionSuite.updated_at.desc())
            )
        )
        .scalars()
        .all()
    )
    active_suites = [s for s in suites if normalize_suite_status(s.status) != "closed"]
    rounds_out: list[dict[str, Any]] = []
    if active_suites:
        sids = [s.id for s in active_suites]
        sc_rows = (
            await db.execute(
                select(
                    SuiteCase.suite_id,
                    SuiteCase.assignee_id,
                    SuiteCase.execution_status,
                    SuiteCase.needs_retest,
                    func.count(SuiteCase.id),
                )
                .where(SuiteCase.tenant_id == tenant_id, SuiteCase.suite_id.in_(sids))
                .group_by(SuiteCase.suite_id, SuiteCase.assignee_id, SuiteCase.execution_status, SuiteCase.needs_retest)
            )
        ).all()
        per_suite: dict[uuid.UUID, dict[str, int]] = {}
        for sid, aid, raw_st, retest_flag, cnt in sc_rows:
            n = int(cnt or 0)
            b = per_suite.setdefault(sid, {"total": 0, "pending_all": 0, "my_pending": 0, "my_retest": 0})
            b["total"] += n
            is_pending = normalize_execution_status(raw_st) == "not_executed"
            if is_pending:
                b["pending_all"] += n
            if aid == user_id:
                if is_pending:
                    b["my_pending"] += n
                if retest_flag:
                    b["my_retest"] += n

        for s in active_suites:
            b = per_suite.get(s.id, {"total": 0, "pending_all": 0, "my_pending": 0, "my_retest": 0})
            is_suite_owner = user_id in (s.responsible_person_id, s.owner_id)
            if not is_suite_owner and b["my_pending"] == 0 and b["my_retest"] == 0:
                continue
            pending_cnt = b["my_pending"] if b["my_pending"] > 0 else (b["pending_all"] if is_suite_owner else 0)
            tot = b["total"]
            exec_rate = round(((tot - b["pending_all"]) / tot) * 100, 1) if tot > 0 else 0.0
            rounds_out.append(
                {
                    "id": str(s.id),
                    "name": s.name,
                    "round_no": s.round_no or 1,
                    "platform_type": s.platform_type or "web",
                    "status": normalize_suite_status(s.status),
                    "total_cases": tot,
                    "pending_cases": pending_cnt,
                    "retest_cases": b["my_retest"],
                    "execution_rate": exec_rate,
                }
            )
            if len(rounds_out) >= limit:
                break

    return {"self_tests": self_tests_out, "test_rounds": rounds_out}


async def get_requirement_testing_traceability(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    requirement_ids: list[uuid.UUID],
    include_items: bool = False,
) -> dict[uuid.UUID, dict[str, Any]]:
    """供 work_items 模块查询需求关联的测试用例（含最新执行结果）与研发自测提测单，严守模块边界"""
    if not requirement_ids:
        return {}
    req_set = set(requirement_ids)
    req_str_set = {str(r).lower() for r in req_set}
    out: dict[uuid.UUID, dict[str, Any]] = {
        rid: {
            "case_total": 0,
            "case_passed": 0,
            "case_failed": 0,
            "cases": [],
            "self_tests": [],
        }
        for rid in req_set
    }

    cases = list(
        (
            await db.execute(
                select(TestCase)
                .where(
                    TestCase.tenant_id == tenant_id,
                    TestCase.requirement_id.in_(req_set),
                    TestCase.is_deleted.is_(False),
                )
                .order_by(TestCase.case_number.asc(), TestCase.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    case_ids = [c.id for c in cases]
    latest_exec_map: dict[uuid.UUID, str] = {}
    if case_ids:
        sc_rows = (
            await db.execute(
                select(SuiteCase.case_id, SuiteCase.execution_status, SuiteCase.updated_at)
                .join(ExecutionSuite, ExecutionSuite.id == SuiteCase.suite_id)
                .where(
                    SuiteCase.tenant_id == tenant_id,
                    SuiteCase.case_id.in_(case_ids),
                    ExecutionSuite.tenant_id == tenant_id,
                    ExecutionSuite.is_deleted.is_(False),
                )
                .order_by(SuiteCase.updated_at.desc())
            )
        ).all()
        for cid, est, _ in sc_rows:
            if not cid:
                continue
            norm_st = normalize_execution_status(est)
            prev_st = latest_exec_map.get(cid)
            # 优先采用最新已执行结果，避免新建尚未执行的回归轮次覆盖历史最新执行结论
            if prev_st is None or (prev_st == "not_executed" and norm_st != "not_executed"):
                latest_exec_map[cid] = norm_st

    for c in cases:
        if not c.requirement_id or c.requirement_id not in out:
            continue
        bucket = out[c.requirement_id]
        bucket["case_total"] += 1
        st = latest_exec_map.get(c.id, "not_executed")
        if st == "pass":
            bucket["case_passed"] += 1
        elif st in ("fail", "blocked"):
            bucket["case_failed"] += 1
        if include_items and len(bucket["cases"]) < 100:
            bucket["cases"].append(
                {
                    "id": str(c.id),
                    "case_number": c.case_number,
                    "title": c.title,
                    "priority": c.priority.value if hasattr(c.priority, "value") else str(c.priority or "P2"),
                    "module": c.module,
                    "platforms": list(c.platforms or []),
                    "latest_status": st,
                }
            )

    if include_items and req_str_set:
        from app.modules.test_management.models import TMSelfTest

        st_rows = list(
            (
                await db.execute(
                    select(TMSelfTest)
                    .where(
                        TMSelfTest.tenant_id == tenant_id,
                        TMSelfTest.is_deleted.is_(False),
                        func.jsonb_exists_any(
                            TMSelfTest.requirement_ids,
                            cast(list(req_str_set), PG_ARRAY(Text)),
                        ),
                    )
                    .order_by(TMSelfTest.created_at.desc())
                    .limit(200)
                )
            )
            .scalars()
            .all()
        )
        for st_obj in st_rows:
            rids_in = [str(x).lower() for x in (st_obj.requirement_ids or [])]
            matched = req_str_set.intersection(rids_in)
            for m_str in matched:
                try:
                    rid_uuid = uuid.UUID(m_str)
                except ValueError:
                    continue
                if rid_uuid in out and len(out[rid_uuid]["self_tests"]) < 20:
                    out[rid_uuid]["self_tests"].append(
                        {
                            "id": str(st_obj.id),
                            "self_test_code": st_obj.self_test_code,
                            "name": st_obj.name,
                            "status": st_obj.status,
                            "platform_type": st_obj.platform_type,
                            "build_ref": st_obj.build_ref,
                            "submitted_at": st_obj.submitted_at.isoformat() if st_obj.submitted_at else None,
                            "accepted_at": st_obj.accepted_at.isoformat() if st_obj.accepted_at else None,
                        }
                    )

    return out


async def clear_milestone_testing_references(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    milestone_id: uuid.UUID,
) -> None:
    """删除里程碑节点后，经门面清理测试计划与执行轮次的悬空 milestone_id 引用"""
    from app.modules.test_management.models import TMTestPlan

    await db.execute(
        update(TMTestPlan)
        .where(TMTestPlan.tenant_id == tenant_id, TMTestPlan.milestone_id == milestone_id)
        .values(milestone_id=None)
    )
    await db.execute(
        update(ExecutionSuite)
        .where(ExecutionSuite.tenant_id == tenant_id, ExecutionSuite.milestone_id == milestone_id)
        .values(milestone_id=None)
    )


async def clear_sprint_testing_references(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    sprint_id: uuid.UUID,
) -> None:
    """删除迭代后，经门面清理测试计划与执行轮次的悬空 sprint_id 引用"""
    from app.modules.test_management.models import TMTestPlan

    await db.execute(
        update(TMTestPlan)
        .where(TMTestPlan.tenant_id == tenant_id, TMTestPlan.sprint_id == sprint_id)
        .values(sprint_id=None)
    )
    await db.execute(
        update(ExecutionSuite)
        .where(ExecutionSuite.tenant_id == tenant_id, ExecutionSuite.sprint_id == sprint_id)
        .values(sprint_id=None)
    )


__all__ = [
    "normalize_execution_status",
    "normalize_suite_status",
    "compute_suites_statistics_batch",
    "compute_deduped_latest_statistics",
    "get_test_case_stats",
    "get_plan_quality_summary",
    "get_version_test_gate_metrics",
    "get_version_full_quality_metrics",
    "get_project_master_plan_testing_track",
    "get_projects_test_summary_batch",
    "get_test_report_brief",
    "get_milestone_bound_testing_progress_batch",
    "get_member_testing_workload_matrix",
    "instantiate_test_from_milestone",
    "get_sprints_testing_rounds_batch",
    "get_my_project_testing_todos",
    "get_requirement_testing_traceability",
    "clear_milestone_testing_references",
    "clear_sprint_testing_references",
    "QUALITY_GATE_KV_KEY",
    "DEFAULT_QUALITY_GATE",
    "get_quality_gate_config",
    "device_lock_key",
    "get_device_lock_info",
    "acquire_device_lock",
    "release_device_lock",
    "release_suite_ai_dispatch_resources",
    "record_stale_ai_callback_ignored",
    "get_stale_ai_callback_count",
    "classify_ai_review_bucket",
    "compute_ai_review_buckets",
    "compute_suite_compare",
    "get_suite_cases_for_ai",
    "record_ai_execution_result",
    "attach_suite_case_evidence",
    "save_and_attach_suite_case_evidence",
    "create_round_from_ai_draft",
]
