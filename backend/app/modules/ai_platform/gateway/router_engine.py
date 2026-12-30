"""
完备内建 LLM 网关路由与执行内核（GatewayEngine）

核心职责：
1. 来源规则匹配（AIGatewaySourceRule）+ 逻辑模型权重路由（AIGatewayModelRoute）+ 存量 AIModelConfig 自动回退
2. 多桶配额预检（enforce_caller_quota）
3. 首字节前自动故障切换（Failover 跨主目标与 fallback_targets）+ 滑动窗口熔断（ProviderCircuitManager）
4. 支持上游类型：anthropic / ccr_proxy / openai_compat / gemini / mock
5. 流式响应旁路 Usage 精确提取 + 客户端断连即时终止上游连接 + 独立事务账单落库
"""

from __future__ import annotations

import fnmatch
import json
import logging
import random
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Any, AsyncIterator

import httpx
from fastapi import HTTPException, Request, status
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.config import AIModelConfig
from app.modules.ai_platform.gateway.auth import GatewayCaller
from app.modules.ai_platform.gateway.circuit import RETRYABLE_STATUS_CODES, circuit_manager
from app.modules.ai_platform.gateway.quota import (
    UsageStats,
    enforce_caller_quota,
    infer_default_bucket,
    record_gateway_usage_independent,
)
from app.modules.ai_platform.gateway.translator import (
    AnthropicToOpenAIStreamTranslator,
    OpenAIToAnthropicStreamTranslator,
    anthropic_to_openai_request,
    anthropic_to_openai_response,
    estimate_anthropic_payload_tokens,
    estimate_text_tokens,
    openai_to_anthropic_request,
    openai_to_anthropic_response,
    parse_anthropic_usage,
    parse_openai_usage,
)
from app.modules.ai_platform.models.gateway import (
    AIGatewayModelRoute,
    AIGatewayProvider,
    AIGatewaySourceRule,
)

logger = logging.getLogger(__name__)


@dataclass
class ResolvedTarget:
    provider: AIGatewayProvider
    upstream_model: str
    route_alias: str | None
    bucket: str


def _normalize_anthropic_base(base_url: str | None) -> str:
    base = (base_url or "https://api.anthropic.com").strip().rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    return base


def _normalize_openai_base(base_url: str | None) -> str:
    base = (base_url or "https://api.openai.com/v1").strip().rstrip("/")
    if not base.endswith("/v1") and not any(base.endswith(s) for s in ("/v2", "/v3", "/v4", "/openai")):
        base = f"{base}/v1"
    return base


class GatewayEngine:
    """统一 LLM 网关调度内核"""

    async def resolve_candidates(
        self,
        db: AsyncSession,
        caller: GatewayCaller,
        requested_model: str,
        is_embedding: bool = False,
    ) -> list[ResolvedTarget]:
        """
        按 `来源规则 -> 逻辑模型路由 -> Provider 直连匹配 -> 旧 AIModelConfig 兜底` 解析有序候选链。
        """
        effective_alias = (requested_model or "").strip()

        # 1. 来源分流规则匹配（按 priority 降序）
        rule_stmt = (
            select(AIGatewaySourceRule)
            .where(
                AIGatewaySourceRule.tenant_id == caller.tenant_id,
                AIGatewaySourceRule.enabled.is_(True),
            )
            .order_by(AIGatewaySourceRule.priority.desc())
        )
        rules = list((await db.execute(rule_stmt)).scalars().all())
        for rule in rules:
            if not fnmatch.fnmatch(caller.source, rule.source_pattern or "*"):
                continue
            if rule.target_user_id and rule.target_user_id != caller.user_id:
                continue
            if rule.target_group_code and rule.target_group_code not in caller.group_codes:
                continue
            if not fnmatch.fnmatch(effective_alias or "default", rule.requested_model_pattern or "*"):
                continue
            effective_alias = rule.override_route_alias
            break

        # 预加载租户内所有启用的 Provider
        prov_stmt = select(AIGatewayProvider).where(
            AIGatewayProvider.tenant_id == caller.tenant_id,
            AIGatewayProvider.enabled.is_(True),
        )
        providers_by_id = {p.id: p for p in (await db.execute(prov_stmt)).scalars().all()}

        # 2. 查找 AIGatewayModelRoute
        route_stmt = select(AIGatewayModelRoute).where(
            AIGatewayModelRoute.tenant_id == caller.tenant_id,
            AIGatewayModelRoute.enabled.is_(True),
        )
        routes = list((await db.execute(route_stmt)).scalars().all())
        matched_route: AIGatewayModelRoute | None = None
        for r in routes:
            if effective_alias and r.alias.lower() == effective_alias.lower():
                matched_route = r
                break
        if matched_route is None:
            for r in routes:
                if is_embedding and r.is_default_embedding:
                    matched_route = r
                    break
                if not is_embedding and caller.source.endswith("_sub") and r.is_default_fast:
                    matched_route = r
                    break
                if not is_embedding and r.is_default_chat:
                    matched_route = r
                    break

        candidates: list[ResolvedTarget] = []
        if matched_route is not None:
            bucket = matched_route.bucket or infer_default_bucket(effective_alias, is_embedding=is_embedding)
            # 按权重随机洗牌主目标，使高权重优先但具备负载均衡与故障转移能力
            weighted_primaries: list[tuple[float, dict[str, Any]]] = []
            for item in matched_route.targets or []:
                if not isinstance(item, dict):
                    continue
                w = max(1, int(item.get("weight") or 100))
                score = random.random() ** (1.0 / w)
                weighted_primaries.append((score, item))
            weighted_primaries.sort(key=lambda pair: pair[0], reverse=True)

            ordered_items = [item for _, item in weighted_primaries] + [
                item for item in (matched_route.fallback_targets or []) if isinstance(item, dict)
            ]
            for item in ordered_items:
                try:
                    pid = uuid.UUID(str(item.get("provider_id")))
                except Exception:
                    continue
                prov = providers_by_id.get(pid)
                if prov is None:
                    continue
                up_model = str(item.get("upstream_model") or prov.default_model or effective_alias or "")
                candidates.append(
                    ResolvedTarget(
                        provider=prov,
                        upstream_model=up_model,
                        route_alias=matched_route.alias,
                        bucket=bucket,
                    )
                )
            # 若显式命中了路由别名但其所有目标 Provider 均已禁用/不存在，禁止静默跨厂商兜底串台
            if not candidates and effective_alias and matched_route.alias.lower() == effective_alias.lower():
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail={
                        "type": "error",
                        "error": {
                            "type": "api_error",
                            "message": f"模型路由 [{matched_route.alias}] 绑定的上游 Provider 均已禁用或不存在，请在「LLM 网关管理」中重新绑定可用 Provider",
                        },
                    },
                )

        # 3. 若未配置路由，按优先级直接使用已启用的 AIGatewayProvider
        if not candidates and providers_by_id:
            sorted_provs = sorted(providers_by_id.values(), key=lambda p: (p.priority, p.weight), reverse=True)
            for prov in sorted_provs:
                up_model = effective_alias or prov.default_model or ""
                candidates.append(
                    ResolvedTarget(
                        provider=prov,
                        upstream_model=up_model,
                        route_alias=None,
                        bucket=infer_default_bucket(up_model, is_embedding=is_embedding),
                    )
                )

        # 4. 零破坏兼容：若新网关表尚无任何 Provider，自动回退读取旧 ai_model_configs 表构造内存瞬态 Provider
        if not candidates:
            legacy_stmt = select(AIModelConfig).where(AIModelConfig.tenant_id == caller.tenant_id)
            legacy_rows = list((await db.execute(legacy_stmt)).scalars().all())
            legacy_rows.sort(key=lambda r: (bool(r.is_default_global), bool(r.is_default_generate)), reverse=True)
            for row in legacy_rows:
                p_low = (row.provider or "openai").lower()
                if p_low in ("ccr-proxy", "ccr_proxy"):
                    ptype = "ccr_proxy"
                elif p_low == "anthropic":
                    ptype = "anthropic"
                elif p_low == "gemini":
                    ptype = "gemini"
                elif p_low == "mock":
                    ptype = "mock"
                else:
                    ptype = "openai_compat"
                transient = AIGatewayProvider(
                    id=row.id,
                    tenant_id=row.tenant_id,
                    name=f"legacy:{row.name}",
                    provider_type=ptype,
                    base_url=row.base_url,
                    api_key_enc=row.api_key or "",
                    api_key_masked="****",
                    default_model=row.model,
                    timeout_seconds=180,
                    max_concurrency=50,
                    enabled=True,
                )
                up_model = effective_alias or row.model
                candidates.append(
                    ResolvedTarget(
                        provider=transient,
                        upstream_model=up_model,
                        route_alias="legacy_fallback",
                        bucket=infer_default_bucket(up_model, is_embedding=is_embedding),
                    )
                )

        # 过滤掉当前处于熔断打开期的节点（若全部熔断则保留排第一的节点做兜底尝试）
        available = [
            c for c in candidates if circuit_manager.is_available(c.provider.id, c.provider.max_concurrency)
        ]
        return available or candidates[:1]

    # ===================== Anthropic /gw/v1/messages =====================

    async def handle_anthropic_messages(
        self,
        request: Request,
        db: AsyncSession,
        caller: GatewayCaller,
        body: dict[str, Any],
    ) -> JSONResponse | StreamingResponse:
        requested_model = str(body.get("model") or "default")
        is_stream = bool(body.get("stream", False))
        candidates = await self.resolve_candidates(db, caller, requested_model, is_embedding=False)
        if not candidates:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "type": "error",
                    "error": {
                        "type": "api_error",
                        "message": "网关尚未配置任何可用上游模型 Provider，请在「LLM 网关管理」中添加模型服务商",
                    },
                },
            )

        await enforce_caller_quota(db, caller, candidates[0].bucket)
        est_in_tokens = estimate_anthropic_payload_tokens(body)
        start_ns = time.perf_counter_ns()
        last_error_detail: Any = None
        last_status = 502

        for idx, target in enumerate(candidates):
            prov = target.provider
            ptype = (prov.provider_type or "openai_compat").lower()

            if ptype == "mock":
                return await self._serve_mock_anthropic(caller, body, target, is_stream, est_in_tokens, start_ns)

            api_key = circuit_manager.pick_decrypted_api_key(prov)
            timeout = httpx.Timeout(connect=10.0, read=float(prov.timeout_seconds or 180), write=30.0, pool=10.0)

            try:
                if ptype in ("anthropic", "ccr_proxy"):
                    return await self._invoke_native_anthropic_upstream(
                        request=request,
                        caller=caller,
                        body=body,
                        target=target,
                        api_key=api_key,
                        timeout=timeout,
                        is_stream=is_stream,
                        est_in_tokens=est_in_tokens,
                        start_ns=start_ns,
                        allow_failover=(idx < len(candidates) - 1),
                    )
                else:
                    # openai_compat 或 gemini(兼容端点) -> 跨协议转换
                    return await self._invoke_openai_for_anthropic_caller(
                        request=request,
                        caller=caller,
                        body=body,
                        target=target,
                        api_key=api_key,
                        timeout=timeout,
                        is_stream=is_stream,
                        est_in_tokens=est_in_tokens,
                        start_ns=start_ns,
                        allow_failover=(idx < len(candidates) - 1),
                    )
            except _UpstreamRetryableFailure as retry_exc:
                circuit_manager.record_failure(prov.id, retry_exc.status_code)
                last_status = retry_exc.status_code
                last_error_detail = retry_exc.detail
                logger.warning(
                    "网关 Provider [%s] 调用失败(status=%s)，自动切换下一候选 (%d/%d)",
                    prov.name,
                    retry_exc.status_code,
                    idx + 1,
                    len(candidates),
                )
                continue

        latency_ms = int((time.perf_counter_ns() - start_ns) / 1_000_000)
        await record_gateway_usage_independent(
            caller=caller,
            protocol="anthropic",
            is_stream=is_stream,
            requested_model=requested_model,
            resolved_route_alias=candidates[-1].route_alias,
            resolved_provider_id=candidates[-1].provider.id,
            resolved_provider_name=candidates[-1].provider.name,
            resolved_model=candidates[-1].upstream_model,
            fallback_bucket=candidates[-1].bucket,
            usage=UsageStats(),
            latency_ms=latency_ms,
            status_code=last_status,
            error_code="all_upstreams_failed",
        )
        raise HTTPException(status_code=last_status, detail=last_error_detail or "所有上游模型节点均不可用")

    async def _invoke_native_anthropic_upstream(
        self,
        *,
        request: Request,
        caller: GatewayCaller,
        body: dict[str, Any],
        target: ResolvedTarget,
        api_key: str,
        timeout: httpx.Timeout,
        is_stream: bool,
        est_in_tokens: int,
        start_ns: int,
        allow_failover: bool,
    ) -> JSONResponse | StreamingResponse:
        prov = target.provider
        base_url = _normalize_anthropic_base(prov.base_url)
        up_body = dict(body)
        if target.upstream_model:
            up_body["model"] = target.upstream_model
        elif prov.provider_type == "ccr_proxy":
            up_body.pop("model", None)

        headers: dict[str, str] = {
            "content-type": "application/json",
            "anthropic-version": request.headers.get("anthropic-version") or "2023-06-01",
        }
        if request.headers.get("anthropic-beta"):
            headers["anthropic-beta"] = request.headers["anthropic-beta"]
        if prov.provider_type == "ccr_proxy":
            headers["Authorization"] = f"Bearer {api_key}"
        else:
            headers["x-api-key"] = api_key
            headers["Authorization"] = f"Bearer {api_key}"
        for hk, hv in ((prov.extra_config or {}).get("headers") or {}).items():
            headers[str(hk)] = str(hv)

        requested_model = str(body.get("model") or target.upstream_model or "default")
        sem = circuit_manager.get_semaphore(prov.id, prov.max_concurrency)

        if not is_stream:
            async with sem:
                try:
                    async with httpx.AsyncClient(timeout=timeout) as client:
                        resp = await client.post(f"{base_url}/v1/messages", json=up_body, headers=headers)
                except httpx.RequestError as exc:
                    raise _UpstreamRetryableFailure(502, f"上游连接异常: {exc}") from exc

            if resp.status_code in RETRYABLE_STATUS_CODES and allow_failover:
                raise _UpstreamRetryableFailure(resp.status_code, _safe_json_or_text(resp))
            if resp.status_code >= 400:
                circuit_manager.record_failure(prov.id, resp.status_code)
                raise HTTPException(status_code=resp.status_code, detail=_safe_json_or_text(resp))

            circuit_manager.record_success(prov.id)
            data = resp.json()
            usage = parse_anthropic_usage(data.get("usage"))
            latency_ms = int((time.perf_counter_ns() - start_ns) / 1_000_000)
            await record_gateway_usage_independent(
                caller=caller,
                protocol="anthropic",
                is_stream=False,
                requested_model=requested_model,
                resolved_route_alias=target.route_alias,
                resolved_provider_id=prov.id,
                resolved_provider_name=prov.name,
                resolved_model=target.upstream_model or data.get("model") or requested_model,
                fallback_bucket=target.bucket,
                usage=usage,
                latency_ms=latency_ms,
                status_code=200,
            )
            return JSONResponse(content=data)

        # 流式透传：先建立连接校验 HTTP 状态码，支持首包前 Failover
        client = httpx.AsyncClient(timeout=timeout)
        await sem.acquire()
        try:
            req = client.build_request("POST", f"{base_url}/v1/messages", json=up_body, headers=headers)
            resp = await client.send(req, stream=True)
        except httpx.RequestError as exc:
            sem.release()
            await client.aclose()
            raise _UpstreamRetryableFailure(502, f"上游流式连接异常: {exc}") from exc

        if resp.status_code >= 400:
            err_bytes = await resp.aread()
            status_code = resp.status_code
            await resp.aclose()
            sem.release()
            await client.aclose()
            try:
                err_payload = json.loads(err_bytes.decode("utf-8", errors="replace"))
            except Exception:
                err_payload = err_bytes.decode("utf-8", errors="replace")
            if status_code in RETRYABLE_STATUS_CODES and allow_failover:
                raise _UpstreamRetryableFailure(status_code, err_payload)
            circuit_manager.record_failure(prov.id, status_code)
            raise HTTPException(status_code=status_code, detail=err_payload)

        circuit_manager.record_success(prov.id)

        async def _stream_generator() -> AsyncIterator[bytes]:
            usage = UsageStats(input_tokens=est_in_tokens)
            out_chars = 0
            err_code: str | None = None
            try:
                async for line in resp.aiter_lines():
                    if await request.is_disconnected():
                        err_code = "client_cancelled"
                        break
                    if line.startswith("data:"):
                        raw = line[5:].strip()
                        if raw and raw != "[DONE]":
                            try:
                                evt = json.loads(raw)
                                etype = evt.get("type")
                                if etype == "message_start":
                                    parse_anthropic_usage((evt.get("message") or {}).get("usage"), usage)
                                elif etype == "message_delta":
                                    parse_anthropic_usage(evt.get("usage"), usage)
                                elif etype == "content_block_delta":
                                    d = evt.get("delta") or {}
                                    out_chars += len(
                                        str(d.get("text") or d.get("thinking") or d.get("partial_json") or "")
                                    )
                            except Exception:
                                pass
                    yield f"{line}\n".encode("utf-8")
            except asyncio.CancelledError:
                err_code = "client_cancelled"
                raise
            finally:
                if usage.output_tokens == 0 and out_chars > 0:
                    usage.output_tokens = max(1, int(out_chars / 3.2))
                await resp.aclose()
                sem.release()
                await client.aclose()
                latency_ms = int((time.perf_counter_ns() - start_ns) / 1_000_000)
                await record_gateway_usage_independent(
                    caller=caller,
                    protocol="anthropic",
                    is_stream=True,
                    requested_model=requested_model,
                    resolved_route_alias=target.route_alias,
                    resolved_provider_id=prov.id,
                    resolved_provider_name=prov.name,
                    resolved_model=target.upstream_model or requested_model,
                    fallback_bucket=target.bucket,
                    usage=usage,
                    latency_ms=latency_ms,
                    status_code=200,
                    error_code=err_code,
                )

        import asyncio

        return StreamingResponse(_stream_generator(), media_type="text/event-stream")

    async def _invoke_openai_for_anthropic_caller(
        self,
        *,
        request: Request,
        caller: GatewayCaller,
        body: dict[str, Any],
        target: ResolvedTarget,
        api_key: str,
        timeout: httpx.Timeout,
        is_stream: bool,
        est_in_tokens: int,
        start_ns: int,
        allow_failover: bool,
    ) -> JSONResponse | StreamingResponse:
        prov = target.provider
        requested_model = str(body.get("model") or target.upstream_model or "default")
        up_model = target.upstream_model or requested_model
        if prov.provider_type == "gemini" and not prov.base_url:
            base_url = "https://generativelanguage.googleapis.com/v1beta/openai"
        else:
            base_url = _normalize_openai_base(prov.base_url)

        is_gemini = (prov.provider_type or "").lower() == "gemini" or "gemini" in (up_model or "").lower()
        oai_req = anthropic_to_openai_request(
            body,
            upstream_model=up_model,
            stream=is_stream,
            is_gemini=is_gemini,
        )
        headers = {
            "content-type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }
        for hk, hv in ((prov.extra_config or {}).get("headers") or {}).items():
            headers[str(hk)] = str(hv)

        sem = circuit_manager.get_semaphore(prov.id, prov.max_concurrency)

        if not is_stream:
            async with sem:
                try:
                    async with httpx.AsyncClient(timeout=timeout) as client:
                        resp = await client.post(f"{base_url}/chat/completions", json=oai_req, headers=headers)
                except httpx.RequestError as exc:
                    raise _UpstreamRetryableFailure(502, f"上游连接异常: {exc}") from exc

            if resp.status_code in RETRYABLE_STATUS_CODES and allow_failover:
                raise _UpstreamRetryableFailure(resp.status_code, _safe_json_or_text(resp))
            if resp.status_code >= 400:
                circuit_manager.record_failure(prov.id, resp.status_code)
                raise HTTPException(status_code=resp.status_code, detail=_safe_json_or_text(resp))

            circuit_manager.record_success(prov.id)
            anth_resp, usage = openai_to_anthropic_response(
                resp.json(), requested_model=up_model or requested_model
            )
            if usage.input_tokens == 0:
                usage.input_tokens = est_in_tokens
            latency_ms = int((time.perf_counter_ns() - start_ns) / 1_000_000)
            await record_gateway_usage_independent(
                caller=caller,
                protocol="anthropic",
                is_stream=False,
                requested_model=requested_model,
                resolved_route_alias=target.route_alias,
                resolved_provider_id=prov.id,
                resolved_provider_name=prov.name,
                resolved_model=up_model,
                fallback_bucket=target.bucket,
                usage=usage,
                latency_ms=latency_ms,
                status_code=200,
            )
            return JSONResponse(content=anth_resp)

        # 流式 OpenAI -> Anthropic 状态机转换
        client = httpx.AsyncClient(timeout=timeout)
        await sem.acquire()
        try:
            req = client.build_request("POST", f"{base_url}/chat/completions", json=oai_req, headers=headers)
            resp = await client.send(req, stream=True)
        except httpx.RequestError as exc:
            sem.release()
            await client.aclose()
            raise _UpstreamRetryableFailure(502, f"上游流式连接异常: {exc}") from exc

        if resp.status_code >= 400:
            # 部分 OpenAI 兼容服务端不认识 stream_options，自动降级重试一次去掉 stream_options
            if resp.status_code == 400 and "stream_options" in oai_req:
                await resp.aclose()
                oai_req.pop("stream_options", None)
                req2 = client.build_request("POST", f"{base_url}/chat/completions", json=oai_req, headers=headers)
                resp = await client.send(req2, stream=True)

        if resp.status_code >= 400:
            err_bytes = await resp.aread()
            status_code = resp.status_code
            await resp.aclose()
            sem.release()
            await client.aclose()
            try:
                err_payload = json.loads(err_bytes.decode("utf-8", errors="replace"))
            except Exception:
                err_payload = err_bytes.decode("utf-8", errors="replace")
            if status_code in RETRYABLE_STATUS_CODES and allow_failover:
                raise _UpstreamRetryableFailure(status_code, err_payload)
            circuit_manager.record_failure(prov.id, status_code)
            raise HTTPException(status_code=status_code, detail=err_payload)

        circuit_manager.record_success(prov.id)
        translator = OpenAIToAnthropicStreamTranslator(
            requested_model=up_model or requested_model, estimated_input_tokens=est_in_tokens
        )

        async def _translated_stream() -> AsyncIterator[bytes]:
            import asyncio

            err_code: str | None = None

            async def _guarded_lines() -> AsyncIterator[str]:
                nonlocal err_code
                async for ln in resp.aiter_lines():
                    if await request.is_disconnected():
                        err_code = "client_cancelled"
                        break
                    yield ln

            try:
                async for chunk_bytes in translator.translate_lines(_guarded_lines()):
                    yield chunk_bytes
            except asyncio.CancelledError:
                err_code = "client_cancelled"
                raise
            finally:
                await resp.aclose()
                sem.release()
                await client.aclose()
                latency_ms = int((time.perf_counter_ns() - start_ns) / 1_000_000)
                await record_gateway_usage_independent(
                    caller=caller,
                    protocol="anthropic",
                    is_stream=True,
                    requested_model=requested_model,
                    resolved_route_alias=target.route_alias,
                    resolved_provider_id=prov.id,
                    resolved_provider_name=prov.name,
                    resolved_model=up_model,
                    fallback_bucket=target.bucket,
                    usage=translator.usage,
                    latency_ms=latency_ms,
                    status_code=200,
                    error_code=err_code,
                )

        return StreamingResponse(_translated_stream(), media_type="text/event-stream")

    # ===================== Anthropic /gw/v1/messages/count_tokens =====================

    async def handle_count_tokens(
        self,
        request: Request,
        db: AsyncSession,
        caller: GatewayCaller,
        body: dict[str, Any],
    ) -> dict[str, int]:
        """Claude Code CLI 依赖的 Token 预估端点：优先走原生 Anthropic 上游，失败或非 Anthropic 时走本地估算"""
        requested_model = str(body.get("model") or "default")
        candidates = await self.resolve_candidates(db, caller, requested_model, is_embedding=False)
        for target in candidates:
            prov = target.provider
            if (prov.provider_type or "").lower() in ("anthropic", "ccr_proxy"):
                api_key = circuit_manager.pick_decrypted_api_key(prov)
                base_url = _normalize_anthropic_base(prov.base_url)
                up_body = dict(body)
                if target.upstream_model:
                    up_body["model"] = target.upstream_model
                headers = {
                    "content-type": "application/json",
                    "anthropic-version": request.headers.get("anthropic-version") or "2023-06-01",
                    "x-api-key": api_key,
                    "Authorization": f"Bearer {api_key}",
                }
                try:
                    async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
                        resp = await client.post(f"{base_url}/v1/messages/count_tokens", json=up_body, headers=headers)
                        if resp.status_code == 200:
                            data = resp.json()
                            if "input_tokens" in data:
                                return {"input_tokens": int(data["input_tokens"])}
                except Exception:
                    pass
                break

        return {"input_tokens": estimate_anthropic_payload_tokens(body)}

    # ===================== OpenAI /gw/v1/chat/completions =====================

    async def handle_openai_chat(
        self,
        request: Request,
        db: AsyncSession,
        caller: GatewayCaller,
        body: dict[str, Any],
    ) -> JSONResponse | StreamingResponse:
        requested_model = str(body.get("model") or "default")
        is_stream = bool(body.get("stream", False))
        candidates = await self.resolve_candidates(db, caller, requested_model, is_embedding=False)
        if not candidates:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"error": {"message": "网关尚未配置任何可用上游模型 Provider", "type": "server_error"}},
            )

        await enforce_caller_quota(db, caller, candidates[0].bucket)
        est_in_tokens = estimate_text_tokens(json.dumps(body.get("messages") or [], ensure_ascii=False))
        start_ns = time.perf_counter_ns()
        last_detail: Any = None
        last_status = 502

        for idx, target in enumerate(candidates):
            prov = target.provider
            ptype = (prov.provider_type or "openai_compat").lower()
            if ptype == "mock":
                return await self._serve_mock_openai(caller, body, target, is_stream, est_in_tokens, start_ns)

            api_key = circuit_manager.pick_decrypted_api_key(prov)
            timeout = httpx.Timeout(connect=10.0, read=float(prov.timeout_seconds or 180), write=30.0, pool=10.0)
            allow_failover = idx < len(candidates) - 1

            try:
                if ptype in ("anthropic", "ccr_proxy"):
                    return await self._invoke_anthropic_for_openai_caller(
                        request=request,
                        caller=caller,
                        body=body,
                        target=target,
                        api_key=api_key,
                        timeout=timeout,
                        is_stream=is_stream,
                        est_in_tokens=est_in_tokens,
                        start_ns=start_ns,
                        allow_failover=allow_failover,
                    )
                return await self._invoke_native_openai_upstream(
                    request=request,
                    caller=caller,
                    body=body,
                    target=target,
                    api_key=api_key,
                    timeout=timeout,
                    is_stream=is_stream,
                    est_in_tokens=est_in_tokens,
                    start_ns=start_ns,
                    allow_failover=allow_failover,
                )
            except _UpstreamRetryableFailure as retry_exc:
                circuit_manager.record_failure(prov.id, retry_exc.status_code)
                last_status = retry_exc.status_code
                last_detail = retry_exc.detail
                continue

        raise HTTPException(status_code=last_status, detail=last_detail or "所有上游模型节点均不可用")

    async def _invoke_native_openai_upstream(
        self,
        *,
        request: Request,
        caller: GatewayCaller,
        body: dict[str, Any],
        target: ResolvedTarget,
        api_key: str,
        timeout: httpx.Timeout,
        is_stream: bool,
        est_in_tokens: int,
        start_ns: int,
        allow_failover: bool,
    ) -> JSONResponse | StreamingResponse:
        prov = target.provider
        requested_model = str(body.get("model") or target.upstream_model or "default")
        up_model = target.upstream_model or requested_model
        base_url = (
            "https://generativelanguage.googleapis.com/v1beta/openai"
            if prov.provider_type == "gemini" and not prov.base_url
            else _normalize_openai_base(prov.base_url)
        )
        up_body = dict(body)
        up_body["model"] = up_model
        if is_stream:
            up_body.setdefault("stream_options", {"include_usage": True})

        headers = {"content-type": "application/json", "Authorization": f"Bearer {api_key}"}
        for hk, hv in ((prov.extra_config or {}).get("headers") or {}).items():
            headers[str(hk)] = str(hv)

        sem = circuit_manager.get_semaphore(prov.id, prov.max_concurrency)
        if not is_stream:
            async with sem:
                try:
                    async with httpx.AsyncClient(timeout=timeout) as client:
                        resp = await client.post(f"{base_url}/chat/completions", json=up_body, headers=headers)
                except httpx.RequestError as exc:
                    raise _UpstreamRetryableFailure(502, f"上游连接异常: {exc}") from exc

            if resp.status_code in RETRYABLE_STATUS_CODES and allow_failover:
                raise _UpstreamRetryableFailure(resp.status_code, _safe_json_or_text(resp))
            if resp.status_code >= 400:
                circuit_manager.record_failure(prov.id, resp.status_code)
                raise HTTPException(status_code=resp.status_code, detail=_safe_json_or_text(resp))

            circuit_manager.record_success(prov.id)
            data = resp.json()
            usage = parse_openai_usage(data.get("usage"))
            if usage.input_tokens == 0:
                usage.input_tokens = est_in_tokens
            latency_ms = int((time.perf_counter_ns() - start_ns) / 1_000_000)
            await record_gateway_usage_independent(
                caller=caller,
                protocol="openai",
                is_stream=False,
                requested_model=requested_model,
                resolved_route_alias=target.route_alias,
                resolved_provider_id=prov.id,
                resolved_provider_name=prov.name,
                resolved_model=up_model,
                fallback_bucket=target.bucket,
                usage=usage,
                latency_ms=latency_ms,
                status_code=200,
            )
            return JSONResponse(content=data)

        client = httpx.AsyncClient(timeout=timeout)
        await sem.acquire()
        try:
            req = client.build_request("POST", f"{base_url}/chat/completions", json=up_body, headers=headers)
            resp = await client.send(req, stream=True)
        except httpx.RequestError as exc:
            sem.release()
            await client.aclose()
            raise _UpstreamRetryableFailure(502, f"上游流式连接异常: {exc}") from exc

        if resp.status_code == 400 and "stream_options" in up_body:
            await resp.aclose()
            up_body.pop("stream_options", None)
            req2 = client.build_request("POST", f"{base_url}/chat/completions", json=up_body, headers=headers)
            resp = await client.send(req2, stream=True)

        if resp.status_code >= 400:
            err_bytes = await resp.aread()
            code = resp.status_code
            await resp.aclose()
            sem.release()
            await client.aclose()
            err_obj = _decode_bytes_json_or_str(err_bytes)
            if code in RETRYABLE_STATUS_CODES and allow_failover:
                raise _UpstreamRetryableFailure(code, err_obj)
            circuit_manager.record_failure(prov.id, code)
            raise HTTPException(status_code=code, detail=err_obj)

        circuit_manager.record_success(prov.id)

        async def _oai_stream() -> AsyncIterator[bytes]:
            import asyncio

            usage = UsageStats(input_tokens=est_in_tokens)
            out_chars = 0
            err_code: str | None = None
            try:
                async for line in resp.aiter_lines():
                    if await request.is_disconnected():
                        err_code = "client_cancelled"
                        break
                    if line.startswith("data:"):
                        raw = line[5:].strip()
                        if raw and raw != "[DONE]":
                            try:
                                chunk = json.loads(raw)
                                if chunk.get("usage"):
                                    parse_openai_usage(chunk["usage"], usage)
                                choices = chunk.get("choices") or []
                                if choices:
                                    d = choices[0].get("delta") or {}
                                    out_chars += len(str(d.get("content") or d.get("reasoning_content") or ""))
                            except Exception:
                                pass
                    yield f"{line}\n".encode("utf-8")
            except asyncio.CancelledError:
                err_code = "client_cancelled"
                raise
            finally:
                if usage.output_tokens == 0 and out_chars > 0:
                    usage.output_tokens = max(1, int(out_chars / 3.2))
                await resp.aclose()
                sem.release()
                await client.aclose()
                latency_ms = int((time.perf_counter_ns() - start_ns) / 1_000_000)
                await record_gateway_usage_independent(
                    caller=caller,
                    protocol="openai",
                    is_stream=True,
                    requested_model=requested_model,
                    resolved_route_alias=target.route_alias,
                    resolved_provider_id=prov.id,
                    resolved_provider_name=prov.name,
                    resolved_model=up_model,
                    fallback_bucket=target.bucket,
                    usage=usage,
                    latency_ms=latency_ms,
                    status_code=200,
                    error_code=err_code,
                )

        return StreamingResponse(_oai_stream(), media_type="text/event-stream")

    async def _invoke_anthropic_for_openai_caller(
        self,
        *,
        request: Request,
        caller: GatewayCaller,
        body: dict[str, Any],
        target: ResolvedTarget,
        api_key: str,
        timeout: httpx.Timeout,
        is_stream: bool,
        est_in_tokens: int,
        start_ns: int,
        allow_failover: bool,
    ) -> JSONResponse | StreamingResponse:
        prov = target.provider
        requested_model = str(body.get("model") or target.upstream_model or "default")
        up_model = target.upstream_model or requested_model
        base_url = _normalize_anthropic_base(prov.base_url)
        anth_req = openai_to_anthropic_request(body, upstream_model=up_model, stream=is_stream)
        if prov.provider_type == "ccr_proxy" and not target.upstream_model:
            anth_req.pop("model", None)

        headers: dict[str, str] = {
            "content-type": "application/json",
            "anthropic-version": "2023-06-01",
            "Authorization": f"Bearer {api_key}",
        }
        if prov.provider_type != "ccr_proxy":
            headers["x-api-key"] = api_key

        sem = circuit_manager.get_semaphore(prov.id, prov.max_concurrency)
        if not is_stream:
            async with sem:
                try:
                    async with httpx.AsyncClient(timeout=timeout) as client:
                        resp = await client.post(f"{base_url}/v1/messages", json=anth_req, headers=headers)
                except httpx.RequestError as exc:
                    raise _UpstreamRetryableFailure(502, f"上游连接异常: {exc}") from exc

            if resp.status_code in RETRYABLE_STATUS_CODES and allow_failover:
                raise _UpstreamRetryableFailure(resp.status_code, _safe_json_or_text(resp))
            if resp.status_code >= 400:
                circuit_manager.record_failure(prov.id, resp.status_code)
                raise HTTPException(status_code=resp.status_code, detail=_safe_json_or_text(resp))

            circuit_manager.record_success(prov.id)
            oai_resp, usage = anthropic_to_openai_response(resp.json(), requested_model=requested_model)
            if usage.input_tokens == 0:
                usage.input_tokens = est_in_tokens
            latency_ms = int((time.perf_counter_ns() - start_ns) / 1_000_000)
            await record_gateway_usage_independent(
                caller=caller,
                protocol="openai",
                is_stream=False,
                requested_model=requested_model,
                resolved_route_alias=target.route_alias,
                resolved_provider_id=prov.id,
                resolved_provider_name=prov.name,
                resolved_model=up_model,
                fallback_bucket=target.bucket,
                usage=usage,
                latency_ms=latency_ms,
                status_code=200,
            )
            return JSONResponse(content=oai_resp)

        client = httpx.AsyncClient(timeout=timeout)
        await sem.acquire()
        try:
            req = client.build_request("POST", f"{base_url}/v1/messages", json=anth_req, headers=headers)
            resp = await client.send(req, stream=True)
        except httpx.RequestError as exc:
            sem.release()
            await client.aclose()
            raise _UpstreamRetryableFailure(502, f"上游流式连接异常: {exc}") from exc

        if resp.status_code >= 400:
            err_bytes = await resp.aread()
            code = resp.status_code
            await resp.aclose()
            sem.release()
            await client.aclose()
            err_obj = _decode_bytes_json_or_str(err_bytes)
            if code in RETRYABLE_STATUS_CODES and allow_failover:
                raise _UpstreamRetryableFailure(code, err_obj)
            circuit_manager.record_failure(prov.id, code)
            raise HTTPException(status_code=code, detail=err_obj)

        circuit_manager.record_success(prov.id)
        translator = AnthropicToOpenAIStreamTranslator(requested_model=requested_model)

        async def _translated_oai_stream() -> AsyncIterator[bytes]:
            import asyncio

            err_code: str | None = None

            async def _guarded() -> AsyncIterator[str]:
                nonlocal err_code
                async for ln in resp.aiter_lines():
                    if await request.is_disconnected():
                        err_code = "client_cancelled"
                        break
                    yield ln

            try:
                async for b in translator.translate_lines(_guarded()):
                    yield b
            except asyncio.CancelledError:
                err_code = "client_cancelled"
                raise
            finally:
                await resp.aclose()
                sem.release()
                await client.aclose()
                latency_ms = int((time.perf_counter_ns() - start_ns) / 1_000_000)
                await record_gateway_usage_independent(
                    caller=caller,
                    protocol="openai",
                    is_stream=True,
                    requested_model=requested_model,
                    resolved_route_alias=target.route_alias,
                    resolved_provider_id=prov.id,
                    resolved_provider_name=prov.name,
                    resolved_model=up_model,
                    fallback_bucket=target.bucket,
                    usage=translator.usage,
                    latency_ms=latency_ms,
                    status_code=200,
                    error_code=err_code,
                )

        return StreamingResponse(_translated_oai_stream(), media_type="text/event-stream")

    # ===================== Embeddings /gw/v1/embeddings =====================

    async def handle_embeddings(
        self,
        db: AsyncSession,
        caller: GatewayCaller,
        body: dict[str, Any],
    ) -> JSONResponse:
        requested_model = str(body.get("model") or "text-embedding-3-small")
        candidates = await self.resolve_candidates(db, caller, requested_model, is_embedding=True)
        if not candidates:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"error": {"message": "网关尚未配置任何可用 Embedding Provider"}},
            )
        await enforce_caller_quota(db, caller, "embedding")
        start_ns = time.perf_counter_ns()
        last_status = 502
        last_detail: Any = None

        for idx, target in enumerate(candidates):
            prov = target.provider
            if (prov.provider_type or "").lower() == "mock":
                inp = body.get("input")
                items = inp if isinstance(inp, list) else [str(inp or "")]
                vecs = [
                    {"object": "embedding", "index": i, "embedding": [0.01 * ((i + j) % 10) for j in range(1536)]}
                    for i, _ in enumerate(items)
                ]
                toks = sum(estimate_text_tokens(str(x)) for x in items)
                await record_gateway_usage_independent(
                    caller=caller,
                    protocol="embeddings",
                    is_stream=False,
                    requested_model=requested_model,
                    resolved_route_alias=target.route_alias,
                    resolved_provider_id=prov.id,
                    resolved_provider_name=prov.name,
                    resolved_model="mock-embedding",
                    fallback_bucket="embedding",
                    usage=UsageStats(input_tokens=toks),
                    latency_ms=1,
                )
                return JSONResponse(
                    content={
                        "object": "list",
                        "data": vecs,
                        "model": requested_model,
                        "usage": {"prompt_tokens": toks, "total_tokens": toks},
                    }
                )

            api_key = circuit_manager.pick_decrypted_api_key(prov)
            base_url = _normalize_openai_base(prov.base_url)
            up_body = dict(body)
            up_body["model"] = target.upstream_model or requested_model
            headers = {"content-type": "application/json", "Authorization": f"Bearer {api_key}"}

            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(60.0)) as client:
                    resp = await client.post(f"{base_url}/embeddings", json=up_body, headers=headers)
            except httpx.RequestError as exc:
                circuit_manager.record_failure(prov.id, 502)
                last_detail = str(exc)
                continue

            if resp.status_code in RETRYABLE_STATUS_CODES and idx < len(candidates) - 1:
                circuit_manager.record_failure(prov.id, resp.status_code)
                last_status = resp.status_code
                last_detail = _safe_json_or_text(resp)
                continue
            if resp.status_code >= 400:
                circuit_manager.record_failure(prov.id, resp.status_code)
                raise HTTPException(status_code=resp.status_code, detail=_safe_json_or_text(resp))

            circuit_manager.record_success(prov.id)
            data = resp.json()
            usage = parse_openai_usage(data.get("usage"))
            latency_ms = int((time.perf_counter_ns() - start_ns) / 1_000_000)
            await record_gateway_usage_independent(
                caller=caller,
                protocol="embeddings",
                is_stream=False,
                requested_model=requested_model,
                resolved_route_alias=target.route_alias,
                resolved_provider_id=prov.id,
                resolved_provider_name=prov.name,
                resolved_model=up_body["model"],
                fallback_bucket="embedding",
                usage=usage,
                latency_ms=latency_ms,
                status_code=200,
            )
            return JSONResponse(content=data)

        raise HTTPException(status_code=last_status, detail=last_detail or "Embedding 上游不可用")

    # ===================== Mock 本地离线联调响应 =====================

    async def _serve_mock_anthropic(
        self,
        caller: GatewayCaller,
        body: dict[str, Any],
        target: ResolvedTarget,
        is_stream: bool,
        est_in_tokens: int,
        start_ns: int,
    ) -> JSONResponse | StreamingResponse:
        requested_model = str(body.get("model") or "mock-claude")
        reply_text = f"[AI-Gateway Mock] 已收到来自 {caller.username} ({caller.source}) 的请求。"
        usage = UsageStats(input_tokens=est_in_tokens, output_tokens=estimate_text_tokens(reply_text))
        await record_gateway_usage_independent(
            caller=caller,
            protocol="anthropic",
            is_stream=is_stream,
            requested_model=requested_model,
            resolved_route_alias=target.route_alias,
            resolved_provider_id=target.provider.id,
            resolved_provider_name=target.provider.name,
            resolved_model="mock",
            fallback_bucket=target.bucket,
            usage=usage,
            latency_ms=int((time.perf_counter_ns() - start_ns) / 1_000_000),
        )
        if not is_stream:
            return JSONResponse(
                content={
                    "id": f"msg_mock_{secrets.token_hex(8)}",
                    "type": "message",
                    "role": "assistant",
                    "model": requested_model,
                    "content": [{"type": "text", "text": reply_text}],
                    "stop_reason": "end_turn",
                    "stop_sequence": None,
                    "usage": {
                        "input_tokens": usage.input_tokens,
                        "cache_creation_input_tokens": 0,
                        "cache_read_input_tokens": 0,
                        "output_tokens": usage.output_tokens,
                    },
                }
            )

        async def _mock_sse() -> AsyncIterator[bytes]:
            msg_id = f"msg_mock_{secrets.token_hex(8)}"
            events = [
                (
                    "message_start",
                    {
                        "type": "message_start",
                        "message": {
                            "id": msg_id,
                            "type": "message",
                            "role": "assistant",
                            "model": requested_model,
                            "content": [],
                            "stop_reason": None,
                            "stop_sequence": None,
                            "usage": {"input_tokens": usage.input_tokens, "output_tokens": 0},
                        },
                    },
                ),
                (
                    "content_block_start",
                    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                ),
                (
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "text_delta", "text": reply_text},
                    },
                ),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                (
                    "message_delta",
                    {
                        "type": "message_delta",
                        "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                        "usage": {"output_tokens": usage.output_tokens},
                    },
                ),
                ("message_stop", {"type": "message_stop"}),
            ]
            for ev_name, payload in events:
                yield f"event: {ev_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")

        return StreamingResponse(_mock_sse(), media_type="text/event-stream")

    async def _serve_mock_openai(
        self,
        caller: GatewayCaller,
        body: dict[str, Any],
        target: ResolvedTarget,
        is_stream: bool,
        est_in_tokens: int,
        start_ns: int,
    ) -> JSONResponse | StreamingResponse:
        requested_model = str(body.get("model") or "mock-gpt")
        reply_text = f"[AI-Gateway Mock] 已收到来自 {caller.username} ({caller.source}) 的请求。"
        usage = UsageStats(input_tokens=est_in_tokens, output_tokens=estimate_text_tokens(reply_text))
        await record_gateway_usage_independent(
            caller=caller,
            protocol="openai",
            is_stream=is_stream,
            requested_model=requested_model,
            resolved_route_alias=target.route_alias,
            resolved_provider_id=target.provider.id,
            resolved_provider_name=target.provider.name,
            resolved_model="mock",
            fallback_bucket=target.bucket,
            usage=usage,
            latency_ms=int((time.perf_counter_ns() - start_ns) / 1_000_000),
        )
        if not is_stream:
            return JSONResponse(
                content={
                    "id": f"chatcmpl-mock-{secrets.token_hex(8)}",
                    "object": "chat.completion",
                    "created": int(time.time()),
                    "model": requested_model,
                    "choices": [
                        {"index": 0, "message": {"role": "assistant", "content": reply_text}, "finish_reason": "stop"}
                    ],
                    "usage": {
                        "prompt_tokens": usage.input_tokens,
                        "completion_tokens": usage.output_tokens,
                        "total_tokens": usage.total_tokens,
                    },
                }
            )

        async def _mock_oai_sse() -> AsyncIterator[bytes]:
            cid = f"chatcmpl-mock-{secrets.token_hex(8)}"
            chunk1 = {
                "id": cid,
                "object": "chat.completion.chunk",
                "created": int(time.time()),
                "model": requested_model,
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": reply_text}, "finish_reason": None}],
            }
            chunk2 = {
                "id": cid,
                "object": "chat.completion.chunk",
                "created": int(time.time()),
                "model": requested_model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {
                    "prompt_tokens": usage.input_tokens,
                    "completion_tokens": usage.output_tokens,
                    "total_tokens": usage.total_tokens,
                },
            }
            yield f"data: {json.dumps(chunk1, ensure_ascii=False)}\n\n".encode("utf-8")
            yield f"data: {json.dumps(chunk2, ensure_ascii=False)}\n\n".encode("utf-8")
            yield b"data: [DONE]\n\n"

        return StreamingResponse(_mock_oai_sse(), media_type="text/event-stream")


class _UpstreamRetryableFailure(Exception):
    def __init__(self, status_code: int, detail: Any) -> None:
        super().__init__(str(detail))
        self.status_code = status_code
        self.detail = detail


def _safe_json_or_text(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except Exception:
        return resp.text[:2000]


def _decode_bytes_json_or_str(raw: bytes) -> Any:
    text = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(text)
    except Exception:
        return text[:2000]


gateway_engine = GatewayEngine()
