/**
 * 多段 Python 预设脚本拼接工具
 *
 * 自动提取各段脚本中顶层的单行 import / from ... import 语句：
 * 1. `from __future__ import ...` 始终置顶（避免 Python SyntaxError）；
 * 2. 其余顶层 import 语句去重后统一置顶，避免多段拼接后重复 import；
 * 3. 多行括号导入（含 `(`）或缩进块内的延迟 import 保留在原位不动，防止破坏语法；
 * 4. 每段脚本主体前附加 `# === [预设脚本: 名称] ===` 分隔注释，方便阅读与微调。
 * 5. 与后端 backend/app/api/v1/api_asset.py 的 _merge_python_scripts_with_imports 是同一套规则，两处必须同步修改。
 */

export interface MergeableScript {
  name: string
  content: string
  /** 是否为编辑器中已有的原始脚本：为 true 时不包裹预设脚本注释头，避免多次追加套娃 */
  isExisting?: boolean
  /** 是否为追加模式新增的脚本：为 true 时使用起止边界标记，方便识别本次新增片段 */
  isAppended?: boolean
}

const SINGLE_LINE_IMPORT_RE = /^(?:import\s+.+|from\s+[A-Za-z0-9_.]+\s+import\s+.+)$/
const FUTURE_IMPORT_RE = /^from\s+__future__\s+import\s+.+$/

function splitTopLevelImports(code: string): {
  futureImports: string[]
  normalImports: string[]
  body: string
} {
  const futureImports: string[] = []
  const normalImports: string[] = []
  const bodyLines: string[] = []

  const lines = (code || '').replace(/\r\n/g, '\n').split('\n')
  let inTripleQuote: string | null = null

  for (const rawLine of lines) {
    // 简单跟踪顶层三引号多行字符串，避免误判文档字符串里的示例 import
    const trimmed = rawLine.trim()
    if (inTripleQuote) {
      bodyLines.push(rawLine)
      const count = rawLine.split(inTripleQuote).length - 1
      if (count % 2 === 1) inTripleQuote = null
      continue
    }
    for (const q of ['"""', "'''"]) {
      const count = rawLine.split(q).length - 1
      if (count % 2 === 1) {
        inTripleQuote = q
        break
      }
    }
    if (inTripleQuote) {
      bodyLines.push(rawLine)
      continue
    }

    // 只提取无缩进（顶层）、无括号折行、无反斜杠续行的标准 import
    const isTopLevel = rawLine.length > 0 && rawLine[0] !== ' ' && rawLine[0] !== '\t'
    if (
      isTopLevel &&
      SINGLE_LINE_IMPORT_RE.test(trimmed) &&
      !trimmed.includes('(') &&
      !trimmed.endsWith('\\')
    ) {
      if (FUTURE_IMPORT_RE.test(trimmed)) {
        futureImports.push(trimmed)
      } else {
        normalImports.push(trimmed)
      }
    } else {
      bodyLines.push(rawLine)
    }
  }

  // 去掉 body 首尾多余空行
  const body = bodyLines.join('\n').replace(/^\n+|\n+$/g, '')
  return { futureImports, normalImports, body }
}

export function mergePresetScripts(scripts: MergeableScript[]): string {
  if (!scripts.length) return ''

  const futureSet = new Set<string>()
  const importSet = new Set<string>()
  const blocks: string[] = []

  for (const s of scripts) {
    const { futureImports, normalImports, body } = splitTopLevelImports(s.content)
    futureImports.forEach(line => futureSet.add(line))
    normalImports.forEach(line => importSet.add(line))
    if (body) {
      if (s.isExisting) {
        blocks.push(body)
      } else if (s.isAppended) {
        blocks.push(`# >>> [本次追加预设脚本: ${s.name}] >>>\n${body}\n# <<< [结束: ${s.name}] <<<`)
      } else {
        blocks.push(`# === [预设脚本: ${s.name}] ===\n${body}`)
      }
    }
  }

  const headerParts: string[] = []
  if (futureSet.size > 0) headerParts.push(Array.from(futureSet).join('\n'))
  if (importSet.size > 0) headerParts.push(Array.from(importSet).join('\n'))

  const sections = [...headerParts, ...blocks].filter(Boolean)
  return sections.join('\n\n')
}
