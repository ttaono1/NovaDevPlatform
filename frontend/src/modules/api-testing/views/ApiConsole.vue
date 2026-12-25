<!--
接口执行控制台页面
-->

<script setup lang="ts">
import { ref } from 'vue'
import { useExecutionStore } from '@/stores/execution'
import LogViewer from '@/components/console/LogViewer.vue'
import { PlayCircleOutlined, ClearOutlined } from '@ant-design/icons-vue'

const executionStore = useExecutionStore()
const selectedScenario = ref<string>()

const scenarios = [
  { id: '1', name: '用户登录流程' },
  { id: '2', name: '订单创建流程' },
  { id: '3', name: '支付回调验证' },
]

async function handleRun() {
  if (!selectedScenario.value) return
  // TODO: 执行场景
}
</script>

<template>
  <div class="api-console">
    <div class="page-header">
      <h2><PlayCircleOutlined /> 执行控制台</h2>
    </div>
    
    <div class="console-layout">
      <div class="control-bar">
        <a-select
          v-model:value="selectedScenario"
          placeholder="选择要执行的场景"
          style="width: 300px"
        >
          <a-select-option v-for="s in scenarios" :key="s.id" :value="s.id">
            {{ s.name }}
          </a-select-option>
        </a-select>
        
        <a-space>
          <a-button type="primary" :disabled="!selectedScenario" @click="handleRun">
            <PlayCircleOutlined />
            执行
          </a-button>
          <a-button @click="executionStore.clearLogs">
            <ClearOutlined />
            清空日志
          </a-button>
        </a-space>
      </div>
      
      <div class="log-area">
        <LogViewer
          :logs="executionStore.formattedLogs"
          height="100%"
          title="实时日志"
        />
      </div>
    </div>
  </div>
</template>

<style lang="less" scoped>
.api-console {
  display: flex;
  flex-direction: column;
  height: 100%;
}

.page-header {
  margin-bottom: 16px;
  
  h2 {
    margin: 0;
    display: flex;
    align-items: center;
    gap: 8px;
  }
}

.console-layout {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-height: 0;
}

.control-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.log-area {
  flex: 1;
  min-height: 0;
}
</style>
