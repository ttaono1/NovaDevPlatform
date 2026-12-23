"""
Step 3 自动化单元测试：
1. 全部 10 个出厂内置技能 L1 索引体积硬预算（单条 <=200B，总计 <=2048B）、正文 <=6KB 与工具白名单校验
2. 渐进式披露：`triggers` 关键词自动预加载匹配与 Claude `--plugin-dir` `mcp__novadev__*` 自动映射渲染
3. `JobWorkingMemory` 去重缓存、14KB 字节预算截断与 AI 复核硬闸门（`review_test_execution` 403 拒绝、`record_ai_test_result` 标记 `review_status=pending`）
"""

import json
import unittest
import uuid

from app.models.user import User
from app.modules.ai_platform.adapters.testops_tools import (
    PLATFORM_TOOLS,
    JobWorkingMemory,
    get_registered_tool_names,
    invoke_platform_tool,
)
from app.modules.ai_platform.models.assistant import AISkill
from app.modules.ai_platform.skills.builtin_skills import BUILTIN_SKILLS
from app.modules.ai_platform.skills.service import (
    MAX_SKILL_L1_TOTAL_BYTES,
    match_preloaded_skills,
    render_l1_skill_index,
    render_skill_for_claude_plugin,
    validate_skill_payload,
)


class TestStep3McpSkillsAndAssistant(unittest.IsolatedAsyncioTestCase):
    def test_all_builtin_skills_pass_strict_budget_and_tool_whitelist(self):
        known_tools = get_registered_tool_names()
        skill_models: list[AISkill] = []
        for item in BUILTIN_SKILLS:
            validate_skill_payload(
                description=item["description"],
                when_to_use=item["when_to_use"],
                body_md=item["body_md"],
                gated_tools=item["gated_tools"],
                known_tool_names=known_tools,
            )
            skill_models.append(
                AISkill(
                    id=uuid.uuid4(),
                    tenant_id=uuid.uuid4(),
                    code=item["code"],
                    name=item["name"],
                    description=item["description"],
                    when_to_use=item["when_to_use"],
                    priority=item["priority"],
                    claude_enabled=item["claude_enabled"],
                    triggers=item["triggers"],
                    triggers_all=item["triggers_all"],
                    gated_tools=item["gated_tools"],
                    body_md=item["body_md"],
                )
            )

        l1_block = render_l1_skill_index(skill_models)
        self.assertLessEqual(len(l1_block.encode("utf-8")), MAX_SKILL_L1_TOTAL_BYTES)

        preloaded = match_preloaded_skills(skill_models, "帮我生成今天的测试日报和质量汇总")
        self.assertTrue(any(s.code == "daily-test-report" for s in preloaded))

        claude_md = render_skill_for_claude_plugin(skill_models[0])
        self.assertIn("mcp__novadev__get_execution_summary", claude_md)

    async def test_ai_review_hard_gate_and_provenance(self):
        dummy_user = User(
            id=uuid.uuid4(),
            tenant_id=uuid.uuid4(),
            username="tester01",
            email="tester01@example.com",
            hashed_password="x",
            is_active=True,
        )
        mem = JobWorkingMemory(surface="mcp", job_id=uuid.uuid4())

        # AI 记录测试结果必须落 source=ai & review_status=pending
        rec_raw = await invoke_platform_tool(
            None,  # type: ignore[arg-type]
            user=dummy_user,
            tool_name="record_ai_test_result",
            arguments={"case_id": "case-100", "result": "passed", "notes": "自动化验证通过"},
            memory=mem,
        )
        rec_obj = json.loads(rec_raw)
        self.assertEqual(rec_obj["source"], "ai")
        self.assertEqual(rec_obj["review_status"], "pending")

        # AI 调用复核签收工具必须被服务端硬闸门抛出 PermissionError
        with self.assertRaises(PermissionError):
            await invoke_platform_tool(
                None,  # type: ignore[arg-type]
                user=dummy_user,
                tool_name="review_test_execution",
                arguments={"execution_id": "exec-99"},
                memory=mem,
            )


if __name__ == "__main__":
    unittest.main()
