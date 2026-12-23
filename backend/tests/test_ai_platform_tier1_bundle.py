"""
第一梯队+轻量知识库综合单测：
1. P0-4 只读代码仓库 6 工具（git_log/git_show/git_diff/read_file/grep_code/list_dir）与安全防逃逸
2. P2-2 Host Agent exec.state 权威状态与日志恢复判定（completed / failed / unknown / not_found）
3. P1-4 IoC 统一知识库检索（默认 4 知识源注册 + 模拟未来项目 Wiki 零改动插拔 + Fail-Closed 权限过滤）
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

BACKEND_ROOT = Path(__file__).resolve().parents[1]
HOST_AGENT_ROOT = BACKEND_ROOT.parent / "host-agent"
for p in (str(BACKEND_ROOT), str(HOST_AGENT_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)


class TestTier1Bundle(unittest.TestCase):
    def test_code_repo_validators_and_six_readonly_tools(self):
        from app.modules.ai_platform.code_repo.service import (
            code_git_diff,
            code_git_log,
            code_git_show,
            code_grep,
            code_list_dir,
            code_read_file,
            safe_join_in_repo,
            search_repo_markdown_docs,
            validate_commit_sha,
            validate_git_ref,
            validate_git_url,
            validate_rel_path,
        )

        # URL / Ref / Path 安全校验
        self.assertEqual(validate_git_url("https://git.example.com/team/app.git"), "https://git.example.com/team/app.git")
        for bad_url in ("file:///etc/passwd", "ssh://git@host/repo", "-oProxyCommand=id", ""):
            with self.assertRaises(ValueError):
                validate_git_url(bad_url)

        for bad_path in ("/etc/passwd", "../secret.txt", "a/../../etc/passwd", "-C"):
            with self.assertRaises(ValueError):
                validate_rel_path(bad_path)

        for bad_sha in ("HEAD", "--stat", "123", "zzzzzzz"):
            with self.assertRaises(ValueError):
                validate_commit_sha(bad_sha)
        self.assertEqual(validate_commit_sha("a1b2c3d"), "a1b2c3d")

        for bad_ref in ("--upload-pack=sh", "main..evil", "-v"):
            with self.assertRaises(ValueError):
                validate_git_ref(bad_ref)

        # 真实临时 Git 仓库端到端验证 6 工具 + 符号链接逃逸拦截 + docs 检索
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            outside = base / "outside_secret.txt"
            outside.write_text("TOP_SECRET", encoding="utf-8")

            def _git(*args: str) -> str:
                r = subprocess.run(
                    ["git", "-C", str(repo), *args],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                return r.stdout.strip()

            _git("init", "-b", "main")
            _git("config", "user.email", "ci@novadev.local")
            _git("config", "user.name", "NovaDev CI")

            (repo / "README.md").write_text("# Payment Service\nHandles webhook callbacks and refunds.\n", encoding="utf-8")
            (repo / "docs").mkdir()
            (repo / "docs" / "pay.md").write_text("Payment callback returns 500 if signature header missing.\n", encoding="utf-8")
            (repo / "app.py").write_text("def handle_payment_callback(req):\n    return 200\n", encoding="utf-8")
            _git("add", ".")
            _git("commit", "-m", "init payment service")
            sha1 = _git("rev-parse", "HEAD")

            (repo / "app.py").write_text(
                "def handle_payment_callback(req):\n    if not req:\n        return 500\n    return 200\n",
                encoding="utf-8",
            )
            _git("add", "app.py")
            _git("commit", "-m", "fix null check in payment callback")
            sha2 = _git("rev-parse", "HEAD")

            # 软链接逃逸必须被拦截
            os.symlink(str(outside), str(repo / "evil_link.txt"))
            with self.assertRaises(ValueError):
                safe_join_in_repo(repo, "evil_link.txt")

            log_res = code_git_log(repo, max_count=5)
            self.assertEqual(log_res["count"], 2)
            self.assertIn("payment callback", log_res["commits"][0]["subject"])

            show_res = code_git_show(repo, sha2[:8])
            self.assertIn("return 500", show_res["content"])

            diff_res = code_git_diff(repo, sha1[:8], sha2[:8], path="app.py")
            self.assertIn("+    if not req:", diff_res["diff"])

            rf_res = code_read_file(repo, "app.py", start_line=1, limit=10)
            self.assertEqual(rf_res["total_lines"], 4)
            self.assertIn("1: def handle_payment_callback", rf_res["content"])

            grep_res = code_grep(repo, "handle_payment_callback")
            self.assertGreaterEqual(grep_res["count"], 1)
            self.assertEqual(grep_res["matches"][0]["file"], "app.py")

            ls_res = code_list_dir(repo)
            names = [e["name"] for e in ls_res["entries"]]
            self.assertIn("docs", names)
            self.assertIn("app.py", names)
            self.assertNotIn(".git", names)

            doc_hits = search_repo_markdown_docs(repo, "payment callback 500")
            self.assertGreaterEqual(len(doc_hits), 1)
            self.assertEqual(doc_hits[0]["rel_path"], "docs/pay.md")

    def test_host_agent_exec_state_reconciliation(self):
        from host_agent.claude_exec import ClaudeExecSupervisor, RunJournal
        from host_agent.config import AgentConfig

        with tempfile.TemporaryDirectory() as tmp:
            cfg = AgentConfig(
                master_ws_url="ws://127.0.0.1:8986/ws",
                agent_token="tok",
                journal_dir=tmp,
            )
            sup = ClaudeExecSupervisor(cfg, on_event=lambda _ev: asyncio.sleep(0))

            # 1. 不存在的 run -> not_found
            st0 = sup.get_run_state("sess-1", "run-missing")
            self.assertEqual(st0["status"], "not_found")

            # 2. 已落 result 终态的 journal -> completed
            j1 = RunJournal(tmp, "run-ok")
            j1.append("run_started", {"prompt_len": 10}, "sess-1", "run-ok")
            j1.append("result", {"is_error": False, "result": "all good", "usage": {"input_tokens": 120, "output_tokens": 30}}, "sess-1", "run-ok")
            st1 = sup.get_run_state("sess-1", "run-ok")
            self.assertEqual(st1["status"], "completed")
            self.assertEqual(st1["input_tokens"], 120)

            # 3. 仅有 run_started 无终态（模拟 Host Agent 重启崩溃）-> unknown
            j2 = RunJournal(tmp, "run-crash")
            j2.append("run_started", {"prompt_len": 10}, "sess-1", "run-crash")
            st2 = sup.get_run_state("sess-1", "run-crash")
            self.assertEqual(st2["status"], "unknown")

    def test_ioc_unified_knowledge_and_future_wiki_plugin_fail_closed(self):
        from app.domains.ai_adapters import register_novadev_ai_domains
        from app.modules.ai_platform.adapters.registry import KnowledgeSourceProvider, domain_registry
        from app.modules.ai_platform.knowledge.service import (
            list_registered_knowledge_sources,
            search_unified_knowledge,
        )

        register_novadev_ai_domains()
        src_types = {s["source_type"] for s in list_registered_knowledge_sources()}
        for expected in ("requirement", "defect", "scope_memory", "code_repo"):
            self.assertIn(expected, src_types)

        # 模拟未来项目管理下新增 Wiki 模块：零改动接入 + 强制 Fail-Closed 过滤越权文档
        async def _wiki_fetch(_db, _tid):
            return []

        async def _wiki_search(_db, _user, query, _pid, _limit):
            return [
                {
                    "entity_id": "wiki-public-1",
                    "title": f"支付架构设计 - {query}",
                    "snippet": "支付回调幂等校验规范",
                    "url_path": "/projects/p1/wiki/wiki-public-1",
                    "score": 9.5,
                },
                {
                    "entity_id": "wiki-secret-2",
                    "title": f"未授权私密页面 - {query}",
                    "snippet": "不应泄露给无权限用户",
                    "url_path": "/projects/p2/wiki/wiki-secret-2",
                    "score": 10.0,
                },
            ]

        async def _wiki_filter(_db, _user, ids):
            # 仅放行 wiki-public-1，拦截 wiki-secret-2
            return {i for i in ids if i == "wiki-public-1"}

        wiki_provider = KnowledgeSourceProvider(
            source_type="wiki_test_plugin",
            display_label="项目 Wiki（模拟插件）",
            fetch_documents=_wiki_fetch,
            filter_visible_ids=_wiki_filter,
            search_documents=_wiki_search,
        )
        domain_registry.register_kb_provider(wiki_provider)
        try:
            fake_user = SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4(), is_superuser=False)
            res = asyncio.run(
                search_unified_knowledge(
                    db=None,  # type: ignore[arg-type]
                    user=fake_user,  # type: ignore[arg-type]
                    query="支付回调",
                    source_types=["wiki_test_plugin"],
                    include_vector=False,
                )
            )
            self.assertEqual(res["total"], 1)
            self.assertEqual(res["items"][0]["entity_id"], "wiki-public-1")
            self.assertEqual(res["citations"][0]["url_path"], "/projects/p1/wiki/wiki-public-1")
        finally:
            domain_registry._kb_providers.pop("wiki_test_plugin", None)


if __name__ == "__main__":
    unittest.main()
