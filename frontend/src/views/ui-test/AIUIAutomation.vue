<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { 
  ThunderboltOutlined, 
  SendOutlined, 
  HistoryOutlined, 
  LoadingOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  PlayCircleOutlined,
  EyeOutlined,
  GlobalOutlined,
  RightOutlined
} from '@ant-design/icons-vue'
import { uiTestApi, settingsApi } from '@/api'
import { message } from 'ant-design-vue'
import dayjs from 'dayjs'

// ============ 状态管理 ============
const prompt = ref('')
const startUrl = ref('https://www.google.com')
const loading = ref(false)
const tasks = ref<any[]>([])
const selectedTask = ref<any>(null)
const selectedSteps = ref<any[]>([])
// const refreshing = ref(false)
let timer: any = null

// ============ AI 配置选择 ============
const aiModels = ref<any[]>([])
const uiPrompts = ref<any[]>([])
const selectedModelId = ref<string | undefined>(undefined)
const selectedPromptId = ref<string | undefined>(undefined)

async function fetchConfigs() {
  try {
    const models = await settingsApi.listAiModels()
    aiModels.value = models
    // 默认选择设置中的默认 UI 自动化模型
    const defaultModel = models.find((m: any) => m.is_default_ui_automation)
    if (defaultModel) selectedModelId.value = defaultModel.id
    else {
      // 降级：默认选择第一个
      if (models.length > 0) selectedModelId.value = models[0].id
    }

    const prompts = await settingsApi.listPrompts()
    uiPrompts.value = prompts.filter((p: any) => p.type === 'ui_automation')
    // 默认选择默认提示词
    const defaultPrompt = uiPrompts.value.find((p: any) => p.is_default)
    if (defaultPrompt) selectedPromptId.value = defaultPrompt.id
    else {
        if (uiPrompts.value.length > 0) selectedPromptId.value = uiPrompts.value[0].id
    }
  } catch (e) {
    console.error('加载配配置失败:', e)
  }
}

// ============ 数据加载 ============
async function fetchTasks() {
  try {
    const data = await uiTestApi.listTasks()
    tasks.value = data
    if (!selectedTask.value && data.length > 0) {
      selectTask(data[0])
    }
  } catch (e: any) {
    console.error('加载任务失败:', e)
  }
}

async function selectTask(task: any) {
  selectedTask.value = task
  await fetchTaskDetails(task.id)
}

async function fetchTaskDetails(taskId: string) {
  try {
    const data = await uiTestApi.getTask(taskId)
    selectedTask.value = data
    selectedSteps.value = data.steps || []
    
    // 如果任务正在运行，开启轮询
    if (data.status === 'in_progress' || data.status === 'pending') {
      startPolling()
    } else {
      stopPolling()
    }
  } catch (e: any) {
    console.error('加载任务详情失败:', e)
  }
}

function startPolling() {
  if (timer) return
  timer = setInterval(() => {
    if (selectedTask.value) {
      fetchTaskDetails(selectedTask.value.id)
    }
    fetchTasks()
  }, 3000)
}

function stopPolling() {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

// ============ 交互逻辑 ============
async function handleStart() {
  if (!prompt.value) {
    message.warning('请输入测试指令')
    return
  }
  
  loading.value = true
  try {
    const res = await uiTestApi.createTask({
      prompt: prompt.value,
      start_url: startUrl.value,
      model_id: selectedModelId.value,
      prompt_id: selectedPromptId.value
    })
    message.success('任务已提交')
    prompt.value = ''
    await fetchTasks()
    if (res.id) {
       const newTask = tasks.value.find(t => t.id === res.id)
       if (newTask) selectTask(newTask)
    }
  } catch (e: any) {
    message.error('提交失败: ' + e.message)
  } finally {
    loading.value = false
  }
}

function getStatusColor(status: string) {
  switch (status) {
    case 'completed': return '#52c41a'
    case 'failed': return '#ff4d4f'
    case 'in_progress': return '#1890ff'
    default: return '#8c8c8c'
  }
}

function getStatusText(status: string) {
  switch (status) {
    case 'completed': return '已完成'
    case 'failed': return '已失败'
    case 'in_progress': return '执行中'
    case 'pending': return '等待中'
    default: return status
  }
}

onMounted(() => {
  fetchTasks()
  fetchConfigs()
})

onUnmounted(() => {
  stopPolling()
})

const activeStepIndex = ref(0)
</script>

<template>
  <div class="ai-ui-automation">
    <!-- 顶部输入区 -->
    <div class="command-center shadow-premium">
      <div class="config-row">
        <div class="config-item">
          <span class="label">AI 模型:</span>
          <a-select v-model:value="selectedModelId" placeholder="选择 AI 模型" style="width: 180px">
            <a-select-option v-for="m in aiModels" :key="m.id" :value="m.id">
              {{ m.name }}
            </a-select-option>
          </a-select>
        </div>
        <div class="config-item">
          <span class="label">提示词策略:</span>
          <a-select v-model:value="selectedPromptId" placeholder="选择提示词" style="width: 180px">
            <a-select-option v-for="p in uiPrompts" :key="p.id" :value="p.id">
              {{ p.name }}
            </a-select-option>
          </a-select>
        </div>
      </div>
      <div class="input-group">
        <div class="url-input">
          <GlobalOutlined class="icon" />
          <a-input v-model:value="startUrl" placeholder="起始 URL" variant="borderless" />
        </div>
        <div class="prompt-input">
          <ThunderboltOutlined class="icon" />
          <a-textarea 
            v-model:value="prompt" 
            placeholder="输入自然语言指令，例如：'打开百度，搜索 AI-TestOps，并点击第一个搜索结果'" 
            :auto-size="{ minRows: 1, maxRows: 3 }"
            variant="borderless"
            @pressEnter.prevent="handleStart"
          />
        </div>
        <a-button type="primary" class="start-btn" :loading="loading" @click="handleStart">
          <template #icon><SendOutlined /></template>
          发送指令
        </a-button>
      </div>
    </div>

    <div class="main-content">
      <!-- 左侧：任务历史 -->
      <div class="history-panel shadow-premium">
        <div class="panel-header">
          <HistoryOutlined />
          <span>执行历史</span>
        </div>
        <div class="task-list">
          <div 
            v-for="task in tasks" 
            :key="task.id" 
            class="task-item" 
            :class="{ active: selectedTask?.id === task.id }"
            @click="selectTask(task)"
          >
            <div class="task-info">
              <div class="task-prompt">{{ task.prompt }}</div>
              <div class="task-meta">
                <span class="status-dot" :style="{ backgroundColor: getStatusColor(task.status) }"></span>
                <span class="status-text">{{ getStatusText(task.status) }}</span>
                <span class="time">{{ dayjs(task.created_at).format('MM-DD HH:mm') }}</span>
              </div>
            </div>
            <RightOutlined class="arrow" />
          </div>
        </div>
      </div>

      <!-- 右侧：执行记录/监控 -->
      <div class="monitor-panel shadow-premium">
        <template v-if="selectedTask">
          <div class="panel-header">
            <EyeOutlined />
            <span>执行详情 - {{ selectedTask.prompt }}</span>
            <div class="header-actions">
              <a-tag :color="getStatusColor(selectedTask.status)">{{ getStatusText(selectedTask.status) }}</a-tag>
            </div>
          </div>

          <div class="monitor-layout">
            <!-- 步骤流 -->
            <div class="steps-flow">
              <div v-if="selectedSteps.length === 0" class="no-steps">
                <a-empty description="暂无执行轨迹" />
              </div>
              <div v-else class="steps-timeline">
                <div 
                  v-for="(step, idx) in selectedSteps" 
                  :key="step.id" 
                  class="step-item"
                  :class="{ active: activeStepIndex === idx }"
                  @click="activeStepIndex = idx"
                >
                  <div class="step-num">{{ step.sequence }}</div>
                  <div class="step-content">
                    <div class="step-action">
                      <a-tag color="blue">{{ step.action.toUpperCase() }}</a-tag>
                      <span class="target">{{ step.target }}</span>
                    </div>
                    <div class="step-desc">{{ step.description }}</div>
                  </div>
                  <div class="step-status">
                    <CheckCircleOutlined v-if="step.status === 'success'" style="color: #52c41a" />
                    <CloseCircleOutlined v-else style="color: #ff4d4f" />
                  </div>
                </div>
              </div>
            </div>

            <!-- 视图预览 (截图/视频) -->
            <div class="view-viewer">
              <div class="viewer-container">
                <template v-if="selectedTask.status === 'completed' && selectedTask.video_path">
                   <video :src="selectedTask.video_path" controls autoplay class="main-view"></video>
                </template>
                <template v-else-if="selectedSteps[activeStepIndex]?.screenshot_path">
                   <img :src="selectedSteps[activeStepIndex].screenshot_path" class="main-view" />
                </template>
                <div v-else-if="selectedTask.status === 'in_progress'" class="running-placeholder">
                  <LoadingOutlined style="font-size: 48px; color: #1890ff" />
                  <p>AI 正在操作浏览器...</p>
                </div>
                <a-empty v-else description="暂无预览视图" />
              </div>
              
              <div v-if="selectedTask.error_message" class="error-msg">
                 <CloseCircleOutlined /> 错误原因: {{ selectedTask.error_message }}
              </div>
            </div>
          </div>
        </template>
        <div v-else class="empty-monitor">
          <PlayCircleOutlined style="font-size: 64px; color: rgba(255,255,255,0.1)" />
          <p>请选择或发起一个测试任务</p>
        </div>
      </div>
    </div>
  </div>
</template>

<style lang="less" scoped>
.ai-ui-automation {
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: 20px;
  background: #0f0f0f;
  color: #e0e0e0;
  padding: 10px;

  .shadow-premium {
    background: rgba(255, 255, 255, 0.03);
    backdrop-filter: blur(10px);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 12px;
    box-shadow: 0 8px 32px rgba(0, 0, 0, 0.3);
  }

  .command-center {
    padding: 20px;
    display: flex;
    flex-direction: column;
    gap: 15px;

    .config-row {
      display: flex;
      gap: 30px;
      margin-bottom: 5px;
      padding-left: 20px;

      .config-item {
        display: flex;
        align-items: center;
        gap: 10px;

        .label {
          font-size: 13px;
          color: rgba(255, 255, 255, 0.45);
        }
      }
    }
    
    .input-group {
      display: flex;
      align-items: center;
      gap: 15px;
      background: rgba(0, 0, 0, 0.2);
      padding: 10px 20px;
      border-radius: 30px;
      border: 1px solid rgba(24, 144, 255, 0.3);
      transition: all 0.3s;

      &:focus-within {
        border-color: #1890ff;
        box-shadow: 0 0 15px rgba(24, 144, 255, 0.2);
      }

      .url-input {
        display: flex;
        align-items: center;
        width: 250px;
        border-right: 1px solid rgba(255, 255, 255, 0.1);
        padding-right: 15px;
        
        .icon { color: #1890ff; margin-right: 10px; }
      }

      .prompt-input {
        flex: 1;
        display: flex;
        align-items: center;
        
        .icon { color: #52c41a; margin-right: 10px; }
      }

      .start-btn {
        border-radius: 20px;
        height: 40px;
        padding: 0 25px;
        font-weight: 600;
        background: linear-gradient(135deg, #1890ff, #722ed1);
        border: none;
        
        &:hover {
          transform: translateY(-2px);
          box-shadow: 0 4px 12px rgba(24, 144, 255, 0.4);
        }
      }
    }
  }

  .main-content {
    flex: 1;
    display: flex;
    gap: 20px;
    min-height: 0;

    .panel-header {
      padding: 15px 20px;
      border-bottom: 1px solid rgba(255, 255, 255, 0.08);
      display: flex;
      align-items: center;
      gap: 10px;
      font-weight: 600;
      font-size: 16px;
      color: #fff;

      .header-actions {
        margin-left: auto;
      }
    }

    .history-panel {
      width: 320px;
      display: flex;
      flex-direction: column;

      .task-list {
        flex: 1;
        overflow-y: auto;
        padding: 10px;
        display: flex;
        flex-direction: column;
        gap: 10px;

        .task-item {
          padding: 12px 15px;
          border-radius: 8px;
          cursor: pointer;
          transition: all 0.2s;
          display: flex;
          align-items: center;
          border: 1px solid transparent;

          &:hover {
            background: rgba(255, 255, 255, 0.05);
          }

          &.active {
            background: rgba(24, 144, 255, 0.1);
            border-color: rgba(24, 144, 255, 0.3);
            
            .arrow { color: #1890ff; }
          }

          .task-info {
            flex: 1;
            min-width: 0;

            .task-prompt {
              font-weight: 500;
              margin-bottom: 5px;
              white-space: nowrap;
              overflow: hidden;
              text-overflow: ellipsis;
            }

            .task-meta {
              display: flex;
              align-items: center;
              gap: 8px;
              font-size: 12px;
              color: rgba(255, 255, 255, 0.45);

              .status-dot {
                width: 6px;
                height: 6px;
                border-radius: 50%;
              }
            }
          }

          .arrow {
            color: rgba(255, 255, 255, 0.2);
            font-size: 12px;
          }
        }
      }
    }

    .monitor-panel {
      flex: 1;
      display: flex;
      flex-direction: column;
      position: relative;

      .monitor-layout {
        flex: 1;
        display: flex;
        min-height: 0;
      }

      .steps-flow {
        width: 350px;
        border-right: 1px solid rgba(255, 255, 255, 0.08);
        overflow-y: auto;
        padding: 15px;

        .steps-timeline {
          display: flex;
          flex-direction: column;
          gap: 12px;

          .step-item {
            display: flex;
            gap: 12px;
            padding: 12px;
            border-radius: 8px;
            background: rgba(255, 255, 255, 0.02);
            border: 1px solid transparent;
            cursor: pointer;
            transition: all 0.2s;

            &:hover { background: rgba(255, 255, 255, 0.05); }
            &.active {
              background: rgba(24, 144, 255, 0.05);
              border-color: rgba(24, 144, 255, 0.2);
            }

            .step-num {
              width: 24px;
              height: 24px;
              background: #333;
              border-radius: 50%;
              display: flex;
              align-items: center;
              justify-content: center;
              font-size: 12px;
              font-weight: bold;
              flex-shrink: 0;
            }

            .step-content {
              flex: 1;
              min-width: 0;

              .step-action {
                margin-bottom: 4px;
                display: flex;
                align-items: center;
                gap: 8px;
                
                .target {
                   color: #1890ff;
                   font-weight: 500;
                   white-space: nowrap;
                   overflow: hidden;
                   text-overflow: ellipsis;
                }
              }

              .step-desc {
                font-size: 13px;
                color: rgba(255, 255, 255, 0.45);
                line-height: 1.4;
              }
            }
          }
        }
      }

      .view-viewer {
        flex: 1;
        padding: 20px;
        display: flex;
        flex-direction: column;
        gap: 15px;
        background: rgba(0, 0, 0, 0.2);

        .viewer-container {
          flex: 1;
          background: #000;
          border-radius: 8px;
          overflow: hidden;
          display: flex;
          align-items: center;
          justify-content: center;
          border: 1px solid rgba(255, 255, 255, 0.1);
          box-shadow: inset 0 0 20px rgba(0, 0, 0, 0.5);

          .main-view {
            max-width: 100%;
            max-height: 100%;
            object-fit: contain;
          }

          .running-placeholder {
            text-align: center;
            color: rgba(255, 255, 255, 0.45);
            display: flex;
            flex-direction: column;
            gap: 15px;
          }
        }

        .error-msg {
          padding: 12px 15px;
          background: rgba(255, 77, 79, 0.1);
          border: 1px solid rgba(255, 77, 79, 0.3);
          border-radius: 6px;
          color: #ff4d4f;
          font-size: 13px;
        }
      }

      .empty-monitor {
        flex: 1;
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        gap: 20px;
        color: rgba(255, 255, 255, 0.2);
        font-size: 18px;
      }
    }
  }
}

// 动画
.fade-enter-active, .fade-leave-active { transition: opacity 0.3s; }
.fade-enter-from, .fade-leave-to { opacity: 0; }

::-webkit-scrollbar {
  width: 6px;
}
::-webkit-scrollbar-thumb {
  background: rgba(255, 255, 255, 0.1);
  border-radius: 3px;
}
</style>
