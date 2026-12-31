<script setup lang="ts">
/**
 * 知识库纯净阅读态视图（零 TipTap 挂载开销，首屏秒开）
 * - marked + DOMPurify 白名单防 XSS 渲染
 * - Mermaid 流程图 / KaTeX 公式 100% 动态 import() 按需加载（普通文档零请求）
 * - 原生交互式 XMind 脑图块（```mindmap）折叠浏览
 * - 图片点击灯箱放大 + 挂机过夜签名过期静默续签（@error 自动调 refresh-asset-urls）
 * - commenter+ 纯阅读态无侵入划词批注浮条（W3C TextQuoteSelector）
 * - 搜索/AI 引用关键词直达高亮定位 + 一键自动多级章节编号 + 浮动大纲
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { knowledgeApi } from '../api/knowledgeApi'
import type { PendingQuoteSelection } from './KbInlineCommentSidebar.vue'

const props = defineProps<{
  docId?: string
  markdown?: string | null
  autoNumberHeadings?: boolean
  showOutline?: boolean
  compact?: boolean
  canComment?: boolean
  highlightText?: string | null
  watermarkText?: string | null
}>()

const emit = defineEmits<{
  (e: 'request-edit'): void
  (e: 'annotate-selection', payload: PendingQuoteSelection): void
}>()

interface HeadingAnchor {
  id: string
  level: number
  text: string
  numberLabel: string
}

const bodyRef = ref<HTMLElement | null>(null)
const headings = ref<HeadingAnchor[]>([])
const activeHeadingId = ref('')
const outlinePinned = ref(true)
const lightboxSrc = ref<string | null>(null)
const selectionPopup = ref<{ top: number; left: number; payload: PendingQuoteSelection } | null>(null)

const mermaidSvgCache = new Map<string, string>()
let refreshedOnce = false

const sanitizedHtml = computed(() => {
  const md = props.markdown || ''
  if (!md.trim()) return ''
  const raw = marked.parse(md, { gfm: true, breaks: true }) as string
  return DOMPurify.sanitize(raw, {
    USE_PROFILES: { html: true },
    ADD_TAGS: ['details', 'summary', 'input'],
    ADD_ATTR: ['type', 'checked', 'disabled', 'open', 'target', 'rel', 'class'],
  })
})

function collectHeadings() {
  const el = bodyRef.value
  if (!el) {
    headings.value = []
    return
  }
  const nodes = Array.from(el.querySelectorAll('h1, h2, h3, h4')) as HTMLElement[]
  const counters = [0, 0, 0, 0]
  const list: HeadingAnchor[] = []
  nodes.forEach((h, idx) => {
    const level = Number(h.tagName.slice(1))
    const li = Math.max(0, Math.min(3, level - 1))
    counters[li] += 1
    for (let j = li + 1; j < 4; j++) counters[j] = 0
    const nonZero = counters.slice(0, li + 1)
    while (nonZero.length > 1 && nonZero[0] === 0) nonZero.shift()
    const numLabel = nonZero.join('.')
    const id = `kb-h-${idx}`
    h.id = id
    h.dataset.num = numLabel
    list.push({ id, level, text: (h.textContent || '').trim(), numberLabel: numLabel })
  })
  headings.value = list
  if (list.length && !activeHeadingId.value) activeHeadingId.value = list[0].id
}

async function enhanceRichBlocks() {
  const el = bodyRef.value
  if (!el) return

  // 1. 按需动态渲染 Mermaid 图表（带 SVG 内存哈希缓存）
  const mermaidBlocks = Array.from(el.querySelectorAll('pre > code.language-mermaid')) as HTMLElement[]
  if (mermaidBlocks.length) {
    try {
      const mermaidMod = await import('mermaid')
      const mermaid = mermaidMod.default
      mermaid.initialize({ startOnLoad: false, theme: 'default', securityLevel: 'strict' })
      for (let i = 0; i < mermaidBlocks.length; i++) {
        const codeEl = mermaidBlocks[i]
        const pre = codeEl.parentElement
        if (!pre) continue
        const src = (codeEl.textContent || '').trim()
        let svg = mermaidSvgCache.get(src)
        if (!svg) {
          const out = await mermaid.render(`kb-mmd-${Date.now()}-${i}`, src)
          svg = out.svg
          mermaidSvgCache.set(src, svg)
        }
        const wrap = document.createElement('div')
        wrap.className = 'kb-mermaid-box'
        wrap.innerHTML = DOMPurify.sanitize(svg, { USE_PROFILES: { svg: true, svgFilters: true } })
        pre.replaceWith(wrap)
      }
    } catch {
      // 保留源码块兜底
    }
  }

  // 2. 按需渲染 XMind 交互式折叠脑图块（```mindmap）
  const mindmapBlocks = Array.from(el.querySelectorAll('pre > code.language-mindmap')) as HTMLElement[]
  for (const codeEl of mindmapBlocks) {
    const pre = codeEl.parentElement
    if (!pre) continue
    try {
      const tree = JSON.parse(codeEl.textContent || '{}')
      const box = document.createElement('div')
      box.className = 'kb-mindmap-box'
      box.innerHTML = `<div class="kb-mm-badge">🧠 交互式脑图预览</div>${renderMindmapNodeHtml(tree, 0)}`
      pre.replaceWith(box)
    } catch {
      // 非合法 JSON 保留原样
    }
  }

  // 3. 按需动态渲染 KaTeX 块级公式（$$...$$）
  if ((props.markdown || '').includes('$$')) {
    const katexBlocks = Array.from(el.querySelectorAll('p')).filter((p) => {
      const t = (p.textContent || '').trim()
      return t.startsWith('$$') && t.endsWith('$$') && t.length > 4
    })
    if (katexBlocks.length) {
      try {
        const [katexMod] = await Promise.all([import('katex'), import('katex/dist/katex.min.css')])
        const katex = katexMod.default
        for (const p of katexBlocks) {
          const expr = (p.textContent || '').trim().slice(2, -2).trim()
          p.innerHTML = katex.renderToString(expr, { displayMode: true, throwOnError: false })
        }
      } catch {
        // 降级显示原公式文本
      }
    }
  }

  // 4. 图片懒加载、灯箱放大与过期签名静默续签
  const imgs = Array.from(el.querySelectorAll('img')) as HTMLImageElement[]
  for (const img of imgs) {
    img.loading = 'lazy'
    img.decoding = 'async'
    img.style.cursor = 'zoom-in'
    img.onclick = () => {
      lightboxSrc.value = img.src
    }
    img.onerror = async () => {
      if (!props.docId || refreshedOnce) return
      refreshedOnce = true
      try {
        const { urls } = await knowledgeApi.refreshAssetUrls(props.docId)
        for (const [aid, newUrl] of Object.entries(urls || {})) {
          if (img.src.includes(aid)) img.src = newUrl
        }
      } catch {
        // 忽略
      }
    }
  }

  // 5. 搜索/AI 引用关键词自动定位高亮
  if (props.highlightText && props.highlightText.trim()) {
    focusAndFlashText(props.highlightText.trim())
  }
}

function escapeHtml(s: string): string {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
}

function renderMindmapNodeHtml(node: any, depth: number): string {
  const title = escapeHtml(node?.title || '节点')
  const note = node?.note ? `<span class="kb-mm-note">${escapeHtml(node.note)}</span>` : ''
  const children = Array.isArray(node?.children) ? node.children : []
  if (!children.length) {
    return `<div class="kb-mm-leaf">• ${title} ${note}</div>`
  }
  const openAttr = depth < 2 ? 'open' : ''
  return `<details class="kb-mm-node" ${openAttr}><summary>${title} ${note}</summary><div class="kb-mm-children">${children
    .map((c: any) => renderMindmapNodeHtml(c, depth + 1))
    .join('')}</div></details>`
}

function focusAndFlashText(needle: string) {
  const el = bodyRef.value
  if (!el || !needle) return
  const target = Array.from(el.querySelectorAll('h1,h2,h3,h4,p,li,td,blockquote')).find((node) =>
    (node.textContent || '').toLowerCase().includes(needle.toLowerCase()),
  ) as HTMLElement | undefined
  if (target) {
    target.scrollIntoView({ behavior: 'smooth', block: 'center' })
    target.classList.add('kb-heading-flash')
    window.setTimeout(() => target.classList.remove('kb-heading-flash'), 2200)
  }
}

function handleMouseUp() {
  if (!props.canComment || !bodyRef.value) {
    selectionPopup.value = null
    return
  }
  const sel = window.getSelection()
  if (!sel || sel.isCollapsed || !sel.rangeCount) {
    selectionPopup.value = null
    return
  }
  const text = sel.toString().trim()
  if (text.length < 2 || text.length > 600) {
    selectionPopup.value = null
    return
  }
  const range = sel.getRangeAt(0)
  if (!bodyRef.value.contains(range.commonAncestorContainer)) {
    selectionPopup.value = null
    return
  }
  const full = bodyRef.value.textContent || ''
  const pos = full.indexOf(text)
  const prefix = pos >= 0 ? full.slice(Math.max(0, pos - 30), pos) : ''
  const suffix = pos >= 0 ? full.slice(pos + text.length, pos + text.length + 30) : ''
  const rect = range.getBoundingClientRect()
  selectionPopup.value = {
    top: Math.max(8, rect.top - 42),
    left: Math.max(8, rect.left + rect.width / 2 - 56),
    payload: { quote_text: text, prefix_text: prefix, suffix_text: suffix },
  }
}

function triggerAnnotate() {
  if (!selectionPopup.value) return
  emit('annotate-selection', selectionPopup.value.payload)
  selectionPopup.value = null
  window.getSelection()?.removeAllRanges()
}

function jumpToHeading(id: string) {
  const el = bodyRef.value?.querySelector(`#${CSS.escape(id)}`) as HTMLElement | null
  if (!el) return
  activeHeadingId.value = id
  el.scrollIntoView({ behavior: 'smooth', block: 'start' })
  el.classList.add('kb-heading-flash')
  window.setTimeout(() => el.classList.remove('kb-heading-flash'), 1400)
}

defineExpose({ focusAndFlashText })

watch(
  () => [sanitizedHtml.value, props.autoNumberHeadings, props.highlightText],
  async () => {
    refreshedOnce = false
    await nextTick()
    collectHeadings()
    await enhanceRichBlocks()
  },
  { immediate: true },
)

function onDocClick(e: MouseEvent) {
  if (!(e.target as HTMLElement)?.closest?.('.kb-sel-pop')) {
    selectionPopup.value = null
  }
}

onMounted(() => document.addEventListener('mousedown', onDocClick))
onBeforeUnmount(() => document.removeEventListener('mousedown', onDocClick))
</script>

<template>
  <div class="kb-viewer-layout" :class="{ 'has-outline': showOutline !== false && headings.length > 0 && !compact }">
    <div v-if="watermarkText" class="kb-watermark-layer">{{ watermarkText }}</div>

    <div
      ref="bodyRef"
      class="kb-prose"
      :class="{ 'auto-num': autoNumberHeadings }"
      @mouseup="handleMouseUp"
      @dblclick="emit('request-edit')"
    >
      <div v-if="sanitizedHtml" v-html="sanitizedHtml" />
      <div v-else class="kb-empty-hint">
        正文暂为空，点击右上角「编辑」或双击此处开始写作。
      </div>
    </div>

    <!-- 纯阅读态无侵入划词批注浮条 -->
    <button
      v-if="selectionPopup"
      type="button"
      class="kb-sel-pop"
      :style="{ top: `${selectionPopup.top}px`, left: `${selectionPopup.left}px` }"
      @mousedown.prevent="triggerAnnotate"
    >
      💬 划词批注
    </button>

    <!-- 右侧可固定浮动大纲 / 迷你热力条 -->
    <aside
      v-if="showOutline !== false && headings.length > 0 && !compact"
      class="kb-outline"
      :class="{ collapsed: !outlinePinned }"
    >
      <div class="kb-outline-head">
        <span>目录大纲</span>
        <button class="kb-pin-btn" type="button" :title="outlinePinned ? '收起为热力条' : '固定展开'" @click="outlinePinned = !outlinePinned">
          {{ outlinePinned ? '📌' : '☰' }}
        </button>
      </div>
      <div v-if="outlinePinned" class="kb-outline-list">
        <a
          v-for="h in headings"
          :key="h.id"
          class="kb-outline-item"
          :class="[`lvl-${h.level}`, { active: activeHeadingId === h.id }]"
          @click.prevent="jumpToHeading(h.id)"
        >
          <span v-if="autoNumberHeadings" class="kb-outline-num">{{ h.numberLabel }}</span>
          <span class="kb-outline-txt">{{ h.text }}</span>
        </a>
      </div>
      <div v-else class="kb-minimap" @click="outlinePinned = true" title="点击展开目录大纲">
        <span v-for="h in headings" :key="h.id" class="kb-mini-bar" :class="`lvl-${h.level}`" />
      </div>
    </aside>

    <!-- 图片点击灯箱放大 -->
    <a-modal v-model:open="lightboxSrc" :footer="null" width="84%" centered>
      <div style="text-align: center">
        <img v-if="lightboxSrc" :src="lightboxSrc" style="max-width: 100%; max-height: 80vh; border-radius: 6px" />
      </div>
    </a-modal>
  </div>
</template>

<style scoped>
.kb-viewer-layout {
  display: flex;
  gap: 28px;
  align-items: flex-start;
  width: 100%;
  position: relative;
}
.kb-watermark-layer {
  position: fixed;
  inset: 0;
  pointer-events: none;
  z-index: 40;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 28px;
  font-weight: 700;
  color: rgba(255, 255, 255, 0.04);
  transform: rotate(-22deg);
}
.kb-sel-pop {
  position: fixed;
  z-index: 60;
  padding: 5px 12px;
  border-radius: 18px;
  border: 1px solid #303030;
  background: #141414;
  color: #fff;
  font-size: 12.5px;
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.5);
  cursor: pointer;
}
.kb-sel-pop:hover { background: #1890ff; }
.kb-prose {
  flex: 1;
  min-width: 0;
  font-size: 15px;
  line-height: 1.78;
  color: rgba(255, 255, 255, 0.86);
  word-break: break-word;
}
.kb-empty-hint {
  padding: 40px 20px;
  text-align: center;
  color: rgba(255, 255, 255, 0.45);
  border: 1px dashed #383838;
  border-radius: 10px;
  cursor: pointer;
}
.kb-prose :deep(h1),
.kb-prose :deep(h2),
.kb-prose :deep(h3),
.kb-prose :deep(h4) {
  font-weight: 600;
  color: rgba(255, 255, 255, 0.94);
  margin-top: 1.4em;
  margin-bottom: 0.6em;
  line-height: 1.35;
  scroll-margin-top: 16px;
  border-radius: 4px;
  transition: background-color 0.35s ease;
}
.kb-prose :deep(h1) { font-size: 24px; padding-bottom: 6px; border-bottom: 1px solid #303030; }
.kb-prose :deep(h2) { font-size: 20px; }
.kb-prose :deep(h3) { font-size: 17px; }
.kb-prose :deep(h4) { font-size: 15px; }
.kb-prose.auto-num :deep(h1)::before,
.kb-prose.auto-num :deep(h2)::before,
.kb-prose.auto-num :deep(h3)::before,
.kb-prose.auto-num :deep(h4)::before {
  content: attr(data-num) ' ';
  color: #69b1ff;
  margin-right: 4px;
  font-weight: 500;
}
.kb-prose :deep(.kb-heading-flash) {
  background-color: rgba(24, 144, 255, 0.25) !important;
}
.kb-prose :deep(p) { margin: 0.7em 0; }
.kb-prose :deep(ul), .kb-prose :deep(ol) { padding-left: 1.6em; margin: 0.6em 0; }
.kb-prose :deep(li) { margin: 0.25em 0; }
.kb-prose :deep(a) { color: #69b1ff; }
.kb-prose :deep(blockquote) {
  margin: 0.9em 0;
  padding: 10px 14px;
  border-left: 4px solid #1890ff;
  background: rgba(24, 144, 255, 0.08);
  color: rgba(255, 255, 255, 0.72);
  border-radius: 0 6px 6px 0;
}
.kb-prose :deep(pre) {
  margin: 0.9em 0;
  padding: 14px 16px;
  background: #111;
  border: 1px solid #303030;
  color: #e2e8f0;
  border-radius: 8px;
  overflow-x: auto;
  font-size: 13px;
  line-height: 1.55;
}
.kb-prose :deep(code) {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 0.9em;
  padding: 2px 5px;
  border-radius: 4px;
  background: rgba(255, 255, 255, 0.1);
  color: #ff9c6e;
}
.kb-prose :deep(pre code) { padding: 0; background: transparent; color: inherit; }
.kb-prose :deep(table) {
  width: 100%;
  border-collapse: collapse;
  margin: 1em 0;
  display: block;
  overflow-x: auto;
}
.kb-prose :deep(th), .kb-prose :deep(td) {
  border: 1px solid #383838;
  padding: 8px 12px;
  text-align: left;
  min-width: 90px;
}
.kb-prose :deep(th) { background: #262626; font-weight: 600; color: rgba(255, 255, 255, 0.92); }
.kb-prose :deep(img) { max-width: 100%; border-radius: 6px; margin: 8px 0; }
.kb-prose :deep(.kb-mermaid-box) {
  margin: 14px 0;
  padding: 16px;
  background: #f8fafc;
  border: 1px solid #303030;
  border-radius: 10px;
  overflow-x: auto;
  text-align: center;
}
.kb-prose :deep(.kb-mindmap-box) {
  margin: 14px 0;
  padding: 14px 16px;
  background: #181818;
  border: 1px solid rgba(24, 144, 255, 0.35);
  border-radius: 10px;
}
.kb-prose :deep(.kb-mm-badge) {
  font-size: 12px;
  font-weight: 600;
  color: #69b1ff;
  margin-bottom: 8px;
}
.kb-prose :deep(.kb-mm-node) { margin: 4px 0; }
.kb-prose :deep(.kb-mm-node summary) {
  cursor: pointer;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.9);
  padding: 3px 6px;
  border-radius: 5px;
}
.kb-prose :deep(.kb-mm-node summary:hover) { background: #2a2a2a; }
.kb-prose :deep(.kb-mm-children) {
  margin-left: 18px;
  padding-left: 12px;
  border-left: 2px solid #303030;
}
.kb-prose :deep(.kb-mm-leaf) { padding: 2px 6px; font-size: 13.5px; color: rgba(255, 255, 255, 0.78); }
.kb-prose :deep(.kb-mm-note) { font-size: 12px; color: rgba(255, 255, 255, 0.45); font-weight: 400; margin-left: 6px; }

.kb-outline {
  width: 210px;
  flex-shrink: 0;
  position: sticky;
  top: 16px;
  border-left: 1px solid #303030;
  padding-left: 12px;
  max-height: calc(100vh - 200px);
  overflow-y: auto;
}
.kb-outline.collapsed { width: 32px; padding-left: 6px; }
.kb-outline-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.55);
  margin-bottom: 8px;
}
.kb-outline.collapsed .kb-outline-head span { display: none; }
.kb-pin-btn { border: none; background: transparent; cursor: pointer; padding: 2px 4px; font-size: 12px; border-radius: 4px; color: rgba(255, 255, 255, 0.65); }
.kb-pin-btn:hover { background: #2a2a2a; }
.kb-outline-list { display: flex; flex-direction: column; gap: 2px; }
.kb-outline-item {
  display: flex;
  gap: 4px;
  font-size: 12.5px;
  line-height: 1.5;
  color: rgba(255, 255, 255, 0.62);
  padding: 4px 6px;
  border-radius: 5px;
  cursor: pointer;
  text-decoration: none;
}
.kb-outline-item:hover { background: #2a2a2a; color: #fff; }
.kb-outline-item.active { background: rgba(24, 144, 255, 0.18); color: #69b1ff; font-weight: 500; }
.kb-outline-item.lvl-2 { padding-left: 14px; }
.kb-outline-item.lvl-3 { padding-left: 24px; }
.kb-outline-item.lvl-4 { padding-left: 34px; }
.kb-outline-num { color: rgba(255, 255, 255, 0.4); flex-shrink: 0; }
.kb-outline-txt { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.kb-minimap { display: flex; flex-direction: column; gap: 6px; cursor: pointer; padding: 4px 0; }
.kb-mini-bar { display: block; height: 2px; background: #434343; border-radius: 2px; }
.kb-mini-bar.lvl-1 { width: 18px; background: #8c8c8c; }
.kb-mini-bar.lvl-2 { width: 14px; margin-left: 4px; }
.kb-mini-bar.lvl-3 { width: 10px; margin-left: 8px; }
.kb-mini-bar.lvl-4 { width: 8px; margin-left: 10px; }

@media (max-width: 1280px) {
  .kb-outline { display: none; }
}
@media print {
  .kb-prose, .kb-prose :deep(h1), .kb-prose :deep(h2), .kb-prose :deep(h3), .kb-prose :deep(h4) { color: #111 !important; }
  .kb-outline, .kb-sel-pop { display: none !important; }
}
</style>
