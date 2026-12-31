<script setup lang="ts">
/**
 * 知识库全文评论与 W3C TextQuoteSelector 无侵入划词批注侧栏
 * - 支持 commenter 在纯净阅读态直接划词批注
 * - 区分「活跃讨论」「已解决（折叠）」「原文已变更（自动兜底）」
 * - 支持多级回复、@同事 通知、标记已解决/重新打开、删除
 */
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import {
  CheckCircleOutlined,
  CommentOutlined,
  DeleteOutlined,
  RedoOutlined,
  SendOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { userApi } from '@/api/index'
import { useUserStore } from '@/stores/user'
import { knowledgeApi, type KbCommentItem } from '../api/knowledgeApi'

export interface PendingQuoteSelection {
  quote_text: string
  prefix_text: string
  suffix_text: string
}

const props = defineProps<{
  open: boolean
  docId: string
  docMarkdown?: string | null
  canComment?: boolean
  canAdmin?: boolean
  pendingQuote?: PendingQuoteSelection | null
}>()

const emit = defineEmits<{
  (e: 'update:open', v: boolean): void
  (e: 'clear-quote'): void
  (e: 'focus-quote', quoteText: string): void
}>()

const userStore = useUserStore()
const loading = ref(false)
const submitting = ref(false)
const comments = ref<KbCommentItem[]>([])
const users = ref<Array<{ id: string; username: string; full_name?: string | null }>>([])

const newContent = ref('')
const mentionIds = ref<string[]>([])
const replyParentId = ref<string | null>(null)
const replyText = ref('')
const showResolved = ref(false)
const showOrphaned = ref(false)

const rootComments = computed(() => comments.value.filter((c) => !c.parent_id))
const repliesMap = computed(() => {
  const m = new Map<string, KbCommentItem[]>()
  for (const c of comments.value) {
    if (c.parent_id) {
      const arr = m.get(c.parent_id) || []
      arr.push(c)
      m.set(c.parent_id, arr)
    }
  }
  return m
})

function isQuoteStillPresent(c: KbCommentItem): boolean {
  if (!c.quote_text) return true
  const raw = props.docMarkdown || ''
  return raw.includes(c.quote_text.trim())
}

const activeRoots = computed(() =>
  rootComments.value.filter((c) => !c.is_resolved && isQuoteStillPresent(c)),
)
const orphanedRoots = computed(() =>
  rootComments.value.filter((c) => !c.is_resolved && !isQuoteStillPresent(c)),
)
const resolvedRoots = computed(() => rootComments.value.filter((c) => c.is_resolved))

async function loadAll() {
  if (!props.docId) return
  loading.value = true
  try {
    const [cList, uList] = await Promise.all([
      knowledgeApi.listComments(props.docId),
      users.value.length ? Promise.resolve(users.value) : userApi.list().catch(() => []),
    ])
    comments.value = cList
    users.value = uList || []
  } finally {
    loading.value = false
  }
}

async function handleSubmit() {
  if (!newContent.value.trim()) {
    message.warning('请输入评论或批注内容')
    return
  }
  submitting.value = true
  try {
    const created = await knowledgeApi.createComment(props.docId, {
      content: newContent.value.trim(),
      quote_text: props.pendingQuote?.quote_text || null,
      prefix_text: props.pendingQuote?.prefix_text || null,
      suffix_text: props.pendingQuote?.suffix_text || null,
      mentions: mentionIds.value,
    })
    comments.value.push(created)
    newContent.value = ''
    mentionIds.value = []
    emit('clear-quote')
    message.success(created.quote_text ? '已添加划词批注' : '评论已发布')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '发布失败')
  } finally {
    submitting.value = false
  }
}

async function handleReply(parentId: string) {
  if (!replyText.value.trim()) return
  const created = await knowledgeApi.createComment(props.docId, {
    content: replyText.value.trim(),
    parent_id: parentId,
  })
  comments.value.push(created)
  replyParentId.value = null
  replyText.value = ''
}

async function handleToggleResolve(c: KbCommentItem) {
  const res = await knowledgeApi.resolveComment(c.id, !c.is_resolved)
  c.is_resolved = res.is_resolved
}

async function handleDelete(c: KbCommentItem) {
  await knowledgeApi.deleteComment(c.id)
  comments.value = comments.value.filter((x) => x.id !== c.id && x.parent_id !== c.id)
}

function canDelete(c: KbCommentItem): boolean {
  return Boolean(props.canAdmin || c.author_id === userStore.userInfo?.id)
}

watch(
  () => [props.open, props.docId],
  ([o]) => {
    if (o) void loadAll()
  },
  { immediate: true },
)
</script>

<template>
  <a-drawer
    :open="open"
    :title="`批注与评论 (${comments.length})`"
    width="420"
    :mask="false"
    @close="emit('update:open', false)"
  >
    <!-- 发表新批注/评论 -->
    <div v-if="canComment" class="cm-composer">
      <div v-if="pendingQuote" class="cm-quote-preview">
        <div class="cm-qp-head">
          <span>💬 划词批注摘录</span>
          <a @click.prevent="emit('clear-quote')">取消摘录</a>
        </div>
        <div class="cm-qp-text">“{{ pendingQuote.quote_text }}”</div>
      </div>

      <a-textarea
        v-model:value="newContent"
        :rows="3"
        placeholder="输入评审意见、提问或建议…"
      />
      <div class="cm-comp-foot">
        <a-select
          v-model:value="mentionIds"
          mode="multiple"
          size="small"
          placeholder="@ 提及同事"
          style="flex: 1"
          option-filter-prop="label"
          :options="users.map((u) => ({ value: u.id, label: u.full_name || u.username }))"
        />
        <a-button type="primary" size="small" :loading="submitting" @click="handleSubmit">
          <SendOutlined /> 发送
        </a-button>
      </div>
    </div>

    <a-spin :spinning="loading">
      <a-empty v-if="!rootComments.length" description="暂无评论，可在阅读态划选任意文字发起批注" />

      <!-- 活跃批注与评论 -->
      <div class="cm-list">
        <div v-for="c in activeRoots" :key="c.id" class="cm-card">
          <div v-if="c.quote_text" class="cm-anchor" @click="emit('focus-quote', c.quote_text)">
            “{{ c.quote_text }}”
          </div>
          <div class="cm-head">
            <strong>{{ c.author_name }}</strong>
            <span class="cm-time">{{ c.created_at ? dayjs(c.created_at).format('MM-DD HH:mm') : '' }}</span>
          </div>
          <div class="cm-body">{{ c.content }}</div>
          <div class="cm-actions">
            <a-button v-if="canComment" type="link" size="small" @click="replyParentId = replyParentId === c.id ? null : c.id">
              <CommentOutlined /> 回复
            </a-button>
            <a-button v-if="canComment" type="link" size="small" @click="handleToggleResolve(c)">
              <CheckCircleOutlined /> 标记已解决
            </a-button>
            <a-button v-if="canDelete(c)" type="link" size="small" danger @click="handleDelete(c)">
              <DeleteOutlined />
            </a-button>
          </div>

          <!-- 子回复 -->
          <div v-if="repliesMap.get(c.id)?.length" class="cm-replies">
            <div v-for="rp in repliesMap.get(c.id)" :key="rp.id" class="cm-reply-row">
              <strong>{{ rp.author_name }}</strong>：{{ rp.content }}
              <span class="cm-time">{{ rp.created_at ? dayjs(rp.created_at).format('MM-DD HH:mm') : '' }}</span>
            </div>
          </div>

          <!-- 回复输入框 -->
          <div v-if="replyParentId === c.id" class="cm-reply-box">
            <a-input
              v-model:value="replyText"
              size="small"
              placeholder="输入回复并回车…"
              @press-enter="handleReply(c.id)"
            />
            <a-button size="small" type="primary" @click="handleReply(c.id)">回复</a-button>
          </div>
        </div>
      </div>

      <!-- 原文已变更/删除的批注兜底折叠分组 -->
      <div v-if="orphanedRoots.length" class="cm-group-toggle" @click="showOrphaned = !showOrphaned">
        {{ showOrphaned ? '▾' : '▸' }} 原文已变更/删除的批注（{{ orphanedRoots.length }}）
      </div>
      <div v-if="showOrphaned" class="cm-list">
        <div v-for="c in orphanedRoots" :key="c.id" class="cm-card orphan">
          <div class="cm-anchor orphan">原文（v{{ c.anchor_version_no || '?' }}）：“{{ c.quote_text }}”</div>
          <div class="cm-head">
            <strong>{{ c.author_name }}</strong>
            <span class="cm-time">{{ c.created_at ? dayjs(c.created_at).format('MM-DD HH:mm') : '' }}</span>
          </div>
          <div class="cm-body">{{ c.content }}</div>
          <div class="cm-actions">
            <a-button v-if="canComment" type="link" size="small" @click="handleToggleResolve(c)">
              <CheckCircleOutlined /> 标记已解决
            </a-button>
          </div>
        </div>
      </div>

      <!-- 已解决折叠分组 -->
      <div v-if="resolvedRoots.length" class="cm-group-toggle" @click="showResolved = !showResolved">
        {{ showResolved ? '▾' : '▸' }} 已解决的批注（{{ resolvedRoots.length }}）
      </div>
      <div v-if="showResolved" class="cm-list">
        <div v-for="c in resolvedRoots" :key="c.id" class="cm-card resolved">
          <div v-if="c.quote_text" class="cm-anchor">“{{ c.quote_text }}”</div>
          <div class="cm-head">
            <strong>{{ c.author_name }}</strong>
            <a-tag color="green">已解决</a-tag>
          </div>
          <div class="cm-body">{{ c.content }}</div>
          <div class="cm-actions">
            <a-button v-if="canComment" type="link" size="small" @click="handleToggleResolve(c)">
              <RedoOutlined /> 重新打开
            </a-button>
          </div>
        </div>
      </div>
    </a-spin>
  </a-drawer>
</template>

<style scoped>
.cm-composer {
  padding: 12px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  margin-bottom: 16px;
}
.cm-quote-preview {
  padding: 6px 10px;
  background: #fef9c3;
  border-left: 3px solid #eab308;
  border-radius: 4px;
  margin-bottom: 8px;
  font-size: 12px;
}
.cm-qp-head {
  display: flex;
  justify-content: space-between;
  color: #854d0e;
  font-weight: 600;
  margin-bottom: 2px;
}
.cm-qp-text {
  color: #713f12;
  font-style: italic;
}
.cm-comp-foot {
  display: flex;
  gap: 8px;
  margin-top: 8px;
  align-items: center;
}
.cm-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-bottom: 12px;
}
.cm-card {
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}
.cm-card.resolved { opacity: 0.72; background: #f8fafc; }
.cm-card.orphan { border-style: dashed; border-color: #cbd5e1; }
.cm-anchor {
  padding: 4px 8px;
  background: #fef9c3;
  border-left: 3px solid #eab308;
  border-radius: 4px;
  font-size: 12px;
  color: #713f12;
  margin-bottom: 6px;
  cursor: pointer;
}
.cm-anchor.orphan {
  background: #f1f5f9;
  border-left-color: #94a3b8;
  color: #64748b;
  cursor: default;
}
.cm-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
  margin-bottom: 4px;
}
.cm-time {
  font-size: 11.5px;
  color: #94a3b8;
}
.cm-body {
  font-size: 13.5px;
  color: #1e293b;
  white-space: pre-wrap;
  line-height: 1.55;
}
.cm-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 4px;
}
.cm-replies {
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px solid #f1f5f9;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.cm-reply-row {
  font-size: 12.5px;
  color: #334155;
  padding: 4px 8px;
  background: #f8fafc;
  border-radius: 5px;
}
.cm-reply-box {
  display: flex;
  gap: 6px;
  margin-top: 6px;
}
.cm-group-toggle {
  font-size: 12.5px;
  color: #64748b;
  cursor: pointer;
  padding: 8px 2px;
  user-select: none;
}
</style>
