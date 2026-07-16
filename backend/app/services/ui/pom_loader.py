"""
POM Manager (Page Object Model 管理器)

读取 JSON 格式的 Page 定义，提供逻辑名称到 Selector 的转换。

================================================================================
【设计说明】POM 架构
================================================================================

Page Object Model (POM) 将 UI 元素的定位信息与测试逻辑分离：
- 测试脚本使用逻辑名称（如 "loginPage.usernameInput"）
- POM 管理器将其转换为实际 Selector（如 "#username"）

好处：
1. UI 变化时只需修改 POM 定义，无需改动测试脚本
2. 提高可读性和可维护性
3. 支持多平台（Web/Mobile）复用

POM JSON 格式（文档 15.2）：
```json
{
  "name": "loginPage",
  "description": "登录页面",
  "url": "/login",
  "elements": {
    "usernameInput": {
      "selector": "#username",
      "type": "css",
      "description": "用户名输入框"
    },
    "passwordInput": {
      "selector": "//input[@type='password']",
      "type": "xpath",
      "description": "密码输入框"
    },
    "submitButton": {
      "selector": "button[type='submit']",
      "type": "css",
      "description": "登录按钮"
    }
  }
}
```

================================================================================
"""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ElementDefinition:
    """元素定义"""
    name: str
    selector: str
    selector_type: str = "css"  # css, xpath, text, role
    description: str = ""
    timeout_ms: int = 5000
    optional: bool = False
    
    def to_playwright_selector(self) -> str:
        """转换为 Playwright 选择器格式"""
        if self.selector_type == "xpath":
            return f"xpath={self.selector}"
        elif self.selector_type == "text":
            return f"text={self.selector}"
        elif self.selector_type == "role":
            return f"role={self.selector}"
        else:
            # CSS 选择器直接返回
            return self.selector


@dataclass
class PageDefinition:
    """页面定义"""
    name: str
    url: str = ""
    description: str = ""
    elements: dict[str, ElementDefinition] = field(default_factory=dict)
    
    def get_element(self, element_name: str) -> ElementDefinition | None:
        """获取元素定义"""
        return self.elements.get(element_name)


class POMLoader:
    """
    POM 加载器
    
    从 JSON 文件或目录加载 Page 定义。
    
    Example:
        ```python
        loader = POMLoader()
        
        # 加载单个文件
        loader.load_file("pages/login_page.json")
        
        # 加载目录
        loader.load_directory("pages/")
        
        # 获取选择器
        selector = loader.get_selector("loginPage", "usernameInput")
        # -> "#username"
        ```
    """
    
    def __init__(self):
        self._pages: dict[str, PageDefinition] = {}
    
    def load_file(self, file_path: str | Path) -> PageDefinition:
        """
        加载单个 POM 文件
        
        Args:
            file_path: JSON 文件路径
        
        Returns:
            PageDefinition: 页面定义
        """
        path = Path(file_path)
        
        if not path.exists():
            raise FileNotFoundError(f"POM 文件不存在: {file_path}")
        
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        
        page = self._parse_page(data)
        self._pages[page.name] = page
        
        return page
    
    def load_directory(self, dir_path: str | Path) -> list[PageDefinition]:
        """
        加载目录下所有 JSON 文件
        
        Args:
            dir_path: 目录路径
        
        Returns:
            list[PageDefinition]: 页面定义列表
        """
        path = Path(dir_path)
        pages = []
        
        for json_file in path.glob("*.json"):
            try:
                page = self.load_file(json_file)
                pages.append(page)
            except Exception as e:
                print(f"[POM] 加载失败 {json_file}: {e}")
        
        return pages
    
    def load_from_dict(self, data: dict[str, Any]) -> PageDefinition:
        """
        从字典加载页面定义
        
        Args:
            data: 页面定义字典
        
        Returns:
            PageDefinition: 页面定义
        """
        page = self._parse_page(data)
        self._pages[page.name] = page
        return page
    
    def _parse_page(self, data: dict[str, Any]) -> PageDefinition:
        """解析页面定义"""
        elements = {}
        
        for elem_name, elem_data in data.get("elements", {}).items():
            if isinstance(elem_data, str):
                # 简化格式：直接是选择器字符串
                elements[elem_name] = ElementDefinition(
                    name=elem_name,
                    selector=elem_data,
                )
            else:
                # 完整格式
                elements[elem_name] = ElementDefinition(
                    name=elem_name,
                    selector=elem_data.get("selector", ""),
                    selector_type=elem_data.get("type", "css"),
                    description=elem_data.get("description", ""),
                    timeout_ms=elem_data.get("timeout", 5000),
                    optional=elem_data.get("optional", False),
                )
        
        return PageDefinition(
            name=data.get("name", "unnamed"),
            url=data.get("url", ""),
            description=data.get("description", ""),
            elements=elements,
        )
    
    def get_page(self, page_name: str) -> PageDefinition | None:
        """获取页面定义"""
        return self._pages.get(page_name)
    
    def get_element(self, page_name: str, element_name: str) -> ElementDefinition | None:
        """
        获取元素定义
        
        Args:
            page_name: 页面名称
            element_name: 元素名称
        
        Returns:
            ElementDefinition: 元素定义，未找到返回 None
        """
        page = self._pages.get(page_name)
        if page:
            return page.get_element(element_name)
        return None
    
    def get_selector(
        self,
        page_name: str,
        element_name: str,
        fallback: str | None = None,
    ) -> str:
        """
        获取 Playwright 选择器
        
        Args:
            page_name: 页面名称
            element_name: 元素名称
            fallback: 未找到时的备选选择器
        
        Returns:
            str: Playwright 选择器
        
        Raises:
            ValueError: 未找到且无备选时抛出
        """
        element = self.get_element(page_name, element_name)
        
        if element:
            return element.to_playwright_selector()
        
        if fallback:
            return fallback
        
        raise ValueError(f"未找到元素: {page_name}.{element_name}")
    
    def resolve_selector(self, selector_ref: str) -> str:
        """
        解析选择器引用
        
        支持两种格式：
        - POM 引用："@loginPage.usernameInput"
        - 直接选择器："#username" 或 "xpath=//input"
        
        Args:
            selector_ref: 选择器引用
        
        Returns:
            str: 实际选择器
        """
        if selector_ref.startswith("@"):
            # POM 引用格式
            ref = selector_ref[1:]  # 去掉 @
            parts = ref.split(".", 1)
            
            if len(parts) == 2:
                return self.get_selector(parts[0], parts[1])
            else:
                raise ValueError(f"无效的 POM 引用格式: {selector_ref}")
        else:
            # 直接选择器
            return selector_ref
    
    def list_pages(self) -> list[str]:
        """列出所有页面名称"""
        return list(self._pages.keys())
    
    def to_dict(self) -> dict[str, Any]:
        """导出为字典"""
        return {
            page_name: {
                "name": page.name,
                "url": page.url,
                "description": page.description,
                "elements": {
                    elem_name: {
                        "selector": elem.selector,
                        "type": elem.selector_type,
                        "description": elem.description,
                    }
                    for elem_name, elem in page.elements.items()
                },
            }
            for page_name, page in self._pages.items()
        }


# ============== 全局 POM 加载器 ==============

_pom_loader: POMLoader | None = None


def get_pom_loader() -> POMLoader:
    """获取全局 POM 加载器"""
    global _pom_loader
    if _pom_loader is None:
        _pom_loader = POMLoader()
    return _pom_loader
