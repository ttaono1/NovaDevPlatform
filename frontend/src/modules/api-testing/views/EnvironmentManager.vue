<!--
环境变量管理页面

功能：
- 三空间隔离（基线空间 / 开发空间 / 测试空间）
- 空间切换器 SpaceSwitcher 集成
- 开发空间「我的环境」与「他人环境」分组
- 加密变量标记与脱敏打码展示
- 复制到基线空间 / 复制到我的开发空间 (模板复制)
- 证书变量管理与认证配置 (Token 提取)
-->

<script setup lang="ts">
import { ref, computed, watch, onMounted } from 'vue'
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
  LockOutlined,
  SendOutlined,
  EyeInvisibleOutlined,
  FolderOutlined,
  UserOutlined,
  SyncOutlined,
} from '@ant-design/icons-vue'
import { environmentApi } from '@/modules/api-testing/api/apiTestApi'
import MonacoEditor from '@/components/common/MonacoEditor.vue'
import { useUserStore } from '@/stores/user'
import { useSpaceStore, type SpaceType } from '@/stores/space'

interface EnvironmentVariable {
  id?: string
  key: string
  value: string
  is_encrypted?: boolean
  description?: string
}

interface Environment {
  id: string
  name: string
  description?: string
  is_active: boolean
  is_global?: boolean
  space?: SpaceType
  owner_id?: string | null
  owner_name?: string | null
  can_edit?: boolean
  can_view_secrets?: boolean
  can_refresh_token?: boolean
  variables: EnvironmentVariable[]
  auth_config?: any
}

interface EditVarItem {
  id?: string
  key: string
  value: string
  is_encrypted: boolean
  description: string
}

const userStore = useUserStore()
const currentUserId = computed(() => userStore.userInfo?.id)
const isAdmin = computed(() => userStore.role === 'admin' || !!userStore.userInfo?.is_superuser)
const isTest = computed(() => userStore.role === 'test')
const canWriteBaseline = computed(() => isAdmin.value || !!userStore.hasPermission('api:asset:baseline:edit'))
const canCopyToBaseline = computed(() => canWriteBaseline.value || (isTest.value && currentSpace.value === 'test'))
const canWriteTest = computed(() => isAdmin.value || isTest.value || !!userStore.hasPermission('api:asset:test:edit'))

const spaceStore = useSpaceStore()
const currentSpace = computed<SpaceType>({
  get: () => spaceStore.currentSpace,
  set: (v: SpaceType) => spaceStore.setSpace(v),
})
const loading = ref(false)
const environments = ref<Environment[]>([])
const selectedEnvId = ref('')

/** 判断是否是全局公共环境 */
function isGlobalEnv(env: Environment): boolean {
  return !!(env.is_global || env.name.startsWith('全局公共'))
}

const selectedEnv = computed(() => environments.value.find(e => e.id === selectedEnvId.value))
const activeEnv = computed(() => environments.value.find(e => e.is_active && !isGlobalEnv(e)))

// 开发空间分组（优先按 owner_id === currentUserId，兜底按 owner_name === username 兼容集成环境首次加载）
function isMyDevEnv(env: Environment): boolean {
  if (currentUserId.value && env.owner_id) {
    return env.owner_id === currentUserId.value
  }
  const uname = userStore.userInfo?.username
  if (uname && env.owner_name) {
    return env.owner_name === uname
  }
  return false
}

const myDevEnvs = computed(() => {
  if (currentSpace.value !== 'dev') return environments.value
  return environments.value.filter(isMyDevEnv)
})

const othersDevEnvsByOwner = computed(() => {
  if (currentSpace.value !== 'dev') return []
  // 过滤掉他人名下自动惰性创建的空「全局公共环境」(0 个变量)，减少无效噪音
  const others = environments.value.filter(
    e => !isMyDevEnv(e) && !(isGlobalEnv(e) && (e.variables || []).length === 0)
  )
  const map = new Map<string, { owner_id: string; owner_name: string; envs: Environment[] }>()
  for (const env of others) {
    const oId = env.owner_id || 'unknown'
    const oName = env.owner_name || '其他用户'
    if (!map.has(oId)) {
      map.set(oId, { owner_id: oId, owner_name: oName, envs: [] })
    }
    map.get(oId)!.envs.push(env)
  }
  return Array.from(map.values())
})

// 他人环境外层整体默认折叠，避免开发空间左侧列表过长
const showOthersDevEnvs = ref(false)

// 他人环境折叠状态（localStorage 持久化）
const expandedOwners = ref<string[]>(
  JSON.parse(localStorage.getItem('agy_env_expanded_owners') || '[]')
)

watch(expandedOwners, (val) => {
  localStorage.setItem('agy_env_expanded_owners', JSON.stringify(val))
}, { deep: true })

// 将 variables 数组转为编辑用的数组
const editVars = ref<EditVarItem[]>([])

function syncVarsToEdit() {
  if (!selectedEnv.value) { editVars.value = []; return }
  const vars = selectedEnv.value.variables || []
  editVars.value = vars.map(v => ({
    id: v.id,
    key: v.key,
    value: v.value,
    is_encrypted: !!v.is_encrypted,
    description: v.description || '',
  }))
}

function varsToArray(): { key: string; value: string; is_encrypted: boolean; description: string }[] {
  return editVars.value.filter(v => v.key.trim()).map(v => ({
    key: v.key.trim(),
    value: v.value,
    is_encrypted: !!v.is_encrypted,
    description: v.description || '',
  }))
}

async function fetchEnvironments() {
  loading.value = true
  try {
    const res: any = await environmentApi.list({ space: currentSpace.value })
    environments.value = res.items || res || []

    // 默认选中（dev 空间优先从「我的环境」挑选，避免误选到他人最早创建的只读全局环境）
    if (environments.value.length > 0) {
      if (!selectedEnvId.value || !environments.value.some(e => e.id === selectedEnvId.value)) {
        const pool = currentSpace.value === 'dev' && myDevEnvs.value.length > 0 ? myDevEnvs.value : environments.value
        const globalEnv = pool.find(e => isGlobalEnv(e))
        selectedEnvId.value = globalEnv?.id || pool[0].id
      }
      syncVarsToEdit()
      fetchCertGroups()
    } else {
      selectedEnvId.value = ''
      editVars.value = []
      certGroups.value = []
    }
  } catch {
    message.error('加载环境失败')
  } finally {
    loading.value = false
  }
}

watch(currentSpace, () => {
  selectedEnvId.value = ''
  fetchEnvironments()
})

onMounted(fetchEnvironments)

function handleSelectEnv(envId: string) {
  selectedEnvId.value = envId
  syncVarsToEdit()
  fetchCertGroups()
}

// ============== 证书变量 ==============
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
  editVars.value.push({ key: '', value: '', is_encrypted: false, description: '' })
}

function removeVariable(index: number) {
  editVars.value.splice(index, 1)
}

// 拖动排序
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
    message.success('环境变量保存成功')
    await fetchEnvironments()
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
    await environmentApi.create({
      name: newEnvName.value.trim(),
      variables: [],
      space: currentSpace.value,
    })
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
  } catch (e: any) {
    message.error('删除失败: ' + (e.response?.data?.detail || e.message))
  }
}

async function handleActivateEnv(envId: string) {
  try {
    await environmentApi.update(envId, { is_active: true })
    environments.value.forEach(e => { e.is_active = e.id === envId })
    message.success('已切换当前空间激活环境')
  } catch (e: any) {
    message.error('切换失败: ' + (e.response?.data?.detail || e.message))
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

// ============ 同空间复制环境 ============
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
    await environmentApi.copyEnvironment(source.id, {
      target_space: currentSpace.value,
      name: duplicateEnvName.value.trim(),
    })
    message.success(`已复制「${source.name}」为「${duplicateEnvName.value.trim()}」`)
    duplicateModalVisible.value = false
    fetchEnvironments()
  } catch (e: any) {
    message.error('复制失败: ' + (e.response?.data?.detail || e.message))
  }
}

// ============ 跨空间复制：模板拷贝到我的开发空间 ============
const copyToDevModalVisible = ref(false)
const copyToDevName = ref('')
const copyToDevSource = ref<Environment | null>(null)

function openCopyToDevModal(env: Environment) {
  copyToDevSource.value = env
  copyToDevName.value = `${env.name} (草稿副本)`
  copyToDevModalVisible.value = true
}

async function handleCopyToDev() {
  if (!copyToDevSource.value) return
  if (!copyToDevName.value.trim()) { message.warning('请输入环境名称'); return }
  try {
    await environmentApi.copyEnvironment(copyToDevSource.value.id, {
      target_space: 'dev',
      name: copyToDevName.value.trim(),
    })
    message.success('已复制到我的开发空间')
    copyToDevModalVisible.value = false
    if (currentSpace.value === 'dev') {
      await fetchEnvironments()
    } else {
      currentSpace.value = 'dev'
    }
  } catch (e: any) {
    message.error('复制失败: ' + (e.response?.data?.detail || e.message))
  }
}

// ============ 跨空间复制：整套/变量复制到基线或测试空间 ============
type CopyTargetSpace = 'baseline' | 'test'
const copyToSpaceModalVisible = ref(false)
const copyToSpaceTarget = ref<CopyTargetSpace>('baseline')
const copyToSpaceType = ref<'all' | 'variables'>('all')
const copyToSpaceName = ref('')
const copyToSpaceTargetEnvId = ref('')
const copyToSpaceSelectedKeys = ref<string[]>([])
const copyToSpaceWithValue = ref(true)
const targetSpaceEnvs = ref<Environment[]>([])
const loadingTargetSpaceEnvs = ref(false)

const targetSpaceLabel = computed(() => (copyToSpaceTarget.value === 'baseline' ? '基线' : '测试'))

const targetEnvExistingKeySet = computed<Set<string>>(() => {
  const targetEnv = targetSpaceEnvs.value.find(e => e.id === copyToSpaceTargetEnvId.value)
  return new Set((targetEnv?.variables || []).map(v => v.key))
})

function selectNewCopyKeys() {
  const keys = (selectedEnv.value?.variables || []).map(v => v.key)
  copyToSpaceSelectedKeys.value = keys.filter(k => !targetEnvExistingKeySet.value.has(k))
}

function selectAllCopyKeys() {
  copyToSpaceSelectedKeys.value = (selectedEnv.value?.variables || []).map(v => v.key)
}

function clearCopyKeys() {
  copyToSpaceSelectedKeys.value = []
}

watch(copyToSpaceTargetEnvId, () => {
  if (copyToSpaceModalVisible.value) {
    selectNewCopyKeys()
  }
})

async function openCopyToTargetSpaceModal(targetSpace: CopyTargetSpace) {
  if (!selectedEnv.value) return
  copyToSpaceTarget.value = targetSpace
  copyToSpaceType.value = isGlobalEnv(selectedEnv.value) ? 'variables' : 'all'
  copyToSpaceName.value = selectedEnv.value.name
  copyToSpaceTargetEnvId.value = ''
  copyToSpaceSelectedKeys.value = []
  copyToSpaceWithValue.value = true
  copyToSpaceModalVisible.value = true

  loadingTargetSpaceEnvs.value = true
  try {
    const res: any = await environmentApi.list({ space: targetSpace })
    targetSpaceEnvs.value = res.items || res || []
    if (targetSpaceEnvs.value.length > 0) {
      copyToSpaceTargetEnvId.value = targetSpaceEnvs.value[0].id
    }
    selectNewCopyKeys()
  } catch {
    targetSpaceEnvs.value = []
  } finally {
    loadingTargetSpaceEnvs.value = false
  }
}

function openCopyToBaselineModal() {
  return openCopyToTargetSpaceModal('baseline')
}

function openCopyToTestModal() {
  return openCopyToTargetSpaceModal('test')
}

async function handleCopyToTargetSpace() {
  if (!selectedEnv.value) return
  const targetSpace = copyToSpaceTarget.value
  const label = targetSpaceLabel.value
  try {
    if (copyToSpaceType.value === 'all') {
      const targetName = copyToSpaceName.value.trim()
      if (!targetName) {
        message.warning(`请输入${label}环境名称`)
        return
      }
      const existingSameName = targetSpaceEnvs.value.find(
        e => !isGlobalEnv(e) && e.name.trim() === targetName
      )
      if (existingSameName) {
        Modal.confirm({
          title: `${label}空间已存在同名环境「${targetName}」`,
          content: `确认合并更新该${label}环境的变量与认证配置吗？（同名变量将被覆盖，新增变量将追加）`,
          okText: '确认合并更新',
          cancelText: '取消',
          onOk: async () => {
            try {
              const res: any = await environmentApi.copyEnvironment(selectedEnv.value!.id, {
                target_space: targetSpace,
                merge_into_env_id: existingSameName.id,
              })
              const skipped = res?.skipped_value_keys || []
              message.success(
                skipped.length
                  ? `已合并更新到${label}环境（${skipped.length} 个无权查看的加密变量仅复制了变量名）`
                  : `已合并更新到${label}环境`
              )
              copyToSpaceModalVisible.value = false
            } catch (err: any) {
              message.error(`合并到${label}失败: ` + (err.response?.data?.detail || err.message))
            }
          },
        })
        return
      }
      const res: any = await environmentApi.copyEnvironment(selectedEnv.value.id, {
        target_space: targetSpace,
        name: targetName,
      })
      const skipped = res?.skipped_value_keys || []
      message.success(
        skipped.length
          ? `已复制整套环境到${label}空间（${skipped.length} 个无权查看的加密变量仅复制了变量名）`
          : `已复制整套环境到${label}空间`
      )
      copyToSpaceModalVisible.value = false
    } else {
      if (!copyToSpaceTargetEnvId.value) {
        message.warning(`请选择目标${label}环境`)
        return
      }
      if (copyToSpaceSelectedKeys.value.length === 0) {
        message.warning('请勾选至少一个变量')
        return
      }
      const targetEnv = targetSpaceEnvs.value.find(e => e.id === copyToSpaceTargetEnvId.value)
      const targetKeys = new Set((targetEnv?.variables || []).map(v => v.key))
      const conflictKeys = copyToSpaceSelectedKeys.value.filter(k => targetKeys.has(k))

      const doCopyVars = async () => {
        try {
          const res: any = await environmentApi.copyVariables(selectedEnv.value!.id, {
            target_env_id: copyToSpaceTargetEnvId.value,
            keys: copyToSpaceSelectedKeys.value,
            with_value: copyToSpaceWithValue.value,
          })
          const skipped = res?.skipped_value_keys || []
          message.success(
            skipped.length
              ? `变量已复制到${label}环境（${skipped.length} 个无权查看的加密变量仅复制了变量名）`
              : `变量已复制到${label}环境`
          )
          copyToSpaceModalVisible.value = false
        } catch (err: any) {
          message.error(`复制到${label}失败: ` + (err.response?.data?.detail || err.message))
        }
      }

      if (copyToSpaceWithValue.value && conflictKeys.length > 0) {
        Modal.confirm({
          title: `目标${label}环境已存在同名变量`,
          content: `以下变量在「${targetEnv?.name}」中已存在，确认用当前源值覆盖吗？(${conflictKeys.join(', ')})`,
          okText: '确认覆盖',
          cancelText: '取消',
          onOk: doCopyVars,
        })
        return
      }
      await doCopyVars()
    }
  } catch (e: any) {
    message.error(`复制到${label}失败: ` + (e.response?.data?.detail || e.message))
  }
}

function handleEnvMenuClick(key: string, env: Environment) {
  if (key === 'rename') openRenameModal(env)
  else if (key === 'duplicate') openDuplicateModal(env)
  else if (key === 'copyToDev') openCopyToDevModal(env)
  else if (key === 'copyToBaseline') {
    handleSelectEnv(env.id)
    openCopyToBaselineModal()
  }
  else if (key === 'copyToTest') {
    handleSelectEnv(env.id)
    openCopyToTestModal()
  }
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
const authViewMode = ref<'form' | 'json'>('form')
const authJsonText = ref('')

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
  authViewMode.value = 'form'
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

function applyAuthConfigFromObject(obj: any) {
  const lr = obj?.login_request || {}
  const te = obj?.token_extractor || {}
  authForm.value = {
    method: lr.method || 'POST',
    url: lr.url || '',
    headers: objectToRows(lr.headers),
    params: objectToRows(lr.params),
    bodyJson: lr.body ? JSON.stringify(lr.body, null, 2) : '{}',
    preScript: lr.pre_script || '',
    tokenSource: te.source || 'body',
    tokenPath: te.path || '',
    tokenExtractorType: te.extractor_type || 'jsonpath',
    targetVariable: obj?.target_variable || 'token',
  }
}

function onAuthViewModeChange() {
  if (authViewMode.value === 'json') {
    authJsonText.value = JSON.stringify(buildAuthConfigPayload(), null, 2)
  } else {
    try {
      applyAuthConfigFromObject(JSON.parse(authJsonText.value))
    } catch (e: any) {
      message.error('认证配置 JSON 格式错误: ' + (e?.message || e))
      authViewMode.value = 'json'
    }
  }
}

function syncAuthFormFromJson(): boolean {
  if (authViewMode.value !== 'json') return true
  try {
    applyAuthConfigFromObject(JSON.parse(authJsonText.value))
    return true
  } catch (e: any) {
    message.error('认证配置 JSON 格式错误: ' + (e?.message || e))
    return false
  }
}

async function testGenerateToken() {
  if (!syncAuthFormFromJson()) return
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
  if (!syncAuthFormFromJson()) return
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

const refreshingTokenId = ref<string | null>(null)
async function handleQuickRefreshToken(env: Environment) {
  refreshingTokenId.value = env.id
  try {
    const res: any = await environmentApi.generateToken(env.id)
    message.success(`已刷新「${env.name}」的 ${res?.variable || 'token'}`)
    await fetchEnvironments()
  } catch (e: any) {
    message.error('刷新 Token 失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    refreshingTokenId.value = null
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
          <CheckCircleOutlined /> 当前激活: {{ activeEnv.name }}
        </a-tag>
        <a-button
          v-if="selectedEnv && !isGlobalEnv(selectedEnv) && (currentSpace !== 'dev' || !isMyDevEnv(selectedEnv))"
          @click="openCopyToDevModal(selectedEnv)"
        >
          <CopyOutlined /> 复制到我的开发空间
        </a-button>
        <a-button
          v-if="selectedEnv && canCopyToBaseline && currentSpace !== 'baseline'"
          @click="openCopyToBaselineModal"
        >
          <SendOutlined /> 复制到基线
        </a-button>
        <a-button
          v-if="selectedEnv && canWriteTest && currentSpace !== 'test'"
          @click="openCopyToTestModal"
        >
          <SendOutlined /> 复制到测试空间
        </a-button>
        <a-button
          v-if="currentSpace === 'dev' || (currentSpace === 'test' && canWriteTest) || (currentSpace === 'baseline' && canWriteBaseline)"
          @click="addEnvModalVisible = true"
        >
          <PlusOutlined /> 新建环境
        </a-button>
        <a-button
          type="primary"
          @click="handleSave"
          :loading="saving"
          :disabled="!selectedEnv?.can_edit"
        >
          <SaveOutlined /> 保存
        </a-button>
      </a-space>
    </div>

    <a-row :gutter="16" class="env-content-row">
      <!-- 左侧环境列表 -->
      <a-col :span="6" class="env-left-col">
        <a-card size="small" class="env-list-card">
          <template #title>
            <div style="display: flex; justify-content: space-between; align-items: center">
              <span>🌐 环境列表</span>
              <a-tag color="blue" size="small">{{ environments.length }} 个环境</a-tag>
            </div>
          </template>

          <a-spin :spinning="loading">
            <!-- 场景 A：非 dev 空间（baseline / test），平铺展示 -->
            <div v-if="currentSpace !== 'dev'" class="env-list">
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
                    <a-tag v-if="!env.can_edit" color="default" size="small" style="margin-left: 4px">
                      <LockOutlined /> 只读
                    </a-tag>
                  </span>
                  <span class="env-count">{{ (env.variables || []).length }} 个变量</span>
                </div>
                <div class="env-actions">
                  <template v-if="!isGlobalEnv(env)">
                    <a-tag v-if="env.is_active" color="success" size="small">激活</a-tag>
                    <a-button
                      v-else-if="env.can_edit"
                      type="link"
                      size="small"
                      @click.stop="handleActivateEnv(env.id)"
                    >
                      激活
                    </a-button>
                    <a-button
                      v-if="env.can_edit"
                      type="text"
                      size="small"
                      @click.stop="openAuthConfig(env)"
                      title="认证配置(登录取Token)"
                    >
                      🔑
                    </a-button>
                    <a-button
                      v-else-if="env.can_refresh_token"
                      type="text"
                      size="small"
                      :loading="refreshingTokenId === env.id"
                      @click.stop="handleQuickRefreshToken(env)"
                      title="刷新Token(执行预设登录配置)"
                    >
                      <SyncOutlined />
                    </a-button>
                    <a-dropdown :trigger="['click']">
                      <a-button type="text" size="small" @click.stop>
                        <MoreOutlined />
                      </a-button>
                      <template #overlay>
                        <a-menu @click="(info: any) => handleEnvMenuClick(info.key, env)">
                          <a-menu-item v-if="env.can_edit" key="rename">✏️ 重命名</a-menu-item>
                          <a-menu-item v-if="env.can_edit" key="duplicate"><CopyOutlined /> 同空间复制</a-menu-item>
                          <a-menu-item key="copyToDev"><CopyOutlined /> 复制到我的开发空间</a-menu-item>
                          <a-menu-item v-if="canCopyToBaseline && currentSpace !== 'baseline'" key="copyToBaseline">
                            <SendOutlined /> 复制到基线
                          </a-menu-item>
                          <a-menu-item v-if="canWriteTest && currentSpace !== 'test'" key="copyToTest">
                            <SendOutlined /> 复制到测试空间
                          </a-menu-item>
                          <a-menu-divider v-if="env.can_edit" />
                          <a-menu-item v-if="env.can_edit" key="delete" danger>
                            <DeleteOutlined /> 删除
                          </a-menu-item>
                        </a-menu>
                      </template>
                    </a-dropdown>
                  </template>
                </div>
              </div>
            </div>

            <!-- 场景 B：dev 空间，区分「我的环境」和「他人环境」 -->
            <div v-else class="dev-env-groups">
              <!-- 1. 我的环境 -->
              <div class="group-header">
                <UserOutlined /> 我的环境 ({{ myDevEnvs.length }})
              </div>
              <div class="env-list">
                <div
                  v-for="env in myDevEnvs"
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
                            <a-menu-item key="duplicate"><CopyOutlined /> 复制环境</a-menu-item>
                            <a-menu-item v-if="canCopyToBaseline" key="copyToBaseline"><SendOutlined /> 复制到基线</a-menu-item>
                            <a-menu-item v-if="canWriteTest" key="copyToTest"><SendOutlined /> 复制到测试空间</a-menu-item>
                            <a-menu-divider />
                            <a-menu-item key="delete" danger><DeleteOutlined /> 删除</a-menu-item>
                          </a-menu>
                        </template>
                      </a-dropdown>
                    </template>
                  </div>
                </div>
              </div>

              <!-- 2. 他人环境 (默认整体折叠，按 owner 分组) -->
              <div v-if="othersDevEnvsByOwner.length > 0" style="margin-top: 16px">
                <div
                  class="group-header"
                  style="color: #8c8c8c; cursor: pointer; display: flex; align-items: center; justify-content: space-between; user-select: none"
                  @click="showOthersDevEnvs = !showOthersDevEnvs"
                >
                  <span><FolderOutlined /> 他人环境 (只读 · {{ othersDevEnvsByOwner.length }} 人)</span>
                  <span style="font-size: 11px">{{ showOthersDevEnvs ? '收起 ▾' : '展开 ▸' }}</span>
                </div>
                <a-collapse v-show="showOthersDevEnvs" v-model:activeKey="expandedOwners" ghost size="small">
                  <a-collapse-panel
                    v-for="grp in othersDevEnvsByOwner"
                    :key="grp.owner_id"
                    :header="`${grp.owner_name} (${grp.envs.length})`"
                  >
                    <div class="env-list">
                      <div
                        v-for="env in grp.envs"
                        :key="env.id"
                        class="env-item is-readonly"
                        :class="{ active: selectedEnvId === env.id }"
                        @click="handleSelectEnv(env.id)"
                      >
                        <div class="env-info">
                          <span class="env-name">
                            {{ env.name }}
                            <a-tag v-if="isGlobalEnv(env)" color="orange" size="small" style="margin-left: 4px">全局</a-tag>
                            <a-tag color="default" size="small" style="margin-left: 4px"><LockOutlined /> 只读</a-tag>
                          </span>
                          <span class="env-count">{{ (env.variables || []).length }} 个变量</span>
                        </div>
                        <div class="env-actions">
                          <a-button
                            type="link"
                            size="small"
                            @click.stop="openCopyToDevModal(env)"
                            title="复制到我的开发空间"
                          >
                            <CopyOutlined /> 复制
                          </a-button>
                        </div>
                      </div>
                    </div>
                  </a-collapse-panel>
                </a-collapse>
              </div>
            </div>
          </a-spin>
        </a-card>
      </a-col>

      <!-- 右侧变量编辑 -->
      <a-col :span="18" class="env-right-col">
        <a-card v-if="selectedEnv" size="small" class="var-card">
          <template #title>
            <div style="display: flex; align-items: center; gap: 8px">
              <span>📝 {{ selectedEnv.name }} - 变量列表</span>
              <a-tag v-if="!selectedEnv.can_edit" color="orange"><LockOutlined /> 只读模式</a-tag>
              <a-tag v-else color="green">可编辑</a-tag>
              <a-typography-text
                copyable
                type="secondary"
                style="font-family: monospace; font-size: 12px; margin-left: 12px; font-weight: normal"
              >
                {{ selectedEnv.id }}
              </a-typography-text>
            </div>
          </template>

          <!-- 只读提示横幅 -->
          <a-alert
            v-if="!selectedEnv.can_edit"
            type="warning"
            show-icon
            style="margin-bottom: 12px"
            message="当前环境为只读模式（他人环境或无写权限空间）。敏感加密变量已打码脱敏为 ****。如需自定义，请点击上方「复制到我的开发空间」作为模板使用。"
          />

          <!-- 全局公共环境说明横幅 -->
          <a-alert
            v-if="isGlobalEnv(selectedEnv)"
            type="info"
            show-icon
            style="margin-bottom: 12px"
            message="当前为本空间的全局公共环境。变量将自动应用于同空间的所有执行，不需要在执行时单独选择。优先级低于指定环境的同名变量。"
          >
            <template #icon><InfoCircleOutlined /></template>
          </a-alert>

          <template #extra>
            <a-space>
              <a-button
                v-if="selectedEnv.can_refresh_token && !selectedEnv.can_edit"
                size="small"
                :loading="refreshingTokenId === selectedEnv.id"
                @click="handleQuickRefreshToken(selectedEnv)"
              >
                <SyncOutlined /> 刷新 Token
              </a-button>
              <a-button
                v-if="selectedEnv.can_edit"
                size="small"
                @click="addVariable"
              >
                <PlusOutlined /> 添加变量
              </a-button>
            </a-space>
          </template>

          <a-table
            :data-source="editVars"
            :pagination="false"
            :row-key="(_record: any, index: number) => index"
            size="small"
          >
            <a-table-column v-if="selectedEnv.can_edit" key="drag" width="36">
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

            <a-table-column title="变量名 (Key)" key="key" width="220">
              <template #default="{ record }">
                <a-input
                  v-model:value="record.key"
                  :disabled="!selectedEnv?.can_edit"
                  size="small"
                  placeholder="KEY"
                  style="font-family: monospace"
                />
              </template>
            </a-table-column>

            <a-table-column title="变量值 (Value)" key="value">
              <template #default="{ record }">
                <div style="display: flex; align-items: center; gap: 6px">
                  <a-input
                    v-model:value="record.value"
                    :disabled="!selectedEnv?.can_edit || (record.is_encrypted && record.value === '****')"
                    size="small"
                    :placeholder="record.is_encrypted && record.value === '****' ? '(已脱敏打码)' : 'VALUE'"
                    style="font-family: monospace; flex: 1"
                  />
                  <a-tag v-if="record.is_encrypted && record.value === '****'" color="orange" size="small">
                    <EyeInvisibleOutlined /> 脱敏
                  </a-tag>
                </div>
              </template>
            </a-table-column>

            <a-table-column title="敏感加密" key="is_encrypted" width="100">
              <template #default="{ record }">
                <a-checkbox
                  v-model:checked="record.is_encrypted"
                  :disabled="!selectedEnv?.can_edit"
                >
                  <span style="font-size: 12px">加密</span>
                </a-checkbox>
              </template>
            </a-table-column>

            <a-table-column title="变量说明" key="description" width="200">
              <template #default="{ record }">
                <a-input
                  v-model:value="record.description"
                  :disabled="!selectedEnv?.can_edit"
                  size="small"
                  placeholder="用途说明(可选)"
                />
              </template>
            </a-table-column>

            <a-table-column v-if="selectedEnv.can_edit" title="操作" key="action" width="60">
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
            <p>勾选「敏感加密」的变量只对空间授权者展示真值，他人只读查看及执行历史快照均打码为 <code>****</code>。</p>
          </div>
        </a-card>

        <!-- 证书变量 -->
        <a-card v-if="selectedEnv" title="🔐 证书变量" size="small" class="cert-card" style="margin-top: 16px">
          <template #extra>
            <a-button
              v-if="selectedEnv.can_edit"
              size="small"
              @click="openNewCertVarModal"
            >
              <PlusOutlined /> 新增证书变量
            </a-button>
          </template>
          <a-alert
            type="info" show-icon style="margin-bottom: 12px; font-size: 12px"
            message="证书管理。一个环境可以配多个证书变量（比如按用途区分），每个下面能传多份证书、设默认；专项测试时按选中的证书变量使用其默认证书。"
          />
          <a-empty v-if="!certGroups.length" description="还没有证书变量" />
          <a-collapse v-else>
            <a-collapse-panel v-for="g in certGroups" :key="g.variable_key">
              <template #header>{{ g.variable_key }}（{{ g.certs.length }} 个证书）</template>
              <a-upload
                v-if="selectedEnv.can_edit"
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
                    <template #actions v-if="selectedEnv.can_edit">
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

    <!-- 新建环境 Modal -->
    <a-modal v-model:open="addEnvModalVisible" title="新建环境" @ok="handleAddEnv">
      <a-form layout="vertical">
        <a-form-item label="当前目标空间">
          <a-tag color="blue">{{ currentSpace === 'baseline' ? '基线空间' : currentSpace === 'dev' ? '开发空间 (我的)' : '测试空间' }}</a-tag>
        </a-form-item>
        <a-form-item label="环境名称" required>
          <a-input v-model:value="newEnvName" placeholder="如：测试环境、预发环境" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 重命名 Modal -->
    <a-modal v-model:open="renameModalVisible" title="重命名环境" @ok="handleRenameEnv">
      <a-form layout="vertical">
        <a-form-item label="环境名称" required>
          <a-input v-model:value="renameEnvName" placeholder="输入新的环境名称" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 同空间复制 Modal -->
    <a-modal v-model:open="duplicateModalVisible" title="复制环境" @ok="handleDuplicateEnv">
      <a-form layout="vertical">
        <a-form-item label="新环境名称" required>
          <a-input v-model:value="duplicateEnvName" placeholder="输入新环境名称" />
        </a-form-item>
        <a-typography-text type="secondary" style="font-size: 12px">
          会把「{{ duplicateSourceEnv?.name }}」下的全部变量与认证配置复制到当前空间的新环境中。
        </a-typography-text>
      </a-form>
    </a-modal>

    <!-- 复制到我的开发空间 Modal -->
    <a-modal v-model:open="copyToDevModalVisible" title="复制到我的开发空间 (模板拷贝)" @ok="handleCopyToDev">
      <a-form layout="vertical">
        <a-form-item label="源环境">
          <span>{{ copyToDevSource?.name }} ({{ copyToDevSource?.space }} 空间)</span>
        </a-form-item>
        <a-form-item label="新环境名称 (我的开发空间)" required>
          <a-input v-model:value="copyToDevName" placeholder="输入开发空间新环境名称" />
        </a-form-item>
        <a-typography-text type="secondary" style="font-size: 12px">
          将把源环境变量作为模板复制到您的个人开发空间中。若源环境包含无权查看的加密变量，将只带变量名不带敏感值。
        </a-typography-text>
      </a-form>
    </a-modal>

    <!-- 复制到基线/测试空间 Modal -->
    <a-modal
      v-model:open="copyToSpaceModalVisible"
      :title="`复制到${targetSpaceLabel}空间`"
      width="600px"
      @ok="handleCopyToTargetSpace"
    >
      <a-form layout="vertical">
        <a-form-item label="复制粒度">
          <a-radio-group v-model:value="copyToSpaceType">
            <a-radio value="all" :disabled="selectedEnv ? isGlobalEnv(selectedEnv) : false">整套环境新建/覆盖</a-radio>
            <a-radio value="variables">挑选变量合入{{ targetSpaceLabel }}已有环境</a-radio>
          </a-radio-group>
        </a-form-item>

        <template v-if="copyToSpaceType === 'all'">
          <a-form-item :label="`${targetSpaceLabel}环境名称`" required>
            <a-input v-model:value="copyToSpaceName" :placeholder="`如：${targetSpaceLabel}标准环境`" />
          </a-form-item>
          <a-alert
            type="info"
            show-icon
            style="font-size: 12px"
            :message="`若${targetSpaceLabel}空间已存在同名环境，将提示确认后合并更新其变量；若不存在则新建。`"
          />
        </template>

        <template v-else>
          <a-form-item :label="`目标${targetSpaceLabel}环境`" required>
            <a-select v-model:value="copyToSpaceTargetEnvId" :loading="loadingTargetSpaceEnvs">
              <a-select-option v-for="b in targetSpaceEnvs" :key="b.id" :value="b.id">
                {{ b.name }}{{ isGlobalEnv(b) ? ' (全局公共)' : '' }}
              </a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item>
            <template #label>
              <div style="display: flex; align-items: center; justify-content: space-between; width: 100%; gap: 12px">
                <span>勾选要复制的变量（默认仅勾选目标环境没有的新增变量）</span>
                <a-space size="small">
                  <a-button type="link" size="small" style="padding: 0" @click="selectNewCopyKeys">仅选新增</a-button>
                  <a-button type="link" size="small" style="padding: 0" @click="selectAllCopyKeys">全选</a-button>
                  <a-button type="link" size="small" style="padding: 0" @click="clearCopyKeys">清空</a-button>
                </a-space>
              </div>
            </template>
            <a-checkbox-group v-model:value="copyToSpaceSelectedKeys" style="width: 100%; max-height: 260px; overflow-y: auto">
              <div v-for="v in (selectedEnv?.variables || [])" :key="v.key" style="margin-bottom: 4px">
                <a-checkbox :value="v.key">
                  <span style="font-family: monospace">{{ v.key }}</span>
                  <a-tag
                    v-if="targetEnvExistingKeySet.has(v.key)"
                    color="default"
                    size="small"
                    style="margin-left: 8px; color: #8c8c8c"
                  >
                    已存在
                  </a-tag>
                  <a-tag v-else color="green" size="small" style="margin-left: 8px">新增</a-tag>
                  <span v-if="v.description" style="color: #8c8c8c; margin-left: 4px">({{ v.description }})</span>
                </a-checkbox>
              </div>
            </a-checkbox-group>
          </a-form-item>
          <a-form-item>
            <a-checkbox v-model:checked="copyToSpaceWithValue">
              同时复制变量值（取消勾选则仅复制变量名作为空值占位）
            </a-checkbox>
          </a-form-item>
        </template>
      </a-form>
    </a-modal>

    <!-- 新增证书变量 Modal -->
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

    <!-- 认证配置(登录取Token) Modal -->
    <a-modal v-model:open="authConfigVisible" title="认证配置(登录取Token)" width="720px" :footer="null">
      <a-alert
        type="info" show-icon style="margin-bottom: 12px"
        message="登录接口地址/头/参数/请求体都可以引用 {{变量}}(本环境或全局公共变量)。调试/批量调试页勾选「执行前重新生成Token」时会跑一遍这里的登录请求,把提取到的值写回下面指定的环境变量。"
      />
      <a-radio-group v-model:value="authViewMode" @change="onAuthViewModeChange" size="small" button-style="solid" style="margin-bottom: 12px">
        <a-radio-button value="form">表单</a-radio-button>
        <a-radio-button value="json">JSON</a-radio-button>
      </a-radio-group>
      <a-form layout="vertical">
        <template v-if="authViewMode === 'form'">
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
        </template>
        <template v-else>
          <a-form-item label="认证配置 JSON">
            <MonacoEditor v-model="authJsonText" language="json" :height="420" />
          </a-form-item>
          <a-alert type="info" show-icon style="margin-bottom: 12px" message="可直接粘贴从其他地方复制的认证配置 JSON;切回「表单」会自动解析回填。" />
        </template>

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

  .group-header {
    font-size: 12px;
    font-weight: 600;
    color: #1890ff;
    margin: 8px 0 6px 4px;
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .env-list {
    .env-item {
      display: flex; justify-content: space-between; align-items: center;
      padding: 10px 12px; border-radius: 6px; cursor: pointer; margin-bottom: 4px;
      transition: all 0.2s;
      &:hover { background: rgba(255,255,255,0.04); }
      &.active { background: rgba(24,144,255,0.1); border-left: 3px solid #1890ff; }
      &.is-global { border-left: 3px solid #fa8c16; }
      &.is-readonly { opacity: 0.85; }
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
