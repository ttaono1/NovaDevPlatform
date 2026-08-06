"""
UI 自动化截图/产物生命周期清理

截图统一落在 storage/ui_artifacts/{execution_id}/ 下（见
app/core/executor/ui_action_runner.py 里 Worker 回调写入 StepExecution.response_data
时用到的路径约定）。这里只按目录的文件系统修改时间判断是否过期，不查数据库——
执行记录本身（StepExecution.response_data 里的路径引用）不受影响，过期的只是
磁盘上的图片文件，符合方案里"只保留数据库中的文本日志与比对结果"的设计。
"""

import logging
import shutil
import time
from pathlib import Path

from app.core.config import settings

logger = logging.getLogger(__name__)


async def cleanup_ui_artifacts(retention_days: int = 30) -> int:
    """
    删除 settings.ui_artifacts_dir 下最后修改时间超过 retention_days 天的执行产物目录

    Args:
        retention_days: 保留天数，默认 30

    Returns:
        本次删除的目录数
    """
    root = Path(settings.ui_artifacts_dir)
    if not root.exists():
        return 0

    cutoff = time.time() - retention_days * 86400
    removed = 0

    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        try:
            if entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
        except OSError as e:
            logger.error(f"UI artifacts cleanup: 处理目录 {entry} 失败: {e}")

    return removed
