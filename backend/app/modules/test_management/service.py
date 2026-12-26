"""
测试管理核心编排服务（CaseStepsCodec 单一真源同步 + 原子编号 + 模块树环路检测 + 动态回归集解析）
"""

from __future__ import annotations

import html
import re
import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.case_config import CaseModuleConfig
from app.models.test_case import TestCase
from app.modules.test_management.models import TMCaseSet

VALID_PLATFORMS = ("web", "android", "ios", "api")


class CaseStepsCodec:
    """结构化分步用例（steps_json）与旧 HTML/文本字段（steps / expected_result）单一真源双向同步器"""

    @staticmethod
    def _strip_html(raw: str) -> str:
        if not raw:
            return ""
        text_val = re.sub(r"<br\s*/?>", "\n", raw, flags=re.I)
        text_val = re.sub(r"</(p|div|li|tr)>", "\n", text_val, flags=re.I)
        text_val = re.sub(r"<[^>]+>", "", text_val)
        return html.unescape(text_val).strip()

    @classmethod
    def normalize_steps_json(cls, raw: Any) -> list[dict[str, Any]]:
        if not isinstance(raw, list):
            return []
        cleaned: list[dict[str, Any]] = []
        for idx, item in enumerate(raw, 1):
            if not isinstance(item, dict):
                continue
            action = str(item.get("action") or "").strip()
            expected = str(item.get("expected") or "").strip()
            if not action and not expected:
                continue
            cleaned.append(
                {
                    "step_no": len(cleaned) + 1,
                    "action": action,
                    "expected": expected,
                }
            )
        return cleaned

    @classmethod
    def steps_json_to_text(cls, steps_json: list[dict[str, Any]]) -> tuple[str, str]:
        """由 steps_json 派生纯文本/HTML 回填 steps 与 expected_result，保证导入导出与旧搜索口径一致"""
        step_lines: list[str] = []
        exp_lines: list[str] = []
        for idx, item in enumerate(steps_json, 1):
            no = item.get("step_no") or idx
            act = str(item.get("action") or "").strip()
            exp = str(item.get("expected") or "").strip()
            if act:
                step_lines.append(f"{no}. {act}")
            if exp:
                exp_lines.append(f"{no}. {exp}")
        return "\n".join(step_lines), "\n".join(exp_lines)

    @classmethod
    def text_to_steps_json(cls, steps_text: str, expected_text: str = "") -> list[dict[str, Any]]:
        """将旧文本/粘贴多行步骤尽力解析为结构化 steps_json"""
        plain_steps = cls._strip_html(steps_text)
        plain_exp = cls._strip_html(expected_text)
        if not plain_steps and not plain_exp:
            return []

        s_lines = [ln.strip() for ln in plain_steps.splitlines() if ln.strip()]
        e_lines = [ln.strip() for ln in plain_exp.splitlines() if ln.strip()]

        def _strip_prefix(ln: str) -> str:
            return re.sub(r"^\s*\d+[\.、\)）]\s*", "", ln).strip()

        s_clean = [_strip_prefix(ln) for ln in s_lines]
        e_clean = [_strip_prefix(ln) for ln in e_lines]

        if not s_clean:
            return [{"step_no": 1, "action": "", "expected": "\n".join(e_clean)}]

        if len(s_clean) == len(e_clean):
            return [
                {"step_no": i + 1, "action": s_clean[i], "expected": e_clean[i]}
                for i in range(len(s_clean))
            ]

        result: list[dict[str, Any]] = []
        for i, act in enumerate(s_clean):
            exp = e_clean[i] if i < len(e_clean) else (plain_exp if len(e_clean) == 1 and i == len(s_clean) - 1 else "")
            result.append({"step_no": i + 1, "action": act, "expected": exp})
        if len(e_clean) > len(s_clean) and result:
            extra = "\n".join(e_clean[len(s_clean):])
            result[-1]["expected"] = f"{result[-1]['expected']}\n{extra}".strip()
        return result

    @classmethod
    def sync_fields(
        cls,
        *,
        steps_json: list[dict[str, Any]] | None,
        steps: str | None,
        expected_result: str | None,
    ) -> tuple[list[dict[str, Any]] | None, str, str]:
        """统一同步入口：有 steps_json 时以其为准派生 steps/expected；否则按文本尽力派生 steps_json"""
        if steps_json is not None:
            norm = cls.normalize_steps_json(steps_json)
            derived_steps, derived_exp = cls.steps_json_to_text(norm)
            return norm, derived_steps, derived_exp
        raw_steps = steps or ""
        raw_exp = expected_result or ""
        parsed = cls.text_to_steps_json(raw_steps, raw_exp) if (raw_steps or raw_exp) else None
        return parsed, raw_steps, raw_exp


def normalize_platforms(raw: list[str] | None) -> list[str]:
    if not raw:
        return ["web"]
    out: list[str] = []
    for p in raw:
        val = str(p or "").strip().lower()
        if val in VALID_PLATFORMS and val not in out:
            out.append(val)
    return out or ["web"]


def normalize_case_lifecycle(raw: str | None) -> str:
    val = str(raw or "active").strip().lower()
    if val in ("deprecated", "已废弃", "废弃"):
        return "deprecated"
    return "active"


def normalize_review_status(raw: str | None) -> str:
    val = str(raw or "pending").strip().lower()
    if val in ("approved", "已评审", "评审通过", "通过"):
        return "approved"
    if val in ("rejected", "已驳回", "驳回"):
        return "rejected"
    return "pending"


ALLOWED_ATOMIC_SEQUENCES: frozenset[str] = frozenset(
    {
        "seq_tm_case_number",
        "seq_tm_test_plans_seq",
        "seq_tm_self_tests_seq",
        "seq_tm_test_reports_seq",
        "seq_execution_suites_suite_id",
    }
)


async def next_atomic_seq(db: AsyncSession, seq_name: str, fallback_query=None) -> int:
    """使用 PostgreSQL Sequence 原子递增（严格白名单 + 绑定参数防 SQL 注入）；无序列环境自动兜底"""
    if seq_name not in ALLOWED_ATOMIC_SEQUENCES:
        raise ValueError(f"非法的序列名称: {seq_name}")
    try:
        async with db.begin_nested():
            val = (await db.execute(text("SELECT nextval(:seq)"), {"seq": seq_name})).scalar()
            if val is not None:
                return int(val)
    except Exception:
        pass
    if fallback_query is not None:
        cur = (await db.execute(fallback_query)).scalar() or 0
        return int(cur) + 1
    return 1


async def generate_case_number(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID | None,
    doc_code: str | None = None,
) -> str:
    """生成用例编号：绑定需求文档沿用 TC_{DOC}_{SEQ:03d}，无需求文档用 PG Sequence 生成 TC-{SEQ:05d}"""
    if doc_code:
        prefix = f"TC_{doc_code.strip().upper()}_"
        stmt = (
            select(TestCase.case_number)
            .where(
                TestCase.tenant_id == tenant_id,
                TestCase.case_number.like(f"{prefix}%"),
            )
            .order_by(TestCase.case_number.desc())
            .limit(1)
        )
        if project_id is not None:
            stmt = stmt.where(TestCase.project_id == project_id)
        last_num = (await db.execute(stmt)).scalar()
        next_n = 1
        if last_num:
            tail = last_num[len(prefix):]
            if tail.isdigit():
                next_n = int(tail) + 1
        return f"{prefix}{next_n:03d}"

    seq_val = await next_atomic_seq(
        db,
        "seq_tm_case_number",
        fallback_query=select(func.count(TestCase.id)).where(TestCase.tenant_id == tenant_id),
    )
    return f"TC-{seq_val:05d}"


async def validate_module_parent_no_cycle(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    module_id: uuid.UUID | None,
    new_parent_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
) -> None:
    """移动/新建模块时执行同租户同项目域校验 + 祖先链环路检测，防止 CTE 递归死循环"""
    if new_parent_id is None:
        return
    if module_id is not None and new_parent_id == module_id:
        raise HTTPException(status_code=400, detail="不能将模块设置为自身的父节点")

    visited: set[uuid.UUID] = set()
    if module_id is not None:
        visited.add(module_id)

    cur_id: uuid.UUID | None = new_parent_id
    depth = 0
    while cur_id is not None:
        depth += 1
        if depth > 32:
            raise HTTPException(status_code=400, detail="模块树层级过深或存在环路")
        if cur_id in visited:
            raise HTTPException(status_code=400, detail="目标父模块会导致树形环路，操作已拦截")
        visited.add(cur_id)
        parent = (
            await db.execute(
                select(CaseModuleConfig).where(
                    CaseModuleConfig.id == cur_id,
                    CaseModuleConfig.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if parent is None:
            raise HTTPException(status_code=404, detail="目标父模块不存在")
        if parent.project_id != project_id:
            raise HTTPException(status_code=400, detail="父模块必须与当前模块属于同一项目作用域（或同为公共模块）")
        cur_id = parent.parent_id


async def collect_module_descendant_ids(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    root_module_id: uuid.UUID,
) -> list[uuid.UUID]:
    """获取某模块节点及其全部子孙节点 ID（带环路安全保护）"""
    all_rows = (
        await db.execute(
            select(CaseModuleConfig.id, CaseModuleConfig.parent_id).where(
                CaseModuleConfig.tenant_id == tenant_id
            )
        )
    ).all()
    children_map: dict[uuid.UUID | None, list[uuid.UUID]] = {}
    for mid, pid in all_rows:
        children_map.setdefault(pid, []).append(mid)

    result: list[uuid.UUID] = []
    stack = [root_module_id]
    seen: set[uuid.UUID] = set()
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        result.append(cur)
        stack.extend(children_map.get(cur, []))
    return result


async def resolve_case_set_preview(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    case_set: TMCaseSet,
    target_platform: str | None = None,
) -> dict[str, Any]:
    """解析动态/静态回归用例集，返回命中数、跳过废弃/不适用端数与用例 ID 列表（v2.6 先看数再入轮）"""
    if case_set.kind == "snapshot":
        raw_ids: list[uuid.UUID] = []
        for s in case_set.case_ids_json or []:
            try:
                raw_ids.append(uuid.UUID(str(s)))
            except ValueError:
                continue
        if not raw_ids:
            return {"matched_count": 0, "skipped_count": 0, "case_ids": []}
        rows = list(
            (
                await db.execute(
                    select(TestCase).where(
                        TestCase.tenant_id == tenant_id,
                        TestCase.is_deleted == False,  # noqa: E712
                        TestCase.id.in_(raw_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        matched: list[str] = []
        skipped = len(raw_ids) - len(rows)
        for tc in rows:
            if normalize_case_lifecycle(tc.status) == "deprecated":
                skipped += 1
                continue
            plats = tc.platforms or ["web"]
            if target_platform and target_platform != "mixed" and target_platform not in plats:
                skipped += 1
                continue
            matched.append(str(tc.id))
        return {"matched_count": len(matched), "skipped_count": skipped, "case_ids": matched}

    # Dynamic filter kind
    f = case_set.filter_json or {}
    conditions = [
        TestCase.tenant_id == tenant_id,
        TestCase.is_deleted == False,  # noqa: E712
    ]
    proj_id = f.get("project_id") or (str(case_set.project_id) if case_set.project_id else None)
    if proj_id:
        try:
            conditions.append(TestCase.project_id == uuid.UUID(str(proj_id)))
        except ValueError:
            pass
    if f.get("module_id"):
        try:
            mod_ids = await collect_module_descendant_ids(
                db, tenant_id=tenant_id, root_module_id=uuid.UUID(str(f["module_id"]))
            )
            conditions.append(TestCase.module_id.in_(mod_ids))
        except ValueError:
            pass
    if f.get("priorities"):
        conditions.append(TestCase.priority.in_(list(f["priorities"])))
    if f.get("review_status"):
        rs = f["review_status"]
        if isinstance(rs, list):
            conditions.append(TestCase.review_status.in_(rs))
        else:
            conditions.append(TestCase.review_status == str(rs))
    if f.get("source_defect_only"):
        conditions.append(TestCase.source_defect_id.is_not(None))
    if f.get("search"):
        kw = f"%{str(f['search']).strip()}%"
        conditions.append(or_(TestCase.title.ilike(kw), TestCase.case_number.ilike(kw)))

    rows = list((await db.execute(select(TestCase).where(and_(*conditions)).order_by(TestCase.case_number))).scalars().all())
    matched = []
    skipped = 0
    filter_plats = f.get("platforms") or []
    for tc in rows:
        if normalize_case_lifecycle(tc.status) == "deprecated":
            skipped += 1
            continue
        plats = tc.platforms or ["web"]
        if filter_plats and not any(p in plats for p in filter_plats):
            continue
        if target_platform and target_platform != "mixed" and target_platform not in plats:
            skipped += 1
            continue
        matched.append(str(tc.id))
    return {"matched_count": len(matched), "skipped_count": skipped, "case_ids": matched}
