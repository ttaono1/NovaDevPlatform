"""
NovaDev 独立 Python Host Agent 主入口（Protocol v1）

运行方式：
  python -m host_agent.main

协议特性：
- 主动外连 Master WebSocket（`Authorization: Bearer tpagent_...`）
- 指数退避自动重连（1s -> 30s），15s 心跳 + 45s 读超时
- 二进制 PTY 零膨胀帧 (`[0x01][36B pty_id][raw bytes]`) + JSON 控制/RPC 帧双模处理
- Master 重启或闪断期间，执行机上的 tmux 与 Claude CLI 进程保持存活，重连后支持 `exec.journal_replay` 无损补发
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import platform
import shutil
import signal
import ssl
import sys
from typing import Any

import websockets

from host_agent import __version__
from host_agent.claude_config_sync import (
    cleanup_session_config_dir,
    scan_config_catalog,
    sync_user_platform_configs,
)
from host_agent.claude_exec import ClaudeExecSupervisor, detect_claude_cli_version
from host_agent.cli_audit_scan import scan_terminal_cli_audits
from host_agent.config import AgentConfig
from host_agent.pty_manager import PtyManager
from host_agent.resource_monitor import collect_resource_usage, kill_user_processes_sync
from host_agent.storage_usage import collect_storage_usage
from host_agent.user_provision import provision_linux_user, run_setuid_fileop, verify_linux_user

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - [novadev-host-agent] - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

BINARY_FRAME_PTY_DATA = 0x01
BINARY_PTY_ID_LEN = 36


def encode_binary_pty_frame(pty_id: str, raw_bytes: bytes) -> bytes:
    pid_bytes = pty_id.encode("ascii")[:BINARY_PTY_ID_LEN].ljust(BINARY_PTY_ID_LEN, b" ")
    return bytes([BINARY_FRAME_PTY_DATA]) + pid_bytes + raw_bytes


def decode_binary_pty_frame(payload: bytes) -> tuple[str, bytes] | None:
    if len(payload) < 1 + BINARY_PTY_ID_LEN or payload[0] != BINARY_FRAME_PTY_DATA:
        return None
    pty_id = payload[1 : 1 + BINARY_PTY_ID_LEN].decode("ascii", errors="ignore").strip()
    return pty_id, payload[1 + BINARY_PTY_ID_LEN :]


class HostAgentDaemon:
    def __init__(self, cfg: AgentConfig) -> None:
        self._cfg = cfg
        self._ws: Any = None
        self._send_lock = asyncio.Lock()
        self._stop_event = asyncio.Event()
        self._pty = PtyManager(on_output=self._on_pty_output, on_exit=self._on_pty_exit)
        self._exec = ClaudeExecSupervisor(cfg=cfg, on_event=self._on_exec_event)

    async def _send_json(self, obj: dict[str, Any]) -> None:
        ws = self._ws
        if ws is None:
            return
        async with self._send_lock:
            try:
                await ws.send(json.dumps(obj, ensure_ascii=False))
            except Exception:
                pass

    async def _send_bytes(self, data: bytes) -> None:
        ws = self._ws
        if ws is None:
            return
        async with self._send_lock:
            try:
                await ws.send(data)
            except Exception:
                pass

    async def _on_pty_output(self, pty_id: str, raw_bytes: bytes) -> None:
        # 使用二进制零膨胀帧回传 PTY 输出（Master Hub 同时支持二进制与 JSON 帧）
        await self._send_bytes(encode_binary_pty_frame(pty_id, raw_bytes))

    async def _on_pty_exit(self, pty_id: str, code: int) -> None:
        await self._send_json({"type": "pty.exit", "pty_id": pty_id, "code": code})

    async def _on_exec_event(self, envelope: dict[str, Any]) -> None:
        await self._send_json(envelope)

    def _collect_metrics(self) -> dict[str, Any]:
        load1 = 0.0
        try:
            load1 = round(os.getloadavg()[0], 2)
        except OSError:
            pass
        return {
            "platform": f"{platform.system().lower()}/{platform.machine()}",
            "python": platform.python_version(),
            "load1": load1,
            "active_ptys": self._pty.active_count,
            "active_claude_procs": self._exec.active_count,
            "has_tmux": bool(shutil.which("tmux")),
            "has_git": bool(shutil.which("git")),
            "has_systemd_run": bool(shutil.which("systemd-run")),
        }

    def _build_hello_frame(self, ftype: str = "hello") -> dict[str, Any]:
        _, cli_ver = detect_claude_cli_version(self._cfg.claude_bin)
        caps = ["pty/v1", "pty/binary-v1", "fs/setuid-v1", "worktree/v1", "config/isolate-v1"]
        if cli_ver:
            caps.extend(["exec/claude-v1", "exec/answers-v1", "exec/claude-mcp-v1", "exec/journal-v1", "exec/steer-v1"])
        return {
            "type": ftype,
            "agent_version": __version__,
            "claude_cli_version": cli_ver,
            "capabilities": caps,
            "metrics": self._collect_metrics(),
            "background_tasks": self._exec.snapshot_background_tasks(),
        }

    async def _dispatch_rpc(self, action: str, payload: dict[str, Any]) -> Any:
        # 1. 账号开通与校验
        if action == "user.create":
            return await provision_linux_user(payload)
        if action == "user.verify":
            return await verify_linux_user(payload)

        # 2. 强制经 setuid fileop_helper 执行的文件与 Git/Worktree 操作
        if action.startswith(("fs.", "git.", "worktree.")):
            linux_user = str(payload.get("linux_username") or "")
            return await run_setuid_fileop(linux_user, {**payload, "op": action})

        # 3. Web 终端 PTY
        if action == "pty.open":
            return await self._pty.open_pty(
                pty_id=str(payload["pty_id"]),
                linux_username=str(payload["linux_username"]),
                tmux_session_name=str(payload["tmux_session_name"]),
                cwd=str(payload.get("cwd") or ""),
                cols=int(payload.get("cols") or 120),
                rows=int(payload.get("rows") or 36),
            )

        # 4. 配置隔离与目录扫描
        if action == "config.catalog":
            return scan_config_catalog(
                linux_username=str(payload["linux_username"]),
                team_config_dir=self._cfg.team_config_dir,
                work_dir=payload.get("work_dir"),
            )
        if action == "config.cleanup":
            ok = cleanup_session_config_dir(
                self._cfg.claude_config_root,
                str(payload["linux_username"]),
                str(payload["config_session_id"]),
            )
            return {"cleaned": ok}
        if action == "config.sync_user_platform":
            return sync_user_platform_configs(
                linux_username=str(payload["linux_username"]),
                platform_skills=payload.get("platform_skills") or [],
                platform_agents=payload.get("platform_agents") or [],
            )

        # 4.5 终端 CLI 轻量增量审计扫描
        if action == "cli_audit.scan":
            return await asyncio.to_thread(scan_terminal_cli_audits, payload)

        # 4.6 宿主机磁盘水位与全员目录空间统计
        if action == "storage.usage":
            return await asyncio.to_thread(collect_storage_usage, payload)

        # 4.7 宿主机实时 CPU/内存与按用户进程资源监控 & 安全查杀
        if action == "resource.usage":
            return await asyncio.to_thread(
                collect_resource_usage,
                payload,
                active_ptys=self._pty.active_count,
                active_claude_procs=self._exec.active_count,
            )
        if action == "resource.kill":
            scope = str(payload.get("scope") or "")
            session_ids = payload.get("session_ids") or []
            if scope in ("ai_sessions", "all_user_procs") and session_ids:
                for sid in session_ids:
                    try:
                        await self._exec.close_session(str(sid))
                    except Exception:
                        pass
            return await asyncio.to_thread(kill_user_processes_sync, payload)

        # 5. Claude 会话台 常驻执行控制
        if action == "exec.open":
            return await self._exec.open_session(payload)
        if action == "exec.input":
            return await self._exec.send_prompt(payload)
        if action == "exec.steer":
            return await self._exec.steer_prompt(payload)
        if action == "exec.approve":
            return await self._exec.send_approval(payload)
        if action == "exec.update_policy":
            return await self._exec.update_policy(payload)
        if action == "exec.interrupt":
            return await self._exec.interrupt_session(str(payload["session_id"]))
        if action == "exec.stop_task":
            return await self._exec.stop_background_task(str(payload["session_id"]), str(payload["task_id"]))
        if action == "exec.close":
            return await self._exec.close_session(str(payload["session_id"]))
        if action == "exec.journal_replay":
            events = self._exec.replay_journal(str(payload["run_id"]), int(payload.get("after_seq") or 0))
            return {"events": events}
        if action == "exec.state":
            return self._exec.get_run_state(
                str(payload.get("session_id") or ""),
                str(payload.get("run_id") or ""),
            )

        raise ValueError(f"未知 RPC 动作: {action}")

    async def _handle_rpc_request(self, frame: dict[str, Any]) -> None:
        req_id = str(frame.get("req_id") or "")
        action = str(frame.get("action") or "")
        payload = frame.get("payload") or {}
        try:
            data = await self._dispatch_rpc(action, payload)
            await self._send_json({"type": "rpc.response", "req_id": req_id, "ok": True, "data": data})
        except Exception as exc:
            logger.warning("RPC [%s] 执行失败: %s", action, exc)
            await self._send_json({"type": "rpc.response", "req_id": req_id, "ok": False, "error": str(exc)})

    async def _handle_text_frame(self, raw_text: str) -> None:
        frame = json.loads(raw_text)
        ftype = str(frame.get("type") or "")
        if ftype == "rpc.request":
            asyncio.create_task(self._handle_rpc_request(frame))
        elif ftype == "pty.input":
            raw = base64.b64decode(str(frame.get("data_b64") or ""))
            await self._pty.write_input(str(frame.get("pty_id") or ""), raw)
        elif ftype == "pty.resize":
            await self._pty.resize(
                str(frame.get("pty_id") or ""),
                int(frame.get("cols") or 120),
                int(frame.get("rows") or 36),
            )
        elif ftype == "pty.close":
            await self._pty.close_pty(
                str(frame.get("pty_id") or ""),
                kill_tmux=bool(frame.get("kill_tmux", False)),
                tmux_session_name=str(frame.get("tmux_session_name") or ""),
            )

    async def _heartbeat_loop(self, stop_conn: asyncio.Event) -> None:
        while not stop_conn.is_set() and not self._stop_event.is_set():
            await self._send_json(self._build_hello_frame("heartbeat"))
            try:
                await asyncio.wait_for(stop_conn.wait(), timeout=self._cfg.heartbeat_interval_sec)
            except asyncio.TimeoutError:
                pass

    async def run_forever(self) -> None:
        if not self._cfg.master_ws_url or not self._cfg.agent_token:
            raise RuntimeError("请配置 NOVADEV_MASTER_WS_URL 与 NOVADEV_AGENT_TOKEN")

        self._exec.start_reaper()
        backoff = 1.0
        headers = {"Authorization": f"Bearer {self._cfg.agent_token}"}
        ssl_ctx = None
        if self._cfg.master_ws_url.startswith("wss://") and self._cfg.ssl_ca_file:
            ssl_ctx = ssl.create_default_context(cafile=self._cfg.ssl_ca_file)

        while not self._stop_event.is_set():
            stop_conn = asyncio.Event()
            hb_task: asyncio.Task | None = None
            try:
                logger.info("🔌 Connecting to Master: %s", self._cfg.master_ws_url)
                import inspect as _inspect

                ws_kwargs: dict[str, Any] = {
                    "ssl": ssl_ctx,
                    "ping_interval": 20,
                    "ping_timeout": 20,
                    "max_size": 80 * 1024 * 1024,  # 支持 50MB 文件 Base64 传输不断连
                }
                if "additional_headers" in _inspect.signature(websockets.connect).parameters:
                    ws_kwargs["additional_headers"] = headers
                else:
                    ws_kwargs["extra_headers"] = headers
                async with websockets.connect(self._cfg.master_ws_url, **ws_kwargs) as ws:
                    self._ws = ws
                    backoff = 1.0
                    await self._send_json(self._build_hello_frame("hello"))
                    logger.info("✅ Connected to NovaDev Master (v%s)", __version__)
                    hb_task = asyncio.create_task(self._heartbeat_loop(stop_conn))

                    async for msg in ws:
                        if isinstance(msg, bytes):
                            decoded = decode_binary_pty_frame(msg)
                            if decoded is not None:
                                await self._pty.write_input(decoded[0], decoded[1])
                        elif isinstance(msg, str):
                            await self._handle_text_frame(msg)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("⚠️ Master connection lost (retry in %.1fs): %s", backoff, exc)
            finally:
                stop_conn.set()
                self._ws = None
                if hb_task and not hb_task.done():
                    hb_task.cancel()

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
            except asyncio.TimeoutError:
                pass
            backoff = min(backoff * 2.0, 30.0)

        await self._exec.shutdown()

    def stop(self) -> None:
        self._stop_event.set()


def run_cli() -> None:
    cfg = AgentConfig.from_env()
    daemon = HostAgentDaemon(cfg)

    async def _main() -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, daemon.stop)
            except NotImplementedError:
                pass
        await daemon.run_forever()

    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    run_cli()
