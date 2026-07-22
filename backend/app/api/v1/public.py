"""
免登录公开路由

这个文件里的所有接口都故意不认证(不写 Depends(get_current_active_user)),独立成
文件是为了让"这些路由是刻意公开的"这件事在代码里一眼可见、不会被以后的改动不小心
破坏——其余业务路由文件默认都要认证,不要把公开接口混进那些文件里。

目前只有一个:免登录访问已生成、已脱敏的 AI 测试报告分享链接。
"""

from fastapi import APIRouter, HTTPException, Depends
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_session
from app.models.ai_report import AiReport

router = APIRouter()


@router.get("/ai-reports/{share_token}")
async def get_shared_ai_report(share_token: str, db: AsyncSession = Depends(get_async_session)):
    """
    免登录访问。报告文件在生成时就已经用脱敏后的数据喂给 AI 生成,这里不需要也不做
    二次脱敏——公开与否只取决于 share_token 是否存在且未被撤销(撤销时 share_token
    会被清空,旧链接自然查不到对应记录)。
    """
    result = await db.execute(select(AiReport).where(AiReport.share_token == share_token))
    ai_report = result.scalar_one_or_none()
    if not ai_report or ai_report.status != "completed" or not ai_report.file_path:
        raise HTTPException(status_code=404, detail="分享链接不存在或已失效")
    return FileResponse(ai_report.file_path, media_type="text/html")
