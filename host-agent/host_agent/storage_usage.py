"""
宿主机磁盘水位与全员个人目录容量轻量采集器（供 `storage.usage` RPC 调用）
- 统计挂载分区的总容量 / 已用 / 剩余
- 统计每个已开通用户个人目录（home_dir）占用字节数与 Top 3 占用子目录，带单目录超时保护
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

PER_USER_DU_TIMEOUT_SEC = 8.0


def _du_bytes(path_str: str) -> int:
    """使用 du -sb 统计目录占用字节（不跨文件系统、不跟随软链），超时或异常时回退 Python scandir"""
    try:
        proc = subprocess.run(
            ["du", "-sb", "--", path_str],
            capture_output=True,
            text=True,
            timeout=PER_USER_DU_TIMEOUT_SEC,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            first = proc.stdout.strip().split()[0]
            return max(0, int(first))
    except Exception:
        pass

    # 回退轻量扫描（仅单层/受限深度，避免极端场景卡死）
    total = 0
    stack = [path_str]
    visited = 0
    while stack and visited < 50000:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    visited += 1
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                        elif entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def _top_subdirs(home_dir: str, limit: int = 3) -> list[dict[str, Any]]:
    """快速统计个人主目录下一级子目录占用 Top N（便于管理员一眼看出是 .venv / workspace / .cache 占空间）"""
    items: list[tuple[str, int]] = []
    try:
        proc = subprocess.run(
            ["du", "-b", "--max-depth=1", "--", home_dir],
            capture_output=True,
            text=True,
            timeout=PER_USER_DU_TIMEOUT_SEC,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            norm_home = os.path.realpath(home_dir).rstrip("/")
            for line in proc.stdout.splitlines():
                parts = line.strip().split("\t", 1)
                if len(parts) != 2:
                    continue
                try:
                    sz = int(parts[0])
                except ValueError:
                    continue
                p = os.path.realpath(parts[1]).rstrip("/")
                if p == norm_home or sz <= 0:
                    continue
                name = os.path.basename(p)
                if name:
                    items.append((name, sz))
    except Exception:
        return []

    items.sort(key=lambda x: x[1], reverse=True)
    return [{"name": name, "bytes": sz} for name, sz in items[:limit]]


def collect_storage_usage(payload: dict[str, Any]) -> dict[str, Any]:
    home_base_dir = str(payload.get("home_base_dir") or "/archive/home").strip()
    users = payload.get("users") or []

    disk_probe_path = home_base_dir if os.path.exists(home_base_dir) else "/"
    try:
        du = shutil.disk_usage(disk_probe_path)
        disk_total = int(du.total)
        disk_used = int(du.used)
        disk_free = int(du.free)
        disk_pct = round((disk_used / disk_total) * 100.0, 1) if disk_total > 0 else 0.0
    except OSError:
        disk_total = disk_used = disk_free = 0
        disk_pct = 0.0

    user_stats: list[dict[str, Any]] = []
    users_total_bytes = 0

    for u in users:
        linux_username = str(u.get("linux_username") or "").strip()
        home_dir = str(u.get("home_dir") or "").strip()
        if not linux_username or not home_dir:
            continue
        exists = Path(home_dir).is_dir()
        if not exists:
            user_stats.append(
                {
                    "linux_username": linux_username,
                    "home_dir": home_dir,
                    "exists": False,
                    "used_bytes": 0,
                    "top_subdirs": [],
                }
            )
            continue

        used_b = _du_bytes(home_dir)
        users_total_bytes += used_b
        top_subs = _top_subdirs(home_dir, limit=3) if used_b > 0 else []
        user_stats.append(
            {
                "linux_username": linux_username,
                "home_dir": home_dir,
                "exists": True,
                "used_bytes": used_b,
                "top_subdirs": top_subs,
            }
        )

    return {
        "disk_probe_path": disk_probe_path,
        "disk_total_bytes": disk_total,
        "disk_used_bytes": disk_used,
        "disk_free_bytes": disk_free,
        "disk_used_pct": disk_pct,
        "users_total_bytes": users_total_bytes,
        "users": user_stats,
    }
