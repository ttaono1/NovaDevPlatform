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
  type KbDocDetail,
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

let docRequestSeq = 0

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
  loadingDoc.value = true
  isEditing.value = false
  accessDenied.value = null
  try {
    const doc = await knowledgeApi.getDoc(docId, true)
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
    if (openEdit && doc.can_edit && doc.doc_type === 'doc' && doc.source_type !== 'git_repo') {
      focusTitleOnEdit.value = focusTitle
      isEditing.value = true
    }
  } catch (e: any) {
    if (seq !== docRequestSeq) return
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

async function handleCreateNode(parentId: string | null, docType: 'doc' | 'folder') {
  if (!currentSpace.value) return
  if (docType === 'folder') {
    const folderTitle = window.prompt('请输入目录名称', '新建目录')
    if (!folderTitle || !folderTitle.trim()) return
    const created = await knowledgeApi.createDoc({
      space_id: currentSpace.value.id,
      parent_id: parentId,
      title: folderTitle.trim(),
      doc_type: 'folder',
    })
    await loadSpaceTree(currentSpace.value.id)
    router.push(`/knowledge/docs/${created.id}`)
    return
  }
  const created = await knowledgeApi.createDoc({
    space_id: currentSpace.value.id,
    parent_id: parentId,
    title: '无标题文档',
    doc_type: 'doc',
  })
  await loadSpaceTree(currentSpace.value.id)
  router.push({ path: `/knowledge/docs/${created.id}`, query: { edit: '1', new: '1' } })
}

async function handleRenameNode(node: KbTreeNode) {
  const next = window.prompt('重命名', node.title)
  if (!next || !next.trim() || next.trim() === node.title) return
  await knowledgeApi.updateDocMeta(node.id, { title: next.trim() })
  node.title = next.trim()
  if (activeDoc.value?.id === node.id) activeDoc.value.title = next.trim()
  message.success('已重命名')
}

async function handleDuplicateNode(node: { id: string; title: string }) {
  const copy = await knowledgeApi.duplicateDoc(node.id)
  message.success('已创建可编辑副本')
  if (currentSpace.value) await loadSpaceTree(currentSpace.value.id)
  router.push(`/knowledge/docs/${copy.id}`)
}

async function handleTogglePin(node: KbTreeNode) {
  await knowledgeApi.updateDocMeta(node.id, { is_pinned: !node.is_pinned })
  if (currentSpace.value) await loadSpaceTree(currentSpace.value.id)
  message.success(node.is_pinned ? '已取消置顶' : '已置顶')
}

function handleDeleteNode(node: KbTreeNode) {
  Modal.confirm({
    title: `移入回收站：${node.title}？`,
    content: '文档（及子文档）将移入回收站保留 30 天，期间可随时恢复。',
    okText: '移入回收站',
    okType: 'danger',
    cancelText: '取消',
    async onOk() {
      await knowledgeApi.deleteDoc(node.id)
      message.success('已移入回收站')
      if (currentSpace.value) await loadSpaceTree(currentSpace.value.id)
      if (activeDoc.value?.id === node.id) {
        activeDoc.value = null
        isEditing.value = false
        if (currentSpace.value) router.push(`/knowledge/spaces/${currentSpace.value.id}`)
      }
    },
  })
}

async function handleMoveNode(docId: string, newParentId: string | null, beforeId: string | null) {
  await knowledgeApi.moveDoc(docId, newParentId, beforeId)
  if (currentSpace.value) await loadSpaceTree(currentSpace.value.id)
  message.success('目录位置已更新')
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
  const res = await knowledgeApi.publish(activeDoc.value.id)
  message.success(`已发布 v${res.version_no}`)
  await loadDoc(activeDoc.value.id, false, false)
  if (currentSpace.value) await loadSpaceTree(currentSpace.value.id)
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
      await knowledgeApi.discardDraft(activeDoc.value.id)
      message.success('已放弃未发布修改')
      await loadDoc(activeDoc.value.id, false, false)
    },
  })
}

async function handleToggleFavorite() {
  if (!activeDoc.value) return
  const res = await knowledgeApi.toggleFavorite(activeDoc.value.id)
  activeDoc.value.is_favorite = res.is_favorite
  message.success(res.is_favorite ? '已加入收藏' : '已取消收藏')
}

async function handleToggleHelpful() {
  if (!activeDoc.value) return
  const res = await knowledgeApi.toggleHelpful(activeDoc.value.id)
  activeDoc.value.is_helpful = res.is_helpful
  activeDoc.value.helpful_count = res.helpful_count
}

async function handleToggleAutoNumber() {
  if (!activeDoc.value) return
  const next = !autoNumberHeadings.value
  await knowledgeApi.updateDocMeta(activeDoc.value.id, { doc_settings: { auto_number_headings: next } })
  activeDoc.value.doc_settings = { ...(activeDoc.value.doc_settings || {}), auto_number_headings: next }
  message.success(next ? '已开启自动多级章节编号' : '已关闭自动章节编号')
}

async function handleTogglePublishMode() {
  if (!activeDoc.value) return
  const next = activeDoc.value.effective_publish_mode === 'auto' ? 'manual' : 'auto'
  await knowledgeApi.updateDocMeta(activeDoc.value.id, { publish_mode: next })
  activeDoc.value.publish_mode = next
  activeDoc.value.effective_publish_mode = next
  message.success(next === 'manual' ? '已切换为手动发布模式' : '已切换为自动发布模式')
}

async function handleMarkReviewed() {
  if (!activeDoc.value) return
  await knowledgeApi.reviewDoc(activeDoc.value.id, activeDoc.value.review_cycle_days || 90)
  message.success('已确认文档内容有效，保鲜期已续期 90 天')
  await loadDoc(activeDoc.value.id, false, false)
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
  trashList.value = await knowledgeApi.listTrash(currentSpace.value.id)
}

async function handleRestoreTrash(id: string) {
  await knowledgeApi.restoreDoc(id)
  message.success('已恢复文档')
  if (currentSpace.value) {
    trashList.value = await knowledgeApi.listTrash(currentSpace.value.id)
    await loadSpaceTree(currentSpace.value.id)
  }
}

function onGlobalKeydown(e: KeyboardEvent) {
  if ((e.metaKey || e.ctrlKey) && e.key === '\\') {
    e.preventDefault()
    sidebarCollapsed.value = !sidebarCollapsed.value
  } else if (
    !isEditing.value &&
    e.key.toLowerCase() === 'e' &&
    !e.metaKey &&
    !e.ctrlKey &&
    !e.altKey &&
    document.activeElement?.tagName !== 'INPUT' &&
    document.activeElement?.tagName !== 'TEXTAREA'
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
      </div>

      <div class="kb-sb-tree">
        <a-spin :spinning="loadingTree">
          <KbDocTree
            :nodes="treeNodes"
            :active-id="activeDoc?.id"
            :can-edit="canEditSpace"
            :can-admin="canAdminSpace"
            :filter-text="treeFilter"
            @select="handleSelectNode"
            @create="handleCreateNode"
            @rename="handleRenameNode"
            @duplicate="handleDuplicateNode"
            @toggle-pin="handleTogglePin"
            @delete="handleDeleteNode"
            @move="handleMoveNode"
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
          </a-breadcrumb>
        </div>

        <div class="kb-tb-right">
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
            <!-- 代码仓只读镜像横幅 -->
            <div v-if="activeDoc.source_type === 'git_repo'" class="kb-info-banner">
              <span>📦 本文档为代码仓只读镜像（支持划词批注与评论，下次同步自动更新）</span>
              <a-button size="small" @click="handleDuplicateNode({ id: activeDoc.id, title: activeDoc.title })">
                复制为可编辑副本
              </a-button>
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
                :markdown="activeDoc.content_md"
                :auto-number-headings="autoNumberHeadings"
                :can-comment="canCommentDoc"
                :highlight-text="highlightQuery"
                :watermark-text="watermarkText"
                @request-edit="enterEdit"
                @annotate-selection="onAnnotateSelection"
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
      @reverted="loadDoc(activeDoc.id, false, false)"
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
  padding: 0 16px;
  border-bottom: 1px solid #2f2f2f;
  background: #1a1a1a;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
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

@media print {
  .kb-sidebar, .kb-topbar, .kb-draft-banner, .kb-info-banner, .kb-collab-banner, .kb-doc-footer { display: none !important; }
  .kb-workspace { height: auto; overflow: visible; background: #fff; border: none; }
  .kb-main { background: #fff; }
  .kb-scroll-body { overflow: visible; padding: 0; }
  .kb-doc-title, .kb-doc-meta { color: #000; }
}
</style>
