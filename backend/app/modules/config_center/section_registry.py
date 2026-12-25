"""
统一配置中心分区插件注册表（config_center ConfigSectionRegistry）

各业务模块（ai_platform / work_items / api_testing / notification_center / iam 等）通过
`ModuleManifest.register_config_sections` 向统一配置中心声明自己的配置入口，前端按启用模块自动渲染。
"""

from __future__ import annotations

from typing import Any


class ConfigSectionRegistry:
    def __init__(self) -> None:
        self._sections: dict[str, dict[str, Any]] = {}

    def register(self, section: dict[str, Any]) -> None:
        key = str(section.get("key") or "").strip()
        if not key:
            return
        self._sections[key] = dict(section)

    def register_many(self, sections: list[dict[str, Any]]) -> None:
        for item in sections:
            self.register(item)

    def clear(self) -> None:
        self._sections.clear()

    def list_sections(self) -> list[dict[str, Any]]:
        from app.core.module_registry import module_registry

        items = [
            s
            for s in self._sections.values()
            if not s.get("module_code") or module_registry.is_enabled(str(s["module_code"]))
        ]
        return sorted(items, key=lambda x: (int(x.get("order", 100)), str(x.get("key", ""))))


config_section_registry = ConfigSectionRegistry()


def register_config_sections(sections: list[dict[str, Any]]) -> None:
    config_section_registry.register_many(sections)


def clear_config_sections() -> None:
    config_section_registry.clear()


__all__ = [
    "ConfigSectionRegistry",
    "config_section_registry",
    "register_config_sections",
    "clear_config_sections",
]
