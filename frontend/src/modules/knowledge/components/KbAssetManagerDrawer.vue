<script setup lang="ts">
/**
 * 统一附件与图片管理列表抽屉（预览灯箱、一键替换保持排版、孤儿附件清理）
 */
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  ClearOutlined,
  CopyOutlined,
  DownloadOutlined,
  FileOutlined,
  LinkOutlined,
  SwapOutlined,
  UploadOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { knowledgeApi, type KbAssetItem } from '../api/knowledgeApi'

const props = defineProps<{
  open: boolean
  spaceId: string
  documentId?: string | null
  canEdit?: boolean
  canAdmin?: boolean
}>()

const emit = defineEmits<{
  (e: 'update:open', v: boolean): void
  (e: 'insert-url', asset: KbAssetItem): void
}>()

const router = useRouter()
const loading = ref(false)
const assets = ref<KbAssetItem[]>([])
const scopeMode = ref<'doc' | 'space' | 'orphan'>('space')
const lightboxUrl = ref<string | null>(null)
const replaceTarget = ref<KbAssetItem | null>(null)
const replaceInputRef = ref<HTMLInputElement | null>(null)

const totalBytes = computed(() => assets.value.reduce((acc, a) => acc + (a.file_size || 0), 0))

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`
}

function isImage(a: KbAssetItem): boolean {
  return (a.mime_type || '').startsWith('image/')
}

async function loadAssets() {
  if (!props.spaceId) return
  loading.value = true
  try {
    const params: { document_id?: string; orphan_only?: boolean } = {}
    if (scopeMode.value === 'doc' && props.documentId) params.document_id = props.documentId
    if (scopeMode.value === 'orphan') params.orphan_only = true
    assets.value = await knowledgeApi.listAssets(props.spaceId, params)
  } finally {
    loading.value = false
  }
}

async function handleUploadChange(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  try {
    const uploaded = await knowledgeApi.uploadAsset(props.spaceId, file, props.documentId || null)
    message.success(`已上传 ${uploaded.file_name}`)
    await loadAssets()
  } catch (err: any) {
    message.error(err?.response?.data?.detail || '上传失败')
  } finally {
    input.value = ''
  }
}

function triggerReplace(a: KbAssetItem) {
  replaceTarget.value = a
  replaceInputRef.value?.click()
}

async function handleReplaceChange(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file || !replaceTarget.value) return
  try {
    await knowledgeApi.replaceAsset(replaceTarget.value.id, file)
    message.success('已一键替换图片/附件（文档内排版尺寸保持不变）')
    await loadAssets()
  } catch (err: any) {
    message.error(err?.response?.data?.detail || '替换失败')
  } finally {
    input.value = ''
    replaceTarget.value = null
  }
}

function handleCleanOrphans() {
  Modal.confirm({
    title: '清理全部未引用孤儿附件？',
    content: '仅清理当前空间中引用计数为 0 的冗余附件，不影响任何现有文档。',
    okText: '确认清理',
    okType: 'danger',
    cancelText: '取消',
    async onOk() {
      try {
        const res = await knowledgeApi.cleanOrphanAssets(props.spaceId)
        message.success(`已清理 ${res.cleaned} 个孤儿附件，释放 ${formatSize(res.freed_bytes)}`)
        await loadAssets()
      } catch (e: any) {
        message.error(e?.response?.data?.detail || '清理孤儿附件失败')
      }
    },
  })
}

async function copyUrl(a: KbAssetItem) {
  await navigator.clipboard.writeText(a.url)
  message.success('已复制受控签名 URL')
}

watch(
  () => [props.open, scopeMode.value],
  ([o]) => {
    if (o) void loadAssets()
  },
)
</script>

<template>
  <a-drawer
    :open="open"
    title="统一附件与图片管理"
    width="600"
    @close="emit('update:open', false)"
  >
    <div class="am-top">
      <a-radio-group v-model:value="scopeMode" size="small" button-style="solid">
        <a-radio-button v-if="documentId" value="doc">本文档</a-radio-button>
        <a-radio-button value="space">全空间</a-radio-button>
        <a-radio-button value="orphan">未引用孤儿</a-radio-button>
      </a-radio-group>

      <a-space size="small">
        <label v-if="canEdit" class="am-upload-btn">
          <UploadOutlined /> 上传
          <input type="file" hidden @change="handleUploadChange" />
        </label>
        <a-button v-if="canAdmin" size="small" danger @click="handleCleanOrphans">
          <ClearOutlined /> 清理孤儿
        </a-button>
      </a-space>
    </div>

    <div class="am-summary">
      共 {{ assets.length }} 项 · 总占用 {{ formatSize(totalBytes) }}
    </div>

    <input ref="replaceInputRef" type="file" hidden @change="handleReplaceChange" />

    <a-spin :spinning="loading">
      <a-empty v-if="!assets.length" description="暂无附件记录" />
      <div v-else class="am-list">
        <div v-for="a in assets" :key="a.id" class="am-row">
          <div class="am-thumb" @click="isImage(a) && (lightboxUrl = a.url)">
            <img v-if="isImage(a)" :src="a.url" :alt="a.file_name" loading="lazy" />
            <FileOutlined v-else style="font-size: 22px; color: #64748b" />
          </div>
          <div class="am-meta">
            <div class="am-name" :title="a.file_name">{{ a.file_name }}</div>
            <div class="am-sub">
              <span>{{ formatSize(a.file_size) }}</span>
              <span v-if="a.width && a.height">{{ a.width }}×{{ a.height }}</span>
              <a-tag :color="a.is_orphan ? 'orange' : 'green'">
                {{ a.is_orphan ? '孤儿未引用' : `被引用 ${a.ref_count} 次` }}
              </a-tag>
              <span>{{ a.created_at ? dayjs(a.created_at).format('MM-DD HH:mm') : '' }}</span>
            </div>
          </div>
          <div class="am-ops">
            <a-tooltip v-if="a.document_id" title="定位所在文档">
              <a-button
                type="text"
                size="small"
                @click="emit('update:open', false); router.push(`/knowledge/docs/${a.document_id}`)"
              >
                <LinkOutlined />
              </a-button>
            </a-tooltip>
            <a-tooltip title="复制链接">
              <a-button type="text" size="small" @click="copyUrl(a)"><CopyOutlined /></a-button>
            </a-tooltip>
            <a-tooltip v-if="canEdit" title="一键替换（保留排版）">
              <a-button type="text" size="small" @click="triggerReplace(a)"><SwapOutlined /></a-button>
            </a-tooltip>
            <a-tooltip title="下载原件">
              <a :href="a.url" target="_blank" rel="noopener"><a-button type="text" size="small"><DownloadOutlined /></a-button></a>
            </a-tooltip>
          </div>
        </div>
      </div>
    </a-spin>

    <!-- 图片灯箱放大 -->
    <a-modal v-model:open="lightboxUrl" :footer="null" width="80%" centered>
      <div style="text-align: center">
        <img v-if="lightboxUrl" :src="lightboxUrl" style="max-width: 100%; max-height: 78vh; border-radius: 6px" />
      </div>
    </a-modal>
  </a-drawer>
</template>

<style scoped>
.am-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}
.am-summary {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.52);
  margin-bottom: 12px;
}
.am-upload-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 10px;
  font-size: 12.5px;
  border-radius: 6px;
  background: #1890ff;
  color: #fff;
  cursor: pointer;
}
.am-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.am-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  background: #1a1a1a;
  border: 1px solid #303030;
  border-radius: 8px;
}
.am-thumb {
  width: 48px;
  height: 48px;
  border-radius: 6px;
  background: #262626;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  flex-shrink: 0;
  cursor: pointer;
}
.am-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.am-meta {
  flex: 1;
  min-width: 0;
}
.am-name {
  font-size: 13.5px;
  font-weight: 500;
  color: rgba(255, 255, 255, 0.9);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.am-sub {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
  margin-top: 3px;
}
.am-ops {
  display: flex;
  align-items: center;
  flex-shrink: 0;
}
</style>
