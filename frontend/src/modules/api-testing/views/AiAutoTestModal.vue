<script setup lang="ts">
import { ref, computed, watch, onUnmounted } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  RobotOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  SaveOutlined,
  StopOutlined,
  ThunderboltOutlined,
  ReloadOutlined,
  ExperimentOutlined,
  UndoOutlined,
  CopyOutlined,
  PlusOutlined,
  LockOutlined,
  ExclamationCircleOutlined,
  PlayCircleOutlined,
} from '@ant-design/icons-vue'
import { apiSyncApi } from '@/modules/api-testing/api/apiSyncApi'
import { environmentApi } from '@/modules/api-testing/api/apiTestApi'

const props = defineProps<{
  open: boolean
  assetIds: string[]
  projectId?: string | null
  space: string
  defaultEnvId?: string | null
  scopeType?: string | null
  scopeId?: string | null
  scopeLabel?: string | null
}>()

const emit = defineEmits<{
  (e: 'update:open', val: boolean): void
  (e: 'saved'): void
}>()

const visible = computed({
  get: () => props.open,
  set: (v) => emit('update:open', v),
})

const envList = ref<any[]>([])
const envId = ref<string | undefined>(props.defaultEnvId || undefined)
const scopeMode = ref<'selected' | 'project'>('selected')
const refreshToken = ref(true)
const readOnlyOnly = ref(true)
const maxHealRounds = ref(3)
const batchSize = ref(15)
const running = ref(false)
const saving = ref(false)
const loadingReport = ref(false)
const report = ref<any>(null)
const statusFilter = ref<'all' | 'passed' | 'failed' | 'blocked'>('all')
const liveProgress = ref<{
  completed: number
  total: number
  message: string
  logs: string[]
  token_usage?: { prompt_tokens: number; completion_tokens: number; total_tokens: number }
} | null>(null)

const HISTORY_STORAGE_KEY = 'ai_testops_ai_auto_test_history'
const ACTIVE_JOB_STORAGE_KEY = 'ai_testops_ai_auto_test_active_job'

const historyScopeMode = ref<'current' | 'space'>('current')
const historyOwnerMode = ref<'mine' | 'team'>('mine')
const reportHistory = ref<any[]>([])
const serverJobs = ref<any[]>([])
const reportCache = ref<Record<string, any>>({})
const selectedHistoryKey = ref<string | undefined>(undefined)
const lastContextSig = ref('')

const runStartedAtMs = ref<number | null>(null)
const nowMs = ref<number>(Date.now())
let durationTimer: ReturnType<typeof setInterval> | null = null

// ============ 环境变量就绪度预检、执行后体检 Diff、多目标补充与局部重跑 ============
const precheckLoading = ref(false)
const precheckDismissed = ref(false)
const precheckGaps = ref<any[]>([])
const precheckAffectedCount = ref(0)

const varDiffLoading = ref(false)
const varDiffData = ref<any>(null)
const varDrawerOpen = ref(false)
const varDrawerSource = ref<'report' | 'precheck'>('report')
const varActiveTab = ref<'all_stable' | 'new_with_value' | 'missing_gap' | 'value_diff' | 'dynamic_session' | 'blockers'>('all_stable')
const varSearchKeyword = ref('')
const editableVarRows = ref<any[]>([])
const applyingVars = ref(false)
const undoingVars = ref(false)

const applyTargets = ref<{
  writeCurrent: boolean
  writeGlobal: boolean
  siblingEnvIds: string[]
  writeBaseline: boolean
  baselineTargetValue: string
}>({
  writeCurrent: true,
  writeGlobal: false,
  siblingEnvIds: [],
  writeBaseline: false,
  baselineTargetValue: '__baseline_global__',
})

const lastApplySession = ref<{
  applyId: string | null
  appliedCount: number
  skippedCount: number
  impactAssetIds: string[]
  details: any[]
  undone?: boolean
} | null>(null)

const partialRerunBanner = ref<{
  rerunCount: number
  beforePassed: number
  afterPassed: number
  deltaPassed: number
  durationMs: number
} | null>(null)

function formatDuration(ms?: number | null): string {
  if (ms == null || ms < 0 || Number.isNaN(Number(ms))) return '0s'
  const num = Number(ms)
  if (num > 0 && num < 1000) return `${(num / 1000).toFixed(1)}s`
  const totalSec = Math.floor(num / 1000)
  const h = Math.floor(totalSec / 3600)
  const m = Math.floor((totalSec % 3600) / 60)
  const s = totalSec % 60
  if (h > 0) return `${h}h ${String(m).padStart(2, '0')}m ${String(s).padStart(2, '0')}s`
  if (m > 0) return `${m}m ${String(s).padStart(2, '0')}s`
  return `${s}s`
}

const liveElapsedText = computed(() => {
  if (!runStartedAtMs.value) return '0s'
  return formatDuration(Math.max(0, nowMs.value - runStartedAtMs.value))
})

function startDurationTicker(startedAtIso?: string | null) {
  const parsed = startedAtIso ? Date.parse(startedAtIso) : NaN
  runStartedAtMs.value = !Number.isNaN(parsed) ? parsed : Date.now()
  nowMs.value = Date.now()
  if (durationTimer) clearInterval(durationTimer)
  durationTimer = setInterval(() => {
    nowMs.value = Date.now()
  }, 1000)
}

function stopDurationTicker() {
  if (durationTimer) {
    clearInterval(durationTimer)
    durationTimer = null
  }
}

let pollLoopToken = 0
let isUnmounted = false
onUnmounted(() => {
  isUnmounted = true
  pollLoopToken++
  stopDurationTicker()
})

function formatShortTime(iso?: string | null) {
  if (!iso) return ''
  try {
    const d = new Date(iso)
    if (Number.isNaN(d.getTime())) return iso
    return d.toLocaleString('zh-CN', {
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    })
  } catch {
    return iso
  }
}

function getActiveJobMeta(): {
  job_id: string
  space?: string
  scope_type?: string | null
  scope_id?: string | null
  scope_label?: string | null
  started_at?: string
} | null {
  try {
    const raw = localStorage.getItem(ACTIVE_JOB_STORAGE_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw)
    return parsed?.job_id ? parsed : null
  } catch {
    return null
  }
}

function setActiveJobMeta(meta: Record<string, any> | null) {
  try {
    if (!meta) localStorage.removeItem(ACTIVE_JOB_STORAGE_KEY)
    else localStorage.setItem(ACTIVE_JOB_STORAGE_KEY, JSON.stringify(meta))
  } catch {
    // ignore
  }
}

function loadHistoryFromStorage() {
  try {
    const raw = localStorage.getItem(HISTORY_STORAGE_KEY)
    const parsed = raw ? JSON.parse(raw) : []
    reportHistory.value = Array.isArray(parsed) ? parsed : []
  } catch {
    reportHistory.value = []
  }
}

function saveReportToHistory(res: any, meta?: {
  jobId?: string
  space?: string | null
  projectId?: string | null
  scopeType?: string | null
  scopeId?: string | null
  scopeLabel?: string | null
  runnerName?: string | null
  createdAt?: string | null
}) {
  const jobId = meta?.jobId || res?._jobId || `local-${Date.now()}`
  const entry = {
    ...res,
    _key: jobId,
    _jobId: jobId,
    _space: meta?.space ?? props.space,
    _projectId: meta?.projectId ?? props.projectId ?? null,
    _scopeType: meta?.scopeType ?? props.scopeType ?? null,
    _scopeId: meta?.scopeId ?? props.scopeId ?? null,
    _scopeLabel: meta?.scopeLabel ?? props.scopeLabel ?? null,
    _runnerName: meta?.runnerName ?? null,
    _runAt: formatShortTime(meta?.createdAt) || new Date().toLocaleString('zh-CN', {
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }),
    _reviewStatus: 'pending',
  }
  reportCache.value[jobId] = entry
  const deduped = reportHistory.value.filter((h) => (h._jobId || h._key) !== jobId)
  const next = [entry, ...deduped].slice(0, 15)
  reportHistory.value = next
  selectedHistoryKey.value = jobId
  try {
    localStorage.setItem(HISTORY_STORAGE_KEY, JSON.stringify(next))
  } catch {
    // ignore
  }
}

function updateCurrentHistoryStatus(status: string) {
  const key = selectedHistoryKey.value
  if (!key) return
  const cur = reportHistory.value.find((h) => (h._jobId || h._key) === key)
  if (cur) {
    cur._reviewStatus = status
    try {
      localStorage.setItem(HISTORY_STORAGE_KEY, JSON.stringify(reportHistory.value))
    } catch {
      // ignore
    }
  }
}

function matchesCurrentScope(item: {
  space?: string | null
  project_id?: string | null
  scope_type?: string | null
  scope_id?: string | null
}) {
  if (item.space && item.space !== props.space) return false
  if (historyScopeMode.value === 'space') return true
  const st = props.scopeType
  const sid = props.scopeId
  if (!st || !sid || sid === 'all') return true
  if (item.scope_type === st && item.scope_id === sid) return true
  if (st === 'project' && item.project_id === sid) return true
  return false
}

const historyOptions = computed(() => {
  const opts: { key: string; label: string; localReport?: any }[] = []
  const seen = new Set<string>()

  for (const job of serverJobs.value) {
    if (job.status !== 'completed' || !job.summary) continue
    if (!seen.has(job.job_id)) {
      seen.add(job.job_id)
      const s = job.summary
      const passed = (s.passed_direct || 0) + (s.passed_healed || 0)
      const scopePart = job.scope_label ? `[${job.scope_label}] ` : '[未归属上下文] '
      const durPart = s.duration_ms ? ` · ${formatDuration(s.duration_ms)}` : ''
      const userPart = props.space === 'test' && historyOwnerMode.value === 'team' && job.runner_name
        ? ` · ${job.runner_name}`
        : ''
      opts.push({
        key: job.job_id,
        label: `${formatShortTime(job.created_at)} · ${scopePart}${passed}/${s.total}${durPart}${userPart}`,
      })
    }
  }

  for (const h of reportHistory.value) {
    const k = h._jobId || h._key || h._runAt
    if (!k || seen.has(k)) continue
    if (!matchesCurrentScope({
      space: h._space,
      project_id: h._projectId,
      scope_type: h._scopeType,
      scope_id: h._scopeId,
    })) {
      continue
    }
    seen.add(k)
    const passed = (h.passed_direct || 0) + (h.passed_healed || 0)
    const scopePart = h._scopeLabel ? `[${h._scopeLabel}] ` : ''
    const durPart = h.duration_ms ? ` · ${formatDuration(h.duration_ms)}` : ''
    opts.push({
      key: k,
      label: `${h._runAt} · ${scopePart}${passed}/${h.total}${durPart}`,
      localReport: h,
    })
  }

  return opts
})

async function selectHistoryReport(key?: string) {
  lastApplySession.value = null
  partialRerunBanner.value = null
  if (!key) {
    selectedHistoryKey.value = undefined
    report.value = null
    varDiffData.value = null
    return
  }
  selectedHistoryKey.value = key
  const optLocal = historyOptions.value.find((o) => o.key === key)?.localReport
  const cached =
    reportCache.value[key] ||
    optLocal ||
    reportHistory.value.find((h) => (h._jobId || h._key || h._runAt) === key)
  if (cached) {
    report.value = cached
    statusFilter.value = 'all'
    partialRerunBanner.value = null
    void loadVarDiffForCurrentReport()
    return
  }
  loadingReport.value = true
  try {
    const st = await apiSyncApi.getAiAutoTestStatus(key)
    if (st?.report) {
      const enrichedRep = { ...st.report, _jobId: key }
      reportCache.value[key] = enrichedRep
      report.value = enrichedRep
      statusFilter.value = 'all'
      partialRerunBanner.value = null
      void loadVarDiffForCurrentReport()
    } else {
      message.warning('该历史任务暂无完整报告')
    }
  } catch (e: any) {
    message.error('加载历史报告失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    loadingReport.value = false
  }
}

async function fetchServerJobs() {
  try {
    const isCurrent = historyScopeMode.value === 'current'
    serverJobs.value = await apiSyncApi.listAiAutoTestJobs({
      space: props.space,
      scope_type: isCurrent ? (props.scopeType || undefined) : undefined,
      scope_id: isCurrent ? (props.scopeId || undefined) : undefined,
      project_id: isCurrent && props.projectId ? props.projectId : undefined,
      only_mine: props.space === 'dev' ? true : historyOwnerMode.value === 'mine',
      include_unscoped: !isCurrent,
      limit: 20,
    })
  } catch {
    serverJobs.value = []
  }
}

async function pollJobToCompletion(
  jobId: string,
  opts?: {
    resumed?: boolean
    startedAt?: string | null
    mergeIntoBaseReport?: any | null
    meta?: {
      space?: string | null
      projectId?: string | null
      scopeType?: string | null
      scopeId?: string | null
      scopeLabel?: string | null
    }
  }
) {
  const token = ++pollLoopToken
  running.value = true
  startDurationTicker(opts?.startedAt)
  let consecutiveErrors = 0
  try {
    while (!isUnmounted && token === pollLoopToken) {
      await new Promise((r) => setTimeout(r, consecutiveErrors > 0 ? Math.min(1500 * consecutiveErrors, 6000) : 1200))
      if (isUnmounted || token !== pollLoopToken) return
      let st: any
      try {
        st = await apiSyncApi.getAiAutoTestStatus(jobId)
        consecutiveErrors = 0
      } catch (pollErr: any) {
        if (pollErr?.response?.status === 404) {
          setActiveJobMeta(null)
          throw new Error('任务记录不存在或已过期（可能服务刚清理）')
        }
        consecutiveErrors++
        if (consecutiveErrors >= 5) {
          throw new Error('轮询状态连续失败，任务仍在后台运行，稍后重开本弹窗可自动续接结果')
        }
        continue
      }

      if (st.created_at) {
        const parsedStart = Date.parse(st.created_at)
        if (!Number.isNaN(parsedStart)) {
          runStartedAtMs.value = parsedStart
        }
      }
      if (st.progress) {
        liveProgress.value = st.progress
      }
      if (st.status === 'completed') {
        setActiveJobMeta(null)
        let res = st.report
        if (opts?.mergeIntoBaseReport && Array.isArray(opts.mergeIntoBaseReport.results)) {
          res = mergePartialReportIntoBase(opts.mergeIntoBaseReport, st.report)
        } else {
          partialRerunBanner.value = null
        }
        report.value = res
        statusFilter.value = 'all'
        saveReportToHistory(res, {
          jobId: opts?.mergeIntoBaseReport?._jobId || jobId,
          space: st.space ?? opts?.meta?.space,
          projectId: st.project_id ?? opts?.meta?.projectId,
          scopeType: st.scope_type ?? opts?.meta?.scopeType,
          scopeId: st.scope_id ?? opts?.meta?.scopeId,
          scopeLabel: st.scope_label ?? opts?.meta?.scopeLabel,
          runnerName: st.runner_name,
          createdAt: st.created_at,
        })
        await fetchServerJobs()
        void loadVarDiffForCurrentReport()
        emit('saved')
        message.success(
          opts?.mergeIntoBaseReport
            ? `局部重跑验证完成：当前总通过 ${res.passed_direct + res.passed_healed}/${res.total}`
            : `${opts?.resumed ? '后台 AI 自动测试已完成' : 'AI 自动测试完成'}：通过 ${res.passed_direct + res.passed_healed}（自愈 ${res.passed_healed}），失败 ${res.failed}`
        )
        return
      }
      if (st.status === 'failed') {
        setActiveJobMeta(null)
        throw new Error(st.error || 'AI 自动测试执行失败')
      }
    }
  } catch (e: any) {
    if (!isUnmounted && token === pollLoopToken) {
      message.error('AI 自动测试异常: ' + (e.response?.data?.detail || e.message))
    }
  } finally {
    if (token === pollLoopToken) {
      running.value = false
      stopDurationTicker()
    }
  }
}

async function resumePendingJobIfAny() {
  const activeMeta = getActiveJobMeta()
  let candidateId = activeMeta?.job_id

  if (!candidateId) {
    try {
      const myRecent = await apiSyncApi.listAiAutoTestJobs({
        space: props.space,
        only_mine: true,
        include_unscoped: true,
        limit: 5,
      })
      const runningJob = myRecent.find((j) => j.status === 'running')
      if (runningJob) {
        candidateId = runningJob.job_id
      }
    } catch {
      // ignore
    }
  }
  if (!candidateId) return false

  try {
    const st = await apiSyncApi.getAiAutoTestStatus(candidateId)
    if (st.status === 'running') {
      liveProgress.value = st.progress || {
        completed: 0,
        total: 0,
        message: '正在恢复后台 AI 自动测试进度...',
        logs: [],
      }
      void pollJobToCompletion(candidateId, {
        resumed: true,
        startedAt: st.created_at || activeMeta?.started_at,
        meta: {
          space: activeMeta?.space,
          scopeType: activeMeta?.scope_type,
          scopeId: activeMeta?.scope_id,
          scopeLabel: activeMeta?.scope_label,
        },
      })
      return true
    }
    if (st.status === 'completed' && st.report) {
      setActiveJobMeta(null)
      report.value = st.report
      statusFilter.value = 'all'
      saveReportToHistory(st.report, {
        jobId: candidateId,
        space: st.space ?? activeMeta?.space,
        projectId: st.project_id,
        scopeType: st.scope_type ?? activeMeta?.scope_type,
        scopeId: st.scope_id ?? activeMeta?.scope_id,
        scopeLabel: st.scope_label ?? activeMeta?.scope_label,
        runnerName: st.runner_name,
        createdAt: st.created_at,
      })
      void loadVarDiffForCurrentReport()
      emit('saved')
      message.success('检测到后台 AI 自动测试已完成，已为您恢复测试报告')
      return true
    }
    if (st.status === 'failed') {
      setActiveJobMeta(null)
      message.error('上次后台 AI 自动测试失败: ' + (st.error || '未知错误'))
    }
  } catch (e: any) {
    if (e?.response?.status === 404) {
      setActiveJobMeta(null)
    }
  }
  return false
}

watch(
  () => [historyScopeMode.value, historyOwnerMode.value],
  () => {
    if (props.open) {
      fetchServerJobs()
    }
  }
)

watch(
  () => props.open,
  async (val) => {
    if (val) {
      const ctxSig = `${props.space}:${props.scopeType || ''}:${props.scopeId || ''}`
      if (ctxSig !== lastContextSig.value) {
        lastContextSig.value = ctxSig
        lastApplySession.value = null
        partialRerunBanner.value = null
        if (!running.value) {
          report.value = null
          selectedHistoryKey.value = undefined
          varDiffData.value = null
        }
      }
      loadHistoryFromStorage()
      try {
        const res: any = await environmentApi.list({ selectable: true, space: props.space })
        envList.value = Array.isArray(res) ? res : (res?.items || [])
      } catch {
        envList.value = []
      }
      if (props.defaultEnvId) {
        envId.value = props.defaultEnvId
      } else if (!envId.value && envList.value.length) {
        envId.value = envList.value[0].id
      }

      await fetchServerJobs()
      const resumed = !running.value ? await resumePendingJobIfAny() : true
      if (!resumed && !report.value && historyOptions.value.length) {
        await selectHistoryReport(historyOptions.value[0].key)
      } else if (report.value) {
        void loadVarDiffForCurrentReport()
      }
      if (!precheckTimer) {
        void runVariablePrecheck()
      }
    }
  }
)

const filteredResults = computed(() => {
  const list = report.value?.results || []
  if (statusFilter.value === 'passed') {
    return list.filter((r: any) => r.status === 'passed_direct' || r.status === 'passed_healed')
  }
  if (statusFilter.value === 'failed') {
    return list.filter((r: any) => r.status === 'failed')
  }
  if (statusFilter.value === 'blocked') {
    return list.filter((r: any) => r.status === 'high_risk_blocked' || r.status === 'skipped')
  }
  return list
})

async function handleRun() {
  if (scopeMode.value === 'selected' && !props.assetIds.length) {
    message.warning('请先勾选至少一个接口，或切换为「整个项目」')
    return
  }
  if (scopeMode.value === 'project' && !props.projectId) {
    message.warning('请先选择一个具体项目，才能测试整个项目')
    return
  }
  if (!envId.value) {
    message.warning('请选择目标执行环境')
    return
  }
  running.value = true
  startDurationTicker()
  report.value = null
  varDiffData.value = null
  lastApplySession.value = null
  partialRerunBanner.value = null
  selectedHistoryKey.value = undefined
  statusFilter.value = 'all'
  liveProgress.value = {
    completed: 0,
    total: scopeMode.value === 'selected' ? props.assetIds.length : 0,
    message: '正在启动 AI 任务并分块分析优先级...',
    logs: [],
  }
  try {
    const startRes = await apiSyncApi.startAiAutoTest({
      asset_ids: scopeMode.value === 'selected' ? props.assetIds : [],
      project_id: scopeMode.value === 'project' ? (props.projectId || undefined) : undefined,
      environment_id: envId.value,
      refresh_token: refreshToken.value,
      read_only_only: readOnlyOnly.value,
      max_heal_rounds: maxHealRounds.value,
      batch_size: batchSize.value,
      space: props.space,
      scope_type: props.scopeType || undefined,
      scope_id: props.scopeId || undefined,
      scope_label: props.scopeLabel || undefined,
    })
    const startedAtIso = new Date().toISOString()
    setActiveJobMeta({
      job_id: startRes.job_id,
      space: props.space,
      scope_type: props.scopeType || null,
      scope_id: props.scopeId || null,
      scope_label: props.scopeLabel || null,
      started_at: startedAtIso,
    })
    await pollJobToCompletion(startRes.job_id, {
      startedAt: startedAtIso,
      meta: {
        space: props.space,
        projectId: props.projectId,
        scopeType: props.scopeType,
        scopeId: props.scopeId,
        scopeLabel: props.scopeLabel,
      },
    })
  } catch (e: any) {
    message.error('AI 自动测试启动失败: ' + (e.response?.data?.detail || e.message))
    running.value = false
    stopDurationTicker()
  }
}

async function handleDiscard() {
  const rollbackTargets = (report.value?.results || []).filter((r: any) => r.pre_revision_id)
  if (rollbackTargets.length) {
    saving.value = true
    try {
      for (const item of rollbackTargets) {
        await apiSyncApi.rollbackAssetRevision(item.asset_id, item.pre_revision_id)
      }
      emit('saved')
      message.info(`已回滚 ${rollbackTargets.length} 条 AI 修正配置至测试前版本`)
    } catch (e: any) {
      message.error('回滚失败: ' + (e.response?.data?.detail || e.message))
    } finally {
      saving.value = false
    }
  } else {
    message.info('本次未产生配置修改，已关闭（报告仍可在历史记录中查看）')
  }
  updateCurrentHistoryStatus('discarded')
  visible.value = false
}

function statusTag(st: string) {
  if (st === 'passed_direct') return { color: 'green', text: '直接通过' }
  if (st === 'passed_healed') return { color: 'cyan', text: 'AI自愈通过' }
  if (st === 'high_risk_blocked') return { color: 'volcano', text: '高危拦截' }
  if (st === 'skipped') return { color: 'default', text: '已跳过' }
  return { color: 'red', text: '失败' }
}

// ============ 变量预检 / 体检 Diff / 多目标写入 / 撤销 / 局部重跑逻辑 ============
let precheckTimer: ReturnType<typeof setTimeout> | null = null
watch(
  () => [envId.value, scopeMode.value, props.assetIds.length],
  () => {
    if (!props.open || running.value) return
    precheckDismissed.value = false
    if (precheckTimer) clearTimeout(precheckTimer)
    precheckTimer = setTimeout(() => {
      void runVariablePrecheck()
      if (report.value) {
        void loadVarDiffForCurrentReport()
      }
    }, 250)
  }
)

async function runVariablePrecheck() {
  if (!envId.value) {
    precheckGaps.value = []
    precheckAffectedCount.value = 0
    return
  }
  if (running.value) return
  if (scopeMode.value === 'selected' && !props.assetIds.length) {
    precheckGaps.value = []
    precheckAffectedCount.value = 0
    return
  }
  if (scopeMode.value === 'project' && !props.projectId) {
    precheckGaps.value = []
    precheckAffectedCount.value = 0
    return
  }
  precheckLoading.value = true
  try {
    const res = await apiSyncApi.precheckAiTestVariables({
      asset_ids: scopeMode.value === 'selected' ? props.assetIds : [],
      project_id: scopeMode.value === 'project' ? (props.projectId || undefined) : undefined,
      environment_id: envId.value,
    })
    precheckGaps.value = res.gaps || []
    precheckAffectedCount.value = res.affected_endpoint_count || 0
  } catch {
    precheckGaps.value = []
    precheckAffectedCount.value = 0
  } finally {
    precheckLoading.value = false
  }
}

async function loadVarDiffForCurrentReport() {
  if (!report.value) {
    varDiffData.value = null
    return
  }
  const targetEnvId = envId.value || report.value.environment_id
  if (!targetEnvId) return
  const rawJobId = report.value._jobId || selectedHistoryKey.value
  const serverJobId = rawJobId && !String(rawJobId).startsWith('local-') ? String(rawJobId) : undefined

  varDiffLoading.value = true
  try {
    const res = await apiSyncApi.diffAiTestVariables({
      environment_id: targetEnvId,
      job_id: serverJobId,
      suggestions: Array.isArray(report.value.variable_suggestions) ? report.value.variable_suggestions : undefined,
      results: !Array.isArray(report.value.variable_suggestions) ? (report.value.results || []) : undefined,
    })
    varDiffData.value = res
    initDefaultApplyTargets(res.targets_meta)
  } catch {
    varDiffData.value = null
  } finally {
    varDiffLoading.value = false
  }
}

function initDefaultApplyTargets(tmeta: any) {
  if (!tmeta) return
  applyTargets.value = {
    writeCurrent: Boolean(tmeta.current_env?.can_edit),
    writeGlobal: false,
    siblingEnvIds: [],
    writeBaseline: false,
    baselineTargetValue: '__baseline_global__',
  }
}

function buildEditableRowsFromSuggestions(list: any[]) {
  return (list || []).map((s: any, idx: number) => {
    const isNewWithVal = s.status === 'new_with_value' && s.category === 'stable_config'
    const initVal = s.suggested_value ?? ''
    return {
      _rowId: `${s.key}-${idx}`,
      isCustom: false,
      checked: isNewWithVal && String(initVal).trim() !== '',
      key: s.target_key || s.key,
      displayKey: s.key,
      label: s.label || s.key,
      category: s.category || 'stable_config',
      status: s.status || 'missing_gap',
      recommended_scope: s.recommended_scope || 'env',
      placeholder_hint: s.placeholder_hint || '请输入变量值',
      current_value: s.current_value,
      current_source: s.current_source,
      current_is_encrypted: Boolean(s.current_is_encrypted),
      expected_version_token: s.expected_version_token || null,
      value: initVal,
      value_source: s.value_source || '',
      candidates: Array.isArray(s.candidates) ? s.candidates : [],
      sibling_hints: Array.isArray(s.sibling_hints) ? s.sibling_hints : [],
      is_secret: Boolean(s.is_secret),
      is_encrypted: Boolean(s.is_secret || s.current_is_encrypted),
      overwrite: false,
      impact_count: Number(s.impact_count || 0),
      impact_asset_ids: Array.isArray(s.impact_asset_ids) ? s.impact_asset_ids : [],
      impact_endpoints: Array.isArray(s.impact_endpoints) ? s.impact_endpoints : [],
      reason: s.reason || '',
      guidance: s.guidance || '',
      showPerEnv: false,
      perEnvValues: {} as Record<string, string>,
    }
  })
}

async function openVarDrawer(source: 'report' | 'precheck' = 'report') {
  varDrawerSource.value = source
  varSearchKeyword.value = ''
  varActiveTab.value = 'all_stable'

  if (source === 'precheck') {
    if (!envId.value) {
      message.warning('请先选择目标环境')
      return
    }
    varDiffLoading.value = true
    varDrawerOpen.value = true
    try {
      const res = await apiSyncApi.diffAiTestVariables({
        environment_id: envId.value,
        suggestions: precheckGaps.value,
      })
      varDiffData.value = res
      initDefaultApplyTargets(res.targets_meta)
      editableVarRows.value = buildEditableRowsFromSuggestions(res.suggestions)
    } catch (e: any) {
      message.error('加载环境差异失败: ' + (e.response?.data?.detail || e.message))
    } finally {
      varDiffLoading.value = false
    }
    return
  }

  varDrawerOpen.value = true
  await loadVarDiffForCurrentReport()
  editableVarRows.value = buildEditableRowsFromSuggestions(varDiffData.value?.suggestions || [])
}

function addCustomVarRow() {
  editableVarRows.value.unshift({
    _rowId: `custom-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
    isCustom: true,
    checked: true,
    key: '',
    label: '自定义补充变量',
    category: 'stable_config',
    status: 'missing_gap',
    recommended_scope: 'env',
    placeholder_hint: '输入变量值',
    current_value: null,
    current_source: null,
    current_is_encrypted: false,
    expected_version_token: null,
    value: '',
    value_source: 'manual',
    candidates: [],
    sibling_hints: [],
    is_secret: false,
    is_encrypted: false,
    overwrite: false,
    impact_count: 0,
    impact_asset_ids: [],
    impact_endpoints: [],
    reason: '手动添加的环境变量',
    guidance: '',
    showPerEnv: false,
    perEnvValues: {},
  })
  varActiveTab.value = 'all_stable'
}

function removeCustomVarRow(rowId: string) {
  editableVarRows.value = editableVarRows.value.filter((r) => r._rowId !== rowId)
}

function onRowValueInput(row: any) {
  const hasVal = String(row.value || '').trim() !== ''
  if (hasVal && row.status !== 'value_diff' && row.category === 'stable_config') {
    row.checked = true
  }
  if (row.isCustom) {
    const kl = String(row.key || '').toLowerCase()
    if (['pwd', 'password', 'secret', 'token', 'private', 'apikey'].some((sk) => kl.includes(sk))) {
      row.is_encrypted = true
    }
  }
}

function onRowCheckChange(row: any, checked: boolean) {
  row.checked = checked
  if (row.status === 'value_diff') {
    row.overwrite = checked
  }
}

function onRowOverwriteChange(row: any, overwrite: boolean) {
  row.overwrite = overwrite
  if (overwrite && !row.checked) {
    row.checked = true
  }
}

function applyCandidateToRow(row: any, val: string) {
  row.value = val
  if (row.status === 'value_diff') {
    row.checked = true
    row.overwrite = true
  } else {
    row.checked = true
  }
}

function selectAllFilledRows() {
  for (const r of filteredVarRows.value) {
    if (r.category === 'stable_config' && String(r.value || '').trim() !== '' && r.status !== 'value_diff') {
      r.checked = true
    }
  }
}

function clearAllCheckedRows() {
  for (const r of editableVarRows.value) {
    r.checked = false
    if (r.status === 'value_diff') r.overwrite = false
  }
}

const stableSuggestionStats = computed(() => {
  const list = (varDiffData.value?.suggestions || []).filter((s: any) => s.category === 'stable_config')
  const newWithVal = list.filter((s: any) => s.status === 'new_with_value').length
  const missingGap = list.filter((s: any) => s.status === 'missing_gap').length
  const valueDiff = list.filter((s: any) => s.status === 'value_diff').length
  return {
    total: list.length,
    newWithVal,
    missingGap,
    valueDiff,
    dynamicCount: (varDiffData.value?.suggestions || []).filter((s: any) => s.category === 'dynamic_session').length,
    blockerCount: (varDiffData.value?.external_blockers || []).reduce((acc: number, b: any) => acc + Number(b.count || 0), 0),
    boostCount: Number(varDiffData.value?.potential_boost_count || 0),
  }
})

const filteredVarRows = computed(() => {
  const kw = varSearchKeyword.value.trim().toLowerCase()
  return editableVarRows.value.filter((r) => {
    if (varActiveTab.value === 'all_stable' && r.category !== 'stable_config') return false
    if (varActiveTab.value === 'new_with_value' && (r.category !== 'stable_config' || r.status !== 'new_with_value')) return false
    if (varActiveTab.value === 'missing_gap' && (r.category !== 'stable_config' || r.status !== 'missing_gap')) return false
    if (varActiveTab.value === 'value_diff' && (r.category !== 'stable_config' || r.status !== 'value_diff')) return false
    if (varActiveTab.value === 'dynamic_session' && r.category !== 'dynamic_session') return false
    if (!kw) return true
    return (
      String(r.key || '').toLowerCase().includes(kw) ||
      String(r.label || '').toLowerCase().includes(kw) ||
      String(r.reason || '').toLowerCase().includes(kw)
    )
  })
})

const selectedTargetEnvList = computed(() => {
  const tmeta = varDiffData.value?.targets_meta
  if (!tmeta) return []
  const out: { id: string; name: string }[] = []
  const seen = new Set<string>()
  if (applyTargets.value.writeCurrent && tmeta.current_env?.id) {
    seen.add(tmeta.current_env.id)
    out.push({ id: tmeta.current_env.id, name: `当前: ${tmeta.current_env.name}` })
  }
  if (applyTargets.value.writeGlobal && tmeta.global_env?.id && !seen.has(tmeta.global_env.id)) {
    seen.add(tmeta.global_env.id)
    out.push({ id: tmeta.global_env.id, name: `全局预设: ${tmeta.global_env.name}` })
  }
  for (const sid of applyTargets.value.siblingEnvIds) {
    if (seen.has(sid)) continue
    const found = (tmeta.sibling_envs || []).find((e: any) => e.id === sid)
    if (found) {
      seen.add(found.id)
      out.push({ id: found.id, name: found.name })
    }
  }
  if (applyTargets.value.writeBaseline && applyTargets.value.baselineTargetValue !== '__baseline_global__') {
    const bfound = (tmeta.baseline_envs || []).find((b: any) => b.id === applyTargets.value.baselineTargetValue)
    if (bfound && !seen.has(bfound.id)) {
      seen.add(bfound.id)
      out.push({ id: bfound.id, name: bfound.name })
    }
  }
  return out
})

const hasAnyWritableTarget = computed(() => {
  const tmeta = varDiffData.value?.targets_meta
  if (!tmeta) return false
  if (applyTargets.value.writeCurrent && tmeta.current_env?.can_edit) return true
  if (applyTargets.value.writeGlobal && tmeta.global_env?.can_edit) return true
  if (applyTargets.value.siblingEnvIds.length > 0) return true
  if (applyTargets.value.writeBaseline && tmeta.can_write_baseline) return true
  return false
})

const readyToSubmitRows = computed(() =>
  editableVarRows.value.filter((r) => {
    if (!r.checked) return false
    if (!String(r.key || '').trim()) return false
    const hasMainVal = String(r.value || '').trim() !== ''
    const hasPerEnvVal = r.perEnvValues && Object.values(r.perEnvValues).some((v: any) => String(v || '').trim() !== '')
    return hasMainVal || hasPerEnvVal
  })
)

async function copyMissingVarChecklist() {
  const lines = editableVarRows.value
    .filter((r) => r.category === 'stable_config')
    .map((r) => `${r.key || '<待填变量名>'}=${r.value || ''}  # ${r.label}${r.impact_count ? ` (关联 ${r.impact_count} 个接口)` : ''}`)
  if (!lines.length) {
    message.info('当前暂无可复制的变量项')
    return
  }
  try {
    await navigator.clipboard.writeText(lines.join('\n'))
    message.success(`已复制 ${lines.length} 项变量清单到剪贴板`)
  } catch {
    message.warning('浏览器剪贴板受限，请手动选中复制')
  }
}

async function handleApplyVariables() {
  const targetEnvId = envId.value || report.value?.environment_id
  if (!targetEnvId) {
    message.warning('未找到目标环境')
    return
  }
  if (!hasAnyWritableTarget.value) {
    message.warning('请至少勾选一个有写权限的写入目标环境')
    return
  }
  const rows = readyToSubmitRows.value
  if (!rows.length) {
    message.warning('请先勾选至少一项变量并填写有效变量值')
    return
  }
  // 校验自定义变量名合法性与重复性
  const keySeen = new Set<string>()
  for (const r of rows) {
    const k = String(r.key || '').trim()
    if (/[\s{}]/.test(k)) {
      message.error(`变量名「${k}」包含空格或花括号等非法字符，请修正`)
      return
    }
    if (keySeen.has(k)) {
      message.error(`存在重复的勾选变量名「${k}」，请合并后再提交`)
      return
    }
    keySeen.add(k)
  }

  const overwriteKeys = rows.filter((r) => r.overwrite).map((r) => r.key)
  const riskyTargets: string[] = []
  if (applyTargets.value.writeGlobal) riskyTargets.push('本空间全局公共环境（空间预设值）')
  if (applyTargets.value.writeBaseline) riskyTargets.push('基线空间模板环境')

  if (overwriteKeys.length > 0 || riskyTargets.length > 0) {
    const confirmLines: string[] = []
    if (overwriteKeys.length > 0) {
      confirmLines.push(`• 将覆盖已有同名变量（${overwriteKeys.length} 项）：${overwriteKeys.join('、')}`)
    }
    if (riskyTargets.length > 0) {
      confirmLines.push(`• 将同步写入共享预设范围：${riskyTargets.join('、')}`)
    }
    confirmLines.push('（写入后支持 7 天内一键撤销回滚）')
    const confirmed = await new Promise<boolean>((resolve) => {
      Modal.confirm({
        title: '确认环境变量写入范围与覆盖操作？',
        content: confirmLines.join('\n'),
        okText: '确认写入',
        cancelText: '再检查一下',
        onOk: () => resolve(true),
        onCancel: () => resolve(false),
      })
    })
    if (!confirmed) return
  }

  applyingVars.value = true
  try {
    const rawJobId = report.value?._jobId || selectedHistoryKey.value
    const serverJobId = rawJobId && !String(rawJobId).startsWith('local-') ? String(rawJobId) : undefined
    const isBaselineGlobal = applyTargets.value.writeBaseline && applyTargets.value.baselineTargetValue === '__baseline_global__'
    const baselineEnvId =
      applyTargets.value.writeBaseline && applyTargets.value.baselineTargetValue !== '__baseline_global__'
        ? applyTargets.value.baselineTargetValue
        : null

    const res = await apiSyncApi.applyAiTestVariables({
      environment_id: targetEnvId,
      job_id: serverJobId,
      targets: {
        write_current: applyTargets.value.writeCurrent,
        write_global: applyTargets.value.writeGlobal,
        sibling_env_ids: applyTargets.value.siblingEnvIds,
        write_baseline_global: isBaselineGlobal,
        baseline_env_id: baselineEnvId,
      },
      items: rows.map((r) => ({
        key: String(r.key).trim(),
        value: String(r.value ?? '').trim(),
        description: `AI自动测试补充 · ${r.label || r.key}`,
        is_encrypted: Boolean(r.is_encrypted),
        overwrite: Boolean(r.overwrite),
        expected_version_token: r.expected_version_token,
        per_env_values: r.showPerEnv && Object.keys(r.perEnvValues || {}).length ? r.perEnvValues : null,
      })),
    })

    const impactSet = new Set<string>()
    for (const r of rows) {
      for (const aid of r.impact_asset_ids || []) {
        if (aid) impactSet.add(aid)
      }
    }

    lastApplySession.value = {
      applyId: res.apply_id,
      appliedCount: res.applied_count,
      skippedCount: res.skipped_count,
      impactAssetIds: Array.from(impactSet),
      details: res.details || [],
      undone: false,
    }

    if (res.applied_count > 0) {
      message.success(res.message)
    } else {
      message.warning(res.message)
    }

    await runVariablePrecheck()
    if (varDrawerSource.value === 'report' && report.value) {
      await loadVarDiffForCurrentReport()
      editableVarRows.value = buildEditableRowsFromSuggestions(varDiffData.value?.suggestions || [])
    } else if (varDrawerSource.value === 'precheck' && envId.value) {
      const refreshed = await apiSyncApi.diffAiTestVariables({
        environment_id: envId.value,
        suggestions: precheckGaps.value,
      })
      varDiffData.value = refreshed
      editableVarRows.value = buildEditableRowsFromSuggestions(refreshed.suggestions)
    }
  } catch (e: any) {
    message.error('写入环境变量失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    applyingVars.value = false
  }
}

async function handleUndoLastApply() {
  const aid = lastApplySession.value?.applyId
  if (!aid) return
  undoingVars.value = true
  try {
    const res = await apiSyncApi.undoAiTestVariables(aid)
    message.success(res.message)
    if (lastApplySession.value) {
      lastApplySession.value.undone = true
    }
    await runVariablePrecheck()
    if (report.value) {
      await loadVarDiffForCurrentReport()
      if (varDrawerOpen.value) {
        editableVarRows.value = buildEditableRowsFromSuggestions(varDiffData.value?.suggestions || [])
      }
    }
  } catch (e: any) {
    message.error('撤销失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    undoingVars.value = false
  }
}

function mergePartialReportIntoBase(baseRep: any, subRep: any) {
  const beforePassed = Number(baseRep.passed_direct || 0) + Number(baseRep.passed_healed || 0)
  const subById = new Map<string, any>()
  for (const item of subRep.results || []) {
    subById.set(item.asset_id, item)
  }
  const mergedResults = (baseRep.results || []).map((orig: any) => {
    const updated = subById.get(orig.asset_id)
    if (!updated) return orig
    return {
      ...updated,
      order_index: orig.order_index,
      _justReran: true,
    }
  })
  let passedDirect = 0
  let passedHealed = 0
  let failedCnt = 0
  let skippedCnt = 0
  for (const r of mergedResults) {
    if (r.status === 'passed_direct') passedDirect++
    else if (r.status === 'passed_healed') passedHealed++
    else if (r.status === 'failed') failedCnt++
    else skippedCnt++
  }
  const afterPassed = passedDirect + passedHealed
  partialRerunBanner.value = {
    rerunCount: subRep.total || subById.size,
    beforePassed,
    afterPassed,
    deltaPassed: afterPassed - beforePassed,
    durationMs: Number(subRep.duration_ms || 0),
  }
  return {
    ...baseRep,
    passed_direct: passedDirect,
    passed_healed: passedHealed,
    failed: failedCnt,
    skipped: skippedCnt,
    variable_suggestions: undefined, // 触发按合并后的最新结果重新动态计算变量体检 Diff
    results: mergedResults,
  }
}

async function handlePartialRerun(targetAssetIds?: string[]) {
  const ids = (targetAssetIds && targetAssetIds.length ? targetAssetIds : lastApplySession.value?.impactAssetIds) || []
  if (!ids.length) {
    message.info('没有关联的待重跑接口')
    return
  }
  const targetEnvId = envId.value || report.value?.environment_id
  if (!targetEnvId) {
    message.warning('请选择目标执行环境')
    return
  }
  if (running.value) {
    message.warning('当前已有测试任务正在运行中')
    return
  }

  const baseSnapshot = report.value ? JSON.parse(JSON.stringify(report.value)) : null
  let rerunReadOnlyOnly = readOnlyOnly.value
  if (rerunReadOnlyOnly && Array.isArray(baseSnapshot?.results)) {
    const idSet = new Set(ids)
    const writeTargets = baseSnapshot.results.filter(
      (r: any) => idSet.has(r.asset_id) && String(r.method || 'GET').toUpperCase() !== 'GET'
    )
    if (writeTargets.length > 0) {
      const useFullMode = await new Promise<boolean>((resolve) => {
        Modal.confirm({
          title: `受影响的 ${ids.length} 个接口中包含 ${writeTargets.length} 个写/删接口`,
          content: '当前顶部开关为「安全模式（仅只读）」，若按此模式重跑将直接跳过这些写接口。是否临时按「全量模式」对这批受影响接口进行完整验证？',
          okText: '按全量模式重跑验证',
          cancelText: '仍按仅只读模式',
          onOk: () => resolve(true),
          onCancel: () => resolve(false),
        })
      })
      if (useFullMode) {
        rerunReadOnlyOnly = false
        readOnlyOnly.value = false
      }
    }
  }

  varDrawerOpen.value = false
  running.value = true
  startDurationTicker()
  liveProgress.value = {
    completed: 0,
    total: ids.length,
    message: `正在仅重跑受变量影响的 ${ids.length} 个接口...`,
    logs: [],
  }
  try {
    const startRes = await apiSyncApi.startAiAutoTest({
      asset_ids: ids,
      environment_id: targetEnvId,
      refresh_token: refreshToken.value,
      read_only_only: rerunReadOnlyOnly,
      max_heal_rounds: maxHealRounds.value,
      batch_size: batchSize.value,
      space: props.space,
      scope_type: props.scopeType || undefined,
      scope_id: props.scopeId || undefined,
      scope_label: props.scopeLabel ? `${props.scopeLabel} (变量验证 ${ids.length} 条)` : `变量局部验证 (${ids.length} 条)`,
    })
    const startedAtIso = new Date().toISOString()
    await pollJobToCompletion(startRes.job_id, {
      startedAt: startedAtIso,
      mergeIntoBaseReport: baseSnapshot,
      meta: {
        space: props.space,
        projectId: props.projectId,
        scopeType: props.scopeType,
        scopeId: props.scopeId,
        scopeLabel: props.scopeLabel,
      },
    })
  } catch (e: any) {
    message.error('局部重跑启动失败: ' + (e.response?.data?.detail || e.message))
    running.value = false
    stopDurationTicker()
  }
}
</script>

<template>
  <a-drawer
    v-model:open="visible"
    :title="`AI 自动编排与自愈测试（${scopeMode === 'project' ? '整个项目' : `已选 ${assetIds.length} 个接口`}）`"
    width="820"
    :destroy-on-close="false"
  >
    <!-- 顶部紧凑配置区 -->
    <div style="display: flex; flex-direction: column; gap: 10px; margin-bottom: 14px; padding: 12px 14px; background: rgba(148, 163, 184, 0.08); border-radius: 8px; border: 1px solid rgba(148, 163, 184, 0.2)">
      <div style="display: flex; align-items: center; gap: 10px; flex-wrap: wrap">
        <span style="font-size: 12.5px; color: #94a3b8">目标环境</span>
        <a-select v-model:value="envId" size="small" style="width: 210px" placeholder="选择执行环境">
          <a-select-option v-for="e in envList" :key="e.id" :value="e.id">{{ e.name }}</a-select-option>
        </a-select>

        <span style="font-size: 12.5px; color: #94a3b8">范围</span>
        <a-radio-group v-model:value="scopeMode" size="small" button-style="solid">
          <a-radio-button value="selected">已选/本页 ({{ assetIds.length }})</a-radio-button>
          <a-radio-button value="project" :disabled="!projectId">整个项目 (≤300)</a-radio-button>
        </a-radio-group>

        <a-button type="primary" size="small" :loading="running" @click="handleRun" style="margin-left: auto">
          <RobotOutlined /> {{ running ? '执行中...' : '开始 AI 测试' }}
        </a-button>
      </div>

      <div style="display: flex; align-items: center; gap: 12px; flex-wrap: wrap">
        <a-radio-group v-model:value="readOnlyOnly" size="small" button-style="solid">
          <a-radio-button :value="true">安全模式（仅只读）</a-radio-button>
          <a-radio-button :value="false">全量模式（含写/删）</a-radio-button>
        </a-radio-group>
        <a-checkbox v-model:checked="refreshToken">自动刷新 Token</a-checkbox>
        <span style="font-size: 12px; color: #94a3b8">每批 <a-input-number v-model:value="batchSize" size="small" :min="5" :max="30" style="width: 54px" /></span>
        <span style="font-size: 12px; color: #94a3b8">自愈轮次 <a-input-number v-model:value="maxHealRounds" size="small" :min="1" :max="5" style="width: 50px" /></span>

        <div style="margin-left: auto; display: flex; align-items: center; gap: 6px; flex-wrap: wrap">
          <a-radio-group v-model:value="historyScopeMode" size="small" button-style="solid">
            <a-radio-button value="current">当前范围</a-radio-button>
            <a-radio-button value="space">全部记录</a-radio-button>
          </a-radio-group>
          <a-radio-group v-if="space === 'test'" v-model:value="historyOwnerMode" size="small" button-style="solid">
            <a-radio-button value="mine">我的</a-radio-button>
            <a-radio-button value="team">团队</a-radio-button>
          </a-radio-group>
          <a-select
            :value="selectedHistoryKey"
            size="small"
            style="width: 240px"
            :placeholder="historyOptions.length ? '选择历史报告' : '当前范围暂无历史报告'"
            :loading="loadingReport"
            allow-clear
            @change="(v: any) => selectHistoryReport(v)"
          >
            <a-select-option v-for="h in historyOptions" :key="h.key" :value="h.key">
              {{ h.label }}
            </a-select-option>
          </a-select>
          <a-button size="small" type="text" title="刷新历史与任务状态" @click="fetchServerJobs">
            <ReloadOutlined />
          </a-button>
        </div>
      </div>

      <div style="font-size: 11.5px; color: #94a3b8">
        自动分块排序（P0 只读采集 → P1 详情 → P2 写 → P3 删），注销/解绑/改密等高危账号接口强制拦截；结果自动回写接口资产与「历史结果」。
      </div>
    </div>

    <!-- P2：执行前零 Token 变量就绪度预检提示条（可忽略，绝不阻断正常执行） -->
    <div
      v-if="!running && !precheckDismissed && precheckGaps.length > 0"
      style="margin-bottom: 12px; padding: 8px 12px; border-radius: 8px; background: rgba(245, 158, 11, 0.08); border: 1px solid rgba(245, 158, 11, 0.28); display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap"
    >
      <div style="font-size: 12px; color: #fcd34d; flex: 1; min-width: 220px">
        <ExclamationCircleOutlined style="margin-right: 6px" />
        <span>
          变量预检：当前环境有 <strong>{{ precheckGaps.length }}</strong> 个高频共享参数尚未配置（如
          <code>{{ precheckGaps.slice(0, 3).map((g: any) => g.key).join('、') }}</code>{{ precheckGaps.length > 3 ? ' 等' : '' }}，关联
          <strong>{{ precheckAffectedCount }}</strong> 个接口），建议先补充可提升首轮直通率。
        </span>
      </div>
      <div style="display: flex; align-items: center; gap: 6px; flex-shrink: 0">
        <a-button size="small" type="primary" ghost @click="openVarDrawer('precheck')">
          <ExperimentOutlined /> 先去补充变量
        </a-button>
        <a-button size="small" type="text" style="color: #94a3b8" @click="precheckDismissed = true">忽略</a-button>
      </div>
    </div>

    <!-- 实时进度条 -->
    <div v-if="running && liveProgress" style="margin-bottom: 14px; padding: 10px 12px; background: rgba(56, 189, 248, 0.08); border: 1px solid rgba(56, 189, 248, 0.3); border-radius: 8px">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; font-size: 12.5px; gap: 8px">
        <span style="color: #38bdf8; font-weight: 500">{{ liveProgress.message }}</span>
        <div style="display: flex; align-items: center; gap: 10px; flex-shrink: 0">
          <span style="color: #38bdf8; font-size: 12px">
            测试时长: {{ liveElapsedText }}
          </span>
          <span v-if="liveProgress.token_usage?.total_tokens" style="color: #fbbf24; font-size: 12px">
            累计 Token: {{ Number(liveProgress.token_usage.total_tokens).toLocaleString() }}
          </span>
          <span style="color: #94a3b8">{{ liveProgress.completed }} / {{ liveProgress.total }}</span>
        </div>
      </div>
      <a-progress :percent="liveProgress.total ? Math.round((liveProgress.completed / liveProgress.total) * 100) : 0" size="small" status="active" />
      <div v-if="liveProgress.logs?.length" style="margin-top: 6px; max-height: 110px; overflow-y: auto; font-size: 11.5px; color: #94a3b8">
        <div v-for="(lg, idx) in liveProgress.logs" :key="idx">• {{ lg }}</div>
      </div>
    </div>

    <!-- 测试报告区 -->
    <div v-if="report">
      <div style="display: grid; grid-template-columns: repeat(5, 1fr); gap: 8px; margin-bottom: 12px">
        <div style="padding: 8px 10px; border-radius: 6px; background: rgba(34, 197, 94, 0.1); border: 1px solid rgba(34, 197, 94, 0.25)">
          <div style="font-size: 11px; color: #94a3b8">直接通过</div>
          <div style="font-size: 18px; font-weight: 600; color: #4ade80">{{ report.passed_direct }}</div>
        </div>
        <div style="padding: 8px 10px; border-radius: 6px; background: rgba(6, 182, 212, 0.1); border: 1px solid rgba(6, 182, 212, 0.25)">
          <div style="font-size: 11px; color: #94a3b8">AI 自愈通过</div>
          <div style="font-size: 18px; font-weight: 600; color: #22d3ee">{{ report.passed_healed }}</div>
        </div>
        <div style="padding: 8px 10px; border-radius: 6px; background: rgba(239, 68, 68, 0.1); border: 1px solid rgba(239, 68, 68, 0.25)">
          <div style="font-size: 11px; color: #94a3b8">失败</div>
          <div style="font-size: 18px; font-weight: 600; color: #f87171">{{ report.failed }}</div>
        </div>
        <a-tooltip :title="`精确总耗时: ${(Number(report.duration_ms || 0) / 1000).toFixed(1)}s`">
          <div style="padding: 8px 10px; border-radius: 6px; background: rgba(148, 163, 184, 0.1); border: 1px solid rgba(148, 163, 184, 0.25); cursor: help">
            <div style="font-size: 11px; color: #94a3b8">跳过/拦截 · 测试时长</div>
            <div style="font-size: 15px; font-weight: 600">{{ report.skipped }} · {{ formatDuration(report.duration_ms) }}</div>
          </div>
        </a-tooltip>
        <a-tooltip
          :title="`输入 ${Number(report.token_usage?.prompt_tokens || 0).toLocaleString()} / 输出 ${Number(report.token_usage?.completion_tokens || 0).toLocaleString()}（编排 ${Number(report.planning_token_usage?.total_tokens || 0).toLocaleString()} · 自愈 ${Number(report.healing_token_usage?.total_tokens || 0).toLocaleString()}）`"
        >
          <div style="padding: 8px 10px; border-radius: 6px; background: rgba(245, 158, 11, 0.1); border: 1px solid rgba(245, 158, 11, 0.28); cursor: help">
            <div style="font-size: 11px; color: #94a3b8">总 Token 消耗</div>
            <div style="font-size: 16px; font-weight: 600; color: #fbbf24">
              {{ Number(report.token_usage?.total_tokens || 0).toLocaleString() }}
            </div>
            <div style="font-size: 10.5px; color: #94a3b8; white-space: nowrap; overflow: hidden; text-overflow: ellipsis">
              入 {{ Number(report.token_usage?.prompt_tokens || 0).toLocaleString() }} / 出 {{ Number(report.token_usage?.completion_tokens || 0).toLocaleString() }}
            </div>
          </div>
        </a-tooltip>
      </div>

      <!-- 局部重跑原地合并结果反馈条 -->
      <div
        v-if="partialRerunBanner"
        style="margin-bottom: 10px; padding: 8px 12px; border-radius: 8px; background: rgba(34, 197, 94, 0.1); border: 1px solid rgba(34, 197, 94, 0.3); display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; font-size: 12px"
      >
        <span style="color: #4ade80">
          <CheckCircleOutlined style="margin-right: 6px" />
          局部验证已合并回本报告：重跑 <strong>{{ partialRerunBanner.rerunCount }}</strong> 个受影响接口（耗时 {{ formatDuration(partialRerunBanner.durationMs) }}），总通过数
          <strong>{{ partialRerunBanner.beforePassed }} → {{ partialRerunBanner.afterPassed }}</strong>
          <span v-if="partialRerunBanner.deltaPassed > 0">（新增通过 +{{ partialRerunBanner.deltaPassed }}）</span>
        </span>
        <a-button size="small" type="text" style="color: #94a3b8" @click="partialRerunBanner = null">知道了</a-button>
      </div>

      <!-- P1：执行后环境变量体检 Diff & 一键补充入口卡片 -->
      <div
        v-if="varDiffLoading || (varDiffData && (stableSuggestionStats.total > 0 || stableSuggestionStats.dynamicCount > 0 || (lastApplySession && !lastApplySession.undone)))"
        style="margin-bottom: 12px; padding: 10px 12px; border-radius: 8px; background: rgba(56, 189, 248, 0.08); border: 1px solid rgba(56, 189, 248, 0.28); display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap"
      >
        <div style="font-size: 12.5px; flex: 1; min-width: 240px">
          <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap">
            <ExperimentOutlined style="color: #38bdf8" />
            <strong style="color: #e2e8f0">环境变量体检</strong>
            <span v-if="varDiffLoading" style="color: #94a3b8; font-size: 12px">正在对比目标环境差异...</span>
            <template v-else>
              <a-tag v-if="stableSuggestionStats.newWithVal > 0" color="green" style="margin: 0">
                新增·有实测值 {{ stableSuggestionStats.newWithVal }}
              </a-tag>
              <a-tag v-if="stableSuggestionStats.missingGap > 0" color="orange" style="margin: 0">
                待填缺口 {{ stableSuggestionStats.missingGap }}
              </a-tag>
              <a-tag v-if="stableSuggestionStats.valueDiff > 0" color="blue" style="margin: 0">
                值差异 {{ stableSuggestionStats.valueDiff }}
              </a-tag>
              <span v-if="stableSuggestionStats.boostCount > 0" style="font-size: 12px; color: #94a3b8">
                关联 <strong style="color: #38bdf8">{{ stableSuggestionStats.boostCount }}</strong> 个接口
              </span>
              <span v-if="stableSuggestionStats.blockerCount > 0" style="font-size: 11.5px; color: #64748b">
                · 另有 {{ stableSuggestionStats.blockerCount }} 条外部前置限制
              </span>
            </template>
          </div>
        </div>
        <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap">
          <a-popconfirm
            v-if="lastApplySession?.applyId && !lastApplySession.undone"
            title="确认撤销上次写入的环境变量？（后续被他人手动改过的项将安全保留）"
            ok-text="确认撤销"
            cancel-text="取消"
            @confirm="handleUndoLastApply"
          >
            <a-button size="small" :loading="undoingVars">
              <UndoOutlined /> 撤销上次补充
            </a-button>
          </a-popconfirm>
          <a-button
            v-if="lastApplySession && !lastApplySession.undone && lastApplySession.impactAssetIds.length > 0"
            size="small"
            type="primary"
            ghost
            :disabled="running"
            @click="handlePartialRerun(lastApplySession.impactAssetIds)"
          >
            <PlayCircleOutlined /> 仅重跑受影响的 {{ lastApplySession.impactAssetIds.length }} 个接口
          </a-button>
          <a-button size="small" type="primary" :loading="varDiffLoading" @click="openVarDrawer('report')">
            <ExperimentOutlined /> 查看 Diff 并补充变量
          </a-button>
        </div>
      </div>

      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; gap: 8px; flex-wrap: wrap">
        <a-radio-group v-model:value="statusFilter" size="small" button-style="solid">
          <a-radio-button value="all">全部 ({{ report.results?.length || 0 }})</a-radio-button>
          <a-radio-button value="passed">通过 ({{ report.passed_direct + report.passed_healed }})</a-radio-button>
          <a-radio-button value="failed">失败 ({{ report.failed }})</a-radio-button>
          <a-radio-button value="blocked">跳过/高危 ({{ report.skipped }})</a-radio-button>
        </a-radio-group>
        <span style="font-size: 11.5px; color: #94a3b8">{{ report.environment_name }} · {{ report.ai_model }} · 测试时长 {{ formatDuration(report.duration_ms) }}</span>
      </div>

      <div style="display: flex; flex-direction: column; gap: 8px">
        <div
          v-for="ep in filteredResults"
          :key="ep.asset_id"
          style="border: 1px solid rgba(148, 163, 184, 0.25); border-radius: 8px; padding: 10px 12px; background: rgba(148, 163, 184, 0.04)"
        >
          <div style="display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; margin-bottom: 6px">
            <div style="min-width: 0; flex: 1">
              <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap">
                <a-tag color="default" style="margin: 0">#{{ ep.order_index }}</a-tag>
                <a-tag color="blue" style="margin: 0">{{ ep.method }}</a-tag>
                <strong style="font-size: 13px">{{ ep.name }}</strong>
                <a-tag v-if="ep._justReran" color="purple" style="margin: 0">刚局部重跑</a-tag>
              </div>
              <div style="font-size: 11.5px; color: #94a3b8; margin-top: 2px; word-break: break-all">{{ ep.url }}</div>
            </div>
            <div style="display: flex; align-items: center; gap: 6px; flex-shrink: 0">
              <a-tooltip
                v-if="ep.token_usage?.total_tokens"
                :title="`输入 ${ep.token_usage.prompt_tokens} / 输出 ${ep.token_usage.completion_tokens}`"
              >
                <a-tag color="gold" style="margin: 0">
                  Token {{ Number(ep.token_usage.total_tokens).toLocaleString() }}
                </a-tag>
              </a-tooltip>
              <a-tag v-if="ep.bound_pre_script_name" color="orange" style="margin: 0">
                <ThunderboltOutlined /> {{ ep.bound_pre_script_name }}
              </a-tag>
              <a-tag :color="statusTag(ep.status).color" style="margin: 0">{{ statusTag(ep.status).text }}</a-tag>
            </div>
          </div>

          <div style="font-size: 12px; color: #94a3b8; margin-bottom: 6px">
            {{ ep.order_reason }}
          </div>

          <div v-if="ep.rounds?.length" style="display: flex; flex-direction: column; gap: 4px; background: rgba(148, 163, 184, 0.08); padding: 6px 8px; border-radius: 6px">
            <div v-for="rd in ep.rounds" :key="rd.round" style="font-size: 12px">
              <CheckCircleOutlined v-if="rd.passed" style="color: #4ade80; margin-right: 4px" />
              <CloseCircleOutlined v-else style="color: #f87171; margin-right: 4px" />
              <strong>第 {{ rd.round }} 轮：</strong>
              HTTP {{ rd.http_status ?? 'ERR' }} · $.code={{ rd.biz_code ?? '-' }} · {{ rd.elapsed_ms }}ms
              <span v-if="rd.error" style="color: #f87171">（{{ rd.error }}）</span>
              <span v-if="rd.token_usage?.total_tokens" style="color: #fbbf24; margin-left: 6px">
                [Token {{ rd.token_usage.total_tokens }}]
              </span>
              <div v-if="rd.ai_diagnosis" style="margin-left: 18px; color: #38bdf8">
                AI 诊断：{{ rd.ai_diagnosis }}
                <span v-if="rd.ai_actions?.length"> → [{{ rd.ai_actions.join('；') }}]</span>
              </div>
            </div>
          </div>

          <div v-if="ep.final_response_preview" style="margin-top: 6px; font-size: 11.5px; color: #94a3b8; background: rgba(148, 163, 184, 0.12); padding: 4px 8px; border-radius: 4px; word-break: break-all">
            响应摘要：{{ ep.final_response_preview }}
          </div>
        </div>
      </div>

      <div style="display: flex; justify-content: space-between; align-items: center; margin-top: 16px; padding-top: 12px; border-top: 1px solid rgba(148, 163, 184, 0.25); gap: 8px; flex-wrap: wrap">
        <span style="font-size: 12px; color: #94a3b8">
          结果已自动回写接口资产；如不满意可一键回滚本次修改。
        </span>
        <div style="display: flex; gap: 8px">
          <a-button :loading="saving" @click="handleDiscard">
            <StopOutlined /> 放弃并回滚
          </a-button>
          <a-button type="primary" @click="visible = false">
            <SaveOutlined /> 确认保留
          </a-button>
        </div>
      </div>
    </div>

    <!-- 环境变量体检 Diff & 多目标安全补充子抽屉 -->
    <a-drawer
      v-model:open="varDrawerOpen"
      :title="`环境变量体检与安全补充（基准环境：${varDiffData?.environment_name || '当前所选环境'}）`"
      width="840"
      :destroy-on-close="false"
    >
      <div style="display: flex; flex-direction: column; gap: 12px; padding-bottom: 16px">
        <!-- 顶部隔离保护说明 -->
        <div style="padding: 8px 12px; border-radius: 8px; background: rgba(148, 163, 184, 0.08); border: 1px solid rgba(148, 163, 184, 0.2); font-size: 12px; color: #94a3b8">
          安全机制：仅展示可复用的稳定配置参数（自动剔除运行时临时 ID 与动态签名）；已有同名变量<strong>默认保护不覆盖</strong>；覆盖时自动校验并发版本并支持 <strong>7 天内一键撤销</strong>。
        </div>

        <!-- 最近一次写入结果与快捷局部重跑反馈栏 -->
        <div
          v-if="lastApplySession && !lastApplySession.undone"
          style="padding: 10px 12px; border-radius: 8px; background: rgba(34, 197, 94, 0.1); border: 1px solid rgba(34, 197, 94, 0.3); display: flex; flex-direction: column; gap: 6px"
        >
          <div style="display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap">
            <span style="font-size: 12.5px; color: #4ade80; font-weight: 500">
              <CheckCircleOutlined style="margin-right: 4px" />
              本次已成功写入 {{ lastApplySession.appliedCount }} 项变量变更
              <span v-if="lastApplySession.skippedCount > 0" style="color: #fbbf24">
                （跳过 {{ lastApplySession.skippedCount }} 项已有/未填值）
              </span>
            </span>
            <div style="display: flex; align-items: center; gap: 6px">
              <a-popconfirm
                v-if="lastApplySession.applyId"
                title="确认一键回滚本次写入的所有变量？"
                ok-text="确认撤销"
                cancel-text="取消"
                @confirm="handleUndoLastApply"
              >
                <a-button size="small" :loading="undoingVars">
                  <UndoOutlined /> 撤销本次补充
                </a-button>
              </a-popconfirm>
              <a-button
                v-if="varDrawerSource === 'report' && lastApplySession.impactAssetIds.length > 0"
                size="small"
                type="primary"
                :disabled="running"
                @click="handlePartialRerun(lastApplySession.impactAssetIds)"
              >
                <PlayCircleOutlined /> 立即重跑受影响的 {{ lastApplySession.impactAssetIds.length }} 个接口
              </a-button>
            </div>
          </div>
          <div
            v-if="lastApplySession.details?.some((d: any) => d.status.startsWith('skipped'))"
            style="font-size: 11.5px; color: #cbd5e1; max-height: 72px; overflow-y: auto"
          >
            <div
              v-for="(dt, didx) in lastApplySession.details.filter((d: any) => d.status.startsWith('skipped'))"
              :key="didx"
            >
              • [{{ dt.env_name }}] <code>{{ dt.key }}</code>：{{ dt.reason }}
            </div>
          </div>
        </div>

        <!-- 分类筛选与批量工具栏 -->
        <div style="display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap">
          <a-radio-group v-model:value="varActiveTab" size="small" button-style="solid">
            <a-radio-button value="all_stable">
              稳定变量 ({{ editableVarRows.filter((r) => r.category === 'stable_config').length }})
            </a-radio-button>
            <a-radio-button value="new_with_value">
              新增有值 ({{ editableVarRows.filter((r) => r.category === 'stable_config' && r.status === 'new_with_value').length }})
            </a-radio-button>
            <a-radio-button value="missing_gap">
              待填缺口 ({{ editableVarRows.filter((r) => r.category === 'stable_config' && r.status === 'missing_gap').length }})
            </a-radio-button>
            <a-radio-button value="value_diff">
              环境已有 ({{ editableVarRows.filter((r) => r.category === 'stable_config' && r.status === 'value_diff').length }})
            </a-radio-button>
            <a-radio-button v-if="editableVarRows.some((r) => r.category === 'dynamic_session')" value="dynamic_session">
              动态会话指引 ({{ editableVarRows.filter((r) => r.category === 'dynamic_session').length }})
            </a-radio-button>
            <a-radio-button v-if="varDiffData?.external_blockers?.length" value="blockers">
              外部前置说明 ({{ stableSuggestionStats.blockerCount }})
            </a-radio-button>
          </a-radio-group>

          <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap">
            <a-input
              v-model:value="varSearchKeyword"
              size="small"
              allow-clear
              placeholder="搜索变量名 / 描述..."
              style="width: 165px"
            />
            <a-button size="small" @click="addCustomVarRow">
              <PlusOutlined /> 自定义变量
            </a-button>
            <a-button size="small" @click="selectAllFilledRows">全选有值项</a-button>
            <a-button size="small" @click="clearAllCheckedRows">清空勾选</a-button>
            <a-button size="small" title="复制变量清单（便于归档或发给管理员配置）" @click="copyMissingVarChecklist">
              <CopyOutlined /> 复制清单
            </a-button>
          </div>
        </div>

        <!-- 外部非变量前置阻塞说明视图 -->
        <div v-if="varActiveTab === 'blockers'" style="display: flex; flex-direction: column; gap: 8px">
          <div style="font-size: 12px; color: #94a3b8">
            以下失败接口属于<strong>非静态变量问题</strong>（如一次性第三方 OAuth 授权码、服务端 500、账号生命周期冲突等），已自动从变量清单中剥离避免污染环境变量：
          </div>
          <div
            v-for="blk in varDiffData?.external_blockers || []"
            :key="blk.key"
            style="padding: 10px 12px; border-radius: 8px; border: 1px solid rgba(148, 163, 184, 0.25); background: rgba(148, 163, 184, 0.05)"
          >
            <div style="display: flex; justify-content: space-between; align-items: center">
              <strong style="font-size: 13px">{{ blk.title }}</strong>
              <a-tag color="default" style="margin: 0">涉及 {{ blk.count }} 个接口</a-tag>
            </div>
            <div style="font-size: 12px; color: #94a3b8; margin-top: 4px">{{ blk.description }}</div>
          </div>
        </div>

        <!-- 变量列表主视图 -->
        <a-spin v-else :spinning="varDiffLoading">
          <div v-if="filteredVarRows.length === 0" style="padding: 36px 0; text-align: center; color: #94a3b8; font-size: 13px">
            当前分类下暂无待补充变量（与环境现有值一致的变量已自动折叠）
          </div>

          <div v-else style="display: flex; flex-direction: column; gap: 8px; max-height: 430px; overflow-y: auto; padding-right: 4px">
            <div
              v-for="row in filteredVarRows"
              :key="row._rowId"
              :style="{
                padding: '10px 12px',
                borderRadius: '8px',
                border: row.checked ? '1px solid rgba(56, 189, 248, 0.5)' : '1px solid rgba(148, 163, 184, 0.22)',
                background: row.checked ? 'rgba(56, 189, 248, 0.06)' : 'rgba(148, 163, 184, 0.03)',
              }"
            >
              <!-- 第一行：勾选 + 变量键名 + 状态徽标 + 推荐位置 + 影响接口数 + 加密开关 -->
              <div style="display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; margin-bottom: 6px">
                <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0">
                  <a-checkbox
                    :checked="row.checked"
                    @change="(e: any) => onRowCheckChange(row, e.target.checked)"
                  />
                  <a-input
                    v-if="row.isCustom"
                    v-model:value="row.key"
                    size="small"
                    placeholder="输入变量名 (如 redirect_uri)"
                    style="width: 190px; font-family: monospace"
                    @change="onRowValueInput(row)"
                  />
                  <code v-else style="font-size: 13px; font-weight: 600; color: #38bdf8">{{ row.key }}</code>

                  <span v-if="!row.isCustom && row.label && row.label !== row.key" style="font-size: 12px; color: #cbd5e1">
                    {{ row.label }}
                  </span>

                  <a-tag v-if="row.category === 'dynamic_session'" color="purple" style="margin: 0">动态会话型</a-tag>
                  <a-tag v-else-if="row.status === 'new_with_value'" color="green" style="margin: 0">新增·有实测值</a-tag>
                  <a-tag v-else-if="row.status === 'value_diff'" color="blue" style="margin: 0">
                    环境已有（{{ row.current_source === 'global' ? '全局预设' : '当前环境' }}）
                  </a-tag>
                  <a-tag v-else color="orange" style="margin: 0">缺口·待填写</a-tag>

                  <a-tag :color="row.recommended_scope === 'global' ? 'cyan' : 'default'" style="margin: 0; font-size: 11px">
                    {{ row.recommended_scope === 'global' ? '推荐放全局预设' : '推荐按环境' }}
                  </a-tag>
                </div>

                <div style="display: flex; align-items: center; gap: 8px; flex-shrink: 0">
                  <a-popover v-if="row.impact_count > 0" title="关联受影响接口示例" trigger="hover">
                    <template #content>
                      <div style="max-width: 420px; font-size: 12px; display: flex; flex-direction: column; gap: 4px">
                        <div v-for="iep in row.impact_endpoints" :key="iep.asset_id" style="word-break: break-all">
                          <a-tag size="small" color="blue">{{ iep.method }}</a-tag>
                          <strong>{{ iep.name }}</strong>
                          <span style="color: #94a3b8; margin-left: 4px">{{ iep.url }}</span>
                        </div>
                        <div v-if="row.impact_count > row.impact_endpoints.length" style="color: #94a3b8">
                          ...共关联 {{ row.impact_count }} 个接口
                        </div>
                      </div>
                    </template>
                    <a-tag color="geekblue" style="margin: 0; cursor: pointer">关联 {{ row.impact_count }} 个接口</a-tag>
                  </a-popover>

                  <a-checkbox v-model:checked="row.is_encrypted" style="font-size: 11.5px">
                    <LockOutlined /> 加密
                  </a-checkbox>

                  <a-button
                    v-if="row.isCustom"
                    size="small"
                    type="text"
                    danger
                    @click="removeCustomVarRow(row._rowId)"
                  >
                    移除
                  </a-button>
                </div>
              </div>

              <!-- 差异提示：展示现有旧值 + 覆盖开关 -->
              <div
                v-if="row.status === 'value_diff'"
                style="font-size: 11.5px; color: #93c5fd; margin-bottom: 6px; padding: 4px 8px; border-radius: 4px; background: rgba(59, 130, 246, 0.1); display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap"
              >
                <span style="word-break: break-all">
                  现有值（{{ row.current_source === 'global' ? '本空间全局公共' : '当前环境' }}）：
                  <code>{{ row.current_value ?? '(空)' }}</code>
                </span>
                <a-checkbox
                  :checked="row.overwrite"
                  style="font-size: 11.5px; color: #fbbf24"
                  @change="(e: any) => onRowOverwriteChange(row, e.target.checked)"
                >
                  允许覆盖现有值
                </a-checkbox>
              </div>

              <!-- 动态会话型指引提示 -->
              <div
                v-if="row.guidance"
                style="font-size: 11.5px; color: #d8b4fe; margin-bottom: 6px; padding: 4px 8px; border-radius: 4px; background: rgba(168, 85, 247, 0.1)"
              >
                {{ row.guidance }}
              </div>

              <!-- 第二行：变量值输入框 + 分环境填值开关 -->
              <div style="display: flex; align-items: center; gap: 8px">
                <a-input
                  v-model:value="row.value"
                  size="small"
                  allow-clear
                  :placeholder="row.placeholder_hint || '请输入变量值'"
                  :status="row.checked && !String(row.value || '').trim() ? 'warning' : ''"
                  style="flex: 1; font-family: monospace"
                  @input="onRowValueInput(row)"
                />
                <a-button
                  v-if="selectedTargetEnvList.length > 1"
                  size="small"
                  type="link"
                  style="padding: 0 4px; font-size: 12px"
                  @click="row.showPerEnv = !row.showPerEnv"
                >
                  {{ row.showPerEnv ? '收起分环境值' : '按环境分别填值' }}
                </a-button>
              </div>

              <div
                v-if="row.checked && !String(row.value || '').trim() && !row.showPerEnv"
                style="font-size: 11px; color: #fbbf24; margin-top: 3px"
              >
                尚未填写变量值，提交时将自动跳过此项
              </div>

              <!-- 多环境差异化填值展开区 -->
              <div
                v-if="row.showPerEnv && selectedTargetEnvList.length > 1"
                style="margin-top: 6px; padding: 6px 8px; border-radius: 6px; background: rgba(148, 163, 184, 0.08); display: flex; flex-direction: column; gap: 6px"
              >
                <div
                  v-for="tenv in selectedTargetEnvList"
                  :key="tenv.id"
                  style="display: flex; align-items: center; gap: 8px; font-size: 12px"
                >
                  <span style="width: 170px; color: #cbd5e1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap">
                    {{ tenv.name }}
                  </span>
                  <a-input
                    v-model:value="row.perEnvValues[tenv.id]"
                    size="small"
                    :placeholder="`留空则默认使用上方主值 (${row.value || '空'})`"
                    style="flex: 1; font-family: monospace"
                  />
                </div>
              </div>

              <!-- 第三行：一键填充候选值（实测值 / OpenAPI 枚举 / 同空间其他环境现成值） + 原因说明 -->
              <div style="margin-top: 6px; display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap">
                <span style="font-size: 11.5px; color: #94a3b8">{{ row.reason }}</span>
                <div v-if="row.candidates?.length || row.sibling_hints?.length" style="display: flex; align-items: center; gap: 4px; flex-wrap: wrap">
                  <span style="font-size: 11px; color: #64748b">候选点击填充：</span>
                  <a-tag
                    v-for="sh in row.sibling_hints"
                    :key="`sib-${sh.env_name}-${sh.value}`"
                    color="cyan"
                    style="margin: 0; cursor: pointer; font-size: 11px"
                    @click="applyCandidateToRow(row, sh.value)"
                  >
                    {{ sh.env_name }}: {{ String(sh.value).slice(0, 24) }}
                  </a-tag>
                  <a-tag
                    v-for="cand in row.candidates.filter((c: string) => !row.sibling_hints?.some((s: any) => s.value === c))"
                    :key="`cand-${cand}`"
                    color="default"
                    style="margin: 0; cursor: pointer; font-size: 11px"
                    @click="applyCandidateToRow(row, cand)"
                  >
                    {{ String(cand).slice(0, 24) }}
                  </a-tag>
                </div>
              </div>
            </div>
          </div>
        </a-spin>

        <!-- 底部写入目标选择区（可选写入当前环境 / 本空间全局公共预设值 / 同空间多环境 / 基线空间） -->
        <div style="margin-top: 4px; padding: 12px; border-radius: 8px; background: rgba(148, 163, 184, 0.08); border: 1px solid rgba(148, 163, 184, 0.24); display: flex; flex-direction: column; gap: 10px">
          <div style="font-size: 12.5px; font-weight: 600; color: #e2e8f0">
            写入目标位置（可多选，同名变量优先级：具体环境 &gt; 本空间全局公共预设值）
          </div>

          <div style="display: flex; flex-direction: column; gap: 8px; font-size: 12.5px">
            <div style="display: flex; align-items: center; gap: 16px; flex-wrap: wrap">
              <a-tooltip :title="!varDiffData?.targets_meta?.current_env?.can_edit ? '您没有当前环境的编辑权限' : ''">
                <a-checkbox
                  v-model:checked="applyTargets.writeCurrent"
                  :disabled="!varDiffData?.targets_meta?.current_env?.can_edit"
                >
                  当前环境（{{ varDiffData?.targets_meta?.current_env?.name || '未选' }}）
                </a-checkbox>
              </a-tooltip>

              <a-tooltip
                :title="
                  varDiffData?.targets_meta?.global_env?.same_as_current
                    ? '当前选中环境本身就是本空间全局公共环境'
                    : !varDiffData?.targets_meta?.global_env?.can_edit
                      ? '您没有本空间全局公共环境的编辑权限'
                      : '写入后将作为本空间所有执行的默认预设值（不会覆盖具体环境已有同名变量）'
                "
              >
                <a-checkbox
                  v-model:checked="applyTargets.writeGlobal"
                  :disabled="varDiffData?.targets_meta?.global_env?.same_as_current || !varDiffData?.targets_meta?.global_env?.can_edit"
                >
                  应用到本空间全局公共环境（空间预设值）
                </a-checkbox>
              </a-tooltip>
            </div>

            <div
              v-if="varDiffData?.targets_meta?.sibling_envs?.length"
              style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap"
            >
              <span style="font-size: 12px; color: #94a3b8; width: 130px">同步到同空间其他环境：</span>
              <a-select
                v-model:value="applyTargets.siblingEnvIds"
                mode="multiple"
                size="small"
                allow-clear
                placeholder="可选：勾选同空间其他环境一并补齐缺口"
                style="min-width: 280px; flex: 1"
              >
                <a-select-option
                  v-for="senv in varDiffData.targets_meta.sibling_envs"
                  :key="senv.id"
                  :value="senv.id"
                  :disabled="!senv.can_edit"
                >
                  {{ senv.name }}{{ !senv.can_edit ? ' (只读)' : '' }}
                </a-select-option>
              </a-select>
            </div>

            <div
              v-if="varDiffData?.targets_meta?.can_write_baseline"
              style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap"
            >
              <a-checkbox v-model:checked="applyTargets.writeBaseline">
                同步沉淀到基线空间模板：
              </a-checkbox>
              <a-select
                v-if="applyTargets.writeBaseline"
                v-model:value="applyTargets.baselineTargetValue"
                size="small"
                style="min-width: 260px"
              >
                <a-select-option value="__baseline_global__">基线空间 · 全局公共环境（基线预设值）</a-select-option>
                <a-select-option
                  v-for="benv in (varDiffData.targets_meta.baseline_envs || []).filter((b: any) => !b.is_global)"
                  :key="benv.id"
                  :value="benv.id"
                >
                  {{ benv.name }}
                </a-select-option>
              </a-select>
            </div>
          </div>

          <div
            v-if="varDiffData && !varDiffData.targets_meta?.current_env?.can_edit && !hasAnyWritableTarget"
            style="font-size: 12px; color: #fbbf24"
          >
            您对当前所选环境无写入权限；可点击上方「复制清单」发给空间管理员补充，或切换到个人开发空间环境执行。
          </div>

          <div style="display: flex; justify-content: space-between; align-items: center; padding-top: 8px; border-top: 1px solid rgba(148, 163, 184, 0.2); gap: 8px; flex-wrap: wrap">
            <span style="font-size: 12px; color: #94a3b8">
              已就绪 <strong style="color: #38bdf8">{{ readyToSubmitRows.length }}</strong> 项有效变量（未填值项不会写入）
            </span>
            <div style="display: flex; gap: 8px">
              <a-button @click="varDrawerOpen = false">关闭</a-button>
              <a-button
                type="primary"
                :loading="applyingVars"
                :disabled="!hasAnyWritableTarget || readyToSubmitRows.length === 0"
                @click="handleApplyVariables"
              >
                <SaveOutlined /> 确认写入所选变量 ({{ readyToSubmitRows.length }})
              </a-button>
            </div>
          </div>
        </div>
      </div>
    </a-drawer>
  </a-drawer>
</template>
