"""
东八区（Asia/Shanghai）时间与逾期日界线统一计算工具

全平台工作项（缺陷 / 需求 / 任务）、列表筛选、飞书提醒、前端口径 100% 共享：
- 到期日当天（<= due_local_date）不算逾期；
- 次日 00:00:00（Asia/Shanghai）起判定为逾期（overdue）；
- 未逾期但距到期时刻 <= 24 小时判定为临近到期（pre）。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


def today_start_east8(now_utc: datetime | None = None) -> datetime:
    """东八区当日 00:00:00（带 Asia/Shanghai 时区）"""
    now_local = (now_utc or datetime.now(timezone.utc)).astimezone(SHANGHAI_TZ)
    return now_local.replace(hour=0, minute=0, second=0, microsecond=0)


def east8_today(now_utc: datetime | None = None) -> date:
    """东八区当日自然日 date"""
    return today_start_east8(now_utc).date()


def format_due_date_east8(dt: datetime | None) -> str:
    """将 UTC 或 naive datetime 格式化为东八区 YYYY-MM-DD（空返回 '无'）"""
    if not dt:
        return "无"
    if dt.tzinfo is None:
        return dt.strftime("%Y-%m-%d")
    return dt.astimezone(SHANGHAI_TZ).strftime("%Y-%m-%d")


def classify_due_stage_east8(due_dt: datetime | None, now_utc: datetime | None = None) -> str | None:
    """
    东八区日期口径到期阶段判定：
    - 次日 00:00 起返回 `"overdue"`
    - 未逾期但距到期 <= 24h 返回 `"pre"`
    - 其余返回 `None`
    """
    if due_dt is None:
        return None
    now = now_utc or datetime.now(timezone.utc)
    if due_dt.tzinfo is None:
        due_local = due_dt.replace(tzinfo=SHANGHAI_TZ)
    else:
        due_local = due_dt.astimezone(SHANGHAI_TZ)

    now_local = now.astimezone(SHANGHAI_TZ)
    today_local: date = now_local.date()
    due_date_local: date = due_local.date()

    if today_local > due_date_local:
        return "overdue"
    if due_local - now_local <= timedelta(hours=24):
        return "pre"
    return None


def parse_due_datetime(due_dt: datetime | None, custom_data: dict | None = None) -> datetime | None:
    """统一提取工作项截止时间（优先结构化 due_date，兼容旧 custom_data 文本字段）"""
    if due_dt is not None:
        return due_dt
    raw = (custom_data or {}).get("截止时间") or (custom_data or {}).get("due_date")
    if isinstance(raw, str) and raw.strip():
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(raw.strip(), fmt)
                if fmt == "%Y-%m-%d":
                    dt = dt.replace(hour=23, minute=59)
                return dt.replace(tzinfo=SHANGHAI_TZ)
            except ValueError:
                continue
    return None
