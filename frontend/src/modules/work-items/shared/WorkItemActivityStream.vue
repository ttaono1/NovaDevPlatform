<template>
  <section ref="sectionRef" class="wi-activity-section">
    <div class="act-head">
      <div class="act-title">
        <span>动态与评论</span>
        <span class="count-chip">{{ filteredItems.length }}</span>
      </div>
      <div class="act-controls">
        <a-segmented
          :value="filterTab"
          size="small"
          :options="[
            { label: `评论与状态 ${mainCount}`, value: 'main' },
            { label: `仅评论 ${activeCommentCount}`, value: 'comments' },
            { label: `状态流转 ${statusCount}`, value: 'status' },
            { label: `修改历史 ${histories.length}`, value: 'history' },
          ]"
          @change="(v: any) => switchFilterTab(v)"
        />
        <button type="button" class="sort-btn" @click="toggleSortOrder">
          {{ sortOrder === 'asc' ? '↑ 正序' : '↓ 倒序' }}
        </button>
      </div>
    </div>

    <div ref="actListRef" class="act-list">
      <template v-if="filteredItems.length > 0">
        <div v-for="item in filteredItems" :key="item.key" class="act-item" :class="`kind-${item.kind}`">
          <!-- 3 级评论树（L1 主评 -> L2 回复 -> L3 追问） -->
          <template v-if="item.kind === 'comment'">
            <div class="thread-card">
              <!-- L1 -->
              <div class="cm-row">
                <div class="avatar-col">
                  <a-avatar :size="26" :style="{ backgroundColor: avatarColor(item.actorName), fontSize: '12px', fontWeight: 600 }">
                    {{ item.actorName[0]?.toUpperCase() || '?' }}
                  </a-avatar>
                  <div v-if="item.replies.length > 0 || replyingId === item.raw.id" class="thread-line" />
                </div>
                <div class="cm-body-col">
                  <div class="cm-meta">
                    <span class="cm-user">{{ item.actorName }}</span>
                    <span class="cm-time" :title="fullTime(item.createdAt)">{{ fmtTime(item.createdAt) }}</span>
                    <span v-if="!item.raw.is_deleted && item.raw.edited_at" class="edited-badge">
                      {{ actorLabel(item.raw.edited_by, item.actorName) }} 修改于 {{ fmtTime(item.raw.edited_at) }}
                    </span>
                    <span v-if="item.totalReplies > 0" class="reply-pill">{{ item.totalReplies }} 条回复</span>
                    <div v-if="!item.raw.is_deleted && !readonly" class="cm-ops">
                      <a-button type="text" size="small" class="op-btn" @click="openReply(item.raw.id, item.actorName)">
                        <MessageOutlined /> 回复
                      </a-button>
                      <a-button v-if="canManage(item.raw) && editingId !== item.raw.id" type="text" size="small" class="op-btn" @click="startEdit(item.raw)">
                        <EditOutlined /> 编辑
                      </a-button>
                      <a-popconfirm v-if="canManage(item.raw) && editingId !== item.raw.id" title="确定删除该评论？（将原地保留已删除标记）" ok-text="删除" cancel-text="取消" @confirm="confirmDelete(item.raw.id)">
                        <a-button type="text" size="small" class="op-btn danger-op"><DeleteOutlined /> 删除</a-button>
                      </a-popconfirm>
                    </div>
                  </div>
                  <div v-if="item.raw.is_deleted" class="deleted-mark">
                    <DeleteOutlined />
                    <span>{{ actorLabel(item.raw.deleted_by, item.actorName) }} 删除了该评论</span>
                    <span v-if="item.raw.deleted_at">· {{ fmtTime(item.raw.deleted_at) }}</span>
                  </div>
                  <div v-else-if="editingId === item.raw.id" class="edit-box">
                    <MentionEditor v-model:content="editingContent" :users="mentionUsers" />
                    <div class="box-actions">
                      <a-button size="small" @click="editingId = null">取消</a-button>
                      <a-button type="primary" size="small" :loading="savingEdit" @click="saveEdit(item.raw.id)">保存</a-button>
                    </div>
                  </div>
                  <div v-else class="cm-html" v-html="safeCommentHtml(item.raw.content)" @click="handleHtmlClick" />

                  <!-- 回复 L1 -->
                  <div v-if="replyingId === item.raw.id" class="reply-box">
                    <MentionEditor v-model:content="replyContent" :users="mentionUsers" :placeholder="`回复 @${replyTargetName}...`" />
                    <div class="box-actions">
                      <a-button size="small" @click="cancelReply">取消</a-button>
                      <a-button type="primary" size="small" :loading="submittingReply" @click="submitReply(item.raw.id)">发送回复</a-button>
                    </div>
                  </div>

                  <!-- L2 子回复 -->
                  <div v-if="item.replies.length > 0" class="l2-list">
                    <div v-for="r2 in item.replies" :key="r2.raw.id" class="l2-item">
                      <div class="cm-row">
                        <div class="avatar-col">
                          <a-avatar :size="22" :style="{ backgroundColor: avatarColor(r2.actorName), fontSize: '11px' }">
                            {{ r2.actorName[0]?.toUpperCase() || '?' }}
                          </a-avatar>
                          <div v-if="r2.replies.length > 0 || replyingId === r2.raw.id" class="thread-line" />
                        </div>
                        <div class="cm-body-col">
                          <div class="cm-meta">
                            <span class="cm-user">{{ r2.actorName }}</span>
                            <span class="cm-time" :title="fullTime(r2.createdAt)">{{ fmtTime(r2.createdAt) }}</span>
                            <span v-if="!r2.raw.is_deleted && r2.raw.edited_at" class="edited-badge">
                              {{ actorLabel(r2.raw.edited_by, r2.actorName) }} 修改于 {{ fmtTime(r2.raw.edited_at) }}
                            </span>
                            <div v-if="!r2.raw.is_deleted && !readonly" class="cm-ops">
                              <a-button type="text" size="small" class="op-btn" @click="openReply(r2.raw.id, r2.actorName)"><MessageOutlined /> 回复</a-button>
                              <a-button v-if="canManage(r2.raw) && editingId !== r2.raw.id" type="text" size="small" class="op-btn" @click="startEdit(r2.raw)"><EditOutlined /> 编辑</a-button>
                              <a-popconfirm v-if="canManage(r2.raw) && editingId !== r2.raw.id" title="确定删除该评论？" ok-text="删除" cancel-text="取消" @confirm="confirmDelete(r2.raw.id)">
                                <a-button type="text" size="small" class="op-btn danger-op"><DeleteOutlined /> 删除</a-button>
                              </a-popconfirm>
                            </div>
                          </div>
                          <div v-if="r2.raw.is_deleted" class="deleted-mark">
                            <DeleteOutlined />
                            <span>{{ actorLabel(r2.raw.deleted_by, r2.actorName) }} 删除了该评论</span>
                            <span v-if="r2.raw.deleted_at">· {{ fmtTime(r2.raw.deleted_at) }}</span>
                          </div>
                          <div v-else-if="editingId === r2.raw.id" class="edit-box">
                            <MentionEditor v-model:content="editingContent" :users="mentionUsers" />
                            <div class="box-actions">
                              <a-button size="small" @click="editingId = null">取消</a-button>
                              <a-button type="primary" size="small" :loading="savingEdit" @click="saveEdit(r2.raw.id)">保存</a-button>
                            </div>
                          </div>
                          <div v-else class="cm-html" v-html="safeCommentHtml(r2.raw.content)" @click="handleHtmlClick" />

                          <div v-if="replyingId === r2.raw.id" class="reply-box">
                            <MentionEditor v-model:content="replyContent" :users="mentionUsers" :placeholder="`回复 @${replyTargetName}...`" />
                            <div class="box-actions">
                              <a-button size="small" @click="cancelReply">取消</a-button>
                              <a-button type="primary" size="small" :loading="submittingReply" @click="submitReply(r2.raw.id)">发送回复</a-button>
                            </div>
                          </div>

                          <!-- L3 孙回复（最多 3 级） -->
                          <div v-if="r2.replies.length > 0" class="l3-list">
                            <div v-for="r3 in r2.replies" :key="r3.raw.id" class="l3-item">
                              <div class="cm-row">
                                <a-avatar :size="20" :style="{ backgroundColor: avatarColor(r3.actorName), fontSize: '10px', flexShrink: 0 }">
                                  {{ r3.actorName[0]?.toUpperCase() || '?' }}
                                </a-avatar>
                                <div class="cm-body-col">
                                  <div class="cm-meta">
                                    <span class="cm-user">{{ r3.actorName }}</span>
                                    <span class="cm-time" :title="fullTime(r3.createdAt)">{{ fmtTime(r3.createdAt) }}</span>
                                    <span v-if="!r3.raw.is_deleted && r3.raw.edited_at" class="edited-badge">
                                      {{ actorLabel(r3.raw.edited_by, r3.actorName) }} 修改于 {{ fmtTime(r3.raw.edited_at) }}
                                    </span>
                                    <div v-if="!r3.raw.is_deleted && !readonly" class="cm-ops">
                                      <a-button type="text" size="small" class="op-btn" @click="openReply(r2.raw.id, r3.actorName)"><MessageOutlined /> 回复</a-button>
                                      <a-button v-if="canManage(r3.raw) && editingId !== r3.raw.id" type="text" size="small" class="op-btn" @click="startEdit(r3.raw)"><EditOutlined /> 编辑</a-button>
                                      <a-popconfirm v-if="canManage(r3.raw) && editingId !== r3.raw.id" title="确定删除该评论？" ok-text="删除" cancel-text="取消" @confirm="confirmDelete(r3.raw.id)">
                                        <a-button type="text" size="small" class="op-btn danger-op"><DeleteOutlined /> 删除</a-button>
                                      </a-popconfirm>
                                    </div>
                                  </div>
                                  <div v-if="r3.raw.is_deleted" class="deleted-mark">
                                    <DeleteOutlined />
                                    <span>{{ actorLabel(r3.raw.deleted_by, r3.actorName) }} 删除了该评论</span>
                                    <span v-if="r3.raw.deleted_at">· {{ fmtTime(r3.raw.deleted_at) }}</span>
                                  </div>
                                  <div v-else-if="editingId === r3.raw.id" class="edit-box">
                                    <MentionEditor v-model:content="editingContent" :users="mentionUsers" />
                                    <div class="box-actions">
                                      <a-button size="small" @click="editingId = null">取消</a-button>
                                      <a-button type="primary" size="small" :loading="savingEdit" @click="saveEdit(r3.raw.id)">保存</a-button>
                                    </div>
                                  </div>
                                  <div v-else class="cm-html" v-html="safeCommentHtml(r3.raw.content)" @click="handleHtmlClick" />
                                </div>
                              </div>
                            </div>
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </template>

          <!-- 操作历史 / 状态流转 / 变更记录行 -->
          <template v-else>
            <div class="hist-row">
              <span class="hist-dot" :class="`dot-${item.raw.action_type}`" />
              <span class="hist-user">{{ item.actorName }}</span>
              <span class="hist-summary">{{ item.raw.summary || '更新了属性' }}</span>
              <span class="cm-time" :title="fullTime(item.createdAt)">{{ fmtTime(item.createdAt) }}</span>
            </div>
          </template>
        </div>
      </template>
      <div v-else class="empty-act">暂无动态记录</div>
    </div>

    <!-- 底部评论输入区（支持外置 Sticky Dock 模式，避免滑到最底部才能评论） -->
    <div v-if="!readonly && !hideComposer" class="composer-card">
      <div v-if="!composerExpanded && isEmptyHtml(newCommentHtml)" class="composer-collapsed" @click="expandComposer">
        <MessageOutlined class="collapsed-ic" />
        <span>发表评论、同步进展或 @提及成员（点击展开富文本 / 支持 Ctrl+V 粘贴截图）...</span>
      </div>
      <template v-else>
        <div @keydown.ctrl.enter.prevent="submitNewComment" @keydown.meta.enter.prevent="submitNewComment">
          <MentionEditor
            v-model:content="newCommentHtml"
            :users="mentionUsers"
            :editor-key="composerKey"
            placeholder="发表讨论、同步进展... 输入 @ 可提及同事（同步站内信与飞书）"
          />
        </div>
        <div class="composer-foot">
          <span class="composer-hint">支持粘贴截图与 @提及 · Ctrl/⌘ + Enter 快速发送</span>
          <a-space :size="6">
            <a-button size="small" @click="collapseComposer">收起</a-button>
            <a-button type="primary" size="small" :loading="submittingNew" @click="submitNewComment">发送评论</a-button>
          </a-space>
        </div>
      </template>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { DeleteOutlined, EditOutlined, MessageOutlined } from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import MentionEditor, { type MentionUser } from '@/components/MentionEditor.vue'
import { sanitizeHtml, escapeHtml } from '@/utils/safeHtml'
import { useUserStore } from '@/stores/user'
import {
  requirementApi,
  taskApi,
  type UserBriefItem,
  type WICommentItem,
  type WIHistoryItem,
} from '@/modules/work-items/api/reqTaskApi'

const props = withDefaults(
  defineProps<{
    entityType: 'requirement' | 'task'
    entityId: string
    comments: WICommentItem[]
    histories: WIHistoryItem[]
    users: UserBriefItem[]
    readonly?: boolean
    hideComposer?: boolean
  }>(),
  { readonly: false, hideComposer: false }
)

const emit = defineEmits<{
  (e: 'refresh'): void
  (e: 'preview-image', url: string): void
}>()

const userStore = useUserStore()
const sectionRef = ref<HTMLElement | null>(null)
const actListRef = ref<HTMLElement | null>(null)
const filterTab = ref<'main' | 'comments' | 'status' | 'history'>('main')
const sortOrder = ref<'asc' | 'desc'>('asc')

function preserveOuterScroll(mutator: () => void) {
  const outer = sectionRef.value?.closest('.main-col') as HTMLElement | null
  const headTopBefore = sectionRef.value?.getBoundingClientRect().top ?? null
  mutator()
  if (actListRef.value) actListRef.value.scrollTop = 0
  nextTick(() => {
    if (outer && headTopBefore !== null && sectionRef.value) {
      const headTopAfter = sectionRef.value.getBoundingClientRect().top
      const delta = headTopAfter - headTopBefore
      if (Math.abs(delta) > 1) {
        outer.scrollTop += delta
      }
    }
  })
}

function switchFilterTab(val: 'main' | 'comments' | 'status' | 'history') {
  preserveOuterScroll(() => {
    filterTab.value = val
  })
}

function toggleSortOrder() {
  preserveOuterScroll(() => {
    sortOrder.value = sortOrder.value === 'asc' ? 'desc' : 'asc'
  })
}

const newCommentHtml = ref('')
const composerKey = ref(0)
const submittingNew = ref(false)
const composerExpanded = ref(false)

function expandComposer() {
  composerExpanded.value = true
}

function collapseComposer() {
  if (isEmptyHtml(newCommentHtml.value)) {
    newCommentHtml.value = ''
    composerExpanded.value = false
  } else {
    composerExpanded.value = false
  }
}

defineExpose({ expandComposer })

const replyingId = ref<string | null>(null)
const replyTargetName = ref('')
const replyContent = ref('')
const submittingReply = ref(false)

const editingId = ref<string | null>(null)
const editingContent = ref('')
const savingEdit = ref(false)

watch(
  () => props.entityId,
  () => {
    newCommentHtml.value = ''
    composerKey.value++
    composerExpanded.value = false
    replyingId.value = null
    editingId.value = null
  }
)

const mentionUsers = computed<MentionUser[]>(() =>
  (props.users || []).map((u) => ({
    id: u.id,
    value: u.full_name || u.username,
    username: u.username,
  }))
)

const apiBridge = computed(() => (props.entityType === 'requirement' ? requirementApi : taskApi))

function actorLabel(u?: UserBriefItem | null, fallback = '成员'): string {
  return u?.full_name || u?.username || fallback
}

function avatarColor(name: string): string {
  const palette = ['#2563eb', '#7c3aed', '#0891b2', '#059669', '#d97706', '#dc2626']
  let h = 0
  for (let i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) % palette.length
  return palette[Math.abs(h) % palette.length]
}

function fullTime(iso?: string | null): string {
  return iso ? dayjs(iso).format('YYYY-MM-DD HH:mm:ss') : ''
}

function fmtTime(iso?: string | null): string {
  if (!iso) return ''
  const d = dayjs(iso)
  const now = dayjs()
  const diffMin = now.diff(d, 'minute')
  const sameYear = d.year() === now.year()
  const absPart = sameYear ? d.format('MM/DD HH:mm') : d.format('YYYY/MM/DD HH:mm')
  if (diffMin < 1) return `刚刚 · ${d.format('HH:mm')}`
  if (diffMin < 60) return `${diffMin} 分钟前 · ${d.format('MM/DD HH:mm')}`
  const diffHr = now.diff(d, 'hour')
  if (diffHr < 24) return `${diffHr} 小时前 · ${d.format('MM/DD HH:mm')}`
  return absPart
}

function canManage(c: WICommentItem): boolean {
  const me = userStore.userInfo
  if (!me) return false
  return Boolean(me.is_superuser || (c.author_id && c.author_id === me.id))
}

function safeCommentHtml(raw: string): string {
  return sanitizeHtml(raw || '', { highlightMentions: true })
}

function handleHtmlClick(e: MouseEvent) {
  const target = e.target as HTMLElement | null
  if (target && target.tagName === 'IMG') {
    const src = (target as HTMLImageElement).src
    if (src) emit('preview-image', src)
  }
}

// 组装 3 级评论树（父子树内部永远按时间正序，整体根项随 sortOrder 排序）
interface CommentNode {
  raw: WICommentItem
  actorName: string
  createdAt: string
  replies: CommentNode[]
  totalReplies: number
}

const commentTrees = computed<CommentNode[]>(() => {
  const list = [...(props.comments || [])].sort(
    (a, b) => new Date(a.created_at || 0).getTime() - new Date(b.created_at || 0).getTime()
  )
  const byId = new Map<string, CommentNode>()
  for (const c of list) {
    byId.set(c.id, {
      raw: c,
      actorName: actorLabel(c.author),
      createdAt: c.created_at || '',
      replies: [],
      totalReplies: 0,
    })
  }
  const roots: CommentNode[] = []
  for (const c of list) {
    const node = byId.get(c.id)!
    if (c.parent_id && byId.has(c.parent_id)) {
      byId.get(c.parent_id)!.replies.push(node)
    } else {
      roots.push(node)
    }
  }
  for (const r of roots) {
    let total = r.replies.length
    for (const l2 of r.replies) total += l2.replies.length
    r.totalReplies = total
  }
  return roots
})

const STATUS_ACTIONS = new Set(['create', 'status_change', 'review', 'req_change', 'blocker'])

const activeCommentCount = computed(() => (props.comments || []).filter((c) => !c.is_deleted).length)
const statusHistories = computed(() => (props.histories || []).filter((h) => STATUS_ACTIONS.has(h.action_type)))
const statusCount = computed(() => statusHistories.value.length)
const mainCount = computed(() => commentTrees.value.length + statusCount.value)

const filteredItems = computed(() => {
  const out: Array<any> = []
  if (filterTab.value === 'main' || filterTab.value === 'comments') {
    for (const root of commentTrees.value) {
      out.push({
        key: `cm_${root.raw.id}`,
        kind: 'comment',
        createdAt: root.createdAt,
        actorName: root.actorName,
        raw: root.raw,
        replies: root.replies,
        totalReplies: root.totalReplies,
      })
    }
  }
  if (filterTab.value === 'main' || filterTab.value === 'status') {
    for (const h of statusHistories.value) {
      out.push({
        key: `hs_${h.id}`,
        kind: 'history',
        createdAt: h.created_at || '',
        actorName: actorLabel(h.operator),
        raw: h,
      })
    }
  } else if (filterTab.value === 'history') {
    for (const h of props.histories || []) {
      out.push({
        key: `ha_${h.id}`,
        kind: 'history',
        createdAt: h.created_at || '',
        actorName: actorLabel(h.operator),
        raw: h,
      })
    }
  }
  out.sort((a, b) => {
    const ta = new Date(a.createdAt || 0).getTime()
    const tb = new Date(b.createdAt || 0).getTime()
    return sortOrder.value === 'asc' ? ta - tb : tb - ta
  })
  return out
})

function isEmptyHtml(html: string): boolean {
  const plain = (html || '').replace(/<[^>]+>/g, '').replace(/&nbsp;/g, ' ').trim()
  return !plain && !/<img\b/i.test(html || '')
}

async function submitNewComment() {
  if (isEmptyHtml(newCommentHtml.value)) {
    message.warning('请输入评论内容')
    return
  }
  submittingNew.value = true
  try {
    await apiBridge.value.createComment(props.entityId, { content: newCommentHtml.value })
    newCommentHtml.value = ''
    composerKey.value++
    composerExpanded.value = false
    message.success('评论已发送')
    emit('refresh')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '发送失败')
  } finally {
    submittingNew.value = false
  }
}

function openReply(parentId: string, targetName: string) {
  editingId.value = null
  replyingId.value = parentId
  replyTargetName.value = targetName
  replyContent.value = `<p>@${escapeHtml(targetName)}&nbsp;</p>`
}

function cancelReply() {
  replyingId.value = null
  replyContent.value = ''
}

async function submitReply(parentId: string) {
  if (isEmptyHtml(replyContent.value)) {
    message.warning('请输入回复内容')
    return
  }
  submittingReply.value = true
  try {
    await apiBridge.value.createComment(props.entityId, { content: replyContent.value, parent_id: parentId })
    cancelReply()
    message.success('已回复')
    emit('refresh')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '回复失败')
  } finally {
    submittingReply.value = false
  }
}

function startEdit(c: WICommentItem) {
  replyingId.value = null
  editingId.value = c.id
  editingContent.value = c.content || ''
}

async function saveEdit(commentId: string) {
  if (isEmptyHtml(editingContent.value)) {
    message.warning('评论内容不能为空')
    return
  }
  savingEdit.value = true
  try {
    await apiBridge.value.updateComment(props.entityId, commentId, { content: editingContent.value })
    editingId.value = null
    message.success('评论已更新')
    emit('refresh')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '修改失败')
  } finally {
    savingEdit.value = false
  }
}

async function confirmDelete(commentId: string) {
  try {
    await apiBridge.value.deleteComment(props.entityId, commentId)
    message.success('评论已删除')
    emit('refresh')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '删除失败')
  }
}
</script>

<style scoped>
.wi-activity-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-top: 8px;
}
.act-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding-bottom: 8px;
  border-bottom: 1px solid #2b2b2b;
}
.act-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-weight: 600;
  font-size: 14px;
  color: rgba(255, 255, 255, 0.9);
}
.count-chip {
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.08);
  color: rgba(255, 255, 255, 0.65);
}
.act-controls {
  display: flex;
  align-items: center;
  gap: 8px;
}
.sort-btn {
  border: 1px solid #303030;
  background: #242424;
  color: rgba(255, 255, 255, 0.78);
  border-radius: 6px;
  padding: 3px 9px;
  font-size: 12px;
  cursor: pointer;
}
.sort-btn:hover {
  border-color: #3b82f6;
  color: #60a5fa;
}
.act-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 180px;
}
.composer-collapsed {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 12px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.035);
  border: 1px solid rgba(255, 255, 255, 0.12);
  color: rgba(255, 255, 255, 0.48);
  font-size: 12.5px;
  cursor: text;
  transition: all 0.15s;
}
.composer-collapsed:hover {
  border-color: rgba(59, 130, 246, 0.55);
  color: rgba(255, 255, 255, 0.8);
  background: rgba(255, 255, 255, 0.055);
}
.collapsed-ic {
  color: #60a5fa;
  font-size: 13px;
}
.thread-card {
  background: rgba(255, 255, 255, 0.025);
  border: 1px solid #2c2c2e;
  border-radius: 8px;
  padding: 10px 12px;
}
.cm-row {
  display: flex;
  gap: 10px;
}
.avatar-col {
  display: flex;
  flex-direction: column;
  align-items: center;
  flex-shrink: 0;
}
.thread-line {
  width: 2px;
  flex: 1;
  min-height: 12px;
  margin-top: 4px;
  background: rgba(96, 165, 250, 0.25);
  border-radius: 1px;
}
.cm-body-col {
  flex: 1;
  min-width: 0;
}
.cm-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 4px;
}
.cm-user {
  font-weight: 600;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.9);
}
.cm-time {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.45);
}
.edited-badge {
  font-size: 11px;
  color: #fbbf24;
  background: rgba(245, 158, 11, 0.12);
  padding: 0 6px;
  border-radius: 4px;
}
.reply-pill {
  font-size: 11px;
  color: #60a5fa;
  background: rgba(59, 130, 246, 0.14);
  padding: 0 6px;
  border-radius: 4px;
}
.cm-ops {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 2px;
}
.op-btn {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
  padding: 0 6px;
}
.op-btn:hover {
  color: #60a5fa;
}
.danger-op:hover {
  color: #f87171 !important;
}
.cm-html {
  font-size: 13px;
  line-height: 1.6;
  color: rgba(255, 255, 255, 0.86);
  word-break: break-word;
}
.cm-html :deep(p) {
  margin: 0 0 4px;
}
.cm-html :deep(img) {
  max-width: 240px;
  max-height: 160px;
  border-radius: 6px;
  cursor: zoom-in;
  border: 1px solid #303030;
  margin: 4px 0;
}
.cm-html :deep(.mention-tag) {
  color: #60a5fa;
  background: rgba(59, 130, 246, 0.16);
  padding: 0 4px;
  border-radius: 4px;
  font-weight: 500;
}
.deleted-mark {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-style: italic;
  color: rgba(255, 255, 255, 0.42);
  padding: 4px 8px;
  background: rgba(255, 255, 255, 0.03);
  border-radius: 6px;
}
.l2-list {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed rgba(255, 255, 255, 0.08);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.l3-list {
  margin-top: 6px;
  padding-left: 8px;
  border-left: 2px solid rgba(96, 165, 250, 0.22);
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.edit-box,
.reply-box {
  margin-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.box-actions {
  display: flex;
  justify-content: flex-end;
  gap: 6px;
}
.hist-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 4px 8px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.65);
}
.hist-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #64748b;
  flex-shrink: 0;
}
.dot-create { background: #10b981; }
.dot-status_change { background: #3b82f6; }
.dot-review { background: #a855f7; }
.dot-req_change { background: #f59e0b; }
.dot-blocker { background: #ef4444; }
.dot-worklog { background: #06b6d4; }
.hist-user {
  font-weight: 600;
  color: rgba(255, 255, 255, 0.85);
}
.hist-summary {
  flex: 1;
  min-width: 180px;
}
.empty-act {
  text-align: center;
  padding: 24px 0;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.38);
}
.composer-card {
  border: 1px solid #303030;
  border-radius: 8px;
  background: #1a1a1c;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.composer-foot {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.composer-hint {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.42);
}
</style>
