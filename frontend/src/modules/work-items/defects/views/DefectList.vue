<template>
  <a-layout class="defect-layout">
    <!-- 左侧导航栏 -->
    <a-layout-sider 
      v-model:collapsed="sidebarCollapsed" 
      width="240" 
      class="defect-sider" 
      theme="dark"
      collapsible
      :trigger="null"
    >
      <div class="sider-header" :class="{ 'sider-header-collapsed': sidebarCollapsed }">
        <BugOutlined class="sider-icon" />
        <span class="sider-title" v-if="!sidebarCollapsed">缺陷视图</span>
      </div>
      <a-menu
        v-model:selectedKeys="sidebarSelectedKeys"
        mode="inline"
        theme="dark"
        @select="handleSidebarClick"
        class="defect-menu"
      >
        <a-menu-item key="all">
          <template #icon><UnorderedListOutlined /></template>
          所有缺陷
        </a-menu-item>
        <a-menu-item key="todo" class="todo-menu-item">
          <template #icon>
            <span class="todo-icon-wrapper">
              <CarryOutOutlined />
              <div v-if="todoCount > 0" class="todo-collapsed-badge">
                {{ todoCount > 99 ? '99+' : todoCount }}
              </div>
            </span>
          </template>
          <span style="display: inline-flex; align-items: center; justify-content: space-between; width: calc(100% - 24px);">
            <span>我的待办</span>
            <a-badge 
              v-if="!sidebarCollapsed && todoCount > 0" 
              :count="todoCount" 
              :overflow-count="99"
              :number-style="{ 
                backgroundColor: '#1890ff', 
                boxShadow: 'none', 
                color: '#fff',
                fontSize: '11px',
                height: '18px',
                lineHeight: '18px',
                minWidth: '18px',
                borderRadius: '9px',
                padding: '0 5px',
                marginLeft: '8px'
              }" 
            />
          </span>
        </a-menu-item>
        <a-menu-item key="created">
          <template #icon><UserOutlined /></template>
          我创建的
        </a-menu-item>
        <a-menu-item key="processed">
          <template #icon><CheckCircleOutlined /></template>
          处理过的
        </a-menu-item>

        <!-- 自定义视图 -->
        <a-menu-divider v-if="customViews.length > 0 || folders.length > 0" />
        <div class="custom-views-group-title" v-if="(customViews.length > 0 || folders.length > 0) && !sidebarCollapsed">
          <span>自定义视图</span>
          <a-tooltip title="新建文件夹">
            <FolderAddOutlined class="folder-add-btn" @click.stop="openCreateFolderModal" />
          </a-tooltip>
        </div>

        <!-- 折叠时：用普通 menu-item 展示自定义视图图标 -->
        <template v-if="sidebarCollapsed">
          <a-menu-item
            v-for="view in customViews"
            :key="'custom_' + view.id"
          >
            <template #icon>
              <GlobalOutlined v-if="view.is_public" style="color: #52c41a;" />
              <EyeOutlined v-else style="color: #40a9ff;" />
            </template>
            {{ view.name }}
          </a-menu-item>
        </template>

        <!-- 文件夹列表和顶层视图（展开时才显示，折叠时由上方 template 处理） -->
        <template v-if="!sidebarCollapsed">
        <draggable
          v-model="folders"
          item-key="id"
          @end="saveViewsOrder"
          @change="saveViewsOrder"
          :disabled="sidebarCollapsed"
          ghost-class="drag-ghost"
          chosen-class="drag-chosen"
          animation="300"
        >
          <template #item="{ element: folder }">
            <div class="draggable-folder-wrapper">
              <a-sub-menu class="folder-submenu">
                <template #title>
                  <div class="folder-title-wrapper">
                    <span>
                      <FolderOutlined style="margin-right: 8px; color: #ffb12c;" />
                      <span style="font-weight: 500; color: rgba(255, 255, 255, 0.85);">{{ folder.name }}</span>
                    </span>
                    <span class="folder-actions" @click.stop v-if="!sidebarCollapsed">
                      <a-dropdown :trigger="['click']">
                        <MoreOutlined class="folder-more-btn" />
                        <template #overlay>
                          <a-menu>
                            <a-menu-item key="rename-folder" @click="openRenameFolderModal(folder)">重命名文件夹</a-menu-item>
                            <a-menu-item key="delete-folder" @click="handleDeleteFolder(folder)" style="color: #ff4d4f">删除文件夹</a-menu-item>
                          </a-menu>
                        </template>
                      </a-dropdown>
                    </span>
                  </div>
                </template>
                
                <!-- 文件夹内的拖拽容器 -->
                <draggable
                  v-model="folder.views"
                  group="views"
                  item-key="id"
                  @end="saveViewsOrder"
                  @change="saveViewsOrder"
                  ghost-class="drag-ghost"
                  chosen-class="drag-chosen"
                  animation="300"
                  style="min-height: 30px; padding: 4px 0 4px 12px;"
                >
                  <template #item="{ element: view }">
                    <div class="draggable-menu-item-wrapper">
                      <a-menu-item :key="'custom_' + view.id" class="folder-view-menu-item">
                        <template #icon>
                          <GlobalOutlined v-if="view.is_public" style="color: #52c41a;" />
                          <EyeOutlined v-else style="color: #40a9ff;" />
                        </template>
                        <div class="custom-view-menu-item">
                          <div class="custom-view-name-wrap">
                            <a-tooltip :title="view.name" placement="right" :mouseEnterDelay="0.15">
                              <span class="custom-view-name">{{ view.name }}</span>
                            </a-tooltip>
                          </div>
                          <a-tooltip v-if="view.is_public" :title="userStore.userInfo?.is_superuser ? `创建者: ${view.creator_name || '未知'}` : '公共视图'">
                            <a-tag color="success" style="margin-left: 4px; padding: 0 4px; font-size: 10px; line-height: 14px; height: 16px; flex-shrink: 0; cursor: help;">公共</a-tag>
                          </a-tooltip>
                          <span class="view-actions" @click.stop v-if="!sidebarCollapsed">
                            <a-dropdown :trigger="['click']">
                              <MoreOutlined class="action-more-btn" />
                              <template #overlay>
                                <a-menu>
                                  <template v-if="view.is_public && userStore.userInfo?.is_superuser">
                                    <a-menu-item key="creator-info" disabled style="color: rgba(255,255,255,0.45); cursor: default;">
                                      创建者: {{ view.creator_name || '未知' }}
                                    </a-menu-item>
                                    <a-menu-divider />
                                  </template>
                                  <template v-if="view.user_id === userStore.userInfo?.id || userStore.userInfo?.is_superuser">
                                    <a-menu-item key="rename" @click="openRenameViewModal(view)">重命名</a-menu-item>
                                    <a-menu-item key="toggle-public" @click="handleTogglePublic(view)">
                                      {{ view.is_public ? '设为私有' : '标记为公共' }}
                                    </a-menu-item>
                                    <a-menu-item key="delete" @click="handleDeleteView(view)" style="color: #ff4d4f">删除</a-menu-item>
                                    <a-menu-item v-if="view.user_id !== userStore.userInfo?.id" key="save-copy" @click="handleSaveViewCopy(view)">保存为我的视图</a-menu-item>
                                  </template>
                                  <template v-else>
                                    <a-menu-item key="save-copy" @click="handleSaveViewCopy(view)">保存为我的视图</a-menu-item>
                                  </template>
                                </a-menu>
                              </template>
                            </a-dropdown>
                          </span>
                        </div>
                      </a-menu-item>
                    </div>
                  </template>
                </draggable>
              </a-sub-menu>
            </div>
          </template>
        </draggable>

        <!-- 顶层视图列表（不在任何文件夹中的视图） -->
        <draggable
          v-model="topLevelViews"
          group="views"
          item-key="id"
          @end="saveViewsOrder"
          @change="saveViewsOrder"
          :disabled="sidebarCollapsed"
          ghost-class="drag-ghost"
          chosen-class="drag-chosen"
          animation="300"
          style="min-height: 20px;"
        >
          <template #item="{ element: view }">
            <div class="draggable-menu-item-wrapper">
              <a-menu-item :key="'custom_' + view.id">
                <template #icon>
                  <GlobalOutlined v-if="view.is_public" style="color: #52c41a;" />
                  <EyeOutlined v-else style="color: #40a9ff;" />
                </template>
                <div class="custom-view-menu-item">
                  <div class="custom-view-name-wrap">
                    <a-tooltip :title="view.name" placement="right" :mouseEnterDelay="0.15">
                      <span class="custom-view-name">{{ view.name }}</span>
                    </a-tooltip>
                  </div>
                  <a-tooltip v-if="view.is_public" :title="userStore.userInfo?.is_superuser ? `创建者: ${view.creator_name || '未知'}` : '公共视图'">
                    <a-tag color="success" style="margin-left: 4px; padding: 0 4px; font-size: 10px; line-height: 14px; height: 16px; flex-shrink: 0; cursor: help;">公共</a-tag>
                  </a-tooltip>
                  <span class="view-actions" @click.stop v-if="!sidebarCollapsed">
                    <a-dropdown :trigger="['click']">
                      <MoreOutlined class="action-more-btn" />
                      <template #overlay>
                        <a-menu>
                          <template v-if="view.is_public && userStore.userInfo?.is_superuser">
                            <a-menu-item key="creator-info" disabled style="color: rgba(255,255,255,0.45); cursor: default;">
                              创建者: {{ view.creator_name || '未知' }}
                            </a-menu-item>
                            <a-menu-divider />
                          </template>
                          <template v-if="view.user_id === userStore.userInfo?.id || userStore.userInfo?.is_superuser">
                            <a-menu-item key="rename" @click="openRenameViewModal(view)">重命名</a-menu-item>
                            <a-menu-item key="toggle-public" @click="handleTogglePublic(view)">
                              {{ view.is_public ? '设为私有' : '标记为公共' }}
                            </a-menu-item>
                            <a-menu-item key="delete" @click="handleDeleteView(view)" style="color: #ff4d4f">删除</a-menu-item>
                            <a-menu-item v-if="view.user_id !== userStore.userInfo?.id" key="save-copy" @click="handleSaveViewCopy(view)">保存为我的视图</a-menu-item>
                          </template>
                          <template v-else>
                            <a-menu-item key="save-copy" @click="handleSaveViewCopy(view)">保存为我的视图</a-menu-item>
                          </template>
                        </a-menu>
                      </template>
                    </a-dropdown>
                  </span>
                </div>
              </a-menu-item>
            </div>
          </template>
        </draggable>
        </template><!-- end v-if="!sidebarCollapsed" -->
      </a-menu>

      <!-- 收缩按钮 -->
      <div class="sider-footer" @click="sidebarCollapsed = !sidebarCollapsed">
        <MenuUnfoldOutlined v-if="sidebarCollapsed" />
        <MenuFoldOutlined v-else />
      </div>
    </a-layout-sider>

    <!-- 主内容区 -->
    <a-layout-content class="defect-content">
      <div class="defect-list-page">
        <!-- 页面头部 -->
        <div class="page-header">
          <div class="header-left">
            <h2 class="page-title">
              {{ 
                sidebarSelectedKeys[0] === 'all' ? '所有缺陷' : 
                sidebarSelectedKeys[0] === 'todo' ? '我的待办' : 
                sidebarSelectedKeys[0] === 'created' ? '我创建的' :
                sidebarSelectedKeys[0] === 'processed' ? '已处理缺陷' :
                currentCustomViewName
              }}
            </h2>
            <a-tag color="blue" v-if="total > 0">共 {{ total }} 条</a-tag>
            <!-- 待办汇总提醒说明（移至此处以释放表格高度，且采用 Tooltip 提示以防数据少展示一行） -->
            <a-tooltip 
              v-if="sidebarSelectedKeys[0] === 'todo'" 
              title="系统将在设定时间为您汇总推送未关闭的缺陷任务。"
              placement="right"
            >
              <InfoCircleOutlined style="color: rgba(255,255,255,0.45); margin-left: 8px; cursor: pointer; font-size: 14px; vertical-align: middle;" />
            </a-tooltip>
            <a-button 
              v-if="isSharedView" 
              type="primary" 
              size="small" 
              style="margin-left: 12px; display: inline-flex; align-items: center; gap: 4px;"
              @click="saveSharedViewAsOwn"
            >
              <SaveOutlined />
              保存为我的视图
            </a-button>
          </div>
          <a-space>
            <a-button @click="goToMetrics" v-if="userStore.hasPermission('defect:metrics:view')">
              <BarChartOutlined /> 度量报告
            </a-button>
            <a-button @click="goToConfig" v-if="userStore.hasPermission('defect:config:view')">
              <SettingOutlined /> 配置
            </a-button>

            <!-- 视图切换按钮 -->
            <a-radio-group v-model:value="viewMode" button-style="solid" size="small">
              <a-radio-button value="list">
                <UnorderedListOutlined /> 列表
              </a-radio-button>
              <a-radio-button value="kanban">
                <TableOutlined /> 看板
              </a-radio-button>
            </a-radio-group>

            <a-popover title="自定义显示列" trigger="click" placement="bottomRight" overlayClassName="column-config-popover">
              <template #content>
                <div class="column-picker-container">
                  <!-- 左侧固定基础列 -->
                  <div class="column-section">
                    <div class="section-title">基础列 (固定最左)</div>
                    <div class="column-item fixed-item" v-for="key in ['index', 'defect_num']" :key="key">
                      <LockOutlined class="fixed-handle" />
                      <a-checkbox 
                        :checked="selectedColumnKeys.includes(key)" 
                        @change="(e: any) => toggleColumn(key, e.target.checked)"
                      >
                        {{ key === 'index' ? '序号' : '编号' }}
                      </a-checkbox>
                    </div>
                  </div>

                  <a-divider style="margin: 8px 0" />

                  <!-- 可拖拽自定义排序区 -->
                  <div class="column-section">
                    <div class="section-title">业务字段 (可拖拽排序)</div>
                    <draggable 
                      v-model="draggableBusinessCols" 
                      item-key="key" 
                      handle=".drag-handle"
                      @change="onColumnReorder"
                    >
                      <template #item="{ element }">
                        <div class="column-item">
                          <MenuOutlined class="drag-handle" />
                          <a-checkbox 
                            :checked="selectedColumnKeys.includes(element.key)" 
                            @change="(e: any) => toggleColumn(element.key, e.target.checked)"
                          >
                            {{ element.title }}
                          </a-checkbox>
                        </div>
                      </template>
                    </draggable>
                  </div>

                  <a-divider style="margin: 8px 0" />

                  <!-- 右侧固定操作列 -->
                  <div class="column-section">
                    <div class="column-item fixed-item" v-if="allAvailableColumns.find(c => c.key === 'action')">
                      <LockOutlined class="fixed-handle" />
                      <a-checkbox :checked="true" disabled>操作 (固定最右)</a-checkbox>
                    </div>
                  </div>
                </div>
              </template>
              <a-button>
                <MenuOutlined /> 显示列
              </a-button>
            </a-popover>
            <!-- 快速提单 & 新建缺陷按钮：两种视图均可用 -->
            <a-tooltip title="快捷键 C：标题 + Ctrl+V 贴图 10 秒完单">
              <a-button @click="quickCreateOpen = true" v-if="userStore.hasPermission('defect:list:edit')">
                <ThunderboltOutlined /> 快速提单
              </a-button>
            </a-tooltip>
            <a-button type="primary" @click="openCreateModal" v-if="userStore.hasPermission('defect:list:edit')">
              <PlusOutlined /> 完整新建
            </a-button>
          </a-space>
        </div>

        <!-- 过滤器 -->
        <div class="primary-filter-bar">
          <!-- 项目筛选 -->
          <div class="filter-item">
            <span class="filter-label">所属项目</span>
            <a-select
              v-model:value="filters.project_id"
              placeholder="所有项目"
              style="width: 160px"
              allow-clear
              show-search
              option-filter-prop="children"
              @change="onProjectFilterChange"
            >
              <a-select-option v-for="p in projects" :key="p.id" :value="p.id">
                {{ p.name }}
              </a-select-option>
            </a-select>
          </div>

          <!-- 缺陷编号（输入 DTS 单号按 Enter 精准命中直接滑出抽屉） -->
          <div class="filter-item">
            <span class="filter-label">缺陷编号</span>
            <a-input
              v-model:value="filters.defect_num"
              placeholder="搜单号 (DTS 回车直开)"
              style="width: 170px"
              allow-clear
              @pressEnter="handleDefectNumEnter"
              @change="onDefectNumChange"
            />
          </div>

          <!-- 状态筛选 -->
          <div class="filter-item">
            <span class="filter-label">状态</span>
            <a-select
              v-model:value="filters.status"
              placeholder="不限"
              style="min-width: 140px; max-width: 280px"
              allow-clear
              mode="multiple"
              :max-tag-count="1"
              @change="fetchDefects"
            >
              <a-select-option v-for="s in states" :key="s.name" :value="s.name">
                <a-badge :color="s.color" :text="s.name" />
              </a-select-option>
            </a-select>
          </div>

          <!-- 严重程度 -->
          <div class="filter-item">
            <span class="filter-label">严重程度</span>
            <a-select
              v-model:value="filters.severity"
              placeholder="不限"
              style="min-width: 120px; max-width: 240px"
              allow-clear
              mode="multiple"
              :max-tag-count="1"
              @change="fetchDefects"
            >
              <a-select-option v-for="s in severities" :key="s.name" :value="s.name">
                <a-tag :color="s.color">{{ s.name }}</a-tag>
              </a-select-option>
            </a-select>
          </div>

          <!-- 高级筛选开关 -->
          <a-button @click="showFilter = !showFilter" :type="showFilter ? 'primary' : 'default'">
              <template #icon><FilterOutlined /></template>
              高级筛选
          </a-button>

          <!-- 查询按钮 -->
          <a-button type="primary" @click="fetchDefects">
              <template #icon><SearchOutlined /></template>
              查询
          </a-button>

          <a-button @click="resetFilters">重置</a-button>

          <!-- 高频一键筛选胶囊（后端跨页精准过滤 + 东八区逾期日界线） -->
          <div class="quick-filter-capsules">
            <button
              type="button"
              class="filter-capsule"
              :class="{ active: filters.exclude_closed }"
              @click="toggleExcludeClosed"
            >
              仅看未关闭
            </button>
            <button
              type="button"
              class="filter-capsule"
              :class="{ active: isHighSeverityActive }"
              @click="toggleHighSeverity"
            >
              P0/P1
            </button>
            <button
              type="button"
              class="filter-capsule capsule-danger"
              :class="{ active: filters.overdue_only }"
              @click="toggleOverdueOnly"
            >
              已逾期
            </button>
          </div>

          <!-- 右侧自定义视图操作（置于右边界） -->
          <div class="custom-view-actions">
            <a-button v-if="sidebarSelectedKeys[0] === 'all'" type="dashed" @click="openSaveViewModal">
              <template #icon><StarOutlined /></template>
              保存为视图
            </a-button>
            <a-button v-if="sidebarSelectedKeys[0]?.startsWith('custom_')" type="link" @click="handleUpdateCurrentView" style="padding: 0 4px">
              更新当前视图
            </a-button>
            <a-button v-if="sidebarSelectedKeys[0]?.startsWith('custom_')" type="dashed" @click="handleShareView">
              <template #icon><ShareAltOutlined /></template>
              分享视图
            </a-button>
          </div>
        </div>
        <!-- 高级过滤器 -->
        <div v-show="showFilter" class="advanced-filter-wrap">
          <DefectFilter
            :projects="projects"
            :states="states"
            :users="users"
            :versions="versions"
            :loading="loading"
            :initial-values="filters"
            :modules="modules"
            :custom-field-configs="customFieldConfigs"
            @search="handleFilterSearch"
            @reset="handleFilterReset"
            @projectChange="onProjectFilterChange"
          />
        </div>

        <!-- 表格 -->
        <div class="table-wrap" ref="tableWrapRef">
          <!-- 列表视图 -->
          <a-table
            v-if="viewMode === 'list'"
            :columns="displayedColumns"
            :data-source="defects"
            :loading="loading"
            row-key="id"
            :row-class-name="getTableRowClassName"
            :custom-row="getTableCustomRow"
            :row-selection="defectRowSelection"
            :pagination="false"
            :scroll="{ x: tableScrollX, y: tableScrollY }"
            :style="{ tableLayout: 'fixed' }"
            @resizeColumn="handleResizeColumn"
          >
            <template #headerCell="{ column, title }">
              <template v-if="column.resizable">
                <div class="resize-header-inner">
                  <span>{{ title }}</span>
                </div>
              </template>
              <template v-else>
                {{ title }}
              </template>
            </template>

            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'defect_num'">
                <div class="title-with-badge">
                  <a-badge 
                    v-if="(record.comment_count || 0) > 0" 
                    :count="record.comment_count" 
                    size="small" 
                    :number-style="{ 
                      backgroundColor: '#f5222d', 
                      fontSize: '10px', 
                      height: '16px', 
                      minWidth: '16px', 
                      lineHeight: '16px',
                      boxShadow: 'none'
                    }"
                    class="comment-count-badge"
                  />
                  <div class="defect-num-wrap">
                    <span class="defect-num-link" @click.stop="openDetail(record)">{{ record.defect_num }}</span>
                    <PaperClipOutlined v-if="record.attachments?.length > 0" class="attachment-icon-mini" />
                  </div>
                </div>
              </template>

              <template v-if="column.key === 'title'">
                <!-- 悬浮预览 Popover -->
                <a-popover
                  :mouseEnterDelay="0.6"
                  :mouseLeaveDelay="0.15"
                  placement="bottomLeft"
                  overlayClassName="defect-peek-popover"
                  :getPopupContainer="getBodyEl"
                  @click.stop
                >
                  <template #content>
                    <div class="peek-card" @click.stop>
                      <!-- 头部：状态 + 等级 + 编号 -->
                      <div class="peek-header">
                        <a-badge :color="getStateColor(record.status)" :text="record.status" />
                        <a-tag :color="getSeverityColor(record.severity)" size="small">{{ record.severity }}</a-tag>
                        <span class="peek-num">{{ record.defect_num }}</span>
                      </div>
                      <!-- 标题 -->
                      <div class="peek-title-text">{{ record.title }}</div>
                      <!-- 描述：限制 4 行 -->
                      <div v-if="record.description" class="peek-desc" v-html="record.description" />
                      <div v-else class="peek-no-desc">暂无描述</div>
                      <!-- 基本信息 -->
                      <div class="peek-meta">
                        <span v-if="record.assignees?.length"><strong>责任人：</strong>{{ record.assignees.map((u: any) => u.full_name || u.username).join(', ') }}</span>
                        <span v-if="record.module"><strong>模块：</strong>{{ record.module?.parent?.name ? `${record.module.parent.name}-${record.module.name}` : record.module.name }}</span>
                      </div>
                      <!-- 最近评论 -->
                      <template v-if="record.comments?.length">
                        <div class="peek-section-title">最新评论</div>
                        <div
                          v-for="c in record.comments.slice(-2).reverse()"
                          :key="c.id"
                          class="peek-comment-item"
                        >
                          <span class="peek-comment-author">{{ c.user?.full_name || c.user?.username || '匿名' }}:</span>
                          <span class="peek-comment-content" :title="formatCommentSnippet(c.content)">{{ formatCommentSnippet(c.content) }}</span>
                        </div>
                      </template>
                      <!-- 底部 -->
                      <div class="peek-footer">
                        <span class="peek-date">创建：{{ new Date(record.created_at).toLocaleDateString('zh-CN') }}</span>
                        <a-button type="link" size="small" @click.stop="openDetail(record)">查看详情 →</a-button>
                      </div>
                    </div>
                  </template>
                  <div class="title-cell-inline" @click.stop="openDetail(record)">
                    <span class="defect-title-plain">{{ record.title }}</span>
                    <span v-if="getRecordOverdueDays(record) > 0" class="list-overdue-badge">
                      逾期{{ getRecordOverdueDays(record) }}天
                    </span>
                  </div>
                </a-popover>
              </template>

              <template v-if="column.key === 'description'">
                <div class="rich-content" v-html="sanitizeHtml(record.description || '-')" @click.stop="handleImageClick"></div>
              </template>

              <template v-if="column.key === 'status'">
                <!-- 行内状态快速修改：有权限时按需点击挂载下拉（60fps 零冗余实例） -->
                <template v-if="!userStore.hasPermission('defect:list:edit')">
                  <a-badge :color="getStateColor(record.status)" :text="record.status" />
                </template>
                <span v-else @click.stop>
                  <a-dropdown
                    v-if="activeStatusRowId === record.id"
                    :open="true"
                    :trigger="['click']"
                    @open-change="(v: boolean) => { if (!v) activeStatusRowId = null }"
                  >
                    <a-badge
                      :color="getStateColor(record.status)"
                      :text="record.status"
                      class="status-badge-clickable"
                    />
                    <template #overlay>
                      <a-menu>
                        <!-- 根据工作流过滤：只展示当前用户有权限流转的目标状态 -->
                        <template v-if="getAllowedTargetStates(record.status).length > 0">
                          <a-menu-item
                            v-for="s in getAllowedTargetStatesWithColor(record.status)"
                            :key="s.name"
                            @click="() => { activeStatusRowId = null; quickUpdateStatus(record, s.name) }"
                            :disabled="quickUpdatingId === record.id"
                          >
                            <a-badge :color="s.color" :text="s.name" />
                          </a-menu-item>
                        </template>
                        <!-- 如果没有配置工作流规则，显示所有状态作为回退（排除当前状态） -->
                        <template v-else-if="workflowRules.length === 0">
                          <a-menu-item
                            v-for="s in states.filter(s => s.name !== record.status)"
                            :key="s.name"
                            @click="() => { activeStatusRowId = null; quickUpdateStatus(record, s.name) }"
                            :disabled="quickUpdatingId === record.id"
                          >
                            <a-badge :color="s.color" :text="s.name" />
                          </a-menu-item>
                        </template>
                        <!-- 当前状态无允许的流转目标 -->
                        <template v-else>
                          <a-menu-item disabled>
                            <span style="color: rgba(255,255,255,0.3); font-size: 12px">当前状态下您无可操作的流转</span>
                          </a-menu-item>
                        </template>
                      </a-menu>
                    </template>
                  </a-dropdown>
                  <a-badge
                    v-else
                    :color="getStateColor(record.status)"
                    :text="record.status"
                    class="status-badge-clickable"
                    @click="activeStatusRowId = record.id"
                  />
                </span>
              </template>

              <template v-if="column.key === 'severity'">
                <a-tag :color="getSeverityColor(record.severity)">{{ record.severity }}</a-tag>
              </template>

              <template v-if="column.key === 'assignee'">
                <!-- 行内双击指派 -->
                <div class="assignee-cell" @click.stop>
                  <!-- 编辑态：双击激活 -->
                  <a-select
                    v-if="editingAssigneeId === record.id && userStore.hasPermission('defect:list:edit')"
                    v-model:value="editingAssigneeValue"
                    mode="multiple"
                    :options="assigneeUsers.map(u => ({ value: u.id, label: u.full_name || u.username }))"
                    style="min-width: 140px; max-width: 200px"
                    size="small"
                    autofocus
                    :defaultOpen="true"
                    show-search
                    option-filter-prop="label"
                    @blur="submitAssigneeEdit(record)"
                    @dropdownVisibleChange="(open: any) => { if (!open) submitAssigneeEdit(record); }"
                  />
                  <!-- 显示态 -->
                  <div v-else class="assignee-display-wrap">
                    <span
                      class="assignee-text"
                      :title="record.assignees?.map((u: any) => u.full_name || u.username).join(', ') || '双击快速修改责任人'"
                      @dblclick.stop="startAssigneeEdit(record)"
                    >
                      {{ record.assignees?.map((u: any) => u.full_name || u.username).join(', ') || '-' }}
                    </span>
                    <a-tooltip title="通知当前责任人">
                      <a-button
                        v-if="record.assignees?.length > 0"
                        type="link"
                        size="small"
                        class="assignee-notify-btn"
                        @click.stop="handleNotify(record)"
                      >
                        <template #icon><BellOutlined /></template>
                      </a-button>
                    </a-tooltip>
                  </div>
                </div>
              </template>

              <template v-if="column.key === 'module'">
                <span>
                  {{ record.module?.parent?.name ? `${record.module.parent.name}-${record.module.name}` : record.module?.name || '-' }}
                </span>
              </template>

              <template v-if="column.key === 'developer'">
                <span class="personnel-text" :title="record.developers?.map((u: any) => u.full_name || u.username).join(', ') || ''">
                  {{ record.developers?.map((u: any) => u.full_name || u.username).join(', ') || '-' }}
                </span>
              </template>

              <template v-if="column.key === 'tester'">
                <span class="personnel-text" :title="record.testers?.map((u: any) => u.full_name || u.username).join(', ') || ''">
                  {{ record.testers?.map((u: any) => u.full_name || u.username).join(', ') || '-' }}
                </span>
              </template>
              <template v-if="column.key === 'project_managers'">
                <span class="personnel-text" :title="record.project_managers?.map((u: any) => u.full_name || u.username).join(', ') || ''">
                  {{ record.project_managers?.map((u: any) => u.full_name || u.username).join(', ') || '-' }}
                </span>
              </template>
              <template v-if="column.key === 'product_managers'">
                <span class="personnel-text" :title="record.product_managers?.map((u: any) => u.full_name || u.username).join(', ') || ''">
                  {{ record.product_managers?.map((u: any) => u.full_name || u.username).join(', ') || '-' }}
                </span>
              </template>

              <!-- 自定义字段行内双击编辑 -->
              <template v-if="column.key.startsWith('cf_')">
                <div class="custom-field-cell" @click.stop>
                  <!-- 编辑态 -->
                  <template v-if="editingCustomDefectId === record.id && editingCustomFieldKey === column.key">
                    <a-textarea
                      v-if="getCustomFieldConfig(column.key)?.field_type === 'textarea'"
                      v-model:value="editingCustomFieldValue"
                      size="small"
                      :auto-size="{ minRows: 1, maxRows: 3 }"
                      autofocus
                      @blur="submitCustomFieldEdit(record, column.key)"
                      @keydown.enter.ctrl="submitCustomFieldEdit(record, column.key)"
                    />
                    <a-select
                      v-else-if="getCustomFieldConfig(column.key)?.field_type === 'select'"
                      v-model:value="editingCustomFieldValue"
                      :options="getCustomFieldConfig(column.key)?.options?.map(opt => ({ value: opt, label: opt })) || []"
                      size="small"
                      autofocus
                      :defaultOpen="true"
                      style="width: 100%"
                      @blur="submitCustomFieldEdit(record, column.key)"
                      @change="submitCustomFieldEdit(record, column.key)"
                    />
                    <a-select
                      v-else-if="getCustomFieldConfig(column.key)?.field_type === 'multi_select'"
                      v-model:value="editingCustomFieldValue"
                      mode="multiple"
                      :options="getCustomFieldConfig(column.key)?.options?.map(opt => ({ value: opt, label: opt })) || []"
                      size="small"
                      autofocus
                      :defaultOpen="true"
                      style="width: 100%"
                      @blur="submitCustomFieldEdit(record, column.key)"
                      @dropdownVisibleChange="(open: any) => { if (!open) submitCustomFieldEdit(record, column.key); }"
                    />
                    <a-date-picker
                      v-else-if="getCustomFieldConfig(column.key)?.field_type === 'date'"
                      v-model:value="editingCustomFieldValue"
                      value-format="YYYY-MM-DD"
                      size="small"
                      autofocus
                      :defaultOpen="true"
                      style="width: 100%"
                      @change="submitCustomFieldEdit(record, column.key)"
                      @blur="submitCustomFieldEdit(record, column.key)"
                    />
                    <a-input
                      v-else
                      v-model:value="editingCustomFieldValue"
                      size="small"
                      autofocus
                      @blur="submitCustomFieldEdit(record, column.key)"
                      @pressEnter="submitCustomFieldEdit(record, column.key)"
                    />
                  </template>
                  <!-- 显示态 -->
                  <div
                    v-else
                    class="custom-field-text"
                    :class="{ 'editable-cell-value': userStore.hasPermission('defect:list:edit') }"
                    :title="userStore.hasPermission('defect:list:edit') ? '双击快速修改内容' : ''"
                    @dblclick.stop="startCustomFieldEdit(record, column.key)"
                  >
                    <template v-if="Array.isArray(record.custom_data?.[column.key.substring(3)])">
                      <a-tag v-for="val in record.custom_data?.[column.key.substring(3)]" :key="val" size="small">{{ val }}</a-tag>
                    </template>
                    <template v-else>
                      {{ record.custom_data?.[column.key.substring(3)] || '-' }}
                    </template>
                  </div>
                </div>
              </template>

              <template v-if="column.key === 'action'">
                <a-space @click.stop :size="2">
                  <a-button type="link" size="small" @click="openDetail(record)">详情</a-button>
                  <a-tooltip title="复制编号">
                    <a-button type="link" size="small" @click="copyListDefectNum(record)">
                      <CopyOutlined />
                    </a-button>
                  </a-tooltip>
                  <a-button type="link" size="small" @click="openEditDrawer(record)" v-if="userStore.hasPermission('defect:list:edit')">编辑</a-button>
                  <a-button type="link" size="small" @click="handleCopy(record)" v-if="userStore.hasPermission('defect:list:edit')">复制</a-button>
                  <a-popconfirm 
                    v-if="userStore.hasPermission('defect:list:delete')"
                    title="确定删除？" 
                    @confirm="deleteDefect(record.id)"
                  >
                    <a-button type="link" size="small" danger>删除</a-button>
                  </a-popconfirm>
                </a-space>
              </template>
            </template>
          </a-table>

          <!-- 独立分页器 (列表视图) -->
          <div v-if="viewMode === 'list'" class="pagination-footer">
            <a-pagination
              v-model:current="page"
              v-model:pageSize="limit"
              :total="total"
              :show-size-changer="true"
              :page-size-options="['20', '50', '100']"
              size="small"
              @change="onPageChange"
              @show-size-change="onPageSizeChange"
            />
            <span class="total-text">共 {{ total }} 条</span>
          </div>

          <!-- 看板视图 -->
          <a-spin :spinning="loading" wrapperClassName="kanban-spin-wrapper" v-if="viewMode === 'kanban'">
            <div class="kanban-board" ref="kanbanBoardRef" @scroll="onKanbanScroll">
              <div
                v-for="col in kanbanColumns"
                :key="col.status"
                class="kanban-column"
                :class="{
                  'kanban-col-source':  draggingCard && col.status === draggingCard.status,
                  'kanban-col-allowed': draggingCard && col.status !== draggingCard.status && isKanbanTargetAllowed(col.status),
                  'kanban-col-blocked': draggingCard && col.status !== draggingCard.status && !isKanbanTargetAllowed(col.status),
                }"
              >
                <!-- 泳道标题 -->
                <div class="kanban-col-header">
                  <div class="kanban-col-title-wrap">
                    <a-badge :color="getStateColor(col.status)" />
                    <span class="kanban-col-title">{{ col.status }}</span>
                    <a-tag size="small" class="kanban-col-count">{{ col.cards.length }}</a-tag>
                  </div>
                  <!-- 拖拽中显示不可流转提示 -->
                  <div
                    v-if="draggingCard && col.status !== draggingCard.status && !isKanbanTargetAllowed(col.status)"
                    class="kanban-col-blocked-tip"
                  >禁止流转</div>
                </div>
                <!-- 卡片列表 -->
                <div class="kanban-cards" ref="kanbanCardsRef">
                  <draggable
                    :list="col.cards"
                    group="defects"
                    item-key="id"
                    :animation="180"
                    ghost-class="kanban-ghost"
                    class="kanban-drag-zone"
                    @start="(evt: any) => onKanbanDragStart(evt, col)"
                    @end="onKanbanDragEnd"
                    @change="(evt: any) => onKanbanDragChange(evt, col.status)"
                  >
                    <template #item="{ element }">
                      <div class="kanban-card-wrapper">
                        <DefectKanbanCard
                          :defect="element"
                          :severities="severities"
                          @open-detail="openDetail"
                        />
                      </div>
                    </template>
                  </draggable>
                  <div v-if="col.cards.length === 0" class="kanban-empty">
                    <inbox-outlined style="font-size: 24px; opacity: 0.3" />
                    <div style="margin-top: 8px; opacity: 0.4; font-size: 12px">暂无缺陷</div>
                  </div>
                </div>
              </div>
            </div>
          </a-spin>
        </div>
      </div>
    </a-layout-content>

    <!-- 新建缺陷抽屉 -->
    <a-drawer
      title="新建缺陷"
      :width="800"
      :open="createDrawerVisible"
      :mask-closable="false"
      @close="createDrawerVisible = false"
      destroy-on-close
    >
      <DefectForm 
        :projects="projects"
        :project-id="filters.project_id!" 
        :initial-data="copyData"
        @submit="handleCreateSubmit"
        @cancel="createDrawerVisible = false"
      />
    </a-drawer>

    <!-- 编辑缺陷抽屉 -->
    <a-drawer
      title="编辑缺陷"
      :width="800"
      :open="editDrawerVisible"
      :mask-closable="false"
      @close="editDrawerVisible = false"
      destroy-on-close
    >
      <DefectForm 
        v-if="editingDefect"
        :projects="projects"
        :project-id="filters.project_id!" 
        :initial-data="editingDefect"
        @submit="handleEditSubmit"
        @cancel="editDrawerVisible = false"
      />
    </a-drawer>

    <!-- 图片预览模态框 -->
    <a-modal 
      :open="previewVisible" 
      :footer="null" 
      @cancel="previewVisible = false" 
      width="auto"
      :centered="true"
      :z-index="2000"
      wrap-class-name="image-preview-modal"
    >
      <img 
        alt="预览" 
        :src="previewImage" 
        style="max-width: 90vw; max-height: 85vh; display: block; margin: 0 auto; object-fit: contain; background: #fff; box-shadow: 0 4px 12px rgba(0,0,0,0.15);" 
      />
    </a-modal>

    <!-- 状态流转“处理中” -> “已完成”所需字段的弹窗 -->
    <a-modal
      v-model:open="listTransitionModalVisible"
      :title="`确认将状态变更为「${listTransitionTargetStatus}」`"
      @ok="confirmListTransition"
      @cancel="cancelListTransition"
      :confirm-loading="listTransitioning"
      width="600px"
      ok-text="确认"
      cancel-text="取消"
    >
      <a-form layout="vertical">
        <div style="margin-bottom: 16px; font-weight: 500; color: #faad14;">
          ⚠️ 状态流转为「已完成」时，须补充填写缺陷解决信息：
        </div>
        <a-form-item label="问题原因" required :validate-status="listRootCauseError ? 'error' : ''" :help="listRootCauseError">
          <a-textarea v-model:value="listTransitionRootCause" :rows="2" placeholder="请输入导致缺陷的根本原因" />
        </a-form-item>
        <a-form-item label="修复方法及测试建议" required :validate-status="listFixSuggestionError ? 'error' : ''" :help="listFixSuggestionError">
          <a-textarea v-model:value="listTransitionFixSuggestion" :rows="2" placeholder="请输入具体修复方案以及测试建议关注点" />
        </a-form-item>
        <a-form-item label="代码提交记录" required :validate-status="listCommitRecordsError ? 'error' : ''" :help="listCommitRecordsError">
          <a-textarea v-model:value="listTransitionCommitRecords" :rows="2" placeholder="请输入关联的 Git 提交号 (commit hash) 或说明" />
        </a-form-item>
        <a-form-item label="备注说明">
          <a-textarea v-model:value="listTransitionComment" :rows="2" placeholder="可选，填写变更原因" />
        </a-form-item>
        <a-form-item label="是否通知">
          <a-checkbox v-model:checked="listTransitionNotify">发送通知给新责任人</a-checkbox>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 保存为自定义视图弹窗 -->
    <a-modal
      v-model:open="saveViewModalVisible"
      title="保存为自定义视图"
      @ok="handleSaveView"
      @cancel="saveViewModalVisible = false"
      ok-text="确认"
      cancel-text="取消"
    >
      <a-form layout="vertical" @submit.prevent>
        <a-form-item label="视图名称" required>
          <a-input v-model:value="saveViewForm.name" placeholder="请输入视图名称" :maxlength="50" @pressEnter="handleSaveView" />
        </a-form-item>
        <a-form-item label="共享设置">
          <a-checkbox v-model:checked="saveViewForm.is_public">
            标记为公共视图 (团队成员皆可见)
          </a-checkbox>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 重命名自定义视图弹窗 -->
    <a-modal
      v-model:open="renameViewModalVisible"
      title="重命名自定义视图"
      @ok="handleRenameView"
      @cancel="renameViewModalVisible = false"
      ok-text="确认"
      cancel-text="取消"
    >
      <a-form layout="vertical" @submit.prevent>
        <a-form-item label="视图名称" required>
          <a-input v-model:value="renameViewForm.name" placeholder="请输入新视图名称" :maxlength="50" @pressEnter="handleRenameView" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 新建自定义视图文件夹弹窗 -->
    <a-modal
      v-model:open="createFolderModalVisible"
      title="新建视图文件夹"
      @ok="handleCreateFolder"
      @cancel="createFolderModalVisible = false"
      ok-text="确认"
      cancel-text="取消"
    >
      <a-form layout="vertical" @submit.prevent>
        <a-form-item label="文件夹名称" required>
          <a-input v-model:value="createFolderForm.name" placeholder="请输入文件夹名称" :maxlength="50" @pressEnter="handleCreateFolder" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 重命名自定义视图文件夹弹窗 -->
    <a-modal
      v-model:open="renameFolderModalVisible"
      title="重命名视图文件夹"
      @ok="handleRenameFolder"
      @cancel="renameFolderModalVisible = false"
      ok-text="确认"
      cancel-text="取消"
    >
      <a-form layout="vertical" @submit.prevent>
        <a-form-item label="文件夹名称" required>
          <a-input v-model:value="renameFolderForm.name" placeholder="请输入新文件夹名称" :maxlength="50" @pressEnter="handleRenameFolder" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 右侧 62% 分屏详情抽屉（连刷不跳页，支持 J/K/Esc、LRU 写穿缓存、0ms 首帧直出） -->
    <a-drawer
      :open="detailDrawerOpen"
      :width="drawerWidth"
      :closable="false"
      :header-style="{ display: 'none' }"
      :body-style="{ padding: 0, height: '100%', overflow: 'hidden' }"
      :mask="false"
      :z-index="980"
      class="defect-split-drawer"
      @close="closeDetailDrawer"
    >
      <DefectDetailContent
        ref="detailContentRef"
        v-if="detailDrawerOpen && activeDrawerDefectId"
        :defect-id="activeDrawerDefectId"
        mode="drawer"
        :initial-row="activeDrawerInitialRow"
        :shared-lookups="sharedLookups"
        :prefetched-detail="activeDrawerPrefetched"
        :can-prev="activeDrawerIndex > 0"
        :can-next="activeDrawerIndex >= 0 && activeDrawerIndex < defects.length - 1"
        :index-label="activeDrawerIndex >= 0 ? `${activeDrawerIndex + 1}/${defects.length}` : ''"
        @loaded="handleDrawerDefectLoaded"
        @updated="handleDrawerDefectUpdated"
        @deleted="handleDrawerDefectDeleted"
        @prev="navigateDrawerBy(-1)"
        @next="navigateDrawerBy(1)"
        @close="closeDetailDrawer"
        @open-fullscreen="openDefectFullscreen"
      />
    </a-drawer>

    <!-- 10 秒极速提单弹窗（快捷键 C） -->
    <DefectQuickCreateModal
      v-model:open="quickCreateOpen"
      :projects="projects"
      :modules="modules"
      :severities="severities"
      :states="states"
      :users="users"
      :default-project-id="filters.project_id"
      :get-project-versions="getCachedProjectVersions"
      @created="handleQuickCreated"
    />

    <!-- 底部悬浮批量操作条（复用 selectedDefectIds，支持批量转派 / 改严重度 / 改状态 / 派给 Claude） -->
    <transition name="batch-bar-slide">
      <div v-if="selectedDefectIds.length > 0 && viewMode === 'list'" class="floating-batch-bar">
        <span class="batch-count-label">已选 <strong>{{ selectedDefectIds.length }}</strong> 条</span>
        <a-divider type="vertical" style="border-color: rgba(255,255,255,0.16); margin: 0 2px" />

        <template v-if="userStore.hasPermission('defect:list:edit')">
          <a-popover v-model:open="batchAssigneePopover" trigger="click" placement="top">
            <template #content>
              <div style="width: 240px; display: flex; flex-direction: column; gap: 8px">
                <a-select
                  v-model:value="batchAssigneeIds"
                  mode="multiple"
                  size="small"
                  show-search
                  option-filter-prop="label"
                  placeholder="选择新责任人"
                  style="width: 100%"
                >
                  <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                    {{ u.full_name || u.username }}
                  </a-select-option>
                </a-select>
                <div style="display: flex; justify-content: flex-end; gap: 6px">
                  <a-button size="small" @click="batchAssigneePopover = false">取消</a-button>
                  <a-button type="primary" size="small" :loading="batchSubmitting" @click="submitBatchAssignees">确认转派</a-button>
                </div>
              </div>
            </template>
            <a-button size="small" type="text" class="batch-action-btn" :loading="batchSubmitting">批量转派</a-button>
          </a-popover>

          <a-dropdown :trigger="['click']" placement="top">
            <a-button size="small" type="text" class="batch-action-btn" :loading="batchSubmitting">改严重度</a-button>
            <template #overlay>
              <a-menu>
                <a-menu-item v-for="s in severities" :key="s.name" @click="submitBatchField({ severity: s.name }, `严重程度 → ${s.name}`)">
                  <a-tag :color="s.color" style="margin: 0">{{ s.name }}</a-tag>
                </a-menu-item>
              </a-menu>
            </template>
          </a-dropdown>

          <a-dropdown :trigger="['click']" placement="top">
            <a-button size="small" type="text" class="batch-action-btn" :loading="batchSubmitting">改状态</a-button>
            <template #overlay>
              <a-menu>
                <a-menu-item v-for="s in states" :key="s.name" @click="submitBatchField({ status: s.name }, `状态 → ${s.name}`)">
                  <a-badge :color="s.color" :text="s.name" />
                </a-menu-item>
              </a-menu>
            </template>
          </a-dropdown>
        </template>

        <DispatchToClaudeButton
          v-if="isModuleEnabled('ai_platform')"
          entity-type="defect"
          :entity-ids="selectedDefectIds"
          size="small"
          @dispatched="selectedDefectIds = []"
        />

        <a-button size="small" type="text" class="batch-cancel-btn" @click="selectedDefectIds = []">
          取消选择
        </a-button>
      </div>
    </transition>
  </a-layout>
</template>

<script setup lang="ts">
import { ref, onMounted, reactive, computed, onUnmounted, watch, nextTick, h } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import { sanitizeHtml } from '@/utils/safeHtml'
import {
  BugOutlined,
  PlusOutlined,
  SettingOutlined,
  BarChartOutlined,
  MenuOutlined,
  UnorderedListOutlined,
  CarryOutOutlined,
  CheckCircleOutlined,
  FilterOutlined,
  LockOutlined,
  PaperClipOutlined,
  BellOutlined,
  UserOutlined,
  MenuUnfoldOutlined,
  MenuFoldOutlined,
  TableOutlined,
  InboxOutlined,
  EyeOutlined,
  MoreOutlined,
  StarOutlined,
  ShareAltOutlined,
  SearchOutlined,
  FolderAddOutlined,
  FolderOutlined,
  SaveOutlined,
  GlobalOutlined,
  InfoCircleOutlined,
  ThunderboltOutlined,
  CopyOutlined,
} from '@ant-design/icons-vue'
import draggable from 'vuedraggable'
import DispatchToClaudeButton from '@/components/ai/DispatchToClaudeButton.vue'
import { isModuleEnabled } from '@/core/moduleRegistry'
import DefectDetailContent, { type DefectSharedLookups } from '../components/DefectDetailContent.vue'
import DefectQuickCreateModal from '../components/DefectQuickCreateModal.vue'

const selectedDefectIds = ref<string[]>([])
const defectRowSelection = computed(() => ({
  selectedRowKeys: selectedDefectIds.value,
  onChange: (keys: (string | number)[]) => {
    selectedDefectIds.value = keys.map((k) => String(k))
  },
}))
import { defectApi, defectConfigApi, type Defect, type DefectState, type DefectSeverity, type DefectFieldConfig, type DefectModule, type UserDefectView, type UserDefectPreference } from '../api/defectApi'
import { projectApi, userApi, versionApi } from '@/api'
import type { Project, User, Version } from '@/types'
import { useUserStore } from '@/stores/user'
import DefectForm from '../components/DefectForm.vue'
import DefectFilter from '../components/DefectFilter.vue'
import DefectKanbanCard from '../components/DefectKanbanCard.vue'

const router = useRouter()
const route = useRoute()
const userStore = useUserStore()

const defects = ref<Defect[]>([])
const projects = ref<Project[]>([])
const users = ref<User[]>([])
const assigneeUsers = computed(() => {
  return users.value.filter(u => {
    if (u.username === 'admin') return false
    return u.groups?.some((g: any) => ['PM', 'DEV', 'QA', 'BA'].includes(g.group_code))
  })
})
const versions = ref<Version[]>([])
const modules = ref<DefectModule[]>([])
const states = ref<DefectState[]>([])
const severities = ref<DefectSeverity[]>([])
const loading = ref(false)
const total = ref(0)
const page = ref(1)
const limit = ref(20)
const showFilter = ref(false)
const tableWrapRef = ref<HTMLElement | null>(null)
const dynamicTableHeight = ref(window.innerHeight - 500) // 初始默认值
const windowWidth = ref(typeof window !== 'undefined' ? window.innerWidth : 1440)
let tableResizeObserver: ResizeObserver | null = null

function handleWindowResize() {
  windowWidth.value = window.innerWidth
  updateTableHeight()
}

// 计算动态表格 X 轴总宽度，用于彻底取代 'max-content' 从而让列能够被用户无限缩小
const tableScrollX = computed(() => {
  return displayedColumns.value.reduce((total, col) => {
    if (col.key === 'filler') return total
    return total + (typeof col.width === 'number' ? col.width : 100)
  }, 0)
})

const tableScrollY = computed(() => {
  return `${dynamicTableHeight.value}px`
})

function updateTableHeight() {
  if (tableWrapRef.value) {
    // 获取可用的表格容器高度
    const containerHeight = tableWrapRef.value.offsetHeight
    // 扣除底部页码区域高度 (~60px) 和 表格头部高度 (~50px) 及边距
    const calculatedHeight = containerHeight - 110
    dynamicTableHeight.value = Math.max(calculatedHeight, 200) // 最小高度 200px
  }
}

const SIDEBAR_COLLAPSED_KEY = 'v_defect_sidebar_collapsed'
const storedSidebarCollapsed = localStorage.getItem(SIDEBAR_COLLAPSED_KEY)
const sidebarCollapsed = ref(storedSidebarCollapsed === 'true')

// 监听状态变化并保存
watch(sidebarCollapsed, (val) => {
  localStorage.setItem(SIDEBAR_COLLAPSED_KEY, String(val))
})

// 监听侧边栏折叠、筛选区展开等任何可能引起容器高度变化的事件
watch([showFilter, sidebarCollapsed], () => {
  setTimeout(updateTableHeight, 300) // 等待 CSS 过渡完成
})
const customFieldConfigs = ref<DefectFieldConfig[]>([])

const sidebarSelectedKeys = ref<string[]>(['todo'])
const todoCount = ref(0)
const customViews = ref<UserDefectView[]>([])
const sharedViewInfo = ref<UserDefectView | null>(null)

const currentCustomViewName = computed(() => {
  const activeKey = sidebarSelectedKeys.value[0]
  if (activeKey?.startsWith('custom_')) {
    const id = activeKey.replace('custom_', '')
    const view = customViews.value.find(v => v.id === id)
    if (view) return view.name
    if (sharedViewInfo.value && sharedViewInfo.value.id === id) {
      return sharedViewInfo.value.name
    }
    return '自定义视图'
  }
  return ''
})

const isSharedView = computed(() => {
  const activeKey = sidebarSelectedKeys.value[0]
  if (!activeKey?.startsWith('custom_')) return false
  const id = activeKey.replace('custom_', '')
  const isOwn = customViews.value.some(v => v.id === id)
  return !isOwn && !!route.query.view_id
})

const saveViewModalVisible = ref(false)
const saveViewForm = reactive({
  name: '',
  is_public: false
})
const renameViewModalVisible = ref(false)
const renameViewForm = reactive({
  id: '',
  name: ''
})

interface ViewFolder {
  id: string
  name: string
  views: UserDefectView[]
}

const folders = ref<ViewFolder[]>([])
const topLevelViews = ref<UserDefectView[]>([])

const createFolderModalVisible = ref(false)
const createFolderForm = reactive({
  name: ''
})

const renameFolderModalVisible = ref(false)
const renameFolderForm = reactive({
  id: '',
  name: ''
})

function openCreateFolderModal() {
  createFolderForm.name = ''
  createFolderModalVisible.value = true
}

function handleCreateFolder() {
  if (!createFolderForm.name.trim()) {
    message.warning('请输入文件夹名称')
    return
  }
  const newFolderId = 'folder_' + Date.now()
  folders.value.push({
    id: newFolderId,
    name: createFolderForm.name.trim(),
    views: []
  })
  saveViewsOrder()
  createFolderModalVisible.value = false
  message.success('文件夹创建成功')
}

function openRenameFolderModal(folder: ViewFolder) {
  renameFolderForm.id = folder.id
  renameFolderForm.name = folder.name
  renameFolderModalVisible.value = true
}

function handleRenameFolder() {
  if (!renameFolderForm.name.trim()) {
    message.warning('请输入文件夹名称')
    return
  }
  const folder = folders.value.find(f => f.id === renameFolderForm.id)
  if (folder) {
    folder.name = renameFolderForm.name.trim()
    saveViewsOrder()
  }
  renameFolderModalVisible.value = false
  message.success('文件夹重命名成功')
}

function handleDeleteFolder(folder: ViewFolder) {
  folders.value = folders.value.filter(f => f.id !== folder.id)
  saveViewsOrder()
  refreshViewsClassification()
  message.success('文件夹已删除，内部视图已移至顶层')
}

function refreshViewsClassification() {
  const allViews = customViews.value
  const userId = userStore.userInfo?.id || 'default'
  
  let loadedFolders: any[] = []
  let loadedTopOrder: string[] | null = null

  // 1. 优先尝试从云端个人偏好 (custom_views_config) 中加载
  if (userPreference.value?.custom_views_config) {
    const config = userPreference.value.custom_views_config as any
    loadedFolders = config.folders || []
    loadedTopOrder = config.topOrder || null
  } else {
    // 2. 备用：从 localStorage 加载
    const storedFolders = localStorage.getItem(`v_defect_custom_views_folders_${userId}`)
    if (storedFolders) {
      try {
        loadedFolders = JSON.parse(storedFolders)
      } catch (e) {
        console.warn('解析本地文件夹配置失败:', e)
      }
    }
    const storedTopOrder = localStorage.getItem(`v_defect_custom_views_top_order_${userId}`)
    if (storedTopOrder) {
      try {
        loadedTopOrder = JSON.parse(storedTopOrder) as string[]
      } catch (e) {
        console.warn('解析本地顶层视图顺序失败:', e)
      }
    }
  }

  const activeFolders: ViewFolder[] = []
  const classifiedViewIds = new Set<string>()

  loadedFolders.forEach(lf => {
    const fViews = allViews.filter(v => lf.viewIds?.includes(v.id))
    fViews.sort((a, b) => lf.viewIds.indexOf(a.id) - lf.viewIds.indexOf(b.id))
    fViews.forEach(v => classifiedViewIds.add(v.id))
    activeFolders.push({
      id: lf.id,
      name: lf.name,
      views: fViews
    })
  })

  folders.value = activeFolders

  const unclassifiedViews = allViews.filter(v => !classifiedViewIds.has(v.id))
  if (loadedTopOrder) {
    unclassifiedViews.sort((a, b) => loadedTopOrder!.indexOf(a.id) - loadedTopOrder!.indexOf(b.id))
  }
  topLevelViews.value = unclassifiedViews
}

async function saveViewsOrder() {
  const userId = userStore.userInfo?.id || 'default'
  const foldersState = folders.value.map(f => ({
    id: f.id,
    name: f.name,
    viewIds: f.views.map(v => v.id)
  }))
  const topLevelIds = topLevelViews.value.map(v => v.id)

  // 1. 同步到本地 localStorage
  localStorage.setItem(`v_defect_custom_views_folders_${userId}`, JSON.stringify(foldersState))
  localStorage.setItem(`v_defect_custom_views_top_order_${userId}`, JSON.stringify(topLevelIds))

  // 2. 异步同步到云端数据库个人偏好
  try {
    const updatedPref = await defectApi.updateMyPreference({
      todo_reminder_enabled: userPreference.value.todo_reminder_enabled,
      custom_views_config: {
        folders: foldersState,
        topOrder: topLevelIds
      }
    })
    userPreference.value = updatedPref
  } catch (e) {
    console.warn('同步视图偏好到云端失败:', e)
  }
}

async function fetchTodoCount() {
  try {
    const res = await defectApi.list({
      scope: 'todo',
      limit: 1
    })
    todoCount.value = res.total || 0
  } catch (e) {
    console.error('获取我的待办数量失败', e)
  }
}
const ALL_DEFECTS_PROJECT_CACHE_KEY = 'all_defects_selected_project'
const initActiveScope = new URLSearchParams(window.location.search).get('scope')
const initActiveViewId = new URLSearchParams(window.location.search).get('view_id')
const isInitAllDefects = !initActiveViewId && initActiveScope === 'all'
const storedProject = isInitAllDefects ? localStorage.getItem(ALL_DEFECTS_PROJECT_CACHE_KEY) : null
const FILTER_CACHE_KEY = 'defect_advanced_filters_v1'
const storedFilters = localStorage.getItem(FILTER_CACHE_KEY)
let parsedFilters: any = {}
if (storedFilters && storedFilters !== 'undefined') {
  try {
    parsedFilters = JSON.parse(storedFilters)
  } catch (e) {
    console.warn('Failed to parse cached filters:', e)
  }
}

const filters = reactive({
  project_id: storedProject || undefined,
  status: parsedFilters.status || [] as string[],
  severity: parsedFilters.severity || [] as string[],
  developer_id: parsedFilters.developer_id || undefined as string | undefined,
  tester_id: parsedFilters.tester_id || undefined as string | undefined,
  assignee_id: parsedFilters.assignee_id || undefined as string | undefined,
  affected_version_id: parsedFilters.affected_version_id || undefined as string | undefined,
  fix_version_id: parsedFilters.fix_version_id || undefined as string | undefined,
  keyword: parsedFilters.keyword || undefined as string | undefined,
  defect_num: parsedFilters.defect_num || undefined as string | undefined,
  module_id: parsedFilters.module_id || undefined as string | undefined,
  exclude_closed: Boolean(parsedFilters.exclude_closed || false),
  overdue_only: Boolean(parsedFilters.overdue_only || false),
})

const createDrawerVisible = ref(false)
const editDrawerVisible = ref(false)
const editingDefect = ref<Defect | null>(null)
const copyData = ref<Defect | null>(null)

// 个人偏好
const userPreference = ref<Partial<UserDefectPreference>>({ todo_reminder_enabled: true })

async function fetchUserPreference() {
  try {
    const res = await defectApi.getMyPreference()
    userPreference.value = res
    refreshViewsClassification()
  } catch (e) {
    console.error('Failed to fetch preference:', e)
  }
}

// ============================================================
// 第一阶段：行内极速编辑
// ============================================================

// 看板数据不依赖路由，始终从 defects 中派生
const getBodyEl = () => document.body as HTMLElement

// 视图模式：列表 or 看板
const VIEW_MODE_KEY = 'defect_view_mode'
const viewMode = ref<'list' | 'kanban'>((localStorage.getItem(VIEW_MODE_KEY) as any) || 'list')
watch(viewMode, (v) => {
  localStorage.setItem(VIEW_MODE_KEY, v)
  // 切换到列表时重新计算高度
  if (v === 'list') {
    setTimeout(updateTableHeight, 100)
  } else if (v === 'kanban') {
    restoreKanbanScroll()
  }
})

// 行内状态快速修改
const quickUpdatingId = ref<string | null>(null)
const activeStatusRowId = ref<string | null>(null)

// ---- 工作流规则 ----
const workflowRules = ref<import('../api/defectApi').DefectWorkflowRule[]>([])

async function fetchWorkflowRules() {
  try {
    const res = await defectConfigApi.getWorkflowRules()
    workflowRules.value = res as any
  } catch (e) {
    console.error('Failed to fetch workflow rules:', e)
  }
}

/**
 * 根据当前状态和当前用户的权限组，计算允许流转的目标状态名称列表。
 * - 如果未配置任何工作流规则，返回空数组（由模板决定回退行为）。
 * - superuser 忽略 allowed_group_codes 限制。
 * - allowed_group_codes 为空时表示任何人均可操作。
 */
function getAllowedTargetStates(currentStatus: string): string[] {
  if (workflowRules.value.length === 0) return []
  const isSuperUser = userStore.userInfo?.is_superuser || false
  const userGroupCodes = (userStore.userInfo?.groups || []).map((g: any) => g.group_code as string)

  const allowedStates = workflowRules.value
    .filter(r => {
      if (r.from_state !== currentStatus) return false
      if (isSuperUser) return true
      if (!r.allowed_group_codes || r.allowed_group_codes.length === 0) return true
      return r.allowed_group_codes.some(code => userGroupCodes.includes(code))
    })
    .map(r => r.to_state)

  return Array.from(new Set(allowedStates))
}

/** 同上，但同时携带颜色信息，供模板中渲染 Badge 颜色 */
function getAllowedTargetStatesWithColor(currentStatus: string) {
  const names = getAllowedTargetStates(currentStatus)
  return names.map(name => {
    const state = states.value.find(s => s.name === name)
    return { name, color: state?.color || '#8c8c8c' }
  })
}

async function quickUpdateStatus(record: Defect, targetStatus: string) {
  if (record.status === targetStatus || quickUpdatingId.value === record.id) return
  
  // 处理中 -> 已完成 时，拦截并弹出填写框
  if (record.status === '处理中' && targetStatus === '已完成') {
    openListTransitionModal(record, targetStatus)
    return
  }

  quickUpdatingId.value = record.id
  try {
    await defectApi.transitionStatus(record.id, targetStatus, undefined, true)
    invalidatePrefetchCache(record.id)
    syncOpenDrawerIfAffected([record.id])
    await fetchDefects()
    message.success(`已更新为：${targetStatus}`)
  } catch (e: any) {
    message.error('状态更新失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    quickUpdatingId.value = null
  }
}

/** 格式化评论摘要：将图片标签转为[图片]，剥离其他HTML标签 */
function formatCommentSnippet(content: string) {
  if (!content) return ''
  // 将 <img ...> 替换为 [图片]
  let text = content.replace(/<img[^>]*>/gi, '[图片]')
  // 移除剩余的所有 HTML 标签
  text = text.replace(/<[^>]+>/g, '')
  // 将常见的转义字符替换回来
  text = text.replace(/&nbsp;/g, ' ')
             .replace(/&lt;/g, '<')
             .replace(/&gt;/g, '>')
             .replace(/&amp;/g, '&')
  return text
}

// 行内双击修改责任人
const editingAssigneeId = ref<string | null>(null)
const editingAssigneeValue = ref<string[]>([])

function startAssigneeEdit(record: Defect) {
  if (!userStore.hasPermission('defect:list:edit')) return
  editingAssigneeId.value = record.id
  editingAssigneeValue.value = (record.assignees || []).map((u: any) => u.id)
}

async function submitAssigneeEdit(record: Defect) {
  if (editingAssigneeId.value !== record.id) return
  editingAssigneeId.value = null
  const newIds = editingAssigneeValue.value
  const oldIds = (record.assignees || []).map((u: any) => u.id)
  // 无变化不提交
  if (JSON.stringify(newIds.sort()) === JSON.stringify(oldIds.sort())) return
  try {
    await defectApi.update(record.id, { assignee_ids: newIds })
    invalidatePrefetchCache(record.id)
    syncOpenDrawerIfAffected([record.id])
    message.success('责任人已更新')
    // 乐观更新名称
    const idx = defects.value.findIndex(d => d.id === record.id)
    if (idx !== -1) {
      const resolvedAssignees = newIds.map(id => {
        const u = users.value.find((u: any) => u.id === id)
        return u ? { id: u.id, username: (u as any).username, full_name: (u as any).full_name } : { id, username: id, full_name: '' }
      })
      defects.value[idx] = { ...defects.value[idx], assignees: resolvedAssignees }
    }
  } catch (e: any) {
    message.error('更新责任人失败: ' + (e.response?.data?.detail || e.message))
  }
}

// 行内双击修改自定义字段
const editingCustomDefectId = ref<string | null>(null)
const editingCustomFieldKey = ref<string | null>(null)
const editingCustomFieldValue = ref<any>(null)

function getCustomFieldConfig(columnKey: string) {
  const fieldKey = columnKey.substring(3)
  return customFieldConfigs.value.find(cfg => cfg.field_key === fieldKey)
}

function startCustomFieldEdit(record: Defect, columnKey: string) {
  if (!userStore.hasPermission('defect:list:edit')) return
  const fieldKey = columnKey.substring(3)
  editingCustomDefectId.value = record.id
  editingCustomFieldKey.value = columnKey
  const val = record.custom_data?.[fieldKey]
  editingCustomFieldValue.value = Array.isArray(val) ? [...val] : val
}

async function submitCustomFieldEdit(record: Defect, columnKey: string) {
  if (editingCustomDefectId.value !== record.id || editingCustomFieldKey.value !== columnKey) return
  
  const targetDefectId = editingCustomDefectId.value
  const targetFieldKey = columnKey.substring(3)
  const newValue = editingCustomFieldValue.value
  
  editingCustomDefectId.value = null
  editingCustomFieldKey.value = null
  
  const oldValue = record.custom_data?.[targetFieldKey]
  if (JSON.stringify(newValue) === JSON.stringify(oldValue)) return
  
  try {
    const updatedCustomData = { ...(record.custom_data || {}) }
    if (newValue === undefined || newValue === null || newValue === '') {
      delete updatedCustomData[targetFieldKey]
    } else {
      updatedCustomData[targetFieldKey] = newValue
    }
    
    await defectApi.update(targetDefectId, { custom_data: updatedCustomData })
    invalidatePrefetchCache(targetDefectId)
    syncOpenDrawerIfAffected([targetDefectId])
    message.success('自定义字段已更新')
    
    const idx = defects.value.findIndex(d => d.id === targetDefectId)
    if (idx !== -1) {
      defects.value[idx] = { 
        ...defects.value[idx], 
        custom_data: updatedCustomData 
      }
      if (viewMode.value === 'kanban') {
        syncKanbanFromDefects()
      }
    }
  } catch (e: any) {
    message.error('更新字段失败: ' + (e.response?.data?.detail || e.message))
  }
}

// ============================================================
// 第三阶段：看板视图
// ============================================================

interface KanbanColumn {
  status: string
  cards: Defect[]
}

const kanbanColumns = ref<KanbanColumn[]>([])

// 将当前 defects 数据按状态分组到看板各列
function syncKanbanFromDefects() {
  const allStatuses = states.value.map(s => s.name)
  // 收集当前存在的状态（排列顺序：按配置 states 的顺序）
  const colMap = new Map<string, Defect[]>()
  allStatuses.forEach(s => colMap.set(s, []))
  defects.value.forEach(d => {
    if (colMap.has(d.status)) {
      colMap.get(d.status)!.push(d)
    } else {
      // 状态不在配置中时，动态添加列
      colMap.set(d.status, [d])
    }
  })
  // 过滤出有缺陷的列 + 所有配置状态列（空列也要显示）
  kanbanColumns.value = allStatuses.map(s => ({
    status: s,
    cards: colMap.get(s) || []
  }))
  restoreKanbanScroll()
}

// 记录和恢复看板的横向滚动位置
const kanbanBoardRef = ref<HTMLElement | null>(null)

function onKanbanScroll(e: Event) {
  const target = e.target as HTMLElement
  sessionStorage.setItem('defectKanbanScrollLeft', target.scrollLeft.toString())
}

function restoreKanbanScroll() {
  nextTick(() => {
    if (kanbanBoardRef.value && viewMode.value === 'kanban') {
      const savedScrollLeft = sessionStorage.getItem('defectKanbanScrollLeft')
      if (savedScrollLeft) {
        kanbanBoardRef.value.scrollLeft = parseInt(savedScrollLeft, 10)
      }
    }
  })
}

// 监听 defects 变化时同步看板
watch(defects, syncKanbanFromDefects, { deep: false })
watch(states, syncKanbanFromDefects)

// 看板拖拽中的卡片跟踪
const draggingCard = ref<Defect | null>(null)

/** 拖拽开始：记录正在被拖拽的卡片（通过 oldIndex + col.cards 定位） */
function onKanbanDragStart(evt: any, col: KanbanColumn) {
  const card = col.cards[evt.oldIndex]
  draggingCard.value = card || null
}

/** 拖拽结束：延迟清除，确保 change 事件先执行 */
function onKanbanDragEnd() {
  nextTick(() => { draggingCard.value = null })
}

/**
 * 判断目标列是否是当前拖拽卡片的合法流转目标。
 * - 未配置工作流规则时，一律放行。
 */
function isKanbanTargetAllowed(targetStatus: string): boolean {
  if (!draggingCard.value) return true
  if (workflowRules.value.length === 0) return true
  return getAllowedTargetStates(draggingCard.value.status).includes(targetStatus)
}

// 看板拖拽变更事件
async function onKanbanDragChange(evt: any, targetStatus: string) {
  // 只在卡片被 "added" (跨列移入) 时触发流转
  if (!evt.added) return

  const movedCard: Defect = evt.added.element
  if (!movedCard) return
  if (movedCard.status === targetStatus) return

  if (!userStore.hasPermission('defect:list:edit')) {
    message.warning('您没有修改缺陷状态的权限')
    syncKanbanFromDefects()
    return
  }

  // 工作流规则校验
  if (workflowRules.value.length > 0 && !getAllowedTargetStates(movedCard.status).includes(targetStatus)) {
    message.error(`当前工作流不允许将状态「${movedCard.status}」流转到「${targetStatus}」`)
    syncKanbanFromDefects()
    return
  }

  // 处理中 -> 已完成 时，拦截并弹出填写框
  if (movedCard.status === '处理中' && targetStatus === '已完成') {
    openListTransitionModal(movedCard, targetStatus)
    return
  }

  try {
    await defectApi.transitionStatus(movedCard.id, targetStatus, undefined, true)
    invalidatePrefetchCache(movedCard.id)
    syncOpenDrawerIfAffected([movedCard.id])
    await fetchDefects()
    message.success(`已流转至：${targetStatus}`)
  } catch (e: any) {
    message.error('状态流转失败: ' + (e.response?.data?.detail || e.message))
    // 失败时恢复拖拽前状态
    syncKanbanFromDefects()
  }
}

// 状态流转“处理中” -> “已完成”所需字段的弹窗状态与方法
const listTransitionModalVisible = ref(false)
const listTransitioning = ref(false)
const listTransitionRecord = ref<Defect | null>(null)
const listTransitionTargetStatus = ref('')
const listTransitionComment = ref('')
const listTransitionNotify = ref(true)

const listTransitionRootCause = ref('')
const listTransitionFixSuggestion = ref('')
const listTransitionCommitRecords = ref('')

const listRootCauseError = ref('')
const listFixSuggestionError = ref('')
const listCommitRecordsError = ref('')

function openListTransitionModal(record: Defect, targetStatus: string) {
  listTransitionRecord.value = record
  listTransitionTargetStatus.value = targetStatus
  listTransitionComment.value = ''
  listTransitionNotify.value = true
  
  listTransitionRootCause.value = record.root_cause || ''
  listTransitionFixSuggestion.value = record.fix_suggestion || ''
  listTransitionCommitRecords.value = record.commit_records || ''
  
  listRootCauseError.value = ''
  listFixSuggestionError.value = ''
  listCommitRecordsError.value = ''
  
  listTransitionModalVisible.value = true
}

function cancelListTransition() {
  listTransitionModalVisible.value = false
  syncKanbanFromDefects()
}

async function confirmListTransition() {
  if (!listTransitionRecord.value) return
  
  let hasError = false
  if (!listTransitionRootCause.value.trim()) {
    listRootCauseError.value = '问题原因不能为空'
    hasError = true
  } else {
    listRootCauseError.value = ''
  }
  
  if (!listTransitionFixSuggestion.value.trim()) {
    listFixSuggestionError.value = '修复方法及测试建议不能为空'
    hasError = true
  } else {
    listFixSuggestionError.value = ''
  }
  
  if (!listTransitionCommitRecords.value.trim()) {
    listCommitRecordsError.value = '代码提交记录不能为空'
    hasError = true
  } else {
    listCommitRecordsError.value = ''
  }
  
  if (hasError) return
  
  listTransitioning.value = true
  const record = listTransitionRecord.value
  const targetStatus = listTransitionTargetStatus.value
  
  try {
    // 1. 先保存字段信息
    await defectApi.update(record.id, {
      root_cause: listTransitionRootCause.value,
      fix_suggestion: listTransitionFixSuggestion.value,
      commit_records: listTransitionCommitRecords.value
    })
    
    // 2. 再执行状态流转
    await defectApi.transitionStatus(
      record.id,
      targetStatus,
      listTransitionComment.value || undefined,
      listTransitionNotify.value
    )
    invalidatePrefetchCache(record.id)
    syncOpenDrawerIfAffected([record.id])
    
    // 3. 重新获取缺陷列表数据，以保证视图过滤器正确刷新
    await fetchDefects()
    
    message.success(`已更新为：${targetStatus}`)
    listTransitionModalVisible.value = false
  } catch (e: any) {
    message.error('流转操作失败: ' + (e.response?.data?.detail || e.message))
    syncKanbanFromDefects()
  } finally {
    listTransitioning.value = false
  }
}

// 图片预览方案
const previewVisible = ref(false)
const previewImage = ref('')

function handleImageClick(e: MouseEvent) {
  if (!e) return
  const target = e.target as HTMLElement
  if (target && target.tagName === 'IMG') {
    previewImage.value = (target as HTMLImageElement).src
    previewVisible.value = true
  }
}

const getSeverityColor = (sevName: string) => {
  const sev = severities.value.find(s => s.name === sevName)
  return sev ? sev.color : 'default'
}

const baseColumns = ref([
  { title: '序号', key: 'index', width: 70, fixed: 'left', customRender: ({ index }: any) => index + 1 },
  { title: '编号', dataIndex: 'defect_num', key: 'defect_num', width: 140, fixed: 'left', resizable: true },
  { title: '缺陷标题', dataIndex: 'title', key: 'title', width: 300, resizable: true, minWidth: 20 },
  { title: '缺陷描述', dataIndex: 'description', key: 'description', width: 500, resizable: true, minWidth: 20 },
  { title: '状态', key: 'status', width: 100, resizable: true, minWidth: 20 },
  { title: '严重级别', key: 'severity', width: 90, resizable: true, minWidth: 20 },
  { title: '当前责任人', key: 'assignee', width: 110, resizable: true, minWidth: 20 },
  { title: '开发人员', key: 'developer', width: 110, resizable: true, minWidth: 20 },
  { title: '测试人员', key: 'tester', width: 110, resizable: true, minWidth: 20 },
  { title: '缺陷模块', key: 'module', width: 130, resizable: true, minWidth: 20 },
  { title: '项目经理', key: 'project_managers', width: 130, resizable: true, minWidth: 20 },
  { title: '产品经理', key: 'product_managers', width: 130, resizable: true, minWidth: 20 },
  { title: '影响版本', dataIndex: ['affected_version', 'version_number'], key: 'affected_version', width: 110, resizable: true, minWidth: 20 },
  { title: '修复版本', dataIndex: ['fix_version', 'version_number'], key: 'fix_version', width: 110, resizable: true, minWidth: 20 },
  { title: '所属项目', dataIndex: ['project', 'name'], key: 'project', width: 130, resizable: true, minWidth: 20 },
  { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 170, resizable: true, minWidth: 20,
    customRender: ({ value }: any) => value ? new Date(value).toLocaleString('zh-CN') : '-' },
])

// 动态合成的可选列池（包含顺序信息）
const orderedAvailableColumns = ref<any[]>([])

// 1. 列宽度持久化逻辑
const COLUMN_WIDTHS_KEY = 'v_defect_column_widths_v1'
const COLUMN_ORDER_KEY = 'v_defect_column_order_v3' // 升级 V3 以应用全新的客户基准顺序
const getStoredWidths = () => {
  const stored = localStorage.getItem(COLUMN_WIDTHS_KEY)
  try {
    return stored ? JSON.parse(stored) : {}
  } catch {
    return {}
  }
}
const columnWidths = ref<Record<string, number>>(getStoredWidths())

// draggable 的专用 v-model，避免由于包含隐藏元素导致 drag 索引计算偏移
const draggableBusinessCols = computed({
  get() {
    return orderedAvailableColumns.value.filter(c => !['index', 'defect_num', 'action'].includes(c.key))
  },
  set(val) {
    // 保持固定列不丢，将新的业务列排序合并进去
    const fixedCols = orderedAvailableColumns.value.filter(c => ['index', 'defect_num', 'action'].includes(c.key))
    orderedAvailableColumns.value = [...fixedCols, ...val]
    onColumnReorder() // 触发持久化保存
  }
})

const allAvailableColumns = ref<any[]>([])

// 构建/更新可选列池
function updateAvailableColumns() {
  const customCols = customFieldConfigs.value.map(cfg => ({
    title: cfg.field_name,
    key: `cf_${cfg.field_key}`,
    dataIndex: ['custom_data', cfg.field_key],
    width: columnWidths.value[`cf_${cfg.field_key}`] || 150,
    ellipsis: false, // 禁用 antd 默认省略，改用自定义 CSS 以支持多行
    resizable: true
  }))
  
  const actionCol = { 
    title: '操作', 
    key: 'action', 
    width: columnWidths.value['action'] || 160, 
    fixed: 'right' 
  }

  const allBaseCols = baseColumns.value.map(col => ({
    ...col,
    width: columnWidths.value[col.key] || col.width,
    ellipsis: false // 禁用 antd 默认单行省略
  }))

  allAvailableColumns.value = [...allBaseCols, ...customCols, actionCol]
}

// 监听配置变化，重新构建列池
// 注意：fetchCustomFields 中也会手动触发，这里仅作为开发调试和基础列变动的兜底
watch([customFieldConfigs, baseColumns], updateAvailableColumns, { immediate: true })

const DEFAULT_COLS = ['index', 'defect_num', 'title', 'description', 'status', 'severity', 'project', 'assignee', 'developer', 'tester', 'action']
const CACHE_KEY = 'defect_list_columns_v3' // 升级 V3 以强制刷新默认勾选

const cachedStr = localStorage.getItem(CACHE_KEY)
let initialCols = DEFAULT_COLS
if (cachedStr && cachedStr !== 'undefined') {
  try {
    initialCols = JSON.parse(cachedStr)
  } catch (e) {
    console.warn('Failed to parse cached columns:', e)
  }
}
const selectedColumnKeys = ref<string[]>(initialCols)

const displayedColumns = computed(() => {
  // 1. 获取左侧固定列（不论 orderedAvailableColumns 怎么排，这两列始终最左）
  const leftFixedKeys = ['index', 'defect_num']
  const leftCols = leftFixedKeys
    .filter(key => selectedColumnKeys.value.includes(key))
    .map(key => allAvailableColumns.value.find(c => c && c.key === key))
    .filter(c => !!c) as any[]

  // 2. 中间业务列：严格遵循 orderedAvailableColumns 的物理排序，只过滤出已勾选的
  const middleCols = orderedAvailableColumns.value
    .filter(col => !['index', 'defect_num', 'action'].includes(col.key))
    .filter(col => selectedColumnKeys.value.includes(col.key))
    
  // 3. 提取操作列
  const actionCol = allAvailableColumns.value.find(c => c.key === 'action')
  
  const finalCols = [...leftCols, ...middleCols]
  
  // 注入避风港填充列
  finalCols.push({
    title: '',
    key: 'filler',
    resizable: false,
    className: 'table-filler-col'
  } as any)

  if (actionCol && selectedColumnKeys.value.includes('action')) {
    finalCols.push(actionCol)
  }
  
  return finalCols
})

function handleResizeColumn(w: number, col: any) {
  if (!col || !col.key) return
  
  // 1. 原地更新对象属性
  col.width = w
  
  // 2. 更新响应式映射表并持久化
  columnWidths.value[col.key] = w
  localStorage.setItem(COLUMN_WIDTHS_KEY, JSON.stringify(columnWidths.value))
}

function toggleColumn(key: string, checked: boolean) {
  if (checked) {
    if (!selectedColumnKeys.value.includes(key)) {
      selectedColumnKeys.value.push(key)
    }
  } else {
    selectedColumnKeys.value = selectedColumnKeys.value.filter(k => k !== key)
  }
  saveColumnConfig()
}

function onColumnReorder() {
  // 1. 提取当前拖拽列表中的全量顺序（包含未选中的，这样能保持它们在弹窗里的位置）
  const masterOrder = orderedAvailableColumns.value.map(c => c.key)
  
  // 2. 保存这个“全局物理顺序”
  localStorage.setItem(COLUMN_ORDER_KEY, JSON.stringify(masterOrder))
  
  // 3. 此处不需要修改 selectedColumnKeys，因为它的职能现在已经转化为“纯勾选集合”
  // 但为了兼容性或简单起见，我们触发一下保存
  saveColumnConfig()
}

function saveColumnConfig() {
  localStorage.setItem(CACHE_KEY, JSON.stringify(selectedColumnKeys.value))
}

function getStateColor(name: string) {
  return states.value.find(s => s.name === name)?.color || '#1890ff'
}

async function fetchProjects() {
  const res = await projectApi.list()
  projects.value = res as any as Project[]
  
  // 无论是否选中项目，都初始化基础元数据（支持全量视图下的筛选）
  fetchStates()
  fetchVersions()
  fetchModules()
  fetchCustomFields()

  fetchDefects()
}

async function fetchUsers() {
  const res = await userApi.list()
  users.value = res
}

async function fetchVersions() {
  const params: any = {}
  if (filters.project_id) {
    params.project_id = filters.project_id
  }
  // 如果没有 project_id，则获取全量版本用于跨项目筛选
  const res = await versionApi.list(params)
  versions.value = res
}

function onProjectFilterChange(val: string) {
  filters.project_id = val
  page.value = 1
  fetchDefects()
}

function handleFilterSearch(newFilters: any) {
  Object.assign(filters, newFilters)
  page.value = 1
  fetchDefects()
}

function handleFilterReset() {
  resetFilters()
}

async function fetchStates() {
  const res = await defectConfigApi.getStates()
  states.value = res as any as DefectState[]
}

async function fetchSeverities() {
  const res = await defectConfigApi.getSeverities()
  severities.value = res as any as DefectSeverity[]
}

async function fetchModules() {
  try {
    const res = await defectConfigApi.getModules()
    modules.value = res as any as DefectModule[]
  } catch (e) {
    console.error('Failed to fetch modules:', e)
  }
}

async function fetchCustomFields() {
  try {
    const res = await defectConfigApi.getFields()
    customFieldConfigs.value = res as any as DefectFieldConfig[]
    
    // 强制先更新一次全量列池，确保 syncOrderedColumns 有数据可刷
    updateAvailableColumns()
    // 初始化排序列表
    syncOrderedColumns()
  } catch (e) {
    console.error('Failed to fetch custom fields:', e)
  }
}

// 同步所有可用列的排序状态（基础列 + 自定义列）
function syncOrderedColumns() {
  const currentPool = [...allAvailableColumns.value]
  
  // 1. 定义基准优先级顺序（用于兜底没有缓存或缓存损坏的情况）
  const BASELINE_ORDER = [
    'index', 'defect_num', 'title', 'description', 'status', 'severity', 'project', 
    'assignee', 'developer', 'tester', 'affected_version_id', 'fix_version_id', 
    'module_id', 'created_at', 'action'
  ]

  // 2. 尝试读取物理顺序缓存
  const storedOrderStr = localStorage.getItem(COLUMN_ORDER_KEY)
  let masterOrder: string[] = []
  
  if (storedOrderStr) {
    try {
      masterOrder = JSON.parse(storedOrderStr) as string[]
    } catch (e) {
      console.warn('Failed to parse column order cache:', e)
    }
  }

  // 3. 核心排序逻辑
  currentPool.sort((a, b) => {
    // 优先使用用户缓存的顺序
    let idxA = masterOrder.indexOf(a.key)
    let idxB = masterOrder.indexOf(b.key)
    
    // 如果缓存中没有（可能是新加的列或未拖拽过），使用基准优先级
    if (idxA === -1) idxA = BASELINE_ORDER.indexOf(a.key)
    if (idxB === -1) idxB = BASELINE_ORDER.indexOf(b.key)
    
    // 万一还是没找到（自定义字段等），排在业务基准列后面
    if (idxA === -1) idxA = 999
    if (idxB === -1) idxB = 999
    
    return idxA - idxB
  })

  orderedAvailableColumns.value = currentPool
  
  // 4. 校验勾选集合的合法性
  const allKeys = currentPool.map(c => c.key)
  selectedColumnKeys.value = selectedColumnKeys.value.filter(k => allKeys.includes(k))
}

async function fetchDefects() {
  loading.value = true
  try {
    const res = await defectApi.list({
      project_id: filters.project_id || undefined,
      status: filters.status,
      severity: filters.severity,
      developer_id: filters.developer_id,
      tester_id: filters.tester_id,
      assignee_id: filters.assignee_id,
      affected_version_id: filters.affected_version_id,
      fix_version_id: filters.fix_version_id,
      module_id: filters.module_id,
      keyword: filters.keyword,
      defect_num: filters.defect_num,
      exclude_closed: filters.exclude_closed || undefined,
      overdue_only: filters.overdue_only || undefined,
      scope: sidebarSelectedKeys.value[0]?.startsWith('custom_') ? 'all' : sidebarSelectedKeys.value[0],
      skip: (page.value - 1) * limit.value,
      limit: limit.value,
      ...Object.fromEntries(Object.entries(filters).filter(([key]) => key.startsWith('cf_')))
    })
    defects.value = res.items as any as Defect[]
    total.value = res.total
    
    // 刷新侧边栏“我的待办”全局未关闭缺陷徽标数量
    fetchTodoCount()
  } catch (e: any) {
    message.error('获取缺陷列表失败: ' + e.message)
  } finally {
    loading.value = false
    // 保存筛选缓存 (排除 project_id，项目 ID 有单独的缓存逻辑)
    const toCache = { ...filters }
    delete toCache.project_id
    localStorage.setItem(FILTER_CACHE_KEY, JSON.stringify(toCache))
  }
}

function onDefectNumChange() {
  if (!filters.defect_num) {
    fetchDefects()
  }
}

function handleSidebarClick() {
  page.value = 1
  sharedViewInfo.value = null
  const activeKey = sidebarSelectedKeys.value[0]
  if (activeKey?.startsWith('custom_')) {
    const id = activeKey.replace('custom_', '')
    const view = customViews.value.find(v => v.id === id)
    if (view && view.filter_query) {
      // 重置所有筛选条件，避免残留
      Object.keys(filters).forEach(k => {
        if (k.startsWith('cf_')) {
          delete (filters as any)[k]
        } else {
          (filters as any)[k] = undefined
        }
      })
      // 填充自定义视图的条件
      Object.assign(filters, {
        status: [],
        severity: [],
        ...view.filter_query
      })
    }
  } else {
    // 切换到常规视图（我的待办、我创建的等），重置过滤条件，避免残留自定义视图的复杂查询
    Object.keys(filters).forEach(k => {
      if (k.startsWith('cf_')) {
        delete (filters as any)[k]
      } else {
        (filters as any)[k] = undefined
      }
    })
    localStorage.removeItem(FILTER_CACHE_KEY)

    // 核心：仅在切换到“所有缺陷”视图时还原项目缓存，其他视图则不筛选项目
    if (activeKey === 'all') {
      const cachedProj = localStorage.getItem(ALL_DEFECTS_PROJECT_CACHE_KEY)
      filters.project_id = cachedProj || undefined
    } else {
      filters.project_id = undefined
    }
  }
  fetchDefects()

  // 切换左侧视图时关闭分屏抽屉，保持 URL 与抽屉状态一致
  if (detailDrawerOpen.value) {
    detailDrawerOpen.value = false
    activeDrawerDefectId.value = ''
  }

  // 仅在自定义视图下同步状态到 URL 查询参数，常规视图（所有缺陷、我的待办等）使用 scope 参数，使 watch 能正确识别并不发生意外覆盖
  if (activeKey?.startsWith('custom_')) {
    const newQuery = {
      view_id: activeKey.replace('custom_', '')
    }
    router.replace({ query: newQuery })
  } else {
    router.replace({ query: { scope: activeKey } })
  }
}

function resetFilters() {
  filters.project_id = undefined
  filters.status = undefined
  filters.severity = undefined
  filters.developer_id = undefined
  filters.tester_id = undefined
  filters.assignee_id = undefined
  filters.affected_version_id = undefined
  filters.fix_version_id = undefined
  filters.keyword = undefined
  filters.defect_num = undefined
  filters.module_id = undefined
  filters.exclude_closed = false
  filters.overdue_only = false
  
  // 清除自定义字段的过滤条件
  Object.keys(filters).forEach(key => {
    if (key.startsWith('cf_')) {
      delete (filters as any)[key]
    }
  })

  localStorage.removeItem(FILTER_CACHE_KEY)
  fetchDefects()
}

// 监听路由 query 变化以支持浏览器前进、后退及外部/跨页面点击时的视图无刷新跳转
watch(
  () => [route.query.view_id, route.query.scope],
  ([newViewId, newScope]) => {
    const activeKey = newViewId ? 'custom_' + newViewId : (newScope ? String(newScope) : 'todo')
    if (sidebarSelectedKeys.value[0] !== activeKey) {
      sidebarSelectedKeys.value = [activeKey]
      if (newViewId) {
        const view = customViews.value.find(v => v.id === newViewId)
        if (view && view.filter_query) {
          // 清空当前条件
          Object.keys(filters).forEach(k => {
            if (k.startsWith('cf_')) {
              delete (filters as any)[k]
            } else {
              (filters as any)[k] = undefined
            }
          })
          // 重新填充自定义视图的条件
          Object.assign(filters, {
            status: [],
            severity: [],
            ...view.filter_query
          })
        }
      } else {
        // 重置为默认过滤条件
        if (activeKey === 'all') {
          const cachedProj = localStorage.getItem(ALL_DEFECTS_PROJECT_CACHE_KEY)
          filters.project_id = cachedProj || undefined
        } else {
          filters.project_id = undefined
        }
        filters.status = undefined
        filters.severity = undefined
        filters.developer_id = undefined
        filters.tester_id = undefined
        filters.affected_version_id = undefined
        filters.fix_version_id = undefined
        filters.keyword = undefined
        filters.defect_num = undefined
        filters.module_id = undefined
        localStorage.removeItem(FILTER_CACHE_KEY)
      }
      fetchDefects()
    }
  }
)

// 监听 route.query.defectId 变化，支持浏览器前进/后退同步分屏抽屉
watch(
  () => route.query.defectId,
  (newDefectId) => {
    const nextId = typeof newDefectId === 'string' ? newDefectId.trim() : ''
    if (nextId) {
      if (activeDrawerDefectId.value !== nextId || !detailDrawerOpen.value) {
        activeDrawerDefectId.value = nextId
        detailDrawerOpen.value = true
      }
    } else if (detailDrawerOpen.value) {
      detailDrawerOpen.value = false
      activeDrawerDefectId.value = ''
    }
  }
)

// 专门监听项目 ID 变化，进行缓存处理以及更新关联的元数据
watch(
  () => filters.project_id,
  (newVal) => {
    const activeKey = sidebarSelectedKeys.value[0]
    if (activeKey === 'all') {
      if (newVal) {
        localStorage.setItem(ALL_DEFECTS_PROJECT_CACHE_KEY, newVal)
      } else {
        localStorage.removeItem(ALL_DEFECTS_PROJECT_CACHE_KEY)
      }
    }
    // 自动刷新关联的项目版本、状态、模块等元数据
    fetchVersions()
    fetchStates()
    fetchModules()
  }
)

async function fetchCustomViews() {
  try {
    const res = await defectApi.getCustomViews()
    customViews.value = res
    refreshViewsClassification()

    // 如果 URL 中当前激活的是自定义视图，且 filters 尚未被 URL filter_query 覆盖填充过，则从数据库加载视图条件
    const activeKey = sidebarSelectedKeys.value[0]
    if (activeKey?.startsWith('custom_') && !route.query.filter_query) {
      const id = activeKey.replace('custom_', '')
      const view = res.find(v => v.id === id)
      if (view && view.filter_query) {
        Object.keys(filters).forEach(k => {
          if (k.startsWith('cf_')) {
            delete (filters as any)[k]
          } else {
            (filters as any)[k] = undefined
          }
        })
        Object.assign(filters, {
          status: [],
          severity: [],
          ...view.filter_query
        })
        fetchDefects()
      }
    }
  } catch (e: any) {
    console.error('获取自定义视图失败', e)
  }
}

async function fetchSharedViewInfo(viewId: string) {
  try {
    const view = await defectApi.getCustomViewDetail(viewId)
    sharedViewInfo.value = view
    
    // 如果 URL 中只传了 view_id，没有传 filter_query，则自动应用该视图的 filter_query
    if (!route.query.filter_query && view.filter_query) {
      Object.keys(filters).forEach(k => {
        if (k.startsWith('cf_')) {
          delete (filters as any)[k]
        } else {
          (filters as any)[k] = undefined
        }
      })
      Object.assign(filters, {
        status: [],
        severity: [],
        ...view.filter_query
      })
      fetchDefects()
    }
  } catch (e) {
    console.error('获取共享视图详情失败:', e)
  }
}

function saveSharedViewAsOwn() {
  if (sharedViewInfo.value) {
    saveViewForm.name = sharedViewInfo.value.name
    saveViewForm.is_public = false
    saveViewModalVisible.value = true
  }
}

function openSaveViewModal() {
  saveViewForm.name = ''
  saveViewForm.is_public = false
  saveViewModalVisible.value = true
}

async function handleSaveView() {
  if (!saveViewForm.name.trim()) {
    message.warning('请输入视图名称')
    return
  }
  const filterQuery = { ...filters }
  try {
    const res = await defectApi.createCustomView({
      name: saveViewForm.name.trim(),
      filter_query: filterQuery,
      is_public: saveViewForm.is_public
    })
    message.success('视图保存成功')
    saveViewModalVisible.value = false
    await fetchCustomViews()
    sidebarSelectedKeys.value = ['custom_' + res.id]
    // 仅同步 URL 地址栏查询参数，不重新加载缺陷数据表格
    router.replace({ query: { view_id: res.id } })
  } catch (e: any) {
    message.error('保存失败: ' + (e.response?.data?.detail || e.message))
  }
}

async function handleUpdateCurrentView() {
  const activeKey = sidebarSelectedKeys.value[0]
  if (!activeKey?.startsWith('custom_')) return
  const id = activeKey.replace('custom_', '')
  const view = customViews.value.find(v => v.id === id)
  if (!view) return
  const filterQuery = { ...filters }
  try {
    await defectApi.updateCustomView(id, {
      name: view.name,
      filter_query: filterQuery,
      is_public: view.is_public
    })
    message.success('视图筛选条件已更新')
    await fetchCustomViews()
  } catch (e: any) {
    // 错误已由全局拦截器处理，无需重复提示
  }
}

function openRenameViewModal(view: UserDefectView) {
  renameViewForm.id = view.id
  renameViewForm.name = view.name
  renameViewModalVisible.value = true
}

async function handleRenameView() {
  if (!renameViewForm.name.trim()) {
    message.warning('请输入视图名称')
    return
  }
  try {
    const view = customViews.value.find(v => v.id === renameViewForm.id)
    if (!view) return
    await defectApi.updateCustomView(renameViewForm.id, {
      name: renameViewForm.name.trim(),
      filter_query: view.filter_query,
      is_public: view.is_public
    })
    message.success('重命名成功')
    renameViewModalVisible.value = false
    await fetchCustomViews()
  } catch (e: any) {
    // 错误已由全局拦截器处理，无需重复提示
  }
}

async function handleTogglePublic(view: UserDefectView) {
  try {
    const newIsPublic = !view.is_public
    await defectApi.updateCustomView(view.id, {
      name: view.name,
      filter_query: view.filter_query,
      is_public: newIsPublic
    })
    message.success(newIsPublic ? '已标记为公共视图，本团队成员皆可见' : '已取消公共，设为私有视图')
    await fetchCustomViews()
  } catch (e: any) {
    // 错误已由全局拦截器处理，无需重复提示
  }
}

function handleSaveViewCopy(view: UserDefectView) {
  saveViewForm.name = `${view.name} (副本)`
  saveViewForm.is_public = false
  // 清空现有的筛选字段，拷贝目标视图的筛选条件
  Object.keys(filters).forEach(k => {
    if (k.startsWith('cf_')) {
      delete (filters as any)[k]
    } else {
      (filters as any)[k] = undefined
    }
  })
  Object.assign(filters, {
    status: [],
    severity: [],
    ...view.filter_query
  })
  saveViewModalVisible.value = true
}

function handleDeleteView(view: UserDefectView) {
  Modal.confirm({
    title: '确认删除视图',
    content: `您确定要删除自定义视图「${view.name}」吗？`,
    okText: '确认',
    cancelText: '取消',
    okType: 'danger',
    onOk: async () => {
      try {
        await defectApi.deleteCustomView(view.id)
        message.success('视图已删除')
        if (sidebarSelectedKeys.value[0] === 'custom_' + view.id) {
          sidebarSelectedKeys.value = ['all']
          await fetchCustomViews()
          resetFilters()
        } else {
          await fetchCustomViews()
        }
      } catch (e: any) {
        // 错误已由全局拦截器处理，无需重复提示
      }
    }
  })
}

function onPageChange(p: number) {
  page.value = p
  fetchDefects()
}

function onPageSizeChange(_current: number, size: number) {
  limit.value = size
  page.value = 1
  fetchDefects()
}

// ============================================================
// v3.1 分屏抽屉、20 条 30s LRU 写穿缓存、高频胶囊、快捷键、批量操作条
// ============================================================
const DETAIL_CACHE_MAX = 20
const DETAIL_CACHE_TTL_MS = 30 * 1000
const detailPrefetchCache = new Map<string, { data: Defect; ts: number }>()
const cacheVersionMap = new Map<string, number>()
const projectVersionsCache = new Map<string, any[]>()

function bumpCacheVersion(id: string): number {
  const next = (cacheVersionMap.get(id) || 0) + 1
  cacheVersionMap.set(id, next)
  return next
}

function getPrefetchCache(id: string): Defect | null {
  const entry = detailPrefetchCache.get(id)
  if (!entry) return null
  if (Date.now() - entry.ts > DETAIL_CACHE_TTL_MS) {
    detailPrefetchCache.delete(id)
    return null
  }
  // LRU 刷新热度
  detailPrefetchCache.delete(id)
  detailPrefetchCache.set(id, entry)
  return entry.data
}

function setPrefetchCache(defect: Defect, expectedVersion?: number) {
  if (!defect?.id) return
  if (expectedVersion !== undefined && (cacheVersionMap.get(defect.id) || 0) !== expectedVersion) {
    // 预取期间该记录已发生写操作或失效，丢弃旧快照避免覆盖新数据
    return
  }
  bumpCacheVersion(defect.id)
  if (detailPrefetchCache.has(defect.id)) {
    detailPrefetchCache.delete(defect.id)
  } else if (detailPrefetchCache.size >= DETAIL_CACHE_MAX) {
    const oldestKey = detailPrefetchCache.keys().next().value
    if (oldestKey) detailPrefetchCache.delete(oldestKey)
  }
  detailPrefetchCache.set(defect.id, { data: defect, ts: Date.now() })
}

function invalidatePrefetchCache(id?: string | null) {
  if (!id) return
  bumpCacheVersion(id)
  detailPrefetchCache.delete(id)
}

async function getCachedProjectVersions(projectId: string): Promise<any[]> {
  if (!projectId) return []
  if (projectVersionsCache.has(projectId)) {
    return projectVersionsCache.get(projectId) || []
  }
  try {
    const res = await versionApi.list({ project_id: projectId } as any)
    const list = Array.isArray(res) ? res : (res as any)?.items || []
    projectVersionsCache.set(projectId, list)
    return list
  } catch {
    return []
  }
}

const sharedLookups = computed<DefectSharedLookups>(() => ({
  states: states.value,
  workflowRules: workflowRules.value,
  severities: severities.value,
  customFields: customFieldConfigs.value,
  users: users.value,
  projects: projects.value,
  modules: modules.value,
  getProjectVersions: getCachedProjectVersions,
}))

const detailDrawerOpen = ref(false)
const activeDrawerDefectId = ref<string>('')
const detailContentRef = ref<InstanceType<typeof DefectDetailContent> | null>(null)
const quickCreateOpen = ref(false)

function syncOpenDrawerIfAffected(ids: string[]) {
  if (!detailDrawerOpen.value || !activeDrawerDefectId.value) return
  if (ids.includes(activeDrawerDefectId.value)) {
    void detailContentRef.value?.refresh()
  }
}

const drawerWidth = computed(() => {
  return `${Math.max(760, Math.round(windowWidth.value * 0.62))}px`
})

const activeDrawerIndex = computed(() =>
  activeDrawerDefectId.value ? defects.value.findIndex((d) => d.id === activeDrawerDefectId.value) : -1
)

const activeDrawerInitialRow = computed<Partial<Defect> | null>(() => {
  if (activeDrawerIndex.value >= 0) return defects.value[activeDrawerIndex.value]
  return null
})

const activeDrawerPrefetched = computed<Defect | null>(() => {
  if (!activeDrawerDefectId.value) return null
  return getPrefetchCache(activeDrawerDefectId.value)
})

function syncDefectIdToUrl(defectId: string | null) {
  const nextQuery: Record<string, any> = { ...route.query }
  if (defectId) {
    nextQuery.defectId = defectId
  } else {
    delete nextQuery.defectId
  }
  void router.replace({ query: nextQuery })
}

function openDetail(record: Defect) {
  if (!record?.id) return
  activeDrawerDefectId.value = record.id
  detailDrawerOpen.value = true
  syncDefectIdToUrl(record.id)
}

function closeDetailDrawer() {
  detailDrawerOpen.value = false
  activeDrawerDefectId.value = ''
  syncDefectIdToUrl(null)
}

function openDefectFullscreen(defectId: string) {
  const found = defects.value.find((d) => d.id === defectId)
  router.push({ name: 'defect-detail', params: { id: found?.defect_num || defectId } })
}

function navigateDrawerBy(delta: number) {
  if (activeDrawerIndex.value < 0) return
  const nextIdx = activeDrawerIndex.value + delta
  if (nextIdx < 0 || nextIdx >= defects.value.length) return
  const nextRow = defects.value[nextIdx]
  if (nextRow) openDetail(nextRow)
}

function prefetchNextDefect(currentId: string) {
  const idx = defects.value.findIndex((d) => d.id === currentId)
  if (idx < 0 || idx + 1 >= defects.value.length) return
  const nextItem = defects.value[idx + 1]
  if (!nextItem?.id || getPrefetchCache(nextItem.id)) return
  const versionBeforeFetch = cacheVersionMap.get(nextItem.id) || 0
  void defectApi
    .get(nextItem.id)
    .then((detail) => setPrefetchCache(detail, versionBeforeFetch))
    .catch(() => {})
}

function handleDrawerDefectLoaded(detail: Defect) {
  setPrefetchCache(detail)
  prefetchNextDefect(detail.id)
}

function handleDrawerDefectUpdated(updated: Defect) {
  setPrefetchCache(updated)
  const idx = defects.value.findIndex((d) => d.id === updated.id)
  if (idx !== -1) {
    defects.value[idx] = {
      ...defects.value[idx],
      ...updated,
      comment_count: updated.comments ? updated.comments.length : (defects.value[idx] as any).comment_count,
    }
    if (viewMode.value === 'kanban') {
      syncKanbanFromDefects()
    }
  }
  fetchTodoCount()
}

function handleDrawerDefectDeleted(deletedId: string) {
  invalidatePrefetchCache(deletedId)
  const idx = defects.value.findIndex((d) => d.id === deletedId)
  if (idx !== -1) {
    defects.value.splice(idx, 1)
    total.value = Math.max(0, total.value - 1)
  }
  selectedDefectIds.value = selectedDefectIds.value.filter((id) => id !== deletedId)
  if (defects.value.length > 0 && idx >= 0) {
    const nextRow = defects.value[Math.min(idx, defects.value.length - 1)]
    if (nextRow) openDetail(nextRow)
    else closeDetailDrawer()
  } else {
    closeDetailDrawer()
  }
  fetchTodoCount()
}

function getTableRowClassName(record: Defect) {
  const classes: string[] = []
  if (record.severity === 'P0') classes.push('defect-row-p0')
  else if (record.severity === 'P1') classes.push('defect-row-p1')
  if (detailDrawerOpen.value && activeDrawerDefectId.value === record.id) {
    classes.push('defect-row-drawer-active')
  }
  return classes.join(' ')
}

function getTableCustomRow(record: Defect) {
  return {
    onClick: (e: MouseEvent) => {
      const target = e?.target as HTMLElement | null
      if (
        target?.closest(
          '.ant-table-selection-column, .ant-checkbox-wrapper, input, button, a, .ant-select, .ant-dropdown-trigger, .ant-popover'
        )
      ) {
        return
      }
      openDetail(record)
    },
    style: { cursor: 'pointer' },
  }
}

function getEast8DateKey(d: Date): string {
  const shifted = new Date(d.getTime() + 8 * 3600 * 1000)
  return shifted.toISOString().slice(0, 10)
}

function getRecordOverdueDays(record: Defect): number {
  if (!record?.due_date) return 0
  const st = states.value.find((s) => s.name === record.status)
  if (st?.is_closed) return 0
  const due = new Date(record.due_date)
  if (Number.isNaN(due.getTime())) return 0
  const dueKey = getEast8DateKey(due)
  const todayKey = getEast8DateKey(new Date())
  if (todayKey <= dueKey) return 0
  return Math.max(
    0,
    Math.round((Date.parse(`${todayKey}T00:00:00Z`) - Date.parse(`${dueKey}T00:00:00Z`)) / (24 * 3600 * 1000))
  )
}

const isHighSeverityActive = computed(() => {
  const arr = Array.isArray(filters.severity) ? filters.severity : []
  return arr.length === 2 && arr.includes('P0') && arr.includes('P1')
})

function toggleExcludeClosed() {
  filters.exclude_closed = !filters.exclude_closed
  page.value = 1
  fetchDefects()
}

function toggleHighSeverity() {
  filters.severity = isHighSeverityActive.value ? [] : ['P0', 'P1']
  page.value = 1
  fetchDefects()
}

function toggleOverdueOnly() {
  filters.overdue_only = !filters.overdue_only
  page.value = 1
  fetchDefects()
}

async function handleDefectNumEnter() {
  const raw = (filters.defect_num || '').trim()
  await fetchDefects()
  if (!raw) return
  const upper = raw.toUpperCase()
  const exact = defects.value.find((d) => (d.defect_num || '').toUpperCase() === upper)
  if (exact) {
    openDetail(exact)
  } else if (defects.value.length === 1 && upper.startsWith('DTS')) {
    openDetail(defects.value[0])
  }
}

async function copyListDefectNum(record: Defect) {
  const txt = record.defect_num || record.id
  try {
    await navigator.clipboard.writeText(txt)
    message.success(`已复制 ${txt}`)
  } catch {
    fallbackCopyText(txt)
  }
}

function handleQuickCreated(created: Defect) {
  setPrefetchCache(created)
  fetchDefects()
}

const batchSubmitting = ref(false)
const batchAssigneePopover = ref(false)
const batchAssigneeIds = ref<string[]>([])

async function submitBatchAssignees() {
  if (!batchAssigneeIds.value.length) {
    message.warning('请选择至少一位责任人')
    return
  }
  await submitBatchField({ assignee_ids: [...batchAssigneeIds.value] }, '批量转派')
  batchAssigneePopover.value = false
  batchAssigneeIds.value = []
}

async function submitBatchField(
  patch: { assignee_ids?: string[]; severity?: string; status?: string },
  label: string
) {
  if (!selectedDefectIds.value.length) return
  if (!userStore.hasPermission('defect:list:edit')) {
    message.warning('您没有批量编辑缺陷的权限')
    return
  }
  const ids = [...selectedDefectIds.value]
  if (ids.length > 50) {
    message.warning(`单次批量操作最多支持 50 条（当前已勾选 ${ids.length} 条），请缩小勾选范围`)
    return
  }
  batchSubmitting.value = true
  try {
    const res = await defectApi.batchUpdate({
      defect_ids: ids,
      ...patch,
      notify: true,
    })
    res.succeeded_ids.forEach((id) => invalidatePrefetchCache(id))
    syncOpenDrawerIfAffected(res.succeeded_ids)
    if (res.failed.length === 0) {
      message.success(`${label}成功（共 ${res.succeeded_ids.length} 条）`)
    } else {
      const failedText = res.failed
        .map((f) => `${f.defect_num || f.id.slice(0, 8)}：${f.reason}`)
        .join('\n')
      Modal.info({
        title: `${label}完成：成功 ${res.succeeded_ids.length} 条，跳过 ${res.failed.length} 条`,
        width: 520,
        content: h(
          'div',
          { style: { whiteSpace: 'pre-line', maxHeight: '300px', overflowY: 'auto', lineHeight: '1.7' } },
          failedText
        ),
      })
    }
    selectedDefectIds.value = []
    await fetchDefects()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || `${label}失败`)
  } finally {
    batchSubmitting.value = false
  }
}

function isEditableTarget(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null
  if (!el) return false
  const tag = el.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true
  if (el.isContentEditable) return true
  if (el.closest?.('[contenteditable="true"], .ql-editor, .ant-modal-root')) return true
  return false
}

function hasVisibleModalOrNestedDrawer(): boolean {
  if (createDrawerVisible.value || editDrawerVisible.value || quickCreateOpen.value || listTransitionModalVisible.value) {
    return true
  }
  const openDrawers = document.querySelectorAll('.ant-drawer-open').length
  if (openDrawers > (detailDrawerOpen.value ? 1 : 0)) {
    return true
  }
  const modalWraps = Array.from(document.querySelectorAll<HTMLElement>('.ant-modal-wrap'))
  return modalWraps.some((el) => {
    const style = window.getComputedStyle(el)
    return style.display !== 'none' && style.visibility !== 'hidden'
  })
}

function handleGlobalKeydown(e: KeyboardEvent) {
  if (e.metaKey || e.ctrlKey || e.altKey) return
  if (isEditableTarget(e.target)) return
  if (hasVisibleModalOrNestedDrawer()) return
  if (e.key === 'Escape') {
    if (detailDrawerOpen.value) {
      closeDetailDrawer()
    }
    return
  }
  const lower = e.key.toLowerCase()
  if (detailDrawerOpen.value && lower === 'j') {
    e.preventDefault()
    navigateDrawerBy(1)
  } else if (detailDrawerOpen.value && lower === 'k') {
    e.preventDefault()
    navigateDrawerBy(-1)
  } else if (lower === 'c' && !detailDrawerOpen.value) {
    if (userStore.hasPermission('defect:list:edit')) {
      e.preventDefault()
      quickCreateOpen.value = true
    }
  }
}

function openCreateModal() {
  copyData.value = null
  createDrawerVisible.value = true
}

function handleCopy(record: Defect) {
  // 继承大部分字段，清空特定字段
  const { 
    id, defect_num, 
    assignee_ids, assignees, 
    attachments, attachment_details,
    root_cause, fix_suggestion, commit_records,
    status, resolved_at,
    fix_version_id, fix_version,
    ...inherited 
  } = record as any
  
  copyData.value = {
    ...inherited,
    status: '新建',
    assignee_ids: [],
    attachments: [],
    root_cause: '',
    fix_suggestion: '',
    commit_records: '',
    fix_version_id: undefined
  } as any
  
  createDrawerVisible.value = true
}

function openEditDrawer(record: Defect) {
  editingDefect.value = record
  editDrawerVisible.value = true
}

async function handleCreateSubmit(formData: any) {
  try {
    await defectApi.create({ ...formData, project_id: formData.project_id || filters.project_id })
    message.success('缺陷创建成功')
    createDrawerVisible.value = false
    fetchDefects()
  } catch (e: any) {
    message.error('创建失败: ' + (e?.response?.data?.detail || e.message))
  }
}

async function handleEditSubmit(formData: any) {
  if (!editingDefect.value) return
  try {
    const editedId = editingDefect.value.id
    await defectApi.update(editedId, formData)
    invalidatePrefetchCache(editedId)
    syncOpenDrawerIfAffected([editedId])
    message.success('更新成功')
    editDrawerVisible.value = false
    fetchDefects()
  } catch (e: any) {
    message.error('更新失败: ' + (e?.response?.data?.detail || e.message))
  }
}

async function deleteDefect(id: string) {
  try {
    await defectApi.delete(id)
    invalidatePrefetchCache(id)
    if (activeDrawerDefectId.value === id) closeDetailDrawer()
    message.success('删除成功')
    fetchDefects()
  } catch (e: any) {
    message.error('删除失败: ' + e.message)
  }
}

async function handleNotify(record: Defect) {
  try {
    await defectApi.notifyAssignee(record.id)
    message.success('通知已发送')
  } catch (e: any) {
    message.error('发送失败: ' + e.message)
  }
}

function goToMetrics() {
  router.push({ name: 'defect-metrics', query: { project_id: filters.project_id as any } })
}

function goToConfig() {
  router.push({ name: 'defect-config', query: { project_id: filters.project_id as any } })
}

function initFromUrlQuery() {
  const activeScope = route.query.scope as string
  const activeViewId = route.query.view_id as string
  const filterQueryStr = route.query.filter_query as string

  // 1. 解析并应用 URL 中的过滤条件
  if (filterQueryStr) {
    try {
      const decodedFilters = JSON.parse(decodeURIComponent(escape(atob(filterQueryStr))))
      Object.keys(filters).forEach(k => {
        if (k.startsWith('cf_')) {
          delete (filters as any)[k]
        } else {
          (filters as any)[k] = undefined
        }
      })
      Object.assign(filters, decodedFilters)
    } catch (e) {
      console.warn('解析 URL 分享的过滤条件失败:', e)
    }
  }

  // 2. 解析当前选中的视图
  if (activeViewId) {
    sidebarSelectedKeys.value = ['custom_' + activeViewId]
    fetchSharedViewInfo(activeViewId)
  } else {
    sharedViewInfo.value = null
    if (activeScope) {
      sidebarSelectedKeys.value = [activeScope]
    } else {
      sidebarSelectedKeys.value = ['todo']
    }
  }

  // 3. 若 URL 带 ?defectId=xxx，自动滑出分屏抽屉
  const urlDefectId = route.query.defectId as string
  if (urlDefectId) {
    activeDrawerDefectId.value = urlDefectId
    detailDrawerOpen.value = true
  }
}

function handleShareView() {
  const activeKey = sidebarSelectedKeys.value[0]
  if (!activeKey?.startsWith('custom_')) {
    message.warning('只能分享自定义视图')
    return
  }
  
  const query: Record<string, string> = {
    view_id: activeKey.replace('custom_', '')
  }
  
  // 生成分享 URL
  const url = new URL(window.location.href)
  url.search = '' // 清除旧的查询参数
  Object.entries(query).forEach(([k, v]) => {
    url.searchParams.set(k, v)
  })
  
  const shareUrl = url.toString()
  
  // 复制到剪贴板
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(shareUrl)
      .then(() => {
        message.success('分享链接已复制到剪贴板，可直接发给团队成员！')
      })
      .catch((err) => {
        console.error('Clipboard copy failed:', err)
        fallbackCopyText(shareUrl)
      })
  } else {
    fallbackCopyText(shareUrl)
  }

  // 同步更新浏览器地址栏
  router.replace({ query })
}

function fallbackCopyText(text: string) {
  const textArea = document.createElement('textarea')
  textArea.value = text
  textArea.style.position = 'fixed'
  textArea.style.left = '-999999px'
  document.body.appendChild(textArea)
  textArea.focus()
  textArea.select()
  try {
    document.execCommand('copy')
    message.success('分享链接已复制到剪贴板，可直接发给团队成员！')
  } catch (err) {
    message.error('复制链接失败，请手动复制浏览器地址栏的链接')
  }
  document.body.removeChild(textArea)
}

onMounted(() => {
  initFromUrlQuery()
  fetchProjects()
  fetchUsers()
  fetchCustomFields()
  fetchSeverities()
  fetchStates()
  fetchWorkflowRules()
  fetchModules()
  fetchUserPreference()
  fetchCustomViews()

  // 监听窗口大小与全局快捷键（J/K/Esc/C）
  window.addEventListener('resize', handleWindowResize)
  window.addEventListener('keydown', handleGlobalKeydown)
  
  // 监听容器大小
  if (tableWrapRef.value) {
    tableResizeObserver = new ResizeObserver(updateTableHeight)
    tableResizeObserver.observe(tableWrapRef.value)
    // 初始计算
    setTimeout(updateTableHeight, 100)
  }
})

onUnmounted(() => {
  window.removeEventListener('resize', handleWindowResize)
  window.removeEventListener('keydown', handleGlobalKeydown)
  tableResizeObserver?.disconnect()
  tableResizeObserver = null
})
</script>

<style scoped>
.defect-layout {
  height: calc(100vh - 84px); /* 减去顶部主导航高度 */
  background: transparent;
}

.defect-sider {
  background: rgba(0, 0, 0, 0.2);
  border-right: 1px solid rgba(255, 255, 255, 0.05);
  transition: all 0.2s;
}

:deep(.ant-layout-sider-children) {
  display: flex;
  flex-direction: column;
  height: 100%;
}

.sider-header {
  padding: 16px;
  display: flex;
  align-items: center;
  gap: 8px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.05);
  margin-bottom: 8px;
  transition: all 0.2s;
}

.sider-header-collapsed {
  justify-content: center;
  padding: 16px 0;
}

.sider-footer {
  width: 100%;
  height: 48px;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  border-top: 1px solid rgba(255, 255, 255, 0.05);
  color: rgba(255, 255, 255, 0.65);
  font-size: 16px;
  transition: all 0.3s;
  flex-shrink: 0;
  background: rgba(0, 0, 0, 0.15);
}

.sider-footer:hover {
  background: rgba(255, 255, 255, 0.05);
  color: #1890ff;
}

.sider-icon {
  font-size: 18px;
  color: #1890ff;
}

.sider-title {
  font-size: 16px;
  font-weight: 600;
  color: #fff;
}

.defect-menu {
  background: transparent !important;
  border-inline-end: none !important;
  flex: 1;
  overflow-y: auto;
  overflow-x: hidden;
}

.defect-menu::-webkit-scrollbar {
  width: 4px;
}
.defect-menu::-webkit-scrollbar-thumb {
  background: rgba(255, 255, 255, 0.15);
  border-radius: 2px;
}
.defect-menu::-webkit-scrollbar-track {
  background: transparent;
}

.custom-views-group-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 24px 8px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.45);
  transition: all 0.3s;
}

.folder-add-btn {
  font-size: 14px;
  color: rgba(255, 255, 255, 0.45);
  cursor: pointer;
  margin-left: auto;
  transition: color 0.3s;
}

.folder-add-btn:hover {
  color: #1890ff;
}

.folder-title-wrapper {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
}

.folder-actions {
  display: none;
  margin-right: 8px;
}

.folder-title-wrapper:hover .folder-actions {
  display: inline-block;
}

.folder-more-btn {
  font-size: 14px;
  color: rgba(255, 255, 255, 0.45);
  cursor: pointer;
}

.folder-more-btn:hover {
  color: #1890ff;
}

.folder-submenu :deep(.ant-menu-sub) {
  background: rgba(0, 0, 0, 0.15) !important;
  border-left: 2.5px solid rgba(255, 255, 255, 0.08) !important;
  margin-left: 12px !important;
  padding-left: 4px !important;
}

.folder-view-menu-item {
  padding-left: 12px !important;
}

.drag-ghost {
  opacity: 0.5;
  background: rgba(24, 144, 255, 0.15) !important;
  border: 1px dashed #1890ff !important;
}

.drag-chosen {
  background: rgba(255, 255, 255, 0.05) !important;
}

.defect-content {
  padding: 0 16px 16px 16px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

.defect-list-page {
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 16px;
  flex: 1;
  min-height: 0;
}

.page-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.page-title {
  margin: 0;
  color: #fff;
  font-size: 18px;
  font-weight: 600;
  display: flex;
  align-items: center;
  gap: 8px;
}

.title-icon {
  color: #f5222d;
}

.filter-bar {
  display: flex;
  gap: 10px;
  align-items: center;
  background: rgba(255, 255, 255, 0.04);
  padding: 12px 16px;
  border-radius: 8px;
}

.table-wrap {
  flex: 1;
  min-height: 0;
  background: rgba(255, 255, 255, 0.02);
  border-radius: 8px;
  display: flex;
  flex-direction: column;
  padding: 0 12px 12px 12px;
}

.advanced-filter-wrap {
  padding: 0 24px;
  background: transparent;
  margin-top: -8px;
  margin-bottom: 12px;
  max-height: 380px; /* 安全限高 */
  overflow-y: auto; /* 过多时内部滚动 */
}
.primary-filter-bar {
  padding: 16px 24px;
  background: rgba(255, 255, 255, 0.02);
  border-bottom: 1px solid rgba(255, 255, 255, 0.05);
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px 16px;
}

.custom-view-actions {
  display: flex !important;
  align-items: center;
  gap: 12px;
  margin-left: auto;
}

@media (max-width: 768px) {
  .custom-view-actions {
    width: 100%;
    justify-content: flex-end;
    border-top: 1px dashed rgba(255, 255, 255, 0.06);
    padding-top: 12px;
    margin-top: 4px;
  }
}

.filter-item {
  display: flex;
  align-items: center;
  gap: 8px;
}

.filter-label {
  color: rgba(255, 255, 255, 0.45);
  font-size: 13px;
  white-space: nowrap;
}

/* Ant Design Table 布局核心控制区 */
:deep(.ant-table-wrapper),
:deep(.ant-spin-nested-loading),
:deep(.ant-spin-container) {
  height: 100%;
}

:deep(.ant-table) {
  flex: 1;
  overflow: hidden;
  table-layout: fixed !important; /* 强制固定布局，保证列宽绝对受控 */
}

:deep(.ant-table-content table),
:deep(.ant-table-header table) {
  table-layout: fixed !important;
  width: 100% !important; /* 恢复 100% 满屏 */
}

/* 保护滚动条占位单元格 (scrollbar) 免受全局内边距污染，避免表头挤压错位 */
:deep(.ant-table-cell:not(.ant-table-cell-scrollbar)) {
  min-width: 0 !important;
  padding: 8px 4px !important;
}

.title-with-badge {
  position: relative;
  display: flex;
  align-items: center;
  padding-left: 4px;
  min-width: 0;
  /* 关键修复：确保在滚动时不会溢出到固定列上方 */
}

.comment-count-badge {
  position: absolute;
  top: -4px;
  left: -2px;
  z-index: 1; /* 降低层级，确保在固定列下方滚动 */
}

.defect-title {
  cursor: pointer;
  color: #40a9ff;
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2; /* 标题最多也显示2行 */
  max-height: 44px;
  line-height: 22px;
  overflow: hidden;
  text-overflow: ellipsis;
  word-break: break-all;
  min-width: 0;
}

.defect-title:hover {
  text-decoration: underline;
}

.defect-title-plain {
  color: #ffffffd9;
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  max-height: 44px;
  line-height: 22px;
  overflow: hidden;
  text-overflow: ellipsis;
  word-break: break-all;
  min-width: 0;
}

.defect-num-link {
  cursor: pointer;
  color: #1890ff;
  font-weight: 500;
  transition: color 0.3s;
}

.defect-num-link:hover {
  color: #40a9ff;
  text-decoration: underline;
}

/* 列配置弹窗样式 */
.column-config-popover :deep(.ant-popover-inner-content) {
  padding: 8px 0;
}

.column-picker-container {
  min-width: 220px;
  max-height: 50vh;
  overflow-y: auto;
  overflow-x: hidden;
  padding-right: 4px;
}

/* 自定义滚动条样式 - 确保在暗色背景下可见 */
.column-picker-container::-webkit-scrollbar {
  width: 6px;
}

.column-picker-container::-webkit-scrollbar-thumb {
  background: rgba(255, 255, 255, 0.2);
  border-radius: 3px;
}

.column-picker-container::-webkit-scrollbar-track {
  background: rgba(255, 255, 255, 0.02);
}

.column-picker-container {
  min-width: 180px;
}

.column-item {
  display: flex;
  align-items: center;
  padding: 8px 16px;
  gap: 10px;
  transition: background 0.3s;
}

.column-item:hover {
  background: rgba(255, 255, 255, 0.05);
}

.drag-handle {
  cursor: grab;
  color: rgba(255, 255, 255, 0.25);
}

/* Ant Design Table Resizable 增强样式 */
:deep(.ant-table-cell-resizable) {
  position: relative;
  overflow: visible !important;
}

:deep(.ant-table-cell-resizable .ant-table-column-resizable) {
  position: absolute;
  right: -4px;
  top: 0;
  bottom: 0;
  width: 8px;
  cursor: col-resize;
  z-index: 10;
  background: transparent;
  transition: background 0.3s;
}

:deep(.ant-table-cell-resizable:hover .ant-table-column-resizable) {
  background: rgba(24, 144, 255, 0.2);
}

:deep(.ant-table-cell-resizable .ant-table-column-resizable::after) {
  content: "";
  position: absolute;
  right: 3px;
  top: 25%;
  bottom: 25%;
  width: 1px;
  background: rgba(255, 255, 255, 0.1);
}

.resize-header-inner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  min-width: 0 !important; /* 关键：允许 flex 容器缩到比内容小 */
}

.resize-header-inner span {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  flex: 1;
  min-width: 0 !important; /* 关键 */
}

/* 隐形避风港列样式 */
:deep(.table-filler-col) {
  padding: 0 !important;
  border-right: none !important;
  background: transparent !important;
  min-width: 0 !important;
}

.column-section {
  display: flex;
  flex-direction: column;
}

.section-title {
  padding: 4px 16px;
  font-size: 11px;
  color: rgba(255, 255, 255, 0.35);
  text-transform: uppercase;
}

.fixed-item {
  background: rgba(24, 144, 255, 0.02);
}

.drag-handle {
  cursor: grab;
  color: rgba(255, 255, 255, 0.25);
}

.empty-text {
  color: rgba(255, 255, 255, 0.25);
}

/* Rich Text Content in Table */
.rich-content {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2; /* 强制显示2行 */
  max-height: 44px;
  line-height: 22px;
  overflow: hidden;
  text-overflow: ellipsis;
  cursor: pointer;
  word-break: break-all;
  white-space: normal; /* 覆盖 pre-wrap 以便 line-clamp 生效 */
  min-width: 0;

  :deep(img) {
    max-width: 60px !important;
    max-height: 40px !important;
    object-fit: cover;
    margin: 2px;
    border-radius: 2px;
    vertical-align: middle;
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

:deep(.clickable-row) {
  cursor: pointer;
}

.defect-num-wrap {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1;
}

.defect-num-wrap span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.attachment-icon-mini {
  color: #1890ff;
  font-size: 14px;
  opacity: 0.8;
}

/* 底部页码区 */
.pagination-footer {
  margin-top: 12px;
  padding: 10px 16px;
  background: rgba(255, 255, 255, 0.03);
  border-radius: 6px;
  display: flex;
  align-items: center;
  justify-content: flex-start;
  gap: 20px;
  flex-wrap: wrap;
}

.total-text {
  color: #8c8c8c;
}

.personal-pref-bar {
  margin-bottom: 12px;
}
.pref-flex {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.pref-label {
  font-weight: 500;
  margin-right: 8px;
}

:deep(.ant-pagination-item) {
  background: rgba(255, 255, 255, 0.05) !important;
  border-color: rgba(255, 255, 255, 0.1) !important;
}

:deep(.ant-pagination-item a) {
  color: rgba(255, 255, 255, 0.45) !important;
}

:deep(.ant-pagination-item-active) {
  background: #1890ff !important;
  border-color: #1890ff !important;
}

:deep(.ant-pagination-item-active a) {
  color: #fff !important;
}

:deep(.ant-pagination-prev .ant-pagination-item-link, .ant-pagination-next .ant-pagination-item-link) {
  background: rgba(255, 255, 255, 0.05) !important;
  border-color: rgba(255, 255, 255, 0.1) !important;
  color: rgba(255, 255, 255, 0.45) !important;
}

:deep(.ant-pagination-disabled .ant-pagination-item-link) {
  color: rgba(255, 255, 255, 0.2) !important;
}

/* =============================================
   第一阶段：行内编辑样式
   ============================================= */

/* 状态 Badge 可点击态 */
.status-badge-clickable {
  cursor: pointer;
  border-radius: 4px;
  padding: 2px 4px;
  transition: background 0.2s;
}
.status-badge-clickable:hover {
  background: rgba(255, 255, 255, 0.08);
}

/* 责任人单元格 */
.assignee-cell {
  min-width: 0;
  width: 100%;
}

.assignee-display-wrap {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  min-width: 0;
  gap: 4px;
}

.assignee-text {
  cursor: pointer;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  text-overflow: ellipsis;
  min-width: 0;
  flex: 1;
  line-height: 20px;
  max-height: 40px;
  white-space: normal;
  word-break: break-all;
}

.personnel-text {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  text-overflow: ellipsis;
  line-height: 20px;
  max-height: 40px;
  white-space: normal;
  word-break: break-all;
}

.assignee-notify-btn {
  flex-shrink: 0;
  padding: 0;
  margin: 0;
  height: auto;
  line-height: 1;
}

/* 有编辑权限时双击提示下划线虚线 */
[title]:not([title=""]) .assignee-text {
  cursor: pointer;
}

/* 自定义字段单元格 */
.custom-field-cell {
  min-width: 0;
  width: 100%;
}
.custom-field-text {
  cursor: default;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  text-overflow: ellipsis;
  min-height: 20px;
  max-height: 40px;
  line-height: 20px;
  white-space: pre-wrap;
  word-break: break-all;
}
.custom-field-text.editable-cell-value {
  cursor: pointer;
  border-bottom: 1px dashed transparent;
  transition: border-color 0.2s;
}
.custom-field-text.editable-cell-value:hover {
  border-bottom-color: rgba(255, 255, 255, 0.4);
}

/* 悬浮预览卡片 Popover 样式 */
:global(.defect-peek-popover .ant-popover-inner) {
  background: #1c2030;
  border: 1px solid rgba(255, 255, 255, 0.1);
  border-radius: 10px;
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.5);
  padding: 0;
}

:global(.defect-peek-popover .ant-popover-inner-content) {
  padding: 0;
}

:global(.defect-peek-popover .ant-popover-arrow) {
  display: none;
}

.peek-card {
  width: 340px;
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.peek-header {
  display: flex;
  align-items: center;
  gap: 8px;
}

.peek-title-text {
  font-size: 14px;
  font-weight: 500;
  color: rgba(255, 255, 255, 0.9);
  line-height: 1.5;
  word-break: break-all;
}

.peek-desc {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
  line-height: 1.6;
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 5;
  overflow: hidden;
  max-height: 120px;
}

.peek-desc :deep(img) {
  max-width: 100%;
  max-height: 80px;
  object-fit: cover;
  border-radius: 4px;
}

.peek-no-desc {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.25);
  font-style: italic;
}

.peek-meta {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
  border-top: 1px solid rgba(255, 255, 255, 0.06);
  padding-top: 8px;
}

.peek-meta strong {
  color: rgba(255, 255, 255, 0.7);
}

.peek-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-top: 1px solid rgba(255, 255, 255, 0.06);
  padding-top: 8px;
  margin-top: -4px;
}

.peek-date {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.3);
}

.peek-num {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.3);
  font-family: 'Courier New', monospace;
  margin-left: auto;
}

/* 最近动态 / 评论分节标题 */
.peek-section-title {
  font-size: 11px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.35);
  text-transform: uppercase;
  letter-spacing: 0.5px;
  padding-top: 6px;
  border-top: 1px solid rgba(255, 255, 255, 0.06);
  margin-top: 2px;
}

/* 流转历史条目 */
.peek-history-item {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
  padding: 2px 0;
}

.peek-history-text {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 评论条目 */
.peek-comment-item {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
  line-height: 1.5;
  padding: 2px 0;
  display: flex;
  gap: 4px;
}

.peek-comment-author {
  color: rgba(64, 169, 255, 0.8);
  font-weight: 500;
  white-space: nowrap;
  flex-shrink: 0;
}

.peek-comment-content {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* =============================================
   第三阶段：看板视图样式
   ============================================= */

.kanban-board {
  display: flex;
  gap: 12px;
  overflow-x: auto;
  overflow-y: hidden;
  height: 100%;
  padding: 4px 2px 12px 2px;
  align-items: flex-start;
}

.kanban-board::-webkit-scrollbar {
  height: 6px;
}
.kanban-board::-webkit-scrollbar-thumb {
  background: rgba(255, 255, 255, 0.15);
  border-radius: 3px;
}

.kanban-column {
  flex-shrink: 0;
  width: 260px;
  display: flex;
  flex-direction: column;
  background: rgba(255, 255, 255, 0.03);
  border: 1px solid rgba(255, 255, 255, 0.06);
  border-radius: 12px;
  overflow: hidden;
  max-height: 100%;
  transition: opacity 0.2s ease, border-color 0.2s ease, background 0.2s ease;
}

/* 拖拽来源列：轻微下沉 */
.kanban-col-source {
  opacity: 0.7;
  border-color: rgba(255, 255, 255, 0.15) !important;
}

/* 可放置目标列：高亮边框 */
.kanban-col-allowed {
  border-color: rgba(82, 196, 26, 0.5) !important;
  background: rgba(82, 196, 26, 0.04) !important;
  box-shadow: 0 0 0 1px rgba(82, 196, 26, 0.2);
}

/* 不可放置列：灰暗 + 禁止 cursor */
.kanban-col-blocked {
  opacity: 0.38;
  filter: grayscale(40%);
  cursor: not-allowed;
}

.kanban-col-blocked .kanban-drag-zone {
  pointer-events: none;
}

/* 禁止流转标签 */
.kanban-col-blocked-tip {
  margin-top: 4px;
  font-size: 10px;
  color: rgba(255, 77, 79, 0.75);
  font-weight: 500;
  letter-spacing: 0.5px;
}

.kanban-col-header {
  padding: 12px 14px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.06);
  background: rgba(255, 255, 255, 0.02);
  flex-shrink: 0;
}

.kanban-col-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
}

.kanban-col-title {
  font-size: 13px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.8);
  flex: 1;
}

.kanban-col-count {
  background: rgba(255, 255, 255, 0.08) !important;
  border-color: transparent !important;
  color: rgba(255, 255, 255, 0.5) !important;
  font-size: 11px !important;
  font-weight: 600;
}

.kanban-cards {
  flex: 1;
  overflow-y: auto;
  padding: 10px 10px;
  /* 移除 flex，交由子元素 drag-zone 控制 */
  min-height: 100px;
  position: relative;
}

.kanban-drag-zone {
  min-height: 100px;
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.kanban-cards::-webkit-scrollbar {
  width: 4px;
}
.kanban-cards::-webkit-scrollbar-thumb {
  background: rgba(255, 255, 255, 0.1);
  border-radius: 2px;
}

.kanban-empty {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  color: rgba(255, 255, 255, 0.3);
  pointer-events: none; /* 让鼠标穿透，不阻挡拖拽 */
}

/* Draggable 占位 Ghost */
:deep(.kanban-ghost) {
  opacity: 0.3;
  background: rgba(24, 144, 255, 0.15);
  border: 2px dashed rgba(24, 144, 255, 0.4);
  border-radius: 8px;
}

/* 强制在收缩状态下依然显示这个超微型数字气泡 */
.todo-icon-wrapper {
  position: relative !important;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.ant-menu-inline-collapsed .todo-menu-item .todo-collapsed-badge {
  display: flex !important;
  opacity: 1 !important;
  visibility: visible !important;
}

/* 展开状态下隐藏收缩气泡 */
.todo-collapsed-badge {
  display: none;
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  right: -24px;
  background: #1890ff;
  color: #fff;
  font-size: 11px;
  font-weight: 600;
  height: 18px;
  min-width: 18px;
  border-radius: 9px;
  align-items: center;
  justify-content: center;
  padding: 0 4px;
  pointer-events: none;
  z-index: 1000;
  line-height: 18px;
}

/* 允许图标区域不裁剪（如 todo badge），但菜单项本身需要 hidden 防止操作按钮溢出 */
:deep(.ant-menu-item-icon) {
  overflow: visible !important;
}
:deep(.ant-menu-item) {
  overflow: hidden;
}
:deep(.ant-menu-submenu-title) {
  overflow: hidden;
}

/* 自定义视图样式 */
.custom-view-menu-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
}
.custom-view-name-wrap {
  flex: 1;
  min-width: 0;
  overflow: hidden;
}
.custom-view-name {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  letter-spacing: -0.2px;
}
.view-actions {
  opacity: 0;
  transition: opacity 0.2s;
  padding-left: 8px;
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
}
:deep(.ant-menu-item:hover) .view-actions {
  opacity: 1;
}
.action-more-btn {
  font-size: 14px;
  color: rgba(255, 255, 255, 0.45);
  cursor: pointer;
  transition: color 0.2s;
}
.action-more-btn:hover {
  color: #1890ff;
}

.draggable-folder-wrapper,
.draggable-menu-item-wrapper {
  display: block;
  outline: none;
}

/* ==================== v3.1 高频筛选胶囊 ==================== */
.quick-filter-capsules {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-left: 4px;
}

.filter-capsule {
  height: 28px;
  padding: 0 11px;
  border-radius: 14px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(255, 255, 255, 0.04);
  color: rgba(255, 255, 255, 0.72);
  font-size: 12px;
  cursor: pointer;
  transition: all 0.15s;
}

.filter-capsule:hover {
  border-color: rgba(24, 144, 255, 0.55);
  color: #fff;
}

.filter-capsule.active {
  border-color: #1890ff;
  background: rgba(24, 144, 255, 0.22);
  color: #69b1ff;
  font-weight: 600;
}

.filter-capsule.capsule-danger.active {
  border-color: #ff4d4f;
  background: rgba(255, 77, 79, 0.2);
  color: #ff7875;
}

/* ==================== v3.1 视觉分层：P0 红色 / P1 橙色高危色条 + 抽屉激活行 ==================== */
:deep(.ant-table-tbody > tr.defect-row-p0 > td:first-child) {
  box-shadow: inset 3px 0 0 #ff4d4f;
}

:deep(.ant-table-tbody > tr.defect-row-p1 > td:first-child) {
  box-shadow: inset 3px 0 0 #fa8c16;
}

:deep(.ant-table-tbody > tr.defect-row-drawer-active > td) {
  background: rgba(24, 144, 255, 0.14) !important;
}

.title-cell-inline {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  cursor: pointer;
}

.list-overdue-badge {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 600;
  color: #ff7875;
  background: rgba(255, 77, 79, 0.14);
  border: 1px solid rgba(255, 77, 79, 0.35);
  padding: 0 6px;
  line-height: 18px;
  border-radius: 4px;
}

/* ==================== v3.1 底部悬浮批量操作条 ==================== */
.floating-batch-bar {
  position: fixed;
  left: 50%;
  bottom: 22px;
  transform: translateX(-50%);
  z-index: 950;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 16px;
  border-radius: 28px;
  background: rgba(24, 26, 32, 0.96);
  border: 1px solid rgba(24, 144, 255, 0.45);
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.55);
  backdrop-filter: blur(8px);
}

.batch-count-label {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.85);
}

.batch-count-label strong {
  color: #40a9ff;
}

.batch-action-btn {
  color: rgba(255, 255, 255, 0.88);
  font-size: 12.5px;
}

.batch-action-btn:hover {
  color: #40a9ff;
  background: rgba(24, 144, 255, 0.12);
}

.batch-cancel-btn {
  color: rgba(255, 255, 255, 0.5);
  font-size: 12px;
}

.batch-bar-slide-enter-active,
.batch-bar-slide-leave-active {
  transition: all 0.2s ease;
}

.batch-bar-slide-enter-from,
.batch-bar-slide-leave-to {
  opacity: 0;
  transform: translate(-50%, 16px);
}
</style>

