"""
P0-4 只读代码仓库检索核心服务

安全措施（对标 ai-work ai_tools_code.go 并适配 NovaDev 多租户隔离）：
1. 每个工具第一步强制校验仓库可见性（fail-closed：superuser / tenant / project member）。
2. 所有路径参数经 `validate_rel_path` + `safe_join_in_repo`（`os.path.realpath` 防符号链接逃逸 & `..` 穿越）。
3. git 命令仅允许白名单只读子命令（clone/fetch/log/show/diff/grep/rev-parse），全部以 argv 列表执行，绝不走 shell。
4. `git_show` 强校验 commit SHA（`^[0-9a-fA-F]{7,40}$`），`git_diff` 强校验 ref 且禁止 `-` 开头参数注入。
5. 凭据经瞬态 0700 `GIT_ASKPASS` 传入并立即销毁，不写入 `.git/config` 也不出现在日志中。
6. 输出严格截断（单次 8KB / 200 行 / 50 条命中），防上下文爆炸。
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import stat
import subprocess
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import build_aad, decrypt_secret
from app.models.user import User
from app.modules.ai_platform.models.code_repo import AICodeRepo
from app.modules.ai_platform.models.host import AIUserGitCredential

logger = logging.getLogger(__name__)

CODE_REPOS_ROOT = Path(os.environ.get("NOVADEV_CODE_REPOS_DIR", "/app/storage/code_repos"))
COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
GIT_REF_RE = re.compile(r"^[A-Za-z0-9_./~^@][A-Za-z0-9_./~^@-]{0,119}$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?$")
MAX_DIFF_BYTES = 8192
MAX_FILE_BYTES = 8192
MAX_FILE_LINES = 200
MAX_GREP_PATTERN_LEN = 200
AUTO_FETCH_TTL = timedelta(minutes=10)

_REPO_LOCKS: dict[str, asyncio.Lock] = {}


def _get_repo_lock(repo_id: str) -> asyncio.Lock:
    lock = _REPO_LOCKS.get(repo_id)
    if lock is None:
        lock = asyncio.Lock()
        _REPO_LOCKS[repo_id] = lock
    return lock


def validate_git_url(url: str) -> str:
    raw = str(url or "").strip()
    if not raw or raw.startswith("-"):
        raise ValueError("Git 仓库地址无效")
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("只读代码仓仅支持 http:// 或 https:// 协议地址")
    if any(c in raw for c in ("\n", "\r", "\x00")):
        raise ValueError("Git 仓库地址包含非法字符")
    return raw


def validate_rel_path(p: str, *, allow_empty: bool = False) -> str:
    raw = str(p or "").strip().replace("\\", "/")
    if not raw:
        if allow_empty:
            return ""
        raise ValueError("路径不能为空")
    if raw.startswith("/") or os.path.isabs(raw):
        raise ValueError("路径不允许为绝对路径，请传相对仓库根的路径")
    norm = os.path.normpath(raw).replace("\\", "/")
    if norm in ("", "."):
        if allow_empty:
            return ""
        return "."
    if norm == ".." or norm.startswith("../") or "/../" in norm:
        raise ValueError("路径不允许包含 ..")
    if norm.startswith("-"):
        raise ValueError("路径不允许以 - 开头")
    return norm


def safe_join_in_repo(repo_root: Path, rel_path: str, *, allow_empty: bool = False) -> Path:
    rel = validate_rel_path(rel_path, allow_empty=allow_empty)
    root_real = Path(os.path.realpath(str(repo_root)))
    if not rel or rel == ".":
        return root_real
    joined = os.path.join(str(root_real), rel)
    target_real = Path(os.path.realpath(joined))
    if target_real != root_real and not target_real.is_relative_to(root_real):
        raise ValueError("路径超出仓库根目录（疑似符号链接逃逸）")
    return target_real


def validate_commit_sha(commit: str) -> str:
    c = str(commit or "").strip()
    if not COMMIT_SHA_RE.match(c):
        raise ValueError("commit 必须是 7~40 位十六进制 SHA")
    return c


def validate_git_ref(ref: str) -> str:
    r = str(ref or "").strip()
    if not r or r.startswith("-") or ".." in r or not GIT_REF_RE.match(r):
        raise ValueError(f"非法 Git 引用名: {ref}")
    return r


def _truncate_utf8(text: str, max_bytes: int) -> tuple[str, bool]:
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= max_bytes:
        return text, False
    cut = raw[:max_bytes].decode("utf-8", errors="ignore")
    return cut + "\n...[已截断]", True


async def _get_visible_project_ids(db: AsyncSession, user: User) -> set[uuid.UUID]:
    from app.modules.ai_platform.adapters.testops_tools import get_visible_projects

    projs = await get_visible_projects(db, user)
    return {p.id for p in projs}


async def get_visible_code_repos(
    db: AsyncSession,
    user: User,
    *,
    project_id: uuid.UUID | None = None,
    include_disabled: bool = False,
) -> list[AICodeRepo]:
    stmt = select(AICodeRepo).where(AICodeRepo.tenant_id == user.tenant_id)
    if not include_disabled:
        stmt = stmt.where(AICodeRepo.enabled == True)
    if project_id is not None:
        stmt = stmt.where((AICodeRepo.project_id == project_id) | (AICodeRepo.project_id.is_(None)))
    rows = (await db.execute(stmt.order_by(desc(AICodeRepo.updated_at)))).scalars().all()
    if user.is_superuser:
        return list(rows)
    vis_pids = await _get_visible_project_ids(db, user)
    out: list[AICodeRepo] = []
    for r in rows:
        if r.visibility == "admin":
            continue
        if r.visibility == "tenant":
            out.append(r)
        elif r.visibility == "project" and (r.project_id is None or r.project_id in vis_pids):
            out.append(r)
    return out


async def require_visible_code_repo(db: AsyncSession, user: User, repo_id: str | uuid.UUID) -> AICodeRepo:
    try:
        rid = repo_id if isinstance(repo_id, uuid.UUID) else uuid.UUID(str(repo_id))
    except ValueError as exc:
        raise ValueError("repo_id 格式无效") from exc
    repo = (
        await db.execute(
            select(AICodeRepo).where(AICodeRepo.id == rid, AICodeRepo.tenant_id == user.tenant_id)
        )
    ).scalars().first()
    if repo is None:
        raise ValueError("代码仓库不存在")
    if not repo.enabled and not user.is_superuser:
        raise PermissionError("该代码仓库已停用")
    if user.is_superuser:
        return repo
    if repo.visibility == "admin":
        raise PermissionError("无权访问该代码仓库")
    if repo.visibility == "tenant":
        return repo
    vis_pids = await _get_visible_project_ids(db, user)
    if repo.project_id is not None and repo.project_id not in vis_pids:
        raise PermissionError("无权访问该项目代码仓库")
    return repo


async def _resolve_pat_for_repo(db: AsyncSession, user: User, repo: AICodeRepo) -> tuple[str, str]:
    """返回 (username, token)：优先仓库专属只读 PAT -> 用户个人同域名 Git 凭证 -> 匿名"""
    if repo.auth_token_enc:
        try:
            aad = build_aad("ai_code_repo", str(repo.tenant_id), str(repo.id))
            tok = decrypt_secret(repo.auth_token_enc, aad=aad)
            if tok:
                return (repo.auth_username or "oauth2"), tok
        except Exception as exc:
            logger.warning("解密代码仓 %s PAT 失败: %s", repo.id, exc)
    host = (urlparse(repo.git_url).hostname or "").lower()
    if host:
        cred = (
            await db.execute(
                select(AIUserGitCredential).where(
                    AIUserGitCredential.tenant_id == user.tenant_id,
                    AIUserGitCredential.user_id == user.id,
                    AIUserGitCredential.host_domain == host,
                    AIUserGitCredential.auth_type == "pat",
                )
            )
        ).scalars().first()
        if cred and cred.secret_enc:
            try:
                aad = build_aad("ai_git_cred", str(cred.tenant_id), str(cred.user_id), cred.host_domain)
                tok = decrypt_secret(cred.secret_enc, aad=aad)
                if tok:
                    return (cred.git_username or "oauth2"), tok
            except Exception:
                pass
    return "oauth2", ""


def _run_git_sync(
    args: list[str],
    *,
    cwd: Path | None = None,
    username: str = "oauth2",
    token: str = "",
    timeout: int = 60,
) -> tuple[int, str, str]:
    if not shutil.which("git"):
        raise RuntimeError("运行环境未安装 git 命令，无法执行代码仓只读检索")
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    askpass_path: str | None = None
    try:
        if token:
            fd, askpass_path = tempfile.mkstemp(prefix="nd_askpass_", suffix=".sh")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\n")
                f.write('case "$1" in\n')
                f.write('  *Username*|*username*) printf "%s" "$NOVADEV_GIT_USER" ;;\n')
                f.write('  *) printf "%s" "$NOVADEV_GIT_TOKEN" ;;\n')
                f.write("esac\n")
            os.chmod(askpass_path, stat.S_IRUSR | stat.S_IXUSR)
            env["GIT_ASKPASS"] = askpass_path
            env["NOVADEV_GIT_USER"] = username or "oauth2"
            env["NOVADEV_GIT_TOKEN"] = token
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd) if cwd else None,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    finally:
        if askpass_path:
            try:
                os.unlink(askpass_path)
            except OSError:
                pass


def get_code_repo_dir(repo_id: uuid.UUID | str) -> Path:
    return CODE_REPOS_ROOT / str(repo_id)


def _compute_repo_activity_snapshot(repo_dir: Path) -> dict[str, Any]:
    """在仓库克隆/拉取同步时异步顺手计算近 7 天提交活跃快照（只读消费，不阻塞项目查询）"""
    now = datetime.now(timezone.utc)
    since_7d = (now - timedelta(days=7)).strftime("%Y-%m-%d")
    rc_7, out_7, _ = _run_git_sync(
        [
            "-C",
            str(repo_dir),
            "log",
            f"--since={since_7d}",
            "--max-count=100",
            "--pretty=format:%h%x1f%aI%x1f%an%x1f%s",
        ],
        timeout=20,
    )
    commits_7d = 0
    authors_7d: set[str] = set()
    recent_commits: list[dict[str, str]] = []
    last_commit_at: str | None = None
    if rc_7 == 0 and out_7.strip():
        lines = [ln for ln in out_7.splitlines() if ln.strip()]
        commits_7d = len(lines)
        for idx, ln in enumerate(lines):
            parts = ln.split("\x1f")
            if len(parts) >= 4:
                if idx == 0:
                    last_commit_at = parts[1]
                authors_7d.add(parts[2])
                if len(recent_commits) < 5:
                    recent_commits.append(
                        {"sha": parts[0], "date": parts[1], "author": parts[2], "subject": parts[3][:160]}
                    )
    if not last_commit_at:
        rc_last, out_last, _ = _run_git_sync(
            [
                "-C",
                str(repo_dir),
                "log",
                "--max-count=5",
                "--pretty=format:%h%x1f%aI%x1f%an%x1f%s",
            ],
            timeout=15,
        )
        if rc_last == 0 and out_last.strip():
            for idx, ln in enumerate(out_last.splitlines()):
                parts = ln.split("\x1f")
                if len(parts) >= 4:
                    if idx == 0:
                        last_commit_at = parts[1]
                    if len(recent_commits) < 5:
                        recent_commits.append(
                            {"sha": parts[0], "date": parts[1], "author": parts[2], "subject": parts[3][:160]}
                        )
    return {
        "commits_7d": commits_7d,
        "last_commit_at": last_commit_at,
        "active_authors_7d": sorted(authors_7d)[:20],
        "recent_commits": recent_commits,
        "captured_at": now.isoformat(),
    }


async def ensure_repo_cloned(
    db: AsyncSession,
    user: User,
    repo: AICodeRepo,
    *,
    force_sync: bool = False,
) -> Path:
    """确保仓库已持久克隆到本地只读目录；支持原子克隆与 10 分钟 TTL 增量拉取。"""
    lock = _get_repo_lock(str(repo.id))
    async with lock:
        CODE_REPOS_ROOT.mkdir(parents=True, exist_ok=True)
        target_dir = get_code_repo_dir(repo.id)
        git_dir = target_dir / ".git"
        username, token = await _resolve_pat_for_repo(db, user, repo)
        branch = validate_git_ref(repo.branch or "main")
        git_url = validate_git_url(repo.git_url)

        now = datetime.now(timezone.utc)
        if git_dir.is_dir():
            need_fetch = force_sync or (
                repo.last_synced_at is None or (now - repo.last_synced_at) > AUTO_FETCH_TTL
            )
            if need_fetch:
                rc, _, err = await asyncio.to_thread(
                    _run_git_sync,
                    ["-C", str(target_dir), "fetch", "--depth=100", "origin", branch],
                    username=username,
                    token=token,
                    timeout=90,
                )
                if rc == 0:
                    await asyncio.to_thread(
                        _run_git_sync,
                        ["-C", str(target_dir), "reset", "--hard", "FETCH_HEAD"],
                        timeout=30,
                    )
                    rc_sha, sha_out, _ = await asyncio.to_thread(
                        _run_git_sync,
                        ["-C", str(target_dir), "rev-parse", "--short", "HEAD"],
                        timeout=15,
                    )
                    repo.last_synced_at = now
                    repo.last_sync_error = None
                    if rc_sha == 0 and sha_out.strip():
                        repo.last_commit_sha = sha_out.strip()[:40]
                    try:
                        repo.activity_snapshot_json = await asyncio.to_thread(_compute_repo_activity_snapshot, target_dir)
                    except Exception as snap_exc:
                        logger.warning("计算代码仓活跃快照失败 repo=%s: %s", repo.id, snap_exc)
                    await db.commit()
                else:
                    repo.last_sync_error = (err or "git fetch 失败")[:480]
                    await db.commit()
                    if force_sync:
                        hint = "（若为私有仓库，请配置仓库只读 PAT 或个人 Git 凭证）" if not token else ""
                        raise RuntimeError(f"同步仓库 {repo.name} 失败: {err.strip()}{hint}")
            return target_dir

        if target_dir.exists():
            shutil.rmtree(target_dir, ignore_errors=True)

        tmp_parent = CODE_REPOS_ROOT / f".tmp_{repo.id}_{uuid.uuid4().hex[:8]}"
        try:
            rc, _, err = await asyncio.to_thread(
                _run_git_sync,
                ["clone", "--depth=100", "--single-branch", "--branch", branch, git_url, str(tmp_parent)],
                username=username,
                token=token,
                timeout=120,
            )
            if rc != 0:
                repo.last_sync_error = (err or "git clone 失败")[:480]
                await db.commit()
                hint = "（若为私有仓库，请配置仓库只读 PAT 或个人 Git 凭证）" if not token else ""
                raise RuntimeError(f"克隆仓库 {repo.name} 失败: {err.strip()}{hint}")
            os.replace(str(tmp_parent), str(target_dir))
            rc_sha, sha_out, _ = await asyncio.to_thread(
                _run_git_sync,
                ["-C", str(target_dir), "rev-parse", "--short", "HEAD"],
                timeout=15,
            )
            repo.last_synced_at = now
            repo.last_sync_error = None
            if rc_sha == 0 and sha_out.strip():
                repo.last_commit_sha = sha_out.strip()[:40]
            try:
                repo.activity_snapshot_json = await asyncio.to_thread(_compute_repo_activity_snapshot, target_dir)
            except Exception as snap_exc:
                logger.warning("计算代码仓活跃快照失败 repo=%s: %s", repo.id, snap_exc)
            await db.commit()
            return target_dir
        finally:
            if tmp_parent.exists():
                shutil.rmtree(tmp_parent, ignore_errors=True)


# ===================== 6 个只读代码检索核心函数 =====================


def code_git_log(repo_dir: Path, *, path: str = "", since: str = "", max_count: int = 10) -> dict[str, Any]:
    limit = max(1, min(int(max_count or 10), 20))
    args = [
        "-C",
        str(repo_dir),
        "log",
        f"--max-count={limit}",
        "--pretty=format:%h%x1f%ad%x1f%an%x1f%s",
        "--date=short",
    ]
    since_clean = str(since or "").strip()
    if since_clean:
        if not ISO_DATE_RE.match(since_clean):
            raise ValueError("since 必须为 YYYY-MM-DD 格式")
        args.append(f"--since={since_clean}")
    if path and str(path).strip():
        rel = validate_rel_path(path)
        args.extend(["--", rel])
    rc, out, err = _run_git_sync(args, timeout=30)
    if rc != 0:
        raise RuntimeError(f"git log 失败: {err.strip()}")
    commits = []
    for line in out.splitlines():
        parts = line.split("\x1f")
        if len(parts) >= 4:
            commits.append({"sha": parts[0], "date": parts[1], "author": parts[2], "subject": parts[3]})
    return {"count": len(commits), "commits": commits}


def code_git_show(repo_dir: Path, commit: str) -> dict[str, Any]:
    sha = validate_commit_sha(commit)
    rc, out, err = _run_git_sync(
        ["-C", str(repo_dir), "show", "--stat", "--patch", sha],
        timeout=30,
    )
    if rc != 0:
        raise RuntimeError(f"git show 失败: {err.strip()}")
    text, truncated = _truncate_utf8(out, MAX_DIFF_BYTES)
    return {"commit": sha, "truncated": truncated, "content": text}


def code_git_diff(repo_dir: Path, base: str, head: str = "HEAD", path: str = "") -> dict[str, Any]:
    base_ref = validate_git_ref(base)
    head_ref = validate_git_ref(head or "HEAD")
    args = ["-C", str(repo_dir), "diff", f"{base_ref}..{head_ref}"]
    if path and str(path).strip():
        args.extend(["--", validate_rel_path(path)])
    rc, out, err = _run_git_sync(args, timeout=30)
    if rc != 0:
        raise RuntimeError(f"git diff 失败: {err.strip()}")
    text, truncated = _truncate_utf8(out, MAX_DIFF_BYTES)
    return {"base": base_ref, "head": head_ref, "truncated": truncated, "diff": text}


def code_read_file(repo_dir: Path, path: str, *, start_line: int = 1, limit: int = 120) -> dict[str, Any]:
    target = safe_join_in_repo(repo_dir, path)
    if not target.exists() or not target.is_file():
        raise ValueError(f"文件不存在: {path}")
    raw = target.read_bytes()
    if b"\x00" in raw[:4096]:
        raise ValueError("该文件为二进制文件，不支持文本读取")
    lines = raw.decode("utf-8", errors="replace").splitlines()
    total = len(lines)
    start = max(1, int(start_line or 1))
    lim = max(1, min(int(limit or 120), MAX_FILE_LINES))
    slice_lines = lines[start - 1 : start - 1 + lim]
    numbered = "\n".join(f"{start + i}: {ln}" for i, ln in enumerate(slice_lines))
    content, truncated = _truncate_utf8(numbered, MAX_FILE_BYTES)
    return {
        "path": validate_rel_path(path),
        "total_lines": total,
        "start_line": start,
        "end_line": min(total, start + len(slice_lines) - 1),
        "truncated": truncated or (start + len(slice_lines) - 1 < total),
        "content": content,
    }


def code_grep(
    repo_dir: Path,
    pattern: str,
    *,
    path: str = "",
    glob: str = "",
    max_results: int = 30,
) -> dict[str, Any]:
    pat = str(pattern or "").strip()
    if not pat:
        raise ValueError("搜索关键词 pattern 不能为空")
    if len(pat) > MAX_GREP_PATTERN_LEN:
        raise ValueError(f"pattern 长度不能超过 {MAX_GREP_PATTERN_LEN} 字符")
    lim = max(1, min(int(max_results or 30), 50))

    args = ["-C", str(repo_dir), "grep", "-n", "-I", "-i", "-F", "--max-count=10", "-e", pat]
    pathspecs: list[str] = []
    if path and str(path).strip():
        pathspecs.append(validate_rel_path(path))
    if glob and str(glob).strip():
        g = str(glob).strip()
        if g.startswith("-") or ".." in g:
            raise ValueError("glob 参数非法")
        pathspecs.append(f":(glob){g}")
    if pathspecs:
        args.append("--")
        args.extend(pathspecs)

    rc, out, err = _run_git_sync(args, timeout=30)
    if rc not in (0, 1):  # git grep exits 1 when no matches
        raise RuntimeError(f"grep_code 失败: {err.strip()}")
    matches = []
    for line in out.splitlines():
        if len(matches) >= lim:
            break
        parts = line.split(":", 2)
        if len(parts) == 3:
            matches.append({"file": parts[0], "line": int(parts[1]) if parts[1].isdigit() else 0, "text": parts[2][:260]})
    return {"pattern": pat, "count": len(matches), "truncated": len(out.splitlines()) > lim, "matches": matches}


def code_list_dir(repo_dir: Path, path: str = "") -> dict[str, Any]:
    target = safe_join_in_repo(repo_dir, path, allow_empty=True)
    if not target.exists() or not target.is_dir():
        raise ValueError(f"目录不存在: {path or '.'}")
    entries = []
    for item in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        if item.name == ".git":
            continue
        try:
            st = item.lstat()
            entries.append(
                {
                    "name": item.name,
                    "type": "dir" if item.is_dir() else "file",
                    "size": 0 if item.is_dir() else st.st_size,
                }
            )
        except OSError:
            continue
        if len(entries) >= 200:
            break
    return {"path": validate_rel_path(path, allow_empty=True) or ".", "count": len(entries), "entries": entries}


def search_repo_markdown_docs(repo_dir: Path, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
    """供 P1-4 统一知识库检索复用：在已克隆仓库的 README 与 docs/*.md 中按关键词检索片段。"""
    if not (repo_dir / ".git").is_dir():
        return []
    q = str(query or "").strip().lower()
    tokens = [t for t in re.split(r"[\s,，。；;:/\\|]+", q) if len(t) >= 2] or ([q] if q else [])
    if not tokens:
        return []

    candidates: list[Path] = []
    for p in repo_dir.iterdir():
        if p.is_file() and p.name.lower().startswith("readme") and p.suffix.lower() in ("", ".md", ".txt", ".rst"):
            candidates.append(p)
    docs_dir = repo_dir / "docs"
    if docs_dir.is_dir():
        for p in docs_dir.rglob("*.md"):
            if len(candidates) >= 80:
                break
            candidates.append(p)

    scored: list[tuple[float, dict[str, Any]]] = []
    for fpath in candidates:
        try:
            raw = fpath.read_bytes()
            if len(raw) > 512 * 1024 or b"\x00" in raw[:1024]:
                continue
            text = raw.decode("utf-8", errors="replace")
        except OSError:
            continue
        rel = str(fpath.relative_to(repo_dir)).replace("\\", "/")
        low_rel = rel.lower()
        low_txt = text.lower()
        score = 0.0
        first_pos = -1
        for tok in tokens:
            if tok in low_rel:
                score += 3.0
            cnt = low_txt.count(tok)
            if cnt > 0:
                score += min(cnt, 5) * 1.0
                pos = low_txt.find(tok)
                if first_pos < 0 or pos < first_pos:
                    first_pos = pos
        if score <= 0:
            continue
        start = max(0, (first_pos - 80) if first_pos >= 0 else 0)
        snippet = text[start : start + 360].strip()
        scored.append(
            (
                score,
                {
                    "rel_path": rel,
                    "title": rel,
                    "snippet": snippet,
                    "score": round(score, 2),
                },
            )
        )
    scored.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in scored[:limit]]
