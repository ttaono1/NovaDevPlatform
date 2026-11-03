<!--
环境变量管理页面

功能：
- 多套环境 CRUD（对接真实后端 API）
- 切换当前激活环境
- Key-Value 变量表格编辑
- 全局公共环境：始终生效，无需激活，无法重命名/删除
-->

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  GlobalOutlined,
  PlusOutlined,
  DeleteOutlined,
  CheckCircleOutlined,
  SaveOutlined,
  InfoCircleOutlined,
  CopyOutlined,
  MoreOutlined,
} from '@ant-design/icons-vue'
import { environmentApi } from '@/api/apiTestApi'
import MonacoEditor from '@/components/common/MonacoEditor.vue'

interface EnvironmentVariable {
  id?: string
  key: string
  value: string
  description?: string
}

interface Environment {
  id: string
  name: string
  description?: string
  is_active: boolean
  is_global?: boolean
  variables: EnvironmentVariable[]
  auth_config?: any
}

/** 判断是否是全局公共环境 */
function isGlobalEnv(env: Environment): boolean {
  return !!(env.is_global || env.name === '全局公共')
}

const loading = ref(false)
const environments = ref<Environment[]>([])
const selectedEnvId = ref('')

const selectedEnv = computed(() => environments.value.find(e => e.id === selectedEnvId.value))
const activeEnv = computed(() => environments.value.find(e => e.is_active && !isGlobalEnv(e)))

// 将 variables 数组转为编辑用的数组 (去掉 id 字段)
const editVars = ref<{ key: string; value: string; description: string }[]>([])

function syncVarsToEdit() {
  if (!selectedEnv.value) { editVars.value = []; return }
  const vars = selectedEnv.value.variables || []
  editVars.value = vars.map(v => ({ key: v.key, value: v.value, description: v.description || '' }))
}

function varsToArray(): { key: string; value: string; description: string }[] {
  return editVars.value.filter(v => v.key.trim()).map(v => ({ key: v.key.trim(), value: v.value, description: v.description || '' }))
}

async function fetchEnvironments() {
  loading.value = true
  try {
    const res: any = await environmentApi.list()
    environments.value = res.items || res || []
    
    // 自动创建「全局公共」环境（如果不存在）
    const hasGlobal = environments.value.some(e => isGlobalEnv(e))
    if (!hasGlobal) {
      try {
        await environmentApi.create({ name: '全局公共', variables: [], is_global: true })
        const refreshed = await environmentApi.list()
        environments.value = (refreshed as any) || []
      } catch { /* 可能后端不支持 is_global 字段，忽略 */ }
    }
    
    // 默认选中全局公共环境，以便用户能看到它并编辑其变量
    if (environments.value.length > 0 && !selectedEnvId.value) {
      const globalEnv = environments.value.find(e => isGlobalEnv(e))
      selectedEnvId.value = globalEnv?.id || environments.value[0].id
      syncVarsToEdit()
      fetchCertGroups()
    }
  } catch {
    message.error('加载环境失败')
  } finally {
    loading.value = false
  }
}

onMounted(fetchEnvironments)

function handleSelectEnv(envId: string) {
  selectedEnvId.value = envId
  syncVarsToEdit()
  fetchCertGroups()
}

// ============== 证书变量（给「专项测试」E2EE 用） ==============
// 一个环境下可以配多个命名证书变量(variable_key)，每个下面可以挂多个证书文件、设默认。
// 证书内容是服务端公钥证书(X.509)，公开信息，不敏感。

interface CertItem { id: string; filename: string; is_default: boolean; size: number }
interface CertGroup { variable_key: string; certs: CertItem[] }

const certGroups = ref<CertGroup[]>([])

async function fetchCertGroups() {
  if (!selectedEnvId.value) { certGroups.value = []; return }
  try {
    const res: any = await environmentApi.listCertVariables(selectedEnvId.value)
    certGroups.value = res || []
  } catch {
    message.error('加载证书变量失败')
  }
}

async function handleCertUpload(key: string, file: File): Promise<boolean> {
  if (!selectedEnvId.value || !key.trim()) {
    message.warning('请先填写证书变量名')
    return false
  }
  try {
    await environmentApi.uploadCert(selectedEnvId.value, key.trim(), file)
    message.success('证书上传成功')
    await fetchCertGroups()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '上传失败')
  }
  return false
}

async function handleSetDefaultCert(key: string, certId: string) {
  if (!selectedEnvId.value) return
  try {
    await environmentApi.setCertDefault(selectedEnvId.value, key, certId)
    message.success('已设为默认')
    await fetchCertGroups()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '设置失败')
  }
}

function confirmDeleteCert(key: string, cert: CertItem) {
  Modal.confirm({
    title: `确认删除证书 ${cert.filename}？`,
    onOk: async () => {
      if (!selectedEnvId.value) return
      try {
        await environmentApi.deleteCert(selectedEnvId.value, key, cert.id)
        message.success('已删除')
        await fetchCertGroups()
      } catch (e: any) {
        message.error(e?.response?.data?.detail || '删除失败')
      }
    },
  })
}

const newCertVarVisible = ref(false)
const newCertVarKey = ref('')

function openNewCertVarModal() {
  newCertVarKey.value = ''
  newCertVarVisible.value = true
}

function handleNewCertVarUpload(file: File) {
  handleCertUpload(newCertVarKey.value, file).then(() => {
    newCertVarVisible.value = false
  })
  return false
}

function addVariable() {
  editVars.value.push({ key: '', value: '', description: '' })
}

function removeVariable(index: number) {
  editVars.value.splice(index, 1)
}

// ===== 拖动排序:原生 HTML5 拖拽手柄列,拖完直接重排 editVars,保存时按数组顺序持久化 =====
const varDragIndex = ref(-1)
function onVarDragStart(index: number) {
  varDragIndex.value = index
}
function onVarDrop(index: number) {
  const from = varDragIndex.value
  varDragIndex.value = -1
  if (from < 0 || from === index) return
  const arr = editVars.value
  const [moved] = arr.splice(from, 1)
  arr.splice(index, 0, moved)
}
function onVarDragEnd() {
  varDragIndex.value = -1
}

const saving = ref(false)
async function handleSave() {
  if (!selectedEnv.value) return
  saving.value = true
  try {
    await environmentApi.update(selectedEnv.value.id, {
      variables: varsToArray(),
    })
    // update local cache
    selectedEnv.value.variables = varsToArray().map(v => ({ key: v.key, value: v.value, description: v.description }))
    message.success('环境变量保存成功')
  } catch (e: any) {
    message.error('保存失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    saving.value = false
  }
}

const addEnvModalVisible = ref(false)
const newEnvName = ref('')

async function handleAddEnv() {
  if (!newEnvName.value.trim()) { message.warning('请输入环境名称'); return }
  try {
    await environmentApi.create({ name: newEnvName.value.trim(), variables: [] })
    newEnvName.value = ''
    addEnvModalVisible.value = false
    message.success('环境创建成功')
    fetchEnvironments()
  } catch (e: any) {
    message.error('创建失败: ' + (e.response?.data?.detail || e.message))
  }
}

async function handleDeleteEnv(envId: string) {
  const env = environments.value.find(e => e.id === envId)
  if (env && isGlobalEnv(env)) {
    message.warning('全局公共环境不可删除')
    return
  }
  try {
    await environmentApi.delete(envId)
    if (selectedEnvId.value === envId) {
      selectedEnvId.value = environments.value[0]?.id || ''
      syncVarsToEdit()
    }
    message.success('删除成功')
    fetchEnvironments()
  } catch {
    message.error('删除失败')
  }
}

async function handleActivateEnv(envId: string) {
  try {
    await environmentApi.update(envId, { is_active: true })
    environments.value.forEach(e => { e.is_active = e.id === envId })
    message.success('已切换环境')
  } catch {
    message.error('切换失败')
  }
}

// ============ 重命名环境 ============
const renameModalVisible = ref(false)
const renameEnvId = ref('')
const renameEnvName = ref('')

function openRenameModal(env: Environment) {
  if (isGlobalEnv(env)) {
    message.warning('全局公共环境不可重命名')
    return
  }
  renameEnvId.value = env.id
  renameEnvName.value = env.name
  renameModalVisible.value = true
}

async function handleRenameEnv() {
  if (!renameEnvName.value.trim()) { message.warning('请输入环境名称'); return }
  try {
    await environmentApi.update(renameEnvId.value, { name: renameEnvName.value.trim() })
    message.success('重命名成功')
    renameModalVisible.value = false
    fetchEnvironments()
  } catch (e: any) {
    message.error('重命名失败: ' + (e.response?.data?.detail || e.message))
  }
}

// ============ 复制环境（整组变量一起复制，方便快速新建同类环境） ============
const duplicateModalVisible = ref(false)
const duplicateSourceEnv = ref<Environment | null>(null)
const duplicateEnvName = ref('')

function openDuplicateModal(env: Environment) {
  duplicateSourceEnv.value = env
  duplicateEnvName.value = `${env.name} - 副本`
  duplicateModalVisible.value = true
}

async function handleDuplicateEnv() {
  const source = duplicateSourceEnv.value
  if (!source) return
  if (!duplicateEnvName.value.trim()) { message.warning('请输入新环境名称'); return }
  try {
    await environmentApi.create({
      name: duplicateEnvName.value.trim(),
      // 变量整组复制，key/value/description 保留，去掉原来的 id（新环境要生成自己的）
      variables: (source.variables || []).map(v => ({ key: v.key, value: v.value, description: v.description })),
      // 认证配置（登录取Token）一起带过去，避免复制完还要重新配一遍
      auth_config: source.auth_config || null,
    })
    message.success(`已复制「${source.name}」为「${duplicateEnvName.value.trim()}」`)
    duplicateModalVisible.value = false
    fetchEnvironments()
  } catch (e: any) {
    message.error('复制失败: ' + (e.response?.data?.detail || e.message))
  }
}

// 环境列表操作按钮太多放不下，收进一个"更多"下拉菜单，删除需要二次确认，走 Modal.confirm
function handleEnvMenuClick(key: string, env: Environment) {
  if (key === 'rename') openRenameModal(env)
  else if (key === 'duplicate') openDuplicateModal(env)
  else if (key === 'delete') {
    Modal.confirm({
      title: `确定要删除环境「${env.name}」吗？`,
      content: '该环境下的所有变量都会一并删除',
      okText: '确定',
      okType: 'danger',
      cancelText: '取消',
      onOk: () => handleDeleteEnv(env.id),
    })
  }
}

// ============ 认证配置(登录取Token) ============
interface KVRow { key: string; value: string }

const authConfigVisible = ref(false)
const authConfigEnvId = ref('')
const authForm = ref({
  method: 'POST',
  url: '',
  headers: [] as KVRow[],
  params: [] as KVRow[],
  bodyJson: '{}',
  preScript: '',
  tokenSource: 'body',
  tokenPath: '',
  tokenExtractorType: 'jsonpath',
  targetVariable: 'token',
})
const authTesting = ref(false)
const authSaving = ref(false)
const authTestResult = ref<{ success: boolean; variable?: string; value?: string; error?: string } | null>(null)

function rowsToObject(rows: KVRow[]): Record<string, string> {
  const obj: Record<string, string> = {}
  rows.filter(r => r.key.trim()).forEach(r => { obj[r.key.trim()] = r.value })
  return obj
}

function objectToRows(obj: Record<string, any> | undefined): KVRow[] {
  return Object.entries(obj || {}).map(([key, value]) => ({ key, value: String(value) }))
}

function openAuthConfig(env: Environment) {
  authConfigEnvId.value = env.id
  const cfg = env.auth_config
  authForm.value = {
    method: cfg?.login_request?.method || 'POST',
    url: cfg?.login_request?.url || '',
    headers: objectToRows(cfg?.login_request?.headers),
    params: objectToRows(cfg?.login_request?.params),
    bodyJson: JSON.stringify(cfg?.login_request?.body || {}, null, 2),
    preScript: cfg?.login_request?.pre_script || '',
    tokenSource: cfg?.token_extractor?.source || 'body',
    tokenPath: cfg?.token_extractor?.path || '',
    tokenExtractorType: cfg?.token_extractor?.extractor_type || 'jsonpath',
    targetVariable: cfg?.target_variable || 'token',
  }
  authTestResult.value = null
  authConfigVisible.value = true
}

function addAuthHeaderRow() { authForm.value.headers.push({ key: '', value: '' }) }
function removeAuthHeaderRow(i: number) { authForm.value.headers.splice(i, 1) }
function addAuthParamRow() { authForm.value.params.push({ key: '', value: '' }) }
function removeAuthParamRow(i: number) { authForm.value.params.splice(i, 1) }

function buildAuthConfigPayload() {
  let body: any = null
  try { body = authForm.value.bodyJson.trim() ? JSON.parse(authForm.value.bodyJson) : null } catch { body = null }
  return {
    login_request: {
      method: authForm.value.method,
      url: authForm.value.url,
      headers: rowsToObject(authForm.value.headers),
      params: rowsToObject(authForm.value.params),
      body,
      body_type: 'json',
      pre_script: authForm.value.preScript || null,
    },
    token_extractor: {
      source: authForm.value.tokenSource,
      path: authForm.value.tokenPath,
      extractor_type: authForm.value.tokenExtractorType,
    },
    target_variable: authForm.value.targetVariable || 'token',
  }
}

async function testGenerateToken() {
  if (!authForm.value.url || !authForm.value.tokenPath) {
    message.warning('请填写登录接口地址和token提取路径')
    return
  }
  authTesting.value = true
  authTestResult.value = null
  try {
    const res: any = await environmentApi.generateToken(authConfigEnvId.value, buildAuthConfigPayload())
    authTestResult.value = { success: true, variable: res.variable, value: res.value }
  } catch (e: any) {
    authTestResult.value = { success: false, error: e.response?.data?.detail || e.message || '未知错误' }
  } finally {
    authTesting.value = false
  }
}

async function saveAuthConfig() {
  authSaving.value = true
  try {
    await environmentApi.update(authConfigEnvId.value, { auth_config: buildAuthConfigPayload() })
    message.success('认证配置已保存')
    authConfigVisible.value = false
    fetchEnvironments()
  } catch (e: any) {
    message.error('保存失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    authSaving.value = false
  }
}
</script>

<template>
  <div class="env-manager">
    <div class="page-header">
      <div class="header-title">
        <GlobalOutlined class="header-icon" />
        <div>
          <h2>环境变量</h2>
          <p class="header-desc">管理多套环境变量，使用 <code>{<!-- -->{变量名}}</code> 语法在接口中引用</p>
        </div>
      </div>
      <a-space>
        <a-tag v-if="activeEnv" color="green">
          <CheckCircleOutlined /> 当前: {{ activeEnv.name }}
        </a-tag>
        <a-button @click="addEnvModalVisible = true"><PlusOutlined /> 新建环境</a-button>
        <a-button type="primary" @click="handleSave" :loading="saving"><SaveOutlined /> 保存</a-button>
      </a-space>
    </div>

    <a-row :gutter="16" class="env-content-row">
      <!-- 左侧环境列表 -->
      <a-col :span="6" class="env-left-col">
        <a-card title="🌐 环境列表" size="small" class="env-list-card">
          <a-spin :spinning="loading">
            <div class="env-list">
              <div
                v-for="env in environments"
                :key="env.id"
                class="env-item"
                :class="{ active: selectedEnvId === env.id, 'is-global': isGlobalEnv(env) }"
                @click="handleSelectEnv(env.id)"
              >
                <div class="env-info">
                  <span class="env-name">
                    {{ env.name }}
                    <a-tag v-if="isGlobalEnv(env)" color="orange" size="small" style="margin-left: 4px">全局</a-tag>
                  </span>
                  <span class="env-count">{{ (env.variables || []).length }} 个变量</span>
                </div>
                <div class="env-actions">
                  <!-- 全局公共环境: 无激活/编辑按钮 -->
                  <template v-if="!isGlobalEnv(env)">
                    <a-tag v-if="env.is_active" color="success" size="small">激活</a-tag>
                    <a-button v-else type="link" size="small" @click.stop="handleActivateEnv(env.id)">激活</a-button>
                    <a-button type="text" size="small" @click.stop="openAuthConfig(env)" title="认证配置(登录取Token)">🔑</a-button>
                    <a-dropdown :trigger="['click']">
                      <a-button type="text" size="small" @click.stop>
                        <MoreOutlined />
                      </a-button>
                      <template #overlay>
                        <a-menu @click="(info: any) => handleEnvMenuClick(info.key, env)">
                          <a-menu-item key="rename">✏️ 重命名</a-menu-item>
                          <a-menu-item key="duplicate">
                            <CopyOutlined /> 复制为新环境
                          </a-menu-item>
                          <a-menu-divider />
                          <a-menu-item key="delete" danger>
                            <DeleteOutlined /> 删除
                          </a-menu-item>
                        </a-menu>
                      </template>
                    </a-dropdown>
                  </template>
                </div>
              </div>
            </div>
          </a-spin>
        </a-card>
      </a-col>

      <!-- 右侧变量编辑 -->
      <a-col :span="18" class="env-right-col">
        <a-card v-if="selectedEnv" size="small" class="var-card">
          <template #title>
            <span>📝 {{ selectedEnv.name }} - 变量编辑</span>
            <a-typography-text
              copyable
              type="secondary"
              style="font-family: monospace; font-size: 12px; margin-left: 12px; font-weight: normal"
            >
              {{ selectedEnv.id }}
            </a-typography-text>
          </template>

          <!-- 全局公共环境说明横幅 -->
          <a-alert
            v-if="isGlobalEnv(selectedEnv)"
            type="info"
            show-icon
            style="margin-bottom: 12px"
            message="全局公共变量将自动应用于所有执行，不需要在执行时选择。优先级最低，会被指定环境的同名变量覆盖。"
          >
            <template #icon><InfoCircleOutlined /></template>
          </a-alert>

          <template #extra>
            <a-button size="small" @click="addVariable"><PlusOutlined /> 添加变量</a-button>
          </template>

          <a-table :data-source="editVars" :pagination="false" :row-key="(_record: any, index: number) => index" size="small">
            <a-table-column key="drag" width="36">
              <template #default="{ index }">
                <span
                  class="drag-handle"
                  draggable="true"
                  style="cursor: move; color: #999; user-select: none"
                  title="拖动排序"
                  @dragstart="onVarDragStart(index)"
                  @dragover.prevent
                  @drop="onVarDrop(index)"
                  @dragend="onVarDragEnd"
                >☰</span>
              </template>
            </a-table-column>
            <a-table-column title="变量名" key="key">
              <template #default="{ record }">
                <a-input v-model:value="record.key" size="small" placeholder="KEY" style="font-family: monospace" />
              </template>
            </a-table-column>
            <a-table-column title="值" key="value">
              <template #default="{ record }">
                <a-input v-model:value="record.value" size="small" placeholder="VALUE" style="font-family: monospace" />
              </template>
            </a-table-column>
            <a-table-column title="变量说明" key="description" width="220">
              <template #default="{ record }">
                <a-input v-model:value="record.description" size="small" placeholder="用途说明(可选)" />
              </template>
            </a-table-column>
            <a-table-column title="操作" key="action" width="60">
              <template #default="{ index }">
                <a-popconfirm
                  title="确定要删除该变量吗？"
                  ok-text="确定"
                  cancel-text="取消"
                  @confirm="removeVariable(index)"
                >
                  <a-button type="text" size="small" danger>
                    <DeleteOutlined />
                  </a-button>
                </a-popconfirm>
              </template>
            </a-table-column>
          </a-table>

          <div class="usage-hint">
            <h4>💡 使用说明</h4>
            <p>在接口 URL、Header、Body 中使用 <code>{<!-- -->{变量名}}</code> 引用变量。</p>
            <p>优先级: 步骤变量 &gt; 场景变量 &gt; 指定环境变量 &gt; 全局公共变量</p>
            <p>拖动每行最左侧的 <code>☰</code> 手柄可调整变量顺序。</p>
          </div>
        </a-card>

        <!-- 证书变量：给「专项测试」E2EE 用，独立区域维护，不跟普通 key/value 变量混在一起 -->
        <a-card v-if="selectedEnv" title="🔐 证书变量" size="small" class="cert-card" style="margin-top: 16px">
          <template #extra>
            <a-button size="small" @click="openNewCertVarModal"><PlusOutlined /> 新增证书变量</a-button>
          </template>
          <a-alert
            type="info" show-icon style="margin-bottom: 12px; font-size: 12px"
            message="证书管理。一个环境可以配多个证书变量（比如按用途区分），每个下面能传多份证书、设默认；压测时按选中的证书变量使用其默认证书。"
          />
          <a-empty v-if="!certGroups.length" description="还没有证书变量" />
          <a-collapse v-else>
            <a-collapse-panel v-for="g in certGroups" :key="g.variable_key">
              <template #header>{{ g.variable_key }}（{{ g.certs.length }} 个证书）</template>
              <!-- 上传按钮放在面板正文里，不放 collapse 标题的 #extra——那里点击容易被
                   面板自身的展开/折叠逻辑吃掉，导致点了没反应。 -->
              <a-upload
                :file-list="[]"
                :before-upload="(f: File) => handleCertUpload(g.variable_key, f)"
                accept=".crt,.pem"
                style="margin-bottom: 8px"
              >
                <a-button size="small">继续上传</a-button>
              </a-upload>
              <a-list size="small" :data-source="g.certs">
                <template #renderItem="{ item }">
                  <a-list-item>
                    <span>{{ item.filename }}</span>
                    <span v-if="item.is_default" style="color: #52c41a; margin-left: 8px">（默认）</span>
                    <template #actions>
                      <a v-if="!item.is_default" @click="handleSetDefaultCert(g.variable_key, item.id)">设为默认</a>
                      <a style="color: #ff4d4f" @click="confirmDeleteCert(g.variable_key, item)">删除</a>
                    </template>
                  </a-list-item>
                </template>
              </a-list>
            </a-collapse-panel>
          </a-collapse>
        </a-card>
      </a-col>
    </a-row>

    <a-modal v-model:open="addEnvModalVisible" title="新建环境" @ok="handleAddEnv">
      <a-form layout="vertical">
        <a-form-item label="环境名称" required>
          <a-input v-model:value="newEnvName" placeholder="如：开发环境、测试环境" />
        </a-form-item>
      </a-form>
    </a-modal>

    <a-modal v-model:open="renameModalVisible" title="重命名环境" @ok="handleRenameEnv">
      <a-form layout="vertical">
        <a-form-item label="环境名称" required>
          <a-input v-model:value="renameEnvName" placeholder="输入新的环境名称" />
        </a-form-item>
      </a-form>
    </a-modal>

    <a-modal v-model:open="duplicateModalVisible" title="复制环境" @ok="handleDuplicateEnv">
      <a-form layout="vertical">
        <a-form-item label="新环境名称" required>
          <a-input v-model:value="duplicateEnvName" placeholder="输入新环境名称" />
        </a-form-item>
        <a-typography-text type="secondary" style="font-size: 12px">
          会把「{{ duplicateSourceEnv?.name }}」下的全部变量（{{ (duplicateSourceEnv?.variables || []).length }} 个）和认证配置原样复制到新环境，复制后两边互不影响，可以分别修改。
        </a-typography-text>
      </a-form>
    </a-modal>

    <a-modal v-model:open="newCertVarVisible" title="新增证书变量" :footer="null">
      <a-form layout="vertical">
        <a-form-item label="证书变量名">
          <a-input v-model:value="newCertVarKey" placeholder="如 e2ee_cert_primary" />
        </a-form-item>
        <a-form-item label="上传证书">
          <a-upload :file-list="[]" :before-upload="handleNewCertVarUpload" accept=".crt,.pem">
            <a-button :disabled="!newCertVarKey.trim()">选择证书文件 (.crt / .pem)</a-button>
          </a-upload>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 认证配置(登录取Token) -->
    <a-modal v-model:open="authConfigVisible" title="认证配置(登录取Token)" width="720px" :footer="null">
      <a-alert
        type="info" show-icon style="margin-bottom: 12px"
        message="登录接口地址/头/参数/请求体都可以引用 {{变量}}(本环境或全局公共变量)。调试/批量调试页勾选「执行前重新生成Token」时会跑一遍这里的登录请求,把提取到的值写回下面指定的环境变量。"
      />
      <a-form layout="vertical">
        <a-row :gutter="12">
          <a-col :span="6">
            <a-form-item label="方法">
              <a-select v-model:value="authForm.method">
                <a-select-option value="GET">GET</a-select-option>
                <a-select-option value="POST">POST</a-select-option>
                <a-select-option value="PUT">PUT</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
          <a-col :span="18">
            <a-form-item label="登录接口地址">
              <a-input v-model:value="authForm.url" placeholder="{{base_url}}/api/login" style="font-family: monospace" />
            </a-form-item>
          </a-col>
        </a-row>

        <a-form-item label="请求头">
          <div v-for="(row, i) in authForm.headers" :key="i" style="display: flex; gap: 8px; margin-bottom: 6px">
            <a-input v-model:value="row.key" placeholder="KEY" size="small" style="font-family: monospace" />
            <a-input v-model:value="row.value" placeholder="VALUE,可引用{{变量}}" size="small" style="font-family: monospace" />
            <a-button type="text" danger size="small" @click="removeAuthHeaderRow(i)"><DeleteOutlined /></a-button>
          </div>
          <a-button size="small" @click="addAuthHeaderRow"><PlusOutlined /> 添加请求头</a-button>
        </a-form-item>

        <a-form-item label="URL参数">
          <div v-for="(row, i) in authForm.params" :key="i" style="display: flex; gap: 8px; margin-bottom: 6px">
            <a-input v-model:value="row.key" placeholder="KEY" size="small" style="font-family: monospace" />
            <a-input v-model:value="row.value" placeholder="VALUE,可引用{{变量}}" size="small" style="font-family: monospace" />
            <a-button type="text" danger size="small" @click="removeAuthParamRow(i)"><DeleteOutlined /></a-button>
          </div>
          <a-button size="small" @click="addAuthParamRow"><PlusOutlined /> 添加参数</a-button>
        </a-form-item>

        <a-form-item label="请求体(JSON)">
          <MonacoEditor v-model="authForm.bodyJson" language="json" :height="120" />
        </a-form-item>

        <a-form-item label="前置脚本(可选,Python)">
          <MonacoEditor v-model="authForm.preScript" language="python" :height="140" />
          <div style="color: #8c8c8c; font-size: 12px; margin-top: 4px">
            登录接口本身也需要时间戳/签名等动态头时使用,和普通接口的前置脚本写法一致:改 <code>request.headers[...]</code>、<code>request.url</code> 等,或 <code>variables['xxx'] = ...</code> 设置变量。
          </div>
        </a-form-item>

        <a-divider orientation="left" style="font-size: 13px">Token 提取</a-divider>
        <a-row :gutter="12">
          <a-col :span="6">
            <a-form-item label="来源">
              <a-select v-model:value="authForm.tokenSource">
                <a-select-option value="body">body</a-select-option>
                <a-select-option value="header">header</a-select-option>
                <a-select-option value="status">status</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
          <a-col :span="6">
            <a-form-item label="提取方式">
              <a-select v-model:value="authForm.tokenExtractorType">
                <a-select-option value="jsonpath">jsonpath</a-select-option>
                <a-select-option value="xpath">xpath</a-select-option>
                <a-select-option value="regex">regex</a-select-option>
                <a-select-option value="header">header</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="提取路径">
              <a-input v-model:value="authForm.tokenPath" placeholder="$.data.token" style="font-family: monospace" />
            </a-form-item>
          </a-col>
        </a-row>
        <a-form-item label="写入的环境变量名">
          <a-input v-model:value="authForm.targetVariable" placeholder="token" style="font-family: monospace" />
        </a-form-item>

        <a-alert
          v-if="authTestResult"
          :type="authTestResult.success ? 'success' : 'error'"
          show-icon
          style="margin-bottom: 12px"
          :message="authTestResult.success ? `生成成功: ${authTestResult.variable} = ${authTestResult.value}` : authTestResult.error"
        />

        <a-space>
          <a-button @click="testGenerateToken" :loading="authTesting">测试生成</a-button>
          <a-button type="primary" @click="saveAuthConfig" :loading="authSaving">保存</a-button>
        </a-space>
      </a-form>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.env-manager {
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;

  .page-header {
    flex-shrink: 0;
    display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 20px;
    .header-title {
      display: flex; align-items: center; gap: 12px;
      .header-icon { font-size: 28px; color: #722ed1; background: rgba(114, 46, 209, 0.1); padding: 10px; border-radius: 10px; }
      h2 { margin: 0; font-size: 20px; font-weight: 600; }
      .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; code { background: rgba(255,255,255,0.06); padding: 2px 6px; border-radius: 3px; } }
    }
  }

  .env-content-row {
    flex: 1;
    min-height: 0;
    overflow: hidden;
  }

  .env-left-col,
  .env-right-col {
    height: 100%;
    overflow-y: auto;

    &::-webkit-scrollbar {
      width: 6px;
    }

    &::-webkit-scrollbar-thumb {
      background: rgba(255, 255, 255, 0.15);
      border-radius: 3px;
    }

    &::-webkit-scrollbar-track {
      background: transparent;
    }
  }

  .env-list-card { border-radius: 8px; }

  .env-list {
    .env-item {
      display: flex; justify-content: space-between; align-items: center;
      padding: 10px 12px; border-radius: 6px; cursor: pointer; margin-bottom: 4px;
      transition: all 0.2s;
      &:hover { background: rgba(255,255,255,0.04); }
      &.active { background: rgba(24,144,255,0.1); border-left: 3px solid #1890ff; }
      &.is-global { border-left: 3px solid #fa8c16; }
      .env-name { font-weight: 500; font-size: 13px; }
      .env-count { font-size: 11px; color: #8c8c8c; }
      .env-info { display: flex; flex-direction: column; gap: 2px; }
      .env-actions { display: flex; align-items: center; gap: 4px; }
    }
  }

  .var-card { border-radius: 8px; }

  .usage-hint {
    margin-top: 16px; padding: 12px 16px; background: rgba(24,144,255,0.06);
    border-radius: 8px; border: 1px solid rgba(24,144,255,0.15);
    h4 { margin: 0 0 8px; font-size: 13px; }
    p { margin: 0 0 4px; font-size: 12px; color: #8c8c8c; }
    code { background: rgba(255,255,255,0.06); padding: 1px 4px; border-radius: 3px; color: #1890ff; }
  }
}
</style>
