/**
 * ai_platform 前端模块声明（AI 工作台 + LLM 网关/Skill/宿主机配置 + 独立嵌入/分享页）
 *
 * 全部路由路径与 name 100% 保持原状。
 */

import type { RouteRecordRaw } from 'vue-router'
import { registerFrontendModule, type FrontendModuleManifest } from '@/core/moduleRegistry'

export const aiPlatformStandaloneRoutes: RouteRecordRaw[] = [
  {
    path: '/embed/ai/:mode',
    name: 'AIEmbedShell',
    component: () => import('@/modules/ai-platform/views/EmbedShell.vue'),
    meta: { title: 'NovaDev AI 嵌入中台' },
  },
  {
    path: '/share/:token',
    name: 'SharedFileView',
    component: () => import('@/modules/ai-platform/views/SharedFileView.vue'),
    meta: { title: '文件分享' },
  },
]

export const aiPlatformModuleManifest: FrontendModuleManifest = {
  code: 'ai_platform',
  name: 'AI 工作台与智能中台',
  menuParent: null,
  routes: [
    {
      path: 'ai/terminal',
      name: 'AITerminalWorkbench',
      component: () => import('@/modules/ai-platform/views/TerminalWorkbench.vue'),
      meta: { title: '终端', moduleCode: 'ai_platform' },
    },
    {
      path: 'ai/my-servers',
      name: 'AIMyServersWorkbench',
      component: () => import('@/modules/ai-platform/views/MyServersWorkbench.vue'),
      meta: { title: '我的服务器', moduleCode: 'ai_platform' },
    },
    {
      path: 'ai/files',
      name: 'AIFileManagerWorkbench',
      component: () => import('@/modules/ai-platform/views/FileManagerWorkbench.vue'),
      meta: { title: '文件', moduleCode: 'ai_platform' },
    },
    {
      path: 'ai/usage',
      name: 'AIUsageAndKeys',
      component: () => import('@/modules/ai-platform/views/UsageAndKeys.vue'),
      meta: { title: 'Token 用量', moduleCode: 'ai_platform' },
    },
    {
      path: 'ai/assistant',
      name: 'AIAssistantWorkbench',
      component: () => import('@/modules/ai-platform/views/AssistantWorkbench.vue'),
      meta: { title: '智能助手', moduleCode: 'ai_platform' },
    },
    {
      path: 'ai/claude',
      name: 'AIClaudeWorkbench',
      component: () => import('@/modules/ai-platform/views/ClaudeWorkbench.vue'),
      meta: { title: 'Claude 会话台', moduleCode: 'ai_platform' },
    },
    {
      path: 'ai/batch',
      name: 'AIBatchDispatchWorkbench',
      component: () => import('@/modules/ai-platform/views/BatchDispatchWorkbench.vue'),
      meta: { title: '批量执行', moduleCode: 'ai_platform' },
    },
    {
      path: 'ai/approvals',
      name: 'AIApprovalsAndBatch',
      component: () => import('@/modules/ai-platform/views/ApprovalsAndBatch.vue'),
      meta: { title: '草稿箱与审批', moduleCode: 'ai_platform' },
    },
    {
      path: 'ai/audit-reports',
      name: 'AIAuditReports',
      component: () => import('@/modules/ai-platform/views/AIAuditAndReports.vue'),
      meta: { title: 'AI 审计与报表', permission: 'config:ai:view', moduleCode: 'ai_platform' },
    },
    {
      path: 'settings/ai-gateway',
      name: 'SettingsAIGateway',
      component: () => import('@/modules/ai-platform/views/AIGatewayAdmin.vue'),
      meta: { title: 'LLM 网关管理', permission: 'config:ai:view', moduleCode: 'ai_platform' },
    },
    {
      path: 'settings/ai-skills',
      name: 'SettingsAISkills',
      component: () => import('@/modules/ai-platform/views/AISkillsAndAgents.vue'),
      meta: { title: 'Skill 与 Agent 配置', permission: 'config:ai:view', moduleCode: 'ai_platform' },
    },
    {
      path: 'settings/ai-servers',
      name: 'SettingsAIServers',
      component: () => import('@/modules/ai-platform/views/AIHostAndUsers.vue'),
      meta: { title: '执行服务器与审计', permission: 'config:ai:view', moduleCode: 'ai_platform' },
    },
    {
      path: 'settings/ai-audit-reports',
      redirect: '/ai/audit-reports',
    },
  ],
}

registerFrontendModule(aiPlatformModuleManifest)
