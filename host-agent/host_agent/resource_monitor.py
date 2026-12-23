"""
宿主机实时 CPU / 内存 / 进程资源监控与按用户安全查杀模块（供 `resource.usage` & `resource.kill` RPC 调用）

核心安全红线：
1. 仅统计并处置平台登记的业务 Linux 用户（严格校验 UID >= 1000 且禁止 root / host-agent 自身进程）。
2. 单 PID 查杀前二次核验目标 PID 真实属主 UID，防止 PID 复用或越权误杀。
3. 所有命令行输出经凭据脱敏后返回，避免在监控页泄露 Token / Password。
4. 纯标准库 + Linux `/proc` & `ps` 零三方依赖实现，轻量无侵入。
"""

from __future__ import annotations

import os
import pwd
import re
import signal
import subprocess
import time
from typing import Any

# 命令行敏感信息脱敏规则
_REDACT_PATTERNS = [
    (re.compile(r"(?i)(--?(?:api[-_]?key|token|secret|password|passwd|auth)\s*[= ]\s*)([^\s'\"`]+)"), r"\1***"),
    (re.compile(r"(?i)((?:API_KEY|ACCESS_TOKEN|AUTH_TOKEN|SECRET|PASSWORD|TOKEN)=)([^\s'\"`]+)"), r"\1***"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{8,}"), r"\1***"),
    (re.compile(r"(https?://[^/\s:@]+:)([^/\s@]+)(@)"), r"\1***\3"),
    (re.compile(r"\b(sk-[A-Za-z0-9_\-]{12,}|ghp_[A-Za-z0-9]{12,}|tpagent_[A-Za-z0-9_\-]{12,})\b"), "***"),
]

_BROWSER_COMMS = {"chrome", "chromium", "chromium-browser", "google-chrome", "firefox", "webkit", "playwright"}
_TERMINAL_COMMS = {"tmux", "bash", "zsh", "sh", "dash", "fish", "screen", "login", "sshd"}
_BUILD_COMMS = {
    "node",
    "npm",
    "pnpm",
    "yarn",
    "vite",
    "esbuild",
    "webpack",
    "tsc",
    "tsserver",
    "python",
    "python3",
    "pytest",
    "uvicorn",
    "gunicorn",
    "java",
    "javac",
    "gradle",
    "mvn",
    "go",
    "gopls",
    "cargo",
    "rustc",
    "gcc",
    "g++",
    "cc1",
    "cc1plus",
    "clang",
    "clangd",
    "pyright",
    "pyright-langser",
    "docker",
}


def redact_cmdline(cmd: str) -> str:
    text = (cmd or "").strip()
    for pat, repl in _REDACT_PATTERNS:
        text = pat.sub(repl, text)
    if len(text) > 220:
        return text[:217] + "..."
    return text


def classify_process(comm: str, cmdline: str) -> str:
    c = (comm or "").lower().strip()
    args_l = (cmdline or "").lower()
    if "claude" in c or re.search(r"(^|[\s/])claude(\s|$)", args_l):
        return "claude"
    if c in _BROWSER_COMMS or "chromium" in args_l or "playwright" in args_l:
        return "browser"
    if c in _TERMINAL_COMMS:
        return "terminal"
    if c in _BUILD_COMMS or any(k in args_l for k in ("pyright", "typescript-language-server", "vite", "pytest", "webpack")):
        return "build"
    return "other"


def _read_proc_meminfo() -> dict[str, int]:
    info: dict[str, int] = {}
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split(":", 1)
                if len(parts) != 2:
                    continue
                key = parts[0].strip()
                val_parts = parts[1].strip().split()
                if not val_parts:
                    continue
                try:
                    num = int(val_parts[0])
                    unit = val_parts[1].lower() if len(val_parts) > 1 else ""
                    info[key] = num * 1024 if unit == "kb" else num
                except ValueError:
                    continue
    except OSError:
        return {}
    return info


def _read_proc_cpu_times() -> tuple[int, int] | None:
    try:
        with open("/proc/stat", "r", encoding="utf-8") as fh:
            first = fh.readline().strip()
        if not first.startswith("cpu "):
            return None
        nums = [int(x) for x in first.split()[1:]]
        if len(nums) < 4:
            return None
        idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
        total = sum(nums)
        return total, idle
    except (OSError, ValueError):
        return None


def _collect_host_overview(active_ptys: int = 0, active_claude_procs: int = 0) -> dict[str, Any]:
    cpu_cores = os.cpu_count() or 1
    load1 = load5 = load15 = 0.0
    try:
        l1, l5, l15 = os.getloadavg()
        load1, load5, load15 = round(l1, 2), round(l5, 2), round(l15, 2)
    except OSError:
        pass

    # 采样 0.15s /proc/stat 计算实时整机 CPU 使用率
    cpu_used_pct = 0.0
    t1 = _read_proc_cpu_times()
    if t1 is not None:
        time.sleep(0.15)
        t2 = _read_proc_cpu_times()
        if t2 is not None and t2[0] > t1[0]:
            total_diff = t2[0] - t1[0]
            idle_diff = t2[1] - t1[1]
            cpu_used_pct = round(max(0.0, min(100.0, ((total_diff - idle_diff) / total_diff) * 100.0)), 1)
    else:
        cpu_used_pct = round(min(100.0, (load1 / max(1, cpu_cores)) * 100.0), 1)

    meminfo = _read_proc_meminfo()
    mem_total = meminfo.get("MemTotal", 0)
    mem_avail = meminfo.get("MemAvailable", 0)
    if mem_total > 0 and mem_avail == 0:
        mem_avail = meminfo.get("MemFree", 0) + meminfo.get("Buffers", 0) + meminfo.get("Cached", 0)
    mem_used = max(0, mem_total - mem_avail) if mem_total > 0 else 0
    mem_used_pct = round((mem_used / mem_total) * 100.0, 1) if mem_total > 0 else 0.0

    swap_total = meminfo.get("SwapTotal", 0)
    swap_free = meminfo.get("SwapFree", 0)
    swap_used = max(0, swap_total - swap_free) if swap_total > 0 else 0

    return {
        "cpu_cores": cpu_cores,
        "cpu_used_pct": cpu_used_pct,
        "load1": load1,
        "load5": load5,
        "load15": load15,
        "mem_total_bytes": mem_total,
        "mem_used_bytes": mem_used,
        "mem_available_bytes": mem_avail,
        "mem_used_pct": mem_used_pct,
        "swap_total_bytes": swap_total,
        "swap_used_bytes": swap_used,
        "active_ptys": active_ptys,
        "active_claude_procs": active_claude_procs,
    }


def _scan_processes_via_ps() -> list[dict[str, Any]]:
    """一次 ps 调用采集宿主机全量进程，兼容 Linux (procps) 与 BSD/macOS"""
    own_pid = os.getpid()
    cmds = [
        ["ps", "-eo", "uid=,pid=,ppid=,pcpu=,rss=,etimes=,comm=,args="],
        ["ps", "-eo", "uid,pid,ppid,pcpu,rss,etime,comm,args"],
    ]
    out = ""
    has_etimes = True
    for idx, cmd in enumerate(cmds):
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=8.0, check=False)
            if proc.returncode == 0 and proc.stdout.strip():
                out = proc.stdout
                has_etimes = idx == 0
                break
        except Exception:
            continue

    if not out:
        return []

    rows: list[dict[str, Any]] = []
    for line_idx, line in enumerate(out.splitlines()):
        stripped = line.strip()
        if not stripped:
            continue
        if not has_etimes and line_idx == 0 and stripped.upper().startswith("UID"):
            continue
        parts = stripped.split(None, 7)
        if len(parts) < 7:
            continue
        try:
            uid = int(parts[0])
            pid = int(parts[1])
            ppid = int(parts[2])
            pcpu = float(parts[3])
            rss_kb = int(parts[4])
        except ValueError:
            continue
        if pid <= 1 or pid == own_pid:
            continue

        elapsed_sec = 0
        if has_etimes:
            try:
                elapsed_sec = max(0, int(parts[5]))
            except ValueError:
                elapsed_sec = 0

        comm = parts[6]
        cmdline = parts[7] if len(parts) > 7 else comm
        rows.append(
            {
                "uid": uid,
                "pid": pid,
                "ppid": ppid,
                "cpu_pct": round(pcpu, 1),
                "mem_rss_bytes": max(0, rss_kb) * 1024,
                "elapsed_sec": elapsed_sec,
                "comm": comm,
                "cmdline": redact_cmdline(cmdline),
                "category": classify_process(comm, cmdline),
            }
        )
    return rows


def collect_resource_usage(
    payload: dict[str, Any],
    *,
    active_ptys: int = 0,
    active_claude_procs: int = 0,
) -> dict[str, Any]:
    """
    采集整机 CPU/内存水位 + 指定业务 Linux 用户的进程资源聚合与 Top 进程明细。
    """
    host_info = _collect_host_overview(active_ptys=active_ptys, active_claude_procs=active_claude_procs)
    mem_total = host_info["mem_total_bytes"]
    users_in = payload.get("users") or []

    # 建立目标 uid -> linux_username 映射（仅保留 UID >= 1000 的普通用户）
    uid_to_name: dict[int, str] = {}
    name_to_uid: dict[str, int | None] = {}
    for u in users_in:
        uname = str(u.get("linux_username") or "").strip()
        if not uname or uname == "root":
            continue
        try:
            pw = pwd.getpwnam(uname)
            if pw.pw_uid >= 1000:
                uid_to_name[pw.pw_uid] = uname
                name_to_uid[uname] = pw.pw_uid
            else:
                name_to_uid[uname] = None
        except KeyError:
            name_to_uid[uname] = None

    all_procs = _scan_processes_via_ps()
    procs_by_user: dict[str, list[dict[str, Any]]] = {uname: [] for uname in name_to_uid}
    for p in all_procs:
        uname = uid_to_name.get(p["uid"])
        if uname is None:
            continue
        p["mem_pct"] = round((p["mem_rss_bytes"] / mem_total) * 100.0, 2) if mem_total > 0 else 0.0
        procs_by_user[uname].append(p)

    user_stats: list[dict[str, Any]] = []
    for uname, uid in name_to_uid.items():
        uprocs = procs_by_user.get(uname, [])
        uprocs.sort(key=lambda x: (x["mem_rss_bytes"], x["cpu_pct"]), reverse=True)
        total_mem = sum(x["mem_rss_bytes"] for x in uprocs)
        total_cpu = round(sum(x["cpu_pct"] for x in uprocs), 1)
        mem_pct = round((total_mem / mem_total) * 100.0, 2) if mem_total > 0 else 0.0

        claude_cnt = sum(1 for x in uprocs if x["category"] == "claude")
        term_cnt = sum(1 for x in uprocs if x["category"] == "terminal")
        build_cnt = sum(1 for x in uprocs if x["category"] in ("build", "browser"))

        user_stats.append(
            {
                "linux_username": uname,
                "uid": uid,
                "proc_count": len(uprocs),
                "cpu_pct": total_cpu,
                "mem_rss_bytes": total_mem,
                "mem_pct": mem_pct,
                "claude_proc_count": claude_cnt,
                "terminal_proc_count": term_cnt,
                "build_proc_count": build_cnt,
                "top_processes": uprocs[:12],
            }
        )

    user_stats.sort(key=lambda x: (x["mem_rss_bytes"], x["cpu_pct"]), reverse=True)
    return {
        "host": host_info,
        "users": user_stats,
    }


def _safe_send_signal(pid: int, sig: int) -> bool:
    try:
        os.kill(pid, sig)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return False


def _pid_still_owned_by(pid: int, expected_uid: int) -> bool:
    """二次校验 PID 当前是否仍存在且归属 expected_uid"""
    try:
        st = os.stat(f"/proc/{pid}")
        return st.st_uid == expected_uid
    except FileNotFoundError:
        return False
    except OSError:
        # 非 Linux 回退 ps 校验
        try:
            proc = subprocess.run(
                ["ps", "-o", "uid=", "-p", str(pid)],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            val = proc.stdout.strip()
            return bool(val) and int(val) == expected_uid
        except Exception:
            return False


def kill_user_processes_sync(payload: dict[str, Any]) -> dict[str, Any]:
    """
    按范围安全清理目标业务用户进程（先 SIGTERM，等待后再 SIGKILL）。
    scope:
      - "pid": 仅查杀指定 pid（强校验该 pid 属主为目标用户）
      - "ai_sessions": 查杀该用户所有 claude 相关进程
      - "all_user_procs": 查杀该用户全部运行中进程（紧急止血）
    """
    linux_username = str(payload.get("linux_username") or "").strip()
    scope = str(payload.get("scope") or "").strip()
    target_pid = payload.get("pid")

    if not linux_username or linux_username == "root":
        raise PermissionError("安全拦截：禁止对 root 或空用户执行进程清理")
    if scope not in ("pid", "ai_sessions", "all_user_procs"):
        raise ValueError(f"不支持的处置范围: {scope}")

    try:
        pw = pwd.getpwnam(linux_username)
    except KeyError as exc:
        raise ValueError(f"宿主机不存在用户 {linux_username}") from exc

    if pw.pw_uid < 1000:
        raise PermissionError(f"安全拦截：禁止对系统账号 {linux_username} (uid={pw.pw_uid}) 执行进程清理")

    own_pid = os.getpid()
    own_ppid = os.getppid()
    all_procs = _scan_processes_via_ps()
    user_procs = [p for p in all_procs if p["uid"] == pw.pw_uid and p["pid"] not in (own_pid, own_ppid)]

    targets: list[dict[str, Any]] = []
    if scope == "pid":
        if target_pid is None:
            raise ValueError("单进程查杀必须提供 pid")
        pid_int = int(target_pid)
        if pid_int <= 1 or pid_int in (own_pid, own_ppid):
            raise PermissionError("安全拦截：禁止查杀系统核心进程")
        matched = [p for p in user_procs if p["pid"] == pid_int]
        if not matched:
            raise PermissionError(f"PID {pid_int} 不存在或不属于用户 {linux_username}，已拒绝操作")
        targets = matched
    elif scope == "ai_sessions":
        targets = [p for p in user_procs if p["category"] == "claude"]
    elif scope == "all_user_procs":
        targets = list(user_procs)

    if not targets:
        return {
            "linux_username": linux_username,
            "scope": scope,
            "killed_pids": [],
            "killed_count": 0,
            "freed_mem_bytes": 0,
            "remaining_count": len(user_procs),
        }

    # 第一阶段：优雅 SIGTERM
    signaled: list[dict[str, Any]] = []
    for p in targets:
        if _pid_still_owned_by(p["pid"], pw.pw_uid):
            _safe_send_signal(p["pid"], signal.SIGTERM)
            signaled.append(p)

    # 等待优雅退出
    wait_sec = 1.2 if scope == "pid" else 1.8
    deadline = time.monotonic() + wait_sec
    while time.monotonic() < deadline:
        if not any(_pid_still_owned_by(p["pid"], pw.pw_uid) for p in signaled):
            break
        time.sleep(0.15)

    # 第二阶段：对仍存活进程发 SIGKILL 兜底
    for p in signaled:
        if _pid_still_owned_by(p["pid"], pw.pw_uid):
            _safe_send_signal(p["pid"], signal.SIGKILL)

    time.sleep(0.15)
    killed = [p for p in signaled if not _pid_still_owned_by(p["pid"], pw.pw_uid)]
    remaining = [p for p in _scan_processes_via_ps() if p["uid"] == pw.pw_uid]

    return {
        "linux_username": linux_username,
        "scope": scope,
        "killed_pids": [p["pid"] for p in killed],
        "killed_count": len(killed),
        "freed_mem_bytes": sum(p["mem_rss_bytes"] for p in killed),
        "remaining_count": len(remaining),
    }
