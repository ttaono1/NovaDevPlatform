<!--
接口测试 - 定时任务管理

功能：
- 绑定测试计划定时执行
- Cron 表达式或快速选择
- 启用/禁用/编辑/删除/手动触发
-->

<script setup lang="ts">
import { ref, onMounted, watch, computed } from 'vue'
import { message, Modal } from 'ant-design-vue'
import dayjs from 'dayjs'
import {
  ClockCircleOutlined,
  PlusOutlined,
  DeleteOutlined,
  CaretRightOutlined,
  SettingOutlined,
} from '@ant-design/icons-vue'
import { scheduleApi, planApi, environmentApi } from '@/api/apiTestApi'
import { useUserStore } from '@/stores/user'

interface ScheduleTask {
  id: string
  name: string
  description?: string
  plan_id: string
  plan_name?: string
  cron_expression: string
  is_active: boolean
  last_run_at: string | null
  last_run_env_name: string | null
  next_run_at: string | null
  environment_id?: string
  notification_config?: any
}

const loading = ref(false)
const tasks = ref<ScheduleTask[]>([])
const plans = ref<any[]>([])
const userStore = useUserStore()

const modalVisible = ref(false)
const isCreating = ref(true)
const editingId = ref<string | null>(null)
const editForm = ref({
  name: '',
  plan_id: '',
  environment_id: undefined as string | undefined,
  cron_expression: '',
  description: '',
})
const saving = ref(false)
const environments = ref<any[]>([])
const activeEnvironmentId = ref<string | undefined>(undefined)


const columns = ref([
  { title: '序号', key: 'index', width: 70, align: 'center', fixed: 'left', resizable: true },
  { title: '任务ID', dataIndex: 'id', key: 'id', width: 100, resizable: true, ellipsis: true },
  { title: '任务名称', dataIndex: 'name', key: 'name', width: 200, minWidth: 150, resizable: true },
  { title: '测试计划', dataIndex: 'plan_name', key: 'plan_name', width: 200, minWidth: 150, resizable: true },
  { title: '执行频率', key: 'cron', width: 180, resizable: true },
  { title: '环境', key: 'environment', width: 120, resizable: true },
  { title: '状态', key: 'is_active', width: 80, resizable: true },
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

  // 根据权限动态计算操作列宽度：全有约 140px，仅单权限约 90px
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
  // parseInt 去除前导0，例如 "09" -> "9"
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

async function fetchTasks() {
  loading.value = true
  try {
    const data = await scheduleApi.list()
    tasks.value = data as any
  } catch (e: any) {
    message.error('加载定时任务失败')
  } finally {
    loading.value = false
  }
}

async function fetchPlans() {
  try {
    const data = await planApi.list()
    plans.value = data as any
  } catch { /* ignore */ }
}

async function fetchEnvironments() {
  try {
    const data: any = await environmentApi.list()
    environments.value = data || []
    const activeEnv = environments.value.find(e => e.is_active)
    if (activeEnv) {
      activeEnvironmentId.value = activeEnv.id
    }
  } catch { /* ignore */ }
}

onMounted(() => {
  fetchTasks()
  fetchPlans()
  fetchEnvironments()
})

function handleCreate() {
  isCreating.value = true
  editingId.value = null
  editForm.value = { 
    name: '', 
    plan_id: '', 
    environment_id: activeEnvironmentId.value,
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

function handleDelete(task: ScheduleTask) {
  Modal.confirm({
    title: '删除定时任务',
    content: `确定删除「${task.name}」？`,
    okType: 'danger',
    async onOk() {
      try {
        await scheduleApi.delete(task.id)
        message.success('删除成功')
        fetchTasks()
      } catch {
        message.error('删除失败')
      }
    },
  })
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
      <a-table :columns="computedColumns" :data-source="tasks" :loading="loading" row-key="id"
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

          <template v-if="column.key === 'cron'">
            <div style="display: flex; flex-direction: column; gap: 2px;">
              <span style="font-weight: 600; color: #ffffff">{{ getCronDescription(record.cron_expression) }}</span>
              <span style="font-family: monospace; font-size: 11px; color: #a6a6a6">{{ record.cron_expression }}</span>
            </div>
          </template>

          <template v-if="column.key === 'environment'">
            <a-tag v-if="record.environment_name" color="blue" style="border-radius: 4px; font-weight: 500;">
              {{ record.environment_name }}
            </a-tag>
            <span v-else style="color: #595959">-</span>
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
              <a-popconfirm title="确定删除此任务吗？" @confirm="handleDelete(record.id)">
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
      @ok="handleSave" :confirm-loading="saving">
      <a-form layout="vertical">
        <a-form-item label="任务名称" required>
          <a-input v-model:value="editForm.name" placeholder="输入任务名称" />
        </a-form-item>
        <a-form-item label="选择测试计划" required>
          <a-select v-model:value="editForm.plan_id" placeholder="选择计划" show-search
            :filter-option="(input: string, option: any) => option.label.toLowerCase().includes(input.toLowerCase())">
            <a-select-option v-for="p in plans" :key="p.id" :value="p.id" :label="p.name">
              <div style="display:flex;justify-content:space-between;align-items:center;width:100%">
                <span>{{ p.name }}</span>
                <a-tag :color="p.space === 'test' ? 'green' : 'blue'" style="margin-left:8px">{{ p.space === 'test' ? '测试' : '基线' }}</a-tag>
              </div>
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="选择运行环境">
          <a-select v-model:value="editForm.environment_id" placeholder="跟随计划默认环境或选择特定环境" allow-clear show-search
            :filter-option="(input: string, option: any) => (option?.label ?? '').toLowerCase().includes(input.toLowerCase())">
            <a-select-option v-for="env in environments" :key="env.id" :value="env.id" :label="env.name">
              <div style="display: flex; justify-content: space-between">
                <span>{{ env.name }}</span>
                <a-tag v-if="env.is_active" color="green" size="small">当前激活</a-tag>
              </div>
            </a-select-option>
          </a-select>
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

  .schedule-setter {
    display: flex;
    align-items: center;
    background: #fbfbfb;
    padding: 12px;
    border-radius: 6px;
    border: 1px solid #f0f0f0;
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
