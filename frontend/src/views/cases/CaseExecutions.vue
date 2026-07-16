
<script setup lang="ts">
import { ref, onMounted, watch } from 'vue'
import { message } from 'ant-design-vue'
import { PlayCircleOutlined, UserOutlined, ClockCircleOutlined, CheckCircleOutlined, CloseCircleOutlined, StopOutlined, QuestionCircleOutlined, ReloadOutlined } from '@ant-design/icons-vue'
import { useProjectStore } from '@/stores/project'
import { suiteApi, executionApi } from '@/api'
import type { TestSuite, ExecutionRecord } from '@/types'
import dayjs from 'dayjs'

const projectStore = useProjectStore()
const loading = ref(false)
const suites = ref<TestSuite[]>([])
const selectedSuiteId = ref<string | undefined>(undefined)
const records = ref<ExecutionRecord[]>([])
const stats = ref<any>(null)

const columns = [
  { title: '用例编号', dataIndex: ['case', 'case_number'], key: 'case_number', width: 120 },
  { title: '用例标题', dataIndex: 'case_title', key: 'case_title' },
  { 
    title: '执行结果', 
    dataIndex: 'result', 
    key: 'result', 
    width: 120,
    filters: [
      { text: '通过', value: 'passed' },
      { text: '失败', value: 'failed' },
      { text: '阻塞', value: 'blocked' },
      { text: '跳过', value: 'skipped' },
      { text: '未执行', value: 'not_executed' },
    ],
    onFilter: (value: string, record: ExecutionRecord) => (record.result?.toLowerCase() || 'not_executed') === value
  },
  { title: '执行人', dataIndex: 'executor_name', key: 'executor', width: 150 },
  { title: '耗时', dataIndex: 'duration_ms', key: 'duration', width: 100 },
  { title: '执行时间', dataIndex: 'executed_at', key: 'executed_at', width: 180 },
]

// Fetch available suites for the current project
async function fetchSuites() {
  if (!projectStore.currentProjectId) return
  try {
    const res = await suiteApi.list({ project_id: projectStore.currentProjectId })
    suites.value = res
    // If no suite selected but suites exist, select the first one (or keep undefined)
    if (!selectedSuiteId.value && res.length > 0) {
      selectedSuiteId.value = res[0].id
    }
  } catch (e) {
    message.error('获取测试套件失败')
  }
}

// Fetch execution records for the selected suite
async function fetchRecords() {
  if (!selectedSuiteId.value) return
  loading.value = true
  try {
    const [recordRes, statsRes] = await Promise.all([
        executionApi.getRecords(selectedSuiteId.value),
        suiteApi.getStatistics(selectedSuiteId.value)
    ])
    records.value = recordRes
    stats.value = statsRes
  } catch (e) {
    message.error('获取执行记录失败')
  } finally {
    loading.value = false
  }
}

watch(() => projectStore.currentProjectId, () => {
  selectedSuiteId.value = undefined
  records.value = []
  fetchSuites()
})

watch(selectedSuiteId, () => {
    fetchRecords()
})

onMounted(() => {
  if (projectStore.currentProjectId) {
    fetchSuites()
  }
})

function formatDuration(ms: number | null) {
    if (!ms) return '-'
    if (ms < 1000) return `${ms}ms`
    const s = Math.floor(ms / 1000)
    const m = Math.floor(s / 60)
    if (m > 0) return `${m}m ${s % 60}s`
    return `${s}s`
}

const resultConfig: Record<string, { color: string; text: string; icon: any }> = {
  pass: { color: 'success', text: '通过', icon: CheckCircleOutlined },
  passed: { color: 'success', text: '通过', icon: CheckCircleOutlined },
  fail: { color: 'error', text: '失败', icon: CloseCircleOutlined },
  failed: { color: 'error', text: '失败', icon: CloseCircleOutlined },
  blocked: { color: 'warning', text: '阻塞', icon: StopOutlined },
  skip: { color: 'default', text: '跳过', icon: QuestionCircleOutlined },
  skipped: { color: 'default', text: '跳过', icon: QuestionCircleOutlined },
}

const detailsVisible = ref(false)
const selectedRecord = ref<any>(null)

function showCaseDetails(record: any) {
    selectedRecord.value = record
    detailsVisible.value = true
}

// 图片预览方案
const previewVisible = ref(false)
const previewImage = ref('')

function handleImageClick(e: MouseEvent) {
    const target = e.target as HTMLElement
    if (target.tagName === 'IMG') {
        previewImage.value = (target as HTMLImageElement).src
        previewVisible.value = true
    }
}

</script>

<template>
  <div class="execution-records-page">
    <div class="page-header">
      <div class="header-title">
        <PlayCircleOutlined class="header-icon" />
        <div>
          <h2>执行结果</h2>
          <p class="header-desc">查看测试套件的执行历史记录</p>
        </div>
      </div>
      <div class="header-actions">
           <a-select
              v-model:value="selectedSuiteId"
              placeholder="选择测试套件"
              style="width: 250px"
              show-search
              :options="suites.map(s => ({ value: s.id, label: s.name }))"
            />
            <a-button @click="fetchRecords" :loading="loading">
                <ReloadOutlined /> 刷新
            </a-button>
      </div>
    </div>
    
    <a-card :bordered="false" class="main-card">
      <div v-if="!selectedSuiteId" class="empty-state">
        <a-empty description="请选择一个测试套件查看执行记录" />
      </div>
      
      <div v-else>
          <!-- Statistics Cards -->
          <a-row :gutter="16" v-if="stats" style="margin-bottom: 24px">
            <a-col :span="6">
                <a-card size="small">
                    <a-statistic title="总用例数" :value="stats.total" />
                </a-card>
            </a-col>
            <a-col :span="6">
                <a-card size="small">
                    <a-statistic title="已执行" :value="stats.executed">
                        <template #suffix>
                            <span style="font-size: 14px; color: #999">/ {{ stats.total }}</span>
                        </template>
                    </a-statistic>
                    <a-progress :percent="Math.round((stats.executed / stats.total) * 100)" size="small" :show-info="false" />
                </a-card>
            </a-col>
            <a-col :span="6">
                <a-card size="small">
                    <a-statistic title="通过率" :value="stats.pass_rate" suffix="%" :value-style="{ color: '#3f8600' }">
                        <template #prefix><CheckCircleOutlined /></template>
                    </a-statistic>
                     <a-progress :percent="stats.pass_rate" stroke-color="#3f8600" size="small" :show-info="false" />
                </a-card>
            </a-col>
             <a-col :span="6">
                <a-card size="small">
                     <div style="display: flex; height: 60px; align-items: center; justify-content: space-around;">
                        <a-tooltip title="通过"><span style="color: #52c41a"><CheckCircleOutlined /> {{ stats.distribution.passed }}</span></a-tooltip>
                        <a-tooltip title="失败"><span style="color: #ff4d4f"><CloseCircleOutlined /> {{ stats.distribution.failed }}</span></a-tooltip>
                        <a-tooltip title="阻塞"><span style="color: #faad14"><StopOutlined /> {{ stats.distribution.blocked }}</span></a-tooltip>
                        <a-tooltip title="跳过"><span style="color: grey"><QuestionCircleOutlined /> {{ stats.distribution.skipped }}</span></a-tooltip>
                     </div>
                </a-card>
            </a-col>
          </a-row>

      <a-table
        :columns="columns"
        :data-source="records"
        :loading="loading"
        row-key="id"
        :pagination="{ pageSize: 20, showSizeChanger: true, showTotal: (total: number) => `共 ${total} 条` }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'case_title'">
            <div @click="showCaseDetails(record)" style="cursor: pointer; color: #1890ff;">
                {{ record.case_title }}
            </div>
          </template>

          <template v-if="column.key === 'result'">
            <a-tag :color="resultConfig[record.result?.toLowerCase()]?.color || 'default'">
                <component :is="resultConfig[record.result?.toLowerCase()]?.icon" />
                {{ resultConfig[record.result?.toLowerCase()]?.text || record.result }}
            </a-tag>
          </template>
          
          <template v-if="column.key === 'duration'">
            <span v-if="record.duration_ms">
                <ClockCircleOutlined style="color: #999; margin-right: 4px"/>
                {{ formatDuration(record.duration_ms) }}
            </span>
            <span v-else>-</span>
          </template>

          <template v-if="column.key === 'executed_at'">
            {{ dayjs(record.executed_at).format('YYYY-MM-DD HH:mm:ss') }}
          </template>
          
          <template v-if="column.key === 'executor'">
            <a-avatar size="small" style="background-color: #87d068; margin-right: 8px">
                <template #icon><UserOutlined /></template>
            </a-avatar>
            {{ record.executor_name }}
          </template>
        </template>
      </a-table>
      </div>
    </a-card>

    <a-modal v-model:open="detailsVisible" title="用例详情" width="800px" :footer="null">
        <div v-if="selectedRecord" class="case-details">
            <a-descriptions bordered column={1}>
                <a-descriptions-item label="用例名称">{{ selectedRecord.case_title }}</a-descriptions-item>
                <a-descriptions-item label="前置条件">{{ selectedRecord.case_snapshot?.precondition || '-' }}</a-descriptions-item>
                <a-descriptions-item label="测试步骤">
                    <div class="rich-content" v-html="selectedRecord.case_snapshot?.steps || '-'" @click="handleImageClick"></div>
                </a-descriptions-item>
                <a-descriptions-item label="预期结果">
                    <div class="rich-content" v-html="selectedRecord.case_snapshot?.expected_result || '-'" @click="handleImageClick"></div>
                </a-descriptions-item>
                <a-descriptions-item label="执行结论">
                     <a-tag :color="resultConfig[selectedRecord.result?.toLowerCase()]?.color || 'default'">
                        {{ resultConfig[selectedRecord.record.result?.toLowerCase()]?.text || selectedRecord.result }}
                    </a-tag>
                </a-descriptions-item>
                <a-descriptions-item label="执行备注">{{ selectedRecord.comments || '-' }}</a-descriptions-item>
            </a-descriptions>
        </div>
    </a-modal>

    <!-- 图片预览 -->
    <a-modal :open="previewVisible" :footer="null" @cancel="previewVisible = false" width="80%">
        <img alt="预览" style="width: 100%" :src="previewImage" />
    </a-modal>
  </div>
</template>

<style scoped>
.execution-records-page {
    padding: 24px;
}
.page-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 24px;
}
.header-title {
  display: flex;
  align-items: center;
  gap: 16px;
}
.header-icon {
  font-size: 32px;
  color: #1890ff;
}
.header-title h2 {
  margin: 0;
  font-size: 20px;
  font-weight: 500;
}
.header-desc {
  margin: 4px 0 0;
  color: #8c8c8c;
}
.header-actions {
    display: flex;
    gap: 16px;
}
.main-card {
    min-height: 500px;
}
.empty-state {
    padding: 100px 0;
    text-align: center;
}
.rich-content {
    max-height: 400px;
    overflow-y: auto;
    img { 
        max-width: 100%; 
        cursor: zoom-in;
    }
    table { border-collapse: collapse; width: 100%; }
    th, td { border: 1px solid #d9d9d9; padding: 4px 8px; }
}
</style>
