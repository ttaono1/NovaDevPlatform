"""
测试步骤 Schema（多态验证核心）

================================================================================
【设计说明】多态 Schema 验证实现
================================================================================

问题：如何在 Pydantic 中实现 TestStep 的多态验证？
例如：如果 type 是 MQTT，则 topic 必填；如果 type 是 HTTP，则 url 必填。

方案：采用 **Discriminated Union** 设计

1. 为每种 step_type 定义独立的 Config Schema（如 HttpStepConfig, MqttPublishStepConfig）
2. 使用 Pydantic 的 `Annotated[Union[...], Field(discriminator='type')]` 实现多态
3. 在 StepCreate 中使用 model_validator 进行复杂验证

优点：
- 类型安全：IDE 和类型检查器可以识别不同类型的配置
- 验证严格：每种类型有独立的必填字段验证
- 易于扩展：新增步骤类型只需添加新的 Config Schema

================================================================================
"""

from typing import Annotated, Any, Literal, Union
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from app.models.test_step import StepType
from app.schemas.base import BaseSchema, IDMixin, TimestampMixin


# ============== 字段值别名归一化 ==============
# 资产表单/AI 生成路径里的历史别名,统一收敛到 Schema 的 Literal 白名单
_EXTRACTOR_TYPE_ALIASES = {"json_path": "jsonpath", "xml_path": "xpath"}
_BODY_TYPE_ALIASES = {"raw": "text"}


# ============== Step Config Schemas (多态配置) ==============

class HttpStepConfig(BaseSchema):
    """
    HTTP 步骤配置
    
    必填字段：method, url
    """
    type: Literal["http"] = "http"
    method: str = Field(..., pattern=r"^(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)$", description="HTTP 方法")
    url: str = Field(..., min_length=1, description="请求 URL（支持变量插值）")
    headers: dict[str, str] | None = Field(None, description="请求头")
    params: dict[str, Any] | None = Field(None, description="查询参数")
    body: Any | None = Field(None, description="请求体（JSON/Form/Text）")
    body_type: Literal["json", "form", "text", "none", "multipart"] = Field(default="json", description="请求体类型")
    body_files: list[dict[str, Any]] | None = Field(None, description="multipart 文件字段（[{field_name, file_id}]）")
    timeout: int = Field(default=30, ge=1, le=300, description="请求超时（秒）")
    follow_redirects: bool = Field(default=True, description="是否跟随重定向")
    verify_ssl: bool = Field(default=True, description="是否验证 SSL 证书")
    is_stream: bool = Field(default=False, description="是否为流式响应(SSE/Stream)，压测时记录TTFB与出字速度")

    @field_validator("body_type", mode="before")
    @classmethod
    def _normalize_body_type(cls, v: Any) -> Any:
        """归一化 body_type 历史别名:raw→text(资产表单用 raw 表示裸文本)"""
        if isinstance(v, str):
            v = v.strip().lower()
            return _BODY_TYPE_ALIASES.get(v, v)
        return v


class MqttPublishStepConfig(BaseSchema):
    """
    MQTT 发布步骤配置
    
    必填字段：broker, topic
    """
    type: Literal["mqtt_publish"] = "mqtt_publish"
    broker: str = Field(..., min_length=1, description="MQTT Broker 地址")
    topic: str = Field(..., min_length=1, description="发布 Topic")
    payload: Any = Field(default=None, description="消息内容（支持 JSON/Text）")
    payload_type: Literal["json", "text", "binary"] = Field(default="json", description="消息类型")
    qos: Literal[0, 1, 2] = Field(default=1, description="QoS 级别")
    retain: bool = Field(default=False, description="是否保留消息")
    certificate_id: str | None = Field(None, description="证书 ID")
    client_id: str | None = Field(None, description="客户端 ID")
    username: str | None = Field(None, description="用户名")
    password: str | None = Field(None, description="密码")
    ca_cert_id: str | None = Field(None, description="CA 证书 ID")
    client_cert_id: str | None = Field(None, description="客户端证书 ID")
    client_key_id: str | None = Field(None, description="客户端私钥 ID")
    tls_insecure: bool | None = Field(None, description="是否忽略 TLS 验证")


class MqttSubscribeStepConfig(BaseSchema):
    """
    MQTT 订阅步骤配置
    
    必填字段：broker, topic
    """
    type: Literal["mqtt_subscribe"] = "mqtt_subscribe"
    broker: str = Field(..., min_length=1, description="MQTT Broker 地址")
    topic: str = Field(..., min_length=1, description="订阅 Topic（支持通配符）")
    qos: Literal[0, 1, 2] = Field(default=1, description="QoS 级别")
    certificate_id: str | None = Field(None, description="证书 ID")
    client_id: str | None = Field(None, description="客户端 ID")
    username: str | None = Field(None, description="用户名")
    password: str | None = Field(None, description="密码")
    ca_cert_id: str | None = Field(None, description="CA 证书 ID")
    client_cert_id: str | None = Field(None, description="客户端证书 ID")
    client_key_id: str | None = Field(None, description="客户端私钥 ID")
    tls_insecure: bool | None = Field(None, description="是否忽略 TLS 验证")


class MqttWaitStepConfig(BaseSchema):
    """
    MQTT 等待消息步骤配置
    
    必填字段：topic, timeout_seconds
    """
    type: Literal["mqtt_wait"] = "mqtt_wait"
    topic: str = Field(..., min_length=1, description="等待的 Topic")
    match_condition: dict | None = Field(None, description="匹配条件（JSONPath 表达式）")
    timeout_seconds: int = Field(default=30, ge=1, le=300, description="等待超时（秒）")
    expected_count: int = Field(default=1, ge=1, description="期望接收的消息数量")


class WaitStepConfig(BaseSchema):
    """
    通用等待步骤配置
    
    支持固定时间等待或条件等待
    """
    type: Literal["wait"] = "wait"
    wait_type: Literal["fixed", "condition"] = Field(default="fixed", description="等待类型")
    duration_seconds: int | None = Field(None, ge=0, le=300, description="固定等待时间（秒）")
    condition: str | None = Field(None, description="等待条件表达式")
    timeout_seconds: int = Field(default=30, ge=1, le=300, description="条件等待超时（秒）")
    
    @model_validator(mode="after")
    def validate_wait_config(self) -> "WaitStepConfig":
        if self.wait_type == "fixed" and self.duration_seconds is None:
            raise ValueError("固定等待类型必须指定 duration_seconds")
        if self.wait_type == "condition" and self.condition is None:
            raise ValueError("条件等待类型必须指定 condition")
        return self


class ScriptStepConfig(BaseSchema):
    """
    脚本执行步骤配置
    
    必填字段：code
    """
    type: Literal["script"] = "script"
    language: Literal["python", "javascript"] = Field(default="python", description="脚本语言")
    code: str = Field(..., min_length=1, description="脚本代码")
    timeout: int = Field(default=10, ge=1, le=60, description="执行超时（秒）")


class AssertionStepConfig(BaseSchema):
    """
    独立断言步骤配置
    """
    type: Literal["assertion"] = "assertion"
    assertions: list[dict] = Field(..., min_length=1, description="断言列表")


class UIActionStepConfig(BaseSchema):
    """
    UI 自动化操作步骤配置（Midscene.js 视觉驱动，见
    需求文档/UI自动化多端测试_实施方案.md 第 4/12 节）

    跟旧版（selector/element_id 传统定位方式，配套的 hybrid_engine.py 执行引擎
    已判定废弃并删除）不是同一套结构：核心是自然语言 instruction，action_hint
    只是给 AI 的动作类型提示，不是精确的选择器操作。

    支持: navigate, tap, input, scroll, swipe, wait, assert, assert_visual_precision, upload, auto

    upload 是真实 bug 修复后新增的类型：Midscene 官方 FAQ 明确说了"没法访问 Chrome 的
    原生元素，比如文件上传弹窗"——纯视觉方案天生碰不到操作系统级的原生文件选择弹窗，
    这不是我们代码没写对，是这类工具的通用限制。upload 走 Playwright 底层的
    filechooser 事件拦截（见 ui-worker/src/executor.ts），不依赖 AI 视觉点开原生弹窗，
    只用 AI 视觉定位"点哪个按钮触发上传"这一步。value 必须是 **Worker 所在机器**能读到
    的本地文件绝对路径，不是发起测试请求的浏览器/客户端机器（如果 Worker 跟你不在同一台
    机器，要先把文件放到 Worker 能访问的路径）。目前只支持 Web 平台。

    auto 是"复合动作"：tap/input 为了省 token 特意走 Midscene 的"即时动作"接口
    （aiTap/aiInput，跳过任务规划直接定位单个元素，见 ui-worker/README.md 关于
    Instant Action 的说明），一步只做一个精确动作。auto 反过来走 Midscene 真正的
    aiAction() 规划接口——instruction 可以描述一段包含多个子动作的目标（比如"向下
    滚动找到并点击提交按钮"），AI 自己拆解成多步执行，包括自动滚动查找当前不在
    视野内的元素，不需要手动把每一步都拆成单独的 tap/scroll 步骤。代价是比
    tap/input 多一次模型调用（规划），token 消耗更高，能不用 auto 就不用。
    """
    type: Literal["ui_action"] = "ui_action"
    instruction: str = Field(..., min_length=1, description="自然语言操作/断言指令")
    action_hint: Literal[
        "navigate", "tap", "input", "scroll", "swipe", "wait", "assert", "assert_visual_precision", "upload", "auto"
    ] = Field(..., description="动作类型提示，辅助 AI 定位/减少歧义，不是精确选择器")
    value: str | None = Field(
        None,
        description="输入值/URL/等待秒数/本地文件路径（action_hint=upload 时），支持 {{变量}} 插值"
    )
    design_frame_id: str | None = Field(
        None, description="action_hint=assert_visual_precision 时必填，绑定的设计稿画板 ID"
    )
    comparison_profile_id: str | None = Field(None, description="确定性比对用的容差规则，不填则用默认规则")
    model_id: str | None = Field(None, description="指定使用的 AI 模型配置，不填则用默认 UI 自动化模型")

    @model_validator(mode="after")
    def validate_ui_action(self) -> "UIActionStepConfig":
        if self.action_hint == "navigate" and not self.value:
            raise ValueError("navigate 操作必须在 value 里指定 URL")
        if self.action_hint == "assert_visual_precision" and not self.design_frame_id:
            raise ValueError("assert_visual_precision 必须指定 design_frame_id")
        if self.action_hint == "upload" and not self.value:
            raise ValueError("upload 操作必须在 value 里指定 Worker 机器上的本地文件绝对路径")
        return self


class AIExploreStepConfig(BaseSchema):
    """
    AI 探索性步骤配置
    
    给定一个目标，由 AI 自动寻找路径并执行
    """
    type: Literal["ai_explore"] = "ai_explore"
    goal: str = Field(..., description="探索目标，例如：'找到并购买最便宜的商品'")
    max_steps: int = Field(default=10, ge=1, le=20, description="最大尝试步数")
    timeout: int = Field(default=300, description="总超时时间（秒）")


class MqttPubSubStepConfig(BaseSchema):
    """
    MQTT 发布并等待回复 (Pub & Sub) 步骤配置
    
    必填字段：broker, pub_topic, sub_topic
    """
    type: Literal["mqtt_pub_sub"] = "mqtt_pub_sub"
    broker: str = Field(..., min_length=1, description="MQTT Broker 地址")
    pub_topic: str = Field(..., min_length=1, description="发布 Topic")
    pub_payload: Any = Field(default=None, description="消息内容（支持 JSON/Text）")
    pub_qos: Literal[0, 1, 2] = Field(default=1, description="发布 QoS 级别")
    pub_retain: bool = Field(default=False, description="是否保留消息")
    sub_topic: str = Field(..., min_length=1, description="等待/接收的 Topic")
    sub_qos: Literal[0, 1, 2] = Field(default=1, description="订阅 QoS 级别")
    timeout_seconds: int = Field(default=30, ge=1, le=300, description="等待超时（秒）")
    match_condition: dict | None = Field(None, description="匹配条件（JSONPath 表达式）")
    certificate_id: str | None = Field(None, description="证书 ID")
    client_id: str | None = Field(None, description="客户端 ID")
    username: str | None = Field(None, description="用户名")
    password: str | None = Field(None, description="密码")
    ca_cert_id: str | None = Field(None, description="CA 证书 ID")
    client_cert_id: str | None = Field(None, description="客户端证书 ID")
    client_key_id: str | None = Field(None, description="客户端私钥 ID")
    tls_insecure: bool | None = Field(None, description="是否忽略 TLS 验证")


# 使用 Discriminated Union 实现多态配置验证
StepConfigUnion = Annotated[
    Union[
        HttpStepConfig,
        MqttPublishStepConfig,
        MqttSubscribeStepConfig,
        MqttWaitStepConfig,
        MqttPubSubStepConfig,
        WaitStepConfig,
        ScriptStepConfig,
        AssertionStepConfig,
        UIActionStepConfig,
        AIExploreStepConfig,
    ],
    Field(discriminator="type"),
]


# ============== Extractor & Assertion Schemas ==============

class ExtractorConfig(BaseSchema):
    """变量提取器配置"""
    name: str = Field(..., min_length=1, max_length=50, description="变量名")
    source: Literal["body", "header", "status", "mqtt_payload", "mqtt_topic"] = Field(
        default="body", description="提取来源"
    )
    path: str = Field(..., min_length=1, description="提取路径（JSONPath/XPath/正则）")
    extractor_type: Literal["jsonpath", "xpath", "regex", "header"] = Field(
        default="jsonpath", description="提取器类型"
    )
    default: Any | None = Field(None, description="默认值")

    @field_validator("extractor_type", mode="before")
    @classmethod
    def _normalize_extractor_type(cls, v: Any) -> Any:
        """归一化提取器类型历史别名:json_path→jsonpath、xml_path→xpath(含大小写)"""
        if isinstance(v, str):
            v = v.strip().lower()
            return _EXTRACTOR_TYPE_ALIASES.get(v, v)
        return v


class AssertionConfig(BaseSchema):
    """断言配置"""
    assertion_type: Literal[
        "status_code", "jsonpath", "contains", "regex", "range", "script"
    ] = Field(..., description="断言类型")
    path: str | None = Field(None, description="断言路径（jsonpath 类型需要）")
    operator: Literal["eq", "ne", "gt", "lt", "gte", "lte", "contains", "not_contains", "regex", "exists", "not_exists", "is_null", "not_null"] = Field(
        default="eq", description="比较操作符"
    )
    expected: Any = Field(..., description="期望值")
    message: str | None = Field(None, description="失败消息")


# ============== TestStep Schemas ==============

class StepBase(BaseSchema):
    """测试步骤基础字段"""
    name: str = Field(..., min_length=1, max_length=200, description="步骤名称")
    description: str | None = Field(None, description="步骤描述")
    is_enabled: bool = Field(default=True, description="是否启用")
    timeout_seconds: int = Field(default=30, ge=1, le=300, description="超时时间（秒）")
    retry_count: int = Field(default=0, ge=0, le=5, description="失败重试次数")
    continue_on_failure: bool = Field(default=False, description="失败是否继续执行")
    is_run_once: bool = Field(default=False, description="是否仅执行一次")


class StepCreateBase(StepBase):
    """
    步骤创建通用字段（不含 scenario_id）

    拆出来独立于 StepCreate 是因为场景批量创建（TestScenarioCreate.steps，
    AI 生成场景一次性建场景+步骤时用）此时场景还没建出来，没有 scenario_id
    可填；而单独创建步骤（POST /test-steps）必须指定挂在哪个已存在的场景下。
    两处的多态校验规则完全一致，抽到这里避免重复一份验证逻辑。

    **多态验证核心**：
    - step_type: 步骤类型鉴别器
    - step_config: 根据 step_type 进行多态验证

    验证规则：
    - step_type=http → step_config 必须是 HttpStepConfig
    - step_type=mqtt_publish → step_config 必须是 MqttPublishStepConfig
    - 以此类推...
    """
    asset_id: UUID | None = Field(None, description="来源资产 ID")
    element_id: UUID | None = Field(None, description="关联的 UI 元素 ID")
    order_index: int = Field(default=0, description="执行顺序索引")
    step_type: StepType = Field(..., description="步骤类型")
    step_config: StepConfigUnion = Field(..., description="步骤配置（根据 step_type 多态验证）")
    extractors: list[ExtractorConfig] | None = Field(None, description="变量提取器列表")
    assertions: list[AssertionConfig] | None = Field(None, description="断言列表")
    pre_script: str | None = Field(None, description="前置脚本")
    post_script: str | None = Field(None, description="后置脚本")

    @model_validator(mode="after")
    def validate_step_type_config_match(self) -> "StepCreateBase":
        """验证 step_type 与 step_config.type 是否匹配"""
        expected_type = self.step_type.value
        actual_type = self.step_config.type

        if expected_type != actual_type:
            raise ValueError(
                f"step_type '{expected_type}' 与 step_config.type '{actual_type}' 不匹配"
            )
        return self


class StepCreate(StepCreateBase):
    """创建测试步骤（独立创建，需指定挂在哪个已存在的场景下）"""
    scenario_id: UUID = Field(..., description="所属场景 ID")


class StepUpdate(BaseSchema):
    """更新测试步骤"""
    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = None
    asset_id: UUID | None = None
    element_id: UUID | None = None
    order_index: int | None = None
    is_enabled: bool | None = None
    step_config: dict | None = Field(None, description="步骤配置")
    extractors: list[ExtractorConfig] | None = None
    assertions: list[AssertionConfig] | None = None
    pre_script: str | None = None
    post_script: str | None = None
    timeout_seconds: int | None = Field(None, ge=1, le=300)
    retry_count: int | None = Field(None, ge=0, le=5)
    continue_on_failure: bool | None = None
    is_run_once: bool | None = None


class StepRead(StepBase, IDMixin, TimestampMixin):
    """测试步骤读取"""
    scenario_id: UUID
    asset_id: UUID | None = None
    element_id: UUID | None = None
    order_index: int
    step_type: StepType
    step_config: dict
    extractors: list[dict] | None = None
    assertions: list[dict] | None = None
    pre_script: str | None = None
    post_script: str | None = None
    is_run_once: bool = False
