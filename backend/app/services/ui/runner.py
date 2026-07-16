"""
UI Runner (UI 自动化执行器)

基于 Playwright 的 UI 测试步骤执行器。

================================================================================
【设计说明】UI Runner 架构
================================================================================

支持的动作类型：
- navigate: 导航到 URL
- click: 点击元素
- fill / input: 输入文本
- select: 选择下拉框
- check / uncheck: 勾选/取消勾选
- hover: 悬停
- wait: 等待元素/时间
- screenshot: 截图
- assert_visible: 断言可见
- assert_text: 断言文本
- assert_value: 断言值
- assert_url: 断言 URL

失败截图：
- 步骤失败时自动截图
- 保存到 storage/screenshots/{execution_id}/{step_id}.png

================================================================================
"""

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from functools import wraps
from typing import Any, Callable, Optional, List, Dict

from app.core.executor.context import ExecutionContext, apply_extractors
from app.core.executor.runners import BaseRunner, StepResult, StepStatus
from app.services.ui.browser import BrowserManager, PageHelper, get_browser_manager
from app.services.ui.pom_loader import POMLoader, get_pom_loader


# ============== 失败截图装饰器 ==============

def auto_screenshot_on_failure(func: Callable) -> Callable:
    """
    失败时自动截图装饰器
    
    当步骤执行失败时，自动调用 page.screenshot() 保存截图。
    """
    @wraps(func)
    async def wrapper(self: "UIRunner", *args, **kwargs) -> StepResult:
        result = await func(self, *args, **kwargs)
        
        # 如果失败且有 page，截图
        if result.status in (StepStatus.FAILED, StepStatus.ERROR):
            try:
                if self._current_page and self._browser_manager:
                    execution_id = kwargs.get("execution_id", "unknown")
                    step_id = kwargs.get("step_id", "step")
                    
                    screenshot_path = await self._browser_manager.take_screenshot(
                        self._current_page,
                        execution_id=execution_id,
                        step_id=step_id,
                    )
                    result.response_data["screenshot"] = screenshot_path
            except Exception as e:
                print(f"[UIRunner] 截图失败: {e}")
        
        return result
    
    return wrapper


class UIRunner(BaseRunner):
    """
    UI 自动化执行器
    
    基于 Playwright 实现 Web UI 自动化测试。
    
    Example:
        ```python
        runner = UIRunner()
        
        # 导航
        result = await runner.execute(
            step_config={
                "action": "navigate",
                "url": "https://example.com/login",
            },
            context=ctx,
            scenario_id="scenario-1",
        )
        
        # 输入
        result = await runner.execute(
            step_config={
                "action": "fill",
                "selector": "#username",
                "value": "{{username}}",
            },
            context=ctx,
        )
        
        # 断言
        result = await runner.execute(
            step_config={
                "action": "assert_text",
                "selector": ".welcome",
                "expected": "Welcome",
            },
            context=ctx,
        )
        ```
    """
    
    def __init__(
        self,
        browser_manager: BrowserManager | None = None,
        pom_loader: POMLoader | None = None,
        agent: Any | None = None, # UIAgent
    ):
        self._browser_manager = browser_manager
        self._pom_loader = pom_loader or get_pom_loader()
        self._current_page = None
        self._page_helper: PageHelper | None = None
        self._agent = agent

    async def _get_agent(self) -> Any:
        if self._agent is None:
            from app.core.ui_executor.agent import UIAgent
            # 这里需要 LLM 实例，暂时使用默认 Mock 或从配置加载
            # 实际执行时应该从 context 或全局状态获取配置好的 Agent
            self._agent = UIAgent(None) # TODO: Initialize with proper LLM
        return self._agent

    async def _get_browser_manager(self) -> BrowserManager:
        """获取浏览器管理器"""
        if self._browser_manager is None:
            self._browser_manager = await get_browser_manager()
        return self._browser_manager
    
    def _resolve_selector(self, selector: str) -> str:
        """
        解析选择器
        
        支持 POM 引用（@page.element）和直接选择器。
        """
        return self._pom_loader.resolve_selector(selector)
    
    @auto_screenshot_on_failure
    async def execute(
        self,
        step_config: dict[str, Any],
        context: ExecutionContext,
        extractors: list[dict] | None = None,
        assertions: list[dict] | None = None,
        scenario_id: str = "default",
        execution_id: str = "unknown",
        step_id: str = "step",
        log_callback: Callable | None = None,
    ) -> StepResult:
        """执行 UI 步骤 (支持 Hybrid 逻辑)"""
        result = StepResult(status=StepStatus.RUNNING)
        start_time = time.perf_counter()
        
        try:
            # 获取动作类型
            action = step_config.get("action", "").lower()
            element_id = step_config.get("element_id")
            step_type = step_config.get("step_type", "ui")
            
            # 获取浏览器管理器
            browser_manager = await self._get_browser_manager()
            
            # 获取或创建 Page
            if self._current_page is None:
                ctx = await browser_manager.create_context(scenario_id)
                self._current_page = await ctx.new_page()
                self._page_helper = PageHelper(self._current_page)
            
            # 特殊处理 AI 探索步骤
            if step_type == "ai_explore":
                action_result = await self._handle_ai_explore(step_config, context, log_callback)
                result.response_data = action_result
                result.status = StepStatus.PASSED
                return result

            target_selector = None
            
            # 1. 混合定位策略：如果有 element_id，从数据库/缓存获取定位器
            if element_id:
                target_selector = await self._resolve_hybrid_selector(element_id, context, log_callback)
            
            # 2. 如果没有 element_id 或定位失败，使用硬编码的 selector
            if not target_selector:
                raw_selector = step_config.get("selector", "")
                if raw_selector:
                    target_selector = self._resolve_selector(context.substitute(raw_selector))

            # 3. 如果还是没有 selector，且不是特殊动作，则报错或尝试 AI 语义识别
            if not target_selector and action not in ("navigate", "goto", "wait", "screenshot", "assert_url"):
                # 尝试使用语义描述辅助识别
                description = step_config.get("description") or step_config.get("name")
                if description:
                    if log_callback: await log_callback("info", f"Selector missing. Attempting AI semantic resolution for: {description}")
                    target_selector = await self._resolve_ai_semantic(description, log_callback)

            if not target_selector and action not in ("navigate", "goto", "wait", "screenshot", "assert_url"):
                raise ValueError(f"无法解析步骤的定位对象: {step_config.get('name')}")

            # 执行动作
            action_result = await self._execute_action(
                action=action,
                config={**step_config, "selector": target_selector},
                context=context,
            )
            
            result.response_data = action_result
            
            # 变量提取
            if extractors:
                result.extracted_vars = apply_extractors(
                    context, extractors, result.response_data, scope="scenario"
                )
            
            # 断言 (UI 特有断言已在 _execute_action 中通过 helper 完成，这里处理通用断言)
            if assertions:
                all_passed, assertion_results = self._run_assertions(
                    assertions, result.response_data
                )
                result.assertions_result = assertion_results
                result.status = StepStatus.PASSED if all_passed else StepStatus.FAILED
            else:
                result.status = StepStatus.PASSED
        
        except AssertionError as e:
            result.status = StepStatus.FAILED
            result.error_message = str(e)
        except Exception as e:
            result.status = StepStatus.ERROR
            result.error_message = f"UI 执行错误: {e}"
        finally:
            result.duration_ms = int((time.perf_counter() - start_time) * 1000)
        
        return result

    async def _resolve_hybrid_selector(self, element_id: str, context: ExecutionContext, log_callback: Callable | None) -> Optional[str]:
        """从元素库解析定位器，带自愈逻辑"""
        from app.core.database import async_session_factory
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload
        from app.models.ui_element import UIElement, LocatorType
        
        async with async_session_factory() as session:
            stmt = select(UIElement).where(UIElement.id == uuid.UUID(element_id)).options(selectinload(UIElement.locators))
            res = await session.execute(stmt)
            element = res.scalar_one_or_none()
            
            if not element:
                return None
                
            # 按优先级排序定位器
            locators = sorted(element.locators, key=lambda x: x.priority, reverse=True)
            for loc in locators:
                if loc.type in (LocatorType.ID, LocatorType.XPATH, LocatorType.CSS):
                    selector = self._resolve_selector(loc.value)
                    # 检查元素是否存在
                    if await self._page_helper.is_visible(selector, timeout=2000):
                        return selector
            
            # 如果传统定位器全部失效，尝试 AI 自愈
            if log_callback: await log_callback("warning", f"传统定位器失效，启动 AI 自愈: {element.name}")
            
            agent = await self._get_agent()
            screenshot_path = f"storage/temp/heal_{uuid.uuid4()}.png"
            # 注意：这里需要 PlaywrightBrowser 的 capture_state 逻辑，PageHelper 也有部分
            # 为了简化，假设 PageHelper 可以提供状态
            # state = await self._page_helper.get_page_state() 
            # 实际中我们调用 agent 处理
            # ...
            
            return None # 暂时占位

    async def _resolve_ai_semantic(self, description: str, log_callback: Callable | None) -> Optional[str]:
        """使用 AI 语义识别元素"""
        agent = await self._get_agent()
        # 捕获当前页面状态
        screenshot_path = f"storage/temp/ai_sem_{uuid.uuid4()}.png"
        from app.core.ui_executor.browser import PlaywrightBrowser
        # 这里 PageHelper 还是有点薄弱，我们尝试获取原始 page
        page = self._current_page
        
        # 简单模拟 capture_state 逻辑
        state = {
            "url": page.url,
            "title": await page.title(),
            "screenshot": screenshot_path
        }
        await page.screenshot(path=screenshot_path)
        
        res = await agent.resolve_element(description, state)
        if res.get("id") is not None:
            # 假设 ID 是元素在页面上的顺序或特定标识
            # 这里需要一个更精准的映射逻辑，暂时通过文本匹配兜底
            return f"text={res.get('text')}" if res.get("text") else None
        return None

    async def _handle_ai_explore(self, config: dict, context: ExecutionContext, log_callback: Callable | None) -> dict:
        """执行 AI 探索对话/任务"""
        goal = config.get("goal") or config.get("name")
        max_steps = config.get("max_steps", 5)
        agent = await self._get_agent()
        
        history = []
        for i in range(max_steps):
            screenshot_path = f"storage/temp/explore_{uuid.uuid4()}_{i}.png"
            await self._current_page.screenshot(path=screenshot_path)
            
            state = {
                "url": self._current_page.url,
                "title": await self._current_page.title(),
                "screenshot": screenshot_path
            }
            
            decision = await agent.decide_action(goal, state, history)
            if log_callback: await log_callback("info", f"AI Decision: {decision.get('thought')}")
            
            if decision["action"] == "finish":
                return {"status": "finished", "history": history}
            if decision["action"] == "fail":
                raise Exception(f"AI Explore failed: {decision.get('thought')}")
                
            # 执行 AI 建议的动作
            await self._execute_action(
                action=decision["action"],
                config={"selector": decision.get("target"), "value": decision.get("value")},
                context=context
            )
            history.append(decision)
            
        return {"status": "max_steps_reached", "history": history}

    async def _execute_action(
        self,
        action: str,
        config: dict[str, Any],
        context: ExecutionContext,
    ) -> dict[str, Any]:
        """执行具体动作 (已在 _execute_action 中使用 page_helper)"""
        helper = self._page_helper
        page = self._current_page
        
        if not helper or not page:
            raise RuntimeError("Page 未初始化")
        
        # 变量替换
        timeout = config.get("timeout", 5000)
        selector = config.get("selector")
        
        if action == "navigate" or action == "goto":
            url = context.substitute(config.get("url", ""))
            await helper.goto(url, timeout=timeout)
            return {"action": "navigate", "url": url, "current_url": page.url}
        
        elif action == "click":
            await helper.click(selector, timeout=timeout)
            return {"action": "click", "selector": selector}
        
        elif action in ("fill", "input", "type"):
            value = context.substitute(config.get("value", ""))
            if action == "type":
                await helper.type(selector, value, timeout=timeout)
            else:
                await helper.fill(selector, value, timeout=timeout)
            return {"action": action, "selector": selector}
        
        elif action == "select":
            value = context.substitute(config.get("value", ""))
            await helper.select(selector, value, timeout=timeout)
            return {"action": "select", "selector": selector, "value": value}
        
        elif action == "check":
            await helper.check(selector, timeout=timeout)
            return {"action": "check", "selector": selector}
        
        elif action == "uncheck":
            await helper.uncheck(selector, timeout=timeout)
            return {"action": "uncheck", "selector": selector}
        
        elif action == "hover":
            await helper.hover(selector, timeout=timeout)
            return {"action": "hover", "selector": selector}
        
        elif action == "wait":
            wait_type = config.get("wait_type", "time")
            if wait_type == "time":
                duration = config.get("duration", 1)
                await asyncio.sleep(duration)
            elif wait_type == "selector":
                state = config.get("state", "visible")
                await helper.wait_for_selector(selector, state=state, timeout=timeout)
            return {"action": "wait", "wait_type": wait_type}
        
        elif action == "screenshot":
            browser_manager = await self._get_browser_manager()
            execution_id = config.get("execution_id", "manual")
            step_id = config.get("step_id", "screenshot")
            screenshot_path = await browser_manager.take_screenshot(page, execution_id, step_id)
            return {"action": "screenshot", "path": screenshot_path}
        
        elif action == "get_text":
            text = await helper.get_text(selector, timeout=timeout)
            var_name = config.get("variable", "element_text")
            context.set(var_name, text, scope="scenario")
            return {"action": "get_text", "selector": selector, "body": text}
        
        elif action == "get_value":
            value = await helper.get_value(selector, timeout=timeout)
            var_name = config.get("variable", "element_value")
            context.set(var_name, value, scope="scenario")
            return {"action": "get_value", "selector": selector, "body": value}
        
        # ============== 断言动作 ==============
        
        elif action == "assert_visible":
            await helper.assert_visible(selector, timeout=timeout)
            return {"action": "assert_visible", "selector": selector, "passed": True}
        
        elif action == "assert_hidden":
            await helper.assert_hidden(selector, timeout=timeout)
            return {"action": "assert_hidden", "selector": selector, "passed": True}
        
        elif action == "assert_text":
            expected = context.substitute(config.get("expected", ""))
            await helper.assert_text(selector, expected, timeout=timeout)
            return {"action": "assert_text", "selector": selector, "expected": expected, "passed": True}
        
        elif action == "assert_value":
            expected = context.substitute(config.get("expected", ""))
            await helper.assert_value(selector, expected, timeout=timeout)
            return {"action": "assert_value", "selector": selector, "expected": expected, "passed": True}
        
        elif action == "assert_url":
            expected = context.substitute(config.get("expected", ""))
            contains = config.get("contains", True)
            await helper.assert_url(expected, contains=contains)
            return {"action": "assert_url", "expected": expected, "passed": True}
        
        elif action == "assert_title":
            expected = context.substitute(config.get("expected", ""))
            contains = config.get("contains", True)
            await helper.assert_title(expected, contains=contains)
            return {"action": "assert_title", "expected": expected, "passed": True}
        
        else:
            raise ValueError(f"未知的 UI 动作: {action}")
    
    async def close(self) -> None:
        """关闭 Page"""
        if self._current_page:
            await self._current_page.close()
            self._current_page = None
            self._page_helper = None


# ============== 扩展 get_runner 函数 ==============

def get_ui_runner() -> UIRunner:
    """获取 UI Runner 实例"""
    return UIRunner()


# ============== 扩展 get_runner 函数 ==============

def get_ui_runner() -> UIRunner:
    """获取 UI Runner 实例"""
    return UIRunner()
