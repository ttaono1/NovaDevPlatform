<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import {
  AuditOutlined,
  BarChartOutlined,
  DashboardOutlined,
  DownloadOutlined,
  EyeOutlined,
  HddOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  SettingOutlined,
  StopOutlined,
  SyncOutlined,
  WarningOutlined,
} from '@ant-design/icons-vue'
import * as echarts from 'echarts'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'

const activeTab = ref<'reports' | 'conversations' | 'auditLogs' | 'storage' | 'resources'>('reports')

// ==================== 1. AI 用量可视化报表 ====================
const reportLoading = ref(false)
const exportingCsv = ref(false)
const reportDays = ref(30)
const reportSource = ref<string | undefined>(undefined)
const reportData = ref<any>({
  summary: {
    requests: 0,
    input_tokens: 0,
    output_tokens: 0,
    cache_read_tokens: 0,
    total_tokens: 0,
    cost_usd: 0,
    active_users: 0,
    avg_latency_ms: 0,
  },
  daily_trend: [],
  by_user: [],
  by_model: [],
  by_source: [],
  recent_records: [],
})

const trendChartRef = ref<HTMLDivElement | null>(null)
const userChartRef = ref<HTMLDivElement | null>(null)
const pieChartRef = ref<HTMLDivElement | null>(null)
let trendChart: echarts.ECharts | null = null
let userChart: echarts.ECharts | null = null
let pieChart: echarts.ECharts | null = null

const userRankCols = [
  { title: '用户', dataIndex: 'full_name', key: 'full_name' },
  { title: '账号', dataIndex: 'username', key: 'username' },
  { title: '调用次数', dataIndex: 'requests', key: 'requests', width: 100 },
  { title: '输入 Token', dataIndex: 'input_tokens', key: 'input_tokens', width: 120 },
  { title: '输出 Token', dataIndex: 'output_tokens', key: 'output_tokens', width: 120 },
  { title: '总 Token', dataIndex: 'total_tokens', key: 'total_tokens', width: 120 },
  { title: '估算费用 (USD)', dataIndex: 'cost_usd', key: 'cost_usd', width: 130 },
]

const recentCols = [
  { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 170 },
  { title: '用户', dataIndex: 'username', key: 'username', width: 110 },
  { title: '来源', dataIndex: 'source', key: 'source', width: 120 },
  { title: '模型', dataIndex: 'model', key: 'model' },
  { title: '输入 / 输出 / 总 Token', key: 'tokens', width: 190 },
  { title: '费用 (USD)', dataIndex: 'cost_usd', key: 'cost_usd', width: 100 },
  { title: '耗时 (ms)', dataIndex: 'latency_ms', key: 'latency_ms', width: 95 },
  { title: '状态', dataIndex: 'status_code', key: 'status_code', width: 80 },
]

function formatNum(n: number | undefined): string {
  const v = Number(n || 0)
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(2)}M`
  if (v >= 1_000) return `${(v / 1_000).toFixed(1)}K`
  return String(v)
}

function formatTime(iso?: string | null): string {
  if (!iso) return '-'
  return iso.replace('T', ' ').slice(0, 19)
}

async function loadUsageReport() {
  reportLoading.value = true
  try {
    const res: any = await aiPlatformApi.getAdminUsageReport({
      days: reportDays.value,
      source: reportSource.value || undefined,
    })
    reportData.value = res?.data || res || reportData.value
    await nextTick()
    renderCharts()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载 AI 用量报表失败')
  } finally {
    reportLoading.value = false
  }
}

function renderCharts() {
  if (activeTab.value !== 'reports') return
  const trend = reportData.value.daily_trend || []
  const byUser = (reportData.value.by_user || []).slice(0, 10)
  const byModel = reportData.value.by_model || []

  if (trendChartRef.value) {
    if (!trendChart) trendChart = echarts.init(trendChartRef.value)
    trendChart.setOption({
      backgroundColor: 'transparent',
      tooltip: { trigger: 'axis' },
      legend: { data: ['总 Token', '调用次数'], textStyle: { color: '#bbb' } },
      grid: { left: 54, right: 54, top: 36, bottom: 28 },
      xAxis: {
        type: 'category',
        data: trend.map((i: any) => i.date),
        axisLabel: { color: '#999' },
        axisLine: { lineStyle: { color: '#333' } },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Token',
          nameTextStyle: { color: '#999' },
          axisLabel: { color: '#999' },
          splitLine: { lineStyle: { color: '#262626' } },
        },
        {
          type: 'value',
          name: '次数',
          nameTextStyle: { color: '#999' },
          axisLabel: { color: '#999' },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: '总 Token',
          type: 'bar',
          barMaxWidth: 26,
          itemStyle: { color: '#177ddc', borderRadius: [4, 4, 0, 0] },
          data: trend.map((i: any) => i.total_tokens),
        },
        {
          name: '调用次数',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          itemStyle: { color: '#52c41a' },
          data: trend.map((i: any) => i.requests),
        },
      ],
    })
  }

  if (userChartRef.value) {
    if (!userChart) userChart = echarts.init(userChartRef.value)
    const reversed = [...byUser].reverse()
    userChart.setOption({
      backgroundColor: 'transparent',
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      grid: { left: 95, right: 24, top: 18, bottom: 24 },
      xAxis: {
        type: 'value',
        axisLabel: { color: '#999' },
        splitLine: { lineStyle: { color: '#262626' } },
      },
      yAxis: {
        type: 'category',
        data: reversed.map((u: any) => u.username || u.full_name),
        axisLabel: { color: '#ccc' },
        axisLine: { lineStyle: { color: '#333' } },
      },
      series: [
        {
          name: '总 Token',
          type: 'bar',
          barMaxWidth: 18,
          itemStyle: { color: '#9254de', borderRadius: [0, 4, 4, 0] },
          data: reversed.map((u: any) => u.total_tokens),
        },
      ],
    })
  }

  if (pieChartRef.value) {
    if (!pieChart) pieChart = echarts.init(pieChartRef.value)
    pieChart.setOption({
      backgroundColor: 'transparent',
      tooltip: { trigger: 'item', formatter: '{b}: {c} tok ({d}%)' },
      legend: { bottom: 0, textStyle: { color: '#bbb', fontSize: 11 } },
      series: [
        {
          name: '模型消耗占比',
          type: 'pie',
          radius: ['42%', '68%'],
          center: ['50%', '44%'],
          label: { color: '#ccc', fontSize: 11 },
          data: byModel.length
            ? byModel.map((m: any) => ({ name: m.model, value: m.total_tokens || m.requests }))
            : [{ name: '暂无数据', value: 0 }],
        },
      ],
    })
  }
}

async function handleExportCsv() {
  exportingCsv.value = true
  try {
    const resp: any = await aiPlatformApi.exportAdminUsageCsv({
      days: reportDays.value,
      source: reportSource.value || undefined,
    })
    const blob = resp instanceof Blob ? resp : new Blob([resp?.data ?? resp], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `ai_usage_report_${reportDays.value}d.csv`
    a.click()
    URL.revokeObjectURL(url)
    message.success('AI 用量报表 CSV 已导出')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '导出 CSV 失败')
  } finally {
    exportingCsv.value = false
  }
}

// ==================== 2. 全员对话审计 ====================
const convLoading = ref(false)
const syncingTerminal = ref(false)
const convKind = ref<'all' | 'assistant' | 'claude' | 'terminal_cli'>('all')
const convDays = ref(30)
const convKeyword = ref('')
const conversations = ref<any[]>([])

const detailDrawerOpen = ref(false)
const detailLoading = ref(false)
const convDetail = ref<any>(null)

const convCols = [
  { title: '类型', dataIndex: 'kind', key: 'kind', width: 120 },
  { title: '用户', key: 'owner', width: 140 },
  { title: '会话标题', dataIndex: 'title', key: 'title' },
  { title: '轮次 / 消息数', dataIndex: 'turns_count', key: 'turns_count', width: 115 },
  { title: '工作目录 / 范围', key: 'scope', width: 220 },
  { title: '最近活跃时间', dataIndex: 'updated_at', key: 'updated_at', width: 170 },
  { title: '操作', key: 'action', width: 110 },
]

async function handleSyncTerminalAudits() {
  syncingTerminal.value = true
  try {
    const res: any = await aiPlatformApi.syncTerminalCliAudits()
    const stat = res?.data || res || {}
    message.success(
      `终端 CLI 增量同步完成：在线执行机 ${stat.synced_servers || 0} 台，更新会话 ${stat.synced_sessions || 0} 个，新增摘要 ${stat.new_messages || 0} 条`,
    )
    await loadAuditConversations()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '同步终端 CLI 对话记录失败')
  } finally {
    syncingTerminal.value = false
  }
}

async function loadAuditConversations() {
  convLoading.value = true
  try {
    const res: any = await aiPlatformApi.listAuditConversations({
      kind: convKind.value,
      days: convDays.value,
      keyword: convKeyword.value.trim() || undefined,
      limit: 150,
    })
    conversations.value = Array.isArray(res) ? res : res?.data || []
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载全员对话列表失败')
  } finally {
    convLoading.value = false
  }
}

async function openConversationDetail(row: any) {
  detailDrawerOpen.value = true
  detailLoading.value = true
  convDetail.value = null
  try {
    const res: any = await aiPlatformApi.getAuditConversationDetail(row.kind, row.id)
    convDetail.value = res?.data || res
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '读取对话详情失败')
  } finally {
    detailLoading.value = false
  }
}

// ==================== 3. 行为审计日志 ====================
const logsLoading = ref(false)
const logEventCategory = ref<string | undefined>(undefined)
const logKeyword = ref('')
const logDays = ref(30)
const auditLogs = ref<any[]>([])

const auditEventCategories = [
  { value: 'claude.', label: 'Claude 会话与工具审批' },
  { value: 'host.', label: '执行服务器与接入' },
  { value: 'mcp.', label: 'MCP 策略拦截' },
  { value: 'assistant.', label: '智能助手写意图' },
  { value: 'terminal.', label: 'Web 终端会话' },
  { value: 'gateway.', label: 'LLM 网关与配额治理' },
  { value: 'apikey.', label: '个人 API Key 密钥' },
  { value: 'mcp_token.', label: 'MCP 个人令牌' },
  { value: 'file.', label: '文件删除与外链/部门分享' },
  { value: 'git_cred.', label: 'Git 凭据托管' },
  { value: 'policy.', label: '用户权限策略' },
  { value: 'approval.', label: '治理审批流' },
  { value: 'feishu.', label: '飞书自建应用与绑定' },
  { value: 'resource.', label: '服务器资源治理与查杀' },
]

const eventLabelMap: Record<string, { label: string; color: string }> = {
  'claude.session_created': { label: '新建 Claude 会话', color: 'purple' },
  'claude.session_deleted': { label: '删除 Claude 会话', color: 'volcano' },
  'claude.session_restarted': { label: '重启 Claude 会话', color: 'orange' },
  'claude.approval_decided': { label: 'Claude 工具审批', color: 'magenta' },
  'claude.policy_blocked': { label: '策略自动拦截', color: 'red' },
  'mcp.policy_blocked': { label: 'MCP 策略拦截', color: 'red' },
  'host.server_registered': { label: '注册执行服务器', color: 'green' },
  'host.server_updated': { label: '更新执行服务器', color: 'blue' },
  'host.server_token_reset': { label: '重置服务器令牌', color: 'orange' },
  'host.personal_server_registered': { label: '接入个人服务器', color: 'purple' },
  'host.server_deleted': { label: '删除执行服务器', color: 'volcano' },
  'assistant.intent_confirmed': { label: '确认 AI 写意图', color: 'blue' },
  'assistant.intent_cancelled': { label: '驳回 AI 写意图', color: 'default' },
  'terminal.session_created': { label: '开启 Web 终端', color: 'cyan' },
  'terminal.session_closed': { label: '关闭 Web 终端', color: 'default' },
  'apikey.created': { label: '创建 API Key', color: 'geekblue' },
  'apikey.toggled': { label: '启停 API Key', color: 'gold' },
  'apikey.deleted': { label: '吊销 API Key', color: 'red' },
  'mcp_token.created': { label: '签发 MCP 令牌', color: 'geekblue' },
  'mcp_token.revoked': { label: '吊销 MCP 令牌', color: 'red' },
  'gateway.provider_created': { label: '新增模型池', color: 'green' },
  'gateway.provider_updated': { label: '更新模型池', color: 'blue' },
  'gateway.provider_deleted': { label: '删除模型池', color: 'red' },
  'gateway.quota_default_updated': { label: '更新全员额度', color: 'gold' },
  'gateway.quota_adjusted': { label: '单人临时加额', color: 'gold' },
  'file.deleted': { label: '删除空间文件', color: 'volcano' },
  'file.share_created': { label: '创建文件分享', color: 'cyan' },
  'file.share_revoked': { label: '撤销文件分享', color: 'default' },
  'git_cred.upserted': { label: '配置 Git 凭据', color: 'geekblue' },
  'git_cred.deleted': { label: '删除 Git 凭据', color: 'red' },
  'policy.updated': { label: '变更用户策略', color: 'orange' },
  'approval.created': { label: '发起治理审批', color: 'blue' },
  'approval.approved': { label: '治理审批通过', color: 'green' },
  'approval.rejected': { label: '治理审批拒绝', color: 'red' },
  'feishu.config_updated': { label: '修改飞书配置', color: 'blue' },
  'feishu.binding_updated': { label: '绑定飞书成员', color: 'cyan' },
  'feishu.binding_deleted': { label: '解绑飞书成员', color: 'volcano' },
  'resource.process_killed': { label: '资源治理查杀', color: 'red' },
}

const auditLogCols = [
  { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 170 },
  { title: '操作人', dataIndex: 'actor_username', key: 'actor_username', width: 120 },
  { title: '安全事件', dataIndex: 'event_type', key: 'event_type', width: 175 },
  { title: '结果', dataIndex: 'action_result', key: 'action_result', width: 85 },
  { title: '脱敏行为摘要', dataIndex: 'summary', key: 'summary' },
]

async function loadAuditLogs() {
  logsLoading.value = true
  try {
    const res: any = await aiPlatformApi.listAuditLogs({
      event_type: logEventCategory.value || undefined,
      keyword: logKeyword.value.trim() || undefined,
      days: logDays.value,
      limit: 200,
    })
    auditLogs.value = Array.isArray(res) ? res : res?.data || []
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载审计日志失败')
  } finally {
    logsLoading.value = false
  }
}

// ==================== 4. 空间容量统计 ====================
const storageLoading = ref(false)
const storageServerFilter = ref<string | undefined>(undefined)
const storageKeyword = ref('')
const storageData = ref<any>({
  scanned_at: null,
  summary: {
    total_servers: 0,
    online_servers: 0,
    total_users_provisioned: 0,
    total_user_bytes: 0,
    disk_total_bytes: 0,
    disk_used_bytes: 0,
    disk_free_bytes: 0,
  },
  servers: [],
  by_user: [],
})

const storageCols = [
  { title: '成员', key: 'user', width: 170 },
  { title: '所属服务器', dataIndex: 'server_name', key: 'server_name', width: 175 },
  { title: '个人隔离目录', dataIndex: 'home_dir', key: 'home_dir', width: 220 },
  { title: '已占容量', key: 'used_bytes', width: 130 },
  { title: '占磁盘比例', key: 'pct_of_disk', width: 160 },
  { title: '主要大目录分布（Top 3）', key: 'top_subdirs' },
]

function formatBytes(bytes?: number | null): string {
  const b = Number(bytes || 0)
  if (b <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0
  let v = b
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i += 1
  }
  return `${v >= 100 || i === 0 ? v.toFixed(0) : v.toFixed(2)} ${units[i]}`
}

const filteredStorageUsers = computed(() => {
  const kw = storageKeyword.value.trim().toLowerCase()
  const srv = storageServerFilter.value
  return (storageData.value.by_user || []).filter((u: any) => {
    if (srv && u.server_id !== srv) return false
    if (!kw) return true
    return (
      String(u.username || '').toLowerCase().includes(kw) ||
      String(u.full_name || '').toLowerCase().includes(kw) ||
      String(u.home_dir || '').toLowerCase().includes(kw) ||
      String(u.server_name || '').toLowerCase().includes(kw)
    )
  })
})

async function loadStorageUsage(forceRefresh = false) {
  storageLoading.value = true
  try {
    const res: any = await aiPlatformApi.getAdminStorageUsage({
      force_refresh: forceRefresh || undefined,
    })
    storageData.value = res?.data || res || storageData.value
    if (forceRefresh) message.success('全员空间容量统计已刷新')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载空间容量统计失败')
  } finally {
    storageLoading.value = false
  }
}

// ==================== 5. 服务器实时资源监控与高危用户治理 ====================
const resourceLoading = ref(false)
const resourceServerFilter = ref<string | undefined>(undefined)
const resourceRiskFilter = ref<'all' | 'warning' | 'critical'>('all')
const resourceKeyword = ref('')
const resourceAutoRefreshSec = ref<number>(0)
let resourceRefreshTimer: ReturnType<typeof setInterval> | null = null

const thresholdModalOpen = ref(false)
const resourceThresholds = ref({
  mem_warn_pct: 20,
  mem_crit_pct: 35,
  cpu_warn_pct: 150,
  cpu_crit_pct: 300,
  proc_crit_count: 50,
})

const resourceData = ref<any>({
  scanned_at: null,
  thresholds: { ...resourceThresholds.value },
  summary: {
    total_servers: 0,
    online_servers: 0,
    critical_users: 0,
    warning_users: 0,
    total_user_procs: 0,
    total_user_mem_bytes: 0,
  },
  servers: [],
  by_user: [],
})

const resourceCols = [
  { title: '风险预警', key: 'risk', width: 115 },
  { title: '用户', key: 'user', width: 175 },
  { title: '执行服务器', dataIndex: 'server_name', key: 'server_name', width: 150 },
  { title: '内存消耗', key: 'mem', width: 180 },
  { title: 'CPU 占用', key: 'cpu', width: 95 },
  { title: '进程 / 会话', key: 'procs', width: 185 },
  { title: '主要高耗进程', key: 'top_procs' },
  { title: '处置操作', key: 'actions', width: 225, fixed: 'right' as const },
]

const procDetailCols = [
  { title: 'PID', dataIndex: 'pid', key: 'pid', width: 80 },
  { title: '分类', key: 'category', width: 85 },
  { title: 'CPU %', key: 'cpu_pct', width: 80 },
  { title: '内存', key: 'mem_rss_bytes', width: 95 },
  { title: '运行时长', key: 'elapsed_sec', width: 90 },
  { title: '进程命令（已脱敏）', key: 'cmdline' },
  { title: '操作', key: 'op', width: 84 },
]

const procCategoryMeta: Record<string, { label: string; color: string }> = {
  claude: { label: 'Claude', color: 'purple' },
  browser: { label: '浏览器', color: 'magenta' },
  build: { label: '构建/运行', color: 'geekblue' },
  terminal: { label: '终端', color: 'cyan' },
  other: { label: '其他', color: 'default' },
}

const procDrawerOpen = ref(false)
const activeResourceUser = ref<any | null>(null)

const killModalOpen = ref(false)
const killSubmitting = ref(false)
const killForm = ref<{
  record: any | null
  scope: 'pid' | 'ai_sessions' | 'all_user_procs'
  pid?: number
  procComm?: string
  reason: string
}>({
  record: null,
  scope: 'ai_sessions',
  pid: undefined,
  procComm: '',
  reason: '',
})

function formatDuration(sec?: number | null): string {
  const s = Math.max(0, Number(sec || 0))
  if (s < 60) return `${s}s`
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  if (h < 24) return `${h}h ${m}m`
  const d = Math.floor(h / 24)
  return `${d}d ${h % 24}h`
}

const filteredResourceUsers = computed(() => {
  const kw = resourceKeyword.value.trim().toLowerCase()
  const srv = resourceServerFilter.value
  const risk = resourceRiskFilter.value
  return (resourceData.value.by_user || []).filter((u: any) => {
    if (srv && u.server_id !== srv) return false
    if (risk === 'critical' && u.risk_level !== 'critical') return false
    if (risk === 'warning' && u.risk_level === 'normal') return false
    if (!kw) return true
    return (
      String(u.username || '').toLowerCase().includes(kw) ||
      String(u.full_name || '').toLowerCase().includes(kw) ||
      String(u.linux_username || '').toLowerCase().includes(kw) ||
      String(u.server_name || '').toLowerCase().includes(kw)
    )
  })
})

function syncAutoRefreshTimer() {
  if (resourceRefreshTimer) {
    clearInterval(resourceRefreshTimer)
    resourceRefreshTimer = null
  }
  if (activeTab.value === 'resources' && resourceAutoRefreshSec.value > 0) {
    resourceRefreshTimer = setInterval(() => {
      if (activeTab.value === 'resources' && !resourceLoading.value) {
        loadResourceUsage(true)
      }
    }, resourceAutoRefreshSec.value * 1000)
  }
}

async function loadResourceUsage(silent = false) {
  resourceLoading.value = true
  try {
    const res: any = await aiPlatformApi.getAdminResourceUsage({
      server_id: resourceServerFilter.value || undefined,
      ...resourceThresholds.value,
    })
    resourceData.value = res?.data || res || resourceData.value
    if (activeResourceUser.value) {
      const refreshed = (resourceData.value.by_user || []).find((u: any) => u.id === activeResourceUser.value.id)
      if (refreshed) activeResourceUser.value = refreshed
    }
    if (!silent) message.success('服务器实时资源监控已刷新')
  } catch (e: any) {
    if (!silent) message.error(e?.response?.data?.detail || '加载服务器资源监控失败')
  } finally {
    resourceLoading.value = false
  }
}

function openProcDrawer(record: any) {
  activeResourceUser.value = record
  procDrawerOpen.value = true
}

function openKillModal(
  record: any,
  scope: 'pid' | 'ai_sessions' | 'all_user_procs',
  proc?: { pid: number; comm?: string }
) {
  const defaultReason =
    Array.isArray(record.risk_reasons) && record.risk_reasons.length
      ? record.risk_reasons.join('；')
      : scope === 'pid'
        ? `高耗进程 ${proc?.comm || ''} (PID ${proc?.pid}) 异常占用资源`
        : '释放服务器 CPU/内存资源'
  killForm.value = {
    record,
    scope,
    pid: proc?.pid,
    procComm: proc?.comm || '',
    reason: defaultReason,
  }
  killModalOpen.value = true
}

async function submitKillAction() {
  const rec = killForm.value.record
  if (!rec) return
  killSubmitting.value = true
  try {
    const res: any = await aiPlatformApi.killUserServerResources({
      server_id: rec.server_id,
      user_id: rec.user_id,
      scope: killForm.value.scope,
      pid: killForm.value.pid,
      reason: killForm.value.reason.trim() || undefined,
    })
    const killedCnt = res?.killed_count ?? 0
    const freedBytes = res?.freed_mem_bytes ?? 0
    message.success(`处置完成：已终止 ${killedCnt} 个进程，释放约 ${formatBytes(freedBytes)} 内存`)
    killModalOpen.value = false
    await loadResourceUsage(true)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '查杀执行失败')
  } finally {
    killSubmitting.value = false
  }
}

function applyThresholds() {
  if (resourceThresholds.value.mem_crit_pct <= resourceThresholds.value.mem_warn_pct) {
    message.warning('内存高危阈值必须大于预警阈值')
    return
  }
  if (resourceThresholds.value.cpu_crit_pct <= resourceThresholds.value.cpu_warn_pct) {
    message.warning('CPU 高危阈值必须大于预警阈值')
    return
  }
  thresholdModalOpen.value = false
  loadResourceUsage(false)
}

function handleResize() {
  trendChart?.resize()
  userChart?.resize()
  pieChart?.resize()
}

watch(resourceAutoRefreshSec, syncAutoRefreshTimer)

watch(activeTab, async (tab) => {
  syncAutoRefreshTimer()
  if (tab === 'reports') {
    await nextTick()
    renderCharts()
    handleResize()
  } else if (tab === 'conversations' && !conversations.value.length) {
    await loadAuditConversations()
  } else if (tab === 'auditLogs' && !auditLogs.value.length) {
    await loadAuditLogs()
  } else if (tab === 'storage' && !storageData.value.scanned_at) {
    await loadStorageUsage(false)
  } else if (tab === 'resources' && !resourceData.value.scanned_at) {
    await loadResourceUsage(true)
  }
})

onMounted(async () => {
  window.addEventListener('resize', handleResize)
  await loadUsageReport()
})

onBeforeUnmount(() => {
  if (resourceRefreshTimer) {
    clearInterval(resourceRefreshTimer)
    resourceRefreshTimer = null
  }
  window.removeEventListener('resize', handleResize)
  trendChart?.dispose()
  userChart?.dispose()
  pieChart?.dispose()
})
</script>

<template>
  <div class="audit-report-page">
    <a-tabs v-model:activeKey="activeTab">
      <!-- Tab 1: AI 用量可视化报表 -->
      <a-tab-pane key="reports">
        <template #tab><BarChartOutlined /> AI 用量可视化报表</template>

        <div class="filter-bar">
          <a-space wrap>
            <a-select v-model:value="reportDays" style="width: 120px" @change="loadUsageReport">
              <a-select-option :value="7">近 7 天</a-select-option>
              <a-select-option :value="14">近 14 天</a-select-option>
              <a-select-option :value="30">近 30 天</a-select-option>
              <a-select-option :value="90">近 90 天</a-select-option>
            </a-select>
            <a-select
              v-model:value="reportSource"
              allow-clear
              placeholder="全部调用来源"
              style="width: 160px"
              @change="loadUsageReport"
            >
              <a-select-option value="claude_terminal">终端 CLI</a-select-option>
              <a-select-option value="claude_web">Claude 会话台 Web</a-select-option>
              <a-select-option value="assistant_main">智能助手</a-select-option>
              <a-select-option value="web">网关直连</a-select-option>
              <a-select-option value="batch">批量任务</a-select-option>
            </a-select>
            <a-button :loading="reportLoading" @click="loadUsageReport">
              <template #icon><ReloadOutlined /></template>
              刷新
            </a-button>
          </a-space>

          <a-button type="primary" :loading="exportingCsv" @click="handleExportCsv">
            <template #icon><DownloadOutlined /></template>
            导出 CSV 报表
          </a-button>
        </div>

        <a-spin :spinning="reportLoading">
          <!-- KPI 概览 -->
          <a-row :gutter="12" style="margin-bottom: 14px">
            <a-col :span="4">
              <div class="kpi-card">
                <div class="kpi-label">总调用次数</div>
                <div class="kpi-val">{{ reportData.summary?.requests ?? 0 }}</div>
              </div>
            </a-col>
            <a-col :span="5">
              <div class="kpi-card">
                <div class="kpi-label">总 Token 消耗</div>
                <div class="kpi-val primary">{{ formatNum(reportData.summary?.total_tokens) }}</div>
                <div class="kpi-sub">
                  输入 {{ formatNum(reportData.summary?.input_tokens) }} / 输出 {{ formatNum(reportData.summary?.output_tokens) }}
                </div>
              </div>
            </a-col>
            <a-col :span="5">
              <div class="kpi-card">
                <div class="kpi-label">估算总费用 (USD)</div>
                <div class="kpi-val gold">${{ Number(reportData.summary?.cost_usd || 0).toFixed(4) }}</div>
              </div>
            </a-col>
            <a-col :span="5">
              <div class="kpi-card">
                <div class="kpi-label">活跃用户数</div>
                <div class="kpi-val green">{{ reportData.summary?.active_users ?? 0 }}</div>
              </div>
            </a-col>
            <a-col :span="5">
              <div class="kpi-card">
                <div class="kpi-label">平均响应耗时</div>
                <div class="kpi-val">{{ reportData.summary?.avg_latency_ms ?? 0 }} ms</div>
              </div>
            </a-col>
          </a-row>

          <!-- ECharts 图表行 -->
          <a-row :gutter="12" style="margin-bottom: 14px">
            <a-col :span="14">
              <div class="chart-card">
                <div class="chart-title">每日 Token 消耗与调用趋势</div>
                <div ref="trendChartRef" class="chart-box" />
              </div>
            </a-col>
            <a-col :span="10">
              <div class="chart-card">
                <div class="chart-title">模型 Token 消耗占比</div>
                <div ref="pieChartRef" class="chart-box" />
              </div>
            </a-col>
          </a-row>

          <a-row :gutter="12" style="margin-bottom: 14px">
            <a-col :span="10">
              <div class="chart-card">
                <div class="chart-title">用户 Token 消耗 Top 10</div>
                <div ref="userChartRef" class="chart-box" />
              </div>
            </a-col>
            <a-col :span="14">
              <div class="chart-card">
                <div class="chart-title">全员用量排行明细</div>
                <a-table
                  :data-source="reportData.by_user || []"
                  :columns="userRankCols"
                  row-key="username"
                  size="small"
                  :pagination="{ pageSize: 6 }"
                />
              </div>
            </a-col>
          </a-row>

          <div class="chart-card">
            <div class="chart-title">最近 100 条 LLM 调用明细</div>
            <a-table
              :data-source="reportData.recent_records || []"
              :columns="recentCols"
              row-key="id"
              size="small"
              :pagination="{ pageSize: 10 }"
            >
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'created_at'">{{ formatTime(record.created_at) }}</template>
                <template v-else-if="column.key === 'tokens'">
                  {{ record.input_tokens }} / {{ record.output_tokens }} / <strong>{{ record.total_tokens }}</strong>
                </template>
                <template v-else-if="column.key === 'status_code'">
                  <a-tag :color="record.status_code < 400 ? 'green' : 'red'" size="small">
                    {{ record.status_code }}
                  </a-tag>
                </template>
              </template>
            </a-table>
          </div>
        </a-spin>
      </a-tab-pane>

      <!-- Tab 2: 全员对话审计 -->
      <a-tab-pane key="conversations">
        <template #tab><AuditOutlined /> 全员对话审计</template>

        <div class="filter-bar">
          <a-space wrap>
            <a-select v-model:value="convKind" style="width: 140px" @change="loadAuditConversations">
              <a-select-option value="all">全部类型</a-select-option>
              <a-select-option value="assistant">智能助手</a-select-option>
              <a-select-option value="claude">Claude 会话台</a-select-option>
              <a-select-option value="terminal_cli">终端 CLI</a-select-option>
            </a-select>
            <a-select v-model:value="convDays" style="width: 115px" @change="loadAuditConversations">
              <a-select-option :value="7">近 7 天</a-select-option>
              <a-select-option :value="30">近 30 天</a-select-option>
              <a-select-option :value="90">近 90 天</a-select-option>
            </a-select>
            <a-input-search
              v-model:value="convKeyword"
              placeholder="按用户名、会话标题、目录搜索..."
              style="width: 260px"
              allow-clear
              @search="loadAuditConversations"
            />
            <a-button :loading="convLoading" @click="loadAuditConversations">
              <template #icon><ReloadOutlined /></template>
              刷新
            </a-button>
          </a-space>

          <a-tooltip title="每 5 分钟自动从在线执行机增量采集 ~/.claude/projects/*.jsonl 问答摘要（不采集大文件内容/工具返回体、单会话上限 100 条、90 天自动清理，防数据库膨胀）">
            <a-button type="primary" ghost :loading="syncingTerminal" @click="handleSyncTerminalAudits">
              <template #icon><SyncOutlined /></template>
              立即同步终端 CLI 记录
            </a-button>
          </a-tooltip>
        </div>

        <a-table
          :data-source="conversations"
          :columns="convCols"
          :loading="convLoading"
          row-key="id"
          size="small"
          :pagination="{ pageSize: 15 }"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'kind'">
              <a-tag
                :color="record.kind === 'claude' ? 'purple' : record.kind === 'terminal_cli' ? 'cyan' : 'blue'"
                size="small"
              >
                {{
                  record.kind === 'claude'
                    ? 'Claude 会话台'
                    : record.kind === 'terminal_cli'
                      ? '终端 CLI'
                      : '智能助手'
                }}
              </a-tag>
            </template>
            <template v-else-if="column.key === 'owner'">
              {{ record.owner_name }} <span class="muted">({{ record.owner_username }})</span>
            </template>
            <template v-else-if="column.key === 'scope'">
              <span class="mono">{{ record.work_dir || record.scope_type || '-' }}</span>
            </template>
            <template v-else-if="column.key === 'updated_at'">
              {{ formatTime(record.updated_at) }}
            </template>
            <template v-else-if="column.key === 'action'">
              <a-button type="link" size="small" @click="openConversationDetail(record)">
                <EyeOutlined /> 查看详情
              </a-button>
            </template>
          </template>
        </a-table>
      </a-tab-pane>

      <!-- Tab 3: 行为审计日志 -->
      <a-tab-pane key="auditLogs">
        <template #tab><SafetyCertificateOutlined /> 安全行为审计日志</template>

        <div class="filter-bar">
          <a-space wrap>
            <a-select
              v-model:value="logEventCategory"
              allow-clear
              placeholder="全部安全事件分类"
              style="width: 210px"
              @change="loadAuditLogs"
            >
              <a-select-option v-for="c in auditEventCategories" :key="c.value" :value="c.value">
                {{ c.label }}
              </a-select-option>
            </a-select>
            <a-select v-model:value="logDays" style="width: 115px" @change="loadAuditLogs">
              <a-select-option :value="7">近 7 天</a-select-option>
              <a-select-option :value="30">近 30 天</a-select-option>
              <a-select-option :value="90">近 90 天</a-select-option>
            </a-select>
            <a-input-search
              v-model:value="logKeyword"
              placeholder="按操作人、事件或摘要关键词搜索..."
              style="width: 260px"
              allow-clear
              @search="loadAuditLogs"
            />
            <a-button :loading="logsLoading" @click="loadAuditLogs">
              <template #icon><ReloadOutlined /></template>
              刷新
            </a-button>
          </a-space>
        </div>

        <a-table
          :data-source="auditLogs"
          :columns="auditLogCols"
          :loading="logsLoading"
          row-key="id"
          size="small"
          :pagination="{ pageSize: 15 }"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'created_at'">{{ formatTime(record.created_at) }}</template>
            <template v-else-if="column.key === 'event_type'">
              <a-tag :color="eventLabelMap[record.event_type]?.color || 'default'" size="small">
                {{ eventLabelMap[record.event_type]?.label || record.event_type }}
              </a-tag>
            </template>
            <template v-else-if="column.key === 'action_result'">
              <a-tag :color="record.action_result === 'ok' ? 'green' : 'volcano'" size="small">
                {{ record.action_result === 'ok' ? '通过' : record.action_result }}
              </a-tag>
            </template>
          </template>
        </a-table>
      </a-tab-pane>

      <!-- Tab 4: 空间容量统计 -->
      <a-tab-pane key="storage">
        <template #tab><HddOutlined /> 空间容量统计</template>

        <div class="filter-bar">
          <a-space wrap>
            <a-select
              v-model:value="storageServerFilter"
              allow-clear
              placeholder="全部执行服务器"
              style="width: 210px"
            >
              <a-select-option v-for="s in storageData.servers || []" :key="s.server_id" :value="s.server_id">
                [{{ s.scope === 'personal' ? '个人' : '全局' }}] {{ s.server_name }}
              </a-select-option>
            </a-select>
            <a-input-search
              v-model:value="storageKeyword"
              placeholder="按姓名、账号或目录搜索..."
              style="width: 240px"
              allow-clear
            />
            <span v-if="storageData.scanned_at" class="muted">
              统计时间：{{ formatTime(storageData.scanned_at) }}
            </span>
          </a-space>
          <a-button type="primary" :loading="storageLoading" @click="loadStorageUsage(true)">
            <template #icon><ReloadOutlined /></template>
            重新扫描容量
          </a-button>
        </div>

        <a-spin :spinning="storageLoading">
          <!-- KPI 概览 -->
          <a-row :gutter="12" style="margin-bottom: 14px">
            <a-col :span="6">
              <div class="kpi-card">
                <div class="kpi-label">在线执行服务器</div>
                <div class="kpi-val green">
                  {{ storageData.summary?.online_servers ?? 0 }} / {{ storageData.summary?.total_servers ?? 0 }}
                </div>
              </div>
            </a-col>
            <a-col :span="6">
              <div class="kpi-card">
                <div class="kpi-label">已开通个人目录数</div>
                <div class="kpi-val">{{ storageData.summary?.total_users_provisioned ?? 0 }}</div>
              </div>
            </a-col>
            <a-col :span="6">
              <div class="kpi-card">
                <div class="kpi-label">全员个人目录合计占用</div>
                <div class="kpi-val primary">{{ formatBytes(storageData.summary?.total_user_bytes) }}</div>
              </div>
            </a-col>
            <a-col :span="6">
              <div class="kpi-card">
                <div class="kpi-label">挂载盘剩余空间合计</div>
                <div class="kpi-val gold">{{ formatBytes(storageData.summary?.disk_free_bytes) }}</div>
                <div class="kpi-sub">总容量 {{ formatBytes(storageData.summary?.disk_total_bytes) }}</div>
              </div>
            </a-col>
          </a-row>

          <!-- 各服务器磁盘水位卡片 -->
          <a-row :gutter="12" style="margin-bottom: 14px">
            <a-col v-for="srv in storageData.servers || []" :key="srv.server_id" :span="12" style="margin-bottom: 10px">
              <div class="chart-card">
                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px">
                  <a-space size="small">
                    <strong>{{ srv.server_name }}</strong>
                    <a-tag :color="srv.scope === 'personal' ? 'purple' : 'blue'" size="small">
                      {{ srv.scope === 'personal' ? '个人' : '全局' }}
                    </a-tag>
                    <a-tag :color="srv.online ? 'green' : 'default'" size="small">
                      {{ srv.online ? '在线' : '离线' }}
                    </a-tag>
                  </a-space>
                  <span class="muted">{{ srv.host }} · {{ srv.users_count }} 人</span>
                </div>
                <a-progress
                  :percent="srv.disk_used_pct || 0"
                  :status="(srv.disk_used_pct || 0) >= 85 ? 'exception' : 'normal'"
                  :stroke-color="(srv.disk_used_pct || 0) >= 85 ? '#ff4d4f' : (srv.disk_used_pct || 0) >= 70 ? '#faad14' : '#177ddc'"
                  size="small"
                />
                <div style="display: flex; justify-content: space-between; font-size: 12px; color: rgba(255,255,255,0.6); margin-top: 6px">
                  <span>磁盘已用 {{ formatBytes(srv.disk_used_bytes) }} / {{ formatBytes(srv.disk_total_bytes) }}（剩余 {{ formatBytes(srv.disk_free_bytes) }}）</span>
                  <span>个人目录合计：<strong>{{ formatBytes(srv.users_total_bytes) }}</strong></span>
                </div>
              </div>
            </a-col>
          </a-row>

          <!-- 全员个人目录占用排行表 -->
          <div class="chart-card">
            <div class="chart-title">全员个人目录容量占用排行（按空间降序）</div>
            <a-table
              :data-source="filteredStorageUsers"
              :columns="storageCols"
              row-key="id"
              size="small"
              :pagination="{ pageSize: 20 }"
            >
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'user'">
                  <strong>{{ record.full_name }}</strong>
                  <span class="muted"> ({{ record.username }})</span>
                </template>
                <template v-else-if="column.key === 'home_dir'">
                  <span class="mono">{{ record.home_dir }}</span>
                </template>
                <template v-else-if="column.key === 'used_bytes'">
                  <strong style="color: #40a9ff">{{ formatBytes(record.used_bytes) }}</strong>
                </template>
                <template v-else-if="column.key === 'pct_of_disk'">
                  <a-progress
                    :percent="Math.min(100, Number(record.pct_of_disk || 0))"
                    size="small"
                    :format="() => `${record.pct_of_disk || 0}%`"
                  />
                </template>
                <template v-else-if="column.key === 'top_subdirs'">
                  <a-space v-if="record.top_subdirs?.length" wrap size="small">
                    <a-tag v-for="sub in record.top_subdirs" :key="sub.name" color="geekblue" size="small">
                      {{ sub.name }}: {{ formatBytes(sub.bytes) }}
                    </a-tag>
                  </a-space>
                  <span v-else class="muted">{{ record.online ? '空目录或极小' : '服务器离线' }}</span>
                </template>
              </template>
            </a-table>
          </div>
        </a-spin>
      </a-tab-pane>

      <!-- Tab 5: 服务器实时资源监控与高危治理 -->
      <a-tab-pane key="resources">
        <template #tab>
          <DashboardOutlined /> 服务器资源监控
          <a-tag
            v-if="(resourceData.summary?.critical_users ?? 0) > 0"
            color="error"
            size="small"
            style="margin-left: 6px"
          >
            {{ resourceData.summary.critical_users }} 高危
          </a-tag>
        </template>

        <div class="filter-bar">
          <a-space wrap>
            <a-select
              v-model:value="resourceServerFilter"
              allow-clear
              placeholder="全部执行服务器"
              style="width: 205px"
              @change="loadResourceUsage(true)"
            >
              <a-select-option v-for="s in resourceData.servers || []" :key="s.server_id" :value="s.server_id">
                [{{ s.scope === 'personal' ? '个人' : '全局' }}] {{ s.server_name }}
              </a-select-option>
            </a-select>
            <a-segmented
              v-model:value="resourceRiskFilter"
              size="small"
              :options="[
                { label: '全部成员', value: 'all' },
                { label: '预警及以上', value: 'warning' },
                { label: '仅高危', value: 'critical' },
              ]"
            />
            <a-input-search
              v-model:value="resourceKeyword"
              placeholder="按姓名、账号或 Linux 用户搜索..."
              style="width: 230px"
              allow-clear
            />
            <span v-if="resourceData.scanned_at" class="muted">
              采集时间：{{ formatTime(resourceData.scanned_at) }}
            </span>
          </a-space>

          <a-space wrap>
            <a-select v-model:value="resourceAutoRefreshSec" style="width: 126px" size="small">
              <a-select-option :value="0">自动刷新：关</a-select-option>
              <a-select-option :value="10">每 10 秒刷新</a-select-option>
              <a-select-option :value="30">每 30 秒刷新</a-select-option>
            </a-select>
            <a-button size="small" @click="thresholdModalOpen = true">
              <template #icon><SettingOutlined /></template>
              预警阈值
            </a-button>
            <a-button type="primary" size="small" :loading="resourceLoading" @click="loadResourceUsage(false)">
              <template #icon><ReloadOutlined /></template>
              立即采集
            </a-button>
          </a-space>
        </div>

        <a-alert
          v-if="(resourceData.summary?.critical_users ?? 0) > 0"
          type="error"
          show-icon
          style="margin-bottom: 12px"
          :message="`检测到 ${resourceData.summary.critical_users} 名高危资源占用用户（单人内存 ≥ ${resourceThresholds.mem_crit_pct}% 或 CPU ≥ ${resourceThresholds.cpu_crit_pct}% 或进程数 ≥ ${resourceThresholds.proc_crit_count}），已自动置顶，可展开进程明细精准查杀或一键清理。`"
        />

        <a-spin :spinning="resourceLoading">
          <!-- KPI 概览 -->
          <a-row :gutter="12" style="margin-bottom: 14px">
            <a-col :span="6">
              <div class="kpi-card">
                <div class="kpi-label">在线执行服务器</div>
                <div class="kpi-val green">
                  {{ resourceData.summary?.online_servers ?? 0 }} / {{ resourceData.summary?.total_servers ?? 0 }}
                </div>
                <div class="kpi-sub">
                  阈值：内存 ≥ {{ resourceThresholds.mem_crit_pct }}% / CPU ≥ {{ resourceThresholds.cpu_crit_pct }}%
                </div>
              </div>
            </a-col>
            <a-col :span="6">
              <div class="kpi-card">
                <div class="kpi-label">高危 / 预警用户</div>
                <div class="kpi-val" :class="(resourceData.summary?.critical_users ?? 0) > 0 ? 'danger' : 'green'">
                  {{ resourceData.summary?.critical_users ?? 0 }}
                  <span style="font-size: 14px; color: #faad14; font-weight: 500">
                    / {{ resourceData.summary?.warning_users ?? 0 }} 预警
                  </span>
                </div>
                <div class="kpi-sub">高危用户自动置顶标记</div>
              </div>
            </a-col>
            <a-col :span="6">
              <div class="kpi-card">
                <div class="kpi-label">全员活跃用户进程总数</div>
                <div class="kpi-val primary">{{ resourceData.summary?.total_user_procs ?? 0 }}</div>
                <div class="kpi-sub">仅统计已开通平台业务账号</div>
              </div>
            </a-col>
            <a-col :span="6">
              <div class="kpi-card">
                <div class="kpi-label">全员合计内存占用 (RSS)</div>
                <div class="kpi-val gold">{{ formatBytes(resourceData.summary?.total_user_mem_bytes) }}</div>
                <div class="kpi-sub">含 Claude 会话 / 终端 / 构建子进程</div>
              </div>
            </a-col>
          </a-row>

          <!-- 各服务器实时 CPU / 内存水位卡片 -->
          <a-row :gutter="12" style="margin-bottom: 14px">
            <a-col v-for="srv in resourceData.servers || []" :key="srv.server_id" :span="12" style="margin-bottom: 10px">
              <div
                class="chart-card"
                :class="{
                  'host-card-crit': srv.risk_level === 'critical',
                  'host-card-warn': srv.risk_level === 'warning',
                }"
              >
                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px">
                  <a-space size="small">
                    <strong>{{ srv.server_name }}</strong>
                    <a-tag :color="srv.scope === 'personal' ? 'purple' : 'blue'" size="small">
                      {{ srv.scope === 'personal' ? '个人' : '全局' }}
                    </a-tag>
                    <a-tag :color="srv.online ? 'green' : 'default'" size="small">
                      {{ srv.online ? '在线' : '离线' }}
                    </a-tag>
                    <a-tag v-if="srv.high_risk_users > 0" color="error" size="small">
                      <WarningOutlined /> {{ srv.high_risk_users }} 人高危
                    </a-tag>
                  </a-space>
                  <span class="muted">{{ srv.host }} · {{ srv.cpu_cores || '-' }} 核 · {{ srv.users_count }} 人</span>
                </div>

                <template v-if="srv.online && srv.agent_supported">
                  <a-row :gutter="12">
                    <a-col :span="12">
                      <div class="res-bar-label">
                        <span>CPU 使用率</span>
                        <strong>{{ srv.cpu_used_pct }}%</strong>
                      </div>
                      <a-progress
                        :percent="Math.min(100, Number(srv.cpu_used_pct || 0))"
                        :show-info="false"
                        :stroke-color="srv.cpu_used_pct >= 85 ? '#ff4d4f' : srv.cpu_used_pct >= 70 ? '#faad14' : '#52c41a'"
                        size="small"
                      />
                      <div class="res-bar-sub">Load：{{ srv.load1 }} / {{ srv.load5 }} / {{ srv.load15 }}</div>
                    </a-col>
                    <a-col :span="12">
                      <div class="res-bar-label">
                        <span>内存水位</span>
                        <strong>{{ srv.mem_used_pct }}%</strong>
                      </div>
                      <a-progress
                        :percent="Math.min(100, Number(srv.mem_used_pct || 0))"
                        :show-info="false"
                        :stroke-color="srv.mem_used_pct >= 85 ? '#ff4d4f' : srv.mem_used_pct >= 70 ? '#faad14' : '#177ddc'"
                        size="small"
                      />
                      <div class="res-bar-sub">
                        已用 {{ formatBytes(srv.mem_used_bytes) }} / {{ formatBytes(srv.mem_total_bytes) }}
                        <span v-if="srv.swap_total_bytes"> · Swap {{ formatBytes(srv.swap_used_bytes) }}</span>
                      </div>
                    </a-col>
                  </a-row>
                  <div class="res-host-foot">
                    <span>活跃 Claude 进程：<strong>{{ srv.active_claude_procs }}</strong></span>
                    <span>活跃 Web 终端：<strong>{{ srv.active_ptys }}</strong></span>
                    <span>剩余可用内存：<strong>{{ formatBytes(srv.mem_available_bytes) }}</strong></span>
                  </div>
                </template>
                <div v-else class="muted" style="padding: 10px 0">
                  {{ srv.online ? '当前宿主机 host-agent 版本较旧，暂不支持 resource.usage，请升级重启 host-agent。' : '服务器离线，无法采集实时资源。' }}
                </div>
              </div>
            </a-col>
          </a-row>

          <!-- 按具体用户资源消耗排行与精准处置表 -->
          <div class="chart-card">
            <div class="chart-title">
              全员服务器资源消耗明细（高危置顶 · 按内存降序）
              <span class="muted" style="font-weight: 400; margin-left: 8px">
                点击「进程明细」可精准查杀单个失控进程，或直接中止该用户 AI 会话 / 一键清理
              </span>
            </div>
            <a-table
              :data-source="filteredResourceUsers"
              :columns="resourceCols"
              row-key="id"
              size="small"
              :scroll="{ x: 1180 }"
              :pagination="{ pageSize: 20 }"
              :row-class-name="(r: any) => (r.risk_level === 'critical' ? 'row-risk-crit' : r.risk_level === 'warning' ? 'row-risk-warn' : '')"
            >
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'risk'">
                  <a-tooltip v-if="record.risk_reasons?.length" :title="record.risk_reasons.join('；')">
                    <a-tag :color="record.risk_level === 'critical' ? 'error' : 'warning'" style="cursor: help">
                      <WarningOutlined /> {{ record.risk_level === 'critical' ? '高危' : '预警' }}
                    </a-tag>
                  </a-tooltip>
                  <a-tag v-else-if="!record.online" color="default">离线</a-tag>
                  <a-tag v-else color="success">正常</a-tag>
                </template>

                <template v-else-if="column.key === 'user'">
                  <div>
                    <strong>{{ record.full_name }}</strong>
                    <span class="muted"> ({{ record.username }})</span>
                  </div>
                  <div class="mono muted">linux: {{ record.linux_username }}</div>
                </template>

                <template v-else-if="column.key === 'mem'">
                  <div style="display: flex; justify-content: space-between; font-size: 12px">
                    <strong :style="{ color: record.risk_level === 'critical' ? '#ff7875' : '#40a9ff' }">
                      {{ formatBytes(record.mem_rss_bytes) }}
                    </strong>
                    <span class="muted">{{ record.mem_pct }}%</span>
                  </div>
                  <a-progress
                    :percent="Math.min(100, Number(record.mem_pct || 0))"
                    :show-info="false"
                    :stroke-color="record.mem_pct >= resourceThresholds.mem_crit_pct ? '#ff4d4f' : record.mem_pct >= resourceThresholds.mem_warn_pct ? '#faad14' : '#177ddc'"
                    size="small"
                  />
                </template>

                <template v-else-if="column.key === 'cpu'">
                  <strong
                    :style="{
                      color:
                        record.cpu_pct >= resourceThresholds.cpu_crit_pct
                          ? '#ff7875'
                          : record.cpu_pct >= resourceThresholds.cpu_warn_pct
                            ? '#faad14'
                            : 'rgba(255,255,255,0.85)',
                    }"
                  >
                    {{ record.cpu_pct }}%
                  </strong>
                </template>

                <template v-else-if="column.key === 'procs'">
                  <a-space size="small" wrap>
                    <a-tag :color="record.proc_count >= resourceThresholds.proc_crit_count ? 'error' : 'default'" size="small">
                      总 {{ record.proc_count }}
                    </a-tag>
                    <a-tag v-if="record.claude_proc_count || record.claude_sessions_count" color="purple" size="small">
                      Claude {{ record.claude_proc_count }}/{{ record.claude_sessions_count }}
                    </a-tag>
                    <a-tag v-if="record.build_proc_count" color="geekblue" size="small">
                      构建 {{ record.build_proc_count }}
                    </a-tag>
                    <a-tag v-if="record.terminal_sessions_count" color="cyan" size="small">
                      终端 {{ record.terminal_sessions_count }}
                    </a-tag>
                  </a-space>
                </template>

                <template v-else-if="column.key === 'top_procs'">
                  <a-space v-if="record.top_processes?.length" wrap size="small">
                    <a-tooltip
                      v-for="p in record.top_processes.slice(0, 2)"
                      :key="p.pid"
                      :title="`PID ${p.pid} | CPU ${p.cpu_pct}% | ${p.cmdline}`"
                    >
                      <a-tag :color="procCategoryMeta[p.category]?.color || 'default'" size="small">
                        {{ p.comm }} ({{ formatBytes(p.mem_rss_bytes) }})
                      </a-tag>
                    </a-tooltip>
                    <span v-if="record.top_processes.length > 2" class="muted">
                      +{{ record.top_processes.length - 2 }}
                    </span>
                  </a-space>
                  <span v-else class="muted">{{ record.online ? '无运行中进程' : '离线' }}</span>
                </template>

                <template v-else-if="column.key === 'actions'">
                  <a-space size="small">
                    <a-button
                      size="small"
                      type="link"
                      :disabled="!record.online || !record.top_processes?.length"
                      @click="openProcDrawer(record)"
                    >
                      进程明细
                    </a-button>
                    <a-button
                      size="small"
                      type="link"
                      :disabled="!record.online || (!record.claude_proc_count && !record.claude_sessions_count)"
                      @click="openKillModal(record, 'ai_sessions')"
                    >
                      停 AI
                    </a-button>
                    <a-button
                      size="small"
                      type="link"
                      danger
                      :disabled="!record.online || record.proc_count === 0"
                      @click="openKillModal(record, 'all_user_procs')"
                    >
                      <StopOutlined /> 清进程
                    </a-button>
                  </a-space>
                </template>
              </template>
            </a-table>
          </div>
        </a-spin>
      </a-tab-pane>
    </a-tabs>

    <!-- 用户进程明细抽屉（支持单 PID 精准查杀） -->
    <a-drawer
      v-model:open="procDrawerOpen"
      :title="
        activeResourceUser
          ? `进程明细：${activeResourceUser.full_name}（${activeResourceUser.linux_username} @ ${activeResourceUser.server_name}）`
          : '用户进程明细'
      "
      width="860"
    >
      <template v-if="activeResourceUser">
        <div class="filter-bar" style="margin-bottom: 12px">
          <a-space wrap>
            <a-tag :color="activeResourceUser.risk_level === 'critical' ? 'error' : activeResourceUser.risk_level === 'warning' ? 'warning' : 'success'">
              {{ activeResourceUser.risk_level === 'critical' ? '高危' : activeResourceUser.risk_level === 'warning' ? '预警' : '正常' }}
            </a-tag>
            <span>内存：<strong>{{ formatBytes(activeResourceUser.mem_rss_bytes) }}</strong>（{{ activeResourceUser.mem_pct }}%）</span>
            <span>CPU：<strong>{{ activeResourceUser.cpu_pct }}%</strong></span>
            <span>进程总数：<strong>{{ activeResourceUser.proc_count }}</strong></span>
          </a-space>
          <a-space size="small">
            <a-button size="small" @click="loadResourceUsage(true)"><ReloadOutlined /> 刷新</a-button>
            <a-button
              size="small"
              danger
              :disabled="!activeResourceUser.proc_count"
              @click="openKillModal(activeResourceUser, 'all_user_procs')"
            >
              一键清理该用户全部进程
            </a-button>
          </a-space>
        </div>

        <a-alert
          v-if="activeResourceUser.risk_reasons?.length"
          type="warning"
          show-icon
          style="margin-bottom: 12px"
          :message="`触发预警项：${activeResourceUser.risk_reasons.join('；')}`"
        />

        <a-table
          :data-source="activeResourceUser.top_processes || []"
          :columns="procDetailCols"
          row-key="pid"
          size="small"
          :pagination="false"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'category'">
              <a-tag :color="procCategoryMeta[record.category]?.color || 'default'" size="small">
                {{ procCategoryMeta[record.category]?.label || record.category }}
              </a-tag>
            </template>
            <template v-else-if="column.key === 'cpu_pct'">
              <strong>{{ record.cpu_pct }}%</strong>
            </template>
            <template v-else-if="column.key === 'mem_rss_bytes'">
              <strong style="color: #40a9ff">{{ formatBytes(record.mem_rss_bytes) }}</strong>
            </template>
            <template v-else-if="column.key === 'elapsed_sec'">
              <span class="mono">{{ formatDuration(record.elapsed_sec) }}</span>
            </template>
            <template v-else-if="column.key === 'cmdline'">
              <span class="mono" style="word-break: break-all">{{ record.cmdline }}</span>
            </template>
            <template v-else-if="column.key === 'op'">
              <a-button
                size="small"
                type="link"
                danger
                @click="openKillModal(activeResourceUser, 'pid', { pid: record.pid, comm: record.comm })"
              >
                查杀
              </a-button>
            </template>
          </template>
        </a-table>
      </template>
    </a-drawer>

    <!-- 查杀二次确认弹窗 -->
    <a-modal
      v-model:open="killModalOpen"
      title="确认执行进程资源处置？"
      ok-text="确认执行"
      ok-type="danger"
      cancel-text="取消"
      :confirm-loading="killSubmitting"
      @ok="submitKillAction"
    >
      <template v-if="killForm.record">
        <a-alert
          type="error"
          show-icon
          style="margin-bottom: 12px"
          :message="
            killForm.scope === 'pid'
              ? `即将查杀单进程 PID=${killForm.pid}（${killForm.procComm}）`
              : killForm.scope === 'ai_sessions'
                ? `即将中止该用户在此服务器上的所有活跃 Claude 会话进程`
                : `紧急止血：即将清空该用户在此服务器上的全部运行进程与终端会话`
          "
        />
        <div style="font-size: 13px; line-height: 1.8; margin-bottom: 12px">
          <div>目标用户：<strong>{{ killForm.record.full_name }}</strong>（{{ killForm.record.username }} / linux: <code>{{ killForm.record.linux_username }}</code>）</div>
          <div>目标服务器：<strong>{{ killForm.record.server_name }}</strong>（{{ killForm.record.server_host }}）</div>
          <div>当前占用：内存 <strong>{{ formatBytes(killForm.record.mem_rss_bytes) }}</strong>（{{ killForm.record.mem_pct }}%）· CPU <strong>{{ killForm.record.cpu_pct }}%</strong> · 进程 <strong>{{ killForm.record.proc_count }}</strong> 个</div>
        </div>
        <a-form layout="vertical">
          <a-form-item label="处置原因（将写入安全审计日志）">
            <a-input v-model:value="killForm.reason" placeholder="例如：内存占用过高导致构建卡死" />
          </a-form-item>
        </a-form>
      </template>
    </a-modal>

    <!-- 预警阈值配置弹窗 -->
    <a-modal
      v-model:open="thresholdModalOpen"
      title="高危用户资源预警阈值设置"
      ok-text="应用并刷新"
      cancel-text="取消"
      @ok="applyThresholds"
    >
      <a-form layout="vertical">
        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="单人内存预警阈值（%）">
              <a-input-number v-model:value="resourceThresholds.mem_warn_pct" :min="5" :max="90" style="width: 100%" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="单人内存高危阈值（%）">
              <a-input-number v-model:value="resourceThresholds.mem_crit_pct" :min="10" :max="98" style="width: 100%" />
            </a-form-item>
          </a-col>
        </a-row>
        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="单人 CPU 预警阈值（%，100%=1核）">
              <a-input-number v-model:value="resourceThresholds.cpu_warn_pct" :min="20" :max="3200" style="width: 100%" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="单人 CPU 高危阈值（%）">
              <a-input-number v-model:value="resourceThresholds.cpu_crit_pct" :min="50" :max="6400" style="width: 100%" />
            </a-form-item>
          </a-col>
        </a-row>
        <a-form-item label="单人活跃进程数高危阈值">
          <a-input-number v-model:value="resourceThresholds.proc_crit_count" :min="10" :max="1000" style="width: 100%" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 全员对话脱敏详情抽屉 -->
    <a-drawer
      v-model:open="detailDrawerOpen"
      :title="convDetail ? `对话审计：${convDetail.title}（${convDetail.owner_name}）` : '对话审计详情'"
      width="740"
    >
      <a-spin :spinning="detailLoading">
        <a-alert
          type="info"
          show-icon
          style="margin-bottom: 12px"
          message="所有对话内容在返回前均经过服务端敏感凭据自动脱敏（API Key / Token / Password 已遮蔽）。"
        />
        <div v-if="convDetail?.messages?.length" class="transcript-list">
          <div
            v-for="m in convDetail.messages"
            :key="m.id"
            class="transcript-item"
            :class="m.role === 'user' ? 'role-user' : 'role-assistant'"
          >
            <div class="transcript-meta">
              <a-space size="small">
                <a-tag :color="m.role === 'user' ? 'blue' : 'green'" size="small">
                  {{ m.role === 'user' ? '用户' : 'AI 助手' }}
                </a-tag>
                <a-tag v-for="t in m.tools || []" :key="t" color="geekblue" size="small">{{ t }}</a-tag>
              </a-space>
              <span class="muted">{{ formatTime(m.created_at) }}</span>
            </div>
            <pre class="transcript-body">{{ m.content }}</pre>
          </div>
        </div>
        <a-empty v-else-if="!detailLoading" description="该会话暂无消息记录" />
      </a-spin>
    </a-drawer>
  </div>
</template>

<style scoped>
.audit-report-page {
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 8px;
  padding: 16px;
  color: rgba(255, 255, 255, 0.85);
  height: calc(100vh - 104px);
  overflow-y: auto;
}
.filter-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 14px;
  flex-wrap: wrap;
  gap: 8px;
}
.kpi-card {
  background: #141414;
  border: 1px solid #303030;
  border-radius: 8px;
  padding: 12px 14px;
  min-height: 86px;
}
.kpi-label {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
  margin-bottom: 6px;
}
.kpi-val {
  font-size: 22px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.92);
}
.kpi-val.primary {
  color: #40a9ff;
}
.kpi-val.gold {
  color: #faad14;
}
.kpi-val.green {
  color: #52c41a;
}
.kpi-val.danger {
  color: #ff4d4f;
}
.host-card-crit {
  border-color: rgba(255, 77, 79, 0.55);
}
.host-card-warn {
  border-color: rgba(250, 173, 20, 0.45);
}
.res-bar-label {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.72);
  margin-bottom: 2px;
}
.res-bar-sub {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.48);
  margin-top: 3px;
}
.res-host-foot {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.62);
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid #262626;
}
:deep(.row-risk-crit td) {
  background: rgba(255, 77, 79, 0.08) !important;
}
:deep(.row-risk-warn td) {
  background: rgba(250, 173, 20, 0.06) !important;
}
.kpi-sub {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.45);
  margin-top: 2px;
}
.chart-card {
  background: #141414;
  border: 1px solid #303030;
  border-radius: 8px;
  padding: 12px 14px;
}
.chart-title {
  font-size: 13.5px;
  font-weight: 600;
  margin-bottom: 10px;
}
.chart-box {
  width: 100%;
  height: 260px;
}
.muted {
  color: rgba(255, 255, 255, 0.45);
  font-size: 12px;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
}
.transcript-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.transcript-item {
  background: #141414;
  border: 1px solid #303030;
  border-radius: 6px;
  padding: 10px 12px;
}
.transcript-item.role-user {
  border-left: 3px solid #177ddc;
}
.transcript-item.role-assistant {
  border-left: 3px solid #52c41a;
}
.transcript-meta {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
}
.transcript-body {
  white-space: pre-wrap;
  word-break: break-word;
  margin: 0;
  font-family: inherit;
  font-size: 13px;
  line-height: 1.55;
}
</style>
