"""Host Agent 运行配置加载模块（优先读取 NOVADEV_*，自动向后兼容旧 TESTOPS_* 及无前缀变量）"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _env_str(suffix: str, default: str = "") -> str:
    for key in (f"NOVADEV_{suffix}", f"TESTOPS_{suffix}", suffix):
        val = os.environ.get(key)
        if val is not None and val.strip() != "":
            return val.strip()
    return default


def _env_bool(suffix: str, default: bool) -> bool:
    for key in (f"NOVADEV_{suffix}", f"TESTOPS_{suffix}", suffix):
        raw = os.environ.get(key)
        if raw is not None and raw.strip() != "":
            return raw.strip().lower() in ("1", "true", "yes", "on")
    return default


@dataclass
class AgentConfig:
    master_ws_url: str
    agent_token: str
    home_base_dir: str = "/archive/home"
    team_config_dir: str = "/opt/claude-code-config"
    claude_config_root: str = "/var/lib/novadev-agent-claude"
    journal_dir: str = "/var/lib/novadev-agent/journals"
    claude_bin: str = ""
    heartbeat_interval_sec: float = 15.0
    read_timeout_sec: float = 45.0
    max_claude_per_user: int = 20
    max_claude_global: int = 40
    idle_timeout_sec: int = 600
    enable_cgroup_limits: bool = True
    cgroup_memory_max: str = "4G"
    cgroup_cpu_quota: str = "200%"
    cgroup_tasks_max: int = 256
    is_personal_exempt: bool = False
    ssl_ca_file: str = ""

    @classmethod
    def from_env(cls) -> "AgentConfig":
        return cls(
            master_ws_url=_env_str("MASTER_WS_URL", ""),
            agent_token=_env_str("AGENT_TOKEN", ""),
            home_base_dir=_env_str("HOME_BASE_DIR", "/archive/home").rstrip("/"),
            team_config_dir=_env_str("TEAM_CONFIG_DIR", "/opt/claude-code-config").rstrip("/"),
            claude_config_root=_env_str("CLAUDE_CONFIG_ROOT", "/var/lib/novadev-agent-claude").rstrip("/"),
            journal_dir=_env_str("JOURNAL_DIR", "/var/lib/novadev-agent/journals").rstrip("/"),
            claude_bin=_env_str("CLAUDE_BIN", ""),
            heartbeat_interval_sec=float(_env_str("HEARTBEAT_SEC", "15")),
            read_timeout_sec=float(_env_str("READ_TIMEOUT_SEC", "45")),
            max_claude_per_user=int(_env_str("MAX_CLAUDE_PER_USER", "20")),
            max_claude_global=int(_env_str("MAX_CLAUDE_GLOBAL", "40")),
            idle_timeout_sec=int(_env_str("IDLE_TIMEOUT_SEC", "600")),
            enable_cgroup_limits=_env_bool("ENABLE_CGROUP_LIMITS", True),
            cgroup_memory_max=_env_str("CGROUP_MEMORY_MAX", "4G"),
            cgroup_cpu_quota=_env_str("CGROUP_CPU_QUOTA", "200%"),
            cgroup_tasks_max=int(_env_str("CGROUP_TASKS_MAX", "256")),
            is_personal_exempt=_env_bool("IS_PERSONAL_EXEMPT", False),
            ssl_ca_file=_env_str("SSL_CA_FILE", ""),
        )
