import app.models  # noqa: F401  确保无论从何处优先导入 ai_platform 均保持稳定的模型加载顺序
from app.modules.ai_platform.manifest import MODULE_MANIFEST

__all__ = ["MODULE_MANIFEST"]
