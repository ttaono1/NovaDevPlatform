<template>
  <div v-if="notifStore.featureEnabled">
    <!-- 铃铛 + Badge -->
    <a-badge
      :count="notifStore.unreadCount"
      :overflow-count="99"
      :offset="[-2, 4]"
    >
      <a-tooltip title="消息中心">
        <button
          class="bell-btn"
          :class="{ active: notifStore.popoverVisible }"
          @click="handleBellClick"
        >
          <BellOutlined v-if="!notifStore.unreadCount" />
          <BellFilled v-else class="bell-has-unread" />
        </button>
      </a-tooltip>
    </a-badge>

    <!-- 消息中心 Popover 下拉面板 -->
    <Teleport to="body">
      <Transition name="notif-popover">
        <div
          v-if="notifStore.popoverVisible"
          class="notif-popover-panel"
          :style="panelStyle"
          @click.stop
        >
          <!-- 头部 -->
          <div class="notif-panel-header">
            <span class="notif-panel-title">
              <InboxOutlined class="title-icon" /> 消息中心
            </span>
            <div class="header-actions">
              <a-tooltip title="全部已读">
                <button class="icon-action-btn" @click="handleMarkAllRead">
                  <CheckCircleOutlined />
                </button>
              </a-tooltip>
              <a-tooltip title="通知设置">
                <button class="icon-action-btn" @click="openSettings">
                  <SettingOutlined />
                </button>
              </a-tooltip>
            </div>
          </div>

          <!-- Tab 筛选 -->
          <div class="notif-tabs">
            <button
              v-for="tab in tabs"
              :key="tab.key"
              class="notif-tab-btn"
              :class="{ active: activeTab === tab.key }"
              @click="switchTab(tab.key)"
            >
              {{ tab.label }}
              <span v-if="tab.key === 'unread' && notifStore.unreadCount" class="tab-badge">
                {{ notifStore.unreadCount }}
              </span>
            </button>
          </div>

          <!-- 通知列表 -->
          <div class="notif-list" ref="listRef">
            <div v-if="loading" class="notif-loading">
              <a-spin size="small" />
            </div>
            <template v-else-if="displayItems.length">
              <div
                v-for="item in displayItems"
                :key="item.id"
                class="notif-item"
                :class="{ unread: !item.is_read }"
                @click="handleItemClick(item)"
              >
                <div class="notif-item-icon">
                  <span v-if="item.source === 'defect'" class="src-icon defect">🐞</span>
                  <span v-else-if="item.source === 'system'" class="src-icon system">📢</span>
                  <span v-else class="src-icon">🔔</span>
                </div>
                <div class="notif-item-body">
                  <div class="notif-item-title">{{ item.title }}</div>
                  <div class="notif-item-content">{{ item.content }}</div>
                  <div class="notif-item-meta">
                    <span v-if="item.sender_name" class="sender">{{ item.sender_name }}</span>
                    <span class="time">{{ formatTime(item.created_at) }}</span>
                  </div>
                </div>
                <div v-if="!item.is_read" class="unread-dot" />
              </div>
            </template>
            <div v-else class="notif-empty">
              <a-empty :image-style="{ height: '48px' }" description="暂无通知" />
            </div>
          </div>

          <!-- 底部 -->
          <div v-if="notifStore.total > notifStore.notifications.length" class="notif-panel-footer">
            <button class="load-more-btn" @click="loadMore">加载更多</button>
          </div>
        </div>
      </Transition>

      <!-- 点击遮罩关闭 -->
      <div
        v-if="notifStore.popoverVisible"
        class="notif-backdrop"
        @click="notifStore.closePopover()"
      />
    </Teleport>

    <!-- 通知偏好设置 Modal -->
    <a-modal
      v-model:open="settingVisible"
      title="通知偏好设置"
      width="420px"
      :footer="null"
      @cancel="settingVisible = false"
    >
      <div class="setting-list">
        <div
          v-for="item in settingItems"
          :key="item.key"
          class="setting-item"
        >
          <div class="setting-item-info">
            <span class="setting-item-label">{{ item.label }}</span>
            <span class="setting-item-desc">{{ item.desc }}</span>
          </div>
          <a-tooltip
            :title="item.force ? '系统公告不可关闭' : ''"
          >
            <a-switch
              :checked="getPreference(item.key)"
              :disabled="item.force"
              size="small"
              @change="(v: boolean) => handlePreferenceChange(item.key, v)"
            />
          </a-tooltip>
        </div>
      </div>
    </a-modal>

    <!-- 通知详情 Modal -->
    <a-modal
      v-model:open="detailVisible"
      :title="selectedItem?.title || '通知详情'"
      width="480px"
      :footer="null"
      @cancel="detailVisible = false"
    >
      <div class="notif-detail-container">
        <div class="notif-detail-meta">
          <span v-if="selectedItem?.sender_name" class="detail-sender">发送人: {{ selectedItem.sender_name }}</span>
          <span class="detail-time">时间: {{ selectedItem ? formatTime(selectedItem.created_at) : '' }}</span>
        </div>
        <div class="notif-detail-content">
          {{ selectedItem?.content }}
        </div>
      </div>
    </a-modal>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import {
  BellOutlined, BellFilled, InboxOutlined,
  CheckCircleOutlined, SettingOutlined,
} from '@ant-design/icons-vue'
import { useNotificationStore } from '@/stores/notification'
import { notificationApi } from '@/modules/notification-center/api/notificationApi'
import type { Notification } from '@/modules/notification-center/api/notificationApi'

const notifStore = useNotificationStore()
const router = useRouter()

// ---- Popover 定位 ----
const panelStyle = ref({
  position: 'fixed' as const,
  top: '56px',
  right: '16px',
})

// ---- Tab 筛选 ----
const tabs = [
  { key: 'all', label: '全部' },
  { key: 'unread', label: '未读' },
  { key: 'defect', label: '缺陷' },
  { key: 'system', label: '系统' },
]
const activeTab = ref('all')
const loading = ref(false)

function switchTab(key: string) {
  activeTab.value = key
  loading.value = true
  const params: any = { limit: 20, skip: 0 }
  if (key === 'unread') params.is_read = false
  else if (key === 'defect') params.source = 'defect'
  else if (key === 'system') params.source = 'system'
  notifStore.fetchNotifications(params).finally(() => (loading.value = false))
}

const displayItems = computed(() => notifStore.notifications)

function handleBellClick() {
  notifStore.togglePopover()
  activeTab.value = 'all'
}

// ---- 通知列表操作 ----
async function handleMarkAllRead() {
  await notifStore.markAllAsRead(
    activeTab.value === 'defect' ? 'defect' :
    activeTab.value === 'system' ? 'system' : undefined
  )
}

const detailVisible = ref(false)
const selectedItem = ref<Notification | null>(null)

async function handleItemClick(item: Notification) {
  if (!item.is_read) await notifStore.markAsRead(item.id)
  const actionUrl = (item as any).action_url || (item as any).extra_data?.action_url
  if (typeof actionUrl === 'string' && actionUrl.startsWith('/')) {
    notifStore.closePopover()
    router.push(actionUrl)
    return
  }
  // 跳转
  if (item.link_type && item.link_id) {
    const linkMap: Record<string, (id: string) => string> = {
      defect: (id) => `/defects/${id}`,
      case: (id) => `/cases/list?id=${id}`,
      execution: (id) => `/api-test/executions?id=${id}`,
    }
    const path = linkMap[item.link_type]?.(item.link_id)
    if (path) {
      notifStore.closePopover()
      router.push(path)
      return
    }
  }
  
  // 无链接跳转，则弹窗查看全部内容
  selectedItem.value = item
  detailVisible.value = true
}

async function loadMore() {
  loading.value = true
  const params: any = { limit: 20, skip: notifStore.notifications.length }
  if (activeTab.value === 'unread') params.is_read = false
  else if (activeTab.value === 'defect') params.source = 'defect'
  else if (activeTab.value === 'system') params.source = 'system'
  await notifStore.fetchNotifications(params)
  loading.value = false
}

// ---- 时间格式化 ----
function formatTime(iso: string) {
  const d = new Date(iso)
  const now = Date.now()
  const diff = now - d.getTime()
  if (diff < 60000) return '刚刚'
  if (diff < 3600000) return `${Math.floor(diff / 60000)}分钟前`
  if (diff < 86400000) return `${Math.floor(diff / 3600000)}小时前`
  if (diff < 7 * 86400000) return `${Math.floor(diff / 86400000)}天前`
  return d.toLocaleDateString('zh-CN')
}

// ---- 偏好设置 ----
const settingVisible = ref(false)
const localPrefs = ref<Record<string, boolean>>({})

const settingItems = [
  { key: 'defect:assign', label: '缺陷指派通知', desc: '缺陷被指派给我时通知', force: false },
  { key: 'defect:comment_mention', label: '评论@我', desc: '评论中被@时通知', force: false },
  { key: 'defect:defect_opened', label: '缺陷打开通知', desc: '缺陷状态由新建转为打开时通知', force: false },
  { key: 'defect:status_change', label: '缺陷状态变更', desc: '我关注的缺陷状态变更时通知', force: false },
  { key: 'toast_enabled', label: 'Toast 弹窗提示', desc: '右下角新消息弹窗（3秒）', force: false },
  { key: 'system:announcement', label: '系统公告', desc: '管理员发布的系统通知（不可关闭）', force: true },
]

function getPreference(key: string): boolean {
  if (key === 'system:announcement') return true
  return localPrefs.value[key] !== false
}

async function openSettings() {
  try {
    const s = await notificationApi.getSettings()
    localPrefs.value = { ...s.preferences }
  } catch { /* ignore */ }
  settingVisible.value = true
}

async function handlePreferenceChange(key: string, val: boolean) {
  // 备份旧状态以便在请求失败时回滚
  const oldVal = localPrefs.value[key] !== false
  localPrefs.value[key] = val

  try {
    await notificationApi.updateSettings(localPrefs.value)
    message.success('设置已更新')
  } catch {
    message.error('更新设置失败')
    localPrefs.value[key] = oldVal
  }
}

onMounted(async () => {
  try {
    const s = await notificationApi.getSettings()
    localPrefs.value = { ...s.preferences }
  } catch { /* 未登录时忽略 */ }
})
</script>

<style scoped>
/* 铃铛按钮 */
.bell-btn {
  position: relative;
  width: 36px;
  height: 36px;
  border: none;
  background: transparent;
  border-radius: 8px;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  color: rgba(255, 255, 255, 0.65);
  font-size: 18px;
  transition: all 0.2s;
}
.bell-btn:hover, .bell-btn.active {
  background: rgba(255, 255, 255, 0.08);
  color: #fff;
}
.bell-has-unread {
  color: #faad14;
  animation: bell-ring 0.8s ease-in-out;
}
@keyframes bell-ring {
  0%, 100% { transform: rotate(0); }
  20% { transform: rotate(-15deg); }
  40% { transform: rotate(15deg); }
  60% { transform: rotate(-10deg); }
  80% { transform: rotate(10deg); }
}

/* Popover 面板 */
.notif-popover-panel {
  z-index: 1050;
  width: 380px;
  background: #1e2333;
  border: 1px solid rgba(255, 255, 255, 0.1);
  border-radius: 12px;
  box-shadow: 0 8px 32px rgba(0, 0, 0, 0.5);
  overflow: hidden;
  display: flex;
  flex-direction: column;
  max-height: 520px;
}

.notif-backdrop {
  position: fixed;
  inset: 0;
  z-index: 1040;
}

/* 头部 */
.notif-panel-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px 10px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.07);
}
.notif-panel-title {
  font-weight: 600;
  font-size: 14px;
  color: rgba(255, 255, 255, 0.9);
  display: flex;
  align-items: center;
  gap: 6px;
}
.title-icon { color: #1890ff; }
.header-actions { display: flex; gap: 4px; }
.icon-action-btn {
  background: transparent;
  border: none;
  cursor: pointer;
  padding: 4px 6px;
  border-radius: 6px;
  color: rgba(255, 255, 255, 0.45);
  font-size: 15px;
  transition: all 0.2s;
}
.icon-action-btn:hover { background: rgba(255,255,255,0.08); color: rgba(255,255,255,0.8); }

/* Tabs */
.notif-tabs {
  display: flex;
  gap: 2px;
  padding: 8px 10px;
  border-bottom: 1px solid rgba(255,255,255,0.06);
}
.notif-tab-btn {
  background: transparent;
  border: none;
  cursor: pointer;
  padding: 4px 10px;
  border-radius: 6px;
  font-size: 12px;
  color: rgba(255,255,255,0.45);
  transition: all 0.2s;
  display: flex;
  align-items: center;
  gap: 4px;
}
.notif-tab-btn:hover { background: rgba(255,255,255,0.05); color: rgba(255,255,255,0.7); }
.notif-tab-btn.active { background: rgba(24,144,255,0.15); color: #1890ff; font-weight: 500; }
.tab-badge {
  background: #ff4d4f;
  color: #fff;
  font-size: 10px;
  border-radius: 10px;
  padding: 0 5px;
  min-width: 16px;
  text-align: center;
  line-height: 16px;
}

/* 通知列表 */
.notif-list {
  flex: 1;
  overflow-y: auto;
  padding: 4px 0;
  min-height: 200px;
}
.notif-loading {
  display: flex;
  justify-content: center;
  padding: 40px;
}
.notif-empty {
  padding: 40px 0;
  display: flex;
  justify-content: center;
}

/* 通知条目 */
.notif-item {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 16px;
  cursor: pointer;
  transition: background 0.15s;
  position: relative;
  border-bottom: 1px solid rgba(255,255,255,0.04);
}
.notif-item:hover { background: rgba(255,255,255,0.04); }
.notif-item.unread { background: rgba(24,144,255,0.04); }

.notif-item-icon { flex-shrink: 0; font-size: 18px; line-height: 1; margin-top: 2px; }
.src-icon { font-style: normal; }

.notif-item-body { flex: 1; min-width: 0; }
.notif-item-title {
  font-size: 13px;
  font-weight: 500;
  color: rgba(255,255,255,0.85);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.notif-item-content {
  font-size: 12px;
  color: rgba(255,255,255,0.45);
  margin-top: 2px;
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  white-space: pre-line;
}
.notif-item-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 4px;
  font-size: 11px;
}
.sender { color: rgba(255,255,255,0.35); }
.time { color: rgba(255,255,255,0.3); }

.unread-dot {
  flex-shrink: 0;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #1890ff;
  margin-top: 6px;
}

/* 底部 */
.notif-panel-footer {
  border-top: 1px solid rgba(255,255,255,0.07);
  padding: 8px;
  text-align: center;
}
.load-more-btn {
  background: transparent;
  border: none;
  cursor: pointer;
  font-size: 12px;
  color: #1890ff;
  padding: 4px 12px;
  border-radius: 4px;
  transition: background 0.2s;
}
.load-more-btn:hover { background: rgba(24,144,255,0.1); }

/* 偏好设置 */
.setting-list { display: flex; flex-direction: column; gap: 0; }
.setting-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 0;
  border-bottom: 1px solid rgba(255,255,255,0.06);
}
.setting-item:last-child { border-bottom: none; }
.setting-item-info { flex: 1; }
.setting-item-label { font-size: 13px; color: rgba(255,255,255,0.85); display: block; }
.setting-item-desc { font-size: 11px; color: rgba(255,255,255,0.35); margin-top: 1px; display: block; }

/* 通知详情 */
.notif-detail-container {
  padding: 8px 0;
}
.notif-detail-meta {
  display: flex;
  justify-content: space-between;
  margin-bottom: 16px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.45);
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  padding-bottom: 8px;
}
.notif-detail-content {
  font-size: 13px;
  line-height: 1.6;
  color: rgba(255, 255, 255, 0.85);
  white-space: pre-wrap;
  word-break: break-all;
}

/* 动画 */
.notif-popover-enter-active { transition: all 0.2s cubic-bezier(0.34, 1.56, 0.64, 1); }
.notif-popover-leave-active { transition: all 0.15s ease; }
.notif-popover-enter-from { opacity: 0; transform: translateY(-10px) scale(0.96); }
.notif-popover-leave-to { opacity: 0; transform: translateY(-6px) scale(0.97); }
</style>
