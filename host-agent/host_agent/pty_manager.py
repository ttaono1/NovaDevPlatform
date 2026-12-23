"""
异步多标签 PTY(tmux) 终端管理器（setuid 降权 + 二进制帧输出 + 断线保活）
"""

from __future__ import annotations

import asyncio
import base64
import fcntl
import logging
import os
import pty
import shutil
import signal
import struct
import termios
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from host_agent.user_provision import get_user_extra_groups, lookup_user

logger = logging.getLogger(__name__)

PtyOutputCallback = Callable[[str, bytes], Awaitable[None]]
PtyExitCallback = Callable[[str, int], Awaitable[None]]
SCROLLBACK_MAX_BYTES = 131072  # 128 KB 环形终端输出缓冲，供多端/刷新重连瞬间恢复现场


@dataclass
class ManagedPty:
    pty_id: str
    linux_username: str
    tmux_session_name: str
    master_fd: int
    proc: asyncio.subprocess.Process
    scrollback: bytearray = field(default_factory=bytearray)
    viewer_count: int = 1


class PtyManager:
    def __init__(self, on_output: PtyOutputCallback, on_exit: PtyExitCallback) -> None:
        self._on_output = on_output
        self._on_exit = on_exit
        self._sessions: dict[str, ManagedPty] = {}

    @property
    def active_count(self) -> int:
        return len(self._sessions)

    @staticmethod
    def _set_winsize(fd: int, rows: int, cols: int) -> None:
        try:
            winsize = struct.pack("HHHH", max(5, rows), max(20, cols), 0, 0)
            fcntl.ioctl(fd, termios.TIOCSWINSZ, winsize)
        except OSError:
            pass

    async def open_pty(
        self,
        *,
        pty_id: str,
        linux_username: str,
        tmux_session_name: str,
        cwd: str,
        cols: int = 120,
        rows: int = 36,
    ) -> dict:
        existing = self._sessions.get(pty_id)
        if existing is not None and existing.proc.returncode is None:
            # 多端/多标签复用同一活跃 PTY，不踢旧端、不丢现场，并立刻回放完整历史缓冲
            existing.viewer_count += 1
            self._set_winsize(existing.master_fd, rows, cols)
            try:
                os.killpg(existing.proc.pid, signal.SIGWINCH)
            except OSError:
                pass
            replay_b64 = base64.b64encode(bytes(existing.scrollback)).decode("ascii") if existing.scrollback else ""
            return {
                "pty_id": pty_id,
                "pid": existing.proc.pid,
                "tmux_session_name": existing.tmux_session_name,
                "reused": True,
                "replay_b64": replay_b64,
            }
        if existing is not None:
            await self.close_pty(pty_id, kill_tmux=False)

        pw = lookup_user(linux_username)
        extra_gids = get_user_extra_groups(linux_username, pw.pw_gid)
        safe_cwd = cwd if cwd and os.path.isdir(cwd) and cwd.startswith(pw.pw_dir) else pw.pw_dir

        # 若底层 tmux 会话此前已存在（如全部浏览器关闭后另一端重连），先抓取历史彩色屏幕用于回放
        tmux_bin = shutil.which("tmux")
        initial_replay = b""
        if tmux_bin and tmux_session_name:
            try:
                cap_kwargs: dict = {"stdout": asyncio.subprocess.PIPE, "stderr": asyncio.subprocess.DEVNULL}
                if os.geteuid() == 0:
                    cap_kwargs["user"] = pw.pw_uid
                    cap_kwargs["group"] = pw.pw_gid
                cap_proc = await asyncio.create_subprocess_exec(
                    tmux_bin, "capture-pane", "-p", "-e", "-S", "-500", "-t", tmux_session_name, **cap_kwargs
                )
                cap_out, _ = await asyncio.wait_for(cap_proc.communicate(), timeout=3.0)
                if cap_proc.returncode == 0 and cap_out:
                    initial_replay = cap_out.replace(b"\n", b"\r\n")[-SCROLLBACK_MAX_BYTES:]
            except Exception:
                pass

        master_fd, slave_fd = pty.openpty()
        if os.geteuid() == 0:
            try:
                os.fchown(slave_fd, pw.pw_uid, pw.pw_gid)
            except OSError:
                pass
        self._set_winsize(master_fd, rows, cols)

        if tmux_bin:
            cmd = [tmux_bin, "new-session", "-A", "-s", tmux_session_name, "-c", safe_cwd]
        else:
            cmd = [pw.pw_shell or "/bin/bash", "-l"]

        env = {
            "USER": pw.pw_name,
            "LOGNAME": pw.pw_name,
            "HOME": pw.pw_dir,
            "SHELL": pw.pw_shell or "/bin/bash",
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "TERM": "xterm-256color",
            "LANG": "C.UTF-8",
        }
        kwargs: dict = {
            "stdin": slave_fd,
            "stdout": slave_fd,
            "stderr": slave_fd,
            "cwd": safe_cwd,
            "env": env,
            "start_new_session": True,
        }
        if os.geteuid() == 0:
            kwargs["user"] = pw.pw_uid
            kwargs["group"] = pw.pw_gid
            kwargs["extra_groups"] = extra_gids

        try:
            proc = await asyncio.create_subprocess_exec(*cmd, **kwargs)
        finally:
            os.close(slave_fd)

        os.set_blocking(master_fd, False)
        managed = ManagedPty(
            pty_id=pty_id,
            linux_username=linux_username,
            tmux_session_name=tmux_session_name,
            master_fd=master_fd,
            proc=proc,
            scrollback=bytearray(initial_replay),
            viewer_count=1,
        )
        self._sessions[pty_id] = managed

        loop = asyncio.get_running_loop()

        def _on_readable() -> None:
            try:
                data = os.read(master_fd, 16384)
                if not data:
                    loop.remove_reader(master_fd)
                    return
                managed.scrollback.extend(data)
                if len(managed.scrollback) > SCROLLBACK_MAX_BYTES:
                    del managed.scrollback[: len(managed.scrollback) - SCROLLBACK_MAX_BYTES]
                asyncio.create_task(self._on_output(pty_id, data))
            except BlockingIOError:
                return
            except OSError:
                try:
                    loop.remove_reader(master_fd)
                except Exception:
                    pass

        loop.add_reader(master_fd, _on_readable)
        asyncio.create_task(self._watch_exit(managed))
        replay_b64 = base64.b64encode(initial_replay).decode("ascii") if initial_replay else ""
        return {
            "pty_id": pty_id,
            "pid": proc.pid,
            "tmux_session_name": tmux_session_name,
            "reused": False,
            "replay_b64": replay_b64,
        }

    async def _watch_exit(self, managed: ManagedPty) -> None:
        code = await managed.proc.wait()
        loop = asyncio.get_running_loop()
        try:
            loop.remove_reader(managed.master_fd)
        except Exception:
            pass
        try:
            os.close(managed.master_fd)
        except OSError:
            pass
        if self._sessions.get(managed.pty_id) is managed:
            self._sessions.pop(managed.pty_id, None)
        await self._on_exit(managed.pty_id, int(code or 0))

    async def write_input(self, pty_id: str, raw_bytes: bytes) -> None:
        managed = self._sessions.get(pty_id)
        if not managed or not raw_bytes:
            return
        try:
            os.write(managed.master_fd, raw_bytes)
        except OSError:
            pass

    async def resize(self, pty_id: str, cols: int, rows: int) -> None:
        managed = self._sessions.get(pty_id)
        if not managed:
            return
        self._set_winsize(managed.master_fd, rows, cols)
        try:
            os.killpg(managed.proc.pid, signal.SIGWINCH)
        except OSError:
            pass

    async def close_pty(self, pty_id: str, kill_tmux: bool = False, tmux_session_name: str = "") -> None:
        if not kill_tmux:
            # 普通浏览器断开/切端仅递减观看计数，保留活跃 PTY 与 128KB 滚动缓冲，以便多端共享或重连秒级恢复现场
            managed = self._sessions.get(pty_id)
            if managed is not None:
                managed.viewer_count = max(0, managed.viewer_count - 1)
            return

        managed = self._sessions.pop(pty_id, None)
        tname = tmux_session_name or (managed.tmux_session_name if managed else "")
        luser = managed.linux_username if managed else ""

        if managed is not None:
            loop = asyncio.get_running_loop()
            try:
                loop.remove_reader(managed.master_fd)
            except Exception:
                pass
            try:
                os.close(managed.master_fd)
            except OSError:
                pass
            if managed.proc.returncode is None:
                try:
                    os.killpg(managed.proc.pid, signal.SIGHUP)
                except OSError:
                    try:
                        managed.proc.terminate()
                    except ProcessLookupError:
                        pass

        if kill_tmux and tname and luser:
            tmux_bin = shutil.which("tmux")
            if tmux_bin:
                try:
                    pw = lookup_user(luser)
                    kwargs = {"stdout": asyncio.subprocess.DEVNULL, "stderr": asyncio.subprocess.DEVNULL}
                    if os.geteuid() == 0:
                        kwargs["user"] = pw.pw_uid
                        kwargs["group"] = pw.pw_gid
                    p = await asyncio.create_subprocess_exec(tmux_bin, "kill-session", "-t", tname, **kwargs)
                    await asyncio.wait_for(p.wait(), timeout=5.0)
                except Exception:
                    pass
