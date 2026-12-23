/**
 * 纯中台业务域 AI 快捷提示词注册表（空壳，不包含任何写死的业务名词）
 *
 * 依赖反转（IoC）：
 * - NovaDev 宿主在 `src/bootstrap/registerNovadevAi.ts` 中默认注册缺陷、测试计划、项目、需求等域；
 * - 外部平台通过 /embed/ai/* 嵌入时，可直接通过 SDK props 传入自己的 quickPrompts，零耦合。
 */

export interface DomainQuickPrompt {
  label: string
  desc?: string
  prompt: string
}

export interface DomainAiPreset {
  entityType: string
  displayLabel: string
  aliases?: string[]
  prompts: DomainQuickPrompt[]
}

const PRESET_REGISTRY: Record<string, DomainAiPreset> = {}
const ALIAS_MAP: Record<string, string> = {}
let defaultPrompts: DomainQuickPrompt[] = [
  {
    label: '汇总当前工作态势',
    desc: '快速梳理我负责的核心事项与风险',
    prompt: '请汇总我当前负责项目的整体进展与主要阻塞风险。',
  },
  {
    label: '生成今日工作日报',
    desc: '自动整理当日进展与待办事项',
    prompt: '请帮我生成今天的工作日报（精简版 + 详细版）。',
  },
]

export function registerDomainAlias(alias: string, canonicalType: string): void {
  const a = alias.trim().toLowerCase()
  const c = canonicalType.trim().toLowerCase()
  if (a && c) ALIAS_MAP[a] = c
}

export function registerDomainPreset(preset: DomainAiPreset): void {
  const key = preset.entityType.trim().toLowerCase()
  if (!key) return
  PRESET_REGISTRY[key] = { ...preset, entityType: key }
  ALIAS_MAP[key] = key
  for (const a of preset.aliases || []) {
    registerDomainAlias(a, key)
  }
}

export function setDefaultQuickPrompts(prompts: DomainQuickPrompt[]): void {
  if (Array.isArray(prompts) && prompts.length) {
    defaultPrompts = prompts
  }
}

export function normalizeDomainType(raw?: string | null): string {
  const s = String(raw || '').trim().toLowerCase()
  return ALIAS_MAP[s] || s
}

export function getDomainPreset(entityType?: string | null): DomainAiPreset | null {
  const key = normalizeDomainType(entityType)
  return PRESET_REGISTRY[key] || null
}

export function getDomainQuickPrompts(entityType?: string | null): DomainQuickPrompt[] {
  return getDomainPreset(entityType)?.prompts || defaultPrompts
}

export function listRegisteredDomainPresets(): DomainAiPreset[] {
  return Object.values(PRESET_REGISTRY)
}
