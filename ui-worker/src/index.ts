import { config } from "./config.js";
import { registerAgent, startHeartbeatLoop } from "./register.js";
import { consumeTasks, ackTask } from "./consumer.js";
import { executeUiAction, startSessionReaper } from "./executor.js";
import { reportResult } from "./callback.js";
import type { UiTask } from "./consumer.js";

// npm start 起来的进程在 ps/top 里默认只显示成 "node"/"tsx"，同一台机器上跑别的
// Node 服务时根本分不清谁是谁。带上 AGENT_NAME 设置 process.title，之后
// `ps aux | grep ai-testops-ui-worker` 就能直接、唯一地定位到这个进程。
process.title = `ai-testops-ui-worker:${config.agentName}`;

async function runOneTask(messageId: string, task: UiTask): Promise<void> {
  console.log(`[ui-worker] 收到任务 ui_task_id=${task.ui_task_id}`);
  try {
    const result = await executeUiAction(task);
    await reportResult(task, result);
    console.log(`[ui-worker] 任务 ${task.ui_task_id} 完成: success=${result.success}`);
  } catch (err) {
    console.error(`[ui-worker] 任务 ${task.ui_task_id} 处理异常:`, err);
    await reportResult(task, {
      success: false,
      responseData: {},
      errorMessage: err instanceof Error ? err.message : String(err),
      logs: [],
    }).catch((cbErr) => console.error("[ui-worker] 上报异常结果也失败了:", cbErr));
  } finally {
    await ackTask(messageId);
  }
}

async function main() {
  console.log(`[ui-worker] 启动，agent_id=${config.agentId} name=${config.agentName} maxTasks=${config.maxTasks}`);

  await registerAgent();
  startHeartbeatLoop();
  startSessionReaper();

  // 并发调度：按 config.maxTasks 限流整体在跑的任务数；同一个 scenario_id 的任务
  // 必须继续严格排队——Web 场景的 getSession(scenarioId, ...) 是按 scenario_id
  // 复用同一个浏览器 page，两个任务同时摆弄同一个 page 会互相干扰(点击/输入互相
  // 打架)，这条约束不能破。用"每个 scenario_id 一条 Promise 链"保证：同一场景的
  // 新任务要等上一个任务跑完才开始，不同场景之间互不阻塞，能真正并行。没有
  // scenario_id 的任务各自独立处理，不参与排队。
  const active = new Set<Promise<void>>();
  const chains = new Map<string, Promise<void>>();

  for await (const { messageId, task } of consumeTasks()) {
    if (active.size >= config.maxTasks) {
      await Promise.race(active); // 等一个空位腾出来，不用忙等轮询
    }

    const key = task.scenario_id ?? task.ui_task_id;
    const prior = chains.get(key) ?? Promise.resolve();
    const p: Promise<void> = prior.then(() => runOneTask(messageId, task)).finally(() => {
      active.delete(p);
      if (chains.get(key) === p) chains.delete(key); // 清理，避免 Map 无限增长
    });
    chains.set(key, p);
    active.add(p);
  }
}

main().catch((err) => {
  console.error("[ui-worker] 致命错误，进程退出:", err);
  process.exit(1);
});
