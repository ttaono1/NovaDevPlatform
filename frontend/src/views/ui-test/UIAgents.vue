<!--
  Agent 管理监控页（UI 自动化三期：设备管理页 + Agent 监控面板合并成一个页面）

  两者本质是同一份数据的不同视角（"有哪些 Agent" vs "现在状态如何"），拆成两个页面会有
  大量重复的列表/轮询逻辑，合并成一个页面更合理。

  数据来自两个接口：GET /agents（Redis 实时，只有在线的）+ GET /agents/history（DB 持久化，
  含离线记录）——按 agent_id 合并，在线数据更实时、优先用；历史记录里在线列表没有的补充为
  离线行，不然一个 Agent 一下线就从页面上彻底消失，看不出"曾经注册过哪些 Agent"。

  纯只读监控页，不做 CRUD——Agent 是 Worker 自注册/自动过期的，没有从页面新建/编辑的语义。
-->
<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { message } from 'ant-design-vue'
import {
  DesktopOutlined, ReloadOutlined, SyncOutlined,
} from '@ant-design/icons-vue'
import { uiAgentApi } from '@/api'
import dayjs from 'dayjs'
import relativeTime from 'dayjs/plugin/relativeTime'

dayjs.extend(relativeTime)

interface AgentRow {
  agent_id: string
  name: string
  agent_type: string
  host: string
  capabilities: string[]
  current_tasks: number
  max_tasks: number
  status: 'online' | 'busy' | 'offline' | 'maintenance'
  last_heartbeat: string | null
}

const loading = ref(false)
const rows = ref<AgentRow[]>([])
const autoRefresh = ref(true)
let pollTimer: any = null

const statusConfig: Record<string, { color: string; text: string }> = {
  online: { color: '#52c41a', text: '在线' },
  busy: { color: '#1890ff', text: '忙碌' },
  offline: { color: '#8c8c8c', text: '离线' },
  maintenance: { color: '#faad14', text: '维护中' },
}

async function loadAgents() {
  loading.value = true
  try {
    const [online, history]: [any[], any[]] = await Promise.all([
      uiAgentApi.listOnline().catch(() => []),
      uiAgentApi.listHistory({ page: 1, page_size: 100 }).catch(() => []),
    ])

    const onlineIds = new Set(online.map((a: any) => a.agent_id))
    const merged: AgentRow[] = online.map((a: any) => ({
      agent_id: a.agent_id,
      name: a.name,
      agent_type: a.agent_type,
      host: a.host,
      capabilities: a.capabilities || [],
      current_tasks: a.current_tasks,
      max_tasks: a.max_tasks,
      status: a.status,
      last_heartbeat: a.last_heartbeat,
    }))
    // 历史记录里在线列表没有的，补充为离线行——不然 Agent 一下线就从页面上彻底消失
    for (const h of history) {
      if (onlineIds.has(h.agent_id)) continue
      merged.push({
        agent_id: h.agent_id,
        name: h.name,
        agent_type: h.agent_type,
        host: h.host,
        capabilities: h.capabilities || [],
        current_tasks: h.current_tasks,
        max_tasks: h.max_tasks,
        status: 'offline',
        last_heartbeat: h.last_heartbeat_at,
      })
    }
    rows.value = merged.sort((a, b) => {
      // 在线的排前面，同为在线/离线按最后心跳时间倒序
      if ((a.status !== 'offline') !== (b.status !== 'offline')) {
        return a.status !== 'offline' ? -1 : 1
      }
      return (b.last_heartbeat || '').localeCompare(a.last_heartbeat || '')
    })
  } catch {
    message.error('加载 Agent 列表失败')
  } finally {
    loading.value = false
  }
}

function startPoll() {
  stopPoll()
  pollTimer = setInterval(loadAgents, 10000)
}
function stopPoll() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
}
function toggleAutoRefresh(checked: boolean) {
  autoRefresh.value = checked
  if (checked) startPoll()
  else stopPoll()
}

const onlineCount = computed(() => rows.value.filter(r => r.status !== 'offline').length)

function loadFactorPercent(row: AgentRow): number {
  if (!row.max_tasks) return 0
  return Math.round((row.current_tasks / row.max_tasks) * 100)
}

onMounted(() => {
  loadAgents()
  if (autoRefresh.value) startPoll()
})
onUnmounted(stopPoll)
</script>

<template>
  <div class="ui-agents">
    <div class="page-header">
      <div class="header-title">
        <DesktopOutlined class="header-icon" />
        <div>
          <h2>Agent 管理</h2>
          <p class="header-desc">UI 自动化 Worker 进程注册与在线状态监控，在线 {{ onlineCount }} / 共 {{ rows.length }}</p>
        </div>
      </div>
      <div class="header-actions">
        <span class="auto-refresh-toggle">
          <a-switch size="small" :checked="autoRefresh" @change="toggleAutoRefresh" />
          自动刷新（10s）
        </span>
        <a-button :loading="loading" @click="loadAgents"><ReloadOutlined /> 刷新</a-button>
      </div>
    </div>

    <a-spin :spinning="loading">
      <a-empty v-if="!rows.length && !loading" description="暂无 Agent 注册记录，启动一个 ui-worker 进程试试" style="margin-top: 60px" />
      <a-table v-else :data-source="rows" :pagination="false" row-key="agent_id" size="middle">
        <a-table-column title="名称" data-index="name" />
        <a-table-column title="Agent ID" data-index="agent_id" :width="140">
          <template #default="{ record }">
            <span class="mono">{{ record.agent_id.slice(0, 8) }}...</span>
          </template>
        </a-table-column>
        <a-table-column title="类型" data-index="agent_type" :width="80" />
        <a-table-column title="平台/能力" data-index="capabilities">
          <template #default="{ record }">
            <a-tag v-for="c in record.capabilities" :key="c">{{ c }}</a-tag>
            <span v-if="!record.capabilities?.length" class="cell-placeholder">—</span>
          </template>
        </a-table-column>
        <a-table-column title="主机" data-index="host" :width="140" />
        <a-table-column title="负载" :width="140">
          <template #default="{ record }">
            <a-progress
              :percent="loadFactorPercent(record)"
              size="small"
              :status="record.status === 'offline' ? 'exception' : 'active'"
            />
            <span class="load-text">{{ record.current_tasks }} / {{ record.max_tasks }}</span>
          </template>
        </a-table-column>
        <a-table-column title="状态" :width="90">
          <template #default="{ record }">
            <a-badge :color="statusConfig[record.status]?.color" :text="statusConfig[record.status]?.text" />
            <SyncOutlined v-if="record.status === 'busy'" spin style="margin-left: 4px; color: #1890ff" />
          </template>
        </a-table-column>
        <a-table-column title="最后心跳" :width="140">
          <template #default="{ record }">
            <a-tooltip :title="record.last_heartbeat ? dayjs(record.last_heartbeat).format('YYYY-MM-DD HH:mm:ss') : '-'">
              {{ record.last_heartbeat ? dayjs(record.last_heartbeat).fromNow() : '-' }}
            </a-tooltip>
          </template>
        </a-table-column>
      </a-table>
    </a-spin>
  </div>
</template>

<style lang="less" scoped>
.ui-agents {
  height: 100%;
  overflow-y: auto;
  padding-bottom: 24px;

  .page-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    margin-bottom: 20px;

    .header-title {
      display: flex;
      align-items: center;
      gap: 12px;

      .header-icon { font-size: 28px; color: #1890ff; background: rgba(24, 144, 255, 0.1); padding: 10px; border-radius: 10px; }
      h2 { margin: 0; font-size: 20px; font-weight: 600; }
      .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
    }

    .header-actions {
      display: flex;
      align-items: center;
      gap: 16px;

      .auto-refresh-toggle {
        display: flex;
        align-items: center;
        gap: 6px;
        font-size: 13px;
        color: #8c8c8c;
      }
    }
  }

  .mono { font-family: monospace; }
  .cell-placeholder { color: #595959; }
  .load-text { font-size: 11px; color: #8c8c8c; }
}
</style>
