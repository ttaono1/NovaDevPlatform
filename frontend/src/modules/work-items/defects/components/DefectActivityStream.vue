<template>
  <section class="activity-section">
    <!-- 吸顶 Tab 控制栏 + 稳定容器最小高度，切换 Tab 绝不引起上方页面跳动 -->
    <div class="activity-head">
      <div class="activity-title">
        <span>动态与评论</span>
        <span class="count-chip">{{ filteredActivities.length }}</span>
      </div>
      <div class="activity-controls">
        <a-segmented
          v-model:value="filterTab"
          size="small"
          :options="[
            { label: `评论与状态 ${commentAndStatusCount}`, value: 'main' },
            { label: `仅评论 ${totalCommentCount}`, value: 'comments' },
            { label: `状态流转 ${statusHistoryCount}`, value: 'status' },
            { label: `修改历史 ${allHistoryCount}`, value: 'history' },
          ]"
        />
        <a-tooltip :title="sortOrder === 'asc' ? '当前：正序（最早在前），点击切换倒序' : '当前：倒序（最新在前），点击切换正序'">
          <button type="button" class="sort-toggle-btn" @click="toggleSortOrder">
            {{ sortOrder === 'asc' ? '↑ 正序' : '↓ 倒序' }}
          </button>
        </a-tooltip>
      </div>
    </div>

    <div v-if="loading && allActivities.length === 0" class="skeleton-box">
      <a-skeleton active :paragraph="{ rows: 3 }" :title="false" />
    </div>

    <div v-else class="activity-list">
      <template v-if="filteredActivities.length > 0">
        <div
          v-for="item in filteredActivities"
          :key="item.key"
          class="activity-item"
          :class="`kind-${item.kind}`"
        >
          <!-- 3 级评论线程树：L1 顶级主评 -> L2 一级回复 -> L3 二级追问 -->
          <template v-if="item.kind === 'comment'">
            <div class="comment-thread-card">
              <!-- ==================== L1 顶级评论 ==================== -->
              <div class="comment-row parent-row">
                <div class="act-avatar-col">
                  <a-avatar
                    :size="28"
                    :style="{ backgroundColor: getAvatarColor(item.actorName), fontSize: '12px', fontWeight: 600 }"
                  >
                    {{ item.actorName[0].toUpperCase() }}
                  </a-avatar>
                  <div
                    v-if="item.replies.length > 0 || replyingToTargetId === item.raw.id"
                    class="thread-spine-line"
                  />
                </div>

                <div class="act-body-col">
                  <div class="act-meta-line">
                    <span class="act-user">{{ item.actorName }}</span>
                    <span class="act-time" :title="new Date(item.createdAt).toLocaleString('zh-CN')">
                      {{ formatActivityTime(item.createdAt) }}
                    </span>
                    <span v-if="!item.raw.is_deleted && item.raw.edited_at" class="edited-mark-badge">
                      {{ getActorLabel(item.raw.edited_by, item.actorName) }} 修改于 {{ formatActivityTime(item.raw.edited_at) }}
                    </span>
                    <span v-if="item.totalReplyCount > 0" class="reply-count-pill">
                      {{ item.totalReplyCount }} 条回复
                    </span>

                    <div v-if="!item.raw.is_deleted" class="comment-hover-ops">
                      <a-button
                        type="text"
                        size="small"
                        class="comment-op-btn"
                        @click="openReplyBox(item.raw.id, item.actorName, item.raw.id)"
                      >
                        <MessageOutlined /> 回复
                      </a-button>
                      <a-button
                        v-if="canManageComment(item.raw) && editingCommentId !== item.raw.id"
                        type="text"
                        size="small"
                        class="comment-op-btn"
                        @click="startEditComment(item.raw)"
                      >
                        <EditOutlined /> 编辑
                      </a-button>
                      <a-popconfirm
                        v-if="canManageComment(item.raw) && editingCommentId !== item.raw.id"
                        title="确定删除该评论？（将保留位置并标记为已删除）"
                        ok-text="删除"
                        cancel-text="取消"
                        @confirm="handleDeleteComment(item.raw.id)"
                      >
                        <a-button type="text" size="small" class="comment-op-btn danger-op">
                          <DeleteOutlined /> 删除
                        </a-button>
                      </a-popconfirm>
                    </div>
                  </div>

                  <div v-if="item.raw.is_deleted" class="deleted-comment-placeholder">
                    <DeleteOutlined />
                    <span>{{ getActorLabel(item.raw.deleted_by, item.actorName) }} 删除了该评论</span>
                    <span v-if="item.raw.deleted_at" class="deleted-time-sep">· {{ formatActivityTime(item.raw.deleted_at) }}</span>
                  </div>
                  <template v-else-if="editingCommentId === item.raw.id">
                    <div class="comment-edit-box">
                      <MentionEditor v-model:content="editingCommentContent" :users="mentionUsers" />
                      <div class="edit-box-actions">
                        <a-space :size="6">
                          <a-button size="small" @click="cancelEditComment">取消</a-button>
                          <a-button type="primary" size="small" :loading="updatingComment" @click="handleUpdateComment(item.raw.id)">
                            保存
                          </a-button>
                        </a-space>
                      </div>
                    </div>
                  </template>
                  <template v-else>
                    <div
                      class="comment-markdown-body rich-content"
                      :class="{ 'is-collapsed': !expandedComments[item.raw.id] && isCommentLong(item.raw.content) }"
                      v-html="renderCommentHtml(item.raw.content)"
                      @click="(e) => emit('content-click', e)"
                    />
                    <div
                      v-if="isCommentLong(item.raw.content)"
                      class="expand-toggle-link"
                      @click="expandedComments[item.raw.id] = !expandedComments[item.raw.id]"
                    >
                      {{ expandedComments[item.raw.id] ? '收起 ∧' : '展开全部 ∨' }}
                    </div>
                  </template>
                </div>
              </div>

              <!-- ==================== L2 一级回复分支区 ==================== -->
              <div
                v-if="item.replies.length > 0 || replyingToTargetId === item.raw.id"
                class="thread-children-wrap level-2-wrap"
              >
                <div
                  v-for="(l2, rIdx) in getVisibleReplies(item.raw.id, item.replies)"
                  :key="l2.comment.id"
                  class="reply-branch-item"
                  :class="{
                    'is-last-branch':
                      rIdx === getVisibleReplies(item.raw.id, item.replies).length - 1 &&
                      !hasHiddenReplies(item.raw.id, item.replies) &&
                      replyingToTargetId !== item.raw.id,
                  }"
                >
                  <span class="branch-connector" aria-hidden="true" />
                  <span class="branch-vertical-pass" aria-hidden="true" />

                  <div class="l2-node-wrap">
                    <div class="reply-inner">
                      <div class="l2-avatar-col">
                        <a-avatar
                          :size="22"
                          class="reply-avatar"
                          :style="{
                            backgroundColor: getAvatarColor(l2.actorName),
                            fontSize: '11px',
                            fontWeight: 600,
                          }"
                        >
                          {{ l2.actorName[0].toUpperCase() }}
                        </a-avatar>
                        <!-- L2 -> L3 纤细子脊线 -->
                        <div
                          v-if="l2.children.length > 0 || replyingToTargetId === l2.comment.id"
                          class="sub-spine-line"
                        />
                      </div>

                      <div class="reply-body-col">
                        <div class="act-meta-line compact-meta">
                          <span class="act-user reply-user">{{ l2.actorName }}</span>
                          <span class="act-time" :title="new Date(l2.comment.created_at).toLocaleString('zh-CN')">
                            {{ formatActivityTime(l2.comment.created_at) }}
                          </span>
                          <span v-if="!l2.comment.is_deleted && l2.comment.edited_at" class="edited-mark-badge">
                            {{ getActorLabel(l2.comment.edited_by, l2.actorName) }} 修改于 {{ formatActivityTime(l2.comment.edited_at) }}
                          </span>
                          <div v-if="!l2.comment.is_deleted" class="comment-hover-ops">
                            <a-button
                              type="text"
                              size="small"
                              class="comment-op-btn"
                              @click="openReplyBox(l2.comment.id, l2.actorName, item.raw.id)"
                            >
                              <MessageOutlined /> 回复
                            </a-button>
                            <a-button
                              v-if="canManageComment(l2.comment) && editingCommentId !== l2.comment.id"
                              type="text"
                              size="small"
                              class="comment-op-btn"
                              @click="startEditComment(l2.comment)"
                            >
                              <EditOutlined />
                            </a-button>
                            <a-popconfirm
                              v-if="canManageComment(l2.comment) && editingCommentId !== l2.comment.id"
                              title="确定删除该回复？"
                              ok-text="删除"
                              cancel-text="取消"
                              @confirm="handleDeleteComment(l2.comment.id)"
                            >
                              <a-button type="text" size="small" class="comment-op-btn danger-op">
                                <DeleteOutlined />
                              </a-button>
                            </a-popconfirm>
                          </div>
                        </div>

                        <div v-if="l2.comment.is_deleted" class="deleted-comment-placeholder">
                          <DeleteOutlined />
                          <span>{{ getActorLabel(l2.comment.deleted_by, l2.actorName) }} 删除了该评论</span>
                          <span v-if="l2.comment.deleted_at" class="deleted-time-sep">· {{ formatActivityTime(l2.comment.deleted_at) }}</span>
                        </div>
                        <template v-else-if="editingCommentId === l2.comment.id">
                          <div class="comment-edit-box">
                            <MentionEditor v-model:content="editingCommentContent" :users="mentionUsers" />
                            <div class="edit-box-actions">
                              <a-space :size="6">
                                <a-button size="small" @click="cancelEditComment">取消</a-button>
                                <a-button type="primary" size="small" :loading="updatingComment" @click="handleUpdateComment(l2.comment.id)">
                                  保存
                                </a-button>
                              </a-space>
                            </div>
                          </div>
                        </template>
                        <template v-else>
                          <div
                            class="comment-markdown-body rich-content reply-content"
                            v-html="renderCommentHtml(l2.comment.content)"
                            @click="(e) => emit('content-click', e)"
                          />
                        </template>
                      </div>
                    </div>

                    <!-- ==================== L3 二级追问分支区 ==================== -->
                    <div
                      v-if="l2.children.length > 0 || replyingToTargetId === l2.comment.id"
                      class="level-3-wrap"
                    >
                      <div
                        v-for="(l3, cIdx) in l2.children"
                        :key="l3.id"
                        class="reply-branch-item level-3-item"
                        :class="{
                          'is-last-branch':
                            cIdx === l2.children.length - 1 && replyingToTargetId !== l2.comment.id,
                        }"
                      >
                        <span class="branch-connector sub-connector" aria-hidden="true" />
                        <span class="branch-vertical-pass sub-vertical-pass" aria-hidden="true" />

                        <div class="reply-inner l3-inner">
                          <a-avatar
                            :size="20"
                            class="reply-avatar"
                            :style="{
                              backgroundColor: getAvatarColor(l3.user?.full_name || l3.user?.username || '成员'),
                              fontSize: '10px',
                              fontWeight: 600,
                            }"
                          >
                            {{ (l3.user?.full_name || l3.user?.username || '成')[0].toUpperCase() }}
                          </a-avatar>
                          <div class="reply-body-col">
                            <div class="act-meta-line compact-meta">
                              <span class="act-user l3-user">{{ l3.user?.full_name || l3.user?.username || '成员' }}</span>
                              <span class="act-time" :title="new Date(l3.created_at).toLocaleString('zh-CN')">
                                {{ formatActivityTime(l3.created_at) }}
                              </span>
                              <span v-if="!l3.is_deleted && l3.edited_at" class="edited-mark-badge">
                                {{ getActorLabel(l3.edited_by, l3.user?.full_name || l3.user?.username || '成员') }} 修改于 {{ formatActivityTime(l3.edited_at) }}
                              </span>
                              <div v-if="!l3.is_deleted" class="comment-hover-ops">
                                <!-- 回复 L3 自动归属同一 L2 下（保持清爽 3 级上限，@被回复人清晰点名） -->
                                <a-button
                                  type="text"
                                  size="small"
                                  class="comment-op-btn"
                                  @click="openReplyBox(l2.comment.id, l3.user?.full_name || l3.user?.username || '成员', item.raw.id)"
                                >
                                  <MessageOutlined /> 回复
                                </a-button>
                                <a-button
                                  v-if="canManageComment(l3) && editingCommentId !== l3.id"
                                  type="text"
                                  size="small"
                                  class="comment-op-btn"
                                  @click="startEditComment(l3)"
                                >
                                  <EditOutlined />
                                </a-button>
                                <a-popconfirm
                                  v-if="canManageComment(l3) && editingCommentId !== l3.id"
                                  title="确定删除该回复？"
                                  ok-text="删除"
                                  cancel-text="取消"
                                  @confirm="handleDeleteComment(l3.id)"
                                >
                                  <a-button type="text" size="small" class="comment-op-btn danger-op">
                                    <DeleteOutlined />
                                  </a-button>
                                </a-popconfirm>
                              </div>
                            </div>

                            <div v-if="l3.is_deleted" class="deleted-comment-placeholder">
                              <DeleteOutlined />
                              <span>{{ getActorLabel(l3.deleted_by, l3.user?.full_name || l3.user?.username || '成员') }} 删除了该评论</span>
                              <span v-if="l3.deleted_at" class="deleted-time-sep">· {{ formatActivityTime(l3.deleted_at) }}</span>
                            </div>
                            <template v-else-if="editingCommentId === l3.id">
                              <div class="comment-edit-box">
                                <MentionEditor v-model:content="editingCommentContent" :users="mentionUsers" />
                                <div class="edit-box-actions">
                                  <a-space :size="6">
                                    <a-button size="small" @click="cancelEditComment">取消</a-button>
                                    <a-button type="primary" size="small" :loading="updatingComment" @click="handleUpdateComment(l3.id)">
                                      保存
                                    </a-button>
                                  </a-space>
                                </div>
                              </div>
                            </template>
                            <template v-else>
                              <div
                                class="comment-markdown-body rich-content reply-content"
                                v-html="renderCommentHtml(l3.content)"
                                @click="(e) => emit('content-click', e)"
                              />
                            </template>
                          </div>
                        </div>
                      </div>

                      <!-- L2 下原地回复框（生成 L3） -->
                      <div
                        v-if="replyingToTargetId === l2.comment.id"
                        class="reply-branch-item level-3-item is-last-branch reply-composer-branch"
                      >
                        <span class="branch-connector sub-connector is-active" aria-hidden="true" />
                        <div class="inline-reply-box">
                          <div class="inline-reply-header">
                            <span>回复 <strong class="reply-target-name">@{{ replyTargetUserName }}</strong></span>
                            <a-button type="text" size="small" class="cancel-reply-btn" @click="closeReplyBox">取消</a-button>
                          </div>
                          <MentionEditor
                            :key="replyEditorKey"
                            v-model:content="replyContent"
                            :users="mentionUsers"
                            :editorKey="replyEditorKey"
                            :placeholder="`回复 @${replyTargetUserName}... 输入 @ 可提及成员`"
                          />
                          <div class="inline-reply-actions">
                            <span class="reply-hint">支持 @提及成员、粘贴截图</span>
                            <a-button
                              type="primary"
                              size="small"
                              :loading="postingReply"
                              :disabled="!replyContent || replyContent === '<p><br></p>'"
                              @click="submitReply(l2.comment.id)"
                            >
                              <SendOutlined /> 发送回复
                            </a-button>
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>

                <!-- 超过 3 条 L2 回复时的折叠开关 -->
                <div
                  v-if="item.replies.length > 3"
                  class="reply-branch-item reply-toggle-branch"
                  :class="{ 'is-last-branch': replyingToTargetId !== item.raw.id }"
                >
                  <span class="branch-connector" aria-hidden="true" />
                  <span class="branch-vertical-pass" aria-hidden="true" />
                  <button
                    type="button"
                    class="toggle-replies-btn"
                    @click="expandedThreads[item.raw.id] = !expandedThreads[item.raw.id]"
                  >
                    {{
                      expandedThreads[item.raw.id]
                        ? '收起部分回复 ∧'
                        : `展开其余 ${item.replies.length - 3} 条一级回复 ∨`
                    }}
                  </button>
                </div>

                <!-- L1 下原地回复框（生成 L2） -->
                <div
                  v-if="replyingToTargetId === item.raw.id"
                  class="reply-branch-item is-last-branch reply-composer-branch"
                >
                  <span class="branch-connector is-active" aria-hidden="true" />
                  <div class="inline-reply-box">
                    <div class="inline-reply-header">
                      <span>回复 <strong class="reply-target-name">@{{ replyTargetUserName }}</strong></span>
                      <a-button type="text" size="small" class="cancel-reply-btn" @click="closeReplyBox">取消</a-button>
                    </div>
                    <MentionEditor
                      :key="replyEditorKey"
                      v-model:content="replyContent"
                      :users="mentionUsers"
                      :editorKey="replyEditorKey"
                      :placeholder="`回复 @${replyTargetUserName}... 输入 @ 可提及成员`"
                    />
                    <div class="inline-reply-actions">
                      <span class="reply-hint">支持 @提及成员、粘贴截图</span>
                      <a-button
                        type="primary"
                        size="small"
                        :loading="postingReply"
                        :disabled="!replyContent || replyContent === '<p><br></p>'"
                        @click="submitReply(item.raw.id)"
                      >
                        <SendOutlined /> 发送回复
                      </a-button>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </template>

          <!-- 历史变更条目 -->
          <template v-else>
            <div class="act-dot-col">
              <span class="act-dot" :class="`dot-${item.historySubKind}`" />
            </div>
            <div class="act-body-col history-line">
              <div class="history-summary">
                <span class="act-user-muted">{{ item.actorName }}</span>
                <template v-if="item.historySubKind === 'created'">
                  <span>创建了缺陷</span>
                  <a-tag color="green" class="mini-tag">{{ item.raw.to_status }}</a-tag>
                </template>
                <template v-else-if="item.historySubKind === 'transition'">
                  <span>状态</span>
                  <a-tag class="mini-tag">{{ item.raw.from_status }}</a-tag>
                  <span>→</span>
                  <a-tag :color="getStateColor(item.raw.to_status)" class="mini-tag">{{ item.raw.to_status }}</a-tag>
                </template>
                <template v-else>
                  <span class="attr-diff-text">{{ item.raw.comment || '更新了属性' }}</span>
                </template>
                <span class="act-time" :title="new Date(item.createdAt).toLocaleString('zh-CN')">
                  {{ formatActivityTime(item.createdAt) }}
                </span>
              </div>
              <div
                v-if="item.historySubKind !== 'attr' && item.raw.comment && item.raw.comment !== '创建缺陷'"
                class="history-note"
              >
                {{ item.raw.comment }}
              </div>
            </div>
          </template>
        </div>
      </template>
      <div v-else class="empty-activity">暂无动态记录</div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { DeleteOutlined, EditOutlined, MessageOutlined, SendOutlined } from '@ant-design/icons-vue'
import { marked } from 'marked'
import { defectApi, type DefectComment, type DefectHistory, type UserBrief } from '../api/defectApi'
import MentionEditor, { type MentionUser } from '@/components/MentionEditor.vue'
import { escapeHtml, sanitizeHtml } from '@/utils/safeHtml'

const props = defineProps<{
  defectId: string
  comments: DefectComment[]
  histories: DefectHistory[]
  mentionUsers: MentionUser[]
  currentUserId?: string
  isSuperUser?: boolean
  loading?: boolean
  getStateColor: (status?: string) => string
}>()

const emit = defineEmits<{
  (e: 'comment-created', comment: DefectComment): void
  (e: 'comment-updated', comment: DefectComment): void
  (e: 'comment-deleted', comment: DefectComment): void
  (e: 'content-click', evt: MouseEvent): void
}>()

const SORT_ORDER_KEY = 'novadev_defect_activity_sort_v1'
const filterTab = ref<'main' | 'comments' | 'status' | 'history'>('main')
const sortOrder = ref<'asc' | 'desc'>(
  (localStorage.getItem(SORT_ORDER_KEY) as 'asc' | 'desc') || 'asc'
)

function toggleSortOrder() {
  sortOrder.value = sortOrder.value === 'asc' ? 'desc' : 'asc'
  try {
    localStorage.setItem(SORT_ORDER_KEY, sortOrder.value)
  } catch {
    // ignore
  }
}

const expandedComments = ref<Record<string, boolean>>({})
const expandedThreads = ref<Record<string, boolean>>({})
const editingCommentId = ref<string | null>(null)
const editingCommentContent = ref('')
const updatingComment = ref(false)

// 内嵌回复状态（replyingToTargetId 为 L1.id 时生成 L2，为 L2.id 时生成 L3）
const replyingToTargetId = ref<string | null>(null)
const replyTargetUserName = ref('')
const replyContent = ref('')
const replyEditorKey = ref(0)
const postingReply = ref(false)

const totalCommentCount = computed(() => (props.comments || []).length)
const allHistoryCount = computed(() => (props.histories || []).length)
const statusHistoryCount = computed(
  () => (props.histories || []).filter((h) => !h.from_status || h.from_status !== h.to_status).length
)

interface L2Node {
  comment: DefectComment
  actorName: string
  children: DefectComment[]
}

interface ActivityRow {
  key: string
  kind: 'comment' | 'history'
  historySubKind?: 'created' | 'transition' | 'attr'
  actorName: string
  createdAt: string
  sortTs: number
  raw: any
  replies: L2Node[]
  totalReplyCount: number
}

// 组装 3 级评论树（L1 -> L2 -> L3）：
// - 顶级评论 sortTs 严格固定为其自身 created_at（编辑/回复绝不跳位）
// - 父子树作为整体参与外层正序/倒序排序；树内部 L2/L3 永远保持时间正序（旧->新）
const allActivities = computed<ActivityRow[]>(() => {
  const list: ActivityRow[] = []
  const rawComments = props.comments || []
  const byId = new Map<string, DefectComment>()
  rawComments.forEach((c) => byId.set(c.id, c))

  const l1List: DefectComment[] = []
  const l2ByL1 = new Map<string, DefectComment[]>()
  const l3ByL2 = new Map<string, DefectComment[]>()

  for (const c of rawComments) {
    if (!c.parent_id || !byId.has(c.parent_id)) {
      l1List.push(c)
    } else {
      const parent = byId.get(c.parent_id)!
      if (!parent.parent_id || !byId.has(parent.parent_id)) {
        // 直接挂在 L1 下 => L2
        if (!l2ByL1.has(parent.id)) l2ByL1.set(parent.id, [])
        l2ByL1.get(parent.id)!.push(c)
      } else {
        // 挂在 L2（或更深）下 => 归入对应 L2 下的 L3
        let l2Node = parent
        let guard = 0
        while (l2Node.parent_id && byId.has(l2Node.parent_id) && guard < 10) {
          const gp = byId.get(l2Node.parent_id)!
          if (!gp.parent_id || !byId.has(gp.parent_id)) break
          l2Node = gp
          guard += 1
        }
        if (!l3ByL2.has(l2Node.id)) l3ByL2.set(l2Node.id, [])
        l3ByL2.get(l2Node.id)!.push(c)
      }
    }
  }

  for (const l1 of l1List) {
    const l2Raw = (l2ByL1.get(l1.id) || []).sort(
      (a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime()
    )
    let totalReplies = 0
    const replies: L2Node[] = l2Raw.map((l2) => {
      const l3Raw = (l3ByL2.get(l2.id) || []).sort(
        (a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime()
      )
      totalReplies += 1 + l3Raw.length
      return {
        comment: l2,
        actorName: l2.user?.full_name || l2.user?.username || '成员',
        children: l3Raw,
      }
    })
    list.push({
      key: `c-${l1.id}`,
      kind: 'comment',
      actorName: l1.user?.full_name || l1.user?.username || '成员',
      createdAt: l1.created_at,
      sortTs: new Date(l1.created_at).getTime(),
      raw: l1,
      replies,
      totalReplyCount: totalReplies,
    })
  }

  for (const h of props.histories || []) {
    let subKind: 'created' | 'transition' | 'attr' = 'transition'
    if (!h.from_status) subKind = 'created'
    else if (h.from_status === h.to_status) subKind = 'attr'
    list.push({
      key: `h-${h.id}`,
      kind: 'history',
      historySubKind: subKind,
      actorName: h.operator?.full_name || h.operator?.username || '系统',
      createdAt: h.created_at,
      sortTs: new Date(h.created_at).getTime(),
      raw: h,
      replies: [],
      totalReplyCount: 0,
    })
  }

  return list.sort((a, b) => (sortOrder.value === 'asc' ? a.sortTs - b.sortTs : b.sortTs - a.sortTs))
})

const commentAndStatusCount = computed(
  () =>
    allActivities.value.filter(
      (x) => x.kind === 'comment' || (x.kind === 'history' && x.historySubKind !== 'attr')
    ).length
)

const filteredActivities = computed(() => {
  if (filterTab.value === 'main') {
    return allActivities.value.filter(
      (x) => x.kind === 'comment' || (x.kind === 'history' && x.historySubKind !== 'attr')
    )
  }
  if (filterTab.value === 'comments') {
    return allActivities.value.filter((x) => x.kind === 'comment')
  }
  if (filterTab.value === 'status') {
    return allActivities.value.filter((x) => x.kind === 'history' && x.historySubKind !== 'attr')
  }
  return allActivities.value.filter((x) => x.kind === 'history')
})

function getVisibleReplies(parentId: string, replies: L2Node[]) {
  if (replies.length <= 3 || expandedThreads.value[parentId]) return replies
  return replies.slice(0, 3)
}

function hasHiddenReplies(parentId: string, replies: L2Node[]) {
  return replies.length > 3 && !expandedThreads.value[parentId]
}

function openReplyBox(targetParentId: string, targetName: string, rootL1Id: string) {
  replyingToTargetId.value = targetParentId
  replyTargetUserName.value = targetName
  replyContent.value = `<p>@${escapeHtml(targetName)} </p>`
  replyEditorKey.value += 1
  expandedThreads.value[rootL1Id] = true
}

function closeReplyBox() {
  replyingToTargetId.value = null
  replyTargetUserName.value = ''
  replyContent.value = ''
}

// 切单时重置所有未提交的回复/编辑草稿，防串单
watch(
  () => props.defectId,
  () => {
    closeReplyBox()
    cancelEditComment()
  }
)

async function submitReply(parentId: string) {
  if (!replyContent.value || replyContent.value === '<p><br></p>') return
  postingReply.value = true
  try {
    const created = await defectApi.createComment(props.defectId, replyContent.value, parentId)
    message.success('回复已发送')
    emit('comment-created', created)
    closeReplyBox()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '发送回复失败')
  } finally {
    postingReply.value = false
  }
}

function canManageComment(c: DefectComment) {
  if (props.isSuperUser) return true
  return Boolean(props.currentUserId && (c.user_id === props.currentUserId || c.user?.id === props.currentUserId))
}

function getActorLabel(user?: UserBrief | null, fallback = '成员') {
  return user?.full_name || user?.username || fallback
}

async function handleDeleteComment(commentId: string) {
  try {
    const deleted = await defectApi.deleteComment(props.defectId, commentId)
    message.success('评论已删除')
    emit('comment-deleted', deleted)
    if (editingCommentId.value === commentId) cancelEditComment()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '删除评论失败')
  }
}

function startEditComment(c: DefectComment) {
  editingCommentId.value = c.id
  editingCommentContent.value = c.content
}

function cancelEditComment() {
  editingCommentId.value = null
  editingCommentContent.value = ''
}

async function handleUpdateComment(commentId: string) {
  if (!editingCommentContent.value || editingCommentContent.value === '<p><br></p>') {
    message.warning('评论内容不能为空')
    return
  }
  updatingComment.value = true
  try {
    const updated = await defectApi.updateComment(props.defectId, commentId, editingCommentContent.value)
    message.success('评论已修改')
    emit('comment-updated', updated)
    cancelEditComment()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '修改评论失败')
  } finally {
    updatingComment.value = false
  }
}

function renderCommentHtml(content: string): string {
  if (!content) return ''
  const trimmed = content.trim()
  const looksLikeHtml = /^<(p|div|ul|ol|h[1-6]|blockquote|pre|table)\b/i.test(trimmed)
  let html = trimmed
  if (!looksLikeHtml) {
    try {
      html = marked.parse(trimmed, { breaks: true, async: false }) as string
    } catch {
      html = trimmed
    }
  }
  return sanitizeHtml(html, { highlightMentions: true })
}

function isCommentLong(content: string) {
  if (!content) return false
  const textLen = content.replace(/<[^>]+>/g, '').length
  const lineCount = (content.match(/\n|<\/p>|<br\s*\/?>|<\/li>|<\/h[1-6]>/gi) || []).length
  return textLen > 320 || lineCount > 7
}

const avatarColors = ['#1890ff', '#52c41a', '#faad14', '#f5222d', '#722ed1', '#13c2c2', '#eb2f96', '#fa541c', '#2f54eb']
function getAvatarColor(name: string) {
  let hash = 0
  for (let i = 0; i < name.length; i++) hash = name.charCodeAt(i) + ((hash << 5) - hash)
  return avatarColors[Math.abs(hash) % avatarColors.length]
}

// 统一时间格式：
// - 当年显示 MM/DD HH:mm:ss，非当年显示 YYYY/MM/DD HH:mm:ss
// - 24 小时以内加相对时间前缀（如「6 小时前 · 12/24 10:06:06」），超过 24 小时仅显示精确时间
function formatActivityTime(timeStr?: string | null) {
  if (!timeStr) return ''
  const date = new Date(timeStr)
  if (Number.isNaN(date.getTime())) return ''
  const now = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  const sameYear = date.getFullYear() === now.getFullYear()
  const datePart = sameYear
    ? `${pad(date.getMonth() + 1)}/${pad(date.getDate())}`
    : `${date.getFullYear()}/${pad(date.getMonth() + 1)}/${pad(date.getDate())}`
  const timePart = `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
  const exact = `${datePart} ${timePart}`

  const diffSec = Math.floor((now.getTime() - date.getTime()) / 1000)
  if (diffSec < 0) return exact
  if (diffSec < 60) return `刚刚 · ${exact}`
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前 · ${exact}`
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} 小时前 · ${exact}`
  return exact
}
</script>

<style scoped>
/* min-height 稳住底部滚动高度，切换短 Tab 绝不导致上方页面跳动回弹 */
.activity-section {
  padding-top: 2px;
  min-height: 62vh;
}

.activity-head {
  position: sticky;
  top: -16px;
  z-index: 6;
  background: #141416;
  padding: 8px 0 10px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  border-bottom: 1px solid rgba(255, 255, 255, 0.06);
  margin-bottom: 12px;
}

.activity-controls {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.sort-toggle-btn {
  height: 24px;
  padding: 0 8px;
  border-radius: 5px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(255, 255, 255, 0.04);
  color: rgba(255, 255, 255, 0.72);
  font-size: 11.5px;
  cursor: pointer;
  transition: all 0.15s;
}
.sort-toggle-btn:hover {
  border-color: rgba(64, 169, 255, 0.6);
  color: #69b1ff;
  background: rgba(24, 144, 255, 0.12);
}

.activity-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.86);
}

.count-chip {
  font-size: 11px;
  padding: 0 6px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.08);
  color: rgba(255, 255, 255, 0.62);
}

.activity-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.activity-item {
  display: flex;
  gap: 10px;
  align-items: flex-start;
}

/* ==================== 3 级线程评论卡片与柔和双层引导线 ==================== */
.comment-thread-card {
  width: 100%;
  padding: 12px 14px;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.032);
  border: 1px solid rgba(255, 255, 255, 0.07);
}

.comment-row.parent-row {
  display: flex;
  gap: 10px;
  align-items: stretch;
}

.act-avatar-col {
  width: 28px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
}

.thread-spine-line {
  width: 2px;
  flex: 1;
  min-height: 12px;
  margin-top: 4px;
  border-radius: 1px;
  background: linear-gradient(180deg, rgba(64, 169, 255, 0.42), rgba(255, 255, 255, 0.14));
}

.l2-avatar-col {
  width: 22px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
}

.sub-spine-line {
  width: 1.5px;
  flex: 1;
  min-height: 10px;
  margin-top: 4px;
  background: rgba(255, 255, 255, 0.14);
}

.act-body-col {
  flex: 1;
  min-width: 0;
}

.act-meta-line {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 5px;
}

.act-meta-line.compact-meta {
  margin-bottom: 3px;
}

.act-user {
  font-size: 13px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.92);
}

.act-user.reply-user { font-size: 12.5px; }
.act-user.l3-user { font-size: 12px; }

.act-time {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.44);
  font-variant-numeric: tabular-nums;
}

.edited-mark-badge {
  font-size: 11px;
  color: rgba(250, 173, 20, 0.82);
  background: rgba(250, 173, 20, 0.1);
  border: 1px solid rgba(250, 173, 20, 0.22);
  padding: 0 6px;
  border-radius: 4px;
  line-height: 18px;
  font-variant-numeric: tabular-nums;
}

.deleted-comment-placeholder {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-style: italic;
  color: rgba(255, 255, 255, 0.36);
  background: rgba(255, 255, 255, 0.025);
  border: 1px dashed rgba(255, 255, 255, 0.1);
  padding: 4px 10px;
  border-radius: 5px;
}

.deleted-time-sep {
  font-style: normal;
  color: rgba(255, 255, 255, 0.3);
  font-variant-numeric: tabular-nums;
}

.comment-op-btn.danger-op:hover {
  color: #ff7875;
  background: rgba(255, 77, 79, 0.12);
}

.reply-count-pill {
  font-size: 11px;
  color: #69b1ff;
  background: rgba(24, 144, 255, 0.12);
  padding: 0 6px;
  border-radius: 10px;
  line-height: 18px;
}

.comment-hover-ops {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.comment-op-btn {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.48);
  padding: 0 6px;
  height: 22px;
}
.comment-op-btn:hover {
  color: #69b1ff;
  background: rgba(24, 144, 255, 0.1);
}

.thread-children-wrap.level-2-wrap {
  margin-top: 2px;
  padding-left: 13px;
}

.level-3-wrap {
  margin-top: 2px;
  padding-left: 19px;
}

.reply-branch-item {
  position: relative;
  padding: 8px 0 2px 20px;
}

.reply-branch-item.level-3-item {
  padding: 6px 0 2px 18px;
}

.branch-connector {
  position: absolute;
  left: 0;
  top: 0;
  width: 15px;
  height: 20px;
  border-left: 2px solid rgba(255, 255, 255, 0.14);
  border-bottom: 2px solid rgba(255, 255, 255, 0.14);
  border-bottom-left-radius: 10px;
  transition: border-color 0.15s;
}

.branch-connector.sub-connector {
  width: 13px;
  height: 18px;
  border-left-width: 1.5px;
  border-bottom-width: 1.5px;
  border-bottom-left-radius: 8px;
  border-color: rgba(255, 255, 255, 0.12);
}

.branch-vertical-pass {
  position: absolute;
  left: 0;
  top: 12px;
  bottom: 0;
  width: 2px;
  background: rgba(255, 255, 255, 0.14);
}

.branch-vertical-pass.sub-vertical-pass {
  width: 1.5px;
  background: rgba(255, 255, 255, 0.12);
}

.reply-branch-item.is-last-branch > .branch-vertical-pass {
  display: none;
}

.reply-branch-item:hover > .branch-connector,
.branch-connector.is-active {
  border-color: rgba(64, 169, 255, 0.65);
}

.l2-node-wrap {
  width: 100%;
}

.reply-inner {
  display: flex;
  gap: 8px;
  align-items: stretch;
  padding: 6px 10px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.025);
  border: 1px solid rgba(255, 255, 255, 0.055);
  transition: border-color 0.15s, background 0.15s;
}

.reply-inner.l3-inner {
  padding: 5px 9px;
  background: rgba(255, 255, 255, 0.018);
  border-color: rgba(255, 255, 255, 0.045);
}

.reply-branch-item:hover > .l2-node-wrap > .reply-inner,
.reply-branch-item.level-3-item:hover > .reply-inner {
  background: rgba(255, 255, 255, 0.045);
  border-color: rgba(64, 169, 255, 0.25);
}

.reply-avatar {
  flex-shrink: 0;
  margin-top: 2px;
}

.reply-body-col {
  flex: 1;
  min-width: 0;
}

.reply-content {
  font-size: 12.5px !important;
  line-height: 1.6 !important;
}

.toggle-replies-btn {
  border: none;
  background: transparent;
  color: #69b1ff;
  font-size: 12px;
  cursor: pointer;
  padding: 2px 6px;
  border-radius: 4px;
}
.toggle-replies-btn:hover {
  background: rgba(24, 144, 255, 0.12);
}

.inline-reply-box {
  padding: 8px 10px;
  border-radius: 6px;
  background: rgba(24, 144, 255, 0.05);
  border: 1px solid rgba(24, 144, 255, 0.3);
}

.inline-reply-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.65);
  margin-bottom: 6px;
}

.reply-target-name { color: #69b1ff; }
.cancel-reply-btn { font-size: 11.5px; color: rgba(255, 255, 255, 0.5); padding: 0 4px; height: 20px; }
.inline-reply-actions { margin-top: 8px; display: flex; align-items: center; justify-content: space-between; }
.reply-hint { font-size: 11.5px; color: rgba(255, 255, 255, 0.4); }

/* 历史变更行 */
.act-dot-col { width: 28px; display: flex; justify-content: center; padding-top: 7px; flex-shrink: 0; }
.act-dot { width: 7px; height: 7px; border-radius: 50%; background: #40a9ff; }
.act-dot.dot-created { background: #52c41a; }
.act-dot.dot-attr { background: rgba(255, 255, 255, 0.32); }
.act-user-muted { font-size: 12px; font-weight: 500; color: rgba(255, 255, 255, 0.72); }
.history-summary { display: flex; align-items: center; flex-wrap: wrap; gap: 5px; font-size: 12px; color: rgba(255, 255, 255, 0.56); line-height: 1.6; }
.mini-tag { margin: 0; font-size: 11px; line-height: 17px; padding: 0 5px; }
.attr-diff-text { color: rgba(255, 255, 255, 0.65); }
.history-note { margin-top: 4px; padding: 4px 10px; border-left: 2px solid rgba(255, 255, 255, 0.14); font-size: 12px; color: rgba(255, 255, 255, 0.58); white-space: pre-wrap; }

.comment-markdown-body { font-size: 13px; line-height: 1.7; color: rgba(255, 255, 255, 0.86); word-break: break-word; }
.comment-markdown-body :deep(h1),
.comment-markdown-body :deep(h2),
.comment-markdown-body :deep(h3),
.comment-markdown-body :deep(h4) { font-size: 13.5px; font-weight: 600; color: #fff; margin: 10px 0 4px; }
.comment-markdown-body :deep(p) { margin: 0 0 6px; }
.comment-markdown-body :deep(p:last-child) { margin-bottom: 0; }
.comment-markdown-body :deep(ul),
.comment-markdown-body :deep(ol) { padding-left: 1.4em; margin: 4px 0 8px; }
.comment-markdown-body :deep(code) { background: rgba(255, 255, 255, 0.08); padding: 1px 5px; border-radius: 4px; font-size: 12px; font-family: SFMono-Regular, Consolas, Menlo, monospace; }
.comment-markdown-body :deep(pre) { background: rgba(0, 0, 0, 0.35); padding: 8px 10px; border-radius: 6px; overflow-x: auto; }
.comment-markdown-body.is-collapsed { max-height: 165px; overflow: hidden; mask-image: linear-gradient(180deg, #000 68%, transparent); }
.expand-toggle-link { margin-top: 6px; font-size: 12px; color: #40a9ff; cursor: pointer; display: inline-block; }
.edit-box-actions { margin-top: 8px; display: flex; justify-content: flex-end; }
.empty-activity { text-align: center; padding: 36px 0; font-size: 12.5px; color: rgba(255, 255, 255, 0.35); }
</style>
