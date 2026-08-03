import { chromium, type Browser, type BrowserContext, type Page } from "playwright";
import fs from "fs";
import path from "path";
// PlaywrightAgent 是 Midscene 提供的、非 @playwright/test fixture 形式的底层 Agent 类，
// 供在普通 Node.js 脚本/服务里直接 new 出来用（本 Worker 就是这种场景，不跑在
// @playwright/test 的测试运行器里）。具体导出路径/构造参数以 @midscene/web 实际安装
// 版本的文档为准，这里参照官方 Playwright 集成文档 (midscenejs.com/integrate-with-playwright)
// 的 API 命名（aiAction/aiAssert 等）。
// @ts-ignore -- 类型声明随 @midscene/web 安装后由其自带 .d.ts 提供
import { PlaywrightAgent } from "@midscene/web/playwright";
import { config } from "./config.js";
import { decryptFromBackend } from "./crypto.js";
import { uploadScreenshot } from "./artifacts.js";
import type { UiTask } from "./consumer.js";

interface ExecResult {
  success: boolean;
  responseData: Record<string, unknown>;
  errorMessage?: string;
  logs: string[];
}

// 只有 Web 平台需要缓存"会话"这个概念——浏览器 context/page 是有状态且创建成本不低的
// 资源（关掉会丢登录态/当前页面），同一场景内的多个步骤必须复用同一个 page。
// Android/iOS 不一样：设备本身的状态（App 是否登录、当前在哪个页面）保存在设备上，
// 不依赖 JS 侧的 AndroidDevice/IOSDevice 对象是不是同一个实例——重新 new 一个连去同一台
// 设备/同一个 WDA 端点，拿到的还是设备当下的真实状态，不会丢。所以 Android/iOS 不用这套
// session 缓存，每次任务都轻量地现建 Device/Agent，见 executeUiAction() 里的分支。
interface Session {
  browser: Browser;
  context: BrowserContext;
  page: Page;
  lastUsedAt: number;
  debugVisible: boolean;
}

// @midscene/android、@midscene/ios 是 optionalDependencies（见 package.json 说明：
// 分别要求装了 adb/Xcode 工具链，纯 Web 部署不该被这两个拖累装不上），用动态 import
// 懒加载，只有真的执行 platform=android/ios 的任务时才会尝试加载，加载失败会在这里
// 抛出清晰的报错（"没装这个包"），不是在更下游某个随机调用点报出一个不知所云的错误。
async function loadAndroidModule(): Promise<any> {
  try {
    // @ts-ignore -- 可选依赖，类型声明随包安装后才存在
    return await import("@midscene/android");
  } catch (err) {
    throw new Error(
      `加载 @midscene/android 失败——这个 Worker 要跑 Android 任务，得先 npm install @midscene/android` +
      `（还需要系统装好 adb 并能连上目标设备）。原始错误: ${err}`
    );
  }
}
async function loadIosModule(): Promise<any> {
  try {
    // @ts-ignore -- 可选依赖，类型声明随包安装后才存在
    return await import("@midscene/ios");
  } catch (err) {
    throw new Error(
      `加载 @midscene/ios 失败——这个 Worker 要跑 iOS 任务，得先 npm install @midscene/ios` +
      `（还需要提前手动起好 WebDriverAgent，Midscene 不负责启动 WDA，只负责连接）。原始错误: ${err}`
    );
  }
}

// 大多数场景共用这一个无头浏览器（省资源）；"调试模式"勾选过的场景各自单独拉起
// 一个有头浏览器，不跟共享的无头浏览器混用——headless 是浏览器进程级参数，
// 没法在同一个 browser 实例里一部分页面无头、一部分有头
let sharedHeadlessBrowser: Browser | null = null;
// scenario_id -> 独立的浏览器上下文/页面，保证同一场景的多个步骤共享同一次会话
// （登录态、当前页面），这正是 sticky agent 设计要保住的东西——即使一个 Worker
// 同时处理多个不同场景（并发 > 1），场景之间互不干扰
const sessions = new Map<string, Session>();

async function getSharedHeadlessBrowser(): Promise<Browser> {
  // isConnected() 检查是关键——浏览器进程崩溃/被系统杀掉时不会经过我们自己的
  // close() 路径，sharedHeadlessBrowser 这个模块级单例引用还在，但已经是个死对象，
  // 之前没做这个检查，复用到死对象上的 page.goto() 直接报
  // "Target page, context or browser has been closed"
  if (!sharedHeadlessBrowser || !sharedHeadlessBrowser.isConnected()) {
    sharedHeadlessBrowser = await chromium.launch({
      headless: config.headless,
      slowMo: config.slowMoMs || undefined,
    });
  }
  return sharedHeadlessBrowser;
}

/**
 * debugVisible=true 时，为这个场景单独拉起一个有头（headless:false）浏览器，
 * 不复用共享的无头浏览器实例；配的 slowMo 兜底给个可肉眼跟随的默认值
 * （不依赖 .env 的 SLOW_MO_MS——那是无头模式的默认值，调试模式独立生效）。
 */
async function getSession(scenarioId: string, debugVisible: boolean): Promise<Session> {
  let session = sessions.get(scenarioId);

  // 已有会话但调试模式设置变了（比如场景被改成勾选/取消勾选），关掉重开，
  // 不能拿旧的有头/无头浏览器继续跑
  // 如果已存在活动的有头调试浏览器窗口（session.debugVisible 为 true），
  // 单步调试/后续动作优先保留复用该窗口，不盲目关闭已打开的调试页面
  if (session && session.debugVisible && !debugVisible) {
    debugVisible = true;
  }

  if (session && session.debugVisible !== debugVisible) {
    await session.context.close().catch(() => {});
    if (session.debugVisible) await session.browser.close().catch(() => {});
    sessions.delete(scenarioId);
    session = undefined;
  }

  // 缓存里的会话不代表还活着——浏览器可能已经崩溃/断开连接（比如共享无头浏览器
  // 被清理进程杀掉、或者调试模式的独立浏览器被用户手动关掉窗口），必须同时检测
  // browser.isConnected() 和 page.isClosed()；探测到失效就清理并当没有会话，
  // 重新创建全新的浏览器页面，不能把一个已关闭的 page 交出去
  if (session && (!session.browser.isConnected() || session.page.isClosed())) {
    await session.context.close().catch(() => {});
    if (session.debugVisible) await session.browser.close().catch(() => {});
    sessions.delete(scenarioId);
    session = undefined;
  }

  if (!session) {
    const b = debugVisible
      ? await chromium.launch({ headless: false, slowMo: config.slowMoMs || 300 })
      : await getSharedHeadlessBrowser();

    const storageStatePath = path.join(process.cwd(), "storage_state.json");
    const contextOptions: any = { viewport: { width: 1280, height: 720 } };
    if (fs.existsSync(storageStatePath)) {
      try {
        contextOptions.storageState = storageStatePath;
        console.log(`[getSession] 已成功自动装载免登录凭证文件: ${storageStatePath}`);
      } catch (e) {
        console.warn(`[getSession] 装载 storageState 失败:`, e);
      }
    }

    const context = await b.newContext(contextOptions);
    const page = await context.newPage();
    session = { browser: b, context, page, lastUsedAt: Date.now(), debugVisible };
    sessions.set(scenarioId, session);
  } else {
    session.lastUsedAt = Date.now();
  }
  return session;
}

export async function closeSession(scenarioId: string): Promise<void> {
  const session = sessions.get(scenarioId);
  if (session) {
    // 关会话前自动持久化保存最新的 Cookie/LocalStorage 到 storage_state.json
    const storageStatePath = path.join(process.cwd(), "storage_state.json");
    await session.context.storageState({ path: storageStatePath }).catch(() => {});

    // 可能已经因为浏览器崩溃/断开连接而自然失效了，close() 会抛错
    await session.context.close().catch(() => {});
    // 调试模式的浏览器是专属的，没有别的会话在用，关会话时一起关掉；
    // 共享无头浏览器留着给其他场景继续用，不能关
    if (session.debugVisible) await session.browser.close().catch(() => {});
    sessions.delete(scenarioId);
  }
}

/**
 * 定期清理闲置太久的浏览器会话（默认判定阈值 15 分钟），避免一个 Worker 进程
 * 跑几十个场景后浏览器上下文堆积吃光内存。返回的 timer 由 index.ts 在启动时
 * 调用一次即可，不需要手动 clearInterval（进程退出时自然释放）。
 */
export function startSessionReaper(idleMs = 15 * 60_000, checkIntervalMs = 60_000): NodeJS.Timeout {
  return setInterval(() => {
    const now = Date.now();
    for (const [scenarioId, session] of sessions.entries()) {
      if (now - session.lastUsedAt > idleMs) {
        session.context.close().catch((err) => console.error(`[executor] 关闭闲置会话 ${scenarioId} 失败:`, err));
        if (session.debugVisible) {
          session.browser.close().catch((err) => console.error(`[executor] 关闭调试浏览器 ${scenarioId} 失败:`, err));
        }
        sessions.delete(scenarioId);
        console.log(`[executor] 会话 ${scenarioId} 闲置超过 ${idleMs}ms，已回收`);
      }
    }
  }, checkIntervalMs);
}

interface MidsceneModelConfig {
  MIDSCENE_MODEL_NAME: string;
  MIDSCENE_MODEL_API_KEY: string;
  MIDSCENE_MODEL_BASE_URL?: string;
  MIDSCENE_MODEL_FAMILY?: string;
}

/**
 * 之前这里改的是 process.env（Midscene 早期文档给的配置方式）——进程内同一时刻
 * 只有一个任务在跑时没问题，但现在 Worker 改成真并发（见 index.ts 的调度器），
 * 多个任务同时跑会共享同一份 process.env，互相覆盖对方的模型配置。改成返回一个
 * 纯对象，每个任务各自构造 Agent 时把这个对象传给构造函数的 modelConfig 选项——
 * 官方文档确认 PlaywrightAgent/AndroidAgent/agentFromWebDriverAgent 都支持这个
 * 参数，字段名沿用跟环境变量一样的大写命名（MIDSCENE_MODEL_NAME 等）。第一次真
 * 并发实机联调时要重点核对这个参数名/结构是否跟实际装的 @midscene/web 版本一致
 * ——这份代码里一贯的做法：官方 API 不确定时先按文档实现，实机验证后再确认。
 *
 * 审计缺口补充：后端下发的 api_key 是 AES-256-GCM 加密过的（见
 * backend/app/modules/ui_automation/crypto.py），先解密再用；没配
 * UI_TASK_PAYLOAD_ENCRYPTION_KEY 时 decryptFromBackend 会原样返回（明文兜底）
 */
function buildModelConfig(modelConfig: UiTask["model_config"]): MidsceneModelConfig {
  const apiKey = decryptFromBackend(modelConfig.api_key);

  // 优先用后端按模型名匹配 UIModelFamilyRule 规则表算出来的 model_family（随任务
  // 下发，换模型不用手动同步）；规则表也没匹配到时才退回本 Worker .env 的静态值。
  // 两者都没有就不设——交给 Midscene 报出清晰的"缺配置"错误，不瞎猜一个可能是错的
  // 家族（猜错比报错更难排查：报错至少能立刻定位问题，猜错会表现成坐标定位不准/
  // 断言乱判这种更隐蔽的故障）
  const family = modelConfig.model_family || config.midsceneModelFamily;
  if (!family) {
    console.warn(
      `[executor] 模型 "${modelConfig.model}" 没有匹配到 MIDSCENE_MODEL_FAMILY——` +
      `去"自动化用例管理"页面加一条匹配规则，或在 .env 里配 MIDSCENE_MODEL_FAMILY 兜底`
    );
  }

  return {
    MIDSCENE_MODEL_NAME: modelConfig.model,
    MIDSCENE_MODEL_API_KEY: apiKey,
    ...(modelConfig.base_url ? { MIDSCENE_MODEL_BASE_URL: modelConfig.base_url } : {}),
    ...(family ? { MIDSCENE_MODEL_FAMILY: family } : {}),
  };
}

/**
 * 尝试从 Midscene Agent 读出这一步消耗的 token。
 *
 * 优先用 agent.metrics —— 这是官方文档正式记录的 getter（不带 "_unstable" 前缀，
 * 见 https://midscenejs.com/api，专门给 Langfuse 之类的成本观测场景设计的），返回
 * MidsceneUsageMetrics: { totalPromptTokens, totalCompletionTokens, totalTokens,
 * totalCachedInput, calls, byIntent, byModel }。之前只用 agent._unstableLogContent()
 * （官方自己标了不稳定，字段名是按合理猜测写的）导致实测读不到任何 token 数据——
 * 大概率是因为装的这个版本 _unstableLogContent() 返回结构跟猜测的对不上，agent.metrics
 * 是更可靠的正式 API，这里作为第一优先级；老版本 Midscene 没有这个 getter 时才退回
 * _unstableLogContent 兜底。两条路都读不到就返回 null，不阻断主流程——截图和执行
 * 结果本身不依赖这个数据。每次调用前都是 new 出来的全新 PlaywrightAgent 实例
 * （见下面 executeUiAction），所以这里读到的是"这一步"的用量，不是跨步骤累积值。
 */
function extractTokenUsage(agent: any): Record<string, unknown> | null {
  try {
    const metrics = agent?.metrics;
    if (metrics && typeof metrics.totalTokens === "number") {
      return {
        prompt_tokens: metrics.totalPromptTokens ?? 0,
        completion_tokens: metrics.totalCompletionTokens ?? 0,
        total_tokens: metrics.totalTokens,
        cached_tokens: metrics.totalCachedInput ?? 0,
        calls: metrics.calls ?? 0,
      };
    }
    if (metrics) {
      console.warn("[executor] agent.metrics 存在但结构跟预期不符（没有 totalTokens 数字字段）:", metrics);
    }
  } catch (err) {
    console.warn("[executor] 读取 agent.metrics 失败，尝试 _unstableLogContent 兜底:", err);
  }

  try {
    if (typeof agent._unstableLogContent !== "function") {
      console.warn("[executor] 当前 Midscene 版本既没有 agent.metrics 也没有 _unstableLogContent，读不到 token 用量");
      return null;
    }
    const logContent = agent._unstableLogContent();
    const entries: any[] = Array.isArray(logContent) ? logContent : (logContent?.logs ?? [logContent]);

    let promptTokens = 0;
    let completionTokens = 0;
    let totalTokens = 0;
    let found = false;

    for (const entry of entries ?? []) {
      const usage = entry?.tokenUsage ?? entry?.usage ?? entry?.token_usage;
      if (!usage) continue;
      found = true;
      promptTokens += usage.prompt_tokens ?? usage.promptTokens ?? usage.input_tokens ?? 0;
      completionTokens += usage.completion_tokens ?? usage.completionTokens ?? usage.output_tokens ?? 0;
      totalTokens += usage.total_tokens ?? usage.totalTokens ?? 0;
    }

    if (!found) {
      console.warn("[executor] _unstableLogContent 兜底也没解析出 token 用量，原始返回值:", JSON.stringify(logContent).slice(0, 500));
      return null;
    }
    return {
      prompt_tokens: promptTokens,
      completion_tokens: completionTokens,
      total_tokens: totalTokens || promptTokens + completionTokens,
    };
  } catch (err) {
    // _unstableLogContent 顾名思义随时可能改签名/抛错，读 token 用量失败不能影响
    // 步骤本身的执行结果，静默降级即可
    console.warn("[executor] 读取 token 用量失败（不影响执行结果）:", err);
    return null;
  }
}

/**
 * 建一个 Android Device + Agent。轻量、不缓存——同一台设备重复 new AndroidDevice(udid)
 * 拿到的还是设备当下真实状态（App 有没有登录、在哪个页面都是设备自己保存的），见文件顶部
 * Session 接口的说明。
 *
 * 审计缺口补充：udid 不再从 Worker 自己的 .env 读固定值——由后端「设备管理」页面
 * 登记后随任务动态下发（task.device_config.udid），同一个 Worker 现在能按需服务
 * 归属它的多台设备，不是死绑一台。deviceConfig 缺失/没给 udid 说明后端那边设备
 * 占用逻辑有问题（理论上不该发生，因为后端占用不到设备就不会派发任务），这里报错
 * 而不是静默退化猜一个，避免用错设备。
 */
async function buildAndroidAgent(
  deviceConfig: UiTask["device_config"],
  logs: string[],
  modelConfig: MidsceneModelConfig,
): Promise<any> {
  const { AndroidDevice, AndroidAgent } = await loadAndroidModule();
  const udid = deviceConfig?.udid;
  if (!udid) {
    throw new Error("任务没有携带 Android 设备连接信息（device_config.udid 为空）——检查后端「设备管理」页面是否登记了设备");
  }
  logs.push(`使用设备: ${udid}`);
  const device = new AndroidDevice(udid, config.androidAdbPath ? { androidAdbPath: config.androidAdbPath } : undefined);
  return new AndroidAgent(device, { modelConfig });
}

/**
 * 建一个 iOS Agent，直连提前手动起好的 WebDriverAgent（Midscene 不负责启动 WDA）。
 * aiActionContext 是官方给"遇到系统权限/通知弹窗自动处理"设计的真实机制——需求文档
 * 7.7 节原来写的 autoAcceptAlerts 布尔开关是一期设计阶段没查实际 API 的错误假设，
 * 这里按官方文档 agentFromWebDriverAgent() 的真实签名实现。
 *
 * 审计缺口补充：wda_host/wda_port 同样不再从 .env 读固定值，随任务下发，理由同上。
 */
async function buildIosAgent(
  deviceConfig: UiTask["device_config"],
  autoGrantPermissions: boolean,
  modelConfig: MidsceneModelConfig,
): Promise<any> {
  const { agentFromWebDriverAgent } = await loadIosModule();
  if (!deviceConfig?.wda_host || !deviceConfig?.wda_port) {
    throw new Error("任务没有携带 iOS 设备连接信息（device_config.wda_host/wda_port 为空）——检查后端「设备管理」页面是否登记了设备");
  }
  return await agentFromWebDriverAgent({
    wdaHost: deviceConfig.wda_host,
    wdaPort: deviceConfig.wda_port,
    modelConfig,
    ...(autoGrantPermissions ? { aiActionContext: "遇到系统权限、通知或信任设备弹窗时，自动点击允许/同意" } : {}),
  });
}

/**
 * App 初始化策略——只在 platform!=web 且这一步是 navigate（= 启动 App）时调用一次，
 * 不是每步都跑。iOS 目前没有查到跟 Android runAdbShell 对等的"任意 shell 命令"能力
 * （WDA/XCUITest 协议本身没有这个概念），reset_mode/app_install_url 对 iOS 暂不生效，
 * 只追加一条 warning，不假装支持一个查不到实现方式的功能、也不报错阻断执行。
 */
async function applyAppLaunchPolicy(
  platform: "android" | "ios",
  agent: any,
  packageOrBundleId: string,
  policy: NonNullable<UiTask["app_launch_policy"]>,
  logs: string[],
): Promise<void> {
  if (platform === "ios") {
    if (policy.reset_mode === "full_reset" || policy.app_install_url) {
      logs.push("iOS 暂不支持 App 完全重置/远程安装（reset_mode/app_install_url 不生效），仅支持启动 App");
    }
    return;
  }

  // Android：runAdbShell 是官方文档确认的真实 API，可以直接跑任意 adb shell 命令
  const runAdbShell = (cmd: string) =>
    typeof agent.runAdbShell === "function" ? agent.runAdbShell(cmd) : agent.runAdbCommand?.(cmd);

  if (policy.app_install_url) {
    logs.push(`下载并安装 App: ${policy.app_install_url}`);
    const fs = await import("node:fs/promises");
    const os = await import("node:os");
    const path = await import("node:path");
    const res = await fetch(policy.app_install_url);
    if (!res.ok) throw new Error(`下载 apk 失败: HTTP ${res.status}`);
    const apkPath = path.join(os.tmpdir(), `ui-worker-${Date.now()}.apk`);
    await fs.writeFile(apkPath, Buffer.from(await res.arrayBuffer()));
    await runAdbShell(`install -r ${apkPath}`);
    await fs.unlink(apkPath).catch(() => {});
  }

  if (policy.reset_mode === "full_reset") {
    logs.push(`重置 App 数据: pm clear ${packageOrBundleId}`);
    await runAdbShell(`pm clear ${packageOrBundleId}`);
  }

  for (const permission of policy.auto_grant_permissions ?? []) {
    await runAdbShell(`pm grant ${packageOrBundleId} ${permission}`).catch((err: any) =>
      logs.push(`授权 ${permission} 失败（不阻断执行）: ${err?.message ?? err}`)
    );
  }
}

/**
 * 移动端截图方法名没有在官方文档里查到确凿证据（跟 Web 端 page.screenshot() 是不是
 * 同名未经验证），这里按常见候选方法名依次尝试，防御式处理——跟 extractTokenUsage()
 * 遇到官方 API 不确定时的处理方式是同一个原则：宁可读不到告警提示，不要猜错方法名
 * 让整个步骤直接崩溃。实机跑通后应该把这里改成确认过的那一个方法名，不用继续都试一遍。
 */
async function captureMobileScreenshot(agent: any): Promise<Buffer | null> {
  const candidates = [
    () => agent.device?.screenshotBase64?.(),
    () => agent.device?.takeScreenshot?.(),
    () => agent.page?.screenshotBase64?.(),
    () => agent._page?.screenshotBase64?.(),
  ];
  for (const candidate of candidates) {
    try {
      const base64 = await candidate();
      if (typeof base64 === "string" && base64.length > 0) {
        return Buffer.from(base64, "base64");
      }
    } catch {
      // 试下一个候选方法名
    }
  }
  console.warn("[executor] 没能找到可用的移动端截图方法，跳过截图——需要对照实际装的 @midscene/android|ios 版本确认正确方法名");
  return null;
}

export async function executeUiAction(task: UiTask): Promise<ExecResult> {
  const logs: string[] = [];
  const stepConfig = task.step_config;
  const actionHint = stepConfig.action_hint as string | undefined;
  const instruction = (stepConfig.instruction as string | undefined) ?? "";
  const value = stepConfig.value as string | undefined;
  const platform = task.platform ?? "web";

  const modelConfig = buildModelConfig(task.model_config);

  // Web 走缓存的 session（浏览器 page 是有状态资源，同场景要复用）；Android/iOS
  // 轻量现建，见文件顶部关于 Session 接口的说明
  let page: Page | undefined;
  let agent: any;
  let activeSession: Session | undefined;
  if (platform === "web") {
    activeSession = await getSession(task.scenario_id ?? task.ui_task_id, !!task.debug_visible);
    page = activeSession.page;
    agent = new PlaywrightAgent(page, { modelConfig });
  } else if (platform === "android") {
    agent = await buildAndroidAgent(task.device_config, logs, modelConfig);
  } else {
    agent = await buildIosAgent(task.device_config, !!task.app_launch_policy?.auto_grant_permissions?.length, modelConfig);
  }

  // 截图不再落 Worker 本地磁盘——直接拿 Buffer，成功执行完再统一调
  // uploadScreenshot() 传给 backend（见下方成功/失败两个分支）。不依赖
  // Worker/backend 共享文件系统，Worker 装在用户自己电脑上也能正常工作。
  const takeScreenshot = async (): Promise<Buffer | null> => {
    if (page) {
      return await page.screenshot();
    }
    return captureMobileScreenshot(agent);
  };

  const uploadScreenshotSafely = async (): Promise<string | null> => {
    const buffer = await takeScreenshot().catch(() => null);
    if (!buffer) return null;
    try {
      return await uploadScreenshot(task.ui_task_id, "after.png", buffer);
    } catch (err) {
      logs.push(`截图已生成但上传到 backend 失败，报告里将看不到这张图: ${err}`);
      return null;
    }
  };

  try {
    logs.push(`执行动作: ${actionHint ?? "(未指定 action_hint)"} — ${instruction} [platform=${platform}]`);

    switch (actionHint) {
      case "save_storage_state": {
        const targetSession = (task.scenario_id ? sessions.get(task.scenario_id) : undefined) || Array.from(sessions.values())[0];
        if (targetSession && targetSession.context) {
          const storageStatePath = path.join(process.cwd(), "storage_state.json");
          await targetSession.context.storageState({ path: storageStatePath });
          logs.push(`已成功将当前浏览器的全量登录凭证 (Cookie/LocalStorage) 保存到文件 ${storageStatePath}`);
        } else {
          throw new Error("当前未检测到任何处于打开状态的调试浏览器窗口，请先点击「打开调试页面」");
        }
        break;
      }
      case "navigate":
      case "clear_storage":
        if (page) {
          const targetUrl = value ?? instruction;

          // 智能感知 + 显式动作：当 action_hint 显式指定为 clear_storage，
          // 或打开的 URL 包含 /login / signin，或指令包含“重新登录”、“未登录”时，
          // 自动重置清空 Cookie 与 LocalStorage，确保从 100% 干净的未登录态开始测试。
          const lowerUrl = targetUrl.toLowerCase();
          const lowerInst = instruction.toLowerCase();
          if (
            actionHint === "clear_storage" ||
            lowerUrl.includes("/login") ||
            lowerUrl.includes("signin") ||
            lowerInst.includes("重新登录") ||
            lowerInst.includes("未登录") ||
            lowerInst.includes("退出登录") ||
            lowerInst.includes("清除登录态")
          ) {
            logs.push("已清空当前 Context 的 Cookie 与 LocalStorage 登录态，准备进行未登录/完整登录流程测试...");
            if (activeSession && activeSession.context) {
              await activeSession.context.clearCookies().catch(() => {});
            }
            await page.evaluate(() => {
              try { localStorage.clear(); sessionStorage.clear(); } catch (_) {}
            }).catch(() => {});
          }

          await page.goto(targetUrl, { waitUntil: "domcontentloaded" });
          await page.waitForLoadState("networkidle", { timeout: 5000 }).catch(() => {});
        } else {
          // 移动端 navigate = 启动 App（value/instruction 填包名或 bundle ID），
          // App 初始化策略（重置数据/远程安装/权限预授权）在真正启动前跑一次，
          // 不是每步都跑——只有这个"启动"步骤才是语义上合适的时机
          const target = value ?? instruction;
          if (task.app_launch_policy && (platform === "android" || platform === "ios")) {
            await applyAppLaunchPolicy(platform, agent, target, task.app_launch_policy, logs);
          }
          await agent.launch(target);
        }
        break;
      case "assert":
        // aiAssert 失败会抛错，走 catch 分支记为失败，不是系统异常
        await agent.aiAssert(instruction);
        break;
      case "assert_visual_precision":
        // 这个 action_hint 不需要 Midscene 做任何 AI 判断，只负责截图；
        // 确定性比对由后端收到回调后调用 ui_comparison 引擎完成（见
        // backend/app/modules/ui_automation/api.py::_run_design_comparison）
        break;
      case "wait":
        if (page && value && !Number.isNaN(Number(value))) {
          await page.waitForTimeout(Number(value) * 1000);
        } else {
          // aiWaitFor 是 Midscene 官方给"等到某个条件成立"场景设计的专用方法
          // （按 checkIntervalMs 轮询断言，不是每次都重新走一遍完整的 aiAction
          // 规划流程），比用通用 aiAction 硬凑"等待"语义更准确也更省；三端通用
          await agent.aiWaitFor(instruction || "页面已加载完成且稳定", { timeoutMs: 15000 });
        }
        break;
      // tap/input 是最常见的两种动作，改成调用 Midscene 官方的"即时动作"接口
      // （aiTap/aiInput）而不是通用 aiAction——aiAction 会先做一次"任务规划"再定位，
      // 两次模型调用；aiTap/aiInput 跳过规划直接定位，实测能省掉一大块 token
      // （见 https://midscenejs.com/faq 关于 Instant Action 的说明）。三端 Agent
      // 共用同一套动作接口（官方文档确认），不需要按平台分支。scroll/swipe
      // 这类缺少结构化方向参数、硬解析自然语言里的方向不可靠，暂时还是走 aiAction
      case "tap": {
        // ── 下拉选项点击核心策略 ──────────────────────────────────────────
        // 结合 DOM 真实诊断日志：
        // 目标下拉容器类名为 .cat-dropdown（包含 22 个子节点，包含 "游戏周边", "游戏", "玩具" 等）
        // 策略：
        // 1. 优先在 .cat-dropdown、[class*="dropdown"]、[class*="select-list"] 等容器中检索可见文字节点
        // 2. 特别注意：跳过分类/分组标题（如 "游戏周边"），精准选中可选项（如 "游戏"）或"第一个"有效可选项
        // ──────────────────────────────────────────────────────────────────
        let dropdownHandled = false;
        if (page) {
          const instLower = instruction.toLowerCase();
          const wantFirst = instruction.includes('第一个') || instruction.includes('第一项') ||
                            instruction.includes('首个') || instruction.includes('任意');

          console.log(`[tap-debug] 执行 tap 点击指令: "${instruction}"`);

          // 精准与通用选择器结合
          const optionCandidateSelectors = [
            '.cat-dropdown > *',                     // 针对当前站点的下拉菜单容器
            '[class*="cat-dropdown"] > *',
            '[role="option"]',                       // ARIA 标准
            '.el-select-dropdown__item',             // Element UI / Element Plus
            '.ant-select-item-option',               // Ant Design Vue
            '.n-base-select-option',                 // Naive UI
            '.el-dropdown-menu__item',               // Element Plus 下拉菜单
            '.ant-dropdown-menu-item',               // Ant Design Dropdown
            'div[class*="dropdown"] li',             // 通用浮层列表项
            'div[class*="dropdown"] div[class*="item"]',
            'div[class*="select"] div[class*="item"]',
          ];

          for (const sel of optionCandidateSelectors) {
            try {
              const visibleOptions = page.locator(sel).filter({ visible: true });
              const count = await visibleOptions.count();
              if (count === 0) continue;

              console.log(`[tap-debug] 选择器「${sel}」找到 ${count} 个可见子节点`);

              // 收集所有候选选项，过滤掉分组标题（如 className 包含 title/header/group 或样式特征）
              const validCandidates: Array<{ index: number; text: string; isTitle: boolean }> = [];
              for (let i = 0; i < Math.min(count, 30); i++) {
                const item = visibleOptions.nth(i);
                const txt = ((await item.textContent()) || '').trim();
                if (!txt || txt.length > 50) continue;

                // 判断是否可能为分组标题（启发式：若后续兄弟节点缩进或类名包含 header/title/group）
                const isTitle = await item.evaluate((el) => {
                  const cls = (el.className && typeof el.className === 'string') ? el.className.toLowerCase() : '';
                  if (cls.includes('title') || cls.includes('header') || cls.includes('group') || cls.includes('disabled')) return true;
                  // 如果只有纯文字无点击响应绑定，或者字号/颜色明显与选项不同
                  const style = window.getComputedStyle(el);
                  if (style.fontWeight === 'bold' || style.fontWeight === '700' || style.cursor === 'default') {
                    // 检查下一个兄弟节点是否存在且为普通选项
                    return true;
                  }
                  return false;
                }).catch(() => false);

                validCandidates.push({ index: i, text: txt, isTitle });
              }

              console.log(`[tap-debug] 过滤得到 ${validCandidates.length} 个候选文本节点:`, validCandidates.map(c => `${c.text}${c.isTitle ? '(标题)' : ''}`).join(', '));

              if (validCandidates.length > 0) {
                let targetCandidate = validCandidates.find(c => !c.isTitle && instLower.includes(c.text.toLowerCase()));

                if (!targetCandidate && wantFirst) {
                  // 取第一个非标题的可选项；若全为标题，取第一个
                  targetCandidate = validCandidates.find(c => !c.isTitle) || validCandidates[0];
                }

                if (!targetCandidate && !wantFirst) {
                  // 未明确指定“第一个”也未精确匹配上时，退化匹配包含非标题选项
                  targetCandidate = validCandidates.find(c => !c.isTitle) || validCandidates[0];
                }

                if (targetCandidate) {
                  const targetLocator = visibleOptions.nth(targetCandidate.index);
                  await targetLocator.scrollIntoViewIfNeeded();

                  // 使用 Playwright 鼠标精准计算中心点原生点击，兼顾 hover 与 click
                  const box = await targetLocator.boundingBox();
                  if (box) {
                    await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
                  } else {
                    await targetLocator.click({ force: true, timeout: 3000 });
                  }

                  await page.waitForTimeout(400);
                  console.log(`[tap-debug] ✅ 成功点击目标下拉选项: 「${targetCandidate.text}」`);
                  logs.push(`[dropdown] ✅ 已成功点击下拉选项「${targetCandidate.text}」`);
                  dropdownHandled = true;
                  break;
                }
              }
            } catch (e) {
              console.log(`[tap-debug] 选择器「${sel}」尝试失败: ${e}`);
            }
          }
        }

        if (dropdownHandled) break;

        // 没有检测到下拉选项，或者点击未处理成功，走 AI 视觉点击
        console.log(`[tap-debug] 未能精准拦截下拉选项点击，走 agent.aiTap("${instruction}")`);
        await agent.aiTap(instruction);
        break;
      }
      case "input": {
        // aiInput(value, locatePrompt)：value 是要填的文本，instruction 是"填到哪个字段"的描述
        const textToInput = value ?? instruction;
        let inputHandled = false;

        if (page) {
          try {
            // 优先 1：用 DOM 智能搜寻匹配 instruction 的 <input> / <textarea> / contenteditable
            const inputTarget = await page.evaluate(({ inst }) => {
              const instLower = inst.toLowerCase();
              const inputs = Array.from(document.querySelectorAll('input, textarea, [contenteditable="true"]'))
                .filter(el => {
                  const style = window.getComputedStyle(el);
                  const rect = el.getBoundingClientRect();
                  return style.display !== 'none' && style.visibility !== 'hidden' && style.opacity !== '0' && rect.width > 0 && rect.height > 0 && (el as HTMLInputElement).type !== 'hidden' && (el as HTMLInputElement).type !== 'file';
                });

              let matchedInput: HTMLElement | null = null;

              // 尝试 1: placeholder / aria-label / name 包含 instruction
              matchedInput = (inputs.find(el => {
                const ph = (el as HTMLInputElement).placeholder || el.getAttribute('aria-label') || el.getAttribute('name') || '';
                return ph && (ph.toLowerCase().includes(instLower) || instLower.includes(ph.toLowerCase()));
              }) as HTMLElement) || null;

              // 尝试 2: 附近 label / 容器提示文字包含 instruction（如“模型标签”、“模型名称”）
              if (!matchedInput) {
                matchedInput = (inputs.find(el => {
                  let curr: HTMLElement | null = el as HTMLElement;
                  for (let depth = 0; depth < 5 && curr && curr !== document.body; depth++) {
                    const parent = curr.parentElement;
                    if (parent) {
                      const txt = parent.innerText || '';
                      // 包含 instruction 的描述（且没有包含大量无关字）
                      if (txt.toLowerCase().includes(instLower) && txt.length < 200) return true;
                    }
                    curr = curr?.parentElement || null;
                  }
                  return false;
                }) as HTMLElement) || null;
              }

              if (matchedInput) {
                matchedInput.scrollIntoView({ block: 'center' });
                const rect = matchedInput.getBoundingClientRect();
                const ph = (matchedInput as HTMLInputElement).placeholder || '';
                return {
                  x: rect.left + rect.width / 2,
                  y: rect.top + rect.height / 2,
                  placeholder: ph,
                };
              }
              return null;
            }, { inst: instruction }).catch(() => null);

            if (inputTarget) {
              console.log(`[input-debug] 定位到输入框坐标 (${Math.round(inputTarget.x)}, ${Math.round(inputTarget.y)}), placeholder="${inputTarget.placeholder}"`);
              await page.mouse.click(inputTarget.x, inputTarget.y);
              await page.waitForTimeout(200);

              // 物理按键全选清空并录入文本
              await page.keyboard.press('Control+A').catch(() => {});
              await page.keyboard.press('Backspace').catch(() => {});
              await page.keyboard.insertText(textToInput);
              await page.waitForTimeout(300);

              // 关键逻辑：如果输入框提示“回车”、或指令/placeholder 包含“标签/tag/搜索”，输入后自动按 Enter 键触发提交生成 Tag
              const needEnter = inputTarget.placeholder.includes('回车') ||
                                inputTarget.placeholder.includes('标签') ||
                                instruction.includes('标签') ||
                                instruction.includes('tag');
              if (needEnter) {
                await page.keyboard.press('Enter');
                await page.waitForTimeout(300);
                console.log(`[input-debug] 成功填入「${textToInput}」并按下 Enter 生成标签`);
                logs.push(`[input] 已在输入框填入「${textToInput}」并按下 Enter 键生成标签`);
              } else {
                console.log(`[input-debug] 成功填入「${textToInput}」`);
                logs.push(`[input] 已成功在 DOM 输入框填入「${textToInput}」`);
              }
              inputHandled = true;
            }
          } catch (e) {
            console.log(`[input-debug] DOM 填入尝试异常: ${e}`);
          }
        }

        if (!inputHandled) {
          // 兜底走 Midscene AI 视觉定位输入
          console.log(`[input-debug] 走 agent.aiInput("${textToInput}", "${instruction}")`);
          await agent.aiInput(textToInput, instruction);

          // 同样兜底逻辑：如果是标签/带回车的输入，在 AI aiInput 后也补一次 Enter
          if (page) {
            const needEnter = instruction.includes('标签') || instruction.includes('tag') || instruction.includes('回车');
            if (needEnter) {
              await page.waitForTimeout(300);
              await page.keyboard.press('Enter').catch(() => {});
              console.log(`[input-debug] aiInput 完成后补按 Enter 键生成标签`);
              logs.push(`[input] aiInput 后自动按下 Enter 键生成标签`);
            }
          }
        }
        break;
      }
      case "upload": {
        // Midscene 官方 FAQ 明确说明文件上传场景的最佳实践——
        // 纯视觉 aiTap 直接点击容易触发操作系统的原生文件选择弹窗（弹出 Linux GTK 窗口
        // 遮挡网页并阻塞 Chromium 事件循环）。
        // 正确的自动化策略：优先通过 DOM 属性/标签/上下文文本智能锚定对应的 <input type="file">，
        // 自动将该组件平滑滚动到屏幕中央 (scrollIntoView)，直接用 Playwright setInputFiles 注入
        // 文件。这样既不会弹出 OS 原生文件弹窗，又能自动下滑页面定位后续的上传控件！
        if (!page) {
          throw new Error("upload 动作目前只支持 Web 平台");
        }
        if (!value) {
          throw new Error("upload 步骤没有指定文件路径（value 为空）——instruction 只描述"
            + "\"点哪个按钮\"，文件路径必须填在 value 里，不能写进 instruction 那一句话里");
        }
        const fs = await import("node:fs/promises");
        try {
          await fs.access(value);
        } catch {
          throw new Error(
            `文件不存在或 Worker 读不到: ${value}——注意这个路径必须是运行 ui-worker 的` +
            `这台机器上能访问到的绝对路径，不是发起测试请求的浏览器/客户端机器`
          );
        }

        const fileInputLocator = page.locator('input[type="file"]');
        const fileInputCount = await fileInputLocator.count().catch(() => 0);

        // 优先策略 1：如果页面上只有一个 <input type="file">，直接滚动并注入
        if (fileInputCount === 1) {
          logs.push('页面包含唯一一个 <input type="file">，自动滚动并注入文件');
          const targetInput = fileInputLocator.first();
          await targetInput.scrollIntoViewIfNeeded().catch(() => {});
          await targetInput.evaluate((el: HTMLInputElement) => {
            (el.parentElement || el).scrollIntoView({ block: "center", behavior: "smooth" });
            el.dispatchEvent(new Event("change", { bubbles: true }));
            el.dispatchEvent(new Event("input", { bubbles: true }));
          }).catch(() => {});
          await page.waitForTimeout(300);
          await targetInput.setInputFiles(value);
          break;
        }

        // 策略二：当页面上同时存在多个 <input type="file"> 时（包含“模型文件”、“封面”、“模型图片”等多处上传区域），
        // 通过专属规则与 DOM 独立容器隔离（防止祖先节点文本污染）智能精准定位对应的输入框。
        if (fileInputCount > 1) {
          logs.push(`页面上同时存在 ${fileInputCount} 个 <input type="file">，开启隔离容器 DOM 匹配...`);
          const matchedIndex = await page.evaluate(
            ({ instructionText }) => {
              const inputs = Array.from(document.querySelectorAll('input[type="file"]'));
              if (inputs.length === 0) return -1;

              const instLower = instructionText.toLowerCase();

              // 1. 规则提速与精确定向：针对模型主文件 (STL / ZIP)
              if (instLower.includes("模型文件") || instLower.includes("stl") || instLower.includes("zip")) {
                const foundIdx = inputs.findIndex((input) => {
                  let curr: HTMLElement | null = input as HTMLElement;
                  while (curr && curr !== document.body && curr.querySelectorAll('input[type="file"]').length <= 1) {
                    const txt = curr.innerText || "";
                    if (txt.includes("模型文件") || txt.includes("STL") || txt.includes("zip") || txt.includes("源文件")) return true;
                    curr = curr.parentElement;
                  }
                  return false;
                });
                if (foundIdx !== -1) return foundIdx;
                return 0; // 兜底返回第 1 个上传框（主文件）
              }

              // 2. 规则提速与精确定向：针对模型封面 (JPG/PNG 封面)
              if (instLower.includes("封面")) {
                const foundIdx = inputs.findIndex((input) => {
                  let curr: HTMLElement | null = input as HTMLElement;
                  while (curr && curr !== document.body && curr.querySelectorAll('input[type="file"]').length <= 1) {
                    const txt = curr.innerText || "";
                    if (txt.includes("封面")) return true;
                    curr = curr.parentElement;
                  }
                  return false;
                });
                if (foundIdx !== -1) return foundIdx;
                if (inputs.length >= 2) return 1; // 兜底返回第 2 个上传框（封面）
              }

              // 3. 规则提速与精确定向：针对模型实物照片/图片 (JPG/PNG 图片)
              if (instLower.includes("实物") || instLower.includes("照片") || (instLower.includes("图片") && !instLower.includes("封面"))) {
                const foundIdx = inputs.findIndex((input) => {
                  let curr: HTMLElement | null = input as HTMLElement;
                  while (curr && curr !== document.body && curr.querySelectorAll('input[type="file"]').length <= 1) {
                    const txt = curr.innerText || "";
                    if (txt.includes("实物") || txt.includes("照片") || txt.includes("截图") || (txt.includes("图片") && !txt.includes("封面"))) return true;
                    curr = curr.parentElement;
                  }
                  return false;
                });
                if (foundIdx !== -1) return foundIdx;
                if (inputs.length >= 3) return 2; // 兜底返回第 3 个上传框（实物图片）
              }

              // 4. 通用文本匹配（严格限制在独占容器内部，防止继承父级全局 DOM 文本）
              const words = instructionText
                .replace(/(上传|选择|文件|图片|区域|按钮|点击|或者|拖拽)/g, " $1 ")
                .split(/[\s,，、_:\-—()（）]+/)
                .filter((s: string) => s.trim().length >= 1);

              let bestIndex = -1;
              let maxScore = -1;

              inputs.forEach((input, idx) => {
                let score = 0;
                // 核心：当父节点包含多个 input[type="file"] 时，必须停止向上向上寻找，防止继承全页面的文本
                let curr: HTMLElement | null = input as HTMLElement;
                let combinedText = "";
                while (curr && curr !== document.body) {
                  if (curr.querySelectorAll('input[type="file"]').length > 1) {
                    break; // 遇到包含多个 input 的公共父容器，立即停止
                  }
                  combinedText += " " + (curr.innerText || curr.getAttribute("aria-label") || curr.getAttribute("placeholder") || curr.className || "");
                  if (input.id) {
                    const label = document.querySelector(`label[for="${input.id}"]`);
                    if (label) combinedText += " " + (label.innerText || "");
                  }
                  curr = curr.parentElement;
                }

                for (const token of words) {
                  if (token.length > 0 && combinedText.includes(token)) {
                    score += token.length * 3;
                  }
                }

                if (score > maxScore && score > 0) {
                  maxScore = score;
                  bestIndex = idx;
                }
              });

              return bestIndex;
            },
            { instructionText: instruction }
          ).catch((err) => {
            console.error("[executor] DOM 智能关联计算失败:", err);
            return -1;
          });

          if (matchedIndex >= 0 && matchedIndex < fileInputCount) {
            logs.push(`通过 DOM 文本关联精准匹配到第 ${matchedIndex + 1}/${fileInputCount} 个 <input type="file">，平滑滚动并注入文件`);
            const targetInput = fileInputLocator.nth(matchedIndex);
            // 自动下滑/平滑滚动至屏幕中央
            await targetInput.scrollIntoViewIfNeeded().catch(() => {});
            await targetInput.evaluate((el: HTMLInputElement) => {
              (el.parentElement || el).scrollIntoView({ block: "center", behavior: "smooth" });
              el.dispatchEvent(new Event("change", { bubbles: true }));
              el.dispatchEvent(new Event("input", { bubbles: true }));
            }).catch(() => {});
            await page.waitForTimeout(400);
            await targetInput.setInputFiles(value);
            break;
          }
        }

        // 兜底策略 3：若 DOM 无法准确定位（如纯拖拽区域/iframe 隐藏组），才使用 aiTap + filechooser
        logs.push("DOM 定位未完全命中，尝试 aiTap 点击并拦截 filechooser 兜底...");
        let uploadHandled = false;
        const onFileChooser = (fileChooser: any) => {
          uploadHandled = true;
          fileChooser.setFiles(value).catch((err: any) =>
            console.error("[executor] filechooser.setFiles 失败:", err)
          );
        };
        page.on("filechooser", onFileChooser);
        try {
          await agent.aiTap(instruction);
          await page.waitForTimeout(1000);
        } catch (tapErr) {
          logs.push(`aiTap 异常: ${tapErr}`);
        } finally {
          page.off("filechooser", onFileChooser);
        }
        if (uploadHandled) {
          logs.push("点击触发了 filechooser 事件并成功注入文件");
          break;
        }

        throw new Error(
          `上传处理失败：未定位到匹配的 <input type="file">，且点击未触发文件选择事件。` +
          `请检查 instruction 指令描述（需包含“上传模型文件”、“模型封面”、“模型图片”等控件区域说明文字）。`
        );
      }
      case "auto":
      default: {
        // 先检测是否有下拉弹出层展开——即使 action_hint 是 auto/其他，
        // 只要页面当前有展开的下拉框，优先用 DOM 精准点击，不走 AI 规划（省 token、更准确）
        if (page) {
          const hasDropdown = await page.evaluate(() => {
            function isVisibleDropdown(el: Element): boolean {
              const style = window.getComputedStyle(el);
              const rect = el.getBoundingClientRect();
              if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
              if (rect.width < 50 || rect.height < 30) return false;
              if (rect.top < 0 || rect.bottom > window.innerHeight || rect.left < 0) return false;
              const pos = style.position;
              if (pos !== 'absolute' && pos !== 'fixed') return false;
              const children = Array.from(el.children).filter(c => {
                const cr = c.getBoundingClientRect();
                return cr.width > 0 && cr.height > 0;
              });
              return children.length >= 2;
            }
            const frameworkSels = '.el-select-dropdown, .ant-select-dropdown, [role="listbox"], [role="menu"], .n-base-select-menu, .v-menu__content, .multiselect__content, .vs__dropdown-menu';
            const frameworkEls = Array.from(document.querySelectorAll(frameworkSels)).filter(isVisibleDropdown);
            if (frameworkEls.length > 0) return true;
            const all = Array.from(document.querySelectorAll('ul, div, nav'));
            return all.some(isVisibleDropdown);
          }).catch(() => false);

          if (hasDropdown) {
            logs.push(`[dropdown] (auto/default) 检测到页面有可见下拉弹出层，跳过 AI 规划，改走 DOM 精准点击...`);
            const optionSelectors = [
              '[role="option"]:visible',
              '.el-select-dropdown__item:visible',
              '.ant-select-item-option:visible',
              '.n-base-select-option:visible',
              '[role="listbox"] li:visible',
              '[role="menu"] li:visible',
              'body > ul li:visible, body > div > ul li:visible',
            ];
            const instLower = instruction.toLowerCase();
            const wantFirst = instruction.includes('第一个') || instruction.includes('第一项') ||
                              instruction.includes('首个') || instruction.includes('任意');
            let dropdownDone = false;
            for (const sel of optionSelectors) {
              try {
                const locator = page.locator(sel);
                const count = await locator.count();
                if (count === 0) continue;
                logs.push(`[dropdown] 选择器 "${sel}" 找到 ${count} 个选项`);
                let target = locator.first();
                if (!wantFirst) {
                  for (let i = 0; i < Math.min(count, 30); i++) {
                    const item = locator.nth(i);
                    const txt = (await item.textContent() || '').trim().toLowerCase();
                    if (txt && instLower.includes(txt)) {
                      target = item;
                      logs.push(`[dropdown] 文本匹配到: "${txt}"`);
                      break;
                    }
                  }
                }
                const targetText = (await target.textContent() || '').trim();
                await target.scrollIntoViewIfNeeded();
                await target.click({ force: true, timeout: 3000 });
                await page.waitForTimeout(300);
                logs.push(`[dropdown] ✅ 已点击选项「${targetText}」`);
                dropdownDone = true;
                break;
              } catch { /* 试下一个 */ }
            }

            if (!dropdownDone) {
              // 通用兜底：最大面积弹出容器的第一个叶子节点
              try {
                const fallback = await page.evaluate(({ inst }) => {
                  function isVis(el: Element) {
                    const s = window.getComputedStyle(el);
                    const r = el.getBoundingClientRect();
                    return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 8
                      && r.top >= 0 && r.bottom <= window.innerHeight
                      && (s.position === 'absolute' || s.position === 'fixed');
                  }
                  const containers = Array.from(document.querySelectorAll('ul,div,ol')).filter(isVis)
                    .filter(el => Array.from(el.children).filter(c => {
                      const r = c.getBoundingClientRect();
                      return r.width > 0 && r.height > 8 && (c as HTMLElement).innerText?.trim().length > 0;
                    }).length >= 2);
                  if (!containers.length) return null;
                  containers.sort((a, b) => {
                    const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
                    return (rb.width * rb.height) - (ra.width * ra.height);
                  });
                  const rows = Array.from(containers[0].querySelectorAll('li,div,span,p')).filter(el => {
                    const r = el.getBoundingClientRect(), s = window.getComputedStyle(el);
                    const txt = (el as HTMLElement).innerText?.trim() || '';
                    return r.width > 0 && r.height > 8 && s.display !== 'none' && txt.length > 0 && txt.length < 80 && el.children.length <= 1;
                  });
                  if (!rows.length) return null;
                  const il = inst.toLowerCase();
                  const row = rows.find(el => { const t = (el as HTMLElement).innerText?.trim().toLowerCase(); return t && il.includes(t); }) || rows[0];
                  const rect = row.getBoundingClientRect();
                  return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2, text: (row as HTMLElement).innerText?.trim() };
                }, { inst: instruction }).catch(() => null);
                if (fallback) {
                  await page.mouse.click(fallback.x, fallback.y);
                  await page.waitForTimeout(300);
                  logs.push(`[dropdown] ✅ 兜底点击 (${Math.round(fallback.x)},${Math.round(fallback.y)}) 「${fallback.text}」`);
                  dropdownDone = true;
                }
              } catch { /* 兜底也失败 */ }
            }

            if (dropdownDone) break;
          }
        }
        // 没有检测到下拉，或者下拉处理失败，走 AI 规划
        await agent.aiAction(instruction);
        break;
      }
    }

    const screenshotPath = await uploadScreenshotSafely();
    const tokenUsage = extractTokenUsage(agent);

    // 每次动作成功后，自动将最新 Cookie/localStorage 登录态持久化保存到 storage_state.json
    if (activeSession && activeSession.context) {
      const storageStatePath = path.join(process.cwd(), "storage_state.json");
      await activeSession.context.storageState({ path: storageStatePath }).catch(() => {});
    }

    return {
      success: true,
      responseData: {
        screenshot_path: screenshotPath,
        ...(tokenUsage ? { token_usage: tokenUsage } : {}),
      },
      logs,
    };
  } catch (err: any) {
    const errStr = String(err?.message ?? err);
    if (task.scenario_id && (errStr.includes("closed") || errStr.includes("Target page") || (page && page.isClosed()))) {
      sessions.delete(task.scenario_id);
    }
    // 出错也尽量截一张图，方便排查是页面/设备本身有问题还是 AI 判断错了
    const screenshotPath = await uploadScreenshotSafely();
    const tokenUsage = extractTokenUsage(agent);
    return {
      success: false,
      responseData: {
        screenshot_path: screenshotPath,
        ...(tokenUsage ? { token_usage: tokenUsage } : {}),
      },
      errorMessage: err?.message ?? String(err),
      logs,
    };
  }
}
