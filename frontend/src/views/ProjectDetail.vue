<!--
项目详情页面

包含：
- 用例编辑器 (StepEditor)
- 流式日志控制台 (LogViewer)
- 保存/运行按钮
-->

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'
import { useRoute } from 'vue-router'
import { message } from 'ant-design-vue'
import { useProjectStore } from '@/stores/project'
import { useExecutionStore } from '@/stores/execution'
import { executionApi } from '@/api'
import StepEditor from '@/components/case/StepEditor.vue'
import LogViewer from '@/components/console/LogViewer.vue'
import type { TestStep, TestScenario } from '@/types'
import { StepType } from '@/types'
import {
  SaveOutlined,
  PlayCircleOutlined,
  StopOutlined,
  ReloadOutlined,
  SettingOutlined,
} from '@ant-design/icons-vue'

const route = useRoute()
const projectStore = useProjectStore()
const executionStore = useExecutionStore()

// ============== State ==============
const loading = ref(false)
const saving = ref(false)
const running = ref(false)

const scenario = ref<TestScenario | null>(null)
const steps = ref<TestStep[]>([])

const projectId = computed(() => route.params.id as string)

// ============== Lifecycle ==============
onMounted(async () => {
  await loadProject()
  await loadScenario()
})

onUnmounted(() => {
  // 断开 WebSocket
  executionStore.disconnect()
})

// ============== Methods ==============
async function loadProject() {
  if (projectId.value) {
    await projectStore.fetchProject(projectId.value)
  }
}

async function loadScenario() {
  // 这里简化处理，实际应该从路由或选择器获取 scenario_id
  // 暂时使用 mock 数据
  loading.value = true
  
  try {
    // TODO: 从 API 加载场景
    // const response = await scenarioApi.get(scenarioId)
    // scenario.value = response.data
    // steps.value = response.data.steps
    
    // Mock 数据
    scenario.value = {
      id: 'mock-scenario-1',
      suite_id: 'mock-suite-1',
      name: '登录流程测试',
      description: '测试用户登录功能',
      status: 'active',
      timeout_seconds: 60,
      retry_count: 0,
      steps: [],
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    }
    
    steps.value = [
      {
        id: 'step-1',
        scenario_id: 'mock-scenario-1',
        name: '发送登录请求',
        step_type: StepType.HTTP,
        step_config: {
          method: 'POST',
          url: '/api/auth/login',
          headers: { 'Content-Type': 'application/json' },
          body: { username: 'admin', password: '123456' },
        },
        order_index: 0,
        enabled: true,
        extractors: [
          { name: 'token', source: 'body', path: '$.data.token', type: 'jsonpath' }
        ],
        assertions: [
          { type: 'status_code', expected: 200 }
        ],
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      },
      {
        id: 'step-2',
        scenario_id: 'mock-scenario-1',
        name: '获取用户信息',
        step_type: StepType.HTTP,
        step_config: {
          method: 'GET',
          url: '/api/users/me',
          headers: { 'Authorization': 'Bearer {{token}}' },
        },
        order_index: 1,
        enabled: true,
        extractors: [],
        assertions: [
          { type: 'status_code', expected: 200 },
          { type: 'jsonpath', path: '$.data.username', expected: 'admin' }
        ],
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      },
    ]
  } catch (e: any) {
    message.error('加载场景失败: ' + e.message)
  } finally {
    loading.value = false
  }
}

async function handleSave() {
  if (!scenario.value) return
  
  saving.value = true
  
  try {
    // 更新步骤的 order_index
    steps.value.forEach((step, index) => {
      step.order_index = index
    })
    
    // TODO: 调用 API 保存
    // await caseApi.updateSteps(scenario.value.id, steps.value)
    
    // 模拟保存
    await new Promise(resolve => setTimeout(resolve, 500))
    
    message.success('保存成功')
  } catch (e: any) {
    message.error('保存失败: ' + e.message)
  } finally {
    saving.value = false
  }
}

async function handleRun() {
  if (!scenario.value) return
  
  running.value = true
  executionStore.clearLogs()
  
  try {
    // 1. 调用后端 API 启动执行
    const response = await executionApi.start(scenario.value.id, undefined, undefined, {})
    
    const executionId = response.data.execution_id
    
    // 2. 连接 WebSocket 接收日志
    executionStore.connect(executionId)
    
    message.success('执行已启动')
  } catch (e: any) {
    message.error('启动执行失败: ' + e.message)
    running.value = false
  }
}

async function handleStop() {
  if (!executionStore.executionId) return
  
  try {
    await executionApi.stop(executionStore.executionId)
    message.info('已发送停止请求')
  } catch (e: any) {
    message.error('停止失败: ' + e.message)
  }
}

// 监听执行状态
watch(() => executionStore.isCompleted, (completed) => {
  if (completed) {
    running.value = false
    
    if (executionStore.status === 'passed') {
      message.success('执行完成 ✓')
    } else if (executionStore.status === 'failed') {
      message.error('执行失败 ✗')
    } else if (executionStore.status === 'cancelled') {
      message.info('执行已取消')
    }
  }
})
</script>

<template>
  <div class="project-detail">
    <!-- 页面头部 -->
    <div class="page-header">
      <div class="header-left">
        <h1>{{ projectStore.currentProject?.name || '项目详情' }}</h1>
        <a-tag v-if="scenario" color="blue">{{ scenario.name }}</a-tag>
      </div>
      
      <div class="header-actions">
        <a-space>
          <a-button @click="loadScenario" :loading="loading">
            <ReloadOutlined />
            刷新
          </a-button>
          
          <a-button type="primary" ghost @click="handleSave" :loading="saving">
            <SaveOutlined />
            保存
          </a-button>
          
          <a-button 
            v-if="!running" 
            type="primary" 
            @click="handleRun"
          >
            <PlayCircleOutlined />
            运行
          </a-button>
          
          <a-button 
            v-else 
            danger 
            @click="handleStop"
          >
            <StopOutlined />
            停止
          </a-button>
          
          <a-button>
            <SettingOutlined />
            设置
          </a-button>
        </a-space>
      </div>
    </div>
    
    <!-- 主内容区 -->
    <div class="content-wrapper">
      <!-- 左侧：用例编辑器 -->
      <div class="editor-panel">
        <a-spin :spinning="loading">
          <StepEditor v-model:steps="steps" />
        </a-spin>
      </div>
      
      <!-- 右侧：日志控制台 -->
      <div class="console-panel">
        <LogViewer 
          :logs="executionStore.formattedLogs"
          :height="'100%'"
          title="执行日志"
          @clear="executionStore.clearLogs"
        />
        
        <!-- 执行状态指示器 -->
        <div class="status-bar">
          <div class="status-item">
            <span class="label">状态：</span>
            <a-tag :color="getStatusColor(executionStore.status)">
              {{ getStatusText(executionStore.status) }}
            </a-tag>
          </div>
          
          <div class="status-item">
            <span class="label">WebSocket：</span>
            <a-badge 
              :status="executionStore.wsConnected ? 'success' : 'default'" 
              :text="executionStore.wsConnected ? '已连接' : '未连接'" 
            />
          </div>
          
          <div class="status-item">
            <span class="label">日志：</span>
            <span>{{ executionStore.logCount }} 条</span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script lang="ts">
// 辅助函数
function getStatusColor(status: string): string {
  const colors: Record<string, string> = {
    pending: 'default',
    running: 'processing',
    passed: 'success',
    failed: 'error',
    cancelled: 'warning',
    error: 'error',
  }
  return colors[status] || 'default'
}

function getStatusText(status: string): string {
  const texts: Record<string, string> = {
    pending: '等待中',
    running: '执行中',
    passed: '通过',
    failed: '失败',
    cancelled: '已取消',
    error: '错误',
  }
  return texts[status] || status
}
</script>

<style lang="less" scoped>
.project-detail {
  display: flex;
  flex-direction: column;
  height: 100%;
}

.page-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 24px;
  
  .header-left {
    display: flex;
    align-items: center;
    gap: 12px;
    
    h1 {
      margin: 0;
      font-size: 20px;
      font-weight: 600;
    }
  }
}

.content-wrapper {
  display: flex;
  gap: 24px;
  flex: 1;
  min-height: 0;
}

.editor-panel {
  flex: 1;
  min-width: 0;
  background: #1f1f1f;
  border-radius: 8px;
  overflow: hidden;
}

.console-panel {
  width: 450px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.status-bar {
  display: flex;
  align-items: center;
  gap: 24px;
  padding: 12px 16px;
  background: #1f1f1f;
  border-radius: 8px;
  
  .status-item {
    display: flex;
    align-items: center;
    gap: 8px;
    
    .label {
      color: #8c8c8c;
      font-size: 12px;
    }
  }
}
</style>
