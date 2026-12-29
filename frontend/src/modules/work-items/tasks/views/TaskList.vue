<script setup lang="ts">
/**
 * 全局研发任务中心（/tasks）—— 表格 + 敏捷看板双视图、行内快建与拖拽改态
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import { DeleteOutlined, PlusOutlined, ReloadOutlined, SearchOutlined } from '@ant-design/icons-vue'
import draggable from 'vuedraggable'
import dayjs from 'dayjs'
import { useProjectStore } from '@/stores/project'
import {
  PLATFORM_TAG_OPTIONS,
  TASK_STATUS_OPTIONS,
  TASK_TYPE_OPTIONS,
  taskApi,
  type WICommentItem,
  type WITaskItem,
} from '@/modules/work-items/api/reqTaskApi'

const router = useRouter()
const projectStore = useProjectStore()

const loading = ref(false)
const items = ref<WITaskItem[]>([])
const total = ref(0)
const viewMode = ref<'table' | 'kanban'>('table')
const projectId = ref<string | undefined>(undefined)
const taskTypeFilter = ref<string | undefined>(undefined)
const statusFilter = ref<string | undefined>(undefined)
const platformFilter = ref<string | undefined>(undefined)
const keyword = ref('')

// 快速创建
const quickProjectId = ref<string | undefined>(undefined)
const quickTaskType = ref<string>('dev')
const quickTitle = ref('')
const quickPlatform = ref<string | undefined>('backend')
const creating = ref(false)

// 详情抽屉
const detailOpen = ref(false)
const activeTask = ref<WITaskItem | null>(null)
const savingEdit = ref(false)
const editForm = ref<any>({})
const comments = ref<WICommentItem[]>([])
const newComment = ref('')
const mentionIds = ref<string[]>([])

const activeProjects = computed(() =>
  projectStore.projects.filter((p) => !['archived', 'terminated'].includes(String(p.status || '')))
)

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

const projMap = computed(() => {
  const m: Record<string, string> = {}
  for (const p of projectStore.projects) m[p.id] = p.name
  return m
})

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
      task_type: taskTypeFilter.value || undefined,
      status: statusFilter.value || undefined,
      platform_tag: platformFilter.value || undefined,
      keyword: keyword.value.trim() || undefined,
      limit: 200,
    })
    items.value = res.items || []
    total.value = res.total || 0
    syncBuckets()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载任务列表失败')
  } finally {
    loading.value = false
  }
}

async function handleQuickCreate() {
  if (!quickTitle.value.trim()) {
    message.warning('请输入任务标题')
    return
  }
  const pid =
    quickProjectId.value ?? (projectId.value && projectId.value !== '__unassigned__' ? projectId.value : null)
  creating.value = true
  try {
    const t = await taskApi.create({
      project_id: pid || null,
      title: quickTitle.value.trim(),
      task_type: quickTaskType.value || 'dev',
      platform_tag: quickTaskType.value === 'test' ? 'qa' : quickPlatform.value,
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

async function handleStatusChange(row: WITaskItem, status: string) {
  try {
    await taskApi.update(row.id, { status })
    row.status = status
    syncBuckets()
    message.success('任务状态已更新')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新失败')
    await fetchList()
  }
}

async function onKanbanDrop(targetStatus: string, evt: any) {
  const added = evt?.added?.element as WITaskItem | undefined
  if (!added || added.status === targetStatus) return
  await handleStatusChange(added, targetStatus)
}

async function openDetail(row: WITaskItem) {
  try {
    const d = await taskApi.get(row.id)
    activeTask.value = d
    editForm.value = {
      title: d.title,
      description: d.description || '',
      project_id: d.project_id || undefined,
      task_type: d.task_type || 'dev',
      status: d.status || 'todo',
      platform_tag: d.platform_tag || undefined,
      assignee_id: d.assignee_id || undefined,
      estimate_hours: d.estimate_hours ?? undefined,
      actual_hours: d.actual_hours ?? undefined,
      planned_start: d.planned_start || '',
      planned_end: d.planned_end || '',
    }
    comments.value = await taskApi.listComments(row.id)
    detailOpen.value = true
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载任务详情失败')
  }
}

async function saveDetailEdit() {
  if (!activeTask.value) return
  savingEdit.value = true
  try {
    const updated = await taskApi.update(activeTask.value.id, {
      title: editForm.value.title?.trim(),
      description: editForm.value.description,
      project_id: editForm.value.project_id || null,
      task_type: editForm.value.task_type || 'dev',
      status: editForm.value.status,
      platform_tag: editForm.value.platform_tag || null,
      assignee_id: editForm.value.assignee_id || null,
      estimate_hours: editForm.value.estimate_hours ?? null,
      actual_hours: editForm.value.actual_hours ?? null,
      planned_start: editForm.value.planned_start || null,
      planned_end: editForm.value.planned_end || null,
    })
    activeTask.value = updated
    message.success('任务已更新')
    await fetchList()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存失败')
  } finally {
    savingEdit.value = false
  }
}

async function submitComment() {
  if (!activeTask.value || !newComment.value.trim()) return
  try {
    const c = await taskApi.createComment(activeTask.value.id, {
      content: newComment.value.trim(),
      mentioned_user_ids: mentionIds.value,
    })
    comments.value.push(c)
    newComment.value = ''
    mentionIds.value = []
    message.success('评论已发送')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '发送失败')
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
      await fetchList()
    },
  })
}

onMounted(async () => {
  await Promise.all([
    projectStore.projects.length ? Promise.resolve() : projectStore.fetchProjects(),
    projectStore.users.length ? Promise.resolve() : projectStore.fetchUsers(),
  ])
  quickProjectId.value = activeProjects.value[0]?.id || projectStore.projects[0]?.id
  await fetchList()
})
</script>

<template>
  <div class="task-page">
    <div class="page-head">
      <div class="ph-left">
        <h2>研发与测试任务（TASK）</h2>
        <a-tag color="blue">共 {{ total }} 条</a-tag>
        <a-segmented
          v-model:value="viewMode"
          size="small"
          :options="[
            { label: '表格清单', value: 'table' },
            { label: '敏捷看板', value: 'kanban' },
          ]"
        />
      </div>
      <div class="ph-filters">
        <a-select v-model:value="projectId" allow-clear show-search option-filter-prop="label" placeholder="全部项目" style="width: 175px" @change="fetchList">
          <a-select-option value="__unassigned__" label="无归属项目任务">📥 无归属项目任务</a-select-option>
          <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
        </a-select>
        <a-select v-model:value="taskTypeFilter" allow-clear placeholder="任务类型" style="width: 110px" :options="TASK_TYPE_OPTIONS" @change="fetchList" />
        <a-select v-model:value="platformFilter" allow-clear placeholder="端侧" style="width: 105px" @change="fetchList" :options="PLATFORM_TAG_OPTIONS" />
        <a-select v-model:value="statusFilter" allow-clear placeholder="状态" style="width: 110px" @change="fetchList">
          <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
        </a-select>
        <a-input v-model:value="keyword" allow-clear placeholder="搜索编号/标题" style="width: 170px" @press-enter="fetchList" @change="() => !keyword && fetchList()">
          <template #prefix><SearchOutlined /></template>
        </a-input>
        <a-button @click="fetchList"><ReloadOutlined /></a-button>
      </div>
    </div>

    <div class="quick-create-bar">
      <a-select v-model:value="quickProjectId" allow-clear show-search option-filter-prop="label" placeholder="所属项目（可选）" style="width: 175px">
        <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
      </a-select>
      <a-select v-model:value="quickTaskType" style="width: 105px" :options="TASK_TYPE_OPTIONS" />
      <a-select v-model:value="quickPlatform" style="width: 110px" :options="PLATFORM_TAG_OPTIONS" />
      <a-input v-model:value="quickTitle" placeholder="输入开发任务或测试准备任务标题按 Enter 快速新建..." style="flex: 1" @press-enter="handleQuickCreate" />
      <a-button type="primary" :loading="creating" @click="handleQuickCreate">
        <template #icon><PlusOutlined /></template>快建任务
      </a-button>
    </div>

    <div v-if="viewMode === 'table'" class="table-card">
      <a-table :data-source="items" :loading="loading" row-key="id" size="small" :pagination="{ pageSize: 25 }">
        <a-table-column title="编号" data-index="task_code" width="110">
          <template #default="{ record }">
            <a class="code-link" @click="openDetail(record)">{{ record.task_code }}</a>
          </template>
        </a-table-column>
        <a-table-column title="任务标题" key="title">
          <template #default="{ record }">
            <a class="title-link" @click="openDetail(record)">{{ record.title }}</a>
            <a-tag v-if="record.requirement_code" color="cyan" style="margin-left: 6px">{{ record.requirement_code }}</a-tag>
          </template>
        </a-table-column>
        <a-table-column title="项目" key="proj" width="140">
          <template #default="{ record }">
            <a v-if="record.project_id" @click="router.push(`/management/projects/${record.project_id}?tab=work_items`)">{{ projMap[record.project_id] || '-' }}</a>
            <span v-else style="color: rgba(255,255,255,0.45)">独立任务</span>
          </template>
        </a-table-column>
        <a-table-column title="类型" data-index="task_type" width="88">
          <template #default="{ record }">
            <a-tag :color="record.task_type === 'test' ? 'purple' : record.task_type === 'design' ? 'cyan' : record.task_type === 'ops' ? 'orange' : 'blue'">
              {{ record.task_type === 'test' ? '测试' : record.task_type === 'design' ? '设计' : record.task_type === 'ops' ? '运维' : '研发' }}
            </a-tag>
          </template>
        </a-table-column>
        <a-table-column title="端侧" data-index="platform_tag" width="90">
          <template #default="{ record }">
            <a-tag v-if="record.platform_tag">{{ record.platform_tag }}</a-tag>
          </template>
        </a-table-column>
        <a-table-column title="状态" key="status" width="120">
          <template #default="{ record }">
            <a-select :value="record.status" size="small" style="width: 105px" @change="(v: any) => handleStatusChange(record, String(v))">
              <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
            </a-select>
          </template>
        </a-table-column>
        <a-table-column title="责任人" key="assignee" width="105">
          <template #default="{ record }">{{ record.assignee?.full_name || record.assignee?.username || '-' }}</template>
        </a-table-column>
        <a-table-column title="工时" key="est" width="110">
          <template #default="{ record }">{{ record.estimate_hours ?? '-' }}h<span v-if="record.actual_hours != null" style="color: rgba(255,255,255,0.45)"> / 实{{ record.actual_hours }}h</span></template>
        </a-table-column>
        <a-table-column title="操作" key="action" width="70">
          <template #default="{ record }">
            <a-button type="link" size="small" danger @click="handleDelete(record)"><DeleteOutlined /></a-button>
          </template>
        </a-table-column>
      </a-table>
    </div>

    <!-- 拖拽敏捷看板 -->
    <div v-else class="kanban-board">
      <div v-for="col in KANBAN_COLS" :key="col.key" class="kb-col">
        <div class="kb-col-head" :style="{ borderTopColor: col.color }">
          <span>{{ col.label }}</span>
          <a-badge :count="kanbanBuckets[col.key]?.length || 0" :number-style="{ backgroundColor: col.color }" />
        </div>
        <draggable
          v-model="kanbanBuckets[col.key]"
          group="tasks-board"
          item-key="id"
          class="kb-list"
          @change="(e: any) => onKanbanDrop(col.key, e)"
        >
          <template #item="{ element }">
            <div class="kb-card" @click="openDetail(element)">
              <div class="kbc-top">
                <span class="code-link">{{ element.task_code }}</span>
                <a-space :size="4">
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
      </div>
    </div>

    <a-drawer v-model:open="detailOpen" :title="activeTask ? `${activeTask.task_code} · 任务详情` : '任务详情'" width="540">
      <template v-if="activeTask">
        <a-form layout="vertical" size="small">
          <a-form-item label="任务标题">
            <a-input v-model:value="editForm.title" />
          </a-form-item>
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px">
            <a-form-item label="归属项目">
              <a-select v-model:value="editForm.project_id" allow-clear show-search option-filter-prop="label" placeholder="无归属项目">
                <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
              </a-select>
            </a-form-item>
            <a-form-item label="任务类型">
              <a-select v-model:value="editForm.task_type" :options="TASK_TYPE_OPTIONS" />
            </a-form-item>
          </div>
          <div style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 10px">
            <a-form-item label="状态">
              <a-select v-model:value="editForm.status">
                <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
              </a-select>
            </a-form-item>
            <a-form-item label="端侧">
              <a-select v-model:value="editForm.platform_tag" allow-clear :options="PLATFORM_TAG_OPTIONS" />
            </a-form-item>
            <a-form-item label="责任人">
              <a-select v-model:value="editForm.assignee_id" allow-clear show-search option-filter-prop="label">
                <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
              </a-select>
            </a-form-item>
            <a-form-item label="预估工时 (h)">
              <a-input-number v-model:value="editForm.estimate_hours" :min="0" :step="2" style="width: 100%" />
            </a-form-item>
            <a-form-item label="实际耗时 (h)">
              <a-input-number v-model:value="editForm.actual_hours" :min="0" style="width: 100%" />
            </a-form-item>
            <a-form-item label="计划截止">
              <a-input v-model:value="editForm.planned_end" type="date" />
            </a-form-item>
          </div>
          <a-form-item label="任务说明">
            <a-textarea v-model:value="editForm.description" :rows="3" />
          </a-form-item>
          <a-button type="primary" size="small" :loading="savingEdit" @click="saveDetailEdit">保存修改</a-button>
        </a-form>
        <a-divider>任务评论（{{ comments.length }}）</a-divider>
        <div v-for="c in comments" :key="c.id" class="cm-item">
          <div class="cm-meta">
            <strong>{{ c.author?.full_name || c.author?.username || '成员' }}</strong>
            <span>{{ c.created_at ? dayjs(c.created_at).format('MM-DD HH:mm') : '' }}</span>
          </div>
          <div>{{ c.content }}</div>
        </div>
        <div style="margin-top: 10px; display: flex; flex-direction: column; gap: 8px">
          <a-select v-model:value="mentionIds" mode="multiple" size="small" placeholder="@提醒同事（同步推飞书）" allow-clear>
            <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id">{{ u.full_name || u.username }}</a-select-option>
          </a-select>
          <div style="display: flex; gap: 8px">
            <a-input v-model:value="newComment" placeholder="输入进展或联调备注..." @press-enter="submitComment" />
            <a-button type="primary" @click="submitComment">发送</a-button>
          </div>
        </div>
      </template>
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
  gap: 12px;
  padding: 16px;
  overflow: hidden;
  background: #141414;
  color: rgba(255, 255, 255, 0.9);
}
.page-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
.ph-left {
  display: flex;
  align-items: center;
  gap: 10px;
}
.ph-left h2 {
  margin: 0;
  font-size: 18px;
  color: rgba(255, 255, 255, 0.92);
}
.ph-filters {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.quick-create-bar {
  display: flex;
  gap: 8px;
  background: #1f1f1f;
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid #303030;
}
.table-card {
  flex: 1;
  min-height: 0;
  overflow: auto;
  background: #1f1f1f;
  border-radius: 10px;
  border: 1px solid #303030;
  padding: 12px;
}
.kanban-board {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: repeat(4, minmax(240px, 1fr));
  gap: 12px;
  overflow-x: auto;
  overflow-y: hidden;
}
.kb-col {
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}
.kb-col-head {
  padding: 10px 12px;
  font-weight: 600;
  background: #262626;
  border-top: 3px solid #2563eb;
  border-bottom: 1px solid #303030;
  color: rgba(255, 255, 255, 0.9);
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.kb-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.kb-card {
  background: #262626;
  border: 1px solid #303030;
  border-radius: 8px;
  padding: 10px;
  cursor: pointer;
  transition: border-color 0.15s;
}
.kb-card:hover {
  border-color: #1677ff;
}
.kbc-top {
  display: flex;
  justify-content: space-between;
  margin-bottom: 6px;
}
.kbc-title {
  font-weight: 500;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.9);
  margin-bottom: 8px;
}
.kbc-foot {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
}
.code-link {
  font-family: ui-monospace, monospace;
  font-weight: 600;
  color: #60a5fa;
}
.title-link {
  color: rgba(255, 255, 255, 0.9);
  font-weight: 500;
}
.title-link:hover {
  color: #60a5fa;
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
