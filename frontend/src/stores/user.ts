import { defineStore } from 'pinia'
import { authApi } from '@/api'
import { refreshModuleRegistry } from '@/core/moduleRegistry'
import type { User } from '@/types'

interface UserState {
    userInfo: User | null
    token: string | null
    permissions: string[]
    role: 'admin' | 'dev' | 'test' | null
}

export const useUserStore = defineStore('user', {
    state: (): UserState => ({
        userInfo: null,
        token: localStorage.getItem('token'),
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
        setToken(token: string) {
            this.token = token
            localStorage.setItem('token', token)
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
            this.userInfo = null
            this.token = null
            this.permissions = []
            this.role = null
            localStorage.removeItem('token')
            void refreshModuleRegistry()
            import('./space').then(({ useSpaceStore }) => {
                useSpaceStore().reset()
            }).catch(() => {})
        },
    },
})
