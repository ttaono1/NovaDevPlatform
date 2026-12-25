<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  PlusOutlined,
  ReloadOutlined,
  EditOutlined,
  DeleteOutlined,
  LockOutlined,
} from '@ant-design/icons-vue'
import {
  configCenterApi,
  type ConfigKVItem,
  type ConfigDictItem,
  type PlatformModuleStatus,
} from '@/modules/config-center/api/configCenterApi'

const activeTab = ref<'kv' | 'dict' | 'modules'>('kv')

// ==================== 1. 分级 KV 参数 ====================
const kvLoading = ref(false)
const kvList = ref<ConfigKVItem[]>([])
const kvScopeFilter = ref<string | undefined>(undefined)
const kvKeyword = ref('')

const kvModalOpen = ref(false)
const kvSaving = ref(false)
const kvForm = ref({
  scope_type: 'tenant',
  scope_id: '',
  key: '',
  valueText: '',
  is_secret: false,
  description: '',
})

const filteredKvs = computed(() => {
  const kw = kvKeyword.value.trim().toLowerCase()
  return kvList.value.filter((item) => {
    if (kvScopeFilter.value && item.scope_type !== kvScopeFilter.value) return false
    if (!kw) return true
    return (
      item.key.toLowerCase().includes(kw) ||
      (item.description || '').toLowerCase().includes(kw)
    )
  })
})

async function loadKvs() {
  kvLoading.value = true
  try {
    const res = await configCenterApi.listKvs()
    kvList.value = res.items || []
  } finally {
    kvLoading.value = false
  }
}

function openCreateKv(preset?: { key: string; valueText: string; is_secret?: boolean; description?: string; scope_type?: string }) {
  kvForm.value = {
    scope_type: preset?.scope_type || 'tenant',
    scope_id: '',
    key: preset?.key || '',
    valueText: preset?.valueText ?? '',
    is_secret: Boolean(preset?.is_secret),
    description: preset?.description || '',
  }
  kvModalOpen.value = true
}

function openEditKv(row: ConfigKVItem) {
  kvForm.value = {
    scope_type: row.scope_type,
    scope_id: row.scope_id || '',
    key: row.key,
    valueText: typeof row.value === 'string' ? row.value : JSON.stringify(row.value ?? ''),
    is_secret: row.is_secret,
    description: row.description || '',
  }
  kvModalOpen.value = true
}

function parseKvValue(raw: string, isSecret: boolean): any {
  const trimmed = raw.trim()
  if (isSecret) return trimmed
  if (trimmed === 'true') return true
  if (trimmed === 'false') return false
  if (trimmed !== '' && !Number.isNaN(Number(trimmed))) return Number(trimmed)
  if ((trimmed.startsWith('{') && trimmed.endsWith('}')) || (trimmed.startsWith('[') && trimmed.endsWith(']'))) {
    try {
      return JSON.parse(trimmed)
    } catch {
      return trimmed
    }
  }
  return trimmed
}

async function handleSaveKv() {
  if (!kvForm.value.key.trim()) {
    message.warning('请输入参数键 Key')
    return
  }
  kvSaving.value = true
  try {
    await configCenterApi.upsertKv({
      scope_type: kvForm.value.scope_type,
      scope_id: kvForm.value.scope_type === 'project' ? kvForm.value.scope_id.trim() : undefined,
      key: kvForm.value.key.trim(),
      value: parseKvValue(kvForm.value.valueText, kvForm.value.is_secret),
      is_secret: kvForm.value.is_secret,
      description: kvForm.value.description.trim() || undefined,
    })
    message.success('系统参数已保存')
    kvModalOpen.value = false
    await loadKvs()
  } finally {
    kvSaving.value = false
  }
}

function handleDeleteKv(row: ConfigKVItem) {
  Modal.confirm({
    title: `确定删除参数 ${row.key} (${row.scope_type})？`,
    onOk: async () => {
      await configCenterApi.deleteKv(row.id)
      message.success('已删除')
      await loadKvs()
    },
  })
}

// ==================== 2. 基础数据字典 ====================
const dictLoading = ref(false)
const dictList = ref<ConfigDictItem[]>([])
const dictTypeFilter = ref<string | undefined>(undefined)

const dictModalOpen = ref(false)
const dictSaving = ref(false)
const editingDictId = ref<string | null>(null)
const dictForm = ref({
  dict_type: 'env_type',
  code: '',
  label: '',
  color: 'blue',
  sort_order: 0,
  is_enabled: true,
})

const dictTypes = computed(() => {
  const s = new Set<string>(['env_type', 'terminal_platform', 'product_line', 'common_tag'])
  for (const item of dictList.value) s.add(item.dict_type)
  return Array.from(s)
})

const filteredDicts = computed(() => {
  if (!dictTypeFilter.value) return dictList.value
  return dictList.value.filter((d) => d.dict_type === dictTypeFilter.value)
})

async function loadDicts() {
  dictLoading.value = true
  try {
    const res = await configCenterApi.listDictionaries()
    dictList.value = res.items || []
  } finally {
    dictLoading.value = false
  }
}

function openCreateDict() {
  editingDictId.value = null
  dictForm.value = {
    dict_type: dictTypeFilter.value || 'env_type',
    code: '',
    label: '',
    color: 'blue',
    sort_order: 0,
    is_enabled: true,
  }
  dictModalOpen.value = true
}

function openEditDict(row: ConfigDictItem) {
  editingDictId.value = row.id
  dictForm.value = {
    dict_type: row.dict_type,
    code: row.code,
    label: row.label,
    color: row.color || 'blue',
    sort_order: row.sort_order,
    is_enabled: row.is_enabled,
  }
  dictModalOpen.value = true
}

async function handleSaveDict() {
  if (!dictForm.value.dict_type.trim() || !dictForm.value.code.trim() || !dictForm.value.label.trim()) {
    message.warning('分组、编码、名称均不能为空')
    return
  }
  dictSaving.value = true
  try {
    if (editingDictId.value) {
      await configCenterApi.updateDictionary(editingDictId.value, {
        label: dictForm.value.label.trim(),
        color: dictForm.value.color,
        sort_order: dictForm.value.sort_order,
        is_enabled: dictForm.value.is_enabled,
      })
      message.success('字典项已更新')
    } else {
      await configCenterApi.createDictionary({
        dict_type: dictForm.value.dict_type.trim(),
        code: dictForm.value.code.trim(),
        label: dictForm.value.label.trim(),
        color: dictForm.value.color,
        sort_order: dictForm.value.sort_order,
        is_enabled: dictForm.value.is_enabled,
      })
      message.success('字典项已创建')
    }
    dictModalOpen.value = false
    await loadDicts()
  } finally {
    dictSaving.value = false
  }
}

function handleDeleteDict(row: ConfigDictItem) {
  Modal.confirm({
    title: `确定删除字典项 ${row.dict_type}/${row.code}？`,
    onOk: async () => {
      await configCenterApi.deleteDictionary(row.id)
      message.success('已删除')
      await loadDicts()
    },
  })
}

// ==================== 3. 平台模块拓扑总览 ====================
const modLoading = ref(false)
const envEnabledModules = ref('*')
const moduleList = ref<PlatformModuleStatus[]>([])

async function loadModules() {
  modLoading.value = true
  try {
    const res = await configCenterApi.listModules()
    envEnabledModules.value = res.env_enabled_modules || '*'
    moduleList.value = res.modules || []
  } finally {
    modLoading.value = false
  }
}

onMounted(() => {
  loadKvs()
  loadDicts()
  loadModules()
})

const kvColumns = [
  { title: '参数键 (Key)', dataIndex: 'key', key: 'key', width: 220 },
  { title: '作用域', dataIndex: 'scope_type', key: 'scope_type', width: 110 },
  { title: '值', dataIndex: 'value', key: 'value', ellipsis: true },
  { title: '说明', dataIndex: 'description', key: 'description', ellipsis: true },
  { title: '操作', key: 'action', width: 140 },
]

const dictColumns = [
  { title: '字典分组', dataIndex: 'dict_type', key: 'dict_type', width: 160 },
  { title: '编码 (Code)', dataIndex: 'code', key: 'code', width: 150 },
  { title: '展示名称', dataIndex: 'label', key: 'label', width: 180 },
  { title: '排序', dataIndex: 'sort_order', key: 'sort_order', width: 80 },
  { title: '状态', dataIndex: 'is_enabled', key: 'is_enabled', width: 90 },
  { title: '操作', key: 'action', width: 140 },
]

const moduleColumns = [
  { title: '模块编码', dataIndex: 'code', key: 'code', width: 180 },
  { title: '模块名称', dataIndex: 'name', key: 'name', width: 180 },
  { title: '运行状态', dataIndex: 'enabled', key: 'enabled', width: 120 },
  { title: '必选底座', dataIndex: 'required', key: 'required', width: 100 },
  { title: '硬依赖', dataIndex: 'depends_on', key: 'depends_on' },
  { title: '能力注册', key: 'caps' },
]
</script>

<template>
  <div class="config-center-page">
    <a-card :bordered="false" title="系统参数、基础字典与平台模块总览">
      <a-tabs v-model:activeKey="activeTab">
        <!-- Tab 1: 三级 KV 参数 -->
        <a-tab-pane key="kv" tab="系统参数（三级继承 KV）">
          <div class="toolbar">
            <a-space wrap>
              <a-select
                v-model:value="kvScopeFilter"
                allow-clear
                placeholder="全部作用域"
                style="width: 140px"
              >
                <a-select-option value="platform">平台级 (platform)</a-select-option>
                <a-select-option value="tenant">租户级 (tenant)</a-select-option>
                <a-select-option value="project">项目级 (project)</a-select-option>
              </a-select>
              <a-input-search v-model:value="kvKeyword" placeholder="搜索 Key 或说明" style="width: 240px" />
              <a-button @click="loadKvs"><ReloadOutlined /> 刷新</a-button>
            </a-space>
            <a-space wrap>
              <a-button
                size="small"
                @click="
                  openCreateKv({
                    key: 'iam.registration_mode',
                    valueText: 'open',
                    scope_type: 'tenant',
                    description: '自助注册模式: open(开放) | invite_only(邀请码) | closed(关闭)',
                  })
                "
              >
                快捷配置：注册模式开关
              </a-button>
              <a-button
                size="small"
                @click="
                  openCreateKv({
                    key: 'iam.invite_code',
                    valueText: '',
                    is_secret: true,
                    scope_type: 'tenant',
                    description: '注册邀请码（当 iam.registration_mode=invite_only 时生效）',
                  })
                "
              >
                快捷配置：注册邀请码
              </a-button>
              <a-button type="primary" @click="openCreateKv()">
                <PlusOutlined /> 新增参数
              </a-button>
            </a-space>
          </div>

          <a-table
            :columns="kvColumns"
            :data-source="filteredKvs"
            :loading="kvLoading"
            row-key="id"
            size="middle"
            :pagination="{ pageSize: 15 }"
          >
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'scope_type'">
                <a-tag :color="record.scope_type === 'platform' ? 'purple' : record.scope_type === 'tenant' ? 'blue' : 'cyan'">
                  {{ record.scope_type }}
                </a-tag>
              </template>
              <template v-else-if="column.key === 'value'">
                <span v-if="record.is_secret"><LockOutlined /> ******</span>
                <code v-else>{{ typeof record.value === 'object' ? JSON.stringify(record.value) : String(record.value ?? '') }}</code>
              </template>
              <template v-else-if="column.key === 'action'">
                <a-space>
                  <a-button type="link" size="small" @click="openEditKv(record)"><EditOutlined /> 编辑</a-button>
                  <a-button type="link" danger size="small" @click="handleDeleteKv(record)"><DeleteOutlined /> 删除</a-button>
                </a-space>
              </template>
            </template>
          </a-table>
        </a-tab-pane>

        <!-- Tab 2: 基础数据字典 -->
        <a-tab-pane key="dict" tab="基础数据字典">
          <div class="toolbar">
            <a-space>
              <a-select
                v-model:value="dictTypeFilter"
                allow-clear
                placeholder="全部字典分组"
                style="width: 180px"
              >
                <a-select-option v-for="dt in dictTypes" :key="dt" :value="dt">{{ dt }}</a-select-option>
              </a-select>
              <a-button @click="loadDicts"><ReloadOutlined /> 刷新</a-button>
            </a-space>
            <a-button type="primary" @click="openCreateDict">
              <PlusOutlined /> 新增字典项
            </a-button>
          </div>

          <a-table
            :columns="dictColumns"
            :data-source="filteredDicts"
            :loading="dictLoading"
            row-key="id"
            size="middle"
            :pagination="{ pageSize: 15 }"
          >
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'label'">
                <a-tag :color="record.color || 'default'">{{ record.label }}</a-tag>
              </template>
              <template v-else-if="column.key === 'is_enabled'">
                <a-tag :color="record.is_enabled ? 'green' : 'default'">
                  {{ record.is_enabled ? '启用' : '停用' }}
                </a-tag>
              </template>
              <template v-else-if="column.key === 'action'">
                <a-space>
                  <a-button type="link" size="small" @click="openEditDict(record)"><EditOutlined /> 编辑</a-button>
                  <a-button type="link" danger size="small" :disabled="record.is_system" @click="handleDeleteDict(record)">
                    <DeleteOutlined /> 删除
                  </a-button>
                </a-space>
              </template>
            </template>
          </a-table>
        </a-tab-pane>

        <!-- Tab 3: 平台模块拓扑总览 -->
        <a-tab-pane key="modules" tab="平台模块总览">
          <a-alert
            type="info"
            show-icon
            style="margin-bottom: 16px"
            :message="`当前部署级 ENABLED_MODULES = ${envEnabledModules}（L0 基础模块强制启用；L1/L2 业务模块可通过环境变量按需启停）`"
          />
          <a-table
            :columns="moduleColumns"
            :data-source="moduleList"
            :loading="modLoading"
            row-key="code"
            size="middle"
            :pagination="false"
          >
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'code'">
                <code>{{ record.code }}</code>
              </template>
              <template v-else-if="column.key === 'enabled'">
                <a-tag :color="record.enabled ? 'green' : 'red'">
                  {{ record.enabled ? '已启用' : '已关闭' }}
                </a-tag>
              </template>
              <template v-else-if="column.key === 'required'">
                <a-tag v-if="record.required" color="purple">L0 必选</a-tag>
                <a-tag v-else color="default">可插拔</a-tag>
              </template>
              <template v-else-if="column.key === 'depends_on'">
                <a-tag v-for="dep in record.depends_on" :key="dep">{{ dep }}</a-tag>
                <span v-if="!record.depends_on?.length" style="color: #999">—</span>
              </template>
              <template v-else-if="column.key === 'caps'">
                <a-space :size="4" wrap>
                  <a-tag v-if="record.has_routes" color="blue">路由</a-tag>
                  <a-tag v-if="record.has_events" color="cyan">事件</a-tag>
                  <a-tag v-if="record.has_ai_adapters" color="geekblue">AI适配</a-tag>
                  <a-tag v-if="record.has_schedulers" color="orange">定时任务</a-tag>
                  <a-tag v-if="record.has_dashboard_providers" color="green">仪表盘卡片</a-tag>
                </a-space>
              </template>
            </template>
          </a-table>
        </a-tab-pane>
      </a-tabs>
    </a-card>

    <!-- KV 编辑弹窗 -->
    <a-modal
      v-model:open="kvModalOpen"
      title="配置系统参数（三级 KV）"
      :confirm-loading="kvSaving"
      @ok="handleSaveKv"
    >
      <a-form layout="vertical">
        <a-form-item label="作用域（优先级：project > tenant > platform）">
          <a-select v-model:value="kvForm.scope_type">
            <a-select-option value="platform">平台级 (platform)</a-select-option>
            <a-select-option value="tenant">租户级 (tenant)</a-select-option>
            <a-select-option value="project">项目级 (project)</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item v-if="kvForm.scope_type === 'project'" label="项目 ID (scope_id)">
          <a-input v-model:value="kvForm.scope_id" placeholder="请输入目标项目 UUID" />
        </a-form-item>
        <a-form-item label="参数键 (Key)" required>
          <a-input v-model:value="kvForm.key" placeholder="例如 iam.registration_mode" />
        </a-form-item>
        <a-form-item label="是否敏感加密存储">
          <a-switch v-model:checked="kvForm.is_secret" />
        </a-form-item>
        <a-form-item label="参数值（支持字符串 / 数字 / 布尔 / JSON）">
          <a-input-password v-if="kvForm.is_secret" v-model:value="kvForm.valueText" placeholder="敏感参数将加密落库" />
          <a-textarea v-else v-model:value="kvForm.valueText" :rows="3" placeholder="例如 open 或 invite_only 或 JSON 对象" />
        </a-form-item>
        <a-form-item label="说明">
          <a-input v-model:value="kvForm.description" placeholder="用途与可选值说明" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 字典编辑弹窗 -->
    <a-modal
      v-model:open="dictModalOpen"
      :title="editingDictId ? '编辑字典项' : '新增字典项'"
      :confirm-loading="dictSaving"
      @ok="handleSaveDict"
    >
      <a-form layout="vertical">
        <a-form-item label="字典分组 (dict_type)" required>
          <a-auto-complete
            v-model:value="dictForm.dict_type"
            :disabled="Boolean(editingDictId)"
            :options="dictTypes.map((t) => ({ value: t }))"
            placeholder="例如 env_type / terminal_platform / common_tag"
          />
        </a-form-item>
        <a-form-item label="编码 (code)" required>
          <a-input v-model:value="dictForm.code" :disabled="Boolean(editingDictId)" placeholder="例如 sit / android / core" />
        </a-form-item>
        <a-form-item label="展示名称 (label)" required>
          <a-input v-model:value="dictForm.label" placeholder="例如 SIT 测试环境" />
        </a-form-item>
        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="颜色标签">
              <a-select v-model:value="dictForm.color">
                <a-select-option value="blue">蓝色 (blue)</a-select-option>
                <a-select-option value="green">绿色 (green)</a-select-option>
                <a-select-option value="orange">橙色 (orange)</a-select-option>
                <a-select-option value="red">红色 (red)</a-select-option>
                <a-select-option value="purple">紫色 (purple)</a-select-option>
                <a-select-option value="default">默认 (default)</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="排序值">
              <a-input-number v-model:value="dictForm.sort_order" style="width: 100%" />
            </a-form-item>
          </a-col>
        </a-row>
        <a-form-item label="是否启用">
          <a-switch v-model:checked="dictForm.is_enabled" />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style scoped>
.config-center-page {
  padding: 16px;
}
.toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 16px;
}
</style>
