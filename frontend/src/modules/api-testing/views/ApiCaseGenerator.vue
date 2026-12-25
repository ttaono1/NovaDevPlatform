<!--
AI用例生成触发页

多步骤向导:步骤1从接口文档管理库选文档 → 步骤2解析结果展示 → 步骤3接口勾选 → 步骤4生成配置。
不复用 views/ai/AIGenerator.vue(业务对象是功能测试用例,和接口自动化用例数据结构不兼容)。
-->

<script setup lang="ts">
import { ref, reactive, computed, onMounted, onUnmounted } from 'vue'
import { message, Modal } from 'ant-design-vue'
import { RobotOutlined } from '@ant-design/icons-vue'
import { useRouter } from 'vue-router'
import { apiDocumentApi, aiApiGenerateApi, settingsApi } from '@/api'
import AiParseFallbackModal from '@/components/api-test/AiParseFallbackModal.vue'
import { useProjectStore } from '@/stores/project'

const router = useRouter()
const projectStore = useProjectStore()

const currentStep = ref(0)
const submitting = ref(false)

// ---- 步骤1: 选择接口文档 ----
const documents = ref<any[]>([])
const selectedDocumentId = ref<string | undefined>(undefined)
const loadingDocuments = ref(false)

async function loadDocuments() {
  loadingDocuments.value = true
  try {
    const res: any = await apiDocumentApi.list({ limit: 200 })
    documents.value = res.items || []
  } finally {
    loadingDocuments.value = false
  }
}
onMounted(() => {
  loadDocuments()
  projectStore.fetchProjects()
})

const selectedDocument = computed(() => documents.value.find(d => d.id === selectedDocumentId.value))

// ---- 步骤2: 解析结果 ----
const parsing = ref(false)
const parsedInterfaces = ref<any[]>([])
// pagination 必须绑定一个稳定的 reactive 对象,不能在模板里直接写内联字面量——
// 内联对象每次父组件重渲染都会是"新的一个",导致 antd-vue 把它当成全新配置,
// 用户切页大小改的 pageSize 会被模板里写死的 pageSize:10 覆盖回去,切了跟没切一样
const parseTablePagination = reactive({
  current: 1, pageSize: 10, showSizeChanger: true,
  pageSizeOptions: ['10', '20', '50', '100'],
  showTotal: (total: number) => `共 ${total} 条`,
})
const parseError = ref('')
const aiParseModalVisible = ref(false)

// 解析(规则/AI)都是后台异步执行的:提交后文档立即变成 status=parsing,提交接口本身
// 秒回,不代表解析完成。提交成功就提示"已开始解析"、AI弹窗直接关掉,不卡在这里等结果——
// 真正的结果靠下面这个后台轮询捞回来,跑完自动刷新本页状态,不用用户干等
let parsePollTimer: any = null
let activeParseKind: 'rule' | 'ai' | null = null

function startParsePolling() {
  if (parsePollTimer) return
  parsePollTimer = setInterval(async () => {
    if (!activeParseKind || !selectedDocumentId.value) return
    const doc: any = await apiDocumentApi.get(selectedDocumentId.value)
    if (doc.status === 'parsing') return
    const kind = activeParseKind
    activeParseKind = null
    clearInterval(parsePollTimer)
    parsePollTimer = null
    parsing.value = false
    if (doc.status === 'failed') {
      parseError.value = doc.error_message || '解析失败'
      parsedInterfaces.value = doc.parsed_interfaces || []
      message.error((kind === 'ai' ? 'AI解析失败: ' : '解析失败: ') + parseError.value, 8)
    } else {
      parsedInterfaces.value = doc.parsed_interfaces || []
      if (doc.error_message) {
        parseError.value = doc.error_message
        message.warning(doc.error_message, 8)
      } else {
        parseError.value = ''
        message.success(`${kind === 'ai' ? 'AI ' : ''}解析完成,识别到 ${doc.parsed_interface_count} 个接口`)
      }
    }
  }, 2000)
}

onUnmounted(() => {
  if (parsePollTimer) clearInterval(parsePollTimer)
})

async function doParse() {
  if (!selectedDocumentId.value) return
  parseError.value = ''
  try {
    await apiDocumentApi.parse(selectedDocumentId.value)
    parsing.value = true
    activeParseKind = 'rule'
    startParsePolling()
    message.info('已开始解析,完成后会自动刷新')
  } catch (e: any) {
    parseError.value = e.response?.data?.detail || e.message || '提交解析失败'
  }
}

function handleAiParseClick() {
  if (parsedInterfaces.value.length > 0) {
    Modal.confirm({
      title: 'AI 重新解析提示',
      content: `该文档当前已成功解析出 ${parsedInterfaces.value.length} 个接口。规范的 Markdown/OpenAPI 文档推荐直接使用规则解析结果；超大文档单次 AI 解析容易受大模型输出 Token (4096) 限制。是否仍确定要使用 AI 重新解析？`,
      okText: '确定',
      cancelText: '取消',
      onOk() {
        aiParseModalVisible.value = true
      }
    })
  } else {
    aiParseModalVisible.value = true
  }
}

async function handleAiParseConfirm({ modelId, promptContent }: { modelId: string; promptContent: string }) {
  if (!selectedDocumentId.value) return
  try {
    await apiDocumentApi.parseWithAi(selectedDocumentId.value, modelId, promptContent)
    parsing.value = true
    activeParseKind = 'ai'
    startParsePolling()
    aiParseModalVisible.value = false
    message.info('已经开始解析')
  } catch (e: any) {
    message.error('提交AI解析失败: ' + (e.response?.data?.detail || e.message || '未知错误'))
  }
}

// ---- 步骤3: 接口勾选 ----
const selectedInterfaceKeys = ref<any[]>([])
const selectTablePagination = reactive({
  current: 1, pageSize: 10, showSizeChanger: true,
  pageSizeOptions: ['10', '20', '50', '100'],
  showTotal: (total: number) => `共 ${total} 条`,
})
const selectedInterfaces = computed(() => selectedInterfaceKeys.value.map(i => parsedInterfaces.value[i]))

function onSelectChange(keys: any[]) {
  selectedInterfaceKeys.value = keys
}

// 全选/取消全选:parsedInterfaces 是全量内存数据(表格仅前端分页),
// 全选=把所有接口的索引都勾上,避免用户一页一页勾
const allSelected = computed(() => parsedInterfaces.value.length > 0 && selectedInterfaceKeys.value.length === parsedInterfaces.value.length)

function toggleSelectAll() {
  if (allSelected.value) {
    selectedInterfaceKeys.value = []
  } else {
    selectedInterfaceKeys.value = parsedInterfaces.value.map((_, idx) => idx)
  }
}

// ---- 步骤4: 生成配置 ----
const caseTypeOptions = [
  { label: '正向', value: 'positive' },
  { label: '负向', value: 'negative' },
  { label: '边界', value: 'boundary' },
  { label: '异常', value: 'exception' },
]
const caseTypeFilter = ref<string[]>(['positive', 'negative', 'boundary', 'exception'])
const customCounts = ref<Record<string, number>>({
  positive: 2,
  negative: 3,
  boundary: 2,
  exception: 2
})

function onCaseTypeChange(value: string, checked: boolean) {
  if (checked) {
    if (!caseTypeFilter.value.includes(value)) {
      caseTypeFilter.value.push(value)
    }
  } else {
    caseTypeFilter.value = caseTypeFilter.value.filter(v => v !== value)
  }
}

const modelId = ref<string | undefined>(undefined)
const promptId = ref<string | undefined>(undefined)
const targetConcurrency = ref<number>(3)
// 数组里的值要么是特殊常量 PUBLIC_RULE_SOURCE(应用公共规则),要么是某个具体项目的 id;
// 最多只有一个具体项目会生效(success_code/response_envelope 这类字段本质是单个项目的配置,
// 选中多个具体项目没有意义),"公共"是可以叠加的独立开关
const PUBLIC_RULE_SOURCE = '__public__'
// 默认勾选"公共",文档关联了项目时在此基础上叠加该项目,而不是替换掉"公共"
const targetRuleSources = ref<string[]>([PUBLIC_RULE_SOURCE])
const availableModels = ref<any[]>([])
// 按分类(api_case_generation)过滤可选提示词,不再硬编码type白名单——这个分类目前有4个
// type,除了原来这两个(单接口用例生成/正向种子)还包含断言规则生成/鉴权越权场景生成
// (这两个是"占位导入,暂未接入"的,内容格式跟这里期望解析的用例列表不是一回事,选了大概率
// 生成不出预期结果)。用户手动选择时能看到完整名称区分,风险可控,不做限制
const availablePrompts = ref<any[]>([])
const GENERATE_PROMPT_CATEGORY = 'api_case_generation'
let step4OptionsLoaded = false

async function loadStep4Options() {
  if (selectedDocument.value?.project_id && !targetRuleSources.value.includes(selectedDocument.value.project_id)) {
    targetRuleSources.value = [...targetRuleSources.value, selectedDocument.value.project_id]
  }
  if (step4OptionsLoaded) return
  step4OptionsLoaded = true
  try {
    const [models, prompts]: [any[], any[]] = await Promise.all([
      settingsApi.listAiModels(),
      settingsApi.listPrompts(),
    ])
    availableModels.value = models
    modelId.value = (models.find((m: any) => m.is_default_generate) || models[0])?.id
    availablePrompts.value = prompts.filter((p: any) => p.category === GENERATE_PROMPT_CATEGORY)
    promptId.value = availablePrompts.value.find((p: any) => p.type === 'api_generate_single' && p.is_default)?.id
  } catch { /* ignore */ }
}

function onPromptChange(id: string) {
  const p = availablePrompts.value.find((item: any) => item.id === id)
  if (p?.type === 'api_generate_single_positive') {
    caseTypeFilter.value = ['positive']
  }
}

const steps = [
  { title: '选择接口文档' },
  { title: '解析文档' },
  { title: '勾选接口' },
  { title: '生成配置' },
]

function nextStep() {
  if (currentStep.value === 0 && !selectedDocumentId.value) {
    message.warning('请先选择一个接口文档')
    return
  }
  if (currentStep.value === 0) {
    // 文档之前已经解析过(接口文档管理导入/编辑时会缓存 parsed_interfaces),
    // 直接用缓存,不强制重新解析——对齐 api-test "本地specs直接读缓存"的模式
    const doc = selectedDocument.value
    if (doc?.status === 'parsed' && doc?.parsed_interfaces?.length) {
      parsedInterfaces.value = doc.parsed_interfaces
    } else {
      parsedInterfaces.value = []
    }
  }
  if (currentStep.value === 1) {
    if (!parsedInterfaces.value.length) {
      message.warning('请先解析文档,确认能识别到接口')
      return
    }
  }
  if (currentStep.value === 2 && !selectedInterfaceKeys.value.length) {
    message.warning('请至少勾选一个接口')
    return
  }
  if (currentStep.value === 2) {
    loadStep4Options()
  }
  currentStep.value += 1
}

function prevStep() {
  currentStep.value -= 1
}

async function submitGeneration() {
  submitting.value = true
  try {
    const countsPayload: Record<string, any> = {}
    caseTypeFilter.value.forEach(type => {
      countsPayload[type] = { min: customCounts.value[type] || 1 }
    })

    const includePublicRules = targetRuleSources.value.includes(PUBLIC_RULE_SOURCE)
    const targetProjectId = targetRuleSources.value.find(v => v !== PUBLIC_RULE_SOURCE) || null

    await aiApiGenerateApi.createTask({
      document_id: selectedDocumentId.value,
      model_id: modelId.value,
      prompt_id: promptId.value,
      selected_interfaces: selectedInterfaces.value,
      case_type_filter: caseTypeFilter.value,
      count_range: countsPayload,
      project_id: targetProjectId,
      include_public_rules: includePublicRules,
      concurrency: targetConcurrency.value,
    })
    message.success('已提交生成任务,请在"AI生成记录"中查看进度')
    router.push('/api-test/generation-records')
  } catch (e: any) {
    message.error('生成失败: ' + (e.response?.data?.detail || e.message || '未知错误'))
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="api-case-generator">
    <div class="page-header">
      <RobotOutlined class="header-icon" />
      <div>
        <h2>AI用例生成</h2>
        <p class="header-desc">从接口文档生成接口自动化测试用例,阶段一仅支持单接口生成</p>
      </div>
    </div>

    <a-card>
      <a-steps :current="currentStep" :items="steps" style="margin-bottom: 32px" />

      <!-- 步骤1 -->
      <div v-if="currentStep === 0">
        <a-alert
          v-if="!documents.length && !loadingDocuments"
          type="info"
          message="接口文档库为空"
          description="请先前往「接口文档管理」上传或导入文档"
          show-icon
          style="margin-bottom: 16px"
        />
        <a-radio-group v-model:value="selectedDocumentId" style="width: 100%">
          <a-list :data-source="documents" :loading="loadingDocuments">
            <template #renderItem="{ item }">
              <a-list-item>
                <a-radio :value="item.id">
                  <b>{{ item.name }}</b>
                  <a-tag style="margin-left: 8px">{{ item.file_type }}</a-tag>
                  <span style="color: #8c8c8c; margin-left: 8px">已解析接口数: {{ item.parsed_interface_count }}</span>
                </a-radio>
              </a-list-item>
            </template>
          </a-list>
        </a-radio-group>
      </div>

      <!-- 步骤2 -->
      <div v-else-if="currentStep === 1">
        <a-alert
          v-if="parsedInterfaces.length"
          type="success"
          :message="`已使用缓存的解析结果,共 ${parsedInterfaces.length} 个接口(文档导入/上次解析时已缓存,不需要重新解析)`"
          show-icon
          style="margin-bottom: 16px"
        />
        <a-space>
          <a-button :loading="parsing" @click="doParse">{{ parsedInterfaces.length ? '重新解析' : '开始解析' }}</a-button>
          <a-button v-if="parsedInterfaces.length || parseError" @click="handleAiParseClick">AI解析</a-button>
        </a-space>
        <a-alert v-if="parseError" type="error" :message="parseError" show-icon style="margin-top: 16px" />
        <div v-if="parsedInterfaces.length" style="margin-top: 16px; margin-bottom: 8px; color: #595959">
          共解析出 <b>{{ parsedInterfaces.length }}</b> 个接口
        </div>
        <a-table
          v-if="parsedInterfaces.length"
          :data-source="parsedInterfaces"
          :columns="[
            { title: '接口名', dataIndex: 'name', ellipsis: true },
            { title: 'Method', dataIndex: 'method', width: 100 },
            { title: 'Path', dataIndex: 'path', ellipsis: true },
            { title: '模块', dataIndex: 'module', width: 140 },
          ]"
          row-key="path"
          size="small"
          :scroll="{ y: 500, x: 'max-content' }"
          :pagination="parseTablePagination"
          @change="(pag: any) => { parseTablePagination.current = pag.current; parseTablePagination.pageSize = pag.pageSize }"
        />
      </div>

      <!-- 步骤3 -->
      <div v-else-if="currentStep === 2">
        <div style="margin-bottom: 8px; color: #595959">
          共 <b>{{ parsedInterfaces.length }}</b> 个接口,已勾选 <b :style="{ color: selectedInterfaceKeys.length ? '#1677ff' : undefined }">{{ selectedInterfaceKeys.length }}</b> 个
          <a-button type="link" size="small" @click="toggleSelectAll" style="padding: 0 0 0 8px">
            {{ allSelected ? '取消全选' : '全选' }}
          </a-button>
        </div>
        <a-table
          :data-source="parsedInterfaces.map((it, idx) => ({ ...it, _idx: idx }))"
          :columns="[
            { title: '接口名', dataIndex: 'name', ellipsis: true },
            { title: 'Method', dataIndex: 'method', width: 100 },
            { title: 'Path', dataIndex: 'path', ellipsis: true },
            { title: '模块', dataIndex: 'module', width: 140 },
          ]"
          :row-selection="{
            selectedRowKeys: selectedInterfaceKeys,
            onChange: onSelectChange
          }"
          row-key="_idx"
          size="small"
          :scroll="{ y: 500, x: 'max-content' }"
          :pagination="selectTablePagination"
          @change="(pag: any) => { selectTablePagination.current = pag.current; selectTablePagination.pageSize = pag.pageSize }"
        />
      </div>

      <!-- 步骤4 -->
      <div v-else-if="currentStep === 3">
        <a-alert
          type="info"
          :message="`当前文档:${selectedDocument?.name || '-'}  |  已勾选接口数:${selectedInterfaces.length}`"
          show-icon
          style="margin-bottom: 16px"
        />
        <a-form layout="vertical">
          <a-form-item label="选择AI大模型" required>
            <a-select v-model:value="modelId" placeholder="选择用于生成的AI大模型" style="width: 100%">
              <a-select-option v-for="m in availableModels" :key="m.id" :value="m.id">
                {{ m.name }}({{ m.provider }}/{{ m.model }})
              </a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="并发数量（同时处理的接口个数，1-5，根据所选模型的限流承受能力调整）">
            <a-input-number v-model:value="targetConcurrency" :min="1" :max="5" style="width: 100%" />
          </a-form-item>
          <a-form-item label="选择提示词" required>
            <a-select v-model:value="promptId" placeholder="选择用于生成的提示词模板" style="width: 100%" @change="onPromptChange">
              <a-select-option v-for="p in availablePrompts" :key="p.id" :value="p.id">
                {{ p.name }}
              </a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="应用规则配置（选填，可多选）">
            <a-select
              v-model:value="targetRuleSources"
              mode="multiple"
              placeholder="选择要应用的规则来源（错误码/请求头/响应壳/签名规则），清空表示不应用任何规则"
              allow-clear
              style="width: 100%"
            >
              <a-select-option :value="PUBLIC_RULE_SOURCE">公共</a-select-option>
              <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id">
                {{ p.name }}
              </a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="用例类型及数量要求">
            <div style="display: flex; flex-direction: column; gap: 12px;">
              <div v-for="opt in caseTypeOptions" :key="opt.value" style="display: flex; align-items: center; gap: 16px;">
                <a-checkbox
                  :checked="caseTypeFilter.includes(opt.value)"
                  @change="(e: any) => onCaseTypeChange(opt.value, e.target.checked)"
                  style="min-width: 80px;"
                >
                  {{ opt.label }}
                </a-checkbox>
                <div style="display: flex; align-items: center; gap: 8px;">
                  <span style="font-size: 13px; color: #8c8c8c;">生成数量下限:</span>
                  <a-input-number
                    v-model:value="customCounts[opt.value]"
                    :min="1"
                    :max="20"
                    :disabled="!caseTypeFilter.includes(opt.value)"
                    size="small"
                    style="width: 80px;"
                  />
                </div>
              </div>
            </div>
          </a-form-item>
          <a-form-item label="已选接口">
            <a-tag v-for="it in selectedInterfaces" :key="it.path">{{ it.name }}</a-tag>
          </a-form-item>
        </a-form>
      </div>

      <div class="step-actions">
        <a-button v-if="currentStep > 0" @click="prevStep">上一步</a-button>
        <a-button v-if="currentStep < 3" type="primary" @click="nextStep">下一步</a-button>
        <a-button v-else type="primary" :loading="submitting" @click="submitGeneration">发起生成</a-button>
      </div>
    </a-card>

    <!-- 规则解析失败后的AI兜底解析弹窗 -->
    <AiParseFallbackModal
      v-model:open="aiParseModalVisible"
      :error-message="parseError"
      @confirm="handleAiParseConfirm"
    />
  </div>
</template>

<style lang="less" scoped>
.api-case-generator {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow-y: auto;
  padding-right: 8px; /* 留出滚动条空间，防止贴边 */
  padding-bottom: 24px; /* 底部呼吸空间 */

  .page-header {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-bottom: 24px;

    .header-icon {
      font-size: 28px;
      color: #1890ff;
      background: rgba(24, 144, 255, 0.1);
      padding: 10px;
      border-radius: 10px;
    }

    h2 { margin: 0; font-size: 20px; font-weight: 600; }
    .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
  }

  .step-actions {
    margin-top: 24px;
    display: flex;
    gap: 12px;
    justify-content: flex-end;
  }
}
</style>
