<template>
  <div class="group-list">
    <div class="header">
      <h2>权限组管理</h2>
      <a-space>
        <a-button @click="handleInitGroups">
          初始化职能团队
        </a-button>
        <a-button type="primary" @click="handleAdd">
          <template #icon><PlusOutlined /></template>
          新增权限组
        </a-button>
      </a-space>
    </div>

    <a-table :columns="columns" :data-source="groups" :loading="loading" row-key="id">
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'permissions'">
           <div class="perm-tags">
             <a-tag v-for="perm in record.permissions.slice(0, 5)" :key="perm.id">
               {{ perm.name }}
             </a-tag>
             <span v-if="record.permissions.length > 5">... (共{{ record.permissions.length }}项)</span>
           </div>
        </template>
        <template v-else-if="column.key === 'action'">
          <a-space>
            <a-button type="link" @click="handleEdit(record)">编辑</a-button>
            <a-popconfirm
              title="确定删除由于组吗？"
              @confirm="handleDelete(record.id)"
            >
              <a-button type="link" danger>删除</a-button>
            </a-popconfirm>
          </a-space>
        </template>
      </template>
    </a-table>

    <!-- 组编辑模态框 -->
    <a-modal
      v-model:open="modalVisible"
      :title="editingGroup ? '编辑权限组' : '新增权限组'"
      @ok="handleModalOk"
      :confirm-loading="modalConfirmLoading"
      width="700px"
    >
      <a-form :model="form" layout="vertical" ref="formRef">
        <a-form-item label="名称" name="name" :rules="[{ required: true, message: '请输入组名称' }]">
          <a-input v-model:value="form.name" />
        </a-form-item>
        <a-form-item label="描述" name="description">
          <a-textarea v-model:value="form.description" :rows="2" />
        </a-form-item>
        <a-form-item label="组编码" name="group_code" help="建议大写，如 DEV, QA, BA, PM">
          <a-input v-model:value="form.group_code" placeholder="请输入职能组编码" />
        </a-form-item>
        <a-form-item label="权限分配" name="permission_ids">
          <a-tree-select
            v-model:value="form.permission_ids"
            style="width: 100%"
            :tree-data="permissionTree"
            placeholder="请分配权限"
            tree-checkable
            allow-clear
            :show-checked-strategy="SHOW_ALL"
            search-placeholder="搜索权限"
            tree-default-expand-all
            :max-tag-count="10"
          />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, computed } from 'vue'
import { message, TreeSelect } from 'ant-design-vue'
import { PlusOutlined } from '@ant-design/icons-vue'
import { sysAdminApi } from '@/api'
import type { Group, Permission } from '@/types'

const SHOW_ALL = TreeSelect.SHOW_ALL

const groups = ref<Group[]>([])
const allPermissions = ref<Permission[]>([])
const loading = ref(false)
const modalVisible = ref(false)
const modalConfirmLoading = ref(false)
const editingGroup = ref<Group | null>(null)
const formRef = ref()

const form = ref({
  name: '',
  group_code: '',
  description: '',
  permission_ids: [] as string[],
})

const columns = [
  { title: '组名称', dataIndex: 'name', key: 'name', width: '150px' },
  { title: '组编码', dataIndex: 'group_code', key: 'group_code', width: '120px' },
  { title: '描述', dataIndex: 'description', key: 'description' },
  { title: '权限概览', key: 'permissions' },
  { title: '操作', key: 'action', width: '150px' },
]

// 将扁平权限转换为树形结构（三级：模块 -> 子模块 -> 权限操作）
const permissionTree = computed(() => {
  const treeMap: Record<string, any> = {}

  allPermissions.value.forEach(p => {
    // 1. 第一级：模块 (例如 "缺陷管理")
    if (!treeMap[p.module]) {
      treeMap[p.module] = {
        title: p.module,
        value: `module:${p.module}`,
        key: `module:${p.module}`,
        children: []
      }
    }

    const moduleNode = treeMap[p.module]
    
    // 2. 检查名称是否包含冒号 (例如 "缺陷列表:查看")
    if (p.name.includes(':')) {
      const colonIdx = p.name.indexOf(':')
      const subModuleName = p.name.substring(0, colonIdx)  // "缺陷列表"
      const actionRaw = p.name.substring(colonIdx + 1)     // "查看" 或 "新建/编辑"
      
      // 查找或创建子模块节点
      let subModuleNode = moduleNode.children.find((c: any) => c.title === subModuleName && c.value.startsWith('submodule:'))
      
      if (!subModuleNode) {
        subModuleNode = {
          title: subModuleName,
          value: `submodule:${p.module}:${subModuleName}`,
          key: `submodule:${p.module}:${subModuleName}`,
          children: []
        }
        moduleNode.children.push(subModuleNode)
      }
      
      // 添加具体的权限叶子节点（使用权限名称中的操作部分）
      subModuleNode.children.push({
        title: actionRaw,
        value: p.id,
        key: p.id
      })
      
    } else {
      // 没有冒号，直接挂在模块下（如仪表盘:查看 → "查看"）
      moduleNode.children.push({
        title: p.name,
        value: p.id,
        key: p.id
      })
    }
  })

  return Object.values(treeMap)
})

async function fetchData() {
  loading.value = true
  try {
    const [groupRes, permRes] = await Promise.all([
      sysAdminApi.getGroups(),
      sysAdminApi.getPermissions()
    ])
    groups.value = groupRes
    allPermissions.value = permRes
  } catch (e: any) {
    message.error('获取数据失败: ' + e.message)
  } finally {
    loading.value = false
  }
}

function handleAdd() {
  editingGroup.value = null
  form.value = {
    name: '',
    group_code: '',
    description: '',
    permission_ids: [],
  }
  modalVisible.value = true
}

function handleEdit(group: Group) {
  editingGroup.value = group
  form.value = {
    name: group.name,
    group_code: group.group_code || '',
    description: group.description || '',
    permission_ids: group.permissions?.map(p => p.id) || [],
  }
  modalVisible.value = true
}

async function handleDelete(id: string) {
  try {
    await sysAdminApi.deleteGroup(id)
    message.success('删除成功')
    fetchData()
  } catch (e: any) {
    message.error('删除失败: ' + e.message)
  }
}

async function handleInitGroups() {
  try {
    loading.value = true
    await sysAdminApi.initGroups()
    message.success('职能团队初始化成功')
    fetchData()
  } catch (e: any) {
    message.error('初始化失败: ' + e.message)
  } finally {
    loading.value = false
  }
}

async function handleModalOk() {
  try {
    await formRef.value.validate()
    modalConfirmLoading.value = true
    
    // 过滤掉模块和子模块节点的虚拟 ID
    const permission_ids = form.value.permission_ids.filter(id => 
      !id.startsWith('module:') && !id.startsWith('submodule:')
    )
    const data = { ...form.value, permission_ids }
    
    if (editingGroup.value) {
      await sysAdminApi.updateGroup(editingGroup.value.id, data)
      message.success('更新成功')
    } else {
      await sysAdminApi.createGroup(data)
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
.group-list {
  padding: 0;
}
.header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 24px;
}
.header h2 {
  margin: 0;
  color: #fff;
}
.perm-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  max-width: 400px;
}
</style>
