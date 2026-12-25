<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  CaretDownOutlined,
  CaretRightOutlined,
  CopyOutlined,
  DeleteOutlined,
  DownloadOutlined,
  EditOutlined,
  EllipsisOutlined,
  EnterOutlined,
  EyeInvisibleOutlined,
  EyeOutlined,
  FileAddOutlined,
  FileTextOutlined,
  FolderAddOutlined,
  FolderOpenOutlined,
  FolderOutlined,
  LinkOutlined,
  ReloadOutlined,
  ScissorOutlined,
  UploadOutlined,
} from '@ant-design/icons-vue'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'

export interface HostFileEntry {
  name: string
  path: string
  is_dir: boolean
  is_symlink?: boolean
  size?: number
  mtime?: number
}

type FileEntry = HostFileEntry

interface TreeNode extends FileEntry {
  depth: number
  expanded?: boolean
  loading?: boolean
  children?: FileEntry[]
}

const props = defineProps<{
  serverId: string
  rootPath?: string
  homeDir?: string
  enableInsert?: boolean
  insertLabel?: string
}>()

const emit = defineEmits<{
  (e: 'select-path', path: string): void
  (e: 'insert-path', entry: HostFileEntry): void
}>()

const scopeMode = ref<'work' | 'home'>('work')
const canSwitchScope = computed(
  () => !!props.rootPath && !!props.homeDir && props.rootPath.replace(/\/+$/, '') !== props.homeDir.replace(/\/+$/, '')
)
const effectiveInsertLabel = computed(() => props.insertLabel || '插入路径到输入框')

const loadingRoot = ref(false)
const showHidden = ref(true)
const searchText = ref('')
const activeDir = ref('')
const rootEntries = ref<FileEntry[]>([])
const expandedDirs = ref<Record<string, boolean>>({})
const childrenMap = ref<Record<string, FileEntry[]>>({})
const loadingDirs = ref<Record<string, boolean>>({})

const fileInputRef = ref<HTMLInputElement | null>(null)
const uploading = ref(false)

// 文件预览/编辑弹窗
const editorOpen = ref(false)
const editingPath = ref('')
const editingContent = ref('')
const editorLoading = ref(false)
const editorSaving = ref(false)

// 新建文件 / 文件夹弹窗
const createModalOpen = ref(false)
const createKind = ref<'file' | 'dir'>('file')
const createTargetDir = ref('')
const createName = ref('')

// 重命名 / 移动弹窗
const renameModalOpen = ref(false)
const renameTarget = ref<FileEntry | null>(null)
const renameNewPath = ref('')

// 复制到弹窗
const copyModalOpen = ref(false)
const copyTarget = ref<FileEntry | null>(null)
const copyNewPath = ref('')

// 右键 / 更多操作上下文菜单
const ctxMenu = ref<{
  open: boolean
  x: number
  y: number
  node: TreeNode | null
}>({
  open: false,
  x: 0,
  y: 0,
  node: null,
})

const basePath = computed(() => {
  if (scopeMode.value === 'home' && props.homeDir) return props.homeDir
  return props.rootPath || props.homeDir || ''
})

const displayRootPath = computed(() => {
  const cur = basePath.value
  if (!cur) return '~'
  return cur
})

const displayUploadTarget = computed(() => {
  const cur = activeDir.value || basePath.value
  if (!cur) return '~'
  if (props.homeDir && cur === props.homeDir) return '~'
  if (props.homeDir && cur.startsWith(props.homeDir + '/')) {
    return '~/' + cur.slice(props.homeDir.length + 1)
  }
  return cur
})

function getFileBadge(name: string): { label: string; cls: string } {
  const lower = name.toLowerCase()
  if (lower.includes('.bak') || lower.endsWith('.backup') || lower.endsWith('.old')) {
    return { label: 'BAK', cls: 'b-muted' }
  }
  const dotIdx = lower.lastIndexOf('.')
  const ext = dotIdx > 0 ? lower.slice(dotIdx + 1) : ''
  if (ext === 'json' || ext === 'jsonc') return { label: '{}', cls: 'b-json' }
  if (ext === 'md' || ext === 'mdx') return { label: 'MD', cls: 'b-blue' }
  if (ext === 'py' || ext === 'pyi') return { label: 'PY', cls: 'b-py' }
  if (ext === 'ts' || ext === 'tsx') return { label: 'TS', cls: 'b-blue' }
  if (ext === 'js' || ext === 'jsx' || ext === 'mjs' || ext === 'cjs') return { label: 'JS', cls: 'b-json' }
  if (ext === 'vue') return { label: 'VUE', cls: 'b-green' }
  if (ext === 'sh' || ext === 'bash' || ext === 'zsh') return { label: 'SH', cls: 'b-green' }
  if (ext === 'yml' || ext === 'yaml' || ext === 'toml') return { label: 'YML', cls: 'b-purple' }
  if (ext === 'sql') return { label: 'SQL', cls: 'b-purple' }
  if (ext === 'pdf') return { label: 'PDF', cls: 'b-red' }
  if (['png', 'jpg', 'jpeg', 'gif', 'webp', 'svg', 'bmp', 'ico'].includes(ext)) return { label: 'IMG', cls: 'b-cyan' }
  if (['doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx', 'csv'].includes(ext)) return { label: 'DOC', cls: 'b-blue' }
  if (ext === 'log') return { label: 'LOG', cls: 'b-muted' }
  if (ext === 'html' || ext === 'css' || ext === 'scss') return { label: 'WEB', cls: 'b-cyan' }
  if (ext === 'txt' || ext === 'env' || ext === 'ini' || ext === 'conf' || ext === 'cfg') {
    return { label: 'TXT', cls: 'b-muted' }
  }
  return { label: 'FILE', cls: 'b-muted' }
}

function sortEntries(entries: FileEntry[]): FileEntry[] {
  return [...entries].sort((a, b) => {
    if (a.is_dir !== b.is_dir) return a.is_dir ? -1 : 1
    return a.name.localeCompare(b.name)
  })
}

async function fetchDir(path: string): Promise<FileEntry[]> {
  if (!props.serverId) return []
  const res: any = await aiPlatformApi.listPersonalFiles(props.serverId, path)
  const raw = res?.entries || res?.data?.entries || []
  return sortEntries(raw)
}

async function loadRoot() {
  if (!props.serverId) {
    rootEntries.value = []
    return
  }
  loadingRoot.value = true
  try {
    const entries = await fetchDir(basePath.value)
    rootEntries.value = entries
    activeDir.value = basePath.value
    const openPaths = Object.keys(expandedDirs.value).filter((p) => expandedDirs.value[p])
    for (const p of openPaths) {
      try {
        childrenMap.value[p] = await fetchDir(p)
      } catch {
        delete expandedDirs.value[p]
      }
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载目录失败')
  } finally {
    loadingRoot.value = false
  }
}

async function toggleDir(entry: FileEntry) {
  activeDir.value = entry.path
  emit('select-path', entry.path)
  if (expandedDirs.value[entry.path]) {
    expandedDirs.value[entry.path] = false
    return
  }
  expandedDirs.value[entry.path] = true
  if (!childrenMap.value[entry.path]) {
    loadingDirs.value[entry.path] = true
    try {
      childrenMap.value[entry.path] = await fetchDir(entry.path)
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '展开目录失败')
      expandedDirs.value[entry.path] = false
    } finally {
      loadingDirs.value[entry.path] = false
    }
  }
}

const flatNodes = computed<TreeNode[]>(() => {
  const kw = searchText.value.trim().toLowerCase()
  const result: TreeNode[] = []

  const walk = (entries: FileEntry[], depth: number) => {
    for (const item of entries) {
      if (!showHidden.value && item.name.startsWith('.')) continue
      if (kw && !item.is_dir && !item.name.toLowerCase().includes(kw)) continue
      const isExp = !!expandedDirs.value[item.path]
      result.push({
        ...item,
        depth,
        expanded: isExp,
        loading: !!loadingDirs.value[item.path],
      })
      if (item.is_dir && isExp && childrenMap.value[item.path]) {
        walk(childrenMap.value[item.path], depth + 1)
      }
    }
  }

  walk(rootEntries.value, 0)
  return result
})

function closeContextMenu() {
  if (ctxMenu.value.open) {
    ctxMenu.value.open = false
    ctxMenu.value.node = null
  }
}

function openContextMenuAt(x: number, y: number, node: TreeNode) {
  const menuW = 210
  const menuH = node.is_dir ? 260 : 320
  const clampedX = Math.max(8, Math.min(x, window.innerWidth - menuW - 8))
  const clampedY = Math.max(8, Math.min(y, window.innerHeight - menuH - 8))
  ctxMenu.value = {
    open: true,
    x: clampedX,
    y: clampedY,
    node,
  }
}

function onRowContextMenu(e: MouseEvent, node: TreeNode) {
  e.preventDefault()
  e.stopPropagation()
  openContextMenuAt(e.clientX, e.clientY, node)
}

function onRowMoreClick(e: MouseEvent, node: TreeNode) {
  e.stopPropagation()
  const rect = (e.currentTarget as HTMLElement)?.getBoundingClientRect()
  if (rect) {
    openContextMenuAt(rect.right - 200, rect.bottom + 4, node)
  } else {
    openContextMenuAt(e.clientX, e.clientY, node)
  }
}

async function openFile(entry: FileEntry) {
  editingPath.value = entry.path
  editorOpen.value = true
  editorLoading.value = true
  try {
    const res: any = await aiPlatformApi.readPersonalFile(props.serverId, entry.path)
    editingContent.value = res?.content ?? res?.data?.content ?? ''
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '读取文件失败')
    editorOpen.value = false
  } finally {
    editorLoading.value = false
  }
}

async function saveFile() {
  if (!editingPath.value) return
  editorSaving.value = true
  try {
    await aiPlatformApi.writePersonalFile({
      server_id: props.serverId,
      path: editingPath.value,
      content: editingContent.value,
    })
    message.success('文件已保存')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存失败')
  } finally {
    editorSaving.value = false
  }
}

function triggerUpload() {
  fileInputRef.value?.click()
}

async function onFileInputChange(ev: Event) {
  const input = ev.target as HTMLInputElement
  const files = input.files
  if (!files || !files.length || !props.serverId) return
  uploading.value = true
  const targetDir = activeDir.value || basePath.value
  try {
    for (const f of Array.from(files)) {
      await aiPlatformApi.uploadPersonalFile(props.serverId, targetDir, f)
    }
    message.success(`已上传 ${files.length} 个文件至 ${displayUploadTarget.value}`)
    await loadRoot()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '上传失败')
  } finally {
    uploading.value = false
    input.value = ''
  }
}

async function downloadFile(entry: FileEntry) {
  try {
    const resp: any = await aiPlatformApi.downloadPersonalFile(props.serverId, entry.path)
    const blob = resp instanceof Blob ? resp : new Blob([resp?.data ?? resp])
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = entry.name
    a.click()
    URL.revokeObjectURL(url)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '下载失败')
  }
}

async function quickShareFile(entry: FileEntry) {
  try {
    const res: any = await aiPlatformApi.createFileShare({
      server_id: props.serverId,
      file_path: entry.path,
      file_name: entry.name,
      file_size: entry.size,
      share_type: 'link',
      expires_days: 7,
    })
    const token = res?.share_token || res?.data?.share_token
    if (token) {
      const shareUrl = `${window.location.origin}/share/${token}`
      try {
        await navigator.clipboard.writeText(shareUrl)
        message.success('已生成 7 天分享链接并复制到剪贴板')
      } catch {
        message.success(`分享链接：${shareUrl}`)
      }
    } else {
      message.success('文件分享链接已创建')
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建分享链接失败')
  }
}

function openCreateModal(kind: 'file' | 'dir', dirOverride?: string) {
  createKind.value = kind
  createTargetDir.value = (dirOverride || activeDir.value || basePath.value).replace(/\/$/, '')
  createName.value = ''
  createModalOpen.value = true
}

async function confirmCreate() {
  const name = createName.value.trim()
  if (!name) return
  const dir = createTargetDir.value.replace(/\/$/, '')
  const targetPath = dir ? `${dir}/${name}` : name
  try {
    if (createKind.value === 'dir') {
      await aiPlatformApi.mkdirPersonalDir({ server_id: props.serverId, path: targetPath })
    } else {
      await aiPlatformApi.writePersonalFile({ server_id: props.serverId, path: targetPath, content: '' })
    }
    createModalOpen.value = false
    message.success(createKind.value === 'dir' ? '目录已创建' : '文件已创建')
    await loadRoot()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建失败')
  }
}

function openRenameModal(entry: FileEntry) {
  renameTarget.value = entry
  renameNewPath.value = entry.path
  renameModalOpen.value = true
}

async function confirmRename() {
  if (!renameTarget.value) return
  const nextPath = renameNewPath.value.trim()
  if (!nextPath || nextPath === renameTarget.value.path) {
    renameModalOpen.value = false
    return
  }
  const finalPath = nextPath.includes('/')
    ? nextPath
    : `${renameTarget.value.path.split('/').slice(0, -1).join('/')}/${nextPath}`
  try {
    await aiPlatformApi.renamePersonalFile({
      server_id: props.serverId,
      path: renameTarget.value.path,
      new_path: finalPath,
    })
    renameModalOpen.value = false
    message.success('已重命名 / 移动')
    await loadRoot()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '操作失败')
  }
}

function openCopyModal(entry: FileEntry) {
  copyTarget.value = entry
  const parent = entry.path.split('/').slice(0, -1).join('/')
  const dot = entry.name.lastIndexOf('.')
  const copyName = !entry.is_dir && dot > 0
    ? `${entry.name.slice(0, dot)}_copy${entry.name.slice(dot)}`
    : `${entry.name}_copy`
  copyNewPath.value = parent ? `${parent}/${copyName}` : copyName
  copyModalOpen.value = true
}

async function confirmCopy() {
  if (!copyTarget.value) return
  const nextPath = copyNewPath.value.trim()
  if (!nextPath || nextPath === copyTarget.value.path) {
    copyModalOpen.value = false
    return
  }
  try {
    await aiPlatformApi.copyPersonalFile({
      server_id: props.serverId,
      path: copyTarget.value.path,
      new_path: nextPath,
    })
    copyModalOpen.value = false
    message.success('已复制')
    await loadRoot()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '复制失败')
  }
}

function confirmDelete(entry: FileEntry) {
  Modal.confirm({
    title: `确认删除「${entry.name}」？`,
    content: entry.is_dir ? '将删除该目录及其内容，操作不可恢复。' : '删除后不可恢复。',
    okType: 'danger',
    onOk: async () => {
      try {
        await aiPlatformApi.deletePersonalFile({ server_id: props.serverId, path: entry.path })
        message.success('已删除')
        await loadRoot()
      } catch (e: any) {
        message.error(e?.response?.data?.detail || '删除失败')
      }
    },
  })
}

function formatSize(size?: number): string {
  if (size == null) return ''
  if (size < 1024) return `${size}B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)}K`
  return `${(size / 1024 / 1024).toFixed(1)}M`
}

function handleInsertPath(entry: FileEntry) {
  emit('insert-path', {
    name: entry.name,
    path: entry.path,
    is_dir: entry.is_dir,
    is_symlink: entry.is_symlink,
    size: entry.size,
    mtime: entry.mtime,
  })
}

function handleInsertEditingPath() {
  if (!editingPath.value) return
  const parts = editingPath.value.split('/')
  handleInsertPath({
    name: parts[parts.length - 1] || editingPath.value,
    path: editingPath.value,
    is_dir: false,
  })
  editorOpen.value = false
}

async function copyAbsPath(entry: FileEntry) {
  try {
    await navigator.clipboard.writeText(entry.path)
    message.success('已复制路径')
  } catch {
    message.info(entry.path)
  }
}

function onRowDragStart(e: DragEvent, entry: FileEntry) {
  if (!e.dataTransfer) return
  e.dataTransfer.effectAllowed = 'copy'
  e.dataTransfer.setData(
    'application/x-novadev-host-path',
    JSON.stringify({
      name: entry.name,
      path: entry.path,
      is_dir: entry.is_dir,
      size: entry.size,
    })
  )
  e.dataTransfer.setData('text/plain', entry.path)
}

function switchScope(mode: 'work' | 'home') {
  if (scopeMode.value === mode) return
  scopeMode.value = mode
  expandedDirs.value = {}
  childrenMap.value = {}
  loadRoot()
}

function runCtxAction(fn: (node: TreeNode) => void) {
  const node = ctxMenu.value.node
  closeContextMenu()
  if (node) fn(node)
}

function onWindowKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape') closeContextMenu()
}

onMounted(() => {
  window.addEventListener('click', closeContextMenu)
  window.addEventListener('keydown', onWindowKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('click', closeContextMenu)
  window.removeEventListener('keydown', onWindowKeydown)
})

watch(
  () => [props.serverId, props.rootPath, props.homeDir],
  () => {
    scopeMode.value = 'work'
    expandedDirs.value = {}
    childrenMap.value = {}
    loadRoot()
  },
  { immediate: true }
)

defineExpose({ reload: loadRoot })
</script>

<template>
  <div class="host-file-tree">
    <div class="tree-toolbar">
      <div v-if="canSwitchScope" class="scope-switch">
        <button
          type="button"
          class="scope-pill"
          :class="{ active: scopeMode === 'work' }"
          :title="props.rootPath"
          @click="switchScope('work')"
        >
          工作目录
        </button>
        <button
          type="button"
          class="scope-pill"
          :class="{ active: scopeMode === 'home' }"
          :title="props.homeDir"
          @click="switchScope('home')"
        >
          个人目录 (~)
        </button>
      </div>
      <div class="toolbar-top-row">
        <div class="upload-target" :title="displayRootPath">
          <span>{{ displayRootPath }}</span>
        </div>
        <div class="toolbar-btns">
          <a-tooltip title="刷新">
            <a-button size="small" :loading="loadingRoot" @click="loadRoot">
              <template #icon><ReloadOutlined /></template>
            </a-button>
          </a-tooltip>
          <a-tooltip :title="`上传文件到 ${displayUploadTarget}`">
            <a-button size="small" :loading="uploading" @click="triggerUpload">
              <template #icon><UploadOutlined /></template>
              上传
            </a-button>
          </a-tooltip>
          <a-tooltip title="新建文件">
            <a-button size="small" @click="openCreateModal('file')">
              <template #icon><FileAddOutlined /></template>
            </a-button>
          </a-tooltip>
          <a-tooltip title="新建文件夹">
            <a-button size="small" @click="openCreateModal('dir')">
              <template #icon><FolderAddOutlined /></template>
            </a-button>
          </a-tooltip>
          <a-tooltip :title="showHidden ? '隐藏点文件' : '显示隐藏文件'">
            <a-button size="small" @click="showHidden = !showHidden">
              <template #icon>
                <EyeOutlined v-if="showHidden" />
                <EyeInvisibleOutlined v-else />
              </template>
            </a-button>
          </a-tooltip>
        </div>
      </div>
      <input ref="fileInputRef" type="file" multiple style="display: none" @change="onFileInputChange" />
    </div>

    <div class="tree-search">
      <a-input v-model:value="searchText" size="small" allow-clear placeholder="筛选文件..." />
      <div class="tree-meta-row">
        <span>{{ flatNodes.length }} 个项目</span>
        <span v-if="enableInsert" class="insert-hint">右键 / 拖拽 / ↵ 插入路径</span>
      </div>
    </div>

    <div class="tree-list" @scroll="closeContextMenu">
      <a-spin :spinning="loadingRoot">
        <div v-if="!flatNodes.length && !loadingRoot" class="tree-empty">当前目录为空</div>
        <div
          v-for="node in flatNodes"
          :key="node.path"
          class="tree-row"
          :class="{ active: activeDir === node.path || ctxMenu.node?.path === node.path }"
          :style="{ paddingLeft: `${6 + node.depth * 14}px` }"
          :draggable="!!enableInsert"
          @dragstart="onRowDragStart($event, node)"
          @click="node.is_dir ? toggleDir(node) : openFile(node)"
          @contextmenu="onRowContextMenu($event, node)"
        >
          <span class="row-caret">
            <template v-if="node.is_dir">
              <CaretDownOutlined v-if="node.expanded" />
              <CaretRightOutlined v-else />
            </template>
          </span>
          <span v-if="node.is_dir" class="row-icon dir">
            <FolderOpenOutlined v-if="node.expanded" />
            <FolderOutlined v-else />
          </span>
          <span v-else class="file-badge" :class="getFileBadge(node.name).cls">
            {{ getFileBadge(node.name).label }}
          </span>
          <span class="row-name" :class="{ 'is-dir': node.is_dir }" :title="node.path">{{ node.name }}</span>
          <span v-if="!node.is_dir && node.size != null" class="row-size">{{ formatSize(node.size) }}</span>
          <span class="row-actions" @click.stop>
            <a-tooltip v-if="enableInsert" :title="effectiveInsertLabel">
              <button type="button" class="row-btn insert-action" @click="handleInsertPath(node)">
                <EnterOutlined />
              </button>
            </a-tooltip>
            <a-tooltip title="更多操作（右键也可打开）">
              <button type="button" class="row-btn" @click="onRowMoreClick($event, node)">
                <EllipsisOutlined />
              </button>
            </a-tooltip>
          </span>
        </div>
      </a-spin>
    </div>

    <!-- 原生风格右键 / 更多上下文菜单 -->
    <Teleport to="body">
      <div
        v-if="ctxMenu.open && ctxMenu.node"
        class="file-ctx-menu"
        :style="{ left: `${ctxMenu.x}px`, top: `${ctxMenu.y}px` }"
        @click.stop
        @contextmenu.prevent
      >
        <button
          v-if="enableInsert"
          type="button"
          class="ctx-item primary"
          @click="runCtxAction((n) => handleInsertPath(n))"
        >
          <EnterOutlined />
          <span>{{ effectiveInsertLabel }}</span>
        </button>
        <button type="button" class="ctx-item" @click="runCtxAction((n) => copyAbsPath(n))">
          <CopyOutlined />
          <span>复制路径</span>
        </button>

        <div class="ctx-divider" />

        <template v-if="!ctxMenu.node.is_dir">
          <button type="button" class="ctx-item" @click="runCtxAction((n) => openFile(n))">
            <FileTextOutlined />
            <span>打开 / 编辑</span>
          </button>
          <button type="button" class="ctx-item" @click="runCtxAction((n) => downloadFile(n))">
            <DownloadOutlined />
            <span>下载</span>
          </button>
          <button type="button" class="ctx-item" @click="runCtxAction((n) => quickShareFile(n))">
            <LinkOutlined />
            <span>生成分享链接</span>
          </button>
        </template>
        <template v-else>
          <button type="button" class="ctx-item" @click="runCtxAction((n) => toggleDir(n))">
            <FolderOpenOutlined />
            <span>{{ ctxMenu.node.expanded ? '折叠目录' : '展开目录' }}</span>
          </button>
          <button type="button" class="ctx-item" @click="runCtxAction((n) => openCreateModal('file', n.path))">
            <FileAddOutlined />
            <span>在此新建文件...</span>
          </button>
          <button type="button" class="ctx-item" @click="runCtxAction((n) => openCreateModal('dir', n.path))">
            <FolderAddOutlined />
            <span>在此新建文件夹...</span>
          </button>
        </template>

        <div class="ctx-divider" />

        <button type="button" class="ctx-item" @click="runCtxAction((n) => openRenameModal(n))">
          <EditOutlined />
          <span>重命名 / 移动...</span>
        </button>
        <button type="button" class="ctx-item" @click="runCtxAction((n) => openCopyModal(n))">
          <ScissorOutlined />
          <span>复制到...</span>
        </button>

        <div class="ctx-divider" />

        <button type="button" class="ctx-item danger" @click="runCtxAction((n) => confirmDelete(n))">
          <DeleteOutlined />
          <span>删除</span>
        </button>
      </div>
    </Teleport>

    <!-- 文件查看/编辑弹窗 -->
    <a-modal v-model:open="editorOpen" :title="editingPath" width="780px">
      <a-spin :spinning="editorLoading">
        <a-textarea
          v-model:value="editingContent"
          :rows="20"
          style="font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px"
        />
      </a-spin>
      <template #footer>
        <div style="display: flex; justify-content: space-between; align-items: center; gap: 8px">
          <a-button v-if="enableInsert" type="default" @click="handleInsertEditingPath">
            <template #icon><EnterOutlined /></template>
            {{ effectiveInsertLabel }}
          </a-button>
          <span v-else />
          <a-space>
            <a-button @click="editorOpen = false">取消</a-button>
            <a-button type="primary" :loading="editorSaving" @click="saveFile">保存文件</a-button>
          </a-space>
        </div>
      </template>
    </a-modal>

    <!-- 新建弹窗 -->
    <a-modal
      v-model:open="createModalOpen"
      :title="createKind === 'dir' ? '新建文件夹' : '新建文件'"
      @ok="confirmCreate"
    >
      <div style="margin-bottom: 8px; font-size: 12px; color: rgba(255, 255, 255, 0.55)">
        目标目录：<code>{{ createTargetDir }}</code>
      </div>
      <a-input
        v-model:value="createName"
        :placeholder="createKind === 'dir' ? '例如：scripts' : '例如：test.py'"
        @pressEnter="confirmCreate"
      />
    </a-modal>

    <!-- 重命名 / 移动弹窗 -->
    <a-modal v-model:open="renameModalOpen" title="重命名 / 移动到" @ok="confirmRename">
      <div style="margin-bottom: 8px; font-size: 12px; color: rgba(255, 255, 255, 0.55)">
        可修改末尾文件名（重命名）或完整路径（移动到其他目录）：
      </div>
      <a-input v-model:value="renameNewPath" @pressEnter="confirmRename" />
    </a-modal>

    <!-- 复制到弹窗 -->
    <a-modal v-model:open="copyModalOpen" title="复制到" @ok="confirmCopy">
      <div style="margin-bottom: 8px; font-size: 12px; color: rgba(255, 255, 255, 0.55)">
        输入目标路径：
      </div>
      <a-input v-model:value="copyNewPath" @pressEnter="confirmCopy" />
    </a-modal>
  </div>
</template>

<style scoped>
.host-file-tree {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  color: rgba(255, 255, 255, 0.85);
}
.tree-toolbar {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-bottom: 8px;
  border-bottom: 1px solid #303030;
}
.scope-switch {
  display: inline-flex;
  gap: 4px;
  padding: 2px;
  background: #141414;
  border: 1px solid #303030;
  border-radius: 6px;
}
.scope-pill {
  flex: 1;
  border: none;
  background: transparent;
  color: rgba(255, 255, 255, 0.58);
  font-size: 11.5px;
  padding: 3px 8px;
  border-radius: 4px;
  cursor: pointer;
  transition: all 0.15s;
}
.scope-pill:hover {
  color: rgba(255, 255, 255, 0.88);
}
.scope-pill.active {
  background: #177ddc;
  color: #fff;
}
.toolbar-top-row {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.upload-target {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.62);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.upload-target span {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.toolbar-btns {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}
.tree-search {
  padding: 8px 0 6px;
}
.tree-meta-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 5px;
  font-size: 11px;
  color: rgba(255, 255, 255, 0.42);
}
.insert-hint {
  color: rgba(255, 255, 255, 0.48);
}
.tree-list {
  flex: 1;
  overflow-y: auto;
  min-height: 0;
}
.tree-empty {
  text-align: center;
  color: rgba(255, 255, 255, 0.35);
  padding: 24px 8px;
  font-size: 12px;
}
.tree-row {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px 6px;
  border-radius: 5px;
  cursor: pointer;
  font-size: 12.5px;
  line-height: 20px;
  user-select: none;
}
.tree-row:hover {
  background: #262626;
}
.tree-row.active {
  background: #111b26;
}
.row-caret {
  width: 12px;
  font-size: 10px;
  color: rgba(255, 255, 255, 0.45);
  display: inline-flex;
  justify-content: center;
  flex-shrink: 0;
}
.row-icon {
  color: rgba(255, 255, 255, 0.55);
  flex-shrink: 0;
}
.row-icon.dir {
  color: #8c959f;
}
.file-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 28px;
  height: 16px;
  padding: 0 4px;
  border-radius: 3px;
  font-size: 9.5px;
  font-weight: 600;
  letter-spacing: 0.2px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  flex-shrink: 0;
  border: 1px solid transparent;
}
.file-badge.b-muted {
  background: rgba(255, 255, 255, 0.08);
  color: rgba(255, 255, 255, 0.58);
}
.file-badge.b-json {
  background: rgba(217, 130, 43, 0.18);
  color: #f0a756;
  border-color: rgba(217, 130, 43, 0.3);
}
.file-badge.b-blue {
  background: rgba(56, 139, 253, 0.16);
  color: #6cb6ff;
  border-color: rgba(56, 139, 253, 0.28);
}
.file-badge.b-py {
  background: rgba(63, 185, 80, 0.16);
  color: #6dd37f;
  border-color: rgba(63, 185, 80, 0.28);
}
.file-badge.b-green {
  background: rgba(46, 160, 67, 0.18);
  color: #56d364;
  border-color: rgba(46, 160, 67, 0.3);
}
.file-badge.b-purple {
  background: rgba(163, 113, 247, 0.18);
  color: #c297ff;
  border-color: rgba(163, 113, 247, 0.3);
}
.file-badge.b-cyan {
  background: rgba(57, 197, 207, 0.18);
  color: #56d4dd;
  border-color: rgba(57, 197, 207, 0.3);
}
.file-badge.b-red {
  background: rgba(248, 81, 73, 0.18);
  color: #ff7b72;
  border-color: rgba(248, 81, 73, 0.3);
}
.row-name {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.row-name.is-dir {
  font-weight: 500;
  color: rgba(255, 255, 255, 0.92);
}
.row-size {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.38);
  flex-shrink: 0;
}
.row-actions {
  display: none;
  align-items: center;
  gap: 2px;
  flex-shrink: 0;
}
.tree-row:hover .row-actions {
  display: inline-flex;
}
.tree-row:hover .row-size {
  display: none;
}
.row-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 20px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: rgba(255, 255, 255, 0.68);
  cursor: pointer;
  padding: 0;
  font-size: 12px;
}
.row-btn:hover {
  background: rgba(255, 255, 255, 0.12);
  color: #fff;
}
.row-btn.insert-action {
  color: #52c41a;
}
.row-btn.insert-action:hover {
  background: rgba(82, 196, 26, 0.18);
  color: #73d13d;
}
</style>

<style>
.file-ctx-menu {
  position: fixed;
  z-index: 3200;
  min-width: 196px;
  padding: 6px;
  border-radius: 10px;
  background: #1f2228;
  border: 1px solid rgba(255, 255, 255, 0.12);
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55);
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.file-ctx-menu .ctx-item {
  display: flex;
  align-items: center;
  gap: 9px;
  width: 100%;
  padding: 7px 10px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: rgba(255, 255, 255, 0.88);
  font-size: 13px;
  text-align: left;
  cursor: pointer;
  transition: background 0.12s, color 0.12s;
}
.file-ctx-menu .ctx-item:hover {
  background: rgba(255, 255, 255, 0.09);
  color: #fff;
}
.file-ctx-menu .ctx-item.primary {
  color: #73d13d;
  font-weight: 500;
}
.file-ctx-menu .ctx-item.primary:hover {
  background: rgba(82, 196, 26, 0.16);
  color: #95de64;
}
.file-ctx-menu .ctx-item.danger {
  color: #ff7875;
}
.file-ctx-menu .ctx-item.danger:hover {
  background: rgba(255, 77, 79, 0.16);
  color: #ff9c9a;
}
.file-ctx-menu .ctx-divider {
  height: 1px;
  margin: 4px 4px;
  background: rgba(255, 255, 255, 0.09);
}
</style>
