<!--
UI 自动化配置页面
-->

<script setup lang="ts">
import { ref } from 'vue'
import { message } from 'ant-design-vue'
import { ToolOutlined, SaveOutlined } from '@ant-design/icons-vue'

const saving = ref(false)
const config = ref({
  browser: 'chromium',
  headless: true,
  slowMo: 0,
  timeout: 30000,
  viewport: { width: 1280, height: 720 },
  screenshotOnFailure: true,
  videoRecording: false,
})

const browsers = [
  { value: 'chromium', label: 'Chromium' },
  { value: 'firefox', label: 'Firefox' },
  { value: 'webkit', label: 'WebKit (Safari)' },
]

async function handleSave() {
  saving.value = true
  try {
    await new Promise(resolve => setTimeout(resolve, 500))
    message.success('保存成功')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="ui-config">
    <div class="page-header">
      <h2><ToolOutlined /> UI 自动化配置</h2>
      <a-button type="primary" :loading="saving" @click="handleSave">
        <SaveOutlined />
        保存配置
      </a-button>
    </div>
    
    <a-card>
      <a-form layout="vertical" style="max-width: 600px">
        <a-form-item label="默认浏览器">
          <a-select v-model:value="config.browser">
            <a-select-option v-for="b in browsers" :key="b.value" :value="b.value">
              {{ b.label }}
            </a-select-option>
          </a-select>
        </a-form-item>
        
        <a-form-item label="无头模式">
          <a-switch v-model:checked="config.headless" />
          <span style="margin-left: 8px; color: #888">{{ config.headless ? '是' : '否' }}</span>
        </a-form-item>
        
        <a-form-item label="慢动作延迟 (ms)">
          <a-slider v-model:value="config.slowMo" :min="0" :max="1000" :step="50" />
        </a-form-item>
        
        <a-form-item label="超时时间 (ms)">
          <a-input-number v-model:value="config.timeout" :min="5000" :max="120000" :step="1000" style="width: 100%" />
        </a-form-item>
        
        <a-row :gutter="16">
          <a-col :span="12">
            <a-form-item label="视口宽度">
              <a-input-number v-model:value="config.viewport.width" :min="320" style="width: 100%" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="视口高度">
              <a-input-number v-model:value="config.viewport.height" :min="480" style="width: 100%" />
            </a-form-item>
          </a-col>
        </a-row>
        
        <a-form-item label="失败时截图">
          <a-switch v-model:checked="config.screenshotOnFailure" />
        </a-form-item>
        
        <a-form-item label="录制视频">
          <a-switch v-model:checked="config.videoRecording" />
        </a-form-item>
      </a-form>
    </a-card>
  </div>
</template>

<style scoped>
.page-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 24px;
}

.page-header h2 {
  margin: 0;
  display: flex;
  align-items: center;
  gap: 8px;
}
</style>
