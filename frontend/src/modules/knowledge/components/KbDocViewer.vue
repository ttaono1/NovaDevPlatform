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
import { message } from 'ant-design-vue'
import { knowledgeApi, type KbCommentItem } from '../api/knowledgeApi'
import type { PendingQuoteSelection } from './KbInlineCommentSidebar.vue'

const props = defineProps<{
  docId?: string
  title?: string
  markdown?: string | null
  comments?: KbCommentItem[]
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
  (e: 'select-comment', commentId: string): void
  (e: 'reading-progress', payload: { percent: number; activeHeading: string }): void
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
const lightboxOpen = ref(false)
const lightboxImages = ref<string[]>([])
const lightboxIdx = ref(0)
const lightboxZoom = ref(1)
const selectionPopup = ref<{ top: number; left: number; payload: PendingQuoteSelection } | null>(null)

const mermaidSvgCache = new Map<string, string>()
let refreshPromise: Promise<Record<string, string>> | null = null
let lazyObserver: IntersectionObserver | null = null
let scrollSpyObserver: IntersectionObserver | null = null
let scrollTarget: HTMLElement | Window | null = null

const currentLightboxSrc = computed(() => lightboxImages.value[lightboxIdx.value] || '')

const watermarkBgStyle = computed(() => {
  if (!props.watermarkText) return {}
  const txt = props.watermarkText.replace(/[<>&"']/g, '')
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="320" height="190"><text x="50%" y="50%" fill="rgba(255,255,255,0.07)" font-size="15" font-family="sans-serif" text-anchor="middle" transform="rotate(-24 160 95)">${txt}</text></svg>`
  return { backgroundImage: `url("data:image/svg+xml;utf8,${encodeURIComponent(svg)}")` }
})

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
    // H1~H3 章节折叠按钮（不污染 h.textContent 大纲文本）
    if (level <= 3 && !h.querySelector('.kb-fold-btn')) {
      const btn = document.createElement('button')
      btn.type = 'button'
      btn.className = 'kb-fold-btn'
      btn.textContent = '▾'
      btn.title = '折叠/展开本节'
      btn.onclick = (ev) => {
        ev.stopPropagation()
        toggleSectionFold(h, level, btn)
      }
      h.prepend(btn)
    }
    const cleanText = (h.textContent || '').replace(/^[▾▸]\s*/, '').trim()
    list.push({ id, level, text: cleanText, numberLabel: numLabel })
  })
  headings.value = list
  if (list.length && !activeHeadingId.value) activeHeadingId.value = list[0].id
  setupScrollSpy(nodes)
}

function toggleSectionFold(headingEl: HTMLElement, level: number, btn: HTMLButtonElement) {
  const collapsed = headingEl.dataset.folded === '1'
  headingEl.dataset.folded = collapsed ? '0' : '1'
  btn.textContent = collapsed ? '▾' : '▸'
  let cur = headingEl.nextElementSibling as HTMLElement | null
  while (cur) {
    if (/^H[1-4]$/.test(cur.tagName)) {
      const nextLvl = Number(cur.tagName.slice(1))
      if (nextLvl <= level) break
    }
    cur.style.display = collapsed ? '' : 'none'
    cur = cur.nextElementSibling as HTMLElement | null
  }
}

function setupScrollSpy(headingNodes: HTMLElement[]) {
  scrollSpyObserver?.disconnect()
  if (!headingNodes.length) return
  scrollSpyObserver = new IntersectionObserver(
    (entries) => {
      const visible = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)
      if (visible.length) {
        const hit = visible[0].target as HTMLElement
        activeHeadingId.value = hit.id
        emitReadingProgress()
      }
    },
    { rootMargin: '-10% 0px -75% 0px', threshold: 0 },
  )
  headingNodes.forEach((n) => scrollSpyObserver?.observe(n))
}

function findScrollContainer(el: HTMLElement | null): HTMLElement | Window {
  let cur = el?.parentElement || null
  while (cur) {
    const oy = window.getComputedStyle(cur).overflowY
    if (oy === 'auto' || oy === 'scroll') return cur
    cur = cur.parentElement
  }
  return window
}

function emitReadingProgress() {
  const sc = scrollTarget
  let percent = 0
  if (sc && sc !== window) {
    const el = sc as HTMLElement
    const max = Math.max(1, el.scrollHeight - el.clientHeight)
    percent = Math.min(100, Math.max(0, Math.round((el.scrollTop / max) * 100)))
  } else {
    const max = Math.max(1, document.documentElement.scrollHeight - window.innerHeight)
    percent = Math.min(100, Math.max(0, Math.round((window.scrollY / max) * 100)))
  }
  const active = headings.value.find((h) => h.id === activeHeadingId.value)
  emit('reading-progress', { percent, activeHeading: active?.text || '' })
}

async function renderSingleMermaid(pre: HTMLElement, codeEl: HTMLElement, idx: number) {
  if (pre.dataset.mmdDone === '1') return
  pre.dataset.mmdDone = '1'
  try {
    const mermaidMod = await import('mermaid')
    const mermaid = mermaidMod.default
    mermaid.initialize({ startOnLoad: false, theme: 'dark', securityLevel: 'strict' })
    const src = (codeEl.textContent || '').trim()
    let svg = mermaidSvgCache.get(src)
    if (!svg) {
      const out = await mermaid.render(`kb-mmd-${Date.now()}-${idx}`, src)
      svg = out.svg
      mermaidSvgCache.set(src, svg)
    }
    const wrap = document.createElement('div')
    wrap.className = 'kb-mermaid-box'
    wrap.innerHTML = DOMPurify.sanitize(svg, { USE_PROFILES: { svg: true, svgFilters: true } })
    pre.replaceWith(wrap)
  } catch {
    // 保留源码块兜底
  }
}

async function renderKatexElement(el: HTMLElement, displayMode: boolean) {
  if (el.dataset.katexDone === '1') return
  el.dataset.katexDone = '1'
  try {
    const [katexMod] = await Promise.all([import('katex'), import('katex/dist/katex.min.css')])
    const katex = katexMod.default
    if (displayMode) {
      const expr = (el.textContent || '').trim().slice(2, -2).trim()
      el.innerHTML = katex.renderToString(expr, { displayMode: true, throwOnError: false })
    } else {
      const html = el.innerHTML
      el.innerHTML = html.replace(/(?<!\$)\$(?!\$)([^$\n]+?)\$(?!\$)/g, (_m, expr) => {
        try {
          return katex.renderToString(expr.trim(), { displayMode: false, throwOnError: false })
        } catch {
          return _m
        }
      })
    }
  } catch {
    // 降级保留原公式文本
  }
}

function enhanceCodeBlocks(root: HTMLElement) {
  const pres = Array.from(root.querySelectorAll('pre')) as HTMLElement[]
  for (const pre of pres) {
    const code = pre.querySelector('code')
    if (!code) continue
    if (code.classList.contains('language-mermaid') || code.classList.contains('language-mindmap')) continue
    if (pre.parentElement?.classList.contains('kb-code-wrap')) continue

    const langMatch = (code.className || '').match(/language-([a-zA-Z0-9_+#-]+)/)
    const lang = langMatch ? langMatch[1] : 'code'
    const text = code.textContent || ''
    const lineCount = text.split('\n').length

    const wrap = document.createElement('div')
    wrap.className = 'kb-code-wrap'
    const bar = document.createElement('div')
    bar.className = 'kb-code-bar'
    const badge = document.createElement('span')
    badge.className = 'kb-code-lang'
    badge.textContent = `${lang} · ${lineCount} 行`
    const actions = document.createElement('div')
    actions.className = 'kb-code-actions'
    if (lineCount > 40) {
      pre.classList.add('kb-code-folded')
      const foldBtn = document.createElement('button')
      foldBtn.type = 'button'
      foldBtn.textContent = '展开全部'
      foldBtn.onclick = () => {
        const folded = pre.classList.toggle('kb-code-folded')
        foldBtn.textContent = folded ? '展开全部' : '收起代码'
      }
      actions.appendChild(foldBtn)
    }
    const copyBtn = document.createElement('button')
    copyBtn.type = 'button'
    copyBtn.textContent = '复制'
    copyBtn.onclick = async () => {
      try {
        await navigator.clipboard.writeText(text)
        copyBtn.textContent = '✓ 已复制'
        window.setTimeout(() => { copyBtn.textContent = '复制' }, 1500)
      } catch {
        message.warning('复制失败')
      }
    }
    actions.appendChild(copyBtn)
    bar.appendChild(badge)
    bar.appendChild(actions)
    pre.parentNode?.insertBefore(wrap, pre)
    wrap.appendChild(bar)
    wrap.appendChild(pre)
  }
}

function applyCommentHighlights() {
  const el = bodyRef.value
  const list = (props.comments || []).filter((c) => !c.is_resolved && c.quote_text && c.quote_text.trim().length >= 2)
  if (!el || !list.length) return
  // 清理旧标记防止重复嵌套
  el.querySelectorAll('mark.kb-quote-mark').forEach((m) => {
    m.replaceWith(document.createTextNode(m.textContent || ''))
  })
  el.normalize()
  const blocks = Array.from(el.querySelectorAll('p, li, td, blockquote')) as HTMLElement[]
  for (const c of list) {
    const q = (c.quote_text || '').trim()
    const pre = (c.prefix_text || '').trim().slice(-12)
    const suf = (c.suffix_text || '').trim().slice(0, 12)
    const candidate =
      blocks.find((b) => {
        const t = b.textContent || ''
        if (!t.includes(q)) return false
        if (pre && t.includes(pre + q)) return true
        if (suf && t.includes(q + suf)) return true
        return false
      }) || blocks.find((b) => (b.textContent || '').includes(q))
    if (!candidate) continue
    const walker = document.createTreeWalker(candidate, NodeFilter.SHOW_TEXT)
    let node: Text | null
    while ((node = walker.nextNode() as Text | null)) {
      const idx = (node.nodeValue || '').indexOf(q)
      if (idx >= 0) {
        const range = document.createRange()
        range.setStart(node, idx)
        range.setEnd(node, idx + q.length)
        const mark = document.createElement('mark')
        mark.className = 'kb-quote-mark'
        mark.dataset.commentId = c.id
        mark.title = `${c.author_name}: ${c.content}`
        mark.onclick = (ev) => {
          ev.stopPropagation()
          emit('select-comment', c.id)
        }
        try {
          range.surroundContents(mark)
        } catch {
          // 跨节点选区跳过
        }
        break
      }
    }
  }
}

async function enhanceRichBlocks() {
  const el = bodyRef.value
  if (!el) return

  lazyObserver?.disconnect()
  const lazyTasks = new WeakMap<Element, () => void>()
  lazyObserver = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue
        const fn = lazyTasks.get(entry.target)
        if (fn) {
          lazyObserver?.unobserve(entry.target)
          fn()
        }
      }
    },
    { rootMargin: '400px 0px' },
  )

  // 1. 按需视口懒渲染 Mermaid 图表（IntersectionObserver 400px 预热 + SVG 哈希缓存）
  const mermaidBlocks = Array.from(el.querySelectorAll('pre > code.language-mermaid')) as HTMLElement[]
  mermaidBlocks.forEach((codeEl, idx) => {
    const pre = codeEl.parentElement
    if (!pre) return
    lazyTasks.set(pre, () => void renderSingleMermaid(pre, codeEl, idx))
    lazyObserver?.observe(pre)
  })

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

  // 3. 常规代码块增强（语言徽章 + 一键复制 + >40行折叠）
  enhanceCodeBlocks(el)

  // 4. 按需视口懒渲染 KaTeX 块级（$$...$$）与行内公式（$...$）
  if ((props.markdown || '').includes('$')) {
    const paras = Array.from(el.querySelectorAll('p, li, td')) as HTMLElement[]
    for (const p of paras) {
      const t = (p.textContent || '').trim()
      if (t.startsWith('$$') && t.endsWith('$$') && t.length > 4) {
        lazyTasks.set(p, () => void renderKatexElement(p, true))
        lazyObserver?.observe(p)
      } else if (/(?<!\$)\$(?!\$)[^$\n]+?\$(?!\$)/.test(t)) {
        lazyTasks.set(p, () => void renderKatexElement(p, false))
        lazyObserver?.observe(p)
      }
    }
  }

  // 5. 图片懒加载、灯箱多图导航与批量 HMAC 过期签名静默续签（支持整页多图同时恢复）
  const imgs = Array.from(el.querySelectorAll('img')) as HTMLImageElement[]
  lightboxImages.value = imgs.map((i) => i.src)
  imgs.forEach((img, idx) => {
    img.loading = 'lazy'
    img.decoding = 'async'
    img.style.cursor = 'zoom-in'
    img.onclick = () => {
      lightboxImages.value = imgs.map((i) => i.src)
      lightboxIdx.value = idx
      lightboxZoom.value = 1
      lightboxOpen.value = true
    }
    img.onerror = async () => {
      if (!props.docId || img.dataset.kbRefreshed === '1') return
      img.dataset.kbRefreshed = '1'
      try {
        if (!refreshPromise) {
          refreshPromise = knowledgeApi
            .refreshAssetUrls(props.docId)
            .then((r) => r.urls || {})
            .finally(() => {
              window.setTimeout(() => { refreshPromise = null }, 3000)
            })
        }
        const urls = await refreshPromise
        // 一次性更新整页所有已过期图片，避免多图只有第一张刷新的 Bug
        for (const pageImg of imgs) {
          for (const [aid, newUrl] of Object.entries(urls)) {
            if (pageImg.src.includes(aid) && pageImg.src !== newUrl) {
              pageImg.dataset.kbRefreshed = '1'
              pageImg.src = newUrl
            }
          }
        }
      } catch {
        // 忽略
      }
    }
  })

  // 6. 划词批注高亮标记
  applyCommentHighlights()

  // 7. 搜索/AI 引用关键词自动定位高亮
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
  // 计算选区在正文中的精确偏移（避免全文重复词总是命中第一次出现）
  const preRange = document.createRange()
  preRange.selectNodeContents(bodyRef.value)
  preRange.setEnd(range.startContainer, range.startOffset)
  const exactPos = preRange.toString().length
  const full = bodyRef.value.textContent || ''
  const pos = exactPos >= 0 && full.slice(exactPos, exactPos + text.length) === text ? exactPos : full.indexOf(text)
  const prefix = pos >= 0 ? full.slice(Math.max(0, pos - 30), pos) : ''
  const suffix = pos >= 0 ? full.slice(pos + text.length, pos + text.length + 30) : ''
  const rect = range.getBoundingClientRect()
  selectionPopup.value = {
    top: Math.max(8, rect.top - 42),
    left: Math.max(8, rect.left + rect.width / 2 - 56),
    payload: { quote_text: text, prefix_text: prefix, suffix_text: suffix },
  }
}

async function copyDocAs(mode: 'rich' | 'md' | 'link') {
  try {
    if (mode === 'md') {
      await navigator.clipboard.writeText(`# ${props.title || ''}\n\n${props.markdown || ''}`)
      message.success('已复制标准 Markdown')
    } else if (mode === 'link') {
      const url = window.location.href
      await navigator.clipboard.writeText(`[${props.title || '知识文档'}](${url})`)
      message.success('已复制带标题链接')
    } else {
      const html = bodyRef.value?.innerHTML || sanitizedHtml.value
      const plain = bodyRef.value?.innerText || props.markdown || ''
      if (typeof ClipboardItem !== 'undefined' && navigator.clipboard.write) {
        await navigator.clipboard.write([
          new ClipboardItem({
            'text/html': new Blob([html], { type: 'text/html' }),
            'text/plain': new Blob([plain], { type: 'text/plain' }),
          }),
        ])
      } else {
        await navigator.clipboard.writeText(plain)
      }
      message.success('已复制富文本（可直接粘贴至飞书/Word/邮件）')
    }
  } catch {
    message.warning('复制失败，请检查浏览器剪贴板权限')
  }
}

function onLightboxWheel(e: WheelEvent) {
  e.preventDefault()
  const delta = e.deltaY < 0 ? 0.15 : -0.15
  lightboxZoom.value = Math.min(3, Math.max(0.4, Number((lightboxZoom.value + delta).toFixed(2))))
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

defineExpose({ focusAndFlashText, copyDocAs })

watch(
  () => [sanitizedHtml.value, props.autoNumberHeadings, props.highlightText],
  async () => {
    refreshPromise = null
    await nextTick()
    collectHeadings()
    await enhanceRichBlocks()
  },
  { immediate: true },
)

watch(
  () => props.comments,
  async () => {
    await nextTick()
    applyCommentHighlights()
  },
  { deep: true },
)

function onDocClick(e: MouseEvent) {
  if (!(e.target as HTMLElement)?.closest?.('.kb-sel-pop')) {
    selectionPopup.value = null
  }
}

function onScrollUpdate() {
  emitReadingProgress()
}

onMounted(() => {
  document.addEventListener('mousedown', onDocClick)
  scrollTarget = findScrollContainer(bodyRef.value)
  scrollTarget.addEventListener('scroll', onScrollUpdate, { passive: true })
})
onBeforeUnmount(() => {
  document.removeEventListener('mousedown', onDocClick)
  scrollTarget?.removeEventListener('scroll', onScrollUpdate)
  lazyObserver?.disconnect()
  scrollSpyObserver?.disconnect()
})
</script>

<template>
  <div class="kb-viewer-layout" :class="{ 'has-outline': showOutline !== false && headings.length > 0 && !compact }">
    <div v-if="watermarkText" class="kb-watermark-layer" :style="watermarkBgStyle" />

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

    <!-- 图片点击灯箱放大（滚轮缩放 + 上/下一张切换） -->
    <a-modal v-model:open="lightboxOpen" :footer="null" width="86%" centered>
      <div class="kb-lightbox-wrap" @wheel="onLightboxWheel">
        <div class="kb-lightbox-bar">
          <span>{{ lightboxIdx + 1 }} / {{ lightboxImages.length }} · 缩放 {{ Math.round(lightboxZoom * 100) }}%</span>
          <a-space size="small">
            <a-button size="small" :disabled="lightboxIdx <= 0" @click="lightboxIdx--; lightboxZoom = 1">上一张</a-button>
            <a-button size="small" :disabled="lightboxIdx >= lightboxImages.length - 1" @click="lightboxIdx++; lightboxZoom = 1">下一张</a-button>
            <a-button size="small" @click="lightboxZoom = Math.max(0.4, Number((lightboxZoom - 0.2).toFixed(2)))">-</a-button>
            <a-button size="small" @click="lightboxZoom = 1">100%</a-button>
            <a-button size="small" @click="lightboxZoom = Math.min(3, Number((lightboxZoom + 0.2).toFixed(2)))">+</a-button>
          </a-space>
        </div>
        <div class="kb-lightbox-stage">
          <img
            v-if="currentLightboxSrc"
            :src="currentLightboxSrc"
            :style="{ transform: `scale(${lightboxZoom})`, transition: 'transform 0.15s ease' }"
            style="max-width: 100%; max-height: 76vh; border-radius: 6px"
          />
        </div>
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
  background-repeat: repeat;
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
  background: #1a1a1a;
  border: 1px solid #303030;
  border-radius: 10px;
  overflow-x: auto;
  text-align: center;
}
.kb-prose :deep(.kb-fold-btn) {
  border: none;
  background: transparent;
  color: rgba(255, 255, 255, 0.45);
  cursor: pointer;
  font-size: 13px;
  margin-right: 4px;
  padding: 0 3px;
  border-radius: 4px;
}
.kb-prose :deep(.kb-fold-btn:hover) { background: #2c2c2c; color: #fff; }
.kb-prose :deep(.kb-code-wrap) {
  margin: 0.9em 0;
  border: 1px solid #303030;
  border-radius: 8px;
  overflow: hidden;
  background: #111;
}
.kb-prose :deep(.kb-code-wrap pre) {
  margin: 0;
  border: none;
  border-radius: 0;
}
.kb-prose :deep(.kb-code-folded) {
  max-height: 360px;
  overflow-y: hidden;
  mask-image: linear-gradient(180deg, #000 72%, transparent 100%);
}
.kb-prose :deep(.kb-code-bar) {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 4px 12px;
  background: #1c1c1c;
  border-bottom: 1px solid #2c2c2c;
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.55);
}
.kb-prose :deep(.kb-code-actions) { display: flex; gap: 6px; }
.kb-prose :deep(.kb-code-actions button) {
  border: 1px solid #383838;
  background: #262626;
  color: rgba(255, 255, 255, 0.8);
  border-radius: 4px;
  padding: 1px 8px;
  font-size: 11px;
  cursor: pointer;
}
.kb-prose :deep(.kb-code-actions button:hover) { border-color: #1890ff; color: #69b1ff; }
.kb-prose :deep(mark.kb-quote-mark) {
  background: rgba(250, 173, 20, 0.25);
  color: inherit;
  border-bottom: 2px solid rgba(250, 173, 20, 0.75);
  border-radius: 2px;
  padding: 0 2px;
  cursor: pointer;
}
.kb-prose :deep(mark.kb-quote-mark:hover) { background: rgba(250, 173, 20, 0.42); }
.kb-lightbox-wrap { display: flex; flex-direction: column; gap: 10px; }
.kb-lightbox-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12.5px;
  color: rgba(255, 255, 255, 0.75);
}
.kb-lightbox-stage {
  display: flex;
  justify-content: center;
  align-items: center;
  min-height: 55vh;
  overflow: auto;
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
