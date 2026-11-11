"""
测试场景 Schema (DDT 支持)
"""

from uuid import UUID

from pydantic import Field

from app.models.test_scenario import DataSourceType, ScenarioStatus
from app.schemas.base import BaseSchema, IDMixin, TimestampMixin, UserTrackingReadMixin
from app.schemas.test_step import StepCreateBase


class TestScenarioBase(BaseSchema):
    """测试场景基础字段"""
    name: str = Field(..., min_length=1, max_length=200, description="场景名称")
    description: str | None = Field(None, description="场景描述")
    timeout_seconds: int = Field(default=300, ge=1, le=3600, description="超时时间（秒）")
    retry_count: int = Field(default=0, ge=0, le=5, description="失败重试次数")
    continue_on_failure: bool = Field(default=True, description="失败是否继续执行")
    category: str = Field("api", description="场景类别: api/ui")
    # 空间: baseline/dev/test
    space: str = Field("baseline", description="空间: baseline/dev/test")
    # UI 自动化多端配置（category=ui 时生效），对应模型层同名字段（见
    # app/models/test_scenario.py）——当初加数据库列时漏了同步这几个 schema 类，
    # 导致 platform/device_requirement 一直存不进去、也读不出来，这里补上
    platform: str = Field("web", description="UI 场景执行平台: web/android/ios，仅 category=ui 时有意义")
    device_requirement: dict | None = Field(
        None, description="设备需求: 留空=自动分配任意空闲 Agent；也用于存放 debug_visible/"
                          "auto_grant_permissions/device_id(预选具体设备)等场景级执行选项"
    )
    app_launch_policy: dict | None = Field(
        None, description="移动端 App 初始化策略，一期(Web-only)不使用，为二期移动端接入预留"
    )


class TestScenarioCreate(TestScenarioBase):
    """创建测试场景"""
    project_id: UUID | None = Field(None, description="所属项目 ID (可选, 为空则为全局公共场景)")
    module_id: UUID | None = Field(None, description="所属模块树节点 ID")
    suite_id: UUID | None = Field(None, description="所属测试集合 ID (可选)")
    environment_id: UUID | None = Field(None, description="执行环境 ID")
    order_index: int = Field(default=0, description="排序索引")
    status: ScenarioStatus = Field(default=ScenarioStatus.DRAFT, description="场景状态")
    variables: dict | None = Field(None, description="场景级局部变量")
    tags: list[str] | None = Field(None, description="标签数组")
    # DDT 字段
    data_table: list[dict] | None = Field(None, description="数据驱动表, 如 [{user:'a',pwd:'1'}, ...]")
    data_source_type: DataSourceType = Field(default=DataSourceType.MANUAL, description="数据驱动来源类型")
    setup_hooks: list[dict] | None = Field(None, description="Setup 前置步骤配置 (数组, 每项同 Step 配置结构)")
    teardown_hooks: list[dict] | None = Field(None, description="Teardown 后置步骤配置 (数组)")
    # 性能测试字段
    is_perf_test: bool = Field(default=False, description="是否为性能压测模式")
    concurrency_count: int = Field(default=1, ge=1, le=100, description="并发数")
    perf_iteration_count: int = Field(default=1, ge=1, description="总迭代次数(perf_stop_mode='iterations'时生效)")
    perf_stop_mode: str = Field(default="iterations", description="压测停止条件(二选一): iterations/duration")
    ramp_up_seconds: int = Field(default=0, ge=0, description="渐进加压秒数,按迭代数模式下应为0")
    duration_seconds: int | None = Field(default=None, ge=1, description="压测持续时间(秒),perf_stop_mode='duration'时生效")
    perf_mode: str = Field(default="link", description="压测模式: link(链路混合)/individual(独立单接口)")
    enable_self_healing: bool = Field(default=False, description="是否启用执行自愈: 场景执行失败时是否允许AI诊断并生成候选补丁")
    self_healing_model_id: UUID | None = Field(default=None, description="执行自愈用的AI模型,开启enable_self_healing时必须绑定")
    self_healing_prompt_content: str | None = Field(default=None, description="执行自愈用的自定义提示词,为空则用系统默认模板")
    steps: list[StepCreateBase] | None = Field(
        None,
        description="随场景一起创建的步骤列表(可选)。传入时会在创建场景的同一事务里按列表顺序"
                    "批量建好对应 TestStep(order_index 取列表下标),主要给 AI 生成场景一次性落库用；"
                    "不传则和之前一样只建空场景,步骤仍需逐条调 POST /test-steps 添加。",
    )


class TestScenarioUpdate(BaseSchema):
    """更新测试场景"""
    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = None
    project_id: UUID | None = None
    module_id: UUID | None = None
    suite_id: UUID | None = None
    environment_id: UUID | None = Field(None, description="执行环境 ID")
    order_index: int | None = None
    status: ScenarioStatus | None = None
    timeout_seconds: int | None = Field(None, ge=1, le=3600)
    retry_count: int | None = Field(None, ge=0, le=5)
    continue_on_failure: bool | None = None
    category: str | None = None
    space: str | None = None
    platform: str | None = None
    device_requirement: dict | None = None
    app_launch_policy: dict | None = None
    variables: dict | None = None
    tags: list[str] | None = None
    # DDT 字段
    data_table: list[dict] | None = None
    data_source_type: DataSourceType | None = None
    setup_hooks: list[dict] | None = None
    teardown_hooks: list[dict] | None = None
    # 性能测试字段
    is_perf_test: bool | None = None
    concurrency_count: int | None = Field(None, ge=1, le=100)
    perf_iteration_count: int | None = Field(None, ge=1)
    perf_stop_mode: str | None = None
    ramp_up_seconds: int | None = Field(None, ge=0)
    duration_seconds: int | None = Field(None, ge=1)
    perf_mode: str | None = None
    enable_self_healing: bool | None = None
    self_healing_model_id: UUID | None = None
    self_healing_prompt_content: str | None = None


class StepReadBrief(IDMixin):
    """步骤简要信息 (嵌套在场景详情中)"""
    name: str
    step_type: str
    order_index: int
    is_enabled: bool = True


class TestScenarioRead(TestScenarioBase, IDMixin, TimestampMixin, UserTrackingReadMixin):
    """测试场景读取"""
    project_id: UUID | None = None
    module_id: UUID | None = None
    suite_id: UUID | None = None
    environment_id: UUID | None = Field(None, description="执行环境 ID")
    environment_name: str | None = None
    order_index: int | None = None
    status: str | None = None
    category: str | None = None
    variables: dict | None = None
    tags: list[str] | None = None
    # DDT 字段
    data_table: list[dict] | None = None
    data_source_type: str | None = None
    setup_hooks: list[dict] | None = None
    teardown_hooks: list[dict] | None = None
    is_perf_test: bool | None = None
    concurrency_count: int | None = None
    perf_iteration_count: int | None = None
    perf_stop_mode: str | None = None
    ramp_up_seconds: int | None = None
    duration_seconds: int | None = None
    perf_mode: str | None = None
    enable_self_healing: bool | None = None
    self_healing_model_id: UUID | None = None
    self_healing_prompt_content: str | None = None
    # 关联
    steps: list[StepReadBrief] | None = None
    # 空间归属与溯源
    owner_id: UUID | None = None
    owner_name: str | None = None
    source_scenario_id: UUID | None = None
    can_edit: bool = False
    # 聚合统计(查询时算好附加上去,不是数据库列):静态展示"涉及多少接口/多少用例"用
    step_count: int = Field(default=0, description="步骤数")
    interface_count: int = Field(default=0, description="涉及的不同接口数(按 asset_id 去重,手动录入的步骤各自算一个)")
    estimated_case_count: int = Field(
        default=0,
        description="预估用例数 = 步骤数 x 数据驱动行数(没配数据驱动就是步骤数本身);压测模式下这个数字没有意义,前端应改显示“压测模式”",
    )


class TestScenarioCopyRequest(BaseSchema):
    """场景跨空间复制请求: dev->dev(分享/自用副本) 或 baseline->test(拷贝)"""
    target_space: str = Field(..., description="目标空间: dev / test")
    name: str | None = Field(None, max_length=200, description="目标场景名称,留空自动生成")


class TestScenarioMergeResponse(BaseSchema):
    """测试空间 -> 基线空间合入结果"""
    scenario_id: UUID
    name: str
    action: str = Field(..., description="create / update")
    target_scenario_id: UUID
    baseline_name: str
    reset_environment: bool = True

