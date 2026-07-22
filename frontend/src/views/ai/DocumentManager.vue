<!--
文档管理页面

功能：
- 文档列表（表格展示已上传文档，含文件名、格式、大小、上传时间）
- 上传文档（PDF/Word/TXT/MD），支持同名覆盖
- 文档下载/导出
- 选择文档用于 AI 用例生成
-->

<script setup lang="ts">
import { ref, computed } from 'vue'
import { message, Modal } from 'ant-design-vue'
import type { UploadChangeParam } from 'ant-design-vue'
import {
  UploadOutlined,
  DownloadOutlined,
  DeleteOutlined,
  EditOutlined,
  FileTextOutlined,
  FilePdfOutlined,
  FileWordOutlined,
  FileMarkdownOutlined,
  EyeOutlined,
  FolderOpenOutlined,
  ReloadOutlined,
} from '@ant-design/icons-vue'
import { documentApi } from '@/api'
import { useProjectStore } from '@/stores/project'
import { onMounted } from 'vue'

const projectStore = useProjectStore()

interface DocFile {
  id: string
  name: string
  format: string
  size: string
  sizeBytes: number
  uploadTime: string
  updatedTime: string
  createdBy: string
  updatedBy: string
  projectId?: string
}

// 项目关联为非强制关联:默认不预填任何项目,用户主动选才算关联,不选就是不关联
const projectFilter = ref<string | undefined>(undefined) // undefined=全部, 'none'=未关联项目, 其余为projectId
const projectNameOf = (projectId?: string) =>
  projectId ? (projectStore.projects.find(p => p.id === projectId)?.name || '未知项目') : '未关联'

// 上传:先弹窗选文件+可选项目,不再点选文件就立即上传
const uploadModalVisible = ref(false)
const uploadProjectId = ref<string | undefined>(undefined)
const pendingUploadFile = ref<any>(null)
const pendingOverwrite = ref(false)

// 编辑归属项目
const editModalVisible = ref(false)
const editingDocId = ref<string>('')
const editProjectId = ref<string | undefined>(undefined)

const loading = ref(false)
const searchText = ref('')
const previewVisible = ref(false)
const previewContent = ref('')
const previewTitle = ref('')

const documents = ref<any[]>([])
const pagination = ref({
  current: 1,
  pageSize: 10,
  total: 0,
  showSizeChanger: true,
  showTotal: (total: number) => `共 ${total} 条`,
})
const tableScroll = { x: 1200, y: 'calc(100vh - 360px)' }

function formatFileSize(bytes: number) {
  if (bytes === 0) return '0 B'
  const k = 1024
  const sizes = ['B', 'KB', 'MB', 'GB']
  const i = Math.floor(Math.log(bytes) / Math.log(k))
  return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i]
}

async function fetchDocuments() {
  loading.value = true
  try {
    const params: any = {
      skip: (pagination.value.current - 1) * pagination.value.pageSize,
      limit: pagination.value.pageSize,
      keyword: searchText.value,
    }
    if (projectFilter.value === 'none') {
      params.project_id = 'none'
    } else if (projectFilter.value) {
      params.project_id = projectFilter.value
    }
    const res = await documentApi.list(params) as any

    pagination.value.total = res.total || 0
    const items = res.items || []

    documents.value = items.map((d: any) => ({
      id: d.id,
      name: d.name,
      format: d.file_type || (d.filename ? d.filename.split('.').pop() : 'AI'),
      size: formatFileSize(d.file_size || 0),
      sizeBytes: d.file_size || 0,
      uploadTime: new Date(d.created_at).toLocaleString(),
      updatedTime: new Date(d.updated_at).toLocaleString(),
      createdBy: d.created_by_name || 'Unknown',
      updatedBy: d.updated_by_name || '-',
      projectId: d.project_id || undefined,
    }))
  } catch (e) {
    console.error('Failed to fetch documents:', e)
  } finally {
    loading.value = false
  }
}

function handleTableChange(pag: any) {
  pagination.value.current = pag.current
  pagination.value.pageSize = pag.pageSize
  fetchDocuments()
}

function handleSearch() {
  pagination.value.current = 1
  fetchDocuments()
}

onMounted(fetchDocuments)

const selectedRowKeys = ref<string[]>([])

const filteredDocuments = computed(() => documents.value)

const formatIcons: Record<string, any> = {
  pdf: FilePdfOutlined,
  docx: FileWordOutlined,
  doc: FileWordOutlined,
  md: FileMarkdownOutlined,
  txt: FileTextOutlined,
}

const formatColors: Record<string, string> = {
  pdf: '#ff4d4f',
  docx: '#1890ff',
  doc: '#1890ff',
  md: '#52c41a',
  txt: '#faad14',
}

const columns = [
  { title: '序号', key: 'index', width: 70, align: 'center' },
  { title: '文档名称', dataIndex: 'name', key: 'name', ellipsis: true },
  { title: '格式', dataIndex: 'format', key: 'format', width: 100 },
  { title: '大小', dataIndex: 'size', key: 'size', width: 100 },
  { title: '所属项目', dataIndex: 'projectId', key: 'project', width: 140 },
  { title: '创建人', dataIndex: 'createdBy', key: 'createdBy', width: 100 },
  { title: '更新人', dataIndex: 'updatedBy', key: 'updatedBy', width: 100 },
  { title: '上传时间', dataIndex: 'uploadTime', key: 'uploadTime', width: 170 },
  { title: '更新时间', dataIndex: 'updatedTime', key: 'updatedTime', width: 170 },
  { title: '操作', key: 'action', width: 200, fixed: 'right' as const },
]

// 选好文件后先弹窗(可选项目),而不是选完文件立即上传——项目默认不预填,由用户主动选择
function handleUpload(info: UploadChangeParam) {
  const file = info.file
  if (!file) return
  pendingUploadFile.value = file
  uploadProjectId.value = undefined
  pendingOverwrite.value = false

  const existingDoc = documents.value.find(d => d.name === file.name?.replace(/\.[^/.]+$/, ''))
  if (existingDoc) {
    pendingOverwrite.value = true
  }
  uploadModalVisible.value = true
}

async function confirmUpload() {
  if (!pendingUploadFile.value) return
  loading.value = true
  try {
    const rawFile = pendingUploadFile.value.originFileObj || pendingUploadFile.value
    // uploadProjectId 未选择时为 undefined,后端不关联任何项目,不做"默认取当前上下文"
    await documentApi.upload(rawFile as File, uploadProjectId.value, false, 'ai')
    message.success('文档上传成功')
    uploadModalVisible.value = false
    pendingUploadFile.value = null
    fetchDocuments()
  } catch (e: any) {
    message.error('上传失败: ' + e.message)
  } finally {
    loading.value = false
  }
}

function openEditProject(record: DocFile) {
  editingDocId.value = record.id
  editProjectId.value = record.projectId
  editModalVisible.value = true
}

async function confirmEditProject() {
  try {
    await documentApi.updateProject(editingDocId.value, editProjectId.value)
    message.success('已更新所属项目')
    editModalVisible.value = false
    fetchDocuments()
  } catch (e: any) {
    message.error('更新失败: ' + (e.message || '未知错误'))
  }
}

async function handleDownload(record: DocFile) {
  try {
    const res = await documentApi.download(record.id)
    const url = window.URL.createObjectURL(new Blob([res as any]))
    const link = document.createElement('a')
    link.href = url
    link.setAttribute('download', `${record.name}.${record.format}`)
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    message.success('下载开始')
  } catch (e) {
    message.error('下载失败')
  }
}

async function handlePreview(record: DocFile) {
  try {
    const res: any = await documentApi.preview(record.id)
    previewTitle.value = record.name
    previewContent.value = res.content || '暂无内容'
    previewVisible.value = true
  } catch (e) {
    message.error('无法预览文档')
  }
}

function handleDelete(record: DocFile) {
  Modal.confirm({
    title: '确认删除',
    content: `确定要删除文档「${record.name}」吗？`,
    okText: '删除',
    okType: 'danger',
    cancelText: '取消',
    async onOk() {
      try {
        await documentApi.delete(record.id)
        message.success('删除成功')
        documents.value = documents.value.filter(d => d.id !== record.id)
      } catch (e: any) {
        message.error('删除失败: ' + (e.message || '未知错误'))
      }
    },
  })
}

function handleBatchDelete() {
  if (selectedRowKeys.value.length === 0) {
    message.warning('请选择要删除的文档')
    return
  }
  Modal.confirm({
    title: '批量删除',
    content: `确定要删除选中的 ${selectedRowKeys.value.length} 个文档吗？`,
    okText: '删除',
    okType: 'danger',
    cancelText: '取消',
    async onOk() {
      try {
        await documentApi.batchDelete(selectedRowKeys.value)
        documents.value = documents.value.filter(d => !selectedRowKeys.value.includes(d.id))
        selectedRowKeys.value = []
        message.success('批量删除成功')
      } catch (e: any) {
        message.error('批量删除失败: ' + (e.message || '未知错误'))
      }
    },
  })
}

function handleRefresh() {
  loading.value = true
  setTimeout(() => {
    loading.value = false
    message.success('刷新完成')
  }, 500)
}
</script>

<template>
  <div class="document-manager">
    <!-- 页面标题 -->
    <div class="page-header">
      <div class="header-title">
        <FolderOpenOutlined class="header-icon" />
        <div>
          <h2>文档管理</h2>
          <p class="header-desc">管理需求文档，支持 PDF、Word、TXT、Markdown 格式</p>
        </div>
      </div>
      <a-space>
        <a-button @click="handleRefresh">
          <ReloadOutlined />
          刷新
        </a-button>
        <a-upload
          :show-upload-list="false"
          :before-upload="() => false"
          :multiple="true"
          accept=".pdf,.doc,.docx,.txt,.md"
          @change="handleUpload"
        >
          <a-button type="primary">
            <UploadOutlined />
            上传文档
          </a-button>
        </a-upload>
      </a-space>
    </div>

    <!-- 工具栏 -->
    <a-card class="content-card">
      <div class="toolbar">
        <a-space>
          <a-input-search
            v-model:value="searchText"
            placeholder="搜索文档名称..."
            style="width: 300px"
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
          <a-button
            v-if="selectedRowKeys.length > 0"
            danger 
            @click="handleBatchDelete"
          >
            <DeleteOutlined />
            批量删除 ({{ selectedRowKeys.length }})
          </a-button>
        </a-space>
        <div class="toolbar-info">
          共 {{ filteredDocuments.length }} 个文档
        </div>
      </div>

      <!-- 文档列表 -->
      <a-table
        :columns="columns"
        :data-source="filteredDocuments"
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
              <component
                :is="formatIcons[record.format] || FileTextOutlined"
                :style="{ color: formatColors[record.format] || '#888', fontSize: '18px' }"
              />
              <span class="name-text">{{ record.name }}</span>
            </div>
          </template>
          
          <template v-if="column.key === 'format'">
            <a-tag :color="formatColors[record.format] || 'default'">
              {{ record.format.toUpperCase() }}
            </a-tag>
          </template>

          <template v-if="column.key === 'project'">
            <a-tag v-if="record.projectId" color="blue">{{ projectNameOf(record.projectId) }}</a-tag>
            <span v-else style="color: #8c8c8c">未关联</span>
          </template>

          <template v-if="column.key === 'action'">
            <a-space>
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

    <!-- 文档预览弹窗 -->
    <a-modal
      v-model:open="previewVisible"
      :title="previewTitle"
      width="800px"
      :footer="null"
      centered
    >
      <div class="preview-content" style="max-height: 60vh; overflow-y: auto; padding: 16px; background: #141414; border-radius: 8px;">
        <pre style="white-space: pre-wrap; word-break: break-all; color: rgba(255, 255, 255, 0.85); margin: 0;">{{ previewContent }}</pre>
      </div>
    </a-modal>

    <!-- 上传确认弹窗:项目默认不预填,用户主动选才算关联 -->
    <a-modal
      v-model:open="uploadModalVisible"
      title="上传文档"
      @ok="confirmUpload"
      :confirm-loading="loading"
      ok-text="上传"
    >
      <a-form layout="vertical">
        <a-form-item label="文件">
          <span>{{ pendingUploadFile?.name }}</span>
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

    <!-- 编辑所属项目弹窗 -->
    <a-modal
      v-model:open="editModalVisible"
      title="编辑所属项目"
      @ok="confirmEditProject"
      ok-text="保存"
    >
      <a-form layout="vertical">
        <a-form-item label="所属项目(可清空)">
          <a-select v-model:value="editProjectId" placeholder="不关联任何项目" allow-clear style="width: 100%">
            <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id">
              {{ p.name }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.document-manager {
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

    .toolbar-info {
      color: #8c8c8c;
      font-size: 13px;
    }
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
