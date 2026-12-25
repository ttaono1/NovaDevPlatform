/**
 * 站内通知 API 封装
 */
import http from '@/api/index'

export interface Notification {
  id: string
  source: string
  type: string
  title: string
  content: string
  is_read: boolean
  link_type?: string
  link_id?: string
  sender_name?: string
  created_at: string
}

export interface NotificationListResponse {
  items: Notification[]
  total: number
  unread_count: number
}

export interface UnreadCountResponse {
  count: number
  enabled: boolean
}

export interface UserNotificationSettings {
  preferences: Record<string, boolean>
}

export interface FeatureConfig {
  enabled: boolean
  description?: string
}

export interface NotificationDeliveryLog {
  id: string
  channel: string
  source: string
  event_type: string
  title: string
  recipient_count: number
  status: 'sent' | 'failed' | 'skipped' | 'deduped' | string
  dedup_key?: string | null
  error_message?: string | null
  latency_ms: number
  created_at: string
}

export const notificationApi = {
  /** 获取未读数量（轮询用，极轻量）*/
  getUnreadCount: (): Promise<UnreadCountResponse> =>
    http.get('/notifications/unread-count'),

  /** 获取通知列表 */
  list: (params?: {
    source?: string
    is_read?: boolean
    skip?: number
    limit?: number
  }): Promise<NotificationListResponse> =>
    http.get('/notifications', { params }),

  /** 标记单条已读 */
  markRead: (id: string): Promise<void> =>
    http.put(`/notifications/${id}/read`),

  /** 全部标记已读 */
  markAllRead: (source?: string): Promise<void> =>
    http.put('/notifications/read-all', null, { params: source ? { source } : {} }),

  /** 删除单条通知 */
  delete: (id: string): Promise<void> =>
    http.delete(`/notifications/${id}`),

  /** 获取用户通知偏好 */
  getSettings: (): Promise<UserNotificationSettings> =>
    http.get('/notifications/settings'),

  /** 更新用户通知偏好 */
  updateSettings: (preferences: Record<string, boolean>): Promise<UserNotificationSettings> =>
    http.put('/notifications/settings', { preferences }),

  /** 管理员: 发送系统通知 */
  sendSystem: (data: {
    title: string
    content: string
    recipient_ids?: string[]
  }): Promise<{ sent_to: number }> =>
    http.post('/notifications/system', data),

  /** 获取消息中心全局开关 */
  getFeatureConfig: (): Promise<FeatureConfig> =>
    http.get('/notifications/feature-config'),

  /** 更新消息中心全局开关（管理员） */
  updateFeatureConfig: (enabled: boolean): Promise<FeatureConfig> =>
    http.put('/notifications/feature-config', { enabled }),

  /** 获取通知中心已支持的通道列表 */
  listSupportedChannels: (): Promise<{ channels: { code: string; label: string }[] }> =>
    http.get('/notifications/channels/supported'),

  /** 分页查询全通道投递审计日志 */
  listDeliveries: (params?: {
    channel?: string
    status?: string
    source?: string
    skip?: number
    limit?: number
  }): Promise<{ items: NotificationDeliveryLog[]; total: number }> =>
    http.get('/notifications/deliveries', { params }),
}
