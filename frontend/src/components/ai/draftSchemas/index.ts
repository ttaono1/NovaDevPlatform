/**
 * 纯中台草稿类型混合注册表（「轻元数据 + 独立表单子组件 Map」，空壳无硬编码业务）
 *
 * 依赖反转（IoC）：
 * - NovaDev 宿主在 `src/bootstrap/registerNovadevAi.ts` 注册默认草稿类型；
 * - 未来新增 Wiki / 项目计划 / 外部平台工单草稿时，只需在宿主侧调用 `registerDraftType(...)` 即可。
 */
import type { Component } from 'vue'

export interface DraftTypeRegistration {
  intentType: string
  actionLabel: string
  actionColor: string
  typeText: string
  adoptedLabel?: string
  /** 可选自定义表单子组件（每组件 ~80-100 行，天然支持级联下拉） */
  editFormComponent?: Component
  /** 可选自定义查看态展示组件 */
  viewBodyComponent?: Component
}

const REGISTRY: Record<string, DraftTypeRegistration> = {}

export function registerDraftType(reg: DraftTypeRegistration): void {
  REGISTRY[reg.intentType] = reg
}

export function getDraftTypeMeta(intentType: string): DraftTypeRegistration {
  return (
    REGISTRY[intentType] || {
      intentType,
      actionLabel: '草稿',
      actionColor: 'default',
      typeText: intentType || '待确认草稿',
      adoptedLabel: '已执行',
    }
  )
}

export function listRegisteredDraftTypes(): DraftTypeRegistration[] {
  return Object.values(REGISTRY)
}
