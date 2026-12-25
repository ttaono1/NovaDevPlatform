<!--
Token 输入 —— 支持字面量手填 / {{变量名}} 引用环境变量 / 调环境的认证配置重新获取。

"重新获取"调的是「接口测试」环境变量页面里已经配好的认证配置（POST /environments/{id}/
generate-token），跟 EnvironmentManager.vue 里"测试登录"按钮走的是同一个后端接口。
-->
<template>
  <a-form-item label="Token（被压测目标接口的鉴权，非 NovaDev 登录态）">
    <a-input-password v-model:value="tokenValue" placeholder="字面量 token，或 {{变量名}} 引用环境变量" />
    <a-space style="margin-top: 6px">
      <a-select
        placeholder="插入变量引用"
        style="width: 160px"
        :disabled="!varKeys.length"
        @change="insertVar"
      >
        <a-select-option v-for="k in varKeys" :key="k" :value="k">{{ k }}</a-select-option>
      </a-select>
      <a-button size="small" :loading="fetching" :disabled="!environmentId" @click="regenerate">
        重新获取 Token
      </a-button>
    </a-space>
  </a-form-item>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { message } from 'ant-design-vue'
import { environmentApi } from '@/modules/api-testing/api/apiTestApi'

const props = defineProps<{
  environmentId?: string
  variables: Record<string, string>
}>()

const tokenValue = defineModel<string>('value', { default: '' })
const fetching = ref(false)

const varKeys = computed(() => Object.keys(props.variables || {}))

function insertVar(key: string) {
  tokenValue.value = `{{${key}}}`
}

async function regenerate() {
  if (!props.environmentId) return
  fetching.value = true
  try {
    const res: any = await environmentApi.generateToken(props.environmentId)
    tokenValue.value = `{{${res.variable}}}`
    message.success(`已重新获取，写回环境变量 ${res.variable}，Token 框已改成引用 {{${res.variable}}}`)
  } catch (e: any) {
    const detail = e?.response?.data?.detail || ''
    if (detail.includes('未配置认证信息')) {
      message.error('该环境还没配置认证配置，请先去「接口测试 → 环境变量」给这个环境配置认证配置')
    } else {
      message.error(detail || '获取 Token 失败')
    }
  } finally {
    fetching.value = false
  }
}
</script>
