<template>
  <div class="no-permission-wrapper">
    <div class="np-card">
      <div class="np-icon">🔒</div>
      <h1 class="np-title">暂无访问权限</h1>
      <p class="np-desc">
        您的账号当前未被分配任何模块的访问权限。<br />
        请联系系统管理员为您的账号分配对应的权限组。
      </p>
      <div class="np-actions">
        <a-button type="primary" @click="handleLogout">退出登录</a-button>
        <a-button style="margin-left: 12px" @click="handleRetry">刷新重试</a-button>
      </div>
      <div class="np-hint">
        <span>当前账号：{{ username }}</span>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { useUserStore } from '@/stores/user'

const router = useRouter()
const userStore = useUserStore()

const username = computed(() => userStore.userInfo?.username || '未知')

function handleLogout() {
  userStore.logout()
  router.push('/login')
}

async function handleRetry() {
  try {
    await userStore.fetchUserInfo()
    router.push('/')
  } catch {
    router.push('/login')
  }
}
</script>

<style scoped>
.no-permission-wrapper {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #0d0d0d;
}

.np-card {
  text-align: center;
  padding: 60px 40px;
  background: #141414;
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 16px;
  max-width: 480px;
  width: 90%;
}

.np-icon {
  font-size: 64px;
  margin-bottom: 24px;
}

.np-title {
  font-size: 28px;
  font-weight: 700;
  color: #fff;
  margin: 0 0 16px;
}

.np-desc {
  color: rgba(255, 255, 255, 0.55);
  font-size: 15px;
  line-height: 1.8;
  margin-bottom: 32px;
}

.np-actions {
  margin-bottom: 24px;
}

.np-hint {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.3);
}
</style>
