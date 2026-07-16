<!--
  UI 场景管理 - 完整实现
  功能：场景 CRUD、步骤查看、执行入口
  API: /api/v1/scenarios (按 project_id 过滤)
-->
<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { message, type FormInstance } from 'ant-design-vue'
import {
  DesktopOutlined, PlusOutlined, EditOutlined, DeleteOutlined,
  PlayCircleOutlined, ReloadOutlined, BarsOutlined
} from '@ant-design/icons-vue'
import { uiScenarioApi } from '@/api'
import dayjs from 'dayjs'

// ============ 类型 ============
interface Scenario {
  id: string
  name: string
  description?: string
  project_id: string
  status?: string
  steps?: any[]
  created_at: string
  updated_at: string
}

// ============ 状态 ============
const loading = ref(false)
const scenarios = ref<Scenario[]>([])

// 表单弹窗
const formVisible = ref(false)
const formMode = ref<'create' | 'edit'>('create')
const formRef = ref<FormInstance>()
const editingId = ref<string | null>(null)
const formData = ref({ name: '', description: '' })

// 步骤查看抽屉
const stepsDrawerVisible = ref(false)
const currentScenario = ref<Scenario | null>(null)
const stepsLoading = ref(false)
const scenarioSteps = ref<any[]>([])

// 执行中的场景
const executingIds = ref<Set<string>>(new Set())

const columns = [
  { title: '场景名称', dataIndex: 'name', key: 'name' },
  { title: '描述', dataIndex: 'description', key: 'description', ellipsis: true },
  { title: '步骤数', key: 'step_count', width: 90 },
  { title: '状态', key: 'status', width: 100 },
  { title: '更新时间', dataIndex: 'updated_at', key: 'updated_at', width: 160 },
  { title: '操作', key: 'action', width: 200, fixed: 'right' },
]

const stepTypeColors: Record<string, string> = {
  ui: 'blue', ai_action: 'purple', ai_explore: 'magenta', assertion: 'cyan', wait: 'orange'
}

// ============ 数据加载 ============
async function loadScenarios() {
  loading.value = true
  try {
    // 拉取 UI 类型的测试场景
    scenarios.value = await uiScenarioApi.list({ category: 'ui' })
  } catch { message.error('加载场景列表失败') }
  finally { loading.value = false }
}

// ============ 场景 CRUD ============
function openCreate() {
  formMode.value = 'create'
  editingId.value = null
  formData.value = { name: '', description: '' }
  formVisible.value = true
}

function openEdit(s: Scenario) {
  formMode.value = 'edit'
  editingId.value = s.id
  formData.value = { name: s.name, description: s.description || '' }
  formVisible.value = true
}

async function handleSubmit() {
  try {
    await formRef.value?.validate()
    if (formMode.value === 'create') {
      await uiScenarioApi.create({ ...formData.value, category: 'ui' })
      message.success('创建成功')
    } else {
      await uiScenarioApi.update(editingId.value!, formData.value)
      message.success('更新成功')
    }
    formVisible.value = false
    await loadScenarios()
  } catch(e: any) {
    if (e?.errorFields) return
    message.error('操作失败: ' + (e?.message || ''))
  }
}

async function handleDelete(s: Scenario) {
  try {
    await uiScenarioApi.delete(s.id)
    message.success('已删除')
    await loadScenarios()
  } catch { message.error('删除失败') }
}

// ============ 执行 ============
async function handleExecute(s: Scenario) {
  if (executingIds.value.has(s.id)) return
  executingIds.value.add(s.id)
  try {
    await uiScenarioApi.execute(s.id)
    message.success(`场景「${s.name}」执行已提交`)
  } catch(e: any) {
    message.error('执行失败: ' + (e?.message || ''))
  } finally {
    setTimeout(() => executingIds.value.delete(s.id), 3000)
  }
}

// ============ 步骤抽屉 ============
async function openStepsDrawer(s: Scenario) {
  currentScenario.value = s
  stepsDrawerVisible.value = true
  stepsLoading.value = true
  try {
    scenarioSteps.value = await uiScenarioApi.getSteps(s.id)
  } catch { scenarioSteps.value = [] }
  finally { stepsLoading.value = false }
}

// ============ 工具方法 ============
function getStatusTag(status: string | undefined) {
  if (!status) return { color: 'default', text: '未设置' }
  const map: Record<string, { color: string; text: string }> = {
    passed: { color: 'success', text: '通过' },
    failed: { color: 'error', text: '失败' },
    running: { color: 'processing', text: '运行中' },
    draft: { color: 'default', text: '草稿' },
  }
  return map[status] || { color: 'default', text: status }
}

onMounted(loadScenarios)
</script>

<template>
  <div class="ui-scenarios">
    <!-- 头部 -->
    <div class="page-header">
      <div class="header-left">
        <DesktopOutlined class="header-icon" />
        <div>
          <h2>UI 场景管理</h2>
          <p class="header-desc">创建和管理 UI 自动化测试场景，支持传统步骤和 AI 驱动步骤</p>
        </div>
      </div>
      <a-space>
        <a-button @click="loadScenarios"><ReloadOutlined /></a-button>
        <a-button type="primary" @click="openCreate"><PlusOutlined /> 新建场景</a-button>
      </a-space>
    </div>

    <!-- 场景表格 -->
    <a-card :loading="loading" class="main-card">
      <a-table
        :columns="columns"
        :data-source="scenarios"
        row-key="id"
        :pagination="{ pageSize: 10, showTotal: (t: number) => `共 ${t} 个场景` }"
        size="middle"
        :scroll="{ x: 900 }"
      >
        <template #bodyCell="{ column, record }">
          <!-- 步骤数 -->
          <template v-if="column.key === 'step_count'">
            <a-tag>{{ record.steps?.length ?? 0 }}</a-tag>
          </template>

          <!-- 状态 -->
          <template v-if="column.key === 'status'">
            <a-tag :color="getStatusTag(record.last_run_status).color">
              {{ getStatusTag(record.last_run_status).text }}
            </a-tag>
          </template>

          <!-- 时间 -->
          <template v-if="column.key === 'updated_at'">
            <span style="font-size: 12px; color: #8c8c8c">
              {{ dayjs(record.updated_at).format('MM-DD HH:mm') }}
            </span>
          </template>

          <!-- 操作 -->
          <template v-if="column.key === 'action'">
            <a-space>
              <a-button type="link" size="small" @click="openStepsDrawer(record)">
                <BarsOutlined /> 步骤
              </a-button>
              <a-button
                type="link"
                size="small"
                style="color: #52c41a"
                :loading="executingIds.has(record.id)"
                @click="handleExecute(record)"
              >
                <PlayCircleOutlined /> 执行
              </a-button>
              <a-button type="link" size="small" @click="openEdit(record)">
                <EditOutlined />
              </a-button>
              <a-popconfirm title="确认删除此场景？" @confirm="handleDelete(record)">
                <a-button type="link" size="small" danger><DeleteOutlined /></a-button>
              </a-popconfirm>
            </a-space>
          </template>
        </template>

        <template #emptyText>
          <a-empty description="暂无场景，点击「新建场景」创建">
            <template #image>
              <DesktopOutlined style="font-size: 48px; color: #d9d9d9" />
            </template>
          </a-empty>
        </template>
      </a-table>
    </a-card>

    <!-- 新建/编辑弹窗 -->
    <a-modal
      v-model:open="formVisible"
      :title="formMode === 'create' ? '新建 UI 场景' : '编辑场景'"
      @ok="handleSubmit"
      ok-text="保存"
      :destroy-on-close="true"
    >
      <a-form ref="formRef" :model="formData" layout="vertical" style="margin-top: 8px">
        <a-form-item label="场景名称" name="name" :rules="[{ required: true, message: '请输入名称' }]">
          <a-input v-model:value="formData.name" placeholder="例：用户登录流程测试" />
        </a-form-item>
        <a-form-item label="描述" name="description">
          <a-textarea v-model:value="formData.description" :rows="3" placeholder="描述场景目标和范围" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 步骤查看抽屉 -->
    <a-drawer
      v-model:open="stepsDrawerVisible"
      :title="`「${currentScenario?.name}」- 步骤列表`"
      width="500"
      placement="right"
    >
      <a-spin :spinning="stepsLoading">
        <div v-if="scenarioSteps.length === 0 && !stepsLoading" class="steps-empty">
          <a-empty description="该场景暂无步骤" />
        </div>
        <a-timeline v-else>
          <a-timeline-item
            v-for="(step, i) in scenarioSteps"
            :key="step.id"
            :color="step.step_type === 'ai_explore' ? 'purple' : 'blue'"
          >
            <div class="step-card">
              <div class="step-header">
                <span class="step-num">{{ i + 1 }}</span>
                <a-tag :color="stepTypeColors[step.step_type] || 'blue'" size="small">
                  {{ step.step_type }}
                </a-tag>
                <span class="step-name">{{ step.name }}</span>
              </div>
              <div v-if="step.step_config?.action" class="step-detail">
                <code>{{ step.step_config.action }}</code>
                <span v-if="step.step_config?.target"> → {{ step.step_config.target }}</span>
              </div>
              <div v-if="step.step_config?.goal" class="step-goal">
                🎯 {{ step.step_config.goal }}
              </div>
            </div>
          </a-timeline-item>
        </a-timeline>
      </a-spin>
    </a-drawer>
  </div>
</template>

<style lang="less" scoped>
.ui-scenarios {
  .page-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    margin-bottom: 20px;

    .header-left {
      display: flex;
      align-items: center;
      gap: 12px;
    }

    .header-icon {
      font-size: 28px;
      color: #1890ff;
      background: rgba(24, 144, 255, 0.1);
      padding: 10px;
      border-radius: 10px;
    }

    h2 { margin: 0; font-size: 20px; font-weight: 600; }
    .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
  }

  .main-card { border-radius: 8px; }

  .steps-empty { padding: 40px 0; text-align: center; }

  .step-card {
    .step-header {
      display: flex;
      align-items: center;
      gap: 8px;
      margin-bottom: 4px;

      .step-num {
        background: #f0f0f0;
        border-radius: 50%;
        width: 20px;
        height: 20px;
        display: flex;
        align-items: center;
        justify-content: center;
        font-size: 11px;
        font-weight: 600;
        flex-shrink: 0;
      }

      .step-name { font-weight: 500; }
    }

    .step-detail {
      font-size: 12px;
      color: #8c8c8c;
      margin-left: 28px;

      code {
        background: #f5f0ff;
        color: #722ed1;
        padding: 1px 4px;
        border-radius: 3px;
      }
    }

    .step-goal {
      font-size: 12px;
      color: #722ed1;
      margin-left: 28px;
      margin-top: 2px;
    }
  }
}
</style>
