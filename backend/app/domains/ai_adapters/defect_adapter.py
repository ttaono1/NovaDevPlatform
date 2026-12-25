"""过渡期兼容 shim：缺陷 AI 适配器已迁入 app.modules.work_items.ai_adapter"""

from app.modules.work_items.ai_adapter import DEFECT_KB_PROVIDER, DEFECT_PROVIDER

__all__ = ["DEFECT_PROVIDER", "DEFECT_KB_PROVIDER"]
