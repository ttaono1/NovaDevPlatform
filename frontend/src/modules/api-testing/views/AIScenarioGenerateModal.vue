<!--
AI 快速新建场景

用户输入一句自然语言意图，AI 从项目现有接口资产目录里挑选并编排出一条链路。
如果 AI 觉得信息不够（比如同名接口有多个），会反问一个问题，
这里展示成聊天气泡，用户回答后带着历史对话继续请求，直到 AI 给出最终方案。
方案只是预览确认，真正创建走 scenarioApi.create（带 steps 字段），
创建成功后跳到已有的场景编辑器做精修——这里不重复造一套编辑 UI。
-->

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { message } from 'ant-design-vue'
import { SendOutlined, RobotOutlined } from '@ant-design/icons-vue'
import { aiScenarioGenerateApi, scenarioApi } from '@/modules/api-testing/api/apiTestApi'
import { settingsApi } from '@/api/index'

const props = defineProps<{ projectId?: string; space?: string }>()
const emit = defineEmits<{ (e: 'created', scenarioId: string): void }>()

const visible = ref(false)
const description = ref('')
const generating = ref(false)
const creating = ref(false)

type ChatTurn = { role: 'user' | 'assistant'; content: string }
const conversation = ref<ChatTurn[]>([])
const pendingReply = ref('')

type ReadyPlan = {
  scenario_name: string
  scenario_description?: string
  steps: any[]
}
const plan = ref<ReadyPlan | null>(null)

// 模型/提示词选择:跟 ApiCaseGenerator.vue 的"AI生成任务"页保持同一套约定——
// 模型默认取 is_default_generate 标记的那个,没有就用列表第一个;
// 提示词按 category=scenario_generation 过滤(对应 seed_all_prompts.py 里新增的那条),
// 默认选 type=api_generate_scenario_from_intent 且 is_default 的一条。
const availableModels = ref<any[]>([])
const availablePrompts = ref<any[]>([])
const modelId = ref<string | undefined>(undefined)
const promptId = ref<string | undefined>(undefined)
const PROMPT_CATEGORY = 'scenario_generation'
const DEFAULT_PROMPT_TYPE = 'api_generate_scenario_from_intent'

onMounted(async () => {
  try {
    const [models, prompts]: [any[], any[]] = await Promise.all([
      settingsApi.listAiModels(),
      settingsApi.listPrompts(),
    ])
    availableModels.value = models
    modelId.value = (models.find((m: any) => m.is_default_generate) || models[0])?.id
    availablePrompts.value = prompts.filter((p: any) => p.category === PROMPT_CATEGORY)
    promptId.value = (
      availablePrompts.value.find((p: any) => p.type === DEFAULT_PROMPT_TYPE && p.is_default)
      || availablePrompts.value[0]
    )?.id
  } catch { /* 选不到就不传,后端会走自己的默认降级逻辑 */ }
})

const started = computed(() => conversation.value.length > 0 || !!plan.value)

function reset() {
  description.value = ''
  conversation.value = []
  pendingReply.value = ''
  plan.value = null
}

function open() {
  reset()
  visible.value = true
}

function close() {
  visible.value = false
}

// description 是固定不变的"第一句话"，永远单独作为 description 字段传给后端；
// conversation 只装 description 之后的来回（从 AI 的第一个追问开始，assistant/user 交替）。
// 用户每次新回答必须在调用前就 push 进 conversation，否则后端这一轮看不到用户刚回答的内容
// （踩过这个坑：之前在拿到响应之后才 push，等于每次都把上一轮的回答漏发给后端）。
async function callApi() {
  generating.value = true
  try {
    const res: any = await aiScenarioGenerateApi.generate({
      project_id: props.projectId,
      space: props.space || 'baseline',
      description: description.value,
      conversation: conversation.value,
      model_id: modelId.value,
      prompt_id: promptId.value,
    })
    if (res.status === 'need_clarification') {
      conversation.value.push({ role: 'assistant', content: res.question })
    } else if (res.status === 'ready') {
      plan.value = {
        scenario_name: res.scenario_name,
        scenario_description: res.scenario_description,
        steps: res.steps || [],
      }
    }
  } catch (e: any) {
    message.error('生成失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    generating.value = false
  }
}

function handleStart() {
  if (!description.value.trim()) {
    message.warning('请先描述一下想测试的场景')
    return
  }
  callApi()
}

function handleReply() {
  if (!pendingReply.value.trim()) return
  conversation.value.push({ role: 'user', content: pendingReply.value })
  pendingReply.value = ''
  callApi()
}

async function handleConfirmCreate() {
  if (!plan.value) return
  creating.value = true
  try {
    const res: any = await scenarioApi.create({
      name: plan.value.scenario_name,
      description: plan.value.scenario_description,
      project_id: props.projectId,
      space: props.space || 'baseline',
      steps: plan.value.steps,
    })
    message.success('场景已创建，进入编辑器核对细节')
    close()
    emit('created', res.id)
  } catch (e: any) {
    message.error('创建失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    creating.value = false
  }
}

defineExpose({ open })
</script>

<template>
  <a-modal
    v-model:open="visible"
    title="AI 快速新建场景"
    width="640px"
    :footer="null"
    :mask-closable="false"
  >
    <div class="ai-generate-modal">
      <template v-if="!started">
        <a-alert
          type="info"
          show-icon
          message="AI 会从当前项目已有的接口资产里挑选并编排出一条链路，遇到不确定的地方（比如同名接口有多个）会反问你"
          style="margin-bottom: 12px"
        />
        <a-textarea
          v-model:value="description"
          :rows="3"
          placeholder="例如：测试用户注册后登录并修改资料的完整链路"
        />
        <a-form layout="vertical" class="model-prompt-form">
          <a-form-item label="AI 大模型" required>
            <a-select v-model:value="modelId" placeholder="选择用于生成的AI大模型" style="width: 100%">
              <a-select-option v-for="m in availableModels" :key="m.id" :value="m.id">
                {{ m.name }}({{ m.provider }}/{{ m.model }})
              </a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="提示词模板" required>
            <a-select v-model:value="promptId" placeholder="选择用于生成的提示词模板" style="width: 100%">
              <a-select-option v-for="p in availablePrompts" :key="p.id" :value="p.id">
                {{ p.name }}
              </a-select-option>
            </a-select>
          </a-form-item>
        </a-form>
        <div class="actions">
          <a-button type="primary" :loading="generating" @click="handleStart">开始生成</a-button>
        </div>
      </template>

      <template v-else>
        <div class="chat-log">
          <div class="chat-turn user"><span class="bubble">{{ description }}</span></div>
          <div v-for="(turn, i) in conversation" :key="i" class="chat-turn" :class="turn.role">
            <RobotOutlined v-if="turn.role === 'assistant'" class="avatar" />
            <span class="bubble">{{ turn.content }}</span>
          </div>
        </div>

        <template v-if="!plan">
          <div class="reply-row">
            <a-input
              v-model:value="pendingReply"
              placeholder="回答 AI 的问题"
              :disabled="generating"
              @press-enter="handleReply"
            />
            <a-button type="primary" :loading="generating" @click="handleReply">
              <SendOutlined />
            </a-button>
          </div>
        </template>

        <template v-else>
          <a-divider>方案预览</a-divider>
          <h4>{{ plan.scenario_name }}</h4>
          <p class="plan-desc">{{ plan.scenario_description }}</p>
          <a-list size="small" bordered :data-source="plan.steps">
            <template #renderItem="{ item, index }">
              <a-list-item>
                {{ index + 1 }}. {{ item.name }}
                <a-tag color="blue" style="margin-left: 8px">{{ item.step_config?.method }}</a-tag>
                <span class="step-url">{{ item.step_config?.url }}</span>
              </a-list-item>
            </template>
          </a-list>
          <div class="actions">
            <a-button @click="reset">重新描述</a-button>
            <a-button type="primary" :loading="creating" @click="handleConfirmCreate">
              确认创建，进入编辑器核对
            </a-button>
          </div>
        </template>
      </template>
    </div>
  </a-modal>
</template>

<style lang="less" scoped>
.ai-generate-modal {
  .model-prompt-form { margin-top: 12px; }
  .actions { margin-top: 12px; display: flex; justify-content: flex-end; gap: 8px; }
  .chat-log { max-height: 320px; overflow-y: auto; margin-bottom: 12px; }
  .chat-turn {
    margin-bottom: 8px; display: flex; align-items: flex-start; gap: 6px;
    &.user { justify-content: flex-end; .bubble { background: #e6f4ff; } }
    &.assistant .bubble { background: #f5f5f5; }
    .avatar { margin-top: 6px; color: #1890ff; }
    // 全局用的是 antd 暗色算法(见 App.vue 的 theme.darkAlgorithm),默认文字色是浅色,
    // 配上气泡这里特意用的浅色背景就会白字白底看不清——这里的气泡文字颜色不跟着全局主题走,
    // 固定用深色，因为背景色本身也是固定的浅色，不会跟着主题切换
    .bubble { display: inline-block; padding: 6px 12px; border-radius: 8px; max-width: 480px; color: rgba(0, 0, 0, 0.85); }
  }
  .reply-row { display: flex; gap: 8px; }
  .plan-desc { color: #8c8c8c; font-size: 13px; }
  .step-url { color: #8c8c8c; margin-left: 8px; font-size: 12px; }
}
</style>
