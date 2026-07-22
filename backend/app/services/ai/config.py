"""
AI 配置模块

管理 LLM 和 Embedding 的配置，支持 Mock 模式切换。
"""

from enum import Enum
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class LLMProvider(str, Enum):
    """LLM 提供商"""
    OPENAI = "openai"
    GEMINI = "gemini"
    MOCK = "mock"  # Mock 模式，用于测试


class AISettings(BaseSettings):
    """
    AI 模块配置
    
    支持 OpenAI、Gemini 和 Mock 模式切换。
    """
    
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )
    
    # ============== LLM 配置 ==============
    llm_provider: LLMProvider = Field(
        default=LLMProvider.MOCK,
        description="LLM 提供商 (openai/gemini/mock)",
    )
    
    # OpenAI 配置
    openai_api_key: str = Field(
        default="",
        description="OpenAI API Key",
    )
    openai_model: str = Field(
        default="gpt-4-turbo-preview",
        description="OpenAI 模型名称",
    )
    openai_base_url: str | None = Field(
        default=None,
        description="OpenAI API Base URL（用于代理）",
    )
    
    # Gemini 配置
    gemini_api_key: str = Field(
        default="",
        description="Gemini API Key",
    )
    gemini_model: str = Field(
        default="gemini-pro",
        description="Gemini 模型名称",
    )
    
    # ============== Embedding 配置 ==============
    embedding_provider: LLMProvider = Field(
        default=LLMProvider.MOCK,
        description="Embedding 提供商",
    )
    embedding_model: str = Field(
        default="text-embedding-3-small",
        description="Embedding 模型名称",
    )
    embedding_dimension: int = Field(
        default=1536,
        description="Embedding 向量维度",
    )
    
    # ============== RAG 配置 ==============
    chunk_size: int = Field(
        default=1000,
        description="文档分块大小（字符数）",
    )
    chunk_overlap: int = Field(
        default=200,
        description="分块重叠大小",
    )
    retrieval_top_k: int = Field(
        default=5,
        description="检索 Top-K 文档数",
    )
    
    # ============== 生成配置 ==============
    temperature: float = Field(
        default=0.3,
        description="LLM 温度（0-1，越低越确定）",
    )
    max_tokens: int = Field(
        default=4096,
        description="最大生成 Token 数",
    )
    api_generation_concurrency: int = Field(
        default=3,
        description="接口用例生成任务并发处理的接口数上限(同时进行AI调用的接口个数)",
    )


@lru_cache
def get_ai_settings() -> AISettings:
    """获取 AI 配置单例"""
    return AISettings()


ai_settings = get_ai_settings()
