"""
Step 2 自动化单元测试：
1. 飞书加密回调体 AES-256-CBC + PKCS7 解密与 X-Lark-Signature 验签
2. 东八区日期口径逾期判定（到期当天不算逾期，次日 00:00 起算 overdue；<=24h 算 pre）
3. 6 类飞书交互式卡片（1v1 指派卡、逾期/临近提醒卡、今日任务状态汇总卡、自愈补丁审批卡、流式进度卡、聚合工具审批卡）结构与动作按钮校验
"""

import base64
import hashlib
import json
import os
import unittest
from datetime import datetime, timezone

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from app.modules.ai_platform.im.cards import (
    build_ai_streaming_reply_card,
    build_claude_aggregated_approval_card,
    build_daily_task_digest_card,
    build_due_reminder_card,
    build_self_healing_approval_card,
    build_task_assigned_card,
)
from app.modules.ai_platform.im.feishu_client import (
    decrypt_feishu_callback_encrypt,
    verify_feishu_signature,
)
from app.modules.ai_platform.im.reminders import SHANGHAI_TZ, classify_due_stage_east8


class TestStep2FeishuAndWorker(unittest.TestCase):
    def test_feishu_aes_cbc_decrypt_and_signature(self):
        enc_key = "my-feishu-encrypt-secret"
        payload = {"header": {"event_id": "ev_1001", "event_type": "im.message.receive_v1"}, "challenge": "abc"}
        raw_plain = json.dumps(payload).encode("utf-8")
        pad_len = 16 - (len(raw_plain) % 16)
        padded = raw_plain + bytes([pad_len] * pad_len)

        iv = os.urandom(16)
        aes_key = hashlib.sha256(enc_key.encode("utf-8")).digest()
        ct = Cipher(algorithms.AES(aes_key), modes.CBC(iv)).encryptor()
        encrypted_b64 = base64.b64encode(iv + ct.update(padded) + ct.finalize()).decode("ascii")

        decoded = decrypt_feishu_callback_encrypt(encrypted_b64, enc_key)
        self.assertEqual(decoded["challenge"], "abc")
        self.assertEqual(decoded["header"]["event_id"], "ev_1001")

        body_bytes = json.dumps({"encrypt": encrypted_b64}).encode("utf-8")
        ts, nonce = "1735000000", "nonce_99"
        sig = hashlib.sha256((ts + nonce + enc_key).encode("utf-8") + body_bytes).hexdigest()
        self.assertTrue(verify_feishu_signature(ts, nonce, enc_key, body_bytes, sig))
        self.assertFalse(verify_feishu_signature(ts, nonce, enc_key, body_bytes, "bad_sig"))

    def test_east8_overdue_and_predue_semantics(self):
        # 截止日期 2026-12-21 18:00 东八区
        due = datetime(2026, 12, 21, 18, 0, tzinfo=SHANGHAI_TZ)

        # 当天晚上 23:30 东八区 -> 到期当天不算逾期，属于 pre
        same_day_late = datetime(2026, 12, 21, 23, 30, tzinfo=SHANGHAI_TZ).astimezone(timezone.utc)
        self.assertEqual(classify_due_stage_east8(due, now_utc=same_day_late), "pre")

        # 次日 00:05 东八区 -> 跨过自然日，判定为 overdue！
        next_day_0005 = datetime(2026, 12, 22, 0, 5, tzinfo=SHANGHAI_TZ).astimezone(timezone.utc)
        self.assertEqual(classify_due_stage_east8(due, now_utc=next_day_0005), "overdue")

        # 提前 3 天 -> None
        three_days_early = datetime(2026, 12, 18, 10, 0, tzinfo=SHANGHAI_TZ).astimezone(timezone.utc)
        self.assertIsNone(classify_due_stage_east8(due, now_utc=three_days_early))

    def test_all_interactive_cards_schema(self):
        assign_card = build_task_assigned_card(
            entity_type="defect",
            entity_id="11111111-1111-1111-1111-111111111111",
            display_num="DTS-001",
            title="微信支付回调签名校验失败",
            status_label="新建",
            priority="P0",
            project_name="支付中心",
            detail_url="http://localhost:9096/defects/1",
        )
        self.assertEqual(assign_card["header"]["template"], "blue")
        action_blocks = [e for e in assign_card["elements"] if e["tag"] == "action"]
        self.assertEqual(len(action_blocks), 1)
        self.assertEqual(action_blocks[0]["actions"][0]["value"]["action"], "defect_transition")

        overdue_card = build_due_reminder_card(
            stage="overdue",
            title="第二轮问题单回归测试",
            status_label="进行中",
            priority="P2",
            due_str="2026-12-21 00:00",
        )
        self.assertEqual(overdue_card["header"]["template"], "red")
        self.assertEqual(overdue_card["header"]["title"]["content"], "任务已逾期")

        digest_card = build_daily_task_digest_card(
            user_display_name="仝涛",
            total_open=7,
            status_distribution_text="新建 6 · 处理中 1",
            overdue_items=[{"title": "第二轮回归", "code": "P-248", "status": "处理中", "due": "12-21"}],
            upcoming_items=[{"title": "微信支付测试", "code": "P-249", "status": "新建", "due": "12-22"}],
        )
        self.assertEqual(digest_card["header"]["title"]["content"], "今日任务状态")

        heal_card = build_self_healing_approval_card(
            attempt_id="att-1",
            execution_id="exec-1",
            scenario_or_plan_name="订单主链路回归",
            failure_type="platform_case",
            patch_summary_md="· 修正 JSONPath $.data.orderId",
        )
        self.assertEqual(heal_card["elements"][-1]["actions"][0]["value"]["decision"], "accepted")

        stream_card = build_ai_streaming_reply_card(
            title="AI 助手", actor_name="仝涛", status="running", markdown_body="生成中..."
        )
        self.assertEqual(stream_card["header"]["template"], "blue")

        appr_card = build_claude_aggregated_approval_card(
            session_title="日报",
            run_id="run-1",
            pending_items=[{"id": "ap-1", "tool_name": "Bash", "summary": "pytest tests/", "allow_session_scope": False}],
            resolved_items=[{"tool_name": "Read", "decision_label": "已允许", "by": "tongtao"}],
        )
        self.assertEqual(appr_card["header"]["template"], "orange")


if __name__ == "__main__":
    unittest.main()
