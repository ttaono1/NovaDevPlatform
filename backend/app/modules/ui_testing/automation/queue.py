"""
UI 自动化任务队列（Redis Stream）

【设计说明】
每个 Agent（Worker）一条独立的 Redis Stream（key: ui_automation:tasks:{agent_id}），
不是所有 Worker 共用一条流。这样"同一场景的多个 ui_action 步骤固定分给同一个
Agent"（sticky agent，见 app.modules.ui_automation.agent_service.AgentRegistry.find_agent 的
sticky_key 逻辑）只需要把任务塞进目标 Agent 自己的流里，不需要在共享流上做按内容
路由——Redis Stream 的 consumer group 本身不支持"这条消息只能被某个特定 consumer
消费"，用 per-agent 独立流从根子上绕开这个问题。

每条 Agent 流内部用同一个 consumer group（GROUP_NAME），Worker 用自己的 agent_id
作为 consumer name 读取——这样即使同一个 Agent 短暂断线重连，未 ACK 的历史消息也能
在重连后通过 XREADGROUP 的 ">"/"0" 语义正常恢复。

孤儿任务回收（sweep_orphans）定期扫描所有 Agent 流里长时间未 ACK 的消息（Worker
可能已经崩溃）。【审计缺口补充】之前 XCLAIM 后原样丢弃——理由是发起方
UIActionRunner.execute() 已经有自己的 step 级超时会兜底返回 ERROR，但这样白白让
用户多等一次完整超时，没有利用"转发给另一个在线 Agent 更快恢复"的机会。现在改成：
先尝试找一个排除掉这个已经不在线的 agent_id、平台匹配的其他在线 Agent，找到了就用
**同一个 ui_task_id** 重新入队到新 Agent 的流（不能生成新 ID，不然发起方的 BLPOP
还在等旧 key，收不到结果）；找不到（没有其他在线 Agent）才退回原来的行为，靠
runner 自己的 step 级超时兜底。原始消息不管哪种情况都要 ACK 掉，不能留在死 Agent
的 PEL 里。
"""

import json
import logging
from typing import Any

from app.core.redis import redis_client

logger = logging.getLogger(__name__)

STREAM_KEY_PREFIX = "ui_automation:tasks:"
STREAM_SCAN_PATTERN = f"{STREAM_KEY_PREFIX}*"
GROUP_NAME = "workers"


def stream_key(agent_id: str) -> str:
    return f"{STREAM_KEY_PREFIX}{agent_id}"


async def ensure_group(agent_id: str) -> None:
    """确保目标 Agent 的流已建好 consumer group（流不存在则 MKSTREAM 顺带创建）"""
    key = stream_key(agent_id)
    try:
        await redis_client.xgroup_create(key, GROUP_NAME, id="0", mkstream=True)
    except Exception as e:
        # BUSYGROUP：group 已存在，是预期情况，忽略
        if "BUSYGROUP" not in str(e):
            raise


async def enqueue_task(agent_id: str, task: dict[str, Any]) -> str:
    """
    把一个 UI 自动化任务塞进指定 Agent 的流

    Args:
        agent_id: 目标 Agent（由 AgentService.find_agent_for_step 选出）
        task: 任务内容（step_execution_id/step_config/model_config 等），整体
              JSON 序列化成一个字段存，避免 Stream 字段类型只能是 str 的限制

    Returns:
        Redis Stream 消息 ID
    """
    await ensure_group(agent_id)
    message_id = await redis_client.xadd(stream_key(agent_id), {"payload": json.dumps(task)})
    return message_id


async def read_tasks(
    agent_id: str,
    count: int = 1,
    block_ms: int = 5000,
) -> list[tuple[str, dict[str, Any]]]:
    """
    Worker 侧：从自己的流里读取新任务（XREADGROUP，consumer name = agent_id）

    Returns:
        [(message_id, task_dict), ...]
    """
    await ensure_group(agent_id)
    key = stream_key(agent_id)
    resp = await redis_client.xreadgroup(
        GROUP_NAME, agent_id, {key: ">"}, count=count, block=block_ms,
    )
    if not resp:
        return []
    results: list[tuple[str, dict[str, Any]]] = []
    for _stream_key, messages in resp:
        for message_id, fields in messages:
            try:
                results.append((message_id, json.loads(fields["payload"])))
            except (KeyError, json.JSONDecodeError):
                logger.error(f"UI 任务队列: 消息 {message_id} 内容解析失败，直接 ACK 丢弃: {fields}")
                await ack_task(agent_id, message_id)
    return results


async def ack_task(agent_id: str, message_id: str) -> None:
    """Worker 执行完（无论成败）后确认消息，从 Pending Entries List 移除"""
    await redis_client.xack(stream_key(agent_id), GROUP_NAME, message_id)


async def _find_redispatch_target(dead_agent_id: str, platform: str | None) -> str | None:
    """
    找一个排除掉 dead_agent_id、平台匹配的其他在线 Agent，给孤儿任务重新派发用。
    懒加载 agent_service，避免模块级循环依赖（agent_service.py 目前不反过来
    import queue.py，这里只是延续同一个模块内"按需 import"的谨慎风格）。
    """
    from app.modules.ui_testing.automation.agent_service import AgentType, get_agent_registry

    registry = get_agent_registry()
    # find_agent_for_step 内部有 sticky 逻辑，孤儿重投不需要 sticky（这个场景的
    # sticky 记录本来就指向已经挂了的 Agent，不能沿用），直接用 registry.find_agent
    # （模块级公开的单例工厂，不是伸进 AgentService 内部私有属性）
    candidate = await registry.find_agent(
        step_type="ui_action",
        agent_type=AgentType.UI,
        required_capability=platform if platform and platform != "web" else None,
    )
    if candidate and candidate.agent_id != dead_agent_id:
        return candidate.agent_id
    return None


async def sweep_orphans(idle_ms: int = 120_000) -> int:
    """
    孤儿任务回收：扫描所有 Agent 流，把闲置超过 idle_ms（默认 2 分钟）还没 ACK
    的消息 XCLAIM 出来。能找到其他在线的同平台 Agent 就用同一个 ui_task_id 重新
    入队给它（不生成新 ID，不然发起方的 BLPOP 还在等旧 key）；找不到就退回原来的
    行为，只 ACK 丢弃，靠 runner 自己的 step 级超时兜底。见模块顶部说明。

    Returns:
        本次处理掉的消息数（不管是重新派发还是纯清理，都计入）
    """
    import json

    cleaned = 0
    async for key in redis_client.scan_iter(match=STREAM_SCAN_PATTERN):
        agent_id = key[len(STREAM_KEY_PREFIX):]
        try:
            pending = await redis_client.xpending_range(
                key, GROUP_NAME, min="-", max="+", count=100,
            )
        except Exception:
            continue  # group 或流不存在，跳过

        for entry in pending:
            message_id = entry["message_id"]
            idle_time = entry["time_since_delivered"]
            if idle_time < idle_ms:
                continue
            try:
                claimed = await redis_client.xclaim(
                    key, GROUP_NAME, "sweeper", min_idle_time=idle_ms, message_ids=[message_id],
                )
                await redis_client.xack(key, GROUP_NAME, message_id)
                cleaned += 1

                redispatched = False
                if claimed:
                    try:
                        _claimed_id, fields = claimed[0]
                        task = json.loads(fields["payload"])
                        target_agent_id = await _find_redispatch_target(agent_id, task.get("platform"))
                        if target_agent_id:
                            await enqueue_task(target_agent_id, task)
                            redispatched = True
                            logger.warning(
                                f"UI 任务队列: 孤儿任务 ui_task_id={task.get('ui_task_id')} "
                                f"从 agent={agent_id} 重新派发给 agent={target_agent_id}"
                            )
                    except Exception as e:
                        logger.error(f"UI 任务队列: 孤儿任务重新派发失败，退回纯清理 agent={agent_id} message_id={message_id}: {e}")

                if not redispatched:
                    logger.warning(f"UI 任务队列: 回收孤儿任务（没有其他在线同平台 Agent 可转发）agent={agent_id} message_id={message_id}")
            except Exception as e:
                logger.error(f"UI 任务队列: 回收孤儿任务失败 agent={agent_id} message_id={message_id}: {e}")

    return cleaned
