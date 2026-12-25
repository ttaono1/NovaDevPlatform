<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Modal, message } from 'ant-design-vue'
import {
  CheckOutlined,
  ClearOutlined,
  CloseOutlined,
  CloudServerOutlined,
  CodeOutlined,
  DeleteOutlined,
  DesktopOutlined,
  EditOutlined,
  FolderOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  PlusOutlined,
  ReloadOutlined,
} from '@ant-design/icons-vue'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import { WebLinksAddon } from '@xterm/addon-web-links'
import '@xterm/xterm/css/xterm.css'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'
import HostFileTreePanel from '@/components/ai/HostFileTreePanel.vue'

interface MyServer {
  server_id: string
  server_name: string
  host: string
  scope?: 'global' | 'personal'
  access_role?: 'owner' | 'shared' | 'global'
  owner_name?: string
  online: boolean
  linux_username: string
  home_dir: string
  default_work_dir: string
}

interface TermTab {
  id: string
  title: string
  cwd: string
  status: string
  cols?: number
  rows?: number
  linux_username?: string
  created_at?: string
  last_active_at?: string
}

const route = useRoute()
const router = useRouter()

const myServers = ref<MyServer[]>([])
const selectedServerId = ref('')
const tabs = ref<TermTab[]>([])
const activeTabId = ref('')
const wsConnected = ref(false)
const showRightPanel = ref(true)
const rightTab = ref<'files' | 'sessions' | 'info'>('files')
const editingTabId = ref<string | null>(null)
const editingTitle = ref('')
const renaming = ref(false)
const terminalDragOver = ref(false)

const xtermContainerRef = ref<HTMLDivElement | null>(null)
let term: Terminal | null = null
let fitAddon: FitAddon | null = null
let resizeObserver: ResizeObserver | null = null
let ws: WebSocket | null = null
let suppressProbeReplyUntil = 0
let isFirstFrameAfterOpen = false

// 剥离重放缓冲中 tmux/shell 启动时的设备属性查询序列，避免 xterm.js 自动回发 1;2c0;276;0c 到 bash stdin
function stripReplayQueries(chunk: string): string {
  return chunk
    .replace(/\x1b\[[?>=]?0?c/g, '')
    .replace(/\x1b\[[56]n/g, '')
    .replace(/\x1b\](?:10|11|12);\?(?:\x07|\x1b\\)/g, '')
}

// 拦截 xterm.js 自动产生的 DA1/DA2/DSR/OSC 颜色查询应答，防止被当作用户输入打进命令行
function isTerminalProbeReply(data: string): boolean {
  return (
    /^(?:\x1b\[(?:\?[\d;]*c|>[\d;]*c|\d+;\d+R|\?[\d;]*\$y)|\x1b\](?:10|11|12);rgb:[0-9a-fA-F/]+(?:\x07|\x1b\\))+$/.test(
      data
    )
  )
}

const currentServer = computed(() => myServers.value.find((s) => s.server_id === selectedServerId.value) || null)

function initXterm() {
  if (!xtermContainerRef.value) return
  if (term) {
    term.dispose()
    term = null
  }
  term = new Terminal({
    cursorBlink: true,
    cursorStyle: 'bar',
    fontSize: 13.5,
    lineHeight: 1.35,
    fontFamily: "Menlo, Monaco, 'Cascadia Mono', 'SF Mono', Consolas, 'Courier New', monospace",
    scrollback: 5000,
    theme: {
      background: '#0d0f12',
      foreground: '#e6edf3',
      cursor: '#3fb950',
      selectionBackground: 'rgba(56, 139, 253, 0.35)',
      black: '#484f58',
      red: '#ff7b72',
      green: '#3fb950',
      yellow: '#d29922',
      blue: '#58a6ff',
      magenta: '#bc8cff',
      cyan: '#39c5cf',
      white: '#b1bac4',
      brightBlack: '#6e7681',
      brightRed: '#ffa198',
      brightGreen: '#56d364',
      brightYellow: '#e3b341',
      brightBlue: '#79c0ff',
      brightMagenta: '#d2a8ff',
      brightCyan: '#56d4dd',
      brightWhite: '#f0f6fc',
    },
  })
  fitAddon = new FitAddon()
  term.loadAddon(fitAddon)
  term.loadAddon(new WebLinksAddon())
  term.open(xtermContainerRef.value)
  fitAddon.fit()

  term.onData((data: string) => {
    if (Date.now() < suppressProbeReplyUntil && isTerminalProbeReply(data)) {
      return
    }
    if (isTerminalProbeReply(data)) {
      return
    }
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'input', data }))
    }
  })

  term.onResize(({ cols, rows }: { cols: number; rows: number }) => {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'resize', cols, rows }))
    }
  })

  if (resizeObserver) resizeObserver.disconnect()
  resizeObserver = new ResizeObserver(() => {
    try {
      fitAddon?.fit()
    } catch {
      // ignore resize race
    }
  })
  resizeObserver.observe(xtermContainerRef.value)
}

function disconnectWs() {
  if (ws) {
    try {
      ws.onclose = null
      ws.close()
    } catch {
      // ignore
    }
    ws = null
  }
  wsConnected.value = false
}

async function connectTerminal(sessionId: string) {
  disconnectWs()
  if (!sessionId) return
  if (!term) {
    await nextTick()
    initXterm()
  }
  term?.reset()
  term?.writeln('\x1b[90m正在连接终端...\x1b[0m')

  try {
    const tRes: any = await aiPlatformApi.issueTerminalTicket(sessionId)
    const ticket = tRes?.ticket || tRes?.data?.ticket
    if (!ticket) {
      term?.writeln('\x1b[31m获取终端票据失败\x1b[0m')
      return
    }
    const url = aiPlatformApi.buildTerminalWsUrl(ticket)
    ws = new WebSocket(url)
    ws.onopen = () => {
      wsConnected.value = true
      isFirstFrameAfterOpen = true
      suppressProbeReplyUntil = Date.now() + 1500
      term?.reset()
      fitAddon?.fit()
      if (term && ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows }))
      }
      term?.focus()
    }
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data)
        if (msg.type === 'output' && typeof msg.data === 'string') {
          const payload = isFirstFrameAfterOpen || Date.now() < suppressProbeReplyUntil
            ? stripReplayQueries(msg.data)
            : msg.data
          isFirstFrameAfterOpen = false
          if (payload) term?.write(payload)
        } else if (msg.type === 'exit') {
          term?.writeln(`\r\n\x1b[33m[进程已退出, code=${msg.code ?? 0}]\x1b[0m`)
        }
      } catch {
        if (typeof ev.data === 'string') term?.write(ev.data)
      }
    }
    ws.onclose = () => {
      wsConnected.value = false
      term?.writeln('\r\n\x1b[90m[连接已断开，点击右上角重连可恢复]\x1b[0m')
    }
    ws.onerror = () => {
      wsConnected.value = false
    }
  } catch (e: any) {
    term?.writeln(`\x1b[31m连接失败: ${e?.response?.data?.detail || e?.message || '未知错误'}\x1b[0m`)
  }
}

async function loadMyServers() {
  const res: any = await aiPlatformApi.listMyServers()
  myServers.value = Array.isArray(res) ? res : res?.data || []
  const querySrvId = typeof route.query.server_id === 'string' ? route.query.server_id : ''
  if (querySrvId && myServers.value.some((s) => s.server_id === querySrvId)) {
    selectedServerId.value = querySrvId
  } else if (myServers.value.length && !selectedServerId.value) {
    const onlineFirst = myServers.value.find((s) => s.online) || myServers.value[0]
    selectedServerId.value = onlineFirst.server_id
  }
  await loadSessions()
}

async function loadSessions() {
  if (!selectedServerId.value) return
  const res: any = await aiPlatformApi.listTerminalSessions(selectedServerId.value)
  tabs.value = Array.isArray(res) ? res : res?.data || []
  if (tabs.value.length) {
    if (!tabs.value.some((t) => t.id === activeTabId.value)) {
      activeTabId.value = tabs.value[0].id
    }
  } else {
    activeTabId.value = ''
    disconnectWs()
    // 如果当前宿主机在线且无终端标签，自动创建一个默认标签
    if (currentServer.value?.online) {
      await createTab()
    }
  }
}

function nextTerminalTitle(): string {
  const existing = new Set(tabs.value.map((t) => (t.title || '').trim()))
  let maxNum = 0
  for (const title of existing) {
    const m = title.match(/^终端\s*(\d+)$/)
    if (m) maxNum = Math.max(maxNum, Number(m[1]))
  }
  let n = Math.max(maxNum + 1, 1)
  while (existing.has(`终端 ${n}`)) n += 1
  return `终端 ${n}`
}

function formatShortTime(iso?: string): string {
  if (!iso) return '-'
  return iso.replace('T', ' ').slice(5, 16)
}

function startRenameTab(t: TermTab) {
  editingTabId.value = t.id
  editingTitle.value = t.title
}

function cancelRenameTab() {
  editingTabId.value = null
  editingTitle.value = ''
}

async function submitRenameTab(t: TermTab) {
  const next = editingTitle.value.trim()
  if (!next) {
    message.warning('会话名称不能为空')
    return
  }
  if (next === t.title) {
    cancelRenameTab()
    return
  }
  renaming.value = true
  try {
    await aiPlatformApi.renameTerminalSession(t.id, next)
    t.title = next
    message.success('会话名称已修改')
    cancelRenameTab()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '修改会话名称失败')
  } finally {
    renaming.value = false
  }
}

async function createTab() {
  if (!selectedServerId.value) {
    message.warning('请先选择已开通的执行服务器')
    return
  }
  const cols = term?.cols || 120
  const rows = term?.rows || 36
  try {
    const res: any = await aiPlatformApi.createTerminalSession({
      server_id: selectedServerId.value,
      title: nextTerminalTitle(),
      cwd: currentServer.value?.default_work_dir || currentServer.value?.home_dir || '',
      cols,
      rows,
    })
    const created = res?.data || res
    await loadSessions()
    if (created?.id) {
      activeTabId.value = created.id
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建终端失败')
  }
}

async function closeTab(tabId: string) {
  try {
    await aiPlatformApi.closeTerminalSession(tabId)
    if (activeTabId.value === tabId) {
      disconnectWs()
      activeTabId.value = ''
    }
    await loadSessions()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '关闭终端失败')
  }
}

function clearScreen() {
  term?.clear()
  term?.focus()
}

function formatShellPathToken(path: string): string {
  const clean = path.trim()
  if (!clean) return ''
  // 含空格或 Shell 特殊元字符时使用单引号安全转义（bash/zsh 及终端内交互式 claude CLI 均可正确识别）
  if (/[\s'"`$&;|<>()!*?#\\[\]{}]/.test(clean)) {
    return `'${clean.replace(/'/g, "'\\''")}'`
  }
  return clean
}

async function insertHostPathToTerminal(entry: { path: string; name: string; is_dir?: boolean }) {
  const token = formatShellPathToken(entry.path)
  if (!token) return
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ type: 'input', data: `${token} ` }))
    term?.focus()
    message.success(`已插入${entry.is_dir ? '目录' : '文件'}路径到终端：${entry.name}`)
    return
  }
  try {
    await navigator.clipboard.writeText(entry.path)
    message.warning('终端未连接，已复制绝对路径到剪贴板')
  } catch {
    message.warning(`终端未连接，路径：${entry.path}`)
  }
}

function handleTerminalDragOver(e: DragEvent) {
  const types = Array.from(e.dataTransfer?.types || [])
  if (types.includes('application/x-novadev-host-path')) {
    e.preventDefault()
    if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'
    terminalDragOver.value = true
  }
}

function handleTerminalDragLeave() {
  terminalDragOver.value = false
}

function handleTerminalDrop(e: DragEvent) {
  terminalDragOver.value = false
  const raw = e.dataTransfer?.getData('application/x-novadev-host-path')
  if (!raw) return
  e.preventDefault()
  try {
    const parsed = JSON.parse(raw)
    if (parsed?.path) {
      insertHostPathToTerminal(parsed)
    }
  } catch {
    const plain = e.dataTransfer?.getData('text/plain')
    if (plain) insertHostPathToTerminal({ path: plain, name: plain.split('/').pop() || plain })
  }
}

function confirmCloseTab(tabId: string) {
  const target = tabs.value.find((t) => t.id === tabId)
  const label = target?.title || '该终端会话'
  Modal.confirm({
    title: '确认关闭终端会话？',
    content: `确定要关闭「${label}」吗？关闭后该终端内正在运行的进程和会话将被终止，且无法恢复。`,
    okText: '确认关闭',
    okType: 'danger',
    cancelText: '取消',
    onOk: () => closeTab(tabId),
  })
}

function handleTabEdit(targetKey: any, action: 'add' | 'remove') {
  if (action === 'add') {
    createTab()
  } else if (action === 'remove' && typeof targetKey === 'string') {
    confirmCloseTab(targetKey)
  }
}

watch(activeTabId, (newId) => {
  if (newId) {
    connectTerminal(newId)
  } else {
    disconnectWs()
  }
})

watch(showRightPanel, () => {
  nextTick(() => {
    setTimeout(() => fitAddon?.fit(), 50)
  })
})

onMounted(async () => {
  await nextTick()
  initXterm()
  await loadMyServers()
})

onBeforeUnmount(() => {
  disconnectWs()
  resizeObserver?.disconnect()
  term?.dispose()
})
</script>

<template>
  <div class="term-workbench">
    <!-- 顶部栏：服务器选择 + 终端标签页 + 工具按钮 -->
    <div class="term-header">
      <div class="header-left">
        <a-select
          v-model:value="selectedServerId"
          size="small"
          style="width: 245px"
          placeholder="选择执行服务器"
          @change="loadSessions"
        >
          <a-select-option v-for="s in myServers" :key="s.server_id" :value="s.server_id">
            <span>
              {{ s.online ? '🟢' : '🔴' }} [{{ s.access_role === 'shared' ? '授权' : s.scope === 'personal' ? '个人' : '全局' }}] {{ s.server_name }}
            </span>
          </a-select-option>
        </a-select>

        <div class="tab-strip">
          <a-tabs
            v-model:activeKey="activeTabId"
            type="editable-card"
            size="small"
            class="term-tabs"
            @edit="handleTabEdit"
          >
            <a-tab-pane v-for="t in tabs" :key="t.id" :tab="t.title" :closable="true" />
          </a-tabs>
        </div>
      </div>

      <div class="header-right">
        <a-tooltip title="前往「我的服务器」页面添加与维护个人专属服务器">
          <a-button size="small" @click="router.push('/ai/my-servers')">
            <template #icon><CloudServerOutlined /></template>
            我的服务器
          </a-button>
        </a-tooltip>
        <a-tag :color="wsConnected ? 'success' : 'default'" style="margin-right: 0">
          {{ wsConnected ? '已连接' : '未连接' }}
        </a-tag>
        <a-tooltip title="新建终端">
          <a-button size="small" @click="createTab">
            <template #icon><PlusOutlined /></template>
          </a-button>
        </a-tooltip>
        <a-tooltip title="重新连接">
          <a-button size="small" :disabled="!activeTabId" @click="connectTerminal(activeTabId)">
            <template #icon><ReloadOutlined /></template>
          </a-button>
        </a-tooltip>
        <a-tooltip title="清屏">
          <a-button size="small" @click="clearScreen">
            <template #icon><ClearOutlined /></template>
          </a-button>
        </a-tooltip>
        <a-tooltip :title="showRightPanel ? '收起右侧文件栏' : '展开右侧文件栏'">
          <a-button size="small" @click="showRightPanel = !showRightPanel">
            <template #icon>
              <MenuUnfoldOutlined v-if="showRightPanel" />
              <MenuFoldOutlined v-else />
            </template>
          </a-button>
        </a-tooltip>
      </div>
    </div>

    <!-- 主工作区：左侧全屏 xterm.js 终端 + 右侧树形文件管理 -->
    <div class="term-body">
      <div
        class="xterm-pane"
        :class="{ 'drag-over': terminalDragOver }"
        @click="term?.focus()"
        @dragover="handleTerminalDragOver"
        @dragleave="handleTerminalDragLeave"
        @drop="handleTerminalDrop"
      >
        <div ref="xtermContainerRef" class="xterm-canvas" />
      </div>

      <div v-if="showRightPanel" class="right-sidebar">
        <div class="sidebar-tabs">
          <button
            class="stab"
            :class="{ active: rightTab === 'files' }"
            @click="rightTab = 'files'"
          >
            <FolderOutlined /> 文件
          </button>
          <button
            class="stab"
            :class="{ active: rightTab === 'sessions' }"
            @click="rightTab = 'sessions'"
          >
            <DesktopOutlined /> 会话 ({{ tabs.length }})
          </button>
          <button
            class="stab"
            :class="{ active: rightTab === 'info' }"
            @click="rightTab = 'info'"
          >
            <CodeOutlined /> 环境
          </button>
        </div>

        <div class="sidebar-content">
          <HostFileTreePanel
            v-if="rightTab === 'files' && selectedServerId"
            :server-id="selectedServerId"
            :home-dir="currentServer?.home_dir"
            :root-path="currentServer?.default_work_dir || currentServer?.home_dir"
            :enable-insert="true"
            insert-label="插入路径到当前终端"
            @insert-path="insertHostPathToTerminal"
          />
          <div v-else-if="rightTab === 'sessions'" class="sessions-panel">
            <div class="sessions-head">
              <span class="sessions-count">活跃会话 {{ tabs.length }} / 8</span>
              <a-button size="small" type="primary" ghost @click="createTab">
                <PlusOutlined /> 新建
              </a-button>
            </div>
            <div v-if="tabs.length" class="sessions-list">
              <div
                v-for="t in tabs"
                :key="t.id"
                class="sess-card"
                :class="{ active: t.id === activeTabId }"
                @click="activeTabId = t.id"
              >
                <div class="sess-top">
                  <template v-if="editingTabId === t.id">
                    <a-input
                      v-model:value="editingTitle"
                      size="small"
                      style="flex: 1"
                      @click.stop
                      @press-enter="submitRenameTab(t)"
                    />
                    <a-button size="small" type="link" :loading="renaming" @click.stop="submitRenameTab(t)">
                      <CheckOutlined />
                    </a-button>
                    <a-button size="small" type="link" @click.stop="cancelRenameTab">
                      <CloseOutlined />
                    </a-button>
                  </template>
                  <template v-else>
                    <div class="sess-title-wrap">
                      <span class="sess-dot" :class="{ on: t.id === activeTabId && wsConnected }" />
                      <span class="sess-title" :title="t.title">{{ t.title }}</span>
                    </div>
                    <div class="sess-ops">
                      <a-tooltip title="重命名">
                        <a-button size="small" type="text" @click.stop="startRenameTab(t)">
                          <EditOutlined />
                        </a-button>
                      </a-tooltip>
                      <a-tooltip title="重连">
                        <a-button size="small" type="text" @click.stop="activeTabId = t.id; connectTerminal(t.id)">
                          <ReloadOutlined />
                        </a-button>
                      </a-tooltip>
                      <a-tooltip title="关闭会话">
                        <a-button size="small" type="text" danger @click.stop="confirmCloseTab(t.id)">
                          <DeleteOutlined />
                        </a-button>
                      </a-tooltip>
                    </div>
                  </template>
                </div>
                <div class="sess-meta-line"><span>目录</span><code :title="t.cwd">{{ t.cwd || '-' }}</code></div>
                <div class="sess-meta-row">
                  <span>规格：{{ t.cols || 120 }}×{{ t.rows || 36 }}</span>
                  <span>创建：{{ formatShortTime(t.created_at) }}</span>
                </div>
                <div class="sess-meta-row">
                  <span>状态：{{ t.id === activeTabId ? (wsConnected ? '当前已连' : '当前未连') : '后台保持' }}</span>
                  <span>活跃：{{ formatShortTime(t.last_active_at) }}</span>
                </div>
              </div>
            </div>
            <a-empty v-else description="当前服务器暂无活跃终端会话" />
          </div>
          <div v-else-if="rightTab === 'info' && currentServer" class="env-info">
            <div class="info-row">
              <span>归属范围</span>
              <div>
                <a-tag :color="currentServer.access_role === 'shared' ? 'cyan' : currentServer.scope === 'personal' ? 'purple' : 'blue'" size="small">
                  {{
                    currentServer.access_role === 'shared'
                      ? `他人授权（归属 ${currentServer.owner_name || '同事'} · 独立目录隔离）`
                      : currentServer.scope === 'personal'
                        ? '个人专属（可授权他人协同）'
                        : '全局共享（个人目录隔离）'
                  }}
                </a-tag>
              </div>
            </div>
            <div class="info-row"><span>宿主机</span><code>{{ currentServer.server_name }}</code></div>
            <div class="info-row"><span>地址</span><code>{{ currentServer.host }}</code></div>
            <div class="info-row"><span>Linux 账号</span><code>{{ currentServer.linux_username }}</code></div>
            <div class="info-row"><span>个人主目录</span><code>{{ currentServer.home_dir }}</code></div>
            <div class="info-row"><span>工作目录</span><code>{{ currentServer.default_work_dir }}</code></div>
            <div class="info-hint">
              提示：直接在左侧终端画布输入命令即可交互（支持 Tab 补全、Ctrl+C、上下翻历史、彩色输出与交互式 CLI）。
            </div>
          </div>
          <a-empty v-else description="请先选择服务器" />
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.term-workbench {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 104px);
  background: #141414;
  border: 1px solid #303030;
  border-radius: 8px;
  overflow: hidden;
  color: rgba(255, 255, 255, 0.85);
}
.term-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  padding: 6px 10px;
  background: #1f1f1f;
  border-bottom: 1px solid #303030;
  min-height: 44px;
}
.header-left {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: 1;
  min-width: 0;
}
.tab-strip {
  flex: 1;
  min-width: 0;
  overflow: hidden;
}
.term-tabs :deep(.ant-tabs-nav) {
  margin-bottom: 0 !important;
}
.term-tabs :deep(.ant-tabs-nav::before) {
  border-bottom: none !important;
}
.header-right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.term-body {
  flex: 1;
  display: flex;
  min-height: 0;
  overflow: hidden;
}
.xterm-pane {
  flex: 1;
  min-width: 0;
  background: #0d0f12;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  transition: box-shadow 0.15s;
}
.xterm-pane.drag-over {
  box-shadow: inset 0 0 0 2px #52c41a;
}
.xterm-canvas {
  flex: 1;
  width: 100%;
  height: 100%;
  overflow: hidden;
}
.right-sidebar {
  width: 300px;
  background: #1a1a1a;
  border-left: 1px solid #303030;
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
}
.sidebar-tabs {
  display: flex;
  gap: 4px;
  padding: 8px 10px 6px;
  border-bottom: 1px solid #303030;
}
.stab {
  border: 1px solid transparent;
  background: transparent;
  color: rgba(255, 255, 255, 0.65);
  padding: 4px 10px;
  border-radius: 5px;
  font-size: 12.5px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.stab:hover {
  background: #262626;
  color: #fff;
}
.stab.active {
  background: #262626;
  border-color: #434343;
  color: #fff;
}
.sidebar-content {
  flex: 1;
  min-height: 0;
  padding: 10px;
  overflow: hidden;
}
.env-info {
  display: flex;
  flex-direction: column;
  gap: 10px;
  font-size: 12.5px;
}
.sessions-panel {
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.sessions-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.sessions-count {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
}
.sessions-list {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-right: 2px;
}
.sess-card {
  background: #141414;
  border: 1px solid #303030;
  border-radius: 6px;
  padding: 8px 10px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.sess-card:hover {
  border-color: #434343;
}
.sess-card.active {
  border-color: #177ddc;
  background: #111d2c;
}
.sess-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 4px;
}
.sess-title-wrap {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1;
}
.sess-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #6e7681;
  flex-shrink: 0;
}
.sess-dot.on {
  background: #3fb950;
}
.sess-title {
  font-size: 13px;
  font-weight: 500;
  color: #f0f6fc;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sess-ops {
  display: flex;
  align-items: center;
  flex-shrink: 0;
}
.sess-meta-line {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.5);
}
.sess-meta-line code {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #79c0ff;
  font-size: 11px;
}
.sess-meta-row {
  display: flex;
  justify-content: space-between;
  font-size: 11px;
  color: rgba(255, 255, 255, 0.45);
}
.info-row {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.info-row span {
  color: rgba(255, 255, 255, 0.45);
  font-size: 11.5px;
}
.info-row code {
  background: #141414;
  border: 1px solid #303030;
  padding: 4px 8px;
  border-radius: 4px;
  word-break: break-all;
  color: #79c0ff;
}
.info-hint {
  margin-top: 8px;
  padding: 10px;
  background: #141414;
  border: 1px solid #303030;
  border-radius: 6px;
  color: rgba(255, 255, 255, 0.55);
  line-height: 1.6;
  font-size: 12px;
}
</style>
