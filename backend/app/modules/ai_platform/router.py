"""
ai_platform 模块统一路由汇聚点
- `gateway_protocol_router`：挂载在 FastAPI 根路径 `/gw`（供 Claude CLI / OpenAI SDK 标准接入）
- `mcp_rpc_router`：挂载在 `/api/v1`（暴露标准 `POST /api/v1/mcp` JSON-RPC 2.0 HTTP MCP 端点及 `/api/v1/agent/connect` 兼容别名）
- `ai_platform_api_router`：挂载在 `/api/v1/ai-platform`（供前端工作台、飞书回调与管理后台调用）
"""

from fastapi import APIRouter

from app.modules.ai_platform.assistant.api import router as assistant_router
from app.modules.ai_platform.claude.api import router as claude_router
from app.modules.ai_platform.code_repo.api import router as code_repo_router
from app.modules.ai_platform.embed.api import router as embed_router
from app.modules.ai_platform.gateway.admin_api import router as gateway_admin_router
from app.modules.ai_platform.gateway.endpoints import router as gateway_protocol_router
from app.modules.ai_platform.governance.api import router as governance_router
from app.modules.ai_platform.host.api import agent_compat_router, router as host_router
from app.modules.ai_platform.im.api import router as im_router
from app.modules.ai_platform.knowledge.api import router as knowledge_router
from app.modules.ai_platform.mcp.endpoint import mcp_admin_router, mcp_rpc_router
from app.modules.ai_platform.skills.api import router as skills_router
from app.modules.ai_platform.terminal.api import router as terminal_router

ai_platform_api_router = APIRouter()
ai_platform_api_router.include_router(gateway_admin_router)
ai_platform_api_router.include_router(im_router)
ai_platform_api_router.include_router(skills_router)
ai_platform_api_router.include_router(assistant_router)
ai_platform_api_router.include_router(mcp_admin_router)
ai_platform_api_router.include_router(host_router)
ai_platform_api_router.include_router(terminal_router)
ai_platform_api_router.include_router(claude_router)
ai_platform_api_router.include_router(code_repo_router)
ai_platform_api_router.include_router(knowledge_router)
ai_platform_api_router.include_router(embed_router)
ai_platform_api_router.include_router(governance_router)

# 兼容方案 §4.2 路径 `/api/v1/agent/connect`（复用同一鉴权与 Hub 逻辑）
mcp_rpc_router.include_router(agent_compat_router)

__all__ = [
    "gateway_protocol_router",
    "mcp_rpc_router",
    "ai_platform_api_router",
]
