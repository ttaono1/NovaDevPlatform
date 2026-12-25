<!--
  UI 执行记录页面

  两个 Tab，对应两套完全不同的数据源（背后是两个不相关的功能，别混着看）：
  - "AI 自动化任务"：AIUIAutomation.vue 那套自由探索任务的历史（UITestTask/UIStep）
  - "测试套件执行记录"：UICaseManagement.vue（platform=web 用例 + ui_action 步骤）跑出来的
    TestExecution/StepExecution，跟接口测试共用同一套执行框架，按 category=ui 筛选
-->
<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  HistoryOutlined, EyeOutlined, CheckCircleOutlined, CloseCircleOutlined,
  LoadingOutlined, ClockCircleOutlined, ReloadOutlined,
  RobotOutlined, AppstoreOutlined
} from '@ant-design/icons-vue'
import { uiTestApi } from '@/api'
import { executionDrillApi } from '@/modules/api-testing/api/apiTestApi'
import { designFrameApi } from '@/modules/ui-testing/api/uiComparisonApi'
import dayjs from 'dayjs'

const route = useRoute()
// 从"自动化用例管理"页面点"查看执行记录"跳过来时会带 scenario_id，直接定位到
// 测试套件 Tab 并只看这一个用例的记录；没带就是正常浏览全部
const scenarioIdFilter = ref<string | undefined>(route.query.scenario_id as string | undefined)
const activeTab = ref<'ai' | 'suite'>(scenarioIdFilter.value ? 'suite' : 'ai')

// ============ AI 自动化任务（原有内容，未改动逻辑）============
interface UITask {
  id: string
  prompt: string
  start_url: string
  status: 'pending' | 'in_progress' | 'completed' | 'failed'
  steps?: any[]
  error_message?: string
  video_path?: string
  created_at: string
  updated_at?: string
}

const loading = ref(false)
const tasks = ref<UITask[]>([])
const statusFilter = ref<string>('all')
const selectedTask = ref<UITask | null>(null)
const detailDrawerVisible = ref(false)
let pollTimer: any = null

const designReferenceUrl = designFrameApi.referenceImageUrl
const getDesignFrameId = (step: any) => {
  if (!step) return null
  return (
    step.request_data?.design_frame_id ||
    step.response_data?.design_comparison?.design_frame_id ||
    step.step_config?.design_frame_id ||
    step.design_frame_id ||
    null
  )
}

const filteredTasks = computed(() => {
  if (statusFilter.value === 'all') return tasks.value
  return tasks.value.filter(t => t.status === statusFilter.value)
})

const stats = computed(() => ({
  total: tasks.value.length,
  completed: tasks.value.filter(t => t.status === 'completed').length,
  failed: tasks.value.filter(t => t.status === 'failed').length,
  running: tasks.value.filter(t => t.status === 'in_progress' || t.status === 'pending').length,
}))

const hasRunning = computed(() => stats.value.running > 0)

// completed/in_progress 是 AI 自动化任务(UITask)的状态词汇，passed/running/error/
// cancelled/timeout 是测试套件(TestExecution)的状态词汇——两套 key 不冲突，共用一份映射
const statusConfig: Record<string, { color: string; text: string; icon: any }> = {
  completed: { color: '#52c41a', text: '已完成', icon: CheckCircleOutlined },
  passed: { color: '#52c41a', text: '已通过', icon: CheckCircleOutlined },
  failed: { color: '#ff4d4f', text: '已失败', icon: CloseCircleOutlined },
  error: { color: '#ff4d4f', text: '错误', icon: CloseCircleOutlined },
  cancelled: { color: '#8c8c8c', text: '已取消', icon: CloseCircleOutlined },
  timeout: { color: '#ff4d4f', text: '超时', icon: CloseCircleOutlined },
  in_progress: { color: '#1890ff', text: '执行中', icon: LoadingOutlined },
  running: { color: '#1890ff', text: '执行中', icon: LoadingOutlined },
  pending: { color: '#faad14', text: '等待中', icon: ClockCircleOutlined },
}

function getStatusConfig(status: string) {
  return statusConfig[status] || { color: '#d9d9d9', text: status, icon: ClockCircleOutlined }
}

async function loadTasks() {
  loading.value = true
  try {
    tasks.value = await uiTestApi.listTasks()
  } catch { /* silent */ }
  finally { loading.value = false }
}

async function openDetail(task: UITask) {
  selectedTask.value = task
  detailDrawerVisible.value = true
  try {
    selectedTask.value = await uiTestApi.getTask(task.id)
  } catch { /* use cached */ }
}

watch(hasRunning, (val) => {
  if (val) startPoll()
  else stopPoll()
}, { immediate: true })

function startPoll() {
  if (pollTimer) return
  pollTimer = setInterval(loadTasks, 5000)
}

function stopPoll() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
}

function formatDuration(task: UITask) {
  if (!task.updated_at || !task.created_at) return '-'
  const ms = dayjs(task.updated_at).diff(dayjs(task.created_at))
  if (ms < 1000) return `${ms}ms`
  if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`
  return `${(ms / 60000).toFixed(1)}min`
}

// ============ 测试套件执行记录（TestExecution/StepExecution，category=ui）============
const suiteLoading = ref(false)
const suiteExecutions = ref<any[]>([])
const suiteStatusCounts = ref<Record<string, number>>({})
const suiteStatusFilter = ref<string>('all')

const suiteStats = computed(() => {
  const counts = suiteStatusCounts.value
  const total = Object.values(counts).reduce((a, b) => a + b, 0)
  return {
    total,
    passed: counts.passed || 0,
    failed: (counts.failed || 0) + (counts.error || 0),
    running: (counts.running || 0) + (counts.pending || 0),
  }
})

async function loadSuiteExecutions() {
  suiteLoading.value = true
  try {
    const params: any = { category: 'ui', limit: 50 }
    if (suiteStatusFilter.value !== 'all') params.status = suiteStatusFilter.value
    if (scenarioIdFilter.value) params.scenario_id = scenarioIdFilter.value
    const res: any = await executionDrillApi.list(params)
    suiteExecutions.value = res.items || []
    suiteStatusCounts.value = res.status_counts || {}
  } catch {
    // 静默即可，跟 AI 自动化任务列表加载失败的处理保持一致
  } finally {
    suiteLoading.value = false
  }
}

const suiteDetailVisible = ref(false)
const suiteCurrentExecution = ref<any>(null)
const suiteStepsLoading = ref(false)
const suiteSteps = ref<any[]>([])

async function openSuiteDetail(execution: any) {
  suiteCurrentExecution.value = execution
  suiteDetailVisible.value = true
  suiteSteps.value = []
  suiteStepsLoading.value = true
  try {
    // UI 场景一期是单场景直接执行、非数据驱动，正常只有 1 个 scenario + 1 个 iteration，
    // 不需要像接口测试执行报告那样做多级树形下钻 UI，直接拍平取第一个即可
    const scenarios: any[] = await executionDrillApi.getScenarios(execution.id) as any
    if (!scenarios.length) return
    const iterations: any[] = await executionDrillApi.getIterations(execution.id, scenarios[0].id) as any
    if (!iterations.length) return
    suiteSteps.value = await executionDrillApi.getSteps(execution.id, iterations[0].id) as any
  } catch {
    // 静默，抽屉里 a-empty 会自然展示"暂无步骤"
  } finally {
    suiteStepsLoading.value = false
  }
}

// <img> 标签发不出 Authorization 请求头，同接口测试执行记录页一样在 URL 上带 token
function uiArtifactUrl(relativePath: string): string {
  const token = localStorage.getItem('token')
  const base = `/api/v1/ui-automation/artifacts/${relativePath}`
  return token ? `${base}?token=${encodeURIComponent(token)}` : base
}

watch(activeTab, (val) => {
  if (val === 'suite' && suiteExecutions.value.length === 0) loadSuiteExecutions()
})
watch(suiteStatusFilter, () => {
  if (activeTab.value === 'suite') loadSuiteExecutions()
})

// ============ 生命周期 ============
onMounted(() => {
  if (activeTab.value === 'suite') loadSuiteExecutions()
  else loadTasks()
})
onUnmounted(stopPoll)
</script>

<template>
  <div class="ui-executions">
    <div class="page-header">
      <div class="header-left">
        <HistoryOutlined class="header-icon" />
        <div>
          <h2>执行记录</h2>
          <p class="header-desc">AI 自动化任务 / 测试套件（UI 场景）的完整执行历史</p>
        </div>
      </div>
    </div>

    <a-tabs v-model:activeKey="activeTab">
      <!-- ============ AI 自动化任务 ============ -->
      <a-tab-pane key="ai">
        <template #tab><RobotOutlined /> AI 自动化任务</template>

        <div class="tab-toolbar">
          <a-select v-model:value="statusFilter" style="width: 130px">
            <a-select-option value="all">全部状态</a-select-option>
            <a-select-option value="completed">已完成</a-select-option>
            <a-select-option value="failed">已失败</a-select-option>
            <a-select-option value="in_progress">执行中</a-select-option>
            <a-select-option value="pending">等待中</a-select-option>
          </a-select>
          <a-button :loading="loading" @click="loadTasks"><ReloadOutlined /> 刷新</a-button>
        </div>

        <a-row :gutter="12" class="stat-row">
          <a-col :span="6">
            <a-card size="small" class="stat-card">
              <a-statistic title="总执行次数" :value="stats.total">
                <template #prefix><HistoryOutlined style="color: #1890ff" /></template>
              </a-statistic>
            </a-card>
          </a-col>
          <a-col :span="6">
            <a-card size="small" class="stat-card">
              <a-statistic title="成功" :value="stats.completed" :value-style="{ color: '#52c41a' }">
                <template #prefix><CheckCircleOutlined /></template>
              </a-statistic>
            </a-card>
          </a-col>
          <a-col :span="6">
            <a-card size="small" class="stat-card">
              <a-statistic title="失败" :value="stats.failed" :value-style="{ color: '#ff4d4f' }">
                <template #prefix><CloseCircleOutlined /></template>
              </a-statistic>
            </a-card>
          </a-col>
          <a-col :span="6">
            <a-card size="small" class="stat-card">
              <a-statistic title="运行中" :value="stats.running" :value-style="{ color: '#faad14' }">
                <template #prefix><LoadingOutlined :spin="hasRunning" /></template>
              </a-statistic>
            </a-card>
          </a-col>
        </a-row>

        <a-card :loading="loading" class="main-card">
          <div v-if="filteredTasks.length === 0 && !loading" class="empty-state">
            <RobotOutlined style="font-size: 64px; color: #d9d9d9" />
            <p>暂无执行记录，前往「AI 自动化」发起测试任务</p>
          </div>

          <div v-else class="task-list">
            <div
              v-for="task in filteredTasks"
              :key="task.id"
              class="task-card"
              @click="openDetail(task)"
            >
              <div class="task-status-bar" :style="{ backgroundColor: getStatusConfig(task.status).color }" />

              <div class="task-body">
                <div class="task-main">
                  <div class="task-prompt">{{ task.prompt }}</div>
                  <div class="task-meta">
                    <a-tag :color="getStatusConfig(task.status).color" class="status-tag">
                      <component :is="getStatusConfig(task.status).icon" :spin="task.status === 'in_progress'" />
                      {{ getStatusConfig(task.status).text }}
                    </a-tag>
                    <span class="meta-item">🌐 {{ task.start_url }}</span>
                    <span class="meta-item">⏱ {{ formatDuration(task) }}</span>
                    <span class="meta-item">📅 {{ dayjs(task.created_at).format('MM-DD HH:mm') }}</span>
                    <span v-if="task.steps?.length" class="meta-item">🔢 {{ task.steps.length }} 步骤</span>
                  </div>
                </div>

                <div class="task-actions">
                  <a-button type="text" size="small">
                    <EyeOutlined /> 查看详情
                  </a-button>
                </div>
              </div>
            </div>
          </div>
        </a-card>
      </a-tab-pane>

      <!-- ============ 测试套件执行记录 ============ -->
      <a-tab-pane key="suite">
        <template #tab><AppstoreOutlined /> 测试套件执行记录</template>

        <div class="tab-toolbar">
          <a-tag v-if="scenarioIdFilter" closable color="blue" @close="scenarioIdFilter = undefined; loadSuiteExecutions()">
            仅看该用例的执行记录
          </a-tag>
          <div style="flex: 1"></div>
          <a-select v-model:value="suiteStatusFilter" style="width: 130px">
            <a-select-option value="all">全部状态</a-select-option>
            <a-select-option value="passed">已通过</a-select-option>
            <a-select-option value="failed">已失败</a-select-option>
            <a-select-option value="running">执行中</a-select-option>
            <a-select-option value="pending">等待中</a-select-option>
          </a-select>
          <a-button :loading="suiteLoading" @click="loadSuiteExecutions"><ReloadOutlined /> 刷新</a-button>
        </div>

        <a-row :gutter="12" class="stat-row">
          <a-col :span="6">
            <a-card size="small" class="stat-card">
              <a-statistic title="总执行次数" :value="suiteStats.total">
                <template #prefix><HistoryOutlined style="color: #1890ff" /></template>
              </a-statistic>
            </a-card>
          </a-col>
          <a-col :span="6">
            <a-card size="small" class="stat-card">
              <a-statistic title="通过" :value="suiteStats.passed" :value-style="{ color: '#52c41a' }">
                <template #prefix><CheckCircleOutlined /></template>
              </a-statistic>
            </a-card>
          </a-col>
          <a-col :span="6">
            <a-card size="small" class="stat-card">
              <a-statistic title="失败" :value="suiteStats.failed" :value-style="{ color: '#ff4d4f' }">
                <template #prefix><CloseCircleOutlined /></template>
              </a-statistic>
            </a-card>
          </a-col>
          <a-col :span="6">
            <a-card size="small" class="stat-card">
              <a-statistic title="执行中" :value="suiteStats.running" :value-style="{ color: '#faad14' }">
                <template #prefix><LoadingOutlined :spin="suiteStats.running > 0" /></template>
              </a-statistic>
            </a-card>
          </a-col>
        </a-row>

        <a-card :loading="suiteLoading" class="main-card">
          <div v-if="suiteExecutions.length === 0 && !suiteLoading" class="empty-state">
            <AppstoreOutlined style="font-size: 64px; color: #d9d9d9" />
            <p>暂无执行记录，前往「测试套件」建场景并执行</p>
          </div>

          <a-table
            v-else
            :data-source="suiteExecutions"
            row-key="id"
            size="middle"
            :pagination="{ pageSize: 10 }"
            :custom-row="(record: any) => ({ onClick: () => openSuiteDetail(record) })"
          >
            <a-table-column title="场景" data-index="scenario_name" />
            <a-table-column title="状态" key="status">
              <template #default="{ record }">
                <a-tag :color="getStatusConfig(record.status).color">{{ getStatusConfig(record.status).text || record.status }}</a-tag>
              </template>
            </a-table-column>
            <a-table-column title="步骤" key="steps">
              <template #default="{ record }">{{ record.passed_steps }}/{{ record.total_steps }}</template>
            </a-table-column>
            <a-table-column title="开始时间" key="started_at">
              <template #default="{ record }">{{ record.started_at ? dayjs(record.started_at).format('MM-DD HH:mm') : '-' }}</template>
            </a-table-column>
            <a-table-column title="操作" key="action">
              <template #default="{ record }">
                <a-button type="link" size="small" @click.stop="openSuiteDetail(record)"><EyeOutlined /> 查看详情</a-button>
              </template>
            </a-table-column>
          </a-table>
        </a-card>
      </a-tab-pane>
    </a-tabs>

    <!-- AI 自动化任务详情抽屉 -->
    <a-drawer
      v-model:open="detailDrawerVisible"
      title="执行详情"
      width="560"
      placement="right"
    >
      <template v-if="selectedTask">
        <div class="detail-header">
          <a-tag :color="getStatusConfig(selectedTask.status).color" style="font-size: 13px; padding: 4px 10px">
            {{ getStatusConfig(selectedTask.status).text }}
          </a-tag>
          <div class="detail-prompt">{{ selectedTask.prompt }}</div>
          <div class="detail-url">🌐 {{ selectedTask.start_url }}</div>
        </div>

        <a-alert
          v-if="selectedTask.error_message"
          type="error"
          :message="selectedTask.error_message"
          class="error-alert"
          show-icon
        />

        <div class="steps-section">
          <h4>执行步骤</h4>
          <div v-if="!selectedTask.steps || selectedTask.steps.length === 0" class="no-steps">
            <a-empty description="暂无步骤记录" />
          </div>
          <a-timeline v-else>
            <a-timeline-item
              v-for="(step, i) in selectedTask.steps"
              :key="step.id || i"
              :color="step.status === 'success' ? 'green' : step.status === 'failed' ? 'red' : 'blue'"
            >
              <div class="step-item">
                <a-tag color="blue" size="small">{{ step.action?.toUpperCase() || 'STEP' }}</a-tag>
                <span class="step-target">{{ step.target }}</span>
              </div>
              <div v-if="step.thought" class="step-thought">💭 {{ step.thought }}</div>
              <div v-if="step.screenshot_path" class="step-screenshot">
                <img :src="step.screenshot_path" alt="截图" />
              </div>
            </a-timeline-item>
          </a-timeline>
        </div>

        <div v-if="selectedTask.video_path" class="video-section">
          <h4>执行回放</h4>
          <video :src="selectedTask.video_path" controls style="width: 100%; border-radius: 6px" />
        </div>
      </template>
    </a-drawer>

    <!-- 测试套件执行详情抽屉 -->
    <a-drawer
      v-model:open="suiteDetailVisible"
      :title="`「${suiteCurrentExecution?.scenario_name}」- 执行详情`"
      width="560"
      placement="right"
    >
      <a-spin :spinning="suiteStepsLoading">
        <div v-if="!suiteSteps.length && !suiteStepsLoading" class="no-steps">
          <a-empty description="暂无步骤记录" />
        </div>
        <a-timeline v-else>
          <a-timeline-item
            v-for="step in suiteSteps"
            :key="step.id"
            :color="step.status === 'passed' ? 'green' : step.status === 'failed' || step.status === 'error' ? 'red' : 'blue'"
          >
            <div class="step-item">
              <a-tag color="blue" size="small">{{ step.step_type }}</a-tag>
              <span class="step-target">{{ step.step_name }}</span>
            </div>
            <div v-if="step.request_data?.instruction" class="step-thought">
              💭 {{ step.request_data.action_hint }} — {{ step.request_data.instruction }}
            </div>
            <div v-if="step.error_message" class="error-alert" style="margin: 6px 0">
              <a-alert type="error" :message="step.error_message" show-icon size="small" />
            </div>
            <div v-if="step.step_type === 'ui_action' && step.response_data?.screenshot_path" class="step-screenshot">
              <div style="display: flex; gap: 12px; margin-bottom: 4px">
                <div v-if="getDesignFrameId(step)">
                  <div style="font-size: 11px; color: #8c8c8c; margin-bottom: 4px">设计稿</div>
                  <img :src="designReferenceUrl(getDesignFrameId(step))" alt="设计稿参考图" style="max-width: 280px; border-radius: 4px; border: 1px solid #303030" />
                </div>
                <div>
                  <div v-if="getDesignFrameId(step)" style="font-size: 11px; color: #8c8c8c; margin-bottom: 4px">实际截图</div>
                  <img :src="uiArtifactUrl(step.response_data.screenshot_path)" alt="UI 自动化步骤截图" style="max-width: 280px; border-radius: 4px; border: 1px solid #303030" />
                </div>
              </div>
              <div
                v-if="step.response_data?.design_comparison"
                style="margin-top: 4px; font-size: 12px; color: #8c8c8c"
              >
                设计稿比对结果：{{ step.response_data.design_comparison.overall_verdict || '-' }}
                <template v-if="step.response_data.design_comparison.summary">
                  （{{ step.response_data.design_comparison.summary.passed ?? 0 }} 通过 /
                  {{ step.response_data.design_comparison.summary.warning ?? 0 }} 警告 /
                  {{ step.response_data.design_comparison.summary.failed ?? 0 }} 失败）
                </template>
                <span v-if="step.response_data.design_comparison.error" style="color: #ff4d4f">
                  {{ step.response_data.design_comparison.error }}
                </span>
              </div>
            </div>
          </a-timeline-item>
        </a-timeline>
      </a-spin>
    </a-drawer>
  </div>
</template>

<style lang="less" scoped>
.ui-executions {
  .page-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    margin-bottom: 12px;

    .header-left { display: flex; align-items: center; gap: 12px; }

    .header-icon {
      font-size: 28px;
      color: #13c2c2;
      background: rgba(19, 194, 194, 0.1);
      padding: 10px;
      border-radius: 10px;
    }

    h2 { margin: 0; font-size: 20px; font-weight: 600; }
    .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
  }

  .tab-toolbar {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    margin-bottom: 16px;
  }

  .stat-row { margin-bottom: 16px; }
  .stat-card { border-radius: 8px; }

  .main-card {
    border-radius: 8px;

    .empty-state {
      padding: 60px 0;
      text-align: center;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 16px;
      color: #8c8c8c;
    }
  }

  .task-list {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .task-card {
    display: flex;
    border-radius: 8px;
    border: 1px solid #f0f0f0;
    overflow: hidden;
    cursor: pointer;
    transition: all 0.2s;

    &:hover {
      border-color: #1890ff;
      box-shadow: 0 2px 8px rgba(24, 144, 255, 0.15);
      transform: translateY(-1px);
    }

    .task-status-bar {
      width: 4px;
      flex-shrink: 0;
    }

    .task-body {
      flex: 1;
      display: flex;
      align-items: center;
      padding: 12px 16px;
      gap: 12px;

      .task-main { flex: 1; min-width: 0; }

      .task-prompt {
        font-size: 14px;
        font-weight: 500;
        margin-bottom: 6px;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }

      .task-meta {
        display: flex;
        align-items: center;
        flex-wrap: wrap;
        gap: 10px;

        .status-tag { margin-right: 0; }
        .meta-item { font-size: 12px; color: #8c8c8c; }
      }

      .task-actions { flex-shrink: 0; }
    }
  }

  // 抽屉内容
  .detail-header {
    margin-bottom: 20px;

    .detail-prompt {
      font-size: 16px;
      font-weight: 600;
      margin: 10px 0 6px;
    }

    .detail-url {
      font-size: 12px;
      color: #1890ff;
    }
  }

  .error-alert { margin-bottom: 20px; }

  .steps-section {
    h4 { margin-bottom: 16px; font-size: 15px; }
    .no-steps { padding: 20px 0; }
  }

  .step-item {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 4px;

    .step-target {
      font-size: 13px;
      font-weight: 500;
      color: #1890ff;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      max-width: 300px;
    }
  }

  .step-thought {
    font-size: 12px;
    color: #8c8c8c;
    margin-left: 4px;
    margin-bottom: 6px;
    font-style: italic;
  }

  .step-screenshot img {
    max-width: 100%;
    border-radius: 4px;
    border: 1px solid #f0f0f0;
    margin-top: 6px;
  }

  .video-section {
    margin-top: 20px;
    h4 { margin-bottom: 12px; font-size: 15px; }
  }
}
</style>
