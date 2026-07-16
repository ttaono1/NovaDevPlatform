"""
测试报告 AI 分析:把已经脱敏好的报告数据交给大模型,生成一份独立的 HTML 报告文件。

prompt_content 是前端从 PromptTemplate(type='report_ai_analysis')取到、用户可能已经
临时编辑过的原文(约定含 {{report_data}} 占位符,编辑不回写模板库,只影响这一次调用),
model_id 是前端选的 AI 模型(ai_model_configs.id)。
"""

import json
import re

from app.services.ai.generator import TestCaseGenerator


def _strip_markdown_fence(content: str) -> str:
    """LLM 经常会把 HTML 包在 ```html ... ``` 代码块里,去掉这层包裹"""
    stripped = content.strip()
    match = re.match(r"^```(?:html)?\s*\n(.*)\n```\s*$", stripped, re.DOTALL)
    return match.group(1) if match else stripped


async def generate_html_report(prompt_content: str, sanitized_data: dict, model_id: str) -> str:
    generator = TestCaseGenerator()
    llm, _ = await generator._get_llm(model_id)

    final_prompt = prompt_content.replace(
        "{{report_data}}", json.dumps(sanitized_data, ensure_ascii=False, indent=2)
    )
    response = await llm.generate(
        messages=[{"role": "user", "content": final_prompt}],
        temperature=0.3,
        # 实测确认:8000 不够——部分模型(如这里用的 GLM-5.2 硅基)在正式输出前有一段
        # "思维链"也算进 completion_tokens(实测 reasoning_tokens 就吃掉了1249),
        # 加上一份带表格+图表+根因分析+结论的报告,8000 的预算经常在表格中途或结论
        # 之前就被打断,报告看起来完整实际被截断了。这里不用 ai_model_configs 里那个
        # 通用配置的 max_tokens(那是给用例生成场景调的,数值更小),显式给一个更大的
        # 专属预算,给50条数据的表格+分析+结论留够空间。
        max_tokens=24000,
    )
    return _strip_markdown_fence(response.content)
