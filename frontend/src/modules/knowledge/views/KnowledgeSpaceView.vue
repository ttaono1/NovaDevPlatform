<script setup lang="ts">
/**
 * 知识空间与文档协同工作区（KnowledgeSpaceView — 全动线终版）
 * - 左栏：空间切换、目录过滤、0 弹窗新建、拖拽排序、批量导入/导出、附件管理、回收站、空间设置
 * - 中区：友好 403 一键申请权限卡、纯净阅读态（Mermaid/KaTeX/XMind/灯箱/划词批注/水印）↔ Yjs 实时协同编辑态
 * - 联动：在线协同提示、距上次阅读 Catch-up Diff、底部反向引用 Backlinks、上下篇翻页、👍 有帮助、一键 AI 生成用例
 * - 侧栏抽屉：划词批注评论、历史版本 Diff、问知识库 AI、统一附件管理、受控分享与 ACL/权限模拟器
 */
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  ArrowLeftOutlined,
  ArrowRightOutlined,
  CheckCircleOutlined,
  CloudUploadOutlined,
  ColumnWidthOutlined,
  CommentOutlined,
  CopyOutlined,
  DeleteOutlined,
  DownloadOutlined,
  EditOutlined,
  EllipsisOutlined,
  ExperimentOutlined,
  FileTextOutlined,
  FolderAddOutlined,
  FolderOutlined,
  HistoryOutlined,
  HomeOutlined,
  ImportOutlined,
  LikeFilled,
  LikeOutlined,
  LinkOutlined,
  LockOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  PaperClipOutlined,
  PlusOutlined,
  PrinterOutlined,
  RobotOutlined,
  RollbackOutlined,
  SearchOutlined,
  SettingOutlined,
  ShareAltOutlined,
  StarFilled,
  StarOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { isModuleEnabled } from '@/core/moduleRegistry'
import { useUserStore } from '@/stores/user'
import {
  knowledgeApi,
  type KbCommentItem,
  type KbDocDetail,
  type KbSearchHit,
  type KbSpaceItem,
  type KbTrashItem,
  type KbTreeNode,
} from '../api/knowledgeApi'
import KbDocTree from '../components/KbDocTree.vue'
import KbDocViewer from '../components/KbDocViewer.vue'
import KbRevisionDiffDrawer from '../components/KbRevisionDiffDrawer.vue'
import KbSpaceSettingsModal from '../components/KbSpaceSettingsModal.vue'
import KbInlineCommentSidebar, { type PendingQuoteSelection } from '../components/KbInlineCommentSidebar.vue'
import KbAssetManagerDrawer from '../components/KbAssetManagerDrawer.vue'
import KbImportExportModal from '../components/KbImportExportModal.vue'
import KbDocShareAclModal from '../components/KbDocShareAclModal.vue'
import KbAskDrawer from '../components/KbAskDrawer.vue'

const KbEditor = defineAsyncComponent(() => import('../components/KbEditor.vue'))

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

const spaces = ref<KbSpaceItem[]>([])
const currentSpace = ref<KbSpaceItem | null>(null)
const treeNodes = ref<KbTreeNode[]>([])
const treeFilter = ref('')
const sidebarCollapsed = ref(false)
const wideMode = ref(false)

const loadingTree = ref(false)
const loadingDoc = ref(false)
const activeDoc = ref<KbDocDetail | null>(null)
const isEditing = ref(false)
const focusTitleOnEdit = ref(false)
const viewerRef = ref<InstanceType<typeof KbDocViewer> | null>(null)

// 友好 403 一键申请权限态
const accessDenied = ref<{
  message: string
  can_request_access: boolean
  space_id?: string | null
  space_name?: string | null
  document_id?: string | null
} | null>(null)
const reqRole = ref<'viewer' | 'editor'>('viewer')
const reqReason = ref('')
const requestingAccess = ref(false)

// 抽屉与弹窗状态
const revOpen = ref(false)
const revCompareDraft = ref(false)
const settingsOpen = ref(false)
const trashOpen = ref(false)
const trashList = ref<KbTrashItem[]>([])
const commentsOpen = ref(false)
const pendingQuote = ref<PendingQuoteSelection | null>(null)
const assetsOpen = ref(false)
const importExportOpen = ref(false)
const shareAclOpen = ref(false)
const askOpen = ref(false)

// 新增：评论高亮联动、阅读进度条、无 window.prompt 弹窗、移动/快捷方式/替代归档/批量多选/Cmd+K 速搜
const docComments = ref<KbCommentItem[]>([])
const readingProgress = ref(0)
const activeHeadingLabel = ref('')
const syncingRepo = ref(false)

const promptModalOpen = ref(false)
const promptModalTitle = ref('')
const promptModalValue = ref('')
let promptModalOnOk: ((val: string) => Promise<void>) | null = null

const moveModalOpen = ref(false)
const moveTargetDoc = ref<KbTreeNode | null>(null)
const moveDestSpaceId = ref<string>('')
const moveDestParentId = ref<string | undefined>(undefined)

const shortcutModalOpen = ref(false)
const shortcutSourceNode = ref<KbTreeNode | null>(null)
const shortcutDestSpaceId = ref<string>('')

const supersedeModalOpen = ref(false)
const supersedeTargetId = ref<string | undefined>(undefined)

const batchMode = ref(false)
const batchSelectedIds = ref<string[]>([])

const quickSearchOpen = ref(false)
const quickSearchQ = ref('')
const quickSearchHits = ref<KbSearchHit[]>([])
const quickSearching = ref(false)
let quickSearchTimer: number | null = null

let docRequestSeq = 0
let docAbortController: AbortController | null = null

const canEditSpace = computed(() => {
  const r = currentSpace.value?.my_role
  return (r === 'editor' || r === 'space_admin') && !currentSpace.value?.is_archived
})
const canAdminSpace = computed(() => currentSpace.value?.my_role === 'space_admin')
const canCommentDoc = computed(() => {
  const r = activeDoc.value?.my_role
  return r === 'commenter' || r === 'editor' || r === 'space_admin'
})
const canManageDocAcl = computed(() => {
  if (!activeDoc.value) return false
  return activeDoc.value.my_role === 'space_admin' || activeDoc.value.author_id === userStore.userInfo?.id
})
const autoNumberHeadings = computed(() => Boolean(activeDoc.value?.doc_settings?.auto_number_headings))
const highlightQuery = computed(() => (typeof route.query.highlight === 'string' ? route.query.highlight : null))
const watermarkText = computed(() => {
  if (!activeDoc.value?.watermark_enabled) return null
  const u = userStore.userInfo
  return `${u?.full_name || u?.username || 'NovaDev'} · ${dayjs().format('YYYY-MM-DD HH:mm')}`
})

const pinnedNodes = computed(() => treeNodes.value.filter((n) => n.is_pinned && n.doc_type === 'doc'))
const recentNodes = computed(() =>
  [...treeNodes.value]
    .filter((n) => n.doc_type === 'doc')
    .sort((a, b) => (b.updated_at || '').localeCompare(a.updated_at || ''))
    .slice(0, 8),
)

const editInitialContent = computed(() => activeDoc.value?.draft?.content_json || activeDoc.value?.content_json || null)
const editInitialTitle = computed(() => activeDoc.value?.draft?.title || activeDoc.value?.title || '无标题文档')

async function loadSpacesList() {
  try {
    spaces.value = await knowledgeApi.listSpaces()
  } catch {
    spaces.value = []
  }
}

async function loadSpaceTree(spaceId: string) {
  loadingTree.value = true
  try {
    const res = await knowledgeApi.getTree(spaceId)
    currentSpace.value = res.space
    treeNodes.value = res.nodes
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载知识空间失败')
  } finally {
    loadingTree.value = false
  }
}

async function loadDoc(docId: string, openEdit = false, focusTitle = false) {
  const seq = ++docRequestSeq
  docAbortController?.abort()
  docAbortController = new AbortController()
  loadingDoc.value = true
  isEditing.value = false
  accessDenied.value = null
  docComments.value = []
  readingProgress.value = 0
  activeHeadingLabel.value = ''
  try {
    const doc = await knowledgeApi.getDoc(docId, true, docAbortController.signal)
    if (seq !== docRequestSeq) return
    // 快捷引用节点自动跳转原文档（零提权）
    if (doc.doc_type === 'shortcut' && doc.shortcut_target_id) {
      router.replace(`/knowledge/docs/${doc.shortcut_target_id}`)
      return
    }
    activeDoc.value = doc
    if (!currentSpace.value || currentSpace.value.id !== doc.space_id) {
      await loadSpaceTree(doc.space_id)
    }
    if (doc.doc_type === 'doc') {
      void knowledgeApi
        .listComments(doc.id)
        .then((list) => {
          if (seq === docRequestSeq) docComments.value = list || []
        })
        .catch(() => {})
    }
    if (openEdit && doc.can_edit && doc.doc_type === 'doc' && doc.source_type !== 'git_repo') {
      focusTitleOnEdit.value = focusTitle
      isEditing.value = true
    }
  } catch (e: any) {
    if (seq !== docRequestSeq || e?.code === 'ERR_CANCELED' || e?.name === 'CanceledError') return
    const detail = e?.response?.data?.detail
    if (e?.response?.status === 403 && detail && typeof detail === 'object' && detail.code === 'KB_ACCESS_DENIED') {
      accessDenied.value = detail
    } else {
      message.error(typeof detail === 'string' ? detail : '无权访问或文档不存在')
    }
    activeDoc.value = null
  } finally {
    if (seq === docRequestSeq) loadingDoc.value = false
  }
}

async function submitAccessRequest() {
  if (!accessDenied.value) return
  requestingAccess.value = true
  try {
    await knowledgeApi.requestAccess({
      space_id: accessDenied.value.space_id || null,
      document_id: accessDenied.value.document_id || null,
      requested_role: reqRole.value,
      reason: reqReason.value.trim() || undefined,
    })
    message.success('权限申请已发送，空间管理员审批通过后将通知您')
    reqReason.value = ''
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '提交申请失败')
  } finally {
    requestingAccess.value = false
  }
}

async function syncFromRoute() {
  const docId = route.params.docId as string | undefined
  const spaceId = route.params.spaceId as string | undefined
  const wantEdit = route.query.edit === '1'
  const wantFocus = route.query.new === '1'
  if (docId) {
    await loadDoc(docId, wantEdit, wantFocus)
    if (route.query.comment) commentsOpen.value = true
  } else if (spaceId) {
    activeDoc.value = null
    accessDenied.value = null
    isEditing.value = false
    await loadSpaceTree(spaceId)
    if (currentSpace.value?.home_doc_id && treeNodes.value.some((n) => n.id === currentSpace.value?.home_doc_id)) {
      await loadDoc(currentSpace.value.home_doc_id, false, false)
    }
  }
}

function handleSwitchSpace(spaceId: string) {
  router.push(`/knowledge/spaces/${spaceId}`)
}

function handleSelectNode(node: KbTreeNode) {
  if (node.doc_type === 'shortcut' && node.shortcut_target_id) {
    router.push(`/knowledge/docs/${node.shortcut_target_id}`)
    return
  }
  router.push(`/knowledge/docs/${node.id}`)
}

function openPromptModal(title: string, defaultVal: string, onOk: (val: string) => Promise<void>) {
  promptModalTitle.value = title
  promptModalValue.value = defaultVal
  promptModalOnOk = onOk
  promptModalOpen.value = true
}

async function confirmPromptModal() {
  const val = promptModalValue.value.trim()
  if (!val) {
    message.warning('请输入名称')
    return
  }
  promptModalOpen.value = false
  if (promptModalOnOk) {
    try {
      await promptModalOnOk(val)
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '操作失败')
    }
  }
}

async function handleCreateNode(parentId: string | null, docType: 'doc' | 'folder') {
  if (!currentSpace.value) return
  if (docType === 'folder') {
    const sid = currentSpace.value.id
    openPromptModal('新建目录', '新建目录', async (folderTitle) => {
      const created = await knowledgeApi.createDoc({
        space_id: sid,
        parent_id: parentId,
        title: folderTitle,
        doc_type: 'folder',
      })
      await loadSpaceTree(sid)
      router.push(`/knowledge/docs/${created.id}`)
    })
    return
  }
  try {
    const created = await knowledgeApi.createDoc({
      space_id: currentSpace.value.id,
      parent_id: parentId,
      title: '无标题文档',
      doc_type: 'doc',
    })
    await loadSpaceTree(currentSpace.value.id)
    router.push({ path: `/knowledge/docs/${created.id}`, query: { edit: '1', new: '1' } })
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '新建文档失败')
  }
}

async function handleRenameNode(node: KbTreeNode) {
  openPromptModal('重命名', node.title, async (next) => {
    if (next === node.title) return
    await knowledgeApi.updateDocMeta(node.id, { title: next })
    node.title = next
    if (activeDoc.value?.id === node.id) activeDoc.value.title = next
    message.success('已重命名')
  })
}

async function handleDuplicateNode(node: { id: string; title: string }) {
  try {
    const copy = await knowledgeApi.duplicateDoc(node.id)
    message.success('已创建可编辑副本')
    if (currentSpace.value) await loadSpaceTree(currentSpace.value.id)
    router.push(`/knowledge/docs/${copy.id}`)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '复制副本失败')
  }
}

async function handleTogglePin(node: KbTreeNode) {
  try {
    await knowledgeApi.updateDocMeta(node.id, { is_pinned: !node.is_pinned })
    if (currentSpace.value) await loadSpaceTree(currentSpace.value.id)
    message.success(node.is_pinned ? '已取消置顶' : '已置顶')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '置顶操作失败')
  }
}

function handleDeleteNode(node: KbTreeNode) {
  Modal.confirm({
    title: `移入回收站：${node.title}？`,
    content: '文档（及子文档）将移入回收站保留 30 天，期间可随时恢复。',
    okText: '移入回收站',
    okType: 'danger',
    cancelText: '取消',
    async onOk() {
      try {
        await knowledgeApi.deleteDoc(node.id)
        message.success('已移入回收站')
        if (currentSpace.value) await loadSpaceTree(currentSpace.value.id)
        if (activeDoc.value?.id === node.id) {
          activeDoc.value = null
          isEditing.value = false
          if (currentSpace.value) router.push(`/knowledge/spaces/${currentSpace.value.id}`)
        }
      } catch (e: any) {
        message.error(e?.response?.data?.detail || '删除失败')
      }
    },
  })
}

async function handleMoveNode(docId: string, newParentId: string | null, beforeId: string | null) {
  try {
    await knowledgeApi.moveDoc(docId, newParentId, beforeId)
    if (currentSpace.value) await loadSpaceTree(currentSpace.value.id)
    message.success('目录位置已更新')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '移动失败')
  }
}

function openMoveModal(node: KbTreeNode) {
  moveTargetDoc.value = node
  moveDestSpaceId.value = currentSpace.value?.id || ''
  moveDestParentId.value = undefined
  moveModalOpen.value = true
}

async function confirmMoveModal() {
  if (!moveTargetDoc.value || !moveDestSpaceId.value) return
  try {
    await knowledgeApi.moveDoc(
      moveTargetDoc.value.id,
      moveDestParentId.value || null,
      null,
      moveDestSpaceId.value !== currentSpace.value?.id ? moveDestSpaceId.value : null,
    )
    moveModalOpen.value = false
    message.success('已移动至目标位置')
    if (currentSpace.value) await loadSpaceTree(currentSpace.value.id)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '移动失败')
  }
}

function openShortcutModal(node: KbTreeNode) {
  shortcutSourceNode.value = node
  shortcutDestSpaceId.value = spaces.value.find((s) => s.id !== currentSpace.value?.id)?.id || currentSpace.value?.id || ''
  shortcutModalOpen.value = true
}

async function confirmCreateShortcut() {
  if (!shortcutSourceNode.value || !shortcutDestSpaceId.value) return
  try {
    await knowledgeApi.createShortcut({
      space_id: shortcutDestSpaceId.value,
      target_doc_id: shortcutSourceNode.value.id,
    })
    shortcutModalOpen.value = false
    message.success('已创建跨空间快捷引用（严格沿用原文档权限）')
    if (shortcutDestSpaceId.value === currentSpace.value?.id) await loadSpaceTree(currentSpace.value.id)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建快捷引用失败')
  }
}

function toggleBatchSelect(docId: string) {
  if (batchSelectedIds.value.includes(docId)) {
    batchSelectedIds.value = batchSelectedIds.value.filter((x) => x !== docId)
  } else {
    batchSelectedIds.value = [...batchSelectedIds.value, docId]
  }
}

async function handleBatchDelete() {
  if (!batchSelectedIds.value.length) return
  Modal.confirm({
    title: `批量移入回收站（${batchSelectedIds.value.length} 项）？`,
    okType: 'danger',
    okText: '确认批量删除',
    cancelText: '取消',
    async onOk() {
      try {
        const res = await knowledgeApi.batchDocs({ doc_ids: batchSelectedIds.value, action: 'delete' })
        message.success(`已批量移入回收站 ${res.processed} 项`)
        batchSelectedIds.value = []
        batchMode.value = false
        if (currentSpace.value) await loadSpaceTree(currentSpace.value.id)
      } catch (e: any) {
        message.error(e?.response?.data?.detail || '批量删除失败')
      }
    },
  })
}

async function handleSyncGitRepo() {
  if (!activeDoc.value || !currentSpace.value || !activeDoc.value.source_ref) return
  const repoId = activeDoc.value.source_ref.split(':')[0]
  if (!repoId) return
  syncingRepo.value = true
  try {
    const res = await knowledgeApi.syncCodeRepo(currentSpace.value.id, repoId)
    message.success(res.message || `已同步代码仓文档 ${res.synced} 篇`)
    await loadSpaceTree(currentSpace.value.id)
    await loadDoc(activeDoc.value.id, false, false)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '同步代码仓失败')
  } finally {
    syncingRepo.value = false
  }
}

async function handleConfirmSupersede() {
  if (!activeDoc.value) return
  try {
    await knowledgeApi.supersedeDoc(activeDoc.value.id, supersedeTargetId.value || null)
    supersedeModalOpen.value = false
    message.success('文档已标记为过时归档')
    await loadDoc(activeDoc.value.id, false, false)
    if (currentSpace.value) await loadSpaceTree(currentSpace.value.id)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '标记过时失败')
  }
}

function onQuickSearchInput() {
  if (quickSearchTimer) window.clearTimeout(quickSearchTimer)
  const q = quickSearchQ.value.trim()
  if (!q) {
    quickSearchHits.value = []
    return
  }
  quickSearchTimer = window.setTimeout(async () => {
    quickSearching.value = true
    try {
      quickSearchHits.value = await knowledgeApi.search({ q, limit: 15 })
    } finally {
      quickSearching.value = false
    }
  }, 200)
}

function enterEdit() {
  if (!activeDoc.value?.can_edit || activeDoc.value.doc_type !== 'doc' || activeDoc.value.source_type === 'git_repo') return
  focusTitleOnEdit.value = false
  isEditing.value = true
}

function onEditorTitleChange(newTitle: string) {
  if (!activeDoc.value) return
  activeDoc.value.title = newTitle
  const n = treeNodes.value.find((x) => x.id === activeDoc.value?.id)
  if (n) n.title = newTitle || '无标题文档'
}

async function onEditorExit() {
  isEditing.value = false
  if (activeDoc.value) {
    await loadDoc(activeDoc.value.id, false, false)
    if (currentSpace.value) await loadSpaceTree(currentSpace.value.id)
  }
}

async function handleQuickPublishBanner() {
  if (!activeDoc.value) return
  try {
    const res = await knowledgeApi.publish(activeDoc.value.id)
    message.success(`已发布 v${res.version_no}`)
    await loadDoc(activeDoc.value.id, false, false)
    if (currentSpace.value) await loadSpaceTree(currentSpace.value.id)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '发布失败')
  }
}

function handleDiscardBanner() {
  if (!activeDoc.value) return
  Modal.confirm({
    title: '放弃未发布草稿？',
    content: '将丢弃未发布修改并恢复至当前线上版本。',
    okText: '确认放弃',
    okType: 'danger',
    cancelText: '取消',
    async onOk() {
      if (!activeDoc.value) return
      try {
        await knowledgeApi.discardDraft(activeDoc.value.id)
        message.success('已放弃未发布修改')
        await loadDoc(activeDoc.value.id, false, false)
      } catch (e: any) {
        message.error(e?.response?.data?.detail || '放弃草稿失败')
      }
    },
  })
}

async function handleToggleFavorite() {
  if (!activeDoc.value) return
  try {
    const res = await knowledgeApi.toggleFavorite(activeDoc.value.id)
    activeDoc.value.is_favorite = res.is_favorite
    message.success(res.is_favorite ? '已加入收藏' : '已取消收藏')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '收藏操作失败')
  }
}

async function handleToggleHelpful() {
  if (!activeDoc.value) return
  try {
    const res = await knowledgeApi.toggleHelpful(activeDoc.value.id)
    activeDoc.value.is_helpful = res.is_helpful
    activeDoc.value.helpful_count = res.helpful_count
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '反馈失败')
  }
}

async function handleToggleAutoNumber() {
  if (!activeDoc.value) return
  try {
    const next = !autoNumberHeadings.value
    await knowledgeApi.updateDocMeta(activeDoc.value.id, { doc_settings: { auto_number_headings: next } })
    activeDoc.value.doc_settings = { ...(activeDoc.value.doc_settings || {}), auto_number_headings: next }
    message.success(next ? '已开启自动多级章节编号' : '已关闭自动章节编号')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '切换编号失败')
  }
}

async function handleTogglePublishMode() {
  if (!activeDoc.value) return
  try {
    const next = activeDoc.value.effective_publish_mode === 'auto' ? 'manual' : 'auto'
    await knowledgeApi.updateDocMeta(activeDoc.value.id, { publish_mode: next })
    activeDoc.value.publish_mode = next
    activeDoc.value.effective_publish_mode = next
    message.success(next === 'manual' ? '已切换为手动发布模式' : '已切换为自动发布模式')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '切换发布模式失败')
  }
}

async function handleMarkReviewed() {
  if (!activeDoc.value) return
  try {
    await knowledgeApi.reviewDoc(activeDoc.value.id, activeDoc.value.review_cycle_days || 90)
    message.success('已确认文档内容有效，保鲜期已续期 90 天')
    await loadDoc(activeDoc.value.id, false, false)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保鲜复核失败')
  }
}

function handlePrintPdf() {
  window.print()
}

function handleSendToAiCaseGen() {
  if (!activeDoc.value) return
  const query: Record<string, string> = { kbDocId: activeDoc.value.id }
  if (activeDoc.value.space.project_id) query.projectId = activeDoc.value.space.project_id
  router.push({ path: '/ai/generate', query })
}

function onAnnotateSelection(payload: PendingQuoteSelection) {
  pendingQuote.value = payload
  commentsOpen.value = true
}

function onFocusQuote(quoteText: string) {
  viewerRef.value?.focusAndFlashText(quoteText)
}

async function openTrash() {
  if (!currentSpace.value) return
  trashOpen.value = true
  try {
    trashList.value = await knowledgeApi.listTrash(currentSpace.value.id)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载回收站失败')
  }
}

async function handleRestoreTrash(id: string) {
  try {
    await knowledgeApi.restoreDoc(id)
    message.success('已恢复文档')
    if (currentSpace.value) {
      trashList.value = await knowledgeApi.listTrash(currentSpace.value.id)
      await loadSpaceTree(currentSpace.value.id)
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '恢复失败')
  }
}

function onGlobalKeydown(e: KeyboardEvent) {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    quickSearchOpen.value = true
    return
  }
  const activeEl = document.activeElement as HTMLElement | null
  if ((e.metaKey || e.ctrlKey) && e.key === '\\') {
    e.preventDefault()
    sidebarCollapsed.value = !sidebarCollapsed.value
  } else if (
    !isEditing.value &&
    e.key.toLowerCase() === 'e' &&
    !e.metaKey &&
    !e.ctrlKey &&
    !e.altKey &&
    activeEl?.tagName !== 'INPUT' &&
    activeEl?.tagName !== 'TEXTAREA' &&
    !activeEl?.isContentEditable
  ) {
    enterEdit()
  }
}

watch(() => [route.params.spaceId, route.params.docId, route.query.edit], () => void syncFromRoute())

onMounted(async () => {
  window.addEventListener('keydown', onGlobalKeydown)
  await loadSpacesList()
  await syncFromRoute()
})

onBeforeUnmount(() => {
  docAbortController?.abort()
  window.removeEventListener('keydown', onGlobalKeydown)
})
</script>

<template>
  <div class="kb-workspace">
    <!-- 左侧目录树边栏 -->
    <aside class="kb-sidebar" :class="{ collapsed: sidebarCollapsed }">
      <div class="kb-sb-top">
        <a-tooltip title="返回知识库首页">
          <a-button type="text" size="small" @click="router.push('/knowledge')"><ArrowLeftOutlined /></a-button>
        </a-tooltip>
        <a-select
          v-if="currentSpace"
          :value="currentSpace.id"
          size="small"
          style="flex: 1; min-width: 0"
          @change="(v: any) => handleSwitchSpace(String(v))"
        >
          <a-select-option v-for="sp in spaces" :key="sp.id" :value="sp.id">
            {{ sp.icon || '📚' }} {{ sp.name }}
          </a-select-option>
        </a-select>
      </div>

      <div class="kb-sb-tools">
        <a-input v-model:value="treeFilter" size="small" allow-clear placeholder="过滤目录文档…">
          <template #prefix><SearchOutlined style="color: #94a3b8" /></template>
        </a-input>
        <a-tooltip v-if="canEditSpace" title="新建文档（0 弹窗）">
          <a-button type="primary" size="small" @click="handleCreateNode(null, 'doc')"><PlusOutlined /></a-button>
        </a-tooltip>
        <a-tooltip v-if="canEditSpace" title="新建目录">
          <a-button size="small" @click="handleCreateNode(null, 'folder')"><FolderAddOutlined /></a-button>
        </a-tooltip>
        <a-tooltip v-if="canEditSpace" :title="batchMode ? '退出批量选择' : '批量多选治理'">
          <a-button size="small" :type="batchMode ? 'primary' : 'default'" @click="batchMode = !batchMode; batchSelectedIds = []">☑</a-button>
        </a-tooltip>
      </div>

      <div v-if="batchMode && batchSelectedIds.length" class="kb-batch-strip">
        <span>已选 {{ batchSelectedIds.length }} 项</span>
        <a-button size="small" danger @click="handleBatchDelete">批量移入回收站</a-button>
      </div>

      <div class="kb-sb-tree">
        <a-spin :spinning="loadingTree">
          <KbDocTree
            :nodes="treeNodes"
            :active-id="activeDoc?.id"
            :can-edit="canEditSpace"
            :can-admin="canAdminSpace"
            :filter-text="treeFilter"
            :batch-mode="batchMode"
            :selected-ids="batchSelectedIds"
            @select="handleSelectNode"
            @create="handleCreateNode"
            @rename="handleRenameNode"
            @duplicate="handleDuplicateNode"
            @toggle-pin="handleTogglePin"
            @delete="handleDeleteNode"
            @move="handleMoveNode"
            @open-move-modal="openMoveModal"
            @create-shortcut="openShortcutModal"
            @toggle-select="toggleBatchSelect"
          />
        </a-spin>
      </div>

      <div class="kb-sb-foot">
        <a-space size="small">
          <a-tooltip title="导入 / 导出">
            <a-button type="text" size="small" @click="importExportOpen = true"><ImportOutlined /></a-button>
          </a-tooltip>
          <a-tooltip title="附件管理">
            <a-button type="text" size="small" @click="assetsOpen = true"><PaperClipOutlined /></a-button>
          </a-tooltip>
          <a-tooltip v-if="canEditSpace" title="回收站">
            <a-button type="text" size="small" @click="openTrash"><DeleteOutlined /></a-button>
          </a-tooltip>
        </a-space>
        <a-button v-if="canAdminSpace" type="text" size="small" @click="settingsOpen = true">
          <SettingOutlined /> 设置
        </a-button>
      </div>
    </aside>

    <!-- 中间主工作区 -->
    <main class="kb-main">
      <header class="kb-topbar">
        <div v-if="readingProgress > 0 && !isEditing" class="kb-progress-line" :style="{ width: `${readingProgress}%` }" />
        <div class="kb-tb-left">
          <a-tooltip :title="sidebarCollapsed ? '展开目录 (Cmd+\\)' : '收起目录 (Cmd+\\)'">
            <a-button type="text" size="small" @click="sidebarCollapsed = !sidebarCollapsed">
              <MenuUnfoldOutlined v-if="sidebarCollapsed" />
              <MenuFoldOutlined v-else />
            </a-button>
          </a-tooltip>
          <a-breadcrumb class="kb-crumbs">
            <a-breadcrumb-item>
              <a @click.prevent="currentSpace && router.push(`/knowledge/spaces/${currentSpace.id}`)">
                <HomeOutlined /> {{ currentSpace?.name || '知识空间' }}
              </a>
            </a-breadcrumb-item>
            <a-breadcrumb-item v-for="c in activeDoc?.breadcrumbs || []" :key="c.id">
              <a @click.prevent="router.push(`/knowledge/docs/${c.id}`)">{{ c.title }}</a>
            </a-breadcrumb-item>
            <a-breadcrumb-item v-if="activeDoc">{{ activeDoc.title }}</a-breadcrumb-item>
            <a-breadcrumb-item v-if="activeHeadingLabel && readingProgress > 5 && !isEditing">
              <span style="color: #69b1ff">{{ activeHeadingLabel }}</span>
            </a-breadcrumb-item>
          </a-breadcrumb>
        </div>

        <div class="kb-tb-right">
          <a-tooltip title="快速搜索知识库 (Cmd/Ctrl+K)">
            <a-button size="small" @click="quickSearchOpen = true"><SearchOutlined /> 速搜</a-button>
          </a-tooltip>
          <a-button size="small" @click="askOpen = true"><RobotOutlined /> 问知识库</a-button>

          <template v-if="activeDoc && activeDoc.doc_type === 'doc'">
            <a-tooltip :title="activeDoc.is_favorite ? '取消收藏' : '收藏'">
              <a-button type="text" size="small" @click="handleToggleFavorite">
                <StarFilled v-if="activeDoc.is_favorite" style="color: #f59e0b" />
                <StarOutlined v-else />
              </a-button>
            </a-tooltip>

            <a-button
              v-if="activeDoc.can_edit && !isEditing && activeDoc.source_type !== 'git_repo'"
              type="primary"
              size="small"
              @click="enterEdit"
            >
              <EditOutlined /> 编辑
            </a-button>

            <a-button size="small" @click="commentsOpen = true"><CommentOutlined /> 批注</a-button>
            <a-button size="small" @click="shareAclOpen = true"><ShareAltOutlined /> 权限与分享</a-button>
            <a-button size="small" @click="revCompareDraft = false; revOpen = true"><HistoryOutlined /> v{{ activeDoc.version_no }}</a-button>

            <a-dropdown :trigger="['click']" placement="bottomRight">
              <a-button size="small"><EllipsisOutlined /></a-button>
              <template #overlay>
                <a-menu>
                  <a-menu-item key="width" @click="wideMode = !wideMode">
                    <ColumnWidthOutlined /> {{ wideMode ? '标准版心 (880px)' : '宽屏版心 (1260px)' }}
                  </a-menu-item>
                  <a-menu-item v-if="activeDoc.can_edit" key="autonum" @click="handleToggleAutoNumber">
                    {{ autoNumberHeadings ? '✓ 关闭自动章节编号' : '开启自动章节编号 (1 / 1.1)' }}
                  </a-menu-item>
                  <a-menu-item v-if="activeDoc.can_edit" key="pubmode" @click="handleTogglePublishMode">
                    {{ activeDoc.effective_publish_mode === 'auto' ? '切换手动发布模式' : '切换自动发布模式' }}
                  </a-menu-item>
                  <a-menu-item v-if="activeDoc.can_edit" key="review" @click="handleMarkReviewed">
                    <CheckCircleOutlined /> 确认内容有效（保鲜续期）
                  </a-menu-item>
                  <a-menu-item v-if="activeDoc.can_edit && activeDoc.status !== 'archived'" key="supersede" @click="supersedeTargetId = undefined; supersedeModalOpen = true">
                    📦 标记过时归档并指定替代文档…
                  </a-menu-item>
                  <a-menu-divider />
                  <a-menu-item key="copy-rich" @click="viewerRef?.copyDocAs('rich')">
                    <CopyOutlined /> 复制全文为富文本（适配飞书/Word）
                  </a-menu-item>
                  <a-menu-item key="copy-md" @click="viewerRef?.copyDocAs('md')">
                    <CopyOutlined /> 复制全文为标准 Markdown
                  </a-menu-item>
                  <a-menu-item key="copy-link" @click="viewerRef?.copyDocAs('link')">
                    <LinkOutlined /> 复制带标题文档链接
                  </a-menu-item>
                  <a-menu-divider />
                  <a-menu-item v-if="isModuleEnabled('test_management')" key="aigen" @click="handleSendToAiCaseGen">
                    <ExperimentOutlined /> ✨ AI 生成测试用例
                  </a-menu-item>
                  <a-menu-item key="assets" @click="assetsOpen = true">
                    <PaperClipOutlined /> 本文档附件管理
                  </a-menu-item>
                  <a-menu-item key="ie" @click="importExportOpen = true">
                    <DownloadOutlined /> 导出 (.md / .docx / .html / .xmind)
                  </a-menu-item>
                  <a-menu-item key="print" @click="handlePrintPdf">
                    <PrinterOutlined /> 打印 / 另存为 PDF
                  </a-menu-item>
                  <a-menu-item v-if="activeDoc.can_edit" key="dup" @click="handleDuplicateNode({ id: activeDoc.id, title: activeDoc.title })">
                    <CopyOutlined /> 复制为新文档
                  </a-menu-item>
                </a-menu>
              </template>
            </a-dropdown>
          </template>
        </div>
      </header>

      <div class="kb-scroll-body">
        <a-spin :spinning="loadingDoc">
          <!-- 友好 403 一键申请权限卡片 -->
          <div v-if="accessDenied" class="kb-denied-card">
            <LockOutlined style="font-size: 40px; color: #f59e0b; margin-bottom: 12px" />
            <h2>您暂无此文档的访问权限</h2>
            <p style="color: #64748b">
              {{ accessDenied.space_name ? `所属空间：${accessDenied.space_name}` : accessDenied.message }}
            </p>
            <template v-if="accessDenied.can_request_access">
              <div class="kb-req-form">
                <a-radio-group v-model:value="reqRole" size="small" style="margin-bottom: 10px">
                  <a-radio-button value="viewer">申请阅读权限</a-radio-button>
                  <a-radio-button value="editor">申请协同编辑</a-radio-button>
                </a-radio-group>
                <a-input v-model:value="reqReason" placeholder="可选附一句话申请说明…" style="margin-bottom: 10px" />
                <a-button type="primary" :loading="requestingAccess" @click="submitAccessRequest">
                  一键发送权限申请
                </a-button>
              </div>
            </template>
          </div>

          <!-- 情况 1：已选中文档 -->
          <div v-else-if="activeDoc && activeDoc.doc_type === 'doc'" class="kb-paper" :class="{ wide: wideMode }">
            <!-- 已过时归档强提示横幅 -->
            <div v-if="activeDoc.status === 'archived'" class="kb-draft-banner">
              <span>📦 本文档已被标记为「已过时归档」，默认不参与 AI 问答召回。</span>
              <a-button
                v-if="activeDoc.superseded_by_doc_id"
                size="small"
                type="primary"
                @click="router.push(`/knowledge/docs/${activeDoc.superseded_by_doc_id}`)"
              >
                前往替代新文档 →
              </a-button>
            </div>

            <!-- 代码仓只读镜像横幅 -->
            <div v-if="activeDoc.source_type === 'git_repo'" class="kb-info-banner">
              <span>📦 本文档为代码仓只读镜像（支持划词批注与评论，下次同步自动更新）</span>
              <a-space size="small">
                <a-button v-if="canEditSpace" size="small" :loading="syncingRepo" @click="handleSyncGitRepo">
                  🔄 立即同步
                </a-button>
                <a-button size="small" @click="handleDuplicateNode({ id: activeDoc.id, title: activeDoc.title })">
                  复制为可编辑副本
                </a-button>
              </a-space>
            </div>

            <!-- 编辑保护锁提示 -->
            <div v-if="activeDoc.acl_mode === 'edit_restricted' && !activeDoc.can_edit" class="kb-info-banner">
              <span>🔒 本文档已开启编辑保护锁，当前仅可阅读与划词批注。</span>
            </div>

            <!-- 已有协作者在线横幅 -->
            <div v-if="!isEditing && activeDoc.online_peers?.length" class="kb-collab-banner">
              <span>🟢 {{ activeDoc.online_peers.map((p) => p.user_name).join('、') }} 正在实时协同编辑</span>
              <a-button v-if="activeDoc.can_edit" size="small" type="primary" @click="enterEdit">加入协同</a-button>
            </div>

            <!-- 距上次阅读有新修改（Catch-up Diff） -->
            <div v-if="!isEditing && activeDoc.has_new_updates_since_last_read && activeDoc.last_read_version_no" class="kb-info-banner">
              <span>✨ 距您上次阅读（v{{ activeDoc.last_read_version_no }}）有新修改</span>
              <a-button size="small" @click="revCompareDraft = false; revOpen = true">查看变更对比</a-button>
            </div>

            <!-- 未发布草稿温和提醒 -->
            <div
              v-if="!isEditing && activeDoc.can_edit && (activeDoc.has_unpublished_changes || activeDoc.status === 'draft')"
              class="kb-draft-banner"
            >
              <span>
                📝
                {{
                  activeDoc.status === 'draft'
                    ? '本文档为未发布初稿（仅空间编辑者可见）'
                    : `本文有未发布的修改（${activeDoc.draft?.last_editor_name || '成员'} 修改）`
                }}
              </span>
              <a-space size="small">
                <a-button size="small" type="primary" @click="enterEdit">继续编辑</a-button>
                <a-button v-if="activeDoc.version_no > 0" size="small" @click="revCompareDraft = true; revOpen = true">对比线上版</a-button>
                <a-button size="small" @click="handleQuickPublishBanner"><CloudUploadOutlined /> 立即发布</a-button>
                <a-button v-if="activeDoc.status === 'published'" size="small" danger @click="handleDiscardBanner"><RollbackOutlined /> 放弃草稿</a-button>
              </a-space>
            </div>

            <!-- 编辑态（按需挂载 TipTap + Yjs） -->
            <KbEditor
              v-if="isEditing"
              :doc-id="activeDoc.id"
              :space-id="activeDoc.space_id"
              :project-id="activeDoc.space.project_id"
              :initial-title="editInitialTitle"
              :initial-content-json="editInitialContent"
              :initial-epoch="activeDoc.draft?.collab_epoch || 1"
              :publish-mode="activeDoc.effective_publish_mode"
              :status="activeDoc.status"
              :focus-title-on-mount="focusTitleOnEdit"
              @title-change="onEditorTitleChange"
              @saved="() => currentSpace && loadSpaceTree(currentSpace.id)"
              @exit-edit="onEditorExit"
              @discarded="onEditorExit"
              @request-import="importExportOpen = true"
            />

            <!-- 纯净阅读态 -->
            <template v-else>
              <h1 class="kb-doc-title">{{ activeDoc.title }}</h1>
              <div class="kb-doc-meta">
                <span>作者：{{ activeDoc.author_name || '成员' }}</span>
                <span>更新：{{ activeDoc.updated_at ? dayjs(activeDoc.updated_at).format('YYYY-MM-DD HH:mm') : '-' }}</span>
                <span>{{ activeDoc.word_count || 0 }} 字 · 约 {{ Math.max(1, Math.ceil((activeDoc.word_count || 0) / 400)) }} 分钟阅读</span>
                <span>阅读 {{ activeDoc.view_count || 0 }}</span>
                <a-tag v-if="activeDoc.acl_mode === 'edit_restricted'" color="gold">🔒 编辑保护</a-tag>
                <a-tag v-else-if="activeDoc.acl_mode === 'view_and_edit_restricted'" color="red">🛡️ 私密文档</a-tag>
                <a-tag v-if="activeDoc.effective_publish_mode === 'manual'" color="orange">手动发布</a-tag>
              </div>

              <KbDocViewer
                ref="viewerRef"
                :doc-id="activeDoc.id"
                :title="activeDoc.title"
                :markdown="activeDoc.content_md"
                :comments="docComments"
                :auto-number-headings="autoNumberHeadings"
                :can-comment="canCommentDoc"
                :highlight-text="highlightQuery"
                :watermark-text="watermarkText"
                @request-edit="enterEdit"
                @annotate-selection="onAnnotateSelection"
                @select-comment="commentsOpen = true"
                @reading-progress="({ percent, activeHeading }) => { readingProgress = percent; activeHeadingLabel = activeHeading }"
              />

              <!-- 底部反向引用 Backlinks -->
              <div v-if="activeDoc.backlinks?.length" class="kb-backlinks">
                <div class="kb-bl-title"><LinkOutlined /> 反向引用（{{ activeDoc.backlinks.length }} 篇文档提及本文）</div>
                <div class="kb-bl-list">
                  <a
                    v-for="bl in activeDoc.backlinks"
                    :key="bl.id"
                    class="kb-bl-chip"
                    @click.prevent="router.push(`/knowledge/docs/${bl.id}`)"
                  >
                    📄 {{ bl.title }} <span>· {{ bl.space_name }}</span>
                  </a>
                </div>
              </div>

              <!-- 页脚互动：👍 有帮助 + 上一篇 / 下一篇 -->
              <div class="kb-doc-footer">
                <a-button :type="activeDoc.is_helpful ? 'primary' : 'default'" size="small" @click="handleToggleHelpful">
                  <LikeFilled v-if="activeDoc.is_helpful" />
                  <LikeOutlined v-else />
                  有帮助（{{ activeDoc.helpful_count || 0 }}）
                </a-button>

                <div class="kb-prev-next">
                  <a v-if="activeDoc.prev_doc" @click.prevent="router.push(`/knowledge/docs/${activeDoc.prev_doc.id}`)">
                    <ArrowLeftOutlined /> {{ activeDoc.prev_doc.title }}
                  </a>
                  <a v-if="activeDoc.next_doc" @click.prevent="router.push(`/knowledge/docs/${activeDoc.next_doc.id}`)">
                    {{ activeDoc.next_doc.title }} <ArrowRightOutlined />
                  </a>
                </div>
              </div>
            </template>
          </div>

          <!-- 情况 2：目录节点导读页 -->
          <div v-else-if="activeDoc && activeDoc.doc_type === 'folder'" class="kb-paper">
            <div class="kb-folder-head">
              <h1><FolderOutlined /> {{ activeDoc.title }}</h1>
              <a-space v-if="canEditSpace">
                <a-button type="primary" size="small" @click="handleCreateNode(activeDoc.id, 'doc')"><PlusOutlined /> 新建子文档</a-button>
                <a-button size="small" @click="handleCreateNode(activeDoc.id, 'folder')"><FolderAddOutlined /> 新建子目录</a-button>
                <a-button v-if="canManageDocAcl" size="small" @click="shareAclOpen = true"><LockOutlined /> 私密子树权限</a-button>
              </a-space>
            </div>
            <a-empty v-if="!activeDoc.children?.length" description="该目录下暂无子文档" />
            <div v-else class="kb-child-grid">
              <div v-for="ch in activeDoc.children" :key="ch.id" class="kb-child-card" @click="router.push(`/knowledge/docs/${ch.id}`)">
                <div class="kb-cc-title">
                  <FolderOutlined v-if="ch.doc_type === 'folder'" />
                  <FileTextOutlined v-else />
                  <strong>{{ ch.title }}</strong>
                </div>
                <div class="kb-cc-summary">{{ ch.summary || (ch.doc_type === 'folder' ? '子目录' : '暂无摘要') }}</div>
              </div>
            </div>
          </div>

          <!-- 情况 3：空间门户导读页 -->
          <div v-else-if="currentSpace" class="kb-paper">
            <div class="kb-portal-hero">
              <div>
                <h1>{{ currentSpace.icon || '📚' }} {{ currentSpace.name }}</h1>
                <p class="kb-portal-desc">{{ currentSpace.description || '欢迎来到本知识空间，可从左侧目录浏览、新建或批量导入文档。' }}</p>
              </div>
              <a-space v-if="canEditSpace">
                <a-button type="primary" @click="handleCreateNode(null, 'doc')"><PlusOutlined /> 新建文档</a-button>
                <a-button @click="importExportOpen = true"><ImportOutlined /> 导入文档</a-button>
              </a-space>
            </div>
            <div v-if="pinnedNodes.length" class="kb-portal-block">
              <h3>📌 置顶必读</h3>
              <div class="kb-child-grid">
                <div v-for="n in pinnedNodes" :key="n.id" class="kb-child-card" @click="handleSelectNode(n)">
                  <div class="kb-cc-title"><FileTextOutlined /> <strong>{{ n.title }}</strong></div>
                </div>
              </div>
            </div>
            <div class="kb-portal-block">
              <h3>🕒 最近更新</h3>
              <a-empty v-if="!recentNodes.length" description="空间尚无文档，点右上角立即新建或导入" />
              <div v-else class="kb-child-grid">
                <div v-for="n in recentNodes" :key="n.id" class="kb-child-card" @click="handleSelectNode(n)">
                  <div class="kb-cc-title">
                    <FileTextOutlined /><strong>{{ n.title }}</strong>
                    <a-tag v-if="n.status === 'draft'">草稿</a-tag>
                  </div>
                  <div class="kb-cc-summary">{{ n.updated_at ? dayjs(n.updated_at).format('YYYY-MM-DD HH:mm') : '' }}</div>
                </div>
              </div>
            </div>
          </div>
        </a-spin>
      </div>
    </main>

    <!-- 全套侧栏与弹窗 -->
    <KbInlineCommentSidebar
      v-if="activeDoc"
      v-model:open="commentsOpen"
      :doc-id="activeDoc.id"
      :doc-markdown="activeDoc.content_md"
      :can-comment="canCommentDoc"
      :can-admin="canAdminSpace"
      :pending-quote="pendingQuote"
      @clear-quote="pendingQuote = null"
      @focus-quote="onFocusQuote"
    />

    <KbRevisionDiffDrawer
      v-if="activeDoc"
      v-model:open="revOpen"
      :doc-id="activeDoc.id"
      :can-edit="activeDoc.can_edit"
      :has-draft="activeDoc.has_unpublished_changes"
      :initial-compare-draft="revCompareDraft"
      @reverted="async () => { if (activeDoc) await loadDoc(activeDoc.id, false, false); if (currentSpace) await loadSpaceTree(currentSpace.id) }"
    />

    <KbAssetManagerDrawer
      v-if="currentSpace"
      v-model:open="assetsOpen"
      :space-id="currentSpace.id"
      :document-id="activeDoc?.id"
      :can-edit="canEditSpace"
      :can-admin="canAdminSpace"
    />

    <KbImportExportModal
      v-if="currentSpace"
      v-model:open="importExportOpen"
      :space-id="currentSpace.id"
      :space-name="currentSpace.name"
      :doc-id="activeDoc?.doc_type === 'doc' ? activeDoc.id : null"
      :doc-title="activeDoc?.title"
      :parent-id="activeDoc?.doc_type === 'folder' ? activeDoc.id : null"
      :can-edit="canEditSpace"
      @imported="loadSpaceTree(currentSpace.id)"
      @open-doc="(id) => router.push(`/knowledge/docs/${id}`)"
    />

    <KbDocShareAclModal
      v-if="activeDoc && currentSpace"
      v-model:open="shareAclOpen"
      :space-id="currentSpace.id"
      :doc-id="activeDoc.id"
      :doc-title="activeDoc.title"
      :can-manage-acl="canManageDocAcl"
      :can-simulate="canAdminSpace"
      :allow-share="currentSpace.allow_share"
      @acl-updated="loadDoc(activeDoc.id, false, false)"
    />

    <KbAskDrawer
      v-model:open="askOpen"
      :space-id="currentSpace?.id"
      :space-name="currentSpace?.name"
    />

    <KbSpaceSettingsModal
      v-model:open="settingsOpen"
      :space="currentSpace"
      @updated="(sp) => { currentSpace = sp; loadSpacesList() }"
    />

    <a-modal v-model:open="trashOpen" title="空间回收站（保留 30 天）" :footer="null" width="560px">
      <a-empty v-if="!trashList.length" description="回收站为空" />
      <div v-else class="kb-trash-list">
        <div v-for="t in trashList" :key="t.id" class="kb-trash-row">
          <div>
            <strong>{{ t.title }}</strong>
            <div class="kb-trash-sub">剩余 {{ t.days_left }} 天 · 删除于 {{ t.deleted_at ? dayjs(t.deleted_at).format('YYYY-MM-DD HH:mm') : '' }}</div>
          </div>
          <a-button size="small" type="primary" ghost @click="handleRestoreTrash(t.id)">恢复</a-button>
        </div>
      </div>
    </a-modal>

    <!-- 统一输入弹窗（取代原生 window.prompt） -->
    <a-modal v-model:open="promptModalOpen" :title="promptModalTitle" ok-text="确定" cancel-text="取消" @ok="confirmPromptModal">
      <a-input v-model:value="promptModalValue" placeholder="请输入名称" @press-enter="confirmPromptModal" />
    </a-modal>

    <!-- 跨空间/目录移动弹窗 -->
    <a-modal v-model:open="moveModalOpen" title="移动文档 / 目录" ok-text="确认移动" cancel-text="取消" @ok="confirmMoveModal">
      <a-form layout="vertical">
        <a-form-item label="目标知识空间">
          <a-select v-model:value="moveDestSpaceId" @change="moveDestParentId = undefined">
            <a-select-option v-for="sp in spaces" :key="sp.id" :value="sp.id">{{ sp.icon || '📚' }} {{ sp.name }}</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item v-if="moveDestSpaceId === currentSpace?.id" label="目标父目录（留空则移至根目录）">
          <a-select v-model:value="moveDestParentId" allow-clear placeholder="空间根目录">
            <a-select-option
              v-for="f in treeNodes.filter((n) => n.doc_type === 'folder' && n.id !== moveTargetDoc?.id)"
              :key="f.id"
              :value="f.id"
            >
              📁 {{ f.title }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 跨空间挂载快捷引用弹窗 -->
    <a-modal v-model:open="shortcutModalOpen" title="跨空间挂载快捷引用（永不提权）" ok-text="挂载快捷方式" cancel-text="取消" @ok="confirmCreateShortcut">
      <p style="font-size: 12.5px; color: rgba(255,255,255,0.6)">
        将「{{ shortcutSourceNode?.title }}」以快捷引用形式挂载到目标空间；原文档更新时所有挂载处同步最新，访问权限 100% 沿用原文档。
      </p>
      <a-select v-model:value="shortcutDestSpaceId" style="width: 100%">
        <a-select-option v-for="sp in spaces" :key="sp.id" :value="sp.id">{{ sp.icon || '📚' }} {{ sp.name }}</a-select-option>
      </a-select>
    </a-modal>

    <!-- 标记过时归档并指定替代文档弹窗 -->
    <a-modal v-model:open="supersedeModalOpen" title="标记文档过时归档" ok-text="确认归档" cancel-text="取消" @ok="handleConfirmSupersede">
      <a-form layout="vertical">
        <a-form-item label="可选：指定替代新文档（读者访问时将引导跳转）">
          <a-select v-model:value="supersedeTargetId" allow-clear show-search option-filter-prop="label" placeholder="不指定替代文档">
            <a-select-option
              v-for="n in treeNodes.filter((x) => x.doc_type === 'doc' && x.id !== activeDoc?.id)"
              :key="n.id"
              :value="n.id"
              :label="n.title"
            >
              📄 {{ n.title }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- Cmd/Ctrl+K 知识库全局速搜面板 -->
    <a-modal v-model:open="quickSearchOpen" title="🔍 知识库速搜（Cmd/Ctrl+K）" :footer="null" width="600px">
      <a-input
        v-model:value="quickSearchQ"
        size="large"
        allow-clear
        placeholder="输入关键词直达命中段落…"
        @input="onQuickSearchInput"
      />
      <a-spin :spinning="quickSearching">
        <div style="max-height: 360px; overflow-y: auto; margin-top: 10px">
          <a-empty v-if="quickSearchQ.trim() && !quickSearchHits.length && !quickSearching" description="未匹配到已发布文档" />
          <div
            v-for="h in quickSearchHits"
            :key="h.id"
            class="kb-trash-row"
            style="cursor: pointer; margin-bottom: 6px"
            @click="quickSearchOpen = false; router.push({ path: `/knowledge/docs/${h.id}`, query: { highlight: quickSearchQ.trim() } })"
          >
            <div>
              <strong>📄 {{ h.title }}</strong> <a-tag>{{ h.space_name }}</a-tag>
              <div class="kb-trash-sub">{{ h.snippet }}</div>
            </div>
          </div>
        </div>
      </a-spin>
    </a-modal>
  </div>
</template>

<style scoped>
.kb-workspace { display: flex; height: 100%; min-height: 0; background: #141414; border: 1px solid #2f2f2f; border-radius: 10px; overflow: hidden; }
.kb-sidebar {
  width: 276px;
  flex-shrink: 0;
  border-right: 1px solid #2f2f2f;
  background: #181818;
  display: flex;
  flex-direction: column;
  transition: width 0.18s ease;
}
.kb-sidebar.collapsed { width: 0; border-right: none; overflow: hidden; }
.kb-sb-top { display: flex; align-items: center; gap: 6px; padding: 10px 10px 8px; border-bottom: 1px solid #2b2b2b; }
.kb-sb-tools { display: flex; align-items: center; gap: 6px; padding: 8px 10px; }
.kb-sb-tree { flex: 1; overflow-y: auto; padding: 4px 8px 12px; }
.kb-sb-foot { display: flex; align-items: center; justify-content: space-between; padding: 8px 10px; border-top: 1px solid #2b2b2b; }
.kb-main { flex: 1; min-width: 0; display: flex; flex-direction: column; background: #1f1f1f; }
.kb-topbar {
  height: 48px;
  flex-shrink: 0;
  position: relative;
  padding: 0 16px;
  border-bottom: 1px solid #2f2f2f;
  background: #1a1a1a;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.kb-progress-line {
  position: absolute;
  top: 0;
  left: 0;
  height: 2px;
  background: #1890ff;
  transition: width 0.12s linear;
}
.kb-batch-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 10px;
  margin: 0 8px 6px;
  background: rgba(24, 144, 255, 0.14);
  border: 1px solid rgba(24, 144, 255, 0.35);
  border-radius: 6px;
  font-size: 12px;
  color: #69b1ff;
}
.kb-tb-left { display: flex; align-items: center; gap: 8px; min-width: 0; flex: 1; }
.kb-crumbs { overflow: hidden; white-space: nowrap; }
.kb-tb-right { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }
.kb-scroll-body { flex: 1; min-height: 0; overflow-y: auto; padding: 24px 32px 64px; }
.kb-paper { max-width: 880px; margin: 0 auto; transition: max-width 0.2s ease; }
.kb-paper.wide { max-width: 1260px; }
.kb-denied-card {
  max-width: 480px;
  margin: 64px auto;
  padding: 32px 24px;
  text-align: center;
  border: 1px solid rgba(250, 173, 20, 0.4);
  background: rgba(250, 173, 20, 0.08);
  border-radius: 12px;
}
.kb-req-form { margin-top: 16px; max-width: 340px; margin-inline: auto; }
.kb-draft-banner, .kb-info-banner, .kb-collab-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 9px 14px;
  margin-bottom: 14px;
  border-radius: 8px;
  font-size: 13px;
}
.kb-draft-banner { background: rgba(250, 173, 20, 0.12); border: 1px solid rgba(250, 173, 20, 0.35); color: #ffc53d; }
.kb-info-banner { background: rgba(24, 144, 255, 0.12); border: 1px solid rgba(24, 144, 255, 0.35); color: #69b1ff; }
.kb-collab-banner { background: rgba(82, 196, 26, 0.12); border: 1px solid rgba(82, 196, 26, 0.35); color: #95de64; }
.kb-doc-title { font-size: 30px; font-weight: 700; color: rgba(255, 255, 255, 0.92); margin: 0 0 10px; line-height: 1.3; }
.kb-doc-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  font-size: 12.5px;
  color: rgba(255, 255, 255, 0.52);
  padding-bottom: 14px;
  margin-bottom: 18px;
  border-bottom: 1px solid #303030;
}
.kb-backlinks {
  margin-top: 32px;
  padding: 14px 16px;
  background: #181818;
  border: 1px solid #303030;
  border-radius: 10px;
}
.kb-bl-title { font-size: 13px; font-weight: 600; color: rgba(255, 255, 255, 0.72); margin-bottom: 8px; }
.kb-bl-list { display: flex; flex-wrap: wrap; gap: 8px; }
.kb-bl-chip {
  padding: 4px 10px;
  background: #262626;
  border: 1px solid #383838;
  border-radius: 6px;
  font-size: 12.5px;
  color: #69b1ff;
}
.kb-bl-chip span { color: rgba(255, 255, 255, 0.45); }
.kb-doc-footer {
  margin-top: 32px;
  padding-top: 16px;
  border-top: 1px solid #303030;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}
.kb-prev-next { display: flex; gap: 18px; font-size: 13px; }
.kb-folder-head, .kb-portal-hero {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 16px;
  margin-bottom: 20px;
  border-bottom: 1px solid #303030;
}
.kb-folder-head h1, .kb-portal-hero h1 { font-size: 24px; margin: 0; color: rgba(255, 255, 255, 0.92); }
.kb-portal-desc { margin: 6px 0 0; color: rgba(255, 255, 255, 0.55); font-size: 13.5px; }
.kb-portal-block { margin-bottom: 24px; }
.kb-portal-block h3 { font-size: 15px; font-weight: 600; color: rgba(255, 255, 255, 0.8); margin-bottom: 12px; }
.kb-child-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: 12px; }
.kb-child-card {
  padding: 14px;
  border: 1px solid #303030;
  border-radius: 10px;
  background: #262626;
  cursor: pointer;
}
.kb-child-card:hover { background: #2c2c2c; border-color: #1890ff; }
.kb-cc-title { display: flex; align-items: center; gap: 6px; color: rgba(255, 255, 255, 0.9); font-size: 14px; }
.kb-cc-summary { margin-top: 6px; font-size: 12px; color: rgba(255, 255, 255, 0.52); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.kb-trash-list { display: flex; flex-direction: column; gap: 8px; max-height: 400px; overflow-y: auto; }
.kb-trash-row { display: flex; align-items: center; justify-content: space-between; padding: 10px 12px; border: 1px solid #303030; border-radius: 8px; }
.kb-trash-sub { font-size: 12px; color: rgba(255, 255, 255, 0.45); margin-top: 2px; }

@media (max-width: 768px) {
  .kb-workspace { position: relative; }
  .kb-sidebar {
    position: absolute;
    z-index: 30;
    left: 0;
    top: 0;
    bottom: 0;
    box-shadow: 4px 0 18px rgba(0, 0, 0, 0.6);
  }
  .kb-scroll-body { padding: 14px 14px 48px; }
}
@media print {
  .kb-sidebar, .kb-topbar, .kb-draft-banner, .kb-info-banner, .kb-collab-banner, .kb-doc-footer { display: none !important; }
  .kb-workspace { height: auto; overflow: visible; background: #fff; border: none; }
  .kb-main { background: #fff; }
  .kb-scroll-body { overflow: visible; padding: 0; }
  .kb-doc-title, .kb-doc-meta { color: #000; }
}
</style>
