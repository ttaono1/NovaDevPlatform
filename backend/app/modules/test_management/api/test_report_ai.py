"""
测试报告 AI 总结 —— 给 ai-work-testing（测试管理卫星服务）的功能测试报告打结论/风险草稿。

跟本项目原有的 AI 报告（services/ai/report_generator.py + AiReport，针对 AI-TestOps 自己
的接口测试执行、异步生成完整 HTML）不是一回事：这里是一个**轻量同步**端点，输入是
ai-work-testing 拼好的一份纯统计事实（用例通过率 + 缺陷聚合，已在它那边脱敏到只剩聚合
数字与少量标题），输出就两段中文文本 {conclusion, risks}，回去填进它报告详情页的两个
文本框（人审后才保存）。不落库、不生成文件、不做分享链接。

复用现成管线：
  - TestCaseGenerator._get_llm(model_id)      —— model_id 省略时回退系统默认模型
  - TestCaseGenerator._get_prompt_by_type_or_default("test_report_summary", 兜底常量)
        —— DB 里有 is_system 的同 type 模板就用它（可在设置页编辑），否则用下面的硬编码兜底

鉴权：Depends(get_current_active_user)。ai-work-testing 是服务端直连本端点，转发
X-Internal-Secret + X-Webtmux-Username/Full-Name/Role（见 app/api/deps.py::get_current_user
的内部密钥分支），据此解析出点按钮的那个人的影子用户。
"""

import json
import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.config import AIModelConfig
from app.models.user import User
from app.services.ai.generator import TestCaseGenerator
from app.services.ai.report_generator import _strip_markdown_fence

router = APIRouter()
logger = logging.getLogger(__name__)


async def _resolve_default_model_id(db: AsyncSession, tenant_id) -> str | None:
    """未显式指定 model_id 时，按租户隔离取默认模型（评审 > 生成 > 全局默认）"""
    for col in (
        AIModelConfig.is_default_review,
        AIModelConfig.is_default_generate,
        AIModelConfig.is_default_global,
    ):
        if col is None:
            continue
        m = (
            await db.execute(
                select(AIModelConfig).where(
                    AIModelConfig.tenant_id == tenant_id,
                    col == True,  # noqa: E712
                )
            )
        ).scalars().first()
        if m:
            return str(m.id)
    return None


# 硬编码兜底提示词：数据库还没导入 type="test_report_summary" 的系统模板时用这个。
# 约定含 {{report_data}} 占位符，且严格要求模型只输出 {"conclusion","risks"} 的 JSON。
_FALLBACK_PROMPT = """你是一名资深测试负责人。下面是一份功能测试报告的统计事实（JSON）：

{{report_data}}

请基于这些数据，用简体中文写两段话：
1. conclusion（测试结论）：概述测试范围与执行情况、通过率、是否达到发布标准的判断，客观、克制，不要编造数据里没有的信息。
2. risks（风险点）：指出遗留缺陷、未覆盖或阻塞项带来的风险，以及上线前的建议；没有明显风险就如实说明。

只输出一个 JSON 对象，不要任何额外解释或 markdown 代码块，格式严格为：
{"conclusion": "……", "risks": "……"}"""


class SummarizeReq(BaseModel):
    # facts 是 ai-work-testing 拼好的结构化事实（scope/plan_name/component_name/stats/rounds/defects）。
    # 本端点不关心其内部结构，原样序列化进提示词即可，字段演进不用改这里。
    facts: dict
    model_id: str | None = None  # 省略则用系统默认模型


class SummarizeResp(BaseModel):
    conclusion: str
    risks: str
    model_name: str = ""


def _parse_summary(raw: str) -> tuple[str, str]:
    """把 LLM 输出解析成 (conclusion, risks)。优先按约定的 JSON 解析；模型不听话时兜底成
    整段塞进 conclusion，保证前端总能拿到点东西，不至于一次调用白跑。"""
    text = _strip_markdown_fence(raw).strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return str(obj.get("conclusion", "")).strip(), str(obj.get("risks", "")).strip()
    except (json.JSONDecodeError, ValueError):
        pass
    return text, ""


@router.post("/summarize", response_model=SummarizeResp)
async def summarize_test_report(
    req: SummarizeReq,
    db: AsyncSession = Depends(get_async_session),
    _user: User = Depends(get_current_active_user),
) -> SummarizeResp:
    # model_id 省略时解析一个已配置的默认模型，避免 _get_llm 落到 MockLLM 返回空结论。
    model_id = req.model_id or await _resolve_default_model_id(db, _user.tenant_id)
    gen = TestCaseGenerator()
    llm, model_config = await gen._get_llm(model_id)
    prompt = await gen._get_prompt_by_type_or_default("test_report_summary", _FALLBACK_PROMPT)

    final_prompt = prompt.replace(
        "{{report_data}}", json.dumps(req.facts, ensure_ascii=False, indent=2)
    )
    response = await llm.generate(
        messages=[{"role": "user", "content": final_prompt}],
        temperature=0.3,
        max_tokens=2000,  # 两段中文结论，够用；比 HTML 报告的 24000 小得多
    )
    conclusion, risks = _parse_summary(response.content)
    model_name = (model_config or {}).get("name") or (model_config or {}).get("model") or ""
    logger.info("test-report summarize done: model=%s concl_len=%d", model_name, len(conclusion))
    return SummarizeResp(conclusion=conclusion, risks=risks, model_name=model_name)
