<template>
  <div class="wi-detail-core" :class="{ 'is-drawer': mode === 'drawer', 'is-page': mode === 'page' }" @paste="handleGlobalPaste">
    <template v-if="req">
      <!-- ==================== 1. 顶部 44px 导航栏 ==================== -->
      <div class="top-nav">
        <div class="nav-left">
          <a-button v-if="mode === 'page'" type="text" size="small" @click="emit('back')">
            <ArrowLeftOutlined /> 返回
          </a-button>
          <template v-else>
            <a-button v-if="navBackLabel" type="link" size="small" class="back-stack-btn" @click="emit('nav-back')">
              <ArrowLeftOutlined /> {{ navBackLabel }}
            </a-button>
            <div v-else class="drawer-pager">
              <a-tooltip title="上一条 (K)">
                <a-button type="text" size="small" :disabled="!canPrev" @click="emit('prev')"><LeftOutlined /></a-button>
              </a-tooltip>
              <span v-if="indexLabel" class="pager-idx">{{ indexLabel }}</span>
              <a-tooltip title="下一条 (J)">
                <a-button type="text" size="small" :disabled="!canNext" @click="emit('next')"><RightOutlined /></a-button>
              </a-tooltip>
            </div>
          </template>
          <a-divider type="vertical" style="border-color: #333" />
          <a-tooltip title="点击复制需求编号">
            <span class="code-badge" @click="copyCode">{{ req.req_code }} <CopyOutlined class="mini-ic" /></span>
          </a-tooltip>
          <a-tag :color="(req.change_count || 0) > 0 ? 'orange' : 'geekblue'" style="margin: 0; cursor: pointer" @click="scrollToChanges">
            v{{ req.spec_version || 1 }}<template v-if="(req.change_count || 0) > 0"> · 变更 {{ req.change_count }} 次</template>
          </a-tag>
          <a-tag v-if="req.pending_change_count && req.pending_change_count > 0" color="red" style="margin: 0; cursor: pointer" @click="scrollToChanges">
            待确认变更 {{ req.pending_change_count }}
          </a-tag>
          <a-tag v-if="isReadonly" color="default" style="margin: 0">只读视角</a-tag>
          <a-button type="text" size="small" class="ghost-btn" @click="copySummary">
            <ShareAltOutlined /> 复制链接
          </a-button>
        </div>
        <div class="nav-right">
          <button
            v-if="aiEnabled"
            type="button"
            class="ai-nav-btn"
            :class="{ active: rightTab === 'ai' }"
            @click="rightTab = rightTab === 'ai' ? 'props' : 'ai'"
          >
            <RobotOutlined /> AI 分析
          </button>
          <DispatchToClaudeButton
            v-if="aiEnabled"
            entity-type="wi_requirement"
            :entity-ids="[req.id]"
            :entity-title="`${req.req_code} ${req.title}`"
            size="small"
          />
          <a-tooltip v-if="mode === 'drawer'" title="全屏页面打开">
            <a-button type="text" size="small" class="icon-btn" @click="emit('open-fullscreen', req.id)">
              <ExpandOutlined />
            </a-button>
          </a-tooltip>
          <a-dropdown v-if="!isReadonly" placement="bottomRight" :trigger="['click']">
            <a-button type="text" size="small" class="icon-btn"><EllipsisOutlined /></a-button>
            <template #overlay>
              <a-menu>
                <a-menu-item key="split" @click="openSplitModal"><BranchesOutlined /> 智能拆分任务</a-menu-item>
                <a-menu-item v-if="canLaunchSelfTest" key="selftest" @click="openLaunchSelfTestModal"><RocketOutlined /> 发起自测提测单</a-menu-item>
                <a-menu-item key="review" @click="openReviewModal"><AuditOutlined /> 需求评审</a-menu-item>
                <a-menu-item key="change" @click="openChangeModal"><SwapOutlined /> 发起需求变更 (CR)</a-menu-item>
                <a-menu-divider />
                <a-menu-item key="delete" danger @click="confirmDelete"><DeleteOutlined /> 删除需求</a-menu-item>
              </a-menu>
            </template>
          </a-dropdown>
          <a-tooltip v-if="mode === 'drawer'" title="关闭 (Esc)">
            <a-button type="text" size="small" class="icon-btn" @click="emit('close')"><CloseOutlined /></a-button>
          </a-tooltip>
        </div>
      </div>

      <!-- ==================== 2. 双栏工作台主体 ==================== -->
      <div class="split-body">
        <!-- 左侧主工作区（65%） -->
        <div class="main-col">
          <!-- 父需求面包屑 -->
          <div v-if="req.parent_code" class="parent-crumb">
            <span>所属父需求：</span>
            <a @click="openRelatedReq(req.parent_id!)">{{ req.parent_code }} · {{ req.parent_title }}</a>
          </div>

          <!-- 标题就地编辑 -->
          <div class="title-area">
            <a-input
              v-if="editingTitle"
              v-model:value="titleDraft"
              size="large"
              @press-enter="saveTitle"
              @blur="saveTitle"
              @keydown.esc.stop="editingTitle = false"
            />
            <div v-else class="title-display" @click="!isReadonly && startEditTitle()">
              <span>{{ req.title }}</span>
              <EditOutlined v-if="!isReadonly" class="title-edit-ic" />
            </div>
          </div>

          <!-- 状态流转（柔性自由切换 + 推荐下一步）与快捷动作条 -->
          <div class="status-action-bar">
            <a-select
              :value="req.status"
              size="small"
              style="width: 112px"
              :disabled="isReadonly"
              @change="(v: any) => patchField({ status: String(v) })"
            >
              <a-select-option v-for="s in REQ_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
            </a-select>
            <a-button
              v-if="!isReadonly && nextStatusAction"
              type="primary"
              size="small"
              @click="patchField({ status: nextStatusAction.value })"
            >
              → {{ nextStatusAction.label }}
            </a-button>
            <a-button
              v-if="!isReadonly && canLaunchSelfTest"
              type="primary"
              ghost
              size="small"
              @click="openLaunchSelfTestModal"
            >
              <RocketOutlined /> 发起自测提测
            </a-button>
            <a-button v-if="!isReadonly" size="small" @click="openReviewModal">
              <AuditOutlined /> 评审（{{ reviewLabel }}）
            </a-button>
            <a-button v-if="!isReadonly" size="small" @click="openChangeModal">
              <SwapOutlined /> 发起变更
            </a-button>
            <a-tag :color="req.priority === 'P0' ? 'red' : req.priority === 'P1' ? 'orange' : 'blue'" style="margin: 0">{{ req.priority }}</a-tag>
            <a-tag v-if="req.is_scope_change" color="volcano" style="margin: 0">基线后插单</a-tag>
            <a-tag v-if="req.is_overdue" color="error" style="margin: 0">已逾期</a-tag>
          </div>

          <!-- 需求详细描述（富文本图文粘贴 + 点击放大） -->
          <section class="card-block">
            <div class="block-head">
              <span class="block-title">需求说明与业务背景</span>
              <a-space v-if="!isReadonly" :size="6">
                <a-button v-if="!editingDesc" type="link" size="small" @click="startEditDesc"><EditOutlined /> 编辑说明</a-button>
                <template v-else>
                  <a-button size="small" @click="editingDesc = false">取消</a-button>
                  <a-button type="primary" size="small" :loading="savingDesc" @click="saveDesc">保存</a-button>
                </template>
              </a-space>
            </div>
            <div v-if="editingDesc" class="desc-editor">
              <MentionEditor v-model:content="descDraft" :users="mentionUsers" placeholder="输入需求背景、交互规则、异常兜底，支持 Ctrl+V 粘贴原型截图..." />
            </div>
            <div v-else class="rich-view" @click="handleRichClick">
              <div v-if="req.description" v-html="safeDescHtml" />
              <div v-else class="empty-hint" @click="!isReadonly && startEditDesc()">暂无详细说明，点击补充需求背景与业务规则...</div>
            </div>
          </section>

          <!-- 附件区（拖拽 / Ctrl+V 粘贴 / 图片视频灯箱预览） -->
          <section class="card-block" @dragover.prevent @drop.prevent="handleFileDrop">
            <div class="block-head">
              <span class="block-title">附件资料（{{ (req.attachments || []).length }}）</span>
              <label v-if="!isReadonly" class="upload-trigger">
                <PaperClipOutlined /> {{ uploadingAtt ? '上传中...' : '添加附件（支持拖拽 / Ctrl+V）' }}
                <input type="file" multiple style="display: none" @change="handleFileInput" />
              </label>
            </div>
            <div v-if="(req.attachments || []).length" class="att-grid">
              <div v-for="(att, idx) in req.attachments" :key="att.url + idx" class="att-chip">
                <img v-if="isImageAtt(att)" :src="att.url" class="att-thumb" @click="openImagePreview(att.url)" />
                <div v-else class="att-icon" @click="openAttachment(att)">
                  <PlayCircleOutlined v-if="isVideoAtt(att)" />
                  <FileOutlined v-else />
                </div>
                <div class="att-info" @click="openAttachment(att)">
                  <div class="att-name" :title="att.filename">{{ att.filename }}</div>
                  <div class="att-meta">{{ formatSize(att.size) }}</div>
                </div>
                <a-button v-if="!isReadonly" type="text" size="small" danger @click="removeAttachment(idx)">×</a-button>
              </div>
            </div>
            <div v-else class="empty-hint">可拖拽原型图、PRD 文件或直接 Ctrl+V 粘贴截图到此区域</div>
          </section>

          <!-- 验收标准（DoD）清单 -->
          <section class="card-block">
            <div class="block-head">
              <span class="block-title">
                验收标准（DoD）
                <span class="mini-stat">{{ req.acceptance_done || 0 }}/{{ req.acceptance_total || 0 }}</span>
              </span>
            </div>
            <div class="dod-list">
              <div v-for="(ac, idx) in acItems" :key="ac.id || idx" class="dod-row">
                <a-checkbox :checked="Boolean(ac.done)" :disabled="isReadonly" @change="toggleAc(idx)">
                  <span :class="{ 'line-done': ac.done }">{{ ac.title }}</span>
                </a-checkbox>
                <a-button v-if="!isReadonly" type="text" size="small" danger @click="removeAc(idx)">×</a-button>
              </div>
              <div v-if="!isReadonly" class="inline-mini-add">
                <a-input v-model:value="newAcTitle" size="small" placeholder="+ 添加一条可验证的验收标准，按 Enter 保存" @press-enter="addAc" />
                <a-button size="small" @click="addAc">添加</a-button>
              </div>
            </div>
          </section>

          <!-- 子需求（Epic）与研/测子任务 -->
          <section class="card-block">
            <div class="block-head">
              <span class="block-title">
                研/测执行子任务（{{ req.task_done }}/{{ req.task_total }}）
                <a-tag v-if="(req.tasks_hours_total || 0) > 0" color="geekblue" style="margin-left: 6px">汇总 {{ req.tasks_hours_total }}h</a-tag>
              </span>
              <a-space v-if="!isReadonly" :size="6">
                <a-button v-if="req.req_type === 'epic' || (req.children || []).length > 0" size="small" @click="addingChildReq = !addingChildReq">
                  + 子需求
                </a-button>
                <a-button size="small" @click="openSplitModal"><BranchesOutlined /> 智能拆任务</a-button>
              </a-space>
            </div>
            <div v-if="req.req_type === 'epic' || (req.children || []).length > 0 || addingChildReq" class="sub-req-box">
              <div class="sub-label">下属子需求（{{ (req.children || []).length }}）</div>
              <div v-for="ch in req.children || []" :key="ch.id" class="sub-line" style="cursor: pointer" @click="openRelatedReq(ch.id)">
                <a-tag color="purple" style="margin: 0">{{ ch.req_code }}</a-tag>
                <span class="sub-title">{{ ch.title }}</span>
                <span class="sub-meta">{{ ch.owner?.full_name || ch.owner?.username || '-' }} · {{ ch.estimate_hours || 0 }}h</span>
                <a-tag size="small" style="margin: 0">{{ statusLabel(ch.status) }}</a-tag>
              </div>
              <div v-if="!isReadonly && (addingChildReq || req.req_type === 'epic')" class="inline-mini-add">
                <a-input v-model:value="newChildReqTitle" size="small" placeholder="+ 在此 Epic 下快速新建子需求 (Story)，按 Enter 保存..." @press-enter="createChildRequirement" />
                <a-button size="small" type="primary" ghost :loading="creatingChildReq" @click="createChildRequirement">新建子需求</a-button>
              </div>
            </div>
            <div class="sub-task-list">
              <div v-for="t in req.tasks_preview || []" :key="t.id" class="sub-line" :style="{ paddingLeft: `${((t.depth || 1) - 1) * 18 + 8}px` }">
                <a-tag :color="t.task_type === 'test' ? 'purple' : 'blue'" style="margin: 0; cursor: pointer" @click="openSubTask(t.id)">
                  {{ t.task_code }}
                </a-tag>
                <span v-if="(t.depth || 1) > 1" class="depth-tag">L{{ t.depth }}</span>
                <a class="sub-title" @click="openSubTask(t.id)">{{ t.title }}</a>
                <a-tag v-if="t.is_blocked" color="red" style="margin: 0">阻塞</a-tag>
                <span class="sub-meta">{{ t.assignee?.full_name || t.assignee?.username || '未指派' }} · {{ t.estimate_hours ?? 0 }}h</span>
                <a-select
                  :value="t.status"
                  size="small"
                  style="width: 96px"
                  :disabled="isReadonly"
                  @change="(v: any) => quickUpdateTaskStatus(t, String(v))"
                >
                  <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
                </a-select>
              </div>
              <div v-if="!isReadonly" class="inline-mini-add">
                <a-select v-model:value="quickSubType" size="small" style="width: 92px" :options="TASK_TYPE_OPTIONS" />
                <a-input v-model:value="quickSubTitle" size="small" placeholder="+ 快速创建关联子任务按 Enter..." @press-enter="createQuickSubTask" />
                <a-input-number v-model:value="quickSubHours" size="small" :min="0.5" :step="2" style="width: 72px" placeholder="工时h" />
                <a-button size="small" type="primary" ghost :loading="creatingSub" @click="createQuickSubTask">添加</a-button>
              </div>
            </div>
          </section>

          <!-- 需求变更管理（CR 变更单 + Diff 对比 + 确认生效） -->
          <section ref="changesSectionRef" class="card-block">
            <div class="block-head">
              <span class="block-title">
                需求变更管理（CR · {{ (req.changes || []).length }}）
                <a-tag v-if="(req.pending_change_count || 0) > 0" color="red" style="margin-left: 6px">{{ req.pending_change_count }} 待确认</a-tag>
              </span>
              <a-button v-if="!isReadonly" size="small" type="primary" ghost @click="openChangeModal">
                <SwapOutlined /> 发起需求变更
              </a-button>
            </div>
            <div v-if="(req.changes || []).length" class="cr-list">
              <div v-for="ch in req.changes" :key="ch.id" class="cr-card">
                <div class="cr-head">
                  <a-space :size="6" wrap>
                    <a-tag color="orange" style="margin: 0">{{ ch.change_code }}</a-tag>
                    <a-tag style="margin: 0">{{ ch.change_type_label }}</a-tag>
                    <a-tag :color="ch.status === 'approved' ? 'green' : ch.status === 'rejected' ? 'red' : 'processing'" style="margin: 0">
                      {{ ch.status === 'approved' ? '已生效' : ch.status === 'rejected' ? '已驳回' : '待确认' }}
                    </a-tag>
                    <span v-if="ch.impact_hours != null" class="impact-pill">工时 {{ ch.impact_hours >= 0 ? '+' : '' }}{{ ch.impact_hours }}h</span>
                    <span v-if="ch.impact_days != null" class="impact-pill">排期 {{ ch.impact_days >= 0 ? '+' : '' }}{{ ch.impact_days }}天</span>
                  </a-space>
                  <span class="sub-meta">{{ ch.proposer?.full_name || ch.proposer?.username }} · {{ ch.created_at ? dayjs(ch.created_at).format('MM-DD HH:mm') : '' }}</span>
                </div>
                <div class="cr-reason"><strong>变更原因：</strong>{{ ch.reason }}</div>
                <div v-if="ch.impact_summary" class="cr-impact"><strong>影响评估：</strong>{{ ch.impact_summary }}</div>

                <!-- 前后快照 Diff 对比表（完整覆盖 8 类规格字段） -->
                <div v-if="buildChangeDiffs(ch).length" class="cr-diff-table">
                  <div v-for="d in buildChangeDiffs(ch)" :key="d.field" class="diff-row">
                    <span class="diff-field">{{ d.label }}</span>
                    <span class="diff-old">{{ d.before }}</span>
                    <span class="diff-arrow">→</span>
                    <span class="diff-new">{{ d.after }}</span>
                  </div>
                </div>

                <div v-if="ch.status === 'pending' && !isReadonly" class="cr-actions">
                  <a-button size="small" type="primary" @click="openDecideModal(ch, 'approved')">确认生效并通知研测</a-button>
                  <a-button size="small" danger ghost @click="openDecideModal(ch, 'rejected')">驳回变更</a-button>
                </div>
                <div v-else-if="ch.approve_note" class="sub-meta" style="margin-top: 4px">
                  处理人 {{ ch.approver?.full_name || ch.approver?.username }}：{{ ch.approve_note }}
                </div>
              </div>
            </div>
            <div v-else class="empty-hint">当前需求尚未发生正式变更（规格 v{{ req.spec_version || 1 }}）。涉及范围、验收口径或排期调整时，点击右上角「发起需求变更」自动留痕并通知研测。</div>
          </section>

          <!-- 全链路追溯（用例覆盖 / 自测单 / 缺陷 / 通用关联 Links） -->
          <section class="card-block">
            <a-tabs v-model:activeKey="traceTab" size="small">
              <a-tab-pane key="cases" :tab="`测试用例 (${req.case_passed || 0}/${req.case_total || 0})`">
                <div v-if="(req.linked_cases || []).length" class="trace-list">
                  <div v-for="c in req.linked_cases" :key="c.id" class="sub-line">
                    <a-tag color="cyan">{{ c.case_number }}</a-tag>
                    <span class="sub-title">{{ c.title }}</span>
                    <a-tag :color="c.latest_status === 'pass' ? 'green' : c.latest_status === 'fail' ? 'red' : c.latest_status === 'blocked' ? 'orange' : 'default'">
                      {{ c.latest_status === 'pass' ? '通过' : c.latest_status === 'fail' ? '失败' : c.latest_status === 'blocked' ? '阻塞' : '未执行' }}
                    </a-tag>
                  </div>
                </div>
                <div v-else class="empty-hint">暂无关联测试用例（可在测试管理用例库将用例绑定至 {{ req.req_code }}）</div>
              </a-tab-pane>
              <a-tab-pane key="self_tests" :tab="`研发自测 (${(req.linked_self_tests || []).length})`">
                <div v-if="(req.linked_self_tests || []).length" class="trace-list">
                  <div v-for="st in req.linked_self_tests" :key="st.id" class="sub-line" style="cursor: pointer" @click="router.push(`/testing/self-tests/${st.id}`)">
                    <a-tag color="purple">{{ st.self_test_code }}</a-tag>
                    <span class="sub-title">{{ st.name }}</span>
                    <a-tag>{{ st.status }}</a-tag>
                  </div>
                </div>
                <div v-else class="empty-hint">
                  暂无关联研发自测提测单
                  <a-button v-if="!isReadonly && canLaunchSelfTest" type="link" size="small" @click="openLaunchSelfTestModal">+ 立即发起提测</a-button>
                </div>
              </a-tab-pane>
              <a-tab-pane key="defects" :tab="`关联缺陷 (${req.defect_total})`">
                <div v-if="(req.linked_defects || []).length" class="trace-list">
                  <div v-for="d in req.linked_defects" :key="d.id" class="sub-line" style="cursor: pointer" @click="router.push(`/defects/${d.id}`)">
                    <a-tag color="red">{{ d.defect_num }}</a-tag>
                    <span class="sub-title">{{ d.title }}</span>
                    <a-tag :color="d.severity === 'P0' ? 'red' : 'orange'">{{ d.severity }}</a-tag>
                    <a-tag>{{ d.status }}</a-tag>
                  </div>
                </div>
                <div v-else class="empty-hint">暂无关联缺陷</div>
              </a-tab-pane>
              <a-tab-pane key="links" :tab="`外部文档/关联 (${(req.links || []).length + (req.linked_doc ? 1 : 0)})`">
                <div v-if="req.linked_doc" class="sub-line" style="margin-bottom: 6px">
                  <a-tag color="blue">PRD 文档</a-tag>
                  <a v-if="req.linked_doc.link" :href="req.linked_doc.link" target="_blank" rel="noopener" class="sub-title">
                    {{ req.linked_doc.code ? `[${req.linked_doc.code}] ` : '' }}{{ req.linked_doc.title }}
                  </a>
                  <span v-else class="sub-title">{{ req.linked_doc.code ? `[${req.linked_doc.code}] ` : '' }}{{ req.linked_doc.title }}</span>
                </div>
                <div v-for="lk in req.links || []" :key="lk.id" class="sub-line">
                  <a-tag style="margin: 0">{{ linkRelationLabel(lk.relation_type) }}</a-tag>
                  <a-tag color="geekblue" style="margin: 0">{{ linkTypeLabel(lk.target_type) }}</a-tag>
                  <a v-if="lk.target_meta?.url" :href="lk.target_meta.url" target="_blank" rel="noopener" class="sub-title">{{ lk.target_meta?.title || lk.target_id }}</a>
                  <a v-else-if="['requirement', 'task', 'defect'].includes(lk.target_type)" class="sub-title" style="cursor: pointer; color: #60a5fa" @click="navigateLinkTarget(lk)">
                    {{ lk.target_meta?.title || lk.target_id }}
                  </a>
                  <span v-else class="sub-title">{{ lk.target_meta?.title || lk.target_id }}</span>
                  <a-button v-if="!isReadonly" type="text" size="small" danger @click="removeLink(lk.id)">×</a-button>
                </div>
                <div v-if="!isReadonly" class="inline-mini-add" style="margin-top: 6px; flex-wrap: wrap">
                  <a-select v-model:value="newLinkRelation" size="small" style="width: 108px" :options="LINK_RELATION_OPTIONS" />
                  <a-select v-model:value="newLinkType" size="small" style="width: 102px" @change="onLinkTypeChange">
                    <a-select-option value="requirement">关联需求</a-select-option>
                    <a-select-option value="task">关联任务</a-select-option>
                    <a-select-option value="defect">关联缺陷</a-select-option>
                    <a-select-option value="document">原型/链接</a-select-option>
                    <a-select-option value="commit">Git提交</a-select-option>
                  </a-select>
                  <template v-if="['requirement', 'task', 'defect'].includes(newLinkType)">
                    <a-select
                      v-model:value="selectedLinkEntityId"
                      size="small"
                      show-search
                      allow-clear
                      :filter-option="false"
                      :options="linkEntityOptions"
                      placeholder="输入编号或关键字搜索选择..."
                      style="flex: 1; min-width: 210px"
                      @search="searchLinkEntities"
                      @focus="() => !linkEntityOptions.length && searchLinkEntities('')"
                    />
                  </template>
                  <template v-else>
                    <a-input v-model:value="newLinkTitle" size="small" placeholder="标题或说明" style="width: 145px" />
                    <a-input v-model:value="newLinkTarget" size="small" placeholder="URL 链接或 Commit SHA" style="flex: 1; min-width: 160px" @press-enter="addLink" />
                  </template>
                  <a-button size="small" type="primary" ghost @click="addLink">关联</a-button>
                </div>
              </a-tab-pane>
            </a-tabs>
          </section>

          <!-- 动态与 3 级线程评论 -->
          <WorkItemActivityStream
            entity-type="requirement"
            :entity-id="req.id"
            :comments="comments"
            :histories="req.histories || []"
            :users="users"
            :readonly="isReadonly"
            @refresh="reloadAll"
            @preview-image="openImagePreview"
          />
        </div>

        <!-- 右侧双 Tab 面板（35%：属性 / AI 助手） -->
        <aside class="side-col">
          <div class="side-tabs">
            <button type="button" class="side-tab-btn" :class="{ active: rightTab === 'props' }" @click="rightTab = 'props'">属性与排期</button>
            <button v-if="aiEnabled" type="button" class="side-tab-btn" :class="{ active: rightTab === 'ai' }" @click="rightTab = 'ai'">
              <RobotOutlined /> AI 助手
            </button>
          </div>

          <div v-if="rightTab === 'props'" class="props-pane">
            <div class="prop-item">
              <label>归属项目（可选，留空归入公共需求池）</label>
              <a-select :value="req.project_id || undefined" size="small" allow-clear show-search option-filter-prop="label" placeholder="未立项公共需求池" :disabled="isReadonly" @change="(v: any) => onProjectChange(v || null)">
                <a-select-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
              </a-select>
            </div>
            <div class="prop-item">
              <label>上级父需求（Epic）</label>
              <a-select
                :value="req.parent_id || undefined"
                size="small"
                allow-clear
                show-search
                option-filter-prop="label"
                placeholder="无（作为顶级需求）"
                :disabled="isReadonly"
                @change="(v: any) => patchField({ parent_id: v || null })"
              >
                <a-select-option v-for="pr in parentReqCandidates" :key="pr.id" :value="pr.id" :label="`${pr.req_code} ${pr.title}`">
                  {{ pr.req_code }} · {{ pr.title }}
                </a-select-option>
              </a-select>
            </div>
            <div class="prop-item">
              <label>关联 PRD 需求文档</label>
              <div style="display: flex; gap: 4px">
                <a-select
                  :value="req.requirement_doc_id || undefined"
                  size="small"
                  allow-clear
                  show-search
                  option-filter-prop="label"
                  placeholder="不关联 PRD 文档"
                  style="flex: 1; min-width: 0"
                  :disabled="isReadonly"
                  @change="(v: any) => patchField({ requirement_doc_id: v || null })"
                >
                  <a-select-option v-for="d in prdDocs" :key="d.id" :value="d.id" :label="`${d.code || ''} ${d.title}`">
                    {{ d.code ? `[${d.code}] ` : '' }}{{ d.title }}
                  </a-select-option>
                </a-select>
                <a-button v-if="req.linked_doc?.link" size="small" :href="req.linked_doc.link" target="_blank"><LinkOutlined /></a-button>
              </div>
            </div>
            <div v-if="req.project_id" class="prop-grid-2">
              <div class="prop-item">
                <label>关联版本</label>
                <a-select :value="req.version_id || undefined" size="small" allow-clear placeholder="不关联" :disabled="isReadonly" @change="(v: any) => patchField({ version_id: v || null })">
                  <a-select-option v-for="v in projVersions" :key="v.id" :value="v.id">{{ v.version_number }}</a-select-option>
                </a-select>
              </div>
              <div class="prop-item">
                <label>所属迭代</label>
                <a-select :value="req.sprint_id || undefined" size="small" allow-clear placeholder="需求池" :disabled="isReadonly" @change="(v: any) => patchField({ sprint_id: v || null })">
                  <a-select-option v-for="sp in projSprints" :key="sp.id" :value="sp.id">{{ sp.name }}</a-select-option>
                </a-select>
              </div>
            </div>
            <div v-if="req.project_id" class="prop-item">
              <label>关联里程碑</label>
              <a-select :value="req.milestone_id || undefined" size="small" allow-clear placeholder="不挂节点" :disabled="isReadonly" @change="(v: any) => patchField({ milestone_id: v || null })">
                <a-select-option v-for="ms in projMilestones" :key="ms.id" :value="ms.id">{{ ms.name }}</a-select-option>
              </a-select>
            </div>

            <div class="prop-grid-2">
              <div class="prop-item">
                <label>需求类型</label>
                <a-select :value="req.req_type" size="small" :disabled="isReadonly" @change="(v: any) => patchField({ req_type: String(v) })">
                  <a-select-option v-for="o in REQ_TYPE_OPTIONS" :key="o.value" :value="o.value">{{ o.label }}</a-select-option>
                </a-select>
              </div>
              <div class="prop-item">
                <label>优先级</label>
                <a-select :value="req.priority" size="small" :disabled="isReadonly" @change="(v: any) => patchField({ priority: String(v) })">
                  <a-select-option value="P0">P0</a-select-option>
                  <a-select-option value="P1">P1</a-select-option>
                  <a-select-option value="P2">P2</a-select-option>
                  <a-select-option value="P3">P3</a-select-option>
                </a-select>
              </div>
              <div class="prop-item">
                <label>需求来源</label>
                <a-select :value="req.source || 'product_plan'" size="small" :disabled="isReadonly" @change="(v: any) => patchField({ source: String(v) })">
                  <a-select-option v-for="o in REQ_SOURCE_OPTIONS" :key="o.value" :value="o.value">{{ o.label }}</a-select-option>
                </a-select>
              </div>
              <div class="prop-item">
                <label>业务价值</label>
                <a-select :value="req.business_value || 'medium'" size="small" :disabled="isReadonly" @change="(v: any) => patchField({ business_value: String(v) })">
                  <a-select-option v-for="o in REQ_VALUE_OPTIONS" :key="o.value" :value="o.value">{{ o.label }}</a-select-option>
                </a-select>
              </div>
            </div>

            <a-divider style="margin: 8px 0; border-color: #2b2b2b" />

            <div class="prop-item">
              <label>产品 / 总负责人</label>
              <a-select :value="req.owner_id || undefined" size="small" allow-clear show-search option-filter-prop="label" :disabled="isReadonly" @change="(v: any) => patchField({ owner_id: v || null })">
                <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
              </a-select>
            </div>
            <div class="prop-grid-2">
              <div class="prop-item">
                <label>研发负责人</label>
                <a-select :value="req.dev_owner_id || undefined" size="small" allow-clear show-search option-filter-prop="label" :disabled="isReadonly" @change="(v: any) => patchField({ dev_owner_id: v || null })">
                  <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
                </a-select>
              </div>
              <div class="prop-item">
                <label>测试负责人</label>
                <a-select :value="req.qa_owner_id || undefined" size="small" allow-clear show-search option-filter-prop="label" :disabled="isReadonly" @change="(v: any) => patchField({ qa_owner_id: v || null })">
                  <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
                </a-select>
              </div>
            </div>
            <div class="prop-item">
              <label>关注人（变更时同步通知）</label>
              <a-select
                v-model:value="watchersDraft"
                mode="multiple"
                size="small"
                allow-clear
                show-search
                option-filter-prop="label"
                :disabled="isReadonly"
                @dropdown-visible-change="(open: boolean) => { watchersOpen = open; if (!open) commitArrayField('watcher_ids', watchersDraft, req?.watcher_ids || []) }"
                @change="() => { if (!watchersOpen) commitArrayField('watcher_ids', watchersDraft, req?.watcher_ids || []) }"
              >
                <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
              </a-select>
            </div>

            <a-divider style="margin: 8px 0; border-color: #2b2b2b" />

            <div class="prop-grid-2">
              <div class="prop-item">
                <label>预估工时 (h)</label>
                <a-input-number
                  v-model:value="estHoursDraft"
                  size="small"
                  :min="0"
                  :step="4"
                  :disabled="isReadonly"
                  style="width: 100%"
                  @blur="commitEstHours"
                  @press-enter="commitEstHours"
                />
              </div>
              <div class="prop-item">
                <label>子任务汇总</label>
                <div class="static-val">{{ req.tasks_hours_total || 0 }}h（{{ req.task_done }}/{{ req.task_total }} 项）</div>
              </div>
              <div class="prop-item">
                <label>计划开始</label>
                <a-input :value="req.planned_start || ''" type="date" size="small" :disabled="isReadonly" @change="(e: any) => patchField({ planned_start: e.target.value || null })" />
              </div>
              <div class="prop-item">
                <label>计划截止</label>
                <a-input :value="req.planned_end || ''" type="date" size="small" :disabled="isReadonly" @change="(e: any) => patchField({ planned_end: e.target.value || null })" />
              </div>
            </div>

            <div class="prop-item">
              <label>涉及端侧</label>
              <a-select
                v-model:value="platformsDraft"
                mode="multiple"
                size="small"
                :options="PLATFORM_TAG_OPTIONS"
                :disabled="isReadonly"
                @dropdown-visible-change="(open: boolean) => { platformsOpen = open; if (!open) commitArrayField('platform_tags', platformsDraft, req?.platform_tags || []) }"
                @change="() => { if (!platformsOpen) commitArrayField('platform_tags', platformsDraft, req?.platform_tags || []) }"
              />
            </div>
            <div class="prop-item">
              <label>自定义标签</label>
              <a-select
                v-model:value="tagsDraft"
                mode="tags"
                size="small"
                placeholder="输入标签按回车"
                :disabled="isReadonly"
                @dropdown-visible-change="(open: boolean) => { tagsOpen = open; if (!open) commitArrayField('tags', tagsDraft, req?.tags || []) }"
                @change="() => { if (!tagsOpen) commitArrayField('tags', tagsDraft, req?.tags || []) }"
              />
            </div>

            <!-- 评审记录卡 -->
            <div class="review-box">
              <div class="rb-head">
                <span>需求评审</span>
                <a-tag :color="reviewColor" style="margin: 0">{{ reviewLabel }}</a-tag>
              </div>
              <div v-if="req.reviewed_by" class="rb-meta">
                {{ req.reviewed_by.full_name || req.reviewed_by.username }} · {{ req.reviewed_at ? dayjs(req.reviewed_at).format('MM-DD HH:mm') : '' }}
              </div>
              <div v-if="req.review_note" class="rb-note">{{ req.review_note }}</div>
            </div>
          </div>

          <div v-else-if="aiEnabled && rightTab === 'ai'" class="ai-pane">
            <EntityAiPanel
              entity-type="wi_requirement"
              :entity-id="req.id"
              :entity-title="`${req.req_code} ${req.title}`"
              :project-id="req.project_id || undefined"
              @draft-executed="reloadAll"
              @close-requested="rightTab = 'props'"
            />
          </div>
        </aside>
      </div>
    </template>

    <!-- 加载中 / 404 兜底态（永不卡死无按钮空白抽屉） -->
    <div v-else class="fallback-state">
      <a-spin v-if="loading" tip="加载需求详情中..." />
      <template v-else>
        <a-empty description="需求不存在或无访问权限" />
        <a-button style="margin-top: 12px" @click="mode === 'drawer' ? emit('close') : emit('back')">
          {{ mode === 'drawer' ? '关闭抽屉' : '返回需求池' }}
        </a-button>
      </template>
    </div>

    <!-- 媒体灯箱 -->
    <WorkItemMediaPreview ref="mediaPreviewRef" />

    <!-- 需求评审弹窗 -->
    <a-modal v-model:open="reviewModalOpen" title="提交需求评审结论" :confirm-loading="submittingReview" @ok="submitReview">
      <a-form layout="vertical" size="small">
        <a-form-item label="评审结论">
          <a-radio-group v-model:value="reviewForm.review_status">
            <a-radio-button value="approved">✅ 评审通过</a-radio-button>
            <a-radio-button value="changes_requested">⚠️ 需补充修改</a-radio-button>
            <a-radio-button value="rejected">❌ 不通过 / 拒绝</a-radio-button>
          </a-radio-group>
        </a-form-item>
        <a-form-item label="评审意见 / 风险备注">
          <a-textarea v-model:value="reviewForm.review_note" :rows="3" placeholder="记录边界约定、性能指标或驳回原因..." />
        </a-form-item>
        <a-checkbox v-model:checked="reviewForm.auto_transition">评审通过时自动将草稿/评审中流转至「待研发」（仍可随时手动改态）</a-checkbox>
      </a-form>
    </a-modal>

    <!-- 需求变更管理（CR）弹窗（支持标题/优先级/工时/排期/端侧/需求正文/验收标准全量 Diff 快照） -->
    <a-modal v-model:open="changeModalOpen" title="发起需求变更 (CR)" width="740px" :confirm-loading="submittingChange" @ok="submitChange">
      <a-form layout="vertical" size="small">
        <div style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 10px">
          <a-form-item label="变更类型" required>
            <a-select v-model:value="changeForm.change_type" :options="REQ_CHANGE_TYPE_OPTIONS" />
          </a-form-item>
          <a-form-item label="预计工时影响 (h)">
            <a-input-number v-model:value="changeForm.impact_hours" :step="2" style="width: 100%" placeholder="如 +8 / -4" />
          </a-form-item>
          <a-form-item label="预计排期影响 (天)">
            <a-input-number v-model:value="changeForm.impact_days" style="width: 100%" placeholder="如 +2" />
          </a-form-item>
        </div>
        <a-form-item label="变更原因（必填）" required>
          <a-textarea v-model:value="changeForm.reason" :rows="2" placeholder="说明为什么变更（如客户评审新增安全校验、上游接口协议变动...）" />
        </a-form-item>
        <a-form-item label="影响范围评估">
          <a-input v-model:value="changeForm.impact_summary" placeholder="说明受影响的端侧、已有子任务或测试用例范围" />
        </a-form-item>
        <a-divider style="margin: 8px 0">变更后目标规格（仅修改需要调整的字段，自动与变更前快照生成 Diff）</a-divider>
        <div style="display: grid; grid-template-columns: 2fr 1fr; gap: 10px">
          <a-form-item label="变更后标题">
            <a-input v-model:value="changeForm.title" />
          </a-form-item>
          <a-form-item label="涉及端侧">
            <a-select v-model:value="changeForm.platform_tags" mode="multiple" :options="PLATFORM_TAG_OPTIONS" />
          </a-form-item>
        </div>
        <div style="display: grid; grid-template-columns: 1fr 1fr 1fr 1fr; gap: 8px">
          <a-form-item label="优先级">
            <a-select v-model:value="changeForm.priority">
              <a-select-option value="P0">P0</a-select-option>
              <a-select-option value="P1">P1</a-select-option>
              <a-select-option value="P2">P2</a-select-option>
              <a-select-option value="P3">P3</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="预估工时 (h)">
            <a-input-number v-model:value="changeForm.estimate_hours" :min="0" :step="4" style="width: 100%" />
          </a-form-item>
          <a-form-item label="计划开始">
            <a-input v-model:value="changeForm.planned_start" type="date" />
          </a-form-item>
          <a-form-item label="计划截止">
            <a-input v-model:value="changeForm.planned_end" type="date" />
          </a-form-item>
        </div>
        <a-form-item label="变更后需求说明与业务规则">
          <MentionEditor v-model:content="changeForm.description" :users="mentionUsers" placeholder="调整需求正文、交互细节或异常规则..." />
        </a-form-item>
        <a-form-item label="变更后验收标准（DoD）">
          <div class="dod-list" style="max-height: 150px; overflow-y: auto">
            <div v-for="(item, idx) in changeForm.acceptance_criteria" :key="item.id || idx" class="dod-row">
              <a-input v-model:value="item.title" size="small" style="flex: 1; margin-right: 6px" />
              <a-button type="text" size="small" danger @click="changeForm.acceptance_criteria.splice(idx, 1)">×</a-button>
            </div>
            <div class="inline-mini-add">
              <a-input v-model:value="crNewAcTitle" size="small" placeholder="+ 新增或调整验收标准条目，按 Enter 添加" @press-enter="addCrAcItem" />
              <a-button size="small" @click="addCrAcItem">添加</a-button>
            </div>
          </div>
        </a-form-item>
        <a-form-item label="生效策略">
          <a-radio-group v-model:value="changeForm.apply_immediately">
            <a-radio :value="true">直接生效、升级规格版本并自动通知研测及子任务责任人</a-radio>
            <a-radio :value="false">提交为「待确认变更」，经确认后再回写生效</a-radio>
          </a-radio-group>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 需求变更（CR）审批确认 / 驳回弹窗（支持填写审批/驳回说明） -->
    <a-modal
      v-model:open="decideModalOpen"
      :title="decideDecision === 'approved' ? `确认生效 ${decideTargetChange?.change_code}` : `驳回变更 ${decideTargetChange?.change_code}`"
      :confirm-loading="submittingDecide"
      @ok="confirmDecideChange"
    >
      <a-form layout="vertical" size="small">
        <p style="font-size: 12px; color: rgba(255,255,255,0.65); margin-bottom: 10px">
          {{ decideDecision === 'approved'
            ? '确认后将自动把变更后的规格回写到当前需求、升级规格版本号，并推送通知给研发/测试负责人及所有活跃子任务责任人。'
            : '驳回后当前需求保持原规格不变，并将驳回原因通知给变更发起人。' }}
        </p>
        <a-form-item :label="decideDecision === 'rejected' ? '驳回原因（必填）' : '确认备注（可选）'" :required="decideDecision === 'rejected'">
          <a-textarea v-model:value="decideNote" :rows="3" :placeholder="decideDecision === 'rejected' ? '请说明驳回原因或调整建议...' : '可选：补充排期或测试回归注意事项...'" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 一键发起研发自测准入单弹窗 -->
    <a-modal
      v-model:open="selfTestModalOpen"
      title="发起研发自测准入单（自动流转提测并带入需求关联用例）"
      :confirm-loading="creatingSelfTest"
      @ok="confirmLaunchSelfTest"
    >
      <a-form layout="vertical" size="small">
        <a-form-item label="自测提测单名称" required>
          <a-input v-model:value="selfTestForm.name" />
        </a-form-item>
        <a-form-item label="关联测试计划（默认匹配当前项目活跃测试计划，同步通知测试负责人验收）">
          <a-select v-model:value="selfTestForm.plan_id" allow-clear placeholder="自动匹配活跃测试计划">
            <a-select-option v-for="p in projectPlans" :key="p.id" :value="p.id">
              {{ p.plan_code }} · {{ p.name }}
            </a-select-option>
          </a-select>
        </a-form-item>
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px">
          <a-form-item label="提测端侧">
            <a-select v-model:value="selfTestForm.platform_type">
              <a-select-option value="web">Web 前端</a-select-option>
              <a-select-option value="android">Android</a-select-option>
              <a-select-option value="ios">iOS</a-select-option>
              <a-select-option value="api">后端接口</a-select-option>
              <a-select-option value="mixed">多端联调</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="提测分支 / 包版本 / 构建号">
            <a-input v-model:value="selfTestForm.build_ref" placeholder="如 release/v2.5 或 APK 构建号" />
          </a-form-item>
        </div>
        <a-form-item label="提测说明与注意事项">
          <a-textarea v-model:value="selfTestForm.submit_note" :rows="2" placeholder="说明本次核心改动、配置项或测试重点关注点" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 智能拆分任务（可视化预览微调）弹窗 -->
    <a-modal v-model:open="splitModalOpen" :title="`智能拆分任务 · ${req?.req_code}`" width="760px" :confirm-loading="splitting" @ok="confirmSplit">
      <div style="margin-bottom: 10px">
        <span style="color: rgba(255,255,255,0.65); margin-right: 8px">快捷按端生成草稿：</span>
        <a-checkbox-group v-model:value="splitPlatforms" :options="PLATFORM_TAG_OPTIONS" @change="rebuildSplitDrafts" />
      </div>
      <div class="split-draft-list">
        <div v-for="(row, idx) in splitDraftRows" :key="idx" class="split-draft-row">
          <a-select v-model:value="row.task_type" size="small" style="width: 92px" :options="TASK_TYPE_OPTIONS" />
          <a-select v-model:value="row.platform_tag" size="small" allow-clear style="width: 95px" :options="PLATFORM_TAG_OPTIONS" />
          <a-input v-model:value="row.title" size="small" style="flex: 1" placeholder="子任务标题" />
          <a-select v-model:value="row.assignee_id" size="small" allow-clear show-search option-filter-prop="label" placeholder="责任人" style="width: 115px">
            <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
          </a-select>
          <a-input-number v-model:value="row.estimate_hours" size="small" :min="0.5" :step="2" style="width: 72px" />
          <a-button type="text" size="small" danger @click="splitDraftRows.splice(idx, 1)">×</a-button>
        </div>
        <a-button type="dashed" size="small" block @click="addSplitDraftRow">+ 追加一行子任务</a-button>
      </div>
    </a-modal>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  ArrowLeftOutlined,
  AuditOutlined,
  BranchesOutlined,
  CloseOutlined,
  CopyOutlined,
  DeleteOutlined,
  EditOutlined,
  EllipsisOutlined,
  ExpandOutlined,
  FileOutlined,
  LeftOutlined,
  LinkOutlined,
  PaperClipOutlined,
  PlayCircleOutlined,
  RightOutlined,
  RobotOutlined,
  RocketOutlined,
  ShareAltOutlined,
  SwapOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { isModuleEnabled } from '@/core/moduleRegistry'
import { useProjectStore } from '@/stores/project'
import { projectWorkspaceApi } from '@/modules/projects/api/projectApi'
import { tmPlanApi, tmSelfTestApi } from '@/api/testManagementApi'
import { defectApi } from '@/modules/work-items/defects/api/defectApi'
import MentionEditor, { type MentionUser } from '@/components/MentionEditor.vue'
import EntityAiPanel from '@/components/ai/EntityAiPanel.vue'
import DispatchToClaudeButton from '@/components/ai/DispatchToClaudeButton.vue'
import WorkItemMediaPreview from '@/modules/work-items/shared/WorkItemMediaPreview.vue'
import WorkItemActivityStream from '@/modules/work-items/shared/WorkItemActivityStream.vue'
import { sanitizeHtml } from '@/utils/safeHtml'
import {
  LINK_RELATION_OPTIONS,
  PLATFORM_TAG_OPTIONS,
  REQ_CHANGE_TYPE_OPTIONS,
  REQ_REVIEW_OPTIONS,
  REQ_SOURCE_OPTIONS,
  REQ_STATUS_OPTIONS,
  REQ_TYPE_OPTIONS,
  REQ_VALUE_OPTIONS,
  TASK_STATUS_OPTIONS,
  TASK_TYPE_OPTIONS,
  requirementApi,
  taskApi,
  workItemAttachmentApi,
  type WIAttachmentItem,
  type WICommentItem,
  type WILinkItem,
  type WIRequirementChangeItem,
  type WIRequirementItem,
  type WITaskItem,
} from '@/modules/work-items/api/reqTaskApi'

const props = withDefaults(
  defineProps<{
    requirementId: string
    mode?: 'drawer' | 'page'
    canPrev?: boolean
    canNext?: boolean
    indexLabel?: string
    navBackLabel?: string
    readonly?: boolean
  }>(),
  { mode: 'drawer', canPrev: false, canNext: false, readonly: false }
)

const emit = defineEmits<{
  close: []
  back: []
  'nav-back': []
  prev: []
  next: []
  updated: [item: WIRequirementItem]
  deleted: [id: string]
  'open-fullscreen': [id: string]
  'open-task': [taskId: string]
  'open-requirement': [reqId: string]
}>()

const router = useRouter()
const projectStore = useProjectStore()
const aiEnabled = computed(() => isModuleEnabled('ai_platform'))

const loading = ref(false)
const req = ref<WIRequirementItem | null>(null)
const comments = ref<WICommentItem[]>([])
const rightTab = ref<'props' | 'ai'>('props')
const traceTab = ref('cases')
const mediaPreviewRef = ref<InstanceType<typeof WorkItemMediaPreview> | null>(null)
const changesSectionRef = ref<HTMLElement | null>(null)
let loadSeq = 0

// 级联项目数据与父需求/PRD 候选
const projVersions = ref<any[]>([])
const projSprints = ref<any[]>([])
const projMilestones = ref<any[]>([])
const projCandidateReqs = ref<WIRequirementItem[]>([])
const prdDocs = ref<Array<{ id: string; title: string; code?: string; link?: string }>>([])
const projectPlans = ref<any[]>([])

const isReadonly = computed(() => Boolean(props.readonly || req.value?.can_edit === false))

// 右侧防风暴草稿状态（失焦或下拉收起时才提交 1 次 PUT）
const estHoursDraft = ref<number>(0)
const watchersDraft = ref<string[]>([])
const platformsDraft = ref<string[]>([])
const tagsDraft = ref<string[]>([])
const watchersOpen = ref(false)
const platformsOpen = ref(false)
const tagsOpen = ref(false)

// 标题/描述就地编辑
const editingTitle = ref(false)
const titleDraft = ref('')
const editingDesc = ref(false)
const descDraft = ref('')
const savingDesc = ref(false)
const uploadingAtt = ref(false)

// 验收标准 DoD & Epic 子需求快建
const newAcTitle = ref('')
const addingChildReq = ref(false)
const newChildReqTitle = ref('')
const creatingChildReq = ref(false)

// 快速建子任务
const quickSubType = ref('dev')
const quickSubTitle = ref('')
const quickSubHours = ref<number>(8)
const creatingSub = ref(false)

// 通用关联（支持关系类型 + 搜索工作项）
const newLinkRelation = ref('relates_to')
const newLinkType = ref('requirement')
const newLinkTitle = ref('')
const newLinkTarget = ref('')
const selectedLinkEntityId = ref<string | undefined>(undefined)
const linkEntityOptions = ref<Array<{ value: string; label: string; title: string; code: string }>>([])

// 评审弹窗
const reviewModalOpen = ref(false)
const submittingReview = ref(false)
const reviewForm = ref({ review_status: 'approved', review_note: '', auto_transition: true })

// 需求变更（CR）弹窗与审批弹窗
const changeModalOpen = ref(false)
const submittingChange = ref(false)
const crNewAcTitle = ref('')
const changeForm = ref<any>({
  change_type: 'scope',
  reason: '',
  impact_summary: '',
  impact_hours: undefined,
  impact_days: undefined,
  apply_immediately: true,
  title: '',
  priority: 'P1',
  estimate_hours: 8,
  planned_start: '',
  planned_end: '',
  platform_tags: [] as string[],
  description: '',
  acceptance_criteria: [] as Array<{ id?: string; title: string; done?: boolean }>,
})
const decideModalOpen = ref(false)
const submittingDecide = ref(false)
const decideTargetChange = ref<WIRequirementChangeItem | null>(null)
const decideDecision = ref<'approved' | 'rejected'>('approved')
const decideNote = ref('')

// 发起研发自测准入单弹窗
const selfTestModalOpen = ref(false)
const creatingSelfTest = ref(false)
const selfTestForm = ref({
  name: '',
  plan_id: undefined as string | undefined,
  platform_type: 'web',
  build_ref: '',
  submit_note: '',
})

const canLaunchSelfTest = computed(() => {
  if (!isModuleEnabled('test_management') || !req.value?.project_id) return false
  const devDone = (req.value.dev_task_total || 0) > 0 && req.value.dev_task_done === req.value.dev_task_total
  return devDone || ['in_progress', 'testing'].includes(req.value.status)
})

const parentReqCandidates = computed(() => {
  const selfId = req.value?.id
  const childIds = new Set((req.value?.children || []).map((c) => c.id))
  return projCandidateReqs.value.filter((r) => r.id !== selfId && !childIds.has(r.id))
})

// 智能拆分弹窗
const splitModalOpen = ref(false)
const splitting = ref(false)
const splitPlatforms = ref<string[]>(['backend', 'web'])
const splitDraftRows = ref<Array<{ title: string; task_type: string; platform_tag?: string; assignee_id?: string; estimate_hours: number }>>([])

const projects = computed(() => projectStore.projects)
const users = computed(() => projectStore.users)
const mentionUsers = computed<MentionUser[]>(() =>
  users.value.map((u) => ({ id: u.id, value: u.full_name || u.username, username: u.username }))
)
const acItems = computed(() => req.value?.acceptance_criteria || [])
const safeDescHtml = computed(() => sanitizeHtml(req.value?.description || '', { highlightMentions: true }))

const reviewMeta = computed(() => REQ_REVIEW_OPTIONS.find((o) => o.value === (req.value?.review_status || 'pending')) || REQ_REVIEW_OPTIONS[0])
const reviewLabel = computed(() => reviewMeta.value.label)
const reviewColor = computed(() => reviewMeta.value.color)

const NEXT_STATUS_MAP: Record<string, { value: string; label: string }> = {
  draft: { value: 'reviewing', label: '提交评审' },
  reviewing: { value: 'ready', label: '进入待研发' },
  ready: { value: 'in_progress', label: '开始研发' },
  in_progress: { value: 'testing', label: '流转测试中' },
  testing: { value: 'accepted', label: '标记已验收' },
  accepted: { value: 'released', label: '标记已上线' },
}
const nextStatusAction = computed(() => (req.value ? NEXT_STATUS_MAP[req.value.status] || null : null))

function statusLabel(st: string) {
  return REQ_STATUS_OPTIONS.find((o) => o.value === st)?.label || st
}

function syncDraftsFromReq(d: WIRequirementItem) {
  estHoursDraft.value = Number(d.estimate_hours ?? d.story_points ?? 0)
  watchersDraft.value = [...(d.watcher_ids || [])]
  platformsDraft.value = [...(d.platform_tags || [])]
  tagsDraft.value = [...(d.tags || [])]
}

async function loadProjectLookups(pid?: string | null) {
  const [docsRes, reqsRes] = await Promise.all([
    requirementApi.listPrdDocs(pid ? { project_id: pid } : undefined).catch(() => []),
    requirementApi
      .list(pid ? { project_id: pid, include_tasks: false, limit: 150 } : { unassigned_project: true, include_tasks: false, limit: 150 })
      .catch(() => ({ items: [] })),
  ])
  prdDocs.value = docsRes || []
  projCandidateReqs.value = reqsRes.items || []

  if (!pid) {
    projVersions.value = []
    projSprints.value = []
    projMilestones.value = []
    projectPlans.value = []
    return
  }
  const [vRes, sRes, mRes, plRes] = await Promise.all([
    projectWorkspaceApi.listVersions(pid).catch(() => []),
    projectWorkspaceApi.listSprints(pid).catch(() => ({ items: [] })),
    projectWorkspaceApi.listMilestones(pid).catch(() => []),
    isModuleEnabled('test_management')
      ? tmPlanApi.list({ project_id: pid, limit: 50 }).catch(() => ({ items: [] }))
      : Promise.resolve({ items: [] }),
  ])
  projVersions.value = (vRes as any)?.items || (Array.isArray(vRes) ? vRes : [])
  projSprints.value = (sRes as any)?.items || []
  projMilestones.value = Array.isArray(mRes) ? mRes : (mRes as any)?.items || []
  projectPlans.value = (plRes as any)?.items || []
}

async function reloadAll() {
  if (!props.requirementId) return
  const seq = ++loadSeq
  loading.value = true
  try {
    if (!projectStore.projects.length) await projectStore.fetchProjects().catch(() => {})
    if (!projectStore.users.length) await projectStore.fetchUsers().catch(() => {})
    const [detail, cmList] = await Promise.all([
      requirementApi.get(props.requirementId),
      requirementApi.listComments(props.requirementId).catch(() => []),
    ])
    if (seq !== loadSeq) return
    req.value = detail
    comments.value = cmList
    syncDraftsFromReq(detail)
    await loadProjectLookups(detail.project_id)
  } catch (e: any) {
    if (seq !== loadSeq) return
    req.value = null
    message.error(e?.response?.data?.detail || '加载需求详情失败')
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

watch(
  () => props.requirementId,
  () => {
    editingTitle.value = false
    editingDesc.value = false
    addingChildReq.value = false
    linkEntityOptions.value = []
    selectedLinkEntityId.value = undefined
    reloadAll()
  },
  { immediate: true }
)

async function patchField(patch: Record<string, any>) {
  if (!req.value || isReadonly.value) return
  try {
    await requirementApi.update(req.value.id, patch)
    await reloadAll()
    if (req.value) emit('updated', req.value)
  } catch (e: any) {
    if (req.value) syncDraftsFromReq(req.value)
    message.error(e?.response?.data?.detail || '更新失败')
  }
}

function sameStringSet(a: string[], b: string[]): boolean {
  if (a.length !== b.length) return false
  const sa = [...a].sort()
  const sb = [...b].sort()
  return sa.every((v, i) => v === sb[i])
}

async function commitEstHours() {
  if (!req.value || isReadonly.value) return
  const cur = Number(req.value.estimate_hours ?? req.value.story_points ?? 0)
  const nxt = Number(estHoursDraft.value ?? 0)
  if (nxt === cur) return
  await patchField({ estimate_hours: nxt })
}

async function commitArrayField(field: 'watcher_ids' | 'platform_tags' | 'tags', nextVal: string[], prevVal: string[]) {
  if (!req.value || isReadonly.value) return
  if (sameStringSet(nextVal || [], prevVal || [])) return
  await patchField({ [field]: [...(nextVal || [])] })
}

async function onProjectChange(pid: string | null) {
  await patchField({ project_id: pid, version_id: null, sprint_id: null, milestone_id: null })
}

function startEditTitle() {
  if (!req.value) return
  titleDraft.value = req.value.title
  editingTitle.value = true
}

async function saveTitle() {
  editingTitle.value = false
  const t = titleDraft.value.trim()
  if (!t || !req.value || t === req.value.title) return
  await patchField({ title: t })
}

function startEditDesc() {
  if (!req.value) return
  descDraft.value = req.value.description || ''
  editingDesc.value = true
}

async function saveDesc() {
  if (!req.value) return
  savingDesc.value = true
  try {
    await patchField({ description: descDraft.value })
    editingDesc.value = false
  } finally {
    savingDesc.value = false
  }
}

// 附件与媒体预览
function isImageAtt(a: WIAttachmentItem) {
  return (a.content_type || '').startsWith('image/') || /\.(png|jpe?g|gif|webp|bmp|svg)$/i.test(a.filename || a.url)
}
function isVideoAtt(a: WIAttachmentItem) {
  return (a.content_type || '').startsWith('video/') || /\.(mp4|webm|mov|ogg)$/i.test(a.filename || a.url)
}
function formatSize(sz?: number) {
  if (!sz) return ''
  if (sz < 1024) return `${sz}B`
  if (sz < 1024 * 1024) return `${(sz / 1024).toFixed(1)}KB`
  return `${(sz / 1024 / 1024).toFixed(1)}MB`
}
function openImagePreview(url: string) {
  const imgs = (req.value?.attachments || []).filter(isImageAtt).map((a) => a.url)
  mediaPreviewRef.value?.openImage(url, imgs.includes(url) ? imgs : [url])
}
function openAttachment(a: WIAttachmentItem) {
  if (isImageAtt(a)) openImagePreview(a.url)
  else if (isVideoAtt(a)) mediaPreviewRef.value?.openVideo(a.url, a.filename)
  else window.open(a.url, '_blank', 'noopener')
}
function handleRichClick(e: MouseEvent) {
  const t = e.target as HTMLElement | null
  if (t && t.tagName === 'IMG') {
    const src = (t as HTMLImageElement).src
    if (src) openImagePreview(src)
  }
}
async function uploadFiles(files: File[]) {
  if (!req.value || !files.length || isReadonly.value) return
  uploadingAtt.value = true
  try {
    const uploaded: WIAttachmentItem[] = []
    for (const f of files) {
      const item = await workItemAttachmentApi.upload(f)
      uploaded.push(item)
    }
    const nextList = [...(req.value.attachments || []), ...uploaded]
    await patchField({ attachments: nextList })
    message.success(`已上传 ${uploaded.length} 个附件`)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '附件上传失败')
  } finally {
    uploadingAtt.value = false
  }
}
function handleFileInput(e: Event) {
  const input = e.target as HTMLInputElement
  const list = input.files ? Array.from(input.files) : []
  input.value = ''
  uploadFiles(list)
}
function handleFileDrop(e: DragEvent) {
  const list = e.dataTransfer?.files ? Array.from(e.dataTransfer.files) : []
  if (list.length) uploadFiles(list)
}
function handleGlobalPaste(e: ClipboardEvent) {
  if (isReadonly.value || editingDesc.value) return
  const target = e.target as HTMLElement | null
  if (target && (target.closest('.ql-editor') || ['INPUT', 'TEXTAREA'].includes(target.tagName))) return
  const files = Array.from(e.clipboardData?.files || [])
  if (files.length) uploadFiles(files)
}
async function removeAttachment(idx: number) {
  if (!req.value) return
  const nextList = [...(req.value.attachments || [])]
  nextList.splice(idx, 1)
  await patchField({ attachments: nextList })
}

// 验收标准 DoD
async function addAc() {
  const t = newAcTitle.value.trim()
  if (!t || !req.value) return
  const next = [...acItems.value, { id: `ac_${Date.now()}`, title: t, done: false }]
  newAcTitle.value = ''
  await patchField({ acceptance_criteria: next })
}
async function toggleAc(idx: number) {
  if (!req.value) return
  const next = acItems.value.map((x, i) => (i === idx ? { ...x, done: !x.done } : x))
  await patchField({ acceptance_criteria: next })
}
async function removeAc(idx: number) {
  if (!req.value) return
  const next = acItems.value.filter((_, i) => i !== idx)
  await patchField({ acceptance_criteria: next })
}

// 子任务快捷操作
async function createQuickSubTask() {
  const t = quickSubTitle.value.trim()
  if (!t || !req.value) return
  creatingSub.value = true
  try {
    await taskApi.create({
      project_id: req.value.project_id || null,
      requirement_id: req.value.id,
      title: t,
      task_type: quickSubType.value,
      platform_tag: quickSubType.value === 'test' ? 'qa' : req.value.platform_tags?.[0] || 'backend',
      estimate_hours: quickSubHours.value || 8,
      assignee_id: quickSubType.value === 'test' ? req.value.qa_owner_id : req.value.dev_owner_id,
    })
    quickSubTitle.value = ''
    message.success('已创建子任务')
    await reloadAll()
    if (req.value) emit('updated', req.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建子任务失败')
  } finally {
    creatingSub.value = false
  }
}

async function quickUpdateTaskStatus(t: WITaskItem, status: string) {
  try {
    await taskApi.update(t.id, { status })
    await reloadAll()
    if (req.value) emit('updated', req.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新失败')
  }
}

function openSubTask(taskId: string) {
  if (props.mode === 'page') router.push(`/tasks/${taskId}`)
  else emit('open-task', taskId)
}

function openRelatedReq(reqId: string) {
  if (props.mode === 'page') router.push(`/requirements/${reqId}`)
  else emit('open-requirement', reqId)
}

async function createChildRequirement() {
  const t = newChildReqTitle.value.trim()
  if (!t || !req.value || isReadonly.value) return
  creatingChildReq.value = true
  try {
    const created = await requirementApi.create({
      project_id: req.value.project_id || null,
      version_id: req.value.version_id || null,
      sprint_id: req.value.sprint_id || null,
      milestone_id: req.value.milestone_id || null,
      parent_id: req.value.id,
      title: t,
      req_type: 'feature',
      priority: req.value.priority,
      status: 'ready',
      owner_id: req.value.owner_id || null,
    })
    newChildReqTitle.value = ''
    addingChildReq.value = false
    message.success(`已创建子需求 ${created.req_code}`)
    await reloadAll()
    if (req.value) emit('updated', req.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建子需求失败')
  } finally {
    creatingChildReq.value = false
  }
}

// 一键发起研发自测准入单
function openLaunchSelfTestModal() {
  if (!req.value || !req.value.project_id) return
  const firstPlat = (req.value.platform_tags || []).find((p) => ['web', 'android', 'ios', 'api'].includes(p)) || 'web'
  const activePlans = projectPlans.value.filter((p: any) => ['planned', 'in_progress'].includes(p.status))
  const verMatch = req.value.version_id
    ? activePlans.find((p: any) => (p.version_ids || []).includes(req.value!.version_id))
    : undefined
  const defaultPlan = verMatch || activePlans[0] || projectPlans.value[0]
  selfTestForm.value = {
    name: `${req.value.req_code} ${req.value.title} · 研发自测提测`,
    plan_id: defaultPlan?.id || undefined,
    platform_type: firstPlat,
    build_ref: '',
    submit_note: '',
  }
  selfTestModalOpen.value = true
}

async function confirmLaunchSelfTest() {
  if (!req.value || !req.value.project_id || !selfTestForm.value.name.trim()) {
    message.warning('请输入自测提测单名称')
    return
  }
  creatingSelfTest.value = true
  try {
    const created = await tmSelfTestApi.create({
      name: selfTestForm.value.name.trim(),
      project_id: req.value.project_id,
      plan_id: selfTestForm.value.plan_id || null,
      version_id: req.value.version_id || null,
      requirement_ids: [req.value.id],
      platform_type: selfTestForm.value.platform_type,
      build_ref: selfTestForm.value.build_ref.trim() || null,
      submit_note: selfTestForm.value.submit_note.trim() || null,
      assignee_ids: req.value.dev_owner_id ? [req.value.dev_owner_id] : req.value.owner_id ? [req.value.owner_id] : [],
      auto_include_req_cases: true,
    })
    selfTestModalOpen.value = false
    traceTab.value = 'self_tests'
    message.success(`已发起自测提测单 ${created.self_test_code}（已自动关联需求与测试用例）`)
    await reloadAll()
    if (req.value) emit('updated', req.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '发起自测提测失败')
  } finally {
    creatingSelfTest.value = false
  }
}

// 智能拆分任务预览
function rebuildSplitDrafts() {
  if (!req.value) return
  const pMap = Object.fromEntries(PLATFORM_TAG_OPTIONS.map((o) => [o.value, o.label]))
  splitDraftRows.value = splitPlatforms.value.map((p) => ({
    title: `[${pMap[p] || p}] ${req.value!.title}`,
    task_type: p === 'qa' ? 'test' : 'dev',
    platform_tag: p,
    assignee_id: (p === 'qa' ? req.value!.qa_owner_id : req.value!.dev_owner_id) || undefined,
    estimate_hours: 8,
  }))
}
function openSplitModal() {
  if (!req.value) return
  splitPlatforms.value = req.value.platform_tags?.length ? [...req.value.platform_tags] : ['backend', 'web']
  rebuildSplitDrafts()
  splitModalOpen.value = true
}
function addSplitDraftRow() {
  splitDraftRows.value.push({ title: `${req.value?.title || ''} · 补充任务`, task_type: 'dev', platform_tag: 'backend', estimate_hours: 4 })
}
async function confirmSplit() {
  if (!req.value) return
  const valid = splitDraftRows.value.filter((r) => r.title.trim())
  if (!valid.length) {
    message.warning('请至少保留 1 条有效任务')
    return
  }
  splitting.value = true
  try {
    const res = await requirementApi.splitTasks(req.value.id, { tasks: valid })
    message.success(`已拆分创建 ${res.created_count} 个子任务`)
    splitModalOpen.value = false
    await reloadAll()
    if (req.value) emit('updated', req.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '拆分失败')
  } finally {
    splitting.value = false
  }
}

// 需求评审
function openReviewModal() {
  if (!req.value) return
  reviewForm.value = {
    review_status: req.value.review_status === 'rejected' ? 'rejected' : 'approved',
    review_note: req.value.review_note || '',
    auto_transition: true,
  }
  reviewModalOpen.value = true
}
async function submitReview() {
  if (!req.value) return
  submittingReview.value = true
  try {
    await requirementApi.review(req.value.id, reviewForm.value)
    message.success('需求评审已提交')
    reviewModalOpen.value = false
    await reloadAll()
    if (req.value) emit('updated', req.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '提交评审失败')
  } finally {
    submittingReview.value = false
  }
}

// 需求变更（CR）
function openChangeModal() {
  if (!req.value) return
  crNewAcTitle.value = ''
  changeForm.value = {
    change_type: 'scope',
    reason: '',
    impact_summary: '',
    impact_hours: undefined,
    impact_days: undefined,
    apply_immediately: true,
    title: req.value.title,
    priority: req.value.priority,
    estimate_hours: req.value.estimate_hours ?? req.value.story_points ?? 8,
    planned_start: req.value.planned_start || '',
    planned_end: req.value.planned_end || '',
    platform_tags: [...(req.value.platform_tags || [])],
    description: req.value.description || '',
    acceptance_criteria: (req.value.acceptance_criteria || []).map((x) => ({ ...x })),
  }
  changeModalOpen.value = true
}
function addCrAcItem() {
  const t = crNewAcTitle.value.trim()
  if (!t) return
  changeForm.value.acceptance_criteria.push({ id: `ac_${Date.now()}`, title: t, done: false })
  crNewAcTitle.value = ''
}
async function submitChange() {
  if (!req.value) return
  if (!changeForm.value.reason?.trim()) {
    message.warning('请填写变更原因')
    return
  }
  submittingChange.value = true
  try {
    await requirementApi.createChange(req.value.id, {
      change_type: changeForm.value.change_type,
      reason: changeForm.value.reason.trim(),
      impact_summary: changeForm.value.impact_summary?.trim() || null,
      impact_hours: changeForm.value.impact_hours ?? null,
      impact_days: changeForm.value.impact_days ?? null,
      apply_immediately: Boolean(changeForm.value.apply_immediately),
      title: changeForm.value.title?.trim() || undefined,
      priority: changeForm.value.priority,
      estimate_hours: changeForm.value.estimate_hours,
      planned_start: changeForm.value.planned_start || null,
      planned_end: changeForm.value.planned_end || null,
      platform_tags: changeForm.value.platform_tags || [],
      description: changeForm.value.description ?? '',
      acceptance_criteria: (changeForm.value.acceptance_criteria || []).filter((x: any) => x?.title?.trim()),
    })
    message.success(changeForm.value.apply_immediately ? '需求变更已生效并通知研测干系人' : '需求变更单已提交待确认')
    changeModalOpen.value = false
    await reloadAll()
    if (req.value) emit('updated', req.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '提交变更失败')
  } finally {
    submittingChange.value = false
  }
}
function openDecideModal(ch: WIRequirementChangeItem, decision: 'approved' | 'rejected') {
  decideTargetChange.value = ch
  decideDecision.value = decision
  decideNote.value = ''
  decideModalOpen.value = true
}
async function confirmDecideChange() {
  if (!req.value || !decideTargetChange.value) return
  if (decideDecision.value === 'rejected' && !decideNote.value.trim()) {
    message.warning('请填写驳回原因')
    return
  }
  submittingDecide.value = true
  try {
    await requirementApi.decideChange(req.value.id, decideTargetChange.value.id, {
      decision: decideDecision.value,
      approve_note: decideNote.value.trim() || undefined,
    })
    message.success(decideDecision.value === 'approved' ? '变更已生效并通知干系人' : '已驳回变更并通知发起人')
    decideModalOpen.value = false
    await reloadAll()
    if (req.value) emit('updated', req.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '操作失败')
  } finally {
    submittingDecide.value = false
  }
}
function stripPlainSummary(html?: string | null): string {
  const txt = String(html || '').replace(/<[^>]+>/g, ' ').replace(/&nbsp;/g, ' ').replace(/\s+/g, ' ').trim()
  if (!txt) return '未填写'
  return txt.length > 72 ? `${txt.slice(0, 72)}...` : txt
}
function fmtAcSummary(list?: Array<{ title?: string }> | null): string {
  const arr = (list || []).map((x) => (x?.title || '').trim()).filter(Boolean)
  if (!arr.length) return '无验收标准'
  const joined = arr.map((t, i) => `${i + 1}.${t}`).join('；')
  return joined.length > 80 ? `${joined.slice(0, 80)}...（共${arr.length}条）` : joined
}
function fmtPlatformSummary(tags?: string[] | null): string {
  const pMap = Object.fromEntries(PLATFORM_TAG_OPTIONS.map((o) => [o.value, o.label]))
  const arr = (tags || []).map((t) => pMap[t] || t)
  return arr.length ? arr.join('、') : '未指定'
}
function buildChangeDiffs(ch: WIRequirementChangeItem) {
  const fields: Array<[string, string]> = [
    ['title', '标题'],
    ['priority', '优先级'],
    ['estimate_hours', '预估工时(h)'],
    ['planned_start', '计划开始'],
    ['planned_end', '计划截止'],
  ]
  const out: Array<{ field: string; label: string; before: string; after: string }> = []
  for (const [k, label] of fields) {
    const b = ch.before_snapshot?.[k]
    const a = ch.after_snapshot?.[k]
    if (String(b ?? '') !== String(a ?? '')) {
      out.push({ field: k, label, before: b == null || b === '' ? '未设置' : String(b), after: a == null || a === '' ? '未设置' : String(a) })
    }
  }
  const bPlat = fmtPlatformSummary(ch.before_snapshot?.platform_tags)
  const aPlat = fmtPlatformSummary(ch.after_snapshot?.platform_tags)
  if (bPlat !== aPlat && ('platform_tags' in (ch.after_snapshot || {}))) {
    out.push({ field: 'platform_tags', label: '涉及端侧', before: bPlat, after: aPlat })
  }
  if ('description' in (ch.after_snapshot || {}) && String(ch.before_snapshot?.description || '') !== String(ch.after_snapshot?.description || '')) {
    out.push({
      field: 'description',
      label: '需求说明',
      before: stripPlainSummary(ch.before_snapshot?.description),
      after: stripPlainSummary(ch.after_snapshot?.description),
    })
  }
  const bAc = fmtAcSummary(ch.before_snapshot?.acceptance_criteria)
  const aAc = fmtAcSummary(ch.after_snapshot?.acceptance_criteria)
  if ('acceptance_criteria' in (ch.after_snapshot || {}) && bAc !== aAc) {
    out.push({ field: 'acceptance_criteria', label: '验收标准', before: bAc, after: aAc })
  }
  return out
}
function scrollToChanges() {
  nextTick(() => changesSectionRef.value?.scrollIntoView({ behavior: 'smooth', block: 'start' }))
}

// 通用 Links（支持关系语义 + 搜索选择系统内工作项 + 点击直跳）
function linkRelationLabel(rel: string) {
  return LINK_RELATION_OPTIONS.find((o) => o.value === rel)?.label || rel
}
function linkTypeLabel(t: string) {
  const m: Record<string, string> = { requirement: '需求', task: '任务', defect: '缺陷', document: '文档/URL', commit: 'Git提交' }
  return m[t] || t
}
function onLinkTypeChange() {
  selectedLinkEntityId.value = undefined
  linkEntityOptions.value = []
  if (['requirement', 'task', 'defect'].includes(newLinkType.value)) {
    searchLinkEntities('')
  }
}
async function searchLinkEntities(kw: string) {
  const pid = req.value?.project_id || undefined
  if (newLinkType.value === 'requirement') {
    const res = await requirementApi.list({ keyword: kw || undefined, include_tasks: false, limit: 30 }).catch(() => ({ items: [] }))
    linkEntityOptions.value = (res.items || [])
      .filter((r) => r.id !== req.value?.id)
      .map((r) => ({ value: r.id, label: `${r.req_code} · ${r.title}`, title: `${r.req_code} ${r.title}`, code: r.req_code }))
  } else if (newLinkType.value === 'task') {
    const res = await taskApi.list({ project_id: pid, keyword: kw || undefined, limit: 30 }).catch(() => ({ items: [] }))
    linkEntityOptions.value = (res.items || []).map((t) => ({
      value: t.id,
      label: `${t.task_code} · ${t.title}`,
      title: `${t.task_code} ${t.title}`,
      code: t.task_code,
    }))
  } else if (newLinkType.value === 'defect') {
    const res = await defectApi.list({ project_id: pid, keyword: kw || undefined, limit: 30 }).catch(() => ({ items: [] }))
    linkEntityOptions.value = (res.items || []).map((d: any) => ({
      value: d.id,
      label: `${d.defect_num} · ${d.title}`,
      title: `${d.defect_num} ${d.title}`,
      code: d.defect_num,
    }))
  }
}
function navigateLinkTarget(lk: WILinkItem) {
  if (lk.target_type === 'requirement') openRelatedReq(lk.target_id)
  else if (lk.target_type === 'task') openSubTask(lk.target_id)
  else if (lk.target_type === 'defect') router.push(`/defects/${lk.target_id}`)
}
async function addLink() {
  if (!req.value || isReadonly.value) return
  if (['requirement', 'task', 'defect'].includes(newLinkType.value)) {
    if (!selectedLinkEntityId.value) {
      message.warning('请搜索并选择要关联的工作项')
      return
    }
    const picked = linkEntityOptions.value.find((o) => o.value === selectedLinkEntityId.value)
    try {
      await requirementApi.createLink(req.value.id, {
        target_type: newLinkType.value,
        target_id: selectedLinkEntityId.value,
        relation_type: newLinkRelation.value,
        target_meta: { title: picked?.title || selectedLinkEntityId.value, code: picked?.code },
      })
      selectedLinkEntityId.value = undefined
      await reloadAll()
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '关联失败')
    }
    return
  }
  if (!newLinkTarget.value.trim()) {
    message.warning('请输入链接 URL 或 Commit SHA')
    return
  }
  const tgt = newLinkTarget.value.trim()
  const isUrl = /^https?:\/\//i.test(tgt)
  try {
    await requirementApi.createLink(req.value.id, {
      target_type: newLinkType.value,
      target_id: tgt.slice(0, 120),
      relation_type: newLinkRelation.value,
      target_meta: { title: newLinkTitle.value.trim() || tgt, url: isUrl ? tgt : undefined },
    })
    newLinkTitle.value = ''
    newLinkTarget.value = ''
    await reloadAll()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '关联失败')
  }
}
async function removeLink(linkId: string) {
  if (!req.value) return
  await requirementApi.deleteLink(req.value.id, linkId)
  await reloadAll()
}

// 复制 / 删除
function copyCode() {
  if (!req.value) return
  navigator.clipboard?.writeText(req.value.req_code)
  message.success(`已复制 ${req.value.req_code}`)
}
function copySummary() {
  if (!req.value) return
  const url = `${window.location.origin}/requirements/${req.value.id}`
  navigator.clipboard?.writeText(`[${req.value.req_code}] ${req.value.title} ${url}`)
  message.success('已复制需求摘要与直达链接')
}
function confirmDelete() {
  if (!req.value) return
  Modal.confirm({
    title: `删除需求 ${req.value.req_code}？`,
    content: req.value.title,
    okType: 'danger',
    onOk: async () => {
      const id = req.value!.id
      await requirementApi.delete(id)
      message.success('需求已删除')
      emit('deleted', id)
    },
  })
}
</script>

<style scoped>
.wi-detail-core {
  display: flex;
  flex-direction: column;
  height: 100%;
  background: #141414;
  color: rgba(255, 255, 255, 0.9);
  overflow: hidden;
}
.top-nav {
  height: 44px;
  flex-shrink: 0;
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 0 14px;
  background: #1b1b1e;
  border-bottom: 1px solid #2b2b2f;
}
.nav-left,
.nav-right,
.drawer-pager {
  display: flex;
  align-items: center;
  gap: 6px;
}
.back-stack-btn {
  padding: 0 6px;
  color: #93c5fd;
  font-weight: 600;
}
.pager-idx {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
  min-width: 34px;
  text-align: center;
}
.code-badge {
  font-family: ui-monospace, monospace;
  font-weight: 700;
  font-size: 12px;
  color: #60a5fa;
  background: rgba(59, 130, 246, 0.14);
  border: 1px solid rgba(59, 130, 246, 0.35);
  padding: 2px 8px;
  border-radius: 5px;
  cursor: pointer;
}
.mini-ic { font-size: 11px; margin-left: 3px; opacity: 0.7; }
.ghost-btn,
.icon-btn { color: rgba(255, 255, 255, 0.7); }
.ai-nav-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  border: 1px solid rgba(34, 211, 238, 0.45);
  background: rgba(6, 182, 212, 0.14);
  color: #67e8f9;
  font-size: 12px;
  font-weight: 600;
  padding: 3px 10px;
  border-radius: 6px;
  cursor: pointer;
}
.ai-nav-btn.active,
.ai-nav-btn:hover {
  background: rgba(6, 182, 212, 0.28);
  color: #cffafe;
}
.split-body {
  flex: 1;
  min-height: 0;
  display: flex;
  overflow: hidden;
}
.main-col {
  flex: 1;
  min-width: 0;
  overflow-y: auto;
  padding: 16px 20px 28px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.side-col {
  width: 320px;
  flex-shrink: 0;
  border-left: 1px solid #2b2b2f;
  background: #18181b;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}
.side-tabs {
  display: flex;
  border-bottom: 1px solid #2b2b2f;
  padding: 0 10px;
  gap: 6px;
  flex-shrink: 0;
}
.side-tab-btn {
  background: transparent;
  border: none;
  border-bottom: 2px solid transparent;
  color: rgba(255, 255, 255, 0.55);
  padding: 10px 8px;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}
.side-tab-btn.active {
  color: #60a5fa;
  border-bottom-color: #3b82f6;
}
.props-pane {
  flex: 1;
  overflow-y: auto;
  padding: 12px 14px 24px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.ai-pane {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.parent-crumb {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
}
.parent-crumb a { color: #a78bfa; }
.title-display {
  font-size: 19px;
  font-weight: 700;
  line-height: 1.4;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 8px;
}
.title-edit-ic { font-size: 14px; opacity: 0.4; }
.title-display:hover .title-edit-ic { opacity: 1; color: #60a5fa; }
.status-action-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.card-block {
  background: #1c1c20;
  border: 1px solid #2c2c30;
  border-radius: 8px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.block-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.block-title {
  font-size: 13px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.88);
}
.mini-stat {
  font-size: 11px;
  margin-left: 6px;
  color: #34d399;
}
.rich-view {
  font-size: 13px;
  line-height: 1.65;
  color: rgba(255, 255, 255, 0.85);
}
.rich-view :deep(img) {
  max-width: 320px;
  max-height: 220px;
  border-radius: 6px;
  cursor: zoom-in;
  border: 1px solid #303030;
}
.empty-hint {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.38);
  padding: 4px 0;
}
.upload-trigger {
  font-size: 12px;
  color: #60a5fa;
  cursor: pointer;
}
.att-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.att-chip {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  background: #252529;
  border: 1px solid #323238;
  border-radius: 6px;
  max-width: 240px;
}
.att-thumb {
  width: 38px;
  height: 38px;
  object-fit: cover;
  border-radius: 4px;
  cursor: zoom-in;
}
.att-icon {
  width: 34px;
  height: 34px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(59, 130, 246, 0.14);
  color: #60a5fa;
  border-radius: 4px;
  cursor: pointer;
}
.att-info {
  min-width: 0;
  flex: 1;
  cursor: pointer;
}
.att-name {
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.att-meta { font-size: 11px; color: rgba(255, 255, 255, 0.42); }
.dod-list,
.sub-task-list,
.cr-list,
.trace-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.dod-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 3px 6px;
  border-radius: 5px;
  background: rgba(255, 255, 255, 0.025);
}
.line-done {
  text-decoration: line-through;
  color: rgba(255, 255, 255, 0.45);
}
.inline-mini-add {
  display: flex;
  gap: 6px;
  margin-top: 4px;
}
.sub-req-box {
  padding-bottom: 6px;
  border-bottom: 1px dashed #303030;
  margin-bottom: 4px;
}
.sub-label {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.45);
  margin-bottom: 4px;
}
.sub-line {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 8px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.03);
  font-size: 13px;
}
.sub-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: rgba(255, 255, 255, 0.88);
}
.depth-tag {
  font-size: 10px;
  padding: 0 4px;
  border-radius: 3px;
  background: rgba(168, 85, 247, 0.2);
  color: #c084fc;
}
.sub-meta {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.48);
  white-space: nowrap;
}
.cr-card {
  padding: 10px 12px;
  border-radius: 7px;
  background: rgba(245, 158, 11, 0.05);
  border: 1px solid rgba(245, 158, 11, 0.25);
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.cr-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.impact-pill {
  font-size: 11px;
  color: #fbbf24;
  background: rgba(245, 158, 11, 0.16);
  padding: 1px 6px;
  border-radius: 4px;
}
.cr-reason,
.cr-impact { font-size: 12px; color: rgba(255, 255, 255, 0.85); }
.cr-diff-table {
  display: flex;
  flex-direction: column;
  gap: 4px;
  background: rgba(0, 0, 0, 0.22);
  border-radius: 5px;
  padding: 6px 8px;
  font-size: 12px;
}
.diff-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.diff-field { color: rgba(255, 255, 255, 0.55); min-width: 72px; }
.diff-old { color: #f87171; text-decoration: line-through; }
.diff-arrow { color: rgba(255, 255, 255, 0.35); }
.diff-new { color: #34d399; font-weight: 500; }
.cr-actions { display: flex; gap: 8px; margin-top: 4px; }
.prop-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.prop-item label {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.5);
}
.prop-grid-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
.static-val {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.78);
  padding: 4px 8px;
  background: rgba(255, 255, 255, 0.04);
  border-radius: 4px;
}
.review-box {
  background: rgba(255, 255, 255, 0.03);
  border: 1px solid #2e2e33;
  border-radius: 6px;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.rb-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  font-weight: 600;
}
.rb-meta { font-size: 11px; color: rgba(255, 255, 255, 0.45); }
.rb-note { font-size: 12px; color: rgba(255, 255, 255, 0.8); white-space: pre-wrap; }
.fallback-state {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
}
.split-draft-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.split-draft-row {
  display: flex;
  align-items: center;
  gap: 6px;
}
</style>
