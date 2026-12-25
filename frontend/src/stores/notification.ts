/**
 * 站内通知 Pinia Store
 */
import { defineStore } from 'pinia'
import { notificationApi, type Notification } from '@/modules/notification-center/api/notificationApi'

interface ToastItem extends Notification {
  _timerId?: ReturnType<typeof setTimeout>
  _paused?: boolean
}

export const useNotificationStore = defineStore('notification', {
  state: () => ({
    unreadCount: 0,
    featureEnabled: true,
    notifications: [] as Notification[],
    total: 0,
    popoverVisible: false,
    toasts: [] as ToastItem[],
    pollingTimer: null as ReturnType<typeof setInterval> | null,
    lastSeenIds: new Set<string>(), // 用于判断是否有新消息弹 Toast
  }),

  actions: {
    /** 初始化：检查功能开关并启动轮询 */
    async init() {
      try {
        const config = await notificationApi.getFeatureConfig()
        this.featureEnabled = config.enabled
        if (config.enabled) {
          await this.fetchUnreadCount(true)
          this.startPolling()
        }
      } catch (e) {
        console.warn('[Notification] Init failed:', e)
      }
    },

    /** 轮询获取未读数，检测新消息触发 Toast */
    async fetchUnreadCount(isInitial = false) {
      try {
        const res = await notificationApi.getUnreadCount()
        this.featureEnabled = res.enabled
        if (!res.enabled) return

        const prevCount = this.unreadCount
        this.unreadCount = res.count

        // 非初始加载，且有新消息、用户没有打开弹窗时才弹 Toast
        if (!isInitial && res.count > prevCount && !this.popoverVisible) {
          await this.fetchLatestForToast(res.count - prevCount)
        }
      } catch (e) {
        // 轮询静默失败
      }
    },

    /** 获取最新 N 条通知并触发 Toast */
    async fetchLatestForToast(count: number) {
      try {
        // 先检查用户是否启用了 Toast 弹窗提示偏好
        const s = await notificationApi.getSettings()
        if (s.preferences && s.preferences['toast_enabled'] === false) {
          return
        }

        const res = await notificationApi.list({ is_read: false, skip: 0, limit: count })
        const newItems = res.items.filter(n => !this.lastSeenIds.has(n.id))
        newItems.forEach(n => {
          this.lastSeenIds.add(n.id)
          this.showToast(n)
        })
      } catch (e) { /* silent */ }
    },

    /** 获取通知列表 */
    async fetchNotifications(params?: { source?: string; is_read?: boolean; skip?: number; limit?: number }) {
      try {
        const res = await notificationApi.list(params)
        if (params?.skip && params.skip > 0) {
          this.notifications.push(...res.items)
        } else {
          this.notifications = res.items
        }
        this.total = res.total
        this.unreadCount = res.unread_count
        // 同步 lastSeenIds
        res.items.forEach(n => this.lastSeenIds.add(n.id))
      } catch (e) {
        console.error('[Notification] Fetch failed:', e)
      }
    },

    /** 标记单条已读 */
    async markAsRead(id: string) {
      try {
        await notificationApi.markRead(id)
        const item = this.notifications.find(n => n.id === id)
        if (item && !item.is_read) {
          item.is_read = true
          this.unreadCount = Math.max(0, this.unreadCount - 1)
        }
      } catch (e) { /* silent */ }
    },

    /** 全部已读 */
    async markAllAsRead(source?: string) {
      try {
        await notificationApi.markAllRead(source)
        const targets = source
          ? this.notifications.filter(n => n.source === source)
          : this.notifications
        const unreadMade = targets.filter(n => !n.is_read).length
        targets.forEach(n => n.is_read = true)
        this.unreadCount = Math.max(0, this.unreadCount - unreadMade)
      } catch (e) { /* silent */ }
    },

    /** 显示右下角 Toast */
    showToast(notification: Notification) {
      // 最多同时显示 3 条
      while (this.toasts.length >= 3) {
        const oldest = this.toasts.shift()
        if (oldest?._timerId) clearTimeout(oldest._timerId)
      }

      const toast: ToastItem = { ...notification, _paused: false }
      this.toasts.push(toast)

      // 3 秒后自动移除
      const timerId = setTimeout(() => {
        if (!toast._paused) this.dismissToast(toast.id)
      }, 3000)
      toast._timerId = timerId
    },

    /** 移除 Toast */
    dismissToast(id: string) {
      const idx = this.toasts.findIndex(t => t.id === id)
      if (idx !== -1) {
        const toast = this.toasts[idx]
        if (toast._timerId) clearTimeout(toast._timerId)
        this.toasts.splice(idx, 1)
      }
    },

    /** 鼠标悬停暂停 Toast 计时 */
    pauseToast(id: string) {
      const toast = this.toasts.find(t => t.id === id)
      if (toast) {
        toast._paused = true
        if (toast._timerId) clearTimeout(toast._timerId)
      }
    },

    /** 鼠标离开恢复 Toast 计时（1s 后消失）*/
    resumeToast(id: string) {
      const toast = this.toasts.find(t => t.id === id)
      if (toast) {
        toast._paused = false
        toast._timerId = setTimeout(() => this.dismissToast(id), 1000)
      }
    },

    /** 切换消息中心 Popover */
    togglePopover() {
      this.popoverVisible = !this.popoverVisible
      if (this.popoverVisible) {
        this.fetchNotifications({ limit: 20 })
      }
    },

    closePopover() {
      this.popoverVisible = false
    },

    /** 启动轮询 (30s) */
    startPolling() {
      if (this.pollingTimer) return
      this.pollingTimer = setInterval(() => this.fetchUnreadCount(), 30000)
    },

    /** 停止轮询 */
    stopPolling() {
      if (this.pollingTimer) {
        clearInterval(this.pollingTimer)
        this.pollingTimer = null
      }
    },
  },
})
