<template>
  <div class="defect-detail-page" v-if="defect">
    <!-- 头部 -->
    <div class="detail-header">
      <div class="header-left">
        <a-button type="text" @click="handleBack">
          <ArrowLeftOutlined /> 返回
        </a-button>
        <a-divider type="vertical" />
        <h2 class="title">
          <span v-if="defect.defect_num" class="defect-num-prefix">{{ defect.defect_num }}</span>
          {{ defect.title }}
        </h2>
      </div>
      <div class="header-right">
        <a-tag :color="getStateColor(defect.status)" class="status-tag">{{ defect.status }}</a-tag>
        <a-tag :color="getSeverityColor(defect.severity)">{{ defect.severity }}</a-tag>
        <a-space>
          <a-button type="primary" ghost @click="aiPanelOpen = true"><RobotOutlined /> AI 分析</a-button>
          <DispatchToClaudeButton
            :entity-type="'defect'"
            :entity-ids="[defect.id]"
            :entity-title="defect.title"
          />
          <a-button @click="editDrawerVisible = true"><EditOutlined /> 编辑</a-button>
          <a-popconfirm 
            v-if="userStore.userInfo?.is_superuser || (defect.reporter_id && defect.reporter_id === userStore.userInfo?.id) || (defect.reporter?.id && defect.reporter?.id === userStore.userInfo?.id)"
            title="确定彻底删除此缺陷？" 
            @confirm="handleDelete"
          >
            <a-button danger><DeleteOutlined /> 删除</a-button>
          </a-popconfirm>
        </a-space>
      </div>
    </div>

    <div class="detail-body">
      <!-- 左侧主内容 -->
      <div class="main-panel">
        <a-tabs>
          <a-tab-pane key="info" tab="基本信息">
            <div class="info-block">
              <div class="desc-section">
                <h4>缺陷描述</h4>
                <div class="section-content rich-content read-only markdown-body" v-html="renderMarkdown(defect.description) || '暂无描述'" @click="handleImageClick"></div>
              </div>
              <a-divider />
              <div class="desc-section" v-if="defect.root_cause">
                <h4>问题原因</h4>
                <div class="desc-content">{{ defect.root_cause }}</div>
              </div>
              <div class="desc-section" v-if="defect.fix_suggestion">
                <h4>修复方法及测试建议</h4>
                <div class="desc-content">{{ defect.fix_suggestion }}</div>
              </div>
              <div class="desc-section" v-if="defect.commit_records">
                <h4>代码提交记录</h4>
                <div class="desc-content">{{ defect.commit_records }}</div>
              </div>

              <a-divider v-if="defect.attachment_details && defect.attachment_details.length > 0" />
              <div class="desc-section" v-if="defect.attachment_details && defect.attachment_details.length > 0">
                <h4>附件</h4>
                <div class="attachment-grid">
                  <div v-for="att in defect.attachment_details" :key="att.url" class="attachment-card">
                    <template v-if="att.exists === false">
                      <div class="attachment-thumbnail missing">
                        <FileExclamationOutlined style="font-size: 32px; color: #ff4d4f" />
                      </div>
                      <div class="attachment-info">
                        <div class="attachment-name" :title="att.name">{{ att.name }}</div>
                        <div class="missing-tag">已丢失</div>
                      </div>
                    </template>

                    <template v-else-if="isValidImage(att.url)">
                      <div class="attachment-thumbnail" @click="handleImagePreview(att)">
                        <img :src="getFullUrl(att.url)" class="thumbnail-img-preview" />
                      </div>
                      <div class="attachment-info">
                        <div class="attachment-name" :title="att.name">{{ att.name }}</div>
                        <div class="action-links">
                          <a @click="handleImagePreview(att)" class="mini-action-link">查看</a>
                          <a @click="handleDownload(getFullUrl(att.url), att.name)" class="mini-download-link">下载</a>
                        </div>
                      </div>
                    </template>

                    <template v-else-if="isVideo(att.url) || isVideo(att.name)">
                      <div class="attachment-thumbnail" @click="handleVideoPreview(att)">
                        <PlaySquareOutlined style="font-size: 36px; color: #1890ff" />
                      </div>
                      <div class="attachment-info">
                        <div class="attachment-name" :title="att.name">{{ att.name }}</div>
                        <div class="action-links">
                          <a @click="handleVideoPreview(att)" class="mini-action-link">查看</a>
                          <a @click="handleDownload(getFullUrl(att.url), att.name)" class="mini-download-link">下载</a>
                        </div>
                      </div>
                    </template>

                    <template v-else>
                      <div class="attachment-thumbnail">
                        <FileFilled style="font-size: 32px; color: #8c8c8c" />
                      </div>
                      <div class="attachment-info">
                        <div class="attachment-name" :title="att.name">{{ att.name }}</div>
                        <a @click="handleDownload(getFullUrl(att.url), att.name)" class="mini-download-link">下载</a>
                      </div>
                    </template>
                  </div>
                </div>
              </div>
            </div>
          </a-tab-pane>

          <a-tab-pane key="history" tab="流转历史">
            <a-timeline class="history-timeline">
              <a-timeline-item
                v-for="h in defect.histories"
                :key="h.id"
                :color="h.from_status ? 'blue' : 'green'"
              >
                <div class="timeline-content">
                  <div class="timeline-action">
                    <span class="operator">{{ h.operator?.full_name || h.operator?.username || '系统' }}</span>
                    <template v-if="h.from_status">
                      将状态从 <a-tag>{{ h.from_status }}</a-tag> 变更为 <a-tag color="blue">{{ h.to_status }}</a-tag>
                    </template>
                    <template v-else>
                      创建了此缺陷，初始状态 <a-tag color="green">{{ h.to_status }}</a-tag>
                    </template>
                  </div>
                  <div class="timeline-comment" v-if="h.comment">{{ h.comment }}</div>
                  <div class="timeline-time">{{ new Date(h.created_at).toLocaleString('zh-CN') }}</div>
                </div>
              </a-timeline-item>
            </a-timeline>
          </a-tab-pane>
          <a-tab-pane key="comments">
            <template #tab>
              <span>
                <MessageOutlined />
                交流备注 ({{ comments.length }})
              </span>
            </template>
            <div class="lark-comments-section">
              <!-- 评论列表 -->
              <div class="lark-comments-list">
                <template v-if="comments.length > 0">
                  <div v-for="c in comments" :key="c.id" class="lark-comment-item">
                    <!-- 左侧头像 -->
                    <div class="lark-avatar-col">
                      <a-avatar :size="36" :style="{ backgroundColor: getAvatarColor(c.user?.full_name || c.user?.username || 'U'), fontSize: '15px', fontWeight: 600 }">
                        {{ (c.user?.full_name || c.user?.username || 'U')[0].toUpperCase() }}
                      </a-avatar>
                    </div>
                    <!-- 右侧内容区 -->
                    <div class="lark-content-col">
                      <div class="lark-comment-meta">
                        <span class="lark-user-name">{{ c.user?.full_name || c.user?.username }}</span>
                        <span class="lark-comment-time" :title="new Date(c.created_at).toLocaleString('zh-CN')">
                          {{ formatCommentTime(c.created_at) }}
                        </span>
                      </div>
                      
                      <template v-if="editingCommentId === c.id">
                        <div class="comment-edit-box">
                          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
                            <span style="font-size: 13px; color: rgba(255,255,255,0.45);">修改备注</span>

                          </div>
                          <div class="editor-wrap" style="position: relative;">
                            <MentionEditor
                              v-model:content="editingCommentContent"
                              :users="mentionUsers"
                            />
                          </div>

                          <div class="edit-box-actions" style="margin-top: 12px; text-align: right;">
                            <a-space>
                              <a-button size="small" @click="cancelEditComment">取消</a-button>
                              <a-button type="primary" size="small" :loading="updatingComment" @click="handleUpdateComment(c.id)">保存</a-button>
                            </a-space>
                          </div>
                        </div>
                      </template>
                      <template v-else>
                        <div 
                          class="lark-comment-body rich-content" 
                          :class="{ 'is-collapsed': !expandedComments[c.id] && isCommentLong(c.content) }" 
                          v-html="formatCommentContent(c.content)" 
                          @click="handleImageClick"
                        ></div>
                        <div v-if="isCommentLong(c.content)" class="lark-expand-toggle" @click="toggleCommentExpand(c.id)">
                          {{ expandedComments[c.id] ? '收起 ∧' : '展开 ∨' }}
                        </div>
                      </template>

                      <!-- 悬浮操作栏 -->
                      <div v-if="(c.user_id === userStore.userInfo?.id || c.user?.id === userStore.userInfo?.id) && editingCommentId !== c.id" class="lark-comment-actions">
                        <a-tooltip title="编辑">
                          <a-button type="text" size="small" @click="startEditComment(c)">
                            <EditOutlined />
                          </a-button>
                        </a-tooltip>
                      </div>
                    </div>
                  </div>
                </template>
                <a-empty v-else description="暂无交流备注" :image-style="{ height: '60px' }" />
              </div>

              <!-- 底部固定评论输入栏 -->
              <div class="lark-composer">
                <div class="lark-composer-inner">

                  <div class="lark-editor-wrap">
                    <MentionEditor
                      :key="editorKey"
                      v-model:content="newCommentContent"
                      :users="mentionUsers"
                      :editorKey="editorKey"
                      placeholder="发表您的见解或记录排查思路... 输入 @ 可提及成员"
                    />
                  </div>
                  <div class="lark-composer-footer">
                    <span class="lark-composer-hint">支持粘贴图片、富文本</span>
                    <a-button type="primary" size="small" :loading="postingComment" @click="handlePostComment" :disabled="!newCommentContent || newCommentContent === '<p><br></p>'">
                      <SendOutlined /> 发送
                    </a-button>
                  </div>
                </div>
              </div>
            </div>
          </a-tab-pane>
        </a-tabs>
      </div>

      <!-- 右侧元信息面板 -->
      <div class="meta-panel">
        <div class="meta-card">
          <h4 class="meta-title">流转状态</h4>
          <div class="status-actions">
            <template v-for="rule in availableTransitions" :key="rule.id">
              <a-button size="small" @click="doTransition(rule.to_state)" class="transition-btn">
                → {{ rule.to_state }}
              </a-button>
            </template>
            <a-empty v-if="availableTransitions.length === 0" description="没有可用的流转操作" :image-size="40" />
          </div>
        </div>

        <div class="meta-card">
          <h4 class="meta-title">基本属性</h4>
          <div class="meta-grid">
            <div class="meta-item">
              <span class="meta-label">责任人</span>
              <span>{{ defect.assignees?.map(u => u.full_name || u.username).join(', ') || '-' }}</span>
            </div>
            <div class="meta-item">
              <span class="meta-label">测试人员</span>
              <span>{{ defect.testers?.map(u => u.full_name || u.username).join(', ') || '-' }}</span>
            </div>
            <div class="meta-item">
              <span class="meta-label">开发人员</span>
              <span>{{ defect.developers?.map(u => u.full_name || u.username).join(', ') || '-' }}</span>
            </div>
            <div class="meta-item">
              <span class="meta-label">报告人</span>
              <span>{{ defect.reporter?.full_name || defect.reporter?.username || '-' }}</span>
            </div>
            <div class="meta-item">
              <span class="meta-label">项目经理</span>
              <span>{{ defect.project_managers?.map(u => u.full_name || u.username).join(', ') || '-' }}</span>
            </div>
            <div class="meta-item">
              <span class="meta-label">产品经理</span>
              <span>{{ defect.product_managers?.map(u => u.full_name || u.username).join(', ') || '-' }}</span>
            </div>
            <div class="meta-item">
              <span class="meta-label">影响版本</span>
              <span>{{ defect.affected_version?.version_number || '-' }}</span>
            </div>
            <div class="meta-item">
              <span class="meta-label">修复版本</span>
              <span>{{ defect.fix_version?.version_number || '-' }}</span>
            </div>
            <div class="meta-item">
              <span class="meta-label">功能模块</span>
              <span>{{ defect.module?.parent?.name ? `${defect.module.parent.name}-${defect.module.name}` : defect.module?.name || '-' }}</span>
            </div>
            <!-- 动态渲染自定义字段 -->
            <template v-if="customFieldConfigs.length > 0">
              <div v-for="field in customFieldConfigs" :key="field.id" class="meta-item">
                <span class="meta-label">{{ field.field_name }}</span>
                <span v-if="field.field_type === 'multi_select' && Array.isArray(defect.custom_data?.[field.field_key])">
                  {{ defect.custom_data[field.field_key].join(', ') || '-' }}
                </span>
                <span v-else>
                  {{ defect.custom_data?.[field.field_key] || '-' }}
                </span>
              </div>
            </template>
            <div class="meta-item">
              <span class="meta-label">创建时间</span>
              <span>{{ new Date(defect.created_at).toLocaleString('zh-CN') }}</span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 流转备注弹窗 -->
    <a-modal
      v-model:open="transitionModalVisible"
      :title="`确认将状态变更为「${targetStatus}」`"
      @ok="confirmTransition"
      :confirm-loading="transitioning"
      width="600px"
    >
      <a-form layout="vertical">
        <!-- 处理中 -> 已完成 必填项 -->
        <div v-if="defect?.status === '处理中' && targetStatus === '已完成'" style="margin-bottom: 20px; border-bottom: 1px dashed rgba(255,255,255,0.09); padding-bottom: 15px;">
          <div style="margin-bottom: 16px; font-weight: 500; color: #faad14;">
            ⚠️ 状态流转为「已完成」时，须补充填写缺陷解决信息：
          </div>
          <a-form-item label="问题原因" required :validate-status="rootCauseError ? 'error' : ''" :help="rootCauseError">
            <a-textarea v-model:value="transitionRootCause" :rows="2" placeholder="请输入导致缺陷的根本原因" />
          </a-form-item>
          <a-form-item label="修复方法及测试建议" required :validate-status="fixSuggestionError ? 'error' : ''" :help="fixSuggestionError">
            <a-textarea v-model:value="transitionFixSuggestion" :rows="2" placeholder="请输入具体修复方案以及测试建议关注点" />
          </a-form-item>
          <a-form-item label="代码提交记录" required :validate-status="commitRecordsError ? 'error' : ''" :help="commitRecordsError">
            <a-textarea v-model:value="transitionCommitRecords" :rows="2" placeholder="请输入关联的 Git 提交号 (commit hash) 或说明" />
          </a-form-item>
        </div>

        <a-form-item label="备注说明">
          <a-textarea v-model:value="transitionComment" :rows="3" placeholder="可选，填写变更原因" />
        </a-form-item>
        <a-form-item label="是否通知">
          <a-checkbox v-model:checked="transitionNotify">发送通知给新责任人</a-checkbox>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 编辑抽屉 -->
    <a-drawer v-model:open="editDrawerVisible" title="编辑缺陷" width="700">
      <DefectForm v-if="editDrawerVisible" :projects="projects" :project-id="defect.project_id" :initial-data="defect"
        @submit="handleEditSubmit" @cancel="editDrawerVisible = false" />
    </a-drawer>

    <!-- 图片预览弹窗 (详情页专用) -->
    <a-modal
      v-model:open="imageVisible"
      :title="null"
      :footer="null"
      :width="isFullScreen ? '100%' : '1200px'"
      :style="isFullScreen ? { top: 0, margin: 0, padding: 0, maxWidth: '100%' } : {}"
      :body-style="isFullScreen ? { padding: 0 } : {}"
      destroyOnClose
      @cancel="handleImageClose"
    >
      <div 
        class="custom-zoom-container"
        :class="{ 'is-fullscreen': isFullScreen }"
        @wheel.prevent="handleWheel"
      >
        <img 
          v-if="imagePreviewUrl" 
          :src="imagePreviewUrl" 
          class="zoomable-image"
          :style="{ 
            transform: `translate(${translateX}px, ${translateY}px) scale(${zoomScale}) rotate(${rotation}deg)`,
            cursor: isDraggingImage ? 'grabbing' : 'grab'
          }"
          @mousedown.prevent="handleMouseDown"
        />
        <!-- 悬浮控制条 -->
        <div class="zoom-controls">
          <a-space>
            <a-button type="text" @click="zoomIn" title="放大">
              <ZoomInOutlined />
            </a-button>
            <a-button type="text" @click="zoomOut" title="缩小">
              <ZoomOutOutlined />
            </a-button>
            <a-button type="text" @click="rotateLeft" title="逆时针旋转">
              <RotateLeftOutlined />
            </a-button>
            <a-button type="text" @click="rotateRight" title="顺时针旋转">
              <RotateRightOutlined />
            </a-button>
            <span class="zoom-percent">{{ Math.round(zoomScale * 100) }}%</span>
            <a-button type="text" @click="resetZoom" title="重置">
              <UndoOutlined />
            </a-button>
            <a-button type="text" @click="toggleFullScreen" :title="isFullScreen ? '退出全屏' : '全屏'">
              <FullscreenExitOutlined v-if="isFullScreen" style="color: rgba(255,255,255,0.85);" />
              <FullscreenOutlined v-else style="color: rgba(255,255,255,0.85);" />
            </a-button>
          </a-space>
        </div>
      </div>
    </a-modal>

    <!-- 视频预览弹窗 (详情页专用) -->
    <a-modal
      v-model:open="videoVisible"
      :title="videoTitle"
      :footer="null"
      width="1200px"
      centered
      destroyOnClose
      @cancel="handleVideoClose"
    >
      <div style="text-align: center; background: #000; border-radius: 4px; overflow: hidden; display: flex; align-items: center; justify-content: center;">
        <video 
          v-if="videoUrl" 
          :src="videoUrl" 
          controls 
          autoplay 
          style="max-width: 100%; max-height: 65vh; display: block;"
        ></video>
      </div>
    </a-modal>

    <a-drawer
      v-model:open="aiPanelOpen"
      title="缺陷 AI 分析助手"
      :width="540"
      destroy-on-close
    >
      <EntityAiPanel
        v-if="aiPanelOpen && defect"
        entity-type="defect"
        :entity-id="defect.id"
        :entity-title="defect.title"
        :project-id="defect.project_id"
        @draft-executed="fetchDefect"
        @close-requested="aiPanelOpen = false"
      />
    </a-drawer>
  </div>

  <div v-else-if="loading" class="loading-state">
    <a-spin size="large" />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { message } from 'ant-design-vue'
import { 
  ArrowLeftOutlined, 
  EditOutlined, 
  FileFilled, 
  MessageOutlined, 
  FileExclamationOutlined,
  PlaySquareOutlined,
  DeleteOutlined,
  ZoomInOutlined,
  ZoomOutOutlined,
  RotateLeftOutlined,
  RotateRightOutlined,
  UndoOutlined,
  FullscreenOutlined,
  FullscreenExitOutlined,
  SendOutlined,
  RobotOutlined
} from '@ant-design/icons-vue'
import { defectApi, defectConfigApi, type Defect, type DefectState, type DefectSeverity, type DefectWorkflowRule, type DefectComment, type DefectFieldConfig } from '@/api/defectApi'
import { useUserStore } from '@/stores/user'
import MentionEditor from '@/components/MentionEditor.vue'
import type { MentionUser } from '@/components/MentionEditor.vue'
import DefectForm from './components/DefectForm.vue'
import EntityAiPanel from '@/components/ai/EntityAiPanel.vue'
import DispatchToClaudeButton from '@/components/ai/DispatchToClaudeButton.vue'
import { marked } from 'marked'
import { projectApi, userApi } from '@/api'

const aiPanelOpen = ref(false)
const projects = ref<any[]>([])
const users = ref<any[]>([])



async function fetchProjects() {
  try {
    const res = await projectApi.list()
    projects.value = res as any[]
  } catch (e) {
    console.error('获取项目列表失败', e)
  }
}

async function fetchUsers() {
  try {
    const res = await userApi.list()
    users.value = res as any[]
  } catch (e) {
    console.error('获取人员列表失败', e)
  }
}

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

function handleBack() {
  if (window.history.state && window.history.state.back) {
    router.back()
  } else {
    router.push('/defects')
  }
}

const defect = ref<Defect | null>(null)
const states = ref<DefectState[]>([])
const workflowRules = ref<DefectWorkflowRule[]>([])
const severities = ref<DefectSeverity[]>([])
const customFieldConfigs = ref<DefectFieldConfig[]>([])
const loading = ref(true)

const editDrawerVisible = ref(false)
const transitionModalVisible = ref(false)
const transitioning = ref(false)
const targetStatus = ref('')
const transitionComment = ref('')
const transitionNotify = ref(true)

// 状态流转“处理中” -> “已完成”所需字段
const transitionRootCause = ref('')
const transitionFixSuggestion = ref('')
const transitionCommitRecords = ref('')
const rootCauseError = ref('')
const fixSuggestionError = ref('')
const commitRecordsError = ref('')

// 交流备注相关
const comments = ref<DefectComment[]>([])
const newCommentContent = ref('')
const postingComment = ref(false)
const editorKey = ref(0)
const editingCommentId = ref<string | null>(null)
const editingCommentContent = ref('')
const updatingComment = ref(false)

// 评论编辑器的 @提及用户列表
const mentionUsers = computed<MentionUser[]>(() => {
  return users.value.map(u => ({
    id: u.id,
    value: u.full_name || u.username,
    username: u.username,
  }))
})

// 图片预览增强：支持放大、缩小、旋转、重置以及鼠标拖拽小手移动
const imageVisible = ref(false)
const imagePreviewUrl = ref('')
const imageTitle = ref('')

const zoomScale = ref(1.0)
const rotation = ref(0)
const translateX = ref(0)
const translateY = ref(0)
const isDraggingImage = ref(false)
let dragStartX = 0
let dragStartY = 0

function handleImagePreview(att: any) {
  imagePreviewUrl.value = getFullUrl(att.url)
  imageTitle.value = att.name
  imageVisible.value = true
}

function handleImageClose() {
  imagePreviewUrl.value = ''
  imageVisible.value = false
  resetZoom()
}

function handleWheel(e: WheelEvent) {
  const zoomStep = 0.1
  if (e.deltaY < 0) {
    zoomScale.value = Math.min(zoomScale.value + zoomStep, 5)
  } else {
    zoomScale.value = Math.max(zoomScale.value - zoomStep, 0.1)
  }
}

function zoomIn() {
  zoomScale.value = Math.min(zoomScale.value + 0.2, 5)
}

function zoomOut() {
  zoomScale.value = Math.max(zoomScale.value - 0.2, 0.1)
}

function rotateLeft() {
  rotation.value = (rotation.value - 90) % 360
}

function rotateRight() {
  rotation.value = (rotation.value + 90) % 360
}

const isFullScreen = ref(false)
function toggleFullScreen() {
  isFullScreen.value = !isFullScreen.value
}

function resetZoom() {
  zoomScale.value = 1.0
  rotation.value = 0
  translateX.value = 0
  translateY.value = 0
  isFullScreen.value = false
}

function formatCommentContent(content: string) {
  if (!content) return ''
  // 经典、全浏览器兼容、高安全防邮箱/HTML干扰的 @ 提及渲染引擎（规避 Safari 等浏览器对 JS 负向断言语法报错崩溃的兼容性缺陷）
  return content.replace(
    /(^|[^a-zA-Z0-9._\-])@([\u4e00-\u9fa5a-zA-Z0-9_\-]+)/g,
    '$1<span class="mention-tag">@$2</span>'
  )
}

// 飞书风格：长评论折叠展开
const expandedComments = ref<Record<string, boolean>>({})

function isCommentLong(content: string) {
  if (!content) return false
  // 超过 300 字符 或 超过 6 行 则视为长评论
  const textLen = content.replace(/<[^>]+>/g, '').length
  const lineCount = (content.match(/<\/p>|<br\s*\/?>|<\/li>|<\/h[1-6]>/gi) || []).length
  return textLen > 300 || lineCount > 6
}

function toggleCommentExpand(commentId: string) {
  expandedComments.value[commentId] = !expandedComments.value[commentId]
}

// 飞书风格：根据用户名生成头像颜色
const avatarColors = [
  '#1890ff', '#52c41a', '#faad14', '#f5222d', '#722ed1',
  '#13c2c2', '#eb2f96', '#fa541c', '#2f54eb', '#a0d911'
]
function getAvatarColor(name: string) {
  let hash = 0
  for (let i = 0; i < name.length; i++) {
    hash = name.charCodeAt(i) + ((hash << 5) - hash)
  }
  return avatarColors[Math.abs(hash) % avatarColors.length]
}



function handleMouseDown(e: MouseEvent) {
  if (e.button !== 0) return
  isDraggingImage.value = true
  dragStartX = e.clientX - translateX.value
  dragStartY = e.clientY - translateY.value
  window.addEventListener('mousemove', handleMouseMove)
  window.addEventListener('mouseup', handleMouseUp)
}

function handleMouseMove(e: MouseEvent) {
  if (!isDraggingImage.value) return
  translateX.value = e.clientX - dragStartX
  translateY.value = e.clientY - dragStartY
}

function handleMouseUp() {
  isDraggingImage.value = false
  window.removeEventListener('mousemove', handleMouseMove)
  window.removeEventListener('mouseup', handleMouseUp)
}

// 视频预览相关
const videoVisible = ref(false)
const videoUrl = ref('')
const videoTitle = ref('')

function handleVideoPreview(att: any) {
  videoUrl.value = getFullUrl(att.url)
  videoTitle.value = att.name
  videoVisible.value = true
}

function handleVideoClose() {
  videoUrl.value = ''
  videoVisible.value = false
}

async function handleDownload(url: string, filename: string) {
  try {
    // 核心优化：去除 Host 信息，使用同源相对路径进行请求，彻底规避浏览器跨域限制导致的下载变预览问题
    const relativeUrl = url.replace(/^https?:\/\/[^\/]+/, '')
    const response = await fetch(relativeUrl)
    if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`)
    const blob = await response.blob()
    const blobUrl = window.URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = blobUrl
    link.download = filename || 'download'
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    window.URL.revokeObjectURL(blobUrl)
  } catch (error) {
    console.error('Blob download failed, fallback to direct open:', error)
    // 降级退路：在新窗口中打开以供用户手动右键保存
    window.open(url, '_blank')
  }
}

function isValidImage(url: string) {
  return isImage(url)
}

function renderMarkdown(content: string = '') {
  if (!content) return ''
  // 1. 预处理：将 </p> 替换为换行符，确保 Markdown 符号能够回到行首进行解析
  const cleanContent = content.replace(/<p>/g, '').replace(/<\/p>/g, '\n').trim()
  // 2. 执行解析
  const rawHtml = marked.parse(cleanContent) as string
  // 3. 后处理：剔除 HTML 标签之间的物理换行符，防止在 white-space: pre-wrap 模式下产生双倍空行
  return rawHtml.replace(/>\n+</g, '><')
}

function handleImageClick(e: MouseEvent) {
  const target = e.target as HTMLElement
  if (target.tagName === 'IMG') {
    imagePreviewUrl.value = (target as HTMLImageElement).src
    imageTitle.value = '图片预览'
    imageVisible.value = true
  }
}


const getSeverityColor = (sevName: string) => {
  const sev = severities.value.find(s => s.name === sevName)
  return sev ? sev.color : 'default'
}

function getStateColor(name: string) {
  return states.value.find(s => s.name === name)?.color || '#1890ff'
}

function isImage(url: string) {
  return /\.(jpg|jpeg|png|gif|webp)$/i.test(url)
}

function isVideo(url: string) {
  return /\.(mp4|webm|ogg|mov|dt|qt)$/i.test(url)
}

function getFullUrl(url: string) {
  if (!url) return ''
  if (url.startsWith('http')) return url
  const cleanUrl = url.startsWith('/') ? url : `/${url}`
  // 生产环境中，/media 路径由 Nginx 反向代理到后端，使用相对路径即可
  // 开发环境中，Vite dev server 已配置代理，相对路径同样有效
  // 不再拼接 VITE_API_TARGET（可能是本地内网IP，云端无法访问）
  return cleanUrl
}


function formatCommentTime(timeStr: string) {
  if (!timeStr) return ''
  const date = new Date(timeStr)
  const now = new Date()
  const diffMs = now.getTime() - date.getTime()
  
  const y = date.getFullYear()
  const m = String(date.getMonth() + 1).padStart(2, '0')
  const d = String(date.getDate()).padStart(2, '0')
  const hr = String(date.getHours()).padStart(2, '0')
  const min = String(date.getMinutes()).padStart(2, '0')
  const fullDateTime = `${y}-${m}-${d} ${hr}:${min}`
  
  if (diffMs < 0) {
    return `刚刚 (${fullDateTime})`
  }
  
  const diffSec = Math.floor(diffMs / 1000)
  const diffMin = Math.floor(diffSec / 60)
  const diffHr = Math.floor(diffMin / 60)
  const diffDay = Math.floor(diffHr / 24)
  
  if (diffSec < 60) {
    return `刚刚 (${fullDateTime})`
  } else if (diffMin < 60) {
    return `${diffMin}分钟前 (${fullDateTime})`
  } else if (diffHr < 24) {
    return `${diffHr}小时前 (${fullDateTime})`
  } else if (diffDay < 30) {
    return `${diffDay}天前 (${fullDateTime})`
  } else {
    return fullDateTime
  }
}


const availableTransitions = computed(() => {
  if (!defect.value) return []
  const currentStatus = defect.value.status
  const isSuperUser = userStore.userInfo?.is_superuser || false
  const userGroupCodes = (userStore.userInfo?.groups || []).map((g: any) => g.group_code as string)

  return workflowRules.value.filter(r => {
    if (r.from_state !== currentStatus) return false
    if (isSuperUser) return true
    if (!r.allowed_group_codes || r.allowed_group_codes.length === 0) return true
    return r.allowed_group_codes.some(code => userGroupCodes.includes(code))
  })
})

function doTransition(toState: string) {
  targetStatus.value = toState
  transitionComment.value = ''
  
  if (defect.value?.status === '处理中' && toState === '已完成') {
    transitionRootCause.value = defect.value.root_cause || ''
    transitionFixSuggestion.value = defect.value.fix_suggestion || ''
    transitionCommitRecords.value = defect.value.commit_records || ''
    rootCauseError.value = ''
    fixSuggestionError.value = ''
    commitRecordsError.value = ''
  }
  
  transitionModalVisible.value = true
}

async function confirmTransition() {
  if (!defect.value) return
  
  // 处理中 -> 已完成 的字段校验与提交
  if (defect.value.status === '处理中' && targetStatus.value === '已完成') {
    let hasError = false
    if (!transitionRootCause.value.trim()) {
      rootCauseError.value = '问题原因不能为空'
      hasError = true
    } else {
      rootCauseError.value = ''
    }
    
    if (!transitionFixSuggestion.value.trim()) {
      fixSuggestionError.value = '修复方法及测试建议不能为空'
      hasError = true
    } else {
      fixSuggestionError.value = ''
    }
    
    if (!transitionCommitRecords.value.trim()) {
      commitRecordsError.value = '代码提交记录不能为空'
      hasError = true
    } else {
      commitRecordsError.value = ''
    }
    
    if (hasError) return

    // 先保存缺陷解决信息
    transitioning.value = true
    try {
      await defectApi.update(defect.value.id, {
        root_cause: transitionRootCause.value,
        fix_suggestion: transitionFixSuggestion.value,
        commit_records: transitionCommitRecords.value
      })
    } catch (e: any) {
      message.error('保存解决信息失败: ' + (e.message || e))
      transitioning.value = false
      return
    }
  }

  transitioning.value = true
  try {
    await defectApi.transitionStatus(
      defect.value.id,
      targetStatus.value,
      transitionComment.value || undefined,
      transitionNotify.value
    )
    message.success(`状态已变更为「${targetStatus.value}」`)
    transitionModalVisible.value = false
    await fetchDefect()
  } catch (e: any) {
    message.error(e.response?.data?.detail || e.message)
  } finally {
    transitioning.value = false
  }
}

async function fetchDefect() {
  const id = route.params.id as string
  loading.value = true
  try {
    const res = await defectApi.get(id)
    defect.value = res as any as Defect
    document.title = `${defect.value.defect_num || ''} ${defect.value.title} - ${import.meta.env.VITE_APP_NAME || 'NovaDev'}`
    await fetchComments(defect.value.id)
  } finally {
    loading.value = false
  }
}

async function fetchComments(id: string) {
  try {
    comments.value = await defectApi.getComments(id) || []
  } catch (e) {
    console.error('Failed to fetch comments', e)
    comments.value = []
  }
}

async function handlePostComment() {
  if (!newCommentContent.value || newCommentContent.value === '<p><br></p>') return
  
  postingComment.value = true
  try {
    await defectApi.createComment(defect.value!.id, newCommentContent.value)
    message.success('备注发表成功')
    newCommentContent.value = ''
    editorKey.value += 1 // 强制清空富文本编辑器
    await fetchComments(defect.value!.id)
  } catch (e: any) {
    message.error(e.response?.data?.detail || '备注发表失败')
  } finally {
    postingComment.value = false
  }
}

function startEditComment(comment: DefectComment) {
  editingCommentId.value = comment.id
  editingCommentContent.value = comment.content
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
    const updated = await defectApi.updateComment(defect.value!.id, commentId, editingCommentContent.value)
    message.success('备注修改成功')
    const idx = comments.value.findIndex(c => c.id === commentId)
    if (idx !== -1) {
      comments.value[idx] = updated
    }
    cancelEditComment()
  } catch (e: any) {
    message.error(e.response?.data?.detail || '备注修改失败')
  } finally {
    updatingComment.value = false
  }
}

async function handleEditSubmit(data: any) {
  if (!defect.value) return
  try {
    await defectApi.update(defect.value.id, data)
    message.success('更新成功')
    editDrawerVisible.value = false
    fetchDefect()
  } catch (e: any) {
    message.error(e.message)
  }
}

async function handleDelete() {
  if (!defect.value) return
  try {
    await defectApi.delete(defect.value.id)
    message.success('删除成功')
    router.push({ name: 'defect-list', query: { project_id: defect.value.project_id } })
  } catch (e: any) {
    message.error('删除失败: ' + (e.response?.data?.detail || e.message))
  }
}

onMounted(async () => {
  await fetchDefect()
  const [statesRes, rulesRes, sevRes, fieldsRes] = await Promise.all([
    defectConfigApi.getStates(),
    defectConfigApi.getWorkflowRules(),
    defectConfigApi.getSeverities(),
    defectConfigApi.getFields(),
  ])
  states.value = statesRes as any as DefectState[]
  workflowRules.value = rulesRes as any as DefectWorkflowRule[]
  severities.value = sevRes as any as DefectSeverity[]
  customFieldConfigs.value = fieldsRes as any as DefectFieldConfig[]
  
  // 获取项目列表以使编辑缺陷弹窗正确显示项目名称
  fetchProjects()
  // 获取系统人员列表以支持快捷@功能
  fetchUsers()
})
</script>

<style>
/* 终极全局提权：彻底抹平详情页内所有 Markdown 标题的视觉体积 */
.defect-detail-page .section-content.markdown-body h1,
.defect-detail-page .section-content.markdown-body h2,
.defect-detail-page .section-content.markdown-body h3,
.defect-detail-page .section-content.markdown-body h4 {
  font-size: 14px !important;
  color: #fff !important;
  font-weight: 700 !important;
  margin-top: 12px !important;
  margin-bottom: 6px !important;
  padding: 0 !important;
  border: none !important;
  text-decoration: underline !important;
  text-decoration-color: rgba(255,255,255,0.3) !important;
  text-underline-offset: 4px !important;
  line-height: 1.6 !important;
  display: block !important;
}

.defect-detail-page .section-content.markdown-body h1:first-child,
.defect-detail-page .section-content.markdown-body h2:first-child {
  margin-top: 0 !important;
}

.defect-detail-page .section-content.markdown-body p {
  margin-top: 0 !important;
  margin-bottom: 0 !important;
  font-size: 14px !important;
  line-height: inherit !important;
}

.defect-detail-page .section-content.markdown-body ul,
.defect-detail-page .section-content.markdown-body ol {
  padding-left: 1.25em !important;
  margin-top: 4px !important;
  margin-bottom: 8px !important;
}

.defect-detail-page .section-content.markdown-body li {
  margin-bottom: 2px !important;
  line-height: 1.6 !important;
}

/* 全局 @ 成员提及加粗蓝色高亮样式 (飞书风格，避开 Vue Scoped 样式隔离) */
.mention-tag {
  display: inline !important;
  background: transparent !important;
  color: #1890ff !important;
  font-weight: 700 !important;
  padding: 0 !important;
  border-radius: 0 !important;
  margin: 0 1px !important;
  border: none !important;
  font-size: 1em !important;
  transition: color 0.15s ease !important;
  cursor: default !important;
  user-select: text !important;
  text-decoration: none !important;
}

.mention-tag:hover {
  color: #40a9ff !important;
  text-decoration: none !important;
}

/* 全局富文本/Markdown插入图片默认展示为等比例缩略图，点击可放大 */
.rich-content img,
.markdown-body img {
  max-width: 300px !important;
  max-height: 200px !important;
  width: auto !important;
  height: auto !important;
  object-fit: contain !important;
  display: block !important;
  margin: 12px 0 !important;
  cursor: zoom-in !important;
  border-radius: 6px !important;
  transition: transform 0.25s ease, box-shadow 0.25s ease !important;
}

.rich-content img:hover,
.markdown-body img:hover {
  transform: scale(1.01) !important;
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.3) !important;
}
</style>

<style scoped>
.defect-detail-page {
  display: flex;
  flex-direction: column;
  height: 100%;
  gap: 0;
  min-width: 0;
  max-width: 100%;
  overflow: hidden;
}

.detail-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  padding: 0 0 16px;
  border-bottom: 1px solid rgba(255,255,255,0.08);
  flex-shrink: 0;
  min-width: 0;
  max-width: 100%;
}

.header-left {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  flex: 1;
  min-width: 0;
  padding-top: 4px;
  padding-right: 32px; /* 增加右侧间距，防止标题文本和右侧标签/按钮过于拥挤 */
}

.header-left :deep(.ant-divider-vertical) {
  height: 16px;
  margin-top: 8px;
  background: rgba(255, 255, 255, 0.15);
}

.title {
  margin: 0;
  color: #fff;
  font-size: 16px;
  font-weight: 600;
  white-space: normal;
  word-break: break-all;
  line-height: 1.5;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}

.defect-num-prefix {
  color: #1890ff;
  background: rgba(24, 144, 255, 0.1);
  border: 1px solid rgba(24, 144, 255, 0.25);
  padding: 1px 6px;
  border-radius: 4px;
  margin-right: 8px;
  font-family: SFMono-Regular, Consolas, "Liberation Mono", Menlo, Courier, monospace;
  font-size: 14px;
  font-weight: bold;
}

.header-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
  padding-top: 4px;
}

.status-tag {
  font-size: 13px;
  padding: 4px 10px;
}

.detail-body {
  display: flex;
  gap: 20px;
  flex: 1;
  overflow: hidden;
  padding-top: 16px;
  min-width: 0;
  max-width: 100%;
}

.main-panel {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  min-width: 0;
  max-width: 100%;
}

/* Tabs full height layout */
.main-panel :deep(.ant-tabs) {
  display: flex;
  flex-direction: column;
  height: 100%;
  overflow: hidden;
}
.main-panel :deep(.ant-tabs-nav) {
  margin-bottom: 8px;
  flex-shrink: 0;
}
.main-panel :deep(.ant-tabs-content-holder) {
  flex: 1;
  min-height: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
.main-panel :deep(.ant-tabs-content) {
  flex: 1;
  min-height: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
.main-panel :deep(.ant-tabs-tabpane) {
  height: 100%;
  min-height: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

.meta-panel {
  width: 280px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow-y: auto;
}

.meta-card {
  background: rgba(255,255,255,0.04);
  border-radius: 8px;
  padding: 14px;
}

.meta-title {
  color: #8c8c8c;
  font-size: 12px;
  margin: 0 0 12px;
  text-transform: uppercase;
  letter-spacing: 1px;
}

.meta-grid {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.meta-item {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  font-size: 13px;
  gap: 12px;
}

.meta-label {
  color: #8c8c8c;
  flex-shrink: 0;
  white-space: nowrap;
}

.meta-item > span:last-child {
  text-align: right;
  word-break: break-all;
}

.status-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.transition-btn {
  border-color: #40a9ff;
  color: #40a9ff;
}

.transition-btn:hover {
  background: rgba(64, 169, 255, 0.1);
}

.info-block {
  padding: 8px;
  height: 100%;
  overflow-y: auto;
  overflow-x: hidden;
}

.desc-section {
  margin-bottom: 16px;
  min-width: 0;
  max-width: 100%;
}

.desc-section h4 {
  color: #8c8c8c;
  font-size: 12px;
  margin-bottom: 8px;
  text-transform: uppercase;
}

.desc-content {
  color: rgba(255,255,255,0.85);
  white-space: pre-wrap;
  word-break: break-all;
  line-height: 1.8;
  background: rgba(255, 255, 255, 0.02);
  padding: 8px 12px;
  border-radius: 4px;
}

.history-timeline {
  padding: 16px;
  height: 100%;
  overflow-y: auto;
}

.timeline-content {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.timeline-action {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.operator {
  font-weight: 600;
  color: #40a9ff;
}

.timeline-comment {
  color: #8c8c8c;
  font-style: italic;
  font-size: 12px;
}

.timeline-time {
  font-size: 11px;
  color: #595959;
}

.loading-state {
  display: flex;
  justify-content: center;
  align-items: center;
  height: 300px;
}

.attachment-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  padding: 8px 0;
}

.attachment-card {
  width: 120px;
  height: 160px;
  border: 1px solid #303030;
  border-radius: 8px;
  background: #1d1d1d;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  transition: all 0.3s;
}

.attachment-card:hover {
  border-color: #1890ff;
  box-shadow: 0 4px 12px rgba(0,0,0,0.5);
}

.attachment-thumbnail {
  height: 100px;
  background: #262626;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  position: relative;
  overflow: hidden;
}

.attachment-thumbnail :deep(.ant-image) {
  width: 100%;
  height: 100%;
}

.attachment-thumbnail :deep(.ant-image-img) {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.thumbnail-img-preview {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.attachment-thumbnail.missing {
  background: rgba(255, 77, 79, 0.05);
  cursor: default;
}

/* 高端自定义图片变焦与小手拖动样式 */
.custom-zoom-container {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 40px;
  background: #000;
  border-radius: 8px;
  min-height: 400px;
  max-height: 80vh;
  overflow: hidden;
  transition: all 0.2s ease-out;
}

.custom-zoom-container.is-fullscreen {
  min-height: 100vh !important;
  max-height: 100vh !important;
  border-radius: 0 !important;
  padding: 20px !important;
}

.zoomable-image {
  max-width: 100%;
  max-height: 60vh;
  object-fit: contain;
  transition: transform 0.1s ease;
  user-select: none;
}

.custom-zoom-container.is-fullscreen .zoomable-image {
  max-height: 92vh !important;
  max-width: 100vw !important;
}

.zoom-controls {
  position: absolute;
  bottom: 16px;
  background: rgba(0, 0, 0, 0.75);
  border-radius: 20px;
  padding: 4px 16px;
  backdrop-filter: blur(4px);
  border: 1px solid rgba(255, 255, 255, 0.15);
  z-index: 100;
}

.zoom-controls :deep(.ant-btn) {
  color: rgba(255, 255, 255, 0.85);
}

.zoom-controls :deep(.ant-btn:hover) {
  color: #1890ff;
}

.zoom-percent {
  color: rgba(255, 255, 255, 0.85);
  font-size: 13px;
  margin: 0 4px;
}

.attachment-info {
  flex: 1;
  padding: 8px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  background: #141414;
}

.attachment-name {
  font-size: 12px;
  color: #d9d9d9;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.missing-tag {
  font-size: 11px;
  color: #ff4d4f;
}

.mini-download-link, .mini-action-link {
  font-size: 11px;
  color: #1890ff;
}

.action-links {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.mini-action-link:hover, .mini-download-link:hover {
  color: #40a9ff;
}

/* 自定义字段展示样式 */
.custom-fields-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
  gap: 16px;
  margin-top: 8px;
}

.custom-field-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.field-label {
  font-size: 12px;
  color: #8c8c8c;
}

.field-value {
  color: rgba(255, 255, 255, 0.85);
  font-size: 14px;
  white-space: pre-wrap;
  word-break: break-all;
}

/* Rich Content Styles */
.section-content {
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid #303030;
  border-radius: 6px;
  padding: 12px 16px;
  color: #d9d9d9;
  min-height: 48px;
  font-size: 14px;
  line-height: 1.6;
  /* white-space: pre-wrap; 移除此行，防止与 Markdown 生成的 HTML 标签冲突导致多余换行 */
  word-break: break-all;
  min-width: 0;
  max-width: 100%;
  overflow: hidden;
  
  &.read-only {
    user-select: text;
    white-space: pre-wrap; /* 仅在纯文本模式下保留换行 */
  }
  
  &.rich-content {
    white-space: pre-wrap; /* 恢复换行支持，确保没被解析的行也能正确换行 */
    :deep(*:not(.mention-tag)) {
      background-color: transparent !important;
      color: inherit !important;
    }
    :deep(img) {
      max-width: 100% !important;
      height: auto !important;
      display: block;
      margin: 8px 0;
      cursor: zoom-in;
    }
    :deep(a) { color: #177ddc; }
    :deep(code) { background: #262626; padding: 2px 4px; border-radius: 3px; }
    :deep(pre) { background: #262626; border: 1px solid #434343; padding: 8px; overflow-x: auto; }
    
    /* 列表基础样式 */
    :deep(ul), :deep(ol) { padding-left: 20px; margin-bottom: 4px; }
  }
}

/* Image Preview Modal */
.image-preview-modal {
  :deep(.ant-modal-content) {
    background-color: transparent;
    box-shadow: none;
    padding: 0;
  }
  :deep(.ant-modal-body) {
    padding: 0;
  }
  :deep(.ant-modal-close) {
    color: #fff;
    background: rgba(0, 0, 0, 0.4);
    border-radius: 50%;
    margin: -10px;
    &:hover { background: rgba(0, 0, 0, 0.6); }
  }
}
/* Comments Section Styles */
.comments-section {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  padding: 8px 8px 16px 8px;
  overflow: hidden;
}

.comments-list {
  flex: 1;
  overflow-y: auto;
  padding-right: 8px;
}

.comment-edit-box {
  background: #1d1d1d;
  border: 1px solid #303030;
  border-radius: 8px;
  overflow: visible !important;
  padding: 12px;
  margin-top: 8px;
  
  :deep(.ql-toolbar) {
    background: #262626;
    border: none;
    border-bottom: 1px solid #303030;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
  }
  :deep(.ql-container) {
    background: #141414;
    border: none;
    min-height: 100px;
    color: #d9d9d9;
  }
  :deep(.ql-editor img) {
    max-width: 280px !important;
    max-height: 180px !important;
    width: auto !important;
    height: auto !important;
    object-fit: contain !important;
    display: inline-block !important;
    border-radius: 4px;
    cursor: zoom-in;
  }
  :deep(.ql-stroke) { stroke: #d9d9d9 !important; }
  :deep(.ql-fill) { fill: #d9d9d9 !important; }
  :deep(.ql-picker) { color: #d9d9d9 !important; }
}

/* ============================== */
/* 飞书风格评论区 Lark-style      */
/* ============================== */
.lark-comments-section {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  overflow: hidden;
}

.lark-comments-list {
  flex: 1;
  overflow-y: auto;
  padding: 16px 16px 8px 16px;
  scrollbar-width: thin;
  scrollbar-color: rgba(255,255,255,0.08) transparent;
}

.lark-comment-item {
  display: flex;
  gap: 12px;
  padding: 16px 0;
  border-bottom: 1px solid rgba(255,255,255,0.06);
  position: relative;
  
  &:last-child {
    border-bottom: none;
  }
  
  &:hover .lark-comment-actions {
    opacity: 1;
  }
}

.lark-avatar-col {
  flex-shrink: 0;
  padding-top: 2px;
}

.lark-content-col {
  flex: 1;
  min-width: 0;
  position: relative;
}

.lark-comment-meta {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 6px;
}

.lark-user-name {
  font-weight: 600;
  color: rgba(255,255,255,0.92);
  font-size: 14px;
}

.lark-comment-time {
  font-size: 12px;
  color: rgba(255,255,255,0.35);
  transition: color 0.2s;
  
  &:hover {
    color: #1890ff;
    cursor: help;
  }
}

.lark-comment-body {
  color: rgba(255,255,255,0.82);
  font-size: 14px;
  line-height: 1.7;
  word-break: break-word;
  max-width: 100%;
  overflow: hidden;
}

.lark-comment-body :deep(img) {
  max-width: 480px !important;
  max-height: 320px !important;
  width: auto !important;
  height: auto !important;
  object-fit: contain !important;
  display: inline-block !important;
  border-radius: 6px;
  border: 1px solid #303030;
  cursor: zoom-in;
  margin: 6px 4px 6px 0;
  transition: transform 0.2s, box-shadow 0.2s;
}

.lark-comment-body :deep(img:hover) {
  transform: scale(1.02);
  box-shadow: 0 4px 12px rgba(24, 144, 255, 0.2);
}

.lark-comment-body :deep(table) {
  border-collapse: collapse;
  width: 100%;
  max-width: 100%;
  table-layout: fixed;
  margin: 8px 0;
  font-size: 13px;
  overflow: hidden;
}

.lark-comment-body :deep(table th),
.lark-comment-body :deep(table td) {
  border: 1px solid #434343;
  padding: 6px 8px;
  color: #d9d9d9;
  word-break: break-word;
  overflow: hidden;
  text-overflow: ellipsis;
}

.lark-comment-body :deep(table th) {
  background: #262626;
  color: #fff;
}

.lark-comment-body :deep(a) {
  color: #177ddc;
}

.lark-comment-body :deep(code) {
  background: #262626;
  padding: 2px 4px;
  border-radius: 3px;
  font-size: 13px;
}

.lark-comment-body :deep(pre) {
  background: #262626;
  border: 1px solid #434343;
  padding: 8px;
  overflow-x: auto;
  border-radius: 4px;
}

.lark-comment-body :deep(ul),
.lark-comment-body :deep(ol) {
  padding-left: 20px;
  margin-bottom: 4px;
}

.lark-comment-body.is-collapsed {
  max-height: 180px;
  overflow: hidden;
  position: relative;
}

.lark-comment-body.is-collapsed::after {
  content: '';
  position: absolute;
  bottom: 0;
  left: 0;
  right: 0;
  height: 48px;
  background: linear-gradient(transparent, #141414);
  pointer-events: none;
}

.lark-expand-toggle {
  font-size: 13px;
  color: #1890ff;
  cursor: pointer;
  margin-top: 4px;
  user-select: none;
  transition: color 0.2s;
}

.lark-expand-toggle:hover {
  color: #40a9ff;
}

.lark-comment-actions {
  position: absolute;
  top: 14px;
  right: 0;
  opacity: 0;
  transition: opacity 0.2s;
}

.lark-comment-actions :deep(.ant-btn) {
  color: rgba(255,255,255,0.45);
}

.lark-comment-actions :deep(.ant-btn:hover) {
  color: #1890ff;
  background: rgba(24, 144, 255, 0.08);
}

/* @ 提及标签 */
.lark-comment-body :deep(.mention-tag),
.comment-content :deep(.mention-tag) {
  background: rgba(24, 144, 255, 0.15);
  color: #1890ff;
  padding: 1px 6px;
  border-radius: 4px;
  font-weight: 500;
  font-size: 13px;
}

/* 底部固定评论输入栏 */
.lark-composer {
  flex-shrink: 0;
  border-top: 1px solid rgba(255,255,255,0.08);
  background: #1a1a1a;
  padding: 12px 16px;
}

.lark-composer-inner {
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 8px;
  overflow: hidden;
}

.lark-composer-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 12px;
  border-bottom: 1px solid rgba(255,255,255,0.06);
}

.lark-editor-wrap :deep(.ql-toolbar) {
  background: #262626;
  border: none;
  border-bottom: 1px solid #303030;
  padding: 4px 8px;
}

.lark-editor-wrap :deep(.ql-container) {
  background: #141414;
  border: none !important;
  min-height: 80px !important;
  max-height: 200px !important;
  overflow-y: auto !important;
  color: #d9d9d9;
}

.lark-editor-wrap :deep(.ql-editor) {
  min-height: 60px;
  max-height: 200px !important;
  overflow-y: auto !important;
  padding: 8px 12px;
}

.lark-editor-wrap :deep(.ql-editor img) {
  max-width: 200px !important;
  max-height: 150px !important;
  width: auto !important;
  height: auto !important;
  object-fit: contain !important;
  display: inline-block !important;
  border-radius: 4px !important;
  border: 1px solid #434343 !important;
  margin: 4px 2px !important;
  cursor: zoom-in !important;
}

.lark-editor-wrap :deep(.ql-stroke) {
  stroke: #d9d9d9 !important;
}

.lark-editor-wrap :deep(.ql-fill) {
  fill: #d9d9d9 !important;
}

.lark-editor-wrap :deep(.ql-picker) {
  color: #d9d9d9 !important;
}

.lark-composer-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 12px;
  border-top: 1px solid rgba(255,255,255,0.06);
}

.lark-composer-hint {
  font-size: 12px;
  color: rgba(255,255,255,0.25);
}

</style>

