<!--
  UI 执行记录页面
  展示 AI-UI 自动化任务的历史执行记录，支持截图预览和状态过滤
-->
<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'
import {
  HistoryOutlined, EyeOutlined, CheckCircleOutlined, CloseCircleOutlined,
  LoadingOutlined, ClockCircleOutlined, ReloadOutlined,
  RobotOutlined
} from '@ant-design/icons-vue'
import { uiTestApi } from '@/api'
import dayjs from 'dayjs'

// ============ 类型 ============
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

// ============ 状态 ============
const loading = ref(false)
const tasks = ref<UITask[]>([])
const statusFilter = ref<string>('all')
const selectedTask = ref<UITask | null>(null)
const detailDrawerVisible = ref(false)
let pollTimer: any = null

// ============ 计算 ============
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

// ============ 状态工具 ============
const statusConfig: Record<string, { color: string; text: string; icon: any }> = {
  completed: { color: '#52c41a', text: '已完成', icon: CheckCircleOutlined },
  failed: { color: '#ff4d4f', text: '已失败', icon: CloseCircleOutlined },
  in_progress: { color: '#1890ff', text: '执行中', icon: LoadingOutlined },
  pending: { color: '#faad14', text: '等待中', icon: ClockCircleOutlined },
}

function getStatusConfig(status: string) {
  return statusConfig[status] || { color: '#d9d9d9', text: status, icon: ClockCircleOutlined }
}

// ============ 数据加载 ============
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
  // 重新获取完整详情（含步骤）
  try {
    selectedTask.value = await uiTestApi.getTask(task.id)
  } catch { /* use cached */ }
}

// ============ 轮询（仅有运行中任务时启用）============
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

// ============ 生命周期 ============
onMounted(loadTasks)
onUnmounted(stopPoll)

// ============ 辅助 ============
function formatDuration(task: UITask) {
  if (!task.updated_at || !task.created_at) return '-'
  const ms = dayjs(task.updated_at).diff(dayjs(task.created_at))
  if (ms < 1000) return `${ms}ms`
  if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`
  return `${(ms / 60000).toFixed(1)}min`
}
</script>



<template>
  <div class="ui-executions">
    <!-- 头部 -->
    <div class="page-header">
      <div class="header-left">
        <HistoryOutlined class="header-icon" />
        <div>
          <h2>执行记录</h2>
          <p class="header-desc">AI-UI 自动化任务的完整执行历史</p>
        </div>
      </div>
      <a-space>
        <a-select v-model:value="statusFilter" style="width: 130px">
          <a-select-option value="all">全部状态</a-select-option>
          <a-select-option value="completed">已完成</a-select-option>
          <a-select-option value="failed">已失败</a-select-option>
          <a-select-option value="in_progress">执行中</a-select-option>
          <a-select-option value="pending">等待中</a-select-option>
        </a-select>
        <a-button :loading="loading" @click="loadTasks"><ReloadOutlined /> 刷新</a-button>
      </a-space>
    </div>

    <!-- 统计卡片 -->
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

    <!-- 执行列表 -->
    <a-card :loading="loading" class="main-card">
      <div v-if="filteredTasks.length === 0 && !loading" class="empty-state">
        <RobotOutlined style="font-size: 64px; color: #d9d9d9" />
        <p>暂无执行记录，前往「AI 智能驱动」发起测试任务</p>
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

    <!-- 详情抽屉 -->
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

        <!-- 错误信息 -->
        <a-alert
          v-if="selectedTask.error_message"
          type="error"
          :message="selectedTask.error_message"
          class="error-alert"
          show-icon
        />

        <!-- 步骤时间轴 -->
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

        <!-- 视频 -->
        <div v-if="selectedTask.video_path" class="video-section">
          <h4>执行回放</h4>
          <video :src="selectedTask.video_path" controls style="width: 100%; border-radius: 6px" />
        </div>
      </template>
    </a-drawer>
  </div>
</template>

<style lang="less" scoped>
.ui-executions {
  .page-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    margin-bottom: 20px;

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
