<template>
  <div class="profile-center">
    <div class="page-header">
      <div>
        <h2>个人中心</h2>
        <p class="sub-desc">管理个人资料、登录安全、近期审计记录与外部身份绑定</p>
      </div>
    </div>

    <a-alert
      v-if="profile?.must_change_password"
      type="warning"
      show-icon
      banner
      style="margin-bottom: 16px; border-radius: 6px"
      message="管理员已重置您的密码，建议立即在「账号安全」标签页修改为个人专属密码"
    />

    <a-spin :spinning="loading">
      <a-tabs v-model:activeKey="activeTab">
        <!-- Tab 1: 个人资料 -->
        <a-tab-pane key="basic" tab="个人资料">
          <a-row :gutter="20">
            <a-col :xs="24" :md="14">
              <a-card title="基本信息" class="card-box">
                <a-form layout="vertical" :model="form">
                  <a-row :gutter="16">
                    <a-col :span="12">
                      <a-form-item label="用户名">
                        <a-input :value="profile?.username" disabled />
                      </a-form-item>
                    </a-col>
                    <a-col :span="12">
                      <a-form-item label="姓名">
                        <a-input v-model:value="form.full_name" placeholder="请输入真实姓名" />
                      </a-form-item>
                    </a-col>
                  </a-row>

                  <a-row :gutter="16">
                    <a-col :span="12">
                      <a-form-item label="邮箱" required>
                        <a-input v-model:value="form.email" placeholder="name@example.com" />
                      </a-form-item>
                    </a-col>
                    <a-col :span="12">
                      <a-form-item label="手机号（用于飞书通讯录自动匹配）">
                        <a-input v-model:value="form.mobile" placeholder="可选，如 13800138000" />
                      </a-form-item>
                    </a-col>
                  </a-row>

                  <a-form-item label="岗位 / 职衔">
                    <a-input v-model:value="form.job_title" placeholder="如：后端工程师 / 测试开发工程师" />
                  </a-form-item>

                  <a-button type="primary" :loading="savingProfile" @click="handleSaveProfile">
                    保存个人资料
                  </a-button>
                </a-form>
              </a-card>
            </a-col>

            <a-col :xs="24" :md="10">
              <a-card title="组织与账号状态" class="card-box">
                <a-descriptions :column="1" size="small" bordered>
                  <a-descriptions-item label="账号状态">
                    <a-tag :color="statusColor(profile?.status)">{{ statusLabel(profile?.status) }}</a-tag>
                  </a-descriptions-item>
                  <a-descriptions-item label="所属部门">
                    {{ profile?.department_name || '未分配部门' }}
                  </a-descriptions-item>
                  <a-descriptions-item label="职能团队">
                    <template v-if="profile?.groups?.length">
                      <a-tag v-for="g in profile.groups" :key="g.id" color="blue">{{ g.name }}</a-tag>
                    </template>
                    <span v-else class="muted">暂无</span>
                  </a-descriptions-item>
                  <a-descriptions-item label="系统角色">
                    <a-tag :color="profile?.is_superuser ? 'purple' : 'default'">
                      {{ profile?.is_superuser ? '超级管理员' : '普通成员' }}
                    </a-tag>
                  </a-descriptions-item>
                  <a-descriptions-item label="最近登录时间">
                    {{ formatTime(profile?.last_login) }}
                  </a-descriptions-item>
                  <a-descriptions-item label="最近登录 IP">
                    <code>{{ profile?.last_login_ip || '-' }}</code>
                  </a-descriptions-item>
                </a-descriptions>
              </a-card>
            </a-col>
          </a-row>
        </a-tab-pane>

        <!-- Tab 2: 账号安全与审计 -->
        <a-tab-pane key="security" tab="账号安全与登录日志">
          <a-row :gutter="20">
            <a-col :xs="24" :md="9">
              <a-card title="修改登录密码" class="card-box">
                <a-form layout="vertical" :model="pwdForm">
                  <a-form-item label="原密码" required>
                    <a-input-password v-model:value="pwdForm.old_password" placeholder="请输入当前密码" />
                  </a-form-item>
                  <a-form-item label="新密码" required>
                    <a-input-password v-model:value="pwdForm.new_password" placeholder="至少 6 位" />
                  </a-form-item>
                  <a-form-item label="确认新密码" required>
                    <a-input-password v-model:value="pwdForm.confirm_password" placeholder="再次输入新密码" />
                  </a-form-item>
                  <a-button type="primary" :loading="savingPwd" @click="handleChangePassword">
                    更新密码
                  </a-button>
                </a-form>
              </a-card>
            </a-col>

            <a-col :xs="24" :md="15">
              <a-card title="本人近期登录与安全审计" class="card-box">
                <template #extra>
                  <a-button size="small" @click="loadMyAudits">刷新</a-button>
                </template>
                <a-table
                  size="small"
                  :columns="auditColumns"
                  :data-source="myAudits"
                  :loading="auditsLoading"
                  :pagination="{ pageSize: 10 }"
                  row-key="id"
                >
                  <template #bodyCell="{ column, record }">
                    <template v-if="column.key === 'action'">
                      <a-tag :color="record.success ? 'blue' : 'red'">{{ actionLabel(record.action) }}</a-tag>
                    </template>
                    <template v-else-if="column.key === 'created_at'">
                      {{ formatTime(record.created_at) }}
                    </template>
                  </template>
                </a-table>
              </a-card>
            </a-col>
          </a-row>
        </a-tab-pane>

        <!-- Tab 3: 外部身份与通知偏好 -->
        <a-tab-pane key="identities" tab="外部身份与通知偏好">
          <a-row :gutter="20">
            <a-col :xs="24" :md="12">
              <a-card title="已绑定的外部身份（飞书 / 企微 / 钉钉 / SSO）" class="card-box">
                <a-table
                  size="small"
                  :columns="identityColumns"
                  :data-source="identities"
                  :pagination="false"
                  row-key="id"
                >
                  <template #bodyCell="{ column, record }">
                    <template v-if="column.key === 'provider'">
                      <a-tag color="cyan">{{ record.provider }}</a-tag>
                    </template>
                    <template v-else-if="column.key === 'notify_enabled'">
                      <a-tag :color="record.notify_enabled ? 'green' : 'default'">
                        {{ record.notify_enabled ? '接收私聊' : '已静音' }}
                      </a-tag>
                    </template>
                  </template>
                </a-table>
                <a-empty v-if="!identities.length" description="暂未绑定外部身份（管理员可在飞书自建应用或团队成员中同步绑定）" />
              </a-card>
            </a-col>

            <a-col :xs="24" :md="12">
              <a-card title="站内通知偏好" class="card-box">
                <div class="pref-list">
                  <div v-for="item in prefItems" :key="item.key" class="pref-row">
                    <div>
                      <div class="pref-title">{{ item.label }}</div>
                      <div class="pref-desc">{{ item.desc }}</div>
                    </div>
                    <a-switch
                      :checked="notifPrefs[item.key] !== false"
                      :disabled="item.locked"
                      @change="(v: any) => togglePref(item.key, Boolean(v))"
                    />
                  </div>
                </div>
                <a-button type="primary" style="margin-top: 16px" :loading="savingPrefs" @click="handleSavePrefs">
                  保存通知偏好
                </a-button>
              </a-card>
            </a-col>
          </a-row>
        </a-tab-pane>
      </a-tabs>
    </a-spin>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { message } from 'ant-design-vue'
import { userApi } from '@/api'
import { notificationApi } from '@/modules/notification-center/api/notificationApi'
import { iamApi, type IAMIdentity, type IAMLoginAudit, type ProfileData } from '../api/iamApi'

const loading = ref(false)
const activeTab = ref('basic')
const profile = ref<ProfileData | null>(null)
const savingProfile = ref(false)
const savingPwd = ref(false)
const savingPrefs = ref(false)

const form = reactive({
  full_name: '',
  email: '',
  mobile: '',
  job_title: '',
})

const pwdForm = reactive({
  old_password: '',
  new_password: '',
  confirm_password: '',
})

const myAudits = ref<IAMLoginAudit[]>([])
const auditsLoading = ref(false)
const identities = ref<IAMIdentity[]>([])
const notifPrefs = ref<Record<string, boolean>>({})

const auditColumns = [
  { title: '事件', key: 'action', width: 120 },
  { title: '客户端 IP', dataIndex: 'ip_address', key: 'ip_address', width: 130 },
  { title: '详情', dataIndex: 'detail', key: 'detail' },
  { title: '时间', key: 'created_at', width: 170 },
]

const identityColumns = [
  { title: '身份源', key: 'provider', width: 90 },
  { title: '外部 ID', dataIndex: 'external_id', key: 'external_id' },
  { title: '显示名', dataIndex: 'display_name', key: 'display_name', width: 120 },
  { title: '私聊通知', key: 'notify_enabled', width: 100 },
]

const prefItems = [
  { key: 'system:announcement', label: '系统公告', desc: '全员重要系统通知（必收）', locked: true },
  { key: 'defect:created', label: '缺陷新建指派', desc: '新建缺陷指派给我时推送站内通知', locked: false },
  { key: 'defect:status_changed', label: '缺陷状态流转', desc: '相关缺陷状态变更时推送站内通知', locked: false },
  { key: 'defect:comment_reply', label: '评论回复与 @ 提及', desc: '有人回复我的评论或 @ 我时推送通知', locked: false },
  { key: 'defect:manual_notify', label: '缺陷催办提醒', desc: '同事点击手动催办时推送通知', locked: false },
]

function statusLabel(st?: string) {
  const map: Record<string, string> = {
    active: '正常',
    disabled: '已禁用',
    locked: '已锁定',
    offboarded: '已离职',
  }
  return map[st || 'active'] || st || '正常'
}

function statusColor(st?: string) {
  const map: Record<string, string> = {
    active: 'green',
    disabled: 'red',
    locked: 'orange',
    offboarded: 'default',
  }
  return map[st || 'active'] || 'default'
}

function actionLabel(act: string) {
  const map: Record<string, string> = {
    login_success: '登录成功',
    login_failed: '登录失败',
    logout: '退出登录',
    refresh: '刷新令牌',
    force_logout: '强制下线',
    password_change: '修改密码',
    password_reset: '重置密码',
    offboard: '离职停用',
    register: '注册账号',
  }
  return map[act] || act
}

function formatTime(iso?: string | null) {
  if (!iso) return '-'
  return iso.replace('T', ' ').slice(0, 19)
}

async function loadProfile() {
  loading.value = true
  try {
    const data = await iamApi.getProfile()
    profile.value = data
    form.full_name = data.full_name || ''
    form.email = data.email || ''
    form.mobile = data.mobile || ''
    form.job_title = data.job_title || ''
    if (data.must_change_password) {
      activeTab.value = 'security'
    }
  } finally {
    loading.value = false
  }
}

async function loadMyAudits() {
  auditsLoading.value = true
  try {
    const res = await iamApi.getMyAudits({ limit: 30 })
    myAudits.value = res.items || []
  } catch {
    myAudits.value = []
  } finally {
    auditsLoading.value = false
  }
}

async function loadIdentitiesAndPrefs() {
  const [identsRes, prefsRes] = await Promise.allSettled([
    iamApi.listMyIdentities(),
    notificationApi.getSettings(),
  ])
  if (identsRes.status === 'fulfilled') {
    identities.value = identsRes.value || []
  }
  if (prefsRes.status === 'fulfilled') {
    notifPrefs.value = { ...(prefsRes.value?.preferences || {}) }
  }
}

async function handleSaveProfile() {
  if (!form.email.trim()) {
    message.warning('邮箱不能为空')
    return
  }
  savingProfile.value = true
  try {
    const updated = await iamApi.updateProfile({
      full_name: form.full_name.trim() || null,
      email: form.email.trim(),
      mobile: form.mobile.trim() || null,
      job_title: form.job_title.trim() || null,
    })
    profile.value = updated
    message.success('个人资料已更新')
  } finally {
    savingProfile.value = false
  }
}

async function handleChangePassword() {
  if (!pwdForm.old_password || !pwdForm.new_password) {
    message.warning('请填写原密码与新密码')
    return
  }
  if (pwdForm.new_password.length < 6) {
    message.warning('新密码长度至少为 6 位')
    return
  }
  if (pwdForm.new_password !== pwdForm.confirm_password) {
    message.warning('两次输入的新密码不一致')
    return
  }
  savingPwd.value = true
  try {
    await userApi.updatePassword({
      old_password: pwdForm.old_password,
      new_password: pwdForm.new_password,
    })
    message.success('密码修改成功')
    pwdForm.old_password = ''
    pwdForm.new_password = ''
    pwdForm.confirm_password = ''
    if (profile.value) profile.value.must_change_password = false
    void loadMyAudits()
  } finally {
    savingPwd.value = false
  }
}

function togglePref(key: string, val: boolean) {
  notifPrefs.value = { ...notifPrefs.value, [key]: val }
}

async function handleSavePrefs() {
  savingPrefs.value = true
  try {
    await notificationApi.updateSettings(notifPrefs.value)
    message.success('通知偏好已保存')
  } finally {
    savingPrefs.value = false
  }
}

onMounted(() => {
  void loadProfile()
  void loadMyAudits()
  void loadIdentitiesAndPrefs()
})
</script>

<style scoped>
.profile-center {
  padding: 4px 0 24px;
}
.page-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 16px;
}
.page-header h2 {
  margin: 0;
  font-size: 20px;
}
.sub-desc {
  margin: 4px 0 0;
  color: rgba(255, 255, 255, 0.55);
  font-size: 13px;
}
.card-box {
  border-radius: 8px;
}
.muted {
  color: rgba(255, 255, 255, 0.45);
}
.pref-list {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.pref-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 12px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.06);
}
.pref-title {
  font-size: 14px;
  font-weight: 500;
}
.pref-desc {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.45);
  margin-top: 2px;
}
</style>
