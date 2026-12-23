/**
 * 全局 AI 面板 UI 互斥状态总线
 * - 当业务详情页打开内嵌 EntityAiPanel 时，自动收起右上角悬浮 AiChatDrawer，防止双开冲突。
 */
import { ref } from 'vue'

export const globalAiDrawerOpen = ref(false)
const activeEntityPanelClosers = new Set<() => void>()

export function openGlobalAiDrawer() {
  for (const fn of activeEntityPanelClosers) {
    try {
      fn()
    } catch {
      // ignore
    }
  }
  globalAiDrawerOpen.value = true
}

export function closeGlobalAiDrawer() {
  globalAiDrawerOpen.value = false
}

export function notifyEntityPanelOpened(closeSelf?: () => void) {
  globalAiDrawerOpen.value = false
  if (closeSelf) activeEntityPanelClosers.add(closeSelf)
}

export function unregisterEntityPanelCloser(closeSelf?: () => void) {
  if (closeSelf) activeEntityPanelClosers.delete(closeSelf)
}
