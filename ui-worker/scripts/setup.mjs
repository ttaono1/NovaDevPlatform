#!/usr/bin/env node
// 一键安装向导——纯 Node.js 内置模块，不引入新依赖，跨 Windows/Mac/Linux 都能跑
// （前提是已经装了 Node.js，免装 Node 环境的原生安装包是另一个独立课题，这里不做）。
//
// 只问真正必要的配置项：设备连接信息（Android UDID / iOS WDA 地址）现在统一在
// 后端「设备管理」页面登记，不在这里问；ARTIFACTS_DIR 也不需要了，截图直接
// 上传给 backend，不依赖 Worker 和 backend 共享文件系统。
//
// 用法：npm run setup

import { existsSync, writeFileSync, openSync } from "node:fs";
import { execSync, spawn } from "node:child_process";
import { createInterface } from "node:readline/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.join(__dirname, "..");
const envPath = path.join(rootDir, ".env");

const rl = createInterface({ input: process.stdin, output: process.stdout });

async function ask(question, defaultValue = "") {
  const suffix = defaultValue ? ` [${defaultValue}]` : "";
  const answer = (await rl.question(`${question}${suffix}: `)).trim();
  return answer || defaultValue;
}

async function askChoice(question, options) {
  console.log(question);
  options.forEach((opt, i) => console.log(`  ${i + 1}. ${opt}`));
  while (true) {
    const raw = (await rl.question(`请输入序号 [1]: `)).trim() || "1";
    const idx = Number(raw) - 1;
    if (idx >= 0 && idx < options.length) return idx;
    console.log("输入无效，重新来一次");
  }
}

function runInherit(cmd) {
  console.log(`\n> ${cmd}`);
  execSync(cmd, { cwd: rootDir, stdio: "inherit" });
}

function commandExists(cmd) {
  try {
    execSync(process.platform === "win32" ? `where ${cmd}` : `command -v ${cmd}`, { stdio: "ignore" });
    return true;
  } catch {
    return false;
  }
}

function checkNodeVersion() {
  // 项目要求 Node >=20（package.json::engines），Playwright 本身也要求 20+——
  // 版本不够的话后面不管做什么都会失败，与其让用户在某个随机步骤（比如
  // npx playwright install）看一堆看不懂的 Node 内部堆栈，不如一开始就把话说清楚。
  const major = Number(process.versions.node.split(".")[0]);
  if (major < 20) {
    console.error(
      `\n当前 Node.js 版本是 ${process.version}，这个项目要求 Node.js >= 20，安装向导没法继续。\n\n` +
      "升级方法：\n" +
      "  用 nvm（推荐，不影响系统其他项目用的 Node 版本）：\n" +
      "    nvm install 20 && nvm use 20\n" +
      "  没装 nvm 先装：curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.1/install.sh | bash\n" +
      "  （装完 nvm 需要重开一个终端或者 source 一下 shell 配置文件）\n\n" +
      "升级完用 `node --version` 确认是 20.x 以上，再重新跑 `npm run setup`。\n",
    );
    process.exit(1);
  }
}

async function main() {
  console.log("=== ai-testops ui-worker 一键安装向导 ===\n");
  checkNodeVersion();

  // ============ 第一步：区分部署场景，不同场景要问的东西不一样 ============
  // Web 自动化不需要绑定用户自己的电脑，可以放服务器上给多人共用；Android/iOS
  // 必须装在物理连接设备的那台机器上（adb/WDA 只能连它自己所在机器能访问到的设备）
  const deployIdx = await askChoice(
    "这台机器是服务器（仅跑 Web 自动化，给多人共用）还是你自己的电脑（要连本机的 Android/iOS 设备）？",
    ["服务器（仅 Web）", "自己的电脑（要连本机设备）"],
  );
  const isServerDeploy = deployIdx === 0;

  let platform = "web";
  let maxTasksDefault = "5";

  if (isServerDeploy) {
    console.log("\n→ 服务器部署，PLATFORM 固定为 web，不需要处理任何设备相关配置。");
  } else {
    maxTasksDefault = "1";
    const platformIdx = await askChoice("这台电脑要跑哪个平台？", ["web", "android", "ios"]);
    platform = ["web", "android", "ios"][platformIdx];
    if (platform === "android") {
      console.log(
        "\n→ Android 前置条件：机器上装好 adb 并且能连上目标设备（USB 连接 + 开启 USB 调试，" +
        "或者用 adb connect 连模拟器/远程设备），`adb devices` 能看到设备才算准备好。" +
        "\n  还需要装可选依赖，稍后会自动尝试 npm install @midscene/android。" +
        "\n  设备本身要去后端「设备管理」页面登记（UDID + 归属这个 Agent），不在这个向导里配。",
      );
    } else if (platform === "ios") {
      console.log(
        "\n→ iOS 前置条件明显更重：需要 Xcode + WebDriverAgent 项目，且 WebDriverAgent 必须" +
        "【提前手动/脚本启动好】（Midscene 不负责启动 WDA，只负责连接已经在跑的 WDA，默认端口 8100）。" +
        "\n  还需要装可选依赖，稍后会自动尝试 npm install @midscene/ios。" +
        "\n  设备本身要去后端「设备管理」页面登记（wda_host/wda_port + 归属这个 Agent），不在这个向导里配。",
      );
    }
  }

  // ============ 第二步：装依赖 ============
  if (!existsSync(path.join(rootDir, "node_modules"))) {
    runInherit("npm install");
  } else {
    console.log("\n→ node_modules 已存在，跳过 npm install");
  }

  if (platform === "android") {
    try {
      runInherit("npm install @midscene/android");
    } catch {
      console.warn("→ @midscene/android 安装失败，需要手动排查（不阻断向导继续）");
    }
  } else if (platform === "ios") {
    try {
      runInherit("npm install @midscene/ios");
    } catch {
      console.warn("→ @midscene/ios 安装失败，需要手动排查（不阻断向导继续）");
    }
  }

  runInherit("npx playwright install chromium"); // 幂等，已装过会很快跳过

  // ============ 第三步：生成 .env（已存在就不覆盖，不打断用户已有配置） ============
  if (existsSync(envPath)) {
    console.log(`\n→ ${envPath} 已存在，跳过配置问答，直接用现有配置`);
  } else {
    console.log("\n=== 配置 .env（只问必要项，设备连接信息去「设备管理」页面登记） ===\n");

    const backendBaseUrl = await ask("后端地址 BACKEND_BASE_URL", "http://127.0.0.1:8986");
    console.log("\nRedis 必须跟 backend 用的是同一个实例——去 backend/.env 看 REDIS_HOST/PORT/PASSWORD 抄过来：");
    const redisHost = await ask("REDIS_HOST", "127.0.0.1");
    const redisPort = await ask("REDIS_PORT", "6380");
    const redisPassword = await ask("REDIS_PASSWORD（没配就留空）", "");

    console.log(
      "\nMIDSCENE_MODEL_FAMILY 必填，否则执行时会直接报错。按 backend「AI 模型配置」里" +
      "实际用的模型填，常见对照：qwen-vl-max/qwen2.5-vl→qwen2.5-vl，qwen3-vl 系列→qwen3-vl，" +
      "智谱 GLM-V(型号名带 V)→glm-v，火山豆包视觉→doubao-vision。完整列表见 .env.example 注释。",
    );
    const modelFamily = await ask("MIDSCENE_MODEL_FAMILY", "");

    const agentSharedSecret = await ask("AGENT_SHARED_SECRET（backend 没配就留空）", "");
    const agentName = await ask("AGENT_NAME（展示名，随便起）", "ui-worker-local");
    const maxTasks = await ask("MAX_TASKS（并发上限）", maxTasksDefault);

    let androidAdbPath = "";
    if (platform === "android") {
      androidAdbPath = await ask("ANDROID_ADB_PATH（PATH 里已经有 adb 就留空）", "");
    }

    const envContent = `BACKEND_BASE_URL=${backendBaseUrl}
REDIS_HOST=${redisHost}
REDIS_PORT=${redisPort}
REDIS_PASSWORD=${redisPassword}
AGENT_SHARED_SECRET=${agentSharedSecret}
AGENT_NAME=${agentName}
MAX_TASKS=${maxTasks}
AGENT_ID=
HEADLESS=true
SLOW_MO_MS=0
MIDSCENE_MODEL_FAMILY=${modelFamily}
PLATFORM=${platform}
ANDROID_ADB_PATH=${androidAdbPath}
UI_TASK_PAYLOAD_ENCRYPTION_KEY=
`;
    writeFileSync(envPath, envContent, "utf-8");
    console.log(`\n→ 已生成 ${envPath}`);
  }

  rl.close();

  // ============ 第四步：启动（默认后台常驻，全程不需要用户手动介入）============
  // 真实bug复盘：这里原来没装 pm2 时会退回前台启动（stdio: "inherit"，挂在当前终端
  // 会话上），关掉终端/断开 SSH 进程就跟着没了，用户还得自己手动敲 nohup 才能后台
  // 跑——完全违背"一键脚本、不需要用户手动"这个初衷。装了 pm2 就直接用（不再询问，
  // pm2 明显更适合常驻，没有不用的理由）；没装就用 Node 自带的 detached 子进程
  // （效果等同 nohup ... & disown），两条路都不会阻塞终端、不会在关闭窗口时被杀掉。
  const hasPm2 = commandExists("pm2");
  if (hasPm2) {
    runInherit("pm2 start npm --name ui-worker -- start");
    console.log(
      "\n已用 pm2 后台启动。常用命令：pm2 logs ui-worker（看日志）/ " +
      "pm2 restart ui-worker（改完 .env 后重启）/ pm2 stop ui-worker（停止）",
    );
    return;
  }

  const logPath = path.join(rootDir, "worker.log");
  const logFd = openSync(logPath, "a");
  const child = spawn(process.platform === "win32" ? "npm.cmd" : "npm", ["start"], {
    cwd: rootDir,
    detached: true,
    stdio: ["ignore", logFd, logFd],
  });
  child.unref(); // 让子进程完全脱离当前 Node 进程，脚本退出/终端关闭都不会带走它
  writeFileSync(path.join(rootDir, "worker.pid"), String(child.pid), "utf-8");
  console.log(`\n已在后台启动，PID=${child.pid}，日志写到 ${logPath}（关闭终端/断开 SSH 不会跟着停止）`);
  console.log(`看日志: tail -f ${logPath}`);
  console.log(`停止: kill ${child.pid}（PID 也存在 ${path.join(rootDir, "worker.pid")} 里，随时可以 cat 找回）`);
}

main().catch((err) => {
  console.error("安装向导出错:", err);
  rl.close();
  process.exit(1);
});
