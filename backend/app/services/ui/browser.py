"""
Browser Lifecycle (浏览器生命周期管理)

封装 Playwright，提供 Browser/Context/Page 的生命周期管理。

================================================================================
【设计说明】浏览器复用策略
================================================================================

为了平衡速度和隔离性：
1. Browser 实例：全局复用（启动一次，多场景共享）
2. BrowserContext：每个 TestScenario 一个（Cookie/Storage 隔离）
3. Page：每个 Context 可有多个（Tab 管理）

复用规则：
- 同一 Agent 内复用 Browser 实例
- Scenario 开始时创建 Context
- Scenario 结束时关闭 Context
- 失败时自动截图

环境变量：
- HEADLESS=True/False：无头/有头模式
- BROWSER_TYPE=chromium/firefox/webkit：浏览器类型
- SLOW_MO=0：慢动作延迟（毫秒）

================================================================================
"""

import asyncio
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    async_playwright,
)


@dataclass
class BrowserConfig:
    """浏览器配置"""
    headless: bool = True
    browser_type: str = "chromium"  # chromium, firefox, webkit
    slow_mo: int = 0
    viewport_width: int = 1280
    viewport_height: int = 720
    user_agent: str | None = None
    locale: str = "zh-CN"
    timezone: str = "Asia/Shanghai"
    screenshot_dir: str = "storage/screenshots"
    video_dir: str = "storage/videos"
    record_video: bool = False
    
    @classmethod
    def from_env(cls) -> "BrowserConfig":
        """从环境变量加载配置"""
        return cls(
            headless=os.getenv("HEADLESS", "true").lower() == "true",
            browser_type=os.getenv("BROWSER_TYPE", "chromium"),
            slow_mo=int(os.getenv("SLOW_MO", "0")),
            viewport_width=int(os.getenv("VIEWPORT_WIDTH", "1280")),
            viewport_height=int(os.getenv("VIEWPORT_HEIGHT", "720")),
            user_agent=os.getenv("USER_AGENT"),
            locale=os.getenv("BROWSER_LOCALE", "zh-CN"),
            timezone=os.getenv("BROWSER_TIMEZONE", "Asia/Shanghai"),
            screenshot_dir=os.getenv("SCREENSHOT_DIR", "storage/screenshots"),
            video_dir=os.getenv("VIDEO_DIR", "storage/videos"),
            record_video=os.getenv("RECORD_VIDEO", "false").lower() == "true",
        )


class BrowserManager:
    """
    浏览器管理器
    
    管理 Playwright 的生命周期，提供 Browser/Context/Page 的创建和复用。
    
    Example:
        ```python
        manager = BrowserManager()
        await manager.start()
        
        # 创建场景上下文
        ctx = await manager.create_context("scenario-1")
        page = await ctx.new_page()
        
        # 使用 page...
        await page.goto("https://example.com")
        
        # 场景结束，关闭上下文
        await manager.close_context("scenario-1")
        
        # 全部完成，关闭浏览器
        await manager.stop()
        ```
    """
    
    def __init__(self, config: BrowserConfig | None = None):
        self._config = config or BrowserConfig.from_env()
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._contexts: dict[str, BrowserContext] = {}
        self._lock = asyncio.Lock()
    
    @property
    def config(self) -> BrowserConfig:
        return self._config
    
    @property
    def is_running(self) -> bool:
        return self._browser is not None
    
    async def start(self) -> None:
        """启动浏览器"""
        async with self._lock:
            if self._browser is not None:
                return
            
            self._playwright = await async_playwright().start()
            
            # 根据配置选择浏览器类型
            browser_type = getattr(self._playwright, self._config.browser_type)
            
            self._browser = await browser_type.launch(
                headless=self._config.headless,
                slow_mo=self._config.slow_mo,
            )
            
            print(f"[Browser] Started {self._config.browser_type} (headless={self._config.headless})")
    
    async def stop(self) -> None:
        """停止浏览器"""
        async with self._lock:
            # 关闭所有上下文
            for ctx_id in list(self._contexts.keys()):
                await self._close_context_internal(ctx_id)
            
            # 关闭浏览器
            if self._browser:
                await self._browser.close()
                self._browser = None
            
            # 停止 Playwright
            if self._playwright:
                await self._playwright.stop()
                self._playwright = None
            
            print("[Browser] Stopped")
    
    async def create_context(
        self,
        context_id: str,
        **options: Any,
    ) -> BrowserContext:
        """
        创建浏览器上下文
        
        每个 TestScenario 应使用独立的 Context，确保 Cookie/Storage 隔离。
        
        Args:
            context_id: 上下文 ID（通常是 scenario_id）
            **options: 额外的 Playwright 上下文选项
        
        Returns:
            BrowserContext: 浏览器上下文
        """
        if not self._browser:
            await self.start()
        
        async with self._lock:
            if context_id in self._contexts:
                return self._contexts[context_id]
            
            # 构建上下文选项
            context_options = {
                "viewport": {
                    "width": self._config.viewport_width,
                    "height": self._config.viewport_height,
                },
                "locale": self._config.locale,
                "timezone_id": self._config.timezone,
            }
            
            # 用户代理
            if self._config.user_agent:
                context_options["user_agent"] = self._config.user_agent
            
            # 视频录制
            if self._config.record_video:
                video_path = Path(self._config.video_dir) / context_id
                video_path.mkdir(parents=True, exist_ok=True)
                context_options["record_video_dir"] = str(video_path)
            
            # 合并额外选项
            context_options.update(options)
            
            context = await self._browser.new_context(**context_options)
            self._contexts[context_id] = context
            
            print(f"[Browser] Created context: {context_id}")
            return context
    
    async def get_context(self, context_id: str) -> BrowserContext | None:
        """获取已存在的上下文"""
        return self._contexts.get(context_id)
    
    async def close_context(self, context_id: str) -> None:
        """关闭上下文"""
        async with self._lock:
            await self._close_context_internal(context_id)
    
    async def _close_context_internal(self, context_id: str) -> None:
        """内部关闭上下文方法"""
        if context_id in self._contexts:
            context = self._contexts.pop(context_id)
            await context.close()
            print(f"[Browser] Closed context: {context_id}")
    
    async def new_page(self, context_id: str) -> Page:
        """
        在指定上下文中创建新页面
        
        Args:
            context_id: 上下文 ID
        
        Returns:
            Page: 新页面
        """
        context = await self.create_context(context_id)
        return await context.new_page()
    
    async def take_screenshot(
        self,
        page: Page,
        execution_id: str,
        step_id: str,
        full_page: bool = True,
    ) -> str:
        """
        截取页面截图
        
        Args:
            page: 页面对象
            execution_id: 执行 ID
            step_id: 步骤 ID
            full_page: 是否全页截图
        
        Returns:
            str: 截图文件路径
        """
        # 创建目录
        screenshot_dir = Path(self._config.screenshot_dir) / execution_id
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        
        # 生成文件名
        timestamp = datetime.now().strftime("%H%M%S")
        filename = f"{step_id}_{timestamp}.png"
        filepath = screenshot_dir / filename
        
        # 截图
        await page.screenshot(path=str(filepath), full_page=full_page)
        
        print(f"[Browser] Screenshot saved: {filepath}")
        return str(filepath)


# ============== 全局浏览器管理器 ==============

_browser_manager: BrowserManager | None = None


async def get_browser_manager() -> BrowserManager:
    """获取全局浏览器管理器"""
    global _browser_manager
    if _browser_manager is None:
        _browser_manager = BrowserManager()
        await _browser_manager.start()
    return _browser_manager


async def shutdown_browser() -> None:
    """关闭全局浏览器"""
    global _browser_manager
    if _browser_manager:
        await _browser_manager.stop()
        _browser_manager = None


# ============== 页面操作辅助类 ==============

class PageHelper:
    """
    页面操作辅助类
    
    封装常用的页面操作，统一超时处理和错误处理。
    
    Example:
        ```python
        helper = PageHelper(page)
        
        # 点击
        await helper.click("#submit")
        
        # 输入
        await helper.fill("#username", "admin")
        
        # 断言
        await helper.assert_visible(".success-message")
        await helper.assert_text(".title", "Welcome")
        ```
    """
    
    def __init__(
        self,
        page: Page,
        default_timeout: int = 5000,
    ):
        self._page = page
        self._default_timeout = default_timeout
    
    @property
    def page(self) -> Page:
        return self._page
    
    async def goto(
        self,
        url: str,
        wait_until: str = "domcontentloaded",
        timeout: int | None = None,
    ) -> None:
        """导航到 URL"""
        await self._page.goto(
            url,
            wait_until=wait_until,
            timeout=timeout or self._default_timeout,
        )
    
    async def click(
        self,
        selector: str,
        timeout: int | None = None,
        force: bool = False,
    ) -> None:
        """点击元素"""
        await self._page.click(
            selector,
            timeout=timeout or self._default_timeout,
            force=force,
        )
    
    async def fill(
        self,
        selector: str,
        value: str,
        timeout: int | None = None,
    ) -> None:
        """填充输入框"""
        await self._page.fill(
            selector,
            value,
            timeout=timeout or self._default_timeout,
        )
    
    async def type(
        self,
        selector: str,
        text: str,
        delay: int = 50,
        timeout: int | None = None,
    ) -> None:
        """逐字符输入（模拟真实打字）"""
        locator = self._page.locator(selector)
        await locator.wait_for(timeout=timeout or self._default_timeout)
        await locator.type(text, delay=delay)
    
    async def select(
        self,
        selector: str,
        value: str,
        timeout: int | None = None,
    ) -> None:
        """选择下拉框选项"""
        await self._page.select_option(
            selector,
            value,
            timeout=timeout or self._default_timeout,
        )
    
    async def check(
        self,
        selector: str,
        timeout: int | None = None,
    ) -> None:
        """勾选复选框"""
        await self._page.check(
            selector,
            timeout=timeout or self._default_timeout,
        )
    
    async def uncheck(
        self,
        selector: str,
        timeout: int | None = None,
    ) -> None:
        """取消勾选复选框"""
        await self._page.uncheck(
            selector,
            timeout=timeout or self._default_timeout,
        )
    
    async def hover(
        self,
        selector: str,
        timeout: int | None = None,
    ) -> None:
        """悬停在元素上"""
        await self._page.hover(
            selector,
            timeout=timeout or self._default_timeout,
        )
    
    async def wait_for_selector(
        self,
        selector: str,
        state: str = "visible",
        timeout: int | None = None,
    ) -> None:
        """等待元素"""
        await self._page.wait_for_selector(
            selector,
            state=state,
            timeout=timeout or self._default_timeout,
        )
    
    async def get_text(
        self,
        selector: str,
        timeout: int | None = None,
    ) -> str:
        """获取元素文本"""
        locator = self._page.locator(selector)
        await locator.wait_for(timeout=timeout or self._default_timeout)
        return await locator.text_content() or ""
    
    async def get_value(
        self,
        selector: str,
        timeout: int | None = None,
    ) -> str:
        """获取输入框值"""
        locator = self._page.locator(selector)
        await locator.wait_for(timeout=timeout or self._default_timeout)
        return await locator.input_value()
    
    async def get_attribute(
        self,
        selector: str,
        attribute: str,
        timeout: int | None = None,
    ) -> str | None:
        """获取元素属性"""
        locator = self._page.locator(selector)
        await locator.wait_for(timeout=timeout or self._default_timeout)
        return await locator.get_attribute(attribute)
    
    async def is_visible(
        self,
        selector: str,
        timeout: int | None = None,
    ) -> bool:
        """检查元素是否可见"""
        try:
            await self._page.wait_for_selector(
                selector,
                state="visible",
                timeout=timeout or 1000,
            )
            return True
        except Exception:
            return False
    
    async def is_enabled(
        self,
        selector: str,
        timeout: int | None = None,
    ) -> bool:
        """检查元素是否启用"""
        locator = self._page.locator(selector)
        try:
            await locator.wait_for(timeout=timeout or 1000)
            return await locator.is_enabled()
        except Exception:
            return False
    
    # ============== 断言方法 ==============
    
    async def assert_visible(
        self,
        selector: str,
        timeout: int | None = None,
    ) -> None:
        """断言元素可见"""
        await self._page.wait_for_selector(
            selector,
            state="visible",
            timeout=timeout or self._default_timeout,
        )
    
    async def assert_hidden(
        self,
        selector: str,
        timeout: int | None = None,
    ) -> None:
        """断言元素隐藏"""
        await self._page.wait_for_selector(
            selector,
            state="hidden",
            timeout=timeout or self._default_timeout,
        )
    
    async def assert_text(
        self,
        selector: str,
        expected_text: str,
        timeout: int | None = None,
    ) -> None:
        """断言元素文本"""
        locator = self._page.locator(selector)
        await locator.wait_for(timeout=timeout or self._default_timeout)
        
        actual_text = await locator.text_content() or ""
        
        if expected_text not in actual_text:
            raise AssertionError(
                f"文本断言失败: 期望 '{expected_text}' 在 '{actual_text}' 中"
            )
    
    async def assert_value(
        self,
        selector: str,
        expected_value: str,
        timeout: int | None = None,
    ) -> None:
        """断言输入框值"""
        locator = self._page.locator(selector)
        await locator.wait_for(timeout=timeout or self._default_timeout)
        
        actual_value = await locator.input_value()
        
        if actual_value != expected_value:
            raise AssertionError(
                f"值断言失败: 期望 '{expected_value}'，实际 '{actual_value}'"
            )
    
    async def assert_url(
        self,
        expected_url: str,
        contains: bool = True,
    ) -> None:
        """断言当前 URL"""
        actual_url = self._page.url
        
        if contains:
            if expected_url not in actual_url:
                raise AssertionError(
                    f"URL 断言失败: 期望包含 '{expected_url}'，实际 '{actual_url}'"
                )
        else:
            if actual_url != expected_url:
                raise AssertionError(
                    f"URL 断言失败: 期望 '{expected_url}'，实际 '{actual_url}'"
                )
    
    async def assert_title(
        self,
        expected_title: str,
        contains: bool = True,
    ) -> None:
        """断言页面标题"""
        actual_title = await self._page.title()
        
        if contains:
            if expected_title not in actual_title:
                raise AssertionError(
                    f"标题断言失败: 期望包含 '{expected_title}'，实际 '{actual_title}'"
                )
        else:
            if actual_title != expected_title:
                raise AssertionError(
                    f"标题断言失败: 期望 '{expected_title}'，实际 '{actual_title}'"
                )
