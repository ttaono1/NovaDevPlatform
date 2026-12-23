"""Batch 1 + Batch 2 中台领域注册中心、安全路径白名单、滚动摘要游标与子 Agent 事件还原单测"""

import os
import sys
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

# 将 host-agent 加入路径以便直接测试宿主机本地安全拦截器
HOST_AGENT_ROOT = str(Path(__file__).resolve().parents[2] / "host-agent")
if HOST_AGENT_ROOT not in sys.path:
    sys.path.insert(0, HOST_AGENT_ROOT)

from app.domains.ai_adapters import register_novadev_ai_domains
from app.modules.ai_platform.adapters.registry import DomainRegistry, domain_registry
from app.modules.ai_platform.assistant.history_digest import (
    _parse_digest_json,
    split_messages_after_digest,
)
from app.modules.ai_platform.claude.api import _build_run_work_logs
from app.modules.ai_platform.embed.api import EMBED_PROTOCOL, get_allowed_embed_origins
from host_agent.claude_exec import (
    evaluate_writable_dir_decision,
    extract_write_target_path,
    normalize_writable_dirs,
)

register_novadev_ai_domains()


class TestMiddlegroundAndBatch2(unittest.TestCase):
    def test_builtin_domains_and_aliases_registered(self):
        for et in ("defect", "project", "test_plan", "requirement", "execution", "suite"):
            self.assertTrue(domain_registry.is_supported_entity_type(et), f"missing {et}")
            prov = domain_registry.get_entity_provider(et)
            self.assertIsNotNone(prov)
            self.assertTrue(callable(prov.url_path))

        self.assertTrue(domain_registry.is_supported_entity_type("plan"))
        self.assertEqual(domain_registry.normalize_entity_type("plan"), "test_plan")
        self.assertIs(
            domain_registry.get_entity_provider("plan"),
            domain_registry.get_entity_provider("test_plan"),
        )

    def test_builtin_draft_handlers_registered(self):
        for itype in (
            "create_defect",
            "transition_defect",
            "trigger_test_plan",
            "dispatch_claude_batch",
            "propose_scope_memory",
        ):
            self.assertIsNotNone(domain_registry.get_draft_handler(itype), f"missing draft handler {itype}")

    def test_ioc_registry_is_empty_until_host_registers_and_supports_external_webhook(self):
        fresh = DomainRegistry()
        self.assertEqual(fresh.supported_entity_types(), [])
        fresh.register_external_webhook_domain(
            entity_type="ticket",
            display_label="外部工单",
            context_url="https://ticket.internal/api/ai-context",
            url_template="/tickets/{id}",
            aliases=("workorder",),
        )
        self.assertTrue(fresh.is_supported_entity_type("ticket"))
        self.assertEqual(fresh.normalize_entity_type("workorder"), "ticket")
        prov = fresh.get_entity_provider("workorder")
        self.assertIsNotNone(prov)
        self.assertEqual(prov.url_path("T-101"), "/tickets/T-101")
        self.assertEqual(EMBED_PROTOCOL, "novadev-ai/v1")
        self.assertNotIn("*", get_allowed_embed_origins())

    def test_writable_dirs_blocks_all_five_escape_vectors(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(os.path.realpath(td))
            (base / "docs").mkdir()
            (base / "backend").mkdir()
            os.symlink(base / "backend", base / "docs" / "link_dir")
            os.symlink(base / "backend" / "main.py", base / "docs" / "link_file.py")

            wdirs = normalize_writable_dirs(["docs"])
            self.assertEqual(wdirs, ["docs"])

            attack_paths = [
                "docs/new_dir/../../backend/evil.py",
                "docs/link_file.py",
                "docs/link_dir/new_file.py",
                "docs/link_dir/sub/../../evil.py",
                "docs/link_dir/../secret.py",
                "/etc/passwd",
            ]
            for attack in attack_paths:
                dec, _ = evaluate_writable_dir_decision(
                    str(base),
                    "Write",
                    {"file_path": attack},
                    writable_dirs=wdirs,
                    policy_deny_tools=set(),
                    session_disallowed_tools=set(),
                )
                self.assertEqual(dec, "ask", f"ESCAPE BYPASS on {attack}!")

            # 合法子路径允许自动放行（含尚未创建的子目录）
            dec_ok, reason = evaluate_writable_dir_decision(
                str(base),
                "Write",
                {"file_path": "docs/new_sub/guide.md"},
                writable_dirs=wdirs,
                policy_deny_tools=set(),
                session_disallowed_tools=set(),
            )
            self.assertEqual(dec_ok, "allow")
            self.assertIn("docs", reason)

            # NotebookEdit 取 notebook_path 字段
            self.assertEqual(
                extract_write_target_path("NotebookEdit", {"notebook_path": "docs/demo.ipynb"}),
                "docs/demo.ipynb",
            )
            dec_nb, _ = evaluate_writable_dir_decision(
                str(base),
                "NotebookEdit",
                {"notebook_path": "docs/demo.ipynb"},
                writable_dirs=wdirs,
                policy_deny_tools=set(),
                session_disallowed_tools=set(),
            )
            self.assertEqual(dec_nb, "allow")

            # Bash 永不受白名单自动放行
            dec_bash, _ = evaluate_writable_dir_decision(
                str(base),
                "Bash",
                {"command": "echo hi > docs/a.md"},
                writable_dirs=wdirs,
                policy_deny_tools=set(),
                session_disallowed_tools=set(),
            )
            self.assertEqual(dec_bash, "ask")

            # 策略优先级：管理员 AIUserPolicy deny > 会话显式 deny > writable_dirs allow
            dec_admin, _ = evaluate_writable_dir_decision(
                str(base),
                "Write",
                {"file_path": "docs/ok.md"},
                writable_dirs=wdirs,
                policy_deny_tools={"Write"},
                session_disallowed_tools=set(),
            )
            self.assertEqual(dec_admin, "deny")

            dec_sess, _ = evaluate_writable_dir_decision(
                str(base),
                "Write",
                {"file_path": "docs/ok.md"},
                writable_dirs=wdirs,
                policy_deny_tools=set(),
                session_disallowed_tools={"Write"},
            )
            self.assertEqual(dec_sess, "deny")

    def test_history_digest_cursor_and_legacy_compat(self):
        t0 = datetime(2026, 12, 23, 10, 0, 0, tzinfo=timezone.utc)
        m1 = SimpleNamespace(id=uuid.uuid4(), created_at=t0)
        m2 = SimpleNamespace(id=uuid.uuid4(), created_at=t0)  # 同时间戳测试复合游标
        m3 = SimpleNamespace(id=uuid.uuid4(), created_at=t0 + timedelta(seconds=1))
        msgs = [m1, m2, m3]

        # 新记录：按 upto_message_id 精准截断
        d_new = SimpleNamespace(upto_message_id=m1.id, upto_message_created_at=t0)
        comp, uncomp = split_messages_after_digest(msgs, d_new)
        self.assertEqual([m.id for m in comp], [m1.id])
        self.assertEqual([m.id for m in uncomp], [m2.id, m3.id])

        # 旧记录：upto_message_id IS NULL，回退按 upto_message_created_at 截断
        d_old = SimpleNamespace(upto_message_id=None, upto_message_created_at=t0)
        comp2, uncomp2 = split_messages_after_digest(msgs, d_old)
        self.assertEqual([m.id for m in comp2], [m1.id, m2.id])
        self.assertEqual([m.id for m in uncomp2], [m3.id])

        # JSON 解析兼容 fenced markdown 与空数组
        s, mems = _parse_digest_json('```json\n{"summary": "要点摘要", "memories": []}\n```')
        self.assertEqual(s, "要点摘要")
        self.assertEqual(mems, [])

    def test_work_log_preserves_subagent_and_system_tasks(self):
        rid = uuid.uuid4()
        evs = [
            SimpleNamespace(
                run_id=rid,
                seq=1,
                event_type="assistant",
                raw_event={
                    "message": {
                        "content": [
                            {
                                "type": "tool_use",
                                "id": "tu-agent-1",
                                "name": "Task",
                                "input": {"subagent_type": "Explore", "description": "扫描路由代码"},
                            }
                        ]
                    }
                },
            ),
            SimpleNamespace(
                run_id=rid,
                seq=2,
                event_type="assistant",
                raw_event={
                    "parent_tool_use_id": "tu-agent-1",
                    "message": {
                        "content": [
                            {"type": "tool_use", "id": "tu-grep-1", "name": "Grep", "input": {"pattern": "router"}}
                        ]
                    },
                },
            ),
            SimpleNamespace(
                run_id=rid,
                seq=3,
                event_type="system",
                raw_event={
                    "subtype": "task_notification",
                    "task_id": "bg-shell-1",
                    "task_type": "shell",
                    "name": "pytest",
                    "status": "completed",
                    "exit_code": 0,
                    "output": "12 passed",
                },
            ),
            SimpleNamespace(
                run_id=rid,
                seq=4,
                event_type="user",
                raw_event={
                    "message": {
                        "content": [{"type": "tool_result", "tool_use_id": "tu-agent-1", "content": "已找到 3 个路由"}]
                    }
                },
            ),
        ]
        logs, subagents = _build_run_work_logs(evs)
        self.assertEqual(len(logs[rid]), 2)
        self.assertEqual(logs[rid][1].get("parent_tool_use_id"), "tu-agent-1")
        sa_map = {t["id"]: t for t in subagents[rid]}
        self.assertIn("tu-agent-1", sa_map)
        self.assertEqual(sa_map["tu-agent-1"]["status"], "completed")
        self.assertEqual(len(sa_map["tu-agent-1"]["steps"]), 1)
        self.assertIn("bg-shell-1", sa_map)
        self.assertEqual(sa_map["bg-shell-1"]["exit_code"], 0)

    def test_translate_worktree_rpc_error(self):
        from app.modules.ai_platform.claude.api import _translate_worktree_rpc_error

        e1 = _translate_worktree_rpc_error(
            RuntimeError("创建 worktree 失败: fatal: not a git repository (or any of the parent directories): .git"),
            "/archive/home/ai_admin",
            action="创建",
        )
        self.assertEqual(e1.status_code, 400)
        self.assertIn("不是 Git 仓库", e1.detail)
        self.assertIn("/archive/home/ai_admin", e1.detail)

        e2 = _translate_worktree_rpc_error(
            RuntimeError("fatal: not a valid object name: 'HEAD'"),
            "/archive/home/ai_admin/demo",
            action="创建",
        )
        self.assertEqual(e2.status_code, 400)
        self.assertIn("HEAD", e2.detail)

        e3 = _translate_worktree_rpc_error(
            RuntimeError("fatal: a branch named 'wt-111' already exists"),
            "/archive/home/ai_admin/demo",
            action="创建",
        )
        self.assertEqual(e3.status_code, 400)
        self.assertIn("已存在", e3.detail)

        e4 = _translate_worktree_rpc_error(TimeoutError("rpc timeout"), "/archive/home/ai_admin/demo")
        self.assertEqual(e4.status_code, 503)


if __name__ == "__main__":
    unittest.main()
