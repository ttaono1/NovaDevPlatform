<template>
  <Teleport to="body">
    <div class="toast-container">
      <TransitionGroup name="toast-slide" tag="div">
        <div
          v-for="toast in notifStore.toasts"
          :key="toast.id"
          class="toast-card"
          @mouseenter="notifStore.pauseToast(toast.id)"
          @mouseleave="notifStore.resumeToast(toast.id)"
          @click="handleClick(toast)"
        >
          <div class="toast-icon">
            <span v-if="toast.source === 'defect'">🐞</span>
            <span v-else-if="toast.source === 'system'">📢</span>
            <span v-else>🔔</span>
          </div>
          <div class="toast-body">
            <div class="toast-title">{{ toast.title }}</div>
            <div class="toast-content">{{ toast.content }}</div>
          </div>
          <button class="toast-close" @click.stop="notifStore.dismissToast(toast.id)">×</button>
          <!-- 进度条 -->
          <div class="toast-progress" :class="{ paused: toast._paused }" />
        </div>
      </TransitionGroup>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { useRouter } from 'vue-router'
import { useNotificationStore } from '@/stores/notification'

const notifStore = useNotificationStore()
const router = useRouter()

function handleClick(toast: any) {
  notifStore.dismissToast(toast.id)
  notifStore.markAsRead(toast.id)

  const actionUrl = toast.action_url || toast.extra_data?.action_url
  if (typeof actionUrl === 'string' && actionUrl.startsWith('/')) {
    router.push(actionUrl)
    return
  }
  // 跳转
  if (toast.link_type && toast.link_id) {
    const linkMap: Record<string, (id: string) => string> = {
      defect: (id) => `/defects/${id}`,
      case: (id) => `/cases/list?id=${id}`,
      execution: (id) => `/api-test/executions?id=${id}`,
    }
    const path = linkMap[toast.link_type]?.(toast.link_id)
    if (path) {
      router.push(path)
      return
    }
  }
  // 无链接则打开消息中心
  notifStore.togglePopover()
}
</script>

<style scoped>
.toast-container {
  position: fixed;
  bottom: 24px;
  right: 24px;
  z-index: 2000;
  display: flex;
  flex-direction: column-reverse;
  gap: 10px;
  pointer-events: none;
}

.toast-card {
  pointer-events: all;
  width: 320px;
  background: #1e2333;
  border: 1px solid rgba(255, 255, 255, 0.12);
  border-radius: 12px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5), 0 0 0 1px rgba(24, 144, 255, 0.15);
  padding: 12px 14px 20px;
  cursor: pointer;
  display: flex;
  align-items: flex-start;
  gap: 10px;
  position: relative;
  overflow: hidden;
  transition: transform 0.15s, box-shadow 0.15s;
}
.toast-card:hover {
  transform: translateY(-2px);
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.6);
  border-color: rgba(24, 144, 255, 0.35);
}

.toast-icon {
  font-size: 20px;
  flex-shrink: 0;
  line-height: 1;
  margin-top: 1px;
}

.toast-body { flex: 1; min-width: 0; }
.toast-title {
  font-size: 13px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.9);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.toast-content {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
  margin-top: 3px;
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  white-space: pre-line;
}

.toast-close {
  background: transparent;
  border: none;
  cursor: pointer;
  color: rgba(255, 255, 255, 0.3);
  font-size: 16px;
  line-height: 1;
  padding: 0;
  flex-shrink: 0;
  margin-top: -2px;
  transition: color 0.2s;
}
.toast-close:hover { color: rgba(255, 255, 255, 0.7); }

/* 底部进度条 */
.toast-progress {
  position: absolute;
  bottom: 0;
  left: 0;
  height: 3px;
  background: linear-gradient(90deg, #1890ff, #36cfc9);
  border-radius: 0 0 0 12px;
  animation: progress-shrink 3s linear forwards;
}
.toast-progress.paused {
  animation-play-state: paused;
}
@keyframes progress-shrink {
  from { width: 100%; }
  to { width: 0%; }
}

/* 进入/离开动画 */
.toast-slide-enter-active { transition: all 0.3s cubic-bezier(0.34, 1.56, 0.64, 1); }
.toast-slide-leave-active { transition: all 0.25s ease; }
.toast-slide-enter-from { opacity: 0; transform: translateX(100%); }
.toast-slide-leave-to { opacity: 0; transform: translateX(110%) scale(0.9); }
.toast-slide-move { transition: transform 0.3s ease; }
</style>
