"""
Claude 会话台运行时引擎：
1. 强路由优先级指引（`mcp__novadev__*` > 本地代码工具 > 飞书 OAuth > 前置只读预检）
2. 进程打开/附着（签发 24h `tpsess_` 网关令牌 + 24h `clm_` MCP 令牌 + 四源 Skill + 双载体 `main|agent`）
3. 会话串行队列（深 32）与 Run 启动
4. `exec.event` 实时持久化（DB + Redis Stream `stream:claude_run:{run_id}`）+ 审批投影 + 200ms 飞书聚合审批卡
5. 飞书 `/cc` 双向流式卡片与卡片审批回调集成
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator

from sqlalchemy import asc, desc, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import async_session_factory
from app.core.redis import redis_client
from app.models.user import User
from app.modules.ai_platform.facade import ai_service
from app.modules.ai_platform.host.hub import host_agent_hub
from app.modules.ai_platform.im.cards import build_ai_streaming_reply_card
from app.modules.ai_platform.im.feishu_client import load_tenant_feishu_client
from app.modules.ai_platform.im.inbound_router import (
    register_card_action_handler,
    register_claude_feishu_chat_handler,
)
from app.modules.ai_platform.mcp.endpoint import issue_claude_session_mcp_token
from app.modules.ai_platform.models.assistant import AIPlatformSetting, AISkill
from app.modules.ai_platform.models.claude import (
    AIClaudeApproval,
    AIClaudeFeishuApprovalCard,
    AIClaudeFeishuBinding,
    AIClaudeProjectPolicy,
    AIClaudeQueueItem,
    AIClaudeRun,
    AIClaudeRunEvent,
    AIClaudeSession,
    AIClaudeSessionConfigItem,
    AIClaudeSessionShare,
)
from app.modules.ai_platform.models.host import AIServer, AIUserHostMapping
from app.modules.ai_platform.models.im import AIUserImBinding
from app.modules.ai_platform.skills.service import (
    ensure_tenant_builtin_agents_and_skills,
    list_effective_agents_for_surface,
    list_effective_skills_for_user,
    render_agent_for_claude_plugin,
    render_skill_for_claude_plugin,
)

logger = logging.getLogger(__name__)

MAX_QUEUE_DEPTH = 32
DEFAULT_APPROVAL_TTL_HOURS = 8
READ_ONLY_SESSION_ALLOW_TOOLS = {"Read", "Glob", "Grep"}

# 运行中 SSE 订阅者：run_id -> set[asyncio.Queue]
_RUN_SUBSCRIBERS: dict[uuid.UUID, set[asyncio.Queue]] = {}
# 200ms 飞书聚合审批卡去抖定时器：run_id -> asyncio.Task
_FEISHU_APPR_DEBOUNCE: dict[uuid.UUID, asyncio.Task] = {}


def build_claude_platform_system_prompt(work_dir: str, mcp_carrier_mode: str = "main") -> str:
    """生成 V3 方案 §5.2 强路由优先级指引（绝不含任何密钥）"""
    mcp_hint = (
        "请优先委派内联子 Agent `novadev`（其持有 `mcp__novadev__*` 工具）"
        if mcp_carrier_mode == "agent"
        else "请优先调用 `mcp__novadev__*` 平台 MCP 工具"
    )
    return (
        "## NovaDev 平台数据与工具路由约定\n"
        "0. **闲聊或意图不明确时不调用工具**：若用户消息只是打招呼、测试消息（如 `1`、`test`、`你好`）或意图不明确，"
        "请直接用简短中文回复并询问用户需要做什么，**严禁主动调用任何 MCP 工具或拉取项目列表**。\n"
        f"1. **平台业务数据优先 MCP**：仅当用户明确询问或操作平台项目、需求、用例、套件、接口资产、场景、计划、执行记录、自愈诊断、缺陷、定时任务、日报时，"
        f"{mcp_hint}，严禁臆造编号或统计数字；仅在用户提到具体项目名且存在歧义时再查 `mcp__novadev__list_my_projects`。\n"
        f"2. **代码/脚本/本地文件**：当前工作目录为 `{work_dir}`（本机目录，不是平台业务项目），本地文件读写与命令执行使用 CLI 内置 Read/Glob/Grep/Edit/Bash 工具。"
        "若用户在消息中提供了本机绝对文件路径或目录路径（如 `/archive/home/...`），请**直接使用该完整绝对路径**调用 Read（文件）或 Glob/Grep（目录）检索并读取真实内容，不要擅自改写为相对路径或臆测内容；若为 PDF/Word/Excel 等非纯文本资料，可借助本机 Python/CLI 工具提取文本后再回答。\n"
        "3. **飞书文档强制路由**：凡消息包含 `feishu.cn` / `larksuite.com` 链接（`/docx|/wiki|/sheets|/base`），必须调用 "
        "`mcp__novadev__read_feishu_doc` 使用当前用户 OAuth 身份读取，严禁使用 curl 或 WebFetch。\n"
        "4. **测试执行前置只读预检**：接到测试执行任务前，先只读检查计划状态、环境变量与关联场景，缺项一次性告知用户；"
        "AI 写入测试结论须使用 `mcp__novadev__record_ai_test_result`（标记待人工复核），禁止代人工签收复核。"
    )


async def resolve_session_access(
    db: AsyncSession,
    user: User,
    session_id: uuid.UUID,
) -> tuple[AIClaudeSession, str]:
    """
    校验用户对Claude 会话的访问权限，返回 `(session, role)`：
    `role` 为 `"owner"` | `"operate"` | `"view"`；无权抛出 PermissionError。
    """
    sess = (
        await db.execute(
            select(AIClaudeSession).where(
                AIClaudeSession.id == session_id,
                AIClaudeSession.tenant_id == user.tenant_id,
            )
        )
    ).scalars().first()
    if sess is None:
        raise ValueError("Claude 会话台 会话不存在")
    if sess.owner_id == user.id or user.is_superuser:
        return sess, "owner"

    group_ids = [g.id for g in (getattr(user, "groups", []) or [])]
    shares = (
        await db.execute(
            select(AIClaudeSessionShare).where(AIClaudeSessionShare.session_id == session_id)
        )
    ).scalars().all()
    best_role = ""
    for sh in shares:
        if sh.shared_with_user_id == user.id or (sh.shared_with_group_id and sh.shared_with_group_id in group_ids):
            if sh.permission == "operate":
                return sess, "operate"
            best_role = "view"
    if best_role:
        return sess, best_role
    raise PermissionError("您无权访问该Claude 会话")


async def _get_platform_mcp_carrier_mode(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID | None,
    session_carrier_mode: str | None = None,
) -> str:
    if session_carrier_mode in ("main", "agent"):
        return str(session_carrier_mode)
    if project_id:
        pp = (
            await db.execute(
                select(AIClaudeProjectPolicy).where(
                    AIClaudeProjectPolicy.tenant_id == tenant_id,
                    AIClaudeProjectPolicy.project_id == project_id,
                )
            )
        ).scalars().first()
        if pp and pp.mcp_carrier_mode in ("main", "agent"):
            return pp.mcp_carrier_mode
    st_runtime = (
        await db.execute(
            select(AIPlatformSetting).where(
                AIPlatformSetting.tenant_id == tenant_id,
                AIPlatformSetting.setting_key == "runtime",
            )
        )
    ).scalars().first()
    if st_runtime and isinstance(st_runtime.setting_value, dict):
        rt_mode = st_runtime.setting_value.get("claude_platform_tools_mode")
        if rt_mode in ("main", "agent"):
            return str(rt_mode)
    st = (
        await db.execute(
            select(AIPlatformSetting).where(
                AIPlatformSetting.tenant_id == tenant_id,
                AIPlatformSetting.setting_key == "claude_mcp_carrier_mode",
            )
        )
    ).scalars().first()
    if st and isinstance(st.setting_value, dict) and st.setting_value.get("mode") in ("main", "agent"):
        return str(st.setting_value["mode"])
    return "main"


def normalize_writable_dirs(raw_dirs: Any) -> list[str]:
    """后端侧规范化并校验会话可写目录白名单（相对路径、禁止逃逸 work_dir、最多 32 条去重）"""
    import os as _os

    if not isinstance(raw_dirs, list):
        raise ValueError("dirs 必须为字符串数组")
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_dirs:
        s = str(item or "").strip().replace("\\", "/")
        if not s:
            continue
        if "\x00" in s or s.startswith("/") or _os.path.isabs(s):
            raise ValueError(f"可写目录必须为相对路径: {s}")
        clean = _os.path.normpath(s).replace("\\", "/")
        if clean in ("", ".", "..") or clean.startswith("../") or clean.startswith("/"):
            raise ValueError(f"可写目录越界 work_dir: {s}")
        if len(clean) > 512:
            raise ValueError(f"可写目录过长（上限 512 字符）: {s[:64]}")
        if clean not in seen:
            seen.add(clean)
            out.append(clean)
        if len(out) > 32:
            raise ValueError("单会话最多配置 32 条可写目录白名单")
    return out


async def collect_session_runtime_policy(db: AsyncSession, sess: AIClaudeSession) -> dict[str, Any]:
    """汇总需下发至 Host Agent 的策略快照（writable_dirs + 管理员禁令 + 会话显式禁令）"""
    policy_deny_tools: list[str] = []
    try:
        from app.modules.ai_platform.models.governance import AIUserPolicy

        upol = (
            await db.execute(
                select(AIUserPolicy).where(
                    AIUserPolicy.tenant_id == sess.tenant_id,
                    AIUserPolicy.user_id == sess.owner_id,
                )
            )
        ).scalars().first()
        if upol and isinstance(upol.builtin_tool_policies, dict):
            policy_deny_tools = sorted(
                k for k, v in upol.builtin_tool_policies.items() if str(v).lower() == "deny"
            )
    except Exception:
        pass
    session_disallowed = sorted(
        k for k, v in (sess.tool_policy_overrides or {}).items() if str(v).lower() == "deny"
    )
    wdirs: list[str] = []
    try:
        wdirs = normalize_writable_dirs(getattr(sess, "writable_dirs", None) or [])
    except ValueError:
        wdirs = []
    return {
        "writable_dirs": wdirs,
        "policy_deny_tools": policy_deny_tools,
        "session_disallowed_tools": session_disallowed,
    }


async def sync_session_policy_to_agent(db: AsyncSession, sess: AIClaudeSession) -> dict[str, Any]:
    """通过统一 RPC `exec.update_policy` 将白名单与禁令策略热推至运行中的 Host Agent（离线/未启动时静默跳过）"""
    if not await host_agent_hub.is_online_async(sess.server_id):
        return {"synced": False, "reason": "agent_offline"}
    pol = await collect_session_runtime_policy(db, sess)
    try:
        res = await host_agent_hub.send_rpc(
            sess.server_id,
            "exec.update_policy",
            {"session_id": str(sess.id), **pol},
            timeout=10.0,
        )
        return {"synced": bool(res.get("updated")), **res}
    except Exception as exc:
        logger.debug("热推送 exec.update_policy 跳过 (session=%s): %s", sess.id, exc)
        return {"synced": False, "reason": str(exc)}


async def broadcast_user_policy_to_active_sessions(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID
) -> int:
    """管理员更新 AIUserPolicy 后，立即将最新禁令广播至该用户全部活跃 Claude 会话进程"""
    sessions = (
        await db.execute(
            select(AIClaudeSession).where(
                AIClaudeSession.tenant_id == tenant_id,
                AIClaudeSession.owner_id == user_id,
                AIClaudeSession.status != "archived",
            )
        )
    ).scalars().all()
    synced = 0
    for s in sessions:
        r = await sync_session_policy_to_agent(db, s)
        if r.get("synced"):
            synced += 1
    return synced


async def open_or_attach_claude_session(
    db: AsyncSession,
    sess: AIClaudeSession,
    owner: User,
    *,
    force_respawn: bool = False,
) -> dict[str, Any]:
    """向执行机 Host Agent 下发 `exec.open`，装配独立 CLAUDE_CONFIG_DIR 并附着常驻 CLI 进程"""
    if not await host_agent_hub.is_online_async(sess.server_id):
        raise ConnectionError("目标执行服务器 Host Agent 当前离线")

    srv = (await db.execute(select(AIServer).where(AIServer.id == sess.server_id))).scalars().first()
    await ensure_tenant_builtin_agents_and_skills(db, owner.tenant_id)

    # 读取会话勾选的本地/团队条目与启用了 claude_enabled 的平台技能
    cfg_items = (
        await db.execute(
            select(AIClaudeSessionConfigItem).where(
                AIClaudeSessionConfigItem.session_id == sess.id,
                AIClaudeSessionConfigItem.enabled.is_(True),
            )
        )
    ).scalars().all()
    selected_local = [
        {"source": i.source, "category": i.category, "name": i.name}
        for i in cfg_items
        if i.source in ("personal", "team")
    ]
    disabled_platform_skill_codes = {
        i.name
        for i in (
            await db.execute(
                select(AIClaudeSessionConfigItem).where(
                    AIClaudeSessionConfigItem.session_id == sess.id,
                    AIClaudeSessionConfigItem.source == "platform",
                    AIClaudeSessionConfigItem.category == "skills",
                    AIClaudeSessionConfigItem.enabled.is_(False),
                )
            )
        ).scalars().all()
    }
    disabled_platform_agent_codes = {
        i.name
        for i in (
            await db.execute(
                select(AIClaudeSessionConfigItem).where(
                    AIClaudeSessionConfigItem.session_id == sess.id,
                    AIClaudeSessionConfigItem.source == "platform",
                    AIClaudeSessionConfigItem.category == "agents",
                    AIClaudeSessionConfigItem.enabled.is_(False),
                )
            )
        ).scalars().all()
    }

    plat_skills_rows = await list_effective_skills_for_user(
        db,
        tenant_id=owner.tenant_id,
        user_id=owner.id,
        project_id=sess.project_id,
        surface="claude",
    )
    platform_skills = [
        {"code": s.code, "body_md": render_skill_for_claude_plugin(s)}
        for s in plat_skills_rows
        if s.code not in disabled_platform_skill_codes
    ]

    all_eff_skills = await list_effective_skills_for_user(
        db, tenant_id=owner.tenant_id, user_id=owner.id, project_id=sess.project_id
    )
    all_skill_map = {s.code: s for s in all_eff_skills}
    plat_agents_rows = await list_effective_agents_for_surface(
        db, tenant_id=owner.tenant_id, surface="claude", include_main=False
    )
    platform_agents = [
        {
            "code": a.code,
            "body_md": render_agent_for_claude_plugin(
                a, [all_skill_map[c] for c in (a.skills or []) if c in all_skill_map]
            ),
        }
        for a in plat_agents_rows
        if a.code not in disabled_platform_agent_codes
    ]

    # 签发 24h 短期网关 Token（归集 owner 配额）与 24h `clm_` 会话 MCP Token
    gw_token = ai_service.issue_session_token(
        user_id=owner.id,
        tenant_id=owner.tenant_id,
        source="claude_web",
        session_id=str(sess.id),
        ttl_seconds=86400,
    )
    mcp_token = await issue_claude_session_mcp_token(
        db,
        user=owner,
        claude_session_id=sess.id,
        policy_overrides=dict(sess.tool_policy_overrides or {}),
    )
    carrier_mode = await _get_platform_mcp_carrier_mode(
        db,
        owner.tenant_id,
        sess.project_id,
        session_carrier_mode=getattr(sess, "mcp_carrier_mode", None),
    )
    sys_prompt = build_claude_platform_system_prompt(sess.work_dir, mcp_carrier_mode=carrier_mode)
    extra_instr = (getattr(sess, "custom_instructions", None) or "").strip()
    if extra_instr:
        sys_prompt += f"\n\n## 当前会话专属指令与约束（用户设定）\n{extra_instr}"

    allowed_tools = [k for k, v in (sess.tool_policy_overrides or {}).items() if v == "allow"]
    disallowed_tools = [k for k, v in (sess.tool_policy_overrides or {}).items() if v == "deny"]
    runtime_policy = await collect_session_runtime_policy(db, sess)

    effective_model = (sess.model or "").strip()
    if not effective_model or effective_model == "default":
        from app.modules.ai_platform.host.api import _resolve_tenant_default_model

        resolved_default = await _resolve_tenant_default_model(db, owner.tenant_id)
        if resolved_default and resolved_default != "default":
            effective_model = resolved_default

    res = await host_agent_hub.send_rpc(
        sess.server_id,
        "exec.open",
        {
            "session_id": str(sess.id),
            "linux_username": sess.linux_user,
            "work_dir": sess.work_dir,
            "config_session_id": sess.config_session_id,
            "cli_session_id": sess.current_cli_session_id,
            "resume": bool(sess.has_started_cli),
            "permission_mode": sess.permission_mode,
            "writable_dirs": runtime_policy["writable_dirs"],
            "policy_deny_tools": runtime_policy["policy_deny_tools"],
            "session_disallowed_tools": runtime_policy["session_disallowed_tools"],
            "model": effective_model,
            "subagent_view": sess.subagent_view or "text",
            "project_config_mode": sess.project_config_mode or "off",
            "selected_config_items": selected_local,
            "platform_skills": platform_skills,
            "platform_agents": platform_agents,
            "mcp_carrier_mode": carrier_mode,
            "mcp_url": ai_service.mcp_endpoint_url,
            "mcp_token": mcp_token,
            "anthropic_base_url": ai_service.gateway_anthropic_base_url,
            "anthropic_auth_token": gw_token,
            "system_prompt": sys_prompt,
            "allowed_tools": allowed_tools,
            "disallowed_tools": disallowed_tools,
            "is_personal_exempt": bool(srv.is_personal_exempt) if srv else False,
            "force_respawn": force_respawn,
        },
        timeout=30.0,
    )
    sess.process_epoch = str((res or {}).get("process_epoch") or sess.process_epoch or "")
    if (res or {}).get("config_hash"):
        sess.config_hash = str(res["config_hash"])
    if isinstance((res or {}).get("project_report"), dict):
        sess.project_config_report = res["project_report"]
    sess.has_started_cli = True
    await db.commit()
    return res or {}


async def try_steer_active_run(
    db: AsyncSession,
    *,
    sess: AIClaudeSession,
    actor: User,
    prompt: str,
) -> AIClaudeRun | None:
    """
    尝试将普通文本消息追加到当前正在执行的 Run（Steer）。
    - 斜杠控制命令（/clear、/compact 等）不走追加，保持排队更安全；
    - 等待审批或进程已结束/离线时返回 None，由调用方自动降级为正常排队。
    """
    if prompt.strip().startswith("/"):
        return None
    if sess.status != "running":
        return None
    active_run = (
        await db.execute(
            select(AIClaudeRun)
            .where(AIClaudeRun.session_id == sess.id, AIClaudeRun.status == "running")
            .order_by(AIClaudeRun.created_at.desc())
        )
    ).scalars().first()
    if active_run is None:
        return None

    pending_cnt = (
        await db.execute(
            select(func.count(AIClaudeApproval.id)).where(
                AIClaudeApproval.run_id == active_run.id,
                AIClaudeApproval.status == "pending",
            )
        )
    ).scalar_one()
    if int(pending_cnt or 0) > 0:
        return None

    if not await host_agent_hub.is_online_async(sess.server_id):
        return None

    try:
        res = await host_agent_hub.send_rpc(
            sess.server_id,
            "exec.steer",
            {
                "session_id": str(sess.id),
                "run_id": str(active_run.id),
                "prompt": prompt,
                "user_id": str(actor.id),
            },
            timeout=10.0,
        )
    except Exception as exc:
        logger.warning("exec.steer RPC 失败，将降级排队 (session=%s): %s", sess.id, exc)
        return None

    if not (res or {}).get("steered"):
        return None
    return active_run


async def enqueue_and_dispatch_prompt(
    db: AsyncSession,
    *,
    sess: AIClaudeSession,
    actor: User,
    prompt: str,
    source: str = "web",
) -> AIClaudeRun:
    """将提问入队（队列上限 32），空闲时立即拉起 Run 执行，忙碌时排队等候"""
    queued_cnt = (
        await db.execute(
            select(func.count(AIClaudeQueueItem.id)).where(
                AIClaudeQueueItem.session_id == sess.id,
                AIClaudeQueueItem.status == "queued",
            )
        )
    ).scalar_one()
    if int(queued_cnt or 0) >= MAX_QUEUE_DEPTH:
        raise RuntimeError(f"当前会话排队队列已满（上限 {MAX_QUEUE_DEPTH} 条）")

    run = AIClaudeRun(
        id=uuid.uuid4(),
        tenant_id=sess.tenant_id,
        session_id=sess.id,
        user_id=actor.id,
        prompt=prompt,
        source=source,
        status="queued",
    )
    db.add(run)
    qitem = AIClaudeQueueItem(
        tenant_id=sess.tenant_id,
        session_id=sess.id,
        user_id=actor.id,
        prompt=prompt,
        source=source,
        status="queued",
        run_id=run.id,
    )
    db.add(qitem)
    await db.commit()
    await db.refresh(run)

    await dispatch_next_queued_run(db, sess.id)
    await db.refresh(run)
    return run


async def dispatch_next_queued_run(db: AsyncSession, session_id: uuid.UUID) -> AIClaudeRun | None:
    """推进单会话串行队列：若无运行中 Run，则取出最早一条 queued 项提交给 Host Agent"""
    active = (
        await db.execute(
            select(AIClaudeRun).where(
                AIClaudeRun.session_id == session_id,
                AIClaudeRun.status == "running",
            )
        )
    ).scalars().first()
    if active is not None:
        return None

    # 若存在尚未人工确认解除的 unknown 异常轮次，暂停自动消费后续队列（防止重启失联后盲目重放写指令）
    unresolved_unknown = (
        await db.execute(
            select(AIClaudeRun.id).where(
                AIClaudeRun.session_id == session_id,
                AIClaudeRun.status == "unknown",
                AIClaudeRun.resolution.is_(None),
            )
        )
    ).scalars().first()
    if unresolved_unknown is not None:
        return None

    next_q = (
        await db.execute(
            select(AIClaudeQueueItem)
            .where(AIClaudeQueueItem.session_id == session_id, AIClaudeQueueItem.status == "queued")
            .order_by(asc(AIClaudeQueueItem.created_at))
            .limit(1)
        )
    ).scalars().first()
    if next_q is None:
        return None

    sess = (await db.execute(select(AIClaudeSession).where(AIClaudeSession.id == session_id))).scalars().first()
    if sess is None:
        return None
    owner = (await db.execute(select(User).where(User.id == sess.owner_id))).scalars().first()
    if owner is None:
        return None

    run = (await db.execute(select(AIClaudeRun).where(AIClaudeRun.id == next_q.run_id))).scalars().first()
    if run is None:
        return None

    try:
        open_res = await open_or_attach_claude_session(db, sess, owner)
        epoch = str(open_res.get("process_epoch") or sess.process_epoch or "")
        run.status = "running"
        run.process_epoch = epoch
        run.started_at = datetime.now(timezone.utc)
        next_q.status = "dispatched"
        sess.status = "running"
        sess.last_active_at = run.started_at
        await db.commit()

        await host_agent_hub.send_rpc(
            sess.server_id,
            "exec.input",
            {
                "session_id": str(sess.id),
                "run_id": str(run.id),
                "prompt": run.prompt,
            },
            timeout=20.0,
        )
        return run
    except Exception as exc:
        logger.warning("提交Claude Run 失败 (session=%s, run=%s): %s", session_id, run.id, exc)
        run.status = "failed"
        run.error_message = str(exc)[:480]
        run.finished_at = datetime.now(timezone.utc)
        next_q.status = "cancelled"
        sess.status = "idle"
        await db.commit()
        return None


async def _publish_run_event(run_id: uuid.UUID, envelope: dict[str, Any]) -> None:
    try:
        payload_str = json.dumps(envelope, ensure_ascii=False)
        await redis_client.xadd(
            f"stream:claude_run:{run_id}",
            {"seq": str(envelope.get("seq", 0)), "json": payload_str},
            maxlen=1000,
            approximate=True,
        )
        await redis_client.expire(f"stream:claude_run:{run_id}", 7200)
        await redis_client.publish(f"chan:claude_run:{run_id}", payload_str)
    except Exception:
        pass
    for q in list(_RUN_SUBSCRIBERS.get(run_id, set())):
        try:
            q.put_nowait(envelope)
        except asyncio.QueueFull:
            pass


async def handle_agent_exec_event(server_id: uuid.UUID, frame: dict[str, Any]) -> None:
    """
    Host Agent 回传 `exec.event` 统一回调：
    1. 落库 `ai_claude_run_events` 并广播给 Web SSE 与 Redis Stream
    2. 识别 `control_request(can_use_tool)` 落库待审批记录并触发 200ms 飞书聚合审批卡
    3. 识别 `result` 终态写回统计并自动推进会话串行队列
    """
    raw_run_id = str(frame.get("run_id") or "")
    raw_sess_id = str(frame.get("session_id") or "")
    seq = int(frame.get("seq") or 0)
    etype = str(frame.get("event_type") or "unknown")
    raw_ev = frame.get("raw") or {}

    try:
        run_uuid = uuid.UUID(raw_run_id)
        sess_uuid = uuid.UUID(raw_sess_id)
    except ValueError:
        return

    async with async_session_factory() as db:
        run = (await db.execute(select(AIClaudeRun).where(AIClaudeRun.id == run_uuid))).scalars().first()
        sess = (await db.execute(select(AIClaudeSession).where(AIClaudeSession.id == sess_uuid))).scalars().first()
        if run is None or sess is None:
            return

        if seq > 0:
            exists = (
                await db.execute(
                    select(AIClaudeRunEvent.id).where(
                        AIClaudeRunEvent.run_id == run_uuid, AIClaudeRunEvent.seq == seq
                    )
                )
            ).scalar_one_or_none()
            if exists is None:
                db.add(
                    AIClaudeRunEvent(
                        tenant_id=sess.tenant_id,
                        run_id=run_uuid,
                        seq=seq,
                        event_type=etype,
                        raw_event=raw_ev,
                    )
                )

        # 1. 审批请求投影与四级安全策略强拦截（系统硬禁止 > 管理员个人策略 > 会话策略 > 权限模式）
        if etype == "control_request":
            req_obj = raw_ev.get("request") or {}
            if req_obj.get("subtype") == "can_use_tool":
                req_id = str(raw_ev.get("request_id") or "")
                tool_name = str(req_obj.get("tool_name") or "UnknownTool")
                tool_input = req_obj.get("input") or {}

                if raw_ev.get("_auto_denied"):
                    from app.modules.ai_platform.governance.api import write_ai_audit_log

                    await write_ai_audit_log(
                        db,
                        tenant_id=sess.tenant_id,
                        actor=None,
                        event_type="claude.policy_blocked",
                        target_type="claude_session",
                        target_id=str(sess.id),
                        action_result="denied",
                        summary=f"Host Agent 安全策略自动拦截：{tool_name}（{raw_ev.get('_auto_deny_reason') or '策略拒绝'}）",
                        detail={"tool_name": tool_name, "session_id": str(sess.id)},
                    )
                elif raw_ev.get("_auto_approved_by_writable_dir"):
                    from app.modules.ai_platform.governance.api import write_ai_audit_log

                    await write_ai_audit_log(
                        db,
                        tenant_id=sess.tenant_id,
                        actor=None,
                        event_type="claude.writable_dir_auto_allowed",
                        target_type="claude_session",
                        target_id=str(sess.id),
                        action_result="ok",
                        summary=f"Host Agent 可写目录白名单自动放行：{tool_name}（{raw_ev.get('_auto_approved_by_writable_dir')}）",
                        detail={
                            "tool_name": tool_name,
                            "session_id": str(sess.id),
                            "target": tool_input.get("file_path") or tool_input.get("notebook_path") if isinstance(tool_input, dict) else "",
                        },
                    )
                elif not raw_ev.get("_auto_approved"):
                    from app.modules.ai_platform.governance.policy_engine import evaluate_tool_policy

                    pol_action, pol_reason, _risk = await evaluate_tool_policy(
                        db,
                        tenant_id=sess.tenant_id,
                        user_id=sess.owner_id,
                        tool_name=tool_name,
                        tool_input=tool_input,
                        session_policy_overrides=sess.tool_policy_overrides,
                    )

                    if pol_action == "deny":
                        try:
                            await host_agent_hub.send_rpc(
                                sess.server_id,
                                "exec.approve",
                                {
                                    "session_id": str(sess.id),
                                    "request_id": req_id,
                                    "decision": "deny",
                                    "tool_name": tool_name,
                                    "message": f"安全策略自动拦截：{pol_reason}",
                                },
                                timeout=10.0,
                            )
                        except Exception as exc:
                            logger.warning("策略自动拒绝下发失败: %s", exc)
                        raw_ev["_auto_denied"] = True
                        raw_ev["_auto_deny_reason"] = pol_reason
                        from app.modules.ai_platform.governance.api import write_ai_audit_log

                        await write_ai_audit_log(
                            db,
                            tenant_id=sess.tenant_id,
                            actor=None,
                            event_type="claude.policy_blocked",
                            target_type="claude_session",
                            target_id=str(sess.id),
                            action_result="denied",
                            summary=f"四级安全策略自动拦截：{tool_name}（{pol_reason}）",
                            detail={"tool_name": tool_name, "reason": pol_reason, "session_id": str(sess.id)},
                        )
                    elif pol_action == "allow":
                        try:
                            await host_agent_hub.send_rpc(
                                sess.server_id,
                                "exec.approve",
                                {
                                    "session_id": str(sess.id),
                                    "request_id": req_id,
                                    "decision": "allow",
                                    "tool_name": tool_name,
                                    "updated_input": tool_input,
                                },
                                timeout=10.0,
                            )
                            raw_ev["_auto_approved"] = True
                        except Exception as exc:
                            logger.warning("策略自动放行下发失败，回退人工审批: %s", exc)
                            pol_action = "ask"

                    if pol_action == "ask":
                        existing_appr = (
                            await db.execute(
                                select(AIClaudeApproval).where(
                                    AIClaudeApproval.run_id == run_uuid,
                                    AIClaudeApproval.request_id == req_id,
                                )
                            )
                        ).scalars().first()
                        if existing_appr is None:
                            appr = AIClaudeApproval(
                                tenant_id=sess.tenant_id,
                                session_id=sess_uuid,
                                run_id=run_uuid,
                                request_id=req_id,
                                process_epoch=run.process_epoch,
                                tool_name=tool_name,
                                tool_input=tool_input,
                                status="pending",
                                expires_at=datetime.now(timezone.utc) + timedelta(hours=DEFAULT_APPROVAL_TTL_HOURS),
                            )
                            db.add(appr)
                            sess.status = "waiting_approval"
                            await db.commit()
                            _schedule_feishu_approval_card_sync(sess_uuid, run_uuid)

        # 2. 文本提取与终态结算
        if etype == "assistant":
            msg = raw_ev.get("message") or {}
            for blk in msg.get("content") or []:
                if isinstance(blk, dict) and blk.get("type") == "text" and blk.get("text"):
                    run.result_text = (run.result_text + str(blk["text"]))[-50000:]

        if etype == "result":
            is_err = bool(raw_ev.get("is_error"))
            if run.status not in ("cancelled", "failed"):
                run.status = "failed" if is_err else "completed"
                if raw_ev.get("result") and isinstance(raw_ev.get("result"), str):
                    run.result_text = str(raw_ev["result"])[:50000]
                if run.prompt.strip().startswith("/compact"):
                    low = (run.result_text or "").lower()
                    if "no messages to compact" in low or "not enough messages to compact" in low:
                        run.status = "completed"
                        run.error_message = None
                        run.result_text = "当前会话暂无足够对话记录可压缩。"
                    elif not run.result_text.strip() and not is_err:
                        run.result_text = "上下文压缩已完成。"
                if is_err and run.status == "failed":
                    run.error_message = str(raw_ev.get("result") or "Claude CLI returned error")[:480]
            usage = raw_ev.get("usage") or {}
            run.input_tokens = int(usage.get("input_tokens") or run.input_tokens or 0)
            run.output_tokens = int(usage.get("output_tokens") or run.output_tokens or 0)
            if raw_ev.get("total_cost_usd") is not None:
                run.cost_usd = float(raw_ev.get("total_cost_usd") or 0.0)
            if run.finished_at is None:
                run.finished_at = datetime.now(timezone.utc)
            sess.status = "idle"
            sess.last_active_at = run.finished_at

        if etype == "process_exit" and run.status == "running":
            run.status = "unknown"
            run.error_message = f"Claude 进程意外退出 (code={raw_ev.get('exit_code')})"
            run.finished_at = datetime.now(timezone.utc)
            sess.status = "idle"

        await db.commit()

        envelope = {
            "seq": seq,
            "session_id": raw_sess_id,
            "run_id": raw_run_id,
            "type": etype,
            "raw": raw_ev,
            "background_tasks": frame.get("background_tasks") or [],
        }
        await _publish_run_event(run_uuid, envelope)

        if etype in ("result", "process_exit"):
            await dispatch_next_queued_run(db, sess_uuid)


async def interrupt_claude_session_runtime(
    db: AsyncSession,
    *,
    sess: AIClaudeSession,
    actor: User,
) -> dict[str, Any]:
    """定向中断当前会话：通知 Host Agent 解锁审批并中断进程，同时收敛 DB 中的运行中轮次与待审批记录"""
    agent_notified = False
    if await host_agent_hub.is_online_async(sess.server_id):
        try:
            rpc_res = await host_agent_hub.send_rpc(
                sess.server_id,
                "exec.interrupt",
                {"session_id": str(sess.id)},
                timeout=10.0,
            )
            agent_notified = bool((rpc_res or {}).get("interrupted"))
        except Exception as exc:
            logger.warning("exec.interrupt RPC 失败 (session=%s): %s", sess.id, exc)

    now = datetime.now(timezone.utc)
    pending_apprs = list(
        (
            await db.execute(
                select(AIClaudeApproval).where(
                    AIClaudeApproval.session_id == sess.id,
                    AIClaudeApproval.status == "pending",
                )
            )
        ).scalars().all()
    )
    for ap in pending_apprs:
        ap.status = "cancelled"
        ap.decided_by_id = actor.id
        ap.decision_note = "用户中断执行"
        ap.decided_at = now

    running_runs = list(
        (
            await db.execute(
                select(AIClaudeRun).where(
                    AIClaudeRun.session_id == sess.id,
                    AIClaudeRun.status == "running",
                )
            )
        ).scalars().all()
    )
    for r in running_runs:
        r.status = "cancelled"
        r.error_message = "本轮已中断。"
        r.finished_at = now

    sess.status = "idle"
    sess.last_active_at = now
    await db.commit()

    for r in running_runs:
        await _publish_run_event(
            r.id,
            {
                "seq": 999999,
                "session_id": str(sess.id),
                "run_id": str(r.id),
                "type": "result",
                "raw": {"type": "result", "is_error": True, "result": "本轮已中断。"},
                "background_tasks": [],
            },
        )
        _schedule_feishu_approval_card_sync(sess.id, r.id)

    return {
        "interrupted": True,
        "agent_notified": agent_notified,
        "cancelled_runs": len(running_runs),
        "cancelled_approvals": len(pending_apprs),
        "state": "idle",
    }


async def restart_claude_session_runtime(
    db: AsyncSession,
    *,
    sess: AIClaudeSession,
    actor: User,
) -> dict[str, Any]:
    """强制重启会话的 Claude Code 进程：终止旧进程、收敛异常/卡死运行状态，并以原会话上下文重新拉起"""
    if not await host_agent_hub.is_online_async(sess.server_id):
        raise ConnectionError("目标执行服务器 Host Agent 当前离线，无法强制重启")

    now = datetime.now(timezone.utc)
    old_epoch = sess.process_epoch or ""

    # 1. 收敛所有待审批与运行中轮次
    pending_apprs = list(
        (
            await db.execute(
                select(AIClaudeApproval).where(
                    AIClaudeApproval.session_id == sess.id,
                    AIClaudeApproval.status == "pending",
                )
            )
        ).scalars().all()
    )
    for ap in pending_apprs:
        ap.status = "cancelled"
        ap.decided_by_id = actor.id
        ap.decision_note = "强制重启会话"
        ap.decided_at = now

    running_runs = list(
        (
            await db.execute(
                select(AIClaudeRun).where(
                    AIClaudeRun.session_id == sess.id,
                    AIClaudeRun.status == "running",
                )
            )
        ).scalars().all()
    )
    for r in running_runs:
        r.status = "failed"
        r.error_message = "本轮失败。"
        r.finished_at = now

    # 2. 终止旧进程组（SIGTERM -> 5s SIGKILL）
    try:
        await host_agent_hub.send_rpc(
            sess.server_id,
            "exec.close",
            {"session_id": str(sess.id)},
            timeout=15.0,
        )
    except Exception as exc:
        logger.warning("强制重启 exec.close 失败 (session=%s): %s", sess.id, exc)

    # 3. 以 owner 身份重新拉起常驻进程（保留 cli_session_id 与 config_session_id）
    owner = (await db.execute(select(User).where(User.id == sess.owner_id))).scalars().first() or actor
    open_res = await open_or_attach_claude_session(db, sess, owner, force_respawn=True)
    sess.status = "idle"
    sess.last_active_at = datetime.now(timezone.utc)
    await db.commit()

    for r in running_runs:
        await _publish_run_event(
            r.id,
            {
                "seq": 999999,
                "session_id": str(sess.id),
                "run_id": str(r.id),
                "type": "process_exit",
                "raw": {"type": "process_exit", "reason": "force_restart"},
                "background_tasks": [],
            },
        )

    return {
        "restarted": True,
        "old_epoch": old_epoch,
        "new_epoch": str((open_res or {}).get("process_epoch") or sess.process_epoch or ""),
        "pid": (open_res or {}).get("pid"),
        "terminated_runs": len(running_runs),
        "cancelled_approvals": len(pending_apprs),
        "state": "idle",
    }


async def decide_claude_approval(
    db: AsyncSession,
    *,
    user: User,
    approval_id: uuid.UUID,
    decision: str,
    updated_input: dict[str, Any] | None = None,
    note: str = "",
) -> AIClaudeApproval:
    """审批裁决：校验归属权限（普通工具限 owner，AskUserQuestion 允许 operate 分享者）与过期时间"""
    appr = (
        await db.execute(
            select(AIClaudeApproval).where(
                AIClaudeApproval.id == approval_id,
                AIClaudeApproval.tenant_id == user.tenant_id,
            )
        )
    ).scalars().first()
    if appr is None:
        raise ValueError("审批记录不存在")
    if appr.status != "pending":
        raise ValueError(f"审批已处于终态: {appr.status}")

    sess, role = await resolve_session_access(db, user, appr.session_id)
    is_ask_user = appr.tool_name == "AskUserQuestion"
    if not is_ask_user and role != "owner":
        raise PermissionError("普通工具调用审批仅限会话 Owner 执行")
    if is_ask_user and role not in ("owner", "operate"):
        raise PermissionError("只读分享者无权作答 AskUserQuestion")

    now = datetime.now(timezone.utc)
    if appr.expires_at < now:
        appr.status = "expired"
        appr.decided_at = now
        await db.commit()
        raise ValueError("该审批请求已超过截止时间，已自动拒绝")

    # allow_session 支持本会话内对非 AskUserQuestion 工具自动放行（硬禁止 Bash 前缀仍在策略层拦死）
    effective_decision = decision
    if decision == "allow_session" and is_ask_user:
        effective_decision = "allow"

    wire_decision = "allow" if effective_decision in ("allow", "allow_session") else "deny"
    await host_agent_hub.send_rpc(
        sess.server_id,
        "exec.approve",
        {
            "session_id": str(sess.id),
            "request_id": appr.request_id,
            "decision": wire_decision,
            "allow_session": effective_decision == "allow_session",
            "tool_name": appr.tool_name,
            "updated_input": updated_input,
            "message": note,
        },
        timeout=15.0,
    )

    appr.status = effective_decision
    appr.decided_by_id = user.id
    appr.updated_input = updated_input
    appr.decision_note = note[:280] if note else None
    appr.decided_at = now

    # 检查是否还有其他 pending 审批，若无则会话切回 running
    remain = (
        await db.execute(
            select(func.count(AIClaudeApproval.id)).where(
                AIClaudeApproval.run_id == appr.run_id,
                AIClaudeApproval.status == "pending",
                AIClaudeApproval.id != appr.id,
            )
        )
    ).scalar_one()
    if int(remain or 0) == 0 and sess.status == "waiting_approval":
        sess.status = "running"

    await db.commit()
    await db.refresh(appr)
    _schedule_feishu_approval_card_sync(sess.id, appr.run_id)
    return appr


async def stream_claude_run_sse(
    run_id: uuid.UUID,
    tenant_id: uuid.UUID,
    after_seq: int = 0,
) -> AsyncIterator[bytes]:
    """Claude Run 事件 SSE 流（先订阅 Redis 再回放 DB 历史 + 定时 DB 兜底补齐，零丢包）"""
    q: asyncio.Queue = asyncio.Queue(maxsize=1024)
    _RUN_SUBSCRIBERS.setdefault(run_id, set()).add(q)
    last_sent = after_seq
    sub_ready = asyncio.Event()

    async def _bridge_redis() -> None:
        pubsub = None
        try:
            pubsub = redis_client.pubsub()
            await pubsub.subscribe(f"chan:claude_run:{run_id}")
            sub_ready.set()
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
            sub_ready.set()
        finally:
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe(f"chan:claude_run:{run_id}")
                    await pubsub.close()
                except Exception:
                    pass

    bridge = asyncio.create_task(_bridge_redis())
    try:
        # 1. 先确保 Redis 订阅就绪，再回放 DB 历史，彻底消除订阅前窗口丢事件
        try:
            await asyncio.wait_for(sub_ready.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            pass

        async with async_session_factory() as db:
            run = (
                await db.execute(
                    select(AIClaudeRun).where(AIClaudeRun.id == run_id, AIClaudeRun.tenant_id == tenant_id)
                )
            ).scalars().first()
            if run is None:
                yield f"event: claude\ndata: {json.dumps({'type': 'error', 'message': 'Run not found'})}\n\n".encode("utf-8")
                return

            hist = (
                await db.execute(
                    select(AIClaudeRunEvent)
                    .where(AIClaudeRunEvent.run_id == run_id, AIClaudeRunEvent.seq > after_seq)
                    .order_by(asc(AIClaudeRunEvent.seq))
                )
            ).scalars().all()
            for ev in hist:
                last_sent = ev.seq
                env = {
                    "seq": ev.seq,
                    "run_id": str(run_id),
                    "session_id": str(run.session_id),
                    "type": ev.event_type,
                    "raw": ev.raw_event,
                }
                yield f"event: claude\ndata: {json.dumps(env, ensure_ascii=False)}\n\n".encode("utf-8")
                if ev.event_type in ("result", "process_exit"):
                    return

            if run.status in ("completed", "failed", "interrupted", "unknown"):
                return

        while True:
            try:
                env = await asyncio.wait_for(q.get(), timeout=3.0)
            except asyncio.TimeoutError:
                # 每 3 秒补拉一次 DB 增量事件（兜底 Redis 抖动或跨 Worker 延迟），并发送心跳
                async with async_session_factory() as db:
                    missed = (
                        await db.execute(
                            select(AIClaudeRunEvent)
                            .where(AIClaudeRunEvent.run_id == run_id, AIClaudeRunEvent.seq > last_sent)
                            .order_by(asc(AIClaudeRunEvent.seq))
                        )
                    ).scalars().all()
                    for ev in missed:
                        last_sent = ev.seq
                        env_m = {
                            "seq": ev.seq,
                            "run_id": str(run_id),
                            "session_id": str(run.session_id),
                            "type": ev.event_type,
                            "raw": ev.raw_event,
                        }
                        yield f"event: claude\ndata: {json.dumps(env_m, ensure_ascii=False)}\n\n".encode("utf-8")
                        if ev.event_type in ("result", "process_exit"):
                            return
                    st = (await db.execute(select(AIClaudeRun.status).where(AIClaudeRun.id == run_id))).scalar_one_or_none()
                    if st in ("completed", "failed", "interrupted", "unknown"):
                        return
                yield b": keepalive\n\n"
                continue

            seq_val = int(env.get("seq") or 0)
            if seq_val > 0 and seq_val <= last_sent:
                continue
            if seq_val > 0:
                last_sent = seq_val
            yield f"event: claude\ndata: {json.dumps(env, ensure_ascii=False)}\n\n".encode("utf-8")
            if env.get("type") in ("result", "process_exit"):
                break
    finally:
        bridge.cancel()
        subs = _RUN_SUBSCRIBERS.get(run_id)
        if subs:
            subs.discard(q)
            if not subs:
                _RUN_SUBSCRIBERS.pop(run_id, None)


# ===================== 飞书 200ms 去抖聚合审批卡 + `/cc` 双向同步 =====================


def _build_feishu_claude_approval_card(sess: AIClaudeSession, approvals: list[AIClaudeApproval]) -> dict[str, Any]:
    pending = [a for a in approvals if a.status == "pending"]
    decided = [a for a in approvals if a.status != "pending"]
    header_color = "orange" if pending else "green"
    title = f"🔐 Claude 工具审批 ({len(pending)} 待审 / {len(decided)} 已决) · {sess.title[:24]}"

    elements: list[dict[str, Any]] = []
    for a in pending[:3]:
        preview = json.dumps(a.tool_input or {}, ensure_ascii=False)[:240]
        elements.append(
            {
                "tag": "markdown",
                "content": f"**待审批：`{a.tool_name}`**\n```json\n{preview}\n```",
            }
        )
        btns = [
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "✅ 允许一次"},
                "type": "primary",
                "value": {"action": "claude_approval", "approval_id": str(a.id), "decision": "allow"},
            },
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "❌ 拒绝"},
                "type": "danger",
                "value": {"action": "claude_approval", "approval_id": str(a.id), "decision": "deny"},
            },
        ]
        if a.tool_name in READ_ONLY_SESSION_ALLOW_TOOLS:
            btns.insert(
                1,
                {
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": "🔓 本会话允许"},
                    "type": "default",
                    "value": {"action": "claude_approval", "approval_id": str(a.id), "decision": "allow_session"},
                },
            )
        elements.append({"tag": "action", "actions": btns})

    if decided:
        lines = [f"- `{a.tool_name}` → **{a.status}**" for a in decided[-3:]]
        elements.append({"tag": "hr"})
        elements.append({"tag": "markdown", "content": "**最近已裁决：**\n" + "\n".join(lines)})

    return {
        "schema": "2.0",
        "header": {"template": header_color, "title": {"tag": "plain_text", "content": title}},
        "body": {"elements": elements or [{"tag": "markdown", "content": "全部审批已处理完成。"}]},
    }


def _schedule_feishu_approval_card_sync(session_id: uuid.UUID, run_id: uuid.UUID) -> None:
    """200ms 去抖合并同一 Run 并行审批，推送或 Patch 1 张聚合审批卡"""
    old = _FEISHU_APPR_DEBOUNCE.get(run_id)
    if old and not old.done():
        old.cancel()

    async def _debounced() -> None:
        await asyncio.sleep(0.2)
        try:
            async with async_session_factory() as db:
                sess = (await db.execute(select(AIClaudeSession).where(AIClaudeSession.id == session_id))).scalars().first()
                if sess is None:
                    return
                cli = await load_tenant_feishu_client(db, sess.tenant_id)
                if cli is None:
                    return
                apprs = list(
                    (
                        await db.execute(
                            select(AIClaudeApproval)
                            .where(AIClaudeApproval.run_id == run_id)
                            .order_by(asc(AIClaudeApproval.created_at))
                        )
                    ).scalars().all()
                )
                if not apprs:
                    return
                card = _build_feishu_claude_approval_card(sess, apprs)
                card_rec = (
                    await db.execute(
                        select(AIClaudeFeishuApprovalCard).where(AIClaudeFeishuApprovalCard.run_id == run_id)
                    )
                ).scalars().first()
                if card_rec is not None:
                    await cli.patch_card(card_rec.message_id, card)
                    card_rec.approval_ids = [str(a.id) for a in apprs]
                    await db.commit()
                    return

                # 投递优先级：话题/群绑定 -> 未绑定回落 owner 1v1 私聊
                bind = (
                    await db.execute(
                        select(AIClaudeFeishuBinding)
                        .where(AIClaudeFeishuBinding.session_id == session_id)
                        .order_by(desc(AIClaudeFeishuBinding.updated_at))
                        .limit(1)
                    )
                ).scalars().first()
                msg_id = ""
                chat_id = ""
                if bind and bind.root_message_id:
                    msg_id = await cli.reply_card(bind.root_message_id, card)
                    chat_id = bind.chat_id
                else:
                    im_bind = (
                        await db.execute(
                            select(AIUserImBinding).where(
                                AIUserImBinding.tenant_id == sess.tenant_id,
                                AIUserImBinding.user_id == sess.owner_id,
                                AIUserImBinding.channel == "feishu",
                            )
                        )
                    ).scalars().first()
                    if im_bind and im_bind.open_id:
                        msg_id = await cli.send_private_card(im_bind.open_id, card)
                        chat_id = im_bind.open_id

                if msg_id:
                    db.add(
                        AIClaudeFeishuApprovalCard(
                            tenant_id=sess.tenant_id,
                            session_id=session_id,
                            run_id=run_id,
                            chat_id=chat_id,
                            message_id=msg_id,
                            approval_ids=[str(a.id) for a in apprs],
                        )
                    )
                    await db.commit()
        except Exception as exc:
            logger.debug("飞书Claude 会话台聚合审批卡同步忽略: %s", exc)
        finally:
            _FEISHU_APPR_DEBOUNCE.pop(run_id, None)

    try:
        _FEISHU_APPR_DEBOUNCE[run_id] = asyncio.create_task(_debounced())
    except RuntimeError:
        pass


async def _handle_feishu_claude_chat(db: AsyncSession, user: User, event_ctx: dict[str, Any]) -> bool:
    """飞书 `/cc` 与已绑定会话的双向流式同步处理器"""
    text = str(event_ctx.get("text") or "").strip()
    chat_id = str(event_ctx.get("chat_id") or "")
    # 优先查找已绑定会话，其次找用户最近活跃会话
    bind = (
        await db.execute(
            select(AIClaudeFeishuBinding)
            .where(AIClaudeFeishuBinding.tenant_id == user.tenant_id, AIClaudeFeishuBinding.chat_id == chat_id)
            .order_by(desc(AIClaudeFeishuBinding.updated_at))
            .limit(1)
        )
    ).scalars().first()
    sess: AIClaudeSession | None = None
    if bind:
        sess = (await db.execute(select(AIClaudeSession).where(AIClaudeSession.id == bind.session_id))).scalars().first()
    if sess is None:
        sess = (
            await db.execute(
                select(AIClaudeSession)
                .where(
                    AIClaudeSession.tenant_id == user.tenant_id,
                    AIClaudeSession.owner_id == user.id,
                    AIClaudeSession.status != "archived",
                )
                .order_by(desc(AIClaudeSession.updated_at))
                .limit(1)
            )
        ).scalars().first()

    cli = await load_tenant_feishu_client(db, user.tenant_id)
    if sess is None:
        if cli:
            card = build_ai_streaming_reply_card(
                title="🛠 Claude 会话台",
                actor_name=user.full_name or user.username,
                status="failed",
                markdown_body="您尚未创建 Claude 会话台会话，请先在 NovaDev Web 端新建并绑定工作目录。",
            )
            if event_ctx.get("chat_type") == "p2p":
                await cli.send_private_card(event_ctx["open_id"], card)
            else:
                await cli.reply_card(event_ctx["message_id"], card)
        return True

    # 群绑定非 owner 发言强制降级为 manual（V3 §7.3 安全约束）
    if sess.owner_id != user.id and sess.permission_mode != "manual":
        sess.permission_mode = "manual"
        await db.commit()

    run = await enqueue_and_dispatch_prompt(db, sess=sess, actor=user, prompt=text, source="feishu")
    if cli:
        ack = build_ai_streaming_reply_card(
            title=f"🛠 Claude 会话台 · {sess.title[:24]}",
            actor_name=user.full_name or user.username,
            status="running",
            markdown_body=f"已提交任务（Run `{str(run.id)[:8]}`），执行中…",
        )
        msg_id = (
            await cli.send_private_card(event_ctx["open_id"], ack)
            if event_ctx.get("chat_type") == "p2p"
            else await cli.reply_card(event_ctx["message_id"], ack)
        )
        if msg_id:
            asyncio.create_task(_relay_claude_run_to_feishu_card(sess.tenant_id, sess.title, user.full_name or user.username, run.id, msg_id))
    return True


async def _relay_claude_run_to_feishu_card(
    tenant_id: uuid.UUID,
    sess_title: str,
    actor_name: str,
    run_id: uuid.UUID,
    msg_id: str,
) -> None:
    async with async_session_factory() as db:
        cli = await load_tenant_feishu_client(db, tenant_id)
    if cli is None:
        return

    buf: list[str] = []
    last_patch = time.monotonic()
    async for chunk in stream_claude_run_sse(run_id, tenant_id, after_seq=0):
        line = chunk.decode("utf-8", errors="ignore")
        if not line.startswith("event: claude"):
            continue
        data_idx = line.find("data:")
        if data_idx < 0:
            continue
        try:
            ev = json.loads(line[data_idx + 5 :].strip())
        except Exception:
            continue
        etype = ev.get("type")
        raw = ev.get("raw") or {}
        if etype == "assistant":
            for blk in (raw.get("message") or {}).get("content") or []:
                if isinstance(blk, dict) and blk.get("type") == "text":
                    buf.append(str(blk.get("text") or ""))
        now = time.monotonic()
        if etype in ("result", "process_exit") or (now - last_patch >= 2.0 and buf):
            last_patch = now
            status_val = "done" if etype == "result" and not raw.get("is_error") else ("failed" if etype in ("result", "process_exit") else "running")
            body = "".join(buf)[-3500:] or (str(raw.get("result") or "执行完成")[:3500] if etype == "result" else "执行中…")
            try:
                await cli.patch_card(
                    msg_id,
                    build_ai_streaming_reply_card(
                        title=f"🛠 Claude 会话台 · {sess_title[:24]}",
                        actor_name=actor_name,
                        status=status_val,
                        markdown_body=body,
                    ),
                )
            except Exception:
                pass


async def _handle_feishu_claude_approval_card_action(
    db: AsyncSession,
    user: User,
    action_val: dict[str, Any],
    open_message_id: str,
) -> dict[str, Any]:
    try:
        appr_id = uuid.UUID(str(action_val.get("approval_id")))
        decision = str(action_val.get("decision") or "deny")
        await decide_claude_approval(db, user=user, approval_id=appr_id, decision=decision)
        return {"toast": {"type": "success", "content": f"已提交审批裁决: {decision}"}}
    except Exception as exc:
        return {"toast": {"type": "error", "content": str(exc)[:100]}}


async def expire_stale_claude_approvals_once() -> int:
    """扫描已超时的 pending 工具审批单，自动拒绝并释放 waiting_approval 状态，防止会话卡死"""
    now = datetime.now(timezone.utc)
    expired_count = 0
    async with async_session_factory() as db:
        stale = (
            await db.execute(
                select(AIClaudeApproval)
                .where(AIClaudeApproval.status == "pending", AIClaudeApproval.expires_at < now)
                .limit(50)
            )
        ).scalars().all()
        if not stale:
            return 0
        touched_sessions: set[uuid.UUID] = set()
        for appr in stale:
            appr.status = "expired"
            appr.decision_note = "审批超时自动拒绝"
            appr.decided_at = now
            touched_sessions.add(appr.session_id)
            expired_count += 1
            sess = (await db.execute(select(AIClaudeSession).where(AIClaudeSession.id == appr.session_id))).scalars().first()
            if sess and await host_agent_hub.is_online_async(sess.server_id):
                try:
                    await host_agent_hub.send_rpc(
                        sess.server_id,
                        "exec.approve",
                        {
                            "session_id": str(sess.id),
                            "request_id": appr.request_id,
                            "decision": "deny",
                            "tool_name": appr.tool_name,
                            "message": "工具审批超过有效期，已自动拒绝",
                        },
                        timeout=8.0,
                    )
                except Exception:
                    pass
        for sid in touched_sessions:
            remain = (
                await db.execute(
                    select(func.count(AIClaudeApproval.id)).where(
                        AIClaudeApproval.session_id == sid,
                        AIClaudeApproval.status == "pending",
                    )
                )
            ).scalar_one()
            if int(remain or 0) == 0:
                sess = (await db.execute(select(AIClaudeSession).where(AIClaudeSession.id == sid))).scalars().first()
                if sess and sess.status == "waiting_approval":
                    sess.status = "running"
        await db.commit()
    return expired_count


async def expire_stale_claude_approvals_loop(stop_event: asyncio.Event) -> None:
    """ai-worker 后台协程：每 60s 清理超时未处理审批单"""
    while not stop_event.is_set():
        try:
            cnt = await expire_stale_claude_approvals_once()
            if cnt:
                logger.info("⏱️ 已自动清理超时未审批单: %d 条", cnt)
        except Exception as exc:
            logger.warning("审批超时清理异常: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=60.0)
        except asyncio.TimeoutError:
            pass


# 自动挂载到 HostAgentHub 与 飞书入站路由器
host_agent_hub.register_claude_event_handler(handle_agent_exec_event)
register_claude_feishu_chat_handler(_handle_feishu_claude_chat)
register_card_action_handler("claude_approval", _handle_feishu_claude_approval_card_action)
