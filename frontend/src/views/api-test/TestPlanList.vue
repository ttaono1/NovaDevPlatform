<!--
接口测试 - 测试计划管理

功能：
- 计划列表 CRUD
- 场景 + 单接口自由组合
- 执行计划
-->

<script setup lang="ts">
import { ref, onMounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import dayjs from 'dayjs'
import { message, Modal } from 'ant-design-vue'
import {
  OrderedListOutlined,
  PlusOutlined,
  EditOutlined,
  DeleteOutlined,
  PlayCircleOutlined,
} from '@ant-design/icons-vue'
import { planApi, environmentApi } from '@/api/apiTestApi'
import EnvironmentSelector from '@/components/common/EnvironmentSelector.vue'

const router = useRouter()

// ============ 环境变量 ============
const selectedEnvId = ref<string | undefined>(undefined)
const envVariables = ref<Record<string, string>>({})

function handleEnvChange(env: { id: string; name: string; variables: Record<string, string> } | null) {
  envVariables.value = env?.variables || {}
}

// 记住上次选的环境,切换页面再回来不用重新选(EnvironmentSelector 收到已有的
// modelValue 后会自动重新拉取一遍变量并 emit change,不需要在这里手动再拉一次)
const ENV_CACHE_KEY = 'test_plan_list_env_cache'
try {
  const cachedEnvId = localStorage.getItem(ENV_CACHE_KEY)
  if (cachedEnvId) selectedEnvId.value = cachedEnvId
} catch (e) {
  console.error('加载环境变量缓存失败', e)
}
watch(selectedEnvId, (val) => {
  if (val) localStorage.setItem(ENV_CACHE_KEY, val)
  else localStorage.removeItem(ENV_CACHE_KEY)
})

// 计划自配执行环境可选列表
const environments = ref<any[]>([])
async function fetchEnvironments() {
  try {
    const data: any = await environmentApi.list()
    environments.value = data || []
  } catch { /* ignore */ }
}

interface Plan {
  id: string
  name: string
  description?: string
  status?: string
  created_at: string
  updated_at: string
  created_by?: { username: string }
  updated_by?: { username: string }
  environment_id?: string
  environment_name?: string
  space?: string
}

const loading = ref(false)
const plans = ref<Plan[]>([])

const modalVisible = ref(false)
const isCreating = ref(true)
const editingId = ref<string | null>(null)
const editForm = ref({ name: '', description: '', enable_self_healing: false, environment_id: undefined as string | undefined, space: 'baseline' })
const saving = ref(false)

const columns = ref([
  { title: '序号', key: 'seq_id', width: 60, fixed: 'left' },
  { title: '计划名称', dataIndex: 'name', key: 'name', width: 200, resizable: true },
  { title: '空间', key: 'space', width: 90 },
  { title: '描述', dataIndex: 'description', key: 'description', width: 200, resizable: true, ellipsis: true },
  { title: '执行环境', key: 'environment', width: 140, resizable: true },
  { title: '创建人', key: 'created_by', width: 100, resizable: true },
  { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 170, resizable: true },
  { title: '更新人', key: 'updated_by', width: 100, resizable: true },
  { title: '更新时间', dataIndex: 'updated_at', key: 'updated_at', width: 170, resizable: true },
  { title: '操作', key: 'action', width: 220, fixed: 'right' },
])

async function fetchPlans() {
  loading.value = true
  try {
    const data = await planApi.list()
    const list = (data as any) || []
    // 按创建时间升序排序
    plans.value = list.sort((a: any, b: any) => dayjs(a.created_at).valueOf() - dayjs(b.created_at).valueOf())
  } catch {
    message.error('加载测试计划失败')
  } finally {
    loading.value = false
  }
}

onMounted(() => { fetchPlans(); fetchEnvironments() })

function handleCreate() {
  isCreating.value = true
  editingId.value = null
  editForm.value = { name: '', description: '', enable_self_healing: false, environment_id: undefined, space: 'baseline' }
  modalVisible.value = true
}

function handleEdit(plan: Plan) {
  isCreating.value = false
  editingId.value = plan.id
  editForm.value = { name: plan.name, description: plan.description || '', enable_self_healing: (plan as any).enable_self_healing || false, environment_id: (plan as any).environment_id || undefined, space: (plan as any).space || 'baseline' }
  modalVisible.value = true
}

async function handleSave() {
  if (!editForm.value.name.trim()) { message.warning('请输入计划名称'); return }
  saving.value = true
  try {
    const payload = { ...editForm.value, plan_type: 'api', environment_id: editForm.value.environment_id || null }
    if (isCreating.value) {
      await planApi.create(payload)
      message.success('计划创建成功')
    } else {
      await planApi.update(editingId.value!, payload)
      message.success('计划更新成功')
    }
    modalVisible.value = false
    fetchPlans()
  } catch (e: any) {
    message.error('保存失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    saving.value = false
  }
}

async function handleExecute(plan: Plan) {
  try {
    const envId = (plan as any).environment_id || selectedEnvId.value
    const vars = (plan as any).environment_id ? {} : (envVariables.value || {})
    const res: any = await planApi.execute(plan.id, envId, vars)
    message.success(`已发起执行, execution_id: ${res.execution_id}`)
  } catch (e: any) {
    message.error('执行失败: ' + (e.response?.data?.detail || e.message))
  }
}

function handleDelete(plan: Plan) {
  Modal.confirm({
    title: '删除测试计划',
    content: `确定删除「${plan.name}」？`,
    okType: 'danger',
    async onOk() {
      try {
        await planApi.delete(plan.id)
        message.success('删除成功')
        fetchPlans()
      } catch {
        message.error('删除失败')
      }
    },
  })
}

function handleResizeColumn(w: number, col: any) {
  col.width = w
}

const onResizeStart = (e: MouseEvent, column: any) => {
  const startX = e.pageX
  const startWidth = column.width || 100
  
  const onMouseMove = (moveEvent: MouseEvent) => {
    const deltaX = moveEvent.pageX - startX
    column.width = Math.max(startWidth + deltaX, 50)
  }
  
  const onMouseUp = () => {
    document.removeEventListener('mousemove', onMouseMove)
    document.removeEventListener('mouseup', onMouseUp)
    document.body.style.cursor = ''
  }
  
  document.addEventListener('mousemove', onMouseMove)
  document.addEventListener('mouseup', onMouseUp)
  document.body.style.cursor = 'col-resize'
}
</script>

<template>
  <div class="test-plan-list">
    <div class="page-header">
      <div class="header-title">
        <OrderedListOutlined class="header-icon" />
        <div>
          <h2>测试计划</h2>
          <p class="header-desc">编排场景与单接口的执行计划，支持串行执行与数据驱动</p>
        </div>
      </div>
      <a-space>
        <EnvironmentSelector
          v-model="selectedEnvId"
          size="middle"
          width="200px"
          @change="handleEnvChange"
        />
        <a-button type="primary" @click="handleCreate"><PlusOutlined /> 新建计划</a-button>
      </a-space>
    </div>

    <a-card class="plan-card">
      <a-table :columns="columns" :data-source="plans" :loading="loading" row-key="id"
        :scroll="{ x: 1200 }"
        @resizeColumn="handleResizeColumn"
        :pagination="{ pageSize: 10, showTotal: (total: number) => `共 ${total} 条` }">
        <template #headerCell="{ column }">
          <template v-if="column.resizable">
            <div class="header-cell-resizable">
              <span class="header-cell-text">{{ column.title }}</span>
              <div class="resize-handle" @mousedown.stop="e => onResizeStart(e, column)"></div>
            </div>
          </template>
        </template>
        <template #bodyCell="{ column, record, index }">
          <template v-if="column.key === 'seq_id'">
            {{ index + 1 }}
          </template>
          <template v-if="column.key === 'name'">
            <a-button type="link" @click="router.push(`/api-test/plans/${record.id}`)">
              {{ record.name }}
            </a-button>
          </template>

          <template v-if="column.key === 'created_by'">
            {{ record.created_by?.username || '-' }}
          </template>
          <template v-if="column.key === 'created_at'">
            {{ record.created_at ? dayjs(record.created_at).format('YYYY-MM-DD HH:mm:ss') : '-' }}
          </template>
          <template v-if="column.key === 'updated_by'">
            {{ record.updated_by?.username || '-' }}
          </template>
          <template v-if="column.key === 'updated_at'">
            {{ record.updated_at ? dayjs(record.updated_at).format('YYYY-MM-DD HH:mm:ss') : '-' }}
          </template>

          <template v-if="column.key === 'space'">
            <a-tag :color="record.space === 'test' ? 'green' : 'blue'">{{ record.space === 'test' ? '测试' : '基线' }}</a-tag>
          </template>

          <template v-if="column.key === 'environment'">
            <a-tag v-if="record.environment_name" color="green">{{ record.environment_name }}</a-tag>
            <span v-else style="color: #8c8c8c">跟随顶部</span>
          </template>

          <template v-if="column.key === 'action'">
            <a-space>
              <a-button type="primary" size="small" ghost @click="handleExecute(record)">
                <PlayCircleOutlined /> 执行
              </a-button>
              <a-button size="small" @click="router.push(`/api-test/plans/${record.id}`)">
                <OrderedListOutlined /> 编排
              </a-button>
              <a-button type="link" size="small" @click="handleEdit(record)">
                <EditOutlined /> 编辑
              </a-button>
              <a-button type="link" size="small" danger @click="handleDelete(record)">
                <DeleteOutlined /> 删除
              </a-button>
            </a-space>
          </template>
        </template>
      </a-table>
    </a-card>

    <a-modal v-model:open="modalVisible" :title="isCreating ? '新建测试计划' : '编辑测试计划'"
      @ok="handleSave" :confirm-loading="saving">
      <a-form layout="vertical">
        <a-form-item label="计划名称" required>
          <a-input v-model:value="editForm.name" placeholder="输入计划名称" />
        </a-form-item>
        <a-form-item label="描述">
          <a-textarea v-model:value="editForm.description" :rows="3" placeholder="计划描述（可选）" />
        </a-form-item>
        <a-form-item label="开启执行自愈">
          <a-switch v-model:checked="editForm.enable_self_healing" />
          <span style="margin-left: 10px; color: #8c8c8c">开启后，计划内场景执行失败时会级联触发该场景的自愈诊断（需该场景本身也开启了自愈）。</span>
        </a-form-item>
        <a-form-item label="空间">
          <a-select v-model:value="editForm.space">
            <a-select-option value="baseline">基线空间</a-select-option>
            <a-select-option value="test">测试空间</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="执行环境">
          <a-select v-model:value="editForm.environment_id" placeholder="不配置则跟随顶部选择的环境" allow-clear show-search
            :filter-option="(input: string, option: any) => (option?.label ?? '').toLowerCase().includes(input.toLowerCase())">
            <a-select-option v-for="env in environments" :key="env.id" :value="env.id" :label="env.name">
              <div style="display: flex; justify-content: space-between">
                <span>{{ env.name }}</span>
                <a-tag v-if="env.is_active" color="green" size="small">当前激活</a-tag>
              </div>
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.test-plan-list {
  .page-header {
    display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 20px;
    .header-title {
      display: flex; align-items: center; gap: 12px;
      .header-icon { font-size: 28px; color: #722ed1; background: rgba(114, 46, 209, 0.1); padding: 10px; border-radius: 10px; }
      h2 { margin: 0; font-size: 20px; font-weight: 600; }
      .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
    }
  }
  .plan-card { border-radius: 8px; }
  
  .header-cell-resizable {
    position: relative;
    display: flex;
    align-items: center;

    .resize-handle {
      position: absolute;
      right: -8px;
      top: 0;
      bottom: 0;
      width: 16px;
      cursor: col-resize;
      z-index: 10;
      
      &:hover, &:active {
        border-right: 2px solid #1890ff;
      }
    }
  }
}
</style>
