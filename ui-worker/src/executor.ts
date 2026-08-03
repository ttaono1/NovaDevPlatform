import { chromium, type Browser, type BrowserContext, type Page } from "playwright";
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
  if (session && session.debugVisible !== debugVisible) {
    await session.context.close().catch(() => {});
    if (session.debugVisible) await session.browser.close().catch(() => {});
    sessions.delete(scenarioId);
    session = undefined;
  }

  // 缓存里的会话不代表还活着——浏览器可能已经崩溃/断开连接（比如共享无头浏览器
  // 被清理进程杀掉、或者调试模式的独立浏览器被用户手动关掉窗口），page.isClosed()
  // 探测不到这种情况，用 browser.isConnected() 才准确；探测到失效就当没有会话，
  // 走下面重新创建，不能把一个已关闭的 page 交出去
  if (session && !session.browser.isConnected()) {
    sessions.delete(scenarioId);
    session = undefined;
  }

  if (!session) {
    const b = debugVisible
      ? await chromium.launch({ headless: false, slowMo: config.slowMoMs || 300 })
      : await getSharedHeadlessBrowser();
    const context = await b.newContext({ viewport: { width: 1280, height: 720 } });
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
    // 可能已经因为浏览器崩溃/断开连接而自然失效了，close() 会抛错——这里只是想
    // 确保清干净，不是想再报一次已经发生过的错误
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
  if (platform === "web") {
    const session = await getSession(task.scenario_id ?? task.ui_task_id, !!task.debug_visible);
    page = session.page;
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
      case "navigate":
        if (page) {
          await page.goto(value ?? instruction, { waitUntil: "domcontentloaded" });
          // domcontentloaded 只等 DOM 结构加载完，3D/WebGL 这类页面这时候画布往往
          // 还没渲染出东西——模型/纹理还在异步加载，紧接着截图会是白屏。这里额外
          // 等一次网络空闲（异步资源基本加载完的信号），但设了超时上限，不能像
          // waitUntil: "networkidle" 那样卡住整次导航——有些页面有持续轮询/WebSocket
          // 永远不会真正空闲，等不到就直接放行，不阻塞整个步骤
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
      case "tap":
        await agent.aiTap(instruction);
        break;
      case "input":
        // aiInput(value, locatePrompt)：value 是要填的文本，instruction 是"填到
        // 哪个字段"的描述；value 没配的话退化用 instruction 兜底，不让这一步直接崩
        await agent.aiInput(value ?? instruction, instruction);
        break;
      case "upload": {
        // Midscene 官方 FAQ 明确说了"没法访问 Chrome 的原生元素，比如文件上传弹窗"——
        // 纯视觉方案天生碰不到操作系统级的原生文件选择器，这不是我们代码没写对，是
        // 这类工具的通用限制。AI 视觉只负责点击"触发上传"的那个按钮/区域（instruction
        // 描述的是这个，不是文件选择器本身）；文件路径怎么真正塞给页面，按下面两级
        // 策略处理，不依赖点击一定会弹出原生对话框这个假设。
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

        // 策略一（优先）：点击 instruction 描述的目标控件 + 拦截 filechooser 事件。
        // 这一步天然"点哪个位置就是哪个位置的 input"，不会跟页面上其他上传控件的
        // <input type="file"> 混淆——一个页面同时有多处上传位置（比如模型文件/封面/
        // 实物图三个连续的上传区域）时，这是唯一能保证"这次 upload 步骤对应的就是
        // instruction 描述的那一个"的办法。常驻监听（page.on 不是一次性的
        // waitForEvent）是因为 agent.aiTap() 可能会"点完看一眼有没有效果，没效果就
        // 重试"，原生弹窗不出现在网页截图里，AI 视觉判断不出"其实已经弹出来了"，可能
        // 重复点击——只监听一次的话，第一次点击触发的弹窗能拦下来，后续重试点击触发
        // 的弹窗就会真的弹出来（此前的真实故障就是这样）。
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
        } finally {
          page.off("filechooser", onFileChooser);
        }
        if (uploadHandled) {
          logs.push("点击目标控件触发了 filechooser 事件，已注入文件（这种方式天然只影响被点击的这一个上传位置）");
          break;
        }

        // 策略二（兜底，仅在点击完全没有触发任何文件选择弹窗时才用）：直接在页面
        // DOM 里找 <input type="file">，setInputFiles 不用弹窗。但只有页面上"唯一
        // 存在一个"该元素时才安全这么做——如果同一个页面有多处上传位置（每处各有
        // 自己的 <input type="file">），没法确定这次 upload 步骤该对应哪一个，
        // 盲选 .first() 只会把文件反复灌进第一个上传位置，后面几个位置"看起来"
        // 上传失败（真实故障：三个连续上传步骤，全部文件都进了第一个位置）——
        // 所以这种情况直接报错，不猜。
        const fileInputLocator = page.locator('input[type="file"]');
        const fileInputCount = await fileInputLocator.count().catch(() => 0);
        if (fileInputCount === 1) {
          logs.push('点击没有触发 filechooser，退回策略二：页面上只有唯一一个 <input type="file">，直接注入文件');
          await fileInputLocator.first().setInputFiles(value);
          break;
        }
        if (fileInputCount > 1) {
          throw new Error(
            `点击目标控件没有触发文件选择弹窗，页面上同时存在 ${fileInputCount} 个 <input type="file">，` +
            `没法确定这次 upload 步骤该对应哪一个（页面上可能有多处上传位置）——检查 instruction 描述` +
            `是否精确指向了这一处上传控件本身（不是模糊的"上传区域"），或者这个控件的点击没有正确` +
            `关联到它自己的 <input type="file">，需要单独针对这个页面结构再处理`
          );
        }
        throw new Error(
          "既没找到唯一可定位的 <input type=\"file\">，点击后也没触发文件选择弹窗——大概率" +
          "是纯拖拽实现（不支持点击选择，只能真的拖文件进去），或者 input 藏在 iframe" +
          "里搜不到。这两种情况目前都不支持，需要单独针对这个页面的实现方式再处理"
        );
      }
      case "auto":
        // "复合动作"——跟 tap/input 特意走即时动作接口（单步精确定位、省 token）相反，
        // 这里显式暴露 Midscene 真正的 aiAction() 规划能力：instruction 可以描述一段
        // 包含多个子动作的目标（比如"向下滚动找到并点击提交按钮"），AI 自己拆解成
        // 多步执行、按需自动滚动查找当前不在视野内的元素，不需要手动把每一步拆成
        // 单独的 tap/scroll 步骤。多一次规划调用，token 消耗比 tap/input 高。
        await agent.aiAction(instruction);
        break;
      default:
        // scroll/swipe 等缺少结构化方向参数，以及未来新增的 action_hint，
        // 走通用的自然语言规划接口兜底（行为跟显式的 auto 一致）
        await agent.aiAction(instruction);
        break;
    }

    const screenshotPath = await uploadScreenshotSafely();
    const tokenUsage = extractTokenUsage(agent);

    return {
      success: true,
      responseData: {
        screenshot_path: screenshotPath,
        ...(tokenUsage ? { token_usage: tokenUsage } : {}),
      },
      logs,
    };
  } catch (err: any) {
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
