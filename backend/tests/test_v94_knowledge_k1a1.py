"""
知识库（knowledge）K1A-1 回归测试

- 纯函数：JSON→纯文本/Markdown、中文检索分词、行级 Diff
- AST 边界：knowledge 仅可经 `projects.facade` 访问项目域；其他模块不得越界导入 knowledge 私有实现
- 模块装配：manifest 注册、路由挂载、迁移头衔接
- 集成（需设置 KB_TEST_DATABASE_URL，指向一次性 PostgreSQL；未设置则自动跳过）：
  权限裁决、草稿/发布双模、版本合并、移动防环、回收站整树恢复、搜索、AI 知识源 Fail-Closed
"""

from __future__ import annotations

import ast
import os
import re
import unittest
import uuid
from pathlib import Path

from app.modules.knowledge import content as kc

BACKEND_ROOT = Path(__file__).resolve().parents[1]
KB_DIR = BACKEND_ROOT / "app" / "modules" / "knowledge"

DOC = {
    "type": "doc",
    "content": [
        {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "接口规范"}]},
        {"type": "paragraph", "content": [{"type": "text", "text": "网关鉴权", "marks": [{"type": "bold"}]}, {"type": "text", "text": " 说明"}]},
        {
            "type": "bulletList",
            "content": [
                {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "第一项"}]}]},
                {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "第二项"}]}]},
            ],
        },
        {"type": "codeBlock", "attrs": {"language": "python"}, "content": [{"type": "text", "text": "print(1)"}]},
        {
            "type": "table",
            "content": [
                {"type": "tableRow", "content": [
                    {"type": "tableHeader", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "列A"}]}]},
                    {"type": "tableHeader", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "列B"}]}]},
                ]},
                {"type": "tableRow", "content": [
                    {"type": "tableCell", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "1"}]}]},
                    {"type": "tableCell", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "2"}]}]},
                ]},
            ],
        },
    ],
}


class TestKnowledgeContent(unittest.TestCase):
    def test_plain_text_and_words(self) -> None:
        t = kc.extract_plain_text(DOC)
        self.assertIn("接口规范", t)
        self.assertIn("网关鉴权 说明", t)
        self.assertGreater(kc.count_words(t), 8)

    def test_markdown_serialization(self) -> None:
        md = kc.json_to_markdown(DOC)
        self.assertIn("## 接口规范", md)
        self.assertIn("**网关鉴权**", md)
        self.assertIn("- 第一项", md)
        self.assertIn("```python\nprint(1)\n```", md)
        self.assertIn("| 列A | 列B |", md)
        self.assertIn("| --- | --- |", md)

    def test_short_chinese_term_recall_tokens(self) -> None:
        tokens = kc.tokenize_for_search("接口权限设计 API v2").split()
        self.assertIn("接口", tokens)
        self.assertIn("权限", tokens)
        self.assertIn("api", tokens)
        self.assertEqual(kc.query_terms("接口"), ["接口"])

    def test_line_diff(self) -> None:
        d = kc.line_diff("a\nb\nc", "a\nB\nc\nd")
        self.assertEqual(d["added"], 2)
        self.assertEqual(d["removed"], 1)
        self.assertEqual([o["op"] for o in d["ops"]].count("equal"), 2)

    def test_outline(self) -> None:
        self.assertEqual(kc.extract_headings(DOC), [{"level": 2, "text": "接口规范", "index": 0}])


class TestKnowledgeBoundaries(unittest.TestCase):
    def test_knowledge_only_uses_projects_facade(self) -> None:
        forbidden = (
            "app.modules.projects.models",
            "app.modules.projects.service",
            "app.modules.projects.scope",
            "app.modules.work_items.defects",
            "app.modules.work_items.tasks",
            "app.modules.work_items.requirements",
            "app.modules.work_items.shared",
            "app.modules.test_management.models",
            "app.modules.test_management.service",
        )
        for py in KB_DIR.rglob("*.py"):
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    for bad in forbidden:
                        self.assertFalse(
                            node.module == bad or node.module.startswith(bad + "."),
                            f"knowledge 越界导入: {py} -> {node.module}",
                        )

    def test_other_modules_do_not_import_knowledge_privates(self) -> None:
        modules_dir = BACKEND_ROOT / "app" / "modules"
        for py in modules_dir.rglob("*.py"):
            if KB_DIR in py.parents or py.name == "registry_bootstrap.py":
                continue
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("app.modules.knowledge"):
                    self.assertIn(
                        node.module,
                        ("app.modules.knowledge.facade", "app.modules.knowledge"),
                        f"{py} 越界导入 knowledge 私有实现: {node.module}",
                    )

    def test_migration_chain_and_revision_length(self) -> None:
        versions_dir = BACKEND_ROOT / "alembic" / "versions"
        revs: set[str] = set()
        downs: set[str] = set()
        rev_re = re.compile(r'^revision(?:\s*:\s*[^=]+)?\s*=\s*["\']([^"\']+)["\']', re.M)
        down_re = re.compile(r'^down_revision(?:\s*:\s*[^=]+)?\s*=\s*["\']([^"\']+)["\']', re.M)
        tuple_down_re = re.compile(r'^down_revision(?:\s*:\s*[^=]+)?\s*=\s*\(([^)]+)\)', re.M)
        for py in versions_dir.glob("*.py"):
            txt = py.read_text(encoding="utf-8")
            m_rev = rev_re.search(txt)
            if not m_rev:
                continue
            r = m_rev.group(1)
            self.assertLessEqual(len(r), 32)
            revs.add(r)
            m_down = down_re.search(txt)
            if m_down:
                downs.add(m_down.group(1))
            m_tup = tuple_down_re.search(txt)
            if m_tup:
                for part in re.findall(r'["\']([^"\']+)["\']', m_tup.group(1)):
                    downs.add(part)
        heads = revs - downs
        self.assertEqual(len(heads), 1, f"Alembic 必须保持单头迁移，实测 heads={heads}")
        self.assertIn("v93_knowledge_base_core", revs)
        src = (versions_dir / "v93_knowledge_base_core.py").read_text(encoding="utf-8")
        down = re.search(r'^down_revision: .*= "([^"]+)"', src, re.M).group(1)
        self.assertEqual(down, "v92_req_task_rich_work_items")

    def test_wiki_provider_registration_respects_module_toggle(self) -> None:
        from app.modules.ai_platform.adapters.registry import domain_registry
        from app.modules.knowledge.ai_adapter import register_knowledge_ai_adapters
        from app.modules.registry_bootstrap import register_all_modules

        domain_registry.clear()
        register_all_modules(enabled_modules="*", reset=True)
        register_knowledge_ai_adapters()
        sources = {p.source_type for p in domain_registry.list_kb_providers()}
        self.assertIn("wiki", sources)

        # 关闭 knowledge 后注册器仍正常，无 wiki provider 注入
        domain_registry.clear()
        register_all_modules(enabled_modules="infra,iam,ai_platform", reset=True)
        self.assertNotIn("wiki", {p.source_type for p in domain_registry.list_kb_providers()})
        # 还原全量启用
        register_all_modules(enabled_modules="*", reset=True)

    def test_manifest_registered_and_routes_mounted(self) -> None:
        from app.modules.registry_bootstrap import ALL_BUILTIN_MANIFESTS

        codes = {m.code for m in ALL_BUILTIN_MANIFESTS}
        self.assertIn("knowledge", codes)
        from fastapi import APIRouter, FastAPI

        from app.modules.knowledge import MODULE_MANIFEST

        r = APIRouter()
        MODULE_MANIFEST.register_routes(r)
        app = FastAPI()
        app.include_router(r, prefix="/api/v1")
        paths = set(app.openapi()["paths"].keys())
        self.assertIn("/api/v1/knowledge/docs/{doc_id}", paths)
        self.assertIn("/api/v1/knowledge/docs/{doc_id}/draft", paths)
        self.assertIn("/api/v1/knowledge/search", paths)

    def test_models_registered_in_metadata(self) -> None:
        import app.models  # noqa: F401
        from app.core.database import Base

        for t in ("kb_spaces", "kb_documents", "kb_collab_states", "kb_document_revisions"):
            self.assertIn(t, Base.metadata.tables)


DB_URL = os.environ.get("KB_TEST_DATABASE_URL", "")


@unittest.skipUnless(DB_URL, "未设置 KB_TEST_DATABASE_URL，跳过知识库集成测试")
class TestKnowledgeService(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

        self.engine = create_async_engine(DB_URL)
        self.Session = async_sessionmaker(self.engine, expire_on_commit=False, class_=AsyncSession)
        self.db = self.Session()
        self.tenant = uuid.uuid4()
        self.u1 = await self._user("kb_u1")
        self.u2 = await self._user("kb_u2")

    async def asyncTearDown(self) -> None:
        await self.db.rollback()
        await self.db.close()
        await self.engine.dispose()

    async def _user(self, name: str, **kw):
        from app.models.user import User

        u = User(username=f"{name}_{uuid.uuid4().hex[:6]}", email=f"{uuid.uuid4().hex[:8]}@t.io", hashed_password="x", tenant_id=self.tenant, **kw)
        self.db.add(u)
        await self.db.flush()
        await self.db.refresh(u, attribute_names=["groups"])
        return u

    async def _team_space(self):
        from app.modules.knowledge import service as svc

        return await svc.create_space(self.db, self.u1, {"name": "团队A", "space_type": "global"})

    async def test_personal_space_private(self) -> None:
        from app.modules.knowledge import service as svc
        from app.modules.knowledge.permissions import resolve_space_role

        sp = await svc.ensure_personal_space(self.db, self.u1)
        self.assertEqual(await resolve_space_role(self.db, self.u1, sp), "space_admin")
        self.assertIsNone(await resolve_space_role(self.db, self.u2, sp))
        with self.assertRaises(Exception):
            await svc.get_space(self.db, self.u2, sp.id)

    async def test_global_default_commenter_cannot_create_and_draft_hidden(self) -> None:
        from fastapi import HTTPException

        from app.modules.knowledge import service as svc

        sp = await self._team_space()
        # u2 默认 commenter：只读可评，不可新建
        _, role = await svc.get_space(self.db, self.u2, sp.id)
        self.assertEqual(role, "commenter")
        with self.assertRaises(HTTPException) as cm:
            await svc.create_doc(self.db, self.u2, sp, None, "越权")
        self.assertEqual(cm.exception.status_code, 403)
        # 团队初稿：仅 editor+ 可见
        doc = await svc.create_doc(self.db, self.u1, sp, None, "初稿")
        with self.assertRaises(HTTPException):
            await svc.get_doc(self.db, self.u2, doc.id)
        tree_u2 = await svc.build_tree(self.db, self.u2, sp.id)
        self.assertFalse(any(n["id"] == str(doc.id) for n in tree_u2["nodes"]))
        tree_u1 = await svc.build_tree(self.db, self.u1, sp.id)
        self.assertTrue(any(n["id"] == str(doc.id) for n in tree_u1["nodes"]))

    async def test_auto_publish_search_and_merge(self) -> None:
        from app.modules.knowledge import service as svc

        sp = await self._team_space()
        doc = await svc.create_doc(self.db, self.u1, sp, None, "接口规范")
        # 未发布：不可被检索
        r = await svc.save_draft(self.db, self.u1, doc.id, title=None, content_json=DOC)
        self.assertFalse(r["published"])
        self.assertEqual(await svc.search_docs(self.db, self.u1, "接口"), [])
        # 退出编辑（finalize）→ auto 模式自动发布
        r = await svc.save_draft(self.db, self.u1, doc.id, title="接口规范", content_json=DOC, finalize=True)
        self.assertTrue(r["published"])
        self.assertEqual(r["version_no"], 1)
        hits = await svc.search_docs(self.db, self.u1, "接口")  # 2 字中文短词
        self.assertEqual([h["id"] for h in hits], [str(doc.id)])
        # 另一读者（commenter）同样可检索已发布文档
        self.assertEqual(len(await svc.search_docs(self.db, self.u2, "鉴权")), 1)
        # 同作者 10 分钟内再次自动发布 → 合并为同一版本
        r2 = await svc.save_draft(self.db, self.u1, doc.id, title="接口规范 v2", content_json=DOC, finalize=True)
        self.assertEqual(r2["version_no"], 1)
        self.assertEqual(len(await svc.list_revisions(self.db, self.u1, doc.id)), 1)

    async def test_manual_mode_publish_discard_revert_diff(self) -> None:
        from app.modules.knowledge import service as svc

        sp = await self._team_space()
        await svc.update_space(self.db, self.u1, sp.id, {"default_publish_mode": "manual"})
        doc = await svc.create_doc(self.db, self.u1, sp, None, "规范")
        r = await svc.save_draft(self.db, self.u1, doc.id, title=None, content_json=DOC, finalize=True)
        self.assertFalse(r["published"])  # manual：finalize 不自动发布
        pub = await svc.publish_document(self.db, self.u1, doc.id, change_summary="首发")
        self.assertEqual(pub["version_no"], 1)
        v2_doc = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "全新内容"}]}]}
        await svc.save_draft(self.db, self.u1, doc.id, title=None, content_json=v2_doc)
        d = await svc.diff_revisions(self.db, self.u1, doc.id, 1, None)
        self.assertGreater(d["added"], 0)
        self.assertGreater(d["removed"], 0)
        dis = await svc.discard_draft(self.db, self.u1, doc.id)
        self.assertEqual(dis["collab_epoch"], 2)
        read = await svc.read_document(self.db, self.u1, doc.id)
        self.assertIsNone(read["draft"])
        # 发布 v2 后回滚到 v1 → 追加 v3，不抹除历史
        await svc.save_draft(self.db, self.u1, doc.id, title=None, content_json=v2_doc)
        await svc.publish_document(self.db, self.u1, doc.id)
        rv = await svc.revert_to_revision(self.db, self.u1, doc.id, 1)
        self.assertEqual(rv["version_no"], 3)
        self.assertEqual(len(await svc.list_revisions(self.db, self.u1, doc.id)), 3)
        # 旧代次客户端保存被拒绝（防反扑）
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as cm:
            await svc.save_draft(self.db, self.u1, doc.id, title=None, content_json=v2_doc, base_epoch=1)
        self.assertEqual(cm.exception.status_code, 409)

    async def test_move_cycle_guard_and_path_rewrite(self) -> None:
        from fastapi import HTTPException

        from app.modules.knowledge import service as svc

        sp = await self._team_space()
        a = await svc.create_doc(self.db, self.u1, sp, None, "A", "folder")
        b = await svc.create_doc(self.db, self.u1, sp, a.id, "B", "folder")
        c = await svc.create_doc(self.db, self.u1, sp, b.id, "C", "doc")
        with self.assertRaises(HTTPException) as cm:
            await svc.move_doc(self.db, self.u1, a.id, c.id, None)
        self.assertEqual(cm.exception.status_code, 400)
        root = await svc.create_doc(self.db, self.u1, sp, None, "Root", "folder")
        await svc.move_doc(self.db, self.u1, b.id, root.id, None)
        await self.db.refresh(c)
        self.assertEqual(c.materialized_path, f"/{root.id}/{b.id}/")

    async def test_trash_subtree_restore_and_orphan(self) -> None:
        from app.modules.knowledge import service as svc

        sp = await self._team_space()
        a = await svc.create_doc(self.db, self.u1, sp, None, "A", "folder")
        b = await svc.create_doc(self.db, self.u1, sp, a.id, "B", "doc")
        self.assertEqual(await svc.soft_delete_doc(self.db, self.u1, a.id), 2)
        self.assertEqual(len(await svc.list_trash(self.db, self.u1, sp.id)), 2)
        # 单篇恢复：原父目录已删 → 挂回根目录
        restored = await svc.restore_doc(self.db, self.u1, b.id)
        self.assertIsNone(restored.parent_id)
        self.assertEqual(restored.materialized_path, "/")

    async def test_member_grant_max_role_and_editor_delete_limit(self) -> None:
        from fastapi import HTTPException

        from app.modules.knowledge import service as svc

        sp = await self._team_space()
        await svc.set_member(self.db, self.u1, sp.id, {"subject_type": "user", "subject_id": self.u2.id, "role": "editor"})
        _, role = await svc.get_space(self.db, self.u2, sp.id)
        self.assertEqual(role, "editor")
        d1 = await svc.create_doc(self.db, self.u1, sp, None, "u1的文档")
        with self.assertRaises(HTTPException) as cm:  # editor 不可删他人文档
            await svc.soft_delete_doc(self.db, self.u2, d1.id)
        self.assertEqual(cm.exception.status_code, 403)
        with self.assertRaises(HTTPException):  # editor 不可改空间授权
            await svc.set_member(self.db, self.u2, sp.id, {"subject_type": "user", "subject_id": self.u2.id, "role": "space_admin"})

    async def test_project_space_lazy_init_and_role_mapping(self) -> None:
        from fastapi import HTTPException

        from app.models.project import Project
        from app.modules.knowledge import service as svc

        proj = Project(name="天枢项目", code=f"kb-{uuid.uuid4().hex[:6]}", tenant_id=self.tenant, visibility="open")
        self.db.add(proj)
        await self.db.flush()
        sp = await svc.ensure_project_space(self.db, self.u1, proj.id)
        self.assertEqual(sp.space_type, "project")
        # 幂等：再次进入返回同一空间
        sp_again = await svc.ensure_project_space(self.db, self.u2, proj.id)
        self.assertEqual(sp.id, sp_again.id)
        tree = await svc.build_tree(self.db, self.u1, sp.id)
        self.assertEqual([n["title"] for n in tree["nodes"]], list(svc.DEFAULT_PROJECT_FOLDERS))
        # open 项目：非成员开放协作模式下可见（按 projects 联动角色），且不是个人空间越权
        _, role = await svc.get_space(self.db, self.u2, sp.id)
        self.assertIn(role, ("commenter", "editor"))
        # 不存在的项目 → 404/403，不创建空间
        with self.assertRaises(HTTPException):
            await svc.ensure_project_space(self.db, self.u1, uuid.uuid4())

    async def test_wiki_provider_fail_closed(self) -> None:
        from app.modules.knowledge import service as svc
        from app.modules.knowledge.ai_adapter import _filter_visible_wiki

        personal = await svc.ensure_personal_space(self.db, self.u1)
        doc = await svc.create_doc(self.db, self.u1, personal, None, "私人笔记")
        await svc.save_draft(self.db, self.u1, doc.id, title=None, content_json=DOC, finalize=True)
        self.assertEqual(await _filter_visible_wiki(self.db, self.u1, [str(doc.id)]), {str(doc.id)})
        self.assertEqual(await _filter_visible_wiki(self.db, self.u2, [str(doc.id)]), set())
        self.assertEqual(await _filter_visible_wiki(self.db, self.u1, ["not-a-uuid"]), set())


if __name__ == "__main__":
    unittest.main()
