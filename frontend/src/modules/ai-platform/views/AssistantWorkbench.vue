<script setup lang="ts">
/**
 * 智能助手全屏工作台（`/ai/assistant`）
 * - 个人/项目双作用域会话管理（支持搜索、重命名、删除、断线续传）
 * - Markdown 富文本渲染、折叠式工具检索轨迹、引用跳转、写意图草稿确认与项目长期记忆管理
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import { marked } from 'marked'
import {
  PlusOutlined,
  DeleteOutlined,
  EditOutlined,
  SendOutlined,
  StopOutlined,
  BookOutlined,
  CopyOutlined,
  EllipsisOutlined,
  SearchOutlined,
  RobotOutlined,
  UserOutlined,
  CheckOutlined,
  CloseOutlined,
  LinkOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons-vue'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'
import AiCodeReposPanel from '@/components/ai/AiCodeReposPanel.vue'

const router = useRouter()

const scopeType = ref<'personal' | 'project'>('personal')
const projects = ref<Array<{ id: string; name: string }>>([])
const selectedProjectId = ref<string | undefined>(undefined)
const conversations = ref<any[]>([])
const convSearch = ref('')
const activeConvId = ref<string | null>(null)
const messages = ref<any[]>([])
const memories = ref<any[]>([])
const inputText = ref('')
const runningJobId = ref<string | null>(null)
const abortCtrl = ref<AbortController | null>(null)
const msgScrollRef = ref<HTMLDivElement | null>(null)
const expandedTraces = ref<Record<number, boolean>>({})

const memoryModalOpen = ref(false)
const memoryForm = ref({ category: 'convention', title: '', content: '' })
const renameModalOpen = ref(false)
const renameTarget = ref<any | null>(null)
const renameTitle = ref('')
const activeDigest = ref<any | null>(null)
const digestModalOpen = ref(false)
const compactingDigest = ref(false)
const reposKbModalOpen = ref(false)

const starterPrompts = [
  {
    title: '缺陷态势汇总',
    desc: '统计近期未关闭高优缺陷与分布',
    prompt: '请帮我汇总当前有权限项目中未关闭的 P0/P1 高优缺陷数量及主要问题分类。',
  },
  {
    title: '测试计划通过率',
    desc: '查看最近测试执行通过情况与风险',
    prompt: '请查询近期测试计划的执行进度与通过率，并指出失败率较高的测试项。',
  },
  {
    title: '失败根因诊断',
    desc: '快速定位接口或自动化失败原因',
    prompt: '请帮我排查最近一次失败的接口测试执行记录，分析可能的根因与排查建议。',
  },
  {
    title: '起草今日测试日报',
    desc: '汇总当日执行、缺陷与明日计划',
    prompt: '请基于今日的测试执行与缺陷动态，帮我起草一份简洁清晰的测试日报。',
  },
]

const filteredConversations = computed(() => {
  const kw = convSearch.value.trim().toLowerCase()
  if (!kw) return conversations.value
  return conversations.value.filter((c) => String(c.title || '').toLowerCase().includes(kw))
})

const activeConv = computed(() => conversations.value.find((c) => c.id === activeConvId.value) || null)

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
    const el = msgScrollRef.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

async function copyText(text: string) {
  if (!text) return
  try {
    await navigator.clipboard.writeText(text)
    message.success('已复制回复内容')
  } catch {
    message.error('复制失败')
  }
}

async function loadInitial() {
  try {
    const projs: any = await aiPlatformApi.listAssistantProjects()
    projects.value = Array.isArray(projs) ? projs : []
  } catch {
    projects.value = []
  }
  await loadConversations()
}

async function loadConversations() {
  const params: any = { scope_type: scopeType.value }
  if (scopeType.value === 'project' && selectedProjectId.value) {
    params.scope_id = selectedProjectId.value
  }
  const rows: any = await aiPlatformApi.listConversations(params).catch(() => [])
  conversations.value = Array.isArray(rows) ? rows : []
  if (conversations.value.length > 0 && !activeConvId.value) {
    await selectConversation(conversations.value[0].id)
  }
  if (scopeType.value === 'project' && selectedProjectId.value) {
    const mems: any = await aiPlatformApi.listScopeMemories(selectedProjectId.value).catch(() => [])
    memories.value = Array.isArray(mems) ? mems : []
  } else {
    memories.value = []
  }
}

async function selectConversation(id: string) {
  abortCtrl.value?.abort()
  runningJobId.value = null
  activeConvId.value = id
  const detail: any = await aiPlatformApi.getConversationDetail(id)
  activeDigest.value = detail.digest || null
  const msgs = detail.messages || []
  const intents = detail.intents || []
  if (intents.length && msgs.length) {
    const lastAssistant = [...msgs].reverse().find((m: any) => m.role === 'assistant')
    if (lastAssistant) {
      lastAssistant.intents = intents.map((i: any) => ({ ...i, intent_id: i.id || i.intent_id }))
    }
  }
  messages.value = msgs
  scrollToBottom()

  if (detail.active_job_id) {
    runningJobId.value = detail.active_job_id
    const liveIdx = messages.value.push({ role: 'assistant', content: '', tool_traces: [], citations: [], intents: [] }) - 1
    const getLive = () => messages.value[liveIdx]
    abortCtrl.value = aiPlatformApi.streamAssistantJob(detail.active_job_id, 0, {
      onEvent: (env) => {
        const live = getLive()
        if (!live) return
        const d = env.data || {}
        if (env.type === 'tool_start') {
          live.tool_traces.push({ tool: d.tool, status: 'running' })
          scrollToBottom()
        } else if (env.type === 'tool_end') {
          const last = live.tool_traces[live.tool_traces.length - 1]
          if (last) last.status = 'done'
        } else if (env.type === 'answer_delta') {
          live.content += d.delta || ''
          scrollToBottom()
        } else if (env.type === 'intent_created') {
          live.intents.push(d)
          scrollToBottom()
        } else if (env.type === 'done') {
          if (!live.content && (d.answer || d.content)) live.content = String(d.answer || d.content)
          live.citations = d.citations || []
          runningJobId.value = null
          loadConversations()
        } else if (env.type === 'error') {
          live.content += `\n\n⚠️ ${d.message}`
          runningJobId.value = null
        }
      },
      onError: () => {
        runningJobId.value = null
      },
      onClose: () => {
        runningJobId.value = null
      },
    })
  }
}

async function createNewConversation() {
  if (scopeType.value === 'project' && !selectedProjectId.value) {
    message.warning('请先选择一个锚定项目')
    return
  }
  const conv: any = await aiPlatformApi.createConversation({
    scope_type: scopeType.value,
    scope_id: scopeType.value === 'project' ? selectedProjectId.value : null,
    title: scopeType.value === 'project' ? '项目智能助手会话' : '新对话',
    entry: 'web',
  })
  await loadConversations()
  await selectConversation(conv.id)
}

function openRenameConv(conv: any) {
  renameTarget.value = conv
  renameTitle.value = conv.title || ''
  renameModalOpen.value = true
}

async function submitRenameConv() {
  if (!renameTarget.value || !renameTitle.value.trim()) return
  await aiPlatformApi.renameConversation(renameTarget.value.id, { title: renameTitle.value.trim() })
  renameModalOpen.value = false
  message.success('对话已重命名')
  await loadConversations()
}

function confirmRemoveConv(conv: any) {
  Modal.confirm({
    title: '删除对话',
    content: `确定删除对话「${conv.title || '未命名对话'}」吗？`,
    okText: '删除',
    okType: 'danger',
    cancelText: '取消',
    onOk: async () => {
      await aiPlatformApi.deleteConversation(conv.id)
      if (activeConvId.value === conv.id) {
        activeConvId.value = null
        messages.value = []
      }
      await loadConversations()
      message.success('对话已删除')
    },
  })
}

async function handleSend(customPrompt?: string) {
  const text = (customPrompt ?? inputText.value).trim()
  if (!text || runningJobId.value) return
  if (scopeType.value === 'project' && !selectedProjectId.value) {
    message.warning('项目对话模式请先选择锚定项目')
    return
  }
  if (customPrompt === undefined) inputText.value = ''
  messages.value.push({ role: 'user', content: text })
  const liveIdx = messages.value.push({ role: 'assistant', content: '', tool_traces: [], citations: [], intents: [] }) - 1
  const getLive = () => messages.value[liveIdx]
  scrollToBottom()

  runningJobId.value = 'starting'
  abortCtrl.value?.abort()
  abortCtrl.value = aiPlatformApi.streamAssistantChat(
    {
      conversation_id: activeConvId.value,
      scope_type: scopeType.value,
      scope_id: scopeType.value === 'project' ? selectedProjectId.value : null,
      message: text,
      page_context: selectedProjectId.value ? { project_id: selectedProjectId.value } : {},
    },
    {
      onHeaders: (headers) => {
        const cid = headers.get('X-AI-Conversation-Id')
        const jid = headers.get('X-AI-Job-Id')
        if (cid) activeConvId.value = cid
        if (jid) runningJobId.value = jid
      },
      onEvent: (env) => {
        const live = getLive()
        if (!live) return
        if (env.job_id && runningJobId.value === 'starting') runningJobId.value = env.job_id
        const d = env.data || {}
        if (env.type === 'tool_start') {
          live.tool_traces.push({ tool: d.tool, status: 'running' })
          scrollToBottom()
        } else if (env.type === 'tool_end') {
          const last = live.tool_traces[live.tool_traces.length - 1]
          if (last) last.status = 'done'
        } else if (env.type === 'answer_delta') {
          live.content += d.delta || ''
          scrollToBottom()
        } else if (env.type === 'intent_created') {
          live.intents.push(d)
          scrollToBottom()
        } else if (env.type === 'done') {
          if (!live.content && (d.answer || d.content)) live.content = String(d.answer || d.content)
          live.citations = d.citations || []
          runningJobId.value = null
          loadConversations()
        } else if (env.type === 'error') {
          live.content += `\n\n⚠️ ${d.message}`
          runningJobId.value = null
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

function handleComposerKeydown(e: KeyboardEvent) {
  if (e.isComposing) return
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    handleSend()
  }
}

async function handleCancel() {
  if (!runningJobId.value) return
  try {
    if (runningJobId.value !== 'starting') {
      await aiPlatformApi.cancelAssistantJob(runningJobId.value)
    }
  } finally {
    abortCtrl.value?.abort()
    runningJobId.value = null
    message.info('已停止生成')
  }
}

async function confirmIntent(intent: any) {
  await aiPlatformApi.confirmIntent(intent.intent_id)
  intent.status = 'executed'
  message.success('写操作意图已确认执行')
}

async function cancelIntent(intent: any) {
  await aiPlatformApi.cancelIntent(intent.intent_id)
  intent.status = 'cancelled'
  message.info('已取消该写操作草稿')
}

async function saveMemory() {
  if (!selectedProjectId.value || !memoryForm.value.title || !memoryForm.value.content) {
    message.warning('请填写完整项目记忆内容')
    return
  }
  await aiPlatformApi.createScopeMemory({
    project_id: selectedProjectId.value,
    ...memoryForm.value,
  })
  memoryModalOpen.value = false
  memoryForm.value = { category: 'convention', title: '', content: '' }
  await loadConversations()
  message.success('已保存项目长期记忆')
}

async function deleteMemory(id: string) {
  await aiPlatformApi.deleteScopeMemory(id)
  message.success('已删除记忆条目')
  await loadConversations()
}

function memCatLabel(cat: string) {
  if (cat === 'convention') return '约定'
  if (cat === 'env') return '环境'
  if (cat === 'risk') return '风险'
  return cat
}

async function handleManualCompact() {
  if (!activeConvId.value || compactingDigest.value) return
  compactingDigest.value = true
  try {
    const res: any = await aiPlatformApi.compactConversationDigest(activeConvId.value)
    if (res?.digest) activeDigest.value = res.digest
    if (res?.compacted) {
      const memNote = res.proposed_memories > 0 ? `，并提炼出 ${res.proposed_memories} 条候选项目记忆（请前往草稿箱确认）` : ''
      message.success(`已完成早期对话滚动压缩${memNote}`)
    } else {
      message.info('当前未压缩消息较少，暂无需压缩')
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '触发压缩失败')
  } finally {
    compactingDigest.value = false
  }
}

onMounted(loadInitial)
onBeforeUnmount(() => {
  abortCtrl.value?.abort()
})
</script>

<template>
  <div class="assistant-shell">
    <!-- 左栏：作用域、会话列表与项目长期记忆 -->
    <div class="as-sidebar">
      <div class="as-sidebar-top">
        <span class="as-heading"><RobotOutlined style="color: #58a6ff; margin-right: 6px" />智能助手</span>
        <a-button type="primary" size="small" @click="createNewConversation">
          <PlusOutlined /> 新对话
        </a-button>
      </div>

      <a-segmented
        v-model:value="scopeType"
        size="small"
        block
        style="margin-top: 10px"
        :options="[
          { label: '个人对话', value: 'personal' },
          { label: '项目对话', value: 'project' },
        ]"
        @change="() => { activeConvId = null; messages = []; loadConversations() }"
      />

      <a-select
        v-if="scopeType === 'project'"
        v-model:value="selectedProjectId"
        size="small"
        show-search
        option-filter-prop="label"
        placeholder="选择锚定项目..."
        style="width: 100%; margin-top: 8px"
        @change="() => { activeConvId = null; messages = []; loadConversations() }"
      >
        <a-select-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name">
          {{ p.name }}
        </a-select-option>
      </a-select>

      <a-input
        v-model:value="convSearch"
        size="small"
        allow-clear
        placeholder="搜索历史对话..."
        style="margin-top: 8px"
      >
        <template #prefix><SearchOutlined style="color: rgba(255,255,255,0.35)" /></template>
      </a-input>

      <div class="conv-list">
        <div
          v-for="c in filteredConversations"
          :key="c.id"
          class="conv-card"
          :class="{ active: c.id === activeConvId }"
          @click="selectConversation(c.id)"
        >
          <span class="conv-title" :title="c.title">{{ c.title || '未命名对话' }}</span>
          <a-dropdown :trigger="['click']" placement="bottomRight">
            <button class="conv-more" @click.stop><EllipsisOutlined /></button>
            <template #overlay>
              <a-menu>
                <a-menu-item key="rename" @click="openRenameConv(c)"><EditOutlined /> 重命名</a-menu-item>
                <a-menu-item key="delete" danger @click="confirmRemoveConv(c)"><DeleteOutlined /> 删除</a-menu-item>
              </a-menu>
            </template>
          </a-dropdown>
        </div>
        <a-empty v-if="!filteredConversations.length" description="暂无对话记录" style="margin-top: 24px" />
      </div>

      <!-- 项目长期记忆区 -->
      <div v-if="scopeType === 'project' && selectedProjectId" class="memory-panel">
        <div class="mem-head">
          <span><BookOutlined style="color: #a371f7; margin-right: 4px" />项目记忆 ({{ memories.length }})</span>
          <button class="mem-add-btn" @click="memoryModalOpen = true">+ 新增</button>
        </div>
        <div v-if="!memories.length" class="mem-empty">记录测试环境、约定与高危注意事项</div>
        <div v-for="m in memories" :key="m.id" class="mem-row">
          <a-tag color="purple" size="small" style="margin: 0">{{ memCatLabel(m.category) }}</a-tag>
          <span class="mem-title" :title="m.content">{{ m.title }}</span>
          <button class="mem-del" title="删除" @click="deleteMemory(m.id)">×</button>
        </div>
      </div>
    </div>

    <!-- 右栏：对话主工作区 -->
    <div class="as-main">
      <div class="as-header">
        <div class="as-header-left">
          <strong>{{ activeConv?.title || '智能业务问答助手' }}</strong>
          <a-tag :color="scopeType === 'project' ? 'purple' : 'blue'" size="small">
            {{ scopeType === 'project' ? '项目作用域' : '个人作用域' }}
          </a-tag>
          <a-tag
            v-if="activeDigest && activeDigest.compacted_count > 0"
            color="cyan"
            style="cursor: pointer"
            @click="digestModalOpen = true"
          >
            已压缩 {{ activeDigest.compacted_count }} 条早期消息
          </a-tag>
          <a-button
            v-if="activeConvId && messages.length > 8"
            size="small"
            type="link"
            :loading="compactingDigest"
            @click="handleManualCompact"
          >
            立即压缩
          </a-button>
        </div>
        <a-space size="small">
          <a-button size="small" @click="reposKbModalOpen = true">
            <BookOutlined /> 代码仓 / 知识库
          </a-button>
          <span class="as-header-hint">只读检索平台数据 · 写操作进入草稿人工确认</span>
        </a-space>
      </div>

      <a-modal
        v-model:open="reposKbModalOpen"
        title="项目只读代码仓库与统一知识库检索"
        :footer="null"
        :width="920"
        destroy-on-close
      >
        <AiCodeReposPanel />
      </a-modal>

      <a-modal v-model:open="digestModalOpen" title="早期历史滚动摘要" :footer="null" :width="620">
        <div v-if="activeDigest" style="font-size: 13px; line-height: 1.7">
          <div style="color: #8b949e; margin-bottom: 10px">
            已压缩 {{ activeDigest.compacted_count || 0 }} 条早期消息（仅作为背景上下文注入，实时数据仍以工具查询为准）
          </div>
          <div class="md-body" v-html="renderMd(activeDigest.summary_md)" />
        </div>
      </a-modal>

      <!-- 消息流 -->
      <div ref="msgScrollRef" class="as-messages">
        <!-- 欢迎引导页 -->
        <div v-if="!messages.length" class="welcome-stage">
          <div class="welcome-icon"><RobotOutlined /></div>
          <div class="welcome-title">NovaDev 智能助手</div>
          <div class="welcome-sub">
            实时检索项目缺陷、测试计划、执行记录与接口资产，辅助根因诊断并起草业务工作项。
          </div>
          <div class="starter-grid">
            <button
              v-for="s in starterPrompts"
              :key="s.title"
              class="starter-card"
              @click="handleSend(s.prompt)"
            >
              <div class="st-title"><ThunderboltOutlined style="color: #58a6ff; margin-right: 6px" />{{ s.title }}</div>
              <div class="st-desc">{{ s.desc }}</div>
            </button>
          </div>
        </div>

        <!-- 对话消息列表 -->
        <div v-else class="msg-list">
          <div v-for="(m, idx) in messages" :key="idx" class="msg-row" :class="m.role">
            <div class="msg-avatar" :class="m.role">
              <UserOutlined v-if="m.role === 'user'" />
              <RobotOutlined v-else />
            </div>
            <div class="msg-body">
              <!-- 工具检索过程（可折叠） -->
              <div v-if="m.tool_traces && m.tool_traces.length" class="trace-box">
                <button class="trace-toggle" @click="expandedTraces[idx] = !expandedTraces[idx]">
                  <span>{{ expandedTraces[idx] ? '▾' : '▸' }}</span>
                  <span>检索过程 · {{ m.tool_traces.length }} 项数据查询</span>
                </button>
                <div v-if="expandedTraces[idx]" class="trace-list">
                  <span v-for="(t, ti) in m.tool_traces" :key="ti" class="trace-chip">
                    <span class="trace-dot" :class="t.status" />
                    {{ t.tool }}
                  </span>
                </div>
              </div>

              <!-- 文本/Markdown 内容 -->
              <div v-if="m.role === 'user'" class="user-text">{{ m.content }}</div>
              <template v-else>
                <div v-if="m.content" class="md-body" v-html="renderMd(m.content)" />
                <div v-else class="thinking-pulse">正在检索平台数据并组织回答...</div>
              </template>

              <!-- 引用来源 -->
              <div v-if="m.citations && m.citations.length" class="citations-row">
                <button
                  v-for="c in m.citations"
                  :key="c.id"
                  class="citation-chip"
                  @click="router.push(c.url)"
                >
                  <LinkOutlined /> {{ c.label }}
                </button>
              </div>

              <!-- 写意图草稿待确认卡片 -->
              <div v-for="intent in m.intents || []" :key="intent.intent_id" class="intent-card">
                <div class="intent-head">
                  <strong>📝 写操作草稿：{{ intent.title }}</strong>
                  <a-tag
                    size="small"
                    :color="intent.status === 'executed' ? 'green' : intent.status === 'cancelled' ? 'default' : 'gold'"
                  >
                    {{ intent.status === 'pending' ? '待确认' : intent.status === 'executed' ? '已落库' : '已取消' }}
                  </a-tag>
                </div>
                <pre class="intent-diff">{{ JSON.stringify(intent.diff_preview, null, 2) }}</pre>
                <a-space v-if="intent.status === 'pending'" size="small">
                  <a-button type="primary" size="small" @click="confirmIntent(intent)">
                    <CheckOutlined /> 确认落库执行
                  </a-button>
                  <a-button size="small" danger @click="cancelIntent(intent)">
                    <CloseOutlined /> 取消
                  </a-button>
                </a-space>
              </div>

              <!-- 助手回复操作栏 -->
              <div v-if="m.role === 'assistant' && m.content && !runningJobId" class="msg-actions">
                <button class="msg-act-btn" @click="copyText(m.content)"><CopyOutlined /> 复制</button>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 底部现代输入区 -->
      <div class="as-composer-wrap">
        <div class="as-composer-box">
          <a-textarea
            v-model:value="inputText"
            class="as-textarea"
            :auto-size="{ minRows: 2, maxRows: 5 }"
            :bordered="false"
            placeholder="询问项目缺陷态势、近期测试通过率、失败根因诊断或起草日报…（Enter 发送，Shift+Enter 换行）"
            @keydown="handleComposerKeydown"
          />
          <div class="as-composer-bar">
            <span class="as-composer-tip">
              {{ scopeType === 'project' ? '当前已锚定项目上下文与长期记忆' : '个人全局只读业务检索模式' }}
            </span>
            <a-space size="small">
              <a-button v-if="runningJobId" size="small" danger @click="handleCancel">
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
    </div>

    <!-- 新增项目记忆弹窗 -->
    <a-modal v-model:open="memoryModalOpen" title="新增项目长期记忆" ok-text="保存" cancel-text="取消" @ok="saveMemory">
      <a-form layout="vertical">
        <a-form-item label="分类">
          <a-select v-model:value="memoryForm.category">
            <a-select-option value="convention">业务约定</a-select-option>
            <a-select-option value="env">测试环境说明</a-select-option>
            <a-select-option value="risk">风险提示</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="标题"><a-input v-model:value="memoryForm.title" placeholder="简洁标题" /></a-form-item>
        <a-form-item label="详细内容">
          <a-textarea v-model:value="memoryForm.content" :rows="4" placeholder="该记忆会自动注入该项目的智能助手对话上下文" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 重命名对话弹窗 -->
    <a-modal v-model:open="renameModalOpen" title="重命名对话" ok-text="保存" cancel-text="取消" @ok="submitRenameConv">
      <a-input v-model:value="renameTitle" @press-enter="submitRenameConv" />
    </a-modal>
  </div>
</template>

<style scoped>
.assistant-shell {
  display: flex;
  height: calc(100vh - 104px);
  background: #141414;
  color: rgba(255, 255, 255, 0.88);
  border: 1px solid #2a2c32;
  border-radius: 10px;
  overflow: hidden;
}
.as-sidebar {
  width: 268px;
  background: #18191d;
  border-right: 1px solid #2a2c32;
  padding: 12px;
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
}
.as-sidebar-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.as-heading {
  font-size: 14px;
  font-weight: 600;
  color: #fff;
}
.conv-list {
  flex: 1;
  overflow-y: auto;
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.conv-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 8px 10px;
  border-radius: 7px;
  cursor: pointer;
  border: 1px solid transparent;
  transition: background 0.14s;
}
.conv-card:hover {
  background: #22242b;
}
.conv-card.active {
  background: rgba(56, 139, 253, 0.13);
  border-color: rgba(56, 139, 253, 0.38);
}
.conv-title {
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
}
.conv-more {
  border: none;
  background: transparent;
  color: rgba(255, 255, 255, 0.48);
  width: 22px;
  height: 22px;
  border-radius: 4px;
  cursor: pointer;
  opacity: 0.45;
  flex-shrink: 0;
}
.conv-card:hover .conv-more,
.conv-card.active .conv-more {
  opacity: 1;
}
.conv-more:hover {
  background: rgba(255, 255, 255, 0.1);
  color: #fff;
}
.memory-panel {
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px solid #26282e;
  max-height: 170px;
  overflow-y: auto;
}
.mem-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  font-weight: 600;
  margin-bottom: 6px;
}
.mem-add-btn {
  border: none;
  background: transparent;
  color: #58a6ff;
  font-size: 12px;
  cursor: pointer;
}
.mem-empty {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.4);
}
.mem-row {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px 0;
  font-size: 12px;
}
.mem-title {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: rgba(255, 255, 255, 0.78);
}
.mem-del {
  border: none;
  background: transparent;
  color: rgba(255, 255, 255, 0.4);
  cursor: pointer;
}
.mem-del:hover {
  color: #ff7875;
}
.as-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.as-header {
  padding: 12px 18px;
  border-bottom: 1px solid #26282e;
  display: flex;
  justify-content: space-between;
  align-items: center;
  background: #16171b;
}
.as-header-left {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
}
.as-header-hint {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.42);
}
.as-messages {
  flex: 1;
  overflow-y: auto;
  padding: 20px 24px;
}
.welcome-stage {
  max-width: 720px;
  margin: 48px auto 0;
  text-align: center;
}
.welcome-icon {
  width: 52px;
  height: 52px;
  border-radius: 14px;
  background: rgba(56, 139, 253, 0.14);
  border: 1px solid rgba(56, 139, 253, 0.35);
  color: #58a6ff;
  font-size: 24px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  margin-bottom: 14px;
}
.welcome-title {
  font-size: 20px;
  font-weight: 600;
  color: #fff;
}
.welcome-sub {
  margin-top: 6px;
  font-size: 13.5px;
  color: rgba(255, 255, 255, 0.55);
}
.starter-grid {
  margin-top: 26px;
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  text-align: left;
}
.starter-card {
  padding: 13px 14px;
  border-radius: 10px;
  background: #1a1c21;
  border: 1px solid #2a2d35;
  cursor: pointer;
  transition: border-color 0.15s, background 0.15s;
}
.starter-card:hover {
  background: #20232a;
  border-color: #388bfd;
}
.st-title {
  font-size: 13.5px;
  font-weight: 600;
  color: #fff;
}
.st-desc {
  margin-top: 4px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
}
.msg-list {
  max-width: 880px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 18px;
}
.msg-row {
  display: flex;
  gap: 12px;
  align-items: flex-start;
}
.msg-row.user {
  flex-direction: row-reverse;
}
.msg-avatar {
  width: 30px;
  height: 30px;
  border-radius: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 14px;
  flex-shrink: 0;
}
.msg-avatar.user {
  background: rgba(82, 196, 26, 0.16);
  color: #56d364;
  border: 1px solid rgba(82, 196, 26, 0.35);
}
.msg-avatar.assistant {
  background: rgba(56, 139, 253, 0.16);
  color: #58a6ff;
  border: 1px solid rgba(56, 139, 253, 0.35);
}
.msg-body {
  max-width: 82%;
  min-width: 0;
}
.user-text {
  background: #23272f;
  border: 1px solid #30363d;
  border-radius: 10px;
  padding: 10px 14px;
  font-size: 13.5px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}
.trace-box {
  margin-bottom: 8px;
  background: #181a1f;
  border: 1px solid #2a2c32;
  border-radius: 8px;
  overflow: hidden;
}
.trace-toggle {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  border: none;
  background: transparent;
  color: rgba(255, 255, 255, 0.65);
  font-size: 12px;
  cursor: pointer;
}
.trace-list {
  padding: 6px 10px 8px;
  border-top: 1px solid #24262c;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.trace-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  padding: 2px 8px;
  border-radius: 10px;
  background: #121418;
  border: 1px solid #2a2d35;
  color: #79c0ff;
}
.trace-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #56d364;
}
.trace-dot.running {
  background: #58a6ff;
}
.md-body {
  background: #1a1c21;
  border: 1px solid #2a2c32;
  border-radius: 10px;
  padding: 12px 16px;
  font-size: 13.5px;
  line-height: 1.7;
  color: rgba(255, 255, 255, 0.9);
  word-break: break-word;
}
.md-body :deep(pre) {
  background: #0d1117;
  border: 1px solid #30363d;
  border-radius: 6px;
  padding: 10px 12px;
  overflow-x: auto;
}
.md-body :deep(code) {
  background: #262930;
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 12.5px;
}
.md-body :deep(table) {
  width: 100%;
  border-collapse: collapse;
  margin: 8px 0;
  font-size: 12.5px;
}
.md-body :deep(th),
.md-body :deep(td) {
  border: 1px solid #30363d;
  padding: 6px 10px;
}
.thinking-pulse {
  padding: 10px 14px;
  border-radius: 10px;
  background: #1a1c21;
  border: 1px solid #2a2c32;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.5);
  font-style: italic;
}
.citations-row {
  margin-top: 8px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.citation-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 9px;
  border-radius: 12px;
  border: 1px solid rgba(56, 139, 253, 0.4);
  background: rgba(56, 139, 253, 0.1);
  color: #79c0ff;
  font-size: 12px;
  cursor: pointer;
}
.citation-chip:hover {
  background: rgba(56, 139, 253, 0.2);
}
.intent-card {
  margin-top: 10px;
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid #d89614;
  background: #241d10;
}
.intent-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
}
.intent-diff {
  margin: 0 0 10px;
  padding: 8px 10px;
  background: #14120c;
  border-radius: 6px;
  font-size: 12px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  white-space: pre-wrap;
  max-height: 180px;
  overflow-y: auto;
}
.msg-actions {
  margin-top: 5px;
  display: flex;
  gap: 8px;
}
.msg-act-btn {
  border: none;
  background: transparent;
  color: rgba(255, 255, 255, 0.42);
  font-size: 11.5px;
  cursor: pointer;
  padding: 2px 6px;
  border-radius: 4px;
}
.msg-act-btn:hover {
  background: rgba(255, 255, 255, 0.08);
  color: #fff;
}
.as-composer-wrap {
  padding: 10px 24px 14px;
  border-top: 1px solid #26282e;
  background: #141519;
}
.as-composer-box {
  max-width: 880px;
  margin: 0 auto;
  background: #1a1c21;
  border: 1px solid #30363d;
  border-radius: 10px;
  padding: 8px 12px;
  transition: border-color 0.2s;
}
.as-composer-box:focus-within {
  border-color: #388bfd;
}
.as-textarea {
  background: transparent !important;
  color: rgba(255, 255, 255, 0.92) !important;
  padding: 2px !important;
  resize: none;
}
.as-composer-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 6px;
}
.as-composer-tip {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.4);
}
</style>
