<script setup lang="ts">
import { ref, computed, watch, onUnmounted } from 'vue'
import { message } from 'ant-design-vue'
import {
  RobotOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  SaveOutlined,
  StopOutlined,
  ThunderboltOutlined,
  ReloadOutlined,
} from '@ant-design/icons-vue'
import { apiSyncApi } from '@/api/apiSyncApi'
import { environmentApi } from '@/api/apiTestApi'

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
  if (!key) {
    selectedHistoryKey.value = undefined
    report.value = null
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
    return
  }
  loadingReport.value = true
  try {
    const st = await apiSyncApi.getAiAutoTestStatus(key)
    if (st?.report) {
      reportCache.value[key] = st.report
      report.value = st.report
      statusFilter.value = 'all'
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
        const res = st.report
        report.value = res
        statusFilter.value = 'all'
        saveReportToHistory(res, {
          jobId,
          space: st.space ?? opts?.meta?.space,
          projectId: st.project_id ?? opts?.meta?.projectId,
          scopeType: st.scope_type ?? opts?.meta?.scopeType,
          scopeId: st.scope_id ?? opts?.meta?.scopeId,
          scopeLabel: st.scope_label ?? opts?.meta?.scopeLabel,
          runnerName: st.runner_name,
          createdAt: st.created_at,
        })
        await fetchServerJobs()
        emit('saved')
        message.success(
          `${opts?.resumed ? '后台 AI 自动测试已完成' : 'AI 自动测试完成'}：通过 ${res.passed_direct + res.passed_healed}（自愈 ${res.passed_healed}），失败 ${res.failed}`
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
        if (!running.value) {
          report.value = null
          selectedHistoryKey.value = undefined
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
  </a-drawer>
</template>
