<!--
AI 用例评审页面 (修订版)

单一流程：
1. 选择测试用例来源（AI 生成 / 用例库）
2. 选择需求文档（文档管理 / 上传文档）— 互斥
3. 选择 AI 模型
4. 提交评审 → 右侧实时展示结果（轮询）
-->

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { message } from 'ant-design-vue'
import {
  AuditOutlined,
  FileTextOutlined,
  RobotOutlined,
  SendOutlined,
  DownloadOutlined,
  CheckCircleOutlined,
  WarningOutlined,
  InfoCircleOutlined,
  CloseCircleOutlined,
  UploadOutlined,
  DatabaseOutlined,
  ThunderboltOutlined,
  ClockCircleOutlined,
} from '@ant-design/icons-vue'
import { aiApi, documentApi } from '@/api'
import { useProjectStore } from '@/stores/project'
import dayjs from 'dayjs'

const projectStore = useProjectStore()

// ============ 共用状态 ============
const reviewing = ref(false)
const currentReviewId = ref<string | null>(null)
const currentReviewStatus = ref<string>('')
let pollTimer: ReturnType<typeof setInterval> | null = null

// ============ 评审结果 ============
const reviewSummary = ref('')
const reviewScore = ref(0)
const reviewItems = ref<any[]>([])
const reviewError = ref('')

// ============ 评审元数据 (用于展示结果详情) ============
const lastRunMetadata = ref({
  caseSetName: '',
  docName: '',
  caseCount: 0,
  modelName: '',
  promptName: ''
})

// ============ AI 模型 ============
const models = ref<any[]>([])
const selectedModel = ref<string | undefined>(undefined)
const prompts = ref<any[]>([])
const selectedPrompt = ref<string | undefined>(undefined)

async function fetchModels() {
  try {
    const res = await aiApi.listReviewModels()
    models.value = res
    const defaultModel = res.find((m: any) => m.is_default_review)
    if (defaultModel) selectedModel.value = defaultModel.id
  } catch (e) {
    console.error('Failed to fetch models:', e)
  }
}

async function fetchPrompts() {
  try {
    const res = await aiApi.listReviewPrompts()
    prompts.value = res || []
    if (prompts.value.length > 0) {
      // 默认选中第一个或名为 'review' 的
      const defaultPrompt = prompts.value.find((p: any) => p.is_default) || prompts.value[0]
      selectedPrompt.value = defaultPrompt.id
    }
  } catch (e) {
    console.error('Failed to fetch prompts:', e)
  }
}

// ============ 用例来源选择 ============
const caseSource = ref<'ai_generated' | 'case_library'>('ai_generated')

// --- AI 生成用例集 ---
const aiCaseSets = ref<any[]>([])
const selectedAiCaseSet = ref<string | undefined>(undefined)

async function fetchAiCaseSets() {
  try {
    const res = await aiApi.listAiCaseSets(projectStore.currentProjectId)
    aiCaseSets.value = res || []
  } catch (e) {
    console.error('Failed to fetch AI case sets:', e)
  }
}

// 选中 AI 用例集时，自动填充文档
const selectedAiSetInfo = computed(() => {
  return aiCaseSets.value.find(cs => cs.record_id === selectedAiCaseSet.value)
})

function handleAiCaseSetChange(val: string) {
  selectedAiCaseSet.value = val
  const setInfo = aiCaseSets.value.find(cs => cs.record_id === val)
  if (setInfo?.document_ids?.length > 0) {
    docMode.value = 'select'
    selectedDocument.value = setInfo.document_ids[0]
  }
}


const libraryCaseSets = ref<any[]>([])
const selectedLibraryCaseSet = ref<string | undefined>(undefined)

async function fetchLibraryCaseSets() {
  try {
    const res = await aiApi.listLibraryCaseSets(projectStore.currentProjectId)
    libraryCaseSets.value = res || []
  } catch (e) {
    console.error('Failed to fetch library case sets:', e)
  }
}

const selectedLibrarySetInfo = computed(() => {
  const selected = libraryCaseSets.value.find(cs =>
    (cs.document_id || '__no_doc__') === selectedLibraryCaseSet.value
  )
  return selected || null
})

function handleLibraryCaseSetChange(val: string) {
  selectedLibraryCaseSet.value = val
  // 用例库选择时不自动填充文档
  selectedDocument.value = undefined
  docMode.value = 'select'
}


// ============ 文档选择 ============
const docMode = ref<'select' | 'upload'>('select')
const selectedDocument = ref<string | undefined>(undefined)
const documents = ref<any[]>([])
const uploadedFile = ref<File | null>(null)
const uploadedFileName = ref('')

async function fetchDocuments() {
  try {
    const res: any = await documentApi.list({ project_id: projectStore.currentProjectId, page_size: 100 })
    documents.value = res.items || res || []
  } catch (e) {
    console.error('Failed to fetch documents:', e)
  }
}

function handleDocModeChange() {
  if (docMode.value === 'select') {
    uploadedFile.value = null
    uploadedFileName.value = ''
  } else {
    selectedDocument.value = undefined
  }
}

function handleFileUpload(info: any) {
  const file = info.file?.originFileObj || info.file
  if (file) {
    uploadedFile.value = file
    uploadedFileName.value = file.name
  }
  return false
}

function handleRemoveFile() {
  uploadedFile.value = null
  uploadedFileName.value = ''
}

// ============ 切换用例来源时清理 ============
function handleCaseSourceChange() {
  selectedAiCaseSet.value = undefined
  selectedLibraryCaseSet.value = undefined
  selectedDocument.value = undefined
  uploadedFile.value = null
  uploadedFileName.value = ''
  docMode.value = 'select'
}

// ============ 提交评审 ============
async function handleStartReview() {
  if (!selectedModel.value) { message.warning('请选择 AI 模型'); return }

  let caseIds: string[] = []
  let genRecordId: string | undefined

  if (caseSource.value === 'ai_generated') {
    if (!selectedAiCaseSet.value) { message.warning('请选择 AI 生成用例集'); return }
    const setInfo = aiCaseSets.value.find(cs => cs.record_id === selectedAiCaseSet.value)
    caseIds = setInfo?.case_ids || []
    genRecordId = selectedAiCaseSet.value
  } else {
    if (!selectedLibraryCaseSet.value) { message.warning('请选择用例库用例集'); return }
    const selected = libraryCaseSets.value.find(cs =>
      (cs.document_id || '__no_doc__') === selectedLibraryCaseSet.value
    )
    caseIds = selected?.case_ids || []
  }

  if (caseIds.length === 0) { message.warning('未找到对应用例'); return }

  const currentPromptName = prompts.value.find(p => p.id === selectedPrompt.value)?.name || '系统默认'
  const currentCaseSetName = caseSource.value === 'ai_generated' ? (selectedAiSetInfo.value?.label || 'AI生成') : (selectedLibrarySetInfo.value?.document_name || '用例库')

  // 记录本次评审的元数据
  lastRunMetadata.value = {
    caseSetName: currentCaseSetName,
    docName: docMode.value === 'select' ? (documents.value.find(d => d.id === selectedDocument.value)?.name || '未关联') : (uploadedFileName.value || '手动上传'),
    caseCount: caseIds.length,
    modelName: models.value.find(m => m.id === selectedModel.value)?.name || '',
    promptName: currentPromptName
  }

  reviewing.value = true
  reviewItems.value = []
  reviewScore.value = 0
  reviewSummary.value = ''
  reviewError.value = ''
  currentReviewStatus.value = 'queuing'

  try {
    const formData = new FormData()
    formData.append('case_source', caseSource.value)
    formData.append('case_ids', caseIds.join(','))
    if (selectedModel.value) formData.append('model_id', selectedModel.value)
    if (selectedPrompt.value) {
      formData.append('prompt_id', selectedPrompt.value)
      formData.append('prompt_name', currentPromptName)
    }
    formData.append('case_set_name', currentCaseSetName)
    formData.append('review_type', reviewType.value)
    if (genRecordId) formData.append('generation_record_id', genRecordId)
    if (docMode.value === 'select' && selectedDocument.value) {
      formData.append('document_id', selectedDocument.value)
    }
    if (docMode.value === 'upload' && uploadedFile.value) {
      formData.append('file', uploadedFile.value)
    }

    const res = await aiApi.submitReview(formData)
    currentReviewId.value = res.review_id
    currentReviewStatus.value = res.status
    message.success('评审任务已提交')

    // 开始轮询
    startPolling()
  } catch (e: any) {
    message.error('提交失败: ' + (e.response?.data?.detail || e.message))
    reviewing.value = false
  }
}

// ============ 评审类型 ============
const reviewType = ref('functional')

// ============ 轮询评审结果 ============
function startPolling() {
  stopPolling()
  pollTimer = setInterval(async () => {
    if (!currentReviewId.value) return
    try {
      const res = await aiApi.getReviewRecord(currentReviewId.value)
      currentReviewStatus.value = res.status

      if (res.status === 'completed') {
        reviewScore.value = res.score
        reviewSummary.value = res.summary
        reviewItems.value = (res.review_items || []).map((item: any) => ({
          type: item.category || item.type,
          caseTitle: item.title,
          content: item.description || item.content,
        }))
        reviewing.value = false
        stopPolling()
        message.success('评审完成')
      } else if (res.status === 'failed') {
        reviewError.value = res.error_message || '评审失败'
        reviewing.value = false
        stopPolling()
        message.error('评审失败: ' + reviewError.value)
      }
    } catch (e) {
      console.error('Poll error:', e)
    }
  }, 3000)
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

onUnmounted(stopPolling)

// ============ 导出 ============
function handleExportReview() { message.success('正在导出评审报告...') }

// ============ UI config ============
const typeConfig: Record<string, { color: string; icon: any; label: string }> = {
  pass: { color: '#52c41a', icon: CheckCircleOutlined, label: '通过' },
  warning: { color: '#faad14', icon: WarningOutlined, label: '警告' },
  error: { color: '#ff4d4f', icon: CloseCircleOutlined, label: '缺陷' },
  suggestion: { color: '#1890ff', icon: InfoCircleOutlined, label: '建议' },
}

onMounted(() => {
  fetchModels()
  fetchPrompts()
  fetchDocuments()
  fetchAiCaseSets()
  fetchLibraryCaseSets()
})
</script>

<template>
  <div class="ai-review">
    <!-- 页面标题 -->
    <div class="page-header">
      <div class="header-title">
        <AuditOutlined class="header-icon" />
        <div>
          <h2>AI 用例评审</h2>
          <p class="header-desc">使用 AI 模型对测试用例进行智能评审，支持 AI 生成用例和用例库用例</p>
        </div>
      </div>
    </div>

    <a-row :gutter="20">
      <!-- 左侧配置 -->
      <a-col :span="8">
        <a-card class="config-card" size="small">
          <template #title><span>📋 评审配置</span></template>

          <a-form layout="vertical" size="small">
            <!-- 1. 测试用例来源 -->
            <a-form-item label="测试用例来源">
              <a-radio-group v-model:value="caseSource" @change="handleCaseSourceChange" button-style="solid">
                <a-radio-button value="ai_generated">
                  <ThunderboltOutlined /> AI 生成用例
                </a-radio-button>
                <a-radio-button value="case_library">
                  <DatabaseOutlined /> 用例库用例
                </a-radio-button>
              </a-radio-group>
            </a-form-item>

            <!-- 2. AI 生成用例集选择 -->
            <a-form-item v-if="caseSource === 'ai_generated'" label="AI 生成用例集">
              <a-select
                v-model:value="selectedAiCaseSet"
                placeholder="选择 AI 生成用例集"
                allow-clear
                @change="handleAiCaseSetChange"
              >
                <a-select-option v-for="cs in aiCaseSets" :key="cs.record_id" :value="cs.record_id">
                  <div class="case-set-option">
                    <span class="cs-label">{{ cs.label }}</span>
                    <span class="cs-time">{{ cs.created_at ? dayjs(cs.created_at).format('MM-DD HH:mm') : '' }}</span>
                  </div>
                </a-select-option>
              </a-select>
              <!-- 选中后显示详情 -->
              <div v-if="selectedAiSetInfo" class="selected-info">
                <div><strong>任务 ID:</strong> <code>{{ selectedAiSetInfo.record_id }}</code></div>
                <div><strong>关联文档:</strong> {{ selectedAiSetInfo.document_names?.join('、') || '手动输入' }}</div>
                <div><strong>用例数:</strong> {{ selectedAiSetInfo.case_count }} 条</div>
                <div><strong>生成时间:</strong> {{ selectedAiSetInfo.created_at ? dayjs(selectedAiSetInfo.created_at).format('YYYY-MM-DD HH:mm:ss') : '—' }}</div>
              </div>
              <div class="field-hint" v-if="aiCaseSets.length === 0">
                暂无已完成的 AI 生成用例，请先在「用例生成」中生成
              </div>
            </a-form-item>

            <!-- 2. 用例库用例集选择 -->
            <a-form-item v-if="caseSource === 'case_library'" label="用例库用例集">
              <a-select
                v-model:value="selectedLibraryCaseSet"
                placeholder="选择用例库用例集"
                allow-clear
                @change="handleLibraryCaseSetChange"
              >
                <a-select-option
                  v-for="cs in libraryCaseSets"
                  :key="cs.document_id || '__no_doc__'"
                  :value="cs.document_id || '__no_doc__'"
                >
                  <div class="case-set-option">
                    <span class="cs-label">
                      {{ cs.document_name || '无关联文档' }}
                      <template v-if="cs.document_code && cs.document_code !== 'None' && cs.document_code !== 'None'">(<code>{{ cs.document_code }}</code>)</template>
                      ({{ cs.case_count }}条)
                    </span>
                  </div>
                </a-select-option>
              </a-select>
              <!-- 选中后显示详情 -->
              <div v-if="selectedLibraryCaseSet" class="selected-info">
                <template v-if="selectedLibrarySetInfo">
                  <div><strong>文档名称:</strong> {{ selectedLibrarySetInfo.document_name }}</div>
                  <div><strong>文档编码:</strong> {{ selectedLibrarySetInfo.document_code }}</div>
                  <div><strong>创建人:</strong> {{ selectedLibrarySetInfo.created_by_name }}</div>
                  <div><strong>用例数:</strong> {{ selectedLibrarySetInfo.case_count }} 条</div>
                  <div><strong>更新时间:</strong> {{ selectedLibrarySetInfo.document_created_at ? dayjs(selectedLibrarySetInfo.document_created_at).format('YYYY-MM-DD HH:mm:ss') : '—' }}</div>
                </template>
                <div v-else>暂无详细信息</div>
              </div>

              <div class="field-hint" v-if="libraryCaseSets.length === 0">
                用例库中暂无用例
              </div>
            </a-form-item>

            <!-- 3. 需求文档 -->
            <a-divider style="margin: 8px 0" />
            <a-form-item label="需求文档（可选）">
              <a-radio-group v-model:value="docMode" @change="handleDocModeChange" size="small" style="margin-bottom: 8px">
                <a-radio value="select">选择文档</a-radio>
                <a-radio value="upload">上传文档</a-radio>
              </a-radio-group>

              <!-- 选择文档 -->
              <a-select
                v-if="docMode === 'select'"
                v-model:value="selectedDocument"
                placeholder="选择文档管理中的文档"
                allow-clear
                show-search
                :filter-option="(input: string, option: any) => option.label?.toLowerCase().includes(input.toLowerCase())"
              >
                <a-select-option v-for="doc in documents" :key="doc.id" :value="doc.id" :label="doc.name">
                  <FileTextOutlined /> {{ doc.name }}
                </a-select-option>
              </a-select>

              <!-- 上传文档 -->
              <a-upload
                v-if="docMode === 'upload'"
                :before-upload="() => false"
                :max-count="1"
                accept=".pdf,.doc,.docx,.txt,.md"
                @change="handleFileUpload"
                @remove="handleRemoveFile"
              >
                <a-button><UploadOutlined /> 上传需求文档</a-button>
              </a-upload>
              <div v-if="docMode === 'upload'" class="field-hint">支持 PDF / Word / TXT / Markdown，文档不存储</div>
            </a-form-item>

            <!-- 4. 提示词与模型 -->
            <a-divider style="margin: 8px 0" />
            
            <a-form-item label="评审提示词">
              <a-select v-model:value="selectedPrompt" placeholder="选择评审提示词">
                <a-select-option v-for="p in prompts" :key="p.id" :value="p.id">
                  {{ p.name }}
                </a-select-option>
              </a-select>
              <div class="field-hint" v-if="selectedPrompt">
                {{ prompts.find(p => p.id === selectedPrompt)?.description || '无描述' }}
              </div>
            </a-form-item>

            <a-form-item label="AI 模型">
              <a-select v-model:value="selectedModel" placeholder="选择模型">
                <a-select-option v-for="m in models" :key="m.id" :value="m.id">
                  <RobotOutlined />
                  {{ m.name }}
                  <span style="color: #999; font-size: 12px; margin-left: 8px">({{ m.provider }})</span>
                  <a-tag v-if="m.is_default_review" color="blue" size="small" style="margin-left: 4px">默认</a-tag>
                </a-select-option>
              </a-select>
            </a-form-item>
          </a-form>

          <a-button
            type="primary"
            block
            size="large"
            :loading="reviewing"
            :disabled="reviewing"
            @click="handleStartReview"
            class="review-btn"
          >
            <SendOutlined />
            {{ reviewing ? '评审中...' : '开始评审' }}
          </a-button>
        </a-card>
      </a-col>

      <!-- 右侧结果 -->
      <a-col :span="16">
        <a-card class="result-card">
          <template #title>
            <span>🔍 评审结果</span>
            <span v-if="currentReviewId" class="review-task-id">
              任务 ID: <code>{{ currentReviewId }}</code>
            </span>
          </template>

          <!-- 排队中 or 进行中 -->
          <div v-if="reviewing" class="review-loading">
            <template v-if="currentReviewStatus === 'queuing'">
              <ClockCircleOutlined style="font-size: 40px; color: #faad14" />
              <p>评审任务排队中...</p>
              <p class="hint">当前 AI 模型有其他评审任务正在执行，请稍候</p>
            </template>
            <template v-else>
              <a-spin size="large" />
              <p>AI 正在评审中，请稍候...</p>
              <p class="hint">评审将对比需求文档与测试用例，检查覆盖度和用例质量</p>
            </template>
          </div>

          <!-- 失败 -->
          <div v-else-if="reviewError" class="review-error">
            <CloseCircleOutlined style="font-size: 40px; color: #ff4d4f" />
            <p>评审失败</p>
            <p class="hint">{{ reviewError }}</p>
          </div>

          <!-- 评审结果 -->
          <template v-else-if="currentReviewStatus === 'completed'">
            <!-- 基本信息面板 -->
            <div class="metadata-panel">
              <a-row :gutter="16">
                <a-col :span="6">
                  <div class="meta-item">
                    <span class="meta-label">用例集</span>
                    <span class="meta-value">{{ lastRunMetadata.caseSetName }}</span>
                  </div>
                </a-col>
                <a-col :span="6">
                  <div class="meta-item">
                    <span class="meta-label">关联文档</span>
                    <span class="meta-value">{{ lastRunMetadata.docName }}</span>
                  </div>
                </a-col>
                <a-col :span="6">
                  <div class="meta-item">
                    <span class="meta-label">用例总数</span>
                    <span class="meta-value">{{ lastRunMetadata.caseCount }} 条</span>
                  </div>
                </a-col>
                <a-col :span="6">
                  <div class="meta-item">
                    <span class="meta-label">提示词</span>
                    <span class="meta-value">{{ lastRunMetadata.promptName || '系统默认' }}</span>
                  </div>
                </a-col>
              </a-row>
            </div>

            <div class="results-scroll-area">
              <!-- 评分概要 -->
              <div class="score-bar">
                <a-progress
                  type="circle"
                  :percent="reviewScore"
                  :stroke-color="reviewScore >= 80 ? '#52c41a' : reviewScore >= 60 ? '#faad14' : '#ff4d4f'"
                  :width="80"
                >
                  <template #format="percent">
                    <span class="score-text">{{ percent }}</span>
                  </template>
                </a-progress>
                <div class="score-info">
                  <div class="score-label">用例质量评分</div>
                  <div class="review-stats">
                    <span v-for="(cfg, type) in typeConfig" :key="type" class="stat-item">
                      <component :is="cfg.icon" :style="{ color: cfg.color }" />
                      {{ cfg.label }}: {{ reviewItems.filter(i => i.type === type).length }}
                    </span>
                  </div>
                </div>
                <a-button @click="handleExportReview" style="margin-left: auto">
                  <DownloadOutlined /> 导出
                </a-button>
              </div>

              <!-- 总体评价 -->
              <div class="review-summary">
                <h4>💡 总体评价</h4>
                <p>{{ reviewSummary }}</p>
              </div>

              <!-- 评审明细 -->
              <div class="review-items">
                <div
                  v-for="(item, idx) in reviewItems"
                  :key="idx"
                  class="review-item"
                  :class="`review-type-${item.type}`"
                >
                  <div class="item-header">
                    <div class="item-type">
                      <component :is="typeConfig[item.type]?.icon" />
                      <a-tag :color="typeConfig[item.type]?.color" size="small">
                        {{ typeConfig[item.type]?.label }}
                      </a-tag>
                    </div>
                    <span class="item-case">{{ item.caseTitle }}</span>
                  </div>
                  <div class="item-content">{{ item.content }}</div>
                </div>
              </div>
            </div>
          </template>

          <!-- 空状态 -->
          <a-empty v-else description="选择用例和模型后，点击「开始评审」" />
        </a-card>
      </a-col>
    </a-row>
  </div>
</template>

<style lang="less" scoped>
.ai-review {
  .page-header {
    margin-bottom: 20px;
    .header-title {
      display: flex;
      align-items: center;
      gap: 12px;
      .header-icon {
        font-size: 28px;
        color: #fa8c16;
        background: rgba(250, 140, 22, 0.1);
        padding: 10px;
        border-radius: 10px;
      }
      h2 { margin: 0; font-size: 20px; font-weight: 600; }
      .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
    }
  }

  .config-card { border-radius: 8px; }

  .case-set-option {
    display: flex;
    justify-content: space-between;
    align-items: center;
    .cs-label { flex: 1; overflow: hidden; text-overflow: ellipsis; }
    .cs-time { font-size: 11px; color: #8c8c8c; margin-left: 8px; white-space: nowrap; }
  }

  .selected-info {
    margin-top: 8px;
    padding: 8px 12px;
    background: rgba(24, 144, 255, 0.06);
    border: 1px solid rgba(24, 144, 255, 0.15);
    border-radius: 6px;
    font-size: 12px;
    line-height: 1.8;
    code {
      background: rgba(255, 255, 255, 0.06);
      padding: 1px 4px;
      border-radius: 3px;
    }
  }

  .field-hint {
    font-size: 12px;
    color: #8c8c8c;
    margin-top: 4px;
  }

  .review-btn {
    margin-top: 12px;
    height: 44px;
    font-size: 15px;
    border-radius: 8px;
    background: linear-gradient(135deg, #fa8c16, #fa541c);
    border: none;
    &:hover { background: linear-gradient(135deg, #ffa940, #ff7a45); }
  }

  .result-card {
    border-radius: 8px;
    min-height: 600px;

    :deep(.ant-card-head-title) {
      display: flex;
      align-items: center;
      gap: 12px;
    }

    .review-task-id {
      font-size: 12px;
      color: #8c8c8c;
      margin-left: auto;
      code {
        background: rgba(255, 255, 255, 0.06);
        padding: 1px 6px;
        border-radius: 3px;
      }
    }
  }

  .review-loading, .review-error {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    padding: 80px 0;
    gap: 12px;
    color: #8c8c8c;
    .hint { font-size: 12px; }
  }

  .metadata-panel {
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.06);
    border-radius: 8px;
    padding: 12px 16px;
    margin-bottom: 16px;
    .meta-item {
      .meta-label {
        display: block;
        font-size: 11px;
        color: #8c8c8c;
        margin-bottom: 2px;
      }
      .meta-value {
        display: block;
        font-size: 13px;
        font-weight: 500;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }
    }
  }

  .results-scroll-area {
    max-height: calc(100vh - 380px);
    overflow-y: auto;
    padding-right: 8px;
    
    &::-webkit-scrollbar { width: 6px; }
    &::-webkit-scrollbar-thumb {
      background: rgba(255, 255, 255, 0.1);
      border-radius: 3px;
    }
    &::-webkit-scrollbar-track { background: transparent; }
  }

  .score-bar {
    display: flex;
    align-items: center;
    gap: 20px;
    padding: 16px;
    background: rgba(255, 255, 255, 0.02);
    border-radius: 8px;
    margin-bottom: 16px;

    .score-text { font-size: 24px; font-weight: 700; }
    .score-info {
      .score-label { font-size: 14px; font-weight: 500; margin-bottom: 4px; }
      .review-stats {
        display: flex;
        gap: 14px;
        .stat-item {
          display: flex;
          align-items: center;
          gap: 4px;
          font-size: 12px;
          color: #8c8c8c;
        }
      }
    }
  }

  .review-summary {
    background: rgba(24, 144, 255, 0.06);
    border: 1px solid rgba(24, 144, 255, 0.15);
    border-radius: 8px;
    padding: 14px;
    margin-bottom: 16px;
    h4 { margin: 0 0 6px; color: #1890ff; font-size: 14px; }
    p { margin: 0; line-height: 1.8; font-size: 13px; }
  }

  .review-items {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .review-item {
    border: 1px solid rgba(255, 255, 255, 0.06);
    border-radius: 8px;
    padding: 10px 14px;
    transition: all 0.3s;
    &:hover { border-color: rgba(255, 255, 255, 0.12); }
    &.review-type-pass { border-left: 3px solid #52c41a; }
    &.review-type-warning { border-left: 3px solid #faad14; }
    &.review-type-error { border-left: 3px solid #ff4d4f; }
    &.review-type-suggestion { border-left: 3px solid #1890ff; }

    .item-header {
      display: flex;
      align-items: center;
      gap: 8px;
      margin-bottom: 6px;
    }
    .item-type { display: flex; align-items: center; gap: 4px; }
    .item-case { font-weight: 500; font-size: 13px; }
    .item-content { font-size: 13px; line-height: 1.8; color: rgba(255, 255, 255, 0.75); }
  }
}
</style>
