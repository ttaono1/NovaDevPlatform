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

        # 按 ENABLED_MODULES 委托各已启用模块自注册其定时任务
        # （work_items -> system_defect_todo_check；notification_center -> system_notification_cleanup；
        #  ui_testing -> system_ui_automation_orphan_sweep / system_ui_artifacts_cleanup）
        from app.core.module_registry import module_registry

        # 仅当 api_testing 启用时才加载接口测试计划定时任务
        if module_registry.is_enabled("api_testing"):
            await self.load_all_tasks()

        module_registry.bootstrap_schedulers(self)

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
        from app.modules.api_testing.api.execution import run_plan_async, determine_test_mode, _resolve_execution_space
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
        """过渡期兼容代理：已迁由 work_items 模块通过 register_schedulers 自注册"""
        from app.modules.work_items.defects.notifications import check_and_send_defect_summaries_job

        await check_and_send_defect_summaries_job()

    async def _cleanup_old_notifications(self):
        """过渡期兼容代理：已迁由 notification_center 模块通过 register_schedulers 自注册"""
        from app.modules.notification_center.jobs import cleanup_old_notifications_job

        await cleanup_old_notifications_job()

    async def _sweep_ui_automation_orphans(self):
        """过渡期兼容代理：已迁由 ui_testing 模块通过 register_schedulers 自注册"""
        from app.modules.ui_testing.jobs import sweep_ui_automation_orphans_job

        await sweep_ui_automation_orphans_job()

    async def _cleanup_ui_artifacts(self):
        """过渡期兼容代理：已迁由 ui_testing 模块通过 register_schedulers 自注册"""
        from app.modules.ui_testing.jobs import cleanup_ui_artifacts_job

        await cleanup_ui_artifacts_job()


# 全局单例
scheduler_service = SchedulerService()
