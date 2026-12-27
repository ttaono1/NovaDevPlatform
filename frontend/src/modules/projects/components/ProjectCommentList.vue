<script setup lang="ts">
/**
 * 项目域专属轻量 @提及 评论组件（仅用于 milestone / pulse / risk）
 */
import { onMounted, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { SendOutlined } from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { projectWorkspaceApi } from '@/modules/projects/api/projectApi'

const props = defineProps<{
  projectId: string
  entityType: 'milestone' | 'pulse' | 'risk'
  entityId: string
  users: Array<{ id: string; username: string; full_name?: string | null }>
  disabled?: boolean
}>()

const loading = ref(false)
const submitting = ref(false)
const comments = ref<any[]>([])
const content = ref('')
const mentionedIds = ref<string[]>([])

async function load() {
  if (!props.projectId || !props.entityId) return
  loading.value = true
  try {
    comments.value = await projectWorkspaceApi.listComments(props.projectId, props.entityType, props.entityId)
  } catch {
    comments.value = []
  } finally {
    loading.value = false
  }
}

async function handleSubmit() {
  if (!content.value.trim()) return
  submitting.value = true
  try {
    const created = await projectWorkspaceApi.createComment(props.projectId, {
      entity_type: props.entityType,
      entity_id: props.entityId,
      content: content.value.trim(),
      mentioned_user_ids: mentionedIds.value,
    })
    comments.value.push(created)
    content.value = ''
    mentionedIds.value = []
    message.success('评论已发布')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '发布评论失败')
  } finally {
    submitting.value = false
  }
}

watch(() => [props.projectId, props.entityId], load)
onMounted(load)
</script>

<template>
  <div class="comment-box">
    <a-spin :spinning="loading">
      <div v-if="!comments.length" class="empty-tip">暂无评论，欢迎发起讨论或 @提醒同事</div>
      <div v-else class="comment-list">
        <div v-for="c in comments" :key="c.id" class="comment-item">
          <div class="comment-header">
            <span class="author-name">{{ c.author?.full_name || c.author?.username || '成员' }}</span>
            <span class="comment-time">{{ c.created_at ? dayjs(c.created_at).format('MM-DD HH:mm') : '' }}</span>
          </div>
          <div class="comment-content">{{ c.content }}</div>
        </div>
      </div>
    </a-spin>

    <div v-if="!disabled" class="comment-editor">
      <a-select
        v-model:value="mentionedIds"
        mode="multiple"
        size="small"
        allow-clear
        placeholder="@提及同事（同步站内信与飞书私聊通知）"
        style="width: 100%; margin-bottom: 8px"
        option-filter-prop="label"
      >
        <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
          {{ u.full_name || u.username }} ({{ u.username }})
        </a-select-option>
      </a-select>
      <div class="editor-row">
        <a-textarea
          v-model:value="content"
          :auto-size="{ minRows: 2, maxRows: 4 }"
          placeholder="输入评论内容..."
          @keydown.ctrl.enter="handleSubmit"
        />
        <a-button type="primary" :loading="submitting" @click="handleSubmit">
          <template #icon><SendOutlined /></template>
          发送
        </a-button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.comment-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.empty-tip {
  color: rgba(255, 255, 255, 0.42);
  font-size: 12px;
  text-align: center;
  padding: 12px 0;
}
.comment-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 260px;
  overflow-y: auto;
}
.comment-item {
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid #303030;
  border-radius: 8px;
  padding: 8px 10px;
}
.comment-header {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  margin-bottom: 4px;
}
.author-name {
  font-weight: 600;
  color: rgba(255, 255, 255, 0.88);
}
.comment-time {
  color: rgba(255, 255, 255, 0.45);
}
.comment-content {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.82);
  white-space: pre-wrap;
  word-break: break-word;
}
.editor-row {
  display: flex;
  gap: 8px;
  align-items: flex-end;
}
</style>
