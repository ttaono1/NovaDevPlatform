<script setup lang="ts">
/**
 * 项目敏捷迭代与冲刺面板（ProjectSprintsTab v2.3）
 * - 新建/编辑迭代补齐「关联交付版本 (version_id)」下拉与「📦 版本号」胶囊（默认预选首个未发布版本）
 * - 全面白话化：Scope Creep 插单 ➔ 中途新增
 * - 接入父级 onlyMine 过滤，点击工作项触发 @open-work-item 原地滑出抽屉不跳 Tab
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  ArrowRightOutlined,
  CheckCircleOutlined,
  DeleteOutlined,
  EditOutlined,
  PlayCircleOutlined,
  PlusOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import VChart from 'vue-echarts'
import { use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import type { Version } from '@/types'
import { projectWorkspaceApi } from '@/modules/projects/api/projectApi'
import {
  REQ_STATUS_OPTIONS,
  TASK_STATUS_OPTIONS,
  requirementApi,
  taskApi,
  type WIRequirementItem,
  type WITaskItem,
} from '@/modules/work-items/api/reqTaskApi'

use([CanvasRenderer, LineChart, BarChart, GridComponent, TooltipComponent, LegendComponent])

const props = defineProps<{
  projectId: string
  canManage: boolean
  canCollaborate?: boolean
  isFrozen?: boolean
  onlyMine?: boolean
  currentUserId?: string
  initialSprintId?: string | null
}>()

const canEditItems = computed(() => (props.canManage || props.canCollaborate !== false) && !props.isFrozen)
const router = useRouter()

const emit = defineEmits<{
  (e: 'changed'): void
  (e: 'open-work-item', type: 'requirement' | 'task' | 'defect', id: string): void
}>()

const loading = ref(false)
const sprints = ref<any[]>([])
const versions = ref<Version[]>([])
const velocity = ref<any[]>([])
const selectedSprintId = ref<string | null>(null)
const burndownData = ref<any | null>(null)
const backlogReqs = ref<WIRequirementItem[]>([])
const backlogTasks = ref<WITaskItem[]>([])

const versionNumberMap = computed(() => {
  const m: Record<string, string> = {}
  for (const v of versions.value) m[v.id] = v.version_number
  return m
})

// 新建 / 编辑迭代弹窗
const createOpen = ref(false)
const editingSprintId = ref<string | null>(null)
const sprintForm = ref({
  name: '',
  goal: '',
  version_id: undefined as string | undefined,
  start_date: dayjs().format('YYYY-MM-DD'),
  end_date: dayjs().add(13, 'day').format('YYYY-MM-DD'),
  capacity_points: 120,
})

// 结束结转弹窗
const completeOpen = ref(false)
const completeCarryoverId = ref<string | undefined>(undefined)
const completeNote = ref('')
const completing = ref(false)

const selectedSprint = computed(() => sprints.value.find((s) => s.id === selectedSprintId.value) || null)
const targetCarryoverSprints = computed(() =>
  sprints.value.filter((s) => s.id !== selectedSprintId.value && s.status !== 'completed')
)

const filteredBacklogReqs = computed(() => {
  if (!props.onlyMine || !props.currentUserId) return backlogReqs.value
  return backlogReqs.value.filter(
    (r) => r.owner_id === props.currentUserId || r.dev_owner_id === props.currentUserId || r.qa_owner_id === props.currentUserId
  )
})
const filteredBacklogTasks = computed(() => {
  if (!props.onlyMine || !props.currentUserId) return backlogTasks.value
  return backlogTasks.value.filter((t) => t.assignee_id === props.currentUserId)
})

const filteredSprintReqs = computed(() => {
  const list = selectedSprint.value?.requirements || []
  if (!props.onlyMine || !props.currentUserId) return list
  return list.filter((r: any) => r.owner_id === props.currentUserId)
})
const filteredSprintTasks = computed(() => {
  const list = selectedSprint.value?.tasks || []
  if (!props.onlyMine || !props.currentUserId) return list
  return list.filter((t: any) => t.assignee_id === props.currentUserId)
})
const filteredSprintDefects = computed(() => {
  const list = selectedSprint.value?.defects || []
  if (!props.onlyMine || !props.currentUserId) return list
  return list.filter((d: any) => Array.isArray(d.assignee_ids) && d.assignee_ids.includes(props.currentUserId))
})

async function loadAll() {
  if (!props.projectId) return
  loading.value = true
  try {
    const [spRes, verList, blReqs, blTasks] = await Promise.all([
      projectWorkspaceApi.listSprints(props.projectId),
      projectWorkspaceApi.listVersions(props.projectId).catch(() => []),
      requirementApi.list({ project_id: props.projectId, unassigned_sprint: true, limit: 100 }).catch(() => ({ items: [] })),
      taskApi.list({ project_id: props.projectId, unassigned_sprint: true, limit: 100 }).catch(() => ({ items: [] })),
    ])
    sprints.value = spRes.items || []
    versions.value = verList || []
    velocity.value = spRes.velocity || []
    backlogReqs.value = blReqs.items || []
    backlogTasks.value = blTasks.items || []

    if (props.initialSprintId && sprints.value.some((s) => s.id === props.initialSprintId)) {
      selectedSprintId.value = props.initialSprintId
    } else if (!selectedSprintId.value || !sprints.value.some((s) => s.id === selectedSprintId.value)) {
      const active = sprints.value.find((s) => s.status === 'active') || sprints.value[0]
      selectedSprintId.value = active ? active.id : null
    }
    if (selectedSprintId.value) {
      await loadBurndown(selectedSprintId.value)
    } else {
      burndownData.value = null
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载迭代数据失败')
  } finally {
    loading.value = false
  }
}

let burndownSeq = 0
async function loadBurndown(sid: string) {
  const seq = ++burndownSeq
  try {
    const res = await projectWorkspaceApi.getSprintBurndown(props.projectId, sid)
    if (seq === burndownSeq) burndownData.value = res
  } catch {
    if (seq === burndownSeq) burndownData.value = null
  }
}

watch(selectedSprintId, (sid) => {
  completeCarryoverId.value = undefined
  if (sid) loadBurndown(sid)
})
watch(
  () => props.initialSprintId,
  (sid) => {
    if (sid && sprints.value.some((s) => s.id === sid)) {
      selectedSprintId.value = sid
    }
  }
)
watch(() => props.projectId, loadAll)
onMounted(loadAll)

function openCreateSprintModal() {
  editingSprintId.value = null
  const defaultVer = versions.value.find((v) => v.status !== 'published') || versions.value[0]
  sprintForm.value = {
    name: `Sprint ${sprints.value.length + 1}`,
    goal: '',
    version_id: defaultVer?.id || undefined,
    start_date: dayjs().format('YYYY-MM-DD'),
    end_date: dayjs().add(13, 'day').format('YYYY-MM-DD'),
    capacity_points: 120,
  }
  createOpen.value = true
}

function openEditSprintModal(sp: any) {
  editingSprintId.value = sp.id
  sprintForm.value = {
    name: sp.name || '',
    goal: sp.goal || '',
    version_id: sp.version_id || undefined,
    start_date: sp.start_date || dayjs().format('YYYY-MM-DD'),
    end_date: sp.end_date || dayjs().add(13, 'day').format('YYYY-MM-DD'),
    capacity_points: sp.capacity_points ?? 120,
  }
  createOpen.value = true
}

async function handleSaveSprint() {
  if (!sprintForm.value.name.trim()) {
    message.warning('请输入迭代名称')
    return
  }
  const payload = {
    name: sprintForm.value.name.trim(),
    goal: sprintForm.value.goal?.trim() || null,
    version_id: sprintForm.value.version_id || null,
    start_date: sprintForm.value.start_date || null,
    end_date: sprintForm.value.end_date || null,
    capacity_points: sprintForm.value.capacity_points,
  }
  try {
    if (editingSprintId.value) {
      await projectWorkspaceApi.updateSprint(props.projectId, editingSprintId.value, payload)
      message.success('迭代信息已更新')
    } else {
      const created = await projectWorkspaceApi.createSprint(props.projectId, payload)
      message.success('迭代已创建')
      selectedSprintId.value = created.id
    }
    createOpen.value = false
    await loadAll()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存迭代失败')
  }
}

async function handleStartSprint() {
  if (!selectedSprint.value) return
  Modal.confirm({
    title: `启动迭代「${selectedSprint.value.name}」？`,
    content: '启动后将记录当前迭代内工作项及预估工时作为初始承诺，后续新排入单据会自动标识为「中途新增」。',
    onOk: async () => {
      try {
        await projectWorkspaceApi.startSprint(props.projectId, selectedSprint.value.id)
        message.success('迭代已启动')
        await loadAll()
        emit('changed')
      } catch (e: any) {
        message.error(e?.response?.data?.detail || '启动迭代失败')
      }
    },
  })
}

async function handleCompleteSprint() {
  if (!selectedSprint.value) return
  completing.value = true
  try {
    const res = await projectWorkspaceApi.completeSprint(props.projectId, selectedSprint.value.id, {
      carryover_to_sprint_id: completeCarryoverId.value || null,
      retrospective_note: completeNote.value.trim() || undefined,
    })
    message.success(`迭代已结束，结转未完成项 ${res.carryover?.total_carried || 0} 条（已自动顺延排期截止日）`)
    completeOpen.value = false
    completeCarryoverId.value = undefined
    completeNote.value = ''
    await loadAll()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '结束迭代失败')
  } finally {
    completing.value = false
  }
}

function handleDeleteSprint(sp: any) {
  Modal.confirm({
    title: `删除迭代「${sp.name}」？`,
    content: '该迭代内工作项不会被删除，将安全退回待排期池。',
    okType: 'danger',
    onOk: async () => {
      try {
        await projectWorkspaceApi.deleteSprint(props.projectId, sp.id)
        message.success('迭代已删除')
        if (selectedSprintId.value === sp.id) selectedSprintId.value = null
        await loadAll()
        emit('changed')
      } catch (e: any) {
        message.error(e?.response?.data?.detail || '删除迭代失败')
      }
    },
  })
}

const reqStatusMap = Object.fromEntries(REQ_STATUS_OPTIONS.map((o) => [o.value, o]))
const taskStatusMap = Object.fromEntries(TASK_STATUS_OPTIONS.map((o) => [o.value, o]))

async function removeReqFromSprint(reqId: string, code: string) {
  try {
    await requirementApi.update(reqId, { sprint_id: null })
    message.success(`已将 ${code} 移回待排期池`)
    await loadAll()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '移出迭代失败')
  }
}

async function removeTaskFromSprint(taskId: string, code: string) {
  try {
    await taskApi.update(taskId, { sprint_id: null })
    message.success(`已将 ${code} 移回待排期池`)
    await loadAll()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '移出迭代失败')
  }
}

function openItemDrawerInPlace(kind: 'requirement' | 'task' | 'defect', idVal: string) {
  emit('open-work-item', kind, idVal)
}

async function assignReqToSelectedSprint(req: WIRequirementItem) {
  if (!selectedSprint.value || selectedSprint.value.status === 'completed') {
    message.warning('请先选择一个未结束的目标迭代')
    return
  }
  try {
    await requirementApi.update(req.id, { sprint_id: selectedSprint.value.id })
    message.success(`已将 ${req.req_code} 排入 ${selectedSprint.value.name}（已自动对齐版本与排期日期）`)
    await loadAll()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '排入迭代失败')
  }
}

async function assignTaskToSelectedSprint(task: WITaskItem) {
  if (!selectedSprint.value || selectedSprint.value.status === 'completed') {
    message.warning('请先选择一个未结束的目标迭代')
    return
  }
  try {
    await taskApi.update(task.id, { sprint_id: selectedSprint.value.id })
    message.success(`已将 ${task.task_code} 排入 ${selectedSprint.value.name}（已自动对齐版本与排期日期）`)
    await loadAll()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '排入迭代失败')
  }
}

const burndownOption = computed(() => {
  const series = burndownData.value?.series || []
  const dates = series.map((p: any) => p.date.slice(5))
  return {
    backgroundColor: 'transparent',
    tooltip: { trigger: 'axis', backgroundColor: '#1f1f1f', borderColor: '#303030', textStyle: { color: '#f3f4f6' } },
    legend: { bottom: 0, textStyle: { fontSize: 11, color: 'rgba(255,255,255,0.68)' } },
    grid: { top: 24, left: 38, right: 16, bottom: 34 },
    xAxis: {
      type: 'category',
      data: dates,
      axisLabel: { fontSize: 11, color: 'rgba(255,255,255,0.6)' },
      axisLine: { lineStyle: { color: '#303030' } },
    },
    yAxis: {
      type: 'value',
      name: '工时(h)',
      nameTextStyle: { fontSize: 11, color: 'rgba(255,255,255,0.55)' },
      axisLabel: { fontSize: 11, color: 'rgba(255,255,255,0.6)' },
      splitLine: { lineStyle: { color: '#2b2b2b' } },
    },
    series: [
      {
        name: '理想剩余',
        type: 'line',
        data: series.map((p: any) => p.ideal),
        lineStyle: { type: 'dashed', color: '#64748b' },
        symbol: 'none',
      },
      {
        name: '实际剩余',
        type: 'line',
        data: series.map((p: any) => p.remaining),
        smooth: true,
        itemStyle: { color: '#3b82f6' },
        areaStyle: { color: 'rgba(59, 130, 246, 0.16)' },
      },
      {
        name: '中途新增',
        type: 'bar',
        barMaxWidth: 14,
        data: series.map((p: any) => p.added),
        itemStyle: { color: 'rgba(245, 158, 11, 0.65)' },
      },
    ],
  }
})

const velocityOption = computed(() => {
  const list = velocity.value || []
  return {
    backgroundColor: 'transparent',
    tooltip: { trigger: 'axis', backgroundColor: '#1f1f1f', borderColor: '#303030', textStyle: { color: '#f3f4f6' } },
    legend: { bottom: 0, textStyle: { fontSize: 11, color: 'rgba(255,255,255,0.68)' } },
    grid: { top: 24, left: 38, right: 16, bottom: 34 },
    xAxis: {
      type: 'category',
      data: list.map((v: any) => v.name),
      axisLabel: { fontSize: 11, color: 'rgba(255,255,255,0.6)' },
      axisLine: { lineStyle: { color: '#303030' } },
    },
    yAxis: {
      type: 'value',
      name: '工时(h)',
      nameTextStyle: { fontSize: 11, color: 'rgba(255,255,255,0.55)' },
      axisLabel: { fontSize: 11, color: 'rgba(255,255,255,0.6)' },
      splitLine: { lineStyle: { color: '#2b2b2b' } },
    },
    series: [
      { name: '承诺工时', type: 'bar', data: list.map((v: any) => v.committed_points), itemStyle: { color: '#60a5fa' } },
      { name: '实际完成', type: 'bar', data: list.map((v: any) => v.completed_points), itemStyle: { color: '#10b981' } },
    ],
  }
})

defineExpose({ reload: loadAll })
</script>

<template>
  <div class="sprints-wrap">
    <div class="sp-top-bar">
      <div class="sp-tabs">
        <a-select v-model:value="selectedSprintId" placeholder="选择迭代周期" style="width: 265px" size="small">
          <a-select-option v-for="s in sprints" :key="s.id" :value="s.id">
            {{ s.name }}（{{ s.status === 'active' ? '进行中' : s.status === 'completed' ? '已完成' : '规划中' }}）
            {{ s.version_number || (s.version_id && versionNumberMap[s.version_id]) ? `· ${s.version_number || versionNumberMap[s.version_id]}` : '' }}
          </a-select-option>
        </a-select>
        <template v-if="selectedSprint">
          <a-tag :color="selectedSprint.status === 'active' ? 'processing' : selectedSprint.status === 'completed' ? 'success' : 'default'">
            {{ selectedSprint.status === 'active' ? '进行中' : selectedSprint.status === 'completed' ? '已完成' : '规划中' }}
          </a-tag>
          <a-tag
            v-if="selectedSprint.version_number || (selectedSprint.version_id && versionNumberMap[selectedSprint.version_id])"
            color="cyan"
            style="margin: 0"
          >
            📦 {{ selectedSprint.version_number || versionNumberMap[selectedSprint.version_id] }}
          </a-tag>
          <span class="sp-dates">{{ selectedSprint.start_date }} ~ {{ selectedSprint.end_date }}</span>
          <a-tag v-if="selectedSprint.added_points > 0" color="warning">
            中途新增 +{{ selectedSprint.added_points }}h
          </a-tag>
        </template>
      </div>
      <div class="sp-actions">
        <a-button v-if="canManage && selectedSprint?.status === 'planned'" type="primary" size="small" @click="handleStartSprint">
          <PlayCircleOutlined /> 启动迭代
        </a-button>
        <a-button v-if="canManage && selectedSprint?.status === 'active'" type="primary" ghost size="small" @click="completeOpen = true">
          <CheckCircleOutlined /> 结束并结转
        </a-button>
        <a-button
          v-if="canManage && selectedSprint && selectedSprint.status !== 'completed'"
          size="small"
          @click="openEditSprintModal(selectedSprint)"
        >
          <EditOutlined /> 编辑
        </a-button>
        <a-button v-if="canManage && selectedSprint" danger size="small" @click="handleDeleteSprint(selectedSprint)">
          <DeleteOutlined />
        </a-button>
        <a-button v-if="canManage" type="primary" size="small" @click="openCreateSprintModal">
          <PlusOutlined /> 新建迭代
        </a-button>
      </div>
    </div>

    <a-empty v-if="!sprints.length && !loading" description="该项目暂未创建迭代，点击右上角「新建迭代」规划开发冲刺" />

    <template v-else-if="selectedSprint">
      <!-- 燃尽图 + 团队速率双图表 -->
      <div class="charts-grid">
        <div class="chart-card">
          <div class="cc-title">
            <span>迭代燃尽图（含中途新增追踪）</span>
            <span class="cc-meta">
              完成 {{ selectedSprint.completed_points }}/{{ selectedSprint.total_points }}h（初始承诺 {{ selectedSprint.committed_points }}h）
            </span>
          </div>
          <VChart :option="burndownOption" autoresize style="height: 220px" />
        </div>
        <div class="chart-card">
          <div class="cc-title">
            <span>历史迭代速率</span>
            <span class="cc-meta">共 {{ velocity.length }} 个已完结迭代</span>
          </div>
          <a-empty v-if="!velocity.length" description="完成首个迭代后自动沉淀团队速率柱状图" style="margin-top: 32px" />
          <VChart v-else :option="velocityOption" autoresize style="height: 220px" />
        </div>
      </div>

      <!-- 左右分栏：待排期池 vs 当前迭代内容 -->
      <div class="planner-grid">
        <div class="planner-col">
          <div class="pc-head">待排期池（{{ filteredBacklogReqs.length }} 需求 / {{ filteredBacklogTasks.length }} 任务）</div>
          <div class="pc-list">
            <div v-for="r in filteredBacklogReqs" :key="r.id" class="plan-item" style="cursor: pointer" @click="openItemDrawerInPlace('requirement', r.id)">
              <a-tag color="cyan">{{ r.req_code }}</a-tag>
              <span class="pi-title">{{ r.title }}</span>
              <span class="pi-pt">{{ (r.tasks_hours_total && r.tasks_hours_total > 0) ? r.tasks_hours_total : (r.estimate_hours ?? r.story_points ?? 0) }}h</span>
              <a-button v-if="canEditItems && selectedSprint.status !== 'completed'" type="link" size="small" @click.stop="assignReqToSelectedSprint(r)">
                排入 <ArrowRightOutlined />
              </a-button>
            </div>
            <div v-for="t in filteredBacklogTasks" :key="t.id" class="plan-item" style="cursor: pointer" @click="openItemDrawerInPlace('task', t.id)">
              <a-tag :color="t.task_type === 'test' ? 'purple' : 'blue'">{{ t.task_type === 'test' ? '测试' : '研发' }} · {{ t.task_code }}</a-tag>
              <span class="pi-title">{{ t.title }}</span>
              <span class="pi-pt">{{ t.estimate_hours ?? t.story_points ?? 0 }}h</span>
              <a-button v-if="canEditItems && selectedSprint.status !== 'completed'" type="link" size="small" @click.stop="assignTaskToSelectedSprint(t)">
                排入 <ArrowRightOutlined />
              </a-button>
            </div>
            <a-empty v-if="!filteredBacklogReqs.length && !filteredBacklogTasks.length" description="暂无未排期需求或任务" />
          </div>
        </div>

        <div class="planner-col">
          <div class="pc-head">
            当前迭代【{{ selectedSprint.name }}】工作项（{{ selectedSprint.completed_items_count }}/{{ selectedSprint.total_items_count }} 已完成）
          </div>
          <div class="pc-list">
            <div v-for="r in filteredSprintReqs" :key="r.id" class="plan-item" style="cursor: pointer" @click="openItemDrawerInPlace('requirement', r.id)">
              <a-tag color="cyan">{{ r.code }}</a-tag>
              <span class="pi-title">{{ r.title }}</span>
              <span class="pi-pt">{{ r.estimate_hours ?? r.story_points ?? 0 }}h</span>
              <a-tag :color="reqStatusMap[r.status]?.color || (r.done ? 'green' : 'default')">
                {{ reqStatusMap[r.status]?.label || r.status }}
              </a-tag>
              <a-button
                v-if="canEditItems && selectedSprint.status !== 'completed'"
                type="text"
                size="small"
                danger
                title="移回待排期池"
                style="padding: 0 4px"
                @click.stop="removeReqFromSprint(r.id, r.code)"
              >
                ×
              </a-button>
            </div>
            <div v-for="t in filteredSprintTasks" :key="t.id" class="plan-item" style="cursor: pointer" @click="openItemDrawerInPlace('task', t.id)">
              <a-tag :color="t.task_type === 'test' ? 'purple' : 'blue'">{{ t.task_type === 'test' ? '测' : '研' }} · {{ t.code }}</a-tag>
              <span class="pi-title">{{ t.title }}</span>
              <span v-if="t.is_blocked"><a-tag color="red" size="small" style="margin: 0">🚧 阻塞</a-tag></span>
              <span class="pi-pt">{{ t.estimate_hours ?? t.story_points ?? 0 }}h</span>
              <span v-if="t.assignee_name" class="pi-pt">{{ t.assignee_name }}</span>
              <a-tag :color="taskStatusMap[t.status]?.color || (t.done ? 'green' : 'processing')">
                {{ taskStatusMap[t.status]?.label || t.status }}
              </a-tag>
              <a-button
                v-if="canEditItems && selectedSprint.status !== 'completed'"
                type="text"
                size="small"
                danger
                title="移回待排期池"
                style="padding: 0 4px"
                @click.stop="removeTaskFromSprint(t.id, t.code)"
              >
                ×
              </a-button>
            </div>
            <div v-for="d in filteredSprintDefects" :key="d.id" class="plan-item" style="cursor: pointer" @click="openItemDrawerInPlace('defect', d.id)">
              <a-tag color="red">{{ d.defect_num }}</a-tag>
              <span class="pi-title">{{ d.title }}</span>
              <a-tag>{{ d.status }}</a-tag>
            </div>
            <template v-if="selectedSprint.test_rounds?.length">
              <div style="font-size: 12px; font-weight: 600; color: #a78bfa; margin-top: 6px">
                关联提测与测试执行轮次（{{ selectedSprint.test_rounds.length }} 轮 · 点击直达执行台）
              </div>
              <div
                v-for="tr in selectedSprint.test_rounds"
                :key="tr.id"
                class="plan-item"
                style="cursor: pointer; border: 1px solid rgba(167, 139, 250, 0.3)"
                @click="router.push(`/testing/suites/${tr.id}?from_project=${projectId}&tab=plan&view=sprints`)"
              >
                <a-tag color="purple">R{{ tr.round_no }}</a-tag>
                <span class="pi-title">{{ tr.name }}</span>
                <span class="pi-pt">执{{ tr.execution_rate }}% · 过{{ tr.pass_rate }}%</span>
              </div>
            </template>
            <a-empty
              v-if="!(filteredSprintReqs.length || filteredSprintTasks.length || filteredSprintDefects.length)"
              :description="onlyMine ? '当前迭代暂无归属我的工作项' : '当前迭代尚无工作项，请从左侧待排期池一键排入'"
            />
          </div>
        </div>
      </div>
    </template>

    <!-- 新建 / 编辑迭代弹窗 -->
    <a-modal v-model:open="createOpen" :title="editingSprintId ? '编辑迭代与版本归属' : '新建敏捷迭代'" @ok="handleSaveSprint">
      <a-form layout="vertical">
        <div style="display: grid; grid-template-columns: 1.3fr 1fr; gap: 10px">
          <a-form-item label="迭代名称" required>
            <a-input v-model:value="sprintForm.name" placeholder="如：Sprint 2 · 支付重构与双端提测" />
          </a-form-item>
          <a-form-item label="关联交付版本（工作项排入自动跟随）">
            <a-select v-model:value="sprintForm.version_id" allow-clear placeholder="不关联特定版本">
              <a-select-option v-for="v in versions" :key="v.id" :value="v.id">
                {{ v.version_number }} ({{ v.version_name }})
              </a-select-option>
            </a-select>
          </a-form-item>
        </div>
        <a-form-item label="迭代目标">
          <a-textarea v-model:value="sprintForm.goal" :rows="2" />
        </a-form-item>
        <div style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 10px">
          <a-form-item label="开始日期">
            <a-input v-model:value="sprintForm.start_date" type="date" />
          </a-form-item>
          <a-form-item label="结束日期">
            <a-input v-model:value="sprintForm.end_date" type="date" />
          </a-form-item>
          <a-form-item label="容量上限 (h)">
            <a-input-number v-model:value="sprintForm.capacity_points" :min="1" :step="8" style="width: 100%" />
          </a-form-item>
        </div>
      </a-form>
    </a-modal>

    <!-- 结束并结转弹窗 -->
    <a-modal v-model:open="completeOpen" :title="`结束迭代 · ${selectedSprint?.name}`" :confirm-loading="completing" @ok="handleCompleteSprint">
      <a-form layout="vertical">
        <a-form-item label="未完成项结转去向（结转至新迭代时将自动顺延排期截止日）">
          <a-select v-model:value="completeCarryoverId" allow-clear placeholder="留空则退回待排期池">
            <a-select-option v-for="t in targetCarryoverSprints" :key="t.id" :value="t.id">{{ t.name }}</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="迭代复盘摘要（可选，随不可变快照永久留存）">
          <a-textarea v-model:value="completeNote" :rows="3" placeholder="记录本期交付亮点、延期原因与下期改进措施..." />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style scoped>
.sprints-wrap {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 4px 0 16px;
  overflow-y: auto;
}
.sp-top-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  background: #1f1f1f;
  padding: 10px 14px;
  border-radius: 10px;
  border: 1px solid #303030;
}
.sp-tabs,
.sp-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.sp-dates {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
}
.charts-grid {
  display: grid;
  grid-template-columns: 1.3fr 1fr;
  gap: 12px;
}
@media (max-width: 1000px) {
  .charts-grid,
  .planner-grid {
    grid-template-columns: 1fr;
  }
}
.chart-card {
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 10px;
  padding: 12px 14px;
}
.cc-title {
  display: flex;
  justify-content: space-between;
  font-weight: 600;
  font-size: 13px;
  margin-bottom: 6px;
  color: rgba(255, 255, 255, 0.9);
}
.cc-meta {
  font-weight: 400;
  color: rgba(255, 255, 255, 0.55);
  font-size: 12px;
}
.planner-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
.planner-col {
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 10px;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.pc-head {
  font-weight: 600;
  font-size: 13px;
  padding-bottom: 6px;
  border-bottom: 1px solid #303030;
  color: rgba(255, 255, 255, 0.9);
}
.pc-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 360px;
  overflow-y: auto;
}
.plan-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  background: rgba(255, 255, 255, 0.04);
  border-radius: 6px;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.88);
}
.plan-item:hover {
  background: rgba(59, 130, 246, 0.12);
}
.pi-title {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pi-pt {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.5);
}
</style>
