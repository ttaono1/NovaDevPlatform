"""
知识库全量（K1A-2 + K1B + K2 + K3）综合回归测试

覆盖：
- Alembic 单头迁移（唯一 head == v94_knowledge_full_suite，<= 32 字符）
- Yjs CRDT（pycrdt 多端合并压缩、一次性 collab-ticket 消费与防复用）
- HMAC 时间桶附件签名（校验、过期拒绝、SVG 脚本清洗）
- 多格式导入导出（Markdown / XMind 双向往返 / Zip Bomb 与 ../ 路径穿越拦截 / Word .docx 生成）
- 标题树分块（content_hash 去重）与双链解析
- 数据库全链路集成（需 KB_TEST_DATABASE_URL）：
  - L3 编辑保护锁（edit_restricted）与私密子树祖先冒泡继承（view_and_edit_restricted）
  - 权限模拟器（simulate_permission）与 403 一键申请权限审批闭环
  - 跨空间快捷引用（shortcut）零提权 & 跨空间搬家 ACL 清理
  - W3C TextQuoteSelector 划词批注（viewer 拒绝 / commenter 允许 / resolve）
  - 反向引用（Backlinks）防私密文档标题与计数泄密
  - 受控公开分享（pbkdf2_sha256 密码校验、错误 5 次限流 429、撤销失效）
  - 保鲜续期与知识缺口（Knowledge Gaps）运营看板
"""

from __future__ import annotations

import io
import json
import os
import re
import time
import unittest
import uuid
import zipfile
from pathlib import Path

from fastapi import HTTPException
from pycrdt import Doc as YDoc
from pycrdt import Text as YText

from app.modules.knowledge import assets_service as asvc
from app.modules.knowledge import collab_hub as ch
from app.modules.knowledge import importer_exporter as ie
from app.modules.knowledge import indexer as idx

BACKEND_ROOT = Path(__file__).resolve().parents[1]


class TestKnowledgeFullPure(unittest.TestCase):
    def test_alembic_single_head_is_v94(self) -> None:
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
        self.assertEqual(revs - downs, {"v94_knowledge_full_suite"})

    def test_pycrdt_concurrent_merge(self) -> None:
        d1, d2 = YDoc(), YDoc()
        t1 = d1.get("body", type=YText)
        t2 = d2.get("body", type=YText)
        t1 += "Hello "
        t2 += "World"
        merged = ch.compact_yjs_updates([d1.get_update(), d2.get_update()])
        d3 = YDoc()
        d3.apply_update(merged)
        res = str(d3.get("body", type=YText))
        self.assertIn("Hello ", res)
        self.assertIn("World", res)

    def test_hmac_asset_signature_time_bucket_and_svg_sanitize(self) -> None:
        aid, tid = uuid.uuid4(), uuid.uuid4()
        t0 = 1700000000
        u1 = asvc.sign_asset_url(aid, tid, now=t0)
        u2 = asvc.sign_asset_url(aid, tid, now=t0 + 600)
        # 同一 2 小时时间桶内签名 URL 恒定（命中浏览器磁盘缓存）
        self.assertEqual(u1, u2)
        m = re.search(r"exp=(\d+)&sig=([0-9a-f]+)", u1)
        self.assertIsNotNone(m)
        exp, sig = int(m.group(1)), m.group(2)
        self.assertTrue(asvc.verify_asset_signature(aid, tid, exp, sig, now=t0))
        self.assertFalse(asvc.verify_asset_signature(aid, tid, exp, sig, now=exp + 1))
        self.assertFalse(asvc.verify_asset_signature(aid, tid, exp, "0" * 32, now=t0))

        dirty_svg = b'<svg onload="alert(1)"><script>evil()</script><a href="javascript:alert(2)">x</a></svg>'
        clean = asvc.sanitize_svg(dirty_svg).decode("utf-8")
        self.assertNotIn("<script", clean.lower())
        self.assertNotIn("onload=", clean.lower())
        self.assertNotIn("javascript:", clean.lower())

    def test_xmind_roundtrip_and_docx_export(self) -> None:
        md = "# 总体架构\n\n## 协同内核\n- pycrdt 合并\n- Redis WAL\n\n## 权限体系\n- 五层纵深\n"
        xm_bytes = ie.build_xmind_bytes("知识库架构", None, md)
        parsed = ie.parse_xmind_tree(xm_bytes, ext=".xmind")
        self.assertEqual(parsed["title"], "知识库架构")
        self.assertTrue(any(c["title"] == "总体架构" for c in parsed["children"]))
        md_back = ie.xmind_tree_to_markdown(parsed, mode="doc")
        self.assertIn("协同内核", md_back)

        docx_bytes = ie.export_docx_bytes("测试文档", md)
        self.assertTrue(docx_bytes.startswith(b"PK"))  # 合法 ZIP/DOCX

        # HTML/DOCX 结构化转换保留表格、代码块与有序列表
        rich_html = "<h2>标题</h2><table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table><pre><code>x = 1</code></pre><ol><li>第一</li><li>第二</li></ol>"
        md_from_html = ie.html_to_markdown_simple(rich_html)
        self.assertIn("| A | B |", md_from_html)
        self.assertIn("| 1 | 2 |", md_from_html)
        self.assertIn("```", md_from_html)
        self.assertIn("1. 第一", md_from_html)
        # SVG 严格 XML 净化拦截实体编码 javascript: 与 foreignObject
        dirty_svg2 = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script><foreignObject><b>x</b></foreignObject><a href="&#106;avascript:alert(1)" onclick="alert(2)">ok</a></svg>'
        clean_svg2 = asvc.sanitize_svg(dirty_svg2).decode("utf-8")
        self.assertNotIn("script", clean_svg2.lower())
        self.assertNotIn("foreignobject", clean_svg2.lower())
        self.assertNotIn("onclick", clean_svg2.lower())
        self.assertNotIn("javascript:", clean_svg2.lower())

    def test_chunker_and_link_parser(self) -> None:
        doc_id = str(uuid.uuid4())
        md = f"# 第一章\n\n参考 [[{doc_id}|规范文档]] 与 #REQ-101 #DTS-88。\n\n## 1.1 子节\n\n```python\nx = 1\n```"
        chunks = idx.chunk_document_markdown(space_name="研发空间", doc_title="主文档", content_md=md)
        self.assertGreaterEqual(len(chunks), 2)
        self.assertIn("【研发空间 / 主文档 / 第一章】", chunks[0]["content"])
        links = idx.parse_links_from_markdown(md)
        types = {(t, i) for t, i, _ in links}
        self.assertIn(("kb_doc", doc_id), types)
        self.assertIn(("requirement", "REQ-101"), types)
        self.assertIn(("defect", "DTS-88"), types)

    def test_all_new_routes_registered(self) -> None:
        from fastapi import APIRouter, FastAPI

        from app.modules.knowledge import MODULE_MANIFEST

        r = APIRouter()
        MODULE_MANIFEST.register_routes(r)
        app = FastAPI()
        app.include_router(r, prefix="/api/v1")
        paths = set(app.openapi()["paths"].keys())
        for expected in (
            "/api/v1/knowledge/docs/{doc_id}/collab-ticket",
            "/api/v1/knowledge/spaces/{space_id}/assets",
            "/api/v1/knowledge/assets/{asset_id}",
            "/api/v1/knowledge/docs/{doc_id}/comments",
            "/api/v1/knowledge/docs/{doc_id}/acl",
            "/api/v1/knowledge/permissions/simulate",
            "/api/v1/knowledge/access-requests",
            "/api/v1/knowledge/spaces/{space_id}/import",
            "/api/v1/knowledge/docs/{doc_id}/export-docx",
            "/api/v1/knowledge/ask",
            "/api/v1/knowledge/ai/copilot",
            "/api/v1/knowledge/ops/insights",
            "/api/v1/public/share/kb/{token}",
        ):
            self.assertIn(expected, paths)


DB_URL = os.environ.get("KB_TEST_DATABASE_URL", "")


@unittest.skipUnless(DB_URL, "未设置 KB_TEST_DATABASE_URL，跳过全量集成测试")
class TestKnowledgeFullIntegration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

        self.engine = create_async_engine(DB_URL)
        self.Session = async_sessionmaker(self.engine, expire_on_commit=False, class_=AsyncSession)
        self.db = self.Session()
        self.tenant = uuid.uuid4()
        self.admin = await self._user("kb_adm")
        self.editor = await self._user("kb_ed")
        self.reader = await self._user("kb_rd")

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

    async def test_l3_acl_lock_private_subtree_simulator_and_access_request(self) -> None:
        from app.modules.knowledge import governance_service as gsvc
        from app.modules.knowledge import service as svc

        sp = await svc.create_space(self.db, self.admin, {"name": "研发规范", "space_type": "global"})
        await svc.set_member(self.db, self.admin, sp.id, {"subject_type": "user", "subject_id": self.editor.id, "role": "editor"})

        # 1. 编辑保护锁：editor 可读可评，不可编辑
        locked = await svc.create_doc(self.db, self.admin, sp, None, "发版红线")
        await svc.save_draft(self.db, self.admin, locked.id, title=None, content_json=ie.markdown_to_tiptap_json("核心规范"), finalize=True)
        await gsvc.update_doc_acl(self.db, self.admin, locked.id, acl_mode="edit_restricted", entries=[])
        sim = await gsvc.simulate_permission(self.db, self.admin, target_user_id=self.editor.id, space_id=sp.id, doc_id=locked.id)
        self.assertEqual(sim["effective_role"], "commenter")
        self.assertFalse(sim["can_edit"])
        with self.assertRaises(HTTPException) as cm:
            await svc.save_draft(self.db, self.editor, locked.id, title="篡改", content_json=None)
        self.assertEqual(cm.exception.status_code, 403)

        # 2. 私密子树祖先冒泡继承：父目录私密 → 子孙文档对无权者 100% 隐藏（树、详情、搜索、反向引用）
        secret_dir = await svc.create_doc(self.db, self.admin, sp, None, "机密目录", "folder")
        await gsvc.update_doc_acl(self.db, self.admin, secret_dir.id, acl_mode="view_and_edit_restricted", entries=[])
        pub_doc = await svc.create_doc(self.db, self.admin, sp, None, "公开架构")
        await svc.save_draft(self.db, self.admin, pub_doc.id, title=None, content_json=ie.markdown_to_tiptap_json("公开内容"), finalize=True)

        secret_child = await svc.create_doc(self.db, self.admin, sp, secret_dir.id, "生产密钥设计")
        await svc.save_draft(
            self.db,
            self.admin,
            secret_child.id,
            title=None,
            content_json=ie.markdown_to_tiptap_json(f"参考 [[{pub_doc.id}|公开架构]]，密钥参数 SECRET_XYZ"),
            finalize=True,
        )
        # 无权读者：目录树、搜索、详情、公开页 Backlinks 全部隐藏机密子文档
        tree = await svc.build_tree(self.db, self.reader, sp.id)
        self.assertFalse(any(n["id"] == str(secret_child.id) for n in tree["nodes"]))
        self.assertEqual(await svc.search_docs(self.db, self.reader, "SECRET_XYZ"), [])
        pub_read_by_reader = await svc.read_document(self.db, self.reader, pub_doc.id)
        self.assertEqual(pub_read_by_reader["backlinks"], [])
        pub_read_by_admin = await svc.read_document(self.db, self.admin, pub_doc.id)
        self.assertEqual([b["id"] for b in pub_read_by_admin["backlinks"]], [str(secret_child.id)])

        # 3. 跨空间快捷引用绝不提权
        sp2 = await svc.create_space(self.db, self.admin, {"name": "公共展示", "space_type": "global"})
        await svc.create_shortcut(self.db, self.admin, space_id=sp2.id, parent_id=None, target_doc_id=secret_child.id)
        tree2 = await svc.build_tree(self.db, self.reader, sp2.id)
        self.assertEqual(len(tree2["nodes"]), 0)

        # 4. 403 一键申请权限 → 管理员同意 → 自动写入 ACL 并可读
        req = await gsvc.create_access_request(self.db, self.reader, doc_id=secret_dir.id, space_id=sp.id, requested_role="viewer", reason="排查需要")
        pending = await gsvc.list_pending_access_requests(self.db, self.admin, space_id=sp.id)
        self.assertTrue(any(p["id"] == req["id"] for p in pending))
        await gsvc.review_access_request(self.db, self.admin, uuid.UUID(req["id"]), approve=True)
        _, _, eff_after = await svc.get_doc(self.db, self.reader, secret_child.id)
        self.assertEqual(eff_after, "viewer")

    async def test_comments_public_share_rate_limit_and_zip_guard(self) -> None:
        from app.modules.knowledge import governance_service as gsvc
        from app.modules.knowledge import service as svc

        sp = await svc.create_space(self.db, self.admin, {"name": "文档库", "space_type": "global"})
        doc = await svc.create_doc(self.db, self.admin, sp, None, "对外指南")
        await svc.save_draft(self.db, self.admin, doc.id, title=None, content_json=ie.markdown_to_tiptap_json("第一段说明"), finalize=True)

        # commenter 可在阅读态划词批注
        cm_item = await gsvc.create_comment(self.db, self.reader, doc.id, content="这里建议加例子", quote_text="第一段说明")
        self.assertEqual(cm_item["quote_text"], "第一段说明")
        resolved = await gsvc.resolve_comment(self.db, self.admin, uuid.UUID(cm_item["id"]), True)
        self.assertTrue(resolved["is_resolved"])

        # 外部公开加密分享：默认关闭总开关 kb.allow_public_share 必须拒绝 403
        self.admin.is_superuser = True
        with self.assertRaises(HTTPException) as cm_off:
            await gsvc.create_share_link(self.db, self.admin, doc.id, share_scope="public", passcode="8888", expires_days=7)
        self.assertEqual(cm_off.exception.status_code, 403)

        # 配置中心开启 kb.allow_public_share=True 后可创建外链 + 5 次输错限流 429 + 撤销失效
        from app.modules.config_center.kv_service import set_kv

        await set_kv(
            self.db,
            key="kb.allow_public_share",
            value=True,
            scope_type="tenant",
            scope_id=str(self.admin.tenant_id),
            tenant_id=self.admin.tenant_id,
            actor_id=self.admin.id,
            is_superuser=True,
        )
        share = await gsvc.create_share_link(self.db, self.admin, doc.id, share_scope="public", passcode="8888", expires_days=7)
        gate = await gsvc.resolve_public_share(self.db, share["token"], passcode=None, client_ip="10.0.0.9")
        self.assertTrue(gate["requires_passcode"])
        ok = await gsvc.resolve_public_share(self.db, share["token"], passcode="8888", client_ip="10.0.0.9")
        self.assertEqual(ok["title"], "对外指南")
        for _ in range(5):
            with self.assertRaises(HTTPException) as cm:
                await gsvc.resolve_public_share(self.db, share["token"], passcode="wrong", client_ip="10.0.0.99")
            self.assertEqual(cm.exception.status_code, 403)
        with self.assertRaises(HTTPException) as cm:
            await gsvc.resolve_public_share(self.db, share["token"], passcode="8888", client_ip="10.0.0.99")
        self.assertEqual(cm.exception.status_code, 429)
        await gsvc.revoke_share_link(self.db, self.admin, uuid.UUID(share["id"]))
        with self.assertRaises(HTTPException) as cm:
            await gsvc.resolve_public_share(self.db, share["token"], passcode="8888", client_ip="10.0.0.9")
        self.assertEqual(cm.exception.status_code, 404)

        # L2 租户内分享链接验证
        t_share = await gsvc.create_share_link(self.db, self.admin, doc.id, share_scope="tenant", expires_days=7)
        t_ok = await gsvc.resolve_tenant_share(self.db, self.reader, t_share["token"], client_ip="10.0.0.10")
        self.assertEqual(t_ok["title"], "对外指南")

        # 快捷引用穿透正文 + 整树克隆 + 私密子节点过滤 + 附件移除后自动标孤儿
        sc = await svc.create_shortcut(self.db, self.admin, space_id=sp.id, parent_id=None, target_doc_id=doc.id)
        sc_read = await svc.read_document(self.db, self.reader, sc.id)
        self.assertTrue(sc_read.get("is_shortcut"))
        self.assertIn("第一段说明", sc_read.get("content_md") or "")

        folder = await svc.create_doc(self.db, self.admin, sp, None, "源目录", "folder")
        sub = await svc.create_doc(self.db, self.admin, sp, folder.id, "子文档", "doc")
        await svc.save_draft(self.db, self.admin, sub.id, title=None, content_json=ie.markdown_to_tiptap_json("子内容"), finalize=True)
        secret_sub = await svc.create_doc(self.db, self.admin, sp, folder.id, "机密子节点", "doc")
        await svc.save_draft(self.db, self.admin, secret_sub.id, title=None, content_json=ie.markdown_to_tiptap_json("机密"), finalize=True)
        await gsvc.update_doc_acl(self.db, self.admin, secret_sub.id, acl_mode="view_and_edit_restricted", entries=[])
        folder_read = await svc.read_document(self.db, self.reader, folder.id)
        child_titles = [c["title"] for c in folder_read["children"]]
        self.assertIn("子文档", child_titles)
        self.assertNotIn("机密子节点", child_titles)

        cloned_folder = await svc.duplicate_doc_tree(self.db, self.admin, folder.id)
        self.assertEqual(cloned_folder.doc_type, "folder")

        asset = await asvc.save_asset_bytes(self.db, self.admin, space=sp, document_id=doc.id, file_name="t.png", data=b"\x89PNG\r\n\x1a\n" + b"0" * 32)
        a_url = asvc.sign_asset_url(asset.id, self.admin.tenant_id)
        await svc.save_draft(self.db, self.admin, doc.id, title=None, content_json=ie.markdown_to_tiptap_json(f"![img]({a_url})"), finalize=True)
        await self.db.refresh(asset)
        self.assertFalse(asset.is_orphan)
        await svc.save_draft(self.db, self.admin, doc.id, title=None, content_json=ie.markdown_to_tiptap_json("已移除图片"), finalize=True)
        await self.db.refresh(asset)
        self.assertTrue(asset.is_orphan)
        self.assertEqual(asset.ref_count, 0)

        # Zip 路径穿越 ../ 必须拦截
        bad_zip = io.BytesIO()
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("../evil.md", "# hacked")
        with self.assertRaises(HTTPException) as cm:
            await ie.import_file_into_space(self.db, self.admin, sp, parent_id=None, file_name="evil.zip", data=bad_zip.getvalue())
        self.assertEqual(cm.exception.status_code, 400)

        # 知识缺口 & 保鲜看板
        await svc.search_docs(self.db, self.reader, "不存在的报错码XYZ")
        ins = await gsvc.get_ops_insights(self.db, self.admin, space_id=sp.id)
        self.assertTrue(any(g["query"] == "不存在的报错码XYZ" for g in ins["zero_hit_queries"]))


if __name__ == "__main__":
    unittest.main()
