"""
Linux 个人隔离账号一键开通与验证模块（`user.create` / `user.verify`）

核心职责（对齐 V3 方案 §4.1）：
1. 创建 Linux 操作系统用户（`/archive/home/<user>`，权限严格 `0700`）
2. 仅通过 stdin 管道喂 `chpasswd`，绝不将初始密码写入命令行参数或日志
3. 预置 `~/.claude/settings.json`（固定 `ANTHROPIC_BASE_URL` 指向统一网关 `/gw`、用户 `tpgw_` Key、
   `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`）与 `~/.claude.json` 挂载 `novadev` HTTP MCP（用户 `wtx_` 令牌）
   -> 用户在 Web 终端敲 `claude` 即可直接开启对话并读取平台数据！
"""

from __future__ import annotations

import asyncio
import json
import os
import pwd
import re
import shutil
from pathlib import Path
from typing import Any

LINUX_USER_RE = re.compile(r"^[a-z_][a-z0-9_\-]{1,30}$")


def lookup_user(linux_username: str) -> pwd.struct_passwd:
    if not LINUX_USER_RE.match(linux_username) or linux_username == "root":
        raise PermissionError(f"非法 Linux 用户名: {linux_username}")
    return pwd.getpwnam(linux_username)


def get_user_extra_groups(linux_username: str, primary_gid: int) -> list[int]:
    try:
        import grp

        return [g.gr_gid for g in grp.getgrall() if linux_username in g.gr_mem and g.gr_gid != primary_gid]
    except Exception:
        return []


async def run_setuid_fileop(linux_username: str, payload: dict[str, Any], timeout: float = 60.0) -> dict[str, Any]:
    """通过 Python 3.10+ 原生 `user=/group=/extra_groups=` 启动独立 `fileop_helper` 子进程执行文件/Git 操作"""
    pw = lookup_user(linux_username)
    extra_gids = get_user_extra_groups(linux_username, pw.pw_gid)
    helper_mod = "host_agent.fileop_helper"

    env = {
        "USER": pw.pw_name,
        "LOGNAME": pw.pw_name,
        "HOME": pw.pw_dir,
        "SHELL": pw.pw_shell or "/bin/bash",
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "PYTHONPATH": str(Path(__file__).resolve().parent.parent),
    }

    kwargs: dict[str, Any] = {
        "stdin": asyncio.subprocess.PIPE,
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.PIPE,
        "env": env,
        "start_new_session": True,
    }
    if os.geteuid() == 0:
        kwargs["user"] = pw.pw_uid
        kwargs["group"] = pw.pw_gid
        kwargs["extra_groups"] = extra_gids

    proc = await asyncio.create_subprocess_exec(
        os.environ.get("NOVADEV_PYTHON_BIN") or os.environ.get("TESTOPS_PYTHON_BIN") or shutil.which("python3") or "/usr/bin/python3",
        "-m",
        helper_mod,
        **kwargs,
    )
    in_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(in_bytes), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise RuntimeError("文件/Git 操作子进程超时")

    raw_out = stdout.decode("utf-8", errors="replace").strip()
    if not raw_out:
        raise RuntimeError(f"fileop_helper 异常退出: {stderr.decode('utf-8', errors='replace')[:400]}")
    res = json.loads(raw_out)
    if not res.get("ok"):
        raise RuntimeError(res.get("error") or "fileop_helper 执行失败")
    return res.get("data") or {}


async def provision_linux_user(payload: dict[str, Any]) -> dict[str, Any]:
    """执行 `user.create` RPC：建 Linux 账号、设 0700 目录并写入即用 Claude/MCP 配置"""
    linux_username = str(payload.get("linux_username") or "").strip()
    if not LINUX_USER_RE.match(linux_username) or linux_username == "root":
        raise ValueError("非法 Linux 用户名")

    home_dir = str(payload.get("home_dir") or f"/archive/home/{linux_username}").rstrip("/")
    password = str(payload.get("password") or "")
    anthropic_base_url = str(payload.get("anthropic_base_url") or "").strip()
    anthropic_auth_token = str(payload.get("anthropic_auth_token") or "").strip()
    default_model = str(payload.get("default_model") or "").strip()
    mcp_url = str(payload.get("mcp_url") or "").strip()
    mcp_token = str(payload.get("mcp_token") or "").strip()

    Path(os.path.dirname(home_dir)).mkdir(parents=True, exist_ok=True)

    user_existed = False
    try:
        pw = pwd.getpwnam(linux_username)
        user_existed = True
    except KeyError:
        pw = None

    if not user_existed:
        proc = await asyncio.create_subprocess_exec(
            "useradd",
            "-M",
            "-d",
            home_dir,
            "-s",
            "/bin/bash",
            linux_username,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"useradd 失败: {stderr.decode('utf-8', errors='replace').strip()}")
        pw = pwd.getpwnam(linux_username)

    if password and os.geteuid() == 0:
        chp = await asyncio.create_subprocess_exec(
            "chpasswd",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await chp.communicate(f"{linux_username}:{password}\n".encode("utf-8"))

    assert pw is not None
    home_path = Path(pw.pw_dir)
    workspace_path = home_path / "workspace"
    claude_dir = home_path / ".claude"
    novadev_root = home_path / ".novadev"
    legacy_root = home_path / ".testops"
    if legacy_root.is_dir() and not novadev_root.exists():
        try:
            legacy_root.rename(novadev_root)
        except OSError:
            pass
    attach_dir = novadev_root / "attachments"

    for d in (home_path, workspace_path, claude_dir, novadev_root, attach_dir):
        d.mkdir(parents=True, exist_ok=True)
        if os.geteuid() == 0:
            os.chown(d, pw.pw_uid, pw.pw_gid)

    os.chmod(home_path, 0o700)
    os.chmod(claude_dir, 0o700)

    # 仅写入干净的基础 shell 配置（避免桌面版 Linux 的 /etc/skel 复制 Desktop/Music/WPS/壁纸软链）
    bashrc_path = home_path / ".bashrc"
    if not bashrc_path.exists():
        bashrc_path.write_text(
            'export PATH="/usr/local/bin:/usr/bin:/bin:$PATH"\n'
            'export PS1="\\[\\033[01;32m\\]\\u@\\h\\[\\033[00m\\]:\\[\\033[01;34m\\]\\w\\[\\033[00m\\]\\$ "\n'
            'alias ll="ls -alF"\n',
            encoding="utf-8",
        )
        if os.geteuid() == 0:
            os.chown(bashrc_path, pw.pw_uid, pw.pw_gid)
    profile_path = home_path / ".profile"
    if not profile_path.exists():
        profile_path.write_text('[ -f "$HOME/.bashrc" ] && . "$HOME/.bashrc"\n', encoding="utf-8")
        if os.geteuid() == 0:
            os.chown(profile_path, pw.pw_uid, pw.pw_gid)

    # 写入用户基线 ~/.claude/settings.json（终端敲 `claude` 即自动连统一网关）
    settings_path = claude_dir / "settings.json"
    existing_cfg: dict[str, Any] = {}
    if settings_path.exists():
        try:
            existing_cfg = json.loads(settings_path.read_text(encoding="utf-8"))
        except Exception:
            existing_cfg = {}

    env_map = dict(existing_cfg.get("env") or {})
    if anthropic_base_url:
        env_map["ANTHROPIC_BASE_URL"] = anthropic_base_url
    if anthropic_auth_token:
        env_map["ANTHROPIC_AUTH_TOKEN"] = anthropic_auth_token
    env_map.pop("ANTHROPIC_API_KEY", None)
    if default_model:
        env_map["ANTHROPIC_MODEL"] = default_model
        # 同步覆盖内置 opus/sonnet/haiku 别名，防止内部子任务请求不存在的原生 Claude 模型名
        env_map["ANTHROPIC_DEFAULT_OPUS_MODEL"] = default_model
        env_map["ANTHROPIC_DEFAULT_SONNET_MODEL"] = default_model
        env_map["ANTHROPIC_DEFAULT_HAIKU_MODEL"] = default_model
    else:
        env_map.setdefault("ANTHROPIC_MODEL", "default")
    env_map.setdefault("CLAUDE_CODE_DISABLE_AUTO_MEMORY", "1")
    env_map.setdefault("CLAUDE_CODE_INLINE_TOOLS", "false")
    env_map["DISABLE_AUTOUPDATER"] = "1"
    existing_cfg["env"] = env_map
    if existing_cfg.get("model") == "default":
        existing_cfg.pop("model", None)
    if isinstance(payload.get("available_models"), list):
        avail = [str(x).strip() for x in payload["available_models"] if str(x).strip()]
        if avail:
            existing_cfg["availableModels"] = list(dict.fromkeys(avail))
        else:
            existing_cfg.pop("availableModels", None)
    if isinstance(payload.get("permissions"), dict):
        perms = payload["permissions"]
        existing_cfg["permissions"] = {
            "allow": [str(x).strip() for x in (perms.get("allow") or []) if str(x).strip()],
            "deny": [str(x).strip() for x in (perms.get("deny") or []) if str(x).strip()],
        }

    # 写入 Claude Code 原生 statusLine 脚本：常驻展示当前模型名、上下文使用率、真实会话累计 Token 与配额已用/限额
    statusline_path = claude_dir / "statusline.py"
    statusline_code = '''#!/usr/bin/env python3
import json, os, sys, time, urllib.parse, urllib.request
from pathlib import Path

def fmt_k(n):
    n = int(n or 0)
    if n >= 1_000_000:
        return f"{n/1_000_000:.2f}M"
    return f"{n/1000:.1f}k" if n >= 1000 else str(n)

def fmt_usd(v):
    v = float(v or 0.0)
    if v == 0:
        return "$0"
    if v < 0.01:
        return f"${v:.4f}"
    if v < 10:
        return f"${v:.2f}"
    return f"${v:.1f}"

def fmt_lim(v):
    v = float(v or 0.0)
    if v <= 0:
        return "不限"
    if abs(v - round(v)) < 1e-6:
        return f"${int(round(v))}"
    return f"${v:.2f}"

def load_transcript_totals(transcript_path, cache_file):
    if not transcript_path or not os.path.isfile(transcript_path):
        return 0, 0
    try:
        st = os.stat(transcript_path)
        sig = f"{transcript_path}|{st.st_size}|{st.st_mtime_ns}"
    except OSError:
        return 0, 0
    try:
        if cache_file.is_file():
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if cached.get("sig") == sig:
                return int(cached.get("tot_in") or 0), int(cached.get("tot_out") or 0)
    except Exception:
        pass
    seen = {}
    try:
        with open(transcript_path, "r", encoding="utf-8", errors="replace") as f:
            for idx, line in enumerate(f):
                if '"usage"' not in line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if obj.get("type") != "assistant":
                    continue
                msg = obj.get("message") or {}
                usage = msg.get("usage")
                if not isinstance(usage, dict):
                    continue
                key = str(msg.get("id") or obj.get("requestId") or f"line:{idx}")
                in_t = (
                    int(usage.get("input_tokens") or 0)
                    + int(usage.get("cache_read_input_tokens") or 0)
                    + int(usage.get("cache_creation_input_tokens") or 0)
                )
                out_t = int(usage.get("output_tokens") or 0)
                prev = seen.get(key)
                if prev is None or (in_t + out_t) >= (prev[0] + prev[1]):
                    seen[key] = (in_t, out_t)
    except Exception:
        return 0, 0
    tot_in = sum(v[0] for v in seen.values())
    tot_out = sum(v[1] for v in seen.values())
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps({"sig": sig, "tot_in": tot_in, "tot_out": tot_out}), encoding="utf-8")
        os.chmod(cache_file, 0o600)
    except Exception:
        pass
    return tot_in, tot_out

def load_quota(model_id, novadev_dir):
    settings_path = Path.home() / ".claude" / "settings.json"
    if not settings_path.is_file():
        return None
    try:
        cfg = json.loads(settings_path.read_text(encoding="utf-8"))
        env = cfg.get("env") or {}
        base = str(env.get("ANTHROPIC_BASE_URL") or "").strip().rstrip("/")
        token = str(env.get("ANTHROPIC_AUTH_TOKEN") or "").strip()
    except Exception:
        return None
    if not base or not token:
        return None
    cache_file = novadev_dir / "quota_cache.json"
    now = time.time()
    cached = None
    try:
        if cache_file.is_file():
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if cached.get("model") == model_id and (now - float(cached.get("ts") or 0)) < 15.0:
                return cached.get("data")
    except Exception:
        cached = None
    url = f"{base}/v1/quota"
    if model_id and model_id != "unknown":
        url += f"?model={urllib.parse.quote(model_id)}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps({"ts": now, "model": model_id, "data": data}), encoding="utf-8")
        os.chmod(cache_file, 0o600)
        return data
    except Exception:
        return cached.get("data") if isinstance(cached, dict) else None

try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(0)

m = d.get("model") or {}
model_id = str(m.get("id") or m.get("display_name") or "unknown")
model_name = str(m.get("display_name") or m.get("id") or "unknown")
cw = d.get("context_window") or {}
pct = cw.get("used_percentage")
pct_str = f"{float(pct):.1f}%" if pct is not None else "0.0%"

cu = cw.get("current_usage") or {}
step_in = (
    int(cu.get("input_tokens") or 0)
    + int(cu.get("cache_read_input_tokens") or 0)
    + int(cu.get("cache_creation_input_tokens") or 0)
)
step_out = int(cu.get("output_tokens") or 0)
step_tok = step_in + step_out

novadev_dir = Path.home() / ".novadev"
tot_in, tot_out = load_transcript_totals(d.get("transcript_path"), novadev_dir / "transcript_tok_cache.json")
if tot_in == 0 and tot_out == 0:
    tot_in = int(cw.get("total_input_tokens") or 0)
    tot_out = int(cw.get("total_output_tokens") or 0)
tot_all = tot_in + tot_out

parts = [
    f"\\033[36m模型: {model_name}\\033[0m",
    f"\\033[33m上下文: {pct_str}\\033[0m",
    f"本步: {fmt_k(step_tok)} tok",
    f"会话累计: {fmt_k(tot_all)} tok (↑{fmt_k(tot_in)} ↓{fmt_k(tot_out)})",
]

quota = load_quota(model_id, novadev_dir)
if isinstance(quota, dict):
    periods = quota.get("periods") or {}
    daily = periods.get("daily") or {}
    monthly = periods.get("monthly") or {}
    t_lims = quota.get("token_limits") or {}
    d_lim = float(daily.get("effective_limit_usd") or 0.0)
    d_used = float(daily.get("used_cost_usd") or 0.0)
    m_lim = float(monthly.get("effective_limit_usd") or 0.0)
    m_used = float(monthly.get("used_cost_usd") or 0.0)
    q_segs = []
    if d_lim > 0:
        q_segs.append(f"日:{fmt_usd(d_used)}/{fmt_lim(d_lim)}")
    if m_lim > 0:
        q_segs.append(f"月:{fmt_usd(m_used)}/{fmt_lim(m_lim)}")
    dt_lim = int(t_lims.get("daily") or 0)
    dt_used = int(daily.get("used_tokens") or 0)
    if dt_lim > 0:
        q_segs.append(f"日tok:{fmt_k(dt_used)}/{fmt_k(dt_lim)}")
    if q_segs:
        parts.append(f"\\033[35m限额: {' '.join(q_segs)}\\033[0m")
    elif d_used > 0:
        parts.append(f"\\033[35m日用: {fmt_usd(d_used)}/不限\\033[0m")

print(" | ".join(parts))
'''
    statusline_path.write_text(statusline_code, encoding="utf-8")
    os.chmod(statusline_path, 0o700)
    if os.geteuid() == 0:
        os.chown(statusline_path, pw.pw_uid, pw.pw_gid)

    existing_cfg["statusLine"] = {
        "type": "command",
        "command": f"python3 {statusline_path}",
    }

    settings_path.write_text(json.dumps(existing_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(settings_path, 0o600)
    if os.geteuid() == 0:
        os.chown(settings_path, pw.pw_uid, pw.pw_gid)

    # 开启 tmux focus-events，消除终端右下角警告提示
    tmux_conf = home_path / ".tmux.conf"
    tmux_line = "set -g focus-events on\n"
    if not tmux_conf.exists():
        tmux_conf.write_text(tmux_line, encoding="utf-8")
    else:
        cur_tmux = tmux_conf.read_text(encoding="utf-8", errors="ignore")
        if "focus-events" not in cur_tmux:
            tmux_conf.write_text(cur_tmux.rstrip("\n") + "\n" + tmux_line, encoding="utf-8")
    if os.geteuid() == 0:
        os.chown(tmux_conf, pw.pw_uid, pw.pw_gid)

    # 写入 ~/.claude.json 挂载个人终端 `novadev` HTTP MCP（wtx_ 令牌），并清理旧 `testops` 键避免重复工具
    if mcp_url and mcp_token:
        claude_json = home_path / ".claude.json"
        cj_data: dict[str, Any] = {}
        if claude_json.exists():
            try:
                cj_data = json.loads(claude_json.read_text(encoding="utf-8"))
            except Exception:
                cj_data = {}
        mcp_servers = dict(cj_data.get("mcpServers") or {})
        mcp_servers.pop("testops", None)
        mcp_servers["novadev"] = {
            "type": "http",
            "url": mcp_url,
            "headers": {"Authorization": f"Bearer {mcp_token}"},
        }
        cj_data["mcpServers"] = mcp_servers
        cj_data["hasCompletedOnboarding"] = True
        claude_json.write_text(json.dumps(cj_data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(claude_json, 0o600)
        if os.geteuid() == 0:
            os.chown(claude_json, pw.pw_uid, pw.pw_gid)

    return {
        "created": True,
        "existed": user_existed,
        "linux_username": linux_username,
        "home_dir": str(home_path),
        "uid": pw.pw_uid,
        "gid": pw.pw_gid,
    }


async def verify_linux_user(payload: dict[str, Any]) -> dict[str, Any]:
    linux_username = str(payload.get("linux_username") or "").strip()
    try:
        pw = lookup_user(linux_username)
        return {
            "exists": True,
            "uid": pw.pw_uid,
            "gid": pw.pw_gid,
            "home_dir": pw.pw_dir,
            "home_exists": os.path.isdir(pw.pw_dir),
        }
    except Exception as exc:
        return {"exists": False, "error": str(exc)}
