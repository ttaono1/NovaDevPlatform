<!--
接口测试 - 场景列表

功能：
- 场景 CRUD（对接真实后端 API）
- 跳转到场景编辑器
-->

<script setup lang="ts">
import { ref, onMounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import dayjs from 'dayjs'
import { message, Modal } from 'ant-design-vue'
import {
  ApartmentOutlined,
  PlusOutlined,
  EditOutlined,
  CopyOutlined,
  DeleteOutlined,
  PlayCircleOutlined,
  RobotOutlined,
} from '@ant-design/icons-vue'
import { scenarioApi, environmentApi } from '@/api/apiTestApi'
import { executionApi } from '@/api/index'
import EnvironmentSelector from '@/components/common/EnvironmentSelector.vue'
import AIScenarioGenerateModal from './AIScenarioGenerateModal.vue'

// ============ 环境变量 ============
const selectedEnvId = ref<string | undefined>(undefined)
const envVariables = ref<Record<string, string>>({})

function handleEnvChange(env: { id: string; name: string; variables: Record<string, string> } | null) {
  envVariables.value = env?.variables || {}
}

// 记住上次选的环境,切换页面再回来不用重新选(EnvironmentSelector 收到已有的
// modelValue 后会自动重新拉取一遍变量并 emit change,不需要在这里手动再拉一次)
const ENV_CACHE_KEY = 'scenario_list_env_cache'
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

const router = useRouter()
const loading = ref(false)

interface Scenario {
  id: string
  name: string
  description?: string
  data_source_type?: string
  is_perf_test?: boolean
  step_count?: number
  interface_count?: number
  estimated_case_count?: number
  environment_id?: string
  environment_name?: string
  space?: string
  created_at: string
  updated_at: string
  created_by?: { username: string }
  updated_by?: { username: string }
}

const scenarios = ref<Scenario[]>([])

// 场景自配执行环境可选列表
const environments = ref<any[]>([])
async function fetchEnvironments() {
  try {
    const data: any = await environmentApi.list()
    environments.value = data || []
  } catch { /* ignore */ }
}

const modalVisible = ref(false)
const isCreating = ref(true)
const editingId = ref<string | null>(null)
const editForm = ref({ name: '', description: '', environment_id: undefined as string | undefined, space: 'baseline' })
const saving = ref(false)

const columns = ref([
  { title: '序号', key: 'seq_id', width: 60, fixed: 'left' },
  { title: '场景名称', dataIndex: 'name', key: 'name', width: 200, resizable: true },
  { title: '空间', key: 'space', width: 90 },
  { title: '描述', dataIndex: 'description', key: 'description', width: 200, resizable: true, ellipsis: true },
  { title: '数据源', key: 'data_source', width: 80, resizable: true },
  { title: '接口/用例', key: 'coverage', width: 140, resizable: true },
  { title: '执行环境', key: 'environment', width: 140, resizable: true },
  { title: '创建人', key: 'created_by', width: 100, resizable: true },
  { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 170, resizable: true },
  { title: '更新人', key: 'updated_by', width: 100, resizable: true },
  { title: '更新时间', dataIndex: 'updated_at', key: 'updated_at', width: 170, resizable: true },
  { title: '操作', key: 'action', width: 260, fixed: 'right' },
])

async function fetchScenarios() {
  loading.value = true
  try {
    const data = await scenarioApi.list()
    const list = (data as any) || []
    // 按创建时间升序排序
    scenarios.value = list.sort((a: any, b: any) => dayjs(a.created_at).valueOf() - dayjs(b.created_at).valueOf())
  } catch {
    message.error('加载场景失败')
  } finally {
    loading.value = false
  }
}

onMounted(() => { fetchScenarios(); fetchEnvironments() })

function handleCreate() {
  isCreating.value = true
  editingId.value = null
  editForm.value = { name: '', description: '', environment_id: undefined, space: 'baseline' }
  modalVisible.value = true
}

const aiGenerateModalRef = ref<InstanceType<typeof AIScenarioGenerateModal> | null>(null)
function handleAIGenerate() {
  aiGenerateModalRef.value?.open()
}
function handleAIGenerated(scenarioId: string) {
  router.push(`/api-test/scenarios/${scenarioId}/edit`)
}

function handleEdit(scenario: Scenario) {
  isCreating.value = false
  editingId.value = scenario.id
  editForm.value = { name: scenario.name, description: scenario.description || '', environment_id: (scenario as any).environment_id || undefined, space: (scenario as any).space || 'baseline' }
  modalVisible.value = true
}

async function handleSave() {
  if (!editForm.value.name.trim()) { message.warning('请输入场景名称'); return }
  saving.value = true
  try {
    if (isCreating.value) {
      const res: any = await scenarioApi.create({ ...editForm.value, environment_id: editForm.value.environment_id || null })
      message.success('场景创建成功')
      modalVisible.value = false
      router.push(`/api-test/scenarios/${res.id}/edit`)
    } else {
      await scenarioApi.update(editingId.value!, { ...editForm.value, environment_id: editForm.value.environment_id || null })
      message.success('场景更新成功')
      modalVisible.value = false
      fetchScenarios()
    }
  } catch (e: any) {
    message.error('保存失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    saving.value = false
  }
}

function handleOpenEditor(scenario: Scenario) {
  router.push(`/api-test/scenarios/${scenario.id}/edit`)
}

async function handleCopy(scenario: Scenario) {
  try {
    await scenarioApi.copy(scenario.id)
    message.success('场景已复制')
    fetchScenarios()
  } catch (e: any) {
    message.error('复制失败: ' + (e.response?.data?.detail || e.message))
  }
}

async function handleRun(scenario: Scenario) {
  try {
    // 场景自配环境 > 顶部选择的环境 > 后端激活环境兜底
    const envId = scenario.environment_id || selectedEnvId.value
    const vars = scenario.environment_id ? {} : (envVariables.value || {})
    const res: any = await executionApi.start(scenario.id, undefined, envId, vars)
    message.success(`已发起执行, execution_id: ${res.execution_id}`)
  } catch (e: any) {
    message.error('执行失败: ' + (e.response?.data?.detail || e.message))
  }
}

function handleDelete(scenario: Scenario) {
  Modal.confirm({
    title: '删除场景',
    content: `确定删除「${scenario.name}」？`,
    okType: 'danger',
    async onOk() {
      try {
        await scenarioApi.delete(scenario.id)
        message.success('删除成功')
        fetchScenarios()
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
  <div class="scenario-list">
    <div class="page-header">
      <div class="header-title">
        <ApartmentOutlined class="header-icon" />
        <div>
          <h2>测试场景</h2>
          <p class="header-desc">管理接口测试场景，支持数据驱动与多步骤编排</p>
        </div>
      </div>
      <a-space>
        <EnvironmentSelector
          v-model="selectedEnvId"
          size="middle"
          width="200px"
          @change="handleEnvChange"
        />
        <a-button @click="handleAIGenerate"><RobotOutlined /> AI 快速新建</a-button>
        <a-button type="primary" @click="handleCreate"><PlusOutlined /> 新建场景</a-button>
      </a-space>
    </div>

    <a-card class="scenario-card">
      <a-table :columns="columns" :data-source="scenarios" :loading="loading" row-key="id"
        :scroll="{ x: 1300 }"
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

          <template v-if="column.key === 'data_source'">
            <a-tag v-if="record.data_source_type === 'csv'" color="blue">CSV</a-tag>
            <a-tag v-else-if="record.data_source_type === 'inline'" color="green">内联</a-tag>
            <a-tag v-else color="default">无</a-tag>
          </template>

          <template v-if="column.key === 'coverage'">
            <div style="font-size: 12px; color: #8c8c8c">{{ record.interface_count ?? 0 }} 个接口</div>
            <a-tag v-if="record.is_perf_test" color="orange">压测模式</a-tag>
            <div v-else style="font-size: 12px; color: #8c8c8c">{{ record.estimated_case_count ?? 0 }} 个用例</div>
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
              <a-button type="primary" size="small" ghost @click="handleRun(record)">
                <PlayCircleOutlined /> 执行
              </a-button>
              <a-button type="link" size="small" @click="handleOpenEditor(record)">
                <EditOutlined /> 编辑步骤
              </a-button>
              <a-button type="link" size="small" @click="handleCopy(record)">
                <CopyOutlined /> 复制
              </a-button>
              <a-button type="link" size="small" @click="handleEdit(record)">
                编辑
              </a-button>
              <a-button type="link" size="small" danger @click="handleDelete(record)">
                <DeleteOutlined />
              </a-button>
            </a-space>
          </template>
        </template>
      </a-table>
    </a-card>

    <a-modal v-model:open="modalVisible" :title="isCreating ? '新建场景' : '编辑场景'"
      @ok="handleSave" :confirm-loading="saving">
      <a-form layout="vertical">
        <a-form-item label="场景名称" required>
          <a-input v-model:value="editForm.name" placeholder="输入场景名称" />
        </a-form-item>
        <a-form-item label="描述">
          <a-textarea v-model:value="editForm.description" :rows="3" placeholder="场景描述（可选）" />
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

    <AIScenarioGenerateModal ref="aiGenerateModalRef" @created="handleAIGenerated" />
  </div>
</template>

<style lang="less" scoped>
.scenario-list {
  .page-header {
    display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 20px;
    .header-title {
      display: flex; align-items: center; gap: 12px;
      .header-icon { font-size: 28px; color: #13c2c2; background: rgba(19, 194, 194, 0.1); padding: 10px; border-radius: 10px; }
      h2 { margin: 0; font-size: 20px; font-weight: 600; }
      .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
    }
  }
  .scenario-card { border-radius: 8px; }
  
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
