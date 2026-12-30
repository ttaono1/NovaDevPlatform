/**
 * TypeScript 类型定义
 * 与后端 Pydantic 模型对应
 */

// ============== 枚举 ==============

export enum StepType {
    HTTP = 'http',
    MQTT_PUBLISH = 'mqtt_publish',
    MQTT_WAIT = 'mqtt_wait',
    WAIT = 'wait',
    SCRIPT = 'script',
    UI = 'ui',
}

export enum ExecutionStatus {
    PENDING = 'pending',
    RUNNING = 'running',
    PASSED = 'passed',
    FAILED = 'failed',
    CANCELLED = 'cancelled',
    ERROR = 'error',
}

export enum ProjectStatus {
    NEW = 'new',
    PLANNED = 'planned',
    IN_PROGRESS = 'in_progress',
    PUBLISHED = 'published',
    SUSPENDED = 'suspended',
    TERMINATED = 'terminated',
    ARCHIVED = 'archived',
    DELETED = 'deleted',
}

// ============== 基础接口 ==============

export interface BaseEntity {
    id: string
    created_at: string
    updated_at: string
}

// ============== 用户 ==============

export interface User extends BaseEntity {
    username: string
    email: string
    full_name?: string
    mobile?: string
    job_title?: string
    department_id?: string | null
    status?: 'active' | 'disabled' | 'locked' | 'offboarded' | string
    must_change_password?: boolean
    is_active: boolean
    is_superuser: boolean
    last_login?: string
    last_login_ip?: string
    offboarded_at?: string | null
    groups?: Group[]
    direct_permissions?: Permission[]
    all_permissions?: string[]
    role?: 'admin' | 'dev' | 'test' | null
    avatar?: string
    avatar_url?: string
}

export interface Permission extends BaseEntity {
    module: string
    name: string
    code: string
}

export interface Group extends BaseEntity {
    name: string
    group_code?: string
    description?: string
    permissions?: Permission[]
}

export enum ProjectPriority {
    P0 = 'P0',
    P1 = 'P1',
    P2 = 'P2',
    P3 = 'P3',
}

// ============== 项目 ==============

export interface Project extends BaseEntity {
    name: string
    code: string
    description?: string
    status: ProjectStatus
    priority: ProjectPriority
    product_module?: string
    product_category?: string
    related_requirements?: string
    project_managers?: User[]
    product_owners?: User[]
    dev_leads?: User[]
    test_leads?: User[]
    duration?: number
    start_date?: string
    end_date?: string
    is_reviewed: boolean
    owner_id?: string
    owner?: User
    // v88 现代项目管理扩展
    management_mode?: 'scrum' | 'milestone' | 'kanban' | string
    visibility?: 'open' | 'members_only' | string
    health_status?: 'green' | 'yellow' | 'red' | string
    health_override_mode?: 'auto' | 'manual' | string
    health_reasons_json?: Array<{ level: string; code: string; label: string; target_tab?: string; target_id?: string | null }>
    health_summary?: string | null
    metrics_cache_json?: Record<string, any>
    metrics_refreshed_at?: string | null
    planned_start_date?: string | null
    planned_end_date?: string | null
    baseline_end_date?: string | null
    baseline_locked_at?: string | null
    actual_start_date?: string | null
    actual_end_date?: string | null
    progress_mode?: string
    progress_pct?: number
    template_id?: string | null
    bound_automation_json?: Record<string, any>
    automation_config_json?: Record<string, any>
    is_favorite?: boolean
    current_user_role?: string | null
}

// ============== 测试步骤配置 ==============

export interface HttpStepConfig {
    method: 'GET' | 'POST' | 'PUT' | 'DELETE' | 'PATCH'
    url: string
    headers?: Record<string, string>
    params?: Record<string, string>
    body?: any
    body_type?: 'json' | 'form' | 'raw'
    timeout?: number
    is_stream?: boolean
}

export interface MqttPublishConfig {
    broker: string
    topic: string
    payload: any
    qos?: 0 | 1 | 2
    retain?: boolean
    client_id?: string
}

export interface MqttWaitConfig {
    broker?: string
    topic: string
    timeout_seconds: number
    match_condition?: Record<string, any>
}

export interface WaitConfig {
    wait_type: 'fixed' | 'condition'
    duration_seconds?: number
    condition?: string
}

export interface UIStepConfig {
    action: string
    selector?: string
    value?: string
    expected?: string
    timeout?: number
}

export type StepConfig =
    | HttpStepConfig
    | MqttPublishConfig
    | MqttWaitConfig
    | WaitConfig
    | UIStepConfig

// ============== 提取器和断言 ==============

export interface Extractor {
    name: string
    source: 'body' | 'headers' | 'status_code'
    path: string
    type: 'jsonpath' | 'regex' | 'header'
}

export interface Assertion {
    type: 'status_code' | 'jsonpath' | 'contains' | 'regex'
    path?: string
    expected: any
    operator?: 'eq' | 'ne' | 'gt' | 'lt' | 'contains'
}

// ============== 测试步骤 ==============

export interface TestStep extends BaseEntity {
    scenario_id: string
    name: string
    description?: string
    step_type: StepType
    step_config: StepConfig
    order_index: number
    enabled: boolean
    extractors: Extractor[]
    assertions: Assertion[]
    pre_script?: string
    post_script?: string
}

// ============== 测试场景 ==============

export interface TestScenario extends BaseEntity {
    suite_id: string
    name: string
    description?: string
    status: 'draft' | 'active' | 'deprecated'
    timeout_seconds: number
    retry_count: number
    steps: TestStep[]
    variables?: Record<string, any>
    perf_mode?: 'link' | 'individual'
}

// ============== 测试套件 ==============




// ============== 6. 测试用例管理 ==============

export interface CaseStatusConfig extends BaseEntity {
    project_id: string
    status_name: string
    color: string
    is_default: boolean
    sort_order: number
}

export interface CaseModuleConfig extends BaseEntity {
    project_id: string
    module_name: string
    parent_id?: string
    sort_order: number
    children?: CaseModuleConfig[]
}

export interface TestCase extends BaseEntity {
    project_id: string
    case_number: string
    title: string
    description?: string
    precondition?: string
    steps: string // Is rich text/HTML string
    expected_result: string // Is rich text/HTML string
    priority: 'P0' | 'P1' | 'P2' | 'P3'
    status: string // From config
    module?: string // From config
    case_type?: string
    tags?: string[]
    document_id?: string
}

export interface TestSuite extends BaseEntity {
    project_id: string
    name: string
    description?: string
    case_count?: number
    versions?: Version[]
    case_ids?: string[]
    responsible_person_id?: string
    owner_id?: string
    status?: string
    project?: Project
}

export interface SuiteCase extends BaseEntity {
    suite_id: string
    case_id: string
    execution_status: string
    assignee_id: string | null
    bug_url?: string
    remarks?: string
    executed_at?: string
    case_info?: TestCase // For display
    assignee?: User
}


export interface ExecutionRecord extends BaseEntity {
    suite_id: string
    case_id: string
    result: 'PASS' | 'FAIL' | 'BLOCK' | 'SKIP'
    duration_ms: number
    comments?: string
    executor_id?: string
    executed_at: string
    case_snapshot?: any
}

// ============== 执行记录 ==============

export interface ExecutionLog {
    timestamp: string
    level: 'info' | 'warn' | 'error' | 'debug'
    message: string
    step_id?: string
    step_name?: string
}

export interface TestExecution extends BaseEntity {
    plan_id: string
    status: ExecutionStatus
    started_at?: string
    finished_at?: string
    duration_ms?: number
    agent_id?: string
    total_steps: number
    passed_steps: number
    failed_steps: number
    report_data?: any
}

// ============== 文档与 AI ==============

export interface RequestDocument extends BaseEntity {
    project_id: string
    name: string
    code: string
    link?: string
    filename?: string
    version?: number
    status?: string
}

export interface RequirementDocument extends BaseEntity {
    project_id?: string | null
    name: string
    code: string
    link?: string
    filename?: string
    version?: number
    status?: string
    case_count?: number
    is_folder?: boolean
    parent_id?: string | null
}

export interface Document extends BaseEntity {
    name: string
    filename: string
    file_type: string
    size: number
    status: 'pending' | 'processed' | 'failed'
    project_id?: string
}

export interface AIRule extends BaseEntity {
    name: string
    rule_type: string
    content: string
}

export interface AIReviewResult extends BaseEntity {
    case_id: string
    review_type: string
    score: number
    result: any
}

// ============== API 响应 ==============

export interface ApiResponse<T> {
    code: number
    message: string
    data: T
}

export interface PaginatedResponse<T> {
    items: T[]
    total: number
    page: number
    size: number
}

// ============== WebSocket 消息 ==============

export interface WsMessage {
    type: 'log' | 'status' | 'step_result' | 'complete'
    data: any
    timestamp: string
}

// ============== 版本 ==============

export interface Version extends BaseEntity {
    version_number: string
    version_name: string
    product_name?: string
    project_manager?: string
    product_manager?: string
    dev_manager?: string
    test_manager?: string
    project_id: string
    created_by_id: string
    status: string // new, in_progress, published
    target_release_date?: string | null
    baseline_release_date?: string | null
    actual_release_date?: string | null
    git_tag?: string | null
    release_notes?: string | null
    quality_gate_override?: Record<string, any> | null
    bound_automation_json?: Record<string, any> | null
    release_checklist?: Array<{ id: string; title: string; required?: boolean; done?: boolean; checked_by?: string | null; checked_at?: string | null }>
    release_snapshot_json?: Record<string, any> | null
    gate_override_json?: Record<string, any> | null
    requirement_metrics?: {
        total: number
        accepted: number
        in_testing: number
        in_progress: number
        pending_review: number
        items?: Array<{
            id: string
            req_code: string
            title: string
            status: string
            priority: string
            spec_version?: number
            is_accepted?: boolean
        }>
    } | null
    pm_id?: string | null
    po_id?: string | null
    dev_lead_id?: string | null
    test_lead_id?: string | null
}

