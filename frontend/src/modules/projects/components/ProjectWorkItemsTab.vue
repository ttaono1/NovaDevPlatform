<script setup lang="ts">
/**
 * 项目工作台 · 工作项统一作战台（ProjectWorkItemsTab v2.4）
 *
 * 完整融合三类工作项：
 * 1. 需求 REQ：树形展开子任务 + 基线变更徽章 + 内联快建 + 一键多端拆分任务 + 多选批量排期/改态 + 详情抽屉(wi_comments)
 * 2. 研发任务 TASK：表格 / 拖拽敏捷看板双切 + 内联快建 + 多选批量排期/分配 + 详情抽屉(wi_comments)
 * 3. 缺陷 DTS：原地嵌入分屏连刷抽屉 + 极速提单弹窗
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  BranchesOutlined,
  DeleteOutlined,
  DownloadOutlined,
  ImportOutlined,
  PlusOutlined,
  ReloadOutlined,
  RocketOutlined,
  SearchOutlined,
} from '@ant-design/icons-vue'
import draggable from 'vuedraggable'
import dayjs from 'dayjs'
import {
  defectApi,
  defectConfigApi,
  type Defect,
  type DefectModule,
  type DefectSeverity,
  type DefectState,
} from '@/modules/work-items/defects/api/defectApi'
import DefectDetailContent from '@/modules/work-items/defects/components/DefectDetailContent.vue'
import DefectQuickCreateModal from '@/modules/work-items/defects/components/DefectQuickCreateModal.vue'
import RequirementDetailContent from '@/modules/work-items/requirements/components/RequirementDetailContent.vue'
import TaskDetailContent from '@/modules/work-items/tasks/components/TaskDetailContent.vue'
import {
  PLATFORM_TAG_OPTIONS,
  REQ_REVIEW_OPTIONS,
  REQ_STATUS_OPTIONS,
  TASK_STATUS_OPTIONS,
  TASK_TYPE_OPTIONS,
  requirementApi,
  taskApi,
  type WIRequirementItem,
  type WITaskItem,
} from '@/modules/work-items/api/reqTaskApi'
import { projectWorkspaceApi } from '@/modules/projects/api/projectApi'
import { tmPlanApi, tmSelfTestApi } from '@/api/testManagementApi'
import { isModuleEnabled } from '@/core/moduleRegistry'

const props = defineProps<{
  projectId: string
  project: any
  projects: any[]
  users: any[]
  canCollaborate?: boolean
  isFrozen?: boolean
  onlyMine?: boolean
  roleView?: 'overview' | 'dev' | 'qa' | 'exec'
  currentUserId?: string
}>()

const emit = defineEmits<{ (e: 'changed'): void }>()
const route = useRoute()
const router = useRouter()

const workItemsEnabled = computed(() => isModuleEnabled('work_items'))
const canEdit = computed(() => props.canCollaborate !== false && !props.isFrozen)
const subTab = ref<'requirements' | 'tasks' | 'defects'>('requirements')

// 项目内迭代、版本与里程碑下拉（用于排期与批量编排）
const sprints = ref<any[]>([])
const versions = ref<any[]>([])
const milestones = ref<any[]>([])
const projectPlans = ref<any[]>([])

// ==================== 1. 需求 REQ 状态 ====================
const reqLoading = ref(false)
const reqs = ref<WIRequirementItem[]>([])
const reqTotal = ref(0)
const reqKeyword = ref('')
const reqStatus = ref<string | undefined>(undefined)
const reqScopeOnly = ref(false)
const quickReqTitle = ref('')
const quickReqPriority = ref('P1')
const selectedReqIds = ref<string[]>([])
const batchReqSprintId = ref<string | undefined>(undefined)
const batchReqMilestoneId = ref<string | undefined>(undefined)
const batchReqStatus = ref<string | undefined>(undefined)
const quickSubTaskTitles = reactive<Record<string, string>>({})
const quickSubTaskTypes = reactive<Record<string, string>>({})
const quickSubTaskAssignees = reactive<Record<string, string | undefined>>({})

// 从全局未立项公共需求池一键引入弹窗
const poolModalOpen = ref(false)
const poolLoading = ref(false)
const importingPool = ref(false)
const poolReqs = ref<WIRequirementItem[]>([])
const selectedPoolReqIds = ref<string[]>([])
const poolTargetVersionId = ref<string | undefined>(undefined)
const poolTargetSprintId = ref<string | undefined>(undefined)
const poolTargetMilestoneId = ref<string | undefined>(undefined)
const kanbanQuickTitles = reactive<Record<string, string>>({
  todo: '',
  in_progress: '',
  in_review: '',
  done: '',
})

// 拆分任务弹窗
const splitOpen = ref(false)
const splitReq = ref<WIRequirementItem | null>(null)
const splitPlatforms = ref<string[]>(['backend', 'web', 'qa'])
const splitting = ref(false)

// 需求开发完成后一键发起自测提测弹窗
const selfTestModalOpen = ref(false)
const creatingSelfTest = ref(false)
const selfTestTargetReq = ref<WIRequirementItem | null>(null)
const selfTestForm = ref({
  name: '',
  plan_id: undefined as string | undefined,
  platform_type: 'web',
  build_ref: '',
  submit_note: '',
})

// ==================== 2. 研发/测试任务 TASK 状态 ====================
const taskLoading = ref(false)
const tasks = ref<WITaskItem[]>([])
const taskTotal = ref(0)
const taskView = ref<'table' | 'kanban'>('table')
const taskKeyword = ref('')
const taskStatus = ref<string | undefined>(undefined)
const taskTypeFilter = ref<string | undefined>(undefined)
const taskPlatform = ref<string | undefined>(undefined)
const quickTaskTitle = ref('')
const quickTaskType = ref<string>('dev')
const quickTaskPlatform = ref<string | undefined>('backend')
const selectedTaskIds = ref<string[]>([])
const batchTaskSprintId = ref<string | undefined>(undefined)
const batchTaskMilestoneId = ref<string | undefined>(undefined)
const batchTaskAssigneeId = ref<string | undefined>(undefined)

const KANBAN_COLS = [
  { key: 'todo', label: '待开始', color: '#64748b' },
  { key: 'in_progress', label: '进行中', color: '#2563eb' },
  { key: 'in_review', label: '评审/联调', color: '#7c3aed' },
  { key: 'done', label: '已完成', color: '#10b981' },
]
const kanbanBuckets = ref<Record<string, WITaskItem[]>>({
  todo: [],
  in_progress: [],
  in_review: [],
  done: [],
})

// ==================== 通用 REQ/TASK 统一双栏工作台抽屉（含返回导航栈） ====================
const wiDrawerOpen = ref(false)
const wiDrawerType = ref<'requirement' | 'task'>('requirement')
const activeReqId = ref('')
const activeTaskId = ref('')
const wiDrawerStack = ref<Array<{ type: 'requirement' | 'task'; id: string; label: string }>>([])
const exportingReqs = ref(false)
const expandedTaskKeys = ref<string[]>([])
const taskTreeCollapsed = ref(false)

// 项目内新建 L2/L3 子任务弹窗
const projSubModalOpen = ref(false)
const projSubParent = ref<WITaskItem | null>(null)
const projSubTitle = ref('')
const projSubHours = ref<number>(4)
const projSubAssigneeId = ref<string | undefined>(undefined)
const creatingProjSub = ref(false)

const reviewMap = Object.fromEntries(REQ_REVIEW_OPTIONS.map((o) => [o.value, o]))
const wiNavBackLabel = computed(() => {
  const top = wiDrawerStack.value[wiDrawerStack.value.length - 1]
  return top ? `返回 ${top.label}` : ''
})

// 项目内 3 级任务树组装
const taskTree = computed<WITaskItem[]>(() => {
  const map = new Map<string, WITaskItem & { children?: WITaskItem[] }>()
  for (const t of tasks.value) map.set(t.id, { ...t, children: undefined })
  const roots: WITaskItem[] = []
  for (const t of tasks.value) {
    const node = map.get(t.id)!
    if (t.parent_id && map.has(t.parent_id)) {
      const p = map.get(t.parent_id)!
      if (!p.children) p.children = []
      p.children.push(node)
    } else {
      roots.push(node)
    }
  }
  return roots
})

const expandableTaskIds = computed<string[]>(() => {
  const ids: string[] = []
  const walk = (nodes: WITaskItem[]) => {
    for (const n of nodes) {
      if (n.children && n.children.length > 0) {
        ids.push(n.id)
        walk(n.children)
      }
    }
  }
  walk(taskTree.value)
  return ids
})

function toggleProjTaskExpandAll() {
  if (expandedTaskKeys.value.length > 0) {
    taskTreeCollapsed.value = true
    expandedTaskKeys.value = []
  } else {
    taskTreeCollapsed.value = false
    expandedTaskKeys.value = [...expandableTaskIds.value]
  }
}

// ==================== 3. 缺陷 DTS 状态 ====================
const loading = ref(false)
const defects = ref<Defect[]>([])
const total = ref(0)
const keyword = ref('')
const statusFilter = ref<string | undefined>(undefined)
const severityFilter = ref<string | undefined>(undefined)
const excludeClosed = ref(true)
const modules = ref<DefectModule[]>([])
const states = ref<DefectState[]>([])
const severities = ref<DefectSeverity[]>([])
const detailOpen = ref(false)
const activeIdx = ref(-1)
const activeDefect = computed(() => (activeIdx.value >= 0 ? defects.value[activeIdx.value] || null : null))
const quickCreateOpen = ref(false)

const sprintNameMap = computed(() => {
  const m: Record<string, string> = {}
  for (const s of sprints.value) m[s.id] = s.name
  return m
})

function syncKanbanBuckets() {
  const next: Record<string, WITaskItem[]> = { todo: [], in_progress: [], in_review: [], done: [] }
  for (const t of tasks.value) {
    if (next[t.status]) next[t.status].push(t)
  }
  kanbanBuckets.value = next
}

async function loadMeta() {
  if (!props.projectId) return
  const [spRes, vList, msList, plRes] = await Promise.all([
    projectWorkspaceApi.listSprints(props.projectId).catch(() => ({ items: [], velocity: [] })),
    projectWorkspaceApi.listVersions(props.projectId).catch(() => []),
    projectWorkspaceApi.listMilestones(props.projectId).catch(() => []),
    isModuleEnabled('test_management')
      ? tmPlanApi.list({ project_id: props.projectId, limit: 50 }).catch(() => ({ items: [] }))
      : Promise.resolve({ items: [] }),
  ])
  sprints.value = spRes.items || []
  versions.value = vList || []
  milestones.value = msList || []
  projectPlans.value = plRes.items || []
}

async function loadReqs() {
  if (!workItemsEnabled.value || !props.projectId) return
  reqLoading.value = true
  try {
    const res = await requirementApi.list({
      project_id: props.projectId,
      status: reqStatus.value || undefined,
      scope_change_only: reqScopeOnly.value || undefined,
      owner_id: props.onlyMine && props.currentUserId ? props.currentUserId : undefined,
      keyword: reqKeyword.value.trim() || undefined,
      limit: 200,
    })
    reqs.value = res.items || []
    reqTotal.value = res.total || 0
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载需求失败')
  } finally {
    reqLoading.value = false
  }
}

async function loadTasks() {
  if (!workItemsEnabled.value || !props.projectId) return
  taskLoading.value = true
  try {
    const res = await taskApi.list({
      project_id: props.projectId,
      status: taskStatus.value || undefined,
      task_type: taskTypeFilter.value || undefined,
      platform_tag: taskPlatform.value || undefined,
      assignee_id: props.onlyMine && props.currentUserId ? props.currentUserId : undefined,
      keyword: taskKeyword.value.trim() || undefined,
      limit: 250,
    })
    tasks.value = res.items || []
    taskTotal.value = res.total || 0
    if (!taskTreeCollapsed.value) {
      expandedTaskKeys.value = [...expandableTaskIds.value]
    }
    syncKanbanBuckets()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载任务失败')
  } finally {
    taskLoading.value = false
  }
}

async function loadConfig() {
  if (!workItemsEnabled.value) return
  try {
    const [m, s, sev] = await Promise.all([
      defectConfigApi.getModules().catch(() => []),
      defectConfigApi.getStates().catch(() => []),
      defectConfigApi.getSeverities().catch(() => []),
    ])
    modules.value = m
    states.value = s
    severities.value = sev
  } catch {
    /* ignore */
  }
}

async function loadDefects() {
  if (!workItemsEnabled.value || !props.projectId) return
  loading.value = true
  try {
    const res = await defectApi.list({
      project_id: props.projectId,
      keyword: keyword.value.trim() || undefined,
      status: statusFilter.value || undefined,
      severity: severityFilter.value || undefined,
      assignee_id: props.onlyMine && props.currentUserId ? props.currentUserId : undefined,
      exclude_closed: excludeClosed.value,
      skip: 0,
      limit: 100,
    })
    defects.value = res.items || []
    total.value = res.total || 0
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载项目缺陷失败')
  } finally {
    loading.value = false
  }
}

async function loadAll() {
  await Promise.all([loadMeta(), loadReqs(), loadTasks(), loadDefects()])
}

// ==================== 需求操作 ====================
async function handleQuickCreateReq() {
  if (!quickReqTitle.value.trim()) return
  try {
    const c = await requirementApi.create({
      project_id: props.projectId,
      title: quickReqTitle.value.trim(),
      priority: quickReqPriority.value,
      status: 'ready',
    })
    quickReqTitle.value = ''
    message.success(c.is_scope_change ? `已创建 ${c.req_code}（基线后范围变更）` : `已创建 ${c.req_code}`)
    await loadReqs()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建需求失败')
  }
}

async function updateReqField(row: WIRequirementItem, patch: Record<string, any>) {
  try {
    await requirementApi.update(row.id, patch)
    Object.assign(row, patch)
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新失败')
  }
}

async function applyReqBatch() {
  if (!selectedReqIds.value.length) return
  if (batchReqSprintId.value === undefined && batchReqMilestoneId.value === undefined && !batchReqStatus.value) {
    message.warning('请先选择要批量修改的迭代、里程碑或状态')
    return
  }
  try {
    const payload: any = { ids: selectedReqIds.value }
    if (batchReqSprintId.value !== undefined) payload.sprint_id = batchReqSprintId.value || null
    if (batchReqMilestoneId.value !== undefined) payload.milestone_id = batchReqMilestoneId.value || null
    if (batchReqStatus.value) payload.status = batchReqStatus.value
    await requirementApi.batchUpdate(payload)
    message.success(`已批量更新 ${selectedReqIds.value.length} 条需求`)
    selectedReqIds.value = []
    batchReqSprintId.value = undefined
    batchReqMilestoneId.value = undefined
    batchReqStatus.value = undefined
    await loadReqs()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '批量更新失败')
  }
}

async function openPoolImportModal() {
  poolModalOpen.value = true
  poolLoading.value = true
  selectedPoolReqIds.value = []
  try {
    const res = await requirementApi.list({ unassigned_project: true, limit: 150 })
    poolReqs.value = res.items || []
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载公共需求池失败')
  } finally {
    poolLoading.value = false
  }
}

async function confirmImportPoolReqs() {
  if (!selectedPoolReqIds.value.length) {
    message.warning('请勾选要引入到本项目的预研/公共需求')
    return
  }
  importingPool.value = true
  try {
    const payload: any = {
      ids: selectedPoolReqIds.value,
      project_id: props.projectId,
    }
    if (poolTargetVersionId.value) payload.version_id = poolTargetVersionId.value
    if (poolTargetSprintId.value) payload.sprint_id = poolTargetSprintId.value
    if (poolTargetMilestoneId.value) payload.milestone_id = poolTargetMilestoneId.value
    await requirementApi.batchUpdate(payload)
    message.success(`已将 ${selectedPoolReqIds.value.length} 条公共池需求引入当前项目`)
    poolModalOpen.value = false
    await loadReqs()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '引入需求失败')
  } finally {
    importingPool.value = false
  }
}

async function handleQuickCreateSubTask(req: WIRequirementItem) {
  const title = (quickSubTaskTitles[req.id] || '').trim()
  if (!title) return
  const tType = quickSubTaskTypes[req.id] || (props.roleView === 'qa' ? 'test' : 'dev')
  const aid = quickSubTaskAssignees[req.id] || (tType === 'test' ? req.qa_owner_id : req.dev_owner_id) || null
  try {
    const created = await taskApi.create({
      project_id: props.projectId,
      requirement_id: req.id,
      sprint_id: req.sprint_id || null,
      version_id: req.version_id || null,
      milestone_id: req.milestone_id || null,
      task_type: tType,
      platform_tag: tType === 'test' ? 'qa' : undefined,
      assignee_id: aid,
      title,
      status: 'todo',
    })
    quickSubTaskTitles[req.id] = ''
    message.success(`已新增${tType === 'test' ? '测试' : '研发'}子任务 ${created.task_code}`)
    await Promise.all([loadReqs(), loadTasks()])
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建子任务失败')
  }
}

async function handleKanbanQuickCreate(colStatus: string) {
  const title = (kanbanQuickTitles[colStatus] || '').trim()
  if (!title) return
  try {
    const t = await taskApi.create({
      project_id: props.projectId,
      title,
      platform_tag: quickTaskPlatform.value,
      status: colStatus,
    })
    kanbanQuickTitles[colStatus] = ''
    message.success(`已创建 ${t.task_code}`)
    await loadTasks()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建任务失败')
  }
}

function openSplitModal(row: WIRequirementItem) {
  splitReq.value = row
  splitPlatforms.value = row.platform_tags?.length ? [...row.platform_tags] : ['backend', 'web']
  splitOpen.value = true
}

async function confirmSplitTasks() {
  if (!splitReq.value || !splitPlatforms.value.length) return
  splitting.value = true
  try {
    const res = await requirementApi.splitTasks(splitReq.value.id, { platforms: splitPlatforms.value })
    message.success(`已拆分 ${res.created_count} 个研发子任务`)
    splitOpen.value = false
    await Promise.all([loadReqs(), loadTasks()])
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '拆分失败')
  } finally {
    splitting.value = false
  }
}

function deleteReq(row: WIRequirementItem) {
  Modal.confirm({
    title: `删除需求 ${row.req_code}？`,
    okType: 'danger',
    onOk: async () => {
      await requirementApi.delete(row.id)
      message.success('已删除')
      await loadReqs()
      emit('changed')
    },
  })
}

function openLaunchSelfTest(row: WIRequirementItem) {
  selfTestTargetReq.value = row
  const firstPlat = (row.platform_tags || []).find((p) => ['web', 'android', 'ios', 'api'].includes(p)) || 'web'
  const activePlans = projectPlans.value.filter((p: any) => ['planned', 'in_progress'].includes(p.status))
  const verMatch = row.version_id
    ? activePlans.find((p: any) => (p.version_ids || []).includes(row.version_id))
    : undefined
  const defaultPlan = verMatch || activePlans[0] || projectPlans.value[0]
  selfTestForm.value = {
    name: `${row.req_code} ${row.title} · 研发自测提测`,
    plan_id: defaultPlan?.id || undefined,
    platform_type: firstPlat,
    build_ref: '',
    submit_note: '',
  }
  selfTestModalOpen.value = true
}

async function confirmLaunchSelfTest() {
  if (!selfTestTargetReq.value || !selfTestForm.value.name.trim()) return
  creatingSelfTest.value = true
  try {
    const req = selfTestTargetReq.value
    const created = await tmSelfTestApi.create({
      name: selfTestForm.value.name.trim(),
      project_id: props.projectId,
      plan_id: selfTestForm.value.plan_id || null,
      version_id: req.version_id || null,
      requirement_ids: [req.id],
      platform_type: selfTestForm.value.platform_type,
      build_ref: selfTestForm.value.build_ref.trim() || null,
      submit_note: selfTestForm.value.submit_note.trim() || null,
      assignee_ids: req.dev_owner_id ? [req.dev_owner_id] : props.currentUserId ? [props.currentUserId] : [],
      auto_include_req_cases: true,
    })
    selfTestModalOpen.value = false
    message.success(`已创建自测提测单 ${created.self_test_code}（自动带入关联用例）`)
    router.push(`/testing/self-tests/${created.id}?from_project=${props.projectId}`)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建自测单失败')
  } finally {
    creatingSelfTest.value = false
  }
}

// ==================== 任务操作 ====================
async function handleQuickCreateTask() {
  if (!quickTaskTitle.value.trim()) return
  try {
    const t = await taskApi.create({
      project_id: props.projectId,
      title: quickTaskTitle.value.trim(),
      task_type: quickTaskType.value || 'dev',
      platform_tag: quickTaskType.value === 'test' ? 'qa' : quickTaskPlatform.value,
      status: 'todo',
    })
    quickTaskTitle.value = ''
    message.success(`已创建 ${t.task_code}`)
    await loadTasks()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建任务失败')
  }
}

async function updateTaskField(row: WITaskItem, patch: Record<string, any>, parentReq?: WIRequirementItem) {
  try {
    const updated = await taskApi.update(row.id, patch)
    Object.assign(row, updated)
    if (updated.all_dev_tasks_done) {
      message.success('该需求下全部研发子任务已完成，可点击「提测」一键发起开发自测准入！')
      await loadReqs()
    } else if (parentReq) {
      await loadReqs()
    }
    syncKanbanBuckets()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新失败')
    await loadTasks()
  }
}

async function onKanbanDrop(targetStatus: string, evt: any) {
  if (!canEdit.value) {
    await loadTasks()
    return
  }
  const added = evt?.added?.element as WITaskItem | undefined
  if (!added || added.status === targetStatus) return
  await updateTaskField(added, { status: targetStatus })
}

async function applyTaskBatch() {
  if (!selectedTaskIds.value.length) return
  if (
    batchTaskSprintId.value === undefined &&
    batchTaskMilestoneId.value === undefined &&
    batchTaskAssigneeId.value === undefined
  ) {
    message.warning('请先选择要批量分配的迭代、里程碑或责任人')
    return
  }
  try {
    const payload: any = { ids: selectedTaskIds.value }
    if (batchTaskSprintId.value !== undefined) payload.sprint_id = batchTaskSprintId.value || null
    if (batchTaskMilestoneId.value !== undefined) payload.milestone_id = batchTaskMilestoneId.value || null
    if (batchTaskAssigneeId.value !== undefined) payload.assignee_id = batchTaskAssigneeId.value || null
    await taskApi.batchUpdate(payload)
    message.success(`已批量更新 ${selectedTaskIds.value.length} 条任务`)
    selectedTaskIds.value = []
    batchTaskSprintId.value = undefined
    batchTaskMilestoneId.value = undefined
    batchTaskAssigneeId.value = undefined
    await loadTasks()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '批量更新失败')
  }
}

function deleteTask(row: WITaskItem) {
  Modal.confirm({
    title: `删除任务 ${row.task_code}？`,
    okType: 'danger',
    onOk: async () => {
      await taskApi.delete(row.id)
      message.success('已删除')
      await Promise.all([loadTasks(), loadReqs()])
      emit('changed')
    },
  })
}

// ==================== 统一双栏工作台抽屉 ====================
function currentWiSnapshot() {
  if (!wiDrawerOpen.value) return null
  if (wiDrawerType.value === 'requirement' && activeReqId.value) {
    const found = reqs.value.find((r) => r.id === activeReqId.value)
    return { type: 'requirement' as const, id: activeReqId.value, label: found?.req_code || '上一需求' }
  }
  if (wiDrawerType.value === 'task' && activeTaskId.value) {
    const found = tasks.value.find((t) => t.id === activeTaskId.value)
    return { type: 'task' as const, id: activeTaskId.value, label: found?.task_code || '上一任务' }
  }
  return null
}

function openReqDrawer(row: WIRequirementItem | { id: string }, fromDrawerJump = false) {
  if (fromDrawerJump) {
    const snap = currentWiSnapshot()
    if (snap && !(snap.type === 'requirement' && snap.id === row.id)) {
      wiDrawerStack.value.push(snap)
    }
  } else {
    wiDrawerStack.value = []
  }
  wiDrawerType.value = 'requirement'
  activeReqId.value = row.id
  wiDrawerOpen.value = true
}

function openTaskDrawer(row: WITaskItem | { id: string }, fromDrawerJump = false) {
  if (fromDrawerJump) {
    const snap = currentWiSnapshot()
    if (snap && !(snap.type === 'task' && snap.id === row.id)) {
      wiDrawerStack.value.push(snap)
    }
  } else {
    wiDrawerStack.value = []
  }
  wiDrawerType.value = 'task'
  activeTaskId.value = row.id
  wiDrawerOpen.value = true
}

function popWiDrawerStack() {
  const prev = wiDrawerStack.value.pop()
  if (!prev) return
  if (prev.type === 'requirement') {
    wiDrawerType.value = 'requirement'
    activeReqId.value = prev.id
  } else {
    wiDrawerType.value = 'task'
    activeTaskId.value = prev.id
  }
}

function openProjAddSubModal(parent: WITaskItem) {
  projSubParent.value = parent
  projSubTitle.value = ''
  projSubHours.value = 4
  projSubAssigneeId.value = parent.assignee_id || undefined
  projSubModalOpen.value = true
}

async function confirmProjAddSubTask() {
  if (!projSubParent.value || !projSubTitle.value.trim()) {
    message.warning('请输入子任务标题')
    return
  }
  creatingProjSub.value = true
  try {
    const created = await taskApi.create({
      parent_id: projSubParent.value.id,
      project_id: props.projectId,
      title: projSubTitle.value.trim(),
      estimate_hours: projSubHours.value || 4,
      assignee_id: projSubAssigneeId.value || null,
    })
    message.success(`已新增 L${created.depth || 2} 子任务 ${created.task_code}`)
    projSubModalOpen.value = false
    await Promise.all([loadTasks(), loadReqs()])
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建子任务失败')
  } finally {
    creatingProjSub.value = false
  }
}

async function handleExportProjectReqs() {
  exportingReqs.value = true
  try {
    await requirementApi.exportExcel({
      project_id: props.projectId,
      status: reqStatus.value || undefined,
      scope_change_only: reqScopeOnly.value || undefined,
      keyword: reqKeyword.value.trim() || undefined,
    })
    message.success('项目需求 Excel 报表已开始下载')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '导出失败')
  } finally {
    exportingReqs.value = false
  }
}

async function onWiDrawerUpdated() {
  await Promise.all([loadReqs(), loadTasks()])
  emit('changed')
}

async function onWiDrawerDeleted() {
  wiDrawerOpen.value = false
  await Promise.all([loadReqs(), loadTasks()])
  emit('changed')
}

// ==================== 缺陷抽屉 ====================
function openDefectDrawer(idx: number) {
  activeIdx.value = idx
  detailOpen.value = true
}
function onDefectUpdated(updated: Defect) {
  const i = defects.value.findIndex((d) => d.id === updated.id)
  if (i >= 0) defects.value[i] = { ...defects.value[i], ...updated }
  emit('changed')
}
function onDefectDeleted(id: string) {
  defects.value = defects.value.filter((d) => d.id !== id)
  detailOpen.value = false
  emit('changed')
}
async function getProjectVersions(pid: string) {
  return projectWorkspaceApi.listVersions(pid)
}

const defectColumns = [
  { title: '编号', dataIndex: 'defect_num', width: 115 },
  { title: '标题', dataIndex: 'title', ellipsis: true },
  { title: '严重程度', dataIndex: 'severity', width: 95 },
  { title: '状态', dataIndex: 'status', width: 110 },
  { title: '当前处理人', key: 'assignees', width: 140 },
  { title: '更新时间', dataIndex: 'updated_at', width: 140 },
]

async function handleDeepLinkQuery() {
  const qSub = route.query.sub ? String(route.query.sub) : ''
  if (qSub && ['requirements', 'tasks', 'defects'].includes(qSub)) {
    subTab.value = qSub as any
  }
  if (route.query.req) {
    subTab.value = 'requirements'
    openReqDrawer({ id: String(route.query.req) })
  } else if (route.query.task) {
    subTab.value = 'tasks'
    openTaskDrawer({ id: String(route.query.task) })
  } else if (route.query.defect) {
    subTab.value = 'defects'
    const did = String(route.query.defect)
    let idx = defects.value.findIndex((d) => String(d.id) === did || d.defect_num === did)
    if (idx < 0) {
      try {
        const fetched = await defectApi.get(did)
        if (fetched) {
          defects.value = [fetched, ...defects.value]
          idx = 0
        }
      } catch {
        /* ignore */
      }
    }
    if (idx >= 0) openDefectDrawer(idx)
  }
}

watch(
  () => props.roleView,
  (rv) => {
    if (rv === 'dev') {
      quickTaskType.value = 'dev'
      if (taskTypeFilter.value === 'test') {
        taskTypeFilter.value = undefined
        loadTasks()
      }
    } else if (rv === 'qa') {
      quickTaskType.value = 'test'
      quickTaskPlatform.value = 'qa'
      if (subTab.value === 'tasks' && !taskTypeFilter.value) {
        taskTypeFilter.value = 'test'
        loadTasks()
      }
    }
  },
  { immediate: true }
)

watch(() => [props.projectId, props.onlyMine], loadAll)
watch(
  () => [route.query.sub, route.query.req, route.query.task, route.query.defect],
  () => {
    handleDeepLinkQuery()
  }
)
onMounted(async () => {
  await loadConfig()
  await loadAll()
  await handleDeepLinkQuery()
})

defineExpose({ reload: loadAll, openQuickCreate: () => { quickCreateOpen.value = true } })
</script>

<template>
  <div class="wi-tab-wrap">
    <a-alert v-if="!workItemsEnabled" type="info" show-icon message="工作项（work_items）模块未启用" />
    <template v-else>
      <div class="wi-toolbar">
        <div class="wt-left">
          <a-segmented
            v-model:value="subTab"
            :options="[
              { label: `需求 REQ (${reqTotal})`, value: 'requirements' },
              { label: `研发与测试任务 TASK (${taskTotal})`, value: 'tasks' },
              { label: `缺陷 DTS (${total})`, value: 'defects' },
            ]"
          />
        </div>

        <!-- 需求工具栏 -->
        <div v-if="subTab === 'requirements'" class="wt-right">
          <a-input v-model:value="reqKeyword" size="small" allow-clear placeholder="搜索需求" style="width: 150px" @press-enter="loadReqs" @change="() => !reqKeyword && loadReqs()">
            <template #prefix><SearchOutlined /></template>
          </a-input>
          <a-select v-model:value="reqStatus" size="small" allow-clear placeholder="状态" style="width: 100px" @change="loadReqs">
            <a-select-option v-for="s in REQ_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
          </a-select>
          <a-checkbox v-model:checked="reqScopeOnly" @change="loadReqs">仅基线变更</a-checkbox>
          <a-button size="small" :loading="exportingReqs" @click="handleExportProjectReqs">
            <template #icon><DownloadOutlined /></template>导出 Excel
          </a-button>
          <a-button v-if="canEdit" size="small" @click="openPoolImportModal">
            <template #icon><ImportOutlined /></template>从公共需求池引入
          </a-button>
          <a-button size="small" @click="loadReqs"><ReloadOutlined /></a-button>
        </div>

        <!-- 任务工具栏 -->
        <div v-else-if="subTab === 'tasks'" class="wt-right">
          <a-segmented v-model:value="taskView" size="small" :options="[{ label: '3级树表', value: 'table' }, { label: '看板', value: 'kanban' }]" />
          <a-button v-if="taskView === 'table' && expandableTaskIds.length > 0" size="small" @click="toggleProjTaskExpandAll">
            {{ expandedTaskKeys.length > 0 ? '折叠全部' : '展开全部' }}
          </a-button>
          <a-select v-model:value="taskTypeFilter" size="small" allow-clear placeholder="任务类型" style="width: 105px" :options="TASK_TYPE_OPTIONS" @change="loadTasks" />
          <a-select v-model:value="taskPlatform" size="small" allow-clear placeholder="端侧" style="width: 95px" :options="PLATFORM_TAG_OPTIONS" @change="loadTasks" />
          <a-select v-model:value="taskStatus" size="small" allow-clear placeholder="状态" style="width: 100px" @change="loadTasks">
            <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
          </a-select>
          <a-input v-model:value="taskKeyword" size="small" allow-clear placeholder="搜索任务" style="width: 140px" @press-enter="loadTasks" @change="() => !taskKeyword && loadTasks()" />
          <a-button size="small" @click="loadTasks"><ReloadOutlined /></a-button>
        </div>

        <!-- 缺陷工具栏 -->
        <div v-else class="wt-right">
          <a-input v-model:value="keyword" size="small" placeholder="搜索标题/编号" allow-clear style="width: 160px" @press-enter="loadDefects" @change="() => !keyword && loadDefects()">
            <template #prefix><SearchOutlined /></template>
          </a-input>
          <a-select v-model:value="severityFilter" size="small" allow-clear placeholder="严重程度" style="width: 95px" @change="loadDefects">
            <a-select-option v-for="s in severities" :key="s.id" :value="s.name">{{ s.name }}</a-select-option>
          </a-select>
          <a-select v-model:value="statusFilter" size="small" allow-clear placeholder="状态" style="width: 105px" @change="loadDefects">
            <a-select-option v-for="st in states" :key="st.id" :value="st.name">{{ st.name }}</a-select-option>
          </a-select>
          <a-checkbox v-model:checked="excludeClosed" @change="loadDefects">仅未关</a-checkbox>
          <a-button size="small" @click="loadDefects"><ReloadOutlined /></a-button>
          <a-button v-if="canEdit" type="primary" size="small" @click="quickCreateOpen = true">
            <template #icon><PlusOutlined /></template>极速提缺陷
          </a-button>
        </div>
      </div>

      <!-- ===================== 1. 需求树形表 ===================== -->
      <template v-if="subTab === 'requirements'">
        <div v-if="canEdit" class="inline-add">
          <a-select v-model:value="quickReqPriority" size="small" style="width: 74px">
            <a-select-option value="P0">P0</a-select-option>
            <a-select-option value="P1">P1</a-select-option>
            <a-select-option value="P2">P2</a-select-option>
            <a-select-option value="P3">P3</a-select-option>
          </a-select>
          <a-input
            v-model:value="quickReqTitle"
            size="small"
            placeholder="输入需求标题按 Enter 原地快建（基线锁定后自动标为范围变更）"
            style="flex: 1"
            @press-enter="handleQuickCreateReq"
          />
          <a-button type="primary" size="small" @click="handleQuickCreateReq">
            <template #icon><PlusOutlined /></template>快建需求
          </a-button>
        </div>

        <div v-if="canEdit && selectedReqIds.length" class="batch-bar">
          <span>已选 {{ selectedReqIds.length }} 条需求：</span>
          <a-select v-model:value="batchReqSprintId" size="small" allow-clear placeholder="移入迭代" style="width: 150px">
            <a-select-option value="">移回需求池</a-select-option>
            <a-select-option v-for="sp in sprints" :key="sp.id" :value="sp.id">{{ sp.name }}</a-select-option>
          </a-select>
          <a-select v-model:value="batchReqMilestoneId" size="small" allow-clear placeholder="关联里程碑" style="width: 155px">
            <a-select-option value="">解除里程碑</a-select-option>
            <a-select-option v-for="ms in milestones" :key="ms.id" :value="ms.id">{{ ms.name }}</a-select-option>
          </a-select>
          <a-select v-model:value="batchReqStatus" size="small" allow-clear placeholder="批量改状态" style="width: 120px">
            <a-select-option v-for="s in REQ_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
          </a-select>
          <a-button type="primary" size="small" @click="applyReqBatch">执行批量更新</a-button>
          <a-button size="small" @click="selectedReqIds = []">取消</a-button>
        </div>

        <a-table
          :data-source="reqs"
          :loading="reqLoading"
          row-key="id"
          size="small"
          :row-selection="canEdit ? { selectedRowKeys: selectedReqIds, onChange: (keys: any[]) => { selectedReqIds = keys.map(String) } } : undefined"
          :pagination="{ pageSize: 20 }"
        >
          <template #expandedRowRender="{ record }">
            <div class="expanded-tasks">
              <div v-if="!record.tasks_preview?.length" class="sub-muted-txt">
                暂无拆分任务，可在下方快建或点击右侧「拆任务」一键生成多端研发子任务
              </div>
              <div v-for="t in record.tasks_preview || []" :key="t.id" class="exp-task-line" :style="{ paddingLeft: `${((t.depth || 1) - 1) * 18}px` }">
                <a class="num-code" @click="openTaskDrawer(t)">{{ t.task_code }}</a>
                <span v-if="(t.depth || 1) > 1" class="proj-depth-tag">L{{ t.depth }}</span>
                <a-tag size="small" :color="t.task_type === 'test' ? 'purple' : 'blue'" style="margin: 0">
                  {{ t.task_type === 'test' ? '测试' : '研发' }}
                </a-tag>
                <a-tag v-if="t.platform_tag" size="small" style="margin: 0">{{ t.platform_tag }}</a-tag>
                <a-tag v-if="t.is_blocked" size="small" color="red" style="margin: 0">🚧 阻塞</a-tag>
                <span style="flex: 1">{{ t.title }}</span>
                <a-select :value="t.status" size="small" style="width: 100px" :disabled="!canEdit" @change="(v: any) => updateTaskField(t, { status: String(v) }, record)">
                  <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
                </a-select>
                <span style="width: 80px; color: rgba(255,255,255,0.55); font-size: 12px">{{ t.assignee?.full_name || t.assignee?.username || '未指派' }}</span>
              </div>
              <div v-if="canEdit" class="exp-sub-add">
                <a-select
                  :value="quickSubTaskTypes[record.id] || (roleView === 'qa' ? 'test' : 'dev')"
                  size="small"
                  style="width: 92px"
                  :options="TASK_TYPE_OPTIONS"
                  @change="(v: any) => { quickSubTaskTypes[record.id] = String(v) }"
                />
                <a-select
                  v-model:value="quickSubTaskAssignees[record.id]"
                  size="small"
                  allow-clear
                  show-search
                  option-filter-prop="label"
                  placeholder="责任人"
                  style="width: 112px"
                >
                  <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                    {{ u.full_name || u.username }}
                  </a-select-option>
                </a-select>
                <a-input
                  v-model:value="quickSubTaskTitles[record.id]"
                  size="small"
                  placeholder="+ 在此需求下快建研发或测试子任务，按 Enter 保存..."
                  style="flex: 1"
                  @press-enter="handleQuickCreateSubTask(record)"
                />
                <a-button size="small" @click="handleQuickCreateSubTask(record)">新增子任务</a-button>
              </div>
            </div>
          </template>
          <a-table-column title="编号" data-index="req_code" width="100">
            <template #default="{ record }">
              <a class="num-code" @click="openReqDrawer(record)">{{ record.req_code }}</a>
            </template>
          </a-table-column>
          <a-table-column title="需求标题" key="title">
            <template #default="{ record }">
              <a-space :size="4" wrap>
                <a-tag v-if="record.req_type === 'epic'" color="purple" style="margin: 0">Epic</a-tag>
                <a class="row-title" @click="openReqDrawer(record)">{{ record.title }}</a>
                <a-tag v-if="(record.change_count || 0) > 0" color="orange" style="margin: 0">v{{ record.spec_version }}</a-tag>
                <a-tag v-if="(record.pending_change_count || 0) > 0" color="red" style="margin: 0">待批CR</a-tag>
                <a-tag v-if="record.is_scope_change" color="volcano" style="margin: 0">基线变更</a-tag>
                <a-tag v-if="record.is_overdue" color="error" style="margin: 0">逾期</a-tag>
              </a-space>
            </template>
          </a-table-column>
          <a-table-column title="优先级" width="66">
            <template #default="{ record }">
              <a-tag :color="record.priority === 'P0' ? 'red' : record.priority === 'P1' ? 'orange' : 'blue'">{{ record.priority }}</a-tag>
            </template>
          </a-table-column>
          <a-table-column title="评审" width="84">
            <template #default="{ record }">
              <a-tag :color="reviewMap[record.review_status || 'pending']?.color || 'default'" style="margin: 0">
                {{ reviewMap[record.review_status || 'pending']?.label || '待评审' }}
              </a-tag>
            </template>
          </a-table-column>
          <a-table-column title="状态" width="115">
            <template #default="{ record }">
              <a-select :value="record.status" size="small" style="width: 102px" :disabled="!canEdit" @change="(v: any) => updateReqField(record, { status: String(v) })">
                <a-select-option v-for="s in REQ_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
              </a-select>
            </template>
          </a-table-column>
          <a-table-column title="所属迭代" width="130">
            <template #default="{ record }">
              <a-tag v-if="record.sprint_id" color="blue">{{ sprintNameMap[record.sprint_id] || '已排迭代' }}</a-tag>
              <span v-else class="sub-muted-txt">需求池</span>
            </template>
          </a-table-column>
          <a-table-column title="研发 / 测试进度" width="165">
            <template #default="{ record }">
              <a-space :size="4" wrap>
                <a-tag color="blue" style="margin: 0">
                  研 {{ record.dev_task_done ?? record.task_done }}/{{ record.dev_task_total ?? record.task_total }}
                </a-tag>
                <a-tag v-if="(record.qa_task_total || 0) > 0" color="purple" style="margin: 0">
                  测 {{ record.qa_task_done || 0 }}/{{ record.qa_task_total }}
                </a-tag>
                <a-tag v-if="record.open_defect_count > 0" color="red" style="margin: 0">
                  {{ record.open_defect_count }} Bug
                </a-tag>
              </a-space>
            </template>
          </a-table-column>
          <a-table-column title="预估工时" width="88">
            <template #default="{ record }">{{ record.tasks_hours_total > 0 ? record.tasks_hours_total : (record.estimate_hours ?? record.story_points ?? 0) }}h</template>
          </a-table-column>
          <a-table-column v-if="canEdit" title="操作" width="185">
            <template #default="{ record }">
              <a-space size="small">
                <a-button
                  v-if="(record.dev_task_total || 0) > 0 && record.dev_task_done === record.dev_task_total && ['ready', 'in_progress'].includes(record.status)"
                  type="primary"
                  ghost
                  size="small"
                  @click="openLaunchSelfTest(record)"
                >
                  <RocketOutlined /> 提测
                </a-button>
                <a-button type="link" size="small" style="padding: 0 2px" @click="openSplitModal(record)"><BranchesOutlined /> 拆任务</a-button>
                <a-button type="link" size="small" danger style="padding: 0 2px" @click="deleteReq(record)"><DeleteOutlined /></a-button>
              </a-space>
            </template>
          </a-table-column>
        </a-table>
      </template>

      <!-- ===================== 2. 研发/测试任务（表格 / 看板） ===================== -->
      <template v-else-if="subTab === 'tasks'">
        <div v-if="canEdit" class="inline-add">
          <a-select v-model:value="quickTaskType" size="small" style="width: 100px" :options="TASK_TYPE_OPTIONS" />
          <a-select v-model:value="quickTaskPlatform" size="small" style="width: 105px" :options="PLATFORM_TAG_OPTIONS" />
          <a-input v-model:value="quickTaskTitle" size="small" placeholder="输入研发开发任务或测试准备任务（如用例编写/环境准备）按 Enter 快建..." style="flex: 1" @press-enter="handleQuickCreateTask" />
          <a-button type="primary" size="small" @click="handleQuickCreateTask">
            <template #icon><PlusOutlined /></template>快建任务
          </a-button>
        </div>

        <div v-if="canEdit && selectedTaskIds.length && taskView === 'table'" class="batch-bar">
          <span>已选 {{ selectedTaskIds.length }} 条任务：</span>
          <a-select v-model:value="batchTaskSprintId" size="small" allow-clear placeholder="移入迭代" style="width: 150px">
            <a-select-option value="">移回需求池</a-select-option>
            <a-select-option v-for="sp in sprints" :key="sp.id" :value="sp.id">{{ sp.name }}</a-select-option>
          </a-select>
          <a-select v-model:value="batchTaskMilestoneId" size="small" allow-clear placeholder="关联里程碑" style="width: 155px">
            <a-select-option value="">解除里程碑</a-select-option>
            <a-select-option v-for="ms in milestones" :key="ms.id" :value="ms.id">{{ ms.name }}</a-select-option>
          </a-select>
          <a-select v-model:value="batchTaskAssigneeId" size="small" allow-clear placeholder="指派责任人" style="width: 140px">
            <a-select-option v-for="u in users" :key="u.id" :value="u.id">{{ u.full_name || u.username }}</a-select-option>
          </a-select>
          <a-button type="primary" size="small" @click="applyTaskBatch">批量更新</a-button>
          <a-button size="small" @click="selectedTaskIds = []">取消</a-button>
        </div>

        <a-table
          v-if="taskView === 'table'"
          v-model:expanded-row-keys="expandedTaskKeys"
          :data-source="taskTree"
          :loading="taskLoading"
          row-key="id"
          size="small"
          :row-selection="canEdit ? { selectedRowKeys: selectedTaskIds, onChange: (keys: any[]) => { selectedTaskIds = keys.map(String) } } : undefined"
          :pagination="{ pageSize: 20 }"
        >
          <a-table-column title="编号" data-index="task_code" width="130">
            <template #default="{ record }">
              <a class="num-code" @click="openTaskDrawer(record)">{{ record.task_code }}</a>
              <span v-if="(record.depth || 1) > 1" class="proj-depth-tag">L{{ record.depth }}</span>
            </template>
          </a-table-column>
          <a-table-column title="任务标题" key="title">
            <template #default="{ record }">
              <a-space :size="4" wrap>
                <a-tag v-if="record.is_blocked" color="red" style="margin: 0">🚧 阻塞</a-tag>
                <a class="row-title" @click="openTaskDrawer(record)">{{ record.title }}</a>
                <a-tag v-if="record.requirement_code" color="cyan" style="margin: 0; cursor: pointer" @click.stop="record.requirement_id && openReqDrawer({ id: record.requirement_id })">
                  {{ record.requirement_code }}
                </a-tag>
                <a-tag v-if="(record.subtask_total || 0) > 0" color="purple" style="margin: 0">
                  子 {{ record.subtask_done || 0 }}/{{ record.subtask_total }}
                </a-tag>
                <a-tag v-if="record.is_overdue" color="error" style="margin: 0">逾期</a-tag>
              </a-space>
            </template>
          </a-table-column>
          <a-table-column title="类型" width="88">
            <template #default="{ record }">
              <a-tag :color="record.task_type === 'test' ? 'purple' : record.task_type === 'design' ? 'cyan' : record.task_type === 'ops' ? 'orange' : 'blue'">
                {{ record.task_type === 'test' ? '测试' : record.task_type === 'design' ? '设计' : record.task_type === 'ops' ? '运维' : '研发' }}
              </a-tag>
            </template>
          </a-table-column>
          <a-table-column title="端侧" width="85">
            <template #default="{ record }"><a-tag v-if="record.platform_tag">{{ record.platform_tag }}</a-tag></template>
          </a-table-column>
          <a-table-column title="状态" width="115">
            <template #default="{ record }">
              <a-select :value="record.status" size="small" style="width: 102px" :disabled="!canEdit" @change="(v: any) => updateTaskField(record, { status: String(v) })">
                <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
              </a-select>
            </template>
          </a-table-column>
          <a-table-column title="责任人" width="125">
            <template #default="{ record }">
              <a-select
                :value="record.assignee_id || undefined"
                size="small"
                allow-clear
                placeholder="指派"
                style="width: 112px"
                :disabled="!canEdit"
                @change="(v: any) => updateTaskField(record, { assignee_id: v || null })"
              >
                <a-select-option v-for="u in users" :key="u.id" :value="u.id">{{ u.full_name || u.username }}</a-select-option>
              </a-select>
            </template>
          </a-table-column>
          <a-table-column title="工时" width="85">
            <template #default="{ record }">{{ record.estimate_hours ?? '-' }}h<span v-if="record.actual_hours != null" style="color: rgba(255,255,255,0.45)"> / 实{{ record.actual_hours }}h</span></template>
          </a-table-column>
          <a-table-column v-if="canEdit" title="操作" width="108">
            <template #default="{ record }">
              <a-space :size="2">
                <a-button v-if="(record.depth || 1) < 3" type="link" size="small" style="padding: 0 4px" @click="openProjAddSubModal(record)">+子任务</a-button>
                <a-button type="link" size="small" danger style="padding: 0 4px" @click="deleteTask(record)"><DeleteOutlined /></a-button>
              </a-space>
            </template>
          </a-table-column>
        </a-table>

        <!-- 看板模式 -->
        <div v-else class="proj-kanban">
          <div v-for="col in KANBAN_COLS" :key="col.key" class="kb-col">
            <div class="kb-head" :style="{ borderTopColor: col.color }">
              <span>{{ col.label }}</span>
              <a-badge :count="kanbanBuckets[col.key]?.length || 0" :number-style="{ backgroundColor: col.color }" />
            </div>
            <draggable
              v-model="kanbanBuckets[col.key]"
              group="proj-tasks-kb"
              item-key="id"
              class="kb-list"
              :disabled="!canEdit"
              @change="(e: any) => onKanbanDrop(col.key, e)"
            >
              <template #item="{ element }">
                <div class="kb-card" :class="{ 'proj-kb-blocked': element.is_blocked }" @click="openTaskDrawer(element)">
                  <div class="kbc-top">
                    <a-space :size="4">
                      <span class="num-code">{{ element.task_code }}</span>
                      <span v-if="(element.depth || 1) > 1" class="proj-depth-tag">L{{ element.depth }}</span>
                    </a-space>
                    <a-space :size="4">
                      <a-tag v-if="element.is_blocked" size="small" color="red" style="margin: 0">🚧 阻塞</a-tag>
                      <a-tag size="small" :color="element.task_type === 'test' ? 'purple' : 'blue'" style="margin: 0">
                        {{ element.task_type === 'test' ? '测试' : '研发' }}
                      </a-tag>
                      <a-tag v-if="element.platform_tag" size="small" style="margin: 0">{{ element.platform_tag }}</a-tag>
                    </a-space>
                  </div>
                  <div class="kbc-title">{{ element.title }}</div>
                  <div class="kbc-foot">
                    <span>{{ element.assignee?.full_name || element.assignee?.username || '未指派' }}</span>
                    <span>{{ element.estimate_hours ?? '-' }}h</span>
                  </div>
                </div>
              </template>
            </draggable>
            <div v-if="canEdit" class="kb-col-add">
              <a-input
                v-model:value="kanbanQuickTitles[col.key]"
                size="small"
                placeholder="+ 快速新增..."
                @press-enter="handleKanbanQuickCreate(col.key)"
              />
            </div>
          </div>
        </div>
      </template>

      <!-- ===================== 3. 缺陷列表 ===================== -->
      <template v-else>
        <a-table
          :columns="defectColumns"
          :data-source="defects"
          :loading="loading"
          row-key="id"
          size="small"
          :pagination="{ pageSize: 20, showTotal: (t: number) => `共 ${t} 条` }"
          :custom-row="(_record: any) => ({ onClick: () => openDefectDrawer(defects.findIndex((d) => d.id === _record.id)), style: { cursor: 'pointer' } })"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.dataIndex === 'defect_num'">
              <span class="num-code">{{ record.defect_num }}</span>
            </template>
            <template v-else-if="column.dataIndex === 'severity'">
              <a-tag :color="record.severity === 'P0' ? 'red' : record.severity === 'P1' ? 'orange' : 'blue'">
                {{ record.severity }}
              </a-tag>
            </template>
            <template v-else-if="column.dataIndex === 'status'">
              <a-tag>{{ record.status }}</a-tag>
            </template>
            <template v-else-if="column.key === 'assignees'">
              {{ (record.assignees || []).map((u: any) => u.full_name || u.username).join('、') || '-' }}
            </template>
            <template v-else-if="column.dataIndex === 'updated_at'">
              {{ record.updated_at ? dayjs(record.updated_at).format('MM-DD HH:mm') : '-' }}
            </template>
          </template>
        </a-table>
      </template>

      <!-- 一键拆分任务弹窗 -->
      <a-modal v-model:open="splitOpen" :title="`一键多端拆分任务 · ${splitReq?.req_code}`" :confirm-loading="splitting" @ok="confirmSplitTasks">
        <p style="color: #64748b; margin-bottom: 10px">自动继承当前需求所属版本/迭代并按端侧生成研发子任务与测试验证任务：</p>
        <a-checkbox-group v-model:value="splitPlatforms" :options="PLATFORM_TAG_OPTIONS" />
      </a-modal>

      <!-- 需求开发完成后一键发起自测提测弹窗 -->
      <a-modal
        v-model:open="selfTestModalOpen"
        title="发起研发自测准入单（自动流转提测并带入需求关联用例）"
        :confirm-loading="creatingSelfTest"
        @ok="confirmLaunchSelfTest"
      >
        <a-form layout="vertical" size="small">
          <a-form-item label="自测提测单名称" required>
            <a-input v-model:value="selfTestForm.name" />
          </a-form-item>
          <a-form-item label="关联测试计划（默认自动匹配当前活跃测试计划，同步通知测试负责人验收）">
            <a-select v-model:value="selfTestForm.plan_id" allow-clear placeholder="自动匹配活跃测试计划">
              <a-select-option v-for="p in projectPlans" :key="p.id" :value="p.id">
                {{ p.plan_code }} · {{ p.name }}
              </a-select-option>
            </a-select>
          </a-form-item>
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px">
            <a-form-item label="提测端侧">
              <a-select v-model:value="selfTestForm.platform_type">
                <a-select-option value="web">Web 前端</a-select-option>
                <a-select-option value="android">Android</a-select-option>
                <a-select-option value="ios">iOS</a-select-option>
                <a-select-option value="api">后端接口</a-select-option>
                <a-select-option value="mixed">多端联调</a-select-option>
              </a-select>
            </a-form-item>
            <a-form-item label="提测分支 / 包版本 / 构建号">
              <a-input v-model:value="selfTestForm.build_ref" placeholder="如 release/v2.5 或 APK 构建号" />
            </a-form-item>
          </div>
          <a-form-item label="提测说明与注意事项">
            <a-textarea v-model:value="selfTestForm.submit_note" :rows="2" placeholder="说明本次核心改动、配置项或测试重点关注点" />
          </a-form-item>
        </a-form>
      </a-modal>

      <!-- 需求 / 任务统一双栏工作台分屏抽屉（与全局需求池/任务中心 100% 一致，含返回导航栈） -->
      <a-drawer
        v-model:open="wiDrawerOpen"
        width="68%"
        :closable="false"
        :header-style="{ display: 'none' }"
        :body-style="{ padding: 0, height: '100%', overflow: 'hidden' }"
        destroy-on-close
        @close="wiDrawerStack = []"
      >
        <RequirementDetailContent
          v-if="wiDrawerOpen && wiDrawerType === 'requirement' && activeReqId"
          :requirement-id="activeReqId"
          mode="drawer"
          :readonly="!canEdit"
          :nav-back-label="wiNavBackLabel"
          @close="() => { wiDrawerOpen = false; wiDrawerStack = [] }"
          @nav-back="popWiDrawerStack"
          @open-fullscreen="(id: string) => router.push(`/requirements/${id}`)"
          @open-requirement="(id: string) => openReqDrawer({ id }, true)"
          @open-task="(id: string) => openTaskDrawer({ id }, true)"
          @updated="onWiDrawerUpdated"
          @deleted="onWiDrawerDeleted"
        />
        <TaskDetailContent
          v-else-if="wiDrawerOpen && wiDrawerType === 'task' && activeTaskId"
          :task-id="activeTaskId"
          mode="drawer"
          :readonly="!canEdit"
          :nav-back-label="wiNavBackLabel"
          @close="() => { wiDrawerOpen = false; wiDrawerStack = [] }"
          @nav-back="popWiDrawerStack"
          @open-fullscreen="(id: string) => router.push(`/tasks/${id}`)"
          @open-task="(id: string) => openTaskDrawer({ id }, true)"
          @open-requirement="(id: string) => openReqDrawer({ id }, true)"
          @updated="onWiDrawerUpdated"
          @deleted="onWiDrawerDeleted"
        />
      </a-drawer>

      <!-- 项目内新建 L2 / L3 子任务弹窗 -->
      <a-modal
        v-model:open="projSubModalOpen"
        :title="`为 ${projSubParent?.task_code} 新建 L${(projSubParent?.depth || 1) + 1} 子任务`"
        :confirm-loading="creatingProjSub"
        @ok="confirmProjAddSubTask"
      >
        <a-form layout="vertical" size="small">
          <a-form-item label="子任务标题" required>
            <a-input v-model:value="projSubTitle" placeholder="输入子任务标题..." @press-enter="confirmProjAddSubTask" />
          </a-form-item>
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px">
            <a-form-item label="责任人">
              <a-select v-model:value="projSubAssigneeId" allow-clear show-search option-filter-prop="label">
                <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
              </a-select>
            </a-form-item>
            <a-form-item label="预估工时 (h)">
              <a-input-number v-model:value="projSubHours" :min="0.5" :step="2" style="width: 100%" />
            </a-form-item>
          </div>
        </a-form>
      </a-modal>

      <!-- 缺陷原地分屏抽屉连刷 -->
      <a-drawer
        v-model:open="detailOpen"
        width="64%"
        :body-style="{ padding: 0, height: '100%', overflow: 'hidden' }"
        destroy-on-close
        :title="activeDefect ? `${activeDefect.defect_num} · ${activeDefect.title}` : '缺陷详情'"
      >
        <DefectDetailContent
          v-if="activeDefect"
          :defect-id="activeDefect.id"
          mode="drawer"
          :initial-row="activeDefect"
          :can-prev="activeIdx > 0"
          :can-next="activeIdx < defects.length - 1"
          :index-label="`${activeIdx + 1} / ${defects.length}`"
          @prev="activeIdx > 0 && activeIdx--"
          @next="activeIdx < defects.length - 1 && activeIdx++"
          @open-fullscreen="(id: string) => router.push(`/defects/${id}`)"
          @updated="onDefectUpdated"
          @deleted="onDefectDeleted"
        />
      </a-drawer>

      <!-- 从全局未立项公共需求池引入需求弹窗 -->
      <a-modal
        v-model:open="poolModalOpen"
        title="从全局未立项公共需求池认领引入本项目"
        width="640px"
        :confirm-loading="importingPool"
        @ok="confirmImportPoolReqs"
      >
        <div style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 8px; margin-bottom: 10px">
          <a-select v-model:value="poolTargetVersionId" size="small" allow-clear placeholder="可选：直接归入版本">
            <a-select-option v-for="v in versions" :key="v.id" :value="v.id">{{ v.version_number }}</a-select-option>
          </a-select>
          <a-select v-model:value="poolTargetSprintId" size="small" allow-clear placeholder="可选：直接排入迭代">
            <a-select-option v-for="sp in sprints" :key="sp.id" :value="sp.id">{{ sp.name }}</a-select-option>
          </a-select>
          <a-select v-model:value="poolTargetMilestoneId" size="small" allow-clear placeholder="可选：挂接里程碑节点">
            <a-select-option v-for="ms in milestones" :key="ms.id" :value="ms.id">{{ ms.name }}</a-select-option>
          </a-select>
        </div>
        <a-table
          :data-source="poolReqs"
          :loading="poolLoading"
          row-key="id"
          size="small"
          :pagination="{ pageSize: 8 }"
          :row-selection="{
            selectedRowKeys: selectedPoolReqIds,
            onChange: (keys: any[]) => { selectedPoolReqIds = keys.map(String) },
          }"
        >
          <a-table-column title="编号" data-index="req_code" width="90" />
          <a-table-column title="预研/未立项需求标题" data-index="title" />
          <a-table-column title="优先级" data-index="priority" width="70" />
          <a-table-column title="预估工时" width="80">
            <template #default="{ record }">{{ record.estimate_hours ?? record.story_points ?? 0 }}h</template>
          </a-table-column>
        </a-table>
      </a-modal>

      <!-- 缺陷极速提单弹窗 -->
      <DefectQuickCreateModal
        v-model:open="quickCreateOpen"
        :projects="projects"
        :modules="modules"
        :severities="severities"
        :states="states"
        :users="users"
        :default-project-id="projectId"
        :get-project-versions="getProjectVersions"
        @created="() => { loadDefects(); emit('changed') }"
      />
    </template>
  </div>
</template>

<style scoped>
.wi-tab-wrap {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.proj-depth-tag {
  font-size: 10px;
  padding: 0 4px;
  margin-left: 4px;
  border-radius: 3px;
  background: rgba(168, 85, 247, 0.2);
  color: #c084fc;
}
.proj-kb-blocked {
  border-color: rgba(239, 68, 68, 0.55) !important;
}
.wi-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.wt-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.inline-add {
  display: flex;
  gap: 8px;
  padding: 8px 10px;
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 8px;
}
.batch-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 12px;
  background: rgba(22, 119, 255, 0.14);
  border: 1px solid rgba(59, 130, 246, 0.4);
  border-radius: 8px;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.9);
}
.expanded-tasks {
  padding: 8px 12px;
  background: rgba(255, 255, 255, 0.03);
  border-radius: 6px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.exp-task-line {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
}
.exp-sub-add {
  display: flex;
  gap: 6px;
  margin-top: 4px;
}
.sub-muted-txt {
  color: rgba(255, 255, 255, 0.45);
  font-size: 12px;
}
.num-code {
  font-family: ui-monospace, monospace;
  font-weight: 600;
  color: #60a5fa;
}
.row-title {
  color: rgba(255, 255, 255, 0.9);
  font-weight: 500;
}
.row-title:hover {
  color: #60a5fa;
}
.proj-kanban {
  display: grid;
  grid-template-columns: repeat(4, minmax(230px, 1fr));
  gap: 10px;
  min-height: 460px;
  overflow-x: auto;
}
.kb-col {
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.kb-head {
  padding: 8px 12px;
  background: #262626;
  border-top: 3px solid #2563eb;
  border-bottom: 1px solid #303030;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.9);
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.kb-list {
  flex: 1;
  min-height: 280px;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.kb-card {
  background: #262626;
  border: 1px solid #303030;
  border-radius: 8px;
  padding: 9px;
  cursor: pointer;
  color: rgba(255, 255, 255, 0.88);
}
.kb-card:hover {
  border-color: #1677ff;
}
.kbc-top {
  display: flex;
  justify-content: space-between;
  margin-bottom: 4px;
}
.kbc-title {
  font-size: 13px;
  font-weight: 500;
  margin-bottom: 6px;
}
.kbc-foot {
  display: flex;
  justify-content: space-between;
  font-size: 11px;
  color: rgba(255, 255, 255, 0.5);
}
.kb-col-add {
  padding: 6px 8px;
  border-top: 1px solid #303030;
  background: #1f1f1f;
}
.cm-item {
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid #303030;
  padding: 8px 10px;
  border-radius: 8px;
  margin-bottom: 8px;
  color: rgba(255, 255, 255, 0.85);
}
.cm-meta {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
  margin-bottom: 4px;
}
</style>
