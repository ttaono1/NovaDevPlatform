"""
[已被 seed_all_prompts.py 取代,仅保留作历史记录,不要再运行]

导入执行自愈诊断的默认提示词模板(type=self_healing_diagnose)到 PromptTemplate 表。

对齐 import_api_test_prompts.py 的既有写法(同一个"查is_system+type,存在则更新/
不存在则插入"的 upsert 逻辑)。

说明:老 api-test 工程里 prompts/analyze_failure.md(失败根因分类)+
suggest_spec_fix.md(补丁建议)是拆成两次AI调用的两个提示词,已经在
import_api_test_prompts.py 里占位导入成 api_self_healing_analyze /
api_self_healing_suggest_fix(均未接入代码)。本次阶段二实现选择把"分类+补丁建议"
合并成一次AI调用(更省token、且能让AI同时看到全部证据做联合判断),所以这里新建一个
独立的 self_healing_diagnose 类型,不是去接入那两个占位的老提示词——如果后续要改回
两阶段调用,可以参考那两个老模板的内容重新设计。

用法: python import_self_healing_prompt.py
"""

import asyncio
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.models.prompt import PromptTemplate
from app.models import *  # noqa: F401,F403  (确保所有模型注册到 metadata)
from app.services.executor.self_healing import DIAGNOSIS_PROMPT_TEMPLATE, SELF_HEALING_PROMPT_TYPE

VARIABLE_PATTERN = re.compile(r"\{\{\s*(\$?\w+(?:\.\w+)*)\s*\}\}")


async def import_prompt():
    engine = create_async_engine(settings.database_url, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        variables = sorted(set(VARIABLE_PATTERN.findall(DIAGNOSIS_PROMPT_TEMPLATE)))
        result = await session.execute(
            select(PromptTemplate).where(
                PromptTemplate.is_system == True,  # noqa: E712
                PromptTemplate.type == SELF_HEALING_PROMPT_TYPE,
            )
        )
        existing = result.scalars().first()

        name = "执行自愈诊断(失败分类+补丁建议联合诊断)【阶段二已接入】"
        if existing:
            existing.name = name
            existing.content = DIAGNOSIS_PROMPT_TEMPLATE
            existing.variables = variables
            existing.is_default = True
            print(f"✅ 更新: {SELF_HEALING_PROMPT_TYPE}, {len(variables)} 个占位变量")
        else:
            session.add(PromptTemplate(
                name=name,
                type=SELF_HEALING_PROMPT_TYPE,
                content=DIAGNOSIS_PROMPT_TEMPLATE,
                variables=variables,
                is_system=True,
                is_default=True,
            ))
            print(f"✅ 新建: {SELF_HEALING_PROMPT_TYPE}, {len(variables)} 个占位变量")

        await session.commit()

    await engine.dispose()
    print("🎉 自愈诊断提示词导入完成")


if __name__ == "__main__":
    asyncio.run(import_prompt())
