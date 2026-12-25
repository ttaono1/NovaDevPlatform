"""兼容再导出：已下沉至 `app.modules.projects.ai_adapter`"""

from app.modules.projects.ai_adapter import PROJECT_PROVIDER, register_projects_ai_adapters

__all__ = ["PROJECT_PROVIDER", "register_projects_ai_adapters"]
