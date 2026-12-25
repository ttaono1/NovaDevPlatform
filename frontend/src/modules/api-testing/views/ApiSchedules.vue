<!--
接口测试 - 定时任务管理

功能：
- 绑定测试计划定时执行，按空间划分权限与环境
- Cron 表达式或快速选择
- 启用/禁用/编辑/删除/手动触发
-->

<script setup lang="ts">
import { ref, onMounted, watch, computed } from 'vue'
import { message } from 'ant-design-vue'
import dayjs from 'dayjs'
import {
  ClockCircleOutlined,
  PlusOutlined,
  DeleteOutlined,
  CaretRightOutlined,
  SettingOutlined,
  DatabaseOutlined,
  ExperimentOutlined,
  CodeOutlined,
  GlobalOutlined,
} from '@ant-design/icons-vue'
import { scheduleApi, planApi, environmentApi } from '@/modules/api-testing/api/apiTestApi'
import { useUserStore } from '@/stores/user'
import { useSpaceStore, type SpaceType } from '@/stores/space'

interface ScheduleTask {
  id: string
  name: string
  description?: string
  plan_id: string
  plan_name?: string
  plan_space?: string
  cron_expression: string
  is_active: boolean
  last_run_at: string | null
  last_run_env_name: string | null
  next_run_at: string | null
  environment_id?: string
  environment_name?: string
  notification_config?: any
  created_by?: any
}

const loading = ref(false)
const tasks = ref<ScheduleTask[]>([])
const plans = ref<any[]>([])
const userStore = useUserStore()
const spaceStore = useSpaceStore()

// 空间权限计算
const isAdmin = computed(() => userStore.role === 'admin' || !!userStore.userInfo?.is_superuser)
const isTest = computed(() => userStore.role === 'test')
const currentUserId = computed(() => userStore.userInfo?.id)

const canWriteBaseline = computed(() => isAdmin.value || isTest.value || !!userStore.hasPermission('api:asset:baseline:edit'))
const canWriteTest = computed(() => isAdmin.value || isTest.value || !!userStore.hasPermission('api:asset:test:edit'))

// 弹窗表单状态
const modalVisible = ref(false)
const isCreating = ref(true)
const editingId = ref<string | null>(null)
const formSpace = ref<SpaceType>('baseline')
const editForm = ref({
  name: '',
  plan_id: '',
  environment_id: undefined as string | undefined,
  cron_expression: '',
  description: '',
})
const saving = ref(false)
const environments = ref<any[]>([])

// 列表空间 Tab 过滤
const activeSpaceTab = ref<string>('all')

const filteredTasks = computed(() => {
  if (activeSpaceTab.value === 'all') return tasks.value
  return tasks.value.filter(t => getTaskSpace(t) === activeSpaceTab.value)
})

const countBySpace = computed(() => {
  const counts = { all: tasks.value.length, baseline: 0, test: 0, dev: 0 }
  for (const t of tasks.value) {
    const s = getTaskSpace(t)
    if (s === 'baseline') counts.baseline++
    else if (s === 'test') counts.test++
    else if (s === 'dev') counts.dev++
  }
  return counts
})

// 根据当前所选空间过滤有效计划（包含权限校验）
const filteredPlansBySpace = computed(() => {
  return plans.value.filter(p => {
    if (p.space !== formSpace.value) return false
    if (p.can_edit === false) return false
    if (p.space === 'baseline' && !canWriteBaseline.value) return false
    if (p.space === 'test' && !canWriteTest.value) return false
    if (p.space === 'dev' && p.owner_id && currentUserId.value && p.owner_id !== currentUserId.value) return false
    return true
  })
})

const selectedPlan = computed(() => {
  if (!editForm.value.plan_id) return null
  return plans.value.find(p => p.id === editForm.value.plan_id) || null
})

const selectedEnvironment = computed(() => {
  if (!editForm.value.environment_id) return null
  return environments.value.find(e => e.id === editForm.value.environment_id) || null
})

function getTaskPlan(record: any) {
  return plans.value.find((p: any) => p.id === record.plan_id) || null
}

const columns = ref([
  { title: '序号', key: 'index', width: 70, align: 'center', fixed: 'left', resizable: true },
  { title: '任务ID', dataIndex: 'id', key: 'id', width: 100, resizable: true, ellipsis: true },
  { title: '任务名称', dataIndex: 'name', key: 'name', width: 200, minWidth: 150, resizable: true },
  { title: '所属空间', key: 'space', width: 105, align: 'center', resizable: true },
  { title: '测试计划', dataIndex: 'plan_name', key: 'plan_name', width: 220, minWidth: 160, resizable: true },
  { title: '执行频率', key: 'cron', width: 180, resizable: true },
  { title: '执行环境', key: 'environment', width: 160, resizable: true },
  { title: '状态', key: 'is_active', width: 80, align: 'center', resizable: true },
  { title: '上次执行', key: 'last_run_at', width: 180, resizable: true },
  { title: '创建人', key: 'created_by', width: 120, resizable: true },
  { title: '操作', key: 'action', width: 220, fixed: 'right' },
])

const computedColumns = computed(() => {
  const hasEdit = userStore.hasPermission('api:schedule:edit')
  const hasDelete = userStore.hasPermission('api:schedule:delete')
  
  if (!hasEdit && !hasDelete) {
    return columns.value.filter(col => col.key !== 'action')
  }

  let actionWidth = 140
  if ((hasEdit && !hasDelete) || (!hasEdit && hasDelete)) {
    actionWidth = 90
  }

  return columns.value.map(col => {
    if (col.key === 'action') {
      return { ...col, width: actionWidth }
    }
    return col
  })
})

function handleResizeColumn(w: number, col: any) {
  col.width = w;
}

const scheduleType = ref('daily')
const scheduleTime = ref('22:00')
const scheduleDayOfWeek = ref('1')
const scheduleDayOfMonth = ref('1')

function updateCronFromUI() {
  if (scheduleType.value === 'custom') return
  
  const [hour, minute] = scheduleTime.value.split(':')
  const m = parseInt(minute, 10)
  const h = parseInt(hour, 10)
  
  if (scheduleType.value === 'daily') {
    editForm.value.cron_expression = `${m} ${h} * * *`
  } else if (scheduleType.value === 'weekly') {
    const cronDay = scheduleDayOfWeek.value === '7' ? '0' : scheduleDayOfWeek.value
    editForm.value.cron_expression = `${m} ${h} * * ${cronDay}`
  } else if (scheduleType.value === 'monthly') {
    editForm.value.cron_expression = `${m} ${h} ${scheduleDayOfMonth.value} * *`
  }
}

function parseCronToUI(cron: string) {
  if (!cron) {
    scheduleType.value = 'daily'
    scheduleTime.value = '22:00'
    return
  }
  const parts = cron.split(' ')
  if (parts.length >= 5) {
    const [minute, hour, dom, month, dow] = parts
    const timeStr = `${hour.padStart(2, '0')}:${minute.padStart(2, '0')}`
    
    if (dom === '*' && month === '*' && dow === '*' && !hour.includes('*') && !minute.includes('*') && !hour.includes('/') && !minute.includes('/')) {
      scheduleType.value = 'daily'
      scheduleTime.value = timeStr
      return
    }
    if (dom === '*' && month === '*' && dow !== '*' && !dow.includes('/') && !dow.includes(',') && !dow.includes('-') && !hour.includes('*') && !minute.includes('*')) {
      scheduleType.value = 'weekly'
      scheduleTime.value = timeStr
      scheduleDayOfWeek.value = dow === '0' ? '7' : dow
      return
    }
    if (dom !== '*' && month === '*' && dow === '*' && !dom.includes('/') && !dom.includes(',') && !dom.includes('-') && !hour.includes('*') && !minute.includes('*')) {
      scheduleType.value = 'monthly'
      scheduleTime.value = timeStr
      scheduleDayOfMonth.value = dom
      return
    }
  }
  scheduleType.value = 'custom'
}

watch([scheduleType, scheduleTime, scheduleDayOfWeek, scheduleDayOfMonth], () => {
  if (scheduleType.value !== 'custom') {
    updateCronFromUI()
  }
})

function getCronDescription(cron: string) {
  if (!cron) return '未知'
  const parts = cron.split(' ')
  if (parts.length < 5) return '无效表达式'
  const [minute, hour, dom, month, dow] = parts
  
  if (dom === '*' && month === '*' && dow === '*' && !hour.includes('*') && !minute.includes('*') && !hour.includes('/') && !minute.includes('/')) {
    return `每天 ${hour.padStart(2, '0')}:${minute.padStart(2, '0')}`
  }
  if (dom === '*' && month === '*' && dow !== '*' && !dow.includes('/') && !dow.includes(',') && !dow.includes('-') && !hour.includes('*') && !minute.includes('*')) {
    const dMap: Record<string, string> = { '1': '一', '2': '二', '3': '三', '4': '四', '5': '五', '6': '六', '7': '日', '0': '日' }
    return `每周${dMap[dow] || ''} ${hour.padStart(2, '0')}:${minute.padStart(2, '0')}`
  }
  if (dom !== '*' && month === '*' && dow === '*' && !dom.includes('/') && !dom.includes(',') && !dom.includes('-') && !hour.includes('*') && !minute.includes('*')) {
    return `每月 ${dom} 日 ${hour.padStart(2, '0')}:${minute.padStart(2, '0')}`
  }
  return '高级 (Cron)'
}

function formatDate(dateStr: string | null) {
  if (!dateStr) return '未执行'
  const d = dayjs(dateStr)
  if (!d.isValid()) return dateStr
  return d.format('YYYY-MM-DD HH:mm:ss')
}

function getTaskSpace(record: any): string {
  if (record.plan_space) return record.plan_space
  const p = plans.value.find((x: any) => x.id === record.plan_id)
  return p?.space || 'baseline'
}

function getSpaceTagColor(space: string | undefined): string {
  if (space === 'dev') return 'orange'
  if (space === 'test') return 'green'
  return 'blue'
}

function getSpaceTagLabel(space: string | undefined): string {
  if (space === 'dev') return '开发'
  if (space === 'test') return '测试'
  return '基线'
}

async function fetchTasks() {
  loading.value = true
  try {
    const data = await scheduleApi.list()
    tasks.value = (data as any) || []
  } catch (e: any) {
    message.error('加载定时任务失败')
  } finally {
    loading.value = false
  }
}

async function fetchPlans() {
  try {
    const data: any = await planApi.list({ limit: 500 })
    plans.value = data || []
  } catch { /* ignore */ }
}

function isGlobalEnv(env: any): boolean {
  return !!(env.is_global || env.name === '全局公共')
}

async function fetchEnvironments(space?: string) {
  try {
    const targetSpace = space || formSpace.value
    const params: any = { selectable: true }
    if (targetSpace) {
      params.space = targetSpace
      if (targetSpace === 'dev') params.owner = 'my'
    }
    const data: any = await environmentApi.list(params)
    const all = data || []
    // 排除「全局公共」环境：全局公共变量会在执行阶段自动作为底座合并，无需在此手动单选
    environments.value = all.filter((e: any) => !isGlobalEnv(e))
  } catch {
    environments.value = []
  }
}

onMounted(() => {
  fetchTasks()
  fetchPlans()
  fetchEnvironments()
})

function onFormSpaceChange() {
  editForm.value.plan_id = ''
  editForm.value.environment_id = undefined
  fetchEnvironments(formSpace.value)
}

function handleCreate() {
  isCreating.value = true
  editingId.value = null
  let defaultSpace: SpaceType = (spaceStore.currentSpace as SpaceType) || 'baseline'
  if (defaultSpace === 'baseline' && !canWriteBaseline.value) {
    defaultSpace = canWriteTest.value ? 'test' : 'dev'
  } else if (defaultSpace === 'test' && !canWriteTest.value) {
    defaultSpace = canWriteBaseline.value ? 'baseline' : 'dev'
  }
  formSpace.value = defaultSpace
  fetchEnvironments(defaultSpace)

  editForm.value = { 
    name: '', 
    plan_id: '', 
    environment_id: undefined,
    cron_expression: '0 22 * * *', 
    description: '' 
  }
  scheduleType.value = 'daily'
  scheduleTime.value = '22:00'
  modalVisible.value = true
}

function handleEdit(task: ScheduleTask) {
  isCreating.value = false
  editingId.value = task.id
  const p = plans.value.find(x => x.id === task.plan_id)
  const taskSpace = ((p?.space || task.plan_space || 'baseline') as SpaceType)
  formSpace.value = taskSpace
  fetchEnvironments(taskSpace)

  editForm.value = {
    name: task.name,
    plan_id: task.plan_id,
    environment_id: task.environment_id || undefined,
    cron_expression: task.cron_expression,
    description: task.description || '',
  }
  parseCronToUI(task.cron_expression)
  modalVisible.value = true
}

async function handleSave() {
  if (!editForm.value.name.trim()) { message.warning('请输入任务名称'); return }
  if (!editForm.value.plan_id) { message.warning('请选择测试计划'); return }
  if (!editForm.value.cron_expression.trim()) { message.warning('请输入 Cron 表达式'); return }

  saving.value = true
  try {
    if (isCreating.value) {
      await scheduleApi.create(editForm.value)
      message.success('定时任务创建成功')
    } else {
      await scheduleApi.update(editingId.value!, editForm.value)
      message.success('定时任务更新成功')
    }
    modalVisible.value = false
    fetchTasks()
  } catch (e: any) {
    message.error('保存失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    saving.value = false
  }
}

async function handleToggle(task: ScheduleTask) {
  try {
    const res: any = await scheduleApi.toggle(task.id)
    task.is_active = res.is_active
    message.success(res.message)
  } catch {
    message.error('操作失败')
  }
}

async function handleTrigger(task: ScheduleTask) {
  try {
    const res: any = await scheduleApi.trigger(task.id)
    message.success(`已触发执行, execution_id: ${res.execution_id}`)
  } catch {
    message.error('触发失败')
  }
}

async function handleDelete(task: ScheduleTask) {
  try {
    await scheduleApi.delete(task.id)
    message.success('删除成功')
    fetchTasks()
  } catch (e: any) {
    message.error('删除失败: ' + (e.response?.data?.detail || e.message))
  }
}
</script>

<template>
  <div class="api-schedules">
    <div class="page-header">
      <div class="header-title">
        <ClockCircleOutlined class="header-icon" />
        <div>
          <h2>定时任务</h2>
          <p class="header-desc">配置测试计划的定时执行，支持 Cron 表达式与手动触发</p>
        </div>
      </div>
      <a-button type="primary" @click="handleCreate" v-if="userStore.hasPermission('api:schedule:edit')"><PlusOutlined /> 新建任务</a-button>
    </div>

    <a-card class="schedule-card">
      <!-- 空间分类 Tab -->
      <div class="space-tabs-bar">
        <a-radio-group v-model:value="activeSpaceTab" button-style="solid" size="small">
          <a-radio-button value="all">全部空间 ({{ countBySpace.all }})</a-radio-button>
          <a-radio-button value="baseline">基线空间 ({{ countBySpace.baseline }})</a-radio-button>
          <a-radio-button value="test">测试空间 ({{ countBySpace.test }})</a-radio-button>
          <a-radio-button value="dev">开发空间 ({{ countBySpace.dev }})</a-radio-button>
        </a-radio-group>
      </div>

      <a-table :columns="computedColumns" :data-source="filteredTasks" :loading="loading" row-key="id"
        :pagination="{ pageSize: 10, showTotal: (total: number) => `共 ${total} 条` }"
        :scroll="{ x: 1300 }"
        @resizeColumn="handleResizeColumn">
        <template #headerCell="{ column }">
          <template v-if="column.key === 'index'">
            序号
          </template>
        </template>
        <template #bodyCell="{ column, record, index }">
          <template v-if="column.key === 'index'">
            {{ String(index + 1).padStart(3, '0') }}
          </template>
          <template v-if="column.key === 'id'">
            <a-typography-text code copyable style="font-size: 12px">{{ record.id.substring(0, 8) }}</a-typography-text>
          </template>

          <template v-if="column.key === 'space'">
            <a-tag :color="getSpaceTagColor(getTaskSpace(record))" style="border-radius: 4px; font-weight: 500; font-size: 12px; margin: 0">
              {{ getSpaceTagLabel(getTaskSpace(record)) }}
            </a-tag>
          </template>

          <template v-if="column.key === 'plan_name'">
            <span style="font-weight: 500; color: #ffffff">{{ record.plan_name || '-' }}</span>
          </template>

          <template v-if="column.key === 'cron'">
            <div style="display: flex; flex-direction: column; gap: 2px;">
              <span style="font-weight: 600; color: #ffffff">{{ getCronDescription(record.cron_expression) }}</span>
              <span style="font-family: monospace; font-size: 11px; color: #a6a6a6">{{ record.cron_expression }}</span>
            </div>
          </template>

          <template v-if="column.key === 'environment'">
            <div v-if="record.environment_name" style="display: flex; align-items: center; gap: 4px;">
              <a-tag color="blue" style="border-radius: 4px; font-weight: 500; margin: 0">
                {{ record.environment_name }}
              </a-tag>
            </div>
            <div v-else-if="getTaskPlan(record)?.environment_name" style="display: flex; align-items: center; gap: 4px;">
              <span style="color: #8c8c8c; font-size: 11px;">跟随计划:</span>
              <a-tag color="cyan" size="small" style="margin: 0; font-size: 11px;">
                {{ getTaskPlan(record)?.environment_name }}
              </a-tag>
            </div>
            <span v-else style="color: #8c8c8c; font-size: 12px;">跟随计划 (未指定)</span>
          </template>

          <template v-if="column.key === 'is_active'">
            <a-switch :checked="record.is_active" size="small" @change="handleToggle(record)" :disabled="!userStore.hasPermission('api:schedule:edit')" />
          </template>

          <template v-if="column.key === 'last_run_at'">
            <div v-if="record.last_run_at" style="display: flex; flex-direction: column; gap: 4px;">
              <span style="color: #ffffff; font-weight: 500; font-size: 14px;">{{ formatDate(record.last_run_at) }}</span>
              <div v-if="record.last_run_env_name" style="display: flex; align-items: center; gap: 6px;">
                <span style="font-size: 11px; color: #a6a6a6">运行于:</span>
                <span style="font-size: 11px; color: #fff; background: #6b7280; padding: 1px 6px; border-radius: 4px; font-weight: 500;">
                  {{ record.last_run_env_name }}
                </span>
              </div>
            </div>
            <span v-else style="color: #595959">从未执行</span>
          </template>

          <template v-if="column.key === 'created_by'">
            <span v-if="record.created_by" style="color: #ffffff">{{ record.created_by.username }}</span>
            <span v-else style="color: #595959">-</span>
          </template>

          <template v-if="column.key === 'action'">
            <a-space size="small">
              <a-tooltip title="立即手动触发一次执行" v-if="userStore.hasPermission('api:schedule:edit')">
                <a-button type="primary" size="small" ghost class="schedule-action-btn" @click="handleTrigger(record)">
                  <CaretRightOutlined /> 执行
                </a-button>
              </a-tooltip>
              <a-tooltip title="编辑任务" v-if="userStore.hasPermission('api:schedule:edit')">
                <a-button type="link" size="small" class="action-icon-btn" @click="handleEdit(record)">
                  <SettingOutlined />
                </a-button>
              </a-tooltip>
              <a-popconfirm :title="'确定删除任务「' + record.name + '」吗？'" @confirm="handleDelete(record)">
                <a-tooltip title="删除任务" v-if="userStore.hasPermission('api:schedule:delete')">
                  <a-button type="link" size="small" danger class="action-icon-btn">
                    <DeleteOutlined />
                  </a-button>
                </a-tooltip>
              </a-popconfirm>
            </a-space>
          </template>
        </template>
      </a-table>
    </a-card>

    <a-modal v-model:open="modalVisible" :title="isCreating ? '新建定时任务' : '编辑定时任务'"
      @ok="handleSave" :confirm-loading="saving" width="600px">
      <a-form layout="vertical">
        <a-form-item label="任务名称" required>
          <a-input v-model:value="editForm.name" placeholder="输入任务名称" />
        </a-form-item>

        <!-- 空间选择与权限隔离 -->
        <a-form-item label="所属空间" required>
          <a-radio-group v-model:value="formSpace" button-style="solid" @change="onFormSpaceChange" style="width: 100%;">
            <a-radio-button value="baseline" :disabled="!canWriteBaseline">
              <DatabaseOutlined /> 基线空间
            </a-radio-button>
            <a-radio-button value="test" :disabled="!canWriteTest">
              <ExperimentOutlined /> 测试空间
            </a-radio-button>
            <a-radio-button value="dev">
              <CodeOutlined /> 开发空间 (我的)
            </a-radio-button>
          </a-radio-group>
        </a-form-item>

        <!-- 按空间隔离筛选测试计划 -->
        <a-form-item label="选择测试计划" required>
          <a-select
            v-model:value="editForm.plan_id"
            placeholder="请选择对应空间下的测试计划"
            show-search
            :filter-option="(input: string, option: any) => (option?.label ?? '').toLowerCase().includes(input.toLowerCase())"
          >
            <a-select-option
              v-for="p in filteredPlansBySpace"
              :key="p.id"
              :value="p.id"
              :label="p.name"
            >
              <div style="display:flex; justify-content:space-between; align-items:center; width:100%">
                <span style="font-weight: 500">{{ p.name }}</span>
                <span style="color: #8c8c8c; font-size: 11px">
                  <span v-if="p.owner_name && formSpace === 'dev'" style="margin-right: 4px;">{{ p.owner_name }} ·</span>
                  <span>{{ p.item_count ?? (p.items?.length || 0) }} 个场景</span>
                </span>
              </div>
            </a-select-option>
          </a-select>
          <div v-if="filteredPlansBySpace.length === 0" style="margin-top: 4px; font-size: 12px; color: #faad14;">
            当前空间下暂无可用测试计划，请先在测试计划中创建或切换空间
          </div>
          <div v-else-if="selectedPlan" style="margin-top: 6px; font-size: 12px; color: #8c8c8c;">
            💡 计划默认执行环境:
            <span style="color: #38bdf8; font-weight: 500;">
              {{ selectedPlan.environment_name || '未配置 (跟随全局/任务指定)' }}
            </span>
          </div>
        </a-form-item>

        <!-- 按空间严格隔离运行环境，规避跨空间绑定错误 -->
        <a-form-item label="运行环境">
          <a-select
            v-model:value="editForm.environment_id"
            placeholder="选择该空间下的运行环境"
            allow-clear
            show-search
            :filter-option="(input: string, option: any) => (option?.label ?? '').toLowerCase().includes(input.toLowerCase())"
          >
            <a-select-option :value="undefined" label="跟随计划默认配置">
              <div style="display: flex; justify-content: space-between; align-items: center; color: #8c8c8c;">
                <span>跟随计划默认配置</span>
                <span v-if="selectedPlan?.environment_name" style="font-size: 11px; color: #38bdf8;">
                  默认: {{ selectedPlan.environment_name }}
                </span>
                <span v-else style="font-size: 11px; color: #a6a6a6;">未在计划指定环境</span>
              </div>
            </a-select-option>
            <a-select-option
              v-for="env in environments"
              :key="env.id"
              :value="env.id"
              :label="env.name"
            >
              <div style="display: flex; justify-content: space-between; align-items: center;">
                <span style="font-weight: 500">{{ env.name }}</span>
                <div style="display: flex; gap: 4px; align-items: center;">
                  <a-tag v-if="env.is_active" color="green" size="small" style="margin: 0">当前激活</a-tag>
                  <span v-if="env.variables?.length" style="font-size: 11px; color: #8c8c8c">
                    {{ env.variables.length }} 个变量
                  </span>
                </div>
              </div>
            </a-select-option>
          </a-select>

          <!-- 选中环境后的轻量化卡片，展示环境属性与变量数 -->
          <div v-if="selectedEnvironment" class="selected-env-badge">
            <div style="display: flex; align-items: center; gap: 6px;">
              <GlobalOutlined style="color: #38bdf8" />
              <span style="color: #ffffff; font-weight: 500">{{ selectedEnvironment.name }}</span>
              <a-tag size="small" :color="getSpaceTagColor(selectedEnvironment.space)" style="margin: 0">
                {{ getSpaceTagLabel(selectedEnvironment.space) }}
              </a-tag>
            </div>
            <div style="color: #8c8c8c; font-size: 11px;">
              <span v-if="selectedEnvironment.base_url" style="margin-right: 8px; font-family: monospace;">{{ selectedEnvironment.base_url }}</span>
              <span>{{ selectedEnvironment.variables?.length || 0 }} 个环境变量</span>
            </div>
          </div>
          <div v-else style="margin-top: 6px; font-size: 12px; color: #8c8c8c;">
            💡 全局公共环境已由引擎作为底座自动合并，此处仅选择当前空间下的特定业务环境或跟随计划。
          </div>
        </a-form-item>

        <a-form-item label="执行频率" required>
          <a-radio-group v-model:value="scheduleType" button-style="solid" style="margin-bottom: 12px">
            <a-radio-button value="daily">每天</a-radio-button>
            <a-radio-button value="weekly">每周</a-radio-button>
            <a-radio-button value="monthly">每月</a-radio-button>
            <a-radio-button value="custom">高级 (Cron)</a-radio-button>
          </a-radio-group>
          
          <div v-if="scheduleType === 'daily'" class="schedule-setter">
            执行时间：<a-time-picker v-model:value="scheduleTime" format="HH:mm" value-format="HH:mm" :allow-clear="false" style="width: 120px" />
          </div>
          
          <div v-if="scheduleType === 'weekly'" class="schedule-setter">
            执行时间：
            <a-select v-model:value="scheduleDayOfWeek" style="width: 120px; margin-right: 8px">
              <a-select-option value="1">星期一</a-select-option>
              <a-select-option value="2">星期二</a-select-option>
              <a-select-option value="3">星期三</a-select-option>
              <a-select-option value="4">星期四</a-select-option>
              <a-select-option value="5">星期五</a-select-option>
              <a-select-option value="6">星期六</a-select-option>
              <a-select-option value="7">星期日</a-select-option>
            </a-select>
            <a-time-picker v-model:value="scheduleTime" format="HH:mm" value-format="HH:mm" :allow-clear="false" style="width: 120px" />
          </div>
          
          <div v-if="scheduleType === 'monthly'" class="schedule-setter">
            执行时间：
            <a-select v-model:value="scheduleDayOfMonth" style="width: 120px; margin-right: 8px">
              <a-select-option v-for="i in 31" :key="i" :value="String(i)">{{ i }} 日</a-select-option>
            </a-select>
            <a-time-picker v-model:value="scheduleTime" format="HH:mm" value-format="HH:mm" :allow-clear="false" style="width: 120px" />
          </div>
          
          <div v-if="scheduleType === 'custom'">
            <a-input v-model:value="editForm.cron_expression" placeholder="例如: 0 22 * * *" style="font-family: monospace" />
            <div style="margin-top: 4px; font-size: 12px; color: #8c8c8c">
              标准 Cron 表达式 (分 时 日 月 周)
            </div>
          </div>
        </a-form-item>
        <a-form-item label="描述">
          <a-textarea v-model:value="editForm.description" :rows="2" placeholder="任务描述（可选）" />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.api-schedules {
  .page-header {
    display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 20px;
    .header-title {
      display: flex; align-items: center; gap: 12px;
      .header-icon { font-size: 28px; color: #eb2f96; background: rgba(235, 47, 150, 0.1); padding: 10px; border-radius: 10px; }
      h2 { margin: 0; font-size: 20px; font-weight: 600; }
      .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
    }
  }
  .schedule-card { border-radius: 8px; }

  .space-tabs-bar {
    margin-bottom: 14px;
    display: flex;
    align-items: center;
    justify-content: space-between;
  }

  .selected-env-badge {
    margin-top: 8px;
    padding: 6px 12px;
    background: rgba(56, 189, 248, 0.08);
    border: 1px solid rgba(56, 189, 248, 0.25);
    border-radius: 6px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 12px;
  }

  .schedule-setter {
    display: flex;
    align-items: center;
    background: #262626;
    padding: 12px;
    border-radius: 6px;
    border: 1px solid #434343;
  }

  .action-icon-btn {
    padding: 0 4px !important;
    font-size: 14px;
    height: 24px;
    line-height: 24px;
    color: rgba(255, 255, 255, 0.7);
    transition: all 0.2s;

    &:hover {
      color: #1677ff;
      transform: scale(1.15);
    }

    &.ant-btn-dangerous:hover {
      color: #ff4d4f;
    }
  }
}
</style>
