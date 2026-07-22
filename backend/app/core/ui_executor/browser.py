"""
Playwright 浏览器执行器包装类
"""

import asyncio
import os
import uuid
from typing import Optional, Dict, Any, List
from playwright.async_api import async_playwright, Browser, BrowserContext, Page

class PlaywrightBrowser:
    def __init__(self, headless: bool = True, video_dir: Optional[str] = None):
        self.headless = headless
        self.video_dir = video_dir
        self.playwright = None
        self.browser: Optional[Browser] = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None

    async def start(self):
        self.playwright = await async_playwright().start()
        self.browser = await self.playwright.chromium.launch(headless=self.headless)
        
        context_args = {}
        if self.video_dir:
            os.makedirs(self.video_dir, exist_ok=True)
            context_args["record_video_dir"] = self.video_dir
            context_args["record_video_size"] = {"width": 1280, "height": 720}
        
        self.context = await self.browser.new_context(**context_args)
        self.page = await self.context.new_page()
        await self.page.set_viewport_size({"width": 1280, "height": 720})

    async def stop(self):
        if self.context:
            await self.context.close()
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()

    async def navigate(self, url: str):
        await self.page.goto(url, wait_until="networkidle")

    async def capture_state(self, screenshot_path: str) -> Dict[str, Any]:
        """
        捕获当前页面状态：截图、简化的 DOM 树、URL
        """
        await self.page.screenshot(path=screenshot_path)
        
        # 获取简化的 DOM 结构 (仅保留交互元素)
        dom_snapshot = await self.page.evaluate("""() => {
            const getClickableElements = () => {
                const elements = [];
                const all = document.querySelectorAll('button, a, input, select, textarea, [role="button"], [onclick]');
                all.forEach((el, index) => {
                    const rect = el.getBoundingClientRect();
                    if (rect.width > 0 && rect.height > 0 && window.getComputedStyle(el).visibility !== 'hidden') {
                        elements.push({
                            id: index,
                            tag: el.tagName.toLowerCase(),
                            text: el.innerText || el.value || el.placeholder || '',
                            type: el.type || '',
                            role: el.getAttribute('role') || '',
                            attributes: {
                                id: el.id,
                                class: el.className,
                                name: el.getAttribute('name')
                            }
                        });
                    }
                });
                return elements;
            };
            return {
                url: window.location.href,
                title: document.title,
                elements: getClickableElements()
            };
        }""")
        
        return dom_snapshot

    async def capture_ui_comparison_snapshot(self) -> List[Dict[str, Any]]:
        """
        为「UI 比对测试」采集完整的可见元素 DOM 快照（模式A，精确比对用）。

        与 capture_state() 里那份"仅交互元素"的简化快照是两回事：这里要覆盖所有
        视觉上有意义的元素（含纯文本、图片、色块），并且要带 computed style 里的
        font-size/color/line-height 等字段，供逐字段跟 Figma 图层比对，不是给 AI
        探索用的，所以单独一个方法，不复用/不改动 capture_state()。
        """
        return await self.page.evaluate(r"""() => {
            const out = [];
            const all = document.querySelectorAll('body, body *');
            all.forEach((el, index) => {
                const tag = el.tagName.toLowerCase();
                if (tag === 'script' || tag === 'style' || tag === 'noscript') return;
                const rect = el.getBoundingClientRect();
                if (rect.width <= 0 || rect.height <= 0) return;
                const cs = window.getComputedStyle(el);
                if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') === 0) return;
                // 只保留直接持有文本的节点或明显的视觉块（图片/背景色块/按钮），避免把每一层无意义的容器都塞进来
                const ownText = Array.from(el.childNodes)
                    .filter(n => n.nodeType === 3)
                    .map(n => n.textContent.trim())
                    .join(' ').trim();
                const isVisualBlock = tag === 'img' || tag === 'svg' || tag === 'button' ||
                    (cs.backgroundColor && cs.backgroundColor !== 'rgba(0, 0, 0, 0)' && cs.backgroundColor !== 'transparent');
                if (!ownText && !isVisualBlock) return;
                out.push({
                    index,
                    tag,
                    text: ownText,
                    name: el.id || el.getAttribute('data-testid') || el.className || '',
                    rect: { x: rect.x, y: rect.y, width: rect.width, height: rect.height },
                    style: {
                        fontSize: parseFloat(cs.fontSize) || null,
                        fontWeight: cs.fontWeight,
                        color: cs.color,
                        backgroundColor: cs.backgroundColor,
                        lineHeight: cs.lineHeight,
                        borderRadius: cs.borderRadius,
                    },
                });
            });
            return { url: window.location.href, viewport: { width: window.innerWidth, height: window.innerHeight }, elements: out };
        }""")

    async def execute_action(self, action: str, target: Optional[str] = None, value: Optional[str] = None, timeout: int = 10000):
        """执行具体动作，支持超时配置"""
        action = action.lower()
        if action == "click":
            await self.page.click(target, timeout=timeout)
        elif action == "type":
            await self.page.fill(target, value, timeout=timeout)
        elif action == "hover":
            await self.page.hover(target, timeout=timeout)
        elif action == "press":
            await self.page.press(target, value, timeout=timeout)
        elif action == "wait":
            await asyncio.sleep(float(value or 1))
        elif action == "navigate":
            await self.navigate(value)
        elif action == "screenshot":
            await self.page.screenshot(path=value)
            # 附带写一份 UI 比对用的 DOM 快照（同名 .json），失败不影响截图本身
            try:
                snapshot = await self.capture_ui_comparison_snapshot()
                json_path = os.path.splitext(value)[0] + ".dom.json"
                with open(json_path, "w", encoding="utf-8") as f:
                    import json
                    json.dump(snapshot, f, ensure_ascii=False)
            except Exception:
                pass
        elif action == "scroll":
            await self.page.evaluate(f"window.scrollBy(0, {value or 300})")
        else:
            raise ValueError(f"Unsupported action: {action}")

    async def try_locators(self, locators: List[str], timeout: int = 3000) -> Optional[str]:
        """按优先级尝试多个定位器，返回第一个成功的定位器值"""
        for loc in locators:
            try:
                # 检查元素是否存在且可见
                handle = await self.page.wait_for_selector(loc, state="visible", timeout=timeout)
                if handle:
                    return loc
            except Exception:
                continue
        return None

    async def get_element_selector_by_index(self, index: int) -> Optional[str]:
        """根据 capture_state 返回的索引获取该元素的唯一选择器(属性优先)"""
        # 这是一个简化实现，实际可能需要更复杂的路径
        selector = await self.page.evaluate(f"""(idx) => {{
            const all = document.querySelectorAll('button, a, input, select, textarea, [role="button"], [onclick]');
            const el = all[idx];
            if (!el) return null;
            if (el.id) return '#' + el.id;
            if (el.name) return `[name="${{el.name}}"]`;
            // 返回一个简单的属性选择器作为兜底
            return null; 
        }}""", index)
        return selector
