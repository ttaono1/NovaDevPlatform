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
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  BranchesOutlined,
  DeleteOutlined,
  PlusOutlined,
  ReloadOutlined,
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
import {
  PLATFORM_TAG_OPTIONS,
  REQ_STATUS_OPTIONS,
  TASK_STATUS_OPTIONS,
  requirementApi,
  taskApi,
  type WICommentItem,
  type WIRequirementItem,
  type WITaskItem,
} from '@/modules/work-items/api/reqTaskApi'
import { projectWorkspaceApi } from '@/modules/projects/api/projectApi'
import { isModuleEnabled } from '@/core/moduleRegistry'

const props = defineProps<{
  projectId: string
  project: any
  projects: any[]
  users: any[]
  canCollaborate?: boolean
  isFrozen?: boolean
  onlyMine?: boolean
  currentUserId?: string
}>()

const emit = defineEmits<{ (e: 'changed'): void }>()
const router = useRouter()

const workItemsEnabled = computed(() => isModuleEnabled('work_items'))
const canEdit = computed(() => props.canCollaborate !== false && !props.isFrozen)
const subTab = ref<'requirements' | 'tasks' | 'defects'>('requirements')

// 项目内迭代与版本下拉（用于排期与批量编排）
const sprints = ref<any[]>([])
const versions = ref<any[]>([])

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
const batchReqStatus = ref<string | undefined>(undefined)
const quickSubTaskTitles = reactive<Record<string, string>>({})
const kanbanQuickTitles = reactive<Record<string, string>>({
  todo: '',
  in_progress: '',
  in_review: '',
  done: '',
})

// 拆分任务弹窗
const splitOpen = ref(false)
const splitReq = ref<WIRequirementItem | null>(null)
const splitPlatforms = ref<string[]>(['backend', 'web'])
const splitting = ref(false)

// ==================== 2. 研发任务 TASK 状态 ====================
const taskLoading = ref(false)
const tasks = ref<WITaskItem[]>([])
const taskTotal = ref(0)
const taskView = ref<'table' | 'kanban'>('table')
const taskKeyword = ref('')
const taskStatus = ref<string | undefined>(undefined)
const taskPlatform = ref<string | undefined>(undefined)
const quickTaskTitle = ref('')
const quickTaskPlatform = ref<string | undefined>('backend')
const selectedTaskIds = ref<string[]>([])
const batchTaskSprintId = ref<string | undefined>(undefined)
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

// ==================== 通用 REQ/TASK 详情抽屉 + wi_comments ====================
const wiDrawerOpen = ref(false)
const wiDrawerType = ref<'requirement' | 'task'>('requirement')
const activeReq = ref<WIRequirementItem | null>(null)
const activeTask = ref<WITaskItem | null>(null)
const savingDrawer = ref(false)
const reqEditForm = ref<any>({})
const taskEditForm = ref<any>({})
const wiComments = ref<WICommentItem[]>([])
const wiCommentText = ref('')
const wiMentionIds = ref<string[]>([])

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
  const [spRes, vList] = await Promise.all([
    projectWorkspaceApi.listSprints(props.projectId).catch(() => ({ items: [], velocity: [] })),
    projectWorkspaceApi.listVersions(props.projectId).catch(() => []),
  ])
  sprints.value = spRes.items || []
  versions.value = vList || []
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
      platform_tag: taskPlatform.value || undefined,
      assignee_id: props.onlyMine && props.currentUserId ? props.currentUserId : undefined,
      keyword: taskKeyword.value.trim() || undefined,
      limit: 250,
    })
    tasks.value = res.items || []
    taskTotal.value = res.total || 0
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
  if (batchReqSprintId.value === undefined && !batchReqStatus.value) {
    message.warning('请先选择要批量修改的迭代或状态')
    return
  }
  try {
    const payload: any = { ids: selectedReqIds.value }
    if (batchReqSprintId.value !== undefined) payload.sprint_id = batchReqSprintId.value || null
    if (batchReqStatus.value) payload.status = batchReqStatus.value
    await requirementApi.batchUpdate(payload)
    message.success(`已批量更新 ${selectedReqIds.value.length} 条需求`)
    selectedReqIds.value = []
    batchReqSprintId.value = undefined
    batchReqStatus.value = undefined
    await loadReqs()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '批量更新失败')
  }
}

async function handleQuickCreateSubTask(req: WIRequirementItem) {
  const title = (quickSubTaskTitles[req.id] || '').trim()
  if (!title) return
  try {
    const created = await taskApi.create({
      project_id: props.projectId,
      requirement_id: req.id,
      sprint_id: req.sprint_id || null,
      version_id: req.version_id || null,
      title,
      status: 'todo',
    })
    quickSubTaskTitles[req.id] = ''
    message.success(`已新增子任务 ${created.task_code}`)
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

// ==================== 任务操作 ====================
async function handleQuickCreateTask() {
  if (!quickTaskTitle.value.trim()) return
  try {
    const t = await taskApi.create({
      project_id: props.projectId,
      title: quickTaskTitle.value.trim(),
      platform_tag: quickTaskPlatform.value,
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
    if (parentReq && parentReq.tasks_preview) {
      parentReq.task_done = parentReq.tasks_preview.filter((x) => x.status === 'done').length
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
  if (batchTaskSprintId.value === undefined && batchTaskAssigneeId.value === undefined) {
    message.warning('请先选择要批量分配的迭代或责任人')
    return
  }
  try {
    const payload: any = { ids: selectedTaskIds.value }
    if (batchTaskSprintId.value !== undefined) payload.sprint_id = batchTaskSprintId.value || null
    if (batchTaskAssigneeId.value !== undefined) payload.assignee_id = batchTaskAssigneeId.value || null
    await taskApi.batchUpdate(payload)
    message.success(`已批量更新 ${selectedTaskIds.value.length} 条任务`)
    selectedTaskIds.value = []
    batchTaskSprintId.value = undefined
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

// ==================== 详情抽屉与评论 ====================
async function openReqDrawer(row: WIRequirementItem) {
  wiDrawerType.value = 'requirement'
  const detail = await requirementApi.get(row.id)
  activeReq.value = detail
  reqEditForm.value = {
    title: detail.title,
    description: detail.description || '',
    priority: detail.priority || 'P1',
    status: detail.status || 'ready',
    story_points: detail.story_points ?? 0,
    owner_id: detail.owner_id || undefined,
    sprint_id: detail.sprint_id || undefined,
    version_id: detail.version_id || undefined,
    planned_start: detail.planned_start || '',
    planned_end: detail.planned_end || '',
  }
  wiComments.value = await requirementApi.listComments(row.id)
  wiDrawerOpen.value = true
}

async function openTaskDrawer(row: WITaskItem) {
  wiDrawerType.value = 'task'
  const detail = await taskApi.get(row.id)
  activeTask.value = detail
  taskEditForm.value = {
    title: detail.title,
    description: detail.description || '',
    status: detail.status || 'todo',
    platform_tag: detail.platform_tag || undefined,
    story_points: detail.story_points ?? 0,
    estimate_hours: detail.estimate_hours ?? undefined,
    assignee_id: detail.assignee_id || undefined,
    sprint_id: detail.sprint_id || undefined,
    version_id: detail.version_id || undefined,
    planned_start: detail.planned_start || '',
    planned_end: detail.planned_end || '',
  }
  wiComments.value = await taskApi.listComments(row.id)
  wiDrawerOpen.value = true
}

async function saveDrawerEdit() {
  savingDrawer.value = true
  try {
    if (wiDrawerType.value === 'requirement' && activeReq.value) {
      const updated = await requirementApi.update(activeReq.value.id, {
        title: reqEditForm.value.title?.trim(),
        description: reqEditForm.value.description,
        priority: reqEditForm.value.priority,
        status: reqEditForm.value.status,
        story_points: reqEditForm.value.story_points ?? 0,
        owner_id: reqEditForm.value.owner_id || null,
        sprint_id: reqEditForm.value.sprint_id || null,
        version_id: reqEditForm.value.version_id || null,
        planned_start: reqEditForm.value.planned_start || null,
        planned_end: reqEditForm.value.planned_end || null,
      })
      activeReq.value = updated
      message.success('需求已保存')
      await loadReqs()
      emit('changed')
    } else if (wiDrawerType.value === 'task' && activeTask.value) {
      const updated = await taskApi.update(activeTask.value.id, {
        title: taskEditForm.value.title?.trim(),
        description: taskEditForm.value.description,
        status: taskEditForm.value.status,
        platform_tag: taskEditForm.value.platform_tag || null,
        story_points: taskEditForm.value.story_points ?? 0,
        estimate_hours: taskEditForm.value.estimate_hours ?? null,
        assignee_id: taskEditForm.value.assignee_id || null,
        sprint_id: taskEditForm.value.sprint_id || null,
        version_id: taskEditForm.value.version_id || null,
        planned_start: taskEditForm.value.planned_start || null,
        planned_end: taskEditForm.value.planned_end || null,
      })
      activeTask.value = updated
      message.success('任务已保存')
      await Promise.all([loadTasks(), loadReqs()])
      emit('changed')
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存失败')
  } finally {
    savingDrawer.value = false
  }
}

async function submitWIComment() {
  if (!wiCommentText.value.trim()) return
  try {
    const body = { content: wiCommentText.value.trim(), mentioned_user_ids: wiMentionIds.value }
    const created =
      wiDrawerType.value === 'requirement' && activeReq.value
        ? await requirementApi.createComment(activeReq.value.id, body)
        : activeTask.value
          ? await taskApi.createComment(activeTask.value.id, body)
          : null
    if (created) {
      wiComments.value.push(created)
      wiCommentText.value = ''
      wiMentionIds.value = []
      message.success('评论已发送')
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '发送失败')
  }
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

watch(() => [props.projectId, props.onlyMine], loadAll)
onMounted(async () => {
  await loadConfig()
  await loadAll()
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
              { label: `研发任务 TASK (${taskTotal})`, value: 'tasks' },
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
          <a-button size="small" @click="loadReqs"><ReloadOutlined /></a-button>
        </div>

        <!-- 任务工具栏 -->
        <div v-else-if="subTab === 'tasks'" class="wt-right">
          <a-segmented v-model:value="taskView" size="small" :options="[{ label: '表格', value: 'table' }, { label: '看板', value: 'kanban' }]" />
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
          <a-select v-model:value="batchReqSprintId" size="small" allow-clear placeholder="移入迭代" style="width: 160px">
            <a-select-option value="">移回需求池</a-select-option>
            <a-select-option v-for="sp in sprints" :key="sp.id" :value="sp.id">{{ sp.name }}</a-select-option>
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
              <div v-for="t in record.tasks_preview || []" :key="t.id" class="exp-task-line">
                <a class="num-code" @click="openTaskDrawer(t)">{{ t.task_code }}</a>
                <a-tag v-if="t.platform_tag" size="small">{{ t.platform_tag }}</a-tag>
                <span style="flex: 1">{{ t.title }}</span>
                <a-select :value="t.status" size="small" style="width: 100px" :disabled="!canEdit" @change="(v: any) => updateTaskField(t, { status: String(v) }, record)">
                  <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
                </a-select>
                <span style="width: 80px; color: rgba(255,255,255,0.55); font-size: 12px">{{ t.assignee?.full_name || t.assignee?.username || '未指派' }}</span>
              </div>
              <div v-if="canEdit" class="exp-sub-add">
                <a-input
                  v-model:value="quickSubTaskTitles[record.id]"
                  size="small"
                  placeholder="+ 在此需求下快建子任务，按 Enter 保存..."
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
              <a class="row-title" @click="openReqDrawer(record)">{{ record.title }}</a>
              <a-tag v-if="record.is_scope_change" color="volcano" style="margin-left: 6px">基线变更</a-tag>
            </template>
          </a-table-column>
          <a-table-column title="优先级" width="72">
            <template #default="{ record }">
              <a-tag :color="record.priority === 'P0' ? 'red' : record.priority === 'P1' ? 'orange' : 'blue'">{{ record.priority }}</a-tag>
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
          <a-table-column title="任务 / 缺陷" width="110">
            <template #default="{ record }">
              <span>{{ record.task_done }}/{{ record.task_total }}</span>
              <a-tag v-if="record.open_defect_count > 0" color="red" style="margin-left: 4px">{{ record.open_defect_count }} Bug</a-tag>
            </template>
          </a-table-column>
          <a-table-column title="点数" data-index="story_points" width="60" />
          <a-table-column v-if="canEdit" title="操作" width="128">
            <template #default="{ record }">
              <a-space size="small">
                <a-button type="link" size="small" @click="openSplitModal(record)"><BranchesOutlined /> 拆任务</a-button>
                <a-button type="link" size="small" danger @click="deleteReq(record)"><DeleteOutlined /></a-button>
              </a-space>
            </template>
          </a-table-column>
        </a-table>
      </template>

      <!-- ===================== 2. 研发任务（表格 / 看板） ===================== -->
      <template v-else-if="subTab === 'tasks'">
        <div v-if="canEdit" class="inline-add">
          <a-select v-model:value="quickTaskPlatform" size="small" style="width: 105px" :options="PLATFORM_TAG_OPTIONS" />
          <a-input v-model:value="quickTaskTitle" size="small" placeholder="输入研发任务标题按 Enter 原地快建..." style="flex: 1" @press-enter="handleQuickCreateTask" />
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
          <a-select v-model:value="batchTaskAssigneeId" size="small" allow-clear placeholder="指派责任人" style="width: 140px">
            <a-select-option v-for="u in users" :key="u.id" :value="u.id">{{ u.full_name || u.username }}</a-select-option>
          </a-select>
          <a-button type="primary" size="small" @click="applyTaskBatch">批量更新</a-button>
          <a-button size="small" @click="selectedTaskIds = []">取消</a-button>
        </div>

        <a-table
          v-if="taskView === 'table'"
          :data-source="tasks"
          :loading="taskLoading"
          row-key="id"
          size="small"
          :row-selection="canEdit ? { selectedRowKeys: selectedTaskIds, onChange: (keys: any[]) => { selectedTaskIds = keys.map(String) } } : undefined"
          :pagination="{ pageSize: 20 }"
        >
          <a-table-column title="编号" data-index="task_code" width="105">
            <template #default="{ record }">
              <a class="num-code" @click="openTaskDrawer(record)">{{ record.task_code }}</a>
            </template>
          </a-table-column>
          <a-table-column title="任务标题" key="title">
            <template #default="{ record }">
              <a class="row-title" @click="openTaskDrawer(record)">{{ record.title }}</a>
              <a-tag v-if="record.requirement_code" color="cyan" style="margin-left: 6px">{{ record.requirement_code }}</a-tag>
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
          <a-table-column title="工时/点数" width="95">
            <template #default="{ record }">{{ record.estimate_hours ?? '-' }}h / {{ record.story_points }}pt</template>
          </a-table-column>
          <a-table-column v-if="canEdit" title="操作" width="60">
            <template #default="{ record }">
              <a-button type="link" size="small" danger @click="deleteTask(record)"><DeleteOutlined /></a-button>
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
                <div class="kb-card" @click="openTaskDrawer(element)">
                  <div class="kbc-top">
                    <span class="num-code">{{ element.task_code }}</span>
                    <a-tag v-if="element.platform_tag" size="small">{{ element.platform_tag }}</a-tag>
                  </div>
                  <div class="kbc-title">{{ element.title }}</div>
                  <div class="kbc-foot">
                    <span>{{ element.assignee?.full_name || element.assignee?.username || '未指派' }}</span>
                    <span>{{ element.story_points }}pt</span>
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
        <p style="color: #64748b; margin-bottom: 10px">自动继承当前需求所属版本/迭代并按端侧生成子任务：</p>
        <a-checkbox-group v-model:value="splitPlatforms" :options="PLATFORM_TAG_OPTIONS" />
      </a-modal>

      <!-- 需求 / 任务可编辑详情 + wi_comments 抽屉 -->
      <a-drawer
        v-model:open="wiDrawerOpen"
        width="560"
        :title="wiDrawerType === 'requirement' && activeReq ? `${activeReq.req_code} · 需求详情` : activeTask ? `${activeTask.task_code} · 任务详情` : '详情'"
      >
        <template v-if="wiDrawerType === 'requirement' && activeReq">
          <a-form layout="vertical" size="small">
            <a-form-item label="需求标题">
              <a-input v-model:value="reqEditForm.title" :disabled="!canEdit" />
            </a-form-item>
            <div style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 10px">
              <a-form-item label="状态">
                <a-select v-model:value="reqEditForm.status" :disabled="!canEdit">
                  <a-select-option v-for="s in REQ_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
                </a-select>
              </a-form-item>
              <a-form-item label="优先级">
                <a-select v-model:value="reqEditForm.priority" :disabled="!canEdit">
                  <a-select-option value="P0">P0</a-select-option>
                  <a-select-option value="P1">P1</a-select-option>
                  <a-select-option value="P2">P2</a-select-option>
                  <a-select-option value="P3">P3</a-select-option>
                </a-select>
              </a-form-item>
              <a-form-item label="故事点 (pt)">
                <a-input-number v-model:value="reqEditForm.story_points" :min="0" :disabled="!canEdit" style="width: 100%" />
              </a-form-item>
              <a-form-item label="负责人">
                <a-select v-model:value="reqEditForm.owner_id" allow-clear show-search option-filter-prop="label" :disabled="!canEdit">
                  <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
                </a-select>
              </a-form-item>
              <a-form-item label="所属迭代">
                <a-select v-model:value="reqEditForm.sprint_id" allow-clear :disabled="!canEdit" placeholder="需求池">
                  <a-select-option v-for="sp in sprints" :key="sp.id" :value="sp.id">{{ sp.name }}</a-select-option>
                </a-select>
              </a-form-item>
              <a-form-item label="关联版本">
                <a-select v-model:value="reqEditForm.version_id" allow-clear :disabled="!canEdit" placeholder="不关联">
                  <a-select-option v-for="v in versions" :key="v.id" :value="v.id">{{ v.version_number }}</a-select-option>
                </a-select>
              </a-form-item>
              <a-form-item label="计划开始">
                <a-input v-model:value="reqEditForm.planned_start" type="date" :disabled="!canEdit" />
              </a-form-item>
              <a-form-item label="计划结束">
                <a-input v-model:value="reqEditForm.planned_end" type="date" :disabled="!canEdit" />
              </a-form-item>
              <a-form-item label="基线变更">
                <a-tag :color="activeReq.is_scope_change ? 'volcano' : 'default'">{{ activeReq.is_scope_change ? '基线后插单' : '正常规划' }}</a-tag>
              </a-form-item>
            </div>
            <a-form-item label="需求描述与验收标准">
              <a-textarea v-model:value="reqEditForm.description" :rows="3" :disabled="!canEdit" />
            </a-form-item>
            <a-button v-if="canEdit" type="primary" size="small" :loading="savingDrawer" @click="saveDrawerEdit">保存需求修改</a-button>
          </a-form>
        </template>
        <template v-else-if="wiDrawerType === 'task' && activeTask">
          <a-form layout="vertical" size="small">
            <a-form-item label="任务标题">
              <a-input v-model:value="taskEditForm.title" :disabled="!canEdit" />
            </a-form-item>
            <div style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 10px">
              <a-form-item label="状态">
                <a-select v-model:value="taskEditForm.status" :disabled="!canEdit">
                  <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
                </a-select>
              </a-form-item>
              <a-form-item label="端侧">
                <a-select v-model:value="taskEditForm.platform_tag" allow-clear :options="PLATFORM_TAG_OPTIONS" :disabled="!canEdit" />
              </a-form-item>
              <a-form-item label="责任人">
                <a-select v-model:value="taskEditForm.assignee_id" allow-clear show-search option-filter-prop="label" :disabled="!canEdit">
                  <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
                </a-select>
              </a-form-item>
              <a-form-item label="预估工时 (h)">
                <a-input-number v-model:value="taskEditForm.estimate_hours" :min="0" :disabled="!canEdit" style="width: 100%" />
              </a-form-item>
              <a-form-item label="故事点 (pt)">
                <a-input-number v-model:value="taskEditForm.story_points" :min="0" :disabled="!canEdit" style="width: 100%" />
              </a-form-item>
              <a-form-item label="所属迭代">
                <a-select v-model:value="taskEditForm.sprint_id" allow-clear :disabled="!canEdit" placeholder="需求池">
                  <a-select-option v-for="sp in sprints" :key="sp.id" :value="sp.id">{{ sp.name }}</a-select-option>
                </a-select>
              </a-form-item>
              <a-form-item label="计划开始">
                <a-input v-model:value="taskEditForm.planned_start" type="date" :disabled="!canEdit" />
              </a-form-item>
              <a-form-item label="计划结束">
                <a-input v-model:value="taskEditForm.planned_end" type="date" :disabled="!canEdit" />
              </a-form-item>
              <a-form-item label="关联需求">
                <a-tag v-if="activeTask.requirement_code" color="cyan">{{ activeTask.requirement_code }}</a-tag>
                <span v-else class="sub-muted-txt">无</span>
              </a-form-item>
            </div>
            <a-form-item label="任务说明">
              <a-textarea v-model:value="taskEditForm.description" :rows="3" :disabled="!canEdit" />
            </a-form-item>
            <a-button v-if="canEdit" type="primary" size="small" :loading="savingDrawer" @click="saveDrawerEdit">保存任务修改</a-button>
          </a-form>
        </template>

        <a-divider>工作项协作评论（{{ wiComments.length }} · wi_comments）</a-divider>
        <div v-for="c in wiComments" :key="c.id" class="cm-item">
          <div class="cm-meta">
            <strong>{{ c.author?.full_name || c.author?.username || '成员' }}</strong>
            <span>{{ c.created_at ? dayjs(c.created_at).format('MM-DD HH:mm') : '' }}</span>
          </div>
          <div style="white-space: pre-wrap; font-size: 13px">{{ c.content }}</div>
        </div>
        <div v-if="!isFrozen" style="margin-top: 10px; display: flex; flex-direction: column; gap: 8px">
          <a-select v-model:value="wiMentionIds" mode="multiple" size="small" placeholder="@提醒同事（同步飞书）" allow-clear>
            <a-select-option v-for="u in users" :key="u.id" :value="u.id">{{ u.full_name || u.username }}</a-select-option>
          </a-select>
          <a-textarea v-model:value="wiCommentText" :rows="2" placeholder="输入讨论、评审意见或验收说明..." />
          <a-button type="primary" size="small" style="align-self: flex-end" @click="submitWIComment">发送评论</a-button>
        </div>
      </a-drawer>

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
