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


@lru_cache
def get_settings() -> Settings:
    """获取配置单例"""
    return Settings()


settings = get_settings()
