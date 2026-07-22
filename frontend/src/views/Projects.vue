<script setup lang="ts">
/**
 * 项目列表页面
 */
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { useProjectStore } from '@/stores/project'
import { PlusOutlined, EditOutlined, DeleteOutlined } from '@ant-design/icons-vue'

const router = useRouter()
const projectStore = useProjectStore()

const modalVisible = ref(false)
const isEditing = ref(false)
const formModel = ref({
  id: '',
  name: '',
  code: '',
  description: '',
})

onMounted(() => {
  projectStore.fetchProjects()
})

function handleView(id: string) {
  router.push(`/projects/${id}`)
}

function handleCreate() {
  isEditing.value = false
  formModel.value = { id: '', name: '', code: '', description: '' }
  modalVisible.value = true
}

function handleEdit(record: any) {
  isEditing.value = true
  formModel.value = { ...record }
  modalVisible.value = true
}

async function handleOk() {
  try {
    if (isEditing.value) {
      await projectStore.updateProject(formModel.value.id, formModel.value)
    } else {
      await projectStore.createProject(formModel.value)
    }
    modalVisible.value = false
    message.success(`${isEditing.value ? '更新' : '创建'}成功`)
  } catch (error: any) {
    message.error(error.message || '操作失败')
  }
}

async function handleDelete(id: string) {
  try {
    await projectStore.deleteProject(id)
    message.success('删除成功')
  } catch (error: any) {
    message.error(error.message || '删除失败')
  }
}

const columns = [
  { title: '项目名称', dataIndex: 'name', key: 'name' },
  { title: '项目代码', dataIndex: 'code', key: 'code' },
  { title: '状态', dataIndex: 'status', key: 'status' },
  { title: '创建时间', dataIndex: 'created_at', key: 'created_at' },
  { title: '操作', key: 'action', width: 200 },
]
</script>

<template>
  <div class="projects">
    <div class="page-header">
      <h2>项目管理</h2>
      <a-button type="primary" @click="handleCreate">
        <PlusOutlined />
        新建项目
      </a-button>
    </div>
    
    <a-table 
      :columns="columns" 
      :data-source="projectStore.projects"
      :loading="projectStore.loading"
      row-key="id"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'status'">
          <a-tag :color="record.status === 'active' ? 'green' : 'default'">
            {{ record.status === 'active' ? '活跃' : '归档' }}
          </a-tag>
        </template>
        
        <template v-if="column.key === 'action'">
          <a-space>
            <a-button type="link" size="small" @click="handleView(record.id)">
              查看
            </a-button>
            <a-button type="link" size="small" @click="handleEdit(record)">
              <EditOutlined /> 编辑
            </a-button>
            <a-popconfirm title="确定删除该项目吗？" @confirm="handleDelete(record.id)">
              <a-button type="link" size="small" danger>
                <DeleteOutlined /> 删除
              </a-button>
            </a-popconfirm>
          </a-space>
        </template>
      </template>
    </a-table>

    <!-- Create/Edit Modal -->
    <a-modal
      v-model:open="modalVisible"
      :title="isEditing ? '编辑项目' : '新建项目'"
      @ok="handleOk"
    >
      <a-form :model="formModel" layout="vertical">
        <a-form-item label="项目名称" required>
          <a-input v-model:value="formModel.name" placeholder="请输入项目名称" />
        </a-form-item>
        <a-form-item label="项目代码" required>
          <a-input v-model:value="formModel.code" placeholder="请输入项目代码 (如: TEST)" :disabled="isEditing" />
        </a-form-item>
        <a-form-item label="项目描述">
          <a-textarea v-model:value="formModel.description" placeholder="请输入项目描述" />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.page-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 24px;
  
  h2 {
    margin: 0;
  }
}
</style>
