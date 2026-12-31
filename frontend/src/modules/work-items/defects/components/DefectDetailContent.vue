<template>
  <div
    class="defect-detail-core"
    :class="{ 'is-drawer': mode === 'drawer', 'is-page': mode === 'page' }"
    @paste="handleGlobalAttachmentPaste"
  >
    <template v-if="displayDefect">
      <!-- ==================== 第 1 层：44px 导航与全局操作条 ==================== -->
      <div class="top-nav-bar">
        <div class="nav-left">
          <a-button v-if="mode === 'page'" type="text" size="small" @click="emit('back')">
            <ArrowLeftOutlined /> 返回
          </a-button>

          <div v-else class="drawer-pager">
            <a-tooltip title="上一条 (K)">
              <a-button type="text" size="small" :disabled="!canPrev" @click="emit('prev')">
                <LeftOutlined />
              </a-button>
            </a-tooltip>
            <span v-if="indexLabel" class="pager-index">{{ indexLabel }}</span>
            <a-tooltip title="下一条 (J)">
              <a-button type="text" size="small" :disabled="!canNext" @click="emit('next')">
                <RightOutlined />
              </a-button>
            </a-tooltip>
          </div>

          <a-divider type="vertical" class="nav-divider" />

          <a-tooltip title="点击复制缺陷编号">
            <span v-if="displayDefect.defect_num" class="defect-num-badge" @click="copyDefectNum">
              {{ displayDefect.defect_num }}
              <CopyOutlined class="copy-mini-icon" />
            </span>
          </a-tooltip>

          <a-tooltip title="复制 [编号] 标题 + 直达链接">
            <a-button type="text" size="small" class="nav-ghost-btn" @click="copyDefectSummary">
              <ShareAltOutlined /> 复制摘要
            </a-button>
          </a-tooltip>
        </div>

        <div class="nav-right">
          <!-- 高对比度青蓝色 AI 分析按钮（修复暗底黑字不可见） -->
          <button
            v-if="aiPlatformEnabled"
            type="button"
            class="ai-nav-btn"
            :class="{ active: rightTab === 'ai' }"
            @click="rightTab = rightTab === 'ai' ? 'props' : 'ai'"
          >
            <RobotOutlined /> AI 分析
          </button>

          <DispatchToClaudeButton
            v-if="aiPlatformEnabled && displayDefect.id"
            entity-type="defect"
            :entity-ids="[displayDefect.id]"
            :entity-title="displayDefect.title"
            size="small"
          />

          <a-tooltip v-if="mode === 'drawer'" title="在新页面全屏打开">
            <a-button type="text" size="small" class="nav-icon-btn" @click="emit('open-fullscreen', displayDefect.id)">
              <ExpandOutlined />
            </a-button>
          </a-tooltip>

          <a-dropdown placement="bottomRight" :trigger="['click']">
            <a-button type="text" size="small" class="nav-icon-btn">
              <EllipsisOutlined />
            </a-button>
            <template #overlay>
              <a-menu>
                <a-menu-item v-if="canEdit" key="edit" @click="editDrawerVisible = true">
                  <EditOutlined /> 完整表单编辑
                </a-menu-item>
                <a-menu-item key="notify" @click="handleManualNotify">
                  <BellOutlined /> 提醒当前责任人
                </a-menu-item>
                <a-menu-item v-if="canCreateRegressionCase" key="to-case" @click="handleCreateRegressionCase">
                  <FileAddOutlined /> 沉淀为回归用例
                </a-menu-item>
                <a-menu-divider v-if="canDelete" />
                <a-menu-item v-if="canDelete" key="delete" danger @click="confirmDeleteDefect">
                  <DeleteOutlined /> 删除缺陷
                </a-menu-item>
              </a-menu>
            </template>
          </a-dropdown>

          <a-tooltip v-if="mode === 'drawer'" title="关闭 (Esc)">
            <a-button type="text" size="small" class="nav-icon-btn" @click="emit('close')">
              <CloseOutlined />
            </a-button>
          </a-tooltip>
        </div>
      </div>

      <!-- ==================== 第 2 层：大标题 + 左对齐一体化状态流转动作条 ==================== -->
      <div class="title-transition-bar">
        <div class="title-row">
          <template v-if="editingTitle">
            <a-input
              ref="titleInputRef"
              v-model:value="titleDraft"
              size="middle"
              @pressEnter="saveInlineTitle"
              @blur="saveInlineTitle"
              @keydown.esc.stop="editingTitle = false"
            />
          </template>
          <div v-else class="title-display" :class="{ 'is-readonly': !canEdit }" :title="canEdit ? '点击就地编辑标题' : ''" @click="canEdit && startInlineTitle()">
            <span class="title-text">{{ displayDefect.title }}</span>
            <EditOutlined v-if="canEdit" class="title-edit-hint" />
          </div>
        </div>

        <!-- 状态流转紧贴当前状态，视觉动线集中，一眼就知道可操作！ -->
        <div class="status-action-strip">
          <!-- 当前状态下拉（无编辑权时仅展示只读状态） -->
          <a-dropdown v-if="canEdit && availableTransitions.length > 0" :trigger="['click']" placement="bottomLeft">
            <button
              type="button"
              class="current-status-dropdown"
              :style="{ borderColor: getStateColor(displayDefect.status), backgroundColor: hexToAlpha(getStateColor(displayDefect.status), 0.18) }"
            >
              <span class="status-dot" :style="{ backgroundColor: getStateColor(displayDefect.status) }" />
              <span>{{ displayDefect.status }}</span>
              <DownOutlined class="status-caret" />
            </button>
            <template #overlay>
              <a-menu>
                <a-menu-item
                  v-for="rule in availableTransitions"
                  :key="rule.id"
                  @click="openTransitionModal(rule.to_state)"
                >
                  <span class="menu-status-opt">
                    <span class="status-dot" :style="{ backgroundColor: getStateColor(rule.to_state) }" />
                    流转至「{{ rule.to_state }}」
                  </span>
                </a-menu-item>
              </a-menu>
            </template>
          </a-dropdown>
          <a-tag v-else :color="getStateColor(displayDefect.status)" class="status-static-tag">
            {{ displayDefect.status }}
          </a-tag>

          <!-- 紧邻当前状态的高亮快捷流转主按钮（最多 2 个 + 更多▾） -->
          <template v-if="canEdit && availableTransitions.length > 0">
            <span class="flow-arrow-sep">→</span>
            <button
              v-for="(rule, idx) in primaryTransitions"
              :key="rule.id"
              type="button"
              class="transition-action-btn"
              :class="idx === 0 ? 'is-primary' : 'is-secondary'"
              @click="openTransitionModal(rule.to_state)"
            >
              <CheckOutlined v-if="idx === 0" />
              {{ rule.to_state }}
            </button>

            <a-dropdown v-if="overflowTransitions.length > 0" :trigger="['click']" placement="bottomLeft">
              <button type="button" class="transition-action-btn is-secondary">
                更多 <DownOutlined style="font-size: 10px" />
              </button>
              <template #overlay>
                <a-menu>
                  <a-menu-item
                    v-for="rule in overflowTransitions"
                    :key="rule.id"
                    @click="openTransitionModal(rule.to_state)"
                  >
                    → {{ rule.to_state }}
                  </a-menu-item>
                </a-menu>
              </template>
            </a-dropdown>
          </template>

          <span class="strip-divider" />

          <a-tag :color="getSeverityColor(displayDefect.severity)" class="severity-pill">
            {{ displayDefect.severity }}
          </a-tag>
          <span v-if="overdueDays > 0" class="overdue-pill">
            已逾期 {{ overdueDays }} 天
          </span>

          <!-- 顶部醒目展示当前责任人（无编辑权时仅只读展示） -->
          <span class="strip-divider" />
          <a-popover v-if="canEdit" v-model:open="headerAssigneePopover" trigger="click" placement="bottomLeft">
            <template #content>
              <div style="width: 240px; display: flex; flex-direction: column; gap: 8px">
                <a-select
                  v-model:value="headerAssigneeDraft"
                  mode="multiple"
                  size="small"
                  show-search
                  option-filter-prop="label"
                  placeholder="选择责任人"
                  style="width: 100%"
                >
                  <a-select-option v-for="u in usersList" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                    {{ u.full_name || u.username }}
                  </a-select-option>
                </a-select>
                <div style="display: flex; justify-content: space-between; align-items: center">
                  <a-button
                    v-if="userStore.userInfo?.id && !headerAssigneeDraft.includes(userStore.userInfo.id)"
                    type="link"
                    size="small"
                    style="padding: 0"
                    @click="quickAssignHeaderToMe"
                  >
                    分配给我
                  </a-button>
                  <span v-else />
                  <a-space :size="6">
                    <a-button size="small" @click="headerAssigneePopover = false">取消</a-button>
                    <a-button type="primary" size="small" :loading="savingField === 'assignee_ids'" @click="saveHeaderAssignees">确定</a-button>
                  </a-space>
                </div>
              </div>
            </template>
            <button type="button" class="header-assignee-chip" title="点击快速修改责任人" @click="openHeaderAssigneePopover">
              <UserOutlined class="assignee-chip-icon" />
              <span class="assignee-chip-label">责任人：</span>
              <span class="assignee-chip-names">{{ assigneeNamesDisplay }}</span>
            </button>
          </a-popover>
          <span v-else class="header-assignee-chip is-readonly">
            <UserOutlined class="assignee-chip-icon" />
            <span class="assignee-chip-label">责任人：</span>
            <span class="assignee-chip-names">{{ assigneeNamesDisplay }}</span>
          </span>

          <a-button
            v-if="knowledgeEnabled && displayDefect?.id"
            size="small"
            style="margin-left: auto"
            :loading="capturingWiki"
            @click="handleCapturePostmortemToWiki"
          >
            📝 沉淀排障文档
          </a-button>
        </div>
      </div>

      <!-- ==================== 主体左右分栏 ==================== -->
      <div class="detail-split-body">
        <!-- 左侧：可滚主内容 + 拖拽上传热区 + 底部常驻固定评论栏（Sticky Footer Dock） -->
        <div
          class="left-column-shell"
          :class="{ 'is-drag-over': isDraggingFiles }"
          @dragenter.prevent="handleFileDragEnter"
          @dragover.prevent
          @dragleave.prevent="handleFileDragLeave"
          @drop.prevent="handleFileDrop"
        >
          <!-- 拖入文件时的全局半透明释放提示遮罩 -->
          <div v-if="isDraggingFiles" class="drag-drop-overlay">
            <div class="drag-drop-box">
              <UploadOutlined style="font-size: 28px; color: #40a9ff" />
              <div class="drag-drop-title">松开鼠标上传为缺陷附件</div>
              <div class="drag-drop-sub">支持图片、视频与文档，最多 10 个附件</div>
            </div>
          </div>

          <div class="left-main-scroll">
            <!-- 1. 缺陷描述（只读图文保护看图，点编辑挂所见即所得 Quill：缩略图 + 双击放大 + 点击拖拽调整图片大小） -->
            <section class="content-block desc-block">
              <div class="block-head">
                <span class="block-title">缺陷描述</span>
                <a-space v-if="editingDesc" :size="6">
                  <span class="hint-micro">粘贴截图自动缩略 · 双击放大 · 单击图片可拖拽调大小</span>
                  <a-button size="small" @click="cancelInlineDesc">取消</a-button>
                  <a-button type="primary" size="small" :loading="savingDesc" @click="saveInlineDesc">保存</a-button>
                </a-space>
                <a-button v-else-if="canEdit" type="text" size="small" class="head-action-btn" @click="startInlineDesc">
                  <EditOutlined /> 编辑
                </a-button>
              </div>

              <!-- 所见即所得富文本编辑器（支持缩略图、双击放大、拖拽调整图片大小） -->
              <div
                v-if="editingDesc"
                ref="descEditorWrapRef"
                class="wysiwyg-desc-editor"
                @paste="handleDescQuillPaste"
                @click="handleEditorAreaClick"
                @dblclick="handleEditorAreaDblClick"
              >
                <QuillEditor
                  ref="descQuillRef"
                  theme="snow"
                  v-model:content="descDraft"
                  contentType="html"
                  :toolbar="descToolbarOptions"
                  placeholder="请输入缺陷描述，支持直接 Ctrl+V 粘贴截图..."
                  @ready="onDescQuillReady"
                />

                <!-- 图片选中调整大小浮层（原生兼容 Quill 2，拖拽右下角手柄等比缩放） -->
                <div
                  v-if="resizingImgBox"
                  class="img-resizer-overlay"
                  :style="{
                    top: `${resizingImgBox.top}px`,
                    left: `${resizingImgBox.left}px`,
                    width: `${resizingImgBox.width}px`,
                    height: `${resizingImgBox.height}px`,
                  }"
                >
                  <div class="resizer-toolbar" @mousedown.stop>
                    <span class="resizer-size-badge">{{ Math.round(resizingImgBox.width) }}px</span>
                    <button type="button" @click.stop="setSelectedImageWidth(220)">小</button>
                    <button type="button" @click.stop="setSelectedImageWidth(380)">中</button>
                    <button type="button" @click.stop="setSelectedImageWidth(560)">大</button>
                    <button type="button" @click.stop="setSelectedImageWidth(null)">默认</button>
                    <button type="button" title="放大预览" @click.stop="previewSelectedEditorImage">放大</button>
                  </div>
                  <span
                    class="resizer-handle-se"
                    title="按住拖拽调整图片大小"
                    @mousedown.prevent.stop="startImageResizeDrag"
                  />
                </div>
              </div>
              <div v-else-if="detailLoading && !fullDefect" class="skeleton-box">
                <a-skeleton active :paragraph="{ rows: 3 }" :title="false" />
              </div>
              <div
                v-else-if="displayDefect.description && displayDefect.description !== '<p><br></p>'"
                class="section-content rich-content read-only markdown-body"
                v-html="renderDescriptionHtml(displayDefect.description)"
                @click="handleContentClick"
                @dblclick="handleContentClick"
              />
              <div v-else-if="canEdit" class="empty-desc-cta" @click="startInlineDesc">
                <EditOutlined /> 暂无缺陷描述，点击补充复现步骤或粘贴截图...
              </div>
              <div v-else class="empty-desc-readonly">暂无缺陷描述</div>

              <!-- 轻量快捷补充条：仅具编辑权限时展示 -->
              <div v-if="canEdit" class="quick-attach-bar">
                <a-upload :show-upload-list="false" :custom-request="handleQuickAttachmentUpload" multiple>
                  <button type="button" class="micro-pill-btn" :disabled="uploadingAtt">
                    <PaperClipOutlined /> {{ uploadingAtt ? '上传中...' : '添加附件（支持拖拽 / Ctrl+V 粘贴）' }}
                  </button>
                </a-upload>
                <button
                  v-if="!shouldShowResolutionPanel"
                  type="button"
                  class="micro-pill-btn"
                  @click="forceShowResolution = true"
                >
                  <PlusOutlined /> 补充根因 / 修复记录
                </button>
              </div>
            </section>

            <!-- 2. 附件九宫格（仅有附件时才渲染；>6 个自动折叠防刷屏；支持单张预览/下载/删除） -->
            <section v-if="attachmentDetails.length > 0" class="content-block">
              <div class="block-head">
                <span class="block-title">
                  附件 <span class="count-chip">{{ attachmentDetails.length }}</span>
                  <span class="att-hint-micro">可拖入或 Ctrl+V 直接追加</span>
                </span>
                <a-space :size="4">
                  <a-button
                    v-if="attachmentDetails.length > 6"
                    type="link"
                    size="small"
                    class="att-toggle-btn"
                    @click="attachmentsExpanded = !attachmentsExpanded"
                  >
                    {{ attachmentsExpanded ? '收起附件 ∧' : `展开全部 (${attachmentDetails.length}) ∨` }}
                  </a-button>
                  <a-upload v-if="canEdit" :show-upload-list="false" :custom-request="handleQuickAttachmentUpload" multiple>
                    <a-button type="text" size="small" class="head-action-btn" :loading="uploadingAtt">
                      <UploadOutlined /> 上传
                    </a-button>
                  </a-upload>
                </a-space>
              </div>

              <div class="attachment-grid">
                <div v-for="att in visibleAttachmentDetails" :key="att.url" class="attachment-card">
                  <!-- 右上角悬浮删除按钮 -->
                  <a-popconfirm v-if="canEdit" title="确定移除该附件？" ok-text="移除" cancel-text="取消" @confirm="removeAttachmentByUrl(att.url)">
                    <button type="button" class="att-remove-btn" title="移除附件" @click.stop>
                      <CloseOutlined />
                    </button>
                  </a-popconfirm>

                  <template v-if="att.exists === false">
                    <div class="attachment-thumbnail missing">
                      <FileExclamationOutlined style="font-size: 24px; color: #ff4d4f" />
                    </div>
                    <div class="attachment-info">
                      <div class="attachment-name" :title="att.name">{{ att.name }}</div>
                      <div class="missing-tag">已丢失</div>
                    </div>
                  </template>

                  <template v-else-if="isImage(att.url) || isImage(att.name)">
                    <div class="attachment-thumbnail" @click="openImageAttachment(att.url)">
                      <img :src="getFullUrl(att.url)" loading="lazy" class="thumbnail-img-preview" />
                      <div class="thumb-hover-mask">预览</div>
                    </div>
                    <div class="attachment-info">
                      <div class="attachment-name" :title="att.name">{{ att.name }}</div>
                      <div class="action-links">
                        <a class="mini-action-link" @click="openImageAttachment(att.url)">预览</a>
                        <a class="mini-download-link" @click="handleDownload(getFullUrl(att.url), att.name)">下载</a>
                      </div>
                    </div>
                  </template>

                  <template v-else-if="isVideo(att.url) || isVideo(att.name)">
                    <div class="attachment-thumbnail" @click="mediaPreviewRef?.openVideo(getFullUrl(att.url), att.name)">
                      <PlaySquareOutlined style="font-size: 28px; color: #1890ff" />
                      <div class="thumb-hover-mask">播放</div>
                    </div>
                    <div class="attachment-info">
                      <div class="attachment-name" :title="att.name">{{ att.name }}</div>
                      <div class="action-links">
                        <a class="mini-action-link" @click="mediaPreviewRef?.openVideo(getFullUrl(att.url), att.name)">播放</a>
                        <a class="mini-download-link" @click="handleDownload(getFullUrl(att.url), att.name)">下载</a>
                      </div>
                    </div>
                  </template>

                  <template v-else>
                    <div class="attachment-thumbnail">
                      <FileFilled style="font-size: 24px; color: #8c8c8c" />
                    </div>
                    <div class="attachment-info">
                      <div class="attachment-name" :title="att.name">{{ att.name }}</div>
                      <a class="mini-download-link" @click="handleDownload(getFullUrl(att.url), att.name)">下载</a>
                    </div>
                  </template>
                </div>
              </div>

              <div
                v-if="attachmentDetails.length > 6 && !attachmentsExpanded"
                class="att-more-banner"
                @click="attachmentsExpanded = true"
              >
                还有 {{ attachmentDetails.length - 6 }} 个附件未展开，点击查看全部 ∨
              </div>
            </section>

            <!-- 3. 根因与修复记录：开发处理阶段默认直出紧凑 3 行内联输入框（0 次额外点击，失焦自动保存！） -->
            <section v-if="shouldShowResolutionPanel" class="content-block resolution-inline-block">
              <div class="block-head">
                <span class="block-title">
                  根因与修复记录
                  <span v-if="isDevWorkingStatus" class="req-hint-badge">流转「已完成」时必填</span>
                </span>
                <span v-if="savingField === 'resolution'" class="hint-micro">保存中...</span>
                <span v-else class="hint-micro">直接点击输入，失焦自动保存</span>
              </div>

              <div class="resolution-kv-grid">
                <div class="res-kv-row">
                  <span class="res-kv-label" :class="{ filled: Boolean(resolutionDraft.root_cause.trim()) }">
                    问题原因
                  </span>
                  <a-textarea
                    v-model:value="resolutionDraft.root_cause"
                    :bordered="false"
                    :disabled="!canEdit"
                    :auto-size="{ minRows: 1, maxRows: 4 }"
                    placeholder="填写导致该缺陷的根本原因..."
                    class="res-kv-input"
                    @blur="commitResolutionField('root_cause')"
                  />
                </div>
                <div class="res-kv-row">
                  <span class="res-kv-label" :class="{ filled: Boolean(resolutionDraft.fix_suggestion.trim()) }">
                    修复与建议
                  </span>
                  <a-textarea
                    v-model:value="resolutionDraft.fix_suggestion"
                    :bordered="false"
                    :disabled="!canEdit"
                    :auto-size="{ minRows: 1, maxRows: 4 }"
                    placeholder="填写修复方案及测试回归关注点..."
                    class="res-kv-input"
                    @blur="commitResolutionField('fix_suggestion')"
                  />
                </div>
                <div class="res-kv-row">
                  <span class="res-kv-label" :class="{ filled: Boolean(resolutionDraft.commit_records.trim()) }">
                    代码提交
                  </span>
                  <a-textarea
                    v-model:value="resolutionDraft.commit_records"
                    :bordered="false"
                    :disabled="!canEdit"
                    :auto-size="{ minRows: 1, maxRows: 3 }"
                    placeholder="填写关联 Git Commit SHA 或 PR 链接..."
                    class="res-kv-input code-font"
                    @blur="commitResolutionField('commit_records')"
                  />
                </div>
              </div>
            </section>

            <!-- 4. 统一动态与评论流（最新置顶 + 父子层级回复 + 引导连接线） -->
            <DefectActivityStream
              v-if="displayDefect.id"
              :defect-id="displayDefect.id"
              :comments="fullDefect?.comments || []"
              :histories="fullDefect?.histories || []"
              :mention-users="mentionUsers"
              :current-user-id="userStore.userInfo?.id"
              :is-super-user="Boolean(userStore.userInfo?.is_superuser)"
              :loading="detailLoading && !fullDefect"
              :get-state-color="getStateColor"
              @comment-created="handleCommentCreated"
              @comment-updated="handleCommentUpdated"
              @comment-deleted="handleCommentDeleted"
              @content-click="handleContentClick"
            />
          </div>

          <!-- 底部常驻悬浮评论栏（无论怎么滚动，随时一点即发评论！） -->
          <div class="sticky-composer-dock">
            <div v-if="!composerExpanded" class="composer-bar-collapsed" @click="composerExpanded = true">
              <MessageOutlined />
              <span>发表评论、记录排查进展或输入 @ 提及成员...</span>
            </div>
            <div v-else class="composer-bar-expanded">
              <MentionEditor
                :key="editorKey"
                v-model:content="newCommentContent"
                :users="mentionUsers"
                :editorKey="editorKey"
                placeholder="发表见解或排查思路... 输入 @ 提及成员，支持粘贴截图"
              />
              <div class="composer-footer">
                <span class="hint-micro">支持 @提及成员、粘贴截图</span>
                <a-space :size="6">
                  <a-button size="small" type="text" @click="composerExpanded = false">收起</a-button>
                  <a-button
                    type="primary"
                    size="small"
                    :loading="postingComment"
                    :disabled="!newCommentContent || newCommentContent === '<p><br></p>'"
                    @click="handlePostComment"
                  >
                    <SendOutlined /> 发送评论
                  </a-button>
                </a-space>
              </div>
            </div>
          </div>
        </div>

        <!-- ==================== 右侧 340px 双 Tab 栏（属性 | 🤖 AI 分析） ==================== -->
        <aside class="right-side-panel">
          <div class="side-tab-bar">
            <button
              type="button"
              class="side-tab-btn"
              :class="{ active: rightTab === 'props' }"
              @click="rightTab = 'props'"
            >
              <ProfileOutlined /> 属性
            </button>
            <button
              v-if="aiPlatformEnabled"
              type="button"
              class="side-tab-btn"
              :class="{ active: rightTab === 'ai' }"
              @click="rightTab = 'ai'"
            >
              <RobotOutlined /> AI 分析
            </button>
          </div>

          <DefectPropsSidePanel
            ref="propsPanelRef"
            v-show="rightTab === 'props'"
            :defect="displayDefect"
            :users="usersList"
            :severities="severitiesList"
            :modules="modulesList"
            :versions="projectVersions"
            :custom-fields="customFieldConfigsList"
            :project-name="projectName"
            :overdue-days="overdueDays"
            :state-color="getStateColor(displayDefect.status)"
            :get-state-color="getStateColor"
            :available-transitions="availableTransitions"
            :current-user-id="userStore.userInfo?.id"
            :saving-field="savingField"
            :can-edit="canEdit"
            @patch="handleSidePatch"
            @transition="openTransitionModal"
          />

          <div v-if="aiPlatformEnabled && rightTab === 'ai' && displayDefect.id" class="side-ai-wrap">
            <EntityAiPanel
              entity-type="defect"
              :entity-id="displayDefect.id"
              :entity-title="displayDefect.title"
              :project-id="displayDefect.project_id"
              :show-dispatch-button="false"
              embedded
              @draft-executed="handleAiDraftExecuted"
              @close-requested="rightTab = 'props'"
            />
          </div>
        </aside>
      </div>
    </template>

    <div v-else-if="detailLoading" class="loading-state">
      <a-spin size="large" />
    </div>

    <!-- 404 / 已删除 / 无权访问兜底面板（确保无关闭按钮的黑屏抽屉绝不出现） -->
    <div v-else class="not-found-fallback">
      <div class="top-nav-bar">
        <div class="nav-left">
          <a-button v-if="mode === 'page'" type="text" size="small" @click="emit('back')">
            <ArrowLeftOutlined /> 返回列表
          </a-button>
          <span v-else class="fallback-nav-title">缺陷详情</span>
        </div>
        <div class="nav-right">
          <a-button v-if="mode === 'drawer'" type="text" size="small" class="nav-icon-btn" @click="emit('close')">
            <CloseOutlined />
          </a-button>
        </div>
      </div>
      <div class="not-found-body">
        <a-empty :description="loadErrorMsg || '该缺陷不存在、已被删除或您无权访问'" />
        <a-button type="primary" style="margin-top: 12px" @click="mode === 'drawer' ? emit('close') : emit('back')">
          {{ mode === 'drawer' ? '关闭抽屉' : '返回缺陷列表' }}
        </a-button>
      </div>
    </div>

    <!-- 状态流转弹窗（含 处理中 -> 已完成 解决信息必填卡点） -->
    <a-modal
      v-model:open="transitionModalVisible"
      :title="`确认将状态变更为「${targetStatus}」`"
      :confirm-loading="transitioning"
      width="560px"
      @ok="confirmTransition"
    >
      <a-form layout="vertical">
        <div
          v-if="displayDefect?.status === '处理中' && targetStatus === '已完成'"
          class="resolution-gate-box"
        >
          <div class="resolution-gate-tip">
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

    <!-- 完整表单编辑抽屉（兜底入口） -->
    <a-drawer v-model:open="editDrawerVisible" title="完整编辑缺陷" width="700" destroy-on-close>
      <DefectForm
        v-if="editDrawerVisible && fullDefect"
        :projects="projectsList"
        :project-id="fullDefect.project_id"
        :initial-data="fullDefect"
        @submit="handleFullEditSubmit"
        @cancel="editDrawerVisible = false"
      />
    </a-drawer>

    <!-- 图片缩放拖拽 + 视频预览独立组件 -->
    <DefectMediaPreviewModal ref="mediaPreviewRef" />
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  ArrowLeftOutlined,
  BellOutlined,
  CheckOutlined,
  CloseOutlined,
  CopyOutlined,
  DeleteOutlined,
  DownOutlined,
  EditOutlined,
  EllipsisOutlined,
  ExpandOutlined,
  FileAddOutlined,
  FileExclamationOutlined,
  FileFilled,
  LeftOutlined,
  MessageOutlined,
  PaperClipOutlined,
  PlaySquareOutlined,
  PlusOutlined,
  ProfileOutlined,
  RightOutlined,
  RobotOutlined,
  SendOutlined,
  ShareAltOutlined,
  UploadOutlined,
  UserOutlined,
} from '@ant-design/icons-vue'
import { marked } from 'marked'
import { QuillEditor } from '@vueup/vue-quill'
import '@vueup/vue-quill/dist/vue-quill.snow.css'
import {
  defectApi,
  defectConfigApi,
  type AttachmentInfo,
  type Defect,
  type DefectComment,
  type DefectFieldConfig,
  type DefectModule,
  type DefectSeverity,
  type DefectState,
  type DefectWorkflowRule,
} from '../api/defectApi'
import { projectApi, userApi, versionApi } from '@/api'
import { useUserStore } from '@/stores/user'
import { useModuleEnabled } from '@/core/moduleRegistry'
import { tmCaseApi } from '@/api/testManagementApi'
import MentionEditor, { type MentionUser } from '@/components/MentionEditor.vue'
import DefectForm from './DefectForm.vue'
import EntityAiPanel from '@/components/ai/EntityAiPanel.vue'
import DispatchToClaudeButton from '@/components/ai/DispatchToClaudeButton.vue'
import DefectMediaPreviewModal from '../../shared/WorkItemMediaPreview.vue'
import DefectPropsSidePanel from './DefectPropsSidePanel.vue'
import DefectActivityStream from './DefectActivityStream.vue'
import { sanitizeHtml } from '@/utils/safeHtml'
import { knowledgeApi } from '@/modules/knowledge/api/knowledgeApi'

const router = useRouter()
const aiPlatformEnabled = useModuleEnabled('ai_platform')
const testMgmtEnabled = useModuleEnabled('test_management')
const knowledgeEnabled = useModuleEnabled('knowledge')
const capturingWiki = ref(false)

async function handleCapturePostmortemToWiki() {
  const d = displayDefect.value
  if (!d?.id) return
  capturingWiki.value = true
  try {
    let spaceId: string | null = null
    if (d.project_id) {
      const sp = await knowledgeApi.getProjectSpace(d.project_id)
      spaceId = sp.id
    } else {
      const spaces = await knowledgeApi.listSpaces()
      spaceId = spaces.find((s) => s.space_type === 'personal')?.id || spaces[0]?.id || null
    }
    if (!spaceId) {
      message.warning('未找到可用知识空间')
      return
    }
    const plainDesc = String(d.description || '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()
    const contentJson = {
      type: 'doc',
      content: [
        {
          type: 'blockquote',
          content: [
            {
              type: 'paragraph',
              content: [
                {
                  type: 'text',
                  text: `来源缺陷：#${d.defect_num || d.id.slice(0, 8)} ${d.title} · 严重程度：${d.severity || '-'} · 状态：${d.status || '-'}`,
                },
              ],
            },
          ],
        },
        { type: 'heading', attrs: { level: 2 }, content: [{ type: 'text', text: '问题现象' }] },
        { type: 'paragraph', content: [{ type: 'text', text: plainDesc || '请补充复现步骤与现象…' }] },
        { type: 'heading', attrs: { level: 2 }, content: [{ type: 'text', text: '根因分析' }] },
        { type: 'paragraph', content: [{ type: 'text', text: '' }] },
        { type: 'heading', attrs: { level: 2 }, content: [{ type: 'text', text: '修复与预防措施' }] },
        { type: 'paragraph', content: [{ type: 'text', text: '' }] },
      ],
    }
    const created = await knowledgeApi.createDoc({
      space_id: spaceId,
      title: `排障复盘：${d.title}`.slice(0, 120),
      doc_type: 'doc',
      content_json: contentJson,
      source_type: 'defect_postmortem',
      source_ref: `DTS-${d.defect_num || d.id}`,
    })
    message.success('已生成排障复盘草稿，正在前往知识库编辑')
    router.push({ path: `/knowledge/docs/${created.id}`, query: { edit: '1' } })
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '沉淀排障文档失败')
  } finally {
    capturingWiki.value = false
  }
}

export interface DefectSharedLookups {
  states: DefectState[]
  workflowRules: DefectWorkflowRule[]
  severities: DefectSeverity[]
  customFields: DefectFieldConfig[]
  users: any[]
  projects: any[]
  modules: DefectModule[]
  getProjectVersions: (projectId: string) => Promise<any[]>
}

const props = withDefaults(
  defineProps<{
    defectId: string
    mode?: 'drawer' | 'page'
    readonly?: boolean
    initialRow?: Partial<Defect> | null
    sharedLookups?: DefectSharedLookups | null
    prefetchedDetail?: Defect | null
    canPrev?: boolean
    canNext?: boolean
    indexLabel?: string
  }>(),
  {
    mode: 'drawer',
    readonly: false,
    initialRow: null,
    sharedLookups: null,
    prefetchedDetail: null,
    canPrev: false,
    canNext: false,
    indexLabel: '',
  }
)

const emit = defineEmits<{
  (e: 'updated', defect: Defect): void
  (e: 'deleted', defectId: string): void
  (e: 'loaded', defect: Defect): void
  (e: 'prev'): void
  (e: 'next'): void
  (e: 'close'): void
  (e: 'back'): void
  (e: 'open-fullscreen', defectId: string): void
}>()

const userStore = useUserStore()
const mediaPreviewRef = ref<InstanceType<typeof DefectMediaPreviewModal> | null>(null)
const propsPanelRef = ref<InstanceType<typeof DefectPropsSidePanel> | null>(null)
const canEdit = computed(() => !props.readonly && userStore.hasPermission('defect:list:edit'))
const loadErrorMsg = ref('')

// ---------- 字典数据源（优先复用 sharedLookups，仅独立 page 访问时自拉一次） ----------
const localStates = ref<DefectState[]>([])
const localWorkflowRules = ref<DefectWorkflowRule[]>([])
const localSeverities = ref<DefectSeverity[]>([])
const localCustomFields = ref<DefectFieldConfig[]>([])
const localUsers = ref<any[]>([])
const localProjects = ref<any[]>([])
const localModules = ref<DefectModule[]>([])
const localVersionsCache = new Map<string, any[]>()
const projectVersions = ref<any[]>([])

const statesList = computed(() => (props.sharedLookups?.states?.length ? props.sharedLookups.states : localStates.value))
const workflowRulesList = computed(() =>
  props.sharedLookups?.workflowRules?.length ? props.sharedLookups.workflowRules : localWorkflowRules.value
)
const severitiesList = computed(() =>
  props.sharedLookups?.severities?.length ? props.sharedLookups.severities : localSeverities.value
)
const customFieldConfigsList = computed(() =>
  props.sharedLookups?.customFields ? props.sharedLookups.customFields : localCustomFields.value
)
const usersList = computed(() => (props.sharedLookups?.users?.length ? props.sharedLookups.users : localUsers.value))
const projectsList = computed(() =>
  props.sharedLookups?.projects?.length ? props.sharedLookups.projects : localProjects.value
)
const modulesList = computed(() =>
  props.sharedLookups?.modules?.length ? props.sharedLookups.modules : localModules.value
)

const mentionUsers = computed<MentionUser[]>(() =>
  usersList.value.map((u: any) => ({
    id: u.id,
    value: u.full_name || u.username,
    username: u.username,
  }))
)

async function ensureLocalLookupsIfNeeded() {
  if (props.sharedLookups) return
  const [st, rules, sevs, fields, mods, projs, usrs] = await Promise.all([
    defectConfigApi.getStates().catch(() => []),
    defectConfigApi.getWorkflowRules().catch(() => []),
    defectConfigApi.getSeverities().catch(() => []),
    defectConfigApi.getFields().catch(() => []),
    defectConfigApi.getModules().catch(() => []),
    projectApi.list().catch(() => []),
    userApi.list().catch(() => []),
  ])
  localStates.value = (st as any) || []
  localWorkflowRules.value = (rules as any) || []
  localSeverities.value = (sevs as any) || []
  localCustomFields.value = (fields as any) || []
  localModules.value = (mods as any) || []
  localProjects.value = (projs as any) || []
  localUsers.value = (usrs as any) || []
}

async function loadVersionsForProject(projectId?: string) {
  if (!projectId) {
    projectVersions.value = []
    return
  }
  if (props.sharedLookups?.getProjectVersions) {
    try {
      projectVersions.value = await props.sharedLookups.getProjectVersions(projectId)
    } catch {
      projectVersions.value = []
    }
    return
  }
  if (localVersionsCache.has(projectId)) {
    projectVersions.value = localVersionsCache.get(projectId) || []
    return
  }
  try {
    const res = await versionApi.list({ project_id: projectId } as any)
    const list = Array.isArray(res) ? res : (res as any)?.items || []
    localVersionsCache.set(projectId, list)
    projectVersions.value = list
  } catch {
    projectVersions.value = []
  }
}

// ---------- 核心缺陷数据 + requestSeq 防串单 ----------
const fullDefect = ref<Defect | null>(null)
const detailLoading = ref(false)
const savingField = ref<string | null>(null)
const rightTab = ref<'props' | 'ai'>('props')
watch(aiPlatformEnabled, (enabled) => {
  if (!enabled && rightTab.value === 'ai') {
    rightTab.value = 'props'
  }
})
let requestSeq = 0

const displayDefect = computed<Defect | null>(() => {
  if (fullDefect.value) return fullDefect.value
  if (props.initialRow && props.initialRow.id === props.defectId) {
    return props.initialRow as Defect
  }
  return null
})

const projectName = computed(() => {
  const pid = displayDefect.value?.project_id
  if (!pid) return '-'
  const found = projectsList.value.find((p: any) => p.id === pid)
  return found?.name || (displayDefect.value as any)?.project?.name || '-'
})

const canDelete = computed(() => {
  if (props.readonly) return false
  const d = displayDefect.value
  const me = userStore.userInfo
  if (!d || !me) return false
  return Boolean(me.is_superuser || d.reporter_id === me.id || d.reporter?.id === me.id)
})

// ---------- 东八区日界线逾期计算 ----------
function getEast8DateKey(d: Date): string {
  return new Date(d.getTime() + 8 * 3600 * 1000).toISOString().slice(0, 10)
}

const overdueDays = computed(() => {
  const d = displayDefect.value
  if (!d?.due_date) return 0
  if (statesList.value.find((s) => s.name === d.status)?.is_closed) return 0
  const due = new Date(d.due_date)
  if (Number.isNaN(due.getTime())) return 0
  const dueKey = getEast8DateKey(due)
  const todayKey = getEast8DateKey(new Date())
  if (todayKey <= dueKey) return 0
  return Math.max(0, Math.round((Date.parse(`${todayKey}T00:00:00Z`) - Date.parse(`${dueKey}T00:00:00Z`)) / 86400000))
})

function getStateColor(name?: string) {
  return statesList.value.find((s) => s.name === name)?.color || '#1890ff'
}

function getSeverityColor(sevName?: string) {
  return severitiesList.value.find((s) => s.name === sevName)?.color || 'default'
}

function hexToAlpha(color: string, alpha: number): string {
  if (!color || !color.startsWith('#') || (color.length !== 7 && color.length !== 4)) {
    return `rgba(24, 144, 255, ${alpha})`
  }
  let hex = color.slice(1)
  if (hex.length === 3) hex = hex.split('').map((c) => c + c).join('')
  const r = parseInt(hex.slice(0, 2), 16)
  const g = parseInt(hex.slice(2, 4), 16)
  const b = parseInt(hex.slice(4, 6), 16)
  return `rgba(${r}, ${g}, ${b}, ${alpha})`
}

// 工作流权限过滤 + 主线推进状态优先排序（处理中 -> 已完成 -> 已关闭 优先放第 1 主按钮）
const TRANSITION_PRIORITY: Record<string, number> = {
  处理中: 1,
  已完成: 2,
  已关闭: 3,
  待评审: 4,
  重新打开: 5,
}

const availableTransitions = computed(() => {
  const d = displayDefect.value
  if (!d) return []
  let list: { id: string; to_state: string }[] = []
  if (workflowRulesList.value.length === 0) {
    list = statesList.value
      .filter((s) => s.name !== d.status)
      .map((s) => ({ id: s.id, to_state: s.name }))
  } else {
    const isSuper = Boolean(userStore.userInfo?.is_superuser)
    const userGroupCodes = (userStore.userInfo?.groups || []).map((g: any) => g.group_code as string)
    list = workflowRulesList.value.filter((r) => {
      if (r.from_state !== d.status) return false
      if (isSuper) return true
      if (!r.allowed_group_codes || r.allowed_group_codes.length === 0) return true
      return r.allowed_group_codes.some((code) => userGroupCodes.includes(code))
    })
  }
  return [...list].sort(
    (a, b) => (TRANSITION_PRIORITY[a.to_state] ?? 99) - (TRANSITION_PRIORITY[b.to_state] ?? 99)
  )
})

const primaryTransitions = computed(() => availableTransitions.value.slice(0, 2))
const overflowTransitions = computed(() => availableTransitions.value.slice(2))

// 顶部责任人快捷展示与编辑
const headerAssigneePopover = ref(false)
const headerAssigneeDraft = ref<string[]>([])

const assigneeNamesDisplay = computed(() => {
  const arr = displayDefect.value?.assignees || []
  if (!arr.length) return '未指派'
  return arr.map((u) => u.full_name || u.username).join('、')
})

function openHeaderAssigneePopover() {
  const d = displayDefect.value
  headerAssigneeDraft.value = d?.assignees?.map((u) => u.id) || [...(d?.assignee_ids || [])]
}

async function quickAssignHeaderToMe() {
  const myId = userStore.userInfo?.id
  if (!myId) return
  headerAssigneeDraft.value = Array.from(new Set([...headerAssigneeDraft.value, myId]))
  await saveHeaderAssignees()
}

async function saveHeaderAssignees() {
  await applyDefectUpdate({ assignee_ids: [...headerAssigneeDraft.value] }, 'assignee_ids', '责任人已更新')
  headerAssigneePopover.value = false
}

// ---------- 统一更新写入 ----------
async function applyDefectUpdate(patch: Record<string, any>, fieldKey: string, successTip?: string) {
  if (!displayDefect.value?.id || !canEdit.value) return
  savingField.value = fieldKey
  try {
    const updated = await defectApi.update(displayDefect.value.id, patch)
    fullDefect.value = updated
    emit('updated', updated)
    if (successTip) message.success(successTip)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '更新失败')
    // 更新失败时回滚侧栏属性与解决草稿，避免停留在失败假值且允许重试
    propsPanelRef.value?.revert()
    const d = displayDefect.value
    resolutionDraft.root_cause = d?.root_cause || ''
    resolutionDraft.fix_suggestion = d?.fix_suggestion || ''
    resolutionDraft.commit_records = d?.commit_records || ''
  } finally {
    savingField.value = null
  }
}

function handleSidePatch(evt: { patch: Record<string, any>; fieldKey: string; successTip?: string }) {
  void applyDefectUpdate(evt.patch, evt.fieldKey, evt.successTip)
}

// ---------- 加载详情（严格 1 请求，命中 prefetchedDetail 也递增 requestSeq 防串单） ----------
async function fetchDefectDetail(opts: { force?: boolean } = {}) {
  const targetId = props.defectId
  if (!targetId) return

  loadErrorMsg.value = ''

  if (!opts.force && props.prefetchedDetail && (props.prefetchedDetail.id === targetId || props.prefetchedDetail.defect_num === targetId)) {
    ++requestSeq
    detailLoading.value = false
    fullDefect.value = props.prefetchedDetail
    void loadVersionsForProject(props.prefetchedDetail.project_id)
    if (props.mode === 'page') {
      document.title = `${props.prefetchedDetail.defect_num || ''} ${props.prefetchedDetail.title} - ${import.meta.env.VITE_APP_NAME || 'NovaDev'}`
    }
    emit('loaded', props.prefetchedDetail)
    return
  }

  if (!opts.force) {
    fullDefect.value = null
    if (props.initialRow && (props.initialRow.id === targetId || props.initialRow.defect_num === targetId)) {
      void loadVersionsForProject(props.initialRow.project_id)
    }
  }

  const seq = ++requestSeq
  detailLoading.value = true
  try {
    const res = await defectApi.get(targetId)
    if (seq !== requestSeq) return
    fullDefect.value = res
    loadErrorMsg.value = ''
    void loadVersionsForProject(res.project_id)
    if (props.mode === 'page') {
      document.title = `${res.defect_num || ''} ${res.title} - ${import.meta.env.VITE_APP_NAME || 'NovaDev'}`
    }
    emit('loaded', res)
  } catch (e: any) {
    if (seq === requestSeq) {
      loadErrorMsg.value = e?.response?.data?.detail || '该缺陷不存在、已被删除或您无权访问'
      message.error(loadErrorMsg.value)
    }
  } finally {
    if (seq === requestSeq) detailLoading.value = false
  }
}

// ---------- 复制编号 / 复制摘要 ----------
async function copyToClipboard(text: string, okTip: string) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
    } else {
      const ta = document.createElement('textarea')
      ta.value = text
      ta.style.position = 'fixed'
      ta.style.opacity = '0'
      document.body.appendChild(ta)
      ta.select()
      document.execCommand('copy')
      document.body.removeChild(ta)
    }
    message.success(okTip)
  } catch {
    message.error('复制失败，请手动复制')
  }
}

function copyDefectNum() {
  if (displayDefect.value?.defect_num) {
    void copyToClipboard(displayDefect.value.defect_num, `已复制 ${displayDefect.value.defect_num}`)
  }
}

function copyDefectSummary() {
  const d = displayDefect.value
  if (!d) return
  const link = `${window.location.origin}/defects?defectId=${encodeURIComponent(d.id)}`
  const prefix = d.defect_num ? `[${d.defect_num}] ` : ''
  void copyToClipboard(`${prefix}${d.title}\n${link}`, '已复制缺陷摘要与直达链接')
}

// ---------- 标题就地编辑 ----------
const editingTitle = ref(false)
const titleDraft = ref('')
const titleInputRef = ref<any>(null)

function startInlineTitle() {
  if (!displayDefect.value) return
  titleDraft.value = displayDefect.value.title || ''
  editingTitle.value = true
  nextTick(() => titleInputRef.value?.focus?.())
}

async function saveInlineTitle() {
  if (!editingTitle.value) return
  editingTitle.value = false
  const next = titleDraft.value.trim()
  if (!next || next === displayDefect.value?.title) return
  await applyDefectUpdate({ title: next }, 'title', '标题已更新')
}

// ---------- 描述所见即所得富文本编辑（缩略图 + 双击放大 + 点击拖拽调整大小） ----------
const editingDesc = ref(false)
const descDraft = ref('')
const savingDesc = ref(false)
const descQuillRef = ref<any>(null)
const descEditorWrapRef = ref<HTMLElement | null>(null)
let descQuillInstance: any = null

// 图片拖拽缩放浮层状态
const selectedEditorImg = ref<HTMLImageElement | null>(null)
const resizingImgBox = ref<{ top: number; left: number; width: number; height: number } | null>(null)

const descToolbarOptions = [
  ['bold', 'italic', 'underline', 'strike'],
  [{ list: 'ordered' }, { list: 'bullet' }],
  [{ color: [] }, { background: [] }],
  ['link', 'image', 'code-block'],
  ['clean'],
]

function renderDescriptionHtml(content: string = ''): string {
  if (!content) return ''
  const trimmed = content.trim()
  const hasMdImage = /!\[[^\]]*\]\([^)]+\)/.test(trimmed)
  if (/^<(p|div|ul|ol|h[1-6]|blockquote|pre)\b/i.test(trimmed) && !hasMdImage) {
    return sanitizeHtml(trimmed)
  }
  const cleanContent = trimmed.replace(/<p>/g, '').replace(/<\/p>/g, '\n').trim()
  const rawHtml = marked.parse(cleanContent, { breaks: true, async: false }) as string
  return sanitizeHtml(rawHtml.replace(/>\n+</g, '><'))
}

function startInlineDesc() {
  const raw = displayDefect.value?.description || ''
  descDraft.value = raw ? renderDescriptionHtml(raw) : ''
  clearSelectedEditorImage()
  editingDesc.value = true
}

function cancelInlineDesc() {
  clearSelectedEditorImage()
  editingDesc.value = false
}

function clearSelectedEditorImage() {
  selectedEditorImg.value = null
  resizingImgBox.value = null
}

function updateResizerBoxPosition() {
  const img = selectedEditorImg.value
  const wrap = descEditorWrapRef.value
  if (!img || !wrap || !document.contains(img)) {
    clearSelectedEditorImage()
    return
  }
  const imgRect = img.getBoundingClientRect()
  const wrapRect = wrap.getBoundingClientRect()
  resizingImgBox.value = {
    top: imgRect.top - wrapRect.top,
    left: imgRect.left - wrapRect.left,
    width: imgRect.width,
    height: imgRect.height,
  }
}

function syncQuillHtmlToDraft() {
  if (descQuillInstance?.root) {
    descDraft.value = descQuillInstance.root.innerHTML
  }
}

function handleEditorAreaClick(e: MouseEvent) {
  const target = e.target as HTMLElement
  if (target?.tagName === 'IMG') {
    selectedEditorImg.value = target as HTMLImageElement
    nextTick(updateResizerBoxPosition)
  } else if (!target?.closest?.('.img-resizer-overlay')) {
    clearSelectedEditorImage()
  }
}

function handleEditorAreaDblClick(e: MouseEvent) {
  const target = e.target as HTMLElement
  if (target?.tagName === 'IMG') {
    mediaPreviewRef.value?.openImage((target as HTMLImageElement).src)
  }
}

function previewSelectedEditorImage() {
  if (selectedEditorImg.value?.src) {
    mediaPreviewRef.value?.openImage(selectedEditorImg.value.src)
  }
}

function setSelectedImageWidth(px: number | null) {
  const img = selectedEditorImg.value
  if (!img) return
  if (px === null) {
    img.removeAttribute('width')
    img.style.removeProperty('width')
    img.style.removeProperty('height')
  } else {
    img.setAttribute('width', String(px))
    img.style.width = `${px}px`
    img.style.height = 'auto'
  }
  syncQuillHtmlToDraft()
  nextTick(updateResizerBoxPosition)
}

let activeResizeCleanup: (() => void) | null = null

function startImageResizeDrag(e: MouseEvent) {
  const img = selectedEditorImg.value
  if (!img) return
  activeResizeCleanup?.()
  const startX = e.clientX
  const startWidth = img.getBoundingClientRect().width
  const maxWidth = (descEditorWrapRef.value?.clientWidth || 720) - 36

  const onMove = (ev: MouseEvent) => {
    const nextW = Math.round(Math.max(80, Math.min(maxWidth, startWidth + (ev.clientX - startX))))
    img.setAttribute('width', String(nextW))
    img.style.width = `${nextW}px`
    img.style.height = 'auto'
    updateResizerBoxPosition()
  }
  const cleanup = () => {
    window.removeEventListener('mousemove', onMove)
    window.removeEventListener('mouseup', onUp)
    activeResizeCleanup = null
  }
  const onUp = () => {
    cleanup()
    syncQuillHtmlToDraft()
  }
  activeResizeCleanup = cleanup
  window.addEventListener('mousemove', onMove)
  window.addEventListener('mouseup', onUp)
}

onBeforeUnmount(() => {
  activeResizeCleanup?.()
})

function onDescQuillReady(quill: any) {
  descQuillInstance = quill
  const toolbar = quill.getModule('toolbar')
  if (toolbar) {
    toolbar.addHandler('image', () => {
      const input = document.createElement('input')
      input.type = 'file'
      input.accept = 'image/*'
      input.onchange = async () => {
        const file = input.files?.[0]
        if (file) await insertUploadedImageToQuill(file)
      }
      input.click()
    })
  }
  quill.root.addEventListener('scroll', () => {
    if (selectedEditorImg.value) updateResizerBoxPosition()
  })
}

async function insertUploadedImageToQuill(file: File) {
  try {
    const res = await defectApi.uploadAttachment(file)
    const q = descQuillInstance
    if (q) {
      const range = q.getSelection(true)
      const idx = range ? range.index : q.getLength()
      q.insertEmbed(idx, 'image', res.url, 'user')
      q.setSelection(idx + 1)
    } else {
      descDraft.value += `<p><img src="${res.url}" /></p>`
    }
    message.success('截图已插入（双击放大，单击可拖拽调整大小）')
  } catch {
    message.error('截图上传失败')
  }
}

async function handleDescQuillPaste(e: ClipboardEvent) {
  const items = e.clipboardData?.items
  if (!items) return
  const imgFiles: File[] = []
  for (let i = 0; i < items.length; i++) {
    if (items[i].kind === 'file' && items[i].type.startsWith('image/')) {
      const f = items[i].getAsFile()
      if (f) imgFiles.push(f)
    }
  }
  if (!imgFiles.length) return
  e.preventDefault()
  e.stopPropagation()
  for (const file of imgFiles) {
    await insertUploadedImageToQuill(file)
  }
}

async function saveInlineDesc() {
  if (!displayDefect.value) return
  syncQuillHtmlToDraft()
  savingDesc.value = true
  try {
    await applyDefectUpdate({ description: descDraft.value }, 'description', '描述已保存')
    clearSelectedEditorImage()
    editingDesc.value = false
  } finally {
    savingDesc.value = false
  }
}

function handleContentClick(e: MouseEvent) {
  const target = e.target as HTMLElement
  if (target?.tagName === 'IMG') {
    mediaPreviewRef.value?.openImage((target as HTMLImageElement).src)
  }
}

// ---------- 附件上传（点击 / 拖拽 / Ctrl+V 粘贴）+ 过多折叠 + 单张删除 ----------
const uploadingAtt = ref(false)
const attachmentsExpanded = ref(false)
const isDraggingFiles = ref(false)
let dragEnterDepth = 0

const attachmentDetails = computed<AttachmentInfo[]>(() => {
  const d = displayDefect.value
  if (!d) return []
  if (d.attachment_details && d.attachment_details.length > 0) return d.attachment_details
  return (d.attachments || []).map((url) => ({
    url,
    name: url.split('/').pop() || 'attachment',
    exists: true,
  }))
})

const visibleAttachmentDetails = computed(() => {
  if (attachmentsExpanded.value || attachmentDetails.value.length <= 6) {
    return attachmentDetails.value
  }
  return attachmentDetails.value.slice(0, 6)
})

async function uploadAttachmentFiles(files: File[]) {
  if (!files.length || !displayDefect.value) return
  const existing = [...(displayDefect.value.attachments || [])]
  const allowed = Math.max(0, 10 - existing.length)
  if (allowed <= 0) {
    message.warning('最多只能上传 10 个附件')
    return
  }
  const toUpload = files.slice(0, allowed)
  if (files.length > allowed) {
    message.warning(`最多 10 个附件，已自动上传前 ${allowed} 个`)
  }
  uploadingAtt.value = true
  try {
    const uploadedUrls: string[] = []
    for (const file of toUpload) {
      const res = await defectApi.uploadAttachment(file)
      uploadedUrls.push(res.url)
    }
    if (uploadedUrls.length > 0) {
      await applyDefectUpdate(
        { attachments: [...existing, ...uploadedUrls] },
        'attachments',
        `已上传 ${uploadedUrls.length} 个附件`
      )
    }
  } catch {
    message.error('附件上传失败')
  } finally {
    uploadingAtt.value = false
  }
}

async function handleQuickAttachmentUpload(options: any) {
  const file = options.file as File
  if (!file) return
  await uploadAttachmentFiles([file])
  options.onSuccess?.({ ok: true })
}

async function removeAttachmentByUrl(url: string) {
  if (!displayDefect.value) return
  const next = (displayDefect.value.attachments || []).filter((u) => u !== url)
  await applyDefectUpdate({ attachments: next }, 'attachments', '已移除附件')
}

function handleFileDragEnter(e: DragEvent) {
  if (e.dataTransfer?.types?.includes('Files')) {
    dragEnterDepth += 1
    isDraggingFiles.value = true
  }
}

function handleFileDragLeave() {
  dragEnterDepth = Math.max(0, dragEnterDepth - 1)
  if (dragEnterDepth === 0) {
    isDraggingFiles.value = false
  }
}

async function handleFileDrop(e: DragEvent) {
  dragEnterDepth = 0
  isDraggingFiles.value = false
  if (!canEdit.value) return
  const files = e.dataTransfer?.files
  if (!files || files.length === 0) return
  await uploadAttachmentFiles(Array.from(files))
}

async function handleGlobalAttachmentPaste(e: ClipboardEvent) {
  if (!canEdit.value) return
  const target = e.target as HTMLElement | null
  // 如果当前正在富文本编辑器 / 输入框 / 评论区粘贴，交由对应编辑器自己处理
  if (target?.closest?.('.ql-editor, .wysiwyg-desc-editor, .sticky-composer-dock, .inline-reply-box, .comment-edit-box, input, textarea')) {
    return
  }
  const items = e.clipboardData?.items
  if (!items) return
  const files: File[] = []
  for (let i = 0; i < items.length; i++) {
    if (items[i].kind === 'file') {
      const f = items[i].getAsFile()
      if (f) files.push(f)
    }
  }
  if (!files.length) return
  e.preventDefault()
  await uploadAttachmentFiles(files)
}

function isImage(url: string) {
  const clean = (url || '').split('?')[0]
  return /\.(jpg|jpeg|png|gif|webp|bmp|svg|ico|avif)$/i.test(clean)
}
function isVideo(url: string) {
  const clean = (url || '').split('?')[0]
  return /\.(mp4|webm|ogg|mov|m4v|mkv|avi|dt|qt)$/i.test(clean)
}
function getFullUrl(url: string) { return !url ? '' : url.startsWith('http') ? url : url.startsWith('/') ? url : `/${url}` }

function openImageAttachment(url: string) {
  const gallery = attachmentDetails.value
    .filter((a) => a.exists !== false && (isImage(a.url) || isImage(a.name)))
    .map((a) => getFullUrl(a.url))
  mediaPreviewRef.value?.openImage(getFullUrl(url), gallery)
}

async function handleDownload(url: string, filename: string) {
  try {
    const relativeUrl = url.replace(/^https?:\/\/[^/]+/, '')
    const response = await fetch(relativeUrl)
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    const blob = await response.blob()
    const blobUrl = window.URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = blobUrl
    link.download = filename || 'download'
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    window.URL.revokeObjectURL(blobUrl)
  } catch {
    window.open(url, '_blank')
  }
}

// ---------- 根因与修复记录（开发处理阶段默认直出紧凑 3 行内联输入框，失焦自动保存） ----------
const forceShowResolution = ref(false)
const resolutionDraft = reactive({ root_cause: '', fix_suggestion: '', commit_records: '' })

const hasResolutionInfo = computed(() => {
  const d = displayDefect.value
  return Boolean(d?.root_cause?.trim() || d?.fix_suggestion?.trim() || d?.commit_records?.trim())
})

const isDevWorkingStatus = computed(() => {
  const st = displayDefect.value?.status || ''
  return ['处理中', '重新打开'].includes(st)
})

const shouldShowResolutionPanel = computed(() =>
  Boolean(isDevWorkingStatus.value || hasResolutionInfo.value || forceShowResolution.value)
)

watch(
  () => displayDefect.value,
  (d) => {
    resolutionDraft.root_cause = d?.root_cause || ''
    resolutionDraft.fix_suggestion = d?.fix_suggestion || ''
    resolutionDraft.commit_records = d?.commit_records || ''
  },
  { immediate: true }
)

async function commitResolutionField(field: 'root_cause' | 'fix_suggestion' | 'commit_records') {
  if (!displayDefect.value) return
  const prev = (displayDefect.value[field] || '').trim()
  const next = (resolutionDraft[field] || '').trim()
  if (prev === next) return
  await applyDefectUpdate({ [field]: resolutionDraft[field] }, 'resolution')
}

// ---------- 底部常驻评论框 + 子回复回调 ----------
const composerExpanded = ref(false)
const newCommentContent = ref('')
const postingComment = ref(false)
const editorKey = ref(0)

function handleCommentCreated(created: DefectComment) {
  if (!fullDefect.value) return
  const updatedDefect: Defect = {
    ...fullDefect.value,
    comments: [...(fullDefect.value.comments || []), created],
  }
  fullDefect.value = updatedDefect
  emit('updated', updatedDefect)
}

async function handlePostComment() {
  if (!fullDefect.value || !newCommentContent.value || newCommentContent.value === '<p><br></p>') return
  postingComment.value = true
  try {
    const created = await defectApi.createComment(fullDefect.value.id, newCommentContent.value)
    message.success('评论已发表')
    newCommentContent.value = ''
    editorKey.value += 1
    composerExpanded.value = false
    handleCommentCreated(created)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '发表评论失败')
  } finally {
    postingComment.value = false
  }
}

function handleCommentUpdated(updatedComment: DefectComment) {
  if (!fullDefect.value) return
  const nextComments = (fullDefect.value.comments || []).map((c) => (c.id === updatedComment.id ? updatedComment : c))
  const updatedDefect: Defect = { ...fullDefect.value, comments: nextComments }
  fullDefect.value = updatedDefect
  emit('updated', updatedDefect)
  // 静默同步最新 histories，确保「修改历史」Tab 立即显示评论修改留痕
  void refreshHistoriesSilently()
}

function handleCommentDeleted(deletedComment: DefectComment) {
  if (!fullDefect.value) return
  const nextComments = (fullDefect.value.comments || []).map((c) => (c.id === deletedComment.id ? deletedComment : c))
  const updatedDefect: Defect = { ...fullDefect.value, comments: nextComments }
  fullDefect.value = updatedDefect
  emit('updated', updatedDefect)
  void refreshHistoriesSilently()
}

async function refreshHistoriesSilently() {
  if (!props.defectId) return
  try {
    const fresh = await defectApi.get(props.defectId)
    if (fresh.id === props.defectId || fresh.defect_num === props.defectId) {
      fullDefect.value = fresh
      emit('updated', fresh)
    }
  } catch {
    // ignore
  }
}

// ---------- 状态流转（保留 处理中 -> 已完成 必填卡点） ----------
const transitionModalVisible = ref(false)
const transitioning = ref(false)
const targetStatus = ref('')
const transitionComment = ref('')
const transitionNotify = ref(true)
const transitionRootCause = ref('')
const transitionFixSuggestion = ref('')
const transitionCommitRecords = ref('')
const rootCauseError = ref('')
const fixSuggestionError = ref('')
const commitRecordsError = ref('')

function openTransitionModal(toState: string) {
  if (!canEdit.value) return
  targetStatus.value = toState
  transitionComment.value = ''
  if (displayDefect.value?.status === '处理中' && toState === '已完成') {
    // 优先取内联输入框最新草稿 resolutionDraft，防止刚打完字直接点「已完成」时 blur 尚未落盘而被旧空值覆盖
    transitionRootCause.value = resolutionDraft.root_cause || displayDefect.value.root_cause || ''
    transitionFixSuggestion.value = resolutionDraft.fix_suggestion || displayDefect.value.fix_suggestion || ''
    transitionCommitRecords.value = resolutionDraft.commit_records || displayDefect.value.commit_records || ''
    rootCauseError.value = ''
    fixSuggestionError.value = ''
    commitRecordsError.value = ''
  }
  transitionModalVisible.value = true
}

async function confirmTransition() {
  if (!displayDefect.value) return
  if (displayDefect.value.status === '处理中' && targetStatus.value === '已完成') {
    let hasError = false
    if (!transitionRootCause.value.trim()) { rootCauseError.value = '问题原因不能为空'; hasError = true } else rootCauseError.value = ''
    if (!transitionFixSuggestion.value.trim()) { fixSuggestionError.value = '修复方法及测试建议不能为空'; hasError = true } else fixSuggestionError.value = ''
    if (!transitionCommitRecords.value.trim()) { commitRecordsError.value = '代码提交记录不能为空'; hasError = true } else commitRecordsError.value = ''
    if (hasError) return

    transitioning.value = true
    try {
      await defectApi.update(displayDefect.value.id, {
        root_cause: transitionRootCause.value,
        fix_suggestion: transitionFixSuggestion.value,
        commit_records: transitionCommitRecords.value,
      })
    } catch (e: any) {
      message.error('保存解决信息失败: ' + (e?.response?.data?.detail || e?.message || e))
      transitioning.value = false
      return
    }
  }

  transitioning.value = true
  try {
    const updated = await defectApi.transitionStatus(
      displayDefect.value.id,
      targetStatus.value,
      transitionComment.value || undefined,
      transitionNotify.value
    )
    message.success(`状态已变更为「${targetStatus.value}」`)
    transitionModalVisible.value = false
    fullDefect.value = updated
    emit('updated', updated)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '状态流转失败')
  } finally {
    transitioning.value = false
  }
}

// ---------- 更多操作：完整编辑 / 提醒 / 删除 / AI 草稿回刷 ----------
const editDrawerVisible = ref(false)

async function handleFullEditSubmit(data: any) {
  if (!displayDefect.value) return
  try {
    const updated = await defectApi.update(displayDefect.value.id, data)
    message.success('更新成功')
    editDrawerVisible.value = false
    fullDefect.value = updated
    emit('updated', updated)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '更新失败')
  }
}

async function handleManualNotify() {
  if (!displayDefect.value) return
  try {
    await defectApi.notifyAssignee(displayDefect.value.id)
    message.success('已发送提醒给当前责任人')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '发送提醒失败')
  }
}

const canCreateRegressionCase = computed(
  () => testMgmtEnabled.value && userStore.hasPermission('case:list:edit')
)

async function handleCreateRegressionCase() {
  if (!displayDefect.value?.id) return
  try {
    const created = await tmCaseApi.createFromDefect({
      defect_id: displayDefect.value.id,
      project_id: displayDefect.value.project_id || null,
    })
    Modal.confirm({
      title: '已成功沉淀为回归测试用例',
      content: `编号：${created.case_number} · ${created.title}（已自动关联至本缺陷）`,
      okText: '前往用例库查看',
      cancelText: '留在当前页',
      onOk: () => {
        router.push({ path: '/cases/list', query: { caseId: created.id } })
      },
    })
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '沉淀回归用例失败')
  }
}

function confirmDeleteDefect() {
  if (!displayDefect.value) return
  const id = displayDefect.value.id
  Modal.confirm({
    title: '确定彻底删除此缺陷？',
    content: `${displayDefect.value.defect_num || ''} ${displayDefect.value.title}`,
    okText: '删除',
    okType: 'danger',
    cancelText: '取消',
    async onOk() {
      try {
        await defectApi.delete(id)
        message.success('删除成功')
        emit('deleted', id)
      } catch (e: any) {
        message.error('删除失败: ' + (e?.response?.data?.detail || e?.message))
      }
    },
  })
}

async function handleAiDraftExecuted() {
  if (!props.defectId) return
  try {
    const fresh = await defectApi.get(props.defectId)
    fullDefect.value = fresh
    emit('updated', fresh)
  } catch {
    // ignore
  }
}

watch(
  () => props.defectId,
  (newId, oldId) => {
    if (!newId || newId === oldId) return
    editingTitle.value = false
    editingDesc.value = false
    clearSelectedEditorImage()
    forceShowResolution.value = false
    attachmentsExpanded.value = false
    composerExpanded.value = false
    newCommentContent.value = ''
    headerAssigneePopover.value = false
    void fetchDefectDetail()
  }
)

onMounted(async () => {
  await ensureLocalLookupsIfNeeded()
  await fetchDefectDetail()
})

defineExpose({
  refresh: () => fetchDefectDetail({ force: true }),
  openAiTab: () => {
    if (aiPlatformEnabled.value) {
      rightTab.value = 'ai'
    }
  },
})
</script>

<style>
.defect-detail-core .section-content.markdown-body h1,
.defect-detail-core .section-content.markdown-body h2,
.defect-detail-core .section-content.markdown-body h3,
.defect-detail-core .section-content.markdown-body h4 {
  font-size: 14px !important;
  color: #fff !important;
  font-weight: 700 !important;
  margin-top: 10px !important;
  margin-bottom: 6px !important;
  border: none !important;
}
.defect-detail-core .section-content.markdown-body p {
  margin: 0 0 6px !important;
  font-size: 13.5px !important;
  line-height: 1.7 !important;
}
.defect-detail-core .rich-content img,
.defect-detail-core .markdown-body img {
  max-width: 100%;
  height: auto;
  object-fit: contain;
  display: block;
  margin: 10px 0;
  cursor: zoom-in;
  border-radius: 6px;
}
.defect-detail-core .rich-content img:not([width]):not([style*="width"]),
.defect-detail-core .markdown-body img:not([width]):not([style*="width"]) {
  max-width: 300px;
  max-height: 210px;
}
.defect-detail-core .wysiwyg-desc-editor .ql-editor img {
  max-width: 100%;
  height: auto;
  object-fit: contain;
  display: inline-block;
  margin: 6px 4px;
  cursor: pointer;
  border-radius: 6px;
  border: 1px solid rgba(255, 255, 255, 0.16);
  transition: border-color 0.15s, box-shadow 0.15s;
}
.defect-detail-core .wysiwyg-desc-editor .ql-editor img:not([width]):not([style*="width"]) {
  max-width: 280px;
  max-height: 190px;
}
.defect-detail-core .wysiwyg-desc-editor .ql-editor img:hover {
  border-color: #40a9ff;
  box-shadow: 0 2px 10px rgba(24, 144, 255, 0.25);
}
.defect-detail-core .mention-tag {
  color: #40a9ff !important;
  font-weight: 700 !important;
}
/* 暗色主题 Quill 富文本描述编辑器美化 */
.defect-detail-core .wysiwyg-desc-editor .ql-toolbar.ql-snow {
  border-color: rgba(255, 255, 255, 0.14);
  background: rgba(255, 255, 255, 0.04);
  border-radius: 6px 6px 0 0;
}
.defect-detail-core .wysiwyg-desc-editor .ql-container.ql-snow {
  border-color: rgba(255, 255, 255, 0.14);
  background: rgba(0, 0, 0, 0.25);
  border-radius: 0 0 6px 6px;
  min-height: 140px;
  max-height: 360px;
  overflow-y: auto;
  color: rgba(255, 255, 255, 0.88);
  font-size: 13.5px;
}
.defect-detail-core .wysiwyg-desc-editor .ql-stroke {
  stroke: rgba(255, 255, 255, 0.72);
}
.defect-detail-core .wysiwyg-desc-editor .ql-fill {
  fill: rgba(255, 255, 255, 0.72);
}
.defect-detail-core .wysiwyg-desc-editor .ql-picker-label {
  color: rgba(255, 255, 255, 0.72);
}
.defect-detail-core .wysiwyg-desc-editor .ql-editor.ql-blank::before {
  color: rgba(255, 255, 255, 0.32);
  font-style: normal;
}
</style>

<style scoped>
.defect-detail-core {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-width: 0;
  overflow: hidden;
  background: #141416;
  color: rgba(255, 255, 255, 0.88);
}

/* 第 1 层：44px 导航条 */
.top-nav-bar {
  height: 44px;
  padding: 0 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  flex-shrink: 0;
  background: #1a1a1d;
}

.nav-left,
.nav-right {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex-shrink: 0;
}

.drawer-pager {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.pager-index {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
  min-width: 40px;
  text-align: center;
  font-variant-numeric: tabular-nums;
}

.nav-divider {
  margin: 0 2px;
  border-color: rgba(255, 255, 255, 0.14);
}

.defect-num-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: #69b1ff;
  background: rgba(24, 144, 255, 0.14);
  border: 1px solid rgba(24, 144, 255, 0.3);
  padding: 2px 8px;
  border-radius: 4px;
  font-family: SFMono-Regular, Consolas, Menlo, monospace;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}
.defect-num-badge:hover {
  background: rgba(24, 144, 255, 0.24);
}
.copy-mini-icon {
  font-size: 11px;
  opacity: 0.7;
}

.nav-ghost-btn {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.72);
  padding: 0 6px;
}
.nav-ghost-btn:hover,
.nav-icon-btn:hover {
  color: #fff;
}
.nav-icon-btn {
  color: rgba(255, 255, 255, 0.72);
}

/* 清晰高对比度的 AI 分析按钮 */
.ai-nav-btn {
  height: 26px;
  padding: 0 10px;
  border-radius: 5px;
  border: 1px solid rgba(46, 160, 143, 0.55);
  background: rgba(46, 160, 143, 0.16);
  color: #5cdbd3;
  font-size: 12px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
  transition: all 0.15s;
}
.ai-nav-btn:hover {
  background: rgba(46, 160, 143, 0.28);
  color: #fff;
}
.ai-nav-btn.active {
  background: #2ea08f;
  border-color: #2ea08f;
  color: #fff;
}

/* 第 2 层：大标题 + 左对齐状态流转动作条 */
.title-transition-bar {
  padding: 12px 18px 11px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  gap: 9px;
  background: #17171a;
}

.title-row {
  min-width: 0;
  max-width: 100%;
}
.title-display {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  cursor: pointer;
  padding: 2px 6px;
  margin: -2px -6px;
  border-radius: 6px;
  min-width: 0;
  max-width: 100%;
  transition: background 0.15s;
}
.title-display:hover {
  background: rgba(255, 255, 255, 0.05);
}
.title-text {
  font-size: 17px;
  font-weight: 600;
  line-height: 1.45;
  color: #fff;
  min-width: 0;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.title-edit-hint {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.38);
  margin-top: 6px;
  opacity: 0;
  transition: opacity 0.15s;
}
.title-display:hover .title-edit-hint {
  opacity: 1;
}

.status-action-strip {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.current-status-dropdown {
  height: 28px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid #1890ff;
  color: #fff;
  font-size: 12.5px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  transition: filter 0.15s;
}
.current-status-dropdown:hover {
  filter: brightness(1.15);
}
.status-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}
.status-caret {
  font-size: 10px;
  opacity: 0.78;
}
.status-static-tag {
  margin: 0;
  font-size: 12.5px;
  padding: 2px 10px;
}

.flow-arrow-sep {
  color: rgba(255, 255, 255, 0.35);
  font-size: 13px;
  font-weight: 600;
}

.transition-action-btn {
  height: 28px;
  padding: 0 12px;
  border-radius: 6px;
  font-size: 12.5px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
  transition: all 0.15s;
}
.transition-action-btn.is-primary {
  border: 1px solid #1677ff;
  background: #1677ff;
  color: #fff;
  box-shadow: 0 2px 8px rgba(22, 119, 255, 0.28);
}
.transition-action-btn.is-primary:hover {
  background: #4096ff;
  border-color: #4096ff;
}
.transition-action-btn.is-secondary {
  border: 1px solid rgba(255, 255, 255, 0.18);
  background: rgba(255, 255, 255, 0.05);
  color: rgba(255, 255, 255, 0.85);
}
.transition-action-btn.is-secondary:hover {
  border-color: #4096ff;
  color: #69b1ff;
  background: rgba(24, 144, 255, 0.12);
}

.strip-divider {
  width: 1px;
  height: 16px;
  background: rgba(255, 255, 255, 0.12);
  margin: 0 2px;
}
.severity-pill {
  margin: 0;
  font-size: 12px;
  font-weight: 600;
}
.overdue-pill {
  font-size: 12px;
  font-weight: 600;
  color: #ff7875;
  background: rgba(255, 77, 79, 0.15);
  border: 1px solid rgba(255, 77, 79, 0.35);
  padding: 1px 8px;
  border-radius: 4px;
}
.header-assignee-chip {
  height: 26px;
  padding: 0 10px;
  border-radius: 13px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(255, 255, 255, 0.045);
  color: rgba(255, 255, 255, 0.86);
  font-size: 12px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 260px;
  cursor: pointer;
  transition: all 0.15s;
}
.header-assignee-chip:hover {
  border-color: rgba(64, 169, 255, 0.55);
  background: rgba(24, 144, 255, 0.14);
}
.assignee-chip-icon {
  font-size: 12px;
  color: #69b1ff;
  flex-shrink: 0;
}
.assignee-chip-label {
  color: rgba(255, 255, 255, 0.48);
  flex-shrink: 0;
}
.assignee-chip-names {
  font-weight: 500;
  color: rgba(255, 255, 255, 0.92);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.menu-status-opt {
  display: inline-flex;
  align-items: center;
  gap: 7px;
}

/* 主体左右分栏 */
.detail-split-body {
  flex: 1;
  min-height: 0;
  display: flex;
  overflow: hidden;
}

.left-column-shell {
  position: relative;
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.drag-drop-overlay {
  position: absolute;
  inset: 10px;
  z-index: 40;
  border-radius: 10px;
  border: 2px dashed #40a9ff;
  background: rgba(16, 24, 36, 0.88);
  backdrop-filter: blur(4px);
  display: flex;
  align-items: center;
  justify-content: center;
  pointer-events: none;
}
.drag-drop-box {
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
}
.drag-drop-title {
  font-size: 15px;
  font-weight: 600;
  color: #fff;
}
.drag-drop-sub {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.58);
}

/* 图片选中拖拽调整大小浮层 */
.wysiwyg-desc-editor {
  position: relative;
}
.img-resizer-overlay {
  position: absolute;
  border: 2px solid #1890ff;
  border-radius: 4px;
  pointer-events: none;
  z-index: 20;
  box-shadow: 0 0 0 1px rgba(24, 144, 255, 0.3);
}
.resizer-toolbar {
  position: absolute;
  top: -30px;
  left: 0;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 6px;
  border-radius: 5px;
  background: rgba(20, 22, 28, 0.94);
  border: 1px solid rgba(64, 169, 255, 0.45);
  pointer-events: auto;
  white-space: nowrap;
}
.resizer-size-badge {
  font-size: 11px;
  color: #69b1ff;
  font-family: SFMono-Regular, Consolas, Menlo, monospace;
  padding-right: 4px;
  border-right: 1px solid rgba(255, 255, 255, 0.14);
}
.resizer-toolbar button {
  border: none;
  background: transparent;
  color: rgba(255, 255, 255, 0.82);
  font-size: 11px;
  padding: 1px 5px;
  border-radius: 3px;
  cursor: pointer;
}
.resizer-toolbar button:hover {
  background: rgba(24, 144, 255, 0.25);
  color: #fff;
}
.resizer-handle-se {
  position: absolute;
  right: -6px;
  bottom: -6px;
  width: 12px;
  height: 12px;
  border-radius: 3px;
  background: #1890ff;
  border: 2px solid #fff;
  cursor: nwse-resize;
  pointer-events: auto;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.5);
}

.left-main-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 20px 20px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* 更通透的内容区块，不再套厚重卡片套卡片 */
.content-block {
  padding-bottom: 14px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.07);
}

.block-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}

.block-title {
  font-size: 13px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.86);
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.count-chip {
  font-size: 11px;
  padding: 0 6px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.08);
  color: rgba(255, 255, 255, 0.62);
}

.head-action-btn {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.58);
}
.head-action-btn:hover {
  color: #40a9ff;
}

.hint-micro {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.4);
}

.empty-desc-cta {
  padding: 12px 14px;
  border-radius: 6px;
  border: 1px dashed rgba(255, 255, 255, 0.14);
  color: rgba(255, 255, 255, 0.42);
  font-size: 13px;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 8px;
  transition: all 0.15s;
}
.empty-desc-cta:hover {
  border-color: rgba(24, 144, 255, 0.5);
  color: rgba(255, 255, 255, 0.78);
  background: rgba(24, 144, 255, 0.05);
}

/* 描述底部 28px 轻量胶囊操作条（彻底替代空白大框） */
.quick-attach-bar {
  margin-top: 12px;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.micro-pill-btn {
  height: 26px;
  padding: 0 10px;
  border-radius: 13px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  background: rgba(255, 255, 255, 0.03);
  color: rgba(255, 255, 255, 0.58);
  font-size: 12px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
  transition: all 0.15s;
}
.micro-pill-btn:hover:not(:disabled) {
  border-color: rgba(24, 144, 255, 0.45);
  color: #69b1ff;
  background: rgba(24, 144, 255, 0.1);
}

/* 附件九宫格 */
.attachment-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(116px, 1fr));
  gap: 10px;
}
.attachment-card {
  position: relative;
  background: rgba(255, 255, 255, 0.03);
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 6px;
  overflow: hidden;
}
.att-remove-btn {
  position: absolute;
  top: 4px;
  right: 4px;
  z-index: 4;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  border: none;
  background: rgba(0, 0, 0, 0.65);
  color: rgba(255, 255, 255, 0.8);
  font-size: 10px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  opacity: 0;
  transition: opacity 0.15s, background 0.15s;
}
.attachment-card:hover .att-remove-btn {
  opacity: 1;
}
.att-remove-btn:hover {
  background: #ff4d4f;
  color: #fff;
}
.att-hint-micro {
  font-size: 11px;
  font-weight: 400;
  color: rgba(255, 255, 255, 0.35);
}
.att-toggle-btn {
  font-size: 12px;
  padding: 0 4px;
  height: 24px;
}
.att-more-banner {
  margin-top: 8px;
  padding: 6px 10px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.03);
  border: 1px dashed rgba(255, 255, 255, 0.12);
  text-align: center;
  font-size: 12px;
  color: #69b1ff;
  cursor: pointer;
}
.att-more-banner:hover {
  background: rgba(24, 144, 255, 0.08);
  border-color: rgba(24, 144, 255, 0.4);
}
.attachment-thumbnail {
  position: relative;
  height: 74px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(0, 0, 0, 0.28);
  cursor: pointer;
  overflow: hidden;
}
.thumb-hover-mask {
  position: absolute;
  inset: 0;
  background: rgba(0, 0, 0, 0.5);
  color: #fff;
  font-size: 12px;
  font-weight: 500;
  display: flex;
  align-items: center;
  justify-content: center;
  opacity: 0;
  transition: opacity 0.15s;
}
.attachment-thumbnail:hover .thumb-hover-mask {
  opacity: 1;
}
.thumbnail-img-preview {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.attachment-info {
  padding: 5px 8px;
}
.attachment-name {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.78);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.action-links {
  display: flex;
  gap: 8px;
  margin-top: 2px;
  font-size: 11px;
}
.mini-action-link { color: #40a9ff; }
.mini-download-link { color: rgba(255, 255, 255, 0.52); }
.missing-tag { font-size: 11px; color: #ff4d4f; }

/* 根因与修复记录：开发处理阶段默认直出紧凑 3 行内联输入框 */
.req-hint-badge {
  font-size: 11px;
  font-weight: 500;
  color: #faad14;
  background: rgba(250, 173, 20, 0.12);
  border: 1px solid rgba(250, 173, 20, 0.3);
  padding: 0 6px;
  border-radius: 4px;
  line-height: 18px;
}
.resolution-kv-grid {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 10px;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.025);
  border: 1px solid rgba(255, 255, 255, 0.07);
}
.res-kv-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 3px 4px;
  border-radius: 5px;
  transition: background 0.14s;
}
.res-kv-row:hover,
.res-kv-row:focus-within {
  background: rgba(255, 255, 255, 0.045);
}
.res-kv-label {
  width: 78px;
  flex-shrink: 0;
  padding-top: 4px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
  position: relative;
  padding-left: 10px;
}
.res-kv-label::before {
  content: '';
  position: absolute;
  left: 0;
  top: 9px;
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: rgba(250, 173, 20, 0.65);
}
.res-kv-label.filled::before {
  background: #52c41a;
}
.res-kv-input {
  flex: 1;
  font-size: 12.5px;
  color: rgba(255, 255, 255, 0.88);
  padding: 3px 6px !important;
}
.res-kv-input.code-font {
  font-family: SFMono-Regular, Consolas, Menlo, monospace;
  font-size: 12px;
}

/* 底部常驻 Sticky 评论栏 */
.sticky-composer-dock {
  flex-shrink: 0;
  padding: 10px 18px 12px;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  background: #18181c;
}
.composer-bar-collapsed {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid rgba(255, 255, 255, 0.12);
  color: rgba(255, 255, 255, 0.48);
  font-size: 12.5px;
  cursor: text;
  transition: all 0.15s;
}
.composer-bar-collapsed:hover {
  border-color: rgba(24, 144, 255, 0.5);
  color: rgba(255, 255, 255, 0.78);
  background: rgba(255, 255, 255, 0.06);
}
.composer-footer {
  margin-top: 8px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

/* 右侧 320px 双 Tab 栏 */
.right-side-panel {
  width: 320px;
  flex-shrink: 0;
  border-left: 1px solid rgba(255, 255, 255, 0.08);
  background: #17171a;
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.side-tab-bar {
  display: grid;
  grid-template-columns: 1fr 1fr;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  flex-shrink: 0;
}
.side-tab-btn {
  height: 38px;
  border: none;
  background: transparent;
  color: rgba(255, 255, 255, 0.55);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  border-bottom: 2px solid transparent;
  transition: all 0.15s;
}
.side-tab-btn:hover { color: rgba(255, 255, 255, 0.88); }
.side-tab-btn.active {
  color: #40a9ff;
  border-bottom-color: #1890ff;
  background: rgba(24, 144, 255, 0.06);
}

.side-ai-wrap {
  flex: 1;
  min-height: 0;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.resolution-gate-box {
  margin-bottom: 16px;
  padding-bottom: 10px;
  border-bottom: 1px dashed rgba(255, 255, 255, 0.12);
}
.resolution-gate-tip {
  margin-bottom: 12px;
  font-weight: 500;
  color: #faad14;
}
.loading-state {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 260px;
}
.not-found-fallback {
  display: flex;
  flex-direction: column;
  height: 100%;
}
.fallback-nav-title {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.7);
}
.not-found-body {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 24px;
}
.header-assignee-chip.is-readonly,
.title-display.is-readonly {
  cursor: default;
}
.empty-desc-readonly {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.36);
}
</style>
