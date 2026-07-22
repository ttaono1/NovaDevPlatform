<!--
用户管理页面
-->

<script setup lang="ts">
import { ref } from 'vue'
import { TeamOutlined, PlusOutlined } from '@ant-design/icons-vue'

const users = ref([
  { id: '1', username: 'admin', email: 'admin@example.com', role: 'admin', status: 'active', createdAt: '2024-01-01' },
  { id: '2', username: 'tester1', email: 'tester1@example.com', role: 'tester', status: 'active', createdAt: '2024-01-05' },
  { id: '3', username: 'guest', email: 'guest@example.com', role: 'viewer', status: 'inactive', createdAt: '2024-01-10' },
])

const columns = [
  { title: '用户名', dataIndex: 'username', key: 'username' },
  { title: '邮箱', dataIndex: 'email', key: 'email' },
  { title: '角色', dataIndex: 'role', key: 'role', width: 100 },
  { title: '状态', dataIndex: 'status', key: 'status', width: 80 },
  { title: '创建时间', dataIndex: 'createdAt', key: 'createdAt', width: 120 },
  { title: '操作', key: 'action', width: 150 },
]

const roleColors: Record<string, string> = {
  admin: 'red',
  tester: 'blue',
  viewer: 'default',
}
</script>

<template>
  <div class="user-manager">
    <div class="page-header">
      <h2><TeamOutlined /> 用户管理</h2>
      <a-button type="primary"><PlusOutlined />添加用户</a-button>
    </div>
    
    <a-card>
      <a-table :columns="columns" :data-source="users" row-key="id">
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'role'">
            <a-tag :color="roleColors[record.role]">{{ record.role }}</a-tag>
          </template>
          
          <template v-if="column.key === 'status'">
            <a-badge :status="record.status === 'active' ? 'success' : 'default'" :text="record.status === 'active' ? '启用' : '禁用'" />
          </template>
          
          <template v-if="column.key === 'action'">
            <a-space>
              <a-button type="link" size="small">编辑</a-button>
              <a-button type="link" size="small">重置密码</a-button>
            </a-space>
          </template>
        </template>
      </a-table>
    </a-card>
  </div>
</template>

<style scoped>
.page-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 24px;
}

.page-header h2 {
  margin: 0;
  display: flex;
  align-items: center;
  gap: 8px;
}
</style>
