<!--
通知管理页面 - 完整实现 (对接后端持久化)
-->

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { message } from 'ant-design-vue'
import {
  BellOutlined,
  PlusOutlined,
  DeleteOutlined,
  ExperimentOutlined,
  SaveOutlined,
  SendOutlined,
  GlobalOutlined,
} from '@ant-design/icons-vue'
import { settingsApi } from '@/api'
import { notificationApi, type NotificationDeliveryLog } from '@/modules/notification-center/api/notificationApi'
import { useUserStore } from '@/stores/user'
import { userApi } from '@/api'

const userStore = useUserStore()

interface NotificationChannel {
  id: string
  name: string
  type: 'feishu' | 'wechat' | 'dingtalk' | 'email'
  webhook: string
  secret: string
  enabled: boolean
  events: string[]
}

const channels = ref<NotificationChannel[]>([])
const loading = ref(false)
const smtpPlaceholder = '{"host":"smtp.example.com","port":465,"username":"bot@ex.com","use_ssl":true}'
const deliveryLogs = ref<NotificationDeliveryLog[]>([])
const deliveryLoading = ref(false)
const deliveryFilter = ref<{ channel?: string; status?: string }>({})

const deliveryColumns = [
  { title: '通道', key: 'channel', width: 130 },
  { title: '来源 / 事件', key: 'source', width: 170 },
  { title: '标题', dataIndex: 'title', key: 'title' },
  { title: '状态', key: 'status', width: 90 },
  { title: '耗时', key: 'latency_ms', width: 85 },
  { title: '错误信息', dataIndex: 'error_message', key: 'error_message', ellipsis: true },
  { title: '时间', key: 'created_at', width: 165 },
]

async function fetchDeliveryLogs() {
  deliveryLoading.value = true
  try {
    const res = await notificationApi.listDeliveries({
      channel: deliveryFilter.value.channel || undefined,
      status: deliveryFilter.value.status || undefined,
      limit: 50,
    })
    deliveryLogs.value = res.items || []
  } catch {
    deliveryLogs.value = []
  } finally {
    deliveryLoading.value = false
  }
}

function formatDeliveryTime(iso?: string) {
  if (!iso) return '-'
  return iso.replace('T', ' ').slice(0, 19)
}

function deliveryStatusColor(st: string) {
  const map: Record<string, string> = {
    sent: 'green',
    failed: 'red',
    deduped: 'gold',
    skipped: 'default',
  }
  return map[st] || 'default'
}

// ============== 消息中心全局开关 ==============
const featureEnabled = ref(true)
const featureLoading = ref(false)

async function fetchFeatureConfig() {
  try {
    const res = await notificationApi.getFeatureConfig()
    featureEnabled.value = res.enabled
  } catch { /* 非管理员不显示 */ }
}

async function handleFeatureToggle(val: boolean) {
  featureLoading.value = true
  try {
    await notificationApi.updateFeatureConfig(val)
    featureEnabled.value = val
    message.success(val ? '消息中心已启用' : '消息中心已关闭，所有用户将无法接收站内通知')
  } catch {
    message.error('操作失败，请重试')
    featureEnabled.value = !val // 回滚
  } finally {
    featureLoading.value = false
  }
}

// ============== 系统通知发送 ==============
const systemNotifVisible = ref(false)
const sendingSystemNotif = ref(false)
const systemNotifForm = ref({ title: '', content: '', to_all: true, recipient_ids: [] as string[] })
const allUsers = ref<{ id: string; label: string }[]>([])

async function fetchAllUsers() {
  try {
    const res = await userApi.list() as any[]
    allUsers.value = res.map(u => ({ id: u.id, label: u.full_name || u.username }))
  } catch { /* silent */ }
}

async function handleSendSystemNotif() {
  if (!systemNotifForm.value.title.trim() || !systemNotifForm.value.content.trim()) {
    message.warning('请填写通知标题和内容')
    return
  }
  sendingSystemNotif.value = true
  try {
    const payload: any = {
      title: systemNotifForm.value.title,
      content: systemNotifForm.value.content,
    }
    if (!systemNotifForm.value.to_all && systemNotifForm.value.recipient_ids.length > 0) {
      payload.recipient_ids = systemNotifForm.value.recipient_ids
    }
    const res = await notificationApi.sendSystem(payload)
    message.success(`系统通知已发送给 ${res.sent_to} 位用户`)
    systemNotifForm.value = { title: '', content: '', to_all: true, recipient_ids: [] }
    systemNotifVisible.value = false
  } catch {
    message.error('发送失败，请重试')
  } finally {
    sendingSystemNotif.value = false
  }
}

// ============== 原有通知渠道逻辑 ==============
const typeLabels: Record<string, { label: string; color: string }> = {
  feishu: { label: '飞书群', color: '#3370ff' },
  wechat: { label: '企业微信', color: '#07c160' },
  dingtalk: { label: '钉钉群', color: '#0082ef' },
  email: { label: 'SMTP 邮件', color: '#fa8c16' },
}

const eventOptions = [
  { value: 'exec_complete', label: '测试执行完成' },
  { value: 'exec_fail', label: '测试执行失败' },
  { value: 'suite_create', label: '新建测试套件' },
  { value: 'schedule_trigger', label: '定时任务触发' },
  { value: 'ai_generate', label: 'AI 用例生成完成' },
  { value: 'defect_notification', label: '缺陷通知 (总开关)' },
  { value: 'defect_created', label: '缺陷 - 新建提醒' },
  { value: 'defect_opened', label: '缺陷 - 打开提醒' },
  { value: 'status_changed', label: '缺陷 - 状态变更' },
  { value: 'manual_notify', label: '缺陷 - 手动催办' },
  { value: 'todo_reminder', label: '缺陷 - 每日待办汇总' },
]

const reminders = ref([
  { id: 'r1', time: '09:00', days: ['1', '2', '3', '4', '5'], message: '请查看今日测试执行计划', enabled: true },
  { id: 'r2', time: '18:00', days: ['1', '2', '3', '4', '5'], message: '请检查今日测试报告', enabled: true },
])

const dayOptions = [
  { value: '1', label: '周一' }, { value: '2', label: '周二' },
  { value: '3', label: '周三' }, { value: '4', label: '周四' },
  { value: '5', label: '周五' }, { value: '6', label: '周六' },
  { value: '0', label: '周日' },
]

async function fetchChannels() {
  loading.value = true
  try {
    const res = await settingsApi.listNotifications()
    channels.value = res as any
  } catch (err) {
    console.error('Fetch channels failed:', err)
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  fetchChannels()
  fetchDeliveryLogs()
  if (userStore.userInfo?.is_superuser) {
    fetchFeatureConfig()
    fetchAllUsers()
  }
})

function handleAddChannel() {
  channels.value.push({
    id: 'new-' + Date.now(),
    name: '新通知渠道',
    type: 'feishu',
    webhook: '',
    secret: '',
    enabled: false,
    events: [],
  })
}

async function handleDeleteChannel(id: string) {
  if (id.startsWith('new-')) {
    channels.value = channels.value.filter(c => c.id !== id)
    return
  }
  try {
    await settingsApi.deleteNotification(id)
    message.success('删除成功')
    await fetchChannels()
  } catch (err) {}
}

async function handleTestChannel(channel: NotificationChannel) {
  if (!channel.webhook) { message.warning(channel.type === 'email' ? '请先配置 SMTP 连接 JSON / URI' : '请先配置 Webhook 地址'); return }
  if (channel.id.startsWith('new-')) { message.warning('请先保存渠道配置'); return }

  try {
    const res: any = await settingsApi.testNotification(channel.id)
    message.success(res?.message || `测试消息已发送到「${channel.name}」`)
    void fetchDeliveryLogs()
  } catch {
    void fetchDeliveryLogs()
  }
}

async function handleSaveAll() {
  try {
    for (const channel of channels.value) {
      if (channel.id.startsWith('new-')) {
        const data = { ...channel }
        delete (data as any).id
        await settingsApi.createNotification(data)
      } else {
        await settingsApi.updateNotification(channel.id, channel)
      }
    }
    message.success('通知配置保存成功')
    await fetchChannels()
  } catch (err) {}
}

function handleAddReminder() {
  reminders.value.push({
    id: 'r' + Date.now(), time: '09:00', days: ['1', '2', '3', '4', '5'],
    message: '', enabled: false,
  })
}

function handleDeleteReminder(id: string) {
  reminders.value = reminders.value.filter(r => r.id !== id)
}
</script>

<template>
  <div class="notification-config">
    <div class="page-header">
      <div class="header-title">
        <BellOutlined class="header-icon" />
        <div>
          <h2>通知管理</h2>
          <p class="header-desc">配置飞书/企微/钉钉机器人通知、站内通知和定时提醒</p>
        </div>
      </div>
      <a-button type="primary" @click="handleSaveAll" v-if="userStore.hasPermission('config:notify:edit')"><SaveOutlined /> 保存配置</a-button>
    </div>

    <!-- 消息中心全局控制（具有通知管理权限的用户可见） -->
    <a-card v-if="userStore.hasPermission('config:notify:edit')" class="section-card" style="margin-bottom: 16px;">
      <template #title>
        <span><GlobalOutlined style="color: #1890ff; margin-right: 8px;" />站内消息中心</span>
      </template>
      <template #extra>
        <a-button
          type="primary"
          size="small"
          @click="systemNotifVisible = true"
        >
          <SendOutlined /> 发送系统通知
        </a-button>
      </template>

      <div class="feature-switch-row">
        <div class="feature-switch-info">
          <div class="feature-switch-label">消息中心功能开关</div>
          <div class="feature-switch-desc">
            关闭后，所有用户的铃铛图标将隐藏，站内通知功能完全停用。系统通知将同样停止发送。
          </div>
        </div>
        <a-tooltip :title="featureEnabled ? '点击关闭消息中心' : '点击开启消息中心'">
          <a-switch
            :checked="featureEnabled"
            :loading="featureLoading"
            checked-children="已启用"
            un-checked-children="已关闭"
            @change="handleFeatureToggle"
          />
        </a-tooltip>
      </div>
    </a-card>

    <a-spin :spinning="loading">
      <!-- 通知渠道 -->
      <a-card title="📢 通知渠道" class="section-card">
        <template #extra>
          <a-button size="small" @click="handleAddChannel" v-if="userStore.hasPermission('config:notify:edit')"><PlusOutlined /> 添加渠道</a-button>
        </template>

        <div v-for="channel in channels" :key="channel.id" class="channel-item">
          <div class="channel-header">
            <a-space>
              <a-switch v-model:checked="channel.enabled" size="small" />
              <a-input v-model:value="channel.name" size="small" style="width: 200px; font-weight: 500" />
              <a-select v-model:value="channel.type" size="small" style="width: 120px">
                <a-select-option v-for="(cfg, key) in typeLabels" :key="key" :value="key">
                  {{ cfg.label }}
                </a-select-option>
              </a-select>
            </a-space>
            <a-space>
              <a-button size="small" @click="handleTestChannel(channel)"><ExperimentOutlined /> 测试</a-button>
              <a-button size="small" danger @click="handleDeleteChannel(channel.id)" v-if="userStore.hasPermission('config:notify:edit')"><DeleteOutlined /></a-button>
            </a-space>
          </div>

          <a-row :gutter="16" style="margin-top: 8px">
            <a-col :span="14">
              <a-form-item :label="channel.type === 'email' ? 'SMTP 配置 (JSON 或 smtps://)' : 'Webhook URL'" style="margin-bottom: 8px">
                <a-input
                  v-model:value="channel.webhook"
                  size="small"
                  :placeholder="channel.type === 'email' ? smtpPlaceholder : 'Webhook 地址'"
                  style="font-family: monospace; font-size: 12px"
                />
              </a-form-item>
            </a-col>
            <a-col :span="10">
              <a-form-item :label="channel.type === 'email' ? 'SMTP 密码 / 授权码' : 'Secret / Token'" style="margin-bottom: 8px">
                <a-input-password v-model:value="channel.secret" size="small" placeholder="可选" />
              </a-form-item>
            </a-col>
          </a-row>

          <a-form-item label="触发事件" style="margin-bottom: 0">
            <a-checkbox-group v-model:value="channel.events" :options="eventOptions" />
          </a-form-item>
        </div>

        <a-empty v-if="!channels.length" description="暂无通知渠道" />
      </a-card>
    </a-spin>

    <!-- 全通道统一投递审计日志 -->
    <a-card title="📋 多通道投递审计日志" class="section-card" style="margin-top: 16px">
      <template #extra>
        <a-space>
          <a-select
            v-model:value="deliveryFilter.channel"
            size="small"
            allow-clear
            placeholder="全部通道"
            style="width: 130px"
            @change="fetchDeliveryLogs"
          >
            <a-select-option value="in_app">站内信</a-select-option>
            <a-select-option value="feishu_webhook">飞书群</a-select-option>
            <a-select-option value="feishu_dm">飞书私聊</a-select-option>
            <a-select-option value="wechat_webhook">企业微信</a-select-option>
            <a-select-option value="dingtalk_webhook">钉钉群</a-select-option>
            <a-select-option value="email">SMTP 邮件</a-select-option>
          </a-select>
          <a-select
            v-model:value="deliveryFilter.status"
            size="small"
            allow-clear
            placeholder="全部状态"
            style="width: 110px"
            @change="fetchDeliveryLogs"
          >
            <a-select-option value="sent">已送达</a-select-option>
            <a-select-option value="failed">失败</a-select-option>
            <a-select-option value="deduped">已去重</a-select-option>
            <a-select-option value="skipped">已跳过</a-select-option>
          </a-select>
          <a-button size="small" @click="fetchDeliveryLogs">刷新</a-button>
        </a-space>
      </template>

      <a-table
        size="small"
        :columns="deliveryColumns"
        :data-source="deliveryLogs"
        :loading="deliveryLoading"
        :pagination="{ pageSize: 10 }"
        row-key="id"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'channel'">
            <a-tag color="blue">{{ record.channel }}</a-tag>
          </template>
          <template v-else-if="column.key === 'source'">
            <span>{{ record.source }} / {{ record.event_type }}</span>
          </template>
          <template v-else-if="column.key === 'status'">
            <a-tag :color="deliveryStatusColor(record.status)">{{ record.status }}</a-tag>
          </template>
          <template v-else-if="column.key === 'latency_ms'">
            {{ record.latency_ms }} ms
          </template>
          <template v-else-if="column.key === 'created_at'">
            {{ formatDeliveryTime(record.created_at) }}
          </template>
        </template>
      </a-table>
    </a-card>

    <!-- 定时提醒 -->
    <a-card title="⏰ 定时提醒" class="section-card" style="margin-top: 16px">
      <template #extra>
        <a-button size="small" @click="handleAddReminder"><PlusOutlined /> 添加提醒</a-button>
      </template>

      <div v-for="reminder in reminders" :key="reminder.id" class="reminder-item">
        <a-space align="start" wrap>
          <a-switch v-model:checked="reminder.enabled" size="small" />
          <a-time-picker v-model:value="reminder.time" format="HH:mm" size="small" value-format="HH:mm" style="width: 100px" />
          <a-checkbox-group v-model:value="reminder.days" :options="dayOptions" />
          <a-input v-model:value="reminder.message" size="small" placeholder="提醒内容" style="width: 300px" />
          <a-button type="text" size="small" danger @click="handleDeleteReminder(reminder.id)"><DeleteOutlined /></a-button>
        </a-space>
      </div>

      <a-empty v-if="!reminders.length" description="暂无定时提醒" />
    </a-card>

    <!-- 发送系统通知弹窗 -->
    <a-modal
      v-model:open="systemNotifVisible"
      title="发送系统通知"
      width="480px"
      :confirm-loading="sendingSystemNotif"
      ok-text="发送"
      @ok="handleSendSystemNotif"
      @cancel="systemNotifVisible = false"
    >
      <a-form layout="vertical" style="margin-top: 8px;">
        <a-form-item label="通知标题" required>
          <a-input v-model:value="systemNotifForm.title" placeholder="请输入通知标题" />
        </a-form-item>
        <a-form-item label="通知内容" required>
          <a-textarea v-model:value="systemNotifForm.content" :rows="4" placeholder="请输入通知内容" />
        </a-form-item>
        <a-form-item label="接收范围">
          <a-radio-group v-model:value="systemNotifForm.to_all">
            <a-radio :value="true">全体用户</a-radio>
            <a-radio :value="false">指定用户</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item v-if="!systemNotifForm.to_all" label="选择用户">
          <a-select
            v-model:value="systemNotifForm.recipient_ids"
            mode="multiple"
            placeholder="请选择接收用户"
            :options="allUsers.map(u => ({ value: u.id, label: u.label }))"
            show-search
            option-filter-prop="label"
          />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.notification-config {
  .page-header {
    display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 20px;
    .header-title {
      display: flex; align-items: center; gap: 12px;
      .header-icon { font-size: 28px; color: #fa541c; background: rgba(250, 84, 28, 0.1); padding: 10px; border-radius: 10px; }
      h2 { margin: 0; font-size: 20px; font-weight: 600; }
      .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
    }
  }

  .section-card { border-radius: 8px; }

  .channel-item {
    padding: 16px; border: 1px solid rgba(255,255,255,0.06); border-radius: 8px;
    margin-bottom: 16px; transition: all 0.3s;
    &:hover { border-color: rgba(255,255,255,0.12); }
    .channel-header { display: flex; justify-content: space-between; align-items: center; }
  }

  .reminder-item {
    padding: 12px 16px; border: 1px solid rgba(255,255,255,0.06); border-radius: 8px;
    margin-bottom: 8px;
  }

  .feature-switch-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    padding: 4px 0;
  }
  .feature-switch-info { flex: 1; }
  .feature-switch-label { font-size: 14px; font-weight: 500; color: rgba(255,255,255,0.85); }
  .feature-switch-desc { font-size: 12px; color: rgba(255,255,255,0.4); margin-top: 4px; }
}
</style>
