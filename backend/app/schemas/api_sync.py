"""外部 OpenAPI / Mock 接口同步与版本演进 Schemas"""

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field


class ApiSyncSourceCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)
    source_type: str = Field(default="openapi_url")
    spec_url: Optional[str] = None
    meta_url: Optional[str] = None
    target_space: str = Field(default="test")
    target_project_id: Optional[UUID] = None
    subscribed_services: list[str] = Field(default_factory=list)
    subscribed_sides: list[str] = Field(default_factory=list)
    default_generate_options: dict[str, Any] = Field(default_factory=dict)
    sync_cron: Optional[str] = None
    auto_notify: bool = False


class ApiSyncSourceUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=150)
    spec_url: Optional[str] = None
    meta_url: Optional[str] = None
    subscribed_services: Optional[list[str]] = None
    subscribed_sides: Optional[list[str]] = None
    default_generate_options: Optional[dict[str, Any]] = None
    sync_cron: Optional[str] = None
    auto_notify: Optional[bool] = None


class ApiSyncSourceResponse(BaseModel):
    id: UUID
    name: str
    source_type: str
    spec_url: Optional[str] = None
    meta_url: Optional[str] = None
    target_space: str
    target_project_id: Optional[UUID] = None
    subscribed_services: list[str] = Field(default_factory=list)
    subscribed_sides: list[str] = Field(default_factory=list)
    default_generate_options: dict[str, Any] = Field(default_factory=dict)
    sync_cron: Optional[str] = None
    auto_notify: bool = False
    current_version_seq: int = 0
    last_spec_hash: Optional[str] = None
    last_synced_at: Optional[datetime] = None
    pending_version_id: Optional[UUID] = None
    pending_change_count: int = 0
    bound_asset_count: int = 0
    sync_scope: dict[str, Any] = Field(
        default_factory=dict,
        description="明确同步/对比范围（mode: requirement / service / mixed / bound_only，domains / requirement_ids / operation_keys）",
    )
    requirements: list[dict[str, Any]] = Field(
        default_factory=list,
        description="从同源 Mock 门户缓存的需求清单及当前项目命中的本地资产映射",
    )
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class PreviewUrlRequest(BaseModel):
    spec_url: str = Field(..., min_length=1)
    meta_url: Optional[str] = None


class ImportFromSourceRequest(BaseModel):
    services: list[str] = Field(default_factory=list, description="要导入的服务名列表；空且传 operation_keys 时按精确接口导入")
    sides: list[str] = Field(default_factory=list, description="可选按端类型过滤（客户端/管理端/内部接口）")
    domains: list[str] = Field(default_factory=list, description="可选按业务域/接口模块名称过滤")
    operation_keys: list[str] = Field(default_factory=list, description="可选按精确 operation_key（METHOD path）过滤，用于按需求同步")
    requirement_id: Optional[str] = Field(None, max_length=120, description="可选关联的 Mock 平台需求 ID")
    requirement_title: Optional[str] = Field(None, max_length=200, description="可选关联的 Mock 平台需求标题")
    merge_existing_safe: bool = Field(
        default=False, description="若已存在同 key 绑定且契约有变更，是否执行三方安全合并（保护真实数据与断言）"
    )
    mark_removed_operation_keys: list[str] = Field(
        default_factory=list, description="需求中已下线的 operation_key 列表，若本地存在则标为 deprecated"
    )
    version_label: Optional[str] = Field(None, max_length=120, description="首版标签，如 v1-初始基线")
    generate_global_mock_cases: list[str] = Field(
        default_factory=list,
        description="是否顺便派生独立 Mock 异常资产，如 ['401','403','601','602','500','slow']",
    )
    generate_biz_mock_cases: bool = Field(
        default=False, description="是否顺便派生接口专属 x-mock-cases 异常资产"
    )
    overwrite_existing: bool = Field(
        default=False, description="若已存在同 key 绑定，是否跳过（False）或全量覆盖（True）"
    )


class CheckDiffRequest(BaseModel):
    force: bool = Field(default=False, description="即使 SHA256 未变也强制生成对比")
    version_label: Optional[str] = Field(None, max_length=120)


class SyncScopeUpdateRequest(BaseModel):
    mode: Optional[str] = Field(
        None, description="对比模式：requirement / service / mixed / bound_only"
    )
    subscribed_services: Optional[list[str]] = None
    subscribed_sides: Optional[list[str]] = None
    domains: Optional[list[str]] = None
    requirement_ids: Optional[list[str]] = None
    clear_operation_keys: bool = False


class VersionLabelUpdate(BaseModel):
    version_label: Optional[str] = Field(None, max_length=120)
    status: Optional[str] = None


class ApplyDiffDecision(BaseModel):
    operation_key: str
    action: str = Field(
        ...,
        description="import_new / merge_safe / overwrite_sample / mark_deprecated / ignore",
    )
    field_decisions: dict[str, str] = Field(
        default_factory=dict,
        description="字段级覆盖决策: {'body:fieldA': 'apply_remote' | 'keep_local' | 'apply_remove'}",
    )


class ApplyVersionDiffRequest(BaseModel):
    decisions: list[ApplyDiffDecision] = Field(default_factory=list)


class DeriveMockCasesRequest(BaseModel):
    asset_ids: list[UUID] = Field(..., min_length=1)
    global_cases: list[str] = Field(default_factory=lambda: ["401", "403", "601", "602", "500", "slow"])
    include_biz_cases: bool = Field(default=True)


class MockMatrixRunRequest(BaseModel):
    asset_ids: list[UUID] = Field(..., min_length=1)
    environment_id: Optional[UUID] = None
    base_url: Optional[str] = Field(None, description="不传 environment_id 时可直接指定 Mock Server 地址")
    global_cases: list[str] = Field(
        default_factory=lambda: ["200", "401", "403", "601", "602", "500", "slow"]
    )
    include_biz_cases: bool = Field(default=True)
    concurrency: int = Field(default=6, ge=1, le=20)
    timeout_seconds: float = Field(default=10.0, ge=2.0, le=30.0)


class AiAutoTestRunRequest(BaseModel):
    asset_ids: list[UUID] = Field(default_factory=list, description="指定接口ID列表；为空且传 project_id 时自动拉取整个项目")
    project_id: Optional[UUID] = Field(None, description="整个项目一键 AI 测试时传入项目ID（自动分块排队，最大 300 个）")
    environment_id: UUID
    refresh_token: bool = Field(default=True, description="执行前是否自动调用环境 auth_config 刷新 Token")
    read_only_only: bool = Field(default=True, description="是否仅执行只读接口（安全模式跳过写/删接口）")
    max_heal_rounds: int = Field(default=3, ge=1, le=5, description="单接口最大自愈重试轮次")
    batch_size: int = Field(default=15, ge=5, le=30, description="自动分批执行时每批接口数量")
    model_id: Optional[str] = None
    space: Optional[str] = Field(None, description="触发所在空间（dev / test）")
    scope_type: Optional[str] = Field(None, description="触发上下文类型（project / service / module / folder / other-folder / all）")
    scope_id: Optional[str] = Field(None, description="触发上下文 ID（项目/服务/模块/文件夹 ID 或 all/none）")
    scope_label: Optional[str] = Field(None, description="触发上下文展示名称")


class AiAutoTestSaveItem(BaseModel):
    asset_id: UUID
    config: dict[str, Any]
    bound_pre_script_name: Optional[str] = None
    summary: Optional[str] = None


class AiAutoTestSaveRequest(BaseModel):
    items: list[AiAutoTestSaveItem] = Field(..., min_length=1)


class AiAutoTestVariablePrecheckRequest(BaseModel):
    asset_ids: list[UUID] = Field(default_factory=list)
    project_id: Optional[UUID] = None
    environment_id: UUID


class AiAutoTestVariableDiffRequest(BaseModel):
    environment_id: UUID
    job_id: Optional[str] = Field(None, description="可选历史任务 ID，支持对历史报告按需补算建议")
    suggestions: Optional[list[dict[str, Any]]] = None
    results: Optional[list[dict[str, Any]]] = None


class AiAutoTestVariableApplyTargets(BaseModel):
    write_current: bool = Field(default=True, description="写入当前测试环境")
    write_global: bool = Field(default=False, description="写入本空间全局公共环境（预设值）")
    sibling_env_ids: list[UUID] = Field(default_factory=list, description="同空间其他指定环境 ID 列表")
    baseline_env_id: Optional[UUID] = Field(None, description="可选写入的指定基线环境 ID")
    write_baseline_global: bool = Field(default=False, description="写入基线空间全局公共环境")


class AiAutoTestVariableApplyItem(BaseModel):
    key: str = Field(..., min_length=1, max_length=128)
    value: str = Field(default="")
    description: Optional[str] = None
    is_encrypted: bool = False
    overwrite: bool = Field(default=False, description="目标环境已有同名变量时是否允许覆盖（默认跳过不覆盖）")
    expected_version_token: Optional[str] = Field(None, description="当前环境的并发版本摘要，不一致则跳过覆盖")
    per_env_values: Optional[dict[str, str]] = Field(None, description="多环境差异化填值: {env_id: value}")


class AiAutoTestVariableApplyRequest(BaseModel):
    environment_id: UUID
    job_id: Optional[str] = None
    targets: AiAutoTestVariableApplyTargets = Field(default_factory=AiAutoTestVariableApplyTargets)
    items: list[AiAutoTestVariableApplyItem] = Field(..., min_length=1)


class AiAutoTestVariableUndoRequest(BaseModel):
    apply_id: str = Field(..., min_length=1)

