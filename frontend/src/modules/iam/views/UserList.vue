<template>
  <div class="user-list">
    <div class="header">
      <h2>团队成员管理</h2>
      <a-space>
        <a-button @click="openDeptDrawer" v-if="userStore.hasPermission('sys:user:view')">
          <template #icon><ApartmentOutlined /></template>
          部门组织
        </a-button>
        <a-button @click="openAuditDrawer" v-if="userStore.hasPermission('sys:user:view')">
          <template #icon><SafetyCertificateOutlined /></template>
          安全审计
        </a-button>
        <a-button @click="handleExportUsers" :loading="exportLoading" v-if="userStore.hasPermission('sys:user:view')">
          <template #icon><DownloadOutlined /></template>
          导出成员
        </a-button>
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
        <template v-if="column.key === 'department'">
          <span>{{ deptNameMap[record.department_id] || '-' }}</span>
        </template>
        <template v-else-if="column.key === 'is_active'">
          <a-tag :color="statusColor(record.status, record.is_active)">
            {{ statusLabel(record.status, record.is_active) }}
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
        <template v-else-if="column.key === 'last_login'">
          <span>{{ formatTime(record.last_login) }}</span>
          <div v-if="record.last_login_ip" class="sub-ip">{{ record.last_login_ip }}</div>
        </template>
        <template v-else-if="column.key === 'action'">
          <a-space :size="4">
            <a-button type="link" size="small" @click="handleEdit(record)" v-if="userStore.hasPermission('sys:user:edit')">
              编辑
            </a-button>
            <a-dropdown v-if="userStore.hasPermission('sys:user:edit')" :trigger="['click']">
              <a-button type="link" size="small">更多 ▾</a-button>
              <template #overlay>
                <a-menu>
                  <a-menu-item key="reset-pwd" @click="openResetPwdModal(record)">
                    重置密码
                  </a-menu-item>
                  <a-menu-item key="force-logout" @click="handleForceLogout(record)">
                    强制踢下线
                  </a-menu-item>
                  <a-menu-item
                    v-if="record.username !== 'admin' && record.status !== 'offboarded'"
                    key="offboard"
                    danger
                    @click="openOffboardModal(record)"
                  >
                    办理离职交接
                  </a-menu-item>
                </a-menu>
              </template>
            </a-dropdown>
            <a-popconfirm
              title="确定删除该用户吗？"
              :disabled="record.username === 'admin'"
              @confirm="handleDelete(record.id)"
              v-if="userStore.hasPermission('sys:user:delete')"
            >
              <a-button type="link" size="small" danger :disabled="record.username === 'admin'">删除</a-button>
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
        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="用户名" name="username" :rules="[{ required: true, message: '请输入用户名' }]">
              <a-input v-model:value="form.username" :disabled="!!editingUser" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="姓名" name="full_name">
              <a-input v-model:value="form.full_name" />
            </a-form-item>
          </a-col>
        </a-row>

        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="邮箱" name="email" :rules="[{ required: true, type: 'email', message: '请输入有效邮箱' }]">
              <a-input v-model:value="form.email" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="手机号" name="mobile">
              <a-input v-model:value="form.mobile" placeholder="用于飞书自动匹配" />
            </a-form-item>
          </a-col>
        </a-row>

        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="所属部门" name="department_id">
              <a-select v-model:value="form.department_id" allow-clear placeholder="可选部门">
                <a-select-option v-for="d in departments" :key="d.id" :value="d.id">
                  {{ d.name }}
                </a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="岗位 / 职衔" name="job_title">
              <a-input v-model:value="form.job_title" placeholder="如：后端研发 / 测试开发" />
            </a-form-item>
          </a-col>
        </a-row>

        <a-form-item label="密码" name="password" :rules="editingUser ? [] : [{ required: true, message: '请输入密码' }]">
          <a-input-password v-model:value="form.password" :placeholder="editingUser ? '不输入则不修改' : '请输入密码'" />
        </a-form-item>

        <a-form-item label="职能团队" name="group_ids">
          <a-select v-model:value="form.group_ids" mode="multiple" placeholder="请选择职能团队">
            <a-select-option v-for="group in groups" :key="group.id" :value="group.id">
              {{ group.name }}
            </a-select-option>
          </a-select>
        </a-form-item>

        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="账号状态" name="status">
              <a-select v-model:value="form.status">
                <a-select-option value="active">正常（已激活）</a-select-option>
                <a-select-option value="disabled">已禁用</a-select-option>
                <a-select-option value="locked">已锁定</a-select-option>
                <a-select-option value="offboarded">已离职</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="系统权限" name="is_superuser">
              <a-checkbox v-model:checked="form.is_superuser">超级管理员</a-checkbox>
            </a-form-item>
          </a-col>
        </a-row>
      </a-form>
    </a-modal>

    <!-- 重置密码模态框 -->
    <a-modal
      v-model:open="resetPwdVisible"
      :title="`重置密码：${actionTargetUser?.full_name || actionTargetUser?.username || ''}`"
      :confirm-loading="resetPwdLoading"
      @ok="submitResetPassword"
    >
      <a-form layout="vertical">
        <a-form-item label="新密码" required>
          <a-input-password v-model:value="resetPwdForm.new_password" placeholder="至少 6 位" />
        </a-form-item>
        <a-form-item>
          <a-checkbox v-model:checked="resetPwdForm.must_change_password">
            下次登录提示修改密码（同时强制当前在线会话失效）
          </a-checkbox>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 离职交接模态框 -->
    <a-modal
      v-model:open="offboardVisible"
      :title="`办理离职交接：${actionTargetUser?.full_name || actionTargetUser?.username || ''}`"
      ok-text="确认办理离职"
      ok-type="danger"
      :confirm-loading="offboardLoading"
      @ok="submitOffboard"
    >
      <a-alert
        type="warning"
        show-icon
        style="margin-bottom: 14px"
        message="离职生效后将自动执行：停用账号 + 强制踢下线 + 吊销 AI 网关 Key 与 MCP Token + 自动转派未关闭缺陷"
      />
      <a-form layout="vertical">
        <a-form-item label="工作交接人（强烈建议指定）">
          <a-select
            v-model:value="offboardForm.handover_to_user_id"
            allow-clear
            show-search
            option-filter-prop="label"
            placeholder="选择交接人（该成员名下未关闭缺陷将自动转派给交接人）"
          >
            <a-select-option
              v-for="u in activeHandoverCandidates"
              :key="u.id"
              :value="u.id"
              :label="`${u.full_name || u.username} (${u.username})`"
            >
              {{ u.full_name || u.username }} ({{ u.username }})
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="备注原因">
          <a-input v-model:value="offboardForm.reason" placeholder="可选，如：正常离职 / 岗位调动" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 部门组织抽屉 -->
    <a-drawer v-model:open="deptDrawerVisible" title="部门组织管理" width="560">
      <div v-if="userStore.hasPermission('sys:user:edit')" class="dept-create-bar">
        <a-input v-model:value="newDept.name" placeholder="新部门名称" style="width: 170px" />
        <a-input v-model:value="newDept.code" placeholder="编码(可选)" style="width: 110px" />
        <a-select v-model:value="newDept.parent_id" allow-clear placeholder="上级部门" style="width: 140px">
          <a-select-option v-for="d in departments" :key="d.id" :value="d.id">{{ d.name }}</a-select-option>
        </a-select>
        <a-button type="primary" :loading="deptSaving" @click="handleCreateDept">新增</a-button>
      </div>
      <a-table
        size="small"
        :columns="deptColumns"
        :data-source="departments"
        :pagination="false"
        row-key="id"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'parent'">
            {{ record.parent_id ? (deptNameMap[record.parent_id] || '-') : '顶级部门' }}
          </template>
          <template v-else-if="column.key === 'action'">
            <a-popconfirm
              v-if="userStore.hasPermission('sys:user:delete')"
              title="确定删除该部门？成员归属将自动置空"
              @confirm="handleDeleteDept(record.id)"
            >
              <a-button type="link" size="small" danger>删除</a-button>
            </a-popconfirm>
          </template>
        </template>
      </a-table>
    </a-drawer>

    <!-- 安全审计日志抽屉 -->
    <a-drawer v-model:open="auditDrawerVisible" title="登录与安全操作审计日志" width="760">
      <div class="audit-filter-bar">
        <a-input v-model:value="auditQuery.username" placeholder="按用户名筛选" allow-clear style="width: 180px" @pressEnter="fetchAudits" />
        <a-select v-model:value="auditQuery.action" placeholder="全部事件类型" allow-clear style="width: 160px" @change="fetchAudits">
          <a-select-option value="login_success">登录成功</a-select-option>
          <a-select-option value="login_failed">登录失败</a-select-option>
          <a-select-option value="logout">主动登出</a-select-option>
          <a-select-option value="refresh">令牌刷新</a-select-option>
          <a-select-option value="force_logout">强制下线</a-select-option>
          <a-select-option value="password_reset">重置密码</a-select-option>
          <a-select-option value="password_change">修改密码</a-select-option>
          <a-select-option value="offboard">离职交接</a-select-option>
        </a-select>
        <a-button type="primary" @click="fetchAudits">查询</a-button>
      </div>
      <a-table
        size="small"
        :columns="auditColumns"
        :data-source="auditLogs"
        :loading="auditLoading"
        :pagination="{ pageSize: 15 }"
        row-key="id"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'action'">
            <a-tag :color="record.success ? 'blue' : 'red'">{{ record.action }}</a-tag>
          </template>
          <template v-else-if="column.key === 'created_at'">
            {{ formatTime(record.created_at) }}
          </template>
        </template>
      </a-table>
    </a-drawer>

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
              <li>初始密码不填则默认为 <code>NovaDev@2026</code>。</li>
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
          <p class="ant-upload-drag-icon"><FileExcelOutlined /></p>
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
              <div style="text-align: left; max-height: 200px; overflow-y: auto; background: #1f1f1f; padding: 12px; border-radius: 4px">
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
import { computed, onMounted, reactive, ref } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  ApartmentOutlined,
  DownloadOutlined,
  FileExcelOutlined,
  PlusOutlined,
  SafetyCertificateOutlined,
  UploadOutlined,
} from '@ant-design/icons-vue'
import { sysAdminApi } from '@/api'
import { iamApi, type IAMDepartment, type IAMLoginAudit } from '@/modules/iam/api/iamApi'
import type { Group, User } from '@/types'
import { useUserStore } from '@/stores/user'

const userStore = useUserStore()

const users = ref<User[]>([])
const groups = ref<Group[]>([])
const departments = ref<IAMDepartment[]>([])
const loading = ref(false)
const modalVisible = ref(false)
const modalConfirmLoading = ref(false)
const editingUser = ref<User | null>(null)
const formRef = ref()

// 生命周期弹窗状态
const actionTargetUser = ref<User | null>(null)
const resetPwdVisible = ref(false)
const resetPwdLoading = ref(false)
const resetPwdForm = reactive({ new_password: '', must_change_password: true })

const offboardVisible = ref(false)
const offboardLoading = ref(false)
const offboardForm = reactive<{ handover_to_user_id?: string; reason: string }>({
  handover_to_user_id: undefined,
  reason: '',
})

// 部门抽屉
const deptDrawerVisible = ref(false)
const deptSaving = ref(false)
const newDept = reactive<{ name: string; code: string; parent_id?: string }>({
  name: '',
  code: '',
  parent_id: undefined,
})

// 审计抽屉
const auditDrawerVisible = ref(false)
const auditLoading = ref(false)
const auditLogs = ref<IAMLoginAudit[]>([])
const auditQuery = reactive<{ username: string; action?: string }>({ username: '', action: undefined })

// 导入/导出相关
const importModalVisible = ref(false)
const importLoading = ref(false)
const exportLoading = ref(false)
const importResult = ref<any>(null)
const fileList = ref<any[]>([])

const handleExportUsers = async () => {
  exportLoading.value = true
  try {
    const blob = await iamApi.exportUsersCsv()
    const url = window.URL.createObjectURL(new Blob([blob], { type: 'text/csv;charset=utf-8;' }))
    const a = document.createElement('a')
    a.href = url
    a.download = 'novadev_users.csv'
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    window.URL.revokeObjectURL(url)
    message.success('成员列表已导出')
  } catch {
    message.error('导出成员列表失败')
  } finally {
    exportLoading.value = false
  }
}

const deptNameMap = computed<Record<string, string>>(() => {
  const m: Record<string, string> = {}
  for (const d of departments.value) {
    m[d.id] = d.name
  }
  return m
})

const activeHandoverCandidates = computed(() =>
  users.value.filter(
    (u) => u.id !== actionTargetUser.value?.id && u.is_active && (u.status || 'active') === 'active'
  )
)

const deptColumns = [
  { title: '部门名称', dataIndex: 'name', key: 'name' },
  { title: '编码', dataIndex: 'code', key: 'code', width: 100 },
  { title: '上级部门', key: 'parent', width: 140 },
  { title: '操作', key: 'action', width: 80 },
]

const auditColumns = [
  { title: '用户名', dataIndex: 'username', key: 'username', width: 110 },
  { title: '事件', key: 'action', width: 120 },
  { title: 'IP', dataIndex: 'ip_address', key: 'ip_address', width: 120 },
  { title: '详情', dataIndex: 'detail', key: 'detail' },
  { title: '时间', key: 'created_at', width: 165 },
]

const form = ref({
  username: '',
  email: '',
  full_name: '',
  mobile: '',
  job_title: '',
  department_id: undefined as string | undefined,
  password: '',
  status: 'active',
  is_active: true,
  is_superuser: false,
  group_ids: [] as string[],
})

const allColumns = [
  { title: '用户名', dataIndex: 'username', key: 'username' },
  { title: '姓名', dataIndex: 'full_name', key: 'full_name' },
  { title: '部门', key: 'department' },
  { title: '邮箱', dataIndex: 'email', key: 'email' },
  { title: '职能团队', key: 'groups' },
  { title: '权限', key: 'is_superuser' },
  { title: '状态', key: 'is_active' },
  { title: '最后登录', key: 'last_login' },
  { title: '操作', key: 'action' },
]

const columns = computed(() => {
  const hasAnyActionPermission =
    userStore.hasPermission('sys:user:edit') || userStore.hasPermission('sys:user:delete')
  return hasAnyActionPermission ? allColumns : allColumns.filter((col) => col.key !== 'action')
})

function statusLabel(st?: string, isActive?: boolean) {
  const s = st || (isActive ? 'active' : 'disabled')
  const map: Record<string, string> = {
    active: '正常',
    disabled: '已禁用',
    locked: '已锁定',
    offboarded: '已离职',
  }
  return map[s] || s
}

function statusColor(st?: string, isActive?: boolean) {
  const s = st || (isActive ? 'active' : 'disabled')
  const map: Record<string, string> = {
    active: 'success',
    disabled: 'error',
    locked: 'warning',
    offboarded: 'default',
  }
  return map[s] || 'default'
}

function formatTime(iso?: string | null) {
  if (!iso) return '-'
  return iso.replace('T', ' ').slice(0, 19)
}

async function fetchData() {
  loading.value = true
  try {
    const [userRes, groupRes, deptRes] = await Promise.allSettled([
      sysAdminApi.getUsers(),
      sysAdminApi.getGroups(),
      iamApi.listDepartments(),
    ])
    if (userRes.status === 'fulfilled') users.value = userRes.value
    if (groupRes.status === 'fulfilled') groups.value = groupRes.value
    if (deptRes.status === 'fulfilled') departments.value = deptRes.value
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
    mobile: '',
    job_title: '',
    department_id: undefined,
    password: '',
    status: 'active',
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
    mobile: user.mobile || '',
    job_title: user.job_title || '',
    department_id: user.department_id || undefined,
    password: '',
    status: user.status || (user.is_active ? 'active' : 'disabled'),
    is_active: user.is_active,
    is_superuser: user.is_superuser,
    group_ids: user.groups?.map((g) => g.id) || [],
  }
  modalVisible.value = true
}

async function handleDelete(id: string) {
  try {
    await sysAdminApi.deleteUser(id)
    message.success('删除成功')
    void fetchData()
  } catch (e: any) {
    message.error('删除失败: ' + e.message)
  }
}

async function handleModalOk() {
  try {
    await formRef.value.validate()
    modalConfirmLoading.value = true
    const payload: any = {
      ...form.value,
      department_id: form.value.department_id || null,
      mobile: form.value.mobile || null,
      job_title: form.value.job_title || null,
      is_active: form.value.status === 'active',
    }
    if (editingUser.value) {
      if (!payload.password) delete payload.password
      await sysAdminApi.updateUser(editingUser.value.id, payload)
      message.success('更新成功')
    } else {
      await sysAdminApi.createUser(payload)
      message.success('创建成功')
    }
    modalVisible.value = false
    void fetchData()
  } catch (e: any) {
    console.error(e)
  } finally {
    modalConfirmLoading.value = false
  }
}

function openResetPwdModal(user: User) {
  actionTargetUser.value = user
  resetPwdForm.new_password = ''
  resetPwdForm.must_change_password = true
  resetPwdVisible.value = true
}

async function submitResetPassword() {
  if (!actionTargetUser.value) return
  if (resetPwdForm.new_password.length < 6) {
    message.warning('新密码长度至少为 6 位')
    return
  }
  resetPwdLoading.value = true
  try {
    await iamApi.resetUserPassword(actionTargetUser.value.id, {
      new_password: resetPwdForm.new_password,
      must_change_password: resetPwdForm.must_change_password,
    })
    message.success('密码已重置并强制旧会话下线')
    resetPwdVisible.value = false
  } finally {
    resetPwdLoading.value = false
  }
}

function handleForceLogout(user: User) {
  Modal.confirm({
    title: `确认强制踢下线？`,
    content: `成员「${user.full_name || user.username}」的所有在线登录会话将立即失效并需重新登录。`,
    okType: 'danger',
    onOk: async () => {
      await iamApi.forceLogoutUser(user.id)
      message.success('已强制踢下线')
    },
  })
}

function openOffboardModal(user: User) {
  actionTargetUser.value = user
  offboardForm.handover_to_user_id = undefined
  offboardForm.reason = ''
  offboardVisible.value = true
}

async function submitOffboard() {
  if (!actionTargetUser.value) return
  offboardLoading.value = true
  try {
    await iamApi.offboardUser(actionTargetUser.value.id, {
      handover_to_user_id: offboardForm.handover_to_user_id || null,
      reason: offboardForm.reason.trim(),
    })
    message.success('离职交接与资源回收已生效')
    offboardVisible.value = false
    void fetchData()
  } finally {
    offboardLoading.value = false
  }
}

function openDeptDrawer() {
  deptDrawerVisible.value = true
}

async function handleCreateDept() {
  if (!newDept.name.trim()) {
    message.warning('请输入部门名称')
    return
  }
  deptSaving.value = true
  try {
    await iamApi.createDepartment({
      name: newDept.name.trim(),
      code: newDept.code.trim() || undefined,
      parent_id: newDept.parent_id || null,
    })
    newDept.name = ''
    newDept.code = ''
    newDept.parent_id = undefined
    departments.value = await iamApi.listDepartments()
    message.success('部门创建成功')
  } finally {
    deptSaving.value = false
  }
}

async function handleDeleteDept(id: string) {
  await iamApi.deleteDepartment(id)
  departments.value = await iamApi.listDepartments()
  message.success('部门已删除')
}

function openAuditDrawer() {
  auditDrawerVisible.value = true
  void fetchAudits()
}

async function fetchAudits() {
  auditLoading.value = true
  try {
    const res = await iamApi.listAudits({
      username: auditQuery.username.trim() || undefined,
      action: auditQuery.action || undefined,
      limit: 60,
    })
    auditLogs.value = res.items || []
  } finally {
    auditLoading.value = false
  }
}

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
  } catch {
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
    if (res.success > 0) void fetchData()
  } finally {
    importLoading.value = false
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
  padding-bottom: 20px;
  position: sticky;
  top: 0;
  z-index: 1;
  background: #1f1f1f;
}
.header h2 {
  margin: 0;
  color: #fff;
}
.sub-ip {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.45);
  font-family: monospace;
}
.dept-create-bar {
  display: flex;
  gap: 8px;
  margin-bottom: 16px;
  flex-wrap: wrap;
}
.audit-filter-bar {
  display: flex;
  gap: 8px;
  margin-bottom: 14px;
}
</style>
