/**
 * 轻量零依赖 HTML 白名单 XSS 清洗 & 安全 @提及文本节点高亮
 *
 * 1. 基于浏览器原生 DOMParser 解析，仅保留安全标签与安全属性；
 * 2. 彻底剔除 <script> / <iframe> / <object> / <style> / on* 事件处理器与 javascript: / vbscript: 协议；
 * 3. highlightMentions 仅遍历 Node.TEXT_NODE（跳过 <code>/<pre>/<a> 和已有 .mention-tag），
 *    绝不破坏 <img src="/@..."> 等 HTML 属性，也绝不重复嵌套包裹。
 */

const ALLOWED_TAGS = new Set([
  'A', 'ABBR', 'B', 'BLOCKQUOTE', 'BR', 'CODE', 'DEL', 'DIV', 'EM',
  'H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'HR', 'I', 'IMG', 'LI', 'OL',
  'P', 'PRE', 'S', 'SPAN', 'STRONG', 'SUB', 'SUP', 'TABLE', 'TBODY',
  'TD', 'TH', 'THEAD', 'TR', 'U', 'UL',
])

const DROP_WITH_CONTENT_TAGS = new Set([
  'SCRIPT', 'STYLE', 'IFRAME', 'OBJECT', 'EMBED', 'APPLET', 'NOSCRIPT', 'SVG', 'MATH', 'FORM',
])

const ALLOWED_ATTRS = new Set([
  'href', 'src', 'alt', 'title', 'class', 'target', 'rel',
  'width', 'height', 'colspan', 'rowspan', 'data-id', 'data-user-id', 'data-value',
])

const SAFE_STYLE_PROPS = new Set([
  'width', 'height', 'max-width', 'max-height', 'color', 'background-color', 'text-align',
])

export function escapeHtml(raw: string): string {
  return String(raw || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

function isSafeUrl(url: string, allowDataImage: boolean): boolean {
  const cleaned = url.replace(/[\u0000-\u0020]+/g, '').toLowerCase()
  if (!cleaned) return true
  if (cleaned.startsWith('/') || cleaned.startsWith('#') || cleaned.startsWith('./') || cleaned.startsWith('../')) {
    return true
  }
  if (cleaned.startsWith('http://') || cleaned.startsWith('https://') || cleaned.startsWith('mailto:')) {
    return true
  }
  if (allowDataImage && /^data:image\/(png|jpeg|jpg|gif|webp|bmp);base64,/i.test(cleaned)) {
    return true
  }
  return false
}

function sanitizeStyleAttr(rawStyle: string): string {
  const safePairs: string[] = []
  for (const part of rawStyle.split(';')) {
    const idx = part.indexOf(':')
    if (idx <= 0) continue
    const prop = part.slice(0, idx).trim().toLowerCase()
    const val = part.slice(idx + 1).trim()
    if (!SAFE_STYLE_PROPS.has(prop)) continue
    if (/url\s*\(|expression\s*\(|javascript:/i.test(val)) continue
    safePairs.push(`${prop}: ${val}`)
  }
  return safePairs.join('; ')
}

function cleanNode(node: Node, doc: Document): void {
  const children = Array.from(node.childNodes)
  for (const child of children) {
    if (child.nodeType === Node.COMMENT_NODE) {
      node.removeChild(child)
      continue
    }
    if (child.nodeType !== Node.ELEMENT_NODE) continue
    const el = child as HTMLElement
    const tag = el.tagName.toUpperCase()

    if (DROP_WITH_CONTENT_TAGS.has(tag)) {
      node.removeChild(el)
      continue
    }

    if (!ALLOWED_TAGS.has(tag)) {
      // 保留文本内容，解包未知标签
      cleanNode(el, doc)
      while (el.firstChild) {
        node.insertBefore(el.firstChild, el)
      }
      node.removeChild(el)
      continue
    }

    // 清洗属性
    for (const attr of Array.from(el.attributes)) {
      const name = attr.name.toLowerCase()
      const value = attr.value
      if (name.startsWith('on')) {
        el.removeAttribute(attr.name)
        continue
      }
      if (name === 'style') {
        const cleanedStyle = sanitizeStyleAttr(value)
        if (cleanedStyle) el.setAttribute('style', cleanedStyle)
        else el.removeAttribute('style')
        continue
      }
      if (!ALLOWED_ATTRS.has(name)) {
        el.removeAttribute(attr.name)
        continue
      }
      if (name === 'href' && !isSafeUrl(value, false)) {
        el.removeAttribute(attr.name)
        continue
      }
      if (name === 'src' && !isSafeUrl(value, tag === 'IMG')) {
        el.removeAttribute(attr.name)
        continue
      }
    }

    if (tag === 'A' && el.getAttribute('href')) {
      el.setAttribute('target', '_blank')
      el.setAttribute('rel', 'noopener noreferrer')
    }

    cleanNode(el, doc)
  }
}

function highlightMentionsInTree(root: Node, doc: Document): void {
  const SKIP_TAGS = new Set(['CODE', 'PRE', 'A'])
  const walk = (node: Node) => {
    const children = Array.from(node.childNodes)
    for (const child of children) {
      if (child.nodeType === Node.ELEMENT_NODE) {
        const el = child as HTMLElement
        if (SKIP_TAGS.has(el.tagName.toUpperCase())) continue
        if (el.classList.contains('mention-tag') || el.classList.contains('mention')) continue
        walk(el)
      } else if (child.nodeType === Node.TEXT_NODE) {
        const text = child.nodeValue || ''
        if (!text.includes('@')) continue
        const regex = /(^|[^a-zA-Z0-9._\-])(@[\u4e00-\u9fa5a-zA-Z0-9_\-]+)/g
        let lastIndex = 0
        let match: RegExpExecArray | null
        const frag = doc.createDocumentFragment()
        let matched = false
        while ((match = regex.exec(text)) !== null) {
          matched = true
          const prefix = match[1]
          const mention = match[2]
          const start = match.index
          if (start > lastIndex) {
            frag.appendChild(doc.createTextNode(text.slice(lastIndex, start)))
          }
          if (prefix) {
            frag.appendChild(doc.createTextNode(prefix))
          }
          const span = doc.createElement('span')
          span.className = 'mention-tag'
          span.textContent = mention
          frag.appendChild(span)
          lastIndex = regex.lastIndex
        }
        if (matched) {
          if (lastIndex < text.length) {
            frag.appendChild(doc.createTextNode(text.slice(lastIndex)))
          }
          node.replaceChild(frag, child)
        }
      }
    }
  }
  walk(root)
}

export function sanitizeHtml(rawHtml: string, opts: { highlightMentions?: boolean } = {}): string {
  if (!rawHtml) return ''
  if (typeof DOMParser === 'undefined') {
    return escapeHtml(rawHtml)
  }
  const parser = new DOMParser()
  const doc = parser.parseFromString(rawHtml, 'text/html')
  cleanNode(doc.body, doc)
  if (opts.highlightMentions) {
    highlightMentionsInTree(doc.body, doc)
  }
  return doc.body.innerHTML
}
