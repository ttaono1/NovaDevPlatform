/**
 * 路由上下文自动解析器（老页面 Day 1 零改动上下文感知）
 * 根据当前 Vue Route 自动识别所在业务模块、entity_type、entity_id 与 project_id，
 * 供右上角全局悬浮 AiChatDrawer 自动注入上下文并切换快捷提示词。
 */
import type { RouteLocationNormalizedLoaded } from 'vue-router'
import { getDomainPreset, getDomainQuickPrompts, type DomainQuickPrompt } from '@/components/ai/domainAiPresets'

export interface ResolvedRouteAiContext {
  route: string
  title: string
  entity_type?: string
  entity_id?: string
  project_id?: string
  badgeLabel: string
  starters: DomainQuickPrompt[]
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

function pickUuid(val: unknown): string | undefined {
  const s = Array.isArray(val) ? String(val[0] || '') : String(val || '')
  return UUID_RE.test(s.trim()) ? s.trim() : undefined
}

export function resolveRouteAiContext(route: RouteLocationNormalizedLoaded): ResolvedRouteAiContext {
  const name = String(route.name || '')
  const path = String(route.path || '')
  const title = String(route.meta?.title || path || '当前页面')
  const paramId = pickUuid(route.params?.id)
  const queryProjectId = pickUuid(route.query?.project_id || route.params?.projectId)

  let entityType: string | undefined
  let entityId: string | undefined
  let projectId: string | undefined = queryProjectId

  if (name === 'defect-detail' || /^\/defects\/[^/]+$/.test(path)) {
    entityType = 'defect'
    entityId = paramId
  } else if (name === 'PlanDetail' || /^\/api-test\/plans\/[^/]+$/.test(path)) {
    entityType = 'test_plan'
    entityId = paramId
  } else if (
    name === 'ProjectWorkspace' ||
    name === 'ProjectDetail' ||
    /^\/management\/projects\/[^/]+$/.test(path) ||
    /^\/projects\/[^/]+$/.test(path)
  ) {
    entityType = 'project'
    entityId = paramId
    projectId = paramId || projectId
  } else if (name === 'SuiteExecution' || /^\/cases\/suites\/[^/]+\/execute$/.test(path) || /^\/testing\/suites\/[^/]+$/.test(path)) {
    entityType = 'suite'
    entityId = paramId
  } else if (/^\/requirements\/[^/]+$/.test(path)) {
    entityType = 'wi_requirement'
    entityId = paramId
  } else if (path.startsWith('/requirements')) {
    entityType = 'wi_requirement'
  } else if (/^\/tasks\/[^/]+$/.test(path)) {
    entityType = 'wi_task'
    entityId = paramId
  } else if (path.startsWith('/tasks')) {
    entityType = 'wi_task'
  } else if (name === 'AIDocuments' || path.startsWith('/ai/documents')) {
    entityType = 'requirement'
  } else if (name === 'defect-list' || path.startsWith('/defects')) {
    entityType = 'defect'
  } else if (name === 'ApiPlans' || path.startsWith('/api-test/plans')) {
    entityType = 'test_plan'
  }

  const preset = getDomainPreset(entityType)
  const badgeLabel = entityId && preset ? `${preset.displayLabel}上下文已锁定` : title

  return {
    route: route.fullPath,
    title,
    ...(entityType ? { entity_type: entityType } : {}),
    ...(entityId ? { entity_id: entityId } : {}),
    ...(projectId ? { project_id: projectId } : {}),
    badgeLabel,
    starters: getDomainQuickPrompts(entityType),
  }
}
