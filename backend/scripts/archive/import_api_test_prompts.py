"""
[已被 seed_all_prompts.py 取代,仅保留作历史记录,不要再运行] 依赖 ../api-test/prompts/*.md,
换机器/换环境大概率跑不了。以后统一跑 seed_all_prompts.py(自包含,不依赖外部md文件)。

导入提示词模板到 PromptTemplate 表:api-test 原有的 15 个 + AI-TestOps 自己新设计的1个

对齐 update_system_prompts.py 的既有写法(同目录同模式,同一个"查is_system+type,
存在则更新/不存在则插入"的 upsert 逻辑),不是另起一套风格。

只有 generate_single/extract_common_rules/ai_parse_interface_list 这三个在阶段一被
generator.py 实际调用(is_default=True);其余13个是阶段二/四/五/六要用到的,先导入占位,
代码接入时直接按 type 查得到,不需要以后再补一次导入。

用法: python import_api_test_prompts.py [api-test源码路径,默认 ../api-test]
"""

import asyncio
import re
import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.models.prompt import PromptTemplate
from app.models import *  # noqa: F401,F403  (确保所有模型注册到 metadata)
from app.services.ai.generator import AI_PARSE_INTERFACE_LIST_PROMPT, API_GENERATE_SINGLE_POSITIVE_PROMPT

VARIABLE_PATTERN = re.compile(r"\{\{\s*(\$?\w+(?:\.\w+)*)\s*\}\}")

# 这一条不是从 api-test 源文件读的,是 AI-TestOps 自己新设计的提示词
# (规则解析文档失败时的AI兜底解析,api-test 没有对应的"整篇文档→接口列表"级别prompt,
# 它的 extract_api_spec.md 粒度是"深挖单个接口",用途不同,不能照搬当这个用)
EXTRA_PROMPTS = [
    {
        "name": "AI接口列表解析(规则解析失败兜底)【阶段一已接入,非api-test源文件,AI-TestOps新设计】",
        "type": "api_ai_parse_interface_list",
        "content": AI_PARSE_INTERFACE_LIST_PROMPT,
        "is_default": True,
    },
    {
        "name": "单接口基础正向用例生成【阶段一已接入,非api-test源文件,AI-TestOps新设计,后续可作发散生成种子】",
        "type": "api_generate_single_positive",
        "content": API_GENERATE_SINGLE_POSITIVE_PROMPT,
        "is_default": True,
    },
]

# (源文件名, type标签, 中文名称, is_default)
PROMPT_FILES = [
    ("generate_single.md", "api_generate_single", "接口单接口用例生成【阶段一已接入】", True),
    ("extract_common_rules.md", "api_extract_common_rules", "项目公共规范抽取【阶段一已接入】", True),
    ("generate_assertion.md", "api_generate_assertion", "接口断言规则生成【暂未接入代码,占位导入】", False),
    ("generate_auth_cases.md", "api_generate_auth_cases", "鉴权越权场景生成【暂未接入代码,占位导入】", False),
    ("extract_api_spec.md", "api_extract_spec", "从杂乱文档抽取结构化接口规范【暂未接入代码,占位导入】", False),
    ("classify_dependency.md", "api_classify_dependency", "接口场景依赖判断【阶段六场景生成用,暂未接入】", False),
    ("suggest_chains.md", "api_suggest_chains", "场景链路变量推断【阶段六场景生成用,暂未接入】", False),
    ("generate_scenario.md", "api_generate_scenario", "多接口场景生成【阶段六验证性任务,暂未接入,半成品需先验证】", False),
    ("analyze_failure.md", "api_self_healing_analyze", "执行失败根因分类【阶段二自愈用,暂未接入】", False),
    ("suggest_spec_fix.md", "api_self_healing_suggest_fix", "自愈补丁建议【阶段二自愈用,暂未接入】", False),
    ("suggest_data_setup.md", "api_suggest_data_setup", "数据依赖场景建议【阶段五DB探查器用,暂未接入】", False),
    ("risk_scan.md", "api_risk_scan", "接口风险扫描【暂无对应阶段,待后续规划】", False),
    ("generate_defect.md", "api_generate_defect", "失败用例缺陷报告生成【超出本次六阶段合并范围,需评估是否与现有缺陷模块重叠】", False),
    ("generate_report.md", "api_generate_report", "测试报告生成【阶段四压测报告可能用到,暂未接入】", False),
    ("suggest_suite.md", "api_suggest_suite", "AI推荐测试套件【阶段四用,暂未接入】", False),
]


async def import_prompts(api_test_dir: Path):
    prompts_dir = api_test_dir / "prompts"
    if not prompts_dir.exists():
        print(f"❌ 找不到 prompts 目录: {prompts_dir}")
        sys.exit(1)

    engine = create_async_engine(settings.database_url, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        for filename, prompt_type, display_name, is_default in PROMPT_FILES:
            file_path = prompts_dir / filename
            if not file_path.exists():
                print(f"⚠️  跳过(源文件不存在): {filename}")
                continue

            content = file_path.read_text(encoding="utf-8")
            variables = sorted(set(VARIABLE_PATTERN.findall(content)))

            result = await session.execute(
                select(PromptTemplate).where(
                    PromptTemplate.is_system == True,  # noqa: E712
                    PromptTemplate.type == prompt_type,
                )
            )
            existing = result.scalars().first()

            if existing:
                existing.name = display_name
                existing.content = content
                existing.variables = variables
                existing.is_default = is_default
                print(f"✅ 更新: {prompt_type} ({filename}), {len(variables)} 个占位变量")
            else:
                session.add(PromptTemplate(
                    name=display_name,
                    type=prompt_type,
                    content=content,
                    variables=variables,
                    is_system=True,
                    is_default=is_default,
                ))
                print(f"✅ 新建: {prompt_type} ({filename}), {len(variables)} 个占位变量")

        # 非 api-test 源文件的新增提示词(见 EXTRA_PROMPTS 注释)
        for extra in EXTRA_PROMPTS:
            variables = sorted(set(VARIABLE_PATTERN.findall(extra["content"])))
            result = await session.execute(
                select(PromptTemplate).where(
                    PromptTemplate.is_system == True,  # noqa: E712
                    PromptTemplate.type == extra["type"],
                )
            )
            existing = result.scalars().first()
            if existing:
                existing.name = extra["name"]
                existing.content = extra["content"]
                existing.variables = variables
                existing.is_default = extra["is_default"]
                print(f"✅ 更新: {extra['type']}(非api-test源文件), {len(variables)} 个占位变量")
            else:
                session.add(PromptTemplate(
                    name=extra["name"], type=extra["type"], content=extra["content"],
                    variables=variables, is_system=True, is_default=extra["is_default"],
                ))
                print(f"✅ 新建: {extra['type']}(非api-test源文件), {len(variables)} 个占位变量")

        await session.commit()

    await engine.dispose()
    print(f"🎉 提示词导入完成,共处理 {len(PROMPT_FILES)} 个api-test源文件 + {len(EXTRA_PROMPTS)} 个新设计模板")
    print("   提醒:variables 字段目前只是自动提取的占位符名称列表,")
    print("   没有区分'系统内置/场景提取变量/项目变量'三类来源,需要人工在提示词管理界面里补充分类说明。")


if __name__ == "__main__":
    default_dir = Path(__file__).resolve().parent.parent / "api-test"
    target_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else default_dir
    asyncio.run(import_prompts(target_dir))
