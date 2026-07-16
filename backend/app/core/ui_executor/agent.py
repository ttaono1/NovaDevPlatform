"""
AI UI 自动化 Agent 逻辑
"""

import json
from typing import List, Dict, Any, Optional
from app.services.ai.generator import BaseLLM

SYSTEM_PROMPT = """
你是一个 AI UI 自动化测试专家。你的目标是通过与网页交互来完成用户的任务。
你将获得：
1. 用户目标 (Objective).
2. 当前页面的 URL 和 标题.
3. 页面上的交互元素列表 (ID, 标签, 文本/值, 角色).
4. 任务历史 (你已经执行过的步骤).

可选动作 (Actions):
- click(target): 点击一个元素。target 可以是元素 ID 或文本。
- type(target, value): 在输入框中输入文本。target 是元素 ID。
- navigate(url): 导航到新的 URL。
- wait(seconds): 等待一段时间（秒）。
- press(target, key): 在元素上按键（如 Enter, Escape）。
- finish(message): 目标已完成。
- fail(reason): 无法完成目标。

请以 JSON 格式输出你的思考和下一步动作：
{
    "thought": "你采取下一步动作的推理过程",
    "action": "click|type|navigate|wait|press|finish|fail",
    "target": "元素 ID、文本或 URL",
    "value": "要输入的文本或等待的秒数"
}
"""

class UIAgent:
    def __init__(self, llm: BaseLLM, system_prompt: Optional[str] = None):
        self.llm = llm
        self.system_prompt = system_prompt or SYSTEM_PROMPT

    async def decide_action(self, objective: str, page_state: Dict[str, Any], history: List[Dict[str, Any]]) -> Dict[str, Any]:
        """决定下一步操作"""
        elements_str = "\n".join([
            f"ID: {e['id']} | Tag: {e['tag']} | Text: {e['text']} | Role: {e['role']} | Attr: {e['attributes']}"
            for e in page_state.get("elements", [])[:50]  # 限制数量以防 Context 溢出
        ])
        
        history_str = "\n".join([
            f"Step {h.get('sequence', '?')}: {h.get('action')}({h.get('target')}, {h.get('value', '')}) -> {h.get('status', 'success')}"
            for h in history
        ])

        user_prompt = f"""
用户目标: {objective}
当前 URL: {page_state.get('url')}
当前页面标题: {page_state.get('title')}

交互元素:
{elements_str}

执行历史:
{history_str}

请给出下一步动作的 JSON。
"""
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt}
        ]

        response = await self.llm.generate(messages, temperature=0.1)
        
        try:
            content = response.content
            if "```json" in content:
                content = content.split("```json")[1].split("```")[0].strip()
            elif "```" in content:
                content = content.split("```")[1].split("```")[0].strip()
            
            return json.loads(content)
        except Exception as e:
            return {
                "thought": f"无法解析 AI 响应: {str(e)}",
                "action": "fail",
                "target": None,
                "value": f"原始响应: {response.content}"
            }

    async def resolve_element(self, description: str, page_state: Dict[str, Any]) -> Dict[str, Any]:
        """
        根据描述在当前页面搜索最匹配的元素
        返回：{"id": "...", "confidence": 0.9, "reason": "..."}
        """
        elements_str = "\n".join([
            f"ID: {e['id']} | Tag: {e['tag']} | Text: {e['text']} | Role: {e['role']} | Attr: {e['attributes']}"
            for e in page_state.get("elements", [])[:100]
        ])

        user_prompt = f"""
请在以下页面元素中找到最匹配描述的元素。
描述: "{description}"

当前 URL: {page_state.get('url')}

页面元素:
{elements_str}

请以 JSON 格式输出最匹配的元素 ID 和置信度（0-1）：
{{
    "id": "匹配的元素 ID",
    "confidence": 0.95,
    "reason": "匹配原因"
}}
如果没有找到匹配的元素，请返回 {{"id": null, "confidence": 0}}。
"""
        messages = [
            {"role": "system", "content": "你是一个网页元素识别助手。请精确识别元素。"},
            {"role": "user", "content": user_prompt}
        ]

        response = await self.llm.generate(messages, temperature=0.1)
        
        try:
            content = response.content
            if "```json" in content:
                content = content.split("```json")[1].split("```")[0].strip()
            return json.loads(content)
        except Exception:
            return {"id": None, "confidence": 0}
