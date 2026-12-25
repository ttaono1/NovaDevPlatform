<script setup lang="ts">
/**
 * 管理员：执行服务器（全局共享 vs 个人专属）、Host Agent 一键安装与脚本下载、
 * 个人 Linux 隔离环境开通、以及四级个人安全执行策略配置。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  AuditOutlined,
  CloudDownloadOutlined,
  CodeOutlined,
  CopyOutlined,
  DeleteOutlined,
  EditOutlined,
  KeyOutlined,
  PlusOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  TeamOutlined,
  UserAddOutlined,
} from '@ant-design/icons-vue'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'

const router = useRouter()

const loading = ref(false)
const servers = ref<any[]>([])
const userPolicies = ref<any[]>([])
const globalPolicy = ref<any>(null)
const systemHardDeny = ref<string[]>([])
const tenantUsers = ref<Array<{ id: string; username: string; full_name: string }>>([])
const toolCatalog = ref<Array<{ name: string; description: string; is_write?: boolean }>>([])

// 注册 / 编辑执行服务器弹窗
const srvModalOpen = ref(false)
const editingServerId = ref<string | null>(null)
const srvSubmitting = ref(false)
const srvForm = ref({
  name: '',
  host: '',
  description: '',
  scope: 'global' as 'global' | 'personal',
  owner_id: undefined as string | undefined,
  shared_user_ids: [] as string[],
  home_base_dir: '/archive/home',
  team_config_dir: '/opt/claude-code-config',
  max_sessions_per_user: 20,
  is_personal_exempt: false,
  enabled: true,
})

// 一键安装指引 & 脚本下载弹窗（动态读取当前访问地址，支持自定义内网/域名地址）
const guideModalOpen = ref(false)
const guideTab = ref<'online' | 'script' | 'offline' | 'ops'>('online')
const guidePlatformUrl = ref(window.location.origin)
const guideState = ref<{
  serverName: string
  scope: string
  agentToken: string
  homeBaseDir: string
  teamConfigDir: string
}>({
  serverName: '',
  scope: 'global',
  agentToken: '',
  homeBaseDir: '/archive/home',
  teamConfigDir: '/opt/claude-code-config',
})

const guideNormalizedBase = computed(() => (guidePlatformUrl.value || window.location.origin).trim().replace(/\/+$/, ''))
const guideWsUrl = computed(() => `${guideNormalizedBase.value.replace(/^https:\/\//, 'wss://').replace(/^http:\/\//, 'ws://')}/api/v1/ai-platform/host/connect`)
const guideRawScriptUrl = computed(() => `${guideNormalizedBase.value}${aiPlatformApi.getHostInstallScriptDownloadUrl()}`)
const guideScriptDownloadUrl = computed(
  () => `${guideRawScriptUrl.value}?platform_url=${encodeURIComponent(guideNormalizedBase.value)}`,
)
const guidePackageUrl = computed(() => `${guideNormalizedBase.value}${aiPlatformApi.getHostPackageDownloadUrl()}`)
const guideInstallCommand = computed(() => {
  const tok = guideState.value.agentToken || '<请先点击「重置令牌」或「注册服务器」获取 tpagent_ 令牌>'
  return `curl -fsSL "${guideRawScriptUrl.value}" | sudo PLATFORM_URL="${guideNormalizedBase.value}" MASTER_WS_URL="${guideWsUrl.value}" AGENT_TOKEN="${tok}" HOME_BASE_DIR="${guideState.value.homeBaseDir}" TEAM_CONFIG_DIR="${guideState.value.teamConfigDir}" bash`
})
const guideManualScriptCmd = computed(() => {
  const tok = guideState.value.agentToken || 'tpagent_你的令牌'
  return `sudo PLATFORM_URL="${guideNormalizedBase.value}" MASTER_WS_URL="${guideWsUrl.value}" AGENT_TOKEN="${tok}" bash install_novadev_host_agent.sh`
})
const guideOfflineCmd = computed(() => {
  const tok = guideState.value.agentToken || 'tpagent_你的令牌'
  return `sudo LOCAL_PACKAGE="./novadev-host-agent.tar.gz" MASTER_WS_URL="${guideWsUrl.value}" AGENT_TOKEN="${tok}" bash install_novadev_host_agent.sh`
})
const guideOpsCmds = `systemctl status novadev-host-agent       # 查看运行状态
journalctl -u novadev-host-agent -f       # 实时查看连接与执行日志
cat /etc/novadev-host-agent/agent.env     # 检查 WS 地址与令牌配置
systemctl restart novadev-host-agent      # 修改配置后重启生效`

// 服务器已开通用户抽屉
const usersDrawerOpen = ref(false)
const usersDrawerTitle = ref('')
const serverUsersLoading = ref(false)
const serverUsers = ref<any[]>([])

// 一键开通个人 Linux 隔离环境
const provSubmitting = ref(false)
const provForm = ref({
  target_user_id: undefined as string | undefined,
  server_id: undefined as string | undefined,
  linux_username: '',
  permission_mode_max: 'auto',
})

// 个人四级执行安全策略弹窗
const policyModalOpen = ref(false)
const policySubmitting = ref(false)
const BUILTIN_TOOLS = ['Bash', 'Edit', 'Write', 'Read', 'WebFetch', 'WebSearch']
const policyForm = ref({
  is_global: false,
  target_user_id: undefined as string | undefined,
  permission_mode_max: 'auto' as 'manual' | 'accept_edits' | 'auto',
  allowed_server_ids: [] as string[],
  builtin_tool_policies: {} as Record<string, string>,
  bash_rules: [] as Array<{ prefix: string; action: 'allow' | 'ask' | 'deny' }>,
  platform_mcp_policies: {} as Record<string, string>,
})

const userOptionFilter = (input: string, option: any) =>
  String(option?.label || '').toLowerCase().includes(input.toLowerCase())

const userOptions = computed(() =>
  tenantUsers.value.map((u) => ({
    value: u.id,
    label: `${u.full_name || u.username} (${u.username})`,
    username: u.username,
  })),
)

const serverNameMap = computed(() => {
  const m: Record<string, string> = {}
  for (const s of servers.value) m[s.id] = s.name
  return m
})

function extractErr(e: any, fallback: string): string {
  return e?.response?.data?.detail || e?.response?.data?.message || e?.message || fallback
}

async function copyText(text: string, tip = '已复制到剪贴板') {
  if (!text) {
    message.warning('没有可复制的内容')
    return
  }
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
      message.success(tip)
      return
    }
  } catch {
    // 非 HTTPS 环境或权限受限，自动降级至 textarea + execCommand
  }
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.setAttribute('readonly', 'readonly')
    ta.style.position = 'fixed'
    ta.style.top = '-9999px'
    ta.style.left = '-9999px'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.focus()
    ta.select()
    ta.setSelectionRange(0, text.length)
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    if (ok) {
      message.success(tip)
    } else {
      message.warning('当前浏览器拦截了自动复制，请手动选中文本按 Ctrl+C / Cmd+C')
    }
  } catch {
    message.warning('复制失败，请手动选中复制')
  }
}

async function loadAll() {
  loading.value = true
  try {
    const [s, pol, users, tools]: any = await Promise.all([
      aiPlatformApi.listManagedServers(),
      aiPlatformApi.listUserPolicies(),
      aiPlatformApi.listGatewayUsersSimple().catch(() => []),
      aiPlatformApi.listPlatformTools().catch(() => []),
    ])
    servers.value = Array.isArray(s) ? s : []
    userPolicies.value = Array.isArray(pol?.policies) ? pol.policies : []
    globalPolicy.value = pol?.global_policy || null
    systemHardDeny.value = Array.isArray(pol?.system_hard_deny_bash) ? pol.system_hard_deny_bash : []
    tenantUsers.value = Array.isArray(users) ? users : []
    toolCatalog.value = Array.isArray(tools) ? tools : []
    if (!provForm.value.server_id && servers.value.length > 0) {
      provForm.value.server_id = servers.value[0].id
    }
  } catch (e: any) {
    message.error(extractErr(e, '加载执行服务器与策略失败'))
  } finally {
    loading.value = false
  }
}

function openCreateServer() {
  editingServerId.value = null
  srvForm.value = {
    name: '',
    host: '',
    description: '',
    scope: 'global',
    owner_id: undefined,
    shared_user_ids: [],
    home_base_dir: '/archive/home',
    team_config_dir: '/opt/claude-code-config',
    max_sessions_per_user: 20,
    is_personal_exempt: false,
    enabled: true,
  }
  srvModalOpen.value = true
}

function openEditServer(rec: any) {
  editingServerId.value = rec.id
  srvForm.value = {
    name: rec.name || '',
    host: rec.host || '',
    description: rec.description || '',
    scope: rec.scope === 'personal' ? 'personal' : 'global',
    owner_id: rec.owner_id || undefined,
    shared_user_ids: Array.isArray(rec.shared_user_ids) ? [...rec.shared_user_ids] : [],
    home_base_dir: rec.home_base_dir || '/archive/home',
    team_config_dir: rec.team_config_dir || '/opt/claude-code-config',
    max_sessions_per_user: rec.max_sessions_per_user ?? 20,
    is_personal_exempt: Boolean(rec.is_personal_exempt),
    enabled: rec.enabled !== false,
  }
  srvModalOpen.value = true
}

function openGeneralGuide(rec?: any) {
  guidePlatformUrl.value = window.location.origin
  guideState.value = {
    serverName: rec?.name || '新执行服务器',
    scope: rec?.scope || 'global',
    agentToken: '',
    homeBaseDir: rec?.home_base_dir || '/archive/home',
    teamConfigDir: rec?.team_config_dir || '/opt/claude-code-config',
  }
  guideModalOpen.value = true
}

async function submitServer() {
  if (!srvForm.value.name.trim() || !srvForm.value.host.trim()) {
    message.warning('请填写服务器名称与 IP/主机名')
    return
  }
  if (srvForm.value.scope === 'personal' && !srvForm.value.owner_id) {
    message.warning('个人专属服务器必须指定归属用户')
    return
  }
  srvSubmitting.value = true
  try {
    if (editingServerId.value) {
      await aiPlatformApi.updateManagedServer(editingServerId.value, {
        ...srvForm.value,
        owner_id: srvForm.value.scope === 'personal' ? srvForm.value.owner_id : null,
      })
      srvModalOpen.value = false
      message.success('服务器配置已更新')
      await loadAll()
    } else {
      const res: any = await aiPlatformApi.registerManagedServer({
        ...srvForm.value,
        owner_id: srvForm.value.scope === 'personal' ? srvForm.value.owner_id : null,
      })
      srvModalOpen.value = false
      guidePlatformUrl.value = window.location.origin
      guideState.value = {
        serverName: res.name,
        scope: res.scope || srvForm.value.scope,
        agentToken: res.agent_token || '',
        homeBaseDir: srvForm.value.home_base_dir || '/archive/home',
        teamConfigDir: srvForm.value.team_config_dir || '/opt/claude-code-config',
      }
      guideModalOpen.value = true
      message.success('服务器已注册，请复制下方一键安装命令到目标 Linux 机器执行')
      await loadAll()
    }
  } catch (e: any) {
    message.error(extractErr(e, '保存服务器失败'))
  } finally {
    srvSubmitting.value = false
  }
}

async function handleResetToken(rec: any) {
  try {
    const res: any = await aiPlatformApi.resetManagedServerToken(rec.id)
    guidePlatformUrl.value = window.location.origin
    guideState.value = {
      serverName: res.name || rec.name,
      scope: rec.scope || 'global',
      agentToken: res.agent_token || '',
      homeBaseDir: rec.home_base_dir || '/archive/home',
      teamConfigDir: rec.team_config_dir || '/opt/claude-code-config',
    }
    guideModalOpen.value = true
    message.success('Agent 令牌已重置，请在新弹窗中复制更新命令')
    await loadAll()
  } catch (e: any) {
    message.error(extractErr(e, '重置令牌失败'))
  }
}

async function handleDeleteServer(rec: any) {
  try {
    await aiPlatformApi.deleteManagedServer(rec.id)
    message.success(`已删除服务器「${rec.name}」`)
    await loadAll()
  } catch (e: any) {
    message.error(extractErr(e, '删除服务器失败'))
  }
}

async function openServerUsers(rec: any) {
  usersDrawerTitle.value = `已开通成员 · ${rec.name} (${rec.host})`
  usersDrawerOpen.value = true
  serverUsersLoading.value = true
  try {
    const rows: any = await aiPlatformApi.listServerProvisionedUsers(rec.id)
    serverUsers.value = Array.isArray(rows) ? rows : []
  } catch (e: any) {
    message.error(extractErr(e, '加载已开通成员失败'))
  } finally {
    serverUsersLoading.value = false
  }
}

function onProvisionUserSelect(uid: string) {
  const u = tenantUsers.value.find((item) => item.id === uid)
  if (u && !provForm.value.linux_username) {
    const clean = u.username.toLowerCase().replace(/[^a-z0-9_-]/g, '_')
    provForm.value.linux_username = `ai_${clean}`.slice(0, 30)
  }
}

async function provisionUser() {
  if (!provForm.value.target_user_id || !provForm.value.server_id || !provForm.value.linux_username.trim()) {
    message.warning('请选择平台用户、目标服务器并填写 Linux 用户名')
    return
  }
  provSubmitting.value = true
  try {
    const res: any = await aiPlatformApi.provisionUserHost(provForm.value.target_user_id, {
      server_id: provForm.value.server_id,
      linux_username: provForm.value.linux_username.trim(),
      permission_mode_max: provForm.value.permission_mode_max,
      enable_claude: true,
      enable_terminal: true,
    })
    Modal.success({
      title: '个人 Linux 隔离环境开通结果',
      content: res.initial_linux_password
        ? `账号: ${res.linux_username}\n目录: ${res.home_dir}\n初始密码(仅展示一次): ${res.initial_linux_password}`
        : `账号映射已保存 (${res.linux_username})，待执行机在线后同步建号。`,
    })
    await loadAll()
  } catch (e: any) {
    message.error(extractErr(e, '开通个人隔离环境失败'))
  } finally {
    provSubmitting.value = false
  }
}

function openPolicyModal(existing?: any, isGlobal = false) {
  if (existing) {
    const rules = Object.entries(existing.bash_prefix_policies || {}).map(([prefix, action]) => ({
      prefix,
      action: (['allow', 'ask', 'deny'].includes(String(action)) ? String(action) : 'deny') as 'allow' | 'ask' | 'deny',
    }))
    policyForm.value = {
      is_global: isGlobal,
      target_user_id: isGlobal ? undefined : existing.user_id,
      permission_mode_max: existing.permission_mode_max || 'auto',
      allowed_server_ids: Array.isArray(existing.allowed_server_ids) ? [...existing.allowed_server_ids] : [],
      builtin_tool_policies: { ...(existing.builtin_tool_policies || {}) },
      bash_rules: rules.length ? rules : [{ prefix: 'rm -rf', action: 'deny' }],
      platform_mcp_policies: { ...(existing.platform_mcp_policies || {}) },
    }
  } else {
    policyForm.value = {
      is_global: isGlobal,
      target_user_id: undefined,
      permission_mode_max: 'auto',
      allowed_server_ids: [],
      builtin_tool_policies: {},
      bash_rules: [
        { prefix: 'rm -rf', action: 'deny' },
        { prefix: 'git push --force', action: 'deny' },
        { prefix: 'pytest', action: 'allow' },
      ],
      platform_mcp_policies: {},
    }
  }
  policyModalOpen.value = true
}

function addBashRule() {
  policyForm.value.bash_rules.push({ prefix: '', action: 'deny' })
}

function removeBashRule(idx: number) {
  policyForm.value.bash_rules.splice(idx, 1)
}

async function submitUserPolicy() {
  if (!policyForm.value.is_global && !policyForm.value.target_user_id) {
    message.warning('请选择目标平台成员')
    return
  }
  const bashPolicies: Record<string, string> = {}
  for (const r of policyForm.value.bash_rules) {
    const p = r.prefix.trim()
    if (p) bashPolicies[p] = r.action
  }
  const cleanBuiltin: Record<string, string> = {}
  for (const [k, v] of Object.entries(policyForm.value.builtin_tool_policies)) {
    if (v && v !== 'default') cleanBuiltin[k] = v
  }
  const cleanMcp: Record<string, string> = {}
  for (const [k, v] of Object.entries(policyForm.value.platform_mcp_policies)) {
    if (v && v !== 'default') cleanMcp[k] = v
  }
  policySubmitting.value = true
  const payload = {
    permission_mode_max: policyForm.value.permission_mode_max,
    allowed_server_ids: policyForm.value.allowed_server_ids,
    builtin_tool_policies: cleanBuiltin,
    bash_prefix_policies: bashPolicies,
    platform_mcp_policies: cleanMcp,
  }
  try {
    if (policyForm.value.is_global) {
      await aiPlatformApi.upsertGlobalPolicy(payload)
      message.success('全局默认安全策略已保存并同步至所有在线宿主机')
    } else {
      await aiPlatformApi.upsertUserPolicy(policyForm.value.target_user_id!, payload)
      message.success('四级个人安全执行策略已生效并写入安全审计日志')
    }
    policyModalOpen.value = false
    await loadAll()
  } catch (e: any) {
    message.error(extractErr(e, '保存执行策略失败'))
  } finally {
    policySubmitting.value = false
  }
}

onMounted(loadAll)
</script>

<template>
  <div class="host-admin-page">
    <div class="page-header">
      <div>
        <div class="page-title">执行服务器管理与个人安全策略</div>
        <div class="page-sub">
          区分「全局共享服务器」（全员可用、自动创建 0700 个人隔离目录）与「个人专属服务器」（仅归属人可见）；通过轻量 Host Agent 反向 WebSocket 接入，无需开放 SSH 密码。
        </div>
      </div>
      <a-space wrap>
        <a-button @click="openGeneralGuide()">
          <template #icon><CloudDownloadOutlined /></template>
          下载 Agent 安装包 & 接入说明
        </a-button>
        <a-button @click="router.push('/ai/audit-reports')">
          <template #icon><AuditOutlined /></template>
          前往 AI 审计与报表
        </a-button>
        <a-button :loading="loading" @click="loadAll">
          <template #icon><ReloadOutlined /></template>
          刷新
        </a-button>
      </a-space>
    </div>

    <a-space direction="vertical" style="width: 100%" :size="16">
      <!-- 1. 受管执行服务器列表 -->
      <a-card size="small" class="dark-card">
        <template #title>
          <span>1. 受管执行服务器（Python Host Agent 反向长连接）</span>
          <a-tag style="margin-left: 8px" color="blue">共 {{ servers.length }} 台</a-tag>
        </template>
        <template #extra>
          <a-button type="primary" size="small" @click="openCreateServer">
            <template #icon><PlusOutlined /></template>
            注册新执行服务器
          </a-button>
        </template>

        <a-table :data-source="servers" :loading="loading" :pagination="false" size="small" row-key="id">
          <a-table-column title="服务器名称" key="name" width="210">
            <template #default="{ record }">
              <div style="font-weight: 500; color: #f0f6fc">{{ record.name }}</div>
              <div style="font-size: 12px; color: #8b949e">{{ record.host }}</div>
            </template>
          </a-table-column>
          <a-table-column title="归属范围" key="scope" width="210">
            <template #default="{ record }">
              <a-space v-if="record.scope === 'personal'" direction="vertical" :size="2">
                <a-tag color="purple">个人专属 · {{ record.owner_name || '未指定' }}</a-tag>
                <span v-if="record.shared_users?.length" style="font-size: 11.5px; color: #79c0ff">
                  已授权：{{ record.shared_users.map((u: any) => u.full_name || u.username).join('、') }}
                </span>
              </a-space>
              <a-tag v-else color="blue">全局共享（全员可用）</a-tag>
            </template>
          </a-table-column>
          <a-table-column title="在线与负载" key="status" width="200">
            <template #default="{ record }">
              <a-space size="small">
                <a-tag :color="record.live_connected ? 'green' : 'default'">
                  {{ record.live_connected ? '在线' : '离线' }}
                </a-tag>
                <span v-if="record.live_connected && record.metrics_snapshot" class="metric-text">
                  负载 {{ record.metrics_snapshot.load1 ?? '-' }} · 终端 {{ record.metrics_snapshot.active_ptys ?? 0 }} · Claude {{ record.metrics_snapshot.active_claude_procs ?? 0 }}
                </span>
              </a-space>
            </template>
          </a-table-column>
          <a-table-column title="环境版本" key="ver" width="170">
            <template #default="{ record }">
              <div style="font-size: 12px">CLI: {{ record.claude_cli_version || '-' }}</div>
              <div style="font-size: 11px; color: #8b949e">Agent: {{ record.agent_version || '-' }}</div>
            </template>
          </a-table-column>
          <a-table-column title="已开通成员" key="users" width="105">
            <template #default="{ record }">
              <a-button type="link" size="small" style="padding: 0" @click="openServerUsers(record)">
                <TeamOutlined /> {{ record.provisioned_users_count ?? 0 }} 人
              </a-button>
            </template>
          </a-table-column>
          <a-table-column title="操作" key="actions" width="290">
            <template #default="{ record }">
              <a-space size="small" wrap>
                <a-button size="small" @click="openEditServer(record)">
                  <EditOutlined /> 编辑
                </a-button>
                <a-button size="small" @click="openGeneralGuide(record)">
                  <CodeOutlined /> 接入指引
                </a-button>
                <a-popconfirm
                  title="重置后原 Agent Token 立即失效，需在目标机更新配置，确认重置？"
                  @confirm="handleResetToken(record)"
                >
                  <a-button size="small"><KeyOutlined /> 重置令牌</a-button>
                </a-popconfirm>
                <a-popconfirm
                  :title="`确定删除服务器「${record.name}」？关联隔离记录将被移除。`"
                  @confirm="handleDeleteServer(record)"
                >
                  <a-button danger size="small"><DeleteOutlined /></a-button>
                </a-popconfirm>
              </a-space>
            </template>
          </a-table-column>
        </a-table>
      </a-card>

      <!-- 2. 一键开通个人 Linux 隔离环境 -->
      <a-card title="2. 手动预开通成员个人 Linux 隔离环境（全局服务器默认首次访问也会自动开通）" size="small" class="dark-card">
        <a-space wrap>
          <a-select
            v-model:value="provForm.target_user_id"
            show-search
            :filter-option="userOptionFilter"
            :options="userOptions"
            placeholder="搜索并选择平台成员"
            style="width: 240px"
            @change="onProvisionUserSelect"
          />
          <a-select v-model:value="provForm.server_id" placeholder="选择目标服务器" style="width: 220px">
            <a-select-option v-for="s in servers" :key="s.id" :value="s.id">
              [{{ s.scope === 'personal' ? '个人' : '全局' }}] {{ s.name }}
            </a-select-option>
          </a-select>
          <a-input v-model:value="provForm.linux_username" placeholder="Linux 隔离账号 (如 ai_zhangsan)" style="width: 210px" />
          <a-select v-model:value="provForm.permission_mode_max" style="width: 170px">
            <a-select-option value="manual">权限上限：逐项审批</a-select-option>
            <a-select-option value="accept_edits">权限上限：放行编辑</a-select-option>
            <a-select-option value="auto">权限上限：自动模式</a-select-option>
          </a-select>
          <a-button type="primary" :loading="provSubmitting" @click="provisionUser">
            <template #icon><UserAddOutlined /></template>
            一键开通
          </a-button>
        </a-space>
      </a-card>

      <!-- 3. 四级安全执行策略（全局默认 + 成员覆盖） -->
      <a-card size="small" class="dark-card">
        <template #title>
          <span><SafetyCertificateOutlined /> 3. 安全执行策略（全局默认兜底 + 成员覆盖，运行态实时生效）</span>
        </template>
        <template #extra>
          <a-space>
            <a-button size="small" @click="openPolicyModal(globalPolicy, true)">
              <template #icon><SafetyCertificateOutlined /></template>
              配置全局默认策略
            </a-button>
            <a-button type="primary" size="small" @click="openPolicyModal(undefined, false)">
              <template #icon><PlusOutlined /></template>
              配置成员覆盖策略
            </a-button>
          </a-space>
        </template>

        <a-alert
          type="info"
          show-icon
          style="margin-bottom: 10px"
          :message="`全局默认策略：${globalPolicy ? '已配置（全员默认生效，成员未单独覆盖时兜底）' : '未配置（默认按会话模式执行）'}`"
        >
          <template #description>
            <div v-if="globalPolicy" style="display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-top: 4px">
              <a-tag color="blue">上限: {{ globalPolicy.permission_mode_max || 'auto' }}</a-tag>
              <a-tag v-for="(act, tool) in globalPolicy.builtin_tool_policies || {}" :key="'gb-' + tool" :color="act === 'deny' ? 'red' : act === 'allow' ? 'green' : 'orange'">
                {{ tool }}:{{ act }}
              </a-tag>
              <a-tag v-for="(act, pref) in globalPolicy.bash_prefix_policies || {}" :key="'gp-' + pref" :color="act === 'deny' ? 'red' : act === 'allow' ? 'green' : 'orange'">
                bash:{{ pref }}={{ act }}
              </a-tag>
              <a-tag v-for="(act, mcp) in globalPolicy.platform_mcp_policies || {}" :key="'gm-' + mcp" :color="act === 'deny' ? 'red' : act === 'allow' ? 'green' : 'orange'">
                mcp:{{ mcp }}={{ act }}
              </a-tag>
            </div>
            <span v-else>点击右上角「配置全局默认策略」，即可一次为全员统一放行/禁止 MCP 与内置工具（无需逐个成员重复配置）。</span>
          </template>
        </a-alert>

        <a-alert
          type="error"
          show-icon
          style="margin-bottom: 12px"
          message="生效优先级：系统硬禁止（不可覆盖） > 成员个人策略 > 全局默认策略 > 会话级策略 > 权限模式"
          :description="`系统硬禁止 Bash 命令（任何模式含本会话放行均自动拦截并记审计日志）：${systemHardDeny.join('  |  ')}`"
        />

        <a-table :data-source="userPolicies" :loading="loading" :pagination="false" size="small" row-key="id">
          <a-table-column title="成员" key="user" width="180">
            <template #default="{ record }">
              <strong>{{ record.full_name || record.username }}</strong>
              <span style="color: #8b949e; font-size: 12px"> ({{ record.username }})</span>
            </template>
          </a-table-column>
          <a-table-column title="权限模式上限" data-index="permission_mode_max" width="130">
            <template #default="{ text }">
              <a-tag :color="text === 'manual' ? 'orange' : text === 'accept_edits' ? 'blue' : 'green'">
                {{ text === 'manual' ? '逐项审批' : text === 'accept_edits' ? '放行编辑' : '自动模式' }}
              </a-tag>
            </template>
          </a-table-column>
          <a-table-column title="允许访问服务器" key="servers" width="200">
            <template #default="{ record }">
              <template v-if="record.allowed_server_ids?.length">
                <a-tag v-for="sid in record.allowed_server_ids" :key="sid" color="cyan">
                  {{ serverNameMap[sid] || String(sid).slice(0, 8) }}
                </a-tag>
              </template>
              <span v-else style="color: #8b949e">不额外限制（按全局/个人归属）</span>
            </template>
          </a-table-column>
          <a-table-column title="内置工具 / Bash / MCP 细粒度策略" key="rules">
            <template #default="{ record }">
              <a-space wrap size="small">
                <a-tag
                  v-for="(act, tool) in record.builtin_tool_policies || {}"
                  :key="`bt-${tool}`"
                  :color="act === 'deny' ? 'red' : act === 'allow' ? 'green' : 'gold'"
                >
                  工具 {{ tool }}: {{ act }}
                </a-tag>
                <a-tag
                  v-for="(act, pref) in record.bash_prefix_policies || {}"
                  :key="`bp-${pref}`"
                  :color="act === 'deny' ? 'red' : act === 'allow' ? 'green' : 'gold'"
                >
                  Bash「{{ pref }}」: {{ act }}
                </a-tag>
                <a-tag
                  v-for="(act, mcp) in record.platform_mcp_policies || {}"
                  :key="`mp-${mcp}`"
                  :color="act === 'deny' ? 'red' : act === 'allow' ? 'green' : 'gold'"
                >
                  MCP {{ mcp }}: {{ act }}
                </a-tag>
                <span
                  v-if="
                    !Object.keys(record.builtin_tool_policies || {}).length &&
                    !Object.keys(record.bash_prefix_policies || {}).length &&
                    !Object.keys(record.platform_mcp_policies || {}).length
                  "
                  style="color: #8b949e"
                >
                  跟随默认
                </span>
              </a-space>
            </template>
          </a-table-column>
          <a-table-column title="操作" width="90">
            <template #default="{ record }">
              <a-button size="small" type="link" @click="openPolicyModal(record)">编辑</a-button>
            </template>
          </a-table-column>
        </a-table>
      </a-card>
    </a-space>

    <!-- 注册 / 编辑服务器弹窗 -->
    <a-modal
      v-model:open="srvModalOpen"
      :title="editingServerId ? '编辑受管执行服务器' : '注册新执行服务器'"
      :confirm-loading="srvSubmitting"
      width="620px"
      ok-text="保存"
      cancel-text="取消"
      @ok="submitServer"
    >
      <a-form layout="vertical">
        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="服务器显示名称" required>
              <a-input v-model:value="srvForm.name" placeholder="例如：公共测试宿主机-241 或 张三开发机" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="主机 IP / 主机名（仅标识展示）" required>
              <a-input v-model:value="srvForm.host" placeholder="例如：172.16.20.241" />
            </a-form-item>
          </a-col>
        </a-row>

        <a-form-item label="服务器归属范围" required>
          <a-radio-group v-model:value="srvForm.scope" style="display: flex; flex-direction: column; gap: 6px">
            <a-radio value="global">全局共享服务器（全员可用，自动为每人建 0700 独立隔离目录）</a-radio>
            <a-radio value="personal">个人专属服务器（在下方指定归属人，仅该成员本人可见可用，自动豁免共享限流）</a-radio>
          </a-radio-group>
        </a-form-item>

        <template v-if="srvForm.scope === 'personal'">
          <a-form-item
            label="指定个人专属归属成员（拥有维护与授权权限）"
            required
          >
            <a-select
              v-model:value="srvForm.owner_id"
              show-search
              :filter-option="userOptionFilter"
              :options="userOptions"
              placeholder="点击下拉搜索并选择归属成员（支持按姓名或账号搜索）"
            />
          </a-form-item>

          <a-form-item label="授权其他成员协同访问（可选，多选）">
            <a-select
              v-model:value="srvForm.shared_user_ids"
              mode="multiple"
              allow-clear
              show-search
              :filter-option="userOptionFilter"
              :options="userOptions"
              placeholder="留空仅归属人可见；添加成员后对方登录选用本机将自动开通独立 0700 隔离目录"
            />
            <div style="font-size: 12px; color: #8b949e; margin-top: 4px">
              提示：成员本人也可以在「AI 工作台 → 我的服务器」中自主维护自己的个人服务器与授权成员列表；被授权成员首次访问时会自动创建独立个人目录，无需手动开通。
            </div>
          </a-form-item>
        </template>

        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="个人隔离主目录根路径">
              <a-input v-model:value="srvForm.home_base_dir" placeholder="/archive/home" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="团队共享配置目录">
              <a-input v-model:value="srvForm.team_config_dir" placeholder="/opt/claude-code-config" />
            </a-form-item>
          </a-col>
        </a-row>

        <a-row :gutter="12">
          <a-col :span="8">
            <a-form-item label="单用户并发会话上限">
              <a-input-number v-model:value="srvForm.max_sessions_per_user" :min="1" :max="100" style="width: 100%" />
            </a-form-item>
          </a-col>
          <a-col :span="8">
            <a-form-item label="豁免 cgroup 限流">
              <a-switch v-model:checked="srvForm.is_personal_exempt" />
            </a-form-item>
          </a-col>
          <a-col v-if="editingServerId" :span="8">
            <a-form-item label="启用该服务器">
              <a-switch v-model:checked="srvForm.enabled" />
            </a-form-item>
          </a-col>
        </a-row>

        <a-form-item label="备注说明">
          <a-input v-model:value="srvForm.description" placeholder="可选：记录机房位置、硬件规格或用途" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- Host Agent 一键安装指引 & 脚本下载弹窗（紧凑 Tab 式，一屏展示） -->
    <a-modal
      v-model:open="guideModalOpen"
      :title="`Host Agent 接入指引 · ${guideState.serverName}`"
      width="760px"
      centered
      :body-style="{ maxHeight: '72vh', overflowY: 'auto', paddingTop: '12px' }"
      :footer="null"
    >
      <a-space direction="vertical" style="width: 100%" :size="12">
        <a-alert
          v-if="guideState.agentToken"
          type="success"
          show-icon
          message="Agent 令牌（tpagent_）仅展示这一次，请立即复制命令到目标 Linux 机器执行。"
        >
          <template #action>
            <a-button size="small" type="primary" ghost @click="copyText(guideState.agentToken, 'Agent 令牌已复制')">
              <CopyOutlined /> 复制令牌
            </a-button>
          </template>
        </a-alert>
        <a-alert
          v-else
          type="info"
          show-icon
          message="目标 Linux 机通过轻量 Host Agent 反向连接平台 WebSocket，无需开放 SSH 端口；如需新令牌请点列表中的「重置令牌」。"
        />

        <!-- 紧凑顶栏：动态平台地址 + 双文件下载 -->
        <div class="guide-topbar">
          <div style="flex: 1; min-width: 240px">
            <div class="topbar-label">平台访问地址（自动读取当前地址，可修改）</div>
            <a-input
              v-model:value="guidePlatformUrl"
              size="small"
              placeholder="http://172.16.20.241:9096"
            />
          </div>
          <a-space size="small" style="align-self: flex-end">
            <a :href="guideScriptDownloadUrl" download="install_novadev_host_agent.sh">
              <a-button type="primary" size="small"><CloudDownloadOutlined /> 安装脚本 (.sh)</a-button>
            </a>
            <a :href="guidePackageUrl" download="novadev-host-agent.tar.gz">
              <a-button size="small"><CloudDownloadOutlined /> 离线包 (.tar.gz)</a-button>
            </a>
          </a-space>
        </div>

        <!-- 4 Tab 切换安装方式，告别超长竖排 -->
        <a-tabs v-model:activeKey="guideTab" size="small" type="card" class="guide-tabs">
          <a-tab-pane key="online" tab="方式一：在线一键安装（推荐）">
            <div class="guide-section">
              <div class="guide-step-row">
                <span class="guide-desc">自动拉取 Agent 程序包 + 安装 tmux / Claude CLI + 启动 systemd 常驻服务：</span>
                <a-button size="small" type="primary" ghost @click="copyText(guideInstallCommand, '一键安装命令已复制')">
                  <CopyOutlined /> 复制命令
                </a-button>
              </div>
              <div class="cmd-box"><pre>{{ guideInstallCommand }}</pre></div>
              <div class="guide-tip">
                执行完毕等待 3~5 秒，回到服务器列表点击「刷新」，状态变绿 <strong>在线</strong> 即可使用。
              </div>
            </div>
          </a-tab-pane>

          <a-tab-pane key="script" tab="方式二：下载脚本执行">
            <div class="guide-section">
              <div class="guide-step-row">
                <span class="guide-desc">适合先传脚本到目标机再执行（脚本运行时自动从平台下载 Agent 包）：</span>
                <a-button size="small" type="primary" ghost @click="copyText(guideManualScriptCmd, '执行命令已复制')">
                  <CopyOutlined /> 复制命令
                </a-button>
              </div>
              <ol class="guide-steps" style="margin-top: 8px">
                <li>点击上方 <strong>「安装脚本 (.sh)」</strong> 下载 <code>install_novadev_host_agent.sh</code> 并上传到目标 Linux 机器。</li>
                <li>确认目标机已安装 <code>python3 / git / Node.js 20+</code> 且可访问 <code>{{ guideNormalizedBase }}</code>。</li>
                <li>在脚本所在目录执行下方命令：</li>
              </ol>
              <div class="cmd-box"><pre>{{ guideManualScriptCmd }}</pre></div>
            </div>
          </a-tab-pane>

          <a-tab-pane key="offline" tab="方式三：离线包安装 (.tar.gz)">
            <div class="guide-section">
              <div class="guide-step-row">
                <span class="guide-desc">适合隔离内网或目标机不方便直接 curl 下载的场景：</span>
                <a-button size="small" type="primary" ghost @click="copyText(guideOfflineCmd, '离线安装命令已复制')">
                  <CopyOutlined /> 复制命令
                </a-button>
              </div>
              <ol class="guide-steps" style="margin-top: 8px">
                <li><strong>文件用途</strong>：<code>.tar.gz</code> 为 Host Agent 完整源码与 systemd 配置打包，<code>.sh</code> 为自动安装入口脚本。</li>
                <li>点击上方同时下载 <strong>「安装脚本 (.sh)」</strong> 与 <strong>「离线包 (.tar.gz)」</strong>，上传到目标机<strong>同一目录</strong>。</li>
                <li>执行下方命令（脚本将自动跳过网络拉取，直接解压本地离线包安装并启动）：</li>
              </ol>
              <div class="cmd-box"><pre>{{ guideOfflineCmd }}</pre></div>
            </div>
          </a-tab-pane>

          <a-tab-pane key="ops" tab="常用运维排障">
            <div class="guide-section">
              <div class="guide-step-row">
                <span class="guide-desc">WebSocket 接入地址：<code>{{ guideWsUrl }}</code></span>
                <a-button size="small" @click="copyText(guideOpsCmds, '排障命令已复制')">
                  <CopyOutlined /> 复制命令
                </a-button>
              </div>
              <pre class="mini-cmd" style="margin-top: 8px">{{ guideOpsCmds }}</pre>
            </div>
          </a-tab-pane>
        </a-tabs>
      </a-space>
    </a-modal>

    <!-- 四级安全执行策略配置弹窗（支持全局默认 & 成员覆盖） -->
    <a-modal
      v-model:open="policyModalOpen"
      :title="policyForm.is_global ? '配置全局默认安全策略（全员兜底，运行态实时生效）' : '配置成员覆盖安全策略（运行态实时生效）'"
      :confirm-loading="policySubmitting"
      width="760px"
      ok-text="保存策略"
      cancel-text="取消"
      @ok="submitUserPolicy"
    >
      <a-alert
        v-if="policyForm.is_global"
        type="info"
        show-icon
        style="margin-bottom: 12px"
        message="此策略将作为全员默认兜底规则，保存后自动同步至所有在线宿主机；若某个成员单独配置了个人策略，则优先以成员策略为准。"
      />
      <a-form layout="vertical">
        <a-row :gutter="12">
          <a-col v-if="!policyForm.is_global" :span="12">
            <a-form-item label="目标平台成员" required>
              <a-select
                v-model:value="policyForm.target_user_id"
                show-search
                :filter-option="userOptionFilter"
                :options="userOptions"
                placeholder="搜索并选择成员"
              />
            </a-form-item>
          </a-col>
          <a-col :span="policyForm.is_global ? 24 : 12">
            <a-form-item label="最高允许权限模式">
              <a-select v-model:value="policyForm.permission_mode_max">
                <a-select-option value="manual">逐项审批 (manual)</a-select-option>
                <a-select-option value="accept_edits">自动放行文件编辑 (accept_edits)</a-select-option>
                <a-select-option value="auto">允许全自动模式 (auto)</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
        </a-row>

        <a-form-item label="允许访问的执行服务器白名单（留空代表不额外限制）">
          <a-select
            v-model:value="policyForm.allowed_server_ids"
            mode="multiple"
            allow-clear
            placeholder="留空=允许访问所有有权限的服务器；勾选后仅能访问选中服务器"
          >
            <a-select-option v-for="s in servers" :key="s.id" :value="s.id">
              [{{ s.scope === 'personal' ? '个人' : '全局' }}] {{ s.name }} ({{ s.host }})
            </a-select-option>
          </a-select>
        </a-form-item>

        <a-form-item label="内置工具三态策略（留空跟随会话默认）">
          <a-row :gutter="[12, 8]">
            <a-col v-for="t in BUILTIN_TOOLS" :key="t" :span="8">
              <div class="tool-pol-item">
                <span class="mono">{{ t }}</span>
                <a-select
                  :value="policyForm.builtin_tool_policies[t] || 'default'"
                  size="small"
                  style="width: 110px"
                  @change="(v: any) => (policyForm.builtin_tool_policies[t] = v)"
                >
                  <a-select-option value="default">跟随默认</a-select-option>
                  <a-select-option value="allow">免审放行</a-select-option>
                  <a-select-option value="ask">每次审批</a-select-option>
                  <a-select-option value="deny">直接禁止</a-select-option>
                </a-select>
              </div>
            </a-col>
          </a-row>
        </a-form-item>

        <a-form-item label="Bash 命令前缀三态规则（如 pytest 免审、ssh 必审、rm -rf 禁止）">
          <div v-for="(r, idx) in policyForm.bash_rules" :key="idx" style="display: flex; gap: 8px; margin-bottom: 6px">
            <a-input v-model:value="r.prefix" placeholder="命令前缀，如 pytest / ssh / docker rm" style="flex: 1" />
            <a-select v-model:value="r.action" style="width: 130px">
              <a-select-option value="allow">免审放行</a-select-option>
              <a-select-option value="ask">每次审批</a-select-option>
              <a-select-option value="deny">直接禁止</a-select-option>
            </a-select>
            <a-button danger @click="removeBashRule(idx)">移除</a-button>
          </div>
          <a-button size="small" dashed @click="addBashRule"><PlusOutlined /> 添加一条 Bash 前缀规则</a-button>
        </a-form-item>

        <a-form-item v-if="toolCatalog.length" label="平台 MCP 业务工具禁用/放行（可选）">
          <div style="max-height: 150px; overflow-y: auto; border: 1px solid #30363d; border-radius: 6px; padding: 8px">
            <a-row :gutter="[12, 6]">
              <a-col v-for="t in toolCatalog" :key="t.name" :span="12">
                <div class="tool-pol-item">
                  <span style="font-size: 12px" :title="t.description">{{ t.name }}</span>
                  <a-select
                    :value="policyForm.platform_mcp_policies[t.name] || 'default'"
                    size="small"
                    style="width: 100px"
                    @change="(v: any) => (policyForm.platform_mcp_policies[t.name] = v)"
                  >
                    <a-select-option value="default">默认</a-select-option>
                    <a-select-option value="allow">放行</a-select-option>
                    <a-select-option value="ask">审批</a-select-option>
                    <a-select-option value="deny">禁止</a-select-option>
                  </a-select>
                </div>
              </a-col>
            </a-row>
          </div>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 已开通成员抽屉 -->
    <a-drawer v-model:open="usersDrawerOpen" :title="usersDrawerTitle" width="640">
      <a-table :data-source="serverUsers" :loading="serverUsersLoading" size="small" row-key="id" :pagination="{ pageSize: 15 }">
        <a-table-column title="平台成员" key="user">
          <template #default="{ record }">
            <strong>{{ record.full_name }}</strong> <span style="color: #8b949e">({{ record.username }})</span>
          </template>
        </a-table-column>
        <a-table-column title="Linux 隔离账号" data-index="linux_username" />
        <a-table-column title="隔离主目录" data-index="home_dir">
          <template #default="{ text }"><span class="mono">{{ text }}</span></template>
        </a-table-column>
        <a-table-column title="状态" data-index="status" width="80">
          <template #default="{ text }">
            <a-tag :color="text === 'active' ? 'green' : 'default'">{{ text }}</a-tag>
          </template>
        </a-table-column>
      </a-table>
    </a-drawer>
  </div>
</template>

<style scoped>
.host-admin-page {
  height: calc(100vh - 104px);
  overflow-y: auto;
  padding: 16px 20px 32px;
  background: #0d1117;
  color: #e6edf3;
}
.page-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  margin-bottom: 16px;
  flex-wrap: wrap;
}
.page-title {
  font-size: 18px;
  font-weight: 600;
  color: #f0f6fc;
}
.page-sub {
  margin-top: 4px;
  font-size: 13px;
  color: #8b949e;
  max-width: 780px;
}
.dark-card {
  background: #161b22;
  border-color: #30363d;
}
.metric-text {
  font-size: 12px;
  color: #8b949e;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  color: #79c0ff;
}
.guide-topbar {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  background: #141820;
  border: 1px solid #30363d;
  border-radius: 8px;
  padding: 10px 12px;
}
.topbar-label {
  font-size: 12px;
  color: #8b949e;
  margin-bottom: 4px;
}
.guide-desc {
  font-size: 12.5px;
  color: #c9d1d9;
}
.guide-tip {
  margin-top: 8px;
  font-size: 12px;
  color: #8b949e;
}
.guide-section {
  background: #141820;
  border: 1px solid #30363d;
  border-radius: 8px;
  padding: 12px 14px;
}
.guide-step-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.guide-step-title {
  font-weight: 600;
  font-size: 13.5px;
  margin-bottom: 8px;
  color: #f0f6fc;
}
.cmd-box {
  background: #0d1117;
  border: 1px solid #30363d;
  border-radius: 6px;
  padding: 10px 12px;
  margin-top: 8px;
}
.cmd-box pre {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-all;
  font-size: 12px;
  line-height: 1.6;
  color: #7ee787;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.guide-steps {
  margin: 0;
  padding-left: 18px;
  font-size: 13px;
  line-height: 1.8;
  color: #c9d1d9;
}
.mini-cmd {
  margin: 0;
  background: #0d1117;
  border: 1px solid #30363d;
  border-radius: 6px;
  padding: 10px 12px;
  font-size: 12px;
  color: #79c0ff;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.tool-pol-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  background: #141820;
  border: 1px solid #30363d;
  border-radius: 5px;
  padding: 4px 8px;
}
</style>
