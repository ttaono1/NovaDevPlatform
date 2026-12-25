<script setup lang="ts">
/**
 * 统一 LLM 网关管理（`/settings/ai-gateway`）
 * - 上游 Provider 池：支持新增、编辑（含存量导入与新建）、启停、真实零推理 Token HTTP 探活与健康状态展示
 * - 逻辑模型路由 & 来源分流规则：中文下拉向导 + 清晰场景说明
 * - 全员默认配额控制（每人日/周/月 USD 上限）+ 单人临时加额（人员下拉搜索）+ 全员用量排行
 */
import { computed, onMounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import {
  PlusOutlined,
  EditOutlined,
  DeleteOutlined,
  ThunderboltOutlined,
  ReloadOutlined,
  CloudSyncOutlined,
  SaveOutlined,
  DollarOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  QuestionCircleOutlined,
} from '@ant-design/icons-vue'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'

const loading = ref(false)
const providers = ref<any[]>([])
const routes = ref<any[]>([])
const sourceRules = ref<any[]>([])
const quotaDefaults = ref<any[]>([])
const tenantUsers = ref<Array<{ id: string; username: string; full_name: string }>>([])
const adminUsage = ref<any>(null)
const probingIds = ref<Record<string, boolean>>({})
const savingQuotaBucket = ref<string | null>(null)

// 全员默认额度可编辑表单（按桶）
const quotaForms = ref<
  Record<
    string,
    { daily_cost_limit_usd: number; weekly_cost_limit_usd: number; monthly_cost_limit_usd: number }
  >
>({
  claude: { daily_cost_limit_usd: 0, weekly_cost_limit_usd: 0, monthly_cost_limit_usd: 0 },
  thirdparty: { daily_cost_limit_usd: 0, weekly_cost_limit_usd: 0, monthly_cost_limit_usd: 0 },
  embedding: { daily_cost_limit_usd: 0, weekly_cost_limit_usd: 0, monthly_cost_limit_usd: 0 },
})

const bucketMeta = [
  { key: 'claude', title: 'Claude 桶（Anthropic）', desc: '控制全员使用 Claude 原生模型的每人额度上限' },
  { key: 'thirdparty', title: '第三方模型桶（Gemini / DeepSeek / Qwen 等）', desc: '控制全员使用第三方兼容模型的每人额度上限' },
  { key: 'embedding', title: '向量桶（Embedding）', desc: '控制全员知识库检索向量化的每人额度上限' },
]

const sourceOptions = [
  { value: 'claude_web', label: 'Claude 会话台（claude_web）', hint: 'Web 端 Claude 工程会话' },
  { value: 'claude_terminal', label: 'Web 终端 CLI（claude_terminal）', hint: '用户在终端中运行的 claude 命令' },
  { value: 'assistant_main', label: '智能助手主对话（assistant_main）', hint: '智能助手与快捷抽屉问答' },
  { value: 'assistant_sub', label: '智能助手子任务（assistant_sub）', hint: '助手内部只读总结/检索子调用' },
  { value: 'batch', label: '批量执行任务（batch）', hint: '批量派发缺陷/用例给 Claude' },
  { value: 'legacy_generate', label: 'AI 用例生成（legacy_generate）', hint: '文档生成用例与用例评审' },
  { value: '*', label: '全部来源（*）', hint: '兜底匹配所有请求来源' },
]

// Provider 新增/编辑弹窗
const providerModal = ref(false)
const editingProviderId = ref<string | null>(null)
const provForm = ref({
  name: '',
  provider_type: 'openai_compat',
  base_url: '',
  api_key: '',
  default_model: '',
  weight: 100,
  priority: 100,
  enabled: true,
})

// Route 新增/编辑弹窗
const routeModal = ref(false)
const routeForm = ref({
  alias: '',
  bucket: 'thirdparty',
  provider_id: '',
  upstream_model: '',
  is_default_chat: false,
  is_default_fast: false,
})

// 来源分流规则弹窗
const ruleModal = ref(false)
const ruleForm = ref({
  name: '',
  priority: 100,
  source_pattern: 'assistant_main',
  requested_model_pattern: '*',
  override_route_alias: '',
})

// 单人临时加额弹窗
const adjModal = ref(false)
const adjForm = ref({
  user_id: undefined as string | undefined,
  bucket: 'thirdparty',
  period: 'monthly',
  delta_cost_usd: 20,
  hours_valid: 168,
  reason: '项目回归测试临时提额',
})

const providerNameMap = computed(() => {
  const m: Record<string, string> = {}
  for (const p of providers.value) m[p.id] = p.name
  return m
})

function sourceLabel(code: string): string {
  return sourceOptions.find((s) => s.value === code)?.label || code
}

function providerTypeLabel(t: string): string {
  const map: Record<string, string> = {
    anthropic: 'Anthropic',
    openai_compat: 'OpenAI 兼容',
    gemini: 'Google Gemini',
    ccr_proxy: 'CCR 代理',
    mock: 'Mock',
  }
  return map[t] || t
}

function bucketLabel(b: string): string {
  if (b === 'claude') return 'Claude 桶'
  if (b === 'thirdparty') return '第三方桶'
  if (b === 'embedding') return '向量桶'
  return b
}

function formatNum(n: number): string {
  const num = Number(n || 0)
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(2)}M`
  if (num >= 1_000) return `${(num / 1_000).toFixed(1)}K`
  return String(num)
}

async function loadAll() {
  loading.value = true
  try {
    const [p, r, sr, qd, au, us]: any = await Promise.all([
      aiPlatformApi.listGatewayProviders(),
      aiPlatformApi.listGatewayRoutes(),
      aiPlatformApi.listGatewaySourceRules(),
      aiPlatformApi.listQuotaDefaults(),
      aiPlatformApi.getAdminGatewayUsage(7),
      aiPlatformApi.listGatewayUsersSimple().catch(() => []),
    ])
    providers.value = Array.isArray(p) ? p : []
    routes.value = Array.isArray(r) ? r : []
    sourceRules.value = Array.isArray(sr) ? sr : []
    quotaDefaults.value = Array.isArray(qd) ? qd : []
    adminUsage.value = au
    tenantUsers.value = Array.isArray(us) ? us : []

    // 同步全员默认配额表单
    for (const b of ['claude', 'thirdparty', 'embedding']) {
      const hit = quotaDefaults.value.find((q) => q.bucket === b)
      quotaForms.value[b] = {
        daily_cost_limit_usd: Number(hit?.daily_cost_limit_usd || 0),
        weekly_cost_limit_usd: Number(hit?.weekly_cost_limit_usd || 0),
        monthly_cost_limit_usd: Number(hit?.monthly_cost_limit_usd || 0),
      }
    }
  } finally {
    loading.value = false
  }
}

function openCreateProvider() {
  editingProviderId.value = null
  provForm.value = {
    name: '',
    provider_type: 'openai_compat',
    base_url: '',
    api_key: '',
    default_model: '',
    weight: 100,
    priority: 100,
    enabled: true,
  }
  providerModal.value = true
}

function openEditProvider(record: any) {
  editingProviderId.value = record.id
  provForm.value = {
    name: record.name || '',
    provider_type: record.provider_type || 'openai_compat',
    base_url: record.base_url || '',
    api_key: '',
    default_model: record.default_model || '',
    weight: Number(record.weight ?? 100),
    priority: Number(record.priority ?? 100),
    enabled: record.enabled !== false,
  }
  providerModal.value = true
}

async function saveProvider() {
  if (!provForm.value.name.trim()) {
    message.warning('请填写 Provider 名称')
    return
  }
  try {
    if (editingProviderId.value) {
      const payload: Record<string, any> = {
        name: provForm.value.name.trim(),
        provider_type: provForm.value.provider_type,
        base_url: provForm.value.base_url.trim(),
        default_model: provForm.value.default_model.trim(),
        weight: provForm.value.weight,
        priority: provForm.value.priority,
        enabled: provForm.value.enabled,
      }
      if (provForm.value.api_key.trim()) {
        payload.api_key = provForm.value.api_key.trim()
      }
      await aiPlatformApi.updateGatewayProvider(editingProviderId.value, payload)
      message.success('Provider 配置已更新')
    } else {
      await aiPlatformApi.createGatewayProvider({
        ...provForm.value,
        name: provForm.value.name.trim(),
        base_url: provForm.value.base_url.trim(),
        default_model: provForm.value.default_model.trim(),
      })
      message.success('Provider 已 AES-256-GCM 加密创建')
    }
    providerModal.value = false
    await loadAll()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '保存 Provider 失败')
  }
}

async function toggleProviderEnabled(record: any, enabled: boolean) {
  await aiPlatformApi.updateGatewayProvider(record.id, { enabled })
  message.success(enabled ? `已启用「${record.name}」` : `已停用「${record.name}」`)
  await loadAll()
}

async function probe(record: any) {
  probingIds.value[record.id] = true
  try {
    const res: any = await aiPlatformApi.probeGatewayProvider(record.id)
    if (res.ok) {
      message.success(`「${record.name}」探活通过：${res.detail || `${res.latency_ms}ms`}`)
    } else {
      message.error(`「${record.name}」探活失败：${res.detail || res.error || '不可达'}`)
    }
    await loadAll()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '探活请求异常')
  } finally {
    probingIds.value[record.id] = false
  }
}

async function probeAllProviders() {
  if (!providers.value.length) return
  for (const p of providers.value) {
    await probe(p)
  }
}

async function importLegacy() {
  const res: any = await aiPlatformApi.importLegacyProviders()
  message.success(`已导入存量模型配置：${res.imported || 0} 条（已导入的配置均支持点击「编辑」修改）`)
  await loadAll()
}

function openCreateRoute() {
  routeForm.value = {
    alias: '',
    bucket: 'thirdparty',
    provider_id: providers.value[0]?.id || '',
    upstream_model: providers.value[0]?.default_model || '',
    is_default_chat: false,
    is_default_fast: false,
  }
  routeModal.value = true
}

function openEditRoute(record: any) {
  const firstTarget = Array.isArray(record.targets) && record.targets.length ? record.targets[0] : {}
  routeForm.value = {
    alias: record.alias || '',
    bucket: record.bucket || 'thirdparty',
    provider_id: firstTarget.provider_id || providers.value[0]?.id || '',
    upstream_model: firstTarget.upstream_model || '',
    is_default_chat: Boolean(record.is_default_chat),
    is_default_fast: Boolean(record.is_default_fast),
  }
  routeModal.value = true
}

async function saveRoute() {
  if (!routeForm.value.alias.trim() || !routeForm.value.provider_id) {
    message.warning('请填写逻辑别名并选择目标 Provider')
    return
  }
  await aiPlatformApi.upsertGatewayRoute({
    alias: routeForm.value.alias.trim(),
    bucket: routeForm.value.bucket,
    targets: [
      {
        provider_id: routeForm.value.provider_id,
        upstream_model: routeForm.value.upstream_model.trim(),
        weight: 100,
      },
    ],
    is_default_chat: routeForm.value.is_default_chat,
    is_default_fast: routeForm.value.is_default_fast,
  })
  routeModal.value = false
  message.success('模型路由已保存')
  await loadAll()
}

function openCreateRule() {
  ruleForm.value = {
    name: '',
    priority: 100,
    source_pattern: 'assistant_main',
    requested_model_pattern: '*',
    override_route_alias: routes.value[0]?.alias || '',
  }
  ruleModal.value = true
}

async function saveSourceRule() {
  if (!ruleForm.value.name.trim() || !ruleForm.value.override_route_alias) {
    message.warning('请填写规则名并选择目标路由')
    return
  }
  await aiPlatformApi.createGatewaySourceRule(ruleForm.value)
  ruleModal.value = false
  message.success('来源分流规则已生效')
  await loadAll()
}

function applyQuotaPreset(bucket: string, daily: number, weekly: number, monthly: number) {
  quotaForms.value[bucket] = {
    daily_cost_limit_usd: daily,
    weekly_cost_limit_usd: weekly,
    monthly_cost_limit_usd: monthly,
  }
}

async function saveQuotaDefault(bucket: string) {
  savingQuotaBucket.value = bucket
  try {
    const f = quotaForms.value[bucket]
    await aiPlatformApi.upsertQuotaDefault({
      bucket,
      daily_cost_limit_usd: Number(f.daily_cost_limit_usd || 0),
      weekly_cost_limit_usd: Number(f.weekly_cost_limit_usd || 0),
      monthly_cost_limit_usd: Number(f.monthly_cost_limit_usd || 0),
      daily_token_limit: 0,
      monthly_token_limit: 0,
    })
    message.success(`「${bucketLabel(bucket)}」全员默认额度已保存生效`)
    await loadAll()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '保存额度失败')
  } finally {
    savingQuotaBucket.value = null
  }
}

async function saveQuotaAdj() {
  if (!adjForm.value.user_id) {
    message.warning('请选择目标成员')
    return
  }
  await aiPlatformApi.createQuotaAdjustment(adjForm.value)
  adjModal.value = false
  message.success('单人临时加额已生效并记录审计')
}

onMounted(loadAll)
</script>

<template>
  <div class="gw-admin-page">
    <!-- 顶部标题 & 运行时开关 -->
    <div class="gw-header-card">
      <div class="gw-head-top">
        <div>
          <div class="gw-title">统一 LLM 网关管理</div>
          <div class="gw-sub">管理上游模型池、逻辑路由、来源分流与全员配额限流（所有上游与路由均支持在线编辑与真实探活）</div>
        </div>
        <a-button size="small" :loading="loading" @click="loadAll"><ReloadOutlined /> 刷新数据</a-button>
      </div>
    </div>

    <!-- 三大管理标签 -->
    <div class="gw-panel">
      <a-tabs>
        <!-- Tab 1: 上游 Provider 池 -->
        <a-tab-pane key="providers" tab="上游 Provider 池">
          <div class="tab-toolbar">
            <span class="tab-hint">
              探活会向目标上游发送真实轻量 HTTP 鉴权探测（零推理 Token 消耗），失败将真实标记为异常并展示原因。存量导入与新建上游均可随时编辑。
            </span>
            <a-space>
              <a-button size="small" @click="probeAllProviders"><ThunderboltOutlined /> 全部探活</a-button>
              <a-button size="small" @click="importLegacy"><CloudSyncOutlined /> 导入存量模型配置</a-button>
              <a-button type="primary" size="small" @click="openCreateProvider"><PlusOutlined /> 新增 Provider</a-button>
            </a-space>
          </div>

          <a-table :data-source="providers" :pagination="false" size="small" row-key="id">
            <a-table-column title="名称" width="180">
              <template #default="{ record }">
                <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap">
                  <strong>{{ record.name }}</strong>
                  <a-tag v-if="record.is_legacy_imported" color="blue" size="small" style="margin: 0">同步导入</a-tag>
                </div>
              </template>
            </a-table-column>
            <a-table-column title="协议" width="120">
              <template #default="{ record }">
                <a-tag size="small">{{ providerTypeLabel(record.provider_type) }}</a-tag>
              </template>
            </a-table-column>
            <a-table-column title="Base URL / 默认模型">
              <template #default="{ record }">
                <div class="mono-sm">{{ record.base_url || '官方默认地址' }}</div>
                <div class="muted-sm">默认模型：{{ record.default_model || '-' }} · 密钥：{{ record.api_key_masked }}</div>
              </template>
            </a-table-column>
            <a-table-column title="真实健康状态" width="230">
              <template #default="{ record }">
                <div v-if="record.runtime_health === 'healthy'" class="health-ok">
                  <CheckCircleOutlined /> 正常
                  <span v-if="record.last_probe_latency_ms" class="lat-chip">{{ record.last_probe_latency_ms }}ms</span>
                </div>
                <div v-else-if="record.runtime_health === 'unhealthy' || record.runtime_health === 'open'" class="health-err">
                  <a-tooltip :title="record.last_probe_error || '上游探测失败或熔断'">
                    <span>
                      <CloseCircleOutlined /> 异常
                      <span v-if="record.last_probe_status_code">(HTTP {{ record.last_probe_status_code }})</span>
                    </span>
                  </a-tooltip>
                  <div v-if="record.last_probe_error" class="err-snippet" :title="record.last_probe_error">
                    {{ record.last_probe_error }}
                  </div>
                </div>
                <div v-else class="health-unknown">
                  <QuestionCircleOutlined /> 尚未探活（点击右侧探活校验）
                </div>
              </template>
            </a-table-column>
            <a-table-column title="启用" width="75">
              <template #default="{ record }">
                <a-switch size="small" :checked="record.enabled" @change="(v: any) => toggleProviderEnabled(record, Boolean(v))" />
              </template>
            </a-table-column>
            <a-table-column title="操作" width="200">
              <template #default="{ record }">
                <a-space size="small">
                  <a-button size="small" :loading="!!probingIds[record.id]" @click="probe(record)">
                    <ThunderboltOutlined /> 探活
                  </a-button>
                  <a-button size="small" @click="openEditProvider(record)"><EditOutlined /> 编辑</a-button>
                  <a-popconfirm title="确定删除该上游 Provider？" @confirm="aiPlatformApi.deleteGatewayProvider(record.id).then(loadAll)">
                    <a-button danger size="small"><DeleteOutlined /></a-button>
                  </a-popconfirm>
                </a-space>
              </template>
            </a-table-column>
          </a-table>
        </a-tab-pane>

        <!-- Tab 2: 逻辑模型路由与来源分流 -->
        <a-tab-pane key="routes" tab="逻辑模型路由与来源分流">
          <div class="tab-toolbar">
            <span class="tab-hint">
              逻辑路由把前端/CLI 请求的「模型别名」（如 <code>default</code>）映射到具体上游 Provider 与真实模型名。
            </span>
            <a-button type="primary" size="small" @click="openCreateRoute"><PlusOutlined /> 新增模型路由</a-button>
          </div>

          <a-table :data-source="routes" :pagination="false" size="small" row-key="id" style="margin-bottom: 20px">
            <a-table-column title="逻辑别名" width="190">
              <template #default="{ record }"><code class="mono-sm">{{ record.alias }}</code></template>
            </a-table-column>
            <a-table-column title="计费配额桶" width="110">
              <template #default="{ record }"><a-tag size="small">{{ bucketLabel(record.bucket) }}</a-tag></template>
            </a-table-column>
            <a-table-column title="绑定上游与模型">
              <template #default="{ record }">
                <span v-for="(t, ti) in record.targets || []" :key="ti" class="target-chip">
                  {{ providerNameMap[t.provider_id] || t.provider_id?.slice(0, 8) }} → <code>{{ t.upstream_model }}</code>
                </span>
              </template>
            </a-table-column>
            <a-table-column title="默认标签" width="150">
              <template #default="{ record }">
                <a-tag v-if="record.is_default_chat" color="green" size="small">默认对话</a-tag>
                <a-tag v-if="record.is_default_fast" color="blue" size="small">默认快速</a-tag>
                <span v-if="!record.is_default_chat && !record.is_default_fast" class="muted-sm">-</span>
              </template>
            </a-table-column>
            <a-table-column title="操作" width="140">
              <template #default="{ record }">
                <a-space size="small">
                  <a-button size="small" @click="openEditRoute(record)"><EditOutlined /> 编辑</a-button>
                  <a-popconfirm title="确定删除该路由？" @confirm="aiPlatformApi.deleteGatewayRoute(record.id).then(loadAll)">
                    <a-button danger size="small">删除</a-button>
                  </a-popconfirm>
                </a-space>
              </template>
            </a-table-column>
          </a-table>

          <!-- 来源分流规则（清晰场景指引） -->
          <div class="section-box">
            <div class="tab-toolbar" style="margin-bottom: 10px">
              <div>
                <div class="sub-title">来源分流规则（按功能模块自动分配不同模型）</div>
                <div class="tab-hint">
                  例如：让「智能助手」走低价高速模型省成本，让「Claude 会话台」走强代码模型保质量，让「批量执行」走高并发模型。无需改客户端配置。
                </div>
              </div>
              <a-button size="small" type="primary" ghost @click="openCreateRule"><PlusOutlined /> 新增分流规则</a-button>
            </div>

            <a-table :data-source="sourceRules" :pagination="false" size="small" row-key="id">
              <a-table-column title="规则名称" data-index="name" />
              <a-table-column title="当调用来源是">
                <template #default="{ record }"><a-tag color="purple">{{ sourceLabel(record.source_pattern) }}</a-tag></template>
              </a-table-column>
              <a-table-column title="强制走目标路由">
                <template #default="{ record }"><code class="mono-sm">{{ record.override_route_alias }}</code></template>
              </a-table-column>
              <a-table-column title="优先级" data-index="priority" width="80" />
              <a-table-column title="操作" width="90">
                <template #default="{ record }">
                  <a-button danger size="small" @click="aiPlatformApi.deleteGatewaySourceRule(record.id).then(loadAll)">删除</a-button>
                </template>
              </a-table-column>
            </a-table>
          </div>
        </a-tab-pane>

        <!-- Tab 3: 配额管理与全员用量总览 -->
        <a-tab-pane key="quotas" tab="配额管理与全员用量总览">
          <!-- 全员默认额度配置（每人日/周/月美金上限） -->
          <div class="tab-toolbar">
            <div>
              <div class="sub-title"><DollarOutlined style="color: #4fd1a5; margin-right: 4px" />全员默认额度控制（按每人生效，填 0 表示不限制）</div>
              <div class="tab-hint">例如设置「第三方模型桶」每人日限额 $10、周限额 $50、月限额 $100，即控制全员每人每月最多消耗 $100。</div>
            </div>
            <a-button type="primary" size="small" @click="adjModal = true"><PlusOutlined /> 为单人临时加额</a-button>
          </div>

          <div class="quota-config-grid">
            <div v-for="bm in bucketMeta" :key="bm.key" class="qc-card">
              <div class="qc-card-head">
                <div>
                  <div class="qc-card-title">{{ bm.title }}</div>
                  <div class="qc-card-desc">{{ bm.desc }}</div>
                </div>
                <a-button
                  type="primary"
                  size="small"
                  :loading="savingQuotaBucket === bm.key"
                  @click="saveQuotaDefault(bm.key)"
                >
                  <SaveOutlined /> 保存
                </a-button>
              </div>

              <div class="qc-inputs">
                <div class="qc-field">
                  <label>每人日额度 (USD)</label>
                  <a-input-number
                    v-model:value="quotaForms[bm.key].daily_cost_limit_usd"
                    :min="0"
                    :step="5"
                    :precision="2"
                    style="width: 100%"
                  />
                </div>
                <div class="qc-field">
                  <label>每人周额度 (USD)</label>
                  <a-input-number
                    v-model:value="quotaForms[bm.key].weekly_cost_limit_usd"
                    :min="0"
                    :step="10"
                    :precision="2"
                    style="width: 100%"
                  />
                </div>
                <div class="qc-field">
                  <label>每人月额度 (USD)</label>
                  <a-input-number
                    v-model:value="quotaForms[bm.key].monthly_cost_limit_usd"
                    :min="0"
                    :step="20"
                    :precision="2"
                    style="width: 100%"
                  />
                </div>
              </div>

              <div class="qc-presets">
                <span>快捷模板：</span>
                <button class="preset-btn" @click="applyQuotaPreset(bm.key, 5, 25, 100)">$5日 / $25周 / $100月</button>
                <button class="preset-btn" @click="applyQuotaPreset(bm.key, 10, 50, 200)">$10日 / $50周 / $200月</button>
                <button class="preset-btn" @click="applyQuotaPreset(bm.key, 0, 0, 0)">不限制</button>
              </div>
            </div>
          </div>

          <!-- 近 7 天全员用量排行 -->
          <div class="section-box" style="margin-top: 16px">
            <div class="sub-title" style="margin-bottom: 10px">近 7 天全员用量排行</div>
            <a-table :data-source="adminUsage?.by_user || []" :pagination="false" size="small" row-key="username">
              <a-table-column title="账号" data-index="username" />
              <a-table-column title="姓名" data-index="full_name" />
              <a-table-column title="请求数" data-index="requests" width="90" />
              <a-table-column title="总 Token" width="130">
                <template #default="{ record }"><code class="mono-sm">{{ formatNum(record.total_tokens) }}</code></template>
              </a-table-column>
              <a-table-column title="估算费用 (USD)" width="140">
                <template #default="{ record }">
                  <span style="color: #4fd1a5; font-family: ui-monospace, monospace">
                    ${{ Number(record.cost_usd || 0).toFixed(4) }}
                  </span>
                </template>
              </a-table-column>
            </a-table>
          </div>
        </a-tab-pane>
      </a-tabs>
    </div>

    <!-- 新增 / 编辑 Provider 弹窗 -->
    <a-modal
      v-model:open="providerModal"
      :title="editingProviderId ? '编辑上游模型 Provider' : '新增上游模型 Provider'"
      ok-text="保存"
      cancel-text="取消"
      @ok="saveProvider"
    >
      <a-form layout="vertical">
        <a-form-item label="名称" required>
          <a-input v-model:value="provForm.name" placeholder="例如：Google Gemini / DeepSeek 生产池" />
        </a-form-item>
        <a-form-item label="协议类型">
          <a-select v-model:value="provForm.provider_type">
            <a-select-option value="gemini">Google Gemini（原生 / OpenAI 兼容）</a-select-option>
            <a-select-option value="openai_compat">OpenAI 兼容（DeepSeek / Qwen / vLLM / OpenRouter）</a-select-option>
            <a-select-option value="anthropic">Anthropic 原生（Claude）</a-select-option>
            <a-select-option value="ccr_proxy">CCR Proxy 代理</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="Base URL">
          <a-input v-model:value="provForm.base_url" placeholder="留空使用官方默认地址" />
        </a-form-item>
        <a-form-item :label="editingProviderId ? 'API Key（留空则保持原加密密钥不变）' : 'API Key'">
          <a-input-password v-model:value="provForm.api_key" :placeholder="editingProviderId ? '不修改密钥请直接留空' : '输入上游 API Key'" />
        </a-form-item>
        <a-form-item label="默认上游模型名">
          <a-input v-model:value="provForm.default_model" placeholder="例如：gemini-3.5-flash-lite / deepseek-chat" />
        </a-form-item>
        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="权重 (Weight)">
              <a-input-number v-model:value="provForm.weight" :min="1" :max="1000" style="width: 100%" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="优先级 (Priority)">
              <a-input-number v-model:value="provForm.priority" :min="1" :max="1000" style="width: 100%" />
            </a-form-item>
          </a-col>
        </a-row>
      </a-form>
    </a-modal>

    <!-- 新增 / 编辑逻辑路由弹窗 -->
    <a-modal v-model:open="routeModal" title="配置逻辑模型路由" ok-text="保存" cancel-text="取消" @ok="saveRoute">
      <a-form layout="vertical">
        <a-form-item label="逻辑别名" required>
          <a-input v-model:value="routeForm.alias" placeholder="如 default / gemini-3.5-flash-lite / novadev-fast" />
        </a-form-item>
        <a-form-item label="计费配额桶">
          <a-select v-model:value="routeForm.bucket">
            <a-select-option value="thirdparty">第三方模型桶（thirdparty）</a-select-option>
            <a-select-option value="claude">Claude 桶（claude）</a-select-option>
            <a-select-option value="embedding">向量桶（embedding）</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="目标 Provider" required>
          <a-select v-model:value="routeForm.provider_id">
            <a-select-option v-for="p in providers" :key="p.id" :value="p.id">
              {{ p.name }} ({{ providerTypeLabel(p.provider_type) }})
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="上游真实模型名" required>
          <a-input v-model:value="routeForm.upstream_model" placeholder="上游实际模型 ID，如 gemini-3.5-flash-lite" />
        </a-form-item>
        <a-space>
          <a-checkbox v-model:checked="routeForm.is_default_chat">设为全平台默认对话路由</a-checkbox>
          <a-checkbox v-model:checked="routeForm.is_default_fast">设为默认快速路由</a-checkbox>
        </a-space>
      </a-form>
    </a-modal>

    <!-- 新增来源分流规则弹窗 -->
    <a-modal v-model:open="ruleModal" title="新增来源分流规则" ok-text="创建" cancel-text="取消" @ok="saveSourceRule">
      <a-alert
        type="info"
        show-icon
        style="margin-bottom: 12px"
        message="当指定功能模块发起 AI 请求时，网关自动将请求转发至选定的目标模型路由，实现不同场景的成本与效果平衡。"
      />
      <a-form layout="vertical">
        <a-form-item label="规则名称" required>
          <a-input v-model:value="ruleForm.name" placeholder="例如：智能助手走轻量高速模型" />
        </a-form-item>
        <a-form-item label="匹配调用来源" required>
          <a-select v-model:value="ruleForm.source_pattern">
            <a-select-option v-for="opt in sourceOptions" :key="opt.value" :value="opt.value">
              {{ opt.label }} — {{ opt.hint }}
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="转发到目标模型路由" required>
          <a-select v-model:value="ruleForm.override_route_alias" placeholder="选择已配置的逻辑模型路由">
            <a-select-option v-for="r in routes" :key="r.id" :value="r.alias">
              {{ r.alias }}（{{ bucketLabel(r.bucket) }}）
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="优先级（数值越大越优先）">
          <a-input-number v-model:value="ruleForm.priority" :min="1" :max="1000" style="width: 100%" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 单人临时加额弹窗（人员下拉搜索） -->
    <a-modal v-model:open="adjModal" title="为指定成员临时加额" ok-text="确认加额" cancel-text="取消" @ok="saveQuotaAdj">
      <a-form layout="vertical">
        <a-form-item label="选择成员" required>
          <a-select
            v-model:value="adjForm.user_id"
            show-search
            option-filter-prop="label"
            placeholder="搜索账号或姓名..."
          >
            <a-select-option
              v-for="u in tenantUsers"
              :key="u.id"
              :value="u.id"
              :label="`${u.username} ${u.full_name}`"
            >
              {{ u.full_name }} ({{ u.username }})
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="配额桶">
              <a-select v-model:value="adjForm.bucket">
                <a-select-option value="thirdparty">第三方模型桶</a-select-option>
                <a-select-option value="claude">Claude 桶</a-select-option>
                <a-select-option value="embedding">向量桶</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="作用周期">
              <a-select v-model:value="adjForm.period">
                <a-select-option value="daily">日额度</a-select-option>
                <a-select-option value="weekly">周额度</a-select-option>
                <a-select-option value="monthly">月额度</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
        </a-row>
        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="增加金额 (USD)">
              <a-input-number v-model:value="adjForm.delta_cost_usd" :min="1" :step="10" style="width: 100%" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="有效时长 (小时)">
              <a-input-number v-model:value="adjForm.hours_valid" :min="1" :max="720" style="width: 100%" />
            </a-form-item>
          </a-col>
        </a-row>
        <a-form-item label="加额原因">
          <a-input v-model:value="adjForm.reason" />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style scoped>
.gw-admin-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
  height: calc(100vh - 104px);
  overflow-y: auto;
  padding-right: 6px;
  padding-bottom: 24px;
  color: rgba(255, 255, 255, 0.88);
}
.gw-header-card,
.gw-panel {
  background: #17181c;
  border: 1px solid #282a30;
  border-radius: 10px;
  padding: 16px 18px;
}
.gw-head-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}
.gw-title {
  font-size: 16px;
  font-weight: 600;
  color: #fff;
}
.gw-sub {
  margin-top: 3px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.48);
}
.tab-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-bottom: 12px;
  flex-wrap: wrap;
}
.tab-hint {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.48);
  flex: 1;
  min-width: 240px;
}
.sub-title {
  font-size: 13.5px;
  font-weight: 600;
  color: #fff;
  margin-bottom: 2px;
}
.mono-sm {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  color: #e6edf3;
}
.muted-sm {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.45);
}
.health-ok {
  color: #4fd1a5;
  font-size: 12.5px;
  display: flex;
  align-items: center;
  gap: 6px;
}
.lat-chip {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 6px;
  background: rgba(79, 209, 165, 0.14);
  font-family: ui-monospace, monospace;
}
.health-err {
  color: #ff7875;
  font-size: 12.5px;
}
.err-snippet {
  margin-top: 2px;
  font-size: 11px;
  color: rgba(255, 120, 117, 0.8);
  max-width: 210px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.health-unknown {
  color: rgba(255, 255, 255, 0.42);
  font-size: 12px;
}
.target-chip {
  display: inline-block;
  margin-right: 8px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.78);
}
.section-box {
  background: #131418;
  border: 1px solid #24262c;
  border-radius: 8px;
  padding: 14px;
}
.quota-config-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 12px;
}
.qc-card {
  background: #131418;
  border: 1px solid #262932;
  border-radius: 10px;
  padding: 14px;
}
.qc-card-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
  margin-bottom: 12px;
}
.qc-card-title {
  font-size: 13.5px;
  font-weight: 600;
  color: #fff;
}
.qc-card-desc {
  margin-top: 2px;
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.45);
}
.qc-inputs {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  gap: 8px;
}
.qc-field label {
  display: block;
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.55);
  margin-bottom: 4px;
}
.qc-presets {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid #22242b;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.45);
}
.preset-btn {
  border: 1px solid #2e323c;
  background: #1b1e25;
  color: rgba(255, 255, 255, 0.72);
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 5px;
  cursor: pointer;
}
.preset-btn:hover {
  border-color: #4fd1a5;
  color: #4fd1a5;
}
</style>
