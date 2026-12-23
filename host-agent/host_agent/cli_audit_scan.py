"""
宿主机终端 Claude CLI 原生 JSONL 会话轻量增量采集器（严格控容、防数据库膨胀）

控容护栏：
1. 仅扫描 Master 传入的已开通用户 home_dir 下的 `~/.claude/projects/*/*.jsonl`，跳过软链逃逸与 `agent-*.jsonl`。
2. 自动跳过 `skip_session_ids`（已在 Web Claude 会话台入库的会话，避免双写重复）。
3. 基于 `(file_mtime, last_byte_offset)` 断点增量读取：文件未变化则 O(1) stat 跳过；单文件单次最多读取 512KB 新增字节。
4. 仅提取纯文本提问（<=1500 字）、纯文本回答（<=3000 字）与调用的工具名列表（不含 tool_result 大文本、thinking 长推理和 base64 图片）。
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

MAX_READ_BYTES_PER_FILE = 512 * 1024  # 单次扫描单文件最多读 512KB 增量
MAX_USER_TEXT_CHARS = 1500
MAX_ASSISTANT_TEXT_CHARS = 3000
MAX_TOOLS_PER_MSG = 20
MAX_SESSIONS_PER_SCAN = 120
MAX_TURNS_PER_FILE_DELTA = 60

_SYS_REMINDER_RE = re.compile(r"<system-reminder>[\s\S]*?</system-reminder>", re.IGNORECASE)


def _clean_text(raw: str, limit: int) -> str:
    txt = _SYS_REMINDER_RE.sub("", raw or "").strip()
    if len(txt) > limit:
        return txt[:limit] + f"\n…(已截断，原长 {len(txt)} 字)"
    return txt


def _extract_user_text(message_obj: Any) -> str:
    if isinstance(message_obj, str):
        return _clean_text(message_obj, MAX_USER_TEXT_CHARS)
    if not isinstance(message_obj, dict):
        return ""
    content = message_obj.get("content")
    if isinstance(content, str):
        return _clean_text(content, MAX_USER_TEXT_CHARS)
    if isinstance(content, list):
        parts: list[str] = []
        for blk in content:
            if not isinstance(blk, dict):
                continue
            btype = blk.get("type")
            # 严禁采集 tool_result 大文本或 base64 图片
            if btype == "text":
                t = str(blk.get("text") or "").strip()
                if t:
                    parts.append(t)
        return _clean_text("\n".join(parts), MAX_USER_TEXT_CHARS)
    return ""


def _extract_assistant_summary(message_obj: Any) -> tuple[str, list[str], str]:
    """返回 (纯文本回复摘要, 工具名称列表, model)"""
    if not isinstance(message_obj, dict):
        return "", [], ""
    model = str(message_obj.get("model") or "")
    content = message_obj.get("content")
    if isinstance(content, str):
        return _clean_text(content, MAX_ASSISTANT_TEXT_CHARS), [], model
    texts: list[str] = []
    tools: list[str] = []
    seen_tools: set[str] = set()
    if isinstance(content, list):
        for blk in content:
            if not isinstance(blk, dict):
                continue
            btype = blk.get("type")
            # 跳过 thinking 长推理与大块内容，仅取 text 与 tool_use 名称
            if btype == "text":
                t = str(blk.get("text") or "").strip()
                if t:
                    texts.append(t)
            elif btype == "tool_use":
                name = str(blk.get("name") or "").strip()
                if name and name not in seen_tools and len(tools) < MAX_TOOLS_PER_MSG:
                    seen_tools.add(name)
                    tools.append(name)
    return _clean_text("\n".join(texts), MAX_ASSISTANT_TEXT_CHARS), tools, model


def _decode_project_dir(encoded_dir_name: str, fallback_cwd: str) -> str:
    if fallback_cwd:
        return fallback_cwd[:300]
    if encoded_dir_name.startswith("-"):
        return ("/" + encoded_dir_name.lstrip("-").replace("-", "/"))[:300]
    return encoded_dir_name[:300]


def scan_terminal_cli_audits(payload: dict[str, Any]) -> dict[str, Any]:
    users = payload.get("users") or []
    skip_ids = {str(s) for s in (payload.get("skip_session_ids") or []) if s}
    cursors: dict[str, dict[str, Any]] = payload.get("cursors") or {}
    max_days = max(1, min(int(payload.get("max_days") or 30), 90))
    cutoff_ts = time.time() - max_days * 86400

    results: list[dict[str, Any]] = []

    for u in users:
        if len(results) >= MAX_SESSIONS_PER_SCAN:
            break
        linux_username = str(u.get("linux_username") or "").strip()
        home_dir_str = str(u.get("home_dir") or "").strip()
        if not linux_username or not home_dir_str:
            continue
        home_real = os.path.realpath(home_dir_str)
        projects_root = Path(home_real) / ".claude" / "projects"
        if not projects_root.is_dir():
            continue

        try:
            proj_dirs = list(projects_root.iterdir())
        except OSError:
            continue

        for pdir in proj_dirs:
            if len(results) >= MAX_SESSIONS_PER_SCAN:
                break
            if not pdir.is_dir():
                continue
            try:
                pdir_real = os.path.realpath(str(pdir))
                if not pdir_real.startswith(home_real + os.sep):
                    continue
                jsonl_files = sorted(
                    pdir.glob("*.jsonl"),
                    key=lambda p: p.stat().st_mtime if p.exists() else 0,
                    reverse=True,
                )
            except OSError:
                continue

            for jf in jsonl_files:
                if len(results) >= MAX_SESSIONS_PER_SCAN:
                    break
                fname = jf.name
                # 跳过子 Agent 内部临时文件
                if fname.startswith("agent-"):
                    continue
                cli_session_id = jf.stem.strip()
                if not cli_session_id or cli_session_id in skip_ids:
                    continue

                try:
                    jf_real = os.path.realpath(str(jf))
                    if not jf_real.startswith(home_real + os.sep):
                        continue
                    st = os.stat(jf_real)
                except OSError:
                    continue

                if st.st_mtime < cutoff_ts or st.st_size <= 0:
                    continue

                cursor_key = f"{linux_username}::{cli_session_id}"
                cur = cursors.get(cursor_key) or {}
                prev_offset = int(cur.get("offset") or 0)
                prev_mtime = float(cur.get("mtime") or 0.0)

                # 文件无新增字节且 mtime 未变，O(1) 跳过
                if prev_offset >= st.st_size and abs(st.st_mtime - prev_mtime) < 0.001:
                    continue

                # 若文件被截断重写则从头读；若首次扫描且文件极大(>512KB)则仅读取尾部 512KB
                if prev_offset > st.st_size:
                    start_offset = 0
                elif prev_offset == 0 and st.st_size > MAX_READ_BYTES_PER_FILE:
                    start_offset = st.st_size - MAX_READ_BYTES_PER_FILE
                else:
                    start_offset = prev_offset

                try:
                    with open(jf_real, "rb") as fp:
                        fp.seek(start_offset)
                        raw_chunk = fp.read(MAX_READ_BYTES_PER_FILE)
                        new_offset = start_offset + len(raw_chunk)
                except OSError:
                    continue

                # 仅解析到最后一个完整换行符，防止半行截断导致下次漏读
                last_nl = raw_chunk.rfind(b"\n")
                if last_nl == -1:
                    if new_offset < st.st_size:
                        continue
                    chunk_text = raw_chunk.decode("utf-8", errors="ignore")
                else:
                    new_offset = start_offset + last_nl + 1
                    chunk_text = raw_chunk[: last_nl + 1].decode("utf-8", errors="ignore")

                # 如果从文件中间开始读，丢弃首段不完整残行
                lines = chunk_text.splitlines()
                if start_offset > 0 and prev_offset == 0 and lines:
                    lines = lines[1:]

                cwd_found = ""
                model_found = ""
                first_title = ""
                last_ts = ""
                delta_msgs: list[dict[str, Any]] = []

                for idx, line in enumerate(lines):
                    line = line.strip()
                    if not line or not line.startswith("{"):
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(obj, dict):
                        continue

                    if not cwd_found and obj.get("cwd"):
                        cwd_found = str(obj.get("cwd") or "")
                    ts = str(obj.get("timestamp") or "")
                    if ts:
                        last_ts = ts

                    etype = str(obj.get("type") or "")
                    if etype == "user" and not obj.get("isMeta"):
                        utext = _extract_user_text(obj.get("message"))
                        if not utext:
                            continue
                        if not first_title:
                            first_title = utext.splitlines()[0][:80]
                        delta_msgs.append(
                            {
                                "id": str(obj.get("uuid") or f"u-{start_offset}-{idx}"),
                                "role": "user",
                                "content": utext,
                                "tools": [],
                                "created_at": ts or None,
                            }
                        )
                    elif etype == "assistant":
                        atext, tools, mname = _extract_assistant_summary(obj.get("message"))
                        if mname:
                            model_found = mname
                        if not atext and not tools:
                            continue
                        delta_msgs.append(
                            {
                                "id": str(obj.get("uuid") or f"a-{start_offset}-{idx}"),
                                "role": "assistant",
                                "content": atext or (f"[调用工具: {', '.join(tools)}]" if tools else ""),
                                "tools": tools,
                                "created_at": ts or None,
                            }
                        )

                    if len(delta_msgs) >= MAX_TURNS_PER_FILE_DELTA * 2:
                        break

                if not delta_msgs and prev_offset == 0:
                    continue

                results.append(
                    {
                        "linux_username": linux_username,
                        "cli_session_id": cli_session_id,
                        "project_dir": _decode_project_dir(pdir.name, cwd_found),
                        "title": first_title or f"终端 CLI ({cli_session_id[:8]})",
                        "model": model_found,
                        "new_offset": new_offset,
                        "file_mtime": st.st_mtime,
                        "last_active_ts": last_ts,
                        "delta_messages": delta_msgs,
                    }
                )

    return {"sessions": results, "scanned_users": len(users)}
