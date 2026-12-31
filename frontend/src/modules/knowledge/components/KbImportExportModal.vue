<script setup lang="ts">
/**
 * 多格式高保真导入向导（含诊断明细报告）与多格式导出中心
 * - 导入支持：.md / .docx / .pdf / .html / .txt / .xmind / .opml / .zip（语雀/Confluence/Obsidian 包）
 * - 导出支持：.md / .html / .docx（自动抓取页面 Mermaid SVG 转 2x PNG）/ .xmind / 整空间 .zip
 */
import { ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import {
  DownloadOutlined,
  FileTextOutlined,
  InboxOutlined,
} from '@ant-design/icons-vue'
import { knowledgeApi } from '../api/knowledgeApi'

const props = defineProps<{
  open: boolean
  spaceId: string
  spaceName: string
  docId?: string | null
  docTitle?: string | null
  parentId?: string | null
  canEdit?: boolean
}>()

const emit = defineEmits<{
  (e: 'update:open', v: boolean): void
  (e: 'imported'): void
  (e: 'open-doc', docId: string): void
}>()

const activeTab = ref<'import' | 'export'>(props.canEdit ? 'import' : 'export')
const dragHover = ref(false)
const xmindMode = ref<'doc' | 'mindmap'>('doc')
const importing = ref(false)
const exporting = ref(false)
const report = ref<Awaited<ReturnType<typeof knowledgeApi.importFile>> | null>(null)

watch(
  () => [props.open, props.canEdit],
  () => {
    if (!props.canEdit) activeTab.value = 'export'
  },
  { immediate: true },
)

async function runImportFile(file: File) {
  importing.value = true
  report.value = null
  try {
    report.value = await knowledgeApi.importFile(props.spaceId, file, {
      parentId: props.parentId || null,
      xmindMode: xmindMode.value,
    })
    message.success(`导入完成：生成 ${report.value.created.length} 篇文档，转存 ${report.value.assets_saved} 张图片/附件`)
    emit('imported')
  } catch (err: any) {
    message.error(err?.response?.data?.detail || '导入失败')
  } finally {
    importing.value = false
  }
}

async function handleFileSelect(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  await runImportFile(file)
}

async function handleDropFile(e: DragEvent) {
  dragHover.value = false
  const file = e.dataTransfer?.files?.[0]
  if (!file) return
  await runImportFile(file)
}

async function captureMermaidPngs(): Promise<string[]> {
  const svgs = Array.from(document.querySelectorAll('.kb-mermaid-box svg')) as SVGSVGElement[]
  const pngs: string[] = []
  for (const svg of svgs) {
    try {
      const xml = new XMLSerializer().serializeToString(svg)
      const rect = svg.getBoundingClientRect()
      const w = Math.max(400, Math.round(rect.width * 2))
      const h = Math.max(200, Math.round(rect.height * 2))
      const img = new window.Image()
      const url = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(xml)}`
      await new Promise<void>((resolve, reject) => {
        img.onload = () => resolve()
        img.onerror = () => reject(new Error('svg render fail'))
        img.src = url
      })
      const canvas = document.createElement('canvas')
      canvas.width = w
      canvas.height = h
      const ctx = canvas.getContext('2d')
      if (ctx) {
        ctx.fillStyle = '#ffffff'
        ctx.fillRect(0, 0, w, h)
        ctx.drawImage(img, 0, 0, w, h)
        pngs.push(canvas.toDataURL('image/png'))
      }
    } catch {
      // 跳过单张渲染失败
    }
  }
  return pngs
}

async function handleExportDoc(fmt: 'md' | 'html' | 'docx' | 'xmind') {
  if (!props.docId) return
  exporting.value = true
  try {
    if (fmt === 'docx') {
      const pngs = await captureMermaidPngs()
      await knowledgeApi.exportDocx(props.docId, props.docTitle || 'document', pngs)
    } else {
      await knowledgeApi.downloadExport(props.docId, props.docTitle || 'document', fmt)
    }
    message.success(`已导出 .${fmt}`)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '导出失败')
  } finally {
    exporting.value = false
  }
}

async function handleExportSpaceZip() {
  exporting.value = true
  try {
    await knowledgeApi.exportSpaceZip(props.spaceId, props.spaceName)
    message.success('已导出整空间 .zip')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '导出失败')
  } finally {
    exporting.value = false
  }
}
</script>

<template>
  <a-modal
    :open="open"
    title="多格式导入与导出"
    width="600px"
    :footer="null"
    @cancel="emit('update:open', false)"
  >
    <a-tabs v-model:activeKey="activeTab">
      <a-tab-pane v-if="canEdit" key="import" tab="📥 导入文档 / 知识包">
        <div style="margin-bottom: 12px; font-size: 13px; color: rgba(255, 255, 255, 0.7)">
          原生支持：<strong>.md / .docx / .pdf / .html / .txt / .xmind / .opml / .zip</strong>（兼容语雀、Confluence、Obsidian 目录图片包，自动转存图片并防护 GBK 中文乱码）
        </div>

        <div style="margin-bottom: 12px">
          <span style="font-size: 12.5px; color: rgba(255, 255, 255, 0.55); margin-right: 8px">导入 .xmind / .opml 方式：</span>
          <a-radio-group v-model:value="xmindMode" size="small">
            <a-radio value="doc">转为结构化 Wiki 文档</a-radio>
            <a-radio value="mindmap">保留交互式脑图块 + 大纲</a-radio>
          </a-radio-group>
        </div>

        <a-spin :spinning="importing" tip="正在解析并转存图片…">
          <label
            class="ie-dropzone"
            :class="{ hover: dragHover }"
            @dragover.prevent="dragHover = true"
            @dragleave="dragHover = false"
            @drop.prevent="handleDropFile"
          >
            <InboxOutlined style="font-size: 32px; color: #69b1ff" />
            <div style="font-weight: 600; margin-top: 6px; color: rgba(255, 255, 255, 0.9)">点击或拖拽文件到此处开始导入</div>
            <div style="font-size: 12px; color: rgba(255, 255, 255, 0.48); margin-top: 4px">
              PDF 自动保留原件内嵌并抽取文本层入搜索索引
            </div>
            <input
              type="file"
              hidden
              accept=".md,.markdown,.txt,.html,.htm,.docx,.pdf,.xmind,.opml,.zip"
              @change="handleFileSelect"
            />
          </label>
        </a-spin>

        <!-- 导入诊断明细报告 -->
        <div v-if="report" class="ie-report">
          <div class="ie-rep-summary">
            ✅ 成功生成 <strong>{{ report.created.length }}</strong> 篇文档 · 转存图片/附件 <strong>{{ report.assets_saved }}</strong> 项
            <span v-if="report.skipped.length"> · 跳过 {{ report.skipped.length }} 项</span>
          </div>
          <div v-if="report.created.length" class="ie-rep-list">
            <div
              v-for="c in report.created"
              :key="c.id"
              class="ie-rep-row"
              @click="emit('open-doc', c.id); emit('update:open', false)"
            >
              <FileTextOutlined /> {{ c.title }}
            </div>
          </div>
          <div v-if="report.skipped.length" class="ie-rep-warn">
            已跳过不支持条目：{{ report.skipped.join('、') }}
          </div>
          <div v-if="report.warnings.length" class="ie-rep-warn">
            提示：{{ report.warnings.join('；') }}
          </div>
        </div>
      </a-tab-pane>

      <a-tab-pane key="export" tab="📤 导出文档 / 整空间">
        <a-spin :spinning="exporting">
          <div v-if="docId" class="ie-export-group">
            <div class="ie-eg-title">导出当前文档：《{{ docTitle }}》</div>
            <div class="ie-btn-grid">
              <a-button @click="handleExportDoc('md')"><DownloadOutlined /> Markdown (.md)</a-button>
              <a-button @click="handleExportDoc('docx')"><DownloadOutlined /> Word (.docx 含图表)</a-button>
              <a-button @click="handleExportDoc('html')"><DownloadOutlined /> 离线网页 (.html)</a-button>
              <a-button @click="handleExportDoc('xmind')"><DownloadOutlined /> 思维导图 (.xmind)</a-button>
            </div>
          </div>

          <div class="ie-export-group">
            <div class="ie-eg-title">导出整个空间：{{ spaceName }}</div>
            <a-button type="primary" ghost @click="handleExportSpaceZip">
              <DownloadOutlined /> 打包下载整空间目录树 (.zip)
            </a-button>
          </div>
        </a-spin>
      </a-tab-pane>
    </a-tabs>
  </a-modal>
</template>

<style scoped>
.ie-dropzone {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 28px 16px;
  border: 2px dashed #434343;
  border-radius: 10px;
  background: #1a1a1a;
  cursor: pointer;
  transition: all 0.15s;
}
.ie-dropzone:hover, .ie-dropzone.hover {
  border-color: #1890ff;
  background: rgba(24, 144, 255, 0.12);
}
.ie-report {
  margin-top: 14px;
  padding: 12px;
  background: rgba(82, 196, 26, 0.1);
  border: 1px solid rgba(82, 196, 26, 0.35);
  border-radius: 8px;
}
.ie-rep-summary {
  font-size: 13px;
  color: #95de64;
  margin-bottom: 8px;
}
.ie-rep-list {
  max-height: 150px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.ie-rep-row {
  font-size: 13px;
  color: #69b1ff;
  cursor: pointer;
  padding: 3px 6px;
  border-radius: 4px;
}
.ie-rep-row:hover { background: rgba(24, 144, 255, 0.16); }
.ie-rep-warn {
  margin-top: 6px;
  font-size: 12px;
  color: #ffc53d;
  max-height: 80px;
  overflow-y: auto;
}
.ie-export-group {
  padding: 14px;
  border: 1px solid #303030;
  background: #1a1a1a;
  border-radius: 8px;
  margin-bottom: 12px;
}
.ie-eg-title {
  font-size: 13.5px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.9);
  margin-bottom: 10px;
}
.ie-btn-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}
</style>
