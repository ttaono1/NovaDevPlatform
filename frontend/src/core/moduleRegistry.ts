/**
 * NovaDev 前端可插拔模块注册器（ModuleRegistry）
 *
 * - 启动时静默拉取 GET /api/v1/system/modules（未登录态返回部署级 ENABLED_MODULES）；
 * - 登录成功或切换租户后调用 refreshModuleRegistry() 刷新；
 * - 提供响应式 isModuleEnabled(code)，用于侧边栏菜单、缺陷页 AI 入口及 AI 草稿页业务域的按需守卫；
 * - 拉取前或网络异常时默认全量放行（fail-open），保障现有功能零闪烁、零回归。
 */

import { computed, reactive, readonly } from 'vue'
import type { RouteRecordRaw } from 'vue-router'
import axios from 'axios'

export interface BackendModuleInfo {
  code: string
  name: string
  version: string
  required: boolean
  menu_parent: string | null
  enabled: boolean
}

export interface FrontendModuleManifest {
  code: string
  name: string
  menuParent?: string | null
  routes: RouteRecordRaw[]
}

const state = reactive<{
  loaded: boolean
  loading: boolean
  enabledCodes: Set<string> | null
  modules: BackendModuleInfo[]
  frontendManifests: Record<string, FrontendModuleManifest>
}>({
  loaded: false,
  loading: false,
  enabledCodes: null,
  modules: [],
  frontendManifests: {},
})

export function registerFrontendModule(manifest: FrontendModuleManifest): void {
  state.frontendManifests[manifest.code] = manifest
}

export function getFrontendModule(code: string): FrontendModuleManifest | undefined {
  return state.frontendManifests[code]
}

export function getRegisteredFrontendRoutes(): RouteRecordRaw[] {
  return Object.values(state.frontendManifests).flatMap((m) => m.routes)
}

let inFlightPromise: Promise<void> | null = null

export async function refreshModuleRegistry(): Promise<void> {
  if (inFlightPromise) return inFlightPromise
  state.loading = true
  inFlightPromise = (async () => {
    try {
      const token =
        typeof window !== 'undefined'
          ? localStorage.getItem('token') || localStorage.getItem('access_token')
          : null
      const headers: Record<string, string> = {}
      if (token) {
        headers.Authorization = `Bearer ${token}`
      }
      const resp = await axios.get<{
        modules?: BackendModuleInfo[]
        enabled_codes?: string[]
      }>('/api/v1/system/modules', {
        headers,
        timeout: 5000,
      })
      const payload = resp.data
      if (payload && Array.isArray(payload.enabled_codes)) {
        state.enabledCodes = new Set(payload.enabled_codes)
        state.modules = Array.isArray(payload.modules) ? payload.modules : []
        state.loaded = true
      }
    } catch {
      // 后端未升级或短暂不可达时保持 fail-open，不影响现有界面使用
    } finally {
      state.loading = false
      inFlightPromise = null
    }
  })()
  return inFlightPromise
}

/** 路由守卫冷启动专用：确保首次模块清单拉取完成后再做 isModuleEnabled 判定 */
export async function ensureModuleRegistryLoaded(): Promise<void> {
  if (state.loaded) return
  await refreshModuleRegistry()
}

export function initModuleRegistry(): void {
  void refreshModuleRegistry()
}

/** 测试或显式覆盖启用模块集合 */
export function setEnabledModulesForTesting(codes: string[] | null): void {
  state.enabledCodes = codes === null ? null : new Set(codes)
  state.loaded = codes !== null
}

/** 响应式判断某模块是否启用（未拉取完成前默认返回 true 避免 UI 闪烁） */
export function isModuleEnabled(code: string): boolean {
  if (state.enabledCodes === null) return true
  return state.enabledCodes.has(code)
}

export function useModuleEnabled(code: string) {
  return computed(() => isModuleEnabled(code))
}

export const moduleRegistryState = readonly(state)
