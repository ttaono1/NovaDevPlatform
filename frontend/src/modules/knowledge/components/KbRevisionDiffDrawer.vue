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
const viewMode = ref<'unified' | 'split'>('unified')
const authorFilter = ref<string | undefined>(undefined)
const diffBoxRef = ref<HTMLElement | null>(null)
const changeCursor = ref(-1)
const diff = ref<KbDiffResult | null>(null)

const authorOptions = computed(() => {
  const seen = new Set<string>()
  const out: Array<{ value: string; label: string }> = []
  for (const r of revisions.value) {
    const name = r.editor_name || '成员'
    if (!seen.has(name)) {
      seen.add(name)
      out.push({ value: name, label: name })
    }
  }
  return out
})

const filteredRevisions = computed(() => {
  if (!authorFilter.value) return revisions.value
  return revisions.value.filter((r) => (r.editor_name || '成员') === authorFilter.value)
})

const visibleOps = computed(() => {
  if (!diff.value) return []
  return onlyChanges.value ? diff.value.ops.filter((o) => o.op !== 'equal') : diff.value.ops
})

const splitRows = computed(() => {
  const ops = visibleOps.value
  const rows: Array<{ left?: { op: string; text: string }; right?: { op: string; text: string } }> = []
  let i = 0
  while (i < ops.length) {
    const cur = ops[i]
    if (cur.op === 'equal') {
      rows.push({ left: cur, right: cur })
      i += 1
    } else if (cur.op === 'del') {
      const dels: typeof ops = []
      const adds: typeof ops = []
      while (i < ops.length && ops[i].op === 'del') dels.push(ops[i++])
      while (i < ops.length && ops[i].op === 'add') adds.push(ops[i++])
      const maxLen = Math.max(dels.length, adds.length)
      for (let k = 0; k < maxLen; k++) {
        rows.push({ left: dels[k], right: adds[k] })
      }
    } else {
      rows.push({ right: cur })
      i += 1
    }
  }
  return rows
})

function jumpChange(dir: 1 | -1) {
  const box = diffBoxRef.value
  if (!box) return
  const nodes = Array.from(box.querySelectorAll('.diff-changed')) as HTMLElement[]
  if (!nodes.length) return
  changeCursor.value = (changeCursor.value + dir + nodes.length) % nodes.length
  const target = nodes[changeCursor.value]
  target.scrollIntoView({ behavior: 'smooth', block: 'center' })
}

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
      try {
        const res = await knowledgeApi.revert(props.docId, ver)
        message.success(`已恢复为新版本 v${res.version_no}`)
        emit('reverted')
        await loadRevisions()
      } catch (e: any) {
        message.error(e?.response?.data?.detail || '恢复失败')
      }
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
            <a-radio-group v-model:value="viewMode" size="small" button-style="solid">
              <a-radio-button value="unified">单栏</a-radio-button>
              <a-radio-button value="split">双栏</a-radio-button>
            </a-radio-group>
            <a-button size="small" @click="jumpChange(-1)">↑ 上一处</a-button>
            <a-button size="small" @click="jumpChange(1)">↓ 下一处</a-button>
          </a-space>
          <div v-if="diff" class="diff-stats">
            <span class="stat-add">+{{ diff.added }} 行</span>
            <span class="stat-del">-{{ diff.removed }} 行</span>
          </div>
        </div>

        <!-- 彩色 Diff 视图（支持单栏内联 / 双栏并排） -->
        <a-spin :spinning="diffLoading">
          <div ref="diffBoxRef" class="diff-box">
            <div v-if="!visibleOps.length" class="diff-empty">两个版本正文完全一致，无差异。</div>
            <template v-else-if="viewMode === 'unified'">
              <div
                v-for="(line, i) in visibleOps"
                :key="i"
                class="diff-line"
                :class="[`op-${line.op}`, { 'diff-changed': line.op !== 'equal' }]"
              >
                <span class="diff-sign">{{ line.op === 'add' ? '+' : line.op === 'del' ? '-' : ' ' }}</span>
                <span class="diff-text">{{ line.text || ' ' }}</span>
              </div>
            </template>
            <template v-else>
              <div
                v-for="(row, i) in splitRows"
                :key="i"
                class="diff-split-row"
                :class="{ 'diff-changed': (row.left && row.left.op !== 'equal') || (row.right && row.right.op !== 'equal') }"
              >
                <div class="diff-split-cell" :class="row.left ? `op-${row.left.op}` : 'op-empty'">
                  <span class="diff-sign">{{ row.left?.op === 'del' ? '-' : ' ' }}</span>
                  <span class="diff-text">{{ row.left?.text || ' ' }}</span>
                </div>
                <div class="diff-split-cell" :class="row.right ? `op-${row.right.op}` : 'op-empty'">
                  <span class="diff-sign">{{ row.right?.op === 'add' ? '+' : ' ' }}</span>
                  <span class="diff-text">{{ row.right?.text || ' ' }}</span>
                </div>
              </div>
            </template>
          </div>
        </a-spin>

        <!-- 历史版本列表（支持按作者筛选） -->
        <div class="rev-section-head">
          <span class="rev-section-title"><HistoryOutlined /> 全部版本记录（{{ filteredRevisions.length }}）</span>
          <a-select
            v-model:value="authorFilter"
            size="small"
            allow-clear
            placeholder="按作者筛选"
            style="width: 150px"
            :options="authorOptions"
          />
        </div>
        <div class="rev-list">
          <div v-for="r in filteredRevisions" :key="r.id" class="rev-row">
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
  background: #1a1a1a;
  border: 1px solid #303030;
  border-radius: 8px;
  margin-bottom: 12px;
}
.diff-stats {
  display: flex;
  gap: 10px;
  font-size: 12.5px;
  font-weight: 600;
}
.stat-add { color: #95de64; }
.stat-del { color: #ff7875; }
.diff-box {
  border: 1px solid #303030;
  background: #141414;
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
  color: rgba(255, 255, 255, 0.45);
}
.diff-line {
  display: flex;
  padding: 1px 10px;
  white-space: pre-wrap;
  word-break: break-word;
  color: rgba(255, 255, 255, 0.8);
}
.diff-split-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  border-bottom: 1px solid #222;
}
.diff-split-cell {
  display: flex;
  padding: 1px 8px;
  white-space: pre-wrap;
  word-break: break-word;
  border-right: 1px solid #262626;
  color: rgba(255, 255, 255, 0.8);
}
.diff-line.op-add, .diff-split-cell.op-add {
  background: rgba(82, 196, 26, 0.18);
  color: #b7eb8f;
}
.diff-line.op-del, .diff-split-cell.op-del {
  background: rgba(255, 77, 79, 0.18);
  color: #ffa39e;
  text-decoration: line-through;
}
.diff-split-cell.op-empty { background: #191919; }
.diff-sign {
  width: 16px;
  flex-shrink: 0;
  user-select: none;
  font-weight: 700;
}
.rev-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}
.rev-section-title {
  font-size: 14px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.9);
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
  background: #1a1a1a;
  border: 1px solid #303030;
  border-radius: 8px;
}
.rev-meta {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.48);
  margin-left: 8px;
}
.rev-summary {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.65);
  margin-top: 4px;
}
</style>
