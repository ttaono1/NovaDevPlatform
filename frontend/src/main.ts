import { createApp } from 'vue'
import { createPinia } from 'pinia'
import Antd from 'ant-design-vue'
import App from './App.vue'
import router from './router'
import { auth } from './directives/auth'

// 必须在任何 Monaco Editor 实例创建之前设置好 self.MonacoEnvironment，见 monaco-setup.ts
import './monaco-setup'

// Ant Design Vue 样式
import 'ant-design-vue/dist/reset.css'

// 全局样式
import './styles/global.less'

// 宿主业务域向纯 AI 中台注册默认适配器（IoC 依赖反转）
import { registerNovadevAi } from './bootstrap/registerNovadevAi'
import { initModuleRegistry } from './core/moduleRegistry'
import './modules/iam/manifest'
import './modules/config-center/manifest'
import './modules/projects/manifest'
import './modules/work-items/manifest'
import './modules/test-management/manifest'
import './modules/api-testing/manifest'
import './modules/specialized-testing/manifest'
import './modules/ui-testing/manifest'
import './modules/ai-platform/manifest'
import './modules/knowledge/manifest'

registerNovadevAi()
initModuleRegistry()

const app = createApp(App)

// 状态管理
app.use(createPinia())

// 路由
app.use(router)

// UI 组件库
app.use(Antd)

// 指令
app.directive('auth', auth)

app.mount('#app')
