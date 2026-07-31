import { config } from "./config.js";
import { registerAgent, startHeartbeatLoop } from "./register.js";
import { consumeTasks, ackTask } from "./consumer.js";
import { executeUiAction, startSessionReaper } from "./executor.js";
import { reportResult } from "./callback.js";

async function main() {
  console.log(`[ui-worker] 启动，agent_id=${config.agentId} name=${config.agentName} maxTasks=${config.maxTasks}`);

  await registerAgent();
  startHeartbeatLoop();
  startSessionReaper();

  // 一期先用最简单的串行消费：一个任务处理完再取下一个。真要多任务并发跑，
  // 需要先把 executor.ts 里 applyModelConfigEnv 那处共享 process.env 的做法
  // 换成 PlaywrightAgent 的 modelConfig 构造参数，见该函数内注释。
  for await (const { messageId, task } of consumeTasks()) {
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
}

main().catch((err) => {
  console.error("[ui-worker] 致命错误，进程退出:", err);
  process.exit(1);
});
