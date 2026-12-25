"""过渡期兼容 shim：缺陷路由与时间辅助函数已迁入 app.modules.work_items"""

from app.modules.work_items.defects.api import defects_router as router
from app.modules.work_items.shared.east8_time import (
    SHANGHAI_TZ,
    format_due_date_east8 as _format_due_date_east8,
    today_start_east8 as _today_start_east8,
)

__all__ = [
    "router",
    "SHANGHAI_TZ",
    "_today_start_east8",
    "_format_due_date_east8",
]
