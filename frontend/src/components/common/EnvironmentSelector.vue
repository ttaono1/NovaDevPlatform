<!--
环境变量选择器 (全局共享组件)

功能：
- 下拉选择当前环境（排除「全局公共」环境,因为它自动生效无需选择）
- 选中后自动加载环境变量
- 通过 v-model 或 emit 将选中的环境信息传递给父组件
- 支持在多个页面复用（调试页、资产页、场景页）
-->

<script setup lang="ts">
import { ref, watch, onMounted } from 'vue'
import { GlobalOutlined } from '@ant-design/icons-vue'
import { environmentApi } from '@/modules/api-testing/api/apiTestApi'

interface EnvironmentVariable {
  key: string
  value: string
}

interface Environment {
  id: string
  name: string
  description?: string
  is_active: boolean
  is_global?: boolean
  space?: string
  has_auth_config?: boolean
  can_edit?: boolean
  can_refresh_token?: boolean
  variables: EnvironmentVariable[]
}

const props = defineProps<{
  /** 当前选中的环境 ID */
  modelValue?: string
  /** 空间筛选 (baseline | dev | test) */
  space?: string
  /** 选择器尺寸 */
  size?: 'small' | 'middle' | 'large'
  /** 选择器宽度 */
  width?: string
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', id: string | undefined): void
  (e: 'change', env: {
    id: string
    name: string
    variables: Record<string, string>
    space?: string
    has_auth_config?: boolean
    can_edit?: boolean
    can_refresh_token?: boolean
  } | null): void
}>()

const environments = ref<Environment[]>([])
const loading = ref(false)
const selectedId = ref<string | undefined>(props.modelValue)

/** 判断是否是全局公共环境 */
function isGlobalEnv(env: Environment): boolean {
  return !!(env.is_global || env.name === '全局公共')
}

/** 加载环境列表（排除全局公共） */
async function loadEnvironments() {
  loading.value = true
  try {
    const params: Record<string, any> = { selectable: true }
    if (props.space) {
      params.space = props.space
    }
    const res: any = await environmentApi.list(params)
    const all: Environment[] = Array.isArray(res) ? res : (res.items || [])
    // 过滤掉全局公共环境，它永远自动生效，不需要在选择器中出现
    environments.value = all.filter(e => !isGlobalEnv(e))
    
    if (selectedId.value && environments.value.some(e => e.id === selectedId.value)) {
      handleChange(selectedId.value)
    } else {
      // 没有外部传入的有效选中值，则自动选中第一个 is_active 的环境
      const active = environments.value.find(e => e.is_active)
      if (active) {
        selectedId.value = active.id
        handleChange(active.id)
      } else {
        selectedId.value = undefined
        handleChange(undefined)
      }
    }
  } catch (error) {
    console.error('加载环境列表失败:', error)
  } finally {
    loading.value = false
  }
}

/** 选择环境改变 */
function handleChange(envId: string | undefined) {
  selectedId.value = envId
  emit('update:modelValue', envId)

  if (!envId) {
    emit('change', null)
    return
  }
  
  const env = environments.value.find(e => e.id === envId)
  if (env) {
    // 将变量数组转为 key-value 对象
    const variables: Record<string, string> = {}
    ;(env.variables || []).forEach(v => {
      if (v.key) variables[v.key] = v.value
    })
    emit('change', {
      id: env.id,
      name: env.name,
      variables,
      space: env.space,
      has_auth_config: env.has_auth_config,
      can_edit: env.can_edit,
      can_refresh_token: env.can_refresh_token,
    })
  }
}

// 监听外部 modelValue 变化
watch(() => props.modelValue, (val) => {
  selectedId.value = val
})

// 监听 space 变化重新加载环境列表
watch(() => props.space, () => {
  loadEnvironments()
})

onMounted(() => {
  loadEnvironments()
})
</script>

<template>
  <a-select
    v-model:value="selectedId"
    :placeholder="'选择环境'"
    :loading="loading"
    :size="props.size || 'middle'"
    :style="{ width: props.width || '200px' }"
    allow-clear
    @change="handleChange"
  >
    <template #suffixIcon>
      <GlobalOutlined style="color: #52c41a" />
    </template>
    <a-select-option v-for="env in environments" :key="env.id" :value="env.id">
      <span style="display: flex; align-items: center; gap: 6px">
        <a-badge :status="env.is_active ? 'success' : 'default'" />
        {{ env.name }}
      </span>
    </a-select-option>
  </a-select>
</template>
