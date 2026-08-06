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

    # ============== ai-work-testing 对接配置（接口测试迁移进 ai-work-testing 后的双认证） ==============
    # 接口测试页面搬进 ai-work-testing 后，浏览器带的是 webtmux 签发的 widget-token（不是本地
    # JWT）。AI-TestOps 不直接连 webtmux 主服务校验它——webtmux 部署在另一台不可访问的服务器上，
    # 没法拿到真实的 widget-secret/service-token。改成完全信任 ai-work-testing：它自己已经在
    # requireAuth 中间件里校验过 widget-token 了，转发请求时会把已验证的身份放进
    # X-Webtmux-Username/X-Webtmux-Full-Name/X-Webtmux-Role 三个 header，同时带上
    # X-Internal-Secret 证明这是从 ai-work-testing 转发过来的、不是外部客户端直接伪造的。
    # project/user 列表的"影子同步"（本地表不删，见 app/services/webtmux_sync.py）也改成调
    # ai-work-testing 新增的 /api/internal/webtmux/* 接口，而不是直连 webtmux。
    # 留空则这条分支直接跳过，退化为只认 JWT——不影响 AI-TestOps 自己独立部署时的登录鉴权。
    testing_service_base_url: str = Field(
        default="",
        description="ai-work-testing 的 base url，例如 http://127.0.0.1:8722（留空则不启用 widget-token 鉴权分支）"
    )
    internal_proxy_secret: str = Field(
        default="",
        description="ai-work-testing 和 AI-TestOps 两边共享的内部密钥，用于校验 "
                     "X-Internal-Secret 请求头——证明请求确实经由 ai-work-testing 的反代转发，"
                     "跟真实 webtmux 的 widget-secret 无关，本地生成一次即可（如 openssl rand -hex 32）"
    )
    # ai-work-testing 本身通常没有独立公网端口（回环监听，靠主 webtmux 反代到 /testing），
    # 所以 testing_service_base_url 实际打的是主 webtmux 的地址（例如
    # https://<webtmux-host>:8721/testing，注意要带 /testing 前缀）。生产 webtmux 跑
    # --tls 自签证书，这里默认关闭校验——跟 Go 版 mainclient 的 --main-insecure-skip-verify
    # 是同一个坑，只对这一个内部服务间调用生效，不影响 uvicorn/gunicorn 自己对外的 TLS。
    testing_service_insecure_skip_verify: bool = Field(
        default=False,
        description="调用 testing_service_base_url 时是否跳过 TLS 证书校验——跟 Go 版 "
                     "--main-insecure-skip-verify 一样默认关闭（fail closed），主 webtmux 生产"
                     "环境用自签证书时需要在 .env 里显式打开"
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
