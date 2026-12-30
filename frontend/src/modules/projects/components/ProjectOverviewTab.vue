<script setup lang="ts">
/**
 * 项目工作台 · 概览（ProjectOverviewTab v2.3）
 * - 首屏默认 use_llm=false (<50ms 秒出最新确定性数据，按需点 AI 润色梳理)
 * - 左栏单卡双态合一：[实时态势简报 | 项目周报归档 (N)]，右上角直供「📤 一键发项目周报（推飞书）」（直接带入当前简报免二次等待 LLM）
 * - 右栏「本项目我的待办」自动隐藏 0 条空分类，点击需求/任务/缺陷直接触发外壳 @open-work-item 原地滑出抽屉零跳 Tab
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import {
  CopyOutlined,
  PlusOutlined,
  ReloadOutlined,
  RobotOutlined,
  SendOutlined,
  WarningOutlined,
} from '@ant-design/icons-vue'
import { marked } from 'marked'
import dayjs from 'dayjs'
import { sanitizeHtml } from '@/utils/safeHtml'
import {
  projectWorkspaceApi,
  type ExecutiveBriefResponse,
} from '@/modules/projects/api/projectApi'
import ProjectCommentList from './ProjectCommentList.vue'

const props = defineProps<{
  projectId: string
  project: any
  canManage: boolean
  isFrozen?: boolean
  roleView?: 'overview' | 'dev' | 'qa' | 'exec'
  users: Array<{ id: string; username: string; full_name?: string | null }>
}>()

const emit = defineEmits<{
  (e: 'navigate-tab', tab: string, extraQuery?: Record<string, string>): void
  (e: 'open-work-item', type: 'requirement' | 'task' | 'defect', id: string): void
  (e: 'changed'): void
}>()

const router = useRouter()
const briefLoading = ref(false)
const brief = ref<ExecutiveBriefResponse | null>(null)
const updates = ref<any[]>([])
const leftMode = ref<'brief' | 'history'>('brief')

const myTodos = ref<any>({
  milestones: [],
  defects: [],
  requirements: [],
  tasks: [],
  self_tests: [],
  test_rounds: [],
  risks: [],
})

const sortedHealthReasons = computed(() => {
  const list = [...(brief.value?.facts?.health_reasons || [])]
  return list.sort((a, b) => (a.level === 'red' ? 0 : 1) - (b.level === 'red' ? 0 : 1))
})
const visibleHealthReasons = computed(() => sortedHealthReasons.value.slice(0, 3))
const hiddenHealthReasons = computed(() => sortedHealthReasons.value.slice(3))

const myDevTasks = computed(() => (myTodos.value.tasks || []).filter((t: any) => (t.task_type || 'dev') !== 'test'))
const myQaTasks = computed(() => (myTodos.value.tasks || []).filter((t: any) => t.task_type === 'test'))

const totalMyTodosCount = computed(() => {
  const m = myTodos.value
  return (
    (m.test_rounds?.length || 0) +
    (m.self_tests?.length || 0) +
    myDevTasks.value.length +
    myQaTasks.value.length +
    (m.defects?.length || 0) +
    (m.milestones?.length || 0) +
    (m.requirements?.length || 0) +
    (m.risks?.length || 0)
  )
})

// 项目周报发布弹窗
const pulseModalOpen = ref(false)
const draftingPulse = ref(false)
const savingPulse = ref(false)
const pulseForm = ref({
  title: '',
  health_status: 'green',
  content_md: '',
  push_feishu: true,
})
const expandedCommentPulseId = ref<string | null>(null)

// 健康灯手工覆写弹窗
const healthModalOpen = ref(false)
const healthForm = ref({ mode: 'auto' as 'auto' | 'manual', health_status: 'green', reason: '' })

async function loadAll(forceAiRefresh = false) {
  if (!props.projectId) return
  briefLoading.value = true
  try {
    const [b, u, todos] = await Promise.all([
      projectWorkspaceApi.getExecutiveBrief(props.projectId, {
        refresh: forceAiRefresh,
        use_llm: forceAiRefresh,
      }),
      projectWorkspaceApi.listUpdates(props.projectId, 20),
      projectWorkspaceApi
        .getMyTodos(props.projectId)
        .catch(() => ({ milestones: [], defects: [], requirements: [], tasks: [], self_tests: [], test_rounds: [], risks: [] })),
    ])
    brief.value = b
    updates.value = u
    myTodos.value = todos
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载项目概览失败')
  } finally {
    briefLoading.value = false
  }
}

watch(() => props.projectId, () => loadAll(false))
onMounted(() => loadAll(false))

function renderMarkdown(md?: string | null) {
  if (!md) return ''
  try {
    return sanitizeHtml(marked.parse(md, { breaks: true, async: false }) as string)
  } catch {
    return sanitizeHtml(md)
  }
}

const renderedBrief = computed(() => renderMarkdown(brief.value?.brief_md))

// 多段彩色进度分布
const msDistribution = computed(() => {
  const ms = brief.value?.facts?.metrics?.milestones || { total: 0, completed: 0, in_progress: 0, delayed: 0, pending: 0 }
  const total = Math.max(ms.total || 0, 1)
  return {
    total: ms.total || 0,
    donePct: Math.round(((ms.completed || 0) / total) * 100),
    activePct: Math.round(((ms.in_progress || 0) / total) * 100),
    delayedPct: Math.round(((ms.delayed || 0) / total) * 100),
    raw: ms,
  }
})

async function copyBriefMarkdown() {
  if (!brief.value?.brief_md) return
  try {
    await navigator.clipboard.writeText(brief.value.brief_md)
    message.success('已复制态势简报 Markdown')
  } catch {
    message.error('复制失败')
  }
}

/**
 * 零等待一键定稿发周报：直接将当前已渲染的态势简报秒填入周报弹窗（免去二次等待 LLM），也支持在弹窗内点 AI 重新起草
 */
function openQuickWeeklyReportFromBrief() {
  const wk = dayjs().format('YYYY-MM-DD')
  pulseForm.value = {
    title: `${props.project?.name || ''} · 项目进展周报 (${wk})`,
    health_status: brief.value?.facts?.health_status || 'green',
    content_md: brief.value?.brief_md || '',
    push_feishu: true,
  }
  pulseModalOpen.value = true
}

async function openPulseDraft(useAi = true) {
  pulseModalOpen.value = true
  const wk = dayjs().format('YYYY-MM-DD')
  if (!useAi) {
    pulseForm.value = {
      title: `${props.project?.name || ''} · 项目进展周报 (${wk})`,
      health_status: brief.value?.facts?.health_status || 'green',
      content_md: '',
      push_feishu: true,
    }
    return
  }
  draftingPulse.value = true
  try {
    const res = await projectWorkspaceApi.draftPulse(props.projectId)
    pulseForm.value = {
      title: res.title,
      health_status: res.health_status || 'green',
      content_md: res.content_md || '',
      push_feishu: true,
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || 'AI 起草周报失败')
  } finally {
    draftingPulse.value = false
  }
}

async function submitPulse() {
  if (!pulseForm.value.title.trim() || !pulseForm.value.content_md.trim()) {
    message.warning('请填写周报标题和进展正文')
    return
  }
  savingPulse.value = true
  try {
    await projectWorkspaceApi.createPulse(props.projectId, pulseForm.value)
    message.success('项目周报已归档并冻结当期指标快照' + (pulseForm.value.push_feishu ? '，已同步推送飞书' : ''))
    pulseModalOpen.value = false
    leftMode.value = 'history'
    await loadAll(false)
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '发布周报失败')
  } finally {
    savingPulse.value = false
  }
}

function openHealthModal() {
  healthForm.value = {
    mode: (props.project?.health_override_mode || 'auto') as 'auto' | 'manual',
    health_status: props.project?.health_status || 'green',
    reason: props.project?.health_summary || '',
  }
  healthModalOpen.value = true
}

async function submitHealthOverride() {
  if (healthForm.value.mode === 'manual' && !healthForm.value.reason.trim()) {
    message.warning('手工覆写健康灯必须填写说明理由')
    return
  }
  try {
    await projectWorkspaceApi.overrideHealth(props.projectId, healthForm.value)
    message.success('项目健康度模式已更新')
    healthModalOpen.value = false
    await loadAll(false)
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新失败')
  }
}

function healthTag(h?: string) {
  if (h === 'red') return { color: 'red', text: '🔴 延期/阻塞风险' }
  if (h === 'yellow') return { color: 'orange', text: '🟡 需重点关注' }
  return { color: 'green', text: '🟢 正常推进' }
}

function goBlocker(b: { entity_type?: string; entity_id?: string; url: string }) {
  if (b.entity_type && b.entity_id && ['requirement', 'task', 'defect'].includes(b.entity_type)) {
    emit('open-work-item', b.entity_type as any, b.entity_id)
    return
  }
  try {
    const u = new URL(b.url, window.location.origin)
    const tab = u.searchParams.get('tab')
    const taskQ = u.searchParams.get('task')
    const reqQ = u.searchParams.get('req')
    const defQ = u.searchParams.get('defect')
    if (taskQ) {
      emit('open-work-item', 'task', taskQ)
      return
    }
    if (reqQ) {
      emit('open-work-item', 'requirement', reqQ)
      return
    }
    if (defQ) {
      emit('open-work-item', 'defect', defQ)
      return
    }
    if (tab && ['overview', 'plan', 'work_items', 'releases', 'docs', 'settings'].includes(tab)) {
      const extra: Record<string, string> = {}
      for (const k of ['milestone', 'risk', 'sub']) {
        const v = u.searchParams.get(k)
        if (v) extra[k] = v
      }
      emit('navigate-tab', tab, Object.keys(extra).length ? extra : undefined)
      return
    }
  } catch {
    // fallback
  }
  router.push(b.url)
}

function handleHealthReasonClick(r: { code?: string; target_tab?: string; target_id?: string | null }) {
  const code = String(r.code || '')
  if (code === 'sprint_burndown_lag') {
    emit('navigate-tab', 'plan', r.target_id ? { view: 'sprints', sprint: r.target_id } : { view: 'sprints' })
    return
  }
  if (code === 'high_risk_overdue' || code === 'high_risk_open') {
    emit('navigate-tab', 'docs', r.target_id ? { risk: r.target_id } : undefined)
    return
  }
  if (code === 'open_p0_defects' || code === 'open_p1_defects') {
    emit('navigate-tab', 'work_items', { sub: 'defects' })
    return
  }
  const tab = r.target_tab || 'plan'
  const extra = r.target_id && tab === 'plan' ? { milestone: r.target_id } : undefined
  emit('navigate-tab', tab, extra)
}

function handleBriefMdClick(e: MouseEvent) {
  const target = (e.target as HTMLElement | null)?.closest?.('a') as HTMLAnchorElement | null
  if (!target) return
  const href = target.getAttribute('href') || ''
  if (!href) return
  if (href.startsWith('/')) {
    e.preventDefault()
    goBlocker({ url: href })
  }
}

defineExpose({ reload: () => loadAll(false), openPulseDraft })
</script>

<template>
  <div class="overview-wrap">
    <!-- 顶部 KPI 五格卡 -->
    <div class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-label">
          <span>项目健康度</span>
          <a-button v-if="canManage" type="link" size="small" style="padding: 0" @click="openHealthModal">标定</a-button>
        </div>
        <div class="kpi-val-row">
          <a-tag :color="healthTag(brief?.facts?.health_status).color" style="font-size: 14px; padding: 3px 10px">
            {{ healthTag(brief?.facts?.health_status).text }}
          </a-tag>
          <span v-if="brief?.facts?.health_override_mode === 'manual'" class="sys-sub">
            系统评估：{{ healthTag(brief?.facts?.system_health).text }}
          </span>
        </div>
        <div class="reason-chips">
          <a-tag
            v-for="(r, idx) in visibleHealthReasons"
            :key="idx"
            :color="r.level === 'red' ? 'error' : 'warning'"
            class="click-chip"
            @click="handleHealthReasonClick(r)"
          >
            {{ r.label }}
          </a-tag>
          <a-popover v-if="hiddenHealthReasons.length > 0" placement="bottomLeft">
            <template #content>
              <div style="display: flex; flex-direction: column; gap: 6px; max-width: 320px">
                <div style="font-size: 12px; font-weight: 600; color: rgba(255,255,255,0.75)">
                  其余 {{ hiddenHealthReasons.length }} 项风险与关注指标（点击直达）
                </div>
                <a-tag
                  v-for="(hr, hIdx) in hiddenHealthReasons"
                  :key="hIdx"
                  :color="hr.level === 'red' ? 'error' : 'warning'"
                  class="click-chip"
                  @click="handleHealthReasonClick(hr)"
                >
                  {{ hr.label }}
                </a-tag>
              </div>
            </template>
            <a-tag color="default" class="click-chip">+{{ hiddenHealthReasons.length }} 项更多</a-tag>
          </a-popover>
          <span v-if="!sortedHealthReasons.length" class="kpi-sub">全部健康指标正常</span>
        </div>
      </div>

      <div class="kpi-card clickable" @click="emit('navigate-tab', 'plan')">
        <div class="kpi-label">
          <span>阶段节点进度</span>
          <strong>{{ brief?.facts?.progress_pct ?? 0 }}%</strong>
        </div>
        <div class="multi-progress" :title="`已完成 ${msDistribution.raw.completed} / 进行中 ${msDistribution.raw.in_progress} / 延期 ${msDistribution.raw.delayed} / 待开始 ${msDistribution.raw.pending}`">
          <div class="mp-seg mp-done" :style="{ width: `${msDistribution.donePct}%` }" />
          <div class="mp-seg mp-active" :style="{ width: `${msDistribution.activePct}%` }" />
          <div class="mp-seg mp-delayed" :style="{ width: `${msDistribution.delayedPct}%` }" />
        </div>
        <div class="kpi-sub">
          节点 {{ msDistribution.raw.completed }}/{{ msDistribution.total }} 完成
          <span v-if="msDistribution.raw.delayed" style="color: #f87171"> · {{ msDistribution.raw.delayed }} 延期</span>
        </div>
      </div>

      <div class="kpi-card clickable" @click="emit('navigate-tab', 'work_items')">
        <div class="kpi-label">
          <span>需求与研发任务进度</span>
          <a-tag v-if="(brief?.facts?.metrics?.requirements?.scope_change || 0) > 0" color="volcano" size="small" style="margin: 0">
            +{{ brief?.facts?.metrics?.requirements?.scope_change }} 变更
          </a-tag>
        </div>
        <div class="kpi-big">
          <span>{{ brief?.facts?.metrics?.tasks?.dev_done ?? brief?.facts?.metrics?.tasks?.done ?? 0 }}/{{ brief?.facts?.metrics?.tasks?.dev_total ?? brief?.facts?.metrics?.tasks?.total ?? 0 }}</span>
          <span class="kpi-unit">研发任务</span>
        </div>
        <div class="kpi-sub">
          需求 {{ brief?.facts?.metrics?.requirements?.done ?? 0 }}/{{ brief?.facts?.metrics?.requirements?.total ?? 0 }} 验收
          <span v-if="(brief?.facts?.metrics?.requirements?.in_testing || 0) > 0" style="color: #a78bfa">
            · {{ brief?.facts?.metrics?.requirements?.in_testing }} 提测中
          </span>
          <span v-if="(brief?.facts?.metrics?.tasks?.dev_hours_total || 0) > 0">
            · {{ brief?.facts?.metrics?.tasks?.dev_hours_done ?? 0 }}/{{ brief?.facts?.metrics?.tasks?.dev_hours_total }}h
          </span>
        </div>
      </div>

      <div class="kpi-card clickable" @click="emit('navigate-tab', 'releases')">
        <div class="kpi-label">
          <span>测试准备与执行（去重终态）</span>
        </div>
        <div class="kpi-big">
          <span>{{ brief?.facts?.metrics?.testing?.pass_rate ?? 0 }}%</span>
          <span class="kpi-unit">通过率</span>
        </div>
        <div class="kpi-sub">
          执行率 {{ brief?.facts?.metrics?.testing?.execution_rate ?? 0 }}%（{{ brief?.facts?.metrics?.testing?.plan_count ?? 0 }} 计划）
          <span v-if="(brief?.facts?.metrics?.tasks?.qa_total || 0) > 0" style="color: #60a5fa">
            · 测试任务 {{ brief?.facts?.metrics?.tasks?.qa_done ?? 0 }}/{{ brief?.facts?.metrics?.tasks?.qa_total }}
          </span>
        </div>
      </div>

      <div class="kpi-card clickable" @click="emit('navigate-tab', 'work_items', { sub: 'defects' })">
        <div class="kpi-label">未闭环缺陷（P0 / P1）</div>
        <div class="kpi-big">
          <span>{{ brief?.facts?.metrics?.defects?.open ?? 0 }}</span>
          <a-tag v-if="(brief?.facts?.metrics?.defects?.p0 || 0) > 0" color="red">P0: {{ brief?.facts?.metrics?.defects?.p0 }}</a-tag>
          <a-tag v-if="(brief?.facts?.metrics?.defects?.p1 || 0) > 0" color="orange">P1: {{ brief?.facts?.metrics?.defects?.p1 }}</a-tag>
        </div>
        <div class="kpi-sub">累计 {{ brief?.facts?.metrics?.defects?.total ?? 0 }} 条，已关闭 {{ brief?.facts?.metrics?.defects?.closed ?? 0 }} 条</div>
      </div>
    </div>

    <!-- 主体双栏：左「实时态势简报 | 项目周报归档」同卡双态合一；右 高优阻塞 + 去空我的待办 -->
    <div class="overview-columns">
      <div class="col-main">
        <div class="panel-card ai-brief-card">
          <div class="pc-head" style="flex-wrap: wrap">
            <div class="pc-title">
              <a-segmented
                v-model:value="leftMode"
                size="small"
                :options="[
                  { label: '实时态势简报', value: 'brief' },
                  { label: `项目周报归档 (${updates.length})`, value: 'history' },
                ]"
              />
              <template v-if="leftMode === 'brief'">
                <a-tag v-if="brief?.ai_powered" color="blue" size="small">AI 润色 · {{ brief.ai_model }}</a-tag>
                <a-tag v-else color="default" size="small">实时客观数据</a-tag>
              </template>
            </div>

            <a-space v-if="leftMode === 'brief'" wrap>
              <a-button size="small" @click="copyBriefMarkdown">
                <template #icon><CopyOutlined /></template>复制
              </a-button>
              <a-button size="small" :loading="briefLoading" @click="loadAll(true)">
                <template #icon><ReloadOutlined /></template>AI 润色梳理
              </a-button>
              <a-button v-if="canManage && !isFrozen" size="small" type="primary" @click="openQuickWeeklyReportFromBrief">
                <template #icon><SendOutlined /></template>📤 一键发项目周报（推飞书）
              </a-button>
            </a-space>

            <a-space v-else-if="canManage && !isFrozen" wrap>
              <a-button size="small" type="primary" @click="openQuickWeeklyReportFromBrief">
                <template #icon><SendOutlined /></template>📤 定稿发本期周报
              </a-button>
              <a-button size="small" @click="openPulseDraft(false)">
                <template #icon><PlusOutlined /></template>空白新建
              </a-button>
            </a-space>
          </div>

          <!-- 态 1：实时态势简报 -->
          <a-spin v-if="leftMode === 'brief'" :spinning="briefLoading">
            <div class="brief-md" v-html="renderedBrief" @click="handleBriefMdClick" />
          </a-spin>

          <!-- 态 2：项目周报归档（不可变冻结快照 + @提及评论） -->
          <template v-else>
            <div v-if="!updates.length" class="empty-box">
              暂无历史项目周报归档。点击右上角「📤 定稿发本期周报」即可秒填当前进展、冻结指标快照并一键推送飞书群。
            </div>
            <div v-else class="pulse-timeline">
              <div v-for="u in updates" :key="u.id" class="pulse-item">
                <div class="pi-top">
                  <div class="pi-left">
                    <a-tag :color="healthTag(u.health_status).color">{{ healthTag(u.health_status).text }}</a-tag>
                    <strong class="pi-title">{{ u.title }}</strong>
                  </div>
                  <div class="pi-right">
                    <span>{{ u.author?.full_name || u.author?.username || 'PM' }}</span>
                    <span>·</span>
                    <span>{{ u.created_at ? dayjs(u.created_at).format('YYYY-MM-DD HH:mm') : '' }}</span>
                    <a-tag v-if="u.pushed_feishu_at" color="cyan" size="small">已推飞书</a-tag>
                  </div>
                </div>
                <div class="snapshot-strip">
                  <span>进度 <b>{{ u.metrics_snapshot_json?.progress_pct ?? 0 }}%</b></span>
                  <span>未关缺陷 <b>{{ u.metrics_snapshot_json?.defects?.open ?? 0 }}</b> (P0:{{ u.metrics_snapshot_json?.defects?.p0 ?? 0 }})</span>
                  <span>测试通过率 <b>{{ u.metrics_snapshot_json?.testing?.pass_rate ?? 0 }}%</b></span>
                  <span>阶段节点 <b>{{ u.metrics_snapshot_json?.milestones?.completed ?? 0 }}/{{ u.metrics_snapshot_json?.milestones?.total ?? 0 }}</b></span>
                </div>
                <div class="pi-body brief-md" v-html="renderMarkdown(u.content_md)" />
                <div class="pi-foot">
                  <a-button
                    type="link"
                    size="small"
                    style="padding: 0"
                    @click="expandedCommentPulseId = expandedCommentPulseId === u.id ? null : u.id"
                  >
                    {{ expandedCommentPulseId === u.id ? '收起协作评论' : '展开协作评论 / @提及' }}
                  </a-button>
                </div>
                <div v-if="expandedCommentPulseId === u.id" style="margin-top: 10px">
                  <ProjectCommentList :project-id="projectId" entity-type="pulse" :entity-id="u.id" :users="users" :disabled="isFrozen" />
                </div>
              </div>
            </div>
          </template>
        </div>
      </div>

      <!-- 右侧栏：高优阻塞 + 智能去空「本项目我的待办」 -->
      <div class="col-side">
        <div class="panel-card">
          <div class="pc-head">
            <div class="pc-title">
              <WarningOutlined style="color: #ef4444" />
              <span>今日 TOP 阻塞与冲突</span>
            </div>
          </div>
          <div v-if="!(brief?.facts?.top_blockers || []).length" class="empty-box">
            🎉 当前无延期节点、窗口冲突或高优阻塞项
          </div>
          <div v-else class="blocker-list">
            <div
              v-for="(b, idx) in brief?.facts?.top_blockers || []"
              :key="idx"
              class="blocker-item"
              :class="`sev-${b.severity}`"
              @click="goBlocker(b)"
            >
              <div class="bi-title">{{ b.title }}</div>
              <div class="bi-meta">责任：{{ b.owner_name }} · 点击直达处理</div>
            </div>
          </div>
        </div>

        <div class="panel-card">
          <div class="pc-head">
            <div class="pc-title">
              <span>本项目我的待办</span>
              <a-badge
                v-if="totalMyTodosCount > 0"
                :count="totalMyTodosCount"
                :number-style="{ backgroundColor: '#2563eb', fontSize: '11px' }"
              />
            </div>
          </div>

          <div v-if="totalMyTodosCount === 0" class="empty-box">
            🎉 本项目下暂无待你处理的事项
          </div>

          <template v-else>
            <!-- 1. 待办测试轮次与自测准入 -->
            <div
              v-if="(myTodos.test_rounds?.length || 0) + (myTodos.self_tests?.length || 0) > 0"
              class="todo-sec"
              style="margin-bottom: 10px"
            >
              <div class="ts-label">
                待办测试轮次与自测准入（{{ (myTodos.test_rounds?.length || 0) + (myTodos.self_tests?.length || 0) }}）
              </div>
              <div
                v-for="st in myTodos.self_tests || []"
                :key="'st_' + st.id"
                class="todo-row"
                @click="router.push(`/testing/self-tests/${st.id}?from_project=${projectId}&tab=overview`)"
              >
                <span class="tr-name">
                  <a-tag size="small" :color="st.todo_role === 'review' ? 'gold' : 'cyan'">
                    {{ st.todo_role === 'review' ? '待验收' : '待自测' }} · {{ st.code }}
                  </a-tag>
                  {{ st.name }}
                </span>
              </div>
              <div
                v-for="tr in myTodos.test_rounds || []"
                :key="'tr_' + tr.id"
                class="todo-row"
                @click="router.push(`/testing/suites/${tr.id}?from_project=${projectId}&tab=overview`)"
              >
                <span class="tr-name">
                  <a-tag size="small" color="purple">R{{ tr.round_no }}</a-tag>
                  {{ tr.name }}
                </span>
                <span class="tr-date">待测 {{ tr.pending_cases }} 条 ({{ tr.execution_rate }}%)</span>
              </div>
            </div>

            <!-- 2. 指派给我的未闭环缺陷（原地滑出抽屉） -->
            <div v-if="myTodos.defects?.length" class="todo-sec" style="margin-bottom: 10px">
              <div class="ts-label">指派给我的未闭环缺陷（{{ myTodos.defects.length }}）</div>
              <div
                v-for="d in myTodos.defects"
                :key="d.id"
                class="todo-row"
                @click="emit('open-work-item', 'defect', d.id)"
              >
                <span class="tr-name"><a-tag size="small" color="red">{{ d.severity }}</a-tag> {{ d.defect_num }} {{ d.title }}</span>
              </div>
            </div>

            <!-- 3. 我的研发任务（原地滑出抽屉） -->
            <div v-if="myDevTasks.length > 0" class="todo-sec" style="margin-bottom: 10px">
              <div class="ts-label">我的研发任务（{{ myDevTasks.length }}）</div>
              <div
                v-for="t in myDevTasks"
                :key="t.id"
                class="todo-row"
                @click="emit('open-work-item', 'task', t.id)"
              >
                <span class="tr-name"><a-tag size="small" color="blue">研 · {{ t.code }}</a-tag> {{ t.title }}</span>
                <span class="tr-date">{{ t.planned_end || '' }}</span>
              </div>
            </div>

            <!-- 4. 我的测试准备任务（原地滑出抽屉） -->
            <div v-if="myQaTasks.length > 0" class="todo-sec" style="margin-bottom: 10px">
              <div class="ts-label">我的测试准备任务（{{ myQaTasks.length }}）</div>
              <div
                v-for="t in myQaTasks"
                :key="t.id"
                class="todo-row"
                @click="emit('open-work-item', 'task', t.id)"
              >
                <span class="tr-name"><a-tag size="small" color="purple">测 · {{ t.code }}</a-tag> {{ t.title }}</span>
                <span class="tr-date">{{ t.planned_end || '' }}</span>
              </div>
            </div>

            <!-- 5. 我负责的阶段节点 -->
            <div v-if="myTodos.milestones?.length" class="todo-sec" style="margin-bottom: 10px">
              <div class="ts-label">我负责的未完成节点（{{ myTodos.milestones.length }}）</div>
              <div
                v-for="m in myTodos.milestones"
                :key="m.id"
                class="todo-row"
                @click="emit('navigate-tab', 'plan', { milestone: m.id })"
              >
                <span class="tr-name">{{ m.name }}</span>
                <span class="tr-date">{{ m.planned_end || '未设' }}</span>
              </div>
            </div>

            <!-- 6. 我的待办需求（原地滑出抽屉） -->
            <div v-if="myTodos.requirements?.length" class="todo-sec" style="margin-bottom: 10px">
              <div class="ts-label">我的待办需求（{{ myTodos.requirements.length }}）</div>
              <div
                v-for="r in myTodos.requirements"
                :key="r.id"
                class="todo-row"
                @click="emit('open-work-item', 'requirement', r.id)"
              >
                <span class="tr-name"><a-tag size="small" color="cyan">{{ r.code }}</a-tag> {{ r.title }}</span>
              </div>
            </div>

            <!-- 7. 我跟进的风险事项 -->
            <div v-if="myTodos.risks?.length" class="todo-sec">
              <div class="ts-label">我跟进的风险与阻塞（{{ myTodos.risks.length }}）</div>
              <div
                v-for="rk in myTodos.risks"
                :key="rk.id"
                class="todo-row"
                @click="emit('navigate-tab', 'docs', { risk: rk.id })"
              >
                <span class="tr-name"><a-tag size="small" color="volcano">{{ rk.level.toUpperCase() }}</a-tag> {{ rk.title }}</span>
              </div>
            </div>
          </template>
        </div>
      </div>
    </div>

    <!-- 定稿发布项目周报弹窗 -->
    <a-modal
      v-model:open="pulseModalOpen"
      title="定稿发布项目周报（自动冻结当期客观指标快照）"
      width="680px"
      ok-text="发布周报并归档"
      :confirm-loading="savingPulse"
      @ok="submitPulse"
    >
      <a-spin :spinning="draftingPulse" tip="AI 正在汇总三线进展与风险...">
        <a-form layout="vertical">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px">
            <span style="font-size: 12px; color: rgba(255,255,255,0.55)">已自动填入最新态势数据，可直接编辑定稿或调用 AI 重新润色</span>
            <a-button size="small" :loading="draftingPulse" @click="openPulseDraft(true)">
              <template #icon><RobotOutlined /></template>AI 重新起草
            </a-button>
          </div>
          <a-form-item label="周报标题" required>
            <a-input v-model:value="pulseForm.title" />
          </a-form-item>
          <a-form-item label="本期健康灯">
            <a-radio-group v-model:value="pulseForm.health_status" button-style="solid">
              <a-radio-button value="green">🟢 正常推进</a-radio-button>
              <a-radio-button value="yellow">🟡 需关注</a-radio-button>
              <a-radio-button value="red">🔴 延期/阻塞风险</a-radio-button>
            </a-radio-group>
          </a-form-item>
          <a-form-item label="进展、风险与下周计划（Markdown）" required>
            <a-textarea v-model:value="pulseForm.content_md" :rows="8" />
          </a-form-item>
          <a-checkbox v-model:checked="pulseForm.push_feishu">
            <SendOutlined /> 发布同时经通知中心推送至项目成员（站内信 + 飞书卡片）
          </a-checkbox>
        </a-form>
      </a-spin>
    </a-modal>

    <!-- 健康度标定弹窗 -->
    <a-modal v-model:open="healthModalOpen" title="项目健康度评估模式与人工标定" @ok="submitHealthOverride">
      <a-form layout="vertical">
        <a-form-item label="评估模式">
          <a-radio-group v-model:value="healthForm.mode">
            <a-radio value="auto">系统客观规则自动评估（推荐）</a-radio>
            <a-radio value="manual">PM 手工覆写（需填写说明理由并记入审计）</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item v-if="healthForm.mode === 'manual'" label="标定健康灯">
          <a-radio-group v-model:value="healthForm.health_status" button-style="solid">
            <a-radio-button value="green">🟢 正常</a-radio-button>
            <a-radio-button value="yellow">🟡 关注</a-radio-button>
            <a-radio-button value="red">🔴 风险</a-radio-button>
          </a-radio-group>
        </a-form-item>
        <a-form-item :label="healthForm.mode === 'manual' ? '覆写说明理由（必填）' : '备注说明（可选）'">
          <a-textarea v-model:value="healthForm.reason" :rows="3" placeholder="说明当前项目态势或人工调整原因" />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style scoped>
.overview-wrap {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding-bottom: 16px;
}
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 12px;
}
@media (max-width: 1320px) {
  .kpi-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
@media (max-width: 900px) {
  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
.kpi-card {
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 10px;
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.kpi-card.clickable {
  cursor: pointer;
  transition: border-color 0.15s;
}
.kpi-card.clickable:hover {
  border-color: #1677ff;
}
.kpi-label {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
}
.kpi-label strong {
  color: rgba(255, 255, 255, 0.92);
}
.kpi-val-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.sys-sub {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.5);
}
.kpi-big {
  font-size: 26px;
  font-weight: 700;
  color: rgba(255, 255, 255, 0.92);
  display: flex;
  align-items: center;
  gap: 8px;
}
.kpi-unit {
  font-size: 12px;
  font-weight: 400;
  color: rgba(255, 255, 255, 0.55);
}
.kpi-sub {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
}
.reason-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.click-chip {
  cursor: pointer;
  margin: 0;
}
.multi-progress {
  height: 10px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.1);
  overflow: hidden;
  display: flex;
}
.mp-seg {
  height: 100%;
  transition: width 0.3s;
}
.mp-done {
  background: #10b981;
}
.mp-active {
  background: #3b82f6;
}
.mp-delayed {
  background: #ef4444;
}
.overview-columns {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(300px, 1fr);
  gap: 14px;
  align-items: start;
}
@media (max-width: 1000px) {
  .overview-columns {
    grid-template-columns: 1fr;
  }
}
.col-main,
.col-side {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.panel-card {
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 10px;
  padding: 16px;
  display: flex;
  flex-direction: column;
}
.ai-brief-card {
  border-color: rgba(59, 130, 246, 0.4);
  background: linear-gradient(180deg, rgba(22, 119, 255, 0.1) 0%, #1f1f1f 42%);
}
.pc-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 12px;
}
.pc-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
  font-size: 14px;
  color: rgba(255, 255, 255, 0.92);
}
.brief-md {
  font-size: 13px;
  line-height: 1.65;
  color: rgba(255, 255, 255, 0.85);
}
.brief-md :deep(h3),
.brief-md :deep(h4) {
  font-size: 13px;
  font-weight: 600;
  margin: 10px 0 4px;
  color: rgba(255, 255, 255, 0.95);
}
.brief-md :deep(ul),
.brief-md :deep(ol) {
  padding-left: 18px;
  margin: 4px 0;
}
.brief-md :deep(p) {
  margin: 4px 0;
}
.brief-md :deep(code) {
  background: rgba(255, 255, 255, 0.08);
  padding: 1px 5px;
  border-radius: 4px;
}
.empty-box {
  padding: 20px;
  text-align: center;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.45);
  background: rgba(255, 255, 255, 0.03);
  border-radius: 8px;
}
.pulse-timeline {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.pulse-item {
  border: 1px solid #303030;
  border-radius: 8px;
  padding: 12px 14px;
  background: #262626;
}
.pi-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;
}
.pi-left {
  display: flex;
  align-items: center;
  gap: 6px;
}
.pi-title {
  font-size: 14px;
  color: rgba(255, 255, 255, 0.92);
}
.pi-right {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
}
.snapshot-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  padding: 6px 10px;
  background: rgba(255, 255, 255, 0.04);
  border-radius: 6px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.65);
  margin-bottom: 8px;
}
.snapshot-strip b {
  color: rgba(255, 255, 255, 0.92);
}
.pi-body {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.82);
  line-height: 1.6;
}
.pi-foot {
  margin-top: 8px;
  padding-top: 6px;
  border-top: 1px solid #303030;
}
.blocker-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.blocker-item {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid rgba(239, 68, 68, 0.35);
  background: rgba(239, 68, 68, 0.12);
  cursor: pointer;
  transition: transform 0.15s;
}
.blocker-item.sev-medium {
  border-color: rgba(245, 158, 11, 0.35);
  background: rgba(245, 158, 11, 0.12);
}
.blocker-item:hover {
  transform: translateX(2px);
}
.bi-title {
  font-size: 13px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.92);
}
.bi-meta {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
  margin-top: 3px;
}
.todo-sec {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.ts-label {
  font-size: 12px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.72);
}
.todo-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 6px 8px;
  background: rgba(255, 255, 255, 0.04);
  border-radius: 6px;
  cursor: pointer;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.85);
}
.todo-row:hover {
  background: rgba(22, 119, 255, 0.15);
}
.tr-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
}
.tr-date {
  color: rgba(255, 255, 255, 0.5);
  margin-left: 8px;
  flex-shrink: 0;
}
</style>
