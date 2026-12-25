<script setup lang="ts">
/**
 * 版本管理页面
 */
import { ref, onMounted, computed } from 'vue'
import { useProjectStore } from '@/stores/project'
import { useUserStore } from '@/stores/user'
import { versionApi } from '@/api'
import { PlusOutlined, EditOutlined, DeleteOutlined, CopyOutlined, SearchOutlined } from '@ant-design/icons-vue'
import { message, Modal } from 'ant-design-vue'
import { type Version, ProjectStatus } from '@/types'
import dayjs from 'dayjs'

const projectStore = useProjectStore()
const userStore = useUserStore()
const versions = ref<Version[]>([])
const loading = ref(false)

const pagination = ref({
  current: 1,
  pageSize: 10,
  showSizeChanger: true,
  showQuickJumper: true,
})

function handleTableChange(pag: any) {
  pagination.value.current = pag.current
  pagination.value.pageSize = pag.pageSize
}

const modalVisible = ref(false)
const isEditing = ref(false)
const formModel = ref<any>({
  id: '',
  version_number: '',
  version_name: '',
  project_id: '',
  product_name: '',
  project_manager: '',
  product_manager: '',
  dev_manager: '',
  test_manager: '',
  status: 'new',
})

const copyModalVisible = ref(false)
const copyCount = ref(1)
const sourceVersion = ref<Version | null>(null)

onMounted(async () => {
    loading.value = true
    try {
        await projectStore.fetchProjects()
        await fetchVersions()
    } finally {
        loading.value = false
    }
})

async function fetchVersions() {
    loading.value = true
    try {
        versions.value = await versionApi.list()
    } catch (e: any) {
        message.error('获取版本列表失败')
    } finally {
        loading.value = false
    }
}

function handleCreate() {
  isEditing.value = false
  formModel.value = {
    id: '',
    version_number: '',
    version_name: '',
    project_id: projectStore.currentProjectId || '',
    product_name: '',
    project_manager: '',
    product_manager: '',
    dev_manager: '',
    test_manager: '',
    status: 'new',
  }
  modalVisible.value = true
}

function handleEdit(record: Version) {
  isEditing.value = true
  formModel.value = { ...record }
  modalVisible.value = true
}

async function handleOk() {
  try {
    if (isEditing.value) {
      await versionApi.update(formModel.value.id, formModel.value)
      message.success('更新成功')
    } else {
      await versionApi.create(formModel.value)
      message.success('创建成功')
    }
    modalVisible.value = false
    fetchVersions()
  } catch (error: any) {
    message.error(error.message || '操作失败')
  }
}

async function handleStatusChange(record: Version, newStatus: string) {
  try {
    await versionApi.update(record.id, { status: newStatus } as any)
    message.success('状态更新成功')
    fetchVersions()
  } catch (error: any) {
    message.error(error.message || '状态更新失败')
  }
}

function handleCopy(record: Version) {
  sourceVersion.value = record
  copyCount.value = 1
  copyModalVisible.value = true
}

async function handleCopyOk() {
  if (!sourceVersion.value) return
  try {
    loading.value = true
    await versionApi.copy(sourceVersion.value.id, copyCount.value)
    message.success(`成功复制 ${copyCount.value} 个版本`)
    copyModalVisible.value = false
    fetchVersions()
  } catch (error: any) {
    message.error(error.message || '复制失败')
  } finally {
    loading.value = false
  }
}

async function handleDelete(id: string) {
  Modal.confirm({
    title: '确认删除',
    content: '确定要删除该版本吗？此操作不可恢复。',
    okText: '确认',
    cancelText: '取消',
    async onOk() {
        try {
            await versionApi.delete(id)
            message.success('删除成功')
            fetchVersions()
        } catch (error: any) {
            message.error(error.message || '删除失败')
        }
    }
  })
}

const columns = computed(() => [
  { title: '序号', key: 'serial_number', width: 80, fixed: 'left' },
  { 
    title: '版本号', 
    dataIndex: 'version_number', 
    key: 'version_number', 
    width: 120, 
    resizable: true,
    customFilterDropdown: true,
    onFilter: (value: string, record: Version) => 
      record.version_number?.toString().toLowerCase().includes(value.toLowerCase())
  },
  { 
    title: '版本名称', 
    dataIndex: 'version_name', 
    key: 'version_name', 
    width: 200, 
    resizable: true,
    customFilterDropdown: true,
    onFilter: (value: string, record: Version) => 
      record.version_name?.toString().toLowerCase().includes(value.toLowerCase())
  },
  { 
    title: '关联项目', 
    dataIndex: 'project_id', 
    key: 'project_id', 
    width: 150, 
    resizable: true,
    filters: projectStore.projects.map(p => ({ text: p.name, value: p.id })),
    onFilter: (value: string, record: Version) => record.project_id === value
  },
  { 
    title: '状态', 
    dataIndex: 'status', 
    key: 'status', 
    width: 120, 
    resizable: true,
    filters: statusOptions.map(opt => ({ text: opt.label, value: opt.value })),
    onFilter: (value: string, record: Version) => record.status === value
  },
  { 
    title: '关联产品', 
    dataIndex: 'product_name', 
    key: 'product_name', 
    width: 150, 
    resizable: true,
    customFilterDropdown: true,
    onFilter: (value: string, record: Version) => 
      record.product_name?.toString().toLowerCase().includes(value.toLowerCase())
  },
  { 
    title: '项目经理', 
    dataIndex: 'project_manager', 
    key: 'project_manager', 
    width: 120, 
    resizable: true,
    customFilterDropdown: true,
    onFilter: (value: string, record: Version) => 
      record.project_manager?.toString().toLowerCase().includes(value.toLowerCase())
  },
  { 
    title: '产品经理', 
    dataIndex: 'product_manager', 
    key: 'product_manager', 
    width: 120, 
    resizable: true,
    customFilterDropdown: true,
    onFilter: (value: string, record: Version) => 
      record.product_manager?.toString().toLowerCase().includes(value.toLowerCase())
  },
  { 
    title: '开发经理', 
    dataIndex: 'dev_manager', 
    key: 'dev_manager', 
    width: 120, 
    resizable: true,
    customFilterDropdown: true,
    onFilter: (value: string, record: Version) => 
      record.dev_manager?.toString().toLowerCase().includes(value.toLowerCase())
  },
  { 
    title: '测试经理', 
    dataIndex: 'test_manager', 
    key: 'test_manager', 
    width: 120, 
    resizable: true,
    customFilterDropdown: true,
    onFilter: (value: string, record: Version) => 
      record.test_manager?.toString().toLowerCase().includes(value.toLowerCase())
  },
  { title: '创建人', dataIndex: ['created_by', 'username'], key: 'created_by', width: 120, resizable: true },
  { title: '更新人', dataIndex: ['updated_by', 'username'], key: 'updated_by', width: 120, resizable: true },
  { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 180, resizable: true },
  { title: '操作', key: 'action', width: 150, fixed: 'right' },
])

function handleResizeColumn(w: number, col: any) {
  col.width = w
}

const onResizeStart = (e: MouseEvent, column: any) => {
  const startX = e.pageX
  const startWidth = column.width || 100
  
  const onMouseMove = (moveEvent: MouseEvent) => {
    const deltaX = moveEvent.pageX - startX
    column.width = Math.max(startWidth + deltaX, 50)
  }
  
  const onMouseUp = () => {
    document.removeEventListener('mousemove', onMouseMove)
    document.removeEventListener('mouseup', onMouseUp)
    document.body.style.cursor = ''
  }
  
  document.addEventListener('mousemove', onMouseMove)
  document.addEventListener('mouseup', onMouseUp)
  document.body.style.cursor = 'col-resize'
}

const statusOptions = [
  { label: '新建', value: 'new', color: 'blue' },
  { label: '进行中', value: 'in_progress', color: 'processing' },
  { label: '已发布', value: 'published', color: 'success' },
  { label: '已作废', value: 'deprecated', color: 'default' },
]

function getStatusLabel(value: string) {
  return statusOptions.find(opt => opt.value === value)?.label || value
}

function getStatusColor(value: string) {
  return statusOptions.find(opt => opt.value === value)?.color || 'default'
}

function getProjectName(id: string) {
    return projectStore.projects.find(p => p.id === id)?.name || id
}

function formatDate(date: string) {
  if (!date) return ''
  return dayjs(date).format('YYYY-MM-DD HH:mm:ss')
}
</script>

<template>
  <div class="version-management">
    <div class="page-header">
      <div class="header-info">
        <h2>版本管理</h2>
        <span class="subtitle">管理项目的发布迭代版本及其相关负责人</span>
      </div>
      <a-button type="primary" @click="handleCreate" v-if="userStore.hasPermission('mgmt:version:edit')">
        <PlusOutlined />
        新建版本
      </a-button>
    </div>
    
    <a-card :bordered="false" class="table-card">
        <a-table 
          :columns="columns" 
          :data-source="versions"
          :loading="loading"
          row-key="id"
          :pagination="pagination"
          @change="handleTableChange"
          @resizeColumn="handleResizeColumn"
          :scroll="{ x: 'max-content', y: 'calc(100vh - 280px)' }"
        >
          <template #headerCell="{ column }">
            <template v-if="column.resizable">
              <div class="header-cell-resizable">
                <span class="header-cell-text">{{ column.title }}</span>
                <div class="resize-handle" @mousedown.stop="e => onResizeStart(e, column)"></div>
              </div>
            </template>
          </template>

          <template #customFilterDropdown="{ setSelectedKeys, selectedKeys, confirm, clearFilters, column }">
            <div style="padding: 8px">
              <a-input
                :placeholder="`搜索 ${column.title}`"
                :value="selectedKeys[0]"
                style="width: 188px; margin-bottom: 8px; display: block"
                @change="setSelectedKeys(($event.target as any).value ? [($event.target as any).value] : [])"
                @pressEnter="confirm()"
              />
              <a-space>
                <a-button
                  type="primary"
                  size="small"
                  style="width: 90px"
                  @click="confirm()"
                >
                  <template #icon><SearchOutlined /></template>
                  确定
                </a-button>
                <a-button
                  size="small"
                  style="width: 90px"
                  @click="clearFilters({ confirm: true })"
                >
                  重置
                </a-button>
              </a-space>
            </div>
          </template>

          <template #filterIcon="{ filtered }">
            <SearchOutlined :style="{ color: filtered ? '#1890ff' : undefined }" />
          </template>

          <template #bodyCell="{ column, record, text, index }">
            <template v-if="column.key === 'serial_number'">
              {{ (pagination.current - 1) * pagination.pageSize + index + 1 }}
            </template>
            <template v-if="column.key === 'created_at'">
              {{ formatDate(record.created_at) }}
            </template>
            <template v-if="column.key === 'project_id'">
                {{ getProjectName(text) }}
            </template>
            <template v-if="column.key === 'status'">
              <a-popover trigger="click" placement="bottomLeft">
                <template #content>
                  <a-radio-group 
                    :value="record.status" 
                    @update:value="(val: string) => handleStatusChange(record, val)"
                    size="small"
                  >
                    <a-space direction="vertical">
                      <a-radio 
                        v-for="opt in statusOptions" 
                        :key="opt.value" 
                        :value="opt.value"
                        :style="{ color: getStatusColor(opt.value) !== 'default' ? opt.color : 'inherit' }"
                      >
                        {{ opt.label }}
                      </a-radio>
                    </a-space>
                  </a-radio-group>
                </template>
                <div style="cursor: pointer;">
                  <a-tag :color="getStatusColor(record.status)">
                    {{ getStatusLabel(record.status) }} <EditOutlined style="font-size: 10px; margin-left: 4px;" />
                  </a-tag>
                </div>
              </a-popover>
            </template>
            <template v-if="column.key === 'action'">
              <a-space divider>
                <a-button type="link" size="small" @click="handleEdit(record)" v-if="userStore.hasPermission('mgmt:version:edit')">
                  <EditOutlined /> 编辑
                </a-button>
                <a-button type="link" size="small" @click="handleCopy(record)" v-if="userStore.hasPermission('mgmt:version:edit')">
                  <CopyOutlined /> 复制
                </a-button>
                <a-button type="link" size="small" danger @click="handleDelete(record.id)" v-if="userStore.hasPermission('mgmt:version:delete')">
                    <DeleteOutlined /> 删除
                </a-button>
              </a-space>
            </template>
          </template>
        </a-table>
    </a-card>

    <!-- Create/Edit Modal -->
    <a-modal
      v-model:open="modalVisible"
      :title="isEditing ? '编辑版本' : '新建版本'"
      @ok="handleOk"
      :width="600"
    >
      <a-form :model="formModel" layout="horizontal" :label-col="{ span: 6 }" :wrapper-col="{ span: 16 }">
        <a-form-item label="关联项目" required>
          <a-select v-model:value="formModel.project_id" placeholder="请选择项目">
            <a-select-option 
              v-for="p in projectStore.projects.filter(p => p.status === ProjectStatus.IN_PROGRESS || p.status === ProjectStatus.PUBLISHED)" 
              :key="p.id" 
              :value="p.id"
            >
              {{ p.name }} ({{ p.code }})
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="版本号" required>
          <a-input v-model:value="formModel.version_number" placeholder="例如: v1.0.0" />
        </a-form-item>
        <a-form-item label="版本名称" required>
          <a-input v-model:value="formModel.version_name" placeholder="请输入版本名称" />
        </a-form-item>
        <a-form-item label="关联产品">
          <a-input v-model:value="formModel.product_name" placeholder="请输入产品名称" />
        </a-form-item>
        <a-form-item label="项目经理">
          <a-input v-model:value="formModel.project_manager" placeholder="请输入项目经理姓名" />
        </a-form-item>
        <a-form-item label="产品经理">
          <a-input v-model:value="formModel.product_manager" placeholder="请输入产品经理姓名" />
        </a-form-item>
        <a-form-item label="开发经理">
          <a-input v-model:value="formModel.dev_manager" placeholder="请输入开发经理姓名" />
        </a-form-item>
        <a-form-item label="测试经理">
          <a-input v-model:value="formModel.test_manager" placeholder="请输入测试经理姓名" />
        </a-form-item>
        <a-form-item label="版本状态">
          <a-select v-model:value="formModel.status" placeholder="请选择状态">
            <a-select-option v-for="opt in statusOptions" :key="opt.value" :value="opt.value">
              {{ opt.label }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- Copy Modal -->
    <a-modal
      v-model:open="copyModalVisible"
      title="批量复制版本"
      @ok="handleCopyOk"
      :width="400"
      :confirmLoading="loading"
    >
      <div style="padding: 20px 0;">
        <p>源版本: <strong>{{ sourceVersion?.version_number }}</strong></p>
        <a-form layout="vertical">
          <a-form-item label="复制数量 (1-10)">
            <a-input-number v-model:value="copyCount" :min="1" :max="10" style="width: 100%" />
          </a-form-item>
        </a-form>
        <p style="font-size: 12px; color: #888; margin-top: 8px;">
          复制后的版本将根据源版本号尾数自增，并继承基本配置信息。
        </p>
      </div>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.version-management {
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.page-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 24px;
  flex-shrink: 0;
  
  .header-info {
    h2 {
      margin: 0;
      font-size: 24px;
      font-weight: 600;
    }
    .subtitle {
      color: #8c8c8c;
      font-size: 14px;
    }
  }
}

.table-card {
  flex: 1;
  min-height: 0;
  border-radius: 8px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.05);

  :deep(.ant-card-body) {
    height: 100%;
    padding: 0;
    display: flex;
    flex-direction: column;
  }

  :deep(.ant-table-wrapper) {
    height: 100%;
  }
}

  .header-cell-resizable {
    position: relative;
    display: flex;
    align-items: center;

    .resize-handle {
      position: absolute;
      right: -12px;
      top: -8px;
      bottom: -8px;
      width: 20px;
      cursor: col-resize;
      z-index: 10;
      
      &:hover, &:active {
        border-right: 2px solid #1890ff;
      }
    }
  }
</style>
