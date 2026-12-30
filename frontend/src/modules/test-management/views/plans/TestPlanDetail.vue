<script setup lang="ts">
/**
 * 测试计划详情页（/testing/plans/:id）
 * - 三端并行轮次看板（Web / Android / iOS / API）
 * - 新增测试轮次（支持从用例库 / 动态回归集导入）& 归入已有独立套件
 * - 关联开发自测门禁与一键生成发布质量报告
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  ArrowLeftOutlined,
  PlusOutlined,
  PlayCircleOutlined,
  FileTextOutlined,
  ToolOutlined,
  SwapOutlined,
  ReloadOutlined,
  LinkOutlined,
  ForwardOutlined,
  EditOutlined,
  DeleteOutlined,
} from '@ant-design/icons-vue'
import { suiteApi, userApi } from '@/api'
import { tmPlanApi, tmReportApi, tmSuiteApi } from '@/api/testManagementApi'
import { requirementApi, type WIRequirementItem } from '@/modules/work-items/api/reqTaskApi'
import { isModuleEnabled } from '@/core/moduleRegistry'
import CasePickerModal from '@/modules/test-management/components/CasePickerModal.vue'
import SuiteCompareDrawer from '@/modules/test-management/components/SuiteCompareDrawer.vue'

const route = useRoute()
const router = useRouter()

const fromProjectId = computed(() => (route.query.from_project ? String(route.query.from_project) : ''))
function handleBack() {
  if (fromProjectId.value) {
    const tab = route.query.tab ? String(route.query.tab) : 'plan'
    router.push({ path: `/management/projects/${fromProjectId.value}`, query: { tab } })
  } else {
    router.push('/testing/plans')
  }
}

const planId = computed(() => String(route.params.id || ''))
const loading = ref(false)
const detail = ref<any>(null)
const users = ref<Array<{ id: string; username: string; full_name?: string }>>([])
const projectRequirements = ref<WIRequirementItem[]>([])
const platformTab = ref<string>('all')
const ROUND_VIEW_KEY = 'novadev_tm_round_view_mode_v1'
const roundViewMode = ref<'table' | 'card'>(
  (localStorage.getItem(ROUND_VIEW_KEY) as 'table' | 'card') || 'table'
)
watch(roundViewMode, (val) => {
  localStorage.setItem(ROUND_VIEW_KEY, val)
})

function formatDateTime(iso?: string | null): string {
  if (!iso) return '-'
  return String(iso).slice(0, 16).replace('T', ' ')
}

// 新增轮次弹窗（支持单端或多端综合混合轮，名称可留空自动按端生成）
const roundModalOpen = ref(false)
const creatingRound = ref(false)
const pickerOpen = ref(false)
const roundForm = reactive({
  name: '',
  description: '',
  platforms: ['web'] as string[],
  suite_kind: 'full',
  responsible_person_id: undefined as string | undefined,
  estimated_hours: undefined as number | undefined,
  requirement_ids: [] as string[],
  start_at: undefined as string | undefined,
  end_at: undefined as string | undefined,
  case_ids: [] as string[],
  case_set_id: undefined as string | undefined,
  target_url: '',
  build_ref: '',
})

const roundPickerPlatform = computed(() =>
  roundForm.platforms.length === 1 ? roundForm.platforms[0] : 'mixed'
)

// 直接在计划页开下一轮回归（基于任意轮次派生 R+1）
const retestModalOpen = ref(false)
const retestSubmitting = ref(false)
const retestParentRound = ref<any>(null)
const retestForm = reactive({
  name: '',
  scope: 'failed_blocked' as 'failed_blocked' | 'not_passed' | 'all',
  build_ref: '',
  target_url: '',
  inherit_assignees: true,
})

// 编辑轮次弹窗
const editRoundOpen = ref(false)
const savingEditRound = ref(false)
const editRoundForm = reactive({
  id: '',
  name: '',
  status: 'pending',
  responsible_person_id: undefined as string | undefined,
  start_at: undefined as string | undefined,
  end_at: undefined as string | undefined,
  target_url: '',
  build_ref: '',
  raw_ctx: {} as Record<string, any>,
})

// 归入已有独立套件
const attachModalOpen = ref(false)
const standaloneSuites = ref<any[]>([])
const attachSuiteId = ref<string | undefined>(undefined)
const attaching = ref(false)

// 两轮 Diff 抽屉
const compareOpen = ref(false)
const compareSuiteId = ref('')

// 生成报告状态
const generatingReport = ref(false)
const includingReqId = ref<string | null>(null)

async function handleIncludeUncoveredReq(reqId: string, reqCode: string) {
  if (!planId.value) return
  includingReqId.value = reqId
  try {
    const res = await tmPlanApi.includeRequirement(planId.value, {
      requirement_id: reqId,
      sync_cases_to_open_rounds: true,
    })
    message.success(
      res.added_cases > 0
        ? `已将 ${reqCode} 纳入本计划，并自动拉入 ${res.added_cases} 条关联用例至当前活跃轮次`
        : `已将 ${reqCode} 纳入本计划覆盖范围`
    )
    await fetchDetail()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '纳入测试计划失败')
  } finally {
    includingReqId.value = null
  }
}

const platformLabels: Record<string, string> = {
  web: '🌐 Web 端',
  android: '🤖 Android 端',
  ios: '🍎 iOS 端',
  api: '⚡ API 接口',
  mixed: '🧩 多端综合',
}

const shortPlatformLabels: Record<string, string> = {
  web: 'Web',
  android: 'Android',
  ios: 'iOS',
  api: 'API',
  mixed: '多端',
}

function formatRoundPlatform(r: any): string {
  const pt = String(r?.platform_type || 'web').toLowerCase()
  const cov = r?.target_context_json?.platforms
  if (pt === 'mixed' && Array.isArray(cov) && cov.length > 1) {
    return `🧩 ${cov.map((p: string) => shortPlatformLabels[String(p).toLowerCase()] || p).join('+')}`
  }
  return platformLabels[pt] || pt
}

const suiteStatusMeta: Record<string, { color: string; label: string }> = {
  waiting_build: { color: 'gold', label: '待提测' },
  pending: { color: 'default', label: '待执行' },
  in_progress: { color: 'processing', label: '执行中' },
  closed: { color: 'success', label: '已结轮' },
}

const reqStatusLabels: Record<string, string> = {
  draft: '草稿',
  reviewing: '评审中',
  ready: '待开发',
  in_progress: '研发中',
  testing: '已提测',
  accepted: '已验收',
  released: '已发布',
}

async function fetchDetail() {
  if (!planId.value) return
  loading.value = true
  try {
    detail.value = await tmPlanApi.get(planId.value)
    if (detail.value?.project_id && isModuleEnabled('work_items')) {
      requirementApi
        .list({ project_id: detail.value.project_id, include_tasks: false, limit: 200 })
        .then((r) => {
          projectRequirements.value = r.items || []
        })
        .catch(() => {})
    }
  } catch {
    message.error('加载测试计划详情失败')
  } finally {
    loading.value = false
  }
}

const rounds = computed<any[]>(() => detail.value?.rounds || [])
const filteredRounds = computed(() => {
  if (platformTab.value === 'all') return rounds.value
  return rounds.value.filter((r) => (r.platform_type || 'web') === platformTab.value)
})

const availablePlatforms = computed(() => {
  const set = new Set<string>(rounds.value.map((r) => r.platform_type || 'web'))
  return Array.from(set)
})

async function handleStatusChange(newStatus: string) {
  try {
    await tmPlanApi.update(planId.value, { status: newStatus })
    message.success('计划状态已更新')
    fetchDetail()
  } catch {
    message.error('更新计划状态失败')
  }
}

function openNewRoundModal() {
  roundForm.name = ''
  roundForm.description = ''
  roundForm.platforms =
    platformTab.value !== 'all' && platformTab.value !== 'mixed'
      ? [platformTab.value]
      : ['web']
  roundForm.suite_kind = 'full'
  roundForm.responsible_person_id = undefined
  roundForm.estimated_hours = detail.value?.estimated_hours ?? undefined
  roundForm.requirement_ids = Array.isArray(detail.value?.requirement_ids) ? [...detail.value.requirement_ids] : []
  roundForm.start_at = undefined
  roundForm.end_at = undefined
  roundForm.case_ids = []
  roundForm.case_set_id = undefined
  roundForm.target_url = ''
  roundForm.build_ref = ''
  roundModalOpen.value = true
}

function onPickedCases(payload: { mode: 'cases' | 'case_set'; caseIds: string[]; caseSetId?: string }) {
  if (payload.mode === 'case_set') {
    roundForm.case_set_id = payload.caseSetId
    roundForm.case_ids = []
  } else {
    roundForm.case_ids = payload.caseIds
    roundForm.case_set_id = undefined
  }
}

async function handleCreateRound() {
  if (roundForm.platforms.length === 0) {
    message.warning('请至少勾选 1 个测试端别')
    return
  }
  creatingRound.value = true
  try {
    const target_context_json: Record<string, any> = {}
    if (roundForm.target_url.trim()) target_context_json.url = roundForm.target_url.trim()
    if (roundForm.build_ref.trim()) target_context_json.build_ref = roundForm.build_ref.trim()
    const res = await tmPlanApi.createRound(planId.value, {
      name: roundForm.name.trim() || undefined,
      description: roundForm.description.trim() || undefined,
      platform_type: roundForm.platforms.length === 1 ? roundForm.platforms[0] : 'mixed',
      platforms: roundForm.platforms,
      suite_kind: roundForm.suite_kind,
      responsible_person_id: roundForm.responsible_person_id || undefined,
      estimated_hours: roundForm.estimated_hours ?? undefined,
      requirement_ids: roundForm.requirement_ids,
      start_at: roundForm.start_at || undefined,
      end_at: roundForm.end_at || undefined,
      case_ids: roundForm.case_ids,
      case_set_id: roundForm.case_set_id,
      target_context_json: Object.keys(target_context_json).length ? target_context_json : undefined,
    })
    message.success(`已创建第 ${res.round_no || 1} 轮「${res.name || ''}」（导入 ${res.case_count ?? 0} 条用例）`)
    roundModalOpen.value = false
    fetchDetail()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建轮次失败')
  } finally {
    creatingRound.value = false
  }
}

function openRetestFromRound(r: any) {
  retestParentRound.value = r
  retestForm.name = ''
  retestForm.scope = 'failed_blocked'
  retestForm.build_ref = r?.target_context_json?.build_ref || ''
  retestForm.target_url = r?.target_context_json?.url || ''
  retestForm.inherit_assignees = true
  retestModalOpen.value = true
}

async function handleSubmitRetestRound() {
  if (!retestParentRound.value?.id) return
  retestSubmitting.value = true
  try {
    const statusMap: Record<string, string[]> = {
      failed_blocked: ['fail', 'blocked'],
      not_passed: ['fail', 'blocked', 'not_executed'],
      all: ['pass', 'fail', 'blocked', 'not_executed', 'na'],
    }
    const res = await tmSuiteApi.createRetestRound(retestParentRound.value.id, {
      name: retestForm.name.trim() || undefined,
      include_statuses: statusMap[retestForm.scope] || ['fail', 'blocked'],
      include_retest: true,
      include_unrunnable: true,
      inherit_assignees: retestForm.inherit_assignees,
      build_ref: retestForm.build_ref.trim() || undefined,
      target_url: retestForm.target_url.trim() || undefined,
    })
    message.success(`已开启第 ${res.round_no} 轮回归「${res.name}」（带入 ${res.case_count} 条用例）`)
    retestModalOpen.value = false
    await fetchDetail()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '开启下一轮回归失败')
  } finally {
    retestSubmitting.value = false
  }
}

function openEditRound(r: any) {
  const ctx = r?.target_context_json || {}
  editRoundForm.id = r.id
  editRoundForm.name = r.name || ''
  editRoundForm.status = r.status || 'pending'
  editRoundForm.responsible_person_id = r.responsible_person_id || r.responsible_person?.id || undefined
  editRoundForm.start_at = r.start_at || undefined
  editRoundForm.end_at = r.end_at || undefined
  editRoundForm.target_url = ctx.url || ''
  editRoundForm.build_ref = ctx.build_ref || ''
  editRoundForm.raw_ctx = { ...ctx }
  editRoundOpen.value = true
}

async function handleSaveEditRound() {
  if (!editRoundForm.id || !editRoundForm.name.trim()) {
    message.warning('请输入轮次名称')
    return
  }
  savingEditRound.value = true
  try {
    const nextCtx: Record<string, any> = { ...editRoundForm.raw_ctx }
    if (editRoundForm.target_url.trim()) nextCtx.url = editRoundForm.target_url.trim()
    else delete nextCtx.url
    if (editRoundForm.build_ref.trim()) nextCtx.build_ref = editRoundForm.build_ref.trim()
    else delete nextCtx.build_ref
    await tmSuiteApi.update(editRoundForm.id, {
      name: editRoundForm.name.trim(),
      status: editRoundForm.status,
      responsible_person_id: editRoundForm.responsible_person_id || null,
      start_at: editRoundForm.start_at || null,
      end_at: editRoundForm.end_at || null,
      target_context_json: Object.keys(nextCtx).length ? nextCtx : null,
    })
    message.success('轮次信息已更新')
    editRoundOpen.value = false
    fetchDetail()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新轮次失败')
  } finally {
    savingEditRound.value = false
  }
}

function handleDeleteRound(r: any) {
  Modal.confirm({
    title: `确认删除测试轮次「${r.name}」？`,
    content: '删除后该轮次将从本计划中移除（软删除）。',
    okText: '确认删除',
    okType: 'danger',
    cancelText: '取消',
    onOk: async () => {
      await tmSuiteApi.delete(r.id)
      message.success('已删除测试轮次')
      fetchDetail()
    },
  })
}

async function openAttachModal() {
  attachSuiteId.value = undefined
  attachModalOpen.value = true
  try {
    const res: any = await suiteApi.list({ limit: 200 })
    const list = Array.isArray(res) ? res : (res?.items || [])
    standaloneSuites.value = list.filter((s: any) => !s.plan_id)
  } catch {
    standaloneSuites.value = []
  }
}

async function handleAttachSuite() {
  if (!attachSuiteId.value) return
  attaching.value = true
  try {
    await tmPlanApi.attachSuite(planId.value, attachSuiteId.value)
    message.success('已归入测试计划')
    attachModalOpen.value = false
    fetchDetail()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '归入套件失败')
  } finally {
    attaching.value = false
  }
}

async function handleGenerateReport() {
  if (!detail.value?.id) return
  generatingReport.value = true
  try {
    const rep = await tmReportApi.create({
      title: `${detail.value.name} · 发布质量报告`,
      project_id: detail.value.project_id,
      plan_id: detail.value.id,
      suite_ids: rounds.value.map((r) => r.id),
    })
    message.success(`已生成质量报告草稿 ${rep.report_code}`)
    router.push(`/testing/reports/${rep.id}`)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '生成质量报告失败')
  } finally {
    generatingReport.value = false
  }
}

function openCompare(suiteId: string) {
  compareSuiteId.value = suiteId
  compareOpen.value = true
}

function handleCompareCreateDefect(item: any) {
  compareOpen.value = false
  if (!compareSuiteId.value) return
  router.push({
    path: `/testing/suites/${compareSuiteId.value}`,
    query: {
      ...(item?.suite_case_id ? { suiteCaseId: String(item.suite_case_id) } : {}),
      openDefect: '1',
    },
  })
}

watch(planId, () => {
  platformTab.value = 'all'
  fetchDetail()
})

onMounted(() => {
  fetchDetail()
  userApi.list().then((res: any) => {
    users.value = Array.isArray(res) ? res : (res?.items || [])
  }).catch(() => {})
})
</script>

<template>
  <div class="plan-detail-page">
    <a-spin :spinning="loading">
      <template v-if="detail?.id">
        <div class="detail-head">
          <div class="head-left">
            <a-button type="text" @click="handleBack">
              <ArrowLeftOutlined /> {{ fromProjectId ? '返回项目工作台' : '返回测试计划' }}
            </a-button>
            <div class="title-line">
              <a-tag color="geekblue">{{ detail.plan_code }}</a-tag>
              <h2>{{ detail.name }}</h2>
              <a-tag v-for="v in (detail.versions || [])" :key="v.id" color="cyan">
                {{ v.version_name || v.version_number }}
              </a-tag>
              <a-select
                :value="detail.status"
                size="small"
                style="width: 110px"
                @change="handleStatusChange"
              >
                <a-select-option value="planned">规划中</a-select-option>
                <a-select-option value="in_progress">进行中</a-select-option>
                <a-select-option value="completed">已完成</a-select-option>
                <a-select-option value="archived">已归档</a-select-option>
              </a-select>
            </div>
            <p class="plan-desc">{{ detail.description || '暂无计划说明' }}</p>
          </div>

          <div class="head-actions">
            <a-button @click="fetchDetail"><ReloadOutlined /></a-button>
            <a-button @click="router.push({ path: '/testing/self-tests', query: { planId: detail.id } })">
              <ToolOutlined /> 开发自测
            </a-button>
            <a-button @click="openAttachModal"><LinkOutlined /> 归入独立套件</a-button>
            <a-button type="primary" @click="openNewRoundModal"><PlusOutlined /> 新增测试轮次</a-button>
            <a-button type="primary" ghost :loading="generatingReport" @click="handleGenerateReport">
              <FileTextOutlined /> 一键生成质量报告
            </a-button>
          </div>
        </div>

        <!-- 汇总指标条 + 有效质量门禁 -->
        <div class="kpi-strip">
          <div class="kpi-box">
            <span class="kpi-label">总轮次数</span>
            <strong>{{ rounds.length }}</strong>
          </div>
          <div class="kpi-box">
            <span class="kpi-label">总执行用例</span>
            <strong>{{ detail.statistics?.total || 0 }}</strong>
          </div>
          <div class="kpi-box">
            <span class="kpi-label">总体执行率</span>
            <strong>{{ detail.statistics?.execution_rate || 0 }}%</strong>
          </div>
          <div class="kpi-box success">
            <span class="kpi-label">去重最终通过率</span>
            <strong>{{ detail.statistics?.pass_rate || 0 }}%</strong>
          </div>
          <div class="kpi-box danger">
            <span class="kpi-label">失败 / 阻塞</span>
            <strong>{{ detail.statistics?.failed || 0 }} / {{ detail.statistics?.blocked || 0 }}</strong>
          </div>
          <div v-if="detail.effective_quality_gate" class="kpi-box gate">
            <span class="kpi-label">质量门禁基线</span>
            <div class="gate-tags">
              <a-tag>P0≤{{ detail.effective_quality_gate.max_open_p0 }}</a-tag>
              <a-tag>P1≤{{ detail.effective_quality_gate.max_open_p1 }}</a-tag>
              <a-tag>通过率≥{{ detail.effective_quality_gate.min_pass_rate }}%</a-tag>
            </div>
          </div>
        </div>

        <!-- 测试范围需求契约条（本计划/轮次到底测哪些需求 + 同版本已提测未覆盖需求防漏预警） -->
        <section
          v-if="detail.scope_summary && (detail.scope_summary.covered_count > 0 || detail.scope_summary.uncovered_count > 0)"
          class="section-card"
          style="padding: 12px 16px"
        >
          <div style="display: flex; flex-direction: column; gap: 8px">
            <div style="display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px">
              <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap">
                <strong style="font-size: 13px">本计划测试需求范围契约（已覆盖 {{ detail.scope_summary.covered_count }} 项需求）：</strong>
                <span v-if="!detail.scope_summary.bound_requirements?.length" style="font-size: 12px; opacity: 0.6">
                  尚未显式勾选或关联需求用例
                </span>
                <a-tag
                  v-for="rq in detail.scope_summary.bound_requirements || []"
                  :key="rq.id"
                  color="blue"
                  style="margin: 0; cursor: pointer"
                  @click="detail.project_id && router.push(`/management/projects/${detail.project_id}?tab=work_items&sub=requirements&req=${rq.id}`)"
                >
                  {{ rq.req_code }} {{ rq.title }}
                  <span v-if="rq.case_count > 0" style="opacity: 0.85">({{ rq.case_count }}用例)</span>
                </a-tag>
              </div>
            </div>
            <a-alert
              v-if="detail.scope_summary.uncovered_count > 0"
              type="warning"
              show-icon
              style="padding: 8px 12px"
            >
              <template #message>
                <div style="display: flex; flex-direction: column; gap: 6px; font-size: 12.5px">
                  <span>
                    防漏测提醒：当前关联版本/项目中尚有 <b>{{ detail.scope_summary.uncovered_count }}</b> 项已提测/推进中需求未纳入本测试计划覆盖：
                  </span>
                  <div style="display: flex; flex-wrap: wrap; gap: 8px">
                    <span
                      v-for="ur in detail.scope_summary.uncovered_requirements || []"
                      :key="ur.id"
                      style="display: inline-flex; align-items: center; gap: 4px; background: rgba(255,255,255,0.04); padding: 2px 6px; border-radius: 6px; border: 1px solid rgba(249, 115, 22, 0.35)"
                    >
                      <a-tag :color="ur.status === 'testing' ? 'red' : 'orange'" style="margin: 0">
                        {{ ur.req_code }} {{ ur.title }} ({{ reqStatusLabels[ur.status] || ur.status }})
                      </a-tag>
                      <a-button
                        type="link"
                        size="small"
                        style="padding: 0 4px; height: 20px; font-size: 12px"
                        :loading="includingReqId === ur.id"
                        @click="handleIncludeUncoveredReq(ur.id, ur.req_code)"
                      >
                        + 纳入本计划
                      </a-button>
                      <a-button
                        type="link"
                        size="small"
                        style="padding: 0 4px; height: 20px; font-size: 12px"
                        @click="router.push({ path: '/cases/list', query: { projectId: detail.project_id || undefined, requirementId: ur.id, quickCreate: '1' } })"
                      >
                        去补用例
                      </a-button>
                    </span>
                  </div>
                </div>
              </template>
            </a-alert>
          </div>
        </section>

        <!-- 全轮次结轮收口提示 -->
        <a-alert
          v-if="detail.all_rounds_closed && detail.status !== 'completed'"
          type="success"
          show-icon
          message="本测试计划下所有测试轮次均已结轮锁定，可收口标记计划完成或生成发布质量报告。"
        >
          <template #action>
            <a-space>
              <a-button size="small" type="primary" @click="handleStatusChange('completed')">标记计划已完成</a-button>
              <a-button size="small" :loading="generatingReport" @click="handleGenerateReport">生成发布报告</a-button>
            </a-space>
          </template>
        </a-alert>

        <!-- 测试轮次看板 -->
        <section class="section-card">
          <div class="section-head">
            <h3>测试轮次执行看板（支持综合混合轮 & 按端独立计 R1→R2→R3）</h3>
            <div class="section-head-tools">
              <a-radio-group v-model:value="platformTab" size="small" button-style="solid">
                <a-radio-button value="all">全部 ({{ rounds.length }})</a-radio-button>
                <a-radio-button v-for="p in availablePlatforms" :key="p" :value="p">
                  {{ platformLabels[p] || p }}
                </a-radio-button>
              </a-radio-group>
              <a-segmented
                v-model:value="roundViewMode"
                size="small"
                :options="[
                  { label: '表格', value: 'table' },
                  { label: '卡片', value: 'card' },
                ]"
              />
            </div>
          </div>

          <a-empty v-if="filteredRounds.length === 0" description="暂无测试轮次，点击右上角「新增测试轮次」即可开跑" />
          <a-table
            v-else-if="roundViewMode === 'table'"
            :data-source="filteredRounds"
            row-key="id"
            size="small"
            :pagination="false"
            :scroll="{ x: 1720 }"
          >
            <a-table-column title="轮次" :width="70" align="center">
              <template #default="{ record }">
                <a-tag color="cyan">R{{ record.round_no || 1 }}</a-tag>
              </template>
            </a-table-column>
            <a-table-column title="端别" :width="150">
              <template #default="{ record }">
                <a-tag color="blue">{{ formatRoundPlatform(record) }}</a-tag>
              </template>
            </a-table-column>
            <a-table-column title="轮次名称 / 提测环境" :width="260">
              <template #default="{ record }">
                <a class="round-tbl-link" @click="router.push(`/testing/suites/${record.id}`)">{{ record.name }}</a>
                <div v-if="record.target_context_json?.build_ref || record.target_context_json?.url" class="round-env-line">
                  <span v-if="record.target_context_json?.build_ref">{{ record.target_context_json.build_ref }}</span>
                  <span v-if="record.target_context_json?.url" class="env-url">{{ record.target_context_json.url }}</span>
                </div>
              </template>
            </a-table-column>
            <a-table-column title="状态" :width="95">
              <template #default="{ record }">
                <a-badge
                  :status="(suiteStatusMeta[record.status]?.color || 'default') as any"
                  :text="suiteStatusMeta[record.status]?.label || record.status"
                />
              </template>
            </a-table-column>
            <a-table-column title="执行进度" :width="160">
              <template #default="{ record }">
                <div class="prog-line">
                  <span>{{ (record.statistics?.total || 0) - (record.statistics?.not_executed || 0) }}/{{ record.statistics?.total || 0 }}</span>
                  <b>{{ record.statistics?.execution_rate || 0 }}%</b>
                </div>
                <a-progress :percent="record.statistics?.execution_rate || 0" :show-info="false" size="small" />
              </template>
            </a-table-column>
            <a-table-column title="通过率 / 异常" :width="170">
              <template #default="{ record }">
                <div class="mini-counts" style="margin-top: 0">
                  <b class="c-pass">{{ record.statistics?.pass_rate || 0 }}%</b>
                  <span class="c-fail">失 {{ record.statistics?.failed || 0 }}</span>
                  <span class="c-block">阻 {{ record.statistics?.blocked || 0 }}</span>
                  <span v-if="record.statistics?.ai_pending_passed > 0" class="c-ai">AI {{ record.statistics.ai_pending_passed }}</span>
                </div>
              </template>
            </a-table-column>
            <a-table-column title="测试责任人" :width="115" :ellipsis="true">
              <template #default="{ record }">
                {{ record.responsible_person?.full_name || record.responsible_person?.username || record.owner?.full_name || record.owner?.username || '未指定' }}
              </template>
            </a-table-column>
            <a-table-column title="计划开始时间" :width="140">
              <template #default="{ record }">
                <span class="round-time-txt">{{ formatDateTime(record.start_at) }}</span>
              </template>
            </a-table-column>
            <a-table-column title="计划结束时间" :width="140">
              <template #default="{ record }">
                <span class="round-time-txt">{{ formatDateTime(record.end_at) }}</span>
              </template>
            </a-table-column>
            <a-table-column title="实际开始时间" :width="140">
              <template #default="{ record }">
                <span class="round-time-txt">{{ formatDateTime(record.actual_start_at) }}</span>
              </template>
            </a-table-column>
            <a-table-column title="实际结束时间" :width="140">
              <template #default="{ record }">
                <span class="round-time-txt">{{ formatDateTime(record.actual_end_at) }}</span>
              </template>
            </a-table-column>
            <a-table-column title="操作" :width="270" fixed="right">
              <template #default="{ record }">
                <a-space size="small">
                  <a-button type="primary" size="small" @click="router.push(`/testing/suites/${record.id}`)">
                    <PlayCircleOutlined /> 执行
                  </a-button>
                  <a-button size="small" @click="openRetestFromRound(record)">
                    <ForwardOutlined /> 下一轮回归
                  </a-button>
                  <a-button size="small" @click="openCompare(record.id)">Diff</a-button>
                  <a-button size="small" type="text" @click="openEditRound(record)"><EditOutlined /></a-button>
                  <a-button size="small" type="text" danger @click="handleDeleteRound(record)"><DeleteOutlined /></a-button>
                </a-space>
              </template>
            </a-table-column>
          </a-table>

          <div v-else class="rounds-grid">
            <div v-for="r in filteredRounds" :key="r.id" class="round-card">
              <div class="round-head">
                <div class="round-title-wrap">
                  <a-tag color="cyan">R{{ r.round_no || 1 }}</a-tag>
                  <a-tag color="blue">{{ formatRoundPlatform(r) }}</a-tag>
                  <span class="round-name" :title="r.name">{{ r.name }}</span>
                </div>
                <a-badge
                  :status="(suiteStatusMeta[r.status]?.color || 'default') as any"
                  :text="suiteStatusMeta[r.status]?.label || r.status"
                />
              </div>

              <div v-if="r.target_context_json?.build_ref || r.target_context_json?.url" class="round-env-line">
                <a-tag v-if="r.target_context_json?.build_ref" size="small">构建：{{ r.target_context_json.build_ref }}</a-tag>
                <span v-if="r.target_context_json?.url" class="env-url" :title="r.target_context_json.url">{{ r.target_context_json.url }}</span>
              </div>

              <div class="round-stats">
                <div class="prog-line">
                  <span>执行率 {{ r.statistics?.execution_rate || 0 }}% ({{ (r.statistics?.total || 0) - (r.statistics?.not_executed || 0) }}/{{ r.statistics?.total || 0 }})</span>
                  <span class="pass-txt">通过率 {{ r.statistics?.pass_rate || 0 }}%</span>
                </div>
                <a-progress
                  :percent="r.statistics?.execution_rate || 0"
                  :success="{ percent: r.statistics?.pass_rate || 0 }"
                  :show-info="false"
                  size="small"
                />
                <div class="mini-counts">
                  <span class="c-pass">通过 {{ r.statistics?.passed || 0 }}</span>
                  <span v-if="r.statistics?.ai_pending_passed > 0" class="c-ai">AI待复核 {{ r.statistics.ai_pending_passed }}</span>
                  <span class="c-fail">失败 {{ r.statistics?.failed || 0 }}</span>
                  <span class="c-block">阻塞 {{ r.statistics?.blocked || 0 }}</span>
                </div>
              </div>

              <div class="round-card-meta">
                <span>责任人：{{ r.responsible_person?.full_name || r.responsible_person?.username || r.owner?.full_name || r.owner?.username || '未指定' }}</span>
                <span>计划：{{ formatDateTime(r.start_at) }} ~ {{ formatDateTime(r.end_at) }}</span>
                <span>实际：{{ formatDateTime(r.actual_start_at) }} ~ {{ formatDateTime(r.actual_end_at) }}</span>
              </div>

              <div class="round-actions">
                <div class="round-actions-left">
                  <a-button size="small" type="text" @click="openEditRound(r)"><EditOutlined /></a-button>
                  <a-button size="small" type="text" danger @click="handleDeleteRound(r)"><DeleteOutlined /></a-button>
                </div>
                <div class="round-actions-right">
                  <a-button size="small" @click="openCompare(r.id)">
                    <SwapOutlined /> Diff
                  </a-button>
                  <a-button size="small" @click="openRetestFromRound(r)">
                    <ForwardOutlined /> 开下一轮回归
                  </a-button>
                  <a-button type="primary" size="small" @click="router.push(`/testing/suites/${r.id}`)">
                    <PlayCircleOutlined /> 进入执行
                  </a-button>
                </div>
              </div>
            </div>
          </div>
        </section>

        <!-- 下半区：关联开发自测 + 已生成报告 -->
        <div class="bottom-grid">
          <section class="section-card">
            <div class="section-head">
              <h3>关联开发自测门禁 ({{ (detail.self_tests || []).length }})</h3>
              <a-button size="small" type="link" @click="router.push({ path: '/testing/self-tests', query: { planId: detail.id } })">
                全部自测单 →
              </a-button>
            </div>
            <a-empty v-if="!(detail.self_tests || []).length" description="暂未关联开发自测单" />
            <div v-else class="mini-list">
              <div
                v-for="st in detail.self_tests"
                :key="st.id"
                class="mini-row"
                @click="router.push(`/testing/self-tests/${st.id}`)"
              >
                <div>
                  <a-tag color="purple">{{ st.self_test_code }}</a-tag>
                  <span>{{ st.name }}</span>
                </div>
                <a-tag :color="st.status === 'accepted' ? 'green' : st.status === 'rejected' ? 'red' : 'blue'">
                  {{ st.status }}
                </a-tag>
              </div>
            </div>
          </section>

          <section class="section-card">
            <div class="section-head">
              <h3>关联发布质量报告 ({{ (detail.reports || []).length }})</h3>
              <a-button size="small" type="link" @click="handleGenerateReport">
                + 新建报告草稿
              </a-button>
            </div>
            <a-empty v-if="!(detail.reports || []).length" description="尚未生成质量报告" />
            <div v-else class="mini-list">
              <div
                v-for="rep in detail.reports"
                :key="rep.id"
                class="mini-row"
                @click="router.push(`/testing/reports/${rep.id}`)"
              >
                <div>
                  <a-tag color="geekblue">{{ rep.report_code }}</a-tag>
                  <span>{{ rep.title }}</span>
                </div>
                <div>
                  <a-tag :color="rep.release_decision === 'go' ? 'green' : rep.release_decision === 'no_go' ? 'red' : 'orange'">
                    {{ rep.release_decision === 'go' ? '建议放行' : rep.release_decision === 'no_go' ? '不建议放行' : '有条件放行' }}
                  </a-tag>
                  <a-tag :color="rep.status === 'published' ? 'blue' : 'default'">
                    {{ rep.status === 'published' ? '已发布' : '草稿' }}
                  </a-tag>
                </div>
              </div>
            </div>
          </section>
        </div>
      </template>
    </a-spin>

    <!-- 新增轮次弹窗 -->
    <a-modal
      v-model:open="roundModalOpen"
      title="新增测试轮次"
      width="640px"
      :confirm-loading="creatingRound"
      ok-text="创建轮次"
      @ok="handleCreateRound"
    >
      <a-form layout="vertical">
        <a-form-item label="涉及端别（单选建单端轮次，多选自动合并为综合混合轮次一起测试）" required>
          <a-checkbox-group v-model:value="roundForm.platforms">
            <a-checkbox value="web">🌐 Web 端</a-checkbox>
            <a-checkbox value="android">🤖 Android 端</a-checkbox>
            <a-checkbox value="ios">🍎 iOS 端</a-checkbox>
            <a-checkbox value="api">⚡ API / 服务端</a-checkbox>
          </a-checkbox-group>
        </a-form-item>
        <div class="form-row-2">
          <a-form-item label="轮次名称（留空自动命名）">
            <a-input v-model:value="roundForm.name" placeholder="留空自动生成，如 Web+Android 第 1 轮 · 全量功能" />
          </a-form-item>
          <a-form-item label="轮次类型">
            <a-select v-model:value="roundForm.suite_kind">
              <a-select-option value="smoke">冒烟测试</a-select-option>
              <a-select-option value="full">全量功能</a-select-option>
              <a-select-option value="regression">回归验证</a-select-option>
            </a-select>
          </a-form-item>
        </div>
        <div class="form-row-2">
          <a-form-item label="测试责任人">
            <a-select
              v-model:value="roundForm.responsible_person_id"
              allow-clear
              show-search
              option-filter-prop="label"
              placeholder="默认继承计划负责人"
            >
              <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                {{ u.full_name || u.username }}
              </a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="被测地址 / 包路径（可选）">
            <a-input v-model:value="roundForm.target_url" placeholder="https://staging.example.com 或 APK/IPA 路径" />
          </a-form-item>
        </div>
        <div class="form-row-2">
          <a-form-item label="计划开始时间">
            <a-date-picker
              v-model:value="roundForm.start_at"
              show-time
              value-format="YYYY-MM-DDTHH:mm:ssZ"
              placeholder="默认继承计划"
              style="width: 100%"
            />
          </a-form-item>
          <a-form-item label="计划结束时间">
            <a-date-picker
              v-model:value="roundForm.end_at"
              show-time
              value-format="YYYY-MM-DDTHH:mm:ssZ"
              placeholder="默认继承计划"
              style="width: 100%"
            />
          </a-form-item>
        </div>
        <div class="form-row-2">
          <a-form-item label="构建号 / 分支（可选）">
            <a-input v-model:value="roundForm.build_ref" placeholder="release/v2.6 #1024" />
          </a-form-item>
          <a-form-item label="本轮预估测试工时 (h)">
            <a-input-number v-model:value="roundForm.estimated_hours" :min="0" :step="4" placeholder="如 16h" style="width: 100%" />
          </a-form-item>
        </div>
        <a-form-item v-if="projectRequirements.length" label="本轮验证需求范围（自动将所选需求关联的有效用例带入本轮）">
          <a-select
            v-model:value="roundForm.requirement_ids"
            mode="multiple"
            allow-clear
            show-search
            option-filter-prop="label"
            placeholder="选择本轮需要覆盖测试的需求 REQ"
          >
            <a-select-option
              v-for="r in projectRequirements"
              :key="r.id"
              :value="r.id"
              :label="`${r.req_code} ${r.title}`"
            >
              {{ r.req_code }} · {{ r.title }} ({{ r.status }})
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="导入其他测试用例 / 回归集">
          <a-space>
            <a-button @click="pickerOpen = true">选择用例 / 回归集</a-button>
            <a-tag v-if="roundForm.case_set_id" color="geekblue">已选回归用例集</a-tag>
            <a-tag v-else-if="roundForm.case_ids.length > 0" color="green">已选 {{ roundForm.case_ids.length }} 条</a-tag>
          </a-space>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 直接开下一轮回归弹窗 -->
    <a-modal
      v-model:open="retestModalOpen"
      :title="`基于「${retestParentRound?.name || ''}」开启下一轮回归`"
      width="560px"
      :confirm-loading="retestSubmitting"
      ok-text="生成回归轮次"
      @ok="handleSubmitRetestRound"
    >
      <a-form layout="vertical">
        <a-form-item label="带入用例范围">
          <a-radio-group v-model:value="retestForm.scope">
            <a-radio value="failed_blocked">失败 + 阻塞 + 缺陷已修待复测项（推荐回归）</a-radio>
            <a-radio value="not_passed">所有未通过项（含未执行 / 失败 / 阻塞）</a-radio>
            <a-radio value="all">全量用例（发版封板整轮回归）</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item label="新轮次名称（留空自动编号）">
          <a-input v-model:value="retestForm.name" placeholder="留空自动生成，如 Web+Android 第 2 轮 · 回归复测" />
        </a-form-item>
        <div class="form-row-2">
          <a-form-item label="本次提测构建号 / 分支（可选更新）">
            <a-input v-model:value="retestForm.build_ref" placeholder="release/v2.6 #1032" />
          </a-form-item>
          <a-form-item label="被测地址 / 安装包（可选更新）">
            <a-input v-model:value="retestForm.target_url" placeholder="https://staging.example.com" />
          </a-form-item>
        </div>
        <a-form-item>
          <a-checkbox v-model:checked="retestForm.inherit_assignees">沿用上轮执行责任人分配</a-checkbox>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 编辑轮次信息弹窗 -->
    <a-modal
      v-model:open="editRoundOpen"
      title="编辑测试轮次信息"
      width="520px"
      :confirm-loading="savingEditRound"
      ok-text="保存修改"
      @ok="handleSaveEditRound"
    >
      <a-form layout="vertical">
        <a-form-item label="轮次名称" required>
          <a-input v-model:value="editRoundForm.name" />
        </a-form-item>
        <a-form-item label="轮次状态">
          <a-select v-model:value="editRoundForm.status">
            <a-select-option value="waiting_build">待提测</a-select-option>
            <a-select-option value="pending">待执行</a-select-option>
            <a-select-option value="in_progress">执行中</a-select-option>
            <a-select-option value="closed">已结轮</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="测试责任人">
          <a-select
            v-model:value="editRoundForm.responsible_person_id"
            allow-clear
            show-search
            option-filter-prop="label"
            placeholder="选择测试责任人"
          >
            <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
              {{ u.full_name || u.username }}
            </a-select-option>
          </a-select>
        </a-form-item>
        <div class="form-row-2">
          <a-form-item label="计划开始时间">
            <a-date-picker
              v-model:value="editRoundForm.start_at"
              show-time
              value-format="YYYY-MM-DDTHH:mm:ssZ"
              style="width: 100%"
            />
          </a-form-item>
          <a-form-item label="计划结束时间">
            <a-date-picker
              v-model:value="editRoundForm.end_at"
              show-time
              value-format="YYYY-MM-DDTHH:mm:ssZ"
              style="width: 100%"
            />
          </a-form-item>
        </div>
        <a-form-item label="被测地址 / 包路径">
          <a-input v-model:value="editRoundForm.target_url" placeholder="https://staging.example.com" />
        </a-form-item>
        <a-form-item label="构建号 / 分支">
          <a-input v-model:value="editRoundForm.build_ref" placeholder="release/v2.6 #1024" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 归入已有独立套件 -->
    <a-modal
      v-model:open="attachModalOpen"
      title="将已有独立执行套件归入本计划"
      :confirm-loading="attaching"
      @ok="handleAttachSuite"
    >
      <a-select
        v-model:value="attachSuiteId"
        placeholder="选择一个尚未归属任何计划的独立套件"
        style="width: 100%"
        show-search
        option-filter-prop="label"
      >
        <a-select-option v-for="s in standaloneSuites" :key="s.id" :value="s.id" :label="s.name">
          {{ s.name }}
        </a-select-option>
      </a-select>
    </a-modal>

    <CasePickerModal
      v-model:open="pickerOpen"
      :project-id="detail?.project_id"
      :target-platform="roundPickerPlatform"
      title="为新轮次挑选用例或回归集"
      @confirm="onPickedCases"
    />

    <SuiteCompareDrawer
      v-model:open="compareOpen"
      :suite-id="compareSuiteId"
      :candidate-suites="rounds"
      @create-defect="handleCompareCreateDefect"
    />
  </div>
</template>

<style scoped>
.plan-detail-page {
  flex: 1;
  min-height: 0;
  height: 100%;
  overflow-y: auto;
  padding: 20px 24px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.detail-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  flex-wrap: wrap;
  gap: 14px;
}
.title-line {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 6px;
}
.title-line h2 {
  margin: 0;
  font-size: 20px;
}
.plan-desc {
  margin: 6px 0 0;
  opacity: 0.72;
  font-size: 13px;
}
.head-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.kpi-strip {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 12px;
  margin-top: 12px;
}
.kpi-box {
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid rgba(140, 149, 159, 0.24);
  background: rgba(255, 255, 255, 0.03);
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.kpi-label {
  font-size: 12px;
  opacity: 0.7;
}
.kpi-box strong {
  font-size: 20px;
}
.kpi-box.success strong {
  color: #52c41a;
}
.kpi-box.danger strong {
  color: #ff4d4f;
}
.gate-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 2px;
}
.section-card {
  margin-top: 16px;
  padding: 16px;
  border-radius: 12px;
  border: 1px solid rgba(140, 149, 159, 0.24);
  background: rgba(255, 255, 255, 0.02);
}
.section-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 14px;
  flex-wrap: wrap;
  gap: 10px;
}
.section-head h3 {
  margin: 0;
  font-size: 16px;
}
.section-head-tools {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.round-tbl-link {
  font-weight: 600;
}
.round-time-txt {
  font-size: 12px;
  opacity: 0.72;
}
.round-card-meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 11.5px;
  opacity: 0.72;
}
.rounds-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
  gap: 14px;
}
.round-card {
  padding: 14px;
  border-radius: 10px;
  border: 1px solid rgba(140, 149, 159, 0.24);
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.round-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.round-title-wrap {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.round-name {
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.prog-line {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  margin-bottom: 4px;
}
.pass-txt {
  color: #52c41a;
  font-weight: 600;
}
.mini-counts {
  display: flex;
  gap: 10px;
  font-size: 12px;
  margin-top: 6px;
}
.c-pass { color: #52c41a; }
.c-ai { color: #b37feb; }
.c-fail { color: #ff4d4f; }
.c-block { color: #faad14; }
.round-env-line {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  opacity: 0.78;
  overflow: hidden;
}
.env-url {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: monospace;
}
.round-actions {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  border-top: 1px solid rgba(140, 149, 159, 0.16);
  padding-top: 8px;
}
.round-actions-left,
.round-actions-right {
  display: flex;
  align-items: center;
  gap: 6px;
}
.bottom-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}
@media (max-width: 960px) {
  .bottom-grid {
    grid-template-columns: 1fr;
  }
}
.mini-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.mini-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid rgba(140, 149, 159, 0.2);
  cursor: pointer;
}
.mini-row:hover {
  border-color: #1677ff;
}
.form-row-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
</style>
