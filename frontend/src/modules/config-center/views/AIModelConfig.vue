<!--
AI 模型配置页面 - 完整实现 (对接后端持久化)
-->

<script setup lang="ts">
import { ref, reactive, onMounted } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  SettingOutlined,
  PlusOutlined,
  EditOutlined,
  DeleteOutlined,
  ApiOutlined,
  ExperimentOutlined,
  StarOutlined,
  StarFilled,
} from '@ant-design/icons-vue'
import { settingsApi } from '@/api'
import { useUserStore } from '@/stores/user'

const userStore = useUserStore()

interface AIModel {
  id: string
  name: string
  provider: string
  model: string
  api_key: string
  base_url: string
  temperature: number
  max_tokens: number
  is_default_generate: boolean
  is_default_review: boolean
  is_default_ui_automation: boolean
  is_default_global: boolean
  status: 'connected' | 'disconnected' | 'unknown'
}

const models = ref<AIModel[]>([])
const loading = ref(false)
const modalVisible = ref(false)
const isCreating = ref(false)
const testing = ref(false)
const editForm = reactive<Partial<AIModel>>({})

const providers = [
  { value: 'openai', label: 'OpenAI' },
  { value: 'azure', label: 'Azure OpenAI' },
  { value: 'google', label: 'Google AI' },
  { value: 'gemini', label: 'Gemini' },
  { value: 'deepseek', label: 'DeepSeek' },
  { value: 'qwen', label: '通义千问' },
  { value: 'custom', label: '自定义' },
  { value: 'ccr-proxy', label: 'CCR-Proxy 直连' },
]

const statusConfig: Record<string, { color: string; text: string }> = {
  connected: { color: '#52c41a', text: '已连接' },
  disconnected: { color: '#ff4d4f', text: '断开' },
  unknown: { color: '#8c8c8c', text: '未知' },
}

async function fetchModels() {
  loading.value = true
  try {
    const res = await settingsApi.listAiModels()
    models.value = res as any
  } catch (err) {
    console.error('Fetch models failed:', err)
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  fetchModels()
})

function handleCreate() {
  isCreating.value = true
  Object.assign(editForm, { 
    id: '', 
    name: '', 
    provider: 'openai', 
    model: '', 
    api_key: '', 
    base_url: 'https://api.openai.com/v1',
    temperature: 0.7,
    max_tokens: 4096,
  })
  modalVisible.value = true
}

function handleEdit(model: AIModel) {
  isCreating.value = false
  Object.assign(editForm, { ...model, api_key: '' })
  modalVisible.value = true
}

async function handleSave() {
  if (!editForm.name) { message.warning('请填写配置名称'); return }
  // ccr-proxy 直连时 model 可选（留空走服务端默认模型）；其余 provider 仍必填
  if (!editForm.model && editForm.provider !== 'ccr-proxy') { message.warning('请填写模型名称'); return }
  
  try {
    if (isCreating.value) {
      const data = { ...editForm }
      delete data.id
      await settingsApi.createAiModel(data)
      message.success('模型配置创建成功')
    } else {
      await settingsApi.updateAiModel(editForm.id!, editForm)
      message.success('模型配置更新成功')
    }
    modalVisible.value = false
    await fetchModels()
  } catch (err) {
    // Error handled by interceptor
  }
}

function handleDelete(model: AIModel) {
  Modal.confirm({
    title: '删除模型', 
    content: `确定删除模型「${model.name}」？`, 
    okType: 'danger',
    async onOk() { 
      try {
        await settingsApi.deleteAiModel(model.id)
        message.success('删除成功') 
        await fetchModels()
      } catch (err) {}
    },
  })
}

async function handleTest(model: AIModel) {
  testing.value = true
  try {
    // 后端测试失败时也是 HTTP 200（返回体里 status: "error"），不是非 2xx，
    // 之前这里没读 response 直接弹成功，导致不管实际测没测通都显示"测试通过"
    const res: any = await settingsApi.testAiModel(model.id)
    if (res?.status === 'connected') {
      message.success(`模型「${model.name}」连通性测试通过`)
    } else {
      message.error(res?.message || `模型「${model.name}」连通性测试失败`)
    }
    await fetchModels()
  } catch (err: any) {
    message.error(err?.response?.data?.detail || '连通性测试失败（请求异常）')
  } finally {
    testing.value = false
  }
}

async function setDefaultGenerate(model: AIModel) {
  try {
    await settingsApi.setDefaultGenerate(model.id)
    message.success(`已将「${model.name}」设为默认生成模型`)
    await fetchModels()
  } catch (err) {}
}

async function setDefaultReview(model: AIModel) {
  try {
    await settingsApi.setDefaultReview(model.id)
    message.success(`已将「${model.name}」设为默认评审模型`)
    await fetchModels()
  } catch (err) {}
}

async function setDefaultUI(model: AIModel) {
  try {
    await settingsApi.setDefaultUIMode(model.id)
    message.success(`已将「${model.name}」设为默认UI自动化模型`)
    await fetchModels()
  } catch (err) {}
}

async function setDefaultGlobal(model: AIModel) {
  try {
    await settingsApi.setDefaultGlobal(model.id)
    message.success(`已将「${model.name}」设为全局默认模型`)
    await fetchModels()
  } catch (err) {}
}
</script>

<template>
  <div class="ai-model-config">
    <div class="page-header">
      <div class="header-title">
        <SettingOutlined class="header-icon" />
        <div>
          <h2>AI 模型配置</h2>
          <p class="header-desc">管理多个 AI 模型，设置默认生成和评审模型</p>
        </div>
      </div>
      <a-button type="primary" @click="handleCreate" v-if="userStore.hasPermission('config:ai:edit')"><PlusOutlined /> 添加模型</a-button>
    </div>

    <a-alert
      type="info"
      show-icon
      closable
      style="margin-bottom: 20px"
    >
      <template #message>
        <span style="font-weight: 600">💡 UI 自动化模型配置与兼容推荐</span>
      </template>
      <template #description>
        <div style="font-size: 13px; line-height: 1.6; color: #595959">
          UI 自动化执行引擎 (Midscene) 规划与定位需要使用<strong>支持屏幕识图定位的多模态视觉模型 (VLM)</strong>。系统已内置自动坐标转换解析（Auto Family）：
          <div style="margin-top: 4px; display: flex; gap: 8px; flex-wrap: wrap">
            <a-tag color="blue">通义千问视觉系列 (推荐): Qwen/Qwen3.6-35B-A3B, Qwen2.5-VL-72B, qwen-vl-max</a-tag>
            <a-tag color="purple">智谱 GLM-V 视觉系列: GLM-4V, GLM-4.6V (注: 纯文本 GLM-5.2 不可用于UI定位)</a-tag>
            <a-tag color="orange">火山/豆包视觉系列: doubao-vision, vlm-ui-tars-doubao-1.5</a-tag>
          </div>
        </div>
      </template>
    </a-alert>

    <a-spin :spinning="loading">
      <a-empty v-if="models.length === 0" description="暂无模型配置" style="margin-top: 60px" />
      <a-row v-else :gutter="[16, 16]">
        <a-col :span="8" v-for="model in models" :key="model.id">
          <a-card class="model-card" hoverable>
            <template #title>
              <div class="model-title">
                <ApiOutlined style="color: #1890ff" />
                <span>{{ model.name }}</span>
              </div>
            </template>
            <template #extra>
              <a-badge :color="statusConfig[model.status]?.color || '#8c8c8c'" :text="statusConfig[model.status]?.text || '未知'" />
            </template>

            <div class="model-info">
              <div class="info-row">
                <span class="label">提供商：</span>
                <a-tag>{{ providers.find(p => p.value === model.provider)?.label || model.provider }}</a-tag>
              </div>
              <div class="info-row">
                <span class="label">模型：</span>
                <span class="mono">{{ model.model }}</span>
              </div>
              <div class="info-row">
                <span class="label">API Key：</span>
                <span class="mono">{{ model.api_key ? `sk-***...${model.api_key.slice(-4)}` : '已脱敏保护' }}</span>
              </div>
              <div class="info-row">
                <span class="label">温度：</span>
                <span>{{ model.temperature }}</span>
                <span style="margin-left: 16px" class="label">最大Token：</span>
                <span>{{ model.max_tokens }}</span>
              </div>
            </div>

            <!-- 默认标记 -->
            <div class="model-defaults">
              <a-tooltip :title="model.is_default_generate ? '当前默认生成模型' : '设为默认生成模型'">
                <a-tag
                  :color="model.is_default_generate ? 'success' : 'default'"
                  style="cursor: pointer"
                  @click="setDefaultGenerate(model)"
                >
                  <component :is="model.is_default_generate ? StarFilled : StarOutlined" />
                  生成
                </a-tag>
              </a-tooltip>
              <a-tooltip :title="model.is_default_review ? '当前默认评审模型' : '设为默认评审模型'">
                <a-tag
                  :color="model.is_default_review ? 'warning' : 'default'"
                  style="cursor: pointer"
                  @click="setDefaultReview(model)"
                >
                  <component :is="model.is_default_review ? StarFilled : StarOutlined" />
                  评审
                </a-tag>
              </a-tooltip>
              <a-tooltip :title="model.is_default_ui_automation ? '当前默认UI自动化模型（必须为视觉VLM模型）' : '设为默认UI自动化模型（推荐 Qwen3.6-35B-A3B / Qwen2.5-VL / GLM-4V / 豆包视觉）'">
                <a-tag
                  :color="model.is_default_ui_automation ? 'processing' : 'default'"
                  style="cursor: pointer"
                  @click="setDefaultUI(model)"
                >
                  <component :is="model.is_default_ui_automation ? StarFilled : StarOutlined" />
                  UI自动化
                </a-tag>
              </a-tooltip>
              <a-tooltip :title="model.is_default_global ? '当前全局默认模型（最后兜底）' : '设为全局默认模型（无专项默认时兜底）'">
                <a-tag
                  :color="model.is_default_global ? 'purple' : 'default'"
                  style="cursor: pointer"
                  @click="setDefaultGlobal(model)"
                >
                  <component :is="model.is_default_global ? StarFilled : StarOutlined" />
                  全局
                </a-tag>
              </a-tooltip>
            </div>

            <template #actions>
              <a-button type="link" @click="handleTest(model)"><ExperimentOutlined /> 测试</a-button>
              <a-button type="link" @click="handleEdit(model)" v-if="userStore.hasPermission('config:ai:edit')"><EditOutlined /> 编辑</a-button>
              <a-button type="link" danger @click="handleDelete(model)" v-if="userStore.hasPermission('config:ai:edit')"><DeleteOutlined /> 删除</a-button>
            </template>
          </a-card>
        </a-col>
      </a-row>
    </a-spin>

    <a-modal v-model:open="modalVisible" :title="isCreating ? '添加 AI 模型' : '编辑 AI 模型'" width="600px" @ok="handleSave">
      <a-form layout="vertical">
        <a-row :gutter="16">
          <a-col :span="12">
            <a-form-item label="配置名称" required>
              <a-input v-model:value="editForm.name" placeholder="如: GPT-4" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="提供商" required>
              <a-select v-model:value="editForm.provider">
                <a-select-option v-for="p in providers" :key="p.value" :value="p.value">{{ p.label }}</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
        </a-row>
        <a-form-item label="模型名" :required="editForm.provider !== 'ccr-proxy'">
          <a-input
            v-model:value="editForm.model"
            :placeholder="editForm.provider === 'ccr-proxy' ? '留空走 ccr-proxy 服务端默认模型' : '如: gpt-4, deepseek-chat'"
            style="font-family: monospace"
          />
        </a-form-item>
        <a-form-item label="API Key" :required="isCreating">
          <a-input-password
            v-model:value="editForm.api_key"
            :placeholder="isCreating ? '输入 API Key' : '不修改密钥请直接留空'"
          />
        </a-form-item>
        <a-form-item label="Base URL">
          <a-input v-model:value="editForm.base_url" placeholder="https://api.openai.com/v1" style="font-family: monospace" />
        </a-form-item>
        <a-row :gutter="16">
          <a-col :span="12">
            <a-form-item label="温度">
              <a-slider v-model:value="editForm.temperature" :min="0" :max="2" :step="0.1" :marks="{ 0: '0', 0.7: '0.7', 2: '2' }" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="最大 Token">
              <a-input-number v-model:value="editForm.max_tokens" :min="256" :max="128000" style="width: 100%" />
            </a-form-item>
          </a-col>
        </a-row>
      </a-form>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.ai-model-config {
  height: 100%;
  overflow-y: auto;
  padding-bottom: 24px;

  .page-header {
    display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 20px;
    .header-title {
      display: flex; align-items: center; gap: 12px;
      .header-icon { font-size: 28px; color: #722ed1; background: rgba(114, 46, 209, 0.1); padding: 10px; border-radius: 10px; }
      h2 { margin: 0; font-size: 20px; font-weight: 600; }
      .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
    }
  }

  .model-card {
    border-radius: 8px;
    height: 100%;
    .model-title { display: flex; align-items: center; gap: 8px; }
    .model-info {
      .info-row { margin-bottom: 8px; font-size: 13px; .label { color: #8c8c8c; } .mono { font-family: monospace; } }
    }
    .model-defaults { display: flex; gap: 8px; margin-top: 12px; padding-top: 12px; border-top: 1px solid rgba(255,255,255,0.06); }
  }
}
</style>
