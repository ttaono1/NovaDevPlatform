<script setup lang="ts">
/**
 * 全局需求池（/requirements）—— 跨项目需求管理、一键多端拆分任务与基线变更透视
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  BranchesOutlined,
  DeleteOutlined,
  PlusOutlined,
  ReloadOutlined,
  SearchOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { useProjectStore } from '@/stores/project'
import {
  PLATFORM_TAG_OPTIONS,
  REQ_STATUS_OPTIONS,
  requirementApi,
  type WICommentItem,
  type WIRequirementItem,
} from '@/modules/work-items/api/reqTaskApi'

const router = useRouter()
const projectStore = useProjectStore()

const loading = ref(false)
const items = ref<WIRequirementItem[]>([])
const total = ref(0)
const projectId = ref<string | undefined>(undefined)
const statusFilter = ref<string | undefined>(undefined)
const priorityFilter = ref<string | undefined>(undefined)
const scopeChangeOnly = ref(false)
const keyword = ref('')

// 快速创建
const quickTitle = ref('')
const quickProjectId = ref<string | undefined>(undefined)
const quickPriority = ref('P1')
const creating = ref(false)

// 拆分任务弹窗
const splitOpen = ref(false)
const splitTarget = ref<WIRequirementItem | null>(null)
const splitPlatforms = ref<string[]>(['backend', 'web'])
const splitting = ref(false)

// 详情抽屉 & 评论
const detailOpen = ref(false)
const activeReq = ref<WIRequirementItem | null>(null)
const savingEdit = ref(false)
const editForm = ref<any>({})
const comments = ref<WICommentItem[]>([])
const newComment = ref('')
const mentionIds = ref<string[]>([])

const activeProjects = computed(() =>
  projectStore.projects.filter((p) => !['archived', 'terminated'].includes(String(p.status || '')))
)

const projMap = computed(() => {
  const m: Record<string, string> = {}
  for (const p of projectStore.projects) m[p.id] = p.name
  return m
})

async function fetchList() {
  loading.value = true
  try {
    const isUnassigned = projectId.value === '__unassigned__'
    const res = await requirementApi.list({
      project_id: !isUnassigned && projectId.value ? projectId.value : undefined,
      unassigned_project: isUnassigned || undefined,
      status: statusFilter.value || undefined,
      priority: priorityFilter.value || undefined,
      scope_change_only: scopeChangeOnly.value || undefined,
      keyword: keyword.value.trim() || undefined,
      limit: 150,
    })
    items.value = res.items || []
    total.value = res.total || 0
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载需求列表失败')
  } finally {
    loading.value = false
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
      priority: quickPriority.value,
      status: 'ready',
    })
    quickTitle.value = ''
    message.success(
      created.is_scope_change
        ? `已创建 ${created.req_code}（项目已锁基线，已自动标记为范围变更）`
        : pid
          ? `已创建 ${created.req_code}`
          : `已创建 ${created.req_code}（存入未立项需求池，立项后可随时归入项目）`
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
    message.success('状态已更新')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新失败')
  }
}

function openSplitModal(row: WIRequirementItem) {
  splitTarget.value = row
  splitPlatforms.value = row.platform_tags?.length ? [...row.platform_tags] : ['backend', 'web']
  splitOpen.value = true
}

async function confirmSplit() {
  if (!splitTarget.value || !splitPlatforms.value.length) return
  splitting.value = true
  try {
    const res = await requirementApi.splitTasks(splitTarget.value.id, { platforms: splitPlatforms.value })
    message.success(`已为 ${splitTarget.value.req_code} 拆分生成 ${res.created_count} 个研发任务`)
    splitOpen.value = false
    await fetchList()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '拆分任务失败')
  } finally {
    splitting.value = false
  }
}

async function openDetail(row: WIRequirementItem) {
  try {
    const d = await requirementApi.get(row.id)
    activeReq.value = d
    editForm.value = {
      title: d.title,
      description: d.description || '',
      project_id: d.project_id || undefined,
      priority: d.priority || 'P1',
      status: d.status || 'ready',
      story_points: d.story_points ?? 0,
      owner_id: d.owner_id || undefined,
      planned_start: d.planned_start || '',
      planned_end: d.planned_end || '',
    }
    comments.value = await requirementApi.listComments(row.id)
    detailOpen.value = true
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载详情失败')
  }
}

async function saveDetailEdit() {
  if (!activeReq.value) return
  savingEdit.value = true
  try {
    const updated = await requirementApi.update(activeReq.value.id, {
      title: editForm.value.title?.trim(),
      description: editForm.value.description,
      project_id: editForm.value.project_id || null,
      priority: editForm.value.priority,
      status: editForm.value.status,
      story_points: editForm.value.story_points ?? 0,
      owner_id: editForm.value.owner_id || null,
      planned_start: editForm.value.planned_start || null,
      planned_end: editForm.value.planned_end || null,
    })
    activeReq.value = updated
    message.success('需求已更新')
    await fetchList()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存失败')
  } finally {
    savingEdit.value = false
  }
}

async function submitComment() {
  if (!activeReq.value || !newComment.value.trim()) return
  try {
    const c = await requirementApi.createComment(activeReq.value.id, {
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

function handleDelete(row: WIRequirementItem) {
  Modal.confirm({
    title: `删除需求 ${row.req_code}？`,
    content: row.title,
    okType: 'danger',
    onOk: async () => {
      await requirementApi.delete(row.id)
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
  <div class="req-page">
    <div class="page-head">
      <div class="ph-left">
        <h2>需求池（REQ）</h2>
        <a-tag color="blue">共 {{ total }} 条</a-tag>
      </div>
      <div class="ph-filters">
        <a-select v-model:value="projectId" allow-clear show-search option-filter-prop="label" placeholder="全部项目 / 需求池" style="width: 195px" @change="fetchList">
          <a-select-option value="__unassigned__" label="未立项公共需求池">📥 未立项公共需求池</a-select-option>
          <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
        </a-select>
        <a-select v-model:value="statusFilter" allow-clear placeholder="状态" style="width: 115px" @change="fetchList">
          <a-select-option v-for="s in REQ_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
        </a-select>
        <a-select v-model:value="priorityFilter" allow-clear placeholder="优先级" style="width: 95px" @change="fetchList">
          <a-select-option value="P0">P0</a-select-option>
          <a-select-option value="P1">P1</a-select-option>
          <a-select-option value="P2">P2</a-select-option>
          <a-select-option value="P3">P3</a-select-option>
        </a-select>
        <a-checkbox v-model:checked="scopeChangeOnly" @change="fetchList">仅基线后插单</a-checkbox>
        <a-input v-model:value="keyword" allow-clear placeholder="搜索编号/标题" style="width: 180px" @press-enter="fetchList" @change="() => !keyword && fetchList()">
          <template #prefix><SearchOutlined /></template>
        </a-input>
        <a-button @click="fetchList"><ReloadOutlined /></a-button>
      </div>
    </div>

    <div class="quick-create-bar">
      <a-select v-model:value="quickProjectId" allow-clear show-search option-filter-prop="label" placeholder="归属项目（留空进未立项池）" style="width: 200px">
        <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
      </a-select>
      <a-select v-model:value="quickPriority" style="width: 80px">
        <a-select-option value="P0">P0</a-select-option>
        <a-select-option value="P1">P1</a-select-option>
        <a-select-option value="P2">P2</a-select-option>
        <a-select-option value="P3">P3</a-select-option>
      </a-select>
      <a-input
        v-model:value="quickTitle"
        placeholder="输入需求标题按 Enter 快速新建（锁基线后自动标记范围变更）"
        style="flex: 1"
        @press-enter="handleQuickCreate"
      />
      <a-button type="primary" :loading="creating" @click="handleQuickCreate">
        <template #icon><PlusOutlined /></template>快速新建需求
      </a-button>
    </div>

    <div class="table-card">
      <a-table
        :data-source="items"
        :loading="loading"
        row-key="id"
        size="small"
        :pagination="{ pageSize: 25, showTotal: (t: number) => `共 ${t} 条` }"
      >
        <a-table-column title="编号" data-index="req_code" width="105">
          <template #default="{ record }">
            <a class="code-link" @click="openDetail(record)">{{ record.req_code }}</a>
          </template>
        </a-table-column>
        <a-table-column title="需求标题" key="title">
          <template #default="{ record }">
            <a class="title-link" @click="openDetail(record)">{{ record.title }}</a>
            <a-tag v-if="record.is_scope_change" color="volcano" style="margin-left: 6px">基线变更</a-tag>
          </template>
        </a-table-column>
        <a-table-column title="所属项目" key="proj" width="150">
          <template #default="{ record }">
            <a v-if="record.project_id" @click="router.push(`/management/projects/${record.project_id}?tab=work_items`)">
              {{ projMap[record.project_id] || '-' }}
            </a>
            <a-tag v-else>未立项需求池</a-tag>
          </template>
        </a-table-column>
        <a-table-column title="优先级" data-index="priority" width="76">
          <template #default="{ record }">
            <a-tag :color="record.priority === 'P0' ? 'red' : record.priority === 'P1' ? 'orange' : 'blue'">{{ record.priority }}</a-tag>
          </template>
        </a-table-column>
        <a-table-column title="状态" key="status" width="120">
          <template #default="{ record }">
            <a-select :value="record.status" size="small" style="width: 105px" @change="(v: any) => handleStatusChange(record, String(v))">
              <a-select-option v-for="s in REQ_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
            </a-select>
          </template>
        </a-table-column>
        <a-table-column title="研发 / 测试进度" key="tasks" width="150">
          <template #default="{ record }">
            <a-space :size="4" wrap>
              <a-tag color="blue" style="margin: 0">
                研 {{ record.dev_task_done ?? record.task_done }}/{{ record.dev_task_total ?? record.task_total }}
              </a-tag>
              <a-tag v-if="(record.qa_task_total || 0) > 0" color="purple" style="margin: 0">
                测 {{ record.qa_task_done || 0 }}/{{ record.qa_task_total }}
              </a-tag>
              <a-tag v-if="record.open_defect_count > 0" color="red" style="margin: 0">{{ record.open_defect_count }} Bug</a-tag>
            </a-space>
          </template>
        </a-table-column>
        <a-table-column title="预估工时" width="85">
          <template #default="{ record }">{{ record.tasks_hours_total > 0 ? record.tasks_hours_total : (record.estimate_hours ?? record.story_points ?? 0) }}h</template>
        </a-table-column>
        <a-table-column title="负责人" key="owner" width="105">
          <template #default="{ record }">{{ record.owner?.full_name || record.owner?.username || '-' }}</template>
        </a-table-column>
        <a-table-column title="操作" key="action" width="140">
          <template #default="{ record }">
            <a-space size="small">
              <a-button type="link" size="small" @click="openSplitModal(record)">
                <BranchesOutlined /> 拆任务
              </a-button>
              <a-button type="link" size="small" danger @click="handleDelete(record)">
                <DeleteOutlined />
              </a-button>
            </a-space>
          </template>
        </a-table-column>
      </a-table>
    </div>

    <a-modal v-model:open="splitOpen" :title="`一键多端拆分任务 · ${splitTarget?.req_code}`" :confirm-loading="splitting" @ok="confirmSplit">
      <p style="color: #64748b; margin-bottom: 10px">选择需要拆分的端侧，系统将自动创建关联该需求及当前迭代的研发子任务：</p>
      <a-checkbox-group v-model:value="splitPlatforms" :options="PLATFORM_TAG_OPTIONS" />
    </a-modal>

    <a-drawer v-model:open="detailOpen" :title="activeReq ? `${activeReq.req_code} · 需求详情` : '需求详情'" width="560">
      <template v-if="activeReq">
        <a-form layout="vertical" size="small">
          <a-form-item label="需求标题">
            <a-input v-model:value="editForm.title" />
          </a-form-item>
          <a-form-item label="归属项目（支持立项后划入具体项目）">
            <a-select v-model:value="editForm.project_id" allow-clear show-search option-filter-prop="label" placeholder="未立项公共需求池">
              <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
            </a-select>
          </a-form-item>
          <div style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 10px">
            <a-form-item label="状态">
              <a-select v-model:value="editForm.status">
                <a-select-option v-for="s in REQ_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
              </a-select>
            </a-form-item>
            <a-form-item label="优先级">
              <a-select v-model:value="editForm.priority">
                <a-select-option value="P0">P0</a-select-option>
                <a-select-option value="P1">P1</a-select-option>
                <a-select-option value="P2">P2</a-select-option>
                <a-select-option value="P3">P3</a-select-option>
              </a-select>
            </a-form-item>
            <a-form-item label="预估工时 (h)">
              <a-input-number v-model:value="editForm.story_points" :min="0" :step="4" style="width: 100%" />
            </a-form-item>
            <a-form-item label="负责人">
              <a-select v-model:value="editForm.owner_id" allow-clear show-search option-filter-prop="label">
                <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
              </a-select>
            </a-form-item>
            <a-form-item label="计划开始">
              <a-input v-model:value="editForm.planned_start" type="date" />
            </a-form-item>
            <a-form-item label="计划截止">
              <a-input v-model:value="editForm.planned_end" type="date" />
            </a-form-item>
          </div>
          <a-form-item label="需求说明">
            <a-textarea v-model:value="editForm.description" :rows="3" />
          </a-form-item>
          <a-button type="primary" size="small" :loading="savingEdit" @click="saveDetailEdit">保存修改</a-button>
        </a-form>

        <a-divider>子任务（{{ activeReq.tasks_preview?.length || 0 }}）</a-divider>
        <div v-for="t in activeReq.tasks_preview || []" :key="t.id" class="sub-task-row">
          <a-tag color="blue">{{ t.task_code }}</a-tag>
          <span style="flex: 1">{{ t.title }}</span>
          <a-tag>{{ t.status }}</a-tag>
        </div>

        <a-divider>需求协作评论（{{ comments.length }} · wi_comments）</a-divider>
        <div class="comment-list">
          <div v-for="c in comments" :key="c.id" class="cm-item">
            <div class="cm-meta">
              <strong>{{ c.author?.full_name || c.author?.username || '成员' }}</strong>
              <span>{{ c.created_at ? dayjs(c.created_at).format('MM-DD HH:mm') : '' }}</span>
            </div>
            <div class="cm-body">{{ c.content }}</div>
          </div>
        </div>
        <div style="margin-top: 10px; display: flex; flex-direction: column; gap: 8px">
          <a-select v-model:value="mentionIds" mode="multiple" size="small" placeholder="@提醒同事（同步推飞书）" allow-clear>
            <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id">{{ u.full_name || u.username }}</a-select-option>
          </a-select>
          <a-textarea v-model:value="newComment" :rows="2" placeholder="输入需求讨论或验收意见..." />
          <a-button type="primary" size="small" style="align-self: flex-end" @click="submitComment">发送评论</a-button>
        </div>
      </template>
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
.sub-task-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border-bottom: 1px solid #303030;
}
.comment-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.cm-item {
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid #303030;
  padding: 8px 10px;
  border-radius: 8px;
}
.cm-meta {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
  margin-bottom: 4px;
}
.cm-body {
  font-size: 13px;
  white-space: pre-wrap;
  color: rgba(255, 255, 255, 0.85);
}
</style>
