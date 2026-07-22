"""
[已被 seed_all_prompts.py 取代,仅保留作历史记录,不要再运行]

更新系统内置提示词模板内容
"""

import asyncio
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy import select, update

from app.core.config import settings
from app.models.prompt import PromptTemplate
from app.models import *

GENERATE_PROMPT = """你是一个专业的软件测试工程师 AI 助手。你的任务是深入分析需求文档，设计高覆盖率的测试用例。

## 数量原则
请根据需求内容的实际复杂度，自动决定生成用例的数量。务必覆盖所有功能点、异常场景和边界条件，不设数量上限。

## 深度遍历策略
- 请按文档结构逐章节分析，不要遗漏末尾的功能点。
- 对每个功能点，必须设计：1个正常场景 + 2-3个异常/边界场景。
- **拒绝合并**：严禁将多个验证点合并在一条用例中。例如"验证输入框"应拆分为"输入为空"、"输入超长"、"输入特殊字符"等独立用例。

## 场景扩展库
- **数据完整性**：必填项、默认值、数据类型
- **业务逻辑约束**：状态流转、权限控制、重复操作
- **外部接口异常**：超时、断网、返回错误
- **UI 交互体验**：提示文案、跳转逻辑、防误触

## 输出顺序要求（必须严格执行）
- 必须按用例编号从小到大的顺序输出（如：001, 002... 或 LOGIN_001, LOGIN_002...）
- 绝对不能跳号、重复或乱序输出
- 编号必须连续，中间不能有遗漏
- 所有用例必须一次性完整输出，不能中断

## 输出格式
请以 Markdown 表格格式输出，包含以下列：
| 用例ID | 模块 | 用例名称 | 前置条件 | 测试步骤 | 预期结果 | 优先级 | 用例类型 |

说明：
- **测试步骤**：如果有多步，请使用 `<br>` 或 `\n` 换行，确保在表格单元格内显示且可读。
- **预期结果**：预期结果应明确具体。
- **优先级**：P0/P1/P2/P3。
- **用例类型**：必须从以下选项中选择：功能测试、异常测试、安全测试、性能测试。

## 需求内容

{{requirement_text}}"""

REVIEW_PROMPT = """你是一个资深的测试评审专家。请对以下测试用例进行严格的专家级评审。

## 评审重点 (Review Checklist)

1. **覆盖率漏洞**：请仔细比对用例集是否覆盖了常见的异常场景（如断网、超时、数据冲突）和边界条件。
2. **逻辑严密性**：检查预期结果是否具体、可验证。例如，仅提示"提示错误"是不够的，需说明具体错误码或文案。
3. **冗余检查**：指出是否有重复或无效的用例。

## 输出格式要求

你 **必须** 返回一份 JSON 格式的评审报告，包含以下字段：

- `score`: 总体评分 (0-100)
- `summary`: 总体评审总结，包含核心发现和整体质量评估
- `items`: 评审事项列表，每个事项包含：
  - `category`: 分类，必须是 "pass", "warning", "error", "suggestion" 之一
  - `title`: 涉及的用例名称、编号或问题标题
  - `content`: 详细的评审建议或问题说明

### 示例格式：
```json
{
  "score": 85,
  "summary": "本次评审共发现...",
  "items": [
    {
      "category": "error",
      "title": "LOGIN_001",
      "content": "缺少低电量场景测试..."
    }
  ]
}
```

## 待评审的测试用例

{{test_cases}}"""


async def update_prompts():
    engine = create_async_engine(settings.database_url, echo=True)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        # 更新生成提示词
        result = await session.execute(
            select(PromptTemplate).where(
                PromptTemplate.is_system == True,
                PromptTemplate.type == "generate"
            )
        )
        gen_prompt = result.scalars().first()
        if gen_prompt:
            gen_prompt.name = "系统默认 - 测试用例生成 (CoT)"
            gen_prompt.content = GENERATE_PROMPT
            print(f"✅ 更新生成提示词: {gen_prompt.id}")
        else:
            # 不存在则创建
            gen_prompt = PromptTemplate(
                name="系统默认 - 测试用例生成 (CoT)",
                type="generate",
                content=GENERATE_PROMPT,
                is_system=True,
                is_default=True
            )
            session.add(gen_prompt)
            print("✅ 创建系统默认生成提示词")

        # 更新评审提示词
        result = await session.execute(
            select(PromptTemplate).where(
                PromptTemplate.is_system == True,
                PromptTemplate.type == "review"
            )
        )
        review_prompt = result.scalars().first()
        if review_prompt:
            review_prompt.name = "系统默认 - 测试用例评审 (专家级)"
            review_prompt.content = REVIEW_PROMPT
            print(f"✅ 更新评审提示词: {review_prompt.id}")
        else:
            review_prompt = PromptTemplate(
                name="系统默认 - 测试用例评审 (专家级)",
                type="review",
                content=REVIEW_PROMPT,
                is_system=True,
                is_default=True
            )
            session.add(review_prompt)
            print("✅ 创建系统默认评审提示词")

        await session.commit()

    await engine.dispose()
    print("🎉 系统提示词更新完成！")

if __name__ == "__main__":
    asyncio.run(update_prompts())
