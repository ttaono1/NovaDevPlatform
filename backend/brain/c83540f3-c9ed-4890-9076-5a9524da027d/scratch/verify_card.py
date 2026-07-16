import asyncio
from app.services.notification_service import notification_service
from app.models.defect import Defect
from app.core.database import async_session_factory
from sqlalchemy import select
from sqlalchemy.orm import selectinload

async def test_card_format():
    async with async_session_factory() as db:
        # 1. 找一个存在的缺陷
        stmt = select(Defect).limit(1).options(
            selectinload(Defect.assignees),
            selectinload(Defect.module),
            selectinload(Defect.reporter)
        )
        res = await db.execute(stmt)
        defect = res.scalar_one_or_none()
        
        if not defect:
            print("No defect found to test.")
            return

        print(f"Testing Card format for Defect: {defect.defect_num}")
        
        # 2. 模拟触发通知
        # 注意：这里会尝试发送给所有配置了 feishu 的 channel
        # 如果您想定向测试，可以临时在该方法内打印 payload
        await notification_service.trigger_defect_notification(defect, "manual_notify", db)

if __name__ == "__main__":
    asyncio.run(test_card_format())
