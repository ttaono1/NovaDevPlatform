"""
应用配置模块

使用 Pydantic Settings 管理环境变量和配置项
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field, PostgresDsn, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    应用配置类
    
    所有配置项可通过环境变量覆盖，环境变量名格式：大写 + 下划线
    例如：DATABASE_HOST, SECRET_KEY
    """
    
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )
    
    # ============== 应用基础配置 ==============
    app_name: str = "AI-TestOps"
    app_version: str = "0.1.0"
    debug: bool = False
    environment: Literal["development", "testing", "staging", "production"] = "development"
    
    # ============== 安全配置 ==============
    secret_key: str = Field(
        default="CHANGE-THIS-IN-PRODUCTION-USE-STRONG-SECRET-KEY",
        description="JWT 签名密钥，生产环境必须更换"
    )
    access_token_expire_minutes: int = 60 * 24  # 24 小时
    algorithm: str = "HS256"
    
    # ============== 证书加密密钥 ==============
    certificate_encryption_key: str = Field(
        default="CHANGE-THIS-32-BYTE-KEY-FOR-CERT",
        description="MQTT 证书加密密钥（Fernet 密钥）"
    )
    
    # ============== 数据库配置 ==============
    database_host: str = "localhost"
    database_port: int = 5432
    database_user: str = "postgres"
    database_password: str = "postgres"
    database_name: str = "ai_testops"
    
    @computed_field  # type: ignore[misc]
    @property
    def database_url(self) -> str:
        """构建异步数据库连接 URL"""
        return (
            f"postgresql+asyncpg://{self.database_user}:{self.database_password}"
            f"@{self.database_host}:{self.database_port}/{self.database_name}"
        )
    
    @computed_field  # type: ignore[misc]
    @property
    def database_url_sync(self) -> str:
        """构建同步数据库连接 URL（用于 Alembic 迁移）"""
        return (
            f"postgresql://{self.database_user}:{self.database_password}"
            f"@{self.database_host}:{self.database_port}/{self.database_name}"
        )
    
    # ============== Redis 配置 ==============
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_password: str | None = None
    redis_db: int = 0
    
    @computed_field  # type: ignore[misc]
    @property
    def redis_url(self) -> str:
        """构建 Redis 连接 URL"""
        if self.redis_password:
            return f"redis://:{self.redis_password}@{self.redis_host}:{self.redis_port}/{self.redis_db}"
        return f"redis://{self.redis_host}:{self.redis_port}/{self.redis_db}"
    
    # ============== 数据保留策略 ==============
    data_retention_policy: Literal["3_months", "6_months", "permanent"] = "6_months"

    # ============== 外部访问配置 ==============
    frontend_url: str = Field(
        default="http://localhost:3000",
        description="前端基准地址，主要用于生成通知链接"
    )

    # ============== CI/CD 触发配置 ==============
    cicd_api_key: str = Field(
        default="",
        description="CI/CD 触发接口(/executions/cicd/...)专用长期密钥；"
                     "留空则该组接口直接拒绝所有请求——不给一个看起来能用、"
                     "实际人人都知道的弱默认值，宁可明确报错也不要形同虚设的默认密钥"
    )

    # ============== webtmux 对接配置（接口测试迁移进 ai-work-testing 后的双认证） ==============
    # 接口测试页面搬进 ai-work-testing 后，浏览器带的是 webtmux 签发的 widget-token（不是本地
    # JWT），这里的配置用于向 webtmux 主服务校验该 token、以及按需拉取 project/user 列表做
    # "影子同步"（本地表不删，见 app/services/webtmux_sync.py）。留空则 widget-token 分支
    # 直接跳过，退化为只认 JWT——不影响 AI-TestOps 自己独立部署时的登录鉴权。
    webtmux_base_url: str = Field(
        default="",
        description="webtmux 主服务 base url，例如 http://127.0.0.1:8721（留空则不启用 widget-token 鉴权分支）"
    )
    webtmux_widget_secret: str = Field(
        default="",
        description="webtmux /api/widget/introspect 校验用的共享密钥，须跟 webtmux 主服务配置的一致"
    )
    webtmux_service_token: str = Field(
        default="",
        description="调 webtmux /api/projects、/api/users 等只读接口用的服务账号 Bearer token"
    )
    webtmux_client_id: str = Field(
        default="testing",
        description="传给 webtmux /api/widget/introspect 的 client_id——固定用 \"testing\"，"
                     "跟 ai-work-testing 的 Go mainclient 用同一个值（接口测试本来就挂在测试"
                     "管理模块下）；这个值在 Go 源码里也是硬编码字面量，不是需要另外分配的白名单值"
    )

    # ============== UI 自动化 Agent 对接配置 ==============
    # /api/v1/ui-automation/* 这组接口是给 ui-worker/（Node.js Midscene Worker）用的
    # 服务间调用，不走用户 JWT。留空则跳过校验，方便一期本地起 Worker 联调；
    # 生产环境建议配置，Worker 侧对应设置同一个值（见 ui-worker/.env.example）。
    ui_agent_shared_secret: str = Field(
        default="",
        description="ui-worker 调用 /api/v1/ui-automation/* 时用的共享密钥（Header: X-Agent-Secret），"
                     "留空则不校验"
    )
    ui_artifacts_dir: str = Field(
        default="storage/ui_artifacts",
        description="UI 自动化截图落盘目录，仅 backend 自己用。ui-worker 是独立进程，"
                     "现在通过 POST /ui-automation/artifacts/upload 把截图字节直接上传给"
                     "backend 落盘，不再要求 Worker 跟 backend 共享同一个绝对路径——"
                     "Worker 装在用户自己电脑上（比如连了安卓设备的那台机器，跟 backend"
                     "不是同一台机器）也能正常工作。本项默认值是相对 backend/ 进程工作"
                     "目录的路径，只影响 backend 自己把截图存到哪，不需要跟 Worker 对齐"
    )
    ui_task_payload_encryption_key: str = Field(
        default="",
        description="下发给 ui-worker 的任务 payload 里 AI 模型 api_key 字段的加密密钥"
                     "（AES-256-GCM，32 字节，建议 `openssl rand -hex 32` 生成十六进制串）。"
                     "跟 ui-worker/.env 的 UI_TASK_PAYLOAD_ENCRYPTION_KEY 必须配成同一个值——"
                     "审计发现 api_key 之前在 Redis 任务队列里是明文传输，任何能访问这个 "
                     "Redis 实例的人都能看到，补这个专用密钥单独加密这一条传输链路，"
                     "不复用范围更大的 secret_key/证书加密密钥，减小泄露后的影响面。"
                     "留空则不加密（明文兜底，仅方便本地联调，生产环境必须配置）"
    )


@lru_cache
def get_settings() -> Settings:
    """获取配置单例"""
    return Settings()


settings = get_settings()
