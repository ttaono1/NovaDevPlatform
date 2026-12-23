"""
接口测试模块专属配置(阶段五范围,提前建表)

对应 api-test 的 regions.yaml / db_inspector.yaml / apifox.yaml / import_sources.yaml /
projects.yaml(auto_login部分) / settings.yaml(feishu部分)。

按第7.1节确定的原则:这些配置只有接口自动化测试关心,不进统一配置中心,
project_id 松散关联(不设强制外键),和 project_generation_config 保持同一套约定。

敏感字段(db_password/access_token/app_secret等)存的是密文,写入前必须调用
app.core.security.encrypt_secret() 加密,读取后要调用 decrypt_secret() 解密才能用,
不能直接拿去连接数据库/调用API。
"""

import uuid
from typing import Optional

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class SystemRegion(BaseModel):
    """区域服务器注册表(regions.yaml)"""

    __tablename__ = "system_regions"

    region_code: Mapped[str] = mapped_column(String(10), nullable=False, index=True, comment="区域代码,如CN/US/DE/SG")
    region_name: Mapped[str] = mapped_column(String(100), nullable=False, comment="区域名称,如中国服务器")
    group_type: Mapped[str] = mapped_column(String(20), nullable=False, comment="domestic/overseas")
    app_urls: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, comment="{test,prod} 业务域名")
    admin_urls: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, comment="{test,prod} 管理后台域名")
    route_expected: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, comment="{test,prod} 区域解析接口期望返回值,用于路由测试断言"
    )
    countries: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, comment="覆盖的国家码列表")
    resolution_endpoint: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, comment="{test,prod} 区域解析入口地址(全局值,各行冗余存一份,不单独建全局表)"
    )
    is_default_region: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="是否default_region")


class SysDbInspector(BaseModel):
    """业务数据库探查器配置(db_inspector.yaml)"""

    __tablename__ = "sys_db_inspectors"

    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True, comment="所属项目ID,松散关联,不设外键约束"
    )
    host: Mapped[str] = mapped_column(String(200), nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False, default=3306)
    db_user: Mapped[str] = mapped_column(String(100), nullable=False)
    db_password: Mapped[str] = mapped_column(Text, nullable=False, comment="加密存储,读取后需decrypt_secret()")
    charset: Mapped[str] = mapped_column(String(20), nullable=False, default="utf8mb4")
    connect_timeout: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    read_timeout: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    database_whitelist: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, comment="允许访问的库名单")
    table_blacklist: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, comment="禁止访问的整表清单")
    field_blacklist_patterns: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, comment="敏感字段模糊匹配规则,如password/secret/_token"
    )
    query_default_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    query_max_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    enum_distinct_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    enum_distinct_min_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    schema_ttl_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=3600)
    enum_sample_ttl_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=600)
    host_blacklist_keywords: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=lambda: ["prod", "production", "master"],
        comment="host含这些关键字时禁止连接,防止误连生产库,这是安全兜底不建议清空",
    )
    audit_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    audit_log_query_results: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, comment="是否记录查询返回的数据样本,默认false避免敏感数据落库"
    )


class ApifoxIntegrationConfig(BaseModel):
    """Apifox 集成配置(apifox.yaml)"""

    __tablename__ = "apifox_integration_configs"

    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True, comment="所属项目ID,松散关联"
    )
    access_token: Mapped[str] = mapped_column(Text, nullable=False, comment="加密存储,读取后需decrypt_secret()")
    project_mapping: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, comment="{key: {project_id, project_name}} Apifox项目映射"
    )
    environments: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, comment="{test, prod} Apifox环境ID")
    excluded_scenarios: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, comment="回归执行排除清单,[{id, name}]"
    )
    open_api_base_url: Mapped[str] = mapped_column(
        String(200), nullable=False, default="https://api.apifox.com/api/v1"
    )
    open_api_timeout: Mapped[int] = mapped_column(Integer, nullable=False, default=60)


class SysImportSource(BaseModel):
    """飞书接口文档批量导入源配置(import_sources.yaml)"""

    __tablename__ = "sys_import_sources"

    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True, comment="所属项目ID,松散关联"
    )
    source_project_label: Mapped[Optional[str]] = mapped_column(
        String(200), nullable=True, comment="原yaml里的project字符串标签,导入时无法自动解析成真实project_id,先留痕"
    )
    file_token: Mapped[str] = mapped_column(Text, nullable=False, comment="飞书文件token,加密存储")
    file_type: Mapped[str] = mapped_column(String(20), nullable=False, comment="yaml/md/docx")
    name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True, comment="别名")


class ProjectAutoLoginConfig(BaseModel):
    """项目自动登录配置(projects.yaml 的 auto_login 部分)"""

    __tablename__ = "project_auto_login_configs"

    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True,
        comment="所属项目ID,松散关联;导入时大概率无法自动映射,需要人工在维护页面确认",
    )
    source_project_key: Mapped[str] = mapped_column(
        String(100), nullable=False, comment="原api-test项目id(如mdp_api),用于追溯映射关系"
    )
    api_name: Mapped[str] = mapped_column(String(100), nullable=False, comment="登录接口名称")
    request_body: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, comment="登录请求体,可能含{{var}}占位符,值由环境变量提供"
    )
    token_path: Mapped[str] = mapped_column(String(100), nullable=False, comment="响应里token字段的JSONPath")
    token_var: Mapped[str] = mapped_column(String(100), nullable=False, comment="提取后存的变量名")
    device_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    overseas_override: Mapped[Optional[dict]] = mapped_column(
        JSONB, nullable=True, comment="海外区域的登录参数覆盖(如mdp_api项目按email_login覆盖account/password来源)"
    )


class FeishuIntegrationConfig(BaseModel):
    """飞书独立自建应用与集成配置（复用扩展原表，避免双表并存）"""

    __tablename__ = "feishu_integration_configs"

    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false", comment="是否启用飞书自建应用集成")
    bot_name: Mapped[str | None] = mapped_column(String(100), nullable=True, default="NovaDev 智能研发助手", comment="飞书机器人显示名称")
    bot_webhook: Mapped[Optional[str]] = mapped_column(String(500), nullable=True, comment="群机器人Webhook(仅用于公共大群广播)")
    bot_secret: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="群机器人签名密钥,加密存储")
    app_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, comment="独立飞书自建应用 App ID")
    app_secret: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="独立飞书自建应用密钥(AES-256-GCM加密)")
    encrypt_key_enc: Mapped[str | None] = mapped_column(Text, nullable=True, comment="飞书事件订阅 Encrypt Key(AES-256-GCM加密)")
    verification_token_enc: Mapped[str | None] = mapped_column(Text, nullable=True, comment="飞书回调 Verification Token(AES-256-GCM加密)")
    ws_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true", comment="启用飞书长连接模式(内网免公网暴露)")
    daily_digest_time: Mapped[str] = mapped_column(String(10), nullable=False, default="09:00", server_default="09:00", comment="每日个人待办私聊推送时间(东八区 HH:MM)")
    due_reminder_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true", comment="是否启用临近到期与逾期1v1私聊提醒")
    frontend_url: Mapped[str | None] = mapped_column(String(500), nullable=True, comment="卡片跳转前端基准地址")
    bitable_app_token: Mapped[Optional[str]] = mapped_column(String(200), nullable=True, comment="多维表格app_token")
    bitable_table_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    bitable_web_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    doc_folder_token: Mapped[Optional[str]] = mapped_column(String(200), nullable=True, comment="文档导入目标文件夹token")
