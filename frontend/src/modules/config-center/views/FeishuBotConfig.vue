<script setup lang="ts">
/**
 * 管理员：独立飞书自建应用配置、1v1 私聊提醒策略与通讯录独立匹配（auto 永不覆盖 manual）
 */
import { computed, onMounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import {
  CheckCircleOutlined,
  CloseCircleOutlined,
  LinkOutlined,
  ReloadOutlined,
  SaveOutlined,
  SendOutlined,
  SyncOutlined,
  UserAddOutlined,
} from '@ant-design/icons-vue'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'

const loading = ref(false)
const saving = ref(false)
const testing = ref(false)
const matching = ref(false)
const triggering = ref<string | null>(null)
const showAdvanced = ref(false)

const cfg = ref<any>({
  configured: false,
  enabled: true,
  bot_name: 'NovaDev 智能研发助手',
  app_id: '',
  app_secret: '',
  app_secret_masked: '',
  encrypt_key: '',
  encrypt_key_masked: '',
  verification_token: '',
  verification_token_masked: '',
  ws_enabled: true,
  daily_digest_time: '09:00',
  due_reminder_enabled: true,
  frontend_url: '',
})

const testResult = ref<{ ok: boolean; detail: string; warning?: string | null } | null>(null)
const bindings = ref<any[]>([])
const bindingSearch = ref('')

// 手工绑定弹窗
const bindModalOpen = ref(false)
const bindingSubmitting = ref(false)
const bindForm = ref<{
  user_id: string
  username: string
  full_name: string
  open_id: string
  email: string
  mobile: string
  notify_enabled: boolean
}>({
  user_id: '',
  username: '',
  full_name: '',
  open_id: '',
  email: '',
  mobile: '',
  notify_enabled: true,
})

const filteredBindings = computed(() => {
  const kw = bindingSearch.value.trim().toLowerCase()
  if (!kw) return bindings.value
  return bindings.value.filter(
    (b) =>
      String(b.username || '').toLowerCase().includes(kw) ||
      String(b.full_name || '').toLowerCase().includes(kw) ||
      String(b.email || '').toLowerCase().includes(kw) ||
      String(b.open_id || '').toLowerCase().includes(kw),
  )
})

const boundCount = computed(() => bindings.value.filter((b) => b.bound).length)

function extractErr(e: any, fallback: string): string {
  return e?.response?.data?.detail || e?.response?.data?.message || e?.message || fallback
}

async function loadAll() {
  loading.value = true
  try {
    const [c, b]: any = await Promise.all([
      aiPlatformApi.getFeishuConfig(),
      aiPlatformApi.listFeishuBindings(),
    ])
    if (c) {
      cfg.value = {
        ...cfg.value,
        ...c,
        app_secret: '',
        encrypt_key: '',
        verification_token: '',
      }
    }
    bindings.value = Array.isArray(b) ? b : []
  } catch (e: any) {
    message.error(extractErr(e, '加载飞书配置失败'))
  } finally {
    loading.value = false
  }
}

async function saveConfig() {
  const appId = String(cfg.value.app_id || '').trim()
  const appSecret = String(cfg.value.app_secret || '').trim()
  if (appId.length < 2) {
    message.warning('请填写正确的飞书 App ID（例如 cli_xxxxxxxx）')
    return
  }
  if (!cfg.value.configured && !appSecret) {
    message.warning('首次配置必须填写飞书 App Secret')
    return
  }
  if (!/^\d{2}:\d{2}$/.test(String(cfg.value.daily_digest_time || ''))) {
    message.warning('每日汇总时间格式必须为 HH:MM（例如 09:00）')
    return
  }

  saving.value = true
  try {
    await aiPlatformApi.saveFeishuConfig({
      enabled: Boolean(cfg.value.enabled),
      bot_name: cfg.value.bot_name || 'NovaDev 智能研发助手',
      app_id: appId,
      app_secret: appSecret || undefined,
      encrypt_key: String(cfg.value.encrypt_key || '').trim() || undefined,
      verification_token: String(cfg.value.verification_token || '').trim() || undefined,
      ws_enabled: Boolean(cfg.value.ws_enabled),
      daily_digest_time: cfg.value.daily_digest_time || '09:00',
      due_reminder_enabled: Boolean(cfg.value.due_reminder_enabled),
      frontend_url: String(cfg.value.frontend_url || '').trim() || undefined,
    })
    message.success('飞书自建应用配置已加密保存')
    await loadAll()
  } catch (e: any) {
    message.error(extractErr(e, '保存飞书配置失败'))
  } finally {
    saving.value = false
  }
}

async function testConn() {
  const appId = String(cfg.value.app_id || '').trim()
  const appSecret = String(cfg.value.app_secret || '').trim()
  if (!appId || (!appSecret && !cfg.value.configured)) {
    const tip = '请先填写飞书 App ID 与 App Secret 后再测试连通性'
    testResult.value = { ok: false, detail: tip }
    message.warning(tip)
    return
  }

  testing.value = true
  testResult.value = null
  try {
    const res: any = await aiPlatformApi.testFeishuConfig({
      app_id: appId,
      app_secret: appSecret || undefined,
      bot_name: cfg.value.bot_name || undefined,
      send_test_dm_to_me: true,
    })
    testResult.value = {
      ok: Boolean(res?.ok),
      detail: res?.detail || (res?.ok ? '连接验证成功' : '连接验证失败'),
      warning: res?.warning || null,
    }
    if (res?.ok) {
      if (res?.warning) {
        message.warning(res.warning)
      } else {
        message.success(res.detail || '连接验证成功')
      }
    } else {
      message.error(res?.detail || '飞书连接验证失败')
    }
  } catch (e: any) {
    const errMsg = extractErr(e, '飞书连通性测试请求失败')
    testResult.value = { ok: false, detail: errMsg }
    message.error(errMsg)
  } finally {
    testing.value = false
  }
}

async function autoMatch() {
  if (!cfg.value.configured) {
    message.warning('请先保存飞书 App ID 与 App Secret 配置后再执行通讯录匹配')
    return
  }
  matching.value = true
  try {
    const res: any = await aiPlatformApi.automatchFeishuBindings()
    message.success(
      `自动匹配完成：扫描 ${res.scanned || 0} 人，命中 ${res.matched || 0} 人`,
    )
    await loadAll()
  } catch (e: any) {
    message.error(extractErr(e, '自动匹配失败'))
  } finally {
    matching.value = false
  }
}

async function triggerReminder(kind: 'due_scan' | 'daily_digest') {
  if (!cfg.value.configured) {
    message.warning('请先保存并启用飞书自建应用配置')
    return
  }
  triggering.value = kind
  try {
    const res: any = await aiPlatformApi.triggerFeishuReminders(kind)
    message.success(`已触发推送：成功发送 ${res.sent_count || 0} 条`)
  } catch (e: any) {
    message.error(extractErr(e, '手动触发提醒失败'))
  } finally {
    triggering.value = null
  }
}

function openManualBind(record: any) {
  bindForm.value = {
    user_id: record.user_id,
    username: record.username,
    full_name: record.full_name || record.username,
    open_id: record.open_id || '',
    email: record.is_shadow_email ? '' : record.email || '',
    mobile: record.mobile || '',
    notify_enabled: record.notify_enabled ?? true,
  }
  bindModalOpen.value = true
}

async function submitManualBind() {
  const { open_id, email, mobile } = bindForm.value
  if (!open_id.trim() && !email.trim() && !mobile.trim()) {
    message.warning('请至少填写飞书 open_id、企业邮箱或手机号之一')
    return
  }
  bindingSubmitting.value = true
  try {
    await aiPlatformApi.upsertFeishuBinding({
      user_id: bindForm.value.user_id,
      open_id: open_id.trim() || undefined,
      email: email.trim() || undefined,
      mobile: mobile.trim() || undefined,
      notify_enabled: bindForm.value.notify_enabled,
    })
    message.success(`已完成 ${bindForm.value.full_name} 的飞书绑定`)
    bindModalOpen.value = false
    await loadAll()
  } catch (e: any) {
    message.error(extractErr(e, '手工绑定失败'))
  } finally {
    bindingSubmitting.value = false
  }
}

async function handleUnbind(record: any) {
  try {
    await aiPlatformApi.deleteFeishuBinding(record.user_id)
    message.success(`已解除 ${record.full_name || record.username} 的飞书绑定`)
    await loadAll()
  } catch (e: any) {
    message.error(extractErr(e, '解绑失败'))
  }
}

onMounted(loadAll)
</script>

<template>
  <div class="feishu-config-page">
    <div class="feishu-header">
      <div>
        <div class="feishu-title">飞书自建应用与 1v1 通知配置</div>
        <div class="feishu-sub">
          配置企业自建飞书应用后，支持 ai-worker 长连接收发消息、1v1 私聊审批卡片、临近逾期提醒与每日个人汇总。
        </div>
      </div>
      <a-space>
        <a-tag :color="cfg.configured ? (cfg.enabled ? 'green' : 'gold') : 'default'">
          {{ cfg.configured ? (cfg.enabled ? '已配置并启用' : '已配置（未启用）') : '尚未配置凭证' }}
        </a-tag>
        <a-button :loading="loading" @click="loadAll">
          <template #icon><ReloadOutlined /></template>
          刷新
        </a-button>
      </a-space>
    </div>

    <a-space direction="vertical" style="width: 100%" :size="16">
      <a-card title="1. 飞书自建应用凭证与推送策略" size="small" class="dark-card">
        <a-alert
          v-if="!cfg.configured"
          type="info"
          show-icon
          style="margin-bottom: 16px"
          message="接入指引：请先在飞书开放平台创建企业自建应用，开启「机器人」与「长连接接收事件」，将 App ID 与 App Secret 填入下方后点击「测试连通性」或「保存配置」。"
        />

        <a-alert
          v-if="testResult"
          :type="testResult.ok ? (testResult.warning ? 'warning' : 'success') : 'error'"
          show-icon
          closable
          style="margin-bottom: 16px"
          :message="testResult.ok ? '连通性测试通过' : '连通性测试未通过'"
          :description="testResult.detail"
          @close="testResult = null"
        />

        <a-form layout="vertical" style="max-width: 760px">
          <a-row :gutter="16">
            <a-col :span="12">
              <a-form-item label="启用飞书应用">
                <a-switch v-model:checked="cfg.enabled" />
                <span class="field-hint">关闭后将暂停飞书机器人消息与定时提醒</span>
              </a-form-item>
            </a-col>
            <a-col :span="12">
              <a-form-item label="启用 WS 长连接模式">
                <a-switch v-model:checked="cfg.ws_enabled" />
                <span class="field-hint">推荐开启：内网部署无需公网 Webhook 域名</span>
              </a-form-item>
            </a-col>
          </a-row>

          <a-row :gutter="16">
            <a-col :span="12">
              <a-form-item label="机器人名称">
                <a-input v-model:value="cfg.bot_name" placeholder="例如：NovaDev 智能研发助手" />
              </a-form-item>
            </a-col>
            <a-col :span="12">
              <a-form-item label="App ID" required>
                <a-input v-model:value="cfg.app_id" placeholder="例如：cli_a6xxxxxxxxxxxx" />
              </a-form-item>
            </a-col>
          </a-row>

          <a-form-item :label="cfg.configured ? 'App Secret（已加密保存，留空则保持不变）' : 'App Secret'" :required="!cfg.configured">
            <a-input-password
              v-model:value="cfg.app_secret"
              autocomplete="new-password"
              :placeholder="cfg.app_secret_masked ? `已保存（${cfg.app_secret_masked}），如需更换请输入新密钥` : '请输入飞书应用 App Secret'"
            />
          </a-form-item>

          <a-row :gutter="16">
            <a-col :span="12">
              <a-form-item label="每日个人汇总时间 (东八区 HH:MM)">
                <a-input v-model:value="cfg.daily_digest_time" placeholder="09:00" />
              </a-form-item>
            </a-col>
            <a-col :span="12">
              <a-form-item label="临近到期 / 逾期 1v1 提醒">
                <a-switch v-model:checked="cfg.due_reminder_enabled" />
                <span class="field-hint">仅向责任人本人私聊推送</span>
              </a-form-item>
            </a-col>
          </a-row>

          <div style="margin-bottom: 12px">
            <a-button type="link" size="small" style="padding: 0" @click="showAdvanced = !showAdvanced">
              {{ showAdvanced ? '收起高级回调与跳转配置 ▲' : '展开高级回调与跳转配置（HTTP Webhook / 卡片跳转链接）▼' }}
            </a-button>
          </div>

          <template v-if="showAdvanced">
            <a-row :gutter="16">
              <a-col :span="12">
                <a-form-item label="Encrypt Key（可选，HTTP 回调加密时使用）">
                  <a-input-password
                    v-model:value="cfg.encrypt_key"
                    autocomplete="new-password"
                    :placeholder="cfg.encrypt_key_masked ? `已保存（${cfg.encrypt_key_masked}），留空不变` : '留空不启用'"
                  />
                </a-form-item>
              </a-col>
              <a-col :span="12">
                <a-form-item label="Verification Token（可选）">
                  <a-input-password
                    v-model:value="cfg.verification_token"
                    autocomplete="new-password"
                    :placeholder="cfg.verification_token_masked ? `已保存（${cfg.verification_token_masked}），留空不变` : '留空不启用'"
                  />
                </a-form-item>
              </a-col>
            </a-row>
            <a-form-item label="平台前端访问地址（用于飞书卡片中「查看详情」按钮跳转）">
              <a-input v-model:value="cfg.frontend_url" placeholder="例如：http://172.16.20.241:9096" />
            </a-form-item>
          </template>

          <a-space wrap>
            <a-button type="primary" :loading="saving" @click="saveConfig">
              <template #icon><SaveOutlined /></template>
              保存配置
            </a-button>
            <a-button :loading="testing" @click="testConn">
              <template #icon><LinkOutlined /></template>
              测试连通性
            </a-button>
            <a-button
              :loading="triggering === 'due_scan'"
              :disabled="!cfg.configured"
              @click="triggerReminder('due_scan')"
            >
              <template #icon><SendOutlined /></template>
              手动扫描到期提醒
            </a-button>
            <a-button
              :loading="triggering === 'daily_digest'"
              :disabled="!cfg.configured"
              @click="triggerReminder('daily_digest')"
            >
              <template #icon><SendOutlined /></template>
              手动推送每日汇总
            </a-button>
          </a-space>
        </a-form>
      </a-card>

      <a-card size="small" class="dark-card">
        <template #title>
          <span>2. 平台成员 ↔ 飞书 open_id 独立绑定表</span>
          <a-tag style="margin-left: 8px" color="blue">已绑定 {{ boundCount }} / {{ bindings.length }}</a-tag>
        </template>
        <template #extra>
          <a-space>
            <a-input-search
              v-model:value="bindingSearch"
              placeholder="搜索账号/姓名/邮箱/open_id"
              style="width: 240px"
              size="small"
              allow-clear
            />
            <a-button type="primary" size="small" :loading="matching" :disabled="!cfg.configured" @click="autoMatch">
              <template #icon><SyncOutlined /></template>
              按邮箱/手机一键自动匹配
            </a-button>
          </a-space>
        </template>

        <a-table
          :data-source="filteredBindings"
          :loading="loading"
          size="small"
          row-key="user_id"
          :pagination="{ pageSize: 15, showSizeChanger: false }"
        >
          <a-table-column title="平台账号" data-index="username" width="140" />
          <a-table-column title="姓名" data-index="full_name" width="130">
            <template #default="{ text }">{{ text || '-' }}</template>
          </a-table-column>
          <a-table-column title="邮箱 / 手机" key="contact" width="220">
            <template #default="{ record }">
              <div v-if="record.email && !record.is_shadow_email">{{ record.email }}</div>
              <div v-if="record.mobile" style="color: #8b949e; font-size: 12px">{{ record.mobile }}</div>
              <span v-if="(!record.email || record.is_shadow_email) && !record.mobile" style="color: #6e7681">未填写</span>
            </template>
          </a-table-column>
          <a-table-column title="状态" key="bound" width="100">
            <template #default="{ record }">
              <a-tag v-if="record.bound" color="green">
                <CheckCircleOutlined /> 已绑定
              </a-tag>
              <a-tag v-else color="default">
                <CloseCircleOutlined /> 未绑定
              </a-tag>
            </template>
          </a-table-column>
          <a-table-column title="飞书 open_id" data-index="open_id">
            <template #default="{ text }">
              <span v-if="text" class="mono-id">{{ text }}</span>
              <span v-else style="color: #6e7681">-</span>
            </template>
          </a-table-column>
          <a-table-column title="绑定方式" data-index="bind_method" width="100">
            <template #default="{ text }">
              <a-tag v-if="text === 'manual'" color="purple">手工锁定</a-tag>
              <a-tag v-else-if="text === 'auto'" color="cyan">自动匹配</a-tag>
              <span v-else style="color: #6e7681">-</span>
            </template>
          </a-table-column>
          <a-table-column title="操作" width="160">
            <template #default="{ record }">
              <a-space size="small">
                <a-button size="small" @click="openManualBind(record)">
                  <template #icon><UserAddOutlined /></template>
                  {{ record.bound ? '修改' : '绑定' }}
                </a-button>
                <a-popconfirm
                  v-if="record.open_id"
                  title="确认解除该成员的飞书绑定？"
                  @confirm="handleUnbind(record)"
                >
                  <a-button danger size="small">解绑</a-button>
                </a-popconfirm>
              </a-space>
            </template>
          </a-table-column>
        </a-table>
      </a-card>
    </a-space>

    <a-modal
      v-model:open="bindModalOpen"
      :title="`手工绑定飞书成员：${bindForm.full_name} (${bindForm.username})`"
      :confirm-loading="bindingSubmitting"
      ok-text="确认绑定"
      cancel-text="取消"
      @ok="submitManualBind"
    >
      <a-alert
        type="info"
        show-icon
        style="margin-bottom: 12px"
        message="可直接填写飞书 open_id（ou_xxx），也可只填企业邮箱或手机号由系统调飞书通讯录自动反查。手工绑定后不会被自动匹配覆盖。"
      />
      <a-form layout="vertical">
        <a-form-item label="飞书 open_id（优先使用）">
          <a-input v-model:value="bindForm.open_id" placeholder="例如：ou_xxxxxxxxxxxxxxxx" />
        </a-form-item>
        <a-form-item label="企业邮箱（留空 open_id 时用于反查）">
          <a-input v-model:value="bindForm.email" placeholder="name@company.com" />
        </a-form-item>
        <a-form-item label="手机号（留空 open_id 时用于反查）">
          <a-input v-model:value="bindForm.mobile" placeholder="138xxxxxxxx" />
        </a-form-item>
        <a-form-item label="允许接收 1v1 飞书通知">
          <a-switch v-model:checked="bindForm.notify_enabled" />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style scoped>
.feishu-config-page {
  height: calc(100vh - 104px);
  overflow-y: auto;
  padding: 16px 20px 32px;
  background: #0d1117;
  color: #e6edf3;
}

.feishu-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  margin-bottom: 16px;
}

.feishu-title {
  font-size: 18px;
  font-weight: 600;
  color: #f0f6fc;
}

.feishu-sub {
  margin-top: 4px;
  font-size: 13px;
  color: #8b949e;
}

.dark-card {
  background: #161b22;
  border-color: #30363d;
}

.field-hint {
  margin-left: 10px;
  font-size: 12px;
  color: #8b949e;
}

.mono-id {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
  color: #79c0ff;
}
</style>
