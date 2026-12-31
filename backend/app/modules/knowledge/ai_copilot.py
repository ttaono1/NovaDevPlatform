"""
知识库 AI 副驾驶、Grounded Ask Knowledge 问答与代码仓只读镜像同步（K2 + K3）
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.modules.knowledge import content as kc
from app.modules.knowledge import importer_exporter as ie
from app.modules.knowledge import indexer as idx
from app.modules.knowledge.models import KbCollabState, KbDocument, KbSpace

logger = logging.getLogger(__name__)


async def _call_platform_llm(user: User, system_prompt: str, user_prompt: str, *, source: str) -> str | None:
    try:
        from app.core.module_registry import module_registry

        if not module_registry.is_enabled("ai_platform"):
            return None
        from app.modules.ai_platform.facade import ai_service

        res = await ai_service.complete(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            model="default",
            temperature=0.3,
            max_tokens=2048,
            user_id=user.id,
            tenant_id=user.tenant_id,
            source=source,
        )
        return (res.content or "").strip() or None
    except Exception as exc:
        logger.info("Knowledge LLM call fallback (%s): %s", source, exc)
        return None


async def ask_knowledge(
    db: AsyncSession,
    user: User,
    question: str,
    *,
    space_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Grounded Ask Knowledge：基于五层权限过滤切片生成带 [1][2] 精确引用的回答"""
    q = (question or "").strip()
    if not q:
        return {"answer": "", "citations": [], "missing_knowledge": True}

    chunks = await idx.hybrid_search_chunks(db, user, q, space_id=space_id, project_id=project_id, limit=6)
    citations = [
        {
            "index": i + 1,
            "document_id": c["document_id"],
            "title": c["title"],
            "space_name": c["space_name"],
            "heading_path": c["heading_path"],
            "snippet": c["snippet"][:260],
            "url_path": c["url_path"],
        }
        for i, c in enumerate(chunks)
    ]
    if not chunks:
        return {
            "answer": f"知识库中暂未检索到与「{q}」直接相关的已发布文档。您可以点击下方按钮立即新建一篇此主题文档来补齐知识缺口。",
            "citations": [],
            "missing_knowledge": True,
        }

    ctx = "\n\n".join(f"[{i+1}] 文档《{c['title']}》（章节：{c['heading_path'] or '正文'}）\n{c['snippet']}" for i, c in enumerate(chunks))
    sys_prompt = (
        "你是 NovaDev 企业知识库问答助手。严格根据提供的参考片段回答用户问题，"
        "在关键结论后用 [1]、[2] 标注引用来源编号；不要编造参考资料中不存在的信息。"
    )
    answer = await _call_platform_llm(user, sys_prompt, f"问题：{q}\n\n参考片段：\n{ctx}", source="knowledge_qa")
    if not answer:
        # 未配置大模型时降级返回结构化引用摘要，保证功能 100% 可用
        bullets = "\n".join(f"- **[{c['index']}] {c['title']}**（{c['heading_path'] or '正文'}）：{c['snippet'][:140]}…" for c in citations[:4])
        answer = f"当前未配置在线大模型，已为您定位到以下高相关知识片段：\n\n{bullets}"
    return {"answer": answer, "citations": citations, "missing_knowledge": False}


async def run_editor_copilot(
    user: User,
    *,
    action: str,
    text: str,
    instruction: str | None = None,
) -> dict[str, Any]:
    """编辑器内嵌 /ai 副驾驶：beautify / summarize / mermaid / extract_todos"""
    raw = (text or "").strip()
    if action == "beautify":
        sys_p = "你是资深技术文档排版助手。请将用户杂乱的笔记/速记整理为结构清晰、层次分明的 Markdown（含 H2 标题、要点列表、表格或待办），保留全部原始事实，直接输出整理后的 Markdown。"
        out = await _call_platform_llm(user, sys_p, f"额外要求：{instruction or '无'}\n\n原始内容：\n{raw}", source="knowledge_copilot")
        if not out:
            lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
            out = "## 核心要点\n\n" + "\n".join(f"- {l.lstrip('-• ')}" for l in lines)
        return {"action": action, "markdown": out}

    if action == "summarize":
        sys_p = "请将下面文档提炼为 120 字以内的中文摘要，并给出 3~5 个简短标签，以 JSON 格式返回：{\"summary\":\"...\",\"tags\":[\"...\"]}。"
        out = await _call_platform_llm(user, sys_p, raw[:4000], source="knowledge_copilot")
        summary = kc.make_summary(raw, 150)
        tags: list[str] = []
        if out:
            m = re.search(r"\{.*\}", out, re.S)
            if m:
                try:
                    import json

                    parsed = json.loads(m.group(0))
                    summary = str(parsed.get("summary") or summary)[:300]
                    tags = [str(t)[:24] for t in (parsed.get("tags") or [])[:5]]
                except Exception:
                    summary = out[:300]
            else:
                summary = out[:300]
        return {"action": action, "summary": summary, "tags": tags}

    if action == "mermaid":
        sys_p = "请根据用户描述生成合法的 Mermaid 图表代码（flowchart TD 或 sequenceDiagram）。仅输出 Mermaid 源码本身，不要包裹 markdown 围栏。"
        out = await _call_platform_llm(user, sys_p, f"{instruction or raw}", source="knowledge_copilot")
        if not out:
            out = "flowchart TD\n    A[开始] --> B[核心处理]\n    B --> C[结果验收]"
        out = re.sub(r"^```mermaid\s*|\s*```$", "", out.strip(), flags=re.I)
        return {"action": action, "mermaid": out, "markdown": f"```mermaid\n{out}\n```"}

    if action == "extract_todos":
        todos: list[str] = []
        for ln in raw.splitlines():
            m = re.match(r"^\s*[-*]\s*\[[ ]\]\s*(.+)$", ln)
            if m:
                todos.append(m.group(1).strip())
        if not todos:
            out = await _call_platform_llm(
                user,
                "从下方会议纪要或文档中提取可执行行动项（Todo），每行输出一条纯文本，最多 10 条。",
                raw[:4000],
                source="knowledge_copilot",
            )
            if out:
                todos = [re.sub(r"^[\-\*\d\.\s]+", "", x).strip() for x in out.splitlines() if x.strip()][:10]
        return {"action": action, "todos": todos}

    return {"action": action, "markdown": raw}


async def sync_code_repo_docs_to_space(
    db: AsyncSession,
    user: User,
    space: KbSpace,
    repo_id: uuid.UUID,
) -> dict[str, Any]:
    """将已绑定代码仓的 README.md 与 docs/**/*.md 镜像同步为项目知识空间只读文档（可批注评论、不可篡改）"""
    from app.modules.ai_platform.code_repo.service import get_code_repo_dir, require_visible_code_repo
    from app.modules.knowledge import service as svc
    from app.modules.knowledge.collab_hub import collab_hub

    repo = await require_visible_code_repo(db, user, repo_id)
    rdir = get_code_repo_dir(repo.id)
    if not rdir.is_dir():
        return {"synced": 0, "message": "代码仓尚未拉取至本地，请先在代码仓面板执行同步"}

    md_files: list[tuple[str, str]] = []
    readme = rdir / "README.md"
    if readme.is_file():
        md_files.append(("README.md", readme.read_text(encoding="utf-8", errors="ignore")))
    docs_dir = rdir / "docs"
    if docs_dir.is_dir():
        for p in sorted(docs_dir.rglob("*.md"))[:40]:
            rel = p.relative_to(rdir).as_posix()
            md_files.append((rel, p.read_text(encoding="utf-8", errors="ignore")))

    # 创建/查找镜像根目录
    root_folder = (
        await db.execute(
            select(KbDocument).where(
                KbDocument.space_id == space.id,
                KbDocument.doc_type == "folder",
                KbDocument.source_type == "git_repo",
                KbDocument.source_ref == f"repo:{repo.id}",
                KbDocument.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if not root_folder:
        root_folder = await svc.create_doc(
            db, user, space, None, f"📦 代码仓文档 · {repo.name}", "folder", source_type="git_repo", source_ref=f"repo:{repo.id}"
        )

    synced = 0
    for rel, raw_md in md_files:
        sref = f"{repo.id}:{rel}"
        doc = (
            await db.execute(
                select(KbDocument).where(
                    KbDocument.space_id == space.id,
                    KbDocument.source_type == "git_repo",
                    KbDocument.source_ref == sref,
                    KbDocument.is_deleted.is_(False),
                )
            )
        ).scalars().first()
        title = f"{repo.name} / {rel}"
        doc_json = ie.markdown_to_tiptap_json(raw_md)
        if not doc:
            doc = await svc.create_doc(db, user, space, root_folder.id, title, "doc", source_type="git_repo", source_ref=sref)
        await svc._publish_content(db, user, doc, space, doc_json, title=title, summary_note=f"Git 镜像同步 ({repo.branch})", auto=True)
        st = await svc._get_state(db, doc)
        if st is None:
            st = KbCollabState(tenant_id=user.tenant_id, document_id=doc.id, collab_epoch=2)
            db.add(st)
        else:
            st.yjs_state = None
            st.draft_title = None
            st.draft_content_json = None
            st.draft_content_md = None
            st.collab_epoch = (st.collab_epoch or 1) + 1
        await db.flush()
        await collab_hub.broadcast_epoch_reset(doc.id, st.collab_epoch)
        synced += 1
    return {"synced": synced, "repo_name": repo.name, "folder_id": str(root_folder.id)}


async def create_tasks_from_todos(
    db: AsyncSession,
    user: User,
    *,
    doc: KbDocument,
    space: KbSpace,
    todos: list[str],
    project_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """将会议纪要/文档中提取的 Todo 行动项一键批量转为 wi_tasks 研发任务"""
    target_pid = project_id or space.project_id
    if not target_pid:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail="当前空间未绑定项目，请先指定目标项目后再转研发任务")
    try:
        from app.core.module_registry import module_registry

        if not module_registry.is_enabled("work_items"):
            raise RuntimeError("disabled")
        from app.modules.work_items.facade import create_requirement_or_task_via_facade
    except Exception as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail="工作项模块未启用，无法转为研发任务") from exc

    created: list[dict[str, Any]] = []
    for raw in todos[:20]:
        t = (raw or "").strip()
        if not t:
            continue
        item = await create_requirement_or_task_via_facade(
            db,
            actor=user,
            item_type="task",
            project_id=target_pid,
            title=t[:200],
            description=f"来自知识库文档《{doc.title}》（/knowledge/docs/{doc.id}）提取的行动项",
            auto_commit=False,
        )
        created.append(item)
    return {"created": created, "count": len(created)}
