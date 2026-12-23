"""
Agent / Skill / 平台运行时开关配置中心 API
挂载前缀：`/api/v1/ai-platform/skills`
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.user import User
from app.modules.ai_platform.models.assistant import (
    AIAgentSpec,
    AIPlatformSetting,
    AISkill,
    AISkillVersion,
)
from app.modules.ai_platform.skills.service import (
    ensure_tenant_builtin_agents_and_skills,
    list_effective_agents_for_surface,
    list_effective_skills_for_user,
    normalize_surfaces,
    render_agent_for_claude_plugin,
    render_skill_for_claude_plugin,
    rollback_skill_to_version,
    validate_skill_payload,
)

router = APIRouter(prefix="/skills", tags=["AI Platform Agents & Skills"])


def _is_skill_admin(user: User) -> bool:
    if user.is_superuser:
        return True
    perms = {
        p.code
        for g in (getattr(user, "groups", []) or [])
        for p in (getattr(g, "permissions", []) or [])
        if getattr(p, "code", None)
    } | {p.code for p in (getattr(user, "direct_permissions", []) or []) if getattr(p, "code", None)}
    return bool(perms & {"ai.skill.manage", "ai.admin", "settings:manage"})


class SkillUpsertReq(BaseModel):
    code: str = Field(..., min_length=2, max_length=80, pattern=r"^[a-z0-9][a-z0-9\-_]*$")
    name: str = Field(..., min_length=1, max_length=120)
    scope: str = Field(default="personal", pattern="^(system|project|personal)$")
    project_id: uuid.UUID | None = None
    description: str = Field(..., min_length=2, max_length=200)
    when_to_use: str = Field(default="", max_length=160)
    priority: int = Field(default=80, ge=0, le=100)
    claude_enabled: bool = True
    surfaces: list[str] | None = None
    triggers: list[str] = Field(default_factory=list)
    triggers_all: list[str] = Field(default_factory=list)
    gated_tools: list[str] = Field(default_factory=list)
    body_md: str = Field(..., min_length=2)
    enabled: bool = True
    change_note: str = Field(default="在线更新", max_length=200)


class AgentCreateReq(BaseModel):
    code: str = Field(..., min_length=2, max_length=64, pattern=r"^[a-z][a-z0-9_\-]*$")
    name: str = Field(..., min_length=1, max_length=100)
    layer: str = Field(default="sub", pattern="^(sub|leaf)$")
    route_alias: str | None = None
    system_prompt: str = Field(default="", max_length=16000)
    tools: list[str] = Field(default_factory=list)
    delegate_roles: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    surfaces: list[str] | None = None
    max_tool_calls: int = Field(default=6, ge=1, le=40)
    timeout_seconds: int = Field(default=60, ge=10, le=600)
    thinking_budget: int = Field(default=0, ge=0, le=32768)
    enabled: bool = True


class AgentUpdateReq(BaseModel):
    name: str | None = None
    route_alias: str | None = None
    system_prompt: str | None = None
    tools: list[str] | None = None
    delegate_roles: list[str] | None = None
    skills: list[str] | None = None
    surfaces: list[str] | None = None
    max_tool_calls: int | None = Field(default=None, ge=1, le=40)
    timeout_seconds: int | None = Field(default=None, ge=10, le=600)
    thinking_budget: int | None = Field(default=None, ge=0, le=32768)
    enabled: bool | None = None


class PlatformSettingsReq(BaseModel):
    claude_platform_tools_mode: str = Field(default="main", pattern="^(main|agent)$")
    claude_config_isolation_enabled: bool = True
    subagent_view_mode: str = Field(default="text", pattern="^(off|lifecycle|text|full)$")


@router.get("")
async def list_skills(
    project_id: uuid.UUID | None = Query(default=None),
    claude_only: bool = Query(default=False),
    surface: str | None = Query(default=None),
    include_disabled: bool = Query(default=False),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    if include_disabled and _is_skill_admin(current_user):
        await ensure_tenant_builtin_agents_and_skills(db, current_user.tenant_id)
        rows = (
            await db.execute(
                select(AISkill)
                .where(AISkill.tenant_id == current_user.tenant_id)
                .order_by(AISkill.code)
            )
        ).scalars().all()
        return [r.to_dict() for r in rows]
    rows = await list_effective_skills_for_user(
        db,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        project_id=project_id,
        claude_only=claude_only,
        surface=surface,
    )
    return [r.to_dict() for r in rows]


@router.post("")
async def create_or_update_skill(
    req: SkillUpsertReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    if req.scope in ("system", "project") and not _is_skill_admin(current_user):
        raise HTTPException(status_code=403, detail="创建或修改系统/项目级技能需要管理员权限")

    from app.modules.ai_platform.adapters.testops_tools import get_registered_tool_names

    try:
        validate_skill_payload(
            description=req.description,
            when_to_use=req.when_to_use,
            body_md=req.body_md,
            gated_tools=req.gated_tools,
            known_tool_names=get_registered_tool_names(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    owner_id = current_user.id if req.scope == "personal" else None
    proj_id = req.project_id if req.scope == "project" else None

    stmt = select(AISkill).where(
        AISkill.tenant_id == current_user.tenant_id,
        AISkill.scope == req.scope,
        AISkill.code == req.code,
    )
    if owner_id:
        stmt = stmt.where(AISkill.owner_id == owner_id)
    if proj_id:
        stmt = stmt.where(AISkill.project_id == proj_id)
    skill = (await db.execute(stmt)).scalars().first()

    eff_surfaces = normalize_surfaces(
        req.surfaces,
        default=skill.surfaces if skill is not None and isinstance(skill.surfaces, list) else ["assistant", "claude", "terminal"],
        claude_enabled=req.claude_enabled if req.surfaces is None else None,
    )
    eff_claude_enabled = "claude" in eff_surfaces

    if skill is None:
        skill = AISkill(
            id=uuid.uuid4(),
            tenant_id=current_user.tenant_id,
            code=req.code,
            name=req.name,
            scope=req.scope,
            owner_id=owner_id,
            project_id=proj_id,
            description=req.description,
            when_to_use=req.when_to_use,
            priority=req.priority,
            claude_enabled=eff_claude_enabled,
            surfaces=eff_surfaces,
            triggers=req.triggers,
            triggers_all=req.triggers_all,
            gated_tools=req.gated_tools,
            body_md=req.body_md,
            active_version=1,
            is_builtin=False,
            enabled=req.enabled,
        )
        db.add(skill)
        new_ver = 1
    else:
        new_ver = int(skill.active_version or 1) + 1
        skill.name = req.name
        skill.description = req.description
        skill.when_to_use = req.when_to_use
        skill.priority = req.priority
        skill.claude_enabled = eff_claude_enabled
        skill.surfaces = eff_surfaces
        skill.triggers = req.triggers
        skill.triggers_all = req.triggers_all
        skill.gated_tools = req.gated_tools
        skill.body_md = req.body_md
        skill.enabled = req.enabled
        skill.active_version = new_ver

    db.add(
        AISkillVersion(
            tenant_id=current_user.tenant_id,
            skill_id=skill.id,
            version=new_ver,
            description=req.description,
            gated_tools=req.gated_tools,
            triggers=req.triggers,
            body_md=req.body_md,
            editor_id=current_user.id,
            change_note=req.change_note,
        )
    )
    await db.commit()
    await db.refresh(skill)
    return skill.to_dict()


@router.get("/{skill_id}/versions")
async def list_skill_versions(
    skill_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    rows = (
        await db.execute(
            select(AISkillVersion)
            .where(
                AISkillVersion.skill_id == skill_id,
                AISkillVersion.tenant_id == current_user.tenant_id,
            )
            .order_by(desc(AISkillVersion.version))
        )
    ).scalars().all()
    return [r.to_dict() for r in rows]


@router.post("/{skill_id}/rollback/{target_version}")
async def rollback_skill_endpoint(
    skill_id: uuid.UUID,
    target_version: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    skill = (
        await db.execute(
            select(AISkill).where(AISkill.id == skill_id, AISkill.tenant_id == current_user.tenant_id)
        )
    ).scalars().first()
    if not skill:
        raise HTTPException(status_code=404, detail="技能不存在")
    if skill.scope != "personal" and not _is_skill_admin(current_user):
        raise HTTPException(status_code=403, detail="回滚系统/项目技能需要管理员权限")
    if skill.scope == "personal" and skill.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="无权修改他人个人技能")

    try:
        updated = await rollback_skill_to_version(
            db, skill=skill, target_version=target_version, operator_id=current_user.id
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return updated.to_dict()


@router.get("/{skill_id}/claude-preview")
async def preview_claude_plugin_markdown(
    skill_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    skill = (
        await db.execute(
            select(AISkill).where(AISkill.id == skill_id, AISkill.tenant_id == current_user.tenant_id)
        )
    ).scalars().first()
    if not skill:
        raise HTTPException(status_code=404, detail="技能不存在")
    return {"code": skill.code, "markdown": render_skill_for_claude_plugin(skill)}


# ===================== 分层 Agent 配置与平台运行时开关 =====================


@router.get("/tools/catalog")
async def list_registered_platform_tools(
    current_user: User = Depends(get_current_active_user),
):
    """返回平台所有已注册业务工具目录（供 Agent 工具白名单与 Skill gated_tools 配置多选框使用）"""
    from app.modules.ai_platform.adapters.testops_tools import PLATFORM_TOOLS

    return [
        {
            "name": t.name,
            "description": t.description,
            "default_policy": t.default_policy,
            "is_write": t.is_write,
        }
        for t in PLATFORM_TOOLS.values()
    ]


@router.get("/agents/list")
async def list_agents(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await ensure_tenant_builtin_agents_and_skills(db, current_user.tenant_id)
    rows = (
        await db.execute(
            select(AIAgentSpec)
            .where(AIAgentSpec.tenant_id == current_user.tenant_id)
            .order_by(AIAgentSpec.layer, AIAgentSpec.code)
        )
    ).scalars().all()
    return [r.to_dict() for r in rows]


@router.put("/agents/{agent_code}")
async def update_agent_spec(
    agent_code: str,
    req: AgentUpdateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    if not _is_skill_admin(current_user):
        raise HTTPException(status_code=403, detail="修改 Agent 配置需要管理员权限")
    await ensure_tenant_builtin_agents_and_skills(db, current_user.tenant_id)
    row = (
        await db.execute(
            select(AIAgentSpec).where(
                AIAgentSpec.tenant_id == current_user.tenant_id,
                AIAgentSpec.code == agent_code,
            )
        )
    ).scalars().first()
    if not row:
        raise HTTPException(status_code=404, detail="Agent 不存在")

    for attr in (
        "name",
        "route_alias",
        "system_prompt",
        "tools",
        "delegate_roles",
        "skills",
        "max_tool_calls",
        "timeout_seconds",
        "thinking_budget",
        "enabled",
    ):
        val = getattr(req, attr)
        if val is not None:
            setattr(row, attr, val)
    if req.surfaces is not None:
        row.surfaces = normalize_surfaces(req.surfaces, layer=row.layer)
    row.version = int(row.version or 1) + 1
    await db.commit()
    await db.refresh(row)
    return row.to_dict()


@router.post("/agents", status_code=status.HTTP_201_CREATED)
async def create_custom_agent_spec(
    req: AgentCreateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """新增自定义子 Agent（创建后可在主 Agent 的 delegate_roles 中勾选启用并行委派）"""
    if not _is_skill_admin(current_user):
        raise HTTPException(status_code=403, detail="新增自定义 Agent 需要管理员权限")
    await ensure_tenant_builtin_agents_and_skills(db, current_user.tenant_id)
    exists = (
        await db.execute(
            select(AIAgentSpec).where(
                AIAgentSpec.tenant_id == current_user.tenant_id,
                AIAgentSpec.code == req.code,
            )
        )
    ).scalars().first()
    if exists is not None:
        raise HTTPException(status_code=409, detail=f"Agent 编码 {req.code} 已存在")

    row = AIAgentSpec(
        tenant_id=current_user.tenant_id,
        code=req.code,
        name=req.name.strip(),
        layer=req.layer,
        route_alias=(req.route_alias or "").strip() or None,
        system_prompt=req.system_prompt,
        tools=req.tools,
        delegate_roles=req.delegate_roles,
        skills=req.skills,
        surfaces=normalize_surfaces(req.surfaces, layer=req.layer),
        max_tool_calls=req.max_tool_calls,
        timeout_seconds=req.timeout_seconds,
        thinking_budget=req.thinking_budget,
        enabled=req.enabled,
        version=1,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row.to_dict()


@router.delete("/agents/{agent_code}")
async def delete_custom_agent_spec(
    agent_code: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    if not _is_skill_admin(current_user):
        raise HTTPException(status_code=403, detail="删除 Agent 需要管理员权限")
    if agent_code == "main":
        raise HTTPException(status_code=400, detail="禁止删除主 Agent (main)")
    row = (
        await db.execute(
            select(AIAgentSpec).where(
                AIAgentSpec.tenant_id == current_user.tenant_id,
                AIAgentSpec.code == agent_code,
            )
        )
    ).scalars().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Agent 不存在")
    await db.delete(row)
    await db.commit()
    return {"deleted": True}


@router.get("/platform-settings")
async def get_platform_runtime_settings(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    row = (
        await db.execute(
            select(AIPlatformSetting).where(
                AIPlatformSetting.tenant_id == current_user.tenant_id,
                AIPlatformSetting.setting_key == "runtime",
            )
        )
    ).scalars().first()
    defaults = {
        "claude_platform_tools_mode": "main",
        "claude_config_isolation_enabled": True,
        "subagent_view_mode": "text",
    }
    if row and isinstance(row.setting_value, dict):
        defaults.update(row.setting_value)
    return defaults


@router.put("/platform-settings")
async def update_platform_runtime_settings(
    req: PlatformSettingsReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    if not _is_skill_admin(current_user):
        raise HTTPException(status_code=403, detail="修改平台运行时模式需要管理员权限")
    row = (
        await db.execute(
            select(AIPlatformSetting).where(
                AIPlatformSetting.tenant_id == current_user.tenant_id,
                AIPlatformSetting.setting_key == "runtime",
            )
        )
    ).scalars().first()
    if row is None:
        row = AIPlatformSetting(
            tenant_id=current_user.tenant_id,
            setting_key="runtime",
            setting_value={},
        )
        db.add(row)
    row.setting_value = req.model_dump()
    row.updated_by_id = current_user.id
    await db.commit()
    return row.setting_value


async def build_terminal_platform_bundle_for_user(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
) -> dict[str, list[dict[str, str]]]:
    """构建指定用户的 Web 终端 CLI（terminal 生效端）平台 Skill 与子 Agent 同步包"""
    term_skills = await list_effective_skills_for_user(
        db, tenant_id=tenant_id, user_id=user_id, surface="terminal"
    )
    all_eff_skills = await list_effective_skills_for_user(
        db, tenant_id=tenant_id, user_id=user_id
    )
    skill_map = {s.code: s for s in all_eff_skills}
    term_agents = await list_effective_agents_for_surface(
        db, tenant_id=tenant_id, surface="terminal", include_main=False
    )
    return {
        "platform_skills": [
            {"code": s.code, "body_md": render_skill_for_claude_plugin(s)} for s in term_skills
        ],
        "platform_agents": [
            {
                "code": a.code,
                "body_md": render_agent_for_claude_plugin(
                    a, [skill_map[c] for c in (a.skills or []) if c in skill_map]
                ),
            }
            for a in term_agents
        ],
    }


@router.post("/sync-terminal-hosts")
async def sync_platform_skills_and_agents_to_terminal_hosts(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """管理员一键将所有勾选了「Web 终端 CLI」的平台 Skill 与子 Agent 同步到全部在线宿主机的个人目录"""
    if not _is_skill_admin(current_user):
        raise HTTPException(status_code=403, detail="同步到宿主机需要管理员权限")

    from app.modules.ai_platform.host.hub import host_agent_hub
    from app.modules.ai_platform.models.host import AIServer, AIUserHostMapping

    servers = (
        await db.execute(
            select(AIServer).where(
                AIServer.tenant_id == current_user.tenant_id,
                AIServer.enabled.is_(True),
            )
        )
    ).scalars().all()

    synced_servers = 0
    synced_users = 0
    errors: list[str] = []

    for srv in servers:
        if not await host_agent_hub.is_online_async(srv.id):
            continue
        mappings = (
            await db.execute(
                select(AIUserHostMapping).where(
                    AIUserHostMapping.tenant_id == current_user.tenant_id,
                    AIUserHostMapping.server_id == srv.id,
                    AIUserHostMapping.status == "active",
                )
            )
        ).scalars().all()
        srv_ok = False
        for mp in mappings:
            try:
                bundle = await build_terminal_platform_bundle_for_user(
                    db, tenant_id=current_user.tenant_id, user_id=mp.user_id
                )
                await host_agent_hub.send_rpc(
                    srv.id,
                    "config.sync_user_platform",
                    {
                        "linux_username": mp.linux_username,
                        "platform_skills": bundle["platform_skills"],
                        "platform_agents": bundle["platform_agents"],
                    },
                    timeout=15.0,
                )
                synced_users += 1
                srv_ok = True
            except Exception as exc:
                errors.append(f"{srv.name}/{mp.linux_username}: {exc}")
        if srv_ok:
            synced_servers += 1

    return {
        "synced_servers": synced_servers,
        "synced_users": synced_users,
        "errors": errors[:10],
    }
