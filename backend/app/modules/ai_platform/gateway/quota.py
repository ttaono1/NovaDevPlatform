"""
网关多桶配额预检、临时加额计算、精细化分项计费与独立事务账单落库
"""

from __future__ import annotations

import fnmatch
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_factory
from app.core.redis import redis_client
from app.modules.ai_platform.gateway.auth import GatewayCaller
from app.modules.ai_platform.models.gateway import (
    AIGatewayQuotaAdjustment,
    AIGatewayTenantQuotaDefault,
    AIModelPricing,
    AIUsageRecord,
    AIUserProfile,
)

logger = logging.getLogger(__name__)
SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


@dataclass
class UsageStats:
    """单次调用 Token 消耗明细"""

    input_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return (
            max(0, self.input_tokens)
            + max(0, self.cache_write_tokens)
            + max(0, self.cache_read_tokens)
            + max(0, self.output_tokens)
            + max(0, self.thinking_tokens)
        )


# 内置出厂兜底单价（USD / 1M tokens），当数据库尚未配置对应规则时保证计费不归零
_BUILTIN_PRICING_FALLBACKS: list[tuple[str, str, float, float, float, float, float, float]] = [
    # pattern, bucket, input, cache_write, cache_read, output, thinking, weight
    ("*opus*", "claude", 15.0, 18.75, 1.50, 75.0, 75.0, 5.0),
    ("*sonnet*", "claude", 3.0, 3.75, 0.30, 15.0, 15.0, 1.0),
    ("*haiku*", "claude", 0.80, 1.00, 0.08, 4.0, 4.0, 0.3),
    ("claude*", "claude", 3.0, 3.75, 0.30, 15.0, 15.0, 1.0),
    ("*embed*", "embedding", 0.10, 0.10, 0.02, 0.0, 0.0, 0.05),
    ("gpt-4o-mini*", "thirdparty", 0.15, 0.15, 0.075, 0.60, 0.60, 0.1),
    ("gpt-*", "thirdparty", 2.50, 2.50, 1.25, 10.0, 10.0, 0.8),
    ("deepseek*", "thirdparty", 0.28, 0.28, 0.07, 1.10, 1.10, 0.2),
    ("qwen*", "thirdparty", 0.40, 0.40, 0.10, 1.20, 1.20, 0.2),
    ("gemini*", "thirdparty", 1.25, 1.25, 0.31, 5.0, 5.0, 0.5),
]


def infer_default_bucket(model_name: str, is_embedding: bool = False) -> str:
    if is_embedding or "embed" in (model_name or "").lower():
        return "embedding"
    low = (model_name or "").lower()
    if "claude" in low or "opus" in low or "sonnet" in low or "haiku" in low:
        return "claude"
    return "thirdparty"


async def calculate_cost_and_weighted_tokens(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    model_name: str,
    usage: UsageStats,
    fallback_bucket: str = "claude",
) -> tuple[float, int, str]:
    """
    计算精确 USD 成本与加权 Token。
    匹配顺序：精确匹配 > 最长通配符匹配 > 内置兜底单价表。
    """
    stmt = select(AIModelPricing).where(AIModelPricing.tenant_id == tenant_id)
    rows = list((await db.execute(stmt)).scalars().all())

    matched_row: AIModelPricing | None = None
    best_specificity = -1
    low_model = (model_name or "").lower()
    for row in rows:
        pat = (row.model_pattern or "").lower()
        if pat == low_model:
            matched_row = row
            break
        if fnmatch.fnmatch(low_model, pat):
            spec = len(pat.replace("*", "").replace("?", ""))
            if spec > best_specificity:
                best_specificity = spec
                matched_row = row

    if matched_row is not None:
        in_p = matched_row.input_price_per_1m
        cw_p = matched_row.cache_write_price_per_1m
        cr_p = matched_row.cache_read_price_per_1m
        out_p = matched_row.output_price_per_1m
        th_p = matched_row.thinking_price_per_1m
        mult = matched_row.weight_multiplier
        bucket = matched_row.bucket or fallback_bucket
    else:
        in_p, cw_p, cr_p, out_p, th_p, mult = 1.0, 1.25, 0.10, 4.0, 4.0, 0.5
        bucket = fallback_bucket
        for pat, bkt, ip, cwp, crp, op, tp, wm in _BUILTIN_PRICING_FALLBACKS:
            if fnmatch.fnmatch(low_model, pat):
                in_p, cw_p, cr_p, out_p, th_p, mult = ip, cwp, crp, op, tp, wm
                bucket = bkt
                break

    cost_usd = (
        usage.input_tokens * in_p
        + usage.cache_write_tokens * cw_p
        + usage.cache_read_tokens * cr_p
        + usage.output_tokens * out_p
        + usage.thinking_tokens * th_p
    ) / 1_000_000.0
    weighted = int(round(usage.total_tokens * mult))
    return round(cost_usd, 8), weighted, bucket


def _period_boundaries(now_utc: datetime) -> dict[str, tuple[datetime, datetime]]:
    """以东八区自然日/自然周(周一00:00)/自然月计算配额周期起止时间"""
    local_now = now_utc.astimezone(SHANGHAI_TZ)
    day_start_local = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end_local = day_start_local + timedelta(days=1)

    week_start_local = day_start_local - timedelta(days=day_start_local.weekday())
    week_end_local = week_start_local + timedelta(days=7)

    month_start_local = day_start_local.replace(day=1)
    if month_start_local.month == 12:
        month_end_local = month_start_local.replace(year=month_start_local.year + 1, month=1)
    else:
        month_end_local = month_start_local.replace(month=month_start_local.month + 1)

    return {
        "daily": (day_start_local.astimezone(timezone.utc), day_end_local.astimezone(timezone.utc)),
        "weekly": (week_start_local.astimezone(timezone.utc), week_end_local.astimezone(timezone.utc)),
        "monthly": (month_start_local.astimezone(timezone.utc), month_end_local.astimezone(timezone.utc)),
    }


def _resolve_effective_limit(override_val: float | int | None, default_val: float | int) -> float:
    """
    配额语义（严格对齐 ccr-proxy）：
    - override_val is None -> 继承租户该桶默认值
    - override_val == 0 -> 不限制（返回 0）
    - override_val > 0 -> 使用个人上限
    """
    if override_val is None:
        return float(default_val or 0.0)
    return float(override_val)


async def get_user_bucket_quota_snapshot(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    bucket: str,
) -> dict:
    """计算指定用户在指定桶上的日/周/月有效限额（含有效临时加额）与已用额度"""
    now = datetime.now(timezone.utc)
    bounds = _period_boundaries(now)

    def_stmt = select(AIGatewayTenantQuotaDefault).where(
        AIGatewayTenantQuotaDefault.tenant_id == tenant_id,
        AIGatewayTenantQuotaDefault.bucket == bucket,
    )
    tenant_def = (await db.execute(def_stmt)).scalars().first()

    prof_stmt = select(AIUserProfile).where(
        AIUserProfile.tenant_id == tenant_id,
        AIUserProfile.user_id == user_id,
    )
    profile = (await db.execute(prof_stmt)).scalars().first()
    user_bucket_cfg = ((profile.quota_overrides or {}).get(bucket) or {}) if profile else {}

    base_limits = {
        "daily": _resolve_effective_limit(
            user_bucket_cfg.get("daily_cost_usd"),
            tenant_def.daily_cost_limit_usd if tenant_def else 0.0,
        ),
        "weekly": _resolve_effective_limit(
            user_bucket_cfg.get("weekly_cost_usd"),
            tenant_def.weekly_cost_limit_usd if tenant_def else 0.0,
        ),
        "monthly": _resolve_effective_limit(
            user_bucket_cfg.get("monthly_cost_usd"),
            tenant_def.monthly_cost_limit_usd if tenant_def else 0.0,
        ),
    }

    # 叠加尚未过期的临时加额
    adj_stmt = select(AIGatewayQuotaAdjustment).where(
        AIGatewayQuotaAdjustment.tenant_id == tenant_id,
        AIGatewayQuotaAdjustment.user_id == user_id,
        AIGatewayQuotaAdjustment.bucket == bucket,
        AIGatewayQuotaAdjustment.expires_at > now,
    )
    adjustments = list((await db.execute(adj_stmt)).scalars().all())
    bonus_by_period = {"daily": 0.0, "weekly": 0.0, "monthly": 0.0}
    for adj in adjustments:
        if adj.period in bonus_by_period:
            bonus_by_period[adj.period] += float(adj.delta_cost_usd or 0.0)

    snapshot: dict[str, dict] = {}
    for period, (start_ts, end_ts) in bounds.items():
        cache_key = f"ai:quota_used:{tenant_id}:{user_id}:{bucket}:{period}:{start_ts.strftime('%Y%m%d')}"
        used_cost: float | None = None
        used_tokens: int | None = None
        try:
            cached = await redis_client.hmget(cache_key, "cost", "tokens")
            if cached and cached[0] is not None:
                used_cost = float(cached[0])
                used_tokens = int(cached[1] or 0)
        except Exception:
            pass

        if used_cost is None:
            usage_stmt = select(
                func.coalesce(func.sum(AIUsageRecord.cost_usd), 0.0),
                func.coalesce(func.sum(AIUsageRecord.total_tokens), 0),
            ).where(
                AIUsageRecord.tenant_id == tenant_id,
                AIUsageRecord.user_id == user_id,
                AIUsageRecord.bucket == bucket,
                AIUsageRecord.created_at >= start_ts,
                AIUsageRecord.created_at < end_ts,
            )
            used_cost_raw, used_tokens_raw = (await db.execute(usage_stmt)).one()
            used_cost = float(used_cost_raw or 0.0)
            used_tokens = int(used_tokens_raw or 0)
            try:
                await redis_client.hset(cache_key, mapping={"cost": f"{used_cost:.8f}", "tokens": str(used_tokens)})
                await redis_client.expire(cache_key, 60)
            except Exception:
                pass

        base_lim = base_limits[period]
        eff_lim = (base_lim + bonus_by_period[period]) if base_lim > 0 else 0.0
        snapshot[period] = {
            "base_limit_usd": round(base_lim, 4),
            "temp_bonus_usd": round(bonus_by_period[period], 4),
            "effective_limit_usd": round(eff_lim, 4),
            "used_cost_usd": round(float(used_cost or 0.0), 6),
            "used_tokens": int(used_tokens or 0),
            "reset_at": end_ts.astimezone(SHANGHAI_TZ).isoformat(),
        }

    return {"bucket": bucket, "periods": snapshot}


async def enforce_caller_quota(
    db: AsyncSession,
    caller: GatewayCaller,
    bucket: str,
) -> None:
    """网关调用前执行多桶配额预检，超限抛出标准 429 错误"""
    snap = await get_user_bucket_quota_snapshot(db, caller.tenant_id, caller.user_id, bucket)
    period_labels = {"daily": "今日", "weekly": "本周", "monthly": "本月"}
    for period in ("daily", "weekly", "monthly"):
        p_info = snap["periods"][period]
        lim = p_info["effective_limit_usd"]
        used = p_info["used_cost_usd"]
        if lim > 0 and used >= lim:
            msg = (
                f"您的 [{bucket}] 配额桶{period_labels[period]}额度已用尽 "
                f"（已用 ${used:.4f} / 限额 ${lim:.2f}，重置时间 {p_info['reset_at']}）。"
                f"如需紧急处理任务，请联系管理员申请临时加额。"
            )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "type": "error",
                    "error": {
                        "type": "rate_limit_error",
                        "code": "quota_exceeded",
                        "message": msg,
                        "bucket": bucket,
                        "period": period,
                        "used_cost_usd": used,
                        "limit_cost_usd": lim,
                        "reset_at": p_info["reset_at"],
                    },
                },
            )


async def record_gateway_usage_independent(
    *,
    caller: GatewayCaller,
    protocol: str,
    is_stream: bool,
    requested_model: str,
    resolved_route_alias: str | None,
    resolved_provider_id: uuid.UUID | None,
    resolved_provider_name: str | None,
    resolved_model: str,
    fallback_bucket: str,
    usage: UsageStats,
    latency_ms: int,
    status_code: int = 200,
    error_code: str | None = None,
) -> None:
    """使用独立异步 Session 持久化调用记录，确保流式中断或异常时账单不丢失"""
    try:
        async with async_session_factory() as session:
            cost_usd, weighted, final_bucket = await calculate_cost_and_weighted_tokens(
                session,
                caller.tenant_id,
                resolved_model or requested_model,
                usage,
                fallback_bucket=fallback_bucket,
            )
            rec = AIUsageRecord(
                tenant_id=caller.tenant_id,
                user_id=caller.user_id,
                gateway_key_id=caller.gateway_key_id,
                source=caller.source,
                session_id=caller.session_id,
                run_id=caller.run_id,
                protocol=protocol,
                is_stream=is_stream,
                requested_model=requested_model or "",
                resolved_route_alias=resolved_route_alias,
                resolved_provider_id=resolved_provider_id,
                resolved_provider_name=resolved_provider_name,
                resolved_model=resolved_model or requested_model or "",
                bucket=final_bucket,
                input_tokens=max(0, usage.input_tokens),
                cache_write_tokens=max(0, usage.cache_write_tokens),
                cache_read_tokens=max(0, usage.cache_read_tokens),
                output_tokens=max(0, usage.output_tokens),
                thinking_tokens=max(0, usage.thinking_tokens),
                total_tokens=usage.total_tokens,
                weighted_tokens=weighted,
                cost_usd=cost_usd,
                latency_ms=max(0, int(latency_ms)),
                status_code=status_code,
                error_code=error_code,
            )
            session.add(rec)
            await session.commit()
            # 原子推进 Redis 多周期配额缓存，避免下次请求重复全表 SUM
            try:
                bounds = _period_boundaries(datetime.now(timezone.utc))
                for period, (start_ts, _) in bounds.items():
                    ck = f"ai:quota_used:{caller.tenant_id}:{caller.user_id}:{final_bucket}:{period}:{start_ts.strftime('%Y%m%d')}"
                    if await redis_client.exists(ck):
                        await redis_client.hincrbyfloat(ck, "cost", float(cost_usd))
                        await redis_client.hincrby(ck, "tokens", int(usage.total_tokens))
                        await redis_client.expire(ck, 60)
            except Exception:
                pass
    except Exception as exc:
        logger.warning("网关用量记录写入失败（不影响主响应）: %s", exc)
