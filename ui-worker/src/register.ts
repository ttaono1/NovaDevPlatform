import { config } from "./config.js";
import { detectHasDisplay } from "./displayDetect.js";

function backendHeaders(): Record<string, string> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (config.agentSharedSecret) {
    headers["X-Agent-Secret"] = config.agentSharedSecret;
  }
  return headers;
}

/** 对应 backend/app/api/v1/ui_automation.py::register_agent */
export async function registerAgent(): Promise<void> {
  const hasDisplay = detectHasDisplay();
  const res = await fetch(`${config.backendBaseUrl}/api/v1/ui-automation/agents/register`, {
    method: "POST",
    headers: backendHeaders(),
    body: JSON.stringify({
      agent_id: config.agentId,
      name: config.agentName,
      protocols: ["ui"],
      host: "localhost",
      port: 0,
      // 跟 config.platform 一一对应（一个 Worker 进程只服务一种平台）——后端
      // AgentService.find_agent_for_step() 按这个字段做平台过滤，声明错了会导致
      // 场景要求的平台和这个 Worker 实际能力对不上，任务发过来也跑不动。
      // has_display：这台机器有没有可用图形环境（见 displayDetect.ts），后端调试模式
      // 派发/预选 Agent 时会按这个过滤，避免把有头浏览器任务发去没有 X server 的机器
      capabilities: [config.platform, ...(hasDisplay ? ["has_display"] : [])],
      max_tasks: config.maxTasks,
    }),
  });
  if (!res.ok) {
    throw new Error(`Agent 注册失败: HTTP ${res.status} ${await res.text()}`);
  }
  console.log(
    `[register] Agent ${config.agentId} (${config.agentName}) 注册成功` +
      `（has_display=${hasDisplay}）`,
  );
}

/** 对应 backend/app/api/v1/ui_automation.py::agent_heartbeat；注册过期（404）会自动重新注册 */
async function sendHeartbeat(): Promise<void> {
  const res = await fetch(
    `${config.backendBaseUrl}/api/v1/ui-automation/agents/${config.agentId}/heartbeat`,
    { method: "POST", headers: backendHeaders() },
  );
  if (res.status === 404) {
    console.warn("[heartbeat] Agent 注册已过期，重新注册...");
    await registerAgent();
    return;
  }
  if (!res.ok) {
    console.error(`[heartbeat] 失败: HTTP ${res.status} ${await res.text()}`);
  }
}

export function startHeartbeatLoop(): NodeJS.Timeout {
  return setInterval(() => {
    sendHeartbeat().catch((err) => console.error("[heartbeat] 异常:", err));
  }, config.heartbeatIntervalMs);
}
