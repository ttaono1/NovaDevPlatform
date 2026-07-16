<!--
流式控制台日志组件

类似 CI/CD 的日志窗口，黑色背景，自动滚动到底部。
数据源：execution store 中的 logs 数组。

使用方式：
<LogViewer :logs="formattedLogs" :auto-scroll="true" />
-->

<script setup lang="ts">
import { ref, watch, nextTick, onMounted, computed } from 'vue'
import {
  ClearOutlined,
  DownloadOutlined,
  FullscreenOutlined,
  FullscreenExitOutlined,
  PauseCircleOutlined,
  PlayCircleOutlined,
} from '@ant-design/icons-vue'

// ============== Props ==============
const props = withDefaults(defineProps<{
  logs: string[]
  height?: number | string
  autoScroll?: boolean
  showToolbar?: boolean
  title?: string
}>(), {
  height: 400,
  autoScroll: true,
  showToolbar: true,
  title: '执行日志',
})

// ============== Emits ==============
const emit = defineEmits<{
  'clear': []
  'download': []
}>()

// ============== Refs ==============
const logContainerRef = ref<HTMLDivElement>()
const isFullscreen = ref(false)
const isPaused = ref(false)

// ============== Computed ==============
const containerHeight = computed(() => {
  if (isFullscreen.value) return 'calc(100vh - 100px)'
  return typeof props.height === 'number' ? `${props.height}px` : props.height
})

// ============== Methods ==============
function scrollToBottom() {
  if (isPaused.value) return
  
  nextTick(() => {
    if (logContainerRef.value) {
      logContainerRef.value.scrollTop = logContainerRef.value.scrollHeight
    }
  })
}

function handleClear() {
  emit('clear')
}

function handleDownload() {
  const content = props.logs.join('\n')
  const blob = new Blob([content], { type: 'text/plain' })
  const url = URL.createObjectURL(blob)
  
  const a = document.createElement('a')
  a.href = url
  a.download = `execution-log-${Date.now()}.txt`
  a.click()
  
  URL.revokeObjectURL(url)
  emit('download')
}

function toggleFullscreen() {
  isFullscreen.value = !isFullscreen.value
}

function togglePause() {
  isPaused.value = !isPaused.value
  if (!isPaused.value) {
    scrollToBottom()
  }
}

// 根据日志级别返回颜色
function getLogColor(log: string): string {
  if (log.includes('[ERROR]')) return '#ff4d4f'
  if (log.includes('[WARN]')) return '#faad14'
  if (log.includes('[DEBUG]')) return '#8c8c8c'
  if (log.includes('成功') || log.includes('passed') || log.includes('PASSED')) return '#52c41a'
  if (log.includes('失败') || log.includes('failed') || log.includes('FAILED')) return '#ff4d4f'
  return '#d9d9d9'
}

// ============== Watch ==============
watch(() => props.logs.length, () => {
  if (props.autoScroll) {
    scrollToBottom()
  }
})

onMounted(() => {
  scrollToBottom()
})

// 暴露方法
defineExpose({
  scrollToBottom,
})
</script>

<template>
  <div 
    class="log-viewer" 
    :class="{ 'fullscreen': isFullscreen }"
  >
    <!-- 工具栏 -->
    <div v-if="showToolbar" class="toolbar">
      <span class="title">{{ title }}</span>
      <span class="log-count">{{ logs.length }} 条日志</span>
      
      <div class="toolbar-actions">
        <a-tooltip :title="isPaused ? '继续滚动' : '暂停滚动'">
          <a-button type="text" size="small" @click="togglePause">
            <PlayCircleOutlined v-if="isPaused" />
            <PauseCircleOutlined v-else />
          </a-button>
        </a-tooltip>
        
        <a-tooltip title="清空日志">
          <a-button type="text" size="small" @click="handleClear">
            <ClearOutlined />
          </a-button>
        </a-tooltip>
        
        <a-tooltip title="下载日志">
          <a-button type="text" size="small" @click="handleDownload">
            <DownloadOutlined />
          </a-button>
        </a-tooltip>
        
        <a-tooltip :title="isFullscreen ? '退出全屏' : '全屏'">
          <a-button type="text" size="small" @click="toggleFullscreen">
            <FullscreenExitOutlined v-if="isFullscreen" />
            <FullscreenOutlined v-else />
          </a-button>
        </a-tooltip>
      </div>
    </div>
    
    <!-- 日志内容 -->
    <div 
      ref="logContainerRef" 
      class="log-container"
      :style="{ height: containerHeight }"
    >
      <div 
        v-for="(log, index) in logs" 
        :key="index" 
        class="log-line"
        :style="{ color: getLogColor(log) }"
      >
        <span class="line-number">{{ index + 1 }}</span>
        <span class="line-content">{{ log }}</span>
      </div>
      
      <!-- 空状态 -->
      <div v-if="logs.length === 0" class="empty-state">
        <p>暂无日志</p>
        <p class="hint">等待执行开始...</p>
      </div>
    </div>
  </div>
</template>

<style lang="less" scoped>
.log-viewer {
  background: #0d0d0d;
  border: 1px solid #303030;
  border-radius: 8px;
  overflow: hidden;
  
  &.fullscreen {
    position: fixed;
    top: 50px;
    left: 50px;
    right: 50px;
    bottom: 50px;
    z-index: 1000;
    border-radius: 12px;
    box-shadow: 0 8px 32px rgba(0, 0, 0, 0.5);
  }
}

.toolbar {
  display: flex;
  align-items: center;
  padding: 8px 16px;
  background: #1a1a1a;
  border-bottom: 1px solid #303030;
  
  .title {
    font-weight: 500;
    color: #fff;
    margin-right: 12px;
  }
  
  .log-count {
    font-size: 12px;
    color: #8c8c8c;
    flex: 1;
  }
  
  .toolbar-actions {
    display: flex;
    gap: 4px;
    
    :deep(.ant-btn) {
      color: #8c8c8c;
      
      &:hover {
        color: #fff;
        background: rgba(255, 255, 255, 0.1);
      }
    }
  }
}

.log-container {
  overflow-y: auto;
  padding: 12px 0;
  font-family: 'JetBrains Mono', 'Fira Code', 'Consolas', monospace;
  font-size: 13px;
  line-height: 1.6;
}

.log-line {
  display: flex;
  padding: 2px 16px;
  
  &:hover {
    background: rgba(255, 255, 255, 0.05);
  }
  
  .line-number {
    flex-shrink: 0;
    width: 40px;
    text-align: right;
    margin-right: 16px;
    color: #595959;
    user-select: none;
  }
  
  .line-content {
    flex: 1;
    white-space: pre-wrap;
    word-break: break-all;
  }
}

.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  height: 200px;
  color: #595959;
  
  .hint {
    font-size: 12px;
    margin-top: 8px;
  }
}
</style>
