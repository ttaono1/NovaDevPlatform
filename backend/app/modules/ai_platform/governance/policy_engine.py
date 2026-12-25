"""
四级安全策略运行态裁决引擎与风险分级器。
生效优先级：系统硬禁止 > 管理员个人策略 (AIUserPolicy) > 会话级策略 > 权限模式默认行为。
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.modules.ai_platform.models.governance import AIUserPolicy
from app.modules.ai_platform.models.host import AIServer

SYSTEM_HARD_DENY_BASH_PREFIXES: tuple[str, ...] = (
    "rm -rf /",
    "rm -rf /*",
    "mkfs",
    "dd if=",
    ":(){ :|:& };:",
    "chmod -r 777 /",
    "chown -r root",
    "shutdown",
    "reboot",
    "poweroff",
    "halt",
)

_HIGH_RISK_BASH_PATTERNS = (
    re.compile(r"\b(ssh|sshpass|scp|rsync|sudo|su|passwd|useradd|userdel|chmod|chown|kill|pkill)\b", re.I),
    re.compile(r"\brm\s+-[a-z]*[rf]", re.I),
    re.compile(r"curl\s+.*\|\s*(sh|bash)", re.I),
    re.compile(r"\bgit\s+push\b", re.I),
    re.compile(r"\b(drop\s+table|drop\s+database|truncate\s+table|delete\s+from)\b", re.I),
    re.compile(r"\bdocker\s+(rm|rmi|system\s+prune|exec)\b", re.I),
)


def classify_tool_risk(tool_name: str, tool_input: Any) -> str:
    """对工具调用进行风险分级：high | medium | low"""
    t = (tool_name or "").strip()
    if t == "Bash":
        cmd = str(tool_input.get("command") or "") if isinstance(tool_input, dict) else str(tool_input or "")
        low_cmd = cmd.strip().lower()
        for hard in SYSTEM_HARD_DENY_BASH_PREFIXES:
            if hard in low_cmd:
                return "high"
        for pat in _HIGH_RISK_BASH_PATTERNS:
            if pat.search(cmd):
                return "high"
        return "medium"
    if t in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return "medium"
    if t.startswith("mcp__") and any(k in t.lower() for k in ("create", "update", "delete", "write", "execute", "run", "dispatch")):
        return "medium"
    return "low"


def _match_bash_prefix(cmd: str, prefix: str) -> bool:
    c = (cmd or "").strip().lower()
    p = (prefix or "").strip().lower()
    if not c or not p:
        return False
    # 支持完整前缀匹配或命令行内子段匹配（处理 && / ; / | 拼接）
    if c.startswith(p) or p in c:
        return True
    return False


GLOBAL_DEFAULT_POLICY_KV_KEY = "ai_platform.global_default_policy"


async def load_global_default_policy(
    db: AsyncSession,
    tenant_id: uuid.UUID,
) -> dict[str, Any] | None:
    """读取租户级全局默认 AI 安全策略（存储于 ConfigKVSetting tenant 作用域）"""
    from app.modules.config_center.kv_service import resolve_kv

    res = await resolve_kv(db, GLOBAL_DEFAULT_POLICY_KV_KEY, tenant_id=tenant_id, default=None)
    val = res.get("value") if isinstance(res, dict) else None
    return val if isinstance(val, dict) else None


async def load_user_policy(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
) -> AIUserPolicy | None:
    return (
        await db.execute(
            select(AIUserPolicy).where(
                AIUserPolicy.tenant_id == tenant_id,
                AIUserPolicy.user_id == user_id,
            )
        )
    ).scalars().first()


async def check_server_access_allowed(
    db: AsyncSession,
    *,
    user: User,
    server: AIServer,
) -> None:
    """
    校验用户是否有权访问目标执行服务器：
    1. personal 个人专属服务器仅允许 owner_id 本人（及超级管理员）访问；
    2. 若管理员给用户配置了 allowed_server_ids 白名单，则必须在白名单内。
    """
    scope = getattr(server, "scope", "global") or "global"
    if scope == "personal":
        shared_set = {str(x) for x in (getattr(server, "shared_user_ids", None) or []) if x}
        if server.owner_id != user.id and str(user.id) not in shared_set and not user.is_superuser:
            raise HTTPException(status_code=403, detail="该服务器为其他成员的个人专属执行机，且未授权给您访问")

    if not user.is_superuser:
        pol = await load_user_policy(db, user.tenant_id, user.id)
        allowed_ids = pol.allowed_server_ids if (pol and isinstance(pol.allowed_server_ids, list) and len(pol.allowed_server_ids) > 0) else None
        if allowed_ids is None:
            gpol = await load_global_default_policy(db, user.tenant_id)
            if gpol and isinstance(gpol.get("allowed_server_ids"), list) and len(gpol["allowed_server_ids"]) > 0:
                allowed_ids = gpol["allowed_server_ids"]
        if allowed_ids:
            allowed_set = {str(x) for x in allowed_ids if x}
            if str(server.id) not in allowed_set:
                raise HTTPException(status_code=403, detail="管理员策略未授权您访问该执行服务器（不在服务器白名单内）")


async def evaluate_tool_policy(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tool_name: str,
    tool_input: Any,
    session_policy_overrides: dict[str, Any] | None = None,
) -> tuple[str, str, str]:
    """
    评估工具调用裁决结果，返回 `(action, reason, risk_level)`：
    - action: 'deny' | 'allow' | 'ask'
    - reason: 命中的策略中文说明
    - risk_level: 'high' | 'medium' | 'low'
    """
    t_name = (tool_name or "").strip()
    risk = classify_tool_risk(t_name, tool_input)

    if t_name == "AskUserQuestion":
        return "ask", "需用户作答", "low"

    cmd = ""
    if t_name == "Bash" and isinstance(tool_input, dict):
        cmd = str(tool_input.get("command") or "").strip()

    # 第 1 级：系统硬禁止 Bash 前缀（最高优先级，任何人都不可覆盖）
    if t_name == "Bash" and cmd:
        for hard in SYSTEM_HARD_DENY_BASH_PREFIXES:
            if _match_bash_prefix(cmd, hard):
                return "deny", f"命中系统硬禁止高危命令策略（{hard}）", "high"

    # 第 2 级：管理员个人策略 (AIUserPolicy) > 全局默认策略 (ConfigKVSetting)
    pol = await load_user_policy(db, tenant_id, user_id)
    gpol = await load_global_default_policy(db, tenant_id)
    policy_layers: list[tuple[str, dict[str, Any], dict[str, Any], dict[str, Any]]] = []
    if pol:
        policy_layers.append((
            "管理员个人策略",
            pol.bash_prefix_policies if isinstance(pol.bash_prefix_policies, dict) else {},
            pol.platform_mcp_policies if isinstance(pol.platform_mcp_policies, dict) else {},
            pol.builtin_tool_policies if isinstance(pol.builtin_tool_policies, dict) else {},
        ))
    if gpol:
        policy_layers.append((
            "全局默认策略",
            gpol.get("bash_prefix_policies") if isinstance(gpol.get("bash_prefix_policies"), dict) else {},
            gpol.get("platform_mcp_policies") if isinstance(gpol.get("platform_mcp_policies"), dict) else {},
            gpol.get("builtin_tool_policies") if isinstance(gpol.get("builtin_tool_policies"), dict) else {},
        ))

    for scope_label, bash_pols, mcp_pols, builtin_pols in policy_layers:
        # 2a. Bash 命令前缀策略（先判 deny 再判 allow / ask）
        if t_name == "Bash" and cmd and bash_pols:
            for pref, act in bash_pols.items():
                if str(act).lower() == "deny" and _match_bash_prefix(cmd, str(pref)):
                    return "deny", f"命中{scope_label}：禁止执行包含 `{pref}` 的命令", "high"
            for pref, act in bash_pols.items():
                if str(act).lower() == "ask" and _match_bash_prefix(cmd, str(pref)):
                    return "ask", f"命中{scope_label}：`{pref}` 需逐次审批", risk
            for pref, act in bash_pols.items():
                if str(act).lower() == "allow" and _match_bash_prefix(cmd, str(pref)):
                    return "allow", f"命中{scope_label}：`{pref}` 免审放行", risk

        # 2b. 平台 MCP 工具三态策略
        if t_name.startswith("mcp__") and mcp_pols:
            short_name = t_name.split("__")[-1]
            act = mcp_pols.get(short_name) or mcp_pols.get(t_name)
            if act in ("deny", "allow", "ask"):
                label = {"deny": "禁止", "allow": "免审放行", "ask": "需审批"}[act]
                return act, f"命中{scope_label} MCP 工具（{short_name}: {label}）", risk

        # 2c. 内置工具三态策略（Bash / Edit / Write / Read / WebFetch 等）
        if builtin_pols:
            act = builtin_pols.get(t_name)
            if act in ("deny", "allow", "ask"):
                label = {"deny": "禁止", "allow": "免审放行", "ask": "需审批"}[act]
                return act, f"命中{scope_label}内置工具（{t_name}: {label}）", risk

    # 第 3 级：会话级覆盖策略
    if isinstance(session_policy_overrides, dict):
        act = session_policy_overrides.get(t_name)
        if act in ("deny", "allow", "ask"):
            label = {"deny": "禁止", "allow": "自动放行", "ask": "需审批"}[act]
            return act, f"命中会话级工具策略（{t_name}: {label}）", risk

    return "ask", "默认需人工确认", risk
