"""
AI 平台唯一对外 Python 出入口（AIService Facade）

设计契约：
1. 仓库中所有业务模块（缺陷、用例生成、接口自愈、UI 自动化、报告摘要）统一只调 `ai_service`。
2. 进程内默认直接复用 `gateway_engine` 与统一配额/熔断/计费，无多余本地 HTTP 回环损耗；
   若配置为远程拆分部署，只需在此文件切换为远程 HTTP 转发，全仓调用方零改动。
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import httpx
from sqlalchemy import select

from app.core.config import settings
from app.core.crypto import sign_short_lived_session_token
from app.core.database import async_session_factory
from app.models.user import User
from app.modules.ai_platform.gateway.auth import GatewayCaller
from app.modules.ai_platform.gateway.circuit import circuit_manager
from app.modules.ai_platform.gateway.quota import (
    UsageStats,
    enforce_caller_quota,
    record_gateway_usage_independent,
)
from app.modules.ai_platform.gateway.router_engine import (
    _normalize_anthropic_base,
    _normalize_openai_base,
    gateway_engine,
)
from app.modules.ai_platform.gateway.translator import (
    anthropic_to_openai_response,
    estimate_text_tokens,
    openai_to_anthropic_request,
    parse_openai_usage,
)

logger = logging.getLogger(__name__)

DEFAULT_TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000000")


@dataclass
class AICompletionResult:
    content: str
    model: str
    provider_name: str = ""
    reasoning_content: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)


class AIServiceFacade:
    """全平台唯一 AI 能力服务门面"""

    @property
    def gateway_anthropic_base_url(self) -> str:
        return f"{settings.public_base_url.rstrip('/')}/gw"

    @property
    def gateway_openai_base_url(self) -> str:
        return f"{settings.public_base_url.rstrip('/')}/gw/v1"

    @property
    def mcp_endpoint_url(self) -> str:
        return f"{settings.public_base_url.rstrip('/')}/api/v1/mcp"

    def issue_session_token(
        self,
        *,
        user_id: uuid.UUID | str,
        tenant_id: uuid.UUID | str = DEFAULT_TENANT_ID,
        source: str = "internal",
        session_id: str | None = None,
        run_id: str | None = None,
        ttl_seconds: int = 86400,
    ) -> str:
        """为 Claude 会话、内置助手或内部异步任务签发短期网关令牌（不暴露上游真实 Key）"""
        return sign_short_lived_session_token(
            user_id=str(user_id),
            tenant_id=str(tenant_id),
            source=source,
            session_id=session_id,
            run_id=run_id,
            ttl_seconds=ttl_seconds,
            scopes=["gateway", "embeddings"],
        )

    async def _resolve_internal_caller(
        self,
        *,
        user_id: uuid.UUID | None,
        tenant_id: uuid.UUID | None,
        source: str,
        session_id: str | None = None,
        run_id: str | None = None,
    ) -> GatewayCaller:
        async with async_session_factory() as db:
            user: User | None = None
            if user_id:
                user = (await db.execute(select(User).where(User.id == user_id))).scalars().first()
            if user is None:
                # 定时任务/系统内部调用未显式传 user_id 时，归集到首个超级管理员以便统一计费追踪
                stmt = select(User).where(User.is_active.is_(True)).order_by(User.is_superuser.desc())
                if tenant_id:
                    stmt = stmt.where(User.tenant_id == tenant_id)
                user = (await db.execute(stmt)).scalars().first()

            if user is not None:
                return GatewayCaller(
                    user_id=user.id,
                    tenant_id=user.tenant_id,
                    username=user.username,
                    source=source,
                    session_id=session_id,
                    run_id=run_id,
                    is_superuser=bool(user.is_superuser),
                )

            return GatewayCaller(
                user_id=uuid.UUID(int=0),
                tenant_id=tenant_id or DEFAULT_TENANT_ID,
                username="system",
                source=source,
                session_id=session_id,
                run_id=run_id,
            )

    async def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str = "default",
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        temperature: float = 0.3,
        max_tokens: int = 4096,
        user_id: uuid.UUID | None = None,
        tenant_id: uuid.UUID | None = None,
        source: str = "internal_service",
        session_id: str | None = None,
        run_id: str | None = None,
    ) -> AICompletionResult:
        """
        进程内统一非流式对话补全（自动走网关模型路由、多桶配额、熔断切换与账单记录）。
        """
        caller = await self._resolve_internal_caller(
            user_id=user_id,
            tenant_id=tenant_id,
            source=source,
            session_id=session_id,
            run_id=run_id,
        )
        async with async_session_factory() as db:
            candidates = await gateway_engine.resolve_candidates(db, caller, model, is_embedding=False)
            if not candidates:
                raise RuntimeError("统一 AI 网关未找到任何可用模型服务商（请在 LLM 网关管理中配置 Provider）")
            if caller.user_id != uuid.UUID(int=0):
                await enforce_caller_quota(db, caller, candidates[0].bucket)

        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if tools:
            body["tools"] = tools
        if tool_choice is not None:
            body["tool_choice"] = tool_choice

        est_in = estimate_text_tokens(json.dumps(messages, ensure_ascii=False))
        start_ns = time.perf_counter_ns()
        last_err: Exception | None = None

        for target in candidates:
            prov = target.provider
            ptype = (prov.provider_type or "openai_compat").lower()
            up_model = target.upstream_model or model

            if ptype == "mock":
                txt = f"[AI-Platform Mock] 响应: {messages[-1].get('content', '') if messages else ''}"
                usage = UsageStats(input_tokens=est_in, output_tokens=estimate_text_tokens(txt))
                await record_gateway_usage_independent(
                    caller=caller,
                    protocol="openai",
                    is_stream=False,
                    requested_model=model,
                    resolved_route_alias=target.route_alias,
                    resolved_provider_id=prov.id,
                    resolved_provider_name=prov.name,
                    resolved_model="mock",
                    fallback_bucket=target.bucket,
                    usage=usage,
                    latency_ms=1,
                )
                return AICompletionResult(
                    content=txt,
                    model="mock",
                    provider_name=prov.name,
                    usage={"prompt_tokens": usage.input_tokens, "completion_tokens": usage.output_tokens, "total_tokens": usage.total_tokens},
                )

            api_key = circuit_manager.pick_decrypted_api_key(prov)
            timeout = httpx.Timeout(connect=10.0, read=float(prov.timeout_seconds or 180), write=30.0, pool=10.0)

            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    if ptype in ("anthropic", "ccr_proxy"):
                        base_url = _normalize_anthropic_base(prov.base_url)
                        anth_req = openai_to_anthropic_request(body, upstream_model=up_model, stream=False)
                        if ptype == "ccr_proxy" and not target.upstream_model:
                            anth_req.pop("model", None)
                        headers = {
                            "content-type": "application/json",
                            "anthropic-version": "2023-06-01",
                            "Authorization": f"Bearer {api_key}",
                            "x-api-key": api_key,
                        }
                        resp = await client.post(f"{base_url}/v1/messages", json=anth_req, headers=headers)
                        resp.raise_for_status()
                        oai_data, usage = anthropic_to_openai_response(resp.json(), requested_model=up_model)
                    else:
                        base_url = (
                            "https://generativelanguage.googleapis.com/v1beta/openai"
                            if ptype == "gemini" and not prov.base_url
                            else _normalize_openai_base(prov.base_url)
                        )
                        up_body = dict(body, model=up_model)
                        headers = {"content-type": "application/json", "Authorization": f"Bearer {api_key}"}
                        resp = await client.post(f"{base_url}/chat/completions", json=up_body, headers=headers)
                        resp.raise_for_status()
                        oai_data = resp.json()
                        usage = parse_openai_usage(oai_data.get("usage"))

                circuit_manager.record_success(prov.id)
                if usage.input_tokens == 0:
                    usage.input_tokens = est_in
                latency_ms = int((time.perf_counter_ns() - start_ns) / 1_000_000)
                await record_gateway_usage_independent(
                    caller=caller,
                    protocol="openai",
                    is_stream=False,
                    requested_model=model,
                    resolved_route_alias=target.route_alias,
                    resolved_provider_id=prov.id,
                    resolved_provider_name=prov.name,
                    resolved_model=up_model,
                    fallback_bucket=target.bucket,
                    usage=usage,
                    latency_ms=latency_ms,
                    status_code=200,
                )
                msg = ((oai_data.get("choices") or [{}])[0]).get("message") or {}
                return AICompletionResult(
                    content=str(msg.get("content") or ""),
                    model=up_model,
                    provider_name=prov.name,
                    reasoning_content=str(msg.get("reasoning_content") or ""),
                    tool_calls=list(msg.get("tool_calls") or []),
                    usage={
                        "prompt_tokens": usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens,
                        "completion_tokens": usage.output_tokens + usage.thinking_tokens,
                        "total_tokens": usage.total_tokens,
                    },
                    raw=oai_data,
                )
            except Exception as exc:
                status_code = getattr(getattr(exc, "response", None), "status_code", 502)
                circuit_manager.record_failure(prov.id, status_code)
                last_err = exc
                logger.warning("AIService.complete 节点 [%s] 失败，尝试降级: %s", prov.name, exc)
                continue

        raise RuntimeError(f"统一 AI 网关调用失败: {last_err}")

    async def stream_text(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str = "default",
        temperature: float = 0.3,
        max_tokens: int = 4096,
        user_id: uuid.UUID | None = None,
        tenant_id: uuid.UUID | None = None,
        source: str = "internal_stream",
    ) -> AsyncIterator[str]:
        """进程内统一流式文本生成（兼容旧 BaseLLM.generate_stream 签名）"""
        caller = await self._resolve_internal_caller(user_id=user_id, tenant_id=tenant_id, source=source)
        async with async_session_factory() as db:
            candidates = await gateway_engine.resolve_candidates(db, caller, model, is_embedding=False)
            if not candidates:
                raise RuntimeError("统一 AI 网关未配置可用 Provider")
            if caller.user_id != uuid.UUID(int=0):
                await enforce_caller_quota(db, caller, candidates[0].bucket)

        est_in = estimate_text_tokens(json.dumps(messages, ensure_ascii=False))
        start_ns = time.perf_counter_ns()
        target = candidates[0]
        prov = target.provider
        ptype = (prov.provider_type or "openai_compat").lower()
        up_model = target.upstream_model or model

        if ptype == "mock":
            text = "[AI-Platform Mock Stream] 流式生成完成。"
            for ch in text:
                yield ch
            return

        api_key = circuit_manager.pick_decrypted_api_key(prov)
        timeout = httpx.Timeout(connect=10.0, read=float(prov.timeout_seconds or 180), write=30.0, pool=10.0)
        usage = UsageStats(input_tokens=est_in)
        out_chars = 0

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                if ptype in ("anthropic", "ccr_proxy"):
                    base_url = _normalize_anthropic_base(prov.base_url)
                    anth_req = openai_to_anthropic_request(
                        {"messages": messages, "temperature": temperature, "max_tokens": max_tokens},
                        upstream_model=up_model,
                        stream=True,
                    )
                    if ptype == "ccr_proxy" and not target.upstream_model:
                        anth_req.pop("model", None)
                    headers = {
                        "content-type": "application/json",
                        "anthropic-version": "2023-06-01",
                        "Authorization": f"Bearer {api_key}",
                        "x-api-key": api_key,
                    }
                    async with client.stream("POST", f"{base_url}/v1/messages", json=anth_req, headers=headers) as resp:
                        resp.raise_for_status()
                        async for line in resp.aiter_lines():
                            if not line.startswith("data:"):
                                continue
                            raw = line[5:].strip()
                            if not raw or raw == "[DONE]":
                                continue
                            evt = json.loads(raw)
                            if evt.get("type") == "content_block_delta":
                                piece = (evt.get("delta") or {}).get("text") or ""
                                if piece:
                                    out_chars += len(piece)
                                    yield piece
                else:
                    base_url = (
                        "https://generativelanguage.googleapis.com/v1beta/openai"
                        if ptype == "gemini" and not prov.base_url
                        else _normalize_openai_base(prov.base_url)
                    )
                    headers = {"content-type": "application/json", "Authorization": f"Bearer {api_key}"}
                    payload = {
                        "model": up_model,
                        "messages": messages,
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                        "stream": True,
                    }
                    async with client.stream("POST", f"{base_url}/chat/completions", json=payload, headers=headers) as resp:
                        resp.raise_for_status()
                        async for line in resp.aiter_lines():
                            if not line.startswith("data:"):
                                continue
                            raw = line[5:].strip()
                            if not raw or raw == "[DONE]":
                                break
                            chunk = json.loads(raw)
                            if chunk.get("usage"):
                                parse_openai_usage(chunk["usage"], usage)
                            choices = chunk.get("choices") or []
                            if choices:
                                piece = ((choices[0].get("delta") or {}).get("content")) or ""
                                if piece:
                                    out_chars += len(piece)
                                    yield piece
        finally:
            if usage.output_tokens == 0 and out_chars > 0:
                usage.output_tokens = max(1, int(out_chars / 3.2))
            await record_gateway_usage_independent(
                caller=caller,
                protocol="openai",
                is_stream=True,
                requested_model=model,
                resolved_route_alias=target.route_alias,
                resolved_provider_id=prov.id,
                resolved_provider_name=prov.name,
                resolved_model=up_model,
                fallback_bucket=target.bucket,
                usage=usage,
                latency_ms=int((time.perf_counter_ns() - start_ns) / 1_000_000),
            )

    # ===================== 统一飞书 1v1 定向私聊通知入口 =====================

    async def notify_defect_assigned(self, db: Any, defect: Any, actor: Any = None) -> list[str]:
        """向缺陷当前责任人发送 1v1 飞书私聊交互卡（他人不可见，支持卡片内一键流转/派发 Claude）"""
        from app.modules.ai_platform.im.reminders import notify_defect_assigned_private

        return await notify_defect_assigned_private(db=db, defect=defect, actor=actor)

    async def notify_self_healing_ready(self, db: Any, attempt: Any) -> list[str]:
        """当自愈候选补丁就绪待人工审批时，向执行责任人发送 1v1 飞书私聊审批卡"""
        from app.modules.ai_platform.im.reminders import notify_self_healing_verified_private

        return await notify_self_healing_verified_private(db=db, attempt=attempt)


async def list_project_code_repos_activity(
    db: Any,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
) -> list[dict[str, Any]]:
    """跨模块只读门面：读取项目关联代码仓的缓存活跃快照（严禁同步执行 git，亦消除 projects 直查 AICodeRepo ORM）"""
    from app.modules.ai_platform.models.code_repo import AICodeRepo

    repos = list(
        (
            await db.execute(
                select(AICodeRepo)
                .where(
                    AICodeRepo.tenant_id == tenant_id,
                    AICodeRepo.project_id == project_id,
                    AICodeRepo.enabled.is_(True),
                )
                .order_by(AICodeRepo.updated_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(r.id),
            "name": r.name,
            "branch": r.branch,
            "git_url": r.git_url,
            "last_commit_sha": r.last_commit_sha,
            "last_synced_at": r.last_synced_at.isoformat() if r.last_synced_at else None,
            "activity_snapshot": dict(r.activity_snapshot_json or {}),
        }
        for r in repos
    ]


async def reconcile_code_repos_activity_job() -> None:
    """后台周期巡检：仅针对已克隆到本地且已启用的代码仓刷新近 7 天活跃度快照（不阻塞任何 HTTP 接口）"""
    import asyncio
    from app.modules.ai_platform.code_repo.service import _compute_repo_activity_snapshot, get_code_repo_dir
    from app.modules.ai_platform.models.code_repo import AICodeRepo

    try:
        async with async_session_factory() as db:
            repos = list(
                (await db.execute(select(AICodeRepo).where(AICodeRepo.enabled.is_(True)))).scalars().all()
            )
            changed = 0
            for r in repos:
                repo_dir = get_code_repo_dir(r.id)
                if not (repo_dir / ".git").is_dir():
                    continue
                try:
                    snap = await asyncio.to_thread(_compute_repo_activity_snapshot, repo_dir)
                    r.activity_snapshot_json = snap
                    changed += 1
                except Exception as exc:
                    logger.debug("跳过刷新代码仓 %s 快照: %s", r.id, exc)
            if changed:
                await db.commit()
    except Exception as exc:
        logger.warning("周期刷新代码仓活跃快照任务失败: %s", exc)


ai_service = AIServiceFacade()
