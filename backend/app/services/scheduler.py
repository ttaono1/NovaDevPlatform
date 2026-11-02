"""
Scheduler Service

基于 APScheduler 的定时任务引擎，管理任务的生命周期、加载与动态同步。
"""

import logging
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_factory
from app.models.scheduled_task import ScheduledTask
from app.core.redis import redis_client

logger = logging.getLogger(__name__)

class SchedulerService:
    def __init__(self):
        self.scheduler = AsyncIOScheduler(timezone="Asia/Shanghai")
        self._is_initialized = False

    async def start(self):
        """启动调度器并从数据库加载任务"""
        if self.scheduler.running:
            return

        logger.info("🚀 Starting Scheduler Service...")
        
        # 启动调度器
        self.scheduler.start()
        
        # 加载活跃任务
        await self.load_all_tasks()
        
        # 注册系统内部定时任务：缺陷待办汇总检查 (每分钟执行)
        self.scheduler.add_job(
            self._check_and_send_defect_summaries,
            trigger='cron',
            minute='*',
            id='system_defect_todo_check',
            replace_existing=True
        )

        # 注册系统内部定时任务：清理 30 天前的已读站内通知 (每天凌晨 3 点)
        self.scheduler.add_job(
            self._cleanup_old_notifications,
            trigger='cron',
            hour=3, minute=0,
            id='system_notification_cleanup',
            replace_existing=True
        )

        # 注册系统内部定时任务：UI 自动化任务队列孤儿消息回收 (每 5 分钟一次)
        self.scheduler.add_job(
            self._sweep_ui_automation_orphans,
            trigger='cron',
            minute='*/5',
            id='system_ui_automation_orphan_sweep',
            replace_existing=True
        )

        # 注册系统内部定时任务：清理超过保留期的 UI 自动化截图 (每天凌晨 4 点)
        self.scheduler.add_job(
            self._cleanup_ui_artifacts,
            trigger='cron',
            hour=4, minute=0,
            id='system_ui_artifacts_cleanup',
            replace_existing=True
        )

        self._is_initialized = True
        logger.info("✅ Scheduler Service started and tasks loaded.")

    async def shutdown(self):
        """关闭调度器"""
        if self.scheduler.running:
            logger.info("👋 Shutting down Scheduler Service...")
            self.scheduler.shutdown()

    async def load_all_tasks(self):
        """从数据库加载所有启用的定时任务"""
        async with async_session_factory() as db:
            query = select(ScheduledTask).where(
                ScheduledTask.is_active == True,
                ScheduledTask.is_deleted == False
            )
            result = await db.execute(query)
            tasks = result.scalars().all()
            
            for task in tasks:
                self.add_job(task)
            
            logger.info(f"📊 Loaded {len(tasks)} active tasks into scheduler.")

    def add_job(self, task: ScheduledTask):
        """向调度器添加一个任务"""
        job_id = str(task.id)
        
        # 如果任务已存在，先移除
        if self.scheduler.get_job(job_id):
            self.scheduler.remove_job(job_id)
            
        try:
            self.scheduler.add_job(
                self._run_task_handler,
                trigger=CronTrigger.from_crontab(task.cron_expression),
                id=job_id,
                args=[task.id, task.plan_id, task.environment_id],
                replace_existing=True,
                coalesce=True,
                max_instances=1
            )
            logger.info(f"📌 Added job {job_id} ({task.name}) with cron: {task.cron_expression}")
        except Exception as e:
            logger.error(f"❌ Failed to add job {job_id}: {str(e)}")

    def remove_job(self, task_id: str):
        """从调度器移除一个任务"""
        job_id = str(task_id)
        if self.scheduler.get_job(job_id):
            self.scheduler.remove_job(job_id)
            logger.info(f"🗑️ Removed job {job_id} from scheduler.")

    async def _run_task_handler(self, task_id, plan_id, environment_id):
        """任务触发时的核心处理函数"""
        from datetime import datetime, timezone
        from app.api.v1.execution import run_plan_async, determine_test_mode, _resolve_execution_space
        from app.models.test_execution import TestExecution, ExecutionStatus
        
        logger.info(f"⏰ Triggering scheduled task {task_id} (Plan: {plan_id})")
        
        async with async_session_factory() as db:
            # 1. 创建执行记录 (加锁保护，防止多进程重复触发)
            from datetime import datetime, timezone
            now_minute = datetime.now().strftime("%H:%M")
            lock_key = f"scheduler:lock:task:{task_id}:{now_minute}"
            
            try:
                # 尝试抢占该任务在当前分钟的执行权
                is_locked = await redis_client.set(lock_key, "1", ex=60, nx=True)
                if not is_locked:
                    logger.debug(f"⏭️ Scheduled task {task_id} already being processed by another worker at {now_minute}")
                    return
            except Exception as e:
                logger.error(f"❌ Redis lock error for task {task_id}: {str(e)}")
                # 降级处理：出错时不 return，允许重复执行以保证业务连续性
            
            test_mode = await determine_test_mode(db, plan_id=plan_id)
            execution = TestExecution(
                plan_id=plan_id,
                environment_id=environment_id,
                trigger_source="scheduled",
                scheduled_task_id=task_id,
                test_mode=test_mode,
                status=ExecutionStatus.PENDING,
                started_at=datetime.now(timezone.utc),
                space=await _resolve_execution_space(db, None, plan_id),
            )
            db.add(execution)
            
            # 2. 更新任务的最后执行时间
            from app.models.environment import Environment
            from sqlalchemy import select
            task = await db.get(ScheduledTask, task_id)
            if task:
                task.last_run_at = datetime.now(timezone.utc)
                if environment_id:
                    env_result = await db.execute(select(Environment).where(Environment.id == environment_id))
                    env = env_result.scalar_one_or_none()
                    if env:
                        task.last_run_env_name = env.name
                db.add(task)
            
            await db.commit()
            await db.refresh(execution)
            
            # 3. 异步执行测试计划
            import asyncio
            asyncio.create_task(
                run_plan_async(
                    plan_id=str(plan_id),
                    execution_id=str(execution.id),
                    variables={},
                    environment_id=str(environment_id) if environment_id else None
                )
            )
            
            logger.info(f"✅ [LOCKED] Task {task_id} execution started (Execution ID: {execution.id})")

    async def _check_and_send_defect_summaries(self):
        """
        系统定时任务：每分钟检查一次各租户是否到了发送待办汇总的时间
        """
        from datetime import datetime
        import pytz
        from app.models.defect import DefectNotificationConfig
        from app.services.notification_service import notification_service
        
        # 获取当前 HH:mm (显式使用 Asia/Shanghai 时区，防止 Docker/云服务器系统时区为 UTC 导致的比对失败)
        tz = pytz.timezone("Asia/Shanghai")
        now = datetime.now(tz)
        current_time_str = now.strftime("%H:%M")
        
        # 分布式锁：确保多 worker 环境下每分钟只有一个进程执行检查
        lock_key = f"scheduler:lock:defect_summary:{current_time_str}"
        try:
            # ex=60 确保一分钟后自动释放锁定，下个周期不受影响
            # nx=True 只有在键不存在时才设置成功
            is_locked = await redis_client.set(lock_key, "1", ex=60, nx=True)
            if not is_locked:
                logger.debug(f"⏭️ Skipping defect summary check at {current_time_str} (lock held by another worker)")
                return
        except Exception as e:
            logger.error(f"❌ Redis lock failed in scheduler: {str(e)}")
            # 降级处理：使用本地文件系统级同步锁 (适用于单服务器部署下的 Gunicorn 多 worker)
            import os
            import tempfile
            fallback_lock_dir = os.path.join(tempfile.gettempdir(), f"aitestops_summary_lock_{current_time_str.replace(':', '')}")
            try:
                os.makedirs(fallback_lock_dir)
            except FileExistsError:
                logger.debug(f"⏭️ Skipping (fallback file lock held by another worker)")
                return
            except Exception:
                pass # 如果遇到其他不可预知导致加锁失败（如权限问题），允许继续执行以保证业务
        
        logger.info(f"🔔 [LOCKED] System Defect Todo Check at {current_time_str}")
        
        async with async_session_factory() as db:
            # 查找所有启用了 todo_reminder 的配置
            stmt = select(DefectNotificationConfig).where(
                DefectNotificationConfig.event_type == "todo_reminder",
                DefectNotificationConfig.enabled == True
            )
            res = await db.execute(stmt)
            configs = res.scalars().all()
            
            for config in configs:
                extra = config.extra_config or {}
                scheduled_time = extra.get("time", "09:00")
                
                logger.info(f"Checking tenant {config.tenant_id}: scheduled at {scheduled_time}, current is {current_time_str}")
                
                if scheduled_time == current_time_str:
                    logger.info(f"🔔 Triggering Daily Defect Summary for tenant {config.tenant_id}")
                    # 触发汇总发送 (不传递当前 db，让其内部创建新 session)
                    import asyncio
                    asyncio.create_task(notification_service.send_tenant_todo_summaries(tenant_id=config.tenant_id))

    async def _cleanup_old_notifications(self):
        """系统定时任务：清理 30 天前已读的站内通知"""
        try:
            from app.services.in_app_notification_service import InAppNotificationService
            async with async_session_factory() as db:
                count = await InAppNotificationService.cleanup_old_notifications(db, days=30)
                await db.commit()
                if count > 0:
                    logger.info(f"🗑️ Cleaned up {count} old in-app notifications")
        except Exception as e:
            logger.error(f"❌ Notification cleanup failed: {e}")

    async def _sweep_ui_automation_orphans(self):
        """系统定时任务：回收 UI 自动化任务队列里长时间未 ACK 的孤儿消息"""
        try:
            from app.modules.ui_automation.queue import sweep_orphans
            cleaned = await sweep_orphans()
            if cleaned:
                logger.warning(f"🧹 UI automation orphan sweep: cleaned {cleaned} stale message(s)")
        except Exception as e:
            logger.error(f"❌ UI automation orphan sweep failed: {e}")

    async def _cleanup_ui_artifacts(self):
        """系统定时任务：清理超过保留期（默认 30 天）的 UI 自动化截图目录"""
        try:
            from app.modules.ui_automation.artifacts import cleanup_ui_artifacts
            removed = await cleanup_ui_artifacts(retention_days=30)
            if removed:
                logger.info(f"🗑️ UI artifacts cleanup: removed {removed} expired execution folder(s)")
        except Exception as e:
            logger.error(f"❌ UI artifacts cleanup failed: {e}")


# 全局单例
scheduler_service = SchedulerService()
