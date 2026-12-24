<script setup lang="ts">
/**
 * 通用业务实体内嵌 AI 分析面板（EntityAiPanel）
 *
 * - 支持任意已注册领域（defect / test_plan / project / requirement / execution / suite / project_plan / wiki）
 * - 自动幂等加载该实体的专属历史会话（不同实体绝不串上下文，也不污染主助手列表）
 * - 展示实体快捷提示词 + 多轮 Markdown 对话 + 内嵌可编辑草稿确认卡（DraftItemPanel）
 * - 确认草稿落库后触发 @draft-executed，方便宿主详情页立即刷新最新数据
 * - 内置 AiPlatformClient 注入点，支持站内与未来 /embed/ai/* 跨平台无缝复用
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { marked } from 'marked'
import {
  CopyOutlined,
  LinkOutlined,
  RobotOutlined,
  SendOutlined,
  StopOutlined,
  ThunderboltOutlined,
  UserOutlined,
} from '@ant-design/icons-vue'
import { defaultAiPlatformClient, type AiPlatformClient } from '@/sdk/aiPlatformClient'
import { getDomainPreset, getDomainQuickPrompts, normalizeDomainType, type DomainQuickPrompt } from '@/components/ai/domainAiPresets'
import DraftItemPanel from '@/components/ai/DraftItemPanel.vue'
import DispatchToClaudeButton from '@/components/ai/DispatchToClaudeButton.vue'
import { notifyEntityPanelOpened, unregisterEntityPanelCloser } from '@/stores/aiUiState'
import { sanitizeHtml } from '@/utils/safeHtml'

const props = withDefaults(
  defineProps<{
    entityType: string
    entityId: string
    entityTitle?: string
    projectId?: string
    showDispatchButton?: boolean
    embedded?: boolean
    quickPrompts?: DomainQuickPrompt[]
    client?: AiPlatformClient
  }>(),
  {
    showDispatchButton: true,
    embedded: false,
  }
)

const emit = defineEmits<{
  (e: 'draft-executed', evt: { intent: any; result: any }): void
  (e: 'close-requested'): void
}>()

const router = useRouter()
const apiClient = computed(() => props.client || defaultAiPlatformClient)
const canonicalType = computed(() => normalizeDomainType(props.entityType))
const preset = computed(() => getDomainPreset(canonicalType.value))
const quickPrompts = computed(() =>
  props.quickPrompts?.length ? props.quickPrompts : getDomainQuickPrompts(canonicalType.value)
)

interface ChatTurnItem {
  role: 'user' | 'assistant'
  content: string
  tools?: string[]
  citations?: Array<{ type: string; id: string; label: string; url: string }>
  intents?: any[]
}

const loadingSession = ref(false)
const conversationId = ref<string | null>(null)
const entityContext = ref<any>(null)
const messagesList = ref<ChatTurnItem[]>([])
const sessionIntents = ref<any[]>([])
const inputText = ref('')
const runningJobId = ref<string | null>(null)
const abortCtrl = ref<AbortController | null>(null)
const scrollRef = ref<HTMLDivElement | null>(null)
let sessionLoadSeq = 0

function renderMd(text: string): string {
  if (!text) return ''
  try {
    return sanitizeHtml(marked.parse(text, { breaks: true, async: false }) as string)
  } catch {
    return sanitizeHtml(text)
  }
}

function scrollToBottom() {
  nextTick(() => {
    const el = scrollRef.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    message.success('已复制内容')
  } catch {
    message.error('复制失败')
  }
}

function extractErr(e: any, fallback: string): string {
  return e?.response?.data?.detail || e?.response?.data?.message || e?.message || fallback
}

async function loadEntitySession() {
  if (!props.entityId || !canonicalType.value) return
  const seq = ++sessionLoadSeq
  // 切单瞬间先清空上一单残留对话与草稿，防止错看旧上下文
  conversationId.value = null
  entityContext.value = null
  messagesList.value = []
  sessionIntents.value = []
  loadingSession.value = true
  try {
    const res: any = await apiClient.value.ensureEntitySession({
      entity_type: canonicalType.value,
      entity_id: props.entityId,
      title: props.entityTitle || undefined,
    })
    if (seq !== sessionLoadSeq) return
    entityContext.value = res?.context || null
    conversationId.value = res?.conversation?.id || null
    const rawIntents: any[] = Array.isArray(res?.intents) ? res.intents : []
    sessionIntents.value = rawIntents
    const rawMsgs: any[] = Array.isArray(res?.messages) ? res.messages : []
    messagesList.value = rawMsgs
      .filter((m) => m.role === 'user' || m.role === 'assistant')
      .map((m) => ({
        role: m.role,
        content: m.content || '',
        tools: Array.isArray(m.tool_traces) ? m.tool_traces.map((t: any) => t?.tool || t?.name).filter(Boolean) : [],
        citations: Array.isArray(m.citations) ? m.citations : [],
        intents: [],
      }))
    scrollToBottom()
  } catch (e: any) {
    if (seq === sessionLoadSeq) {
      message.error(extractErr(e, '加载实体 AI 会话失败'))
    }
  } finally {
    if (seq === sessionLoadSeq) {
      loadingSession.value = false
    }
  }
}

async function handleSend(customPrompt?: string) {
  const text = (customPrompt ?? inputText.value).trim()
  if (!text || runningJobId.value) return
  if (customPrompt === undefined) inputText.value = ''

  messagesList.value.push({ role: 'user', content: text })
  const liveIdx =
    messagesList.value.push({
      role: 'assistant',
      content: '',
      tools: [],
      citations: [],
      intents: [],
    }) - 1
  const getLive = () => messagesList.value[liveIdx]
  scrollToBottom()

  runningJobId.value = 'starting'
  abortCtrl.value = apiClient.value.chatStream(
    {
      conversation_id: conversationId.value,
      scope_type: canonicalType.value,
      scope_id: props.entityId,
      message: text,
      page_context: {
        entity_type: canonicalType.value,
        entity_id: props.entityId,
        project_id: entityContext.value?.project_id || props.projectId || undefined,
        from_entity_panel: true,
      },
    },
    {
      onHeaders: (headers) => {
        const jid = headers.get('X-AI-Job-Id')
        const cid = headers.get('X-AI-Conversation-Id')
        if (jid) runningJobId.value = jid
        if (cid) conversationId.value = cid
      },
      onEvent: (ev) => {
        const live = getLive()
        if (!live) return
        const et = ev.event_type
        const p = ev.payload || {}
        if (et === 'tool_start') {
          live.tools = live.tools || []
          if (p.tool && !live.tools.includes(p.tool)) live.tools.push(p.tool)
        } else if (et === 'answer_delta') {
          live.content += p.text || ''
          scrollToBottom()
        } else if (et === 'intent_created') {
          const card = {
            id: p.intent_id || p.id,
            intent_type: p.intent_type,
            title: p.title,
            diff_preview: p.diff_preview || {},
            action_payload: p.diff_preview || {},
            status: p.status || 'pending',
          }
          live.intents = live.intents || []
          if (!live.intents.some((x) => x.id === card.id)) live.intents.push(card)
          if (!sessionIntents.value.some((x) => x.id === card.id)) {
            sessionIntents.value = [card, ...sessionIntents.value]
          }
          scrollToBottom()
        } else if (et === 'done') {
          if (Array.isArray(p.citations)) live.citations = p.citations
          runningJobId.value = null
          scrollToBottom()
        } else if (et === 'error') {
          live.content += `\n\n> ⚠️ ${p.message || '执行失败'}`
          runningJobId.value = null
        }
      },
      onError: (err) => {
        const live = getLive()
        if (live) live.content += `\n\n> ⚠️ ${err?.message || '连接中断'}`
        runningJobId.value = null
      },
      onClose: () => {
        runningJobId.value = null
      },
    }
  )
}

async function stopCurrentTurn() {
  abortCtrl.value?.abort()
  if (runningJobId.value && runningJobId.value !== 'starting') {
    try {
      await apiClient.value.cancelAssistantJob(runningJobId.value)
    } catch {
      // ignore
    }
  }
  runningJobId.value = null
}

function handleNavigate(url: string) {
  if (!url) return
  if (props.client) {
    props.client.navigate(url)
  } else {
    void router.push(url)
  }
}

function onDraftUpdated(updated: any) {
  sessionIntents.value = sessionIntents.value.map((x) => (x.id === updated.id ? { ...x, ...updated } : x))
  for (const m of messagesList.value) {
    if (m.intents?.length) {
      m.intents = m.intents.map((x) => (x.id === updated.id ? { ...x, ...updated } : x))
    }
  }
}

function onDraftConfirmed(updated: any, result: any) {
  onDraftUpdated(updated)
  emit('draft-executed', { intent: updated, result })
}

function onDraftCancelled(updated: any) {
  onDraftUpdated(updated)
}

const closeSelf = () => emit('close-requested')

onMounted(() => {
  notifyEntityPanelOpened(closeSelf)
  void loadEntitySession()
})

onBeforeUnmount(() => {
  abortCtrl.value?.abort()
  unregisterEntityPanelCloser(closeSelf)
})

watch(
  () => [props.entityType, props.entityId],
  () => {
    abortCtrl.value?.abort()
    runningJobId.value = null
    void loadEntitySession()
  }
)
</script>

<template>
  <div class="entity-ai-panel" :class="{ 'is-embedded': embedded }">
    <!-- 顶部上下文与操作栏 -->
    <div class="panel-top-bar">
      <div class="top-info">
        <a-tag color="cyan">{{ preset?.displayLabel || entityType }}上下文已绑定</a-tag>
        <span v-if="entityContext?.project_name" class="proj-badge">项目：{{ entityContext.project_name }}</span>
      </div>
      <DispatchToClaudeButton
        v-if="showDispatchButton"
        :entity-type="canonicalType"
        :entity-ids="[entityId]"
        :entity-title="entityContext?.title || entityTitle"
        :client="apiClient"
        size="small"
      />
    </div>

    <!-- 快捷提示词芯片栏 -->
    <div class="quick-chips">
      <button
        v-for="item in quickPrompts"
        :key="item.label"
        type="button"
        class="quick-chip"
        :disabled="Boolean(runningJobId)"
        :title="item.desc || item.prompt"
        @click="handleSend(item.prompt)"
      >
        <ThunderboltOutlined /> {{ item.label }}
      </button>
    </div>

    <!-- 待处理草稿置顶区（刷新后也能直接看到本实体产生的待确认草稿） -->
    <div v-if="sessionIntents.some((x) => x.status === 'pending')" class="pending-drafts-strip">
      <div class="strip-label">本{{ preset?.displayLabel || '实体' }}待确认草稿</div>
      <DraftItemPanel
        v-for="intent in sessionIntents.filter((x) => x.status === 'pending')"
        :key="'top-' + intent.id"
        :intent="intent"
        :client="apiClient"
        @updated="onDraftUpdated"
        @confirmed="onDraftConfirmed"
        @cancelled="onDraftCancelled"
      />
    </div>

    <!-- 多轮对话区 -->
    <a-spin :spinning="loadingSession" wrapper-class-name="chat-spin-wrap">
      <div ref="scrollRef" class="chat-body">
        <div v-if="!messagesList.length && !loadingSession" class="empty-hint">
          <RobotOutlined style="font-size: 28px; color: #2ea08f" />
          <div class="empty-title">已自动加载当前{{ preset?.displayLabel || '实体' }}上下文</div>
          <div class="empty-sub">点击上方快捷分析指令，或直接提问（对话仅绑定当前记录，不污染全局助手）</div>
        </div>

        <div v-for="(m, idx) in messagesList" :key="idx" class="msg-row" :class="`role-${m.role}`">
          <div class="msg-avatar">
            <UserOutlined v-if="m.role === 'user'" />
            <RobotOutlined v-else />
          </div>
          <div class="msg-content-wrap">
            <div v-if="m.role === 'user'" class="user-text">{{ m.content }}</div>
            <template v-else>
              <div v-if="m.tools?.length" class="tools-line">
                已调用工具：{{ m.tools.join('、') }}
              </div>
              <div class="md-body" v-html="renderMd(m.content) || (runningJobId ? '思考分析中...' : '')" />
              <div v-if="m.citations?.length" class="citations-row">
                <a
                  v-for="c in m.citations"
                  :key="c.type + c.id"
                  class="citation-pill"
                  @click="handleNavigate(c.url)"
                >
                  <LinkOutlined /> {{ c.label }}
                </a>
              </div>
              <div v-if="m.content && !runningJobId" class="msg-tools-bar">
                <a-button type="text" size="small" @click="copyText(m.content)">
                  <CopyOutlined /> 复制
                </a-button>
              </div>
            </template>
          </div>
        </div>
      </div>
    </a-spin>

    <!-- 底部输入框 -->
    <div class="composer-bar">
      <a-textarea
        v-model:value="inputText"
        :auto-size="{ minRows: 2, maxRows: 4 }"
        placeholder="针对当前记录提问...（Enter 发送，Shift+Enter 换行）"
        :disabled="Boolean(runningJobId)"
        @keydown.enter.exact.prevent="handleSend()"
      />
      <div class="composer-actions">
        <a-button v-if="runningJobId" danger size="small" @click="stopCurrentTurn">
          <StopOutlined /> 停止
        </a-button>
        <a-button
          v-else
          type="primary"
          size="small"
          class="btn-send"
          :disabled="!inputText.trim()"
          @click="handleSend()"
        >
          <SendOutlined /> 发送
        </a-button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.entity-ai-panel {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 460px;
  gap: 10px;
}

.entity-ai-panel.is-embedded {
  min-height: 0;
  gap: 8px;
}

.entity-ai-panel.is-embedded .chat-body {
  min-height: 160px;
  max-height: none;
  flex: 1;
}

.entity-ai-panel.is-embedded .panel-top-bar {
  padding-bottom: 2px;
}

.panel-top-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.top-info {
  display: flex;
  align-items: center;
  gap: 6px;
}

.proj-badge {
  font-size: 12px;
  color: #8b949e;
}

.quick-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.quick-chip {
  border: 1px solid rgba(46, 160, 143, 0.45);
  background: rgba(46, 160, 143, 0.1);
  color: #2ea08f;
  border-radius: 14px;
  padding: 4px 10px;
  font-size: 12px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  transition: all 0.15s;
}

.quick-chip:hover:not(:disabled) {
  background: rgba(46, 160, 143, 0.22);
}

.quick-chip:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.pending-drafts-strip {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 280px;
  overflow-y: auto;
}

.strip-label {
  font-size: 12px;
  font-weight: 600;
  color: #f0ad4e;
}

.chat-spin-wrap {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.chat-spin-wrap :deep(.ant-spin-container) {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.chat-body {
  flex: 1;
  min-height: 220px;
  max-height: 55vh;
  overflow-y: auto;
  padding: 10px;
  border-radius: 8px;
  background: rgba(13, 17, 23, 0.04);
  border: 1px solid rgba(128, 128, 128, 0.2);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.empty-hint {
  margin: auto;
  text-align: center;
  padding: 24px 12px;
}

.empty-title {
  margin-top: 8px;
  font-weight: 600;
  font-size: 14px;
}

.empty-sub {
  margin-top: 4px;
  font-size: 12px;
  color: #8c8c8c;
}

.msg-row {
  display: flex;
  gap: 8px;
  align-items: flex-start;
}

.msg-avatar {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  font-size: 13px;
  background: rgba(46, 160, 143, 0.16);
  color: #2ea08f;
}

.msg-row.role-user .msg-avatar {
  background: rgba(22, 119, 255, 0.15);
  color: #1677ff;
}

.msg-content-wrap {
  min-width: 0;
  flex: 1;
}

.user-text {
  padding: 8px 12px;
  border-radius: 8px;
  background: rgba(22, 119, 255, 0.1);
  font-size: 13px;
  white-space: pre-wrap;
}

.tools-line {
  font-size: 11.5px;
  color: #8c8c8c;
  margin-bottom: 4px;
}

.md-body {
  font-size: 13px;
  line-height: 1.65;
  word-break: break-word;
}

.md-body :deep(pre) {
  padding: 8px 10px;
  border-radius: 6px;
  background: rgba(0, 0, 0, 0.06);
  overflow-x: auto;
}

.citations-row {
  margin-top: 6px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.citation-pill {
  font-size: 11.5px;
  padding: 2px 8px;
  border-radius: 10px;
  border: 1px solid rgba(22, 119, 255, 0.35);
  color: #1677ff;
  cursor: pointer;
}

.msg-tools-bar {
  margin-top: 2px;
}

.composer-bar {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.composer-actions {
  display: flex;
  justify-content: flex-end;
}

.btn-send {
  background: #2ea08f;
  border-color: #2ea08f;
}
</style>
