import { config } from "./config.js";
import type { UiTask } from "./consumer.js";

interface ExecResult {
  success: boolean;
  responseData: Record<string, unknown>;
  errorMessage?: string;
  logs: string[];
}

/** 对应 backend/app/api/v1/ui_automation.py::ui_task_callback */
export async function reportResult(task: UiTask, result: ExecResult): Promise<void> {
  const stepConfig = task.step_config;
  const designFrameId = stepConfig.design_frame_id as string | undefined;

  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (config.agentSharedSecret) {
    headers["X-Agent-Secret"] = config.agentSharedSecret;
  }

  const res = await fetch(
    `${config.backendBaseUrl}/api/v1/ui-automation/callback/${task.ui_task_id}`,
    {
      method: "POST",
      headers,
      body: JSON.stringify({
        success: result.success,
        response_data: result.responseData,
        error_message: result.errorMessage,
        logs: result.logs,
        design_frame_id: designFrameId ?? null,
        comparison_profile_id: (stepConfig.comparison_profile_id as string | undefined) ?? null,
        screenshot_path: result.responseData.screenshot_path ?? null,
      }),
    },
  );

  if (!res.ok) {
    console.error(`[callback] ui_task_id=${task.ui_task_id} 回调失败: HTTP ${res.status} ${await res.text()}`);
  }
}
