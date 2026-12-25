<script setup lang="ts">
/**
 * Token 用量与个人密钥管理中心（`/ai/usage`）
 * 参考 ai-work 视觉风格：今日/本月大字看板、动态配额卡片（仅展示已配置/有用量桶）、
 * ECharts 趋势柱图、按 Provider+Model 分组用量表（仅展示有用量模型）+ 个人网关 Key / MCP 令牌 / Git 凭据管理。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import * as echarts from 'echarts'
import {
  CopyOutlined,
  KeyOutlined,
  ApiOutlined,
  BranchesOutlined,
  PlusOutlined,
  ReloadOutlined,
} from '@ant-design/icons-vue'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'

const trendDays = ref<1 | 7 | 30>(30)
const modelWindow = ref<1 | 7 | 30>(30)
const info = ref<any>(null)
const keys = ref<any[]>([])
const mcpTokens = ref<any[]>([])
const gitCreds = ref<any[]>([])
const usage = ref<any>(null)
const modelUsage = ref<any>(null)
const loading = ref(false)
const credTab = ref<'gw-keys' | 'mcp-tokens' | 'git-creds'>('gw-keys')
const collapsedProviders = ref<Record<string, boolean>>({})

const keyModalOpen = ref(false)
const newKeyName = ref('我的终端网关密钥')
const mcpModalOpen = ref(false)
const newMcpName = ref('个人终端 Claude MCP 令牌')
const gitModal = ref(false)
const gitForm = ref({
  name: '公司 GitLab',
  host_domain: '',
  auth_type: 'pat' as 'pat' | 'ssh',
  git_username: 'oauth2',
  secret: '',
})

const chartRef = ref<HTMLDivElement | null>(null)
let chartInst: echarts.ECharts | null = null

const providerDotColors = ['#4fd1a5', '#58a6ff', '#a371f7', '#e3b341', '#f778ba', '#56d364']

function formatCompact(n: number): string {
  const num = Number(n || 0)
  if (num >= 1_000_000_000) return `${(num / 1_000_000_000).toFixed(2)}B`
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(2)}M`
  if (num >= 1_000) return `${(num / 1_000).toFixed(1)}K`
  return String(num)
}

function formatUsd(v: number): string {
  const num = Number(v || 0)
  if (num === 0) return '$0.000'
  if (num < 1) return `$${num.toFixed(4)}`
  return `$${num.toFixed(3)}`
}

function formatDateTime(iso?: string | null): string {
  if (!iso) return '尚未使用'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function bucketDisplayName(bucket: string): string {
  if (bucket === 'claude') return 'Claude（Anthropic）'
  if (bucket === 'thirdparty') return '第三方模型'
  if (bucket === 'embedding') return '向量 Embedding'
  return bucket
}

const resetHintText = computed(() => {
  const now = new Date()
  const tomorrow = new Date(now.getTime() + 86400_000)
  const daysToNextMon = ((8 - now.getDay()) % 7) || 7
  const nextMon = new Date(now.getTime() + daysToNextMon * 86400_000)
  return `本日额度 ${tomorrow.getMonth() + 1}月${tomorrow.getDate()}日 00:00 重置 · 本周额度 ${nextMon.getMonth() + 1}月${nextMon.getDate()}日 00:00 重置（UTC+8）`
})

// 只展示「已设置额度或已产生用量」的配额桶；若均无，仅展示默认核心桶（不展示空 embedding）
const visibleQuotas = computed(() => {
  const all = Array.isArray(info.value?.quotas) ? info.value.quotas : []
  const active = all.filter((b: any) => {
    const dUsed = Number(b.periods?.daily?.used_cost_usd || 0)
    const wUsed = Number(b.periods?.weekly?.used_cost_usd || 0)
    const mUsed = Number(b.periods?.monthly?.used_cost_usd || 0)
    const dLim = Number(b.periods?.daily?.effective_limit_usd || 0)
    const wLim = Number(b.periods?.weekly?.effective_limit_usd || 0)
    return dUsed > 0 || wUsed > 0 || mUsed > 0 || dLim > 0 || wLim > 0
  })
  if (active.length) return active
  return all.filter((b: any) => b.bucket !== 'embedding')
})

// 按 Provider 分组模型用量（只保留 total_tokens > 0 或 requests > 0 的模型）
const groupedModelRows = computed(() => {
  const rows: any[] = Array.isArray(modelUsage.value?.by_model) ? modelUsage.value.by_model : []
  const map = new Map<
    string,
    {
      provider: string
      input_tokens: number
      output_tokens: number
      cached_tokens: number
      total_tokens: number
      cost_usd: number
      models: any[]
    }
  >()
  for (const r of rows) {
    if (Number(r.total_tokens || 0) <= 0 && Number(r.requests || 0) <= 0) continue
    const pname = String(r.provider_name || r.bucket || 'default')
    if (!map.has(pname)) {
      map.set(pname, {
        provider: pname,
        input_tokens: 0,
        output_tokens: 0,
        cached_tokens: 0,
        total_tokens: 0,
        cost_usd: 0,
        models: [],
      })
    }
    const g = map.get(pname)!
    g.input_tokens += Number(r.input_tokens || 0)
    g.output_tokens += Number(r.output_tokens || 0)
    g.cached_tokens += Number(r.cached_tokens || 0)
    g.total_tokens += Number(r.total_tokens || 0)
    g.cost_usd += Number(r.cost_usd || 0)
    g.models.push(r)
  }
  return Array.from(map.values())
    .map((g) => {
      const denom = g.input_tokens + g.cached_tokens
      return {
        ...g,
        cache_pct: denom > 0 ? ((g.cached_tokens * 100) / denom).toFixed(1) + '%' : '0.0%',
      }
    })
    .sort((a, b) => b.total_tokens - a.total_tokens)
})

async function copyText(val: string, label = '内容') {
  try {
    await navigator.clipboard.writeText(val)
    message.success(`已复制${label}`)
  } catch {
    message.error('复制失败')
  }
}

function calcPercent(used: number, limit: number): number {
  if (!limit || limit <= 0) return 0
  return Math.min(100, Math.round((used / limit) * 100))
}

function renderTrendChart() {
  if (!chartRef.value) return
  if (!chartInst) {
    chartInst = echarts.init(chartRef.value)
  }
  const trend: any[] = Array.isArray(usage.value?.daily_trend) ? usage.value.daily_trend : []
  const dates = trend.map((t) => String(t.date || '').slice(5))
  const totals = trend.map((t) => Number(t.total_tokens || 0))
  const maxVal = Math.max(...totals, 0)

  chartInst.setOption({
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      backgroundColor: '#1b1d22',
      borderColor: '#30363d',
      textStyle: { color: '#e6edf3', fontSize: 12 },
      formatter: (params: any) => {
        const p = Array.isArray(params) ? params[0] : params
        const row = trend[p?.dataIndex ?? 0]
        if (!row) return ''
        return [
          `<strong>${row.date}</strong>`,
          `总量：${formatCompact(row.total_tokens)}`,
          `输入：${formatCompact(row.input_tokens)} · 输出：${formatCompact(row.output_tokens)}`,
          `缓存读取：${formatCompact(row.cache_read_tokens)}`,
          `费用：${formatUsd(row.cost_usd)}`,
        ].join('<br/>')
      },
    },
    grid: { top: 28, right: 16, bottom: 26, left: 56 },
    xAxis: {
      type: 'category',
      data: dates,
      axisLine: { lineStyle: { color: '#2b2e36' } },
      axisLabel: { color: 'rgba(255,255,255,0.45)', fontSize: 11 },
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value',
      splitLine: { lineStyle: { color: '#22252c' } },
      axisLabel: {
        color: 'rgba(255,255,255,0.45)',
        fontSize: 11,
        formatter: (v: number) => formatCompact(v),
      },
    },
    series: [
      {
        type: 'bar',
        barMaxWidth: 24,
        data: totals.map((v) => ({
          value: v,
          label:
            v > 0 && v === maxVal
              ? { show: true, position: 'top', color: '#4fd1a5', fontSize: 11, formatter: () => formatCompact(v) }
              : { show: false },
        })),
        itemStyle: {
          color: '#4fd1a5',
          borderRadius: [5, 5, 0, 0],
        },
      },
    ],
  })
}

async function loadAll() {
  loading.value = true
  try {
    const [i, k, m, g, u, mu]: any = await Promise.all([
      aiPlatformApi.getMyGatewayInfo(),
      aiPlatformApi.listMyGatewayKeys(),
      aiPlatformApi.listMyMcpTokens(),
      aiPlatformApi.listGitCredentials(),
      aiPlatformApi.getMyGatewayUsage(trendDays.value),
      modelWindow.value === trendDays.value
        ? Promise.resolve(null)
        : aiPlatformApi.getMyGatewayUsage(modelWindow.value),
    ])
    info.value = i
    keys.value = Array.isArray(k) ? k : []
    mcpTokens.value = Array.isArray(m) ? m : []
    gitCreds.value = Array.isArray(g) ? g : []
    usage.value = u
    modelUsage.value = mu || u
    await nextTick()
    renderTrendChart()
  } finally {
    loading.value = false
  }
}

async function loadTrendOnly() {
  const u: any = await aiPlatformApi.getMyGatewayUsage(trendDays.value)
  usage.value = u
  if (modelWindow.value === trendDays.value) modelUsage.value = u
  await nextTick()
  renderTrendChart()
}

async function loadModelWindowOnly() {
  modelUsage.value = await aiPlatformApi.getMyGatewayUsage(modelWindow.value)
}

async function createKey() {
  if (!newKeyName.value.trim()) return
  const res: any = await aiPlatformApi.createMyGatewayKey({ name: newKeyName.value.trim() })
  keyModalOpen.value = false
  Modal.success({
    title: '个人网关密钥（tpgw_）已签发（明文仅展示一次，请立即保存）',
    content: res.api_key,
  })
  await loadAll()
}

async function toggleKey(record: any, checked: boolean) {
  await aiPlatformApi.toggleMyGatewayKey(record.id, checked)
  message.success(checked ? '已启用密钥' : '已停用密钥')
  await loadAll()
}

function confirmDeleteKey(record: any) {
  Modal.confirm({
    title: '吊销 API Key',
    content: `确定吊销密钥「${record.name}」吗？吊销后使用该密钥的客户端将立即失效。`,
    okText: '吊销',
    okType: 'danger',
    cancelText: '取消',
    onOk: async () => {
      await aiPlatformApi.deleteMyGatewayKey(record.id)
      message.success('已吊销密钥')
      await loadAll()
    },
  })
}

async function createMcpToken() {
  if (!newMcpName.value.trim()) return
  const res: any = await aiPlatformApi.createMyMcpToken({ name: newMcpName.value.trim(), expires_days: 90 })
  mcpModalOpen.value = false
  Modal.success({
    title: '个人终端 MCP 令牌（wtx_）已签发（明文仅展示一次）',
    content: res.mcp_token,
  })
  await loadAll()
}

async function revokeMcpToken(id: string) {
  await aiPlatformApi.revokeMyMcpToken(id)
  message.success('已吊销 MCP 令牌')
  await loadAll()
}

async function saveGitCred() {
  if (!gitForm.value.host_domain || !gitForm.value.secret) {
    message.warning('请填写 Git 域名和访问密钥')
    return
  }
  await aiPlatformApi.upsertGitCredential(gitForm.value)
  gitModal.value = false
  gitForm.value.secret = ''
  message.success('Git 凭据已 AES-256-GCM 加密保存')
  await loadAll()
}

async function removeGitCred(id: string) {
  await aiPlatformApi.deleteGitCredential(id)
  message.success('已删除 Git 凭据')
  await loadAll()
}

function onWindowResize() {
  chartInst?.resize()
}

watch(trendDays, loadTrendOnly)
watch(modelWindow, loadModelWindowOnly)

onMounted(() => {
  loadAll()
  window.addEventListener('resize', onWindowResize)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', onWindowResize)
  chartInst?.dispose()
  chartInst = null
})
</script>

<template>
  <div class="usage-page">
    <div class="usage-top-note">
      <span>Token 来源于统一 LLM 网关实际转发记账；配额来源于多桶加权配额，与请求内限额判定同源。</span>
      <a-button size="small" :loading="loading" @click="loadAll"><ReloadOutlined /> 刷新</a-button>
    </div>

    <!-- 今日 -->
    <div class="section-label">今日</div>
    <div class="kpi-strip">
      <div class="kpi-cell">
        <div class="kpi-val green">{{ formatCompact(usage?.today?.total_tokens || 0) }}</div>
        <div class="kpi-sub">总量</div>
      </div>
      <div class="kpi-cell">
        <div class="kpi-val">{{ formatCompact(usage?.today?.input_tokens || 0) }}</div>
        <div class="kpi-sub">输入</div>
      </div>
      <div class="kpi-cell">
        <div class="kpi-val">{{ formatCompact(usage?.today?.output_tokens || 0) }}</div>
        <div class="kpi-sub">输出</div>
      </div>
      <div class="kpi-cell">
        <div class="kpi-val">{{ formatCompact(usage?.today?.cache_read_tokens || 0) }}</div>
        <div class="kpi-sub">缓存读取</div>
      </div>
    </div>

    <!-- 本月 -->
    <div class="section-label">本月</div>
    <div class="kpi-strip">
      <div class="kpi-cell">
        <div class="kpi-val green">{{ formatCompact(usage?.month?.total_tokens || 0) }}</div>
        <div class="kpi-sub">总量</div>
      </div>
      <div class="kpi-cell">
        <div class="kpi-val">{{ formatCompact(usage?.month?.input_tokens || 0) }}</div>
        <div class="kpi-sub">输入</div>
      </div>
      <div class="kpi-cell">
        <div class="kpi-val">{{ formatCompact(usage?.month?.output_tokens || 0) }}</div>
        <div class="kpi-sub">输出</div>
      </div>
      <div class="kpi-cell">
        <div class="kpi-val">{{ formatCompact(usage?.month?.cache_read_tokens || 0) }}</div>
        <div class="kpi-sub">缓存读取</div>
      </div>
    </div>

    <!-- 配额（动态展示已配置/有用量桶） -->
    <div v-if="visibleQuotas.length" class="quota-block">
      <div class="section-label">配额</div>
      <div class="quota-reset-hint">{{ resetHintText }}</div>
      <div class="quota-grid" :class="{ single: visibleQuotas.length === 1 }">
        <div v-for="b in visibleQuotas" :key="b.bucket" class="quota-card">
          <div class="qc-head">
            <span class="qc-title">{{ bucketDisplayName(b.bucket) }}</span>
            <span
              class="qc-badge"
              :class="{
                warn: calcPercent(b.periods?.weekly?.used_cost_usd || 0, b.periods?.weekly?.effective_limit_usd || 0) >= 85,
              }"
            >
              {{
                calcPercent(b.periods?.weekly?.used_cost_usd || 0, b.periods?.weekly?.effective_limit_usd || 0) >= 85
                  ? '接近上限'
                  : '正常'
              }}
            </span>
          </div>
          <div class="qc-matrix">
            <div class="qc-cell">
              <div class="qc-num">{{ formatUsd(b.periods?.daily?.used_cost_usd || 0) }}</div>
              <div class="qc-lbl">今日已用</div>
            </div>
            <div class="qc-cell">
              <div class="qc-num">{{ formatUsd(b.periods?.weekly?.used_cost_usd || 0) }}</div>
              <div class="qc-lbl">本周已用</div>
            </div>
            <div class="qc-cell">
              <div class="qc-num">
                {{
                  Number(b.periods?.daily?.effective_limit_usd || 0) > 0
                    ? `$${Number(b.periods.daily.effective_limit_usd).toFixed(2)}`
                    : '不限'
                }}
              </div>
              <div class="qc-lbl">日额度</div>
            </div>
            <div class="qc-cell">
              <div class="qc-num">
                {{
                  Number(b.periods?.weekly?.effective_limit_usd || 0) > 0
                    ? `$${Number(b.periods.weekly.effective_limit_usd).toFixed(2)}`
                    : '不限'
                }}
              </div>
              <div class="qc-lbl">周额度</div>
            </div>
          </div>
          <div class="qc-bar">
            <div
              class="qc-bar-fill"
              :style="{
                width: `${calcPercent(b.periods?.weekly?.used_cost_usd || 0, b.periods?.weekly?.effective_limit_usd || 0)}%`,
              }"
            />
          </div>
          <div class="qc-foot">
            <template v-if="Number(b.periods?.weekly?.effective_limit_usd || 0) > 0">
              本周剩余 ${{
                Math.max(
                  0,
                  Number(b.periods.weekly.effective_limit_usd) - Number(b.periods?.weekly?.used_cost_usd || 0)
                ).toFixed(2)
              }}
            </template>
            <template v-else>本周不限额</template>
          </div>
        </div>
      </div>
    </div>

    <!-- Token 趋势 -->
    <div class="dark-panel">
      <div class="dp-head">
        <span class="dp-title">Token 趋势</span>
        <div class="pill-switch">
          <button :class="{ active: trendDays === 1 }" @click="trendDays = 1">今日</button>
          <button :class="{ active: trendDays === 7 }" @click="trendDays = 7">近 7 天</button>
          <button :class="{ active: trendDays === 30 }" @click="trendDays = 30">近 30 天</button>
        </div>
      </div>
      <div ref="chartRef" class="trend-chart" />
    </div>

    <!-- 按模型（仅展示有用量的模型，按 Provider 分组） -->
    <div class="dark-panel">
      <div class="dp-head">
        <span class="dp-title">按模型</span>
        <div class="pill-switch">
          <button :class="{ active: modelWindow === 1 }" @click="modelWindow = 1">今日</button>
          <button :class="{ active: modelWindow === 7 }" @click="modelWindow = 7">本周</button>
          <button :class="{ active: modelWindow === 30 }" @click="modelWindow = 30">本月</button>
        </div>
      </div>

      <div v-if="!groupedModelRows.length" class="empty-inline">
        当前统计周期内暂无模型调用记录（仅展示已产生用量的模型）
      </div>
      <div v-else class="model-table">
        <div class="mt-row mt-head">
          <span class="col-model">模型</span>
          <span class="col-num">输入</span>
          <span class="col-num">输出</span>
          <span class="col-num">缓存读取</span>
          <span class="col-num">缓存率</span>
          <span class="col-num">总计 ↓</span>
          <span class="col-cost">加权用量($)</span>
        </div>

        <template v-for="(grp, gi) in groupedModelRows" :key="grp.provider">
          <div
            class="mt-row mt-group"
            @click="collapsedProviders[grp.provider] = !collapsedProviders[grp.provider]"
          >
            <span class="col-model">
              <span class="grp-caret">{{ collapsedProviders[grp.provider] ? '▸' : '▾' }}</span>
              <span>{{ grp.provider }}</span>
            </span>
            <span class="col-num">{{ formatCompact(grp.input_tokens) }}</span>
            <span class="col-num">{{ formatCompact(grp.output_tokens) }}</span>
            <span class="col-num">{{ formatCompact(grp.cached_tokens) }}</span>
            <span class="col-num">{{ grp.cache_pct }}</span>
            <span class="col-num bold">{{ formatCompact(grp.total_tokens) }}</span>
            <span class="col-cost green">{{ formatUsd(grp.cost_usd) }}</span>
          </div>

          <template v-if="!collapsedProviders[grp.provider]">
            <div v-for="m in grp.models" :key="grp.provider + ':' + m.model" class="mt-row mt-item">
              <span class="col-model indent">
                <span class="m-dot" :style="{ background: providerDotColors[gi % providerDotColors.length] }" />
                <span>{{ m.model }}</span>
              </span>
              <span class="col-num">{{ formatCompact(m.input_tokens) }}</span>
              <span class="col-num">{{ formatCompact(m.output_tokens) }}</span>
              <span class="col-num">{{ formatCompact(m.cached_tokens) }}</span>
              <span class="col-num">{{ (Number(m.cache_hit_ratio || 0) * 100).toFixed(1) }}%</span>
              <span class="col-num bold">{{ formatCompact(m.total_tokens) }}</span>
              <span class="col-cost green">{{ formatUsd(m.cost_usd) }}</span>
            </div>
          </template>
        </template>
      </div>
    </div>

    <!-- 特色密钥与凭据管理中心（我的 API Key + MCP 令牌 + Git 凭据 + 网关接入地址） -->
    <div class="section-label">我的密钥与接入凭据</div>
    <div class="dark-panel">
      <!-- 网关端点快捷复制条 -->
      <div v-if="info" class="endpoint-strip">
        <div class="ep-item">
          <span class="ep-lbl">网关账户</span>
          <strong style="color: #fff">{{ info.username }}</strong>
        </div>
        <div class="ep-item">
          <span class="ep-lbl">Anthropic / Claude</span>
          <code>{{ info.anthropic_base_url }}</code>
          <button class="mini-copy" @click="copyText(info.anthropic_base_url, 'Anthropic 地址')"><CopyOutlined /></button>
        </div>
        <div class="ep-item">
          <span class="ep-lbl">OpenAI SDK</span>
          <code>{{ info.openai_base_url }}</code>
          <button class="mini-copy" @click="copyText(info.openai_base_url, 'OpenAI 地址')"><CopyOutlined /></button>
        </div>
        <div class="ep-item">
          <span class="ep-lbl">MCP 端点</span>
          <code>{{ info.mcp_endpoint }}</code>
          <button class="mini-copy" @click="copyText(info.mcp_endpoint, 'MCP 端点')"><CopyOutlined /></button>
        </div>
      </div>

      <div class="cred-bar">
        <div class="cred-tabs">
          <button :class="{ active: credTab === 'gw-keys' }" @click="credTab = 'gw-keys'">
            <KeyOutlined /> 我的 API Key ({{ keys.length }})
          </button>
          <button :class="{ active: credTab === 'mcp-tokens' }" @click="credTab = 'mcp-tokens'">
            <ApiOutlined /> 终端 MCP 令牌 ({{ mcpTokens.length }})
          </button>
          <button :class="{ active: credTab === 'git-creds' }" @click="credTab = 'git-creds'">
            <BranchesOutlined /> 个人 Git 凭据 ({{ gitCreds.length }})
          </button>
        </div>
        <div>
          <button v-if="credTab === 'gw-keys'" class="mint-cta" @click="keyModalOpen = true">
            <PlusOutlined /> 新建 API Key
          </button>
          <button v-else-if="credTab === 'mcp-tokens'" class="mint-cta" @click="mcpModalOpen = true">
            <PlusOutlined /> 签发 MCP 令牌
          </button>
          <button v-else class="mint-cta" @click="gitModal = true">
            <PlusOutlined /> 新增 Git 凭据
          </button>
        </div>
      </div>

      <!-- Tab 1: API Key -->
      <div v-if="credTab === 'gw-keys'">
        <a-table :data-source="keys" :pagination="false" size="small" row-key="id">
          <a-table-column title="备注" data-index="name" />
          <a-table-column title="Key">
            <template #default="{ record }">
              <code class="mono-code">{{ record.key_masked }}</code>
            </template>
          </a-table-column>
          <a-table-column title="状态" width="90">
            <template #default="{ record }">
              <span class="status-pill" :class="{ active: record.is_active }">
                {{ record.is_active ? '启用' : '已停用' }}
              </span>
            </template>
          </a-table-column>
          <a-table-column title="用途标签" data-index="source_tag" width="130" />
          <a-table-column title="最近使用" width="160">
            <template #default="{ record }">{{ formatDateTime(record.last_used_at) }}</template>
          </a-table-column>
          <a-table-column title="操作" width="140">
            <template #default="{ record }">
              <a-space size="small">
                <a-button size="small" @click="toggleKey(record, !record.is_active)">
                  {{ record.is_active ? '停用' : '启用' }}
                </a-button>
                <a-button type="link" size="small" danger @click="confirmDeleteKey(record)">吊销</a-button>
              </a-space>
            </template>
          </a-table-column>
        </a-table>
        <div class="cred-footnote">新建后明文仅显示一次；可用于 Claude Code CLI、OpenAI SDK 及个人自动化脚本接入统一网关。</div>
      </div>

      <!-- Tab 2: MCP 令牌 -->
      <div v-else-if="credTab === 'mcp-tokens'">
        <a-table :data-source="mcpTokens" :pagination="false" size="small" row-key="id">
          <a-table-column title="名称" data-index="name" />
          <a-table-column title="令牌掩码">
            <template #default="{ record }"><code class="mono-code">{{ record.token_masked }}</code></template>
          </a-table-column>
          <a-table-column title="过期时间" width="170">
            <template #default="{ record }">{{ formatDateTime(record.expires_at) }}</template>
          </a-table-column>
          <a-table-column title="操作" width="90">
            <template #default="{ record }">
              <a-button type="link" danger size="small" @click="revokeMcpToken(record.id)">吊销</a-button>
            </template>
          </a-table-column>
        </a-table>
        <div class="cred-footnote">用于本地终端 / 外部 IDE 的 Claude CLI 连接 NovaDev 平台 MCP 工具集（90 天有效期）。</div>
      </div>

      <!-- Tab 3: Git 凭据 -->
      <div v-else>
        <a-table :data-source="gitCreds" :pagination="false" size="small" row-key="id">
          <a-table-column title="名称" data-index="name" />
          <a-table-column title="域名" data-index="host_domain" />
          <a-table-column title="类型" width="80">
            <template #default="{ record }"><a-tag size="small">{{ record.auth_type?.toUpperCase() }}</a-tag></template>
          </a-table-column>
          <a-table-column title="用户名" data-index="git_username" />
          <a-table-column title="凭据掩码">
            <template #default="{ record }"><code class="mono-code">{{ record.secret_masked }}</code></template>
          </a-table-column>
          <a-table-column title="操作" width="90">
            <template #default="{ record }">
              <a-button type="link" danger size="small" @click="removeGitCred(record.id)">删除</a-button>
            </template>
          </a-table-column>
        </a-table>
        <div class="cred-footnote">所有 Git PAT / SSH 私钥均采用 AES-256-GCM 加密存储，仅在克隆仓库时瞬态透传。</div>
      </div>
    </div>

    <!-- 新建 API Key 弹窗 -->
    <a-modal v-model:open="keyModalOpen" title="新建个人网关 API Key" ok-text="签发" cancel-text="取消" @ok="createKey">
      <a-form layout="vertical">
        <a-form-item label="备注名称">
          <a-input v-model:value="newKeyName" placeholder="例如：主 key / 本地开发机" @press-enter="createKey" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 新建 MCP 令牌弹窗 -->
    <a-modal v-model:open="mcpModalOpen" title="签发 90 天终端 MCP 令牌" ok-text="签发" cancel-text="取消" @ok="createMcpToken">
      <a-form layout="vertical">
        <a-form-item label="令牌名称">
          <a-input v-model:value="newMcpName" placeholder="例如：个人终端 Claude MCP 令牌" @press-enter="createMcpToken" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 新增 Git 凭据弹窗 -->
    <a-modal v-model:open="gitModal" title="托管个人 Git 凭据（AES-256-GCM 加密）" ok-text="保存" cancel-text="取消" @ok="saveGitCred">
      <a-form layout="vertical">
        <a-form-item label="名称"><a-input v-model:value="gitForm.name" /></a-form-item>
        <a-form-item label="Git 域名"><a-input v-model:value="gitForm.host_domain" placeholder="如 git.ugeecloud.com" /></a-form-item>
        <a-form-item label="认证类型">
          <a-select v-model:value="gitForm.auth_type">
            <a-select-option value="pat">Personal Access Token (PAT)</a-select-option>
            <a-select-option value="ssh">SSH 私钥</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="Git 用户名"><a-input v-model:value="gitForm.git_username" /></a-form-item>
        <a-form-item label="Token 或私钥明文"><a-textarea v-model:value="gitForm.secret" :rows="3" /></a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style scoped>
.usage-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
  color: rgba(255, 255, 255, 0.88);
  height: calc(100vh - 104px);
  overflow-y: auto;
  padding-right: 6px;
  padding-bottom: 28px;
}
.usage-top-note {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
}
.section-label {
  font-size: 13px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.82);
  margin-top: 2px;
}
.kpi-strip {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  background: #17181c;
  border: 1px solid #282a30;
  border-radius: 10px;
  padding: 18px 20px;
  gap: 16px;
}
.kpi-val {
  font-size: 26px;
  font-weight: 700;
  color: #f0f6fc;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  line-height: 1.2;
}
.kpi-val.green {
  color: #4fd1a5;
}
.kpi-sub {
  margin-top: 6px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.45);
}
.quota-reset-hint {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.45);
  margin: 4px 0 10px;
}
.quota-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
}
.quota-grid.single {
  grid-template-columns: 1fr;
}
.quota-card {
  background: #17181c;
  border: 1px solid #282a30;
  border-radius: 10px;
  padding: 16px 18px;
}
.qc-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
}
.qc-title {
  font-size: 14px;
  font-weight: 600;
  color: #fff;
}
.qc-badge {
  font-size: 11.5px;
  padding: 2px 9px;
  border-radius: 10px;
  background: rgba(79, 209, 165, 0.14);
  color: #4fd1a5;
  border: 1px solid rgba(79, 209, 165, 0.35);
}
.qc-badge.warn {
  background: rgba(250, 173, 20, 0.14);
  color: #ffc53d;
  border-color: rgba(250, 173, 20, 0.4);
}
.qc-matrix {
  display: grid;
  grid-template-columns: 1fr 1fr;
  background: #121317;
  border: 1px solid #24262c;
  border-radius: 8px;
  overflow: hidden;
}
.qc-cell {
  padding: 14px 16px;
  border-bottom: 1px solid #22242a;
}
.qc-cell:nth-child(odd) {
  border-right: 1px solid #22242a;
}
.qc-cell:nth-last-child(-n + 2) {
  border-bottom: none;
}
.qc-num {
  font-size: 20px;
  font-weight: 700;
  color: #fff;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.qc-lbl {
  margin-top: 4px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.45);
}
.qc-bar {
  margin-top: 12px;
  height: 4px;
  background: #252830;
  border-radius: 2px;
  overflow: hidden;
}
.qc-bar-fill {
  height: 100%;
  background: #4fd1a5;
  border-radius: 2px;
}
.qc-foot {
  margin-top: 8px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.48);
}
.dark-panel {
  background: #17181c;
  border: 1px solid #282a30;
  border-radius: 10px;
  padding: 16px 18px;
}
.dp-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
}
.dp-title {
  font-size: 14px;
  font-weight: 600;
  color: #fff;
}
.pill-switch {
  display: inline-flex;
  background: #111216;
  border: 1px solid #282a30;
  border-radius: 8px;
  padding: 2px;
  gap: 2px;
}
.pill-switch button {
  border: none;
  background: transparent;
  color: rgba(255, 255, 255, 0.6);
  font-size: 12px;
  padding: 4px 12px;
  border-radius: 6px;
  cursor: pointer;
}
.pill-switch button.active {
  background: #4fd1a5;
  color: #0d1512;
  font-weight: 600;
}
.trend-chart {
  width: 100%;
  height: 230px;
}
.empty-inline {
  padding: 28px 0;
  text-align: center;
  color: rgba(255, 255, 255, 0.42);
  font-size: 13px;
}
.model-table {
  display: flex;
  flex-direction: column;
}
.mt-row {
  display: grid;
  grid-template-columns: 2.2fr 0.9fr 0.9fr 1fr 0.8fr 1fr 1fr;
  align-items: center;
  padding: 10px 12px;
  border-bottom: 1px solid #23252c;
  font-size: 12.5px;
}
.mt-head {
  color: rgba(255, 255, 255, 0.48);
  font-size: 12px;
  padding-top: 4px;
}
.mt-group {
  cursor: pointer;
  color: rgba(255, 255, 255, 0.85);
  background: rgba(255, 255, 255, 0.02);
}
.mt-group:hover {
  background: rgba(255, 255, 255, 0.04);
}
.mt-item {
  background: #13151a;
}
.mt-item:hover {
  background: #1c2228;
}
.col-model {
  display: flex;
  align-items: center;
  gap: 8px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.col-model.indent {
  padding-left: 16px;
}
.grp-caret {
  color: rgba(255, 255, 255, 0.45);
  width: 12px;
}
.m-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}
.col-num,
.col-cost {
  text-align: right;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.col-num.bold {
  font-weight: 700;
  color: #fff;
}
.col-cost.green {
  color: #4fd1a5;
  font-weight: 600;
}
.endpoint-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  padding: 10px 12px;
  background: #121317;
  border: 1px solid #24262c;
  border-radius: 8px;
  margin-bottom: 14px;
  font-size: 12px;
}
.ep-item {
  display: flex;
  align-items: center;
  gap: 6px;
}
.ep-lbl {
  color: rgba(255, 255, 255, 0.45);
}
.ep-item code {
  color: #79c0ff;
  font-size: 12px;
}
.mini-copy {
  border: none;
  background: transparent;
  color: rgba(255, 255, 255, 0.48);
  cursor: pointer;
  padding: 0 3px;
}
.mini-copy:hover {
  color: #fff;
}
.cred-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-bottom: 12px;
  flex-wrap: wrap;
}
.cred-tabs {
  display: flex;
  gap: 6px;
}
.cred-tabs button {
  border: 1px solid #2c2f38;
  background: #121317;
  color: rgba(255, 255, 255, 0.65);
  padding: 6px 12px;
  border-radius: 8px;
  font-size: 12.5px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.cred-tabs button.active {
  background: rgba(79, 209, 165, 0.14);
  border-color: rgba(79, 209, 165, 0.45);
  color: #4fd1a5;
  font-weight: 500;
}
.mint-cta {
  border: none;
  background: #4fd1a5;
  color: #0d1512;
  font-weight: 600;
  font-size: 12.5px;
  padding: 6px 14px;
  border-radius: 7px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.mint-cta:hover {
  background: #63ddb4;
}
.mono-code {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: #e6edf3;
}
.status-pill {
  font-size: 11.5px;
  padding: 2px 8px;
  border-radius: 6px;
  background: #2a2c32;
  color: rgba(255, 255, 255, 0.55);
}
.status-pill.active {
  background: rgba(79, 209, 165, 0.16);
  color: #4fd1a5;
}
.cred-footnote {
  margin-top: 10px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.42);
}
</style>
