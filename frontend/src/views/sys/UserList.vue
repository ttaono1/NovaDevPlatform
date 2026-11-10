<template>
  <div class="user-list">
    <div class="header">
      <h2>用户管理</h2>
      <a-space>
        <a-button @click="importModalVisible = true" v-if="userStore.hasPermission('sys:user:edit')">
          <template #icon><UploadOutlined /></template>
          批量导入
        </a-button>
        <a-button type="primary" @click="handleAdd" v-if="userStore.hasPermission('sys:user:edit')">
          <template #icon><PlusOutlined /></template>
          新增用户
        </a-button>
      </a-space>
    </div>

    <a-table :columns="columns" :data-source="users" :loading="loading" row-key="id">
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'is_active'">
          <a-tag :color="record.is_active ? 'success' : 'error'">
            {{ record.is_active ? '已激活' : '已禁用' }}
          </a-tag>
        </template>
        <template v-else-if="column.key === 'is_superuser'">
          <a-tag :color="record.is_superuser ? 'purple' : 'default'">
            {{ record.is_superuser ? '超级管理员' : '普通用户' }}
          </a-tag>
        </template>
        <template v-else-if="column.key === 'groups'">
          <a-tag v-for="group in record.groups" :key="group.id" color="blue">
            {{ group.name }}
          </a-tag>
        </template>
        <template v-else-if="column.key === 'action'">
          <a-space>
            <a-button type="link" @click="handleEdit(record)" v-if="userStore.hasPermission('sys:user:edit')">编辑</a-button>
            <a-popconfirm
              title="确定删除由于用户吗？"
              :disabled="record.username === 'admin'"
              @confirm="handleDelete(record.id)"
              v-if="userStore.hasPermission('sys:user:delete')"
            >
              <a-button type="link" danger :disabled="record.username === 'admin'">删除</a-button>
            </a-popconfirm>
          </a-space>
        </template>
      </template>
    </a-table>

    <!-- 用户编辑模态框 -->
    <a-modal
      v-model:open="modalVisible"
      :title="editingUser ? '编辑用户' : '新增用户'"
      @ok="handleModalOk"
      :confirm-loading="modalConfirmLoading"
    >
      <a-form :model="form" layout="vertical" ref="formRef">
        <a-form-item label="用户名" name="username" :rules="[{ required: true, message: '请输入用户名' }]">
          <a-input v-model:value="form.username" :disabled="!!editingUser" />
        </a-form-item>
        <a-form-item label="邮箱" name="email" :rules="[{ required: true, type: 'email', message: '请输入有效邮箱' }]">
          <a-input v-model:value="form.email" />
        </a-form-item>
        <a-form-item label="姓名" name="full_name">
          <a-input v-model:value="form.full_name" />
        </a-form-item>
        <a-form-item label="密码" name="password" :rules="editingUser ? [] : [{ required: true, message: '请输入密码' }]">
          <a-input-password v-model:value="form.password" :placeholder="editingUser ? '备注：不输入则不修改' : '请输入密码'" />
        </a-form-item>
        <a-form-item label="角色组" name="group_ids">
          <a-select v-model:value="form.group_ids" mode="multiple" placeholder="请选择角色组">
            <a-select-option v-for="group in groups" :key="group.id" :value="group.id">
              {{ group.name }}
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="系统权限" name="is_superuser">
           <a-checkbox v-model:checked="form.is_superuser">超级管理员</a-checkbox>
        </a-form-item>
        <a-form-item label="状态" name="is_active">
          <a-switch v-model:checked="form.is_active" checked-children="激活" un-checked-children="禁用" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 用户导入模态框 -->
    <a-modal
      v-model:open="importModalVisible"
      title="批量导入用户"
      @ok="handleImportOk"
      :confirm-loading="importLoading"
      width="600px"
      :ok-text="importResult ? '确定' : '开始导入'"
    >
      <div v-if="!importResult">
        <a-alert type="info" show-icon style="margin-bottom: 16px">
          <template #message>导入说明</template>
          <template #description>
            <ul style="padding-left: 20px; margin: 0">
              <li>请下载并使用我们的<strong>标准 Excel 模板</strong>进行填写。</li>
              <li><strong>用户名、姓名、邮箱</strong>为必填项。</li>
              <li><strong>职能团队</strong>请填写团队全称，多个用逗号分隔（如：开发组, 测试组）。</li>
              <li>初始密码不填则默认为 <code>AI-TestOps@2026</code>。</li>
            </ul>
          </template>
        </a-alert>
        
        <div style="margin-bottom: 24px; text-align: center">
          <a-button type="link" @click="handleDownloadTemplate">
            <template #icon><DownloadOutlined /></template>
            下载导入模板.xlsx
          </a-button>
        </div>

        <a-upload-dragger
          v-model:file-list="fileList"
          name="file"
          :max-count="1"
          :before-upload="() => false"
        >
          <p class="ant-upload-drag-icon">
            <FileExcelOutlined />
          </p>
          <p class="ant-upload-text">点击或拖拽 Excel 文件至此区域</p>
          <p class="ant-upload-hint">支持 .xlsx 和 .xls 格式</p>
        </a-upload-dragger>
      </div>

      <div v-else>
        <div style="text-align: center; margin-bottom: 24px">
          <a-result
            :status="importResult.failure === 0 ? 'success' : 'warning'"
            :title="`导入完成: 成功 ${importResult.success} 条, 失败 ${importResult.failure} 条`"
          >
            <template #extra v-if="importResult.errors.length > 0">
              <div style="text-align: left; max-height: 200px; overflow-y: auto; background: #f5f5f5; padding: 12px; border-radius: 4px">
                <div v-for="(err, idx) in importResult.errors" :key="idx" style="color: #ff4d4f; font-size: 13px; margin-bottom: 4px">
                  • {{ err }}
                </div>
              </div>
            </template>
          </a-result>
        </div>
      </div>
    </a-modal>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, computed } from 'vue'
import { message } from 'ant-design-vue'
import { PlusOutlined, UploadOutlined, DownloadOutlined, FileExcelOutlined } from '@ant-design/icons-vue'
import { sysAdminApi } from '@/api'
import type { User, Group } from '@/types'
import { useUserStore } from '@/stores/user'

const userStore = useUserStore()

const users = ref<User[]>([])
const groups = ref<Group[]>([])
const loading = ref(false)
const modalVisible = ref(false)
const modalConfirmLoading = ref(false)
const editingUser = ref<User | null>(null)
const formRef = ref()

// 导入相关
const importModalVisible = ref(false)
const importLoading = ref(false)
const importResult = ref<any>(null)
const fileList = ref<any[]>([])

async function handleDownloadTemplate() {
  try {
    const blob = await sysAdminApi.downloadImportTemplate()
    const url = window.URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.setAttribute('download', 'user_import_template.xlsx')
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
  } catch (e: any) {
    message.error('下载模板失败')
  }
}

async function handleImportOk() {
  if (importResult.value) {
    importModalVisible.value = false
    importResult.value = null
    fileList.value = []
    return
  }
  
  if (fileList.value.length === 0) {
    message.warning('请选择要导入的文件')
    return
  }
  
  importLoading.value = true
  try {
    const res = await sysAdminApi.importUsers(fileList.value[0].originFileObj)
    importResult.value = res
    if (res.success > 0) {
      fetchData() // 刷新列表
    }
  } catch (e: any) {
    // 拦截器已经处理了报错显示
  } finally {
    importLoading.value = false
  }
}

const form = ref({
  username: '',
  email: '',
  full_name: '',
  password: '',
  is_active: true,
  is_superuser: false,
  group_ids: [] as string[],
})

const allColumns = [
  { title: '用户名', dataIndex: 'username', key: 'username' },
  { title: '姓名', dataIndex: 'full_name', key: 'full_name' },
  { title: '邮箱', dataIndex: 'email', key: 'email' },
  { title: '角色组', key: 'groups' },
  { title: '权限', key: 'is_superuser' },
  { title: '状态', key: 'is_active' },
  { title: '最后登录', dataIndex: 'last_login', key: 'last_login' },
  { title: '操作', key: 'action' },
]

const columns = computed(() => {
  const hasAnyActionPermission = 
    userStore.hasPermission('sys:user:edit') || 
    userStore.hasPermission('sys:user:delete')
  
  if (!hasAnyActionPermission) {
    return allColumns.filter(col => col.key !== 'action')
  }
  return allColumns
})

async function fetchData() {
  loading.value = true
  try {
    const [userRes, groupRes] = await Promise.all([
      sysAdminApi.getUsers(),
      sysAdminApi.getGroups()
    ])
    users.value = userRes
    groups.value = groupRes
  } catch (e: any) {
    message.error('获取数据失败: ' + e.message)
  } finally {
    loading.value = false
  }
}

function handleAdd() {
  editingUser.value = null
  form.value = {
    username: '',
    email: '',
    full_name: '',
    password: '',
    is_active: true,
    is_superuser: false,
    group_ids: [],
  }
  modalVisible.value = true
}

function handleEdit(user: User) {
  editingUser.value = user
  form.value = {
    username: user.username,
    email: user.email,
    full_name: user.full_name || '',
    password: '',
    is_active: user.is_active,
    is_superuser: user.is_superuser,
    group_ids: user.groups?.map(g => g.id) || [],
  }
  modalVisible.value = true
}

async function handleDelete(id: string) {
  try {
    await sysAdminApi.deleteUser(id)
    message.success('删除成功')
    fetchData()
  } catch (e: any) {
    message.error('删除失败: ' + e.message)
  }
}

async function handleModalOk() {
  try {
    await formRef.value.validate()
    modalConfirmLoading.value = true
    
    if (editingUser.value) {
      const data = { ...form.value }
      if (!data.password) delete (data as any).password
      await sysAdminApi.updateUser(editingUser.value.id, data)
      message.success('更新成功')
    } else {
      await sysAdminApi.createUser(form.value)
      message.success('创建成功')
    }
    
    modalVisible.value = false
    fetchData()
  } catch (e: any) {
    console.error(e)
  } finally {
    modalConfirmLoading.value = false
  }
}

onMounted(fetchData)
</script>

<style scoped>
.user-list {
  padding: 0;
  flex: 1;
  min-height: 0;
  overflow: auto;
}
.header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding-bottom: 24px;
  position: sticky;
  top: 0;
  z-index: 1;
  background: #1f1f1f;
}
.header h2 {
  margin: 0;
  color: #fff;
}
</style>
