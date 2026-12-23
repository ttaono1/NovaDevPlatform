"""
内置多轮快速对话助手执行引擎

核心机制：
1. 分层 Agent 递归循环（`main` -> 并行 `delegate` 子 Agent `execution`/`quality`/`asset`/`knowledge`/`report`）。
2. 三级渐进式 Skill 披露：L1 紧凑索引（<=2KB 稳定前缀）+ `triggers` 首轮预加载 + `load_skill(name)` 动态解锁 `gated_tools`。
3. 长对话自动摘要压缩（消息数 > 40 时将早期历史提炼入 `ai_conversation_digests`，仅保留近 30 条活跃上下文）。
4. 版本化事件流持久化（`ai_jobs` + `ai_job_events` 有序 `seq`），支持刷新/断网 `after_seq` 无损回放与随时取消。
5. 自动桥接飞书 `/ai` 及 1v1 私聊入站消息，复用同一工具与权限管线并以 2s 节流流式更新飞书卡片。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from sqlalchemy import asc, desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_factory
from app.core.redis import redis_client
from app.models.user import User
from app.modules.ai_platform.adapters.testops_tools import (
    PLATFORM_TOOLS,
    JobWorkingMemory,
    execute_confirmed_intent,
    invoke_platform_tool,
)
from app.modules.ai_platform.assistant.history_digest import prepare_compacted_history
from app.modules.ai_platform.facade import ai_service
from app.modules.ai_platform.im.cards import build_ai_streaming_reply_card
from app.modules.ai_platform.im.feishu_client import load_tenant_feishu_client
from app.modules.ai_platform.im.inbound_router import (
    register_assistant_feishu_chat_handler,
    register_card_action_handler,
)
from app.modules.ai_platform.models.assistant import (
    AIAgentSpec,
    AIConversation,
    AIConversationDigest,
    AIIntent,
    AIJob,
    AIJobEvent,
    AIMessage,
    AIScopeMemory,
    AISkill,
)
from app.modules.ai_platform.skills.service import (
    ensure_tenant_builtin_agents_and_skills,
    list_effective_skills_for_user,
    match_preloaded_skills,
    render_l1_skill_index,
)

logger = logging.getLogger(__name__)

# 运行中任务控制表：job_id -> (asyncio.Task, wakeup_condition)
_ACTIVE_JOBS: dict[uuid.UUID, asyncio.Task] = {}
_JOB_SUBSCRIBERS: dict[uuid.UUID, set[asyncio.Queue]] = {}


class JobEventSink:
    """将一轮任务事件同步持久化到 `ai_job_events` 并广播给所有在线 SSE 订阅者"""

    def __init__(self, tenant_id: uuid.UUID, job_id: uuid.UUID) -> None:
        self.tenant_id = tenant_id
        self.job_id = job_id
        self._seq = 0
        self._lock = asyncio.Lock()

    async def emit(self, event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            self._seq += 1
            seq = self._seq
            async with async_session_factory() as db:
                db.add(
                    AIJobEvent(
                        tenant_id=self.tenant_id,
                        job_id=self.job_id,
                        seq=seq,
                        event_type=event_type,
                        payload=payload,
                    )
                )
                await db.commit()

            envelope = {"seq": seq, "job_id": str(self.job_id), "type": event_type, "data": payload}
            # 同时写入 Redis Stream（stream:run:{job_id}）与 Pub/Sub，保障多 Worker 下 SSE 无缝续传
            try:
                env_json = json.dumps(envelope, ensure_ascii=False)
                await redis_client.xadd(
                    f"stream:run:{self.job_id}",
                    {"seq": str(seq), "json": env_json},
                    maxlen=500,
                    approximate=True,
                )
                await redis_client.expire(f"stream:run:{self.job_id}", 3600)
                await redis_client.publish(f"chan:ai_job:{self.job_id}", env_json)
            except Exception:
                pass
            for q in list(_JOB_SUBSCRIBERS.get(self.job_id, set())):
                try:
                    q.put_nowait(envelope)
                except asyncio.QueueFull:
                    pass
            return envelope


def subscribe_job_queue(job_id: uuid.UUID) -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue(maxsize=512)
    _JOB_SUBSCRIBERS.setdefault(job_id, set()).add(q)
    return q


def unsubscribe_job_queue(job_id: uuid.UUID, q: asyncio.Queue) -> None:
    subs = _JOB_SUBSCRIBERS.get(job_id)
    if subs:
        subs.discard(q)
        if not subs:
            _JOB_SUBSCRIBERS.pop(job_id, None)


def cancel_running_job(job_id: uuid.UUID) -> bool:
    task = _ACTIVE_JOBS.get(job_id)
    if task and not task.done():
        task.cancel()
        return True
    # 跨 Worker 取消广播：向运行该 Job 的 Worker 发送取消信号
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(redis_client.publish(f"chan:ai_job:cancel:{job_id}", "cancel"))
        return True
    except Exception:
        return False


async def stream_job_events_sse(
    job_id: uuid.UUID,
    tenant_id: uuid.UUID,
    after_seq: int = 0,
) -> AsyncIterator[bytes]:
    """
    先按序重放 DB 中 `seq > after_seq` 的历史事件，若任务仍在运行则无缝切换实时队列订阅（零丢包）。
    """
    q = subscribe_job_queue(job_id)
    last_sent = after_seq
    try:
        async with async_session_factory() as db:
            job = (
                await db.execute(select(AIJob).where(AIJob.id == job_id, AIJob.tenant_id == tenant_id))
            ).scalars().first()
            if job is None:
                err = {"seq": 0, "job_id": str(job_id), "type": "error", "data": {"message": "Job not found"}}
                yield f"event: v2\ndata: {json.dumps(err, ensure_ascii=False)}\n\n".encode("utf-8")
                return

            hist = (
                await db.execute(
                    select(AIJobEvent)
                    .where(AIJobEvent.job_id == job_id, AIJobEvent.seq > after_seq)
                    .order_by(asc(AIJobEvent.seq))
                )
            ).scalars().all()
            for ev in hist:
                last_sent = ev.seq
                env = {"seq": ev.seq, "job_id": str(job_id), "type": ev.event_type, "data": ev.payload}
                yield f"event: v2\ndata: {json.dumps(env, ensure_ascii=False)}\n\n".encode("utf-8")
                if ev.event_type in ("done", "error"):
                    return

            if job.status in ("done", "failed", "cancelled"):
                return

        # 启动跨 Worker Redis Pub/Sub 桥接任务（仅转发 seq > last_sent 的新事件到本队列）
        async def _bridge_redis_pubsub() -> None:
            pubsub = None
            try:
                pubsub = redis_client.pubsub()
                await pubsub.subscribe(f"chan:ai_job:{job_id}")
                async for msg in pubsub.listen():
                    if msg.get("type") != "message":
                        continue
                    try:
                        q.put_nowait(json.loads(msg["data"]))
                    except Exception:
                        pass
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
            finally:
                if pubsub is not None:
                    try:
                        await pubsub.unsubscribe(f"chan:ai_job:{job_id}")
                        await pubsub.close()
                    except Exception:
                        pass

        bridge_task = asyncio.create_task(_bridge_redis_pubsub())
        try:
            while True:
                try:
                    env = await asyncio.wait_for(q.get(), timeout=20.0)
                except asyncio.TimeoutError:
                    yield b": keepalive\n\n"
                    async with async_session_factory() as db:
                        j = (await db.execute(select(AIJob.status).where(AIJob.id == job_id))).scalar_one_or_none()
                        if j in ("done", "failed", "cancelled"):
                            break
                    continue

                if int(env["seq"]) <= last_sent:
                    continue
                last_sent = int(env["seq"])
                yield f"event: v2\ndata: {json.dumps(env, ensure_ascii=False)}\n\n".encode("utf-8")
                if env["type"] in ("done", "error"):
                    break
        finally:
            bridge_task.cancel()
    finally:
        unsubscribe_job_queue(job_id, q)


# ===================== 长历史摘要压缩（委托 history_digest.py） =====================
_prepare_compacted_history = prepare_compacted_history


# ===================== 工具 Schema 构建与分层循环 =====================


def _build_openai_tools_for_step(
    spec: AIAgentSpec,
    available_skills: dict[str, AISkill],
    unlocked_tools: set[str],
) -> list[dict[str, Any]]:
    allowed_names = sorted((set(spec.tools or []) | unlocked_tools) & set(PLATFORM_TOOLS.keys()))
    tools_schema: list[dict[str, Any]] = []
    for name in allowed_names:
        tdef = PLATFORM_TOOLS[name]
        tools_schema.append(
            {
                "type": "function",
                "function": {
                    "name": tdef.name,
                    "description": tdef.description,
                    "parameters": tdef.input_schema,
                },
            }
        )

    if spec.layer == "main" and available_skills:
        tools_schema.append(
            {
                "type": "function",
                "function": {
                    "name": "load_skill",
                    "description": "按需加载指定技能的详细作业规程并解锁该技能关联的专属工具",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "name": {
                                "type": "string",
                                "enum": sorted(available_skills.keys()),
                                "description": "技能编码",
                            }
                        },
                        "required": ["name"],
                    },
                },
            }
        )

    if spec.delegate_roles:
        tools_schema.append(
            {
                "type": "function",
                "function": {
                    "name": "delegate",
                    "description": "并行委派一个或多个专项子 Agent 执行领域数据核查",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "tasks": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "role": {"type": "string", "enum": list(spec.delegate_roles)},
                                        "instruction": {"type": "string"},
                                    },
                                    "required": ["role", "instruction"],
                                },
                            }
                        },
                        "required": ["tasks"],
                    },
                },
            }
        )
    return tools_schema


async def _run_sub_agent(
    *,
    user: User,
    role_code: str,
    instruction: str,
    memory: JobWorkingMemory,
) -> str:
    """运行快速低成本的 sub / leaf 子 Agent（共享父任务 JobWorkingMemory 缓存与锚定实体）"""
    async with async_session_factory() as db:
        spec = (
            await db.execute(
                select(AIAgentSpec).where(
                    AIAgentSpec.tenant_id == user.tenant_id,
                    AIAgentSpec.code == role_code,
                    AIAgentSpec.enabled.is_(True),
                )
            )
        ).scalars().first()
        if spec is None:
            return f"子 Agent {role_code} 未启用"
        eff_surfaces = spec.surfaces if isinstance(spec.surfaces, list) else ["assistant", "claude", "terminal"]
        if "assistant" not in eff_surfaces:
            return f"子 Agent {role_code} 未对智能助手开放"

        anchor_hint = (
            f"\n当前锚定项目 ID: {memory.anchored_project_id}" if memory.anchored_project_id else ""
        )
        # 注入该子 Agent 预绑定的 Skill 作业规程并解锁对应 gated_tools
        unlocked_tools: set[str] = set()
        bound_skill_blocks: list[str] = []
        bound_codes = [str(c).strip() for c in (spec.skills or []) if str(c).strip()]
        if bound_codes:
            eff_skills = await list_effective_skills_for_user(
                db,
                tenant_id=user.tenant_id,
                user_id=user.id,
                project_id=memory.anchored_project_id,
            )
            eff_map = {s.code: s for s in eff_skills}
            for scode in bound_codes:
                sk = eff_map.get(scode)
                if sk is None:
                    continue
                unlocked_tools.update(sk.gated_tools or [])
                if sk.body_md:
                    bound_skill_blocks.append(f"### 绑定技能 `{sk.code}` ({sk.name})\n{sk.body_md}")

        sys_prompt = spec.system_prompt + anchor_hint
        if bound_skill_blocks:
            sys_prompt += "\n\n## 已绑定专项技能作业规程\n" + "\n\n".join(bound_skill_blocks)

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": instruction},
        ]
        tools_schema = _build_openai_tools_for_step(spec, {}, unlocked_tools)

        for _ in range(max(1, min(6, spec.max_tool_calls))):
            comp = await ai_service.complete(
                messages=messages,
                model=spec.route_alias or "default",
                tools=tools_schema if tools_schema else None,
                max_tokens=2048,
                user_id=user.id,
                tenant_id=user.tenant_id,
                source="assistant_sub",
                session_id=str(memory.conversation_id) if memory.conversation_id else None,
                run_id=str(memory.job_id) if memory.job_id else None,
            )
            if not comp.tool_calls:
                return comp.content or "（子 Agent 未返回文本）"

            messages.append(
                {"role": "assistant", "content": comp.content or None, "tool_calls": comp.tool_calls}
            )
            for tc in comp.tool_calls:
                fn = tc.get("function") or {}
                tname = fn.get("name") or ""
                try:
                    targs = json.loads(fn.get("arguments") or "{}")
                except Exception:
                    targs = {}
                try:
                    out = await invoke_platform_tool(
                        db, user=user, tool_name=tname, arguments=targs, memory=memory
                    )
                except Exception as exc:
                    out = json.dumps({"error": str(exc)}, ensure_ascii=False)
                messages.append({"role": "tool", "tool_call_id": tc.get("id") or "call_0", "content": out})

        final_comp = await ai_service.complete(
            messages=messages,
            model=spec.route_alias or "default",
            max_tokens=1500,
            user_id=user.id,
            tenant_id=user.tenant_id,
            source="assistant_sub",
        )
        return final_comp.content


async def start_assistant_turn(
    *,
    db: AsyncSession,
    user: User,
    conversation: AIConversation,
    user_text: str,
    page_context: dict[str, Any] | None = None,
) -> AIJob:
    """落库用户提问并启动后台异步多轮推理 Job，立即返回 `AIJob` 以供 SSE 订阅"""
    await ensure_tenant_builtin_agents_and_skills(db, user.tenant_id)
    now = datetime.now(timezone.utc)

    job = AIJob(
        id=uuid.uuid4(),
        tenant_id=user.tenant_id,
        conversation_id=conversation.id,
        user_id=user.id,
        status="running",
    )
    db.add(job)
    user_msg = AIMessage(
        tenant_id=user.tenant_id,
        conversation_id=conversation.id,
        role="user",
        content=user_text,
        page_context=page_context or {},
        job_id=job.id,
    )
    db.add(user_msg)

    if conversation.message_count == 0 and conversation.title in ("新对话", "New Chat", ""):
        conversation.title = user_text.strip()[:40]
    conversation.message_count = int(conversation.message_count or 0) + 1
    conversation.last_active_at = now
    await db.commit()
    await db.refresh(job)

    task = asyncio.create_task(
        _execute_assistant_turn_job(
            job_id=job.id,
            conversation_id=conversation.id,
            user_id=user.id,
            tenant_id=user.tenant_id,
            user_text=user_text,
            page_context=page_context or {},
        )
    )
    _ACTIVE_JOBS[job.id] = task
    task.add_done_callback(lambda _: _ACTIVE_JOBS.pop(job.id, None))
    return job


async def _execute_assistant_turn_job(
    *,
    job_id: uuid.UUID,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID,
    user_text: str,
    page_context: dict[str, Any],
) -> None:
    sink = JobEventSink(tenant_id=tenant_id, job_id=job_id)
    tool_traces: list[dict[str, Any]] = []

    try:
        async with async_session_factory() as db:
            user = (await db.execute(select(User).where(User.id == user_id))).scalars().first()
            conv = (await db.execute(select(AIConversation).where(AIConversation.id == conversation_id))).scalars().first()
            if not user or not conv:
                return

            anchored_pid: uuid.UUID | None = None
            entity_snapshot = None
            ent_type = str(
                page_context.get("entity_type")
                or (conv.scope_type if conv.scope_type not in ("personal", "project") else "")
            ).strip()
            ent_id = str(
                page_context.get("entity_id")
                or (conv.scope_id if conv.scope_type not in ("personal", "project") and conv.scope_id else "")
            ).strip()
            if ent_type and ent_id:
                try:
                    from app.modules.ai_platform.adapters.registry import domain_registry

                    provider = domain_registry.get_entity_provider(ent_type)
                    if provider is not None:
                        entity_snapshot = await provider.get_snapshot(db, user, ent_id)
                except Exception as exc:
                    logger.debug("加载实体上下文快照跳过 (%s:%s): %s", ent_type, ent_id, exc)

            raw_pid = (
                (entity_snapshot.project_id if entity_snapshot else None)
                or page_context.get("project_id")
                or (conv.scope_id if conv.scope_type == "project" else None)
            )
            if raw_pid:
                try:
                    anchored_pid = uuid.UUID(str(raw_pid))
                except ValueError:
                    anchored_pid = None

            memory = JobWorkingMemory(
                anchored_project_id=anchored_pid,
                conversation_id=conv.id,
                job_id=job_id,
                surface="assistant",
            )
            if entity_snapshot is not None:
                memory.anchored_entities[entity_snapshot.entity_type] = entity_snapshot.entity_id
                if entity_snapshot.url_path:
                    memory.add_citation(
                        entity_snapshot.entity_type,
                        entity_snapshot.entity_id,
                        entity_snapshot.title[:32],
                        entity_snapshot.url_path,
                    )

            main_spec = (
                await db.execute(
                    select(AIAgentSpec).where(
                        AIAgentSpec.tenant_id == tenant_id,
                        AIAgentSpec.code == "main",
                    )
                )
            ).scalars().first()
            skills_list = await list_effective_skills_for_user(
                db, tenant_id=tenant_id, user_id=user.id, project_id=anchored_pid, surface="assistant"
            )
            skills_by_code = {s.code: s for s in skills_list}

            # 组装 System Prompt：主提示词 + 实体上下文快照 + 页面锚定上下文 + 项目记忆 + L1 紧凑技能索引
            sys_parts = [main_spec.system_prompt if main_spec else "你是 NovaDev 智能研发助手。"]
            if entity_snapshot is not None and entity_snapshot.summary_md:
                sys_parts.append(
                    f"## 当前页面绑定实体上下文\n{entity_snapshot.summary_md}\n"
                    f"- 实体标识: `{entity_snapshot.entity_type}:{entity_snapshot.entity_id}`"
                )
            if anchored_pid:
                sys_parts.append(f"## 当前页面锚定上下文\n- `project_id`: `{anchored_pid}`")
                mems = (
                    await db.execute(
                        select(AIScopeMemory).where(
                            AIScopeMemory.tenant_id == tenant_id,
                            AIScopeMemory.project_id == anchored_pid,
                            AIScopeMemory.enabled.is_(True),
                        ).limit(10)
                    )
                ).scalars().all()
                if mems:
                    sys_parts.append(
                        "## 项目长期记忆约定\n" + "\n".join(f"- **{m.title}**: {m.content}" for m in mems)
                    )
            if page_context.get("route"):
                sys_parts.append(f"- 用户当前所在页面路由: `{page_context['route']}`")

            l1_idx = render_l1_skill_index(skills_list)
            if l1_idx:
                sys_parts.append(l1_idx)

            unlocked_tools: set[str] = set()
            preloaded = match_preloaded_skills(skills_list, user_text)
            preloaded_codes = {sk.code for sk in preloaded}
            # 合并 main Agent 默认预绑定的 Skill（去重）
            if main_spec and main_spec.skills:
                for scode in main_spec.skills:
                    sk = skills_by_code.get(str(scode).strip())
                    if sk is not None and sk.code not in preloaded_codes:
                        preloaded.append(sk)
                        preloaded_codes.add(sk.code)
            preload_notes: list[str] = []
            for sk in preloaded:
                unlocked_tools.update(sk.gated_tools or [])
                preload_notes.append(f"### 已自动预加载技能 `{sk.code}`\n{sk.body_md}")
                await sink.emit("skill_loaded", {"code": sk.code, "mode": "preload", "unlocked_tools": sk.gated_tools})

            history_msgs = await _prepare_compacted_history(db, user, conv)
            messages: list[dict[str, Any]] = [{"role": "system", "content": "\n\n".join(sys_parts)}]
            if preload_notes:
                messages.append({"role": "system", "content": "\n\n".join(preload_notes)})
            messages.extend(history_msgs)

            max_steps = main_spec.max_tool_calls if main_spec else 10
            route_model = (main_spec.route_alias if main_spec and main_spec.route_alias else None) or "default"
            final_answer = ""
            total_in_tok = 0
            total_out_tok = 0

            for step in range(max_steps):
                tools_schema = (
                    _build_openai_tools_for_step(main_spec, skills_by_code, unlocked_tools) if main_spec else []
                )
                comp = await ai_service.complete(
                    messages=messages,
                    model=route_model,
                    tools=tools_schema if tools_schema else None,
                    max_tokens=4096,
                    user_id=user.id,
                    tenant_id=tenant_id,
                    source="assistant_main",
                    session_id=str(conv.id),
                    run_id=str(job_id),
                )
                total_in_tok += int(comp.usage.get("prompt_tokens") or 0)
                total_out_tok += int(comp.usage.get("completion_tokens") or 0)

                if comp.reasoning_content:
                    await sink.emit("thinking", {"text": comp.reasoning_content[:1000]})

                if not comp.tool_calls:
                    final_answer = comp.content
                    break

                messages.append(
                    {"role": "assistant", "content": comp.content or None, "tool_calls": comp.tool_calls}
                )

                for tc in comp.tool_calls:
                    tc_id = tc.get("id") or f"call_{step}"
                    fn = tc.get("function") or {}
                    tname = fn.get("name") or ""
                    try:
                        targs = json.loads(fn.get("arguments") or "{}")
                    except Exception:
                        targs = {}

                    # 元工具 1：按需加载技能（正文进 tool_result，绝不篡改 system prompt 保持缓存）
                    if tname == "load_skill":
                        sk_code = str(targs.get("name") or "")
                        sk_obj = skills_by_code.get(sk_code)
                        if sk_obj:
                            unlocked_tools.update(sk_obj.gated_tools or [])
                            await sink.emit(
                                "skill_loaded",
                                {"code": sk_code, "mode": "on_demand", "unlocked_tools": sk_obj.gated_tools},
                            )
                            tool_out = f"已加载技能 `{sk_code}`：\n{sk_obj.body_md}\n已解锁工具: {sk_obj.gated_tools}"
                        else:
                            tool_out = f"未找到技能: {sk_code}"
                        messages.append({"role": "tool", "tool_call_id": tc_id, "content": tool_out})
                        continue

                    # 元工具 2：并行委派专项子 Agent
                    if tname == "delegate":
                        sub_tasks = list(targs.get("tasks") or [])
                        await sink.emit("delegate_start", {"tasks": sub_tasks})
                        coros = [
                            _run_sub_agent(
                                user=user,
                                role_code=str(item.get("role") or ""),
                                instruction=str(item.get("instruction") or ""),
                                memory=memory,
                            )
                            for item in sub_tasks[:4]
                        ]
                        sub_results = await asyncio.gather(*coros, return_exceptions=True)
                        merged_report = [
                            {
                                "role": sub_tasks[i].get("role"),
                                "findings": str(res),
                            }
                            for i, res in enumerate(sub_results)
                        ]
                        await sink.emit("delegate_end", {"reports": merged_report})
                        tool_traces.append({"tool": "delegate", "args": sub_tasks})
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc_id,
                                "content": json.dumps(merged_report, ensure_ascii=False),
                            }
                        )
                        continue

                    # 平台业务工具：执行层门禁校验（防止调用尚未通过 load_skill 解锁的受控工具）
                    allowed_now = set(main_spec.tools if main_spec else []) | unlocked_tools
                    if main_spec and tname not in allowed_now:
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc_id,
                                "content": f"工具 `{tname}` 尚未解锁，请先调用 `load_skill` 加载对应技能。",
                            }
                        )
                        continue

                    await sink.emit("tool_start", {"tool": tname, "args": targs})
                    prev_intent_cnt = len(memory.created_intents)
                    try:
                        tool_out = await invoke_platform_tool(
                            db, user=user, tool_name=tname, arguments=targs, memory=memory
                        )
                        ok_flag = True
                    except Exception as tool_exc:
                        tool_out = json.dumps({"error": str(tool_exc)}, ensure_ascii=False)
                        ok_flag = False

                    await sink.emit("tool_end", {"tool": tname, "ok": ok_flag})
                    for new_intent in memory.created_intents[prev_intent_cnt:]:
                        await sink.emit("intent_created", new_intent)

                    tool_traces.append({"tool": tname, "args": targs, "ok": ok_flag})
                    messages.append({"role": "tool", "tool_call_id": tc_id, "content": tool_out})

            streamed_already = False
            if not final_answer:
                # 最终总结轮直接走真实流式生成，降低首字延迟
                buf_parts: list[str] = []
                async for piece in ai_service.stream_text(
                    messages=messages + [{"role": "user", "content": "请基于以上已收集的平台数据给出最终汇总回答。"}],
                    model=route_model,
                    max_tokens=3000,
                    user_id=user.id,
                    tenant_id=tenant_id,
                    source="assistant_main",
                ):
                    if piece:
                        buf_parts.append(piece)
                        await sink.emit("answer_delta", {"delta": piece})
                final_answer = "".join(buf_parts)
                streamed_already = True

            if not streamed_already:
                chunk_size = 120
                for i in range(0, len(final_answer), chunk_size):
                    await sink.emit("answer_delta", {"delta": final_answer[i : i + chunk_size]})

            assistant_msg = AIMessage(
                tenant_id=tenant_id,
                conversation_id=conv.id,
                role="assistant",
                content=final_answer,
                tool_traces=tool_traces,
                citations=memory.citations,
                job_id=job_id,
                input_tokens=total_in_tok,
                output_tokens=total_out_tok,
            )
            db.add(assistant_msg)
            conv.message_count = int(conv.message_count or 0) + 1
            conv.last_active_at = datetime.now(timezone.utc)

            job_row = (await db.execute(select(AIJob).where(AIJob.id == job_id))).scalars().first()
            if job_row:
                job_row.status = "done"
                job_row.finished_at = datetime.now(timezone.utc)
            await db.commit()

            await sink.emit(
                "done",
                {
                    "message_id": str(assistant_msg.id),
                    "citations": memory.citations,
                    "intents": memory.created_intents,
                },
            )

    except asyncio.CancelledError:
        async with async_session_factory() as db:
            job_row = (await db.execute(select(AIJob).where(AIJob.id == job_id))).scalars().first()
            if job_row:
                job_row.status = "cancelled"
                job_row.finished_at = datetime.now(timezone.utc)
                await db.commit()
        await sink.emit("error", {"code": "cancelled", "message": "对话已取消"})
    except Exception as exc:
        logger.exception("内置助手轮次执行异常 (job=%s): %s", job_id, exc)
        async with async_session_factory() as db:
            job_row = (await db.execute(select(AIJob).where(AIJob.id == job_id))).scalars().first()
            if job_row:
                job_row.status = "failed"
                job_row.error_message = str(exc)[:480]
                job_row.finished_at = datetime.now(timezone.utc)
                await db.commit()
        await sink.emit("error", {"code": "execution_failed", "message": str(exc)})


# ===================== 飞书 /ai 双向对话与写意图卡片确认集成 =====================


async def _handle_feishu_assistant_turn(
    db: AsyncSession,
    user: User,
    event_ctx: dict[str, Any],
) -> bool:
    """将飞书 1v1 私聊与 `/ai` 接入完整内置助手多轮引擎（支持查库、日报、聚合统计与写草稿提示）"""
    conv = (
        await db.execute(
            select(AIConversation)
            .where(
                AIConversation.tenant_id == user.tenant_id,
                AIConversation.owner_id == user.id,
                AIConversation.entry == "feishu",
                AIConversation.scope_type == "personal",
            )
            .order_by(desc(AIConversation.updated_at))
            .limit(1)
        )
    ).scalars().first()
    if conv is None:
        conv = AIConversation(
            tenant_id=user.tenant_id,
            owner_id=user.id,
            scope_type="personal",
            title="飞书智能助手会话",
            entry="feishu",
        )
        db.add(conv)
        await db.commit()
        await db.refresh(conv)

    job = await start_assistant_turn(
        db=db,
        user=user,
        conversation=conv,
        user_text=event_ctx["text"],
        page_context={"entry": "feishu"},
    )
    asyncio.create_task(_relay_job_to_feishu_card(user=user, job_id=job.id, event_ctx=event_ctx))
    return True


async def _relay_job_to_feishu_card(user: User, job_id: uuid.UUID, event_ctx: dict[str, Any]) -> None:
    async with async_session_factory() as db:
        client = await load_tenant_feishu_client(db, user.tenant_id)
    if client is None:
        return

    actor_name = user.full_name or user.username
    ack = build_ai_streaming_reply_card(
        title="🤖 NovaDev 助手 · 正在检索数据",
        actor_name=actor_name,
        status="running",
        markdown_body="已受理请求，正在调用平台数据工具…",
    )
    try:
        if event_ctx["chat_type"] == "p2p":
            msg_id = await client.send_private_card(event_ctx["open_id"], ack)
        else:
            msg_id = await client.reply_card(event_ctx["message_id"], ack)
    except Exception:
        return

    q = subscribe_job_queue(job_id)
    answer_buf: list[str] = []
    status_lines: list[str] = []
    last_patch = time.monotonic()
    try:
        while True:
            env = await asyncio.wait_for(q.get(), timeout=130.0)
            etype = env["type"]
            data = env["data"]
            if etype == "tool_start":
                status_lines.append(f"🔍 调用工具 `{data.get('tool')}`")
            elif etype == "skill_loaded":
                status_lines.append(f"📘 加载技能 `{data.get('code')}`")
            elif etype == "answer_delta":
                answer_buf.append(data.get("delta") or "")
            elif etype == "intent_created":
                status_lines.append(f"📝 已生成待确认草稿：{data.get('title')}（请在 Web 端或审批中心确认）")

            now = time.monotonic()
            if etype in ("done", "error") or (now - last_patch >= 2.0):
                last_patch = now
                body_md = "".join(answer_buf) or ("\n".join(status_lines[-5:]) or "处理中…")
                if etype == "done":
                    if data.get("intents"):
                        body_md += "\n\n> 💡 本轮已生成写操作确认草稿，请前往 NovaDev 工作台核对确认后执行。"
                    await client.patch_card(
                        msg_id,
                        build_ai_streaming_reply_card(
                            title="🤖 NovaDev 助手",
                            actor_name=actor_name,
                            status="done",
                            markdown_body=body_md,
                        ),
                    )
                    break
                if etype == "error":
                    await client.patch_card(
                        msg_id,
                        build_ai_streaming_reply_card(
                            title="🤖 NovaDev 助手 · 异常",
                            actor_name=actor_name,
                            status="failed",
                            markdown_body=str(data.get("message") or "执行异常"),
                        ),
                    )
                    break
                await client.patch_card(
                    msg_id,
                    build_ai_streaming_reply_card(
                        title="🤖 NovaDev 助手 · 执行中",
                        actor_name=actor_name,
                        status="running",
                        markdown_body=body_md,
                    ),
                )
    except Exception:
        pass
    finally:
        unsubscribe_job_queue(job_id, q)


async def _handle_feishu_intent_confirm_card(
    db: AsyncSession,
    user: User,
    action_val: dict[str, Any],
    open_message_id: str,
) -> dict[str, Any]:
    intent_id = uuid.UUID(str(action_val.get("intent_id")))
    decision = str(action_val.get("decision") or "cancel")
    intent = (
        await db.execute(
            select(AIIntent).where(AIIntent.id == intent_id, AIIntent.tenant_id == user.tenant_id)
        )
    ).scalars().first()
    if not intent:
        return {"toast": {"type": "error", "content": "意图草稿不存在"}}
    if decision == "confirm":
        await execute_confirmed_intent(db, user, intent)
        return {"toast": {"type": "success", "content": "已确认并完成写入执行"}}
    intent.status = "cancelled"
    await db.commit()
    return {"toast": {"type": "info", "content": "已取消该写操作草稿"}}


# 模块导入即完成飞书入站双向钩子注册
register_assistant_feishu_chat_handler(_handle_feishu_assistant_turn)
register_card_action_handler("ai_intent_decision", _handle_feishu_intent_confirm_card)
