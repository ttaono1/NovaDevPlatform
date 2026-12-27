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
    from sqlalchemy.orm import selectinload
    from app.models.version import Version
    from app.modules.test_management.models import TMSelfTest, TMTestPlan, TMTestReport

    ver_str = str(version_id)
    base = await get_version_test_gate_metrics(db, tenant_id=tenant_id, version_id=version_id)

    # 关联轮次明细与 AI 待复核统计
    suites = list(
        (
            await db.execute(
                select(ExecutionSuite)
                .where(
                    ExecutionSuite.tenant_id == tenant_id,
                    ExecutionSuite.is_deleted == False,  # noqa: E712
                    ExecutionSuite.versions.any(Version.id == version_id),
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
    ai_pending_review = sum(int(v.get("ai_pending_passed", 0) or 0) for v in stats_map.values())

    # 关联测试计划（按 version_ids JSONB 命中或轮次反推）
    plan_ids_from_suites = {s.plan_id for s in suites if getattr(s, "plan_id", None)}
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
    matched_plans = [
        p
        for p in all_plans
        if (ver_str in [str(x) for x in (p.version_ids or [])]) or (p.id in plan_ids_from_suites)
    ]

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
    all_plans = list(
        (
            await db.execute(
                select(TMTestPlan)
                .where(
                    TMTestPlan.tenant_id == tenant_id,
                    TMTestPlan.is_deleted == False,  # noqa: E712
                )
                .order_by(TMTestPlan.start_at.asc().nullslast(), TMTestPlan.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    matched_plans = [
        p
        for p in all_plans
        if p.project_id == project_id
        or (ver_str_set and bool(ver_str_set & {str(x) for x in (p.version_ids or [])}))
    ]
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
    agg_total = 0
    agg_passed = 0
    agg_executed = 0
    agg_eff = 0
    for p in matched_plans:
        p_suites = suites_by_plan.get(p.id, [])
        p_tot = sum(stats_map.get(s.id, {}).get("total", 0) for s in p_suites)
        p_pass = sum(stats_map.get(s.id, {}).get("passed", 0) for s in p_suites)
        p_not_exec = sum(stats_map.get(s.id, {}).get("not_executed", 0) for s in p_suites)
        p_na = sum(stats_map.get(s.id, {}).get("na", 0) for s in p_suites)
        p_dep = sum(stats_map.get(s.id, {}).get("deprecated", 0) for s in p_suites)
        p_eff = max(p_tot - p_na - p_dep, 0)
        agg_total += p_tot
        agg_passed += p_pass
        agg_executed += max(p_tot - p_not_exec, 0)
        agg_eff += p_eff

        p_exec_rate = round(((p_tot - p_not_exec) / p_tot) * 100, 1) if p_tot > 0 else 0.0
        p_pass_rate = round((p_pass / p_eff) * 100, 1) if p_eff > 0 else 0.0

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

        plan_items.append(
            {
                "id": str(p.id),
                "code": p.plan_code,
                "name": p.name,
                "status": p.status,
                "version_ids": [str(x) for x in (p.version_ids or [])],
                "owner_id": str(p.owner_id) if p.owner_id else None,
                "owner_name": owner_map.get(p.owner_id) if p.owner_id else None,
                "planned_start": p_start.date().isoformat() if p_start else None,
                "planned_end": p_end.date().isoformat() if p_end else None,
                "actual_start": p_act_start.date().isoformat() if p_act_start else None,
                "actual_end": p_act_end.date().isoformat() if p_act_end else None,
                "execution_rate": p_exec_rate,
                "pass_rate": p_pass_rate,
                "total_cases": p_tot,
                "self_tests": [
                    {
                        "id": str(st.id),
                        "code": st.self_test_code,
                        "name": st.name,
                        "status": st.status,
                        "platform_type": st.platform_type,
                        "created_at": st.created_at.date().isoformat() if st.created_at else None,
                        "accepted_at": st.accepted_at.date().isoformat() if st.accepted_at else None,
                    }
                    for st in st_by_plan.get(p.id, [])
                ],
                "rounds": [
                    {
                        "id": str(s.id),
                        "name": s.name,
                        "round_no": getattr(s, "round_no", 1),
                        "platform_type": getattr(s, "platform_type", "web"),
                        "status": normalize_suite_status(s.status),
                        "owner_id": str(s.responsible_person_id) if getattr(s, "responsible_person_id", None) else None,
                        "owner_name": (
                            (s.responsible_person.full_name or s.responsible_person.username)
                            if getattr(s, "responsible_person", None)
                            else None
                        ),
                        "planned_start": s.start_at.date().isoformat() if getattr(s, "start_at", None) else None,
                        "planned_end": s.end_at.date().isoformat() if getattr(s, "end_at", None) else None,
                        "actual_start": s.actual_start_at.date().isoformat() if getattr(s, "actual_start_at", None) else None,
                        "actual_end": s.actual_end_at.date().isoformat() if getattr(s, "actual_end_at", None) else None,
                        "execution_rate": stats_map.get(s.id, {}).get("execution_rate", 0.0),
                        "pass_rate": stats_map.get(s.id, {}).get("pass_rate", 0.0),
                        "failed": stats_map.get(s.id, {}).get("failed", 0),
                        "blocked": stats_map.get(s.id, {}).get("blocked", 0),
                        "total_cases": stats_map.get(s.id, {}).get("total", 0),
                    }
                    for s in p_suites
                ],
            }
        )

    return {
        "plan_count": len(plan_items),
        "total_cases": agg_total,
        "execution_rate": round((agg_executed / agg_total) * 100, 1) if agg_total > 0 else 0.0,
        "pass_rate": round((agg_passed / agg_eff) * 100, 1) if agg_eff > 0 else 0.0,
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

    suites = list(
        (
            await db.execute(
                select(ExecutionSuite.id, ExecutionSuite.project_id, ExecutionSuite.plan_id).where(
                    ExecutionSuite.tenant_id == tenant_id,
                    ExecutionSuite.is_deleted == False,  # noqa: E712
                    ExecutionSuite.project_id.in_(project_ids),
                )
            )
        ).all()
    )
    suite_ids = [s[0] for s in suites]
    stats_map = await compute_suites_statistics_batch(db, tenant_id=tenant_id, suite_ids=suite_ids)
    acc: dict[uuid.UUID, dict[str, int]] = {
        pid: {"total": 0, "passed": 0, "executed": 0, "eff": 0} for pid in project_ids
    }
    for sid, s_proj_id, s_plan_id in suites:
        target_pid = s_proj_id or plan_to_proj.get(s_plan_id)
        if target_pid not in acc:
            continue
        st = stats_map.get(sid)
        if not st:
            continue
        b = acc[target_pid]
        tot = int(st.get("total", 0) or 0)
        b["total"] += tot
        b["passed"] += int(st.get("passed", 0) or 0)
        b["executed"] += max(tot - int(st.get("not_executed", 0) or 0), 0)
        b["eff"] += max(tot - int(st.get("na", 0) or 0) - int(st.get("deprecated", 0) or 0), 0)

    for pid, b in acc.items():
        out[pid]["total_cases"] = b["total"]
        out[pid]["execution_rate"] = round((b["executed"] / b["total"]) * 100, 1) if b["total"] > 0 else 0.0
        out[pid]["pass_rate"] = round((b["passed"] / b["eff"]) * 100, 1) if b["eff"] > 0 else 0.0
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


__all__ = [
    "normalize_execution_status",
    "normalize_suite_status",
    "compute_suites_statistics_batch",
    "get_test_case_stats",
    "get_plan_quality_summary",
    "get_version_test_gate_metrics",
    "get_version_full_quality_metrics",
    "get_project_master_plan_testing_track",
    "get_projects_test_summary_batch",
    "get_test_report_brief",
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
