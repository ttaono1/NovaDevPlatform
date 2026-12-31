<script setup lang="ts">
/**
 * 知识库 TipTap v3 + Yjs 实时协同双模编辑器（独立异步 chunk `kb-editor`）
 * - 多人零锁实时协同（Y.Doc + IndexeddbPersistence + 一次性 collab-ticket WebSocket + pycrdt 服务端 WAL 合并）
 * - 多人在线（≥2 人）自动锁定 Markdown 源码模式为只读防纯文本覆盖
 * - collab_epoch 代次校验：服务端回滚/重置时自动清空旧 IndexedDB 防反扑
 * - Ctrl+V / 拖拽 / 按钮非阻塞受控图片上传 + 未传完关闭标签页拦截
 * - 内嵌 /ai 写作美化副驾驶（排版美化 / 摘要 / 生成 Mermaid / 提取 Todo）与 [[ 站内双链速插
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { EditorContent, useEditor } from '@tiptap/vue-3'
import StarterKit from '@tiptap/starter-kit'
import Collaboration from '@tiptap/extension-collaboration'
import CollaborationCaret from '@tiptap/extension-collaboration-caret'
import { Table } from '@tiptap/extension-table'
import TableRow from '@tiptap/extension-table-row'
import TableHeader from '@tiptap/extension-table-header'
import TableCell from '@tiptap/extension-table-cell'
import TaskList from '@tiptap/extension-task-list'
import TaskItem from '@tiptap/extension-task-item'
import Highlight from '@tiptap/extension-highlight'
import Image from '@tiptap/extension-image'
import Placeholder from '@tiptap/extension-placeholder'
import * as Y from 'yjs'
import { IndexeddbPersistence } from 'y-indexeddb'
import { Awareness, applyAwarenessUpdate, encodeAwarenessUpdate } from 'y-protocols/awareness'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import TurndownService from 'turndown'
import { message, Modal } from 'ant-design-vue'
import {
  CheckOutlined,
  CloudUploadOutlined,
  CodeOutlined,
  LinkOutlined,
  PictureOutlined,
  RobotOutlined,
  RollbackOutlined,
  SaveOutlined,
  TableOutlined,
} from '@ant-design/icons-vue'
import { useUserStore } from '@/stores/user'
import { knowledgeApi, type KbOnlinePeer, type KbSearchHit } from '../api/knowledgeApi'

const props = defineProps<{
  docId: string
  spaceId: string
  projectId?: string | null
  initialTitle: string
  initialContentJson: Record<string, any> | null
  initialEpoch?: number
  publishMode: 'auto' | 'manual'
  status: 'draft' | 'published' | 'archived'
  focusTitleOnMount?: boolean
}>()

const emit = defineEmits<{
  (e: 'title-change', title: string): void
  (e: 'saved', payload: { published: boolean; version_no: number; collab_epoch: number }): void
  (e: 'exit-edit'): void
  (e: 'discarded'): void
  (e: 'request-import'): void
}>()

const userStore = useUserStore()
const titleInputRef = ref<HTMLInputElement | null>(null)
const imgInputRef = ref<HTMLInputElement | null>(null)
const replaceImgInputRef = ref<HTMLInputElement | null>(null)
const localTitle = ref(props.initialTitle || '无标题文档')
const epoch = ref(props.initialEpoch || 1)
const syncState = ref<'idle' | 'dirty' | 'saving' | 'saved' | 'error'>('idle')
const publishing = ref(false)
const changeSummary = ref('')
const sourceMode = ref(false)
const markdownSource = ref('')
const pendingUploads = ref(0)

// Yjs 协同 + Awareness 实时彩色光标
const collabStatus = ref<'connecting' | 'connected' | 'offline'>('connecting')
const onlinePeers = ref<KbOnlinePeer[]>([])
const onlineEditors = ref(1)
const ydoc = new Y.Doc()
const awareness = new Awareness(ydoc)
const PALETTE = ['#2563eb', '#16a34a', '#d97706', '#db2777', '#7c3aed', '#0891b2', '#ea580c', '#4f46e5']
const selfName = userStore.userInfo?.full_name || userStore.userInfo?.username || '协作者'
const selfUid = String(userStore.userInfo?.id || selfName)
const selfColor = PALETTE[Array.from(selfUid).reduce((a, ch) => a + ch.charCodeAt(0), 0) % PALETTE.length]
let idbProvider: IndexeddbPersistence | null = null
let ws: WebSocket | null = null
let pingTimer: number | null = null
let saveTimer: number | null = null
let seededFromInitial = false
let unmounted = false

// 超链接 Popover（替换 window.prompt）
const linkPopoverOpen = ref(false)
const linkUrlInput = ref('')

// /ai 写作副驾驶 + Diff 确认 + Todo 批量建任务 + [[ 双链插入 + / 命令菜单
const aiLoading = ref(false)
const aiPrompt = ref('')
const beautifyPreviewOpen = ref(false)
const beautifyOldMd = ref('')
const beautifyNewMd = ref('')
const todosModalOpen = ref(false)
const extractedTodos = ref<string[]>([])
const selectedTodos = ref<string[]>([])
const creatingTasks = ref(false)
const linkQuery = ref('')
const linkHits = ref<KbSearchHit[]>([])
const slashOpen = ref(false)
const slashFilter = ref('')

const CELL_BG_TOKENS = [
  { key: '', label: '清除', preview: 'transparent' },
  { key: 'tint-blue', label: '浅蓝', preview: 'rgba(24, 144, 255, 0.22)' },
  { key: 'tint-green', label: '浅绿', preview: 'rgba(82, 196, 26, 0.22)' },
  { key: 'tint-amber', label: '浅黄', preview: 'rgba(250, 173, 20, 0.24)' },
  { key: 'tint-red', label: '浅红', preview: 'rgba(255, 77, 79, 0.22)' },
  { key: 'tint-purple', label: '浅紫', preview: 'rgba(146, 84, 222, 0.22)' },
]

const SLASH_ITEMS: Array<{ key: string; label: string; keywords: string; desc: string }> = [
  { key: 'h1', label: 'H1 一级标题', keywords: 'h1 bt biaoti title', desc: '章节主标题' },
  { key: 'h2', label: 'H2 二级标题', keywords: 'h2 bt biaoti', desc: '小节标题' },
  { key: 'h3', label: 'H3 三级标题', keywords: 'h3 bt biaoti', desc: '子节标题' },
  { key: 'table', label: '📊 插入表格', keywords: 'bg table biaoge', desc: '3×3 可拖拽列宽表格' },
  { key: 'code', label: '💻 代码块', keywords: 'dm code daima', desc: '多语言代码块' },
  { key: 'mermaid', label: '📈 Mermaid 流程图', keywords: 'mmd mermaid liuchengtu chart', desc: '架构/时序/流程图' },
  { key: 'callout', label: '💡 提示高亮框 (Callout)', keywords: 'ts callout note tip tishi', desc: 'GitHub Alerts 标准提示框' },
  { key: 'task', label: '☑️ 待办清单', keywords: 'todo task daiban', desc: '可勾选任务清单' },
  { key: 'hr', label: '➖ 分割线', keywords: 'hr fgx divider', desc: '水平分割线' },
  { key: 'ai_beautify', label: '✨ /ai 一键排版美化', keywords: 'ai beautify paiban', desc: 'AI 结构化整理正文（含 Diff 预览）' },
  { key: 'ai_mermaid', label: '🤖 /ai 生成 Mermaid 图', keywords: 'ai mmd mermaid shengtu', desc: '用自然语言生成流程图' },
]

const filteredSlashItems = computed(() => {
  const kw = slashFilter.value.trim().toLowerCase()
  if (!kw) return SLASH_ITEMS
  return SLASH_ITEMS.filter((it) => it.label.toLowerCase().includes(kw) || it.keywords.includes(kw))
})

const turndown: any = new TurndownService({
  headingStyle: 'atx',
  codeBlockStyle: 'fenced',
  bulletListMarker: '-',
})
// 扩展 Turndown 规则：源码切换时无损保留 GFM 表格、待办清单、高亮标记与代码块语言
turndown.addRule('gfmTable', {
  filter: 'table',
  replacement: (_content: string, node: any) => {
    const rows = Array.from(node.querySelectorAll('tr') || []) as HTMLElement[]
    if (!rows.length) return ''
    const mat = rows.map((tr) =>
      Array.from(tr.querySelectorAll('th,td')).map((c) => (c.textContent || '').replace(/\s+/g, ' ').trim().replace(/\|/g, '\\|')),
    )
    const cols = Math.max(...mat.map((r) => r.length), 1)
    const norm = mat.map((r) => [...r, ...Array(Math.max(0, cols - r.length)).fill('')])
    const hdr = `| ${norm[0].join(' | ')} |`
    const sep = `| ${Array(cols).fill('---').join(' | ')} |`
    const body = norm.slice(1).map((r) => `| ${r.join(' | ')} |`)
    return `\n\n${[hdr, sep, ...body].join('\n')}\n\n`
  },
})
turndown.addRule('taskListItem', {
  filter: (node: any) => node.nodeName === 'LI' && node.getAttribute?.('data-type') === 'taskItem',
  replacement: (content: string, node: any) => {
    const checked = node.getAttribute?.('data-checked') === 'true'
    return `- [${checked ? 'x' : ' '}] ${content.trim()}\n`
  },
})
turndown.addRule('highlightMark', {
  filter: 'mark',
  replacement: (content: string) => `==${content}==`,
})
turndown.addRule('fencedCodeWithLang', {
  filter: (node: any) => node.nodeName === 'PRE' && node.firstChild?.nodeName === 'CODE',
  replacement: (_content: string, node: any) => {
    const code = node.firstChild as HTMLElement
    const cls = code.className || ''
    const m = cls.match(/language-([a-zA-Z0-9_+#-]+)/)
    const lang = m ? m[1] : ''
    return `\n\n\`\`\`${lang}\n${code.textContent || ''}\n\`\`\`\n\n`
  },
})

const SemanticTableCell = TableCell.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      backgroundColor: {
        default: null,
        parseHTML: (el) => el.getAttribute('data-bg') || null,
        renderHTML: (attrs) => (attrs.backgroundColor ? { 'data-bg': attrs.backgroundColor } : {}),
      },
      textAlign: {
        default: null,
        parseHTML: (el) => el.style.textAlign || null,
        renderHTML: (attrs) => (attrs.textAlign ? { style: `text-align: ${attrs.textAlign}` } : {}),
      },
    }
  },
})

const SemanticTableHeader = TableHeader.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      backgroundColor: {
        default: null,
        parseHTML: (el) => el.getAttribute('data-bg') || null,
        renderHTML: (attrs) => (attrs.backgroundColor ? { 'data-bg': attrs.backgroundColor } : {}),
      },
      textAlign: {
        default: null,
        parseHTML: (el) => el.style.textAlign || null,
        renderHTML: (attrs) => (attrs.textAlign ? { style: `text-align: ${attrs.textAlign}` } : {}),
      },
    }
  },
})

const RichImage = Image.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      width: {
        default: null,
        parseHTML: (el) => el.getAttribute('width') || el.style.width || null,
        renderHTML: (attrs) => (attrs.width ? { style: `width: ${attrs.width}` } : {}),
      },
      align: {
        default: 'left',
        parseHTML: (el) => el.getAttribute('data-align') || 'left',
        renderHTML: (attrs) => ({ 'data-align': attrs.align || 'left' }),
      },
    }
  },
})

const QUICK_TEMPLATES: Array<{ key: string; label: string; headings: string[] }> = [
  { key: 'prd', label: '📋 PRD 需求', headings: ['背景与目标', '用户与场景', '需求详述', '验收标准（DoD）', '风险与依赖'] },
  { key: 'design', label: '🏗️ 技术方案', headings: ['背景', '目标与非目标', '总体方案', '关键设计', '风险与回滚', '测试策略'] },
  { key: 'postmortem', label: '🐛 缺陷复盘', headings: ['现象', '影响范围', '根因分析', '修复方案', '预防与改进'] },
  { key: 'troubleshoot', label: '🔌 接口排障', headings: ['问题现象', '环境信息', '排查步骤', '解决方案', '相关链接'] },
  { key: 'meeting', label: '📝 会议纪要', headings: ['会议信息', '议题与结论', '行动项（Todo）'] },
]

function u8ToB64(u8: Uint8Array): string {
  let bin = ''
  for (let i = 0; i < u8.length; i++) bin += String.fromCharCode(u8[i])
  return btoa(bin)
}

function b64ToU8(b64: string): Uint8Array {
  const bin = atob(b64)
  const arr = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i)
  return arr
}

const editor = useEditor({
  extensions: [
    StarterKit.configure({
      heading: { levels: [1, 2, 3, 4] },
      link: { openOnClick: false, autolink: true },
      undoRedo: false, // 由 Yjs Collaboration 本地 UndoManager 独立接管（多人撤销互不误伤）
    }),
    Collaboration.configure({ document: ydoc }),
    CollaborationCaret.configure({
      provider: { awareness },
      user: { name: selfName, color: selfColor },
    }),
    Table.configure({ resizable: true }),
    TableRow,
    SemanticTableHeader,
    SemanticTableCell,
    TaskList,
    TaskItem.configure({ nested: true }),
    Highlight.configure({ multicolor: true }),
    RichImage,
    Placeholder.configure({
      placeholder: '开始协同写作… 输入 / 唤出快捷块菜单，支持 Ctrl+V 批量贴图与 /ai 副驾驶',
    }),
  ],
  editorProps: {
    handleKeyDown: (_view, event) => {
      if (event.key === '/' && !event.ctrlKey && !event.metaKey && !event.altKey) {
        slashFilter.value = ''
        slashOpen.value = true
      } else if (event.key === 'Escape' && slashOpen.value) {
        slashOpen.value = false
        return true
      }
      return false
    },
    handlePaste: (_view, event) => {
      const items = event.clipboardData?.items
      if (!items) return false
      const imgFiles: File[] = []
      for (const it of Array.from(items)) {
        if (it.type.startsWith('image/')) {
          const file = it.getAsFile()
          if (file) imgFiles.push(file)
        }
      }
      if (imgFiles.length) {
        event.preventDefault()
        void enqueueImageUploads(imgFiles)
        return true
      }
      return false
    },
    handleDrop: (_view, event) => {
      const files = event.dataTransfer?.files
      if (!files?.length) return false
      const imgs = Array.from(files).filter((f) => f.type.startsWith('image/'))
      if (!imgs.length) return false
      event.preventDefault()
      void enqueueImageUploads(imgs)
      return true
    },
  },
  onUpdate: () => {
    scheduleAutoSave()
  },
})

const isBodyEmpty = computed(() => Boolean(editor.value?.isEmpty))
const isInTable = computed(() => Boolean(editor.value?.isActive('table')))
const isImageSelected = computed(() => Boolean(editor.value?.isActive('image')))
const isMultiUserOnline = computed(() => onlineEditors.value >= 2)

function seedInitialContentIfEmpty() {
  if (seededFromInitial || !editor.value) return
  seededFromInitial = true
  const frag = ydoc.getXmlFragment('default')
  if (frag.length === 0 && props.initialContentJson) {
    editor.value.commands.setContent(props.initialContentJson, { emitUpdate: false })
  }
}

function attachIndexedDb(targetEpoch: number) {
  idbProvider?.destroy()
  const idbName = `novadev-kb-${props.docId}-e${targetEpoch}`
  try {
    idbProvider = new IndexeddbPersistence(idbName, ydoc)
  } catch {
    idbProvider = null
  }
}

async function connectCollab() {
  ydoc.on('update', (update: Uint8Array, origin: any) => {
    if (origin === 'remote') return
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'yjs_update', epoch: epoch.value, update_b64: u8ToB64(update) }))
    }
  })

  awareness.on('update', ({ added, updated, removed }: { added: number[]; updated: number[]; removed: number[] }, origin: any) => {
    if (origin === 'remote') return
    const changed = [...added, ...updated, ...removed]
    if (!changed.length || !ws || ws.readyState !== WebSocket.OPEN) return
    try {
      const u8 = encodeAwarenessUpdate(awareness, changed)
      ws.send(JSON.stringify({ type: 'awareness', update_b64: u8ToB64(u8) }))
    } catch {
      // 忽略
    }
  })

  try {
    // 1. 先向服务端获取权威 collab_epoch 与一次性票据，杜绝先开旧代次 IndexedDB 导致反扑覆盖
    const tk = await knowledgeApi.createCollabTicket(props.docId)
    if (unmounted) return
    const serverEpoch = tk.epoch || 1
    if (serverEpoch > (props.initialEpoch || 1)) {
      // 清理已知旧代次缓存
      for (let oldE = 1; oldE < serverEpoch; oldE++) {
        try {
          window.indexedDB?.deleteDatabase(`novadev-kb-${props.docId}-e${oldE}`)
        } catch {
          // 忽略
        }
      }
    }
    epoch.value = serverEpoch
    onlinePeers.value = tk.peers || []
    attachIndexedDb(serverEpoch)

    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const wsUrl = `${proto}//${window.location.host}/api/v1/knowledge/ws/collab/${props.docId}?ticket=${encodeURIComponent(tk.ticket)}`
    ws = new WebSocket(wsUrl)
    ws.onopen = () => {
      collabStatus.value = 'connected'
      pingTimer = window.setInterval(() => {
        if (ws?.readyState === WebSocket.OPEN) ws.send('{"type":"ping"}')
      }, 25000)
    }
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data)
        if (msg.type === 'init') {
          if (msg.epoch && msg.epoch > epoch.value) {
            idbProvider?.clearData().catch(() => {})
            epoch.value = msg.epoch
            attachIndexedDb(msg.epoch)
          }
          if (msg.state_b64) {
            Y.applyUpdate(ydoc, b64ToU8(msg.state_b64), 'remote')
          }
          onlinePeers.value = msg.peers || []
          onlineEditors.value = msg.online_editors || 1
          seedInitialContentIfEmpty()
        } else if (msg.type === 'yjs_update' && msg.update_b64) {
          Y.applyUpdate(ydoc, b64ToU8(msg.update_b64), 'remote')
        } else if (msg.type === 'awareness' && msg.update_b64) {
          applyAwarenessUpdate(awareness, b64ToU8(msg.update_b64), 'remote')
        } else if (msg.type === 'presence') {
          onlinePeers.value = msg.peers || []
          onlineEditors.value = msg.online_editors || 1
        } else if (msg.type === 'epoch_reset') {
          message.warning('文档已被回滚或重置，正在刷新至最新版本…')
          idbProvider?.clearData().catch(() => {})
          emit('discarded')
        } else if (msg.type === 'permission_revoked') {
          message.error(msg.reason || '权限已变更，已退出编辑态')
          emit('exit-edit')
        }
      } catch {
        // 忽略非法帧
      }
    }
    ws.onclose = () => {
      collabStatus.value = 'offline'
      seedInitialContentIfEmpty()
    }
    ws.onerror = () => {
      collabStatus.value = 'offline'
      seedInitialContentIfEmpty()
    }
  } catch {
    attachIndexedDb(epoch.value)
    collabStatus.value = 'offline'
    seedInitialContentIfEmpty()
  }
}

// 3 路并发受控图片上传队列（多图粘贴/拖拽非阻塞）
const uploadQueue: File[] = []
let activeUploadWorkers = 0
async function enqueueImageUploads(files: File[]) {
  uploadQueue.push(...files)
  pendingUploads.value += files.length
  while (activeUploadWorkers < 3 && uploadQueue.length > 0) {
    activeUploadWorkers += 1
    void (async () => {
      try {
        while (uploadQueue.length > 0) {
          const f = uploadQueue.shift()!
          try {
            const asset = await knowledgeApi.uploadAsset(props.spaceId, f, props.docId)
            editor.value?.chain().focus().setImage({ src: asset.url, alt: asset.file_name }).run()
            scheduleAutoSave()
          } catch (e: any) {
            message.error(e?.response?.data?.detail || `图片上传失败：${f.name}`)
          } finally {
            pendingUploads.value = Math.max(0, pendingUploads.value - 1)
          }
        }
      } finally {
        activeUploadWorkers = Math.max(0, activeUploadWorkers - 1)
      }
    })()
  }
}

function onPickImageFile(e: Event) {
  const input = e.target as HTMLInputElement
  const files = Array.from(input.files || [])
  if (files.length) void enqueueImageUploads(files)
  input.value = ''
}

function updateSelectedImageAttr(patch: Record<string, any>) {
  editor.value?.chain().focus().updateAttributes('image', patch).run()
  scheduleAutoSave()
}

async function onReplaceSelectedImage(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || !editor.value) return
  const attrs = editor.value.getAttributes('image') || {}
  const src: string = attrs.src || ''
  const aidMatch = src.match(/\/api\/v1\/knowledge\/assets\/([0-9a-fA-F-]{36})/)
  pendingUploads.value += 1
  try {
    const asset = aidMatch
      ? await knowledgeApi.replaceAsset(aidMatch[1], file)
      : await knowledgeApi.uploadAsset(props.spaceId, file, props.docId)
    const bust = `${asset.url}${asset.url.includes('?') ? '&' : '?'}t=${Date.now()}`
    editor.value.chain().focus().updateAttributes('image', { src: bust, alt: asset.file_name }).run()
    message.success('图片已替换（原有尺寸与对齐已保留）')
    scheduleAutoSave()
  } catch (err: any) {
    message.error(err?.response?.data?.detail || '替换图片失败')
  } finally {
    pendingUploads.value = Math.max(0, pendingUploads.value - 1)
  }
}

function scheduleAutoSave() {
  syncState.value = 'dirty'
  if (saveTimer) window.clearTimeout(saveTimer)
  saveTimer = window.setTimeout(() => {
    void persistDraft(false)
  }, 1800)
}

function applyMarkdownToEditor(md: string) {
  const rawHtml = marked.parse(md || '', { gfm: true, breaks: true }) as string
  const safeHtml = DOMPurify.sanitize(rawHtml, { USE_PROFILES: { html: true }, ADD_TAGS: ['details', 'summary'] })
  editor.value?.commands.setContent(safeHtml, { emitUpdate: false })
}

function toggleSourceMode() {
  const ed = editor.value
  if (!ed) return
  if (!sourceMode.value) {
    markdownSource.value = turndown.turndown(ed.getHTML())
    sourceMode.value = true
  } else {
    if (!isMultiUserOnline.value) {
      applyMarkdownToEditor(markdownSource.value)
      scheduleAutoSave()
    }
    sourceMode.value = false
  }
}

async function persistDraft(finalize: boolean): Promise<boolean> {
  if (saveTimer) {
    window.clearTimeout(saveTimer)
    saveTimer = null
  }
  syncState.value = 'saving'
  try {
    if (sourceMode.value && !isMultiUserOnline.value) {
      applyMarkdownToEditor(markdownSource.value)
    }
    const res = await knowledgeApi.saveDraft(props.docId, {
      title: localTitle.value.trim() || '无标题文档',
      content_json: (editor.value?.getJSON() as Record<string, any>) || { type: 'doc', content: [] },
      base_epoch: epoch.value,
      finalize,
      change_summary: changeSummary.value.trim() || undefined,
    })
    epoch.value = res.collab_epoch
    syncState.value = 'saved'
    emit('saved', { published: res.published, version_no: res.version_no, collab_epoch: res.collab_epoch })
    return true
  } catch (e: any) {
    syncState.value = 'error'
    message.error(e?.response?.data?.detail || '保存失败')
    return false
  }
}

async function handleFinishEdit() {
  if (pendingUploads.value > 0) {
    message.warning('还有图片正在上传，请稍候 1 秒再完成')
    return
  }
  publishing.value = true
  try {
    const ok = await persistDraft(props.publishMode === 'auto')
    if (ok) {
      message.success(props.publishMode === 'auto' ? '已自动发布最新内容' : '已保存草稿')
      emit('exit-edit')
    }
  } finally {
    publishing.value = false
  }
}

async function handleManualPublish() {
  publishing.value = true
  try {
    const ok = await persistDraft(false)
    if (!ok) return
    const res = await knowledgeApi.publish(props.docId, changeSummary.value.trim() || undefined)
    changeSummary.value = ''
    message.success(`已发布 v${res.version_no}`)
    emit('saved', { published: true, version_no: res.version_no, collab_epoch: epoch.value })
    emit('exit-edit')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '发布失败')
  } finally {
    publishing.value = false
  }
}

function handleDiscardDraft() {
  Modal.confirm({
    title: '放弃未发布修改？',
    content: '将丢弃当前草稿并恢复至线上已发布版本，同时重置在线协同缓存。',
    okText: '确认放弃',
    okType: 'danger',
    cancelText: '取消',
    async onOk() {
      await knowledgeApi.discardDraft(props.docId)
      await idbProvider?.clearData().catch(() => {})
      syncState.value = 'idle'
      message.success('已恢复至线上版本')
      emit('discarded')
    },
  })
}

async function runAiAction(action: 'beautify' | 'summarize' | 'mermaid' | 'extract_todos') {
  const ed = editor.value
  if (!ed) return
  const currentText = turndown.turndown(ed.getHTML())
  aiLoading.value = true
  try {
    const res = await knowledgeApi.runCopilot({
      action,
      text: currentText,
      instruction: aiPrompt.value.trim() || undefined,
    })
    if (action === 'beautify' && res.markdown) {
      beautifyOldMd.value = currentText
      beautifyNewMd.value = res.markdown
      beautifyPreviewOpen.value = true
    } else if (action === 'mermaid' && res.mermaid) {
      ed.chain().focus().insertContent({
        type: 'codeBlock',
        attrs: { language: 'mermaid' },
        content: [{ type: 'text', text: res.mermaid }],
      }).run()
      scheduleAutoSave()
      message.success('已插入 Mermaid 图表块（退出编辑即可查看渲染图）')
    } else if (action === 'summarize' && res.summary) {
      Modal.info({
        title: 'AI 提炼摘要与推荐标签',
        content: `${res.summary}${res.tags?.length ? `\n\n推荐标签：${res.tags.join(' / ')}` : ''}`,
      })
    } else if (action === 'extract_todos') {
      const list: string[] = res.todos || []
      if (!list.length) {
        message.info('未在文档中识别到待办行动项')
      } else {
        extractedTodos.value = list
        selectedTodos.value = [...list]
        todosModalOpen.value = true
      }
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || 'AI 副驾驶调用失败')
  } finally {
    aiLoading.value = false
  }
}

async function searchDocsForLink() {
  const q = linkQuery.value.trim()
  if (!q) {
    linkHits.value = []
    return
  }
  linkHits.value = await knowledgeApi.search({ q, limit: 8 }).catch(() => [])
}

function insertWikiLink(hit: KbSearchHit) {
  editor.value
    ?.chain()
    .focus()
    .insertContent([
      {
        type: 'text',
        text: `📄 ${hit.title}`,
        marks: [{ type: 'link', attrs: { href: `/knowledge/docs/${hit.id}` } }],
      },
      { type: 'text', text: ' ' },
    ])
    .run()
  scheduleAutoSave()
}

function applyTemplate(tpl: { headings: string[] }) {
  const content: any[] = []
  for (const h of tpl.headings) {
    content.push({ type: 'heading', attrs: { level: 2 }, content: [{ type: 'text', text: h }] })
    content.push({ type: 'paragraph' })
  }
  editor.value?.commands.setContent({ type: 'doc', content })
  editor.value?.commands.focus('end')
  scheduleAutoSave()
}

function confirmApplyBeautify() {
  applyMarkdownToEditor(beautifyNewMd.value)
  beautifyPreviewOpen.value = false
  scheduleAutoSave()
  message.success('已应用 AI 结构化排版')
}

async function handleCreateTasksFromTodos() {
  if (!selectedTodos.value.length) {
    message.warning('请至少勾选 1 条行动项')
    return
  }
  creatingTasks.value = true
  try {
    const res = await knowledgeApi.todosToTasks(props.docId, {
      todos: selectedTodos.value,
      project_id: props.projectId || undefined,
    })
    message.success(`已成功转为 ${res.count} 条研发任务`)
    todosModalOpen.value = false
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '转为研发任务失败（请确认文档在项目空间下）')
  } finally {
    creatingTasks.value = false
  }
}

function executeSlashItem(key: string) {
  const ed = editor.value
  slashOpen.value = false
  if (!ed) return
  // 移除触发用的 "/" 字符
  const { from } = ed.state.selection
  if (from > 1 && ed.state.doc.textBetween(from - 1, from) === '/') {
    ed.chain().focus().deleteRange({ from: from - 1, to: from }).run()
  }
  if (key === 'h1') ed.chain().focus().toggleHeading({ level: 1 }).run()
  else if (key === 'h2') ed.chain().focus().toggleHeading({ level: 2 }).run()
  else if (key === 'h3') ed.chain().focus().toggleHeading({ level: 3 }).run()
  else if (key === 'table') ed.chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run()
  else if (key === 'code') ed.chain().focus().toggleCodeBlock().run()
  else if (key === 'mermaid') {
    ed.chain().focus().insertContent({
      type: 'codeBlock',
      attrs: { language: 'mermaid' },
      content: [{ type: 'text', text: 'flowchart TD\n    A[开始] --> B[核心处理]\n    B --> C[完成]' }],
    }).run()
  } else if (key === 'callout') {
    ed.chain().focus().insertContent({
      type: 'blockquote',
      content: [{ type: 'paragraph', content: [{ type: 'text', text: '[!NOTE] 在此输入重点提示说明…' }] }],
    }).run()
  } else if (key === 'task') ed.chain().focus().toggleTaskList().run()
  else if (key === 'hr') ed.chain().focus().setHorizontalRule().run()
  else if (key === 'ai_beautify') void runAiAction('beautify')
  else if (key === 'ai_mermaid') void runAiAction('mermaid')
}

function openLinkPopover() {
  linkUrlInput.value = editor.value?.getAttributes('link').href || ''
  linkPopoverOpen.value = true
}

function applyLinkUrl() {
  const ed = editor.value
  linkPopoverOpen.value = false
  if (!ed) return
  const url = linkUrlInput.value.trim()
  if (!url) {
    ed.chain().focus().extendMarkRange('link').unsetLink().run()
    return
  }
  ed.chain().focus().extendMarkRange('link').setLink({ href: url }).run()
  scheduleAutoSave()
}

function setCellBg(token: string) {
  editor.value?.chain().focus().setCellAttribute('backgroundColor', token || null).run()
  scheduleAutoSave()
}

function setCellAlign(align: 'left' | 'center' | 'right') {
  editor.value?.chain().focus().setCellAttribute('textAlign', align).run()
  scheduleAutoSave()
}

function onTitleInput() {
  emit('title-change', localTitle.value)
  scheduleAutoSave()
}

function handleKeydown(e: KeyboardEvent) {
  if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
    e.preventDefault()
    if (props.publishMode === 'manual') void handleManualPublish()
    else void handleFinishEdit()
  } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
    e.preventDefault()
    void persistDraft(false)
  }
}

function handleBeforeUnload(e: BeforeUnloadEvent) {
  if (syncState.value === 'dirty' || syncState.value === 'saving' || pendingUploads.value > 0) {
    e.preventDefault()
    e.returnValue = ''
  }
}

onMounted(async () => {
  window.addEventListener('keydown', handleKeydown)
  window.addEventListener('beforeunload', handleBeforeUnload)
  await connectCollab()
  if (props.focusTitleOnMount) {
    await nextTick()
    titleInputRef.value?.focus()
    titleInputRef.value?.select()
  }
})

onBeforeRouteLeave(async () => {
  if (syncState.value === 'dirty') {
    await persistDraft(false)
  }
})

onBeforeUnmount(() => {
  unmounted = true
  if (syncState.value === 'dirty') {
    void persistDraft(false)
  }
  window.removeEventListener('keydown', handleKeydown)
  window.removeEventListener('beforeunload', handleBeforeUnload)
  if (saveTimer) window.clearTimeout(saveTimer)
  if (pingTimer) window.clearInterval(pingTimer)
  ws?.close()
  awareness.destroy()
  idbProvider?.destroy()
  editor.value?.destroy()
  ydoc.destroy()
})
</script>

<template>
  <div class="kb-editor-wrap">
    <!-- 顶部粘性工具栏 + 在线协同者头像 + /ai 副驾驶 -->
    <div class="kb-toolbar">
      <div class="kb-tb-left">
        <template v-if="editor && !sourceMode">
          <button
            v-for="lvl in ([1, 2, 3] as const)"
            :key="lvl"
            type="button"
            class="tb-btn"
            :class="{ active: editor.isActive('heading', { level: lvl }) }"
            @click="editor.chain().focus().toggleHeading({ level: lvl }).run()"
          >
            H{{ lvl }}
          </button>
          <span class="tb-sep" />
          <button type="button" class="tb-btn" :class="{ active: editor.isActive('bold') }" title="加粗" @click="editor.chain().focus().toggleBold().run()"><strong>B</strong></button>
          <button type="button" class="tb-btn" :class="{ active: editor.isActive('italic') }" title="斜体" @click="editor.chain().focus().toggleItalic().run()"><em>I</em></button>
          <button type="button" class="tb-btn" :class="{ active: editor.isActive('underline') }" title="下划线" @click="editor.chain().focus().toggleUnderline().run()"><u>U</u></button>
          <button type="button" class="tb-btn" :class="{ active: editor.isActive('strike') }" title="删除线" @click="editor.chain().focus().toggleStrike().run()"><s>S</s></button>
          <button type="button" class="tb-btn" :class="{ active: editor.isActive('highlight') }" title="高亮" @click="editor.chain().focus().toggleHighlight().run()">🖍</button>
          <button type="button" class="tb-btn" :class="{ active: editor.isActive('code') }" title="行内代码" @click="editor.chain().focus().toggleCode().run()">`c`</button>
          <span class="tb-sep" />
          <button type="button" class="tb-btn" :class="{ active: editor.isActive('bulletList') }" @click="editor.chain().focus().toggleBulletList().run()">•</button>
          <button type="button" class="tb-btn" :class="{ active: editor.isActive('orderedList') }" @click="editor.chain().focus().toggleOrderedList().run()">1.</button>
          <button type="button" class="tb-btn" :class="{ active: editor.isActive('taskList') }" @click="editor.chain().focus().toggleTaskList().run()">☑</button>
          <button type="button" class="tb-btn" :class="{ active: editor.isActive('blockquote') }" @click="editor.chain().focus().toggleBlockquote().run()">❝</button>
          <button type="button" class="tb-btn" :class="{ active: editor.isActive('codeBlock') }" @click="editor.chain().focus().toggleCodeBlock().run()">&lt;/&gt;</button>
          <button type="button" class="tb-btn" title="插入表格" @click="editor.chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run()"><TableOutlined /></button>
          <button type="button" class="tb-btn" title="上传图片（亦支持 Ctrl+V 直粘）" @click="imgInputRef?.click()"><PictureOutlined /></button>
          <a-popover v-model:open="linkPopoverOpen" trigger="click" placement="bottomLeft">
            <template #content>
              <div style="width: 260px">
                <a-input
                  v-model:value="linkUrlInput"
                  size="small"
                  placeholder="https://...（留空则移除链接）"
                  @press-enter="applyLinkUrl"
                />
                <div style="display: flex; justify-content: flex-end; gap: 6px; margin-top: 6px">
                  <a-button size="small" @click="linkPopoverOpen = false">取消</a-button>
                  <a-button size="small" type="primary" @click="applyLinkUrl">确定</a-button>
                </div>
              </div>
            </template>
            <button type="button" class="tb-btn" :class="{ active: editor.isActive('link') }" title="超链接" @click="openLinkPopover">🔗</button>
          </a-popover>
          <a-popover v-model:open="slashOpen" trigger="click" placement="bottomLeft">
            <template #content>
              <div style="width: 260px">
                <a-input v-model:value="slashFilter" size="small" placeholder="输入 / 关键词（bg/dm/mmd/todo/ai）" />
                <div style="max-height: 240px; overflow-y: auto; margin-top: 6px">
                  <div
                    v-for="item in filteredSlashItems"
                    :key="item.key"
                    class="kb-slash-item"
                    @click="executeSlashItem(item.key)"
                  >
                    <div class="kb-slash-label">{{ item.label }}</div>
                    <div class="kb-slash-desc">{{ item.desc }}</div>
                  </div>
                </div>
              </div>
            </template>
            <button type="button" class="tb-btn" title="插入快捷块（正文输入 / 也可唤出）">/ 插入</button>
          </a-popover>

          <!-- [[ 插入站内文档双链 -->
          <a-popover trigger="click" placement="bottomLeft">
            <template #content>
              <div style="width: 260px">
                <a-input v-model:value="linkQuery" size="small" placeholder="搜索站内文档插入 [[ 双链…" @input="searchDocsForLink" />
                <div style="margin-top: 6px; max-height: 180px; overflow-y: auto">
                  <div
                    v-for="h in linkHits"
                    :key="h.id"
                    style="padding: 5px 6px; cursor: pointer; font-size: 12.5px; border-radius: 4px"
                    @click="insertWikiLink(h)"
                  >
                    📄 {{ h.title }} <span style="color: #94a3b8">({{ h.space_name }})</span>
                  </div>
                </div>
              </div>
            </template>
            <button type="button" class="tb-btn" title="插入站内文档双链 [["><LinkOutlined /> 双链</button>
          </a-popover>

          <!-- /ai 写作美化副驾驶 -->
          <a-popover trigger="click" placement="bottomLeft">
            <template #content>
              <div style="width: 270px">
                <div style="font-size: 12px; color: #64748b; margin-bottom: 6px">🤖 AI 写作副驾驶</div>
                <a-input v-model:value="aiPrompt" size="small" placeholder="可选指令（如：画用户登录时序图）" style="margin-bottom: 8px" />
                <a-space direction="vertical" style="width: 100%" size="small">
                  <a-button size="small" block :loading="aiLoading" @click="runAiAction('beautify')">✨ 一键结构化排版美化</a-button>
                  <a-button size="small" block :loading="aiLoading" @click="runAiAction('mermaid')">📊 自然语言生成 Mermaid 图</a-button>
                  <a-button size="small" block :loading="aiLoading" @click="runAiAction('summarize')">📝 提炼摘要与推荐标签</a-button>
                  <a-button size="small" block :loading="aiLoading" @click="runAiAction('extract_todos')">✅ 提取会议行动项 (Todo)</a-button>
                </a-space>
              </div>
            </template>
            <button type="button" class="tb-btn ai-btn"><RobotOutlined /> /ai</button>
          </a-popover>
        </template>

        <button type="button" class="tb-btn" :class="{ active: sourceMode }" @click="toggleSourceMode">
          <CodeOutlined /> {{ sourceMode ? '返回富文本' : 'MD 源码' }}
        </button>
      </div>

      <div class="kb-tb-right">
        <!-- 在线协同者状态 -->
        <div v-if="onlinePeers.length" class="kb-peers">
          <span
            v-for="p in onlinePeers.slice(0, 4)"
            :key="p.conn_id"
            class="kb-peer-dot"
            :style="{ background: p.color }"
            :title="`${p.user_name} (${p.can_write ? '协同编辑中' : '浏览中'})`"
          >
            {{ (p.user_name || '?').slice(0, 1) }}
          </span>
        </div>

        <span class="kb-sync-pill" :class="syncState">
          <template v-if="pendingUploads > 0">📤 上传图片中({{ pendingUploads }})…</template>
          <template v-else-if="syncState === 'saving'">🔄 同步中…</template>
          <template v-else-if="syncState === 'saved'">☁️ 已同步</template>
          <template v-else-if="syncState === 'dirty'">● 编辑中</template>
          <template v-else-if="collabStatus === 'connected'">🟢 实时协同</template>
          <template v-else>📴 本地暂存</template>
        </span>

        <a-button v-if="status === 'published'" size="small" @click="handleDiscardDraft">
          <RollbackOutlined /> 放弃
        </a-button>

        <template v-if="publishMode === 'manual'">
          <a-button size="small" @click="handleFinishEdit" :loading="publishing">
            <SaveOutlined /> 存草稿
          </a-button>
          <a-popover trigger="click" placement="bottomRight">
            <template #content>
              <div style="width: 240px">
                <a-input v-model:value="changeSummary" size="small" placeholder="可选填写版本修改说明" @press-enter="handleManualPublish" />
                <a-button type="primary" size="small" block style="margin-top: 8px" :loading="publishing" @click="handleManualPublish">
                  确认发布（Cmd+Enter）
                </a-button>
              </div>
            </template>
            <a-button type="primary" size="small" :loading="publishing"><CloudUploadOutlined /> 发布</a-button>
          </a-popover>
        </template>
        <template v-else>
          <a-button type="primary" size="small" :loading="publishing" @click="handleFinishEdit">
            <CheckOutlined /> 完成并发布
          </a-button>
        </template>
      </div>
    </div>

    <input ref="imgInputRef" type="file" accept="image/*" multiple hidden @change="onPickImageFile" />
    <input ref="replaceImgInputRef" type="file" accept="image/*" hidden @change="onReplaceSelectedImage" />

    <!-- 多人在线源码只读保护提示 -->
    <div v-if="sourceMode && isMultiUserOnline" class="kb-readonly-src-tip">
      👥 当前有 {{ onlineEditors }} 位成员同时在线协同，为防止纯文本覆盖冲掉他人输入，Markdown 源码已自动切为只读查看模式。
    </div>

    <!-- 表格上下文快捷栏（含语义底色、对齐与表头切换） -->
    <div v-if="editor && isInTable && !sourceMode" class="kb-table-bar">
      <span>表格：</span>
      <button type="button" @click="editor.chain().focus().addRowAfter().run()">+ 加行</button>
      <button type="button" @click="editor.chain().focus().addColumnAfter().run()">+ 加列</button>
      <button type="button" @click="editor.chain().focus().deleteRow().run()">删行</button>
      <button type="button" @click="editor.chain().focus().deleteColumn().run()">删列</button>
      <button type="button" @click="editor.chain().focus().mergeCells().run()">合并</button>
      <button type="button" @click="editor.chain().focus().splitCell().run()">拆分</button>
      <button type="button" @click="editor.chain().focus().toggleHeaderRow().run()">表头行</button>
      <span class="tb-sep" />
      <button type="button" title="左对齐" @click="setCellAlign('left')">左</button>
      <button type="button" title="居中" @click="setCellAlign('center')">中</button>
      <button type="button" title="右对齐" @click="setCellAlign('right')">右</button>
      <span class="tb-sep" />
      <span>底色：</span>
      <button
        v-for="c in CELL_BG_TOKENS"
        :key="c.key"
        type="button"
        class="kb-color-dot"
        :style="{ background: c.preview }"
        :title="c.label"
        @click="setCellBg(c.key)"
      >
        {{ c.key ? '' : '×' }}
      </button>
      <button type="button" class="danger" @click="editor.chain().focus().deleteTable().run()">删整表</button>
    </div>

    <!-- 图片选中上下文快捷栏（缩放 / 对齐 / 一键替换） -->
    <div v-if="editor && isImageSelected && !sourceMode" class="kb-table-bar">
      <span>图片排版：</span>
      <button type="button" @click="updateSelectedImageAttr({ width: '30%' })">30%</button>
      <button type="button" @click="updateSelectedImageAttr({ width: '55%' })">55%</button>
      <button type="button" @click="updateSelectedImageAttr({ width: '80%' })">80%</button>
      <button type="button" @click="updateSelectedImageAttr({ width: '100%' })">原宽</button>
      <span class="tb-sep" />
      <button type="button" @click="updateSelectedImageAttr({ align: 'left' })">左对齐</button>
      <button type="button" @click="updateSelectedImageAttr({ align: 'center' })">居中</button>
      <button type="button" @click="updateSelectedImageAttr({ align: 'right' })">右对齐</button>
      <span class="tb-sep" />
      <button type="button" @click="replaceImgInputRef?.click()">🔄 一键替换图片</button>
      <button type="button" class="danger" @click="editor.chain().focus().deleteSelection().run()">删除</button>
    </div>

    <!-- 独立主标题 -->
    <input
      ref="titleInputRef"
      v-model="localTitle"
      class="kb-title-input"
      placeholder="请输入文档标题…"
      maxlength="300"
      @input="onTitleInput"
      @keydown.enter.prevent="editor?.commands.focus('start')"
    />

    <!-- 空文档内联模板胶囊 -->
    <div v-if="isBodyEmpty && !sourceMode" class="kb-tpl-strip">
      <span class="kb-tpl-label">快速套用模板：</span>
      <button v-for="tpl in QUICK_TEMPLATES" :key="tpl.key" type="button" class="kb-tpl-pill" @click="applyTemplate(tpl)">
        {{ tpl.label }}
      </button>
      <button type="button" class="kb-tpl-pill" @click="emit('request-import')">📥 导入本地文档</button>
    </div>

    <div v-if="!sourceMode" class="kb-editor-canvas">
      <EditorContent :editor="editor" />
    </div>
    <textarea
      v-else
      v-model="markdownSource"
      :readonly="isMultiUserOnline"
      class="kb-md-textarea"
      placeholder="在此编写标准 Markdown…"
      @input="!isMultiUserOnline && scheduleAutoSave()"
    />

    <!-- AI 排版美化 Diff 确认弹窗（防盲目覆盖） -->
    <a-modal
      v-model:open="beautifyPreviewOpen"
      title="✨ AI 排版美化预览对比"
      width="860px"
      ok-text="应用此排版"
      cancel-text="取消"
      @ok="confirmApplyBeautify"
    >
      <div class="kb-ai-diff-grid">
        <div>
          <div class="kb-ai-diff-head">原正文</div>
          <pre class="kb-ai-diff-pre">{{ beautifyOldMd }}</pre>
        </div>
        <div>
          <div class="kb-ai-diff-head new">AI 整理后</div>
          <pre class="kb-ai-diff-pre">{{ beautifyNewMd }}</pre>
        </div>
      </div>
    </a-modal>

    <!-- AI 提取 Todo 一键转研发任务弹窗 -->
    <a-modal
      v-model:open="todosModalOpen"
      title="✅ 识别到会议行动项（可一键转为研发任务）"
      width="600px"
      :confirm-loading="creatingTasks"
      ok-text="🚀 一键批量转为研发任务"
      cancel-text="关闭"
      @ok="handleCreateTasksFromTodos"
    >
      <a-checkbox-group v-model:value="selectedTodos" style="display: flex; flex-direction: column; gap: 8px">
        <a-checkbox v-for="(t, i) in extractedTodos" :key="i" :value="t">{{ t }}</a-checkbox>
      </a-checkbox-group>
    </a-modal>
  </div>
</template>

<style scoped>
.kb-editor-wrap { display: flex; flex-direction: column; width: 100%; }
.kb-toolbar {
  position: sticky;
  top: 0;
  z-index: 15;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 12px;
  margin-bottom: 14px;
  background: #262626;
  border: 1px solid #383838;
  border-radius: 10px;
}
.kb-tb-left, .kb-tb-right { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }
.tb-btn {
  border: 1px solid transparent;
  background: transparent;
  padding: 3px 7px;
  border-radius: 6px;
  font-size: 12.5px;
  color: rgba(255, 255, 255, 0.8);
  cursor: pointer;
}
.tb-btn:hover { background: #383838; color: #fff; }
.tb-btn.active { background: rgba(24, 144, 255, 0.25); color: #69b1ff; border-color: rgba(24, 144, 255, 0.45); }
.tb-btn.ai-btn { color: #b37feb; background: rgba(114, 46, 209, 0.16); border-color: rgba(146, 84, 222, 0.35); }
.tb-btn.ai-btn:hover { background: rgba(114, 46, 209, 0.28); }
.tb-sep { width: 1px; height: 16px; background: #434343; margin: 0 4px; }
.kb-peers { display: flex; align-items: center; margin-right: 4px; }
.kb-peer-dot {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  color: #fff;
  font-size: 11px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  margin-left: -4px;
  border: 2px solid #262626;
}
.kb-sync-pill { font-size: 12px; color: rgba(255, 255, 255, 0.55); margin-right: 4px; }
.kb-sync-pill.dirty { color: #ffc53d; }
.kb-sync-pill.error { color: #ff7875; }
.kb-sync-pill.saved { color: #95de64; }
.kb-readonly-src-tip {
  padding: 8px 12px;
  background: rgba(250, 173, 20, 0.12);
  border: 1px solid rgba(250, 173, 20, 0.35);
  border-radius: 8px;
  font-size: 12.5px;
  color: #ffc53d;
  margin-bottom: 10px;
}
.kb-table-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  margin-bottom: 12px;
  background: rgba(24, 144, 255, 0.12);
  border: 1px solid rgba(24, 144, 255, 0.35);
  border-radius: 8px;
  font-size: 12px;
  color: #69b1ff;
}
.kb-table-bar button {
  border: 1px solid rgba(24, 144, 255, 0.4);
  background: #1f1f1f;
  color: rgba(255, 255, 255, 0.88);
  border-radius: 5px;
  padding: 2px 8px;
  font-size: 12px;
  cursor: pointer;
}
.kb-table-bar button:hover { background: #2c2c2c; }
.kb-table-bar button.danger { color: #ff7875; border-color: rgba(255, 77, 79, 0.45); }
.kb-title-input {
  width: 100%;
  border: none;
  outline: none;
  font-size: 28px;
  font-weight: 700;
  color: rgba(255, 255, 255, 0.94);
  background: transparent;
  padding: 6px 0 12px;
  margin-bottom: 6px;
  border-bottom: 1px solid #303030;
}
.kb-title-input::placeholder { color: rgba(255, 255, 255, 0.3); }
.kb-tpl-strip { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 14px; }
.kb-tpl-label { font-size: 12px; color: rgba(255, 255, 255, 0.45); }
.kb-tpl-pill {
  border: 1px solid #383838;
  background: #262626;
  color: rgba(255, 255, 255, 0.82);
  padding: 4px 10px;
  border-radius: 16px;
  font-size: 12.5px;
  cursor: pointer;
}
.kb-tpl-pill:hover { border-color: #1890ff; background: rgba(24, 144, 255, 0.16); color: #69b1ff; }
.kb-editor-canvas { min-height: 460px; padding: 6px 2px 80px; }
.kb-editor-canvas :deep(.tiptap) { outline: none; font-size: 15px; line-height: 1.78; color: rgba(255, 255, 255, 0.88); }
.kb-editor-canvas :deep(p.is-editor-empty:first-child::before) { content: attr(data-placeholder); float: left; color: rgba(255, 255, 255, 0.3); pointer-events: none; height: 0; }
.kb-editor-canvas :deep(h1) { font-size: 24px; font-weight: 600; margin: 1.2em 0 0.5em; color: #fff; }
.kb-editor-canvas :deep(h2) { font-size: 20px; font-weight: 600; margin: 1.1em 0 0.45em; color: #fff; }
.kb-editor-canvas :deep(h3) { font-size: 17px; font-weight: 600; margin: 1em 0 0.4em; color: #fff; }
.kb-editor-canvas :deep(a) { color: #69b1ff; }
.kb-editor-canvas :deep(blockquote) { margin: 0.8em 0; padding: 8px 14px; border-left: 4px solid #1890ff; background: rgba(24, 144, 255, 0.08); color: rgba(255, 255, 255, 0.72); }
.kb-editor-canvas :deep(pre) { background: #111; border: 1px solid #303030; color: #e2e8f0; padding: 12px 16px; border-radius: 8px; overflow-x: auto; font-size: 13px; }
.kb-editor-canvas :deep(code) { background: rgba(255, 255, 255, 0.1); color: #ff9c6e; padding: 2px 5px; border-radius: 4px; font-size: 0.9em; }
.kb-editor-canvas :deep(pre code) { background: transparent; color: inherit; padding: 0; }
.kb-editor-canvas :deep(ul[data-type='taskList']) { list-style: none; padding-left: 0; }
.kb-editor-canvas :deep(ul[data-type='taskList'] li) { display: flex; align-items: flex-start; gap: 8px; }
.kb-editor-canvas :deep(table) { border-collapse: collapse; width: 100%; margin: 12px 0; table-layout: fixed; }
.kb-editor-canvas :deep(th), .kb-editor-canvas :deep(td) { border: 1px solid #383838; padding: 8px 10px; position: relative; }
.kb-editor-canvas :deep(th) { background: #262626; font-weight: 600; color: rgba(255, 255, 255, 0.92); }
.kb-editor-canvas :deep([data-bg='tint-blue']) { background: rgba(24, 144, 255, 0.2) !important; }
.kb-editor-canvas :deep([data-bg='tint-green']) { background: rgba(82, 196, 26, 0.2) !important; }
.kb-editor-canvas :deep([data-bg='tint-amber']) { background: rgba(250, 173, 20, 0.22) !important; }
.kb-editor-canvas :deep([data-bg='tint-red']) { background: rgba(255, 77, 79, 0.2) !important; }
.kb-editor-canvas :deep([data-bg='tint-purple']) { background: rgba(146, 84, 222, 0.22) !important; }
.kb-editor-canvas :deep(img) { max-width: 100%; border-radius: 6px; display: block; }
.kb-editor-canvas :deep(img[data-align='center']) { margin-left: auto; margin-right: auto; }
.kb-editor-canvas :deep(img[data-align='right']) { margin-left: auto; }
.kb-editor-canvas :deep(.collaboration-carets__caret) {
  position: relative;
  margin-left: -1px;
  margin-right: -1px;
  border-left: 2px solid;
  pointer-events: none;
  word-break: normal;
}
.kb-editor-canvas :deep(.collaboration-carets__label) {
  position: absolute;
  top: -1.4em;
  left: -1px;
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
  color: #fff;
  padding: 2px 5px;
  border-radius: 3px 3px 3px 0;
  white-space: nowrap;
  user-select: none;
}
.kb-color-dot {
  width: 20px;
  height: 20px;
  padding: 0 !important;
  border-radius: 4px !important;
  font-size: 11px !important;
}
.kb-slash-item {
  padding: 6px 8px;
  border-radius: 6px;
  cursor: pointer;
}
.kb-slash-item:hover { background: rgba(24, 144, 255, 0.16); }
.kb-slash-label { font-size: 13px; font-weight: 500; }
.kb-slash-desc { font-size: 11.5px; color: rgba(255, 255, 255, 0.5); }
.kb-ai-diff-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.kb-ai-diff-head { font-size: 12px; font-weight: 600; margin-bottom: 6px; color: rgba(255, 255, 255, 0.65); }
.kb-ai-diff-head.new { color: #95de64; }
.kb-ai-diff-pre {
  max-height: 420px;
  overflow: auto;
  padding: 10px;
  border-radius: 6px;
  background: #141414;
  border: 1px solid #303030;
  font-size: 12.5px;
  white-space: pre-wrap;
  word-break: break-word;
}
.kb-md-textarea {
  width: 100%;
  min-height: 500px;
  padding: 14px 16px;
  border: 1px solid #383838;
  border-radius: 8px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 13.5px;
  line-height: 1.65;
  background: #141414;
  color: rgba(255, 255, 255, 0.88);
  outline: none;
}
.kb-md-textarea:focus { border-color: #1890ff; }
</style>
