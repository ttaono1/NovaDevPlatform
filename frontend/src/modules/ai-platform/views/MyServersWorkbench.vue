<script setup lang="ts">
/**
 * AI 工作台：我的服务器（`/ai/my-servers`）
 * - 维护我的个人专属服务器（新增 / 编辑 / 重置令牌 / 接入指引与安装包下载 / 启停 / 删除）
 * - 查看当前可用的平台全局共享服务器
 * - 添加并上线后的个人服务器可在「终端」左上角与「Claude 会话台」新建会话时直接选用
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import {
  CloudDownloadOutlined,
  CloudServerOutlined,
  CodeOutlined,
  CopyOutlined,
  DeleteOutlined,
  DesktopOutlined,
  EditOutlined,
  KeyOutlined,
  PlusOutlined,
  ReloadOutlined,
} from '@ant-design/icons-vue'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'

const router = useRouter()

const loading = ref(false)
const allServers = ref<any[]>([])
const shareableUsers = ref<Array<{ id: string; username: string; full_name: string }>>([])

const personalServers = computed(() => allServers.value.filter((s) => s.access_role === 'owner'))
const sharedWithMeServers = computed(() => allServers.value.filter((s) => s.access_role === 'shared'))
const globalServers = computed(() => allServers.value.filter((s) => s.access_role === 'global' || (!s.access_role && s.scope !== 'personal')))

const userOptionFilter = (input: string, option: any) =>
  String(option?.label || '').toLowerCase().includes(input.toLowerCase())

const shareUserOptions = computed(() =>
  shareableUsers.value.map((u) => ({
    value: u.id,
    label: `${u.full_name || u.username} (${u.username})`,
  })),
)

// 新增 / 编辑个人服务器弹窗
const srvModalOpen = ref(false)
const editingServerId = ref<string | null>(null)
const srvSubmitting = ref(false)
const srvForm = ref({
  name: '',
  host: '',
  home_base_dir: '/archive/home',
  description: '',
  shared_user_ids: [] as string[],
  enabled: true,
})

// 接入指引 & 脚本/离线包下载弹窗
const guideModalOpen = ref(false)
const guideTab = ref<'online' | 'script' | 'offline' | 'ops'>('online')
const guidePlatformUrl = ref(window.location.origin)
const guideState = ref({
  serverName: '',
  agentToken: '',
  homeBaseDir: '/archive/home',
})

const guideBase = computed(() => (guidePlatformUrl.value || window.location.origin).trim().replace(/\/+$/, ''))
const guideWsUrl = computed(() => `${guideBase.value.replace(/^https:\/\//, 'wss://').replace(/^http:\/\//, 'ws://')}/api/v1/ai-platform/host/connect`)
const guideRawScriptUrl = computed(() => `${guideBase.value}${aiPlatformApi.getHostInstallScriptDownloadUrl()}`)
const guideScriptDownloadUrl = computed(
  () => `${guideRawScriptUrl.value}?platform_url=${encodeURIComponent(guideBase.value)}`,
)
const guidePackageUrl = computed(() => `${guideBase.value}${aiPlatformApi.getHostPackageDownloadUrl()}`)
const guideInstallCmd = computed(() => {
  const tok = guideState.value.agentToken || '<请点击「重置令牌」或新建服务器获取 tpagent_ 令牌>'
  return `curl -fsSL "${guideRawScriptUrl.value}" | sudo PLATFORM_URL="${guideBase.value}" MASTER_WS_URL="${guideWsUrl.value}" AGENT_TOKEN="${tok}" HOME_BASE_DIR="${guideState.value.homeBaseDir}" bash`
})
const guideManualCmd = computed(() => {
  const tok = guideState.value.agentToken || 'tpagent_你的令牌'
  return `sudo PLATFORM_URL="${guideBase.value}" MASTER_WS_URL="${guideWsUrl.value}" AGENT_TOKEN="${tok}" bash install_novadev_host_agent.sh`
})
const guideOfflineCmd = computed(() => {
  const tok = guideState.value.agentToken || 'tpagent_你的令牌'
  return `sudo LOCAL_PACKAGE="./novadev-host-agent.tar.gz" MASTER_WS_URL="${guideWsUrl.value}" AGENT_TOKEN="${tok}" bash install_novadev_host_agent.sh`
})
const guideOpsCmds = `systemctl status novadev-host-agent       # 查看运行状态
journalctl -u novadev-host-agent -f       # 实时查看连接与执行日志
cat /etc/novadev-host-agent/agent.env     # 检查 WS 地址与令牌配置
systemctl restart novadev-host-agent      # 修改配置后重启生效`

function extractErr(e: any, fallback: string): string {
  return e?.response?.data?.detail || e?.response?.data?.message || e?.message || fallback
}

async function copyText(text: string, tip = '已复制到剪贴板') {
  if (!text) return
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
      message.success(tip)
      return
    }
  } catch {
    // 非 HTTPS 降级
  }
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.setAttribute('readonly', 'readonly')
    ta.style.position = 'fixed'
    ta.style.top = '-9999px'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.focus()
    ta.select()
    ta.setSelectionRange(0, text.length)
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    if (ok) message.success(tip)
    else message.warning('请手动选中按 Ctrl+C / Cmd+C 复制')
  } catch {
    message.warning('复制失败，请手动选中复制')
  }
}

async function loadServers() {
  loading.value = true
  try {
    const [res, users]: any = await Promise.all([
      aiPlatformApi.listMyServers(true),
      aiPlatformApi.listShareableHostUsers().catch(() => []),
    ])
    allServers.value = Array.isArray(res) ? res : []
    shareableUsers.value = Array.isArray(users) ? users : []
  } catch (e: any) {
    message.error(extractErr(e, '加载服务器列表失败'))
  } finally {
    loading.value = false
  }
}

function openCreatePersonal() {
  editingServerId.value = null
  srvForm.value = {
    name: '',
    host: '',
    home_base_dir: '/archive/home',
    description: '',
    shared_user_ids: [],
    enabled: true,
  }
  srvModalOpen.value = true
}

function openEditPersonal(rec: any) {
  editingServerId.value = rec.server_id
  srvForm.value = {
    name: rec.server_name || rec.name || '',
    host: rec.host || '',
    home_base_dir: rec.home_base_dir || '/archive/home',
    description: rec.description || '',
    shared_user_ids: Array.isArray(rec.shared_user_ids) ? [...rec.shared_user_ids] : [],
    enabled: rec.enabled !== false,
  }
  srvModalOpen.value = true
}

function openGuide(rec?: any) {
  guidePlatformUrl.value = window.location.origin
  guideState.value = {
    serverName: rec?.server_name || rec?.name || '个人专属服务器',
    agentToken: '',
    homeBaseDir: rec?.home_base_dir || '/archive/home',
  }
  guideModalOpen.value = true
}

async function submitPersonalServer() {
  if (!srvForm.value.name.trim() || !srvForm.value.host.trim()) {
    message.warning('请填写服务器名称和主机 IP/名称')
    return
  }
  srvSubmitting.value = true
  try {
    if (editingServerId.value) {
      await aiPlatformApi.updateMyPersonalServer(editingServerId.value, {
        name: srvForm.value.name.trim(),
        host: srvForm.value.host.trim(),
        home_base_dir: srvForm.value.home_base_dir.trim() || '/archive/home',
        description: srvForm.value.description,
        shared_user_ids: srvForm.value.shared_user_ids,
        enabled: srvForm.value.enabled,
      })
      srvModalOpen.value = false
      message.success('个人服务器信息与授权成员已更新')
      await loadServers()
    } else {
      const res: any = await aiPlatformApi.registerMyPersonalServer({
        name: srvForm.value.name.trim(),
        host: srvForm.value.host.trim(),
        home_base_dir: srvForm.value.home_base_dir.trim() || '/archive/home',
        description: srvForm.value.description,
        shared_user_ids: srvForm.value.shared_user_ids,
      })
      srvModalOpen.value = false
      guidePlatformUrl.value = window.location.origin
      guideState.value = {
        serverName: res.name,
        agentToken: res.agent_token || '',
        homeBaseDir: srvForm.value.home_base_dir.trim() || '/archive/home',
      }
      guideModalOpen.value = true
      message.success('个人专属服务器已添加，请复制下方命令到目标 Linux 机器执行接入')
      await loadServers()
    }
  } catch (e: any) {
    message.error(extractErr(e, '保存个人服务器失败'))
  } finally {
    srvSubmitting.value = false
  }
}

async function handleResetToken(rec: any) {
  try {
    const res: any = await aiPlatformApi.resetManagedServerToken(rec.server_id)
    guidePlatformUrl.value = window.location.origin
    guideState.value = {
      serverName: rec.server_name || rec.name,
      agentToken: res.agent_token || '',
      homeBaseDir: rec.home_base_dir || '/archive/home',
    }
    guideModalOpen.value = true
    message.success('Agent 令牌已重置，请在新弹窗中复制更新命令')
    await loadServers()
  } catch (e: any) {
    message.error(extractErr(e, '重置令牌失败'))
  }
}

async function handleDeletePersonal(rec: any) {
  try {
    await aiPlatformApi.deleteMyPersonalServer(rec.server_id)
    message.success(`已删除个人服务器「${rec.server_name || rec.name}」`)
    await loadServers()
  } catch (e: any) {
    message.error(extractErr(e, '删除个人服务器失败'))
  }
}

function goTerminal(serverId: string) {
  router.push({ path: '/ai/terminal', query: { server_id: serverId } })
}

function goClaude(serverId: string) {
  router.push({ path: '/ai/claude', query: { server_id: serverId } })
}

onMounted(loadServers)
</script>

<template>
  <div class="my-servers-page">
    <div class="page-header">
      <div>
        <div class="page-title"><CloudServerOutlined /> 我的执行服务器</div>
        <div class="page-sub">
          管理您个人专属的 Linux 执行服务器（仅您本人可见可用、不与其他成员共享）。接入上线后，可直接在「终端」左上角与「Claude 会话台」中选择作为工作目录服务器。
        </div>
      </div>
      <a-space wrap>
        <a-button @click="openGuide()">
          <template #icon><CloudDownloadOutlined /></template>
          下载 Agent 安装包 & 说明
        </a-button>
        <a-button :loading="loading" @click="loadServers">
          <template #icon><ReloadOutlined /></template>
          刷新状态
        </a-button>
        <a-button type="primary" @click="openCreatePersonal">
          <template #icon><PlusOutlined /></template>
          添加个人服务器
        </a-button>
      </a-space>
    </div>

    <a-space direction="vertical" style="width: 100%" :size="16">
      <!-- 1. 我的个人专属服务器 -->
      <a-card size="small" class="dark-card">
        <template #title>
          <span>我的个人专属服务器</span>
          <a-tag style="margin-left: 8px" color="purple">{{ personalServers.length }} / 5 台</a-tag>
        </template>
        <template #extra>
          <span style="font-size: 12px; color: #8b949e">仅您本人可见可用 · 自动豁免共享资源限流</span>
        </template>

        <a-table
          v-if="personalServers.length"
          :data-source="personalServers"
          :loading="loading"
          :pagination="false"
          size="small"
          row-key="server_id"
        >
          <a-table-column title="服务器名称" key="name" width="210">
            <template #default="{ record }">
              <div style="font-weight: 500; color: #f0f6fc">{{ record.server_name }}</div>
              <div style="font-size: 12px; color: #8b949e">{{ record.host }}</div>
            </template>
          </a-table-column>
          <a-table-column title="状态与负载" key="status" width="210">
            <template #default="{ record }">
              <a-space size="small">
                <a-tag v-if="!record.enabled" color="default">已停用</a-tag>
                <a-tag v-else :color="record.online ? 'green' : 'orange'">
                  {{ record.online ? '在线' : '待接入/离线' }}
                </a-tag>
                <span v-if="record.online && record.metrics_snapshot" class="muted">
                  负载 {{ record.metrics_snapshot.load1 ?? '-' }} · 终端 {{ record.metrics_snapshot.active_ptys ?? 0 }}
                </span>
              </a-space>
            </template>
          </a-table-column>
          <a-table-column title="工作目录 / CLI 版本" key="dir" width="210">
            <template #default="{ record }">
              <div class="mono">{{ record.home_dir || record.home_base_dir }}</div>
              <div class="muted">CLI: {{ record.claude_cli_version || '-' }}</div>
            </template>
          </a-table-column>
          <a-table-column title="授权协作成员" key="shared" width="175">
            <template #default="{ record }">
              <a-space v-if="record.shared_users?.length" wrap size="small">
                <a-tag v-for="u in record.shared_users" :key="u.id" color="cyan" size="small">
                  {{ u.full_name || u.username }}
                </a-tag>
              </a-space>
              <span v-else class="muted">仅自己</span>
            </template>
          </a-table-column>
          <a-table-column title="快捷使用" key="use" width="165">
            <template #default="{ record }">
              <a-space size="small">
                <a-button size="small" type="primary" ghost :disabled="!record.online || !record.enabled" @click="goTerminal(record.server_id)">
                  <DesktopOutlined /> 终端
                </a-button>
                <a-button size="small" :disabled="!record.online || !record.enabled" @click="goClaude(record.server_id)">
                  <CodeOutlined /> 会话台
                </a-button>
              </a-space>
            </template>
          </a-table-column>
          <a-table-column title="维护操作" key="actions" width="270">
            <template #default="{ record }">
              <a-space size="small" wrap>
                <a-button size="small" @click="openEditPersonal(record)"><EditOutlined /> 编辑/授权</a-button>
                <a-button size="small" @click="openGuide(record)">接入指引</a-button>
                <a-popconfirm title="重置后旧令牌失效，需在目标机重新配置，确定？" @confirm="handleResetToken(record)">
                  <a-button size="small"><KeyOutlined /> 重置令牌</a-button>
                </a-popconfirm>
                <a-popconfirm :title="`确认删除个人服务器「${record.server_name}」？`" @confirm="handleDeletePersonal(record)">
                  <a-button danger size="small"><DeleteOutlined /></a-button>
                </a-popconfirm>
              </a-space>
            </template>
          </a-table-column>
        </a-table>

        <a-empty v-else description="您还没有添加个人专属服务器（点击右上角「添加个人服务器」即可接入自己的 Linux 机器）" />
      </a-card>

      <!-- 1.5 他人授权给我的个人服务器 -->
      <a-card v-if="sharedWithMeServers.length" size="small" class="dark-card">
        <template #title>
          <span>他人授权给我的个人服务器</span>
          <a-tag style="margin-left: 8px" color="cyan">{{ sharedWithMeServers.length }} 台</a-tag>
        </template>
        <template #extra>
          <span style="font-size: 12px; color: #8b949e">登录选中服务器时自动为您创建 0700 独立隔离账号与个人目录，互不干扰</span>
        </template>
        <a-table :data-source="sharedWithMeServers" :loading="loading" :pagination="false" size="small" row-key="server_id">
          <a-table-column title="服务器名称" key="name" width="220">
            <template #default="{ record }">
              <div style="font-weight: 500; color: #f0f6fc">{{ record.server_name }}</div>
              <div style="font-size: 12px; color: #8b949e">{{ record.host }}</div>
            </template>
          </a-table-column>
          <a-table-column title="归属人" data-index="owner_name" width="130">
            <template #default="{ text }"><a-tag color="purple">{{ text || '团队成员' }}</a-tag></template>
          </a-table-column>
          <a-table-column title="在线状态" key="status" width="100">
            <template #default="{ record }">
              <a-tag :color="record.online ? 'green' : 'default'">{{ record.online ? '在线' : '离线' }}</a-tag>
            </template>
          </a-table-column>
          <a-table-column title="我的隔离目录" data-index="home_dir">
            <template #default="{ text }"><span class="mono">{{ text || '首次进入自动开通' }}</span></template>
          </a-table-column>
          <a-table-column title="快捷使用" key="use" width="180">
            <template #default="{ record }">
              <a-space size="small">
                <a-button size="small" type="primary" ghost :disabled="!record.online" @click="goTerminal(record.server_id)">
                  <DesktopOutlined /> 打开终端
                </a-button>
                <a-button size="small" :disabled="!record.online" @click="goClaude(record.server_id)">
                  <CodeOutlined /> 会话台
                </a-button>
              </a-space>
            </template>
          </a-table-column>
        </a-table>
      </a-card>

      <!-- 2. 平台全局共享服务器（只读列表，一键使用） -->
      <a-card size="small" class="dark-card">
        <template #title>
          <span>平台全局共享服务器</span>
          <a-tag style="margin-left: 8px" color="blue">{{ globalServers.length }} 台可用</a-tag>
        </template>
        <template #extra>
          <span style="font-size: 12px; color: #8b949e">由平台管理员统一维护 · 每人自动分配 0700 隔离个人目录</span>
        </template>

        <a-table :data-source="globalServers" :loading="loading" :pagination="false" size="small" row-key="server_id">
          <a-table-column title="服务器名称" key="name" width="220">
            <template #default="{ record }">
              <div style="font-weight: 500; color: #f0f6fc">{{ record.server_name }}</div>
              <div style="font-size: 12px; color: #8b949e">{{ record.host }}</div>
            </template>
          </a-table-column>
          <a-table-column title="在线状态" key="status" width="110">
            <template #default="{ record }">
              <a-tag :color="record.online ? 'green' : 'default'">{{ record.online ? '在线' : '离线' }}</a-tag>
            </template>
          </a-table-column>
          <a-table-column title="我的隔离账号" data-index="linux_username" width="150">
            <template #default="{ text }"><span class="mono">{{ text || '首次进入自动开通' }}</span></template>
          </a-table-column>
          <a-table-column title="我的个人隔离目录" data-index="home_dir">
            <template #default="{ text }"><span class="mono">{{ text || '-' }}</span></template>
          </a-table-column>
          <a-table-column title="Claude CLI" data-index="claude_cli_version" width="130">
            <template #default="{ text }">{{ text || '-' }}</template>
          </a-table-column>
          <a-table-column title="快捷使用" key="use" width="180">
            <template #default="{ record }">
              <a-space size="small">
                <a-button size="small" type="primary" ghost :disabled="!record.online" @click="goTerminal(record.server_id)">
                  <DesktopOutlined /> 打开终端
                </a-button>
                <a-button size="small" :disabled="!record.online" @click="goClaude(record.server_id)">
                  <CodeOutlined /> 会话台
                </a-button>
              </a-space>
            </template>
          </a-table-column>
        </a-table>
      </a-card>
    </a-space>

    <!-- 添加 / 编辑个人服务器弹窗 -->
    <a-modal
      v-model:open="srvModalOpen"
      :title="editingServerId ? '编辑个人专属服务器' : '添加个人专属 Linux 服务器'"
      :confirm-loading="srvSubmitting"
      width="560px"
      ok-text="保存"
      cancel-text="取消"
      @ok="submitPersonalServer"
    >
      <a-alert
        v-if="!editingServerId"
        type="info"
        show-icon
        style="margin-bottom: 14px"
        message="添加后自动归属您本人，其他成员不可见。提交后将生成一次性接入令牌与一键安装脚本，在您的 Linux 机器执行即可上线。"
      />
      <a-form layout="vertical">
        <a-form-item label="服务器名称" required>
          <a-input v-model:value="srvForm.name" placeholder="例如：我的开发机-Ubuntu 或 测试台-01" />
        </a-form-item>
        <a-form-item label="主机 IP / 机器名（仅标识）" required>
          <a-input v-model:value="srvForm.host" placeholder="例如：172.16.20.100" />
        </a-form-item>
        <a-form-item label="个人工作主目录根路径">
          <a-input v-model:value="srvForm.home_base_dir" placeholder="/archive/home" />
        </a-form-item>
        <a-form-item label="授权其他成员访问（可选，多选）">
          <a-select
            v-model:value="srvForm.shared_user_ids"
            mode="multiple"
            allow-clear
            show-search
            :filter-option="userOptionFilter"
            :options="shareUserOptions"
            placeholder="留空仅自己可见；选择成员后对方也可在终端与会话台选用本机"
          />
          <div style="font-size: 12px; color: #8b949e; margin-top: 4px">
            自动隔离说明：被授权成员登录选用本服务器时，系统将自动为其创建独立的 <code>0700</code> Linux 账号与个人目录，无需手动维护，且与您的目录互相隔离。
          </div>
        </a-form-item>
        <a-form-item label="备注说明">
          <a-input v-model:value="srvForm.description" placeholder="可选：记录用途或配置" />
        </a-form-item>
        <a-form-item v-if="editingServerId" label="启用状态">
          <a-switch v-model:checked="srvForm.enabled" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 接入指引与安装包下载弹窗（紧凑 Tab 式，一屏展示） -->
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
          message="您的机器通过轻量 Host Agent 反向连接平台 WebSocket，无需开放 SSH 端口；如需新令牌请点列表中的「重置令牌」。"
        />

        <div class="guide-topbar">
          <div style="flex: 1; min-width: 240px">
            <div class="topbar-label">平台访问地址（自动读取当前地址，可修改）</div>
            <a-input v-model:value="guidePlatformUrl" size="small" placeholder="http://172.16.20.241:9096" />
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

        <a-tabs v-model:activeKey="guideTab" size="small" type="card">
          <a-tab-pane key="online" tab="方式一：在线一键安装（推荐）">
            <div class="guide-section">
              <div class="guide-step-row">
                <span class="guide-desc">自动拉取 Agent 程序包 + 安装 tmux / Claude CLI + 启动 systemd 常驻服务：</span>
                <a-button size="small" type="primary" ghost @click="copyText(guideInstallCmd, '一键安装命令已复制')">
                  <CopyOutlined /> 复制命令
                </a-button>
              </div>
              <div class="cmd-box"><pre>{{ guideInstallCmd }}</pre></div>
              <div class="guide-tip">执行完毕等待 3~5 秒，回到页面点「刷新状态」，变绿 <strong>在线</strong> 后即可在终端和会话台选用。</div>
            </div>
          </a-tab-pane>

          <a-tab-pane key="script" tab="方式二：下载脚本执行">
            <div class="guide-section">
              <div class="guide-step-row">
                <span class="guide-desc">先下载 <code>install_novadev_host_agent.sh</code> 上传到目标机，再执行：</span>
                <a-button size="small" type="primary" ghost @click="copyText(guideManualCmd, '执行命令已复制')">
                  <CopyOutlined /> 复制命令
                </a-button>
              </div>
              <div class="cmd-box"><pre>{{ guideManualCmd }}</pre></div>
            </div>
          </a-tab-pane>

          <a-tab-pane key="offline" tab="方式三：离线包安装 (.tar.gz)">
            <div class="guide-section">
              <div class="guide-step-row">
                <span class="guide-desc">适合隔离内网：下载 <code>.sh</code> 与 <code>.tar.gz</code>（完整源码包）放到同一目录执行：</span>
                <a-button size="small" type="primary" ghost @click="copyText(guideOfflineCmd, '离线安装命令已复制')">
                  <CopyOutlined /> 复制命令
                </a-button>
              </div>
              <div class="cmd-box"><pre>{{ guideOfflineCmd }}</pre></div>
            </div>
          </a-tab-pane>

          <a-tab-pane key="ops" tab="常用运维排障">
            <div class="guide-section">
              <div class="guide-step-row">
                <span class="guide-desc">WebSocket 地址：<code>{{ guideWsUrl }}</code></span>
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
  </div>
</template>

<style scoped>
.my-servers-page {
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
  max-width: 760px;
}
.dark-card {
  background: #161b22;
  border-color: #30363d;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  color: #79c0ff;
}
.muted {
  font-size: 12px;
  color: #8b949e;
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
  line-height: 1.75;
  color: #c9d1d9;
}
</style>
