"""
AI 快速新建场景：自然语言意图 -> 接口目录检索/编排 -> 场景草稿

用户只输入一句自然语言描述，AI 从项目现有的接口资产目录里挑选并编排出一条链路。
遇到目录里有歧义（同名接口多个）或缺少关键接口时，AI 会反过来问用户一个具体问题，
前端把问题当一条对话展示、用户回答后带着历史 conversation 再调一次本接口，
最多追问 3 轮，超过后强制收敛出一版"尽力而为"的方案。

设计上刻意不让 LLM 自己编造请求 URL/method：每个生成的步骤都必须挂钩一个真实存在的
ApiAsset（source_asset_id），LLM 只输出对该资产原始 config 的覆盖增量
（config_overrides，通常是测试数据），本接口负责在服务端合并成最终的 step_config，
这样从根源上杜绝"接口地址是模型编的"这种高风险幻觉。

本接口只是"生成方案"，不落库——真正建场景走 POST /test-scenarios（带 steps 字段）。
"""
import json
import logging
import re
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.modules.specialized_testing.api import _resolve_llm
from app.modules.config_center.settings_api import get_default_prompt_by_type, get_prompt
from app.core.database import get_async_session
from app.models.api_asset import ApiAsset, ApiModule, ProtocolType
from app.models.config import AIModelConfig
from app.models.test_step import TestStep
from app.models.user import User

logger = logging.getLogger(__name__)

router = APIRouter()

_PROMPT_TYPE = "api_generate_scenario_from_intent"
_MAX_CLARIFICATION_ROUNDS = 3
_FALLBACK_PROMPT = (
    "你是一位资深接口测试工程师，请根据用户意图和提供的接口目录编排一条场景链路，"
    "严格按 status(need_clarification/ready) 判别的 JSON 格式输出。"
)


class ConversationTurn(BaseModel):
    role: str = Field(..., description="user 或 assistant")
    content: str


class GenerateScenarioRequest(BaseModel):
    project_id: Optional[UUID] = Field(None, description="限定在该项目的接口资产目录内挑选；为空则用全局资产")
    space: str = Field("baseline", description="场景所属空间: baseline/dev/test")
    description: str = Field(..., min_length=1, description="用户的自然语言意图描述")
    conversation: list[ConversationTurn] = Field(default_factory=list, description="历史追问-回答记录")
    model_id: Optional[str] = Field(None, description="指定使用的 AI 模型，不传则用全局默认")
    prompt_id: Optional[str] = Field(None, description="指定使用的提示词模板，不传则用该类型的系统默认模板")


class GeneratedStep(BaseModel):
    """已经在服务端把 asset.config 和 LLM 的 config_overrides 合并好的步骤，
    形状直接对齐 TestScenarioCreate.steps（StepCreateBase），前端确认后原样提交即可。"""
    name: str
    asset_id: str
    order_index: int
    step_type: str
    step_config: dict[str, Any]
    extractors: list[dict[str, Any]] = Field(default_factory=list)
    assertions: list[dict[str, Any]] = Field(default_factory=list)
    pre_script: Optional[str] = None
    post_script: Optional[str] = None


class GenerateScenarioResponse(BaseModel):
    status: str  # need_clarification / ready
    question: Optional[str] = None
    scenario_name: Optional[str] = None
    scenario_description: Optional[str] = None
    steps: list[GeneratedStep] = Field(default_factory=list)


def _strip_json_fence(content: str) -> str:
    text = content.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    return fence_match.group(1).strip() if fence_match else text


async def _resolve_default_model_id(db: AsyncSession) -> Optional[str]:
    """
    _resolve_llm(None) 直接兜底构造一个裸的 OpenAILLM()（不读数据库配置），实测在这台机器上
    会因为连不上默认 base_url 报 httpcore.ConnectError——那只是 specialized_testing.py
    给它自己场景用的简单兜底，不是"真正配置好的默认模型"。这里改成跟 ui_test_service.py
    一致的降级顺序：默认生成模型 -> 任意一个已配置的模型，取到 id 后再交给 _resolve_llm
    去按 provider 构造真正可用的 LLM 实例。
    """
    stmt = select(AIModelConfig).where(AIModelConfig.is_default_generate == True)  # noqa: E712
    cfg = (await db.execute(stmt)).scalars().first()
    if not cfg:
        # 没设默认生成模型时，优先挑一个 status=connected（之前测试连接成功过）的，
        # 不要随手 limit(1) 抓到一个从没验证过、大概率连不上的配置
        stmt = select(AIModelConfig).order_by(
            (AIModelConfig.status == "connected").desc()
        ).limit(1)
        cfg = (await db.execute(stmt)).scalars().first()
    return str(cfg.id) if cfg else None


async def _build_asset_catalog(
    db: AsyncSession,
    project_id: Optional[UUID],
    space: str = "baseline",
    owner_id: Optional[UUID] = None,
) -> list[ApiAsset]:
    """v1 范围只覆盖 HTTP 协议的接口资产（MQTT/WebSocket 场景编排规则差异大，暂不支持），按当前空间过滤"""
    query = select(ApiAsset).where(
        ApiAsset.protocol_type == ProtocolType.HTTP,
        ApiAsset.space == (space or "baseline"),
        ApiAsset.is_deleted == False,  # noqa: E712
    )
    if space == "dev" and owner_id:
        query = query.where(ApiAsset.owner_id == owner_id)
    if project_id:
        query = query.where(ApiAsset.project_id == project_id)
    result = await db.execute(query.order_by(ApiAsset.name))
    return list(result.scalars().all())


async def _build_module_names(db: AsyncSession, assets: list[ApiAsset]) -> dict[UUID, str]:
    """接口资产按模块树分组管理（如"Tips 模块"），用户描述里经常直接提模块名，
    跟标签是两个独立的过滤维度——标签是"冒烟/全量"这种横切属性，模块是"这个接口
    属于哪块业务"，两者会同时出现且必须都满足(交集)，不能只按其中一个过滤。"""
    module_ids = {a.module_id for a in assets if a.module_id}
    if not module_ids:
        return {}
    result = await db.execute(select(ApiModule).where(ApiModule.id.in_(module_ids)))
    return {m.id: m.name for m in result.scalars().all()}


def _filter_assets_by_mentioned_keywords(
    assets: list[ApiAsset],
    module_names: dict[UUID, str],
    description: str,
) -> list[ApiAsset]:
    """
    实测一个真实项目(MDP)有 63 个接口资产，但用户想要"关于 tips 的冒烟用例"——
    这是标签(冒烟)和模块(Tips 模块)两个维度的交集：项目里同时存在一个跟 Tips 模块
    完全无关、但恰好也打了"冒烟"标签的接口("8.1 SDK 事件批量上报"，属于"数据采集"
    模块)，如果只按标签过滤会把它也算进去，是错的；Tips 模块下 16 个接口里也只有
    2 个真正打了"冒烟"标签，如果只按模块过滤又会把没打标签的那 14 个也带上。
    两个维度都存在时必须同时满足(交集)。字符串匹配都不调 LLM，纯确定性判断：
    标签整体作为子串判断；模块名按空格分词，命中任意一个词就算模块匹配上
    (比如模块名"Tips 模块"里的"Tips"能在英文原词大小写不敏感地匹配到描述里的"tips")。
    """
    desc_lower = description.lower()

    all_tags: set[str] = set()
    for a in assets:
        all_tags.update(a.tags or [])
    mentioned_tags = {t for t in all_tags if t and t in description}

    mentioned_module_ids: set[UUID] = set()
    for module_id, name in module_names.items():
        tokens = [tok for tok in re.split(r"\s+", name) if tok]
        if any(tok.lower() in desc_lower for tok in tokens):
            mentioned_module_ids.add(module_id)

    filtered = assets
    if mentioned_tags:
        filtered = [a for a in filtered if mentioned_tags & set(a.tags or [])]
    if mentioned_module_ids:
        filtered = [a for a in filtered if a.module_id in mentioned_module_ids]
    return filtered


def _catalog_to_text(assets: list[ApiAsset], module_names: dict[UUID, str]) -> str:
    lines = []
    for a in assets:
        method = (a.config or {}).get("method", "?")
        url = (a.config or {}).get("url", "?")
        desc = (a.description or "").strip().replace("\n", " ")[:100]
        tags = ",".join(a.tags or []) or "无"
        module = module_names.get(a.module_id, "无") if a.module_id else "无"
        lines.append(f"- id={a.id} | {a.name} | {method} {url} | 模块:{module} | 标签:{tags} | {desc}")
    return "\n".join(lines) if lines else "(该项目下没有可用的 HTTP 接口资产)"


def _build_messages(
    instruction: str,
    catalog_text: str,
    description: str,
    conversation: list[ConversationTurn],
    round_index: int,
) -> list[dict[str, str]]:
    system_content = f"{instruction}\n\n## 项目接口目录\n{catalog_text}\n\n## 当前是第 {round_index} 轮"
    if round_index > _MAX_CLARIFICATION_ROUNDS:
        system_content += "（已达追问上限，本轮必须直接输出 status=ready 的最终方案，不能再追问）"
    messages = [{"role": "system", "content": system_content}]
    messages.append({"role": "user", "content": description})
    for turn in conversation:
        messages.append({"role": turn.role, "content": turn.content})
    return messages


_VALID_ASSERTION_TYPES = {"status_code", "jsonpath", "contains", "regex", "range", "script"}
_VALID_OPERATORS = {"eq", "ne", "gt", "lt", "gte", "lte", "contains", "not_contains", "regex", "exists", "not_exists", "is_null", "not_null"}
# LLM 偶尔会用更符合直觉但平台不支持的 operator（比如 is_not_null），
# 这里按等价语义改写，而不是让创建场景时报一堆用户看不懂的字段路径校验错误。
# exists/not_exists/is_null/not_null 已是平台一等公民算子，不再改写，直接用。
_OPERATOR_ALIASES: dict[str, tuple[str, Any]] = {
    "is_not_null": ("not_null", None),
}


def _normalize_assertions(raw_assertions: list[dict]) -> list[dict]:
    """把 LLM 输出的断言里不合法的 operator 归一化；真识别不了的整条丢弃（少一条断言
    不影响场景整体可用，比场景直接创建失败要好）。"""
    normalized = []
    for a in raw_assertions or []:
        assertion_type = a.get("assertion_type")
        if assertion_type not in _VALID_ASSERTION_TYPES:
            continue
        operator = a.get("operator", "eq")
        expected = a.get("expected")
        if operator in _OPERATOR_ALIASES:
            operator, expected = _OPERATOR_ALIASES[operator]
        if operator not in _VALID_OPERATORS:
            continue
        normalized.append({**a, "assertion_type": assertion_type, "operator": operator, "expected": expected})
    return normalized


async def _build_reference_steps(db: AsyncSession, asset_ids: list[str]) -> dict[str, TestStep]:
    """
    asset.config 里通常已经带了 pre_script/assertions/extractors（见 _asset_pre_script 等），
    这里查已有场景里用过这个资产的步骤只是兜底：极少数老资产可能是在这套约定之前建的，
    config 里没有，但恰好在某个已有场景里被人工补全过 pre_script/extractors，那种情况下
    退而求其次继承过来，好过完全空着。取每个资产最近一次的用法。
    """
    if not asset_ids:
        return {}
    uuid_ids = [UUID(a) for a in asset_ids]
    stmt = (
        select(TestStep)
        .where(TestStep.asset_id.in_(uuid_ids))
        .order_by(TestStep.asset_id, TestStep.updated_at.desc())
    )
    result = await db.execute(stmt)
    reference: dict[str, TestStep] = {}
    for step in result.scalars().all():
        key = str(step.asset_id)
        if key not in reference:  # 按 updated_at desc 排过序，每个 asset_id 第一条即最新
            reference[key] = step
    return reference


def _merge_by_name(base: list[dict], additional: list[dict]) -> list[dict]:
    """base(资产自带/已有场景验证过的)优先，additional(LLM 新提的)只补充没覆盖到的变量名"""
    seen_names = {e.get("name") for e in base}
    merged = list(base)
    for e in additional:
        if e.get("name") not in seen_names:
            merged.append(e)
            seen_names.add(e.get("name"))
    return merged


def _merge_assertions(base: list[dict], additional: list[dict]) -> list[dict]:
    """按 (assertion_type, path) 去重，base(资产自带的)优先，避免同一个字段被断言两遍"""
    seen = {(a.get("assertion_type"), a.get("path")) for a in base}
    merged = list(base)
    for a in additional:
        key = (a.get("assertion_type"), a.get("path"))
        if key not in seen:
            merged.append(a)
            seen.add(key)
    return merged


_EXTRACTOR_TYPE_ALIASES = {"json_path": "jsonpath", "xml_path": "xpath"}
_VALID_EXTRACTOR_TYPES = {"jsonpath", "xpath", "regex", "header"}


def _asset_extractors(config: dict) -> list[dict]:
    """
    资产管理页面自己录入 extractors 时用的是 {name, path, type, description} 这套字段名
    （比如 type 写的是 "json_path" 带下划线），跟 ExtractorConfig 要的
    {name, source, path, extractor_type}（"jsonpath" 不带下划线）对不上，这里转换一下。
    """
    result = []
    for e in (config or {}).get("extractors") or []:
        etype = _EXTRACTOR_TYPE_ALIASES.get(e.get("extractor_type") or e.get("type"), e.get("extractor_type") or e.get("type"))
        if etype not in _VALID_EXTRACTOR_TYPES or not e.get("name") or not e.get("path"):
            continue
        result.append({
            "name": e["name"],
            "source": e.get("source") or "body",
            "path": e["path"],
            "extractor_type": etype,
        })
    return result


def _asset_assertions(config: dict) -> list[dict]:
    """同上：资产里的断言字段名是 {type, description}，转成 {assertion_type, message} 再走
    已有的 _normalize_assertions 做一遍 operator 校验/归一化。"""
    raw = []
    for a in (config or {}).get("assertions") or []:
        raw.append({
            "assertion_type": a.get("assertion_type") or a.get("type"),
            "path": a.get("path"),
            "operator": a.get("operator", "eq"),
            "expected": a.get("expected"),
            "message": a.get("message") or a.get("description"),
        })
    return _normalize_assertions(raw)


_NON_STEP_CONFIG_KEYS = ("assertions", "extractors", "pre_script", "post_script")


def _merge_step(
    asset_by_id: dict[str, ApiAsset],
    reference_steps: dict[str, TestStep],
    raw_step: dict[str, Any],
    index: int,
) -> GeneratedStep:
    asset_id = str(raw_step.get("source_asset_id") or "")
    asset = asset_by_id.get(asset_id)
    if asset is None:
        raise ValueError(f"生成结果引用了目录里不存在的接口 id: {asset_id!r}")

    asset_config = asset.config or {}
    overrides = raw_step.get("config_overrides") or {}
    # url/method 不允许被覆盖：请求地址只能来自资产本身，防止模型编造接口地址
    overrides.pop("url", None)
    overrides.pop("method", None)
    merged_config = {**asset_config, **overrides}
    merged_config["type"] = "http"
    # pre_script/post_script/assertions/extractors 不属于 HttpStepConfig，
    # 单独拎出来提到 TestStep 自己的同名字段，不要混在 step_config 里
    for key in _NON_STEP_CONFIG_KEYS:
        merged_config.pop(key, None)

    # 资产自带的 pre_script/post_script/assertions/extractors 是权威基线（资产管理页面
    # 录入接口时就配好的，比如签名逻辑、固定的状态码断言）；已有场景里用过这个资产的步骤
    # 只是老资产没配全时的兜底。LLM 自己新提的提取器/断言只在没有重名/重复时追加。
    ref = reference_steps.get(asset_id)
    pre_script = asset_config.get("pre_script") or (ref.pre_script if ref else None) or None
    post_script = asset_config.get("post_script") or (ref.post_script if ref else None) or None

    base_extractors = _asset_extractors(asset_config) or ((ref.extractors if ref else None) or [])
    base_assertions = _asset_assertions(asset_config)

    return GeneratedStep(
        name=raw_step.get("name") or asset.name,
        asset_id=asset_id,
        order_index=index,
        step_type="http",
        step_config=merged_config,
        extractors=_merge_by_name(base_extractors, raw_step.get("extractors") or []),
        assertions=_merge_assertions(base_assertions, _normalize_assertions(raw_step.get("assertions") or [])),
        pre_script=pre_script,
        post_script=post_script,
    )


@router.post("", response_model=GenerateScenarioResponse)
async def generate_scenario(
    data: GenerateScenarioRequest,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """自然语言意图 -> 接口编排方案（可能需要多轮追问）"""
    space = data.space if data.space in ("baseline", "dev", "test") else "baseline"
    assets = await _build_asset_catalog(
        db,
        data.project_id,
        space=space,
        owner_id=current_user.id if space == "dev" else None,
    )
    module_names = await _build_module_names(db, assets)
    assets = _filter_assets_by_mentioned_keywords(assets, module_names, data.description)
    asset_by_id = {str(a.id): a for a in assets}
    catalog_text = _catalog_to_text(assets, module_names)

    if data.prompt_id:
        prompt = await get_prompt(data.prompt_id)
    else:
        prompt = await get_default_prompt_by_type(_PROMPT_TYPE)
    instruction = prompt["content"] if prompt else _FALLBACK_PROMPT

    round_index = sum(1 for t in data.conversation if t.role == "user") + 1
    messages = _build_messages(instruction, catalog_text, data.description, data.conversation, round_index)

    model_id = data.model_id or await _resolve_default_model_id(db)
    if not model_id:
        raise HTTPException(status_code=400, detail="还没有配置可用的 AI 模型，请先在「设置 -> AI 模型配置」里添加一个")
    llm = await _resolve_llm(model_id)
    try:
        llm_response = await llm.generate(messages)
    except Exception as e:
        logger.exception("AI 生成场景失败: LLM 调用出错")
        raise HTTPException(status_code=502, detail=f"AI 服务调用失败: {e}") from e

    try:
        parsed = json.loads(_strip_json_fence(llm_response.content))
    except json.JSONDecodeError:
        logger.warning("AI 生成场景失败: 输出不是合法 JSON, 原始内容: %s", llm_response.content[:500])
        raise HTTPException(status_code=502, detail="AI 输出格式异常，请重试")

    status = parsed.get("status")
    if status == "need_clarification":
        question = parsed.get("question") or "能否再描述得具体一些？"
        return GenerateScenarioResponse(status="need_clarification", question=question)

    if status != "ready":
        raise HTTPException(status_code=502, detail=f"AI 输出了未知的 status: {status!r}")

    raw_steps = parsed.get("steps") or []
    used_asset_ids = [str(s.get("source_asset_id")) for s in raw_steps if s.get("source_asset_id")]
    reference_steps = await _build_reference_steps(db, used_asset_ids)
    try:
        steps = [_merge_step(asset_by_id, reference_steps, s, i) for i, s in enumerate(raw_steps)]
    except ValueError as e:
        raise HTTPException(status_code=502, detail=str(e))

    return GenerateScenarioResponse(
        status="ready",
        scenario_name=parsed.get("scenario_name") or data.description[:50],
        scenario_description=parsed.get("scenario_description"),
        steps=steps,
    )
