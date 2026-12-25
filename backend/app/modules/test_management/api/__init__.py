"""
测试管理域路由聚合入口（test_management）

统一挂载测试管理全部路由，100% 保持原有 URL 前缀不变：
- `/test-cases`        测试用例库（含模块树、动态回归集、粘贴快录、连续评审、缺陷反哺）
- `/execution-suites`  执行套件与测试轮次（从 api_testing 归位）
- `/tm/overview`       测试概览 3 层行动指挥台
- `/requirement-docs`  需求文档
- `/documents`         需求文档上传/解析
- `/ai/generate`       AI 用例生成
- `/ai/review`         AI 用例评审
- `/test-report`       功能测试报告 AI 总结（兼容原调用方）
"""

from __future__ import annotations

from fastapi import APIRouter


def register_test_management_routes(api_router: APIRouter) -> None:
    from app.modules.test_management.api import (
        ai_generate,
        ai_review,
        documents,
        execution_suites,
        overview,
        requirement_docs,
        test_cases,
        test_report_ai,
    )

    api_router.include_router(test_cases.router, prefix="/test-cases", tags=["Test Cases"])
    api_router.include_router(execution_suites.router, prefix="/execution-suites", tags=["Execution Suites"])
    api_router.include_router(overview.router, prefix="/tm/overview", tags=["Test Management Overview"])
    api_router.include_router(requirement_docs.router, prefix="/requirement-docs", tags=["Requirement Documents"])
    api_router.include_router(documents.router, prefix="/documents", tags=["Documents"])
    api_router.include_router(ai_generate.router, prefix="/ai/generate", tags=["AI Generate"])
    api_router.include_router(ai_review.router, prefix="/ai/review", tags=["AI Review"])
    api_router.include_router(test_report_ai.router, prefix="/test-report", tags=["Test Report AI"])


__all__ = ["register_test_management_routes"]
