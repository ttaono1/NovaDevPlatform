<script setup lang="ts">
/**
 * 统一文件空间（`/ai/files`）
 * - 我的文件：自适应宽表浏览（复选框/名称/大小/修改时间/排序）+ 按需展开右侧同屏预览/在线编辑/图片预览 + 批量移动/复制/删除 + 新标签独立打开
 * - 部门共享：按部门共享与浏览团队文件，支持在线预览、下载与一键取消共享
 * - 我的分享：个人外链分享管理（有效期/访问次数/一键复制链接/撤销），持链免登录即可访问
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import { marked } from 'marked'
import {
  FolderOutlined,
  FileOutlined,
  FileTextOutlined,
  PictureOutlined,
  CodeOutlined,
  FolderAddOutlined,
  FileAddOutlined,
  UploadOutlined,
  DownloadOutlined,
  EditOutlined,
  DeleteOutlined,
  SaveOutlined,
  ReloadOutlined,
  ShareAltOutlined,
  TeamOutlined,
  LinkOutlined,
  CopyOutlined,
  EyeOutlined,
  EyeInvisibleOutlined,
  ExportOutlined,
  SearchOutlined,
  DownOutlined,
  EllipsisOutlined,
  CloseOutlined,
  FullscreenOutlined,
  FullscreenExitOutlined,
  SwapOutlined,
  ArrowUpOutlined,
  ArrowDownOutlined,
} from '@ant-design/icons-vue'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'

type ViewTab = 'mine' | 'department' | 'shares'
type SortField = 'name' | 'size' | 'mtime'
type SortOrder = 'asc' | 'desc'

const route = useRoute()

const activeTab = ref<ViewTab>('mine')
const servers = ref<any[]>([])
const selectedServerId = ref('')
const homeDir = ref('')
const currentDir = ref('')
const entries = ref<any[]>([])
const loading = ref(false)
const searchKw = ref('')
const showHidden = ref(false)

// 排序与多选状态
const sortField = ref<SortField>('name')
const sortOrder = ref<SortOrder>('asc')
const selectedPaths = ref<string[]>([])

// 右侧同屏预览/在线编辑状态（默认折叠，点击文件自动展开）
const editingPath = ref('')
const editingEntry = ref<any | null>(null)
const editingContent = ref('')
const originalContent = ref('')
const saving = ref(false)
const loadingPreview = ref(false)
const mdPreviewMode = ref(false)
const previewMaximized = ref(false)
const imagePreviewUrl = ref('')

// 部门共享 & 我的分享状态
const departments = ref<any[]>([])
const selectedDeptId = ref<string>('all')
const deptShares = ref<any[]>([])
const myShares = ref<any[]>([])
const shareFilterType = ref<'all' | 'link' | 'department'>('all')
const loadingShares = ref(false)

// 共享文件右侧只读预览
const previewShared = ref<any | null>(null)
const previewSharedContent = ref('')
const loadingSharedPreview = ref(false)

// 基础弹窗
const mkdirModal = ref(false)
const newDirName = ref('')
const newFileModal = ref(false)
const newFileName = ref('')
const renameModal = ref(false)
const renameTarget = ref<any>(null)
const renameNewName = ref('')

// 移动 / 复制弹窗（支持单文件与批量）
const transferModalOpen = ref(false)
const transferMode = ref<'move' | 'copy'>('move')
const transferTargets = ref<any[]>([])
const transferDestDir = ref('')
const transferSingleName = ref('')
const transferSubDirs = ref<any[]>([])
const transferLoadingDirs = ref(false)
const transferSubmitting = ref(false)

// 分享到部门 / 生成链接弹窗
const shareModalOpen = ref(false)
const shareModalMode = ref<'department' | 'link'>('link')
const shareTargetFile = ref<{ path: string; name: string; size: number } | null>(null)
const shareForm = ref({
  group_id: '' as string,
  expires_days: 7,
  description: '',
})
const createdShareResult = ref<any | null>(null)
const submittingShare = ref(false)

const activeServer = computed(() => servers.value.find((s) => s.server_id === selectedServerId.value) || null)
const hasPreviewOpen = computed(() => Boolean(editingPath.value))
const isPreviewImage = computed(() => Boolean(editingPath.value && isImageFile(editingPath.value)))
const isDirty = computed(
  () => Boolean(editingPath.value && !isPreviewImage.value && editingContent.value !== originalContent.value)
)
const isEditingMarkdown = computed(() => {
  const n = editingPath.value.toLowerCase()
  return n.endsWith('.md') || n.endsWith('.markdown')
})
const renderedEditMd = computed(() => {
  try {
    return marked.parse(editingContent.value || '', { breaks: true, async: false }) as string
  } catch {
    return editingContent.value
  }
})
const renderedSharedMd = computed(() => {
  try {
    return marked.parse(previewSharedContent.value || '', { breaks: true, async: false }) as string
  } catch {
    return previewSharedContent.value
  }
})

const breadcrumbs = computed(() => {
  if (!currentDir.value) return []
  const home = homeDir.value.replace(/\/$/, '')
  const cur = currentDir.value.replace(/\/$/, '')
  const list: Array<{ label: string; path: string }> = [{ label: '~', path: home }]
  if (home && cur.startsWith(home + '/')) {
    const rel = cur.slice(home.length + 1).split('/').filter(Boolean)
    let acc = home
    for (const seg of rel) {
      acc += '/' + seg
      list.push({ label: seg, path: acc })
    }
  }
  return list
})

const filteredEntries = computed(() => {
  const kw = searchKw.value.trim().toLowerCase()
  const dirFactor = sortOrder.value === 'asc' ? 1 : -1
  return entries.value
    .filter((e) => {
      if (!showHidden.value && String(e.name || '').startsWith('.')) return false
      if (kw && !String(e.name || '').toLowerCase().includes(kw)) return false
      return true
    })
    .sort((a, b) => {
      if (a.is_dir !== b.is_dir) return a.is_dir ? -1 : 1
      if (sortField.value === 'size') {
        const diff = (Number(a.size || 0) - Number(b.size || 0)) * dirFactor
        if (diff !== 0) return diff
      } else if (sortField.value === 'mtime') {
        const diff = (Number(a.mtime || 0) - Number(b.mtime || 0)) * dirFactor
        if (diff !== 0) return diff
      }
      return String(a.name || '').localeCompare(String(b.name || ''), 'zh-CN', { numeric: true }) * dirFactor
    })
})

const selectedSet = computed(() => new Set(selectedPaths.value))
const selectedEntries = computed(() => entries.value.filter((e) => selectedSet.value.has(e.path)))
const allVisibleSelected = computed(
  () => filteredEntries.value.length > 0 && filteredEntries.value.every((e) => selectedSet.value.has(e.path))
)
const someVisibleSelected = computed(
  () => !allVisibleSelected.value && filteredEntries.value.some((e) => selectedSet.value.has(e.path))
)

const filteredDeptShares = computed(() => {
  const kw = searchKw.value.trim().toLowerCase()
  return deptShares.value.filter((s) => {
    if (selectedDeptId.value !== 'all') {
      if (selectedDeptId.value === 'company' && s.group_id) return false
      if (selectedDeptId.value !== 'company' && s.group_id !== selectedDeptId.value) return false
    }
    if (
      kw &&
      !String(s.file_name || '').toLowerCase().includes(kw) &&
      !String(s.owner_name || '').toLowerCase().includes(kw) &&
      !String(s.description || '').toLowerCase().includes(kw)
    ) {
      return false
    }
    return true
  })
})

const filteredMyShares = computed(() => {
  const kw = searchKw.value.trim().toLowerCase()
  return myShares.value.filter((s) => {
    if (shareFilterType.value !== 'all' && s.share_type !== shareFilterType.value) return false
    if (kw && !String(s.file_name || '').toLowerCase().includes(kw)) return false
    return true
  })
})

function isCodeFile(name: string): boolean {
  return /\.(py|ts|tsx|js|jsx|vue|go|rs|java|c|cpp|h|sh|zsh|bash|sql|json|yaml|yml|toml|html|css|scss|xml|ini|conf|env|log)$/i.test(
    name
  )
}

function isImageFile(name: string): boolean {
  return /\.(png|jpg|jpeg|gif|webp|svg|bmp|ico)$/i.test(name)
}

function formatSize(bytes?: number | null): string {
  const n = Number(bytes || 0)
  if (!n) return '0 B'
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(2)} MB`
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`
}

function formatDate(iso?: string | null): string {
  if (!iso) return '永不过期'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function formatMtime(epochSec?: number | null): string {
  if (!epochSec) return '-'
  const d = new Date(Number(epochSec) * 1000)
  if (Number.isNaN(d.getTime())) return '-'
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function toDisplayPath(fullPath: string): string {
  const home = homeDir.value.replace(/\/$/, '')
  if (home && fullPath === home) return '~'
  if (home && fullPath.startsWith(home + '/')) return '~' + fullPath.slice(home.length)
  return fullPath
}

function toggleSort(field: SortField) {
  if (sortField.value === field) {
    sortOrder.value = sortOrder.value === 'asc' ? 'desc' : 'asc'
  } else {
    sortField.value = field
    sortOrder.value = field === 'mtime' || field === 'size' ? 'desc' : 'asc'
  }
}

function toggleSelectAll(checked: boolean) {
  if (checked) {
    selectedPaths.value = filteredEntries.value.map((e) => e.path)
  } else {
    selectedPaths.value = []
  }
}

function toggleSelectRow(path: string, checked: boolean) {
  if (checked) {
    if (!selectedPaths.value.includes(path)) {
      selectedPaths.value = [...selectedPaths.value, path]
    }
  } else {
    selectedPaths.value = selectedPaths.value.filter((p) => p !== path)
  }
}

function revokeImagePreview() {
  if (imagePreviewUrl.value) {
    URL.revokeObjectURL(imagePreviewUrl.value)
    imagePreviewUrl.value = ''
  }
}

function closePreview(force = false) {
  if (!force && isDirty.value) {
    Modal.confirm({
      title: '放弃未保存的修改？',
      content: '当前文件有尚未保存的改动，关闭预览将丢失这些修改。',
      okText: '放弃并关闭',
      okType: 'danger',
      cancelText: '继续编辑',
      onOk: () => closePreview(true),
    })
    return
  }
  revokeImagePreview()
  editingPath.value = ''
  editingEntry.value = null
  editingContent.value = ''
  originalContent.value = ''
  previewMaximized.value = false
}

async function copyText(val: string, label = '链接') {
  try {
    await navigator.clipboard.writeText(val)
    message.success(`已复制${label}`)
  } catch {
    const ta = document.createElement('textarea')
    ta.value = val
    document.body.appendChild(ta)
    ta.select()
    document.execCommand('copy')
    document.body.removeChild(ta)
    message.success(`已复制${label}`)
  }
}

async function init() {
  const [srvs, depts]: any = await Promise.all([
    aiPlatformApi.listMyServers().catch(() => []),
    aiPlatformApi.listShareableDepartments().catch(() => []),
  ])
  servers.value = Array.isArray(srvs) ? srvs : []
  departments.value = Array.isArray(depts) ? depts : []

  const qServer = typeof route.query.server === 'string' ? route.query.server : ''
  const qDir = typeof route.query.dir === 'string' ? route.query.dir : ''
  const qOpen = typeof route.query.open === 'string' ? route.query.open : ''
  const qMax = route.query.max === '1'

  if (servers.value.length > 0) {
    const matched = qServer ? servers.value.find((s) => s.server_id === qServer) : null
    const targetSrv = matched || servers.value.find((s) => s.online) || servers.value[0]
    selectedServerId.value = targetSrv.server_id
    homeDir.value = targetSrv.home_dir || ''
    const startDir = qDir || targetSrv.default_work_dir || homeDir.value
    await loadDir(startDir)

    if (qOpen) {
      const found = entries.value.find((e) => e.path === qOpen)
      await openEntry(
        found || {
          path: qOpen,
          name: qOpen.split('/').pop() || 'file',
          is_dir: false,
          size: 0,
        }
      )
      if (qMax && editingPath.value) {
        previewMaximized.value = true
      }
    }
  }
  await loadSharesData()
}

async function loadSharesData() {
  loadingShares.value = true
  try {
    const [dList, mList]: any = await Promise.all([
      aiPlatformApi.listDepartmentSharedFiles().catch(() => []),
      aiPlatformApi.listMyFileShares().catch(() => []),
    ])
    deptShares.value = Array.isArray(dList) ? dList : []
    myShares.value = Array.isArray(mList) ? mList : []
  } finally {
    loadingShares.value = false
  }
}

async function onServerChange() {
  const srv = servers.value.find((s) => s.server_id === selectedServerId.value)
  homeDir.value = srv?.home_dir || ''
  selectedPaths.value = []
  closePreview(true)
  await loadDir(srv?.default_work_dir || homeDir.value)
}

async function loadDir(path: string) {
  if (!selectedServerId.value) return
  loading.value = true
  try {
    const res: any = await aiPlatformApi.listPersonalFiles(selectedServerId.value, path)
    currentDir.value = res.path || path
    entries.value = res.entries || []
    selectedPaths.value = []
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '读取目录失败')
  } finally {
    loading.value = false
  }
}

async function openEntry(entry: any) {
  if (entry.is_dir) {
    await loadDir(entry.path)
    return
  }
  if (isDirty.value && editingPath.value !== entry.path) {
    Modal.confirm({
      title: '切换文件前确认',
      content: '当前正在编辑的文件还有未保存的修改，切换后将丢失这些改动。',
      okText: '放弃并切换',
      okType: 'danger',
      cancelText: '留在这里',
      onOk: () => doOpenFile(entry),
    })
    return
  }
  await doOpenFile(entry)
}

async function doOpenFile(entry: any) {
  loadingPreview.value = true
  revokeImagePreview()
  try {
    if (isImageFile(entry.name || entry.path)) {
      const blob: any = await aiPlatformApi.downloadPersonalFile(selectedServerId.value, entry.path)
      imagePreviewUrl.value = URL.createObjectURL(new Blob([blob]))
      editingPath.value = entry.path
      editingEntry.value = entry
      editingContent.value = ''
      originalContent.value = ''
      return
    }
    const res: any = await aiPlatformApi.readPersonalFile(selectedServerId.value, entry.path)
    editingPath.value = res.path || entry.path
    editingEntry.value = entry
    editingContent.value = res.content || ''
    originalContent.value = editingContent.value
    mdPreviewMode.value = Boolean(entry.name?.toLowerCase().endsWith('.md'))
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '读取文件失败（二进制文件请直接下载）')
  } finally {
    loadingPreview.value = false
  }
}

function openFileInNewTab(entry: { path: string; name?: string }) {
  const parentDir = entry.path.split('/').slice(0, -1).join('/') || currentDir.value
  const params = new URLSearchParams({
    server: selectedServerId.value,
    dir: parentDir,
    open: entry.path,
    max: '1',
  })
  const url = `${window.location.origin}${route.path}?${params.toString()}`
  window.open(url, '_blank')
}

async function saveFile() {
  if (!editingPath.value || isPreviewImage.value) return
  saving.value = true
  try {
    await aiPlatformApi.writePersonalFile({
      server_id: selectedServerId.value,
      path: editingPath.value,
      content: editingContent.value,
    })
    originalContent.value = editingContent.value
    message.success('文件已保存')
    await loadDir(currentDir.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '保存失败')
  } finally {
    saving.value = false
  }
}

async function handleMkdir() {
  const name = newDirName.value.trim()
  if (!name) return
  try {
    await aiPlatformApi.mkdirPersonalDir({
      server_id: selectedServerId.value,
      path: `${currentDir.value.replace(/\/$/, '')}/${name}`,
    })
    mkdirModal.value = false
    newDirName.value = ''
    message.success('目录已创建')
    await loadDir(currentDir.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '创建目录失败')
  }
}

async function handleNewFile() {
  const name = newFileName.value.trim()
  if (!name) return
  const fullPath = `${currentDir.value.replace(/\/$/, '')}/${name}`
  try {
    await aiPlatformApi.writePersonalFile({
      server_id: selectedServerId.value,
      path: fullPath,
      content: '',
    })
    newFileModal.value = false
    newFileName.value = ''
    editingPath.value = fullPath
    editingEntry.value = { path: fullPath, name, is_dir: false, size: 0 }
    editingContent.value = ''
    originalContent.value = ''
    mdPreviewMode.value = false
    message.success('文件已新建')
    await loadDir(currentDir.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '新建文件失败')
  }
}

function openRename(entry: any) {
  renameTarget.value = entry
  renameNewName.value = entry.name
  renameModal.value = true
}

async function handleRename() {
  if (!renameTarget.value || !renameNewName.value.trim()) return
  const parentDir = renameTarget.value.path.split('/').slice(0, -1).join('/')
  const newPath = `${parentDir}/${renameNewName.value.trim()}`
  try {
    await aiPlatformApi.renamePersonalFile({
      server_id: selectedServerId.value,
      path: renameTarget.value.path,
      new_path: newPath,
    })
    renameModal.value = false
    if (editingPath.value === renameTarget.value.path) {
      editingPath.value = newPath
      if (editingEntry.value) {
        editingEntry.value = { ...editingEntry.value, path: newPath, name: renameNewName.value.trim() }
      }
    }
    message.success('重命名成功')
    await loadDir(currentDir.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '重命名失败')
  }
}

function confirmDeleteOne(entry: any) {
  Modal.confirm({
    title: `确认删除${entry.is_dir ? '目录' : '文件'}？`,
    content: `确定永久删除「${entry.name}」吗？${entry.is_dir ? '该目录及其下所有文件将被清空，' : ''}删除后无法恢复。`,
    okText: '确认删除',
    okType: 'danger',
    cancelText: '取消',
    onOk: async () => {
      try {
        await aiPlatformApi.deletePersonalFile({
          server_id: selectedServerId.value,
          path: entry.path,
        })
        if (editingPath.value === entry.path) {
          closePreview(true)
        }
        message.success(`已删除「${entry.name}」`)
        await loadDir(currentDir.value)
      } catch (e: any) {
        message.error(e?.response?.data?.detail || e?.message || '删除失败')
      }
    },
  })
}

function confirmBatchDelete() {
  const targets = selectedEntries.value
  if (!targets.length) return
  const previewNames = targets
    .slice(0, 4)
    .map((t) => t.name)
    .join('、')
  const suffix = targets.length > 4 ? ` 等共 ${targets.length} 项` : ''
  Modal.confirm({
    title: `确认批量删除 ${targets.length} 项？`,
    content: `即将永久删除：${previewNames}${suffix}。删除后无法恢复。`,
    okText: '确认删除',
    okType: 'danger',
    cancelText: '取消',
    onOk: async () => {
      let ok = 0
      let fail = 0
      for (const item of targets) {
        try {
          await aiPlatformApi.deletePersonalFile({
            server_id: selectedServerId.value,
            path: item.path,
          })
          if (editingPath.value === item.path) closePreview(true)
          ok++
        } catch {
          fail++
        }
      }
      if (fail === 0) {
        message.success(`已批量删除 ${ok} 项`)
      } else {
        message.warning(`删除完成：成功 ${ok} 项，失败 ${fail} 项`)
      }
      await loadDir(currentDir.value)
    },
  })
}

async function loadTransferSubDirs(dirPath: string) {
  if (!selectedServerId.value || !dirPath) return
  transferLoadingDirs.value = true
  try {
    const res: any = await aiPlatformApi.listPersonalFiles(selectedServerId.value, dirPath)
    transferDestDir.value = res.path || dirPath
    transferSubDirs.value = (res.entries || []).filter((e: any) => e.is_dir && !String(e.name || '').startsWith('.'))
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '读取目标目录失败')
  } finally {
    transferLoadingDirs.value = false
  }
}

function openTransferModal(items: any[], mode: 'move' | 'copy') {
  if (!items.length) return
  transferTargets.value = items
  transferMode.value = mode
  transferDestDir.value = currentDir.value || homeDir.value
  if (items.length === 1) {
    const baseName = items[0].name || ''
    transferSingleName.value = mode === 'copy' ? makeCopyName(baseName) : baseName
  } else {
    transferSingleName.value = ''
  }
  transferModalOpen.value = true
  loadTransferSubDirs(transferDestDir.value)
}

function makeCopyName(name: string): string {
  const dot = name.lastIndexOf('.')
  if (dot > 0) {
    return `${name.slice(0, dot)}_copy${name.slice(dot)}`
  }
  return `${name}_copy`
}

function goTransferParent() {
  const home = homeDir.value.replace(/\/$/, '')
  const cur = transferDestDir.value.replace(/\/$/, '')
  if (!cur || cur === home) return
  const parent = cur.split('/').slice(0, -1).join('/')
  if (home && parent.length < home.length) {
    loadTransferSubDirs(home)
  } else {
    loadTransferSubDirs(parent || home)
  }
}

async function handleSubmitTransfer() {
  const destBase = transferDestDir.value.trim().replace(/\/$/, '')
  if (!destBase || !transferTargets.value.length) {
    message.warning('请选择目标目录')
    return
  }
  transferSubmitting.value = true
  let ok = 0
  let fail = 0
  let lastErr = ''
  try {
    for (const item of transferTargets.value) {
      const targetName =
        transferTargets.value.length === 1 && transferSingleName.value.trim()
          ? transferSingleName.value.trim()
          : item.name
      const newPath = `${destBase}/${targetName}`
      try {
        if (transferMode.value === 'move') {
          await aiPlatformApi.renamePersonalFile({
            server_id: selectedServerId.value,
            path: item.path,
            new_path: newPath,
          })
          if (editingPath.value === item.path) {
            editingPath.value = newPath
            if (editingEntry.value) {
              editingEntry.value = { ...editingEntry.value, path: newPath, name: targetName }
            }
          }
        } else {
          await aiPlatformApi.copyPersonalFile({
            server_id: selectedServerId.value,
            path: item.path,
            new_path: newPath,
          })
        }
        ok++
      } catch (e: any) {
        fail++
        lastErr = e?.response?.data?.detail || e?.message || '操作失败'
      }
    }
    const verb = transferMode.value === 'move' ? '移动' : '复制'
    if (fail === 0) {
      message.success(`已${verb} ${ok} 项`)
      transferModalOpen.value = false
    } else if (ok > 0) {
      message.warning(`${verb}部分完成：成功 ${ok} 项，失败 ${fail} 项（${lastErr}）`)
      transferModalOpen.value = false
    } else {
      message.error(`${verb}失败：${lastErr}`)
    }
    await loadDir(currentDir.value)
  } finally {
    transferSubmitting.value = false
  }
}

async function handleDownload(entry: any) {
  try {
    const blob: any = await aiPlatformApi.downloadPersonalFile(selectedServerId.value, entry.path)
    const url = URL.createObjectURL(new Blob([blob]))
    const a = document.createElement('a')
    a.href = url
    a.download = entry.name
    a.click()
    URL.revokeObjectURL(url)
  } catch (e: any) {
    message.error(e?.message || '下载失败')
  }
}

async function handleUpload(info: any) {
  const file = (info.file?.originFileObj || info.file) as File
  if (!(file instanceof Blob) || !selectedServerId.value) return false
  try {
    await aiPlatformApi.uploadPersonalFile(selectedServerId.value, currentDir.value, file)
    message.success(`已上传：${file.name}`)
    await loadDir(currentDir.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '上传失败')
  }
  return false
}

function openShareModal(entry: { path: string; name: string; size?: number }, mode: 'department' | 'link') {
  shareTargetFile.value = { path: entry.path, name: entry.name, size: Number(entry.size || 0) }
  shareModalMode.value = mode
  createdShareResult.value = null
  const myDept = departments.value.find((d) => d.is_member)
  shareForm.value = {
    group_id: mode === 'department' ? (myDept?.id || '') : '',
    expires_days: mode === 'link' ? 7 : 0,
    description: '',
  }
  shareModalOpen.value = true
}

async function handleSubmitShare() {
  if (!shareTargetFile.value || !selectedServerId.value) return
  submittingShare.value = true
  try {
    const res: any = await aiPlatformApi.createFileShare({
      server_id: selectedServerId.value,
      file_path: shareTargetFile.value.path,
      file_name: shareTargetFile.value.name,
      file_size: shareTargetFile.value.size,
      share_type: shareModalMode.value,
      group_id: shareModalMode.value === 'department' ? (shareForm.value.group_id || null) : null,
      expires_days: shareForm.value.expires_days,
      description: shareForm.value.description,
    })
    createdShareResult.value = res
    await loadSharesData()
    if (shareModalMode.value === 'department') {
      message.success('已共享到部门空间')
      shareModalOpen.value = false
    } else {
      message.success('分享链接已生成')
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '创建分享失败')
  } finally {
    submittingShare.value = false
  }
}

async function openSharedPreview(share: any) {
  previewShared.value = share
  previewSharedContent.value = ''
  if (share.preview_kind !== 'text') return
  loadingSharedPreview.value = true
  try {
    const res: any = await aiPlatformApi.readSharedFile(share.id)
    previewSharedContent.value = res.content || ''
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '预览失败')
  } finally {
    loadingSharedPreview.value = false
  }
}

async function downloadDeptShared(share: any) {
  try {
    const blob: any = await aiPlatformApi.downloadSharedFile(share.id)
    const url = URL.createObjectURL(new Blob([blob]))
    const a = document.createElement('a')
    a.href = url
    a.download = share.file_name
    a.click()
    URL.revokeObjectURL(url)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '下载失败')
  }
}

function confirmRevokeShare(share: any) {
  Modal.confirm({
    title: '撤销共享',
    content: `确定撤销「${share.file_name}」的${share.share_type === 'link' ? '外链分享' : '部门共享'}吗？撤销后他人将无法继续访问。`,
    okText: '撤销',
    okType: 'danger',
    cancelText: '取消',
    onOk: async () => {
      await aiPlatformApi.revokeFileShare(share.id)
      if (previewShared.value?.id === share.id) previewShared.value = null
      message.success('已撤销共享')
      await loadSharesData()
    },
  })
}

function openShareUrlInNewTab(url: string) {
  window.open(url, '_blank')
}

onMounted(init)
onBeforeUnmount(revokeImagePreview)
</script>

<template>
  <div class="file-space">
    <!-- 左侧导航栏 -->
    <div class="fs-sidebar">
      <div class="fs-brand">文件空间</div>
      <div class="fs-nav">
        <button class="fs-nav-item" :class="{ active: activeTab === 'mine' }" @click="activeTab = 'mine'">
          <FolderOutlined />
          <span>我的文件</span>
          <span class="nav-dot" :class="{ online: activeServer?.online }" />
        </button>
        <button
          class="fs-nav-item"
          :class="{ active: activeTab === 'department' }"
          @click="() => { activeTab = 'department'; loadSharesData() }"
        >
          <TeamOutlined />
          <span>部门共享</span>
          <span v-if="deptShares.length" class="nav-badge">{{ deptShares.length }}</span>
        </button>
        <button
          class="fs-nav-item"
          :class="{ active: activeTab === 'shares' }"
          @click="() => { activeTab = 'shares'; loadSharesData() }"
        >
          <LinkOutlined />
          <span>我的分享</span>
          <span v-if="myShares.length" class="nav-badge">{{ myShares.length }}</span>
        </button>
      </div>

      <!-- 部门快捷筛选 -->
      <div v-if="activeTab === 'department'" class="fs-dept-list">
        <div class="fs-section-title">按部门筛选</div>
        <button
          class="fs-dept-item"
          :class="{ active: selectedDeptId === 'all' }"
          @click="selectedDeptId = 'all'"
        >
          全部可见
        </button>
        <button
          class="fs-dept-item"
          :class="{ active: selectedDeptId === 'company' }"
          @click="selectedDeptId = 'company'"
        >
          全员共享
        </button>
        <button
          v-for="d in departments"
          :key="d.id"
          class="fs-dept-item"
          :class="{ active: selectedDeptId === d.id }"
          @click="selectedDeptId = d.id"
        >
          <span class="dept-name">{{ d.name }}</span>
          <a-tag v-if="d.is_member" color="green" size="small" style="margin: 0">本部门</a-tag>
        </button>
      </div>

      <div class="fs-sidebar-foot">
        <div class="foot-note">个人隔离目录 · 0700 权限</div>
        <div class="foot-sub">宽表管理 · 同屏编辑 · 部门与外链分享</div>
      </div>
    </div>

    <!-- 右侧主工作区 -->
    <div class="fs-main">
      <!-- 顶部工具栏 -->
      <div class="fs-topbar">
        <div class="fs-topbar-left">
          <template v-if="activeTab === 'mine'">
            <a-select
              v-model:value="selectedServerId"
              size="small"
              style="width: 215px"
              placeholder="选择执行服务器"
              @change="onServerChange"
            >
              <a-select-option v-for="s in servers" :key="s.server_id" :value="s.server_id">
                {{ s.server_name || s.name }} ({{ s.online ? '在线' : '离线' }})
              </a-select-option>
            </a-select>
          </template>
          <template v-else-if="activeTab === 'department'">
            <span class="topbar-title"><TeamOutlined /> 部门共享文件</span>
          </template>
          <template v-else>
            <span class="topbar-title"><LinkOutlined /> 我发起的外链与部门共享</span>
            <a-segmented
              v-model:value="shareFilterType"
              size="small"
              :options="[
                { label: '全部', value: 'all' },
                { label: '外链分享', value: 'link' },
                { label: '部门共享', value: 'department' },
              ]"
            />
          </template>
          <a-input
            v-model:value="searchKw"
            size="small"
            allow-clear
            placeholder="搜索文件名、说明..."
            style="width: 220px"
          >
            <template #prefix><SearchOutlined style="color: rgba(255,255,255,0.35)" /></template>
          </a-input>
        </div>

        <div class="fs-topbar-right">
          <template v-if="activeTab === 'mine'">
            <a-button size="small" @click="mkdirModal = true"><FolderAddOutlined /> 新建目录</a-button>
            <a-button size="small" @click="newFileModal = true"><FileAddOutlined /> 新建文件</a-button>
            <a-upload :show-upload-list="false" :before-upload="() => false" @change="handleUpload">
              <a-button type="primary" size="small"><UploadOutlined /> 上传文件</a-button>
            </a-upload>
            <a-tooltip :title="showHidden ? '当前显示隐藏文件，点击隐藏' : '显示隐藏文件（以 . 开头）'">
              <a-button size="small" :type="showHidden ? 'dashed' : 'default'" @click="showHidden = !showHidden">
                <EyeOutlined v-if="showHidden" />
                <EyeInvisibleOutlined v-else />
              </a-button>
            </a-tooltip>
            <a-tooltip title="刷新当前目录">
              <a-button size="small" @click="loadDir(currentDir)"><ReloadOutlined /></a-button>
            </a-tooltip>
          </template>
          <template v-else>
            <a-button size="small" @click="loadSharesData"><ReloadOutlined /> 刷新</a-button>
          </template>
        </div>
      </div>

      <!-- 视图 1：我的文件 -->
      <template v-if="activeTab === 'mine'">
        <!-- 面包屑栏 -->
        <div class="fs-breadcrumb">
          <div class="bc-trail">
            <template v-for="(b, bi) in breadcrumbs" :key="b.path">
              <span v-if="bi > 0" class="bc-sep">/</span>
              <button
                class="bc-btn"
                :class="{ current: bi === breadcrumbs.length - 1 }"
                @click="loadDir(b.path)"
              >
                {{ b.label }}
              </button>
            </template>
          </div>
          <div class="bc-meta">
            <a-tooltip title="复制当前目录绝对路径">
              <button class="bc-copy" @click="copyText(currentDir, '目录路径')">
                <CopyOutlined />
              </button>
            </a-tooltip>
            <span class="bc-count">{{ filteredEntries.length }} 项</span>
          </div>
        </div>

        <!-- 多选批量操作条 -->
        <div v-if="selectedPaths.length > 0" class="fs-batch-bar">
          <span class="batch-count">已选择 <strong>{{ selectedPaths.length }}</strong> 项</span>
          <a-space size="small">
            <a-button size="small" @click="openTransferModal(selectedEntries, 'move')">
              <SwapOutlined /> 移动到…
            </a-button>
            <a-button size="small" @click="openTransferModal(selectedEntries, 'copy')">
              <CopyOutlined /> 复制到…
            </a-button>
            <a-button size="small" danger @click="confirmBatchDelete">
              <DeleteOutlined /> 批量删除
            </a-button>
            <a-button size="small" type="text" style="color: rgba(255,255,255,0.65)" @click="selectedPaths = []">
              取消选择
            </a-button>
          </a-space>
        </div>

        <!-- 主内容区：默认全宽表；点击文件时展开右侧预览/编辑面板 -->
        <div class="fs-split" :class="{ 'has-preview': hasPreviewOpen, 'preview-max': previewMaximized }">
          <div v-show="!previewMaximized" class="fs-table-pane">
            <!-- 表格列头 -->
            <div class="ft-header" :class="{ compact: hasPreviewOpen }">
              <div class="ft-col ft-check">
                <a-checkbox
                  :checked="allVisibleSelected"
                  :indeterminate="someVisibleSelected"
                  @change="(e: any) => toggleSelectAll(e.target.checked)"
                />
              </div>
              <button class="ft-col ft-name sortable" @click="toggleSort('name')">
                <span>名称</span>
                <ArrowUpOutlined v-if="sortField === 'name' && sortOrder === 'asc'" class="sort-ic" />
                <ArrowDownOutlined v-else-if="sortField === 'name' && sortOrder === 'desc'" class="sort-ic" />
              </button>
              <button class="ft-col ft-size sortable" @click="toggleSort('size')">
                <span>大小</span>
                <ArrowUpOutlined v-if="sortField === 'size' && sortOrder === 'asc'" class="sort-ic" />
                <ArrowDownOutlined v-else-if="sortField === 'size' && sortOrder === 'desc'" class="sort-ic" />
              </button>
              <button v-if="!hasPreviewOpen" class="ft-col ft-mtime sortable" @click="toggleSort('mtime')">
                <span>修改时间</span>
                <ArrowUpOutlined v-if="sortField === 'mtime' && sortOrder === 'asc'" class="sort-ic" />
                <ArrowDownOutlined v-else-if="sortField === 'mtime' && sortOrder === 'desc'" class="sort-ic" />
              </button>
              <div class="ft-col ft-ops">操作</div>
            </div>

            <!-- 表格主体 -->
            <div class="ft-body">
              <div v-if="loading" class="pane-center"><a-spin /></div>
              <div v-else-if="!filteredEntries.length" class="pane-center">
                <a-empty description="当前目录为空，可点击右上角上传或新建文件" />
              </div>
              <div v-else class="ft-rows">
                <div
                  v-for="item in filteredEntries"
                  :key="item.path"
                  class="ft-row"
                  :class="{
                    active: editingPath === item.path,
                    selected: selectedSet.has(item.path),
                    compact: hasPreviewOpen,
                  }"
                  @click="openEntry(item)"
                >
                  <div class="ft-col ft-check" @click.stop>
                    <a-checkbox
                      :checked="selectedSet.has(item.path)"
                      @change="(e: any) => toggleSelectRow(item.path, e.target.checked)"
                    />
                  </div>

                  <div class="ft-col ft-name">
                    <FolderOutlined v-if="item.is_dir" class="fi-icon dir" />
                    <PictureOutlined v-else-if="isImageFile(item.name)" class="fi-icon img" />
                    <CodeOutlined v-else-if="isCodeFile(item.name)" class="fi-icon code" />
                    <FileTextOutlined v-else class="fi-icon file" />
                    <span class="ft-filename" :class="{ 'is-dir': item.is_dir }" :title="item.name">
                      {{ item.name }}
                    </span>
                    <span v-if="item.is_symlink" class="sym-pill">软链</span>
                  </div>

                  <div class="ft-col ft-size">
                    {{ item.is_dir ? '目录' : formatSize(item.size) }}
                  </div>

                  <div v-if="!hasPreviewOpen" class="ft-col ft-mtime">
                    {{ formatMtime(item.mtime) }}
                  </div>

                  <!-- 单行克制操作栏 -->
                  <div class="ft-col ft-ops" @click.stop>
                    <template v-if="!hasPreviewOpen">
                      <template v-if="!item.is_dir">
                        <button class="row-btn" @click="openEntry(item)">查看</button>
                        <button class="row-btn" @click="handleDownload(item)">下载</button>
                        <a-dropdown :trigger="['click']" placement="bottomRight">
                          <button class="row-btn">分享 <DownOutlined class="btn-caret" /></button>
                          <template #overlay>
                            <a-menu>
                              <a-menu-item @click="openShareModal(item, 'department')">
                                <TeamOutlined /> 共享到部门空间
                              </a-menu-item>
                              <a-menu-item @click="openShareModal(item, 'link')">
                                <LinkOutlined /> 生成免登录外链
                              </a-menu-item>
                            </a-menu>
                          </template>
                        </a-dropdown>
                      </template>
                      <template v-else>
                        <button class="row-btn" @click="openEntry(item)">进入</button>
                      </template>
                    </template>

                    <a-dropdown :trigger="['click']" placement="bottomRight">
                      <button class="row-btn icon-only" title="更多操作">
                        <EllipsisOutlined />
                      </button>
                      <template #overlay>
                        <a-menu>
                          <template v-if="!item.is_dir">
                            <a-menu-item v-if="hasPreviewOpen" @click="handleDownload(item)">
                              <DownloadOutlined /> 下载文件
                            </a-menu-item>
                            <a-menu-item @click="openFileInNewTab(item)">
                              <ExportOutlined /> 新标签全屏打开
                            </a-menu-item>
                            <a-menu-item v-if="hasPreviewOpen" @click="openShareModal(item, 'department')">
                              <TeamOutlined /> 共享到部门
                            </a-menu-item>
                            <a-menu-item v-if="hasPreviewOpen" @click="openShareModal(item, 'link')">
                              <LinkOutlined /> 生成外链分享
                            </a-menu-item>
                            <a-menu-divider />
                          </template>
                          <a-menu-item @click="openTransferModal([item], 'move')">
                            <SwapOutlined /> 移动到…
                          </a-menu-item>
                          <a-menu-item @click="openTransferModal([item], 'copy')">
                            <CopyOutlined /> 复制到…
                          </a-menu-item>
                          <a-menu-item @click="openRename(item)">
                            <EditOutlined /> 重命名
                          </a-menu-item>
                          <a-menu-item @click="copyText(item.path, '文件路径')">
                            <CopyOutlined /> 复制绝对路径
                          </a-menu-item>
                          <a-menu-divider />
                          <a-menu-item danger @click="confirmDeleteOne(item)">
                            <DeleteOutlined /> 删除
                          </a-menu-item>
                        </a-menu>
                      </template>
                    </a-dropdown>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <!-- 按需展开的右侧同屏预览 / 在线编辑区 -->
          <div v-if="hasPreviewOpen" class="fs-preview-pane">
            <div class="editor-bar">
              <div class="editor-path" :title="editingPath">
                <PictureOutlined v-if="isPreviewImage" style="color: #a371f7" />
                <CodeOutlined v-else-if="isCodeFile(editingPath)" style="color: #58a6ff" />
                <FileTextOutlined v-else style="color: rgba(255,255,255,0.65)" />
                <span class="ep-name">{{ editingPath.split('/').pop() }}</span>
                <span v-if="isDirty" class="dirty-dot" title="有未保存修改">●</span>
                <span v-if="editingEntry?.size" class="ep-meta">{{ formatSize(editingEntry.size) }}</span>
              </div>

              <a-space size="small">
                <a-segmented
                  v-if="isEditingMarkdown"
                  v-model:value="mdPreviewMode"
                  size="small"
                  :options="[
                    { label: '预览', value: true },
                    { label: '编辑', value: false },
                  ]"
                />
                <a-dropdown :trigger="['click']" placement="bottomRight">
                  <a-button size="small">
                    <ShareAltOutlined /> 分享 <DownOutlined style="font-size: 10px" />
                  </a-button>
                  <template #overlay>
                    <a-menu>
                      <a-menu-item
                        @click="
                          openShareModal(
                            {
                              path: editingPath,
                              name: editingPath.split('/').pop() || 'file',
                              size: editingEntry?.size || 0,
                            },
                            'department'
                          )
                        "
                      >
                        <TeamOutlined /> 共享到部门
                      </a-menu-item>
                      <a-menu-item
                        @click="
                          openShareModal(
                            {
                              path: editingPath,
                              name: editingPath.split('/').pop() || 'file',
                              size: editingEntry?.size || 0,
                            },
                            'link'
                          )
                        "
                      >
                        <LinkOutlined /> 生成外链链接
                      </a-menu-item>
                    </a-menu>
                  </template>
                </a-dropdown>
                <a-tooltip title="下载文件">
                  <a-button
                    size="small"
                    @click="handleDownload({ path: editingPath, name: editingPath.split('/').pop() || 'file' })"
                  >
                    <DownloadOutlined />
                  </a-button>
                </a-tooltip>
                <a-tooltip title="在新标签页全屏打开">
                  <a-button size="small" @click="openFileInNewTab({ path: editingPath })">
                    <ExportOutlined />
                  </a-button>
                </a-tooltip>
                <a-button
                  v-if="!isPreviewImage"
                  type="primary"
                  size="small"
                  :loading="saving"
                  :disabled="!isDirty"
                  @click="saveFile"
                >
                  <SaveOutlined /> 保存
                </a-button>
                <a-tooltip :title="previewMaximized ? '恢复分栏视图' : '全屏查看'">
                  <a-button size="small" @click="previewMaximized = !previewMaximized">
                    <FullscreenExitOutlined v-if="previewMaximized" />
                    <FullscreenOutlined v-else />
                  </a-button>
                </a-tooltip>
                <a-tooltip title="关闭预览（回到全宽列表）">
                  <a-button size="small" @click="closePreview(false)">
                    <CloseOutlined />
                  </a-button>
                </a-tooltip>
              </a-space>
            </div>

            <div v-if="loadingPreview" class="pane-center"><a-spin /></div>
            <div v-else-if="isPreviewImage" class="img-preview-box">
              <img :src="imagePreviewUrl" :alt="editingPath" class="preview-img" />
            </div>
            <div v-else-if="isEditingMarkdown && mdPreviewMode" class="md-preview-box" v-html="renderedEditMd" />
            <textarea
              v-else
              v-model="editingContent"
              class="code-editor"
              spellcheck="false"
              @keydown.ctrl.s.prevent="saveFile"
              @keydown.meta.s.prevent="saveFile"
            />
          </div>
        </div>
      </template>

      <!-- 视图 2：部门共享 -->
      <template v-else-if="activeTab === 'department'">
        <div class="fs-split has-preview">
          <div class="fs-list-pane">
            <div v-if="loadingShares" class="pane-center"><a-spin /></div>
            <div v-else-if="!filteredDeptShares.length" class="pane-center">
              <a-empty description="当前部门暂无共享文件，可在「我的文件」中点击分享共享给部门" />
            </div>
            <div v-else class="share-cards">
              <div
                v-for="s in filteredDeptShares"
                :key="s.id"
                class="share-card"
                :class="{ active: previewShared?.id === s.id }"
                @click="openSharedPreview(s)"
              >
                <div class="sc-top">
                  <div class="sc-name">
                    <FileOutlined style="color: #58a6ff; margin-right: 6px" />
                    <span>{{ s.file_name }}</span>
                  </div>
                  <a-tag color="cyan" size="small">{{ s.group_name || '全员共享' }}</a-tag>
                </div>
                <div v-if="s.description" class="sc-desc">{{ s.description }}</div>
                <div class="sc-meta">
                  <span>分享人：{{ s.owner_name }}</span>
                  <span>·</span>
                  <span>{{ formatSize(s.file_size) }}</span>
                  <span>·</span>
                  <span>{{ s.access_count }} 次查看</span>
                </div>
                <div class="sc-actions" @click.stop>
                  <a-button size="small" type="link" @click="openSharedPreview(s)"><EyeOutlined /> 预览</a-button>
                  <a-button size="small" type="link" @click="downloadDeptShared(s)"><DownloadOutlined /> 下载</a-button>
                  <a-button size="small" type="link" danger @click="confirmRevokeShare(s)">撤销</a-button>
                </div>
              </div>
            </div>
          </div>

          <div class="fs-preview-pane">
            <div v-if="!previewShared" class="pane-center">
              <a-empty description="选择左侧部门共享文件即可在线预览或下载" />
            </div>
            <template v-else>
              <div class="editor-bar">
                <div class="editor-path">{{ previewShared.file_name }}</div>
                <a-space size="small">
                  <a-tag color="cyan">{{ previewShared.group_name || '全员共享' }}</a-tag>
                  <a-button type="primary" size="small" @click="downloadDeptShared(previewShared)">
                    <DownloadOutlined /> 下载文件
                  </a-button>
                </a-space>
              </div>
              <div v-if="loadingSharedPreview" class="pane-center"><a-spin /></div>
              <div
                v-else-if="previewShared.file_name?.toLowerCase().endsWith('.md')"
                class="md-preview-box"
                v-html="renderedSharedMd"
              />
              <pre v-else-if="previewShared.preview_kind === 'text'" class="readonly-pre">{{ previewSharedContent }}</pre>
              <div v-else class="pane-center">
                <a-empty description="该文件格式请直接点击右上角「下载文件」查看" />
              </div>
            </template>
          </div>
        </div>
      </template>

      <!-- 视图 3：我的分享（外链管理） -->
      <template v-else>
        <div class="my-shares-pane">
          <div v-if="loadingShares" class="pane-center"><a-spin /></div>
          <div v-else-if="!filteredMyShares.length" class="pane-center">
            <a-empty description="您还没有创建分享记录，请在「我的文件」中点击分享生成链接或共享给部门" />
          </div>
          <div v-else class="my-share-list">
            <div v-for="s in filteredMyShares" :key="s.id" class="my-share-row">
              <div class="msr-left">
                <div class="msr-title">
                  <a-tag :color="s.share_type === 'link' ? 'green' : 'cyan'" size="small">
                    {{ s.share_type === 'link' ? '外链分享' : `部门：${s.group_name || '全员'}` }}
                  </a-tag>
                  <strong>{{ s.file_name }}</strong>
                  <a-tag v-if="s.expired" color="red" size="small">已过期</a-tag>
                </div>
                <div class="msr-sub">
                  <span>路径：{{ s.file_path }}</span>
                  <span>·</span>
                  <span>{{ s.access_count }} 次访问</span>
                  <span>·</span>
                  <span>有效期：{{ formatDate(s.expires_at) }}</span>
                </div>
                <div v-if="s.share_url" class="msr-link-line">
                  <code>{{ s.share_url }}</code>
                </div>
              </div>
              <div class="msr-actions">
                <template v-if="s.share_url">
                  <a-button size="small" type="primary" @click="copyText(s.share_url, '分享链接')">
                    <CopyOutlined /> 复制链接
                  </a-button>
                  <a-button size="small" @click="openShareUrlInNewTab(s.share_url)">
                    <ExportOutlined /> 打开
                  </a-button>
                </template>
                <a-button size="small" danger @click="confirmRevokeShare(s)">撤销</a-button>
              </div>
            </div>
          </div>
        </div>
      </template>
    </div>

    <!-- 新建目录/文件/重命名弹窗 -->
    <a-modal v-model:open="mkdirModal" title="新建目录" ok-text="创建" cancel-text="取消" @ok="handleMkdir">
      <a-input v-model:value="newDirName" placeholder="输入目录名称" @press-enter="handleMkdir" />
    </a-modal>
    <a-modal v-model:open="newFileModal" title="新建文件" ok-text="创建" cancel-text="取消" @ok="handleNewFile">
      <a-input v-model:value="newFileName" placeholder="输入文件名，如 report.md / check.py" @press-enter="handleNewFile" />
    </a-modal>
    <a-modal v-model:open="renameModal" title="重命名" ok-text="保存" cancel-text="取消" @ok="handleRename">
      <a-input v-model:value="renameNewName" @press-enter="handleRename" />
    </a-modal>

    <!-- 移动 / 复制弹窗 -->
    <a-modal
      v-model:open="transferModalOpen"
      :title="`${transferMode === 'move' ? '移动' : '复制'}（${transferTargets.length} 项）`"
      :ok-text="transferMode === 'move' ? '确认移动' : '确认复制'"
      cancel-text="取消"
      :confirm-loading="transferSubmitting"
      width="540px"
      @ok="handleSubmitTransfer"
    >
      <div class="transfer-mode-row">
        <a-segmented
          v-model:value="transferMode"
          :options="[
            { label: '移动到目标目录', value: 'move' },
            { label: '复制到目标目录', value: 'copy' },
          ]"
          @change="
            () => {
              if (transferTargets.length === 1) {
                transferSingleName =
                  transferMode === 'copy' ? makeCopyName(transferTargets[0].name) : transferTargets[0].name
              }
            }
          "
        />
      </div>

      <div class="transfer-src-summary">
        待操作：
        <span v-if="transferTargets.length === 1">
          <strong>{{ transferTargets[0].name }}</strong>
        </span>
        <span v-else>
          <strong>{{ transferTargets.length }} 项</strong>（{{ transferTargets.slice(0, 3).map((t) => t.name).join('、')
          }}{{ transferTargets.length > 3 ? '…' : '' }}）
        </span>
      </div>

      <a-form layout="vertical" style="margin-top: 12px">
        <a-form-item label="目标目录（可在下方点击进入子目录）">
          <div class="transfer-dir-input">
            <a-input v-model:value="transferDestDir" placeholder="输入目标目录绝对路径" />
            <a-button size="small" @click="loadTransferSubDirs(homeDir)">~ 主目录</a-button>
            <a-button size="small" :disabled="transferDestDir === homeDir" @click="goTransferParent">上一级</a-button>
          </div>
          <div class="transfer-dir-hint">当前位置：{{ toDisplayPath(transferDestDir) }}</div>
          <div class="transfer-dir-picker">
            <div v-if="transferLoadingDirs" class="picker-empty"><a-spin size="small" /></div>
            <div v-else-if="!transferSubDirs.length" class="picker-empty">该目录下无子目录</div>
            <button
              v-for="d in transferSubDirs"
              :key="d.path"
              type="button"
              class="picker-dir-chip"
              @click="loadTransferSubDirs(d.path)"
            >
              <FolderOutlined style="color: #e3b341" />
              <span>{{ d.name }}</span>
            </button>
          </div>
        </a-form-item>

        <a-form-item v-if="transferTargets.length === 1" label="目标名称">
          <a-input v-model:value="transferSingleName" placeholder="保留原名或输入新名称" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 共享到部门 / 生成外链分享弹窗 -->
    <a-modal
      v-model:open="shareModalOpen"
      :title="shareModalMode === 'department' ? '共享文件给部门' : '生成个人文件分享链接'"
      :footer="createdShareResult && shareModalMode === 'link' ? null : undefined"
      ok-text="确认生成"
      cancel-text="取消"
      :confirm-loading="submittingShare"
      @ok="handleSubmitShare"
    >
      <div v-if="shareTargetFile" class="share-target-box">
        <FileOutlined style="color: #58a6ff" />
        <span>{{ shareTargetFile.name }}</span>
      </div>

      <template v-if="createdShareResult && shareModalMode === 'link'">
        <a-alert
          type="success"
          show-icon
          message="分享链接已生成，持链接者可直接预览与下载该文件"
          style="margin-bottom: 12px"
        />
        <div class="generated-link-box">
          <code>{{ createdShareResult.share_url }}</code>
        </div>
        <a-space style="margin-top: 12px">
          <a-button type="primary" @click="copyText(createdShareResult.share_url, '分享链接')">
            <CopyOutlined /> 一键复制链接
          </a-button>
          <a-button @click="openShareUrlInNewTab(createdShareResult.share_url)">
            <ExportOutlined /> 新窗口打开预览
          </a-button>
          <a-button @click="shareModalOpen = false">完成</a-button>
        </a-space>
      </template>

      <a-form v-else layout="vertical" style="margin-top: 12px">
        <a-form-item v-if="shareModalMode === 'department'" label="目标部门">
          <a-select v-model:value="shareForm.group_id" placeholder="选择要共享的部门（留空为全员共享）" allow-clear>
            <a-select-option value="">全员共享（租户内所有成员可见）</a-select-option>
            <a-select-option v-for="d in departments" :key="d.id" :value="d.id">
              {{ d.name }} {{ d.is_member ? '（我所在部门）' : '' }}
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="有效期">
          <a-segmented
            v-model:value="shareForm.expires_days"
            :options="[
              { label: '1 天', value: 1 },
              { label: '7 天', value: 7 },
              { label: '30 天', value: 30 },
              { label: '永不过期', value: 0 },
            ]"
          />
        </a-form-item>
        <a-form-item label="备注说明（可选）">
          <a-input v-model:value="shareForm.description" placeholder="例如：本周回归测试报告 / 接口联调脚本" />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style scoped>
.file-space {
  display: flex;
  height: calc(100vh - 104px);
  background: #141414;
  color: rgba(255, 255, 255, 0.88);
  border: 1px solid #2a2c32;
  border-radius: 10px;
  overflow: hidden;
}
.fs-sidebar {
  width: 216px;
  background: #18191d;
  border-right: 1px solid #2a2c32;
  display: flex;
  flex-direction: column;
  padding: 14px 10px;
  flex-shrink: 0;
}
.fs-brand {
  font-size: 14px;
  font-weight: 600;
  color: #fff;
  padding: 0 8px 12px;
}
.fs-nav {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.fs-nav-item {
  display: flex;
  align-items: center;
  gap: 9px;
  width: 100%;
  padding: 9px 10px;
  border-radius: 8px;
  border: 1px solid transparent;
  background: transparent;
  color: rgba(255, 255, 255, 0.72);
  font-size: 13px;
  cursor: pointer;
  transition: all 0.15s;
}
.fs-nav-item:hover {
  background: #22242b;
  color: #fff;
}
.fs-nav-item.active {
  background: rgba(56, 139, 253, 0.14);
  border-color: rgba(56, 139, 253, 0.4);
  color: #fff;
  font-weight: 500;
}
.nav-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #666;
  margin-left: auto;
}
.nav-dot.online {
  background: #52c41a;
}
.nav-badge {
  margin-left: auto;
  font-size: 11px;
  padding: 0 7px;
  border-radius: 10px;
  background: #2b2e36;
  color: rgba(255, 255, 255, 0.78);
}
.fs-dept-list {
  margin-top: 16px;
  padding-top: 12px;
  border-top: 1px solid #26282e;
  flex: 1;
  overflow-y: auto;
}
.fs-section-title {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.42);
  padding: 0 8px 6px;
}
.fs-dept-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  padding: 7px 10px;
  border-radius: 6px;
  border: none;
  background: transparent;
  color: rgba(255, 255, 255, 0.68);
  font-size: 12.5px;
  cursor: pointer;
  margin-bottom: 2px;
}
.fs-dept-item:hover {
  background: #22242b;
  color: #fff;
}
.fs-dept-item.active {
  background: #262a33;
  color: #58a6ff;
  font-weight: 500;
}
.dept-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.fs-sidebar-foot {
  margin-top: auto;
  padding: 10px 8px 2px;
  border-top: 1px solid #26282e;
}
.foot-note {
  font-size: 11.5px;
  color: #56d364;
}
.foot-sub {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.4);
  margin-top: 2px;
}
.fs-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.fs-topbar {
  padding: 10px 14px;
  border-bottom: 1px solid #26282e;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  background: #16171b;
}
.fs-topbar-left,
.fs-topbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.topbar-title {
  font-size: 14px;
  font-weight: 600;
  color: #fff;
  margin-right: 6px;
}

/* 面包屑栏 */
.fs-breadcrumb {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 14px;
  background: #111317;
  border-bottom: 1px solid #24262c;
  font-size: 12.5px;
}
.bc-trail {
  display: flex;
  align-items: center;
  gap: 4px;
  overflow-x: auto;
  min-width: 0;
}
.bc-btn {
  border: none;
  background: transparent;
  color: rgba(255, 255, 255, 0.68);
  padding: 2px 7px;
  border-radius: 5px;
  cursor: pointer;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  white-space: nowrap;
}
.bc-btn:hover {
  background: #23262e;
  color: #fff;
}
.bc-btn.current {
  color: #e6edf3;
  font-weight: 500;
}
.bc-sep {
  color: rgba(255, 255, 255, 0.28);
}
.bc-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
}
.bc-copy {
  border: none;
  background: transparent;
  color: rgba(255, 255, 255, 0.45);
  cursor: pointer;
  padding: 2px 5px;
  border-radius: 4px;
}
.bc-copy:hover {
  color: #fff;
  background: rgba(255, 255, 255, 0.08);
}
.bc-count {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.45);
}

/* 批量操作条 */
.fs-batch-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 7px 14px;
  background: rgba(56, 139, 253, 0.12);
  border-bottom: 1px solid rgba(56, 139, 253, 0.35);
  font-size: 12.5px;
}
.batch-count {
  color: #cfe4ff;
}

/* 自适应分栏布局：默认全宽表，打开文件时平滑切换为 38% / 62% */
.fs-split {
  flex: 1;
  display: flex;
  overflow: hidden;
  min-height: 0;
}
.fs-table-pane {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #121317;
}
.fs-split.has-preview .fs-table-pane {
  flex: 0 0 38%;
  min-width: 310px;
  max-width: 520px;
  border-right: 1px solid #26282e;
}
.fs-list-pane {
  width: 42%;
  min-width: 310px;
  border-right: 1px solid #26282e;
  overflow-y: auto;
  padding: 8px;
}
.fs-preview-pane {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #0f1115;
}
.pane-center {
  margin: auto;
  padding: 40px 20px;
}

/* 表格头与行（全宽模式 / 紧凑分栏模式） */
.ft-header {
  display: grid;
  grid-template-columns: 36px minmax(220px, 1fr) 96px 144px 236px;
  align-items: center;
  padding: 8px 14px;
  background: #17191e;
  border-bottom: 1px solid #262932;
  font-size: 12px;
  font-weight: 500;
  color: rgba(255, 255, 255, 0.56);
  user-select: none;
  flex-shrink: 0;
}
.ft-header.compact {
  grid-template-columns: 32px minmax(140px, 1fr) 76px 38px;
  padding: 7px 10px;
}
.ft-body {
  flex: 1;
  overflow-y: auto;
  min-height: 0;
}
.ft-rows {
  display: flex;
  flex-direction: column;
}
.ft-row {
  display: grid;
  grid-template-columns: 36px minmax(220px, 1fr) 96px 144px 236px;
  align-items: center;
  padding: 9px 14px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.05);
  cursor: pointer;
  transition: background 0.12s;
}
.ft-row.compact {
  grid-template-columns: 32px minmax(140px, 1fr) 76px 38px;
  padding: 8px 10px;
}
.ft-row:hover {
  background: #1b1e25;
}
.ft-row.selected {
  background: rgba(56, 139, 253, 0.08);
}
.ft-row.active {
  background: rgba(56, 139, 253, 0.15);
  box-shadow: inset 3px 0 0 #388bfd;
}
.ft-col {
  min-width: 0;
  display: flex;
  align-items: center;
}
.ft-col.sortable {
  border: none;
  background: transparent;
  color: inherit;
  font: inherit;
  padding: 0;
  gap: 4px;
  cursor: pointer;
  text-align: left;
}
.ft-col.sortable:hover {
  color: #fff;
}
.sort-ic {
  font-size: 10px;
  color: #58a6ff;
}
.ft-check {
  justify-content: center;
}
.ft-name {
  gap: 8px;
  padding-right: 12px;
}
.ft-filename {
  font-size: 13px;
  color: #7ee787;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ft-filename.is-dir {
  color: #e6edf3;
  font-weight: 500;
}
.sym-pill {
  font-size: 10.5px;
  padding: 0 5px;
  border-radius: 4px;
  background: rgba(163, 113, 247, 0.16);
  color: #d2a8ff;
  border: 1px solid rgba(163, 113, 247, 0.35);
  flex-shrink: 0;
}
.ft-size {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.62);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.ft-mtime {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.56);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.ft-ops {
  justify-content: flex-end;
  gap: 6px;
}
.row-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 3px;
  height: 26px;
  padding: 0 9px;
  font-size: 12px;
  border-radius: 5px;
  border: 1px solid #30343e;
  background: #1c1f26;
  color: rgba(255, 255, 255, 0.82);
  cursor: pointer;
  white-space: nowrap;
  transition: all 0.12s;
}
.row-btn:hover {
  background: #272b35;
  border-color: #4b5263;
  color: #fff;
}
.row-btn.icon-only {
  width: 28px;
  padding: 0;
}
.btn-caret {
  font-size: 9px;
  opacity: 0.7;
}

.fi-icon {
  font-size: 15px;
  flex-shrink: 0;
}
.fi-icon.dir {
  color: #e3b341;
}
.fi-icon.img {
  color: #a371f7;
}
.fi-icon.code {
  color: #58a6ff;
}
.fi-icon.file {
  color: rgba(255, 255, 255, 0.68);
}

/* 右侧预览/编辑区 */
.editor-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  padding: 9px 14px;
  border-bottom: 1px solid #26282e;
  background: #17181c;
  flex-shrink: 0;
}
.editor-path {
  font-size: 13px;
  font-weight: 500;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}
.ep-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ep-meta {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.45);
  font-weight: 400;
  flex-shrink: 0;
}
.dirty-dot {
  color: #faad14;
  font-size: 10px;
  flex-shrink: 0;
}
.code-editor {
  flex: 1;
  width: 100%;
  border: none;
  outline: none;
  resize: none;
  background: #0d1117;
  color: #e6edf3;
  padding: 14px 16px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 13px;
  line-height: 1.65;
}
.img-preview-box {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  overflow: auto;
  background:
    radial-gradient(circle at center, rgba(255, 255, 255, 0.04) 1px, transparent 1px),
    #0d1117;
  background-size: 18px 18px;
}
.preview-img {
  max-width: 100%;
  max-height: 100%;
  border-radius: 6px;
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.5);
}
.readonly-pre {
  flex: 1;
  margin: 0;
  padding: 14px 16px;
  overflow: auto;
  background: #0d1117;
  color: #e6edf3;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 13px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
}
.md-preview-box {
  flex: 1;
  padding: 18px 22px;
  overflow-y: auto;
  font-size: 13.5px;
  line-height: 1.75;
  color: #e6edf3;
}
.md-preview-box :deep(pre) {
  background: #161b22;
  padding: 10px 12px;
  border-radius: 6px;
  overflow-x: auto;
}

/* 移动/复制弹窗 */
.transfer-mode-row {
  margin-bottom: 10px;
}
.transfer-src-summary {
  padding: 8px 12px;
  background: #14161a;
  border: 1px solid #2a2d35;
  border-radius: 8px;
  font-size: 12.5px;
  color: rgba(255, 255, 255, 0.78);
}
.transfer-dir-input {
  display: flex;
  align-items: center;
  gap: 6px;
}
.transfer-dir-hint {
  margin-top: 5px;
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.45);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.transfer-dir-picker {
  margin-top: 8px;
  min-height: 76px;
  max-height: 180px;
  overflow-y: auto;
  padding: 8px;
  border-radius: 8px;
  background: #121419;
  border: 1px solid #262932;
  display: flex;
  flex-wrap: wrap;
  align-content: flex-start;
  gap: 6px;
}
.picker-empty {
  width: 100%;
  text-align: center;
  padding: 18px 0;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.4);
}
.picker-dir-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px;
  border-radius: 6px;
  border: 1px solid #2d313c;
  background: #1c1f27;
  color: rgba(255, 255, 255, 0.85);
  font-size: 12.5px;
  cursor: pointer;
}
.picker-dir-chip:hover {
  border-color: #4f8ef7;
  background: #232836;
  color: #fff;
}

/* 部门共享与我的分享 */
.share-cards {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.share-card {
  padding: 11px 12px;
  border-radius: 8px;
  background: #1a1c21;
  border: 1px solid #2a2c32;
  cursor: pointer;
  transition: border-color 0.15s;
}
.share-card:hover {
  border-color: #3f4450;
}
.share-card.active {
  border-color: #388bfd;
  background: rgba(56, 139, 253, 0.08);
}
.sc-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.sc-name {
  font-size: 13.5px;
  font-weight: 500;
  color: #fff;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sc-desc {
  margin-top: 5px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.65);
}
.sc-meta {
  margin-top: 6px;
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.45);
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.sc-actions {
  margin-top: 6px;
  display: flex;
  gap: 4px;
}
.my-shares-pane {
  flex: 1;
  overflow-y: auto;
  padding: 14px;
}
.my-share-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.my-share-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  padding: 12px 16px;
  border-radius: 10px;
  background: #1a1c21;
  border: 1px solid #2a2c32;
  flex-wrap: wrap;
}
.msr-left {
  flex: 1;
  min-width: 260px;
}
.msr-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13.5px;
  color: #fff;
}
.msr-sub {
  margin-top: 5px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.48);
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.msr-link-line {
  margin-top: 6px;
}
.msr-link-line code {
  font-size: 12px;
  color: #58a6ff;
  background: #111318;
  padding: 3px 8px;
  border-radius: 5px;
  border: 1px solid #262b35;
}
.msr-actions {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}
.share-target-box {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  background: #14161a;
  border: 1px solid #2a2d35;
  border-radius: 8px;
  font-weight: 500;
}
.generated-link-box {
  padding: 10px 12px;
  background: #0d1117;
  border: 1px solid #30363d;
  border-radius: 8px;
  word-break: break-all;
}
.generated-link-box code {
  color: #56d364;
  font-size: 12.5px;
}
</style>
