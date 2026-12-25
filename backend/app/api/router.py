"""
API 路由入口（全平台 11 个模块已 100% 迁入 ModuleRegistry.bootstrap_api）

保留空的 `build_legacy_api_v1_router()` 与 `api_v1_router` 兼容壳，
防止历史脚本或外部测试直接 import 时报错；实际全部 `/api/v1/*` 路由均由已启用的模块清单独占挂载。
"""

from __future__ import annotations

from fastapi import APIRouter


def build_legacy_api_v1_router() -> APIRouter:
    """历史遗留路由均已清零，返回空壳路由器以保持签名兼容"""
    return APIRouter(prefix="/api/v1")


# 兼容直接导入 api_v1_router 的旧引用
api_v1_router = build_legacy_api_v1_router()
