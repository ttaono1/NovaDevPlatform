"""
Skill 与 Agent 配置中心服务：
1. 出厂内置 10 个核心技能与 6 个分层 Agent 自动幂等初始化（Seeding）
2. 严格体积与安全校验（L1 索引单条 <=200B、总索引 <=2048B、正文 <=6KB、工具白名单校验）
3. 渐进式披露：L1 索引生成、`triggers`/`triggers_all` 自动预加载匹配、Claude Code `novadev:` 插件正文渲染（自动附 `mcp__novadev__*` 工具映射）
4. 在线编辑 append-only 版本快照与一键回滚
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai_platform.models.assistant import AIAgentSpec, AISkill, AISkillVersion
from app.modules.ai_platform.skills.builtin_skills import BUILTIN_AGENTS, BUILTIN_SKILLS

MAX_SKILL_L1_ENTRY_BYTES = 200
MAX_SKILL_L1_TOTAL_BYTES = 2048
MAX_SKILL_BODY_BYTES = 6144
VALID_SURFACES = ("assistant", "claude", "terminal")


def normalize_surfaces(
    surfaces: list[str] | None,
    *,
    default: list[str] | None = None,
    claude_enabled: bool | None = None,
    layer: str | None = None,
) -> list[str]:
    """规范化三端生效列表（保持稳定顺序：assistant / claude / terminal）"""
    if layer == "main":
        return ["assistant"]
    if surfaces is not None:
        picked = {str(x).strip().lower() for x in surfaces if str(x).strip()}
        res = [s for s in VALID_SURFACES if s in picked]
        return res
    base = list(default) if default is not None else ["assistant", "claude", "terminal"]
    if claude_enabled is False:
        base = [s for s in base if s != "claude"]
    elif claude_enabled is True and "claude" not in base:
        base.append("claude")
    return [s for s in VALID_SURFACES if s in base]


def validate_skill_payload(
    *,
    description: str,
    when_to_use: str,
    body_md: str,
    gated_tools: list[str],
    known_tool_names: set[str] | None = None,
) -> None:
    l1_bytes = len(f"{description} {when_to_use}".strip().encode("utf-8"))
    if l1_bytes > MAX_SKILL_L1_ENTRY_BYTES:
        raise ValueError(f"技能简介(description + when_to_use)超过 {MAX_SKILL_L1_ENTRY_BYTES} 字节上限(当前 {l1_bytes}B)")
    body_bytes = len((body_md or "").encode("utf-8"))
    if body_bytes > MAX_SKILL_BODY_BYTES:
        raise ValueError(f"技能正文超过 {MAX_SKILL_BODY_BYTES} 字节上限(当前 {body_bytes}B)")
    if known_tool_names is not None:
        unknown = [t for t in gated_tools if t not in known_tool_names]
        if unknown:
            raise ValueError(f"技能引用了未注册的平台工具: {', '.join(unknown)}")


async def ensure_tenant_builtin_agents_and_skills(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    """幂等写入租户的出厂内置 Agent 与 Skill（不覆盖管理员已在线修改过的版本）"""
    existing_agent_rows = (
        await db.execute(select(AIAgentSpec).where(AIAgentSpec.tenant_id == tenant_id))
    ).scalars().all()
    existing_agents = {a.code: a for a in existing_agent_rows}
    changed = False
    for item in BUILTIN_AGENTS:
        if item["code"] in existing_agents:
            # 对主助手做无损增量补齐（仅追加新增内置工具、子 Agent 与技能，不覆盖管理员自定义改动）
            if item["code"] == "main":
                main_spec = existing_agents["main"]
                cur_roles = list(main_spec.delegate_roles or [])
                cur_tools = list(main_spec.tools or [])
                cur_skills = list(main_spec.skills or [])
                mutated = False
                for r in item.get("delegate_roles") or []:
                    if r not in cur_roles:
                        cur_roles.append(r)
                        mutated = True
                for t in ("list_code_repos", "search_knowledge_rag"):
                    if t not in cur_tools:
                        cur_tools.append(t)
                        mutated = True
                for s in item.get("skills") or []:
                    if s not in cur_skills:
                        cur_skills.append(s)
                        mutated = True
                if mutated:
                    main_spec.delegate_roles = cur_roles
                    main_spec.tools = cur_tools
                    main_spec.skills = cur_skills
                    changed = True
            continue
        db.add(
            AIAgentSpec(
                tenant_id=tenant_id,
                code=item["code"],
                name=item["name"],
                layer=item["layer"],
                system_prompt=item["system_prompt"],
                tools=item["tools"],
                delegate_roles=item["delegate_roles"],
                skills=item["skills"],
                surfaces=["assistant"] if item["layer"] == "main" else ["assistant", "claude", "terminal"],
                max_tool_calls=item["max_tool_calls"],
                timeout_seconds=item["timeout_seconds"],
                thinking_budget=item["thinking_budget"],
                enabled=True,
                version=1,
            )
        )
        changed = True

    existing_skills = {
        s.code
        for s in (
            await db.execute(
                select(AISkill).where(AISkill.tenant_id == tenant_id, AISkill.scope == "system")
            )
        ).scalars().all()
    }
    for sk in BUILTIN_SKILLS:
        if sk["code"] in existing_skills:
            continue
        skill_id = uuid.uuid4()
        row = AISkill(
            id=skill_id,
            tenant_id=tenant_id,
            code=sk["code"],
            name=sk["name"],
            scope="system",
            description=sk["description"],
            when_to_use=sk["when_to_use"],
            priority=sk["priority"],
            claude_enabled=sk["claude_enabled"],
            surfaces=list(sk["surfaces"]) if sk.get("surfaces") else (["assistant", "claude", "terminal"] if sk["claude_enabled"] else ["assistant"]),
            triggers=sk["triggers"],
            triggers_all=sk["triggers_all"],
            gated_tools=sk["gated_tools"],
            body_md=sk["body_md"],
            active_version=1,
            is_builtin=True,
            enabled=True,
        )
        db.add(row)
        db.add(
            AISkillVersion(
                tenant_id=tenant_id,
                skill_id=skill_id,
                version=1,
                description=sk["description"],
                gated_tools=sk["gated_tools"],
                triggers=sk["triggers"],
                body_md=sk["body_md"],
                change_note="出厂内置初始化",
            )
        )
        changed = True

    if changed:
        await db.commit()


async def list_effective_skills_for_user(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    claude_only: bool = False,
    surface: str | None = None,
) -> list[AISkill]:
    """
    获取当前用户可见的生效技能集合（合并优先级：个人 Skill > 项目 Skill > 系统 Skill）。
    保证确定性排序以稳定 Prompt Cache 前缀。
    """
    await ensure_tenant_builtin_agents_and_skills(db, tenant_id)
    stmt = select(AISkill).where(AISkill.tenant_id == tenant_id, AISkill.enabled.is_(True))
    if claude_only:
        stmt = stmt.where(AISkill.claude_enabled.is_(True))
    rows = (await db.execute(stmt)).scalars().all()

    by_code: dict[str, AISkill] = {}
    scope_rank = {"system": 1, "project": 2, "personal": 3}
    for r in rows:
        if r.scope == "personal" and r.owner_id != user_id:
            continue
        if r.scope == "project" and (project_id is None or r.project_id != project_id):
            continue
        if surface:
            eff_surfaces = r.surfaces if isinstance(r.surfaces, list) else (
                ["assistant", "claude", "terminal"] if r.claude_enabled else ["assistant"]
            )
            if surface not in eff_surfaces:
                continue
        prev = by_code.get(r.code)
        if prev is None or scope_rank.get(r.scope, 0) >= scope_rank.get(prev.scope, 0):
            by_code[r.code] = r

    return sorted(by_code.values(), key=lambda s: s.code)


async def list_effective_agents_for_surface(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    surface: str,
    include_main: bool = False,
) -> list[AIAgentSpec]:
    """获取指定生效端（assistant | claude | terminal）下启用的平台 Agent 列表"""
    await ensure_tenant_builtin_agents_and_skills(db, tenant_id)
    rows = (
        await db.execute(
            select(AIAgentSpec)
            .where(AIAgentSpec.tenant_id == tenant_id, AIAgentSpec.enabled.is_(True))
            .order_by(AIAgentSpec.layer, AIAgentSpec.code)
        )
    ).scalars().all()
    out: list[AIAgentSpec] = []
    for r in rows:
        if not include_main and r.layer == "main":
            continue
        eff_surfaces = r.surfaces if isinstance(r.surfaces, list) else (
            ["assistant"] if r.layer == "main" else ["assistant", "claude", "terminal"]
        )
        if surface in eff_surfaces:
            out.append(r)
    return out


def render_l1_skill_index(skills: list[AISkill]) -> str:
    """
    生成注入 main Agent System Prompt 的 L1 轻量技能索引（硬预算 <= 2048B）。
    若超预算，按 priority 升序将低优先级条目降级为纯名称。
    """
    if not skills:
        return ""
    entries = {
        s.code: f"- `{s.code}`: {s.description}" + (f"（{s.when_to_use}）" if s.when_to_use else "")
        for s in skills
    }
    low_to_high = sorted(skills, key=lambda s: s.priority)
    for s in low_to_high:
        block = "## 可用技能（调用 `load_skill` 按需加载详细规程并解锁对应工具）\n" + "\n".join(
            entries[k.code] for k in skills
        )
        if len(block.encode("utf-8")) <= MAX_SKILL_L1_TOTAL_BYTES:
            return block
        entries[s.code] = f"- `{s.code}`"

    return "## 可用技能\n" + "\n".join(entries[k.code] for k in skills)


def match_preloaded_skills(skills: list[AISkill], user_text: str) -> list[AISkill]:
    """根据用户提问匹配 frontmatter `triggers` / `triggers_all` 自动预加载技能（按 priority 降序）"""
    low_text = (user_text or "").lower()
    matched: list[AISkill] = []
    for sk in skills:
        hit_any = any(str(kw).lower() in low_text for kw in (sk.triggers or []) if kw)
        hit_all = bool(sk.triggers_all) and all(str(kw).lower() in low_text for kw in sk.triggers_all if kw)
        if hit_any or hit_all:
            matched.append(sk)
    matched.sort(key=lambda s: s.priority, reverse=True)
    return matched[:3]


def render_skill_for_claude_plugin(skill: AISkill) -> str:
    """将平台技能渲染为下发至 Host Agent `--plugin-dir` 或 `~/.claude/skills` 的 `SKILL.md`（自动附 `mcp__novadev__*` 工具映射）"""
    lines = [
        "---",
        f"name: {skill.code}",
        f"description: {skill.description}",
        "---",
        "",
        skill.body_md.strip(),
    ]
    if skill.gated_tools:
        lines.append("\n## 关联平台 MCP 工具映射")
        for tname in skill.gated_tools:
            lines.append(f"- `{tname}` → 请调用 `mcp__novadev__{tname}`")
    return "\n".join(lines) + "\n"


def render_agent_for_claude_plugin(
    agent: AIAgentSpec,
    bound_skills: list[AISkill] | None = None,
) -> str:
    """将平台子 Agent 渲染为 Claude Code 原生 `agents/<code>.md` 规范文件"""
    desc = (agent.name or agent.code).replace("\n", " ").strip()
    if agent.tools:
        desc = f"{desc}（平台专员，可用工具 {len(agent.tools)} 个）"
    lines = [
        "---",
        f"name: {agent.code}",
        f"description: {desc}",
    ]
    if agent.route_alias:
        lines.append(f"model: {agent.route_alias}")
    lines.extend(["---", "", (agent.system_prompt or "").strip()])

    mcp_tools = sorted(set(agent.tools or []))
    for sk in bound_skills or []:
        mcp_tools = sorted(set(mcp_tools) | set(sk.gated_tools or []))
    if mcp_tools:
        lines.append("\n## 可调用的 NovaDev 平台 MCP 工具")
        for tname in mcp_tools:
            lines.append(f"- `mcp__novadev__{tname}`")

    if bound_skills:
        lines.append("\n## 预绑定专项技能作业规程")
        for sk in bound_skills:
            if sk.body_md:
                lines.append(f"\n### {sk.name} (`{sk.code}`)\n{sk.body_md.strip()}")

    return "\n".join(lines).strip() + "\n"


async def rollback_skill_to_version(
    db: AsyncSession,
    *,
    skill: AISkill,
    target_version: int,
    operator_id: uuid.UUID,
) -> AISkill:
    ver_row = (
        await db.execute(
            select(AISkillVersion).where(
                AISkillVersion.skill_id == skill.id,
                AISkillVersion.version == target_version,
            )
        )
    ).scalars().first()
    if ver_row is None:
        raise ValueError(f"目标历史版本 v{target_version} 不存在")

    latest_ver = (
        await db.execute(
            select(AISkillVersion.version)
            .where(AISkillVersion.skill_id == skill.id)
            .order_by(desc(AISkillVersion.version))
            .limit(1)
        )
    ).scalar_one()
    new_ver = int(latest_ver) + 1

    skill.description = ver_row.description
    skill.gated_tools = ver_row.gated_tools
    skill.triggers = ver_row.triggers
    skill.body_md = ver_row.body_md
    skill.active_version = new_ver

    db.add(
        AISkillVersion(
            tenant_id=skill.tenant_id,
            skill_id=skill.id,
            version=new_ver,
            description=ver_row.description,
            gated_tools=ver_row.gated_tools,
            triggers=ver_row.triggers,
            body_md=ver_row.body_md,
            editor_id=operator_id,
            change_note=f"从 v{target_version} 一键回滚",
        )
    )
    await db.commit()
    await db.refresh(skill)
    return skill
