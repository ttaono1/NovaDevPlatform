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
          <a-divider type="vertical" style="border-color: rgba(255,255,255,0.14)" />
          <a-tooltip title="点击复制需求编号">
            <span class="code-badge" @click="copyCode">{{ req.req_code }} <CopyOutlined class="mini-ic" /></span>
          </a-tooltip>
          <a-tag
            v-if="(req.change_count || 0) > 0 || (req.spec_version || 1) > 1"
            color="orange"
            style="margin: 0; cursor: pointer"
            @click="scrollToChanges"
          >
            v{{ req.spec_version || 1 }} · 已变更 {{ req.change_count || 0 }} 次
          </a-tag>
          <a-tag v-if="isReadonly" color="default" style="margin: 0">只读</a-tag>
          <a-button type="text" size="small" class="ghost-btn" @click="copySummary">
            <ShareAltOutlined /> 复制摘要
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
          <a-tooltip v-if="mode === 'drawer'" title="在新页面全屏打开">
            <a-button type="text" size="small" class="icon-btn" @click="emit('open-fullscreen', req.id)">
              <ExpandOutlined />
            </a-button>
          </a-tooltip>
          <a-dropdown v-if="!isReadonly" placement="bottomRight" :trigger="['click']">
            <a-button type="text" size="small" class="icon-btn"><EllipsisOutlined /></a-button>
            <template #overlay>
              <a-menu>
                <a-menu-item key="split" @click="openSplitModal"><BranchesOutlined /> 智能拆分子任务</a-menu-item>
                <a-menu-item v-if="canLaunchSelfTest" key="selftest" @click="openLaunchSelfTestModal"><RocketOutlined /> 发起研发自测提测</a-menu-item>
                <a-menu-item key="change" @click="openChangeModal"><SwapOutlined /> 记录需求变更 (CR)</a-menu-item>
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

      <!-- ==================== 2. 吸顶标题 + 柔性状态动作 + 醒目负责人条 ==================== -->
      <div class="sticky-title-bar">
        <div v-if="req.parent_code" class="parent-crumb">
          <span>父需求 Epic：</span>
          <a @click="openRelatedReq(req.parent_id!)">{{ req.parent_code }} · {{ req.parent_title }}</a>
        </div>

        <div class="title-area">
          <a-input
            v-if="editingTitle"
            v-model:value="titleDraft"
            size="middle"
            @press-enter="saveTitle"
            @blur="saveTitle"
            @keydown.esc.stop="editingTitle = false"
          />
          <div v-else class="title-display" :class="{ 'is-readonly': isReadonly }" @click="!isReadonly && startEditTitle()">
            <span>{{ req.title }}</span>
            <EditOutlined v-if="!isReadonly" class="title-edit-ic" />
          </div>
        </div>

        <div class="status-action-strip">
          <a-select
            :value="req.status"
            size="small"
            style="width: 108px"
            :disabled="isReadonly"
            @change="(v: any) => patchField({ status: String(v) })"
          >
            <a-select-option v-for="s in REQ_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
          </a-select>

          <template v-if="!isReadonly && nextStatusAction">
            <span class="flow-arrow">→</span>
            <button type="button" class="primary-flow-btn" @click="patchField({ status: nextStatusAction.value })">
              {{ nextStatusAction.label }}
            </button>
          </template>

          <span class="strip-sep" />

          <a-tag :color="req.priority === 'P0' ? 'red' : req.priority === 'P1' ? 'orange' : 'blue'" style="margin: 0; font-weight: 600">
            {{ req.priority }}
          </a-tag>
          <a-tag v-if="req.is_scope_change" color="volcano" style="margin: 0">基线插单</a-tag>
          <span v-if="req.is_overdue" class="overdue-pill">已逾期</span>

          <span class="strip-sep" />

          <!-- 顶部一键查看/指派负责人（无需翻右侧栏） -->
          <a-popover v-if="!isReadonly" v-model:open="ownerPopoverOpen" trigger="click" placement="bottomLeft">
            <template #content>
              <div style="width: 240px; display: flex; flex-direction: column; gap: 8px">
                <div style="display: flex; justify-content: space-between; align-items: center">
                  <span style="font-size: 12px; color: rgba(255,255,255,0.6)">快速指派产品/需求负责人</span>
                  <a-button v-if="canAssignToMe" type="link" size="small" style="padding: 0" @click="assignOwnerToMe">分配给我</a-button>
                </div>
                <a-select
                  :value="req.owner_id || undefined"
                  size="small"
                  allow-clear
                  show-search
                  option-filter-prop="label"
                  placeholder="选择负责人"
                  style="width: 100%"
                  @change="(v: any) => { ownerPopoverOpen = false; patchField({ owner_id: v || null }) }"
                >
                  <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                    {{ u.full_name || u.username }}
                  </a-select-option>
                </a-select>
              </div>
            </template>
            <button type="button" class="owner-chip" title="点击快速修改负责人">
              <UserOutlined class="owner-ic" />
              <span class="owner-lbl">负责人：</span>
              <span class="owner-val">{{ req.owner?.full_name || req.owner?.username || '未指派' }}</span>
            </button>
          </a-popover>
          <span v-else class="owner-chip is-readonly">
            <UserOutlined class="owner-ic" />
            <span class="owner-lbl">负责人：</span>
            <span class="owner-val">{{ req.owner?.full_name || req.owner?.username || '未指派' }}</span>
          </span>

          <div class="strip-right-actions">
            <a-button v-if="!isReadonly && canLaunchSelfTest" type="primary" ghost size="small" @click="openLaunchSelfTestModal">
              <RocketOutlined /> 发起提测
            </a-button>
            <a-button v-if="!isReadonly" size="small" @click="openChangeModal">
              <SwapOutlined /> 记录变更
            </a-button>
          </div>
        </div>

        <!-- 研发子任务全部完成后的双模式柔性提测引导条（兼顾待研发/研发中直接完成子任务的高频实操场景） -->
        <div
          v-if="!isReadonly && ['ready', 'in_progress'].includes(req.status) && (req.dev_task_total || 0) > 0 && req.dev_task_done === req.dev_task_total"
          class="dev-done-promote-banner"
        >
          <span>🎉 全部研发子任务已完成（{{ req.dev_task_done }}/{{ req.dev_task_total }}），可直接流转提测：</span>
          <a-space :size="8">
            <a-button type="primary" size="small" @click="patchField({ status: 'testing' })">
              🚀 直接转提测并通知测试
            </a-button>
            <a-button v-if="canLaunchSelfTest" size="small" @click="openLaunchSelfTestModal">
              📋 发起正式自测准入单
            </a-button>
          </a-space>
        </div>
      </div>

      <!-- ==================== 3. 双栏主体（通透区块 + 吸底评论舱） ==================== -->
      <div class="split-body">
        <div
          class="left-col-shell"
          @dragenter.prevent="onDragEnterFiles"
          @dragover.prevent
          @dragleave.prevent="onDragLeaveFiles"
          @drop.prevent="onDropFiles"
        >
          <div v-if="isDraggingFiles && !isReadonly" class="drag-overlay">
            <PaperClipOutlined style="font-size: 24px; color: #60a5fa" />
            <span>松开鼠标上传为需求附件</span>
          </div>

          <div class="main-col">
            <!-- 区块 1：需求描述 + 28px 轻量按需扩展胶囊条（空区块零占地） -->
            <section class="content-block">
              <div class="block-head">
                <span class="block-title">需求说明与业务背景</span>
                <a-space v-if="!isReadonly" :size="6">
                  <a-button v-if="!editingDesc" type="text" size="small" class="head-op" @click="startEditDesc">
                    <EditOutlined /> 编辑
                  </a-button>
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
                <div v-else class="empty-cta" @click="!isReadonly && startEditDesc()">
                  暂无详细说明，点击补充需求背景与业务规则（支持直接粘贴截图）...
                </div>
              </div>

              <!-- 28px 轻量胶囊动作条：替代所有空白大卡片 -->
              <div v-if="!isReadonly" class="micro-pill-bar">
                <label class="micro-pill">
                  <PaperClipOutlined /> {{ uploadingAtt ? '上传中...' : '添加附件' }}
                  <input type="file" multiple style="display: none" @change="handleFileInput" />
                </label>
                <button v-if="!acItems.length && !showAcSection" type="button" class="micro-pill" @click="showAcSection = true">
                  + 验收标准 (DoD)
                </button>
                <button type="button" class="micro-pill" @click="openSplitModal">
                  <BranchesOutlined /> 智能拆任务
                </button>
                <button v-if="req.req_type === 'epic' && !(req.children || []).length && !addingChildReq" type="button" class="micro-pill" @click="addingChildReq = true">
                  + 新建子需求
                </button>
                <button type="button" class="micro-pill" @click="openLinkAdder">
                  <LinkOutlined /> 添加关联
                </button>
              </div>
            </section>

            <!-- 区块 2：附件（仅在有附件时展示，无附件时零占地） -->
            <section v-if="(req.attachments || []).length > 0" class="content-block">
              <div class="block-head">
                <span class="block-title">附件资料 <span class="cnt-pill">{{ req.attachments?.length }}</span></span>
              </div>
              <div class="att-grid">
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
            </section>

            <!-- 区块 3：验收标准 DoD（有条目或主动点开时展示） -->
            <section v-if="acItems.length > 0 || showAcSection" class="content-block">
              <div class="block-head">
                <span class="block-title">
                  验收标准（DoD）
                  <span class="cnt-pill">{{ req.acceptance_done || 0 }}/{{ req.acceptance_total || 0 }}</span>
                </span>
                <a-button v-if="!isReadonly && !acItems.length" type="text" size="small" class="head-op" @click="showAcSection = false">收起</a-button>
              </div>
              <div class="dod-list">
                <div v-for="(ac, idx) in acItems" :key="ac.id || idx" class="dod-row">
                  <a-checkbox :checked="Boolean(ac.done)" :disabled="isReadonly" @change="toggleAc(idx)">
                    <span :class="{ 'line-done': ac.done }">{{ ac.title }}</span>
                  </a-checkbox>
                  <a-button v-if="!isReadonly" type="text" size="small" danger @click="removeAc(idx)">×</a-button>
                </div>
                <div v-if="!isReadonly" class="inline-mini-add">
                  <a-input v-model:value="newAcTitle" size="small" placeholder="+ 输入可验证的验收标准，按 Enter 添加" @press-enter="addAc" />
                  <a-button size="small" @click="addAc">添加</a-button>
                </div>
              </div>
            </section>

            <!-- 区块 4：子需求（Epic）与研/测执行子任务（紧凑清单 + 按需展开快建框） -->
            <section class="content-block">
              <div class="block-head">
                <span class="block-title">
                  研/测执行子任务
                  <span class="cnt-pill">{{ req.task_done }}/{{ req.task_total }}</span>
                  <span v-if="(req.tasks_hours_total || 0) > 0" class="hrs-pill">{{ req.tasks_hours_total }}h</span>
                </span>
                <a-space v-if="!isReadonly" :size="4">
                  <a-button v-if="req.req_type === 'epic' || (req.children || []).length > 0" type="text" size="small" class="head-op" @click="addingChildReq = !addingChildReq">
                    + 子需求
                  </a-button>
                  <a-button type="text" size="small" class="head-op" @click="showQuickSubInput = !showQuickSubInput">
                    + 快建任务
                  </a-button>
                  <a-button type="text" size="small" class="head-op" @click="openSplitModal">
                    <BranchesOutlined /> 多端拆分
                  </a-button>
                </a-space>
              </div>

              <div v-if="(req.children || []).length > 0 || addingChildReq" class="sub-req-box">
                <div v-for="ch in req.children || []" :key="ch.id" class="sub-line" style="cursor: pointer" @click="openRelatedReq(ch.id)">
                  <a-tag color="purple" style="margin: 0">{{ ch.req_code }}</a-tag>
                  <span class="sub-title">{{ ch.title }}</span>
                  <span class="sub-meta">{{ ch.owner?.full_name || ch.owner?.username || '-' }} · {{ ch.estimate_hours || 0 }}h</span>
                  <a-tag size="small" style="margin: 0">{{ statusLabel(ch.status) }}</a-tag>
                </div>
                <div v-if="!isReadonly && addingChildReq" class="inline-mini-add">
                  <a-input v-model:value="newChildReqTitle" size="small" placeholder="输入子需求标题按 Enter 保存..." @press-enter="createChildRequirement" />
                  <a-button size="small" type="primary" ghost :loading="creatingChildReq" @click="createChildRequirement">创建</a-button>
                  <a-button size="small" @click="addingChildReq = false">取消</a-button>
                </div>
              </div>

              <div class="sub-task-list">
                <div v-for="t in req.tasks_preview || []" :key="t.id" class="sub-line" :style="{ paddingLeft: `${((t.depth || 1) - 1) * 18 + 8}px` }">
                  <a-tag :color="t.task_type === 'test' ? 'purple' : 'blue'" style="margin: 0; cursor: pointer" @click="openSubTask(t.id)">
                    {{ t.task_code }}
                  </a-tag>
                  <span v-if="(t.depth || 1) > 1" class="depth-tag">L{{ t.depth }}</span>
                  <a class="sub-title" @click="openSubTask(t.id)">{{ t.title }}</a>
                  <a-tag v-if="t.is_blocked" color="red" style="margin: 0">🚧 阻塞</a-tag>
                  <span class="sub-meta">{{ t.assignee?.full_name || t.assignee?.username || '未指派' }} · {{ t.estimate_hours ?? 0 }}h</span>
                  <a-select
                    :value="t.status"
                    size="small"
                    style="width: 94px"
                    :disabled="isReadonly"
                    @change="(v: any) => quickUpdateTaskStatus(t, String(v))"
                  >
                    <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
                  </a-select>
                </div>

                <div v-if="!isReadonly && showQuickSubInput" class="inline-mini-add">
                  <a-select v-model:value="quickSubType" size="small" style="width: 92px" :options="TASK_TYPE_OPTIONS" />
                  <a-input v-model:value="quickSubTitle" size="small" placeholder="输入子任务标题按 Enter..." @press-enter="createQuickSubTask" />
                  <a-input-number v-model:value="quickSubHours" size="small" :min="0.5" :step="2" style="width: 68px" placeholder="工时h" />
                  <a-button size="small" type="primary" :loading="creatingSub" @click="createQuickSubTask">添加</a-button>
                  <a-button size="small" @click="showQuickSubInput = false">收起</a-button>
                </div>
                <div v-else-if="!(req.tasks_preview || []).length" class="empty-inline-tip">
                  <span>暂未拆分子任务</span>
                  <a v-if="!isReadonly" @click="openSplitModal">一键按端智能拆分 →</a>
                </div>
              </div>
            </section>

            <!-- 区块 5：需求变更记录 CR（仅在发生过变更时展示，未变更时零空框噪音） -->
            <section v-if="(req.changes || []).length > 0" ref="changesSectionRef" class="content-block">
              <div class="block-head">
                <span class="block-title">
                  需求变更记录（CR）
                  <span class="cnt-pill">{{ req.changes?.length }}</span>
                </span>
                <a-button v-if="!isReadonly" type="text" size="small" class="head-op" @click="openChangeModal">
                  <SwapOutlined /> + 记录新变更
                </a-button>
              </div>
              <div class="cr-list">
                <div v-for="ch in req.changes" :key="ch.id" class="cr-card">
                  <div class="cr-head">
                    <a-space :size="6" wrap>
                      <a-tag color="orange" style="margin: 0">{{ ch.change_code }}</a-tag>
                      <a-tag style="margin: 0">{{ ch.change_type_label }}</a-tag>
                      <a-tag v-if="ch.status !== 'approved'" :color="ch.status === 'rejected' ? 'red' : 'processing'" style="margin: 0">
                        {{ ch.status === 'rejected' ? '已驳回' : '待确认' }}
                      </a-tag>
                      <span v-if="ch.impact_hours != null" class="impact-pill">工时 {{ ch.impact_hours >= 0 ? '+' : '' }}{{ ch.impact_hours }}h</span>
                      <span v-if="ch.impact_days != null" class="impact-pill">排期 {{ ch.impact_days >= 0 ? '+' : '' }}{{ ch.impact_days }}天</span>
                    </a-space>
                    <span class="sub-meta">{{ ch.proposer?.full_name || ch.proposer?.username }} · {{ ch.created_at ? dayjs(ch.created_at).format('MM-DD HH:mm') : '' }}</span>
                  </div>
                  <div class="cr-reason"><strong>原因：</strong>{{ ch.reason }}</div>
                  <div v-if="ch.impact_summary" class="cr-impact"><strong>影响：</strong>{{ ch.impact_summary }}</div>
                  <div v-if="buildChangeDiffs(ch).length" class="cr-diff-table">
                    <div v-for="d in buildChangeDiffs(ch)" :key="d.field" class="diff-row">
                      <span class="diff-field">{{ d.label }}</span>
                      <span class="diff-old">{{ d.before }}</span>
                      <span class="diff-arrow">→</span>
                      <span class="diff-new">{{ d.after }}</span>
                    </div>
                  </div>
                  <!-- 兼容存量待确认变更单的确认兜底 -->
                  <div v-if="ch.status === 'pending' && !isReadonly" class="cr-actions">
                    <a-button size="small" type="primary" @click="quickApproveLegacyChange(ch)">确认生效</a-button>
                  </div>
                </div>
              </div>
            </section>

            <!-- 区块 6：质量与关联追溯（仅在有关联数据或主动添加关联时展示紧凑 Tabs，或单行摘要） -->
            <section ref="traceSectionRef" class="content-block">
              <a-tabs v-model:activeKey="traceTab" size="small" class="compact-trace-tabs">
                <a-tab-pane key="cases" :tab="`测试用例 ${req.case_passed || 0}/${req.case_total || 0}`">
                  <div v-if="testMgmtEnabled && !isReadonly" class="trace-case-actions">
                    <a-button size="small" type="primary" ghost @click="goWriteTestCase">
                      + 编写用例
                    </a-button>
                    <a-button size="small" @click="goAiGenerateCases">
                      ✨ AI 生成用例
                    </a-button>
                  </div>
                  <div v-if="(req.linked_cases || []).length" class="trace-list">
                    <div v-for="c in req.linked_cases" :key="c.id" class="sub-line">
                      <a-tag color="cyan" style="margin: 0">{{ c.case_number }}</a-tag>
                      <span class="sub-title">{{ c.title }}</span>
                      <a-tag :color="c.latest_status === 'pass' ? 'green' : c.latest_status === 'fail' ? 'red' : c.latest_status === 'blocked' ? 'orange' : 'default'" style="margin: 0">
                        {{ c.latest_status === 'pass' ? '通过' : c.latest_status === 'fail' ? '失败' : c.latest_status === 'blocked' ? '阻塞' : '未执行' }}
                      </a-tag>
                    </div>
                  </div>
                  <div v-else class="empty-inline-tip">暂无关联测试用例，可点击上方按钮快速编写或由 AI 自动拆解生成</div>
                </a-tab-pane>
                <a-tab-pane key="self_tests" :tab="`研发自测 ${(req.linked_self_tests || []).length}`">
                  <div v-if="(req.linked_self_tests || []).length" class="trace-list">
                    <div v-for="st in req.linked_self_tests" :key="st.id" class="sub-line" style="cursor: pointer" @click="router.push(`/testing/self-tests/${st.id}`)">
                      <a-tag color="purple" style="margin: 0">{{ st.self_test_code }}</a-tag>
                      <span class="sub-title">{{ st.name }}</span>
                      <a-tag style="margin: 0">{{ st.status }}</a-tag>
                    </div>
                  </div>
                  <div v-else class="empty-inline-tip">
                    <span>暂无自测提测单</span>
                    <a v-if="!isReadonly && canLaunchSelfTest" @click="openLaunchSelfTestModal">+ 发起提测 →</a>
                  </div>
                </a-tab-pane>
                <a-tab-pane key="defects" :tab="`缺陷 ${req.defect_total}`">
                  <div v-if="(req.linked_defects || []).length" class="trace-list">
                    <div v-for="d in req.linked_defects" :key="d.id" class="sub-line" style="cursor: pointer" @click="router.push(`/defects/${d.id}`)">
                      <a-tag color="red" style="margin: 0">{{ d.defect_num }}</a-tag>
                      <span class="sub-title">{{ d.title }}</span>
                      <a-tag :color="d.severity === 'P0' ? 'red' : 'orange'" style="margin: 0">{{ d.severity }}</a-tag>
                      <a-tag style="margin: 0">{{ d.status }}</a-tag>
                    </div>
                  </div>
                  <div v-else class="empty-inline-tip">暂无关联缺陷</div>
                </a-tab-pane>
                <a-tab-pane key="links" :tab="`文档与关联 ${(req.links || []).length + (req.linked_doc ? 1 : 0)}`">
                  <div v-if="req.linked_doc" class="sub-line" style="margin-bottom: 6px">
                    <a-tag color="blue" style="margin: 0">PRD</a-tag>
                    <a v-if="safeExtUrl(req.linked_doc.link)" :href="safeExtUrl(req.linked_doc.link)" target="_blank" rel="noopener noreferrer" class="sub-title">
                      {{ req.linked_doc.code ? `[${req.linked_doc.code}] ` : '' }}{{ req.linked_doc.title }}
                    </a>
                    <span v-else class="sub-title">{{ req.linked_doc.code ? `[${req.linked_doc.code}] ` : '' }}{{ req.linked_doc.title }}</span>
                  </div>
                  <div v-for="lk in req.links || []" :key="lk.id" class="sub-line">
                    <a-tag style="margin: 0">{{ linkRelationLabel(lk.relation_type) }}</a-tag>
                    <a-tag color="geekblue" style="margin: 0">{{ linkTypeLabel(lk.target_type) }}</a-tag>
                    <a v-if="safeExtUrl(lk.target_meta?.url)" :href="safeExtUrl(lk.target_meta?.url)" target="_blank" rel="noopener noreferrer" class="sub-title">{{ lk.target_meta?.title || lk.target_id }}</a>
                    <a v-else-if="['requirement', 'task', 'defect'].includes(lk.target_type)" class="sub-title" style="cursor: pointer; color: #60a5fa" @click="navigateLinkTarget(lk)">
                      {{ lk.target_meta?.title || lk.target_id }}
                    </a>
                    <span v-else class="sub-title">{{ lk.target_meta?.title || lk.target_id }}</span>
                    <a-button v-if="!isReadonly" type="text" size="small" danger @click="removeLink(lk.id)">×</a-button>
                  </div>
                  <div v-if="!isReadonly && showLinkInput" class="inline-mini-add" style="margin-top: 6px; flex-wrap: wrap">
                    <a-select v-model:value="newLinkRelation" size="small" style="width: 102px" :options="LINK_RELATION_OPTIONS" />
                    <a-select v-model:value="newLinkType" size="small" style="width: 98px" @change="onLinkTypeChange">
                      <a-select-option value="requirement">关联需求</a-select-option>
                      <a-select-option value="task">关联任务</a-select-option>
                      <a-select-option value="defect">关联缺陷</a-select-option>
                      <a-select-option value="document">外部链接</a-select-option>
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
                        placeholder="输入编号或标题搜索..."
                        style="flex: 1; min-width: 190px"
                        @search="searchLinkEntities"
                        @focus="() => !linkEntityOptions.length && searchLinkEntities('')"
                      />
                    </template>
                    <template v-else>
                      <a-input v-model:value="newLinkTitle" size="small" placeholder="标题说明" style="width: 130px" />
                      <a-input v-model:value="newLinkTarget" size="small" placeholder="URL 或 Commit SHA" style="flex: 1; min-width: 150px" @press-enter="addLink" />
                    </template>
                    <a-button size="small" type="primary" @click="addLink">关联</a-button>
                    <a-button size="small" @click="showLinkInput = false">收起</a-button>
                  </div>
                  <div v-else-if="!isReadonly" class="empty-inline-tip">
                    <span v-if="!req.linked_doc && !(req.links || []).length">暂无外部关联</span>
                    <a @click="showLinkInput = true">+ 添加关联项</a>
                  </div>
                </a-tab-pane>
              </a-tabs>
            </section>

            <!-- 区块 7：动态与 3 级线程评论（评论框外置到下方常驻吸底舱） -->
            <WorkItemActivityStream
              entity-type="requirement"
              :entity-id="req.id"
              :comments="comments"
              :histories="req.histories || []"
              :users="users"
              :readonly="isReadonly"
              hide-composer
              @refresh="reloadAll"
              @preview-image="openImagePreview"
            />
          </div>

          <!-- 底部常驻折叠式 Sticky 评论舱（随时可评，不用滑到底） -->
          <div v-if="!isReadonly" class="sticky-composer-dock">
            <div v-if="!dockExpanded && isEmptyComment(dockHtml)" class="dock-collapsed" @click="dockExpanded = true">
              <MessageOutlined style="color: #60a5fa" />
              <span>发表评论、评审意见或 @提及成员（按 C 快速唤起）...</span>
            </div>
            <div v-else @keydown.ctrl.enter.prevent="submitDockComment" @keydown.meta.enter.prevent="submitDockComment">
              <MentionEditor
                ref="dockEditorRef"
                v-model:content="dockHtml"
                :users="mentionUsers"
                :editor-key="dockKey"
                placeholder="输入评论内容，@提及同事同步站内信与飞书，支持粘贴截图..."
              />
              <div class="dock-foot">
                <span class="dock-hint">Ctrl/⌘ + Enter 快速发送</span>
                <a-space :size="6">
                  <a-button size="small" @click="dockExpanded = false">收起</a-button>
                  <a-button type="primary" size="small" :loading="sendingDock" @click="submitDockComment">发送评论</a-button>
                </a-space>
              </div>
            </div>
          </div>
        </div>

        <!-- 右侧属性与 AI 双 Tab 栏（主次分层，首屏清爽无冗余长滚条） -->
        <aside class="side-col">
          <div class="side-tabs">
            <button type="button" class="side-tab-btn" :class="{ active: rightTab === 'props' }" @click="rightTab = 'props'">属性与排期</button>
            <button v-if="aiEnabled" type="button" class="side-tab-btn" :class="{ active: rightTab === 'ai' }" @click="rightTab = 'ai'">
              <RobotOutlined /> AI 助手
            </button>
          </div>

          <div v-if="rightTab === 'props'" class="props-pane">
            <!-- 核心高频属性 -->
            <div class="prop-item">
              <label>归属项目</label>
              <a-select :value="req.project_id || undefined" size="small" allow-clear show-search option-filter-prop="label" placeholder="📥 未立项公共需求池" :disabled="isReadonly" @change="(v: any) => onProjectChange(v || null)">
                <a-select-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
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
            </div>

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

            <div v-if="req.project_id" class="prop-grid-2">
              <div class="prop-item">
                <label>所属迭代</label>
                <a-select :value="req.sprint_id || undefined" size="small" allow-clear placeholder="需求池" :disabled="isReadonly" @change="(v: any) => onContainerScheduleChange({ sprint_id: v || null })">
                  <a-select-option v-for="sp in projSprints" :key="sp.id" :value="sp.id">{{ sp.name }}</a-select-option>
                </a-select>
              </div>
              <div class="prop-item">
                <label>关联版本</label>
                <a-select :value="req.version_id || undefined" size="small" allow-clear placeholder="不关联" :disabled="isReadonly" @change="(v: any) => patchField({ version_id: v || null })">
                  <a-select-option v-for="v in projVersions" :key="v.id" :value="v.id">{{ v.version_number }}</a-select-option>
                </a-select>
              </div>
            </div>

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
                <div class="static-val">{{ req.tasks_hours_total || 0 }}h（{{ req.task_done }}/{{ req.task_total }}）</div>
              </div>
              <div class="prop-item">
                <label>计划开始</label>
                <a-input
                  :value="req.planned_start || ''"
                  type="date"
                  size="small"
                  :disabled="isReadonly"
                  @blur="(e: any) => commitDateField('planned_start', e.target.value)"
                  @press-enter="(e: any) => commitDateField('planned_start', e.target.value)"
                />
              </div>
              <div class="prop-item">
                <label>计划截止</label>
                <a-input
                  :value="req.planned_end || ''"
                  type="date"
                  size="small"
                  :disabled="isReadonly"
                  @blur="(e: any) => commitDateField('planned_end', e.target.value)"
                  @press-enter="(e: any) => commitDateField('planned_end', e.target.value)"
                />
              </div>
            </div>
            <div v-if="scheduleSyncHint" class="schedule-sync-hint">{{ scheduleSyncHint }}</div>

            <!-- 次级低频属性折叠组（减少首屏压迫感） -->
            <button type="button" class="more-props-toggle" @click="showMoreProps = !showMoreProps">
              <span>更多归属与标签{{ extraPropsCount > 0 ? ` (${extraPropsCount})` : '' }}</span>
              <span>{{ showMoreProps ? '▴ 收起' : '▾ 展开' }}</span>
            </button>

            <div v-if="showMoreProps" class="more-props-box">
              <div v-if="req.project_id" class="prop-item">
                <label>关联里程碑节点</label>
                <a-select :value="req.milestone_id || undefined" size="small" allow-clear placeholder="不挂节点" :disabled="isReadonly" @change="(v: any) => onContainerScheduleChange({ milestone_id: v || null })">
                  <a-select-option v-for="ms in projMilestones" :key="ms.id" :value="ms.id">{{ ms.name }}</a-select-option>
                </a-select>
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
                <label>上级父需求（Epic）</label>
                <a-select
                  :value="req.parent_id || undefined"
                  size="small"
                  allow-clear
                  show-search
                  option-filter-prop="label"
                  placeholder="无（顶级需求）"
                  :disabled="isReadonly"
                  @change="(v: any) => patchField({ parent_id: v || null })"
                >
                  <a-select-option v-for="pr in parentReqCandidates" :key="pr.id" :value="pr.id" :label="`${pr.req_code} ${pr.title}`">
                    {{ pr.req_code }} · {{ pr.title }}
                  </a-select-option>
                </a-select>
              </div>
              <div class="prop-item">
                <label>关联 PRD 文档</label>
                <div style="display: flex; gap: 4px">
                  <a-select
                    :value="req.requirement_doc_id || undefined"
                    size="small"
                    allow-clear
                    show-search
                    option-filter-prop="label"
                    placeholder="不关联"
                    style="flex: 1; min-width: 0"
                    :disabled="isReadonly"
                    @change="(v: any) => patchField({ requirement_doc_id: v || null })"
                  >
                    <a-select-option v-for="d in prdDocs" :key="d.id" :value="d.id" :label="`${d.code || ''} ${d.title}`">
                      {{ d.code ? `[${d.code}] ` : '' }}{{ d.title }}
                    </a-select-option>
                  </a-select>
                  <a-button v-if="safeExtUrl(req.linked_doc?.link)" size="small" :href="safeExtUrl(req.linked_doc?.link)" target="_blank" rel="noopener noreferrer"><LinkOutlined /></a-button>
                </div>
              </div>
              <div class="prop-grid-2">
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
              <div class="prop-item">
                <label>自定义标签</label>
                <a-select
                  v-model:value="tagsDraft"
                  mode="tags"
                  size="small"
                  placeholder="输入标签回车"
                  :disabled="isReadonly"
                  @dropdown-visible-change="(open: boolean) => { tagsOpen = open; if (!open) commitArrayField('tags', tagsDraft, req?.tags || []) }"
                  @change="() => { if (!tagsOpen) commitArrayField('tags', tagsDraft, req?.tags || []) }"
                />
              </div>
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

    <!-- 加载 / 404 兜底态 -->
    <div v-else class="fallback-state">
      <a-spin v-if="loading" tip="加载需求详情中..." />
      <template v-else>
        <a-empty description="需求不存在或无访问权限" />
        <a-button style="margin-top: 12px" @click="mode === 'drawer' ? emit('close') : emit('back')">
          {{ mode === 'drawer' ? '关闭抽屉' : '返回需求池' }}
        </a-button>
      </template>
    </div>

    <WorkItemMediaPreview ref="mediaPreviewRef" />

    <!-- 需求变更管理（CR）一步留痕弹窗（去除繁琐二段审批，提交即升版留痕并通知干系人） -->
    <a-modal
      v-model:open="changeModalOpen"
      title="记录需求变更（自动升版留痕、生成前后 Diff 并通知研测）"
      width="720px"
      ok-text="确认变更并留痕"
      :confirm-loading="submittingChange"
      @ok="submitChange"
    >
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
          <a-textarea v-model:value="changeForm.reason" :rows="2" placeholder="说明变更背景（如客户补充需求、上游协议调整...）" />
        </a-form-item>
        <a-form-item label="受影响范围说明（可选）">
          <a-input v-model:value="changeForm.impact_summary" placeholder="如：影响 Android/iOS 支付页面与 3 条回归用例" />
        </a-form-item>
        <a-divider style="margin: 8px 0">直接修改需要调整的目标内容（未改动的字段保持原样）</a-divider>
        <div style="display: grid; grid-template-columns: 2fr 1fr; gap: 10px">
          <a-form-item label="需求标题">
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
        <a-form-item label="需求说明与业务规则">
          <MentionEditor v-model:content="changeForm.description" :users="mentionUsers" placeholder="调整需求正文、交互细节或异常规则..." />
        </a-form-item>
        <a-form-item label="验收标准（DoD）">
          <div class="dod-list" style="max-height: 140px; overflow-y: auto">
            <div v-for="(item, idx) in changeForm.acceptance_criteria" :key="item.id || idx" class="dod-row">
              <a-input v-model:value="item.title" size="small" style="flex: 1; margin-right: 6px" />
              <a-button type="text" size="small" danger @click="changeForm.acceptance_criteria.splice(idx, 1)">×</a-button>
            </div>
            <div class="inline-mini-add">
              <a-input v-model:value="crNewAcTitle" size="small" placeholder="+ 新增验收标准条目，按 Enter 添加" @press-enter="addCrAcItem" />
              <a-button size="small" @click="addCrAcItem">添加</a-button>
            </div>
          </div>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 一键发起研发自测准入单弹窗 -->
    <a-modal
      v-model:open="selfTestModalOpen"
      title="发起研发自测准入单（自动带入需求关联用例）"
      :confirm-loading="creatingSelfTest"
      @ok="confirmLaunchSelfTest"
    >
      <a-form layout="vertical" size="small">
        <a-form-item label="自测提测单名称" required>
          <a-input v-model:value="selfTestForm.name" />
        </a-form-item>
        <a-form-item label="关联测试计划">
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
            <a-input v-model:value="selfTestForm.build_ref" placeholder="如 release/v2.5 或构建号" />
          </a-form-item>
        </div>
        <a-form-item label="提测说明">
          <a-textarea v-model:value="selfTestForm.submit_note" :rows="2" placeholder="说明本次核心改动与测试回归关注点" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 智能拆分任务弹窗 -->
    <a-modal v-model:open="splitModalOpen" :title="`智能拆分子任务 · ${req?.req_code}`" width="760px" :confirm-loading="splitting" @ok="confirmSplit">
      <div style="display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; margin-bottom: 10px">
        <div>
          <span style="color: rgba(255,255,255,0.65); margin-right: 8px">勾选研发端侧：</span>
          <a-checkbox-group v-model:value="splitPlatforms" :options="PLATFORM_TAG_OPTIONS.filter((o) => o.value !== 'qa')" @change="rebuildSplitDrafts" />
        </div>
        <a-checkbox v-model:checked="splitIncludeQa" @change="rebuildSplitDrafts">
          同步生成 1 条测试验证任务
        </a-checkbox>
      </div>
      <div class="split-draft-list">
        <div v-for="(row, idx) in splitDraftRows" :key="idx" class="split-draft-row">
          <a-select v-model:value="row.task_type" size="small" style="width: 92px" :options="TASK_TYPE_OPTIONS" />
          <a-select v-model:value="row.platform_tag" size="small" allow-clear style="width: 95px" :options="PLATFORM_TAG_OPTIONS" />
          <a-input v-model:value="row.title" size="small" style="flex: 1" placeholder="子任务标题" />
          <a-select v-model:value="row.assignee_id" size="small" allow-clear show-search option-filter-prop="label" placeholder="责任人" style="width: 115px">
            <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
          </a-select>
          <a-input-number v-model:value="row.estimate_hours" size="small" :min="0.5" :step="2" style="width: 70px" />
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
  MessageOutlined,
  PaperClipOutlined,
  PlayCircleOutlined,
  RightOutlined,
  RobotOutlined,
  RocketOutlined,
  ShareAltOutlined,
  SwapOutlined,
  UserOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { isModuleEnabled } from '@/core/moduleRegistry'
import { useProjectStore } from '@/stores/project'
import { useUserStore } from '@/stores/user'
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
const userStore = useUserStore()
const aiEnabled = computed(() => isModuleEnabled('ai_platform'))
const testMgmtEnabled = computed(() => isModuleEnabled('test_management'))

const loading = ref(false)
const req = ref<WIRequirementItem | null>(null)
const comments = ref<WICommentItem[]>([])
const rightTab = ref<'props' | 'ai'>('props')
const traceTab = ref('cases')
const mediaPreviewRef = ref<InstanceType<typeof WorkItemMediaPreview> | null>(null)
const changesSectionRef = ref<HTMLElement | null>(null)
const traceSectionRef = ref<HTMLElement | null>(null)
let loadSeq = 0

const projVersions = ref<any[]>([])
const projSprints = ref<any[]>([])
const projMilestones = ref<any[]>([])
const projCandidateReqs = ref<WIRequirementItem[]>([])
const prdDocs = ref<Array<{ id: string; title: string; code?: string; link?: string }>>([])
const projectPlans = ref<any[]>([])

const isReadonly = computed(() => Boolean(props.readonly || req.value?.can_edit === false))
const isDraggingFiles = ref(false)
const ownerPopoverOpen = ref(false)
const showMoreProps = ref(false)
const scheduleSyncHint = ref('')

// 按需展开控制（空区块默认不显示空白输入框噪音）
const showAcSection = ref(false)
const showQuickSubInput = ref(false)
const showLinkInput = ref(false)

// 吸底快捷评论舱
const dockExpanded = ref(false)
const dockHtml = ref('')
const dockKey = ref(0)
const sendingDock = ref(false)

// 右侧防风暴草稿状态
const estHoursDraft = ref<number>(0)
const watchersDraft = ref<string[]>([])
const platformsDraft = ref<string[]>([])
const tagsDraft = ref<string[]>([])
const watchersOpen = ref(false)
const platformsOpen = ref(false)
const tagsOpen = ref(false)

// 标题/描述编辑
const editingTitle = ref(false)
const titleDraft = ref('')
const editingDesc = ref(false)
const descDraft = ref('')
const savingDesc = ref(false)
const uploadingAtt = ref(false)

// DoD 与子需求/子任务
const newAcTitle = ref('')
const addingChildReq = ref(false)
const newChildReqTitle = ref('')
const creatingChildReq = ref(false)
const quickSubType = ref('dev')
const quickSubTitle = ref('')
const quickSubHours = ref<number>(8)
const creatingSub = ref(false)

// 通用关联
const newLinkRelation = ref('relates_to')
const newLinkType = ref('requirement')
const newLinkTitle = ref('')
const newLinkTarget = ref('')
const selectedLinkEntityId = ref<string | undefined>(undefined)
const linkEntityOptions = ref<Array<{ value: string; label: string; title: string; code: string }>>([])

// 需求变更（CR）一步留痕弹窗
const changeModalOpen = ref(false)
const submittingChange = ref(false)
const crNewAcTitle = ref('')
const changeForm = ref<any>({
  change_type: 'scope',
  reason: '',
  impact_summary: '',
  impact_hours: undefined,
  impact_days: undefined,
  title: '',
  priority: 'P1',
  estimate_hours: 8,
  planned_start: '',
  planned_end: '',
  platform_tags: [] as string[],
  description: '',
  acceptance_criteria: [] as Array<{ id?: string; title: string; done?: boolean }>,
})

// 自测提测弹窗
const selfTestModalOpen = ref(false)
const creatingSelfTest = ref(false)
const selfTestForm = ref({
  name: '',
  plan_id: undefined as string | undefined,
  platform_type: 'web',
  build_ref: '',
  submit_note: '',
})

// 多端拆分弹窗
const splitModalOpen = ref(false)
const splitting = ref(false)
const splitPlatforms = ref<string[]>(['backend', 'web'])
const splitIncludeQa = ref(true)
const splitDraftRows = ref<Array<{ title: string; task_type: string; platform_tag?: string; assignee_id?: string; estimate_hours: number }>>([])

const projects = computed(() => projectStore.projects)
const users = computed(() => projectStore.users)
const mentionUsers = computed<MentionUser[]>(() =>
  users.value.map((u) => ({ id: u.id, value: u.full_name || u.username, username: u.username }))
)
const dockEditorRef = ref<any>(null)
let dragDepth = 0

function safeExtUrl(url?: string | null): string | undefined {
  const s = (url || '').trim()
  if (!s) return undefined
  if (/^https?:\/\//i.test(s) || s.startsWith('/')) return s
  return undefined
}

function formatDescToHtml(raw?: string | null): string {
  const s = raw || ''
  if (!s) return ''
  if (/<[a-z][\s\S]*>/i.test(s)) return s
  return s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/\r?\n/g, '<br>')
}

const acItems = computed(() => req.value?.acceptance_criteria || [])
const safeDescHtml = computed(() => sanitizeHtml(formatDescToHtml(req.value?.description), { highlightMentions: true }))

const canAssignToMe = computed(() => {
  const myId = userStore.userInfo?.id
  return Boolean(myId && req.value?.owner_id !== myId)
})

const extraPropsCount = computed(() => {
  if (!req.value) return 0
  let n = 0
  if (req.value.milestone_id) n++
  if (req.value.parent_id) n++
  if (req.value.requirement_doc_id) n++
  if ((req.value.platform_tags || []).length) n++
  if ((req.value.watcher_ids || []).length) n++
  if ((req.value.tags || []).length) n++
  return n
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

const NEXT_STATUS_MAP: Record<string, { value: string; label: string }> = {
  draft: { value: 'reviewing', label: '提交评审' },
  reviewing: { value: 'ready', label: '✓ 评审通过' },
  ready: { value: 'in_progress', label: '▶ 开始研发' },
  in_progress: { value: 'testing', label: '🚀 转提测' },
  testing: { value: 'accepted', label: '✓ 验收通过' },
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
    showAcSection.value = false
    showQuickSubInput.value = false
    showLinkInput.value = false
    ownerPopoverOpen.value = false
    scheduleSyncHint.value = ''
    dockExpanded.value = false
    dockHtml.value = ''
    dockKey.value++
    linkEntityOptions.value = []
    selectedLinkEntityId.value = undefined
    reloadAll()
  },
  { immediate: true }
)

async function patchField(patch: Record<string, any>) {
  if (!req.value || isReadonly.value) return
  const prevStart = req.value.planned_start
  const prevEnd = req.value.planned_end
  const prevVer = req.value.version_id
  try {
    const updated = await requirementApi.update(req.value.id, patch)
    if (
      ('sprint_id' in patch && patch.sprint_id) ||
      ('milestone_id' in patch && patch.milestone_id)
    ) {
      if (
        updated.planned_start !== prevStart ||
        updated.planned_end !== prevEnd ||
        updated.version_id !== prevVer
      ) {
        scheduleSyncHint.value = '✨ 已跟随迭代/节点排期与版本，可按需微调'
      }
    }
    await reloadAll()
    if (req.value) emit('updated', req.value)
  } catch (e: any) {
    if (req.value) syncDraftsFromReq(req.value)
    message.error(e?.response?.data?.detail || '更新失败')
  }
}

async function onContainerScheduleChange(patch: Record<string, any>) {
  scheduleSyncHint.value = ''
  await patchField(patch)
}

function goWriteTestCase() {
  if (!req.value) return
  router.push({
    path: '/cases/list',
    query: {
      ...(req.value.project_id ? { projectId: req.value.project_id } : {}),
      requirementId: req.value.id,
      quickCreate: '1',
    },
  })
}

function goAiGenerateCases() {
  if (!req.value) return
  router.push({
    path: '/testing/ai-studio',
    query: {
      tab: 'generate',
      requirementId: req.value.id,
    },
  })
}

async function assignOwnerToMe() {
  const myId = userStore.userInfo?.id
  if (!myId) return
  ownerPopoverOpen.value = false
  await patchField({ owner_id: myId })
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

async function commitDateField(field: 'planned_start' | 'planned_end', rawVal: string) {
  if (!req.value || isReadonly.value) return
  const nextVal = (rawVal || '').trim() || null
  const curVal = (req.value[field] || null) as string | null
  if (nextVal === curVal) return
  scheduleSyncHint.value = ''
  await patchField({ [field]: nextVal })
}

function startEditDesc() {
  if (!req.value) return
  descDraft.value = formatDescToHtml(req.value.description)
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

// 吸底评论发送
function isEmptyComment(html: string): boolean {
  const plain = (html || '').replace(/<[^>]+>/g, '').replace(/&nbsp;/g, ' ').trim()
  return !plain && !/<img\b/i.test(html || '')
}
async function submitDockComment() {
  if (!req.value || isEmptyComment(dockHtml.value)) {
    message.warning('请输入评论内容')
    return
  }
  sendingDock.value = true
  try {
    await requirementApi.createComment(req.value.id, { content: dockHtml.value })
    dockHtml.value = ''
    dockKey.value++
    dockExpanded.value = false
    message.success('评论已发送')
    await reloadAll()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '发送失败')
  } finally {
    sendingDock.value = false
  }
}
function focusComment() {
  if (!isReadonly.value) {
    dockExpanded.value = true
    nextTick(() => dockEditorRef.value?.focus?.())
  }
}
defineExpose({ focusComment })

// 附件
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
    for (const f of files) uploaded.push(await workItemAttachmentApi.upload(f))
    await patchField({ attachments: [...(req.value.attachments || []), ...uploaded] })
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
function onDragEnterFiles() {
  dragDepth++
  isDraggingFiles.value = true
}
function onDragLeaveFiles() {
  dragDepth = Math.max(0, dragDepth - 1)
  if (dragDepth === 0) isDraggingFiles.value = false
}
function onDropFiles(e: DragEvent) {
  dragDepth = 0
  isDraggingFiles.value = false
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

// 子需求与子任务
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
    message.success(`已发起自测提测单 ${created.self_test_code}`)
    await reloadAll()
    if (req.value) emit('updated', req.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '发起自测提测失败')
  } finally {
    creatingSelfTest.value = false
  }
}

// 智能拆分子任务
function rebuildSplitDrafts() {
  if (!req.value) return
  const pMap = Object.fromEntries(PLATFORM_TAG_OPTIONS.map((o) => [o.value, o.label]))
  const devPlats = splitPlatforms.value.filter((p) => p !== 'qa')
  const totalCount = devPlats.length + (splitIncludeQa.value ? 1 : 0)
  const totalEst = Number(req.value.estimate_hours || 0)
  const perHours = totalEst > 0 && totalCount > 0 ? Math.max(1, Math.round((totalEst / totalCount) * 2) / 2) : 0

  const rows = devPlats.map((p) => ({
    title: `[${pMap[p] || p}] ${req.value!.title}`,
    task_type: 'dev',
    platform_tag: p,
    assignee_id: req.value!.dev_owner_id || undefined,
    estimate_hours: perHours || 8,
  }))
  if (splitIncludeQa.value) {
    rows.push({
      title: `[测试验证] ${req.value.title}`,
      task_type: 'test',
      platform_tag: 'qa',
      assignee_id: req.value.qa_owner_id || undefined,
      estimate_hours: perHours || 4,
    })
  }
  splitDraftRows.value = rows
}
function openSplitModal() {
  if (!req.value) return
  const rawPlats = (req.value.platform_tags || []).filter((p) => p !== 'qa')
  splitPlatforms.value = rawPlats.length ? [...rawPlats] : ['backend', 'web']
  splitIncludeQa.value = true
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

// 需求变更（CR）一步留痕
function openChangeModal() {
  if (!req.value) return
  crNewAcTitle.value = ''
  changeForm.value = {
    change_type: 'scope',
    reason: '',
    impact_summary: '',
    impact_hours: undefined,
    impact_days: undefined,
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
      apply_immediately: true,
      title: changeForm.value.title?.trim() || undefined,
      priority: changeForm.value.priority,
      estimate_hours: changeForm.value.estimate_hours,
      planned_start: changeForm.value.planned_start || null,
      planned_end: changeForm.value.planned_end || null,
      platform_tags: changeForm.value.platform_tags || [],
      description: changeForm.value.description ?? '',
      acceptance_criteria: (changeForm.value.acceptance_criteria || []).filter((x: any) => x?.title?.trim()),
    })
    message.success('需求变更已留痕升版，并自动通知研测干系人')
    changeModalOpen.value = false
    await reloadAll()
    if (req.value) emit('updated', req.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '提交变更失败')
  } finally {
    submittingChange.value = false
  }
}
async function quickApproveLegacyChange(ch: WIRequirementChangeItem) {
  if (!req.value) return
  await requirementApi.decideChange(req.value.id, ch.id, { decision: 'approved' })
  message.success('变更已生效')
  await reloadAll()
  if (req.value) emit('updated', req.value)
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
  if (bPlat !== aPlat && 'platform_tags' in (ch.after_snapshot || {})) {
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

// 通用 Links
function openLinkAdder() {
  traceTab.value = 'links'
  showLinkInput.value = true
  if (!linkEntityOptions.value.length && ['requirement', 'task', 'defect'].includes(newLinkType.value)) {
    searchLinkEntities('')
  }
  nextTick(() => traceSectionRef.value?.scrollIntoView({ behavior: 'smooth', block: 'center' }))
}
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
  if (['requirement', 'task', 'defect'].includes(newLinkType.value)) searchLinkEntities('')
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
      showLinkInput.value = false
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
    showLinkInput.value = false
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
  background: #17171a;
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
  background: #1b1b1f;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}
.nav-left,
.nav-right,
.drawer-pager {
  display: flex;
  align-items: center;
  gap: 6px;
}
.back-stack-btn { padding: 0 6px; color: #93c5fd; font-weight: 600; }
.pager-idx { font-size: 12px; color: rgba(255, 255, 255, 0.55); min-width: 34px; text-align: center; }
.code-badge {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-weight: 700;
  font-size: 12px;
  color: #69b1ff;
  background: rgba(24, 144, 255, 0.14);
  border: 1px solid rgba(24, 144, 255, 0.35);
  padding: 2px 8px;
  border-radius: 5px;
  cursor: pointer;
}
.mini-ic { font-size: 11px; margin-left: 3px; opacity: 0.7; }
.ghost-btn,
.icon-btn { color: rgba(255, 255, 255, 0.68); }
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
.ai-nav-btn:hover { background: rgba(6, 182, 212, 0.28); color: #cffafe; }

/* 吸顶标题与操作栏 */
.sticky-title-bar {
  flex-shrink: 0;
  padding: 12px 20px 10px;
  background: #1a1a1e;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.parent-crumb { font-size: 12px; color: rgba(255, 255, 255, 0.52); }
.parent-crumb a { color: #a78bfa; }
.title-display {
  font-size: 17px;
  font-weight: 700;
  line-height: 1.38;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 8px;
}
.title-display.is-readonly { cursor: default; }
.title-edit-ic { font-size: 13px; opacity: 0.35; }
.title-display:hover .title-edit-ic { opacity: 1; color: #69b1ff; }

.status-action-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
}
.flow-arrow { color: rgba(255, 255, 255, 0.35); font-size: 12px; }
.primary-flow-btn {
  height: 24px;
  padding: 0 10px;
  border-radius: 5px;
  border: 1px solid #1677ff;
  background: #1677ff;
  color: #fff;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}
.primary-flow-btn:hover { background: #4096ff; border-color: #4096ff; }
.strip-sep { width: 1px; height: 14px; background: rgba(255, 255, 255, 0.12); margin: 0 2px; }
.overdue-pill {
  font-size: 11.5px;
  font-weight: 600;
  color: #ff7875;
  background: rgba(255, 77, 79, 0.15);
  border: 1px solid rgba(255, 77, 79, 0.35);
  padding: 0 7px;
  border-radius: 4px;
  line-height: 20px;
}
.owner-chip {
  height: 25px;
  padding: 0 10px;
  border-radius: 13px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(255, 255, 255, 0.045);
  color: rgba(255, 255, 255, 0.88);
  font-size: 12px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
}
.owner-chip:hover:not(.is-readonly) { border-color: rgba(64, 169, 255, 0.55); background: rgba(24, 144, 255, 0.14); }
.owner-chip.is-readonly { cursor: default; }
.owner-ic { font-size: 11px; color: #69b1ff; }
.owner-lbl { color: rgba(255, 255, 255, 0.48); }
.owner-val { font-weight: 500; }
.strip-right-actions { margin-left: auto; display: flex; align-items: center; gap: 6px; }

/* 主体双栏 */
.split-body { flex: 1; min-height: 0; display: flex; overflow: hidden; }
.left-col-shell {
  position: relative;
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.drag-overlay {
  position: absolute;
  inset: 10px;
  z-index: 30;
  border-radius: 10px;
  border: 2px dashed #60a5fa;
  background: rgba(16, 24, 36, 0.88);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  pointer-events: none;
}
.main-col {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 20px 22px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* 通透分隔区块（告别厚重卡片套卡片） */
.content-block {
  padding-bottom: 14px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.07);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.block-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.block-title {
  font-size: 13px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.88);
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.cnt-pill {
  font-size: 11px;
  padding: 0 6px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.08);
  color: rgba(255, 255, 255, 0.65);
}
.hrs-pill {
  font-size: 11px;
  padding: 0 6px;
  border-radius: 4px;
  background: rgba(59, 130, 246, 0.16);
  color: #93c5fd;
}
.head-op { font-size: 12px; color: rgba(255, 255, 255, 0.56); padding: 0 6px; }
.head-op:hover { color: #69b1ff; }

.rich-view { font-size: 13px; line-height: 1.65; color: rgba(255, 255, 255, 0.86); }
.rich-view :deep(img) {
  max-width: 340px;
  max-height: 220px;
  border-radius: 6px;
  cursor: zoom-in;
  border: 1px solid #303030;
}
.empty-cta {
  padding: 10px 12px;
  border-radius: 6px;
  border: 1px dashed rgba(255, 255, 255, 0.13);
  color: rgba(255, 255, 255, 0.42);
  font-size: 12.5px;
  cursor: pointer;
}
.empty-cta:hover { border-color: rgba(24, 144, 255, 0.48); color: rgba(255, 255, 255, 0.78); background: rgba(24, 144, 255, 0.05); }

.micro-pill-bar { display: flex; align-items: center; flex-wrap: wrap; gap: 7px; margin-top: 2px; }
.micro-pill {
  height: 26px;
  padding: 0 10px;
  border-radius: 13px;
  border: 1px solid rgba(255, 255, 255, 0.11);
  background: rgba(255, 255, 255, 0.03);
  color: rgba(255, 255, 255, 0.62);
  font-size: 12px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
  transition: all 0.15s;
}
.micro-pill:hover { border-color: rgba(24, 144, 255, 0.5); color: #69b1ff; background: rgba(24, 144, 255, 0.1); }

.empty-inline-tip {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.4);
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 2px 0;
}
.empty-inline-tip a { color: #69b1ff; cursor: pointer; }

.att-grid { display: flex; flex-wrap: wrap; gap: 8px; }
.att-chip {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 8px;
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid rgba(255, 255, 255, 0.09);
  border-radius: 6px;
  max-width: 230px;
}
.att-thumb { width: 36px; height: 36px; object-fit: cover; border-radius: 4px; cursor: zoom-in; }
.att-icon { width: 32px; height: 32px; display: flex; align-items: center; justify-content: center; background: rgba(59, 130, 246, 0.14); color: #60a5fa; border-radius: 4px; cursor: pointer; }
.att-info { min-width: 0; flex: 1; cursor: pointer; }
.att-name { font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.att-meta { font-size: 11px; color: rgba(255, 255, 255, 0.42); }

.dod-list,
.sub-task-list,
.cr-list,
.trace-list { display: flex; flex-direction: column; gap: 5px; }
.dod-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 3px 6px;
  border-radius: 5px;
  background: rgba(255, 255, 255, 0.025);
}
.line-done { text-decoration: line-through; color: rgba(255, 255, 255, 0.45); }
.inline-mini-add { display: flex; gap: 6px; margin-top: 4px; }
.sub-req-box { padding-bottom: 6px; border-bottom: 1px dashed rgba(255, 255, 255, 0.09); display: flex; flex-direction: column; gap: 5px; }
.sub-line {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 8px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.028);
  font-size: 12.5px;
}
.sub-line:hover { background: rgba(255, 255, 255, 0.05); }
.sub-title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: rgba(255, 255, 255, 0.88); }
.depth-tag { font-size: 10px; padding: 0 4px; border-radius: 3px; background: rgba(168, 85, 247, 0.2); color: #c084fc; }
.sub-meta { font-size: 11px; color: rgba(255, 255, 255, 0.48); white-space: nowrap; }

.cr-card {
  padding: 9px 11px;
  border-radius: 7px;
  background: rgba(245, 158, 11, 0.05);
  border: 1px solid rgba(245, 158, 11, 0.22);
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.cr-head { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 6px; }
.impact-pill { font-size: 11px; color: #fbbf24; background: rgba(245, 158, 11, 0.16); padding: 1px 6px; border-radius: 4px; }
.cr-reason,
.cr-impact { font-size: 12px; color: rgba(255, 255, 255, 0.85); }
.cr-diff-table {
  display: flex;
  flex-direction: column;
  gap: 3px;
  background: rgba(0, 0, 0, 0.22);
  border-radius: 5px;
  padding: 6px 8px;
  font-size: 12px;
}
.diff-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.diff-field { color: rgba(255, 255, 255, 0.55); min-width: 72px; }
.diff-old { color: #f87171; text-decoration: line-through; }
.diff-arrow { color: rgba(255, 255, 255, 0.35); }
.diff-new { color: #34d399; font-weight: 500; }
.cr-actions { display: flex; gap: 8px; margin-top: 4px; }

.compact-trace-tabs :deep(.ant-tabs-nav) { margin-bottom: 8px; }

/* 底部常驻吸底评论舱 */
.sticky-composer-dock {
  flex-shrink: 0;
  padding: 9px 18px 11px;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  background: #1a1a1e;
}
.dock-collapsed {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 12px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid rgba(255, 255, 255, 0.11);
  color: rgba(255, 255, 255, 0.48);
  font-size: 12.5px;
  cursor: text;
}
.dock-collapsed:hover { border-color: rgba(24, 144, 255, 0.5); color: rgba(255, 255, 255, 0.82); }
.dock-foot { margin-top: 6px; display: flex; justify-content: space-between; align-items: center; }
.dock-hint { font-size: 11px; color: rgba(255, 255, 255, 0.4); }

/* 右侧属性栏 */
.side-col {
  width: 296px;
  flex-shrink: 0;
  border-left: 1px solid rgba(255, 255, 255, 0.08);
  background: #161619;
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.side-tabs { display: grid; grid-template-columns: 1fr 1fr; border-bottom: 1px solid rgba(255, 255, 255, 0.08); flex-shrink: 0; }
.side-tab-btn {
  height: 36px;
  background: transparent;
  border: none;
  border-bottom: 2px solid transparent;
  color: rgba(255, 255, 255, 0.55);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
}
.side-tab-btn.active { color: #69b1ff; border-bottom-color: #1890ff; background: rgba(24, 144, 255, 0.06); }
.props-pane { flex: 1; overflow-y: auto; padding: 12px 14px 20px; display: flex; flex-direction: column; gap: 9px; }
.ai-pane { flex: 1; min-height: 0; display: flex; flex-direction: column; overflow: hidden; }
.prop-item { display: flex; flex-direction: column; gap: 3px; }
.prop-item label { font-size: 11px; color: rgba(255, 255, 255, 0.48); }
.prop-grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.static-val { font-size: 12px; color: rgba(255, 255, 255, 0.78); padding: 4px 8px; background: rgba(255, 255, 255, 0.04); border-radius: 4px; }
.more-props-toggle {
  margin-top: 4px;
  padding: 6px 8px;
  border-radius: 6px;
  border: 1px dashed rgba(255, 255, 255, 0.12);
  background: rgba(255, 255, 255, 0.02);
  color: rgba(255, 255, 255, 0.62);
  font-size: 12px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  cursor: pointer;
}
.more-props-toggle:hover { border-color: rgba(24, 144, 255, 0.45); color: #69b1ff; }
.more-props-box { display: flex; flex-direction: column; gap: 9px; padding-top: 2px; }
.dev-done-promote-banner {
  margin-top: 8px;
  padding: 7px 12px;
  border-radius: 7px;
  background: rgba(37, 99, 235, 0.14);
  border: 1px solid rgba(59, 130, 246, 0.42);
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12.5px;
  color: rgba(255, 255, 255, 0.92);
}
.trace-case-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.schedule-sync-hint {
  font-size: 11.5px;
  color: #34d399;
  background: rgba(16, 185, 129, 0.1);
  border-radius: 5px;
  padding: 4px 8px;
}

.fallback-state { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; }
.split-draft-list { display: flex; flex-direction: column; gap: 8px; }
.split-draft-row { display: flex; align-items: center; gap: 6px; }
</style>
