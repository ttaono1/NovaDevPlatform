"""
结构化测试用例生成器 (Structured Case Generator)

核心 AI 模块：将非结构化需求文档转化为可执行的测试用例。

================================================================================
【设计说明】生成流程
================================================================================

1. 接收测试需求描述
2. RAG 检索相关文档片段
3. 组装 Prompt（System + Context + User）
4. 调用 LLM 生成结构化 JSON
5. 解析并验证 JSON 格式
6. 返回符合 TestStep 数据结构的测试用例

================================================================================
"""

import asyncio
import json
import re
import os
from datetime import datetime
from dataclasses import dataclass, field
from typing import Any

import logging
from app.services.ai.config import LLMProvider, ai_settings
from app.services.ai.retriever import RAGRetriever, RetrievalResult

logger = logging.getLogger(__name__)


# ============== System Default - Test Case Generation (CoT)


SYSTEM_PROMPT = """你是一个专业的软件测试工程师 AI 助手。你的任务是深入分析需求文档，设计高覆盖率的测试用例。

## 数量原则
请根据需求内容的实际复杂度，自动决定生成用例的数量。务必覆盖所有功能点、异常场景和边界条件，不设数量上限。

## 结构化组织 (重要)
- **模块分级**：在“模块”列中使用 `>` 分隔符来表示层级结构（例如：`用户管理 > 登录 > 异常场景`）。
- **测试点思维**：不要只生成平铺的用例，要体现出功能模块、子模块、测试点的逻辑递进关系。
- **XMind 兼容**：这些层级会被自动转化为思维导图的节点。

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

1. **深度覆盖**：覆盖正常流、异常流、边界值
2. **IoT 特性**：涉及设备控制时，步骤中需包含 MQTT Topic 和 Payload 示例
3. **清晰简洁**：语言精练，逻辑清晰
"""


# ============== System Default - API Test Case Generation ==============

API_SYSTEM_PROMPT = """你是一个专业的接口自动化测试工程师 AI 助手。根据给定的接口列表,为每个接口生成结构化的接口自动化测试用例。

## 用例类型(每个接口默认都要覆盖全部4类,除非"用例类型要求"里明确排除了某类)
- positive(正向,**至少2条**):合法参数、正常业务场景,必填参数全部填写,选填参数合理组合
- negative(负向,**至少3条**):非法输入,细分三种都要覆盖——必填参数缺失/参数类型错误(字符串传数字等)/参数值非法(枚举外值、负数、超长字符串等)
- boundary(边界,**至少2条**):数值型(0/最大值/最小值/负数)、字符串型(空串/最大长度/特殊字符)、数组型(空数组/单元素/最大元素数),按接口实际参数类型选适用的
- exception(异常,**至少2条**):无鉴权/过期Token、无权限访问他人资源、重复提交(幂等性)
- **重要:每条用例只验证一个错误点/边界点**,不要在同一条用例里同时触发多个不同的非法参数
- **必填字段逐条生成**:接口列表里如果给了`request_body_required_fields`(必填字段清单),每个必填字段单独生成一条"缺失该字段"的negative用例,不要合并成一条

## 状态码断言规则(必须按接口规范判断,不能一律写200)
- 如果接口信息里给了`declared_status_codes`(声明的响应状态码),positive用例的状态码断言优先用这里声明的成功码
- 没有声明信息时按语义判断:同步接口(响应直接含业务数据)用200;创建资源接口(POST创建)可能是201;
  异步任务提交接口(响应里有task_id/biz_task_id或明显是"已受理"语义)用202,并断言任务ID字段非空(见下方"字段存在性断言"写法),不要断言任务终态(那需要轮询,超出单接口测试范围)

## 断言原则(严格按 AI-TestOps 现有断言编辑器的字段约定输出,不要自创结构)
- 断言只有 `field`/`operator`/`expected` 三个字段,没有单独的 type/path 字段:
  - 断言 HTTP 状态码:`field` 填字面量 `"status_code"`
  - 断言响应体字段:`field` 填 JSONPath,必须以 `$.` 开头,如 `"$.data.id"`
- `operator` 只能是以下十二种之一:`eq`(等于)/`ne`(不等于,注意不是neq)/`gt`/`lt`/`gte`/`lte`/`contains`/`not_contains`/`exists`/`not_exists`/`is_null`/`not_null`
- **字段存在性/为null断言**:四个算子都无需填 `expected`——`exists`(字段存在,含值为 null 的情况)、`not_exists`(字段不存在)、`is_null`(字段存在且值为 null)、`not_null`(字段存在且值非 null),如 `{"field": "$.data", "operator": "exists"}`
- 不要凭空假设业务成功码是 0,如果提供了"项目生成配置"里的 success_code,严格使用该值
- 很多接口 HTTP 状态码恒为 200,真正的业务错误通过响应体里的业务码字段区分,不要想当然按 HTTP 语义断言状态码
- 如果提供了响应壳结构(response_envelope),断言的JSONPath要基于这个结构
- positive用例必须至少有2个响应体字段断言(不能只断言状态码)

## 负向/边界用例的 expected 断言策略(避免"后端宽容陷阱")
部分查询类接口(list/detail)对非法ID(0/负数/不存在的ID/字符串)不返回4xx,而是200+空数据——
如果不确定后端行为,**不要**默认写 `status_code eq 4xx`,按下面优先级选断言方式:
1. 优先断言业务码非成功(如`field: "$.code", operator: "ne", expected: <success_code>`)
2. 其次断言响应data为空(如`field: "$.data", operator: "not_exists"`)
3. 实在无法判断,用状态码但操作符改用更宽松的判断,并在 case 的 `interface_name` 末尾追加"(后端实际行为待确认)"提示人工复核

## 请求构造原则(公共请求头/签名 —— 如果"项目生成配置"里提供了以下内容,必须体现在request里,不能只是知道、不落地)
- **公共请求头(common_headers)**:凡是标记 `required: true` 的公共头,**每一条用例都必须加入 `request.headers`**;
  值不知道具体是什么就写成变量占位符,如 `"{{auth_token}}"` `"{{app_key}}"`,不要留空或编造假值,
  占位符命名参考头名本身(如 `X-App-Key` → `{{app_key}}`),由执行阶段的环境变量/前置步骤实际赋值
- **签名规则(signature_rule)**:LLM 不具备计算真实签名值的能力(需要密钥且是运行时计算),不要伪造签名值。
  正确做法:在 `request.headers` 里加对应的签名头(头名从 signature_rule 的描述里推断,如 `X-Sign`),值填占位符 `"{{signature}}"`,
  由人工在采纳后于该资产的 `pre_script` 里补充真实签名计算逻辑。**这是当前架构的已知限制:签名计算本质上要在
  执行时通过 pre_script 完成,生成阶段只能占位提示,不能假装自己算出了签名**

## 提取规则(extractors)原则
- 用于把本次响应中的值(如新建资源的id、登录返回的token)提取成变量,供后续依赖此接口的场景复用
- 字段固定为 `name`/`source`/`expression`/`type`:source 只能是 `body` 或 `header`;
  expression 是JSONPath(source=body时)或响应头名称(source=header时);type 固定填 `jsonpath`

## 输出格式(必须是合法JSON,不要输出多余解释文字)
输出一个JSON数组,每个元素代表一条用例:
```json
[
  {
    "interface_name": "接口名称",
    "method": "GET/POST/PUT/DELETE",
    "url": "/api/v1/xxx",
    "request": {"headers": {}, "params": {}, "body": {}},
    "assertions": [
      {"field": "status_code", "operator": "eq", "expected": 200},
      {"field": "$.data.id", "operator": "eq", "expected": "..."}
    ],
    "extractors": [{"name": "变量名", "source": "body", "expression": "$.data.id", "type": "jsonpath"}],
    "case_type": "positive"
  }
]
```
"""


# ============== System Default - Single Interface Positive Seed Case ==============
# 新设计(不是从api-test迁移),只生成1条最简正向用例,不含负向/边界/异常/DB自恢复多步场景/
# db_query断言——作为后续"发散生成"(根据种子用例衍生变体)的输入种子,发散生成本身还没做。
# 断言用 field/operator/expected 这套(和上面 API_SYSTEM_PROMPT 一致),不是老提示词
# generate_single.md 的 type/path 那套,天然不需要 parse_api_response 里的归一化兜底。
API_GENERATE_SINGLE_POSITIVE_PROMPT = """你是一个专业的接口自动化测试工程师 AI 助手。根据给定的接口信息,只生成 1 条最基础的正向(happy path)测试用例,用于后续人工复核或作为衍生更多用例的种子——不要生成负向/边界/异常用例,不要生成多步场景。

## 生成要求
- 只输出 1 条用例,`case_type` 固定为 `"positive"`
- 必填参数全部按接口规范合理填写,选填参数可以省略
- 路径参数用真实值(数字ID如 `1`/`100`,或明确短变量如 `{{model_id}}`),**严禁**用描述性长占位符(如 `{{valid_user_id}}`)
- 具备唯一性约束的字段(手机号/邮箱/账号/昵称等)用 `{{uniq8}}`/`{{uniq6}}`/`{{ts}}` 占位,不要硬编码具体值
- **鉴权头(强制,除非接口明确是登录/注册/发验证码这类无需登录态的接口)**:`request.headers` 必须加 `"Authorization": "Bearer {{auth_token}}"`(Bearer 前缀不可省略,变量名固定用 `{{auth_token}}`,不要改名也不要省略这个头)
- **url 必须与给定接口信息里的 path 字段完全一致,原样输出**:直接照抄,不要自行简化、截断前缀(比如接口信息里已经是完整路径 `/api/v1/xxx/yyy`,就必须原样输出,不能只留 `/yyy`)、也不要改写
- 状态码断言按接口规范判断(没有声明信息时:同步接口200,创建资源可能201,异步受理202),不要一律写200
- 断言至少2条:1条状态码断言 + 至少1条响应体字段断言(JSONPath),不要只断言状态码
- 不要生成 db_query 断言、不要生成多步场景、不要生成签名真实计算值(签名头用占位符,如 `"{{signature}}"`)

## 断言字段约定(严格按此,不要自创结构)
- 只有 `field`/`operator`/`expected` 三个字段,没有单独的 type/path 字段
  - 状态码断言:`field` 填字面量 `"status_code"`
  - 响应体字段断言:`field` 填 JSONPath,必须以 `$.` 开头,如 `"$.data.id"`
- `operator` 只能是:`eq`/`ne`/`gt`/`lt`/`gte`/`lte`/`contains`/`not_contains`/`exists`/`not_exists`/`is_null`/`not_null`
- **字段存在性/为null断言**:四个算子都无需填 `expected`——`exists`(字段存在,含值为 null 的情况)、`not_exists`(字段不存在)、`is_null`(字段存在且值为 null)、`not_null`(字段存在且值非 null),如 `{"field": "$.data", "operator": "exists"}`

## 输出格式(必须是合法JSON,不要输出多余解释文字)
```json
{
  "cases": [
    {
      "interface_name": "接口名称",
      "method": "GET/POST/PUT/DELETE",
      "url": "/api/v1/xxx",
      "name": "用例名称",
      "case_type": "positive",
      "request": {"headers": {}, "params": {}, "body": {}},
      "assertions": [
        {"field": "status_code", "operator": "eq", "expected": 200},
        {"field": "$.data.id", "operator": "eq", "expected": "..."}
      ],
      "extractors": []
    }
  ]
}
```
"""


# ============== System Default - Project Common Rules Extraction ==============
# 移植自 api-test/prompts/extract_common_rules.md,供"接口测试配置"页Tab4的
# "AI解析项目规范文档"入口使用,输出结果仅供预填表单,不直接落库,必须经人工复核确认。

EXTRACT_COMMON_RULES_PROMPT = """你是一名资深接口测试架构师。下面给出某项目的**公共规范文档**（通常是 README / 接口规范，描述统一响应格式、公共请求头、签名算法、错误码等）。请把其中的**项目级公共规范**抽取成结构化 JSON。

## 抽取目标（严格按此 schema 输出）

```json
{
  "response_envelope": {
    "code_path": "业务码所在 JSONPath，通常 $.code",
    "data_path": "业务数据所在 JSONPath，通常 $.data",
    "message_path": "提示信息 JSONPath，通常 $.message"
  },
  "success_code": "业务成功码（字符串，如 \\"200\\" 或 \\"0\\"），拿不准就 null",
  "common_headers": [
    {"name": "X-App-Key", "required": true, "value": "应用标识,一句话描述用途"}
  ],
  "signature_rule": {"algorithm": "如 HMAC-SHA256", "summary": "一句话签名规则"},
  "error_code_rules": [
    {"code": "400", "message": "请求参数错误"}
  ]
}
```

## 规则
- **只抽文档里明确写了的内容**；文档没提到的字段留空（`""` / `[]` / `null`），**绝不臆造**。
- `common_headers`：只列公共/全局头（X-App-Key、X-Sign、X-Timestamp、Authorization 等），不要列某个接口特有的业务字段。
- `error_code_rules`：必须提取文档中出现的**所有**错误码（包含公共通用错误码、业务细粒度错误码、模块专有码等）。请完整扫描整篇文档的所有相关章节（例如 8.1、8.2 等中的所有列表或表格），把每一个出现的错误码和对应信息都提取出来，绝对不能因为数量多而截断或遗漏。
- `signature_rule.summary` 用一句话概括，不要贴整段代码。
- **只输出 JSON 对象**，不要任何额外文字、解释或 Markdown 围栏外内容。
"""


# ============== System Default - AI 接口列表解析(规则解析失败兜底) ==============
# 之前 document_parser.py 的 parse_markdown/parse_openapi 是纯正则/结构化解析,遇到
# PDF转Markdown导致的内容散乱、字段错位、非标准章节格式就会失败。这里补一个AI兜底,
# 不是照搬 api-test 的 extract_api_spec.md(那个是"深挖单个接口的完整规范",粒度更细,
# 通常在已经按接口分好段之后逐段调用),这里要的是"整篇文档→接口列表"这个更粗粒度的任务,
# 借鉴它"应对杂乱PDF转文档"的思路,重新设计输出schema对齐 ParsedInterface。

AI_PARSE_INTERFACE_LIST_PROMPT = """你是一名严谨的 API 文档结构化助手。下面会给你一整份接口文档(可能是从 PDF/Word 转出的
Markdown,存在内容散乱、字段错位、繁体异体字、非标准章节格式等问题,这也是它没能被规则解析成功的原因)。
你的任务是从中识别出**所有**接口定义,输出为一个 JSON 数组。

## 输出格式(必须是合法JSON数组,不要任何解释文字或Markdown围栏外内容)
```json
[
  {
    "name": "接口中文业务名(优先从标题或段落正文的'说明'、'描述'、'接口名'中提取中文名称；若整段完全无中文名才使用 path)",
    "method": "GET|POST|PUT|DELETE|PATCH",
    "path": "/api/v1/xxx",
    "module": "所属模块(来自一级标题/章节归类,识别不出留null)"
  }
]
```

## 规则
1. **优先提取业务中文名**: 接口名称 name 必须优先提取该接口对应的中文业务名(如"发送短信/邮箱验证码"、"注册新账号")，常出现在章节标题或正文首行的"**说明**："、"**描述**："、"**接口名称**："等位置。不要图省事直接把 path 填进 name。
2. **不要遗漏**: 文档里凡是能看出是一个独立接口定义的段落(即使格式不标准、字段不全)都要识别出来，不要因为格式不完美就跳过
3. **不要臆造**: 只需输出接口基本属性：名称(name)、请求方法(method)、请求路径(path)、所属模块(module)。不要包含任何复杂的请求体、参数定义或响应结构，避免生成内容过长导致超时。
4. **清理转义符**: 路径 path 中的 Markdown 转义符(如 `\\-`、`\\_`)需还原为正常字符(如 `-`、`_`)。
5. **method+path 是必须的**: 如果一个段落连方法和路径都看不出来,不要把它当作接口,跳过
6. **模块归类**: 按文档的一级/二级标题层级归类,同一模块下的接口module字段保持一致
5. 如果整篇文档确实一个接口都识别不出来,返回空数组 `[]`,不要报错也不要编造
6. **path 必须是完整绝对路径,不能只输出相对于公共前缀的片段**:很多文档会在开头或某个章节声明一个
   公共路径前缀(如"Base Path: `/api/v1/account`"、"Admin Base Path: `/api/v1/admin/account`"、
   "接口前缀""统一路径"等表述),然后每个接口只写相对部分(如"GET /profile")。遇到这种情况,
   你必须把声明的前缀拼接到该接口的相对路径前面,输出拼接后的完整路径(如"/api/v1/account/profile"),
   不能原样只输出文档里写的那段相对路径。如果文档里声明了多个前缀(如普通用户 Base Path 和
   Admin Base Path),要根据接口所在的模块/章节判断该用哪一个前缀。
"""


# ============== LLM 服务 ==============

@dataclass
class LLMResponse:
    """LLM 响应"""
    content: str
    usage: dict[str, int] = field(default_factory=dict)
    model: str = ""


class BaseLLM:
    """LLM 抽象基类"""
    
    async def generate(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        """生成文本"""
        raise NotImplementedError

    async def stream_generate(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ):
        """流式生成文本"""
        raise NotImplementedError


class MockLLM(BaseLLM):
    """
    Mock LLM 服务
    
    返回预设的测试用例，用于测试流程。
    """
    
    async def generate(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        """返回 Mock 测试用例"""
        
        # 根据用户输入生成不同的 Mock 响应
        user_message = ""
        for msg in messages:
            if msg.get("role") == "user":
                user_message = msg.get("content", "")
                break
        
        # 检测关键词来生成不同类型的 Mock 用例
        if "mqtt" in user_message.lower() or "设备" in user_message or "iot" in user_message.lower():
            mock_response = self._mock_iot_case()
        elif "登录" in user_message or "login" in user_message.lower():
            mock_response = self._mock_login_case()
        else:
            mock_response = self._mock_http_case()
        
        return LLMResponse(
            content=json.dumps(mock_response, ensure_ascii=False, indent=2),
            usage={"prompt_tokens": 100, "completion_tokens": 200},
            model="mock-llm",
        )

    async def stream_generate(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ):
        """Mock 流式生成文本"""
        res = await self.generate(messages, temperature, max_tokens)
        content = res.content
        # 模拟流式：将内容分成一小块一小块
        chunk_size = 20
        import asyncio
        for i in range(0, len(content), chunk_size):
            yield content[i:i + chunk_size]
            await asyncio.sleep(0.05)
    
    def _mock_iot_case(self) -> dict:
        """Mock IoT 测试用例"""
        return {
            "title": "设备开关控制测试",
            "description": "测试通过 MQTT 控制设备开关并验证状态上报",
            "steps": [
                {
                    "type": "mqtt_publish",
                    "name": "发送开机指令",
                    "config": {
                        "broker": "{{mqtt_broker}}",
                        "topic": "device/{{device_id}}/command",
                        "payload": {"cmd": "power_on", "source": "test"},
                        "qos": 1
                    }
                },
                {
                    "type": "mqtt_wait",
                    "name": "等待设备状态上报",
                    "config": {
                        "topic": "device/{{device_id}}/status",
                        "timeout_seconds": 10,
                        "match_condition": {"$.power": "on"}
                    },
                    "extractors": [
                        {"name": "power_status", "source": "body", "path": "$.power", "type": "jsonpath"}
                    ],
                    "assertions": [
                        {"type": "jsonpath", "path": "$.power", "expected": "on"}
                    ]
                },
                {
                    "type": "wait",
                    "name": "等待设备稳定",
                    "config": {"wait_type": "fixed", "duration_seconds": 2}
                },
                {
                    "type": "mqtt_publish",
                    "name": "发送关机指令",
                    "config": {
                        "broker": "{{mqtt_broker}}",
                        "topic": "device/{{device_id}}/command",
                        "payload": {"cmd": "power_off", "source": "test"},
                        "qos": 1
                    }
                },
                {
                    "type": "mqtt_wait",
                    "name": "等待关机状态确认",
                    "config": {
                        "topic": "device/{{device_id}}/status",
                        "timeout_seconds": 10,
                        "match_condition": {"$.power": "off"}
                    },
                    "assertions": [
                        {"type": "jsonpath", "path": "$.power", "expected": "off"}
                    ]
                }
            ]
        }
    
    def _mock_login_case(self) -> dict:
        """Mock 登录测试用例"""
        return {
            "title": "用户登录测试",
            "description": "测试用户登录接口并验证 Token 获取",
            "steps": [
                {
                    "type": "http",
                    "name": "登录接口",
                    "config": {
                        "method": "POST",
                        "url": "{{base_url}}/api/auth/login",
                        "headers": {"Content-Type": "application/json"},
                        "body": {"username": "{{username}}", "password": "{{password}}"}
                    },
                    "extractors": [
                        {"name": "token", "source": "body", "path": "$.data.token", "type": "jsonpath"}
                    ],
                    "assertions": [
                        {"type": "status_code", "expected": 200},
                        {"type": "jsonpath", "path": "$.code", "expected": 0}
                    ]
                },
                {
                    "type": "http",
                    "name": "获取用户信息",
                    "config": {
                        "method": "GET",
                        "url": "{{base_url}}/api/user/profile",
                        "headers": {"Authorization": "Bearer {{token}}"}
                    },
                    "assertions": [
                        {"type": "status_code", "expected": 200}
                    ]
                }
            ]
        }
    
    def _mock_http_case(self) -> dict:
        """Mock 通用 HTTP 测试用例"""
        return {
            "title": "API 接口测试",
            "description": "测试通用 REST API 接口",
            "steps": [
                {
                    "type": "http",
                    "name": "获取列表",
                    "config": {
                        "method": "GET",
                        "url": "{{base_url}}/api/items",
                        "headers": {"Authorization": "Bearer {{token}}"},
                        "params": {"page": 1, "size": 10}
                    },
                    "assertions": [
                        {"type": "status_code", "expected": 200}
                    ]
                }
            ]
        }


class OpenAILLM(BaseLLM):
    """
    OpenAI LLM 服务
    
    使用 GPT-4 或其他模型。
    """
    
    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
    ):
        self.api_key = api_key or ai_settings.openai_api_key
        self.model = model or ai_settings.openai_model
        self.base_url = base_url or ai_settings.openai_base_url
        self._client = None
    
    async def _get_client(self):
        if self._client is None:
            import httpx
            # 确保 base_url 以 / 结尾，否则 httpx 会在拼接时丢弃最后一个路径段
            url = self.base_url or "https://api.openai.com/v1"
            if not url.endswith("/"):
                url += "/"
                
            self._client = httpx.AsyncClient(
                base_url=url,
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=httpx.Timeout(connect=10.0, read=240.0, write=30.0, pool=10.0),
            )
        return self._client
    
    async def generate(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        """调用 OpenAI Chat API (含 429 及瞬时连接错误重试)"""
        import httpx
        from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception

        def is_retryable_error(e):
            if isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 429:
                return True
            return isinstance(e, httpx.TransportError)  # 覆盖 RemoteProtocolError/ConnectError/ReadError 等瞬时连接错误

        @retry(
            stop=stop_after_attempt(5),
            wait=wait_exponential(multiplier=2, min=2, max=60),
            retry=retry_if_exception(is_retryable_error),
            reraise=True
        )
        async def _do_generate():
            client = await self._get_client()
            try:
                response = await client.post(
                    "/chat/completions",
                    json={
                        "model": self.model,
                        "messages": messages,
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                        "stream": False,
                    },
                )
                response.raise_for_status()
                return response.json()
            except httpx.HTTPStatusError as e:
                try:
                    error_json = e.response.json()
                    error_msg = error_json.get("error", {}).get("message", e.response.text)
                except Exception:
                    error_msg = e.response.text
                raise Exception(f"大模型 API 调用失败 ({e.response.status_code}): {error_msg}") from e

        data = await _do_generate()
        content = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})
        
        return LLMResponse(
            content=content,
            usage=usage,
            model=self.model,
        )

    async def stream_generate(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ):
        """调用 OpenAI Chat API (流式，含 429 重试)"""
        import httpx
        import asyncio
        
        max_retries = 5
        retry_delay = 2
        
        for attempt in range(max_retries):
            try:
                client = await self._get_client()
                async with client.stream(
                    "POST",
                    "/chat/completions",
                    json={
                        "model": self.model,
                        "messages": messages,
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                        "stream": True,
                    },
                ) as response:
                    if response.status_code != 200:
                        # 对于非200状态，先读取内容，再抛出异常，以便我们捕获详细错误信息
                        await response.aread()
                        response.raise_for_status()
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        # Remove "data:" prefix and leading/trailing whitespace
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            data = json.loads(data_str)
                            if not data: continue
                            choices = data.get("choices", [])
                            if not choices: continue
                            delta = choices[0].get("delta", {})
                            content = delta.get("content", "")
                            if content:
                                yield content
                        except json.JSONDecodeError:
                            continue
                # If we successfuly finished the stream, break the retry loop
                break
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 429 and attempt < max_retries - 1:
                    logger.warning(f"Rate limit (429) hit, retrying in {retry_delay}s... (attempt {attempt+1})")
                    await asyncio.sleep(retry_delay)
                    retry_delay *= 2
                    continue
                try:
                    error_json = e.response.json()
                    error_msg = error_json.get("error", {}).get("message", e.response.text)
                except Exception:
                    error_msg = e.response.text
                raise Exception(f"大模型流式调用失败 ({e.response.status_code}): {error_msg}") from e


class GeminiLLM(BaseLLM):
    """
    Gemini LLM 服务
    """
    
    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
    ):
        self.api_key = api_key or ai_settings.gemini_api_key
        self.model = model or ai_settings.gemini_model
        self.base_url = base_url or "https://generativelanguage.googleapis.com"
        self._client = None
    
    async def _get_client(self):
        if self._client is None:
            import httpx
            self._client = httpx.AsyncClient(timeout=300.0)
        return self._client
    
    async def generate(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        """调用 Gemini API (含 429 重试)"""
        import httpx
        from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception

        def is_rate_limit_error(e):
            return isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 429

        @retry(
            stop=stop_after_attempt(5),
            wait=wait_exponential(multiplier=2, min=2, max=60),
            retry=retry_if_exception(is_rate_limit_error),
            reraise=True
        )
        async def _do_generate():
            client = await self._get_client()
            # 转换消息格式
            contents = []
            for msg in messages:
                role = "user" if msg["role"] == "user" else "model"
                contents.append({
                    "role": role,
                    "parts": [{"text": msg["content"]}]
                })
            
            # 尝试访问的路径列表，兼容不同版本
            target_versions = ["v1beta", "v1"]
            last_error = None
            
            for version in target_versions:
                try:
                    response = await client.post(
                        f"{clean_base}/{version}/models/{self.model}:generateContent",
                        params={"key": self.api_key},
                        json={
                            "contents": contents,
                            "generationConfig": {
                                "temperature": temperature,
                                "maxOutputTokens": max_tokens,
                            }
                        },
                    )
                    
                    if response.status_code == 200:
                        return response.json()
                    
                    # 如果不是 404，说明可能是 Key 或别的问题，直接报错不尝试其它版本
                    if response.status_code != 404:
                        break
                    
                    last_error = response
                except Exception as e:
                    last_error = e
                    continue
            
            # 如果走到这里，说明都失败了
            if isinstance(last_error, httpx.Response):
                try:
                    err_json = last_error.json()
                    err_msg = err_json.get("error", {}).get("message", last_error.text)
                except:
                    err_msg = last_error.text
                raise Exception(f"Gemini API Error (404/Fail): {err_msg}")
            else:
                raise Exception(f"Gemini API Error: {str(last_error)}")

        data = await _do_generate()
        content = data["candidates"][0]["content"]["parts"][0]["text"]
        
        return LLMResponse(
            content=content,
            usage={},
            model=self.model,
        )

    async def stream_generate(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ):
        """调用 Gemini API (流式，含 429 重试)"""
        import httpx
        import asyncio
        
        # 转换消息格式
        contents = []
        for msg in messages:
            role = "user" if msg["role"] == "user" else "model"
            contents.append({
                "role": role,
                "parts": [{"text": msg["content"]}]
            })

        max_retries = 5
        retry_delay = 5  # 增加初始等待时间
        
        for attempt in range(max_retries):
            try:
                client = await self._get_client()
                clean_base = self.base_url.rstrip("/")
                
                # 尝试版本列表
                target_versions = ["v1beta", "v1"]
                last_stream_error = None
                
                success = False
                for version in target_versions:
                    try:
                        async with client.stream(
                            "POST",
                            f"{clean_base}/{version}/models/{self.model}:streamGenerateContent",
                            params={"key": self.api_key},
                            json={
                                "contents": contents,
                                "generationConfig": {
                                    "temperature": temperature,
                                    "maxOutputTokens": max_tokens,
                                },
                                "safetySettings": [
                                    {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
                                    {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
                                    {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
                                    {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"}
                                ]
                            },
                        ) as response:
                            if response.status_code == 200:
                                async for line in response.aiter_lines():
                                    if not line: continue
                                    
                                    # 处理可能的 SSE 前缀
                                    clean_line = line.strip()
                                    if clean_line.startswith("data: "):
                                        clean_line = clean_line[6:].strip()
                                    
                                    # 移除 JSON 数组的标识符 (Google Native Stream 格式为 [{},{},...])
                                    if clean_line.startswith("["): clean_line = clean_line[1:].strip()
                                    if clean_line.endswith("]"): clean_line = clean_line[:-1].strip()
                                    if clean_line.startswith(","): clean_line = clean_line[1:].strip()
                                    
                                    if not clean_line: continue
                                    
                                    try:
                                        data = json.loads(clean_line)
                                        # 检查是否被安全过滤器拦截
                                        candidates = data.get("candidates", [])
                                        if candidates:
                                            candidate = candidates[0]
                                            # 如果被拦截，finishReason 会是 SAFETY
                                            if candidate.get("finishReason") == "SAFETY":
                                                yield "⚠️ [Google 安全过滤器拦截了此部分内容的生成]\n"
                                                continue
                                                
                                            parts = candidate.get("content", {}).get("parts", [])
                                            for p in parts:
                                                text = p.get("text", "")
                                                if text: yield text
                                        # 2. OpenAI-like Format (if using a proxy)
                                        elif "choices" in data:
                                            delta = data["choices"][0].get("delta", {})
                                            text = delta.get("content", "")
                                            if text: yield text
                                    except:
                                        # 记录无法解析的行，方便调试
                                        # logger.debug(f"Failed to parse line: {clean_line[:50]}")
                                        continue
                                success = True
                                break
                            elif response.status_code == 429:
                                raise httpx.HTTPStatusError("Rate Limit", request=response.request, response=response)
                            elif response.status_code == 404:
                                last_stream_error = response
                                continue
                            else:
                                response.raise_for_status()
                    except (httpx.HTTPStatusError, httpx.ConnectError) as e:
                        if isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 429:
                            raise e # 抛出给外层重试逻辑处理
                        last_stream_error = e
                        continue
                
                if success:
                    break
                else:
                    if isinstance(last_stream_error, httpx.Response):
                        raise Exception(f"Gemini Stream Error: {last_stream_error.text}")
                    else:
                        raise last_stream_error or Exception("Unknown stream error")

            except (httpx.HTTPStatusError, Exception) as e:
                is_429 = (isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 429) or "429" in str(e)
                if is_429 and attempt < max_retries - 1:
                    wait_time = retry_delay * (2 ** attempt)
                    logger.warning(f"触发 Google 频率限制 (429)，将在 {wait_time} 秒后重试... (当前第 {attempt+1} 次尝试)")
                    await asyncio.sleep(wait_time)
                    continue
                raise e


class CcrProxyLLM(BaseLLM):
    """
    CCR-Proxy LLM 服务（服务端直连 ccr-proxy 网关）

    走 ccr-proxy 的 /v1/messages（Anthropic Messages 格式、非流式），与
    ai-work-testing 的 ccrproxy 客户端对齐。base_url 填 ccr-proxy 根地址
    （不含 /v1/messages 后缀），鉴权用 Authorization: Bearer <api_key>。
    """

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
    ):
        self.api_key = (api_key or "").strip()
        self.model = (model or "").strip()
        self.base_url = (base_url or "").strip().rstrip("/")
        self._client = None

    async def _get_client(self):
        if self._client is None:
            import httpx
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=httpx.Timeout(connect=10.0, read=240.0, write=30.0, pool=10.0),
            )
        return self._client

    @staticmethod
    def _to_anthropic_messages(messages: list[dict[str, Any]]):
        """把 OpenAI 风格 [{role, content}] 转成 Anthropic Messages 格式。

        支持 string content 以及包含 text / image_url 的 list content。
        system 抽成顶层 system 字段，其余 user/assistant 转成 Anthropic content 数组。
        """
        system_parts: list[str] = []
        out: list[dict] = []
        for msg in messages:
            role = (msg.get("role") or "user").lower()
            content = msg.get("content")
            if role == "system":
                if isinstance(content, str):
                    system_parts.append(content)
                elif isinstance(content, list):
                    for item in content:
                        if isinstance(item, dict) and item.get("type") == "text":
                            system_parts.append(item.get("text") or "")
                continue

            role = "assistant" if role == "assistant" else "user"
            if isinstance(content, str):
                out.append({"role": role, "content": [{"type": "text", "text": content}]})
            elif isinstance(content, list):
                anthropic_blocks: list[dict] = []
                for item in content:
                    if not isinstance(item, dict):
                        anthropic_blocks.append({"type": "text", "text": str(item)})
                        continue
                    item_type = item.get("type")
                    if item_type == "text":
                        anthropic_blocks.append({"type": "text", "text": item.get("text") or ""})
                    elif item_type == "image_url":
                        img_info = item.get("image_url") or {}
                        url = img_info.get("url") if isinstance(img_info, dict) else str(img_info)
                        url = url or ""
                        if url.startswith("data:"):
                            try:
                                header, b64_data = url.split(",", 1)
                                media_type = header.split(";")[0].replace("data:", "") or "image/png"
                                anthropic_blocks.append({
                                    "type": "image",
                                    "source": {
                                        "type": "base64",
                                        "media_type": media_type,
                                        "data": b64_data,
                                    }
                                })
                            except Exception:
                                pass
                        elif url.startswith("http://") or url.startswith("https://"):
                            anthropic_blocks.append({
                                "type": "image",
                                "source": {
                                    "type": "url",
                                    "url": url,
                                }
                            })
                    elif item_type == "image":
                        anthropic_blocks.append(item)
                    else:
                        anthropic_blocks.append(item)
                out.append({"role": role, "content": anthropic_blocks})
            else:
                out.append({"role": role, "content": [{"type": "text", "text": str(content or "")}]})
        system = "\n\n".join(system_parts).strip()
        return system, out

    async def generate(
        self,
        messages: list[dict[str, Any]],
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        """调用 ccr-proxy /v1/messages（非流式）。"""
        import httpx

        if not self.base_url:
            raise Exception("ccr-proxy 未配置 base_url")
        if not self.api_key:
            raise Exception("ccr-proxy 未配置 api_key")

        system, anthropic_messages = self._to_anthropic_messages(messages)
        payload: dict = {
            "max_tokens": max_tokens,
            "messages": anthropic_messages,
        }
        # 与 ai-work-testing 的 ccrproxy 客户端对齐：model 留空则省略（服务端用默认模型）
        if self.model:
            payload["model"] = self.model
        if system:
            payload["system"] = system
        # 与 ai-work-testing 的 ccrproxy 客户端对齐：不发送 temperature，
        # 让 ccr-proxy/模型用其默认值（Anthropic Messages 缺省为 1.0）。
        # 留 temperature 参数仅为保持 BaseLLM.generate 接口一致，此处忽略。

        client = await self._get_client()
        try:
            response = await client.post("/v1/messages", json=payload)
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as e:
            try:
                error_text = e.response.text[:300]
            except Exception:
                error_text = ""
            logger.error(
                "ccr-proxy 调用失败: url=%s/v1/messages model=%r api_key=%s… status=%s error=%s",
                self.base_url, self.model, (self.api_key or "")[:6],
                e.response.status_code, error_text,
            )
            raise Exception(f"ccr-proxy 调用失败 ({e.response.status_code}): {error_text}") from e

        text_blocks = []
        thinking_blocks = []
        for block in data.get("content", []):
            if isinstance(block, dict):
                b_type = block.get("type")
                if b_type == "text":
                    text_blocks.append(block.get("text", ""))
                elif b_type == "thinking":
                    thinking_blocks.append(block.get("thinking", ""))

        content = "".join(text_blocks)
        if not content and thinking_blocks:
            content = "".join(thinking_blocks)

        usage = data.get("usage", {})

        return LLMResponse(
            content=content,
            usage=usage,
            model=data.get("model") or self.model,
        )

    async def stream_generate(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ):
        """ccr-proxy 直连为非流式客户端，暂不支持流式。"""
        raise NotImplementedError("ccr-proxy 直连暂不支持流式生成")


class GatewayFacadeLLM(BaseLLM):
    """
    统一 AI 平台模块透明收口适配器（绞杀者模式 Step 1）
    将既有业务（用例生成、接口自动测试、自愈、UI 自动化、报告摘要）统一委派至 `ai_platform.facade.ai_service`，
    无需改动 18 处旧业务代码即可享受多 Provider 熔断降级、缓存统计、多桶配额与统一账单。
    """

    def __init__(
        self,
        model: str = "default",
        source: str = "legacy_generator",
        user_id: Any = None,
        tenant_id: Any = None,
    ):
        self.model = model or "default"
        self.source = source
        self.user_id = user_id
        self.tenant_id = tenant_id

    async def generate(
        self,
        messages: list[dict[str, Any]],
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        from app.modules.ai_platform.facade import ai_service

        res = await ai_service.complete(
            messages=messages,
            model=self.model,
            temperature=temperature,
            max_tokens=max_tokens,
            user_id=self.user_id,
            tenant_id=self.tenant_id,
            source=self.source,
        )
        return LLMResponse(
            content=res.content,
            model=res.model,
            usage=res.usage,
        )

    async def stream_generate(
        self,
        messages: list[dict[str, Any]],
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ):
        from app.modules.ai_platform.facade import ai_service

        async for chunk in ai_service.stream_text(
            messages=messages,
            model=self.model,
            temperature=temperature,
            max_tokens=max_tokens,
            user_id=self.user_id,
            tenant_id=self.tenant_id,
            source=self.source,
        ):
            yield chunk

    # 兼容别名
    generate_stream = stream_generate


def get_llm_service() -> BaseLLM:
    """获取 LLM 服务实例"""
    provider = ai_settings.llm_provider
    
    if provider == LLMProvider.MOCK:
        return MockLLM()
    elif provider == LLMProvider.OPENAI:
        return OpenAILLM()
    elif provider == LLMProvider.GEMINI:
        return GeminiLLM()
    else:
        return MockLLM()


# ============== 测试用例生成器 ==============

@dataclass
class GeneratedTestCase:
    """生成的测试用例"""
    title: str
    description: str
    steps: list[dict[str, Any]] | str
    expected: str = ""
    priority: str = "P1"
    precondition: str = ""
    module: str = ""
    case_type: str = "功能测试"
    raw_response: str = ""
    context_used: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)


class TestCaseGenerator:
    """
    结构化测试用例生成器
    
    核心功能：将非结构化需求描述转化为可执行的测试用例。
    """
    
    def __init__(
        self,
        llm: BaseLLM | None = None,
        retriever: RAGRetriever | None = None,
    ):
        self._llm = llm # May be None if we want to dynamic load per request
        self._retriever = retriever

    async def _get_llm(self, model_id: str | None = None) -> BaseLLM:
        """优先通过统一 AI 平台网关调度，未配置新网关 Provider 时平滑回落旧逻辑"""
        if self._llm is not None:
            return self._llm, None

        try:
            from sqlalchemy import func, select
            from app.core.database import async_session_factory
            from app.modules.ai_platform.models.gateway import AIGatewayProvider

            async with async_session_factory() as db:
                gw_cnt = (
                    await db.execute(
                        select(func.count(AIGatewayProvider.id)).where(AIGatewayProvider.enabled.is_(True))
                    )
                ).scalar_one()
                if gw_cnt and gw_cnt > 0:
                    target_alias = "default"
                    cfg_meta = None
                    if model_id:
                        from app.modules.config_center.settings_api import get_ai_model
                        cfg_meta = await get_ai_model(model_id)
                        if cfg_meta and cfg_meta.get("model"):
                            target_alias = cfg_meta["model"]
                    return GatewayFacadeLLM(model=target_alias, source="legacy_generator"), cfg_meta
        except Exception:
            # 数据库尚未执行 v68 迁移或处于无库单元测试时，静默回落旧路径
            pass

        from app.modules.config_center.settings_api import get_ai_model, get_default_global_ai_model

        model_config = None
        if model_id:
            model_config = await get_ai_model(model_id)
        if model_config is None:
            # 无显式 model_id 或未命中 → 回落全局默认(is_default_global)，最后才退回 get_llm_service()
            model_config = await get_default_global_ai_model()

        if model_config:
            provider_lower = model_config["provider"].lower()
            if provider_lower in ["openai", "deepseek", "qwen", "custom", "azure"]:
                return OpenAILLM(
                    api_key=model_config["api_key"],
                    model=model_config["model"],
                    base_url=model_config["base_url"]
                ), model_config
            elif provider_lower == "gemini":
                return GeminiLLM(
                    api_key=model_config["api_key"],
                    model=model_config["model"],
                    base_url=model_config.get("base_url")
                ), model_config
            elif provider_lower == "ccr-proxy":
                return CcrProxyLLM(
                    api_key=model_config["api_key"],
                    model=model_config["model"],
                    base_url=model_config.get("base_url")
                ), model_config

        return self._llm or get_llm_service(), None

    async def _get_prompt(self, prompt_id: str | None = None) -> str:
        """Get prompt content, optionally by prompt_id from settings"""
        if prompt_id:
            from app.modules.config_center.settings_api import get_prompt
            prompt_config = await get_prompt(prompt_id)
            if prompt_config:
                return prompt_config["content"]

        return SYSTEM_PROMPT

    async def _get_prompt_by_type_or_default(self, prompt_type: str, fallback: str, prompt_id: str | None = None) -> str:
        """
        取提示词内容,优先级:①显式prompt_id精确匹配 ②按type查数据库里的系统默认模板
        (对应 import_api_test_prompts.py 导入的记录)③都没有则用Python里硬编码的常量兜底。
        硬编码常量只是"数据库还没跑导入脚本时"的安全网,不是长期依赖的内容来源。
        """
        if prompt_id:
            from app.modules.config_center.settings_api import get_prompt
            prompt_config = await get_prompt(prompt_id)
            if prompt_config:
                return prompt_config["content"]

        from app.modules.config_center.settings_api import get_default_prompt_by_type
        db_prompt = await get_default_prompt_by_type(prompt_type)
        if db_prompt:
            return db_prompt["content"]

        logger.warning(
            "未在数据库找到 type=%s 的系统提示词,使用硬编码兜底内容。"
            "请确认 import_api_test_prompts.py 是否已执行。",
            prompt_type,
        )
        return fallback

    async def generate_test_case(
        self,
        requirement_text: str,
        context_docs: list[str] | None = None,
        project_id: str | None = None,
        model_id: str | None = None,
        prompt_id: str | None = None,
    ) -> list[GeneratedTestCase]:
        """生成测试用例 (完整返回列表)"""
        llm, model_config = await self._get_llm(model_id)
        system_prompt = await self._get_prompt(prompt_id)
        
        context_used = context_docs or []
        if self._retriever and not context_docs and project_id:
            retrieval_results = await self._retriever.retrieve(
                query=requirement_text,
                project_id=project_id,
            )
            context_used = [r.content for r in retrieval_results]
        
        messages = self._build_messages(requirement_text, context_used, system_prompt)
        
        # Determine temperature and max_tokens
        temp = model_config.get("temperature", ai_settings.temperature) if model_config else ai_settings.temperature
        max_t = model_config.get("max_tokens", ai_settings.max_tokens) if model_config else ai_settings.max_tokens
        
        import logging
        logger = logging.getLogger(__name__)
        logger.info(f"Generating test case with LLM (model_id: {model_id}, temp: {temp}, max_t: {max_t})")

        response = await llm.generate(
            messages=messages,
            temperature=temp,
            max_tokens=max_t,
        )
        
        logger.info(f"LLM Raw Content for task: {response.content[:500]}...")
        parsed_cases = self.parse_response(response.content)
        logger.info(f"Parsed {len(parsed_cases)} cases from LLM response")
        result_cases = []
        
        for case_data in parsed_cases:
            result_cases.append(GeneratedTestCase(
                title=case_data.get("title", "未命名测试"),
                description=case_data.get("description", ""),
                steps=case_data.get("steps", []),
                expected=case_data.get("expected", ""),
                priority=case_data.get("priority", "P1"),
                precondition=case_data.get("precondition", ""),
                module=case_data.get("module", ""),
                case_type=case_data.get("case_type", "功能测试"),
                raw_response=response.content,
                context_used=context_used,
                usage=response.usage,
            ))
            
        return result_cases

    async def generate_api_test_case(
        self,
        interfaces: list[dict[str, Any]],
        case_type_filter: list[str] | None = None,
        count_range: dict[str, Any] | None = None,
        project_config: dict[str, Any] | None = None,
        model_id: str | None = None,
        prompt_id: str | None = None,
        document_text: str | None = None,
    ) -> list[dict[str, Any]]:
        """
        生成接口自动化用例(Spec驱动路径,区别于 generate_test_case 的需求文档驱动路径)。

        输出结构是 {request, assertions, extractors},不是 generate_test_case 输出的
        GeneratedTestCase(title/steps文本),两者数据结构不兼容,故走平行的新方法,
        复用同一个 TestCaseGenerator 类和 _get_llm/_get_prompt 底层逻辑。
        """
        llm, model_config = await self._get_llm(model_id)

        # 如果提供了 document_text, 且接口缺少入参细节定义, 则并发进行单个接口参数抽取以富集接口信息
        if document_text:
            tasks = []
            for item in interfaces:
                # 判断是否缺少详细参数(即 parameters 和 request_body_properties 均为空)
                if not item.get("parameters") and not item.get("request_body_properties"):
                    tasks.append(self.extract_single_interface_details_via_ai(
                        doc_text=document_text,
                        method=item.get("method", ""),
                        path=item.get("path", ""),
                        name=item.get("name", ""),
                        model_id=model_id
                    ))
                else:
                    tasks.append(None)
            
            if any(t is not None for t in tasks):
                import asyncio
                results = await asyncio.gather(*[t for t in tasks if t is not None])
                
                # 回填结果
                res_idx = 0
                for idx, t in enumerate(tasks):
                    if t is not None:
                        details = results[res_idx]
                        interfaces[idx].update(details)
                        res_idx += 1

        system_prompt = await self._get_prompt_by_type_or_default(
            "api_generate_single", API_SYSTEM_PROMPT, prompt_id
        )

        messages = self._build_api_messages(
            interfaces=interfaces,
            case_type_filter=case_type_filter or ["positive", "negative", "boundary", "exception"],
            count_range=count_range,
            project_config=project_config,
            system_prompt=system_prompt,
        )

        temp = model_config.get("temperature", ai_settings.temperature) if model_config else ai_settings.temperature
        max_t = model_config.get("max_tokens", ai_settings.max_tokens) if model_config else ai_settings.max_tokens
        max_t = max(max_t, 8192)  # 批量生成接口用例(多接口x4种类型)输出较长,4096容易截断JSON导致解析失败

        response = await llm.generate(messages=messages, temperature=temp, max_tokens=max_t)
        return self.parse_api_response(response.content)

    @staticmethod
    def _extract_interface_section_context(doc_text: str, method: str, path: str, name: str = "") -> str:
        """
        从整篇大文档中精准截取该接口所属的局部章节内容，
        避免把数十万字的大文档全量塞进单接口的参数抽取 Prompt，提升数十倍速度并杜绝 Token 超限。
        特别设计智能边界识别：
        1. 绝不在接口内部的子标题（如 '#### 请求参数'、'#### 响应体'）处误截断；
        2. 严格以'下一个接口标题'或'同级/更高级结构标题'作为结束边界；
        3. 宽松的安全上限（最高 15,000 字符），杜绝超长 Schema/复杂表格在中间腰斩；
        4. 若无法定位局部片段，保底回退返回完整 doc_text，确保 100% 不丢失信息。
        """
        if not doc_text or len(doc_text) <= 5000:
            return doc_text

        # 1. 归一化文档与路径中的常见 Markdown 转义符号（如 \{id\}、\-、\_ 等）
        norm_text = (
            doc_text.replace(r"\{", "{")
            .replace(r"\}", "}")
            .replace(r"\-", "-")
            .replace(r"\_", "_")
            .replace(r"\.", ".")
            .replace(r"\[", "[")
            .replace(r"\]", "]")
        )
        clean_p = (
            path.strip()
            .replace(r"\{", "{")
            .replace(r"\}", "}")
            .replace(r"\-", "-")
            .replace(r"\_", "_")
            .replace(r"\.", ".")
        )
        clean_m = method.strip().upper()

        # 2. 策略一：尝试按 method + path 精确匹配标题行
        pattern = rf"(?m)^#{{1,6}}\s*(?:.*?[\s:：]*)?{re.escape(clean_m)}\s+{re.escape(clean_p)}"
        m = re.search(pattern, norm_text, re.IGNORECASE)

        # 3. 策略二：尝试通配路径参数（如 /creator/{id} 匹配 /creator/([^/\s]+)）
        if not m and "{" in clean_p:
            wildcard_p = re.sub(r"\{[^}]+\}", "\x00", clean_p)
            wildcard_p = re.escape(wildcard_p).replace("\x00", r"[^/\s]+")
            pattern = rf"(?m)^#{{1,6}}\s*(?:.*?[\s:：]*)?{re.escape(clean_m)}\s+{wildcard_p}"
            m = re.search(pattern, norm_text, re.IGNORECASE)

        # 4. 策略三：尝试按接口名称匹配标题行
        if not m and name:
            clean_name = name.strip().replace(r"\-", "-").replace(r"\_", "_")
            pattern = rf"(?m)^#{{1,6}}\s*(?:.*?)?{re.escape(clean_name)}"
            m = re.search(pattern, norm_text, re.IGNORECASE)

        # 5. 策略四：尝试在正文中定位 path 或末尾子路径
        if not m:
            idx = norm_text.find(clean_p)
            if idx == -1:
                parts = [p for p in clean_p.split("/") if p]
                if len(parts) >= 2:
                    sub_p = "/" + "/".join(parts[-2:])
                    idx = norm_text.find(sub_p)
            if idx != -1:
                # 寻找 idx 上方最近的标题作为起始
                prev_text = norm_text[:idx]
                prev_headings = list(re.finditer(r"(?m)^#{1,6}(?:\s+|(?=[^\s#]))", prev_text))
                start_idx = prev_headings[-1].start() if prev_headings else max(0, idx - 500)
                # 寻找下方下一个接口标题或大标题
                next_part = norm_text[idx:]
                next_cand = re.search(
                    r"(?m)^(?:#{1,6}\s*(?:.*?[\s:：]*)?(?:GET|POST|PUT|DELETE|PATCH)\b|#{1,2}(?:\s+|(?=[^\s#])))",
                    next_part[20:],
                    re.IGNORECASE,
                )
                end_idx = idx + 20 + next_cand.start() if next_cand else min(len(norm_text), idx + 15000)
                return norm_text[start_idx:end_idx]

            # 【终极保底安全机制】：如果上述所有策略均未命中局部片段，直接回退返回原始完整文档
            return doc_text

        # 命中标题后，智能寻找该接口真正的结束边界：
        # 避免在接口内部的子标题（如 #### 请求参数、#### 响应体、#### 错误码）处误截断！
        start_pos = m.start()
        heading_line = m.group(0).strip()
        match_hashes = len(re.match(r"^#+", heading_line).group(0))

        rest = norm_text[m.end():]
        next_match = None
        for cand in re.finditer(r"(?m)^(#{1,6})\s*(.*)$", rest):
            lvl = len(cand.group(1))
            title = cand.group(2).strip()
            # A. 遇到下一个明确声明 HTTP 方法的接口标题，必是下一个接口
            if re.search(r"\b(GET|POST|PUT|DELETE|PATCH|OPTIONS|HEAD)\b", title, re.IGNORECASE):
                next_match = cand
                break
            # B. 遇到同级或更高级标题（即 # 数量小于或等于当前标题）
            if lvl <= match_hashes:
                # 排除接口内部常见子章节标题（如“#### 请求参数”、“### 响应数据”等）
                is_sub = re.search(
                    r"^(?:请求|入参|响应|出参|参数|返回|示例|Header|Headers|Query|Body|Response|Responses|Request|Path|数据模型|Schema)",
                    title,
                    re.IGNORECASE,
                )
                if not is_sub:
                    next_match = cand
                    break

        if next_match:
            end_pos = m.end() + next_match.start()
        else:
            # 安全上限放宽到 15,000 字符，即使有超长复杂 JSON Schema 表格也不会被腰斩
            end_pos = min(len(norm_text), start_pos + 15000)

        # 从接口标题起始点截取到结束边界，避免混入上一接口末尾内容
        return norm_text[start_pos:end_pos].strip()

    async def extract_single_interface_details_via_ai(
        self,
        doc_text: str,
        method: str,
        path: str,
        name: str,
        model_id: str | None = None,
    ) -> dict[str, Any]:
        """
        根据接口名称、方法和路径，从文档文本中抽取出单个接口的详细参数和 Schema。
        针对长文档会自动提取该接口专属的局部小节（避免全量文档导致的输入膨胀与延迟）。
        """
        llm, model_config = await self._get_llm(model_id)
        # 加载 api_extract_spec 提示词模板
        system_prompt = await self._get_prompt_by_type_or_default(
            "api_extract_spec", "dummy_default_prompt", None
        )

        scoped_text = self._extract_interface_section_context(doc_text, method, path, name)

        user_msg = (
            f"目标接口方法：{method.upper()}\n"
            f"目标接口路径：{path}\n"
            f"目标接口中文名：{name}\n\n"
            "下面是该接口相关的文档段落。请严格提取与该目标接口相关的规范（请求头、参数列表、请求体Schema、响应示例等）：\n\n"
            f"{scoped_text}"
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_msg},
        ]
        temp = 0.1
        max_t = model_config.get("max_tokens", ai_settings.max_tokens) if model_config else ai_settings.max_tokens
        
        response = await llm.generate(messages=messages, temperature=temp, max_tokens=max_t)
        text = response.content.strip()
        fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
        if fence_match:
            text = fence_match.group(1).strip()
            
        try:
            result = json.loads(text)
        except json.JSONDecodeError:
            logger.warning("AI接口规范抽取结果不是合法JSON,原始内容: %s", text[:500])
            return {}
            
        if not isinstance(result, dict) or result.get("_extract_error"):
            return {}
            
        # 转换为标准 ParsedInterface 需要的格式
        parameters = []
        # headers
        for h in result.get("headers", []) or []:
            if isinstance(h, dict) and h.get("name"):
                parameters.append({
                    "name": h.get("name"),
                    "in": "header",
                    "required": bool(h.get("required", False)),
                    "type": h.get("type") or "string"
                })
        # query_parameters
        for q in result.get("query_parameters", []) or []:
            if isinstance(q, dict) and q.get("name"):
                parameters.append({
                    "name": q.get("name"),
                    "in": "query",
                    "required": bool(q.get("required", False)),
                    "type": q.get("type") or "string"
                })
        # path_parameters
        for p in result.get("path_parameters", []) or []:
            if isinstance(p, dict) and p.get("name"):
                parameters.append({
                    "name": p.get("name"),
                    "in": "path",
                    "required": bool(p.get("required", False)),
                    "type": p.get("type") or "string"
                })
                
        req_body = result.get("request_body", {}) or {}
        req_schema = req_body.get("schema", {}) or {}
        
        req_body_required = []
        req_body_props = {}
        if isinstance(req_schema, dict):
            req_body_required = req_schema.get("required", []) or []
            req_body_props = req_schema.get("properties", {}) or {}
            
        declared_status = ["200"]
        return {
            "parameters": parameters,
            "request_body_required_fields": req_body_required,
            "request_body_properties": req_body_props,
            "declared_status_codes": declared_status
        }

    def _build_api_messages(
        self,
        interfaces: list[dict[str, Any]],
        case_type_filter: list[str],
        count_range: dict[str, Any] | None,
        project_config: dict[str, Any] | None,
        system_prompt: str = "",
    ) -> list[dict[str, str]]:
        """组装接口自动化用例生成的 prompt,注入项目生成配置(错误码/成功码/响应壳等)"""
        resolved_prompt = system_prompt or API_SYSTEM_PROMPT

        context_parts = [f"## 待生成用例的接口列表\n{json.dumps(interfaces, ensure_ascii=False, indent=2)}"]
        context_parts.append(f"## 用例类型要求\n{', '.join(case_type_filter)}")
        if count_range:
            context_parts.append(f"## 各类型数量上下限\n{json.dumps(count_range, ensure_ascii=False)}")
        if project_config:
            context_parts.append(
                "## 项目生成配置(务必遵循,不要凭空猜测业务成功码/错误码/响应结构)\n"
                f"{json.dumps(project_config, ensure_ascii=False, indent=2)}"
            )

        return [
            {"role": "system", "content": resolved_prompt},
            {"role": "user", "content": "\n\n---\n\n".join(context_parts)},
        ]

    def parse_api_response(self, content: str) -> list[dict[str, Any]]:
        """
        解析接口自动化用例生成结果,提取 {interface_name, title, method, url, request, assertions, extractors, case_type}

        老提示词(api_generate_single,迁移自api-test的generate_single.md)把 api_name/api_method/api_path
        放在JSON顶层,每条case本身不带这三个字段——这里用顶层值兜底,新提示词(api_generate_single_positive)
        直接在每条case里给对,顶层兜底不生效也无副作用。
        """
        text = content.strip()
        # 去除常见的 markdown 代码块包裹
        fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
        if fence_match:
            text = fence_match.group(1).strip()

        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            logger.warning("接口用例生成结果不是合法JSON,原始内容: %s", text[:500])
            return []

        top_level = data if isinstance(data, dict) else {}
        cases = data if isinstance(data, list) else data.get("cases", [])
        result = []
        for item in cases:
            if not isinstance(item, dict):
                continue
            result.append({
                "interface_name": item.get("interface_name") or top_level.get("api_name") or item.get("name", ""),
                "title": item.get("name") or item.get("title", ""),
                "description": item.get("description", ""),
                "method": item.get("method") or top_level.get("api_method"),
                "url": item.get("url") or item.get("path") or top_level.get("api_path"),
                "request": self._normalize_api_request(item.get("request", {})),
                "assertions": self._normalize_api_assertions(item.get("assertions", [])),
                "extractors": item.get("extractors") or item.get("extracts", []),
                # 生产默认模板(api_generate_single)用的key是"type"不是"case_type",两个key都兜底读一下,
                # 避免因提示词换版导致key不一致时静默全部落回positive
                "case_type": item.get("case_type") or item.get("type") or "positive",
            })
        return result

    @staticmethod
    def _normalize_api_request(request: dict[str, Any]) -> dict[str, Any]:
        """
        老提示词让AI把查询参数放进 request.query_params,但采纳接口(ai_api_generate.py)
        和执行引擎统一读 request.params——这里归一化,不覆盖已有 params。
        """
        if not isinstance(request, dict):
            return request
        query_params = request.get("query_params")
        if query_params and not request.get("params"):
            request = {**request, "params": query_params}
        return request

    @staticmethod
    def _normalize_api_assertions(assertions: list) -> list:
        """
        老提示词的断言 type 值写的是 "json_path"(下划线),但执行引擎 runners.py
        _run_assertions() 只认 "jsonpath"(无下划线)或以 $. 开头的字符串,两者都不匹配
        会导致断言必定判失败——这里把该值归一化成执行引擎认的拼法。
        """
        if not isinstance(assertions, list):
            return assertions
        normalized = []
        for a in assertions:
            if isinstance(a, dict) and str(a.get("type", "")).lower() == "json_path":
                a = {**a, "type": "jsonpath"}
            if isinstance(a, dict) and str(a.get("assertion_type", "")).lower() == "json_path":
                a = {**a, "assertion_type": "jsonpath"}
            normalized.append(a)
        return normalized

    async def extract_project_common_rules(
        self,
        doc_text: str,
        model_id: str | None = None,
        prompt_id: str | None = None,
    ) -> dict[str, Any]:
        """
        从项目公共规范文档(README等)AI解析出结构化公共规范,供"接口测试配置"页Tab4预填表单。
        移植自 api-test 的 extract_common_rules 能力。**结果只用于预填,不直接落库**,
        必须经人工审核后点"保存并确认"才写入 project_generation_configs 表。
        """
        llm, model_config = await self._get_llm(model_id)
        system_prompt = await self._get_prompt_by_type_or_default(
            "api_extract_common_rules", EXTRACT_COMMON_RULES_PROMPT, prompt_id
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": "下面是该项目的公共规范文档：\n\n" + doc_text},
        ]
        temp = 0.1  # 抽取类任务用低温度,减少臆造
        max_t = model_config.get("max_tokens", ai_settings.max_tokens) if model_config else ai_settings.max_tokens

        response = await llm.generate(messages=messages, temperature=temp, max_tokens=max_t)
        text = response.content.strip()
        fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
        if fence_match:
            text = fence_match.group(1).strip()
        try:
            result = json.loads(text)
        except json.JSONDecodeError:
            logger.warning("项目公共规范解析结果不是合法JSON,原始内容: %s", text[:500])
            return {"_extract_error": "AI 返回了非法JSON,请人工填写或重试"}
        return result if isinstance(result, dict) else {"_extract_error": "AI 返回了非对象结构"}

    async def extract_interface_list_via_ai(
        self,
        doc_text: str,
        model_id: str | None = None,
        prompt_id: str | None = None,
        prompt_override: str | None = None,
    ) -> list[dict[str, Any]]:
        """
        规则解析(document_parser.py 的正则/结构化解析)失败时的 AI 兜底,
        把整份文档丢给AI识别出所有接口,输出结构对齐 ParsedInterface。
        调用方(api_documents.py 的 /parse-with-ai 端点)负责把结果存进 ApiDocument.parsed_interfaces。

        prompt_override: 用户在弹窗里临时编辑过的提示词,优先级高于prompt_id和系统默认模板,
        仅本次调用生效,不落库覆盖模板本身。
        """
        llm, model_config = await self._get_llm(model_id)
        if prompt_override:
            system_prompt = prompt_override
        else:
            system_prompt = await self._get_prompt_by_type_or_default(
                "api_ai_parse_interface_list", AI_PARSE_INTERFACE_LIST_PROMPT, prompt_id
            )
        temp = 0.1  # 抽取类任务用低温度,减少臆造
        max_t = model_config.get("max_tokens", ai_settings.max_tokens) if model_config else ai_settings.max_tokens

        # 对超长文本采用智能分片机制，彻底规避模型 max_tokens 输出截断和单次超长请求超时
        chunks = self._chunk_doc_text(doc_text, max_chunk_size=15000)
        if len(chunks) > 1:
            logger.info("文档内容较长(%d字符)，自动切分为 %d 个分片进行并行AI解析", len(doc_text), len(chunks))

        # 控制并发为 2，避免突发高负载压垮模型服务
        sem = asyncio.Semaphore(2)

        async def _parse_chunk_with_sem(chunk_text: str) -> list[dict]:
            async with sem:
                return await self._parse_single_interface_chunk(llm, system_prompt, chunk_text, temp, max_t)

        tasks = [_parse_chunk_with_sem(c) for c in chunks]
        results_per_chunk = await asyncio.gather(*tasks)

        all_interfaces = []
        seen = set()
        for chunk_items in results_per_chunk:
            for item in chunk_items:
                key = (str(item.get("method", "")).upper(), str(item.get("path", "")).strip())
                if key[1] and key not in seen:
                    seen.add(key)
                    all_interfaces.append(item)

        return all_interfaces

    @staticmethod
    def _chunk_doc_text(text: str, max_chunk_size: int = 15000) -> list[str]:
        """
        按 Markdown 结构 (如一级/二级/三级标题或双换行) 将超长文档切分成适度大小的分片，
        保证每个分片包含数十个接口，使 AI 的输出 Token 保持在 2000 左右，绝不触发截断。
        """
        if len(text) <= max_chunk_size:
            return [text]

        chunks = []
        lines = text.splitlines(keepends=True)
        current_chunk = []
        current_len = 0

        for line in lines:
            line_len = len(line)
            is_heading = line.startswith('# ') or line.startswith('## ') or line.startswith('### ')
            if current_len >= max_chunk_size and is_heading:
                chunks.append(''.join(current_chunk))
                current_chunk = [line]
                current_len = line_len
            elif current_len + line_len > max_chunk_size * 1.5:
                chunks.append(''.join(current_chunk))
                current_chunk = [line]
                current_len = line_len
            else:
                current_chunk.append(line)
                current_len += line_len

        if current_chunk:
            chunks.append(''.join(current_chunk))

        return chunks

    async def _parse_single_interface_chunk(
        self, llm: Any, system_prompt: str, chunk_text: str, temp: float, max_t: int
    ) -> list[dict]:
        """调用大模型单片抽取接口列表并解析"""
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": chunk_text},
        ]
        try:
            response = await llm.generate(messages=messages, temperature=temp, max_tokens=max_t)
            text = response.content.strip()

            # 1. 过滤思考模型的前置思考过程 <think>...</think>
            text = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.IGNORECASE).strip()

            # 2. 提取 markdown 代码块 (兼容未闭合围栏)
            fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
            if fence_match:
                text = fence_match.group(1).strip()
            else:
                open_fence = re.search(r"```(?:json)?\s*([\s\S]*)", text)
                if open_fence:
                    text = open_fence.group(1).strip()

            # 3. 截取从第一个 [ 开始的内容
            first_bracket = text.find("[")
            if first_bracket != -1:
                text = text[first_bracket:]

            # 4. 解析 JSON 并自动修复因 max_tokens 截断的数组
            result = None
            try:
                result = json.loads(text)
            except json.JSONDecodeError:
                last_brace = text.rfind("}")
                if last_brace != -1:
                    candidate = text[: last_brace + 1].rstrip().rstrip(",") + "\n]"
                    try:
                        result = json.loads(candidate)
                        logger.info("AI分片接口列表被截断, 成功自动修复截断并提取部分接口")
                    except json.JSONDecodeError:
                        pass

            if not result or not isinstance(result, list):
                logger.warning("AI分片接口列表解析结果不是合法JSON,原始内容: %s", text[:300])
                return []

            cleaned = []
            for item in result:
                if isinstance(item, dict) and item.get("method") and item.get("path"):
                    raw_path = str(item["path"]).strip()
                    item["path"] = re.sub(r"\\([_.\-])", r"\1", raw_path)
                    raw_name = str(item.get("name", "")).strip()
                    item["name"] = re.sub(r"\\([_.\-])", r"\1", raw_name) if raw_name else item["path"]
                    cleaned.append(item)
            return cleaned
        except Exception as exc:
            logger.warning("AI解析分片异常: %s", exc)
            return []

    async def stream_generate_test_case(
        self,
        requirement_text: str,
        context_docs: list[str] | None = None,
        project_id: str | None = None,
        model_id: str | None = None,
        prompt_id: str | None = None,
    ):
        """流式生成测试用例内容"""
        llm, model_config = await self._get_llm(model_id)
        system_prompt = await self._get_prompt(prompt_id)
        
        context_used = context_docs or []
        if self._retriever and not context_docs and project_id:
            retrieval_results = await self._retriever.retrieve(
                query=requirement_text,
                project_id=project_id,
            )
            context_used = [r.content for r in retrieval_results]
        
        messages = self._build_messages(requirement_text, context_used, system_prompt)
        
        # Determine temperature and max_tokens
        temp = model_config.get("temperature", ai_settings.temperature) if model_config else ai_settings.temperature
        max_t = model_config.get("max_tokens", ai_settings.max_tokens) if model_config else ai_settings.max_tokens
        
        async for chunk in llm.stream_generate(
            messages=messages,
            temperature=temp,
            max_tokens=max_t,
        ):
            yield chunk

    def _build_messages(
        self,
        requirement_text: str,
        context_docs: list[str],
        system_prompt: str = SYSTEM_PROMPT,
    ) -> list[dict[str, str]]:
        """构建消息列表，支持提示词模板变量替换"""
        # 对 system_prompt 进行变量替换
        resolved_prompt = system_prompt.replace("{{requirement_text}}", requirement_text)
        resolved_prompt = resolved_prompt.replace("{{document_content}}", requirement_text)
        if context_docs:
            context_text = "\n\n---\n\n".join(context_docs)
            resolved_prompt = resolved_prompt.replace("{{test_cases}}", context_text)
        
        messages = [
            {"role": "system", "content": resolved_prompt},
        ]
        
        # 添加上下文
        if context_docs:
            context_text = "\n\n---\n\n".join(context_docs)
            messages.append({
                "role": "user",
                "content": f"## 参考文档\n\n{context_text}",
            })
            messages.append({
                "role": "assistant",
                "content": "我已阅读参考文档，请告诉我需要生成什么测试用例。",
            })
        
        # 添加用户需求
        messages.append({
            "role": "user",
            "content": f"请根据以下需求生成测试用例：\n\n{requirement_text}",
        })
        
        return messages
    
    def parse_response(self, content: str) -> list[dict[str, Any]]:
        """解析 AI 响应（支持 Markdown 表格和 JSON）"""
        # 优先尝试解析 Markdown 表格
        cases = self._parse_markdown_table(content)
        if cases:
            return cases
            
        # 降级尝试解析 JSON (兼容旧格式)
        json_data = self._parse_json(content)
        if json_data.get("steps"):
            return [json_data] # Wrap single case in list
            
        return []

    def _parse_markdown_table(self, content: str) -> list[dict[str, Any]]:
        """解析 Markdown 表格为用例列表"""
        cases = []
        lines = content.split('\n')
        
        # 查找表格头 - 即使 AI 写了一些废话也能找到
        header_index = -1
        for i, line in enumerate(lines):
            line_strip = line.strip()
            if not line_strip.startswith("|"): continue
            
            line_clean = line_strip.replace(" ", "")
            # 头行特征：包含 ID、名称、步骤、预期 等关键词
            keywords = ["ID", "名称", "标题", "案例", "步骤", "预期", "结果", "优先级"]
            match_count = sum(1 for kw in keywords if kw in line_clean)
            
            # 如果一行里命中了 3 个以上关键词，且有多个管道符，那它就是表头
            if match_count >= 3 and line_strip.count("|") >= 5:
                header_index = i
                break
        
        if header_index == -1:
            return []
            
        # 解析每一行
        for line in lines[header_index+1:]:
            line = line.strip()
            if not line or not line.startswith('|'):
                continue
            
            # 跳过分隔行
            if '---' in line:
                continue
                
            # 提取列
            cols = [col.strip() for col in line.split('|')]
            # 过滤掉首尾可能的空元素 (由 | 开头和结尾产生的)
            if cols[0] == "": cols.pop(0)
            if cols and cols[-1] == "": cols.pop()
            
            if len(cols) < 7: # 至少要有: ID, 模块, 名称, 前置, 步骤, 预期, 优先级
                continue
            
            # 映射列 (根据实际列数动态适配)
            # 标准顺序: | 用例ID | 模块 | 用例名称 | 前置条件 | 测试步骤 | 预期结果 | 优先级 | [用例类型] |
            try:
                # 至少确保有这几个基本字段，索引根据观察到的 qwen 输出进行调整
                # 某些情况下 AI 可能会漏掉某一列，这里做简单的偏移容错
                title_idx = 2
                module_idx = 1
                pre_idx = 3
                steps_idx = 4
                exp_idx = 5
                prio_idx = 6
                type_idx = 7 if len(cols) > 7 else -1

                case = {
                    "title": cols[title_idx] if len(cols) > title_idx else "未命名",
                    "description": "",
                    "module": cols[module_idx] if len(cols) > module_idx else "",
                    "precondition": cols[pre_idx] if len(cols) > pre_idx else "",
                    "steps": cols[steps_idx].replace("<br>", "\n").replace("<br/>", "\n") if len(cols) > steps_idx else "",
                    "expected": cols[exp_idx].replace("<br>", "\n").replace("<br/>", "\n") if len(cols) > exp_idx else "",
                    "priority": cols[prio_idx] if len(cols) > prio_idx else "P1",
                    "case_type": cols[type_idx] if type_idx != -1 and len(cols) > type_idx else "功能测试",
                    "step_structured": []
                }
                cases.append(case)
            except Exception as e:
                logger.warning(f"Error parsing table row: {line}, error: {str(e)}")
                continue
            
        return cases

    async def review_test_cases(
        self,
        cases_content: str,
        document_content: str | None = None,
        model_id: str | None = None,
        prompt_template_id: str | None = None,
    ) -> dict[str, Any]:
        """评审测试用例"""
        llm, _ = await self._get_llm(model_id)
        
        # 获取 Prompt
        system_prompt = """你是一个资深的测试专家，请根据需求文档对测试用例进行严格的评审。
请分析用例的完整性、正确性、覆盖率和规范性。

## 输入信息
- 需求文档内容
- 测试用例列表

## 输出格式
请返回 JSON 格式结果：
{
  "score": 85, // 总体评分 (0-100)
  "summary": "评审总结...",
  "items": [
    {
      "category": "pass" | "warning" | "error" | "suggestion",
      "title": "用例标题或ID",
      "description": "详细评审意见"
    }
  ]
}
"""
        # 如果指定了模板，尝试加载
        if prompt_template_id:
            custom_prompt = await self._get_prompt(prompt_template_id)
            if custom_prompt:
                # 检查自定义模板是否包含 JSON 指令，如果不包含则附加
                if "JSON" not in custom_prompt.upper() and "{ \"score\"" not in custom_prompt:
                    system_prompt = custom_prompt + "\n\n" + (
                        "## IMPORTANT: Output Format Requirement\n"
                        "You MUST return the review results in the following JSON format ONLY:\n"
                        "{\n"
                        "  \"score\": 85, // Overall score (0-100)\n"
                        "  \"summary\": \"Overall review summary...\",\n"
                        "  \"items\": [\n"
                        "    {\n"
                        "      \"category\": \"pass\" | \"warning\" | \"error\" | \"suggestion\",\n"
                        "      \"title\": \"Case title or ID\",\n"
                        "      \"description\": \"Detailed review comment\"\n"
                        "    }\n"
                        "  ]\n"
                        "}"
                    )
                else:
                    system_prompt = custom_prompt

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"需求文档：\n{document_content or '无'}\n\n测试用例：\n{cases_content}"}
        ]

        logger.info(f"Reviewing cases with LLM (model_id: {model_id})")
        
        try:
            response = await llm.generate(
                messages=messages,
                temperature=0.2, # 评审需要严谨
                max_tokens=2000,
            )
            
            content = response.content
            # 使用更健壮的 JSON 解析
            result = self._parse_json(content)
            
            # 如果解析结果缺少必要字段，记录日志以供回溯
            if not result or (not result.get("summary") and not result.get("explanation")):
                logger.warning(f"LLM response parsing yielded empty or incomplete result. Keys: {list(result.keys()) if result else 'None'}")
                # 记录原始生成的回复以便后续排查
                debug_dir = os.path.join(os.getcwd(), "logs/ai_debug")
                os.makedirs(debug_dir, exist_ok=True)
                debug_file = os.path.join(debug_dir, f"review_raw_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt")
                with open(debug_file, "w", encoding="utf-8") as f:
                    f.write(f"MODEL: {model_id}\nPROMPT_ID: {prompt_template_id}\n")
                    f.write("--- RAW RESPONSE START ---\n")
                    f.write(content)
                    f.write("\n--- RAW RESPONSE END ---\n")
                logger.info(f"Raw AI response saved to {debug_file} for debugging.")
                
            return result
        except Exception as e:
            logger.error(f"Review failed: {e}")
            return {
                "score": 0,
                "summary": f"评审过程发生错误: {e}",
                "items": []
            }

    def _parse_json(self, content: str) -> dict[str, Any]:
        """解析 LLM 输出的 JSON，增强鲁棒性"""
        if not content:
            return {}

        # 1. 尝试直接解析
        try:
            return json.loads(content.strip())
        except json.JSONDecodeError:
            pass
        
        # 2. 尝试提取 Markdown 代码块
        # 匹配 ```json ... ``` 或 ``` ... ```
        json_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", content)
        if json_match:
            try:
                # 递归处理提取出的内容（可能还有多余字符）
                return json.loads(json_match.group(1).strip())
            except json.JSONDecodeError:
                # 如果代码块内还有杂质，尝试进一步清洗
                inner_content = json_match.group(1).strip()
                brace_match = re.search(r"\{[\s\S]*\}", inner_content)
                if brace_match:
                    try:
                        return json.loads(brace_match.group(0))
                    except json.JSONDecodeError:
                        pass
        
        # 3. 尝试提取第一个 { 和最后一个 } 之间的内容
        brace_match = re.search(r"\{[\s\S]*\}", content)
        if brace_match:
            try:
                # 尝试修复一些常见的 JSON 错误，如单引号或尾部逗号（可选）
                json_str = brace_match.group(0)
                # 简单处理常见的尾部逗号问题
                json_str = re.sub(r',\s*\}', '}', json_str)
                json_str = re.sub(r',\s*\]', ']', json_str)
                return json.loads(json_str)
            except json.JSONDecodeError:
                pass
        
        # 4. 如果还是失败，且内容看起来像是由多个 JSON 对象组成的（某些 LLM 的错误），尝试获取第一个
        try:
            # 这种方法比较暴力，谨慎使用
            decoder = json.JSONDecoder()
            pos = content.find('{')
            if pos != -1:
                obj, _ = decoder.raw_decode(content[pos:])
                return obj
        except Exception:
            pass

        logger.error(f"Failed to parse any JSON from AI response: {content[:100]}...")
        return {}
    
    def validate_steps(self, steps: list[dict]) -> list[str]:
        """
        验证步骤格式
        
        Returns:
            list[str]: 错误信息列表
        """
        errors = []
        
        for i, step in enumerate(steps):
            step_type = step.get("type")
            config = step.get("config", {})
            
            if not step_type:
                errors.append(f"步骤 {i+1}: 缺少 type 字段")
                continue
            
            if step_type == "http":
                if not config.get("url"):
                    errors.append(f"步骤 {i+1} (http): 缺少 url")
                if not config.get("method"):
                    errors.append(f"步骤 {i+1} (http): 缺少 method")
            
            elif step_type == "mqtt_publish":
                if not config.get("topic"):
                    errors.append(f"步骤 {i+1} (mqtt_publish): 缺少 topic")
            
            elif step_type == "mqtt_wait":
                if not config.get("topic"):
                    errors.append(f"步骤 {i+1} (mqtt_wait): 缺少 topic")
        
        return errors


# ============== 便捷函数 ==============

async def generate_test_case(
    requirement_text: str,
    context_docs: list[str] | None = None,
) -> GeneratedTestCase:
    """
    生成测试用例的便捷函数
    
    Example:
        ```python
        result = await generate_test_case(
            "测试智能灯泡的开关控制功能"
        )
        print(json.dumps(result.steps, indent=2, ensure_ascii=False))
        ```
    """
    generator = TestCaseGenerator()
    return await generator.generate_test_case(
        requirement_text=requirement_text,
        context_docs=context_docs,
    )
