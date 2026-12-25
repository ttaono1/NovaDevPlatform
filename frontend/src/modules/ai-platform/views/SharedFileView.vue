<script setup lang="ts">
/**
 * 个人文件外链公开访问页（`/share/:token`）
 * 持分享链接即可免登录在线预览文本/Markdown/代码/图片并一键下载。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { marked } from 'marked'
import {
  DownloadOutlined,
  FileOutlined,
  FileMarkdownOutlined,
  PictureOutlined,
  ClockCircleOutlined,
  UserOutlined,
  EyeOutlined,
  CopyOutlined,
} from '@ant-design/icons-vue'
import { message } from 'ant-design-vue'

const route = useRoute()
const token = computed(() => String(route.params.token || ''))

const loading = ref(true)
const errorMsg = ref('')
const data = ref<any>(null)
const renderMarkdown = ref(true)

const isMarkdown = computed(() => {
  const n = String(data.value?.file_name || '').toLowerCase()
  return n.endsWith('.md') || n.endsWith('.markdown')
})

const renderedMdHtml = computed(() => {
  if (!data.value?.content) return ''
  try {
    return marked.parse(String(data.value.content), { breaks: true, async: false }) as string
  } catch {
    return String(data.value.content)
  }
})

function formatSize(bytes: number): string {
  if (!bytes) return '0 B'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`
}

function formatDate(iso?: string | null): string {
  if (!iso) return '永不过期'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString()
}

async function copyContent() {
  if (!data.value?.content) return
  try {
    await navigator.clipboard.writeText(String(data.value.content))
    message.success('已复制文本内容')
  } catch {
    message.error('复制失败')
  }
}

onMounted(async () => {
  loading.value = true
  errorMsg.value = ''
  try {
    const resp = await fetch(`/api/v1/ai-platform/host/public/shares/${encodeURIComponent(token.value)}`)
    const body = await resp.json()
    if (!resp.ok) {
      errorMsg.value = body?.detail || '分享链接无效或已过期'
      return
    }
    data.value = body
  } catch (e: any) {
    errorMsg.value = e?.message || '加载分享文件失败'
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <div class="share-page">
    <div class="share-shell">
      <div class="share-brand">
        <span class="brand-dot" />
        <span>NovaDev 文件分享</span>
      </div>

      <div v-if="loading" class="share-state">
        <a-spin size="large" tip="正在加载分享文件..." />
      </div>

      <div v-else-if="errorMsg" class="share-state">
        <a-result status="warning" :title="errorMsg" sub-title="请联系文件分享人确认链接是否仍然有效" />
      </div>

      <template v-else-if="data">
        <div class="share-header-card">
          <div class="share-file-left">
            <div class="file-icon-box">
              <PictureOutlined v-if="data.preview_kind === 'image'" />
              <FileMarkdownOutlined v-else-if="isMarkdown" />
              <FileOutlined v-else />
            </div>
            <div class="file-meta">
              <div class="file-name">{{ data.file_name }}</div>
              <div class="file-sub">
                <span><UserOutlined /> {{ data.owner_name }}</span>
                <span>·</span>
                <span>{{ formatSize(data.file_size) }}</span>
                <span>·</span>
                <span><EyeOutlined /> {{ data.access_count }} 次访问</span>
                <span>·</span>
                <span><ClockCircleOutlined /> 有效期至：{{ formatDate(data.expires_at) }}</span>
              </div>
              <div v-if="data.description" class="file-desc">{{ data.description }}</div>
            </div>
          </div>

          <div class="share-actions">
            <a-button v-if="data.content" @click="copyContent"><CopyOutlined /> 复制内容</a-button>
            <a-button type="primary" :href="data.download_url" target="_blank">
              <DownloadOutlined /> 下载文件
            </a-button>
          </div>
        </div>

        <div class="share-preview-card">
          <div v-if="data.preview_kind === 'image'" class="image-preview">
            <img :src="data.inline_url" :alt="data.file_name" />
          </div>

          <template v-else-if="data.content !== null && data.content !== undefined">
            <div v-if="isMarkdown" class="preview-toolbar">
              <a-segmented
                v-model:value="renderMarkdown"
                size="small"
                :options="[
                  { label: '渲染预览', value: true },
                  { label: '源码', value: false },
                ]"
              />
            </div>
            <div v-if="isMarkdown && renderMarkdown" class="md-preview" v-html="renderedMdHtml" />
            <pre v-else class="code-preview">{{ data.content }}</pre>
          </template>

          <div v-else class="binary-preview">
            <a-empty description="该文件类型暂不支持在线预览，请点击右上角直接下载" />
          </div>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.share-page {
  min-height: 100vh;
  background: #0d1117;
  color: rgba(255, 255, 255, 0.88);
  padding: 28px 20px;
}
.share-shell {
  max-width: 1040px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.share-brand {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.72);
}
.brand-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #52c41a;
}
.share-state {
  background: #161b22;
  border: 1px solid #30363d;
  border-radius: 12px;
  padding: 64px 24px;
  display: flex;
  justify-content: center;
}
.share-header-card {
  background: #161b22;
  border: 1px solid #30363d;
  border-radius: 12px;
  padding: 18px 20px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
}
.share-file-left {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
  flex: 1;
}
.file-icon-box {
  width: 44px;
  height: 44px;
  border-radius: 10px;
  background: rgba(56, 139, 253, 0.14);
  border: 1px solid rgba(56, 139, 253, 0.35);
  color: #58a6ff;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 20px;
  flex-shrink: 0;
}
.file-meta {
  min-width: 0;
  flex: 1;
}
.file-name {
  font-size: 16px;
  font-weight: 600;
  color: #fff;
  word-break: break-all;
}
.file-sub {
  margin-top: 4px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.52);
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.file-desc {
  margin-top: 6px;
  font-size: 12.5px;
  color: rgba(255, 255, 255, 0.72);
}
.share-actions {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}
.share-preview-card {
  background: #161b22;
  border: 1px solid #30363d;
  border-radius: 12px;
  overflow: hidden;
  min-height: 360px;
}
.preview-toolbar {
  padding: 10px 16px;
  border-bottom: 1px solid #262c36;
  display: flex;
  justify-content: flex-end;
}
.code-preview {
  margin: 0;
  padding: 18px 20px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 13px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
  color: #e6edf3;
  max-height: 72vh;
  overflow: auto;
}
.md-preview {
  padding: 20px 24px;
  font-size: 14px;
  line-height: 1.75;
  color: #e6edf3;
  max-height: 72vh;
  overflow: auto;
}
.md-preview :deep(pre) {
  background: #0d1117;
  padding: 12px 14px;
  border-radius: 8px;
  border: 1px solid #30363d;
  overflow-x: auto;
}
.md-preview :deep(code) {
  background: #21262d;
  padding: 1px 5px;
  border-radius: 4px;
}
.image-preview {
  padding: 24px;
  display: flex;
  justify-content: center;
  align-items: center;
  background: #0d1117;
}
.image-preview img {
  max-width: 100%;
  max-height: 72vh;
  border-radius: 8px;
}
.binary-preview {
  padding: 64px 20px;
}
</style>
