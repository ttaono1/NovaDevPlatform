"""
[已被 seed_all_prompts.py 取代,仅保留作历史记录,不要再运行]

写入测试报告 AI 分析用的系统默认提示词模板(type='report_ai_analysis')

对齐 import_api_test_prompts.py 的既有写法(同一个"查 is_system+type,存在则更新/
不存在则插入"的 upsert 逻辑),不是另起一套风格。

这条不是从 api-test 源文件读的(api-test 里唯一相关的 generate_report.md 输出的是
结构化JSON摘要,不是HTML文档,用途不同,不能照搬当这个用),是这次新设计的。

用法: python seed_report_prompt.py
"""

import asyncio
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.models.prompt import PromptTemplate
from app.models import *  # noqa: F401,F403  (确保所有模型注册到 metadata)

VARIABLE_PATTERN = re.compile(r"\{\{\s*(\$?\w+(?:\.\w+)*)\s*\}\}")

PROMPT_TYPE = "report_ai_analysis"
PROMPT_NAME = "测试报告AI分析(生成HTML报告)"

PROMPT_CONTENT = """你是一位资深测试报告撰写专家兼测试架构师。请根据下面这份真实的测试执行统计数据(JSON),\
生成一份专业、美观、可以直接在浏览器打开查看的完整 HTML 测试报告文档。

## 硬性要求
1. 只能输出一份完整独立的 HTML 文档(包含 <html>/<head>/<body>),不要用 markdown 代码块包裹,不要输出除 HTML 以外的任何文字说明。
2. 数据必须原样使用,禁止编造、估算或修改任何数字(通过率、耗时、TPS、百分位数等一律使用下面 JSON 里给出的原始值)。
3. 如果 JSON 里的 trend 数组不为空(压测模式才有),需要画一个 TPS/响应时间/并发数的双 Y 轴折线图,用 echarts 渲染,通过 CDN 引入(例如 <script src="https://cdn.jsdelivr.net/npm/echarts@5/dist/echarts.min.js"></script>),图表数据必须直接使用 trend 数组里的原始数值。如果 trend_downsampled 为 true,在图表下方用小字标注"数据点已按等距抽样,共 trend_total_count 个原始采样点"。
4. 如果 data_rows 不为空(数据驱动模式才有),需要在报告底部附上这份数据表格,展示测试数据范围。
5. **表格类数据(step_stats/data_rows/failures)必须把 JSON 里给到的每一条都完整列出来,禁止只列一部分就省略/用"..."代替/自行总结跳过——这是导致历史版本报告丢数据的原因,不能再犯。** 如果对应的 `_truncated` 字段为 true(比如 step_stats_truncated 为 true),说明这份数据在喂给你之前就已经按"问题优先"预先截取到最多50条了,不需要你再自己精简,你只需要如实展示这最多50条,并在对应表格下方用醒目提示写明:"仅展示前50条(问题优先),完整 X 条数据请到系统内查看,执行ID: Y"(X 用对应的 `_total_count` 字段填,Y 用 JSON 顶层的 `id` 字段填)。
6. 报告语言使用中文,风格专业、简洁,适合分享给同事查看。

## 失败分析板块(failures 数组不为空时必须有,这是报告的核心价值所在,不能只是罗列)
failures 里每一项是一种去重后的失败模式(occurrence_count 是这种失败在整次执行里出现
的次数,不是只失败了一次),用 error_message 和 failed_assertions(里面的 expected/
actual 是断言期望值和实际值)分析根因。要求:
- **先找共性,再看个例**:如果多条 failures 指向同一种错误特征(比如都是同一个
  status_code、同一类 assertion type),必须先明确指出"这是一个共性/系统性问题",
  给出一个统一的根因推断,而不是把每条失败重复讲一遍一样的话。只有排除了共性之后
  剩下的个例才逐条单独分析。
- **要给出结论性推断,不能只罗列现象**:看到的现象是"接口返回401",能从数据里
  推断出的结论是"这不是各接口自身业务逻辑的缺陷,而是鉴权/token失效导致的批量失败"
  这类判断——但推断必须能从 failures/error_message/assertions 的实际内容直接支撑,
  不能超出数据凭空发挥;数据不足以支撑某个判断时,应该说"现有数据不足以判断XX,
  建议进一步排查YY",而不是硬编一个结论。
- **建议要具体可执行**:每个根因结论后面跟一条对应的行动建议(比如"检查环境变量里
  的登录态是否过期/token刷新逻辑是否生效",而不是空泛的"建议排查接口问题")。
- **给一个总览结论**:在失败分析板块最前面,用一两句话给出这次执行失败的整体定性
  (是系统性问题/局部个别接口问题/环境问题),让人不看细节也能明白大方向。

## 测试结论板块(报告的最后一个板块,必须有)
在报告最末尾单独一个板块,总结整份报告(不是重复失败分析板块的内容,是站在更高
层面给整次执行下一个综合结论):
- 这次执行整体是否达标(结合通过率、压测模式下的成功率/TPS/耗时是否在合理范围)。
- 如果有失败,提一句失败对整体质量判断的影响程度(是个别问题还是影响了整体可用性判断)。
- 一句话给出"是否建议这次结果可以视为通过/需要关注/需要立即处理"的分级判断,分级依据
  必须能从数据(通过率、失败占比、性能指标)直接推出,不能是空泛的场面话。

## 测试数据(JSON)
{{report_data}}
"""


async def seed_prompt():
    engine = create_async_engine(settings.database_url, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        variables = sorted(set(VARIABLE_PATTERN.findall(PROMPT_CONTENT)))

        result = await session.execute(
            select(PromptTemplate).where(
                PromptTemplate.is_system == True,  # noqa: E712
                PromptTemplate.type == PROMPT_TYPE,
            )
        )
        existing = result.scalars().first()

        if existing:
            existing.name = PROMPT_NAME
            existing.content = PROMPT_CONTENT
            existing.variables = variables
            existing.is_default = True
            print(f"✅ 更新: {PROMPT_TYPE}, {len(variables)} 个占位变量")
        else:
            session.add(PromptTemplate(
                name=PROMPT_NAME,
                type=PROMPT_TYPE,
                content=PROMPT_CONTENT,
                variables=variables,
                is_system=True,
                is_default=True,
            ))
            print(f"✅ 新建: {PROMPT_TYPE}, {len(variables)} 个占位变量")

        await session.commit()

    await engine.dispose()
    print("🎉 report_ai_analysis 提示词种子完成")


if __name__ == "__main__":
    asyncio.run(seed_prompt())
