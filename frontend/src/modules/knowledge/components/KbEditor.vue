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
import { EditorContent, useEditor } from '@tiptap/vue-3'
import StarterKit from '@tiptap/starter-kit'
import Collaboration from '@tiptap/extension-collaboration'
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
import { knowledgeApi, type KbOnlinePeer, type KbSearchHit } from '../api/knowledgeApi'

const props = defineProps<{
  docId: string
  spaceId: string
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
}>()

const titleInputRef = ref<HTMLInputElement | null>(null)
const imgInputRef = ref<HTMLInputElement | null>(null)
const localTitle = ref(props.initialTitle || '无标题文档')
const epoch = ref(props.initialEpoch || 1)
const syncState = ref<'idle' | 'dirty' | 'saving' | 'saved' | 'error'>('idle')
const publishing = ref(false)
const changeSummary = ref('')
const sourceMode = ref(false)
const markdownSource = ref('')
const pendingUploads = ref(0)

// Yjs 协同状态
const collabStatus = ref<'connecting' | 'connected' | 'offline'>('connecting')
const onlinePeers = ref<KbOnlinePeer[]>([])
const onlineEditors = ref(1)
const ydoc = new Y.Doc()
let idbProvider: IndexeddbPersistence | null = null
let ws: WebSocket | null = null
let pingTimer: number | null = null
let saveTimer: number | null = null
let seededFromInitial = false

// /ai 写作副驾驶 & [[ 双链插入状态
const aiLoading = ref(false)
const aiPrompt = ref('')
const linkQuery = ref('')
const linkHits = ref<KbSearchHit[]>([])

const turndown = new TurndownService({
  headingStyle: 'atx',
  codeBlockStyle: 'fenced',
  bulletListMarker: '-',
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
    Table.configure({ resizable: true }),
    TableRow,
    TableHeader,
    TableCell,
    TaskList,
    TaskItem.configure({ nested: true }),
    Highlight.configure({ multicolor: true }),
    Image,
    Placeholder.configure({
      placeholder: '开始协同写作… 支持 Markdown 快捷键、Ctrl+V 粘贴截图与上方 /ai 副驾驶',
    }),
  ],
  editorProps: {
    handlePaste: (_view, event) => {
      const items = event.clipboardData?.items
      if (!items) return false
      for (const it of Array.from(items)) {
        if (it.type.startsWith('image/')) {
          const file = it.getAsFile()
          if (file) {
            event.preventDefault()
            void uploadAndInsertImage(file)
            return true
          }
        }
      }
      return false
    },
    handleDrop: (_view, event) => {
      const files = event.dataTransfer?.files
      if (!files?.length) return false
      const imgs = Array.from(files).filter((f) => f.type.startsWith('image/'))
      if (!imgs.length) return false
      event.preventDefault()
      for (const f of imgs) void uploadAndInsertImage(f)
      return true
    },
  },
  onUpdate: () => {
    scheduleAutoSave()
  },
})

const isBodyEmpty = computed(() => Boolean(editor.value?.isEmpty))
const isInTable = computed(() => Boolean(editor.value?.isActive('table')))
const isMultiUserOnline = computed(() => onlineEditors.value >= 2)

function seedInitialContentIfEmpty() {
  if (seededFromInitial || !editor.value) return
  seededFromInitial = true
  const frag = ydoc.getXmlFragment('default')
  if (frag.length === 0 && props.initialContentJson) {
    editor.value.commands.setContent(props.initialContentJson, { emitUpdate: false })
  }
}

async function connectCollab() {
  const idbName = `novadev-kb-${props.docId}-e${epoch.value}`
  try {
    idbProvider = new IndexeddbPersistence(idbName, ydoc)
  } catch {
    idbProvider = null
  }

  ydoc.on('update', (update: Uint8Array, origin: any) => {
    if (origin === 'remote') return
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'yjs_update', update_b64: u8ToB64(update) }))
    }
  })

  try {
    const tk = await knowledgeApi.createCollabTicket(props.docId)
    epoch.value = tk.epoch
    onlinePeers.value = tk.peers || []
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
            epoch.value = msg.epoch
          }
          if (msg.state_b64) {
            Y.applyUpdate(ydoc, b64ToU8(msg.state_b64), 'remote')
          }
          onlinePeers.value = msg.peers || []
          onlineEditors.value = msg.online_editors || 1
          seedInitialContentIfEmpty()
        } else if (msg.type === 'yjs_update' && msg.update_b64) {
          Y.applyUpdate(ydoc, b64ToU8(msg.update_b64), 'remote')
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
    collabStatus.value = 'offline'
    seedInitialContentIfEmpty()
  }
}

async function uploadAndInsertImage(file: File) {
  pendingUploads.value += 1
  try {
    const asset = await knowledgeApi.uploadAsset(props.spaceId, file, props.docId)
    editor.value?.chain().focus().setImage({ src: asset.url, alt: asset.file_name }).run()
    message.success(`图片已上传：${asset.file_name}`)
    scheduleAutoSave()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '图片上传失败')
  } finally {
    pendingUploads.value = Math.max(0, pendingUploads.value - 1)
  }
}

function onPickImageFile(e: Event) {
  const input = e.target as HTMLInputElement
  const files = Array.from(input.files || [])
  for (const f of files) void uploadAndInsertImage(f)
  input.value = ''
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
      applyMarkdownToEditor(res.markdown)
      scheduleAutoSave()
      message.success('AI 已结构化排版美化正文')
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
        Modal.info({
          title: `已识别 ${list.length} 条行动项（可复制建任务）`,
          content: list.map((t, idx) => `${idx + 1}. ${t}`).join('\n'),
        })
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

function insertLink() {
  const ed = editor.value
  if (!ed) return
  const url = window.prompt('请输入链接地址（https://...）', ed.getAttributes('link').href || '')
  if (url === null) return
  if (!url.trim()) {
    ed.chain().focus().extendMarkRange('link').unsetLink().run()
    return
  }
  ed.chain().focus().extendMarkRange('link').setLink({ href: url.trim() }).run()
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

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
  window.removeEventListener('beforeunload', handleBeforeUnload)
  if (saveTimer) window.clearTimeout(saveTimer)
  if (pingTimer) window.clearInterval(pingTimer)
  ws?.close()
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
          <button type="button" class="tb-btn" :class="{ active: editor.isActive('link') }" title="超链接" @click="insertLink">🔗</button>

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

    <!-- 多人在线源码只读保护提示 -->
    <div v-if="sourceMode && isMultiUserOnline" class="kb-readonly-src-tip">
      👥 当前有 {{ onlineEditors }} 位成员同时在线协同，为防止纯文本覆盖冲掉他人输入，Markdown 源码已自动切为只读查看模式。
    </div>

    <!-- 表格上下文快捷栏 -->
    <div v-if="editor && isInTable && !sourceMode" class="kb-table-bar">
      <span>表格操作：</span>
      <button type="button" @click="editor.chain().focus().addRowAfter().run()">+ 下方加行</button>
      <button type="button" @click="editor.chain().focus().addColumnAfter().run()">+ 右侧加列</button>
      <button type="button" @click="editor.chain().focus().deleteRow().run()">删行</button>
      <button type="button" @click="editor.chain().focus().deleteColumn().run()">删列</button>
      <button type="button" @click="editor.chain().focus().mergeCells().run()">合并</button>
      <button type="button" @click="editor.chain().focus().splitCell().run()">拆分</button>
      <button type="button" class="danger" @click="editor.chain().focus().deleteTable().run()">删整表</button>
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
.kb-editor-canvas :deep(img) { max-width: 100%; border-radius: 6px; }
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
