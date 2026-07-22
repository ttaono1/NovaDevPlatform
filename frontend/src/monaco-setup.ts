/**
 * Monaco Editor 在 Vite 下必须显式配置 Web Worker 加载方式，不然浏览器控制台会一直报
 * "Could not create web worker(s)" / "You must define MonacoEnvironment.getWorker"，
 * 编辑器退化成主线程模式（能用但可能卡顿，JSON 校验等语言服务偶尔直接抛异常）。
 * 用 Vite 内置的 `?worker` 后缀让每个 worker 入口打包成独立 chunk，运行时按需实例化。
 *
 * 全项目 MonacoEditor 组件只用到 json/python 两种 language（见 MonacoEditor.vue 用法），
 * python 走纯文本高亮不需要独立 worker，所以这里只接 json worker，其余语言统一落到
 * editor.worker 兜底（这也是 Monaco 官方 Vite 示例的标准写法）。
 */
import EditorWorker from 'monaco-editor/esm/vs/editor/editor.worker?worker'
import JsonWorker from 'monaco-editor/esm/vs/language/json/json.worker?worker'

// self.MonacoEnvironment 不在标准 Window 类型声明里，Monaco 运行时读取的是这个全局变量本身，
// 不需要引入额外的类型声明包，就地 cast 掉类型检查即可。
;(self as any).MonacoEnvironment = {
    getWorker(_workerId: string, label: string) {
        if (label === 'json') return new JsonWorker()
        return new EditorWorker()
    },
}
