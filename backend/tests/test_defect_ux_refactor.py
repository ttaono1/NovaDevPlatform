"""
NovaDev 缺陷模块体验重构 v3.1 单元测试（标准库 unittest.TestCase，兼容 unittest discover）：
1. 东八区逾期日界线（今天到期上午 9 点不算逾期，昨日到期精准命中，与 reminders.py 100% 同口径）
2. 批量指派飞书汇总卡片构建（列出前 5 条 + 溢出提示 + 我的待办按钮）
3. 批量更新与单条更新 Schema 校验（含 due_date 暴露、单次上限 50 条）
"""

from datetime import datetime, timedelta, timezone
import unittest
import uuid
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from app.modules.work_items.shared.east8_time import (
    format_due_date_east8 as _format_due_date_east8,
    today_start_east8 as _today_start_east8,
)
from app.modules.ai_platform.im.cards import build_batch_defects_assigned_card
from app.modules.ai_platform.im.reminders import classify_due_stage_east8
from app.schemas.defect import DefectBatchUpdate, DefectCreate, DefectUpdate

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


class DefectUxRefactorTestCase(unittest.TestCase):
    def test_east8_overdue_boundary_matches_reminders(self):
        today_start = _today_start_east8()
        self.assertEqual(today_start.tzinfo, SHANGHAI_TZ)
        self.assertEqual((today_start.hour, today_start.minute, today_start.second), (0, 0, 0))

        # 今天到期（当日 00:00 +08:00）：SQL `due_date < today_start` 必须为 False，reminders 也不得判 overdue
        due_today = today_start
        now_9am_east8 = today_start.replace(hour=9)
        self.assertFalse(due_today < today_start)
        self.assertNotEqual(
            classify_due_stage_east8(due_today, now_utc=now_9am_east8.astimezone(timezone.utc)),
            "overdue",
        )

        # 昨天到期（昨日 00:00 / 23:59:59 +08:00）：SQL 与 reminders 均精准命中 overdue
        due_yesterday_start = today_start - timedelta(days=1)
        due_yesterday_end = today_start - timedelta(seconds=1)
        self.assertTrue(due_yesterday_start < today_start)
        self.assertTrue(due_yesterday_end < today_start)
        self.assertEqual(
            classify_due_stage_east8(due_yesterday_start, now_utc=now_9am_east8.astimezone(timezone.utc)),
            "overdue",
        )
        self.assertEqual(
            classify_due_stage_east8(due_yesterday_end, now_utc=now_9am_east8.astimezone(timezone.utc)),
            "overdue",
        )

    def test_format_due_date_east8_converts_utc_correctly(self):
        utc_dt = datetime(2026, 12, 23, 16, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(_format_due_date_east8(utc_dt), "2026-12-24")
        self.assertEqual(_format_due_date_east8(None), "无")

    def test_defect_schemas_expose_due_date_and_batch_limits(self):
        pid = uuid.uuid4()
        due = datetime(2026, 12, 24, 0, 0, 0, tzinfo=SHANGHAI_TZ)
        c = DefectCreate(project_id=pid, title="测试标题", due_date=due)
        self.assertEqual(c.due_date, due)

        u = DefectUpdate(due_date=due, severity="P0")
        self.assertEqual(u.due_date, due)

        ok_batch = DefectBatchUpdate(defect_ids=[uuid.uuid4() for _ in range(50)], severity="P0")
        self.assertEqual(len(ok_batch.defect_ids), 50)

        with self.assertRaises(ValidationError):
            DefectBatchUpdate(defect_ids=[uuid.uuid4() for _ in range(51)], severity="P0")

    def test_build_batch_defects_assigned_card_truncates_and_links(self):
        items = [
            {"defect_num": f"DTS20261224000{i}", "title": f"缺陷标题 {i}", "severity": "P0"}
            for i in range(1, 8)
        ]
        card = build_batch_defects_assigned_card(
            items=items,
            total_count=7,
            actor_name="张三",
            todo_url="http://172.16.20.241:9096/defects?scope=todo",
        )
        self.assertIn("共 7 条", card["header"]["title"]["content"])
        md = card["elements"][0]["text"]["content"]
        self.assertIn("DTS202612240001", md)
        self.assertIn("DTS202612240005", md)
        self.assertNotIn("DTS202612240006", md)
        self.assertIn("另有 **2** 条缺陷", md)
        self.assertTrue(card["elements"][1]["actions"][0]["url"].endswith("/defects?scope=todo"))


if __name__ == "__main__":
    unittest.main()
