<script setup lang="ts">
/**
 * 项目管理页面 (简化版)
 */
import { ref, onMounted, onActivated, computed } from 'vue'
import { useProjectStore } from '@/stores/project'
import { useUserStore } from '@/stores/user'
import { PlusOutlined, EditOutlined, DeleteOutlined, SearchOutlined, RobotOutlined } from '@ant-design/icons-vue'
import { message, Modal } from 'ant-design-vue'
import { ProjectStatus, ProjectPriority } from '@/types'
import EntityAiPanel from '@/components/ai/EntityAiPanel.vue'
import dayjs from 'dayjs'

const aiProject = ref<any>(null)
const aiProjectDrawerOpen = ref(false)
function openProjectAi(record: any) {
  aiProject.value = record
  aiProjectDrawerOpen.value = true
}

const projectStore = useProjectStore()
const userStore = useUserStore()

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
const isReadOnly = ref(false)
const formRef = ref()
const formModel = ref({
  id: '',
  name: '',
  code: '',
  description: '',
  status: ProjectStatus.NEW,
  priority: ProjectPriority.P2,
  product_module: '',
  product_category: '',
  related_requirements: '',
  project_manager_ids: [] as string[],
  product_owner_ids: [] as string[],
  dev_lead_ids: [] as string[],
  test_lead_ids: [] as string[],
  duration: undefined,
  start_date: '',
  end_date: '',
  is_reviewed: true,
})

onMounted(() => {
  projectStore.fetchProjects()
  projectStore.fetchUsers()
})

onActivated(() => {
  projectStore.fetchProjects()
})

function handleCreate() {
  isEditing.value = false
  isReadOnly.value = false
  formModel.value = { 
    id: '', name: '', code: '', description: '', 
    status: ProjectStatus.NEW, priority: ProjectPriority.P2,
    product_module: '', product_category: '', related_requirements: '',
    project_manager_ids: [], product_owner_ids: [], 
    dev_lead_ids: [], test_lead_ids: [], duration: undefined, 
    start_date: '', end_date: '', is_reviewed: true 
  }
  modalVisible.value = true
}

function handleEdit(record: any) {
  isEditing.value = true
  isReadOnly.value = false
  formModel.value = { 
    ...record,
    project_manager_ids: record.project_managers?.map((u: any) => u.id) || [],
    product_owner_ids: record.product_owners?.map((u: any) => u.id) || [],
    dev_lead_ids: record.dev_leads?.map((u: any) => u.id) || [],
    test_lead_ids: record.test_leads?.map((u: any) => u.id) || [],
  }
  modalVisible.value = true
}

function handleView(record: any) {
  isEditing.value = false
  isReadOnly.value = true
  formModel.value = { 
    ...record, 
    project_manager_ids: record.project_managers?.map((u: any) => u.id) || [],
    product_owner_ids: record.product_owners?.map((u: any) => u.id) || [],
    dev_lead_ids: record.dev_leads?.map((u: any) => u.id) || [],
    test_lead_ids: record.test_leads?.map((u: any) => u.id) || [],
  }
  modalVisible.value = true
}

async function handleOk() {
  if (isReadOnly.value) {
    modalVisible.value = false
    return
  }
  try {
    await formRef.value.validate()
    if (isEditing.value) {
      await projectStore.updateProject(formModel.value.id, formModel.value)
    } else {
      await projectStore.createProject(formModel.value)
    }
    modalVisible.value = false
    message.success(`${isEditing.value ? '更新' : '创建'}成功`)
  } catch (error: any) {
    if (error.errorFields) {
      // 表单验证错误，不显示消息（已在表单中显示）
      return
    }
    message.error(error.message || '操作失败')
  }
}

async function handleDelete(id: string) {
  Modal.confirm({
    title: '确认删除',
    content: '确定要删除该项目吗？此操作不可恢复。',
    okText: '确认',
    cancelText: '取消',
    async onOk() {
        try {
            await projectStore.deleteProject(id)
            message.success('删除成功')
        } catch (error: any) {
            message.error(error.message || '删除失败')
        }
    }
  })
}

async function handleStatusChange(record: any, newStatus: string) {
  try {
    await projectStore.updateProject(record.id, { status: newStatus as ProjectStatus })
    message.success('状态更新成功')
    projectStore.fetchProjects() // Refresh to update view
  } catch (error: any) {
    message.error(error.message || '状态更新失败')
  }
}

const formRules = {
  name: [
    { required: true, message: '请输入项目名称', trigger: 'blur' },
    { min: 1, max: 100, message: '项目名称长度应在1-100之间', trigger: 'blur' }
  ],
  code: [
    { required: true, message: '请输入项目代码', trigger: 'blur' },
    { 
      pattern: /^[a-zA-Z][a-zA-Z0-9_-]*$/, 
      message: '项目代码必须以字母开头，只能包含字母、数字、下划线和连字符', 
      trigger: 'blur' 
    },
    { min: 2, max: 50, message: '项目代码长度应在2-50之间', trigger: 'blur' }
  ]
}

const columns = computed(() => [
  { title: '序号', key: 'serial_number', width: 80, fixed: 'left' },
  { 
    title: '项目名称', 
    dataIndex: 'name', 
    key: 'name', 
    width: 180, 
    resizable: true,
    customFilterDropdown: true,
    onFilter: (value: string, record: any) => 
      record.name?.toString().toLowerCase().includes(value.toLowerCase())
  },
  { 
    title: '代码', 
    dataIndex: 'code', 
    key: 'code', 
    width: 100, 
    resizable: true,
    customFilterDropdown: true,
    onFilter: (value: string, record: any) => 
      record.code?.toString().toLowerCase().includes(value.toLowerCase())
  },
  { 
    title: '优先级', 
    dataIndex: 'priority', 
    key: 'priority', 
    width: 100, 
    resizable: true,
    filters: priorityOptions.map(opt => ({ text: opt.label, value: opt.value })),
    onFilter: (value: string, record: any) => record.priority === value
  },
  { 
    title: '分类', 
    dataIndex: 'product_category', 
    key: 'product_category', 
    width: 120, 
    resizable: true,
    customFilterDropdown: true,
    onFilter: (value: string, record: any) => 
      record.product_category?.toString().toLowerCase().includes(value.toLowerCase())
  },
  { 
    title: '关联产品', 
    dataIndex: 'product_module', 
    key: 'product_module', 
    width: 120, 
    resizable: true,
    customFilterDropdown: true,
    onFilter: (value: string, record: any) => 
      record.product_module?.toString().toLowerCase().includes(value.toLowerCase())
  },
  { 
    title: '状态', 
    dataIndex: 'status', 
    key: 'status', 
    width: 120, 
    resizable: true,
    filters: statusOptions.map(opt => ({ text: opt.label, value: opt.value })),
    onFilter: (value: string, record: any) => record.status === value
  },
  { 
    title: '项目经理', 
    key: 'project_managers', 
    width: 150, 
    resizable: true,
    customFilterDropdown: true,
    onFilter: (value: string, record: any) => 
      record.project_managers?.some((u: any) => 
        (u.full_name || u.username || '').toLowerCase().includes(value.toLowerCase())
      )
  },
  { title: '工期 (天)', dataIndex: 'duration', key: 'duration', width: 100, resizable: true },
  { 
    title: '开发责任人', 
    key: 'dev_leads', 
    width: 150, 
    resizable: true,
    customFilterDropdown: true,
    onFilter: (value: string, record: any) => 
      record.dev_leads?.some((u: any) => 
        (u.full_name || u.username || '').toLowerCase().includes(value.toLowerCase())
      )
  },
  { 
    title: '测试责任人', 
    key: 'test_leads', 
    width: 150, 
    resizable: true,
    customFilterDropdown: true,
    onFilter: (value: string, record: any) => 
      record.test_leads?.some((u: any) => 
        (u.full_name || u.username || '').toLowerCase().includes(value.toLowerCase())
      )
  },
  { title: '开始时间', dataIndex: 'start_date', key: 'start_date', width: 120, resizable: true },
  { title: '结束时间', dataIndex: 'end_date', key: 'end_date', width: 120, resizable: true },
  { 
    title: '评审', 
    dataIndex: 'is_reviewed', 
    key: 'is_reviewed', 
    width: 80, 
    resizable: true,
    filters: [
      { text: '已通过', value: true },
      { text: '未通过', value: false }
    ],
    onFilter: (value: boolean, record: any) => record.is_reviewed === value
  },
  { title: '创建人', dataIndex: ['created_by', 'username'], key: 'created_by', width: 100, resizable: true },
  { title: '备注', dataIndex: 'description', key: 'description' },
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
  { label: '规划中', value: 'planned', color: 'cyan' },
  { label: '进行中', value: 'in_progress', color: 'processing' },
  { label: '已发布', value: 'published', color: 'success' },
  { label: '暂停', value: 'suspended', color: 'warning' },
  { label: '终止', value: 'terminated', color: 'error' },
  { label: '已归档', value: 'archived', color: 'default' },
]

function getStatusLabel(value: string) {
  return statusOptions.find(opt => opt.value === value)?.label || value
}

const priorityOptions = [
  { label: 'P0', value: 'P0', color: '#ff4d4f' },
  { label: 'P1', value: 'P1', color: '#fa8c16' },
  { label: 'P2', value: 'P2', color: '#1890ff' },
  { label: 'P3', value: 'P3', color: '#52c41a' },
]

function getPriorityColor(value: string) {
  return priorityOptions.find(opt => opt.value === value)?.color || 'default'
}

function getStatusColor(value: string) {
  return statusOptions.find(opt => opt.value === value)?.color || 'default'
}

function formatDate(date: string) {
  if (!date) return ''
  return dayjs(date).format('YYYY-MM-DD HH:mm:ss')
}

// ============== 角色过滤逻辑 ==============
const pmUsers = computed(() => {
  const currentIds = formModel.value.project_manager_ids || []
  return projectStore.users.filter(u => currentIds.includes(u.id) || u.groups?.some((g: any) => g.group_code === 'PM'))
})
const baUsers = computed(() => {
  const currentIds = formModel.value.product_owner_ids || []
  return projectStore.users.filter(u => currentIds.includes(u.id) || u.groups?.some((g: any) => g.group_code === 'BA'))
})
const devUsers = computed(() => {
  const currentIds = formModel.value.dev_lead_ids || []
  return projectStore.users.filter(u => currentIds.includes(u.id) || u.groups?.some((g: any) => g.group_code === 'DEV'))
})
const qaUsers = computed(() => {
  const currentIds = formModel.value.test_lead_ids || []
  return projectStore.users.filter(u => currentIds.includes(u.id) || u.groups?.some((g: any) => g.group_code === 'QA'))
})
</script>

<template>
  <div class="project-management">
    <div class="page-header">
      <div class="header-info">
        <h2>项目管理</h2>
        <span class="subtitle">管理系统中的所有项目及其基本信息</span>
      </div>
      <a-button type="primary" @click="handleCreate" v-if="userStore.hasPermission('mgmt:project:edit')">
        <PlusOutlined />
        新建项目
      </a-button>
    </div>
    
    <a-card :bordered="false" class="table-card">
        <a-table 
          :columns="columns" 
          :data-source="projectStore.projects"
          :loading="projectStore.loading"
          row-key="id"
          :pagination="pagination"
          @change="handleTableChange"
          @resizeColumn="handleResizeColumn"
          :scroll="{ x: 'max-content', y: 'calc(100vh - 280px)' }"
          :customRow="(record: any) => ({
            onDblclick: () => handleView(record)
          })"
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

          <template #bodyCell="{ column, record, index }">
            <template v-if="column.key === 'serial_number'">
              {{ (pagination.current - 1) * pagination.pageSize + index + 1 }}
            </template>
            <template v-else-if="column.key === 'project_managers'">
              {{ record.project_managers?.map((u: any) => u.full_name || u.username).join(', ') }}
            </template>
            <template v-else-if="column.key === 'dev_leads'">
              {{ record.dev_leads?.map((u: any) => u.full_name || u.username).join(', ') }}
            </template>
            <template v-else-if="column.key === 'test_leads'">
              {{ record.test_leads?.map((u: any) => u.full_name || u.username).join(', ') }}
            </template>
            <template v-else-if="column.key === 'product_owners'">
              {{ record.product_owners?.map((u: any) => u.full_name || u.username).join(', ') }}
            </template>
            <template v-else-if="column.key === 'priority'">
              <a-tag :color="getPriorityColor(record.priority)">
                {{ record.priority }}
              </a-tag>
            </template>
            <template v-else-if="column.key === 'status'">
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
            <template v-if="column.key === 'is_reviewed'">
              <a-tag :color="record.is_reviewed ? 'success' : 'error'">
                {{ record.is_reviewed ? '已通过' : '未通过' }}
              </a-tag>
            </template>
            <template v-if="column.key === 'created_at'">
              {{ formatDate(record.created_at) }}
            </template>
            <template v-if="column.key === 'action'">
              <a-space>
                <a-button type="link" size="small" @click="openProjectAi(record)">
                  <RobotOutlined /> AI 助手
                </a-button>
                <a-button type="link" size="small" @click="handleEdit(record)" v-if="userStore.hasPermission('mgmt:project:edit')">
                  <EditOutlined /> 编辑
                </a-button>
                <a-button type="link" size="small" danger @click="handleDelete(record.id)" v-if="userStore.hasPermission('mgmt:project:delete')">
                    <DeleteOutlined /> 删除
                </a-button>
              </a-space>
            </template>
          </template>
        </a-table>
    </a-card>

    <a-drawer
      v-model:open="aiProjectDrawerOpen"
      :title="`项目 AI 助手 · ${aiProject?.name || ''}`"
      :width="560"
      destroy-on-close
    >
      <EntityAiPanel
        v-if="aiProjectDrawerOpen && aiProject?.id"
        entity-type="project"
        :entity-id="aiProject.id"
        :entity-title="aiProject.name"
        :project-id="aiProject.id"
        @draft-executed="projectStore.fetchProjects()"
        @close-requested="aiProjectDrawerOpen = false"
      />
    </a-drawer>

    <!-- Create/Edit Modal -->
    <a-modal
      v-model:open="modalVisible"
      :title="isReadOnly ? '项目详情' : (isEditing ? '编辑项目' : '新建项目')"
      @ok="handleOk"
      :confirmLoading="projectStore.loading"
      :footer="isReadOnly ? null : undefined"
      :width="700"
    >
      <a-form ref="formRef" :model="formModel" :rules="formRules" layout="vertical">
        <a-row :gutter="16">
          <a-col :span="12">
            <a-form-item label="项目名称" name="name">
              <a-input v-model:value="formModel.name" placeholder="请输入项目名称" :disabled="isReadOnly" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="项目代码" name="code">
              <a-input 
                v-model:value="formModel.code" 
                placeholder="请输入项目代码 (如: TEST01)"
                :disabled="isEditing || isReadOnly"
              />
            </a-form-item>
          </a-col>
        </a-row>

        <a-row :gutter="16">
          <a-col :span="8">
            <a-form-item label="项目优先级" name="priority">
              <a-select v-model:value="formModel.priority" placeholder="请选择优先级" :disabled="isReadOnly">
                <a-select-option v-for="opt in priorityOptions" :key="opt.value" :value="opt.value">
                  <span :style="{ color: opt.color }">{{ opt.label }}</span>
                </a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
          <a-col :span="8">
            <a-form-item label="项目状态" name="status">
              <a-select v-model:value="formModel.status" placeholder="请选择状态" :disabled="isReadOnly">
                <a-select-option v-for="opt in statusOptions" :key="opt.value" :value="opt.value">
                  {{ opt.label }}
                </a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
          <a-col :span="8">
            <a-form-item label="是否通过评审" name="is_reviewed">
              <a-switch v-model:checked="formModel.is_reviewed" checked-children="是" un-checked-children="否" :disabled="isReadOnly" />
            </a-form-item>
          </a-col>
        </a-row>

        <a-row :gutter="16">
          <a-col :span="12">
            <a-form-item label="关联产品" name="product_module">
              <a-input v-model:value="formModel.product_module" placeholder="请输入关联产品名称" :disabled="isReadOnly" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="产品分类" name="product_category">
              <a-input v-model:value="formModel.product_category" placeholder="请输入产品分类" :disabled="isReadOnly" />
            </a-form-item>
          </a-col>
        </a-row>

        <a-form-item label="相关需求" name="related_requirements">
          <a-textarea v-model:value="formModel.related_requirements" placeholder="请输入相关需求" :rows="2" :disabled="isReadOnly" />
        </a-form-item>

        <a-row :gutter="16">
          <a-col :span="12">
            <a-form-item label="项目经理" name="project_manager_ids">
              <a-select v-model:value="formModel.project_manager_ids" placeholder="主要责任人" allow-clear show-search
                mode="multiple"
                :disabled="isReadOnly"
                :filter-option="(inp: string, opt: any) => String(opt.children ?? '').toLowerCase().includes(inp.toLowerCase())">
                <a-select-option v-for="u in pmUsers" :key="u.id" :value="u.id">
                  {{ u.full_name || u.username }}
                </a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="产品责任人" name="product_owner_ids">
              <a-select v-model:value="formModel.product_owner_ids" placeholder="主要产品责任人" allow-clear show-search
                mode="multiple"
                :disabled="isReadOnly"
                :filter-option="(inp: string, opt: any) => String(opt.children ?? '').toLowerCase().includes(inp.toLowerCase())">
                <a-select-option v-for="u in baUsers" :key="u.id" :value="u.id">
                  {{ u.full_name || u.username }}
                </a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
        </a-row>

        <a-row :gutter="16">
          <a-col :span="12">
            <a-form-item label="开发责任人" name="dev_lead_ids">
              <a-select v-model:value="formModel.dev_lead_ids" placeholder="开发责任人" allow-clear show-search
                mode="multiple"
                :disabled="isReadOnly"
                :filter-option="(inp: string, opt: any) => String(opt.children ?? '').toLowerCase().includes(inp.toLowerCase())">
                <a-select-option v-for="u in devUsers" :key="u.id" :value="u.id">
                  {{ u.full_name || u.username }}
                </a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="测试责任人" name="test_lead_ids">
              <a-select v-model:value="formModel.test_lead_ids" placeholder="测试责任人" allow-clear show-search
                mode="multiple"
                :disabled="isReadOnly"
                :filter-option="(inp: string, opt: any) => String(opt.children ?? '').toLowerCase().includes(inp.toLowerCase())">
                <a-select-option v-for="u in qaUsers" :key="u.id" :value="u.id">
                  {{ u.full_name || u.username }}
                </a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
        </a-row>

        <a-row :gutter="16">
          <a-col :span="8">
            <a-form-item label="开始时间" name="start_date">
              <a-date-picker v-model:value="formModel.start_date" value-format="YYYY-MM-DD" style="width: 100%" :disabled="isReadOnly" />
            </a-form-item>
          </a-col>
          <a-col :span="8">
            <a-form-item label="结束时间" name="end_date">
              <a-date-picker v-model:value="formModel.end_date" value-format="YYYY-MM-DD" style="width: 100%" :disabled="isReadOnly" />
            </a-form-item>
          </a-col>
          <a-col :span="8">
            <a-form-item label="工期 (天)" name="duration">
              <a-input-number v-model:value="formModel.duration" :min="1" style="width: 100%" :disabled="isReadOnly" />
            </a-form-item>
          </a-col>
        </a-row>

        <a-form-item label="备注/描述" name="description">
          <a-textarea v-model:value="formModel.description" placeholder="请输入项目描述或备注" :rows="3" :disabled="isReadOnly" />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.project-management {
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
