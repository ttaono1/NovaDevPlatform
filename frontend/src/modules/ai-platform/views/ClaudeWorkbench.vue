<script setup lang="ts">
/**
 * Claude 会话台全能会话工作台（完整三栏版）
 * - 左栏：会话列表、搜索、状态筛选、父子 Worktree 会话树
 * - 中栏：会话主画布、Stream-JSON 实时事件流、AskUserQuestion / 工具审批卡、底部指令输入
 * - 右栏 5-Tab 面板：概览 | 文件（可展开树形文件管理）| 队列 | 审批 | 设置（工具权限 / 平台工具 / 项目配置 / 四源会话配置）
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import { marked } from 'marked'
import {
  BranchesOutlined,
  CheckOutlined,
  ClearOutlined,
  CloseOutlined,
  DeleteOutlined,
  EllipsisOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  PaperClipOutlined,
  PlusOutlined,
  ReloadOutlined,
  SendOutlined,
  ShareAltOutlined,
  StopOutlined,
} from '@ant-design/icons-vue'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'
import HostFileTreePanel from '@/components/ai/HostFileTreePanel.vue'
import ClaudeDraftCard, { type ClaudeDraftSnapshot } from '@/components/ai/ClaudeDraftCard.vue'
import ClaudeAttentionBar from '@/components/claude/ClaudeAttentionBar.vue'
import ClaudeAgentTabRow, { type ClaudeSubagentTaskItem } from '@/components/claude/ClaudeAgentTabRow.vue'
import ClaudeParticipantStack from '@/components/claude/ClaudeParticipantStack.vue'

const route = useRoute()
const router = useRouter()

const servers = ref<any[]>([])
const sessions = ref<any[]>([])
const activeSessionId = ref<string | null>(null)
const sessionSearch = ref('')
const sessionFilter = ref<'all' | 'running' | 'idle'>('all')

const runs = ref<any[]>([])
const activeAgentTab = ref<string>('main')
const liveSubagentTasks = ref<ClaudeSubagentTaskItem[]>([])
const writableDirsDraft = ref<string[]>([])
const newWritableDir = ref('')
const savingWritableDirs = ref(false)
const queueItems = ref<any[]>([])
const approvals = ref<any[]>([])
const approvalHistory = ref<any[]>([])
const liveEvents = ref<any[]>([])
const streamConsoleRef = ref<HTMLDivElement | null>(null)
type WorkLogItem =
  | { kind: 'thinking'; id: string; text: string }
  | { kind: 'tool'; id: string; name: string; input: any; output?: string; is_error?: boolean }

const expandedWorkLogs = ref<Record<string, boolean>>({})
const expandedLogItems = ref<Record<string, boolean>>({})
const liveTurn = ref<{
  prompt: string
  ts: string
  assistantText: string
  steps: WorkLogItem[]
  steers: Array<{ prompt: string; ts?: number }>
  error: string
} | null>(null)
const promptText = ref('')
const composerTextareaRef = ref<any>(null)
const composerDragOver = ref(false)
const enqueueText = ref('')
const activeRunId = ref<string | null>(null)
const sseCtrl = ref<AbortController | null>(null)
const pendingAttachments = ref<Array<{ path: string; name: string; size: number; content_type: string }>>([])
const uploadingAttachment = ref(false)
const attachmentInputRef = ref<HTMLInputElement | null>(null)
const MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
let activeSyncTimer: ReturnType<typeof setInterval> | null = null

function stopActiveSyncTimer() {
  if (activeSyncTimer) {
    clearInterval(activeSyncTimer)
    activeSyncTimer = null
  }
}

function startActiveSyncTimer(sessionId: string) {
  stopActiveSyncTimer()
  activeSyncTimer = setInterval(() => {
    if (!activeRunId.value || activeSessionId.value !== sessionId) {
      stopActiveSyncTimer()
      return
    }
    loadSessionDetails(sessionId, !sseCtrl.value)
  }, 2500)
}

// 右侧 5-Tab 面板
const rightPanelOpen = ref(true)
const rightTab = ref<'overview' | 'files' | 'queue' | 'approvals' | 'settings'>('overview')

// AskUserQuestion 作答输入缓存
const askAnswers = ref<Record<string, Record<string, string>>>({})

// 平台工具全局默认暴露模式（main vs agent）
const carrierMode = ref<'main' | 'agent'>('main')
const savingSettings = ref(false)
const savingConfigBundle = ref(false)
const reloadingSessionCli = ref(false)
const settingsCollapseKeys = ref<string[]>(['skills'])

// 会话设置表单（内嵌在右侧「设置」Tab）
const settingsForm = ref({
  title: '',
  permission_mode: 'manual',
  model: '',
  subagent_view: 'text',
  project_config_mode: 'off',
  mcp_carrier_mode: 'inherit' as 'inherit' | 'main' | 'agent',
  custom_instructions: '',
  child_default_config: {
    permission_mode: '',
    mcp_carrier_mode: 'inherit',
    project_config_mode: '',
  } as Record<string, any>,
})

// 四源配置（Skill / Agent / Command）
const configLoading = ref(false)
const configCatalog = ref<any[]>([])
const strippedWarnings = ref<string[]>([])
const projectLoadFailures = ref<string[]>([])
const projectSubdirClaudeMd = ref(0)
const selectedConfigKeys = ref<string[]>([])
const configDirty = ref(false)

// 完整策略弹窗
const policyModalOpen = ref(false)
const userPolicies = ref<any[]>([])

// 新建会话弹窗
const createModalOpen = ref(false)
const createForm = ref({
  server_id: '',
  title: '工程研发会话',
  work_dir: '',
  repo_url: '',
  permission_mode: 'manual',
  project_config_mode: 'off',
  subagent_view: 'text',
})

// Worktree 弹窗
const worktreeModalOpen = ref(false)
const worktreeTargetSessionId = ref<string | null>(null)
const worktreeForm = ref({ slug: '', title: '' })

// 重命名弹窗
const renameModalOpen = ref(false)
const renameTargetSession = ref<any | null>(null)
const renameTitle = ref('')

// 中断加载状态
const interrupting = ref(false)

// 分享弹窗
const shareModalOpen = ref(false)
const shares = ref<any[]>([])
const shareForm = ref({ shared_with_user_id: '', permission: 'view' as 'view' | 'operate' })

const activeSession = computed(() => sessions.value.find((s) => s.id === activeSessionId.value) || null)
const activeServer = computed(
  () => servers.value.find((s) => s.server_id === activeSession.value?.server_id) || null
)
const childSessions = computed(() =>
  sessions.value.filter((s) => s.parent_session_id && s.parent_session_id === activeSessionId.value)
)

const filteredSessions = computed(() => {
  const kw = sessionSearch.value.trim().toLowerCase()
  return sessions.value.filter((s) => {
    const busy = s.status === 'running' || s.status === 'waiting_approval'
    if (sessionFilter.value === 'running' && !busy) return false
    if (sessionFilter.value === 'idle' && busy) return false
    if (kw && !(s.title || '').toLowerCase().includes(kw) && !(s.work_dir || '').toLowerCase().includes(kw)) {
      return false
    }
    return true
  })
})

const groupedConfigCatalog = computed(() => {
  const groups: Record<string, any[]> = {
    skills: [],
    agents: [],
    commands: [],
  }
  for (const item of configCatalog.value) {
    const cat = item.category || 'skills'
    if (!groups[cat]) groups[cat] = []
    groups[cat].push(item)
  }
  return groups
})

const effectiveCarrierMode = computed<'main' | 'agent'>(() => {
  const m = settingsForm.value.mcp_carrier_mode
  if (m === 'main' || m === 'agent') return m
  return carrierMode.value
})

const configSelectedCountByCat = computed(() => {
  const counts: Record<string, number> = { skills: 0, agents: 0, commands: 0 }
  for (const item of configCatalog.value) {
    if (selectedConfigKeys.value.includes(item._key)) {
      const cat = item.category || 'skills'
      counts[cat] = (counts[cat] || 0) + 1
    }
  }
  return counts
})

const projectLoadedStats = computed(() => {
  const projItems = configCatalog.value.filter((i) => i.source === 'project')
  return {
    skills: projItems.filter((i) => i.category === 'skills').length,
    agents: projItems.filter((i) => i.category === 'agents').length,
    commands: projItems.filter((i) => i.category === 'commands').length,
  }
})

const pendingQueueItems = computed(() => queueItems.value.filter((q) => q.status === 'queued'))
const historyQueueItems = computed(() =>
  queueItems.value.filter((q) => q.status !== 'queued').slice().reverse()
)
const queuedActiveCount = computed(() => pendingQueueItems.value.length)

function queueStatusLabel(st?: string): string {
  if (st === 'queued') return '排队中'
  if (st === 'running') return '执行中'
  if (st === 'dispatched') return '已派发'
  if (st === 'done') return '已完成'
  if (st === 'cancelled') return '已取消'
  return st || '未知'
}
const isSessionBusy = computed(
  () =>
    Boolean(
      activeRunId.value ||
        activeSession.value?.status === 'running' ||
        activeSession.value?.status === 'waiting_approval' ||
        approvals.value.length
    )
)
const canSteerNow = computed(
  () => Boolean((activeRunId.value || activeSession.value?.status === 'running') && !approvals.value.length)
)
const sessionTotalTokens = computed(() =>
  runs.value.reduce((acc, r) => acc + Number(r?.stats?.input_tokens || r?.input_tokens || 0) + Number(r?.stats?.output_tokens || r?.output_tokens || 0), 0)
)
const sessionUsageStats = computed(() => {
  let totalInput = 0
  let totalOutput = 0
  let cacheRead = 0
  let cacheCreate = 0
  let totalCost = 0
  let completedCount = 0
  let failedCount = 0
  let cancelledCount = 0
  let runningCount = 0
  let ctxTokens = 0
  let ctxWindow = 1_000_000
  let ctxPct = 0

  for (const r of runs.value) {
    const st = r?.stats || {}
    totalInput += Number(st.input_tokens ?? r?.input_tokens ?? 0)
    totalOutput += Number(st.output_tokens ?? r?.output_tokens ?? 0)
    cacheRead += Number(st.cache_read_tokens ?? 0)
    cacheCreate += Number(st.cache_creation_tokens ?? 0)
    totalCost += Number(st.cost_usd ?? r?.cost_usd ?? 0)
    if (r.status === 'completed') completedCount++
    else if (r.status === 'failed') failedCount++
    else if (r.status === 'cancelled') cancelledCount++
    else if (r.status === 'running') runningCount++
    if (!ctxTokens && Number(st.context_tokens || 0) > 0) {
      ctxTokens = Number(st.context_tokens)
      ctxWindow = Number(st.context_window || 1_000_000)
      ctxPct = Number(st.context_pct || 0)
    }
  }
  const totalTokens = totalInput + totalOutput
  const runCount = runs.value.length
  const avgPerRun = runCount > 0 ? Math.round(totalTokens / runCount) : 0
  return {
    totalInput,
    totalOutput,
    totalTokens,
    cacheRead,
    cacheCreate,
    totalCost,
    runCount,
    completedCount,
    failedCount,
    cancelledCount,
    runningCount,
    avgPerRun,
    ctxTokens,
    ctxWindow,
    ctxPct,
  }
})
const latestRun = computed(() => runs.value[0] || null)

async function refreshAll() {
  const [srvs, sessList, carrier]: any = await Promise.all([
    aiPlatformApi.listMyServers(),
    aiPlatformApi.listClaudeSessions(true),
    aiPlatformApi.getCarrierMode().catch(() => ({ mode: 'main' })),
  ])
  servers.value = Array.isArray(srvs) ? srvs : []
  sessions.value = Array.isArray(sessList) ? sessList : []
  carrierMode.value = carrier?.mode === 'agent' ? 'agent' : 'main'

  const querySrvId = typeof route.query.server_id === 'string' ? route.query.server_id : ''
  const matchedQuerySrv = querySrvId ? servers.value.find((s) => s.server_id === querySrvId) : null
  if (matchedQuerySrv) {
    createForm.value.server_id = matchedQuerySrv.server_id
    createForm.value.work_dir = matchedQuerySrv.default_work_dir || matchedQuerySrv.home_dir || ''
    createModalOpen.value = true
  } else if (!createForm.value.server_id && servers.value.length > 0) {
    createForm.value.server_id = servers.value[0].server_id
    createForm.value.work_dir = servers.value[0].default_work_dir || servers.value[0].home_dir || ''
  }
  const querySessId = typeof route.query.sessionId === 'string' ? route.query.sessionId : ''
  const matchedQuerySess = querySessId ? sessions.value.find((s) => String(s.id) === querySessId) : null
  if (matchedQuerySess && activeSessionId.value !== matchedQuerySess.id) {
    await selectSession(matchedQuerySess.id)
  } else if (!activeSessionId.value && sessions.value.length > 0) {
    await selectSession(sessions.value[0].id)
  } else if (activeSessionId.value) {
    syncSettingsFormFromSession()
    await loadSessionDetails(activeSessionId.value)
  }
}

function syncSettingsFormFromSession() {
  if (!activeSession.value) return
  const childCfg = activeSession.value.child_default_config || {}
  settingsForm.value = {
    title: activeSession.value.title || '',
    permission_mode: activeSession.value.permission_mode || 'manual',
    model: activeSession.value.model || '',
    subagent_view: activeSession.value.subagent_view || 'text',
    project_config_mode: activeSession.value.project_config_mode || 'off',
    mcp_carrier_mode: (activeSession.value.mcp_carrier_mode || 'inherit') as 'inherit' | 'main' | 'agent',
    custom_instructions: activeSession.value.custom_instructions || '',
    child_default_config: {
      permission_mode: childCfg.permission_mode || '',
      mcp_carrier_mode: childCfg.mcp_carrier_mode || 'inherit',
      project_config_mode: childCfg.project_config_mode || '',
    },
  }
}

async function selectSession(id: string) {
  sseCtrl.value?.abort()
  sseCtrl.value = null
  stopActiveSyncTimer()
  activeRunId.value = null
  liveTurn.value = null
  activeSessionId.value = id
  liveEvents.value = []
  syncSettingsFormFromSession()
  await loadSessionDetails(id, true)
  await loadConfigCatalog(id)
}

function attachRunStream(sessionId: string, runId: string, prompt: string) {
  sseCtrl.value?.abort()
  activeRunId.value = runId
  liveTurn.value = {
    prompt,
    ts: new Date().toLocaleTimeString(),
    assistantText: '',
    steps: [],
    steers: [],
    error: '',
  }
  startActiveSyncTimer(sessionId)
  scrollToBottom()
  sseCtrl.value = aiPlatformApi.streamClaudeRun(runId, 0, {
    onEvent: (ev) => {
      if (activeSessionId.value !== sessionId) return
      const etype = ev?.event_type || ev?.type
      applyClaudeStreamEvent(ev)
      if (etype === 'control_request') {
        loadSessionDetails(sessionId, false)
      }
      if (etype === 'result' || etype === 'process_exit') {
        activeRunId.value = null
        sseCtrl.value = null
        stopActiveSyncTimer()
        loadSessionDetails(sessionId, false).then(() => {
          liveTurn.value = null
          scrollToBottom()
        })
      }
    },
    onError: () => {
      sseCtrl.value = null
      loadSessionDetails(sessionId, false)
    },
    onClose: () => {
      sseCtrl.value = null
      if (activeSessionId.value === sessionId) {
        loadSessionDetails(sessionId, false).then(() => {
          const stillRunning = runs.value.find((r) => r.id === runId && r.status === 'running')
          if (!stillRunning) {
            activeRunId.value = null
            liveTurn.value = null
            stopActiveSyncTimer()
            scrollToBottom()
          }
        })
      }
    },
  })
}

async function loadSessionDetails(sessionId: string, autoAttach = true) {
  const [runRows, queueRows, pendingApprs, allApprs, shareRows]: any = await Promise.all([
    aiPlatformApi.listClaudeRuns(sessionId).catch(() => []),
    aiPlatformApi.listClaudeQueue(sessionId).catch(() => []),
    aiPlatformApi.listClaudeApprovals({ session_id: sessionId, status: 'pending' }).catch(() => []),
    aiPlatformApi.listClaudeApprovals({ session_id: sessionId, status: 'all' }).catch(() => []),
    aiPlatformApi.listClaudeShares(sessionId).catch(() => []),
  ])
  if (activeSessionId.value !== sessionId) return
  runs.value = Array.isArray(runRows) ? runRows : []
  queueItems.value = Array.isArray(queueRows) ? queueRows : []
  approvals.value = Array.isArray(pendingApprs) ? pendingApprs : []
  approvalHistory.value = Array.isArray(allApprs) ? allApprs : []
  shares.value = Array.isArray(shareRows) ? shareRows : []
  for (const a of approvals.value) {
    if (a.tool_name === 'AskUserQuestion' && !askAnswers.value[a.id]) {
      askAnswers.value[a.id] = {}
    }
  }
  const runningRun = runs.value.find((r) => r.status === 'running')
  if (runningRun) {
    if (autoAttach && (activeRunId.value !== runningRun.id || !sseCtrl.value)) {
      attachRunStream(sessionId, runningRun.id, runningRun.prompt || '')
    }
  } else if (activeRunId.value) {
    activeRunId.value = null
    liveTurn.value = null
    sseCtrl.value?.abort()
    sseCtrl.value = null
    stopActiveSyncTimer()
    scrollToBottom()
  }
}

async function loadConfigCatalog(sessionId: string) {
  configLoading.value = true
  try {
    const res: any = await aiPlatformApi.getClaudeConfigCatalog(sessionId).catch(() => ({}))
    const remoteItems = (res?.remote?.items || []).map((i: any) => ({
      ...i,
      _key: `${i.source}:${i.category}:${i.name}`,
    }))
    const platformSkillItems = (Array.isArray(res?.platform_skills) ? res.platform_skills : []).map((s: any) => ({
      source: 'platform',
      category: 'skills',
      name: s.code,
      desc: s.name || s.description || '',
      _key: `platform:skills:${s.code}`,
    }))
    const platformAgentItems = (Array.isArray(res?.platform_agents) ? res.platform_agents : []).map((a: any) => ({
      source: 'platform',
      category: 'agents',
      name: a.code,
      desc: `${a.name || a.code}${a.route_alias ? ` · 模型 ${a.route_alias}` : ''}`,
      _key: `platform:agents:${a.code}`,
    }))
    const platformItems = [...platformSkillItems, ...platformAgentItems]
    configCatalog.value = [...platformItems, ...remoteItems]
    strippedWarnings.value = res?.remote?.stripped_project_warnings || []
    projectLoadFailures.value = res?.remote?.load_failures || []
    projectSubdirClaudeMd.value = Number(res?.remote?.subdir_claude_md_count || 0)

    const saved = Array.isArray(res?.selected) ? res.selected : []
    if (saved.length > 0) {
      const savedMap = new Map(saved.map((x: any) => [`${x.source}:${x.category}:${x.name}`, Boolean(x.enabled)]))
      const nextKeys: string[] = []
      for (const item of configCatalog.value) {
        if (savedMap.has(item._key)) {
          if (savedMap.get(item._key)) nextKeys.push(item._key)
        } else if (item.source === 'platform') {
          // 新增平台条目默认启用
          nextKeys.push(item._key)
        }
      }
      selectedConfigKeys.value = nextKeys
    } else {
      selectedConfigKeys.value = platformItems.map((x: any) => x._key)
    }
    configDirty.value = false
  } finally {
    configLoading.value = false
  }
}

async function handleCreateSession() {
  if (!createForm.value.server_id) {
    message.warning('请先选择已开通的执行服务器')
    return
  }
  const s: any = await aiPlatformApi.createClaudeSession(createForm.value)
  createModalOpen.value = false
  message.success('Claude 会话创建成功')
  await refreshAll()
  await selectSession(s.id)
}

async function saveSessionSettings(patch?: Partial<typeof settingsForm.value>) {
  if (!activeSessionId.value) return
  if (patch) Object.assign(settingsForm.value, patch)
  savingSettings.value = true
  try {
    await aiPlatformApi.updateClaudeSession(activeSessionId.value, settingsForm.value)
    message.success('会话设置已保存')
    await refreshAll()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存设置失败')
  } finally {
    savingSettings.value = false
  }
}

async function handleSessionCarrierModeChange(mode: 'inherit' | 'main' | 'agent') {
  settingsForm.value.mcp_carrier_mode = mode
  await saveSessionSettings({ mcp_carrier_mode: mode })
}

function toggleConfigKey(key: string, checked: boolean) {
  if (checked) {
    if (!selectedConfigKeys.value.includes(key)) selectedConfigKeys.value.push(key)
  } else {
    selectedConfigKeys.value = selectedConfigKeys.value.filter((k) => k !== key)
  }
  configDirty.value = true
}

function selectAllInCategory(cat: string, checked: boolean) {
  const keys = (groupedConfigCatalog.value[cat] || []).map((i: any) => i._key)
  if (checked) {
    selectedConfigKeys.value = Array.from(new Set([...selectedConfigKeys.value, ...keys]))
  } else {
    const drop = new Set(keys)
    selectedConfigKeys.value = selectedConfigKeys.value.filter((k) => !drop.has(k))
  }
  configDirty.value = true
}

async function saveSessionConfigBundle(reloadCli = false) {
  if (!activeSessionId.value) return
  if (reloadCli) reloadingSessionCli.value = true
  else savingConfigBundle.value = true
  try {
    const payload = configCatalog.value.map((item) => ({
      source: item.source,
      category: item.category,
      name: item.name,
      enabled: selectedConfigKeys.value.includes(item._key),
    }))
    await Promise.all([
      aiPlatformApi.syncClaudeConfigItems(activeSessionId.value, payload),
      aiPlatformApi.updateClaudeSession(activeSessionId.value, settingsForm.value),
    ])
    configDirty.value = false
    if (reloadCli) {
      await aiPlatformApi.restartClaudeSession(activeSessionId.value)
      message.success('配置已保存并重新加载 CLI 进程生效')
    } else {
      message.success('会话配置已保存，下一轮对话生效（如需立即生效请点「重新加载生效」）')
    }
    await refreshAll()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || (reloadCli ? '重新加载失败' : '保存会话配置失败'))
  } finally {
    savingConfigBundle.value = false
    reloadingSessionCli.value = false
  }
}

async function openPolicyModal() {
  policyModalOpen.value = true
  try {
    const res: any = await aiPlatformApi.listUserPolicies()
    userPolicies.value = Array.isArray(res?.policies) ? res.policies : Array.isArray(res) ? res : []
  } catch {
    try {
      const me: any = await aiPlatformApi.getMyUserPolicy()
      userPolicies.value = me?.policy ? [me.policy] : me ? [me] : []
    } catch {
      userPolicies.value = []
    }
  }
}

const orderedRuns = computed(() => [...runs.value].reverse())

function renderMd(text: string): string {
  if (!text) return ''
  try {
    return marked.parse(text, { breaks: true, async: false }) as string
  } catch {
    return text
  }
}

function formatToolInputSummary(inp: any): string {
  if (!inp) return ''
  if (typeof inp === 'string') return inp.length > 100 ? inp.slice(0, 100) + '...' : inp
  if (typeof inp !== 'object') return String(inp)
  const key = inp.command || inp.file_path || inp.path || inp.pattern || inp.query || inp.prompt || inp.url
  if (typeof key === 'string') return key.length > 100 ? key.slice(0, 100) + '...' : key
  const s = JSON.stringify(inp)
  return s === '{}' ? '{}' : s.length > 120 ? s.slice(0, 120) + '...' : s
}

function getWorkLogItems(run: any): WorkLogItem[] {
  if (run?.status === 'running' && liveTurn.value && activeRunId.value === run.id) {
    return liveTurn.value.steps
  }
  return Array.isArray(run?.work_log) ? run.work_log : []
}

function getRunDraftCards(run: any): ClaudeDraftSnapshot[] {
  const items = getWorkLogItems(run)
  const seen = new Set<string>()
  const cards: ClaudeDraftSnapshot[] = []
  for (const item of items) {
    if (item.kind !== 'tool' || item.is_error || !item.output) continue
    const raw = String(item.output).trim()
    if (!raw.startsWith('{') || !raw.includes('intent_id')) continue
    let parsed: any = null
    try {
      parsed = JSON.parse(raw)
    } catch {
      continue
    }
    const data = parsed?.data && typeof parsed.data === 'object' ? parsed.data : parsed
    const intentId = typeof data?.intent_id === 'string' ? data.intent_id.trim() : ''
    const intentType = typeof data?.intent_type === 'string' ? data.intent_type.trim() : ''
    if (!intentId || !intentType || seen.has(intentId)) continue
    seen.add(intentId)
    cards.push({
      intent_id: intentId,
      intent_type: intentType,
      title: String(data.title || ''),
      diff_preview: data.diff_preview && typeof data.diff_preview === 'object' ? data.diff_preview : {},
      status: typeof data.status === 'string' ? data.status : 'pending',
      draft_url: typeof data.draft_url === 'string' ? data.draft_url : undefined,
      message: typeof data.message === 'string' ? data.message : undefined,
    })
  }
  return cards
}

function workLogSummary(items: WorkLogItem[]): string {
  const toolCount = items.filter((i) => i.kind === 'tool').length
  const thinkingCount = items.filter((i) => i.kind === 'thinking').length
  const parts: string[] = ['工作记录']
  if (toolCount > 0) parts.push(`${toolCount} 个操作`)
  if (thinkingCount > 0) parts.push(`${thinkingCount} 条思考`)
  return parts.join(' · ')
}

function formatJsonPretty(val: any): string {
  if (typeof val === 'string') return val
  try {
    return JSON.stringify(val ?? {}, null, 2)
  } catch {
    return String(val ?? '')
  }
}

function extractLiveToolResultText(content: any): string {
  if (typeof content === 'string') return content.slice(0, 4000)
  if (Array.isArray(content)) {
    return content
      .map((x: any) => (typeof x === 'string' ? x : x?.text || ''))
      .filter(Boolean)
      .join('\n')
      .slice(0, 4000)
  }
  return content == null ? '' : String(content).slice(0, 4000)
}

function scrollToBottom() {
  nextTick(() => {
    const el = streamConsoleRef.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

function applyClaudeStreamEvent(ev: any) {
  if (!liveTurn.value) return
  const etype = ev?.event_type || ev?.type
  const raw = ev?.raw && typeof ev.raw === 'object' ? ev.raw : ev

  // 追踪 system 后台任务生命周期事件（task_started / task_progress / task_notification）
  if (etype === 'system') {
    const sub = String(raw?.subtype || '')
    if (sub === 'task_started' || sub === 'task_progress' || sub === 'task_notification') {
      const tid = String(raw?.task_id || raw?.tool_use_id || '')
      if (tid) {
        const existing = liveSubagentTasks.value.find((t) => t.id === tid)
        const nextStatus = raw?.status ? String(raw.status) : sub === 'task_started' ? 'running' : 'completed'
        if (existing) {
          existing.status = nextStatus
          if (raw?.description || raw?.summary) existing.description = String(raw.description || raw.summary)
          if (raw?.exit_code !== undefined) existing.exit_code = raw.exit_code
          if (raw?.output) existing.output = String(raw.output).slice(0, 4000)
        } else {
          liveSubagentTasks.value.push({
            id: tid,
            task_kind: String(raw?.task_type || raw?.kind || 'shell'),
            name: String(raw?.name || raw?.task_type || 'Bash'),
            description: String(raw?.description || raw?.summary || ''),
            status: nextStatus,
            exit_code: raw?.exit_code ?? null,
            output: raw?.output ? String(raw.output).slice(0, 4000) : '',
            steps: [],
          })
        }
      }
    }
    return
  }

  // 忽略内部协议帧（握手/系统初始化/命令列表等）
  if (etype === 'run_started' || etype === 'control_response' || etype === 'rate_limit_event' || etype === 'heartbeat') {
    return
  }

  if (etype === 'stream_event') {
    const inner = raw?.event || raw
    if (inner?.type === 'content_block_delta') {
      const d = inner.delta || {}
      if (d.type === 'text_delta' && d.text) {
        liveTurn.value.assistantText += d.text
        scrollToBottom()
      } else if (d.type === 'thinking_delta' && d.thinking) {
        const last = liveTurn.value.steps[liveTurn.value.steps.length - 1]
        if (last && last.kind === 'thinking') {
          last.text += d.thinking
        } else {
          liveTurn.value.steps.push({
            kind: 'thinking',
            id: `live-th-${liveTurn.value.steps.length}`,
            text: d.thinking,
          })
        }
      }
    }
    return
  }

  if (etype === 'assistant') {
    const content = raw?.message?.content
    if (Array.isArray(content)) {
      const textParts: string[] = []
      for (const b of content) {
        if (b?.type === 'text' && b.text) {
          textParts.push(b.text)
        } else if (b?.type === 'tool_use') {
          const id = b.id || `live-tu-${liveTurn.value.steps.length}`
          if (!liveTurn.value.steps.some((s) => s.kind === 'tool' && s.id === id)) {
            const tname = b.name || 'tool'
            const tinput = b.input ?? {}
            liveTurn.value.steps.push({
              kind: 'tool',
              id,
              name: tname,
              input: tinput,
              output: '',
              is_error: false,
            })
            if (tname === 'Task' || tname === 'Agent') {
              if (!liveSubagentTasks.value.some((t) => t.id === id)) {
                liveSubagentTasks.value.push({
                  id,
                  task_kind: 'subagent',
                  name: String(tinput?.subagent_type || tinput?.name || '子 Agent'),
                  description: String(tinput?.description || tinput?.prompt || '').slice(0, 160),
                  status: 'running',
                  steps: [],
                })
              }
            } else if (tname === 'Bash' && tinput?.run_in_background) {
              if (!liveSubagentTasks.value.some((t) => t.id === id)) {
                liveSubagentTasks.value.push({
                  id,
                  task_kind: 'shell',
                  name: 'Bash',
                  description: String(tinput?.description || tinput?.command || '').slice(0, 160),
                  status: 'running',
                  steps: [],
                })
              }
            }
          }
        } else if (b?.type === 'thinking' && b.thinking) {
          const text = String(b.thinking).trim()
          if (text && !liveTurn.value.steps.some((s) => s.kind === 'thinking' && s.text.trim() === text)) {
            liveTurn.value.steps.push({
              kind: 'thinking',
              id: `live-th-${liveTurn.value.steps.length}`,
              text,
            })
          }
        }
      }
      if (textParts.length) {
        const joined = textParts.join('\n')
        if (joined.length >= liveTurn.value.assistantText.length || !liveTurn.value.assistantText) {
          liveTurn.value.assistantText = joined
        }
      }
      scrollToBottom()
    }
    return
  }

  if (etype === 'steer') {
    const p = String(raw?.prompt || '').trim()
    const seq = ev?.seq
    const ts = raw?.ts
    if (
      p &&
      !liveTurn.value.steers.some(
        (s: any) =>
          (seq && s.seq === seq) ||
          (s.prompt === p && s.ts && ts && Math.abs(Number(s.ts) - Number(ts)) < 5000)
      )
    ) {
      liveTurn.value.steers.push({ prompt: p, ts, ...(seq ? { seq } : {}) } as any)
      scrollToBottom()
    }
    return
  }

  if (etype === 'user') {
    const content = raw?.message?.content
    if (Array.isArray(content)) {
      for (const b of content) {
        if (b?.type === 'tool_result' && b.tool_use_id) {
          const found = liveTurn.value.steps.find((s) => s.kind === 'tool' && s.id === b.tool_use_id)
          if (found && found.kind === 'tool') {
            found.output = extractLiveToolResultText(b.content)
            found.is_error = Boolean(b.is_error)
          }
          const subHit = liveSubagentTasks.value.find((t) => t.id === b.tool_use_id)
          if (subHit) {
            subHit.output = extractLiveToolResultText(b.content)
            subHit.status = b.is_error ? 'failed' : 'completed'
          }
        }
      }
    }
    return
  }

  if (etype === 'result') {
    if (typeof raw?.result === 'string' && raw.result) {
      if (raw?.is_error) {
        liveTurn.value.error = raw.result
      } else if (!liveTurn.value.assistantText) {
        liveTurn.value.assistantText = raw.result
      }
    }
    scrollToBottom()
    return
  }

  if (etype === 'error') {
    liveTurn.value.error = raw?.message || raw?.error || JSON.stringify(raw)
    scrollToBottom()
  }
}

function getRunSubagentTasks(run: any): ClaudeSubagentTaskItem[] {
  if (run?.status === 'running' && activeRunId.value === run.id && liveSubagentTasks.value.length) {
    return liveSubagentTasks.value
  }
  return Array.isArray(run?.subagent_tasks) ? run.subagent_tasks : []
}

const sessionSubagentTasks = computed<ClaudeSubagentTaskItem[]>(() => {
  const map = new Map<string, ClaudeSubagentTaskItem>()
  for (const r of orderedRuns.value) {
    for (const sa of getRunSubagentTasks(r)) {
      if (sa?.id) map.set(sa.id, sa)
    }
  }
  return Array.from(map.values())
})

const selectedSubagentTask = computed<ClaudeSubagentTaskItem | null>(() => {
  if (activeAgentTab.value === 'main') return null
  return sessionSubagentTasks.value.find((t) => t.id === activeAgentTab.value) || null
})

const completedSubagentCount = computed(() =>
  sessionSubagentTasks.value.filter((t) => t.status !== 'running' && t.status !== 'pending').length
)

const resolvingUnknown = ref(false)

const unresolvedUnknownRun = computed(() =>
  orderedRuns.value.find((r) => r.status === 'unknown' && !r.resolution) || null
)

const hasUnknownOrErrorRun = computed(() => {
  return Boolean(unresolvedUnknownRun.value || activeSession.value?.status === 'disconnected')
})

async function handleResolveUnknown() {
  const target = unresolvedUnknownRun.value
  if (!target || resolvingUnknown.value) return
  resolvingUnknown.value = true
  try {
    await aiPlatformApi.resolveUnknownClaudeRun(target.id, 'acknowledged')
    message.success('已确认解除 unknown 异常并恢复队列')
    await refreshAll()
    if (activeSessionId.value) await loadSessionDetails(activeSessionId.value, true)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '解除异常失败')
  } finally {
    resolvingUnknown.value = false
  }
}

async function handleReconcileSession(sessionId?: string) {
  const sid = sessionId || activeSessionId.value
  if (!sid) return
  try {
    const res: any = await aiPlatformApi.reconcileClaudeSession(sid)
    const sum = res?.summary || {}
    message.success(
      `状态对账完成：核验 ${sum.checked_runs || 0} 轮，恢复终态 ${sum.recovered_terminal || 0}，标记 unknown ${sum.marked_unknown || 0}，解锁会话 ${sum.unlocked_sessions || 0}`
    )
    await refreshAll()
    if (activeSessionId.value) await loadSessionDetails(activeSessionId.value, true)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '状态对账失败')
  }
}

async function persistWritableDirs(nextDirs: string[]) {
  if (!activeSessionId.value || savingWritableDirs.value) return
  savingWritableDirs.value = true
  try {
    const res: any = await aiPlatformApi.updateClaudeWritableDirs(activeSessionId.value, nextDirs)
    const saved = Array.isArray(res?.writable_dirs) ? res.writable_dirs : nextDirs
    writableDirsDraft.value = saved
    if (activeSession.value) activeSession.value.writable_dirs = saved
    message.success('可写目录白名单已更新并热同步至执行机')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '更新可写目录白名单失败')
  } finally {
    savingWritableDirs.value = false
  }
}

async function addWritableDir() {
  const raw = newWritableDir.value.trim().replace(/^\/+/, '')
  if (!raw) return
  if (writableDirsDraft.value.includes(raw)) {
    newWritableDir.value = ''
    return
  }
  await persistWritableDirs([...writableDirsDraft.value, raw])
  newWritableDir.value = ''
}

async function removeWritableDir(dir: string) {
  await persistWritableDirs(writableDirsDraft.value.filter((d) => d !== dir))
}

watch(
  activeSession,
  (s) => {
    activeAgentTab.value = 'main'
    liveSubagentTasks.value = []
    writableDirsDraft.value = Array.isArray(s?.writable_dirs) ? [...s.writable_dirs] : []
  },
  { immediate: true }
)

function formatTokenNum(n: number): string {
  const num = Number(n || 0)
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(2).replace(/\.00$/, '')}M`
  if (num >= 1_000) return `${(num / 1_000).toFixed(2).replace(/\.00$/, '')}K`
  return String(num)
}

function formatFileSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`
  return `${bytes} B`
}

function getRunSteers(r: any): Array<{ seq?: number; prompt: string; ts?: number }> {
  const hist: Array<{ seq?: number; prompt: string; ts?: number }> = Array.isArray(r?.steers) ? r.steers : []
  if (r?.status === 'running' && liveTurn.value && activeRunId.value === r.id) {
    const merged = [...hist]
    for (const s of liveTurn.value.steers as Array<{ seq?: number; prompt: string; ts?: number }>) {
      const dup = merged.some(
        (m) =>
          (m.seq && s.seq && m.seq === s.seq) ||
          (m.prompt === s.prompt && m.ts && s.ts && Math.abs(Number(m.ts) - Number(s.ts)) < 5000)
      )
      if (!dup) merged.push(s)
    }
    return merged
  }
  return hist
}

function runFinishLabel(status: string): string {
  if (status === 'completed') return '已完成'
  if (status === 'cancelled') return '已中断'
  if (status === 'failed') return '失败'
  if (status === 'running') return '执行中'
  return status || '已结束'
}

function formatDuration(startedAt?: string | null, finishedAt?: string | null): string {
  if (!startedAt) return '00:00'
  const start = new Date(startedAt).getTime()
  const end = finishedAt ? new Date(finishedAt).getTime() : Date.now()
  if (Number.isNaN(start) || Number.isNaN(end) || end < start) return '00:00'
  const sec = Math.floor((end - start) / 1000)
  const mm = String(Math.floor(sec / 60)).padStart(2, '0')
  const ss = String(sec % 60).padStart(2, '0')
  return `${mm}:${ss}`
}

function formatDateTimeShort(iso?: string | null): string {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return String(iso)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

async function copyText(val: string | null | undefined, label = '内容') {
  const s = String(val || '').trim()
  if (!s) return
  try {
    await navigator.clipboard.writeText(s)
    message.success(`已复制${label}`)
  } catch {
    const ta = document.createElement('textarea')
    ta.value = s
    document.body.appendChild(ta)
    ta.select()
    document.execCommand('copy')
    document.body.removeChild(ta)
    message.success(`已复制${label}`)
  }
}

function triggerAttachmentPicker() {
  attachmentInputRef.value?.click()
}

async function uploadAttachmentFiles(files: FileList | File[]) {
  if (!activeSessionId.value) return
  const list = Array.from(files)
  if (!list.length) return
  uploadingAttachment.value = true
  try {
    for (const f of list) {
      if (f.size > MAX_ATTACHMENT_BYTES) {
        message.warning(`「${f.name}」超过 10MB 限制，已跳过`)
        continue
      }
      const res: any = await aiPlatformApi.uploadClaudeAttachment(activeSessionId.value, f)
      pendingAttachments.value.push({
        path: res.path,
        name: res.name || f.name,
        size: Number(res.size || f.size),
        content_type: res.content_type || f.type || 'application/octet-stream',
      })
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '附件上传失败')
  } finally {
    uploadingAttachment.value = false
    if (attachmentInputRef.value) attachmentInputRef.value.value = ''
  }
}

function onAttachmentInputChange(e: Event) {
  const input = e.target as HTMLInputElement
  if (input.files?.length) {
    uploadAttachmentFiles(input.files)
  }
}

function handleComposerPaste(e: ClipboardEvent) {
  const items = e.clipboardData?.items
  if (!items) return
  const pastedFiles: File[] = []
  for (const it of Array.from(items)) {
    if (it.kind === 'file') {
      const f = it.getAsFile()
      if (f) pastedFiles.push(f)
    }
  }
  if (pastedFiles.length) {
    e.preventDefault()
    uploadAttachmentFiles(pastedFiles)
  }
}

function removePendingAttachment(idx: number) {
  pendingAttachments.value.splice(idx, 1)
}

function composePromptWithAttachments(text: string): string {
  if (!pendingAttachments.value.length) return text
  const lines = [
    `[用户上传了 ${pendingAttachments.value.length} 个附件，请先用 Read 工具查看]`,
    ...pendingAttachments.value.map(
      (a) => `- ${a.path} (${a.content_type}, ${formatFileSize(a.size)})`
    ),
  ]
  return text ? `${lines.join('\n')}\n\n${text}` : lines.join('\n')
}

function formatPromptPathToken(path: string): string {
  const clean = path.trim()
  if (!clean) return ''
  return /[\s"'`()[\]{}]/.test(clean) ? `\`${clean}\`` : clean
}

function getComposerTextareaEl(): HTMLTextAreaElement | null {
  const comp = composerTextareaRef.value
  if (!comp) return null
  if (comp instanceof HTMLTextAreaElement) return comp
  const root = (comp.$el || comp) as HTMLElement | undefined
  if (!root) return null
  if (root.tagName === 'TEXTAREA') return root as HTMLTextAreaElement
  return root.querySelector('textarea')
}

function insertHostPathToComposer(entry: { path: string; name: string; is_dir?: boolean }) {
  const token = formatPromptPathToken(entry.path)
  if (!token) return
  const ta = getComposerTextareaEl()
  const cur = promptText.value || ''
  const start = ta && typeof ta.selectionStart === 'number' ? ta.selectionStart : cur.length
  const end = ta && typeof ta.selectionEnd === 'number' ? ta.selectionEnd : cur.length
  const before = cur.slice(0, start)
  const after = cur.slice(end)
  const needLeadSpace = before.length > 0 && !/[\s\n(\[{"'‘“]$/.test(before)
  const needTrailSpace = after.length === 0 || !/^[\s\n,.;:!?，。；：！？)\]}"'’”]/.test(after)
  const inserted = `${needLeadSpace ? ' ' : ''}${token}${needTrailSpace ? ' ' : ''}`
  promptText.value = `${before}${inserted}${after}`
  const nextCaret = before.length + inserted.length
  nextTick(() => {
    const el = getComposerTextareaEl()
    if (el) {
      el.focus()
      el.setSelectionRange(nextCaret, nextCaret)
    }
  })
  message.success(`已插入${entry.is_dir ? '目录' : '文件'}路径：${entry.name}`)
}

function handleComposerDragOver(e: DragEvent) {
  const types = Array.from(e.dataTransfer?.types || [])
  if (types.includes('application/x-novadev-host-path')) {
    e.preventDefault()
    if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'
    composerDragOver.value = true
  }
}

function handleComposerDragLeave() {
  composerDragOver.value = false
}

function handleComposerDrop(e: DragEvent) {
  composerDragOver.value = false
  const raw = e.dataTransfer?.getData('application/x-novadev-host-path')
  if (!raw) return
  e.preventDefault()
  try {
    const parsed = JSON.parse(raw)
    if (parsed?.path) {
      insertHostPathToComposer(parsed)
    }
  } catch {
    const plain = e.dataTransfer?.getData('text/plain')
    if (plain) insertHostPathToComposer({ path: plain, name: plain.split('/').pop() || plain })
  }
}

function handleComposerKeydown(e: KeyboardEvent) {
  if (e.isComposing) return
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    handleSendPrompt()
  }
}

async function handleQuickClear() {
  if (!activeSessionId.value) return
  Modal.confirm({
    title: '清除对话上下文',
    content: '确定清空当前会话的对话上下文吗？独立配置目录与已勾选技能会保留，下一轮将开启全新上下文。',
    okText: '清除上下文',
    cancelText: '取消',
    onOk: async () => {
      await handleClearContext()
    },
  })
}

async function handleQuickCompact() {
  if (!activeSessionId.value) return
  await handleSendPrompt('/compact')
}

async function handleSendPrompt(customText?: string) {
  const rawText = (customText ?? promptText.value).trim()
  const useAttachments = customText === undefined && pendingAttachments.value.length > 0
  if (!rawText && !useAttachments) return
  if (!activeSessionId.value) return
  const text = useAttachments ? composePromptWithAttachments(rawText) : rawText
  if (customText === undefined) {
    promptText.value = ''
    pendingAttachments.value = []
  } else {
    enqueueText.value = ''
  }
  const sid = activeSessionId.value
  try {
    const res: any = await aiPlatformApi.sendClaudePrompt(sid, text)
    if (res?.steered) {
      message.success('已追加到当前执行轮次，将在当前步骤完成后立即处理')
      await loadSessionDetails(sid, false)
      scrollToBottom()
    } else if (res?.instant || res?.status === 'completed') {
      await Promise.all([refreshAll(), loadSessionDetails(sid, false)])
      scrollToBottom()
    } else if (res?.status === 'queued') {
      message.info('当前轮次忙碌或待审批，已加入排队队列')
      await loadSessionDetails(sid, false)
    } else {
      await loadSessionDetails(sid, false)
      attachRunStream(sid, res.run_id, text)
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '提交执行失败')
  }
}

async function cancelQueueItem(queueId: string) {
  if (!activeSessionId.value) return
  try {
    await aiPlatformApi.deleteClaudeQueueItem(activeSessionId.value, queueId)
    message.success('已取消排队项')
    await loadSessionDetails(activeSessionId.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '取消失败')
  }
}

async function handleInterrupt() {
  if (!activeSessionId.value || interrupting.value) return
  const sid = activeSessionId.value
  interrupting.value = true
  try {
    const res: any = await aiPlatformApi.interruptClaudeSession(sid)
    sseCtrl.value?.abort()
    sseCtrl.value = null
    stopActiveSyncTimer()
    activeRunId.value = null
    liveTurn.value = null
    approvals.value = []
    const cancelledRuns = Number(res?.cancelled_runs || 0)
    const cancelledApprs = Number(res?.cancelled_approvals || 0)
    if (cancelledRuns > 0 || cancelledApprs > 0 || res?.agent_notified) {
      message.success('已中断当前执行并清理待审批请求')
    } else {
      message.info('当前会话已处于空闲状态')
    }
    await Promise.all([refreshAll(), loadSessionDetails(sid, false)])
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '中断失败')
  } finally {
    interrupting.value = false
  }
}

async function handleClearContext() {
  if (!activeSessionId.value) return
  const sid = activeSessionId.value
  await aiPlatformApi.clearClaudeSession(sid)
  liveEvents.value = []
  message.success('已清空上下文并保留稳定配置目录')
  await Promise.all([refreshAll(), loadSessionDetails(sid, false)])
  scrollToBottom()
}

function openWorktreeModalFor(sessionId: string) {
  worktreeTargetSessionId.value = sessionId
  worktreeForm.value = { slug: '', title: '' }
  worktreeModalOpen.value = true
}

function openRenameModal(sess: any) {
  renameTargetSession.value = sess
  renameTitle.value = sess.title || ''
  renameModalOpen.value = true
}

async function handleSubmitRename() {
  const target = renameTargetSession.value
  const title = renameTitle.value.trim()
  if (!target || !title) return
  try {
    await aiPlatformApi.updateClaudeSession(target.id, { title })
    renameModalOpen.value = false
    message.success('会话已重命名')
    await refreshAll()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '重命名失败')
  }
}

function confirmRestartSession(sess: any) {
  Modal.confirm({
    title: '强制重启会话',
    content: `确定强制重启「${sess.title || '未命名会话'}」的 Claude 进程吗？正在执行或卡死的任务会被终止并取消待审批，随后以原会话上下文重新拉起进程。`,
    okText: '强制重启',
    okType: 'primary',
    cancelText: '取消',
    onOk: async () => {
      try {
        await aiPlatformApi.restartClaudeSession(sess.id)
        if (activeSessionId.value === sess.id) {
          sseCtrl.value?.abort()
          sseCtrl.value = null
          stopActiveSyncTimer()
          activeRunId.value = null
          liveTurn.value = null
          approvals.value = []
        }
        message.success('已强制重启 Claude 进程')
        await refreshAll()
        if (activeSessionId.value === sess.id) {
          await loadSessionDetails(sess.id, false)
        }
      } catch (e: any) {
        message.error(e?.response?.data?.detail || e?.message || '强制重启失败，请重试')
      }
    },
  })
}

async function afterSessionRemoved(removedId: string) {
  if (activeSessionId.value === removedId) {
    sseCtrl.value?.abort()
    sseCtrl.value = null
    stopActiveSyncTimer()
    activeRunId.value = null
    liveTurn.value = null
    approvals.value = []
    runs.value = []
    queueItems.value = []
    activeSessionId.value = null
  }
  await refreshAll()
}

function confirmDeleteSession(sess: any) {
  Modal.confirm({
    title: '删除会话',
    content: `确定删除会话「${sess.title || '未命名会话'}」吗？删除后会话记录将被归档并释放后台进程。`,
    okText: '删除',
    okType: 'danger',
    cancelText: '取消',
    onOk: async () => {
      try {
        await aiPlatformApi.archiveClaudeSession(sess.id)
        message.success('会话已删除')
        await afterSessionRemoved(sess.id)
      } catch (e: any) {
        const detail = e?.response?.data?.detail || ''
        if (e?.response?.status === 409 && detail === 'session_busy') {
          Modal.confirm({
            title: '会话存在运行中的任务',
            content:
              '该会话还有正在执行或状态未收敛的任务。强制删除会把这些任务标记为失败并取消待审批，确认强制删除吗？',
            okText: '强制删除',
            okType: 'danger',
            cancelText: '取消',
            onOk: async () => {
              await aiPlatformApi.archiveClaudeSession(sess.id, { force: true })
              message.success('会话已强制删除')
              await afterSessionRemoved(sess.id)
            },
          })
          return
        }
        if (e?.response?.status === 409 && detail === 'worktree_children_open') {
          Modal.confirm({
            title: '存在未回收的 Worktree 子会话',
            content: '该会话下还有活跃的 Worktree 子会话，确认一并丢弃子会话并删除父会话吗？',
            okText: '全部丢弃并删除',
            okType: 'danger',
            cancelText: '取消',
            onOk: async () => {
              await aiPlatformApi.archiveClaudeSession(sess.id, { discard_children: true })
              message.success('已丢弃子会话并删除父会话')
              await afterSessionRemoved(sess.id)
            },
          })
          return
        }
        message.error(detail || e?.message || '删除会话失败')
      }
    },
  })
}

function confirmForceDeleteSession(sess: any) {
  Modal.confirm({
    title: '强制删除会话',
    content: `确定强制删除「${sess.title || '未命名会话'}」吗？未完成的任务会被标记为失败、待审批会被取消，工作树（如有）将直接解除管理且不可恢复。`,
    okText: '强制删除',
    okType: 'danger',
    cancelText: '取消',
    onOk: async () => {
      try {
        await aiPlatformApi.archiveClaudeSession(sess.id, { force: true })
        message.success('会话已强制删除')
        await afterSessionRemoved(sess.id)
      } catch (e: any) {
        message.error(e?.response?.data?.detail || e?.message || '强制删除失败')
      }
    },
  })
}

function confirmDiscardWorktree(sess: any) {
  Modal.confirm({
    title: '丢弃工作树',
    content: `确定丢弃子会话「${sess.title}」及其隔离分支（${sess.worktree_branch || ''}）吗？未合并的代码改动将被删除。`,
    okText: '丢弃',
    okType: 'danger',
    cancelText: '取消',
    onOk: async () => {
      try {
        await aiPlatformApi.discardWorktree(sess.id)
        message.success('已丢弃 Worktree 子会话')
        await afterSessionRemoved(sess.id)
      } catch (e: any) {
        message.error(e?.response?.data?.detail || e?.message || '丢弃工作树失败')
      }
    },
  })
}

async function handleMergeWorktreeFor(sess: any) {
  try {
    await aiPlatformApi.mergeWorktree(sess.id)
    message.success('分支合并成功')
    await refreshAll()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '合并失败')
  }
}

function handleSessionMenuClick(sess: any, key: string) {
  if (key === 'worktree') {
    openWorktreeModalFor(sess.id)
  } else if (key === 'merge') {
    handleMergeWorktreeFor(sess)
  } else if (key === 'discard') {
    confirmDiscardWorktree(sess)
  } else if (key === 'rename') {
    openRenameModal(sess)
  } else if (key === 'restart') {
    confirmRestartSession(sess)
  } else if (key === 'reconcile') {
    handleReconcileSession(sess.id)
  } else if (key === 'remove') {
    confirmDeleteSession(sess)
  } else if (key === 'force-remove') {
    confirmForceDeleteSession(sess)
  }
}

function formatRunError(r: any): string {
  const raw = String(r?.error_message || (r?.status === 'failed' ? r?.result_text : '') || '').trim()
  if (!raw || raw === '会话强制重启终止' || raw === 'force_deleted') {
    return '本轮失败。'
  }
  if (r?.status === 'cancelled' && (raw === '用户已中断执行' || raw === '本轮已中断。')) {
    return '本轮已中断。'
  }
  return raw
}

function sessionStatusLabel(status: string) {
  if (status === 'running') return '进行中'
  if (status === 'waiting_approval') return '待审批'
  return '空闲'
}

function sessionStatusColor(status: string) {
  if (status === 'running') return 'processing'
  if (status === 'waiting_approval') return 'warning'
  return 'default'
}

async function handleDecideApproval(appr: any, decision: 'allow' | 'allow_session' | 'deny') {
  try {
    let updatedInput: Record<string, any> | undefined = undefined
    if (decision === 'allow' && appr.tool_name === 'AskUserQuestion') {
      updatedInput = {
        ...(appr.tool_input || {}),
        answers: askAnswers.value[appr.id] || {},
      }
    }
    await aiPlatformApi.decideClaudeApproval(appr.id, { decision, updated_input: updatedInput })
    approvals.value = approvals.value.filter((a) => a.id !== appr.id)
    const label =
      decision === 'allow'
        ? appr.tool_name === 'AskUserQuestion'
          ? '已提交回答'
          : '仅本次允许'
        : decision === 'allow_session'
          ? '本会话放行'
          : '已拒绝'
    message.success(`裁决生效：${label}`)
    if (activeSessionId.value) await loadSessionDetails(activeSessionId.value, true)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '裁决提交失败')
  }
}

async function handleCreateWorktree() {
  const targetId = worktreeTargetSessionId.value || activeSessionId.value
  if (!targetId || !worktreeForm.value.slug.trim()) return
  try {
    const child: any = await aiPlatformApi.createWorktree(targetId, worktreeForm.value)
    worktreeModalOpen.value = false
    worktreeTargetSessionId.value = null
    worktreeForm.value = { slug: '', title: '' }
    message.success(`Worktree 隔离分支已创建：${child.worktree_branch}`)
    await refreshAll()
    await selectSession(child.id)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '创建 Worktree 失败')
  }
}

async function handleMergeCheck() {
  if (!activeSessionId.value) return
  try {
    const res: any = await aiPlatformApi.checkWorktreeMerge(activeSessionId.value)
    if (res.clean) message.success('无合并冲突，可安全合并回主分支')
    else message.warning(`存在冲突：${res.message || '请先在终端手工解决'}`)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '冲突检测失败')
  }
}

async function handleMergeWorktree() {
  if (!activeSessionId.value) return
  try {
    await aiPlatformApi.mergeWorktree(activeSessionId.value)
    message.success('分支合并成功')
    await refreshAll()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '合并失败')
  }
}

async function openShareModal() {
  if (!activeSessionId.value) return
  shareModalOpen.value = true
  const res: any = await aiPlatformApi.listClaudeShares(activeSessionId.value)
  shares.value = Array.isArray(res) ? res : []
}

async function handleAddShare() {
  if (!activeSessionId.value || !shareForm.value.shared_with_user_id.trim()) return
  await aiPlatformApi.createClaudeShare(activeSessionId.value, shareForm.value)
  shareForm.value.shared_with_user_id = ''
  message.success('已添加会话分享')
  await openShareModal()
}

async function handleRevokeShare(shareId: string) {
  if (!activeSessionId.value) return
  await aiPlatformApi.revokeClaudeShare(activeSessionId.value, shareId)
  message.success('已撤销分享并取消其排队消息')
  await openShareModal()
}

function permLabel(mode: string) {
  if (mode === 'auto') return '全部免审批'
  if (mode === 'accept_edits') return '自动改文件'
  return '逐项审批'
}

function sourceLabel(src: string) {
  const map: Record<string, string> = {
    platform: '平台',
    team: '团队',
    personal: '我的',
    project: '项目',
  }
  return map[src] || src
}

watch(
  () => createForm.value.server_id,
  (sid) => {
    const srv = servers.value.find((s) => s.server_id === sid)
    if (srv) createForm.value.work_dir = srv.default_work_dir || srv.home_dir || ''
  }
)

onMounted(refreshAll)
onBeforeUnmount(() => {
  sseCtrl.value?.abort()
  stopActiveSyncTimer()
})
</script>

<template>
  <div class="claude-layout">
    <!-- 左栏：会话列表与父子 Worktree 树 -->
    <div class="session-sidebar">
      <div class="sidebar-top">
        <span class="sidebar-heading">Claude 会话</span>
        <a-button type="primary" size="small" @click="createModalOpen = true">
          <template #icon><PlusOutlined /></template>
          新建
        </a-button>
      </div>

      <a-input
        v-model:value="sessionSearch"
        size="small"
        allow-clear
        placeholder="搜索会话、目录..."
        style="margin-top: 8px"
      />

      <div class="filter-pills">
        <button class="pill" :class="{ active: sessionFilter === 'all' }" @click="sessionFilter = 'all'">全部</button>
        <button class="pill" :class="{ active: sessionFilter === 'running' }" @click="sessionFilter = 'running'">
          进行中
        </button>
        <button class="pill" :class="{ active: sessionFilter === 'idle' }" @click="sessionFilter = 'idle'">空闲</button>
      </div>

      <div class="session-list">
        <div
          v-for="s in filteredSessions"
          :key="s.id"
          class="sess-card"
          :class="{ active: s.id === activeSessionId, child: !!s.parent_session_id }"
          @click="selectSession(s.id)"
        >
          <div class="sess-title-row">
            <div class="sess-title">
              <BranchesOutlined v-if="s.parent_session_id" style="margin-right: 4px; color: #9254de" />
              <span>{{ s.title }}</span>
            </div>
            <a-dropdown
              v-if="s.access_role === 'owner' || !s.access_role"
              :trigger="['click']"
              placement="bottomRight"
            >
              <button
                class="sess-more-btn"
                title="会话操作"
                @click.stop
              >
                <EllipsisOutlined />
              </button>
              <template #overlay>
                <a-menu @click="({ key }: any) => handleSessionMenuClick(s, String(key))">
                  <a-menu-item v-if="!s.parent_session_id" key="worktree">新建子会话</a-menu-item>
                  <template v-if="s.parent_session_id && s.worktree_status === 'active'">
                    <a-menu-item key="merge">合并回父分支</a-menu-item>
                    <a-menu-item key="discard" danger>丢弃工作树</a-menu-item>
                  </template>
                  <a-menu-item key="rename">重命名</a-menu-item>
                  <a-menu-item key="reconcile">状态对账</a-menu-item>
                  <a-menu-item key="restart">强制重启</a-menu-item>
                  <a-menu-divider />
                  <a-menu-item key="remove" danger>删除</a-menu-item>
                  <a-menu-item key="force-remove" danger>强制删除</a-menu-item>
                </a-menu>
              </template>
            </a-dropdown>
          </div>
          <div class="sess-meta">
            <a-tag :color="sessionStatusColor(s.status)" size="small">
              {{ sessionStatusLabel(s.status) }}
            </a-tag>
            <a-tag v-if="s.worktree_branch" color="purple" size="small">{{ s.worktree_branch }}</a-tag>
            <span class="sess-perm">{{ permLabel(s.permission_mode) }}</span>
          </div>
        </div>
        <a-empty v-if="!filteredSessions.length" description="暂无会话，点击右上角新建" />
      </div>
    </div>

    <!-- 中栏：会话主画布 -->
    <div class="session-main">
      <template v-if="activeSession">
        <div class="toolbar">
          <div class="toolbar-info">
            <div class="toolbar-title-row">
              <strong>{{ activeSession.title }}</strong>
              <a-tag :color="sessionStatusColor(activeSession.status)" size="small">
                {{ sessionStatusLabel(activeSession.status) }}
              </a-tag>
            </div>
            <div class="toolbar-sub">
              <span>{{ activeServer?.server_name || '默认服务器' }}</span>
              <span class="sep">·</span>
              <span class="mono">{{ activeSession.work_dir }}</span>
              <span class="sep">·</span>
              <span>{{ activeSession.model || '默认模型' }}</span>
              <span class="sep">·</span>
              <span>{{ permLabel(activeSession.permission_mode) }}</span>
              <span class="sep">·</span>
              <span>{{ runs.length }} 轮</span>
              <template v-if="sessionTotalTokens > 0">
                <span class="sep">·</span>
                <span>{{ formatTokenNum(sessionTotalTokens) }} tokens</span>
              </template>
            </div>
          </div>
          <a-space size="small">
            <ClaudeParticipantStack
              :owner-label="activeSession.owner_name || activeSession.linux_user || 'Owner'"
              :shares="shares"
              @manage="openShareModal"
            />
            <a-button v-if="!activeSession.parent_session_id" size="small" @click="openWorktreeModalFor(activeSession.id)">
              <BranchesOutlined /> Worktree
            </a-button>
            <a-button size="small" @click="openShareModal"><ShareAltOutlined /> 分享</a-button>
            <a-button size="small" @click="handleClearContext"><ClearOutlined /> 清空</a-button>
            <a-button
              v-if="activeRunId || activeSession.status === 'running' || activeSession.status === 'waiting_approval' || approvals.length"
              size="small"
              danger
              :loading="interrupting"
              @click="handleInterrupt"
            >
              <StopOutlined /> 中断
            </a-button>
            <a-tooltip :title="rightPanelOpen ? '收起右侧面板' : '展开右侧面板'">
              <a-button size="small" @click="rightPanelOpen = !rightPanelOpen">
                <template #icon>
                  <MenuUnfoldOutlined v-if="rightPanelOpen" />
                  <MenuFoldOutlined v-else />
                </template>
              </a-button>
            </a-tooltip>
          </a-space>
        </div>

        <!-- 顶部统一优先级提醒条（对标 ai-work ClaudeAttentionBar） -->
        <ClaudeAttentionBar
          :pending-count="approvals.length"
          :has-unknown-or-error="hasUnknownOrErrorRun"
          :has-unresolved-unknown="!!unresolvedUnknownRun"
          :resolving-unknown="resolvingUnknown"
          :queued-count="pendingQueueItems.length"
          :closed="activeSession.status === 'archived'"
          @open-approvals="() => { rightPanelOpen = true; rightTab = 'approvals' }"
          @open-queue="() => { rightPanelOpen = true; rightTab = 'queue' }"
          @resolve-unknown="handleResolveUnknown"
          @reconcile="handleReconcileSession()"
          @recover="confirmRestartSession(activeSession)"
          @create="createModalOpen = true"
        />

        <!-- 子 Agent / 后台任务多 Tab 分栏（对标 ai-work） -->
        <div
          v-if="sessionSubagentTasks.length || activeSession.subagent_view === 'off'"
          class="agent-tabs-bar"
        >
          <button
            type="button"
            class="agent-tab-pill"
            :class="{ active: activeAgentTab === 'main' }"
            @click="activeAgentTab = 'main'"
          >
            <span class="tab-dot main" /> 主 Agent
          </button>
          <button
            v-for="sa in sessionSubagentTasks"
            :key="sa.id"
            type="button"
            class="agent-tab-pill"
            :class="{ active: activeAgentTab === sa.id }"
            :title="sa.description || sa.name"
            @click="activeAgentTab = sa.id"
          >
            <span
              class="tab-dot"
              :class="sa.status === 'running' ? 'running' : sa.status === 'failed' ? 'failed' : 'done'"
            />
            {{ sa.name }}
          </button>
          <span v-if="completedSubagentCount > 0" class="agent-tab-done-badge">
            已完成 {{ completedSubagentCount }}
          </span>
          <span v-if="activeSession.subagent_view === 'off'" class="subagent-off-hint">
            当前已关闭子 Agent 详情转发（可在右侧设置开启）
          </span>
        </div>

        <!-- 子 Agent / 后台任务专属输出面板 -->
        <div v-if="activeAgentTab !== 'main' && selectedSubagentTask" class="subagent-detail-pane">
          <div class="subagent-detail-head">
            <div class="subagent-head-left">
              <a-tag color="blue">{{ selectedSubagentTask.task_kind === 'shell' ? 'Shell' : '子 Agent' }}</a-tag>
              <strong>{{ selectedSubagentTask.name }}</strong>
              <a-tag
                :color="selectedSubagentTask.status === 'running' ? 'processing' : selectedSubagentTask.status === 'failed' ? 'red' : 'green'"
              >
                {{ selectedSubagentTask.status || 'completed' }}
              </a-tag>
              <span v-if="selectedSubagentTask.exit_code !== undefined && selectedSubagentTask.exit_code !== null" class="muted-text">
                退出码 {{ selectedSubagentTask.exit_code }}
              </span>
            </div>
            <a-button size="small" @click="activeAgentTab = 'main'">返回主 Agent</a-button>
          </div>
          <div v-if="selectedSubagentTask.description" class="subagent-desc-box">
            {{ selectedSubagentTask.description }}
          </div>
          <div v-if="selectedSubagentTask.steps?.length" class="subagent-steps-box">
            <div class="work-detail-label">子任务过程（{{ selectedSubagentTask.steps.length }} 步）</div>
            <div v-for="st in selectedSubagentTask.steps" :key="st.id" class="subagent-step-item">
              <span class="tool-name">{{ st.kind === 'tool' ? st.name : '思考' }}</span>
              <span class="tool-input">{{ st.kind === 'tool' ? formatToolInputSummary(st.input) : st.text?.slice(0, 200) }}</span>
            </div>
          </div>
          <div class="subagent-output-box">
            <div class="work-detail-label">输出内容</div>
            <pre class="work-detail-pre">{{ selectedSubagentTask.output || '（执行中或暂无文本输出）' }}</pre>
          </div>
        </div>

        <!-- 对话流（历史轮次 + 实时流式输出） -->
        <div v-show="activeAgentTab === 'main'" ref="streamConsoleRef" class="stream-console">
          <div v-for="(r, idx) in orderedRuns" :key="r.id" class="chat-turn">
            <div class="turn-header">
              <span class="turn-round">第 {{ idx + 1 }} 轮</span>
              <span class="turn-user">你</span>
              <a-tag
                size="small"
                :color="r.status === 'completed' ? 'green' : r.status === 'failed' ? 'red' : r.status === 'running' ? 'processing' : 'default'"
              >
                {{ r.status }}
              </a-tag>
            </div>
            <div class="user-bubble">{{ r.prompt }}</div>
            <div v-for="(st, si) in getRunSteers(r)" :key="'st-' + si" class="steer-bubble">
              <span class="steer-badge">追加提问</span>
              <span class="steer-text">{{ st.prompt }}</span>
            </div>

            <div class="assistant-turn">
              <!-- 持久化 & 实时工作记录（类似 ai-work 多级收缩展示） -->
              <div v-if="getWorkLogItems(r).length" class="work-log-box">
                <button
                  class="work-log-toggle"
                  @click="expandedWorkLogs[r.id] = !expandedWorkLogs[r.id]"
                >
                  <span class="work-caret">{{ expandedWorkLogs[r.id] ? '▾' : '▸' }}</span>
                  <span class="work-summary-text">{{ workLogSummary(getWorkLogItems(r)) }}</span>
                </button>
                <div v-if="expandedWorkLogs[r.id]" class="work-log-body">
                  <template v-for="item in getWorkLogItems(r)" :key="item.id">
                    <div v-if="item.kind === 'thinking'" class="work-thinking-row">
                      <button
                        class="work-sub-toggle"
                        @click="expandedLogItems[r.id + ':' + item.id] = !expandedLogItems[r.id + ':' + item.id]"
                      >
                        <span class="work-caret">{{ expandedLogItems[r.id + ':' + item.id] ? '▾' : '▸' }}</span>
                        <span>思考过程</span>
                      </button>
                      <div v-if="expandedLogItems[r.id + ':' + item.id]" class="work-thinking-detail">
                        {{ item.text }}
                      </div>
                    </div>
                    <div v-else class="work-tool-row">
                      <button
                        class="work-sub-toggle work-tool-toggle"
                        @click="expandedLogItems[r.id + ':' + item.id] = !expandedLogItems[r.id + ':' + item.id]"
                      >
                        <span class="work-caret">{{ expandedLogItems[r.id + ':' + item.id] ? '▾' : '▸' }}</span>
                        <span class="tool-name">{{ item.name }}</span>
                        <span class="tool-input">{{ formatToolInputSummary(item.input) }}</span>
                      </button>
                      <div v-if="expandedLogItems[r.id + ':' + item.id]" class="work-tool-detail">
                        <div class="work-detail-label">输入参数</div>
                        <pre class="work-detail-pre">{{ formatJsonPretty(item.input) }}</pre>
                        <template v-if="item.output">
                          <div class="work-detail-label" :class="{ err: item.is_error }">
                            {{ item.is_error ? '执行报错' : '执行结果' }}
                          </div>
                          <pre class="work-detail-pre" :class="{ err: item.is_error }">{{ item.output }}</pre>
                        </template>
                      </div>
                    </div>
                  </template>
                </div>
              </div>

              <!-- 本轮子 Agent / 后台任务紧凑跳转行 -->
              <ClaudeAgentTabRow
                v-for="sa in getRunSubagentTasks(r)"
                :key="'row-' + sa.id"
                :task="sa"
                @select="(tid: string) => { activeAgentTab = tid }"
              />

              <template v-if="r.status === 'running' && liveTurn && activeRunId === r.id">
                <div v-if="liveTurn.assistantText" class="assistant-reply md-body" v-html="renderMd(liveTurn.assistantText)" />
                <ClaudeDraftCard
                  v-for="draft in getRunDraftCards(r)"
                  :key="'live-draft-' + draft.intent_id"
                  :draft="draft"
                />
                <div v-if="approvals.length" class="thinking-hint" style="color: #faad14">
                  ⏸ 等待你审批工具调用：{{ approvals.map((a: any) => a.tool_name).join('、') }}（请在下方输入框上方确认）
                </div>
                <div v-else-if="!liveTurn.assistantText && !liveTurn.error" class="thinking-hint">思考与执行中...</div>
                <div v-if="liveTurn.error" class="turn-error-box">{{ liveTurn.error }}</div>
              </template>

              <template v-else>
                <div
                  v-if="r.result_text && r.status !== 'failed'"
                  class="assistant-reply md-body"
                  v-html="renderMd(r.result_text)"
                />
                <ClaudeDraftCard
                  v-for="draft in getRunDraftCards(r)"
                  :key="'draft-' + draft.intent_id"
                  :draft="draft"
                />
                <div
                  v-if="r.error_message || r.status === 'failed' || r.status === 'cancelled'"
                  class="turn-error-box"
                  :class="{ cancelled: r.status === 'cancelled' }"
                >
                  {{ formatRunError(r) }}
                </div>
                <div v-if="r.events_truncated" class="turn-truncated-hint">
                  本轮事件过多，部分过程事件已省略
                </div>
                <div v-if="r.status !== 'queued' && r.status !== 'running'" class="turn-footer">
                  <div class="turn-footer-status">本轮结束：{{ runFinishLabel(r.status) }}</div>
                  <div
                    v-if="
                      (r.stats?.input_tokens || r.input_tokens || 0) > 0 ||
                      (r.stats?.output_tokens || r.output_tokens || 0) > 0 ||
                      (r.stats?.cache_read_tokens || 0) > 0
                    "
                    class="turn-footer-metrics"
                  >
                    <span>
                      输入 {{ formatTokenNum(r.stats?.input_tokens ?? r.input_tokens ?? 0) }} / 输出
                      {{ formatTokenNum(r.stats?.output_tokens ?? r.output_tokens ?? 0) }} tokens
                    </span>
                    <template v-if="(r.stats?.cache_read_tokens || 0) > 0">
                      <span> · 缓存读取 {{ formatTokenNum(r.stats.cache_read_tokens) }} tokens</span>
                    </template>
                    <template v-if="(r.stats?.context_tokens || 0) > 0">
                      <span>
                        · 上下文 {{ formatTokenNum(r.stats.context_tokens) }} /
                        {{ formatTokenNum(r.stats.context_window || 1000000) }}（{{ r.stats.context_pct || 0 }}%）
                      </span>
                    </template>
                    <template v-if="(r.stats?.cost_usd || r.cost_usd || 0) > 0">
                      <span> · 费用 ~${{ Number(r.stats?.cost_usd ?? r.cost_usd ?? 0).toFixed(4) }}</span>
                    </template>
                  </div>
                  <div v-if="(r.stats?.context_pct || 0) >= 80" class="turn-ctx-warn">
                    当前上下文已占用 {{ r.stats.context_pct }}%，建议点击下方「压缩」释放上下文空间
                  </div>
                </div>
              </template>
            </div>
          </div>

          <a-empty v-if="!orderedRuns.length && !liveTurn" description="发送第一条指令开始 Claude 工程会话" />
        </div>

        <!-- 工具审批与 AskUserQuestion 确认区（位于底部输入框正上方） -->
        <div v-if="approvals.length" class="approvals-bar">
          <a-card
            v-for="a in approvals"
            :key="a.id"
            size="small"
            :title="a.tool_name === 'AskUserQuestion' ? '💬 Claude 向你提问（AskUserQuestion）' : `🔐 工具审批请求：${a.tool_name}`"
            style="margin-bottom: 8px; border-color: #d89614; background: #2b2111"
          >
            <template v-if="a.tool_name === 'AskUserQuestion' && Array.isArray(a.tool_input?.questions)">
              <div v-for="(q, qi) in a.tool_input.questions" :key="qi" style="margin-bottom: 8px">
                <div style="font-weight: 600; margin-bottom: 4px">{{ q.question }}</div>
                <a-radio-group
                  v-if="Array.isArray(q.options) && q.options.length"
                  v-model:value="askAnswers[a.id][q.question]"
                >
                  <a-radio v-for="(opt, oi) in q.options" :key="oi" :value="opt.label || opt">
                    {{ opt.label || opt }}
                  </a-radio>
                </a-radio-group>
                <a-input
                  v-model:value="askAnswers[a.id][q.question]"
                  size="small"
                  placeholder="或直接输入自定义回答"
                  style="margin-top: 4px"
                />
              </div>
              <a-space>
                <a-button type="primary" size="small" @click="handleDecideApproval(a, 'allow')">
                  <CheckOutlined /> 提交回答并继续
                </a-button>
                <a-button size="small" danger @click="handleDecideApproval(a, 'deny')">
                  <CloseOutlined /> 取消
                </a-button>
              </a-space>
            </template>
            <template v-else>
              <pre class="appr-input">{{ JSON.stringify(a.tool_input, null, 2) }}</pre>
              <a-space>
                <a-button type="primary" size="small" @click="handleDecideApproval(a, 'allow')">
                  <CheckOutlined /> 仅本次允许
                </a-button>
                <a-button size="small" @click="handleDecideApproval(a, 'allow_session')">本会话放行</a-button>
                <a-button size="small" danger @click="handleDecideApproval(a, 'deny')">
                  <CloseOutlined /> 拒绝
                </a-button>
              </a-space>
            </template>
          </a-card>
        </div>

        <!-- 底部输入区（支持 10MB 附件、粘贴截图、清除/压缩快捷指令、运行中追加提问） -->
        <div class="composer-wrap">
          <div v-if="isSessionBusy" class="composer-busy-tip">
            <template v-if="approvals.length">
              等待审批确认中 · 请先在上方处理审批，此时发送的消息会自动排队
            </template>
            <template v-else>
              正在执行中 · 发送会追加到当前执行；无法追加时自动排队
            </template>
          </div>
          <div v-if="pendingAttachments.length" class="attachment-pills">
            <div v-for="(att, ai) in pendingAttachments" :key="att.path" class="att-pill">
              <PaperClipOutlined />
              <span class="att-name" :title="att.path">{{ att.name }}</span>
              <span class="att-size">{{ formatFileSize(att.size) }}</span>
              <button class="att-del" title="移除附件" @click="removePendingAttachment(ai)">×</button>
            </div>
          </div>
          <div
            class="composer-box"
            :class="{ busy: canSteerNow, 'drag-over': composerDragOver }"
            @dragover="handleComposerDragOver"
            @dragleave="handleComposerDragLeave"
            @drop="handleComposerDrop"
          >
            <input
              ref="attachmentInputRef"
              type="file"
              multiple
              style="display: none"
              @change="onAttachmentInputChange"
            />
            <a-textarea
              ref="composerTextareaRef"
              v-model:value="promptText"
              class="composer-textarea"
              :auto-size="{ minRows: 2, maxRows: 6 }"
              :bordered="false"
              placeholder="描述你要 Claude Code 做的事...（Enter 发送，Shift+Enter 换行，支持粘贴/上传 ≤10MB 附件或从右侧文件栏插入路径）"
              @keydown="handleComposerKeydown"
              @paste="handleComposerPaste"
            />
            <div class="composer-actions">
              <div class="composer-left-tools">
                <a-tooltip title="上传附件（单个 ≤ 10MB，支持多选或直接粘贴图片）">
                  <button
                    class="composer-pill-btn icon-only"
                    :disabled="uploadingAttachment"
                    @click="triggerAttachmentPicker"
                  >
                    <PaperClipOutlined />
                  </button>
                </a-tooltip>
                <a-tooltip title="清空当前会话对话上下文（/clear）">
                  <button class="composer-pill-btn" :disabled="isSessionBusy" @click="handleQuickClear">清除</button>
                </a-tooltip>
                <a-tooltip title="压缩当前会话上下文（/compact）">
                  <button class="composer-pill-btn" @click="handleQuickCompact">压缩</button>
                </a-tooltip>
                <span v-if="uploadingAttachment" class="uploading-hint">正在上传附件...</span>
              </div>
              <div class="composer-right-tools">
                <a-button
                  v-if="isSessionBusy"
                  size="small"
                  danger
                  :loading="interrupting"
                  @click="handleInterrupt"
                >
                  ■ 停止
                </a-button>
                <a-button
                  type="primary"
                  size="small"
                  :disabled="!promptText.trim() && !pendingAttachments.length"
                  @click="handleSendPrompt()"
                >
                  <SendOutlined v-if="!canSteerNow" />
                  {{ canSteerNow ? '追加发送' : '发送' }}
                </a-button>
              </div>
            </div>
          </div>
        </div>
      </template>
      <a-empty v-else class="empty-state" description="请先选择或创建一个Claude 会话" />
    </div>

    <!-- 右栏：5-Tab 完整功能面板（概览 | 文件 | 队列 | 审批 | 设置） -->
    <div v-if="rightPanelOpen && activeSession" class="inspector-panel">
      <div class="inspector-tabs">
        <button class="itab" :class="{ active: rightTab === 'overview' }" @click="rightTab = 'overview'">概览</button>
        <button class="itab" :class="{ active: rightTab === 'files' }" @click="rightTab = 'files'">文件</button>
        <button class="itab" :class="{ active: rightTab === 'queue' }" @click="rightTab = 'queue'">
          队列
          <span v-if="queuedActiveCount" class="itab-badge">{{ queuedActiveCount }}</span>
        </button>
        <button class="itab" :class="{ active: rightTab === 'approvals' }" @click="rightTab = 'approvals'">
          审批
          <span v-if="approvals.length" class="itab-badge warn">{{ approvals.length }}</span>
        </button>
        <button class="itab" :class="{ active: rightTab === 'settings' }" @click="rightTab = 'settings'">设置</button>
        <button class="itab-close" title="收起面板" @click="rightPanelOpen = false">×</button>
      </div>

      <div class="inspector-body">
        <!-- Tab 1: 概览（对齐 ai-work 四卡布局：会话用量 / 本轮运行 / 运行环境 / 会话信息） -->
        <div v-if="rightTab === 'overview'" class="tab-pane overview-pane">
          <!-- 卡 1：会话用量 -->
          <div class="ov-card">
            <div class="ov-card-head">
              <span class="ov-card-title">会话用量</span>
              <span class="ov-card-sub">全部轮次</span>
            </div>
            <div class="ov-grid-2">
              <div class="ov-stat-box">
                <div class="ov-stat-label">总 Token 消耗</div>
                <div class="ov-stat-big">{{ formatTokenNum(sessionUsageStats.totalTokens) }}</div>
                <div class="ov-stat-sub">
                  输入 {{ formatTokenNum(sessionUsageStats.totalInput) }} · 输出
                  {{ formatTokenNum(sessionUsageStats.totalOutput) }}
                </div>
              </div>
              <div class="ov-stat-box">
                <div class="ov-stat-label">已运行轮数</div>
                <div class="ov-stat-big">{{ sessionUsageStats.runCount }}</div>
                <div class="ov-stat-sub">共 {{ sessionUsageStats.runCount }} 轮 · 排队 {{ queuedActiveCount }}</div>
              </div>
            </div>
            <div class="ov-grid-2" style="margin-top: 8px">
              <div class="ov-mini-box">
                <span class="ov-mini-label">缓存读取</span>
                <span class="ov-mini-val">{{ formatTokenNum(sessionUsageStats.cacheRead) }}</span>
              </div>
              <div class="ov-mini-box">
                <span class="ov-mini-label">缓存写入</span>
                <span class="ov-mini-val">{{ formatTokenNum(sessionUsageStats.cacheCreate) }}</span>
              </div>
              <div class="ov-mini-box">
                <span class="ov-mini-label">费用</span>
                <span class="ov-mini-val">
                  {{ sessionUsageStats.totalCost > 0 ? `~$${sessionUsageStats.totalCost.toFixed(4)}` : '未知' }}
                </span>
              </div>
              <div class="ov-mini-box">
                <span class="ov-mini-label">平均每轮</span>
                <span class="ov-mini-val">{{ formatTokenNum(sessionUsageStats.avgPerRun) }}</span>
              </div>
            </div>
            <div class="ov-status-pills">
              <span v-if="sessionUsageStats.completedCount > 0" class="ov-pill green">
                已完成 {{ sessionUsageStats.completedCount }}
              </span>
              <span v-if="sessionUsageStats.runningCount > 0" class="ov-pill blue">
                进行中 {{ sessionUsageStats.runningCount }}
              </span>
              <span v-if="sessionUsageStats.failedCount > 0" class="ov-pill red">
                失败 {{ sessionUsageStats.failedCount }}
              </span>
              <span v-if="sessionUsageStats.cancelledCount > 0" class="ov-pill amber">
                已中断 {{ sessionUsageStats.cancelledCount }}
              </span>
              <span v-if="!sessionUsageStats.runCount" class="ov-pill muted">暂无运行记录</span>
            </div>
            <div class="ov-ctx-row">
              <span class="ov-ctx-label">上下文占用</span>
              <span class="ov-ctx-val">
                {{ formatTokenNum(sessionUsageStats.ctxTokens) }} / {{ formatTokenNum(sessionUsageStats.ctxWindow) }} ·
                {{ sessionUsageStats.ctxPct }}%
              </span>
            </div>
            <div class="ov-progress-track">
              <div
                class="ov-progress-fill"
                :class="{ warn: sessionUsageStats.ctxPct >= 80, danger: sessionUsageStats.ctxPct >= 95 }"
                :style="{ width: `${Math.max(sessionUsageStats.ctxTokens > 0 ? 2 : 0, sessionUsageStats.ctxPct)}%` }"
              />
            </div>
          </div>

          <!-- 卡 2：本轮运行 -->
          <div class="ov-card">
            <div class="ov-card-head">
              <span class="ov-card-title">本轮运行</span>
              <span
                v-if="latestRun"
                class="ov-run-badge"
                :class="latestRun.status"
              >
                ● {{ runFinishLabel(latestRun.status) }} {{ formatDuration(latestRun.started_at, latestRun.finished_at) }}
              </span>
              <span v-else class="ov-card-sub">尚未运行</span>
            </div>
            <div class="ov-kv">
              <span class="ov-k">模型</span>
              <span class="ov-v">{{ activeSession.model || '默认模型' }}</span>
            </div>
            <div v-if="latestRun" class="ov-kv">
              <span class="ov-k">Run ID</span>
              <span class="ov-v mono ov-trunc" :title="latestRun.id">{{ latestRun.id }}</span>
              <button class="ov-copy-btn" @click="copyText(latestRun.id, 'Run ID')">复制</button>
            </div>
            <div class="ov-grid-2" style="margin-top: 8px">
              <div class="ov-stat-box compact">
                <div class="ov-stat-label">输入</div>
                <div class="ov-stat-med">
                  {{ formatTokenNum(latestRun?.stats?.input_tokens ?? latestRun?.input_tokens ?? 0) }} tokens
                </div>
              </div>
              <div class="ov-stat-box compact">
                <div class="ov-stat-label">输出</div>
                <div class="ov-stat-med">
                  {{ formatTokenNum(latestRun?.stats?.output_tokens ?? latestRun?.output_tokens ?? 0) }} tokens
                </div>
              </div>
              <div class="ov-stat-box compact">
                <div class="ov-stat-label">缓存读取</div>
                <div class="ov-stat-med">{{ formatTokenNum(latestRun?.stats?.cache_read_tokens ?? 0) }} tokens</div>
              </div>
              <div class="ov-stat-box compact">
                <div class="ov-stat-label">费用</div>
                <div class="ov-stat-med" :class="{ muted: !(latestRun?.stats?.cost_usd || latestRun?.cost_usd) }">
                  {{
                    (latestRun?.stats?.cost_usd || latestRun?.cost_usd)
                      ? `~$${Number(latestRun?.stats?.cost_usd ?? latestRun?.cost_usd).toFixed(4)}`
                      : '未知'
                  }}
                </div>
              </div>
            </div>
            <div class="ov-footnote">标记为「未知」的指标未被服务端上报，不代表 0。</div>
          </div>

          <!-- 卡 3：运行环境 -->
          <div class="ov-card">
            <div class="ov-card-head">
              <span class="ov-card-title">运行环境</span>
              <button class="ov-copy-btn" @click="activeSessionId && loadSessionDetails(activeSessionId, false)">
                刷新
              </button>
            </div>
            <div class="ov-kv">
              <span class="ov-k">服务器</span>
              <span class="ov-v ov-trunc">{{ activeServer?.server_name || activeSession.server_id }}</span>
              <button class="ov-copy-btn" @click="copyText(activeSession.server_id, '服务器 ID')">复制 ID</button>
            </div>
            <div class="ov-kv">
              <span class="ov-k">工作目录</span>
              <span class="ov-v mono ov-trunc" :title="activeSession.work_dir">{{ activeSession.work_dir }}</span>
              <button class="ov-copy-btn" @click="copyText(activeSession.work_dir, '工作目录')">复制</button>
            </div>
            <div class="ov-kv">
              <span class="ov-k">文件</span>
              <span class="ov-v muted-text">隔离工作空间</span>
              <button class="ov-copy-btn" @click="rightTab = 'files'">浏览会话文件</button>
            </div>
            <div class="ov-kv">
              <span class="ov-k">执行账号</span>
              <span class="ov-v mono">{{ activeSession.linux_user || '-' }}</span>
            </div>
            <div class="ov-kv">
              <span class="ov-k">权限模式</span>
              <span class="ov-v">{{ permLabel(activeSession.permission_mode) }}</span>
            </div>
            <div class="ov-kv">
              <span class="ov-k">模型</span>
              <span class="ov-v">{{ activeSession.model || '默认模型' }}</span>
            </div>
            <div class="ov-sub-section">
              <div class="ov-sub-title">仓库</div>
              <div v-if="activeSession.worktree_branch" class="ov-kv">
                <a-tag color="purple" size="small">{{ activeSession.worktree_branch }}</a-tag>
                <a-space v-if="activeSession.parent_session_id" size="small">
                  <button class="ov-copy-btn" @click="handleMergeCheck">冲突预检</button>
                  <button class="ov-copy-btn primary" @click="handleMergeWorktree">合并回主分支</button>
                </a-space>
              </div>
              <div v-else-if="activeSession.repo_url" class="ov-v mono ov-trunc" :title="activeSession.repo_url">
                {{ activeSession.repo_url }}
              </div>
              <div v-else class="ov-muted">当前目录不是 Git 仓库</div>
            </div>
          </div>

          <!-- 卡 4：会话信息 -->
          <div class="ov-card">
            <div class="ov-card-head">
              <span class="ov-card-title">会话信息</span>
            </div>
            <div class="ov-kv">
              <span class="ov-k">会话 ID</span>
              <span class="ov-v mono ov-trunc" :title="activeSession.id">{{ activeSession.id }}</span>
              <button class="ov-copy-btn" @click="copyText(activeSession.id, '会话 ID')">复制</button>
            </div>
            <div class="ov-kv">
              <span class="ov-k">创建时间</span>
              <span class="ov-v mono">{{ formatDateTimeShort(activeSession.created_at) }}</span>
            </div>
            <div class="ov-kv">
              <span class="ov-k">最近活跃</span>
              <span class="ov-v mono">{{ formatDateTimeShort(activeSession.last_active_at || activeSession.updated_at) }}</span>
            </div>
            <div class="ov-kv">
              <span class="ov-k">轮次</span>
              <span class="ov-v">已运行 {{ sessionUsageStats.runCount }} / 共 {{ sessionUsageStats.runCount }} 轮（排队 {{ queuedActiveCount }}）</span>
            </div>
          </div>

          <!-- 子会话列表（如有或顶层会话可新建） -->
          <div v-if="!activeSession.parent_session_id || childSessions.length" class="ov-card">
            <div class="ov-card-head">
              <span class="ov-card-title">子会话 / Worktree（{{ childSessions.length }}）</span>
              <button
                v-if="!activeSession.parent_session_id"
                class="ov-copy-btn"
                @click="openWorktreeModalFor(activeSession.id)"
              >
                + 新建
              </button>
            </div>
            <div v-if="!childSessions.length" class="ov-muted">暂无隔离分支子会话</div>
            <div
              v-for="c in childSessions"
              :key="c.id"
              class="mini-row clickable"
              @click="selectSession(c.id)"
            >
              <span><BranchesOutlined style="color: #9254de; margin-right: 4px" />{{ c.title }}</span>
              <a-tag size="small">{{ c.worktree_branch }}</a-tag>
            </div>
          </div>
        </div>

        <!-- Tab 2: 文件（复用可展开树形文件管理组件） -->
        <div v-else-if="rightTab === 'files'" class="tab-pane files-tab-pane">
          <HostFileTreePanel
            :server-id="activeSession.server_id"
            :home-dir="activeServer?.home_dir"
            :root-path="activeSession.work_dir || activeServer?.default_work_dir"
            :enable-insert="true"
            insert-label="插入路径到当前会话输入框"
            @insert-path="insertHostPathToComposer"
          />
        </div>

        <!-- Tab 3: 队列 -->
        <div v-else-if="rightTab === 'queue'" class="tab-pane">
          <div class="panel-card">
            <div class="card-heading-row">
              <span class="card-heading">待执行队列（{{ pendingQueueItems.length }}）</span>
              <a-button size="small" type="text" @click="loadSessionDetails(activeSession.id)">
                <template #icon><ReloadOutlined /></template>
              </a-button>
            </div>
            <div class="queue-add">
              <a-input-search
                v-model:value="enqueueText"
                size="small"
                placeholder="追加排队指令..."
                enter-button="入队"
                @search="handleSendPrompt(enqueueText)"
              />
            </div>
            <div v-if="!pendingQueueItems.length" class="muted-text" style="margin-top: 12px">当前无待执行排队任务</div>
            <div v-for="q in pendingQueueItems" :key="q.id" class="queue-item">
              <div class="queue-item-head">
                <a-tag size="small" color="gold">
                  {{ queueStatusLabel(q.status) }}
                </a-tag>
                <a-button
                  size="small"
                  type="text"
                  danger
                  @click="cancelQueueItem(q.id)"
                >
                  <template #icon><DeleteOutlined /></template>
                </a-button>
              </div>
              <div class="queue-prompt">{{ q.prompt }}</div>
            </div>

            <template v-if="historyQueueItems.length">
              <div class="card-heading-row" style="margin-top: 14px; padding-top: 10px; border-top: 1px solid #2a2f38">
                <span class="card-heading" style="opacity: 0.72; font-size: 12px">
                  历史已派发记录（{{ historyQueueItems.length }}）
                </span>
              </div>
              <div v-for="q in historyQueueItems" :key="q.id" class="queue-item" style="opacity: 0.72">
                <div class="queue-item-head">
                  <a-tag
                    size="small"
                    :color="q.status === 'done' ? 'green' : q.status === 'running' ? 'processing' : 'default'"
                  >
                    {{ queueStatusLabel(q.status) }}
                  </a-tag>
                </div>
                <div class="queue-prompt">{{ q.prompt }}</div>
              </div>
            </template>
          </div>
        </div>

        <!-- Tab 4: 审批 -->
        <div v-else-if="rightTab === 'approvals'" class="tab-pane">
          <div class="panel-card">
            <div class="card-heading-row">
              <span class="card-heading">待处理审批（{{ approvals.length }}）</span>
              <a-button size="small" type="text" @click="loadSessionDetails(activeSession.id)">
                <template #icon><ReloadOutlined /></template>
              </a-button>
            </div>
            <div v-if="!approvals.length" class="muted-text">当前无待审批的工具调用</div>
            <div v-for="a in approvals" :key="a.id" class="appr-mini-card">
              <div class="appr-mini-title">{{ a.tool_name }}</div>
              <pre class="appr-mini-json">{{ JSON.stringify(a.tool_input, null, 2) }}</pre>
              <a-space size="small">
                <a-button type="primary" size="small" @click="handleDecideApproval(a, 'allow')">允许</a-button>
                <a-button size="small" @click="handleDecideApproval(a, 'allow_session')">本会话放行</a-button>
                <a-button size="small" danger @click="handleDecideApproval(a, 'deny')">拒绝</a-button>
              </a-space>
            </div>
          </div>

          <div class="panel-card">
            <div class="card-heading">审批记录（{{ approvalHistory.length }}）</div>
            <div v-if="!approvalHistory.length" class="muted-text">暂无历史审批记录</div>
            <div v-for="h in approvalHistory" :key="h.id" class="mini-row">
              <span class="mono">{{ h.tool_name }}</span>
              <a-tag
                size="small"
                :color="h.status === 'allow' || h.status === 'allow_session' ? 'green' : h.status === 'deny' ? 'red' : 'gold'"
              >
                {{ h.status }}
              </a-tag>
            </div>
          </div>
        </div>

        <!-- Tab 5: 设置（对齐截图：工具权限 / 平台工具 / 项目配置 / 四源会话配置） -->
        <div v-else-if="rightTab === 'settings'" class="tab-pane">
          <!-- 1. 工具权限 -->
          <div class="panel-card">
            <div class="card-heading">工具权限</div>
            <div class="perm-status-row">
              <span>当前模式：</span>
              <a-tag :color="settingsForm.permission_mode === 'auto' ? 'green' : settingsForm.permission_mode === 'accept_edits' ? 'blue' : 'gold'">
                {{ permLabel(settingsForm.permission_mode) }}
              </a-tag>
            </div>
            <a-select
              v-model:value="settingsForm.permission_mode"
              size="small"
              style="width: 100%; margin: 8px 0"
              @change="saveSessionSettings()"
            >
              <a-select-option value="manual">逐项审批（安全默认）</a-select-option>
              <a-select-option value="accept_edits">自动改文件（仅 Bash 审批）</a-select-option>
              <a-select-option value="auto">全部免审批（自动放行）</a-select-option>
            </a-select>
            <a-button size="small" type="primary" ghost block @click="openPolicyModal">
              编辑完整策略
            </a-button>
          </div>

          <!-- 1.5 可写目录白名单（manual 模式下精准放行，Host Agent 本地 realpath 校验） -->
          <div class="panel-card">
            <div class="card-heading">可写目录白名单（manual 模式）</div>
            <div class="muted-text" style="margin-bottom: 8px">
              相对工作目录的子路径，白名单内文件修改自动放行（越界路径、软链逃逸与 Bash 命令仍严格审批；受管理员禁令硬约束）。
            </div>
            <div style="display: flex; gap: 6px; margin-bottom: 8px">
              <a-input
                v-model:value="newWritableDir"
                size="small"
                placeholder="如 docs 或 frontend/src/views"
                @press-enter="addWritableDir"
              />
              <a-button size="small" type="primary" :loading="savingWritableDirs" @click="addWritableDir">
                添加
              </a-button>
            </div>
            <div v-if="!writableDirsDraft.length" class="muted-text">未配置白名单（默认所有写操作均需审批）</div>
            <div v-else style="display: flex; flex-wrap: wrap; gap: 6px">
              <a-tag
                v-for="dir in writableDirsDraft"
                :key="dir"
                color="cyan"
                closable
                @close.prevent="removeWritableDir(dir)"
              >
                {{ dir }}
              </a-tag>
            </div>
          </div>

          <!-- 2. 平台工具（会话级可选：跟随全局 / 主直调 / 子委派） -->
          <div class="panel-card">
            <div class="card-heading">平台工具</div>
            <div class="kv-row" style="margin-bottom: 8px">
              <span class="muted-text">当前生效</span>
              <a-tag :color="effectiveCarrierMode === 'main' ? 'blue' : 'purple'" style="margin-right: 0">
                {{ effectiveCarrierMode === 'main' ? '主 Agent 直接调用' : '由 novadev 子 Agent 提供' }}
              </a-tag>
            </div>
            <a-segmented
              :value="settingsForm.mcp_carrier_mode"
              size="small"
              block
              :options="[
                { label: `跟随全局(${carrierMode === 'main' ? '主' : '子'})`, value: 'inherit' },
                { label: '主直调', value: 'main' },
                { label: '子委派', value: 'agent' },
              ]"
              @change="(v: any) => handleSessionCarrierModeChange(v)"
            />
            <div class="muted-text" style="margin-top: 6px">
              仅对当前会话生效；点下方「重新加载生效」或下一轮自动应用。
            </div>
          </div>

          <!-- 3. 项目配置 -->
          <div class="panel-card">
            <div class="card-heading">项目配置</div>
            <div class="kv-row">
              <span>挂载项目 .claude</span>
              <a-tag :color="settingsForm.project_config_mode === 'default' ? 'green' : 'default'" style="margin-right: 0">
                {{ settingsForm.project_config_mode === 'default' ? '已开启' : '未开启' }}
              </a-tag>
            </div>
            <div class="kv-row">
              <span>已加载</span>
              <span>
                技能 {{ projectLoadedStats.skills }} · agents {{ projectLoadedStats.agents }} · commands {{ projectLoadedStats.commands }}
              </span>
            </div>
            <div class="kv-row">
              <span>已跳过</span>
              <span>安全策略拦截 {{ strippedWarnings.length }} 项</span>
            </div>
            <div v-if="projectSubdirClaudeMd > 0" class="kv-row">
              <span>子目录 CLAUDE.md</span>
              <span>{{ projectSubdirClaudeMd }} 个</span>
            </div>
            <div v-if="strippedWarnings.length" class="warn-box">
              <div class="warn-title">已拦截高危项目配置 {{ strippedWarnings.length }} 项</div>
              <div v-for="(w, i) in strippedWarnings.slice(0, 4)" :key="i" class="warn-line">· {{ w }}</div>
            </div>
            <div v-if="projectLoadFailures.length" class="warn-box">
              <div class="warn-title">加载失败 {{ projectLoadFailures.length }} 条</div>
              <div v-for="(f, i) in projectLoadFailures.slice(0, 3)" :key="i" class="warn-line">· {{ f }}</div>
              <div v-if="projectLoadFailures.length > 3" class="warn-line">等 {{ projectLoadFailures.length - 3 }} 条</div>
            </div>
            <a-space style="margin-top: 8px" wrap>
              <a-button
                size="small"
                @click="saveSessionSettings({ project_config_mode: settingsForm.project_config_mode === 'default' ? 'off' : 'default' })"
              >
                {{ settingsForm.project_config_mode === 'default' ? '关闭挂载' : '开启挂载' }}
              </a-button>
              <a-button size="small" :loading="configLoading" @click="loadConfigCatalog(activeSession.id)">
                重载项目配置
              </a-button>
            </a-space>
          </div>

          <!-- 4. 会话配置（四源 Skill / Agent / Command + 子会话默认模板 + 专属指令） -->
          <div class="panel-card">
            <div class="card-heading">
              <span>会话配置</span>
              <a-tag v-if="configDirty" color="orange" size="small" style="margin-left: 6px">有未保存修改</a-tag>
            </div>
            <div class="muted-text" style="margin-bottom: 8px">
              按会话选择要挂载的技能、Agent、命令与专属指令：平台能力 + 团队/我的配置。选择只在当前会话生效，不影响其他会话。
            </div>
            <a-spin :spinning="configLoading">
              <a-collapse v-model:activeKey="settingsCollapseKeys" ghost class="settings-collapse">
                <a-collapse-panel key="child_tpl" header="子会话默认模板（Worktree 继承）">
                  <div class="child-tpl-box">
                    <div class="tpl-row">
                      <span>子会话权限</span>
                      <a-select v-model:value="settingsForm.child_default_config.permission_mode" size="small" style="width: 120px" @change="configDirty = true">
                        <a-select-option value="">继承父会话</a-select-option>
                        <a-select-option value="manual">逐项审批</a-select-option>
                        <a-select-option value="accept_edits">自动改文件</a-select-option>
                        <a-select-option value="auto">全部免审批</a-select-option>
                      </a-select>
                    </div>
                    <div class="tpl-row">
                      <span>子会话工具载体</span>
                      <a-select v-model:value="settingsForm.child_default_config.mcp_carrier_mode" size="small" style="width: 120px" @change="configDirty = true">
                        <a-select-option value="inherit">跟随全局</a-select-option>
                        <a-select-option value="main">主 Agent 直调</a-select-option>
                        <a-select-option value="agent">子 Agent 委派</a-select-option>
                      </a-select>
                    </div>
                  </div>
                </a-collapse-panel>

                <a-collapse-panel key="skills">
                  <template #header>
                    <span>技能</span>
                    <a-tag size="small" style="margin-left: 6px">
                      {{ configSelectedCountByCat.skills }} / {{ groupedConfigCatalog.skills.length }}
                    </a-tag>
                  </template>
                  <div v-if="groupedConfigCatalog.skills.length" class="cfg-actions-bar">
                    <a-button type="link" size="small" style="padding: 0" @click="selectAllInCategory('skills', true)">全选</a-button>
                    <a-button type="link" size="small" style="padding: 0" @click="selectAllInCategory('skills', false)">清空</a-button>
                  </div>
                  <div v-for="item in groupedConfigCatalog.skills" :key="item._key" class="cfg-check-row">
                    <a-checkbox
                      :checked="selectedConfigKeys.includes(item._key)"
                      @change="(e: any) => toggleConfigKey(item._key, e.target.checked)"
                    >
                      <span class="cfg-name">{{ item.name }}</span>
                      <a-tag size="small" style="margin-left: 4px">{{ sourceLabel(item.source) }}</a-tag>
                    </a-checkbox>
                    <div v-if="item.desc" class="cfg-desc">{{ item.desc }}</div>
                  </div>
                  <div v-if="!groupedConfigCatalog.skills.length" class="muted-text">暂无可选技能</div>
                </a-collapse-panel>

                <a-collapse-panel key="agents">
                  <template #header>
                    <span>Agent</span>
                    <a-tag size="small" style="margin-left: 6px">
                      {{ configSelectedCountByCat.agents }} / {{ groupedConfigCatalog.agents.length }}
                    </a-tag>
                  </template>
                  <div v-if="groupedConfigCatalog.agents.length" class="cfg-actions-bar">
                    <a-button type="link" size="small" style="padding: 0" @click="selectAllInCategory('agents', true)">全选</a-button>
                    <a-button type="link" size="small" style="padding: 0" @click="selectAllInCategory('agents', false)">清空</a-button>
                  </div>
                  <div v-for="item in groupedConfigCatalog.agents" :key="item._key" class="cfg-check-row">
                    <a-checkbox
                      :checked="selectedConfigKeys.includes(item._key)"
                      @change="(e: any) => toggleConfigKey(item._key, e.target.checked)"
                    >
                      <span class="cfg-name">{{ item.name }}</span>
                      <a-tag size="small" style="margin-left: 4px">{{ sourceLabel(item.source) }}</a-tag>
                    </a-checkbox>
                    <div v-if="item.desc" class="cfg-desc">{{ item.desc }}</div>
                  </div>
                  <div v-if="!groupedConfigCatalog.agents.length" class="muted-text">暂无可选 Agent</div>
                </a-collapse-panel>

                <a-collapse-panel key="commands">
                  <template #header>
                    <span>命令</span>
                    <a-tag size="small" style="margin-left: 6px">
                      {{ configSelectedCountByCat.commands }} / {{ groupedConfigCatalog.commands.length }}
                    </a-tag>
                  </template>
                  <div v-for="item in groupedConfigCatalog.commands" :key="item._key" class="cfg-check-row">
                    <a-checkbox
                      :checked="selectedConfigKeys.includes(item._key)"
                      @change="(e: any) => toggleConfigKey(item._key, e.target.checked)"
                    >
                      <span class="cfg-name">{{ item.name }}</span>
                      <a-tag size="small" style="margin-left: 4px">{{ sourceLabel(item.source) }}</a-tag>
                    </a-checkbox>
                  </div>
                  <div v-if="!groupedConfigCatalog.commands.length" class="muted-text">暂无可选命令</div>
                </a-collapse-panel>

                <a-collapse-panel key="custom_instr" header="本会话专属指令（可选）">
                  <a-textarea
                    v-model:value="settingsForm.custom_instructions"
                    :rows="4"
                    placeholder="填写仅对当前会话生效的特别规范或上下文，例如：所有改动必须补齐 pytest 单测并输出覆盖率..."
                    @change="configDirty = true"
                  />
                </a-collapse-panel>
              </a-collapse>

              <div class="cfg-save-bar">
                <a-button
                  size="small"
                  type="primary"
                  :loading="savingConfigBundle"
                  @click="saveSessionConfigBundle(false)"
                >
                  保存配置
                </a-button>
                <a-button
                  size="small"
                  :loading="reloadingSessionCli"
                  @click="saveSessionConfigBundle(true)"
                >
                  重新加载生效
                </a-button>
              </div>
              <div class="muted-text" style="margin-top: 6px">
                保存后下一轮对话生效；运行中的本轮不受影响。点「重新加载生效」可立即重建 CLI 进程。
              </div>
            </a-spin>
          </div>

          <!-- 5. 会话共享 -->
          <div class="panel-card">
            <div class="card-heading">会话共享</div>
            <div class="muted-text" style="margin-bottom: 8px">
              把这条会话共享给指定同事（仅查看或协同操作）。
            </div>
            <a-button size="small" type="primary" ghost @click="openShareModal">管理分享</a-button>
          </div>

          <!-- 6. 模型与基础设置 -->
          <div class="panel-card">
            <div class="card-heading">基础参数</div>
            <a-form layout="vertical" size="small">
              <a-form-item label="会话标题" style="margin-bottom: 8px">
                <a-input v-model:value="settingsForm.title" />
              </a-form-item>
              <a-form-item label="模型（留空走网关默认）" style="margin-bottom: 8px">
                <a-input v-model:value="settingsForm.model" placeholder="例如 gemini-3.5-flash-lite" />
              </a-form-item>
              <a-button size="small" type="primary" :loading="savingSettings" block @click="saveSessionSettings()">
                保存基础参数
              </a-button>
            </a-form>
          </div>
        </div>
      </div>
    </div>

    <!-- 新建会话弹窗 -->
    <a-modal v-model:open="createModalOpen" title="新建Claude 会话" @ok="handleCreateSession">
      <a-form layout="vertical">
        <a-form-item required>
          <template #label>
            <div style="display: flex; align-items: center; justify-content: space-between; width: 100%; gap: 12px">
              <span>执行服务器</span>
              <a-button type="link" size="small" style="padding: 0; height: auto" @click="router.push('/ai/my-servers')">
                管理我的服务器 →
              </a-button>
            </div>
          </template>
          <a-select v-model:value="createForm.server_id" placeholder="选择全局或个人专属执行服务器">
            <a-select-option v-for="srv in servers" :key="srv.server_id" :value="srv.server_id">
              {{ srv.online ? '🟢' : '🔴' }} [{{ srv.access_role === 'shared' ? '授权' : srv.scope === 'personal' ? '个人' : '全局' }}] {{ srv.server_name }}（{{ srv.linux_username || '待开通' }}）
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="会话标题">
          <a-input v-model:value="createForm.title" />
        </a-form-item>
        <a-form-item label="工作目录（默认个人主目录）">
          <a-input v-model:value="createForm.work_dir" />
        </a-form-item>
        <a-form-item label="工具权限模式">
          <a-select v-model:value="createForm.permission_mode">
            <a-select-option value="manual">逐项审批（manual）</a-select-option>
            <a-select-option value="accept_edits">自动改文件（accept_edits）</a-select-option>
            <a-select-option value="auto">全部免审批（auto）</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="挂载项目 .claude">
          <a-select v-model:value="createForm.project_config_mode">
            <a-select-option value="off">关闭</a-select-option>
            <a-select-option value="default">开启（安全剥离 hooks/MCP/permissions）</a-select-option>
          </a-select>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 新建 Worktree 弹窗 -->
    <a-modal v-model:open="worktreeModalOpen" title="创建 Worktree 隔离分支（单父最多 4 路）" @ok="handleCreateWorktree">
      <a-form layout="vertical">
        <a-form-item label="分支短名（如 fix-login）" required>
          <a-input v-model:value="worktreeForm.slug" />
        </a-form-item>
        <a-form-item label="子会话标题">
          <a-input v-model:value="worktreeForm.title" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 会话分享弹窗 -->
    <a-modal v-model:open="shareModalOpen" title="会话分享（只读 / 协同操作）" :footer="null">
      <a-space style="margin-bottom: 12px; width: 100%">
        <a-input v-model:value="shareForm.shared_with_user_id" placeholder="目标用户 UUID" style="width: 240px" />
        <a-select v-model:value="shareForm.permission" style="width: 110px">
          <a-select-option value="view">仅查看</a-select-option>
          <a-select-option value="operate">可操作</a-select-option>
        </a-select>
        <a-button type="primary" @click="handleAddShare">分享</a-button>
      </a-space>
      <a-list :data-source="shares" size="small" bordered>
        <template #renderItem="{ item }">
          <a-list-item>
            <span>{{ item.shared_with_user_id }}（{{ item.permission }}）</span>
            <template #actions>
              <a-button type="link" danger size="small" @click="handleRevokeShare(item.id)">撤销</a-button>
            </template>
          </a-list-item>
        </template>
      </a-list>
    </a-modal>

    <!-- 重命名弹窗 -->
    <a-modal
      v-model:open="renameModalOpen"
      title="重命名会话"
      ok-text="保存"
      cancel-text="取消"
      @ok="handleSubmitRename"
    >
      <a-input
        v-model:value="renameTitle"
        placeholder="输入新的会话标题"
        :maxlength="200"
        @press-enter="handleSubmitRename"
      />
    </a-modal>

    <!-- 完整策略弹窗 -->
    <a-modal v-model:open="policyModalOpen" title="工具与 Bash 拦截策略概览" :footer="null" width="640px">
      <a-alert
        type="info"
        show-icon
        style="margin-bottom: 12px"
        message="平台内置硬禁止高危 Bash 前缀（rm -rf /、mkfs、shutdown 等）不可被任何会话绕过；用户级精细策略可在「治理与审批」模块配置。"
      />
      <a-list :data-source="userPolicies" size="small" bordered>
        <template #renderItem="{ item }">
          <a-list-item>
            <div>
              <strong>用户 {{ item.user_id?.slice(0, 8) }}</strong> · 权限上限：
              <a-tag size="small">{{ item.permission_mode_max }}</a-tag>
            </div>
          </a-list-item>
        </template>
        <template #empty>暂无额外自定义策略，使用平台默认安全基线</template>
      </a-list>
    </a-modal>
  </div>
</template>

<style scoped>
.claude-layout {
  display: flex;
  height: calc(100vh - 104px);
  background: #141414;
  color: rgba(255, 255, 255, 0.85);
  border-radius: 8px;
  border: 1px solid #303030;
  overflow: hidden;
}
.session-sidebar {
  width: 248px;
  background: #1a1a1a;
  border-right: 1px solid #303030;
  padding: 10px;
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
}
.sidebar-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.sidebar-heading {
  font-weight: 600;
  font-size: 14px;
}
.filter-pills {
  display: flex;
  gap: 4px;
  margin-top: 8px;
}
.pill {
  flex: 1;
  border: 1px solid #303030;
  background: #141414;
  color: rgba(255, 255, 255, 0.65);
  font-size: 12px;
  padding: 2px 6px;
  border-radius: 12px;
  cursor: pointer;
}
.pill.active {
  background: #111b26;
  border-color: #177ddc;
  color: #fff;
}
.session-list {
  flex: 1;
  overflow-y: auto;
  margin-top: 10px;
}
.sess-card {
  padding: 9px 10px;
  border-radius: 6px;
  cursor: pointer;
  margin-bottom: 6px;
  border: 1px solid transparent;
}
.sess-card.child {
  margin-left: 12px;
  border-left: 2px solid #9254de;
}
.sess-card:hover {
  background: #262626;
}
.sess-card.active {
  background: #111b26;
  border-color: #177ddc;
}
.sess-title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-bottom: 4px;
}
.sess-title {
  font-weight: 500;
  font-size: 13px;
  min-width: 0;
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sess-more-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: 4px;
  border: none;
  background: transparent;
  color: rgba(255, 255, 255, 0.55);
  cursor: pointer;
  flex-shrink: 0;
  opacity: 0.55;
  transition: opacity 0.15s, background 0.15s, color 0.15s;
}
.sess-card:hover .sess-more-btn,
.sess-card.active .sess-more-btn {
  opacity: 1;
}
.sess-more-btn:hover {
  background: rgba(255, 255, 255, 0.12);
  color: #fff;
}
.sess-meta {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}
.sess-perm {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.45);
}
.session-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  padding: 12px 14px;
  overflow: hidden;
}
.toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  padding-bottom: 10px;
  border-bottom: 1px solid #303030;
  margin-bottom: 10px;
}
.toolbar-info {
  min-width: 0;
  flex: 1;
}
.toolbar-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
}
.toolbar-sub {
  margin-top: 3px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.toolbar-sub .sep {
  margin: 0 5px;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.stream-console {
  flex: 1;
  overflow-y: auto;
  background: #141414;
  border: 1px solid #262626;
  border-radius: 6px;
  padding: 12px;
  margin-bottom: 10px;
}
.run-card {
  margin-bottom: 8px;
  background: #1f1f1f;
  border-color: #303030;
}
.run-prompt {
  margin-bottom: 6px;
}
.agent-tabs-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 7px 14px;
  background: #12171e;
  border-bottom: 1px solid #262c36;
}

.agent-tab-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 10px;
  border-radius: 14px;
  border: 1px solid #30363d;
  background: #161b22;
  color: #c9d1d9;
  font-size: 12px;
  cursor: pointer;
}

.agent-tab-pill.active {
  border-color: #2ea08f;
  background: rgba(46, 160, 143, 0.16);
  color: #e6edf3;
  font-weight: 600;
}

.tab-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #2ea08f;
}

.tab-dot.running {
  background: #58a6ff;
  box-shadow: 0 0 6px #58a6ff;
}

.tab-dot.failed {
  background: #f85149;
}

.tab-dot.done {
  background: #52c41a;
}

.agent-tab-done-badge {
  font-size: 11.5px;
  color: #8b949e;
  padding: 2px 8px;
  border-radius: 12px;
  background: rgba(110, 118, 129, 0.16);
}

.subagent-off-hint {
  font-size: 11.5px;
  color: #8b949e;
  margin-left: auto;
}

.subagent-detail-pane {
  flex: 1;
  overflow-y: auto;
  padding: 14px 18px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.subagent-detail-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.subagent-head-left {
  display: flex;
  align-items: center;
  gap: 8px;
}

.subagent-desc-box {
  padding: 8px 12px;
  border-radius: 6px;
  background: rgba(22, 27, 34, 0.9);
  border: 1px solid #30363d;
  color: #c9d1d9;
  font-size: 13px;
}

.subagent-steps-box,
.subagent-output-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.subagent-step-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 8px;
  border-radius: 5px;
  background: #161b22;
  font-size: 12px;
}

.approvals-bar {
  flex-shrink: 0;
  max-height: 240px;
  overflow-y: auto;
  margin-bottom: 8px;
}
.event-line pre,
.run-result,
.appr-input {
  white-space: pre-wrap;
  word-break: break-word;
  margin: 0 0 8px 0;
  font-size: 12px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.appr-input {
  max-height: 110px;
  overflow-y: auto;
  background: #1a1a1a;
  padding: 6px 8px;
  border-radius: 4px;
}
.chat-turn {
  margin-bottom: 18px;
  padding-bottom: 14px;
  border-bottom: 1px solid #262626;
}
.turn-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
}
.turn-round {
  color: rgba(255, 255, 255, 0.72);
  font-weight: 500;
}
.user-bubble {
  background: #23272e;
  border: 1px solid #30363d;
  border-radius: 8px;
  padding: 10px 14px;
  margin-bottom: 10px;
  white-space: pre-wrap;
  word-break: break-word;
  color: rgba(255, 255, 255, 0.92);
  font-size: 13.5px;
  line-height: 1.6;
}
.assistant-turn {
  padding-left: 2px;
}
.work-log-box {
  margin-bottom: 10px;
  border: 1px solid #2c2c2c;
  background: #181818;
  border-radius: 8px;
  overflow: hidden;
}
.work-log-toggle {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 6px;
  text-align: left;
  background: transparent;
  border: none;
  color: rgba(255, 255, 255, 0.78);
  padding: 8px 12px;
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
}
.work-log-toggle:hover {
  background: #222222;
  color: #fff;
}
.work-caret {
  color: rgba(255, 255, 255, 0.45);
  font-size: 11px;
  width: 12px;
  display: inline-block;
  flex-shrink: 0;
}
.work-summary-text {
  color: rgba(255, 255, 255, 0.85);
}
.work-log-body {
  padding: 6px 12px 10px 18px;
  border-top: 1px solid #262626;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.work-sub-toggle {
  width: 100%;
  display: flex;
  align-items: baseline;
  gap: 6px;
  text-align: left;
  background: transparent;
  border: none;
  padding: 3px 4px;
  border-radius: 4px;
  color: rgba(255, 255, 255, 0.62);
  font-size: 12px;
  cursor: pointer;
}
.work-sub-toggle:hover {
  background: rgba(255, 255, 255, 0.05);
  color: rgba(255, 255, 255, 0.9);
}
.work-tool-row {
  border-left: 2px solid #3a3a3a;
  padding-left: 10px;
  margin-left: 4px;
}
.work-tool-toggle {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.tool-name {
  color: rgba(255, 255, 255, 0.92);
  font-weight: 600;
  flex-shrink: 0;
}
.tool-input {
  color: rgba(255, 255, 255, 0.5);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
  min-width: 0;
}
.work-thinking-detail {
  margin: 4px 0 4px 18px;
  padding: 8px 10px;
  border-left: 2px solid #383838;
  background: #141414;
  border-radius: 4px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.6);
  white-space: pre-wrap;
  word-break: break-word;
  line-height: 1.55;
}
.work-tool-detail {
  margin: 4px 0 4px 14px;
  padding: 8px 10px;
  background: #141414;
  border: 1px solid #262626;
  border-radius: 6px;
}
.work-detail-label {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.48);
  margin-bottom: 4px;
}
.work-detail-label.err {
  color: #ff7875;
}
.work-detail-pre {
  margin: 0 0 8px 0;
  padding: 6px 8px;
  background: #0f0f0f;
  border-radius: 4px;
  font-size: 11.5px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: rgba(255, 255, 255, 0.78);
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 220px;
  overflow-y: auto;
}
.work-detail-pre:last-child {
  margin-bottom: 0;
}
.work-detail-pre.err {
  color: #ff7875;
  border: 1px solid rgba(255, 77, 79, 0.35);
}
.thinking-step {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
  white-space: pre-wrap;
  border-left: 2px solid #434343;
  padding-left: 8px;
}
.thinking-hint {
  font-size: 12.5px;
  color: rgba(255, 255, 255, 0.45);
  font-style: italic;
}
.turn-error-box {
  margin-top: 6px;
  padding: 10px 14px;
  border-radius: 8px;
  border: 1px solid rgba(255, 77, 79, 0.45);
  background: rgba(255, 77, 79, 0.1);
  color: #ff7875;
  font-size: 13px;
  line-height: 1.5;
}
.turn-error-box.cancelled {
  border-color: rgba(250, 173, 20, 0.45);
  background: rgba(250, 173, 20, 0.08);
  color: #ffc53d;
}
.md-body {
  font-size: 13.5px;
  line-height: 1.7;
  color: rgba(255, 255, 255, 0.88);
  word-break: break-word;
}
.md-body :deep(pre) {
  background: #0d1117;
  border: 1px solid #30363d;
  border-radius: 6px;
  padding: 10px 12px;
  overflow-x: auto;
  font-size: 12.5px;
}
.md-body :deep(code) {
  background: #262626;
  padding: 1px 5px;
  border-radius: 4px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12.5px;
}
.md-body :deep(pre code) {
  background: transparent;
  padding: 0;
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
  text-align: left;
}
.md-body :deep(th) {
  background: #1f1f1f;
}
.md-body :deep(p) {
  margin-bottom: 8px;
}
.md-body :deep(ul),
.md-body :deep(ol) {
  padding-left: 20px;
  margin-bottom: 8px;
}
.steer-bubble {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin: -4px 0 10px 0;
  padding: 7px 12px;
  border-left: 3px solid #3fb950;
  background: rgba(63, 185, 80, 0.08);
  border-radius: 0 6px 6px 0;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.88);
  white-space: pre-wrap;
  word-break: break-word;
}
.steer-badge {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 10px;
  background: rgba(63, 185, 80, 0.2);
  color: #56d364;
  flex-shrink: 0;
}
.steer-text {
  flex: 1;
  min-width: 0;
}
.turn-truncated-hint {
  margin-top: 8px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.45);
}
.turn-footer {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed #262626;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.45);
  line-height: 1.65;
}
.turn-footer-status {
  color: rgba(255, 255, 255, 0.55);
}
.turn-footer-metrics {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.42);
}
.turn-ctx-warn {
  margin-top: 4px;
  font-size: 12px;
  color: #faad14;
}
.composer-wrap {
  flex-shrink: 0;
}
.composer-busy-tip {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.52);
  margin-bottom: 6px;
  padding-left: 2px;
}
.attachment-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 6px;
}
.att-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 8px;
  border-radius: 6px;
  background: #1f242c;
  border: 1px solid #30363d;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.82);
  max-width: 260px;
}
.att-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.att-size {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.45);
  flex-shrink: 0;
}
.att-del {
  border: none;
  background: transparent;
  color: rgba(255, 255, 255, 0.5);
  cursor: pointer;
  padding: 0 2px;
  line-height: 1;
}
.att-del:hover {
  color: #ff7875;
}
.composer-box {
  background: #181a1f;
  border: 1px solid #30363d;
  border-radius: 10px;
  padding: 8px 10px 8px 10px;
  transition: border-color 0.2s;
}
.composer-box:focus-within {
  border-color: #177ddc;
}
.composer-box.busy {
  border-color: #2ea043;
}
.composer-box.drag-over {
  border-color: #52c41a;
  box-shadow: 0 0 0 2px rgba(82, 196, 26, 0.22);
  background: #18221b;
}
.composer-textarea {
  background: transparent !important;
  color: rgba(255, 255, 255, 0.9) !important;
  padding: 2px 2px !important;
  resize: none;
}
.composer-actions {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 6px;
  gap: 8px;
}
.composer-left-tools,
.composer-right-tools {
  display: flex;
  align-items: center;
  gap: 6px;
}
.composer-pill-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 26px;
  padding: 0 10px;
  border-radius: 13px;
  border: 1px solid #30363d;
  background: #21242b;
  color: rgba(255, 255, 255, 0.78);
  font-size: 12px;
  cursor: pointer;
  transition: background 0.15s, color 0.15s, border-color 0.15s;
}
.composer-pill-btn.icon-only {
  width: 28px;
  padding: 0;
}
.composer-pill-btn:hover:not(:disabled) {
  background: #2d323c;
  border-color: #484f58;
  color: #fff;
}
.composer-pill-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}
.uploading-hint {
  font-size: 12px;
  color: #58a6ff;
}
.empty-state {
  margin: auto;
}

/* 右侧 5-Tab 面板 */
.inspector-panel {
  width: 356px;
  background: #141414;
  border-left: 1px solid #262626;
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
  overflow: hidden;
}
.itab-close {
  border: none;
  background: transparent;
  color: rgba(255, 255, 255, 0.45);
  font-size: 16px;
  padding: 0 8px;
  cursor: pointer;
  line-height: 1;
}
.itab-close:hover {
  color: #fff;
}
.overview-pane {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.ov-card {
  background: #1a1b1e;
  border: 1px solid #2a2c32;
  border-radius: 10px;
  padding: 12px;
}
.ov-card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 10px;
}
.ov-card-title {
  font-size: 13px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.9);
}
.ov-card-sub {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.42);
}
.ov-grid-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
.ov-stat-box {
  background: #121316;
  border: 1px solid #24262b;
  border-radius: 8px;
  padding: 10px;
}
.ov-stat-box.compact {
  padding: 8px 10px;
}
.ov-stat-label {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.5);
  margin-bottom: 4px;
}
.ov-stat-big {
  font-size: 20px;
  font-weight: 700;
  color: #fff;
  line-height: 1.25;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.ov-stat-med {
  font-size: 13px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.88);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.ov-stat-med.muted {
  color: rgba(255, 255, 255, 0.42);
  font-weight: 400;
}
.ov-stat-sub {
  margin-top: 4px;
  font-size: 11px;
  color: rgba(255, 255, 255, 0.45);
}
.ov-mini-box {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
  background: #121316;
  border: 1px solid #24262b;
  border-radius: 7px;
  padding: 7px 9px;
}
.ov-mini-label {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.5);
  flex-shrink: 0;
}
.ov-mini-val {
  font-size: 12.5px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.88);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ov-status-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}
.ov-pill {
  font-size: 11.5px;
  padding: 2px 9px;
  border-radius: 12px;
  border: 1px solid #30363d;
}
.ov-pill.green {
  color: #56d364;
  border-color: rgba(63, 185, 80, 0.55);
  background: rgba(63, 185, 80, 0.1);
}
.ov-pill.blue {
  color: #58a6ff;
  border-color: rgba(88, 166, 255, 0.55);
  background: rgba(88, 166, 255, 0.1);
}
.ov-pill.red {
  color: #ff7875;
  border-color: rgba(255, 120, 117, 0.55);
  background: rgba(255, 120, 117, 0.1);
}
.ov-pill.amber {
  color: #ffc53d;
  border-color: rgba(250, 173, 20, 0.55);
  background: rgba(250, 173, 20, 0.1);
}
.ov-pill.muted {
  color: rgba(255, 255, 255, 0.45);
}
.ov-ctx-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 10px;
  margin-bottom: 5px;
  font-size: 12px;
}
.ov-ctx-label {
  color: rgba(255, 255, 255, 0.55);
}
.ov-ctx-val {
  color: #58a6ff;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11.5px;
}
.ov-progress-track {
  height: 4px;
  border-radius: 2px;
  background: #262930;
  overflow: hidden;
}
.ov-progress-fill {
  height: 100%;
  background: #388bfd;
  border-radius: 2px;
  transition: width 0.25s ease;
}
.ov-progress-fill.warn {
  background: #faad14;
}
.ov-progress-fill.danger {
  background: #ff4d4f;
}
.ov-run-badge {
  font-size: 11.5px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: rgba(255, 255, 255, 0.55);
}
.ov-run-badge.completed {
  color: #56d364;
}
.ov-run-badge.running {
  color: #58a6ff;
}
.ov-run-badge.failed {
  color: #ff7875;
}
.ov-run-badge.cancelled {
  color: #ffc53d;
}
.ov-kv {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  padding: 4px 0;
}
.ov-k {
  color: rgba(255, 255, 255, 0.48);
  width: 56px;
  flex-shrink: 0;
}
.ov-v {
  color: rgba(255, 255, 255, 0.88);
  flex: 1;
  min-width: 0;
}
.ov-trunc {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ov-copy-btn {
  border: 1px solid #30363d;
  background: #22242a;
  color: rgba(255, 255, 255, 0.72);
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 5px;
  cursor: pointer;
  flex-shrink: 0;
  transition: background 0.15s, color 0.15s;
}
.ov-copy-btn:hover {
  background: #2f333d;
  color: #fff;
}
.ov-copy-btn.primary {
  border-color: #177ddc;
  background: rgba(23, 125, 220, 0.2);
  color: #69b1ff;
}
.ov-footnote {
  margin-top: 8px;
  font-size: 11px;
  color: rgba(255, 255, 255, 0.38);
}
.ov-sub-section {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid #26282e;
}
.ov-sub-title {
  font-size: 12px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.75);
  margin-bottom: 4px;
}
.ov-muted {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.42);
}
.inspector-tabs {
  display: flex;
  align-items: center;
  border-bottom: 1px solid #303030;
  padding: 0 8px;
  height: 42px;
  gap: 2px;
}
.itab {
  flex: 1;
  height: 100%;
  background: transparent;
  border: none;
  border-bottom: 2px solid transparent;
  color: rgba(255, 255, 255, 0.58);
  font-size: 12.5px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
}
.itab:hover {
  color: rgba(255, 255, 255, 0.9);
}
.itab.active {
  color: #fff;
  border-bottom-color: #52c41a;
  font-weight: 500;
}
.itab-badge {
  background: #177ddc;
  color: #fff;
  font-size: 10px;
  line-height: 14px;
  padding: 0 5px;
  border-radius: 8px;
}
.itab-badge.warn {
  background: #d89614;
}
.inspector-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 10px;
}
.tab-pane {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.files-tab-pane {
  height: 100%;
}
.panel-card {
  background: #141414;
  border: 1px solid #303030;
  border-radius: 8px;
  padding: 10px 12px;
}
.card-heading {
  font-weight: 600;
  font-size: 13px;
  margin-bottom: 8px;
}
.card-heading-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
}
.card-heading-row .card-heading {
  margin-bottom: 0;
}
.kv-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  padding: 4px 0;
  color: rgba(255, 255, 255, 0.78);
}
.kv-row > span:first-child {
  color: rgba(255, 255, 255, 0.48);
  flex-shrink: 0;
}
.kv-code {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11.5px;
  color: #79c0ff;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.muted-text {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.45);
  line-height: 1.5;
}
.mini-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 5px 6px;
  border-radius: 4px;
  font-size: 12px;
}
.mini-row.clickable {
  cursor: pointer;
}
.mini-row.clickable:hover {
  background: #262626;
}
.queue-item {
  margin-top: 8px;
  padding: 8px;
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 6px;
}
.queue-item-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 4px;
}
.queue-prompt {
  font-size: 12px;
  white-space: pre-wrap;
  word-break: break-word;
}
.appr-mini-card {
  margin-top: 8px;
  padding: 8px;
  background: #2b2111;
  border: 1px solid #594214;
  border-radius: 6px;
}
.appr-mini-title {
  font-weight: 600;
  font-size: 12.5px;
  margin-bottom: 4px;
}
.appr-mini-json {
  font-size: 11px;
  max-height: 100px;
  overflow: auto;
  background: #141414;
  padding: 6px;
  border-radius: 4px;
  margin-bottom: 6px;
}
.perm-status-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
}
.warn-box {
  margin-top: 6px;
  padding: 6px 8px;
  background: #2a1215;
  border: 1px solid #58181c;
  border-radius: 5px;
  font-size: 11.5px;
}
.warn-title {
  color: #ff7875;
  font-weight: 600;
  margin-bottom: 3px;
}
.warn-line {
  color: rgba(255, 255, 255, 0.72);
  word-break: break-all;
}
.cfg-group {
  margin-top: 8px;
}
.cfg-group-title {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.5);
  margin-bottom: 6px;
}
.cfg-check-row {
  padding: 5px 0;
  border-bottom: 1px dashed #262626;
}
.cfg-name {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
}
.cfg-desc {
  margin-left: 24px;
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.45);
}
.settings-collapse :deep(.ant-collapse-header) {
  padding: 6px 2px !important;
  color: rgba(255, 255, 255, 0.85) !important;
  font-size: 12.5px;
  font-weight: 500;
}
.settings-collapse :deep(.ant-collapse-content-box) {
  padding: 4px 2px 8px !important;
}
.cfg-actions-bar {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-bottom: 4px;
}
.cfg-save-bar {
  display: flex;
  gap: 8px;
  margin-top: 10px;
}
.child-tpl-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 6px 8px;
  background: #141414;
  border: 1px solid #262626;
  border-radius: 6px;
}
.tpl-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.72);
}
</style>
