"""
知识库内容处理纯函数（无 DB 依赖，便于单测）

- ProseMirror/TipTap JSON → 纯文本（字数、摘要、检索）
- ProseMirror/TipTap JSON → 扩展 GFM Markdown（导出与 AI 引用）
- 中文友好检索分词（无第三方依赖：CJK 二元切分 + 英文数字词）
- 行级 Diff（版本对比）
"""

from __future__ import annotations

import difflib
import re
from typing import Any

_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
_WORD_RE = re.compile(r"[A-Za-z0-9_\-\.]+|[\u4e00-\u9fff\u3400-\u4dbf]+")
_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_])@([A-Za-z0-9_.\-\u4e00-\u9fff]{2,32})")

try:
    import jieba as _jieba  # type: ignore
except Exception:
    _jieba = None


def extract_mentions(text: str | None) -> set[str]:
    """提取正文中的 @提及 标识（用户名或姓名），用于发布时差量去重通知"""
    if not text:
        return set()
    return {m.group(1).strip() for m in _MENTION_RE.finditer(text) if m.group(1).strip()}


def extract_plain_text(node: Any) -> str:
    """递归提取 TipTap JSON 纯文本，块级节点之间以换行分隔"""
    if not node:
        return ""
    if isinstance(node, list):
        return "\n".join(t for t in (extract_plain_text(n) for n in node) if t)
    if not isinstance(node, dict):
        return ""
    ntype = node.get("type")
    if ntype == "text":
        return str(node.get("text") or "")
    if ntype == "hardBreak":
        return "\n"
    children = node.get("content") or []
    inline_types = {"paragraph", "heading", "codeBlock"}
    if ntype in inline_types:
        return "".join(extract_plain_text(c) if c.get("type") != "hardBreak" else "\n" for c in children)
    return "\n".join(t for t in (extract_plain_text(c) for c in children) if t)


def count_words(text: str) -> int:
    """中文按字、英文按词粗略计数"""
    cjk = len(_CJK_RE.findall(text))
    latin = len(re.findall(r"[A-Za-z0-9_]+", text))
    return cjk + latin


def make_summary(text: str, limit: int = 160) -> str:
    flat = re.sub(r"\s+", " ", text).strip()
    return flat[:limit]


def tokenize_for_search(text: str, max_tokens: int = 4000) -> str:
    """写入 search_tokens：CJK 二元切分（含单字兜底）+ 可选 jieba 词粒度 + 英文数字词"""
    tokens: list[str] = []
    seen_add: set[str] = set()
    low = (text or "").lower()
    if _jieba is not None:
        try:
            for w in _jieba.cut_for_search(low):
                w = w.strip()
                if w and (_CJK_RE.search(w) or re.match(r"^[a-z0-9_\-\.]+$", w)):
                    if w not in seen_add:
                        seen_add.add(w)
                        tokens.append(w)
                if len(tokens) >= max_tokens // 2:
                    break
        except Exception:
            pass
    for m in _WORD_RE.finditer(low):
        w = m.group(0)
        if _CJK_RE.match(w[0]):
            if len(w) == 1:
                tokens.append(w)
            else:
                tokens.extend(w[i : i + 2] for i in range(len(w) - 1))
        else:
            tokens.append(w)
        if len(tokens) >= max_tokens:
            break
    return " ".join(tokens)


def query_terms(q: str) -> list[str]:
    """查询词切分（与写入同规则）；返回去重后的检索词，用于 ILIKE"""
    seen: list[str] = []
    for t in tokenize_for_search(q, 40).split():
        if t not in seen:
            seen.append(t)
    return seen


# ---------------------------------------------------------------- Markdown ---


def _apply_marks(text: str, marks: list[dict[str, Any]] | None) -> str:
    out = text
    for mk in marks or []:
        t = mk.get("type")
        if t == "code":
            out = f"`{out}`"
        elif t == "bold":
            out = f"**{out}**"
        elif t == "italic":
            out = f"*{out}*"
        elif t == "strike":
            out = f"~~{out}~~"
        elif t == "highlight":
            out = f"=={out}=="
        elif t == "link":
            href = (mk.get("attrs") or {}).get("href") or ""
            out = f"[{out}]({href})"
    return out


def _image_md(attrs: dict[str, Any] | None) -> str:
    a = attrs or {}
    base = f"![{a.get('alt') or ''}]({a.get('src') or ''})"
    extras: list[str] = []
    if a.get("width"):
        extras.append(f"width={a['width']}")
    if a.get("align") and a.get("align") != "left":
        extras.append(f"align={a['align']}")
    return f"{base}{{{' '.join(extras)}}}" if extras else base


def _inline_md(children: list[dict[str, Any]] | None) -> str:
    parts: list[str] = []
    for c in children or []:
        t = c.get("type")
        if t == "text":
            parts.append(_apply_marks(str(c.get("text") or ""), c.get("marks")))
        elif t == "hardBreak":
            parts.append("  \n")
        elif t == "image":
            parts.append(_image_md(c.get("attrs")))
        else:
            parts.append(_block_md(c, 0).strip())
    return "".join(parts)


def _block_md(node: dict[str, Any], depth: int) -> str:
    t = node.get("type")
    ch = node.get("content") or []
    if t == "doc":
        return "\n\n".join(b for b in (_block_md(c, 0) for c in ch) if b.strip()) + "\n"
    if t == "paragraph":
        return _inline_md(ch)
    if t == "heading":
        lvl = int((node.get("attrs") or {}).get("level") or 1)
        return "#" * max(1, min(6, lvl)) + " " + _inline_md(ch)
    if t == "codeBlock":
        lang = (node.get("attrs") or {}).get("language") or ""
        return f"```{lang}\n{extract_plain_text(node)}\n```"
    if t == "blockquote":
        inner = "\n\n".join(_block_md(c, depth) for c in ch)
        return "\n".join("> " + ln if ln else ">" for ln in inner.split("\n"))
    if t == "horizontalRule":
        return "---"
    if t in ("bulletList", "orderedList", "taskList"):
        lines: list[str] = []
        for i, item in enumerate(ch, 1):
            prefix = "  " * depth
            if t == "bulletList":
                mark = "- "
            elif t == "orderedList":
                mark = f"{i}. "
            else:
                checked = bool((item.get("attrs") or {}).get("checked"))
                mark = "- [x] " if checked else "- [ ] "
            blocks = item.get("content") or []
            first = True
            for b in blocks:
                if b.get("type") in ("bulletList", "orderedList", "taskList"):
                    lines.append(_block_md(b, depth + 1))
                else:
                    text = _block_md(b, depth)
                    if first:
                        lines.append(prefix + mark + text.replace("\n", "\n" + prefix + "  "))
                        first = False
                    else:
                        lines.append(prefix + "  " + text.replace("\n", "\n" + prefix + "  "))
        return "\n".join(lines)
    if t == "callout":
        kind = str((node.get("attrs") or {}).get("kind") or "NOTE").upper()
        inner = "\n\n".join(_block_md(c, depth) for c in ch)
        return f"> [!{kind}]\n" + "\n".join("> " + ln if ln else ">" for ln in inner.split("\n"))
    if t in ("details", "toggle"):
        title = str((node.get("attrs") or {}).get("summary") or "展开详情")
        inner = "\n\n".join(_block_md(c, depth) for c in ch)
        return f"<details><summary>{title}</summary>\n\n{inner}\n\n</details>"
    if t == "image":
        return _image_md(node.get("attrs"))
    if t == "table":
        rows = [r for r in ch if r.get("type") == "tableRow"]
        if not rows:
            return ""
        md_rows: list[list[str]] = []
        for r in rows:
            md_rows.append(
                [
                    re.sub(r"\s*\n\s*", " ", extract_plain_text(c)).replace("|", "\\|")
                    for c in (r.get("content") or [])
                ]
            )
        width = max(len(r) for r in md_rows)
        md_rows = [r + [""] * (width - len(r)) for r in md_rows]
        header = "| " + " | ".join(md_rows[0]) + " |"
        sep = "| " + " | ".join("---" for _ in range(width)) + " |"
        body = ["| " + " | ".join(r) + " |" for r in md_rows[1:]]
        return "\n".join([header, sep, *body])
    return _inline_md(ch) if ch else ""


def json_to_markdown(doc: dict[str, Any] | None) -> str:
    if not doc:
        return ""
    return _block_md(doc if doc.get("type") == "doc" else {"type": "doc", "content": [doc]}, 0)


def extract_headings(doc: dict[str, Any] | None) -> list[dict[str, Any]]:
    """提取大纲 [{level, text, index}]"""
    out: list[dict[str, Any]] = []
    idx = 0

    def walk(n: Any) -> None:
        nonlocal idx
        if isinstance(n, dict):
            if n.get("type") == "heading":
                out.append(
                    {"level": int((n.get("attrs") or {}).get("level") or 1), "text": extract_plain_text(n), "index": idx}
                )
                idx += 1
            for c in n.get("content") or []:
                walk(c)

    walk(doc)
    return out


# -------------------------------------------------------------------- Diff ---


def line_diff(old: str, new: str) -> dict[str, Any]:
    """行级 Diff：返回 {added, removed, ops:[{op: equal|add|del, text}]}"""
    a = (old or "").splitlines()
    b = (new or "").splitlines()
    ops: list[dict[str, str]] = []
    added = removed = 0
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag == "equal":
            ops.extend({"op": "equal", "text": x} for x in a[i1:i2])
        else:
            if tag in ("delete", "replace"):
                ops.extend({"op": "del", "text": x} for x in a[i1:i2])
                removed += i2 - i1
            if tag in ("insert", "replace"):
                ops.extend({"op": "add", "text": x} for x in b[j1:j2])
                added += j2 - j1
    return {"added": added, "removed": removed, "ops": ops}
