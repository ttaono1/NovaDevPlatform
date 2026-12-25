<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { message } from 'ant-design-vue'
import { KeyOutlined, SyncOutlined } from '@ant-design/icons-vue'
import { environmentApi } from '@/modules/api-testing/api/apiTestApi'

export interface EnvTokenInfo {
  id: string
  name: string
  space?: string
  has_auth_config?: boolean
  can_edit?: boolean
  can_refresh_token?: boolean
}

const props = defineProps<{
  envInfo?: EnvTokenInfo | null
  refreshToken?: boolean
  tempToken?: string
}>()

const emit = defineEmits<{
  (e: 'update:refreshToken', val: boolean): void
  (e: 'update:tempToken', val: string): void
  (e: 'refreshed'): void
}>()

const STORAGE_PREFIX = 'aitestops_temp_token_'
const refreshing = ref(false)
const localTempToken = ref(props.tempToken || '')

const hasActiveTempToken = computed(() => !!localTempToken.value.trim())

watch(
  () => props.envInfo?.id,
  (newId) => {
    if (!newId) {
      localTempToken.value = ''
      emit('update:tempToken', '')
      return
    }
    try {
      const saved = sessionStorage.getItem(`${STORAGE_PREFIX}${newId}`) || ''
      localTempToken.value = saved
      emit('update:tempToken', saved)
    } catch {
      localTempToken.value = ''
    }
  },
  { immediate: true }
)

watch(
  () => props.tempToken,
  (v) => {
    if (v !== undefined && v !== localTempToken.value) {
      localTempToken.value = v
    }
  }
)

function handleTempTokenInput(val: string) {
  localTempToken.value = val
  emit('update:tempToken', val)
  if (props.envInfo?.id) {
    try {
      if (val.trim()) sessionStorage.setItem(`${STORAGE_PREFIX}${props.envInfo.id}`, val.trim())
      else sessionStorage.removeItem(`${STORAGE_PREFIX}${props.envInfo.id}`)
    } catch { /* ignore */ }
  }
}

function clearTempToken() {
  handleTempTokenInput('')
}

async function handleQuickRefresh() {
  if (!props.envInfo?.id) {
    message.warning('请先选择目标环境')
    return
  }
  refreshing.value = true
  try {
    const res: any = await environmentApi.generateToken(props.envInfo.id)
    clearTempToken()
    message.success(`已刷新环境「${props.envInfo.name}」的 ${res?.variable || 'token'}`)
    emit('refreshed')
  } catch (e: any) {
    message.error('刷新 Token 失败: ' + (e.response?.data?.detail || e.message || '未知错误'))
  } finally {
    refreshing.value = false
  }
}
</script>

<template>
  <a-space size="small">
    <a-tooltip
      v-if="envInfo?.can_refresh_token"
      title="勾选后在执行场景/计划前，会调用该环境已配置的登录认证接口自动刷新 Token"
    >
      <a-checkbox
        :checked="!!refreshToken"
        @change="(e: any) => emit('update:refreshToken', !!e.target?.checked)"
        style="white-space: nowrap"
      >
        执行前刷新Token
      </a-checkbox>
    </a-tooltip>

    <a-popover trigger="click" placement="bottomRight">
      <template #title>
        <span>Token 辅助（{{ envInfo?.name || '未选环境' }}）</span>
      </template>
      <template #content>
        <div style="width: 320px">
          <div v-if="envInfo?.can_refresh_token" style="margin-bottom: 10px">
            <a-button
              size="small"
              type="primary"
              ghost
              block
              :loading="refreshing"
              @click="handleQuickRefresh"
            >
              <SyncOutlined /> 立即刷新环境认证 Token
            </a-button>
            <div style="font-size: 11px; color: #8c8c8c; margin-top: 4px">
              调用当前环境预设的登录接口重新获取 Token 并回写该环境。
            </div>
          </div>
          <div v-else style="font-size: 12px; color: #8c8c8c; margin-bottom: 8px">
            {{ envInfo?.id ? '当前环境未配置自动登录取 Token 或无权回写，可填写下方临时 Token 执行：' : '请先在左侧选择执行环境' }}
          </div>
          <div style="font-size: 12px; margin-bottom: 4px; font-weight: 500">
            临时 Token 覆盖（仅对当前浏览器会话执行生效）
          </div>
          <a-input-password
            :value="localTempToken"
            size="small"
            placeholder="可选：粘贴临时 token / auth_token"
            allow-clear
            @update:value="handleTempTokenInput"
          />
          <div style="display: flex; justify-content: space-between; align-items: center; margin-top: 6px; font-size: 11px; color: #8c8c8c">
            <span>填写后自动注入 token 与 auth_token</span>
            <a v-if="hasActiveTempToken" @click="clearTempToken">清空</a>
          </div>
        </div>
      </template>

      <a-button size="small" :type="hasActiveTempToken ? 'primary' : 'default'" :ghost="hasActiveTempToken">
        <KeyOutlined /> {{ hasActiveTempToken ? '临时Token已填' : 'Token设置' }}
      </a-button>
    </a-popover>
  </a-space>
</template>
