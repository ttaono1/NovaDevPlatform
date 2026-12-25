<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { authApi } from '@/api'
import { UserOutlined, LockOutlined, WarningOutlined } from '@ant-design/icons-vue'

const appBrandName = import.meta.env.VITE_APP_NAME || 'NovaDev'
const router = useRouter()
const loading = ref(false)
const remember = ref(false)
const routerError = ref<any>(null)
const loginError = ref('')  // 登录错误提示

const form = ref({
  username: '',
  password: '',
})

// 输入时清除错误提示
function clearLoginError() {
  loginError.value = ''
}

onMounted(() => {
  // 加载记住的用户信息
  const saved = localStorage.getItem('remembered_user')
  if (saved) {
    try {
      const { username, password } = JSON.parse(saved)
      form.value.username = username
      form.value.password = password
      remember.value = true
    } catch (e) {
      localStorage.removeItem('remembered_user')
    }
  }

  // 检查是否有路由重定向错误
  const lastError = sessionStorage.getItem('last_router_error')
  if (lastError) {
    try {
      routerError.value = JSON.parse(lastError)
      // 显示一次后清除，防止每次刷新都在
      sessionStorage.removeItem('last_router_error')
    } catch (e) {
      sessionStorage.removeItem('last_router_error')
    }
  }
})

async function handleLogin() {
  if (!form.value.username || !form.value.password) {
    loginError.value = '请输入用户名和密码'
    return
  }
  
  loading.value = true
  loginError.value = ''
  
  try {
    const response: any = await authApi.login(form.value.username, form.value.password)
    
    // 记住我逻辑
    if (remember.value) {
      localStorage.setItem('remembered_user', JSON.stringify({
        username: form.value.username,
        password: form.value.password
      }))
    } else {
      localStorage.removeItem('remembered_user')
    }

    // 同步到 Store 和 LocalStorage（同时保存 Access + Refresh Token）
    const { useUserStore } = await import('@/stores/user')
    const userStore = useUserStore()
    userStore.setToken(response.access_token, response.refresh_token)
    
    if (response.must_change_password) {
      message.warning('管理员已重置您的密码，请先修改个人密码')
      router.push('/profile')
    } else {
      message.success('登录成功')
      const rawRedirect = typeof router.currentRoute.value.query.redirect === 'string'
        ? router.currentRoute.value.query.redirect.trim()
        : ''
      // 严防开放重定向攻击：仅允许以单斜杠 '/' 开头的合法站内相对路径
      const safeRedirect = rawRedirect.startsWith('/') && !rawRedirect.startsWith('//') && !rawRedirect.startsWith('/login')
        ? rawRedirect
        : '/dashboard'
      router.push(safeRedirect)
    }
  } catch (e: any) {
    console.error(e)
    const status = e.response?.status
    const detail = e.response?.data?.detail || e.message || ''
    if (status === 429) {
      loginError.value = detail || '连续输错密码次数过多，账号已临时锁定，请稍后再试'
    } else if (status === 401) {
      loginError.value = '账号或密码错误，请重新输入'
    } else if (status === 400) {
      loginError.value = detail || '该账号已被禁用，请联系管理员'
    } else {
      loginError.value = '登录失败' + (detail ? '：' + detail : '，请稍后重试')
    }
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="login-page">
    <div class="login-card">
      <div class="logo">
        <img src="@/assets/logo.svg" alt="Logo" />
        <h1>{{ appBrandName }}</h1>
      </div>
      
      <!-- 登录错误提示 -->
      <div v-if="loginError" class="login-error-alert">
        <span class="error-icon">⚠️</span>
        {{ loginError }}
      </div>

      <!-- 诊断日志显示 -->
      <div v-if="routerError" class="diagnostic-alert">
        <div class="alert-header">
          <WarningOutlined />
          <span>诊断信息：检测到自动重定向回登录页</span>
        </div>
        <div class="alert-content">
          <p><strong>URL:</strong> {{ routerError.url }}</p>
          <p><strong>Status:</strong> {{ routerError.status }}</p>
          <p><strong>Error:</strong> {{ routerError.message }}</p>
          <div v-if="routerError.data" class="error-data">
            <pre>{{ JSON.stringify(routerError.data, null, 2) }}</pre>
          </div>
        </div>
      </div>

      <a-form layout="vertical" @submit.prevent="handleLogin">
        <a-form-item label="用户名">
          <a-input v-model:value="form.username" size="large" placeholder="请输入用户名" @pressEnter="handleLogin" @input="clearLoginError">
            <template #prefix>
              <UserOutlined />
            </template>
          </a-input>
        </a-form-item>
        
        <a-form-item label="密码">
          <a-input-password v-model:value="form.password" size="large" placeholder="请输入密码" @pressEnter="handleLogin" @input="clearLoginError">
            <template #prefix>
              <LockOutlined />
            </template>
          </a-input-password>
        </a-form-item>

        <div class="form-options">
          <a-checkbox v-model:checked="remember">记住我</a-checkbox>
        </div>
        
        <a-form-item>
          <a-button type="primary" html-type="submit" size="large" block :loading="loading" @click="handleLogin">
            登录
          </a-button>
        </a-form-item>
      </a-form>
    </div>
  </div>
</template>

<style lang="less" scoped>
.login-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: linear-gradient(135deg, #1f1f1f 0%, #0d0d0d 100%);
}

.login-card {
  width: 440px;
  padding: 48px;
  background: #1f1f1f;
  border-radius: 12px;
  box-shadow: 0 8px 32px rgba(0, 0, 0, 0.3);
  
  .logo {
    text-align: center;
    margin-bottom: 32px;
    
    img {
      width: 64px;
      height: 64px;
      margin-bottom: 16px;
    }
    
    h1 {
      margin: 0;
      font-size: 24px;
      font-weight: 600;
      color: #fff;
    }
  }

  .login-error-alert {
    display: flex;
    align-items: center;
    gap: 8px;
    background: rgba(255, 77, 79, 0.12);
    border: 1px solid #ff4d4f;
    border-radius: 6px;
    padding: 10px 14px;
    margin-bottom: 20px;
    color: #ff7875;
    font-size: 14px;
    animation: shake 0.3s ease;

    .error-icon { font-size: 16px; flex-shrink: 0; }
  }

  @keyframes shake {
    0%, 100% { transform: translateX(0); }
    25% { transform: translateX(-4px); }
    75% { transform: translateX(4px); }
  }

  .diagnostic-alert {
    background: rgba(255, 77, 79, 0.1);
    border: 1px solid #ff4d4f;
    border-radius: 4px;
    padding: 12px;
    margin-bottom: 24px;
    color: #ff4d4f;
    font-size: 13px;

    .alert-header {
      display: flex;
      align-items: center;
      gap: 8px;
      font-weight: bold;
      margin-bottom: 8px;
    }

    .alert-content {
      p {
        margin: 2px 0;
      }
      .error-data {
        margin-top: 8px;
        background: rgba(0, 0, 0, 0.2);
        padding: 8px;
        border-radius: 4px;
        pre {
          margin: 0;
          font-size: 11px;
          white-space: pre-wrap;
          word-break: break-all;
          color: #ffccc7;
        }
      }
    }
  }

  .form-options {
    margin-bottom: 24px;
    display: flex;
    justify-content: space-between;
  }
}
</style>
