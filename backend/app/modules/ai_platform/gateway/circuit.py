"""
网关上游 Provider 滑动窗口熔断器、并发信号量与多 Key 轮询池
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field

from app.core.crypto import build_aad, decrypt_secret
from app.modules.ai_platform.models.gateway import AIGatewayProvider

FAILURE_WINDOW_SECONDS = 60.0
FAILURE_THRESHOLD = 5
OPEN_COOLDOWN_SECONDS = 45.0
RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504, 529}


@dataclass
class _ProviderRuntimeState:
    failure_timestamps: list[float] = field(default_factory=list)
    opened_until: float = 0.0
    half_open_probing: bool = False
    key_cursor: int = 0
    max_concurrency: int = 50
    semaphore: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(50))


class ProviderCircuitManager:
    """进程内高性能熔断与密钥轮询器（支持半开探测自动恢复）"""

    def __init__(self) -> None:
        self._states: dict[uuid.UUID, _ProviderRuntimeState] = {}

    def _get_state(self, provider_id: uuid.UUID, max_concurrency: int = 50) -> _ProviderRuntimeState:
        st = self._states.get(provider_id)
        cap = max(1, int(max_concurrency or 50))
        if st is None:
            st = _ProviderRuntimeState(max_concurrency=cap, semaphore=asyncio.Semaphore(cap))
            self._states[provider_id] = st
        elif st.max_concurrency != cap:
            st.max_concurrency = cap
            st.semaphore = asyncio.Semaphore(cap)
        return st

    def is_available(self, provider_id: uuid.UUID, max_concurrency: int = 50) -> bool:
        st = self._get_state(provider_id, max_concurrency)
        now = time.monotonic()
        if st.opened_until > now:
            return False
        if st.opened_until > 0 and not st.half_open_probing:
            # 冷却期结束，放行一次半开探测请求
            st.half_open_probing = True
            return True
        return True

    def get_status_label(self, provider_id: uuid.UUID) -> str:
        st = self._states.get(provider_id)
        if st is None:
            return "healthy"
        now = time.monotonic()
        if st.opened_until > now:
            return "circuit_open"
        recent = [ts for ts in st.failure_timestamps if now - ts <= FAILURE_WINDOW_SECONDS]
        if recent:
            return "degraded"
        return "healthy"

    def get_semaphore(self, provider_id: uuid.UUID, max_concurrency: int = 50) -> asyncio.Semaphore:
        return self._get_state(provider_id, max_concurrency).semaphore

    def record_success(self, provider_id: uuid.UUID) -> None:
        st = self._states.get(provider_id)
        if st is not None:
            st.failure_timestamps.clear()
            st.opened_until = 0.0
            st.half_open_probing = False

    def record_failure(self, provider_id: uuid.UUID, status_code: int | None = None) -> str:
        """记录可重试上游故障，达到阈值自动打开熔断器并返回最新状态"""
        if status_code is not None and status_code not in RETRYABLE_STATUS_CODES:
            return self.get_status_label(provider_id)
        st = self._get_state(provider_id)
        now = time.monotonic()
        st.failure_timestamps = [ts for ts in st.failure_timestamps if now - ts <= FAILURE_WINDOW_SECONDS]
        st.failure_timestamps.append(now)
        if st.half_open_probing or len(st.failure_timestamps) >= FAILURE_THRESHOLD:
            st.opened_until = now + OPEN_COOLDOWN_SECONDS
            st.half_open_probing = False
            return "circuit_open"
        return "degraded"

    def reset(self, provider_id: uuid.UUID) -> None:
        self._states.pop(provider_id, None)

    def pick_decrypted_api_key(self, provider: AIGatewayProvider) -> str:
        """从主 Key 与备用 Key 池中轮询解密一把可用上游 API Key"""
        aad_primary = build_aad(provider.tenant_id, "ai_gateway_providers", provider.id, "api_key")
        candidates: list[tuple[str, str]] = []
        if provider.api_key_enc:
            candidates.append((provider.api_key_enc, aad_primary))
        for idx, enc_item in enumerate(provider.extra_keys_enc or []):
            if isinstance(enc_item, str) and enc_item:
                aad_extra = build_aad(provider.tenant_id, "ai_gateway_providers", provider.id, f"extra_key_{idx}")
                candidates.append((enc_item, aad_extra))
            elif isinstance(enc_item, dict) and enc_item.get("cipher"):
                aad_extra = build_aad(provider.tenant_id, "ai_gateway_providers", provider.id, "extra_key")
                candidates.append((enc_item["cipher"], aad_extra))

        if not candidates:
            return ""
        st = self._get_state(provider.id, provider.max_concurrency)
        chosen_cipher, chosen_aad = candidates[st.key_cursor % len(candidates)]
        st.key_cursor = (st.key_cursor + 1) % len(candidates)
        return decrypt_secret(chosen_cipher, aad=chosen_aad, allow_legacy_plaintext=True)


circuit_manager = ProviderCircuitManager()
