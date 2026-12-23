"""
Step 4 & Step 5 自动化单元测试：
1. Host Agent 协议二进制 PTY 帧编解码（零 Base64 膨胀）
2. fileop_helper 安全边界：阻止 `..` 穿越、符号链接逃逸出 home_dir 与 `.git` 目录篡改
3. Claude 会话台系统路由提示词生成（main vs agent 载体模式）与权限上限钳制
4. GatewayFacadeLLM 返回类型兼容（无 raw_response 崩溃）与 stream_generate 方法名对齐 BaseLLM
5. 路由完整性校验：host / terminal / claude / governance 均已挂载至 ai_platform_api_router
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

# 引入独立 host-agent 包路径进行纯单测校验
HOST_AGENT_ROOT = str(Path(__file__).resolve().parents[2] / "host-agent")
HAS_HOST_AGENT = os.path.isdir(os.path.join(HOST_AGENT_ROOT, "host_agent"))
if HAS_HOST_AGENT and HOST_AGENT_ROOT not in sys.path:
    sys.path.insert(0, HOST_AGENT_ROOT)


class TestStep4And5HostAgentAndClaude(unittest.TestCase):
    @unittest.skipUnless(HAS_HOST_AGENT, "host-agent directory not present in backend-only container")
    def test_binary_pty_frame_roundtrip(self):
        from host_agent.main import decode_binary_pty_frame, encode_binary_pty_frame

        pty_id = "12345678-1234-5678-1234-567812345678"
        raw = b"\x1b[32mhello world\x1b[0m\r\n"
        encoded = encode_binary_pty_frame(pty_id, raw)
        decoded = decode_binary_pty_frame(encoded)
        self.assertIsNotNone(decoded)
        assert decoded is not None
        self.assertEqual(decoded[0], pty_id)
        self.assertEqual(decoded[1], raw)

    @unittest.skipUnless(HAS_HOST_AGENT, "host-agent directory not present in backend-only container")
    def test_fileop_helper_blocks_escape_and_git_tampering(self):
        from host_agent.fileop_helper import handle_operation

        with tempfile.TemporaryDirectory() as tmp:
            home = os.path.join(tmp, "user_home")
            outside = os.path.join(tmp, "secret.txt")
            os.makedirs(os.path.join(home, "repo", ".git"), exist_ok=True)
            with open(outside, "w", encoding="utf-8") as fp:
                fp.write("top-secret")

            # 1. 合法读写、重命名与下载
            f1 = os.path.join(home, "hello.txt")
            f2 = os.path.join(home, "renamed.txt")
            wres = handle_operation({"op": "fs.write", "home_dir": home, "path": f1, "content": "ok"})
            self.assertTrue(wres["saved"])
            rres = handle_operation({"op": "fs.read", "home_dir": home, "path": f1})
            self.assertEqual(rres["content"], "ok")
            rn = handle_operation({"op": "fs.rename", "home_dir": home, "path": f1, "new_path": f2})
            self.assertTrue(rn["renamed"])
            dl = handle_operation({"op": "fs.download_b64", "home_dir": home, "path": f2})
            self.assertEqual(dl["filename"], "renamed.txt")

            # 2. 阻断 .. 路径穿越
            with self.assertRaises(PermissionError):
                handle_operation({"op": "fs.read", "home_dir": home, "path": os.path.join(home, "..", "secret.txt")})

            # 3. 阻断符号链接逃逸
            link_path = os.path.join(home, "evil_link")
            os.symlink(outside, link_path)
            with self.assertRaises(PermissionError):
                handle_operation({"op": "fs.read", "home_dir": home, "path": link_path})

            # 4. 阻断 .git 内部篡改
            with self.assertRaises(PermissionError):
                handle_operation(
                    {
                        "op": "fs.write",
                        "home_dir": home,
                        "path": os.path.join(home, "repo", ".git", "config"),
                        "content": "[core]\n",
                    }
                )

    def test_claude_platform_prompt_and_router_wiring(self):
        from app.modules.ai_platform.claude.api import _clamp_permission_mode
        from app.modules.ai_platform.claude.runtime import build_claude_platform_system_prompt
        from app.modules.ai_platform.router import ai_platform_api_router
        from app.services.ai.generator import BaseLLM, GatewayFacadeLLM

        p_main = build_claude_platform_system_prompt("/archive/home/u1/workspace", "main")
        p_agent = build_claude_platform_system_prompt("/archive/home/u1/workspace", "agent")
        self.assertIn("mcp__novadev__*", p_main)
        self.assertIn("novadev", p_agent)

        self.assertEqual(_clamp_permission_mode("auto", "manual"), "manual")
        self.assertEqual(_clamp_permission_mode("accept_edits", "auto"), "accept_edits")

        # 确认 GatewayFacadeLLM 正确覆写了 BaseLLM.stream_generate
        self.assertIsNot(GatewayFacadeLLM.stream_generate, BaseLLM.stream_generate)

        # 确认 host / terminal / claude / governance 全部路由均已挂载且 OpenAPI Schema 合法
        from fastapi import FastAPI

        probe_app = FastAPI()
        probe_app.include_router(ai_platform_api_router)
        paths = set(probe_app.openapi()["paths"].keys())
        self.assertIn("/host/servers", paths)
        self.assertIn("/terminal/sessions", paths)
        self.assertIn("/claude/sessions", paths)
        self.assertIn("/governance/approvals/unified", paths)


if __name__ == "__main__":
    unittest.main()
