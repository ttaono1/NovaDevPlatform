<!--
接口测试 - 测试套件管理

功能：
- 测试套件（用例集合）管理
- 套件内勾选接口测试用例
- 标记单次或永久执行
- 执行套件
-->

<script setup lang="ts">
import { ref } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  BlockOutlined,
  PlusOutlined,
  PlayCircleOutlined,
  EditOutlined,
  DeleteOutlined,
  ClockCircleOutlined,
} from '@ant-design/icons-vue'

interface TestSuite {
  id: string
  name: string
  description: string
  caseCount: number
  runMode: 'once' | 'always'
  lastRun: string | null
  lastStatus: 'passed' | 'failed' | null
  createdAt: string
}

const suites = ref<TestSuite[]>([
  { id: 's1', name: '用户注册流程', description: '覆盖用户注册完整流程，包含正常和异常路径', caseCount: 6, runMode: 'always', lastRun: '2024-01-16 14:30', lastStatus: 'passed', createdAt: '2024-01-10' },
  { id: 's2', name: '订单创建冒烟测试', description: '订单创建核心流程冒烟测试', caseCount: 4, runMode: 'always', lastRun: '2024-01-16 10:00', lastStatus: 'failed', createdAt: '2024-01-11' },
  { id: 's3', name: '支付回调一次性验证', description: '支付服务回调接口验证（仅执行一次）', caseCount: 3, runMode: 'once', lastRun: null, lastStatus: null, createdAt: '2024-01-15' },
  { id: 's4', name: '全量回归测试', description: '所有接口的完整回归测试套件', caseCount: 28, runMode: 'always', lastRun: '2024-01-15 22:00', lastStatus: 'passed', createdAt: '2024-01-05' },
])

const modalVisible = ref(false)
const isCreating = ref(false)
const editForm = ref({ name: '', description: '', runMode: 'always' as 'once' | 'always' })

function handleCreate() {
  isCreating.value = true
  editForm.value = { name: '', description: '', runMode: 'always' }
  modalVisible.value = true
}

function handleEdit(suite: TestSuite) {
  isCreating.value = false
  editForm.value = { name: suite.name, description: suite.description, runMode: suite.runMode }
  modalVisible.value = true
}

function handleSave() {
  if (!editForm.value.name.trim()) { message.warning('请输入套件名称'); return }
  if (isCreating.value) {
    suites.value.push({ id: 's' + Date.now(), name: editForm.value.name, description: editForm.value.description, caseCount: 0, runMode: editForm.value.runMode, lastRun: null, lastStatus: null, createdAt: new Date().toISOString().split('T')[0] })
    message.success('套件创建成功')
  } else {
    message.success('套件更新成功')
  }
  modalVisible.value = false
}

function handleDelete(suite: TestSuite) {
  Modal.confirm({
    title: '删除套件', content: `确定删除「${suite.name}」？`, okType: 'danger',
    onOk() { suites.value = suites.value.filter(s => s.id !== suite.id); message.success('删除成功') },
  })
}

function handleRun(suite: TestSuite) {
  message.success(`套件「${suite.name}」已开始执行`)
}
</script>

<template>
  <div class="api-suites">
    <div class="page-header">
      <div class="header-title">
        <BlockOutlined class="header-icon" />
        <div>
          <h2>测试套件</h2>
          <p class="header-desc">管理接口测试用例集合，支持批量执行和定时任务</p>
        </div>
      </div>
      <a-button type="primary" @click="handleCreate"><PlusOutlined /> 新建套件</a-button>
    </div>

    <a-row :gutter="[16, 16]">
      <a-col :span="8" v-for="suite in suites" :key="suite.id">
        <a-card hoverable class="suite-card">
          <template #title>
            <div class="suite-title">
              <BlockOutlined style="color: #1890ff" />
              <span>{{ suite.name }}</span>
            </div>
          </template>
          <template #extra>
            <a-tag :color="suite.runMode === 'always' ? 'blue' : 'orange'" size="small">
              {{ suite.runMode === 'always' ? '永久执行' : '单次执行' }}
            </a-tag>
          </template>
          <p class="suite-desc">{{ suite.description }}</p>
          <div class="suite-stats">
            <span>📦 {{ suite.caseCount }} 个用例</span>
            <span v-if="suite.lastRun">
              <ClockCircleOutlined /> {{ suite.lastRun }}
              <a-tag :color="suite.lastStatus === 'passed' ? 'success' : 'error'" size="small" style="margin-left: 4px">
                {{ suite.lastStatus === 'passed' ? '通过' : '失败' }}
              </a-tag>
            </span>
            <span v-else style="color: #595959">未执行</span>
          </div>
          <template #actions>
            <a-tooltip title="执行"><a-button type="link" @click="handleRun(suite)"><PlayCircleOutlined /> 执行</a-button></a-tooltip>
            <a-tooltip title="编辑"><a-button type="link" @click="handleEdit(suite)"><EditOutlined /></a-button></a-tooltip>
            <a-tooltip title="删除"><a-button type="link" danger @click="handleDelete(suite)"><DeleteOutlined /></a-button></a-tooltip>
          </template>
        </a-card>
      </a-col>
    </a-row>

    <a-modal v-model:open="modalVisible" :title="isCreating ? '新建测试套件' : '编辑测试套件'" @ok="handleSave">
      <a-form layout="vertical">
        <a-form-item label="套件名称" required>
          <a-input v-model:value="editForm.name" placeholder="输入套件名称" />
        </a-form-item>
        <a-form-item label="描述">
          <a-textarea v-model:value="editForm.description" :rows="3" placeholder="输入描述" />
        </a-form-item>
        <a-form-item label="执行模式">
          <a-radio-group v-model:value="editForm.runMode">
            <a-radio value="always">永久执行（可重复执行）</a-radio>
            <a-radio value="once">单次执行（执行一次后标记完成）</a-radio>
          </a-radio-group>
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.api-suites {
  .page-header {
    display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 20px;
    .header-title {
      display: flex; align-items: center; gap: 12px;
      .header-icon { font-size: 28px; color: #faad14; background: rgba(250, 140, 22, 0.1); padding: 10px; border-radius: 10px; }
      h2 { margin: 0; font-size: 20px; font-weight: 600; }
      .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
    }
  }

  .suite-card {
    border-radius: 8px;
    .suite-title { display: flex; align-items: center; gap: 8px; }
    .suite-desc { color: #8c8c8c; font-size: 13px; margin: 0 0 12px; }
    .suite-stats { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: #8c8c8c; }
  }
}
</style>
