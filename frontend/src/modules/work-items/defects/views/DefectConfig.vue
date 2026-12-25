<template>
  <div class="defect-config-page">
    <div class="page-header">
      <h2 class="page-title"><SettingOutlined /> 缺陷配置管理</h2>
    </div>

    <a-tabs v-model:active-key="activeTab">
      <!-- 严重程度 P0-P3 -->
      <a-tab-pane key="severities" tab="严重程度">
        <div class="tab-header">
          <span class="tab-desc">定义缺陷的严重级别及其 DI 计算权重（如 P0=5, P1=2）</span>
          <a-space>
            <a-button @click="initDefaultSeverities">一键初始化严重程度</a-button>
            <a-button type="primary" @click="openSeverityModal()"><PlusOutlined /> 新增级别</a-button>
          </a-space>
        </div>
        <a-table :columns="severityColumns" :data-source="severities" :loading="loadingSeverities" :pagination="false" row-key="id" :scroll="{ x: 'max-content' }">
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'color'">
              <a-tag :color="record.color">{{ record.color }}</a-tag>
            </template>
            <template v-if="column.key === 'action'">
              <a-space>
                <a-button type="link" @click="openSeverityModal(record)">编辑</a-button>
                <a-popconfirm title="确定删除？" @confirm="deleteSeverity(record.id)">
                  <a-button type="link" danger>删除</a-button>
                </a-popconfirm>
              </a-space>
            </template>
          </template>
        </a-table>
      </a-tab-pane>

      <!-- 状态字典 -->
      <a-tab-pane key="states" tab="状态字典">
        <div class="tab-header">
          <span class="tab-desc">定义缺陷的生命周期状态</span>
          <a-space>
            <a-button @click="initDefaultStates">一键初始化默认状态</a-button>
            <a-button type="primary" @click="openStateModal()"><PlusOutlined /> 新增状态</a-button>
          </a-space>
        </div>
        <a-table :columns="stateColumns" :data-source="states" :loading="loadingStates" :pagination="false" row-key="id" :scroll="{ x: 'max-content' }">
          <template #bodyCell="{ column, record, index }">
            <template v-if="column.key === 'color'">
              <a-badge :color="record.color" :text="record.color" />
            </template>
            <template v-if="column.key === 'include_in_di'">
              <a-tag :color="record.include_in_di ? 'purple' : 'default'">
                {{ record.include_in_di ? '是' : '否' }}
              </a-tag>
            </template>
            <template v-if="column.key === 'responsible_role'">
              <a-tag v-if="record.responsible_role" color="blue">
                {{ {
                  tester: '测试人员',
                  developer: '开发人员',
                  reporter: '报告人',
                  project_manager: '项目经理',
                  product_manager: '产品经理'
                }[record.responsible_role as string] || record.responsible_role }}
              </a-tag>
              <span v-else color="#8c8c8c">-</span>
            </template>
            <template v-if="column.key === 'flags'">
              <a-tag v-if="record.is_default" color="green">初始状态</a-tag>
              <a-tag v-if="record.is_unsolved" color="orange">未解决</a-tag>
              <a-tag v-if="record.is_closed" color="gray">终态</a-tag>
            </template>
            <template v-if="column.key === 'action'">
              <a-space>
                <a-button type="link" style="padding: 0 4px" :disabled="index === 0" @click="moveStateUp(index)">
                  <ArrowUpOutlined />
                </a-button>
                <a-button type="link" style="padding: 0 4px" :disabled="index === states.length - 1" @click="moveStateDown(index)">
                  <ArrowDownOutlined />
                </a-button>
                <a-button type="link" @click="openStateModal(record)">编辑</a-button>
                <a-popconfirm title="确定删除？" @confirm="deleteState(record.id)">
                  <a-button type="link" danger>删除</a-button>
                </a-popconfirm>
              </a-space>
            </template>
          </template>
        </a-table>
      </a-tab-pane>

      <!-- 工作流规则 -->
      <a-tab-pane key="workflow" tab="工作流规则">
        <div class="tab-header">
          <span class="tab-desc">🌟 防扯皮核心：配置各状态流转的权限规则</span>
          <a-button type="primary" @click="openWorkflowModal()"><PlusOutlined /> 新增规则</a-button>
        </div>
        <a-table :columns="workflowColumns" :data-source="workflowRules" :loading="loadingRules" :pagination="false" row-key="id" :scroll="{ x: 'max-content' }">
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'flow'">
              <a-tag>{{ record.from_state }}</a-tag>
              <span style="margin: 0 6px; color: #8c8c8c">→</span>
              <a-tag color="blue">{{ record.to_state }}</a-tag>
            </template>
            <template v-if="column.key === 'allowed_group_codes'">
              <a-tag v-for="code in record.allowed_group_codes" :key="code" color="purple">{{ code }}</a-tag>
            </template>
            <template v-if="column.key === 'action'">
              <a-space>
                <a-button type="link" @click="openWorkflowModal(record)">编辑</a-button>
                <a-popconfirm title="确定删除？" @confirm="deleteWorkflowRule(record.id)">
                  <a-button type="link" danger>删除</a-button>
                </a-popconfirm>
              </a-space>
            </template>
          </template>
        </a-table>
      </a-tab-pane>

      <!-- 缺陷模块 -->
      <a-tab-pane key="modules" tab="缺陷模块">
        <div class="tab-header">
          <span class="tab-desc">维护可选的功能模块，用于缺陷分类与度量统计</span>
          <a-button type="primary" @click="openModuleModal()"><PlusOutlined /> 新增模块</a-button>
        </div>
        <a-table :columns="moduleColumns" :data-source="modules" :loading="loadingModules" :pagination="false" row-key="id" :scroll="{ x: 'max-content' }">
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'action'">
              <a-space>
                <a-button type="link" @click="openModuleModal(record)">编辑</a-button>
                <a-popconfirm title="确定删除？" @confirm="deleteModule(record.id)">
                  <a-button type="link" danger>删除</a-button>
                </a-popconfirm>
              </a-space>
            </template>
          </template>
        </a-table>
      </a-tab-pane>

      <!-- 自定义字段 -->
      <a-tab-pane key="fields" tab="自定义字段">
        <div class="tab-header">
          <span class="tab-desc">为缺陷表单扩展业务特定字段（如重现概率、手机型号等）</span>
          <a-button type="primary" @click="openFieldModal()"><PlusOutlined /> 新增字段</a-button>
        </div>
        <a-table :columns="fieldColumns" :data-source="fields" :loading="loadingFields" :pagination="false" row-key="id" :scroll="{ x: 'max-content' }">
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'field_type'">
              <a-tag>{{ fieldTypeLabel[record.field_type] }}</a-tag>
            </template>
            <template v-if="column.key === 'options'">
              <span v-if="record.options?.length">{{ record.options.join(' / ') }}</span>
              <span v-else>-</span>
            </template>
            <template v-if="column.key === 'is_filterable'">
              <a-tag v-if="record.is_filterable" color="green">支持筛选</a-tag>
              <span v-else>-</span>
            </template>
            <template v-if="column.key === 'action'">
              <a-space>
                <a-button type="link" @click="openFieldModal(record)">编辑</a-button>
                <a-popconfirm title="确定删除？" @confirm="deleteField(record.id)">
                  <a-button type="link" danger>删除</a-button>
                </a-popconfirm>
              </a-space>
            </template>
          </template>
        </a-table>
      </a-tab-pane>

      <!-- 描述模板 -->
      <a-tab-pane key="templates" tab="描述模板">
        <div class="tab-header">
          <span class="tab-desc">为缺陷描述预置 Markdown 模板，规范填写格式</span>
          <a-button type="primary" @click="openTemplateModal()"><PlusOutlined /> 新增模板</a-button>
        </div>
        <a-row :gutter="16">
          <a-col :span="8" v-for="t in templates" :key="t.id">
            <a-card class="template-card" :title="t.name">
              <template #extra>
                <a-space>
                  <a-tag v-if="t.is_default" color="green">默认</a-tag>
                  <a-button type="link" @click="openTemplateModal(t)">编辑</a-button>
                  <a-popconfirm title="确定删除此模板？" @confirm="deleteTemplate(t.id)">
                    <a-button type="link" danger>删除</a-button>
                  </a-popconfirm>
                </a-space>
              </template>
              <pre class="template-preview">{{ t.content.slice(0, 100) }}{{ t.content.length > 100 ? '...' : '' }}</pre>
            </a-card>
          </a-col>
        </a-row>
      </a-tab-pane>

      <!-- 附件管理（仅管理员）-->
      <a-tab-pane v-if="isAdmin" key="attachments" tab="📦 附件管理">
        <div class="tab-header">
          <span class="tab-desc">管理缺陷附件存储空间，支持按时间段一键清理历史附件</span>
          <a-button @click="fetchAttachmentStats" :loading="loadingStats"><SyncOutlined /> 刷新</a-button>
        </div>

        <!-- 存储概览卡片 -->
        <a-row :gutter="16" class="stats-row" v-if="attachmentStats">
          <a-col :span="8">
            <a-card class="stat-card">
              <a-statistic
                title="总占用空间"
                :value="formatSize(attachmentStats.total_size)"
                :value-style="{ color: attachmentStats.total_size > 1024 * 1024 * 1024 ? '#ff4d4f' : '#40a9ff' }"
              />
            </a-card>
          </a-col>
          <a-col :span="8">
            <a-card class="stat-card">
              <a-statistic title="附件总数" :value="attachmentStats.total_files" suffix="个" />
            </a-card>
          </a-col>
          <a-col :span="8">
            <a-card class="stat-card">
              <a-statistic title="月份目录数" :value="attachmentStats.months.length" suffix="个月" />
            </a-card>
          </a-col>
        </a-row>

        <!-- 月份分布表格 -->
        <a-table
          v-if="attachmentStats"
          :columns="monthColumns"
          :data-source="attachmentStats.months"
          :pagination="false"
          row-key="month"
          style="margin-top: 16px; margin-bottom: 16px;"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'size'">
              {{ formatSize(record.size) }}
            </template>
          </template>
        </a-table>

        <!-- 一键清理操作 -->
        <a-divider>⚠️ 清理历史附件（不可恢复）</a-divider>
        <a-space size="large" class="cleanup-actions">
          <a-popconfirm
            title="确定清除 3 个月前的所有附件？此操作不可恢复！"
            @confirm="doCleanup(3)"
            ok-text="确定清除"
            cancel-text="取消"
            ok-type="danger"
          >
            <a-button danger :loading="cleaningUp">清除 3 个月前</a-button>
          </a-popconfirm>
          <a-popconfirm
            title="确定清除 6 个月前的所有附件？此操作不可恢复！"
            @confirm="doCleanup(6)"
            ok-text="确定清除"
            cancel-text="取消"
            ok-type="danger"
          >
            <a-button danger :loading="cleaningUp">清除 6 个月前</a-button>
          </a-popconfirm>
          <a-popconfirm
            title="确定清除 9 个月前的所有附件？此操作不可恢复！"
            @confirm="doCleanup(9)"
            ok-text="确定清除"
            cancel-text="取消"
            ok-type="danger"
          >
            <a-button danger :loading="cleaningUp">清除 9 个月前</a-button>
          </a-popconfirm>

          <a-popconfirm
            title="🚨 危险操作：确定清除【所有】附件？此操作将永久删除文件夹中所有文件且无法恢复！"
            @confirm="doCleanup(0)"
            ok-text="确定，全部清除"
            cancel-text="取消"
            ok-type="danger"
          >
            <a-button type="primary" danger :loading="cleaningUp">一键清除所有</a-button>
          </a-popconfirm>
        </a-space>

        <!-- 清理结果提示 -->
        <a-alert
          v-if="cleanupResult"
          type="success"
          show-icon
          style="margin-top: 16px;"
          :message="`清理完成：删除 ${cleanupResult.deleted_files} 个文件，释放 ${formatSize(cleanupResult.freed_size)}`"
          :description="cleanupResult.deleted_months.length ? `已清理月份：${cleanupResult.deleted_months.join(', ')}` : '没有符合条件的文件'"
        />
      </a-tab-pane>
      <!-- 通知配置 -->
      <a-tab-pane key="notifications" tab="通知配置">
        <div class="tab-header">
          <span class="tab-desc">配置缺陷生命周期中的消息通知模版（飞书 Webhook）</span>
          <a-alert type="info" message="变量说明" show-icon>
            <template #description>
              <span v-pre>支持变量：<code>{{编号}}</code>, <code>{{标题}}</code>, <code>{{状态}}</code>, <code>{{等级}}</code>, <code>{{创建人}}</code>, <code>{{详情链接}}</code>, <code>{{当前责任人}}</code> (@提醒)</span>
            </template>
          </a-alert>
        </div>

        <!-- 全局链接基准地址配置 -->
        <a-card title="🌐 全局链接基准地址" style="width: 100%; margin-bottom: 16px; background: rgba(255,255,255,0.02); border-color: rgba(255,255,255,0.06)">
          <div style="display: flex; align-items: center; gap: 12px; flex-wrap: wrap;">
            <span style="color: rgba(255,255,255,0.85); font-size: 14px; font-weight: 500;">公共链接基准地址:</span>
            <a-input 
              v-model:value="globalFrontendUrl" 
              placeholder="例如: http://172.27.100.1:8898 (留空则默认读取系统后端环境变量配置)" 
              style="width: 400px;"
              allow-clear
              @change="syncGlobalUrlToConfigs"
            />
            <a-button type="primary" @click="saveGlobalUrlToAll" :loading="savingGlobalUrl">应用并保存</a-button>
            <span style="color: #8c8c8c; font-size: 13px;">配置后，所有通知消息卡片中的详情链接都将基于此基准地址生成。</span>
          </div>
        </a-card>
        
        <a-list :data-source="notificationEventList" :loading="loadingNotifications">
          <template #renderItem="{ item }">
            <a-list-item>
              <a-card :title="item.label" style="width: 100%; background: rgba(255,255,255,0.02)">
                <template #extra>
                  <a-space>
                     <span>启用状态: </span>
                    <a-switch 
                      v-model:checked="notificationConfigs[item.value].enabled" 
                      @change="saveNotificationConfig(item.value)"
                    />
                  </a-space>
                </template>
                <a-form layout="vertical">
                  <a-form-item label="消息模版 (Markdown/Text)">
                    <a-textarea 
                      v-model:value="notificationConfigs[item.value].template_content" 
                      :rows="4" 
                      placeholder="输入通知内容..."
                    />
                  </a-form-item>
                  <a-form-item label="额外配置">
                    <a-space size="large" direction="vertical" style="width: 100%; align-items: flex-start;">
                      <a-space size="large">
                        <template v-if="item.value === 'todo_reminder'">
                          <span>定时发送时间: </span>
                          <a-time-picker 
                            v-model:value="notificationConfigs[item.value].extra_config.time" 
                            format="HH:mm" 
                            value-format="HH:mm"
                            :clearable="false"
                          />
                        </template>
                        <span>消息格式: </span>
                        <a-radio-group v-model:value="notificationConfigs[item.value].extra_config.msg_format">
                          <a-radio value="text">富文本 (默认)</a-radio>
                          <a-radio value="interactive">交互卡片 (实验性)</a-radio>
                        </a-radio-group>
                      </a-space>
                    </a-space>
                  </a-form-item>
                  <a-button type="primary" size="small" @click="saveNotificationConfig(item.value)">保存配置</a-button>
                </a-form>
              </a-card>
            </a-list-item>
          </template>
        </a-list>
      </a-tab-pane>
    </a-tabs>

    <!-- 严重程度编辑弹窗 -->
    <a-modal v-model:open="severityModalVisible" :title="editingSeverity ? '编辑级别' : '新增级别'" @ok="saveSeverity">
      <a-form :model="severityForm" layout="vertical">
        <a-form-item label="级别名称"><a-input v-model:value="severityForm.name" placeholder="如 P0, P1" /></a-form-item>
        <a-form-item label="计算权重 (DI 系数)">
          <a-input-number v-model:value="severityForm.weight" :min="0" :step="0.1" style="width: 100%" />
        </a-form-item>
        <a-form-item label="显示颜色"><a-input v-model:value="severityForm.color" placeholder="red, orange, blue, #hex..." /></a-form-item>
        <a-form-item label="排序"><a-input-number v-model:value="severityForm.sort_order" :min="0" style="width: 100%" /></a-form-item>
      </a-form>
    </a-modal>

    <!-- 状态编辑弹窗 -->
    <a-modal v-model:open="stateModalVisible" :title="editingState ? '编辑状态' : '新增状态'" @ok="saveState">
      <a-form :model="stateForm" layout="vertical">
        <a-form-item label="状态名称"><a-input v-model:value="stateForm.name" /></a-form-item>
        <a-form-item label="颜色"><a-input v-model:value="stateForm.color" /></a-form-item>
        <a-form-item label="对应责任角色的 ID (自动化流转用)">
          <a-select v-model:value="stateForm.responsible_role" placeholder="选择转派角色" allow-clear>
            <a-select-option value="tester">测试人员 (Tester)</a-select-option>
            <a-select-option value="developer">开发人员 (Developer)</a-select-option>
            <a-select-option value="reporter">报告人 (Reporter)</a-select-option>
            <a-select-option value="project_manager">项目经理 (Project Manager)</a-select-option>
            <a-select-option value="product_manager">产品经理 (Product Manager)</a-select-option>
          </a-select>
          <div style="color: #8c8c8c; font-size: 12px; margin-top: 4px;">选中后，缺陷流转到此状态时，当前责任人会自动变为单据中对应的该角色人员。</div>
        </a-form-item>
        <a-form-item>
          <a-checkbox v-model:checked="stateForm.include_in_di">纳入 DI 度量统计</a-checkbox>
          <div style="color: #8c8c8c; font-size: 12px; margin-top: 4px;">勾选后，处于该状态下的缺陷将计入项目的 DI 值。</div>
        </a-form-item>
        <a-form-item>
          <a-checkbox v-model:checked="stateForm.is_default">设为初始状态</a-checkbox>
        </a-form-item>
        <a-form-item>
          <a-checkbox v-model:checked="stateForm.is_unsolved">设为活跃/未解决状态</a-checkbox>
          <div style="color: #8c8c8c; font-size: 12px; margin-top: 4px;">勾选后，处于该状态下的缺陷将计入度量报告中的「未解决问题」分类。</div>
        </a-form-item>
        <a-form-item>
          <a-checkbox v-model:checked="stateForm.is_closed">设为终态（已关闭）</a-checkbox>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 工作流规则弹窗 -->
    <a-modal v-model:open="workflowModalVisible" :title="editingRule ? '编辑规则' : '新增规则'" @ok="saveWorkflowRule">
      <a-form :model="workflowForm" layout="vertical">
        <a-form-item label="原状态">
          <a-select v-model:value="workflowForm.from_state">
            <a-select-option v-for="s in states" :key="s.name" :value="s.name">{{ s.name }}</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="目标状态">
          <a-select v-model:value="workflowForm.to_state">
            <a-select-option v-for="s in states" :key="s.name" :value="s.name">{{ s.name }}</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="允许执行的角色组">
          <a-select v-model:value="workflowForm.allowed_group_codes" mode="tags" placeholder="如 QA, DEV, ADMIN">
            <a-select-option value="DEV">DEV</a-select-option>
            <a-select-option value="QA">QA</a-select-option>
            <a-select-option value="BA">BA</a-select-option>
            <a-select-option value="PM">PM</a-select-option>
            <a-select-option value="ADMIN">ADMIN</a-select-option>
          </a-select>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 模块弹窗 -->
    <a-modal v-model:open="moduleModalVisible" :title="editingModule ? '编辑模块' : '新增模块'" @ok="saveModule">
      <a-form :model="moduleForm" layout="vertical">
        <a-form-item label="模块名称"><a-input v-model:value="moduleForm.name" /></a-form-item>
        <a-form-item label="父级模块">
          <a-tree-select
            :key="treeModules.length"
            v-model:value="moduleForm.parent_id"
            :tree-data="treeModules"
            placeholder="如果不选则为根模块"
            style="width: 100%"
            allow-clear
            show-search
            tree-node-filter-prop="title"
            tree-default-expand-all
          />
        </a-form-item>
        <a-form-item label="排序"><a-input-number v-model:value="moduleForm.sort_order" style="width: 100%" /></a-form-item>
      </a-form>
    </a-modal>

    <!-- 字段弹窗 -->
    <a-modal v-model:open="fieldModalVisible" :title="editingField ? '编辑字段' : '新增字段'" @ok="saveField">
      <a-form :model="fieldForm" layout="vertical">
        <a-form-item label="字段标识符（英文）"><a-input v-model:value="fieldForm.field_key" /></a-form-item>
        <a-form-item label="字段显示名称"><a-input v-model:value="fieldForm.field_name" /></a-form-item>
        <a-form-item label="字段类型">
          <a-select v-model:value="fieldForm.field_type">
            <a-select-option value="input">单行文本</a-select-option>
            <a-select-option value="textarea">多行文本</a-select-option>
            <a-select-option value="select">单选</a-select-option>
            <a-select-option value="multi_select">多选</a-select-option>
            <a-select-option value="date">日期</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="选项值（逗号分隔）" v-if="['select', 'multi_select'].includes(fieldForm.field_type)">
          <a-input v-model:value="fieldOptionsStr" placeholder="必现,偶现,随机" />
        </a-form-item>
        <a-form-item>
          <a-space>
            <a-checkbox v-model:checked="fieldForm.is_required">必填</a-checkbox>
            <a-checkbox v-model:checked="fieldForm.is_filterable">支持高级筛选</a-checkbox>
          </a-space>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 模板弹窗 -->
    <a-modal v-model:open="templateModalVisible" :title="editingTemplate ? '编辑模板' : '新增模板'" @ok="saveTemplate" width="700">
      <a-form :model="templateForm" layout="vertical">
        <a-form-item label="模板名称"><a-input v-model:value="templateForm.name" /></a-form-item>
        <a-form-item label="模板内容 (Markdown)">
          <a-textarea v-model:value="templateForm.content" :rows="12" />
        </a-form-item>
        <a-form-item>
          <a-checkbox v-model:checked="templateForm.is_default">设为默认模板</a-checkbox>
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, computed } from 'vue'
import { message } from 'ant-design-vue'
import { SettingOutlined, PlusOutlined, SyncOutlined, ArrowUpOutlined, ArrowDownOutlined } from '@ant-design/icons-vue'
import { defectConfigApi, defectApi, type DefectState, type DefectSeverity, type DefectWorkflowRule, type DefectModule, type DefectFieldConfig, type DefectTemplate } from '../api/defectApi'
import { useUserStore } from '@/stores/user'

const userStore = useUserStore()

const activeTab = ref('severities')

// 是否管理员 (改为受权限控制，保持变量名兼容)
const isAdmin = computed(() => userStore.hasPermission('defect:config:view'))

// --- Severities ---
const severities = ref<DefectSeverity[]>([])
const loadingSeverities = ref(false)
const severityModalVisible = ref(false)
const editingSeverity = ref<DefectSeverity | null>(null)
const severityForm = ref({ name: '', weight: 0, color: 'blue', sort_order: 0 })

const severityColumns = [
  { title: '级别名称', dataIndex: 'name', key: 'name', minWidth: 150, ellipsis: true },
  { title: 'DI 权重系数', dataIndex: 'weight', key: 'weight', width: 120 },
  { title: '显示颜色', key: 'color', width: 100 },
  { title: '排序', dataIndex: 'sort_order', key: 'sort_order', width: 80 },
  { title: '操作', key: 'action', width: 140, fixed: 'right', align: 'center' },
]

async function fetchSeverities() {
  loadingSeverities.value = true
  try {
    const res = await defectConfigApi.getSeverities()
    severities.value = res as any as DefectSeverity[]
  } finally {
    loadingSeverities.value = false
  }
}

function openSeverityModal(s?: DefectSeverity) {
  editingSeverity.value = s || null
  severityForm.value = s ? { ...s } : { name: '', weight: 1.0, color: 'blue', sort_order: 0 }
  severityModalVisible.value = true
}

async function saveSeverity() {
  try {
    if (editingSeverity.value) {
      await defectConfigApi.updateSeverity(editingSeverity.value.id, severityForm.value)
    } else {
      await defectConfigApi.createSeverity({ ...severityForm.value })
    }
    message.success('保存成功')
    severityModalVisible.value = false
    fetchSeverities()
  } catch (e: any) { console.error(e) }
}

async function deleteSeverity(id: string) {
  await defectConfigApi.deleteSeverity(id)
  message.success('删除成功')
  fetchSeverities()
}

async function initDefaultSeverities() {
  await defectConfigApi.initDefaultSeverities()
  message.success('默认严重程度初始化完成')
  fetchSeverities()
}

// --- States ---
const states = ref<DefectState[]>([])
const loadingStates = ref(false)
const stateModalVisible = ref(false)
const editingState = ref<DefectState | null>(null)
const stateForm = ref({ name: '', color: '#1890ff', is_default: false, is_closed: false, is_unsolved: false, include_in_di: true, responsible_role: undefined as string | undefined, sort_order: 0 })

const stateColumns = [
  { title: '状态名', dataIndex: 'name', key: 'name', minWidth: 150, ellipsis: true },
  { title: '颜色', key: 'color', width: 100 },
  { title: '责任角色', dataIndex: 'responsible_role', key: 'responsible_role', width: 120 },
  { title: '计入 DI', key: 'include_in_di', width: 100 },
  { title: '标记', key: 'flags', width: 150 },
  { title: '操作', key: 'action', width: 140, fixed: 'right', align: 'center' },
]

async function fetchStates() {
  loadingStates.value = true
  const res = await defectConfigApi.getStates()
  states.value = res as any as DefectState[]
  loadingStates.value = false
}

async function moveStateUp(index: number) {
  if (index === 0) return
  const newStates = [...states.value]
  const temp = newStates[index - 1]
  newStates[index - 1] = newStates[index]
  newStates[index] = temp
  await saveStatesOrder(newStates)
}

async function moveStateDown(index: number) {
  if (index === states.value.length - 1) return
  const newStates = [...states.value]
  const temp = newStates[index + 1]
  newStates[index + 1] = newStates[index]
  newStates[index] = temp
  await saveStatesOrder(newStates)
}

async function saveStatesOrder(newStates: DefectState[]) {
  // 乐观更新 UI
  states.value = newStates
  const ids = newStates.map(s => s.id)
  try {
    await defectConfigApi.reorderStates(ids)
    message.success('状态排序已更新')
  } catch (e: any) {
    message.error('排序失败')
    await fetchStates()
  }
}

function openStateModal(s?: DefectState) {
  editingState.value = s || null
  if (s) {
    stateForm.value = {
      name: s.name,
      color: s.color,
      is_default: s.is_default,
      is_closed: s.is_closed,
      is_unsolved: s.is_unsolved,
      include_in_di: s.include_in_di,
      responsible_role: s.responsible_role,
      sort_order: s.sort_order
    }
  } else {
    stateForm.value = { 
      name: '', 
      color: '#1890ff', 
      is_default: false, 
      is_closed: false, 
      is_unsolved: false, 
      include_in_di: true, 
      responsible_role: undefined, 
      sort_order: 0 
    }
  }
  stateModalVisible.value = true
}

async function saveState() {
  try {
    if (editingState.value) {
      const res = await defectConfigApi.updateState(editingState.value.id, stateForm.value)
      // Local update to maintain order
      const idx = states.value.findIndex(s => s.id === editingState.value!.id)
      if (idx !== -1) {
        states.value[idx] = res as any as DefectState
      }
    } else {
      await defectConfigApi.createState({ ...stateForm.value })
      fetchStates() // New item, re-fetch is fine
    }
    message.success('保存成功')
    stateModalVisible.value = false
  } catch (e: any) { console.error(e) }
}

async function deleteState(id: string) {
  await defectConfigApi.deleteState(id)
  message.success('删除成功')
  fetchStates()
}

async function initDefaultStates() {
  await defectConfigApi.initDefaultStates()
  message.success('默认状态和工作流规则初始化完成')
  fetchStates()
  fetchWorkflowRules()
}

// --- Workflow Rules ---
const workflowRules = ref<DefectWorkflowRule[]>([])
const loadingRules = ref(false)
const workflowModalVisible = ref(false)
const editingRule = ref<DefectWorkflowRule | null>(null)
const workflowForm = ref({ from_state: '', to_state: '', allowed_group_codes: [] as string[] })

const workflowColumns = [
  { title: '流转路径', key: 'flow', minWidth: 300 },
  { title: '允许操作的角色组', key: 'allowed_group_codes', minWidth: 200, ellipsis: true },
  { title: '操作', key: 'action', width: 140, fixed: 'right', align: 'center' },
]

async function fetchWorkflowRules() {
  loadingRules.value = true
  const res = await defectConfigApi.getWorkflowRules()
  workflowRules.value = res as any as DefectWorkflowRule[]
  loadingRules.value = false
}

function openWorkflowModal(r?: DefectWorkflowRule) {
  editingRule.value = r || null
  workflowForm.value = r ? { ...r } : { from_state: '', to_state: '', allowed_group_codes: [] }
  workflowModalVisible.value = true
}

async function saveWorkflowRule() {
  try {
    if (editingRule.value) {
      await defectConfigApi.updateWorkflowRule(editingRule.value.id, {
        from_state: workflowForm.value.from_state,
        to_state: workflowForm.value.to_state,
        allowed_group_codes: workflowForm.value.allowed_group_codes
      })
    } else {
      await defectConfigApi.createWorkflowRule({ ...workflowForm.value })
    }
    message.success('保存成功')
    workflowModalVisible.value = false
    fetchWorkflowRules()
  } catch (e: any) { console.error(e) }
}

async function deleteWorkflowRule(id: string) {
  await defectConfigApi.deleteWorkflowRule(id)
  fetchWorkflowRules()
}

// --- Modules ---
const modules = ref<DefectModule[]>([])
const loadingModules = ref(false)
const moduleModalVisible = ref(false)
const editingModule = ref<DefectModule | null>(null)
const moduleForm = ref({ name: '', sort_order: 0, parent_id: undefined as string | undefined })

const treeModules = computed(() => {
  const mapNode = (node: any): any => ({
    title: node.name,
    value: node.id,
    key: node.id,
    children: node.children?.map(mapNode) || []
  })
  return modules.value?.map(mapNode) || []
})

const moduleColumns = [
  { title: '模块名称', dataIndex: 'name', key: 'name', minWidth: 400, ellipsis: true },
  { title: '操作', key: 'action', width: 140, fixed: 'right', align: 'center' },
]

async function fetchModules() {
  loadingModules.value = true
  const res = await defectConfigApi.getModules()
  modules.value = res as any as DefectModule[]
  loadingModules.value = false
}

function openModuleModal(m?: DefectModule) {
  editingModule.value = m || null
  moduleForm.value = m 
    ? { name: m.name, sort_order: m.sort_order, parent_id: m.parent_id } 
    : { name: '', sort_order: 0, parent_id: undefined }
  moduleModalVisible.value = true
}

async function saveModule() {
  try {
    if (editingModule.value) {
      await defectConfigApi.updateModule(editingModule.value.id, moduleForm.value)
    } else {
      await defectConfigApi.createModule({ ...moduleForm.value })
    }
    message.success('保存成功')
    moduleModalVisible.value = false
    fetchModules()
  } catch (e: any) {
    message.error('保存失败: ' + (e.response?.data?.detail || e.message))
  }
}

async function deleteModule(id: string) {
  await defectConfigApi.deleteModule(id)
  fetchModules()
}

// --- Custom Fields ---
const fields = ref<DefectFieldConfig[]>([])
const loadingFields = ref(false)
const fieldModalVisible = ref(false)
const editingField = ref<DefectFieldConfig | null>(null)
const fieldOptionsStr = ref('')
const fieldForm = ref({ field_key: '', field_name: '', field_type: 'input', is_required: false, is_filterable: false })

const fieldTypeLabel: Record<string, string> = {
  input: '单行文本', textarea: '多行文本', select: '单选', multi_select: '多选', date: '日期',
}
const fieldColumns = [
  { title: '字段标识', dataIndex: 'field_key', key: 'field_key', width: 150, ellipsis: true },
  { title: '显示名称', dataIndex: 'field_name', key: 'field_name', width: 150, ellipsis: true },
  { title: '类型', key: 'field_type', width: 100 },
  { title: '选项值', key: 'options', minWidth: 200, ellipsis: true },
  { title: '筛选', key: 'is_filterable', width: 100 },
  { title: '必填', dataIndex: 'is_required', key: 'is_required', customRender: ({ value }: any) => value ? '是' : '否', width: 60 },
  { title: '操作', key: 'action', width: 140, fixed: 'right', align: 'center' },
]

async function fetchFields() {
  loadingFields.value = true
  const res = await defectConfigApi.getFields()
  fields.value = res as any as DefectFieldConfig[]
  loadingFields.value = false
}

function openFieldModal(f?: DefectFieldConfig) {
  editingField.value = f || null
  fieldForm.value = f ? { field_key: f.field_key, field_name: f.field_name, field_type: f.field_type, is_required: f.is_required, is_filterable: f.is_filterable } : { field_key: '', field_name: '', field_type: 'input', is_required: false, is_filterable: false }
  fieldOptionsStr.value = f?.options?.join(',') || ''
  fieldModalVisible.value = true
}

async function saveField() {
  const options = fieldOptionsStr.value ? fieldOptionsStr.value.split(',').map(s => s.trim()).filter(Boolean) : null
  if (editingField.value) {
    await defectConfigApi.updateField(editingField.value.id, { ...fieldForm.value, options })
  } else {
    await defectConfigApi.createField({ ...fieldForm.value, options })
  }
  message.success('保存成功')
  fieldModalVisible.value = false
  fetchFields()
}

async function deleteField(id: string) {
  await defectConfigApi.deleteField(id)
  fetchFields()
}

// --- Templates ---
const templates = ref<DefectTemplate[]>([])
const templateModalVisible = ref(false)
const editingTemplate = ref<DefectTemplate | null>(null)
const templateForm = ref({ name: '', content: '', is_default: false })

async function fetchTemplates() {
  const res = await defectConfigApi.getTemplates()
  templates.value = res as any as DefectTemplate[]
}

function openTemplateModal(t?: DefectTemplate) {
  editingTemplate.value = t || null
  templateForm.value = t ? { name: t.name, content: t.content, is_default: t.is_default } : {
    name: '',
    content: `## 缺陷描述\n\n## 复现步骤\n1. \n2. \n\n## 期望结果\n\n## 实际结果\n\n## 环境信息\n`,
    is_default: false
  }
  templateModalVisible.value = true
}

async function saveTemplate() {
  if (editingTemplate.value) {
    await defectConfigApi.updateTemplate(editingTemplate.value.id, templateForm.value)
  } else {
    await defectConfigApi.createTemplate({ ...templateForm.value })
  }
  message.success('保存成功')
  templateModalVisible.value = false
  fetchTemplates()
}

async function deleteTemplate(id: string) {
  try {
    await defectConfigApi.deleteTemplate(id)
    message.success('删除成功')
    fetchTemplates()
  } catch (e: any) {
    message.error('删除失败: ' + e.message)
  }
}

// --- Lifecycle ---

function fetchAll() {
  fetchSeverities()
  fetchStates()
  fetchWorkflowRules()
  fetchModules()
  fetchFields()
  fetchTemplates()
  fetchNotificationConfigs()
}

// --- Notification Configs ---
const loadingNotifications = ref(false)
const globalFrontendUrl = ref('')
const notificationEventList = [
  { value: 'defect_created', label: '新缺陷创建通知' },
  { value: 'defect_opened', label: '缺陷打开通知（新建->打开）' },
  { value: 'status_changed', label: '状态变更通知' },
  { value: 'manual_notify', label: '手动催办通知' },
  { value: 'todo_reminder', label: '缺陷管理-我的待办日报' },
]

const notificationConfigs = ref<Record<string, { template_content: string, enabled: boolean, extra_config: any }>>({
  defect_created: { 
    template_content: '【新缺陷提醒】\n编号: {{编号}}\n标题: {{标题}}\n等级: {{等级}}\n创建人: {{创建人}}\n时间: {{创建时间}}\n详情: {{详情链接}}\n请关注: {{当前责任人}}', 
    enabled: true,
    extra_config: { msg_format: 'text', frontend_url: '' }
  },
  defect_opened: { 
    template_content: '【新缺陷提醒】\n编号: {{编号}}\n标题: {{标题}}\n等级: {{等级}}\n创建人: {{创建人}}\n时间: {{创建时间}}\n详情: {{详情链接}}\n请关注: {{当前责任人}}', 
    enabled: true,
    extra_config: { msg_format: 'text', frontend_url: '' }
  },
  status_changed: { 
    template_content: '【缺陷状态变更】\n编号: {{编号}}\n标题: {{标题}}\n状态: {{状态}}\n更新时间: {{创建时间}}\n详情: {{详情链接}}\n请关注: {{当前责任人}}', 
    enabled: true,
    extra_config: { msg_format: 'text', frontend_url: '' }
  },
  manual_notify: { 
    template_content: '【缺陷催办提醒】\n您有一个缺陷需要及时处理：\n编号: {{编号}}\n标题: {{标题}}\n等级: {{等级}}\n状态: {{状态}}\n详情: {{详情链接}}\n@ {{当前责任人}}', 
    enabled: true,
    extra_config: { msg_format: 'text', frontend_url: '' }
  },
  todo_reminder: {
    template_content: '【今日缺陷待办汇总】\n各成员待办统计如下：\n{{汇总列表}}\n\n请各负责人及时跟进处理。',
    enabled: false,
    extra_config: { time: '09:00', msg_format: 'text', frontend_url: '' }
  }
})

function syncGlobalUrlToConfigs() {
  Object.keys(notificationConfigs.value).forEach(key => {
    if (!notificationConfigs.value[key].extra_config) {
      notificationConfigs.value[key].extra_config = {}
    }
    notificationConfigs.value[key].extra_config.frontend_url = globalFrontendUrl.value
  })
}

async function fetchNotificationConfigs() {
  loadingNotifications.value = true
  try {
    const res = await defectConfigApi.getNotificationConfigs()
    let foundUrl = ''
    
    // Map configurations by event type
    const dbConfigs: Record<string, any> = {}
    res.forEach(c => {
      dbConfigs[c.event_type] = c
    })

    // Now populate notificationConfigs
    Object.keys(notificationConfigs.value).forEach(eventType => {
      const c = dbConfigs[eventType]
      let baseConfig = eventType === 'todo_reminder' 
        ? { time: '09:00', msg_format: 'text', frontend_url: '' } 
        : { msg_format: 'text', frontend_url: '' }

      if (c) {
        let dbExtra = (c.extra_config || {}) as any
        let msgFormat = dbExtra.msg_format || dbExtra.format || 'text'
        
        if (dbExtra.frontend_url) {
          foundUrl = dbExtra.frontend_url
        }

        let templateVal = c.template_content || ''
        // Fallback for defect_opened if template_content is empty
        if (eventType === 'defect_opened' && !templateVal) {
          const createdConfig = dbConfigs['defect_created']
          templateVal = (createdConfig && createdConfig.template_content) 
            ? createdConfig.template_content 
            : notificationConfigs.value['defect_created'].template_content
        }

        notificationConfigs.value[eventType] = {
          template_content: templateVal,
          enabled: c.enabled,
          extra_config: {
            ...baseConfig,
            ...dbExtra,
            msg_format: msgFormat
          }
        }
      } else {
        // Not in DB configuration
        if (eventType === 'defect_opened') {
          const createdConfig = dbConfigs['defect_created']
          const templateVal = (createdConfig && createdConfig.template_content)
            ? createdConfig.template_content
            : notificationConfigs.value['defect_created'].template_content
          notificationConfigs.value['defect_opened'].template_content = templateVal
        }
      }
    })
    
    globalFrontendUrl.value = foundUrl
    syncGlobalUrlToConfigs()
  } finally {
    loadingNotifications.value = false
  }
}

async function saveNotificationConfig(eventType: string) {
  try {
    // 确保在保存时，当前配置拿到全局最新链接基准地址
    syncGlobalUrlToConfigs()
    const data = notificationConfigs.value[eventType]
    await defectConfigApi.updateNotificationConfig(eventType, data)
    message.success('配置已更新')
  } catch (e: any) {
    message.error('保存失败: ' + e.message)
  }
}

const savingGlobalUrl = ref(false)

async function saveGlobalUrlToAll() {
  savingGlobalUrl.value = true
  try {
    syncGlobalUrlToConfigs()
    const savePromises = Object.keys(notificationConfigs.value).map(eventType => {
      const data = notificationConfigs.value[eventType]
      return defectConfigApi.updateNotificationConfig(eventType, data)
    })
    await Promise.all(savePromises)
    message.success('已成功应用并保存至所有通知模板！')
  } catch (e: any) {
    message.error('全局保存失败: ' + e.message)
  } finally {
    savingGlobalUrl.value = false
  }
}

// --- Attachment Management (Admin only) ---
const attachmentStats = ref<{ total_size: number; total_files: number; months: { month: string; size: number; files: number }[] } | null>(null)
const loadingStats = ref(false)
const cleaningUp = ref(false)
const cleanupResult = ref<{ deleted_files: number; freed_size: number; deleted_months: string[] } | null>(null)

const monthColumns = [
  { title: '月份', dataIndex: 'month', key: 'month' },
  { title: '文件数', dataIndex: 'files', key: 'files' },
  { title: '占用空间', key: 'size' },
]

function formatSize(bytes: number): string {
  if (bytes === 0) return '0 B'
  const k = 1024
  const sizes = ['B', 'KB', 'MB', 'GB']
  const i = Math.floor(Math.log(bytes) / Math.log(k))
  return `${(bytes / Math.pow(k, i)).toFixed(1)} ${sizes[i]}`
}

async function fetchAttachmentStats() {
  loadingStats.value = true
  try {
    const res = await defectApi.getAttachmentStats() as any
    attachmentStats.value = res
  } catch (e: any) {
    if (e?.response?.status !== 403) message.error('获取附件统计失败')
  } finally {
    loadingStats.value = false
  }
}

async function doCleanup(monthsAgo: number) {
  cleaningUp.value = true
  cleanupResult.value = null
  try {
    const res = await defectApi.cleanupAttachments(monthsAgo) as any
    cleanupResult.value = res
    message.success(`清理完成，释放 ${formatSize(res.freed_size)}`)
    fetchAttachmentStats()
  } catch (e: any) {
    message.error('清理失败: ' + (e?.response?.data?.detail || e.message))
  } finally {
    cleaningUp.value = false
  }
}

onMounted(async () => {
  if (isAdmin.value) fetchAttachmentStats()
  fetchAll()
})
</script>

<style scoped>
.defect-config-page {
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.page-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-shrink: 0;
  margin-bottom: 8px;
}
.page-title { margin: 0; color: #fff; font-size: 18px; font-weight: 600; display: flex; align-items: center; gap: 8px; }

:deep(.ant-tabs) {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 0;
}

:deep(.ant-tabs-nav) {
  flex-shrink: 0;
  margin-bottom: 16px !important;
}

:deep(.ant-tabs-content-holder) {
  flex: 1;
  overflow-y: auto;
  padding: 0 12px 24px 0;
}

:deep(.ant-tab-pane) {
  display: flex;
  flex-direction: column;
}

/* 自定义滚动条样式 */
:deep(.ant-tabs-content-holder)::-webkit-scrollbar {
  width: 6px;
}
:deep(.ant-tabs-content-holder)::-webkit-scrollbar-thumb {
  background: rgba(255, 255, 255, 0.12);
  border-radius: 3px;
}
:deep(.ant-tabs-content-holder)::-webkit-scrollbar-track {
  background: transparent;
}

.tab-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; flex-shrink: 0; }
.tab-desc { color: #8c8c8c; font-size: 13px; }
.template-card { background: rgba(255,255,255,0.04); border-color: rgba(255,255,255,0.08); margin-bottom: 16px; }
.template-preview { font-size: 12px; color: #8c8c8c; white-space: pre-wrap; overflow: hidden; max-height: 80px; }
.stats-row { margin-bottom: 0; flex-shrink: 0; }
.stat-card {
  background: rgba(255,255,255,0.04);
  border-color: rgba(255,255,255,0.08);
  text-align: center;
}
.cleanup-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  padding: 8px 0 24px 0; /* 底部预留更多空间 */
  flex-shrink: 0;
}
</style>
