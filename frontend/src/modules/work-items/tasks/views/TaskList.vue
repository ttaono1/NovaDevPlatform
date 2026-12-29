<script setup lang="ts">
/**
 * 全局研发与测试任务中心（/tasks）
 *
 * 完整能力：
 * - 快捷视角胶囊（全部 / 我的待办 / 阻塞中 / 已逾期 / 研发任务 / 测试任务）+ 实时工时汇总条
 * - 三视图切换：3 级父子任务树形清单（L1 -> L2 -> L3 + 多选批量操作） / 状态看板 / 按负责人泳道
 * - 右侧 68% 双栏分屏抽屉（TaskDetailContent / RequirementDetailContent），支持 J/K/Esc 连刷与 ?taskId= 直达
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import { DeleteOutlined, PlusOutlined, ReloadOutlined, SearchOutlined } from '@ant-design/icons-vue'
import draggable from 'vuedraggable'
import { useProjectStore } from '@/stores/project'
import TaskDetailContent from '@/modules/work-items/tasks/components/TaskDetailContent.vue'
import RequirementDetailContent from '@/modules/work-items/requirements/components/RequirementDetailContent.vue'
import {
  PLATFORM_TAG_OPTIONS,
  TASK_STATUS_OPTIONS,
  TASK_TYPE_OPTIONS,
  taskApi,
  type WITaskItem,
} from '@/modules/work-items/api/reqTaskApi'

const route = useRoute()
const router = useRouter()
const projectStore = useProjectStore()

const loading = ref(false)
const items = ref<WITaskItem[]>([])
const total = ref(0)
const facets = ref<Record<string, number>>({})
const summary = ref<Record<string, number>>({})

const viewMode = ref<'table' | 'kanban' | 'lane'>('table')
const activeScope = ref<'all' | 'mine' | 'blocked' | 'overdue' | 'dev' | 'test'>('all')
const projectId = ref<string | undefined>(undefined)
const taskTypeFilter = ref<string | undefined>(undefined)
const statusFilter = ref<string | undefined>(undefined)
const priorityFilter = ref<string | undefined>(undefined)
const platformFilter = ref<string | undefined>(undefined)
const assigneeFilter = ref<string | undefined>(undefined)
const sortBy = ref('created_desc')
const keyword = ref('')

// 极速新建
const quickProjectId = ref<string | undefined>(undefined)
const quickTaskType = ref<string>('dev')
const quickPlatform = ref<string | undefined>('backend')
const quickHours = ref<number>(8)
const quickTitle = ref('')
const creating = ref(false)

// 行内快速新建子任务弹窗（支持 L1 -> L2 -> L3）
const subModalOpen = ref(false)
const subParentTask = ref<WITaskItem | null>(null)
const subTitle = ref('')
const subHours = ref<number>(4)
const subAssigneeId = ref<string | undefined>(undefined)
const creatingSub = ref(false)

// 批量操作
const selectedIds = ref<string[]>([])
const batchProjectId = ref<string | undefined>(undefined)
const batchStatus = ref<string | undefined>(undefined)
const batchPriority = ref<string | undefined>(undefined)
const batchAssigneeId = ref<string | undefined>(undefined)
const batchBlocked = ref<string | undefined>(undefined)
const batchApplying = ref(false)

// 分屏抽屉（支持任务 <-> 子任务 <-> 需求交叉跳转返回导航栈）
const drawerOpen = ref(false)
const drawerEntity = ref<'task' | 'requirement'>('task')
const activeTaskId = ref('')
const activeReqId = ref('')
const drawerStack = ref<Array<{ type: 'task' | 'requirement'; id: string; label: string }>>([])
const windowWidth = ref(typeof window !== 'undefined' ? window.innerWidth : 1440)
const drawerWidth = computed(() => Math.min(1140, Math.max(780, Math.round(windowWidth.value * 0.7))))
const navBackLabel = computed(() => {
  const top = drawerStack.value[drawerStack.value.length - 1]
  return top ? `返回 ${top.label}` : ''
})

// 受控展开行（解决异步拉取数据后 default-expand-all-rows 失效导致 L2/L3 子任务默认全折叠的问题）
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

// 组装 3 级父子任务树（若父任务也在当前筛选集中，则挂入父任务 children，最多 3 级）
const treeItems = computed<WITaskItem[]>(() => {
  const map = new Map<string, WITaskItem & { children?: WITaskItem[] }>()
  for (const t of items.value) {
    map.set(t.id, { ...t, children: undefined })
  }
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

// 按负责人泳道视图（防 L1 父任务与 L2/L3 子任务工时重复累加）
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

const activeIdx = computed(() => items.value.findIndex((x) => x.id === activeTaskId.value))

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
    const res = await taskApi.list({
      project_id: !isUnassigned && projectId.value ? projectId.value : undefined,
      unassigned_project: isUnassigned || undefined,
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
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载任务列表失败')
  } finally {
    loading.value = false
  }
}

function switchScope(sc: typeof activeScope.value) {
  activeScope.value = sc
  fetchList()
}

async function handleQuickCreate() {
  if (!quickTitle.value.trim()) {
    message.warning('请输入任务标题')
    return
  }
  const pid =
    quickProjectId.value === '__unassigned__'
      ? null
      : (quickProjectId.value ?? (projectId.value && projectId.value !== '__unassigned__' ? projectId.value : null))
  creating.value = true
  try {
    const t = await taskApi.create({
      project_id: pid || null,
      title: quickTitle.value.trim(),
      task_type: quickTaskType.value || 'dev',
      platform_tag: quickTaskType.value === 'test' ? 'qa' : quickPlatform.value,
      estimate_hours: quickHours.value || 8,
      status: 'todo',
    })
    quickTitle.value = ''
    message.success(`已创建 ${t.task_code}`)
    await fetchList()
  } catch (e: any) {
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

async function handleStatusChange(row: WITaskItem, status: string) {
  try {
    const res = await taskApi.update(row.id, { status })
    row.status = status
    syncBuckets()
    if (res.all_dev_tasks_done) {
      message.success('所属需求下全部研发任务已完成，可前往需求发起提测！')
    } else {
      message.success('任务状态已更新')
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新失败')
    await fetchList()
  }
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
    if (batchStatus.value !== undefined) payload.status = batchStatus.value
    if (batchPriority.value !== undefined) payload.priority = batchPriority.value
    if (batchAssigneeId.value !== undefined) payload.assignee_id = batchAssigneeId.value || null
    if (batchBlocked.value !== undefined) payload.is_blocked = batchBlocked.value === 'true'
    const res = await taskApi.batchUpdate(payload)
    message.success(`已批量更新 ${res.updated} 条任务`)
    selectedIds.value = []
    batchProjectId.value = undefined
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
  return drawerOpen.value && drawerEntity.value === 'task' && record.id === activeTaskId.value ? 'wi-active-row' : ''
}

function getCustomRow(record: WITaskItem) {
  return {
    style: { cursor: 'pointer' },
    onClick: (e: MouseEvent) => {
      const target = e.target as HTMLElement | null
      if (target?.closest('.ant-table-selection-column, .ant-checkbox-wrapper, .ant-table-row-expand-icon, input, button, a, .ant-select, .ant-dropdown-trigger')) {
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
  if (e.key === 'Escape') {
    closeDrawer()
  } else if (drawerEntity.value === 'task' && (e.key === 'j' || e.key === 'J')) {
    if (activeIdx.value >= 0 && activeIdx.value < items.value.length - 1) {
      openTaskDrawer(items.value[activeIdx.value + 1].id)
    }
  } else if (drawerEntity.value === 'task' && (e.key === 'k' || e.key === 'K')) {
    if (activeIdx.value > 0) {
      openTaskDrawer(items.value[activeIdx.value - 1].id)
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
    <!-- 顶部标题 + 三视图切换 + 汇总工时条 -->
    <div class="page-head">
      <div class="ph-left">
        <h2>研发与测试任务（TASK）</h2>
        <a-tag color="blue">共 {{ total }} 条</a-tag>
        <a-segmented
          v-model:value="viewMode"
          size="small"
          :options="[
            { label: '树形清单', value: 'table' },
            { label: '敏捷看板', value: 'kanban' },
            { label: '按人泳道', value: 'lane' },
          ]"
        />
        <a-button v-if="viewMode === 'table' && allExpandableIds.length > 0" size="small" @click="toggleExpandAll">
          {{ expandedRowKeys.length > 0 ? '折叠全部子任务' : '展开全部子任务' }}
        </a-button>
      </div>
      <div class="summary-strip">
        <span>完成 <strong>{{ summary.done_count ?? 0 }}/{{ summary.total ?? total }}</strong></span>
        <span>预估 <strong>{{ summary.estimate_hours_total ?? 0 }}h</strong></span>
        <span>实际 <strong>{{ summary.actual_hours_total ?? 0 }}h</strong></span>
        <span v-if="(summary.blocked_count || 0) > 0" class="sum-red">阻塞 {{ summary.blocked_count }}</span>
        <span v-if="(summary.overdue_count || 0) > 0" class="sum-orange">逾期 {{ summary.overdue_count }}</span>
        <a-button size="small" @click="fetchList"><ReloadOutlined /></a-button>
      </div>
    </div>

    <!-- 快捷视角胶囊 -->
    <div class="scope-pills">
      <button type="button" class="pill-btn" :class="{ active: activeScope === 'all' }" @click="switchScope('all')">
        全部 <span>{{ facets.all ?? total }}</span>
      </button>
      <button type="button" class="pill-btn" :class="{ active: activeScope === 'mine' }" @click="switchScope('mine')">
        👤 我的待办 <span>{{ facets.mine ?? 0 }}</span>
      </button>
      <button type="button" class="pill-btn danger" :class="{ active: activeScope === 'blocked' }" @click="switchScope('blocked')">
        🚧 阻塞中 <span>{{ facets.blocked ?? 0 }}</span>
      </button>
      <button type="button" class="pill-btn warn" :class="{ active: activeScope === 'overdue' }" @click="switchScope('overdue')">
        ⚠️ 已逾期 <span>{{ facets.overdue ?? 0 }}</span>
      </button>
      <button type="button" class="pill-btn" :class="{ active: activeScope === 'dev' }" @click="switchScope('dev')">
        💻 研发任务 <span>{{ facets.dev ?? 0 }}</span>
      </button>
      <button type="button" class="pill-btn" :class="{ active: activeScope === 'test' }" @click="switchScope('test')">
        🧪 测试任务 <span>{{ facets.test ?? 0 }}</span>
      </button>
    </div>

    <!-- 多维筛选条 -->
    <div class="filter-bar">
      <a-select v-model:value="projectId" size="small" allow-clear show-search option-filter-prop="label" placeholder="所属项目" style="width: 170px" @change="fetchList">
        <a-select-option value="__unassigned__" label="独立任务">📥 无归属项目</a-select-option>
        <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
      </a-select>
      <a-select v-model:value="taskTypeFilter" size="small" allow-clear placeholder="类型" style="width: 100px" :options="TASK_TYPE_OPTIONS" @change="fetchList" />
      <a-select v-model:value="platformFilter" size="small" allow-clear placeholder="端侧" style="width: 98px" :options="PLATFORM_TAG_OPTIONS" @change="fetchList" />
      <a-select v-model:value="statusFilter" size="small" allow-clear placeholder="状态" style="width: 100px" @change="fetchList">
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
      <a-select v-model:value="sortBy" size="small" style="width: 118px" @change="fetchList">
        <a-select-option value="created_desc">最新创建</a-select-option>
        <a-select-option value="updated_desc">最近更新</a-select-option>
        <a-select-option value="priority_asc">优先级最高</a-select-option>
        <a-select-option value="planned_end_asc">截止最早</a-select-option>
      </a-select>
      <a-input v-model:value="keyword" size="small" allow-clear placeholder="搜索编号/标题" style="width: 160px" @press-enter="fetchList" @change="() => !keyword && fetchList()">
        <template #prefix><SearchOutlined /></template>
      </a-input>
    </div>

    <!-- 极速新建栏 -->
    <div class="quick-create-bar">
      <a-select v-model:value="quickProjectId" size="small" allow-clear show-search option-filter-prop="label" placeholder="所属项目（可选）" style="width: 170px">
        <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
      </a-select>
      <a-select v-model:value="quickTaskType" size="small" style="width: 100px" :options="TASK_TYPE_OPTIONS" />
      <a-select v-model:value="quickPlatform" size="small" style="width: 100px" :options="PLATFORM_TAG_OPTIONS" />
      <a-input-number v-model:value="quickHours" size="small" :min="0.5" :step="2" style="width: 72px" placeholder="工时h" />
      <a-input v-model:value="quickTitle" size="small" placeholder="输入开发/测试任务标题按 Enter 快速新建（支持在列表中逐级拆分最多 3 级子任务）" style="flex: 1" @press-enter="handleQuickCreate" />
      <a-button type="primary" size="small" :loading="creating" @click="handleQuickCreate">
        <template #icon><PlusOutlined /></template>快建任务
      </a-button>
    </div>

    <!-- 多选批量操作条 -->
    <div v-if="selectedIds.length > 0" class="batch-bar">
      <span>已选 <strong>{{ selectedIds.length }}</strong> 条任务：</span>
      <a-select v-model:value="batchProjectId" size="small" allow-clear show-search option-filter-prop="label" placeholder="归属项目" style="width: 155px">
        <a-select-option value="__unassigned__" label="独立任务">无归属项目</a-select-option>
        <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
      </a-select>
      <a-select v-model:value="batchStatus" size="small" allow-clear placeholder="改状态" style="width: 100px">
        <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
      </a-select>
      <a-select v-model:value="batchPriority" size="small" allow-clear placeholder="优先级" style="width: 80px">
        <a-select-option value="P0">P0</a-select-option>
        <a-select-option value="P1">P1</a-select-option>
        <a-select-option value="P2">P2</a-select-option>
        <a-select-option value="P3">P3</a-select-option>
      </a-select>
      <a-select v-model:value="batchAssigneeId" size="small" allow-clear show-search option-filter-prop="label" placeholder="转派责任人" style="width: 115px">
        <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
      </a-select>
      <a-select v-model:value="batchBlocked" size="small" allow-clear placeholder="阻塞态" style="width: 96px">
        <a-select-option value="true">标为阻塞</a-select-option>
        <a-select-option value="false">解除阻塞</a-select-option>
      </a-select>
      <a-button type="primary" size="small" :loading="batchApplying" @click="applyBatch">应用批量修改</a-button>
      <a-button size="small" @click="selectedIds = []">取消</a-button>
    </div>

    <!-- 视图 1：3 级父子任务树形清单 -->
    <div v-if="viewMode === 'table'" class="table-card">
      <a-table
        v-model:expanded-row-keys="expandedRowKeys"
        :data-source="treeItems"
        :loading="loading"
        row-key="id"
        size="small"
        :custom-row="getCustomRow"
        :row-class-name="getRowClassName"
        :row-selection="{
          selectedRowKeys: selectedIds,
          onChange: (keys: any[]) => { selectedIds = keys.map(String) },
          getCheckboxProps: (record: WITaskItem) => ({ disabled: record.can_edit === false }),
        }"
        :pagination="{ pageSize: 30, showTotal: (t: number) => `共 ${t} 条顶级任务（总计 ${total} 条）` }"
      >
        <a-table-column title="编号" data-index="task_code" width="128">
          <template #default="{ record }">
            <a class="code-link" @click.stop="openTaskDrawer(record.id)">{{ record.task_code }}</a>
            <span v-if="(record.depth || 1) > 1" class="depth-tag">L{{ record.depth }}</span>
          </template>
        </a-table-column>
        <a-table-column title="任务标题" key="title">
          <template #default="{ record }">
            <a-space :size="4" wrap>
              <a-tag v-if="record.is_blocked" color="red" style="margin: 0">🚧 阻塞</a-tag>
              <a class="title-link" @click.stop="openTaskDrawer(record.id)">{{ record.title }}</a>
              <a-tag v-if="record.requirement_code" color="cyan" style="margin: 0; cursor: pointer" @click.stop="record.requirement_id && openReqInDrawer(record.requirement_id)">
                {{ record.requirement_code }}
              </a-tag>
              <a-tag v-if="(record.subtask_total || 0) > 0" color="purple" style="margin: 0">
                子 {{ record.subtask_done || 0 }}/{{ record.subtask_total }}
              </a-tag>
              <a-tag v-if="(record.checklist_total || 0) > 0" style="margin: 0">
                ✓ {{ record.checklist_done || 0 }}/{{ record.checklist_total }}
              </a-tag>
              <a-tag v-if="record.is_overdue" color="error" style="margin: 0">逾期</a-tag>
            </a-space>
          </template>
        </a-table-column>
        <a-table-column title="项目" key="proj" width="130">
          <template #default="{ record }">
            <a v-if="record.project_id" @click.stop="router.push(`/management/projects/${record.project_id}?tab=work_items`)">{{ projMap[record.project_id] || '-' }}</a>
            <span v-else class="muted">独立任务</span>
          </template>
        </a-table-column>
        <a-table-column title="类型 / 端侧" key="type" width="120">
          <template #default="{ record }">
            <a-space :size="4">
              <a-tag :color="record.task_type === 'test' ? 'purple' : record.task_type === 'design' ? 'cyan' : 'blue'" style="margin: 0">
                {{ record.task_type === 'test' ? '测' : record.task_type === 'design' ? '设' : record.task_type === 'ops' ? '运' : '研' }}
              </a-tag>
              <a-tag v-if="record.platform_tag" style="margin: 0">{{ record.platform_tag }}</a-tag>
            </a-space>
          </template>
        </a-table-column>
        <a-table-column title="状态" key="status" width="114">
          <template #default="{ record }">
            <a-select :value="record.status" size="small" style="width: 100px" :disabled="record.can_edit === false" @change="(v: any) => handleStatusChange(record, String(v))">
              <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
            </a-select>
          </template>
        </a-table-column>
        <a-table-column title="责任人" key="assignee" width="90">
          <template #default="{ record }">{{ record.assignee?.full_name || record.assignee?.username || '-' }}</template>
        </a-table-column>
        <a-table-column title="工时" key="hours" width="108">
          <template #default="{ record }">
            {{ record.estimate_hours ?? '-' }}h<span v-if="record.actual_hours != null" class="muted"> / 实{{ record.actual_hours }}h</span>
          </template>
        </a-table-column>
        <a-table-column title="截止" key="end" width="94">
          <template #default="{ record }">
            <span :style="{ color: record.is_overdue ? '#f87171' : 'rgba(255,255,255,0.65)' }">{{ record.planned_end || '-' }}</span>
          </template>
        </a-table-column>
        <a-table-column title="操作" key="action" width="105">
          <template #default="{ record }">
            <a-space v-if="record.can_edit !== false" :size="2">
              <a-button v-if="(record.depth || 1) < 3" type="link" size="small" style="padding: 0 4px" @click.stop="openAddSubModal(record)">
                +子任务
              </a-button>
              <a-button type="link" size="small" danger style="padding: 0 4px" @click.stop="handleDelete(record)"><DeleteOutlined /></a-button>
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
            <div class="kb-card" :class="{ 'card-blocked': element.is_blocked }" @click="openTaskDrawer(element.id)">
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
          <div v-for="t in lane.tasks" :key="t.id" class="kb-card" :class="{ 'card-blocked': t.is_blocked }" @click="openTaskDrawer(t.id)">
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
              <span v-if="activeParentIdsInList.has(t.id)" title="该父任务工时已由子任务汇总，不重复计入个人总负荷">
                子汇总 {{ t.subtask_hours_total ?? t.estimate_hours ?? '-' }}h
              </span>
              <span v-else>{{ t.estimate_hours ?? '-' }}h</span>
            </div>
          </div>
        </div>
      </div>
    </div>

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

    <!-- 统一 68% 双栏分屏抽屉 -->
    <a-drawer
      v-model:open="drawerOpen"
      :width="drawerWidth"
      :closable="false"
      :mask="false"
      :header-style="{ display: 'none' }"
      :body-style="{ padding: 0, height: '100%', overflow: 'hidden' }"
      @close="closeDrawer"
    >
      <TaskDetailContent
        v-if="drawerOpen && drawerEntity === 'task' && activeTaskId"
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
  padding: 14px 16px;
  overflow: hidden;
  background: #141414;
  color: rgba(255, 255, 255, 0.9);
}
.page-head { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }
.ph-left { display: flex; align-items: center; gap: 8px; }
.ph-left h2 { margin: 0; font-size: 18px; color: rgba(255, 255, 255, 0.92); }
.summary-strip { display: flex; align-items: center; gap: 12px; font-size: 12px; color: rgba(255, 255, 255, 0.65); }
.summary-strip strong { color: rgba(255, 255, 255, 0.92); }
.sum-red { color: #f87171; font-weight: 600; }
.sum-orange { color: #fbbf24; font-weight: 600; }
.scope-pills { display: flex; flex-wrap: wrap; gap: 6px; }
.pill-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: 16px;
  border: 1px solid #303030;
  background: #1f1f22;
  color: rgba(255, 255, 255, 0.78);
  font-size: 12px;
  cursor: pointer;
}
.pill-btn span { font-size: 11px; padding: 0 5px; border-radius: 8px; background: rgba(255, 255, 255, 0.08); }
.pill-btn.active { background: rgba(59, 130, 246, 0.22); border-color: #3b82f6; color: #93c5fd; }
.pill-btn.warn.active { background: rgba(245, 158, 11, 0.2); border-color: #f59e0b; color: #fcd34d; }
.pill-btn.danger.active { background: rgba(239, 68, 68, 0.2); border-color: #ef4444; color: #fca5a5; }
.filter-bar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.quick-create-bar { display: flex; gap: 6px; background: #1f1f1f; padding: 8px 10px; border-radius: 8px; border: 1px solid #303030; }
.batch-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 7px 12px;
  background: rgba(59, 130, 246, 0.14);
  border: 1px solid rgba(59, 130, 246, 0.4);
  border-radius: 8px;
  font-size: 12px;
}
.table-card { flex: 1; min-height: 0; overflow: auto; background: #1f1f1f; border-radius: 10px; border: 1px solid #303030; padding: 10px; }
.table-card :deep(.wi-active-row > td) {
  background: rgba(59, 130, 246, 0.16) !important;
}
.kanban-board { flex: 1; min-height: 0; display: grid; grid-template-columns: repeat(4, minmax(240px, 1fr)); gap: 10px; overflow-x: auto; overflow-y: hidden; }
.lane-board { flex: 1; min-height: 0; display: flex; gap: 10px; overflow-x: auto; overflow-y: hidden; }
.lane-board .kb-col { min-width: 280px; width: 280px; flex-shrink: 0; }
.kb-col { background: #1f1f1f; border: 1px solid #303030; border-radius: 8px; display: flex; flex-direction: column; min-height: 0; overflow: hidden; }
.kb-col-head {
  padding: 9px 10px;
  font-weight: 600;
  font-size: 13px;
  background: #262626;
  border-top: 3px solid #2563eb;
  border-bottom: 1px solid #303030;
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.kb-list { flex: 1; min-height: 0; overflow-y: auto; padding: 8px; display: flex; flex-direction: column; gap: 8px; }
.kb-card { background: #262626; border: 1px solid #333; border-radius: 7px; padding: 9px 10px; cursor: pointer; }
.kb-card:hover { border-color: #3b82f6; }
.card-blocked { border-left: 3px solid #ef4444; }
.kbc-top,
.kbc-foot { display: flex; justify-content: space-between; align-items: center; font-size: 11px; color: rgba(255, 255, 255, 0.55); }
.kbc-title { font-weight: 500; font-size: 13px; color: rgba(255, 255, 255, 0.9); margin: 6px 0; }
.kbc-tags { display: flex; flex-wrap: wrap; gap: 4px; margin-bottom: 6px; }
.code-link { font-family: ui-monospace, monospace; font-weight: 600; color: #60a5fa; }
.title-link { color: rgba(255, 255, 255, 0.9); font-weight: 500; }
.title-link:hover { color: #60a5fa; }
.depth-tag { font-size: 10px; margin-left: 4px; padding: 0 4px; border-radius: 3px; background: rgba(168, 85, 247, 0.2); color: #c084fc; }
.muted { font-size: 12px; color: rgba(255, 255, 255, 0.45); }
</style>
