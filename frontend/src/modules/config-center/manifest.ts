/**
 * config_center 前端模块声明（统一配置中心核心页：AI 模型、提示词、通知管理、飞书自建应用）
 *
 * 路径、name 与权限码 100% 保持原状。
 */

import { registerFrontendModule, type FrontendModuleManifest } from '@/core/moduleRegistry'

export const configCenterModuleManifest: FrontendModuleManifest = {
  code: 'config_center',
  name: '统一配置与数据中心',
  menuParent: null,
  routes: [
    {
      path: 'settings/config-center',
      name: 'SettingsConfigCenter',
      component: () => import('@/modules/config-center/views/ConfigCenterAdmin.vue'),
      meta: { title: '系统参数与字典', permission: 'config:ai:view' },
    },
    {
      path: 'settings/ai-models',
      name: 'SettingsAI',
      component: () => import('@/modules/config-center/views/AIModelConfig.vue'),
      meta: { title: 'AI 模型配置', permission: 'config:ai:view' },
    },
    {
      path: 'settings/prompts',
      name: 'SettingsPrompts',
      component: () => import('@/modules/config-center/views/PromptConfig.vue'),
      meta: { title: '提示词管理', permission: 'config:prompt:view' },
    },
    {
      path: 'settings/notifications',
      name: 'SettingsNotifications',
      component: () => import('@/modules/config-center/views/NotificationConfig.vue'),
      meta: { title: '通知管理', permission: 'config:notify:view' },
    },
    {
      path: 'settings/feishu-bot',
      name: 'SettingsFeishuBot',
      component: () => import('@/modules/config-center/views/FeishuBotConfig.vue'),
      meta: { title: '飞书自建应用', permission: 'config:notify:view' },
    },
  ],
}

registerFrontendModule(configCenterModuleManifest)
