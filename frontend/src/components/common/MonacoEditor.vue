<!--
Monaco Editor 封装组件

使用方式：
<MonacoEditor 
  v-model="code" 
  language="json"
  :height="300"
/>
-->

<script setup lang="ts">
import { ref, watch, onMounted, onBeforeUnmount, shallowRef } from 'vue'
import * as monaco from 'monaco-editor'

// ============== Props ==============
const props = withDefaults(defineProps<{
  modelValue: string
  language?: string
  theme?: string
  height?: number | string
  readonly?: boolean
  minimap?: boolean
  lineNumbers?: boolean
  wordWrap?: boolean
  fontSize?: number
}>(), {
  language: 'json',
  theme: 'vs-dark',
  height: 300,
  readonly: false,
  minimap: false,
  lineNumbers: true,
  wordWrap: true,
  fontSize: 14,
})

// ============== Emits ==============
const emit = defineEmits<{
  'update:modelValue': [value: string]
  'change': [value: string]
  'blur': []
  'focus': []
}>()

// ============== Refs ==============
const containerRef = ref<HTMLDivElement>()
const editor = shallowRef<monaco.editor.IStandaloneCodeEditor>()

// ============== Lifecycle ==============
onMounted(() => {
  if (!containerRef.value) return
  
  // 创建编辑器
  editor.value = monaco.editor.create(containerRef.value, {
    value: props.modelValue,
    language: props.language,
    theme: props.theme,
    readOnly: props.readonly,
    minimap: { enabled: props.minimap },
    lineNumbers: props.lineNumbers ? 'on' : 'off',
    wordWrap: props.wordWrap ? 'on' : 'off',
    fontSize: props.fontSize,
    automaticLayout: true,
    scrollBeyondLastLine: false,
    tabSize: 2,
    folding: true,
    formatOnPaste: true,
    formatOnType: true,
  })
  
  // 监听内容变化
  editor.value.onDidChangeModelContent(() => {
    const value = editor.value?.getValue() || ''
    emit('update:modelValue', value)
    emit('change', value)
  })
  
  // 监听焦点
  editor.value.onDidFocusEditorText(() => {
    emit('focus')
  })
  
  editor.value.onDidBlurEditorText(() => {
    emit('blur')
  })
})

onBeforeUnmount(() => {
  editor.value?.dispose()
})

// ============== Watch ==============
watch(() => props.modelValue, (newValue) => {
  if (editor.value && newValue !== editor.value.getValue()) {
    editor.value.setValue(newValue)
  }
})

watch(() => props.language, (newLanguage) => {
  if (editor.value) {
    const model = editor.value.getModel()
    if (model) {
      monaco.editor.setModelLanguage(model, newLanguage)
    }
  }
})

watch(() => props.readonly, (newValue) => {
  editor.value?.updateOptions({ readOnly: newValue })
})

// ============== Methods ==============
function format() {
  editor.value?.getAction('editor.action.formatDocument')?.run()
}

function getValue(): string {
  return editor.value?.getValue() || ''
}

function setValue(value: string) {
  editor.value?.setValue(value)
}

function focus() {
  editor.value?.focus()
}

// 暴露方法
defineExpose({
  format,
  getValue,
  setValue,
  focus,
  getEditor: () => editor.value,
})
</script>

<template>
  <div 
    ref="containerRef" 
    class="monaco-editor-container"
    :style="{ height: typeof height === 'number' ? `${height}px` : height }"
  />
</template>

<style scoped>
.monaco-editor-container {
  width: 100%;
  border: 1px solid #303030;
  border-radius: 4px;
  overflow: hidden;
}
</style>
