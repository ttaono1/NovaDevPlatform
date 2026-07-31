import "dotenv/config";
import { randomUUID } from "node:crypto";

function required(name: string, fallback?: string): string {
  const value = process.env[name] ?? fallback;
  if (value === undefined) {
    throw new Error(`缺少必需的环境变量: ${name}（参考 .env.example）`);
  }
  return value;
}

export const config = {
  backendBaseUrl: required("BACKEND_BASE_URL", "http://127.0.0.1:8986").replace(/\/+$/, ""),
  agentSharedSecret: process.env.AGENT_SHARED_SECRET ?? "",
  agentName: process.env.AGENT_NAME ?? "ui-worker-local",
  maxTasks: Number(process.env.MAX_TASKS ?? "3"),
  // 留空则每次启动生成一个新的 Agent 身份；固定值可以在重启后复用同一个身份重新注册
  agentId: process.env.AGENT_ID && process.env.AGENT_ID.length > 0 ? process.env.AGENT_ID : randomUUID(),
  artifactsDir: required("ARTIFACTS_DIR", "../backend/storage/ui_artifacts"),
  // Midscene 除了 MIDSCENE_MODEL_NAME/OPENAI_API_KEY/OPENAI_BASE_URL 之外，还要求显式指定
  // MIDSCENE_MODEL_FAMILY 才知道怎么解析视觉模型返回的定位坐标格式，不同模型家族返回格式
  // 不一样（qwen2.5-vl / doubao-vision / vlm-ui-tars-doubao 等），漏配会在实际执行 aiAct
  // 时报错("Default model family is required...")，不是建 Agent/建用例阶段能发现的。
  // 一期先做成 Worker 级别的固定配置（对应 backend 里配的默认 UI 自动化模型是什么家族，
  // 这里就填什么），不做成每个 AIModelConfig 各自一个 family——后端 AIModelConfig 表目前
  // 没有这个字段，真要做到"一个 Worker 同时服务多种模型家族"需要先在后端加列，一期够用即可。
  midsceneModelFamily: process.env.MIDSCENE_MODEL_FAMILY ?? "",
  // 调试用：HEADLESS=false 拉起真实可见的浏览器窗口（要求跑 ui-worker 的机器有
  // 桌面环境/X11，纯 SSH 连的无头 Linux 服务器上开这个只会报错，除非另外配 Xvfb 虚拟显示）。
  headless: (process.env.HEADLESS ?? "true").toLowerCase() !== "false",
  // 调试用：每个 Playwright 操作之间人为加的延迟（毫秒），配合 HEADLESS=false 肉眼
  // 跟手看 Midscene 每一步在干什么；生产环境应保持 0，否则每步都白白变慢
  slowMoMs: Number(process.env.SLOW_MO_MS ?? "0"),
  redis: {
    host: process.env.REDIS_HOST ?? "127.0.0.1",
    port: Number(process.env.REDIS_PORT ?? "6380"),
    password: process.env.REDIS_PASSWORD || undefined,
  },
  // 心跳间隔要明显小于后端 agent_service.AGENT_TTL_SECONDS（30s），
  // 否则容易因为网络抖动被后端误判离线
  heartbeatIntervalMs: 10_000,

  // ============== 二期：移动端接入（Android adb / iOS WebDriverAgent）==============
  // 一个 Worker 进程只服务一种平台，跟建 Agent 身份时的 capabilities 一一对应
  // （见 register.ts），不支持一个 Worker 同时服务多平台——这是照抄一期"一个 Worker
  // 一个 Agent 身份"的既有惯例，不是新发明的限制。
  platform: (process.env.PLATFORM ?? "web") as "web" | "android" | "ios",
  // adb 可执行文件路径，不填走系统 PATH 里的 adb——这是机器级工具路径配置，合理放
  // .env；具体连哪台设备（UDID/WDA 地址）审计后改成不放 .env 了，见下面 taskPayloadEncryptionKey
  // 注释旁边的说明：设备连接信息现在随每个任务由后端动态下发（device_config 字段，
  // 来自「设备管理」页面登记的 UIDevice 记录），不再是 Worker 自己 .env 里的固定配置
  androidAdbPath: process.env.ANDROID_ADB_PATH || undefined,

  // 审计缺口补充：后端下发的任务 payload 里 model_config.api_key 是 AES-256-GCM 加密过的
  // （见 backend/app/modules/ui_automation/crypto.py），这里配同一个密钥才能解密。
  // 留空则当作后端也没配（明文兜底），只方便本地联调，生产环境两边必须配成一样的值。
  taskPayloadEncryptionKey: process.env.UI_TASK_PAYLOAD_ENCRYPTION_KEY ?? "",
};
