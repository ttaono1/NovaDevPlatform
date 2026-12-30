<script setup lang="ts">
/**
 * 全局研发与测试任务中心（/tasks · v3.2 极简高密度工作台）
 *
 * 核心设计：
 * - 两行清爽头部（标题+快捷胶囊+三视图切换+新建弹窗 / 高频筛选+更多浮层+工时汇总+折叠控制），消除 4 层工具栏挤压与嵌套黑框
 * - 3 级父子任务树（L1 -> L2 -> L3）异步加载自动展开，支持行内/弹窗快速拆子任务
 * - 标准「+ 新建任务」完整弹窗（可直选所属项目、关联需求、责任人、预估工时、排期）+ 按需展开一行快建
 * - P0/P1 左缘色条视觉分层 + 底部悬浮毛玻璃批量操作条（勾选不抖动表格）
 * - 高边界感无遮罩分屏抽屉（支持 J / K 连刷、C 键直达评论、Esc 关闭、跨实体返回栈）
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  DeleteOutlined,
  FilterOutlined,
  PlusOutlined,
  ReloadOutlined,
  SearchOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import draggable from 'vuedraggable'
import { isModuleEnabled } from '@/core/moduleRegistry'
import { projectWorkspaceApi } from '@/modules/projects/api/projectApi'
import { useProjectStore } from '@/stores/project'
import { useUserStore } from '@/stores/user'
import TaskDetailContent from '@/modules/work-items/tasks/components/TaskDetailContent.vue'
import RequirementDetailContent from '@/modules/work-items/requirements/components/RequirementDetailContent.vue'
import {
  PLATFORM_TAG_OPTIONS,
  TASK_STATUS_OPTIONS,
  TASK_TYPE_OPTIONS,
  requirementApi,
  taskApi,
  type WIRequirementItem,
  type WITaskItem,
} from '@/modules/work-items/api/reqTaskApi'

const route = useRoute()
const router = useRouter()
const projectStore = useProjectStore()
const userStore = useUserStore()

const loading = ref(false)
const items = ref<WITaskItem[]>([])
const total = ref(0)
const facets = ref<Record<string, number>>({})
const summary = ref<Record<string, number>>({})

const viewMode = ref<'table' | 'kanban' | 'lane'>('table')
const activeScope = ref<'all' | 'mine' | 'blocked' | 'overdue' | 'dev' | 'test'>('all')
const projectId = ref<string | undefined>(undefined)
const versionFilter = ref<string | undefined>(undefined)
const sprintFilter = ref<string | undefined>(undefined)
const filterVersions = ref<any[]>([])
const filterSprints = ref<any[]>([])
const projectSprintsCache = reactive<Record<string, any[]>>({})
const activeCell = ref<string | null>(null)
const pendingWorklogTask = ref<WITaskItem | null>(null)
const savingQuickWl = ref(false)
const statusFilter = ref<string | undefined>(undefined)
const priorityFilter = ref<string | undefined>(undefined)
const assigneeFilter = ref<string | undefined>(undefined)
const taskTypeFilter = ref<string | undefined>(undefined)
const platformFilter = ref<string | undefined>(undefined)
const sortBy = ref('created_desc')
const keyword = ref('')

// 按需展开的一行快建 + 标准完整新建弹窗
const showQuickBar = ref(false)
const quickProjectId = ref<string | undefined>(undefined)
const quickTaskType = ref<string>('dev')
const quickPlatform = ref<string | undefined>('backend')
const quickHours = ref<number>(8)
const quickTitle = ref('')
const quickInputRef = ref<any>(null)
const creating = ref(false)

const createModalOpen = ref(false)
const creatingModal = ref(false)
const modalProjectReqs = ref<WIRequirementItem[]>([])
const modalVersions = ref<any[]>([])
const modalSprints = ref<any[]>([])
const createScheduleHint = ref('')
const createForm = ref({
  project_id: undefined as string | undefined,
  requirement_id: undefined as string | undefined,
  version_id: undefined as string | undefined,
  sprint_id: undefined as string | undefined,
  title: '',
  task_type: 'dev',
  platform_tag: 'backend' as string | undefined,
  priority: 'P1',
  status: 'todo',
  assignee_id: undefined as string | undefined,
  estimate_hours: 8 as number | undefined,
  planned_start: '',
  planned_end: '',
  description: '',
})

// 行内快速新建子任务弹窗（L2 / L3）
const subModalOpen = ref(false)
const subParentTask = ref<WITaskItem | null>(null)
const subTitle = ref('')
const subHours = ref<number>(4)
const subAssigneeId = ref<string | undefined>(undefined)
const creatingSub = ref(false)

// 底部悬浮批量操作
const selectedIds = ref<string[]>([])
const batchProjectId = ref<string | undefined>(undefined)
const batchVersionId = ref<string | undefined>(undefined)
const batchSprintId = ref<string | undefined>(undefined)
const batchVersions = ref<any[]>([])
const batchSprints = ref<any[]>([])
const batchStatus = ref<string | undefined>(undefined)
const batchPriority = ref<string | undefined>(undefined)
const batchAssigneeId = ref<string | undefined>(undefined)
const batchBlocked = ref<string | undefined>(undefined)
const batchApplying = ref(false)

// 分屏抽屉与返回栈
const drawerOpen = ref(false)
const drawerEntity = ref<'task' | 'requirement'>('task')
const activeTaskId = ref('')
const activeReqId = ref('')
const drawerStack = ref<Array<{ type: 'task' | 'requirement'; id: string; label: string }>>([])
const taskDetailRef = ref<InstanceType<typeof TaskDetailContent> | null>(null)
const reqDetailRef = ref<InstanceType<typeof RequirementDetailContent> | null>(null)
const windowWidth = ref(typeof window !== 'undefined' ? window.innerWidth : 1440)
const drawerWidth = computed(() => Math.min(1120, Math.max(760, Math.round(windowWidth.value * 0.68))))
const navBackLabel = computed(() => {
  const top = drawerStack.value[drawerStack.value.length - 1]
  return top ? `返回 ${top.label}` : ''
})

// 受控展开行（3 级任务树异步加载后默认自动展开）
const expandedRowKeys = ref<string[]>([])
const manualCollapsedAll = ref(false)

const KANBAN_COLS = [
  { key: 'todo', label: '待开始', color: '#64748b' },
  { key: 'in_progress', label: '进行中', color: '#2563eb' },
  { key: 'in_review', label: '评审/联调', color: '#7c3aed' },
  { key: 'done', label: '已完成', color: '#10b981' },
]
const kanbanBuckets = ref<Record<string, WITaskItem[]>>({ todo: [], in_progress: [], in_review: [], done: [] })

const activeProjects = computed(() =>
  projectStore.projects.filter((p) => !['archived', 'terminated'].includes(String(p.status || '')))
)
const projMap = computed(() => {
  const m: Record<string, string> = {}
  for (const p of projectStore.projects) m[p.id] = p.name
  return m
})
const userNameMap = computed(() => {
  const m: Record<string, string> = {}
  for (const u of projectStore.users) m[u.id] = u.full_name || u.username
  return m
})
const sprintNameLookup = computed(() => {
  const m: Record<string, string> = {}
  for (const list of Object.values(projectSprintsCache)) {
    for (const sp of list || []) m[sp.id] = sp.name
  }
  return m
})

function taskStatusMeta(st: string) {
  return TASK_STATUS_OPTIONS.find((o) => o.value === st) || { value: st, label: st, color: 'default' }
}

async function ensureProjectSprints(pid?: string | null) {
  if (!pid || !isModuleEnabled('projects') || projectSprintsCache[pid]) return
  const res = await projectWorkspaceApi.listSprints(pid).catch(() => ({ items: [] }))
  projectSprintsCache[pid] = res.items || []
}

async function activateCell(row: WITaskItem, key: string) {
  if (row.can_edit === false) return
  if (key.endsWith(':sprint') && row.project_id) {
    await ensureProjectSprints(row.project_id)
  }
  activeCell.value = key
}

const vAutoDatePicker = {
  mounted(el: HTMLElement) {
    const input = (el.tagName === 'INPUT' ? el : el.querySelector('input')) as HTMLInputElement | null
    if (input) {
      input.focus()
      try {
        ;(input as any).showPicker?.()
      } catch {
        /* fallback */
      }
    }
  },
}

const moreFilterCount = computed(() => {
  let n = 0
  if (taskTypeFilter.value) n++
  if (platformFilter.value) n++
  if (sortBy.value !== 'created_desc') n++
  return n
})
const hasActiveFilters = computed(() =>
  Boolean(
    activeScope.value !== 'all' ||
      projectId.value ||
      versionFilter.value ||
      sprintFilter.value ||
      statusFilter.value ||
      priorityFilter.value ||
      assigneeFilter.value ||
      taskTypeFilter.value ||
      platformFilter.value ||
      keyword.value.trim() ||
      sortBy.value !== 'created_desc'
  )
)

// 组装 3 级父子任务树
const treeItems = computed<WITaskItem[]>(() => {
  const map = new Map<string, WITaskItem & { children?: WITaskItem[] }>()
  for (const t of items.value) map.set(t.id, { ...t, children: undefined })
  const roots: WITaskItem[] = []
  for (const t of items.value) {
    const node = map.get(t.id)!
    if (t.parent_id && map.has(t.parent_id)) {
      const parent = map.get(t.parent_id)!
      if (!parent.children) parent.children = []
      parent.children.push(node)
    } else {
      roots.push(node)
    }
  }
  return roots
})

const allExpandableIds = computed<string[]>(() => {
  const ids: string[] = []
  const walk = (nodes: WITaskItem[]) => {
    for (const n of nodes) {
      if (n.children && n.children.length > 0) {
        ids.push(n.id)
        walk(n.children)
      }
    }
  }
  walk(treeItems.value)
  return ids
})

function toggleExpandAll() {
  if (expandedRowKeys.value.length > 0) {
    manualCollapsedAll.value = true
    expandedRowKeys.value = []
  } else {
    manualCollapsedAll.value = false
    expandedRowKeys.value = [...allExpandableIds.value]
  }
}

// 按负责人负荷泳道（仅累加叶子任务工时，防父子双算）
const activeParentIdsInList = computed(() => {
  const s = new Set<string>()
  for (const t of items.value) {
    if (t.parent_id && t.status !== 'cancelled') s.add(t.parent_id)
  }
  return s
})

const assigneeLanes = computed(() => {
  const parentSet = activeParentIdsInList.value
  const groups = new Map<string, { key: string; name: string; tasks: WITaskItem[]; estHours: number; blocked: number }>()
  for (const t of items.value) {
    const key = t.assignee_id || '__unassigned__'
    const name = t.assignee?.full_name || t.assignee?.username || '未指派'
    if (!groups.has(key)) groups.set(key, { key, name, tasks: [], estHours: 0, blocked: 0 })
    const g = groups.get(key)!
    g.tasks.push(t)
    if (t.status !== 'cancelled' && !parentSet.has(t.id)) {
      g.estHours = Number((g.estHours + Number(t.estimate_hours || 0)).toFixed(1))
    }
    if (t.is_blocked && t.status !== 'cancelled') g.blocked += 1
  }
  return Array.from(groups.values()).sort((a, b) => b.estHours - a.estHours)
})

const flatVisibleTasks = computed<WITaskItem[]>(() => {
  const expSet = new Set(expandedRowKeys.value)
  const out: WITaskItem[] = []
  const walk = (nodes: WITaskItem[]) => {
    for (const n of nodes) {
      out.push(n)
      if (n.children && n.children.length > 0 && expSet.has(n.id)) {
        walk(n.children)
      }
    }
  }
  walk(treeItems.value)
  return out
})

const activeIdx = computed(() => flatVisibleTasks.value.findIndex((x) => x.id === activeTaskId.value))

function syncBuckets() {
  const next: Record<string, WITaskItem[]> = { todo: [], in_progress: [], in_review: [], done: [] }
  for (const t of items.value) {
    if (next[t.status]) next[t.status].push(t)
  }
  kanbanBuckets.value = next
}

async function fetchList() {
  loading.value = true
  try {
    const isUnassigned = projectId.value === '__unassigned__'
    const hasSpecificProj = !isUnassigned && Boolean(projectId.value)
    const res = await taskApi.list({
      project_id: hasSpecificProj ? projectId.value : undefined,
      unassigned_project: isUnassigned || undefined,
      version_id: hasSpecificProj && versionFilter.value ? versionFilter.value : undefined,
      sprint_id:
        hasSpecificProj && sprintFilter.value && sprintFilter.value !== '__backlog__'
          ? sprintFilter.value
          : undefined,
      unassigned_sprint: hasSpecificProj && sprintFilter.value === '__backlog__' ? true : undefined,
      mine_only: activeScope.value === 'mine' || undefined,
      is_blocked: activeScope.value === 'blocked' ? true : undefined,
      overdue_only: activeScope.value === 'overdue' || undefined,
      task_type: activeScope.value === 'dev' ? 'dev' : activeScope.value === 'test' ? 'test' : taskTypeFilter.value || undefined,
      status: statusFilter.value || undefined,
      priority: priorityFilter.value || undefined,
      platform_tag: platformFilter.value || undefined,
      assignee_id: assigneeFilter.value || undefined,
      sort_by: sortBy.value,
      keyword: keyword.value.trim() || undefined,
      limit: 300,
    })
    items.value = res.items || []
    total.value = res.total || 0
    facets.value = res.facets || {}
    summary.value = res.summary || {}
    if (!manualCollapsedAll.value) {
      expandedRowKeys.value = [...allExpandableIds.value]
    }
    syncBuckets()
    const pids = Array.from(new Set(items.value.filter((t) => t.sprint_id && t.project_id).map((t) => String(t.project_id))))
    pids.slice(0, 6).forEach((pid) => ensureProjectSprints(pid))
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载任务列表失败')
  } finally {
    loading.value = false
  }
}

async function onProjectFilterChange() {
  versionFilter.value = undefined
  sprintFilter.value = undefined
  if (projectId.value && projectId.value !== '__unassigned__') {
    quickProjectId.value = projectId.value
    if (isModuleEnabled('projects')) {
      const pid = projectId.value
      const [vList, spRes] = await Promise.all([
        projectWorkspaceApi.listVersions(pid).catch(() => []),
        projectWorkspaceApi.listSprints(pid).catch(() => ({ items: [] })),
      ])
      filterVersions.value = Array.isArray(vList) ? vList : []
      filterSprints.value = spRes.items || []
      projectSprintsCache[pid] = filterSprints.value
    }
  } else {
    filterVersions.value = []
    filterSprints.value = []
  }
  fetchList()
}

async function onBatchProjectChange(pid?: string) {
  batchVersionId.value = undefined
  batchSprintId.value = undefined
  if (pid && pid !== '__unassigned__' && isModuleEnabled('projects')) {
    const [vList, spRes] = await Promise.all([
      projectWorkspaceApi.listVersions(pid).catch(() => []),
      projectWorkspaceApi.listSprints(pid).catch(() => ({ items: [] })),
    ])
    batchVersions.value = Array.isArray(vList) ? vList : []
    batchSprints.value = spRes.items || []
    projectSprintsCache[pid] = batchSprints.value
  } else {
    batchVersions.value = []
    batchSprints.value = []
  }
}

function switchScope(sc: typeof activeScope.value) {
  activeScope.value = sc
  if (sc === 'dev' || sc === 'test') taskTypeFilter.value = undefined
  fetchList()
}

function resetFilters() {
  activeScope.value = 'all'
  projectId.value = undefined
  versionFilter.value = undefined
  sprintFilter.value = undefined
  filterVersions.value = []
  filterSprints.value = []
  statusFilter.value = undefined
  priorityFilter.value = undefined
  assigneeFilter.value = undefined
  taskTypeFilter.value = undefined
  platformFilter.value = undefined
  sortBy.value = 'created_desc'
  keyword.value = ''
  fetchList()
}

function onBatchSprintSelect(spId?: string) {
  if (!spId) return
  const sourceList = batchProjectId.value && batchProjectId.value !== '__unassigned__' ? batchSprints.value : filterSprints.value
  const sp = sourceList.find((x: any) => x.id === spId)
  if (sp?.version_id && !batchVersionId.value) {
    batchVersionId.value = sp.version_id
  }
}

async function loadModalProjectReqs(pid?: string) {
  const [reqRes, vList, spRes] = await Promise.all([
    requirementApi
      .list(pid ? { project_id: pid, include_tasks: false, limit: 150 } : { unassigned_project: true, include_tasks: false, limit: 150 })
      .catch(() => ({ items: [] })),
    pid && isModuleEnabled('projects') ? projectWorkspaceApi.listVersions(pid).catch(() => []) : Promise.resolve([]),
    pid && isModuleEnabled('projects') ? projectWorkspaceApi.listSprints(pid).catch(() => ({ items: [] })) : Promise.resolve({ items: [] }),
  ])
  modalProjectReqs.value = reqRes.items || []
  modalVersions.value = Array.isArray(vList) ? vList : []
  modalSprints.value = spRes.items || []
  if (pid && modalSprints.value.length) {
    projectSprintsCache[pid] = modalSprints.value
  }
}

function onCreateModalSprintChange(spId?: string) {
  createScheduleHint.value = ''
  if (!spId) return
  const sp = modalSprints.value.find((x: any) => x.id === spId)
  if (!sp) return
  let synced = false
  if (sp.version_id && !createForm.value.version_id) {
    createForm.value.version_id = sp.version_id
    synced = true
  }
  if (sp.start_date && !createForm.value.planned_start) {
    createForm.value.planned_start = sp.start_date
    synced = true
  }
  if (sp.end_date && !createForm.value.planned_end) {
    createForm.value.planned_end = sp.end_date
    synced = true
  }
  if (synced) {
    createScheduleHint.value = '✨ 已即时带入所选迭代的关联版本与起止排期，可按需微调'
  }
}

async function openCreateModal() {
  const defaultPid =
    projectId.value === '__unassigned__'
      ? undefined
      : projectId.value || activeProjects.value[0]?.id
  const matchFilteredProj = Boolean(defaultPid && defaultPid === projectId.value)
  const initSprintId =
    matchFilteredProj && sprintFilter.value && sprintFilter.value !== '__backlog__'
      ? sprintFilter.value
      : undefined
  const initVersionId = matchFilteredProj && versionFilter.value ? versionFilter.value : undefined
  const defaultType = activeScope.value === 'test' ? 'test' : 'dev'
  createScheduleHint.value = ''
  createForm.value = {
    project_id: defaultPid,
    requirement_id: undefined,
    version_id: initVersionId,
    sprint_id: initSprintId,
    title: '',
    task_type: defaultType,
    platform_tag: defaultType === 'test' ? 'qa' : 'backend',
    priority: 'P1',
    status: 'todo',
    assignee_id: userStore.userInfo?.id || undefined,
    estimate_hours: 8,
    planned_start: '',
    planned_end: '',
    description: '',
  }
  createModalOpen.value = true
  await loadModalProjectReqs(defaultPid)
  if (initSprintId) {
    onCreateModalSprintChange(initSprintId)
  }
}

async function onCreateModalProjectChange(pid?: string) {
  createForm.value.requirement_id = undefined
  createForm.value.version_id = undefined
  createForm.value.sprint_id = undefined
  createScheduleHint.value = ''
  await loadModalProjectReqs(pid)
}

async function submitCreateModal() {
  if (!createForm.value.title.trim()) {
    message.warning('请输入任务标题')
    return
  }
  creatingModal.value = true
  try {
    const created = await taskApi.create({
      project_id: createForm.value.project_id || null,
      requirement_id: createForm.value.requirement_id || null,
      version_id: createForm.value.project_id ? createForm.value.version_id || null : null,
      sprint_id: createForm.value.project_id ? createForm.value.sprint_id || null : null,
      title: createForm.value.title.trim(),
      task_type: createForm.value.task_type,
      platform_tag: createForm.value.platform_tag || null,
      priority: createForm.value.priority,
      status: createForm.value.status,
      assignee_id: createForm.value.assignee_id || null,
      estimate_hours: createForm.value.estimate_hours ?? null,
      planned_start: createForm.value.planned_start || null,
      planned_end: createForm.value.planned_end || null,
      description: createForm.value.description.trim() || null,
    })
    createModalOpen.value = false
    message.success(`已创建 ${created.task_code}`)
    await fetchList()
    openTaskDrawer(created.id)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建任务失败')
  } finally {
    creatingModal.value = false
  }
}

async function handleQuickCreate() {
  const title = quickTitle.value.trim()
  if (!title) {
    message.warning('请输入任务标题')
    return
  }
  const pid =
    quickProjectId.value === '__unassigned__'
      ? null
      : (quickProjectId.value ?? (projectId.value && projectId.value !== '__unassigned__' ? projectId.value : null))
  const matchActiveProj = Boolean(pid && pid === projectId.value)
  quickTitle.value = ''
  nextTick(() => quickInputRef.value?.focus?.())
  creating.value = true
  try {
    const t = await taskApi.create({
      project_id: pid || null,
      version_id: matchActiveProj && versionFilter.value ? versionFilter.value : undefined,
      sprint_id:
        matchActiveProj && sprintFilter.value && sprintFilter.value !== '__backlog__'
          ? sprintFilter.value
          : undefined,
      title,
      task_type: quickTaskType.value || 'dev',
      platform_tag: quickTaskType.value === 'test' ? 'qa' : quickPlatform.value,
      estimate_hours: quickHours.value || 8,
      status: 'todo',
    })
    message.success(`已创建 ${t.task_code}`)
    await fetchList()
  } catch (e: any) {
    quickTitle.value = title
    message.error(e?.response?.data?.detail || '创建任务失败')
  } finally {
    creating.value = false
  }
}

function openAddSubModal(parent: WITaskItem) {
  subParentTask.value = parent
  subTitle.value = ''
  subHours.value = 4
  subAssigneeId.value = parent.assignee_id || undefined
  subModalOpen.value = true
}

async function confirmAddSubTask() {
  if (!subParentTask.value || !subTitle.value.trim()) {
    message.warning('请输入子任务标题')
    return
  }
  creatingSub.value = true
  try {
    const created = await taskApi.create({
      parent_id: subParentTask.value.id,
      title: subTitle.value.trim(),
      estimate_hours: subHours.value || 4,
      assignee_id: subAssigneeId.value || null,
    })
    message.success(`已创建 L${created.depth || 2} 子任务 ${created.task_code}`)
    subModalOpen.value = false
    await fetchList()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建子任务失败')
  } finally {
    creatingSub.value = false
  }
}

async function updateTaskInline(row: WITaskItem, patch: Record<string, any>) {
  activeCell.value = null
  const prevStatus = row.status
  const prevEnd = row.planned_end
  try {
    const res = await taskApi.update(row.id, patch)
    const idx = items.value.findIndex((x) => x.id === row.id)
    if (idx >= 0) {
      items.value[idx] = { ...items.value[idx], ...res }
    } else {
      Object.assign(row, res)
    }
    syncBuckets()
    if ('sprint_id' in patch && patch.sprint_id && !prevEnd && res.planned_end) {
      message.success(`已排入迭代并自动同步截止日 ${res.planned_end}`)
    }
    if (
      patch.status === 'done' &&
      prevStatus !== 'done' &&
      Number(res.actual_hours || 0) === 0 &&
      Number(res.estimate_hours || 0) > 0
    ) {
      pendingWorklogTask.value = res
    }
    if (res.all_dev_tasks_done) {
      message.success('所属需求下全部研发任务已完成，可前往需求发起提测！')
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新失败')
    await fetchList()
  }
}

async function confirmQuickWorklogForTask() {
  const t = pendingWorklogTask.value
  if (!t || !t.estimate_hours) return
  savingQuickWl.value = true
  try {
    await taskApi.createWorklog(t.id, {
      work_date: dayjs().format('YYYY-MM-DD'),
      hours: Number(t.estimate_hours),
      note: '按预估工时一键登记',
    })
    message.success(`已为 ${t.task_code} 登记 ${t.estimate_hours}h 实际耗时`)
    pendingWorklogTask.value = null
    await fetchList()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '登记工时失败')
  } finally {
    savingQuickWl.value = false
  }
}

async function handleStatusChange(row: WITaskItem, status: string) {
  await updateTaskInline(row, { status })
}

async function onKanbanDrop(targetStatus: string, evt: any) {
  const added = evt?.added?.element as WITaskItem | undefined
  if (!added || added.status === targetStatus) return
  if (added.can_edit === false) {
    message.warning('当前项目处于只读态，无权更改任务状态')
    syncBuckets()
    return
  }
  await handleStatusChange(added, targetStatus)
}

async function applyBatch() {
  if (!selectedIds.value.length) return
  if (
    batchProjectId.value === undefined &&
    batchVersionId.value === undefined &&
    batchSprintId.value === undefined &&
    batchStatus.value === undefined &&
    batchPriority.value === undefined &&
    batchAssigneeId.value === undefined &&
    batchBlocked.value === undefined
  ) {
    message.warning('请至少选择一项要批量修改的属性')
    return
  }
  batchApplying.value = true
  try {
    const payload: any = { ids: selectedIds.value }
    if (batchProjectId.value !== undefined) payload.project_id = batchProjectId.value === '__unassigned__' ? null : batchProjectId.value || null
    if (batchVersionId.value !== undefined) payload.version_id = batchVersionId.value || null
    if (batchSprintId.value !== undefined) payload.sprint_id = batchSprintId.value || null
    if (batchStatus.value !== undefined) payload.status = batchStatus.value
    if (batchPriority.value !== undefined) payload.priority = batchPriority.value
    if (batchAssigneeId.value !== undefined) payload.assignee_id = batchAssigneeId.value || null
    if (batchBlocked.value !== undefined) payload.is_blocked = batchBlocked.value === 'true'
    const res = await taskApi.batchUpdate(payload)
    message.success(`已批量更新 ${res.updated} 条任务`)
    selectedIds.value = []
    batchProjectId.value = undefined
    batchVersionId.value = undefined
    batchSprintId.value = undefined
    batchVersions.value = []
    batchSprints.value = []
    batchStatus.value = undefined
    batchPriority.value = undefined
    batchAssigneeId.value = undefined
    batchBlocked.value = undefined
    await fetchList()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '批量更新失败')
  } finally {
    batchApplying.value = false
  }
}

function currentDrawerSnapshot() {
  if (!drawerOpen.value) return null
  if (drawerEntity.value === 'task' && activeTaskId.value) {
    const found = items.value.find((t) => t.id === activeTaskId.value)
    return { type: 'task' as const, id: activeTaskId.value, label: found?.task_code || '上一任务' }
  }
  if (drawerEntity.value === 'requirement' && activeReqId.value) {
    return { type: 'requirement' as const, id: activeReqId.value, label: '关联需求' }
  }
  return null
}

function openTaskDrawer(id: string, fromDrawerJump = false) {
  if (fromDrawerJump) {
    const snap = currentDrawerSnapshot()
    if (snap && !(snap.type === 'task' && snap.id === id)) {
      drawerStack.value.push(snap)
    }
  } else {
    drawerStack.value = []
  }
  drawerEntity.value = 'task'
  activeTaskId.value = id
  drawerOpen.value = true
  if (route.query.taskId !== id) {
    router.replace({ query: { ...route.query, taskId: id } }).catch(() => {})
  }
}

function openReqInDrawer(reqId: string, fromDrawerJump = false) {
  if (fromDrawerJump) {
    const snap = currentDrawerSnapshot()
    if (snap && !(snap.type === 'requirement' && snap.id === reqId)) {
      drawerStack.value.push(snap)
    }
  } else {
    drawerStack.value = []
  }
  drawerEntity.value = 'requirement'
  activeReqId.value = reqId
  drawerOpen.value = true
}

function popDrawerStack() {
  const prev = drawerStack.value.pop()
  if (!prev) return
  if (prev.type === 'task') {
    drawerEntity.value = 'task'
    activeTaskId.value = prev.id
    if (route.query.taskId !== prev.id) {
      router.replace({ query: { ...route.query, taskId: prev.id } }).catch(() => {})
    }
  } else {
    drawerEntity.value = 'requirement'
    activeReqId.value = prev.id
  }
}

function closeDrawer() {
  drawerOpen.value = false
  drawerStack.value = []
  if (route.query.taskId) {
    const nextQ = { ...route.query }
    delete nextQ.taskId
    router.replace({ query: nextQ }).catch(() => {})
  }
}

function getRowClassName(record: WITaskItem) {
  const cls: string[] = []
  if (record.priority === 'P0') cls.push('wi-row-p0')
  else if (record.priority === 'P1') cls.push('wi-row-p1')
  if (drawerOpen.value && drawerEntity.value === 'task' && record.id === activeTaskId.value) {
    cls.push('wi-active-row')
  }
  return cls.join(' ')
}

function getCustomRow(record: WITaskItem) {
  return {
    style: { cursor: 'pointer' },
    onClick: (e: MouseEvent) => {
      const target = e.target as HTMLElement | null
      if (target?.closest('.inline-edit-wrap, .ant-table-selection-column, .ant-checkbox-wrapper, .ant-table-row-expand-icon, input, button, a, .ant-select, .ant-dropdown-trigger')) {
        return
      }
      openTaskDrawer(record.id)
    },
  }
}

function handleDelete(row: WITaskItem) {
  Modal.confirm({
    title: `删除任务 ${row.task_code}？`,
    content: row.title,
    okType: 'danger',
    onOk: async () => {
      await taskApi.delete(row.id)
      message.success('已删除')
      if (activeTaskId.value === row.id) closeDrawer()
      await fetchList()
    },
  })
}

function hasVisibleModal(): boolean {
  return Array.from(document.querySelectorAll('.ant-modal-wrap')).some(
    (el) => window.getComputedStyle(el).display !== 'none'
  )
}
function isEditableTarget(el: EventTarget | null): boolean {
  const h = el as HTMLElement | null
  return Boolean(h?.closest('input, textarea, [contenteditable="true"], .ql-editor'))
}
function handleKeydown(e: KeyboardEvent) {
  if (!drawerOpen.value || hasVisibleModal() || isEditableTarget(e.target)) return
  if (e.metaKey || e.ctrlKey || e.altKey) return
  if (e.key === 'Escape') {
    closeDrawer()
  } else if (e.key === 'c' || e.key === 'C') {
    e.preventDefault()
    if (drawerEntity.value === 'task') taskDetailRef.value?.focusComment()
    else reqDetailRef.value?.focusComment()
  } else if (drawerEntity.value === 'task' && (e.key === 'j' || e.key === 'J')) {
    if (activeIdx.value >= 0 && activeIdx.value < flatVisibleTasks.value.length - 1) {
      openTaskDrawer(flatVisibleTasks.value[activeIdx.value + 1].id)
    }
  } else if (drawerEntity.value === 'task' && (e.key === 'k' || e.key === 'K')) {
    if (activeIdx.value > 0) {
      openTaskDrawer(flatVisibleTasks.value[activeIdx.value - 1].id)
    }
  }
}
function handleResize() {
  windowWidth.value = window.innerWidth
}

watch(
  () => route.query.taskId,
  (val) => {
    if (val && typeof val === 'string' && val !== activeTaskId.value) {
      drawerEntity.value = 'task'
      activeTaskId.value = val
      drawerOpen.value = true
    } else if (!val && drawerOpen.value && drawerEntity.value === 'task') {
      drawerOpen.value = false
    }
  }
)

onMounted(async () => {
  window.addEventListener('keydown', handleKeydown)
  window.addEventListener('resize', handleResize)
  await Promise.all([
    projectStore.projects.length ? Promise.resolve() : projectStore.fetchProjects(),
    projectStore.users.length ? Promise.resolve() : projectStore.fetchUsers(),
  ])
  quickProjectId.value = activeProjects.value[0]?.id || projectStore.projects[0]?.id
  await fetchList()
  if (typeof route.query.taskId === 'string' && route.query.taskId) {
    openTaskDrawer(route.query.taskId)
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
  window.removeEventListener('resize', handleResize)
})
</script>

<template>
  <div class="task-page">
    <!-- 第 1 行：标题 + 视角胶囊 + 三视图切换 + 新建任务 -->
    <div class="top-bar">
      <div class="tb-left">
        <h2 class="page-title">任务中心</h2>
        <div class="scope-pills">
          <button type="button" class="pill-btn" :class="{ active: activeScope === 'all' }" @click="switchScope('all')">
            全部 <span>{{ facets.all ?? total }}</span>
          </button>
          <button type="button" class="pill-btn" :class="{ active: activeScope === 'mine' }" @click="switchScope('mine')">
            我的待办 <span>{{ facets.mine ?? 0 }}</span>
          </button>
          <button type="button" class="pill-btn danger" :class="{ active: activeScope === 'blocked' }" @click="switchScope('blocked')">
            阻塞中 <span>{{ facets.blocked ?? 0 }}</span>
          </button>
          <button type="button" class="pill-btn warn" :class="{ active: activeScope === 'overdue' }" @click="switchScope('overdue')">
            已逾期 <span>{{ facets.overdue ?? 0 }}</span>
          </button>
          <button type="button" class="pill-btn" :class="{ active: activeScope === 'dev' }" @click="switchScope('dev')">
            研发 <span>{{ facets.dev ?? 0 }}</span>
          </button>
          <button type="button" class="pill-btn" :class="{ active: activeScope === 'test' }" @click="switchScope('test')">
            测试 <span>{{ facets.test ?? 0 }}</span>
          </button>
        </div>
      </div>

      <div class="tb-right">
        <a-segmented
          v-model:value="viewMode"
          size="small"
          :options="[
            { label: '树形清单', value: 'table' },
            { label: '看板', value: 'kanban' },
            { label: '按人泳道', value: 'lane' },
          ]"
        />
        <a-tooltip title="切换行内回车连续快建栏">
          <a-button size="small" :type="showQuickBar ? 'primary' : 'default'" :ghost="showQuickBar" @click="showQuickBar = !showQuickBar">
            <ThunderboltOutlined /> 快建
          </a-button>
        </a-tooltip>
        <a-button type="primary" size="small" @click="openCreateModal">
          <template #icon><PlusOutlined /></template>新建任务
        </a-button>
      </div>
    </div>

    <!-- 第 2 行：高频筛选 + 更多筛选浮层 + 折叠控制 + 工时汇总条 -->
    <div class="filter-bar">
      <a-select v-model:value="projectId" size="small" allow-clear show-search option-filter-prop="label" placeholder="所属项目" style="width: 170px" @change="onProjectFilterChange">
        <a-select-option value="__unassigned__" label="独立任务">📥 无归属项目</a-select-option>
        <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
      </a-select>
      <template v-if="projectId && projectId !== '__unassigned__'">
        <a-select
          v-model:value="versionFilter"
          size="small"
          allow-clear
          placeholder="全部版本"
          style="width: 112px"
          @change="fetchList"
        >
          <a-select-option v-for="v in filterVersions" :key="v.id" :value="v.id">{{ v.version_number }}</a-select-option>
        </a-select>
        <a-select
          v-model:value="sprintFilter"
          size="small"
          allow-clear
          placeholder="全部迭代"
          style="width: 138px"
          @change="fetchList"
        >
          <a-select-option value="__backlog__">📥 未排迭代 (Backlog)</a-select-option>
          <a-select-option v-for="sp in filterSprints" :key="sp.id" :value="sp.id">
            {{ sp.name }}{{ sp.status === 'active' ? ' (进行中)' : '' }}
          </a-select-option>
        </a-select>
      </template>
      <a-select v-model:value="statusFilter" size="small" allow-clear placeholder="状态" style="width: 102px" @change="fetchList">
        <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
      </a-select>
      <a-select v-model:value="priorityFilter" size="small" allow-clear placeholder="优先级" style="width: 82px" @change="fetchList">
        <a-select-option value="P0">P0</a-select-option>
        <a-select-option value="P1">P1</a-select-option>
        <a-select-option value="P2">P2</a-select-option>
        <a-select-option value="P3">P3</a-select-option>
      </a-select>
      <a-select v-model:value="assigneeFilter" size="small" allow-clear show-search option-filter-prop="label" placeholder="责任人" style="width: 118px" @change="fetchList">
        <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
      </a-select>
      <a-input v-model:value="keyword" size="small" allow-clear placeholder="搜索编号或任务标题..." style="width: 190px" @press-enter="fetchList" @change="() => !keyword && fetchList()">
        <template #prefix><SearchOutlined /></template>
      </a-input>

      <a-popover trigger="click" placement="bottomLeft">
        <template #content>
          <div style="width: 240px; display: flex; flex-direction: column; gap: 10px; padding: 4px 0">
            <div>
              <div style="font-size: 12px; color: rgba(255,255,255,0.55); margin-bottom: 4px">任务类型</div>
              <a-select v-model:value="taskTypeFilter" size="small" allow-clear placeholder="全部类型" style="width: 100%" :options="TASK_TYPE_OPTIONS" @change="fetchList" />
            </div>
            <div>
              <div style="font-size: 12px; color: rgba(255,255,255,0.55); margin-bottom: 4px">涉及端侧</div>
              <a-select v-model:value="platformFilter" size="small" allow-clear placeholder="全部端侧" style="width: 100%" :options="PLATFORM_TAG_OPTIONS" @change="fetchList" />
            </div>
            <div>
              <div style="font-size: 12px; color: rgba(255,255,255,0.55); margin-bottom: 4px">排序方式</div>
              <a-select v-model:value="sortBy" size="small" style="width: 100%" @change="fetchList">
                <a-select-option value="created_desc">最新创建</a-select-option>
                <a-select-option value="updated_desc">最近更新</a-select-option>
                <a-select-option value="priority_asc">优先级最高</a-select-option>
                <a-select-option value="planned_end_asc">截止最早</a-select-option>
              </a-select>
            </div>
          </div>
        </template>
        <a-button size="small" :type="moreFilterCount > 0 ? 'primary' : 'default'" :ghost="moreFilterCount > 0">
          <FilterOutlined /> 更多{{ moreFilterCount > 0 ? ` (${moreFilterCount})` : '' }}
        </a-button>
      </a-popover>

      <a-button v-if="viewMode === 'table' && allExpandableIds.length > 0" size="small" @click="toggleExpandAll">
        {{ expandedRowKeys.length > 0 ? '折叠子任务' : '展开子任务' }}
      </a-button>
      <a-button v-if="hasActiveFilters" type="link" size="small" style="padding: 0 4px" @click="resetFilters">重置</a-button>

      <div class="fb-right">
        <div class="summary-strip">
          <span>完成 <strong>{{ summary.done_count ?? 0 }}/{{ summary.total ?? total }}</strong></span>
          <span>预估 <strong>{{ summary.estimate_hours_total ?? 0 }}h</strong></span>
          <span>实际 <strong>{{ summary.actual_hours_total ?? 0 }}h</strong></span>
        </div>
        <a-button type="text" size="small" @click="fetchList"><ReloadOutlined /></a-button>
      </div>
    </div>

    <!-- 任务完成 0 工时一键登记轻量提示条 -->
    <div v-if="pendingWorklogTask" class="quick-wl-strip">
      <span>
        ⏱ 任务 <strong>{{ pendingWorklogTask.task_code }}</strong> 已完成（当前实际耗时 0h，预估 <strong>{{ pendingWorklogTask.estimate_hours }}h</strong>）：
      </span>
      <a-space :size="8">
        <a-button type="primary" size="small" :loading="savingQuickWl" @click="confirmQuickWorklogForTask">
          ⚡ 按预估 {{ pendingWorklogTask.estimate_hours }}h 记入实际耗时
        </a-button>
        <a-button size="small" @click="openTaskDrawer(pendingWorklogTask.id); pendingWorklogTask = null">打开抽屉填明细</a-button>
        <a-button type="text" size="small" @click="pendingWorklogTask = null">忽略</a-button>
      </a-space>
    </div>

    <!-- 按需展开的连续回车快建栏 -->
    <div v-if="showQuickBar" class="quick-create-bar">
      <a-select v-model:value="quickProjectId" size="small" allow-clear show-search option-filter-prop="label" placeholder="所属项目（可选）" style="width: 170px">
        <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
      </a-select>
      <a-select v-model:value="quickTaskType" size="small" style="width: 98px" :options="TASK_TYPE_OPTIONS" />
      <a-select v-model:value="quickPlatform" size="small" style="width: 98px" :options="PLATFORM_TAG_OPTIONS" />
      <a-input-number v-model:value="quickHours" size="small" :min="0.5" :step="2" style="width: 72px" placeholder="工时h" />
      <a-input
        ref="quickInputRef"
        v-model:value="quickTitle"
        size="small"
        placeholder="输入开发/测试任务标题按 Enter 连续快速录入（自动保持焦点）..."
        style="flex: 1"
        @press-enter="handleQuickCreate"
      />
      <a-button type="primary" size="small" :loading="creating" @click="handleQuickCreate">录入</a-button>
    </div>

    <!-- 视图 1：3 级父子任务树形清单 -->
    <div v-if="viewMode === 'table'" class="table-wrap">
      <a-table
        v-model:expanded-row-keys="expandedRowKeys"
        :data-source="treeItems"
        :loading="loading"
        row-key="id"
        size="small"
        :scroll="{ x: 1040 }"
        :custom-row="getCustomRow"
        :row-class-name="getRowClassName"
        :row-selection="{
          selectedRowKeys: selectedIds,
          onChange: (keys: any[]) => { selectedIds = keys.map(String) },
          getCheckboxProps: (record: WITaskItem) => ({ disabled: record.can_edit === false }),
        }"
        :pagination="{ pageSize: 30, showSizeChanger: true, showTotal: (t: number) => `共 ${t} 条顶级任务（合计 ${total} 条）` }"
      >
        <a-table-column title="编号" data-index="task_code" width="132">
          <template #default="{ record }">
            <a class="code-link" @click.stop="openTaskDrawer(record.id)">{{ record.task_code }}</a>
            <span v-if="(record.depth || 1) > 1" class="depth-tag">L{{ record.depth }}</span>
          </template>
        </a-table-column>

        <a-table-column title="任务标题" key="title" :ellipsis="true">
          <template #default="{ record }">
            <div class="title-cell">
              <a-tag v-if="record.is_blocked" color="red" style="margin: 0; flex-shrink: 0">🚧 阻塞</a-tag>
              <a class="title-link" :title="record.title" @click.stop="openTaskDrawer(record.id)">{{ record.title }}</a>
              <a-tag
                v-if="record.requirement_code"
                color="cyan"
                style="margin: 0; cursor: pointer; flex-shrink: 0"
                @click.stop="record.requirement_id && openReqInDrawer(record.requirement_id)"
              >
                {{ record.requirement_code }}
              </a-tag>
              <a-tag v-if="(record.subtask_total || 0) > 0" color="purple" style="margin: 0; flex-shrink: 0">
                子 {{ record.subtask_done || 0 }}/{{ record.subtask_total }}
              </a-tag>
              <a-tag v-if="(record.checklist_total || 0) > 0" style="margin: 0; flex-shrink: 0">
                ✓ {{ record.checklist_done || 0 }}/{{ record.checklist_total }}
              </a-tag>
              <span v-if="record.is_overdue" class="overdue-badge">逾期</span>
            </div>
          </template>
        </a-table-column>

        <a-table-column title="所属项目" key="proj" width="135" :ellipsis="true">
          <template #default="{ record }">
            <a v-if="record.project_id" class="proj-link" @click.stop="router.push(`/management/projects/${record.project_id}?tab=work_items`)">
              {{ projMap[record.project_id] || '-' }}
            </a>
            <span v-else class="muted">独立任务</span>
          </template>
        </a-table-column>

        <a-table-column title="类型 / 端侧" key="type" width="118">
          <template #default="{ record }">
            <a-space :size="4">
              <a-tag :color="record.task_type === 'test' ? 'purple' : record.task_type === 'design' ? 'cyan' : record.task_type === 'ops' ? 'orange' : record.task_type === 'doc' ? 'geekblue' : 'blue'" style="margin: 0">
                {{ record.task_type === 'test' ? '测' : record.task_type === 'design' ? '设' : record.task_type === 'ops' ? '运' : record.task_type === 'doc' ? '文' : '研' }}
              </a-tag>
              <a-tag v-if="record.platform_tag" style="margin: 0">{{ record.platform_tag }}</a-tag>
            </a-space>
          </template>
        </a-table-column>

        <a-table-column title="优先级" key="priority" width="72">
          <template #default="{ record }">
            <div class="inline-edit-wrap" @click.stop>
              <a-select
                v-if="activeCell === `task:${record.id}:priority`"
                :value="record.priority"
                size="small"
                default-open
                autofocus
                style="width: 64px"
                @change="(v: any) => updateTaskInline(record, { priority: String(v) })"
                @dropdown-visible-change="(o: boolean) => !o && (activeCell = null)"
              >
                <a-select-option value="P0">P0</a-select-option>
                <a-select-option value="P1">P1</a-select-option>
                <a-select-option value="P2">P2</a-select-option>
                <a-select-option value="P3">P3</a-select-option>
              </a-select>
              <span v-else class="inline-cell-pill" :class="{ 'is-editable': record.can_edit !== false }" @click="activateCell(record, `task:${record.id}:priority`)">
                <a-tag :color="record.priority === 'P0' ? 'red' : record.priority === 'P1' ? 'orange' : 'blue'" style="margin: 0">{{ record.priority }}</a-tag>
              </span>
            </div>
          </template>
        </a-table-column>

        <a-table-column title="状态" key="status" width="102">
          <template #default="{ record }">
            <div class="inline-edit-wrap" @click.stop>
              <a-select
                v-if="activeCell === `task:${record.id}:status`"
                :value="record.status"
                size="small"
                default-open
                autofocus
                style="width: 96px"
                @change="(v: any) => updateTaskInline(record, { status: String(v) })"
                @dropdown-visible-change="(o: boolean) => !o && (activeCell = null)"
              >
                <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
              </a-select>
              <span v-else class="inline-cell-pill" :class="{ 'is-editable': record.can_edit !== false }" @click="activateCell(record, `task:${record.id}:status`)">
                <a-tag :color="taskStatusMeta(record.status).color" style="margin: 0">{{ taskStatusMeta(record.status).label }}</a-tag>
              </span>
            </div>
          </template>
        </a-table-column>

        <a-table-column title="责任人" key="assignee" width="102" :ellipsis="true">
          <template #default="{ record }">
            <div class="inline-edit-wrap" @click.stop>
              <a-select
                v-if="activeCell === `task:${record.id}:assignee`"
                :value="record.assignee_id || undefined"
                size="small"
                allow-clear
                show-search
                option-filter-prop="label"
                default-open
                autofocus
                style="width: 96px"
                @change="(v: any) => updateTaskInline(record, { assignee_id: v || null })"
                @dropdown-visible-change="(o: boolean) => !o && (activeCell = null)"
              >
                <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
              </a-select>
              <span
                v-else
                class="inline-cell-pill"
                :class="{ 'is-editable': record.can_edit !== false, 'is-empty': !record.assignee_id }"
                @click="activateCell(record, `task:${record.id}:assignee`)"
              >
                {{ (record.assignee_id && userNameMap[record.assignee_id]) || record.assignee?.full_name || record.assignee?.username || '未指派' }}
              </span>
            </div>
          </template>
        </a-table-column>

        <a-table-column title="所属迭代" key="sprint" width="122">
          <template #default="{ record }">
            <span v-if="!record.project_id" class="muted">-</span>
            <div v-else class="inline-edit-wrap" @click.stop>
              <a-select
                v-if="activeCell === `task:${record.id}:sprint`"
                :value="record.sprint_id || ''"
                size="small"
                default-open
                autofocus
                style="width: 114px"
                @change="(v: any) => updateTaskInline(record, { sprint_id: v || null })"
                @dropdown-visible-change="(o: boolean) => !o && (activeCell = null)"
              >
                <a-select-option value="">📥 未排迭代</a-select-option>
                <a-select-option v-for="sp in projectSprintsCache[record.project_id] || []" :key="sp.id" :value="sp.id">
                  {{ sp.name }}
                </a-select-option>
              </a-select>
              <span
                v-else
                class="inline-cell-pill"
                :class="{ 'is-editable': record.can_edit !== false, 'is-empty': !record.sprint_id }"
                @click="activateCell(record, `task:${record.id}:sprint`)"
              >
                <a-tag v-if="record.sprint_id" color="blue" style="margin: 0">{{ sprintNameLookup[record.sprint_id] || '已排迭代' }}</a-tag>
                <span v-else>未排迭代</span>
              </span>
            </div>
          </template>
        </a-table-column>

        <a-table-column title="工时" key="hours" width="98">
          <template #default="{ record }">
            <span>{{ record.estimate_hours ?? '-' }}h</span>
            <span v-if="record.actual_hours != null && record.actual_hours > 0" class="muted"> / 实{{ record.actual_hours }}h</span>
          </template>
        </a-table-column>

        <a-table-column title="截止日" key="end" width="114">
          <template #default="{ record }">
            <div class="inline-edit-wrap" @click.stop>
              <a-input
                v-if="activeCell === `task:${record.id}:end`"
                v-auto-date-picker
                :value="record.planned_end || ''"
                type="date"
                size="small"
                style="width: 108px"
                @change="(e: any) => updateTaskInline(record, { planned_end: e.target.value || null })"
                @keydown.esc.stop="activeCell = null"
                @blur="activeCell = null"
              />
              <span
                v-else
                class="inline-cell-pill"
                :class="{ 'is-editable': record.can_edit !== false, 'is-empty': !record.planned_end, 'is-overdue': record.is_overdue }"
                @click="activateCell(record, `task:${record.id}:end`)"
              >
                {{ record.planned_end || '设截止日' }}
              </span>
            </div>
          </template>
        </a-table-column>

        <a-table-column title="操作" key="action" width="102">
          <template #default="{ record }">
            <a-space v-if="record.can_edit !== false" :size="2">
              <a-button v-if="(record.depth || 1) < 3" type="link" size="small" style="padding: 0 4px" @click.stop="openAddSubModal(record)">
                +子任务
              </a-button>
              <a-button type="text" size="small" danger style="padding: 0 4px" @click.stop="handleDelete(record)"><DeleteOutlined /></a-button>
            </a-space>
          </template>
        </a-table-column>
      </a-table>
    </div>

    <!-- 视图 2：敏捷状态看板 -->
    <div v-else-if="viewMode === 'kanban'" class="kanban-board">
      <div v-for="col in KANBAN_COLS" :key="col.key" class="kb-col">
        <div class="kb-col-head" :style="{ borderTopColor: col.color }">
          <span>{{ col.label }}</span>
          <a-badge :count="kanbanBuckets[col.key]?.length || 0" :number-style="{ backgroundColor: col.color }" />
        </div>
        <draggable v-model="kanbanBuckets[col.key]" group="tasks-board" item-key="id" class="kb-list" @change="(e: any) => onKanbanDrop(col.key, e)">
          <template #item="{ element }">
            <div class="kb-card" :class="{ 'card-blocked': element.is_blocked, 'kb-card-active': drawerOpen && drawerEntity === 'task' && element.id === activeTaskId }" @click="openTaskDrawer(element.id)">
              <div class="kbc-top">
                <a-space :size="4">
                  <span class="code-link">{{ element.task_code }}</span>
                  <span v-if="(element.depth || 1) > 1" class="depth-tag">L{{ element.depth }}</span>
                  <a-tag v-if="element.requirement_code" color="cyan" size="small" style="margin: 0">{{ element.requirement_code }}</a-tag>
                </a-space>
                <a-tag :color="element.task_type === 'test' ? 'purple' : 'blue'" size="small" style="margin: 0">
                  {{ element.task_type === 'test' ? '测' : '研' }}
                </a-tag>
              </div>
              <div class="kbc-title">{{ element.title }}</div>
              <div class="kbc-tags">
                <a-tag v-if="element.is_blocked" color="red" size="small" style="margin: 0">🚧 阻塞</a-tag>
                <a-tag v-if="element.is_overdue" color="error" size="small" style="margin: 0">逾期</a-tag>
                <a-tag v-if="(element.subtask_total || 0) > 0" color="purple" size="small" style="margin: 0">子 {{ element.subtask_done }}/{{ element.subtask_total }}</a-tag>
                <a-tag v-if="(element.checklist_total || 0) > 0" size="small" style="margin: 0">✓ {{ element.checklist_done }}/{{ element.checklist_total }}</a-tag>
              </div>
              <div class="kbc-foot">
                <span>{{ element.assignee?.full_name || element.assignee?.username || '未指派' }}</span>
                <span>{{ element.estimate_hours ?? '-' }}h</span>
              </div>
            </div>
          </template>
        </draggable>
      </div>
    </div>

    <!-- 视图 3：按负责人负载泳道 -->
    <div v-else class="lane-board">
      <div v-for="lane in assigneeLanes" :key="lane.key" class="kb-col">
        <div class="kb-col-head" style="border-top-color: #06b6d4">
          <span>{{ lane.name }}（{{ lane.tasks.length }}）</span>
          <a-space :size="4">
            <a-tag color="geekblue" style="margin: 0">{{ lane.estHours }}h</a-tag>
            <a-tag v-if="lane.blocked > 0" color="red" style="margin: 0">阻 {{ lane.blocked }}</a-tag>
          </a-space>
        </div>
        <div class="kb-list">
          <div v-for="t in lane.tasks" :key="t.id" class="kb-card" :class="{ 'card-blocked': t.is_blocked, 'kb-card-active': drawerOpen && drawerEntity === 'task' && t.id === activeTaskId }" @click="openTaskDrawer(t.id)">
            <div class="kbc-top">
              <a-space :size="4">
                <span class="code-link">{{ t.task_code }}</span>
                <span v-if="(t.depth || 1) > 1" class="depth-tag">L{{ t.depth }}</span>
              </a-space>
              <a-tag size="small" style="margin: 0">{{ TASK_STATUS_OPTIONS.find((x) => x.value === t.status)?.label || t.status }}</a-tag>
            </div>
            <div class="kbc-title">{{ t.title }}</div>
            <div class="kbc-foot">
              <span>{{ t.requirement_code || (t.project_id ? projMap[t.project_id] : '独立任务') }}</span>
              <span v-if="activeParentIdsInList.has(t.id)" title="父任务工时已由子任务汇总，不重复计入个人总负荷">
                子汇总 {{ t.subtask_hours_total ?? t.estimate_hours ?? '-' }}h
              </span>
              <span v-else>{{ t.estimate_hours ?? '-' }}h</span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 底部悬浮毛玻璃批量操作条 -->
    <transition name="batch-float">
      <div v-if="selectedIds.length > 0 && viewMode === 'table'" class="floating-batch-bar">
        <span class="batch-cnt">已选 <strong>{{ selectedIds.length }}</strong> 项</span>
        <a-select
          v-model:value="batchProjectId"
          size="small"
          allow-clear
          show-search
          option-filter-prop="label"
          placeholder="归属项目"
          style="width: 146px"
          @change="(v: any) => onBatchProjectChange(v)"
        >
          <a-select-option value="__unassigned__" label="独立任务">无归属项目</a-select-option>
          <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
        </a-select>
        <template v-if="batchProjectId && batchProjectId !== '__unassigned__'">
          <a-select v-model:value="batchVersionId" size="small" allow-clear placeholder="目标版本" style="width: 106px">
            <a-select-option v-for="v in batchVersions" :key="v.id" :value="v.id">{{ v.version_number }}</a-select-option>
          </a-select>
          <a-select v-model:value="batchSprintId" size="small" allow-clear placeholder="目标迭代" style="width: 124px" @change="(v: any) => onBatchSprintSelect(v)">
            <a-select-option v-for="sp in batchSprints" :key="sp.id" :value="sp.id">{{ sp.name }}</a-select-option>
          </a-select>
        </template>
        <template v-else-if="projectId && projectId !== '__unassigned__' && !batchProjectId">
          <a-select v-model:value="batchVersionId" size="small" allow-clear placeholder="归入版本" style="width: 106px">
            <a-select-option value="">清除版本</a-select-option>
            <a-select-option v-for="v in filterVersions" :key="v.id" :value="v.id">{{ v.version_number }}</a-select-option>
          </a-select>
          <a-select v-model:value="batchSprintId" size="small" allow-clear placeholder="排入迭代" style="width: 124px" @change="(v: any) => onBatchSprintSelect(v)">
            <a-select-option value="">移出迭代</a-select-option>
            <a-select-option v-for="sp in filterSprints" :key="sp.id" :value="sp.id">{{ sp.name }}</a-select-option>
          </a-select>
        </template>
        <a-select v-model:value="batchStatus" size="small" allow-clear placeholder="修改状态" style="width: 100px">
          <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
        </a-select>
        <a-select v-model:value="batchPriority" size="small" allow-clear placeholder="优先级" style="width: 78px">
          <a-select-option value="P0">P0</a-select-option>
          <a-select-option value="P1">P1</a-select-option>
          <a-select-option value="P2">P2</a-select-option>
          <a-select-option value="P3">P3</a-select-option>
        </a-select>
        <a-select v-model:value="batchAssigneeId" size="small" allow-clear show-search option-filter-prop="label" placeholder="转派责任人" style="width: 115px">
          <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
        </a-select>
        <a-select v-model:value="batchBlocked" size="small" allow-clear placeholder="阻塞态" style="width: 92px">
          <a-select-option value="true">标为阻塞</a-select-option>
          <a-select-option value="false">解除阻塞</a-select-option>
        </a-select>
        <a-button type="primary" size="small" :loading="batchApplying" @click="applyBatch">应用修改</a-button>
        <a-button type="text" size="small" style="color: rgba(255,255,255,0.55)" @click="selectedIds = []">取消</a-button>
      </div>
    </transition>

    <!-- 标准「新建任务」弹窗 -->
    <a-modal
      v-model:open="createModalOpen"
      title="新建研发 / 测试任务"
      width="620px"
      ok-text="创建并打开"
      :confirm-loading="creatingModal"
      @ok="submitCreateModal"
    >
      <a-form layout="vertical" size="small">
        <a-form-item label="任务标题" required>
          <a-input v-model:value="createForm.title" placeholder="输入具体可执行的研发或测试任务标题..." @press-enter="submitCreateModal" />
        </a-form-item>
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px">
          <a-form-item label="归属项目（可留空作为独立任务）">
            <a-select v-model:value="createForm.project_id" allow-clear show-search option-filter-prop="label" placeholder="📥 独立任务" @change="onCreateModalProjectChange">
              <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="关联需求（可选）">
            <a-select v-model:value="createForm.requirement_id" allow-clear show-search option-filter-prop="label" placeholder="选择关联需求">
              <a-select-option v-for="r in modalProjectReqs" :key="r.id" :value="r.id" :label="`${r.req_code} ${r.title}`">
                {{ r.req_code }} · {{ r.title }}
              </a-select-option>
            </a-select>
          </a-form-item>
        </div>
        <div v-if="createForm.project_id" style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px">
          <a-form-item label="排入迭代（选后自动带出版本与排期日）">
            <a-select
              v-model:value="createForm.sprint_id"
              allow-clear
              placeholder="暂不排入迭代"
              @change="(v: any) => onCreateModalSprintChange(v)"
            >
              <a-select-option v-for="sp in modalSprints" :key="sp.id" :value="sp.id">
                {{ sp.name }}{{ sp.status === 'active' ? ' (进行中)' : '' }}
              </a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="关联交付版本">
            <a-select v-model:value="createForm.version_id" allow-clear placeholder="不关联特定版本">
              <a-select-option v-for="v in modalVersions" :key="v.id" :value="v.id">{{ v.version_number }}</a-select-option>
            </a-select>
          </a-form-item>
        </div>
        <div style="display: grid; grid-template-columns: 1fr 1fr 1fr 1fr; gap: 8px">
          <a-form-item label="任务类型">
            <a-select v-model:value="createForm.task_type" :options="TASK_TYPE_OPTIONS" />
          </a-form-item>
          <a-form-item label="涉及端侧">
            <a-select v-model:value="createForm.platform_tag" allow-clear :options="PLATFORM_TAG_OPTIONS" />
          </a-form-item>
          <a-form-item label="优先级">
            <a-select v-model:value="createForm.priority">
              <a-select-option value="P0">P0</a-select-option>
              <a-select-option value="P1">P1</a-select-option>
              <a-select-option value="P2">P2</a-select-option>
              <a-select-option value="P3">P3</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="责任人">
            <a-select v-model:value="createForm.assignee_id" allow-clear show-search option-filter-prop="label" placeholder="默认本人">
              <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
            </a-select>
          </a-form-item>
        </div>
        <div style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 10px">
          <a-form-item label="预估工时 (h)">
            <a-input-number v-model:value="createForm.estimate_hours" :min="0.5" :step="2" style="width: 100%" />
          </a-form-item>
          <a-form-item label="计划开始">
            <a-input v-model:value="createForm.planned_start" type="date" @change="createScheduleHint = ''" />
          </a-form-item>
          <a-form-item label="计划截止">
            <a-input v-model:value="createForm.planned_end" type="date" @change="createScheduleHint = ''" />
          </a-form-item>
        </div>
        <div v-if="createScheduleHint" style="font-size: 12px; color: #38bdf8; margin: -4px 0 8px">
          {{ createScheduleHint }}
        </div>
        <a-form-item label="任务说明（创建后可在详情拆解最多 3 级子任务与检查清单）">
          <a-textarea v-model:value="createForm.description" :rows="3" placeholder="填写实现要点、测试范围或交付物要求..." />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 快速新建下级子任务弹窗（L2 / L3） -->
    <a-modal v-model:open="subModalOpen" :title="`为 ${subParentTask?.task_code} 新建 L${(subParentTask?.depth || 1) + 1} 子任务`" :confirm-loading="creatingSub" @ok="confirmAddSubTask">
      <a-form layout="vertical" size="small">
        <a-form-item label="子任务标题" required>
          <a-input v-model:value="subTitle" placeholder="输入子任务标题..." @press-enter="confirmAddSubTask" />
        </a-form-item>
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px">
          <a-form-item label="责任人">
            <a-select v-model:value="subAssigneeId" allow-clear show-search option-filter-prop="label">
              <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="预估工时 (h)">
            <a-input-number v-model:value="subHours" :min="0.5" :step="2" style="width: 100%" />
          </a-form-item>
        </div>
      </a-form>
    </a-modal>

    <!-- 高边界感双栏分屏抽屉 -->
    <a-drawer
      v-model:open="drawerOpen"
      :width="drawerWidth"
      :closable="false"
      :mask="false"
      :header-style="{ display: 'none' }"
      :content-wrapper-style="{
        boxShadow: '-14px 0 38px rgba(0, 0, 0, 0.65)',
        borderLeft: '1px solid rgba(255, 255, 255, 0.14)',
      }"
      :body-style="{ padding: 0, height: '100%', overflow: 'hidden' }"
      @close="closeDrawer"
    >
      <TaskDetailContent
        v-if="drawerOpen && drawerEntity === 'task' && activeTaskId"
        ref="taskDetailRef"
        :task-id="activeTaskId"
        mode="drawer"
        :nav-back-label="navBackLabel"
        :can-prev="activeIdx > 0"
        :can-next="activeIdx >= 0 && activeIdx < items.length - 1"
        :index-label="activeIdx >= 0 ? `${activeIdx + 1}/${items.length}` : ''"
        @close="closeDrawer"
        @nav-back="popDrawerStack"
        @prev="activeIdx > 0 && openTaskDrawer(items[activeIdx - 1].id)"
        @next="activeIdx < items.length - 1 && openTaskDrawer(items[activeIdx + 1].id)"
        @open-fullscreen="(id) => router.push(`/tasks/${id}`)"
        @open-task="(id) => openTaskDrawer(id, true)"
        @open-requirement="(id) => openReqInDrawer(id, true)"
        @updated="fetchList"
        @deleted="() => { closeDrawer(); fetchList() }"
      />
      <RequirementDetailContent
        v-else-if="drawerOpen && drawerEntity === 'requirement' && activeReqId"
        ref="reqDetailRef"
        :requirement-id="activeReqId"
        mode="drawer"
        :nav-back-label="navBackLabel"
        @close="closeDrawer"
        @nav-back="popDrawerStack"
        @open-fullscreen="(id) => router.push(`/requirements/${id}`)"
        @open-requirement="(id) => openReqInDrawer(id, true)"
        @open-task="(id) => openTaskDrawer(id, true)"
        @updated="fetchList"
        @deleted="() => { closeDrawer(); fetchList() }"
      />
    </a-drawer>
  </div>
</template>

<style scoped>
.task-page {
  flex: 1;
  min-height: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: 10px;
  overflow: hidden;
  color: rgba(255, 255, 255, 0.9);
}
.top-bar { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }
.tb-left,
.tb-right { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.page-title { margin: 0 4px 0 0; font-size: 17px; font-weight: 700; color: rgba(255, 255, 255, 0.92); }
.scope-pills { display: flex; flex-wrap: wrap; gap: 5px; }
.pill-btn {
  height: 27px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 0 10px;
  border-radius: 14px;
  border: 1px solid rgba(255, 255, 255, 0.12);
  background: rgba(255, 255, 255, 0.035);
  color: rgba(255, 255, 255, 0.74);
  font-size: 12px;
  cursor: pointer;
  transition: all 0.15s;
}
.pill-btn:hover { border-color: rgba(24, 144, 255, 0.5); color: #fff; }
.pill-btn span { font-size: 11px; padding: 0 5px; border-radius: 8px; background: rgba(255, 255, 255, 0.08); }
.pill-btn.active { background: rgba(24, 144, 255, 0.22); border-color: #1890ff; color: #69b1ff; font-weight: 600; }
.pill-btn.warn.active { background: rgba(245, 158, 11, 0.2); border-color: #f59e0b; color: #fcd34d; }
.pill-btn.danger.active { background: rgba(239, 68, 68, 0.2); border-color: #ef4444; color: #fca5a5; }

.filter-bar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.fb-right { margin-left: auto; display: flex; align-items: center; gap: 6px; }
.summary-strip { display: flex; align-items: center; gap: 10px; font-size: 12px; color: rgba(255, 255, 255, 0.55); }
.summary-strip strong { color: rgba(255, 255, 255, 0.9); }

.quick-create-bar {
  display: flex;
  gap: 6px;
  background: rgba(255, 255, 255, 0.03);
  padding: 7px 10px;
  border-radius: 8px;
  border: 1px dashed rgba(24, 144, 255, 0.4);
}

.table-wrap { flex: 1; min-height: 0; overflow: auto; }
.table-wrap :deep(.ant-table-tbody > tr.wi-row-p0 > td:first-child) {
  box-shadow: inset 3px 0 0 #ff4d4f;
}
.table-wrap :deep(.ant-table-tbody > tr.wi-row-p1 > td:first-child) {
  box-shadow: inset 3px 0 0 #fa8c16;
}
.table-wrap :deep(.ant-table-tbody > tr.wi-active-row > td) {
  background: rgba(24, 144, 255, 0.16) !important;
}

.title-cell { display: inline-flex; align-items: center; gap: 6px; max-width: 100%; }
.code-link { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-weight: 600; color: #69b1ff; }
.title-link { color: rgba(255, 255, 255, 0.9); font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.title-link:hover { color: #69b1ff; }
.proj-link { color: rgba(255, 255, 255, 0.72); }
.proj-link:hover { color: #69b1ff; }
.overdue-badge {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 600;
  color: #ff7875;
  background: rgba(255, 77, 79, 0.15);
  border: 1px solid rgba(255, 77, 79, 0.35);
  padding: 0 5px;
  line-height: 18px;
  border-radius: 4px;
}
.depth-tag {
  font-size: 10px;
  padding: 0 4px;
  margin-left: 4px;
  border-radius: 3px;
  background: rgba(168, 85, 247, 0.2);
  color: #c084fc;
}
.muted { font-size: 12px; color: rgba(255, 255, 255, 0.42); }
.quick-wl-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 7px 12px;
  border-radius: 8px;
  background: rgba(16, 185, 129, 0.14);
  border: 1px solid rgba(16, 185, 129, 0.42);
  font-size: 12.5px;
  color: rgba(255, 255, 255, 0.92);
}
.inline-cell-pill {
  display: inline-flex;
  align-items: center;
  min-height: 24px;
  padding: 1px 5px;
  border-radius: 5px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.86);
  transition: background 0.14s;
}
.inline-cell-pill.is-editable { cursor: pointer; }
.inline-cell-pill.is-editable:hover { background: rgba(255, 255, 255, 0.08); }
.inline-cell-pill.is-empty { color: rgba(255, 255, 255, 0.38); }
.inline-cell-pill.is-overdue { color: #ff7875; font-weight: 600; }

.kanban-board { flex: 1; min-height: 0; display: grid; grid-template-columns: repeat(4, minmax(230px, 1fr)); gap: 10px; overflow-x: auto; overflow-y: hidden; }
.lane-board { flex: 1; min-height: 0; display: flex; gap: 10px; overflow-x: auto; overflow-y: hidden; }
.lane-board .kb-col { min-width: 276px; width: 276px; flex-shrink: 0; }
.kb-col {
  background: rgba(255, 255, 255, 0.025);
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 8px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}
.kb-col-head {
  padding: 8px 10px;
  font-weight: 600;
  font-size: 13px;
  background: rgba(255, 255, 255, 0.04);
  border-top: 3px solid #2563eb;
  border-bottom: 1px solid rgba(255, 255, 255, 0.07);
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.kb-list { flex: 1; overflow-y: auto; padding: 8px; display: flex; flex-direction: column; gap: 8px; }
.kb-card { background: #262629; border: 1px solid #333338; border-radius: 7px; padding: 9px 10px; cursor: pointer; }
.kb-card:hover,
.kb-card-active { border-color: #1890ff; background: rgba(24, 144, 255, 0.12); }
.card-blocked { border-color: rgba(239, 68, 68, 0.55); background: rgba(239, 68, 68, 0.08); }
.kbc-top,
.kbc-foot { display: flex; justify-content: space-between; align-items: center; font-size: 11px; color: rgba(255, 255, 255, 0.55); }
.kbc-title { font-size: 13px; font-weight: 500; margin: 6px 0; color: rgba(255, 255, 255, 0.9); }
.kbc-tags { display: flex; flex-wrap: wrap; gap: 4px; margin-bottom: 6px; }

/* 底部悬浮毛玻璃批量操作条 */
.floating-batch-bar {
  position: fixed;
  left: 50%;
  bottom: 22px;
  transform: translateX(-50%);
  z-index: 950;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 16px;
  border-radius: 28px;
  background: rgba(24, 26, 32, 0.96);
  border: 1px solid rgba(24, 144, 255, 0.45);
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.6);
  backdrop-filter: blur(8px);
}
.batch-cnt { font-size: 13px; color: rgba(255, 255, 255, 0.86); }
.batch-cnt strong { color: #69b1ff; }
.batch-float-enter-active,
.batch-float-leave-active { transition: all 0.2s ease; }
.batch-float-enter-from,
.batch-float-leave-to { opacity: 0; transform: translate(-50%, 16px); }
</style>
