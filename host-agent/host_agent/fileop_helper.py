"""
独立 setuid 文件与 Git Worktree 操作助手（严禁 root 进程直接打开用户路径）

设计红线（对齐 V3 方案 §4.2 & §5.1 & §5.3）：
1. 主 Agent 以 root 启动，所有 `fs.*` 与 `worktree.*` 操作一律通过 `asyncio.create_subprocess_exec(..., user=uid, group=gid, extra_groups=gids)` 拉起本脚本以目标 Linux 用户身份运行。
2. 每次操作前经 `os.path.realpath` 强校验目标路径必须严格落在 `home_dir` 内部，阻断符号链接逃逸与 `..` 目录穿越。
3. 写/删操作禁止篡改 `.git` 目录内部文件。
4. 支持 Worktree 创建（`<repo>/.worktrees/<parent_short>-<slug>` + 写入 `.git/info/exclude`）、`git merge-tree --write-tree` 无污染冲突预检、合并与清理。
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

MAX_READ_BYTES = 2 * 1024 * 1024  # 单次文本读取上限 2MB


def _ensure_within_home(home_dir: str, target_path: str, *, allow_nonexistent_leaf: bool = False) -> Path:
    if not home_dir or not os.path.isabs(home_dir):
        raise PermissionError("非法 home_dir")
    if not target_path or not os.path.isabs(target_path):
        raise PermissionError("路径必须为绝对路径")
    if ".." in Path(target_path).parts:
        raise PermissionError("禁止包含 .. 路径穿越片段")

    real_home = Path(os.path.realpath(home_dir))
    if allow_nonexistent_leaf and not os.path.exists(target_path):
        parent_real = Path(os.path.realpath(os.path.dirname(target_path)))
        resolved = parent_real / os.path.basename(target_path)
    else:
        resolved = Path(os.path.realpath(target_path))

    try:
        resolved.relative_to(real_home)
    except ValueError as exc:
        raise PermissionError(f"安全拦截：路径 {target_path} 越出用户隔离主目录 {home_dir}") from exc
    return resolved


def _deny_git_internals(resolved: Path) -> None:
    if ".git" in resolved.parts:
        raise PermissionError("安全拦截：禁止通过文件面板直接修改或删除 .git 目录内容")


def _run_git(cwd: Path, args: list[str], env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def handle_operation(req: dict[str, Any]) -> dict[str, Any]:
    op = str(req.get("op") or "")
    home_dir = str(req.get("home_dir") or "")

    if op == "fs.realpath":
        p = _ensure_within_home(home_dir, str(req.get("path") or ""), allow_nonexistent_leaf=True)
        return {"realpath": str(p), "exists": p.exists(), "is_dir": p.is_dir()}

    if op == "fs.list":
        p = _ensure_within_home(home_dir, str(req.get("path") or home_dir))
        if not p.is_dir():
            raise ValueError("目标不是目录")
        entries = []
        for item in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
            try:
                st = item.lstat()
                entries.append(
                    {
                        "name": item.name,
                        "path": str(item),
                        "is_dir": item.is_dir(),
                        "is_symlink": item.is_symlink(),
                        "size": st.st_size,
                        "mtime": int(st.st_mtime),
                    }
                )
            except OSError:
                continue
        return {"path": str(p), "entries": entries[:500]}

    if op == "fs.read":
        p = _ensure_within_home(home_dir, str(req.get("path") or ""))
        if not p.is_file():
            raise ValueError("目标文件不存在")
        size = p.stat().st_size
        if size > MAX_READ_BYTES:
            raise ValueError(f"文件大小 {size} 字节超过 2MB 在线预览限制")
        content = p.read_text(encoding="utf-8", errors="replace")
        return {"path": str(p), "size": size, "content": content}

    if op == "fs.write":
        p = _ensure_within_home(home_dir, str(req.get("path") or ""), allow_nonexistent_leaf=True)
        _deny_git_internals(p)
        p.parent.mkdir(parents=True, exist_ok=True)
        content = str(req.get("content") or "")
        p.write_text(content, encoding="utf-8")
        return {"path": str(p), "size": len(content.encode("utf-8")), "saved": True}

    if op == "fs.upload_b64":
        p = _ensure_within_home(home_dir, str(req.get("path") or ""), allow_nonexistent_leaf=True)
        _deny_git_internals(p)
        p.parent.mkdir(parents=True, exist_ok=True)
        raw = base64.b64decode(str(req.get("content_b64") or ""))
        p.write_bytes(raw)
        return {"path": str(p), "size": len(raw), "uploaded": True}

    if op == "fs.mkdir":
        p = _ensure_within_home(home_dir, str(req.get("path") or ""), allow_nonexistent_leaf=True)
        _deny_git_internals(p)
        p.mkdir(parents=True, exist_ok=True)
        return {"path": str(p), "created": True}

    if op == "fs.delete":
        raw_target = str(req.get("path") or "").strip()
        raw_p = Path(raw_target)
        # 若目标是软链，必须在 realpath 解引用前直接 unlink 软链本身，绝不 rmtree 目标目录
        if raw_p.is_symlink():
            parent_checked = _ensure_within_home(home_dir, str(raw_p.parent))
            link_path = parent_checked / raw_p.name
            _deny_git_internals(link_path)
            link_path.unlink()
            return {"path": str(link_path), "deleted": True}
        p = _ensure_within_home(home_dir, raw_target)
        _deny_git_internals(p)
        if str(p) == os.path.realpath(home_dir):
            raise PermissionError("禁止删除用户主目录")
        if p.is_dir():
            shutil.rmtree(p)
        else:
            p.unlink()
        return {"path": str(p), "deleted": True}

    if op == "fs.rename":
        src = _ensure_within_home(home_dir, str(req.get("path") or ""))
        dst = _ensure_within_home(home_dir, str(req.get("new_path") or ""), allow_nonexistent_leaf=True)
        _deny_git_internals(src)
        _deny_git_internals(dst)
        if str(src) == os.path.realpath(home_dir):
            raise PermissionError("禁止重命名用户主目录")
        if not src.exists():
            raise ValueError("源路径不存在")
        if dst == src:
            raise ValueError("目标路径与源路径相同")
        if dst.exists():
            raise ValueError("目标路径已存在同名文件或目录")
        if src.is_dir():
            try:
                dst.relative_to(src)
                raise ValueError("不能将目录移动到其自身子目录中")
            except ValueError as ve:
                if "自身子目录" in str(ve):
                    raise
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dst)
        return {"old_path": str(src), "new_path": str(dst), "renamed": True}

    if op == "fs.copy":
        src = _ensure_within_home(home_dir, str(req.get("path") or ""))
        dst = _ensure_within_home(home_dir, str(req.get("new_path") or ""), allow_nonexistent_leaf=True)
        _deny_git_internals(src)
        _deny_git_internals(dst)
        if not src.exists():
            raise ValueError("源路径不存在")
        if dst == src:
            raise ValueError("目标路径与源路径相同")
        if dst.exists():
            raise ValueError("目标路径已存在同名文件或目录")
        if src.is_dir():
            try:
                dst.relative_to(src)
                raise ValueError("不能将目录复制到其自身子目录中")
            except ValueError as ve:
                if "自身子目录" in str(ve):
                    raise
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, dst, symlinks=True)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst, follow_symlinks=False)
        return {"old_path": str(src), "new_path": str(dst), "copied": True}

    if op == "fs.download_b64":
        p = _ensure_within_home(home_dir, str(req.get("path") or ""))
        if not p.is_file():
            raise ValueError("目标文件不存在")
        size = p.stat().st_size
        if size > 30 * 1024 * 1024:
            raise ValueError("单文件下载上限为 30MB")
        raw = p.read_bytes()
        return {
            "filename": p.name,
            "size": size,
            "content_b64": base64.b64encode(raw).decode("ascii"),
        }

    if op == "git.clone":
        dest = _ensure_within_home(home_dir, str(req.get("dest_dir") or ""), allow_nonexistent_leaf=True)
        repo_url = str(req.get("repo_url") or "").strip()
        branch = str(req.get("branch") or "").strip()
        if not repo_url:
            raise ValueError("缺少 repo_url")
        if repo_url.startswith("-"):
            raise ValueError("非法的 repo_url")
        dest.parent.mkdir(parents=True, exist_ok=True)
        clone_args = ["clone", "--depth", "50"]
        if branch:
            clone_args.extend(["-b", branch])
        clone_args.extend(["--", repo_url, str(dest)])
        proc = _run_git(dest.parent, clone_args)
        if proc.returncode != 0:
            import re as _re

            safe_err = _re.sub(r"(https?://[^:@/\s]+:)[^@/\s]+@", r"\1****@", proc.stderr.strip())
            raise RuntimeError(f"git clone 失败: {safe_err[:500]}")
        return {"dest_dir": str(dest), "cloned": True}

    if op == "worktree.add":
        repo_dir = _ensure_within_home(home_dir, str(req.get("repo_dir") or ""))
        parent_short = str(req.get("parent_short_id") or "wt")[:8]
        slug = str(req.get("slug") or "branch").strip().replace("/", "-")
        branch_name = f"session/{parent_short}/{slug}"
        wt_root = repo_dir / ".worktrees"
        wt_path = _ensure_within_home(home_dir, str(wt_root / f"{parent_short}-{slug}"), allow_nonexistent_leaf=True)
        wt_root.mkdir(parents=True, exist_ok=True)

        # 写入 .git/info/exclude 保持主工作区干净
        exclude_file = repo_dir / ".git" / "info" / "exclude"
        if exclude_file.parent.exists():
            existing = exclude_file.read_text(encoding="utf-8", errors="ignore") if exclude_file.exists() else ""
            if ".worktrees/" not in existing:
                with exclude_file.open("a", encoding="utf-8") as fp:
                    fp.write("\n.worktrees/\n")

        proc = _run_git(repo_dir, ["worktree", "add", "-b", branch_name, str(wt_path)])
        if proc.returncode != 0:
            raise RuntimeError(f"创建 worktree 失败: {proc.stderr.strip()[:500]}")
        return {"worktree_dir": str(wt_path), "branch": branch_name}

    if op == "worktree.status":
        wt_dir = _ensure_within_home(home_dir, str(req.get("worktree_dir") or ""))
        st = _run_git(wt_dir, ["status", "--short", "--branch"])
        diff_stat = _run_git(wt_dir, ["diff", "--stat"])
        return {
            "status_short": st.stdout,
            "diff_stat": diff_stat.stdout,
            "dirty": bool(st.stdout.strip().splitlines()[1:]),
        }

    if op == "worktree.merge_check":
        repo_dir = _ensure_within_home(home_dir, str(req.get("repo_dir") or ""))
        target_branch = str(req.get("target_branch") or "HEAD")
        source_branch = str(req.get("source_branch") or "")
        if not source_branch:
            raise ValueError("缺少 source_branch")
        # git >= 2.38 无污染冲突预检
        proc = _run_git(repo_dir, ["merge-tree", "--write-tree", target_branch, source_branch])
        return {
            "clean": proc.returncode == 0,
            "output": (proc.stdout + "\n" + proc.stderr).strip()[:2000],
        }

    if op == "worktree.merge":
        repo_dir = _ensure_within_home(home_dir, str(req.get("repo_dir") or ""))
        source_branch = str(req.get("source_branch") or "")
        proc = _run_git(repo_dir, ["merge", "--no-ff", source_branch, "-m", f"Merge worktree {source_branch}"])
        if proc.returncode != 0:
            _run_git(repo_dir, ["merge", "--abort"])
            raise RuntimeError(f"合并存在冲突，已自动中止: {proc.stderr.strip()[:500]}")
        return {"merged": True, "output": proc.stdout.strip()[:1000]}

    if op == "worktree.remove":
        repo_dir = _ensure_within_home(home_dir, str(req.get("repo_dir") or ""))
        wt_dir = _ensure_within_home(home_dir, str(req.get("worktree_dir") or ""))
        branch = str(req.get("branch") or "")
        _run_git(repo_dir, ["worktree", "remove", "--force", str(wt_dir)])
        if branch:
            _run_git(repo_dir, ["branch", "-D", branch])
        return {"removed": True}

    raise ValueError(f"不支持的操作: {op}")


def main() -> None:
    try:
        raw = sys.stdin.read()
        req = json.loads(raw or "{}")
        data = handle_operation(req)
        sys.stdout.write(json.dumps({"ok": True, "data": data}, ensure_ascii=False))
    except Exception as exc:
        sys.stdout.write(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()
