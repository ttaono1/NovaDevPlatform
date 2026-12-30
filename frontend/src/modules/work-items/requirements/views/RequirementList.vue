<script setup lang="ts">
/**
 * 全局需求池（/requirements · v3.2 极简高密度工作台）
 *
 * 核心设计：
 * - 两行清爽头部（标题+视角胶囊+视图切换+新建弹窗 / 高频筛选+更多筛选浮层+一键重置），告别 4 层工具栏挤压与嵌套黑框
 * - 统一柔性 8 态流转（去除与状态互相冲突的独立评审态列/筛选）
 * - 支持标准「+ 新建需求」完整弹窗 + 按需展开的一行极速回车新建
 * - P0/P1 左缘色条视觉分层 + 底部悬浮毛玻璃批量操作条（勾选不抖动表格）
 * - 高边界感无遮罩分屏抽屉（支持 J / K 连刷、C 键直达评论、Esc 关闭、跨实体返回栈）
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  DeleteOutlined,
  DownloadOutlined,
  FilterOutlined,
  PlusOutlined,
  ReloadOutlined,
  SearchOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons-vue'
import draggable from 'vuedraggable'
import { isModuleEnabled } from '@/core/moduleRegistry'
import { projectWorkspaceApi } from '@/modules/projects/api/projectApi'
import { useProjectStore } from '@/stores/project'
import { useUserStore } from '@/stores/user'
import RequirementDetailContent from '@/modules/work-items/requirements/components/RequirementDetailContent.vue'
import TaskDetailContent from '@/modules/work-items/tasks/components/TaskDetailContent.vue'
import {
  PLATFORM_TAG_OPTIONS,
  REQ_STATUS_OPTIONS,
  REQ_TYPE_OPTIONS,
  TASK_STATUS_OPTIONS,
  requirementApi,
  type WIRequirementItem,
} from '@/modules/work-items/api/reqTaskApi'

const route = useRoute()
const router = useRouter()
const projectStore = useProjectStore()
const userStore = useUserStore()

const loading = ref(false)
const exporting = ref(false)
const items = ref<WIRequirementItem[]>([])
const total = ref(0)
const facets = ref<Record<string, number>>({})

const viewMode = ref<'table' | 'kanban'>('table')
const activeScope = ref<'all' | 'unassigned' | 'mine' | 'pending_review' | 'scope_change' | 'changed' | 'overdue'>('all')
const projectId = ref<string | undefined>(undefined)
const versionFilter = ref<string | undefined>(undefined)
const sprintFilter = ref<string | undefined>(undefined)
const filterVersions = ref<any[]>([])
const filterSprints = ref<any[]>([])
const projectSprintsCache = reactive<Record<string, any[]>>({})
const activeCell = ref<string | null>(null)
const statusFilter = ref<string | undefined>(undefined)
const priorityFilter = ref<string | undefined>(undefined)
const ownerFilter = ref<string | undefined>(undefined)
const reqTypeFilter = ref<string | undefined>(undefined)
const platformFilter = ref<string | undefined>(undefined)
const sortBy = ref('created_desc')
const keyword = ref('')

// 按需展开的一行极速新建 + 标准完整新建弹窗
const showQuickBar = ref(false)
const quickProjectId = ref<string | undefined>(undefined)
const quickReqType = ref('feature')
const quickPriority = ref('P1')
const quickTitle = ref('')
const quickInputRef = ref<any>(null)
const creating = ref(false)

const createModalOpen = ref(false)
const creatingModal = ref(false)
const modalVersions = ref<any[]>([])
const modalSprints = ref<any[]>([])
const createScheduleHint = ref('')
const createForm = ref({
  project_id: undefined as string | undefined,
  version_id: undefined as string | undefined,
  sprint_id: undefined as string | undefined,
  title: '',
  req_type: 'feature',
  priority: 'P1',
  status: 'ready',
  owner_id: undefined as string | undefined,
  dev_owner_id: undefined as string | undefined,
  qa_owner_id: undefined as string | undefined,
  estimate_hours: 8 as number | undefined,
  planned_start: '',
  planned_end: '',
  platform_tags: [] as string[],
  description: '',
})

// 底部悬浮批量操作（选定项目后动态级联目标版本与迭代，一步完成立项排期）
const selectedIds = ref<string[]>([])
const batchProjectId = ref<string | undefined>(undefined)
const batchVersionId = ref<string | undefined>(undefined)
const batchSprintId = ref<string | undefined>(undefined)
const batchVersions = ref<any[]>([])
const batchSprints = ref<any[]>([])
const batchStatus = ref<string | undefined>(undefined)
const batchPriority = ref<string | undefined>(undefined)
const batchOwnerId = ref<string | undefined>(undefined)
const batchApplying = ref(false)

// 分屏抽屉与跨实体返回导航栈
const drawerOpen = ref(false)
const drawerEntity = ref<'requirement' | 'task'>('requirement')
const activeReqId = ref<string>('')
const activeTaskId = ref<string>('')
const drawerStack = ref<Array<{ type: 'requirement' | 'task'; id: string; label: string }>>([])
const reqDetailRef = ref<InstanceType<typeof RequirementDetailContent> | null>(null)
const taskDetailRef = ref<InstanceType<typeof TaskDetailContent> | null>(null)
const windowWidth = ref(typeof window !== 'undefined' ? window.innerWidth : 1440)

const drawerWidth = computed(() => Math.min(1120, Math.max(760, Math.round(windowWidth.value * 0.68))))
const navBackLabel = computed(() => {
  const top = drawerStack.value[drawerStack.value.length - 1]
  return top ? `返回 ${top.label}` : ''
})

const KANBAN_COLS = [
  { key: 'draft', label: '草稿', color: '#64748b' },
  { key: 'reviewing', label: '评审中', color: '#8b5cf6' },
  { key: 'ready', label: '待研发', color: '#06b6d4' },
  { key: 'in_progress', label: '研发中', color: '#3b82f6' },
  { key: 'testing', label: '测试中', color: '#a855f7' },
  { key: 'accepted', label: '已验收', color: '#10b981' },
  { key: 'released', label: '已上线', color: '#059669' },
  { key: 'rejected', label: '已拒绝', color: '#475569' },
]
const kanbanBuckets = ref<Record<string, WIRequirementItem[]>>({})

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
const typeMap = Object.fromEntries(REQ_TYPE_OPTIONS.map((o) => [o.value, o]))
const taskStatusMap = Object.fromEntries(TASK_STATUS_OPTIONS.map((o) => [o.value, o.label]))

function reqStatusMeta(st: string) {
  return REQ_STATUS_OPTIONS.find((o) => o.value === st) || { value: st, label: st, color: 'default' }
}

async function ensureProjectSprints(pid?: string | null) {
  if (!pid || !isModuleEnabled('projects') || projectSprintsCache[pid]) return
  const res = await projectWorkspaceApi.listSprints(pid).catch(() => ({ items: [] }))
  projectSprintsCache[pid] = res.items || []
}

async function activateCell(row: WIRequirementItem, key: string) {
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

const activeIdx = computed(() => items.value.findIndex((x) => x.id === activeReqId.value))
const moreFilterCount = computed(() => {
  let n = 0
  if (reqTypeFilter.value) n++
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
      ownerFilter.value ||
      reqTypeFilter.value ||
      platformFilter.value ||
      keyword.value.trim() ||
      sortBy.value !== 'created_desc'
  )
)

function syncKanban() {
  const next: Record<string, WIRequirementItem[]> = {}
  for (const col of KANBAN_COLS) next[col.key] = []
  for (const r of items.value) {
    if (next[r.status]) next[r.status].push(r)
  }
  kanbanBuckets.value = next
}

function buildQueryParams() {
  const isUnassigned = activeScope.value === 'unassigned' || projectId.value === '__unassigned__'
  const effStatus = activeScope.value === 'pending_review' ? 'reviewing' : statusFilter.value || undefined
  const hasSpecificProj = !isUnassigned && Boolean(projectId.value)
  return {
    project_id: hasSpecificProj ? projectId.value : undefined,
    unassigned_project: isUnassigned || undefined,
    version_id: hasSpecificProj && versionFilter.value ? versionFilter.value : undefined,
    sprint_id:
      hasSpecificProj && sprintFilter.value && sprintFilter.value !== '__backlog__'
        ? sprintFilter.value
        : undefined,
    unassigned_sprint: hasSpecificProj && sprintFilter.value === '__backlog__' ? true : undefined,
    mine_only: activeScope.value === 'mine' || undefined,
    scope_change_only: activeScope.value === 'scope_change' || undefined,
    changed_only: activeScope.value === 'changed' || undefined,
    overdue_only: activeScope.value === 'overdue' || undefined,
    req_type: reqTypeFilter.value || undefined,
    status: effStatus,
    priority: priorityFilter.value || undefined,
    platform_tag: platformFilter.value || undefined,
    owner_id: ownerFilter.value || undefined,
    sort_by: sortBy.value,
    keyword: keyword.value.trim() || undefined,
    limit: 200,
  }
}

async function fetchList() {
  loading.value = true
  try {
    const res = await requirementApi.list(buildQueryParams())
    items.value = res.items || []
    total.value = res.total || 0
    facets.value = res.facets || {}
    syncKanban()
    const pids = Array.from(new Set(items.value.filter((r) => r.sprint_id && r.project_id).map((r) => String(r.project_id))))
    pids.slice(0, 6).forEach((pid) => ensureProjectSprints(pid))
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载需求列表失败')
  } finally {
    loading.value = false
  }
}

function switchScope(sc: typeof activeScope.value) {
  activeScope.value = sc
  if (sc === 'unassigned') {
    projectId.value = undefined
    versionFilter.value = undefined
    sprintFilter.value = undefined
    filterVersions.value = []
    filterSprints.value = []
  } else if (projectId.value === '__unassigned__') {
    projectId.value = undefined
  }
  if (sc === 'pending_review') statusFilter.value = undefined
  fetchList()
}

async function onProjectFilterChange() {
  versionFilter.value = undefined
  sprintFilter.value = undefined
  if (projectId.value && activeScope.value === 'unassigned') {
    activeScope.value = 'all'
  }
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

function resetFilters() {
  activeScope.value = 'all'
  projectId.value = undefined
  versionFilter.value = undefined
  sprintFilter.value = undefined
  filterVersions.value = []
  filterSprints.value = []
  statusFilter.value = undefined
  priorityFilter.value = undefined
  ownerFilter.value = undefined
  reqTypeFilter.value = undefined
  platformFilter.value = undefined
  sortBy.value = 'created_desc'
  keyword.value = ''
  fetchList()
}

async function handleExport() {
  exporting.value = true
  try {
    await requirementApi.exportExcel(buildQueryParams())
    message.success('Excel 需求清单已开始下载')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '导出失败')
  } finally {
    exporting.value = false
  }
}

function onBatchSprintSelect(spId?: string) {
  if (!spId) return
  const sourceList = batchProjectId.value && batchProjectId.value !== '__unassigned__' ? batchSprints.value : filterSprints.value
  const sp = sourceList.find((x: any) => x.id === spId)
  if (sp?.version_id && !batchVersionId.value) {
    batchVersionId.value = sp.version_id
  }
}

async function loadCreateModalContainers(pid?: string) {
  if (!pid || !isModuleEnabled('projects')) {
    modalVersions.value = []
    modalSprints.value = []
    return
  }
  const [vList, spRes] = await Promise.all([
    projectWorkspaceApi.listVersions(pid).catch(() => []),
    projectWorkspaceApi.listSprints(pid).catch(() => ({ items: [] })),
  ])
  modalVersions.value = Array.isArray(vList) ? vList : []
  modalSprints.value = spRes.items || []
  projectSprintsCache[pid] = modalSprints.value
}

async function onCreateModalProjectChange(pid?: string) {
  createForm.value.version_id = undefined
  createForm.value.sprint_id = undefined
  createScheduleHint.value = ''
  await loadCreateModalContainers(pid)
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
    activeScope.value === 'unassigned' || projectId.value === '__unassigned__'
      ? undefined
      : projectId.value || activeProjects.value[0]?.id
  const matchFilteredProj = Boolean(defaultPid && defaultPid === projectId.value)
  const initSprintId =
    matchFilteredProj && sprintFilter.value && sprintFilter.value !== '__backlog__'
      ? sprintFilter.value
      : undefined
  const initVersionId = matchFilteredProj && versionFilter.value ? versionFilter.value : undefined
  createScheduleHint.value = ''
  createForm.value = {
    project_id: defaultPid,
    version_id: initVersionId,
    sprint_id: initSprintId,
    title: '',
    req_type: 'feature',
    priority: 'P1',
    status: 'ready',
    owner_id: userStore.userInfo?.id || undefined,
    dev_owner_id: undefined,
    qa_owner_id: undefined,
    estimate_hours: 8,
    planned_start: '',
    planned_end: '',
    platform_tags: [],
    description: '',
  }
  createModalOpen.value = true
  await loadCreateModalContainers(defaultPid)
  if (initSprintId) {
    onCreateModalSprintChange(initSprintId)
  }
}

async function submitCreateModal() {
  if (!createForm.value.title.trim()) {
    message.warning('请输入需求标题')
    return
  }
  creatingModal.value = true
  try {
    const created = await requirementApi.create({
      project_id: createForm.value.project_id || null,
      version_id: createForm.value.project_id ? createForm.value.version_id || null : null,
      sprint_id: createForm.value.project_id ? createForm.value.sprint_id || null : null,
      title: createForm.value.title.trim(),
      req_type: createForm.value.req_type,
      priority: createForm.value.priority,
      status: createForm.value.status,
      owner_id: createForm.value.owner_id || null,
      dev_owner_id: createForm.value.dev_owner_id || null,
      qa_owner_id: createForm.value.qa_owner_id || null,
      estimate_hours: createForm.value.estimate_hours ?? 0,
      planned_start: createForm.value.planned_start || null,
      planned_end: createForm.value.planned_end || null,
      platform_tags: createForm.value.platform_tags || [],
      description: createForm.value.description.trim() || null,
    })
    createModalOpen.value = false
    message.success(
      created.is_scope_change
        ? `已创建 ${created.req_code}（锁基线后自动标记基线插单）`
        : created.project_id
          ? `已创建 ${created.req_code}`
          : `已创建 ${created.req_code}（存入未立项公共需求池）`
    )
    await fetchList()
    openReqDrawer(created.id)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建需求失败')
  } finally {
    creatingModal.value = false
  }
}

async function handleQuickCreate() {
  const title = quickTitle.value.trim()
  if (!title) {
    message.warning('请输入需求标题')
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
    const created = await requirementApi.create({
      project_id: pid || null,
      version_id: matchActiveProj && versionFilter.value ? versionFilter.value : undefined,
      sprint_id:
        matchActiveProj && sprintFilter.value && sprintFilter.value !== '__backlog__'
          ? sprintFilter.value
          : undefined,
      title,
      req_type: quickReqType.value,
      priority: quickPriority.value,
      status: 'ready',
    })
    message.success(created.project_id ? `已创建 ${created.req_code}` : `已创建 ${created.req_code}（存入未立项池）`)
    await fetchList()
  } catch (e: any) {
    quickTitle.value = title
    message.error(e?.response?.data?.detail || '创建需求失败')
  } finally {
    creating.value = false
  }
}

async function updateReqInline(row: WIRequirementItem, patch: Record<string, any>) {
  activeCell.value = null
  const prevEnd = row.planned_end
  try {
    const updated = await requirementApi.update(row.id, patch)
    const idx = items.value.findIndex((x) => x.id === row.id)
    if (idx >= 0) {
      items.value[idx] = { ...items.value[idx], ...updated }
    } else {
      Object.assign(row, updated)
    }
    if ('sprint_id' in patch && patch.sprint_id && !prevEnd && updated.planned_end) {
      message.success(`已排入迭代并自动同步截止日 ${updated.planned_end}`)
    }
    syncKanban()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新失败')
    await fetchList()
  }
}

async function handleStatusChange(row: WIRequirementItem, status: string) {
  await updateReqInline(row, { status })
}

async function onKanbanDrop(targetStatus: string, evt: any) {
  const added = evt?.added?.element as WIRequirementItem | undefined
  if (!added || added.status === targetStatus) return
  if (added.can_edit === false) {
    message.warning('当前项目处于只读态，无权更改需求状态')
    syncKanban()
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
    batchOwnerId.value === undefined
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
    if (batchOwnerId.value !== undefined) payload.owner_id = batchOwnerId.value || null
    const res = await requirementApi.batchUpdate(payload)
    message.success(`已批量更新 ${res.updated} 条需求`)
    selectedIds.value = []
    batchProjectId.value = undefined
    batchVersionId.value = undefined
    batchSprintId.value = undefined
    batchVersions.value = []
    batchSprints.value = []
    batchStatus.value = undefined
    batchPriority.value = undefined
    batchOwnerId.value = undefined
    await fetchList()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '批量更新失败')
  } finally {
    batchApplying.value = false
  }
}

function currentDrawerSnapshot() {
  if (!drawerOpen.value) return null
  if (drawerEntity.value === 'requirement' && activeReqId.value) {
    const found = items.value.find((r) => r.id === activeReqId.value)
    return { type: 'requirement' as const, id: activeReqId.value, label: found?.req_code || '上一需求' }
  }
  if (drawerEntity.value === 'task' && activeTaskId.value) {
    return { type: 'task' as const, id: activeTaskId.value, label: '上一任务' }
  }
  return null
}

function openReqDrawer(id: string, fromDrawerJump = false) {
  if (fromDrawerJump) {
    const snap = currentDrawerSnapshot()
    if (snap && !(snap.type === 'requirement' && snap.id === id)) {
      drawerStack.value.push(snap)
    }
  } else {
    drawerStack.value = []
  }
  drawerEntity.value = 'requirement'
  activeReqId.value = id
  drawerOpen.value = true
  if (route.query.reqId !== id) {
    router.replace({ query: { ...route.query, reqId: id } }).catch(() => {})
  }
}

function openTaskInDrawer(taskId: string, fromDrawerJump = false) {
  if (fromDrawerJump) {
    const snap = currentDrawerSnapshot()
    if (snap && !(snap.type === 'task' && snap.id === taskId)) {
      drawerStack.value.push(snap)
    }
  } else {
    drawerStack.value = []
  }
  drawerEntity.value = 'task'
  activeTaskId.value = taskId
  drawerOpen.value = true
}

function popDrawerStack() {
  const prev = drawerStack.value.pop()
  if (!prev) return
  if (prev.type === 'requirement') {
    drawerEntity.value = 'requirement'
    activeReqId.value = prev.id
    if (route.query.reqId !== prev.id) {
      router.replace({ query: { ...route.query, reqId: prev.id } }).catch(() => {})
    }
  } else {
    drawerEntity.value = 'task'
    activeTaskId.value = prev.id
  }
}

function closeDrawer() {
  drawerOpen.value = false
  drawerStack.value = []
  if (route.query.reqId) {
    const nextQ = { ...route.query }
    delete nextQ.reqId
    router.replace({ query: nextQ }).catch(() => {})
  }
}

function getRowClassName(record: WIRequirementItem) {
  const cls: string[] = []
  if (record.priority === 'P0') cls.push('wi-row-p0')
  else if (record.priority === 'P1') cls.push('wi-row-p1')
  if (drawerOpen.value && drawerEntity.value === 'requirement' && record.id === activeReqId.value) {
    cls.push('wi-active-row')
  }
  return cls.join(' ')
}

function getCustomRow(record: WIRequirementItem) {
  return {
    style: { cursor: 'pointer' },
    onClick: (e: MouseEvent) => {
      const target = e.target as HTMLElement | null
      if (target?.closest('.inline-edit-wrap, .ant-table-selection-column, .ant-checkbox-wrapper, .ant-table-row-expand-icon, input, button, a, .ant-select, .ant-dropdown-trigger')) {
        return
      }
      openReqDrawer(record.id)
    },
  }
}

function handleDelete(row: WIRequirementItem) {
  Modal.confirm({
    title: `删除需求 ${row.req_code}？`,
    content: row.title,
    okType: 'danger',
    onOk: async () => {
      await requirementApi.delete(row.id)
      message.success('已删除')
      if (activeReqId.value === row.id) closeDrawer()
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
  if (!h) return false
  return Boolean(h.closest('input, textarea, [contenteditable="true"], .ql-editor'))
}

function handleKeydown(e: KeyboardEvent) {
  if (!drawerOpen.value || hasVisibleModal() || isEditableTarget(e.target)) return
  if (e.metaKey || e.ctrlKey || e.altKey) return
  if (e.key === 'Escape') {
    closeDrawer()
  } else if (e.key === 'c' || e.key === 'C') {
    e.preventDefault()
    if (drawerEntity.value === 'requirement') reqDetailRef.value?.focusComment()
    else taskDetailRef.value?.focusComment()
  } else if (drawerEntity.value === 'requirement' && (e.key === 'j' || e.key === 'J')) {
    if (activeIdx.value >= 0 && activeIdx.value < items.value.length - 1) {
      openReqDrawer(items.value[activeIdx.value + 1].id)
    }
  } else if (drawerEntity.value === 'requirement' && (e.key === 'k' || e.key === 'K')) {
    if (activeIdx.value > 0) {
      openReqDrawer(items.value[activeIdx.value - 1].id)
    }
  }
}

function handleResize() {
  windowWidth.value = window.innerWidth
}

watch(
  () => route.query.reqId,
  (val) => {
    if (val && typeof val === 'string' && val !== activeReqId.value) {
      drawerEntity.value = 'requirement'
      activeReqId.value = val
      drawerOpen.value = true
    } else if (!val && drawerOpen.value && drawerEntity.value === 'requirement') {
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
  if (typeof route.query.reqId === 'string' && route.query.reqId) {
    openReqDrawer(route.query.reqId)
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
  window.removeEventListener('resize', handleResize)
})
</script>

<template>
  <div class="req-page">
    <!-- 第 1 行：标题 + 高频视角胶囊 + 视图切换 + 新建需求 -->
    <div class="top-bar">
      <div class="tb-left">
        <h2 class="page-title">需求池</h2>
        <div class="scope-pills">
          <button type="button" class="pill-btn" :class="{ active: activeScope === 'all' }" @click="switchScope('all')">
            全部 <span>{{ facets.all ?? total }}</span>
          </button>
          <button type="button" class="pill-btn" :class="{ active: activeScope === 'unassigned' }" @click="switchScope('unassigned')">
            未立项池 <span>{{ facets.unassigned ?? 0 }}</span>
          </button>
          <button type="button" class="pill-btn" :class="{ active: activeScope === 'mine' }" @click="switchScope('mine')">
            我负责的 <span>{{ facets.mine ?? 0 }}</span>
          </button>
          <button type="button" class="pill-btn" :class="{ active: activeScope === 'pending_review' }" @click="switchScope('pending_review')">
            评审中 <span>{{ facets.pending_review ?? 0 }}</span>
          </button>
          <button v-if="(facets.changed || 0) > 0 || activeScope === 'changed'" type="button" class="pill-btn warn" :class="{ active: activeScope === 'changed' }" @click="switchScope('changed')">
            已变更 <span>{{ facets.changed ?? 0 }}</span>
          </button>
          <button v-if="(facets.scope_change || 0) > 0 || activeScope === 'scope_change'" type="button" class="pill-btn warn" :class="{ active: activeScope === 'scope_change' }" @click="switchScope('scope_change')">
            基线插单 <span>{{ facets.scope_change ?? 0 }}</span>
          </button>
          <button v-if="(facets.overdue || 0) > 0 || activeScope === 'overdue'" type="button" class="pill-btn danger" :class="{ active: activeScope === 'overdue' }" @click="switchScope('overdue')">
            已逾期 <span>{{ facets.overdue ?? 0 }}</span>
          </button>
        </div>
      </div>

      <div class="tb-right">
        <a-segmented
          v-model:value="viewMode"
          size="small"
          :options="[
            { label: '清单', value: 'table' },
            { label: '看板', value: 'kanban' },
          ]"
        />
        <a-tooltip title="切换行内回车连续快建栏">
          <a-button size="small" :type="showQuickBar ? 'primary' : 'default'" :ghost="showQuickBar" @click="showQuickBar = !showQuickBar">
            <ThunderboltOutlined /> 快建
          </a-button>
        </a-tooltip>
        <a-button size="small" :loading="exporting" @click="handleExport">
          <template #icon><DownloadOutlined /></template>导出
        </a-button>
        <a-button type="primary" size="small" @click="openCreateModal">
          <template #icon><PlusOutlined /></template>新建需求
        </a-button>
      </div>
    </div>

    <!-- 第 2 行：紧凑高频筛选 + 低频收进「更多筛选」+ 一键重置 -->
    <div class="filter-bar">
      <a-select
        v-model:value="projectId"
        size="small"
        allow-clear
        show-search
        option-filter-prop="label"
        placeholder="所属项目"
        style="width: 170px"
        @change="onProjectFilterChange"
      >
        <a-select-option value="__unassigned__" label="未立项公共需求池">📥 未立项公共池</a-select-option>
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
      <a-select v-model:value="statusFilter" size="small" allow-clear placeholder="状态" style="width: 105px" @change="fetchList">
        <a-select-option v-for="s in REQ_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
      </a-select>
      <a-select v-model:value="priorityFilter" size="small" allow-clear placeholder="优先级" style="width: 86px" @change="fetchList">
        <a-select-option value="P0">P0</a-select-option>
        <a-select-option value="P1">P1</a-select-option>
        <a-select-option value="P2">P2</a-select-option>
        <a-select-option value="P3">P3</a-select-option>
      </a-select>
      <a-select v-model:value="ownerFilter" size="small" allow-clear show-search option-filter-prop="label" placeholder="负责人" style="width: 120px" @change="fetchList">
        <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
      </a-select>
      <a-input v-model:value="keyword" size="small" allow-clear placeholder="搜索编号或需求标题..." style="width: 200px" @press-enter="fetchList" @change="() => !keyword && fetchList()">
        <template #prefix><SearchOutlined /></template>
      </a-input>

      <a-popover trigger="click" placement="bottomLeft">
        <template #content>
          <div style="width: 240px; display: flex; flex-direction: column; gap: 10px; padding: 4px 0">
            <div>
              <div style="font-size: 12px; color: rgba(255,255,255,0.55); margin-bottom: 4px">需求类型</div>
              <a-select v-model:value="reqTypeFilter" size="small" allow-clear placeholder="全部类型" style="width: 100%" :options="REQ_TYPE_OPTIONS" @change="fetchList" />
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

      <a-button v-if="hasActiveFilters" type="link" size="small" style="padding: 0 4px" @click="resetFilters">重置</a-button>

      <div class="fb-right">
        <span class="total-txt">共 {{ total }} 条</span>
        <a-button type="text" size="small" @click="fetchList"><ReloadOutlined /></a-button>
      </div>
    </div>

    <!-- 按需展开的连续回车快建栏（默认收起不占首屏高度） -->
    <div v-if="showQuickBar" class="quick-create-bar">
      <a-select v-model:value="quickProjectId" size="small" allow-clear show-search option-filter-prop="label" placeholder="归属项目（留空进未立项池）" style="width: 185px">
        <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
      </a-select>
      <a-select v-model:value="quickReqType" size="small" style="width: 102px" :options="REQ_TYPE_OPTIONS" />
      <a-select v-model:value="quickPriority" size="small" style="width: 72px">
        <a-select-option value="P0">P0</a-select-option>
        <a-select-option value="P1">P1</a-select-option>
        <a-select-option value="P2">P2</a-select-option>
        <a-select-option value="P3">P3</a-select-option>
      </a-select>
      <a-input
        ref="quickInputRef"
        v-model:value="quickTitle"
        size="small"
        placeholder="输入需求标题按 Enter 连续快速录入（自动保持焦点）..."
        style="flex: 1"
        @press-enter="handleQuickCreate"
      />
      <a-button type="primary" size="small" :loading="creating" @click="handleQuickCreate">录入</a-button>
    </div>

    <!-- 清单视图 -->
    <div v-if="viewMode === 'table'" class="table-wrap">
      <a-table
        :data-source="items"
        :loading="loading"
        row-key="id"
        size="small"
        :scroll="{ x: 1040 }"
        :custom-row="getCustomRow"
        :row-class-name="getRowClassName"
        :row-selection="{
          selectedRowKeys: selectedIds,
          onChange: (keys: any[]) => { selectedIds = keys.map(String) },
          getCheckboxProps: (record: WIRequirementItem) => ({ disabled: record.can_edit === false }),
        }"
        :pagination="{ pageSize: 30, showSizeChanger: true, showTotal: (t: number) => `共 ${t} 条` }"
      >
        <template #expandedRowRender="{ record }">
          <div class="exp-box">
            <div v-if="(record.tasks_preview || []).length" class="exp-list">
              <div v-for="t in record.tasks_preview" :key="t.id" class="exp-row" :style="{ paddingLeft: `${((t.depth || 1) - 1) * 18}px` }">
                <a-tag :color="t.task_type === 'test' ? 'purple' : 'blue'" style="margin: 0">{{ t.task_code }}</a-tag>
                <span v-if="(t.depth || 1) > 1" class="depth-tag">L{{ t.depth }}</span>
                <a class="title-link" @click.stop="openTaskInDrawer(t.id, false)">{{ t.title }}</a>
                <a-tag v-if="t.is_blocked" color="red" style="margin: 0">🚧 阻塞</a-tag>
                <span class="muted">{{ t.assignee?.full_name || t.assignee?.username || '未指派' }} · {{ t.estimate_hours ?? 0 }}h</span>
                <a-tag style="margin: 0">{{ taskStatusMap[t.status] || t.status }}</a-tag>
              </div>
            </div>
            <div v-else class="muted">暂无拆分子任务，点击此行打开工作台可一键多端智能拆分</div>
          </div>
        </template>

        <a-table-column title="编号" data-index="req_code" width="96">
          <template #default="{ record }">
            <a class="code-link" @click.stop="openReqDrawer(record.id)">{{ record.req_code }}</a>
          </template>
        </a-table-column>

        <a-table-column title="需求标题" key="title" :ellipsis="true">
          <template #default="{ record }">
            <div class="title-cell">
              <a-tag v-if="record.req_type === 'epic'" color="purple" style="margin: 0; flex-shrink: 0">Epic</a-tag>
              <a class="title-link" :title="record.title" @click.stop="openReqDrawer(record.id)">{{ record.title }}</a>
              <a-tag v-if="(record.change_count || 0) > 0" color="orange" style="margin: 0; flex-shrink: 0">v{{ record.spec_version }}</a-tag>
              <a-tag v-if="record.is_scope_change" color="volcano" style="margin: 0; flex-shrink: 0">插单</a-tag>
              <span v-if="record.is_overdue" class="overdue-badge">逾期</span>
            </div>
          </template>
        </a-table-column>

        <a-table-column title="所属项目" key="proj" width="145" :ellipsis="true">
          <template #default="{ record }">
            <a v-if="record.project_id" class="proj-link" @click.stop="router.push(`/management/projects/${record.project_id}?tab=work_items`)">
              {{ projMap[record.project_id] || '-' }}
            </a>
            <span v-else class="pool-badge">未立项池</span>
          </template>
        </a-table-column>

        <a-table-column title="类型" key="req_type" width="84">
          <template #default="{ record }">
            <a-tag :color="typeMap[record.req_type]?.color || 'default'" style="margin: 0">{{ typeMap[record.req_type]?.label || record.req_type }}</a-tag>
          </template>
        </a-table-column>

        <a-table-column title="优先级" data-index="priority" width="72">
          <template #default="{ record }">
            <div class="inline-edit-wrap" @click.stop>
              <a-select
                v-if="activeCell === `req:${record.id}:priority`"
                :value="record.priority"
                size="small"
                default-open
                autofocus
                style="width: 64px"
                @change="(v: any) => updateReqInline(record, { priority: String(v) })"
                @dropdown-visible-change="(o: boolean) => !o && (activeCell = null)"
              >
                <a-select-option value="P0">P0</a-select-option>
                <a-select-option value="P1">P1</a-select-option>
                <a-select-option value="P2">P2</a-select-option>
                <a-select-option value="P3">P3</a-select-option>
              </a-select>
              <span v-else class="inline-cell-pill" :class="{ 'is-editable': record.can_edit !== false }" @click="activateCell(record, `req:${record.id}:priority`)">
                <a-tag :color="record.priority === 'P0' ? 'red' : record.priority === 'P1' ? 'orange' : 'blue'" style="margin: 0">{{ record.priority }}</a-tag>
              </span>
            </div>
          </template>
        </a-table-column>

        <a-table-column title="状态" key="status" width="102">
          <template #default="{ record }">
            <div class="inline-edit-wrap" @click.stop>
              <a-select
                v-if="activeCell === `req:${record.id}:status`"
                :value="record.status"
                size="small"
                default-open
                autofocus
                style="width: 96px"
                @change="(v: any) => updateReqInline(record, { status: String(v) })"
                @dropdown-visible-change="(o: boolean) => !o && (activeCell = null)"
              >
                <a-select-option v-for="s in REQ_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
              </a-select>
              <span v-else class="inline-cell-pill" :class="{ 'is-editable': record.can_edit !== false }" @click="activateCell(record, `req:${record.id}:status`)">
                <a-tag :color="reqStatusMeta(record.status).color" style="margin: 0">{{ reqStatusMeta(record.status).label }}</a-tag>
              </span>
            </div>
          </template>
        </a-table-column>

        <a-table-column title="所属迭代" key="sprint" width="122">
          <template #default="{ record }">
            <span v-if="!record.project_id" class="muted">-</span>
            <div v-else class="inline-edit-wrap" @click.stop>
              <a-select
                v-if="activeCell === `req:${record.id}:sprint`"
                :value="record.sprint_id || ''"
                size="small"
                default-open
                autofocus
                style="width: 114px"
                @change="(v: any) => updateReqInline(record, { sprint_id: v || null })"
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
                @click="activateCell(record, `req:${record.id}:sprint`)"
              >
                <a-tag v-if="record.sprint_id" color="blue" style="margin: 0">{{ sprintNameLookup[record.sprint_id] || '已排迭代' }}</a-tag>
                <span v-else>未排迭代</span>
              </span>
            </div>
          </template>
        </a-table-column>

        <a-table-column title="执行与质量进度" key="progress" width="165">
          <template #default="{ record }">
            <a-space v-if="(record.task_total || 0) > 0 || (record.case_total || 0) > 0 || record.open_defect_count > 0" :size="4" wrap>
              <a-tag v-if="(record.dev_task_total ?? record.task_total) > 0" color="blue" style="margin: 0">
                研 {{ record.dev_task_done ?? record.task_done }}/{{ record.dev_task_total ?? record.task_total }}
              </a-tag>
              <a-tag v-if="(record.qa_task_total || 0) > 0" color="purple" style="margin: 0">
                测 {{ record.qa_task_done || 0 }}/{{ record.qa_task_total }}
              </a-tag>
              <a-tag v-if="(record.case_total || 0) > 0" color="cyan" style="margin: 0">
                例 {{ record.case_passed || 0 }}/{{ record.case_total }}
              </a-tag>
              <a-tag v-if="record.open_defect_count > 0" color="red" style="margin: 0">{{ record.open_defect_count }} Bug</a-tag>
            </a-space>
            <span v-else class="muted">未拆任务</span>
          </template>
        </a-table-column>

        <a-table-column title="截止日" key="end" width="114">
          <template #default="{ record }">
            <div class="inline-edit-wrap" @click.stop>
              <a-input
                v-if="activeCell === `req:${record.id}:end`"
                v-auto-date-picker
                :value="record.planned_end || ''"
                type="date"
                size="small"
                style="width: 108px"
                @change="(e: any) => updateReqInline(record, { planned_end: e.target.value || null })"
                @keydown.esc.stop="activeCell = null"
                @blur="activeCell = null"
              />
              <span
                v-else
                class="inline-cell-pill"
                :class="{ 'is-editable': record.can_edit !== false, 'is-empty': !record.planned_end, 'is-overdue': record.is_overdue }"
                @click="activateCell(record, `req:${record.id}:end`)"
              >
                {{ record.planned_end || '设截止日' }}
              </span>
            </div>
          </template>
        </a-table-column>

        <a-table-column title="工时" width="66">
          <template #default="{ record }">
            <span :class="{ muted: !(record.tasks_hours_total || record.estimate_hours || record.story_points) }">
              {{ record.tasks_hours_total > 0 ? record.tasks_hours_total : (record.estimate_hours ?? record.story_points ?? 0) }}h
            </span>
          </template>
        </a-table-column>

        <a-table-column title="负责人" key="owner" width="102" :ellipsis="true">
          <template #default="{ record }">
            <div class="inline-edit-wrap" @click.stop>
              <a-select
                v-if="activeCell === `req:${record.id}:owner`"
                :value="record.owner_id || undefined"
                size="small"
                allow-clear
                show-search
                option-filter-prop="label"
                default-open
                autofocus
                style="width: 96px"
                @change="(v: any) => updateReqInline(record, { owner_id: v || null })"
                @dropdown-visible-change="(o: boolean) => !o && (activeCell = null)"
              >
                <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
              </a-select>
              <span
                v-else
                class="inline-cell-pill"
                :class="{ 'is-editable': record.can_edit !== false, 'is-empty': !record.owner_id }"
                @click="activateCell(record, `req:${record.id}:owner`)"
              >
                {{ (record.owner_id && userNameMap[record.owner_id]) || record.owner?.full_name || record.owner?.username || '未指派' }}
              </span>
            </div>
          </template>
        </a-table-column>

        <a-table-column title="操作" key="action" width="54" align="center">
          <template #default="{ record }">
            <a-button v-if="record.can_edit !== false" type="text" size="small" danger @click.stop="handleDelete(record)"><DeleteOutlined /></a-button>
          </template>
        </a-table-column>
      </a-table>
    </div>

    <!-- 柔性 8 态看板视图 -->
    <div v-else class="kanban-board">
      <div v-for="col in KANBAN_COLS" :key="col.key" class="kb-col">
        <div class="kb-head" :style="{ borderTopColor: col.color }">
          <span>{{ col.label }}</span>
          <a-badge :count="kanbanBuckets[col.key]?.length || 0" :number-style="{ backgroundColor: col.color }" />
        </div>
        <draggable v-model="kanbanBuckets[col.key]" group="reqs-board" item-key="id" class="kb-list" @change="(e: any) => onKanbanDrop(col.key, e)">
          <template #item="{ element }">
            <div class="kb-card" :class="{ 'kb-card-active': drawerOpen && drawerEntity === 'requirement' && element.id === activeReqId }" @click="openReqDrawer(element.id)">
              <div class="kbc-top">
                <span class="code-link">{{ element.req_code }}</span>
                <a-space :size="4">
                  <a-tag v-if="(element.change_count || 0) > 0" color="orange" size="small" style="margin: 0">v{{ element.spec_version }}</a-tag>
                  <a-tag :color="element.priority === 'P0' ? 'red' : element.priority === 'P1' ? 'orange' : 'blue'" size="small" style="margin: 0">{{ element.priority }}</a-tag>
                </a-space>
              </div>
              <div class="kbc-title">{{ element.title }}</div>
              <div class="kbc-foot">
                <span>{{ element.owner?.full_name || element.owner?.username || '未指派' }}</span>
                <span>{{ element.tasks_hours_total > 0 ? element.tasks_hours_total : (element.estimate_hours ?? 0) }}h</span>
              </div>
            </div>
          </template>
        </draggable>
      </div>
    </div>

    <!-- 底部悬浮毛玻璃批量操作条（对齐 DefectList v3.1，勾选不挤压表格） -->
    <transition name="batch-float">
      <div v-if="selectedIds.length > 0 && viewMode === 'table'" class="floating-batch-bar">
        <span class="batch-cnt">已选 <strong>{{ selectedIds.length }}</strong> 项</span>
        <a-select
          v-model:value="batchProjectId"
          size="small"
          allow-clear
          show-search
          option-filter-prop="label"
          placeholder="归入项目 / 立项"
          style="width: 150px"
          @change="(v: any) => onBatchProjectChange(v)"
        >
          <a-select-option value="__unassigned__" label="退回未立项池">退回未立项池</a-select-option>
          <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
        </a-select>
        <template v-if="batchProjectId && batchProjectId !== '__unassigned__'">
          <a-select v-model:value="batchVersionId" size="small" allow-clear placeholder="目标版本" style="width: 108px">
            <a-select-option v-for="v in batchVersions" :key="v.id" :value="v.id">{{ v.version_number }}</a-select-option>
          </a-select>
          <a-select v-model:value="batchSprintId" size="small" allow-clear placeholder="直接排迭代" style="width: 126px" @change="(v: any) => onBatchSprintSelect(v)">
            <a-select-option v-for="sp in batchSprints" :key="sp.id" :value="sp.id">{{ sp.name }}</a-select-option>
          </a-select>
        </template>
        <template v-else-if="projectId && projectId !== '__unassigned__' && !batchProjectId">
          <a-select v-model:value="batchVersionId" size="small" allow-clear placeholder="归入版本" style="width: 108px">
            <a-select-option value="">清除版本</a-select-option>
            <a-select-option v-for="v in filterVersions" :key="v.id" :value="v.id">{{ v.version_number }}</a-select-option>
          </a-select>
          <a-select v-model:value="batchSprintId" size="small" allow-clear placeholder="排入迭代" style="width: 126px" @change="(v: any) => onBatchSprintSelect(v)">
            <a-select-option value="">移出迭代</a-select-option>
            <a-select-option v-for="sp in filterSprints" :key="sp.id" :value="sp.id">{{ sp.name }}</a-select-option>
          </a-select>
        </template>
        <a-select v-model:value="batchStatus" size="small" allow-clear placeholder="修改状态" style="width: 102px">
          <a-select-option v-for="s in REQ_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
        </a-select>
        <a-select v-model:value="batchPriority" size="small" allow-clear placeholder="优先级" style="width: 82px">
          <a-select-option value="P0">P0</a-select-option>
          <a-select-option value="P1">P1</a-select-option>
          <a-select-option value="P2">P2</a-select-option>
          <a-select-option value="P3">P3</a-select-option>
        </a-select>
        <a-select v-model:value="batchOwnerId" size="small" allow-clear show-search option-filter-prop="label" placeholder="转派负责人" style="width: 118px">
          <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
        </a-select>
        <a-button type="primary" size="small" :loading="batchApplying" @click="applyBatch">应用修改</a-button>
        <a-button type="text" size="small" style="color: rgba(255,255,255,0.55)" @click="selectedIds = []">取消</a-button>
      </div>
    </transition>

    <!-- 标准「新建需求」弹窗 -->
    <a-modal
      v-model:open="createModalOpen"
      title="新建需求"
      width="640px"
      ok-text="创建并打开"
      :confirm-loading="creatingModal"
      @ok="submitCreateModal"
    >
      <a-form layout="vertical" size="small">
        <a-form-item label="需求标题" required>
          <a-input v-model:value="createForm.title" placeholder="简明清晰描述业务需求目标..." @press-enter="submitCreateModal" />
        </a-form-item>
        <div style="display: grid; grid-template-columns: 2fr 1fr 1fr; gap: 10px">
          <a-form-item label="归属项目（可留空存入未立项公共池）">
            <a-select
              v-model:value="createForm.project_id"
              allow-clear
              show-search
              option-filter-prop="label"
              placeholder="📥 未立项公共需求池"
              @change="(v: any) => onCreateModalProjectChange(v)"
            >
              <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="需求类型">
            <a-select v-model:value="createForm.req_type" :options="REQ_TYPE_OPTIONS" />
          </a-form-item>
          <a-form-item label="优先级">
            <a-select v-model:value="createForm.priority">
              <a-select-option value="P0">P0</a-select-option>
              <a-select-option value="P1">P1</a-select-option>
              <a-select-option value="P2">P2</a-select-option>
              <a-select-option value="P3">P3</a-select-option>
            </a-select>
          </a-form-item>
        </div>
        <div v-if="createForm.project_id" style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px">
          <a-form-item label="排入迭代（选后自动带出版本与排期日）">
            <a-select
              v-model:value="createForm.sprint_id"
              allow-clear
              placeholder="暂留需求池（Backlog）"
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
        <div style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 10px">
          <a-form-item label="产品/总负责人">
            <a-select v-model:value="createForm.owner_id" allow-clear show-search option-filter-prop="label" placeholder="默认本人">
              <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="研发负责人">
            <a-select v-model:value="createForm.dev_owner_id" allow-clear show-search option-filter-prop="label" placeholder="可选">
              <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="测试负责人">
            <a-select v-model:value="createForm.qa_owner_id" allow-clear show-search option-filter-prop="label" placeholder="可选">
              <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
            </a-select>
          </a-form-item>
        </div>
        <div style="display: grid; grid-template-columns: 1fr 1fr 1fr 1fr; gap: 8px">
          <a-form-item label="初始状态">
            <a-select v-model:value="createForm.status">
              <a-select-option v-for="s in REQ_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="预估工时 (h)">
            <a-input-number v-model:value="createForm.estimate_hours" :min="0" :step="4" style="width: 100%" />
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
        <a-form-item label="涉及端侧">
          <a-select v-model:value="createForm.platform_tags" mode="multiple" placeholder="可选：如 Web 前端、后端服务、Android..." :options="PLATFORM_TAG_OPTIONS" />
        </a-form-item>
        <a-form-item label="需求背景与说明（创建后可在详情粘贴截图与添加验收标准）">
          <a-textarea v-model:value="createForm.description" :rows="3" placeholder="填写核心业务规则、目标用户与范围..." />
        </a-form-item>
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
      <RequirementDetailContent
        v-if="drawerOpen && drawerEntity === 'requirement' && activeReqId"
        ref="reqDetailRef"
        :requirement-id="activeReqId"
        mode="drawer"
        :nav-back-label="navBackLabel"
        :can-prev="activeIdx > 0"
        :can-next="activeIdx >= 0 && activeIdx < items.length - 1"
        :index-label="activeIdx >= 0 ? `${activeIdx + 1}/${items.length}` : ''"
        @close="closeDrawer"
        @nav-back="popDrawerStack"
        @prev="activeIdx > 0 && openReqDrawer(items[activeIdx - 1].id)"
        @next="activeIdx < items.length - 1 && openReqDrawer(items[activeIdx + 1].id)"
        @open-fullscreen="(id) => router.push(`/requirements/${id}`)"
        @open-requirement="(id) => openReqDrawer(id, true)"
        @open-task="(id) => openTaskInDrawer(id, true)"
        @updated="fetchList"
        @deleted="() => { closeDrawer(); fetchList() }"
      />
      <TaskDetailContent
        v-else-if="drawerOpen && drawerEntity === 'task' && activeTaskId"
        ref="taskDetailRef"
        :task-id="activeTaskId"
        mode="drawer"
        :nav-back-label="navBackLabel"
        @close="closeDrawer"
        @nav-back="popDrawerStack"
        @open-fullscreen="(id) => router.push(`/tasks/${id}`)"
        @open-task="(id) => openTaskInDrawer(id, true)"
        @open-requirement="(id) => openReqDrawer(id, true)"
        @updated="fetchList"
        @deleted="() => { closeDrawer(); fetchList() }"
      />
    </a-drawer>
  </div>
</template>

<style scoped>
.req-page {
  flex: 1;
  min-height: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: 10px;
  overflow: hidden;
  color: rgba(255, 255, 255, 0.9);
}
.top-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.tb-left,
.tb-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.page-title {
  margin: 0 4px 0 0;
  font-size: 17px;
  font-weight: 700;
  color: rgba(255, 255, 255, 0.92);
}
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
.pill-btn span {
  font-size: 11px;
  padding: 0 5px;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.08);
}
.pill-btn.active { background: rgba(24, 144, 255, 0.22); border-color: #1890ff; color: #69b1ff; font-weight: 600; }
.pill-btn.warn.active { background: rgba(245, 158, 11, 0.2); border-color: #f59e0b; color: #fcd34d; }
.pill-btn.danger.active { background: rgba(239, 68, 68, 0.2); border-color: #ef4444; color: #fca5a5; }

.filter-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}
.fb-right {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 4px;
}
.total-txt { font-size: 12px; color: rgba(255, 255, 255, 0.5); }

.quick-create-bar {
  display: flex;
  gap: 6px;
  background: rgba(255, 255, 255, 0.03);
  padding: 7px 10px;
  border-radius: 8px;
  border: 1px dashed rgba(24, 144, 255, 0.4);
}

.table-wrap {
  flex: 1;
  min-height: 0;
  overflow: auto;
}
.table-wrap :deep(.ant-table-tbody > tr.wi-row-p0 > td:first-child) {
  box-shadow: inset 3px 0 0 #ff4d4f;
}
.table-wrap :deep(.ant-table-tbody > tr.wi-row-p1 > td:first-child) {
  box-shadow: inset 3px 0 0 #fa8c16;
}
.table-wrap :deep(.ant-table-tbody > tr.wi-active-row > td) {
  background: rgba(24, 144, 255, 0.16) !important;
}

.title-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
}
.code-link { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-weight: 600; color: #69b1ff; }
.title-link {
  color: rgba(255, 255, 255, 0.9);
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.title-link:hover { color: #69b1ff; }
.proj-link { color: rgba(255, 255, 255, 0.72); }
.proj-link:hover { color: #69b1ff; }
.pool-badge {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.52);
  background: rgba(255, 255, 255, 0.05);
  padding: 1px 6px;
  border-radius: 4px;
}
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
  border-radius: 3px;
  background: rgba(168, 85, 247, 0.2);
  color: #c084fc;
}
.exp-box { padding: 4px 10px; background: rgba(255, 255, 255, 0.02); border-radius: 6px; }
.exp-list { display: flex; flex-direction: column; gap: 4px; }
.exp-row { display: flex; align-items: center; gap: 8px; font-size: 12px; }
.muted { font-size: 12px; color: rgba(255, 255, 255, 0.42); }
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

.kanban-board {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: repeat(8, minmax(206px, 1fr));
  gap: 10px;
  overflow-x: auto;
  overflow-y: hidden;
}
.kb-col {
  background: rgba(255, 255, 255, 0.025);
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 8px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}
.kb-head {
  padding: 8px 10px;
  font-weight: 600;
  font-size: 13px;
  background: rgba(255, 255, 255, 0.04);
  border-top: 3px solid #3b82f6;
  border-bottom: 1px solid rgba(255, 255, 255, 0.07);
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.kb-list { flex: 1; overflow-y: auto; padding: 8px; display: flex; flex-direction: column; gap: 8px; }
.kb-card { background: #262629; border: 1px solid #333338; border-radius: 7px; padding: 8px 10px; cursor: pointer; }
.kb-card:hover,
.kb-card-active { border-color: #1890ff; background: rgba(24, 144, 255, 0.12); }
.kbc-top,
.kbc-foot { display: flex; justify-content: space-between; align-items: center; font-size: 11px; color: rgba(255, 255, 255, 0.55); }
.kbc-title { font-size: 13px; font-weight: 500; margin: 6px 0; color: rgba(255, 255, 255, 0.9); }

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
