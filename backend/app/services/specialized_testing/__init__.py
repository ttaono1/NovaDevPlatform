"""专项测试：SSE 流式压测 / 离线 ASR 压测 / E2EE 端到端加解密。

核心逻辑（Runner/E2EE/签名）移植自 api-test/ 工程，逻辑原样保留，
仅去掉了 CLI/本地 SQLite/飞书推送等平台胶水代码，改为被 FastAPI 路由调用。
"""
