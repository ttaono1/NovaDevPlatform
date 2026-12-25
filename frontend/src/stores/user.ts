import { defineStore } from 'pinia'
import { authApi } from '@/api'
import { refreshModuleRegistry } from '@/core/moduleRegistry'
import type { User } from '@/types'

interface UserState {
    userInfo: User | null
    token: string | null
    refreshToken: string | null
    permissions: string[]
    role: 'admin' | 'dev' | 'test' | null
}

export const useUserStore = defineStore('user', {
    state: (): UserState => ({
        userInfo: null,
        token: localStorage.getItem('token'),
        refreshToken: localStorage.getItem('refresh_token'),
        permissions: [],
        role: null,
    }),

    getters: {
        isLoggedIn: (state) => !!state.token,
        hasPermission: (state) => {
            return (code: string) => state.permissions.includes(code) || state.userInfo?.is_superuser
        },
    },

    actions: {
        setToken(token: string, refreshToken?: string | null) {
            this.token = token
            localStorage.setItem('token', token)
            if (refreshToken) {
                this.refreshToken = refreshToken
                localStorage.setItem('refresh_token', refreshToken)
            }
        },

        async fetchUserInfo() {
            try {
                console.log('DEBUG STORE: fetchUserInfo started')
                const res = await authApi.me()
                console.log('DEBUG STORE: fetchUserInfo success:', res)
                this.userInfo = res
                this.permissions = res.all_permissions || []
                this.role = res.role ?? null
                void refreshModuleRegistry()
                return res
            } catch (error) {
                console.error('DEBUG STORE: fetchUserInfo error:', error)
                this.logout()
                throw error
            }
        },

        logout() {
            const oldToken = this.token || localStorage.getItem('token')
            const oldRefresh = this.refreshToken || localStorage.getItem('refresh_token')
            if (oldToken || oldRefresh) {
                // 尽力通知后端在 Redis 吊销当前 Access + Refresh Token
                void authApi.logout(oldRefresh).catch(() => {})
            }
            this.userInfo = null
            this.token = null
            this.refreshToken = null
            this.permissions = []
            this.role = null
            localStorage.removeItem('token')
            localStorage.removeItem('refresh_token')
            void refreshModuleRegistry()
            import('./space').then(({ useSpaceStore }) => {
                useSpaceStore().reset()
            }).catch(() => {})
        },
    },
})
