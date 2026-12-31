<script setup lang="ts">
/**
 * 历史版本记录、彩色 Diff 对比标记与安全回滚抽屉
 */
import { computed, ref, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import { HistoryOutlined, RollbackOutlined } from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { knowledgeApi, type KbDiffResult, type KbRevisionItem } from '../api/knowledgeApi'

const props = defineProps<{
  open: boolean
  docId: string
  canEdit?: boolean
  hasDraft?: boolean
  initialCompareDraft?: boolean
}>()

const emit = defineEmits<{
  (e: 'update:open', v: boolean): void
  (e: 'reverted'): void
}>()

const loading = ref(false)
const diffLoading = ref(false)
const revisions = ref<KbRevisionItem[]>([])
const fromVersion = ref<number | undefined>(undefined)
const toTarget = ref<string>('draft') // 'draft' 或版本号字符串
const onlyChanges = ref(false)
const diff = ref<KbDiffResult | null>(null)

const visibleOps = computed(() => {
  if (!diff.value) return []
  return onlyChanges.value ? diff.value.ops.filter((o) => o.op !== 'equal') : diff.value.ops
})

async function loadRevisions() {
  if (!props.docId) return
  loading.value = true
  try {
    revisions.value = await knowledgeApi.listRevisions(props.docId)
    if (revisions.value.length) {
      const latest = revisions.value[0].version_no
      if (props.initialCompareDraft && props.hasDraft) {
        fromVersion.value = latest
        toTarget.value = 'draft'
      } else if (revisions.value.length >= 2) {
        fromVersion.value = revisions.value[1].version_no
        toTarget.value = String(latest)
      } else {
        fromVersion.value = latest
        toTarget.value = props.hasDraft ? 'draft' : String(latest)
      }
      await loadDiff()
    } else {
      diff.value = null
    }
  } finally {
    loading.value = false
  }
}

async function loadDiff() {
  if (!props.docId || fromVersion.value == null) return
  diffLoading.value = true
  try {
    const toNum = toTarget.value === 'draft' ? null : Number(toTarget.value)
    diff.value = await knowledgeApi.diffRevisions(props.docId, fromVersion.value, toNum)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载对比失败')
  } finally {
    diffLoading.value = false
  }
}

function handleRevert(ver: number) {
  Modal.confirm({
    title: `恢复到 v${ver}？`,
    content: `将以 v${ver} 的内容生成一个新的正式版本（不会抹除任何历史记录），并自动作废旧草稿缓存。`,
    okText: '确认恢复',
    cancelText: '取消',
    async onOk() {
      const res = await knowledgeApi.revert(props.docId, ver)
      message.success(`已恢复为新版本 v${res.version_no}`)
      emit('reverted')
      await loadRevisions()
    },
  })
}

watch(
  () => props.open,
  (val) => {
    if (val) void loadRevisions()
  },
)
</script>

<template>
  <a-drawer
    :open="open"
    title="历史版本与修改对比"
    width="760"
    @close="emit('update:open', false)"
  >
    <a-spin :spinning="loading">
      <a-empty v-if="!revisions.length" description="暂无正式发布版本（首次发布后将自动留痕）" />
      <template v-else>
        <!-- 对比选择器 -->
        <div class="diff-controls">
          <a-space wrap>
            <span>对比基准：</span>
            <a-select v-model:value="fromVersion" size="small" style="width: 140px" @change="loadDiff">
              <a-select-option v-for="r in revisions" :key="r.version_no" :value="r.version_no">
                v{{ r.version_no }} · {{ r.editor_name || '成员' }}
              </a-select-option>
            </a-select>
            <span>➔</span>
            <a-select v-model:value="toTarget" size="small" style="width: 150px" @change="loadDiff">
              <a-select-option v-if="hasDraft && canEdit" value="draft">📝 当前未发布草稿</a-select-option>
              <a-select-option v-for="r in revisions" :key="String(r.version_no)" :value="String(r.version_no)">
                v{{ r.version_no }} · {{ r.editor_name || '成员' }}
              </a-select-option>
            </a-select>
            <a-checkbox v-model:checked="onlyChanges">仅看变更行</a-checkbox>
          </a-space>
          <div v-if="diff" class="diff-stats">
            <span class="stat-add">+{{ diff.added }} 行</span>
            <span class="stat-del">-{{ diff.removed }} 行</span>
          </div>
        </div>

        <!-- 彩色 Diff 视图 -->
        <a-spin :spinning="diffLoading">
          <div class="diff-box">
            <div v-if="!visibleOps.length" class="diff-empty">两个版本正文完全一致，无差异。</div>
            <div
              v-for="(line, i) in visibleOps"
              :key="i"
              class="diff-line"
              :class="`op-${line.op}`"
            >
              <span class="diff-sign">{{ line.op === 'add' ? '+' : line.op === 'del' ? '-' : ' ' }}</span>
              <span class="diff-text">{{ line.text || ' ' }}</span>
            </div>
          </div>
        </a-spin>

        <!-- 历史版本列表 -->
        <div class="rev-section-title"><HistoryOutlined /> 全部版本记录（{{ revisions.length }}）</div>
        <div class="rev-list">
          <div v-for="r in revisions" :key="r.id" class="rev-row">
            <div class="rev-info">
              <a-tag color="blue">v{{ r.version_no }}</a-tag>
              <strong>{{ r.title }}</strong>
              <span class="rev-meta">
                {{ r.editor_name || '成员' }} · {{ r.created_at ? dayjs(r.created_at).format('YYYY-MM-DD HH:mm') : '' }} · {{ r.word_count }} 字
              </span>
              <div v-if="r.change_summary" class="rev-summary">说明：{{ r.change_summary }}</div>
            </div>
            <a-button
              v-if="canEdit && r.version_no !== revisions[0]?.version_no"
              size="small"
              @click="handleRevert(r.version_no)"
            >
              <RollbackOutlined /> 恢复为此版
            </a-button>
          </div>
        </div>
      </template>
    </a-spin>
  </a-drawer>
</template>

<style scoped>
.diff-controls {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 12px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  margin-bottom: 12px;
}
.diff-stats {
  display: flex;
  gap: 10px;
  font-size: 12.5px;
  font-weight: 600;
}
.stat-add { color: #16a34a; }
.stat-del { color: #dc2626; }
.diff-box {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  max-height: 360px;
  overflow-y: auto;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12.5px;
  line-height: 1.6;
  margin-bottom: 20px;
}
.diff-empty {
  padding: 24px;
  text-align: center;
  color: #94a3b8;
}
.diff-line {
  display: flex;
  padding: 1px 10px;
  white-space: pre-wrap;
  word-break: break-word;
}
.diff-line.op-add {
  background: #dcfce7;
  color: #166534;
}
.diff-line.op-del {
  background: #fee2e2;
  color: #991b1b;
  text-decoration: line-through;
}
.diff-sign {
  width: 16px;
  flex-shrink: 0;
  user-select: none;
  font-weight: 700;
}
.rev-section-title {
  font-size: 14px;
  font-weight: 600;
  color: #0f172a;
  margin-bottom: 10px;
}
.rev-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.rev-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid #eef0f4;
  border-radius: 8px;
}
.rev-meta {
  font-size: 12px;
  color: #64748b;
  margin-left: 8px;
}
.rev-summary {
  font-size: 12px;
  color: #475569;
  margin-top: 4px;
}
</style>
