import { defineStore } from 'pinia'
import { useUserStore } from './user'

export type SpaceType = 'baseline' | 'dev' | 'test'

const LEGACY_STORAGE_KEY = 'api_test_space'
const LEGACY_USER_KEY = 'api_test_space_user'

function getUserStorageKey(username: string): string {
  return `api_test_space_${username}`
}

export function roleDefaultSpace(role: string | null | undefined): SpaceType {
  if (role === 'dev') return 'dev'
  if (role === 'test') return 'test'
  return 'baseline'
}

export const useSpaceStore = defineStore('space', {
  state: () => ({
    // 当前各用户显式选择过的空间内存映射: { [username]: SpaceType }
    userChosenSpaces: {} as Record<string, SpaceType>,
  }),
  getters: {
    // 有效空间:优先当前用户显式选择(内存或当前用户的 localStorage)，否则按当前登录人角色给出默认 (dev->dev, test->test, 其余->baseline)
    currentSpace(state): SpaceType {
      const userStore = useUserStore()
      const uname = userStore.userInfo?.username || ''
      if (uname) {
        // 1. 先看当前用户内存中是否有显式设置
        if (state.userChosenSpaces[uname]) {
          return state.userChosenSpaces[uname]
        }
        // 2. 再看当前用户 localStorage 是否有持久化选择
        const saved = localStorage.getItem(getUserStorageKey(uname))
        if (saved === 'baseline' || saved === 'dev' || saved === 'test') {
          return saved as SpaceType
        }
      }
      // 3. 兜底按角色默认 (开发人员->开发空间, 测试人员->测试空间, 超管/其余->基线空间)
      return roleDefaultSpace(userStore.role)
    },
  },
  actions: {
    setSpace(space: SpaceType) {
      const userStore = useUserStore()
      const uname = userStore.userInfo?.username || ''
      if (uname) {
        this.userChosenSpaces[uname] = space
        localStorage.setItem(getUserStorageKey(uname), space)
      }
      // 清除旧版本可能残留的全局 key，彻底避免跨账号污染
      localStorage.removeItem(LEGACY_STORAGE_KEY)
      localStorage.removeItem(LEGACY_USER_KEY)
    },
    // 进入接口测试模块时初始化
    initForCurrentRoute() {
      // 清除旧版本的全局脏 key
      localStorage.removeItem(LEGACY_STORAGE_KEY)
      localStorage.removeItem(LEGACY_USER_KEY)

      const userStore = useUserStore()
      const uname = userStore.userInfo?.username || ''
      if (!uname) return

      const saved = localStorage.getItem(getUserStorageKey(uname))
      if (saved === 'baseline' || saved === 'dev' || saved === 'test') {
        this.userChosenSpaces[uname] = saved as SpaceType
      } else {
        const def = roleDefaultSpace(userStore.role)
        this.userChosenSpaces[uname] = def
        localStorage.setItem(getUserStorageKey(uname), def)
      }
    },
    reset() {
      this.userChosenSpaces = {}
      localStorage.removeItem(LEGACY_STORAGE_KEY)
      localStorage.removeItem(LEGACY_USER_KEY)
    },
  },
})
