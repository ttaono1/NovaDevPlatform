<!--
接口测试 - 场景列表

功能：
- 三空间隔离（基线空间 / 开发空间 / 测试空间）
- 空间切换器 SpaceSwitcher 集成
- 开发空间「我的场景」与「他人场景」分组展示
- 跨空间流转：
  - baseline -> test 拷贝
  - test -> baseline 合入（带前置资产合入校验与环境重置提示）
  - dev -> dev 同人/跨人复制（跨人自动克隆资产到默认文件夹）
-->

<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import dayjs from 'dayjs'
import { message, Modal } from 'ant-design-vue'
import {
  ApartmentOutlined,
  PlusOutlined,
  DeleteOutlined,
  PlayCircleOutlined,
  RobotOutlined,
  SendOutlined,
  FolderOutlined,
  DownOutlined,
  UpOutlined,
  SettingOutlined,
  CopyOutlined,
  ImportOutlined,
  EyeOutlined,
} from '@ant-design/icons-vue'
import { scenarioApi, environmentApi } from '@/modules/api-testing/api/apiTestApi'
import { executionApi } from '@/api/index'
import EnvironmentSelector from '@/components/common/EnvironmentSelector.vue'
import EnvTokenControl, { type EnvTokenInfo } from '@/components/common/EnvTokenControl.vue'
import AIScenarioGenerateModal from './AIScenarioGenerateModal.vue'
import { useUserStore } from '@/stores/user'
import { useSpaceStore, type SpaceType } from '@/stores/space'

const userStore = useUserStore()
const currentUserId = computed(() => userStore.userInfo?.id)
const isAdmin = computed(() => userStore.role === 'admin' || !!userStore.userInfo?.is_superuser)
const isTest = computed(() => userStore.role === 'test')
const canWriteBaseline = computed(() => isAdmin.value || isTest.value || !!userStore.hasPermission('api:asset:baseline:edit'))
const canWriteTest = computed(() => isAdmin.value || isTest.value || !!userStore.hasPermission('api:asset:test:edit'))

const spaceStore = useSpaceStore()
const currentSpace = computed<SpaceType>({
  get: () => spaceStore.currentSpace,
  set: (v: SpaceType) => spaceStore.setSpace(v),
})

// ============ 环境变量 ============
const selectedEnvId = ref<string | undefined>(undefined)
const selectedEnvInfo = ref<EnvTokenInfo | null>(null)
const refreshTokenBeforeRun = ref(false)
const tempToken = ref('')

function handleEnvChange(env: EnvTokenInfo | null) {
  selectedEnvInfo.value = env
}

const ENV_CACHE_PREFIX = 'scenario_list_env_cache'
function loadCachedEnvForSpace(space: string) {
  try {
    const cachedEnvId = localStorage.getItem(`${ENV_CACHE_PREFIX}_${space}`)
    selectedEnvId.value = cachedEnvId || undefined
  } catch (e) {
    console.error('加载环境变量缓存失败', e)
  }
}
loadCachedEnvForSpace(currentSpace.value)
watch(selectedEnvId, (val) => {
  const key = `${ENV_CACHE_PREFIX}_${currentSpace.value}`
  if (val) localStorage.setItem(key, val)
  else localStorage.removeItem(key)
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
  space?: SpaceType
  owner_id?: string | null
  owner_name?: string | null
  can_edit?: boolean
  source_scenario_id?: string | null
  created_at: string
  updated_at: string
  created_by?: { username: string }
  updated_by?: { username: string }
}

const scenarios = ref<Scenario[]>([])

// 开发空间分组（严格按 owner_id === currentUserId 区分我的/他人，can_edit 仅控制写按钮）
const myScenarios = computed(() => {
  if (currentSpace.value !== 'dev') return scenarios.value
  return scenarios.value.filter(s => s.owner_id === currentUserId.value)
})

const othersScenariosByOwner = computed(() => {
  if (currentSpace.value !== 'dev') return []
  const others = scenarios.value.filter(s => s.owner_id !== currentUserId.value)
  const map = new Map<string, { owner_id: string; owner_name: string; scenarios: Scenario[] }>()
  for (const s of others) {
    const oId = s.owner_id || 'unknown'
    const oName = s.owner_name || '其他用户'
    if (!map.has(oId)) {
      map.set(oId, { owner_id: oId, owner_name: oName, scenarios: [] })
    }
    map.get(oId)!.scenarios.push(s)
  }
  return Array.from(map.values())
})

// 他人场景折叠展开状态 (localStorage 持久化)
const expandedOwners = ref<string[]>(
  JSON.parse(localStorage.getItem('agy_scenario_expanded_owners') || '[]')
)
watch(expandedOwners, (val) => {
  localStorage.setItem('agy_scenario_expanded_owners', JSON.stringify(val))
}, { deep: true })

// 开发空间子视图切换: 全部 / 我的场景 / 他人场景 (默认进入「我的场景」，不记忆持久化)
const devSubView = ref<'all' | 'mine' | 'others'>('mine')

const othersTotalCount = computed(() => {
  return othersScenariosByOwner.value.reduce((acc, cur) => acc + cur.scenarios.length, 0)
})

function expandAllOwners() {
  expandedOwners.value = othersScenariosByOwner.value.map(g => g.owner_id)
}

function collapseAllOwners() {
  expandedOwners.value = []
}

// 场景自配执行环境可选列表
const environments = ref<any[]>([])
async function fetchEnvironments(space?: string) {
  try {
    const targetSpace = space || currentSpace.value
    const data: any = await environmentApi.list({ space: targetSpace, selectable: true })
    environments.value = data || []
  } catch { /* ignore */ }
}

const modalVisible = ref(false)
const isCreating = ref(true)
const editingId = ref<string | null>(null)
const editForm = ref({
  name: '',
  description: '',
  environment_id: undefined as string | undefined,
  space: 'baseline' as SpaceType,
})
const saving = ref(false)

const columns = ref([
  { title: '序号', key: 'seq_id', width: 60, fixed: 'left' },
  { title: '场景名称', dataIndex: 'name', key: 'name', width: 200, resizable: true },
  { title: '归属人', key: 'owner_name', width: 100, resizable: true },
  { title: '描述', dataIndex: 'description', key: 'description', width: 200, resizable: true, ellipsis: true },
  { title: '数据源', key: 'data_source', width: 80, resizable: true },
  { title: '接口/用例', key: 'coverage', width: 140, resizable: true },
  { title: '执行环境', key: 'environment', width: 140, resizable: true },
  { title: '创建人', key: 'created_by', width: 100, resizable: true },
  { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 170, resizable: true },
  { title: '更新时间', dataIndex: 'updated_at', key: 'updated_at', width: 170, resizable: true },
  { title: '操作', key: 'action', width: 200, fixed: 'right' },
])

const computedColumns = computed(() => {
  let actionWidth = 230
  if (currentSpace.value === 'baseline') {
    actionWidth = canWriteTest.value ? 230 : 190
  } else if (currentSpace.value === 'test') {
    actionWidth = (isTest.value || canWriteBaseline.value) ? 230 : 190
  } else if (currentSpace.value === 'dev') {
    actionWidth = devSubView.value === 'others' ? 140 : 230
  }
  return columns.value.map(col => {
    if (col.key === 'action') {
      return { ...col, width: actionWidth }
    }
    return col
  })
})

async function fetchScenarios() {
  loading.value = true
  try {
    const data = await scenarioApi.list({ space: currentSpace.value, limit: 200 })
    const list = (data as any) || []
    scenarios.value = list.sort((a: any, b: any) => dayjs(a.created_at).valueOf() - dayjs(b.created_at).valueOf())
  } catch {
    message.error('加载场景失败')
  } finally {
    loading.value = false
  }
}

watch(currentSpace, (newSpace) => {
  if (newSpace === 'dev') {
    devSubView.value = 'mine'
  }
  loadCachedEnvForSpace(newSpace)
  fetchScenarios()
  fetchEnvironments(newSpace)
})

onMounted(() => {
  fetchScenarios()
  fetchEnvironments()
})

function handleCreate() {
  isCreating.value = true
  editingId.value = null
  let defaultSpace: SpaceType = currentSpace.value
  if (defaultSpace === 'baseline' && !canWriteBaseline.value) defaultSpace = 'dev'
  if (defaultSpace === 'test' && !canWriteTest.value) defaultSpace = 'dev'
  editForm.value = {
    name: '',
    description: '',
    environment_id: undefined,
    space: defaultSpace,
  }
  fetchEnvironments(defaultSpace)
  modalVisible.value = true
}

function handleFormSpaceChange(space: SpaceType) {
  editForm.value.environment_id = undefined
  fetchEnvironments(space)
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
  editForm.value = {
    name: scenario.name,
    description: scenario.description || '',
    environment_id: scenario.environment_id || undefined,
    space: (scenario.space as SpaceType) || currentSpace.value,
  }
  fetchEnvironments(scenario.space)
  modalVisible.value = true
}

async function handleSave() {
  if (!editForm.value.name.trim()) { message.warning('请输入场景名称'); return }
  saving.value = true
  try {
    if (isCreating.value) {
      const res: any = await scenarioApi.create({
        ...editForm.value,
        environment_id: editForm.value.environment_id || null,
      })
      message.success('场景创建成功')
      modalVisible.value = false
      router.push(`/api-test/scenarios/${res.id}/edit`)
    } else {
      await scenarioApi.update(editingId.value!, {
        name: editForm.value.name,
        description: editForm.value.description,
        environment_id: editForm.value.environment_id || null,
      })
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

// 同空间复制
async function handleCopy(scenario: Scenario) {
  try {
    await scenarioApi.copy(scenario.id, { target_space: scenario.space })
    message.success('场景已复制')
    fetchScenarios()
  } catch (e: any) {
    message.error('复制失败: ' + (e.response?.data?.detail || e.message))
  }
}

// 拷贝至测试空间 (基线 -> 测试)
function handleCopyToTest(scenario: Scenario) {
  Modal.confirm({
    title: `确认拷贝「${scenario.name}」至测试空间？`,
    content: '将自动克隆基线接口资产到测试空间（若已有对应测试资产则直接复用），并重置执行环境为未绑定，便于在测试空间重新配置。',
    okText: '确认拷贝',
    onOk: async () => {
      try {
        await scenarioApi.copy(scenario.id, { target_space: 'test' })
        message.success('已拷贝至测试空间')
        currentSpace.value = 'test'
      } catch (e: any) {
        message.error('拷贝失败: ' + (e.response?.data?.detail || e.message))
      }
    },
  })
}

// 复制到我的开发空间 (他人 dev -> 我的 dev 跨人复制)
function handleCopyToMyDev(scenario: Scenario) {
  Modal.confirm({
    title: `确认复制「${scenario.name}」到我的开发空间？`,
    content: '将自动把该场景引用的他人接口资产克隆到您的个人默认文件夹下，并清空执行环境绑定，生成您的专属场景副本。',
    okText: '确认复制',
    onOk: async () => {
      try {
        await scenarioApi.copy(scenario.id, { target_space: 'dev' })
        message.success('已复制到我的开发空间')
        fetchScenarios()
      } catch (e: any) {
        message.error('复制失败: ' + (e.response?.data?.detail || e.message))
      }
    },
  })
}

// 合入基线空间 (测试 -> 基线)
function handleMergeToBaseline(scenario: Scenario) {
  Modal.confirm({
    title: `确认将场景「${scenario.name}」合入基线空间？`,
    content: '合入前将自动检查所引用的接口资产是否已合入基线。合入后，基线场景的执行环境变量可能与测试环境不同，请在基线中确认环境配置。',
    okText: '确认合入',
    onOk: async () => {
      try {
        const res: any = await scenarioApi.mergeToBaseline(scenario.id)
        message.success(`合入成功！基线场景 ID: ${res.target_scenario_id || res.id || ''}`)
        fetchScenarios()
      } catch (e: any) {
        message.error('合入失败: ' + (e.response?.data?.detail || e.message))
      }
    },
  })
}

async function handleRun(scenario: Scenario) {
  try {
    const isOtherDev = scenario.space === 'dev' && !!scenario.owner_id && scenario.owner_id !== currentUserId.value
    const envId = scenario.environment_id || (isOtherDev ? undefined : selectedEnvId.value)
    const trimmedTok = tempToken.value.trim()
    const matchSelectedEnv = !isOtherDev && (!scenario.environment_id || scenario.environment_id === selectedEnvId.value)
    const vars = (matchSelectedEnv && trimmedTok) ? { token: trimmedTok, auth_token: trimmedTok } : {}
    const res: any = await executionApi.start(scenario.id, undefined, envId, vars, refreshTokenBeforeRun.value)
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
      } catch (e: any) {
        message.error('删除失败: ' + (e.response?.data?.detail || e.message))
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
          :space="currentSpace"
          size="middle"
          width="200px"
          @change="handleEnvChange"
        />
        <EnvTokenControl
          :env-info="selectedEnvInfo"
          v-model:refresh-token="refreshTokenBeforeRun"
          v-model:temp-token="tempToken"
        />
        <a-button
          v-if="currentSpace === 'dev' || (currentSpace === 'test' && canWriteTest) || (currentSpace === 'baseline' && canWriteBaseline)"
          @click="handleAIGenerate"
        >
          <RobotOutlined /> AI 快速新建
        </a-button>
        <a-button
          v-if="currentSpace === 'dev' || (currentSpace === 'test' && canWriteTest) || (currentSpace === 'baseline' && canWriteBaseline)"
          type="primary"
          @click="handleCreate"
        >
          <PlusOutlined /> 新建场景
        </a-button>
      </a-space>
    </div>

    <!-- 非 dev 空间：直接展示表格 -->
    <a-card v-if="currentSpace !== 'dev'" class="scenario-card">
      <a-table
        :columns="computedColumns"
        :data-source="scenarios"
        :loading="loading"
        row-key="id"
        :scroll="{ x: 1300 }"
        @resizeColumn="handleResizeColumn"
        :pagination="{ pageSize: 10, showSizeChanger: true, pageSizeOptions: ['10', '20', '50'], showTotal: (total: number) => `共 ${total} 条` }"
      >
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
          <template v-if="column.key === 'owner_name'">
            <span>{{ record.owner_name || '-' }}</span>
          </template>
          <template v-if="column.key === 'created_by'">
            {{ record.created_by?.username || '-' }}
          </template>
          <template v-if="column.key === 'created_at'">
            {{ record.created_at ? dayjs(record.created_at).format('YYYY-MM-DD HH:mm:ss') : '-' }}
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

          <template v-if="column.key === 'environment'">
            <a-tag v-if="record.environment_name" color="green">{{ record.environment_name }}</a-tag>
            <span v-else style="color: #8c8c8c">跟随顶部</span>
          </template>

          <template v-if="column.key === 'action'">
            <a-space size="small">
              <!-- 执行按钮：保留微型文字+图标 -->
              <a-button type="primary" size="small" ghost @click="handleRun(record)">
                <PlayCircleOutlined /> 执行
              </a-button>

              <!-- 编排步骤 / 查看步骤 -->
              <a-tooltip :title="record.can_edit ? '编排步骤' : '查看步骤'">
                <a-button type="link" size="small" class="action-icon-btn" @click="handleOpenEditor(record)">
                  <ApartmentOutlined v-if="record.can_edit" />
                  <EyeOutlined v-else />
                </a-button>
              </a-tooltip>

              <!-- 基线空间特定动作：拷贝至测试 -->
              <a-tooltip title="拷贝至测试空间" v-if="currentSpace === 'baseline' && canWriteTest">
                <a-button type="link" size="small" class="action-icon-btn" @click="handleCopyToTest(record)">
                  <SendOutlined style="color: #52c41a" />
                </a-button>
              </a-tooltip>

              <!-- 测试空间特定动作：合入基线 -->
              <a-tooltip title="合入基线空间" v-if="currentSpace === 'test' && (isTest || canWriteBaseline)">
                <a-button type="link" size="small" class="action-icon-btn" @click="handleMergeToBaseline(record)">
                  <SendOutlined style="color: #1677ff" />
                </a-button>
              </a-tooltip>

              <!-- 克隆场景 -->
              <a-tooltip title="克隆场景" v-if="record.can_edit">
                <a-button type="link" size="small" class="action-icon-btn" @click="handleCopy(record)">
                  <CopyOutlined />
                </a-button>
              </a-tooltip>

              <!-- 修改基本信息（设置） -->
              <a-tooltip title="修改基本信息 (名称/环境)" v-if="record.can_edit">
                <a-button type="link" size="small" class="action-icon-btn" @click="handleEdit(record)">
                  <SettingOutlined />
                </a-button>
              </a-tooltip>

              <!-- 删除 -->
              <a-tooltip title="删除场景" v-if="record.can_edit">
                <a-button type="link" size="small" danger class="action-icon-btn" @click="handleDelete(record)">
                  <DeleteOutlined />
                </a-button>
              </a-tooltip>
            </a-space>
          </template>
        </template>
      </a-table>
    </a-card>

    <!-- dev 空间：区分「我的场景」与「他人场景」 -->
    <div v-else class="dev-scenarios-container">
      <!-- 顶部子视图工具栏与批量操作 -->
      <div class="dev-toolbar">
        <a-segmented
          v-model:value="devSubView"
          :options="[
            { value: 'all', label: `全部 (${scenarios.length})` },
            { value: 'mine', label: `👤 我的场景 (${myScenarios.length})` },
            { value: 'others', label: `👥 他人场景 (${othersTotalCount})` },
          ]"
        />
        <div v-if="devSubView !== 'mine' && othersScenariosByOwner.length > 0" class="dev-toolbar-actions">
          <a-space size="small">
            <a-button size="small" type="link" @click="expandAllOwners">
              <DownOutlined /> 展开全部他人
            </a-button>
            <a-button size="small" type="link" @click="collapseAllOwners">
              <UpOutlined /> 折叠全部他人
            </a-button>
          </a-space>
        </div>
      </div>

      <!-- 我的场景卡片 -->
      <a-card
        v-if="devSubView === 'all' || devSubView === 'mine'"
        class="scenario-card"
        title="👤 我的场景"
        size="small"
      >
        <template #extra>
          <span style="color: #8c8c8c; font-size: 12px">共 {{ myScenarios.length }} 条，支持完整编辑与执行</span>
        </template>
        <a-table
          :columns="computedColumns"
          :data-source="myScenarios"
          :loading="loading"
          row-key="id"
          :scroll="{ x: 1300 }"
          @resizeColumn="handleResizeColumn"
          :pagination="{ pageSize: 10, showSizeChanger: true, pageSizeOptions: ['10', '20', '50'], showTotal: (total: number) => `共 ${total} 条` }"
        >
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
            <template v-if="column.key === 'owner_name'">
              <span>{{ record.owner_name || '-' }}</span>
            </template>
            <template v-if="column.key === 'created_by'">
              {{ record.created_by?.username || '-' }}
            </template>
            <template v-if="column.key === 'created_at'">
              {{ record.created_at ? dayjs(record.created_at).format('YYYY-MM-DD HH:mm:ss') : '-' }}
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

            <template v-if="column.key === 'environment'">
              <a-tag v-if="record.environment_name" color="green">{{ record.environment_name }}</a-tag>
              <span v-else style="color: #8c8c8c">跟随顶部</span>
            </template>

            <template v-if="column.key === 'action'">
              <a-space size="small">
                <!-- 执行 -->
                <a-button type="primary" size="small" ghost @click="handleRun(record)">
                  <PlayCircleOutlined /> 执行
                </a-button>

                <!-- 编排步骤 -->
                <a-tooltip title="编排步骤">
                  <a-button type="link" size="small" class="action-icon-btn" @click="handleOpenEditor(record)">
                    <ApartmentOutlined />
                  </a-button>
                </a-tooltip>

                <!-- 克隆场景 -->
                <a-tooltip title="克隆场景">
                  <a-button type="link" size="small" class="action-icon-btn" @click="handleCopy(record)">
                    <CopyOutlined />
                  </a-button>
                </a-tooltip>

                <!-- 修改基本信息 -->
                <a-tooltip title="修改基本信息 (名称/环境)">
                  <a-button type="link" size="small" class="action-icon-btn" @click="handleEdit(record)">
                    <SettingOutlined />
                  </a-button>
                </a-tooltip>

                <!-- 删除 -->
                <a-tooltip title="删除场景">
                  <a-button type="link" size="small" danger class="action-icon-btn" @click="handleDelete(record)">
                    <DeleteOutlined />
                  </a-button>
                </a-tooltip>
              </a-space>
            </template>
          </template>
        </a-table>
      </a-card>

      <!-- 他人场景折叠手风琴 -->
      <div
        v-if="(devSubView === 'all' || devSubView === 'others') && othersScenariosByOwner.length > 0"
        class="others-scenarios-section"
      >
        <div class="group-header">
          <div class="group-header-left">
            <FolderOutlined />
            <span>他人场景 (只读查看与跨人复制)</span>
            <a-tag color="blue" size="small">{{ othersTotalCount }} 条场景 / {{ othersScenariosByOwner.length }} 位成员</a-tag>
          </div>
        </div>
        <a-collapse v-model:activeKey="expandedOwners" ghost class="others-collapse">
          <a-collapse-panel
            v-for="grp in othersScenariosByOwner"
            :key="grp.owner_id"
          >
            <template #header>
              <div class="collapse-panel-header">
                <span class="owner-name">{{ grp.owner_name }} 的场景</span>
                <a-tag color="cyan" size="small">{{ grp.scenarios.length }} 条</a-tag>
              </div>
            </template>
            <a-table
              :columns="computedColumns"
              :data-source="grp.scenarios"
              row-key="id"
              size="small"
              :scroll="{ x: 1300 }"
              :pagination="{ pageSize: 10, size: 'small', showSizeChanger: true, pageSizeOptions: ['10', '20', '50'], showTotal: (total: number) => `共 ${total} 条` }"
            >
              <template #bodyCell="{ column, record, index }">
                <template v-if="column.key === 'seq_id'">
                  {{ index + 1 }}
                </template>
                <template v-if="column.key === 'owner_name'">
                  <span>{{ record.owner_name || '-' }}</span>
                </template>
                <template v-if="column.key === 'created_at'">
                  {{ record.created_at ? dayjs(record.created_at).format('YYYY-MM-DD HH:mm:ss') : '-' }}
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

                <template v-if="column.key === 'environment'">
                  <a-tag v-if="record.environment_name" color="green">{{ record.environment_name }}</a-tag>
                  <span v-else style="color: #8c8c8c">跟随顶部</span>
                </template>

                <template v-if="column.key === 'action'">
                  <a-space size="small">
                    <!-- 执行 -->
                    <a-button type="primary" size="small" ghost @click="handleRun(record)">
                      <PlayCircleOutlined /> 执行
                    </a-button>

                    <!-- 查看步骤 -->
                    <a-tooltip title="查看步骤 (只读)">
                      <a-button type="link" size="small" class="action-icon-btn" @click="handleOpenEditor(record)">
                        <EyeOutlined />
                      </a-button>
                    </a-tooltip>

                    <!-- 复制到我的开发空间 -->
                    <a-tooltip title="克隆到我的开发空间">
                      <a-button type="link" size="small" class="action-icon-btn" @click="handleCopyToMyDev(record)">
                        <ImportOutlined style="color: #fa8c16" />
                      </a-button>
                    </a-tooltip>
                  </a-space>
                </template>
              </template>
            </a-table>
          </a-collapse-panel>
        </a-collapse>
      </div>

      <!-- 当筛选到他人场景但为空时的空提示 -->
      <div v-else-if="devSubView === 'others' && othersScenariosByOwner.length === 0" class="empty-tip">
        <a-empty description="暂无其他用户的开发场景" />
      </div>
    </div>

    <!-- 新建/编辑场景 Modal -->
    <a-modal
      v-model:open="modalVisible"
      :title="isCreating ? '新建场景' : '编辑场景'"
      @ok="handleSave"
      :confirm-loading="saving"
    >
      <a-form layout="vertical">
        <a-form-item label="场景名称" required>
          <a-input v-model:value="editForm.name" placeholder="输入场景名称" />
        </a-form-item>
        <a-form-item label="描述">
          <a-textarea v-model:value="editForm.description" :rows="3" placeholder="场景描述（可选）" />
        </a-form-item>
        <a-form-item label="所属空间">
          <template v-if="isCreating">
            <a-select v-model:value="editForm.space" @change="handleFormSpaceChange">
              <a-select-option value="baseline" :disabled="!canWriteBaseline">基线空间</a-select-option>
              <a-select-option value="dev">开发空间 (我的)</a-select-option>
              <a-select-option value="test" :disabled="!canWriteTest">测试空间</a-select-option>
            </a-select>
          </template>
          <template v-else>
            <a-tag :color="editForm.space === 'dev' ? 'orange' : editForm.space === 'test' ? 'green' : 'blue'">
              {{ editForm.space === 'dev' ? '开发空间' : editForm.space === 'test' ? '测试空间' : '基线空间' }}
            </a-tag>
            <span style="color: #8c8c8c; font-size: 12px; margin-left: 8px">空间不可直接修改，请通过复制或合入流转</span>
          </template>
        </a-form-item>
        <a-form-item label="执行环境">
          <a-select
            v-model:value="editForm.environment_id"
            placeholder="不配置则跟随顶部选择的环境"
            allow-clear
            show-search
            :filter-option="(input: string, option: any) => (option?.label ?? '').toLowerCase().includes(input.toLowerCase())"
          >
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

    <AIScenarioGenerateModal ref="aiGenerateModalRef" :space="currentSpace" @created="handleAIGenerated" />
  </div>
</template>

<style lang="less" scoped>
.scenario-list {
  height: 100%;
  overflow-y: auto;
  overflow-x: hidden;
  padding-right: 6px;
  display: flex;
  flex-direction: column;

  /* 自定义优雅深色滚动条 */
  &::-webkit-scrollbar {
    width: 6px;
    height: 6px;
  }
  &::-webkit-scrollbar-thumb {
    background: rgba(255, 255, 255, 0.18);
    border-radius: 3px;
    &:hover {
      background: rgba(255, 255, 255, 0.32);
    }
  }
  &::-webkit-scrollbar-track {
    background: transparent;
  }

  .page-header {
    position: sticky;
    top: 0;
    z-index: 50;
    background: #1f1f1f;
    padding-bottom: 16px;
    margin-bottom: 16px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.06);
    display: flex;
    justify-content: space-between;
    align-items: flex-start;

    .header-title {
      display: flex;
      align-items: center;
      gap: 12px;
      .header-icon {
        font-size: 28px;
        color: #13c2c2;
        background: rgba(19, 194, 194, 0.1);
        padding: 10px;
        border-radius: 10px;
      }
      h2 {
        margin: 0;
        font-size: 20px;
        font-weight: 600;
      }
      .header-desc {
        margin: 2px 0 0;
        color: #8c8c8c;
        font-size: 13px;
      }
    }
  }

  .scenario-card {
    border-radius: 8px;
    background: #1f1f1f;
    border: 1px solid rgba(255, 255, 255, 0.06);
  }

  .dev-scenarios-container {
    display: flex;
    flex-direction: column;
    gap: 16px;

    .dev-toolbar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 4px;
    }

    .others-scenarios-section {
      background: rgba(255, 255, 255, 0.02);
      border: 1px solid rgba(255, 255, 255, 0.06);
      border-radius: 8px;
      padding: 14px 16px;

      .group-header {
        display: flex;
        justify-content: space-between;
        align-items: center;
        margin-bottom: 12px;

        .group-header-left {
          display: flex;
          align-items: center;
          gap: 8px;
          color: rgba(255, 255, 255, 0.85);
          font-size: 14px;
          font-weight: 600;
        }
      }

      .others-collapse {
        :deep(.ant-collapse-item) {
          border-bottom: 1px solid rgba(255, 255, 255, 0.06) !important;
          margin-bottom: 8px;
          border-radius: 6px !important;
          background: rgba(0, 0, 0, 0.2);
          overflow: hidden;

          &:last-child {
            margin-bottom: 0;
          }

          .ant-collapse-header {
            padding: 10px 14px !important;
            align-items: center;
          }

          .collapse-panel-header {
            display: inline-flex;
            align-items: center;
            gap: 8px;
            font-weight: 500;
          }

          .ant-collapse-content {
            border-top: 1px solid rgba(255, 255, 255, 0.06);
            background: #141414;
          }
        }
      }
    }

    .empty-tip {
      padding: 40px 0;
      background: rgba(255, 255, 255, 0.02);
      border: 1px dashed rgba(255, 255, 255, 0.1);
      border-radius: 8px;
    }
  }
  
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

  .action-icon-btn {
    padding: 0 4px !important;
    font-size: 15px;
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
