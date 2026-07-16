import type { Directive, DirectiveBinding } from 'vue'
import { useUserStore } from '@/stores/user'

/**
 * 权限指令 v-auth
 * 用法: 
 * <a-button v-auth="'sys:user:edit'">编辑</a-button>
 * <a-button v-auth="['sys:user:edit', 'sys:user:delete']">编辑或删除</a-button>
 */
export const auth: Directive = {
    mounted(el: HTMLElement, binding: DirectiveBinding) {
        const { value } = binding
        const userStore = useUserStore()

        if (value) {
            const requiredPermissions = Array.isArray(value) ? value : [value]

            const hasPermission = requiredPermissions.some(perm =>
                userStore.hasPermission(perm)
            )

            if (!hasPermission) {
                el.parentNode && el.parentNode.removeChild(el)
            }
        } else {
            throw new Error(`need permissions! Like v-auth="'sys:user:edit'"`)
        }
    }
}
