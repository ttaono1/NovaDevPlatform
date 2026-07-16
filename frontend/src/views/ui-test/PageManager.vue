<script setup lang="ts">
import { ref, onMounted, computed, h } from 'vue'
import { message, type FormInstance, Modal } from 'ant-design-vue'
import {
  DesktopOutlined, PlusOutlined, EditOutlined, DeleteOutlined,
  AimOutlined, RobotOutlined, LinkOutlined, ReloadOutlined,
  BranchesOutlined, FolderOutlined, MoreOutlined
} from '@ant-design/icons-vue'
import { uiElementApi, moduleApi } from '@/api'

// ============ 类型 ============
interface Locator { id?: string; type: string; value: string; priority: number; confidence?: number }
interface UIElement { 
  id: string; 
  name: string; 
  description: string; 
  page_url: string; 
  locators: Locator[]; 
  module_id?: string;
  module_name?: string;
  created_at: string 
}
interface ModuleNode {
  id: string
  name: string
  children?: ModuleNode[]
  [key: string]: any
}

// ============ 状态 ============
const loading = ref(false)
const elements = ref<UIElement[]>([])
const modules = ref<ModuleNode[]>([])
const selectedModuleId = ref<string | null>(null)
const searchKeyword = ref('')

// 弹窗
const formVisible = ref(false)
const formMode = ref<'create' | 'edit'>('create')
const formRef = ref<FormInstance>()
const editingId = ref<string | null>(null)
const formData = ref({
  name: '', description: '', page_url: '', module_id: undefined as string | undefined,
  locators: [{ type: 'css', value: '', priority: 10, confidence: 1.0 }] as Locator[]
})

const locatorTypes = [
  { value: 'xpath', label: 'XPath' },
  { value: 'css', label: 'CSS Selector' },
  { value: 'id', label: 'ID' },
  { value: 'name', label: 'Name' },
  { value: 'text', label: 'Text' },
  { value: 'ai_prompt', label: 'AI 语义描述' },
]

const locatorTypeColor: Record<string, string> = {
  xpath: 'blue', css: 'purple', id: 'cyan', name: 'geekblue', text: 'green', ai_prompt: 'magenta'
}

// ============ 计算 ============
const filteredElements = computed(() => {
  let list = elements.value
  if (selectedModuleId.value) {
    list = list.filter(e => e.module_id === selectedModuleId.value)
  }
  if (searchKeyword.value) {
    const kw = searchKeyword.value.toLowerCase()
    list = list.filter(e =>
      e.name.toLowerCase().includes(kw) ||
      (e.description || '').toLowerCase().includes(kw)
    )
  }
  return list
})

const columns = [
  { title: '序号', key: 'index', width: 70, align: 'center' },
  { title: '元素名称', dataIndex: 'name', key: 'name', width: 200 },
  { title: '所属模块', dataIndex: 'module_name', key: 'module_name', width: 120 },
  { title: '描述/语义', dataIndex: 'description', key: 'description', ellipsis: true },
  { title: '页面 URL', dataIndex: 'page_url', key: 'page_url', ellipsis: true, width: 200 },
  { title: '定位器', key: 'locators', width: 200 },
  { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 120 },
  { title: '操作', key: 'action', width: 100, fixed: 'right' },
]

// ============ 数据加载 ============
async function loadModules() {
  try {
    const tree = await moduleApi.getTree({ category: 'ui' })
    modules.value = tree
  } catch (e) { message.error('加载模块树失败') }
}

async function loadElements() {
  loading.value = true
  try {
    elements.value = await uiElementApi.list()
  } catch (e) { message.error('加载元素列表失败') }
  finally { loading.value = false }
}

// ============ 模块操作 ============
function onSelectModule(keys: string[]) {
  selectedModuleId.value = keys.length > 0 ? keys[0] : null
}

async function handleAddModule(parent?: ModuleNode) {
  Modal.confirm({
    title: '新建模块',
    content: h('div', [
      h('p', '请输入模块名称：'),
      h('input', {
        id: 'new-module-name',
        class: 'ant-input',
        placeholder: '模块名称'
      })
    ]),
    onOk: async () => {
      const nameInput = document.getElementById('new-module-name') as HTMLInputElement
      const name = nameInput?.value?.trim()
      if (!name) {
        message.warning('名称不能为空')
        return Promise.reject()
      }
      try {
        await moduleApi.create({
          name,
          parent_id: parent?.id || null,
          category: 'ui'
        })
        message.success('创建成功')
        await loadModules()
      } catch (e) {
        message.error('创建失败')
      }
    }
  })
}

async function handleDeleteModule(node: ModuleNode) {
  Modal.confirm({
    title: '确认删除',
    content: `确定要删除模块「${node.name}」吗？相关元素可能失去归属。`,
    okType: 'danger',
    onOk: async () => {
      try {
        await moduleApi.delete(node.id)
        message.success('删除成功')
        if (selectedModuleId.value === node.id) selectedModuleId.value = null
        await loadModules()
      } catch (e) {
        message.error('删除失败')
      }
    }
  })
}

// ============ 表单操作 ============
function openCreate() {
  formMode.value = 'create'
  editingId.value = null
  formData.value = {
    name: '', description: '', page_url: '',
    module_id: selectedModuleId.value || undefined,
    locators: [{ type: 'css', value: '', priority: 10, confidence: 1.0 }]
  }
  formVisible.value = true
}

function openEdit(el: UIElement) {
  formMode.value = 'edit'
  editingId.value = el.id
  formData.value = {
    name: el.name, description: el.description || '',
    page_url: el.page_url || '',
    module_id: el.module_id,
    locators: el.locators.length > 0
      ? el.locators.map(l => ({ type: l.type, value: l.value, priority: l.priority, confidence: l.confidence ?? 1.0 }))
      : [{ type: 'css', value: '', priority: 10, confidence: 1.0 }]
  }
  formVisible.value = true
}

function addLocator() {
  formData.value.locators.push({ type: 'css', value: '', priority: 1, confidence: 1.0 })
}
function removeLocator(idx: number) {
  if (formData.value.locators.length > 1) formData.value.locators.splice(idx, 1)
}

async function handleSubmit() {
  try {
    await formRef.value?.validate()
    if (formMode.value === 'create') {
      await uiElementApi.create(formData.value)
      message.success('创建成功')
    } else {
      await uiElementApi.update(editingId.value!, formData.value)
      message.success('更新成功')
    }
    formVisible.value = false
    await loadElements()
  } catch(e: any) {
    if (e?.errorFields) return
    message.error('操作失败: ' + (e?.message || ''))
  }
}

async function handleDelete(el: UIElement) {
  try {
    await uiElementApi.delete(el.id)
    message.success('删除成功')
    await loadElements()
  } catch { message.error('删除失败') }
}

// 展开模块树选择器
const moduleOptions = computed(() => {
  const options: { value: string; label: string }[] = []
  const flatten = (nodes: ModuleNode[], prefix = '') => {
    nodes.forEach(n => {
      options.push({ value: n.id, label: prefix + n.name })
      if (n.children) flatten(n.children, prefix + n.name + ' / ')
    })
  }
  flatten(modules.value)
  return options
})

// ============ 生命周期 ============
onMounted(() => {
  loadModules()
  loadElements()
})
</script>

<template>
  <div class="element-library">
    <a-layout class="main-layout">
      <!-- 左侧模块树 -->
      <a-layout-sider width="260" theme="light" class="module-sider">
        <div class="sider-header">
          <span class="title">业务模块</span>
          <a-button type="link" size="small" @click="handleAddModule()">
            <PlusOutlined />
          </a-button>
        </div>
        <div class="sider-content">
          <a-tree
            :tree-data="modules"
            :field-names="{ title: 'name', key: 'id' }"
            @select="onSelectModule"
            :show-icon="true"
            block-node
          >
            <template #icon><FolderOutlined /></template>
            <template #title="node">
              <div class="tree-node-title">
                <span class="node-text">{{ node.name }}</span>
                <a-dropdown :trigger="['click']">
                  <MoreOutlined class="node-more" @click.stop />
                  <template #overlay>
                    <a-menu>
                      <a-menu-item key="add" @click="handleAddModule(node)">添加子模块</a-menu-item>
                      <a-menu-item key="del" danger @click="handleDeleteModule(node)">删除</a-menu-item>
                    </a-menu>
                  </template>
                </a-dropdown>
              </div>
            </template>
          </a-tree>
        </div>
      </a-layout-sider>

      <!-- 右侧主内容 -->
      <a-layout-content class="main-content">
        <!-- 头部 -->
        <div class="page-header">
          <div class="header-left">
            <AimOutlined class="header-icon" />
            <div>
              <h2>元素库</h2>
              <p class="header-desc">集中管理页面 UI 元素，支持传统定位和 AI 语义描述</p>
            </div>
          </div>
          <a-space>
            <a-input-search
              v-model:value="searchKeyword"
              placeholder="搜索元素名称..."
              style="width: 200px"
              @search="() => {}"
            />
            <a-button @click="loadElements"><ReloadOutlined /></a-button>
            <a-button type="primary" @click="openCreate"><PlusOutlined /> 新建元素</a-button>
          </a-space>
        </div>

        <!-- 统计 -->
        <a-row :gutter="12" class="stat-row">
          <a-col :span="6">
            <a-card size="small" class="stat-card">
              <a-statistic title="总元素数" :value="elements.length" :value-style="{ color: '#1890ff' }">
                <template #prefix><DesktopOutlined /></template>
              </a-statistic>
            </a-card>
          </a-col>
          <a-col :span="6">
            <a-card size="small" class="stat-card">
              <a-statistic
                title="AI 语义元素"
                :value="elements.filter(e => e.locators.some(l => l.type === 'ai_prompt')).length"
                :value-style="{ color: '#722ed1' }"
              >
                <template #prefix><RobotOutlined /></template>
              </a-statistic>
            </a-card>
          </a-col>
          <a-col :span="6">
            <a-card size="small" class="stat-card">
              <a-statistic
                title="多定位器"
                :value="elements.filter(e => e.locators.length > 1).length"
                :value-style="{ color: '#52c41a' }"
              >
                <template #prefix><BranchesOutlined /></template>
              </a-statistic>
            </a-card>
          </a-col>
          <a-col :span="6">
            <a-card size="small" class="stat-card">
              <a-statistic
                title="总定位数"
                :value="elements.reduce((s, e) => s + (e.locators?.length || 0), 0)"
                :value-style="{ color: '#fa8c16' }"
              >
                <template #prefix><LinkOutlined /></template>
              </a-statistic>
            </a-card>
          </a-col>
        </a-row>

        <!-- 表格 -->
        <a-card :loading="loading" class="main-table-card">
          <a-table
            :columns="columns"
            :data-source="filteredElements"
            row-key="id"
            :scroll="{ x: 1000 }"
            :pagination="{ pageSize: 12, showTotal: (t: number) => `共 ${t} 条` }"
            size="middle"
          >
            <template #bodyCell="{ column, record, index }">
              <!-- 序号 -->
              <template v-if="column.key === 'index'">
                {{ index + 1 }}
              </template>

              <!-- 模块列 -->
              <template v-if="column.key === 'module_name'">
                <a-tag v-if="record.module_name" color="blue">{{ record.module_name }}</a-tag>
                <span v-else style="color: #bfbfbf">-</span>
              </template>

              <!-- 定位器列 -->
              <template v-if="column.key === 'locators'">
                <a-space wrap>
                  <a-tag
                    v-for="(loc, i) in record.locators?.slice(0, 2)"
                    :key="i"
                    :color="locatorTypeColor[loc.type] || 'default'"
                    style="font-size: 11px"
                  >
                    {{ loc.type }}
                  </a-tag>
                  <a-tag v-if="record.locators?.length > 2">+{{ record.locators.length - 2 }}</a-tag>
                </a-space>
              </template>

              <!-- 时间 -->
              <template v-if="column.key === 'created_at'">
                <span style="font-size: 12px; color: #8c8c8c">
                  {{ record.created_at?.substring(0, 10) }}
                </span>
              </template>

              <!-- 操作 -->
              <template v-if="column.key === 'action'">
                <a-space>
                  <a-button type="link" size="small" @click="openEdit(record)">
                    <EditOutlined />
                  </a-button>
                  <a-popconfirm title="确认删除此元素？" @confirm="handleDelete(record)">
                    <a-button type="link" size="small" danger><DeleteOutlined /></a-button>
                  </a-popconfirm>
                </a-space>
              </template>
            </template>
          </a-table>
        </a-card>
      </a-layout-content>
    </a-layout>

    <!-- 新建/编辑弹窗 -->
    <a-modal
      v-model:open="formVisible"
      :title="formMode === 'create' ? '新建 UI 元素' : '编辑 UI 元素'"
      width="700px"
      @ok="handleSubmit"
      ok-text="保存"
      :destroy-on-close="true"
    >
      <a-form ref="formRef" :model="formData" layout="vertical" style="margin-top: 8px">
        <a-row :gutter="16">
          <a-col :span="8">
            <a-form-item label="元素名称" name="name" :rules="[{ required: true, message: '请输入元素名称' }]">
              <a-input v-model:value="formData.name" placeholder="例：登录按钮" />
            </a-form-item>
          </a-col>
          <a-col :span="8">
            <a-form-item label="所属模块" name="module_id">
              <a-select v-model:value="formData.module_id" placeholder="选择归属模块" allow-clear>
                <a-select-option v-for="opt in moduleOptions" :key="opt.value" :value="opt.value">
                  {{ opt.label }}
                </a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
          <a-col :span="8">
            <a-form-item label="页面 URL" name="page_url">
              <a-input v-model:value="formData.page_url" placeholder="https://example.com/login" />
            </a-form-item>
          </a-col>
        </a-row>

        <a-form-item label="语义描述（AI 参考）" name="description">
          <a-textarea v-model:value="formData.description" :rows="2" placeholder="描述元素的用途和外观" />
        </a-form-item>

        <!-- 定位器列表 -->
        <a-form-item label="定位器配置（第一个将被作为默认定位器）">
          <div v-for="(loc, idx) in formData.locators" :key="idx" class="locator-row">
            <a-select v-model:value="loc.type" style="width: 130px" size="small">
              <a-select-option v-for="t in locatorTypes" :key="t.value" :value="t.value">{{ t.label }}</a-select-option>
            </a-select>
            <a-input
              v-model:value="loc.value"
              :placeholder="loc.type === 'ai_prompt' ? '输入语义描述...' : '输入定位值...'"
              size="small"
              class="locator-value"
            />
            <a-input-number v-model:value="loc.priority" :min="1" :max="100" size="small" style="width: 70px" />
            <a-button
              type="text"
              danger
              size="small"
              :disabled="formData.locators.length <= 1"
              @click="removeLocator(idx)"
            >✕</a-button>
          </div>
          <a-button type="dashed" size="small" @click="addLocator" style="margin-top: 8px; width: 100%">
            <PlusOutlined /> 添加定位器
          </a-button>
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.element-library {
  height: 100%;
  
  .main-layout {
    height: 100%;
    background: transparent;
  }

  .module-sider {
    border-right: 1px solid #f0f0f0;
    margin-right: 16px;
    border-radius: 8px;
    display: flex;
    flex-direction: column;

    .sider-header {
      padding: 16px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      border-bottom: 1px solid #f0f0f0;
      .title { font-weight: 600; color: #262626; }
    }

    .sider-content {
      padding: 8px;
      overflow-y: auto;
      flex: 1;
    }
  }

  .main-content {
    background: transparent;
  }

  .tree-node-title {
    display: flex;
    justify-content: space-between;
    align-items: center;
    width: 100%;
    padding-right: 8px;

    .node-more {
      display: none;
      color: #bfbfbf;
      &:hover { color: #1890ff; }
    }
    &:hover .node-more { display: block; }
  }

  .page-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    margin-bottom: 20px;

    .header-left {
      display: flex;
      align-items: center;
      gap: 12px;
    }

    .header-icon {
      font-size: 28px;
      color: #722ed1;
      background: rgba(114, 46, 209, 0.1);
      padding: 10px;
      border-radius: 10px;
    }

    h2 { margin: 0; font-size: 20px; font-weight: 600; }
    .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
  }

  .stat-row { margin-bottom: 16px; }
  .stat-card { border-radius: 8px; border: none; box-shadow: 0 2px 8px rgba(0,0,0,0.05); }
  .main-table-card { border-radius: 8px; border: none; box-shadow: 0 2px 8px rgba(0,0,0,0.05); }

  .locator-row {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 8px;
    .locator-value { flex: 1; }
  }
}

:deep(.ant-tree-node-content-wrapper) {
  width: calc(100% - 24px);
}
</style>
