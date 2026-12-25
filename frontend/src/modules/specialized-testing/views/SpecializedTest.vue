<!--
专项测试页面

集成 api-test 工程里已经跑通的 SSE 流式压测 / 离线 ASR 压测（含 E2EE 端到端加解密）能力。
压测核心逻辑（Runner/E2EE/签名）移植自 api-test/，本页面只是新写的 Vue UI。
-->

<template>
  <div class="specialized-test-page">
    <div class="page-header">
      <div class="header-title">
        <ThunderboltOutlined class="h-icon" />
        <div>
          <h2>专项测试</h2>
          <p class="subtitle">SSE 流式压测 / 离线 ASR 压测，均支持 E2EE 端到端加解密</p>
        </div>
      </div>
      <div class="header-actions">
        <a-button type="primary" ghost @click="specModalOpen = true">
          <template #icon><SettingOutlined /></template>
          接口配置 (JSON)
        </a-button>
      </div>
    </div>

    <a-tabs v-model:activeKey="activeKey">
      <a-tab-pane key="sse" tab="SSE 流式压测">
        <SseStressPanel />
      </a-tab-pane>
      <a-tab-pane key="asr" tab="ASR 转写">
        <AsrStressPanel />
      </a-tab-pane>
      <a-tab-pane key="history" tab="历史记录">
        <HistoryPanel />
      </a-tab-pane>
    </a-tabs>

    <SpecConfigModal v-model:open="specModalOpen" />
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { ThunderboltOutlined, SettingOutlined } from '@ant-design/icons-vue'
import SseStressPanel from './SseStressPanel.vue'
import AsrStressPanel from './AsrStressPanel.vue'
import HistoryPanel from './HistoryPanel.vue'
import SpecConfigModal from './SpecConfigModal.vue'

const activeKey = ref('sse')
const specModalOpen = ref(false)
</script>

<style scoped>
/* 外层 .content 是 MainLayout.vue 里 overflow:hidden 的 flex 容器（display:flex;
   flex-direction:column），本页面组件是它唯一的直接 flex 子项（router-view 外面
   套的是 <transition>，不产生额外 DOM）。之前这里用 height: calc(100vh - 100px)
   这种固定像素估算，页面内容一多（证书变量/折叠面板/下载按钮等）就比实际可用高度
   差了一截，被 .content 的 overflow:hidden 硬裁掉最下面一截，还跟窗口是否最大化
   无关（固定像素差值不会因为视口变大就消失）。改成 flex:1 + min-height:0 让它按
   flex 布局精确撑满 .content 剩余空间，不用猜任何像素数字。 */
.specialized-test-page {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.page-header {
  flex-shrink: 0;
  margin-bottom: 16px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.header-title {
  display: flex;
  align-items: center;
  gap: 12px;
}
.h-icon {
  font-size: 24px;
  color: #1677ff;
}
.header-title h2 {
  margin: 0;
  color: rgba(255, 255, 255, 0.9);
}
.subtitle {
  margin: 0;
  color: rgba(255, 255, 255, 0.65);
  font-size: 13px;
}

:deep(.ant-tabs) {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
:deep(.ant-tabs-nav) {
  flex-shrink: 0;
}
:deep(.ant-tabs-content-holder) {
  flex: 1;
  min-height: 0;
}
:deep(.ant-tabs-content) {
  height: 100%;
}
:deep(.ant-tabs-tabpane) {
  height: 100%;
  overflow-y: auto;
  overflow-x: hidden;
  padding-right: 8px;
  padding-bottom: 24px;
  scrollbar-gutter: stable;
}
</style>
