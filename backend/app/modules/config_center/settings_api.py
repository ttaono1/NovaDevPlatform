"""
统一配置中心 API

支持：
- AI 模型配置 CRUD
- 提示词模板管理
- 通知渠道管理
"""

import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete, or_

from app.api.deps import check_permission, get_current_active_user
from app.core.database import get_async_session
from app.models.config import AIModelConfig, NotificationChannel
from app.models.prompt import PromptTemplate
from app.models.user import User

router = APIRouter()


# ============== AI 模型配置 ==============

class AIModelConfigItem(BaseModel):
    id: uuid.UUID
    name: str
    provider: str
    model: str
    api_key: str
    base_url: str | None
    temperature: float = 0.7
    max_tokens: int = 4096
    is_default_generate: bool = False
    is_default_review: bool = False
    is_default_ui_automation: bool = False
    is_default_global: bool = False
    status: str = "unknown"

    class Config:
        from_attributes = True


_API_KEY_MASK_MARKER = "****"


def _mask_ai_model_api_key(raw: str | None, *, include_suffix: bool) -> str:
    """对 AI 模型 API Key 进行分级脱敏：普通用户返回空串，管理员仅展示尾号占位"""
    val = (raw or "").strip()
    if not val or not include_suffix:
        return ""
    return f"{_API_KEY_MASK_MARKER}{val[-4:]}" if len(val) >= 4 else _API_KEY_MASK_MARKER


def _can_view_ai_key_hint(user: User) -> bool:
    if bool(user.is_superuser):
        return True
    perms = set(user.all_permissions or [])
    return bool(perms.intersection({"config:ai:view", "config:ai:edit"}))


def _serialize_ai_model(item: AIModelConfig, *, include_key_suffix: bool) -> AIModelConfigItem:
    model_item = AIModelConfigItem.model_validate(item)
    return model_item.model_copy(
        update={"api_key": _mask_ai_model_api_key(item.api_key, include_suffix=include_key_suffix)}
    )


class AIModelConfigCreate(BaseModel):
    name: str
    provider: str
    model: str
    api_key: str = ""
    base_url: str = ""
    temperature: float = 0.7
    max_tokens: int = 4096
    is_default_global: bool = False


@router.get("/ai-models", response_model=list[AIModelConfigItem])
async def list_ai_models(
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    # Sort: 按创建时间倒序（仅返回当前租户配置；全量对 api_key 脱敏，绝不向前端泄露明文密钥）
    result = await db.execute(
        select(AIModelConfig)
        .where(AIModelConfig.tenant_id == current_user.tenant_id)
        .order_by(AIModelConfig.created_at.desc())
    )
    include_suffix = _can_view_ai_key_hint(current_user)
    return [_serialize_ai_model(row, include_key_suffix=include_suffix) for row in result.scalars().all()]


@router.post("/ai-models", response_model=AIModelConfigItem, status_code=201)
async def create_ai_model(
    data: AIModelConfigCreate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("config:ai:edit")),
):
    item = AIModelConfig(tenant_id=current_user.tenant_id, **data.model_dump())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return _serialize_ai_model(item, include_key_suffix=True)


@router.put("/ai-models/{model_id}", response_model=AIModelConfigItem)
async def update_ai_model(
    model_id: str,
    data: AIModelConfigCreate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("config:ai:edit")),
):
    item = (
        await db.execute(
            select(AIModelConfig).where(
                AIModelConfig.id == uuid.UUID(model_id),
                AIModelConfig.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not item:
        raise HTTPException(404, "模型配置不存在")

    payload = data.model_dump()
    incoming_key = (payload.get("api_key") or "").strip()
    # 留空或沿用脱敏占位符时保留原密钥，避免编辑名称/温度等参数误覆盖真实 API Key
    if not incoming_key or _API_KEY_MASK_MARKER in incoming_key:
        payload.pop("api_key", None)

    for key, value in payload.items():
        setattr(item, key, value)

    await db.commit()
    await db.refresh(item)
    return _serialize_ai_model(item, include_key_suffix=True)


@router.delete("/ai-models/{model_id}")
async def delete_ai_model(
    model_id: str,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("config:ai:edit")),
):
    item = (
        await db.execute(
            select(AIModelConfig).where(
                AIModelConfig.id == uuid.UUID(model_id),
                AIModelConfig.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not item:
        raise HTTPException(404, "模型配置不存在")
    
    await db.delete(item)
    await db.commit()
    return {"message": "删除成功"}


@router.post("/ai-models/{model_id}/test")
async def test_ai_model(
    model_id: str,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("config:ai:edit")),
):
    item = (
        await db.execute(
            select(AIModelConfig).where(
                AIModelConfig.id == uuid.UUID(model_id),
                AIModelConfig.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not item:
        raise HTTPException(404, "模型配置不存在")
    
    provider = item.provider.lower()
    api_key = item.api_key
    model_name = item.model
    base_url = item.base_url

    try:
        from app.services.ai.generator import OpenAILLM, GeminiLLM, CcrProxyLLM

        # 创建临时实例进行测试
        if provider in ["openai", "deepseek", "qwen", "custom", "azure"]:
            llm = OpenAILLM(api_key=api_key, model=model_name, base_url=base_url)
        elif provider == "gemini":
            llm = GeminiLLM(api_key=api_key, model=model_name, base_url=base_url)
        elif provider == "ccr-proxy":
            llm = CcrProxyLLM(api_key=api_key, model=model_name, base_url=base_url)
        else:
            return {"status": "error", "message": f"不支持的提供商: {provider}"}

        # 发送简单的测试消息
        messages = [{"role": "user", "content": "hi"}]
        await llm.generate(messages, max_tokens=10)
        
        # 测试成功，更新状态
        item.status = "connected"
        await db.commit()
        return {"status": "connected", "message": "连通性测试通过"}
        
    except Exception as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f"AI Model test failed: {str(e)}")
        
        # 更新状态为断开
        item.status = "disconnected"
        await db.commit()
        
        # 返回友好的错误信息
        error_msg = str(e)
        
        # 如果包含 Gemini API Error，直接使用
        if "Gemini API Error:" in error_msg:
            friendly_msg = error_msg
        elif "401" in error_msg:
            friendly_msg = "API Key 无效或已过期"
        elif "404" in error_msg:
            friendly_msg = "404: 资源未找到。请检查模型名称是否正确（建议尝试 gemini-1.5-flash 或 gemini-pro）或者 API 版本是否正确。"
        elif "429" in error_msg:
            friendly_msg = "请求过于频繁或配额已耗尽"
        elif "Connection error" in error_msg.lower():
            friendly_msg = "网络连接失败，请检查 Base URL 是否正确或是否需要代理（国内通常无法直连 Google）"
        else:
            friendly_msg = f"测试失败: {error_msg}"
            
        return {"status": "error", "message": friendly_msg}


@router.put("/ai-models/{model_id}/set-default-generate")
async def set_default_generate(
    model_id: str,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("config:ai:edit")),
):
    await db.execute(
        update(AIModelConfig)
        .where(AIModelConfig.tenant_id == current_user.tenant_id)
        .values(is_default_generate=False)
    )
    await db.execute(
        update(AIModelConfig)
        .where(AIModelConfig.id == uuid.UUID(model_id), AIModelConfig.tenant_id == current_user.tenant_id)
        .values(is_default_generate=True)
    )
    await db.commit()
    return {"message": "已设为默认生成模型"}


@router.put("/ai-models/{model_id}/set-default-review")
async def set_default_review(
    model_id: str,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("config:ai:edit")),
):
    await db.execute(
        update(AIModelConfig)
        .where(AIModelConfig.tenant_id == current_user.tenant_id)
        .values(is_default_review=False)
    )
    await db.execute(
        update(AIModelConfig)
        .where(AIModelConfig.id == uuid.UUID(model_id), AIModelConfig.tenant_id == current_user.tenant_id)
        .values(is_default_review=True)
    )
    await db.commit()
    return {"message": "已设为默认评审模型"}


@router.put("/ai-models/{model_id}/set-default-ui")
async def set_default_ui(
    model_id: str,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("config:ai:edit")),
):
    await db.execute(
        update(AIModelConfig)
        .where(AIModelConfig.tenant_id == current_user.tenant_id)
        .values(is_default_ui_automation=False)
    )
    await db.execute(
        update(AIModelConfig)
        .where(AIModelConfig.id == uuid.UUID(model_id), AIModelConfig.tenant_id == current_user.tenant_id)
        .values(is_default_ui_automation=True)
    )
    await db.commit()
    return {"message": "已设为默认UI自动化模型"}


@router.put("/ai-models/{model_id}/set-default-global")
async def set_default_global(
    model_id: str,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("config:ai:edit")),
):
    await db.execute(
        update(AIModelConfig)
        .where(AIModelConfig.tenant_id == current_user.tenant_id)
        .values(is_default_global=False)
    )
    await db.execute(
        update(AIModelConfig)
        .where(AIModelConfig.id == uuid.UUID(model_id), AIModelConfig.tenant_id == current_user.tenant_id)
        .values(is_default_global=True)
    )
    await db.commit()
    return {"message": "已设为全局默认模型"}


# ============== 提示词管理 ==============

class PromptTemplateItem(BaseModel):
    id: uuid.UUID
    name: str
    type: str  # generate / review
    category: str | None = None  # 浏览/管理用的分类,跟type是两回事,不影响运行时按type查询
    content: str
    is_system: bool = False
    is_default: bool = False
    updated_at: datetime

    class Config:
        from_attributes = True


class PromptTemplateCreate(BaseModel):
    name: str
    type: str = "generate"  # generate / review / ui_automation
    category: str | None = None
    content: str


@router.get("/prompts", response_model=list[PromptTemplateItem])
async def list_prompts(
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    result = await db.execute(
        select(PromptTemplate)
        .where(
            PromptTemplate.is_deleted == False,  # noqa: E712
            or_(
                PromptTemplate.tenant_id == current_user.tenant_id,
                PromptTemplate.is_system == True,  # noqa: E712
                PromptTemplate.tenant_id.is_(None),
            ),
        )
        .order_by(
            PromptTemplate.is_system.desc(),
            PromptTemplate.created_at.desc()
        )
    )
    return result.scalars().all()


@router.post("/prompts", response_model=PromptTemplateItem, status_code=201)
async def create_prompt(
    data: PromptTemplateCreate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("config:prompt:edit")),
):
    item = PromptTemplate(tenant_id=current_user.tenant_id, **data.model_dump())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.put("/prompts/{prompt_id}", response_model=PromptTemplateItem)
async def update_prompt(
    prompt_id: str,
    data: PromptTemplateCreate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("config:prompt:edit")),
):
    item = await db.get(PromptTemplate, uuid.UUID(prompt_id))
    if not item or item.is_deleted:
        raise HTTPException(404, "提示词不存在")
    if item.tenant_id is not None and item.tenant_id != current_user.tenant_id:
        raise HTTPException(404, "提示词不存在")
    if item.tenant_id is None and not bool(current_user.is_superuser):
        raise HTTPException(403, "仅超级管理员可修改系统内置全局提示词")

    update_data = data.model_dump()
    if item.is_system:
        update_data["type"] = item.type

    for key, value in update_data.items():
        setattr(item, key, value)

    await db.commit()
    await db.refresh(item)
    return item


@router.delete("/prompts/{prompt_id}")
async def delete_prompt(
    prompt_id: str,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("config:prompt:delete")),
):
    item = await db.get(PromptTemplate, uuid.UUID(prompt_id))
    if not item or item.is_deleted:
        raise HTTPException(404, "提示词不存在")
    if item.tenant_id is not None and item.tenant_id != current_user.tenant_id:
        raise HTTPException(404, "提示词不存在")
    if item.is_system:
        raise HTTPException(400, "系统内置提示词不允许删除")
    if item.tenant_id is None and not bool(current_user.is_superuser):
        raise HTTPException(403, "仅超级管理员可删除全局提示词")

    await db.delete(item)
    await db.commit()
    return {"message": "删除成功"}


@router.post("/prompts/{prompt_id}/set-default")
async def set_default_prompt(
    prompt_id: str,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("config:prompt:edit")),
):
    """设置为默认提示词（严格按当前租户作用域清除同类型的其他默认，严禁影响其他租户）"""
    item = await db.get(PromptTemplate, uuid.UUID(prompt_id))
    if not item or item.is_deleted:
        raise HTTPException(404, "提示词不存在")
    if item.tenant_id is not None and item.tenant_id != current_user.tenant_id:
        raise HTTPException(404, "提示词不存在")
    if item.tenant_id is None and not bool(current_user.is_superuser):
        raise HTTPException(403, "仅超级管理员可修改系统内置提示词默认状态")

    clear_cond = (
        or_(PromptTemplate.tenant_id.is_(None), PromptTemplate.tenant_id == current_user.tenant_id)
        if item.tenant_id is None
        else (PromptTemplate.tenant_id == current_user.tenant_id)
    )
    await db.execute(
        update(PromptTemplate)
        .where(PromptTemplate.type == item.type, clear_cond)
        .values(is_default=False)
    )

    item.is_default = True
    await db.commit()
    await db.refresh(item)
    return {"message": "设置成功"}


# ============== 通知管理 ==============

class NotificationChannelItem(BaseModel):
    id: uuid.UUID
    name: str
    type: str  # feishu / wechat / dingtalk
    webhook: str
    secret: str | None = ""
    enabled: bool = True
    events: list[str] = Field(default_factory=list)

    class Config:
        from_attributes = True


class NotificationChannelCreate(BaseModel):
    name: str
    type: str
    webhook: str
    secret: str = ""
    enabled: bool = True
    events: list[str] = Field(default_factory=list)


@router.get("/notifications", response_model=list[NotificationChannelItem])
async def list_notifications(
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("config:notify:view")),
):
    result = await db.execute(
        select(NotificationChannel)
        .where(NotificationChannel.tenant_id == current_user.tenant_id)
        .order_by(NotificationChannel.created_at.desc())
    )
    return result.scalars().all()


@router.post("/notifications", response_model=NotificationChannelItem, status_code=201)
async def create_notification(
    data: NotificationChannelCreate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("config:notify:edit")),
):
    item = NotificationChannel(tenant_id=current_user.tenant_id, **data.model_dump())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.put("/notifications/{channel_id}", response_model=NotificationChannelItem)
async def update_notification(
    channel_id: str,
    data: NotificationChannelCreate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("config:notify:edit")),
):
    item = (
        await db.execute(
            select(NotificationChannel).where(
                NotificationChannel.id == uuid.UUID(channel_id),
                NotificationChannel.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not item:
        raise HTTPException(404, "通知渠道不存在")
    
    for key, value in data.model_dump().items():
        setattr(item, key, value)
    
    await db.commit()
    await db.refresh(item)
    return item


@router.delete("/notifications/{channel_id}")
async def delete_notification(
    channel_id: str,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("config:notify:edit")),
):
    item = (
        await db.execute(
            select(NotificationChannel).where(
                NotificationChannel.id == uuid.UUID(channel_id),
                NotificationChannel.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not item:
        raise HTTPException(404, "通知渠道不存在")
    
    await db.delete(item)
    await db.commit()
    return {"message": "删除成功"}


@router.post("/notifications/{channel_id}/test")
async def test_notification(
    channel_id: str,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("config:notify:edit")),
):
    """通过 L0 notification_center 真实发送一条测试消息并落库投递审计"""
    from app.modules.notification_center.facade import notification_center

    item = (
        await db.execute(
            select(NotificationChannel).where(
                NotificationChannel.id == uuid.UUID(channel_id),
                NotificationChannel.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if not item:
        raise HTTPException(404, "通知渠道不存在")
    try:
        return await notification_center.test_channel(
            db,
            item,
            test_recipient_email=current_user.email,
        )
    except Exception as exc:
        raise HTTPException(400, f"渠道连通性测试失败: {exc}") from exc


# Helper functions for other services
async def get_ai_model(model_id: str) -> dict | None:
    from app.core.database import async_session_factory
    async with async_session_factory() as db:
        item = await db.get(AIModelConfig, uuid.UUID(model_id))
        if item:
            # Convert to dict for compatibility
            return {
                "id": str(item.id),
                "name": item.name,
                "provider": item.provider,
                "model": item.model,
                "api_key": item.api_key,
                "base_url": item.base_url,
                "temperature": item.temperature,
                "max_tokens": item.max_tokens
            }
    return None


async def get_default_global_ai_model() -> dict | None:
    """
    查 is_default_global 标记的全局默认模型，返回与 get_ai_model 同构的 dict。

    这是最后兜底：专项默认（is_default_generate / is_default_review /
    is_default_ui_automation）都解析不到时，各功能回落到这个全局默认；再没有才
    退回 get_llm_service() 的环境变量兜底。
    """
    from sqlalchemy import select
    from app.core.database import async_session_factory
    async with async_session_factory() as db:
        stmt = select(AIModelConfig).where(AIModelConfig.is_default_global == True)  # noqa: E712
        item = (await db.execute(stmt)).scalars().first()
        if item:
            return {
                "id": str(item.id),
                "name": item.name,
                "provider": item.provider,
                "model": item.model,
                "api_key": item.api_key,
                "base_url": item.base_url,
                "temperature": item.temperature,
                "max_tokens": item.max_tokens,
            }
    return None


async def get_default_ai_model() -> dict | None:
    """
    查 is_default_ui_automation 标记的默认AI模型，不需要调用方先知道具体的 model_id——
    跟 get_default_prompt_by_type 是同一个模式，修复此前 model_id 没传时直接
    OpenAILLM() 裸实例化(没有api_key，构造Authorization header 时变成非法的
    "Bearer " 直接崩)的问题。

    刻意不做"随便挑一个模型兜底"——is_default_generate/普通默认模型不一定支持多模态
    (传图片)，AI 视觉复核这个场景传了图但模型看不懂图，比直接报错更隐蔽、更难排查。
    只信任 is_default_ui_automation 这个专门为"UI自动化/视觉类任务"准备的标记（管理员
    手动打的，隐含了"这个模型能处理图片"这层判断），没有就返回 None，交给调用方提示
    用户去界面上显式选一个模型，而不是替用户瞎猜。
    """
    from sqlalchemy import select
    from app.core.database import async_session_factory
    async with async_session_factory() as db:
        stmt = select(AIModelConfig).where(AIModelConfig.is_default_ui_automation == True)  # noqa: E712
        item = (await db.execute(stmt)).scalars().first()
        if item:
            return {
                "id": str(item.id),
                "name": item.name,
                "provider": item.provider,
                "model": item.model,
                "api_key": item.api_key,
                "base_url": item.base_url,
                "temperature": item.temperature,
                "max_tokens": item.max_tokens,
            }
    return None


async def get_prompt(prompt_id: str) -> dict | None:
    from app.core.database import async_session_factory
    async with async_session_factory() as db:
        item = await db.get(PromptTemplate, uuid.UUID(prompt_id))
        if item:
            return {
                "id": str(item.id),
                "name": item.name,
                "type": item.type,
                "content": item.content,
                "is_system": item.is_system
            }
    return None


async def get_default_prompt_by_type(prompt_type: str) -> dict | None:
    """
    按 type 查系统默认提示词(is_system=True),不需要调用方先知道具体的prompt_id。
    用于"没有显式指定prompt_id时,应该去数据库找默认模板,而不是一直用Python里硬编码的常量"
    这个场景——之前 generator.py 的 generate_api_test_case/extract_project_common_rules
    只有在显式传了 prompt_id 时才会读数据库,平时全部用硬编码常量,等于导入了提示词表也没人读。
    """
    from sqlalchemy import select
    from app.core.database import async_session_factory
    async with async_session_factory() as db:
        stmt = select(PromptTemplate).where(
            PromptTemplate.is_system == True,  # noqa: E712
            PromptTemplate.type == prompt_type,
        )
        item = (await db.execute(stmt)).scalars().first()
        if item:
            return {
                "id": str(item.id),
                "name": item.name,
                "type": item.type,
                "content": item.content,
                "variables": item.variables,
                "is_system": item.is_system,
            }
    return None

async def handle_gemini_response(response):
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as e:
        # 捕获并记录详细错误体
        try:
            err_json = e.response.json()
            err_msg = err_json.get("error", {}).get("message", str(e))
        except:
            err_msg = e.response.text or str(e)
        raise Exception(f"Gemini API Error: {err_msg}")
    
    return response.json()
