
<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
import { message } from 'ant-design-vue'
import { PlayCircleOutlined, UserOutlined, ClockCircleOutlined, CheckCircleOutlined, CloseCircleOutlined, StopOutlined, QuestionCircleOutlined, ReloadOutlined } from '@ant-design/icons-vue'
import { useProjectStore } from '@/stores/project'
import { suiteApi, executionApi, projectApi } from '@/api'
import { sanitizeHtml } from '@/utils/safeHtml'
import type { TestSuite, ExecutionRecord } from '@/types'
import dayjs from 'dayjs'

const projectStore = useProjectStore()
const loading = ref(false)
const projects = ref<Array<{ id: string; name: string }>>([])
const selectedProjectId = ref<string | undefined>(projectStore.currentProjectId || undefined)
const suites = ref<TestSuite[]>([])
const selectedSuiteId = ref<string | undefined>(undefined)
const records = ref<ExecutionRecord[]>([])
const stats = ref<any>(null)

const normalizeResult = (val?: string) => {
  const s = (val || 'not_executed').toLowerCase()
  if (s === 'passed' || s === 'executed' || s === 'pass') return 'pass'
  if (s === 'failed' || s === 'fail') return 'fail'
  if (s === 'blocked') return 'blocked'
  if (s === 'skip' || s === 'skipped' || s === 'next_version' || s === 'na') return 'na'
  if (s === 'deprecated') return 'deprecated'
  return 'not_executed'
}

const columns = [
  { title: '用例编号', dataIndex: 'snap_case_number', key: 'case_number', width: 140 },
  { title: '用例标题', dataIndex: 'case_title', key: 'case_title' },
  {
    title: '执行结果',
    dataIndex: 'result',
    key: 'result',
    width: 120,
    filters: [
      { text: '通过', value: 'pass' },
      { text: '失败', value: 'fail' },
      { text: '阻塞', value: 'blocked' },
      { text: '不适用/跳过', value: 'na' },
      { text: '建议废弃', value: 'deprecated' },
      { text: '未执行', value: 'not_executed' },
    ],
    onFilter: (value: string, record: ExecutionRecord) => normalizeResult(record.result) === value,
  },
  { title: '执行人', dataIndex: 'executor_name', key: 'executor', width: 150 },
  { title: '耗时', dataIndex: 'duration_ms', key: 'duration', width: 100 },
  { title: '执行时间', dataIndex: 'executed_at', key: 'executed_at', width: 180 },
]

const executionPercent = computed(() => {
  if (!stats.value || !stats.value.total) return 0
  if (typeof stats.value.execution_rate === 'number') return Math.round(stats.value.execution_rate)
  const executed = stats.value.executed_count ?? stats.value.executed ?? 0
  return Math.round((executed / stats.value.total) * 100)
})

async function fetchProjects() {
  try {
    const res: any = await projectApi.list({ limit: 200 })
    projects.value = Array.isArray(res) ? res : (res?.items || [])
  } catch {
    projects.value = []
  }
}

async function fetchSuites() {
  try {
    const params: any = { limit: 100 }
    if (selectedProjectId.value) params.project_id = selectedProjectId.value
    const res: any = await suiteApi.list(params)
    const list: TestSuite[] = Array.isArray(res) ? res : (res?.items || [])
    suites.value = list
    if (!selectedSuiteId.value || !list.some((s) => s.id === selectedSuiteId.value)) {
      selectedSuiteId.value = list.length > 0 ? list[0].id : undefined
    }
  } catch {
    message.error('获取测试套件失败')
  }
}

async function fetchRecords() {
  if (!selectedSuiteId.value) {
    records.value = []
    stats.value = null
    return
  }
  loading.value = true
  try {
    const [recordRes, statsRes] = await Promise.all([
      executionApi.getRecords(selectedSuiteId.value),
      suiteApi.getStatistics(selectedSuiteId.value),
    ])
    records.value = Array.isArray(recordRes) ? recordRes : ((recordRes as any)?.items || [])
    stats.value = statsRes
  } catch {
    message.error('获取执行记录失败')
  } finally {
    loading.value = false
  }
}

watch(selectedProjectId, () => {
  selectedSuiteId.value = undefined
  records.value = []
  stats.value = null
  fetchSuites()
})

watch(() => projectStore.currentProjectId, (val) => {
  if (val && !selectedProjectId.value) {
    selectedProjectId.value = val
  }
})

watch(selectedSuiteId, () => {
  fetchRecords()
})

onMounted(async () => {
  await fetchProjects()
  await fetchSuites()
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
  executed: { color: 'success', text: '通过', icon: CheckCircleOutlined },
  fail: { color: 'error', text: '失败', icon: CloseCircleOutlined },
  failed: { color: 'error', text: '失败', icon: CloseCircleOutlined },
  blocked: { color: 'warning', text: '阻塞', icon: StopOutlined },
  na: { color: 'default', text: '不适用', icon: QuestionCircleOutlined },
  skip: { color: 'default', text: '跳过', icon: QuestionCircleOutlined },
  skipped: { color: 'default', text: '跳过', icon: QuestionCircleOutlined },
  deprecated: { color: 'default', text: '建议废弃', icon: QuestionCircleOutlined },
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
              v-model:value="selectedProjectId"
              placeholder="全部项目"
              allow-clear
              show-search
              option-filter-prop="label"
              style="width: 200px"
              :options="projects.map(p => ({ value: p.id, label: p.name }))"
            />
           <a-select
              v-model:value="selectedSuiteId"
              placeholder="选择测试套件/轮次"
              style="width: 260px"
              show-search
              option-filter-prop="label"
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
                    <a-statistic title="执行进度" :value="stats.executed_count ?? 0">
                        <template #suffix>
                            <span style="font-size: 14px; color: #999">/ {{ stats.total }} ({{ executionPercent }}%)</span>
                        </template>
                    </a-statistic>
                    <a-progress :percent="executionPercent" size="small" :show-info="false" />
                </a-card>
            </a-col>
            <a-col :span="6">
                <a-card size="small">
                    <a-statistic title="真实有效通过率" :value="stats.pass_rate" suffix="%" :value-style="{ color: '#3f8600' }">
                        <template #prefix><CheckCircleOutlined /></template>
                    </a-statistic>
                     <a-progress :percent="stats.pass_rate" stroke-color="#3f8600" size="small" :show-info="false" />
                </a-card>
            </a-col>
             <a-col :span="6">
                <a-card size="small">
                     <div style="display: flex; height: 60px; align-items: center; justify-content: space-around;">
                        <a-tooltip title="通过"><span style="color: #52c41a"><CheckCircleOutlined /> {{ stats.passed ?? 0 }}</span></a-tooltip>
                        <a-tooltip title="失败"><span style="color: #ff4d4f"><CloseCircleOutlined /> {{ stats.failed ?? 0 }}</span></a-tooltip>
                        <a-tooltip title="阻塞"><span style="color: #faad14"><StopOutlined /> {{ stats.blocked ?? 0 }}</span></a-tooltip>
                        <a-tooltip title="不适用"><span style="color: grey"><QuestionCircleOutlined /> {{ stats.na ?? stats.skipped ?? 0 }}</span></a-tooltip>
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
          <template v-if="column.key === 'case_number'">
            <span>{{ record.snap_case_number || record.case?.case_number || '-' }}</span>
          </template>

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
            <a-descriptions bordered :column="1">
                <a-descriptions-item label="用例名称">{{ selectedRecord.case_title }}</a-descriptions-item>
                <a-descriptions-item label="前置条件">{{ selectedRecord.case_snapshot?.precondition || '-' }}</a-descriptions-item>
                <a-descriptions-item label="测试步骤">
                    <div class="rich-content" v-html="sanitizeHtml(selectedRecord.case_snapshot?.steps || '-')" @click="handleImageClick"></div>
                </a-descriptions-item>
                <a-descriptions-item label="预期结果">
                    <div class="rich-content" v-html="sanitizeHtml(selectedRecord.case_snapshot?.expected_result || '-')" @click="handleImageClick"></div>
                </a-descriptions-item>
                <a-descriptions-item label="执行结论">
                     <a-tag :color="resultConfig[normalizeResult(selectedRecord.result)]?.color || 'default'">
                        {{ resultConfig[normalizeResult(selectedRecord.result)]?.text || selectedRecord.result }}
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
