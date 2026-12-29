<template>
  <div class="wi-detail-core" :class="{ 'is-drawer': mode === 'drawer', 'is-page': mode === 'page' }" @paste="handleGlobalPaste">
    <template v-if="task">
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
          <a-tooltip title="点击复制任务编号">
            <span class="code-badge" @click="copyCode">{{ task.task_code }} <CopyOutlined class="mini-ic" /></span>
          </a-tooltip>
          <a-tag color="purple" style="margin: 0">L{{ task.depth || 1 }}</a-tag>
          <a-tag v-if="task.is_blocked" color="red" style="margin: 0">🚧 阻塞中</a-tag>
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
            entity-type="wi_task"
            :entity-ids="[task.id]"
            :entity-title="`${task.task_code} ${task.title}`"
            size="small"
          />
          <a-tooltip v-if="mode === 'drawer'" title="全屏页面打开">
            <a-button type="text" size="small" class="icon-btn" @click="emit('open-fullscreen', task.id)">
              <ExpandOutlined />
            </a-button>
          </a-tooltip>
          <a-dropdown v-if="!isReadonly" placement="bottomRight" :trigger="['click']">
            <a-button type="text" size="small" class="icon-btn"><EllipsisOutlined /></a-button>
            <template #overlay>
              <a-menu>
                <a-menu-item key="block" @click="openBlockModal">
                  <StopOutlined /> {{ task.is_blocked ? '修改阻塞原因 / 解除' : '标记为阻塞' }}
                </a-menu-item>
                <a-menu-divider />
                <a-menu-item key="delete" danger @click="confirmDelete"><DeleteOutlined /> 删除任务</a-menu-item>
              </a-menu>
            </template>
          </a-dropdown>
          <a-tooltip v-if="mode === 'drawer'" title="关闭 (Esc)">
            <a-button type="text" size="small" class="icon-btn" @click="emit('close')"><CloseOutlined /></a-button>
          </a-tooltip>
        </div>
      </div>

      <!-- ==================== 2. 双栏主体 ==================== -->
      <div class="split-body">
        <div class="main-col">
          <!-- 父任务面包屑（L1 > L2 > L3）& 所属需求卡片 -->
          <div v-if="(task.ancestors || []).length || task.parent_requirement" class="crumb-row">
            <template v-if="task.parent_requirement">
              <span class="crumb-pill req-pill" @click="openParentReq(task.parent_requirement.id)">
                需求 {{ task.parent_requirement.req_code }} · {{ task.parent_requirement.title }}
                <a-tag v-if="task.parent_requirement.spec_version > 1" color="orange" style="margin-left: 4px; font-size: 10px">
                  v{{ task.parent_requirement.spec_version }}
                </a-tag>
              </span>
              <a-button
                v-if="task.status === 'done' && task.task_type !== 'test'"
                type="link"
                size="small"
                style="padding: 0 4px"
                @click="openParentReq(task.parent_requirement.id)"
              >
                <RocketOutlined /> 前往需求发起提测
              </a-button>
            </template>
            <template v-for="anc in task.ancestors || []" :key="anc.id">
              <span class="crumb-sep">/</span>
              <a class="crumb-link" @click="openSubTask(anc.id)">{{ anc.task_code }} {{ anc.title }}</a>
            </template>
          </div>

          <!-- 阻塞置顶红框预警 -->
          <div v-if="task.is_blocked" class="blocker-banner">
            <div class="bb-left">
              <strong>🚧 当前任务处于阻塞状态</strong>
              <div class="bb-reason">{{ task.blocked_reason || '未填写阻塞原因，请点击右侧补充或协同解阻' }}</div>
            </div>
            <a-space v-if="!isReadonly" :size="6">
              <a-button size="small" @click="openBlockModal">编辑原因</a-button>
              <a-button size="small" type="primary" @click="clearBlocker">解除阻塞</a-button>
            </a-space>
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
              <span>{{ task.title }}</span>
              <EditOutlined v-if="!isReadonly" class="title-edit-ic" />
            </div>
          </div>

          <!-- 状态流转与快捷操作条 -->
          <div class="status-action-bar">
            <a-select
              :value="task.status"
              size="small"
              style="width: 112px"
              :disabled="isReadonly"
              @change="(v: any) => patchField({ status: String(v) })"
            >
              <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
            </a-select>
            <a-button v-if="!isReadonly && nextStatusAction" type="primary" size="small" @click="patchField({ status: nextStatusAction.value })">
              → {{ nextStatusAction.label }}
            </a-button>
            <a-button v-if="!isReadonly && !task.is_blocked" size="small" danger ghost @click="openBlockModal">
              <StopOutlined /> 标记阻塞
            </a-button>
            <a-tag :color="task.task_type === 'test' ? 'purple' : task.task_type === 'design' ? 'cyan' : 'blue'" style="margin: 0">
              {{ taskTypeLabel }}
            </a-tag>
            <a-tag v-if="task.platform_tag" style="margin: 0">{{ task.platform_tag }}</a-tag>
            <a-tag :color="task.priority === 'P0' ? 'red' : task.priority === 'P1' ? 'orange' : 'blue'" style="margin: 0">{{ task.priority }}</a-tag>
            <a-tag v-if="task.is_overdue" color="error" style="margin: 0">已逾期</a-tag>
          </div>

          <!-- 富文本描述 -->
          <section class="card-block">
            <div class="block-head">
              <span class="block-title">任务描述与技术要点</span>
              <a-space v-if="!isReadonly" :size="6">
                <a-button v-if="!editingDesc" type="link" size="small" @click="startEditDesc"><EditOutlined /> 编辑说明</a-button>
                <template v-else>
                  <a-button size="small" @click="editingDesc = false">取消</a-button>
                  <a-button type="primary" size="small" :loading="savingDesc" @click="saveDesc">保存</a-button>
                </template>
              </a-space>
            </div>
            <div v-if="editingDesc">
              <MentionEditor v-model:content="descDraft" :users="mentionUsers" placeholder="填写实现思路、接口约定、联调要点，支持粘贴截图..." />
            </div>
            <div v-else class="rich-view" @click="handleRichClick">
              <div v-if="task.description" v-html="safeDescHtml" />
              <div v-else class="empty-hint" @click="!isReadonly && startEditDesc()">暂无详细描述，点击补充任务说明...</div>
            </div>
          </section>

          <!-- 3 级父子任务面板（最多 3 级 L1 -> L2 -> L3） -->
          <section class="card-block">
            <div class="block-head">
              <span class="block-title">
                下级子任务（{{ task.subtask_done || 0 }}/{{ task.subtask_total || 0 }}）
                <a-tag color="purple" style="margin-left: 6px">当前 L{{ task.depth || 1 }} / 最多 3 级</a-tag>
                <a-tag v-if="(task.subtask_hours_total || 0) > 0" color="geekblue" style="margin: 0">子任务合计 {{ task.subtask_hours_total }}h</a-tag>
              </span>
            </div>
            <div class="subtask-tree">
              <template v-for="sub in task.subtasks || []" :key="sub.id">
                <!-- L2 子任务 -->
                <div class="sub-line">
                  <a-tag color="blue" style="margin: 0; cursor: pointer" @click="openSubTask(sub.id)">{{ sub.task_code }}</a-tag>
                  <span class="depth-tag">L{{ sub.depth || 2 }}</span>
                  <a class="sub-title" @click="openSubTask(sub.id)">{{ sub.title }}</a>
                  <a-tag v-if="sub.is_blocked" color="red" style="margin: 0">阻塞</a-tag>
                  <span class="sub-meta">{{ sub.assignee?.full_name || sub.assignee?.username || '未指派' }} · {{ sub.estimate_hours ?? 0 }}h</span>
                  <a-select :value="sub.status" size="small" style="width: 96px" :disabled="isReadonly" @change="(v: any) => quickUpdateChildStatus(sub, String(v))">
                    <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
                  </a-select>
                  <a-button
                    v-if="!isReadonly && (sub.depth || 2) < 3"
                    type="link"
                    size="small"
                    style="padding: 0 4px"
                    @click="openInlineL3(sub.id)"
                  >
                    + L3
                  </a-button>
                </div>
                <!-- L3 孙任务 -->
                <div v-for="g in sub.children || []" :key="g.id" class="sub-line l3-indent">
                  <span class="l3-branch">└</span>
                  <a-tag color="cyan" style="margin: 0; cursor: pointer" @click="openSubTask(g.id)">{{ g.task_code }}</a-tag>
                  <span class="depth-tag">L3</span>
                  <a class="sub-title" @click="openSubTask(g.id)">{{ g.title }}</a>
                  <span class="sub-meta">{{ g.assignee?.full_name || g.assignee?.username || '未指派' }} · {{ g.estimate_hours ?? 0 }}h</span>
                  <a-select :value="g.status" size="small" style="width: 96px" :disabled="isReadonly" @change="(v: any) => quickUpdateChildStatus(g, String(v))">
                    <a-select-option v-for="s in TASK_STATUS_OPTIONS" :key="s.value" :value="s.value">{{ s.label }}</a-select-option>
                  </a-select>
                </div>
                <!-- 行内新建 L3 孙任务 -->
                <div v-if="addingL3ParentId === sub.id && !isReadonly" class="inline-mini-add l3-indent">
                  <a-input v-model:value="l3Title" size="small" placeholder="输入 L3 孙任务标题按 Enter..." @press-enter="createSubTask(sub.id, l3Title, l3Hours)" />
                  <a-input-number v-model:value="l3Hours" size="small" :min="0.5" :step="1" style="width: 68px" />
                  <a-button size="small" type="primary" @click="createSubTask(sub.id, l3Title, l3Hours)">添加</a-button>
                  <a-button size="small" @click="addingL3ParentId = null">取消</a-button>
                </div>
              </template>

              <div v-if="!isReadonly && (task.depth || 1) < 3" class="inline-mini-add">
                <a-input v-model:value="newSubTitle" size="small" :placeholder="`+ 添加 L${(task.depth || 1) + 1} 子任务按 Enter（自动继承项目/需求/迭代）`" @press-enter="createSubTask(task.id, newSubTitle, newSubHours)" />
                <a-input-number v-model:value="newSubHours" size="small" :min="0.5" :step="2" style="width: 72px" placeholder="工时h" />
                <a-button size="small" type="primary" ghost :loading="creatingSub" @click="createSubTask(task.id, newSubTitle, newSubHours)">新增子任务</a-button>
              </div>
              <div v-else-if="(task.depth || 1) >= 3" class="empty-hint">已达最大 3 级任务深度（L3），如需细化步骤可使用下方「执行检查清单」。</div>
            </div>
          </section>

          <!-- 执行检查清单（Checklist） -->
          <section class="card-block">
            <div class="block-head">
              <span class="block-title">
                执行检查清单（Checklist）
                <span class="mini-stat">{{ task.checklist_done || 0 }}/{{ task.checklist_total || 0 }}</span>
              </span>
            </div>
            <div class="dod-list">
              <div v-for="(ck, idx) in checklist" :key="ck.id || idx" class="dod-row">
                <a-checkbox :checked="Boolean(ck.done)" :disabled="isReadonly" @change="toggleCheck(idx)">
                  <span :class="{ 'line-done': ck.done }">{{ ck.title }}</span>
                </a-checkbox>
                <a-button v-if="!isReadonly" type="text" size="small" danger @click="removeCheck(idx)">×</a-button>
              </div>
              <div v-if="!isReadonly" class="inline-mini-add">
                <a-input v-model:value="newCheckTitle" size="small" placeholder="+ 添加执行检查项按 Enter..." @press-enter="addCheck" />
                <a-button size="small" @click="addCheck">添加</a-button>
              </div>
            </div>
          </section>

          <!-- 工时填报明细（Worklog） -->
          <section ref="worklogSectionRef" class="card-block">
            <div class="block-head">
              <span class="block-title">
                工时登记明细（实际 {{ task.actual_hours ?? 0 }}h / 预估 {{ task.estimate_hours ?? 0 }}h）
              </span>
              <a-progress
                :percent="hoursPercent"
                :status="hoursPercent > 100 ? 'exception' : 'active'"
                size="small"
                style="width: 140px; margin: 0"
              />
            </div>
            <div v-if="!isReadonly" class="inline-mini-add">
              <a-input v-model:value="wlDate" type="date" size="small" style="width: 132px" />
              <a-input-number v-model:value="wlHours" size="small" :min="0.5" :max="24" :step="0.5" style="width: 82px" placeholder="小时" />
              <a-input v-model:value="wlNote" size="small" style="flex: 1" placeholder="今日工作说明（可选）" @press-enter="submitWorklog" />
              <a-button size="small" type="primary" :loading="savingWl" @click="submitWorklog">+ 登记工时</a-button>
            </div>
            <div v-if="(task.worklogs || []).length" class="wl-list">
              <div v-for="w in task.worklogs" :key="w.id" class="sub-line">
                <a-tag color="cyan" style="margin: 0">{{ w.work_date }}</a-tag>
                <strong style="color: #34d399; min-width: 42px">{{ w.hours }}h</strong>
                <span class="sub-meta">{{ w.user?.full_name || w.user?.username }}</span>
                <span class="sub-title">{{ w.note || '常规推进' }}</span>
                <a-button v-if="!isReadonly" type="text" size="small" danger @click="removeWorklog(w.id)">×</a-button>
              </div>
            </div>
            <div v-else class="empty-hint">暂无每日工时填报记录（首次登记明细时若已有手填实际工时，将自动结转保留）</div>
          </section>

          <!-- 代码交付区（Git 分支 / PR / Commit） -->
          <section class="card-block">
            <div class="block-head">
              <span class="block-title">代码与交付留痕（Git）</span>
            </div>
            <div class="git-grid">
              <div class="prop-item">
                <label>开发分支</label>
                <div style="display: flex; gap: 4px">
                  <a-input v-model:value="gitDraft.branch_name" size="small" :disabled="isReadonly" placeholder="如 feat/req-001-pay" @blur="saveGitFields" />
                  <a-tooltip v-if="gitDraft.branch_name" title="复制 git checkout 命令">
                    <a-button size="small" @click="copyBranch"><CopyOutlined /></a-button>
                  </a-tooltip>
                </div>
              </div>
              <div class="prop-item">
                <label>PR / MR 链接</label>
                <div style="display: flex; gap: 4px">
                  <a-input v-model:value="gitDraft.pr_url" size="small" :disabled="isReadonly" placeholder="https://github.com/.../pull/123" @blur="saveGitFields" />
                  <a-button v-if="gitDraft.pr_url" size="small" :href="gitDraft.pr_url" target="_blank"><LinkOutlined /></a-button>
                </div>
              </div>
            </div>
            <div class="prop-item">
              <label>Commit 提交记录</label>
              <a-input v-model:value="gitDraft.commit_records" size="small" :disabled="isReadonly" placeholder="关联 Commit SHA 或提交说明" @blur="saveGitFields" />
            </div>
          </section>

          <!-- 附件与通用关联 -->
          <section class="card-block" @dragover.prevent @drop.prevent="handleFileDrop">
            <div class="block-head">
              <span class="block-title">附件（{{ (task.attachments || []).length }}）与关联（{{ (task.links || []).length }}）</span>
              <label v-if="!isReadonly" class="upload-trigger">
                <PaperClipOutlined /> {{ uploadingAtt ? '上传中...' : '上传附件' }}
                <input type="file" multiple style="display: none" @change="handleFileInput" />
              </label>
            </div>
            <div v-if="(task.attachments || []).length" class="att-grid">
              <div v-for="(att, idx) in task.attachments" :key="att.url + idx" class="att-chip">
                <img v-if="isImageAtt(att)" :src="att.url" class="att-thumb" @click="openImagePreview(att.url)" />
                <div v-else class="att-icon" @click="openAttachment(att)">
                  <PlayCircleOutlined v-if="isVideoAtt(att)" />
                  <FileOutlined v-else />
                </div>
                <div class="att-info" @click="openAttachment(att)">
                  <div class="att-name" :title="att.filename">{{ att.filename }}</div>
                </div>
                <a-button v-if="!isReadonly" type="text" size="small" danger @click="removeAttachment(idx)">×</a-button>
              </div>
            </div>
            <div v-for="lk in task.links || []" :key="lk.id" class="sub-line">
              <a-tag style="margin: 0">{{ linkRelationLabel(lk.relation_type) }}</a-tag>
              <a-tag color="geekblue" style="margin: 0">{{ linkTypeLabel(lk.target_type) }}</a-tag>
              <a v-if="lk.target_meta?.url" :href="lk.target_meta.url" target="_blank" rel="noopener" class="sub-title">{{ lk.target_meta?.title || lk.target_id }}</a>
              <a v-else-if="['requirement', 'task', 'defect'].includes(lk.target_type)" class="sub-title" style="cursor: pointer; color: #60a5fa" @click="navigateLinkTarget(lk)">
                {{ lk.target_meta?.title || lk.target_id }}
              </a>
              <span v-else class="sub-title">{{ lk.target_meta?.title || lk.target_id }}</span>
              <a-button v-if="!isReadonly" type="text" size="small" danger @click="removeLink(lk.id)">×</a-button>
            </div>
            <div v-if="!isReadonly" class="inline-mini-add" style="flex-wrap: wrap">
              <a-select v-model:value="newLinkRelation" size="small" style="width: 108px" :options="LINK_RELATION_OPTIONS" />
              <a-select v-model:value="newLinkType" size="small" style="width: 102px" @change="onLinkTypeChange">
                <a-select-option value="defect">关联缺陷</a-select-option>
                <a-select-option value="task">关联任务</a-select-option>
                <a-select-option value="requirement">关联需求</a-select-option>
                <a-select-option value="document">文档/URL</a-select-option>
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
                <a-input v-model:value="newLinkTitle" size="small" placeholder="说明" style="width: 140px" />
                <a-input v-model:value="newLinkTarget" size="small" placeholder="URL / Commit SHA" style="flex: 1; min-width: 160px" @press-enter="addLink" />
              </template>
              <a-button size="small" type="primary" ghost @click="addLink">关联</a-button>
            </div>
          </section>

          <!-- 动态与 3 级评论 -->
          <WorkItemActivityStream
            entity-type="task"
            :entity-id="task.id"
            :comments="comments"
            :histories="task.histories || []"
            :users="users"
            :readonly="isReadonly"
            @refresh="reloadAll"
            @preview-image="openImagePreview"
          />
        </div>

        <!-- 右侧双 Tab 面板 -->
        <aside class="side-col">
          <div class="side-tabs">
            <button type="button" class="side-tab-btn" :class="{ active: rightTab === 'props' }" @click="rightTab = 'props'">属性与归属</button>
            <button v-if="aiEnabled" type="button" class="side-tab-btn" :class="{ active: rightTab === 'ai' }" @click="rightTab = 'ai'">
              <RobotOutlined /> AI 助手
            </button>
          </div>

          <div v-if="rightTab === 'props'" class="props-pane">
            <div class="prop-item">
              <label>归属项目（可选）</label>
              <a-select :value="task.project_id || undefined" size="small" allow-clear show-search option-filter-prop="label" placeholder="独立任务（无归属项目）" :disabled="isReadonly" @change="(v: any) => onProjectChange(v || null)">
                <a-select-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
              </a-select>
            </div>
            <div class="prop-item">
              <label>关联需求（支持项目内需求与未立项公共池需求）</label>
              <a-select :value="task.requirement_id || undefined" size="small" allow-clear show-search option-filter-prop="label" placeholder="独立任务（不挂需求）" :disabled="isReadonly" @change="(v: any) => patchField({ requirement_id: v || null })">
                <a-select-option v-for="r in projReqs" :key="r.id" :value="r.id" :label="`${r.req_code} ${r.title}`">{{ r.req_code }} · {{ r.title }}</a-select-option>
              </a-select>
            </div>
            <div class="prop-item">
              <label>上级父任务（最多 3 级，清空可升为 L1 顶级任务）</label>
              <a-select
                :value="task.parent_id || undefined"
                size="small"
                allow-clear
                show-search
                option-filter-prop="label"
                placeholder="无（当前为 L1 顶级任务）"
                :disabled="isReadonly"
                @change="(v: any) => patchField({ parent_id: v || null })"
              >
                <a-select-option v-for="pt in parentTaskCandidates" :key="pt.id" :value="pt.id" :label="`${pt.task_code} ${pt.title}`">
                  [L{{ pt.depth || 1 }}] {{ pt.task_code }} · {{ pt.title }}
                </a-select-option>
              </a-select>
            </div>
            <div v-if="task.project_id" class="prop-grid-2">
              <div class="prop-item">
                <label>关联版本</label>
                <a-select :value="task.version_id || undefined" size="small" allow-clear placeholder="不关联" :disabled="isReadonly" @change="(v: any) => patchField({ version_id: v || null })">
                  <a-select-option v-for="v in projVersions" :key="v.id" :value="v.id">{{ v.version_number }}</a-select-option>
                </a-select>
              </div>
              <div class="prop-item">
                <label>所属迭代</label>
                <a-select :value="task.sprint_id || undefined" size="small" allow-clear placeholder="未排期" :disabled="isReadonly" @change="(v: any) => patchField({ sprint_id: v || null })">
                  <a-select-option v-for="sp in projSprints" :key="sp.id" :value="sp.id">{{ sp.name }}</a-select-option>
                </a-select>
              </div>
            </div>
            <div v-if="task.project_id" class="prop-item">
              <label>关联里程碑</label>
              <a-select :value="task.milestone_id || undefined" size="small" allow-clear placeholder="不挂节点" :disabled="isReadonly" @change="(v: any) => patchField({ milestone_id: v || null })">
                <a-select-option v-for="ms in projMilestones" :key="ms.id" :value="ms.id">{{ ms.name }}</a-select-option>
              </a-select>
            </div>

            <div class="prop-grid-2">
              <div class="prop-item">
                <label>任务类型</label>
                <a-select :value="task.task_type" size="small" :options="TASK_TYPE_OPTIONS" :disabled="isReadonly" @change="(v: any) => patchField({ task_type: String(v) })" />
              </div>
              <div class="prop-item">
                <label>端侧</label>
                <a-select :value="task.platform_tag || undefined" size="small" allow-clear :options="PLATFORM_TAG_OPTIONS" :disabled="isReadonly" @change="(v: any) => patchField({ platform_tag: v || null })" />
              </div>
              <div class="prop-item">
                <label>优先级</label>
                <a-select :value="task.priority" size="small" :disabled="isReadonly" @change="(v: any) => patchField({ priority: String(v) })">
                  <a-select-option value="P0">P0</a-select-option>
                  <a-select-option value="P1">P1</a-select-option>
                  <a-select-option value="P2">P2</a-select-option>
                  <a-select-option value="P3">P3</a-select-option>
                </a-select>
              </div>
              <div class="prop-item">
                <label>责任人</label>
                <a-select :value="task.assignee_id || undefined" size="small" allow-clear show-search option-filter-prop="label" :disabled="isReadonly" @change="(v: any) => patchField({ assignee_id: v || null })">
                  <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
                </a-select>
              </div>
            </div>

            <a-divider style="margin: 8px 0; border-color: #2b2b2b" />

            <div class="prop-grid-2">
              <div class="prop-item">
                <label>预估工时 (h)</label>
                <a-input-number
                  v-model:value="estHoursDraft"
                  size="small"
                  :min="0"
                  :step="2"
                  :disabled="isReadonly"
                  style="width: 100%"
                  @blur="commitEstHours"
                  @press-enter="commitEstHours"
                />
              </div>
              <div class="prop-item">
                <label>实际耗时 (h)</label>
                <a-tooltip v-if="hasWorklogs" title="当前任务已登记工时明细，实际耗时由明细自动汇总，点击前往明细区增删">
                  <div class="static-val" style="cursor: pointer; color: #34d399" @click="scrollToWorklogs">
                    {{ task.actual_hours ?? 0 }}h（明细汇总）
                  </div>
                </a-tooltip>
                <a-input-number
                  v-else
                  v-model:value="actualHoursDraft"
                  size="small"
                  :min="0"
                  :step="0.5"
                  :disabled="isReadonly"
                  style="width: 100%"
                  @blur="commitActualHours"
                  @press-enter="commitActualHours"
                />
              </div>
              <div class="prop-item">
                <label>计划开始</label>
                <a-input :value="task.planned_start || ''" type="date" size="small" :disabled="isReadonly" @change="(e: any) => patchField({ planned_start: e.target.value || null })" />
              </div>
              <div class="prop-item">
                <label>计划截止</label>
                <a-input :value="task.planned_end || ''" type="date" size="small" :disabled="isReadonly" @change="(e: any) => patchField({ planned_end: e.target.value || null })" />
              </div>
            </div>

            <div class="prop-item">
              <label>自定义标签</label>
              <a-select
                v-model:value="tagsDraft"
                mode="tags"
                size="small"
                placeholder="输入标签按回车"
                :disabled="isReadonly"
                @dropdown-visible-change="(open: boolean) => { tagsOpen = open; if (!open) commitTags() }"
                @change="() => { if (!tagsOpen) commitTags() }"
              />
            </div>
            <div class="prop-item">
              <label>报告人 / 创建时间</label>
              <div class="static-val">
                {{ task.reporter?.full_name || task.reporter?.username || '-' }} · {{ task.created_at ? dayjs(task.created_at).format('YYYY-MM-DD HH:mm') : '' }}
              </div>
            </div>
          </div>

          <div v-else-if="aiEnabled && rightTab === 'ai'" class="ai-pane">
            <EntityAiPanel
              entity-type="wi_task"
              :entity-id="task.id"
              :entity-title="`${task.task_code} ${task.title}`"
              :project-id="task.project_id || undefined"
              @draft-executed="reloadAll"
              @close-requested="rightTab = 'props'"
            />
          </div>
        </aside>
      </div>
    </template>

    <!-- 兜底态 -->
    <div v-else class="fallback-state">
      <a-spin v-if="loading" tip="加载任务详情中..." />
      <template v-else>
        <a-empty description="任务不存在或无访问权限" />
        <a-button style="margin-top: 12px" @click="mode === 'drawer' ? emit('close') : emit('back')">
          {{ mode === 'drawer' ? '关闭抽屉' : '返回任务中心' }}
        </a-button>
      </template>
    </div>

    <WorkItemMediaPreview ref="mediaPreviewRef" />

    <!-- 阻塞弹窗 -->
    <a-modal v-model:open="blockModalOpen" title="任务阻塞上报" @ok="submitBlock">
      <a-form layout="vertical" size="small">
        <a-form-item label="阻塞原因（提交后自动推送预警给报告人与需求负责人）" required>
          <a-textarea v-model:value="blockReasonDraft" :rows="3" placeholder="说明卡在哪个接口、环境、权限或上游依赖..." />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  ArrowLeftOutlined,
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
  StopOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { isModuleEnabled } from '@/core/moduleRegistry'
import { useProjectStore } from '@/stores/project'
import { projectWorkspaceApi } from '@/modules/projects/api/projectApi'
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
  TASK_STATUS_OPTIONS,
  TASK_TYPE_OPTIONS,
  requirementApi,
  taskApi,
  workItemAttachmentApi,
  type WIAttachmentItem,
  type WICommentItem,
  type WILinkItem,
  type WITaskItem,
} from '@/modules/work-items/api/reqTaskApi'

const props = withDefaults(
  defineProps<{
    taskId: string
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
  updated: [item: WITaskItem]
  deleted: [id: string]
  'open-fullscreen': [id: string]
  'open-task': [taskId: string]
  'open-requirement': [reqId: string]
}>()

const router = useRouter()
const projectStore = useProjectStore()
const aiEnabled = computed(() => isModuleEnabled('ai_platform'))

const loading = ref(false)
const task = ref<WITaskItem | null>(null)
const comments = ref<WICommentItem[]>([])
const rightTab = ref<'props' | 'ai'>('props')
const mediaPreviewRef = ref<InstanceType<typeof WorkItemMediaPreview> | null>(null)
let loadSeq = 0

const projVersions = ref<any[]>([])
const projSprints = ref<any[]>([])
const projMilestones = ref<any[]>([])
const projReqs = ref<any[]>([])
const siblingTasks = ref<WITaskItem[]>([])
const worklogSectionRef = ref<HTMLElement | null>(null)

const isReadonly = computed(() => Boolean(props.readonly || task.value?.can_edit === false))
const hasWorklogs = computed(() => Boolean((task.value?.worklog_count || 0) > 0 || (task.value?.worklogs || []).length > 0))

// 右侧防风暴草稿状态
const estHoursDraft = ref<number | undefined>(undefined)
const actualHoursDraft = ref<number | undefined>(undefined)
const tagsDraft = ref<string[]>([])
const tagsOpen = ref(false)

const editingTitle = ref(false)
const titleDraft = ref('')
const editingDesc = ref(false)
const descDraft = ref('')
const savingDesc = ref(false)
const uploadingAtt = ref(false)

// 3 级子任务行内快建
const newSubTitle = ref('')
const newSubHours = ref<number>(4)
const creatingSub = ref(false)
const addingL3ParentId = ref<string | null>(null)
const l3Title = ref('')
const l3Hours = ref<number>(2)

// Checklist
const newCheckTitle = ref('')

// Worklogs
const wlDate = ref(dayjs().format('YYYY-MM-DD'))
const wlHours = ref<number>(2)
const wlNote = ref('')
const savingWl = ref(false)

// Git
const gitDraft = ref({ branch_name: '', pr_url: '', commit_records: '' })

// 阻塞弹窗
const blockModalOpen = ref(false)
const blockReasonDraft = ref('')

// Links
const newLinkRelation = ref('relates_to')
const newLinkType = ref('defect')
const newLinkTitle = ref('')
const newLinkTarget = ref('')
const selectedLinkEntityId = ref<string | undefined>(undefined)
const linkEntityOptions = ref<Array<{ value: string; label: string; title: string; code: string }>>([])

const parentTaskCandidates = computed(() => {
  if (!task.value) return []
  const selfId = task.value.id
  const descIds = new Set<string>()
  let subtreeHeight = 0
  for (const sub of task.value.subtasks || []) {
    descIds.add(sub.id)
    subtreeHeight = Math.max(subtreeHeight, 1)
    for (const g of sub.children || []) {
      descIds.add(g.id)
      subtreeHeight = Math.max(subtreeHeight, 2)
    }
  }
  const maxAllowedParentDepth = 3 - 1 - subtreeHeight
  if (maxAllowedParentDepth < 1) return []
  return siblingTasks.value.filter(
    (cand) => cand.id !== selfId && !descIds.has(cand.id) && (cand.depth || 1) <= maxAllowedParentDepth
  )
})

const projects = computed(() => projectStore.projects)
const users = computed(() => projectStore.users)
const mentionUsers = computed<MentionUser[]>(() =>
  users.value.map((u) => ({ id: u.id, value: u.full_name || u.username, username: u.username }))
)
const checklist = computed(() => task.value?.checklist_json || [])
const safeDescHtml = computed(() => sanitizeHtml(task.value?.description || '', { highlightMentions: true }))
const taskTypeLabel = computed(() => TASK_TYPE_OPTIONS.find((o) => o.value === task.value?.task_type)?.label || '研发任务')

const hoursPercent = computed(() => {
  const est = Number(task.value?.estimate_hours || 0)
  const act = Number(task.value?.actual_hours || 0)
  if (!est) return act > 0 ? 100 : 0
  return Math.round((act / est) * 100)
})

const NEXT_MAP: Record<string, { value: string; label: string }> = {
  todo: { value: 'in_progress', label: '开始处理' },
  in_progress: { value: 'in_review', label: '提交评审/联调' },
  in_review: { value: 'done', label: '标为已完成' },
}
const nextStatusAction = computed(() => (task.value ? NEXT_MAP[task.value.status] || null : null))

function syncDraftsFromTask(d: WITaskItem) {
  estHoursDraft.value = d.estimate_hours ?? undefined
  actualHoursDraft.value = d.actual_hours ?? undefined
  tagsDraft.value = [...(d.tags || [])]
}

async function loadProjectLookups(pid?: string | null) {
  if (!pid) {
    projVersions.value = []
    projSprints.value = []
    projMilestones.value = []
    const [poolReqs, freeTasks] = await Promise.all([
      requirementApi.list({ unassigned_project: true, include_tasks: false, limit: 150 }).catch(() => ({ items: [] })),
      taskApi.list({ unassigned_project: true, limit: 150 }).catch(() => ({ items: [] })),
    ])
    projReqs.value = poolReqs.items || []
    siblingTasks.value = freeTasks.items || []
    return
  }
  const [vRes, sRes, mRes, rRes, poolRes, tRes] = await Promise.all([
    projectWorkspaceApi.listVersions(pid).catch(() => []),
    projectWorkspaceApi.listSprints(pid).catch(() => ({ items: [] })),
    projectWorkspaceApi.listMilestones(pid).catch(() => []),
    requirementApi.list({ project_id: pid, include_tasks: false, limit: 150 }).catch(() => ({ items: [] })),
    requirementApi.list({ unassigned_project: true, include_tasks: false, limit: 80 }).catch(() => ({ items: [] })),
    taskApi.list({ project_id: pid, limit: 200 }).catch(() => ({ items: [] })),
  ])
  projVersions.value = (vRes as any)?.items || (Array.isArray(vRes) ? vRes : [])
  projSprints.value = (sRes as any)?.items || []
  projMilestones.value = Array.isArray(mRes) ? mRes : (mRes as any)?.items || []
  const mergedReqs = [...(rRes.items || [])]
  const existIds = new Set(mergedReqs.map((r) => r.id))
  for (const pr of poolRes.items || []) {
    if (!existIds.has(pr.id)) mergedReqs.push(pr)
  }
  projReqs.value = mergedReqs
  siblingTasks.value = tRes.items || []
}

async function reloadAll() {
  if (!props.taskId) return
  const seq = ++loadSeq
  loading.value = true
  try {
    if (!projectStore.projects.length) await projectStore.fetchProjects().catch(() => {})
    if (!projectStore.users.length) await projectStore.fetchUsers().catch(() => {})
    const [detail, cmList] = await Promise.all([
      taskApi.get(props.taskId),
      taskApi.listComments(props.taskId).catch(() => []),
    ])
    if (seq !== loadSeq) return
    task.value = detail
    comments.value = cmList
    syncDraftsFromTask(detail)
    gitDraft.value = {
      branch_name: detail.branch_name || '',
      pr_url: detail.pr_url || '',
      commit_records: detail.commit_records || '',
    }
    await loadProjectLookups(detail.project_id)
  } catch (e: any) {
    if (seq !== loadSeq) return
    task.value = null
    message.error(e?.response?.data?.detail || '加载任务详情失败')
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

watch(
  () => props.taskId,
  () => {
    editingTitle.value = false
    editingDesc.value = false
    addingL3ParentId.value = null
    selectedLinkEntityId.value = undefined
    linkEntityOptions.value = []
    reloadAll()
  },
  { immediate: true }
)

async function patchField(patch: Record<string, any>) {
  if (!task.value || isReadonly.value) return
  try {
    const res = await taskApi.update(task.value.id, patch)
    if (res.all_dev_tasks_done) {
      message.success('所属需求下全部研发子任务已完成，可点击顶部「前往需求发起提测」！')
    }
    await reloadAll()
    if (task.value) emit('updated', task.value)
  } catch (e: any) {
    if (task.value) syncDraftsFromTask(task.value)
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
  if (!task.value || isReadonly.value) return
  const cur = task.value.estimate_hours ?? null
  const nxt = estHoursDraft.value ?? null
  if (nxt === cur) return
  await patchField({ estimate_hours: nxt })
}

async function commitActualHours() {
  if (!task.value || isReadonly.value || hasWorklogs.value) return
  const cur = task.value.actual_hours ?? null
  const nxt = actualHoursDraft.value ?? null
  if (nxt === cur) return
  await patchField({ actual_hours: nxt })
}

async function commitTags() {
  if (!task.value || isReadonly.value) return
  if (sameStringSet(tagsDraft.value || [], task.value.tags || [])) return
  await patchField({ tags: [...(tagsDraft.value || [])] })
}

function scrollToWorklogs() {
  nextTick(() => worklogSectionRef.value?.scrollIntoView({ behavior: 'smooth', block: 'center' }))
}

async function onProjectChange(pid: string | null) {
  await patchField({ project_id: pid, requirement_id: null, version_id: null, sprint_id: null, milestone_id: null })
}

function startEditTitle() {
  if (!task.value) return
  titleDraft.value = task.value.title
  editingTitle.value = true
}
async function saveTitle() {
  editingTitle.value = false
  const t = titleDraft.value.trim()
  if (!t || !task.value || t === task.value.title) return
  await patchField({ title: t })
}

function startEditDesc() {
  if (!task.value) return
  descDraft.value = task.value.description || ''
  editingDesc.value = true
}
async function saveDesc() {
  if (!task.value) return
  savingDesc.value = true
  try {
    await patchField({ description: descDraft.value })
    editingDesc.value = false
  } finally {
    savingDesc.value = false
  }
}

// 3 级子任务创建与操作
function openInlineL3(parentSubId: string) {
  addingL3ParentId.value = parentSubId
  l3Title.value = ''
  l3Hours.value = 2
}
async function createSubTask(parentId: string, rawTitle: string, estH: number) {
  const t = (rawTitle || '').trim()
  if (!t || !task.value) return
  creatingSub.value = true
  try {
    await taskApi.create({
      parent_id: parentId,
      title: t,
      estimate_hours: estH || 4,
      assignee_id: task.value.assignee_id || null,
    })
    newSubTitle.value = ''
    l3Title.value = ''
    addingL3ParentId.value = null
    message.success('已创建子任务')
    await reloadAll()
    if (task.value) emit('updated', task.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建子任务失败')
  } finally {
    creatingSub.value = false
  }
}
async function quickUpdateChildStatus(sub: WITaskItem, status: string) {
  try {
    await taskApi.update(sub.id, { status })
    await reloadAll()
    if (task.value) emit('updated', task.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新失败')
  }
}
function openSubTask(id: string) {
  if (props.mode === 'page') router.push(`/tasks/${id}`)
  else emit('open-task', id)
}
function openParentReq(id: string) {
  if (props.mode === 'page') router.push(`/requirements/${id}`)
  else emit('open-requirement', id)
}

// Checklist
async function addCheck() {
  const t = newCheckTitle.value.trim()
  if (!t || !task.value) return
  const next = [...checklist.value, { id: `ck_${Date.now()}`, title: t, done: false }]
  newCheckTitle.value = ''
  await patchField({ checklist_json: next })
}
async function toggleCheck(idx: number) {
  if (!task.value) return
  const next = checklist.value.map((x, i) => (i === idx ? { ...x, done: !x.done } : x))
  await patchField({ checklist_json: next })
}
async function removeCheck(idx: number) {
  if (!task.value) return
  const next = checklist.value.filter((_, i) => i !== idx)
  await patchField({ checklist_json: next })
}

// Worklog
async function submitWorklog() {
  if (!task.value || !wlHours.value) return
  savingWl.value = true
  try {
    await taskApi.createWorklog(task.value.id, {
      work_date: wlDate.value || undefined,
      hours: Number(wlHours.value),
      note: wlNote.value.trim() || undefined,
    })
    wlNote.value = ''
    message.success('工时已登记并同步累计实际耗时')
    await reloadAll()
    if (task.value) emit('updated', task.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '登记工时失败')
  } finally {
    savingWl.value = false
  }
}
async function removeWorklog(logId: string) {
  if (!task.value) return
  await taskApi.deleteWorklog(task.value.id, logId)
  message.success('工时记录已删除')
  await reloadAll()
  if (task.value) emit('updated', task.value)
}

// Git
async function saveGitFields() {
  if (!task.value || isReadonly.value) return
  if (
    gitDraft.value.branch_name === (task.value.branch_name || '') &&
    gitDraft.value.pr_url === (task.value.pr_url || '') &&
    gitDraft.value.commit_records === (task.value.commit_records || '')
  ) {
    return
  }
  await patchField({
    branch_name: gitDraft.value.branch_name.trim() || null,
    pr_url: gitDraft.value.pr_url.trim() || null,
    commit_records: gitDraft.value.commit_records.trim() || null,
  })
}
function copyBranch() {
  if (!gitDraft.value.branch_name) return
  navigator.clipboard?.writeText(`git checkout -b ${gitDraft.value.branch_name}`)
  message.success('已复制切换分支命令')
}

// 阻塞
function openBlockModal() {
  blockReasonDraft.value = task.value?.blocked_reason || ''
  blockModalOpen.value = true
}
async function submitBlock() {
  if (!blockReasonDraft.value.trim()) {
    message.warning('请说明阻塞原因')
    return
  }
  blockModalOpen.value = false
  await patchField({ is_blocked: true, blocked_reason: blockReasonDraft.value.trim() })
  message.warning('已标记为阻塞并通知相关负责人')
}
async function clearBlocker() {
  await patchField({ is_blocked: false, blocked_reason: null })
  message.success('阻塞已解除')
}

// 附件与预览
function isImageAtt(a: WIAttachmentItem) {
  return (a.content_type || '').startsWith('image/') || /\.(png|jpe?g|gif|webp|bmp|svg)$/i.test(a.filename || a.url)
}
function isVideoAtt(a: WIAttachmentItem) {
  return (a.content_type || '').startsWith('video/') || /\.(mp4|webm|mov|ogg)$/i.test(a.filename || a.url)
}
function openImagePreview(url: string) {
  const imgs = (task.value?.attachments || []).filter(isImageAtt).map((a) => a.url)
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
  if (!task.value || !files.length || isReadonly.value) return
  uploadingAtt.value = true
  try {
    const uploaded: WIAttachmentItem[] = []
    for (const f of files) uploaded.push(await workItemAttachmentApi.upload(f))
    await patchField({ attachments: [...(task.value.attachments || []), ...uploaded] })
    message.success(`已上传 ${uploaded.length} 个附件`)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '上传失败')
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
  if (!task.value) return
  const next = [...(task.value.attachments || [])]
  next.splice(idx, 1)
  await patchField({ attachments: next })
}

// Links（支持关系语义 + 搜索选择工作项 + 点击直跳）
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
  const pid = task.value?.project_id || undefined
  if (newLinkType.value === 'requirement') {
    const res = await requirementApi.list({ keyword: kw || undefined, include_tasks: false, limit: 30 }).catch(() => ({ items: [] }))
    linkEntityOptions.value = (res.items || []).map((r) => ({
      value: r.id,
      label: `${r.req_code} · ${r.title}`,
      title: `${r.req_code} ${r.title}`,
      code: r.req_code,
    }))
  } else if (newLinkType.value === 'task') {
    const res = await taskApi.list({ project_id: pid, keyword: kw || undefined, limit: 30 }).catch(() => ({ items: [] }))
    linkEntityOptions.value = (res.items || [])
      .filter((t) => t.id !== task.value?.id)
      .map((t) => ({ value: t.id, label: `${t.task_code} · ${t.title}`, title: `${t.task_code} ${t.title}`, code: t.task_code }))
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
  if (lk.target_type === 'requirement') openParentReq(lk.target_id)
  else if (lk.target_type === 'task') openSubTask(lk.target_id)
  else if (lk.target_type === 'defect') router.push(`/defects/${lk.target_id}`)
}
async function addLink() {
  if (!task.value || isReadonly.value) return
  if (['requirement', 'task', 'defect'].includes(newLinkType.value)) {
    if (!selectedLinkEntityId.value) {
      message.warning('请搜索并选择要关联的工作项')
      return
    }
    const picked = linkEntityOptions.value.find((o) => o.value === selectedLinkEntityId.value)
    try {
      await taskApi.createLink(task.value.id, {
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
  await taskApi.createLink(task.value.id, {
    target_type: newLinkType.value,
    target_id: tgt.slice(0, 120),
    relation_type: newLinkRelation.value,
    target_meta: { title: newLinkTitle.value.trim() || tgt, url: isUrl ? tgt : undefined },
  })
  newLinkTitle.value = ''
  newLinkTarget.value = ''
  await reloadAll()
}
async function removeLink(linkId: string) {
  if (!task.value) return
  await taskApi.deleteLink(task.value.id, linkId)
  await reloadAll()
}

function copyCode() {
  if (!task.value) return
  navigator.clipboard?.writeText(task.value.task_code)
  message.success(`已复制 ${task.value.task_code}`)
}
function copySummary() {
  if (!task.value) return
  const url = `${window.location.origin}/tasks/${task.value.id}`
  navigator.clipboard?.writeText(`[${task.value.task_code}] ${task.value.title} ${url}`)
  message.success('已复制任务摘要与直达链接')
}
function confirmDelete() {
  if (!task.value) return
  Modal.confirm({
    title: `删除任务 ${task.value.task_code}？`,
    content: task.value.title,
    okType: 'danger',
    onOk: async () => {
      const id = task.value!.id
      await taskApi.delete(id)
      message.success('任务已删除')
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
.pager-idx { font-size: 12px; color: rgba(255, 255, 255, 0.55); min-width: 34px; text-align: center; }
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
.ai-nav-btn:hover { background: rgba(6, 182, 212, 0.28); color: #cffafe; }
.split-body { flex: 1; min-height: 0; display: flex; overflow: hidden; }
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
.side-tabs { display: flex; border-bottom: 1px solid #2b2b2f; padding: 0 10px; gap: 6px; flex-shrink: 0; }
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
.side-tab-btn.active { color: #60a5fa; border-bottom-color: #3b82f6; }
.props-pane { flex: 1; overflow-y: auto; padding: 12px 14px 24px; display: flex; flex-direction: column; gap: 10px; }
.ai-pane { flex: 1; min-height: 0; display: flex; flex-direction: column; overflow: hidden; }
.crumb-row { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; font-size: 12px; }
.crumb-pill {
  padding: 3px 9px;
  border-radius: 6px;
  background: rgba(6, 182, 212, 0.14);
  border: 1px solid rgba(6, 182, 212, 0.35);
  color: #67e8f9;
  cursor: pointer;
}
.crumb-sep { color: rgba(255, 255, 255, 0.3); }
.crumb-link { color: #a78bfa; }
.blocker-banner {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  border-radius: 8px;
  background: rgba(239, 68, 68, 0.14);
  border: 1px solid rgba(239, 68, 68, 0.45);
  color: #fca5a5;
}
.bb-reason { font-size: 12px; color: rgba(255, 255, 255, 0.85); margin-top: 2px; }
.title-display { font-size: 19px; font-weight: 700; line-height: 1.4; cursor: pointer; display: flex; align-items: center; gap: 8px; }
.title-edit-ic { font-size: 14px; opacity: 0.4; }
.title-display:hover .title-edit-ic { opacity: 1; color: #60a5fa; }
.status-action-bar { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.card-block {
  background: #1c1c20;
  border: 1px solid #2c2c30;
  border-radius: 8px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.block-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.block-title { font-size: 13px; font-weight: 600; color: rgba(255, 255, 255, 0.88); }
.mini-stat { font-size: 11px; margin-left: 6px; color: #34d399; }
.rich-view { font-size: 13px; line-height: 1.65; color: rgba(255, 255, 255, 0.85); }
.rich-view :deep(img) { max-width: 320px; max-height: 220px; border-radius: 6px; cursor: zoom-in; border: 1px solid #303030; }
.empty-hint { font-size: 12px; color: rgba(255, 255, 255, 0.38); padding: 4px 0; }
.subtask-tree,
.dod-list,
.wl-list { display: flex; flex-direction: column; gap: 6px; }
.sub-line {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 8px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.03);
  font-size: 13px;
}
.l3-indent { margin-left: 22px; background: rgba(6, 182, 212, 0.04); }
.l3-branch { color: rgba(255, 255, 255, 0.35); }
.depth-tag { font-size: 10px; padding: 0 4px; border-radius: 3px; background: rgba(168, 85, 247, 0.2); color: #c084fc; }
.sub-title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: rgba(255, 255, 255, 0.88); }
.sub-meta { font-size: 11px; color: rgba(255, 255, 255, 0.48); white-space: nowrap; }
.dod-row { display: flex; justify-content: space-between; align-items: center; padding: 3px 6px; border-radius: 5px; background: rgba(255, 255, 255, 0.025); }
.line-done { text-decoration: line-through; color: rgba(255, 255, 255, 0.45); }
.inline-mini-add { display: flex; gap: 6px; margin-top: 4px; }
.git-grid,
.prop-grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.prop-item { display: flex; flex-direction: column; gap: 4px; }
.prop-item label { font-size: 11px; color: rgba(255, 255, 255, 0.5); }
.static-val { font-size: 12px; color: rgba(255, 255, 255, 0.78); padding: 4px 8px; background: rgba(255, 255, 255, 0.04); border-radius: 4px; }
.upload-trigger { font-size: 12px; color: #60a5fa; cursor: pointer; }
.att-grid { display: flex; flex-wrap: wrap; gap: 8px; }
.att-chip { display: flex; align-items: center; gap: 8px; padding: 6px 8px; background: #252529; border: 1px solid #323238; border-radius: 6px; max-width: 240px; }
.att-thumb { width: 38px; height: 38px; object-fit: cover; border-radius: 4px; cursor: zoom-in; }
.att-icon { width: 34px; height: 34px; display: flex; align-items: center; justify-content: center; background: rgba(59, 130, 246, 0.14); color: #60a5fa; border-radius: 4px; cursor: pointer; }
.att-info { min-width: 0; flex: 1; cursor: pointer; }
.att-name { font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.fallback-state { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; }
</style>
