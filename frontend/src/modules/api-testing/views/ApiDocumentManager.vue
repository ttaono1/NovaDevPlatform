<!--
接口文档管理页面

与"需求文档管理"(views/ai/DocumentManager.vue)完全独立的页面和数据表,
专门存放 OpenAPI spec / 接口 Markdown 文档,供"AI用例生成"页面选用。
-->

<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import type { UploadChangeParam } from 'ant-design-vue'
import {
  UploadOutlined,
  DownloadOutlined,
  DeleteOutlined,
  EditOutlined,
  CloudUploadOutlined,
  FileTextOutlined,
  ApiOutlined,
  EyeOutlined,
  FolderOpenOutlined,
  ReloadOutlined,
  LoadingOutlined,
} from '@ant-design/icons-vue'
import { apiDocumentApi } from '@/api'
import { useProjectStore } from '@/stores/project'
import AiParseFallbackModal from '@/components/api-test/AiParseFallbackModal.vue'

const projectStore = useProjectStore()
const router = useRouter()

interface ApiDocRow {
  id: string
  name: string
  fileType: string
  sourceType: string
  sourceUrl?: string
  size: string
  status: string
  errorMessage?: string
  parsedInterfaceCount: number
  uploadTime: string
  projectId?: string
  docCategory: string
}

const docCategoryLabel: Record<string, string> = {
  api_document: '接口文档',
  common_rule: '规则文档',
}

const loading = ref(false)
const searchText = ref('')
const projectFilter = ref<string | undefined>(undefined)
const previewVisible = ref(false)
const previewContent = ref('')
const previewTitle = ref('')

const documents = ref<ApiDocRow[]>([])
const pagination = ref({
  current: 1,
  pageSize: 10,
  total: 0,
  showSizeChanger: true,
  showTotal: (total: number) => `共 ${total} 条`,
})
const tableScroll = { x: 1300, y: 'calc(100vh - 360px)' }
const selectedRowKeys = ref<string[]>([])

function formatFileSize(bytes: number) {
  if (!bytes) return '0 B'
  const k = 1024
  const sizes = ['B', 'KB', 'MB', 'GB']
  const i = Math.floor(Math.log(bytes) / Math.log(k))
  return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i]
}

const projectNameOf = (projectId?: string) =>
  projectId ? (projectStore.projects.find(p => p.id === projectId)?.name || '未知项目') : '未关联'

const sourceTypeLabel: Record<string, string> = {
  local_upload: '本地上传',
  apifox: 'Apifox',
  feishu_url: '飞书文档',
  url_import: 'URL导入',
}

const statusLabel: Record<string, { text: string; color: string }> = {
  pending: { text: '待解析', color: 'default' },
  parsing: { text: '解析中', color: 'processing' },
  parsed: { text: '已解析', color: 'success' },
  failed: { text: '解析失败', color: 'error' },
}

async function fetchDocuments(isSilent = false) {
  if (!isSilent) loading.value = true
  try {
    const params: any = {
      skip: (pagination.value.current - 1) * pagination.value.pageSize,
      limit: pagination.value.pageSize,
      keyword: searchText.value || undefined,
    }
    if (projectFilter.value === 'none') {
      params.project_id = 'none'
    } else if (projectFilter.value) {
      params.project_id = projectFilter.value
    }
    const res = await apiDocumentApi.list(params) as any
    pagination.value.total = res.total || 0
    documents.value = (res.items || []).map((d: any) => ({
      id: d.id,
      name: d.name,
      fileType: d.file_type,
      sourceType: d.source_type,
      sourceUrl: d.source_url,
      size: formatFileSize(d.file_size || 0),
      status: d.status,
      errorMessage: d.error_message || undefined,
      parsedInterfaceCount: d.parsed_interface_count || 0,
      uploadTime: new Date(d.created_at).toLocaleString(),
      projectId: d.project_id || undefined,
      docCategory: d.doc_category || 'api_document',
    }))
  } catch (e) {
    console.error('Failed to fetch api documents:', e)
  } finally {
    if (!isSilent) loading.value = false
  }
}

// 解析改成后台异步执行:提交后立即返回 status=parsing,这里轮询直到该文档解析完成
// (parsed/failed),完成后再触发提示/AI兜底弹窗,不阻塞、不用整页转圈等结果
const watchedParses = ref<Record<string, 'rule' | 'ai'>>({})
let pollTimer: any = null

function startPolling() {
  if (pollTimer) return
  pollTimer = setInterval(async () => {
    if (!Object.keys(watchedParses.value).length) return
    await fetchDocuments(true)
    for (const docId of Object.keys(watchedParses.value)) {
      const doc = documents.value.find(d => d.id === docId)
      if (!doc) { delete watchedParses.value[docId]; continue }
      if (doc.status === 'parsing') continue
      const kind = watchedParses.value[docId]
      delete watchedParses.value[docId]
      if (doc.status === 'parsed') {
        if (doc.errorMessage) {
          message.warning(`「${doc.name}」${doc.errorMessage}`, 8)
        } else {
          message.success(`「${doc.name}」解析完成,识别到 ${doc.parsedInterfaceCount} 个接口`)
        }
      } else if (doc.status === 'failed') {
        if (kind === 'rule') {
          aiParseErrorMessage.value = doc.errorMessage || '解析失败'
          aiParseTargetDocId.value = docId
          aiParseModalVisible.value = true
        } else {
          message.warning(`「${doc.name}」AI解析仍未成功: ${doc.errorMessage || '未知原因'}`)
        }
      }
    }
  }, 3000)
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

onMounted(async () => {
  // 之前这里没主动加载项目列表,"选择项目"下拉框完全依赖 projectStore 被别的页面
  // (比如项目管理)提前填充过——直接进这个页面(没先去过项目管理)下拉框就是空的,
  // 表现就是"要先切到项目管理再切回来才能看到项目列表"
  if (!projectStore.projects.length) projectStore.fetchProjects()
  await fetchDocuments()
  // 页面刷新/重新进入时,如果有文档还处于上次触发但还没跑完的"解析中",接着轮询它
  for (const d of documents.value) {
    if (d.status === 'parsing') watchedParses.value[d.id] = 'rule'
  }
  if (Object.keys(watchedParses.value).length) startPolling()
})
onUnmounted(stopPolling)

function handleTableChange(pag: any) {
  pagination.value.current = pag.current
  pagination.value.pageSize = pag.pageSize
  fetchDocuments()
}

function handleSearch() {
  pagination.value.current = 1
  fetchDocuments()
}

const columns = [
  { title: '序号', key: 'index', width: 60, align: 'center' },
  { title: '文档名称', dataIndex: 'name', key: 'name', ellipsis: true },
  { title: '类型', dataIndex: 'fileType', key: 'fileType', width: 110 },
  { title: '文档类别', dataIndex: 'docCategory', key: 'docCategory', width: 100 },
  { title: '来源', dataIndex: 'sourceType', key: 'sourceType', width: 100 },
  { title: '所属项目', dataIndex: 'projectId', key: 'project', width: 140 },
  { title: '解析状态', dataIndex: 'status', key: 'status', width: 110 },
  { title: '接口数', dataIndex: 'parsedInterfaceCount', key: 'parsedInterfaceCount', width: 80 },
  { title: '大小', dataIndex: 'size', key: 'size', width: 100 },
  { title: '上传时间', dataIndex: 'uploadTime', key: 'uploadTime', width: 170 },
  { title: '操作', key: 'action', width: 220, fixed: 'right' as const },
]

// ============== 上传(本地) ==============
const uploadModalVisible = ref(false)
const uploadProjectId = ref<string | undefined>(undefined)
const uploadDocCategory = ref('api_document')
const pendingUploadFile = ref<any>(null)

function handleUpload(info: UploadChangeParam) {
  const file = info.file
  if (!file) return
  pendingUploadFile.value = file
  uploadProjectId.value = undefined
  uploadDocCategory.value = 'api_document'
  uploadModalVisible.value = true
}

async function confirmUpload() {
  if (!pendingUploadFile.value) return
  loading.value = true
  try {
    const rawFile = pendingUploadFile.value.originFileObj || pendingUploadFile.value
    await apiDocumentApi.upload(rawFile as File, uploadProjectId.value, uploadDocCategory.value)
    message.success('文档上传成功')
    uploadModalVisible.value = false
    pendingUploadFile.value = null
    fetchDocuments()
  } catch (e: any) {
    message.error('上传失败: ' + (e.message || '未知错误'))
  } finally {
    loading.value = false
  }
}

// ============== 在线导入 ==============
const importModalVisible = ref(false)
const importForm = ref({
  source_type: 'url_import', source_url: '', name: '',
  project_id: undefined as string | undefined, doc_category: 'api_document',
})

function openImportModal() {
  importForm.value = { source_type: 'url_import', source_url: '', name: '', project_id: undefined, doc_category: 'api_document' }
  importModalVisible.value = true
}

async function confirmImport() {
  if (!importForm.value.source_url) {
    message.warning('请输入来源地址')
    return
  }
  loading.value = true
  try {
    await apiDocumentApi.importOnline({
      source_type: importForm.value.source_type,
      source_url: importForm.value.source_url,
      name: importForm.value.name || undefined,
      project_id: importForm.value.project_id,
      doc_category: importForm.value.doc_category,
    })
    message.success('导入成功')
    importModalVisible.value = false
    fetchDocuments()
  } catch (e: any) {
    message.error('导入失败: ' + (e.message || '未知错误'))
  } finally {
    loading.value = false
  }
}

// ============== 编辑文档(所属项目/文档类别) ==============
const editModalVisible = ref(false)
const editingDocId = ref('')
const editProjectId = ref<string | undefined>(undefined)
const editDocCategory = ref('api_document')

function openEditProject(record: ApiDocRow) {
  editingDocId.value = record.id
  editProjectId.value = record.projectId
  editDocCategory.value = record.docCategory
  editModalVisible.value = true
}

async function confirmEditProject() {
  try {
    await apiDocumentApi.updateProject(editingDocId.value, editProjectId.value)
    await apiDocumentApi.updateCategory(editingDocId.value, editDocCategory.value)
    message.success('已更新')
    editModalVisible.value = false
    fetchDocuments()
  } catch (e: any) {
    message.error('更新失败: ' + (e.message || '未知错误'))
  }
}

// ============== 预览/下载/删除/解析 ==============
async function handlePreview(record: ApiDocRow) {
  try {
    const res: any = await apiDocumentApi.preview(record.id)
    previewTitle.value = record.name
    previewContent.value = res.content || '暂无内容'
    previewVisible.value = true
  } catch (e) {
    message.error('无法预览文档')
  }
}

async function handleDownload(record: ApiDocRow) {
  try {
    const res = await apiDocumentApi.download(record.id)
    const url = window.URL.createObjectURL(new Blob([res as any]))
    const link = document.createElement('a')
    link.href = url
    link.setAttribute('download', record.name)
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
  } catch (e) {
    message.error('下载失败')
  }
}

function handleDelete(record: ApiDocRow) {
  Modal.confirm({
    title: '确认删除',
    content: `确定要删除文档「${record.name}」吗？`,
    okText: '删除',
    okType: 'danger',
    cancelText: '取消',
    async onOk() {
      try {
        await apiDocumentApi.delete(record.id)
        message.success('删除成功')
        fetchDocuments()
      } catch (e: any) {
        message.error('删除失败: ' + (e.message || '未知错误'))
      }
    },
  })
}

// 规则解析失败后弹出AI兜底解析弹窗,不自动静默触发(AI调用有成本)
const aiParseModalVisible = ref(false)
const aiParseErrorMessage = ref('')
const aiParseTargetDocId = ref('')

const reparseModalVisible = ref(false)
const reparseRecord = ref<ApiDocRow | null>(null)

function handleReparseRule() {
  if (reparseRecord.value) {
    doParseInterfaceList(reparseRecord.value)
  }
  reparseModalVisible.value = false
}

function handleReparseAi() {
  if (reparseRecord.value) {
    aiParseErrorMessage.value = reparseRecord.value.errorMessage || ''
    aiParseTargetDocId.value = reparseRecord.value.id
    aiParseModalVisible.value = true
  }
  reparseModalVisible.value = false
}

function handleParse(record: ApiDocRow) {
  if (record.docCategory === 'common_rule') {
    Modal.confirm({
      title: '这是一份规则文档',
      content: '规则文档(项目公共规范)不支持在这里解析接口列表,需要前往「接口测试配置」页面进行AI提取。是否现在跳转?',
      okText: '前往接口测试配置',
      cancelText: '取消',
      onOk() {
        router.push('/api-test/settings')
      },
    })
    return
  }
  if (record.status === 'parsed' || record.status === 'failed') {
    reparseRecord.value = record
    reparseModalVisible.value = true
  } else {
    doParseInterfaceList(record)
  }
}

async function doParseInterfaceList(record: ApiDocRow) {
  try {
    await apiDocumentApi.parse(record.id)
    record.status = 'parsing'
    watchedParses.value[record.id] = 'rule'
    startPolling()
    message.info('已提交解析,后台处理中')
  } catch (e: any) {
    message.error('提交解析失败: ' + (e.response?.data?.detail || e.message || '未知错误'))
  }
}

async function handleAiParseConfirm({ modelId, promptContent }: { modelId: string; promptContent: string }) {
  const docId = aiParseTargetDocId.value
  try {
    await apiDocumentApi.parseWithAi(docId, modelId, promptContent)
    const doc = documents.value.find(d => d.id === docId)
    if (doc) doc.status = 'parsing'
    watchedParses.value[docId] = 'ai'
    startPolling()
    aiParseModalVisible.value = false
    message.info('已提交AI解析,后台处理中')
  } catch (e: any) {
    message.error('提交AI解析失败: ' + (e.response?.data?.detail || e.message || '未知错误'))
  }
}

function handleRefresh() {
  fetchDocuments()
}
</script>

<template>
  <div class="api-document-manager">
    <div class="page-header">
      <div class="header-title">
        <FolderOpenOutlined class="header-icon" />
        <div>
          <h2>接口文档管理</h2>
          <p class="header-desc">管理 OpenAPI spec / 接口 Markdown 文档,供"AI用例生成"选用;独立于需求文档管理</p>
        </div>
      </div>
      <a-space>
        <a-button @click="handleRefresh">
          <ReloadOutlined />
          刷新
        </a-button>
        <a-button @click="openImportModal">
          <CloudUploadOutlined />
          在线导入
        </a-button>
        <a-upload
          :show-upload-list="false"
          :before-upload="() => false"
          accept=".yaml,.yml,.json,.md,.markdown,.docx,.pdf"
          @change="handleUpload"
        >
          <a-button type="primary">
            <UploadOutlined />
            上传文档
          </a-button>
        </a-upload>
      </a-space>
    </div>

    <a-card class="content-card">
      <div class="toolbar">
        <a-space>
          <a-input-search
            v-model:value="searchText"
            placeholder="搜索文档名称..."
            style="width: 260px"
            allow-clear
            @search="handleSearch"
            @clear="handleSearch"
          />
          <a-select
            v-model:value="projectFilter"
            placeholder="按项目筛选"
            style="width: 180px"
            allow-clear
            @change="handleSearch"
          >
            <a-select-option value="none">未关联项目</a-select-option>
            <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id">
              {{ p.name }}
            </a-select-option>
          </a-select>
        </a-space>
      </div>

      <a-table
        :columns="columns"
        :data-source="documents"
        :loading="loading"
        :row-selection="{ selectedRowKeys, onChange: (keys: string[]) => selectedRowKeys = keys }"
        row-key="id"
        :scroll="tableScroll"
        :pagination="pagination"
        @change="handleTableChange"
      >
        <template #bodyCell="{ column, record, index }">
          <template v-if="column.key === 'index'">
            {{ (pagination.current - 1) * pagination.pageSize + index + 1 }}
          </template>

          <template v-if="column.key === 'name'">
            <div class="doc-name">
              <component :is="record.fileType?.startsWith('openapi') ? ApiOutlined : FileTextOutlined" />
              <span class="name-text">{{ record.name }}</span>
            </div>
          </template>

          <template v-if="column.key === 'fileType'">
            <a-tag>{{ record.fileType }}</a-tag>
          </template>

          <template v-if="column.key === 'docCategory'">
            <a-tag :color="record.docCategory === 'common_rule' ? 'purple' : 'blue'">
              {{ docCategoryLabel[record.docCategory] || record.docCategory }}
            </a-tag>
          </template>

          <template v-if="column.key === 'sourceType'">
            <a-tooltip :title="record.sourceUrl">
              {{ sourceTypeLabel[record.sourceType] || record.sourceType }}
            </a-tooltip>
          </template>

          <template v-if="column.key === 'project'">
            <a-tag v-if="record.projectId" color="blue">{{ projectNameOf(record.projectId) }}</a-tag>
            <span v-else style="color: #8c8c8c">未关联</span>
          </template>

          <template v-if="column.key === 'status'">
            <a-tooltip :title="record.status === 'failed' ? record.errorMessage : ''">
              <a-tag :color="statusLabel[record.status]?.color || 'default'">
                <template #icon v-if="record.status === 'parsing'"><LoadingOutlined spin /></template>
                {{ statusLabel[record.status]?.text || record.status }}
              </a-tag>
            </a-tooltip>
          </template>

          <template v-if="column.key === 'action'">
            <a-space>
              <a-tooltip title="解析">
                <a-button type="link" size="small" :disabled="record.status === 'parsing'" @click="handleParse(record)">解析</a-button>
              </a-tooltip>
              <a-tooltip title="预览">
                <a-button type="link" size="small" @click="handlePreview(record)">
                  <EyeOutlined />
                </a-button>
              </a-tooltip>
              <a-tooltip title="编辑所属项目">
                <a-button type="link" size="small" @click="openEditProject(record)">
                  <EditOutlined />
                </a-button>
              </a-tooltip>
              <a-tooltip title="下载">
                <a-button type="link" size="small" @click="handleDownload(record)">
                  <DownloadOutlined />
                </a-button>
              </a-tooltip>
              <a-tooltip title="删除">
                <a-button type="link" size="small" danger @click="handleDelete(record)">
                  <DeleteOutlined />
                </a-button>
              </a-tooltip>
            </a-space>
          </template>
        </template>
      </a-table>
    </a-card>

    <!-- 预览弹窗 -->
    <a-modal v-model:open="previewVisible" :title="previewTitle" width="800px" :footer="null" centered>
      <div class="preview-content">
        <pre>{{ previewContent }}</pre>
      </div>
    </a-modal>

    <!-- 上传确认弹窗 -->
    <a-modal
      v-model:open="uploadModalVisible"
      title="上传接口文档"
      @ok="confirmUpload"
      :confirm-loading="loading"
      ok-text="上传"
    >
      <a-form layout="vertical">
        <a-form-item label="文件">
          <span>{{ pendingUploadFile?.name }}</span>
        </a-form-item>
        <a-form-item label="文档类型">
          <a-radio-group v-model:value="uploadDocCategory">
            <a-radio value="api_document">接口文档(解析出接口列表)</a-radio>
            <a-radio value="common_rule">规则文档(项目公共规范,走接口测试配置AI提取)</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item label="所属项目(可选,不选则不关联任何项目)">
          <a-select v-model:value="uploadProjectId" placeholder="不选择任何项目" allow-clear style="width: 100%">
            <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id">
              {{ p.name }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 在线导入弹窗 -->
    <a-modal
      v-model:open="importModalVisible"
      title="在线导入接口文档"
      @ok="confirmImport"
      :confirm-loading="loading"
      ok-text="导入"
    >
      <a-form layout="vertical">
        <a-form-item label="来源类型">
          <a-select v-model:value="importForm.source_type">
            <a-select-option value="url_import">通用URL导入</a-select-option>
            <a-select-option value="apifox">Apifox(阶段五完整支持,当前先记录来源)</a-select-option>
            <a-select-option value="feishu_url">飞书文档(阶段五完整支持,当前先记录来源)</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="文档类型">
          <a-radio-group v-model:value="importForm.doc_category">
            <a-radio value="api_document">接口文档(解析出接口列表)</a-radio>
            <a-radio value="common_rule">规则文档(项目公共规范,走接口测试配置AI提取)</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item label="来源地址" required>
          <a-input v-model:value="importForm.source_url" placeholder="https://..." />
        </a-form-item>
        <a-form-item label="文档名称(可选)">
          <a-input v-model:value="importForm.name" placeholder="不填则从地址推断" />
        </a-form-item>
        <a-form-item label="所属项目(可选)">
          <a-select v-model:value="importForm.project_id" placeholder="不选择任何项目" allow-clear style="width: 100%">
            <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id">
              {{ p.name }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 编辑文档弹窗 -->
    <a-modal v-model:open="editModalVisible" title="编辑文档" @ok="confirmEditProject" ok-text="保存">
      <a-form layout="vertical">
        <a-form-item label="文档类型">
          <a-radio-group v-model:value="editDocCategory">
            <a-radio value="api_document">接口文档(解析出接口列表)</a-radio>
            <a-radio value="common_rule">规则文档(项目公共规范,走接口测试配置AI提取)</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item label="所属项目(可清空)">
          <a-select v-model:value="editProjectId" placeholder="不关联任何项目" allow-clear style="width: 100%">
            <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id">
              {{ p.name }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 重新解析选择弹窗 -->
    <a-modal
      v-model:open="reparseModalVisible"
      title="重新解析提示"
      :footer="null"
      width="450px"
      centered
    >
      <div style="margin-bottom: 24px; font-size: 14px; line-height: 1.6;">
        <p>该文档已进行过解析（当前状态：<b>{{ reparseRecord?.status === 'parsed' ? '已解析成功' : '解析失败' }}</b>）。</p>
        <p>如果文档内容有更新，您可以选择使用<b>规则重新解析</b>，或者改用<b>AI 重新解析</b>以获得更好的识别效果。</p>
      </div>
      <div style="display: flex; justify-content: flex-end; gap: 12px">
        <a-button @click="reparseModalVisible = false">取消</a-button>
        <a-button type="dashed" @click="handleReparseRule">规则重新解析</a-button>
        <a-button type="primary" @click="handleReparseAi">AI 重新解析</a-button>
      </div>
    </a-modal>

    <AiParseFallbackModal
      v-model:open="aiParseModalVisible"
      :error-message="aiParseErrorMessage"
      category="api_spec_parse"
      default-prompt-type="api_ai_parse_interface_list"
      @confirm="handleAiParseConfirm"
    />
  </div>
</template>

<style lang="less" scoped>
.api-document-manager {
  .page-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    margin-bottom: 24px;

    .header-title {
      display: flex;
      align-items: center;
      gap: 12px;

      .header-icon {
        font-size: 28px;
        color: #1890ff;
        background: rgba(24, 144, 255, 0.1);
        padding: 10px;
        border-radius: 10px;
      }

      h2 {
        margin: 0;
        font-size: 20px;
        font-weight: 600;
      }

      .header-desc {
        margin: 2px 0 0;
        color: #8c8c8c;
        font-size: 13px;
      }
    }
  }

  .content-card {
    border-radius: 8px;
  }

  .toolbar {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 16px;
  }

  .doc-name {
    display: flex;
    align-items: center;
    gap: 8px;

    .name-text {
      font-weight: 500;
    }
  }

  .preview-content {
    max-height: 65vh;
    overflow-y: auto;
    padding: 16px;
    background: #141414;
    border-radius: 8px;

    pre {
      white-space: pre-wrap;
      word-break: break-all;
      color: rgba(255, 255, 255, 0.85);
      margin: 0;
    }
  }
}
</style>
