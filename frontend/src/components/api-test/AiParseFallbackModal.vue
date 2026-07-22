<!--
"选AI模型 + 选提示词模板"通用弹窗

复用场景:接口文档管理("解析"按钮失败时)、AI用例生成页(步骤2解析失败时)、测试报告
AI分析,都用这一个组件,不要各自重复实现一套。选AI模型是必选项,提示词默认带出系统
模板内容,支持预览/编辑(编辑后的内容不会保存回模板,只影响这一次调用——如果想改模板
本身,应该去"统一配置中心"改)。

按 category 过滤这个场景该显示哪些提示词可选(优先),不再是每个调用方各自写死一份
type 白名单数组——分类和 type 的对应关系统一维护在 PromptTemplate.category 字段里
(参照 seed_all_prompts.py 的 CLASSIFY 表),新增同类型提示词不用改代码,自动出现在
对应模块的可选列表里。promptTypes 仍然保留作为老写法的兜底(category 没传时才用),
避免遗漏迁移的调用方直接失效。
-->

<script setup lang="ts">
import { ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { settingsApi } from '@/api'

const props = withDefaults(defineProps<{
  open: boolean
  category?: string
  promptTypes?: string[]
  defaultPromptType?: string
  title?: string
  errorMessage?: string
  okText?: string
}>(), {
  category: undefined,
  promptTypes: () => ['api_ai_parse_interface_list', 'api_extract_spec'],
  defaultPromptType: 'api_ai_parse_interface_list',
  title: 'AI 解析(规则解析失败兜底)',
  errorMessage: '',
  okText: '开始AI解析',
})

const emit = defineEmits<{
  (e: 'update:open', value: boolean): void
  (e: 'confirm', payload: { modelId: string; promptContent: string }): void
}>()

const loading = ref(false)
const models = ref<any[]>([])
const prompts = ref<any[]>([])
const selectedModelId = ref<string | undefined>(undefined)
const selectedPromptId = ref<string | undefined>(undefined)
const promptContent = ref('')
const promptEditable = ref(false)

async function loadOptions() {
  loading.value = true
  try {
    const [modelList, promptList]: [any[], any[]] = await Promise.all([
      settingsApi.listAiModels(),
      settingsApi.listPrompts(),
    ])
    models.value = modelList || []
    // 优先按分类过滤;调用方没传 category 时(老写法未迁移)才退回按 type 数组过滤
    prompts.value = props.category
      ? (promptList || []).filter(p => p.category === props.category)
      : (promptList || []).filter(p => props.promptTypes.includes(p.type))

    // 优先选默认生成模型,没有就选第一个
    const defaultModel = models.value.find(m => m.is_default_generate) || models.value[0]
    selectedModelId.value = defaultModel?.id

    const defaultPrompt = prompts.value.find(p => p.type === props.defaultPromptType)
    if (defaultPrompt) {
      selectedPromptId.value = defaultPrompt.id
      promptContent.value = defaultPrompt.content || ''
    } else {
      promptContent.value = prompts.value[0]?.content || ''
      selectedPromptId.value = prompts.value[0]?.id
      message.warning('未找到系统默认提示词模板,请确认后端是否已执行 import_api_test_prompts.py')
    }
  } catch (e: any) {
    message.error('加载模型/提示词列表失败: ' + (e.message || '未知错误'))
  } finally {
    loading.value = false
  }
}

watch(() => props.open, (val) => {
  if (val) {
    promptEditable.value = false
    loadOptions()
  }
})

watch(selectedPromptId, (newId) => {
  const selected = prompts.value.find(p => p.id === newId)
  if (selected) {
    promptContent.value = selected.content || ''
  }
})

function handleConfirm() {
  if (!selectedModelId.value) {
    message.warning('请选择AI模型')
    return
  }
  if (!promptContent.value.trim()) {
    message.warning('提示词内容不能为空')
    return
  }
  emit('confirm', { modelId: selectedModelId.value, promptContent: promptContent.value })
}

function handleCancel() {
  emit('update:open', false)
}
</script>

<template>
  <a-modal
    :open="open"
    :title="title"
    width="720px"
    :ok-text="okText"
    @ok="handleConfirm"
    @cancel="handleCancel"
  >
    <a-alert
      v-if="errorMessage"
      type="warning"
      :message="`规则解析失败: ${errorMessage}`"
      description="规则匹配对格式要求严格,遇到杂乱/非标准格式的文档容易失败。可以尝试用AI模型重新解析,AI对格式的容忍度更高,但每次调用有真实成本(会消耗你选定模型的API额度)。"
      show-icon
      style="margin-bottom: 16px"
    />
    <a-spin :spinning="loading">
      <a-form layout="vertical">
        <a-form-item label="选择AI模型" required>
          <a-select v-model:value="selectedModelId" placeholder="选择用于解析的AI模型" style="width: 100%">
            <a-select-option v-for="m in models" :key="m.id" :value="m.id">
              {{ m.name }}({{ m.provider }}/{{ m.model }})
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="选择提示词模板">
          <a-select v-model:value="selectedPromptId" placeholder="选择提示词模板" style="width: 100%">
            <a-select-option v-for="p in prompts" :key="p.id" :value="p.id">
              {{ p.name }}
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item>
          <template #label>
            <a-space>
              <span>解析提示词</span>
              <a-button type="link" size="small" @click="promptEditable = !promptEditable">
                {{ promptEditable ? '取消编辑' : '预览/编辑' }}
              </a-button>
            </a-space>
          </template>
          <a-textarea
            v-model:value="promptContent"
            :rows="promptEditable ? 14 : 6"
            :readonly="!promptEditable"
            :style="{
              fontFamily: 'monospace',
              fontSize: '12px',
              background: '#141414',
              color: 'rgba(255, 255, 255, 0.85)',
              borderColor: '#303030',
              borderRadius: '4px'
            }"
          />
          <div style="color: #8c8c8c; font-size: 12px; margin-top: 4px">
            默认取系统模板(type={{ defaultPromptType }});这里编辑只影响本次调用,不会保存回模板本身
          </div>
        </a-form-item>
      </a-form>
    </a-spin>
  </a-modal>
</template>
