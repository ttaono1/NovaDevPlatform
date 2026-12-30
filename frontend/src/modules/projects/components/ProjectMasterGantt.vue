<script setup lang="ts">
/**
 * 高颜值三轨树形项目甘特图 + 飞书式 DAG 节点流双视图（ProjectMasterGantt）
 *
 * 设计亮点：
 * - 左树固定 + 右时间轴同步滚动 + 表头吸顶（零新增第三方甘特库，风格与 Ant Design 深度统一）
 * - 三轨分组（项目里程碑 × 开发计划[Phase B] × 只读测试计划/轮次）与按版本分组一键切换
 * - 视觉语义：科技蓝进度条 / 翡翠绿完成 / 琥珀黄临期 / 珊瑚红逾期斜纹 / 底部基线虚线 / 今日红线 / 碰撞挤压警示带
 * - 防误触：单击打开右侧分屏抽屉（节点详情/Checklist/催办/评论）；仅管理员悬停手柄拖拽调期（超基线强制原因）
 * - 测试计划轨严格只读展示，点击直达测试管理页并携带 ?from_project 返回面包屑
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import { useUserStore } from '@/stores/user'
import {
  AimOutlined,
  ArrowDownOutlined,
  ArrowUpOutlined,
  BellOutlined,
  CaretDownOutlined,
  CaretRightOutlined,
  ClockCircleOutlined,
  EditOutlined,
  FullscreenExitOutlined,
  FullscreenOutlined,
  HolderOutlined,
  LockOutlined,
  PlusOutlined,
  RocketOutlined,
  WarningOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import {
  projectWorkspaceApi,
  type MasterPlanResponse,
  type MilestoneNode,
  type ProjectTemplateItem,
} from '@/modules/projects/api/projectApi'
import { requirementApi, taskApi, type WIRequirementItem, type WITaskItem } from '@/modules/work-items/api/reqTaskApi'
import { tmPlanApi, tmSuiteApi } from '@/api/testManagementApi'
import { isModuleEnabled } from '@/core/moduleRegistry'
import ProjectCommentList from './ProjectCommentList.vue'
import ProjectSprintsTab from './ProjectSprintsTab.vue'
import PortfolioViewsPanel from './PortfolioViewsPanel.vue'

const props = defineProps<{
  projectId: string
  project: any
  canManage: boolean
  canCollaborate?: boolean
  isFrozen?: boolean
  currentUserId?: string
  onlyMine?: boolean
  roleView?: 'overview' | 'dev' | 'qa' | 'exec'
  users: Array<{ id: string; username: string; full_name?: string | null }>
}>()

const emit = defineEmits<{
  (e: 'changed'): void
  (e: 'toggle-fullscreen', val: boolean): void
  (e: 'navigate-tab', tab: string, query?: Record<string, string>): void
  (e: 'open-work-item', type: 'requirement' | 'task' | 'defect', id: string): void
}>()

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

const loading = ref(false)
const plan = ref<MasterPlanResponse | null>(null)
const templates = ref<ProjectTemplateItem[]>([])
const ganttInitContainers = ref(true)
const sprintsTabRef = ref<any>(null)
const workloadRef = ref<any>(null)

function resolveViewFromQuery(q?: unknown): 'gantt' | 'dag' | 'sprints' | 'workload' | null {
  const v = q ? String(q) : ''
  if (v === 'flow' || v === 'dag') return 'dag'
  if (v === 'gantt' || v === 'sprints' || v === 'workload') return v
  return null
}

const viewMode = ref<'gantt' | 'dag' | 'sprints' | 'workload'>(
  resolveViewFromQuery(route.query.view) ||
    (route.query.sprint ? 'sprints' : props.project?.management_mode === 'milestone' ? 'dag' : 'gantt')
)
const focusSprintId = ref<string | null>(route.query.sprint ? String(route.query.sprint) : null)
function openSprintBoard(sprintId: string) {
  focusSprintId.value = sprintId
  viewMode.value = 'sprints'
  router.replace({ query: { ...route.query, view: 'sprints', sprint: sprintId } })
}
const groupBy = ref<'track' | 'version'>('track')
const zoom = ref<'day' | 'week' | 'month' | 'quarter'>('day')
const riskOnly = ref(false)
const isFullscreen = ref(false)
const hoveredNodeId = ref<string | null>(null)
const expandedIds = ref<Set<string>>(new Set(['track_project', 'track_dev', 'track_testing', 'ver_none']))
const glBodyRef = ref<HTMLDivElement | null>(null)
const timelineWrapRef = ref<HTMLDivElement | null>(null)
let syncingScroll = false

function onLeftScroll() {
  if (syncingScroll || !glBodyRef.value || !timelineWrapRef.value) return
  syncingScroll = true
  timelineWrapRef.value.scrollTop = glBodyRef.value.scrollTop
  requestAnimationFrame(() => { syncingScroll = false })
}
function onRightScroll() {
  if (syncingScroll || !glBodyRef.value || !timelineWrapRef.value) return
  syncingScroll = true
  glBodyRef.value.scrollTop = timelineWrapRef.value.scrollTop
  requestAnimationFrame(() => { syncingScroll = false })
}

const sprintSwitchLabel = computed(() => {
  const devNodes = plan.value?.tracks?.dev || []
  const sprintNodes = devNodes.filter((d: any) => d.node_type === 'sprint')
  const activeSp = sprintNodes.find((d: any) => d.status === 'active')
  if (activeSp) return `开发迭代 (${activeSp.name} 进行中)`
  if (sprintNodes.length > 0) return `开发迭代 (${sprintNodes.length})`
  return '开发迭代'
})

const viewModeOptions = computed(() => [
  { label: '甘特图', value: 'gantt' },
  { label: '阶段流程图', value: 'dag' },
  { label: sprintSwitchLabel.value, value: 'sprints' },
  { label: '人员负载', value: 'workload' },
])

watch(
  () => route.query.view,
  (qView) => {
    const mapped = resolveViewFromQuery(qView)
    if (mapped && mapped !== viewMode.value) {
      viewMode.value = mapped
    }
  }
)

watch(
  () => route.query.sprint,
  (qSp) => {
    if (qSp) {
      focusSprintId.value = String(qSp)
      if (viewMode.value !== 'sprints') viewMode.value = 'sprints'
    }
  }
)

watch(
  () => props.project?.management_mode,
  (m, oldM) => {
    if (!oldM && !route.query.view && m === 'milestone') {
      viewMode.value = 'dag'
    }
  }
)

function onViewModeChange(val: any) {
  const next = val as 'gantt' | 'dag' | 'sprints' | 'workload'
  viewMode.value = next
  const qVal = next === 'dag' ? 'flow' : next
  if (route.query.view !== qVal) {
    router.replace({ query: { ...route.query, view: qVal } })
  }
}

// 节点新建/编辑/详情抽屉
const drawerOpen = ref(false)
const activeMilestone = ref<MilestoneNode | null>(null)
const editingMs = ref(false)
const savingMsEdit = ref(false)
const editMsForm = ref<any>({
  name: '',
  stage_type: 'custom',
  parallel_group: '',
  owner_id: undefined,
  version_id: undefined,
  planned_start: '',
  planned_end: '',
  planned_hours: undefined as number | undefined,
  description: '',
  schedule_change_reason: '',
})
const createModalOpen = ref(false)
const savingMilestone = ref(false)
const newMsForm = ref<any>({
  name: '',
  description: '',
  stage_type: 'custom',
  parallel_group: '',
  platform_tags: ['all'],
  depends_on_ids: [],
  version_id: undefined,
  owner_id: undefined,
  planned_start: dayjs().format('YYYY-MM-DD'),
  planned_end: dayjs().add(5, 'day').format('YYYY-MM-DD'),
  planned_hours: undefined as number | undefined,
  insert_pos: 'end' as string,
  checklist_text: '',
})
const newChecklistTitle = ref('')

// 左树里程碑拖拽调序状态
const draggingMsId = ref<string | null>(null)
const dragOverMsId = ref<string | null>(null)

// 飞书节点流（DAG）拖拽并行 / 拆串行 / 整列调序状态
interface DagColumnItem {
  key: string
  title: string
  parallelGroup: string | null
  items: MilestoneNode[]
}
const dagDragCard = ref<MilestoneNode | null>(null)
const dagDragSourceColKey = ref<string | null>(null)
const dagDragWholeCol = ref<DagColumnItem | null>(null)
const dagOverColKey = ref<string | null>(null)
const dagOverSlotIdx = ref<number | null>(null)

// 里程碑抽屉内关联需求与任务快挂状态
const msLinkedReqs = ref<WIRequirementItem[]>([])
const msLinkedTasks = ref<WITaskItem[]>([])
const allProjReqs = ref<WIRequirementItem[]>([])
const allProjTasks = ref<WITaskItem[]>([])
const bindWiIds = ref<string[]>([])
const bindingWi = ref(false)

// 测试阶段节点延迟实例化弹窗
const instantiateModalOpen = ref(false)
const instantiatingTest = ref(false)
const projectReqsForInst = ref<WIRequirementItem[]>([])
const existingPlansForInst = ref<any[]>([])
const instantiateForm = ref<{
  mode: 'auto' | 'new_plan' | 'bind_existing'
  plan_id?: string
  suite_id?: string
  name: string
  suite_kind: string
  platforms: string[]
  requirement_ids: string[]
  estimated_hours?: number
  owner_id?: string
}>({
  mode: 'auto',
  plan_id: undefined,
  suite_id: undefined,
  name: '',
  suite_kind: 'full',
  platforms: ['web'],
  requirement_ids: [],
  estimated_hours: undefined,
  owner_id: undefined,
})

// 超基线调期原因弹窗
const reasonModalOpen = ref(false)
const pendingScheduleEdit = ref<{
  milestone: MilestoneNode
  planned_start: string
  planned_end: string
  reason: string
} | null>(null)

// 拖拽防误触状态（支持里程碑甘特条左右调排期 + 上下拖排节点位置，以及研发/测试轨横向调期）
const dragState = ref<{
  milestone: MilestoneNode | null
  row: FlatGanttRow
  mode: 'move' | 'resize-start' | 'resize-end'
  axis: 'h' | 'v' | null
  startX: number
  startY: number
  movedPx: number
  offsetY: number
  origRowIdx: number
  targetMsId: string | null
  origStart: string
  origEnd: string
  deltaDays: number
} | null>(null)
let suppressNextBarClick = false

const DAY_WIDTH = computed(() =>
  zoom.value === 'day' ? 34 : zoom.value === 'week' ? 18 : zoom.value === 'month' ? 9 : 4
)
const ROW_HEIGHT = 42

let initializedVersionGroups = false
async function loadData() {
  if (!props.projectId) return
  loading.value = true
  try {
    plan.value = await projectWorkspaceApi.getMasterPlan(props.projectId)
    // 默认展开第一级测试计划组与里程碑组，避免刚打开 200 行密密麻麻
    expandedIds.value.add('track_project')
    expandedIds.value.add('track_testing')
    if (plan.value.tracks.dev?.length) {
      expandedIds.value.add('track_dev')
    }
    applyRoleViewExpansion(props.roleView)
    if (!initializedVersionGroups) {
      for (const v of plan.value.versions || []) expandedIds.value.add(`ver_${v.id}`)
      expandedIds.value.add('ver_none')
      initializedVersionGroups = true
    }
    if (!plan.value.tracks.project.length && !templates.value.length) {
      templates.value = await projectWorkspaceApi.listTemplates().catch(() => [])
    }
    // 同步当前打开的抽屉数据
    if (activeMilestone.value) {
      const updated = plan.value.tracks.project.find((m) => m.id === activeMilestone.value?.id)
      if (updated) activeMilestone.value = updated
    }
    // 支持从健康原因标签 / 我的待办 ?milestone=xxx 自动打开抽屉
    const qMs = route.query.milestone ? String(route.query.milestone) : ''
    if (qMs) {
      const hit = (plan.value.tracks.project || []).find((m) => m.id === qMs)
      if (hit) {
        activeMilestone.value = hit
        editingMs.value = false
        drawerOpen.value = true
      }
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载综合计划失败')
  } finally {
    loading.value = false
  }
}

watch(
  () => route.query.milestone,
  (qMs) => {
    if (!qMs || !plan.value) return
    const hit = (plan.value.tracks.project || []).find((m) => m.id === String(qMs))
    if (hit) {
      activeMilestone.value = hit
      editingMs.value = false
      drawerOpen.value = true
    }
  }
)

watch(() => props.projectId, () => {
  initializedVersionGroups = false
  loadData()
})

function applyRoleViewExpansion(rv?: string) {
  if (!plan.value || !rv) return
  if (rv === 'dev') {
    expandedIds.value.add('track_dev')
    for (const d of plan.value.tracks.dev || []) expandedIds.value.add(d.id)
  } else if (rv === 'qa') {
    expandedIds.value.add('track_testing')
    expandedIds.value.add('track_project')
    for (const tp of plan.value.tracks.testing || []) expandedIds.value.add(tp.id)
  } else if (rv === 'exec') {
    expandedIds.value.add('track_project')
  }
}

watch(
  () => props.roleView,
  (rv) => applyRoleViewExpansion(rv)
)

async function loadMilestoneWorkItems(msId: string) {
  if (!isModuleEnabled('work_items') || !props.projectId) return
  try {
    const [rRes, tRes] = await Promise.all([
      requirementApi.list({ project_id: props.projectId, limit: 200 }),
      taskApi.list({ project_id: props.projectId, limit: 250 }),
    ])
    allProjReqs.value = rRes.items || []
    allProjTasks.value = tRes.items || []
    msLinkedReqs.value = allProjReqs.value.filter((r) => r.milestone_id === msId)
    msLinkedTasks.value = allProjTasks.value.filter((t) => t.milestone_id === msId)
  } catch {
    /* ignore */
  }
}

watch(
  () => [drawerOpen.value, activeMilestone.value?.id] as const,
  ([open, msId]) => {
    if (open && msId) {
      bindWiIds.value = []
      loadMilestoneWorkItems(String(msId))
    }
  }
)

async function handleBindWorkItemsToMilestone() {
  if (!activeMilestone.value || !bindWiIds.value.length) return
  bindingWi.value = true
  try {
    const msId = activeMilestone.value.id
    const reqIds = bindWiIds.value.filter((k) => k.startsWith('req:')).map((k) => k.slice(4))
    const taskIds = bindWiIds.value.filter((k) => k.startsWith('task:')).map((k) => k.slice(5))
    const jobs: Promise<any>[] = []
    if (reqIds.length) jobs.push(requirementApi.batchUpdate({ ids: reqIds, milestone_id: msId }))
    if (taskIds.length) jobs.push(taskApi.batchUpdate({ ids: taskIds, milestone_id: msId }))
    await Promise.all(jobs)
    bindWiIds.value = []
    message.success('已挂接工作项至当前里程碑节点')
    await Promise.all([loadMilestoneWorkItems(msId), loadData()])
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '挂接失败')
  } finally {
    bindingWi.value = false
  }
}

async function handleUnbindWorkItemFromMilestone(kind: 'req' | 'task', id: string) {
  if (!activeMilestone.value) return
  try {
    if (kind === 'req') await requirementApi.update(id, { milestone_id: null })
    else await taskApi.update(id, { milestone_id: null })
    await Promise.all([loadMilestoneWorkItems(activeMilestone.value.id), loadData()])
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '解绑失败')
  }
}

// 左树里程碑拖拽调序 & 抽屉上移/下移/在此后插入
function onMsDragStart(e: DragEvent, msId: string) {
  if (!props.canManage) return
  draggingMsId.value = msId
  if (e.dataTransfer) {
    e.dataTransfer.effectAllowed = 'move'
    e.dataTransfer.setData('text/plain', msId)
  }
}
function onMsDragOver(msId: string) {
  if (!draggingMsId.value || draggingMsId.value === msId) return
  dragOverMsId.value = msId
}
function onMsDragLeave(msId: string) {
  if (dragOverMsId.value === msId) dragOverMsId.value = null
}
function onMsDragEnd() {
  draggingMsId.value = null
  dragOverMsId.value = null
}
async function onMsDrop(targetMsId: string) {
  const srcId = draggingMsId.value
  onMsDragEnd()
  if (!srcId || srcId === targetMsId || !plan.value) return
  const list = [...(plan.value.tracks.project || [])]
  const fromIdx = list.findIndex((m) => m.id === srcId)
  const toIdx = list.findIndex((m) => m.id === targetMsId)
  if (fromIdx < 0 || toIdx < 0) return
  const [moved] = list.splice(fromIdx, 1)
  list.splice(toIdx, 0, moved)
  plan.value.tracks.project = list
  try {
    await projectWorkspaceApi.reorderMilestones(
      props.projectId,
      list.map((m) => m.id)
    )
    message.success('节点顺序已更新')
    await loadData()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '调整顺序失败')
    await loadData()
  }
}

async function moveMilestoneStep(ms: MilestoneNode, delta: -1 | 1) {
  if (!plan.value || !props.canManage) return
  const list = [...(plan.value.tracks.project || [])]
  const idx = list.findIndex((m) => m.id === ms.id)
  const targetIdx = idx + delta
  if (idx < 0 || targetIdx < 0 || targetIdx >= list.length) return
  const [moved] = list.splice(idx, 1)
  list.splice(targetIdx, 0, moved)
  plan.value.tracks.project = list
  try {
    await projectWorkspaceApi.reorderMilestones(
      props.projectId,
      list.map((m) => m.id)
    )
    message.success('节点顺序已调整')
    await loadData()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '调整顺序失败')
    await loadData()
  }
}

function openCreateMilestoneModal(afterMs?: MilestoneNode | null) {
  if (afterMs) {
    newMsForm.value.insert_pos = afterMs.id
    newMsForm.value.version_id = afterMs.version_id || undefined
    if (afterMs.planned_end) {
      newMsForm.value.planned_start = dayjs(afterMs.planned_end).add(1, 'day').format('YYYY-MM-DD')
      newMsForm.value.planned_end = dayjs(afterMs.planned_end).add(4, 'day').format('YYYY-MM-DD')
    }
    newMsForm.value.depends_on_ids = [afterMs.id]
  } else {
    newMsForm.value.insert_pos = 'end'
    newMsForm.value.depends_on_ids = []
  }
  createModalOpen.value = true
}
let activeDragCleanup: (() => void) | null = null

function onGanttKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && isFullscreen.value) {
    isFullscreen.value = false
    emit('toggle-fullscreen', false)
  }
}

onMounted(async () => {
  window.addEventListener('keydown', onGanttKeydown)
  await loadData()
  nextTick(scrollToToday)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onGanttKeydown)
  if (activeDragCleanup) {
    activeDragCleanup()
    activeDragCleanup = null
  }
})

// 时间轴日期数组
const timelineDays = computed(() => {
  if (!plan.value) return []
  const start = dayjs(plan.value.range_start)
  const end = dayjs(plan.value.range_end)
  const diff = Math.min(Math.max(end.diff(start, 'day') + 1, 21), 240)
  const arr: Array<{ iso: string; dayNum: number; monthLabel: string; isWeekend: boolean; isToday: boolean; isMonday: boolean }> = []
  for (let i = 0; i < diff; i++) {
    const d = start.add(i, 'day')
    const iso = d.format('YYYY-MM-DD')
    arr.push({
      iso,
      dayNum: d.date(),
      monthLabel: d.format('YYYY年M月'),
      isWeekend: d.day() === 0 || d.day() === 6,
      isToday: iso === plan.value.today,
      isMonday: d.day() === 1,
    })
  }
  return arr
})

const monthSpans = computed(() => {
  const out: Array<{ label: string; count: number }> = []
  for (const d of timelineDays.value) {
    const last = out[out.length - 1]
    if (last && last.label === d.monthLabel) last.count++
    else out.push({ label: d.monthLabel, count: 1 })
  }
  return out
})

const totalTimelineWidth = computed(() => timelineDays.value.length * DAY_WIDTH.value)

const todayOffsetPx = computed(() => {
  if (!plan.value) return -1
  const idx = timelineDays.value.findIndex((d) => d.iso === plan.value?.today)
  return idx >= 0 ? idx * DAY_WIDTH.value + DAY_WIDTH.value / 2 : -1
})

function dateToX(iso?: string | null): number | null {
  if (!iso || !plan.value) return null
  const diff = dayjs(iso).diff(dayjs(plan.value.range_start), 'day')
  return diff * DAY_WIDTH.value
}

function getBarGeometry(row: any) {
  let ps = row.planned_start || row.planned_end
  let pe = row.planned_end || row.planned_start
  if (dragState.value && dragState.value.row.id === row.id && dragState.value.axis !== 'v') {
    const dd = dragState.value.deltaDays
    if (dragState.value.mode === 'move') {
      ps = dayjs(dragState.value.origStart).add(dd, 'day').format('YYYY-MM-DD')
      pe = dayjs(dragState.value.origEnd).add(dd, 'day').format('YYYY-MM-DD')
    } else if (dragState.value.mode === 'resize-start') {
      const cand = dayjs(dragState.value.origStart).add(dd, 'day')
      ps = (cand.isAfter(dayjs(dragState.value.origEnd)) ? dayjs(dragState.value.origEnd) : cand).format('YYYY-MM-DD')
      pe = dragState.value.origEnd
    } else {
      const cand = dayjs(dragState.value.origEnd).add(dd, 'day')
      ps = dragState.value.origStart
      pe = (cand.isBefore(dayjs(dragState.value.origStart)) ? dayjs(dragState.value.origStart) : cand).format('YYYY-MM-DD')
    }
  }
  if (!ps || !pe) return null
  const x1 = dateToX(ps)
  const x2 = dateToX(pe)
  if (x1 === null || x2 === null) return null
  const width = Math.max(DAY_WIDTH.value, x2 - x1 + DAY_WIDTH.value)

  // 基线虚线位置
  let baselineWidth: number | null = null
  if (row.baseline_end) {
    const bx = dateToX(row.baseline_end)
    if (bx !== null) {
      baselineWidth = Math.max(DAY_WIDTH.value, bx - x1 + DAY_WIDTH.value)
    }
  }

  // 逾期斜纹延伸（未完成且今日 > planned_end）
  let overdueWidth = 0
  const closedStatuses = ['completed', 'closed', 'accepted', 'done', 'cancelled', 'released', 'rejected', 'published']
  if (plan.value && !closedStatuses.includes(String(row.status || '').toLowerCase())) {
    const todayD = dayjs(plan.value.today)
    const endD = dayjs(pe)
    if (todayD.isAfter(endD)) {
      overdueWidth = todayD.diff(endD, 'day') * DAY_WIDTH.value
    }
  }

  return { left: x1, width, baselineWidth, overdueWidth, startIso: ps, endIso: pe }
}

// 过滤匹配逻辑（顶部“只看我的”与工具栏“仅看延期/风险”正交可叠加；树节点任一子孙命中则保留父容器）
function matchesFilter(node: any): boolean {
  if (props.onlyMine && props.currentUserId && node.owner_id !== props.currentUserId) {
    return false
  }
  if (riskOnly.value) {
    const isDelayedOrBlocked =
      Number(node.delay_days || 0) > 0 ||
      node.status === 'delayed' ||
      Boolean(node.is_blocked) ||
      Number(node.blocked || 0) > 0 ||
      Number(node.failed || 0) > 0
    return isDelayedOrBlocked
  }
  return true
}

function matchesTreeNode(node: any): boolean {
  if (matchesFilter(node)) return true
  const kids = Array.isArray(node?.children) ? node.children : []
  return kids.some((k: any) => matchesTreeNode(k))
}

// 展平树形行用于同步渲染
interface FlatGanttRow {
  id: string
  level: 0 | 1 | 2
  kind: 'group' | 'milestone' | 'test_plan' | 'test_round' | 'self_test' | 'dev_item'
  label: string
  subLabel?: string
  status?: string
  progress_pct?: number
  owner_name?: string | null
  owner_id?: string | null
  planned_start?: string | null
  planned_end?: string | null
  baseline_end?: string | null
  actual_start?: string | null
  actual_end?: string | null
  delay_days?: number
  stay_days?: number
  pass_rate?: number
  platform_tags?: string[]
  editable?: boolean
  hasChildren?: boolean
  link_url?: string
  raw?: any
}

const flatRows = computed<FlatGanttRow[]>(() => {
  if (!plan.value) return []
  const rows: FlatGanttRow[] = []
  const canDragMs = props.canManage && !props.isFrozen
  const canDragCollab = (props.canManage || props.canCollaborate !== false) && !props.isFrozen
  const canDragTestPlan =
    !props.isFrozen &&
    (props.canManage || userStore.hasPermission('case:plan:edit') || userStore.hasPermission('case:suite:edit'))
  const canDragTestSuite = !props.isFrozen && (props.canManage || userStore.hasPermission('case:suite:edit'))

  if (groupBy.value === 'track') {
    // 轨 1：项目计划 · 关键里程碑
    const msList = (plan.value.tracks.project || []).filter(matchesFilter)
    rows.push({
      id: 'track_project',
      level: 0,
      kind: 'group',
      label: `项目计划 · 关键里程碑（${msList.length}）`,
      hasChildren: msList.length > 0,
      planned_start: plan.value.project.planned_start,
      planned_end: plan.value.project.planned_end,
      baseline_end: plan.value.project.baseline_end,
      progress_pct: plan.value.project.progress_pct,
      status: plan.value.project.status,
    })
    if (expandedIds.value.has('track_project')) {
      for (const m of msList) {
        rows.push({
          id: m.id,
          level: 1,
          kind: 'milestone',
          label: m.name,
          subLabel: m.parallel_group || stageLabel(m.stage_type),
          status: m.status,
          progress_pct: m.progress_pct,
          owner_name: m.owner_name,
          owner_id: m.owner_id,
          planned_start: m.planned_start,
          planned_end: m.planned_end,
          baseline_end: m.baseline_end,
          actual_start: m.actual_start,
          actual_end: m.actual_end,
          delay_days: m.delay_days,
          stay_days: m.stay_days,
          platform_tags: m.platform_tags,
          editable: canDragMs,
          raw: m,
        })
      }
    }

    // 轨 2：开发计划（支持协作拖拽调整迭代/需求/任务排期）
    const devList = (plan.value.tracks.dev || []).filter(matchesTreeNode)
    if (devList.length) {
      rows.push({
        id: 'track_dev',
        level: 0,
        kind: 'group',
        label: `开发计划 · 迭代与需求任务（${devList.length}）`,
        hasChildren: true,
      })
      if (expandedIds.value.has('track_dev')) {
        for (const d of devList) {
          const children = (d.children || []).filter(matchesTreeNode)
          rows.push({
            id: d.id,
            level: 1,
            kind: 'dev_item',
            label: d.name,
            subLabel: d.code,
            status: d.status,
            progress_pct: d.progress_pct,
            owner_name: d.owner_name,
            owner_id: d.owner_id,
            planned_start: d.planned_start,
            planned_end: d.planned_end,
            hasChildren: children.length > 0,
            editable: canDragMs && d.node_type === 'sprint' && d.status !== 'completed',
            raw: d,
          })
          if (expandedIds.value.has(d.id)) {
            for (const c of children) {
              const subTasks = (c.children || []).filter(matchesFilter)
              rows.push({
                id: c.id,
                level: 2,
                kind: 'dev_item',
                label: c.name,
                subLabel: c.code,
                status: c.status,
                progress_pct: c.progress_pct,
                owner_name: c.owner_name,
                owner_id: c.owner_id,
                planned_start: c.planned_start,
                planned_end: c.planned_end,
                hasChildren: subTasks.length > 0,
                editable: canDragCollab,
                link_url: c.link_url,
                raw: c,
              })
              if (expandedIds.value.has(c.id)) {
                for (const tk of subTasks) {
                  rows.push({
                    id: tk.id,
                    level: 2,
                    kind: 'dev_item',
                    label: `↳ ${tk.name}`,
                    subLabel: tk.code,
                    status: tk.status,
                    progress_pct: tk.progress_pct,
                    owner_name: tk.owner_name,
                    owner_id: tk.owner_id,
                    planned_start: tk.planned_start,
                    planned_end: tk.planned_end,
                    editable: canDragCollab,
                    link_url: tk.link_url,
                    raw: tk,
                  })
                }
              }
            }
          }
        }
      }
    }

    // 轨 3：测试计划（支持在甘特图直接拖拽调整未结轮测试计划/轮次排期）
    const testPlans = (plan.value.tracks.testing || []).filter(matchesTreeNode)
    rows.push({
      id: 'track_testing',
      level: 0,
      kind: 'group',
      label: `测试计划 · 提测与多端轮次（${testPlans.length}）`,
      hasChildren: testPlans.length > 0,
    })
    if (expandedIds.value.has('track_testing')) {
      for (const tp of testPlans) {
        const children = (tp.children || []).filter((ch: any) =>
          !props.onlyMine && !riskOnly.value ? true : matchesFilter(ch) || matchesFilter(tp)
        )
        rows.push({
          id: tp.id,
          level: 1,
          kind: 'test_plan',
          label: `${tp.code} ${tp.name}`,
          subLabel: `通过率 ${tp.pass_rate ?? 0}%`,
          status: tp.status,
          progress_pct: tp.progress_pct,
          owner_name: tp.owner_name,
          owner_id: tp.owner_id,
          planned_start: tp.planned_start,
          planned_end: tp.planned_end,
          actual_start: tp.actual_start,
          actual_end: tp.actual_end,
          delay_days: tp.delay_days,
          pass_rate: tp.pass_rate,
          hasChildren: children.length > 0,
          editable: canDragTestPlan && tp.status !== 'archived',
          link_url: tp.link_url,
          raw: tp,
        })
        if (expandedIds.value.has(tp.id)) {
          for (const ch of children) {
            rows.push({
              id: ch.id,
              level: 2,
              kind: ch.node_type === 'self_test' ? 'self_test' : 'test_round',
              label: ch.name,
              subLabel: ch.code,
              status: ch.status,
              progress_pct: ch.progress_pct,
              owner_name: ch.owner_name,
              owner_id: ch.owner_id,
              planned_start: ch.planned_start,
              planned_end: ch.planned_end,
              actual_start: ch.actual_start,
              actual_end: ch.actual_end,
              delay_days: ch.delay_days,
              pass_rate: ch.pass_rate,
              platform_tags: ch.platform_tags,
              editable: canDragTestSuite && ch.node_type !== 'self_test' && ch.status !== 'closed',
              link_url: ch.link_url,
              raw: ch,
            })
          }
        }
      }
    }
  } else {
    // 按版本分组（完整聚合：里程碑 + 开发需求及其子任务 + 测试计划及其轮次）
    const versions = plan.value.versions || []
    const allDevItems: any[] = []
    for (const d of plan.value.tracks.dev || []) {
      for (const c of d.children || []) {
        allDevItems.push(c)
      }
    }
    for (const v of versions) {
      const gid = `ver_${v.id}`
      const vMs = (plan.value.tracks.project || []).filter((m) => m.version_id === v.id && matchesFilter(m))
      const vDev = allDevItems.filter((c) => c.version_id === v.id && matchesTreeNode(c))
      const vTp = (plan.value.tracks.testing || []).filter((tp) => (tp.version_ids || []).includes(v.id) && matchesTreeNode(tp))
      rows.push({
        id: gid,
        level: 0,
        kind: 'group',
        label: `版本 ${v.version_number} (${v.version_name})`,
        subLabel: v.target_release_date ? `发版日 ${v.target_release_date}` : '',
        hasChildren: vMs.length + vDev.length + vTp.length > 0,
        planned_start: v.target_release_date,
        planned_end: v.target_release_date,
        status: v.status,
      })
      if (expandedIds.value.has(gid)) {
        for (const m of vMs) {
          rows.push({
            id: m.id,
            level: 1,
            kind: 'milestone',
            label: m.name,
            status: m.status,
            progress_pct: m.progress_pct,
            owner_name: m.owner_name,
            owner_id: m.owner_id,
            planned_start: m.planned_start,
            planned_end: m.planned_end,
            baseline_end: m.baseline_end,
            delay_days: m.delay_days,
            editable: canDragMs,
            raw: m,
          })
        }
        for (const c of vDev) {
          const subTasks = (c.children || []).filter(matchesFilter)
          const rowId = `vdev_${v.id}_${c.id}`
          rows.push({
            id: rowId,
            level: 1,
            kind: 'dev_item',
            label: `${c.code} ${c.name}`,
            status: c.status,
            progress_pct: c.progress_pct,
            owner_name: c.owner_name,
            owner_id: c.owner_id,
            planned_start: c.planned_start,
            planned_end: c.planned_end,
            hasChildren: subTasks.length > 0,
            editable: canDragCollab,
            link_url: c.link_url,
            raw: c,
          })
          if (expandedIds.value.has(rowId)) {
            for (const tk of subTasks) {
              rows.push({
                id: `vdev_tk_${v.id}_${tk.id}`,
                level: 2,
                kind: 'dev_item',
                label: `↳ ${tk.code} ${tk.name}`,
                status: tk.status,
                progress_pct: tk.progress_pct,
                owner_name: tk.owner_name,
                owner_id: tk.owner_id,
                planned_start: tk.planned_start,
                planned_end: tk.planned_end,
                editable: canDragCollab,
                link_url: tk.link_url,
                raw: tk,
              })
            }
          }
        }
        for (const tp of vTp) {
          const tpKids = (tp.children || []).filter((ch: any) =>
            !props.onlyMine && !riskOnly.value ? true : matchesFilter(ch) || matchesFilter(tp)
          )
          rows.push({
            id: tp.id,
            level: 1,
            kind: 'test_plan',
            label: `${tp.code} ${tp.name}`,
            status: tp.status,
            progress_pct: tp.progress_pct,
            owner_name: tp.owner_name,
            owner_id: tp.owner_id,
            planned_start: tp.planned_start,
            planned_end: tp.planned_end,
            delay_days: tp.delay_days,
            hasChildren: tpKids.length > 0,
            editable: canDragTestPlan && tp.status !== 'archived',
            link_url: tp.link_url,
            raw: tp,
          })
          if (expandedIds.value.has(tp.id)) {
            for (const ch of tpKids) {
              rows.push({
                id: `vtp_${v.id}_${ch.id}`,
                level: 2,
                kind: ch.node_type === 'self_test' ? 'self_test' : 'test_round',
                label: ch.name,
                subLabel: ch.code,
                status: ch.status,
                progress_pct: ch.progress_pct,
                owner_name: ch.owner_name,
                owner_id: ch.owner_id,
                planned_start: ch.planned_start,
                planned_end: ch.planned_end,
                delay_days: ch.delay_days,
                pass_rate: ch.pass_rate,
                editable: canDragTestSuite && ch.node_type !== 'self_test' && ch.status !== 'closed',
                link_url: ch.link_url,
                raw: ch,
              })
            }
          }
        }
      }
    }
    const unassigned = (plan.value.tracks.project || []).filter((m) => !m.version_id && matchesFilter(m))
    const unassignedDev = allDevItems.filter((c) => !c.version_id && matchesTreeNode(c))
    if (unassigned.length || unassignedDev.length) {
      rows.push({
        id: 'ver_none',
        level: 0,
        kind: 'group',
        label: `未归属版本节点与研发项（${unassigned.length + unassignedDev.length}）`,
        hasChildren: true,
      })
      if (expandedIds.value.has('ver_none')) {
        for (const m of unassigned) {
          rows.push({
            id: m.id,
            level: 1,
            kind: 'milestone',
            label: m.name,
            status: m.status,
            progress_pct: m.progress_pct,
            owner_name: m.owner_name,
            owner_id: m.owner_id,
            planned_start: m.planned_start,
            planned_end: m.planned_end,
            baseline_end: m.baseline_end,
            delay_days: m.delay_days,
            editable: canDragMs,
            raw: m,
          })
        }
        for (const c of unassignedDev) {
          const subTasks = (c.children || []).filter(matchesFilter)
          const rowId = `udev_${c.id}`
          rows.push({
            id: rowId,
            level: 1,
            kind: 'dev_item',
            label: `${c.code} ${c.name}`,
            status: c.status,
            progress_pct: c.progress_pct,
            owner_name: c.owner_name,
            owner_id: c.owner_id,
            planned_start: c.planned_start,
            planned_end: c.planned_end,
            hasChildren: subTasks.length > 0,
            editable: canDragCollab,
            link_url: c.link_url,
            raw: c,
          })
          if (expandedIds.value.has(rowId)) {
            for (const tk of subTasks) {
              rows.push({
                id: `udev_tk_${tk.id}`,
                level: 2,
                kind: 'dev_item',
                label: `↳ ${tk.code} ${tk.name}`,
                status: tk.status,
                progress_pct: tk.progress_pct,
                owner_name: tk.owner_name,
                owner_id: tk.owner_id,
                planned_start: tk.planned_start,
                planned_end: tk.planned_end,
                editable: canDragCollab,
                link_url: tk.link_url,
                raw: tk,
              })
            }
          }
        }
      }
    }
  }
  return rows
})

// 悬停焦点依赖链集合（高亮自身及上下游）
const focusedDepSet = computed<Set<string>>(() => {
  const s = new Set<string>()
  if (!hoveredNodeId.value || !plan.value) return s
  const targetId = hoveredNodeId.value
  s.add(targetId)
  const list = plan.value.tracks.project || []
  const byId = new Map(list.map((m) => [m.id, m]))
  // 上游
  const upStack = [targetId]
  while (upStack.length) {
    const cur = upStack.pop()!
    const m = byId.get(cur)
    for (const d of m?.depends_on_ids || []) {
      if (!s.has(d)) {
        s.add(d)
        upStack.push(d)
      }
    }
  }
  // 下游
  let changed = true
  while (changed) {
    changed = false
    for (const m of list) {
      if (!s.has(m.id) && (m.depends_on_ids || []).some((d) => s.has(d))) {
        s.add(m.id)
        changed = true
      }
    }
  }
  return s
})

// SVG 依赖连线计算
const depLines = computed(() => {
  if (!plan.value) return []
  const rowIndex = new Map<string, number>()
  const rowGeo = new Map<string, ReturnType<typeof getBarGeometry>>()
  flatRows.value.forEach((r, idx) => {
    rowIndex.set(r.id, idx)
    rowGeo.set(r.id, getBarGeometry(r))
  })
  const lines: Array<{ id: string; path: string; highlighted: boolean }> = []
  for (const r of flatRows.value) {
    if (r.kind !== 'milestone' || !r.raw?.depends_on_ids?.length) continue
    const toIdx = rowIndex.get(r.id)
    const toG = rowGeo.get(r.id)
    if (toIdx === undefined || !toG) continue
    for (const depId of r.raw.depends_on_ids) {
      const fromIdx = rowIndex.get(depId)
      const fromG = rowGeo.get(depId)
      if (fromIdx === undefined || !fromG) continue
      const x1 = fromG.left + fromG.width
      const y1 = fromIdx * ROW_HEIGHT + ROW_HEIGHT / 2
      const x2 = toG.left
      const y2 = toIdx * ROW_HEIGHT + ROW_HEIGHT / 2
      const mx = x1 + Math.max(14, (x2 - x1) / 2)
      const path = `M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}`
      const highlighted = hoveredNodeId.value !== null && focusedDepSet.value.has(r.id) && focusedDepSet.value.has(depId)
      lines.push({ id: `${depId}_${r.id}`, path, highlighted })
    }
  }
  return lines
})

// 飞书式 DAG 分列泳道（支持多拖拽合并并行、拖入列间拆为独立串行阶段、列头左右拖拽调阶段顺序）
const dagColumns = computed<DagColumnItem[]>(() => {
  const list = (plan.value?.tracks.project || []).filter(matchesFilter)
  const cols: DagColumnItem[] = []
  const used = new Set<string>()
  for (const m of list) {
    if (used.has(m.id)) continue
    if (m.parallel_group) {
      const groupItems = list.filter((x) => x.parallel_group === m.parallel_group)
      groupItems.forEach((x) => used.add(x.id))
      cols.push({
        key: `pg_${m.parallel_group}`,
        title: m.parallel_group,
        parallelGroup: m.parallel_group,
        items: groupItems,
      })
    } else {
      used.add(m.id)
      cols.push({
        key: `ms_${m.id}`,
        title: stageLabel(m.stage_type),
        parallelGroup: null,
        items: [m],
      })
    }
  }
  return cols
})

function onDagCardDragStart(e: DragEvent, m: MilestoneNode, col: DagColumnItem) {
  if (!props.canManage || props.isFrozen) return
  e.stopPropagation()
  dagDragWholeCol.value = null
  dagDragCard.value = m
  dagDragSourceColKey.value = col.key
  if (e.dataTransfer) {
    e.dataTransfer.effectAllowed = 'move'
    e.dataTransfer.setData('text/plain', m.id)
  }
}

function onDagColDragStart(e: DragEvent, col: DagColumnItem) {
  if (!props.canManage || props.isFrozen) return
  dagDragCard.value = null
  dagDragSourceColKey.value = col.key
  dagDragWholeCol.value = col
  if (e.dataTransfer) {
    e.dataTransfer.effectAllowed = 'move'
    e.dataTransfer.setData('text/plain', col.key)
  }
}

function clearDagDragState() {
  dagDragCard.value = null
  dagDragSourceColKey.value = null
  dagDragWholeCol.value = null
  dagOverColKey.value = null
  dagOverSlotIdx.value = null
}

async function onDagDropIntoCol(targetCol: DagColumnItem) {
  if (!plan.value || !props.canManage) {
    clearDagDragState()
    return
  }
  const wholeCol = dagDragWholeCol.value
  const card = dagDragCard.value
  const srcKey = dagDragSourceColKey.value
  clearDagDragState()

  // 1) 整列拖拽换位：保持列内并行结构不变，整体移动阶段顺序
  if (wholeCol && wholeCol.key !== targetCol.key) {
    const cols = [...dagColumns.value]
    const fIdx = cols.findIndex((c) => c.key === wholeCol.key)
    const tIdx = cols.findIndex((c) => c.key === targetCol.key)
    if (fIdx < 0 || tIdx < 0) return
    const [movedCol] = cols.splice(fIdx, 1)
    cols.splice(tIdx, 0, movedCol)
    const visibleOrderedIds = cols.flatMap((c) => c.items.map((x) => x.id))
    const allIds = (plan.value.tracks.project || []).map((x) => x.id)
    const restIds = allIds.filter((id) => !visibleOrderedIds.includes(id))
    try {
      await projectWorkspaceApi.reorderMilestones(props.projectId, [...visibleOrderedIds, ...restIds])
      message.success('阶段顺序已调整')
      await loadData()
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '调整阶段顺序失败')
    }
    return
  }

  // 2) 单张节点卡片拖入另一列：合并为并行阶段（同列上下并排同时推进）
  if (!card || srcKey === targetCol.key) return
  if (targetCol.items.some((x) => x.id === card.id)) return
  const anchor = targetCol.items[0]
  const groupName =
    targetCol.parallelGroup ||
    `${stageLabel(anchor.stage_type) !== '自定义节点' ? stageLabel(anchor.stage_type) : anchor.name.slice(0, 8)}并行组`

  try {
    const jobs: Promise<any>[] = []
    if (!targetCol.parallelGroup) {
      jobs.push(projectWorkspaceApi.updateMilestone(props.projectId, anchor.id, { parallel_group: groupName }))
    }
    jobs.push(projectWorkspaceApi.updateMilestone(props.projectId, card.id, { parallel_group: groupName }))
    // 若原列是 2 节点并行组，移走 1 个后只剩 1 个孤点，顺手恢复孤点为独立串行
    const srcCol = dagColumns.value.find((c) => c.key === srcKey)
    if (srcCol && srcCol.parallelGroup && srcCol.items.length === 2) {
      const lonePeer = srcCol.items.find((x) => x.id !== card.id)
      if (lonePeer) {
        jobs.push(projectWorkspaceApi.updateMilestone(props.projectId, lonePeer.id, { parallel_group: null }))
      }
    }
    await Promise.all(jobs)

    // 将拖入卡片排在目标列末尾节点之后
    const lastInCol = targetCol.items[targetCol.items.length - 1]
    const allList = (plan.value.tracks.project || []).map((x) => x.id).filter((id) => id !== card.id)
    const insAfter = allList.indexOf(lastInCol.id)
    if (insAfter >= 0) allList.splice(insAfter + 1, 0, card.id)
    else allList.push(card.id)
    await projectWorkspaceApi.reorderMilestones(props.projectId, allList)
    message.success(`已将「${card.name}」并入「${groupName}」并行推进`)
    await loadData()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '设置并行节点失败')
    await loadData()
  }
}

async function onDagDropToSerialSlot(slotIdx: number) {
  if (!plan.value || !props.canManage) {
    clearDagDragState()
    return
  }
  const card = dagDragCard.value
  const wholeCol = dagDragWholeCol.value
  const srcKey = dagDragSourceColKey.value
  clearDagDragState()

  const cols = [...dagColumns.value]
  if (wholeCol) {
    const fIdx = cols.findIndex((c) => c.key === wholeCol.key)
    if (fIdx < 0) return
    const [movedCol] = cols.splice(fIdx, 1)
    const adjIdx = slotIdx > fIdx ? slotIdx - 1 : slotIdx
    cols.splice(Math.max(0, Math.min(cols.length, adjIdx)), 0, movedCol)
    const visibleOrderedIds = cols.flatMap((c) => c.items.map((x) => x.id))
    const restIds = (plan.value.tracks.project || []).map((x) => x.id).filter((id) => !visibleOrderedIds.includes(id))
    await projectWorkspaceApi.reorderMilestones(props.projectId, [...visibleOrderedIds, ...restIds])
    message.success('阶段顺序已更新')
    await loadData()
    return
  }

  if (!card) return
  try {
    const jobs: Promise<any>[] = []
    if (card.parallel_group) {
      jobs.push(projectWorkspaceApi.updateMilestone(props.projectId, card.id, { parallel_group: null }))
    }
    const srcCol = cols.find((c) => c.key === srcKey)
    if (srcCol && srcCol.parallelGroup && srcCol.items.length === 2) {
      const lonePeer = srcCol.items.find((x) => x.id !== card.id)
      if (lonePeer) {
        jobs.push(projectWorkspaceApi.updateMilestone(props.projectId, lonePeer.id, { parallel_group: null }))
      }
    }
    if (jobs.length) await Promise.all(jobs)

    // 计算插入到第 slotIdx 列之前对应的全局顺序
    const colIdsWithoutCard = cols
      .map((c) => c.items.map((x) => x.id).filter((id) => id !== card.id))
    const beforeIds = colIdsWithoutCard.slice(0, slotIdx).flat()
    const afterIds = colIdsWithoutCard.slice(slotIdx).flat()
    const visibleNew = [...beforeIds, card.id, ...afterIds]
    const restIds = (plan.value.tracks.project || []).map((x) => x.id).filter((id) => !visibleNew.includes(id))
    await projectWorkspaceApi.reorderMilestones(props.projectId, [...visibleNew, ...restIds])
    message.success(`已将「${card.name}」设为独立串行阶段`)
    await loadData()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '拆分串行阶段失败')
    await loadData()
  }
}

async function splitCardToSerial(m: MilestoneNode, colIdx: number) {
  dagDragCard.value = m
  dagDragSourceColKey.value = dagColumns.value[colIdx]?.key || null
  await onDagDropToSerialSlot(colIdx + 1)
}

function stageLabel(t?: string): string {
  const map: Record<string, string> = {
    kickoff: '立项启动',
    prd_review: '需求评审',
    tech_design: '技术方案',
    dev: '研发实施',
    submit_test: '联调提测',
    qa_regression: '回归测试',
    freeze: '封板验收',
    release: '正式发布',
    custom: '自定义节点',
  }
  return map[t || 'custom'] || t || '节点'
}

function statusMeta(st?: string) {
  const s = (st || 'pending').toLowerCase()
  if (s === 'completed' || s === 'closed' || s === 'accepted' || s === 'published' || s === 'done') {
    return { color: '#34d399', bg: 'rgba(16, 185, 129, 0.16)', text: '已完成', barClass: 'bar-done' }
  }
  if (s === 'delayed' || s === 'rejected') {
    return { color: '#f87171', bg: 'rgba(239, 68, 68, 0.18)', text: '已延期', barClass: 'bar-delayed' }
  }
  if (s === 'in_progress' || s === 'submitted' || s === 'active' || s === 'in_review') {
    return { color: '#60a5fa', bg: 'rgba(59, 130, 246, 0.18)', text: '进行中', barClass: 'bar-active' }
  }
  return { color: 'rgba(255, 255, 255, 0.65)', bg: 'rgba(255, 255, 255, 0.08)', text: '待开始', barClass: 'bar-pending' }
}

function toggleExpand(id: string) {
  if (expandedIds.value.has(id)) expandedIds.value.delete(id)
  else expandedIds.value.add(id)
}

function expandAll(expand: boolean) {
  if (!expand) {
    expandedIds.value = new Set(['track_project', 'track_testing'])
    return
  }
  const s = new Set<string>(['track_project', 'track_dev', 'track_testing', 'ver_none'])
  for (const tp of plan.value?.tracks.testing || []) s.add(tp.id)
  for (const d of plan.value?.tracks.dev || []) {
    s.add(d.id)
    for (const c of d.children || []) s.add(c.id)
  }
  for (const v of plan.value?.versions || []) s.add(`ver_${v.id}`)
  expandedIds.value = s
}

function scrollToToday() {
  if (!timelineWrapRef.value || todayOffsetPx.value < 0) return
  timelineWrapRef.value.scrollLeft = Math.max(0, todayOffsetPx.value - 240)
}

function toggleFullscreen() {
  isFullscreen.value = !isFullscreen.value
  emit('toggle-fullscreen', isFullscreen.value)
}

// 点击行/条块：里程碑开右侧抽屉；需求/任务原地滑出工作项抽屉；迭代组展开/折叠；测试轨带面包屑跳转测试管理页
function handleRowClick(row: FlatGanttRow) {
  if (row.kind === 'group') {
    toggleExpand(row.id)
    return
  }
  if (row.kind === 'milestone' && row.raw) {
    activeMilestone.value = row.raw
    editingMs.value = false
    drawerOpen.value = true
    return
  }
  if (row.kind === 'dev_item') {
    const nt = row.raw?.node_type
    if (nt === 'requirement' || nt === 'task') {
      emit('open-work-item', nt, row.raw.id)
      return
    }
    if (row.hasChildren) {
      toggleExpand(row.id)
    } else if (row.link_url) {
      router.push(row.link_url)
    }
    return
  }
  if ((row.kind === 'test_plan' || row.kind === 'test_round' || row.kind === 'self_test') && row.link_url) {
    router.push(row.link_url)
  }
}

function rowPopoverTip(row: FlatGanttRow): string {
  if (row.kind === 'milestone') {
    return '点击打开详情抽屉' + (props.canManage ? ' · 左右拖条调工期 / 上下拖条排节点位置' : '')
  }
  if (row.kind === 'dev_item') {
    return (row.hasChildren ? '点击展开/折叠子项' : '点击直达详情抽屉') + (row.editable ? ' · 左右拖条可调排期' : '')
  }
  if (row.kind === 'group') {
    return '点击展开/折叠分组'
  }
  return '点击直达测试详情' + (row.editable ? ' · 左右拖条可调测试排期' : '')
}

async function commitOtherTrackScheduleUpdate(row: FlatGanttRow, plannedStart: string, plannedEnd: string) {
  try {
    if (row.kind === 'dev_item' && row.raw) {
      const nt = row.raw.node_type
      if (nt === 'sprint') {
        await projectWorkspaceApi.updateSprint(props.projectId, row.raw.id, {
          start_date: plannedStart,
          end_date: plannedEnd,
        })
      } else if (nt === 'requirement') {
        await requirementApi.update(row.raw.id, {
          planned_start: plannedStart,
          planned_end: plannedEnd,
        })
      } else {
        await taskApi.update(row.raw.id, {
          planned_start: plannedStart,
          planned_end: plannedEnd,
        })
      }
    } else if (row.kind === 'test_plan' && row.raw) {
      await tmPlanApi.update(row.raw.id, {
        start_at: `${plannedStart}T09:00:00+08:00`,
        end_at: `${plannedEnd}T18:00:00+08:00`,
      })
    } else if (row.kind === 'test_round' && row.raw) {
      await tmSuiteApi.update(row.raw.id, {
        start_at: `${plannedStart}T09:00:00+08:00`,
        end_at: `${plannedEnd}T18:00:00+08:00`,
      })
    }
    message.success(`已更新「${row.label}」排期`)
    await loadData()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新排期失败')
    await loadData()
  }
}

// 双向智能拖拽：左右拖动调整工期（全三轨支持），里程碑甘特条上下拖动直接调整节点排列位置（微移 < 5px 视为点击打开抽屉）
function startDrag(e: MouseEvent, row: FlatGanttRow, mode: 'move' | 'resize-start' | 'resize-end') {
  if (!row.editable || !row.raw || props.isFrozen) return
  if (row.kind === 'milestone' && !props.canManage) return
  const effStart = row.planned_start || row.planned_end
  const effEnd = row.planned_end || row.planned_start
  if (!effStart || !effEnd) return
  e.stopPropagation()
  e.preventDefault()
  if (activeDragCleanup) {
    activeDragCleanup()
    activeDragCleanup = null
  }
  const origRowIdx = flatRows.value.findIndex((r) => r.id === row.id)
  dragState.value = {
    milestone: row.kind === 'milestone' ? row.raw : null,
    row,
    mode,
    axis: mode === 'move' ? null : 'h',
    startX: e.clientX,
    startY: e.clientY,
    movedPx: 0,
    offsetY: 0,
    origRowIdx,
    targetMsId: null,
    origStart: effStart,
    origEnd: effEnd,
    deltaDays: 0,
  }

  const onMove = (ev: MouseEvent) => {
    const ds = dragState.value
    if (!ds) return
    const dx = ev.clientX - ds.startX
    const dy = ev.clientY - ds.startY
    ds.movedPx = Math.max(ds.movedPx, Math.hypot(dx, dy))

    if (!ds.axis && ds.movedPx >= 6) {
      if (ds.mode === 'move' && ds.row.kind === 'milestone' && props.canManage && Math.abs(dy) > Math.abs(dx) * 1.1) {
        ds.axis = 'v'
      } else {
        ds.axis = 'h'
      }
    }

    if (ds.axis === 'v') {
      ds.offsetY = dy
      const rowShift = Math.round(dy / ROW_HEIGHT)
      const msRows = flatRows.value
        .map((r, idx) => ({ r, idx }))
        .filter((x) => x.r.kind === 'milestone')
      const targetFlatIdx = ds.origRowIdx + rowShift
      let best: string | null = null
      let bestDist = Infinity
      for (const item of msRows) {
        const dist = Math.abs(item.idx - targetFlatIdx)
        if (dist < bestDist) {
          bestDist = dist
          best = item.r.raw?.id || item.r.id
        }
      }
      ds.targetMsId = best && best !== (ds.row.raw?.id || ds.row.id) ? best : null
      dragOverMsId.value = ds.targetMsId
    } else if (ds.axis === 'h') {
      ds.deltaDays = Math.round(dx / DAY_WIDTH.value)
    }
  }
  const onUp = async () => {
    if (activeDragCleanup) {
      activeDragCleanup()
      activeDragCleanup = null
    } else {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
    const ds = dragState.value
    dragState.value = null
    dragOverMsId.value = null
    if (!ds) return
    if (ds.movedPx < 5 && ds.mode === 'move') {
      suppressNextBarClick = true
      setTimeout(() => { suppressNextBarClick = false }, 80)
      handleRowClick(ds.row)
      return
    }
    suppressNextBarClick = true
    setTimeout(() => { suppressNextBarClick = false }, 80)

    // 垂直拖动释放：调整里程碑节点上下位置
    if (ds.axis === 'v') {
      const srcMsId = ds.row.raw?.id || ds.row.id
      if (ds.targetMsId && ds.targetMsId !== srcMsId) {
        draggingMsId.value = srcMsId
        await onMsDrop(ds.targetMsId)
      }
      return
    }

    if (ds.deltaDays === 0) return
    let newStart = ds.origStart
    let newEnd = ds.origEnd
    if (ds.mode === 'move') {
      newStart = dayjs(ds.origStart).add(ds.deltaDays, 'day').format('YYYY-MM-DD')
      newEnd = dayjs(ds.origEnd).add(ds.deltaDays, 'day').format('YYYY-MM-DD')
    } else if (ds.mode === 'resize-start') {
      const cand = dayjs(ds.origStart).add(ds.deltaDays, 'day')
      newStart = (cand.isAfter(dayjs(ds.origEnd)) ? dayjs(ds.origEnd) : cand).format('YYYY-MM-DD')
      newEnd = ds.origEnd
    } else {
      const cand = dayjs(ds.origEnd).add(ds.deltaDays, 'day')
      newStart = ds.origStart
      newEnd = (cand.isBefore(dayjs(ds.origStart)) ? dayjs(ds.origStart) : cand).format('YYYY-MM-DD')
    }

    if (ds.row.kind !== 'milestone' || !ds.milestone) {
      await commitOtherTrackScheduleUpdate(ds.row, newStart, newEnd)
      return
    }

    // 里程碑超基线强制弹原因框
    if (ds.milestone.baseline_end && dayjs(newEnd).isAfter(dayjs(ds.milestone.baseline_end))) {
      pendingScheduleEdit.value = {
        milestone: ds.milestone,
        planned_start: newStart,
        planned_end: newEnd,
        reason: '',
      }
      reasonModalOpen.value = true
      return
    }
    await commitScheduleUpdate(ds.milestone.id, newStart, newEnd)
  }

  activeDragCleanup = () => {
    window.removeEventListener('mousemove', onMove)
    window.removeEventListener('mouseup', onUp)
    dragState.value = null
    dragOverMsId.value = null
  }
  window.addEventListener('mousemove', onMove)
  window.addEventListener('mouseup', onUp)
}

async function commitScheduleUpdate(msId: string, plannedStart: string, plannedEnd: string, reason?: string) {
  try {
    await projectWorkspaceApi.updateMilestone(props.projectId, msId, {
      planned_start: plannedStart,
      planned_end: plannedEnd,
      schedule_change_reason: reason,
    })
    message.success('排期已更新')
    await loadData()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '排期更新失败')
  }
}

async function confirmOverBaselineReason() {
  if (!pendingScheduleEdit.value) return
  if (!pendingScheduleEdit.value.reason.trim()) {
    message.warning('超出锁定基线必须填写变更原因')
    return
  }
  const { milestone, planned_start, planned_end, reason } = pendingScheduleEdit.value
  reasonModalOpen.value = false
  pendingScheduleEdit.value = null
  await commitScheduleUpdate(milestone.id, planned_start, planned_end, reason.trim())
}

// 里程碑抽屉交互
async function handleCreateMilestone() {
  if (!newMsForm.value.name?.trim()) {
    message.warning('请输入里程碑名称')
    return
  }
  savingMilestone.value = true
  try {
    const checklist = (newMsForm.value.checklist_text || '')
      .split('\n')
      .map((s: string) => s.trim())
      .filter(Boolean)
      .map((title: string) => ({ title, required: true, done: false }))
    const pos = newMsForm.value.insert_pos || 'end'
    await projectWorkspaceApi.createMilestone(props.projectId, {
      name: newMsForm.value.name.trim(),
      description: newMsForm.value.description,
      stage_type: newMsForm.value.stage_type,
      parallel_group: newMsForm.value.parallel_group || null,
      platform_tags: newMsForm.value.platform_tags?.length ? newMsForm.value.platform_tags : ['all'],
      depends_on_ids: newMsForm.value.depends_on_ids || [],
      version_id: newMsForm.value.version_id || null,
      owner_id: newMsForm.value.owner_id || props.currentUserId || null,
      planned_start: newMsForm.value.planned_start || null,
      planned_end: newMsForm.value.planned_end || null,
      planned_hours: newMsForm.value.planned_hours ?? null,
      insert_at_start: pos === 'start',
      insert_after_id: pos !== 'end' && pos !== 'start' ? pos : null,
      checklist_json: checklist,
    })
    message.success('里程碑节点已创建')
    createModalOpen.value = false
    newMsForm.value.name = ''
    newMsForm.value.description = ''
    newMsForm.value.planned_hours = undefined
    newMsForm.value.checklist_text = ''
    await loadData()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建失败')
  } finally {
    savingMilestone.value = false
  }
}

async function updateActiveStatus(status: string) {
  if (!activeMilestone.value) return
  try {
    await projectWorkspaceApi.updateMilestone(props.projectId, activeMilestone.value.id, { status })
    message.success('节点状态已更新')
    await loadData()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新状态失败')
  }
}

async function toggleChecklistItem(itemId: string, done: boolean) {
  if (!activeMilestone.value) return
  try {
    const updated = await projectWorkspaceApi.toggleMilestoneChecklist(props.projectId, activeMilestone.value.id, {
      item_id: itemId,
      done,
    })
    activeMilestone.value = updated
    await loadData()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新检查项失败')
  }
}

async function appendChecklistItem() {
  if (!activeMilestone.value || !newChecklistTitle.value.trim()) return
  const nextList = [
    ...(activeMilestone.value.checklist_json || []),
    { id: `chk_${Date.now()}`, title: newChecklistTitle.value.trim(), required: true, done: false },
  ]
  try {
    const updated = await projectWorkspaceApi.updateMilestone(props.projectId, activeMilestone.value.id, {
      checklist_json: nextList,
    })
    activeMilestone.value = updated
    newChecklistTitle.value = ''
    await loadData()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '添加检查项失败')
  }
}

async function handleNudge(ms: MilestoneNode) {
  try {
    await projectWorkspaceApi.nudgeMilestone(props.projectId, ms.id)
    message.success(`已向 ${ms.owner_name || '负责人'} 发送飞书催办通知`)
    await loadData()
  } catch (e: any) {
    message.warning(e?.response?.data?.detail || '催办失败')
  }
}

function handleDeleteMilestone(ms: MilestoneNode) {
  Modal.confirm({
    title: `确认删除节点「${ms.name}」？`,
    content: '删除后依赖该节点的后续前置引用将自动清理。',
    okType: 'danger',
    onOk: async () => {
      await projectWorkspaceApi.deleteMilestone(props.projectId, ms.id)
      message.success('节点已删除')
      drawerOpen.value = false
      activeMilestone.value = null
      await loadData()
      emit('changed')
    },
  })
}

async function applySystemTemplate(tplId: string) {
  try {
    const res = await projectWorkspaceApi.applyTemplate(
      props.projectId,
      tplId,
      ganttInitContainers.value
    )
    const extra: string[] = []
    if (res.default_version_created) extra.push('v1.0.0')
    if (res.default_sprint_created) extra.push('Sprint 1')
    message.success(
      `已套用「${res.template_name}」，自动生成 ${res.created_count} 个阶段里程碑${extra.length ? `（同步初始化 ${extra.join(' + ')}）` : ''}`
    )
    await loadData()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '套用模板失败')
  }
}

function goCreateTestPlan() {
  router.push({ path: '/testing/plans', query: { project_id: props.projectId, create: '1' } })
}

function startEditActiveMs() {
  if (!activeMilestone.value) return
  const m = activeMilestone.value
  editMsForm.value = {
    name: m.name,
    stage_type: m.stage_type || 'custom',
    parallel_group: m.parallel_group || '',
    owner_id: m.owner_id || undefined,
    version_id: m.version_id || undefined,
    planned_start: m.planned_start || '',
    planned_end: m.planned_end || '',
    planned_hours: m.planned_hours ?? undefined,
    description: m.description || '',
    schedule_change_reason: '',
  }
  editingMs.value = true
}

async function saveActiveMsEdit() {
  if (!activeMilestone.value) return
  if (!editMsForm.value.name?.trim()) {
    message.warning('请输入节点名称')
    return
  }
  const m = activeMilestone.value
  if (
    m.baseline_end &&
    editMsForm.value.planned_end &&
    dayjs(editMsForm.value.planned_end).isAfter(dayjs(m.baseline_end)) &&
    !editMsForm.value.schedule_change_reason?.trim()
  ) {
    message.warning(`新计划结束日超出锁定基线 ${m.baseline_end}，请填写排期变更原因`)
    return
  }
  savingMsEdit.value = true
  try {
    const updated = await projectWorkspaceApi.updateMilestone(props.projectId, m.id, {
      name: editMsForm.value.name.trim(),
      stage_type: editMsForm.value.stage_type,
      parallel_group: editMsForm.value.parallel_group?.trim() || null,
      owner_id: editMsForm.value.owner_id || null,
      version_id: editMsForm.value.version_id || null,
      planned_start: editMsForm.value.planned_start || null,
      planned_end: editMsForm.value.planned_end || null,
      planned_hours: editMsForm.value.planned_hours ?? null,
      description: editMsForm.value.description || null,
      schedule_change_reason: editMsForm.value.schedule_change_reason?.trim() || undefined,
    })
    activeMilestone.value = updated
    editingMs.value = false
    message.success('节点信息已保存')
    await loadData()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存节点失败')
  } finally {
    savingMsEdit.value = false
  }
}

function canEditActiveStatus(): boolean {
  if (props.isFrozen) return false
  if (props.canManage) return true
  if (props.canCollaborate === false) return false
  return Boolean(activeMilestone.value?.owner_id && activeMilestone.value.owner_id === props.currentUserId)
}

function isTestStageMilestone(m?: MilestoneNode | null): boolean {
  if (!m) return false
  return (
    m.stage_type === 'qa_regression' ||
    m.stage_type === 'submit_test' ||
    m.stage_type === 'freeze' ||
    /测试|回归|提测|验收/.test(m.name || '') ||
    Boolean(m.bound_test?.instantiated) ||
    Boolean(m.planned_hours && m.planned_hours > 0)
  )
}

function canQuickInstantiateMilestone(m?: MilestoneNode | null): boolean {
  if (!m || props.isFrozen || props.canCollaborate === false || !isModuleEnabled('test_management')) {
    return false
  }
  if (m.bound_test?.instantiated) return false
  return (
    m.stage_type === 'qa_regression' ||
    m.stage_type === 'submit_test' ||
    m.stage_type === 'freeze' ||
    /测试|回归|提测|验收/.test(m.name || '')
  )
}

async function openInstantiateModal(ms: MilestoneNode) {
  activeMilestone.value = ms
  const platCandidates = (ms.platform_tags || []).filter((p) => ['web', 'android', 'ios', 'api'].includes(p))
  instantiateForm.value = {
    mode: 'auto',
    plan_id: ms.bound_test?.test_plan_id || undefined,
    suite_id: undefined,
    name: ms.name,
    suite_kind: /回归|二轮|三轮|R2|R3/i.test(ms.name) ? 'regression' : 'full',
    platforms: platCandidates.length ? platCandidates : ['web'],
    requirement_ids: [],
    estimated_hours: ms.planned_hours ?? undefined,
    owner_id: ms.owner_id || props.currentUserId || undefined,
  }
  instantiateModalOpen.value = true
  try {
    const tasks: Promise<any>[] = []
    if (isModuleEnabled('work_items')) {
      tasks.push(
        requirementApi
          .list({ project_id: props.projectId, version_id: ms.version_id || undefined, limit: 150 })
          .then((r) => {
            projectReqsForInst.value = r.items || []
            instantiateForm.value.requirement_ids = (r.items || [])
              .filter((x) => ['in_progress', 'testing', 'accepted'].includes(x.status))
              .map((x) => x.id)
          })
      )
    }
    if (isModuleEnabled('test_management')) {
      tasks.push(
        tmPlanApi.list({ project_id: props.projectId, limit: 50 }).then((r) => {
          existingPlansForInst.value = r.items || []
        })
      )
    }
    await Promise.all(tasks)
  } catch {
    /* ignore optional preload */
  }
}

async function confirmInstantiateTest() {
  if (!activeMilestone.value) return
  instantiatingTest.value = true
  try {
    const res = await projectWorkspaceApi.instantiateMilestoneTest(props.projectId, activeMilestone.value.id, {
      mode: instantiateForm.value.mode,
      plan_id: instantiateForm.value.plan_id || null,
      suite_id: instantiateForm.value.suite_id || null,
      name: instantiateForm.value.name.trim() || activeMilestone.value.name,
      suite_kind: instantiateForm.value.suite_kind,
      platforms: instantiateForm.value.platforms.length ? instantiateForm.value.platforms : ['web'],
      requirement_ids: instantiateForm.value.requirement_ids,
      estimated_hours: instantiateForm.value.estimated_hours ?? null,
      owner_id: instantiateForm.value.owner_id || null,
    })
    activeMilestone.value = res.milestone
    instantiateModalOpen.value = false
    message.success(
      `已实例化测试轮次「${res.instantiated?.suite_name || res.instantiated?.test_plan_code || ''}」（带入 ${res.instantiated?.case_count ?? 0} 条需求关联用例）`
    )
    await loadData()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '实例化测试计划失败')
  } finally {
    instantiatingTest.value = false
  }
}

  async function reloadAllViews() {
    await loadData()
    if (viewMode.value === 'sprints') sprintsTabRef.value?.reload?.()
    else if (viewMode.value === 'workload') workloadRef.value?.reload?.()
  }

  defineExpose({ reload: reloadAllViews })
</script>

<template>
  <div class="master-gantt-root" :class="{ 'is-fullscreen': isFullscreen }">
    <!-- 顶部精简控制栏（高频直出 + 低频收纳进“显示与更多”） -->
    <div class="gantt-toolbar">
      <div class="tb-left">
        <a-segmented
          :value="viewMode"
          :options="viewModeOptions"
          @change="onViewModeChange"
        />
        <a-button
          v-if="viewMode === 'gantt' || viewMode === 'dag'"
          size="small"
          :type="riskOnly ? 'primary' : 'default'"
          :danger="riskOnly"
          @click="riskOnly = !riskOnly"
        >
          <template #icon><WarningOutlined /></template>
          仅看延期/风险
        </a-button>
        <a-tag
          v-if="viewMode === 'gantt' && groupBy === 'version'"
          color="cyan"
          closable
          style="margin: 0"
          @close="groupBy = 'track'"
        >
          按版本交付
        </a-tag>
        <a-tag
          v-if="viewMode === 'gantt' && zoom === 'quarter'"
          color="blue"
          closable
          style="margin: 0"
          @close="zoom = 'month'"
        >
          季度刻度
        </a-tag>
      </div>

      <div class="tb-right">
        <template v-if="viewMode === 'gantt'">
          <a-radio-group
            :value="zoom === 'quarter' ? undefined : zoom"
            size="small"
            @change="(e: any) => (zoom = e.target.value)"
          >
            <a-radio-button value="day">日</a-radio-button>
            <a-radio-button value="week">周</a-radio-button>
            <a-radio-button value="month">月</a-radio-button>
          </a-radio-group>
          <a-button size="small" @click="scrollToToday">
            <template #icon><AimOutlined /></template>今天
          </a-button>
        </template>
        <a-button
          v-if="canManage && (viewMode === 'gantt' || viewMode === 'dag')"
          type="primary"
          size="small"
          @click="openCreateMilestoneModal(null)"
        >
          <template #icon><PlusOutlined /></template>新建节点
        </a-button>
        <a-dropdown placement="bottomRight">
          <a-button size="small">
            显示与更多 <CaretDownOutlined />
          </a-button>
          <template #overlay>
            <a-menu>
              <template v-if="viewMode === 'gantt'">
                <a-menu-item key="grp_track" @click="groupBy = 'track'">
                  {{ groupBy === 'track' ? '✓ ' : '' }}按三轨计划分组
                </a-menu-item>
                <a-menu-item key="grp_ver" @click="groupBy = 'version'">
                  {{ groupBy === 'version' ? '✓ ' : '' }}按版本交付聚合
                </a-menu-item>
                <a-menu-divider />
                <a-menu-item key="zoom_q" @click="zoom = 'quarter'">
                  {{ zoom === 'quarter' ? '✓ ' : '' }}切换季度长周期视图
                </a-menu-item>
                <a-menu-item key="exp_all" @click="expandAll(true)">
                  全部展开子项
                </a-menu-item>
                <a-menu-item key="col_all" @click="expandAll(false)">
                  精简折叠子项
                </a-menu-item>
                <a-menu-divider />
              </template>
              <a-menu-item v-if="isModuleEnabled('test_management')" key="create_tp" @click="goCreateTestPlan">
                <RocketOutlined /> 联动建测试计划
              </a-menu-item>
              <a-menu-item key="fullscreen" @click="toggleFullscreen">
                <FullscreenExitOutlined v-if="isFullscreen" />
                <FullscreenOutlined v-else />
                {{ isFullscreen ? ' 退出会议投屏' : ' 会议投屏全屏' }}
              </a-menu-item>
            </a-menu>
          </template>
        </a-dropdown>
      </div>
    </div>

    <!-- 碰撞挤压警示横幅（开发/提测挤压测试窗口） -->
    <div v-if="plan?.collisions?.length" class="collision-banner">
      <WarningOutlined style="color: #ef4444" />
      <span class="cb-title">排期冲突预警：</span>
      <span v-for="(c, idx) in plan.collisions" :key="idx" class="cb-item">
        【{{ c.source_name }}】晚于测试计划【{{ c.target_name }}】开始日，<strong>挤压测试窗口 {{ c.squeeze_days }} 天</strong>
      </span>
    </div>

    <!-- 视图 3：开发迭代冲刺（Sprint + 燃尽图 + 速率） -->
    <ProjectSprintsTab
      v-if="viewMode === 'sprints'"
      ref="sprintsTabRef"
      :project-id="projectId"
      :can-manage="canManage"
      :can-collaborate="canCollaborate"
      :is-frozen="isFrozen"
      :only-mine="onlyMine"
      :current-user-id="currentUserId"
      :initial-sprint-id="focusSprintId"
      @changed="() => { loadData(); emit('changed') }"
      @open-work-item="(t, id) => emit('open-work-item', t, id)"
    />

    <!-- 视图 4：本项目人员负载热力图 -->
    <PortfolioViewsPanel
      v-else-if="viewMode === 'workload'"
      ref="workloadRef"
      mode="workload"
      :project-id="projectId"
    />

    <!-- Smart Empty State：新项目一键套用模板 -->
    <div v-else-if="!loading && plan && !plan.tracks.project.length && !plan.tracks.testing.length && !plan.tracks.dev.length" class="smart-empty">
      <div class="se-title">当前项目尚未编排里程碑与计划</div>
      <div class="se-sub">选一套开箱模板 3 秒生成完整多端阶段计划，或手动添加首个节点</div>
      <div v-if="canManage && project?.management_mode !== 'kanban'" style="margin-bottom: 14px">
        <a-checkbox v-model:checked="ganttInitContainers">
          同步初始化首发版本 (v1.0.0) 与首期双周迭代 (Sprint 1)
        </a-checkbox>
      </div>
      <div class="se-cards">
        <div v-for="t in templates" :key="t.id" class="tpl-card" @click="canManage && applySystemTemplate(t.id)">
          <div class="tpl-name">{{ t.name }}</div>
          <div class="tpl-desc">{{ t.description }}</div>
          <div class="tpl-meta">{{ t.milestones_count }} 个阶段节点 · {{ t.management_mode }}</div>
        </div>
      </div>
      <div v-if="canManage" style="margin-top: 16px">
        <a-button type="primary" @click="openCreateMilestoneModal(null)">手动新建首个节点</a-button>
      </div>
    </div>

    <!-- 视图 1：高颜值三轨树形甘特图 -->
    <a-spin v-else-if="viewMode === 'gantt'" :spinning="loading" wrapper-class-name="gantt-spin-fill">
      <div class="gantt-shell">
        <!-- 左侧固定树形清单 -->
        <div class="gantt-left">
          <div class="gl-header">
            <span>计划节点 / 子项</span>
            <span class="gl-head-sub">负责人 · 状态</span>
          </div>
          <div ref="glBodyRef" class="gl-body" @scroll="onLeftScroll">
            <div
              v-for="row in flatRows"
              :key="row.id"
              class="gl-row"
              :class="[
                `lvl-${row.level}`,
                {
                  'is-group': row.kind === 'group',
                  'is-focused': hoveredNodeId && focusedDepSet.has(row.id),
                  'is-dimmed': hoveredNodeId && row.kind === 'milestone' && !focusedDepSet.has(row.id),
                  'is-dragging': draggingMsId === row.id,
                  'is-drop-target': dragOverMsId === row.id,
                },
              ]"
              :draggable="canManage && row.kind === 'milestone'"
              @dragstart="row.kind === 'milestone' && onMsDragStart($event, row.raw?.id || row.id)"
              @dragover.prevent="row.kind === 'milestone' && onMsDragOver(row.raw?.id || row.id)"
              @dragleave="row.kind === 'milestone' && onMsDragLeave(row.raw?.id || row.id)"
              @drop.prevent="row.kind === 'milestone' && onMsDrop(row.raw?.id || row.id)"
              @dragend="onMsDragEnd"
              @mouseenter="row.kind === 'milestone' && (hoveredNodeId = row.id)"
              @mouseleave="hoveredNodeId = null"
              @click="handleRowClick(row)"
            >
              <div class="gl-title-wrap">
                <span
                  v-if="canManage && row.kind === 'milestone'"
                  class="ms-drag-grip"
                  title="按住整行或右侧甘特条上下拖动可调整节点位置"
                  @click.stop
                >
                  <HolderOutlined />
                </span>
                <span
                  v-if="row.hasChildren"
                  class="expand-btn"
                  @click.stop="toggleExpand(row.id)"
                >
                  <CaretDownOutlined v-if="expandedIds.has(row.id)" />
                  <CaretRightOutlined v-else />
                </span>
                <span v-else class="expand-spacer" />

                <span class="kind-dot" :class="`kind-${row.kind}`" />
                <span class="gl-label" :title="row.label">{{ row.label }}</span>
                <a-tag
                  v-if="row.kind === 'dev_item' && row.raw?.is_blocked"
                  size="small"
                  color="red"
                  class="ro-tag"
                  :title="row.raw.blocked_reason || '任务已标记阻塞'"
                >
                  🚧 阻塞
                </a-tag>
                <a-tag
                  v-if="row.kind === 'dev_item' && row.raw?.node_type === 'sprint'"
                  size="small"
                  color="blue"
                  class="ro-tag quick-inst-tag"
                  title="切换至该迭代冲刺面板查看燃尽图或排入需求"
                  @click.stop="openSprintBoard(row.raw.id)"
                >
                  冲刺面板 ➔
                </a-tag>
                <a-tag v-if="row.kind === 'milestone' && row.raw?.bound_test?.instantiated" size="small" color="cyan" class="ro-tag">
                  R{{ row.raw.bound_test.round_no || 1 }} · {{ row.raw.bound_test.execution_rate }}%
                </a-tag>
                <a-tag
                  v-else-if="row.kind === 'milestone' && canQuickInstantiateMilestone(row.raw)"
                  size="small"
                  color="blue"
                  class="ro-tag quick-inst-tag"
                  title="点击一键生成对应测试计划或测试轮次"
                  @click.stop="openInstantiateModal(row.raw)"
                >
                  ⚡ 一键建测试计划
                </a-tag>
                <a-tag v-if="row.kind === 'test_plan' || row.kind === 'test_round'" size="small" color="purple" class="ro-tag">
                  联动
                </a-tag>
              </div>
              <div class="gl-meta-right">
                <span v-if="row.owner_name" class="owner-pill">{{ row.owner_name }}</span>
                <span
                  v-if="row.kind !== 'group'"
                  class="status-chip"
                  :style="{ color: statusMeta(row.status).color, background: statusMeta(row.status).bg }"
                >
                  {{ row.delay_days && row.delay_days > 0 ? `延${row.delay_days}天` : statusMeta(row.status).text }}
                </span>
              </div>
            </div>
          </div>
        </div>

        <!-- 右侧时间轴画布（表头吸顶 + 双向同步滚动） -->
        <div ref="timelineWrapRef" class="gantt-right" @scroll="onRightScroll">
          <div class="gr-canvas" :style="{ width: `${totalTimelineWidth}px` }">
            <!-- 吸顶双层时间刻度 -->
            <div class="gr-header">
              <div class="gr-months">
                <div
                  v-for="(ms, idx) in monthSpans"
                  :key="idx"
                  class="gr-month-cell"
                  :style="{ width: `${ms.count * DAY_WIDTH}px` }"
                >
                  {{ ms.label }}
                </div>
              </div>
              <div class="gr-days">
                <div
                  v-for="d in timelineDays"
                  :key="d.iso"
                  class="gr-day-cell"
                  :class="{ 'is-weekend': d.isWeekend, 'is-today': d.isToday }"
                  :style="{ width: `${DAY_WIDTH}px` }"
                >
                  <span v-if="zoom === 'day' || d.isMonday || d.dayNum === 1">{{ d.dayNum }}</span>
                </div>
              </div>
            </div>

            <!-- 画布主区域 -->
            <div class="gr-rows" :style="{ height: `${flatRows.length * ROW_HEIGHT}px` }">
              <!-- 周末浅灰竖向背景带 -->
              <div
                v-for="(d, i) in timelineDays"
                :key="'bg_' + d.iso"
                v-show="d.isWeekend"
                class="weekend-col"
                :style="{ left: `${i * DAY_WIDTH}px`, width: `${DAY_WIDTH}px` }"
              />

              <!-- 今日珊瑚红基准竖线 -->
              <div v-if="todayOffsetPx >= 0" class="today-line" :style="{ left: `${todayOffsetPx}px` }">
                <span class="today-badge">今天</span>
              </div>

              <!-- 碰撞挤压半透明红带 -->
              <div
                v-for="(col, cIdx) in plan?.collisions || []"
                :key="'col_' + cIdx"
                class="collision-zone"
                :style="{
                  left: `${dateToX(col.overlap_start) || 0}px`,
                  width: `${Math.max(DAY_WIDTH, ((dateToX(col.overlap_end) || 0) - (dateToX(col.overlap_start) || 0)) + DAY_WIDTH)}px`,
                }"
                :title="col.label"
              />

              <!-- DAG 依赖 SVG 连线层 -->
              <svg class="dep-svg" :width="totalTimelineWidth" :height="flatRows.length * ROW_HEIGHT">
                <defs>
                  <marker id="dep-arrow" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto">
                    <path d="M0,0 L6,3 L0,6 Z" fill="#64748b" />
                  </marker>
                  <marker id="dep-arrow-hi" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto">
                    <path d="M0,0 L6,3 L0,6 Z" fill="#3b82f6" />
                  </marker>
                </defs>
                <path
                  v-for="ln in depLines"
                  :key="ln.id"
                  :d="ln.path"
                  fill="none"
                  :stroke="ln.highlighted ? '#3b82f6' : 'rgba(148, 163, 184, 0.45)'"
                  :stroke-width="ln.highlighted ? 2 : 1.25"
                  :marker-end="ln.highlighted ? 'url(#dep-arrow-hi)' : 'url(#dep-arrow)'"
                />
              </svg>

              <!-- 每一行的甘特条块 -->
              <div
                v-for="row in flatRows"
                :key="'bar_' + row.id"
                class="gr-row"
                :class="{
                  'is-group': row.kind === 'group',
                  'is-drop-target': dragOverMsId && (row.raw?.id === dragOverMsId || row.id === dragOverMsId),
                }"
              >
                <template v-if="getBarGeometry(row)">
                  <a-popover placement="top" :mouse-enter-delay="0.2">
                    <template #content>
                      <div class="bar-popover">
                        <div class="bp-title">{{ row.label }}</div>
                        <div class="bp-row"><span>状态：</span><strong>{{ statusMeta(row.status).text }}</strong>（进度 {{ row.progress_pct ?? 0 }}%）</div>
                        <div class="bp-row"><span>负责人：</span>{{ row.owner_name || '未指定' }}</div>
                        <div class="bp-row"><span>计划：</span>{{ row.planned_start || '-' }} ~ {{ row.planned_end || '-' }}</div>
                        <div v-if="row.baseline_end" class="bp-row"><span>基线截止：</span>{{ row.baseline_end }}</div>
                        <div v-if="row.actual_start || row.actual_end" class="bp-row">
                          <span>实际：</span>{{ row.actual_start || '-' }} ~ {{ row.actual_end || '进行中' }}
                        </div>
                        <div v-if="row.delay_days && row.delay_days > 0" class="bp-row danger">
                          已逾期 {{ row.delay_days }} 自然日
                        </div>
                        <div v-if="row.pass_rate !== undefined" class="bp-row">实测通过率：{{ row.pass_rate }}%</div>
                        <div class="bp-tip">{{ rowPopoverTip(row) }}</div>
                      </div>
                    </template>

                    <div
                      class="gantt-bar"
                      :class="[
                        row.kind === 'group' ? 'bar-summary' : statusMeta(row.status).barClass,
                        {
                          'bar-testing': row.kind === 'test_plan' || row.kind === 'test_round' || row.kind === 'self_test',
                          'bar-dev': row.kind === 'dev_item',
                          'is-dimmed': hoveredNodeId && row.kind === 'milestone' && !focusedDepSet.has(row.id),
                          'is-v-dragging': dragState?.row.id === row.id && dragState?.axis === 'v',
                        },
                      ]"
                      :style="{
                        left: `${getBarGeometry(row)!.left}px`,
                        width: `${getBarGeometry(row)!.width}px`,
                        transform: dragState?.row.id === row.id && dragState?.axis === 'v' ? `translateY(${dragState.offsetY}px)` : undefined,
                      }"
                      @mouseenter="row.kind === 'milestone' && (hoveredNodeId = row.id)"
                      @mouseleave="hoveredNodeId = null"
                      @click="!suppressNextBarClick && handleRowClick(row)"
                    >
                      <!-- 真实进度填充层 -->
                      <div
                        v-if="row.kind !== 'group'"
                        class="bar-progress-fill"
                        :style="{ width: `${Math.min(100, Math.max(0, row.progress_pct || 0))}%` }"
                      />
                      <span class="bar-text">
                        {{ row.label }}
                        <em v-if="row.progress_pct !== undefined && row.kind !== 'group'">{{ row.progress_pct }}%</em>
                      </span>

                      <!-- 双向拖拽手柄（左右调排期工期；里程碑甘特条上下拖动直接调整节点排列位置） -->
                      <template v-if="row.editable && !isFrozen">
                        <span class="drag-handle left" title="拖动调整开始日" @mousedown="startDrag($event, row, 'resize-start')" />
                        <span
                          class="drag-handle move"
                          :title="row.kind === 'milestone' && canManage ? '左右拖动平移工期 · 上下拖动调整节点位置' : '左右拖动平移排期'"
                          @mousedown="startDrag($event, row, 'move')"
                        />
                        <span class="drag-handle right" title="拖动调整结束日" @mousedown="startDrag($event, row, 'resize-end')" />
                      </template>

                      <!-- 逾期斜纹溢出段 -->
                      <div
                        v-if="getBarGeometry(row)!.overdueWidth > 0"
                        class="bar-overdue-tail"
                        :style="{ width: `${getBarGeometry(row)!.overdueWidth}px` }"
                      />
                    </div>
                  </a-popover>

                  <!-- 底部 3px 锁定基线虚线框（位于 Popover 之外保证单根节点） -->
                  <div
                    v-if="getBarGeometry(row)!.baselineWidth"
                    class="baseline-bar"
                    :style="{
                      left: `${getBarGeometry(row)!.left}px`,
                      width: `${getBarGeometry(row)!.baselineWidth}px`,
                    }"
                  />
                </template>

                <!-- 未设起止日期的工作项/节点轻量虚线引导（隐藏 backlog_group 虚拟行，横坐标夹紧在画布内） -->
                <div
                  v-else-if="row.kind !== 'group' && row.raw?.node_type !== 'backlog_group'"
                  class="unscheduled-bar-hint"
                  :style="{
                    left: `${Math.min(Math.max(todayOffsetPx > 24 ? todayOffsetPx + 8 : 24, 16), Math.max(16, totalTimelineWidth - 180))}px`,
                  }"
                  @click="row.kind === 'dev_item' && row.raw?.node_type === 'sprint' ? openSprintBoard(row.raw.id) : handleRowClick(row)"
                >
                  {{ row.editable && !isFrozen ? '+ 未设排期（点击设置）' : '未设排期' }}
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </a-spin>

    <!-- 视图 2：飞书式 DAG 节点流泳道（支持拖拽合并并行阶段 / 拆为串行阶段 / 列顺序调整） -->
    <div v-else class="dag-wrap">
      <div v-if="canManage && !isFrozen && dagColumns.length" class="dag-hint-bar">
        <span>💡 <strong>拖拽编排提示：</strong>按住任意节点卡片拖入其他阶段列即可合并为<strong>并行推进</strong>；拖到两列之间的虚线槽（或点「拆为串行」）可拆成独立串行阶段；拖动阶段标题头可调整阶段先后顺序。</span>
      </div>
      <div class="dag-board">
        <a-empty v-if="!dagColumns.length" description="当前筛选条件下暂无阶段里程碑节点" style="margin: auto" />
        <template v-for="(col, cIdx) in dagColumns" :key="col.key">
          <!-- 首列前串行插入槽（拖拽激活时出现） -->
          <div
            v-if="cIdx === 0 && (dagDragCard || dagDragWholeCol)"
            class="dag-serial-slot"
            :class="{ 'is-over': dagOverSlotIdx === 0 }"
            @dragover.prevent="dagOverSlotIdx = 0; dagOverColKey = null"
            @dragleave="dagOverSlotIdx === 0 && (dagOverSlotIdx = null)"
            @drop.prevent="onDagDropToSerialSlot(0)"
          >
            <span>+ 放此设为首阶段</span>
          </div>

          <div
            class="dag-col"
            :class="{
              'is-parallel': col.items.length > 1,
              'is-drop-over': dagOverColKey === col.key,
            }"
            @dragover.prevent="dagOverColKey = col.key; dagOverSlotIdx = null"
            @dragleave="dagOverColKey === col.key && (dagOverColKey = null)"
            @drop.prevent="onDagDropIntoCol(col)"
          >
            <div
              class="dag-col-head"
              :class="{ 'is-draggable': canManage && !isFrozen }"
              :draggable="canManage && !isFrozen"
              title="按住拖动整列可调整阶段顺序"
              @dragstart="onDagColDragStart($event, col)"
              @dragend="clearDagDragState"
            >
              <HolderOutlined v-if="canManage && !isFrozen" style="color: rgba(255,255,255,0.38); font-size: 12px" />
              <span class="dag-col-idx">{{ cIdx + 1 }}</span>
              <span class="dag-col-title">{{ col.title }}</span>
              <a-tag v-if="col.items.length > 1" color="processing" size="small" style="margin-left: auto; margin-right: 0">
                并行 ×{{ col.items.length }}
              </a-tag>
            </div>
            <div class="dag-cards">
              <div
                v-for="m in col.items"
                :key="m.id"
                class="dag-card"
                :class="[`st-${m.status}`, { 'is-card-dragging': dagDragCard?.id === m.id }]"
                :draggable="canManage && !isFrozen"
                @dragstart="onDagCardDragStart($event, m, col)"
                @dragend="clearDagDragState"
                @click="activeMilestone = m; editingMs = false; drawerOpen = true"
              >
                <div class="dc-top">
                  <span class="dc-name">
                    <HolderOutlined v-if="canManage && !isFrozen" style="color: rgba(255,255,255,0.35); margin-right: 4px; font-size: 11px" />
                    {{ m.name }}
                  </span>
                  <a-tag :color="m.status === 'completed' ? 'green' : m.status === 'delayed' ? 'red' : m.status === 'in_progress' ? 'blue' : 'default'" style="margin: 0">
                    {{ statusMeta(m.status).text }}
                  </a-tag>
                </div>
                <div class="dc-tags">
                  <a-tag v-for="pt in m.platform_tags" :key="pt" size="small" style="margin: 0">{{ pt }}</a-tag>
                  <a-tag v-if="m.version_label" color="cyan" size="small" style="margin: 0">{{ m.version_label }}</a-tag>
                  <a-tag v-if="m.planned_hours" color="blue" size="small" style="margin: 0">{{ m.planned_hours }}h</a-tag>
                </div>
                <a-progress :percent="m.progress_pct" size="small" :status="m.status === 'delayed' ? 'exception' : undefined" />
                <div class="dc-meta">
                  <span>负责人：<strong>{{ m.owner_name || '未指定' }}</strong></span>
                  <span :class="{ 'text-danger': m.delay_days > 0 }">
                    <ClockCircleOutlined /> 停留 {{ m.stay_days }}天
                    <template v-if="m.delay_days > 0"> · 延{{ m.delay_days }}天</template>
                  </span>
                </div>
                <div class="dc-foot">
                  <span class="dc-date">{{ m.planned_start || '-' }} ~ {{ m.planned_end || '-' }}</span>
                  <a-space :size="6">
                    <a-tag v-if="m.bound_test?.instantiated" size="small" color="cyan" style="margin: 0">
                      R{{ m.bound_test.round_no || 1 }} · {{ m.bound_test.execution_rate }}%
                    </a-tag>
                    <a-button
                      v-else-if="canQuickInstantiateMilestone(m)"
                      type="link"
                      size="small"
                      style="padding: 0; font-size: 12px"
                      @click.stop="openInstantiateModal(m)"
                    >
                      ⚡ 建测试计划
                    </a-button>
                    <a-button
                      v-if="canManage && !isFrozen && col.items.length > 1"
                      type="link"
                      size="small"
                      style="padding: 0; font-size: 12px"
                      @click.stop="splitCardToSerial(m, cIdx)"
                    >
                      拆为串行
                    </a-button>
                    <a-button
                      v-if="!isFrozen && canCollaborate !== false && m.status !== 'completed' && m.owner_id"
                      type="link"
                      size="small"
                      style="padding: 0"
                      @click.stop="handleNudge(m)"
                    >
                      <BellOutlined /> 催办
                    </a-button>
                  </a-space>
                </div>
              </div>
            </div>
            <div v-if="dagDragCard && dagDragSourceColKey !== col.key" class="dag-parallel-drop-tip">
              + 松手并入此列并行推进
            </div>
          </div>

          <!-- 列后独立串行插入槽（拖拽激活时出现） -->
          <div
            v-if="dagDragCard || dagDragWholeCol"
            class="dag-serial-slot"
            :class="{ 'is-over': dagOverSlotIdx === cIdx + 1 }"
            @dragover.prevent="dagOverSlotIdx = cIdx + 1; dagOverColKey = null"
            @dragleave="dagOverSlotIdx === cIdx + 1 && (dagOverSlotIdx = null)"
            @drop.prevent="onDagDropToSerialSlot(cIdx + 1)"
          >
            <span>+ 独立串行阶段</span>
          </div>
        </template>
      </div>
    </div>

    <!-- 右侧分屏抽屉：节点详情 / 编辑 / Checklist / 状态推进 / 一键催办 / @评论 -->
    <a-drawer
      v-model:open="drawerOpen"
      :title="activeMilestone ? `节点详情 · ${activeMilestone.name}` : '节点详情'"
      width="560"
      destroy-on-close
    >
      <template v-if="activeMilestone">
        <div class="drawer-actions-bar">
          <a-space wrap>
            <a-select
              :value="activeMilestone.raw_status || activeMilestone.status"
              size="small"
              style="width: 120px"
              :disabled="!canEditActiveStatus()"
              @change="(val: any) => updateActiveStatus(String(val))"
            >
              <a-select-option value="pending">待开始</a-select-option>
              <a-select-option value="in_progress">进行中</a-select-option>
              <a-select-option value="completed">已完成</a-select-option>
              <a-select-option value="delayed">已延期</a-select-option>
            </a-select>
            <a-button v-if="canManage && !editingMs" size="small" @click="startEditActiveMs">
              <template #icon><EditOutlined /></template>编辑属性
            </a-button>
            <a-tooltip v-if="canManage" title="在计划列表中上移一位">
              <a-button size="small" @click="moveMilestoneStep(activeMilestone, -1)">
                <template #icon><ArrowUpOutlined /></template>
              </a-button>
            </a-tooltip>
            <a-tooltip v-if="canManage" title="在计划列表中下移一位">
              <a-button size="small" @click="moveMilestoneStep(activeMilestone, 1)">
                <template #icon><ArrowDownOutlined /></template>
              </a-button>
            </a-tooltip>
            <a-button v-if="canManage" size="small" @click="openCreateMilestoneModal(activeMilestone)">
              <template #icon><PlusOutlined /></template>在此后插节点
            </a-button>
            <a-button
              v-if="!isFrozen && canCollaborate !== false && activeMilestone.status !== 'completed' && activeMilestone.owner_id"
              size="small"
              @click="handleNudge(activeMilestone)"
            >
              <template #icon><BellOutlined /></template>飞书催办负责人
            </a-button>
            <a-button v-if="canManage" size="small" danger @click="handleDeleteMilestone(activeMilestone)">
              删除节点
            </a-button>
          </a-space>
        </div>

        <div v-if="editingMs && canManage" class="ms-edit-box">
          <a-form layout="vertical" size="small">
            <a-form-item label="节点名称" required>
              <a-input v-model:value="editMsForm.name" />
            </a-form-item>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px">
              <a-form-item label="阶段类型">
                <a-select v-model:value="editMsForm.stage_type">
                  <a-select-option value="kickoff">立项启动</a-select-option>
                  <a-select-option value="prd_review">需求评审</a-select-option>
                  <a-select-option value="tech_design">技术方案</a-select-option>
                  <a-select-option value="dev">研发实施</a-select-option>
                  <a-select-option value="submit_test">联调提测</a-select-option>
                  <a-select-option value="qa_regression">回归测试</a-select-option>
                  <a-select-option value="freeze">封板验收</a-select-option>
                  <a-select-option value="release">正式发布</a-select-option>
                  <a-select-option value="custom">自定义节点</a-select-option>
                </a-select>
              </a-form-item>
              <a-form-item label="节点负责人">
                <a-select v-model:value="editMsForm.owner_id" allow-clear show-search option-filter-prop="label">
                  <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                    {{ u.full_name || u.username }}
                  </a-select-option>
                </a-select>
              </a-form-item>
              <a-form-item label="计划开始日期">
                <a-input v-model:value="editMsForm.planned_start" type="date" />
              </a-form-item>
              <a-form-item label="计划结束日期">
                <a-input v-model:value="editMsForm.planned_end" type="date" />
              </a-form-item>
              <a-form-item label="关联版本">
                <a-select v-model:value="editMsForm.version_id" allow-clear placeholder="不关联">
                  <a-select-option v-for="v in plan?.versions || []" :key="v.id" :value="v.id">
                    {{ v.version_number }} ({{ v.version_name }})
                  </a-select-option>
                </a-select>
              </a-form-item>
              <a-form-item label="并行泳道分组">
                <a-input v-model:value="editMsForm.parallel_group" placeholder="可选" />
              </a-form-item>
              <a-form-item label="预估工作量 (h)">
                <a-input-number v-model:value="editMsForm.planned_hours" :min="0" :step="4" placeholder="如 24h" style="width: 100%" />
              </a-form-item>
            </div>
            <a-form-item
              v-if="activeMilestone.baseline_end && editMsForm.planned_end && dayjs(editMsForm.planned_end).isAfter(dayjs(activeMilestone.baseline_end))"
              label="超基线排期变更原因（必填）"
              required
            >
              <a-input v-model:value="editMsForm.schedule_change_reason" :placeholder="`晚于基线 ${activeMilestone.baseline_end}，请填写原因`" />
            </a-form-item>
            <a-form-item label="节点说明">
              <a-textarea v-model:value="editMsForm.description" :rows="2" />
            </a-form-item>
            <a-space>
              <a-button type="primary" size="small" :loading="savingMsEdit" @click="saveActiveMsEdit">保存节点</a-button>
              <a-button size="small" @click="editingMs = false">取消</a-button>
            </a-space>
          </a-form>
        </div>

        <a-descriptions v-else :column="2" size="small" bordered style="margin-bottom: 16px">
          <a-descriptions-item label="阶段类型">{{ stageLabel(activeMilestone.stage_type) }}</a-descriptions-item>
          <a-descriptions-item label="节点负责人">{{ activeMilestone.owner_name || '未指定' }}</a-descriptions-item>
          <a-descriptions-item label="计划排期">{{ activeMilestone.planned_start || '-' }} ~ {{ activeMilestone.planned_end || '-' }}</a-descriptions-item>
          <a-descriptions-item label="锁定基线">
            <span v-if="activeMilestone.baseline_end"><LockOutlined /> {{ activeMilestone.baseline_end }}</span>
            <span v-else style="color: rgba(255,255,255,0.45)">未锁定</span>
          </a-descriptions-item>
          <a-descriptions-item label="实际时间">{{ activeMilestone.actual_start || '-' }} ~ {{ activeMilestone.actual_end || '进行中' }}</a-descriptions-item>
          <a-descriptions-item label="预估工作量">{{ activeMilestone.planned_hours ? `${activeMilestone.planned_hours} 小时` : '未设' }}</a-descriptions-item>
          <a-descriptions-item label="停留 / 逾期" :span="2">
            停留 {{ activeMilestone.stay_days }} 天
            <a-tag v-if="activeMilestone.delay_days > 0" color="red" style="margin-left: 4px">逾期 {{ activeMilestone.delay_days }} 天</a-tag>
            <span v-if="activeMilestone.linked_work_items" style="margin-left: 10px; color: #60a5fa; font-size: 12px">
              关联工作项：需求 {{ activeMilestone.linked_work_items.req_done }}/{{ activeMilestone.linked_work_items.req_total }} · 任务 {{ activeMilestone.linked_work_items.task_done }}/{{ activeMilestone.linked_work_items.task_total }}
            </span>
          </a-descriptions-item>
        </a-descriptions>

        <!-- 关联需求与研发/测试任务快挂卡片 -->
        <div v-if="isModuleEnabled('work_items')" class="section-block" style="margin-bottom: 14px; padding: 12px; border: 1px solid #303030; border-radius: 8px; background: rgba(255,255,255,0.03)">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px">
            <strong style="font-size: 13px; color: rgba(255,255,255,0.9)">
              关联工作项（需求 {{ msLinkedReqs.length }} · 研/测任务 {{ msLinkedTasks.length }}）
            </strong>
            <a-button type="link" size="small" style="padding: 0" @click="drawerOpen = false; emit('navigate-tab', 'work_items')">
              前往工作项台
            </a-button>
          </div>
          <div v-if="!msLinkedReqs.length && !msLinkedTasks.length" style="font-size: 12px; color: rgba(255,255,255,0.45)">
            暂未挂接具体需求或研发/测试任务（挂接后未绑测试轮次的节点将自动按关联工作项完成率推进进度）
          </div>
          <div v-else style="display: flex; flex-direction: column; gap: 4px; max-height: 150px; overflow-y: auto">
            <div v-for="rq in msLinkedReqs" :key="rq.id" class="chk-row" style="font-size: 12px">
              <span style="overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1">
                <a-tag size="small" color="cyan">{{ rq.req_code }}</a-tag>
                <a @click="drawerOpen = false; emit('open-work-item', 'requirement', rq.id)">{{ rq.title }}</a>
              </span>
              <a-space :size="4">
                <a-tag size="small">{{ rq.status }}</a-tag>
                <a-button v-if="!isFrozen && canCollaborate !== false" type="text" size="small" danger style="padding: 0 4px" @click="handleUnbindWorkItemFromMilestone('req', rq.id)">×</a-button>
              </a-space>
            </div>
            <div v-for="tk in msLinkedTasks" :key="tk.id" class="chk-row" style="font-size: 12px">
              <span style="overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1">
                <a-tag size="small" :color="tk.task_type === 'test' ? 'purple' : 'blue'">{{ tk.task_type === 'test' ? '测' : '研' }} · {{ tk.task_code }}</a-tag>
                <a @click="drawerOpen = false; emit('open-work-item', 'task', tk.id)">{{ tk.title }}</a>
              </span>
              <a-space :size="4">
                <a-tag size="small">{{ tk.status }}</a-tag>
                <a-button v-if="!isFrozen && canCollaborate !== false" type="text" size="small" danger style="padding: 0 4px" @click="handleUnbindWorkItemFromMilestone('task', tk.id)">×</a-button>
              </a-space>
            </div>
          </div>
          <div v-if="!isFrozen && canCollaborate !== false" style="display: flex; gap: 6px; margin-top: 6px">
            <a-select
              v-model:value="bindWiIds"
              mode="multiple"
              size="small"
              allow-clear
              show-search
              option-filter-prop="label"
              placeholder="+ 选择本项目需求或研发/测试任务挂接到此节点..."
              style="flex: 1"
            >
              <a-select-opt-group label="业务需求 (REQ)">
                <a-select-option
                  v-for="r in allProjReqs.filter((x) => x.milestone_id !== activeMilestone?.id)"
                  :key="'req:' + r.id"
                  :value="'req:' + r.id"
                  :label="`${r.req_code} ${r.title}`"
                >
                  [需求] {{ r.req_code }} · {{ r.title }}
                </a-select-option>
              </a-select-opt-group>
              <a-select-opt-group label="研发与测试任务 (TASK)">
                <a-select-option
                  v-for="t in allProjTasks.filter((x) => x.milestone_id !== activeMilestone?.id)"
                  :key="'task:' + t.id"
                  :value="'task:' + t.id"
                  :label="`${t.task_code} ${t.title}`"
                >
                  [{{ t.task_type === 'test' ? '测试' : '研发' }}] {{ t.task_code }} · {{ t.title }}
                </a-select-option>
              </a-select-opt-group>
            </a-select>
            <a-button size="small" type="primary" ghost :loading="bindingWi" :disabled="!bindWiIds.length" @click="handleBindWorkItemsToMilestone">
              挂接
            </a-button>
          </div>
        </div>

        <!-- 测试阶段节点规划 → 执行延迟实例化卡片 -->
        <div v-if="isTestStageMilestone(activeMilestone)" class="section-block" style="margin-bottom: 14px; padding: 12px; border: 1px solid rgba(59, 130, 246, 0.35); border-radius: 8px; background: rgba(37, 99, 235, 0.08)">
          <div style="display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 6px">
            <strong style="font-size: 13px; color: rgba(255,255,255,0.92)">
              <RocketOutlined style="color: #60a5fa; margin-right: 4px" />测试计划与执行轮次联动
            </strong>
            <a-tag v-if="activeMilestone.bound_test?.instantiated" color="cyan" style="margin: 0">
              已绑定执行轮次
            </a-tag>
            <a-tag v-else color="gold" style="margin: 0">
              待建测试计划{{ activeMilestone.planned_hours ? ` · 预估 ${activeMilestone.planned_hours}h` : '' }}
            </a-tag>
          </div>
          <template v-if="activeMilestone.bound_test?.instantiated">
            <div style="font-size: 12px; color: rgba(255,255,255,0.78); margin-bottom: 8px">
              当前关联：<strong>{{ activeMilestone.bound_test.test_plan_code || '计划' }}</strong>
              <span v-if="activeMilestone.bound_test.suite_name"> / {{ activeMilestone.bound_test.suite_name }}</span>
              · 共 {{ activeMilestone.bound_test.total_cases }} 条用例 · 执行率 <strong>{{ activeMilestone.bound_test.execution_rate }}%</strong> · 通过率 <strong>{{ activeMilestone.bound_test.pass_rate }}%</strong>
            </div>
            <a-space size="small" wrap>
              <a-button
                v-if="activeMilestone.bound_test.suite_id"
                type="primary"
                size="small"
                @click="router.push(`/testing/suites/${activeMilestone.bound_test.suite_id}?from_project=${projectId}&tab=plan`)"
              >
                进入本轮测试执行台
              </a-button>
              <a-button
                v-if="activeMilestone.bound_test.test_plan_id"
                size="small"
                @click="router.push(`/testing/plans/${activeMilestone.bound_test.test_plan_id}?from_project=${projectId}`)"
              >
                查看所属测试计划
              </a-button>
              <a-button
                v-if="!isFrozen && canCollaborate !== false"
                size="small"
                @click="openInstantiateModal(activeMilestone)"
              >
                换绑 / 新增下一轮
              </a-button>
            </a-space>
          </template>
          <template v-else>
            <div style="font-size: 12px; color: rgba(255,255,255,0.65); margin-bottom: 8px">
              立项期只需规划时间窗口与预估测试工时；到达提测/执行阶段点击下方按钮，1 秒生成或追加对应测试轮次并自动圈入需求关联用例。
            </div>
            <a-button
              v-if="!isFrozen && canCollaborate !== false"
              type="primary"
              size="small"
              @click="openInstantiateModal(activeMilestone)"
            >
              <template #icon><RocketOutlined /></template>⚡ 一键建测试计划 / 本轮执行
            </a-button>
          </template>
        </div>

        <div class="section-block">
          <div class="sec-title">
            <span>交付物检查清单（Checklist · {{ activeMilestone.progress_pct }}%）</span>
          </div>
          <div v-if="!activeMilestone.checklist_json?.length" style="color: rgba(255,255,255,0.45); font-size: 12px; margin-bottom: 8px">
            暂无检查项
          </div>
          <div v-for="chk in activeMilestone.checklist_json || []" :key="chk.id" class="chk-row">
            <a-checkbox
              :checked="Boolean(chk.done)"
              :disabled="!canEditActiveStatus()"
              @change="(e: any) => toggleChecklistItem(chk.id, e.target.checked)"
            >
              <span :class="{ 'chk-done': chk.done }">{{ chk.title }}</span>
            </a-checkbox>
            <span v-if="chk.checked_by" class="chk-by">{{ chk.checked_by }}</span>
          </div>
          <div v-if="canEditActiveStatus()" class="chk-add-bar">
            <a-input
              v-model:value="newChecklistTitle"
              size="small"
              placeholder="+ 添加交付物检查项，回车保存"
              @press-enter="appendChecklistItem"
            />
            <a-button size="small" @click="appendChecklistItem">添加</a-button>
          </div>
        </div>

        <a-divider style="margin: 14px 0" />
        <ProjectCommentList
          :project-id="projectId"
          entity-type="milestone"
          :entity-id="activeMilestone.id"
          :users="users"
          :disabled="isFrozen"
        />
      </template>
    </a-drawer>

    <!-- 新建里程碑弹窗 -->
    <a-modal
      v-model:open="createModalOpen"
      title="新建阶段里程碑节点"
      :confirm-loading="savingMilestone"
      width="560px"
      @ok="handleCreateMilestone"
    >
      <a-form layout="vertical">
        <a-form-item label="节点名称" required>
          <a-input v-model:value="newMsForm.name" placeholder="例如：多端联调提测 / 封板验收" />
        </a-form-item>
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px">
          <a-form-item label="阶段类型">
            <a-select v-model:value="newMsForm.stage_type">
              <a-select-option value="kickoff">立项启动</a-select-option>
              <a-select-option value="prd_review">需求评审</a-select-option>
              <a-select-option value="tech_design">技术方案</a-select-option>
              <a-select-option value="dev">研发实施</a-select-option>
              <a-select-option value="submit_test">联调提测</a-select-option>
              <a-select-option value="qa_regression">回归测试</a-select-option>
              <a-select-option value="freeze">封板验收</a-select-option>
              <a-select-option value="release">正式发布</a-select-option>
              <a-select-option value="custom">自定义节点</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="并行泳道分组（可选）">
            <a-input v-model:value="newMsForm.parallel_group" placeholder="如：多端并行研发" />
          </a-form-item>
          <a-form-item label="计划开始日期">
            <a-input v-model:value="newMsForm.planned_start" type="date" />
          </a-form-item>
          <a-form-item label="计划结束日期">
            <a-input v-model:value="newMsForm.planned_end" type="date" />
          </a-form-item>
          <a-form-item label="节点负责人">
            <a-select v-model:value="newMsForm.owner_id" show-search option-filter-prop="label" allow-clear placeholder="选择负责人">
              <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                {{ u.full_name || u.username }}
              </a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="关联版本">
            <a-select v-model:value="newMsForm.version_id" allow-clear placeholder="可选关联版本">
              <a-select-option v-for="v in plan?.versions || []" :key="v.id" :value="v.id">
                {{ v.version_number }} ({{ v.version_name }})
              </a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="预估工作量 (h，测试节点立项排期用)">
            <a-input-number v-model:value="newMsForm.planned_hours" :min="0" :step="4" placeholder="如：第一轮测试 32h" style="width: 100%" />
          </a-form-item>
          <a-form-item label="插入排序位置">
            <a-select v-model:value="newMsForm.insert_pos">
              <a-select-option value="end">追加到计划末尾（默认）</a-select-option>
              <a-select-option value="start">插入到最顶部（第 1 位）</a-select-option>
              <a-select-option v-for="m in plan?.tracks.project || []" :key="m.id" :value="m.id">
                插入到「{{ m.name }}」之后
              </a-select-option>
            </a-select>
          </a-form-item>
        </div>
        <a-form-item label="前置依赖节点（自动做 DAG 环检测）">
          <a-select v-model:value="newMsForm.depends_on_ids" mode="multiple" allow-clear placeholder="选择前置里程碑">
            <a-select-option v-for="m in plan?.tracks.project || []" :key="m.id" :value="m.id">
              {{ m.name }}
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="交付物检查清单（每行一条，可选）">
          <a-textarea v-model:value="newMsForm.checklist_text" :rows="3" placeholder="PRD 已评审签字&#10;自测准入单已通过" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 测试阶段节点延迟实例化弹窗 -->
    <a-modal
      v-model:open="instantiateModalOpen"
      title="从规划阶段节点实例化测试计划与执行轮次"
      width="560px"
      :confirm-loading="instantiatingTest"
      @ok="confirmInstantiateTest"
    >
      <a-form layout="vertical" size="small">
        <a-form-item label="实例化方式">
          <a-radio-group v-model:value="instantiateForm.mode">
            <a-radio value="auto">智能归入当前项目测试计划并新建本轮（无计划则自动新建）</a-radio>
            <a-radio value="new_plan">独立新建一套测试计划 + 第 1 轮</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item v-if="instantiateForm.mode === 'auto' && existingPlansForInst.length" label="指定所属测试计划（留空则自动匹配最新版本计划）">
          <a-select v-model:value="instantiateForm.plan_id" allow-clear placeholder="自动匹配">
            <a-select-option v-for="p in existingPlansForInst" :key="p.id" :value="p.id">
              {{ p.plan_code }} · {{ p.name }}
            </a-select-option>
          </a-select>
        </a-form-item>
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px">
          <a-form-item label="本轮执行名称" required>
            <a-input v-model:value="instantiateForm.name" placeholder="如：第一轮全量测试 / 第二轮回归" />
          </a-form-item>
          <a-form-item label="轮次性质">
            <a-select v-model:value="instantiateForm.suite_kind">
              <a-select-option value="smoke">冒烟测试</a-select-option>
              <a-select-option value="full">全量功能测试</a-select-option>
              <a-select-option value="regression">回归验证测试</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="覆盖测试端侧">
            <a-select v-model:value="instantiateForm.platforms" mode="multiple" placeholder="选择端侧">
              <a-select-option value="web">Web 前端</a-select-option>
              <a-select-option value="android">Android</a-select-option>
              <a-select-option value="ios">iOS</a-select-option>
              <a-select-option value="api">后端/API</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="本轮预估测试工时 (h)">
            <a-input-number v-model:value="instantiateForm.estimated_hours" :min="0" :step="4" style="width: 100%" />
          </a-form-item>
        </div>
        <a-form-item label="本轮测试范围 · 关联需求（自动将需求下已编写的有效用例带入本轮）">
          <a-select
            v-model:value="instantiateForm.requirement_ids"
            mode="multiple"
            allow-clear
            show-search
            option-filter-prop="label"
            placeholder="选择本轮需要覆盖验证的业务需求 REQ"
          >
            <a-select-option
              v-for="r in projectReqsForInst"
              :key="r.id"
              :value="r.id"
              :label="`${r.req_code} ${r.title}`"
            >
              {{ r.req_code }} · {{ r.title }} ({{ r.status }})
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 超基线调期原因强制弹窗 -->
    <a-modal
      v-model:open="reasonModalOpen"
      title="排期超出锁定基线 · 请填写变更原因"
      @ok="confirmOverBaselineReason"
      @cancel="pendingScheduleEdit = null"
    >
      <template v-if="pendingScheduleEdit">
        <a-alert
          type="warning"
          show-icon
          style="margin-bottom: 12px"
          :message="`节点【${pendingScheduleEdit.milestone.name}】新结束日 ${pendingScheduleEdit.planned_end} 晚于锁定基线 ${pendingScheduleEdit.milestone.baseline_end}，系统将记入变更审计流。`"
        />
        <a-textarea
          v-model:value="pendingScheduleEdit.reason"
          :rows="3"
          placeholder="请输入排期延期原因（例如：第三方接口联调阻塞 / 需求范围扩展）"
        />
      </template>
    </a-modal>
  </div>
</template>

<style scoped>
.master-gantt-root {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  gap: 10px;
}
.master-gantt-root.is-fullscreen {
  position: fixed;
  inset: 0;
  z-index: 900;
  background: #141414;
  padding: 16px;
}
.gantt-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 8px 12px;
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 10px;
}
.tb-left,
.tb-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.collision-banner {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 8px 14px;
  background: rgba(239, 68, 68, 0.14);
  border: 1px solid rgba(239, 68, 68, 0.4);
  border-radius: 8px;
  font-size: 13px;
  color: #fca5a5;
}
.cb-title {
  font-weight: 600;
}
.smart-empty {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 32px;
  background: #1f1f1f;
  border: 1px dashed #434343;
  border-radius: 12px;
}
.se-title {
  font-size: 16px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.92);
}
.se-sub {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.55);
  margin: 6px 0 20px;
}
.se-cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 12px;
  width: 100%;
  max-width: 960px;
}
.tpl-card {
  border: 1px solid #303030;
  border-radius: 10px;
  padding: 14px;
  background: #262626;
  cursor: pointer;
  transition: all 0.2s;
}
.tpl-card:hover {
  border-color: #1677ff;
  background: rgba(22, 119, 255, 0.12);
  transform: translateY(-2px);
}
.tpl-name {
  font-weight: 600;
  color: rgba(255, 255, 255, 0.92);
  margin-bottom: 6px;
}
.tpl-desc {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
  line-height: 1.5;
  margin-bottom: 8px;
}
.tpl-meta {
  font-size: 12px;
  color: #60a5fa;
  font-weight: 500;
}
.gantt-spin-fill {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.gantt-spin-fill :deep(.ant-spin-container) {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.gantt-shell {
  flex: 1;
  min-height: 360px;
  display: flex;
  border: 1px solid #303030;
  border-radius: 10px;
  overflow: hidden;
  background: #1f1f1f;
}
.gantt-left {
  width: 340px;
  min-width: 280px;
  border-right: 1px solid #303030;
  display: flex;
  flex-direction: column;
  background: #1f1f1f;
  z-index: 2;
}
.gl-header {
  height: 56px;
  padding: 0 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-weight: 600;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.85);
  background: #262626;
  border-bottom: 1px solid #303030;
  flex-shrink: 0;
}
.gl-head-sub {
  font-weight: 400;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.45);
}
.gl-body {
  flex: 1;
  overflow-y: auto;
}
.gl-row {
  height: 42px;
  padding: 0 10px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid #2b2b2b;
  cursor: pointer;
  color: rgba(255, 255, 255, 0.88);
  transition: background 0.15s, opacity 0.15s;
}
.gl-row:hover {
  background: rgba(255, 255, 255, 0.05);
}
.gl-row.is-group {
  background: #262626;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.92);
}
.gl-row.lvl-1 {
  padding-left: 20px;
}
.gl-row.lvl-2 {
  padding-left: 38px;
}
.gl-row.is-dimmed {
  opacity: 0.42;
}
.gl-row.is-dragging {
  opacity: 0.45;
  background: rgba(59, 130, 246, 0.14);
}
.gl-row.is-drop-target {
  border-top: 2px solid #3b82f6;
  background: rgba(59, 130, 246, 0.12);
}
.ms-drag-grip {
  cursor: grab;
  color: rgba(255, 255, 255, 0.32);
  font-size: 12px;
  display: inline-flex;
  align-items: center;
  margin-right: 2px;
  transition: color 0.15s;
}
.gl-row:hover .ms-drag-grip {
  color: #60a5fa;
}
.gl-title-wrap {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1;
}
.expand-btn {
  width: 16px;
  color: rgba(255, 255, 255, 0.55);
  display: inline-flex;
  justify-content: center;
}
.expand-spacer {
  width: 16px;
  display: inline-block;
}
.kind-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}
.kind-milestone {
  background: #3b82f6;
}
.kind-dev_item {
  background: #10b981;
}
.kind-test_plan,
.kind-test_round,
.kind-self_test {
  background: #a78bfa;
}
.kind-group {
  background: #94a3b8;
}
.gl-label {
  font-size: 13px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ro-tag {
  font-size: 10px;
  line-height: 16px;
  padding: 0 4px;
  margin: 0;
}
.quick-inst-tag {
  cursor: pointer;
  transition: transform 0.12s, opacity 0.12s;
}
.quick-inst-tag:hover {
  transform: scale(1.04);
  opacity: 0.92;
}
.gl-meta-right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
  margin-left: 6px;
}
.owner-pill {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.55);
  max-width: 60px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.status-chip {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 10px;
  font-weight: 500;
}

/* 右侧画布 */
.gantt-right {
  flex: 1;
  overflow: auto;
  position: relative;
  background: #181818;
}
.gr-canvas {
  position: relative;
  min-width: 100%;
}
.gr-header {
  position: sticky;
  top: 0;
  z-index: 5;
  background: #262626;
  border-bottom: 1px solid #303030;
}
.gr-months {
  display: flex;
  height: 28px;
  border-bottom: 1px solid #303030;
}
.gr-month-cell {
  font-size: 12px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.78);
  padding: 0 8px;
  display: flex;
  align-items: center;
  border-right: 1px solid #303030;
  white-space: nowrap;
  overflow: hidden;
}
.gr-days {
  display: flex;
  height: 28px;
}
.gr-day-cell {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.55);
  display: flex;
  align-items: center;
  justify-content: center;
  border-right: 1px solid #2b2b2b;
  flex-shrink: 0;
}
.gr-day-cell.is-weekend {
  background: rgba(255, 255, 255, 0.03);
  color: rgba(255, 255, 255, 0.35);
}
.gr-day-cell.is-today {
  background: rgba(239, 68, 68, 0.18);
  color: #f87171;
  font-weight: 700;
}
.gr-rows {
  position: relative;
}
.weekend-col {
  position: absolute;
  top: 0;
  bottom: 0;
  background: rgba(255, 255, 255, 0.025);
  pointer-events: none;
}
.today-line {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 2px;
  background: rgba(239, 68, 68, 0.8);
  z-index: 4;
  pointer-events: none;
}
.today-badge {
  position: absolute;
  top: 2px;
  left: -16px;
  background: #ef4444;
  color: #fff;
  font-size: 10px;
  padding: 0 5px;
  border-radius: 8px;
  white-space: nowrap;
}
.collision-zone {
  position: absolute;
  top: 0;
  bottom: 0;
  background: repeating-linear-gradient(
    -45deg,
    rgba(239, 68, 68, 0.12),
    rgba(239, 68, 68, 0.12) 6px,
    rgba(239, 68, 68, 0.22) 6px,
    rgba(239, 68, 68, 0.22) 12px
  );
  border-left: 1px dashed #ef4444;
  border-right: 1px dashed #ef4444;
  z-index: 1;
  pointer-events: none;
}
.dep-svg {
  position: absolute;
  inset: 0;
  z-index: 2;
  pointer-events: none;
}
.gr-row {
  height: 42px;
  border-bottom: 1px solid #262626;
  position: relative;
  z-index: 3;
}
.gr-row.is-group {
  background: rgba(255, 255, 255, 0.02);
}
.gr-row.is-drop-target {
  border-top: 2px solid #3b82f6;
  background: rgba(59, 130, 246, 0.12);
}
.gantt-bar.is-v-dragging {
  z-index: 35;
  opacity: 0.9;
  box-shadow: 0 8px 22px rgba(37, 99, 235, 0.55);
  cursor: ns-resize;
}
.gantt-bar {
  position: absolute;
  top: 8px;
  height: 24px;
  border-radius: 6px;
  cursor: pointer;
  display: flex;
  align-items: center;
  padding: 0 8px;
  font-size: 12px;
  user-select: none;
  transition: box-shadow 0.15s, opacity 0.15s;
}
.gantt-bar:hover {
  box-shadow: 0 3px 12px rgba(0, 0, 0, 0.45);
}
.gantt-bar.is-dimmed {
  opacity: 0.35;
}
.bar-pending {
  background: rgba(148, 163, 184, 0.18);
  border: 1px solid #64748b;
  color: rgba(255, 255, 255, 0.85);
}
.bar-active {
  background: rgba(37, 99, 235, 0.28);
  border: 1px solid #3b82f6;
  color: #dbeafe;
}
.bar-active .bar-progress-fill {
  background: rgba(59, 130, 246, 0.45);
}
.bar-done {
  background: #059669;
  border: 1px solid #10b981;
  color: #ffffff;
}
.bar-done .bar-progress-fill {
  background: rgba(255, 255, 255, 0.16);
}
.bar-delayed {
  background: rgba(239, 68, 68, 0.28);
  border: 1px solid #ef4444;
  color: #fecaca;
}
.bar-delayed .bar-progress-fill {
  background: rgba(239, 68, 68, 0.35);
}
.bar-testing {
  background: rgba(139, 92, 246, 0.25);
  border: 1px solid #8b5cf6;
  color: #ede9fe;
}
.bar-testing .bar-progress-fill {
  background: rgba(139, 92, 246, 0.4);
}
.bar-dev {
  background: rgba(16, 185, 129, 0.22);
  border: 1px solid #10b981;
  color: #d1fae5;
}
.bar-dev .bar-progress-fill {
  background: rgba(16, 185, 129, 0.38);
}
.bar-summary {
  height: 10px;
  top: 16px;
  background: #475569;
  border-radius: 4px;
  color: transparent;
}
.bar-progress-fill {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  border-radius: 5px;
  pointer-events: none;
}
.bar-text {
  position: relative;
  z-index: 1;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  font-weight: 500;
}
.bar-text em {
  font-style: normal;
  font-size: 11px;
  opacity: 0.85;
  margin-left: 4px;
}
.bar-overdue-tail {
  position: absolute;
  left: 100%;
  top: -1px;
  bottom: -1px;
  background: repeating-linear-gradient(
    -45deg,
    rgba(239, 68, 68, 0.28),
    rgba(239, 68, 68, 0.28) 4px,
    rgba(239, 68, 68, 0.52) 4px,
    rgba(239, 68, 68, 0.52) 8px
  );
  border-radius: 0 5px 5px 0;
  pointer-events: none;
}
.baseline-bar {
  position: absolute;
  top: 34px;
  height: 3px;
  border-bottom: 2px dashed rgba(255, 255, 255, 0.45);
  pointer-events: none;
}
.drag-handle {
  position: absolute;
  top: 0;
  bottom: 0;
  opacity: 0;
  transition: opacity 0.15s;
}
.gantt-bar:hover .drag-handle {
  opacity: 1;
}
.drag-handle.left {
  left: 0;
  width: 7px;
  cursor: ew-resize;
  background: rgba(96, 165, 250, 0.9);
  border-right: 1px solid rgba(255, 255, 255, 0.55);
  border-radius: 5px 0 0 5px;
  z-index: 3;
}
.drag-handle.right {
  right: 0;
  width: 7px;
  cursor: ew-resize;
  background: rgba(96, 165, 250, 0.9);
  border-left: 1px solid rgba(255, 255, 255, 0.55);
  border-radius: 0 5px 5px 0;
  z-index: 3;
}
.drag-handle.move {
  left: 8px;
  right: 8px;
  top: 0;
  bottom: 0;
  cursor: grab;
  z-index: 2;
}
.drag-handle.move:active {
  cursor: grabbing;
}
.bar-popover {
  min-width: 220px;
  font-size: 12px;
}
.bp-title {
  font-weight: 600;
  font-size: 13px;
  margin-bottom: 6px;
  color: rgba(255, 255, 255, 0.92);
}
.bp-row {
  margin-bottom: 3px;
  color: rgba(255, 255, 255, 0.72);
}
.bp-row.danger {
  color: #f87171;
  font-weight: 600;
}
.bp-tip {
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px dashed #434343;
  color: rgba(255, 255, 255, 0.5);
}

/* 飞书式 DAG 节点流 */
.dag-wrap {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.dag-hint-bar {
  padding: 6px 12px;
  border-radius: 8px;
  background: rgba(37, 99, 235, 0.1);
  border: 1px solid rgba(59, 130, 246, 0.3);
  font-size: 12px;
  color: rgba(255, 255, 255, 0.8);
}
.dag-board {
  flex: 1;
  min-height: 0;
  overflow: auto;
  display: flex;
  align-items: stretch;
  gap: 10px;
  padding: 6px 2px 16px;
}
.dag-col {
  width: 280px;
  min-width: 260px;
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 10px;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  align-self: flex-start;
  transition: border-color 0.15s, background 0.15s;
}
.dag-col.is-parallel {
  border-color: rgba(59, 130, 246, 0.45);
  background: linear-gradient(180deg, rgba(37, 99, 235, 0.08) 0%, #1f1f1f 40%);
}
.dag-col.is-drop-over {
  border: 2px dashed #3b82f6;
  background: rgba(59, 130, 246, 0.12);
}
.dag-col-head.is-draggable {
  cursor: grab;
}
.dag-card.is-card-dragging {
  opacity: 0.45;
}
.dag-parallel-drop-tip {
  text-align: center;
  padding: 6px;
  border-radius: 6px;
  border: 1px dashed rgba(96, 165, 250, 0.55);
  color: #93c5fd;
  font-size: 12px;
}
.dag-serial-slot {
  width: 44px;
  min-width: 44px;
  min-height: 160px;
  align-self: flex-start;
  border: 1.5px dashed rgba(148, 163, 184, 0.35);
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  writing-mode: vertical-rl;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
  transition: all 0.15s;
}
.dag-serial-slot.is-over {
  width: 64px;
  min-width: 64px;
  border-color: #10b981;
  background: rgba(16, 185, 129, 0.15);
  color: #6ee7b7;
  font-weight: 600;
}
.dag-col-head {
  display: flex;
  align-items: center;
  gap: 8px;
}
.dag-col-idx {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: #1677ff;
  color: #fff;
  font-size: 12px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.dag-col-title {
  font-weight: 600;
  font-size: 14px;
  color: rgba(255, 255, 255, 0.92);
}
.dag-cards {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.dag-card {
  background: #262626;
  border: 1px solid #303030;
  border-left: 4px solid #64748b;
  border-radius: 8px;
  padding: 12px;
  cursor: pointer;
  transition: all 0.15s;
}
.dag-card:hover {
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.35);
  transform: translateY(-1px);
  border-color: #434343;
}
.dag-card.st-completed {
  border-left-color: #10b981;
}
.dag-card.st-in_progress {
  border-left-color: #3b82f6;
}
.dag-card.st-delayed {
  border-left-color: #ef4444;
}
.dc-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
  margin-bottom: 6px;
}
.dc-name {
  font-weight: 600;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.92);
}
.dc-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-bottom: 6px;
}
.dc-meta {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.65);
  margin-top: 6px;
}
.text-danger {
  color: #f87171;
  font-weight: 600;
}
.dc-foot {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid #303030;
  font-size: 11px;
  color: rgba(255, 255, 255, 0.45);
}
.drawer-actions-bar {
  margin-bottom: 12px;
  display: flex;
  justify-content: space-between;
}
.ms-edit-box {
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid #303030;
  border-radius: 8px;
  padding: 12px;
  margin-bottom: 14px;
}
.section-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.sec-title {
  font-weight: 600;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.9);
}
.chk-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 6px 8px;
  background: rgba(255, 255, 255, 0.04);
  border-radius: 6px;
}
.chk-done {
  text-decoration: line-through;
  color: rgba(255, 255, 255, 0.4);
}
.chk-by {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.5);
}
.chk-add-bar {
  display: flex;
  gap: 6px;
  margin-top: 4px;
}
.unscheduled-bar-hint {
  position: absolute;
  top: 7px;
  height: 22px;
  line-height: 20px;
  padding: 0 9px;
  border-radius: 5px;
  border: 1px dashed rgba(148, 163, 184, 0.45);
  background: rgba(255, 255, 255, 0.03);
  color: rgba(255, 255, 255, 0.48);
  font-size: 11.5px;
  white-space: nowrap;
  cursor: pointer;
  transition: all 0.15s;
}
.unscheduled-bar-hint:hover {
  border-color: #60a5fa;
  color: #93c5fd;
  background: rgba(59, 130, 246, 0.12);
}
</style>
