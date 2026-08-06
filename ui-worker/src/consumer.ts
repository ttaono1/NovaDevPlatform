import { redis, streamKey, ensureGroup, GROUP_NAME } from "./redis.js";
import { config } from "./config.js";

export interface UiTask {
  ui_task_id: string;
  scenario_id?: string;
  // 场景级"调试模式"开关，来自 UIScenarios.vue 的勾选框（存在 TestScenario.
  // device_requirement.debug_visible），不是 Worker 本地 .env 的 HEADLESS/SLOW_MO_MS——
  // 那两个是本进程默认值，这个是单个场景的按需覆盖，优先级更高，见 executor.ts
  debug_visible?: boolean;
  // 场景的执行平台（TestScenario.platform，web/android/ios），后端已经按这个字段过滤过
  // Agent（见 agent_service.py::find_agent_for_step），下发到这个 Worker 的任务理论上
  // 平台一定跟 config.platform 一致；这里还是带上，executor.ts 用它决定走 Playwright
  // 还是 AndroidAgent/iOS Agent，不依赖 Worker 自己的 config.platform 隐式假设
  platform?: "web" | "android" | "ios";
  // 移动端 App 初始化策略（TestScenario.app_launch_policy），web 场景通常是 undefined
  app_launch_policy?: {
    reset_mode?: "no_reset" | "full_reset";
    app_install_url?: string;
    auto_grant_permissions?: string[];
  } | null;
  // 审计缺口补充：这台设备的连接参数，后端从「设备管理」页面登记的 UIDevice 记录里
  // 动态挑一台并原子占用后随任务下发（见 agent_service.py 的设备占用方法），不再是
  // Worker 自己 .env 里的固定配置——同一个 Worker 现在可以按需服务归属它的多台设备。
  // web 场景是 undefined（Web 不需要设备概念）。
  device_config?: { udid?: string; wda_host?: string; wda_port?: number } | null;
  step_config: {
    instruction?: string;
    action_hint?: string;
    value?: string;
    assertion?: string;
    design_frame_id?: string;
    comparison_profile_id?: string;
    model_id?: string;
    timeout_seconds?: number;
    [key: string]: unknown;
  };
  model_config: {
    provider: string;
    model: string;
    api_key: string;
    base_url?: string | null;
    temperature?: number;
    max_tokens?: number;
    // Midscene MIDSCENE_MODEL_FAMILY，后端按模型名去 UIModelFamilyRule 匹配规则表
    // （"自动化用例管理"页面上维护）算出来的，随任务一起下发，见 executor.ts
    model_family?: string | null;
  };
}

/**
 * 对应后端 app/services/ui_agent_queue.py::read_tasks 的读取语义（同一条
 * Agent 专属流，同一个 consumer group "workers"，consumer name = agent_id）。
 * 阻塞式长轮询：没有新任务时挂起等待，不空转。
 */
export async function* consumeTasks(): AsyncGenerator<{ messageId: string; task: UiTask }> {
  await ensureGroup(config.agentId);
  const key = streamKey(config.agentId);

  while (true) {
    // block 单位是毫秒；ioredis 的 xreadgroup 返回 null 表示超时无新消息
    const resp = await redis.xreadgroup(
      "GROUP", GROUP_NAME, config.agentId,
      "COUNT", "1",
      "BLOCK", "5000",
      "STREAMS", key, ">",
    );
    if (!resp) continue;

    // resp 形如 [[streamKey, [[messageId, [field, value, ...]], ...]]]
    for (const [, messages] of resp as [string, [string, string[]][]][]) {
      for (const [messageId, fields] of messages) {
        const payloadIdx = fields.indexOf("payload");
        if (payloadIdx === -1 || !fields[payloadIdx + 1]) {
          console.error(`[consumer] 消息 ${messageId} 缺少 payload 字段，直接 ACK 丢弃`);
          await ackTask(messageId);
          continue;
        }
        try {
          const task = JSON.parse(fields[payloadIdx + 1]) as UiTask;
          yield { messageId, task };
        } catch (err) {
          console.error(`[consumer] 消息 ${messageId} JSON 解析失败，直接 ACK 丢弃:`, err);
          await ackTask(messageId);
        }
      }
    }
  }
}

export async function ackTask(messageId: string): Promise<void> {
  await redis.xack(streamKey(config.agentId), GROUP_NAME, messageId);
}
