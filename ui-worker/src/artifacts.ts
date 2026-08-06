import { config } from "./config.js";

/**
 * 审计缺口补充：把截图字节直接上传给 backend，不再假设 Worker 和 backend 共享
 * 文件系统。之前是 Worker 写本地磁盘、只回传相对路径，backend 按自己配置的
 * ARTIFACTS_DIR 拼出"同一个"绝对路径去读——只在两者同机部署时成立，Worker 装在
 * 用户自己电脑上（比如连了安卓设备的那台机器）跟 backend 不是一台机器，这个假设
 * 就不成立了。对应 backend/app/modules/ui_automation/api.py::upload_artifact。
 *
 * 上传失败要让调用方自己决定怎么处理（这里只负责 throw），不能因为截图传不上去
 * 就让整个步骤的执行结果也丢失——调用方应该 catch 住，只是报告里少一张图。
 */
export async function uploadScreenshot(
  uiTaskId: string,
  filename: string,
  buffer: Buffer,
): Promise<string> {
  const form = new FormData();
  form.append("ui_task_id", uiTaskId);
  form.append("file", new Blob([buffer], { type: "image/png" }), filename);

  const headers: Record<string, string> = {};
  if (config.agentSharedSecret) {
    headers["X-Agent-Secret"] = config.agentSharedSecret;
  }

  const res = await fetch(`${config.backendBaseUrl}/api/v1/ui-automation/artifacts/upload`, {
    method: "POST",
    headers,
    body: form,
  });

  if (!res.ok) {
    throw new Error(`上传截图失败: HTTP ${res.status} ${await res.text()}`);
  }

  const data = (await res.json()) as { screenshot_path: string };
  return data.screenshot_path;
}
