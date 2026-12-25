<script setup lang="ts">
/**
 * 顶部快捷入口：上下文感知悬浮 AI 智能助手抽屉（AiChatDrawer）
 * 自动感知当前页面路由与项目上下文，支持 Markdown 富文本渲染、折叠检索过程、引用跳转与写意图人工确认。
 */
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { marked } from 'marked'
import {
  RobotOutlined,
  UserOutlined,
  SendOutlined,
  StopOutlined,
  ExpandOutlined,
  CheckOutlined,
  CloseOutlined,
  PlusOutlined,
  CopyOutlined,
  LinkOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons-vue'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'
import { resolveRouteAiContext } from '@/utils/aiRouteContext'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ (e: 'update:open', val: boolean): void }>()

const route = useRoute()
const router = useRouter()

interface ChatItem {
  role: 'user' | 'assistant'
  content: string
  tools?: string[]
  citations?: Array<{ type: string; id: string; label: string; url: string }>
  intents?: Array<any>
}

const conversationId = ref<string | null>(null)
const inputText = ref('')
const messagesList = ref<ChatItem[]>([])
const runningJobId = ref<string | null>(null)
const abortCtrl = ref<AbortController | null>(null)
const scrollBodyRef = ref<HTMLDivElement | null>(null)
const expandedTools = ref<Record<number, boolean>>({})

const routeAiCtx = computed(() => resolveRouteAiContext(route))
const currentPageTitle = computed(() => routeAiCtx.value.badgeLabel)
const quickStarters = computed(() =>
  routeAiCtx.value.starters.map((s) => ({
    title: s.label,
    desc: s.desc || s.prompt,
    prompt: s.prompt,
  }))
)

function renderMd(text: string): string {
  if (!text) return ''
  try {
    return marked.parse(text, { breaks: true, async: false }) as string
  } catch {
    return text
  }
}

function scrollToBottom() {
  nextTick(() => {
    const el = scrollBodyRef.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

async function copyReply(text: string) {
  if (!text) return
  try {
    await navigator.clipboard.writeText(text)
    message.success('已复制回复内容')
  } catch {
    message.error('复制失败')
  }
}

function extractPageContext() {
  const r = routeAiCtx.value
  const ctx: Record<string, any> = { route: r.route, title: r.title, from_sidebar: true }
  if (r.entity_type) ctx.entity_type = r.entity_type
  if (r.entity_id) ctx.entity_id = r.entity_id
  if (r.project_id) ctx.project_id = r.project_id
  return ctx
}

function resetChat() {
  abortCtrl.value?.abort()
  runningJobId.value = null
  conversationId.value = null
  messagesList.value = []
  expandedTools.value = {}
}

async function handleSend(customPrompt?: string) {
  const text = (customPrompt ?? inputText.value).trim()
  if (!text || runningJobId.value) return
  if (customPrompt === undefined) inputText.value = ''
  messagesList.value.push({ role: 'user', content: text })
  const liveIdx =
    messagesList.value.push({ role: 'assistant', content: '', tools: [], citations: [], intents: [] }) - 1
  const getLive = () => messagesList.value[liveIdx]
  scrollToBottom()

  runningJobId.value = 'starting'
  abortCtrl.value?.abort()
  abortCtrl.value = aiPlatformApi.streamAssistantChat(
    {
      conversation_id: conversationId.value,
      scope_type: 'personal',
      message: text,
      page_context: { ...extractPageContext(), from_sidebar: true },
    },
    {
      onHeaders: (headers) => {
        const cid = headers.get('X-AI-Conversation-Id')
        const jid = headers.get('X-AI-Job-Id')
        if (cid) conversationId.value = cid
        if (jid) runningJobId.value = jid
      },
      onEvent: (env) => {
        const live = getLive()
        if (!live) return
        if (env.job_id && runningJobId.value === 'starting') runningJobId.value = env.job_id
        const t = env.type
        const d = env.data || {}
        if (t === 'tool_start') {
          live.tools?.push(d.tool || 'tool')
          scrollToBottom()
        } else if (t === 'skill_loaded') {
          live.tools?.push(`skill:${d.code}`)
        } else if (t === 'answer_delta') {
          live.content += d.delta || ''
          scrollToBottom()
        } else if (t === 'intent_created') {
          live.intents?.push(d)
          scrollToBottom()
        } else if (t === 'done') {
          if (!live.content && (d.answer || d.content)) live.content = String(d.answer || d.content)
          if (d.citations) live.citations = d.citations
          runningJobId.value = null
          scrollToBottom()
        } else if (t === 'error') {
          live.content += `\n\n⚠️ ${d.message || '执行异常'}`
          runningJobId.value = null
          scrollToBottom()
        }
      },
      onError: (err) => {
        const live = getLive()
        if (live) live.content += `\n\n⚠️ 连接中断: ${err?.message || err}`
        runningJobId.value = null
      },
      onClose: () => {
        runningJobId.value = null
      },
    },
  )
}

function handleKeydown(e: KeyboardEvent) {
  if (e.isComposing) return
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    handleSend()
  }
}

async function handleCancelJob() {
  if (!runningJobId.value) return
  try {
    if (runningJobId.value !== 'starting') {
      await aiPlatformApi.cancelAssistantJob(runningJobId.value)
    }
  } finally {
    abortCtrl.value?.abort()
    runningJobId.value = null
  }
}

async function handleConfirmIntent(intent: any) {
  try {
    await aiPlatformApi.confirmIntent(intent.intent_id)
    intent.status = 'executed'
    message.success('写操作草稿已确认并落库执行')
  } catch (e: any) {
    message.error(e?.message || '执行失败')
  }
}

async function handleCancelIntent(intent: any) {
  try {
    await aiPlatformApi.cancelIntent(intent.intent_id)
    intent.status = 'cancelled'
    message.info('已取消写操作草稿')
  } catch (e: any) {
    message.error(e?.message || '取消失败')
  }
}

function openFullWorkbench() {
  emit('update:open', false)
  router.push('/ai/assistant')
}

watch(
  () => props.open,
  (val) => {
    if (!val && abortCtrl.value) {
      abortCtrl.value.abort()
    }
  }
)
</script>

<template>
  <a-drawer
    :open="open"
    placement="right"
    :width="500"
    :header-style="{ background: '#16181d', borderBottom: '1px solid #262930', padding: '12px 16px' }"
    :body-style="{
      display: 'flex',
      flexDirection: 'column',
      height: '100%',
      padding: 0,
      background: '#121317',
    }"
    @close="emit('update:open', false)"
  >
    <template #title>
      <div class="drawer-head">
        <div class="drawer-head-left">
          <span class="head-icon"><RobotOutlined /></span>
          <div>
            <div class="head-title">AI 智能助手</div>
            <div class="head-ctx">当前上下文：{{ currentPageTitle }}</div>
          </div>
        </div>
        <a-space size="small">
          <a-tooltip title="开启新对话">
            <a-button size="small" @click="resetChat"><PlusOutlined /></a-button>
          </a-tooltip>
          <a-button size="small" type="primary" ghost @click="openFullWorkbench">
            <ExpandOutlined /> 全屏
          </a-button>
        </a-space>
      </div>
    </template>

    <div ref="scrollBodyRef" class="chat-body">
      <div v-if="messagesList.length === 0" class="welcome-box">
        <div class="w-hero-icon"><RobotOutlined /></div>
        <div class="w-title">有什么我可以帮您？</div>
        <div class="w-sub">已感知当前页面上下文，支持只读检索平台数据与草稿起草</div>
        <div class="starter-list">
          <button
            v-for="s in quickStarters"
            :key="s.title"
            class="starter-item"
            @click="handleSend(s.prompt)"
          >
            <div class="si-title"><ThunderboltOutlined style="color: #58a6ff; margin-right: 6px" />{{ s.title }}</div>
            <div class="si-desc">{{ s.desc }}</div>
          </button>
        </div>
      </div>

      <div v-else class="msg-stream">
        <div v-for="(item, idx) in messagesList" :key="idx" class="msg-row" :class="item.role">
          <div class="msg-av" :class="item.role">
            <UserOutlined v-if="item.role === 'user'" />
            <RobotOutlined v-else />
          </div>
          <div class="msg-col">
            <div v-if="item.tools && item.tools.length" class="trace-pill-box">
              <button class="trace-btn" @click="expandedTools[idx] = !expandedTools[idx]">
                <span>{{ expandedTools[idx] ? '▾' : '▸' }}</span>
                <span>检索过程 · {{ item.tools.length }} 步</span>
              </button>
              <div v-if="expandedTools[idx]" class="trace-tags">
                <span v-for="(t, ti) in item.tools" :key="ti" class="t-chip">{{ t }}</span>
              </div>
            </div>

            <div v-if="item.role === 'user'" class="user-bubble">{{ item.content }}</div>
            <template v-else>
              <div v-if="item.content" class="ai-bubble md-body" v-html="renderMd(item.content)" />
              <div v-else class="ai-bubble thinking">正在检索平台数据并思考...</div>
            </template>

            <div v-if="item.citations && item.citations.length" class="citations">
              <button
                v-for="c in item.citations"
                :key="c.id"
                class="cite-btn"
                @click="() => { emit('update:open', false); router.push(c.url) }"
              >
                <LinkOutlined /> {{ c.label }}
              </button>
            </div>

            <div v-for="intent in item.intents || []" :key="intent.intent_id" class="intent-card">
              <div class="intent-title">
                <span>📝 待确认写操作：{{ intent.title }}</span>
                <a-tag
                  size="small"
                  :color="intent.status === 'executed' ? 'green' : intent.status === 'cancelled' ? 'default' : 'gold'"
                >
                  {{ intent.status === 'pending' ? '待确认' : intent.status === 'executed' ? '已落库' : '已取消' }}
                </a-tag>
              </div>
              <pre class="intent-diff">{{ JSON.stringify(intent.diff_preview, null, 2) }}</pre>
              <a-space v-if="intent.status === 'pending'" size="small">
                <a-button type="primary" size="small" @click="handleConfirmIntent(intent)">
                  <CheckOutlined /> 确认执行
                </a-button>
                <a-button danger size="small" @click="handleCancelIntent(intent)">
                  <CloseOutlined /> 取消
                </a-button>
              </a-space>
            </div>

            <div v-if="item.role === 'assistant' && item.content && !runningJobId" class="msg-foot">
              <button class="foot-act" @click="copyReply(item.content)"><CopyOutlined /> 复制</button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="chat-footer">
      <div class="composer-box">
        <a-textarea
          v-model:value="inputText"
          class="composer-input"
          :auto-size="{ minRows: 2, maxRows: 4 }"
          :bordered="false"
          placeholder="输入问题…（Enter 发送，Shift+Enter 换行）"
          @keydown="handleKeydown"
        />
        <div class="composer-bar">
          <span class="composer-hint">只读查询 · 写操作需人工确认</span>
          <a-space size="small">
            <a-button v-if="runningJobId" size="small" danger @click="handleCancelJob">
              <StopOutlined /> 停止
            </a-button>
            <a-button
              type="primary"
              size="small"
              :loading="!!runningJobId"
              :disabled="!inputText.trim()"
              @click="handleSend()"
            >
              <SendOutlined /> 发送
            </a-button>
          </a-space>
        </div>
      </div>
    </div>
  </a-drawer>
</template>

<style scoped>
.drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  gap: 8px;
}
.drawer-head-left {
  display: flex;
  align-items: center;
  gap: 10px;
}
.head-icon {
  width: 30px;
  height: 30px;
  border-radius: 8px;
  background: rgba(56, 139, 253, 0.16);
  border: 1px solid rgba(56, 139, 253, 0.35);
  color: #58a6ff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 15px;
}
.head-title {
  font-size: 14px;
  font-weight: 600;
  color: #fff;
  line-height: 1.25;
}
.head-ctx {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.45);
  font-weight: 400;
}
.chat-body {
  flex: 1;
  overflow-y: auto;
  padding: 16px;
}
.welcome-box {
  padding: 20px 6px;
  text-align: center;
}
.w-hero-icon {
  width: 44px;
  height: 44px;
  border-radius: 12px;
  background: rgba(56, 139, 253, 0.14);
  border: 1px solid rgba(56, 139, 253, 0.35);
  color: #58a6ff;
  font-size: 20px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  margin-bottom: 10px;
}
.w-title {
  font-size: 16px;
  font-weight: 600;
  color: #fff;
}
.w-sub {
  margin-top: 4px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.48);
}
.starter-list {
  margin-top: 18px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  text-align: left;
}
.starter-item {
  width: 100%;
  padding: 10px 12px;
  border-radius: 9px;
  background: #1a1c21;
  border: 1px solid #2a2d35;
  cursor: pointer;
  transition: border-color 0.15s, background 0.15s;
}
.starter-item:hover {
  background: #21242c;
  border-color: #388bfd;
}
.si-title {
  font-size: 13px;
  font-weight: 600;
  color: #fff;
}
.si-desc {
  margin-top: 3px;
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.48);
}
.msg-stream {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.msg-row {
  display: flex;
  gap: 9px;
  align-items: flex-start;
}
.msg-row.user {
  flex-direction: row-reverse;
}
.msg-av {
  width: 26px;
  height: 26px;
  border-radius: 7px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12.5px;
  flex-shrink: 0;
}
.msg-av.user {
  background: rgba(79, 209, 165, 0.16);
  color: #4fd1a5;
  border: 1px solid rgba(79, 209, 165, 0.35);
}
.msg-av.assistant {
  background: rgba(56, 139, 253, 0.16);
  color: #58a6ff;
  border: 1px solid rgba(56, 139, 253, 0.35);
}
.msg-col {
  max-width: 86%;
  min-width: 0;
}
.user-bubble {
  padding: 9px 12px;
  border-radius: 9px;
  background: #232730;
  border: 1px solid #30363d;
  color: rgba(255, 255, 255, 0.92);
  font-size: 13px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}
.ai-bubble {
  padding: 10px 13px;
  border-radius: 9px;
  background: #1a1c21;
  border: 1px solid #2a2c32;
  color: rgba(255, 255, 255, 0.9);
  font-size: 13px;
  line-height: 1.65;
  word-break: break-word;
}
.ai-bubble.thinking {
  color: rgba(255, 255, 255, 0.48);
  font-style: italic;
}
.md-body :deep(pre) {
  background: #0d1117;
  border: 1px solid #30363d;
  border-radius: 6px;
  padding: 8px 10px;
  overflow-x: auto;
  font-size: 12px;
}
.md-body :deep(code) {
  background: #262930;
  padding: 1px 4px;
  border-radius: 4px;
  font-size: 12px;
}
.md-body :deep(p) {
  margin-bottom: 6px;
}
.md-body :deep(p:last-child) {
  margin-bottom: 0;
}
.trace-pill-box {
  margin-bottom: 6px;
  background: #17191e;
  border: 1px solid #282a30;
  border-radius: 7px;
  overflow: hidden;
}
.trace-btn {
  width: 100%;
  display: flex;
  gap: 6px;
  align-items: center;
  border: none;
  background: transparent;
  padding: 5px 9px;
  color: rgba(255, 255, 255, 0.62);
  font-size: 11.5px;
  cursor: pointer;
}
.trace-tags {
  padding: 5px 9px 7px;
  border-top: 1px solid #24262c;
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.t-chip {
  font-size: 11px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  padding: 1px 7px;
  border-radius: 8px;
  background: #111317;
  border: 1px solid #2a2d35;
  color: #79c0ff;
}
.citations {
  margin-top: 6px;
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.cite-btn {
  border: 1px solid rgba(56, 139, 253, 0.38);
  background: rgba(56, 139, 253, 0.1);
  color: #79c0ff;
  font-size: 11.5px;
  padding: 2px 8px;
  border-radius: 10px;
  cursor: pointer;
}
.intent-card {
  margin-top: 8px;
  padding: 10px 12px;
  background: #241d10;
  border: 1px solid #d89614;
  border-radius: 8px;
}
.intent-title {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-weight: 600;
  font-size: 12.5px;
  margin-bottom: 6px;
}
.intent-diff {
  font-size: 11.5px;
  max-height: 120px;
  overflow: auto;
  background: #14120c;
  color: rgba(255, 255, 255, 0.85);
  border: 1px solid #303030;
  padding: 6px 8px;
  border-radius: 5px;
  margin: 0 0 8px;
}
.msg-foot {
  margin-top: 4px;
}
.foot-act {
  border: none;
  background: transparent;
  color: rgba(255, 255, 255, 0.42);
  font-size: 11px;
  cursor: pointer;
  padding: 2px 5px;
}
.foot-act:hover {
  color: #fff;
}
.chat-footer {
  padding: 10px 14px 12px;
  border-top: 1px solid #262930;
  background: #16181d;
}
.composer-box {
  background: #1d2027;
  border: 1px solid #30363d;
  border-radius: 9px;
  padding: 7px 10px;
}
.composer-box:focus-within {
  border-color: #388bfd;
}
.composer-input {
  background: transparent !important;
  color: rgba(255, 255, 255, 0.92) !important;
  padding: 2px !important;
  resize: none;
}
.composer-bar {
  margin-top: 5px;
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.composer-hint {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.4);
}
</style>
