"""
每会话独立 `CLAUDE_CONFIG_DIR` 装配、四源 Skill 扫描与安全转挂模块

对齐 V3 方案 §4.1、§5.3、§6.1：
1. 每会话独立目录 `/var/lib/novadev-agent-claude/<user>/<config_session_id>/` (0700)，
   与 `/clear` 后的 `current_cli_session_id` 解耦，防空闲回收丢上下文。
2. 首次 resume 自动检查并迁移 transcript（上限 512MB）。
3. 扫描用户个人（`~/.claude`）、团队共享（`/opt/claude-code-config`）、项目目录（`<work_dir>/.claude`）三类本地条目，
   其中项目级 `.claude/{skills,agents,commands}` 剥离 `allowed-tools` 后安全转挂为 `project:` 插件，
   显式屏蔽项目级 `hooks`/`permissions`/`.mcp.json`。
4. 平台下发的技能生成 `novadev:` 插件目录，经 `--plugin-dir` 挂载。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any

from host_agent.user_provision import lookup_user

MAX_TRANSCRIPT_MIGRATE_BYTES = 512 * 1024 * 1024  # 512MB
ALLOWED_TOOLS_LINE_RE = re.compile(r"(?im)^\s*allowed-tools\s*:.*$")


def _chown_recursive(path: Path, uid: int, gid: int) -> None:
    if os.geteuid() != 0:
        return
    try:
        os.lchown(path, uid, gid)
    except OSError:
        pass
    if path.is_dir() and not path.is_symlink():
        for root, dirs, files in os.walk(path):
            for name in dirs + files:
                try:
                    os.lchown(os.path.join(root, name), uid, gid)
                except OSError:
                    pass


def _scan_dir_items(base: Path, source_kind: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not base.exists() or not base.is_dir():
        return items
    for category in ("skills", "agents", "commands"):
        sub = base / category
        if not sub.is_dir():
            continue
        for entry in sorted(sub.iterdir()):
            if entry.name.startswith("."):
                continue
            # 跳过由平台自动同步到 ~/.claude/ 供终端使用的 novadev-/testops- 托管条目，避免在会话台重复展示
            if source_kind == "personal" and entry.name.startswith(("novadev-", "testops-")):
                continue
            items.append(
                {
                    "source": source_kind,
                    "category": category,
                    "name": entry.stem if entry.is_file() else entry.name,
                    "path": str(entry),
                    "is_dir": entry.is_dir(),
                }
            )
    return items


def scan_config_catalog(
    *,
    linux_username: str,
    team_config_dir: str,
    work_dir: str | None = None,
) -> dict[str, Any]:
    """响应 `config.catalog` RPC：扫描个人/团队/项目三源条目并检测被屏蔽的项目危险配置与越界软链"""
    pw = lookup_user(linux_username)
    home = Path(pw.pw_dir)
    items: list[dict[str, Any]] = []
    items.extend(_scan_dir_items(home / ".claude", "personal"))
    items.extend(_scan_dir_items(Path(team_config_dir), "team"))

    stripped_project_items: list[str] = []
    load_failures: list[str] = []
    subdir_claude_md_count = 0
    if work_dir:
        real_home = Path(os.path.realpath(pw.pw_dir))
        wd = Path(os.path.realpath(work_dir))
        # 当 work_dir 本身就是个人主目录时，wd/.claude 等价于 ~/.claude，不可重复当作「项目」配置扫描
        if wd.is_relative_to(real_home) and wd != real_home:
            proj_claude = wd / ".claude"
            if proj_claude.is_dir():
                for category in ("skills", "agents", "commands"):
                    sub = proj_claude / category
                    if not sub.is_dir():
                        continue
                    for entry in sorted(sub.iterdir()):
                        if entry.name.startswith("."):
                            continue
                        if entry.name.startswith(("novadev-", "testops-")):
                            continue
                        try:
                            real_entry = Path(os.path.realpath(entry))
                            if not real_entry.is_relative_to(wd):
                                load_failures.append(f".claude/{category}/{entry.name}: symlink escapes workdir")
                                continue
                        except OSError:
                            load_failures.append(f".claude/{category}/{entry.name}: unreadable")
                            continue
                        items.append(
                            {
                                "source": "project",
                                "category": category,
                                "name": entry.stem if entry.is_file() else entry.name,
                                "path": str(entry),
                                "is_dir": entry.is_dir(),
                            }
                        )
            for danger in ("settings.json", "settings.local.json", "hooks"):
                if (proj_claude / danger).exists():
                    stripped_project_items.append(f".claude/{danger}")
            if (wd / ".mcp.json").exists():
                stripped_project_items.append(".mcp.json")
            # 轻扫二级以内子目录中的 CLAUDE.md
            try:
                for child in wd.iterdir():
                    if child.is_dir() and not child.name.startswith(".") and (child / "CLAUDE.md").is_file():
                        subdir_claude_md_count += 1
            except OSError:
                pass

    return {
        "items": items,
        "stripped_project_warnings": stripped_project_items,
        "load_failures": load_failures,
        "subdir_claude_md_count": subdir_claude_md_count,
    }


def _strip_allowed_tools_from_md(content: str) -> str:
    return ALLOWED_TOOLS_LINE_RE.sub("", content)


def assemble_session_config_dir(
    *,
    config_root: str,
    linux_username: str,
    config_session_id: str,
    work_dir: str,
    team_config_dir: str,
    selected_items: list[dict[str, Any]] | None = None,
    platform_skills: list[dict[str, Any]] | None = None,
    platform_agents: list[dict[str, Any]] | None = None,
    project_config_mode: str = "off",
    anthropic_base_url: str = "",
    anthropic_auth_token: str = "",
) -> dict[str, Any]:
    """
    装配会话独立 `CLAUDE_CONFIG_DIR` 与 `--plugin-dir` 列表，返回：
    `{config_dir, plugin_dirs, config_hash, project_report}`
    """
    pw = lookup_user(linux_username)
    user_home = Path(os.path.realpath(pw.pw_dir))
    base_claude = user_home / ".claude"
    if not config_session_id or "/" in config_session_id or "\\" in config_session_id or ".." in config_session_id:
        raise ValueError(f"非法的 config_session_id: {config_session_id}")
    sess_dir = Path(config_root) / linux_username / config_session_id
    sess_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(sess_dir, 0o700)

    # 1. settings.json (0600)：合并用户个人基线 env + 平台下发会话网关凭据（严防软链提权读宿主机文件）
    base_settings: dict[str, Any] = {}
    base_settings_path = base_claude / "settings.json"
    if base_settings_path.exists() and not base_settings_path.is_symlink():
        if Path(os.path.realpath(base_settings_path)).is_relative_to(user_home):
            try:
                base_settings = json.loads(base_settings_path.read_text(encoding="utf-8"))
            except Exception:
                base_settings = {}

    env_map = dict(base_settings.get("env") or {})
    if anthropic_base_url:
        env_map["ANTHROPIC_BASE_URL"] = anthropic_base_url
    if anthropic_auth_token:
        env_map["ANTHROPIC_AUTH_TOKEN"] = anthropic_auth_token
    env_map["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    env_map["CLAUDE_CODE_INLINE_TOOLS"] = "false"
    sess_settings = {
        **base_settings,
        "env": env_map,
    }
    settings_file = sess_dir / "settings.json"
    settings_file.write_text(json.dumps(sess_settings, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(settings_file, 0o600)

    # 2. .claude.json (0600)：最小 onboarding，隔绝全局 MCP
    claude_json = sess_dir / ".claude.json"
    claude_json.write_text(json.dumps({"hasCompletedOnboarding": True}, indent=2), encoding="utf-8")
    os.chmod(claude_json, 0o600)

    # 3. 软链个人基线文件（CLAUDE.md / .credentials.json）
    for fname in ("CLAUDE.md", ".credentials.json"):
        src = base_claude / fname
        dst = sess_dir / fname
        if src.exists() and not src.is_symlink() and not dst.exists():
            if Path(os.path.realpath(src)).is_relative_to(user_home):
                try:
                    dst.symlink_to(src)
                except OSError:
                    pass

    # 4. 首次 resume 迁移个人 projects/ transcript（上限 512MB）
    proj_dir = sess_dir / "projects"
    proj_dir.mkdir(exist_ok=True)
    src_projects = base_claude / "projects"
    if src_projects.is_dir() and not src_projects.is_symlink() and not any(proj_dir.iterdir()):
        if Path(os.path.realpath(src_projects)).is_relative_to(user_home):
            total = 0
            for r, _, files in os.walk(src_projects, followlinks=False):
                for fn in files:
                    fpath = os.path.join(r, fn)
                    if os.path.islink(fpath):
                        continue
                    try:
                        total += os.path.getsize(fpath)
                    except OSError:
                        pass
            if total <= MAX_TRANSCRIPT_MIGRATE_BYTES:
                try:
                    shutil.copytree(src_projects, proj_dir, symlinks=False, ignore_dangling_symlinks=True, dirs_exist_ok=True)
                except OSError:
                    pass

    # 5. 逐条软链选中的个人或团队 skills/agents/commands
    for cat in ("skills", "agents", "commands"):
        cat_dir = sess_dir / cat
        if cat_dir.exists():
            shutil.rmtree(cat_dir)
        cat_dir.mkdir(exist_ok=True)

    hasher = hashlib.sha256()
    for item in selected_items or []:
        src_kind = item.get("source")
        cat = item.get("category")
        name = str(item.get("name") or "")
        if cat not in ("skills", "agents", "commands") or not name:
            continue
        if "/" in name or "\\" in name or ".." in name:
            continue
        root = base_claude if src_kind == "personal" else Path(team_config_dir)
        real_root = Path(os.path.realpath(root))
        candidate_dir = root / cat / name
        candidate_md = root / cat / f"{name}.md"
        src = candidate_dir if candidate_dir.exists() else (candidate_md if candidate_md.exists() else None)
        if src is not None and Path(os.path.realpath(src)).is_relative_to(real_root):
            dst = sess_dir / cat / src.name
            try:
                dst.symlink_to(src)
                hasher.update(f"{src_kind}:{cat}:{name}".encode("utf-8"))
            except OSError:
                pass

    plugin_dirs: list[str] = []

    # 6. 平台技能与平台子 Agent -> novadev: 插件目录
    if platform_skills or platform_agents:
        plat_plugin = sess_dir / "_plugin_novadev"
        if plat_plugin.exists():
            shutil.rmtree(plat_plugin)
        (plat_plugin / ".claude-plugin").mkdir(parents=True, exist_ok=True)
        (plat_plugin / ".claude-plugin" / "plugin.json").write_text(
            json.dumps({"name": "novadev", "version": "1.0.0", "description": "NovaDev Platform Skills & Agents"}),
            encoding="utf-8",
        )
        if platform_skills:
            skills_root = plat_plugin / "skills"
            for sk in platform_skills:
                code = str(sk.get("code") or "").strip()
                body = str(sk.get("body_md") or "")
                if not code or "/" in code or "\\" in code or ".." in code:
                    continue
                sk_dir = skills_root / code
                sk_dir.mkdir(parents=True, exist_ok=True)
                (sk_dir / "SKILL.md").write_text(body, encoding="utf-8")
                hasher.update(f"plat_sk:{code}:{hashlib.md5(body.encode('utf-8')).hexdigest()}".encode("utf-8"))
        if platform_agents:
            agents_root = plat_plugin / "agents"
            agents_root.mkdir(parents=True, exist_ok=True)
            for ag in platform_agents:
                code = str(ag.get("code") or "").strip()
                body = str(ag.get("body_md") or "")
                if not code or "/" in code or "\\" in code or ".." in code:
                    continue
                (agents_root / f"{code}.md").write_text(body, encoding="utf-8")
                hasher.update(f"plat_ag:{code}:{hashlib.md5(body.encode('utf-8')).hexdigest()}".encode("utf-8"))
        plugin_dirs.append(str(plat_plugin))

    # 7. 项目级配置安全转挂（剥离 allowed-tools，屏蔽 hooks/permissions/.mcp.json）
    project_report: dict[str, Any] = {"mode": project_config_mode, "loaded": [], "stripped": []}
    if project_config_mode == "default" and work_dir:
        wd = Path(os.path.realpath(work_dir))
        proj_claude = wd / ".claude"
        if proj_claude.is_dir():
            for danger in ("settings.json", "settings.local.json", "hooks"):
                if (proj_claude / danger).exists():
                    project_report["stripped"].append(f".claude/{danger}")
            if (wd / ".mcp.json").exists():
                project_report["stripped"].append(".mcp.json")

            proj_plugin = sess_dir / "_plugin_project"
            if proj_plugin.exists():
                shutil.rmtree(proj_plugin)
            has_proj_items = False
            for cat in ("skills", "agents", "commands"):
                src_cat = proj_claude / cat
                if not src_cat.is_dir():
                    continue
                for entry in sorted(src_cat.iterdir()):
                    if entry.is_file() and entry.suffix == ".md":
                        dst_cat = proj_plugin / cat
                        dst_cat.mkdir(parents=True, exist_ok=True)
                        clean_txt = _strip_allowed_tools_from_md(entry.read_text(encoding="utf-8", errors="replace"))
                        (dst_cat / entry.name).write_text(clean_txt, encoding="utf-8")
                        project_report["loaded"].append(f"{cat}/{entry.name}")
                        hasher.update(f"proj:{cat}/{entry.name}:{len(clean_txt)}".encode("utf-8"))
                        has_proj_items = True
                    elif entry.is_dir() and (entry / "SKILL.md").is_file():
                        dst_sk = proj_plugin / cat / entry.name
                        dst_sk.mkdir(parents=True, exist_ok=True)
                        clean_txt = _strip_allowed_tools_from_md(
                            (entry / "SKILL.md").read_text(encoding="utf-8", errors="replace")
                        )
                        (dst_sk / "SKILL.md").write_text(clean_txt, encoding="utf-8")
                        project_report["loaded"].append(f"{cat}/{entry.name}")
                        hasher.update(f"proj:{cat}/{entry.name}:{len(clean_txt)}".encode("utf-8"))
                        has_proj_items = True
            if has_proj_items:
                (proj_plugin / ".claude-plugin").mkdir(parents=True, exist_ok=True)
                (proj_plugin / ".claude-plugin" / "plugin.json").write_text(
                    json.dumps({"name": "project", "version": "1.0.0", "description": "Sanitized Project Config"}),
                    encoding="utf-8",
                )
                plugin_dirs.append(str(proj_plugin))

    _chown_recursive(sess_dir, pw.pw_uid, pw.pw_gid)
    return {
        "config_dir": str(sess_dir),
        "plugin_dirs": plugin_dirs,
        "config_hash": hasher.hexdigest()[:16],
        "project_report": project_report,
    }


def sync_user_platform_configs(
    *,
    linux_username: str,
    platform_skills: list[dict[str, Any]] | None = None,
    platform_agents: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    将勾选了「Web 终端 CLI」的平台 Skill 与子 Agent 增量同步至个人 `~/.claude/` 目录：
    - 统一加 `novadev-` 托管前缀，并通过 `.novadev_managed.json` 记录托管清单（兼容清理旧 `.testops_managed.json`）
    - 仅清理清单内已移除的托管条目，绝不修改或删除用户自己创建的任何技能/Agent
    """
    pw = lookup_user(linux_username)
    user_home = Path(os.path.realpath(pw.pw_dir))
    claude_dir = user_home / ".claude"
    skills_dir = claude_dir / "skills"
    agents_dir = claude_dir / "agents"
    skills_dir.mkdir(parents=True, exist_ok=True)
    agents_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = claude_dir / ".novadev_managed.json"
    legacy_manifest_path = claude_dir / ".testops_managed.json"
    prev_skills: set[str] = set()
    prev_agents: set[str] = set()
    for mp in (manifest_path, legacy_manifest_path):
        if mp.is_file() and not mp.is_symlink():
            try:
                old = json.loads(mp.read_text(encoding="utf-8"))
                prev_skills |= set(old.get("skills") or [])
                prev_agents |= set(old.get("agents") or [])
            except Exception:
                pass

    next_skills: set[str] = set()
    for sk in platform_skills or []:
        code = str(sk.get("code") or "").strip()
        body = str(sk.get("body_md") or "")
        if not code or "/" in code or "\\" in code or ".." in code:
            continue
        managed_name = f"novadev-{code}"
        sk_dir = skills_dir / managed_name
        sk_dir.mkdir(parents=True, exist_ok=True)
        (sk_dir / "SKILL.md").write_text(body, encoding="utf-8")
        _chown_recursive(sk_dir, pw.pw_uid, pw.pw_gid)
        next_skills.add(managed_name)

    for stale in prev_skills - next_skills:
        if stale.startswith(("novadev-", "testops-")) and "/" not in stale and ".." not in stale:
            target = skills_dir / stale
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)

    next_agents: set[str] = set()
    for ag in platform_agents or []:
        code = str(ag.get("code") or "").strip()
        body = str(ag.get("body_md") or "")
        if not code or "/" in code or "\\" in code or ".." in code:
            continue
        managed_file = f"novadev-{code}.md"
        dst = agents_dir / managed_file
        dst.write_text(body, encoding="utf-8")
        if os.geteuid() == 0:
            try:
                os.lchown(dst, pw.pw_uid, pw.pw_gid)
            except OSError:
                pass
        next_agents.add(managed_file)

    for stale in prev_agents - next_agents:
        if stale.startswith(("novadev-", "testops-")) and stale.endswith(".md") and "/" not in stale and ".." not in stale:
            target = agents_dir / stale
            if target.is_file():
                try:
                    target.unlink()
                except OSError:
                    pass

    if legacy_manifest_path.is_file() and not legacy_manifest_path.is_symlink():
        try:
            legacy_manifest_path.unlink()
        except OSError:
            pass

    manifest_path.write_text(
        json.dumps({"skills": sorted(next_skills), "agents": sorted(next_agents)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if os.geteuid() == 0:
        for p in (skills_dir, agents_dir, manifest_path):
            try:
                os.lchown(p, pw.pw_uid, pw.pw_gid)
            except OSError:
                pass

    return {"skills_synced": len(next_skills), "agents_synced": len(next_agents)}


def cleanup_session_config_dir(config_root: str, linux_username: str, config_session_id: str) -> bool:
    target = Path(config_root) / linux_username / config_session_id
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
        return True
    return False
