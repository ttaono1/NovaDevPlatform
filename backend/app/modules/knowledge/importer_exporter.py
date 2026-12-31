"""
多格式高保真导入导出引擎（.md / .docx / .html / .txt / .pdf / .xmind / .opml / .zip）

安全与工程护城河（方案 3.3 / 3.3.5）：
1. XSS 清洗：导入 HTML/Markdown 严格剥离 <script>/<style>/<iframe>/on*/javascript:；
2. Zip 安全：UTF-8 / GBK(cp936) 中文编码自适应，严格拦截 `../` 路径穿越与 Zip Bomb（最多 500 条目、解压上限 200MB）；
3. 原生 XMind 双向：Python 标准库直解/直生标准 .xmind（content.json / XMind 8 content.xml）与 .opml；
4. PDF 双模安全：默认高清原样内嵌（受控资产）+ `pypdf` 文本抽取入索引；
5. Word (.docx) 导出：支持前端直传 Mermaid/脑图 2x PNG 预渲染快路径，自动绘制标题/列表/代码块/表格。
"""

from __future__ import annotations

import base64
import html as html_lib
from html.parser import HTMLParser
import io
import json
import re
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from docx import Document as DocxDocument
from docx.shared import Inches, Pt, RGBColor
from fastapi import HTTPException
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.modules.knowledge import assets_service as asvc
from app.modules.knowledge import content as kc
from app.modules.knowledge.models import KbDocument, KbSpace

MAX_ZIP_ENTRIES = 500
MAX_ZIP_UNCOMPRESSED = 200 * 1024 * 1024  # 200 MB

_HTML_DANGEROUS_BLOCK = re.compile(r"<\s*(script|style|iframe|object|embed|form|template)\b[^>]*>.*?<\s*/\s*\1\s*>", re.I | re.S)
_HTML_SELF_CLOSING_BAD = re.compile(r"<\s*(script|iframe|object|embed|base|meta)\b[^>]*/?\s*>", re.I)
_HTML_ON_ATTR = re.compile(r"\s+on[a-z0-9_\-]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.I)
_HTML_DANGEROUS_URI = re.compile(r"(javascript|vbscript|data\s*:\s*text/html)\s*:", re.I)
_OBSIDIAN_IMG_RE = re.compile(r"!\[\[([^\]|]+)(?:\|[^\]]*)?\]\]")
_OBSIDIAN_LINK_RE = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")
_MD_IMG_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_YAML_FM_RE = re.compile(r"^---\r?\n(.*?)\r?\n---\r?\n?", re.S)


def sanitize_html_fragment(raw: str) -> str:
    s = _HTML_DANGEROUS_BLOCK.sub("", raw or "")
    s = _HTML_SELF_CLOSING_BAD.sub("", s)
    s = _HTML_ON_ATTR.sub("", s)
    # 防止 HTML 实体编码绕过 javascript:（如 &#106;avascript:）
    s = re.sub(
        r"""(href|src|xlink:href)\s*=\s*(["'])(.*?)\2""",
        lambda m: f'{m.group(1)}="blocked:"'
        if _HTML_DANGEROUS_URI.search(re.sub(r"[\x00-\x20]+", "", html_lib.unescape(m.group(3))))
        else m.group(0),
        s,
        flags=re.I | re.S,
    )
    s = _HTML_DANGEROUS_URI.sub("blocked:", s)
    return s


def _extract_frontmatter(text: str) -> tuple[str, dict[str, Any]]:
    """提取 YAML Frontmatter 中的 title / tags，并剥离头部块"""
    m = _YAML_FM_RE.match(text or "")
    if not m:
        return text or "", {}
    fm_raw = m.group(1)
    meta: dict[str, Any] = {}
    for ln in fm_raw.splitlines():
        kv = re.match(r"^\s*([a-zA-Z0-9_\-]+)\s*:\s*(.*)$", ln)
        if not kv:
            continue
        k, v = kv.group(1).lower(), kv.group(2).strip().strip("'\"")
        if k == "title" and v:
            meta["title"] = v[:200]
        elif k == "tags" and v:
            raw_tags = v.strip("[]")
            meta["tags"] = [t.strip().strip("'\"") for t in raw_tags.split(",") if t.strip()][:10]
    return (text or "")[m.end() :], meta


def markdown_to_tiptap_json(md: str) -> dict[str, Any]:
    """轻量可靠 Markdown → TipTap JSON 转换器（支持 H1~H4、代码块、引用/Callout、列表/待办、表格、图片、粗体/代码/链接）"""
    lines = (md or "").replace("\r\n", "\n").split("\n")
    content: list[dict[str, Any]] = []
    i = 0
    n = len(lines)

    def parse_inline(text: str) -> list[dict[str, Any]]:
        if not text:
            return []
        nodes: list[dict[str, Any]] = []
        pattern = re.compile(
            r"(!\[[^\]]*\]\([^)]+\)|\[[^\]]+\]\([^)]+\)|`[^`]+`|\*\*[^*]+\*\*|~~[^~]+~~)"
        )
        pos = 0
        for m in pattern.finditer(text):
            if m.start() > pos:
                nodes.append({"type": "text", "text": text[pos : m.start()]})
            tok = m.group(0)
            if tok.startswith("!["):
                im = re.match(r"!\[([^\]]*)\]\(([^)\s]+)", tok)
                if im:
                    nodes.append({"type": "image", "attrs": {"src": im.group(2), "alt": im.group(1)}})
            elif tok.startswith("["):
                lm = re.match(r"\[([^\]]+)\]\(([^)]+)\)", tok)
                if lm:
                    nodes.append({"type": "text", "text": lm.group(1), "marks": [{"type": "link", "attrs": {"href": lm.group(2)}}]})
            elif tok.startswith("`"):
                nodes.append({"type": "text", "text": tok[1:-1], "marks": [{"type": "code"}]})
            elif tok.startswith("**"):
                nodes.append({"type": "text", "text": tok[2:-2], "marks": [{"type": "bold"}]})
            elif tok.startswith("~~"):
                nodes.append({"type": "text", "text": tok[2:-2], "marks": [{"type": "strike"}]})
            pos = m.end()
        if pos < len(text):
            nodes.append({"type": "text", "text": text[pos:]})
        return nodes or [{"type": "text", "text": text}]

    while i < n:
        ln = lines[i]
        stripped = ln.strip()
        if not stripped:
            i += 1
            continue
        # Fenced code block
        if stripped.startswith("```"):
            lang = stripped[3:].strip()
            code_lines: list[str] = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            i += 1
            content.append(
                {
                    "type": "codeBlock",
                    "attrs": {"language": lang or None},
                    "content": [{"type": "text", "text": "\n".join(code_lines)}] if code_lines else [],
                }
            )
            continue
        # Heading
        hm = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if hm:
            lvl = min(4, len(hm.group(1)))
            content.append({"type": "heading", "attrs": {"level": lvl}, "content": parse_inline(hm.group(2).strip())})
            i += 1
            continue
        # Horizontal rule
        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", stripped):
            content.append({"type": "horizontalRule"})
            i += 1
            continue
        # Blockquote / GitHub Alert Callout
        if stripped.startswith(">"):
            q_lines: list[str] = []
            while i < n and lines[i].strip().startswith(">"):
                q_lines.append(re.sub(r"^>\s?", "", lines[i].strip()))
                i += 1
            content.append(
                {
                    "type": "blockquote",
                    "content": [{"type": "paragraph", "content": parse_inline("\n".join(q_lines))}],
                }
            )
            continue
        # GFM Table
        if "|" in stripped and i + 1 < n and re.match(r"^\|?[\s:\-|]+\|?$", lines[i + 1].strip()) and "-" in lines[i + 1]:
            tbl_rows: list[list[str]] = []
            header_cells = [c.strip() for c in stripped.strip("|").split("|")]
            tbl_rows.append(header_cells)
            i += 2
            while i < n and "|" in lines[i] and lines[i].strip():
                tbl_rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            t_nodes = []
            for r_idx, row in enumerate(tbl_rows):
                cell_type = "tableHeader" if r_idx == 0 else "tableCell"
                t_nodes.append(
                    {
                        "type": "tableRow",
                        "content": [
                            {"type": cell_type, "content": [{"type": "paragraph", "content": parse_inline(c)}]}
                            for c in row
                        ],
                    }
                )
            content.append({"type": "table", "content": t_nodes})
            continue
        # Task list
        if re.match(r"^[-*]\s+\[[ xX]\]\s+", stripped):
            items = []
            while i < n and re.match(r"^[-*]\s+\[[ xX]\]\s+", lines[i].strip()):
                m = re.match(r"^[-*]\s+\[([ xX])\]\s+(.*)$", lines[i].strip())
                if m:
                    items.append(
                        {
                            "type": "taskItem",
                            "attrs": {"checked": m.group(1).lower() == "x"},
                            "content": [{"type": "paragraph", "content": parse_inline(m.group(2))}],
                        }
                    )
                i += 1
            content.append({"type": "taskList", "content": items})
            continue
        # Bullet list
        if re.match(r"^[-*+]\s+", stripped):
            items = []
            while i < n and re.match(r"^[-*+]\s+", lines[i].strip()):
                txt = re.sub(r"^[-*+]\s+", "", lines[i].strip())
                items.append({"type": "listItem", "content": [{"type": "paragraph", "content": parse_inline(txt)}]})
                i += 1
            content.append({"type": "bulletList", "content": items})
            continue
        # Ordered list
        if re.match(r"^\d+\.\s+", stripped):
            items = []
            while i < n and re.match(r"^\d+\.\s+", lines[i].strip()):
                txt = re.sub(r"^\d+\.\s+", "", lines[i].strip())
                items.append({"type": "listItem", "content": [{"type": "paragraph", "content": parse_inline(txt)}]})
                i += 1
            content.append({"type": "orderedList", "content": items})
            continue
        # Standalone image line
        im = re.match(r"^!\[([^\]]*)\]\(([^)\s]+)\)$", stripped)
        if im:
            content.append({"type": "image", "attrs": {"src": im.group(2), "alt": im.group(1)}})
            i += 1
            continue
        # Paragraph
        p_lines = [ln]
        i += 1
        while i < n and lines[i].strip() and not re.match(r"^(#{1,6}\s|```|>|[-*+]\s|\d+\.\s|\|)", lines[i].strip()):
            p_lines.append(lines[i])
            i += 1
        content.append({"type": "paragraph", "content": parse_inline(" ".join(x.strip() for x in p_lines))})

    return {"type": "doc", "content": content or [{"type": "paragraph"}]}


class _HtmlToMdParser(HTMLParser):
    """结构化 HTML → Markdown 转换器：保留 H1~H6、表格、代码块、引用、有序/无序列表、粗体/斜体、链接与图片"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.in_pre = False
        self.in_code = False
        self.in_blockquote = False
        self.list_stack: list[tuple[str, int]] = []  # ("ul"|"ol", counter)
        self.link_href: str | None = None
        self.link_buf: list[str] = []
        # 表格状态
        self.in_table = False
        self.table_rows: list[list[str]] = []
        self.cur_row: list[str] | None = None
        self.cur_cell: list[str] | None = None

    def _emit(self, text: str) -> None:
        if self.cur_cell is not None:
            self.cur_cell.append(text)
        elif self.link_href is not None:
            self.link_buf.append(text)
        else:
            self.out.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t in ("h1", "h2", "h3", "h4", "h5", "h6"):
            lvl = min(4, int(t[1]))
            self._emit(f"\n\n{'#' * lvl} ")
        elif t == "p":
            if self.cur_cell is None:
                self._emit("\n\n")
        elif t == "br":
            self._emit(" " if self.cur_cell is not None else "\n")
        elif t == "hr":
            self._emit("\n\n---\n\n")
        elif t in ("strong", "b"):
            self._emit("**")
        elif t in ("em", "i"):
            self._emit("*")
        elif t == "del" or t == "s":
            self._emit("~~")
        elif t == "pre":
            self.in_pre = True
            self._emit("\n\n```\n")
        elif t == "code":
            self.in_code = True
            if not self.in_pre:
                self._emit("`")
        elif t == "blockquote":
            self.in_blockquote = True
            self._emit("\n\n> ")
        elif t == "ul":
            self.list_stack.append(("ul", 0))
            self._emit("\n")
        elif t == "ol":
            self.list_stack.append(("ol", 0))
            self._emit("\n")
        elif t == "li":
            if self.list_stack:
                kind, cnt = self.list_stack[-1]
                cnt += 1
                self.list_stack[-1] = (kind, cnt)
                indent = "  " * (len(self.list_stack) - 1)
                prefix = f"{cnt}. " if kind == "ol" else "- "
                self._emit(f"\n{indent}{prefix}")
            else:
                self._emit("\n- ")
        elif t == "a":
            href = attr_map.get("href", "").strip()
            if href and not _HTML_DANGEROUS_URI.search(href):
                self.link_href = href
                self.link_buf = []
        elif t == "img":
            src = attr_map.get("src", "").strip()
            alt = attr_map.get("alt", "image").strip() or "image"
            if src and not _HTML_DANGEROUS_URI.search(src):
                self._emit(f"\n![{alt}]({src})\n" if self.cur_cell is None else f"![{alt}]({src})")
        elif t == "table":
            self.in_table = True
            self.table_rows = []
        elif t == "tr" and self.in_table:
            self.cur_row = []
        elif t in ("th", "td") and self.cur_row is not None:
            self.cur_cell = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("h1", "h2", "h3", "h4", "h5", "h6", "p"):
            if self.cur_cell is None:
                self._emit("\n\n")
        elif t in ("strong", "b"):
            self._emit("**")
        elif t in ("em", "i"):
            self._emit("*")
        elif t in ("del", "s"):
            self._emit("~~")
        elif t == "pre":
            self.in_pre = False
            self._emit("\n```\n\n")
        elif t == "code":
            if not self.in_pre:
                self._emit("`")
            self.in_code = False
        elif t == "blockquote":
            self.in_blockquote = False
            self._emit("\n\n")
        elif t in ("ul", "ol"):
            if self.list_stack:
                self.list_stack.pop()
            self._emit("\n\n")
        elif t == "a":
            if self.link_href is not None:
                label = "".join(self.link_buf).strip() or self.link_href
                href = self.link_href
                self.link_href = None
                self.link_buf = []
                self._emit(f"[{label}]({href})")
        elif t in ("th", "td") and self.cur_cell is not None and self.cur_row is not None:
            cell_txt = re.sub(r"\s+", " ", "".join(self.cur_cell)).strip().replace("|", "\\|")
            self.cur_row.append(cell_txt)
            self.cur_cell = None
        elif t == "tr" and self.cur_row is not None:
            if any(c for c in self.cur_row):
                self.table_rows.append(self.cur_row)
            self.cur_row = None
        elif t == "table" and self.in_table:
            self.in_table = False
            if self.table_rows:
                width = max(len(r) for r in self.table_rows)
                norm = [r + [""] * (width - len(r)) for r in self.table_rows]
                lines = [
                    "| " + " | ".join(norm[0]) + " |",
                    "| " + " | ".join("---" for _ in range(width)) + " |",
                    *["| " + " | ".join(r) + " |" for r in norm[1:]],
                ]
                self.out.append("\n\n" + "\n".join(lines) + "\n\n")
            self.table_rows = []

    def handle_data(self, data: str) -> None:
        if not data:
            return
        if self.in_pre:
            self._emit(data)
        else:
            txt = data
            if self.in_blockquote and "\n" in txt:
                txt = txt.replace("\n", "\n> ")
            self._emit(txt)


def html_to_markdown_simple(raw_html: str) -> str:
    """将清洗后的 HTML 转为结构化 Markdown（完整保留标题、表格、代码块、引用、列表、粗斜体与图片）"""
    s = sanitize_html_fragment(raw_html)
    parser = _HtmlToMdParser()
    parser.feed(s)
    parser.close()
    res = "".join(parser.out)
    res = re.sub(r"\n{3,}", "\n\n", res)
    return res.strip()


def _strip_tags(fragment: str) -> str:
    return html_lib.unescape(re.sub(r"<[^>]+>", "", fragment or "")).strip()


# ----------------------------------------------------------- XMind / OPML ---


def parse_xmind_tree(data: bytes, ext: str = ".xmind") -> dict[str, Any]:
    """解析 .xmind（新版 content.json / XMind 8 content.xml）或 .opml 为统一脑图树"""
    if ext == ".opml":
        root = ET.fromstring(data.decode("utf-8", errors="ignore"))
        body = root.find("body")
        outlines = list(body.findall("outline")) if body is not None else []

        def _opml(el: ET.Element) -> dict[str, Any]:
            return {
                "title": el.attrib.get("text") or el.attrib.get("title") or "节点",
                "note": el.attrib.get("_note") or "",
                "children": [_opml(c) for c in el.findall("outline")],
            }

        if len(outlines) == 1:
            return _opml(outlines[0])
        title_el = root.find("head/title")
        return {"title": (title_el.text if title_el is not None and title_el.text else "脑图"), "note": "", "children": [_opml(o) for o in outlines]}

    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
        if "content.json" in names:
            sheets = json.loads(zf.read("content.json").decode("utf-8", errors="ignore"))
            sheet = sheets[0] if isinstance(sheets, list) and sheets else {}
            root_topic = sheet.get("rootTopic") or {}

            def _walk_json(node: dict[str, Any]) -> dict[str, Any]:
                notes_obj = (node.get("notes") or {}).get("plain") or {}
                note = notes_obj.get("content") or ""
                attached = (node.get("children") or {}).get("attached") or []
                return {
                    "title": str(node.get("title") or "未命名节点"),
                    "note": str(note),
                    "children": [_walk_json(c) for c in attached],
                }

            return _walk_json(root_topic)

        if "content.xml" in names:
            xml_root = ET.fromstring(zf.read("content.xml"))
            # strip namespaces
            for el in xml_root.iter():
                if "}" in el.tag:
                    el.tag = el.tag.split("}", 1)[1]
            sheet = xml_root.find("sheet")
            topic = sheet.find("topic") if sheet is not None else xml_root.find(".//topic")

            def _walk_xml(el: ET.Element | None) -> dict[str, Any]:
                if el is None:
                    return {"title": "脑图", "note": "", "children": []}
                t_el = el.find("title")
                n_el = el.find("notes/plain")
                ch_wrap = el.find("children/topics")
                children = [_walk_xml(c) for c in (ch_wrap.findall("topic") if ch_wrap is not None else [])]
                return {
                    "title": (t_el.text or "节点") if t_el is not None else "节点",
                    "note": (n_el.text or "") if n_el is not None else "",
                    "children": children,
                }

            return _walk_xml(topic)

    raise HTTPException(status_code=400, detail="无法识别该 .xmind 文件结构（缺少 content.json 或 content.xml）")


def xmind_tree_to_markdown(tree: dict[str, Any], *, mode: str = "doc") -> str:
    if mode == "mindmap":
        payload = json.dumps(tree, ensure_ascii=False, indent=2)
        return f"```mindmap\n{payload}\n```\n\n" + xmind_tree_to_markdown(tree, mode="doc")

    lines: list[str] = []

    def _emit(node: dict[str, Any], depth: int) -> None:
        title = (node.get("title") or "").strip()
        note = (node.get("note") or "").strip()
        if depth == 0:
            pass  # 根节点用作文档标题
        elif depth <= 3:
            lines.append(f"\n{'#' * depth} {title}")
        else:
            indent = "  " * (depth - 4)
            lines.append(f"{indent}- {title}")
        if note:
            lines.append(f"> {note}")
        for ch in node.get("children") or []:
            _emit(ch, depth + 1)

    _emit(tree, 0)
    return "\n".join(lines).strip()


def build_xmind_bytes(title: str, doc_json: dict[str, Any] | None, content_md: str | None) -> bytes:
    """将文档标题树与列表导出为标准 .xmind（桌面 XMind 双击直开）"""
    root_topic: dict[str, Any] = {"id": uuid.uuid4().hex, "title": title or "知识文档", "children": {"attached": []}}
    stack: list[tuple[int, dict[str, Any]]] = [(0, root_topic)]

    lines = (content_md or kc.json_to_markdown(doc_json) or "").splitlines()
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        hm = re.match(r"^(#{1,6})\s+(.*)$", s)
        if hm:
            lvl = len(hm.group(1))
            node: dict[str, Any] = {"id": uuid.uuid4().hex, "title": hm.group(2).strip(), "children": {"attached": []}}
            while len(stack) > 1 and stack[-1][0] >= lvl:
                stack.pop()
            stack[-1][1]["children"]["attached"].append(node)
            stack.append((lvl, node))
        elif re.match(r"^[-*+]\s+", s) or re.match(r"^\d+\.\s+", s):
            txt = re.sub(r"^([-*+]|\d+\.)\s+", "", s).strip()
            if txt:
                leaf = {"id": uuid.uuid4().hex, "title": txt}
                stack[-1][1].setdefault("children", {}).setdefault("attached", []).append(leaf)

    content_json = [
        {
            "id": uuid.uuid4().hex,
            "class": "sheet",
            "title": title or "Sheet 1",
            "rootTopic": root_topic,
        }
    ]
    manifest = {"file-entries": {"content.json": {}, "metadata.json": {}}}
    metadata = {"creator": {"name": "NovaDev Knowledge", "version": "3.6"}}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("content.json", json.dumps(content_json, ensure_ascii=False, indent=2))
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        zf.writestr("metadata.json", json.dumps(metadata, ensure_ascii=False))
    return buf.getvalue()


# --------------------------------------------------------------- Importers ---


def _decode_zip_name(info: zipfile.ZipInfo) -> str:
    # 若 UTF-8 flag(0x800) 未置位，尝试 Windows 中文 GBK/CP936 自动解码
    if info.flag_bits & 0x800:
        return info.filename
    raw = info.filename.encode("cp437", errors="ignore")
    for enc in ("utf-8", "gbk", "cp936"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return info.filename


async def import_file_into_space(
    db: AsyncSession,
    user: User,
    space: KbSpace,
    *,
    parent_id: uuid.UUID | None,
    file_name: str,
    data: bytes,
    xmind_mode: str = "doc",
) -> dict[str, Any]:
    """统一多格式导入入口，返回可视化诊断报告"""
    from app.modules.knowledge import service as svc

    ext = Path(file_name or "").suffix.lower()
    stem = Path(file_name or "导入文档").stem[:200] or "导入文档"
    report: dict[str, Any] = {"created": [], "assets_saved": 0, "skipped": [], "warnings": []}

    if ext in (".md", ".markdown", ".txt"):
        text = data.decode("utf-8", errors="replace")
        text, fm = _extract_frontmatter(text)
        text = _OBSIDIAN_IMG_RE.sub(lambda m: f"![{m.group(1)}]({m.group(1).strip()})", text)
        text = _OBSIDIAN_LINK_RE.sub(lambda m: f"**{m.group(2) or m.group(1)}**", text)
        doc_title = fm.get("title") or stem
        doc_json = markdown_to_tiptap_json(text)
        doc = await svc.create_doc(db, user, space, parent_id, doc_title, "doc", source_type="import", source_ref=file_name)
        if fm.get("tags"):
            doc.tags = fm["tags"]
        await svc.save_draft(db, user, doc.id, title=doc_title, content_json=doc_json, finalize=True)
        report["created"].append({"id": str(doc.id), "title": doc.title})
        return report

    if ext in (".html", ".htm"):
        md = html_to_markdown_simple(data.decode("utf-8", errors="replace"))
        doc_json = markdown_to_tiptap_json(md)
        doc = await svc.create_doc(db, user, space, parent_id, stem, "doc", source_type="import", source_ref=file_name)
        await svc.save_draft(db, user, doc.id, title=stem, content_json=doc_json, finalize=True)
        report["created"].append({"id": str(doc.id), "title": doc.title})
        return report

    if ext == ".docx":
        import mammoth

        doc = await svc.create_doc(db, user, space, parent_id, stem, "doc", source_type="import", source_ref=file_name)
        saved_imgs: list[tuple[str, str]] = []

        def _convert_image(image: Any) -> dict[str, str]:
            with image.open() as img_f:
                img_bytes = img_f.read()
            placeholder = f"__KB_DOCX_IMG_{len(saved_imgs)}__"
            img_ext = (image.content_type or "image/png").split("/")[-1].replace("jpeg", "jpg")
            saved_imgs.append((placeholder, f"docx_{len(saved_imgs)}.{img_ext}"))
            saved_img_payloads.append((placeholder, f"docx_{len(saved_imgs)}.{img_ext}", img_bytes, image.content_type))
            return {"src": placeholder}

        saved_img_payloads: list[tuple[str, str, bytes, str | None]] = []
        res = mammoth.convert_to_html(io.BytesIO(data), convert_image=mammoth.images.img_element(_convert_image))
        html_out = res.value
        for w in res.messages:
            report["warnings"].append(str(w.message))
        for placeholder, fname, img_bytes, ctype in saved_img_payloads:
            asset = await asvc.save_asset_bytes(db, user, space=space, document_id=doc.id, file_name=fname, data=img_bytes, mime_type=ctype)
            html_out = html_out.replace(placeholder, asvc.sign_asset_url(asset.id, user.tenant_id))
            report["assets_saved"] += 1
        md = html_to_markdown_simple(html_out)
        await svc.save_draft(db, user, doc.id, title=stem, content_json=markdown_to_tiptap_json(md), finalize=True)
        report["created"].append({"id": str(doc.id), "title": doc.title})
        return report

    if ext == ".pdf":
        # 模式 A（推荐）：高清原样内嵌 + pypdf 提取文本层入索引
        doc = await svc.create_doc(db, user, space, parent_id, stem, "doc", source_type="import", source_ref=file_name)
        asset = await asvc.save_asset_bytes(db, user, space=space, document_id=doc.id, file_name=file_name, data=data, mime_type="application/pdf")
        report["assets_saved"] += 1
        extracted_pages: list[str] = []
        try:
            reader = PdfReader(io.BytesIO(data))
            for idx, page in enumerate(reader.pages[:120], 1):
                txt = (page.extract_text() or "").strip()
                if txt:
                    extracted_pages.append(f"### 第 {idx} 页\n\n{txt}")
        except Exception as exc:
            report["warnings"].append(f"PDF 文本提取受限（仍可原样查阅）：{exc}")
        pdf_url = asvc.sign_asset_url(asset.id, user.tenant_id)
        md = f"> 📄 PDF 原件内嵌：[{file_name}]({pdf_url})\n\n" + ("\n\n".join(extracted_pages[:120]) if extracted_pages else "（该 PDF 为扫描件或无可选中文本层，可直接预览原件）")
        await svc.save_draft(db, user, doc.id, title=stem, content_json=markdown_to_tiptap_json(md), finalize=True)
        report["created"].append({"id": str(doc.id), "title": doc.title})
        return report

    if ext in (".xmind", ".opml"):
        tree = parse_xmind_tree(data, ext=ext)
        title = (tree.get("title") or stem)[:200]
        md = xmind_tree_to_markdown(tree, mode=xmind_mode)
        doc = await svc.create_doc(db, user, space, parent_id, title, "doc", source_type="import", source_ref=file_name)
        # 提取 .xmind 内嵌 resources/ 图片入 kb_assets
        if ext == ".xmind":
            try:
                img_lines: list[str] = []
                with zipfile.ZipFile(io.BytesIO(data)) as zf:
                    for info in zf.infolist():
                        if info.is_dir() or not info.filename.startswith("resources/"):
                            continue
                        r_ext = Path(info.filename).suffix.lower()
                        if r_ext in asvc.ALLOWED_IMAGE_EXTS:
                            raw_img = zf.read(info)
                            asset = await asvc.save_asset_bytes(
                                db, user, space=space, document_id=doc.id, file_name=Path(info.filename).name, data=raw_img
                            )
                            img_lines.append(f"![{asset.file_name}]({asvc.sign_asset_url(asset.id, user.tenant_id)})")
                            report["assets_saved"] += 1
                if img_lines:
                    md = md + "\n\n## 脑图内嵌图片\n\n" + "\n\n".join(img_lines)
            except Exception as exc:
                report["warnings"].append(f"XMind 附图提取跳过：{exc}")
        await svc.save_draft(db, user, doc.id, title=title, content_json=markdown_to_tiptap_json(md), finalize=True)
        report["created"].append({"id": str(doc.id), "title": doc.title})
        return report

    if ext == ".zip":
        return await _import_zip_bundle(db, user, space, parent_id=parent_id, data=data, report=report)

    raise HTTPException(status_code=400, detail=f"暂不支持导入该格式：{ext}")


async def _import_zip_bundle(
    db: AsyncSession,
    user: User,
    space: KbSpace,
    *,
    parent_id: uuid.UUID | None,
    data: bytes,
    report: dict[str, Any],
) -> dict[str, Any]:
    from app.modules.knowledge import service as svc

    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise HTTPException(status_code=400, detail=f"压缩包文件数超过上限（{MAX_ZIP_ENTRIES}）")
        total_uncompressed = sum(i.file_size for i in infos)
        if total_uncompressed > MAX_ZIP_UNCOMPRESSED:
            raise HTTPException(status_code=400, detail="压缩包解压总大小超过 200MB 限制（已拦截防 Zip Bomb）")

        # 1. 先预扫路径穿越并按真实解压字节流限额读取（杜绝伪造 ZIP 头绕过 Zip Bomb 防护）
        asset_url_map: dict[str, str] = {}
        md_entries: list[tuple[str, bytes]] = []
        actual_total_bytes = 0
        for info in infos:
            if info.is_dir():
                continue
            decoded = _decode_zip_name(info).replace("\\", "/").lstrip("/")
            if not decoded or decoded.startswith("__MACOSX/"):
                continue
            parts = Path(decoded).parts
            if ".." in parts:
                raise HTTPException(status_code=400, detail=f"压缩包存在非法穿越路径：{decoded}")
            if any(seg.startswith(".") for seg in parts):
                continue
            ext = Path(decoded).suffix.lower()
            chunks: list[bytes] = []
            with zf.open(info, "r") as zfp:
                while True:
                    blk = zfp.read(65536)
                    if not blk:
                        break
                    actual_total_bytes += len(blk)
                    if actual_total_bytes > MAX_ZIP_UNCOMPRESSED:
                        raise HTTPException(status_code=400, detail="压缩包真实解压大小超过 200MB 限制（已拦截防 Zip Bomb）")
                    chunks.append(blk)
            raw_bytes = b"".join(chunks)
            if ext in asvc.ALLOWED_IMAGE_EXTS:
                asset = await asvc.save_asset_bytes(db, user, space=space, document_id=None, file_name=Path(decoded).name, data=raw_bytes)
                url = asvc.sign_asset_url(asset.id, user.tenant_id)
                asset_url_map[decoded] = url
                asset_url_map[Path(decoded).name] = url
                report["assets_saved"] += 1
            elif ext in (".md", ".markdown", ".txt", ".html"):
                md_entries.append((decoded, raw_bytes))
            else:
                report["skipped"].append(decoded)

        # 2. 按目录层级自动建文件夹与文档
        folder_cache: dict[str, uuid.UUID] = {}

        async def _ensure_folder(rel_dir: str) -> uuid.UUID | None:
            if not rel_dir or rel_dir == ".":
                return parent_id
            if rel_dir in folder_cache:
                return folder_cache[rel_dir]
            parent_dir = str(Path(rel_dir).parent)
            pid = await _ensure_folder("" if parent_dir == "." else parent_dir)
            fdoc = await svc.create_doc(db, user, space, pid, Path(rel_dir).name, "folder", source_type="import")
            folder_cache[rel_dir] = fdoc.id
            return fdoc.id

        for rel_path, raw_bytes in md_entries:
            p = Path(rel_path)
            pid = await _ensure_folder("" if str(p.parent) == "." else str(p.parent))
            text = raw_bytes.decode("utf-8", errors="replace")
            fm: dict[str, Any] = {}
            if p.suffix.lower() == ".html":
                text = html_to_markdown_simple(text)
            else:
                text, fm = _extract_frontmatter(text)
                # Obsidian ![[image.png]] 重写
                text = _OBSIDIAN_IMG_RE.sub(
                    lambda m: f"![{m.group(1)}]({asset_url_map.get(m.group(1).strip(), m.group(1).strip())})", text
                )
                # 标准相对路径图片重写
                def _rewrite_img(m: re.Match[str]) -> str:
                    alt, src = m.group(1), m.group(2)
                    key = src.lstrip("./")
                    mapped = asset_url_map.get(key) or asset_url_map.get(Path(key).name)
                    return f"![{alt}]({mapped or src})"

                text = _MD_IMG_RE.sub(_rewrite_img, text)
                # Obsidian [[Page|Alias]] 转为可读文本链接占位
                text = _OBSIDIAN_LINK_RE.sub(lambda m: f"**{m.group(2) or m.group(1)}**", text)

            doc_title = fm.get("title") or p.stem[:200]
            doc = await svc.create_doc(db, user, space, pid, doc_title, "doc", source_type="import", source_ref=rel_path)
            if fm.get("tags"):
                doc.tags = fm["tags"]
            await svc.save_draft(db, user, doc.id, title=doc_title, content_json=markdown_to_tiptap_json(text), finalize=True)
            report["created"].append({"id": str(doc.id), "title": doc.title})

    return report


# --------------------------------------------------------------- Exporters ---


def _render_inline_html(text: str) -> str:
    """将行内 Markdown（图片/链接/行内代码/粗体/斜体/删除线）安全转为 HTML"""
    out: list[str] = []
    pat = re.compile(r"(!\[[^\]]*\]\([^)]+\)|\[[^\]]+\]\([^)]+\)|`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*|~~[^~]+~~)")
    pos = 0
    for m in pat.finditer(text):
        if m.start() > pos:
            out.append(html_lib.escape(text[pos : m.start()]))
        tok = m.group(0)
        if tok.startswith("!["):
            im = re.match(r"!\[([^\]]*)\]\(([^)\s]+)", tok)
            if im and not _HTML_DANGEROUS_URI.search(im.group(2)):
                out.append(f'<img src="{html_lib.escape(im.group(2))}" alt="{html_lib.escape(im.group(1))}" style="max-width:100%;border-radius:6px"/>')
            else:
                out.append(html_lib.escape(tok))
        elif tok.startswith("["):
            lm = re.match(r"\[([^\]]+)\]\(([^)]+)\)", tok)
            if lm and not _HTML_DANGEROUS_URI.search(lm.group(2)):
                out.append(f'<a href="{html_lib.escape(lm.group(2))}" target="_blank" rel="noopener">{html_lib.escape(lm.group(1))}</a>')
            else:
                out.append(html_lib.escape(tok))
        elif tok.startswith("`"):
            out.append(f"<code>{html_lib.escape(tok[1:-1])}</code>")
        elif tok.startswith("**"):
            out.append(f"<strong>{html_lib.escape(tok[2:-2])}</strong>")
        elif tok.startswith("*"):
            out.append(f"<em>{html_lib.escape(tok[1:-1])}</em>")
        elif tok.startswith("~~"):
            out.append(f"<del>{html_lib.escape(tok[2:-2])}</del>")
        pos = m.end()
    if pos < len(text):
        out.append(html_lib.escape(text[pos:]))
    return "".join(out)


def export_html_standalone(title: str, content_md: str | None, watermark_text: str | None = None) -> str:
    """导出离线单文件美化 HTML（完整渲染标题/图片/链接/表格/代码块/列表与平铺水印）"""
    safe_title = html_lib.escape(title or "知识文档")
    lines = (content_md or "").splitlines()
    body_parts: list[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        s = ln.strip()
        if not s:
            i += 1
            continue
        if s.startswith("```"):
            buf: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            i += 1
            body_parts.append(f"<pre><code>{html_lib.escape(chr(10).join(buf))}</code></pre>")
            continue
        if "|" in s and i + 1 < len(lines) and "-" in lines[i + 1] and "|" in lines[i + 1]:
            hdr = [c.strip() for c in s.strip("|").split("|")]
            i += 2
            rows_html = ["<tr>" + "".join(f"<th>{_render_inline_html(c)}</th>" for c in hdr) + "</tr>"]
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                rows_html.append("<tr>" + "".join(f"<td>{_render_inline_html(c)}</td>" for c in cells) + "</tr>")
                i += 1
            body_parts.append("<table>" + "".join(rows_html) + "</table>")
            continue
        hm = re.match(r"^(#{1,4})\s+(.*)$", s)
        if hm:
            lvl = len(hm.group(1))
            body_parts.append(f"<h{lvl}>{_render_inline_html(hm.group(2))}</h{lvl}>")
            i += 1
            continue
        if s.startswith(">"):
            body_parts.append(f"<blockquote>{_render_inline_html(s.lstrip('>').strip())}</blockquote>")
            i += 1
            continue
        if re.match(r"^[-*+]\s+", s):
            items: list[str] = []
            while i < len(lines) and re.match(r"^[-*+]\s+", lines[i].strip()):
                items.append(f"<li>{_render_inline_html(re.sub(r'^[-*+]\\s+', '', lines[i].strip()))}</li>")
                i += 1
            body_parts.append("<ul>" + "".join(items) + "</ul>")
            continue
        if re.match(r"^\d+\.\s+", s):
            items = []
            while i < len(lines) and re.match(r"^\d+\.\s+", lines[i].strip()):
                items.append(f"<li>{_render_inline_html(re.sub(r'^\\d+\\.\\s+', '', lines[i].strip()))}</li>")
                i += 1
            body_parts.append("<ol>" + "".join(items) + "</ol>")
            continue
        body_parts.append(f"<p>{_render_inline_html(s)}</p>")
        i += 1

    wm_css = ""
    wm_div = ""
    if watermark_text:
        wm_div = f'<div class="wm">{html_lib.escape(watermark_text)}</div>'
        wm_css = ".wm{position:fixed;inset:0;pointer-events:none;opacity:0.08;font-size:28px;display:flex;align-items:center;justify-content:center;transform:rotate(-24deg);}"
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>{safe_title}</title>
<style>body{{max-width:860px;margin:32px auto;padding:0 24px;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;line-height:1.75;color:#1f2329}}
h1,h2,h3{{color:#0f172a}}pre{{background:#0f172a;color:#e2e8f0;padding:14px;border-radius:8px;overflow:auto}}
code{{background:#f1f5f9;padding:2px 5px;border-radius:4px}}pre code{{background:transparent;padding:0}}
table{{border-collapse:collapse;width:100%;margin:12px 0}}th,td{{border:1px solid #cbd5e1;padding:8px 10px;text-align:left}}th{{background:#f8fafc}}
blockquote{{border-left:4px solid #3b82f6;background:#f8fafc;padding:10px 14px;margin:12px 0}}{wm_css}</style>
</head><body>{wm_div}<h1>{safe_title}</h1>{''.join(body_parts)}</body></html>"""


def export_docx_bytes(
    title: str,
    content_md: str | None,
    *,
    diagram_pngs: list[str] | None = None,
    asset_bytes_by_id: dict[str, bytes] | None = None,
) -> bytes:
    """高保真 Word (.docx) 导出（支持前端直传 Mermaid/脑图 2x PNG、站内图片嵌入与 Callout/表格绘制）"""
    doc = DocxDocument()
    h = doc.add_heading(title or "知识文档", level=0)
    h.runs[0].font.color.rgb = RGBColor(15, 23, 42)

    lines = (content_md or "").splitlines()
    i = 0
    diag_idx = 0
    png_list = diagram_pngs or []
    assets_map = asset_bytes_by_id or {}

    while i < len(lines):
        ln = lines[i]
        s = ln.strip()
        if not s:
            i += 1
            continue
        if s.startswith("```"):
            lang = s[3:].strip().lower()
            buf: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            i += 1
            if lang in ("mermaid", "mindmap") and diag_idx < len(png_list):
                raw_b64 = png_list[diag_idx].split(",", 1)[-1]
                diag_idx += 1
                try:
                    doc.add_picture(io.BytesIO(base64.b64decode(raw_b64)), width=Inches(5.8))
                    continue
                except Exception:
                    pass
            p = doc.add_paragraph()
            run = p.add_run("\n".join(buf))
            run.font.name = "Consolas"
            run.font.size = Pt(9.5)
            continue
        # 站内受控图片行内嵌入
        img_m = _MD_IMG_RE.match(s)
        if img_m and assets_map:
            aid_m = asvc._ASSET_URL_RE.search(img_m.group(2))
            if aid_m and aid_m.group(1) in assets_map:
                try:
                    doc.add_picture(io.BytesIO(assets_map[aid_m.group(1)]), width=Inches(5.5))
                    i += 1
                    continue
                except Exception:
                    pass
        hm = re.match(r"^(#{1,4})\s+(.*)$", s)
        if hm:
            doc.add_heading(hm.group(2).strip(), level=min(4, len(hm.group(1))))
            i += 1
            continue
        if "|" in s and i + 1 < len(lines) and "-" in lines[i + 1] and "|" in lines[i + 1]:
            rows = [[c.strip() for c in s.strip("|").split("|")]]
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            cols = max(len(r) for r in rows)
            tbl = doc.add_table(rows=len(rows), cols=cols)
            tbl.style = "Table Grid"
            for r_i, row in enumerate(rows):
                for c_i in range(cols):
                    tbl.cell(r_i, c_i).text = row[c_i] if c_i < len(row) else ""
            continue
        if s.startswith(">"):
            # Callout / 引用转单格浅框表格突出显示
            q_lines: list[str] = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                q_lines.append(lines[i].strip().lstrip(">").strip())
                i += 1
            ctbl = doc.add_table(rows=1, cols=1)
            ctbl.style = "Table Grid"
            ctbl.cell(0, 0).text = "\n".join(q_lines)
            continue
        if re.match(r"^[-*+]\s+", s):
            doc.add_paragraph(re.sub(r"^[-*+]\s+", "", s), style="List Bullet")
            i += 1
            continue
        if re.match(r"^\d+\.\s+", s):
            doc.add_paragraph(re.sub(r"^\d+\.\s+", "", s), style="List Number")
            i += 1
            continue
        doc.add_paragraph(s)
        i += 1

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


async def export_space_zip_bytes(db: AsyncSession, user: User, space: KbSpace) -> bytes:
    """整空间目录树 + Markdown + assets/ 图片打包导出（严格按当前用户读权限过滤，重写相对路径）"""
    from sqlalchemy.orm import undefer

    from app.modules.knowledge.models import KbAsset
    from app.modules.knowledge.permissions import filter_readable_doc_ids

    docs = list(
        (
            await db.execute(
                select(KbDocument)
                .where(
                    KbDocument.space_id == space.id,
                    KbDocument.tenant_id == user.tenant_id,
                    KbDocument.is_deleted.is_(False),
                )
                .options(undefer(KbDocument.content_md))
                .order_by(KbDocument.sort_order)
            )
        )
        .scalars()
        .all()
    )
    readable = await filter_readable_doc_ids(db, user, [d.id for d in docs])
    by_id = {d.id: d for d in docs if d.id in readable}

    # 收集所有可读文档引用的站内附件
    all_asset_ids: set[uuid.UUID] = set()
    for d in by_id.values():
        if d.doc_type == "doc" and d.content_md:
            all_asset_ids |= asvc.extract_referenced_asset_ids(d.content_md)
    asset_map: dict[str, tuple[str, bytes]] = {}
    if all_asset_ids:
        a_rows = list(
            (
                await db.execute(
                    select(KbAsset).where(KbAsset.id.in_(all_asset_ids), KbAsset.tenant_id == user.tenant_id)
                )
            )
            .scalars()
            .all()
        )
        for a in a_rows:
            try:
                fpath = asvc.resolve_asset_file_path(a)
                safe_fname = re.sub(r'[\\/:*?"<>|]+', "_", a.file_name or "asset.bin")
                arc_name = f"assets/{str(a.id)[:8]}_{safe_fname}"
                asset_map[str(a.id)] = (arc_name, fpath.read_bytes())
            except Exception:
                continue

    def _safe_seg(s: str) -> str:
        return re.sub(r'[\\/:*?"<>|]+', "_", (s or "doc").strip())[:80] or "doc"

    def _rel_path(d: KbDocument) -> str:
        segs = []
        cur = d.parent_id
        seen: set[uuid.UUID] = set()
        while cur and cur in by_id and cur not in seen:
            seen.add(cur)
            segs.append(_safe_seg(by_id[cur].title))
            cur = by_id[cur].parent_id
        segs.reverse()
        segs.append(_safe_seg(d.title) + ".md")
        return "/".join(segs)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for arc_name, raw_bytes in asset_map.values():
            zf.writestr(arc_name, raw_bytes)
        for d in by_id.values():
            if d.doc_type != "doc":
                continue
            rel = _rel_path(d)
            depth = rel.count("/")
            prefix = "../" * depth
            raw_md = d.content_md or ""

            def _rewrite_for_zip(m: re.Match[str]) -> str:
                aid = m.group(1)
                if aid in asset_map:
                    return f"{prefix}{asset_map[aid][0]}"
                return m.group(0)

            rewritten_md = asvc._ASSET_URL_RE.sub(_rewrite_for_zip, raw_md)
            md = f"# {d.title}\n\n" + rewritten_md
            zf.writestr(rel, md.encode("utf-8"))
    return buf.getvalue()
