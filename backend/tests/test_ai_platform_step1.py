"""
Step 1 自动化单元测试：
1. AES-256-GCM + AAD 静态加密、防跨行移植、掩码脱敏、令牌哈希、短期签名会话令牌与日志擦除
2. Anthropic <-> OpenAI 双向协议转换与流式 SSE 状态机（含 Extended Thinking、并行 tool_use、缓存 Token、count_tokens）
3. 滑动窗口熔断器（健康 -> 降级 -> 熔断 -> 恢复）与多 Key 轮询解密
"""

import json
import unittest
import uuid

from app.core.crypto import (
    SecretDecryptionError,
    build_aad,
    decrypt_secret,
    encrypt_secret,
    generate_opaque_token,
    hash_token,
    is_masked_placeholder,
    mask_secret,
    redact_sensitive_text,
    sign_short_lived_session_token,
    verify_short_lived_session_token,
)
from app.modules.ai_platform.gateway.circuit import ProviderCircuitManager
from app.modules.ai_platform.gateway.translator import (
    AnthropicToOpenAIStreamTranslator,
    OpenAIToAnthropicStreamTranslator,
    anthropic_to_openai_request,
    anthropic_to_openai_response,
    estimate_anthropic_payload_tokens,
    openai_to_anthropic_request,
    openai_to_anthropic_response,
)
from app.modules.ai_platform.models.gateway import AIGatewayProvider


class TestStep1CryptoAndGateway(unittest.IsolatedAsyncioTestCase):
    def test_aes_gcm_with_aad_protection(self):
        tid = uuid.uuid4()
        pid = uuid.uuid4()
        aad_ok = build_aad(tid, "ai_gateway_providers", pid, "api_key")
        aad_wrong = build_aad(tid, "ai_gateway_providers", uuid.uuid4(), "api_key")

        cipher = encrypt_secret("sk-ant-real-secret-key-123456", aad=aad_ok)
        self.assertTrue(cipher.startswith("enc:v1:"))
        self.assertNotIn("real-secret", cipher)
        self.assertEqual(decrypt_secret(cipher, aad=aad_ok), "sk-ant-real-secret-key-123456")

        with self.assertRaises(SecretDecryptionError):
            decrypt_secret(cipher, aad=aad_wrong)

    def test_token_generation_masking_and_redaction(self):
        raw, prefix, digest = generate_opaque_token("tpgw")
        self.assertTrue(raw.startswith(prefix))
        self.assertEqual(hash_token(raw), digest)
        self.assertEqual(mask_secret("sk-abcdef1234"), "****1234")
        self.assertTrue(is_masked_placeholder("****1234"))

        sess_tok = sign_short_lived_session_token(
            user_id=str(uuid.uuid4()),
            tenant_id=str(uuid.uuid4()),
            source="claude_web",
            session_id="sess-01",
            ttl_seconds=60,
        )
        parsed = verify_short_lived_session_token(sess_tok)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["src"], "claude_web")
        self.assertEqual(parsed["sid"], "sess-01")

        expired_tok = sign_short_lived_session_token(
            user_id=str(uuid.uuid4()),
            tenant_id=str(uuid.uuid4()),
            source="claude_web",
            ttl_seconds=-5,
        )
        self.assertIsNone(verify_short_lived_session_token(expired_tok))

        dirty_log = f"Headers: Authorization: Bearer {raw}, key=sk-1234567890abcdef"
        clean_log = redact_sensitive_text(dirty_log)
        self.assertNotIn(raw, clean_log)
        self.assertNotIn("1234567890abcdef", clean_log)

    async def test_bidirectional_protocol_and_stream_translation(self):
        anth_body = {
            "model": "claude-sonnet-4-5",
            "system": [{"type": "text", "text": "你是测试专家", "cache_control": {"type": "ephemeral"}}],
            "max_tokens": 1024,
            "tools": [
                {
                    "name": "get_defect",
                    "description": "查询缺陷",
                    "input_schema": {"type": "object", "properties": {"id": {"type": "string"}}},
                }
            ],
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": "帮我查缺陷 DEF-101"}]},
                {
                    "role": "assistant",
                    "content": [
                        {"type": "thinking", "thinking": "先调工具查询"},
                        {"type": "tool_use", "id": "toolu_1", "name": "get_defect", "input": {"id": "DEF-101"}},
                    ],
                },
                {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": "toolu_1", "content": "P0 支付失败"},
                        {"type": "text", "text": "给出修复建议"},
                    ],
                },
            ],
        }
        self.assertGreater(estimate_anthropic_payload_tokens(anth_body), 20)

        oai_req = anthropic_to_openai_request(anth_body, upstream_model="deepseek-chat", stream=True)
        self.assertEqual(oai_req["messages"][0]["role"], "system")
        self.assertEqual(oai_req["messages"][2]["tool_calls"][0]["function"]["name"], "get_defect")
        self.assertEqual(oai_req["messages"][3]["role"], "tool")
        self.assertTrue(oai_req["stream_options"]["include_usage"])

        # 验证 OpenAI SSE -> Anthropic SSE 状态机
        oai_sse_lines = [
            'data: {"choices":[{"index":0,"delta":{"reasoning_content":"思考过程..."}}]}',
            'data: {"choices":[{"index":0,"delta":{"content":"建议检查回调签名"}}]}',
            'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"call_9","function":{"name":"get_defect","arguments":"{\\"id\\":"}}]}}]}',
            'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\\"DEF-102\\"}"}}]}}]}',
            'data: {"choices":[{"index":0,"delta":{},"finish_reason":"tool_calls"}],"usage":{"prompt_tokens":120,"completion_tokens":45,"prompt_tokens_details":{"cached_tokens":80}}}',
            "data: [DONE]",
        ]

        async def _iter_lines():
            for ln in oai_sse_lines:
                yield ln

        translator = OpenAIToAnthropicStreamTranslator("claude-sonnet-4-5", estimated_input_tokens=50)
        events = []
        async for raw_bytes in translator.translate_lines(_iter_lines()):
            for line in raw_bytes.decode("utf-8").splitlines():
                if line.startswith("data: "):
                    events.append(json.loads(line[6:]))

        event_types = [e["type"] for e in events]
        self.assertIn("message_start", event_types)
        self.assertIn("content_block_start", event_types)
        self.assertIn("content_block_delta", event_types)
        self.assertIn("message_delta", event_types)
        self.assertIn("message_stop", event_types)
        self.assertEqual(translator.usage.cache_read_tokens, 80)
        self.assertEqual(translator.usage.input_tokens, 40)
        self.assertEqual(events[-2]["delta"]["stop_reason"], "tool_use")

        # 反向转换测试
        anth_req_back = openai_to_anthropic_request(oai_req, upstream_model="claude-sonnet-4-5", stream=False)
        self.assertEqual(anth_req_back["model"], "claude-sonnet-4-5")
        anth_non_stream, _ = openai_to_anthropic_response(
            {
                "id": "chatcmpl-1",
                "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2},
            },
            requested_model="claude-sonnet-4-5",
        )
        oai_back, _ = anthropic_to_openai_response(anth_non_stream, requested_model="gpt-4o")
        self.assertEqual(oai_back["choices"][0]["message"]["content"], "ok")

        anth_sse_lines = [
            'data: {"type":"message_start","message":{"usage":{"input_tokens":15,"cache_read_input_tokens":5}}}',
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"你好"}}',
            'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":3}}',
        ]

        async def _iter_anth():
            for ln in anth_sse_lines:
                yield ln

        rev_tr = AnthropicToOpenAIStreamTranslator("gpt-4o")
        rev_chunks = [b.decode("utf-8") async for b in rev_tr.translate_lines(_iter_anth())]
        self.assertTrue(any("你好" in c for c in rev_chunks))
        self.assertEqual(rev_tr.usage.output_tokens, 3)

    def test_circuit_breaker_and_key_pool_rotation(self):
        cm = ProviderCircuitManager()
        pid = uuid.uuid4()
        tid = uuid.uuid4()
        k1 = encrypt_secret("key-1", aad=build_aad(tid, "ai_gateway_providers", pid, "api_key"))
        k2 = encrypt_secret("key-2", aad=build_aad(tid, "ai_gateway_providers", pid, "extra_key_0"))
        prov = AIGatewayProvider(
            id=pid,
            tenant_id=tid,
            name="test",
            provider_type="anthropic",
            api_key_enc=k1,
            extra_keys_enc=[k2],
            max_concurrency=10,
        )
        self.assertEqual(cm.pick_decrypted_api_key(prov), "key-1")
        self.assertEqual(cm.pick_decrypted_api_key(prov), "key-2")
        self.assertEqual(cm.pick_decrypted_api_key(prov), "key-1")

        for _ in range(5):
            st = cm.record_failure(pid, 503)
        self.assertEqual(st, "circuit_open")
        self.assertFalse(cm.is_available(pid))
        cm.record_success(pid)
        self.assertTrue(cm.is_available(pid))


if __name__ == "__main__":
    unittest.main()
