<script setup lang="ts">
/**
 * 草稿箱与统一三层审批中心（`/ai/approvals`）
 * - 层 1（草稿箱 · AI 写意图）：结构化卡片展示 + Markdown 描述渲染 + 逐条在线编辑/补附件 + 采纳/跳过 + 批量采纳/批量跳过 + URL 定位高亮
 * - 层 2（Claude 工具审批）：风险分级标色 + 一键跳转会话 + 参数展开预览 + 本次允许 / 本会话允许 / 拒绝并附带引导原因
 * - 层 3（高危与质量复核审批）：展示申请人、详情与审批备注，支持附意见通过/驳回
 */
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  CheckCircleOutlined,
  CloseCircleOutlined,
  ExportOutlined,
  ReloadOutlined,
  SearchOutlined,
} from '@ant-design/icons-vue'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'
import { defectConfigApi } from '@/modules/work-items/defects/api/defectApi'
import { isModuleEnabled } from '@/core/moduleRegistry'
import { projectApi, userApi, versionApi } from '@/api'
import { environmentApi } from '@/modules/api-testing/api/apiTestApi'
import DraftItemPanel, { type DraftLookupOptions } from '@/components/ai/DraftItemPanel.vue'

const route = useRoute()
const router = useRouter()

const activeTab = ref<'drafts' | 'claude' | 'gov'>('drafts')
const statusFilter = ref<'pending' | 'all'>('pending')
const intentTypeFilter = ref<string>('all')
const keyword = ref('')

const unified = ref<any>({ claude_tool_approvals: [], ai_intent_drafts: [], governance_approvals: [] })
const loading = ref(false)
const actingId = ref<string | null>(null)
const batchBusy = ref(false)

// 草稿勾选集合
const selectedIntentIds = ref<string[]>([])
const highlightedIntentId = ref<string>('')

// 共享下拉选项（一次拉取，所有草稿卡片复用）
const lookupOptions = reactive<Required<DraftLookupOptions>>({
  projects: [],
  severities: [],
  modules: [],
  states: [],
  versions: [],
  users: [],
  environments: [],
})

// Claude 拒绝原因弹窗
const denyModalOpen = ref(false)
const denyTargetId = ref('')
const denyReason = ref('')

// Claude 参数查看弹窗
const paramPreviewOpen = ref(false)
const paramPreviewTitle = ref('')
const paramPreviewJson = ref('')

// 治理审批意见弹窗
const govModalOpen = ref(false)
const govTargetId = ref('')
const govDecision = ref<'approved' | 'rejected'>('approved')
const govComment = ref('')

const INTENT_TYPE_FILTERS = [
  { label: '全部类型', value: 'all' },
  { label: '新建缺陷', value: 'create_defect' },
  { label: '缺陷流转', value: 'transition_defect' },
  { label: '测试计划', value: 'trigger_test_plan' },
  { label: '批量派发', value: 'dispatch_claude_batch' },
  { label: '项目记忆', value: 'propose_scope_memory' },
]

const filteredDrafts = computed<any[]>(() => {
  const list: any[] = Array.isArray(unified.value.ai_intent_drafts) ? unified.value.ai_intent_drafts : []
  const kw = keyword.value.trim().toLowerCase()
  return list.filter((item) => {
    if (intentTypeFilter.value !== 'all' && item.intent_type !== intentTypeFilter.value) return false
    if (!kw) return true
    const hay = [
      item.title,
      item.creator_name,
      item.diff_preview?.title,
      item.diff_preview?.project_name,
      item.diff_preview?.description,
      item.action_payload?.title,
      item.action_payload?.description,
    ]
      .filter(Boolean)
      .join(' ')
      .toLowerCase()
    return hay.includes(kw)
  })
})

const pendingVisibleDrafts = computed<any[]>(() => filteredDrafts.value.filter((d) => d.status === 'pending'))

const allPendingSelected = computed<boolean>(() => {
  if (!pendingVisibleDrafts.value.length) return false
  return pendingVisibleDrafts.value.every((d) => selectedIntentIds.value.includes(d.id))
})

const indeterminateSelected = computed<boolean>(() => {
  if (!pendingVisibleDrafts.value.length) return false
  const hit = pendingVisibleDrafts.value.filter((d) => selectedIntentIds.value.includes(d.id)).length
  return hit > 0 && hit < pendingVisibleDrafts.value.length
})

function extractErr(e: any, fallback: string): string {
  return e?.response?.data?.detail || e?.response?.data?.message || e?.message || fallback
}

function formatTime(iso?: string | null): string {
  if (!iso) return '-'
  return iso.replace('T', ' ').slice(0, 19)
}

async function loadLookupOptions() {
  const workItemsOn = isModuleEnabled('work_items')
  const apiTestingOn = isModuleEnabled('api_testing')
  const [projs, sevs, mods, sts, vers, users, envs] = await Promise.allSettled([
    projectApi.list({ limit: 200 }),
    workItemsOn ? defectConfigApi.getSeverities() : Promise.resolve([]),
    workItemsOn ? defectConfigApi.getModules() : Promise.resolve([]),
    workItemsOn ? defectConfigApi.getStates() : Promise.resolve([]),
    versionApi.list({ limit: 200 }),
    userApi.list(),
    apiTestingOn ? environmentApi.list({ limit: 200 }) : Promise.resolve([]),
  ])
  const toArr = (r: PromiseSettledResult<any>) => {
    if (r.status !== 'fulfilled') return []
    const v = r.value
    if (Array.isArray(v)) return v
    if (Array.isArray(v?.items)) return v.items
    if (Array.isArray(v?.data)) return v.data
    return []
  }
  lookupOptions.projects = toArr(projs)
  lookupOptions.severities = toArr(sevs)
  lookupOptions.modules = toArr(mods)
  lookupOptions.states = toArr(sts)
  lookupOptions.versions = toArr(vers)
  lookupOptions.users = toArr(users)
  lookupOptions.environments = toArr(envs)
}

async function loadAll() {
  loading.value = true
  try {
    const res: any = await aiPlatformApi.listUnifiedApprovals(statusFilter.value)
    unified.value = res || { claude_tool_approvals: [], ai_intent_drafts: [], governance_approvals: [] }
    // 清理已不在 pending 列表中的勾选
    const pendingSet = new Set(
      (unified.value.ai_intent_drafts || []).filter((d: any) => d.status === 'pending').map((d: any) => d.id)
    )
    selectedIntentIds.value = selectedIntentIds.value.filter((id) => pendingSet.has(id))
  } catch (e: any) {
    message.error(extractErr(e, '加载审批中心失败'))
  } finally {
    loading.value = false
  }
}

async function locateTargetIntentFromQuery() {
  const qId = String(route.query.intent_id || '').trim()
  if (!qId) return
  activeTab.value = 'drafts'
  highlightedIntentId.value = qId
  const list: any[] = unified.value.ai_intent_drafts || []
  if (!list.some((x) => x.id === qId) && statusFilter.value === 'pending') {
    // 若该草稿已导入或已跳过，自动切换到「全部历史」定位
    statusFilter.value = 'all'
    await loadAll()
  }
  await nextTick()
  const el = document.getElementById(`draft-card-${qId}`)
  if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' })
}

function toggleSelectIntent(id: string, checked: boolean) {
  if (checked) {
    if (!selectedIntentIds.value.includes(id)) selectedIntentIds.value = [...selectedIntentIds.value, id]
  } else {
    selectedIntentIds.value = selectedIntentIds.value.filter((x) => x !== id)
  }
}

function toggleSelectAllPending(checked: boolean) {
  if (checked) {
    selectedIntentIds.value = pendingVisibleDrafts.value.map((d) => d.id)
  } else {
    selectedIntentIds.value = []
  }
}

async function handleBatchDecide(action: 'confirm' | 'cancel') {
  const ids = [...selectedIntentIds.value]
  if (!ids.length) return
  const actionText = action === 'confirm' ? '采纳落库' : '跳过'
  Modal.confirm({
    title: `确定批量${actionText}选中的 ${ids.length} 条草稿？`,
    content:
      action === 'confirm'
        ? '系统将按各草稿当前内容依次执行落库，单条失败不影响其余条目。'
        : '跳过后的草稿不会写入业务数据，可在「全部历史」中回查。',
    okText: `确认批量${actionText}`,
    okType: action === 'cancel' ? 'danger' : 'primary',
    cancelText: '取消',
    onOk: async () => {
      batchBusy.value = true
      try {
        const res: any = await aiPlatformApi.batchDecideIntents({ intent_ids: ids, action })
        const okCount = Number(res?.ok_count || 0)
        const failItems = (res?.items || []).filter((x: any) => !x.ok)
        if (failItems.length === 0) {
          message.success(`已批量${actionText} ${okCount} 条草稿`)
        } else {
          message.warning(
            `批量${actionText}完成：成功 ${okCount} 条，失败 ${failItems.length} 条（${failItems[0]?.error || '请检查字段'}）`
          )
        }
        selectedIntentIds.value = []
        await loadAll()
      } catch (e: any) {
        message.error(extractErr(e, `批量${actionText}失败`))
      } finally {
        batchBusy.value = false
      }
    },
  })
}

function onDraftItemUpdated(updated: any) {
  const list: any[] = unified.value.ai_intent_drafts || []
  const idx = list.findIndex((x) => x.id === updated.id)
  if (idx >= 0) {
    list[idx] = { ...list[idx], ...updated }
  }
}

async function onDraftItemDecided() {
  await loadAll()
}

// ===== Layer 2: Claude 工具审批 =====
async function decideClaudeTool(id: string, decision: 'allow' | 'allow_session' | 'deny', note?: string) {
  actingId.value = id
  try {
    await aiPlatformApi.decideClaudeApproval(id, { decision, note })
    const label = decision === 'allow' ? '已允许本次' : decision === 'allow_session' ? '已允许本会话' : '已拒绝'
    message.success(`Claude 工具审批：${label}`)
    await loadAll()
  } catch (e: any) {
    message.error(extractErr(e, '提交工具审批失败'))
  } finally {
    actingId.value = null
  }
}

function openDenyModal(id: string) {
  denyTargetId.value = id
  denyReason.value = ''
  denyModalOpen.value = true
}

async function confirmDenyWithReason() {
  denyModalOpen.value = false
  await decideClaudeTool(denyTargetId.value, 'deny', denyReason.value.trim() || undefined)
}

function openParamPreview(record: any) {
  paramPreviewTitle.value = `${record.tool_name} 工具输入参数`
  try {
    paramPreviewJson.value = JSON.stringify(record.tool_input ?? {}, null, 2)
  } catch {
    paramPreviewJson.value = String(record.tool_input ?? '')
  }
  paramPreviewOpen.value = true
}

function goClaudeSession(sessionId?: string) {
  if (!sessionId) return
  void router.push({ path: '/ai/claude', query: { session: sessionId } })
}

// ===== Layer 3: 高危与质量复核审批 =====
function openGovModal(id: string, decision: 'approved' | 'rejected') {
  govTargetId.value = id
  govDecision.value = decision
  govComment.value = ''
  govModalOpen.value = true
}

async function confirmGovDecide() {
  govModalOpen.value = false
  actingId.value = govTargetId.value
  try {
    await aiPlatformApi.decideGovernanceApproval(govTargetId.value, {
      decision: govDecision.value,
      comment: govComment.value.trim() || undefined,
    })
    message.success(`已提交治理审批：${govDecision.value === 'approved' ? '通过' : '驳回'}`)
    await loadAll()
  } catch (e: any) {
    message.error(extractErr(e, '提交治理审批失败'))
  } finally {
    actingId.value = null
  }
}

onMounted(async () => {
  void loadLookupOptions()
  await loadAll()
  await locateTargetIntentFromQuery()
})

watch(
  () => route.query.intent_id,
  () => {
    void locateTargetIntentFromQuery()
  }
)
</script>

<template>
  <div class="approvals-page">
    <a-card title="AI 草稿箱与统一三层审批中心" size="small" class="dark-card">
      <template #extra>
        <a-space>
          <a-segmented
            v-model:value="statusFilter"
            :options="[
              { label: '仅待处理', value: 'pending' },
              { label: '全部历史', value: 'all' },
            ]"
            @change="loadAll"
          />
          <a-button :loading="loading" @click="loadAll"><ReloadOutlined /> 刷新</a-button>
        </a-space>
      </template>

      <a-tabs v-model:activeKey="activeTab">
        <!-- ===== Tab 1: 草稿箱 · AI 写意图 ===== -->
        <a-tab-pane key="drafts" :tab="`📝 草稿箱 · AI 写意图 (${unified.ai_intent_drafts.length})`">
          <div class="drafts-toolbar">
            <div class="toolbar-left">
              <a-checkbox
                v-if="pendingVisibleDrafts.length"
                :checked="allPendingSelected"
                :indeterminate="indeterminateSelected"
                @update:checked="toggleSelectAllPending"
              >
                全选待确认 ({{ pendingVisibleDrafts.length }})
              </a-checkbox>

              <a-segmented
                v-model:value="intentTypeFilter"
                size="small"
                :options="INTENT_TYPE_FILTERS"
              />
            </div>

            <div class="toolbar-right">
              <a-input
                v-model:value="keyword"
                size="small"
                allow-clear
                placeholder="搜索标题 / 项目 / 描述..."
                style="width: 220px"
              >
                <template #prefix><SearchOutlined style="color: #8b949e" /></template>
              </a-input>

              <template v-if="selectedIntentIds.length">
                <a-button
                  size="small"
                  :loading="batchBusy"
                  @click="handleBatchDecide('cancel')"
                >
                  <CloseCircleOutlined /> 批量跳过 ({{ selectedIntentIds.length }})
                </a-button>
                <a-button
                  size="small"
                  type="primary"
                  class="btn-batch-adopt"
                  :loading="batchBusy"
                  @click="handleBatchDecide('confirm')"
                >
                  <CheckCircleOutlined /> 批量采纳 ({{ selectedIntentIds.length }})
                </a-button>
              </template>
            </div>
          </div>

          <a-spin :spinning="loading">
            <div v-if="!filteredDrafts.length" class="empty-drafts">
              <a-empty :description="statusFilter === 'pending' ? '当前没有待确认的 AI 草稿' : '暂无匹配的历史草稿'" />
            </div>

            <div v-else class="drafts-list">
              <div
                v-for="item in filteredDrafts"
                :id="`draft-card-${item.id}`"
                :key="item.id"
              >
                <DraftItemPanel
                  :intent="item"
                  :selectable="true"
                  :checked="selectedIntentIds.includes(item.id)"
                  :highlighted="highlightedIntentId === item.id"
                  :options="lookupOptions"
                  @update:checked="(v: boolean) => toggleSelectIntent(item.id, v)"
                  @updated="onDraftItemUpdated"
                  @confirmed="onDraftItemDecided"
                  @cancelled="onDraftItemDecided"
                />
              </div>
            </div>
          </a-spin>
        </a-tab-pane>

        <!-- ===== Tab 2: Claude 工具审批 ===== -->
        <a-tab-pane key="claude" :tab="`🔐 Claude 工具审批 (${unified.claude_tool_approvals.length})`">
          <a-table :data-source="unified.claude_tool_approvals" :loading="loading" size="small" row-key="id">
            <a-table-column title="风险" width="75">
              <template #default="{ record }">
                <a-tag
                  :color="record.risk_level === 'high' ? 'red' : record.risk_level === 'medium' ? 'gold' : 'blue'"
                  size="small"
                >
                  {{ record.risk_level === 'high' ? '高危' : record.risk_level === 'medium' ? '中危' : '低危' }}
                </a-tag>
              </template>
            </a-table-column>
            <a-table-column title="所属会话" width="180">
              <template #default="{ record }">
                <a
                  v-if="record.session_id"
                  class="session-jump-link"
                  @click="goClaudeSession(record.session_id)"
                >
                  {{ record.session_title || String(record.session_id).slice(0, 8) }} <ExportOutlined />
                </a>
                <span v-else>-</span>
              </template>
            </a-table-column>
            <a-table-column title="工具名" data-index="tool_name" width="140" />
            <a-table-column title="状态" data-index="status" width="100">
              <template #default="{ text }">
                <a-tag :color="text === 'pending' ? 'orange' : text === 'allow' || text === 'allow_session' ? 'green' : 'red'">
                  {{ text === 'pending' ? '待审批' : text === 'allow' ? '已允许' : text === 'allow_session' ? '本会话允许' : text === 'deny' ? '已拒绝' : text }}
                </a-tag>
              </template>
            </a-table-column>
            <a-table-column title="工具输入参数">
              <template #default="{ record }">
                <div class="param-cell">
                  <code class="param-code">{{ JSON.stringify(record.tool_input).slice(0, 220) }}</code>
                  <a-button type="link" size="small" style="padding: 0 4px" @click="openParamPreview(record)">
                    展开
                  </a-button>
                </div>
              </template>
            </a-table-column>
            <a-table-column title="截止时间" width="155">
              <template #default="{ record }">{{ formatTime(record.expires_at) }}</template>
            </a-table-column>
            <a-table-column title="操作" width="240">
              <template #default="{ record }">
                <a-space v-if="record.status === 'pending'" size="small">
                  <a-button type="primary" size="small" :loading="actingId === record.id" @click="decideClaudeTool(record.id, 'allow')">
                    本次允许
                  </a-button>
                  <a-button
                    v-if="record.tool_name !== 'AskUserQuestion'"
                    size="small"
                    :loading="actingId === record.id"
                    @click="decideClaudeTool(record.id, 'allow_session')"
                  >
                    本会话允许
                  </a-button>
                  <a-button danger size="small" :loading="actingId === record.id" @click="openDenyModal(record.id)">
                    拒绝
                  </a-button>
                </a-space>
                <span v-else style="color: #8b949e">{{ record.decision_note || '-' }}</span>
              </template>
            </a-table-column>
          </a-table>
        </a-tab-pane>

        <!-- ===== Tab 3: 高危与质量复核审批 ===== -->
        <a-tab-pane key="gov" :tab="`🛡️ 高危与质量复核审批 (${unified.governance_approvals.length})`">
          <a-table :data-source="unified.governance_approvals" :loading="loading" size="small" row-key="id">
            <a-table-column title="类别" data-index="category" width="130">
              <template #default="{ text }">
                <a-tag color="purple">{{ text }}</a-tag>
              </template>
            </a-table-column>
            <a-table-column title="标题" data-index="title" width="220" />
            <a-table-column title="申请人" data-index="requester_name" width="110">
              <template #default="{ text }">{{ text || '-' }}</template>
            </a-table-column>
            <a-table-column title="申请详情">
              <template #default="{ record }">
                <pre v-if="record.detail && Object.keys(record.detail).length" class="diff-pre">{{ JSON.stringify(record.detail, null, 2) }}</pre>
                <span v-else style="color: #8b949e">-</span>
              </template>
            </a-table-column>
            <a-table-column title="状态" data-index="status" width="95">
              <template #default="{ text }">
                <a-tag :color="text === 'pending' ? 'orange' : text === 'approved' ? 'green' : 'red'">
                  {{ text === 'pending' ? '待审批' : text === 'approved' ? '已通过' : text === 'rejected' ? '已驳回' : text }}
                </a-tag>
              </template>
            </a-table-column>
            <a-table-column title="截止时间" width="155">
              <template #default="{ record }">{{ formatTime(record.expires_at) }}</template>
            </a-table-column>
            <a-table-column title="操作 / 审批意见" width="190">
              <template #default="{ record }">
                <a-space v-if="record.status === 'pending'">
                  <a-button type="primary" size="small" :loading="actingId === record.id" @click="openGovModal(record.id, 'approved')">
                    通过
                  </a-button>
                  <a-button danger size="small" :loading="actingId === record.id" @click="openGovModal(record.id, 'rejected')">
                    驳回
                  </a-button>
                </a-space>
                <div v-else style="color: #8b949e; font-size: 12px">
                  <div v-if="record.approver_name">审批人：{{ record.approver_name }}</div>
                  <div>{{ record.decision_comment || '-' }}</div>
                </div>
              </template>
            </a-table-column>
          </a-table>
        </a-tab-pane>
      </a-tabs>
    </a-card>

    <!-- Claude 拒绝原因弹窗 -->
    <a-modal
      v-model:open="denyModalOpen"
      title="拒绝工具调用并引导 AI 调整方案（可选）"
      ok-text="确认拒绝"
      ok-type="danger"
      cancel-text="取消"
      @ok="confirmDenyWithReason"
    >
      <a-textarea
        v-model:value="denyReason"
        :rows="3"
        placeholder="可选输入原因，如：不要用 ssh 远程操作，请直接读取本地日志分析（AI 收到后会自动改用其他方案）"
      />
    </a-modal>

    <!-- Claude 参数展开弹窗 -->
    <a-modal
      v-model:open="paramPreviewOpen"
      :title="paramPreviewTitle"
      :width="680"
      :footer="null"
    >
      <pre class="param-full-pre">{{ paramPreviewJson }}</pre>
    </a-modal>

    <!-- 治理审批意见弹窗 -->
    <a-modal
      v-model:open="govModalOpen"
      :title="govDecision === 'approved' ? '确认通过审批' : '确认驳回审批'"
      :ok-text="govDecision === 'approved' ? '确认通过' : '确认驳回'"
      :ok-type="govDecision === 'rejected' ? 'danger' : 'primary'"
      cancel-text="取消"
      @ok="confirmGovDecide"
    >
      <a-textarea
        v-model:value="govComment"
        :rows="3"
        placeholder="可选：填写审批意见或驳回原因（将写入审计日志）"
      />
    </a-modal>
  </div>
</template>

<style scoped>
.approvals-page {
  height: calc(100vh - 104px);
  overflow-y: auto;
  padding: 16px 20px 32px;
  background: #0d1117;
  color: #e6edf3;
}

.dark-card {
  background: #161b22;
  border-color: #30363d;
}

.drafts-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 14px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #0d1117;
  border: 1px solid #262c36;
}

.toolbar-left,
.toolbar-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.btn-batch-adopt {
  background: #2ea08f;
  border-color: #2ea08f;
}

.btn-batch-adopt:hover {
  background: #36b5a2;
  border-color: #36b5a2;
}

.empty-drafts {
  padding: 40px 0;
}

.drafts-list {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.session-jump-link {
  color: #58a6ff;
  cursor: pointer;
}

.param-cell {
  display: flex;
  align-items: flex-start;
  gap: 6px;
}

.param-code {
  font-size: 12px;
  color: #79c0ff;
  word-break: break-all;
}

.param-full-pre {
  margin: 0;
  padding: 12px;
  border-radius: 6px;
  background: #0d1117;
  color: #c9d1d9;
  font-size: 12px;
  max-height: 460px;
  overflow: auto;
}

.diff-pre {
  margin: 0;
  font-size: 11px;
  max-height: 90px;
  overflow: auto;
  background: #0d1117;
  padding: 6px 8px;
  border-radius: 4px;
  color: #c9d1d9;
}
</style>
