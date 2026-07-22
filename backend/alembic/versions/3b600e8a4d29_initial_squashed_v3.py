"""initial_squashed_v3

Revision ID: 3b600e8a4d29
Revises: 
Create Date: 2026-07-16 17:24:51.734840

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
import pgvector.sqlalchemy

# revision identifiers, used by Alembic.
revision: str = '3b600e8a4d29'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute('CREATE EXTENSION IF NOT EXISTS vector')
    op.create_table('ai_model_configs',
    sa.Column('name', sa.String(length=100), nullable=False, comment='配置名称'),
    sa.Column('provider', sa.String(length=50), nullable=False, comment='服务商 (openai/gemini等)'),
    sa.Column('model', sa.String(length=100), nullable=False, comment='模型标识'),
    sa.Column('api_key', sa.String(length=255), nullable=False, comment='API Key'),
    sa.Column('base_url', sa.String(length=255), nullable=True, comment='API Base URL'),
    sa.Column('temperature', sa.Float(), nullable=False, comment='温度参数'),
    sa.Column('max_tokens', sa.Integer(), nullable=False, comment='最大 Token'),
    sa.Column('is_default_generate', sa.Boolean(), nullable=False, comment='是否为默认生成模型'),
    sa.Column('is_default_review', sa.Boolean(), nullable=False, comment='是否为默认评审模型'),
    sa.Column('is_default_ui_automation', sa.Boolean(), nullable=False, comment='是否为默认UI自动化模型'),
    sa.Column('status', sa.String(length=20), nullable=False, comment='连接状态'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('apifox_integration_configs',
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目ID,松散关联'),
    sa.Column('access_token', sa.Text(), nullable=False, comment='加密存储,读取后需decrypt_secret()'),
    sa.Column('project_mapping', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='{key: {project_id, project_name}} Apifox项目映射'),
    sa.Column('environments', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='{test, prod} Apifox环境ID'),
    sa.Column('excluded_scenarios', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='回归执行排除清单,[{id, name}]'),
    sa.Column('open_api_base_url', sa.String(length=200), nullable=False),
    sa.Column('open_api_timeout', sa.Integer(), nullable=False),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_apifox_integration_configs_project_id'), 'apifox_integration_configs', ['project_id'], unique=False)
    op.create_table('defect_field_configs',
    sa.Column('field_key', sa.String(length=100), nullable=False, comment='字段标识符（如 phone_model）'),
    sa.Column('field_name', sa.String(length=100), nullable=False, comment='字段显示名称'),
    sa.Column('field_type', sa.String(length=20), nullable=False, comment='字段类型: input/select/multi_select/date/textarea'),
    sa.Column('options', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="选项值列表（如 ['必现', '偶现']）"),
    sa.Column('is_filterable', sa.Boolean(), nullable=False, comment='是否支持高级筛选'),
    sa.Column('is_required', sa.Boolean(), nullable=False, comment='是否必填'),
    sa.Column('sort_order', sa.Integer(), nullable=False, comment='排序'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('defect_modules',
    sa.Column('name', sa.String(length=100), nullable=False, comment='模块名称'),
    sa.Column('parent_id', sa.UUID(), nullable=True, comment='父级模块 ID（支持树形）'),
    sa.Column('sort_order', sa.Integer(), nullable=False, comment='排序'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['parent_id'], ['defect_modules.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('defect_notification_configs',
    sa.Column('event_type', sa.String(length=50), nullable=False, comment='事件类型: manual_notify / status_changed / defect_created'),
    sa.Column('template_content', sa.Text(), nullable=True, comment='通知模版支(内容持 {{xxx}} 变量)'),
    sa.Column('enabled', sa.Boolean(), nullable=False, comment='是否启用此通知事件'),
    sa.Column('extra_config', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='额外配置 (如定时时间、展示格式等)'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_defect_notification_tenant_event', 'defect_notification_configs', ['tenant_id', 'event_type'], unique=True)
    op.create_table('defect_severities',
    sa.Column('name', sa.String(length=50), nullable=False, comment='等级名称 (P0, P1...)'),
    sa.Column('weight', sa.Float(), nullable=False, comment='DI 计算系数'),
    sa.Column('color', sa.String(length=20), nullable=False, comment='显示颜色'),
    sa.Column('sort_order', sa.Integer(), nullable=False, comment='排序'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('defect_states',
    sa.Column('name', sa.String(length=50), nullable=False, comment='状态名称'),
    sa.Column('color', sa.String(length=20), nullable=False, comment='前端颜色（十六进制）'),
    sa.Column('is_default', sa.Boolean(), nullable=False, comment='是否为初始状态'),
    sa.Column('is_closed', sa.Boolean(), nullable=False, comment='是否代表终态（已关闭）'),
    sa.Column('weight', sa.Float(), nullable=False, comment='DI 权重系数 (deprecated)'),
    sa.Column('include_in_di', sa.Boolean(), nullable=False, comment='是否纳入 DI 统计'),
    sa.Column('responsible_role', sa.String(length=50), nullable=True, comment='当前责任人对应角色 (tester/developer/reporter/project_manager/product_manager)'),
    sa.Column('sort_order', sa.Integer(), nullable=False, comment='排序'),
    sa.Column('is_unsolved', sa.Boolean(), nullable=False, comment='是否属于活跃/未解决状态'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('defect_templates',
    sa.Column('name', sa.String(length=100), nullable=False, comment='模板名称'),
    sa.Column('content', sa.Text(), nullable=False, comment='Markdown 模板内容'),
    sa.Column('is_default', sa.Boolean(), nullable=False, comment='是否为默认模板'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('defect_workflow_rules',
    sa.Column('from_state', sa.String(length=50), nullable=False, comment='原状态名'),
    sa.Column('to_state', sa.String(length=50), nullable=False, comment='目标状态名'),
    sa.Column('allowed_group_codes', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment="允许操作的角色组编码，如 ['QA', 'ADMIN']"),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('document_chunks',
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('document_id', sa.UUID(), nullable=False, comment='所属文档 ID'),
    sa.Column('project_id', sa.UUID(), nullable=False, comment='所属项目 ID'),
    sa.Column('chunk_index', sa.Integer(), nullable=False, comment='分块索引（从 0 开始）'),
    sa.Column('content', sa.Text(), nullable=False, comment='分块文本内容'),
    sa.Column('embedding', pgvector.sqlalchemy.vector.VECTOR(dim=1536), nullable=True, comment='文本向量 (pgvector)'),
    sa.Column('source_file', sa.String(length=500), nullable=True, comment='源文件名'),
    sa.Column('page_number', sa.Integer(), nullable=True, comment='页码（PDF 适用）'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_document_chunks_document_id'), 'document_chunks', ['document_id'], unique=False)
    op.create_index(op.f('ix_document_chunks_project_id'), 'document_chunks', ['project_id'], unique=False)
    op.create_table('feishu_integration_configs',
    sa.Column('bot_webhook', sa.String(length=500), nullable=True, comment='群机器人Webhook,P1能力'),
    sa.Column('bot_secret', sa.Text(), nullable=True, comment='机器人签名密钥,加密存储'),
    sa.Column('app_id', sa.String(length=100), nullable=True, comment='自建应用ID,P2能力'),
    sa.Column('app_secret', sa.Text(), nullable=True, comment='自建应用密钥,加密存储'),
    sa.Column('bitable_app_token', sa.String(length=200), nullable=True, comment='多维表格app_token'),
    sa.Column('bitable_table_id', sa.String(length=100), nullable=True),
    sa.Column('bitable_web_url', sa.String(length=500), nullable=True),
    sa.Column('doc_folder_token', sa.String(length=200), nullable=True, comment='文档导入目标文件夹token'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('notification_channels',
    sa.Column('name', sa.String(length=100), nullable=False, comment='渠道名称'),
    sa.Column('type', sa.String(length=50), nullable=False, comment='类型 (feishu/wechat/dingtalk)'),
    sa.Column('webhook', sa.String(length=500), nullable=False, comment='Webhook URL'),
    sa.Column('secret', sa.String(length=255), nullable=True, comment='签名密钥'),
    sa.Column('enabled', sa.Boolean(), nullable=False, comment='是否启用'),
    sa.Column('events', sa.JSON(), nullable=False, comment='订阅事件列表'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('project_auto_login_configs',
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目ID,松散关联;导入时大概率无法自动映射,需要人工在维护页面确认'),
    sa.Column('source_project_key', sa.String(length=100), nullable=False, comment='原api-test项目id(如mdp_api),用于追溯映射关系'),
    sa.Column('api_name', sa.String(length=100), nullable=False, comment='登录接口名称'),
    sa.Column('request_body', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='登录请求体,可能含{{var}}占位符,值由环境变量提供'),
    sa.Column('token_path', sa.String(length=100), nullable=False, comment='响应里token字段的JSONPath'),
    sa.Column('token_var', sa.String(length=100), nullable=False, comment='提取后存的变量名'),
    sa.Column('device_id', sa.String(length=100), nullable=True),
    sa.Column('overseas_override', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='海外区域的登录参数覆盖(如mdp_api项目按email_login覆盖account/password来源)'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_project_auto_login_configs_project_id'), 'project_auto_login_configs', ['project_id'], unique=False)
    op.create_table('project_generation_config_rules',
    sa.Column('rule_type', sa.String(length=30), nullable=False, comment='规则类型: error_code / header / response_envelope / signature_rule'),
    sa.Column('content', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='规则内容,结构随 rule_type 而定'),
    sa.Column('content_hash', sa.String(length=64), nullable=False, comment='rule_type+content 的 sha256,用于全局去重'),
    sa.Column('project_id', sa.UUID(), nullable=True, comment='当前认领给哪个项目,松散关联不设外键约束,可编辑/可为空(未分配)'),
    sa.Column('is_public', sa.Boolean(), server_default='false', nullable=False, comment='是否公共规则(对所有项目都生效)。true 时 project_id 应为空,与 project_id 为空但 is_public=false(未分配,还没人认领)是两种不同状态'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_project_generation_config_rules_project_id'), 'project_generation_config_rules', ['project_id'], unique=False)
    op.create_index(op.f('ix_project_generation_config_rules_rule_type'), 'project_generation_config_rules', ['rule_type'], unique=False)
    op.create_table('project_rule_extraction_attempts',
    sa.Column('project_id', sa.UUID(), nullable=True, comment='发起解析时选中的项目,可能未选择'),
    sa.Column('status', sa.String(length=20), nullable=False, comment='pending/done/failed'),
    sa.Column('result_json', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='解析结果,字段对齐ProjectGenerationConfigExtractResult'),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_project_rule_extraction_attempts_project_id'), 'project_rule_extraction_attempts', ['project_id'], unique=False)
    op.create_table('prompt_templates',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('description', sa.String(length=255), nullable=True),
    sa.Column('content', sa.Text(), nullable=False),
    sa.Column('type', sa.String(length=50), nullable=True, comment='generate/review'),
    sa.Column('category', sa.String(length=50), nullable=True, comment='提示词分类,用于管理页面按分类浏览/筛选,不影响运行时按type查询的逻辑: self_healing/report/doc_parse/case_generation/scenario_generation/other'),
    sa.Column('is_system', sa.Boolean(), nullable=True),
    sa.Column('is_default', sa.Boolean(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.Column('is_deleted', sa.Boolean(), nullable=True),
    sa.Column('variables', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='占位符变量定义,来源分三类:系统内置(如ts/uniq6/auth_token)/场景内提取变量/项目环境变量'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('specialized_test_runs',
    sa.Column('test_type', sa.String(length=20), nullable=False, comment='压测类型: sse | asr'),
    sa.Column('api_name', sa.String(length=100), nullable=False, comment='被压测接口名称'),
    sa.Column('env', sa.String(length=20), nullable=False, comment='环境: test | prod'),
    sa.Column('region', sa.String(length=10), nullable=False, comment='区域: CN/US/DE/SG'),
    sa.Column('concurrency', sa.Integer(), nullable=False, comment='并发数'),
    sa.Column('count', sa.Integer(), nullable=False, comment='总请求数'),
    sa.Column('e2ee', sa.Boolean(), nullable=False, comment='是否启用 E2EE'),
    sa.Column('status', sa.String(length=20), nullable=False, comment='running / success / failed / stopped'),
    sa.Column('total_requests', sa.Integer(), nullable=False, comment='实际完成请求数'),
    sa.Column('success_rate', sa.Float(), nullable=True, comment='成功率(%)'),
    sa.Column('rate_limited_count', sa.Integer(), nullable=False, comment='被429限流数'),
    sa.Column('p50_ms', sa.Float(), nullable=True, comment='延迟 P50 (ms)'),
    sa.Column('p95_ms', sa.Float(), nullable=True, comment='延迟 P95 (ms)'),
    sa.Column('p99_ms', sa.Float(), nullable=True, comment='延迟 P99 (ms)'),
    sa.Column('report_summary', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='完整统计/AI建议/报告文本'),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False, comment='开始时间'),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True, comment='结束时间'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('sys_db_inspectors',
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目ID,松散关联,不设外键约束'),
    sa.Column('host', sa.String(length=200), nullable=False),
    sa.Column('port', sa.Integer(), nullable=False),
    sa.Column('db_user', sa.String(length=100), nullable=False),
    sa.Column('db_password', sa.Text(), nullable=False, comment='加密存储,读取后需decrypt_secret()'),
    sa.Column('charset', sa.String(length=20), nullable=False),
    sa.Column('connect_timeout', sa.Integer(), nullable=False),
    sa.Column('read_timeout', sa.Integer(), nullable=False),
    sa.Column('database_whitelist', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='允许访问的库名单'),
    sa.Column('table_blacklist', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='禁止访问的整表清单'),
    sa.Column('field_blacklist_patterns', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='敏感字段模糊匹配规则,如password/secret/_token'),
    sa.Column('query_default_limit', sa.Integer(), nullable=False),
    sa.Column('query_max_limit', sa.Integer(), nullable=False),
    sa.Column('enum_distinct_limit', sa.Integer(), nullable=False),
    sa.Column('enum_distinct_min_count', sa.Integer(), nullable=False),
    sa.Column('schema_ttl_seconds', sa.Integer(), nullable=False),
    sa.Column('enum_sample_ttl_seconds', sa.Integer(), nullable=False),
    sa.Column('host_blacklist_keywords', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='host含这些关键字时禁止连接,防止误连生产库,这是安全兜底不建议清空'),
    sa.Column('audit_enabled', sa.Boolean(), nullable=False),
    sa.Column('audit_log_query_results', sa.Boolean(), nullable=False, comment='是否记录查询返回的数据样本,默认false避免敏感数据落库'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_sys_db_inspectors_project_id'), 'sys_db_inspectors', ['project_id'], unique=False)
    op.create_table('sys_groups',
    sa.Column('name', sa.String(length=100), nullable=False, comment='组名称'),
    sa.Column('group_code', sa.String(length=50), nullable=True, comment='组编码'),
    sa.Column('description', sa.Text(), nullable=True, comment='组描述'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_sys_groups_group_code'), 'sys_groups', ['group_code'], unique=False)
    op.create_index(op.f('ix_sys_groups_name'), 'sys_groups', ['name'], unique=True)
    op.create_table('sys_import_sources',
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目ID,松散关联'),
    sa.Column('source_project_label', sa.String(length=200), nullable=True, comment='原yaml里的project字符串标签,导入时无法自动解析成真实project_id,先留痕'),
    sa.Column('file_token', sa.Text(), nullable=False, comment='飞书文件token,加密存储'),
    sa.Column('file_type', sa.String(length=20), nullable=False, comment='yaml/md/docx'),
    sa.Column('name', sa.String(length=200), nullable=True, comment='别名'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_sys_import_sources_project_id'), 'sys_import_sources', ['project_id'], unique=False)
    op.create_table('sys_permissions',
    sa.Column('module', sa.String(length=100), nullable=False, comment='所属模块'),
    sa.Column('name', sa.String(length=100), nullable=False, comment='权限名称'),
    sa.Column('code', sa.String(length=100), nullable=False, comment='权限代码'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_sys_permissions_code'), 'sys_permissions', ['code'], unique=True)
    op.create_index(op.f('ix_sys_permissions_module'), 'sys_permissions', ['module'], unique=False)
    op.create_table('system_regions',
    sa.Column('region_code', sa.String(length=10), nullable=False, comment='区域代码,如CN/US/DE/SG'),
    sa.Column('region_name', sa.String(length=100), nullable=False, comment='区域名称,如中国服务器'),
    sa.Column('group_type', sa.String(length=20), nullable=False, comment='domestic/overseas'),
    sa.Column('app_urls', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='{test,prod} 业务域名'),
    sa.Column('admin_urls', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='{test,prod} 管理后台域名'),
    sa.Column('route_expected', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='{test,prod} 区域解析接口期望返回值,用于路由测试断言'),
    sa.Column('countries', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='覆盖的国家码列表'),
    sa.Column('resolution_endpoint', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='{test,prod} 区域解析入口地址(全局值,各行冗余存一份,不单独建全局表)'),
    sa.Column('is_default_region', sa.Boolean(), nullable=False, comment='是否default_region'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_system_regions_region_code'), 'system_regions', ['region_code'], unique=False)
    op.create_table('users',
    sa.Column('username', sa.String(length=50), nullable=False, comment='用户名'),
    sa.Column('email', sa.String(length=255), nullable=False, comment='邮箱地址'),
    sa.Column('hashed_password', sa.String(length=255), nullable=False, comment='密码哈希'),
    sa.Column('full_name', sa.String(length=100), nullable=True, comment='用户全名'),
    sa.Column('avatar_url', sa.String(length=500), nullable=True, comment='头像 URL'),
    sa.Column('is_active', sa.Boolean(), nullable=False, comment='是否激活'),
    sa.Column('is_superuser', sa.Boolean(), nullable=False, comment='是否超级管理员'),
    sa.Column('last_login', sa.DateTime(timezone=True), nullable=True, comment='最后登录时间'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_users_email'), 'users', ['email'], unique=True)
    op.create_index(op.f('ix_users_username'), 'users', ['username'], unique=True)
    op.create_table('in_app_notifications',
    sa.Column('recipient_id', sa.UUID(), nullable=False, comment='接收人 user_id'),
    sa.Column('sender_id', sa.UUID(), nullable=True, comment='发送人 user_id，系统通知为 NULL'),
    sa.Column('source', sa.String(length=50), nullable=False, comment='来源模块: defect/api_test/system'),
    sa.Column('type', sa.String(length=50), nullable=False, comment='通知类型: assign/comment_mention/status_change/announcement'),
    sa.Column('title', sa.String(length=200), nullable=False, comment='通知标题'),
    sa.Column('content', sa.Text(), nullable=False, comment='通知内容摘要'),
    sa.Column('is_read', sa.Boolean(), nullable=False, comment='是否已读'),
    sa.Column('link_type', sa.String(length=50), nullable=True, comment='关联业务类型: defect/case/execution'),
    sa.Column('link_id', sa.String(length=100), nullable=True, comment='关联业务 ID 或编号'),
    sa.Column('extra_data', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='扩展数据'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['recipient_id'], ['users.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['sender_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_in_app_notifications_recipient_id'), 'in_app_notifications', ['recipient_id'], unique=False)
    op.create_index(op.f('ix_in_app_notifications_source'), 'in_app_notifications', ['source'], unique=False)
    op.create_index(op.f('ix_in_app_notifications_type'), 'in_app_notifications', ['type'], unique=False)
    op.create_index('ix_notif_recipient_created', 'in_app_notifications', ['recipient_id', 'created_at'], unique=False)
    op.create_index('ix_notif_recipient_read', 'in_app_notifications', ['recipient_id', 'is_read'], unique=False)
    op.create_index('ix_notif_source_type', 'in_app_notifications', ['source', 'type'], unique=False)
    op.create_index('ix_notif_tenant', 'in_app_notifications', ['tenant_id'], unique=False)
    op.create_table('project_generation_configs',
    sa.Column('project_id', sa.UUID(), nullable=False, comment='所属项目ID,松散关联,不设外键约束'),
    sa.Column('success_code', sa.String(length=50), nullable=True, comment="业务成功码,如'0'或'200'"),
    sa.Column('error_code_rules', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='错误码表'),
    sa.Column('response_envelope', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='响应壳结构,如{code,data,message}'),
    sa.Column('common_headers', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='公共请求头定义'),
    sa.Column('signature_rule', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='签名规则'),
    sa.Column('confirmed_by_id', sa.UUID(), nullable=True, comment='确认人'),
    sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=True, comment='确认时间'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['confirmed_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_project_generation_configs_project_id'), 'project_generation_configs', ['project_id'], unique=False)
    op.create_table('projects',
    sa.Column('name', sa.String(length=100), nullable=False, comment='项目名称'),
    sa.Column('code', sa.String(length=50), nullable=False, comment='项目编码（唯一标识，用于 URL）'),
    sa.Column('description', sa.Text(), nullable=True, comment='项目描述'),
    sa.Column('status', sa.String(length=20), nullable=False, comment='项目状态'),
    sa.Column('priority', sa.String(length=10), nullable=False, comment='项目优先级 (P0-P3)'),
    sa.Column('product_module', sa.String(length=100), nullable=True, comment='关联产品'),
    sa.Column('product_category', sa.String(length=100), nullable=True, comment='产品分类'),
    sa.Column('related_requirements', sa.Text(), nullable=True, comment='相关需求'),
    sa.Column('duration', sa.Integer(), nullable=True, comment='工期 (天)'),
    sa.Column('start_date', sa.String(length=20), nullable=True, comment='开始时间'),
    sa.Column('end_date', sa.String(length=20), nullable=True, comment='结束时间'),
    sa.Column('is_reviewed', sa.Boolean(), nullable=False, comment='是否已通过评审'),
    sa.Column('owner_id', sa.UUID(), nullable=True, comment='项目拥有者 ID'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.Column('created_by_id', sa.UUID(), nullable=True, comment='创建人 ID'),
    sa.Column('updated_by_id', sa.UUID(), nullable=True, comment='更新人 ID'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_projects_code'), 'projects', ['code'], unique=True)
    op.create_table('sys_group_permissions',
    sa.Column('group_id', sa.UUID(), nullable=False),
    sa.Column('permission_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['group_id'], ['sys_groups.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['permission_id'], ['sys_permissions.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('group_id', 'permission_id')
    )
    op.create_table('sys_user_groups',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('group_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['group_id'], ['sys_groups.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'group_id')
    )
    op.create_table('sys_user_permissions',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('permission_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['permission_id'], ['sys_permissions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'permission_id')
    )
    op.create_table('ui_test_tasks',
    sa.Column('prompt', sa.String(length=1000), nullable=False, comment='用户自然语言指令'),
    sa.Column('status', sa.String(length=20), nullable=False, comment='任务状态'),
    sa.Column('start_url', sa.String(length=500), nullable=True, comment='起始 URL'),
    sa.Column('error_message', sa.Text(), nullable=True, comment='错误信息'),
    sa.Column('video_path', sa.String(length=500), nullable=True, comment='录屏文件路径'),
    sa.Column('model_id', sa.UUID(), nullable=True, comment='使用的 AI 模型 ID'),
    sa.Column('prompt_id', sa.UUID(), nullable=True, comment='使用的提示词 ID'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('created_by_id', sa.UUID(), nullable=True, comment='创建人 ID'),
    sa.Column('updated_by_id', sa.UUID(), nullable=True, comment='更新人 ID'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('user_defect_preferences',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('todo_reminder_enabled', sa.Boolean(), nullable=False, comment='是否开启每日待办汇总提醒'),
    sa.Column('custom_views_config', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='自定义视图排序与文件夹配置'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_user_defect_pref_tenant_user', 'user_defect_preferences', ['tenant_id', 'user_id'], unique=True)
    op.create_index(op.f('ix_user_defect_preferences_user_id'), 'user_defect_preferences', ['user_id'], unique=False)
    op.create_table('user_defect_views',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False, comment='视图名称'),
    sa.Column('filter_query', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='筛选条件 JSON'),
    sa.Column('is_public', sa.Boolean(), nullable=False, comment='是否为公共视图'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_user_defect_view_tenant_user_name', 'user_defect_views', ['tenant_id', 'user_id', 'name'], unique=True)
    op.create_index(op.f('ix_user_defect_views_user_id'), 'user_defect_views', ['user_id'], unique=False)
    op.create_table('user_notification_settings',
    sa.Column('user_id', sa.UUID(), nullable=False, comment='用户 ID'),
    sa.Column('preferences', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='通知偏好 JSON 配置'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_user_notif_setting_tenant_user', 'user_notification_settings', ['tenant_id', 'user_id'], unique=True)
    op.create_index('ix_user_notif_setting_user_id', 'user_notification_settings', ['user_id'], unique=False)
    op.create_index(op.f('ix_user_notification_settings_user_id'), 'user_notification_settings', ['user_id'], unique=False)
    op.create_table('ai_generation_records',
    sa.Column('project_id', sa.UUID(), nullable=True),
    sa.Column('document_ids', sa.JSON(), nullable=False, comment='关联的需求文档 ID 列表'),
    sa.Column('status', sa.String(length=20), nullable=False, comment='任务状态'),
    sa.Column('case_count', sa.Integer(), nullable=False, comment='生成的用例总数'),
    sa.Column('created_by_id', sa.UUID(), nullable=True),
    sa.Column('archive_month', sa.Integer(), nullable=False, comment='存档展示时间（月），0表示永久'),
    sa.Column('extra_config', sa.JSON(), nullable=True, comment='生成配置（模型、提示词等）'),
    sa.Column('xmind_requested', sa.Boolean(), nullable=False, comment='是否要求生成结构化数据/XMind'),
    sa.Column('xmind_status', sa.String(length=20), nullable=True, comment='生成状态: pending/success/failed'),
    sa.Column('xmind_file_url', sa.String(length=500), nullable=True, comment='保存的XMind或结构化文档路径/URL'),
    sa.Column('model_id', sa.String(length=100), nullable=True, comment='使用的 AI 模型 ID'),
    sa.Column('model_name', sa.String(length=100), nullable=True, comment='使用的 AI 模型名称'),
    sa.Column('prompt_id', sa.String(length=100), nullable=True, comment='使用的提示词模板 ID'),
    sa.Column('prompt_name', sa.String(length=200), nullable=True, comment='使用的提示词模板名称'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_ai_generation_records_model_id'), 'ai_generation_records', ['model_id'], unique=False)
    op.create_index(op.f('ix_ai_generation_records_project_id'), 'ai_generation_records', ['project_id'], unique=False)
    op.create_table('api_documents',
    sa.Column('name', sa.String(length=200), nullable=False, comment='文档名称'),
    sa.Column('filename', sa.String(length=500), nullable=True, comment='原始文件名'),
    sa.Column('file_path', sa.String(length=500), nullable=True, comment='本地存储路径'),
    sa.Column('file_size', sa.Integer(), nullable=True, comment='文件大小(字节)'),
    sa.Column('file_hash', sa.String(length=64), nullable=True, comment='文件SHA256哈希,用于去重'),
    sa.Column('file_type', sa.VARCHAR(length=20), nullable=False, comment='文件类型: openapi_yaml/openapi_json/markdown/word'),
    sa.Column('source_type', sa.VARCHAR(length=20), nullable=False, comment='来源渠道: local_upload/apifox/feishu_url/url_import'),
    sa.Column('source_url', sa.Text(), nullable=True, comment='在线导入时的原始地址,用于溯源和后续同步刷新'),
    sa.Column('doc_category', sa.Enum('API_DOCUMENT', 'COMMON_RULE', name='api_document_category_kw'), nullable=False, comment='文档类别: api_document(接口文档,走接口解析)/common_rule(规则文档,走接口测试配置里的AI提取)'),
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目ID,非强制关联,可为空'),
    sa.Column('status', sa.VARCHAR(length=20), nullable=False, comment='处理状态: pending/parsing/parsed/failed'),
    sa.Column('error_message', sa.Text(), nullable=True, comment='解析失败原因,status=failed时有值,落库而不是只在响应体里传一次'),
    sa.Column('parsed_interface_count', sa.Integer(), nullable=False, comment='解析出的接口数量,导入时即解析一次'),
    sa.Column('parsed_interfaces', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment="解析出的接口列表缓存({name,method,path,module}),对齐api-test'本地specs直接读缓存,不重复解析'的模式;结构化来源(如阶段五的Apifox在线拉取,API本身返回结构化数据不需要解析)可以直接写这个字段,不必伪造文件走解析流程"),
    sa.Column('version', sa.Integer(), nullable=False, comment='版本号'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.Column('created_by_id', sa.UUID(), nullable=True, comment='创建人 ID'),
    sa.Column('updated_by_id', sa.UUID(), nullable=True, comment='更新人 ID'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_api_documents_project_id'), 'api_documents', ['project_id'], unique=False)
    op.create_table('api_modules',
    sa.Column('name', sa.String(length=100), nullable=False, comment='模块名称'),
    sa.Column('parent_id', sa.UUID(), nullable=True, comment='父节点ID'),
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目ID，为空则为全局模块'),
    sa.Column('sort_order', sa.Integer(), nullable=False, comment='排序序号'),
    sa.Column('category', sa.String(length=20), server_default='api', nullable=False, comment='模块类别: api/ui'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.ForeignKeyConstraint(['parent_id'], ['api_modules.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_api_modules_project_id'), 'api_modules', ['project_id'], unique=False)
    op.create_table('case_module_configs',
    sa.Column('project_id', sa.UUID(), nullable=False, comment='所属项目 ID'),
    sa.Column('module_name', sa.String(length=100), nullable=False, comment='模块名称'),
    sa.Column('parent_id', sa.UUID(), nullable=True, comment='父模块 ID'),
    sa.Column('sort_order', sa.Integer(), nullable=False, comment='排序顺序'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['parent_id'], ['case_module_configs.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_case_module_configs_project_id'), 'case_module_configs', ['project_id'], unique=False)
    op.create_table('case_status_configs',
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目 ID'),
    sa.Column('status_name', sa.String(length=50), nullable=False, comment='状态名称'),
    sa.Column('color', sa.String(length=20), nullable=True, comment='状态颜色'),
    sa.Column('is_default', sa.Boolean(), nullable=False, comment='是否为默认状态'),
    sa.Column('sort_order', sa.Integer(), nullable=False, comment='排序顺序'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_case_status_configs_project_id'), 'case_status_configs', ['project_id'], unique=False)
    op.create_table('certificates',
    sa.Column('name', sa.String(length=100), nullable=False, comment='证书名称'),
    sa.Column('cert_type', sa.String(length=20), nullable=False, comment='证书类型（ca/client_cert/client_key）'),
    sa.Column('description', sa.Text(), nullable=True, comment='证书描述'),
    sa.Column('encrypted_content', sa.Text(), nullable=False, comment='加密后的证书内容（使用 Fernet 对称加密）'),
    sa.Column('fingerprint', sa.String(length=64), nullable=True, comment='证书指纹（SHA256），用于快速比对'),
    sa.Column('expires_at', sa.String(length=50), nullable=True, comment='证书过期时间（ISO 8601 格式）'),
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目 ID'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_certificates_fingerprint'), 'certificates', ['fingerprint'], unique=False)
    op.create_index(op.f('ix_certificates_project_id'), 'certificates', ['project_id'], unique=False)
    op.create_table('environments',
    sa.Column('name', sa.String(length=100), nullable=False, comment='环境名称'),
    sa.Column('description', sa.Text(), nullable=True, comment='环境描述'),
    sa.Column('is_active', sa.Boolean(), nullable=False, comment='是否为当前激活环境'),
    sa.Column('is_global', sa.Boolean(), nullable=False, comment='是否为全局环境'),
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目 ID (为空则为全局环境)'),
    sa.Column('auth_config', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='认证配置(登录请求+token提取规则),用于调试/执行前一键生成token并回写到本环境变量'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('execution_suites',
    sa.Column('suite_id', sa.Integer(), nullable=True, comment='套件编号 (自增 ID)'),
    sa.Column('name', sa.String(length=200), nullable=False, comment='套件名称'),
    sa.Column('description', sa.Text(), nullable=True, comment='套件描述'),
    sa.Column('status', sa.String(length=20), nullable=False, comment='套件状态: planned, pending, completed'),
    sa.Column('responsible_person_id', sa.UUID(), nullable=True, comment='套件责任人 ID'),
    sa.Column('owner_id', sa.UUID(), nullable=True, comment='套件负责人 ID'),
    sa.Column('created_by_id', sa.UUID(), nullable=False, comment='创建人 ID'),
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目 ID'),
    sa.Column('updated_by_id', sa.UUID(), nullable=True, comment='更新人 ID'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['responsible_person_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_execution_suites_project_id'), 'execution_suites', ['project_id'], unique=False)
    op.create_index(op.f('ix_execution_suites_suite_id'), 'execution_suites', ['suite_id'], unique=True)
    op.create_table('project_dev_leads',
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('project_id', 'user_id')
    )
    op.create_table('project_managers',
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('project_id', 'user_id')
    )
    op.create_table('project_product_owners',
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('project_id', 'user_id')
    )
    op.create_table('project_test_leads',
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('project_id', 'user_id')
    )
    op.create_table('requirement_documents',
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目 ID'),
    sa.Column('name', sa.String(length=200), nullable=False, comment='文档名称'),
    sa.Column('link', sa.String(length=500), nullable=True, comment='文档链接'),
    sa.Column('code', sa.String(length=10), nullable=False, comment='文档编码 (用于ID生成)'),
    sa.Column('created_by_id', sa.UUID(), nullable=True, comment='创建人 ID'),
    sa.Column('filename', sa.String(length=500), nullable=True, comment='文件名 (如果是上传的文件)'),
    sa.Column('version', sa.Integer(), nullable=False, comment='版本号'),
    sa.Column('file_hash', sa.String(length=64), nullable=True, comment='文件 SHA256 哈希'),
    sa.Column('file_size', sa.Integer(), nullable=True, comment='文件大小(Bytes)'),
    sa.Column('status', sa.String(length=20), nullable=False, comment='处理状态 (pending/processing/completed/failed)'),
    sa.Column('chunk_count', sa.Integer(), nullable=False, comment='分块数量'),
    sa.Column('uploader_id', sa.UUID(), nullable=True, comment='上传者 ID'),
    sa.Column('source', sa.String(length=20), nullable=False, comment='文档来源 (ai/library)'),
    sa.Column('is_ai', sa.Boolean(), nullable=False, comment='是否为 AI 生成/采纳的文档'),
    sa.Column('is_folder', sa.Boolean(), nullable=False, comment='是否为文件夹'),
    sa.Column('sort_order', sa.Integer(), nullable=False, comment='排序顺序'),
    sa.Column('parent_id', sa.UUID(), nullable=True, comment='父级目录 ID'),
    sa.Column('updated_by_id', sa.UUID(), nullable=True, comment='更新人 ID'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['parent_id'], ['requirement_documents.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_requirement_documents_parent_id'), 'requirement_documents', ['parent_id'], unique=False)
    op.create_index(op.f('ix_requirement_documents_project_id'), 'requirement_documents', ['project_id'], unique=False)
    op.create_table('test_files',
    sa.Column('name', sa.String(length=200), nullable=False, comment='展示名称,默认用原始文件名'),
    sa.Column('filename', sa.String(length=255), nullable=False, comment='原始文件名(含扩展名)'),
    sa.Column('file_path', sa.String(length=500), nullable=False, comment='本地磁盘存储路径'),
    sa.Column('file_size', sa.Integer(), nullable=False),
    sa.Column('content_type', sa.String(length=100), nullable=True, comment='MIME类型,发起multipart请求时用'),
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目ID,为空则为全局文件'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_test_files_project_id'), 'test_files', ['project_id'], unique=False)
    op.create_table('test_plans',
    sa.Column('name', sa.String(length=200), nullable=False, comment='计划名称'),
    sa.Column('description', sa.Text(), nullable=True, comment='计划描述'),
    sa.Column('plan_type', sa.String(length=20), nullable=False, comment='计划类型（api/ui/load/manual）'),
    sa.Column('status', sa.String(length=20), nullable=False, comment='计划状态'),
    sa.Column('trigger_type', sa.String(length=20), nullable=False, comment='触发方式'),
    sa.Column('cron_expression', sa.String(length=100), nullable=True, comment='定时任务表达式（Cron 格式）'),
    sa.Column('is_active', sa.Boolean(), nullable=False, comment='是否启用'),
    sa.Column('enable_self_healing', sa.Boolean(), server_default='false', nullable=False, comment='是否启用执行自愈: 计划内场景执行失败时是否级联触发场景级自愈,不单独实现算法'),
    sa.Column('environment_id', sa.UUID(), nullable=True, comment='执行环境 ID'),
    sa.Column('env_overrides', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='环境变量覆盖配置'),
    sa.Column('notify_config', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='通知配置（邮件/企业微信/钉钉/Webhook）'),
    sa.Column('concurrency', sa.Integer(), nullable=False, comment='并发数（VU 数量）'),
    sa.Column('duration_seconds', sa.Integer(), nullable=True, comment='持续时间（秒，仅压测有效）'),
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目 ID（可选，为空则为全局计划）'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.Column('created_by_id', sa.UUID(), nullable=True, comment='创建人 ID'),
    sa.Column('updated_by_id', sa.UUID(), nullable=True, comment='更新人 ID'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_test_plans_project_id'), 'test_plans', ['project_id'], unique=False)
    op.create_table('test_suites',
    sa.Column('name', sa.String(length=200), nullable=False, comment='集合名称'),
    sa.Column('code', sa.String(length=50), nullable=False, comment='集合编码（项目内唯一）'),
    sa.Column('description', sa.Text(), nullable=True, comment='集合描述'),
    sa.Column('suite_type', sa.String(length=20), nullable=False, comment='集合类型（api/ui/load）'),
    sa.Column('tags', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='标签列表'),
    sa.Column('environment_config', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='环境配置（base_url, mqtt_broker 等）'),
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目 ID'),
    sa.Column('created_by_id', sa.UUID(), nullable=True, comment='创建人 ID'),
    sa.Column('updated_by_id', sa.UUID(), nullable=True, comment='更新人 ID'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_test_suites_code'), 'test_suites', ['code'], unique=False)
    op.create_index(op.f('ix_test_suites_project_id'), 'test_suites', ['project_id'], unique=False)
    op.create_table('ui_test_steps',
    sa.Column('task_id', sa.UUID(), nullable=False),
    sa.Column('sequence', sa.Integer(), nullable=False, comment='步骤执行序号'),
    sa.Column('action', sa.String(length=50), nullable=False, comment='动作类型 (click, type, navigate, etc.)'),
    sa.Column('target', sa.String(length=500), nullable=True, comment='操作目标信息 (Selector/Element Text)'),
    sa.Column('value', sa.Text(), nullable=True, comment='输入内容/参数'),
    sa.Column('description', sa.Text(), nullable=True, comment='AI 对此步骤的推理描述'),
    sa.Column('screenshot_path', sa.String(length=500), nullable=True, comment='步骤执行后的截图路径'),
    sa.Column('status', sa.String(length=20), nullable=False, comment='步骤执行状态 (success/failed)'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['task_id'], ['ui_test_tasks.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_ui_test_steps_task_id'), 'ui_test_steps', ['task_id'], unique=False)
    op.create_table('versions',
    sa.Column('version_number', sa.String(length=50), nullable=False, comment='版本号'),
    sa.Column('version_name', sa.String(length=100), nullable=False, comment='版本名称'),
    sa.Column('product_name', sa.String(length=100), nullable=True, comment='关联产品'),
    sa.Column('project_manager', sa.String(length=50), nullable=True, comment='项目经理'),
    sa.Column('dev_manager', sa.String(length=50), nullable=True, comment='开发经理'),
    sa.Column('test_manager', sa.String(length=50), nullable=True, comment='测试经理'),
    sa.Column('status', sa.String(length=20), nullable=False, comment='版本状态: new(新建), in_progress(进行中), published(已发布)'),
    sa.Column('product_manager', sa.String(length=50), nullable=True, comment='产品经理'),
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目 ID'),
    sa.Column('created_by_id', sa.UUID(), nullable=False, comment='创建人 ID'),
    sa.Column('updated_by_id', sa.UUID(), nullable=True, comment='更新人 ID'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('ai_generated_cases',
    sa.Column('record_id', sa.UUID(), nullable=False),
    sa.Column('document_id', sa.UUID(), nullable=True, comment='关联的需求文档 ID'),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('priority', sa.String(length=10), nullable=False),
    sa.Column('precondition', sa.Text(), nullable=True),
    sa.Column('steps', sa.Text(), nullable=False),
    sa.Column('expected', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('module', sa.String(length=100), nullable=True),
    sa.Column('case_type', sa.String(length=50), nullable=True),
    sa.Column('sort_order', sa.Integer(), nullable=False, comment='排序索引，保证列表顺序与生成顺序一致'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['document_id'], ['requirement_documents.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['record_id'], ['ai_generation_records.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_ai_generated_cases_document_id'), 'ai_generated_cases', ['document_id'], unique=False)
    op.create_index(op.f('ix_ai_generated_cases_record_id'), 'ai_generated_cases', ['record_id'], unique=False)
    op.create_table('ai_review_records',
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目 ID'),
    sa.Column('status', sa.String(length=20), nullable=False, comment='任务状态: queuing / in_progress / completed / failed'),
    sa.Column('error_message', sa.Text(), nullable=True, comment='失败时的错误信息'),
    sa.Column('case_source', sa.String(length=20), nullable=False, comment='用例来源: ai_generated / case_library'),
    sa.Column('generation_record_id', sa.UUID(), nullable=True, comment='AI 生成记录 ID（AI 用例来源时）'),
    sa.Column('case_ids', sa.JSON(), nullable=False, comment='评审的用例 ID 列表'),
    sa.Column('case_count', sa.Integer(), nullable=False, comment='用例数'),
    sa.Column('document_id', sa.UUID(), nullable=True, comment='选择的需求文档 ID'),
    sa.Column('document_name', sa.String(length=300), nullable=True, comment='冗余存储文档名称'),
    sa.Column('uploaded_doc_name', sa.String(length=300), nullable=True, comment='上传的临时文档名称'),
    sa.Column('model_id', sa.String(length=100), nullable=True, comment='使用的 AI 模型 ID'),
    sa.Column('model_name', sa.String(length=100), nullable=True, comment='冗余存储模型名称'),
    sa.Column('score', sa.Integer(), nullable=False, comment='评审评分 (0-100)'),
    sa.Column('summary', sa.Text(), nullable=True, comment='评审总结'),
    sa.Column('review_items', sa.JSON(), nullable=False, comment='评审明细 [{category, title, description}]'),
    sa.Column('adoption_status', sa.String(length=20), nullable=False, comment='采纳状态: pending / adopted / rejected'),
    sa.Column('review_type', sa.String(length=50), nullable=False, comment='评审类型: functional / security / performance等'),
    sa.Column('prompt_id', sa.String(length=100), nullable=True, comment='使用的提示词模版 ID'),
    sa.Column('prompt_name', sa.String(length=200), nullable=True, comment='使用的提示词模版名称'),
    sa.Column('case_set_name', sa.String(length=200), nullable=True, comment='评审的用例集名称'),
    sa.Column('document_deleted', sa.Boolean(), nullable=False, comment='关联文档是否已被删除'),
    sa.Column('cases_deleted', sa.Boolean(), nullable=False, comment='关联用例是否有被删除的'),
    sa.Column('created_by_id', sa.UUID(), nullable=True),
    sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True, comment='评审完成时间'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['document_id'], ['requirement_documents.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['generation_record_id'], ['ai_generation_records.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_ai_review_records_model_id'), 'ai_review_records', ['model_id'], unique=False)
    op.create_index(op.f('ix_ai_review_records_project_id'), 'ai_review_records', ['project_id'], unique=False)
    op.create_index(op.f('ix_ai_review_records_status'), 'ai_review_records', ['status'], unique=False)
    op.create_table('api_generation_tasks',
    sa.Column('document_id', sa.UUID(), nullable=True, comment='来源文档ID(api_documents)'),
    sa.Column('source_type', sa.VARCHAR(length=20), nullable=False, comment='生成来源: doc/spec/apifox'),
    sa.Column('model_id', sa.UUID(), nullable=True, comment='使用的AI模型配置ID'),
    sa.Column('selected_interfaces', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='解析出并勾选用于生成的接口子集'),
    sa.Column('case_type_filter', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='用例类型过滤: positive/negative/boundary/exception'),
    sa.Column('count_range', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='各类型数量上下限配置,可选,不填则AI自由裁量'),
    sa.Column('status', sa.VARCHAR(length=20), nullable=False, comment='任务状态'),
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目ID'),
    sa.Column('error_message', sa.Text(), nullable=True, comment='任务失败时的错误信息'),
    sa.Column('progress', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='逐接口生成进度: {total, items:[{index,name,status,case_count?,error?}]}'),
    sa.Column('prompt_id', sa.String(length=64), nullable=True, comment='使用的提示词模板ID'),
    sa.Column('model_name', sa.String(length=200), nullable=True, comment='AI模型名称快照(创建时落定,模型改名/删除后仍可展示)'),
    sa.Column('prompt_name', sa.String(length=200), nullable=True, comment='提示词模板名称快照(创建时落定)'),
    sa.Column('document_name', sa.String(length=200), nullable=True, comment='来源文档名称快照(创建时落定)'),
    sa.Column('include_public_rules', sa.Boolean(), nullable=False, comment='是否叠加应用标记为公共(is_public=true)的解析规则,与 project_id 的项目专属规则可同时生效'),
    sa.Column('concurrency', sa.Integer(), nullable=False, comment='本任务并发处理的接口数上限(1-5,由用户在生成向导第4步选择)'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('created_by_id', sa.UUID(), nullable=True, comment='创建人 ID'),
    sa.Column('updated_by_id', sa.UUID(), nullable=True, comment='更新人 ID'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['document_id'], ['api_documents.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['model_id'], ['ai_model_configs.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_api_generation_tasks_document_id'), 'api_generation_tasks', ['document_id'], unique=False)
    op.create_index(op.f('ix_api_generation_tasks_project_id'), 'api_generation_tasks', ['project_id'], unique=False)
    op.create_table('defects',
    sa.Column('defect_num', sa.String(length=50), nullable=True, comment='业务缺陷编号 (DTS202604110001)'),
    sa.Column('project_id', sa.UUID(), nullable=False, comment='所属项目'),
    sa.Column('module_id', sa.UUID(), nullable=True, comment='所属缺陷模块（用于度量统计）'),
    sa.Column('title', sa.String(length=500), nullable=False, comment='缺陷标题'),
    sa.Column('description', sa.Text(), nullable=True, comment='缺陷详情'),
    sa.Column('status', sa.String(length=50), nullable=False, comment='当前状态'),
    sa.Column('severity', sa.String(length=20), nullable=False, comment='严重级别（对应 DefectSeverity 名称）'),
    sa.Column('reporter_id', sa.UUID(), nullable=True, comment='报告人（创建人）'),
    sa.Column('affected_version_id', sa.UUID(), nullable=True, comment='影响版本'),
    sa.Column('fix_version_id', sa.UUID(), nullable=True, comment='修复版本'),
    sa.Column('attachments', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='附件列表（存储 URL）'),
    sa.Column('root_cause', sa.Text(), nullable=True, comment='问题原因'),
    sa.Column('commit_records', sa.Text(), nullable=True, comment='代码提交记录'),
    sa.Column('fix_suggestion', sa.Text(), nullable=True, comment='修复方法及测试建议'),
    sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True, comment='修复完成时间（用于统计折线图）'),
    sa.Column('custom_data', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment="自定义字段数据（如 {'重现概率': '必现'}）"),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['affected_version_id'], ['versions.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['fix_version_id'], ['versions.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['module_id'], ['defect_modules.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['reporter_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_defects_defect_num'), 'defects', ['defect_num'], unique=True)
    op.create_index(op.f('ix_defects_module_id'), 'defects', ['module_id'], unique=False)
    op.create_index(op.f('ix_defects_project_id'), 'defects', ['project_id'], unique=False)
    op.create_index('ix_defects_project_module', 'defects', ['project_id', 'module_id'], unique=False)
    op.create_index('ix_defects_project_status', 'defects', ['project_id', 'status'], unique=False)
    op.create_index(op.f('ix_defects_status'), 'defects', ['status'], unique=False)
    op.create_table('environment_certificates',
    sa.Column('environment_id', sa.UUID(), nullable=False, comment='所属环境 ID'),
    sa.Column('variable_key', sa.String(length=255), nullable=False, comment='证书变量名，用户自定义，如 e2ee_cert_primary'),
    sa.Column('filename', sa.String(length=255), nullable=False, comment='证书文件名'),
    sa.Column('content', sa.Text(), nullable=False, comment='PEM 证书内容，明文存储'),
    sa.Column('is_default', sa.Boolean(), nullable=False, comment='在同一 (environment_id, variable_key) 分组内是否为默认证书'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.ForeignKeyConstraint(['environment_id'], ['environments.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_environment_certificates_environment_id'), 'environment_certificates', ['environment_id'], unique=False)
    op.create_index(op.f('ix_environment_certificates_variable_key'), 'environment_certificates', ['variable_key'], unique=False)
    op.create_table('environment_variables',
    sa.Column('environment_id', sa.UUID(), nullable=False, comment='所属环境 ID'),
    sa.Column('key', sa.String(length=255), nullable=False, comment='变量键'),
    sa.Column('value', sa.Text(), nullable=False, comment='变量值'),
    sa.Column('description', sa.Text(), nullable=True, comment='变量描述'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['environment_id'], ['environments.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('environment_id', 'key', name='uq_environment_variables_env_key')
    )
    op.create_index(op.f('ix_environment_variables_key'), 'environment_variables', ['key'], unique=False)
    op.create_table('plan_items',
    sa.Column('plan_id', sa.UUID(), nullable=False, comment='所属测试计划 ID'),
    sa.Column('item_type', sa.String(length=20), nullable=False, comment='计划项类型: scenario/single_api'),
    sa.Column('item_id', sa.UUID(), nullable=False, comment='具体项 ID (ScenarioID 或 ApiAssetID)'),
    sa.Column('order_index', sa.Integer(), nullable=False, comment='执行顺序'),
    sa.Column('is_enabled', sa.Boolean(), nullable=False, comment='是否启用'),
    sa.Column('override_variables', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='计划项级别的变量覆盖'),
    sa.Column('execution_mode', sa.String(length=20), nullable=False, comment='执行模式: inherit/serial/parallel'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['plan_id'], ['test_plans.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_plan_items_item_id'), 'plan_items', ['item_id'], unique=False)
    op.create_index(op.f('ix_plan_items_plan_id'), 'plan_items', ['plan_id'], unique=False)
    op.create_table('scheduled_tasks',
    sa.Column('name', sa.String(length=200), nullable=False, comment='任务名称'),
    sa.Column('description', sa.Text(), nullable=True, comment='任务描述'),
    sa.Column('plan_id', sa.UUID(), nullable=False, comment='绑定的测试计划 ID'),
    sa.Column('environment_id', sa.UUID(), nullable=True, comment='运行环境 ID'),
    sa.Column('cron_expression', sa.String(length=100), nullable=False, comment="Cron 表达式 (如 '0 22 * * *')"),
    sa.Column('is_active', sa.Boolean(), nullable=False, comment='是否启用'),
    sa.Column('last_run_at', sa.DateTime(timezone=True), nullable=True, comment='上次执行时间'),
    sa.Column('last_run_env_name', sa.String(length=100), nullable=True, comment='上次执行使用的环境名称'),
    sa.Column('next_run_at', sa.DateTime(timezone=True), nullable=True, comment='下次执行时间'),
    sa.Column('notification_config', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='通知配置: {on_success, on_failure, channels: [{type, webhook_url}]}'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.Column('created_by_id', sa.UUID(), nullable=True, comment='创建人 ID'),
    sa.Column('updated_by_id', sa.UUID(), nullable=True, comment='更新人 ID'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['environment_id'], ['environments.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['plan_id'], ['test_plans.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_scheduled_tasks_environment_id'), 'scheduled_tasks', ['environment_id'], unique=False)
    op.create_index(op.f('ix_scheduled_tasks_plan_id'), 'scheduled_tasks', ['plan_id'], unique=False)
    op.create_table('suite_versions',
    sa.Column('suite_id', sa.UUID(), nullable=False),
    sa.Column('version_id', sa.UUID(), nullable=False),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['suite_id'], ['execution_suites.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['version_id'], ['versions.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('suite_id', 'version_id', 'id')
    )
    op.create_table('test_cases',
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目 ID'),
    sa.Column('case_number', sa.String(length=50), nullable=False, comment='用例编号 (6位，项目内唯一，如: TC0001)'),
    sa.Column('title', sa.String(length=200), nullable=False, comment='用例标题'),
    sa.Column('document_id', sa.UUID(), nullable=True, comment='所属需求文档 ID'),
    sa.Column('precondition', sa.Text(), nullable=True, comment='前置条件'),
    sa.Column('steps', sa.Text(), nullable=False, comment='操作步骤 (支持富文本/HTML)'),
    sa.Column('expected_result', sa.Text(), nullable=False, comment='期望结果 (支持富文本/HTML)'),
    sa.Column('priority', sa.String(length=10), nullable=False, comment='优先级'),
    sa.Column('status', sa.String(length=50), nullable=False, comment='用例状态 (关联配置表)'),
    sa.Column('module', sa.String(length=100), nullable=True, comment='所属模块 (关联配置表)'),
    sa.Column('case_type', sa.String(length=50), nullable=True, comment='用例类型 (功能测试/异常测试/安全测试/性能测试)'),
    sa.Column('created_by_id', sa.UUID(), nullable=False, comment='创建人 ID'),
    sa.Column('updated_by_id', sa.UUID(), nullable=True, comment='更新人 ID'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['document_id'], ['requirement_documents.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_test_cases_case_number'), 'test_cases', ['case_number'], unique=False)
    op.create_index(op.f('ix_test_cases_document_id'), 'test_cases', ['document_id'], unique=False)
    op.create_index(op.f('ix_test_cases_project_id'), 'test_cases', ['project_id'], unique=False)
    op.create_table('test_scenarios',
    sa.Column('name', sa.String(length=200), nullable=False, comment='场景名称'),
    sa.Column('description', sa.Text(), nullable=True, comment='场景描述'),
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目 ID（为空则为全局公共场景）'),
    sa.Column('module_id', sa.UUID(), nullable=True, comment='所属模块树节点 ID'),
    sa.Column('suite_id', sa.UUID(), nullable=True, comment='所属测试集合 ID'),
    sa.Column('order_index', sa.Integer(), nullable=False, comment='排序索引'),
    sa.Column('status', sa.String(length=20), nullable=False, comment='场景状态'),
    sa.Column('timeout_seconds', sa.Integer(), nullable=False, comment='超时时间（秒）'),
    sa.Column('retry_count', sa.Integer(), nullable=False, comment='失败重试次数'),
    sa.Column('continue_on_failure', sa.Boolean(), nullable=False, comment='失败是否继续执行后续步骤'),
    sa.Column('category', sa.String(length=20), server_default='api', nullable=False, comment='场景类别: api/ui'),
    sa.Column('is_perf_test', sa.Boolean(), nullable=False, comment='是否为性能压测模式'),
    sa.Column('concurrency_count', sa.Integer(), nullable=False, comment='并发数（压力测试时有效）'),
    sa.Column('perf_iteration_count', sa.Integer(), nullable=False, comment="总迭代次数（压力测试时有效，仅 perf_stop_mode='iterations' 时生效）"),
    sa.Column('perf_stop_mode', sa.String(length=20), nullable=False, comment='压测停止条件(二选一): iterations(按迭代数)/duration(按时长)'),
    sa.Column('ramp_up_seconds', sa.Integer(), nullable=False, comment='渐进加压秒数,按迭代数模式下前端强制为0(瞬间拉满并发)'),
    sa.Column('duration_seconds', sa.Integer(), nullable=True, comment="压测持续时间(秒),仅 perf_stop_mode='duration' 时生效"),
    sa.Column('perf_mode', sa.String(length=20), server_default='link', nullable=False, comment='压测模式: link(链路混合压测)/individual(独立单接口依次压测)'),
    sa.Column('enable_self_healing', sa.Boolean(), server_default='false', nullable=False, comment='是否启用执行自愈: 场景执行失败时是否允许AI诊断并生成候选补丁'),
    sa.Column('self_healing_model_id', sa.UUID(), nullable=True, comment="执行自愈用的AI模型:开启enable_self_healing时必须绑定,避免'开了自愈却没有可用模型'这种执行时才发现、只在后台日志里静默跳过的半吊子状态"),
    sa.Column('self_healing_prompt_content', sa.Text(), nullable=True, comment='执行自愈用的自定义提示词内容(场景设置里预览/编辑过的),为空则用系统默认type=self_healing_diagnose模板(跟随模板后续更新,不用每个场景各自维护一份)'),
    sa.Column('data_table', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="数据驱动表: [{user:'a',pwd:'1'}, ...]"),
    sa.Column('data_source_type', sa.String(length=20), nullable=False, comment='数据驱动来源类型'),
    sa.Column('setup_hooks', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='Setup 前置步骤配置'),
    sa.Column('teardown_hooks', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='Teardown 后置步骤配置'),
    sa.Column('variables', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='场景级变量定义'),
    sa.Column('tags', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='标签数组'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.Column('created_by_id', sa.UUID(), nullable=True, comment='创建人 ID'),
    sa.Column('updated_by_id', sa.UUID(), nullable=True, comment='更新人 ID'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['module_id'], ['api_modules.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['self_healing_model_id'], ['ai_model_configs.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['suite_id'], ['test_suites.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_test_scenarios_module_id'), 'test_scenarios', ['module_id'], unique=False)
    op.create_index(op.f('ix_test_scenarios_project_id'), 'test_scenarios', ['project_id'], unique=False)
    op.create_index(op.f('ix_test_scenarios_suite_id'), 'test_scenarios', ['suite_id'], unique=False)
    op.create_table('ui_elements',
    sa.Column('name', sa.String(length=200), nullable=False, comment='元素名称'),
    sa.Column('description', sa.Text(), nullable=True, comment='元素语义描述/AI 提示词参考'),
    sa.Column('module_id', sa.UUID(), nullable=True, comment='所属模块（复用 API 模块树）'),
    sa.Column('page_url', sa.String(length=500), nullable=True, comment='推荐页面 URL'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.Column('created_by_id', sa.UUID(), nullable=True, comment='创建人 ID'),
    sa.Column('updated_by_id', sa.UUID(), nullable=True, comment='更新人 ID'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['module_id'], ['api_modules.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_ui_elements_module_id'), 'ui_elements', ['module_id'], unique=False)
    op.create_table('case_execution_records',
    sa.Column('suite_id', sa.UUID(), nullable=False, comment='所属测试套件 ID'),
    sa.Column('case_id', sa.UUID(), nullable=False, comment='测试用例 ID'),
    sa.Column('result', sa.String(length=20), nullable=False, comment='执行结果'),
    sa.Column('executor_id', sa.UUID(), nullable=False, comment='执行人 ID'),
    sa.Column('executed_at', sa.DateTime(timezone=True), nullable=False, comment='执行时间'),
    sa.Column('duration_ms', sa.Integer(), nullable=True, comment='执行耗时(毫秒)'),
    sa.Column('comments', sa.Text(), nullable=True, comment='备注说明'),
    sa.Column('attachments', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='附件信息(截图、日志文件路径等)'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['case_id'], ['test_cases.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['executor_id'], ['users.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['suite_id'], ['execution_suites.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_case_execution_records_case_id'), 'case_execution_records', ['case_id'], unique=False)
    op.create_index(op.f('ix_case_execution_records_suite_id'), 'case_execution_records', ['suite_id'], unique=False)
    op.create_table('defect_assignees',
    sa.Column('defect_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['defect_id'], ['defects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('defect_id', 'user_id')
    )
    op.create_table('defect_comments',
    sa.Column('id', sa.UUID(), nullable=False, comment='主键'),
    sa.Column('defect_id', sa.UUID(), nullable=False, comment='关联缺陷'),
    sa.Column('user_id', sa.UUID(), nullable=True, comment='发表人'),
    sa.Column('content', sa.Text(), nullable=False, comment='评论内容（支持富文本）'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['defect_id'], ['defects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_defect_comments_defect_id'), 'defect_comments', ['defect_id'], unique=False)
    op.create_table('defect_developers',
    sa.Column('defect_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['defect_id'], ['defects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('defect_id', 'user_id')
    )
    op.create_table('defect_histories',
    sa.Column('id', sa.UUID(), nullable=False, comment='主键'),
    sa.Column('defect_id', sa.UUID(), nullable=False, comment='关联缺陷'),
    sa.Column('operator_id', sa.UUID(), nullable=True, comment='操作人'),
    sa.Column('from_status', sa.String(length=50), nullable=True, comment='变更前状态'),
    sa.Column('to_status', sa.String(length=50), nullable=False, comment='变更后状态'),
    sa.Column('comment', sa.Text(), nullable=True, comment='操作备注'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['defect_id'], ['defects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['operator_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_defect_histories_defect_id'), 'defect_histories', ['defect_id'], unique=False)
    op.create_table('defect_product_managers',
    sa.Column('defect_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['defect_id'], ['defects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('defect_id', 'user_id')
    )
    op.create_table('defect_project_managers',
    sa.Column('defect_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['defect_id'], ['defects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('defect_id', 'user_id')
    )
    op.create_table('defect_testers',
    sa.Column('defect_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['defect_id'], ['defects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('defect_id', 'user_id')
    )
    op.create_table('suite_cases',
    sa.Column('suite_id', sa.UUID(), nullable=False, comment='测试套件 ID'),
    sa.Column('case_id', sa.UUID(), nullable=False, comment='测试用例 ID'),
    sa.Column('execution_status', sa.String(length=20), nullable=False, comment='执行状态'),
    sa.Column('assignee_id', sa.UUID(), nullable=True, comment='执行责任人 ID'),
    sa.Column('executed_at', sa.DateTime(timezone=True), nullable=True, comment='执行时间'),
    sa.Column('bug_url', sa.String(length=500), nullable=True, comment='关联 Bug 地址'),
    sa.Column('remarks', sa.Text(), nullable=True, comment='执行备注'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['assignee_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['case_id'], ['test_cases.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['suite_id'], ['execution_suites.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_suite_cases_case_id'), 'suite_cases', ['case_id'], unique=False)
    op.create_index(op.f('ix_suite_cases_suite_id'), 'suite_cases', ['suite_id'], unique=False)
    op.create_table('test_executions',
    sa.Column('execution_number', sa.Integer(), nullable=True, comment='执行编号（Plan 内自增）'),
    sa.Column('status', sa.String(length=20), nullable=False, comment='执行状态'),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True, comment='开始时间'),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True, comment='结束时间'),
    sa.Column('duration_ms', sa.Integer(), nullable=True, comment='执行耗时（毫秒）'),
    sa.Column('agent_id', sa.UUID(), nullable=True, comment='执行 Agent ID'),
    sa.Column('agent_name', sa.String(length=100), nullable=True, comment='执行 Agent 名称'),
    sa.Column('trigger_by', sa.String(length=100), nullable=True, comment='触发者（用户 ID 或 scheduler/ci）'),
    sa.Column('trigger_source', sa.String(length=50), nullable=True, comment='触发来源（manual/scheduled/ci）'),
    sa.Column('scheduled_task_id', sa.UUID(), nullable=True, comment='关联的定时任务 ID'),
    sa.Column('total_steps', sa.Integer(), nullable=False, comment='总步骤数'),
    sa.Column('passed_steps', sa.Integer(), nullable=False, comment='通过步骤数'),
    sa.Column('failed_steps', sa.Integer(), nullable=False, comment='失败步骤数'),
    sa.Column('skipped_steps', sa.Integer(), nullable=False, comment='跳过步骤数'),
    sa.Column('total_scenarios', sa.Integer(), nullable=False, comment='总场景数'),
    sa.Column('passed_scenarios', sa.Integer(), nullable=False, comment='通过场景数'),
    sa.Column('failed_scenarios', sa.Integer(), nullable=False, comment='失败场景数'),
    sa.Column('test_mode', sa.String(length=20), nullable=False, comment='执行模式快照: normal/data_driven/perf_test'),
    sa.Column('avg_iteration_duration_ms', sa.Integer(), nullable=True, comment='各迭代平均耗时(毫秒),压测模式下用于展示平均响应时间'),
    sa.Column('report_data', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='执行报告数据'),
    sa.Column('error_message', sa.Text(), nullable=True, comment='错误信息'),
    sa.Column('error_stack', sa.Text(), nullable=True, comment='错误堆栈'),
    sa.Column('environment_snapshot', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='执行时的环境配置快照'),
    sa.Column('plan_id', sa.UUID(), nullable=True, comment='所属测试计划 ID'),
    sa.Column('environment_id', sa.UUID(), nullable=True, comment='执行环境 ID'),
    sa.Column('scenario_id', sa.UUID(), nullable=True, comment='关联测试场景 ID'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['environment_id'], ['environments.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['plan_id'], ['test_plans.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['scenario_id'], ['test_scenarios.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['scheduled_task_id'], ['scheduled_tasks.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_test_executions_agent_id'), 'test_executions', ['agent_id'], unique=False)
    op.create_index(op.f('ix_test_executions_environment_id'), 'test_executions', ['environment_id'], unique=False)
    op.create_index(op.f('ix_test_executions_plan_id'), 'test_executions', ['plan_id'], unique=False)
    op.create_index(op.f('ix_test_executions_scenario_id'), 'test_executions', ['scenario_id'], unique=False)
    op.create_index(op.f('ix_test_executions_status'), 'test_executions', ['status'], unique=False)
    op.create_table('ui_element_locators',
    sa.Column('element_id', sa.UUID(), nullable=False),
    sa.Column('type', sa.String(length=30), nullable=False, comment='定位类型'),
    sa.Column('value', sa.Text(), nullable=False, comment='定位值（内容）'),
    sa.Column('priority', sa.Integer(), nullable=False, comment='优先级（越大越优先）'),
    sa.Column('confidence', sa.Float(), nullable=True, comment='可信度（AI 自动维护）'),
    sa.Column('last_success_at', sa.String(length=100), nullable=True, comment='最近一次定位成功的时间记录'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['element_id'], ['ui_elements.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_ui_element_locators_element_id'), 'ui_element_locators', ['element_id'], unique=False)
    op.create_table('ai_reports',
    sa.Column('execution_id', sa.UUID(), nullable=False, comment='对应的执行记录 ID'),
    sa.Column('status', sa.String(length=20), nullable=False, comment='生成状态: pending/generating/completed/failed'),
    sa.Column('file_path', sa.String(length=500), nullable=True, comment='生成成功后的 HTML 文件路径'),
    sa.Column('error_message', sa.Text(), nullable=True, comment='生成失败时的错误信息'),
    sa.Column('share_token', sa.String(length=64), nullable=True, comment='免登录分享 token，为空表示未分享/已撤销'),
    sa.Column('started_at', sa.DateTime(), nullable=True, comment='开始生成时间'),
    sa.Column('finished_at', sa.DateTime(), nullable=True, comment='生成结束时间(成功或失败)'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['execution_id'], ['test_executions.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_ai_reports_execution_id'), 'ai_reports', ['execution_id'], unique=True)
    op.create_index(op.f('ix_ai_reports_share_token'), 'ai_reports', ['share_token'], unique=True)
    op.create_table('scenario_executions',
    sa.Column('execution_id', sa.UUID(), nullable=False),
    sa.Column('scenario_id', sa.UUID(), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('scenario_name', sa.String(length=200), nullable=True, comment='记录执行时的场景名称 (适配单接口或动态场景)'),
    sa.Column('order_index', sa.Integer(), nullable=False, comment='执行顺序索引'),
    sa.Column('duration_ms', sa.Integer(), nullable=True),
    sa.Column('iteration_count', sa.Integer(), nullable=False, comment='数据驱动循环次数'),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['execution_id'], ['test_executions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['scenario_id'], ['test_scenarios.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_scenario_executions_execution_id'), 'scenario_executions', ['execution_id'], unique=False)
    op.create_index(op.f('ix_scenario_executions_scenario_id'), 'scenario_executions', ['scenario_id'], unique=False)
    op.create_table('self_healing_attempts',
    sa.Column('execution_id', sa.UUID(), nullable=False, comment='对应的执行记录 ID'),
    sa.Column('round_no', sa.Integer(), nullable=False, comment='第几轮尝试(同一执行可能多轮诊断)'),
    sa.Column('target_step_ids', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='本次尝试覆盖的所有失败 step_id(字符串UUID列表)，批量诊断时可能不止一个'),
    sa.Column('is_batch', sa.Boolean(), server_default='false', nullable=False, comment="是否由'批量AI诊断'触发(覆盖本次执行所有失败步骤);false表示'单独诊断'某个/某几个指定步骤。前端按这个字段区分展示范围,不能靠target_step_ids数量猜(单独诊断也可能一次选中多个步骤,批量诊断在只有1个失败时target_step_ids长度也可能是1,数量本身不能唯一确定诊断范围)"),
    sa.Column('failure_type', sa.String(length=20), nullable=False, comment='失败分类: server_bug/env_issue/platform_case/platform_data/unknown'),
    sa.Column('patch_json', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='AI提出的候选补丁，{step_id: patch}结构，每个patch含field/target/new_value/reason等证据'),
    sa.Column('verify_result', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='沙盒验证结果：补丁后断言/提取器是否通过 + no-regression对比(原通过步骤是否仍通过)'),
    sa.Column('status', sa.String(length=20), nullable=False, comment='pending(待诊断)/verified(沙盒验证通过待人工审批)/partially_applied(批量诊断里部分步骤已单条合并,还有步骤未合并)/applied(已全部合并)/rejected(已拒绝)/rolled_back(已回滚)'),
    sa.Column('merged_step_ids', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='批量诊断时支持逐条合并:已经单独合并进TestStep的step_id列表。当这个集合覆盖了所有带补丁的目标step时status才置为applied,否则是partially_applied'),
    sa.Column('synced_asset_ids', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment="用户显式点击'同步到资产库'后同步过的 ApiAsset id 列表，默认空数组(未同步)"),
    sa.Column('revalidation_execution_id', sa.UUID(), nullable=True, comment='合并后触发的局部重跑验证产生的新执行记录ID，不影响原始失败的执行记录'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['execution_id'], ['test_executions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['revalidation_execution_id'], ['test_executions.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_self_healing_attempts_execution_id'), 'self_healing_attempts', ['execution_id'], unique=False)
    op.create_table('ai_patch_decisions',
    sa.Column('attempt_id', sa.UUID(), nullable=False, comment='对应的自愈尝试 ID'),
    sa.Column('patch_key', sa.String(length=255), nullable=False, comment='补丁内容特征hash，用于跨会话拒绝集去重'),
    sa.Column('decision', sa.String(length=20), nullable=False, comment='accepted/rejected'),
    sa.Column('decided_by_id', sa.UUID(), nullable=True, comment='审批人'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['attempt_id'], ['self_healing_attempts.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['decided_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_ai_patch_decisions_attempt_id'), 'ai_patch_decisions', ['attempt_id'], unique=False)
    op.create_index(op.f('ix_ai_patch_decisions_patch_key'), 'ai_patch_decisions', ['patch_key'], unique=False)
    op.create_table('iteration_executions',
    sa.Column('scenario_execution_id', sa.UUID(), nullable=False),
    sa.Column('iteration_index', sa.Integer(), nullable=False, comment='第几次循环 (0-based)'),
    sa.Column('data_row', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='当前循环注入的数据行'),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('duration_ms', sa.Integer(), nullable=True),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['scenario_execution_id'], ['scenario_executions.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_iteration_executions_scenario_execution_id'), 'iteration_executions', ['scenario_execution_id'], unique=False)
    op.create_table('scenario_revisions',
    sa.Column('scenario_id', sa.UUID(), nullable=False, comment='所属场景 ID'),
    sa.Column('revision_number', sa.Integer(), nullable=False, comment='该场景的版本号，从1递增'),
    sa.Column('config_snapshot', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='TestScenario本身列 + 所有关联TestStep配置的完整快照'),
    sa.Column('source_type', sa.String(length=20), nullable=False, comment='manual_edit/ai_self_healing/import'),
    sa.Column('source_attempt_id', sa.UUID(), nullable=True, comment='若来源是AI自愈补丁，关联对应的尝试记录'),
    sa.Column('change_summary', sa.Text(), nullable=True, comment='本次变更摘要，人工可读'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['scenario_id'], ['test_scenarios.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['source_attempt_id'], ['self_healing_attempts.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_scenario_revisions_scenario_id'), 'scenario_revisions', ['scenario_id'], unique=False)
    op.create_table('api_assets',
    sa.Column('name', sa.String(length=200), nullable=False, comment='接口名称'),
    sa.Column('case_name', sa.String(length=255), nullable=True, comment='用例名称,区分同一个接口下多条采纳的用例(正向/反向/边界/异常等),接口名称本身不受影响'),
    sa.Column('case_type', sa.String(length=20), nullable=True, comment='用例类型: positive/negative/boundary/exception,采纳AI生成用例时带过来,手工创建的接口没有这个值'),
    sa.Column('protocol_type', sa.Enum('HTTP', 'MQTT', 'WEBSOCKET', name='protocol_type_kw'), nullable=False, comment='协议类型: http/mqtt/websocket'),
    sa.Column('project_id', sa.UUID(), nullable=True, comment='所属项目ID，为空则为全局资产'),
    sa.Column('module_id', sa.UUID(), nullable=True, comment='所属模块ID'),
    sa.Column('config', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='完整的请求配置 (URL/method/headers/body 等)'),
    sa.Column('description', sa.Text(), nullable=True, comment='描述说明'),
    sa.Column('tags', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='标签数组'),
    sa.Column('source_generation_id', sa.UUID(), nullable=True, comment='AI生成采纳溯源:回指生成记录(api_generated_cases)'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.Column('created_by_id', sa.UUID(), nullable=True, comment='创建人 ID'),
    sa.Column('updated_by_id', sa.UUID(), nullable=True, comment='更新人 ID'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['module_id'], ['api_modules.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_api_assets_module_id'), 'api_assets', ['module_id'], unique=False)
    op.create_index(op.f('ix_api_assets_project_id'), 'api_assets', ['project_id'], unique=False)
    op.create_index(op.f('ix_api_assets_source_generation_id'), 'api_assets', ['source_generation_id'], unique=False)
    op.create_table('api_generated_cases',
    sa.Column('task_id', sa.UUID(), nullable=False, comment='所属生成任务ID'),
    sa.Column('interface_name', sa.String(length=200), nullable=False, comment='接口名称'),
    sa.Column('module', sa.String(length=100), nullable=True, comment="所属模块(来自源接口的文档解析分类,如'个人中心模块'),采纳时用于归类/新建 ApiModule"),
    sa.Column('title', sa.String(length=255), nullable=True, comment='用例标题(AI生成,如"批量新建-单个文件夹-基础字段")'),
    sa.Column('description', sa.Text(), nullable=True, comment='用例描述(AI生成)'),
    sa.Column('method', sa.String(length=10), nullable=True, comment='HTTP方法'),
    sa.Column('url', sa.String(length=500), nullable=True, comment='请求路径'),
    sa.Column('request', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='请求配置(headers/params/body)'),
    sa.Column('assertions', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment="断言配置,元素形如{field, operator, expected},与ApiAsset.config['assertions']同构,采纳时可直接搬运"),
    sa.Column('extractors', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment="提取配置,元素形如{name, source, expression, type},与ApiAsset.config['extractors']同构(注意:字段名是extractors不是extracts,采纳/调试/执行引擎统一按这个key读取,不要写错)"),
    sa.Column('pre_script', sa.Text(), nullable=True, comment="前置脚本(Python),用于计算时间戳/nonce/签名等动态请求头。采纳为接口资产时写入 ApiAsset.config['pre_script'],同步测试步骤时自动落到 TestStep.pre_script"),
    sa.Column('case_type', sa.VARCHAR(length=20), nullable=False, comment='用例类型: positive/negative/boundary/exception'),
    sa.Column('dependency_hint', sa.String(length=50), nullable=True, comment='场景依赖预判标记,阶段一暂不使用,预留给阶段六场景生成验证'),
    sa.Column('status', sa.VARCHAR(length=20), nullable=False, comment='状态: pending/accepted/rejected'),
    sa.Column('debug_execution_ids', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='调试试跑关联的execution_id列表'),
    sa.Column('source_asset_id', sa.UUID(), nullable=True, comment='采纳后回填的资产ID'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['source_asset_id'], ['api_assets.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['task_id'], ['api_generation_tasks.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_api_generated_cases_task_id'), 'api_generated_cases', ['task_id'], unique=False)
    op.create_table('test_steps',
    sa.Column('name', sa.String(length=200), nullable=False, comment='步骤名称'),
    sa.Column('description', sa.Text(), nullable=True, comment='步骤描述'),
    sa.Column('order_index', sa.Integer(), nullable=False, comment='执行顺序索引'),
    sa.Column('is_enabled', sa.Boolean(), nullable=False, comment='是否启用'),
    sa.Column('step_type', sa.String(length=30), nullable=False, comment='步骤类型（http/mqtt_publish/mqtt_subscribe/wait/script 等）'),
    sa.Column('step_config', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='步骤配置（结构因 step_type 而异）'),
    sa.Column('extractors', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='变量提取器配置列表'),
    sa.Column('assertions', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='断言配置列表'),
    sa.Column('pre_script', sa.Text(), nullable=True, comment='前置脚本（Python）'),
    sa.Column('post_script', sa.Text(), nullable=True, comment='后置脚本（Python）'),
    sa.Column('timeout_seconds', sa.Integer(), nullable=False, comment='步骤超时时间（秒）'),
    sa.Column('retry_count', sa.Integer(), nullable=False, comment='失败重试次数'),
    sa.Column('continue_on_failure', sa.Boolean(), nullable=False, comment='失败是否继续执行'),
    sa.Column('is_run_once', sa.Boolean(), nullable=False, comment='是否仅执行一次（不受 DDT 或并发循环影响）'),
    sa.Column('scenario_id', sa.UUID(), nullable=False, comment='所属测试场景 ID'),
    sa.Column('asset_id', sa.UUID(), nullable=True, comment='来源资产 ID'),
    sa.Column('element_id', sa.UUID(), nullable=True, comment='关联的 UI 元素 ID'),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.ForeignKeyConstraint(['asset_id'], ['api_assets.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['element_id'], ['ui_elements.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['scenario_id'], ['test_scenarios.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_test_steps_asset_id'), 'test_steps', ['asset_id'], unique=False)
    op.create_index(op.f('ix_test_steps_element_id'), 'test_steps', ['element_id'], unique=False)
    op.create_index(op.f('ix_test_steps_scenario_id'), 'test_steps', ['scenario_id'], unique=False)
    op.create_index(op.f('ix_test_steps_step_type'), 'test_steps', ['step_type'], unique=False)
    op.create_table('step_executions',
    sa.Column('iteration_execution_id', sa.UUID(), nullable=False),
    sa.Column('step_id', sa.UUID(), nullable=True),
    sa.Column('step_name', sa.String(length=200), nullable=False),
    sa.Column('step_type', sa.String(length=50), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('duration_ms', sa.Integer(), nullable=True),
    sa.Column('request_data', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='实际请求数据'),
    sa.Column('response_data', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='实际响应数据'),
    sa.Column('extracted_vars', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='本步提取的变量'),
    sa.Column('assertions_result', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='断言结果列表'),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['iteration_execution_id'], ['iteration_executions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['step_id'], ['test_steps.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_step_executions_iteration_execution_id'), 'step_executions', ['iteration_execution_id'], unique=False)
    op.create_index(op.f('ix_step_executions_step_id'), 'step_executions', ['step_id'], unique=False)
    """Upgrade schema."""
    # 处理 api_assets / api_generated_cases 之间的循环外键引用：先建表，再补外键
    op.create_foreign_key('fk_api_assets_source_generation_id_api_generated_cases', 'api_assets', 'api_generated_cases', ['source_generation_id'], ['id'], ondelete='SET NULL')
    # ### end Alembic commands ###


def downgrade() -> None:
    """Downgrade schema."""
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index(op.f('ix_step_executions_step_id'), table_name='step_executions')
    op.drop_index(op.f('ix_step_executions_iteration_execution_id'), table_name='step_executions')
    op.drop_table('step_executions')
    op.drop_index(op.f('ix_scenario_revisions_scenario_id'), table_name='scenario_revisions')
    op.drop_table('scenario_revisions')
    op.drop_index(op.f('ix_iteration_executions_scenario_execution_id'), table_name='iteration_executions')
    op.drop_table('iteration_executions')
    op.drop_index(op.f('ix_ai_patch_decisions_patch_key'), table_name='ai_patch_decisions')
    op.drop_index(op.f('ix_ai_patch_decisions_attempt_id'), table_name='ai_patch_decisions')
    op.drop_table('ai_patch_decisions')
    op.drop_index(op.f('ix_self_healing_attempts_execution_id'), table_name='self_healing_attempts')
    op.drop_table('self_healing_attempts')
    op.drop_index(op.f('ix_scenario_executions_scenario_id'), table_name='scenario_executions')
    op.drop_index(op.f('ix_scenario_executions_execution_id'), table_name='scenario_executions')
    op.drop_table('scenario_executions')
    op.drop_index(op.f('ix_ai_reports_share_token'), table_name='ai_reports')
    op.drop_index(op.f('ix_ai_reports_execution_id'), table_name='ai_reports')
    op.drop_table('ai_reports')
    op.drop_index(op.f('ix_ui_element_locators_element_id'), table_name='ui_element_locators')
    op.drop_table('ui_element_locators')
    op.drop_index(op.f('ix_test_steps_step_type'), table_name='test_steps')
    op.drop_index(op.f('ix_test_steps_scenario_id'), table_name='test_steps')
    op.drop_index(op.f('ix_test_steps_element_id'), table_name='test_steps')
    op.drop_index(op.f('ix_test_steps_asset_id'), table_name='test_steps')
    op.drop_table('test_steps')
    op.drop_index(op.f('ix_test_executions_status'), table_name='test_executions')
    op.drop_index(op.f('ix_test_executions_scenario_id'), table_name='test_executions')
    op.drop_index(op.f('ix_test_executions_plan_id'), table_name='test_executions')
    op.drop_index(op.f('ix_test_executions_environment_id'), table_name='test_executions')
    op.drop_index(op.f('ix_test_executions_agent_id'), table_name='test_executions')
    op.drop_table('test_executions')
    op.drop_index(op.f('ix_suite_cases_suite_id'), table_name='suite_cases')
    op.drop_index(op.f('ix_suite_cases_case_id'), table_name='suite_cases')
    op.drop_table('suite_cases')
    op.drop_table('defect_testers')
    op.drop_table('defect_project_managers')
    op.drop_table('defect_product_managers')
    op.drop_index(op.f('ix_defect_histories_defect_id'), table_name='defect_histories')
    op.drop_table('defect_histories')
    op.drop_table('defect_developers')
    op.drop_index(op.f('ix_defect_comments_defect_id'), table_name='defect_comments')
    op.drop_table('defect_comments')
    op.drop_table('defect_assignees')
    op.drop_index(op.f('ix_case_execution_records_suite_id'), table_name='case_execution_records')
    op.drop_index(op.f('ix_case_execution_records_case_id'), table_name='case_execution_records')
    op.drop_table('case_execution_records')
    op.drop_index(op.f('ix_ui_elements_module_id'), table_name='ui_elements')
    op.drop_table('ui_elements')
    op.drop_index(op.f('ix_test_scenarios_suite_id'), table_name='test_scenarios')
    op.drop_index(op.f('ix_test_scenarios_project_id'), table_name='test_scenarios')
    op.drop_index(op.f('ix_test_scenarios_module_id'), table_name='test_scenarios')
    op.drop_table('test_scenarios')
    op.drop_index(op.f('ix_test_cases_project_id'), table_name='test_cases')
    op.drop_index(op.f('ix_test_cases_document_id'), table_name='test_cases')
    op.drop_index(op.f('ix_test_cases_case_number'), table_name='test_cases')
    op.drop_table('test_cases')
    op.drop_table('suite_versions')
    op.drop_index(op.f('ix_scheduled_tasks_plan_id'), table_name='scheduled_tasks')
    op.drop_index(op.f('ix_scheduled_tasks_environment_id'), table_name='scheduled_tasks')
    op.drop_table('scheduled_tasks')
    op.drop_index(op.f('ix_plan_items_plan_id'), table_name='plan_items')
    op.drop_index(op.f('ix_plan_items_item_id'), table_name='plan_items')
    op.drop_table('plan_items')
    op.drop_index(op.f('ix_environment_variables_key'), table_name='environment_variables')
    op.drop_table('environment_variables')
    op.drop_index(op.f('ix_environment_certificates_variable_key'), table_name='environment_certificates')
    op.drop_index(op.f('ix_environment_certificates_environment_id'), table_name='environment_certificates')
    op.drop_table('environment_certificates')
    op.drop_index(op.f('ix_defects_status'), table_name='defects')
    op.drop_index('ix_defects_project_status', table_name='defects')
    op.drop_index('ix_defects_project_module', table_name='defects')
    op.drop_index(op.f('ix_defects_project_id'), table_name='defects')
    op.drop_index(op.f('ix_defects_module_id'), table_name='defects')
    op.drop_index(op.f('ix_defects_defect_num'), table_name='defects')
    op.drop_table('defects')
    op.drop_index(op.f('ix_api_generation_tasks_project_id'), table_name='api_generation_tasks')
    op.drop_index(op.f('ix_api_generation_tasks_document_id'), table_name='api_generation_tasks')
    op.drop_table('api_generation_tasks')
    op.drop_index(op.f('ix_ai_review_records_status'), table_name='ai_review_records')
    op.drop_index(op.f('ix_ai_review_records_project_id'), table_name='ai_review_records')
    op.drop_index(op.f('ix_ai_review_records_model_id'), table_name='ai_review_records')
    op.drop_table('ai_review_records')
    op.drop_index(op.f('ix_ai_generated_cases_record_id'), table_name='ai_generated_cases')
    op.drop_index(op.f('ix_ai_generated_cases_document_id'), table_name='ai_generated_cases')
    op.drop_table('ai_generated_cases')
    op.drop_table('versions')
    op.drop_index(op.f('ix_ui_test_steps_task_id'), table_name='ui_test_steps')
    op.drop_table('ui_test_steps')
    op.drop_index(op.f('ix_test_suites_project_id'), table_name='test_suites')
    op.drop_index(op.f('ix_test_suites_code'), table_name='test_suites')
    op.drop_table('test_suites')
    op.drop_index(op.f('ix_test_plans_project_id'), table_name='test_plans')
    op.drop_table('test_plans')
    op.drop_index(op.f('ix_test_files_project_id'), table_name='test_files')
    op.drop_table('test_files')
    op.drop_index(op.f('ix_requirement_documents_project_id'), table_name='requirement_documents')
    op.drop_index(op.f('ix_requirement_documents_parent_id'), table_name='requirement_documents')
    op.drop_table('requirement_documents')
    op.drop_table('project_test_leads')
    op.drop_table('project_product_owners')
    op.drop_table('project_managers')
    op.drop_table('project_dev_leads')
    op.drop_index(op.f('ix_execution_suites_suite_id'), table_name='execution_suites')
    op.drop_index(op.f('ix_execution_suites_project_id'), table_name='execution_suites')
    op.drop_table('execution_suites')
    op.drop_table('environments')
    op.drop_index(op.f('ix_certificates_project_id'), table_name='certificates')
    op.drop_index(op.f('ix_certificates_fingerprint'), table_name='certificates')
    op.drop_table('certificates')
    op.drop_index(op.f('ix_case_status_configs_project_id'), table_name='case_status_configs')
    op.drop_table('case_status_configs')
    op.drop_index(op.f('ix_case_module_configs_project_id'), table_name='case_module_configs')
    op.drop_table('case_module_configs')
    op.drop_index(op.f('ix_api_modules_project_id'), table_name='api_modules')
    op.drop_table('api_modules')
    op.drop_index(op.f('ix_api_documents_project_id'), table_name='api_documents')
    op.drop_table('api_documents')
    op.drop_index(op.f('ix_ai_generation_records_project_id'), table_name='ai_generation_records')
    op.drop_index(op.f('ix_ai_generation_records_model_id'), table_name='ai_generation_records')
    op.drop_table('ai_generation_records')
    op.drop_index(op.f('ix_user_notification_settings_user_id'), table_name='user_notification_settings')
    op.drop_index('ix_user_notif_setting_user_id', table_name='user_notification_settings')
    op.drop_index('ix_user_notif_setting_tenant_user', table_name='user_notification_settings')
    op.drop_table('user_notification_settings')
    op.drop_index(op.f('ix_user_defect_views_user_id'), table_name='user_defect_views')
    op.drop_index('ix_user_defect_view_tenant_user_name', table_name='user_defect_views')
    op.drop_table('user_defect_views')
    op.drop_index(op.f('ix_user_defect_preferences_user_id'), table_name='user_defect_preferences')
    op.drop_index('ix_user_defect_pref_tenant_user', table_name='user_defect_preferences')
    op.drop_table('user_defect_preferences')
    op.drop_table('ui_test_tasks')
    op.drop_table('sys_user_permissions')
    op.drop_table('sys_user_groups')
    op.drop_table('sys_group_permissions')
    op.drop_index(op.f('ix_projects_code'), table_name='projects')
    op.drop_table('projects')
    op.drop_index(op.f('ix_project_generation_configs_project_id'), table_name='project_generation_configs')
    op.drop_table('project_generation_configs')
    op.drop_index('ix_notif_tenant', table_name='in_app_notifications')
    op.drop_index('ix_notif_source_type', table_name='in_app_notifications')
    op.drop_index('ix_notif_recipient_read', table_name='in_app_notifications')
    op.drop_index('ix_notif_recipient_created', table_name='in_app_notifications')
    op.drop_index(op.f('ix_in_app_notifications_type'), table_name='in_app_notifications')
    op.drop_index(op.f('ix_in_app_notifications_source'), table_name='in_app_notifications')
    op.drop_index(op.f('ix_in_app_notifications_recipient_id'), table_name='in_app_notifications')
    op.drop_table('in_app_notifications')
    op.drop_index(op.f('ix_users_username'), table_name='users')
    op.drop_index(op.f('ix_users_email'), table_name='users')
    op.drop_table('users')
    op.drop_index(op.f('ix_system_regions_region_code'), table_name='system_regions')
    op.drop_table('system_regions')
    op.drop_index(op.f('ix_sys_permissions_module'), table_name='sys_permissions')
    op.drop_index(op.f('ix_sys_permissions_code'), table_name='sys_permissions')
    op.drop_table('sys_permissions')
    op.drop_index(op.f('ix_sys_import_sources_project_id'), table_name='sys_import_sources')
    op.drop_table('sys_import_sources')
    op.drop_index(op.f('ix_sys_groups_name'), table_name='sys_groups')
    op.drop_index(op.f('ix_sys_groups_group_code'), table_name='sys_groups')
    op.drop_table('sys_groups')
    op.drop_index(op.f('ix_sys_db_inspectors_project_id'), table_name='sys_db_inspectors')
    op.drop_table('sys_db_inspectors')
    op.drop_table('specialized_test_runs')
    op.drop_table('prompt_templates')
    op.drop_index(op.f('ix_project_rule_extraction_attempts_project_id'), table_name='project_rule_extraction_attempts')
    op.drop_table('project_rule_extraction_attempts')
    op.drop_index(op.f('ix_project_generation_config_rules_rule_type'), table_name='project_generation_config_rules')
    op.drop_index(op.f('ix_project_generation_config_rules_project_id'), table_name='project_generation_config_rules')
    op.drop_table('project_generation_config_rules')
    op.drop_index(op.f('ix_project_auto_login_configs_project_id'), table_name='project_auto_login_configs')
    op.drop_table('project_auto_login_configs')
    op.drop_table('notification_channels')
    op.drop_table('feishu_integration_configs')
    op.drop_index(op.f('ix_document_chunks_project_id'), table_name='document_chunks')
    op.drop_index(op.f('ix_document_chunks_document_id'), table_name='document_chunks')
    op.drop_table('document_chunks')
    op.drop_table('defect_workflow_rules')
    op.drop_table('defect_templates')
    op.drop_table('defect_states')
    op.drop_table('defect_severities')
    op.drop_index('ix_defect_notification_tenant_event', table_name='defect_notification_configs')
    op.drop_table('defect_notification_configs')
    op.drop_table('defect_modules')
    op.drop_table('defect_field_configs')
    op.drop_index(op.f('ix_apifox_integration_configs_project_id'), table_name='apifox_integration_configs')
    op.drop_table('apifox_integration_configs')
    op.drop_index(op.f('ix_api_generated_cases_task_id'), table_name='api_generated_cases')
    op.drop_table('api_generated_cases')
    op.drop_index(op.f('ix_api_assets_source_generation_id'), table_name='api_assets')
    op.drop_index(op.f('ix_api_assets_project_id'), table_name='api_assets')
    op.drop_index(op.f('ix_api_assets_module_id'), table_name='api_assets')
    op.drop_table('api_assets')
    op.drop_table('ai_model_configs')
    # ### end Alembic commands ###
