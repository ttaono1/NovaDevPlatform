import { defineConfig, loadEnv } from 'vite';
import vue from '@vitejs/plugin-vue';
import { resolve } from 'path';
// https://vitejs.dev/config/
export default defineConfig(function (_a) {
    var mode = _a.mode;
    // 加载当前运行路径下的环境变量 (例如 .env, .env.development, .env.production)
    var env = loadEnv(mode, process.cwd(), 'VITE_');
    // 获取环境变量，并提供默认备用值
    var VITE_API_TARGET = env.VITE_API_TARGET || 'http://127.0.0.1:8000';
    var VITE_PORT = parseInt(env.VITE_PORT || '3000', 10);
    var VITE_BASE_PATH = env.VITE_BASE_PATH || '/';
    console.log("[Vite Build Mode]: ".concat(mode));
    console.log("[Vite Base Path]: ".concat(VITE_BASE_PATH));
    console.log("[Vite Port]: ".concat(VITE_PORT));
    console.log("[Vite API Proxy Target]: ".concat(VITE_API_TARGET));
    return {
        // ============== 部署基础路径 ==============
        base: VITE_BASE_PATH,
        plugins: [vue()],
        // ============== 路径别名 ==============
        resolve: {
            alias: {
                '@': resolve(__dirname, 'src'),
            },
        },
        // ============== 开发服务器 ==============
        server: {
            port: VITE_PORT,
            host: true,
            // 代理配置：将 /api/v1 请求转发到后端
            proxy: {
                '/api/v1': {
                    target: VITE_API_TARGET,
                    changeOrigin: true,
                    ws: true,
                },
                '/static/': {
                    target: VITE_API_TARGET,
                    changeOrigin: true,
                },
                '/media': {
                    target: VITE_API_TARGET,
                    changeOrigin: true,
                    rewrite: function (path) { return path; },
                },
                '/ws': {
                    target: VITE_API_TARGET.replace(/^http/, 'ws'),
                    ws: true,
                    changeOrigin: true,
                },
            },
        },
        // ============== 构建配置 ==============
        build: {
            outDir: 'dist',
            assetsDir: 'assets',
            sourcemap: false,
            rollupOptions: {
                output: {
                    manualChunks: {
                        'vendor': ['vue', 'vue-router', 'pinia'],
                        'antd': ['ant-design-vue', '@ant-design/icons-vue'],
                        'monaco': ['monaco-editor'],
                        'kb-editor': ['@tiptap/vue-3', '@tiptap/starter-kit', '@tiptap/extension-collaboration', 'yjs', 'y-indexeddb'],
                        'kb-mermaid': ['mermaid'],
                        'kb-katex': ['katex'],
                    },
                },
            },
        },
        // ============== CSS 预处理器 ==============
        css: {
            preprocessorOptions: {
                less: {
                    javascriptEnabled: true,
                    modifyVars: {
                        // Ant Design 主题变量
                        'primary-color': '#1890ff',
                        'border-radius-base': '4px',
                    },
                },
            },
        },
    };
});
