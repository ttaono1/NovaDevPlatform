<!--
AI 报告在线编辑弹窗。

左右两栏:左边 Monaco 编辑报告 HTML 原稿,右边 iframe 实时预览。预览用 400ms 防抖,
避免每次按键都重建 iframe(重渲染整个 AI 生成的页面,输入会明显卡顿)。

只在用户点"保存"时落库;关闭弹窗不自动保存,未保存改动直接丢弃。
-->
<script setup lang="ts">
import { ref, watch, onBeforeUnmount } from 'vue'
import { message, Modal } from 'ant-design-vue'
import { aiReportApi } from '@/modules/api-testing/api/apiTestApi'
import MonacoEditor from '@/components/common/MonacoEditor.vue'

const props = defineProps<{
  open: boolean
  executionId: string
}>()

const emit = defineEmits<{
  (e: 'update:open', v: boolean): void
  (e: 'saved'): void
}>()

const html = ref('')
const previewHtml = ref('')
const isShared = ref(false)
const canRestore = ref(false)
const loading = ref(false)
const saving = ref(false)
const restoring = ref(false)

let previewTimer: ReturnType<typeof setTimeout> | null = null

// 预览防抖:输入过程中先攒着,停顿 400ms 后再统一更新 iframe 的 srcdoc
function schedulePreview() {
  if (previewTimer) clearTimeout(previewTimer)
  previewTimer = setTimeout(() => {
    previewHtml.value = html.value
    previewTimer = null
  }, 400)
}

watch(html, () => {
  schedulePreview()
})

onBeforeUnmount(() => {
  if (previewTimer) { clearTimeout(previewTimer); previewTimer = null }
})

async function loadContent() {
  if (!props.executionId) return
  loading.value = true
  try {
    const data: any = await aiReportApi.getContent(props.executionId)
    html.value = data?.html || ''
    isShared.value = !!data?.is_shared
    canRestore.value = !!data?.can_restore
    // 首次拉取直接渲染,不用等防抖
    if (previewTimer) { clearTimeout(previewTimer); previewTimer = null }
    previewHtml.value = html.value
  } catch (e: any) {
    message.error('加载 AI 报告内容失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    loading.value = false
  }
}

watch(() => props.open, (v) => {
  if (v) {
    html.value = ''
    previewHtml.value = ''
    isShared.value = false
    canRestore.value = false
    loadContent()
  }
})

function handleClose() {
  emit('update:open', false)
}

async function handleSave() {
  saving.value = true
  try {
    const data: any = await aiReportApi.saveContent(props.executionId, { html: html.value })
    isShared.value = !!data?.is_shared
    canRestore.value = !!data?.can_restore
    message.success('已保存')
    emit('saved')
  } catch (e: any) {
    message.error('保存失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    saving.value = false
  }
}

function handleRestore() {
  Modal.confirm({
    title: '确认还原 AI 原稿?',
    content: '还原后会覆盖当前编辑内容(包括尚未保存的修改),是否继续?',
    okText: '还原',
    cancelText: '取消',
    onOk: async () => {
      restoring.value = true
      try {
        await aiReportApi.restore(props.executionId)
        // 还原成功后重新拉取,同步 html/is_shared/can_restore
        await loadContent()
        message.success('已还原 AI 原稿')
      } catch (e: any) {
        message.error('还原失败: ' + (e.response?.data?.detail || e.message))
      } finally {
        restoring.value = false
      }
    },
  })
}
</script>

<template>
  <a-modal
    :open="open"
    title="编辑 AI 报告"
    width="1400px"
    :destroy-on-close="true"
    @cancel="handleClose"
  >
    <a-spin :spinning="loading">
      <a-alert
        v-if="isShared"
        type="warning"
        show-icon
        message="该报告已生成分享链接"
        description="保存后所有持有该链接的人都会看到最新内容,请确认编辑内容适合对外展示。"
        style="margin-bottom: 12px"
      />
      <div class="ai-report-editor-body">
        <div class="editor-col">
          <MonacoEditor v-model="html" language="html" :height="600" />
        </div>
        <div class="preview-col">
          <!-- sandbox="allow-scripts" 让 AI 生成的报告脚本能执行,同时不授予同源权限:
               脚本无法访问宿主页的 DOM/Cookie/localStorage,避免污染或影响当前后台页面。
               不额外加 allow-same-origin,正是为了维持这个隔离。 -->
          <iframe class="preview-frame" :srcdoc="previewHtml" sandbox="allow-scripts"></iframe>
        </div>
      </div>
    </a-spin>

    <template #footer>
      <div class="editor-footer">
        <div>
          <a-button v-if="canRestore" :loading="restoring" @click="handleRestore">还原 AI 原稿</a-button>
        </div>
        <a-space>
          <a-button @click="handleClose">取消</a-button>
          <a-button type="primary" :loading="saving" @click="handleSave">保存</a-button>
        </a-space>
      </div>
    </template>
  </a-modal>
</template>

<style scoped>
.ai-report-editor-body {
  display: flex;
  gap: 12px;
  align-items: stretch;
}

.editor-col,
.preview-col {
  flex: 1 1 50%;
  min-width: 0;
}

.preview-frame {
  width: 100%;
  height: 600px;
  border: 1px solid #303030;
  border-radius: 4px;
  background: #fff;
}

.editor-footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
</style>
