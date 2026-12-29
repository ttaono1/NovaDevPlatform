<script setup lang="ts">
/**
 * 全局需求池（/requirements）
 *
 * 完整能力：
 * - 快捷视角胶囊（全部 / 未立项公共池 / 我负责的 / 待评审 / 基线插单 / 已发生变更 / 已逾期）
 * - 列表视图（含行内展开子任务 + 多选批量立项/排期/改态/评审）+ 柔性状态看板双视图
 * - 按当前筛选条件一键导出美化 Excel (.xlsx)
 * - 右侧 68% 双栏分屏抽屉（RequirementDetailContent / TaskDetailContent），支持 J/K/Esc 连刷与 ?reqId= 直达
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  DeleteOutlined,
  DownloadOutlined,
  PlusOutlined,
  ReloadOutlined,
  SearchOutlined,
} from '@ant-design/icons-vue'
import draggable from 'vuedraggable'
import { useProjectStore } from '@/stores/project'
import RequirementDetailContent from '@/modules/work-items/requirements/components/RequirementDetailContent.vue'
import TaskDetailContent from '@/modules/work-items/tasks/components/TaskDetailContent.vue'
import {
  PLATFORM_TAG_OPTIONS,
  REQ_REVIEW_OPTIONS,
  REQ_STATUS_OPTIONS,
  REQ_TYPE_OPTIONS,
  TASK_STATUS_OPTIONS,
  requirementApi,
  type WIRequirementItem,
} from '@/modules/work-items/api/reqTaskApi'

const route = useRoute()
const router = useRouter()
const projectStore = useProjectStore()

const loading = ref(false)
const exporting = ref(false)
const items = ref<WIRequirementItem[]>([])
const total = ref(0)
const facets = ref<Record<string, number>>({})

const viewMode = ref<'table' | 'kanban'>('table')
const activeScope = ref<'all' | 'unassigned' | 'mine' | 'pending_review' | 'scope_change' | 'changed' | 'overdue'>('all')
const projectId = ref<string | undefined>(undefined)
const reqTypeFilter = ref<string | undefined>(undefined)
const statusFilter = ref<string | undefined>(undefined)
const reviewFilter = ref<string | undefined>(undefined)
const priorityFilter = ref<string | undefined>(undefined)
const platformFilter = ref<string | undefined>(undefined)
const ownerFilter = ref<string | undefined>(undefined)
const sortBy = ref('created_desc')
const keyword = ref('')

// 快速新建
const quickProjectId = ref<string | undefined>(undefined)
const quickReqType = ref('feature')
const quickPriority = ref('P1')
const quickTitle = ref('')
const creating = ref(false)

// 批量操作
const selectedIds = ref<string[]>([])
const batchProjectId = ref<string | undefined>(undefined)
const batchStatus = ref<string | undefined>(undefined)
const batchPriority = ref<string | undefined>(undefined)
const batchOwnerId = ref<string | undefined>(undefined)
const batchReview = ref<string | undefined>(undefined)
const batchApplying = ref(false)

// 分屏抽屉（支持需求详情 & 顺滑切入关联子任务/父需求详情 + 返回导航栈）
const drawerOpen = ref(false)
const drawerEntity = ref<'requirement' | 'task'>('requirement')
const activeReqId = ref<string>('')
const activeTaskId = ref<string>('')
const drawerStack = ref<Array<{ type: 'requirement' | 'task'; id: string; label: string }>>([])
const windowWidth = ref(typeof window !== 'undefined' ? window.innerWidth : 1440)

const drawerWidth = computed(() => Math.min(1140, Math.max(780, Math.round(windowWidth.value * 0.7))))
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
const reviewMap = Object.fromEntries(REQ_REVIEW_OPTIONS.map((o) => [o.value, o]))
const typeMap = Object.fromEntries(REQ_TYPE_OPTIONS.map((o) => [o.value, o]))
const taskStatusMap = Object.fromEntries(TASK_STATUS_OPTIONS.map((o) => [o.value, o.label]))

const activeIdx = computed(() => items.value.findIndex((x) => x.id === activeReqId.value))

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
  return {
    project_id: !isUnassigned && projectId.value ? projectId.value : undefined,
    unassigned_project: isUnassigned || undefined,
    mine_only: activeScope.value === 'mine' || undefined,
    review_status: activeScope.value === 'pending_review' ? 'pending' : reviewFilter.value || undefined,
    scope_change_only: activeScope.value === 'scope_change' || undefined,
    changed_only: activeScope.value === 'changed' || undefined,
    overdue_only: activeScope.value === 'overdue' || undefined,
    req_type: reqTypeFilter.value || undefined,
    status: statusFilter.value || undefined,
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
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载需求列表失败')
  } finally {
    loading.value = false
  }
}

function switchScope(sc: typeof activeScope.value) {
  activeScope.value = sc
  if (sc === 'unassigned') projectId.value = undefined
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

async function handleQuickCreate() {
  if (!quickTitle.value.trim()) {
    message.warning('请输入需求标题')
    return
  }
  const pid =
    quickProjectId.value === '__unassigned__'
      ? null
      : (quickProjectId.value ?? (projectId.value && projectId.value !== '__unassigned__' ? projectId.value : null))
  creating.value = true
  try {
    const created = await requirementApi.create({
      project_id: pid || null,
      title: quickTitle.value.trim(),
      req_type: quickReqType.value,
      priority: quickPriority.value,
      status: 'ready',
    })
    quickTitle.value = ''
    message.success(
      created.is_scope_change
        ? `已创建 ${created.req_code}（项目已锁基线，已自动标记范围变更）`
        : pid
          ? `已创建 ${created.req_code}`
          : `已创建 ${created.req_code}（存入未立项需求池）`
    )
    await fetchList()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建需求失败')
  } finally {
    creating.value = false
  }
}

async function handleStatusChange(row: WIRequirementItem, status: string) {
  try {
    await requirementApi.update(row.id, { status })
    row.status = status
    syncKanban()
    message.success('状态已更新')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新失败')
    await fetchList()
  }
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
    batchStatus.value === undefined &&
    batchPriority.value === undefined &&
    batchOwnerId.value === undefined &&
    batchReview.value === undefined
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
    if (batchOwnerId.value !== undefined) payload.owner_id = batchOwnerId.value || null
    if (batchReview.value !== undefined) payload.review_status = batchReview.value
    const res = await requirementApi.batchUpdate(payload)
    message.success(`已批量更新 ${res.updated} 条需求`)
    selectedIds.value = []
    batchProjectId.value = undefined
    batchStatus.value = undefined
    batchPriority.value = undefined
    batchOwnerId.value = undefined
    batchReview.value = undefined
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
  return drawerOpen.value && drawerEntity.value === 'requirement' && record.id === activeReqId.value ? 'wi-active-row' : ''
}

function getCustomRow(record: WIRequirementItem) {
  return {
    style: { cursor: 'pointer' },
    onClick: (e: MouseEvent) => {
      const target = e.target as HTMLElement | null
      if (target?.closest('.ant-table-selection-column, .ant-checkbox-wrapper, .ant-table-row-expand-icon, input, button, a, .ant-select, .ant-dropdown-trigger')) {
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
  if (e.key === 'Escape') {
    closeDrawer()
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
    <!-- 头部：标题 + 视图切换 + 导出 Excel -->
    <div class="page-head">
      <div class="ph-left">
        <h2>需求池（REQ）</h2>
        <a-tag color="blue">共 {{ total }} 条</a-tag>
        <a-segmented
          v-model:value="viewMode"
          size="small"
          :options="[
            { label: '清单视图', value: 'table' },
            { label: '状态看板', value: 'kanban' },
          ]"
        />
      </div>
      <div class="ph-right">
        <a-button size="small" :loading="exporting" @click="handleExport">
          <template #icon><DownloadOutlined /></template>导出 Excel
        </a-button>
        <a-button size="small" @click="fetchList"><ReloadOutlined /></a-button>
      </div>
    </div>

    <!-- 快捷视角胶囊条 -->
    <div class="scope-pills">
      <button type="button" class="pill-btn" :class="{ active: activeScope === 'all' }" @click="switchScope('all')">
        全部 <span>{{ facets.all ?? total }}</span>
      </button>
      <button type="button" class="pill-btn" :class="{ active: activeScope === 'unassigned' }" @click="switchScope('unassigned')">
        📥 未立项公共池 <span>{{ facets.unassigned ?? 0 }}</span>
      </button>
      <button type="button" class="pill-btn" :class="{ active: activeScope === 'mine' }" @click="switchScope('mine')">
        👤 我负责的 <span>{{ facets.mine ?? 0 }}</span>
      </button>
      <button type="button" class="pill-btn" :class="{ active: activeScope === 'pending_review' }" @click="switchScope('pending_review')">
        📝 待评审 <span>{{ facets.pending_review ?? 0 }}</span>
      </button>
      <button type="button" class="pill-btn warn" :class="{ active: activeScope === 'scope_change' }" @click="switchScope('scope_change')">
        ⚡ 基线插单 <span>{{ facets.scope_change ?? 0 }}</span>
      </button>
      <button type="button" class="pill-btn warn" :class="{ active: activeScope === 'changed' }" @click="switchScope('changed')">
        🔄 已发生变更 <span>{{ facets.changed ?? 0 }}</span>
      </button>
      <button type="button" class="pill-btn danger" :class="{ active: activeScope === 'overdue' }" @click="switchScope('overdue')">
        ⚠️ 已逾期 <span>{{ facets.overdue ?? 0 }}</span>
      </button>
    </div>

    <!-- 多维筛选条 -->
    <div class="filter-bar">
      <a-select v-model:value="projectId" size="small" allow-clear show-search option-filter-prop="label" placeholder="所属项目" style="width: 180px" @change="fetchList">
        <a-select-option value="__unassigned__" label="未立项公共需求池">📥 未立项公共池</a-select-option>
        <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
      </a-select>
      <a-select v-model:value="reqTypeFilter" size="small" allow-clear placeholder="类型" style="width: 105px" :options="REQ_TYPE_OPTIONS" @change="fetchList" />
      <a-select v-model:value="statusFilter" size="small" allow-clear placeholder="状态" style="width: 105px" @change="fetchList">
        <a-select-option v-for="s in REQ_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
      </a-select>
      <a-select v-model:value="reviewFilter" size="small" allow-clear placeholder="评审态" style="width: 110px" @change="fetchList">
        <a-select-option v-for="r in REQ_REVIEW_OPTIONS" :key="r.value" :value="r.value">{{ r.label }}</a-select-option>
      </a-select>
      <a-select v-model:value="priorityFilter" size="small" allow-clear placeholder="优先级" style="width: 86px" @change="fetchList">
        <a-select-option value="P0">P0</a-select-option>
        <a-select-option value="P1">P1</a-select-option>
        <a-select-option value="P2">P2</a-select-option>
        <a-select-option value="P3">P3</a-select-option>
      </a-select>
      <a-select v-model:value="platformFilter" size="small" allow-clear placeholder="端侧" style="width: 100px" :options="PLATFORM_TAG_OPTIONS" @change="fetchList" />
      <a-select v-model:value="ownerFilter" size="small" allow-clear show-search option-filter-prop="label" placeholder="负责人" style="width: 120px" @change="fetchList">
        <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
      </a-select>
      <a-select v-model:value="sortBy" size="small" style="width: 125px" @change="fetchList">
        <a-select-option value="created_desc">最新创建</a-select-option>
        <a-select-option value="updated_desc">最近更新</a-select-option>
        <a-select-option value="priority_asc">优先级最高</a-select-option>
        <a-select-option value="planned_end_asc">截止最早</a-select-option>
      </a-select>
      <a-input v-model:value="keyword" size="small" allow-clear placeholder="搜索编号/标题" style="width: 170px" @press-enter="fetchList" @change="() => !keyword && fetchList()">
        <template #prefix><SearchOutlined /></template>
      </a-input>
    </div>

    <!-- 极速新建条 -->
    <div class="quick-create-bar">
      <a-select v-model:value="quickProjectId" size="small" allow-clear show-search option-filter-prop="label" placeholder="归属项目（留空进未立项池）" style="width: 190px">
        <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
      </a-select>
      <a-select v-model:value="quickReqType" size="small" style="width: 105px" :options="REQ_TYPE_OPTIONS" />
      <a-select v-model:value="quickPriority" size="small" style="width: 72px">
        <a-select-option value="P0">P0</a-select-option>
        <a-select-option value="P1">P1</a-select-option>
        <a-select-option value="P2">P2</a-select-option>
        <a-select-option value="P3">P3</a-select-option>
      </a-select>
      <a-input v-model:value="quickTitle" size="small" placeholder="输入需求标题按 Enter 快速新建（锁基线后自动标记范围变更）" style="flex: 1" @press-enter="handleQuickCreate" />
      <a-button type="primary" size="small" :loading="creating" @click="handleQuickCreate">
        <template #icon><PlusOutlined /></template>快速新建
      </a-button>
    </div>

    <!-- 多选批量编排条 -->
    <div v-if="selectedIds.length > 0" class="batch-bar">
      <span>已选 <strong>{{ selectedIds.length }}</strong> 条需求：</span>
      <a-select v-model:value="batchProjectId" size="small" allow-clear show-search option-filter-prop="label" placeholder="批量立项/归入项目" style="width: 170px">
        <a-select-option value="__unassigned__" label="退回未立项池">退回未立项池</a-select-option>
        <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
      </a-select>
      <a-select v-model:value="batchStatus" size="small" allow-clear placeholder="批量改状态" style="width: 105px">
        <a-select-option v-for="s in REQ_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
      </a-select>
      <a-select v-model:value="batchPriority" size="small" allow-clear placeholder="优先级" style="width: 82px">
        <a-select-option value="P0">P0</a-select-option>
        <a-select-option value="P1">P1</a-select-option>
        <a-select-option value="P2">P2</a-select-option>
        <a-select-option value="P3">P3</a-select-option>
      </a-select>
      <a-select v-model:value="batchReview" size="small" allow-clear placeholder="批量评审" style="width: 105px">
        <a-select-option v-for="r in REQ_REVIEW_OPTIONS" :key="r.value" :value="r.value">{{ r.label }}</a-select-option>
      </a-select>
      <a-select v-model:value="batchOwnerId" size="small" allow-clear show-search option-filter-prop="label" placeholder="转派负责人" style="width: 115px">
        <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
      </a-select>
      <a-button type="primary" size="small" :loading="batchApplying" @click="applyBatch">应用批量修改</a-button>
      <a-button size="small" @click="selectedIds = []">取消选择</a-button>
    </div>

    <!-- 列表视图 -->
    <div v-if="viewMode === 'table'" class="table-card">
      <a-table
        :data-source="items"
        :loading="loading"
        row-key="id"
        size="small"
        :custom-row="getCustomRow"
        :row-class-name="getRowClassName"
        :row-selection="{
          selectedRowKeys: selectedIds,
          onChange: (keys: any[]) => { selectedIds = keys.map(String) },
          getCheckboxProps: (record: WIRequirementItem) => ({ disabled: record.can_edit === false }),
        }"
        :pagination="{ pageSize: 30, showTotal: (t: number) => `共 ${t} 条` }"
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
            <div v-else class="muted">暂无拆分任务，点击该需求打开右侧工作台即可一键智能拆分</div>
          </div>
        </template>
        <a-table-column title="编号" data-index="req_code" width="98">
          <template #default="{ record }">
            <a class="code-link" @click.stop="openReqDrawer(record.id)">{{ record.req_code }}</a>
          </template>
        </a-table-column>
        <a-table-column title="需求标题" key="title">
          <template #default="{ record }">
            <a-space :size="4" wrap>
              <a-tag v-if="record.req_type === 'epic'" color="purple" style="margin: 0">Epic</a-tag>
              <a class="title-link" @click.stop="openReqDrawer(record.id)">{{ record.title }}</a>
              <a-tag v-if="(record.change_count || 0) > 0" color="orange" style="margin: 0">v{{ record.spec_version }}</a-tag>
              <a-tag v-if="(record.pending_change_count || 0) > 0" color="red" style="margin: 0">待批CR</a-tag>
              <a-tag v-if="record.is_scope_change" color="volcano" style="margin: 0">基线插单</a-tag>
              <a-tag v-if="record.is_overdue" color="error" style="margin: 0">逾期</a-tag>
            </a-space>
          </template>
        </a-table-column>
        <a-table-column title="所属项目" key="proj" width="145">
          <template #default="{ record }">
            <a v-if="record.project_id" @click.stop="router.push(`/management/projects/${record.project_id}?tab=work_items`)">
              {{ projMap[record.project_id] || '-' }}
            </a>
            <a-tag v-else style="margin: 0">未立项池</a-tag>
          </template>
        </a-table-column>
        <a-table-column title="类型" key="req_type" width="84">
          <template #default="{ record }">
            <a-tag :color="typeMap[record.req_type]?.color || 'default'" style="margin: 0">{{ typeMap[record.req_type]?.label || record.req_type }}</a-tag>
          </template>
        </a-table-column>
        <a-table-column title="优先级" data-index="priority" width="66">
          <template #default="{ record }">
            <a-tag :color="record.priority === 'P0' ? 'red' : record.priority === 'P1' ? 'orange' : 'blue'" style="margin: 0">{{ record.priority }}</a-tag>
          </template>
        </a-table-column>
        <a-table-column title="状态" key="status" width="114">
          <template #default="{ record }">
            <a-select :value="record.status" size="small" style="width: 100px" :disabled="record.can_edit === false" @change="(v: any) => handleStatusChange(record, String(v))">
              <a-select-option v-for="s in REQ_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
            </a-select>
          </template>
        </a-table-column>
        <a-table-column title="评审" key="review" width="86">
          <template #default="{ record }">
            <a-tag :color="reviewMap[record.review_status || 'pending']?.color || 'default'" style="margin: 0">
              {{ reviewMap[record.review_status || 'pending']?.label || '待评审' }}
            </a-tag>
          </template>
        </a-table-column>
        <a-table-column title="研 / 测 / 用例" key="progress" width="175">
          <template #default="{ record }">
            <a-space :size="4" wrap>
              <a-tag color="blue" style="margin: 0">研 {{ record.dev_task_done ?? record.task_done }}/{{ record.dev_task_total ?? record.task_total }}</a-tag>
              <a-tag v-if="(record.qa_task_total || 0) > 0" color="purple" style="margin: 0">测 {{ record.qa_task_done || 0 }}/{{ record.qa_task_total }}</a-tag>
              <a-tag v-if="(record.case_total || 0) > 0" color="cyan" style="margin: 0">例 {{ record.case_passed || 0 }}/{{ record.case_total }}</a-tag>
              <a-tag v-if="record.open_defect_count > 0" color="red" style="margin: 0">{{ record.open_defect_count }} Bug</a-tag>
            </a-space>
          </template>
        </a-table-column>
        <a-table-column title="工时" width="70">
          <template #default="{ record }">{{ record.tasks_hours_total > 0 ? record.tasks_hours_total : (record.estimate_hours ?? record.story_points ?? 0) }}h</template>
        </a-table-column>
        <a-table-column title="负责人" key="owner" width="95">
          <template #default="{ record }">{{ record.owner?.full_name || record.owner?.username || '-' }}</template>
        </a-table-column>
        <a-table-column title="操作" key="action" width="60">
          <template #default="{ record }">
            <a-button v-if="record.can_edit !== false" type="link" size="small" danger @click.stop="handleDelete(record)"><DeleteOutlined /></a-button>
          </template>
        </a-table-column>
      </a-table>
    </div>

    <!-- 柔性状态看板视图 -->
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

    <!-- 统一 68% 双栏分屏抽屉（需求工作台 / 切入子任务工作台） -->
    <a-drawer
      v-model:open="drawerOpen"
      :width="drawerWidth"
      :closable="false"
      :mask="false"
      :header-style="{ display: 'none' }"
      :body-style="{ padding: 0, height: '100%', overflow: 'hidden' }"
      @close="closeDrawer"
    >
      <RequirementDetailContent
        v-if="drawerOpen && drawerEntity === 'requirement' && activeReqId"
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
  padding: 14px 16px;
  overflow: hidden;
  background: #141414;
  color: rgba(255, 255, 255, 0.9);
}
.page-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.ph-left,
.ph-right { display: flex; align-items: center; gap: 8px; }
.ph-left h2 { margin: 0; font-size: 18px; color: rgba(255, 255, 255, 0.92); }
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
.pill-btn span {
  font-size: 11px;
  padding: 0 5px;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.08);
}
.pill-btn.active {
  background: rgba(59, 130, 246, 0.22);
  border-color: #3b82f6;
  color: #93c5fd;
}
.pill-btn.warn.active { background: rgba(245, 158, 11, 0.2); border-color: #f59e0b; color: #fcd34d; }
.pill-btn.danger.active { background: rgba(239, 68, 68, 0.2); border-color: #ef4444; color: #fca5a5; }
.filter-bar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.quick-create-bar {
  display: flex;
  gap: 6px;
  background: #1f1f1f;
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid #303030;
}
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
.table-card {
  flex: 1;
  min-height: 0;
  overflow: auto;
  background: #1f1f1f;
  border-radius: 10px;
  border: 1px solid #303030;
  padding: 10px;
}
.table-card :deep(.wi-active-row > td) {
  background: rgba(59, 130, 246, 0.16) !important;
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
.muted { font-size: 12px; color: rgba(255, 255, 255, 0.45); }
.code-link { font-family: ui-monospace, monospace; font-weight: 600; color: #60a5fa; }
.title-link { color: rgba(255, 255, 255, 0.9); font-weight: 500; }
.title-link:hover { color: #60a5fa; }
.kanban-board {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: repeat(8, minmax(210px, 1fr));
  gap: 10px;
  overflow-x: auto;
  overflow-y: hidden;
}
.kb-col {
  background: #1f1f1f;
  border: 1px solid #303030;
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
  background: #262626;
  border-top: 3px solid #3b82f6;
  border-bottom: 1px solid #303030;
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.kb-list { flex: 1; overflow-y: auto; padding: 8px; display: flex; flex-direction: column; gap: 8px; }
.kb-card { background: #262626; border: 1px solid #333; border-radius: 7px; padding: 8px 10px; cursor: pointer; }
.kb-card:hover,
.kb-card-active { border-color: #3b82f6; background: rgba(59, 130, 246, 0.12); }
.kbc-top,
.kbc-foot { display: flex; justify-content: space-between; align-items: center; font-size: 11px; color: rgba(255, 255, 255, 0.55); }
.kbc-title { font-size: 13px; font-weight: 500; margin: 6px 0; color: rgba(255, 255, 255, 0.9); }
</style>
