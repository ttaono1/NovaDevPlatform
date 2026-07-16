import asyncio
import os
import sys
import uuid

# Ensure backend folder is in path for imports
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from sqlalchemy import select
from app.core.database import async_session_factory
from app.models.environment import Environment, EnvironmentVariable
from app.models.prompt import PromptTemplate

# ==================== 1. 默认系统提示词模板定义 ====================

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

UI_AUTOMATION_PROMPT = """你是一个 AI UI 自动化测试专家。你的目标是通过与网页交互来完成用户的任务。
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
}"""


# ==================== 2. 执行安全及幂等的种子数据补充 ====================

async def seed_defaults():
    print("🚀 正在运行独立的系统默认数据安全补全脚本...")
    async with async_session_factory() as session:
        try:
            # ----------------- A. 补全系统默认提示词模板 -----------------
            print("\n--- 正在检查系统内置提示词模板 ---")
            
            # 1. 用例生成 (CoT)
            result = await session.execute(
                select(PromptTemplate).where(
                    PromptTemplate.is_system == True,
                    PromptTemplate.type == "generate"
                )
            )
            gen_prompt = result.scalars().first()
            if gen_prompt:
                print(f"ℹ️ 测试用例生成模板已存在：{gen_prompt.name}")
            else:
                gen_prompt = PromptTemplate(
                    name="系统默认 - 测试用例生成 (CoT)",
                    type="generate",
                    content=GENERATE_PROMPT,
                    is_system=True,
                    is_default=True
                )
                session.add(gen_prompt)
                print("✅ 已成功补全：系统默认 - 测试用例生成 (CoT)")

            # 2. 用例评审 (专家级)
            result = await session.execute(
                select(PromptTemplate).where(
                    PromptTemplate.is_system == True,
                    PromptTemplate.type == "review"
                )
            )
            review_prompt = result.scalars().first()
            if review_prompt:
                print(f"ℹ️ 测试用例评审模板已存在：{review_prompt.name}")
            else:
                review_prompt = PromptTemplate(
                    name="系统默认 - 测试用例评审 (专家级)",
                    type="review",
                    content=REVIEW_PROMPT,
                    is_system=True,
                    is_default=True
                )
                session.add(review_prompt)
                print("✅ 已成功补全：系统默认 - 测试用例评审 (专家级)")

            # 3. UI 自动化 (标准)
            result = await session.execute(
                select(PromptTemplate).where(
                    PromptTemplate.is_system == True,
                    PromptTemplate.type == "ui_automation"
                )
            )
            ui_prompt = result.scalars().first()
            if ui_prompt:
                print(f"ℹ️ UI 自动化提示词已存在：{ui_prompt.name}")
            else:
                ui_prompt = PromptTemplate(
                    name="驱动浏览器自动化 (标准)",
                    type="ui_automation",
                    description="用于驱动浏览器进行 UI 自动化测试的标准提示词",
                    content=UI_AUTOMATION_PROMPT,
                    is_system=True,
                    is_default=True
                )
                session.add(ui_prompt)
                print("✅ 已成功补全：驱动浏览器自动化 (标准)")

            # ----------------- B. 补全系统默认环境变量 -----------------
            print("\n--- 正在检查全局环境变量 ---")
            
            # 1. 查找是否存在全局公共环境
            result = await session.execute(
                select(Environment).where(Environment.is_global == True)  # noqa: E712
            )
            global_env = result.scalars().first()
            
            if global_env:
                print(f"ℹ️ 全局公共环境已存在：{global_env.name}")
            else:
                global_env = Environment(
                    name="全局公共环境",
                    description="系统自动创建的默认全局公共环境，适用于所有项目且始终加载",
                    is_global=True,
                    is_active=True
                )
                session.add(global_env)
                await session.commit()
                await session.refresh(global_env)
                print(f"✅ 已成功创建默认全局公共环境：{global_env.name}")

            # 2. 补全内置基础变量
            default_vars = [
                {
                    "key": "base_url",
                    "value": "http://127.0.0.1:8986",
                    "description": "系统默认基础 API 请求地址"
                },
                {
                    "key": "timeout",
                    "value": "30",
                    "description": "系统默认请求超时时间（秒）"
                }
            ]
            
            vars_added = 0
            for var in default_vars:
                var_check_res = await session.execute(
                    select(EnvironmentVariable).where(
                        EnvironmentVariable.environment_id == global_env.id,
                        EnvironmentVariable.key == var["key"]
                    )
                )
                existing_var = var_check_res.scalars().first()
                
                if not existing_var:
                    print(f"补全环境变量: {var['key']} = {var['value']}")
                    db_var = EnvironmentVariable(
                        environment_id=global_env.id,
                        key=var["key"],
                        value=var["value"],
                        description=var["description"]
                    )
                    session.add(db_var)
                    vars_added += 1
                else:
                    print(f"ℹ️ 环境变量 '{var['key']}' 已存在，跳过该项以保护您自定义的值")
            
            # ----------------- C. 补全系统默认严重程度 -----------------
            print("\n--- 正在检查系统默认严重程度 ---")
            from app.models.defect import DefectSeverity
            
            default_severities = [
                {"name": "P0", "color": "#f5222d", "weight": 5.0, "sort_order": 1},
                {"name": "P1", "color": "#fa8c16", "weight": 2.0, "sort_order": 2},
                {"name": "P2", "color": "#fadb14", "weight": 1.0, "sort_order": 3},
                {"name": "P3", "color": "#1890ff", "weight": 0.0, "sort_order": 4},
            ]
            
            default_tenant_id = uuid.UUID("00000000-0000-0000-0000-000000000000")
            for s in default_severities:
                stmt = select(DefectSeverity).where(
                    DefectSeverity.tenant_id == default_tenant_id,
                    DefectSeverity.name == s["name"],
                )
                res = await session.execute(stmt)
                if not res.scalars().first():
                    session.add(DefectSeverity(tenant_id=default_tenant_id, **s))
            
            await session.commit()
            print("\n🎉 系统所有默认数据补全检查完成，全部成功！")
            
        except Exception as e:
            await session.rollback()
            print(f"❌ 数据安全补全出错：{e}")
            import traceback
            traceback.print_exc()


if __name__ == "__main__":
    asyncio.run(seed_defaults())
