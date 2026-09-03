// 探测这台机器有没有可用的图形显示环境——调试模式（debugVisible）需要拉起一个
// 有头（headless:false）浏览器，Linux 上没有 $DISPLAY/$WAYLAND_DISPLAY 就是
// Chromium/Playwright 自己会报的 "Missing X server or $DISPLAY"，这里提前探测出来
// 上报成 Agent 的 has_display 能力，让后端在派发调试任务前就能过滤掉不支持的 Agent，
// 而不是任务发下去了才在 Worker 这边崩溃。纯环境感知，不需要任何人工配置项。
export function detectHasDisplay(): boolean {
  if (process.platform !== "linux") return true; // Windows/macOS 桌面会话默认有 GUI
  return Boolean(process.env.DISPLAY || process.env.WAYLAND_DISPLAY);
}
