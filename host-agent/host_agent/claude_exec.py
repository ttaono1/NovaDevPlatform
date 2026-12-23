"""
常驻 Claude Code CLI (`stream-json`) 执行监督器（ClaudeExecSupervisor）

严格落实 V3 方案 §4.2、§5.2、§5.3 及 `ai-work` POC 实测协议红线：
1. 启动参数必备三安全前提：
   - `--setting-sources user`（屏蔽项目 .claude/settings.json hooks）
   - `--permission-prompts host --permission-prompt-tool stdio`
   - 托管 MCP Allowlist（Fail-Closed）：仅 `/etc/claude-code/managed-settings.json` 显式放行时跳过 `--strict-mcp-config`
2. 进程启动后首行必须立即向 stdin 写入 `control_request(initialize)` 握手激活宿主审批面。
3. 支持双载体模式热切换：`main`（`--mcp-config` 0600 临时文件）与 `agent`（`--agents` 内联 `novadev` 专员）。
4. 本地 Run Journal（`/var/lib/novadev-agent/journals/<run_id>.jsonl`）同步落盘，支持 Master 重连 `after_seq` 补发。
5. 进程级 `backgroundTasks` 追踪与单任务 `stop_task`；支持 `systemd-run` cgroup v2 资源约束与 `os.killpg` 整组清理。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import shutil
import signal
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from host_agent.claude_config_sync import assemble_session_config_dir
from host_agent.config import AgentConfig
from host_agent.user_provision import get_user_extra_groups, lookup_user

logger = logging.getLogger(__name__)

ExecEventCallback = Callable[[dict[str, Any]], Awaitable[None]]

MANAGED_SETTINGS_PATH = "/etc/claude-code/managed-settings.json"


def has_managed_mcp_allowlist() -> bool:
    """Fail-Closed 检查：仅宿主机 managed-settings.json 显式配置了 allowedMcpServers 白名单才放开外部 MCP"""
    p = Path(MANAGED_SETTINGS_PATH)
    if not p.is_file():
        return False
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        allowed = data.get("allowedMcpServers")
        return isinstance(allowed, list) and len(allowed) > 0
    except Exception:
        return False


def detect_claude_cli_version(claude_bin: str = "") -> tuple[str, str]:
    bin_path = claude_bin or shutil.which("claude") or "/usr/local/bin/claude"
    if not os.path.isfile(bin_path):
        return "", ""
    try:
        import subprocess

        res = subprocess.run([bin_path, "--version"], capture_output=True, text=True, timeout=5)
        ver = (res.stdout or res.stderr or "").strip().splitlines()[0][:40]
        return bin_path, ver
    except Exception:
        return bin_path, ""


class RunJournal:
    """本地 JSONL 预写日志，断网/Master 重启不丢事件"""

    def __init__(self, journal_dir: str, run_id: str) -> None:
        Path(journal_dir).mkdir(parents=True, exist_ok=True)
        self.path = Path(journal_dir) / f"{run_id}.jsonl"
        self.seq = 0
        if self.path.exists():
            try:
                with self.path.open("r", encoding="utf-8") as fp:
                    for line in fp:
                        if line.strip():
                            self.seq += 1
            except OSError:
                pass

    def append(self, event_type: str, raw_event: dict[str, Any], session_id: str, run_id: str) -> dict[str, Any]:
        self.seq += 1
        envelope = {
            "type": "exec.event",
            "session_id": session_id,
            "run_id": run_id,
            "seq": self.seq,
            "event_type": event_type,
            "ts": int(time.time() * 1000),
            "raw": raw_event,
        }
        line = json.dumps(envelope, ensure_ascii=False) + "\n"
        with self.path.open("a", encoding="utf-8") as fp:
            fp.write(line)
            fp.flush()
            os.fsync(fp.fileno())
        return envelope

    @staticmethod
    def replay(journal_dir: str, run_id: str, after_seq: int = 0) -> list[dict[str, Any]]:
        path = Path(journal_dir) / f"{run_id}.jsonl"
        if not path.exists():
            return []
        out: list[dict[str, Any]] = []
        with path.open("r", encoding="utf-8", errors="replace") as fp:
            for line in fp:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                    if int(ev.get("seq") or 0) > after_seq:
                        out.append(ev)
                except Exception:
                    continue
        return out


WRITE_PATH_TOOL_FIELDS: dict[str, str] = {
    "Write": "file_path",
    "Edit": "file_path",
    "MultiEdit": "file_path",
    "NotebookEdit": "notebook_path",
}


def normalize_writable_dirs(raw_dirs: Any) -> list[str]:
    """规范化相对可写目录白名单：拒绝绝对路径、空字节及 ./.. 逃逸，最多 32 条去重"""
    if not isinstance(raw_dirs, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_dirs:
        s = str(item or "").strip().replace("\\", "/")
        if not s or "\x00" in s:
            continue
        if s.startswith("/") or os.path.isabs(s):
            raise ValueError(f"可写目录必须为相对路径: {s}")
        clean = os.path.normpath(s).replace("\\", "/")
        if clean in ("", ".", "..") or clean.startswith("../") or clean.startswith("/"):
            raise ValueError(f"可写目录越界 work_dir: {s}")
        if len(clean) > 512:
            raise ValueError(f"可写目录路径过长: {s[:64]}")
        if clean not in seen:
            seen.add(clean)
            out.append(clean)
        if len(out) > 32:
            raise ValueError("单会话最多配置 32 条可写目录白名单")
    return out


def extract_write_target_path(tool_name: str, tool_input: Any) -> str | None:
    """按工具名精准提取目标文件路径（Write/Edit/MultiEdit -> file_path, NotebookEdit -> notebook_path）"""
    field_name = WRITE_PATH_TOOL_FIELDS.get(str(tool_name or ""))
    if not field_name or not isinstance(tool_input, dict):
        return None
    raw = tool_input.get(field_name)
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        return None
    return raw.strip()


def resolve_target_realpath(work_dir_real: Path, raw_path: str) -> Path:
    """
    POSIX 左到右真实路径解析（兼容 Python 3.9~3.12+，不传 strict= 参数）：
    不提前 normpath（防 symlink/.. 词法提前折叠绕过），同时彻底消解不存在路径中的 ./ 与 ../。
    """
    if "\x00" in raw_path:
        raise ValueError("illegal null byte in path")
    joined = raw_path if os.path.isabs(raw_path) else os.path.join(str(work_dir_real), raw_path)
    resolved = Path(os.path.realpath(joined))
    if ".." in resolved.parts:
        raise ValueError("illegal unresolved parent segment")
    return resolved


def evaluate_writable_dir_decision(
    work_dir: str,
    tool_name: str,
    tool_input: Any,
    *,
    writable_dirs: list[str],
    policy_deny_tools: set[str],
    session_disallowed_tools: set[str],
) -> tuple[str, str]:
    """
    严格策略优先级（在系统硬禁止之后调用）：
    管理员 AIUserPolicy deny > 会话显式 deny > writable_dirs 自动放行 > ask(人工审批)
    返回 (decision, reason)，decision 为 'deny' | 'allow' | 'ask'。
    """
    if tool_name and tool_name in policy_deny_tools:
        return "deny", f"命中管理员安全策略禁止工具：{tool_name}"
    if tool_name and tool_name in session_disallowed_tools:
        return "deny", f"命中当前会话显式禁止工具：{tool_name}"
    if not writable_dirs:
        return "ask", ""
    raw_target = extract_write_target_path(tool_name, tool_input)
    if not raw_target:
        return "ask", ""
    try:
        work_real = Path(os.path.realpath(work_dir))
        target_real = resolve_target_realpath(work_real, raw_target)
        if not target_real.is_relative_to(work_real):
            return "ask", ""
        for rel in writable_dirs:
            allowed_real = Path(os.path.realpath(os.path.join(str(work_real), rel)))
            if not allowed_real.is_relative_to(work_real):
                continue
            if target_real == allowed_real or target_real.is_relative_to(allowed_real):
                return "allow", f"命中可写目录白名单: {rel}"
    except Exception:
        return "ask", ""
    return "ask", ""


@dataclass
class ManagedClaudeProcess:
    session_id: str
    linux_username: str
    work_dir: str
    cli_session_id: str
    config_session_id: str
    process_epoch: str
    proc: asyncio.subprocess.Process
    config_dir: str
    mcp_config_path: str | None = None
    active_run_id: str = ""
    journal: RunJournal | None = None
    last_active: float = field(default_factory=time.monotonic)
    running: bool = False
    exited: bool = False
    pending_approvals: dict[str, dict[str, Any]] = field(default_factory=dict)
    session_allowed_tools: set[str] = field(default_factory=set)
    writable_dirs: list[str] = field(default_factory=list)
    policy_deny_tools: set[str] = field(default_factory=set)
    session_disallowed_tools: set[str] = field(default_factory=set)
    background_tasks: dict[str, dict[str, Any]] = field(default_factory=dict)
    write_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    pump_task: asyncio.Task | None = None


class ClaudeExecSupervisor:
    """常驻 Claude CLI 进程管理器"""

    def __init__(self, cfg: AgentConfig, on_event: ExecEventCallback) -> None:
        self._cfg = cfg
        self._on_event = on_event
        self._procs: dict[str, ManagedClaudeProcess] = {}  # session_id -> ManagedClaudeProcess
        self._reaper_task: asyncio.Task | None = None

    def start_reaper(self) -> None:
        if self._reaper_task is None or self._reaper_task.done():
            self._reaper_task = asyncio.create_task(self._idle_reaper_loop())

    async def shutdown(self) -> None:
        if self._reaper_task and not self._reaper_task.done():
            self._reaper_task.cancel()
        for sid in list(self._procs.keys()):
            await self.close_session(sid)

    @property
    def active_count(self) -> int:
        return sum(1 for p in self._procs.values() if not p.exited)

    def snapshot_background_tasks(self) -> dict[str, list[dict[str, Any]]]:
        return {
            sid: list(p.background_tasks.values())
            for sid, p in self._procs.items()
            if p.background_tasks and not p.exited
        }

    async def _idle_reaper_loop(self) -> None:
        while True:
            await asyncio.sleep(30.0)
            now = time.monotonic()
            for sid, mp in list(self._procs.items()):
                if mp.exited:
                    self._procs.pop(sid, None)
                    continue
                if not mp.running and not mp.background_tasks and (now - mp.last_active) > self._cfg.idle_timeout_sec:
                    logger.info("🧹 Reclaiming idle Claude process: session=%s", sid)
                    await self.close_session(sid)

    async def _write_stdin_json(self, mp: ManagedClaudeProcess, obj: dict[str, Any]) -> None:
        if mp.exited or mp.proc.stdin is None:
            raise RuntimeError("Claude 进程已退出，无法写入 stdin")
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        async with mp.write_lock:
            mp.proc.stdin.write(data)
            await mp.proc.stdin.drain()

    def _build_claude_argv(
        self,
        req: dict[str, Any],
        plugin_dirs: list[str],
        mcp_config_path: str | None,
    ) -> list[str]:
        cli_sid = str(req.get("cli_session_id") or req.get("session_id"))
        resume = bool(req.get("resume", False))
        raw_perm_mode = str(req.get("permission_mode") or "manual")
        _PERM_MODE_CLI_MAP = {
            "manual": "default",
            "accept_edits": "acceptEdits",
            "auto": "bypassPermissions",
            "default": "default",
            "acceptEdits": "acceptEdits",
            "bypassPermissions": "bypassPermissions",
            "plan": "plan",
            "dontAsk": "dontAsk",
        }
        perm_mode = _PERM_MODE_CLI_MAP.get(raw_perm_mode, "default")
        model = str(req.get("model") or "").strip()
        system_prompt = str(req.get("system_prompt") or "").strip()
        allowed_tools = list(req.get("allowed_tools") or [])
        disallowed_tools = list(req.get("disallowed_tools") or [])
        carrier_mode = str(req.get("mcp_carrier_mode") or "main")  # main | agent
        mcp_url = str(req.get("mcp_url") or "")
        mcp_token = str(req.get("mcp_token") or "")

        args = [
            "--print",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--verbose",
            "--include-partial-messages",
            "--resume" if resume else "--session-id",
            cli_sid,
            "--permission-mode",
            perm_mode,
            "--permission-prompts",
            "host",
            "--permission-prompt-tool",
            "stdio",
            "--setting-sources",
            "user",
        ]

        # Fail-Closed 托管 MCP Allowlist
        if not has_managed_mcp_allowlist():
            args.append("--strict-mcp-config")

        if model:
            args.extend(["--model", model])

        # 双载体模式热切换：main 直连 --mcp-config；agent 经 --agents 挂内联子 Agent novadev
        if mcp_config_path:
            args.extend(["--mcp-config", mcp_config_path])
            if carrier_mode == "agent" and mcp_url and mcp_token:
                inline_agents = {
                    "novadev": {
                        "description": "NovaDev 平台业务数据专员（仅持平台 MCP 工具，无本地文件/Bash 权限，负责查询项目、缺陷、执行、场景与日报）",
                        "prompt": (
                            "你是 NovaDev 平台数据专员。仅使用 mcp__novadev__* 工具查询平台真实业务数据并汇总精炼事实返回主会话。"
                        ),
                        "tools": ["mcp__novadev__*"],
                    }
                }
                args.extend(["--agents", json.dumps(inline_agents, ensure_ascii=False)])

        if system_prompt:
            args.extend(["--append-system-prompt", system_prompt])

        for pdir in plugin_dirs:
            if pdir:
                args.extend(["--plugin-dir", pdir])

        if allowed_tools:
            args.extend(["--allowedTools", ",".join(allowed_tools)])
        if disallowed_tools:
            args.extend(["--disallowedTools", ",".join(disallowed_tools)])

        return args

    async def open_session(self, req: dict[str, Any]) -> dict[str, Any]:
        """响应 `exec.open` RPC：装配独立配置目录、启动常驻 CLI 并完成首行 initialize 握手"""
        session_id = str(req["session_id"])
        linux_username = str(req["linux_username"])
        work_dir = str(req["work_dir"])
        config_session_id = str(req.get("config_session_id") or session_id)
        cli_session_id = str(req.get("cli_session_id") or session_id)
        force_respawn = bool(req.get("force_respawn", False))

        existing = self._procs.get(session_id)
        if existing and not existing.exited and not force_respawn:
            existing.last_active = time.monotonic()
            # 复用进程时也同步最新下发的策略与白名单
            if "writable_dirs" in req:
                try:
                    existing.writable_dirs = normalize_writable_dirs(req.get("writable_dirs"))
                except ValueError:
                    pass
            if "policy_deny_tools" in req:
                existing.policy_deny_tools = {str(x) for x in (req.get("policy_deny_tools") or []) if str(x)}
            if "session_disallowed_tools" in req:
                existing.session_disallowed_tools = {str(x) for x in (req.get("session_disallowed_tools") or []) if str(x)}
            existing.session_allowed_tools -= (existing.policy_deny_tools | existing.session_disallowed_tools)
            return {
                "attached": True,
                "process_epoch": existing.process_epoch,
                "pid": existing.proc.pid,
                "config_dir": existing.config_dir,
            }
        if existing:
            await self.close_session(session_id)

        # 并发闸门保护（单用户 20 / 全机可配）
        user_active = [p for p in self._procs.values() if p.linux_username == linux_username and not p.exited]
        if len(user_active) >= self._cfg.max_claude_per_user:
            idle_candidates = sorted([p for p in user_active if not p.running], key=lambda x: x.last_active)
            if idle_candidates:
                await self.close_session(idle_candidates[0].session_id)
            else:
                raise RuntimeError(f"单用户活跃 Claude 进程已达上限 ({self._cfg.max_claude_per_user})")
        if self.active_count >= self._cfg.max_claude_global:
            idle_all = sorted([p for p in self._procs.values() if not p.running and not p.exited], key=lambda x: x.last_active)
            if idle_all:
                await self.close_session(idle_all[0].session_id)
            else:
                raise RuntimeError(f"执行机全局活跃 Claude 进程已达上限 ({self._cfg.max_claude_global})")

        pw = lookup_user(linux_username)
        extra_gids = get_user_extra_groups(linux_username, pw.pw_gid)
        real_home = os.path.realpath(pw.pw_dir)
        real_work = os.path.realpath(work_dir)
        if not Path(real_work).is_relative_to(Path(real_home)):
            raise PermissionError(f"工作目录越界: {work_dir}")
        if not os.path.exists(real_work):
            os.makedirs(real_work, exist_ok=True)
            if os.geteuid() == 0:
                os.chown(real_work, pw.pw_uid, pw.pw_gid)

        bin_path, cli_ver = detect_claude_cli_version(self._cfg.claude_bin)
        if not bin_path:
            raise RuntimeError("claude_not_found: 执行机未安装 @anthropic-ai/claude-code CLI")

        # 装配每会话独立 CLAUDE_CONFIG_DIR 与四源 Skill 插件
        assembled = assemble_session_config_dir(
            config_root=self._cfg.claude_config_root,
            linux_username=linux_username,
            config_session_id=config_session_id,
            work_dir=real_work,
            team_config_dir=self._cfg.team_config_dir,
            selected_items=req.get("selected_config_items"),
            platform_skills=req.get("platform_skills"),
            platform_agents=req.get("platform_agents"),
            project_config_mode=str(req.get("project_config_mode") or "off"),
            anthropic_base_url=str(req.get("anthropic_base_url") or ""),
            anthropic_auth_token=str(req.get("anthropic_auth_token") or ""),
        )
        config_dir = assembled["config_dir"]

        # 写 0600 临时 MCP 配置文件（绝不把 Bearer 令牌塞进 argv）
        mcp_config_path: str | None = None
        mcp_url = str(req.get("mcp_url") or "").strip()
        mcp_token = str(req.get("mcp_token") or "").strip()
        if mcp_url and mcp_token:
            mcp_file = Path(config_dir) / "mcp_platform.json"
            mcp_payload = {
                "mcpServers": {
                    "novadev": {
                        "type": "http",
                        "url": mcp_url,
                        "headers": {"Authorization": f"Bearer {mcp_token}"},
                    }
                }
            }
            mcp_file.write_text(json.dumps(mcp_payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.chmod(mcp_file, 0o600)
            if os.geteuid() == 0:
                os.chown(mcp_file, pw.pw_uid, pw.pw_gid)
            mcp_config_path = str(mcp_file)

        argv = self._build_claude_argv(req, assembled["plugin_dirs"], mcp_config_path)

        # 干净最小环境变量基底 + 白名单注入（绝不继承 root 管理员凭据）
        env = {
            "USER": pw.pw_name,
            "LOGNAME": pw.pw_name,
            "HOME": pw.pw_dir,
            "SHELL": pw.pw_shell or "/bin/bash",
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "CLAUDE_CONFIG_DIR": config_dir,
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
            "CLAUDE_CODE_INLINE_TOOLS": "false",
        }
        if req.get("anthropic_base_url"):
            env["ANTHROPIC_BASE_URL"] = str(req["anthropic_base_url"])
        if req.get("anthropic_auth_token"):
            env["ANTHROPIC_AUTH_TOKEN"] = str(req["anthropic_auth_token"])
        if self._cfg.ssl_ca_file:
            env["NODE_EXTRA_CA_CERTS"] = self._cfg.ssl_ca_file

        # 若启用 cgroup v2 且非个人豁免服务器，经 systemd-run --scope 约束内存/CPU/进程数
        full_cmd = [bin_path, *argv]
        use_cgroup = (
            self._cfg.enable_cgroup_limits
            and not self._cfg.is_personal_exempt
            and not bool(req.get("is_personal_exempt", False))
            and os.geteuid() == 0
            and shutil.which("systemd-run") is not None
        )
        kwargs: dict[str, Any] = {
            "stdin": asyncio.subprocess.PIPE,
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
            "cwd": real_work,
            "env": env,
            "start_new_session": True,
            "limit": 8 * 1024 * 1024,  # 8MB 单行 JSON 上限
        }
        if use_cgroup:
            full_cmd = [
                "systemd-run",
                "--scope",
                "--quiet",
                f"--uid={pw.pw_uid}",
                f"--gid={pw.pw_gid}",
                f"-p",
                f"MemoryMax={self._cfg.cgroup_memory_max}",
                f"-p",
                f"CPUQuota={self._cfg.cgroup_cpu_quota}",
                f"-p",
                f"TasksMax={self._cfg.cgroup_tasks_max}",
                "--",
                bin_path,
                *argv,
            ]
        elif os.geteuid() == 0:
            kwargs["user"] = pw.pw_uid
            kwargs["group"] = pw.pw_gid
            kwargs["extra_groups"] = extra_gids

        proc = await asyncio.create_subprocess_exec(*full_cmd, **kwargs)
        epoch = f"ep_{secrets.token_hex(6)}"
        init_wdirs: list[str] = []
        try:
            init_wdirs = normalize_writable_dirs(req.get("writable_dirs") or [])
        except ValueError:
            init_wdirs = []
        init_policy_deny = {str(x) for x in (req.get("policy_deny_tools") or []) if str(x)}
        init_sess_deny = {str(x) for x in (req.get("session_disallowed_tools") or []) if str(x)}

        mp = ManagedClaudeProcess(
            session_id=session_id,
            linux_username=linux_username,
            work_dir=real_work,
            cli_session_id=cli_session_id,
            config_session_id=config_session_id,
            process_epoch=epoch,
            proc=proc,
            config_dir=config_dir,
            mcp_config_path=mcp_config_path,
            writable_dirs=init_wdirs,
            policy_deny_tools=init_policy_deny,
            session_disallowed_tools=init_sess_deny,
        )
        self._procs[session_id] = mp

        # 异步排空 stderr 管道，彻底避免 CLI 警告/错误输出超过 64KB 导致 OS 管道死锁
        async def _drain_stderr(p: ManagedClaudeProcess) -> None:
            if not p.proc.stderr:
                return
            try:
                while True:
                    line = await p.proc.stderr.readline()
                    if not line:
                        break
                    logger.debug("[claude stderr %s] %s", p.session_id[:8], line.decode("utf-8", errors="replace").rstrip()[:400])
            except Exception:
                pass

        asyncio.create_task(_drain_stderr(mp))

        # 首行强制写入 initialize 握手（激活 host 审批面与 Subagent 转发档位）
        subagent_view = str(req.get("subagent_view") or "text")
        init_req: dict[str, Any] = {"subtype": "initialize"}
        if subagent_view in ("text", "full"):
            init_req["forwardSubagentText"] = True
        if subagent_view == "full":
            init_req["forwardNestedToolCalls"] = True

        try:
            await self._write_stdin_json(
                mp,
                {
                    "type": "control_request",
                    "request_id": f"init-{secrets.token_hex(4)}",
                    "request": init_req,
                },
            )
        except Exception as exc:
            logger.warning("发送 initialize 握手失败 (session=%s): %s", session_id, exc)

        mp.pump_task = asyncio.create_task(self._pump_stdout(mp))
        return {
            "attached": False,
            "process_epoch": epoch,
            "pid": proc.pid,
            "cli_version": cli_ver,
            "config_dir": config_dir,
            "config_hash": assembled["config_hash"],
            "project_report": assembled["project_report"],
        }

    async def send_prompt(self, req: dict[str, Any]) -> dict[str, Any]:
        """响应 `exec.input` RPC：开启新 Run Journal 并向常驻 CLI 喂入用户消息"""
        session_id = str(req["session_id"])
        run_id = str(req["run_id"])
        prompt = str(req.get("prompt") or "")
        mp = self._procs.get(session_id)
        if mp is None or mp.exited:
            raise RuntimeError("Claude 进程未启动，请先调用 exec.open")

        mp.active_run_id = run_id
        mp.running = True
        mp.last_active = time.monotonic()
        mp.journal = RunJournal(self._cfg.journal_dir, run_id)
        env = mp.journal.append("run_started", {"prompt_len": len(prompt)}, session_id, run_id)
        await self._on_event(env)

        await self._write_stdin_json(
            mp,
            {
                "type": "user",
                "message": {"role": "user", "content": prompt},
            },
        )
        return {"started": True, "run_id": run_id, "process_epoch": mp.process_epoch}

    async def steer_prompt(self, req: dict[str, Any]) -> dict[str, Any]:
        """响应 `exec.steer` RPC：在当前活跃轮次执行中向常驻 CLI stdin 直接追加用户消息"""
        session_id = str(req["session_id"])
        run_id = str(req["run_id"])
        prompt = str(req.get("prompt") or "")
        mp = self._procs.get(session_id)
        if mp is None or mp.exited:
            return {"steered": False, "reason": "process_not_running"}
        if not mp.running or mp.active_run_id != run_id:
            return {"steered": False, "reason": "run_mismatch"}
        if mp.pending_approvals:
            return {"steered": False, "reason": "waiting_approval"}

        mp.last_active = time.monotonic()
        if mp.journal is not None:
            env = mp.journal.append(
                "steer",
                {"prompt": prompt, "ts": int(time.time() * 1000)},
                session_id,
                run_id,
            )
            await self._on_event(env)

        await self._write_stdin_json(
            mp,
            {
                "type": "user",
                "message": {"role": "user", "content": prompt},
            },
        )
        return {"steered": True, "run_id": run_id, "process_epoch": mp.process_epoch}

    async def update_policy(self, req: dict[str, Any]) -> dict[str, Any]:
        """响应 `exec.update_policy` RPC：热刷新运行中会话的白名单与禁令策略（无需重启进程）"""
        session_id = str(req["session_id"])
        mp = self._procs.get(session_id)
        if mp is None or mp.exited:
            return {"updated": False, "reason": "process_not_running"}
        if "writable_dirs" in req:
            mp.writable_dirs = normalize_writable_dirs(req.get("writable_dirs") or [])
        if "policy_deny_tools" in req:
            mp.policy_deny_tools = {str(x) for x in (req.get("policy_deny_tools") or []) if str(x)}
        if "session_disallowed_tools" in req:
            mp.session_disallowed_tools = {str(x) for x in (req.get("session_disallowed_tools") or []) if str(x)}
        # 管理员或会话新增禁止的工具立即从 session_allowed_tools 中剥离
        mp.session_allowed_tools -= (mp.policy_deny_tools | mp.session_disallowed_tools)
        return {
            "updated": True,
            "writable_dirs": mp.writable_dirs,
            "policy_deny_count": len(mp.policy_deny_tools),
            "session_deny_count": len(mp.session_disallowed_tools),
        }

    async def send_approval(self, req: dict[str, Any]) -> dict[str, Any]:
        """响应 `exec.approve` RPC：回填工具审批裁决或 AskUserQuestion 答案"""
        session_id = str(req["session_id"])
        request_id = str(req["request_id"])
        decision = str(req.get("decision") or "deny")  # allow | deny
        allow_session = bool(req.get("allow_session", False))
        req_tool_name = str(req.get("tool_name") or "").strip()
        updated_input = req.get("updated_input")
        message = str(req.get("message") or "")

        mp = self._procs.get(session_id)
        if mp is None or mp.exited:
            raise RuntimeError("目标会话进程已退出，无法回填审批")

        pending = mp.pending_approvals.pop(request_id, None)
        tool_name = req_tool_name or str((pending or {}).get("tool_name") or "")
        if decision == "allow":
            if allow_session and tool_name and tool_name != "AskUserQuestion":
                mp.session_allowed_tools.add(tool_name)
            resp_body: dict[str, Any] = {
                "behavior": "allow",
                "updatedInput": updated_input if updated_input is not None else (pending.get("input") if pending else {}),
            }
        else:
            resp_body = {
                "behavior": "deny",
                "message": message or "用户在平台拒绝了本次工具调用",
            }

        await self._write_stdin_json(
            mp,
            {
                "type": "control_response",
                "response": {
                    "subtype": "success",
                    "request_id": request_id,
                    "response": resp_body,
                },
            },
        )
        return {"applied": True, "request_id": request_id, "decision": decision}

    async def interrupt_session(self, session_id: str) -> dict[str, Any]:
        """响应 `exec.interrupt`：先解开阻塞中的待审批请求，再向 stdin 写 control_request(interrupt)，保留进程可继续下一轮"""
        mp = self._procs.get(session_id)
        if mp is None or mp.exited:
            return {"interrupted": False, "cancelled_approvals": 0}

        # 若 CLI 正阻塞在 tool approval / AskUserQuestion 上，必须先回填 deny 解锁 stdin 才会处理 interrupt
        pending_ids = list(mp.pending_approvals.keys())
        cancelled_approvals = 0
        for req_id in pending_ids:
            mp.pending_approvals.pop(req_id, None)
            try:
                await self._write_stdin_json(
                    mp,
                    {
                        "type": "control_response",
                        "response": {
                            "subtype": "success",
                            "request_id": req_id,
                            "response": {
                                "behavior": "deny",
                                "message": "用户中断了本次执行",
                            },
                        },
                    },
                )
                cancelled_approvals += 1
            except Exception as exc:
                logger.warning("中断时回填待审批 deny 失败 (session=%s req=%s): %s", session_id, req_id, exc)

        await self._write_stdin_json(
            mp,
            {
                "type": "control_request",
                "request_id": f"int-{secrets.token_hex(4)}",
                "request": {"subtype": "interrupt"},
            },
        )
        mp.running = False
        return {"interrupted": True, "cancelled_approvals": cancelled_approvals}

    async def stop_background_task(self, session_id: str, task_id: str) -> dict[str, Any]:
        """响应 `exec.stop_task`：停止单个进程级后台任务"""
        mp = self._procs.get(session_id)
        if mp is None or mp.exited:
            return {"stopped": False}
        await self._write_stdin_json(
            mp,
            {
                "type": "control_request",
                "request_id": f"stop-{secrets.token_hex(4)}",
                "request": {"subtype": "stop_task", "task_id": task_id},
            },
        )
        mp.background_tasks.pop(task_id, None)
        return {"stopped": True, "task_id": task_id}

    async def close_session(self, session_id: str) -> dict[str, Any]:
        """优雅关闭进程组：SIGTERM -> 5s 兜底 SIGKILL"""
        mp = self._procs.pop(session_id, None)
        if mp is None:
            return {"closed": True}
        mp.exited = True
        if mp.proc.returncode is None:
            try:
                os.killpg(mp.proc.pid, signal.SIGTERM)
            except OSError:
                try:
                    mp.proc.terminate()
                except ProcessLookupError:
                    pass
            try:
                await asyncio.wait_for(mp.proc.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                try:
                    os.killpg(mp.proc.pid, signal.SIGKILL)
                except OSError:
                    mp.proc.kill()
        if mp.pump_task and not mp.pump_task.done():
            mp.pump_task.cancel()
        return {"closed": True}

    def replay_journal(self, run_id: str, after_seq: int = 0) -> list[dict[str, Any]]:
        return RunJournal.replay(self._cfg.journal_dir, run_id, after_seq=after_seq)

    def get_run_state(self, session_id: str, run_id: str = "") -> dict[str, Any]:
        """响应 `exec.state`：向 Master 报告指定会话/轮次的权威执行状态（用于服务重启后的崩溃对账）。"""
        mp = self._procs.get(session_id)
        if mp is not None and not mp.exited and mp.proc.returncode is None:
            if mp.running and (not run_id or mp.active_run_id == run_id):
                return {
                    "status": "running",
                    "session_id": session_id,
                    "run_id": mp.active_run_id or run_id,
                    "process_epoch": mp.process_epoch,
                    "pending_approvals": list(mp.pending_approvals.keys()),
                    "background_tasks": list(mp.background_tasks.values()),
                    "last_seq": mp.journal.seq if mp.journal else 0,
                }

        if run_id:
            events = self.replay_journal(run_id, after_seq=0)
            if events:
                for ev in reversed(events):
                    etype = str(ev.get("event_type") or "")
                    raw = ev.get("raw") or {}
                    if etype == "result":
                        is_err = bool(raw.get("is_error"))
                        usage = raw.get("usage") or {}
                        return {
                            "status": "failed" if is_err else "completed",
                            "session_id": session_id,
                            "run_id": run_id,
                            "result_text": str(raw.get("result") or ""),
                            "error": str(raw.get("result") or "")[:480] if is_err else "",
                            "input_tokens": int(usage.get("input_tokens") or 0),
                            "output_tokens": int(usage.get("output_tokens") or 0),
                            "cost_usd": float(raw.get("total_cost_usd") or 0.0),
                            "last_seq": int(ev.get("seq") or 0),
                        }
                    if etype == "process_exit":
                        return {
                            "status": "unknown",
                            "session_id": session_id,
                            "run_id": run_id,
                            "error": f"Claude 进程意外退出 (code={raw.get('exit_code')})",
                            "last_seq": int(ev.get("seq") or 0),
                        }
                return {
                    "status": "unknown",
                    "session_id": session_id,
                    "run_id": run_id,
                    "error": "执行机进程已失联（可能因 Host Agent 或宿主机重启）",
                    "last_seq": int(events[-1].get("seq") or 0),
                }

        return {
            "status": "not_found",
            "session_id": session_id,
            "run_id": run_id,
        }

    async def _pump_stdout(self, mp: ManagedClaudeProcess) -> None:
        assert mp.proc.stdout is not None
        try:
            while True:
                line_bytes = await mp.proc.stdout.readline()
                if not line_bytes:
                    break
                line = line_bytes.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    ev = {"type": "raw_text", "text": line[:4000]}

                mp.last_active = time.monotonic()
                etype = str(ev.get("type") or "unknown")
                subtype = str(ev.get("subtype") or "")

                # 追踪工具审批请求（硬禁止命令直接拦截；其余若在「本会话放行」白名单内则直接自动放行）
                if etype == "control_request":
                    req_obj = ev.get("request") or {}
                    if req_obj.get("subtype") == "can_use_tool":
                        req_id = str(ev.get("request_id") or "")
                        t_name = str(req_obj.get("tool_name") or "")
                        t_input = req_obj.get("input") or {}
                        bash_cmd = str(t_input.get("command") or "").strip().lower() if t_name == "Bash" and isinstance(t_input, dict) else ""
                        _hard_deny = (
                            "rm -rf /",
                            "rm -rf /*",
                            "mkfs",
                            "dd if=",
                            "shutdown",
                            "reboot",
                            "poweroff",
                            "chmod -r 777 /",
                            ":(){ :|:& };:",
                        )
                        hit_hard = next((p for p in _hard_deny if bash_cmd and p in bash_cmd), None)
                        if hit_hard:
                            try:
                                await self._write_stdin_json(
                                    mp,
                                    {
                                        "type": "control_response",
                                        "response": {
                                            "subtype": "success",
                                            "request_id": req_id,
                                            "response": {
                                                "behavior": "deny",
                                                "message": f"命中系统硬禁止高危命令策略（{hit_hard}），已自动拦截",
                                            },
                                        },
                                    },
                                )
                                ev["_auto_denied"] = True
                                ev["_auto_deny_reason"] = f"命中系统硬禁止命令：{hit_hard}"
                            except Exception:
                                pass
                        else:
                            w_decision, w_reason = evaluate_writable_dir_decision(
                                mp.work_dir,
                                t_name,
                                t_input,
                                writable_dirs=mp.writable_dirs,
                                policy_deny_tools=mp.policy_deny_tools,
                                session_disallowed_tools=mp.session_disallowed_tools,
                            )
                            if w_decision == "deny":
                                try:
                                    await self._write_stdin_json(
                                        mp,
                                        {
                                            "type": "control_response",
                                            "response": {
                                                "subtype": "success",
                                                "request_id": req_id,
                                                "response": {
                                                    "behavior": "deny",
                                                    "message": w_reason or "策略禁止调用该工具",
                                                },
                                            },
                                        },
                                    )
                                    ev["_auto_denied"] = True
                                    ev["_auto_deny_reason"] = w_reason
                                except Exception:
                                    pass
                            elif w_decision == "allow":
                                try:
                                    await self._write_stdin_json(
                                        mp,
                                        {
                                            "type": "control_response",
                                            "response": {
                                                "subtype": "success",
                                                "request_id": req_id,
                                                "response": {
                                                    "behavior": "allow",
                                                    "updatedInput": t_input,
                                                },
                                            },
                                        },
                                    )
                                    ev["_auto_approved"] = True
                                    ev["_auto_approved_by_writable_dir"] = w_reason
                                except Exception:
                                    mp.pending_approvals[req_id] = {
                                        "tool_name": t_name,
                                        "input": t_input,
                                        "tool_use_id": req_obj.get("tool_use_id"),
                                    }
                            elif t_name and t_name != "AskUserQuestion" and t_name in mp.session_allowed_tools:
                                try:
                                    await self._write_stdin_json(
                                        mp,
                                        {
                                            "type": "control_response",
                                            "response": {
                                                "subtype": "success",
                                                "request_id": req_id,
                                                "response": {
                                                    "behavior": "allow",
                                                    "updatedInput": t_input,
                                                },
                                            },
                                        },
                                    )
                                    ev["_auto_approved"] = True
                                except Exception:
                                    mp.pending_approvals[req_id] = {
                                        "tool_name": t_name,
                                        "input": t_input,
                                        "tool_use_id": req_obj.get("tool_use_id"),
                                    }
                            else:
                                mp.pending_approvals[req_id] = {
                                    "tool_name": t_name,
                                    "input": t_input,
                                    "tool_use_id": req_obj.get("tool_use_id"),
                                }

                # 追踪进程级后台任务生命周期（Subagent / Background Bash）
                if etype == "system" and subtype in ("task_started", "task_progress", "task_notification"):
                    tid = str(ev.get("task_id") or "")
                    if tid:
                        if subtype == "task_notification" and ev.get("status") in ("completed", "failed", "stopped"):
                            mp.background_tasks.pop(tid, None)
                        else:
                            mp.background_tasks[tid] = {
                                "task_id": tid,
                                "description": ev.get("description") or ev.get("summary") or "",
                                "status": ev.get("status") or "running",
                            }

                if etype == "result":
                    mp.running = False

                run_id = mp.active_run_id or "idle"
                if mp.journal is not None:
                    envelope = mp.journal.append(etype, ev, mp.session_id, run_id)
                else:
                    envelope = {
                        "type": "exec.event",
                        "session_id": mp.session_id,
                        "run_id": run_id,
                        "seq": 0,
                        "event_type": etype,
                        "ts": int(time.time() * 1000),
                        "raw": ev,
                    }
                envelope["background_tasks"] = list(mp.background_tasks.values())
                await self._on_event(envelope)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.warning("Claude stdout pump 异常 (session=%s): %s", mp.session_id, exc)
        finally:
            mp.exited = True
            mp.running = False
            exit_code = await mp.proc.wait()
            if mp.journal is not None:
                env = mp.journal.append("process_exit", {"exit_code": exit_code}, mp.session_id, mp.active_run_id or "idle")
                await self._on_event(env)
