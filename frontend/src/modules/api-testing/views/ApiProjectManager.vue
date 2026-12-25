<!--
接口资产管理页面

功能：
- 左侧侧边栏支持 Tab 切换："按项目筛选" / "按模块筛选"
- 按项目筛选时：左侧显示项目列表，右侧上方显示"按模块筛选"等过滤项
- 按模块筛选时：左侧显示全局模块列表，右侧上方将"按模块"替换为"按项目筛选"
-->

<script setup lang="ts">
import { ref, reactive, onMounted, onUnmounted, nextTick, watch, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import dayjs from 'dayjs'
import {
  PlusOutlined,
  RobotOutlined,
  MenuUnfoldOutlined,
  ProjectOutlined,
  GlobalOutlined,
  SearchOutlined,
  ApartmentOutlined,
  ClusterOutlined,
  InboxOutlined,
  PlayCircleOutlined,
  CaretDownOutlined,
  CaretRightOutlined,
  SendOutlined,
  ThunderboltOutlined,
  DeleteOutlined,
  CopyOutlined,
  DownloadOutlined,
  SyncOutlined,
  AppstoreOutlined,
  FolderOpenOutlined,
  FolderOutlined,
  MenuFoldOutlined,
  SaveOutlined,
  InfoCircleOutlined,
  UploadOutlined,
  TagsOutlined,
  TeamOutlined,
  EditOutlined,
  SettingOutlined,
  MenuOutlined,
  MoreOutlined,
  HolderOutlined,
  LockOutlined,
  ArrowUpOutlined,
  ArrowDownOutlined,
  VerticalAlignTopOutlined,
  VerticalAlignBottomOutlined,
  KeyOutlined,
  BugOutlined,
  ReloadOutlined,
  ClearOutlined,
  TagOutlined,
  CodeOutlined,
  HistoryOutlined,
} from '@ant-design/icons-vue'
import draggable from 'vuedraggable'


import { projectApi } from '@/api'
import { apiAssetApi, debugApi, environmentApi, testFileApi, presetScriptApi, type ApiPresetScript } from '@/modules/api-testing/api/apiTestApi'
import { useUserStore } from '@/stores/user'
import { useSpaceStore } from '@/stores/space'
import EnvironmentSelector from '@/components/common/EnvironmentSelector.vue'
import ResponsiveActions, { type ActionItem } from '@/components/common/ResponsiveActions.vue'
import LogViewer from '@/components/console/LogViewer.vue'
import PresetScriptManagerDrawer from './PresetScriptManagerDrawer.vue'
import ApiSyncCenterDrawer from './ApiSyncCenterDrawer.vue'
import AssetRevisionDrawer from './AssetRevisionDrawer.vue'
import MockMatrixModal from './MockMatrixModal.vue'
import AiAutoTestModal from './AiAutoTestModal.vue'
import {
  apiSyncApi,
  type ApiSyncSourceItem,
  type AssetSyncBindingInfo,
  type PortalRequirementItem,
} from '@/modules/api-testing/api/apiSyncApi'
import { mergePresetScripts } from '@/utils/presetScriptMerge'
import {
  extractAssertionsFromResponse,
  diffAssertionsWithExisting,
  applyAssertionsMerge,
  type DraftAssertionItem,
} from '@/utils/mockAssertionHelper'

// 断言持久化的规范形态是 {assertion_type, path, operator, expected}(ScenarioEditor.vue 保存
// 步骤时就是这么落库的),不是这里表单原来假设的 {field, type}——两种key后端执行引擎都认
// (runners.py: path = assertion.get("path") or assertion.get("field")),但这个资产编辑表单
// 之前直接假设了 field,导致 path 类型的断言在这里显示成空的"字段"框(用户反馈过真实案例)。
// 跟 ScenarioEditor.vue 用同一套 normalize 逻辑,加载时统一转成 field 展示,保存时统一转回
// path/assertion_type 落库,避免同一个断言对象里 field 和 path 同时存在、互相打架。
function normalizeAssertionToForm(a: any) {
  let field = ''
  if (a.assertion_type === 'status_code' || a.type === 'status_code' || a.field === 'status_code') {
    field = 'status_code'
  } else if (a.assertion_type === 'jsonpath' || a.type === 'jsonpath') {
    field = a.path || a.field || ''
  } else {
    field = a.field || a.path || a.type || a.assertion_type || ''
  }
  const opMap: Record<string, string> = {
    '==': 'eq', '!=': 'ne', equals: 'eq', not_equals: 'ne',
    '>': 'gt', '<': 'lt', '>=': 'gte', '<=': 'lte',
    is_not_null: 'not_null',
  }
  return {
    field,
    operator: opMap[a.operator] || a.operator || 'eq',
    expected: a.expected === null ? null : (a.expected !== undefined ? String(a.expected) : ''),
    enabled: a.enabled !== false,
  }
}

function normalizeAssertionToPayload(a: any) {
  const isStatusCode = a.field === 'status_code'
  return {
    assertion_type: isStatusCode ? 'status_code' : 'jsonpath',
    path: isStatusCode ? null : a.field,
    operator: a.operator || 'eq',
    expected: a.expected,
  }
}

// body_type='form'/'multipart' 都要把 {key,value} 行数组转成扁平对象,multipart额外带
// body_files(引用已上传文件的id)——assetForm/debugConfig 两套表单共用这一个转换函数,
// 不用各自重复实现
function buildBodyPayload(
  bodyType: string,
  rawBody: string,
  bodyForm: { key: string; value: string }[],
  bodyFiles?: { key: string; fileId?: string }[]
): { body: any; body_files?: { field_name: string; file_id: string }[] } {
  // json body 存原始字符串,与单条调试(handleSendDebug 直接发 debugConfig.body)保持一致,
  // 避免前置脚本对 request.body 做字符串操作(如 .strip())时撞上 dict
  if (bodyType === 'json' && rawBody) {
    return { body: rawBody }
  }
  if (bodyType === 'form') {
    const b: Record<string, any> = {}
    bodyForm.forEach(v => { if (v.key) b[v.key] = v.value })
    return { body: b }
  }
  if (bodyType === 'multipart') {
    const b: Record<string, any> = {}
    bodyForm.forEach(v => { if (v.key) b[v.key] = v.value })
    const body_files = (bodyFiles || [])
      .filter(f => f.fileId && f.key)
      .map(f => ({ field_name: f.key, file_id: f.fileId! }))
    return { body: b, body_files }
  }
  return { body: rawBody }
}

async function handleUploadBodyFile(row: { key: string; fileId?: string; filename?: string; uploading?: boolean }, file: File) {
  row.uploading = true
  try {
    const res: any = await testFileApi.upload(file)
    row.fileId = res.id
    row.filename = res.filename
    message.success(`文件已上传: ${res.filename}`)
  } catch (e: any) {
    message.error('文件上传失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    row.uploading = false
  }
  return false // 阻止 a-upload 自己再发一次请求,上传已经在这里手动做完了
}

// ============ 环境变量 ============
const selectedEnvId = ref<string | undefined>(undefined)
const selectedEnvName = ref<string>('')
const envVariables = ref<Record<string, string>>({})
const regenerateTokenBeforeRun = ref(false)

// 断言执行结果里的 operator 是后端存的原始值(eq/ne/...),只读展示时映射成中文,
// 避免用户在调试结果面板里看到 "ne" 这种看不懂的英文缩写
const ASSERTION_OPERATOR_LABELS: Record<string, string> = {
  eq: '等于', ne: '不等于', gt: '大于', lt: '小于', gte: '大于等于', lte: '小于等于',
  contains: '包含', not_contains: '不包含', regex: '正则匹配',
  exists: '存在', not_exists: '不存在', is_null: '为null', not_null: '非null', is_empty: '为空',
  '==': '等于', '!=': '不等于', '>': '大于', '<': '小于', '>=': '大于等于', '<=': '小于等于',
}
function operatorLabel(op: string) {
  return ASSERTION_OPERATOR_LABELS[op] || op
}

// 勾选了「执行前重新生成Token」时,先跑一遍该环境认证配置里的登录请求,把新 token 写回
// 环境变量,再刷新本地 envVariables。返回 false 表示应中止本次调试。
async function ensureFreshToken(): Promise<boolean> {
  if (!regenerateTokenBeforeRun.value) return true
  if (!selectedEnvId.value) {
    message.warning('请先选择一个环境')
    return false
  }
  try {
    const tokRes: any = await environmentApi.generateToken(selectedEnvId.value)
    const env: any = await environmentApi.get(selectedEnvId.value)
    selectedEnvName.value = env.name || ''
    const variables: Record<string, string> = {}
    ;(env.variables || []).forEach((v: any) => { if (v.key) variables[v.key] = v.value })
    // 无基线/他空间写权限时后端仅在内存返回新 token，不会落库，需用返回值覆盖本地变量
    if (tokRes?.variable && tokRes?.value) {
      variables[tokRes.variable] = tokRes.value
    }
    envVariables.value = variables
    return true
  } catch (e: any) {
    message.error('生成Token失败: ' + (e.response?.data?.detail || e.message || '未知错误'))
    return false
  }
}

function handleEnvChange(env: { id: string; name: string; variables: Record<string, string> } | null) {
  envVariables.value = env?.variables || {}
  selectedEnvName.value = env?.name || ''
}

// 记住上次选的环境(按空间隔离缓存 key),切换页面再回来不用重新选。
const ENV_CACHE_PREFIX = 'api_asset_manager_env_cache'
function loadCachedEnvForSpace(targetSpace: string) {
  try {
    const cachedEnvId = localStorage.getItem(`${ENV_CACHE_PREFIX}_${targetSpace}`)
    if (cachedEnvId) {
      selectedEnvId.value = cachedEnvId
      environmentApi.get(cachedEnvId).then((env: any) => {
        selectedEnvName.value = env.name || ''
        const variables: Record<string, string> = {}
        ;(env.variables || []).forEach((v: any) => { if (v.key) variables[v.key] = v.value })
        envVariables.value = variables
      }).catch((e) => console.error('恢复环境变量失败', e))
    } else {
      selectedEnvId.value = undefined
      selectedEnvName.value = ''
      envVariables.value = {}
    }
  } catch (e) {
    console.error('加载环境变量缓存失败', e)
  }
}
watch(selectedEnvId, (val) => {
  const key = `${ENV_CACHE_PREFIX}_${space.value}`
  if (val) localStorage.setItem(key, val)
  else localStorage.removeItem(key)
})

interface Project { id: string; name: string; code?: string; description?: string; webtmux_project_id?: string | null }
interface Module { id: string; name: string; parent_id: string | null; project_id: string | null; children?: Module[]; depth?: number; isGroup?: boolean }
interface Service { id: string; name: string; parent_id: string | null; children?: Service[]; depth?: number }
interface PersonalFolder { id: string; name: string; parent_id: string | null; owner_id: string; owner_name?: string; children?: PersonalFolder[]; depth?: number; assets?: any[]; is_default?: boolean }

const UUID_REGEX = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

// ============ 证书列表（用于下拉选择） ============
const certificates = ref<{ id: string; name: string; cert_type: string }[]>([])
async function loadCertificates() {
  try {
    const res = await fetch(`/api/v1/certificates/?_t=${Date.now()}`, {
      headers: { Authorization: `Bearer ${localStorage.getItem('token') || ''}` }
    })
    if (res.ok) {
      const data = await res.json()
      certificates.value = data
    }
  } catch { /* 加载失败不影响功能 */ }
}
const caCerts = computed(() => certificates.value.filter(c => c.cert_type === 'ca'))
const clientCerts = computed(() => certificates.value.filter(c => c.cert_type === 'client_cert'))
const clientKeys = computed(() => certificates.value.filter(c => c.cert_type === 'client_key'))

// === 侧边栏状态 ===
const SIDEBAR_MODE_CACHE_KEY = 'api_asset_sidebar_mode'
const collapsed = ref(false)

// 侧栏宽度拖拽
const siderWidth = ref(300)
function startResizeSider(e: MouseEvent) {
  e.preventDefault()
  const startX = e.clientX
  const startWidth = siderWidth.value
  const onMove = (ev: MouseEvent) => {
    const w = startWidth + (ev.clientX - startX)
    if (w >= 240 && w <= 640) siderWidth.value = w
  }
  const onUp = () => {
    document.removeEventListener('mousemove', onMove)
    document.removeEventListener('mouseup', onUp)
  }
  document.addEventListener('mousemove', onMove)
  document.addEventListener('mouseup', onUp)
}

// === 空间切换状态(全局共享:角色默认 + 记住用户选择) ===
const spaceStore = useSpaceStore()
const space = computed<'baseline' | 'dev' | 'test'>({
  get: () => spaceStore.currentSpace,
  set: (v: 'baseline' | 'dev' | 'test') => spaceStore.setSpace(v),
})
loadCachedEnvForSpace(space.value)
watch(space, (newSpace) => {
  loadCachedEnvForSpace(newSpace)
})

// 默认按项目展示,但记住用户上一次选择(localStorage);dev 空间只保留 我的文件夹/他人文件夹/按服务,
// 若缓存还停在被隐藏的 按项目/按模块,落到「我的文件夹」
const _cachedMode = (localStorage.getItem(SIDEBAR_MODE_CACHE_KEY) as 'project' | 'module' | 'service' | 'folder' | 'other-folder') || 'project'
const sidebarMode = ref<'project' | 'module' | 'service' | 'folder' | 'other-folder'>(
  space.value === 'dev' && (_cachedMode === 'project' || _cachedMode === 'module') ? 'folder' : _cachedMode
)

// === 项目列表相关 ===
const loadingProjects = ref(false)
const projects = ref<Project[]>([])
const selectedProjectId = ref<string>('all')
const selectedProjectKeys = ref<string[]>(['all'])
watch(selectedProjectKeys, (keys) => {
  if (keys && keys.length > 0) selectedProjectId.value = keys[0]
})

// === 模块列表相关 ===
const allModules = ref<Module[]>([])   // 按模块模式下，左侧所有模块(扁平化)
const moduleTree = ref<Module[]>([])   // 树选择器用:未拍平的嵌套树(避免扁平列表的 children 在 tree-select 里重复渲染)
const selectedModuleKeys = ref<string[]>(['module-all']) // 按模块模式下，左侧选中的模块

// === 服务列表相关 ===
const allServices = ref<Service[]>([])   // 按服务模式下，左侧所有服务(扁平化)
const serviceTree = ref<Service[]>([])   // 树选择器用:未拍平的嵌套树(避免扁平列表的 children 在 tree-select 里重复渲染)
const selectedServiceKeys = ref<string[]>(['service-all']) // 按服务模式下，左侧选中的服务

// === 个人文件夹(开发空间)相关 ===
const myFolderTree = ref<PersonalFolder[]>([])       // 我的文件夹(树)
const otherFolderTree = ref<PersonalFolder[]>([])    // 他人文件夹(树,只读)
const selectedFolderKey = ref<string>('folder-all')  // 我的文件夹模式下选中项
const selectedOtherFolderKey = ref<string>('other-all') // 他人文件夹模式下选中项
const expandedFolderKeys = ref<string[]>([])
// 他人文件夹按 owner 分组的折叠状态:默认全部收缩;记录「展开」的组并持久化到 localStorage,刷新保持
const OTHER_GROUPS_EXPANDED_KEY = 'apiTestOtherGroupsExpanded'
function loadExpandedOtherGroups(): string[] {
  try {
    const raw = localStorage.getItem(OTHER_GROUPS_EXPANDED_KEY)
    const arr = raw ? JSON.parse(raw) : []
    return Array.isArray(arr) ? arr : []
  } catch {
    return []
  }
}
const expandedOtherGroups = ref<string[]>(loadExpandedOtherGroups())
const isFolderExpanded = (id: string) => expandedFolderKeys.value.includes(id)
function toggleFolderExpand(id: string) {
  const i = expandedFolderKeys.value.indexOf(id)
  if (i >= 0) expandedFolderKeys.value.splice(i, 1)
  else expandedFolderKeys.value.push(id)
}
function toggleOtherGroup(ownerId: string) {
  const i = expandedOtherGroups.value.indexOf(ownerId)
  if (i >= 0) expandedOtherGroups.value.splice(i, 1)
  else expandedOtherGroups.value.push(ownerId)
  try { localStorage.setItem(OTHER_GROUPS_EXPANDED_KEY, JSON.stringify(expandedOtherGroups.value)) } catch {}
}
function isOtherGroupCollapsed(ownerId: string) {
  return !expandedOtherGroups.value.includes(ownerId)
}
function onSelectAllMyFolders() {
  selectedFolderKey.value = 'folder-all'
  loadAssets()
}
function onSelectAllOtherFolders() {
  selectedOtherFolderKey.value = 'other-all'
  loadAssets()
}
function onFolderMenuClick(info: any) {
  if (!info.key || String(info.key).startsWith('asset-') || String(info.key).startsWith('other-asset-')) {
    return
  }
  selectedFolderKey.value = info.key
  if (info.key !== 'folder-all') {
    if (!expandedFolderKeys.value.includes(info.key)) {
      expandedFolderKeys.value.push(info.key)
    }
  }
  loadAssets()
}
function onOtherFolderMenuClick(info: any) {
  if (!info.key || String(info.key).startsWith('asset-') || String(info.key).startsWith('other-asset-')) {
    return
  }
  selectedOtherFolderKey.value = info.key
  if (info.key !== 'other-all') {
    if (!expandedFolderKeys.value.includes(info.key)) {
      expandedFolderKeys.value.push(info.key)
    }
  }
  loadAssets()
}
function onFolderItemClick(f: PersonalFolder) {
  selectedFolderKey.value = f.id
  if (!expandedFolderKeys.value.includes(f.id)) {
    expandedFolderKeys.value.push(f.id)
  }
  loadAssets()
}
function onOtherFolderItemClick(f: PersonalFolder) {
  selectedOtherFolderKey.value = f.id
  if (!expandedFolderKeys.value.includes(f.id)) {
    expandedFolderKeys.value.push(f.id)
  }
  loadAssets()
}

function countTreeAssets(nodes: PersonalFolder[]): number {
  let count = 0
  for (const node of nodes) {
    count += (node.assets ? node.assets.length : 0)
    if (node.children && node.children.length) {
      count += countTreeAssets(node.children)
    }
  }
  return count
}
const myTotalAssetCount = computed(() => countTreeAssets(myFolderTree.value))
const otherTotalAssetCount = computed(() => countTreeAssets(otherFolderTree.value))

// 递归计算每个文件夹下的接口总数(包含所有层级的子文件夹)
const folderAssetCountsMap = computed(() => {
  const map = new Map<string, number>()
  function calc(f: PersonalFolder): number {
    let count = f.assets ? f.assets.length : 0
    if (f.children && f.children.length) {
      for (const child of f.children) {
        count += calc(child)
      }
    }
    map.set(f.id, count)
    return count
  }
  for (const root of myFolderTree.value) {
    calc(root)
  }
  for (const root of otherFolderTree.value) {
    calc(root)
  }
  return map
})

function getFolderAssetCount(folderId: string): number {
  return folderAssetCountsMap.value.get(folderId) ?? 0
}

interface FolderMenuItem {
  key: string
  type: 'folder' | 'asset'
  folder: PersonalFolder
  asset?: any
}

const visibleMyFolders = computed(() => buildVisibleList<PersonalFolder>(myFolderTree.value, expandedFolderKeys.value))
const visibleOtherFolders = computed(() => buildVisibleList<PersonalFolder>(otherFolderTree.value, expandedFolderKeys.value))

const visibleMyFolderItems = computed<FolderMenuItem[]>(() => {
  const items: FolderMenuItem[] = []
  for (const f of visibleMyFolders.value) {
    items.push({
      key: f.id,
      type: 'folder',
      folder: f,
    })
    if (isFolderExpanded(f.id) && f.assets && f.assets.length) {
      for (const a of f.assets) {
        items.push({
          key: 'asset-' + a.id,
          type: 'asset',
          folder: f,
          asset: a,
        })
      }
    }
  }
  return items
})

const visibleOtherFolderItems = computed<FolderMenuItem[]>(() => {
  const items: FolderMenuItem[] = []
  for (const f of visibleOtherFolders.value) {
    items.push({
      key: f.id,
      type: 'folder',
      folder: f,
    })
    if (isFolderExpanded(f.id) && f.assets && f.assets.length) {
      for (const a of f.assets) {
        items.push({
          key: 'other-asset-' + a.id,
          type: 'asset',
          folder: f,
          asset: a,
        })
      }
    }
  }
  return items
})

// === 他人文件夹按账号(owner)分组 ===
// 后端返回的 otherFolderTree 是"所有他人顶层文件夹"混在一起,不同 owner 各有一棵子树。
// 这里按顶层节点的 owner_id 首次出现顺序分组(每组一棵树,子节点必然同 owner),
// 组头展示 owner_name;没带名字时退回「未知用户」。
interface OtherFolderGroup { ownerId: string; ownerName: string; folders: PersonalFolder[] }

const otherFolderGroups = computed<OtherFolderGroup[]>(() => {
  const groups: OtherFolderGroup[] = []
  const index = new Map<string, OtherFolderGroup>()
  for (const f of otherFolderTree.value) {
    let group = index.get(f.owner_id)
    if (!group) {
      group = { ownerId: f.owner_id, ownerName: f.owner_name || '未知用户', folders: [] }
      index.set(f.owner_id, group)
      groups.push(group)
    }
    group.folders.push(f)
  }
  return groups.filter(g => countTreeAssets(g.folders) > 0)
})

// 每组下所有文件夹 id(含子孙),用来从已拍平的 visibleOtherFolderItems 里挑出属于该组的节点。
// 不直接按每个节点的 owner_id 过滤,是因为子节点可能没带 owner_id,用"是否属于这棵树"更稳。
function collectFolderIds(nodes: PersonalFolder[]): Set<string> {
  const ids = new Set<string>()
  const walk = (list: PersonalFolder[]) => {
    for (const n of list) {
      ids.add(n.id)
      if (n.children && n.children.length) walk(n.children)
    }
  }
  walk(nodes)
  return ids
}

const otherGroupFolderIdsMap = computed(() => {
  const map = new Map<string, Set<string>>()
  for (const g of otherFolderGroups.value) {
    map.set(g.ownerId, collectFolderIds(g.folders))
  }
  return map
})

// 取某账号分组下当前该渲染的可见节点(保持原有选中/展开逻辑不变,只是按组切分)
function getOtherGroupItems(ownerId: string): FolderMenuItem[] {
  const ids = otherGroupFolderIdsMap.value.get(ownerId)
  if (!ids) return []
  return visibleOtherFolderItems.value.filter(item => ids.has(item.folder.id))
}

async function loadMyFolders() {
  try {
    const list = ((await apiAssetApi.getPersonalFolderTree('my')) as any) || []
    myFolderTree.value = list
    // 默认展开顶层及有内容的文件夹
    if (expandedFolderKeys.value.length === 0) {
      const initKeys: string[] = []
      for (const f of list) {
        initKeys.push(f.id)
        if (f.children && f.children.length) {
          for (const c of f.children) initKeys.push(c.id)
        }
      }
      expandedFolderKeys.value = initKeys
    }
  } catch (e: any) {
    message.error('获取我的文件夹失败: ' + (e.response?.data?.detail || e.message))
  }
}
async function loadOtherFolders() {
  try {
    const list = ((await apiAssetApi.getPersonalFolderTree('others')) as any) || []
    otherFolderTree.value = list
  } catch (e: any) {
    message.error('获取他人文件夹失败: ' + (e.response?.data?.detail || e.message))
  }
}

// === 我的文件夹树拖拽移位(原生 HTML5 drag,风格对齐右侧表格的 onAssetDragStart) ===
// 文件夹可拖进文件夹/顶层(folder-all),拖到文件夹节点上下 1/3 还可在同父级内排序;
// 接口可拖进文件夹/顶层,拖到接口节点上下 1/2 可同文件夹内排序。他人文件夹保持只读、不参与。
// asset 源多存一个 folderId,用于"落点就是当前所在文件夹"时直接忽略,避免无意义的接口调用。
type FolderDragSource =
  | { type: 'folder'; id: string; parentId: string | null }
  | { type: 'asset'; id: string; folderId: string | null }

const dragFolderSource = ref<FolderDragSource | null>(null)

function onFolderNodeDragStart(e: DragEvent, type: 'folder' | 'asset', folder: PersonalFolder, asset?: any) {
  if (type === 'folder') {
    dragFolderSource.value = { type: 'folder', id: folder.id, parentId: folder.parent_id ?? null }
  } else if (asset) {
    dragFolderSource.value = { type: 'asset', id: asset.id, folderId: folder.id ?? null }
  } else {
    dragFolderSource.value = null
  }
  if (e.dataTransfer) {
    e.dataTransfer.effectAllowed = 'move'
    e.dataTransfer.setData('text/plain', folder.id) // Firefox 需要 setData 才会启动拖拽
  }
}

function onFolderNodeDragEnd() {
  dragFolderSource.value = null
}

// 在我的文件夹树里按 id 找节点(拖拽防环时要拿 target 的 parent_id 往上回溯)
function findFolderInTree(nodes: PersonalFolder[], id: string): PersonalFolder | null {
  for (const n of nodes) {
    if (n.id === id) return n
    if (n.children && n.children.length) {
      const found = findFolderInTree(n.children, id)
      if (found) return found
    }
  }
  return null
}

// targetId 是否在 ancestorId 的子树里(含自身)——沿 parent_id 链向上找
function isDescendantFolder(targetId: string, ancestorId: string): boolean {
  let cur: string | null = targetId
  while (cur) {
    if (cur === ancestorId) return true
    const node = findFolderInTree(myFolderTree.value, cur)
    cur = node ? (node.parent_id ?? null) : null
  }
  return false
}

async function onFolderNodeDrop(e: DragEvent, targetFolderId: string | null) {
  e.preventDefault()
  // 鼠标在落点节点内的相对位置,必须在第一个 await 之前读(currentTarget 异步后会失效)
  const el = e.currentTarget as HTMLElement | null
  const rect = el ? el.getBoundingClientRect() : null
  const ratio = rect && rect.height > 0 ? (e.clientY - rect.top) / rect.height : 0.5
  const source = dragFolderSource.value
  dragFolderSource.value = null
  if (!source) return

  if (source.type === 'folder') {
    if (targetFolderId === source.id) return
    // 拖到根(folder-all)固定移出到顶层;拖到文件夹节点按上/中/下三段决定 before/into/after
    const position: 'before' | 'into' | 'after' = !targetFolderId
      ? 'into'
      : ratio < 1 / 3
        ? 'before'
        : ratio > 2 / 3
          ? 'after'
          : 'into'

    if (position === 'into') {
      // 前端先挡一层环(拖进自己的子孙),后端也会兜底
      if (targetFolderId && isDescendantFolder(targetFolderId, source.id)) {
        message.warning('不能把文件夹移动到它自己的子文件夹下')
        return
      }
      if ((source.parentId ?? null) === targetFolderId) return
      try {
        await apiAssetApi.updatePersonalFolder(source.id, { parent_id: targetFolderId })
        await loadMyFolders()
        await loadAssets()
        message.success('文件夹已移动')
      } catch (err: any) {
        message.error('移动失败: ' + (err.response?.data?.detail || err.message))
      }
      return
    }

    // before / after:仅支持同一父级下排序,跨父级直接忽略(跨父级请用"移入")
    if (!targetFolderId) return
    const targetNode = findFolderInTree(myFolderTree.value, targetFolderId)
    if (!targetNode) return
    if ((targetNode.parent_id ?? null) !== (source.parentId ?? null)) return
    try {
      await apiAssetApi.movePersonalFolder(
        source.id,
        position === 'before' ? { before_id: targetFolderId } : { after_id: targetFolderId },
      )
      await loadMyFolders()
      await loadAssets()
      message.success('文件夹排序已更新')
    } catch (err: any) {
      message.error('排序失败: ' + (err.response?.data?.detail || err.message))
    }
    return
  }

  // source.type === 'asset':拖到文件夹/根只改归属,上下排序走 onAssetNodeDrop
  if ((source.folderId ?? null) === targetFolderId) return
  try {
    await apiAssetApi.updateAsset(source.id, { folder_id: targetFolderId })
    await loadMyFolders()
    await loadAssets()
    message.success('接口已移动')
  } catch (err: any) {
    message.error('移动失败: ' + (err.response?.data?.detail || err.message))
  }
}

// 接口节点上的上下排序:上 1/2 排到该接口前,下 1/2 排到其后
async function onAssetNodeDrop(e: DragEvent, targetAssetId: string, targetFolderId: string) {
  e.preventDefault()
  // 同样必须在第一个 await 之前读落点位置
  const el = e.currentTarget as HTMLElement | null
  const rect = el ? el.getBoundingClientRect() : null
  const before = !!rect && rect.height > 0 && (e.clientY - rect.top) < rect.height / 2
  const source = dragFolderSource.value
  dragFolderSource.value = null
  if (!source || source.type !== 'asset') return
  if (source.id === targetAssetId) return
  const crossFolder = (source.folderId ?? null) !== targetFolderId
  try {
    // 跨文件夹:先移入目标接口所在文件夹,再排序(否则 move-in-folder 会报"排序锚点不存在")
    if (crossFolder) {
      await apiAssetApi.updateAsset(source.id, { folder_id: targetFolderId })
    }
    await apiAssetApi.moveAssetInFolder(
      source.id,
      before ? { before_id: targetAssetId } : { after_id: targetAssetId },
    )
    await loadMyFolders()
    await loadAssets()
    message.success(crossFolder ? '接口已移动' : '接口排序已更新')
  } catch (err: any) {
    message.error('排序失败: ' + (err.response?.data?.detail || err.message))
  }
}

// === 右侧过滤器（互换逻辑） ===
const modules = ref<Module[]>([])           // 当 sidebarMode=project 时，右侧按模块筛选用
const filterModuleId = ref<string | undefined>(undefined)  // 右侧模块筛选（仅 sidebarMode='project'）
const filterProjectId = ref<string | undefined>(undefined) // 右侧项目筛选（仅 sidebarMode='module'）
const versionFilter = ref<string | undefined>(undefined)
const activeProtocol = ref<string | undefined>(undefined)
const searchText = ref('')
const urlSearchText = ref('')
const tagFilter = ref<string[]>([])
const caseTypeFilter = ref<string | undefined>(undefined)
const requirementFilterId = ref<string | undefined>(undefined)
const requirementChangeScope = ref<'all' | 'changes'>('all')
const showArchivedRequirements = ref(false)
const refreshingRequirements = ref(false)

// 原始资产列表缓存(用于实时用例类型统计和秒级客户端过滤)
const rawAssets = ref<any[]>([])
const spaceAssetRequirements = ref<{ id: string; title: string; count: number; changed_count: number; archived: boolean; source: string }[]>([])

async function loadSpaceRequirements() {
  try {
    const data: any = await apiAssetApi.getRequirements(space.value, showArchivedRequirements.value)
    spaceAssetRequirements.value = Array.isArray(data) ? data : []
  } catch {
    spaceAssetRequirements.value = []
  }
}

watch(showArchivedRequirements, () => {
  loadSpaceRequirements()
})

const presetRequirementOptions = computed(() => {
  const seen = new Set<string>()
  const opts: { value: string; label: string }[] = []
  for (const r of spaceAssetRequirements.value) {
    if (r.title && !seen.has(r.title)) {
      seen.add(r.title)
      opts.push({ value: r.title, label: r.title })
    }
  }
  for (const r of availablePortalRequirements.value) {
    if (r.title && !seen.has(r.title)) {
      seen.add(r.title)
      opts.push({ value: r.title, label: r.title })
    }
  }
  return opts
})

const availablePortalRequirements = computed<PortalRequirementItem[]>(() => {
  const byId = new Map<string, PortalRequirementItem>()
  // 1. 优先汇聚全空间接口资产持久化字段 requirement_refs 中的需求（基线/测试/开发 & 按服务/按项目通用）
  for (const r of spaceAssetRequirements.value) {
    if (!r?.id) continue
    if (showArchivedRequirements.value || !r.archived || r.id === requirementFilterId.value) {
      byId.set(r.id, {
        id: r.id,
        title: r.title,
        matched_count: r.count,
        matched_asset_ids: [],
        matched_changed_asset_ids: [],
        asset_change_map: {},
        archived_on: r.archived ? 'archived' : null,
      } as any)
    }
  }
  // 2. 测试空间补充合并同步源门户需求（支持尚未回填或刚拉取的新需求）
  if (space.value === 'test') {
    const sourcesToScan = projectSyncSources.value.length ? projectSyncSources.value : allTestSyncSources.value
    for (const src of sourcesToScan) {
      for (const r of src.requirements || []) {
        if (!r?.id) continue
        if (showArchivedRequirements.value || !r.archived_on || r.id === requirementFilterId.value) {
          const prev = byId.get(r.id)
          if (!prev) {
            byId.set(r.id, {
              ...r,
              matched_asset_ids: [...(r.matched_asset_ids || [])],
              matched_changed_asset_ids: [...(r.matched_changed_asset_ids || [])],
              asset_change_map: { ...(r.asset_change_map || {}) },
            })
          } else {
            const mergedIds = Array.from(new Set([...(prev.matched_asset_ids || []), ...(r.matched_asset_ids || [])]))
            const mergedChanged = Array.from(new Set([...(prev.matched_changed_asset_ids || []), ...(r.matched_changed_asset_ids || [])]))
            byId.set(r.id, {
              ...prev,
              title: r.title || prev.title,
              matched_count: Math.max(prev.matched_count || 0, mergedIds.length),
              matched_asset_ids: mergedIds,
              matched_changed_asset_ids: mergedChanged,
              asset_change_map: { ...(prev.asset_change_map || {}), ...(r.asset_change_map || {}) },
            })
          }
        }
      }
    }
  }

  // 3. 若当前选中了某个具体服务或具体项目（非“全部”视图），基于当前加载范围 rawAssets 动态重算命中数并隐藏 0 命中无关需求
  const isScopedView =
    (sidebarMode.value === 'service' && selectedServiceKeys.value[0] && selectedServiceKeys.value[0] !== 'service-all') ||
    (sidebarMode.value === 'project' && selectedProjectId.value && !['all', 'none'].includes(selectedProjectId.value))
  if (isScopedView) {
    const scopedCounts = new Map<string, number>()
    for (const a of rawAssets.value) {
      for (const ref of (a.requirement_refs || [])) {
        if (ref?.id) scopedCounts.set(ref.id, (scopedCounts.get(ref.id) || 0) + 1)
      }
    }
    const rawIdSet = new Set(rawAssets.value.map((a: any) => a.id))
    const scopedList: PortalRequirementItem[] = []
    for (const item of byId.values()) {
      let cnt = scopedCounts.get(item.id) || 0
      if (cnt === 0 && item.matched_asset_ids?.length) {
        cnt = item.matched_asset_ids.filter((id) => rawIdSet.has(id)).length
      }
      if (cnt > 0 || item.id === requirementFilterId.value) {
        scopedList.push({ ...item, matched_count: cnt })
      }
    }
    return scopedList
  }

  return Array.from(byId.values()).filter(
    (item) => (item.matched_count || 0) > 0 || item.id === requirementFilterId.value
  )
})

const activeRequirementItem = computed(() =>
  availablePortalRequirements.value.find((r) => r.id === requirementFilterId.value) || null
)

const activeRequirementAssetSet = computed<Set<string> | null>(() => {
  if (!requirementFilterId.value || !activeRequirementItem.value) return null
  const ids =
    requirementChangeScope.value === 'changes'
      ? activeRequirementItem.value.matched_changed_asset_ids || []
      : activeRequirementItem.value.matched_asset_ids || []
  return new Set(ids)
})

const activeRequirementChangeMap = computed<Record<string, string>>(() => {
  const map: Record<string, string> = { ...(activeRequirementItem.value?.asset_change_map || {}) }
  if (requirementFilterId.value) {
    for (const a of rawAssets.value) {
      const ref = (a.requirement_refs || []).find((r: any) => r?.id === requirementFilterId.value)
      if (ref && !map[a.id]) {
        map[a.id] = ref.change_type === 'add' ? 'added' : ref.change_type === 'modify' ? 'changed' : 'ref'
      }
    }
  }
  return map
})

const requirementFilteredAssets = computed(() => {
  if (!requirementFilterId.value) return rawAssets.value
  const reqId = requirementFilterId.value
  const scope = requirementChangeScope.value
  const fallbackSet = activeRequirementAssetSet.value
  return rawAssets.value.filter((a: any) => {
    const refs: any[] = Array.isArray(a.requirement_refs) ? a.requirement_refs : []
    const hitRef = refs.find((r) => r?.id === reqId)
    if (hitRef) {
      if (scope === 'changes') {
        return hitRef.change_type === 'add' || hitRef.change_type === 'modify'
      }
      return true
    }
    return !!(fallbackSet && fallbackSet.has(a.id))
  })
})

const caseTypeCounts = computed(() => {
  const counts: Record<string, number> = {
    all: requirementFilteredAssets.value.length,
    positive: 0,
    negative: 0,
    boundary: 0,
    exception: 0,
  }
  for (const item of requirementFilteredAssets.value) {
    if (item.case_type && counts[item.case_type] !== undefined) {
      counts[item.case_type]++
    }
  }
  return counts
})

const hasActiveFilters = computed(() => {
  return !!(
    (sidebarMode.value === 'project' ? filterModuleId.value : filterProjectId.value) ||
    activeProtocol.value ||
    searchText.value ||
    urlSearchText.value ||
    (tagFilter.value && tagFilter.value.length > 0) ||
    versionFilter.value ||
    caseTypeFilter.value ||
    requirementFilterId.value
  )
})

function applyClientFilters() {
  const base = requirementFilteredAssets.value
  if (caseTypeFilter.value) {
    assets.value = base.filter((a: any) => a.case_type === caseTypeFilter.value)
  } else {
    assets.value = base
  }
}

function handleToggleCaseType(key?: string) {
  if (!key || caseTypeFilter.value === key) {
    caseTypeFilter.value = undefined
  } else {
    caseTypeFilter.value = key
  }
  assetPagination.current = 1
  applyClientFilters()
}

function resetFilters() {
  filterModuleId.value = undefined
  filterProjectId.value = undefined
  activeProtocol.value = undefined
  searchText.value = ''
  urlSearchText.value = ''
  tagFilter.value = []
  versionFilter.value = undefined
  caseTypeFilter.value = undefined
  requirementFilterId.value = undefined
  requirementChangeScope.value = 'all'
  assetPagination.current = 1
  loadAssets()
}

// 列表"标签"列行内编辑:点哪一行的标签单元格就把那一行的 id 记下来,
// 编辑态用同一个 draft 数组暂存,失焦/回车再提交保存,避免逐字符触发接口更新
const editingTagsRowId = ref<string | null>(null)
const editingTagsDraft = ref<string[]>([])
function getAssetTagColor(tag: string) {
  if (tag === 'deprecated') return 'error'
  if (tag === 'side:客户端') return 'blue'
  if (tag === 'side:管理端') return 'volcano'
  if (tag === 'side:内部接口') return 'orange'
  if (tag.startsWith('side:')) return 'cyan'
  return 'purple'
}

function isAssetDeprecated(record: any): boolean {
  return Boolean(record?.is_deprecated) || (Array.isArray(record?.tags) && record.tags.includes('deprecated'))
}

function confirmIfContainsDeprecated(targetIds: string[], actionLabel: string, onProceed: () => void) {
  const idSet = new Set(targetIds)
  const pool = rawAssets.value.length ? rawAssets.value : assets.value
  const deprecatedItems = pool.filter((a: any) => idSet.has(a.id) && isAssetDeprecated(a))
  if (!deprecatedItems.length) {
    onProceed()
    return
  }
  const preview = deprecatedItems.slice(0, 3).map((a: any) => a.name).join('、')
  Modal.confirm({
    title: `包含 ${deprecatedItems.length} 个已废弃接口`,
    content: `即将${actionLabel}的接口中包含已废弃/下线接口：${preview}${deprecatedItems.length > 3 ? ' 等' : ''}。确认仍要继续执行吗？`,
    okText: '仍要执行',
    cancelText: '取消',
    onOk: () => onProceed(),
  })
}

function startEditTags(record: any) {
  if (!canEditRow(record)) return
  editingTagsRowId.value = record.id
  editingTagsDraft.value = Array.isArray(record.tags) ? [...record.tags] : []
}
async function saveInlineTags(record: any) {
  if (editingTagsRowId.value !== record.id) return
  const newTags = (editingTagsDraft.value || []).map(t => t.trim()).filter(Boolean)
  editingTagsRowId.value = null
  const before = JSON.stringify(record.tags || [])
  if (JSON.stringify(newTags) === before) return
  try {
    await apiAssetApi.updateAsset(record.id, { tags: newTags })
    record.tags = newTags
    loadPresetTags()
  } catch (e: any) {
    message.error('标签保存失败: ' + (e.response?.data?.detail || e.message))
  }
}

// === 行内编辑:所属项目 / 所属模块 / 所属服务(仿上面 tags 的行内编辑) ===
const editingInlineCell = ref<{ rowId: string; field: 'project' | 'module' | 'service' } | null>(null)
const editingInlineDraft = ref<string | null>(null)

// 行内下拉候选项(扁平化:名字->label / id->value);projectOptions 也被抽屉里的项目下拉复用
const projectOptions = computed(() => projects.value.map(p => ({ value: p.id, label: p.name })))
const moduleInlineOptions = computed(() => allModules.value.map(m => ({ value: m.id, label: m.name })))
const serviceInlineOptions = computed(() => allServices.value.map(s => ({ value: s.id, label: s.name })))

function startInlineEdit(record: any, field: 'project' | 'module' | 'service') {
  if (!canEditRow(record)) return
  editingInlineCell.value = { rowId: record.id, field }
  editingInlineDraft.value =
    field === 'project' ? (record.project_id ?? null)
      : field === 'module' ? (record.module_id ?? null)
        : (record.service_id ?? null)
}

async function saveInlineEdit(record: any, field: 'project' | 'module' | 'service') {
  if (editingInlineCell.value?.rowId !== record.id || editingInlineCell.value?.field !== field) return
  const value = editingInlineDraft.value ?? null
  editingInlineCell.value = null
  const before = field === 'project' ? (record.project_id ?? null)
    : field === 'module' ? (record.module_id ?? null)
      : (record.service_id ?? null)
  if (value === before) return
  const payload: any = {}
  if (field === 'project') payload.project_id = value
  else if (field === 'module') payload.module_id = value
  else payload.service_id = value
  try {
    const updated: any = await apiAssetApi.updateAsset(record.id, payload)
    if (field === 'project') record.project_id = updated.project_id ?? null
    else if (field === 'module') record.module_id = updated.module_id ?? null
    else record.service_id = updated.service_id ?? null
    message.success('已更新')
    loadAssets() // 归属变化会影响侧边栏计数与当前筛选,刷新列表+计数
  } catch (e: any) {
    message.error('保存失败: ' + (e.response?.data?.detail || e.message))
  }
}

const assets = ref<any[]>([])
const loadingAssets = ref(false)
const userStore = useUserStore()
const isAdmin = computed(() => userStore.role === 'admin' || !!userStore.userInfo?.is_superuser)
// 当前空间是否可编辑(前端按钮显隐用;真实闸门在后端 _require_space_write)
const canEditSpace = computed(() => {
  if (isAdmin.value) return true // superuser 可编辑所有空间
  if (space.value === 'baseline') return !!userStore.hasPermission('api:asset:baseline:edit')
  if (space.value === 'test') return userStore.role === 'test' || !!userStore.hasPermission('api:asset:test:edit')
  return false // dev 空间:走 owner 归属(canEditRow)
})

// 空间可写(导入/批量删除/批量标签等写操作按钮显隐;后端 _require_space_write 兜底)。
// dev 空间仅「我的文件夹」视图可写(owner 过滤、勾选的都是本人资产);「他人文件夹」「按服务」
// 视图混合了他人资产,按只读处理(仍可导出/复制到)。
const canWriteSpace = computed(() => {
  if (isAdmin.value) return true
  if (space.value === 'baseline') return !!userStore.hasPermission('api:asset:baseline:edit')
  if (space.value === 'test') return userStore.role === 'test' || !!userStore.hasPermission('api:asset:test:edit')
  if (space.value === 'dev') return sidebarMode.value === 'folder'
  return false
})

// 当前用户 id(dev 空间按 owner 逐行判可编辑用)
const currentUserId = computed(() => userStore.userInfo?.id)
// dev 空间按 owner 逐行判可编辑(基线/测试仍走 canEditSpace 页面级权限点)
function canEditRow(record: any) {
  if (canEditSpace.value) return true
  if (space.value === 'dev' && record?.owner_id && currentUserId.value && record.owner_id === currentUserId.value) return true
  return false
}

// === 跨空间复制(复制到我的开发文件夹 / 复制到测试空间) ===
const copySpaceModalVisible = ref(false)
const copySpaceTarget = ref<'dev' | 'test'>('dev')
const copySpaceSourceIds = ref<string[]>([])
const copySpaceFolderId = ref<string | null>(null)
const copySpaceProjectId = ref<string | null>(null)
const copySpaceModuleId = ref<string | null>(null)
const copySpaceServiceId = ref<string | null>(null)
const copySpaceSaving = ref(false)
// 目标测试空间需要 api:asset:test:edit(角色 test 或 admin)
const canCopyToTest = computed(() => isAdmin.value || userStore.role === 'test' || !!userStore.hasPermission('api:asset:test:edit'))

async function openCopySpace(record: any) {
  copySpaceSourceIds.value = [record.id]
  copySpaceTarget.value = 'dev'
  copySpaceFolderId.value = null
  copySpaceProjectId.value = null
  copySpaceModuleId.value = null
  copySpaceServiceId.value = null
  await loadMyFolders()
  copySpaceFolderId.value = myFolderTree.value.find(f => f.is_default)?.id || null
  copySpaceModalVisible.value = true
}
async function openCopySpaceMulti() {
  copySpaceSourceIds.value = [...selectedAssetIds.value]
  copySpaceTarget.value = 'dev'
  copySpaceFolderId.value = null
  copySpaceProjectId.value = null
  copySpaceModuleId.value = null
  copySpaceServiceId.value = null
  await loadMyFolders()
  copySpaceFolderId.value = myFolderTree.value.find(f => f.is_default)?.id || null
  copySpaceModalVisible.value = true
}
async function handleCopySpace() {
  if (!copySpaceSourceIds.value.length) return
  copySpaceSaving.value = true
  const payload: any = { asset_ids: copySpaceSourceIds.value, target_space: copySpaceTarget.value }
  if (copySpaceTarget.value === 'dev') {
    payload.folder_id = copySpaceFolderId.value || null
  } else {
    payload.project_id = copySpaceProjectId.value || null
    payload.module_id = copySpaceModuleId.value || null
    payload.service_id = copySpaceServiceId.value || null
  }
  try {
    await apiAssetApi.copyAssetsAcrossSpace(payload)
    message.success('复制成功')
    copySpaceModalVisible.value = false
    loadAssets()
    if (copySpaceTarget.value === 'dev') loadMyFolders()
  } catch (e: any) {
    message.error('复制失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    copySpaceSaving.value = false
  }
}

// === 合入基线(测试空间 → 基线空间) ===
const mergeModalVisible = ref(false)
const mergeItems = ref<{ asset_id: string; name: string; action: string; baseline_name?: string; checked: boolean }[]>([])
const mergeSaving = ref(false)
// 合入基线是 baseline 写操作(默认管理员或授 api:asset:baseline:edit)
const canMergeToBaseline = computed(() => isAdmin.value || userStore.role === 'test' || !!userStore.hasPermission('api:asset:baseline:edit'))

async function openMergeToBaseline() {
  if (!selectedAssetIds.value.length) return
  mergeSaving.value = true
  try {
    const res: any = await apiAssetApi.mergeToBaseline({ asset_ids: [...selectedAssetIds.value] }, true)
    mergeItems.value = (res?.items || []).map((it: any) => ({
      asset_id: it.asset_id,
      name: it.name,
      action: it.action,
      baseline_name: it.baseline_name || undefined,
      checked: true,
    }))
    mergeModalVisible.value = true
  } catch (e: any) {
    message.error('获取合入清单失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    mergeSaving.value = false
  }
}

async function handleMergeConfirm() {
  const checkedIds = mergeItems.value.filter((it) => it.checked).map((it) => it.asset_id)
  if (!checkedIds.length) { message.warning('请至少勾选一项'); return }
  mergeSaving.value = true
  try {
    await apiAssetApi.mergeToBaseline({ asset_ids: checkedIds }, false)
    message.success('合入基线成功')
    mergeModalVisible.value = false
    loadAssets()
  } catch (e: any) {
    message.error('合入失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    mergeSaving.value = false
  }
}

// 真实bug复盘:之前 :pagination 直接传字面量对象 { pageSize: 10, ... },每次父组件
// 重新渲染(比如勾选行选择)都会生成一个全新对象,把用户刚选好的"每页条数"冲掉，
// 表现为"选了没反应"。改成绑定这个稳定的响应式对象，配合 @change 写回即可保留选择。
const assetPagination = reactive({
  current: 1,
  pageSize: 10,
  showSizeChanger: true,
  pageSizeOptions: ['10', '20', '50', '100'],
  showTotal: (total: number) => `共 ${total} 条`,
})
function handleAssetTableChange(pag: { current?: number; pageSize?: number }) {
  if (pag.current) assetPagination.current = pag.current
  if (pag.pageSize) assetPagination.pageSize = pag.pageSize
}

// 用例类型的颜色/中文标签,与 ApiGenerationRecords.vue(AI生成记录审查页)保持一致,
// 方便同一套配色在两个页面之间对上号
const caseTypeColor: Record<string, string> = { positive: 'green', negative: 'red', boundary: 'gold', exception: 'orange' }
const caseTypeLabel: Record<string, string> = { positive: '正向', negative: '反向', boundary: '边界', exception: '异常' }

const assetColumns = ref([
  { title: '', key: 'drag', width: 36, align: 'center', fixed: 'left' },
  { title: '序号', key: 'index', width: 70, align: 'center', fixed: 'left', resizable: true },
  { title: '接口ID', dataIndex: 'id', key: 'id', width: 100, resizable: true, ellipsis: true },
  { title: '接口名称', dataIndex: 'name', key: 'name', width: 200, minWidth: 150, resizable: true },
  { title: '请求', key: 'request', width: 320, resizable: true },
  { title: '用例名称', dataIndex: 'case_name', key: 'case_name', width: 180, resizable: true, ellipsis: true },
  { title: '用例类型', key: 'case_type', width: 90, resizable: true },
  { title: '调试状态', key: 'debug_status', width: 100, resizable: true },
  { title: '版本', dataIndex: 'version', key: 'version', width: 100, resizable: true, ellipsis: true },
  { title: '备注', dataIndex: 'remark', key: 'remark', width: 200, resizable: true },
  { title: '协议', dataIndex: 'protocol_type', key: 'protocol', width: 90, resizable: true },
  { title: '所属项目', dataIndex: 'project_id', key: 'project', width: 140, resizable: true },
  { title: '模块', dataIndex: 'module_id', key: 'module', width: 140, resizable: true },
  { title: '所属服务', dataIndex: 'service_id', key: 'service', width: 140, resizable: true },
  { title: '标签', dataIndex: 'tags', key: 'tags', width: 160, resizable: true },
  { title: '创建人', key: 'created_by', width: 100, resizable: true },
  { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 150, resizable: true },
  { title: '更新人', key: 'updated_by', width: 100, resizable: true },
  { title: '更新时间', dataIndex: 'updated_at', key: 'updated_at', width: 150, resizable: true },
  { title: '操作', key: 'action', width: 260, fixed: 'right' },
])

// === 列配置:显示/隐藏 + 拖拽排序(localStorage 持久化,沿用 DefectList 惯例,按空间分别保存) ===
// 业务列(可配置)基准顺序,与 assetColumns 中除 index/action 外的 key 一致
const ASSET_BUSINESS_KEYS = ['id', 'name', 'request', 'case_name', 'case_type', 'debug_status', 'version', 'remark', 'protocol',
  'project', 'module', 'service', 'tags', 'created_by', 'created_at', 'updated_by', 'updated_at']

const assetColVisibleKey = (s: string) => `asset_list_visible_columns_v2_${s}`
const assetColOrderKey = (s: string) => `asset_list_column_order_v2_${s}`

// dev 空间默认不展示「所属项目」「模块」「用例名称」列(用户可在列配置里勾选回来);其它空间默认全显
function defaultAssetVisibleColumns(s: string): string[] {
  if (s === 'dev') return ASSET_BUSINESS_KEYS.filter(k => k !== 'project' && k !== 'module' && k !== 'case_name')
  return [...ASSET_BUSINESS_KEYS]
}

function loadAssetColumnOrder(s: string): string[] {
  const baseline = [...ASSET_BUSINESS_KEYS]
  try {
    const stored = localStorage.getItem(assetColOrderKey(s))
    if (stored) {
      const saved = JSON.parse(stored) as string[]
      if (Array.isArray(saved)) {
        const known = new Set(baseline)
        const merged = saved.filter(k => known.has(k))
        baseline.forEach(k => { if (!merged.includes(k)) merged.push(k) })
        return merged
      }
    }
  } catch (e) {
    console.warn('Failed to parse asset column order:', e)
  }
  return baseline
}

function loadAssetVisibleColumns(s: string): string[] {
  try {
    const stored = localStorage.getItem(assetColVisibleKey(s))
    if (stored) {
      const saved = JSON.parse(stored) as string[]
      if (Array.isArray(saved) && saved.length > 0) {
        // 旧缓存里没有新增的业务列(如「所属项目」),补到末尾并默认可见,
        // 否则老用户升级后新列会被静默隐藏、跟 loadAssetColumnOrder 的 merge 行为不一致
        const known = new Set(ASSET_BUSINESS_KEYS)
        const merged = saved.filter(k => known.has(k))
        ASSET_BUSINESS_KEYS.forEach(k => { if (!merged.includes(k)) merged.push(k) })
        return merged
      }
    }
  } catch (e) {
    console.warn('Failed to parse asset visible columns:', e)
  }
  return defaultAssetVisibleColumns(s)
}

const assetColumnOrder = ref<string[]>(loadAssetColumnOrder(space.value))
const assetVisibleColumns = ref<string[]>(loadAssetVisibleColumns(space.value))

function saveAssetColumnConfig() {
  localStorage.setItem(assetColVisibleKey(space.value), JSON.stringify(assetVisibleColumns.value))
  localStorage.setItem(assetColOrderKey(space.value), JSON.stringify(assetColumnOrder.value))
}

function toggleAssetColumn(key: string, checked: boolean) {
  if (checked) {
    if (!assetVisibleColumns.value.includes(key)) assetVisibleColumns.value.push(key)
  } else {
    assetVisibleColumns.value = assetVisibleColumns.value.filter(k => k !== key)
  }
  saveAssetColumnConfig()
}

function onAssetColumnReorder() {
  saveAssetColumnConfig()
}

function resetAssetColumnConfig() {
  assetColumnOrder.value = [...ASSET_BUSINESS_KEYS]
  assetVisibleColumns.value = defaultAssetVisibleColumns(space.value)
  localStorage.removeItem(assetColVisibleKey(space.value))
  localStorage.removeItem(assetColOrderKey(space.value))
}

// draggable 的 v-model:业务列对象数组(隐藏列也保留在弹窗里参与排序)
const draggableAssetColumns = computed({
  get() {
    const isDevFolder = space.value === 'dev' && sidebarMode.value === 'folder'
    return assetColumnOrder.value
      .map(k => assetColumns.value.find(c => c.key === k))
      .filter(c => {
        if (!c) return false
        // 开发环境-我的文件夹下不展示用例名称
        if (isDevFolder && c.key === 'case_name') return false
        return true
      }) as any[]
  },
  set(val: any[]) {
    assetColumnOrder.value = val.map(c => c.key)
    saveAssetColumnConfig()
  },
})

const computedAssetColumns = computed(() => {
  const hasAction =
    canEditSpace.value ||
    userStore.hasPermission('api:debug:view')

  const byKey = (k: string) => assetColumns.value.find(c => c.key === k)
  const isDevFolder = space.value === 'dev' && sidebarMode.value === 'folder'

  // 业务列:严格按 assetColumnOrder 排序,只保留勾选的; 开发环境-我的文件夹下不展示「用例名称」列
  const business = assetColumnOrder.value
    .map(k => byKey(k))
    .filter((c): c is any => {
      if (!c) return false
      if (isDevFolder && c.key === 'case_name') return false
      return assetVisibleColumns.value.includes(c.key)
    })

  const cols: any[] = []
  const dragCol = byKey('drag')
  if (dragCol) cols.push(dragCol)
  const indexCol = byKey('index')
  if (indexCol) cols.push(indexCol)
  cols.push(...business)
  if (hasAction) {
    const actionCol = byKey('action')
    if (actionCol) {
      // 只要空间允许编辑，或者在 dev 空间且不是纯他人文件夹视图(可能包含本人资产，有5个操作按钮)，操作列预留 240px
      // 纯他人资产(只读，仅调试+复制到 2 个按钮)时收窄为 130px
      const hasEditableRows = canEditSpace.value || (space.value === 'dev' && sidebarMode.value !== 'other-folder')
      const dynamicWidth = hasEditableRows ? 240 : 130
      cols.push({ ...actionCol, width: dynamicWidth })
    }
  }
  return cols
})

function handleResizeAssetColumn(w: number, col: any) {
  col.width = w;
}

// === 表格滚动条与视口高度自适应适配 ===
const assetTableWrapRef = ref<HTMLElement | null>(null)
const dynamicTableHeight = ref(typeof window !== 'undefined' ? window.innerHeight - 380 : 500)

const tableScrollX = computed(() => {
  const sum = computedAssetColumns.value.reduce((total: number, col: any) => {
    return total + (typeof col.width === 'number' ? col.width : 120)
  }, 0)
  return Math.max(sum, 1500)
})

const tableScrollY = computed(() => {
  return `${dynamicTableHeight.value}px`
})

function updateTableHeight() {
  if (assetTableWrapRef.value) {
    const wrapHeight = assetTableWrapRef.value.clientHeight
    // 扣除表头高度 (~45px) 与 底部分页条高度及边距 (~50px)
    const available = wrapHeight - 95
    dynamicTableHeight.value = Math.max(available, 180)
  }
}

// === 弹窗 ===
const moduleModalVisible = ref(false)
const isCreatingModule = ref(true)
const moduleForm = ref({ name: '', parent_id: null as string | null })
const selectedModule = ref<Module | null>(null)

// === 服务维护弹窗 ===
const serviceModalVisible = ref(false)
const isCreatingService = ref(true)
const serviceForm = ref({ name: '', parent_id: null as string | null })
const selectedService = ref<Service | null>(null)

// === 文件夹维护弹窗 ===
const folderModalVisible = ref(false)
const isCreatingFolder = ref(true)
const folderForm = ref({ name: '', parent_id: null as string | null })
const selectedFolder = ref<PersonalFolder | null>(null)

// === 新建/编辑项目弹窗 ===
const projectModalVisible = ref(false)
const isCreatingProject = ref(true)
const editingProject = ref<Project | null>(null)
const projectForm = ref({
  name: '',
  code: '',
  description: '',
  isMockSync: false,
  specUrl: 'http://172.16.14.201:3000/openapi.yaml',
})
const editingSyncSource = computed(() => {
  if (isCreatingProject.value || !editingProject.value) return null
  return allTestSyncSources.value.find(s => s.target_project_id === editingProject.value!.id) || null
})
function handleCreateProject() {
  isCreatingProject.value = true
  editingProject.value = null
  projectForm.value = {
    name: '',
    code: '',
    description: '',
    isMockSync: false,
    specUrl: 'http://172.16.14.201:3000/openapi.yaml',
  }
  projectModalVisible.value = true
}
function handleEditProject(p: Project) {
  if (p.webtmux_project_id) {
    message.info('外部同步项目请在项目管理中维护')
    return
  }
  const existingSrc = allTestSyncSources.value.find(s => s.target_project_id === p.id)
  isCreatingProject.value = false
  editingProject.value = p
  projectForm.value = {
    name: p.name || '',
    code: p.code || '',
    description: p.description || '',
    isMockSync: !!existingSrc,
    specUrl: existingSrc?.spec_url || 'http://172.16.14.201:3000/openapi.yaml',
  }
  projectModalVisible.value = true
}
async function handleSaveProject() {
  const name = projectForm.value.name.trim()
  const code = projectForm.value.code.trim()
  const description = projectForm.value.description.trim()
  if (!name) return message.warning('请输入项目名称')
  if (!code) return message.warning('请输入项目编码')
  if (!/^[a-zA-Z][a-zA-Z0-9_-]*$/.test(code))
    return message.warning('项目编码需以字母开头,仅含字母/数字/下划线/中划线')
  try {
    if (isCreatingProject.value) {
      const created: any = await projectApi.create({
        name,
        code,
        description: description || undefined,
      })
      if (space.value === 'test' && projectForm.value.isMockSync && created?.id) {
        const specUrl = projectForm.value.specUrl.trim()
        await apiSyncApi.createSource({
          name: `${name} Mock源`,
          source_type: specUrl ? 'openapi_url' : 'local_yaml',
          spec_url: specUrl || undefined,
          target_space: 'test',
          target_project_id: created.id,
        })
        await loadProjectSyncSources()
        selectedProjectKeys.value = [created.id]
        selectedProjectId.value = created.id
      }
      message.success('创建成功')
      projectModalVisible.value = false
      await loadProjects()
      loadAssetCounts()   // 新项目接口数为 0,但它是本地项目不会被隐藏
      if (space.value === 'test' && projectForm.value.isMockSync) {
        loadAssets()
      }
    } else if (editingProject.value) {
      const projectId = editingProject.value.id
      await projectApi.update(projectId, {
        name,
        code,
        description,
      })
      if (space.value === 'test' && projectForm.value.isMockSync) {
        const specUrl = projectForm.value.specUrl.trim()
        const existingSrc = editingSyncSource.value
        if (existingSrc) {
          await apiSyncApi.updateSource(existingSrc.id, {
            name: `${name} Mock源`,
            source_type: specUrl ? 'openapi_url' : 'local_yaml',
            spec_url: specUrl || null,
          })
        } else {
          await apiSyncApi.createSource({
            name: `${name} Mock源`,
            source_type: specUrl ? 'openapi_url' : 'local_yaml',
            spec_url: specUrl || undefined,
            target_space: 'test',
            target_project_id: projectId,
          })
        }
        await loadProjectSyncSources()
      }
      message.success('保存成功')
      projectModalVisible.value = false
      await loadProjects()
      loadAssetCounts()
      loadAssets()
    }
  } catch (e: any) {
    message.error((isCreatingProject.value ? '创建失败: ' : '保存失败: ') + (e.response?.data?.detail || e.message))
  }
}
function handleDeleteProject(p: Project) {
  if (p.webtmux_project_id) {
    message.info('外部同步项目不支持在此删除')
    return
  }
  const count = assetCounts.value.by_project?.[p.id] || 0
  Modal.confirm({
    title: '删除项目',
    content: `确定要删除项目「${p.name}」吗？${count > 0 ? `当前空间下该项目包含 ${count} 个接口，` : ''}删除项目将级联清除该项目关联的接口资产、模块、同步源及测试场景。`,
    okText: '下一步',
    okType: 'danger',
    cancelText: '取消',
    onOk() {
      Modal.confirm({
        title: '二次确认：彻底删除项目',
        content: `请再次确认：即将永久删除项目「${p.name}」${p.code ? `（编码：${p.code}）` : ''}，删除后该项目下所有数据均无法恢复！`,
        okText: '确认彻底删除',
        okType: 'danger',
        cancelText: '取消',
        async onOk() {
          try {
            await projectApi.delete(p.id)
            message.success('项目已删除')
            if (selectedProjectId.value === p.id || selectedProjectKeys.value.includes(p.id)) {
              selectedProjectKeys.value = ['all']
              selectedProjectId.value = 'all'
            }
            await Promise.all([loadProjects(), loadProjectSyncSources()])
            loadModulesForFilter()
            loadAssetCounts()
            loadAssets()
          } catch (e: any) {
            message.error('删除失败: ' + (e.response?.data?.detail || e.message))
          }
        },
      })
    },
  })
}

function handleCreateFolder() {
  isCreatingFolder.value = true
  selectedFolder.value = null
  folderForm.value = { name: '', parent_id: null }
  folderModalVisible.value = true
}
function handleEditFolder(f: PersonalFolder) {
  isCreatingFolder.value = false
  selectedFolder.value = f
  folderForm.value = { name: f.name, parent_id: f.parent_id }
  folderModalVisible.value = true
}
async function handleSaveFolder() {
  if (!folderForm.value.name.trim()) return message.warning('请输入文件夹名称')
  const payload: any = { name: folderForm.value.name.trim(), parent_id: folderForm.value.parent_id || null }
  try {
    if (isCreatingFolder.value) {
      await apiAssetApi.createPersonalFolder(payload)
      message.success('创建成功')
    } else if (selectedFolder.value) {
      await apiAssetApi.updatePersonalFolder(selectedFolder.value.id, payload)
      message.success('保存成功')
    }
    folderModalVisible.value = false
    loadMyFolders()
  } catch (e: any) { message.error('保存失败: ' + (e.response?.data?.detail || e.message)) }
}
async function handleDeleteFolder(f: PersonalFolder) {
  try {
    await apiAssetApi.deletePersonalFolder(f.id)
    message.success('删除成功')
    if (selectedFolderKey.value === f.id) selectedFolderKey.value = 'folder-all'
    loadMyFolders()
    loadAssets()
  } catch (e: any) { message.error('删除失败: ' + (e.response?.data?.detail || e.message)) }
}

// === 数据加载 ===
async function loadProjects() {
  loadingProjects.value = true
  try {
    const res: any = await projectApi.list({ page: 1, size: 100 })
    projects.value = res.items || res
    if (moduleTree.value?.length) {
      for (const g of moduleTree.value) {
        if (g.isGroup) {
          if (!g.project_id || g.project_id === '__global__') {
            g.name = '全局公共模块'
          } else {
            const p = projects.value.find(p => String(p.id) === String(g.project_id))
            if (p?.name) g.name = p.name
          }
        }
      }
    }
  } catch { message.error('加载项目失败') }
  finally { loadingProjects.value = false }
}

watch(projects, (newProjects) => {
  if (moduleTree.value?.length && newProjects?.length) {
    for (const g of moduleTree.value) {
      if (g.isGroup && g.project_id) {
        const p = newProjects.find(p => String(p.id) === String(g.project_id))
        if (p?.name) g.name = p.name
      }
    }
  }
}, { deep: true })

function formatDate(date: string | null) {
  if (!date) return '-'
  return dayjs(date).format('YYYY-MM-DD HH:mm:ss')
}

/** 加载右侧模块下拉（按项目模式用） */
async function loadModulesForFilter() {
  try {
    const pid = ['all', 'none'].includes(selectedProjectId.value) ? undefined : selectedProjectId.value
    const data: any = await apiAssetApi.getModuleTree(pid)
    modules.value = data || []
  } catch { /* ignore */ }
}

// 侧边栏每一行展示的接口数量,{project_id/module_id(或"none"): count}——单独一次GROUP BY
// 查询拿到,不是把全部资产拉到前端数,跟着 loadAssets() 一起刷新,保证增删资产/切换筛选后
// 数字不会过期
const assetCounts = ref<{ total: number; by_project: Record<string, number>; by_module: Record<string, number>; by_service: Record<string, number> }>({ total: 0, by_project: {}, by_module: {}, by_service: {} })
async function loadAssetCounts() {
  try {
    const data: any = await apiAssetApi.getCounts(space.value)
    assetCounts.value = { total: data.total || 0, by_project: data.by_project || {}, by_module: data.by_module || {}, by_service: data.by_service || {} }
  } catch { /* 统计加载失败不影响主功能,侧边栏数字就先不显示 */ }
}

// 「按项目」侧栏:影子同步项目(webtmux_project_id 非空)若接口数为 0 则默认隐藏;
// 本地自建项目(webtmux_project_id 为空)即使接口数为 0 也显示。
const visibleProjects = computed(() => projects.value.filter(p => {
  if (!p.webtmux_project_id || syncProjectIdSet.value.has(p.id)) return true
  return (assetCounts.value.by_project[p.id] || 0) > 0
}))

// 预设标签候选,来自现有接口资产已用过的标签,按使用频率降序聚合(非独立标签库表)。
// 打字筛选时常用标签排前面,减少用户重复造近义词标签;标签保存成功后会重新拉一次
// 保证新标签立刻进入候选池。
const presetTags = ref<string[]>([])
const presetTagOptions = computed(() => [
  { value: '__none__', label: '【无标签】' },
  ...presetTags.value.filter(t => t !== '__none__').map(t => ({ value: t, label: t }))
])
async function loadPresetTags() {
  try {
    const data: any = await apiAssetApi.getTags(space.value)
    presetTags.value = (data || []).map((t: any) => t.name)
  } catch { /* 加载失败不影响主功能,退化为纯自由输入 */ }
}

/** 加载左侧模块列表（按模块模式用）*/
async function loadAllModules() {
  try {
    if (projects.value.length === 0) {
      loadProjects()
    }
    // 传入 'all' 返回所有模块（包含属于不同项目的）
    const data: any = await apiAssetApi.getModuleTree('all')
    // 模块按 project_id 分组：最上级挂所属项目，项目节点下再挂模块父子树（全局模块归「全局」）
    moduleTree.value = groupModulesByProject(data || [])
    allModules.value = flattenModules(moduleTree.value)
    // 默认展开所有项目分组，让用户直接看到项目下的模块
    if (expandedModuleKeys.value.length === 0 && moduleTree.value.length > 0) {
      expandedModuleKeys.value = moduleTree.value.map(g => g.id)
    }
  } catch { /* ignore */ }
}

function getProjectGroupName(m: any): string {
  if (!m.project_id || m.project_id === '__global__') {
    return m.name || '全局公共模块'
  }
  const p = projects.value.find(p => String(p.id) === String(m.project_id))
  return p?.name || m.name || '未命名项目'
}

function getProjectGroupAssetCount(group: any): number {
  let count = 0
  const countModule = (mods: Module[]) => {
    for (const mod of mods) {
      count += (assetCounts.value.by_module[mod.id] || 0)
      if (mod.children?.length) countModule(mod.children)
    }
  }
  if (group.children?.length) countModule(group.children)
  return count
}

/** 把按 parent_id 建好的模块森林，改造成「项目分组 → 模块树」两级结构（最上级挂所属项目） */
function groupModulesByProject(rawTree: Module[]): Module[] {
  const groups = new Map<string, Module[]>()
  const order: string[] = []
  for (const top of rawTree) {
    const pid = top.project_id != null ? String(top.project_id) : '__global__'
    if (!groups.has(pid)) {
      groups.set(pid, [])
      order.push(pid)
    }
    groups.get(pid)!.push(top)
  }
  return order.map(pid => {
    const proj = pid === '__global__' ? null : projects.value.find(p => String(p.id) === pid)
    const defaultName = pid === '__global__' ? '全局公共模块' : '未命名项目'
    return {
      id: `group:${pid}`,
      name: proj?.name || defaultName,
      parent_id: null,
      project_id: pid === '__global__' ? null : pid,
      isGroup: true,
      children: groups.get(pid) || [],
    }
  })
}

function flattenModules(list: Module[], depth = 0): Module[] {
  const result: Module[] = []
  for (const m of list) {
    result.push({ ...m, depth })
    if (m.children?.length) result.push(...flattenModules(m.children, depth + 1))
  }
  return result
}

/** 加载左侧服务列表（按服务模式用）*/
async function loadAllServices() {
  try {
    // 服务是全局的,不需要传 project_id
    const data: any = await apiAssetApi.getServiceTree()
    serviceTree.value = data || []
    allServices.value = flattenServices(data || [])
  } catch { /* ignore */ }
}

function flattenServices(list: Service[], depth = 0): Service[] {
  const result: Service[] = []
  for (const s of list) {
    result.push({ ...s, depth })
    if (s.children?.length) result.push(...flattenServices(s.children, depth + 1))
  }
  return result
}

// === 模块/服务树的收缩/展开 ===
// 默认全部收起(只显示顶层),避免「按模块/按服务」全部铺开时数据太多。
// expanded* 存的是「被展开的父节点 id」集合;不在集合里的父节点,其子节点不渲染。
const expandedModuleKeys = ref<string[]>([])
const expandedServiceKeys = ref<string[]>([])

/** 递归收集「有子节点」的节点 id,供「全部展开」使用 */
function collectParentIds<T extends { id: string; children?: T[] }>(tree: T[]): string[] {
  const ids: string[] = []
  for (const n of tree) {
    if (n.children?.length) {
      ids.push(n.id)
      ids.push(...collectParentIds(n.children))
    }
  }
  return ids
}

/** 按展开状态递归拍平为可见列表(带 depth),取代全量拍平 */
function buildVisibleList<T extends { id: string; children?: T[] }>(tree: T[], expanded: string[], depth = 0): (T & { depth: number })[] {
  const result: (T & { depth: number })[] = []
  for (const n of tree) {
    result.push({ ...n, depth })
    if (n.children?.length && expanded.includes(n.id)) {
      result.push(...buildVisibleList(n.children, expanded, depth + 1))
    }
  }
  return result
}

const visibleModules = computed(() => buildVisibleList(moduleTree.value, expandedModuleKeys.value))
const visibleServices = computed(() => buildVisibleList(serviceTree.value, expandedServiceKeys.value))

const isModuleExpanded = (id: string) => expandedModuleKeys.value.includes(id)
const isServiceExpanded = (id: string) => expandedServiceKeys.value.includes(id)

function toggleModuleExpand(id: string) {
  const i = expandedModuleKeys.value.indexOf(id)
  if (i >= 0) expandedModuleKeys.value.splice(i, 1)
  else expandedModuleKeys.value.push(id)
}
function toggleServiceExpand(id: string) {
  const i = expandedServiceKeys.value.indexOf(id)
  if (i >= 0) expandedServiceKeys.value.splice(i, 1)
  else expandedServiceKeys.value.push(id)
}

const allModulesExpanded = computed(() => {
  const parents = collectParentIds(moduleTree.value)
  return parents.length > 0 && parents.every(id => expandedModuleKeys.value.includes(id))
})
const allServicesExpanded = computed(() => {
  const parents = collectParentIds(serviceTree.value)
  return parents.length > 0 && parents.every(id => expandedServiceKeys.value.includes(id))
})

function toggleAllModules() {
  expandedModuleKeys.value = allModulesExpanded.value ? [] : collectParentIds(moduleTree.value)
}
function toggleAllServices() {
  expandedServiceKeys.value = allServicesExpanded.value ? [] : collectParentIds(serviceTree.value)
}

async function loadAssets() {
  loadingAssets.value = true
  try {
    const params: any = { keyword: searchText.value || undefined, space: space.value }
    const UUID_REGEX = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
    if (sidebarMode.value === 'folder') {
      // 我的文件夹:只显示我自己的 dev 资产,选中具体文件夹时按 folder_id 过滤
      if (selectedFolderKey.value && UUID_REGEX.test(selectedFolderKey.value)) {
        params.folder_id = selectedFolderKey.value
      }
    } else if (sidebarMode.value === 'other-folder') {
      if (selectedOtherFolderKey.value && UUID_REGEX.test(selectedOtherFolderKey.value)) {
        params.folder_id = selectedOtherFolderKey.value
      }
    }
    if (urlSearchText.value) params.url_keyword = urlSearchText.value
    if (tagFilter.value.length) params.tags = tagFilter.value.join(',')
    if (versionFilter.value) params.version = versionFilter.value

    if (sidebarMode.value === 'project') {
      // 左侧按项目，右侧按模块
      params.project_id = selectedProjectId.value
      if (filterModuleId.value) params.module_id = filterModuleId.value
    } else if (sidebarMode.value === 'module') {
      // 左侧按模块，右侧按项目
      const selMod = selectedModuleKeys.value[0]
      if (selMod === 'module-all') {
        // 全部模块 - 不加模块筛选
        params.project_id = 'all'
      } else if (selMod === 'module-none') {
        // 未归类 - module_id 为 null
        params.module_id = 'none'
        params.project_id = 'all'
      } else if (selMod) {
        params.module_id = selMod
        params.project_id = 'all'
      } else {
        params.project_id = 'all'
      }
      if (filterProjectId.value) params.project_id = filterProjectId.value
    } else if (sidebarMode.value === 'service') {
      // 左侧按服务，右侧按项目
      const selService = selectedServiceKeys.value[0]
      if (selService === 'service-all') {
        // 全部服务 - 不加服务筛选
        params.project_id = 'all'
      } else if (selService === 'service-none') {
        // 未归类 - service_id 为 null
        params.service_id = 'none'
        params.project_id = 'all'
      } else if (selService) {
        params.service_id = selService
        params.project_id = 'all'
      } else {
        params.project_id = 'all'
      }
      if (filterProjectId.value) params.project_id = filterProjectId.value
    }

    const data: any = await apiAssetApi.listAssets(params)
    let filtered = data || []
    if (space.value === 'dev') {
      const me = userStore.userInfo?.id
      if (sidebarMode.value === 'folder') filtered = filtered.filter((a: any) => a.owner_id === me)
      else if (sidebarMode.value === 'other-folder') filtered = filtered.filter((a: any) => a.owner_id !== me)
    }
    if (activeProtocol.value) filtered = filtered.filter((a: any) => a.protocol_type === activeProtocol.value)
    rawAssets.value = filtered
    applyClientFilters()
    // 用后端落库的调试状态初始化「调试状态」列(刷新后仍能显示)
    filtered.forEach((a: any) => {
      if (a.debug_status) {
        assetDebugStatus.value[a.id] = { status: a.debug_status, error: a.debug_error }
      }
    })
    loadAssetCounts()
  } catch (e: any) { message.error('获取资产失败: ' + (e.response?.data?.detail || e.message)) }
  finally { loadingAssets.value = false }
}

// 从"执行记录-结果详情"的"调试"按钮跳转过来:sessionStorage 里带着失败步骤的当前配置
// +执行时的真实变量快照,直接打开对应接口的调试面板并预填,不用手动重新配一遍
const route = useRoute()
const router = useRouter()
const DEBUG_HANDOFF_KEY = 'api_debug_handoff'
async function consumeDebugHandoff() {
  if (route.query.debugFromExecution !== '1') return
  const raw = sessionStorage.getItem(DEBUG_HANDOFF_KEY)
  sessionStorage.removeItem(DEBUG_HANDOFF_KEY)
  // 清掉query,避免刷新页面重复触发
  router.replace({ query: {} })
  if (!raw) return
  try {
    const handoff = JSON.parse(raw)
    const asset: any = await apiAssetApi.getAsset(handoff.assetId)
    // 用失败步骤的实际配置覆盖资产当前config,而不是资产自己存的(可能已经跟当时不一样了)——
    // 目的是精确复现那次失败,handleDebugAsset 只认这个扁平config形状
    handleDebugAsset({ ...asset, config: handoff.config, __debugStepName: handoff.stepName })
    if (handoff.environmentId) {
      selectedEnvId.value = handoff.environmentId
      try {
        const env: any = await environmentApi.get(handoff.environmentId)
        envVariables.value = { ...(env.variables || []).reduce((acc: Record<string, string>, v: any) => {
          if (v.key) acc[v.key] = v.value
          return acc
        }, {}), ...(handoff.variables || {}) }
      } catch {
        envVariables.value = handoff.variables || {}
      }
    } else {
      envVariables.value = handoff.variables || {}
    }
    message.info('已带入失败步骤的配置和执行时的真实变量,可以直接调试')
  } catch (e: any) {
    message.error('加载调试参数失败: ' + (e.response?.data?.detail || e.message))
  }
}

let tableResizeObserver: ResizeObserver | null = null

onMounted(async () => {
  await Promise.all([loadProjects(), loadModulesForFilter(), loadAllModules(), loadAllServices(), loadCertificates(), loadAssetCounts(), loadPresetTags(), loadSpaceRequirements()])
  if (space.value === 'dev') {
    // 刷新直接进入 dev 空间时(space 从 localStorage 读、watch 不触发),补一次文件夹加载
    loadMyFolders()
    loadOtherFolders()
  }
  loadAssets()
  consumeDebugHandoff()

  nextTick(() => {
    updateTableHeight()
    if (assetTableWrapRef.value && typeof ResizeObserver !== 'undefined') {
      tableResizeObserver = new ResizeObserver(() => {
        updateTableHeight()
      })
      tableResizeObserver.observe(assetTableWrapRef.value)
    }
  })
  window.addEventListener('resize', updateTableHeight)
})

onUnmounted(() => {
  if (tableResizeObserver) tableResizeObserver.disconnect()
  window.removeEventListener('resize', updateTableHeight)
})

watch(collapsed, () => {
  nextTick(() => updateTableHeight())
})

// 监听侧边栏 Tab 切换: 重置所有筛选，然后加载资产，并记住这次选择供下次进入使用
watch(sidebarMode, () => {
  localStorage.setItem(SIDEBAR_MODE_CACHE_KEY, sidebarMode.value)
  filterModuleId.value = undefined
  filterProjectId.value = undefined
  selectedModuleKeys.value = ['module-all']
  selectedServiceKeys.value = ['service-all']
  selectedProjectKeys.value = ['all']
  selectedProjectId.value = 'all'
  if (sidebarMode.value === 'module') loadAllModules()
  else if (sidebarMode.value === 'service') loadAllServices()
  else if (sidebarMode.value === 'folder') loadMyFolders()
  else if (sidebarMode.value === 'other-folder') loadOtherFolders()
  else loadModulesForFilter()
  loadAssets()
})

// 监听空间切换:重新加载资产(记住选择已由 spaceStore 统一处理;分类树共享,无需重建侧栏)
watch(space, () => {
  // 列配置按空间分别持久化,切换空间时重载对应空间的列配置
  assetColumnOrder.value = loadAssetColumnOrder(space.value)
  assetVisibleColumns.value = loadAssetVisibleColumns(space.value)
  if (space.value === 'dev') {
    // dev 空间隐藏 按项目/按模块,当前停在它们上面时落到「我的文件夹」
    if (sidebarMode.value === 'project' || sidebarMode.value === 'module') {
      sidebarMode.value = 'folder'
    }
    loadMyFolders()
    loadOtherFolders()
  } else if (sidebarMode.value === 'folder' || sidebarMode.value === 'other-folder') {
    sidebarMode.value = 'project'
  }
  loadAssets()
})

// 按项目模式：项目切换 (已由 selectedProjectKeys watcher 更新 selectedProjectId)
watch(selectedProjectId, () => {
  if (sidebarMode.value !== 'project') return  // 防止跨模式触发
  filterModuleId.value = undefined
  loadModulesForFilter()
  loadAssets()
})

// 监听其他过滤器
watch([selectedModuleKeys, selectedServiceKeys, filterModuleId, filterProjectId, activeProtocol, caseTypeFilter, tagFilter], () => loadAssets())

function handleSearch() {
  assetPagination.current = 1
  loadAssets()
}

// 新建模块
function handleCreateModule() {
  isCreatingModule.value = true
  moduleForm.value = {
    name: '',
    parent_id: null
  }
  moduleModalVisible.value = true
}

// 编辑模块名称——只改 name,不动 id/project_id,已关联该模块的资产(module_id 外键)不受影响
function handleEditModule(module: Module) {
  isCreatingModule.value = false
  selectedModule.value = module
  moduleForm.value = { name: module.name, parent_id: module.parent_id }
  moduleModalVisible.value = true
}

async function handleSaveModule() {
  if (!moduleForm.value.name.trim()) {
    message.warning('请输入模块名称')
    return
  }
  try {
    const payload: any = { name: moduleForm.value.name.trim(), parent_id: moduleForm.value.parent_id || null }
    if (isCreatingModule.value) {
      const pid = sidebarMode.value === 'project' && !['all', 'none'].includes(selectedProjectId.value)
        ? selectedProjectId.value
        : null
      payload.project_id = pid
      await apiAssetApi.createModule(payload)
      message.success('创建成功')
    } else if (selectedModule.value) {
      await apiAssetApi.updateModule(selectedModule.value.id, payload)
      message.success('更新成功')
    }
    moduleModalVisible.value = false
    loadModulesForFilter()
    loadAllModules()
  } catch (e: any) {
    message.error(e.response?.data?.detail || '操作失败')
  }
}

async function handleDeleteAsset(asset: any) {
  Modal.confirm({
    title: '删除资产', content: `确定删除资产「${asset.name}」？`, okType: 'danger',
    async onOk() {
      try {
        await apiAssetApi.deleteAsset(asset.id)
        message.success('删除成功')
        loadAssets()
        if (space.value === 'dev') loadMyFolders()
      } catch { message.error('删除失败') }
    },
  })
}

async function handleCopyAsset(asset: any) {
  try {
    const currentPid =
      sidebarMode.value === 'project' && selectedProjectId.value && !['all', 'none'].includes(selectedProjectId.value)
        ? selectedProjectId.value
        : filterProjectId.value || null
    await apiAssetApi.copy(asset.id, currentPid)
    message.success('复制成功')
    loadAssets()
    if (space.value === 'dev') loadMyFolders()
  } catch (e: any) {
    message.error('复制失败: ' + (e.response?.data?.detail || e.message))
  }
}

async function moveAsset(record: any, position: 'top' | 'up' | 'down' | 'bottom') {
  const isDevFolder = space.value === 'dev' && !!record.folder_id
  const targetList = isDevFolder
    ? assets.value.filter((a: any) => a.folder_id === record.folder_id)
    : assets.value

  const idx = targetList.findIndex((a: any) => a.id === record.id)
  if (idx === -1) return
  if (position === 'top' && idx === 0) return
  if (position === 'up' && idx === 0) return
  if (position === 'down' && idx === targetList.length - 1) return
  if (position === 'bottom' && idx === targetList.length - 1) return

  const payload: { before_id?: string; after_id?: string } = {}
  if (position === 'top') payload.before_id = targetList[0].id
  else if (position === 'up') payload.before_id = targetList[idx - 1].id
  else if (position === 'down') payload.after_id = targetList[idx + 1].id
  else payload.after_id = targetList[targetList.length - 1].id

  try {
    if (isDevFolder) {
      await apiAssetApi.moveAssetInFolder(record.id, payload)
      await loadMyFolders()
    } else {
      await apiAssetApi.move(record.id, payload)
    }
    await loadAssets()
    message.success('排序已更新')
  } catch (e: any) {
    message.error('排序失败: ' + (e.response?.data?.detail || e.message))
  }
}

const dragAssetId = ref<string | null>(null)

function onAssetDragStart(e: DragEvent, record: any) {
  dragAssetId.value = record.id
  if (e.dataTransfer) {
    e.dataTransfer.effectAllowed = 'move'
    e.dataTransfer.setData('text/plain', record.id) // Firefox 需要 setData 才会启动拖拽
  }
}

function onAssetDragEnd() {
  dragAssetId.value = null
}

function assetCustomRow(record: any) {
  return {
    onDragover: (e: DragEvent) => {
      e.preventDefault()
      if (e.dataTransfer) e.dataTransfer.dropEffect = 'move'
    },
    onDragenter: (e: DragEvent) => { e.preventDefault() },
    onDrop: (e: DragEvent) => handleAssetDrop(record, e),
  }
}

async function handleAssetDrop(target: any, e: DragEvent) {
  e.preventDefault()
  const sourceId = dragAssetId.value || (dragFolderSource.value?.type === 'asset' ? dragFolderSource.value.id : null)
  dragAssetId.value = null
  dragFolderSource.value = null
  if (!sourceId || sourceId === target.id) return

  const rowEl = (e.currentTarget as HTMLElement) || (e.target as HTMLElement)?.closest('tr')
  const rect = rowEl ? rowEl.getBoundingClientRect() : null
  const before = rect && rect.height > 0 ? (e.clientY - rect.top) < rect.height / 2 : true
  const payload: { before_id?: string; after_id?: string } = {}
  if (before) payload.before_id = target.id
  else payload.after_id = target.id

  const source = assets.value.find((a: any) => a.id === sourceId)
  const isDevFolder = space.value === 'dev' && (sidebarMode.value === 'folder' || !!source?.folder_id || !!target?.folder_id)

  try {
    if (isDevFolder && (target?.folder_id || source?.folder_id)) {
      // 跨文件夹拖拽时，先将 source 更新到 target 所在文件夹
      if (source && target && (source.folder_id ?? null) !== (target.folder_id ?? null) && target.folder_id) {
        await apiAssetApi.updateAsset(sourceId, { folder_id: target.folder_id })
      }
      await apiAssetApi.moveAssetInFolder(sourceId, payload)
      await loadMyFolders()
    } else {
      await apiAssetApi.move(sourceId, payload)
    }
    await loadAssets()
    message.success('排序已更新')
  } catch (err: any) {
    message.error('排序失败: ' + (err.response?.data?.detail || err.message))
  }
}

function handleBatchDelete() {
  if (selectedAssetIds.value.length === 0) {
    message.warning('请先勾选要删除的接口')
    return
  }
  Modal.confirm({
    title: '批量删除接口',
    content: `确定删除已勾选的 ${selectedAssetIds.value.length} 个接口？删除后，引用这些接口的场景步骤将不再关联该资产（步骤本身保留）。`,
    okText: '删除',
    okType: 'danger',
    async onOk() {
      try {
        await apiAssetApi.batchDelete(selectedAssetIds.value)
        message.success(`已删除 ${selectedAssetIds.value.length} 个接口`)
        selectedAssetIds.value = []
        loadAssets()
        if (space.value === 'dev') loadMyFolders()
      } catch (e: any) {
        message.error('批量删除失败: ' + (e.response?.data?.detail || e.message))
      }
    },
  })
}

async function handleDeleteModule(module: any) {
  Modal.confirm({
    title: '删除模块',
    content: `确定删除模块「${module.name}」？该模块下的接口将被移至“未归类”。`,
    okType: 'danger',
    async onOk() {
      try {
        await apiAssetApi.deleteModule(module.id)
        message.success('删除成功')
        await loadAllModules()
        if (selectedModuleKeys.value.includes(module.id)) {
          selectedModuleKeys.value = ['module-all']
        }
        loadAssets()
      } catch (e: any) {
        message.error(e.response?.data?.detail || '删除失败')
      }
    },
  })
}

// 父服务候选:扁平 allServices 列表,编辑时排除自身(避免把服务挂到自己下面成环)
const serviceParentOptions = computed(() =>
  allServices.value.filter(s => !(!isCreatingService.value && selectedService.value && s.id === selectedService.value.id))
)

// 新建服务
function handleCreateService() {
  isCreatingService.value = true
  serviceForm.value = {
    name: '',
    parent_id: null
  }
  serviceModalVisible.value = true
}

// 编辑服务名称——只改 name,不动 id,已关联该服务的资产(service_id 外键)不受影响
function handleEditService(service: Service) {
  isCreatingService.value = false
  selectedService.value = service
  serviceForm.value = { name: service.name, parent_id: service.parent_id }
  serviceModalVisible.value = true
}

async function handleSaveService() {
  if (!serviceForm.value.name.trim()) {
    message.warning('请输入服务名称')
    return
  }
  try {
    const payload: any = { name: serviceForm.value.name.trim(), parent_id: serviceForm.value.parent_id || null }
    if (isCreatingService.value) {
      await apiAssetApi.createService(payload)
      message.success('创建成功')
    } else if (selectedService.value) {
      await apiAssetApi.updateService(selectedService.value.id, payload)
      message.success('更新成功')
    }
    serviceModalVisible.value = false
    await loadAllServices()
    loadAssets()
  } catch (e: any) {
    message.error(e.response?.data?.detail || '操作失败')
  }
}

async function handleDeleteService(service: any) {
  Modal.confirm({
    title: '删除服务',
    content: `确定删除服务「${service.name}」？该服务下的接口将被移至“未归类”。`,
    okType: 'danger',
    async onOk() {
      try {
        await apiAssetApi.deleteService(service.id)
        message.success('删除成功')
        await loadAllServices()
        if (selectedServiceKeys.value.includes(service.id)) {
          selectedServiceKeys.value = ['service-all']
        }
        loadAssets()
      } catch (e: any) {
        message.error(e.response?.data?.detail || '删除失败')
      }
    },
  })
}

const getProjectName = (id?: string | null) => {
  if (!id) return ''
  if (id === 'all') return '全部接口'
  if (id === 'none') return '未归类 (空项目)'
  return projects.value.find(p => p.id === id)?.name || '未知项目'
}
const getSelectedModuleName = () =>
  selectedModuleKeys.value.length > 0
    ? (allModules.value.find(m => m.id === selectedModuleKeys.value[0])?.name || '选中模块')
    : '全部接口 (按模块)'

const getSelectedServiceName = () =>
  selectedServiceKeys.value[0] === 'service-all'
    ? '全部服务 (按服务)'
    : (allServices.value.find(s => s.id === selectedServiceKeys.value[0])?.name || '选中服务')

const headerTitle = () =>
  sidebarMode.value === 'project'
    ? getProjectName(selectedProjectId.value)
    : sidebarMode.value === 'module'
      ? getSelectedModuleName()
      : sidebarMode.value === 'service'
        ? getSelectedServiceName()
        : sidebarMode.value === 'folder'
          ? '我的文件夹'
          : '他人文件夹'

function getModuleNameByAsset(asset: any): string {
  const target = asset?.value ? asset.value : asset
  if (!target || !target.module_id) return '-'
  // 递归寻找
  const findName = (nodes: Module[], id: string): string | null => {
    for (const node of nodes) {
      if (node.id === id) return node.name
      if (node.children && node.children.length) {
        const found = findName(node.children, id)
        if (found) return found
      }
    }
    return null
  }
  return findName(allModules.value, target.module_id) || target.module_id
}

function getServiceNameByAsset(asset: any): string {
  const target = asset?.value ? asset.value : asset
  if (!target || !target.service_id) return '-'
  // 服务是父子层级,只显示子名看不出父是谁;沿 parent_id 往上拼成「父 / 子」全路径
  const byId = new Map<string, Service>()
  for (const s of allServices.value) byId.set(s.id, s)
  const names: string[] = []
  let cur = byId.get(target.service_id)
  let guard = 0
  while (cur && guard < allServices.value.length) {
    names.unshift(cur.name)
    cur = cur.parent_id ? byId.get(cur.parent_id) : undefined
    guard++
  }
  return names.length ? names.join(' / ') : target.service_id
}

// 缓存所有个人文件夹节点(我的 + 他人)，方便沿 parent_id 溯源拼出完整路径
const allPersonalFolderMap = computed(() => {
  const map = new Map<string, { folder: PersonalFolder; isMy: boolean }>()
  const collect = (list: PersonalFolder[], isMy: boolean) => {
    for (const f of list) {
      map.set(f.id, { folder: f, isMy })
      if (f.children && f.children.length) {
        collect(f.children, isMy)
      }
    }
  }
  collect(myFolderTree.value, true)
  collect(otherFolderTree.value, false)
  return map
})

// 获取文件夹全路径，包含所属人前缀(如 "luoqi / 一级 / 二级")
function getFolderPath(folderId: string | null | undefined): string {
  if (!folderId) return '未归类'
  const map = allPersonalFolderMap.value
  const item = map.get(folderId)
  if (!item) return '未归类'

  const pathParts: string[] = []
  let cur: { folder: PersonalFolder; isMy: boolean } | undefined = item
  let rootOwner = ''
  let guard = 0

  while (cur && guard < 50) {
    pathParts.unshift(cur.folder.name)
    if (cur.folder.owner_name) {
      rootOwner = cur.folder.owner_name
    }
    if (cur.isMy && !rootOwner) {
      rootOwner = userStore.userInfo?.username || '我的文件夹'
    }
    cur = cur.folder.parent_id ? map.get(cur.folder.parent_id) : undefined
    guard++
  }

  if (rootOwner) {
    pathParts.unshift(rootOwner)
  }

  return pathParts.join(' / ')
}

const showDevMetaEdit = ref(false)

function handleCopyResponseBody() {
  const body = displayResponse.value?.body
  if (!body) return message.warning('暂无响应体数据')
  navigator.clipboard.writeText(body)
  message.success('响应体已复制到剪贴板')
}

// ============ 编辑资产 ============
const editDrawerVisible = ref(false)
const editingAsset = ref<any>(null)
const editAssetSnapshot = ref('')

function isEditAssetDirty(): boolean {
  if (editingAsset.value && !canEditRow(editingAsset.value)) return false
  if (JSON.stringify(assetForm.value) !== editAssetSnapshot.value) return true
  if (editViewMode.value === 'json') {
    const currentJsonFromForm = JSON.stringify(buildExportObject(assetForm.value), null, 2)
    if (jsonText.value !== currentJsonFromForm) return true
  }
  return false
}

function handleCloseEditDrawer() {
  if (!isEditAssetDirty()) {
    editDrawerVisible.value = false
    return
  }
  Modal.confirm({
    title: '当前接口有未保存的修改',
    content: '关闭将丢失尚未保存的接口配置或脚本修改，确定要关闭吗？',
    okText: '放弃修改并关闭',
    okType: 'danger',
    cancelText: '继续编辑',
    zIndex: 1300,
    onOk: () => {
      editDrawerVisible.value = false
    },
  })
}
const editingSaving = ref(false)
const devMetaPopoverOpen = ref(false)
const getBodyEl = () => document.body as HTMLElement
const assetForm = ref({
  name: '',
  case_name: '',
  case_description: '',
  case_type: '',
  version: '',
  remark: '',
  project_id: null as string | null,
  project_ids: [] as string[],
  module_id: null as string | null,
  service_id: null as string | null,
  folder_id: null as string | null,
  protocol_type: 'http',
  // HTTP fields
  method: 'GET',
  url: '',
  headers: [] as { key: string; value: string }[],
  params: [] as { key: string; value: string }[],
  body: '',
  body_type: 'none',
  body_form: [] as { key: string; value: string }[],
  body_files: [{ key: 'file' }] as { key: string; fileId?: string; filename?: string; uploading?: boolean }[],
  verify_ssl: true,
  // MQTT fields
  mqtt_broker: '',
  mqtt_client_id: '',
  mqtt_username: '',
  mqtt_password: '',
  mqtt_tls_insecure: false,
  mqtt_ca_cert_id: undefined as string | undefined,
  mqtt_client_cert_id: undefined as string | undefined,
  mqtt_client_key_id: undefined as string | undefined,
  mqtt_pub_topic: '',
  mqtt_pub_payload: '',
  mqtt_pub_qos: 1,
  mqtt_pub_retain: false,
  mqtt_sub_topic: '',
  mqtt_sub_qos: 1,
  // shared
  pre_script: '',
  post_script: '',
  assertions: [] as any[],
  extractors: [] as any[],
  tags: [] as string[],
  requirement_titles: [] as string[],
})
const editViewMode = ref<'form' | 'json'>('form')
const jsonText = ref('')
const jsonError = ref('')

function buildConfigFromForm(f: any): any {
  if (f.protocol_type === 'mqtt') {
    return {
      broker: f.mqtt_broker,
      client_id: f.mqtt_client_id,
      username: f.mqtt_username || undefined,
      password: f.mqtt_password || undefined,
      tls_insecure: f.mqtt_tls_insecure || undefined,
      ca_cert_id: f.mqtt_ca_cert_id || undefined,
      client_cert_id: f.mqtt_client_cert_id || undefined,
      client_key_id: f.mqtt_client_key_id || undefined,
      pub_topic: f.mqtt_pub_topic,
      pub_payload: f.mqtt_pub_payload,
      pub_qos: f.mqtt_pub_qos,
      pub_retain: f.mqtt_pub_retain,
      sub_topic: f.mqtt_sub_topic,
      sub_qos: f.mqtt_sub_qos,
      pre_script: f.pre_script || undefined,
      post_script: f.post_script || undefined,
      assertions: f.assertions.filter((a: any) => a.enabled !== false).map((a: any) => normalizeAssertionToPayload(a)),
      extractors: f.extractors.filter((e: any) => e.enabled !== false).map(({ enabled, ...rest }: any) => rest),
    }
  }
  const h: Record<string, string> = {}
  f.headers.forEach((v: any) => { if (v.key) h[v.key] = v.value })
  const p: Record<string, string> = {}
  f.params.forEach((v: any) => { if (v.key) p[v.key] = v.value })
  return {
    method: f.method, url: f.url, headers: h, params: p,
    ...buildBodyPayload(f.body_type, f.body, f.body_form, f.body_files),
    body_type: f.body_type, verify_ssl: f.verify_ssl,
    pre_script: f.pre_script, post_script: f.post_script,
    assertions: f.assertions.filter((a: any) => a.enabled !== false).map((a: any) => normalizeAssertionToPayload(a)),
    extractors: f.extractors.filter((e: any) => e.enabled !== false).map(({ enabled, ...rest }: any) => rest),
  }
}

function applyConfigToForm(cfg: any, f: any): void {
  const isMqtt = f.protocol_type === 'mqtt'
  f.method = cfg.method || 'GET'
  f.url = cfg.url || ''
  f.headers = Object.entries(cfg.headers || {}).map(([k, v]) => ({ key: k, value: v as string }))
  f.params = Object.entries(cfg.params || {}).map(([k, v]) => ({ key: k, value: v as string }))
  f.body = typeof cfg.body === 'object' ? JSON.stringify(cfg.body, null, 2) : (cfg.body || '')
  f.body_type = cfg.body_type || 'none'
  f.body_form = (cfg.body_type === 'form' || cfg.body_type === 'multipart') && typeof cfg.body === 'object'
    ? Object.entries(cfg.body).map(([k, v]) => ({ key: k, value: v as string }))
    : []
  f.body_files = Array.isArray(cfg.body_files) && cfg.body_files.length
    ? cfg.body_files.map((bf: any) => ({ key: bf.field_name, fileId: bf.file_id, filename: '已选择文件' }))
    : [{ key: 'file' }]
  f.verify_ssl = cfg.verify_ssl !== false
  f.mqtt_broker = isMqtt ? (cfg.broker || '') : ''
  f.mqtt_client_id = isMqtt ? (cfg.client_id || '') : ''
  f.mqtt_username = isMqtt ? (cfg.username || '') : ''
  f.mqtt_password = isMqtt ? (cfg.password || '') : ''
  f.mqtt_tls_insecure = isMqtt ? (cfg.tls_insecure || false) : false
  f.mqtt_ca_cert_id = isMqtt ? (cfg.ca_cert_id || undefined) : undefined
  f.mqtt_client_cert_id = isMqtt ? (cfg.client_cert_id || undefined) : undefined
  f.mqtt_client_key_id = isMqtt ? (cfg.client_key_id || undefined) : undefined
  f.mqtt_pub_topic = isMqtt ? (cfg.pub_topic || '') : ''
  f.mqtt_pub_payload = isMqtt ? (cfg.pub_payload || '') : ''
  f.mqtt_pub_qos = isMqtt ? (cfg.pub_qos ?? 1) : 1
  f.mqtt_pub_retain = isMqtt ? (cfg.pub_retain || false) : false
  f.mqtt_sub_topic = isMqtt ? (cfg.sub_topic || '') : ''
  f.mqtt_sub_qos = isMqtt ? (cfg.sub_qos ?? 1) : 1
  f.pre_script = cfg.pre_script || ''
  f.post_script = cfg.post_script || ''
  f.assertions = Array.isArray(cfg.assertions) ? cfg.assertions.map((a: any) => normalizeAssertionToForm(a)) : []
  f.extractors = Array.isArray(cfg.extractors) ? cfg.extractors.map((e: any) => ({ ...e, enabled: true })) : []
}

// —— JSON 视图:表单 ↔ 导出同构 JSON ——
function buildExportObject(f: any): any {
  return {
    name: f.name,
    case_name: f.case_name || null,
    case_type: f.case_type || null,
    version: f.version || null,
    protocol_type: f.protocol_type,
    config: buildConfigFromForm(f),
    description: f.case_description || null,
    remark: f.remark || null,
    tags: Array.isArray(f.tags) ? f.tags.map((t: any) => String(t)) : [],
  }
}

function formToJson() {
  jsonText.value = JSON.stringify(buildExportObject(assetForm.value), null, 2)
}

function onEditViewModeChange() {
  if (editViewMode.value === 'json') {
    jsonError.value = ''
    formToJson()
  }
}

function resetJsonFromForm() {
  jsonError.value = ''
  formToJson()
}

function applyAssetDefinitionToForm(obj: any) {
  const f = assetForm.value
  f.name = obj.name || ''
  f.case_name = obj.case_name || ''
  f.case_type = obj.case_type || ''
  f.version = obj.version || ''
  f.remark = obj.remark || ''
  f.case_description = obj.description || ''
  f.protocol_type = obj.protocol_type || 'http'
  f.tags = Array.isArray(obj.tags) ? obj.tags.map((t: any) => String(t)) : []
  applyConfigToForm(obj.config || {}, f)
}

function applyJsonToForm() {
  jsonError.value = ''
  let obj: any
  try {
    obj = JSON.parse(jsonText.value)
  } catch (e: any) {
    jsonError.value = 'JSON 解析失败: ' + e.message
    message.error('JSON 解析失败')
    return
  }
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
    jsonError.value = 'JSON 必须是单个接口对象(与导出结构一致)'
    message.error('JSON 必须是单个接口对象')
    return
  }
  if (!obj.name || typeof obj.name !== 'string' || !obj.name.trim()) {
    jsonError.value = '缺少接口名称 name'
    message.error('缺少接口名称 name')
    return
  }
  if (obj.config != null && (typeof obj.config !== 'object' || Array.isArray(obj.config))) {
    jsonError.value = 'config 必须是对象'
    message.error('config 必须是对象')
    return
  }
  applyAssetDefinitionToForm(obj)
  editViewMode.value = 'form'
  message.success('JSON 已应用到表单')
}

async function handleEditAsset(asset: any) {
  let target = asset
  if (!target.config && target.id) {
    try {
      target = await apiAssetApi.getAsset(target.id)
    } catch (e: any) {
      message.error('获取接口详情失败')
      return
    }
  }
  editingAsset.value = target
  showDevMetaEdit.value = false
  loadEditingAssetSyncBinding(target.id)
  const cfg = target.config || {}
  assetForm.value = {
    name: target.name || '',
    case_name: target.case_name || '',
    case_type: target.case_type || '',
    version: target.version || '',
    remark: target.remark || '',
    case_description: target.description || '',
    project_id: target.project_id || null,
    project_ids: Array.from(
      new Set([
        ...(Array.isArray(target.project_ids) ? target.project_ids : []),
        ...(target.project_id ? [target.project_id] : []),
      ].filter(Boolean))
    ),
    module_id: target.module_id || null,
    service_id: target.service_id || null,
    folder_id: target.folder_id || null,
    protocol_type: target.protocol_type || 'http',
    tags: Array.isArray(target.tags) ? [...target.tags] : [],
    requirement_titles: Array.isArray(target.requirement_refs)
      ? target.requirement_refs.map((r: any) => r?.title || r?.id).filter(Boolean)
      : [],
    method: 'GET', url: '', headers: [], params: [], body: '', body_type: 'none',
    body_form: [], body_files: [{ key: 'file' }], verify_ssl: true,
    mqtt_broker: '', mqtt_client_id: '', mqtt_username: '', mqtt_password: '',
    mqtt_tls_insecure: false, mqtt_ca_cert_id: undefined, mqtt_client_cert_id: undefined, mqtt_client_key_id: undefined,
    mqtt_pub_topic: '', mqtt_pub_payload: '', mqtt_pub_qos: 1, mqtt_pub_retain: false,
    mqtt_sub_topic: '', mqtt_sub_qos: 1,
    pre_script: '', post_script: '', assertions: [], extractors: [],
  }
  applyConfigToForm(cfg, assetForm.value)
  editAssetSnapshot.value = JSON.stringify(assetForm.value)
  editViewMode.value = 'form'
  editDrawerVisible.value = true
  // 同步 debugConfig，让编辑抽屉右侧调试面板可直接使用当前配置发送
  handleSyncDebugConfigFromEditForm()
  // 默认进入「本次调试」保持清爽就绪状态，后台预拉取历史记录
  resultViewMode.value = 'current'
  selectedHistoryId.value = null
  activeHistoryResult.value = null
  activeHistoryMeta.value = null
  loadDebugHistory()
}


async function handleSaveAsset() {
  if (!assetForm.value.name.trim()) return message.warning('请输入接口名称')
  editingSaving.value = true

  const f = assetForm.value
  const config = buildConfigFromForm(f)

  const existingRefsByTitle = new Map<string, any>()
  for (const r of (editingAsset.value?.requirement_refs || [])) {
    if (r?.title) existingRefsByTitle.set(r.title, r)
  }
  for (const r of spaceAssetRequirements.value) {
    if (r?.title && !existingRefsByTitle.has(r.title)) {
      existingRefsByTitle.set(r.title, {
        id: r.id,
        title: r.title,
        change_type: 'ref',
        source: r.source || 'manual',
        archived: !!r.archived,
      })
    }
  }
  const builtRequirementRefs = (f.requirement_titles || [])
    .map((t: string) => t.trim())
    .filter(Boolean)
    .map((title: string) => {
      const hit = existingRefsByTitle.get(title)
      return hit ? { ...hit } : { title, change_type: 'ref', source: 'manual', archived: false }
    })

  const cleanProjectIds = Array.from(new Set((f.project_ids || []).filter(Boolean)))
  const payload: any = {
    name: f.name.trim(),
    case_name: f.case_name.trim() || null,
    case_type: f.case_type || null,
    version: f.version.trim() || null,
    remark: f.remark.trim() || null,
    description: f.case_description.trim() || null,
    project_id: cleanProjectIds.length ? cleanProjectIds[0] : null,
    project_ids: cleanProjectIds,
    module_id: f.module_id,
    service_id: f.service_id,
    protocol_type: f.protocol_type,
    config,
    tags: f.tags.map((t: string) => t.trim()).filter(Boolean),
    requirement_refs: builtRequirementRefs,
    folder_id: f.folder_id || null,
  }
  if (!editingAsset.value) {
    // 新建时按当前空间落位(编辑时空间不可变,不传)
    payload.space = space.value
  }
  const targetSpace = editingAsset.value ? editingAsset.value.space : space.value
  if (targetSpace !== 'dev') {
    payload.folder_id = null
  }

  try {
    if (editingAsset.value) {
      const updated: any = await apiAssetApi.updateAsset(editingAsset.value.id, payload)
      if (updated?.revision_count !== undefined) {
        editingAsset.value.revision_count = updated.revision_count
      }
      message.success('保存成功')
    } else {
      // 这里的逻辑可以根据你的后端 API 调整
      await apiAssetApi.createAsset(payload)
      message.success('创建成功')
    }
    editDrawerVisible.value = false
    loadAssets()
    loadPresetTags()
    loadSpaceRequirements()
    if (space.value === 'dev') loadMyFolders()

    // 保存成功后，检查使用情况
    if (editingAsset.value) detectAssetUsage(editingAsset.value.id)
  } catch (e: any) {
    message.error('保存失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    editingSaving.value = false
  }
}

function handleCreateAsset() {
  editingAsset.value = null
  showDevMetaEdit.value = space.value !== 'dev'
  // 在按项目筛选的场景下,新建接口默认归到当前正在看的项目,仍可在表单里改
  const defaultProjectId = (sidebarMode.value === 'project' && !['all', 'none'].includes(selectedProjectId.value))
    ? selectedProjectId.value
    : null
  const defaultFolderId = space.value === 'dev'
    ? ((selectedFolderKey.value && UUID_REGEX.test(selectedFolderKey.value))
        ? selectedFolderKey.value
        : (myFolderTree.value.find(f => f.is_default)?.id || null))
    : null
  assetForm.value = {
    name: '',
    case_name: '',
    case_description: '',
    case_type: '',
    version: '',
    remark: '',
    project_id: defaultProjectId,
    project_ids: defaultProjectId ? [defaultProjectId] : [],
    module_id: null,
    service_id: null,
    folder_id: defaultFolderId,
    protocol_type: 'http',
    method: 'GET',
    url: '',
    headers: [{ key: '', value: '' }],
    params: [{ key: '', value: '' }],
    body: '',
    body_type: 'none',
    body_form: [{ key: '', value: '' }],
    body_files: [{ key: 'file' }],
    verify_ssl: true,
    mqtt_broker: 'mqtt://broker.emqx.io:1883',
    mqtt_client_id: `aitops-asset-${Date.now().toString(36)}`,
    mqtt_username: '',
    mqtt_password: '',
    mqtt_tls_insecure: false,
    mqtt_ca_cert_id: undefined,
    mqtt_client_cert_id: undefined,
    mqtt_client_key_id: undefined,
    mqtt_pub_topic: '',
    mqtt_pub_payload: '{}',
    mqtt_pub_qos: 1,
    mqtt_pub_retain: false,
    mqtt_sub_topic: '',
    mqtt_sub_qos: 1,
    pre_script: '',
    post_script: '',
    assertions: [],
    extractors: [],
    tags: [],
    requirement_titles: [],
  }
  editAssetSnapshot.value = JSON.stringify(assetForm.value)
  editViewMode.value = 'form'
  editDrawerVisible.value = true
  handleSyncDebugConfigFromEditForm()
  resultViewMode.value = 'current'
  selectedHistoryId.value = null
  activeHistoryResult.value = null
  activeHistoryMeta.value = null
  debugHistoryList.value = []
}

// ============ 批量同步 ============
const syncModalVisible = ref(false)
const syncLoading = ref(false)
const assetUsages = ref<any[]>([])
const selectedSyncStepIds = ref<string[]>([])
const syncOptions = reactive({
  sync_method_url: true,
  sync_headers: true,
  sync_params: true,
  sync_body: true,
  sync_scripts: true,
  sync_assertions: true,
  sync_extractors: true,
})

// 真实bug复盘:之前这个 row-selection 是直接内联写在模板里的对象字面量，onChange
// 里嵌套箭头函数做 `selectedSyncStepIds = keys` 赋值——这种深层嵌套在内联对象里的 ref
// 赋值，Vue 编译器的模板 ref 自动解包不保证能正确识别并转换成 .value 赋值，实际表现为
// 勾选/取消勾选步骤后，内部选中状态没有真正更新，最终同步的还是弹窗刚打开时的默认全选，
// 跟用户手动勾选的结果对不上。改成跟上面"批量调试"那个 rowSelection 完全一样的写法：
// 在 script 里显式用 .value 赋值，不放在模板里内联。
const syncRowSelection = {
  selectedRowKeys: selectedSyncStepIds,
  onChange: (keys: string[]) => { selectedSyncStepIds.value = keys },
}

async function handleManualSync(record: any) {
  editingAsset.value = record
  // 重置选项到全选
  Object.keys(syncOptions).forEach(k => (syncOptions as any)[k] = true)
  
  try {
    const usages: any = await apiAssetApi.getAssetUsage(record.id)
    if (usages && usages.length > 0) {
      assetUsages.value = usages
      selectedSyncStepIds.value = usages.map((u: any) => u.step_id)
      syncModalVisible.value = true
    } else {
      message.info('该资产暂未在任何场景中使用')
    }
  } catch (e) {
    message.error('检查资产使用情况失败')
  }
}

async function detectAssetUsage(assetId: string) {
  try {
    const usages: any = await apiAssetApi.getAssetUsage(assetId)
    if (usages && usages.length > 0) {
      // 保存后不弹模态框,改为轻量提示;如需同步由用户点击行内「同步」按钮主动触发
      message.info(`该资产已被 ${usages.length} 个场景步骤引用,如需同步请点击行内「同步」按钮`)
    }
  } catch (e) {
    console.error('Failed to detect asset usage', e)
  }
}

async function handleDoSync() {
  if (selectedSyncStepIds.value.length === 0) {
    return message.warning('请选择至少一个要同步的步骤')
  }
  syncLoading.value = true
  try {
    await apiAssetApi.syncAssetSteps(editingAsset.value.id, selectedSyncStepIds.value, syncOptions)
    message.success('同步已完成')
    syncModalVisible.value = false
  } catch (e: any) {
    message.error('同步失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    syncLoading.value = false
  }
}

// ============ 资产调试 ============
// 从「当前编辑表单」assetForm 同步到 debugConfig（供编辑抽屉右侧内联调试面板使用）。
// 修复:之前读的是已保存的 asset.config,导致表单里改过但未保存的字段不会反映到右侧
// 调试面板,必须「先保存」才能用新数据调试;现在直接读 assetForm,点「发送调试」前先同步
// 一次即可用当前页面数据调试,无需先保存。
function handleSyncDebugConfigFromEditForm() {
  const f = assetForm.value
  if (!f) return
  // debugAsset 供 handleSendDebug 判断 isMqtt / 回写调试结果;新建态无 id,回写自然跳过
  debugAsset.value = { ...(editingAsset.value || {}), protocol_type: f.protocol_type }
  debugStepName.value = ''
  const isMqtt = f.protocol_type === 'mqtt'
  if (isMqtt) {
    debugConfig.mqtt_broker = f.mqtt_broker
    debugConfig.mqtt_client_id = f.mqtt_client_id
    debugConfig.mqtt_username = f.mqtt_username
    debugConfig.mqtt_password = f.mqtt_password
    debugConfig.mqtt_tls_insecure = f.mqtt_tls_insecure
    debugConfig.mqtt_ca_cert_id = f.mqtt_ca_cert_id
    debugConfig.mqtt_client_cert_id = f.mqtt_client_cert_id
    debugConfig.mqtt_client_key_id = f.mqtt_client_key_id
    debugConfig.mqtt_pub_topic = f.mqtt_pub_topic
    debugConfig.mqtt_pub_payload = f.mqtt_pub_payload
    debugConfig.mqtt_pub_qos = f.mqtt_pub_qos
    debugConfig.mqtt_pub_retain = f.mqtt_pub_retain
    debugConfig.mqtt_sub_topic = f.mqtt_sub_topic
    debugConfig.mqtt_sub_qos = f.mqtt_sub_qos
    debugConfig.mqtt_timeout_seconds = 10
    debugConfig.mqtt_step_type = (f.mqtt_pub_topic && f.mqtt_sub_topic) ? 'mqtt_pub_sub' : (f.mqtt_sub_topic ? 'mqtt_subscribe' : 'mqtt_publish')
  } else {
    debugConfig.method = f.method
    debugConfig.url = f.url
    debugConfig.params = f.params.map(p => ({ key: p.key, value: p.value, enabled: true }))
    if (debugConfig.params.length === 0) debugConfig.params.push({ key: '', value: '', enabled: true })
    debugConfig.headers = f.headers.map(h => ({ key: h.key, value: h.value, enabled: true }))
    if (debugConfig.headers.length === 0) debugConfig.headers.push({ key: '', value: '', enabled: true })
    debugConfig.body = f.body
    debugConfig.body_type = f.body_type
    debugConfig.body_form = f.body_form.map(v => ({ key: v.key, value: v.value }))
    debugConfig.body_files = Array.isArray(f.body_files) && f.body_files.length
      ? f.body_files.map((file: any) => ({ key: file.key, fileId: file.fileId, filename: file.filename }))
      : [{ key: 'file' }]
    debugConfig.verify_ssl = f.verify_ssl
  }
  debugConfig.pre_script = f.pre_script || ''
  debugConfig.post_script = f.post_script || ''
  debugConfig.assertions = (f.assertions || []).map((a: any) => ({ ...a }))
  debugConfig.extractors = (f.extractors || []).map((e: any) => ({ ...e, enabled: true }))
  // Reset response
  debugResponse.status = 0
  debugResponse.statusText = ''
  debugResponse.time = 0
  debugResponse.headers = []
  debugResponse.body = ''
  debugResponse.assertionResults = []
  debugResponse.extractedVariables = {}
  debugResponse.resolvedVariables = {}
  debugResponse.scriptVariables = {}
  debugResponse.scriptLogs = []
  // 结果视图重置:回到「本次调试」,清空历史视图状态(历史需用户主动点「历史结果」再加载)
  resultViewMode.value = 'current'
  debugHistoryList.value = []
  selectedHistoryId.value = null
  activeHistoryResult.value = null
  activeHistoryMeta.value = null
}

// 调试面板响应数据展示框（支持动态右下角拖动大小与重置）
const inlineResponseBoxRef = ref<HTMLElement | null>(null)
function handleResetInlineResponseSize() {
  if (inlineResponseBoxRef.value) {
    inlineResponseBoxRef.value.style.width = ''
    inlineResponseBoxRef.value.style.height = '420px'
  }
}

const debugDrawerVisible = ref(false)
const debugAsset = ref<any>(null)
// 调试抽屉标题的"用例名称"——真实bug复盘：之前优先取 debugStepName(TestStep.name)，
// 但场景编辑器从资产库导入步骤时(ScenarioEditor.vue::handleConfirmAssetImport)直接把
// asset.name(接口名称)拿来当步骤名，没手动改过名字的步骤 debugStepName 跟接口名称是
// 同一个字符串——优先用它会拼出"接口名称（接口名称）"这种重复，就是这次要修的问题。
// 改成优先取 debugAsset.case_name(ApiAsset 自己的字段，真正区分同一接口下不同用例，
// 见 api_asset.py 的字段说明，不管从资产表格行直接点"调试"还是从执行记录跳转过来都有
// 值，不依赖执行记录跳转)；debugStepName 只在 case_name 为空、且步骤名确实跟接口名称
//不一样时才用(说明用户手动改过步骤名，是有信息量的)，避免重复
const debugStepName = ref('')
const debugDrawerCaseLabel = computed(() => {
  if (debugAsset.value?.case_name) return debugAsset.value.case_name
  if (debugStepName.value && debugStepName.value !== debugAsset.value?.name) return debugStepName.value
  return ''
})
const debugSending = ref(false)
const debugConfig = reactive({
  // HTTP
  method: 'GET',
  url: '',
  params: [] as { key: string; value: string; enabled: boolean }[],
  headers: [] as { key: string; value: string; enabled: boolean }[],
  body: '',
  body_type: 'json',
  body_form: [] as { key: string; value: string }[],
  body_files: [{ key: 'file' }] as { key: string; fileId?: string; filename?: string; uploading?: boolean }[],
  verify_ssl: true,
  // MQTT
  mqtt_broker: '',
  mqtt_client_id: '',
  mqtt_username: '',
  mqtt_password: '',
  mqtt_tls_insecure: false,
  mqtt_ca_cert_id: undefined as string | undefined,
  mqtt_client_cert_id: undefined as string | undefined,
  mqtt_client_key_id: undefined as string | undefined,
  mqtt_pub_topic: '',
  mqtt_pub_payload: '',
  mqtt_pub_qos: 1,
  mqtt_pub_retain: false,
  mqtt_sub_topic: '',
  mqtt_sub_qos: 1,
  mqtt_timeout_seconds: 10,
  mqtt_step_type: 'mqtt_publish' as string,
  // shared
  pre_script: '',
  post_script: '',
  assertions: [] as any[],
  extractors: [] as any[],
})
const debugResponse = reactive({
  status: 0,
  statusText: '',
  time: 0,
  source: '' as string,
  headers: [] as { key: string; value: string }[],
  body: '',
  assertionResults: [] as any[],
  extractedVariables: {} as Record<string, any>,
  resolvedVariables: {} as Record<string, any>,
  scriptVariables: {} as Record<string, any>,
  scriptLogs: [] as string[],
})

// 调试结果历史(编辑抽屉结果区「历史结果」视图)
const resultViewMode = ref<'current' | 'history'>('current')
const debugHistoryList = ref<any[]>([])
const debugHistoryLoading = ref(false)
const selectedHistoryId = ref<string | null>(null)
const activeHistoryResult = ref<any | null>(null)
const activeHistoryMeta = ref<{ status: string; created_at: string } | null>(null)

// 结果展示数据源:历史视图用选中历史结果,否则用本次 debugResponse
const displayResponse = computed(() =>
  resultViewMode.value === 'history' && activeHistoryResult.value ? activeHistoryResult.value : debugResponse
)

// 调试结果「变量」页:三组分区
// 环境变量 = resolved 里剔除已提取(extracted)的 key,避免与提取/脚本列表重复
const debugEnvVars = computed(() => {
  const resp: any = displayResponse.value
  const resolved = resp?.resolvedVariables || {}
  const extracted = resp?.extractedVariables || {}
  const extractedKeys = new Set(Object.keys(extracted))
  return Object.fromEntries(Object.entries(resolved).filter(([k]) => !extractedKeys.has(k)))
})
// 变量提取(仅提取器) = extracted 里剔除脚本输出的 key
const debugExtractorVars = computed(() => {
  const resp: any = displayResponse.value
  const extracted = resp?.extractedVariables || {}
  const script = resp?.scriptVariables || {}
  const scriptKeys = new Set(Object.keys(script))
  return Object.fromEntries(Object.entries(extracted).filter(([k]) => !scriptKeys.has(k)))
})

function formatHistoryTime(iso: string): string {
  if (!iso) return ''
  const d = new Date(iso)
  return isNaN(d.getTime()) ? iso : d.toLocaleString('zh-CN', { hour12: false })
}

async function loadDebugHistory() {
  const assetId = debugAsset.value?.id
  if (!assetId) { debugHistoryList.value = []; return }
  debugHistoryLoading.value = true
  try {
    const res: any = await apiAssetApi.getDebugResults(assetId)
    debugHistoryList.value = res?.data ?? res ?? []
  } catch {
    debugHistoryList.value = []
  } finally {
    debugHistoryLoading.value = false
  }
}

async function selectHistoryResult(resultId: string) {
  const assetId = debugAsset.value?.id
  if (!assetId) return
  selectedHistoryId.value = resultId
  try {
    const res: any = await apiAssetApi.getDebugResult(assetId, resultId)
    const detail = res?.data ?? res
    activeHistoryResult.value = detail?.result ?? null
    activeHistoryMeta.value = detail ? { status: detail.status, created_at: detail.created_at } : null
  } catch {
    activeHistoryResult.value = null
    activeHistoryMeta.value = null
  }
}

async function onResultViewChange() {
  if (resultViewMode.value === 'history') {
    selectedHistoryId.value = null
    activeHistoryResult.value = null
    activeHistoryMeta.value = null
    await loadDebugHistory()
    if (debugHistoryList.value.length) {
      await selectHistoryResult(debugHistoryList.value[0].id)
    }
  } else {
    selectedHistoryId.value = null
    activeHistoryResult.value = null
    activeHistoryMeta.value = null
  }
}

async function handleDebugAsset(record: any) {
  let target = record
  if (!target.config && target.id) {
    try {
      target = await apiAssetApi.getAsset(target.id)
    } catch (e: any) {
      message.error('获取接口详情失败')
      return
    }
  }
  debugAsset.value = target
  debugStepName.value = target.__debugStepName || ''
  const cfg = target.config || {}
  const isMqtt = target.protocol_type === 'mqtt'

  if (isMqtt) {
    debugConfig.mqtt_broker = cfg.broker || ''
    debugConfig.mqtt_client_id = cfg.client_id || ''
    debugConfig.mqtt_username = cfg.username || ''
    debugConfig.mqtt_password = cfg.password || ''
    debugConfig.mqtt_tls_insecure = cfg.tls_insecure || false
    debugConfig.mqtt_ca_cert_id = cfg.ca_cert_id || undefined
    debugConfig.mqtt_client_cert_id = cfg.client_cert_id || undefined
    debugConfig.mqtt_client_key_id = cfg.client_key_id || undefined
    debugConfig.mqtt_pub_topic = cfg.pub_topic || ''
    debugConfig.mqtt_pub_payload = cfg.pub_payload || ''
    debugConfig.mqtt_pub_qos = cfg.pub_qos ?? 1
    debugConfig.mqtt_pub_retain = cfg.pub_retain || false
    debugConfig.mqtt_sub_topic = cfg.sub_topic || ''
    debugConfig.mqtt_sub_qos = cfg.sub_qos ?? 1
    debugConfig.mqtt_timeout_seconds = cfg.timeout_seconds ?? 10
    debugConfig.mqtt_step_type = cfg.step_type || (cfg.pub_topic && cfg.sub_topic ? 'mqtt_pub_sub' : (cfg.sub_topic ? 'mqtt_subscribe' : 'mqtt_publish'))
  } else {
    debugConfig.method = cfg.method || 'GET'
    debugConfig.url = cfg.url || ''
    const p = cfg.params || {}
    debugConfig.params = Object.entries(p).map(([k, v]) => ({ key: k, value: String(v), enabled: true }))
    if (debugConfig.params.length === 0) debugConfig.params.push({ key: '', value: '', enabled: true })
    const h = cfg.headers || {}
    debugConfig.headers = Object.entries(h).map(([k, v]) => ({ key: k, value: String(v), enabled: true }))
    if (debugConfig.headers.length === 0) debugConfig.headers.push({ key: '', value: '', enabled: true })
    debugConfig.body = typeof cfg.body === 'string' ? cfg.body : JSON.stringify(cfg.body || {}, null, 2)
    debugConfig.body_type = cfg.body_type || 'json'
    debugConfig.body_form = (cfg.body_type === 'form' || cfg.body_type === 'multipart') && typeof cfg.body === 'object'
      ? Object.entries(cfg.body).map(([k, v]) => ({ key: k, value: v as string }))
      : []
    debugConfig.body_files = Array.isArray(cfg.body_files) && cfg.body_files.length
      ? cfg.body_files.map((f: any) => ({ key: f.field_name, fileId: f.file_id, filename: '已选择文件' }))
      : [{ key: 'file' }]
    debugConfig.verify_ssl = cfg.verify_ssl !== false
  }
  debugConfig.pre_script = cfg.pre_script || ''
  debugConfig.post_script = cfg.post_script || ''
  // 同样要 normalize,不然 path/assertion_type 类型的断言会被下面 .filter(a => a.field) 整体
  // 过滤掉——不止是显示成空的问题,是调试执行时这些断言会被完全跳过、断言形同虚设的真实bug
  debugConfig.assertions = Array.isArray(cfg.assertions) ? cfg.assertions.map((a: any) => normalizeAssertionToForm(a)) : []
  debugConfig.extractors = Array.isArray(cfg.extractors) ? cfg.extractors.map((e: any) => ({ ...e, enabled: true })) : []
  // Reset response
  debugResponse.status = 0
  debugResponse.statusText = ''
  debugResponse.time = 0
  debugResponse.headers = []
  debugResponse.body = ''
  debugResponse.assertionResults = []
  debugResponse.extractedVariables = {}
  debugResponse.resolvedVariables = {}
  debugResponse.scriptVariables = {}
  debugResponse.scriptLogs = []
  debugDrawerVisible.value = true
}

async function handleSendDebug() {
  const isMqtt = debugAsset.value?.protocol_type === 'mqtt'
  const isMockRun = !isMqtt && debugTargetMode.value === 'mock'
  if (isMockRun && !mockDebugUrl.value.trim()) {
    message.warning('请填写 Mock 服务地址')
    return
  }
  if (!isMockRun && !(await ensureFreshToken())) return
  if (isAssetDeprecated(debugAsset.value || editingAsset.value)) {
    message.warning('当前接口已标记「已废弃 / 下线」，请注意核对接口状态')
  }
  // 点「发送」自动切回「本次调试」视图(历史结果非本次,避免误读)
  resultViewMode.value = 'current'
  selectedHistoryId.value = null
  activeHistoryResult.value = null
  activeHistoryMeta.value = null
  debugSending.value = true
  try {
    let execPayload: any

    if (isMqtt) {
      const config: any = {
        type: debugConfig.mqtt_step_type,
        broker: debugConfig.mqtt_broker,
        client_id: debugConfig.mqtt_client_id,
        username: debugConfig.mqtt_username || undefined,
        password: debugConfig.mqtt_password || undefined,
        tls_insecure: debugConfig.mqtt_tls_insecure || undefined,
        ca_cert_id: debugConfig.mqtt_ca_cert_id || undefined,
        client_cert_id: debugConfig.mqtt_client_cert_id || undefined,
        client_key_id: debugConfig.mqtt_client_key_id || undefined,
      }
      if (debugConfig.mqtt_step_type === 'mqtt_publish') {
        config.topic = debugConfig.mqtt_pub_topic
        config.payload = debugConfig.mqtt_pub_payload
        config.qos = debugConfig.mqtt_pub_qos
        config.retain = debugConfig.mqtt_pub_retain
      } else if (debugConfig.mqtt_step_type === 'mqtt_pub_sub') {
        config.pub_topic = debugConfig.mqtt_pub_topic
        config.pub_payload = debugConfig.mqtt_pub_payload
        config.pub_qos = debugConfig.mqtt_pub_qos
        config.pub_retain = debugConfig.mqtt_pub_retain
        config.sub_topic = debugConfig.mqtt_sub_topic
        config.sub_qos = debugConfig.mqtt_sub_qos
        config.timeout_seconds = debugConfig.mqtt_timeout_seconds || 10
      } else {
        config.topic = debugConfig.mqtt_sub_topic
        config.qos = debugConfig.mqtt_sub_qos
      }
      execPayload = {
        protocol_type: 'mqtt',
        config,
        env_id: selectedEnvId.value,
        asset_id: debugAsset.value?.id,
        space: space.value,
        variables: { ...envVariables.value },
        pre_script: debugConfig.pre_script || undefined,
        post_script: debugConfig.post_script || undefined,
        assertions: debugConfig.assertions.filter((a: any) => a.enabled && a.field).map((a: any) => ({
          field: a.field, operator: a.operator, expected: a.expected,
        })),
        extractors: debugConfig.extractors.filter((e: any) => e.enabled && e.name).map((e: any) => ({
          name: e.name, source: e.source, expression: e.expression, type: e.type,
        })),
      }
    } else {
      const params: Record<string, any> = {}
      debugConfig.params.forEach(p => { if (p.enabled && p.key) params[p.key] = p.value })
      const headers: Record<string, any> = {}
      debugConfig.headers.forEach(h => { if (h.enabled && h.key) headers[h.key] = h.value })
      let bodyPayload: any = undefined
      let bodyFilesPayload: { field_name: string; file_id: string }[] | undefined
      if (debugConfig.body_type === 'json' || debugConfig.body_type === 'raw') {
        bodyPayload = debugConfig.body
      } else if (debugConfig.body_type === 'form') {
        const b: Record<string, any> = {}
        debugConfig.body_form.forEach(v => { if (v.key) b[v.key] = v.value })
        bodyPayload = b
      } else if (debugConfig.body_type === 'multipart') {
        const b: Record<string, any> = {}
        debugConfig.body_form.forEach(v => { if (v.key) b[v.key] = v.value })
        bodyPayload = b
        bodyFilesPayload = debugConfig.body_files
          .filter(f => f.fileId && f.key)
          .map(f => ({ field_name: f.key, file_id: f.fileId! }))
      }
      execPayload = {
        protocol_type: 'http',
        config: {
          method: debugConfig.method, url: debugConfig.url,
          params, headers, body: bodyPayload, body_type: debugConfig.body_type,
          body_files: bodyFilesPayload,
          verify_ssl: debugConfig.verify_ssl,
        },
        env_id: selectedEnvId.value,
        asset_id: debugAsset.value?.id,
        space: space.value,
        variables: { ...envVariables.value },
        pre_script: debugConfig.pre_script || undefined,
        post_script: debugConfig.post_script || undefined,
        assertions: debugConfig.assertions.filter((a: any) => a.enabled && a.field).map((a: any) => ({
          field: a.field, operator: a.operator, expected: a.expected,
        })),
        extractors: debugConfig.extractors.filter((e: any) => e.enabled && e.name).map((e: any) => ({
          name: e.name, source: e.source, expression: e.expression, type: e.type,
        })),
      }
      // Mock 模式仅在本次发送快照中切换目标域名与 X-Mock-Case，不改动已保存资产配置
      if (isMockRun) {
        const mockBase = mockDebugUrl.value.trim().replace(/\/+$/, '')
        execPayload.variables.base_url = mockBase
        execPayload.variables.BASE_URL = mockBase
        if (/^https?:\/\//i.test(execPayload.config.url || '')) {
          execPayload.config.url = execPayload.config.url.replace(/^https?:\/\/[^/]+/i, mockBase)
        }
        const cleanedHeaders: Record<string, any> = {}
        Object.entries(execPayload.config.headers || {}).forEach(([k, v]) => {
          if (k.toLowerCase() !== 'x-mock-case') cleanedHeaders[k] = v
        })
        if (selectedMockScene.value) {
          cleanedHeaders['X-Mock-Case'] = selectedMockScene.value
        }
        execPayload.config.headers = cleanedHeaders
      }
    }

function buildDetailedConsoleLogs(config: any, _payload: any, data: any, errMessage?: string): string[] {
  const logs: string[] = []
  const timestamp = new Date().toISOString().replace('T', ' ').substring(0, 19)
  const isMqtt = debugAsset.value?.protocol_type === 'mqtt'

  const reqObj = data?.request || {}
  const sentMethod = reqObj.method || config?.method || 'GET'
  const sentUrl = reqObj.url || config?.url || config?.broker || ''
  const sentHeaders = reqObj.headers || config?.headers || {}
  const sentParams = reqObj.params || config?.params || {}
  const sentBody = reqObj.body ?? config?.body ?? config?.payload

  logs.push(`================ [ ${isMqtt ? 'MQTT' : 'HTTP Request'} ] ${sentMethod} ${sentUrl} ================`)
  logs.push(`[Time]: ${timestamp}`)
  if (selectedEnvId.value) {
    const envDisp = selectedEnvName.value ? `${selectedEnvName.value} (${selectedEnvId.value})` : selectedEnvId.value
    logs.push(`[Environment]: ${envDisp}`)
  }

  // 0. 本次请求引用的 {{变量}} 实际解析值（方便报错/500时定位哪个变量未定义或替换异常）
  const resolvedVars = data?.resolved_variables || envVariables.value || {}
  const rawBlob = JSON.stringify({
    url: config?.url || config?.broker || '',
    headers: config?.headers || {},
    params: config?.params || {},
    body: config?.body ?? config?.payload ?? '',
  })
  const usedVarNames = Array.from(new Set(Array.from(rawBlob.matchAll(/\{\{\s*([^}\s]+)\s*\}\}/g)).map(m => m[1])))
  if (usedVarNames.length > 0) {
    logs.push(`▶ 0. Variable Resolution (引用变量解析明细: ${usedVarNames.length})`)
    usedVarNames.forEach((name) => {
      if (Object.prototype.hasOwnProperty.call(resolvedVars, name)) {
        logs.push(`   {{${name}}} => ${JSON.stringify(resolvedVars[name])}`)
      } else {
        logs.push(`   {{${name}}} => (未定义 / 未替换)`)
      }
    })
  }

  // 1. 前置脚本与日志
  const scriptLogs = data?.logs || []
  logs.push(`▶ 1. Pre-Script Logs (前置处理与脚本日志: ${scriptLogs.length} 条)`)
  if (scriptLogs.length > 0) {
    scriptLogs.forEach((l: string) => logs.push(`   ${l}`))
  } else {
    logs.push(`   (无前置脚本输出)`)
  }

  // 2. 完整请求参数
  logs.push(`▶ 2. Request Details (完整请求参数)`)
  logs.push(`   Method: ${sentMethod}`)
  logs.push(`   URL/Broker: ${sentUrl}`)

  if (Object.keys(sentParams).length > 0) {
    logs.push(`   Query Params: ${JSON.stringify(sentParams)}`)
  }
  if (Object.keys(sentHeaders).length > 0) {
    logs.push(`   Headers:`)
    Object.entries(sentHeaders).forEach(([k, v]) => {
      logs.push(`     ${k}: ${v}`)
    })
  }

  if (sentBody !== undefined && sentBody !== null && sentBody !== '') {
    const bodyStr = typeof sentBody === 'object' ? JSON.stringify(sentBody, null, 2) : String(sentBody)
    logs.push(`   Body / Payload:`)
    bodyStr.split('\n').forEach(line => logs.push(`     ${line}`))
  } else if (!(reqObj.body_files && reqObj.body_files.length)) {
    logs.push(`   Body: (Empty / 无请求体)`)
  }
  const sentFiles = reqObj.body_files || []
  if (Array.isArray(sentFiles) && sentFiles.length > 0) {
    logs.push(`   Multipart Files (${sentFiles.length}):`)
    sentFiles.forEach((f: any) => {
      logs.push(`     ${f.field_name}: ${f.filename}`)
    })
  } else if ((reqObj.body_type || config?.body_type) === 'multipart') {
    logs.push(`   Multipart Files: (未解析到有效文件，请确认文件已重新选择并保存)`)
  }

  // 3. 完整响应详情
  const respObj = data?.response || {}
  const statusCode = respObj.status_code || data?.status_code || 0
  const statusText = statusCode === 200 ? 'OK' : statusCode ? `HTTP ${statusCode}` : (data?.status === 'success' ? 'SUCCESS' : 'Error')
  const durationMs = data?.duration_ms || 0
  const sizeBytes = respObj.text ? respObj.text.length : 0

  logs.push(`▶ 3. Response Details (完整响应详情)`)
  if (errMessage && !statusCode && data?.status !== 'success') {
    logs.push(`   Status: ❌ 系统/网络故障`)
    logs.push(`   Error Detail: ${errMessage}`)
  } else {
    const statusIcon = (data?.status === 'success' || (statusCode >= 200 && statusCode < 300)) ? '✅' : '❌'
    logs.push(`   Status: ${statusIcon} ${statusCode || 200} ${statusText}  |  Time: ${durationMs}ms  |  Size: ${sizeBytes} B`)

    const respHeaders = respObj.headers || {}
    if (Object.keys(respHeaders).length > 0) {
      logs.push(`   Response Headers:`)
      Object.entries(respHeaders).forEach(([k, v]) => {
        logs.push(`     ${k}: ${v}`)
      })
    }
  }

  // 4. 断言结果
  const assertions = data?.assertion_results || []
  logs.push(`▶ 4. Assertion Results (断言校验结果: ${assertions.length})`)
  if (assertions.length > 0) {
    assertions.forEach((ar: any) => {
      const icon = ar.passed ? '✅ [PASS]' : '❌ [FAIL]'
      const op = operatorLabel(ar.operator)
      logs.push(`   ${icon} ${ar.field} ${op} "${ar.expected}"${!ar.passed ? ` (实际提取值: "${ar.actual}")` : ''}`)
    })
  } else {
    logs.push(`   (无生效断言)`)
  }

  // 5. 变量提取与后置处理
  const extracted = data?.extracted_variables || {}
  const extractedKeys = Object.keys(extracted)
  logs.push(`▶ 5. Post-Script & Variable Extraction (变量提取与后置处理: ${extractedKeys.length})`)
  if (extractedKeys.length > 0) {
    extractedKeys.forEach(k => {
      logs.push(`   [Extract] ${k} = ${JSON.stringify(extracted[k])}`)
    })
  } else {
    logs.push(`   (无变量被提取)`)
  }

  logs.push(`================================================================================`)
  return logs
}

    const res: any = await debugApi.execute(execPayload)
    const data = res.data ?? res
    const success = data.status === 'success'
    const resp = data.response || {}

    if (success) {
      debugResponse.status = isMqtt ? 200 : (resp.status_code || 200)
      debugResponse.statusText = isMqtt ? 'SUCCESS' : 'OK'
    } else {
      debugResponse.status = isMqtt ? 500 : (resp.status_code || 500)
      debugResponse.statusText = isMqtt ? 'FAILED' : (resp.status_code ? 'Error' : 'Execution Failed')
    }
    debugResponse.time = data.duration_ms
    debugResponse.source = isMockRun ? 'mock' : ''
    const respHeaders = resp.headers || {}
    debugResponse.headers = Object.keys(respHeaders).map(k => ({ key: k, value: respHeaders[k] }))
    let bodyText = resp.text || ''
    if (resp.json !== undefined) {
      bodyText = typeof resp.json === 'object' ? JSON.stringify(resp.json, null, 2) : String(resp.json)
    } else if (resp.body !== undefined) {
      bodyText = typeof resp.body === 'object' ? JSON.stringify(resp.body, null, 2) : String(resp.body)
    } else if (resp.payload !== undefined) {
      bodyText = typeof resp.payload === 'object' ? JSON.stringify(resp.payload, null, 2) : String(resp.payload)
    } else if (data.response_data) {
      bodyText = typeof data.response_data === 'object' ? JSON.stringify(data.response_data, null, 2) : String(data.response_data)
    }
    debugResponse.body = bodyText || data.error || ''
    debugResponse.assertionResults = data.assertion_results || []
    debugResponse.extractedVariables = data.extracted_variables || {}
    debugResponse.resolvedVariables = data.resolved_variables || {}
    debugResponse.scriptVariables = data.script_variables || {}
    
    // 生成全面的结构化控制台日志
    debugResponse.scriptLogs = buildDetailedConsoleLogs(execPayload.config, execPayload, data, data.error)

    try {
      console.groupCollapsed(`[NovaDev API Asset Debug] ${execPayload.config?.method || 'POST'} ${execPayload.config?.url || ''}`)
      console.log('Request Payload:', execPayload)
      console.log('Execution Result Data:', data)
      console.groupEnd()
    } catch {}

    const allAssertionsPassed = debugResponse.assertionResults.every((r: any) => r.passed !== false)
    // Mock 调试结果仅用于实时查看与提取断言，不覆盖真实环境的通过/失败状态与历史快照
    if (debugAsset.value?.id && !isMockRun) {
      const debugResult: { status: 'success' | 'failed'; error: string | null; result?: Record<string, any> } = {
        status: (success && allAssertionsPassed) ? 'success' : 'failed',
        error: data.error || null,
        result: { ...debugResponse },
      }
      assetDebugStatus.value[debugAsset.value.id] = { status: debugResult.status, error: data.error }
      apiAssetApi.saveDebugResult(debugAsset.value.id, debugResult).catch(() => {})
    }
    if (success) {
      message.success('执行成功')
    } else {
      if (data.error) {
        message.error('执行失败: ' + data.error)
      } else {
        message.warning('执行完成，但有断言未通过')
      }
    }
  } catch (e: any) {
    message.error('执行失败: ' + e.message)
  } finally {
    debugSending.value = false
  }
}

// 编辑抽屉右侧「发送调试」:先同步当前表单到 debugConfig 再发送,这样左侧表单里
// 改过但未保存的字段也能直接参与本次调试,无需先保存。
async function handleEditDrawerSendDebug() {
  handleSyncDebugConfigFromEditForm()
  await handleSendDebug()
}

const debugSaving = ref(false)

async function handleSaveDebugConfig() {
  if (!debugAsset.value) return
  debugSaving.value = true
  const isMqtt = debugAsset.value.protocol_type === 'mqtt'

  let config: any
  if (isMqtt) {
    config = {
      broker: debugConfig.mqtt_broker,
      client_id: debugConfig.mqtt_client_id,
      username: debugConfig.mqtt_username || undefined,
      password: debugConfig.mqtt_password || undefined,
      tls_insecure: debugConfig.mqtt_tls_insecure || undefined,
      ca_cert_id: debugConfig.mqtt_ca_cert_id || undefined,
      client_cert_id: debugConfig.mqtt_client_cert_id || undefined,
      client_key_id: debugConfig.mqtt_client_key_id || undefined,
      pub_topic: debugConfig.mqtt_pub_topic,
      pub_payload: debugConfig.mqtt_pub_payload,
      pub_qos: debugConfig.mqtt_pub_qos,
      pub_retain: debugConfig.mqtt_pub_retain,
      sub_topic: debugConfig.mqtt_sub_topic,
      sub_qos: debugConfig.mqtt_sub_qos,
      timeout_seconds: debugConfig.mqtt_timeout_seconds || 10,
      step_type: debugConfig.mqtt_step_type,
      pre_script: debugConfig.pre_script,
      post_script: debugConfig.post_script,
      assertions: debugConfig.assertions.filter((a: any) => a.enabled !== false).map(a => normalizeAssertionToPayload(a)),
      extractors: debugConfig.extractors.filter((e: any) => e.enabled !== false).map(({ enabled, ...rest }) => rest),
    }
  } else {
    const h: Record<string, string> = {}
    debugConfig.headers.forEach(v => { if (v.key) h[v.key] = v.value })
    const p: Record<string, string> = {}
    debugConfig.params.forEach(v => { if (v.key) p[v.key] = v.value })
    config = {
      method: debugConfig.method, url: debugConfig.url,
      headers: h, params: p,
      ...buildBodyPayload(debugConfig.body_type, debugConfig.body, debugConfig.body_form, debugConfig.body_files),
      body_type: debugConfig.body_type,
      verify_ssl: debugConfig.verify_ssl,
      pre_script: debugConfig.pre_script, post_script: debugConfig.post_script,
      assertions: debugConfig.assertions.filter((a: any) => a.enabled !== false).map(a => normalizeAssertionToPayload(a)),
      extractors: debugConfig.extractors.filter((e: any) => e.enabled !== false).map(({ enabled, ...rest }) => rest),
    }
  }

  try {
    const updated: any = await apiAssetApi.updateAsset(debugAsset.value.id, {
      name: debugAsset.value.name,
      module_id: debugAsset.value.module_id,
      service_id: debugAsset.value.service_id,
      protocol_type: debugAsset.value.protocol_type || 'http',
      config,
    })
    message.success('调试配置已保存')
    loadAssets()
    debugAsset.value.config = config
    if (updated?.revision_count !== undefined) {
      debugAsset.value.revision_count = updated.revision_count
      if (editingAsset.value?.id === debugAsset.value.id) {
        editingAsset.value.revision_count = updated.revision_count
      }
    }
  } catch (e: any) {
    message.error('保存失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    debugSaving.value = false
  }
}

// ============ 批量调试 ============
// 按空间隔离保存已勾选接口 ID：切空间时互不干扰且防误操作，切回原空间保留勾选不丢失
const selectedAssetIdsBySpace = ref<Record<'baseline' | 'dev' | 'test', string[]>>({
  baseline: [],
  dev: [],
  test: [],
})
const selectedAssetIds = computed<string[]>({
  get: () => selectedAssetIdsBySpace.value[space.value] || [],
  set: (val) => {
    selectedAssetIdsBySpace.value[space.value] = val
  },
})
const batchDebugging = ref(false)
const batchResultVisible = ref(false)
const batchResult = ref<{ total: number; passed: number; failed: number; results: any[] }>({ total: 0, passed: 0, failed: 0, results: [] })

// 按 asset_id 记录本次会话里最近一次调试(单个/批量)的结果,展示在资产列表的"调试状态"列,
// 方便批量调试完之后不用翻结果弹窗,直接在列表里定位失败的接口逐个调试。刷新页面会清空(不落库)。
const assetDebugStatus = ref<Record<string, { status: 'success' | 'failed'; error?: string }>>({})

const rowSelection = computed(() => ({
  selectedRowKeys: selectedAssetIds.value,
  onChange: (selectedKeys: (string | number)[]) => {
    selectedAssetIds.value = selectedKeys.map(String)
  },
}))

function clearSpaceSelection() {
  selectedAssetIds.value = []
  message.info('已取消当前空间全部勾选')
}

// 导入接口资产用的隐藏文件选择框
const importFileInput = ref<HTMLInputElement>()

// ============ 导入 Apifox(开发空间我的文件夹) ============
const apifoxImportVisible = ref(false)
const apifoxFolderId = ref<string | undefined>(undefined)
const apifoxBaseUrl = ref('')
const apifoxFileInput = ref<HTMLInputElement>()
const apifoxSaving = ref(false)

// ============ 导出 / 导入接口资产 ============
function computeImportTarget(): { project_id?: string; module_id?: string; service_id?: string; space: string } {
  const target: { project_id?: string; module_id?: string; service_id?: string; space: string } = { space: space.value }
  if (sidebarMode.value === 'project') {
    const pid = selectedProjectId.value
    if (pid && !['all', 'none'].includes(pid)) target.project_id = pid
    return target
  }
  if (sidebarMode.value === 'module') {
    const m = selectedModuleKeys.value[0]
    if (m && !['module-all', 'module-none'].includes(m)) target.module_id = m
    return target
  }
  const s = selectedServiceKeys.value[0]
  if (s && !['service-all', 'service-none'].includes(s)) target.service_id = s
  return target
}

async function handleExportAssets() {
  if (selectedAssetIds.value.length === 0) return
  try {
    const blob: any = await apiAssetApi.exportAssets(selectedAssetIds.value)
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `api_assets_${Date.now()}.json`
    a.click()
    URL.revokeObjectURL(url)
    message.success(`已导出 ${selectedAssetIds.value.length} 个接口（系统标准 JSON 格式）`)
  } catch (e: any) {
    message.error('导出失败: ' + (e.message || '未知错误'))
  }
}

const importStandardVisible = ref(false)

function handleImportAssets() {
  importStandardVisible.value = true
}

function triggerStandardImportFile() {
  importStandardVisible.value = false
  importFileInput.value?.click()
}

async function onImportFileChange(e: any) {
  const file: File | undefined = e.target?.files?.[0]
  if (e.target) e.target.value = ''
  if (!file) return
  try {
    const res: any = await apiAssetApi.importAssets(file, computeImportTarget())
    if (res.skipped > 0) {
      message.warning(`导入完成: 成功 ${res.imported} 个,跳过 ${res.skipped} 个`)
    } else {
      message.success(`导入完成: 成功 ${res.imported} 个`)
    }
    loadAssets()
  } catch (err: any) {
    message.error('导入失败: ' + (err.response?.data?.detail || err.message))
  }
}

// 递归找默认文件夹(后端给「默认文件夹」打的 is_default 标记)
function findDefaultFolderId(nodes: PersonalFolder[]): string | undefined {
  for (const n of nodes) {
    if (n.is_default) return n.id
    if (n.children && n.children.length) {
      const found = findDefaultFolderId(n.children)
      if (found) return found
    }
  }
  return undefined
}

function openApifoxImport() {
  apifoxFolderId.value = findDefaultFolderId(myFolderTree.value)
  apifoxBaseUrl.value = '{{base_url}}'
  apifoxImportVisible.value = true
}

function onApifoxFileChange(e: any) {
  const file: File | undefined = e.target?.files?.[0]
  if (e.target) e.target.value = ''
  if (!file) return
  // 选完即提交
  apifoxSaving.value = true
  apiAssetApi.importApifox(file, apifoxFolderId.value, apifoxBaseUrl.value.trim() || undefined)
    .then((res: any) => {
      message.success(`导入完成: 接口 ${res.imported} 个,文件夹 ${res.folders} 个` + (res.skipped ? `,跳过 ${res.skipped} 个` : ''))
      apifoxImportVisible.value = false
      // 刷新我的文件夹树 + 资产列表,让新导入的文件夹/接口立刻可见
      loadMyFolders()
      loadAssets()
    })
    .catch((err: any) => message.error('导入失败: ' + (err.response?.data?.detail || err.message)))
    .finally(() => { apifoxSaving.value = false })
}

async function handleBatchDebug() {
  if (selectedAssetIds.value.length === 0) {
    message.warning('请先勾选要调试的接口')
    return
  }
  confirmIfContainsDeprecated(selectedAssetIds.value, '批量调试', async () => {
    if (!(await ensureFreshToken())) return
    batchDebugging.value = true
    try {
      const res: any = await debugApi.batchDebug({
        asset_ids: selectedAssetIds.value,
        env_id: selectedEnvId.value,
        space: space.value,
        variables: envVariables.value,
      })
      const data = res.data ?? res
      batchResult.value = data
      batchResultVisible.value = true
      ;(data.results || []).forEach((r: any) => {
        if (r.asset_id) {
          const st = r.status === 'success' ? 'success' : 'failed'
          assetDebugStatus.value[r.asset_id] = { status: st, error: r.error }
          apiAssetApi.saveDebugResult(r.asset_id, { status: st, error: r.error || null }).catch(() => {})
        }
      })
      const passed = data.passed ?? 0
      const failed = data.failed ?? 0
      if (failed === 0) {
        message.success(`批量调试完成: 全部通过 (${passed}/${data.total})`)
      } else {
        message.warning(`批量调试完成: ${passed} 通过, ${failed} 失败`)
      }
    } catch (e: any) {
      message.error('批量调试失败: ' + e.message)
    } finally {
      batchDebugging.value = false
    }
  })
}

// ============ 批量维护标签 ============
// 复用同一份行选择(selectedAssetIds),对勾选的多个接口批量"添加"或"移除"标签,
// 不是系统级的标签改名/合并(那个需要独立标签库,已跟用户确认不做)
const batchTagModalVisible = ref(false)
const batchTagMode = ref<'add' | 'remove'>('add')
const batchTagDraft = ref<string[]>([])
const batchTagSaving = ref(false)

// 移除模式下候选项只给"勾选的这些接口里实际用到的标签"，不然会让人误以为能删全局标签
const selectedAssetsTagOptions = computed(() => {
  const tagSet = new Set<string>()
  assets.value
    .filter(a => selectedAssetIds.value.includes(a.id))
    .forEach(a => (a.tags || []).forEach((t: string) => tagSet.add(t)))
  return Array.from(tagSet).map(t => ({ value: t, label: t }))
})

function handleOpenBatchTag() {
  if (selectedAssetIds.value.length === 0) {
    message.warning('请先勾选要维护标签的接口')
    return
  }
  // 打开批量编辑弹窗前，先关闭行内的单条标签编辑状态
  editingTagsRowId.value = null
  
  batchTagMode.value = 'add'
  batchTagDraft.value = []
  batchTagModalVisible.value = true
}

async function handleConfirmBatchTag() {
  const draft = batchTagDraft.value.map(t => t.trim()).filter(Boolean)
  if (draft.length === 0) {
    message.warning('请先选择或输入标签')
    return
  }
  batchTagSaving.value = true
  const targets = assets.value.filter(a => selectedAssetIds.value.includes(a.id))
  try {
    const results = await Promise.allSettled(targets.map(a => {
      const current: string[] = a.tags || []
      const newTags = batchTagMode.value === 'add'
        ? Array.from(new Set([...current, ...draft]))
        : current.filter(t => !draft.includes(t))
      return apiAssetApi.updateAsset(a.id, { tags: newTags }).then(() => { a.tags = newTags })
    }))
    const failed = results.filter(r => r.status === 'rejected').length
    if (failed === 0) {
      message.success(`批量${batchTagMode.value === 'add' ? '添加' : '移除'}标签成功 (${targets.length} 个接口)`)
    } else {
      message.warning(`批量${batchTagMode.value === 'add' ? '添加' : '移除'}完成,但有 ${failed} 个接口失败`)
    }
    batchTagModalVisible.value = false
    loadPresetTags()
  } finally {
    batchTagSaving.value = false
  }
}

// ============ 批量维护(版本/所属项目/所属服务/所属模块) ============
const batchMaintainVisible = ref(false)
const batchMaintainSaving = ref(false)
const batchInjectScriptVisible = ref(false)
const batchInjectScriptType = ref<'pre' | 'post'>('pre')
const batchInjectScriptMode = ref<'overwrite' | 'append'>('overwrite')
const batchInjectScriptDraft = ref('')
const batchInjectScriptSaving = ref(false)
const batchMaintainDraft = ref<{
  version: string
  project_id: string | undefined
  module_id: string | undefined
  service_id: string | undefined
  clear_project: boolean
  clear_module: boolean
  clear_service: boolean
}>({ version: '', project_id: undefined, module_id: undefined, service_id: undefined, clear_project: false, clear_module: false, clear_service: false })

function handleOpenBatchMaintain() {
  if (selectedAssetIds.value.length === 0) return
  batchMaintainDraft.value = { version: '', project_id: undefined, module_id: undefined, service_id: undefined, clear_project: false, clear_module: false, clear_service: false }
  batchMaintainVisible.value = true
}

async function handleConfirmBatchMaintain() {
  const d = batchMaintainDraft.value
  const payload: any = {}
  if (d.version.trim()) payload.version = d.version.trim()
  if (d.clear_project) payload.project_id = null
  else if (d.project_id) payload.project_id = d.project_id
  if (d.clear_module) payload.module_id = null
  else if (d.module_id) payload.module_id = d.module_id
  if (d.clear_service) payload.service_id = null
  else if (d.service_id) payload.service_id = d.service_id
  if (Object.keys(payload).length === 0) {
    message.warning('请至少填写一项要维护的字段')
    return
  }
  batchMaintainSaving.value = true
  const targets = [...selectedAssetIds.value]
  let failed = 0
  for (const id of targets) {
    try { await apiAssetApi.updateAsset(id, payload) }
    catch (e: any) { failed++ }
  }
  batchMaintainSaving.value = false
  batchMaintainVisible.value = false
  if (failed === 0) message.success(`批量维护成功 (${targets.length} 个接口)`)
  else message.warning(`批量维护完成,但有 ${failed} 个接口失败`)
  loadAssets()
}

// ============ 预设脚本管理与多选注入 ============
const presetScriptsDrawerVisible = ref(false)
const injectPresetScripts = ref<ApiPresetScript[]>([])
const loadingInjectPresetScripts = ref(false)
const batchInjectSelectedPresetIds = ref<string[]>([])
const batchInjectDraftDirty = ref(false)
const singlePrePresetIds = ref<string[]>([])
const singlePostPresetIds = ref<string[]>([])

async function loadInjectPresetScripts() {
  if (space.value === 'baseline') {
    injectPresetScripts.value = []
    return
  }
  loadingInjectPresetScripts.value = true
  try {
    const res = await presetScriptApi.list({ space: space.value, for_inject: true })
    injectPresetScripts.value = Array.isArray(res) ? res : []
  } catch {
    injectPresetScripts.value = []
  } finally {
    loadingInjectPresetScripts.value = false
  }
}

function getInjectPresetsByType(scriptType: 'pre' | 'post') {
  const list = injectPresetScripts.value.filter(s => s.script_type === scriptType)
  return {
    myDev: list.filter(s => s.space === 'dev'),
    testPublic: list.filter(s => s.space === 'test'),
  }
}

const batchInjectPresetGroups = computed(() => getInjectPresetsByType(batchInjectScriptType.value))
const singlePrePresetGroups = computed(() => getInjectPresetsByType('pre'))
const singlePostPresetGroups = computed(() => getInjectPresetsByType('post'))

function onBatchPresetSelectionChange(ids: string[]) {
  const selected = ids
    .map(id => injectPresetScripts.value.find(s => s.id === id))
    .filter((s): s is ApiPresetScript => !!s)

  if (selected.length === 0) {
    batchInjectSelectedPresetIds.value = []
    if (!batchInjectDraftDirty.value) {
      batchInjectScriptDraft.value = ''
    }
    return
  }

  const applySelection = () => {
    batchInjectSelectedPresetIds.value = ids
    batchInjectScriptDraft.value = mergePresetScripts(selected)
    batchInjectDraftDirty.value = false
  }

  if (batchInjectDraftDirty.value && batchInjectScriptDraft.value.trim()) {
    Modal.confirm({
      title: '脚本内容已手动修改',
      content: '更换预设脚本将覆盖下方已手动编辑的脚本内容，确定覆盖吗？',
      okText: '覆盖生成',
      cancelText: '保留当前编辑',
      zIndex: 1300,
      onOk: applySelection,
    })
    return
  }

  applySelection()
}

function applyPresetToSingleAsset(scriptType: 'pre' | 'post', mode: 'overwrite' | 'append') {
  const ids = scriptType === 'pre' ? singlePrePresetIds.value : singlePostPresetIds.value
  if (ids.length === 0) {
    message.warning('请先选择至少一个预设脚本')
    return
  }
  const selected = ids
    .map(id => injectPresetScripts.value.find(s => s.id === id))
    .filter((s): s is ApiPresetScript => !!s)
  if (selected.length === 0) return

  const field = scriptType === 'pre' ? 'pre_script' : 'post_script'
  const existing = (assetForm.value[field] || '').trim()
  if (mode === 'append' && existing) {
    assetForm.value[field] = mergePresetScripts([
      { name: '原有脚本', content: existing, isExisting: true },
      ...selected.map(s => ({ ...s, isAppended: true })),
    ])
  } else {
    assetForm.value[field] = mergePresetScripts(selected)
  }
  if (scriptType === 'pre') {
    singlePrePresetIds.value = []
  } else {
    singlePostPresetIds.value = []
  }
  message.success(`已${mode === 'append' ? '追加' : '覆盖'}注入 ${selected.length} 个预设脚本`)
}

function openPresetScriptsDrawer() {
  presetScriptsDrawerVisible.value = true
}

// ============ 外部 OpenAPI / Mock 平台接口同步、演进历史与 Mock 矩阵 ============
const syncCenterDrawerVisible = ref(false)
const revisionDrawerVisible = ref(false)
const mockMatrixVisible = ref(false)
const aiAutoTestVisible = ref(false)
const allTestSyncSources = ref<ApiSyncSourceItem[]>([])
const syncProjectIdSet = computed(() => {
  const s = new Set<string>()
  for (const src of allTestSyncSources.value) {
    if (src.target_project_id) s.add(src.target_project_id)
  }
  return s
})
const projectSyncSources = computed(() => {
  if (space.value !== 'test' || !selectedProjectId.value || ['all', 'none'].includes(selectedProjectId.value)) {
    return []
  }
  return allTestSyncSources.value.filter((s) => s.target_project_id === selectedProjectId.value)
})
const isSelectedSyncProject = computed(() => projectSyncSources.value.length > 0)
const editingAssetBinding = ref<AssetSyncBindingInfo | null>(null)
const selectedMockScene = ref<string | undefined>(undefined)
const debugTargetMode = ref<'real' | 'mock'>('real')
const mockDebugUrl = ref('http://172.16.14.201:3000')
const mockMatrixSingleAssetId = ref<string | null>(null)

const DEFAULT_MOCK_GLOBAL_CASES = [
  { key: '401', label: '登录已过期' },
  { key: '403', label: '无访问权限' },
  { key: '601', label: '缺少必填参数' },
  { key: '602', label: '参数格式错误' },
  { key: '500', label: '系统繁忙' },
  { key: 'slow', label: '慢响应 (3s)' },
]
const availableGlobalMockCases = computed(() =>
  editingAssetBinding.value?.global_mock_cases?.length
    ? editingAssetBinding.value.global_mock_cases
    : DEFAULT_MOCK_GLOBAL_CASES
)

const currentSyncProjectName = computed(() => {
  const pid = selectedProjectId.value
  if (!pid || pid === 'all' || pid === 'none') return ''
  return projects.value.find(p => p.id === pid)?.name || ''
})

const syncToolbarBadgeText = computed(() => {
  const primary = projectSyncSources.value[0]
  if (!primary) return '接口同步'
  const v = primary.current_version_seq ? ` v${primary.current_version_seq}` : ''
  const pending = primary.pending_change_count > 0 ? ` · ${primary.pending_change_count}变更` : ''
  return `接口同步${v}${pending}`
})

async function loadProjectSyncSources() {
  if (space.value !== 'test') {
    allTestSyncSources.value = []
    return
  }
  try {
    allTestSyncSources.value = await apiSyncApi.listSources({ space: 'test' })
  } catch {
    allTestSyncSources.value = []
  }
}

watch(space, () => {
  loadProjectSyncSources()
}, { immediate: true })

watch([space, selectedProjectId], () => {
  requirementFilterId.value = undefined
  requirementChangeScope.value = 'all'
  loadSpaceRequirements()
})

async function handleRefreshRequirementsFilter() {
  const targets = projectSyncSources.value.length ? [projectSyncSources.value[0]] : allTestSyncSources.value
  if (!targets.length) {
    await loadSpaceRequirements()
    return
  }
  refreshingRequirements.value = true
  try {
    let totalActive = 0
    for (const src of targets) {
      const updated = await apiSyncApi.refreshRequirements(src.id)
      allTestSyncSources.value = allTestSyncSources.value.map((s) => (s.id === updated.id ? updated : s))
      totalActive += (updated.requirements || []).filter((r) => !r.archived_on).length
    }
    await Promise.all([loadSpaceRequirements(), loadAssets()])
    message.success(`已刷新需求清单并同步关联关系（${totalActive} 个进行中）`)
    applyClientFilters()
  } catch (e: any) {
    message.error('刷新需求清单失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    refreshingRequirements.value = false
  }
}

async function loadEditingAssetSyncBinding(assetId: string) {
  selectedMockScene.value = undefined
  debugTargetMode.value = 'real'
  editingAssetBinding.value = null
  try {
    editingAssetBinding.value = await apiSyncApi.getAssetBinding(assetId)
    if (editingAssetBinding.value?.mock_base_url) {
      mockDebugUrl.value = editingAssetBinding.value.mock_base_url
    }
  } catch {
    editingAssetBinding.value = null
  }
}

function openSyncCenterDrawer() {
  if (['all', 'none'].includes(selectedProjectId.value)) {
    message.warning('请先在左侧选择一个具体的测试项目作为同步承载项目')
    return
  }
  syncCenterDrawerVisible.value = true
}

function openMockMatrixModal() {
  if (!selectedAssetIds.value.length) {
    message.warning('请先勾选至少一个接口')
    return
  }
  confirmIfContainsDeprecated(selectedAssetIds.value, 'Mock 矩阵验证', () => {
    mockMatrixSingleAssetId.value = null
    mockMatrixVisible.value = true
  })
}

function openSingleEndpointMockMatrix() {
  if (!editingAsset.value?.id) return
  mockMatrixSingleAssetId.value = editingAsset.value.id
  mockMatrixVisible.value = true
}

function applyExtractedAssertions(incoming: DraftAssertionItem[]) {
  const current = (assetForm.value.assertions || []).map((a: any) => ({
    field: String(a.field || ''),
    operator: String(a.operator || 'eq'),
    expected: String(a.expected ?? ''),
    enabled: a.enabled !== false,
  }))
  const { conflicts, toAdd } = diffAssertionsWithExisting(current, incoming)

  const commitMerge = (overwriteConflicts: boolean) => {
    const { merged, added, updated } = applyAssertionsMerge(current, incoming, overwriteConflicts)
    if (!added && !updated) {
      message.info('当前响应中的关键断言均已存在且一致，无需变更')
      return
    }
    assetForm.value.assertions = merged
    debugConfig.assertions = merged.map((a) => ({ ...a }))
    const parts: string[] = []
    if (updated) parts.push(`更新 ${updated} 条`)
    if (added) parts.push(`新增 ${added} 条`)
    message.success(`断言已${parts.join('、')}（记得点击保存生效）`)
  }

  if (!conflicts.length) {
    commitMerge(false)
    return
  }

  const preview = conflicts
    .slice(0, 3)
    .map((c) => `${c.field}（原: ${c.oldExpected || '空'} → 新: ${c.newExpected || '空'}）`)
    .join('；')
  const extraHint = toAdd.length ? `，并将新增 ${toAdd.length} 条新字段断言` : ''
  Modal.confirm({
    title: '已有断言与当前响应存在期望值差异',
    content: `检测到 ${conflicts.length} 条期望值不同：${preview}${conflicts.length > 3 ? ' 等' : ''}${extraHint}。是否用当前响应值覆盖冲突断言？`,
    okText: '覆盖冲突并追加',
    cancelText: '仅保留原断言',
    onOk: () => commitMerge(true),
  })
}

function handleExtractAssertionsFromResponse() {
  const items = extractAssertionsFromResponse(displayResponse.value?.status, displayResponse.value?.body)
  if (!items.length) {
    message.warning('当前响应暂无可提取的 JSON/状态码断言')
    return
  }
  applyExtractedAssertions(items)
}

const aiAutoTestContext = computed(() => {
  if (sidebarMode.value === 'project') {
    if (selectedProjectId.value === 'all') {
      return { scopeType: 'all', scopeId: 'all', scopeLabel: '全部项目' }
    }
    if (selectedProjectId.value === 'none') {
      return { scopeType: 'project', scopeId: 'none', scopeLabel: '未归类 (空项目)' }
    }
    return {
      scopeType: 'project',
      scopeId: selectedProjectId.value,
      scopeLabel: `项目: ${getProjectName(selectedProjectId.value)}`,
    }
  }
  if (sidebarMode.value === 'service') {
    const sid = selectedServiceKeys.value[0] || 'service-all'
    return {
      scopeType: 'service',
      scopeId: sid,
      scopeLabel: sid === 'service-all' ? '全部服务' : `服务: ${getSelectedServiceName()}`,
    }
  }
  if (sidebarMode.value === 'module') {
    const mid = selectedModuleKeys.value[0] || 'module-all'
    return {
      scopeType: 'module',
      scopeId: mid,
      scopeLabel: mid === 'module-all' ? '全部模块' : `模块: ${getSelectedModuleName()}`,
    }
  }
  if (sidebarMode.value === 'folder') {
    const fid = selectedFolderKey.value || 'folder-all'
    const findFolderName = (nodes: PersonalFolder[], id: string): string | null => {
      for (const n of nodes) {
        if (n.id === id) return n.name
        if (n.children?.length) {
          const hit = findFolderName(n.children, id)
          if (hit) return hit
        }
      }
      return null
    }
    const fname = fid === 'folder-all' ? '全部个人接口' : (findFolderName(myFolderTree.value, fid) || '我的文件夹')
    return { scopeType: 'folder', scopeId: fid, scopeLabel: `文件夹: ${fname}` }
  }
  return {
    scopeType: 'other-folder',
    scopeId: selectedOtherFolderKey.value || 'other-all',
    scopeLabel: '他人文件夹',
  }
})

function openAiAutoTestModal() {
  const targetIds = selectedAssetIds.value.length ? selectedAssetIds.value : assets.value.map((a: any) => a.id)
  if (!targetIds.length) {
    message.warning('当前列表暂无可测试的接口')
    return
  }
  confirmIfContainsDeprecated(targetIds, 'AI 自动测试', () => {
    aiAutoTestVisible.value = true
  })
}

function openAssetRevisionDrawer(record: any) {
  editingAsset.value = record
  revisionDrawerVisible.value = true
}

async function handleAfterSyncCompleted(payload?: {
  requirementId?: string
  requirementTitle?: string
  goFilter?: boolean
}) {
  await Promise.all([loadProjectSyncSources(), loadModulesForFilter()])
  await loadAssets()
  if (payload?.goFilter && payload.requirementId) {
    requirementFilterId.value = payload.requirementId
    requirementChangeScope.value = 'all'
    assetPagination.current = 1
    applyClientFilters()
    message.success(`已切换为需求「${payload.requirementTitle || payload.requirementId}」筛选视图`)
  }
}

async function handleAfterAssetRolledBack() {
  await loadAssets()
  if (editingAsset.value?.id) {
    const fresh: any = await apiAssetApi.getAsset(editingAsset.value.id)
    if (fresh) {
      handleEditAsset(fresh)
    }
  }
}

watch(batchInjectScriptType, () => {
  batchInjectSelectedPresetIds.value = []
  batchInjectDraftDirty.value = false
})

watch(editingAsset, () => {
  singlePrePresetIds.value = []
  singlePostPresetIds.value = []
})

watch(space, () => {
  batchInjectSelectedPresetIds.value = []
  batchInjectDraftDirty.value = false
  singlePrePresetIds.value = []
  singlePostPresetIds.value = []
  loadInjectPresetScripts()
}, { immediate: true })

function openBatchInjectScript() {
  if (selectedAssetIds.value.length === 0) return
  batchInjectScriptType.value = 'pre'
  batchInjectScriptMode.value = 'overwrite'
  batchInjectScriptDraft.value = ''
  batchInjectDraftDirty.value = false
  batchInjectSelectedPresetIds.value = []
  loadInjectPresetScripts()
  batchInjectScriptVisible.value = true
}

async function confirmBatchInjectScript() {
  if (!batchInjectScriptDraft.value.trim()) {
    message.warning('请输入要注入的脚本')
    return
  }
  batchInjectScriptSaving.value = true
  try {
    const res: any = await apiAssetApi.batchInjectScript({
      asset_ids: [...selectedAssetIds.value],
      script_type: batchInjectScriptType.value,
      script: batchInjectScriptDraft.value,
      mode: batchInjectScriptMode.value,
    })
    message.success(`成功为 ${res?.updated_count ?? selectedAssetIds.value.length} 个接口注入脚本`)
    batchInjectScriptVisible.value = false
    selectedAssetIds.value = []
    loadAssets()
  } catch (err: any) {
    message.error('批量注入失败: ' + (err?.response?.data?.detail || err?.message))
  } finally {
    batchInjectScriptSaving.value = false
  }
}

// 顶栏动态自适应动作列表（按业务使用频率降序排列）
const toolbarActions = computed<ActionItem[]>(() => {
  const count = selectedAssetIds.value.length
  const hasSelected = count > 0

  return [
    // 1. 批量调试（最高频，有选中时醒目呈现）
    {
      key: 'batch-debug',
      label: `批量调试${hasSelected ? ` (${count})` : ''}`,
      icon: ThunderboltOutlined,
      disabled: !hasSelected,
      loading: batchDebugging.value,
      onClick: handleBatchDebug,
    },
    // 2. 批量标签
    {
      key: 'batch-tag',
      label: `批量标签${hasSelected ? ` (${count})` : ''}`,
      icon: TagsOutlined,
      disabled: !hasSelected,
      show: canWriteSpace.value,
      onClick: handleOpenBatchTag,
    },
    // 3. 批量维护
    {
      key: 'batch-maintain',
      label: `批量维护${hasSelected ? ` (${count})` : ''}`,
      icon: SettingOutlined,
      disabled: !hasSelected,
      show: canEditSpace.value,
      onClick: handleOpenBatchMaintain,
    },
    // 4. 复制到（基线空间优先常驻顶栏，其他空间在更多中）
    {
      key: 'copy-space',
      label: `复制到${hasSelected ? ` (${count})` : ''}`,
      icon: SendOutlined,
      disabled: !hasSelected,
      show: space.value === 'baseline',
      onClick: openCopySpaceMulti,
    },
    // 5. 合入基线
    {
      key: 'merge-baseline',
      label: `合入基线${hasSelected ? ` (${count})` : ''}`,
      icon: SaveOutlined,
      disabled: !hasSelected,
      show: space.value === 'test' && canMergeToBaseline.value,
      onClick: openMergeToBaseline,
    },
    // 6. 其他空间下的复制到
    {
      key: 'copy-space-other',
      label: `复制到${hasSelected ? ` (${count})` : ''}`,
      icon: SendOutlined,
      disabled: !hasSelected,
      show: space.value !== 'baseline',
      onClick: openCopySpaceMulti,
    },
    // 7. 导出
    {
      key: 'export',
      label: `导出 JSON${hasSelected ? ` (${count})` : ''}`,
      icon: DownloadOutlined,
      disabled: !hasSelected,
      onClick: handleExportAssets,
    },
    // 8. 导入
    {
      key: 'import',
      label: '导入 JSON',
      icon: UploadOutlined,
      show: canWriteSpace.value,
      onClick: handleImportAssets,
    },
    // 9. 导入 Apifox
    {
      key: 'import-apifox',
      label: '导入 Apifox',
      icon: UploadOutlined,
      show: space.value === 'dev' && sidebarMode.value === 'folder',
      onClick: openApifoxImport,
    },
    // 10. 批量注入脚本
    {
      key: 'batch-inject-script',
      label: `批量注入脚本${hasSelected ? ` (${count})` : ''}`,
      icon: EditOutlined,
      disabled: !hasSelected,
      show: space.value !== 'baseline' && canWriteSpace.value,
      onClick: openBatchInjectScript,
    },
    // 10.5 预设脚本管理（仅开发空间和测试空间展示，小屏自动随 ResponsiveActions 折叠进「更多」）
    {
      key: 'preset-scripts',
      label: '预设脚本',
      icon: CodeOutlined,
      show: space.value !== 'baseline',
      onClick: openPresetScriptsDrawer,
    },
    // 10.6 外部 OpenAPI / Mock 平台接口同步（仅勾选启用 Mock 同步的项目展示）
    {
      key: 'api-sync-center',
      label: syncToolbarBadgeText.value,
      icon: SyncOutlined,
      show: space.value === 'test' && canWriteSpace.value && isSelectedSyncProject.value,
      onClick: openSyncCenterDrawer,
    },
    // 10.7 一键 Mock 契约异常矩阵验证（支持 200/401/403/601/602/500/slow + 业务异常）
    {
      key: 'mock-matrix',
      label: `Mock 矩阵${hasSelected ? ` (${count})` : ''}`,
      icon: ThunderboltOutlined,
      disabled: !hasSelected,
      show:
        space.value === 'test' &&
        (isSelectedSyncProject.value ||
          (sidebarMode.value !== 'project' && allTestSyncSources.value.length > 0) ||
          (['all', 'none'].includes(selectedProjectId.value) && allTestSyncSources.value.length > 0)),
      onClick: openMockMatrixModal,
    },
    // 10.8 AI 自动编排与自愈测试（阶段 3）
    {
      key: 'ai-auto-test',
      label: `AI 自动测试${hasSelected ? ` (${count})` : ''}`,
      icon: RobotOutlined,
      disabled: !assets.value.length,
      show: space.value !== 'baseline',
      onClick: openAiAutoTestModal,
    },
    // 11. 批量删除（危险动作，排在末位）
    {
      key: 'batch-delete',
      label: `批量删除${hasSelected ? ` (${count})` : ''}`,
      icon: DeleteOutlined,
      danger: true,
      disabled: !hasSelected,
      show: canWriteSpace.value,
      onClick: handleBatchDelete,
    },
  ]
})
</script>

<template>
  <div class="api-asset-page">
    <a-layout class="layout-container">
      <!-- 左侧侧边栏 -->
      <a-layout-sider
        v-model:collapsed="collapsed"
        theme="light"
        :width="siderWidth"
        class="project-sider"
        :trigger="null"
      >
        <!-- Tab 切换 -->
        <div class="sider-tabs-wrapper" v-if="!collapsed">
          <div class="sider-tabs">
            <div
              v-if="space === 'dev'"
              class="sider-tab"
              :class="{ active: sidebarMode === 'folder' }"
              @click="sidebarMode = 'folder'"
            >
              <FolderOpenOutlined class="tab-icon" />
              <span>我的文件夹</span>
            </div>
            <div
              v-if="space === 'dev'"
              class="sider-tab"
              :class="{ active: sidebarMode === 'other-folder' }"
              @click="sidebarMode = 'other-folder'"
            >
              <TeamOutlined class="tab-icon" />
              <span>他人文件夹</span>
            </div>
            <div
              v-if="space !== 'dev'"
              class="sider-tab"
              :class="{ active: sidebarMode === 'project' }"
              @click="sidebarMode = 'project'"
            >
              <ProjectOutlined class="tab-icon" />
              <span>按项目</span>
            </div>
            <div
              v-if="space !== 'dev'"
              class="sider-tab"
              :class="{ active: sidebarMode === 'module' }"
              @click="sidebarMode = 'module'"
            >
              <ApartmentOutlined class="tab-icon" />
              <span>按模块</span>
            </div>
            <div
              class="sider-tab"
              :class="{ active: sidebarMode === 'service' }"
              @click="sidebarMode = 'service'"
            >
              <ClusterOutlined class="tab-icon" />
              <span>按服务</span>
            </div>
          </div>
        </div>
        <div class="sider-tabs-collapsed" v-else @click="collapsed = false">
          <ProjectOutlined v-if="sidebarMode === 'project'" />
          <ApartmentOutlined v-else-if="sidebarMode === 'module'" />
          <ClusterOutlined v-else-if="sidebarMode === 'service'" />
          <FolderOpenOutlined v-else-if="sidebarMode === 'folder'" />
          <TeamOutlined v-else />
        </div>

        <!-- 按项目模式的列表 -->
        <template v-if="sidebarMode === 'project'">
          <a-menu v-model:selectedKeys="selectedProjectKeys" mode="inline" class="project-menu">
            <a-menu-item key="all">
              <template #icon><AppstoreOutlined style="color: #1890ff" /></template>
              <span class="module-item-content"><span>全部接口资产</span><span class="asset-count">{{ assetCounts.total ?? 0 }}</span></span>
            </a-menu-item>
            <a-menu-item key="none">
              <template #icon><GlobalOutlined style="color: #faad14" /></template>
              <span class="module-item-content"><span>未归类 (空项目)</span><span class="asset-count">{{ assetCounts.by_project['none'] || 0 }}</span></span>
            </a-menu-item>
            <a-divider style="margin: 8px 0; border-color: rgba(255,255,255,0.06)" />
            <div class="menu-label menu-label--row">
              <span>所属项目</span>
              <a-button type="link" size="small" @click.stop="handleCreateProject"><PlusOutlined /> 新建</a-button>
            </div>
            <a-menu-item v-for="p in visibleProjects" :key="p.id">
              <template #icon><FolderOutlined style="color: #52c41a" /></template>
              <span class="module-item-content">
                <span class="project-name-wrap">
                  <span class="project-name-text" :title="p.name">{{ p.name }}</span>
                  <a-tag
                    v-if="space === 'test' && syncProjectIdSet.has(p.id)"
                    color="purple"
                    style="margin-left: 6px; font-size: 11px; line-height: 18px; flex-shrink: 0"
                  >
                    Mock
                  </a-tag>
                  <a-tag
                    v-else-if="p.webtmux_project_id"
                    color="default"
                    style="margin-left: 6px; font-size: 11px; line-height: 18px; flex-shrink: 0"
                  >
                    同步
                  </a-tag>
                </span>
                <span class="project-row-right">
                  <span class="asset-count">{{ assetCounts.by_project[p.id] || 0 }}</span>
                  <template v-if="!p.webtmux_project_id">
                    <a-button type="text" size="small" class="edit-icon" title="编辑项目" @click.stop="handleEditProject(p)">
                      <template #icon><span style="font-size: 12px">✎</span></template>
                    </a-button>
                    <a-button type="text" size="small" danger class="delete-icon" title="删除项目" @click.stop="handleDeleteProject(p)">
                      <DeleteOutlined />
                    </a-button>
                  </template>
                </span>
              </span>
            </a-menu-item>
          </a-menu>
        </template>

        <!-- 按服务模式的列表 -->
        <template v-else-if="sidebarMode === 'service'">
          <a-menu v-model:selectedKeys="selectedServiceKeys" mode="inline" class="project-menu">
            <a-menu-item key="service-all">
              <template #icon><AppstoreOutlined style="color: #1890ff" /></template>
              <span class="module-item-content"><span>全部服务</span><span class="asset-count">{{ assetCounts.total ?? 0 }}</span></span>
            </a-menu-item>
            <a-menu-item key="service-none">
              <template #icon><InboxOutlined style="color: #faad14" /></template>
              <span class="module-item-content"><span>未归类接口</span><span class="asset-count">{{ assetCounts.by_service['none'] || 0 }}</span></span>
            </a-menu-item>
            <a-divider style="margin: 8px 0; border-color: rgba(255,255,255,0.06)" />
            <div class="menu-label menu-label--row">
              <span>所有服务</span>
              <span style="display: inline-flex; align-items: center; gap: 4px">
                <a-button v-if="allServices.length > 0" type="link" size="small" @click="toggleAllServices">{{ allServicesExpanded ? '收起全部' : '展开全部' }}</a-button>
                <a-button v-if="canEditSpace" type="link" size="small" @click.stop="handleCreateService"><PlusOutlined /> 新建</a-button>
              </span>
            </div>
            <a-menu-item v-for="s in visibleServices" :key="s.id" class="module-menu-item">
              <div class="module-item-content" :style="{ paddingLeft: (s.depth || 0) * 18 + 'px' }">
                <span v-if="s.children && s.children.length" class="tree-caret" @click.stop="toggleServiceExpand(s.id)">
                  <CaretDownOutlined v-if="isServiceExpanded(s.id)" />
                  <CaretRightOutlined v-else />
                </span>
                <span v-else class="tree-caret-placeholder" />
                <FolderOutlined style="color: #722ed1; margin-right: 8px; flex-shrink: 0" />
                <span class="module-name-stack">
                  <span class="module-name">{{ s.name }}</span>
                </span>
                <span class="asset-count">{{ assetCounts.by_service[s.id] || 0 }}</span>
                <a-button
                  type="text"
                  size="small"
                  class="edit-icon"
                  @click.stop="handleEditService(s)"
                >
                  <template #icon><span style="font-size: 12px">✎</span></template>
                </a-button>
                <a-button
                  type="text"
                  size="small"
                  danger
                  class="delete-icon"
                  @click.stop="handleDeleteService(s)"
                >
                  <DeleteOutlined />
                </a-button>
              </div>
            </a-menu-item>
            <a-empty v-if="allServices.length === 0" :image-size="40" description="暂无服务" style="margin: 16px 0" />
          </a-menu>
        </template>

        <!-- 按模块模式的列表 -->
        <template v-else-if="sidebarMode === 'module'">
          <a-menu v-model:selectedKeys="selectedModuleKeys" mode="inline" theme="dark" class="project-menu module-tree-menu">
            <a-menu-item key="module-all">
              <template #icon><AppstoreOutlined style="color: #1890ff" /></template>
              <span class="module-item-content"><span>全部模块</span><span class="asset-count">{{ assetCounts.total ?? 0 }}</span></span>
            </a-menu-item>
            <a-menu-item key="module-none">
              <template #icon><InboxOutlined style="color: #faad14" /></template>
              <span class="module-item-content"><span>未归类接口</span><span class="asset-count">{{ assetCounts.by_module['none'] || 0 }}</span></span>
            </a-menu-item>
            <a-divider style="margin: 8px 0; border-color: rgba(255,255,255,0.06)" />
            <div class="menu-label menu-label--row">
              <span>所有模块</span>
              <span style="display: inline-flex; align-items: center; gap: 4px">
                <a-button v-if="allModules.length > 0" type="link" size="small" @click="toggleAllModules">{{ allModulesExpanded ? '收起全部' : '展开全部' }}</a-button>
                <a-button v-if="canEditSpace" type="link" size="small" @click.stop="handleCreateModule"><PlusOutlined /> 新建</a-button>
              </span>
            </div>
            <template v-for="m in visibleModules" :key="m.id">
              <!-- 项目分组节点：清晰展示项目名称、模块数与接口统计，支持展开/收起 -->
              <div
                v-if="m.isGroup"
                class="project-group-node-row"
                @click.stop="toggleModuleExpand(m.id)"
              >
                <div class="project-group-left">
                  <span class="tree-caret" @click.stop="toggleModuleExpand(m.id)">
                    <CaretDownOutlined v-if="isModuleExpanded(m.id)" />
                    <CaretRightOutlined v-else />
                  </span>
                  <ProjectOutlined class="project-icon" />
                  <span class="project-name" :title="getProjectGroupName(m)">
                    {{ getProjectGroupName(m) }}
                  </span>
                </div>
                <div class="project-group-right">
                  <span class="group-stats-badge" :title="`${m.children?.length || 0} 个模块，共 ${getProjectGroupAssetCount(m)} 个接口`">
                    <span class="count-tag">{{ m.children?.length || 0 }} 模块</span>
                    <span v-if="getProjectGroupAssetCount(m) > 0" class="asset-count-tag">{{ getProjectGroupAssetCount(m) }} 接口</span>
                  </span>
                </div>
              </div>

              <!-- 模块节点：统一单行省略防撑破，悬浮平滑展示编辑与删除操作 -->
              <a-menu-item v-else :key="m.id" class="module-node-menu-item">
                <div
                  class="module-node-row"
                  :style="{ paddingLeft: ((m.depth || 1) * 16 + 6) + 'px' }"
                >
                  <span
                    v-if="m.children && m.children.length"
                    class="tree-caret"
                    @click.stop="toggleModuleExpand(m.id)"
                  >
                    <CaretDownOutlined v-if="isModuleExpanded(m.id)" />
                    <CaretRightOutlined v-else />
                  </span>
                  <span v-else class="tree-caret-placeholder" />

                  <FolderOpenOutlined
                    v-if="isModuleExpanded(m.id)"
                    class="node-icon module-icon"
                  />
                  <FolderOutlined
                    v-else
                    class="node-icon module-icon"
                  />

                  <span class="node-title module-title" :title="m.name">{{ m.name }}</span>

                  <div class="node-tail">
                    <span class="asset-count" :title="`${assetCounts.by_module[m.id] || 0} 个接口`">
                      {{ assetCounts.by_module[m.id] || 0 }}
                    </span>
                    <div v-if="canEditSpace" class="node-actions" @click.stop>
                      <a-tooltip title="编辑模块">
                        <a-button type="text" size="small" class="action-btn" @click.stop="handleEditModule(m)">
                          <EditOutlined style="font-size: 11px" />
                        </a-button>
                      </a-tooltip>
                      <a-popconfirm
                        title="删除该模块? 其下接口将变为未归类"
                        ok-text="删除"
                        cancel-text="取消"
                        @confirm="handleDeleteModule(m)"
                      >
                        <a-button type="text" size="small" danger class="action-btn delete" @click.stop>
                          <DeleteOutlined style="font-size: 11px" />
                        </a-button>
                      </a-popconfirm>
                    </div>
                  </div>
                </div>
              </a-menu-item>
            </template>
            <a-empty v-if="allModules.length === 0" :image-size="40" description="暂无模块" style="margin: 16px 0" />
          </a-menu>
        </template>

        <!-- 我的文件夹(开发空间,仅本人可增删改) -->
        <template v-else-if="sidebarMode === 'folder'">
          <div class="folder-section-header">
            <div class="section-title">
              <FolderOpenOutlined class="section-icon" />
              <span>我的文件夹</span>
              <span class="folder-count-badge">{{ myFolderTree.length }}</span>
            </div>
            <a-button type="link" size="small" class="create-folder-btn" @click.stop="handleCreateFolder">
              <PlusOutlined style="font-size: 11px" /> 新建文件夹
            </a-button>
          </div>

          <a-menu :selectedKeys="[selectedFolderKey]" mode="inline" class="project-menu folder-tree-menu" @click="onFolderMenuClick">
            <a-menu-item key="folder-all" class="folder-all-item" @click.stop="onSelectAllMyFolders" @dragover.prevent.stop @drop.stop="onFolderNodeDrop($event, null)">
              <div class="folder-node-row">
                <AppstoreOutlined class="node-icon" style="color: #38bdf8" />
                <span class="node-title">全部我的接口</span>
                <div class="node-tail">
                  <span class="asset-count">{{ myTotalAssetCount }}</span>
                </div>
              </div>
            </a-menu-item>
            <a-divider style="margin: 6px 10px; min-width: auto; width: calc(100% - 20px); border-color: rgba(255,255,255,0.06)" />

            <a-menu-item
              v-for="item in visibleMyFolderItems"
              :key="item.key"
              :class="item.type === 'folder' ? 'folder-tree-menu-item' : 'folder-asset-menu-item'"
              @click.stop="item.type === 'folder' ? onFolderItemClick(item.folder) : handleEditAsset(item.asset!)"
            >
              <!-- 文件夹节点 -->
              <div
                v-if="item.type === 'folder'"
                class="folder-node-row"
                :style="{ paddingLeft: (item.folder.depth || 0) * 16 + 'px' }"
                :draggable="!item.folder.is_default"
                @dragstart.stop="onFolderNodeDragStart($event, 'folder', item.folder)"
                @dragend.stop="onFolderNodeDragEnd"
                @dragover.prevent.stop
                @drop.stop="onFolderNodeDrop($event, item.folder.id)"
              >
                <span
                  v-if="(item.folder.children && item.folder.children.length) || (item.folder.assets && item.folder.assets.length)"
                  class="tree-caret"
                  @click.stop="toggleFolderExpand(item.folder.id)"
                >
                  <CaretDownOutlined v-if="isFolderExpanded(item.folder.id)" />
                  <CaretRightOutlined v-else />
                </span>
                <span v-else class="tree-caret-placeholder" />

                <FolderOpenOutlined
                  v-if="isFolderExpanded(item.folder.id)"
                  class="node-icon folder-icon"
                />
                <FolderOutlined
                  v-else
                  class="node-icon folder-icon"
                />

                <span class="node-title" :title="item.folder.name">{{ item.folder.name }}</span>
                <span v-if="item.folder.is_default" class="default-folder-tag">默认</span>

                <div class="node-tail">
                  <span class="asset-count" :title="`${getFolderAssetCount(item.folder.id)} 个接口(含子目录)`">
                    {{ getFolderAssetCount(item.folder.id) }}
                  </span>
                  <div class="node-actions" @click.stop>
                    <a-tooltip title="编辑名称">
                      <a-button type="text" size="small" class="action-btn" @click.stop="handleEditFolder(item.folder)">
                        <EditOutlined style="font-size: 11px" />
                      </a-button>
                    </a-tooltip>
                    <a-popconfirm
                      v-if="!item.folder.is_default"
                      title="删除该文件夹? 其下接口将移入默认文件夹"
                      ok-text="删除"
                      cancel-text="取消"
                      @confirm="handleDeleteFolder(item.folder)"
                    >
                      <a-button type="text" size="small" danger class="action-btn delete" @click.stop>
                        <DeleteOutlined style="font-size: 11px" />
                      </a-button>
                    </a-popconfirm>
                  </div>
                </div>
              </div>

              <!-- 接口节点 -->
              <div
                v-else-if="item.asset"
                class="folder-node-row folder-asset-row"
                :style="{ paddingLeft: ((item.folder.depth || 0) + 1) * 16 + 'px' }"
                draggable="true"
                @dragstart.stop="onFolderNodeDragStart($event, 'asset', item.folder, item.asset)"
                @dragend.stop="onFolderNodeDragEnd"
                @dragover.prevent.stop
                @drop.stop="onAssetNodeDrop($event, item.asset.id, item.folder.id)"
              >
                <span class="tree-caret-placeholder" />
                <ThunderboltOutlined class="node-icon asset-icon" style="color: #10b981" />
                <span class="node-title asset-title" :title="item.asset.name">{{ item.asset.name }}</span>
                <div class="node-tail">
                  <span class="debug-hint-icon" title="点击调试"><PlayCircleOutlined /></span>
                </div>
              </div>
            </a-menu-item>
            <a-empty v-if="myFolderTree.length === 0" :image-size="40" description="暂无文件夹" style="margin: 20px 0" />
          </a-menu>
        </template>

        <!-- 他人文件夹(开发空间,只读) -->
        <template v-else-if="sidebarMode === 'other-folder'">
          <div class="folder-section-header">
            <div class="section-title">
              <TeamOutlined class="section-icon" style="color: #a855f7" />
              <span>他人文件夹(只读)</span>
              <span class="folder-count-badge">{{ otherFolderTree.length }}</span>
            </div>
          </div>

          <a-menu :selectedKeys="[selectedOtherFolderKey]" mode="inline" class="project-menu folder-tree-menu" @click="onOtherFolderMenuClick">
            <a-menu-item key="other-all" class="folder-all-item" @click.stop="onSelectAllOtherFolders">
              <div class="folder-node-row">
                <AppstoreOutlined class="node-icon" style="color: #a855f7" />
                <span class="node-title">全部他人接口</span>
                <div class="node-tail">
                  <span class="asset-count">{{ otherTotalAssetCount }}</span>
                </div>
              </div>
            </a-menu-item>
            <a-divider v-if="otherFolderTree.length > 0" style="margin: 6px 10px; min-width: auto; width: calc(100% - 20px); border-color: rgba(255,255,255,0.06)" />

            <template v-for="group in otherFolderGroups" :key="group.ownerId">
              <!-- 账号分组头:普通 div,不参与菜单选中;点击折叠/展开该组 -->
              <div class="owner-group-header" @click="toggleOtherGroup(group.ownerId)">
                <CaretDownOutlined v-if="!isOtherGroupCollapsed(group.ownerId)" class="owner-group-caret" />
                <CaretRightOutlined v-else class="owner-group-caret" />
                <TeamOutlined class="owner-group-icon" />
                <span class="owner-group-name" :title="group.ownerName">{{ group.ownerName }}</span>
              </div>

              <template v-if="!isOtherGroupCollapsed(group.ownerId)">
                <a-menu-item
                  v-for="item in getOtherGroupItems(group.ownerId)"
                  :key="item.key"
                  :class="item.type === 'folder' ? 'folder-tree-menu-item' : 'folder-asset-menu-item'"
                  @click.stop="item.type === 'folder' ? onOtherFolderItemClick(item.folder) : handleEditAsset(item.asset!)"
                >
                  <!-- 文件夹节点 -->
                  <div
                    v-if="item.type === 'folder'"
                    class="folder-node-row"
                    :style="{ paddingLeft: (item.folder.depth || 0) * 16 + 'px' }"
                  >
                    <span
                      v-if="(item.folder.children && item.folder.children.length) || (item.folder.assets && item.folder.assets.length)"
                      class="tree-caret"
                      @click.stop="toggleFolderExpand(item.folder.id)"
                    >
                      <CaretDownOutlined v-if="isFolderExpanded(item.folder.id)" />
                      <CaretRightOutlined v-else />
                    </span>
                    <span v-else class="tree-caret-placeholder" />

                    <FolderOpenOutlined
                      v-if="isFolderExpanded(item.folder.id)"
                      class="node-icon folder-icon other-folder-icon"
                    />
                    <FolderOutlined
                      v-else
                      class="node-icon folder-icon other-folder-icon"
                    />

                    <span class="node-title" :title="item.folder.name">{{ item.folder.name }}</span>
                    <span v-if="item.folder.is_default" class="default-folder-tag">默认</span>

                    <div class="node-tail">
                      <span class="asset-count" :title="`${getFolderAssetCount(item.folder.id)} 个接口(含子目录)`">
                        {{ getFolderAssetCount(item.folder.id) }}
                      </span>
                    </div>
                  </div>

                  <!-- 接口节点 -->
                  <div
                    v-else-if="item.asset"
                    class="folder-node-row folder-asset-row"
                    :style="{ paddingLeft: ((item.folder.depth || 0) + 1) * 16 + 'px' }"
                  >
                    <span class="tree-caret-placeholder" />
                    <ThunderboltOutlined class="node-icon asset-icon" style="color: #a855f7" />
                    <span class="node-title asset-title" :title="item.asset.name">{{ item.asset.name }}</span>
                    <div class="node-tail">
                      <span class="debug-hint-icon" title="点击调试"><PlayCircleOutlined /></span>
                    </div>
                  </div>
                </a-menu-item>
              </template>
            </template>
            <a-empty v-if="otherFolderTree.length === 0" :image-size="40" description="暂无他人文件夹" style="margin: 20px 0" />
          </a-menu>
        </template>

        <!-- 折叠按钮 -->
        <div class="sider-footer" @click="collapsed = !collapsed">
          <MenuUnfoldOutlined v-if="collapsed" />
          <MenuFoldOutlined v-else />
        </div>

        <!-- 宽度拖拽手柄 -->
        <div v-if="!collapsed" class="sider-resizer" @mousedown="startResizeSider" />
      </a-layout-sider>

      <!-- 右侧内容 -->
      <a-layout-content class="main-content">
        <div class="content-header">
          <div class="header-left">
            <h2 :title="headerTitle()">{{ headerTitle() }}</h2>
          </div>
          <div class="header-right">
            <!-- 环境选择器 -->
            <EnvironmentSelector
              v-model="selectedEnvId"
              :space="space"
              size="middle"
              width="180px"
              @change="handleEnvChange"
            />

            <!-- 钥匙小图标开关（紧凑独立，高亮状态显著，带详细 Tooltip） -->
            <a-tooltip placement="bottom">
              <template #title>
                <div style="font-size: 12px; line-height: 1.5; padding: 2px">
                  <div style="font-weight: 600; margin-bottom: 2px">
                    {{ regenerateTokenBeforeRun ? '已开启：执行前自动重新生成 Token' : '已关闭：使用当前环境变量中的 Token' }}
                  </div>
                  <div style="color: rgba(255, 255, 255, 0.75)">
                    点击切换状态。开启后每次调试将预先请求登录接口更新 Token。
                  </div>
                </div>
              </template>
              <a-button
                class="token-toggle-btn"
                :class="{ 'is-active': regenerateTokenBeforeRun }"
                @click="regenerateTokenBeforeRun = !regenerateTokenBeforeRun"
              >
                <KeyOutlined class="token-key-icon" />
                <span class="token-btn-label">Token</span>
                <span class="token-status-dot" />
              </a-button>
            </a-tooltip>

            <!-- 隐藏的导入文件 input -->
            <input
              ref="importFileInput"
              type="file"
              accept=".json,application/json"
              style="display: none"
              @change="onImportFileChange"
            />

            <!-- 动态自适应工具栏动作（自动测量，放不下自动折叠进「更多」） -->
            <ResponsiveActions :actions="toolbarActions" :min-visible="0" />

            <!-- 新建接口（主动作常驻最右侧） -->
            <a-button
              type="primary"
              class="create-asset-btn"
              @click="handleCreateAsset"
              v-if="canWriteSpace"
            >
              <PlusOutlined /> 新建接口
            </a-button>
          </div>
        </div>

        <!-- 过滤器栏 - 一体化紧凑响应式设计 -->
        <div class="asset-filter-bar">
          <div class="filter-inputs">
            <!-- 按项目模式：右侧显示模块筛选 -->
            <template v-if="sidebarMode === 'project'">
              <a-select
                v-model:value="filterModuleId"
                placeholder="全部模块"
                allow-clear
                style="width: 150px"
                @change="loadAssets"
              >
                <a-select-option v-for="m in modules" :key="m.id" :value="m.id">{{ m.name }}</a-select-option>
              </a-select>
            </template>
            <!-- 按模块模式：右侧显示项目筛选 -->
            <template v-else-if="sidebarMode === 'module' || sidebarMode === 'service'">
              <a-select
                v-model:value="filterProjectId"
                placeholder="全部项目"
                allow-clear
                style="width: 150px"
                @change="loadAssets"
              >
                <a-select-option v-for="p in projects" :key="p.id" :value="p.id">{{ p.name }}</a-select-option>
              </a-select>
            </template>

            <!-- 协议类型 -->
            <a-select
              v-model:value="activeProtocol"
              placeholder="协议类型"
              allow-clear
              style="width: 110px"
              @change="loadAssets"
            >
              <a-select-option value="http">HTTP</a-select-option>
              <a-select-option value="mqtt">MQTT</a-select-option>
              <a-select-option value="websocket">WebSocket</a-select-option>
            </a-select>

            <!-- 综合搜索框 (集成接口名称、URL、用例名与 ID 多字段检索) -->
            <a-input
              v-model:value="searchText"
              :placeholder="space === 'dev' && sidebarMode === 'folder' ? '搜索接口名称 / URL / ID...' : '搜索接口名称 / URL / 用例名 / ID...'"
              allow-clear
              class="filter-item-search"
              @pressEnter="handleSearch"
              @clear="handleSearch"
            >
              <template #prefix><SearchOutlined style="color: rgba(255, 255, 255, 0.35)" /></template>
            </a-input>

            <!-- 标签筛选 -->
            <a-select
              v-model:value="tagFilter"
              mode="tags"
              :options="presetTagOptions"
              show-search
              placeholder="按标签筛选..."
              allow-clear
              style="width: 180px"
              @change="handleSearch"
            >
              <template #suffixIcon><TagOutlined style="color: rgba(255, 255, 255, 0.35)" /></template>
            </a-select>

            <!-- 版本筛选 -->
            <a-input
              v-model:value="versionFilter"
              placeholder="按版本筛选..."
              allow-clear
              style="width: 120px"
              @pressEnter="handleSearch"
              @clear="handleSearch"
            />

            <!-- 全空间/全视图通用：按关联需求筛选（按服务、按项目、基线/测试/开发空间均可用） -->
            <div
              v-if="availablePortalRequirements.length > 0 || showArchivedRequirements || (space === 'test' && allTestSyncSources.length > 0)"
              style="display: inline-flex; align-items: center; gap: 6px"
            >
              <a-select
                v-model:value="requirementFilterId"
                :placeholder="availablePortalRequirements.length ? '按需求筛选...' : '暂无进行中需求'"
                :disabled="!availablePortalRequirements.length"
                allow-clear
                show-search
                option-filter-prop="label"
                style="width: 210px"
                @change="() => { assetPagination.current = 1; applyClientFilters() }"
              >
                <a-select-option
                  v-for="req in availablePortalRequirements"
                  :key="req.id"
                  :value="req.id"
                  :label="req.title"
                >
                  <span>{{ req.title }} ({{ req.matched_count || 0 }})</span>
                  <a-tag v-if="req.archived_on" color="default" style="margin-left: 4px; font-size: 10px; line-height: 15px">已归档</a-tag>
                </a-select-option>
              </a-select>
              <a-select
                v-if="requirementFilterId"
                v-model:value="requirementChangeScope"
                style="width: 112px"
                @change="() => { assetPagination.current = 1; applyClientFilters() }"
              >
                <a-select-option value="all">全部关联</a-select-option>
                <a-select-option value="changes">仅新增/修改</a-select-option>
              </a-select>
              <a-tooltip title="勾选后可回查已过期/已归档的历史需求">
                <a-checkbox v-model:checked="showArchivedRequirements" style="font-size: 12px; white-space: nowrap">
                  含已归档
                </a-checkbox>
              </a-tooltip>
              <a-tooltip v-if="space === 'test' && allTestSyncSources.length > 0" title="从 Mock 平台刷新需求并同步接口关联">
                <a-button size="small" :loading="refreshingRequirements" @click="handleRefreshRequirementsFilter">
                  <SyncOutlined />
                </a-button>
              </a-tooltip>
            </div>
          </div>

          <!-- 操作按钮组 -->
          <div class="filter-actions">
            <a-button type="primary" :loading="loadingAssets" @click="handleSearch">
              <SearchOutlined /> 查询
            </a-button>
            <a-button :disabled="!hasActiveFilters" @click="resetFilters">
              <ClearOutlined /> 重置
            </a-button>
            <a-tooltip title="重新加载列表">
              <a-button :loading="loadingAssets" @click="loadAssets">
                <ReloadOutlined />
              </a-button>
            </a-tooltip>
          </div>
        </div>

        <!-- 资产表 -->
        <a-card class="asset-card">
          <div class="asset-table-toolbar">
            <!-- 左侧：用例类型交互式筛选胶囊标签 (Pill Tabs) -->
            <div class="case-type-pills">
              <span class="pills-label">用例类型:</span>
              <button
                type="button"
                class="case-pill-btn"
                :class="{ active: !caseTypeFilter }"
                @click="handleToggleCaseType(undefined)"
              >
                全部
                <span class="pill-count">{{ caseTypeCounts.all }}</span>
              </button>
              <button
                type="button"
                class="case-pill-btn pill-positive"
                :class="{ active: caseTypeFilter === 'positive' }"
                @click="handleToggleCaseType('positive')"
              >
                <span class="pill-dot"></span>
                正向
                <span class="pill-count">{{ caseTypeCounts.positive }}</span>
              </button>
              <button
                type="button"
                class="case-pill-btn pill-negative"
                :class="{ active: caseTypeFilter === 'negative' }"
                @click="handleToggleCaseType('negative')"
              >
                <span class="pill-dot"></span>
                反向
                <span class="pill-count">{{ caseTypeCounts.negative }}</span>
              </button>
              <button
                type="button"
                class="case-pill-btn pill-boundary"
                :class="{ active: caseTypeFilter === 'boundary' }"
                @click="handleToggleCaseType('boundary')"
              >
                <span class="pill-dot"></span>
                边界
                <span class="pill-count">{{ caseTypeCounts.boundary }}</span>
              </button>
              <button
                type="button"
                class="case-pill-btn pill-exception"
                :class="{ active: caseTypeFilter === 'exception' }"
                @click="handleToggleCaseType('exception')"
              >
                <span class="pill-dot"></span>
                异常
                <span class="pill-count">{{ caseTypeCounts.exception }}</span>
              </button>

              <a-tooltip title="接口名称保持不变；同一个接口下若有多条正向/反向/边界/异常用例，点击胶囊标签可实时筛选对应的用例类型。">
                <InfoCircleOutlined style="color: #8c8c8c; cursor: help; margin-left: 4px;" />
              </a-tooltip>
            </div>

            <!-- 右侧：当前空间一键取消勾选 + 列设置 Popover -->
            <div class="table-toolbar-right" style="display: flex; align-items: center; gap: 10px">
              <div
                v-if="selectedAssetIds.length > 0"
                style="display: inline-flex; align-items: center; gap: 6px; padding: 2px 10px; border-radius: 999px; background: rgba(56, 189, 248, 0.12); border: 1px solid rgba(56, 189, 248, 0.3); font-size: 12px"
              >
                <span style="color: #38bdf8; font-weight: 500">当前空间已勾选 {{ selectedAssetIds.length }} 项</span>
                <a-button
                  type="link"
                  size="small"
                  style="padding: 0 2px; height: auto; font-size: 12px"
                  @click="clearSpaceSelection"
                >
                  取消全部勾选
                </a-button>
              </div>
              <a-popover title="自定义显示列" trigger="click" placement="bottomRight" overlayClassName="column-config-popover">
                <template #content>
                  <div class="column-picker-container">
                    <div class="column-section">
                      <div class="section-title">固定列</div>
                      <div class="column-item fixed-item">
                        <LockOutlined class="fixed-handle" />
                        <a-checkbox :checked="true" disabled>序号 (固定最左)</a-checkbox>
                      </div>
                      <div
                        class="column-item fixed-item"
                        v-if="canEditSpace || userStore.hasPermission('api:debug:view')"
                      >
                        <LockOutlined class="fixed-handle" />
                        <a-checkbox :checked="true" disabled>操作 (固定最右)</a-checkbox>
                      </div>
                    </div>
                    <a-divider style="margin: 8px 0" />
                    <div class="column-section">
                      <div class="section-title">业务字段 (拖拽排序)</div>
                      <draggable v-model="draggableAssetColumns" item-key="key" handle=".drag-handle" @change="onAssetColumnReorder">
                        <template #item="{ element }">
                          <div class="column-item">
                            <MenuOutlined class="drag-handle" />
                            <a-checkbox
                              :checked="assetVisibleColumns.includes(element.key)"
                              @change="(e: any) => toggleAssetColumn(element.key, e.target.checked)"
                            >
                              {{ element.title }}
                            </a-checkbox>
                          </div>
                        </template>
                      </draggable>
                    </div>
                    <a-divider style="margin: 8px 0" />
                    <a-button size="small" block @click="resetAssetColumnConfig">恢复默认</a-button>
                  </div>
                </template>
                <a-button size="small" class="btn-col-settings"><SettingOutlined /> 列设置</a-button>
              </a-popover>
            </div>
          </div>
          <div class="asset-table-wrap" ref="assetTableWrapRef">
            <a-table
              :columns="computedAssetColumns"
              @resizeColumn="handleResizeAssetColumn"
              :scroll="{ x: tableScrollX, y: tableScrollY }"
              :data-source="assets"
              :loading="loadingAssets"
              row-key="id"
              :custom-row="assetCustomRow"
              size="middle"
              :row-selection="rowSelection"
              :pagination="assetPagination"
              @change="handleAssetTableChange"
            >
            <template #bodyCell="{ column, record, index }">
              <template v-if="column.key === 'drag'">
                <div
                  draggable="true"
                  style="cursor: grab; display: inline-flex; align-items: center; justify-content: center; width: 100%; height: 100%; padding: 4px;"
                  @dragstart="onAssetDragStart($event, record)"
                  @dragend="onAssetDragEnd"
                  title="按住拖拽调整排序"
                >
                  <HolderOutlined style="color: #999; font-size: 14px;" />
                </div>
              </template>
              <template v-if="column.key === 'index'">
                {{ String(index + 1).padStart(3, '0') }}
              </template>
              <template v-if="column.key === 'id'">
                <a-typography-text copyable :content="record.id" style="font-family: monospace; font-size: 11px">
                  {{ record.id.substring(0, 8) }}
                </a-typography-text>
              </template>
              <template v-if="column.key === 'name'">
                <div style="display: flex; flex-direction: column; min-width: 0; justify-content: center;">
                  <div style="display: flex; align-items: center; gap: 6px; min-width: 0">
                    <a
                      :style="{
                        fontWeight: 500,
                        color: isAssetDeprecated(record) ? '#94a3b8' : '#38bdf8',
                        textDecoration: isAssetDeprecated(record) ? 'line-through' : 'none',
                        cursor: 'pointer',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                        flex: 1,
                        minWidth: 0,
                      }"
                      :title="(isAssetDeprecated(record) ? '[已废弃/下线] ' : '') + '点击进入编辑/调试: ' + record.name"
                      @click.stop="handleEditAsset(record)"
                    >
                      {{ record.name }}
                    </a>
                    <a-tag
                      v-if="isAssetDeprecated(record)"
                      color="error"
                      style="margin: 0; flex-shrink: 0; font-size: 11px; line-height: 18px"
                    >
                      已废弃
                    </a-tag>
                    <a-tooltip
                      v-if="!requirementFilterId && record.requirement_refs?.length"
                      :title="record.requirement_refs.map((r: any) => r.title || r.id).join('、')"
                    >
                      <a-tag
                        color="geekblue"
                        style="margin: 0; flex-shrink: 0; font-size: 11px; line-height: 18px; max-width: 140px; overflow: hidden; text-overflow: ellipsis"
                      >
                        {{ record.requirement_refs[0].title || record.requirement_refs[0].id }}{{ record.requirement_refs.length > 1 ? ` +${record.requirement_refs.length - 1}` : '' }}
                      </a-tag>
                    </a-tooltip>
                    <a-tag
                      v-if="requirementFilterId && activeRequirementChangeMap[record.id]"
                      :color="
                        activeRequirementChangeMap[record.id] === 'added'
                          ? 'green'
                          : activeRequirementChangeMap[record.id] === 'changed'
                            ? 'orange'
                            : 'blue'
                      "
                      style="margin: 0; flex-shrink: 0; font-size: 11px; line-height: 18px"
                    >
                      {{
                        activeRequirementChangeMap[record.id] === 'added'
                          ? '新增'
                          : activeRequirementChangeMap[record.id] === 'changed'
                            ? '修改'
                            : '复用'
                      }}
                    </a-tag>
                  </div>
                  <div
                    v-if="space === 'dev' && (sidebarMode === 'service' || sidebarMode === 'other-folder')"
                    style="font-size: 11px; color: #8c8c8c; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; line-height: 1.3; margin-top: 2px;"
                    :title="'所属文件夹: ' + getFolderPath(record.folder_id)"
                  >
                    📁 {{ getFolderPath(record.folder_id) }}
                  </div>
                </div>
              </template>
              <template v-if="column.key === 'case_name'">
                <span v-if="record.case_name">{{ record.case_name }}</span>
                <span v-else style="color: #8c8c8c">-</span>
              </template>
              <template v-if="column.key === 'remark'">
                <a-tooltip v-if="record.remark" :title="record.remark" placement="topLeft">
                  <span style="display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">{{ record.remark }}</span>
                </a-tooltip>
                <span v-else style="color: #8c8c8c">-</span>
              </template>
              <template v-if="column.key === 'case_type'">
                <a-tag v-if="record.case_type" :color="caseTypeColor[record.case_type]">{{ caseTypeLabel[record.case_type] || record.case_type }}</a-tag>
                <span v-else style="color: #8c8c8c">-</span>
              </template>
              <template v-if="column.key === 'debug_status'">
                <a-tooltip v-if="assetDebugStatus[record.id]?.status === 'failed' && assetDebugStatus[record.id]?.error" :title="assetDebugStatus[record.id]?.error">
                  <a-tag color="error">❌ 失败</a-tag>
                </a-tooltip>
                <a-tag v-else-if="assetDebugStatus[record.id]?.status === 'failed'" color="error">❌ 失败</a-tag>
                <a-tag v-else-if="assetDebugStatus[record.id]?.status === 'success'" color="success">✅ 通过</a-tag>
                <span v-else style="color: #8c8c8c">未调试</span>
              </template>
              <template v-if="column.key === 'protocol'">
                <a-tag :color="record.protocol_type === 'http' ? 'blue' : 'green'">{{ record.protocol_type.toUpperCase() }}</a-tag>
              </template>
              <template v-if="column.key === 'request'">
                <!-- HTTP -->
                <div v-if="record.protocol_type === 'http' && record.config && record.config.method" class="asset-request-cell">
                  <span
                    class="method-badge"
                    :class="`method-${(record.config.method || 'GET').toLowerCase()}`"
                  >
                    {{ record.config.method }}
                  </span>
                  <a-tooltip :title="record.config.url" placement="topLeft">
                    <span class="url-text">
                      {{ record.config.url || '-' }}
                    </span>
                  </a-tooltip>
                </div>
                <!-- MQTT -->
                <div v-else-if="record.protocol_type === 'mqtt' && record.config" class="asset-request-cell mqtt-cell">
                  <a-tag color="cyan" size="small" style="margin: 0; flex-shrink: 0; font-weight: 500;">📡 {{ record.config.broker || '-' }}</a-tag>
                  <span v-if="record.config.pub_topic" style="white-space: nowrap; display: inline-flex; align-items: center; gap: 2px;">
                    <span style="font-family: monospace; font-size: 11px; color: #faad14; font-weight: bold;">↑</span>
                    <a-tooltip :title="record.config.pub_topic" placement="top">
                      <span style="font-family: monospace; font-size: 11px; color: #faad14; max-width: 130px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; display: inline-block; vertical-align: middle;">
                        {{ record.config.pub_topic }}
                      </span>
                    </a-tooltip>
                  </span>
                  <span v-if="record.config.sub_topic" style="white-space: nowrap; display: inline-flex; align-items: center; gap: 2px;">
                    <span style="font-family: monospace; font-size: 11px; color: #52c41a; font-weight: bold;">↓</span>
                    <a-tooltip :title="record.config.sub_topic" placement="top">
                      <span style="font-family: monospace; font-size: 11px; color: #52c41a; max-width: 130px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; display: inline-block; vertical-align: middle;">
                        {{ record.config.sub_topic }}
                      </span>
                    </a-tooltip>
                  </span>
                </div>
                <!-- WebSocket -->
                <div v-else-if="record.protocol_type === 'websocket' && record.config" class="asset-request-cell">
                  <span class="method-badge method-ws">WS</span>
                  <a-tooltip :title="record.config.url" placement="topLeft">
                    <span class="url-text">{{ record.config.url || '-' }}</span>
                  </a-tooltip>
                </div>
                <div v-else style="color: #8c8c8c">-</div>
              </template>
              <template v-if="column.key === 'project'">
                <a-select
                  v-if="editingInlineCell?.rowId === record.id && editingInlineCell?.field === 'project'"
                  v-model:value="editingInlineDraft"
                  :options="projectOptions"
                  show-search
                  option-filter-prop="label"
                  allow-clear
                  autofocus
                  style="width: 100%"
                  placeholder="全局"
                  @blur="saveInlineEdit(record, 'project')"
                  @keydown.enter="saveInlineEdit(record, 'project')"
                />
                <div v-else style="cursor: pointer; min-height: 22px" @click="startInlineEdit(record, 'project')">
                  <span v-if="record.project_id">{{ getProjectName(record.project_id) }}</span>
                  <span v-else style="color: #8c8c8c">全局</span>
                </div>
              </template>
              <template v-if="column.key === 'module'">
                <a-select
                  v-if="editingInlineCell?.rowId === record.id && editingInlineCell?.field === 'module'"
                  v-model:value="editingInlineDraft"
                  :options="moduleInlineOptions"
                  show-search
                  option-filter-prop="label"
                  allow-clear
                  autofocus
                  style="width: 100%"
                  placeholder="未归类"
                  @blur="saveInlineEdit(record, 'module')"
                  @keydown.enter="saveInlineEdit(record, 'module')"
                />
                <div v-else style="cursor: pointer; min-height: 22px" @click="startInlineEdit(record, 'module')">
                  {{ getModuleNameByAsset(record) }}
                </div>
              </template>
              <template v-if="column.key === 'service'">
                <a-select
                  v-if="editingInlineCell?.rowId === record.id && editingInlineCell?.field === 'service'"
                  v-model:value="editingInlineDraft"
                  :options="serviceInlineOptions"
                  show-search
                  option-filter-prop="label"
                  allow-clear
                  autofocus
                  style="width: 100%"
                  placeholder="未归类"
                  @blur="saveInlineEdit(record, 'service')"
                  @keydown.enter="saveInlineEdit(record, 'service')"
                />
                <div v-else style="cursor: pointer; min-height: 22px" @click="startInlineEdit(record, 'service')">
                  {{ getServiceNameByAsset(record) }}
                </div>
              </template>
              <template v-if="column.key === 'tags'">
                <a-select
                  v-if="editingTagsRowId === record.id"
                  v-model:value="editingTagsDraft"
                  mode="tags"
                  :options="presetTagOptions"
                  show-search
                  allow-clear
                  autofocus
                  style="width: 100%"
                  placeholder="选择或输入标签"
                  @blur="saveInlineTags(record)"
                  @keydown.enter="saveInlineTags(record)"
                />
                <div v-else style="cursor: pointer; min-height: 22px" @click="startEditTags(record)">
                  <a-tag v-for="t in (record.tags || [])" :key="t" :color="getAssetTagColor(t)">{{ t }}</a-tag>
                  <span v-if="!record.tags?.length" style="color: #8c8c8c">点击添加标签</span>
                </div>
              </template>
              <template v-if="column.key === 'created_by'">
                <span v-if="record.created_by">{{ record.created_by.username }}</span>
                <span v-else>-</span>
              </template>
              <template v-if="column.key === 'created_at'">
                {{ formatDate(record.created_at) }}
              </template>
              <template v-if="column.key === 'updated_by'">
                <span v-if="record.updated_by">{{ record.updated_by.username }}</span>
                <span v-else>-</span>
              </template>
              <template v-if="column.key === 'updated_at'">
                {{ formatDate(record.updated_at) }}
              </template>
              <template v-if="column.key === 'action'">
                <a-space size="small" class="asset-action-space">
                  <!-- 突出放大的主功能按钮：调试 -->
                  <a-tooltip title="调试接口 (打开编辑与调试工作台)">
                    <a-button type="primary" size="small" ghost class="action-btn-debug" @click="handleEditAsset(record)">
                      <BugOutlined /> 调试
                    </a-button>
                  </a-tooltip>
                  <a-tooltip title="克隆接口资产" v-if="canEditRow(record)">
                    <a-button type="link" size="small" class="action-icon-btn" @click="handleCopyAsset(record)"><CopyOutlined /></a-button>
                  </a-tooltip>
                  <a-tooltip title="复制到我的开发文件夹 / 测试空间">
                    <a-button type="link" size="small" class="action-icon-btn" @click="openCopySpace(record)"><SendOutlined /></a-button>
                  </a-tooltip>
                  <a-tooltip
                    :title="`演进历史 / 版本回滚 (${record.revision_count} 条)`"
                    v-if="space !== 'dev' && (record.revision_count || 0) > 0"
                  >
                    <a-button type="link" size="small" class="action-icon-btn" @click="openAssetRevisionDrawer(record)"><HistoryOutlined /></a-button>
                  </a-tooltip>
                  <a-tooltip title="同步接口" v-if="space !== 'dev'">
                    <a-button type="link" size="small" class="action-icon-btn" @click="handleManualSync(record)"><SyncOutlined /></a-button>
                  </a-tooltip>
                  <a-tooltip title="删除接口" v-if="canEditRow(record)">
                    <a-button type="link" size="small" danger class="action-icon-btn" @click="handleDeleteAsset(record)"><DeleteOutlined /></a-button>
                  </a-tooltip>
                  <a-dropdown :trigger="['click']" v-if="canEditRow(record)">
                    <a-tooltip title="更多排序动作">
                      <a-button type="link" size="small" class="action-icon-btn"><MoreOutlined /></a-button>
                    </a-tooltip>
                    <template #overlay>
                      <a-menu>
                        <a-menu-item key="top" @click="moveAsset(record, 'top')"><VerticalAlignTopOutlined /> 置顶</a-menu-item>
                        <a-menu-item key="up" @click="moveAsset(record, 'up')"><ArrowUpOutlined /> 上移</a-menu-item>
                        <a-menu-item key="down" @click="moveAsset(record, 'down')"><ArrowDownOutlined /> 下移</a-menu-item>
                        <a-menu-item key="bottom" @click="moveAsset(record, 'bottom')"><VerticalAlignBottomOutlined /> 置底</a-menu-item>
                      </a-menu>
                    </template>
                  </a-dropdown>
                </a-space>
              </template>

            </template>
          </a-table>
        </div>
      </a-card>
      </a-layout-content>
    </a-layout>

    <a-modal v-model:open="moduleModalVisible" :title="isCreatingModule ? '新建模块' : '编辑模块'" @ok="handleSaveModule">
      <a-form layout="vertical">
        <a-form-item label="模块名称" required>
          <a-input v-model:value="moduleForm.name" placeholder="请输入模块名称" />
        </a-form-item>
        <a-form-item label="上级模块">
          <a-select v-model:value="moduleForm.parent_id" placeholder="可选父级模块" allow-clear>
            <a-select-option v-for="m in (sidebarMode === 'project' ? modules : allModules)" :key="m.id" :value="m.id">
              {{ m.name }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-form>
    </a-modal>

    <a-modal v-model:open="serviceModalVisible" :title="isCreatingService ? '新建服务' : '编辑服务'" @ok="handleSaveService">
      <a-form layout="vertical">
        <a-form-item label="服务名称" required>
          <a-input v-model:value="serviceForm.name" placeholder="请输入服务名称" />
        </a-form-item>
        <a-form-item label="上级服务">
          <a-select v-model:value="serviceForm.parent_id" placeholder="可选父级服务" allow-clear>
            <a-select-option v-for="s in serviceParentOptions" :key="s.id" :value="s.id">
              {{ s.name }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 文件夹维护弹窗 -->
    <a-modal v-model:open="folderModalVisible" :title="isCreatingFolder ? '新建文件夹' : '编辑文件夹'" @ok="handleSaveFolder">
      <a-form layout="vertical">
        <a-form-item label="文件夹名称" required>
          <a-input v-model:value="folderForm.name" placeholder="请输入文件夹名称" />
        </a-form-item>
        <a-form-item label="上级文件夹">
          <a-tree-select
            v-model:value="folderForm.parent_id"
            :tree-data="myFolderTree"
            :field-names="{ label: 'name', value: 'id', children: 'children' }"
            placeholder="不选则为顶层文件夹"
            allow-clear
            tree-default-expand-all
          />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 新建/编辑项目弹窗(本地自建,webtmux_project_id 为空) -->
    <a-modal v-model:open="projectModalVisible" :title="isCreatingProject ? '新建项目' : '编辑项目'" @ok="handleSaveProject">
      <a-form layout="vertical">
        <a-form-item label="项目名称" required>
          <a-input v-model:value="projectForm.name" placeholder="请输入项目名称" :maxlength="100" />
        </a-form-item>
        <a-form-item label="项目编码" required>
          <a-input v-model:value="projectForm.code" placeholder="字母开头,如 my-project" :maxlength="50" />
        </a-form-item>
        <a-form-item label="项目描述">
          <a-textarea v-model:value="projectForm.description" placeholder="可选" :rows="3" />
        </a-form-item>
        <a-form-item v-if="space === 'test'" style="margin-bottom: 0">
          <a-checkbox v-model:checked="projectForm.isMockSync" :disabled="!!editingSyncSource">
            作为 Mock 接口同步项目（启用 OpenAPI / 需求同步）
            <span v-if="editingSyncSource" style="font-size: 12px; color: rgba(255, 255, 255, 0.45)">
              （已关联同步源，可直接修改下方地址）
            </span>
          </a-checkbox>
          <a-input
            v-if="projectForm.isMockSync"
            v-model:value="projectForm.specUrl"
            placeholder="OpenAPI YAML 地址，如 http://172.16.14.201:3000/openapi.yaml"
            style="margin-top: 8px"
          />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 跨空间复制(复制到我的开发文件夹 / 复制到测试空间) -->
    <a-modal
      v-model:open="copySpaceModalVisible"
      title="复制到其他空间"
      :confirm-loading="copySpaceSaving"
      @ok="handleCopySpace"
    >
      <a-form layout="vertical">
        <a-form-item label="目标空间">
          <a-radio-group v-model:value="copySpaceTarget" button-style="solid">
            <a-radio-button value="dev">开发空间(我的文件夹)</a-radio-button>
            <a-radio-button value="test" v-if="canCopyToTest">测试空间</a-radio-button>
          </a-radio-group>
        </a-form-item>
        <a-form-item v-if="copySpaceTarget === 'dev'" label="目标文件夹">
          <a-tree-select
            v-model:value="copySpaceFolderId"
            :tree-data="myFolderTree"
            :field-names="{ label: 'name', value: 'id', children: 'children' }"
            placeholder="请选择文件夹"
            show-search
            tree-node-filter-prop="name"
            tree-default-expand-all
          />
        </a-form-item>
        <template v-else>
          <a-form-item label="目标项目(不选则沿用源)">
            <a-select v-model:value="copySpaceProjectId" placeholder="不选则沿用源项目" allow-clear>
              <a-select-option v-for="p in projects" :key="p.id" :value="p.id">{{ p.name }}</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="目标模块(不选则沿用源)">
            <a-select v-model:value="copySpaceModuleId" placeholder="不选则沿用源模块" allow-clear>
              <a-select-option v-for="m in allModules" :key="m.id" :value="m.id">{{ m.name }}</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="目标服务(不选则沿用源)">
            <a-select v-model:value="copySpaceServiceId" placeholder="不选则沿用源服务" allow-clear>
              <a-select-option v-for="s in allServices" :key="s.id" :value="s.id">{{ s.name }}</a-select-option>
            </a-select>
          </a-form-item>
        </template>
      </a-form>
    </a-modal>

    <!-- 导入系统标准 JSON -->
    <a-modal
      v-model:open="importStandardVisible"
      title="导入接口资产（系统标准 JSON）"
      width="500px"
      ok-text="选择 JSON 文件并导入"
      cancel-text="取消"
      @ok="triggerStandardImportFile"
    >
      <a-alert
        type="info"
        show-icon
        message="文件格式说明"
        description="仅支持导入本系统「导出 JSON」功能生成的标准接口资产 JSON 文件（.json）。导入后将自动归入当前正在查看的文件夹 / 项目 / 模块 / 服务下；如需导入 Apifox 数据，请使用「导入 Apifox」。"
      />
    </a-modal>

    <!-- 导入 Apifox(开发空间我的文件夹) -->
    <a-modal
      v-model:open="apifoxImportVisible"
      title="导入 Apifox"
      :confirm-loading="apifoxSaving"
      @ok="apifoxFileInput?.click()"
      ok-text="选择文件并导入"
    >
      <a-form layout="vertical">
        <a-form-item label="目标文件夹">
          <a-tree-select
            v-model:value="apifoxFolderId"
            :tree-data="myFolderTree"
            :field-names="{ label: 'name', value: 'id', children: 'children' }"
            placeholder="默认导入到默认文件夹"
            show-search
            tree-node-filter-prop="name"
            tree-default-expand-all
            allow-clear
          />
        </a-form-item>
        <a-form-item label="基础域名(可选)">
          <a-input v-model:value="apifoxBaseUrl" placeholder="例如 https://api.example.com,填了拼到接口路径前" />
        </a-form-item>
        <a-form-item label="Apifox 导出文件(.json)">
          <input ref="apifoxFileInput" type="file" accept=".json,application/json" style="display: none" @change="onApifoxFileChange" />
          <a-upload :show-upload-list="false" :before-upload="() => false" @click.prevent />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 合入基线(测试空间 → 基线空间) -->
    <a-modal
      v-model:open="mergeModalVisible"
      title="合入基线"
      :confirm-loading="mergeSaving"
      @ok="handleMergeConfirm"
    >
      <div style="margin-bottom: 8px; color: #8c8c8c; font-size: 12px">
        勾选要合入基线的接口:新增项将在基线新建,改过项将覆盖对应基线资产。
      </div>
      <div v-for="it in mergeItems" :key="it.asset_id" style="padding: 6px 0; border-bottom: 1px solid #f0f0f0">
        <a-checkbox v-model:checked="it.checked">
          <span>{{ it.name }}</span>
          <a-tag v-if="it.action === 'create'" color="green" style="margin-left: 8px">新增到基线</a-tag>
          <a-tag v-else color="blue" style="margin-left: 8px">更新基线{{ it.baseline_name ? '·' + it.baseline_name : '' }}</a-tag>
        </a-checkbox>
      </div>
    </a-modal>

    <!-- 批量维护标签 -->
    <a-modal
      v-model:open="batchTagModalVisible"
      title="批量维护标签"
      :confirm-loading="batchTagSaving"
      @ok="handleConfirmBatchTag"
    >
      <a-form layout="vertical">
        <a-form-item label="操作">
          <a-radio-group v-model:value="batchTagMode" button-style="solid" @change="batchTagDraft = []">
            <a-radio-button value="add">添加标签</a-radio-button>
            <a-radio-button value="remove">移除标签</a-radio-button>
          </a-radio-group>
        </a-form-item>
        <a-form-item :label="batchTagMode === 'add' ? '要添加的标签(可多选/输入新标签)' : '要移除的标签(仅列出勾选接口已有的标签)'">
          <a-select
            v-model:value="batchTagDraft"
            mode="tags"
            :options="batchTagMode === 'add' ? presetTagOptions : selectedAssetsTagOptions"
            show-search
            allow-clear
            style="width: 100%"
            :placeholder="batchTagMode === 'add' ? '选择或输入新标签' : '选择要移除的标签'"
          />
        </a-form-item>
        <div style="color: #8c8c8c; font-size: 12px">
          将对已勾选的 {{ selectedAssetIds.length }} 个接口生效。
        </div>
      </a-form>
    </a-modal>

    <!-- 批量注入脚本 -->
    <a-modal v-model:open="batchInjectScriptVisible" title="批量注入脚本" width="min(680px, 94vw)" :confirm-loading="batchInjectScriptSaving" @ok="confirmBatchInjectScript">
      <p style="color: #8c8c8c; font-size: 12px; margin-bottom: 8px">已选中 {{ selectedAssetIds.length }} 个接口,将写入其前置/后置脚本(Python)。</p>
      <a-form layout="vertical">
        <a-form-item label="脚本类型">
          <a-radio-group v-model:value="batchInjectScriptType">
            <a-radio value="pre">前置脚本</a-radio>
            <a-radio value="post">后置脚本</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item>
          <template #label>
            <div style="display: flex; align-items: center; justify-content: space-between; width: 100%; gap: 8px">
              <span>从预设脚本选择（支持多选，自动整理 import 置顶）</span>
              <a-button type="link" size="small" style="padding: 0" @click="openPresetScriptsDrawer">
                <CodeOutlined /> 管理预设脚本
              </a-button>
            </div>
          </template>
          <a-select
            :value="batchInjectSelectedPresetIds"
            mode="multiple"
            allow-clear
            show-search
            option-filter-prop="label"
            :loading="loadingInjectPresetScripts"
            placeholder="可选：按顺序勾选 1 个或多个预设脚本自动填充下方代码"
            style="width: 100%"
            @change="(val: any) => onBatchPresetSelectionChange(val || [])"
          >
            <a-select-opt-group v-if="space === 'dev' && batchInjectPresetGroups.myDev.length > 0" label="我的开发脚本">
              <a-select-option v-for="s in batchInjectPresetGroups.myDev" :key="s.id" :value="s.id" :label="s.name">
                {{ s.name }}
                <span v-if="s.description" style="color: #8c8c8c; font-size: 12px"> - {{ s.description }}</span>
              </a-select-option>
            </a-select-opt-group>
            <a-select-opt-group v-if="batchInjectPresetGroups.testPublic.length > 0" label="测试空间公共脚本">
              <a-select-option v-for="s in batchInjectPresetGroups.testPublic" :key="s.id" :value="s.id" :label="s.name">
                {{ s.name }}
                <span v-if="s.description" style="color: #8c8c8c; font-size: 12px"> - {{ s.description }}</span>
              </a-select-option>
            </a-select-opt-group>
          </a-select>
        </a-form-item>
        <a-form-item label="注入方式">
          <a-radio-group v-model:value="batchInjectScriptMode">
            <a-radio value="overwrite">覆盖(替换原有脚本)</a-radio>
            <a-radio value="append">追加(保留原脚本,末尾追加)</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item label="脚本内容（可微调）">
          <a-textarea v-model:value="batchInjectScriptDraft" :rows="10" placeholder="Python 脚本,例如生成时间戳/nonce/签名等动态请求头" style="font-family: monospace; font-size: 12px" @input="batchInjectDraftDirty = true" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 预设脚本管理抽屉 -->
    <PresetScriptManagerDrawer
      v-model:open="presetScriptsDrawerVisible"
      :space="space"
      @changed="loadInjectPresetScripts"
    />

    <!-- 外部 OpenAPI / Mock 平台接口同步中心抽屉 -->
    <ApiSyncCenterDrawer
      v-model:open="syncCenterDrawerVisible"
      :project-id="['all', 'none'].includes(selectedProjectId) ? undefined : selectedProjectId"
      :project-name="currentSyncProjectName"
      :space="space"
      @synced="handleAfterSyncCompleted"
    />

    <!-- 单接口演进历史与一键回滚抽屉 -->
    <AssetRevisionDrawer
      v-model:open="revisionDrawerVisible"
      :asset-id="editingAsset?.id"
      :asset-name="editingAsset?.name"
      @rolled-back="handleAfterAssetRolledBack"
    />

    <!-- 一键 Mock 契约异常矩阵验证弹窗 -->
    <MockMatrixModal
      :open="mockMatrixVisible"
      @update:open="(v: boolean) => { mockMatrixVisible = v; if (!v) mockMatrixSingleAssetId = null }"
      :asset-ids="mockMatrixSingleAssetId ? [mockMatrixSingleAssetId] : selectedAssetIds"
      :environment-id="selectedEnvId"
      :default-base-url="mockDebugUrl"
      :can-apply-assertions="Boolean(mockMatrixSingleAssetId)"
      @apply-assertions="applyExtractedAssertions"
    />

    <!-- AI 自动编排与自愈测试弹窗（阶段 3） -->
    <AiAutoTestModal
      v-model:open="aiAutoTestVisible"
      :asset-ids="selectedAssetIds.length ? selectedAssetIds : assets.map((a: any) => a.id)"
      :project-id="selectedProjectId === 'all' || selectedProjectId === 'none' ? undefined : selectedProjectId"
      :space="space"
      :default-env-id="selectedEnvId"
      :scope-type="aiAutoTestContext.scopeType"
      :scope-id="aiAutoTestContext.scopeId"
      :scope-label="aiAutoTestContext.scopeLabel"
      @saved="loadAssets"
    />

    <!-- 批量维护(版本/项目/服务/模块) -->
    <a-modal
      v-model:open="batchMaintainVisible"
      title="批量维护(版本/项目/服务/模块)"
      :confirm-loading="batchMaintainSaving"
      @ok="handleConfirmBatchMaintain"
    >
      <a-form layout="vertical">
        <a-form-item label="版本(留空则不修改)">
          <a-input v-model:value="batchMaintainDraft.version" placeholder="如:v1.0.0" allow-clear />
        </a-form-item>
        <a-form-item label="所属项目">
          <a-space style="width: 100%">
            <a-select
              v-model:value="batchMaintainDraft.project_id"
              :options="projectOptions"
              :disabled="batchMaintainDraft.clear_project"
              show-search
              option-filter-prop="label"
              placeholder="留空不修改"
              allow-clear
              style="min-width: 260px"
            />
            <a-checkbox v-model:checked="batchMaintainDraft.clear_project">置空(改为全局)</a-checkbox>
          </a-space>
        </a-form-item>
        <a-form-item label="所属模块">
          <a-space style="width: 100%">
            <a-tree-select
              v-model:value="batchMaintainDraft.module_id"
              :tree-data="moduleTree"
              :field-names="{ label: 'name', value: 'id', children: 'children' }"
              :disabled="batchMaintainDraft.clear_module"
              placeholder="留空不修改"
              allow-clear
              show-search
              tree-node-filter-prop="name"
              tree-default-expand-all
              style="min-width: 260px"
            />
            <a-checkbox v-model:checked="batchMaintainDraft.clear_module">置空(未分类)</a-checkbox>
          </a-space>
        </a-form-item>
        <a-form-item label="所属服务">
          <a-space style="width: 100%">
            <a-tree-select
              v-model:value="batchMaintainDraft.service_id"
              :tree-data="serviceTree"
              :field-names="{ label: 'name', value: 'id', children: 'children' }"
              :disabled="batchMaintainDraft.clear_service"
              placeholder="留空不修改"
              allow-clear
              show-search
              tree-node-filter-prop="name"
              tree-default-expand-all
              style="min-width: 260px"
            />
            <a-checkbox v-model:checked="batchMaintainDraft.clear_service">置空(未分类)</a-checkbox>
          </a-space>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 批量调试结果 -->
    <a-modal v-model:open="batchResultVisible" title="批量调试结果" width="720px" :footer="null">
      <div style="margin-bottom: 16px; display: flex; gap: 16px">
        <a-statistic title="总计" :value="batchResult.total" />
        <a-statistic title="通过" :value="batchResult.passed" :value-style="{ color: '#52c41a' }" />
        <a-statistic title="失败" :value="batchResult.failed" :value-style="{ color: '#ff4d4f' }" />
      </div>
      <a-table
        :columns="[
          { title: '接口名称', dataIndex: 'asset_name', key: 'name', ellipsis: true },
          { title: '用例名称', dataIndex: 'case_name', key: 'case_name', ellipsis: true },
          { title: '状态', key: 'status', width: 100 },
          { title: '状态码', dataIndex: 'status_code', key: 'code', width: 80 },
          { title: '耗时', key: 'time', width: 100 },
          { title: '错误信息', dataIndex: 'error', key: 'error', ellipsis: true },
        ]"
        :data-source="batchResult.results"
        row-key="asset_id"
        size="small"
        :scroll="{ y: 400, x: 'max-content' }"
        :pagination="false"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'status'">
            <a-tag :color="record.status === 'success' ? 'success' : 'error'">
              {{ record.status === 'success' ? '✅ 通过' : '❌ 失败' }}
            </a-tag>
          </template>
          <template v-if="column.key === 'time'">
            {{ record.duration_ms }}ms
          </template>
        </template>
      </a-table>
    </a-modal>

    <!-- 编辑/调试一体抽屉 -->
    <a-drawer
      :open="editDrawerVisible"
      :title="(editingAsset ? (space === 'dev' ? '接口调试：' : '编辑 / 调试：') + (assetForm.name || editingAsset.name) : '新建接口') + (assetForm.protocol_type === 'mqtt' ? ' [MQTT]' : ' [HTTP]')"
      placement="right"
      :width="1320"
      :maskClosable="false"
      @close="handleCloseEditDrawer"
    >
      <div style="display: flex; gap: 16px; height: 100%; overflow: hidden">
      <!-- 左侧：编辑表单 -->
      <div style="flex: 1; min-width: 0; overflow-y: auto; padding-right: 8px">
      <a-alert
        v-if="editingAsset && isAssetDeprecated(editingAsset)"
        type="warning"
        show-icon
        banner
        message="该接口已标记为「已废弃 / 下线」（同步绑定或标签记录），请注意核对是否仍需调试或从场景中移除。"
        style="margin-bottom: 10px"
      />
      <div style="margin-bottom: 12px; display: flex; align-items: center; gap: 8px">
        <a-radio-group v-model:value="editViewMode" @change="onEditViewModeChange" size="small" button-style="solid">
          <a-radio-button value="form">表单</a-radio-button>
          <a-radio-button value="json">JSON</a-radio-button>
        </a-radio-group>
        <span style="font-size: 11px; color: #8c8c8c">JSON 与「导出」结构一致,不含归属(id/项目/模块/服务)</span>
      </div>
      <a-form v-if="editViewMode === 'form'" layout="vertical">

        <!-- 开发空间：元数据提示栏（极简、不占调试空间，支持 Hover 气泡查看与展开编辑） -->
        <div v-if="space === 'dev'" class="dev-meta-bar">
          <div class="dev-meta-main">
            <div class="dev-meta-name-box">
              <span class="dev-meta-label">接口名称:</span>
              <a-input v-model:value="assetForm.name" placeholder="如：登录接口" size="small" style="font-weight: 600; width: 220px" />
            </div>
            <div class="dev-meta-badges">
              <a-tag v-if="assetForm.case_type" :color="caseTypeColor[assetForm.case_type]" style="margin: 0">
                {{ caseTypeLabel[assetForm.case_type] }}
              </a-tag>
              <a-tag v-if="assetForm.case_name" color="blue" :title="'用例: ' + assetForm.case_name" style="margin: 0; max-width: 140px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap">
                {{ assetForm.case_name }}
              </a-tag>
              <a-tag v-if="assetForm.version" color="cyan" :title="'版本: ' + assetForm.version" style="margin: 0">
                {{ assetForm.version }}
              </a-tag>
              <a-tag v-if="assetForm.folder_id" color="orange" :title="'所属文件夹: ' + getFolderPath(assetForm.folder_id)" style="margin: 0">
                📁 {{ getFolderPath(assetForm.folder_id) }}
              </a-tag>

              <!-- 元数据信息提示 Popover -->
              <a-popover
                v-model:open="devMetaPopoverOpen"
                trigger="hover"
                placement="bottomLeft"
                overlayClassName="dev-meta-popover"
                :getPopupContainer="getBodyEl"
                :mouseEnterDelay="0.08"
                :mouseLeaveDelay="0.2"
              >
                <template #content>
                  <div class="dev-meta-card" @click.stop>
                    <div class="dev-meta-card-header">
                      <InfoCircleOutlined style="color: #38bdf8" />
                      <span class="dev-meta-card-title">接口元数据提示 (开发调试参考)</span>
                    </div>
                    <div class="dev-meta-detail-grid">
                      <div class="meta-item"><span class="meta-k">版本:</span><span class="meta-v">{{ assetForm.version || '未设置' }}</span></div>
                      <div class="meta-item">
                        <span class="meta-k">所属项目:</span>
                        <span class="meta-v">
                          <template v-if="assetForm.project_ids?.length">
                            <a-tag v-for="pid in assetForm.project_ids" :key="pid" color="blue" size="small">{{ getProjectName(pid) || pid }}</a-tag>
                          </template>
                          <template v-else>全局接口</template>
                        </span>
                      </div>
                      <div class="meta-item"><span class="meta-k">所属模块:</span><span class="meta-v">{{ getModuleNameByAsset(editingAsset || assetForm) || '未归类' }}</span></div>
                      <div class="meta-item"><span class="meta-k">所属服务:</span><span class="meta-v">{{ getServiceNameByAsset(editingAsset || assetForm) || '未归类' }}</span></div>
                      <div class="meta-item" v-if="space === 'dev'"><span class="meta-k">所属文件夹:</span><span class="meta-v">{{ getFolderPath(assetForm.folder_id) }}</span></div>
                      <div class="meta-item"><span class="meta-k">用例类型:</span><span class="meta-v">{{ caseTypeLabel[assetForm.case_type] || '未设置' }}</span></div>
                      <div class="meta-item"><span class="meta-k">用例名称:</span><span class="meta-v">{{ assetForm.case_name || '未设置' }}</span></div>
                      <div class="meta-item full"><span class="meta-k">用例描述:</span><span class="meta-v">{{ assetForm.case_description || '无描述' }}</span></div>
                      <div class="meta-item full" v-if="assetForm.tags?.length">
                        <span class="meta-k">标签:</span>
                        <span class="meta-v">
                          <a-tag v-for="t in assetForm.tags" :key="t" :color="getAssetTagColor(t)" size="small">{{ t }}</a-tag>
                        </span>
                      </div>
                      <div class="meta-item full" v-if="assetForm.requirement_titles?.length">
                        <span class="meta-k">关联需求:</span>
                        <span class="meta-v">
                          <a-tag v-for="rt in assetForm.requirement_titles" :key="rt" color="geekblue" size="small">{{ rt }}</a-tag>
                        </span>
                      </div>
                    </div>
                  </div>
                </template>
                <span
                  class="dev-meta-info-trigger"
                  @click.stop="devMetaPopoverOpen = !devMetaPopoverOpen"
                >
                  <InfoCircleOutlined style="color: #38bdf8" />
                  <span>元数据提示</span>
                </span>
              </a-popover>

              <a-button
                v-if="editingAsset && (editingAsset.revision_count || 0) > 0"
                type="link"
                size="small"
                style="padding: 0 4px"
                @click="revisionDrawerVisible = true"
              >
                <HistoryOutlined /> 演进历史 ({{ editingAsset.revision_count }})
              </a-button>

              <a-button
                v-if="!editingAsset || canEditRow(editingAsset)"
                type="link"
                size="small"
                class="dev-meta-edit-btn"
                @click="showDevMetaEdit = !showDevMetaEdit"
              >
                {{ showDevMetaEdit ? '收起属性 ▴' : '修改属性 ▾' }}
              </a-button>
            </div>
          </div>

          <!-- 备注输入行（直接外显，方便开发记录描述与调试笔记） -->
          <div class="dev-remark-row">
            <span class="dev-remark-label">备注:</span>
            <a-textarea
              v-model:value="assetForm.remark"
              :auto-size="{ minRows: 1, maxRows: 3 }"
              placeholder="记录接口调试说明、依赖关系、测试上下文等备注描述..."
              size="small"
              allow-clear
              :disabled="editingAsset && !canEditRow(editingAsset)"
              class="dev-remark-input"
            />
          </div>

          <!-- 可折叠编辑面板 (默认收起，不含备注，因为备注已直接外显) -->
          <div v-show="showDevMetaEdit" class="dev-meta-drawer-edit-panel">
            <a-row :gutter="12">
              <a-col :span="8">
                <a-form-item label="版本" size="small">
                  <a-input v-model:value="assetForm.version" placeholder="如:v1.0.0" size="small" allow-clear />
                </a-form-item>
              </a-col>
              <a-col :span="8">
                <a-form-item label="所属项目" size="small">
                  <a-select
                    v-model:value="assetForm.project_ids"
                    mode="multiple"
                    max-tag-count="responsive"
                    :options="projectOptions"
                    show-search
                    option-filter-prop="label"
                    placeholder="全局接口(支持多选)"
                    allow-clear
                    size="small"
                  />
                </a-form-item>
              </a-col>
              <a-col :span="8">
                <a-form-item label="所属模块" size="small">
                  <a-tree-select v-model:value="assetForm.module_id" :tree-data="moduleTree" :field-names="{ label: 'name', value: 'id', children: 'children' }" placeholder="选择模块" allow-clear show-search tree-node-filter-prop="name" tree-default-expand-all size="small" />
                </a-form-item>
              </a-col>
              <a-col :span="8">
                <a-form-item label="所属服务" size="small">
                  <a-tree-select v-model:value="assetForm.service_id" :tree-data="serviceTree" :field-names="{ label: 'name', value: 'id', children: 'children' }" placeholder="选择服务" allow-clear show-search tree-node-filter-prop="name" tree-default-expand-all size="small" />
                </a-form-item>
              </a-col>
              <a-col :span="8">
                <a-form-item label="所属文件夹" size="small">
                  <a-tree-select v-model:value="assetForm.folder_id" :tree-data="myFolderTree" :field-names="{ label: 'name', value: 'id', children: 'children' }" placeholder="未归类" allow-clear show-search tree-node-filter-prop="name" tree-default-expand-all size="small" />
                </a-form-item>
              </a-col>
              <a-col :span="8">
                <a-form-item label="用例类型" size="small">
                  <a-select v-model:value="assetForm.case_type" allow-clear placeholder="用例类型" size="small">
                    <a-select-option v-for="(label, key) in caseTypeLabel" :key="key" :value="key">
                      <a-tag :color="caseTypeColor[key]">{{ label }}</a-tag>
                    </a-select-option>
                  </a-select>
                </a-form-item>
              </a-col>
              <a-col :span="8">
                <a-form-item label="用例名称" size="small">
                  <a-input v-model:value="assetForm.case_name" placeholder="用例名称" size="small" />
                </a-form-item>
              </a-col>
              <a-col :span="16">
                <a-form-item label="用例描述" size="small">
                  <a-input v-model:value="assetForm.case_description" placeholder="用例测试场景说明" size="small" />
                </a-form-item>
              </a-col>
              <a-col :span="24">
                <a-form-item label="标签" size="small">
                  <a-select v-model:value="assetForm.tags" mode="tags" :options="presetTagOptions" show-search placeholder="选择或输入标签" size="small" style="width: 100%" />
                </a-form-item>
              </a-col>
              <a-col :span="24">
                <a-form-item label="关联需求" size="small">
                  <a-select v-model:value="assetForm.requirement_titles" mode="tags" :options="presetRequirementOptions" show-search placeholder="选择已有需求或输入需求名称回车" size="small" style="width: 100%" />
                </a-form-item>
              </a-col>
            </a-row>
          </div>
        </div>

        <!-- 非开发空间（测试空间、基线等）：完整直接展示元数据表单 -->
        <template v-else>
          <a-row :gutter="16">
            <a-col :span="8">
              <a-form-item label="接口名称" required>
                <a-input v-model:value="assetForm.name" placeholder="如：登录接口" />
              </a-form-item>
            </a-col>
            <a-col :span="8">
              <a-form-item label="版本">
                <a-input v-model:value="assetForm.version" placeholder="如:v1.0.0" allow-clear />
              </a-form-item>
            </a-col>
            <a-col :span="8">
              <a-form-item label="所属项目">
                <a-select
                  v-model:value="assetForm.project_ids"
                  mode="multiple"
                  max-tag-count="responsive"
                  :options="projectOptions"
                  show-search
                  option-filter-prop="label"
                  placeholder="不选则为全局接口(支持多选)"
                  allow-clear
                />
              </a-form-item>
            </a-col>
            <a-col :span="8">
              <a-form-item label="所属模块">
                <a-tree-select
                  v-model:value="assetForm.module_id"
                  :tree-data="moduleTree"
                  :field-names="{ label: 'name', value: 'id', children: 'children' }"
                  placeholder="选择所属模块"
                  allow-clear
                  show-search
                  tree-node-filter-prop="name"
                  tree-default-expand-all
                />
              </a-form-item>
            </a-col>
            <a-col :span="8">
              <a-form-item label="所属服务">
                <a-tree-select
                  v-model:value="assetForm.service_id"
                  :tree-data="serviceTree"
                  :field-names="{ label: 'name', value: 'id', children: 'children' }"
                  placeholder="选择所属服务"
                  allow-clear
                  show-search
                  tree-node-filter-prop="name"
                  tree-default-expand-all
                />
              </a-form-item>
            </a-col>
            <a-col :span="8">
              <a-form-item>
                <template #label>
                  用例类型
                  <a-tooltip title="正向/反向/边界/异常,用于分类与筛选">
                    <InfoCircleOutlined style="color: #8c8c8c; cursor: help; margin-left: 4px" />
                  </a-tooltip>
                </template>
                <a-select v-model:value="assetForm.case_type" allow-clear placeholder="选择用例类型">
                  <a-select-option v-for="(label, key) in caseTypeLabel" :key="key" :value="key">
                    <a-tag :color="caseTypeColor[key]">{{ label }}</a-tag>
                  </a-select-option>
                </a-select>
              </a-form-item>
            </a-col>
          </a-row>

          <a-row :gutter="16">
            <a-col :span="8">
              <a-form-item>
                <template #label>
                  用例名称
                  <a-tooltip title="区分同一个接口下的多条用例(正向/反向/边界/异常等),不影响接口名称本身">
                    <InfoCircleOutlined style="color: #8c8c8c; cursor: help; margin-left: 4px" />
                  </a-tooltip>
                </template>
                <a-input v-model:value="assetForm.case_name" placeholder="如：反向-nickname参数类型错误" />
              </a-form-item>
            </a-col>
            <a-col :span="16">
              <a-form-item label="用例描述">
                <a-input v-model:value="assetForm.case_description" placeholder="补充说明这条用例测的是什么场景" />
              </a-form-item>
            </a-col>
          </a-row>

          <a-form-item label="备注" help="补充接口的依赖关系、调试注意事项等说明,方便后续维护人员了解接口上下文">
            <a-textarea v-model:value="assetForm.remark" :rows="3" placeholder="如：依赖登录接口返回的 token；需先在 XX 环境准备 XX 数据" allow-clear />
          </a-form-item>

          <a-form-item label="标签" help="自定义标签,如“猫眼用例”“回归用例”,用于筛选和场景编排/自愈/压测按标签批量选目标">
            <a-select v-model:value="assetForm.tags" mode="tags" :options="presetTagOptions" show-search placeholder="选择或输入后回车添加标签" style="width: 100%" />
          </a-form-item>

          <a-form-item label="关联需求" help="可关联多个需求（Mock 同步会自动写入，也可手动补充；合入基线时自动保留历史并集）">
            <a-select v-model:value="assetForm.requirement_titles" mode="tags" :options="presetRequirementOptions" show-search placeholder="选择已有需求或输入新需求名回车" style="width: 100%" />
          </a-form-item>
        </template>

        <!-- 一体化请求地址栏 (Postman / Apifox 风格) -->
        <div v-if="assetForm.protocol_type === 'http'" class="unified-request-bar">
          <div class="req-protocol-tag">HTTP</div>
          <a-select v-model:value="assetForm.method" class="req-method-select">
            <a-select-option v-for="m in ['GET','POST','PUT','DELETE','PATCH']" :key="m" :value="m">
              <span class="method-badge-option" :class="'method-text-' + m.toLowerCase()">{{ m }}</span>
            </a-select-option>
          </a-select>
          <a-input
            v-model:value="assetForm.url"
            class="req-url-input"
            placeholder="https://api.example.com/endpoint"
            allow-clear
          >
            <template #suffix>
              <a-checkbox v-model:checked="assetForm.verify_ssl" class="req-ssl-checkbox">SSL 校验</a-checkbox>
            </template>
          </a-input>
          <a-button type="primary" class="req-send-btn" :loading="debugSending" @click="handleEditDrawerSendDebug">
            <SendOutlined /> 发送
          </a-button>
        </div>
        <div v-else class="unified-request-bar">
          <div class="req-protocol-tag">MQTT</div>
          <div style="flex: 1; font-size: 12px; color: rgba(255,255,255,0.65); display: flex; align-items: center; padding-left: 8px">
            MQTT 物联网协议（请在下方配置 Broker 地址、Topic 及 Payload）
          </div>
          <a-button type="primary" class="req-send-btn" :loading="debugSending" @click="handleEditDrawerSendDebug">
            <SendOutlined /> 执行
          </a-button>
        </div>

        <!-- 请求配置 Tabs -->
        <a-tabs size="small" v-if="assetForm.protocol_type === 'http'" class="req-config-tabs">
          <a-tab-pane key="headers">
            <template #tab>
              <span>Headers</span>
              <span v-if="assetForm.headers.filter(h => h.key).length" class="req-tab-badge">
                {{ assetForm.headers.filter(h => h.key).length }}
              </span>
            </template>
            <div v-for="(p, i) in assetForm.headers" :key="i" style="display:flex;gap:8px;margin-bottom:6px">
              <a-input v-model:value="p.key" placeholder="Key" style="flex:1" size="small" />
              <a-input v-model:value="p.value" placeholder="Value" style="flex:1" size="small" />
              <a-button type="text" danger size="small" @click="assetForm.headers.splice(i, 1)"><DeleteOutlined /></a-button>
            </div>
            <a-button size="small" @click="assetForm.headers.push({ key: '', value: '' })"><PlusOutlined /> 添加 Header</a-button>
          </a-tab-pane>

          <a-tab-pane key="params">
            <template #tab>
              <span>Query Params</span>
              <span v-if="assetForm.params.filter(p => p.key).length" class="req-tab-badge">
                {{ assetForm.params.filter(p => p.key).length }}
              </span>
            </template>
            <div v-for="(p, i) in assetForm.params" :key="i" style="display:flex;gap:8px;margin-bottom:6px">
              <a-input v-model:value="p.key" placeholder="Key" style="flex:1" size="small" />
              <a-input v-model:value="p.value" placeholder="Value" style="flex:1" size="small" />
              <a-button type="text" danger size="small" @click="assetForm.params.splice(i, 1)"><DeleteOutlined /></a-button>
            </div>
            <a-button size="small" @click="assetForm.params.push({ key: '', value: '' })"><PlusOutlined /> 添加 Param</a-button>
          </a-tab-pane>

          <a-tab-pane key="body">
            <template #tab>
              <span>Body</span>
              <span v-if="assetForm.body_type !== 'none'" class="req-tab-dot"></span>
            </template>
            <a-radio-group v-model:value="assetForm.body_type" size="small" style="margin-bottom: 8px">
              <a-radio-button value="none">none</a-radio-button>
              <a-radio-button value="form">form-data</a-radio-button>
              <a-radio-button value="multipart">文件上传</a-radio-button>
              <a-radio-button value="json">JSON</a-radio-button>
              <a-radio-button value="raw">Raw</a-radio-button>
            </a-radio-group>

            <a-textarea
              v-if="assetForm.body_type === 'json' || assetForm.body_type === 'raw'"
              v-model:value="assetForm.body"
              placeholder="请求体内容"
              :rows="4"
              style="font-family: monospace; font-size: 12px"
            />

            <div v-if="assetForm.body_type === 'form'" class="kv-editor" style="margin-top: 8px">
              <div v-for="(p, i) in assetForm.body_form" :key="i" style="display:flex;gap:8px;margin-bottom:6px">
                <a-input v-model:value="p.key" placeholder="Key" style="flex:1" size="small" />
                <a-input v-model:value="p.value" placeholder="Value" style="flex:1" size="small" />
                <a-button type="text" danger size="small" @click="assetForm.body_form.splice(i, 1)"><DeleteOutlined /></a-button>
              </div>
              <a-button size="small" @click="assetForm.body_form.push({ key: '', value: '' })"><PlusOutlined /> 添加表单项</a-button>
            </div>

            <template v-if="assetForm.body_type === 'multipart'">
              <div style="font-size: 12px; color: #8c8c8c; margin-top: 8px">文本字段</div>
              <div class="kv-editor" style="margin-top: 4px">
                <div v-for="(p, i) in assetForm.body_form" :key="i" style="display:flex;gap:8px;margin-bottom:6px">
                  <a-input v-model:value="p.key" placeholder="Key" style="flex:1" size="small" />
                  <a-input v-model:value="p.value" placeholder="Value" style="flex:1" size="small" />
                  <a-button type="text" danger size="small" @click="assetForm.body_form.splice(i, 1)"><DeleteOutlined /></a-button>
                </div>
                <a-button size="small" @click="assetForm.body_form.push({ key: '', value: '' })"><PlusOutlined /> 添加表单项</a-button>
              </div>
              <div style="font-size: 12px; color: #8c8c8c; margin-top: 12px">文件字段</div>
              <div class="kv-editor" style="margin-top: 4px">
                <div v-for="(f, i) in assetForm.body_files" :key="i" style="display:flex;gap:8px;margin-bottom:6px;align-items:center">
                  <a-input v-model:value="f.key" placeholder="字段名,如 file" size="small" style="width: 140px" />
                  <a-upload :show-upload-list="false" :before-upload="(file: File) => handleUploadBodyFile(f, file)">
                    <a-button size="small" :loading="f.uploading"><UploadOutlined /> {{ f.filename || '选择文件' }}</a-button>
                  </a-upload>
                  <a-button type="text" danger size="small" @click="assetForm.body_files.splice(i, 1)"><DeleteOutlined /></a-button>
                </div>
                <a-button size="small" @click="assetForm.body_files.push({ key: '' })"><PlusOutlined /> 添加文件字段</a-button>
              </div>
            </template>
          </a-tab-pane>

          <a-tab-pane key="pre-script">
            <template #tab>
              <span>前置脚本</span>
              <span v-if="assetForm.pre_script && assetForm.pre_script.trim()" class="req-tab-dot"></span>
            </template>
            <div v-if="space !== 'baseline' && canWriteSpace" style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-bottom: 8px">
              <a-select
                v-model:value="singlePrePresetIds"
                mode="multiple"
                size="small"
                allow-clear
                show-search
                option-filter-prop="label"
                placeholder="选择前置预设脚本（可多选）"
                style="flex: 1; min-width: 220px"
              >
                <a-select-opt-group v-if="space === 'dev' && singlePrePresetGroups.myDev.length > 0" label="我的开发脚本">
                  <a-select-option v-for="s in singlePrePresetGroups.myDev" :key="s.id" :value="s.id" :label="s.name">{{ s.name }}</a-select-option>
                </a-select-opt-group>
                <a-select-opt-group v-if="singlePrePresetGroups.testPublic.length > 0" label="测试空间公共脚本">
                  <a-select-option v-for="s in singlePrePresetGroups.testPublic" :key="s.id" :value="s.id" :label="s.name">{{ s.name }}</a-select-option>
                </a-select-opt-group>
              </a-select>
              <a-button size="small" :disabled="!singlePrePresetIds.length" @click="applyPresetToSingleAsset('pre', 'overwrite')">覆盖插入</a-button>
              <a-button size="small" :disabled="!singlePrePresetIds.length" @click="applyPresetToSingleAsset('pre', 'append')">追加插入</a-button>
              <a-button type="link" size="small" style="padding: 0" @click="openPresetScriptsDrawer">管理预设</a-button>
            </div>
            <a-textarea v-model:value="assetForm.pre_script" :rows="8" placeholder="# 例如：生成时间戳\nimport time\nvariables['timestamp'] = str(int(time.time()))" style="font-family: monospace; font-size: 12px" />
          </a-tab-pane>

          <a-tab-pane key="assertions">
            <template #tab>
              <span>断言</span>
              <span v-if="assetForm.assertions.length" class="req-tab-badge">
                {{ assetForm.assertions.length }}
              </span>
            </template>
            <div class="kv-editor">
              <div v-for="(a, i) in assetForm.assertions" :key="i" style="display:flex;gap:8px;margin-bottom:6px;align-items:center">
                <a-checkbox v-model:checked="a.enabled" />
                <a-input v-model:value="a.field" placeholder="字段 (status_code)" size="small" style="width:35%" />
                <a-select v-model:value="a.operator" size="small" style="width:100px">
                  <a-select-option value="eq">等于</a-select-option>
                  <a-select-option value="ne">不等于</a-select-option>
                  <a-select-option value="contains">包含</a-select-option>
                  <a-select-option value="not_contains">不包含</a-select-option>
                  <a-select-option value="gt">大于</a-select-option>
                  <a-select-option value="lt">小于</a-select-option>
                  <a-select-option value="exists">存在</a-select-option>
                  <a-select-option value="not_exists">不存在</a-select-option>
                  <a-select-option value="is_null">为null</a-select-option>
                  <a-select-option value="not_null">非null</a-select-option>
                  <a-select-option value="is_empty">为空</a-select-option>
                </a-select>
                <a-input v-if="!['exists', 'not_exists', 'is_null', 'not_null', 'is_empty'].includes(a.operator)" v-model:value="a.expected" placeholder="期望值" size="small" style="flex:1" />
                <a-button type="text" danger size="small" @click="assetForm.assertions.splice(i, 1)"><DeleteOutlined /></a-button>
              </div>
              <a-button size="small" @click="assetForm.assertions.push({ field: '', operator: 'eq', expected: '', enabled: true })"><PlusOutlined /> 添加断言</a-button>
            </div>
          </a-tab-pane>

          <a-tab-pane key="extractors">
            <template #tab>
              <span>变量提取</span>
              <span v-if="assetForm.extractors.length" class="req-tab-badge">
                {{ assetForm.extractors.length }}
              </span>
            </template>
            <div class="kv-editor">
              <div v-for="(e, i) in assetForm.extractors" :key="i" style="display:flex;gap:8px;margin-bottom:6px;align-items:center">
                <a-checkbox v-model:checked="e.enabled" />
                <a-input v-model:value="e.name" placeholder="变量名" size="small" style="width:25%" />
                <a-select v-model:value="e.type" size="small" style="width:100px">
                  <a-select-option value="jsonpath">JSONPath</a-select-option>
                  <a-select-option value="regex">正则</a-select-option>
                  <a-select-option value="header">Header</a-select-option>
                </a-select>
                <a-input v-model:value="e.expression" placeholder="提取表达式 ($.data.token)" size="small" style="flex:1" />
                <a-button type="text" danger size="small" @click="assetForm.extractors.splice(i, 1)"><DeleteOutlined /></a-button>
              </div>
              <a-button size="small" @click="assetForm.extractors.push({ name: '', source: 'body', expression: '', type: 'jsonpath', enabled: true })"><PlusOutlined /> 添加提取规则</a-button>
            </div>
          </a-tab-pane>

          <a-tab-pane key="post-script">
            <template #tab>
              <span>后置脚本</span>
              <span v-if="assetForm.post_script && assetForm.post_script.trim()" class="req-tab-dot"></span>
            </template>
            <div v-if="space !== 'baseline' && canWriteSpace" style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-bottom: 8px">
              <a-select
                v-model:value="singlePostPresetIds"
                mode="multiple"
                size="small"
                allow-clear
                show-search
                option-filter-prop="label"
                placeholder="选择后置预设脚本（可多选）"
                style="flex: 1; min-width: 220px"
              >
                <a-select-opt-group v-if="space === 'dev' && singlePostPresetGroups.myDev.length > 0" label="我的开发脚本">
                  <a-select-option v-for="s in singlePostPresetGroups.myDev" :key="s.id" :value="s.id" :label="s.name">{{ s.name }}</a-select-option>
                </a-select-opt-group>
                <a-select-opt-group v-if="singlePostPresetGroups.testPublic.length > 0" label="测试空间公共脚本">
                  <a-select-option v-for="s in singlePostPresetGroups.testPublic" :key="s.id" :value="s.id" :label="s.name">{{ s.name }}</a-select-option>
                </a-select-opt-group>
              </a-select>
              <a-button size="small" :disabled="!singlePostPresetIds.length" @click="applyPresetToSingleAsset('post', 'overwrite')">覆盖插入</a-button>
              <a-button size="small" :disabled="!singlePostPresetIds.length" @click="applyPresetToSingleAsset('post', 'append')">追加插入</a-button>
              <a-button type="link" size="small" style="padding: 0" @click="openPresetScriptsDrawer">管理预设</a-button>
            </div>
            <a-textarea v-model:value="assetForm.post_script" :rows="8" placeholder="# 例如：处理响应数据\nprint(response)" style="font-family: monospace; font-size: 12px" />
          </a-tab-pane>
        </a-tabs>

        <!-- MQTT 配置 -->
        <template v-if="assetForm.protocol_type === 'mqtt'">
          <a-divider>📡 MQTT Broker 连接</a-divider>
          <a-row :gutter="12">
            <a-col :span="16">
              <a-form-item label="Broker 地址">
                <a-input v-model:value="assetForm.mqtt_broker" placeholder="mqtt://host:1883 或 mqtts://host:8883" size="small" />
              </a-form-item>
            </a-col>
            <a-col :span="8">
              <a-form-item label="Client ID">
                <a-input v-model:value="assetForm.mqtt_client_id" size="small" />
              </a-form-item>
            </a-col>
            <a-col :span="12">
              <a-form-item label="用户名">
                <a-input v-model:value="assetForm.mqtt_username" size="small" />
              </a-form-item>
            </a-col>
            <a-col :span="12">
              <a-form-item label="密码">
                <a-input-password v-model:value="assetForm.mqtt_password" size="small" />
              </a-form-item>
            </a-col>
          </a-row>

          <!-- TLS/mTLS 证书配置（折叠区域） -->
          <a-collapse ghost style="margin-top: 4px; margin-bottom: 12px">
            <a-collapse-panel key="tls" style="padding: 0">
              <template #header>
                <span style="font-size: 12px; color: #8c8c8c">🔒 TLS / mTLS 证书配置</span>
              </template>
              <a-row :gutter="12" style="margin-top: 4px">
                <a-col :span="8">
                  <a-form-item label="CA 根证书" style="margin-bottom: 8px">
                    <a-select v-model:value="assetForm.mqtt_ca_cert_id" allow-clear placeholder="选择 CA 证书" size="small">
                      <a-select-option v-for="c in caCerts" :key="c.id" :value="c.id">{{ c.name }}</a-select-option>
                    </a-select>
                  </a-form-item>
                </a-col>
                <a-col :span="8">
                  <a-form-item label="客户端证书" style="margin-bottom: 8px">
                    <a-select v-model:value="assetForm.mqtt_client_cert_id" allow-clear placeholder="选择客户端证书（mTLS）" size="small">
                      <a-select-option v-for="c in clientCerts" :key="c.id" :value="c.id">{{ c.name }}</a-select-option>
                    </a-select>
                  </a-form-item>
                </a-col>
                <a-col :span="8">
                  <a-form-item label="客户端私钥" style="margin-bottom: 8px">
                    <a-select v-model:value="assetForm.mqtt_client_key_id" allow-clear placeholder="选择客户端私钥（mTLS）" size="small">
                      <a-select-option v-for="c in clientKeys" :key="c.id" :value="c.id">{{ c.name }}</a-select-option>
                    </a-select>
                  </a-form-item>
                </a-col>
                <a-col :span="24">
                  <a-form-item style="margin-bottom: 8px">
                    <a-checkbox v-model:checked="assetForm.mqtt_tls_insecure">忽略证书校验（Insecure TLS）</a-checkbox>
                  </a-form-item>
                </a-col>
              </a-row>
            </a-collapse-panel>
          </a-collapse>

          <a-divider>⬆️ 发布配置 (Publish)</a-divider>
          <a-row :gutter="12">
            <a-col :span="16">
              <a-form-item label="发布 Topic">
                <a-input v-model:value="assetForm.mqtt_pub_topic" placeholder="device/cmd/control（支持 {{变量}}）" size="small" />
              </a-form-item>
            </a-col>
            <a-col :span="4">
              <a-form-item label="QoS">
                <a-select v-model:value="assetForm.mqtt_pub_qos" size="small">
                  <a-select-option :value="0">0</a-select-option>
                  <a-select-option :value="1">1</a-select-option>
                  <a-select-option :value="2">2</a-select-option>
                </a-select>
              </a-form-item>
            </a-col>
            <a-col :span="4">
              <a-form-item label="Retain">
                <a-switch v-model:checked="assetForm.mqtt_pub_retain" size="small" />
              </a-form-item>
            </a-col>
            <a-col :span="24">
              <a-form-item label="Payload">
                <a-textarea v-model:value="assetForm.mqtt_pub_payload" :rows="4" placeholder='{"key": "value"}' style="font-family: monospace; font-size: 12px" />
              </a-form-item>
            </a-col>
          </a-row>
          <a-divider>⬇️ 订阅配置 (Subscribe)</a-divider>
          <a-row :gutter="12">
            <a-col :span="16">
              <a-form-item label="订阅 Topic">
                <a-input v-model:value="assetForm.mqtt_sub_topic" placeholder="device/+/status（支持 {{变量}}）" size="small" />
              </a-form-item>
            </a-col>
            <a-col :span="8">
              <a-form-item label="QoS">
                <a-select v-model:value="assetForm.mqtt_sub_qos" size="small">
                  <a-select-option :value="0">0</a-select-option>
                  <a-select-option :value="1">1</a-select-option>
                  <a-select-option :value="2">2</a-select-option>
                </a-select>
              </a-form-item>
            </a-col>
          </a-row>
          <a-divider>🔧 脚本 & 断言</a-divider>
          <a-tabs size="small">
            <a-tab-pane key="pre-script" tab="前置脚本">
              <a-textarea v-model:value="assetForm.pre_script" :rows="6" placeholder="# 例如：生成时间戳&#10;import time&#10;variables['ts'] = str(int(time.time()))" style="font-family: monospace; font-size: 12px" />
            </a-tab-pane>
            <a-tab-pane key="assertions" tab="断言">
              <div class="kv-editor">
                <div v-for="(a, i) in assetForm.assertions" :key="i" style="display:flex;gap:8px;margin-bottom:6px;align-items:center">
                  <a-checkbox v-model:checked="a.enabled" />
                  <a-input v-model:value="a.field" placeholder="字段" size="small" style="width:35%" />
                  <a-select v-model:value="a.operator" size="small" style="width:100px">
                    <a-select-option value="eq">等于</a-select-option>
                    <a-select-option value="contains">包含</a-select-option>
                  </a-select>
                  <a-input v-model:value="a.expected" placeholder="期望值" size="small" style="flex:1" />
                  <a-button type="text" danger size="small" @click="assetForm.assertions.splice(i, 1)"><DeleteOutlined /></a-button>
                </div>
                <a-button size="small" @click="assetForm.assertions.push({ field: '', operator: 'eq', expected: '', enabled: true })"><PlusOutlined /> 添加断言</a-button>
              </div>
            </a-tab-pane>
            <a-tab-pane key="extractors" tab="变量提取">
              <div class="kv-editor">
                <div v-for="(e, i) in assetForm.extractors" :key="i" style="display:flex;gap:8px;margin-bottom:6px;align-items:center">
                  <a-checkbox v-model:checked="e.enabled" />
                  <a-input v-model:value="e.name" placeholder="变量名" size="small" style="width:25%" />
                  <a-select v-model:value="e.type" size="small" style="width:100px">
                    <a-select-option value="jsonpath">JSONPath</a-select-option>
                    <a-select-option value="regex">正则</a-select-option>
                  </a-select>
                  <a-input v-model:value="e.expression" placeholder="提取表达式" size="small" style="flex:1" />
                  <a-button type="text" danger size="small" @click="assetForm.extractors.splice(i, 1)"><DeleteOutlined /></a-button>
                </div>
                <a-button size="small" @click="assetForm.extractors.push({ name: '', source: 'body', expression: '', type: 'jsonpath', enabled: true })"><PlusOutlined /> 添加提取规则</a-button>
              </div>
            </a-tab-pane>
            <a-tab-pane key="post-script" tab="后置脚本">
              <a-textarea v-model:value="assetForm.post_script" :rows="6" placeholder="# 例如：打印提取结果&#10;print(variables)" style="font-family: monospace; font-size: 12px" />
            </a-tab-pane>
          </a-tabs>
        </template>
      </a-form>
      <div v-else style="display: flex; flex-direction: column; gap: 12px">
        <a-textarea
          v-model:value="jsonText"
          :rows="24"
          style="font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace; font-size: 12px; line-height: 1.6"
          placeholder="在此编辑接口 JSON,与「导出」结构一致"
        />
        <a-alert v-if="jsonError" type="error" show-icon :message="jsonError" />
        <a-space>
          <a-button type="primary" @click="applyJsonToForm">应用 JSON 到表单</a-button>
          <a-button @click="resetJsonFromForm">从表单重新生成</a-button>
        </a-space>
      </div>
      </div><!-- end 左侧编辑表单 -->

      <!-- 右侧：调试面板 -->
      <div class="debug-runner-panel">
        <!-- 顶部操作栏 -->
        <div class="debug-panel-top">
          <div class="panel-header-left">
            <span class="panel-title">
              <ThunderboltOutlined style="color: #38bdf8" />
              <span>调试响应</span>
            </span>
            <a-radio-group
              v-if="assetForm.protocol_type === 'http'"
              v-model:value="debugTargetMode"
              size="small"
              button-style="solid"
              style="margin-left: 6px"
            >
              <a-radio-button value="real">真实环境</a-radio-button>
              <a-radio-button value="mock">Mock</a-radio-button>
            </a-radio-group>
            <span v-else class="panel-sub-hint">使用当前表单实时发送</span>
          </div>
          <div class="panel-header-actions">
            <a-checkbox
              v-if="debugTargetMode === 'real'"
              v-model:checked="regenerateTokenBeforeRun"
              class="token-checkbox"
              title="调试前调用环境预置规则重新生成并注入 Token"
            >
              重新生成 Token
            </a-checkbox>
            <a-button type="primary" size="small" :loading="debugSending" @click="handleEditDrawerSendDebug" class="quick-send-btn">
              <SendOutlined /> {{ (editingAsset?.protocol_type === 'mqtt' || assetForm.protocol_type === 'mqtt') ? '执行' : (debugTargetMode === 'mock' ? 'Mock 发送' : '发送') }}
            </a-button>
          </div>
        </div>

        <!-- 当前请求目标（与左侧表单实时联动） -->
        <div class="runner-target-chip">
          <span class="chip-method" :class="'method-text-' + (assetForm.method || 'GET').toLowerCase()">
            {{ assetForm.protocol_type === 'mqtt' ? 'MQTT' : (assetForm.method || 'GET') }}
          </span>
          <span class="chip-url" :title="assetForm.protocol_type === 'mqtt' ? (assetForm.mqtt_broker || '未设置 Broker') : (assetForm.url || '未配置 URL')">
            {{ assetForm.protocol_type === 'mqtt' ? (assetForm.mqtt_broker || '未设置 Broker') : (assetForm.url || '未配置 URL') }}
          </span>
          <a-tag v-if="assetForm.protocol_type !== 'mqtt' && assetForm.verify_ssl" color="green" size="small" class="chip-ssl">SSL</a-tag>
          <a-select v-if="assetForm.protocol_type === 'mqtt'" v-model:value="debugConfig.mqtt_step_type" size="small" style="width: 140px; margin-left: auto">
            <a-select-option value="mqtt_publish">📤 仅发布</a-select-option>
            <a-select-option value="mqtt_subscribe">📥 仅订阅</a-select-option>
            <a-select-option value="mqtt_pub_sub">🔄 发布+订阅</a-select-option>
          </a-select>
        </div>

        <!-- Mock 调试控制条（仅切换到 Mock 模式时展开，零打扰真实调试） -->
        <div
          v-if="assetForm.protocol_type === 'http' && debugTargetMode === 'mock'"
          style="display: flex; flex-direction: column; gap: 6px; margin-bottom: 8px; padding: 8px 10px; border-radius: 6px; background: rgba(6, 182, 212, 0.08); border: 1px solid rgba(6, 182, 212, 0.28)"
        >
          <div style="display: flex; align-items: center; gap: 6px">
            <span style="font-size: 11.5px; color: #22d3ee; white-space: nowrap">Mock 地址</span>
            <a-input v-model:value="mockDebugUrl" size="small" style="flex: 1" placeholder="http://172.16.14.201:3000" />
            <a-button
              v-if="editingAsset?.id"
              type="link"
              size="small"
              style="padding: 0 4px; height: auto"
              @click="openSingleEndpointMockMatrix"
            >
              全场景矩阵
            </a-button>
          </div>
          <div style="display: flex; align-items: center; gap: 6px">
            <span style="font-size: 11.5px; color: #94a3b8; white-space: nowrap">模拟场景</span>
            <a-select
              v-model:value="selectedMockScene"
              size="small"
              allow-clear
              show-search
              placeholder="正常 200（默认示例，不传 X-Mock-Case）"
              style="flex: 1"
            >
              <a-select-opt-group label="通用契约异常 (X-Mock-Case)">
                <a-select-option v-for="gc in availableGlobalMockCases" :key="gc.key" :value="gc.key">
                  {{ gc.key }} · {{ gc.label }}
                </a-select-option>
              </a-select-opt-group>
              <a-select-opt-group v-if="editingAssetBinding?.mock_cases?.length" label="专属业务异常 (x-mock-cases)">
                <a-select-option v-for="mc in editingAssetBinding.mock_cases" :key="mc.case" :value="mc.case">
                  {{ mc.code }} · {{ mc.message || mc.case }}
                </a-select-option>
              </a-select-opt-group>
            </a-select>
          </div>
        </div>

        <!-- 结果视图切换 (本次调试 vs 历史结果) -->
        <div class="result-nav-bar">
          <a-radio-group v-model:value="resultViewMode" @change="onResultViewChange" size="small" button-style="solid">
            <a-radio-button value="current">本次调试</a-radio-button>
            <a-radio-button value="history">
              历史结果
              <span v-if="debugHistoryList.length" class="history-count-badge">({{ debugHistoryList.length }})</span>
            </a-radio-button>
          </a-radio-group>
          <div v-if="resultViewMode === 'current' && debugResponse.status" class="response-status-quick">
            <span class="status-dot" :class="debugResponse.status < 400 ? 'dot-success' : 'dot-error'"></span>
            <span>{{ debugResponse.status }} {{ debugResponse.statusText }}</span>
            <span class="time-text">⏱️ {{ debugResponse.time }}ms</span>
          </div>
        </div>

        <!-- 历史结果醒目标记 (仅在历史模式且有选中快照时提示) -->
        <a-alert v-if="resultViewMode === 'history' && activeHistoryMeta" type="warning" show-icon banner style="margin-bottom: 8px; border-radius: 4px; font-size: 11.5px">
          <template #message>
            <span>⚠ 正在查看历史调试快照 · {{ formatHistoryTime(activeHistoryMeta.created_at) }}（非本次调试）</span>
          </template>
        </a-alert>

        <!-- 历史结果列表(时间倒序) -->
        <div v-if="resultViewMode === 'history'" class="history-list-container">
          <a-spin :spinning="debugHistoryLoading" size="small">
            <div v-if="debugHistoryList.length" class="history-scroll-list">
              <div
                v-for="(item, i) in debugHistoryList"
                :key="item.id"
                class="history-list-item"
                :class="{ active: item.id === selectedHistoryId }"
                @click="selectHistoryResult(item.id)"
              >
                <a-tag :color="item.status === 'success' ? 'success' : 'error'" style="font-size: 11px">
                  {{ item.status === 'success' ? '成功' : '失败' }}
                </a-tag>
                <a-tag v-if="typeof item.error === 'string' && item.error.startsWith('[AI]')" color="purple" style="font-size: 10px; line-height: 16px; padding: 0 4px">
                  AI
                </a-tag>
                <span class="history-item-time">{{ formatHistoryTime(item.created_at) }}</span>
                <span v-if="i === 0" class="history-latest-pill">最新</span>
              </div>
            </div>
            <div v-else-if="!debugHistoryLoading" class="history-empty-inline">
              <InboxOutlined style="font-size: 20px; color: rgba(255,255,255,0.25)" />
              <span>该接口暂无历史调试快照</span>
            </div>
          </a-spin>
        </div>

        <!-- 响应主体（支持拖拽拉伸） -->
        <div v-if="(resultViewMode === 'current' && debugResponse.status) || (resultViewMode === 'history' && activeHistoryResult)" class="resizable-response-wrapper">
          <div class="response-meta-bar">
            <div class="meta-left">
              <a-tag :color="displayResponse.status < 300 ? 'success' : displayResponse.status < 400 ? 'warning' : 'error'">
                {{ displayResponse.status }} {{ displayResponse.statusText }}
              </a-tag>
              <a-tag v-if="displayResponse.source === 'mock'" color="cyan" style="font-size: 11px">
                Mock
              </a-tag>
              <a-tag v-if="displayResponse.source === 'ai_auto_test'" color="purple" style="font-size: 11px">
                AI 自动测试
              </a-tag>
              <span style="font-size: 12px; color: #8c8c8c">⏱️ {{ displayResponse.time }}ms</span>
            </div>
            <div class="meta-actions">
              <a-button
                v-if="resultViewMode === 'current' && displayResponse.body"
                type="link"
                size="small"
                class="meta-action-btn"
                @click="handleExtractAssertionsFromResponse"
                title="自动从当前响应提取状态码与核心字段断言到左侧断言栏"
              >
                <ThunderboltOutlined /> 提取断言
              </a-button>
              <a-button type="link" size="small" class="meta-action-btn" @click="handleCopyResponseBody" title="复制 Body 到剪贴板">
                <CopyOutlined /> 复制 Body
              </a-button>
              <span style="color: #8c8c8c; font-size: 11px">右下角拖拽 ↘</span>
              <a-button type="link" size="small" class="meta-action-btn" @click="handleResetInlineResponseSize">重置</a-button>
            </div>
          </div>

          <div ref="inlineResponseBoxRef" class="resizable-response-box" title="右下角可拖拽调整尺寸，双击恢复默认" @dblclick.self="handleResetInlineResponseSize">
            <a-tabs size="small" type="card">
              <a-tab-pane key="body" tab="Body">
                <pre class="response-content-scroll pre-code">{{ displayResponse.body }}</pre>
              </a-tab-pane>
              <a-tab-pane key="resp-headers" tab="Headers">
                <div class="response-content-scroll">
                  <div v-for="h in displayResponse.headers" :key="h.key" style="margin-bottom: 4px; font-family: monospace; font-size: 12px; word-break: break-all">
                    <span style="color: #1890ff; font-weight: bold">{{ h.key }}:</span>
                    <span style="color: #d9d9d9; margin-left: 8px">{{ h.value }}</span>
                  </div>
                </div>
              </a-tab-pane>
              <a-tab-pane key="assertion-result" :tab="'断言 (' + displayResponse.assertionResults.length + ')'">
                <div v-if="displayResponse.assertionResults.length" class="response-content-scroll">
                  <div v-for="(ar, i) in displayResponse.assertionResults" :key="i" style="padding: 6px 0; border-bottom: 1px solid rgba(255,255,255,0.06); display: flex; align-items: center; gap: 8px">
                    <a-tag :color="ar.passed ? 'success' : 'error'" style="min-width: 54px; text-align: center; font-size: 11px">{{ ar.passed ? 'PASS' : 'FAIL' }}</a-tag>
                    <div style="font-size: 12px; font-family: monospace">
                      <span style="color: #1890ff">{{ ar.field }}</span>
                      <span style="margin: 0 6px; color: #8c8c8c">{{ operatorLabel(ar.operator) }}</span>
                      <span v-if="!['exists', 'not_exists', 'is_null', 'not_null', 'is_empty'].includes(ar.operator)" style="color: #faad14">{{ ar.expected }}</span>
                      <div v-if="!ar.passed" style="color: #ff4d4f; margin-top: 2px">实际值: {{ ar.actual }}</div>
                    </div>
                  </div>
                </div>
                <a-empty v-else description="无断言结果" style="margin: 40px 0" />
              </a-tab-pane>
              <a-tab-pane key="extracted-vars" :tab="'变量 (' + (Object.keys(debugEnvVars).length + Object.keys(displayResponse.scriptVariables || {}).length + Object.keys(debugExtractorVars).length) + ')'">
                <div v-if="Object.keys(debugEnvVars).length || Object.keys(displayResponse.scriptVariables || {}).length || Object.keys(debugExtractorVars).length" class="response-content-scroll">
                  <template v-if="Object.keys(debugEnvVars).length">
                    <div style="font-weight: 600; color: #8c8c8c; margin-bottom: 6px">环境变量 ({{ Object.keys(debugEnvVars).length }})</div>
                    <div v-for="(val, key) in debugEnvVars" :key="key" style="margin-bottom: 4px; font-family: monospace; font-size: 12px; word-break: break-all">
                      <span style="color: #7cb305; font-weight: bold">{{ key }}</span>
                      <span style="margin: 0 8px; color: #8c8c8c">=</span>
                      <span style="color: #d9d9d9">{{ val }}</span>
                    </div>
                  </template>
                  <template v-if="Object.keys(displayResponse.scriptVariables || {}).length">
                    <div style="font-weight: 600; color: #8c8c8c; margin: 12px 0 6px; border-top: 1px solid rgba(255,255,255,0.08); padding-top: 10px">脚本输出 ({{ Object.keys(displayResponse.scriptVariables || {}).length }})</div>
                    <div v-for="(val, key) in displayResponse.scriptVariables" :key="key" style="margin-bottom: 4px; font-family: monospace; font-size: 12px; word-break: break-all">
                      <span style="color: #fa8c16; font-weight: bold">{{ key }}</span>
                      <span style="margin: 0 8px; color: #8c8c8c">=</span>
                      <span style="color: #d9d9d9">{{ val }}</span>
                    </div>
                  </template>
                  <template v-if="Object.keys(debugExtractorVars).length">
                    <div style="font-weight: 600; color: #8c8c8c; margin: 12px 0 6px; border-top: 1px solid rgba(255,255,255,0.08); padding-top: 10px">变量提取 ({{ Object.keys(debugExtractorVars).length }})</div>
                    <div v-for="(val, key) in debugExtractorVars" :key="key" style="margin-bottom: 4px; font-family: monospace; font-size: 12px; word-break: break-all">
                      <span style="color: #1890ff; font-weight: bold">{{ key }}</span>
                      <span style="margin: 0 8px; color: #8c8c8c">=</span>
                      <span style="color: #d9d9d9">{{ val }}</span>
                    </div>
                  </template>
                </div>
                <a-empty v-else description="无变量" style="margin: 40px 0" />
              </a-tab-pane>
              <a-tab-pane key="inline-console" :tab="'Console (' + displayResponse.scriptLogs.length + ')'">
                <div class="response-content-scroll" style="padding: 0">
                  <LogViewer v-if="displayResponse.scriptLogs.length" :logs="displayResponse.scriptLogs" height="100%" title="控制台" />
                  <a-empty v-else description="无脚本输出" style="margin: 40px 0" />
                </div>
              </a-tab-pane>
            </a-tabs>
            <!-- 右下角拖动手柄提示图标 -->
            <div class="resize-corner-handle" title="按住右下角可拖拽调整宽高">
              <svg viewBox="0 0 10 10" width="10" height="10">
                <line x1="9" y1="1" x2="1" y2="9" />
                <line x1="9" y1="5" x2="5" y2="9" />
                <line x1="9" y1="8" x2="8" y2="9" />
              </svg>
            </div>
          </div>
        </div>

        <!-- 单个清爽高质感的就绪空状态（避免两个 empty 图片堆叠） -->
        <div v-else class="debug-empty-state">
          <div class="empty-icon-wrap">
            <ThunderboltOutlined class="empty-bolt-icon" />
          </div>
          <div class="empty-title">调试面板已就绪</div>
          <div class="empty-desc">
            {{ resultViewMode === 'history' ? '暂无可查看的历史快照，点击下方立即发起调试' : '配置左侧请求参数后，点击「发送」即可在此查看实时响应与断言结果' }}
          </div>
          <a-button type="primary" size="small" :loading="debugSending" @click="handleEditDrawerSendDebug" style="margin-top: 14px">
            <SendOutlined /> 立即发起调试
          </a-button>
        </div>
      </div><!-- end 右侧调试面板 -->
      </div><!-- end flex container -->

      <template #footer>
        <div style="text-align: right">
          <a-button style="margin-right: 8px" @click="handleCloseEditDrawer">取消</a-button>
          <a-button type="primary" :loading="editingSaving" v-if="!editingAsset || canEditRow(editingAsset)" @click="handleSaveAsset">保存</a-button>
        </div>
      </template>
    </a-drawer>


    <!-- 资产调试抽屉 -->
    <a-drawer
      v-model:open="debugDrawerVisible"
      :title="'调试: ' + (debugDrawerCaseLabel ? debugDrawerCaseLabel + ' (' + (debugAsset?.name || '') + ')' : (debugAsset?.name || '')) + (debugAsset?.protocol_type === 'mqtt' ? ' [MQTT]' : ' [HTTP]')"
      placement="right"
      :width="720"
      :destroyOnClose="true"
    >
      <!-- 请求行(方法 + URL，独占一行，避免跟下面的按钮抢空间导致 URL 框太窄看不清) -->
      <div style="display: flex; gap: 8px; margin-bottom: 8px">
        <!-- HTTP 请求行 -->
        <template v-if="debugAsset?.protocol_type !== 'mqtt'">
          <a-select v-model:value="debugConfig.method" style="width: 120px">
            <a-select-option v-for="m in ['GET','POST','PUT','DELETE','PATCH']" :key="m" :value="m">{{ m }}</a-select-option>
          </a-select>
          <a-input v-model:value="debugConfig.url" placeholder="请求 URL" style="flex: 1">
            <template #suffix>
              <a-checkbox v-model:checked="debugConfig.verify_ssl">SSL 校验</a-checkbox>
            </template>
          </a-input>
        </template>
        <!-- MQTT 步骤类型选择 -->
        <template v-else>
          <a-select v-model:value="debugConfig.mqtt_step_type" style="width: 180px">
            <a-select-option value="mqtt_publish">📤 仅发布 (Publish)</a-select-option>
            <a-select-option value="mqtt_subscribe">📥 仅订阅 (Subscribe)</a-select-option>
            <a-select-option value="mqtt_pub_sub">🔄 发布+订阅 (Pub & Sub)</a-select-option>
          </a-select>
          <span style="flex:1; font-family:monospace; font-size:12px; line-height:32px; color:#8c8c8c; overflow:hidden; text-overflow:ellipsis; white-space:nowrap">
            {{ debugConfig.mqtt_broker }}
          </span>
        </template>
      </div>

      <!-- 发送 / 保存 按钮行 -->
      <div style="display: flex; gap: 8px; margin-bottom: 16px; flex-wrap: wrap; align-items: center">
        <a-button type="primary" :loading="debugSending" @click="handleSendDebug">
          <SendOutlined /> {{ debugAsset?.protocol_type === 'mqtt' ? '执行' : '发送' }}
        </a-button>
        <a-button
          v-if="!debugAsset || canEditRow(debugAsset)"
          type="default"
          :loading="debugSaving"
          @click="handleSaveDebugConfig"
          style="color: #52c41a; border-color: #52c41a"
        >
          <SaveOutlined /> 保存调试参数
        </a-button>
        <a-checkbox v-model:checked="regenerateTokenBeforeRun" style="white-space: nowrap">执行前重新生成Token</a-checkbox>
      </div>

      <!-- MQTT 调试配置 -->
      <template v-if="debugAsset?.protocol_type === 'mqtt'">
        <a-tabs size="small" style="margin-bottom: 16px">
          <a-tab-pane key="connection" tab="连接">
            <a-row :gutter="12">
              <a-col :span="16">
                <a-form-item label="Broker" size="small">
                  <a-input v-model:value="debugConfig.mqtt_broker" size="small" placeholder="mqtt://host:1883" />
                </a-form-item>
              </a-col>
              <a-col :span="8">
                <a-form-item label="Client ID" size="small">
                  <a-input v-model:value="debugConfig.mqtt_client_id" size="small" />
                </a-form-item>
              </a-col>
              <a-col :span="12">
                <a-form-item label="用户名" size="small">
                  <a-input v-model:value="debugConfig.mqtt_username" size="small" />
                </a-form-item>
              </a-col>
              <a-col :span="12">
                <a-form-item label="密码" size="small">
                  <a-input-password v-model:value="debugConfig.mqtt_password" size="small" />
                </a-form-item>
              </a-col>
            </a-row>
            <!-- TLS/mTLS 证书配置（折叠区域） -->
            <a-collapse ghost style="margin-top: 4px">
              <a-collapse-panel key="tls" style="padding: 0">
                <template #header>
                  <span style="font-size: 11px; color: #8c8c8c">🔒 TLS / mTLS 证书配置</span>
                </template>
                <a-row :gutter="12">
                  <a-col :span="8">
                    <a-form-item label="CA 根证书" size="small" style="margin-bottom: 4px">
                      <a-select v-model:value="debugConfig.mqtt_ca_cert_id" allow-clear placeholder="选择 CA" size="small">
                        <a-select-option v-for="c in caCerts" :key="c.id" :value="c.id">{{ c.name }}</a-select-option>
                      </a-select>
                    </a-form-item>
                  </a-col>
                  <a-col :span="8">
                    <a-form-item label="客户端证书" size="small" style="margin-bottom: 4px">
                      <a-select v-model:value="debugConfig.mqtt_client_cert_id" allow-clear placeholder="选择客户端证书" size="small">
                        <a-select-option v-for="c in clientCerts" :key="c.id" :value="c.id">{{ c.name }}</a-select-option>
                      </a-select>
                    </a-form-item>
                  </a-col>
                  <a-col :span="8">
                    <a-form-item label="客户端私钥" size="small" style="margin-bottom: 4px">
                      <a-select v-model:value="debugConfig.mqtt_client_key_id" allow-clear placeholder="选择客户端私钥" size="small">
                        <a-select-option v-for="c in clientKeys" :key="c.id" :value="c.id">{{ c.name }}</a-select-option>
                      </a-select>
                    </a-form-item>
                  </a-col>
                  <a-col :span="24">
                    <a-form-item size="small" style="margin-bottom: 4px">
                      <a-checkbox v-model:checked="debugConfig.mqtt_tls_insecure">忽略证书校验（Insecure TLS）</a-checkbox>
                    </a-form-item>
                  </a-col>
                </a-row>
              </a-collapse-panel>
            </a-collapse>
          </a-tab-pane>
          <a-tab-pane key="publish" tab="发布 (Publish)" v-if="['mqtt_publish', 'mqtt_pub_sub'].includes(debugConfig.mqtt_step_type)">
            <a-row :gutter="12">
              <a-col :span="18">
                <a-form-item label="Topic" size="small">
                  <a-input v-model:value="debugConfig.mqtt_pub_topic" size="small" />
                </a-form-item>
              </a-col>
              <a-col :span="4">
                <a-form-item label="QoS" size="small">
                  <a-select v-model:value="debugConfig.mqtt_pub_qos" size="small">
                    <a-select-option :value="0">0</a-select-option>
                    <a-select-option :value="1">1</a-select-option>
                    <a-select-option :value="2">2</a-select-option>
                  </a-select>
                </a-form-item>
              </a-col>
              <a-col :span="2">
                <a-form-item label="Retain" size="small">
                  <a-switch v-model:checked="debugConfig.mqtt_pub_retain" size="small" />
                </a-form-item>
              </a-col>
              <a-col :span="24">
                <a-form-item label="Payload" size="small">
                  <a-textarea v-model:value="debugConfig.mqtt_pub_payload" :rows="5" style="font-family:monospace;font-size:12px" />
                </a-form-item>
              </a-col>
            </a-row>
          </a-tab-pane>
          <a-tab-pane key="subscribe" tab="订阅 (Subscribe)" v-if="['mqtt_subscribe', 'mqtt_pub_sub'].includes(debugConfig.mqtt_step_type)">
            <a-row :gutter="12">
              <a-col :span="debugConfig.mqtt_step_type === 'mqtt_pub_sub' ? 12 : 18">
                <a-form-item label="Topic" size="small">
                  <a-input v-model:value="debugConfig.mqtt_sub_topic" size="small" />
                </a-form-item>
              </a-col>
              <a-col :span="6">
                <a-form-item label="QoS" size="small">
                  <a-select v-model:value="debugConfig.mqtt_sub_qos" size="small">
                    <a-select-option :value="0">0</a-select-option>
                    <a-select-option :value="1">1</a-select-option>
                    <a-select-option :value="2">2</a-select-option>
                  </a-select>
                </a-form-item>
              </a-col>
              <a-col :span="6" v-if="debugConfig.mqtt_step_type === 'mqtt_pub_sub'">
                <a-form-item label="超时时间(秒)" size="small">
                  <a-input-number v-model:value="debugConfig.mqtt_timeout_seconds" :min="1" size="small" style="width: 100%" />
                </a-form-item>
              </a-col>
            </a-row>
          </a-tab-pane>
          <a-tab-pane key="pre-script" tab="前置脚本">
            <a-textarea v-model:value="debugConfig.pre_script" :rows="6" style="font-family:monospace;font-size:12px" placeholder="# import time&#10;variables['ts'] = str(int(time.time()))" />
          </a-tab-pane>
          <a-tab-pane key="post-script" tab="后置脚本">
            <a-textarea v-model:value="debugConfig.post_script" :rows="6" style="font-family:monospace;font-size:12px" placeholder="# print(response)" />
          </a-tab-pane>
        </a-tabs>
      </template>

      <!-- HTTP 请求配置 -->
      <a-tabs v-else size="small" style="margin-bottom: 16px">
        <a-tab-pane key="params" tab="Params">
          <div class="kv-editor">
            <div v-for="(p, i) in debugConfig.params" :key="i" class="kv-row" style="display: flex; gap: 8px; margin-bottom: 8px; align-items: center">
              <a-checkbox v-model:checked="p.enabled" />
              <a-input v-model:value="p.key" placeholder="Key" size="small" style="width: 30%" />
              <a-input v-model:value="p.value" placeholder="Value" size="small" style="flex: 1" />
              <a-button type="text" size="small" danger @click="debugConfig.params.splice(i, 1)"><DeleteOutlined /></a-button>
            </div>
            <a-button type="dashed" size="small" block @click="debugConfig.params.push({ key: '', value: '', enabled: true })">
              <PlusOutlined /> 添加参数
            </a-button>
          </div>
        </a-tab-pane>
        <a-tab-pane key="headers" tab="Headers">
          <div class="kv-editor">
            <div v-for="(h, i) in debugConfig.headers" :key="i" class="kv-row" style="display: flex; gap: 8px; margin-bottom: 8px; align-items: center">
              <a-checkbox v-model:checked="h.enabled" />
              <a-input v-model:value="h.key" placeholder="Key" size="small" style="width: 30%" />
              <a-input v-model:value="h.value" placeholder="Value" size="small" style="flex: 1" />
              <a-button type="text" size="small" danger @click="debugConfig.headers.splice(i, 1)"><DeleteOutlined /></a-button>
            </div>
            <a-button type="dashed" size="small" block @click="debugConfig.headers.push({ key: '', value: '', enabled: true })">
              <PlusOutlined /> 添加 Header
            </a-button>
          </div>
        </a-tab-pane>
        <a-tab-pane key="body" tab="Body">
          <a-radio-group v-model:value="debugConfig.body_type" size="small" style="margin-bottom: 8px">
            <a-radio-button value="none">none</a-radio-button>
            <a-radio-button value="form">form-data</a-radio-button>
            <a-radio-button value="multipart">文件上传</a-radio-button>
            <a-radio-button value="json">JSON</a-radio-button>
            <a-radio-button value="raw">Raw</a-radio-button>
          </a-radio-group>

          <a-textarea
            v-if="debugConfig.body_type === 'json' || debugConfig.body_type === 'raw'"
            v-model:value="debugConfig.body"
            :rows="6"
            style="font-family: monospace; font-size: 12px"
          />

          <div v-if="debugConfig.body_type === 'form'" class="kv-editor">
            <div v-for="(p, i) in debugConfig.body_form" :key="i" style="display:flex;gap:8px;margin-bottom:6px">
              <a-input v-model:value="p.key" placeholder="Key" style="flex:1" size="small" />
              <a-input v-model:value="p.value" placeholder="Value" style="flex:1" size="small" />
              <a-button type="text" danger size="small" @click="debugConfig.body_form.splice(i, 1)"><DeleteOutlined /></a-button>
            </div>
            <a-button size="small" @click="debugConfig.body_form.push({ key: '', value: '' })"><PlusOutlined /> 添加表单项</a-button>
          </div>

          <template v-if="debugConfig.body_type === 'multipart'">
            <div style="font-size: 12px; color: #8c8c8c">文本字段</div>
            <div class="kv-editor" style="margin-top: 4px">
              <div v-for="(p, i) in debugConfig.body_form" :key="i" style="display:flex;gap:8px;margin-bottom:6px">
                <a-input v-model:value="p.key" placeholder="Key" style="flex:1" size="small" />
                <a-input v-model:value="p.value" placeholder="Value" style="flex:1" size="small" />
                <a-button type="text" danger size="small" @click="debugConfig.body_form.splice(i, 1)"><DeleteOutlined /></a-button>
              </div>
              <a-button size="small" @click="debugConfig.body_form.push({ key: '', value: '' })"><PlusOutlined /> 添加表单项</a-button>
            </div>
            <div style="font-size: 12px; color: #8c8c8c; margin-top: 12px">文件字段</div>
            <div class="kv-editor" style="margin-top: 4px">
              <div v-for="(f, i) in debugConfig.body_files" :key="i" style="display:flex;gap:8px;margin-bottom:6px;align-items:center">
                <a-input v-model:value="f.key" placeholder="字段名,如 file" size="small" style="width: 140px" />
                <a-upload :show-upload-list="false" :before-upload="(file: File) => handleUploadBodyFile(f, file)">
                  <a-button size="small" :loading="f.uploading"><UploadOutlined /> {{ f.filename || '选择文件' }}</a-button>
                </a-upload>
                <a-button type="text" danger size="small" @click="debugConfig.body_files.splice(i, 1)"><DeleteOutlined /></a-button>
              </div>
              <a-button size="small" @click="debugConfig.body_files.push({ key: '' })"><PlusOutlined /> 添加文件字段</a-button>
            </div>
          </template>
        </a-tab-pane>

        <a-tab-pane key="pre-script" tab="前置脚本">
          <a-textarea v-model:value="debugConfig.pre_script" :rows="8" placeholder="# 例如：生成时间戳\nimport time\nvariables['timestamp'] = str(int(time.time()))" style="font-family: monospace; font-size: 12px" />
        </a-tab-pane>

        <a-tab-pane key="assertions" tab="断言">
          <div class="kv-editor">
            <div v-for="(a, i) in debugConfig.assertions" :key="i" style="display:flex;gap:8px;margin-bottom:6px;align-items:center">
              <a-checkbox v-model:checked="a.enabled" />
              <a-input v-model:value="a.field" placeholder="字段 (status_code)" size="small" style="width:35%" />
              <a-select v-model:value="a.operator" size="small" style="width:100px">
                <a-select-option value="eq">等于</a-select-option>
                <a-select-option value="ne">不等于</a-select-option>
                <a-select-option value="contains">包含</a-select-option>
                <a-select-option value="not_contains">不包含</a-select-option>
                <a-select-option value="gt">大于</a-select-option>
                <a-select-option value="lt">小于</a-select-option>
                <a-select-option value="exists">存在</a-select-option>
                <a-select-option value="not_exists">不存在</a-select-option>
                <a-select-option value="is_null">为null</a-select-option>
                <a-select-option value="not_null">非null</a-select-option>
                <a-select-option value="is_empty">为空</a-select-option>
              </a-select>
              <a-input v-if="!['exists', 'not_exists', 'is_null', 'not_null', 'is_empty'].includes(a.operator)" v-model:value="a.expected" placeholder="期望值" size="small" style="flex:1" />
              <a-button type="text" danger size="small" @click="debugConfig.assertions.splice(i, 1)"><DeleteOutlined /></a-button>
            </div>
            <a-button size="small" @click="debugConfig.assertions.push({ field: '', operator: 'eq', expected: '', enabled: true })"><PlusOutlined /> 添加断言</a-button>
          </div>
        </a-tab-pane>

        <a-tab-pane key="extractors" tab="变量提取">
          <div class="kv-editor">
            <div v-for="(e, i) in debugConfig.extractors" :key="i" style="display:flex;gap:8px;margin-bottom:6px;align-items:center">
              <a-checkbox v-model:checked="e.enabled" />
              <a-input v-model:value="e.name" placeholder="变量名" size="small" style="width:25%" />
              <a-select v-model:value="e.type" size="small" style="width:100px">
                <a-select-option value="jsonpath">JSONPath</a-select-option>
                <a-select-option value="regex">正则</a-select-option>
                <a-select-option value="header">Header</a-select-option>
              </a-select>
              <a-input v-model:value="e.expression" placeholder="提取表达式 ($.data.token)" size="small" style="flex:1" />
              <a-button type="text" danger size="small" @click="debugConfig.extractors.splice(i, 1)"><DeleteOutlined /></a-button>
            </div>
            <a-button size="small" @click="debugConfig.extractors.push({ name: '', source: 'body', expression: '', type: 'jsonpath', enabled: true })"><PlusOutlined /> 添加提取规则</a-button>
          </div>
        </a-tab-pane>

        <a-tab-pane key="post-script" tab="后置脚本">
          <a-textarea v-model:value="debugConfig.post_script" :rows="8" placeholder="# 例如：处理响应数据\nprint(response)" style="font-family: monospace; font-size: 12px" />
        </a-tab-pane>
      </a-tabs>

      <!-- 响应区 -->
      <a-divider>响应</a-divider>
      <div v-if="debugResponse.status" style="margin-bottom: 12px">
        <div style="display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px">
          <div>
            <a-tag :color="debugResponse.status < 300 ? 'success' : debugResponse.status < 400 ? 'warning' : 'error'">
              {{ debugResponse.status }} {{ debugResponse.statusText }}
            </a-tag>
            <span style="font-size: 12px; color: #8c8c8c; margin-left: 8px">{{ debugResponse.time }}ms</span>
          </div>
        </div>

        <a-tabs size="small" type="card">
          <a-tab-pane key="body" tab="Body">
            <pre v-if="debugResponse.body" style="padding: 12px; background: #141414; border-radius: 6px; font-family: monospace; font-size: 12px; white-space: pre-wrap; word-break: break-all; max-height: 400px; overflow-y: auto; color: #52c41a; margin: 0">{{ debugResponse.body }}</pre>
            <a-empty v-else description="暂无响应体" />
          </a-tab-pane>
          
          <a-tab-pane key="headers" tab="Headers">
            <div v-if="debugResponse.headers.length" class="response-headers" style="background: #141414; padding: 12px; border-radius: 6px; max-height: 400px; overflow-y: auto;">
              <div v-for="h in debugResponse.headers" :key="h.key" style="margin-bottom: 4px; font-family: monospace; font-size: 12px; word-break: break-all;">
                <span style="color: #1890ff; font-weight: bold">{{ h.key }}:</span>
                <span style="color: #d9d9d9; margin-left: 8px">{{ h.value }}</span>
              </div>
            </div>
            <a-empty v-else description="暂无响应头" />
          </a-tab-pane>

          <a-tab-pane key="assertions" :tab="'断言 (' + debugResponse.assertionResults.length + ')'">
            <div v-if="debugResponse.assertionResults.length" style="padding: 8px">
              <div v-for="(ar, i) in debugResponse.assertionResults" :key="i" style="padding: 8px; border-bottom: 1px solid rgba(255,255,255,0.06); display: flex; align-items: center; gap: 12px">
                <a-tag :color="ar.passed ? 'success' : 'error'" style="min-width: 60px; text-align: center">
                  {{ ar.passed ? 'PASS' : 'FAIL' }}
                </a-tag>
                <div style="font-size: 13px; font-family: monospace">
                  <span style="color: #1890ff">{{ ar.field }}</span>
                  <span style="margin: 0 8px; color: #8c8c8c">{{ operatorLabel(ar.operator) }}</span>
                  <span v-if="!['exists', 'not_exists', 'is_null', 'not_null', 'is_empty'].includes(ar.operator)" style="color: #faad14">{{ ar.expected }}</span>
                  <div v-if="!ar.passed" style="color: #ff4d4f; margin-top: 4px">实际值: {{ ar.actual }}</div>
                </div>
              </div>
            </div>
            <a-empty v-else description="无断言结果" />
          </a-tab-pane>

          <a-tab-pane key="extracted" :tab="'变量 (' + (Object.keys(debugEnvVars).length + Object.keys(debugResponse.scriptVariables || {}).length + Object.keys(debugExtractorVars).length) + ')'">
            <div v-if="Object.keys(debugEnvVars).length || Object.keys(debugResponse.scriptVariables || {}).length || Object.keys(debugExtractorVars).length" style="padding: 12px; background: #141414; border-radius: 6px; max-height: 400px; overflow-y: auto;">
              <template v-if="Object.keys(debugEnvVars).length">
                <div style="font-weight: 600; color: #8c8c8c; margin-bottom: 6px">环境变量 ({{ Object.keys(debugEnvVars).length }})</div>
                <div v-for="(val, key) in debugEnvVars" :key="key" style="margin-bottom: 4px; font-family: monospace; font-size: 13px; word-break: break-all;">
                  <span style="color: #7cb305; font-weight: bold">{{ key }}</span>
                  <span style="margin: 0 8px; color: #8c8c8c">=</span>
                  <span style="color: #d9d9d9">{{ val }}</span>
                </div>
              </template>
              <template v-if="Object.keys(debugResponse.scriptVariables || {}).length">
                <div style="font-weight: 600; color: #8c8c8c; margin: 12px 0 6px; border-top: 1px solid rgba(255,255,255,0.08); padding-top: 10px">脚本输出 ({{ Object.keys(debugResponse.scriptVariables || {}).length }})</div>
                <div v-for="(val, key) in debugResponse.scriptVariables" :key="key" style="margin-bottom: 4px; font-family: monospace; font-size: 13px; word-break: break-all;">
                  <span style="color: #fa8c16; font-weight: bold">{{ key }}</span>
                  <span style="margin: 0 8px; color: #8c8c8c">=</span>
                  <span style="color: #d9d9d9">{{ val }}</span>
                </div>
              </template>
              <template v-if="Object.keys(debugExtractorVars).length">
                <div style="font-weight: 600; color: #8c8c8c; margin: 12px 0 6px; border-top: 1px solid rgba(255,255,255,0.08); padding-top: 10px">变量提取 ({{ Object.keys(debugExtractorVars).length }})</div>
                <div v-for="(val, key) in debugExtractorVars" :key="key" style="margin-bottom: 4px; font-family: monospace; font-size: 13px; word-break: break-all;">
                  <span style="color: #1890ff; font-weight: bold">{{ key }}</span>
                  <span style="margin: 0 8px; color: #8c8c8c">=</span>
                  <span style="color: #d9d9d9">{{ val }}</span>
                </div>
              </template>
            </div>
            <a-empty v-else description="无变量" />
          </a-tab-pane>

          <a-tab-pane key="console" :tab="'Console (' + debugResponse.scriptLogs.length + ')'">
            <div class="resizable-console-wrapper">
              <LogViewer
                v-if="debugResponse.scriptLogs.length"
                :logs="debugResponse.scriptLogs"
                :height="360"
                title="调试控制台日志"
              />
              <a-empty v-else description="无脚本输出 (尝试在脚本中使用 print())" />
            </div>
          </a-tab-pane>
        </a-tabs>
      </div>
      <a-empty v-else description="点击发送查看响应" />
      <template #footer>
        <div style="text-align: right">
          <a-button style="margin-right: 8px" @click="debugDrawerVisible = false">关闭</a-button>
          <a-button
            v-if="!debugAsset || canEditRow(debugAsset)"
            type="primary"
            :loading="debugSaving"
            @click="handleSaveDebugConfig"
            style="background: #52c41a; border-color: #52c41a"
          >
            💾 保存调试参数
          </a-button>
        </div>
      </template>
    </a-drawer>
    <!-- 一键同步确认弹窗 -->
    <a-modal
      v-model:open="syncModalVisible"
      title="同步资产到场景步骤"
      @ok="handleDoSync"
      :confirm-loading="syncLoading"
      width="700px"
    >
      <div style="margin-bottom: 16px">
        <a-alert
          type="info"
          show-icon
          message="选择同步内容"
          description="请勾选需要同步到目标步骤的配置字段。默认全部同步。"
        />
      </div>

      <!-- 同步选项 -->
      <a-card size="small" title="同步选项" style="margin-bottom: 16px; background: rgba(255,255,255,0.02)">
        <a-row :gutter="[16, 8]">
          <a-col :span="8"><a-checkbox v-model:checked="syncOptions.sync_method_url">方法 & URL</a-checkbox></a-col>
          <a-col :span="8"><a-checkbox v-model:checked="syncOptions.sync_headers">请求头 (Headers)</a-checkbox></a-col>
          <a-col :span="8"><a-checkbox v-model:checked="syncOptions.sync_params">查询参数 (Params)</a-checkbox></a-col>
          <a-col :span="8"><a-checkbox v-model:checked="syncOptions.sync_body">请求体 (Body)</a-checkbox></a-col>
          <a-col :span="8"><a-checkbox v-model:checked="syncOptions.sync_scripts">前/后置脚本</a-checkbox></a-col>
          <a-col :span="8"><a-checkbox v-model:checked="syncOptions.sync_assertions">断言设置</a-checkbox></a-col>
          <a-col :span="8"><a-checkbox v-model:checked="syncOptions.sync_extractors">变量提取</a-checkbox></a-col>
        </a-row>
      </a-card>

      <div style="margin-bottom: 8px; font-weight: 500; color: rgba(255,255,255,0.85)">关联步骤列表：</div>
      <a-table
        :columns="[
          { title: '场景名称', dataIndex: 'scenario_name', key: 'scenario' },
          { title: '步骤名称', dataIndex: 'step_name', key: 'step' },
        ]"
        :data-source="assetUsages"
        :row-selection="syncRowSelection"
        row-key="step_id"
        size="small"
        :pagination="false"
        :scroll="{ y: 250 }"
      />
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.api-asset-page {
  height: 100%;
  width: 100%;
  margin: 0;

  .layout-container {
    height: 100%;
    background: transparent;
  }

  .project-sider {
    border-right: 1px solid rgba(255, 255, 255, 0.04);
    background: #1f1f1f;
    display: flex;
    flex-direction: column;

    // a-layout-sider 的内部容器 .ant-layout-sider-children 才是 tabs/menu/footer 三者的直接父级。
    // 之前把 flex 列布局写在 .project-sider 上只作用到这一个子容器上,菜单的 flex:1 拿不到
    // 剩余高度,于是菜单随内容无限长高、永远不触发 overflow 滚动条。把列布局下沉到内部容器,
    // 让「tabs 定高 + menu 占满剩余可滚动 + footer 定高」这条链真正成立。
    :deep(.ant-layout-sider-children) {
      height: 100%;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }

    .sider-tabs-wrapper {
      padding: 10px 10px 8px;
      border-bottom: 1px solid rgba(255, 255, 255, 0.06);
      background: rgba(0, 0, 0, 0.15);
    }

    .sider-tabs {
      display: flex;
      background: rgba(255, 255, 255, 0.04);
      border-radius: 8px;
      padding: 3px;
      gap: 3px;
      border: 1px solid rgba(255, 255, 255, 0.06);

      .sider-tab {
        flex: 1;
        padding: 6px 4px;
        border-radius: 6px;
        font-size: 12px;
        font-weight: 500;
        color: rgba(255, 255, 255, 0.55);
        cursor: pointer;
        transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
        white-space: nowrap;
        display: flex;
        align-items: center;
        justify-content: center;
        gap: 5px;

        .tab-icon {
          font-size: 13px;
        }

        &:hover {
          color: rgba(255, 255, 255, 0.9);
          background: rgba(255, 255, 255, 0.04);
        }

        &.active {
          color: #38bdf8;
          background: rgba(56, 189, 248, 0.12);
          border: 1px solid rgba(56, 189, 248, 0.28);
          font-weight: 600;
          box-shadow: 0 1px 3px rgba(0, 0, 0, 0.25);
        }
      }
    }

    .sider-tabs-collapsed {
      padding: 14px;
      text-align: center;
      font-size: 18px;
      color: rgba(255, 255, 255, 0.65);
      border-bottom: 1px solid rgba(255, 255, 255, 0.08);
      cursor: pointer;
    }

    .folder-section-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 10px 12px 6px;

      .section-title {
        display: flex;
        align-items: center;
        font-size: 12px;
        font-weight: 600;
        color: rgba(255, 255, 255, 0.65);
        letter-spacing: 0.3px;

        .section-icon {
          margin-right: 6px;
          font-size: 13px;
          color: #38bdf8;
        }

        .folder-count-badge {
          margin-left: 6px;
          font-size: 11px;
          line-height: 16px;
          padding: 0 6px;
          border-radius: 10px;
          background: rgba(255, 255, 255, 0.08);
          color: rgba(255, 255, 255, 0.45);
          font-weight: 400;
        }
      }

      .create-folder-btn {
        padding: 0 8px;
        height: 24px;
        line-height: 24px;
        font-size: 12px;
        color: #38bdf8;
        border-radius: 4px;
        display: inline-flex;
        align-items: center;
        gap: 3px;
        transition: all 0.2s;

        &:hover {
          background: rgba(56, 189, 248, 0.12);
          color: #7dd3fc;
        }
      }
    }

    .folder-node-row {
      display: flex;
      align-items: center;
      width: 100%;
      min-width: 0;
      gap: 6px;

      .tree-caret {
        flex-shrink: 0;
        width: 16px;
        height: 16px;
        display: inline-flex;
        align-items: center;
        justify-content: center;
        font-size: 11px;
        color: rgba(255, 255, 255, 0.45);
        border-radius: 3px;
        transition: all 0.15s ease;

        &:hover {
          color: #38bdf8;
          background: rgba(255, 255, 255, 0.08);
        }
      }

      .tree-caret-placeholder {
        flex-shrink: 0;
        width: 16px;
        height: 16px;
      }

      .node-icon {
        flex-shrink: 0;
        font-size: 14px;
        display: inline-flex;
        align-items: center;
        justify-content: center;

        &.folder-icon {
          color: #eab308;
          transition: color 0.15s ease;
        }

        &.other-folder-icon {
          color: #a855f7;
        }
      }

      .node-title {
        flex: 1;
        min-width: 0;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
        text-align: left;
        font-size: 13px;
        color: rgba(255, 255, 255, 0.85);
        transition: color 0.15s ease;
      }

      .asset-title {
        font-size: 12.5px;
        color: rgba(255, 255, 255, 0.75);
      }

      .default-folder-tag {
        flex-shrink: 0;
        font-size: 10px;
        line-height: 15px;
        padding: 0 4px;
        border-radius: 3px;
        color: #eab308;
        background: rgba(234, 179, 8, 0.12);
        border: 1px solid rgba(234, 179, 8, 0.3);
        font-weight: 500;
      }

      .asset-case-badge {
        flex-shrink: 0;
        max-width: 75px;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
        font-size: 10px;
        line-height: 15px;
        padding: 0 4px;
        border-radius: 3px;
        color: rgba(255, 255, 255, 0.45);
        background: rgba(255, 255, 255, 0.05);
      }

      .node-tail {
        margin-left: auto;
        flex-shrink: 0;
        display: flex;
        align-items: center;
        justify-content: flex-end;
        position: relative;
        min-width: 28px;
        height: 24px;

        .asset-count {
          flex-shrink: 0;
          font-size: 11px;
          color: rgba(255, 255, 255, 0.4);
          background: rgba(255, 255, 255, 0.06);
          border-radius: 10px;
          padding: 0 6px;
          line-height: 16px;
          min-width: 18px;
          text-align: center;
          transition: opacity 0.15s ease;
        }

        .node-actions {
          position: absolute;
          right: 0;
          top: 50%;
          transform: translateY(-50%);
          display: flex;
          align-items: center;
          gap: 2px;
          opacity: 0;
          pointer-events: none;
          transition: opacity 0.15s ease;
          background: #1f1f1f;
          padding-left: 4px;
          border-radius: 4px;

          .action-btn {
            padding: 0;
            height: 22px;
            line-height: 22px;
            width: 22px;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            color: rgba(255, 255, 255, 0.45);
            border-radius: 4px;

            &:hover {
              color: #38bdf8;
              background: rgba(255, 255, 255, 0.08);
            }

            &.delete:hover {
              color: #ff4d4f;
              background: rgba(255, 77, 79, 0.12);
            }
          }
        }

        .debug-hint-icon {
          opacity: 0;
          color: #10b981;
          font-size: 13px;
          transition: opacity 0.15s ease;
          display: inline-flex;
          align-items: center;
        }
      }
    }

    // 他人文件夹按账号分组的分组头(普通 div,不是菜单项,不参与选中)
    .owner-group-header {
      display: flex;
      align-items: center;
      gap: 6px;
      padding: 8px 12px 4px;
      font-size: 12px;
      line-height: normal !important;
      color: rgba(255, 255, 255, 0.55);
      cursor: pointer;
      user-select: none;

      .owner-group-caret {
        flex-shrink: 0;
        font-size: 11px;
        color: rgba(255, 255, 255, 0.45);
      }

      .owner-group-icon {
        flex-shrink: 0;
        font-size: 12px;
        color: #a855f7;
      }

      .owner-group-name {
        flex: 1;
        min-width: 0;
        line-height: 20px !important;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
        font-weight: 500;
      }
    }

    .project-menu {
      flex: 1;
      min-height: 0; // flex 子项默认 min-height:auto 会拒绝收缩,必须放开才能溢出滚动
      overflow-y: auto;
      background: transparent;
      border: none;

      :deep(.ant-menu-item) {
        &.folder-tree-menu-item,
        &.folder-asset-menu-item,
        &.folder-all-item,
        &.module-node-menu-item {
          height: 36px !important;
          line-height: 36px !important;
          margin: 2px 8px !important;
          padding: 0 8px !important;
          border-radius: 6px;
          width: calc(100% - 16px) !important;
          transition: all 0.15s ease;

          &:hover {
            background: rgba(255, 255, 255, 0.05) !important;
            .node-tail {
              .node-actions {
                opacity: 1;
                pointer-events: auto;
              }
              .asset-count {
                opacity: 0;
              }
              .debug-hint-icon {
                opacity: 0.9;
              }
            }
          }

          &.ant-menu-item-selected {
            background: rgba(56, 189, 248, 0.22) !important;
            border: 1px solid rgba(56, 189, 248, 0.45) !important;
            color: #38bdf8 !important;

            .node-title {
              color: #38bdf8 !important;
              font-weight: 600;
            }
            .folder-icon,
            .module-icon {
              color: #38bdf8 !important;
            }
            .node-tail .asset-count {
              background: rgba(56, 189, 248, 0.25);
              color: #7dd3fc;
            }
          }
        }

        .module-node-row {
          display: flex;
          align-items: center;
          width: 100%;
          min-width: 0;

          .tree-caret {
            width: 14px;
            height: 14px;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            margin-right: 4px;
            color: rgba(255, 255, 255, 0.45);
            font-size: 11px;
            flex-shrink: 0;
            transition: color 0.15s ease;
            &:hover {
              color: #38bdf8;
            }
          }

          .tree-caret-placeholder {
            width: 14px;
            margin-right: 4px;
            flex-shrink: 0;
            display: inline-block;
          }

          .node-icon.module-icon {
            font-size: 14px;
            color: #eab308;
            margin-right: 8px;
            flex-shrink: 0;
            transition: color 0.15s ease;
          }

          .module-title {
            flex: 1;
            min-width: 0;
            overflow: hidden;
            text-overflow: ellipsis;
            white-space: nowrap;
            font-size: 13px;
            color: rgba(255, 255, 255, 0.85);
          }

          .node-tail {
            margin-left: auto;
            flex-shrink: 0;
            display: flex;
            align-items: center;
            justify-content: flex-end;
            position: relative;
            min-width: 28px;
            height: 24px;

            .asset-count {
              flex-shrink: 0;
              font-size: 11px;
              color: rgba(255, 255, 255, 0.4);
              background: rgba(255, 255, 255, 0.06);
              border-radius: 10px;
              padding: 0 6px;
              line-height: 16px;
              min-width: 18px;
              text-align: center;
              transition: opacity 0.15s ease;
            }

            .node-actions {
              position: absolute;
              right: 0;
              top: 50%;
              transform: translateY(-50%);
              display: flex;
              align-items: center;
              gap: 2px;
              opacity: 0;
              pointer-events: none;
              transition: opacity 0.15s ease;
              background: #1f1f1f;
              padding-left: 4px;
              border-radius: 4px;

              .action-btn {
                padding: 0;
                height: 22px;
                line-height: 22px;
                width: 22px;
                display: inline-flex;
                align-items: center;
                justify-content: center;
                color: rgba(255, 255, 255, 0.45);
                border-radius: 4px;

                &:hover {
                  color: #38bdf8;
                  background: rgba(255, 255, 255, 0.08);
                }

                &.delete:hover {
                  color: #ff4d4f;
                  background: rgba(255, 77, 79, 0.12);
                }
              }
            }
          }
        }

        &.folder-asset-menu-item {
          height: 32px !important;
          line-height: 32px !important;
          opacity: 0.9;

          &:hover {
            opacity: 1;
            background: rgba(16, 185, 129, 0.08) !important;
          }

          &.ant-menu-item-selected {
            background: rgba(16, 185, 129, 0.15) !important;
            color: #34d399 !important;
            .node-title {
              color: #34d399 !important;
            }
          }
        }
        // 项目行和模块行都用这个类实现"名字左边、数量右边"的布局,不只是模块行专用
        .module-item-content {
          display: flex;
          align-items: center;
          justify-content: space-between;
          width: 100%;

          .project-name-wrap {
            flex: 1;
            min-width: 0;
            display: flex;
            align-items: center;
            overflow: hidden;

            .project-name-text {
              overflow: hidden;
              text-overflow: ellipsis;
              white-space: nowrap;
            }
          }

          .project-row-right {
            flex-shrink: 0;
            display: inline-flex;
            align-items: center;

            .edit-icon, .delete-icon {
              display: none;
              align-items: center;
              justify-content: center;
              padding: 0 3px;
              height: 22px;
              line-height: 22px;
              margin-left: 2px;
            }
          }

          .asset-count {
            flex-shrink: 0;
            font-size: 11px;
            color: rgba(255, 255, 255, 0.4);
            background: rgba(255, 255, 255, 0.06);
            border-radius: 10px;
            padding: 0 7px;
            line-height: 18px;
            margin-left: 6px;
          }
        }

        &:hover .project-row-right .edit-icon,
        &:hover .project-row-right .delete-icon {
          display: inline-flex;
        }

        // 模块行是"名字 + 所属项目小字"两行堆叠,内容比单行项目行高,菜单项本身的固定行高
        // 需要放开,不然第二行会被裁掉/挤变形
        &.module-menu-item {
          height: auto !important;
          line-height: 1.3 !important;
          padding-top: 6px !important;
          padding-bottom: 6px !important;

          .module-item-content {
            align-items: flex-start;

            .module-name-stack {
              flex: 1;
              min-width: 0;
              display: flex;
              flex-direction: column;
              padding-top: 1px;
            }

            .module-name {
              font-size: 13px;
              white-space: normal;
              word-break: break-all;
              line-height: 1.35;
            }

            // 不同项目下同名模块靠这行小字区分,不是真的重复的两条记录——独立一行,
            // 不会因为跟模块名拼在一起被省略号截没了
            .module-project-tag {
              font-size: 10px;
              line-height: 1.4;
              color: #52c41a;
              overflow: hidden;
              text-overflow: ellipsis;
              white-space: nowrap;
              &.module-project-tag--global { color: #8c8c8c; }
            }

            .asset-count {
              margin-top: 2px;
            }

            .edit-icon, .delete-icon {
              opacity: 0;
              transition: opacity 0.2s;
              padding: 0 4px;
              height: 22px;
              line-height: 22px;
              margin-left: 4px;
              margin-top: 2px;
            }
          }

          &:hover .edit-icon,
          &:hover .delete-icon {
            opacity: 1;
          }
        }
      }
    }

    .menu-label {
      padding: 8px 16px;
      font-size: 11px;
      text-transform: uppercase;
      letter-spacing: 0.5px;
      color: rgba(255, 255, 255, 0.3);
      font-weight: 600;
    }

    .menu-label--row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding-right: 8px;
    }

    // 模块树的项目分组头（最上级挂所属项目），展示项目名称、模块数与接口统计
    .project-group-node-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      height: 36px;
      line-height: normal !important;
      margin: 8px 8px 3px 8px;
      padding: 0 8px;
      border-radius: 6px;
      background: rgba(255, 255, 255, 0.035);
      border: 1px solid rgba(255, 255, 255, 0.06);
      cursor: pointer;
      user-select: none;
      transition: all 0.15s ease;

      &:hover {
        background: rgba(56, 189, 248, 0.08);
        border-color: rgba(56, 189, 248, 0.25);
        .project-group-left .project-name {
          color: #38bdf8;
        }
      }

      .project-group-left {
        display: flex;
        align-items: center;
        min-width: 0;
        flex: 1;
        line-height: normal !important;

        .tree-caret {
          width: 16px;
          height: 16px;
          display: inline-flex;
          align-items: center;
          justify-content: center;
          margin-right: 4px;
          color: rgba(255, 255, 255, 0.45);
          font-size: 11px;
          flex-shrink: 0;
          transition: color 0.15s ease;
          &:hover {
            color: #38bdf8;
          }
        }

        .project-icon {
          font-size: 14px;
          color: #38bdf8;
          margin-right: 8px;
          flex-shrink: 0;
        }

        .project-name {
          flex: 1;
          min-width: 0;
          display: inline-block;
          font-size: 13px;
          line-height: 24px !important;
          font-weight: 600;
          color: rgba(255, 255, 255, 0.92);
          overflow: hidden;
          text-overflow: ellipsis;
          white-space: nowrap;
          letter-spacing: 0.2px;
          transition: color 0.15s ease;
        }
      }

      .project-group-right {
        display: flex;
        align-items: center;
        flex-shrink: 0;
        margin-left: 8px;

        .group-stats-badge {
          display: inline-flex;
          align-items: center;
          gap: 4px;
          font-size: 11px;

          .count-tag {
            color: rgba(255, 255, 255, 0.45);
            background: rgba(255, 255, 255, 0.05);
            border-radius: 4px;
            padding: 1px 6px;
            line-height: 16px;
          }

          .asset-count-tag {
            color: #38bdf8;
            background: rgba(56, 189, 248, 0.1);
            border-radius: 4px;
            padding: 1px 6px;
            line-height: 16px;
          }
        }
      }
    }

    .tree-caret {
      flex-shrink: 0;
      width: 14px;
      margin-right: 2px;
      padding-top: 2px;
      color: rgba(255, 255, 255, 0.45);
      cursor: pointer;
      font-size: 12px;
      display: inline-flex;
      align-items: center;
      &:hover { color: #1890ff; }
    }

    .tree-caret-placeholder {
      flex-shrink: 0;
      width: 14px;
      margin-right: 2px;
      display: inline-block;
    }

    .sider-footer {
      padding: 12px;
      text-align: center;
      border-top: 1px solid rgba(255, 255, 255, 0.04);
      cursor: pointer;
      color: rgba(255, 255, 255, 0.45);
      &:hover { color: #1890ff; }
    }
  }

  .main-content {
    padding: 14px 18px;
    height: 100%;
    overflow: hidden;
    display: flex;
    flex-direction: column;
    background: #141414;
    min-width: 0;

    .content-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 10px;
      gap: 16px;
      min-width: 0;
      flex-shrink: 0;

      .header-left {
        flex: 0 1 auto;
        min-width: 0;
        display: flex;
        align-items: center;

        h2 {
          margin: 0;
          font-size: 20px;
          font-weight: 600;
          color: rgba(255, 255, 255, 0.85);
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
      }

      .header-right {
        flex: 1 1 auto;
        min-width: 0;
        display: flex;
        align-items: center;
        justify-content: flex-end;
        gap: 8px;

        /* 钥匙开关按钮样式：高对比度显眼状态 */
        .token-toggle-btn {
          display: inline-flex;
          align-items: center;
          gap: 6px;
          padding: 4px 10px;
          border-radius: 6px;
          background: rgba(255, 255, 255, 0.04);
          border: 1px solid rgba(255, 255, 255, 0.15);
          color: rgba(255, 255, 255, 0.65);
          transition: all 0.22s ease-in-out;
          flex-shrink: 0;

          .token-key-icon {
            font-size: 14px;
            color: rgba(255, 255, 255, 0.45);
            transition: all 0.2s ease;
          }

          .token-btn-label {
            font-size: 12px;
            font-weight: 500;
            line-height: 1;
          }

          .token-status-dot {
            width: 6px;
            height: 6px;
            border-radius: 50%;
            background: rgba(255, 255, 255, 0.25);
            transition: all 0.2s ease;
            display: inline-block;
          }

          &:hover {
            border-color: rgba(255, 255, 255, 0.3);
            color: rgba(255, 255, 255, 0.95);
            background: rgba(255, 255, 255, 0.08);

            .token-key-icon {
              color: #faad14;
            }
          }

          /* 激活高亮状态：亮琥珀金 + 绿色状态灯 + 外发光 */
          &.is-active {
            background: linear-gradient(135deg, rgba(250, 173, 20, 0.22), rgba(250, 173, 20, 0.08));
            border-color: #faad14;
            color: #fff1b8;
            box-shadow: 0 0 8px rgba(250, 173, 20, 0.3);

            .token-key-icon {
              color: #faad14;
              filter: drop-shadow(0 0 4px rgba(250, 173, 20, 0.8));
              transform: rotate(-15deg);
            }

            .token-btn-label {
              font-weight: 600;
              color: #ffffff;
            }

            .token-status-dot {
              background: #52c41a;
              box-shadow: 0 0 6px #52c41a;
            }
          }
        }

        .create-asset-btn {
          flex-shrink: 0;
        }
      }

      .header-desc { margin: 0; color: rgba(255, 255, 255, 0.45); font-size: 13px; }
    }

    .asset-filter-bar {
      margin-bottom: 10px;
      padding: 10px 14px;
      background: #1f1f1f;
      border: 1px solid rgba(255, 255, 255, 0.08);
      border-radius: 8px;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-shrink: 0;

      .filter-inputs {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 10px;
        flex: 1;
        min-width: 0;

        .filter-item-search {
          flex: 1;
          min-width: 240px;
          max-width: 420px;
        }
      }

      .filter-actions {
        display: flex;
        align-items: center;
        gap: 8px;
        flex-shrink: 0;
      }
    }

    .asset-card {
      background: #1f1f1f;
      border: 1px solid rgba(255, 255, 255, 0.08);
      border-radius: 8px;
      flex: 1;
      min-height: 0;
      display: flex;
      flex-direction: column;
      overflow: hidden;

      :deep(.ant-card-body) {
        padding: 0;
        height: 100%;
        display: flex;
        flex-direction: column;
        min-height: 0;
        overflow: hidden;
      }

      .asset-table-toolbar {
        display: flex;
        align-items: center;
        justify-content: space-between;
        padding: 10px 14px;
        border-bottom: 1px solid rgba(255, 255, 255, 0.06);
        flex-shrink: 0;

        .case-type-pills {
          display: flex;
          align-items: center;
          gap: 8px;
          flex-wrap: wrap;

          .pills-label {
            font-size: 13px;
            color: rgba(255, 255, 255, 0.45);
            margin-right: 4px;
          }

          .case-pill-btn {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            padding: 3px 10px;
            border-radius: 14px;
            font-size: 12px;
            border: 1px solid rgba(255, 255, 255, 0.12);
            background: rgba(255, 255, 255, 0.04);
            color: rgba(255, 255, 255, 0.7);
            cursor: pointer;
            transition: all 0.2s ease;
            outline: none;

            .pill-dot {
              width: 6px;
              height: 6px;
              border-radius: 50%;
              background: currentColor;
            }

            .pill-count {
              display: inline-block;
              padding: 0 5px;
              border-radius: 10px;
              font-size: 11px;
              line-height: 16px;
              background: rgba(255, 255, 255, 0.08);
              color: rgba(255, 255, 255, 0.6);
            }

            &:hover {
              border-color: rgba(255, 255, 255, 0.25);
              color: #fff;
              background: rgba(255, 255, 255, 0.08);
            }

            &.active {
              background: #177ddc;
              border-color: #177ddc;
              color: #fff;
              font-weight: 500;

              .pill-count {
                background: rgba(0, 0, 0, 0.25);
                color: #fff;
              }
            }

            &.pill-positive {
              &.active {
                background: rgba(82, 196, 26, 0.2);
                border-color: #52c41a;
                color: #52c41a;
                .pill-count { background: rgba(82, 196, 26, 0.3); color: #52c41a; }
              }
            }

            &.pill-negative {
              &.active {
                background: rgba(255, 77, 79, 0.2);
                border-color: #ff4d4f;
                color: #ff4d4f;
                .pill-count { background: rgba(255, 77, 79, 0.3); color: #ff4d4f; }
              }
            }

            &.pill-boundary {
              &.active {
                background: rgba(250, 173, 20, 0.2);
                border-color: #faad14;
                color: #faad14;
                .pill-count { background: rgba(250, 173, 20, 0.3); color: #faad14; }
              }
            }

            &.pill-exception {
              &.active {
                background: rgba(250, 140, 22, 0.2);
                border-color: #fa8c16;
                color: #fa8c16;
                .pill-count { background: rgba(250, 140, 22, 0.3); color: #fa8c16; }
              }
            }
          }
        }

        .table-toolbar-right {
          display: flex;
          align-items: center;
          gap: 8px;

          .btn-col-settings {
            background: rgba(255, 255, 255, 0.04);
            border-color: rgba(255, 255, 255, 0.12);
            color: rgba(255, 255, 255, 0.75);
            &:hover {
              color: #177ddc;
              border-color: #177ddc;
            }
          }
        }
      }

      .asset-table-wrap {
        flex: 1;
        min-height: 0;
        overflow: hidden;
        display: flex;
        flex-direction: column;

        :deep(.ant-table-wrapper) {
          height: 100%;
          display: flex;
          flex-direction: column;
          min-height: 0;
        }

        :deep(.ant-spin-nested-loading) {
          height: 100%;
          display: flex;
          flex-direction: column;
          min-height: 0;
        }

        :deep(.ant-spin-container) {
          height: 100%;
          display: flex;
          flex-direction: column;
          min-height: 0;
        }

        :deep(.ant-table) {
          flex: 1;
          min-height: 0;
        }

        :deep(.ant-table-header) {
          background: #1f1f1f;
        }

        :deep(.ant-table-body) {
          scrollbar-width: thin;
          scrollbar-color: rgba(255, 255, 255, 0.25) rgba(0, 0, 0, 0.2);

          &::-webkit-scrollbar {
            width: 8px;
            height: 8px;
          }
          &::-webkit-scrollbar-thumb {
            background: rgba(255, 255, 255, 0.22);
            border-radius: 4px;
            &:hover {
              background: rgba(255, 255, 255, 0.4);
            }
          }
          &::-webkit-scrollbar-track {
            background: rgba(0, 0, 0, 0.15);
            border-radius: 4px;
          }
        }

        :deep(.ant-pagination) {
          margin: 10px 16px !important;
          flex-shrink: 0;
        }

        .asset-request-cell {
          display: inline-flex;
          align-items: center;
          gap: 8px;
          max-width: 100%;

          .method-badge {
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            font-size: 11px;
            font-weight: 700;
            padding: 1px 6px;
            border-radius: 3px;
            letter-spacing: 0.5px;
            flex-shrink: 0;

            &.method-get {
              background: rgba(82, 196, 26, 0.15);
              color: #52c41a;
              border: 1px solid rgba(82, 196, 26, 0.3);
            }
            &.method-post {
              background: rgba(24, 144, 255, 0.15);
              color: #1890ff;
              border: 1px solid rgba(24, 144, 255, 0.3);
            }
            &.method-put {
              background: rgba(250, 140, 22, 0.15);
              color: #fa8c16;
              border: 1px solid rgba(250, 140, 22, 0.3);
            }
            &.method-delete {
              background: rgba(255, 77, 79, 0.15);
              color: #ff4d4f;
              border: 1px solid rgba(255, 77, 79, 0.3);
            }
            &.method-patch {
              background: rgba(114, 46, 209, 0.15);
              color: #b37feb;
              border: 1px solid rgba(114, 46, 209, 0.3);
            }
            &.method-ws {
              background: rgba(19, 194, 194, 0.15);
              color: #13c2c2;
              border: 1px solid rgba(19, 194, 194, 0.3);
            }
          }

          .url-text {
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            font-size: 12px;
            color: rgba(255, 255, 255, 0.85);
            overflow: hidden;
            text-overflow: ellipsis;
            white-space: nowrap;
            min-width: 0;
          }
        }
      }
    }
  }
} // end .api-asset-page

// 可拖拽拉伸的高亮控制台容器
.resizable-console-wrapper {
  resize: vertical;
  overflow: hidden;
  min-height: 250px;
  max-height: 80vh;
  height: 380px;
  border-radius: 8px;
  position: relative;
  border: 1px solid rgba(255, 255, 255, 0.12);

  :deep(.log-viewer) {
    height: 100% !important;
    display: flex;
    flex-direction: column;
    border: none;
    border-radius: 0;
  }

  :deep(.log-container) {
    flex: 1;
    overflow-x: auto;
  }
}

// KV Editor & Inner Drawer Styles
.kv-editor {
  background: rgba(255, 255, 255, 0.02);
  padding: 12px;
  border-radius: 8px;
  border: 1px solid rgba(255, 255, 255, 0.06);

  .kv-row {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 8px;

    .ant-checkbox-wrapper {
      margin-right: 4px;
    }

    .ant-input {
      background: rgba(255, 255, 255, 0.04);
      border-color: rgba(255, 255, 255, 0.1);
      color: #d9d9d9;

      &:hover, &:focus {
        border-color: #1890ff;
      }
    }
  }
}

// 侧栏宽度拖拽手柄
.sider-resizer {
  position: absolute;
  top: 0;
  right: 0;
  width: 5px;
  height: 100%;
  cursor: col-resize;
  z-index: 10;
  user-select: none;
}
.project-sider { position: relative; }

// 可拉伸响应结果展示容器（默认大视窗 + 支持右下角动态拖动改变大小）
.resizable-response-wrapper {
  margin-top: 4px;
  display: flex;
  flex-direction: column;

  .response-meta-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 8px;

    .meta-left {
      display: flex;
      align-items: center;
      gap: 8px;
    }

    .meta-actions {
      display: flex;
      align-items: center;
      gap: 6px;
      font-size: 11px;
      color: #8c8c8c;
    }
  }

  .resizable-response-box {
    resize: both;
    overflow: hidden;
    min-height: 260px;
    height: 420px;
    max-height: 85vh;
    min-width: 100%;
    max-width: 90vw;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 8px;
    background: #141414;
    position: relative;
    display: flex;
    flex-direction: column;
    box-sizing: border-box;

    :deep(.ant-tabs) {
      height: 100%;
      display: flex;
      flex-direction: column;
      border: none;

      .ant-tabs-nav {
        margin-bottom: 0;
        background: #1a1a1a;
        border-bottom: 1px solid rgba(255, 255, 255, 0.08);
        padding: 4px 8px 0;
      }

      .ant-tabs-content-holder {
        flex: 1;
        overflow: hidden;
        display: flex;
        flex-direction: column;
      }

      .ant-tabs-content {
        height: 100%;
      }

      .ant-tabs-tabpane {
        height: 100%;
        overflow: hidden;
        display: flex;
        flex-direction: column;
      }
    }

    .response-content-scroll {
      flex: 1;
      height: 100%;
      overflow: auto;
      padding: 12px;
      box-sizing: border-box;

      &.pre-code {
        margin: 0;
        font-family: 'JetBrains Mono', Consolas, Menlo, Monaco, monospace;
        font-size: 12px;
        line-height: 1.6;
        white-space: pre-wrap;
        word-break: break-all;
        color: #52c41a;
        background: transparent;
      }
    }

    :deep(.log-viewer) {
      height: 100% !important;
      display: flex;
      flex-direction: column;
      border: none;
      border-radius: 0;
    }

    :deep(.log-container) {
      flex: 1;
      overflow-x: auto;
    }

    // 右下角拖动手柄视觉角标
    .resize-corner-handle {
      position: absolute;
      right: 2px;
      bottom: 2px;
      width: 16px;
      height: 16px;
      pointer-events: none;
      display: flex;
      align-items: flex-end;
      justify-content: flex-end;
      z-index: 10;
      opacity: 0.7;
      transition: opacity 0.2s;

      svg {
        stroke: rgba(255, 255, 255, 0.75);
        stroke-width: 1.5;
        stroke-linecap: round;
      }
    }

    &:hover .resize-corner-handle {
      opacity: 1;
    }
  }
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

.fixed-item {
  background: rgba(24, 144, 255, 0.02);
}

.drag-handle {
  cursor: grab;
  color: rgba(255, 255, 255, 0.25);
}

.fixed-handle {
  color: rgba(255, 255, 255, 0.35);
}

/* 开发空间：元数据提示栏与 Popover 样式 */
.dev-meta-bar {
  background: rgba(255, 255, 255, 0.03);
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 6px;
  padding: 8px 12px;
  margin-bottom: 12px;

  .dev-meta-main {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }

  .dev-meta-name-box {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-shrink: 0;

    .dev-meta-label {
      font-size: 12px;
      color: rgba(255, 255, 255, 0.65);
      font-weight: 500;
      white-space: nowrap;
    }
  }

  .dev-meta-badges {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;

    .dev-meta-info-btn {
      font-size: 11px;
      height: 22px;
      line-height: 20px;
      padding: 0 8px;
      color: #38bdf8;
      border-color: rgba(56, 189, 248, 0.4);
      background: rgba(56, 189, 248, 0.06);

      &:hover {
        color: #7dd3fc;
        border-color: #38bdf8;
        background: rgba(56, 189, 248, 0.12);
      }
    }

    .dev-meta-edit-btn {
      font-size: 11px;
      height: 22px;
      line-height: 22px;
      padding: 0 4px;
      color: rgba(255, 255, 255, 0.45);

      &:hover {
        color: #38bdf8;
      }
    }
  }

  .dev-remark-row {
    margin-top: 8px;
    display: flex;
    align-items: flex-start;
    gap: 8px;

    .dev-remark-label {
      flex-shrink: 0;
      font-size: 12px;
      color: rgba(255, 255, 255, 0.65);
      font-weight: 500;
      line-height: 24px;
      white-space: nowrap;
    }

    .dev-remark-input {
      flex: 1;
      min-width: 0;
      font-size: 12px;
      line-height: 1.5;
      background: rgba(255, 255, 255, 0.04);
      border-color: rgba(255, 255, 255, 0.12);
      border-radius: 4px;
      color: rgba(255, 255, 255, 0.85);

      &:focus, &:hover {
        border-color: #38bdf8;
      }
    }
  }

  .dev-meta-drawer-edit-panel {
    margin-top: 10px;
    padding-top: 10px;
    border-top: 1px dashed rgba(255, 255, 255, 0.08);
  }
}

.table-meta-hint-wrapper {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  padding: 1px 4px;
  border-radius: 4px;
  color: #38bdf8;
  background: rgba(56, 189, 248, 0.08);
  border: 1px solid rgba(56, 189, 248, 0.2);
  transition: all 0.2s;
  flex-shrink: 0;

  &:hover {
    color: #7dd3fc;
    background: rgba(56, 189, 248, 0.18);
    border-color: #38bdf8;
  }

  .table-meta-hint-icon {
    font-size: 13px;
  }
}

.dev-meta-info-trigger {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  height: 22px;
  line-height: 20px;
  padding: 0 8px;
  color: #38bdf8;
  border: 1px dashed rgba(56, 189, 248, 0.4);
  background: rgba(56, 189, 248, 0.06);
  border-radius: 4px;
  cursor: pointer;
  transition: all 0.2s;
  user-select: none;

  &:hover {
    color: #7dd3fc;
    border-color: #38bdf8;
    background: rgba(56, 189, 248, 0.15);
  }
}

:global(.dev-meta-popover) {
  z-index: 3000 !important;
  max-width: 460px !important;
  pointer-events: auto !important;
}

:global(.dev-meta-popover .ant-popover-inner) {
  border-radius: 8px !important;
  background: #1c2030 !important;
  border: 1px solid rgba(255, 255, 255, 0.15) !important;
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.6) !important;
  padding: 0 !important;
}

:global(.dev-meta-popover .ant-popover-inner-content) {
  padding: 0 !important;
}

:global(.dev-meta-popover .ant-popover-arrow) {
  display: none !important;
}

// 提高下拉树在暗黑模式下的高亮可见度
:global(.ant-select-tree-dropdown) {
  .ant-select-tree {
    background: transparent !important;
    color: rgba(255, 255, 255, 0.85) !important;

    .ant-select-tree-node-content-wrapper {
      transition: all 0.2s;
      border-radius: 4px;

      &:hover {
        background: rgba(56, 189, 248, 0.15) !important;
        color: #38bdf8 !important;
      }

      &.ant-select-tree-node-selected {
        background: rgba(56, 189, 248, 0.28) !important;
        color: #38bdf8 !important;
        font-weight: 600 !important;
        border: 1px solid rgba(56, 189, 248, 0.55) !important;
      }
    }
  }
}

:global(.ant-tree) {
  .ant-tree-node-content-wrapper {
    transition: all 0.2s;
    border-radius: 4px;

    &:hover {
      background: rgba(56, 189, 248, 0.15) !important;
      color: #38bdf8 !important;
    }

    &.ant-tree-node-selected {
      background: rgba(56, 189, 248, 0.28) !important;
      color: #38bdf8 !important;
      font-weight: 600 !important;
      border: 1px solid rgba(56, 189, 248, 0.55) !important;
    }
  }
}

.dev-meta-card {
  width: 440px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;

  .dev-meta-card-header {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 13px;
    font-weight: 600;
    color: rgba(255, 255, 255, 0.95);
    padding-bottom: 8px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);

    .dev-meta-card-title {
      color: rgba(255, 255, 255, 0.95);
      font-size: 13px;
    }
  }
}

.dev-meta-detail-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px 12px;
  font-size: 12px;
  line-height: 1.5;

  .meta-item {
    display: flex;
    align-items: flex-start;
    gap: 6px;
    min-width: 0;

    .meta-k {
      flex-shrink: 0;
      color: rgba(255, 255, 255, 0.45);
      font-size: 11.5px;
    }

    .meta-v {
      flex: 1;
      min-width: 0;
      color: rgba(255, 255, 255, 0.85);
      word-break: break-all;
    }

    &.full {
      grid-column: span 2;
    }
  }
}

/* ================= 一体化请求地址栏 (Unified Request Bar) ================= */
.unified-request-bar {
  display: flex;
  align-items: center;
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid rgba(255, 255, 255, 0.12);
  border-radius: 6px;
  padding: 4px 6px;
  margin-bottom: 12px;
  gap: 8px;
  transition: border-color 0.2s;

  &:hover, &:focus-within {
    border-color: #38bdf8;
  }

  .req-protocol-tag {
    padding: 0 10px;
    height: 28px;
    line-height: 28px;
    font-size: 11.5px;
    font-weight: 700;
    color: #38bdf8;
    background: rgba(56, 189, 248, 0.1);
    border-radius: 4px;
    letter-spacing: 0.5px;
    flex-shrink: 0;
  }

  .req-method-select {
    width: 105px;
    flex-shrink: 0;

    :deep(.ant-select-selector) {
      border: none !important;
      background: rgba(255, 255, 255, 0.06) !important;
      border-radius: 4px !important;
      font-weight: 700;
      font-size: 12px;
    }
  }

  .req-url-input {
    flex: 1;
    font-family: 'JetBrains Mono', Consolas, Menlo, Monaco, monospace;
    font-size: 12.5px;

    :deep(input) {
      background: transparent;
      border: none;
      color: rgba(255, 255, 255, 0.9);
    }

    .req-ssl-checkbox {
      font-size: 11px;
      color: rgba(255, 255, 255, 0.65);
      white-space: nowrap;
      margin-left: 6px;
    }
  }

  .req-send-btn {
    border-radius: 4px;
    font-weight: 600;
    padding: 0 16px;
    height: 30px;
    box-shadow: 0 2px 6px rgba(24, 144, 255, 0.35);
    flex-shrink: 0;
  }
}

/* Method badge option colors */
.method-badge-option {
  font-weight: 700;
  font-size: 12px;
}
.method-text-get { color: #52c41a !important; }
.method-text-post { color: #1890ff !important; }
.method-text-put { color: #fa8c16 !important; }
.method-text-delete { color: #ff4d4f !important; }
.method-text-patch { color: #722ed1 !important; }
.method-text-mqtt { color: #13c2c2 !important; }

/* ================= 请求 Tabs 计数与高亮徽标 ================= */
.req-config-tabs {
  :deep(.ant-tabs-nav) {
    margin-bottom: 12px;
  }

  .req-tab-badge {
    display: inline-block;
    padding: 0 5px;
    height: 16px;
    line-height: 16px;
    font-size: 10px;
    font-weight: 600;
    border-radius: 8px;
    background: rgba(24, 144, 255, 0.2);
    color: #38bdf8;
    margin-left: 4px;
  }

  .req-tab-dot {
    display: inline-block;
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: #38bdf8;
    margin-left: 4px;
    vertical-align: middle;
  }
}

/* ================= 右侧调试面板 (Debug Runner Panel) ================= */
.debug-runner-panel {
  width: 530px;
  min-width: 480px;
  border-left: 1px solid rgba(255, 255, 255, 0.08);
  padding-left: 16px;
  display: flex;
  flex-direction: column;
  overflow-y: auto;

  .debug-panel-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 10px;
    flex-wrap: wrap;

    .panel-header-left {
      display: flex;
      align-items: center;
      gap: 6px;

      .panel-title {
        font-size: 13.5px;
        font-weight: 700;
        color: rgba(255, 255, 255, 0.9);
        display: flex;
        align-items: center;
        gap: 6px;
      }

      .panel-sub-hint {
        font-size: 11px;
        color: rgba(255, 255, 255, 0.45);
      }
    }

    .panel-header-actions {
      display: flex;
      align-items: center;
      gap: 8px;

      .token-checkbox {
        font-size: 11.5px;
        color: rgba(255, 255, 255, 0.65);
        white-space: nowrap;
      }

      .quick-send-btn {
        border-radius: 4px;
        font-weight: 600;
      }
    }
  }

  .runner-target-chip {
    display: flex;
    align-items: center;
    gap: 8px;
    background: #141414;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 6px;
    padding: 6px 10px;
    margin-bottom: 10px;

    .chip-method {
      font-size: 11.5px;
      font-weight: 700;
      letter-spacing: 0.5px;
      padding: 1px 6px;
      border-radius: 3px;
      background: rgba(255, 255, 255, 0.06);
    }

    .chip-url {
      flex: 1;
      font-family: 'JetBrains Mono', Consolas, Menlo, Monaco, monospace;
      font-size: 12px;
      color: rgba(255, 255, 255, 0.85);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    .chip-ssl {
      font-size: 10px;
      padding: 0 4px;
      height: 18px;
      line-height: 16px;
      margin-left: auto;
    }
  }

  .result-nav-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 8px;

    .history-count-badge {
      font-size: 11px;
      opacity: 0.75;
      margin-left: 2px;
    }

    .response-status-quick {
      display: flex;
      align-items: center;
      gap: 6px;
      font-size: 11.5px;
      color: rgba(255, 255, 255, 0.75);

      .status-dot {
        width: 6px;
        height: 6px;
        border-radius: 50%;

        &.dot-success { background: #52c41a; box-shadow: 0 0 6px rgba(82, 196, 26, 0.6); }
        &.dot-error { background: #ff4d4f; box-shadow: 0 0 6px rgba(255, 77, 79, 0.6); }
      }

      .time-text {
        color: rgba(255, 255, 255, 0.45);
        font-size: 11px;
      }
    }
  }

  .history-list-container {
    margin-bottom: 8px;

    .history-scroll-list {
      max-height: 140px;
      overflow-y: auto;
      border: 1px solid rgba(255, 255, 255, 0.08);
      border-radius: 6px;
      background: rgba(0, 0, 0, 0.2);

      .history-list-item {
        padding: 6px 10px;
        cursor: pointer;
        display: flex;
        align-items: center;
        gap: 8px;
        border-bottom: 1px solid rgba(255, 255, 255, 0.05);
        transition: background 0.2s;

        &:last-child {
          border-bottom: none;
        }

        &:hover {
          background: rgba(255, 255, 255, 0.04);
        }

        &.active {
          background: rgba(24, 144, 255, 0.15);
          border-left: 2px solid #1890ff;
        }

        .history-item-time {
          font-size: 11.5px;
          font-family: monospace;
          color: rgba(255, 255, 255, 0.75);
        }

        .history-latest-pill {
          font-size: 10px;
          color: #faad14;
          background: rgba(250, 173, 20, 0.12);
          padding: 0 4px;
          border-radius: 3px;
        }
      }
    }

    .history-empty-inline {
      padding: 16px;
      text-align: center;
      color: rgba(255, 255, 255, 0.45);
      font-size: 12px;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 6px;
      border: 1px dashed rgba(255, 255, 255, 0.08);
      border-radius: 6px;
    }
  }

  .meta-action-btn {
    padding: 0 4px;
    font-size: 11px;
    height: auto;
    color: #38bdf8;

    &:hover {
      color: #7dd3fc;
    }
  }

  .debug-empty-state {
    margin-top: 36px;
    padding: 24px 16px;
    text-align: center;
    border: 1px dashed rgba(255, 255, 255, 0.08);
    border-radius: 8px;
    background: rgba(255, 255, 255, 0.015);

    .empty-icon-wrap {
      width: 44px;
      height: 44px;
      border-radius: 50%;
      background: rgba(56, 189, 248, 0.1);
      display: flex;
      align-items: center;
      justify-content: center;
      margin: 0 auto 12px;

      .empty-bolt-icon {
        font-size: 20px;
        color: #38bdf8;
      }
    }

    .empty-title {
      font-size: 13.5px;
      font-weight: 600;
      color: rgba(255, 255, 255, 0.85);
      margin-bottom: 6px;
    }

    .empty-desc {
      font-size: 12px;
      color: rgba(255, 255, 255, 0.45);
      max-width: 320px;
      margin: 0 auto;
      line-height: 1.5;
    }
  }

  .action-btn-debug {
    font-weight: 500;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 0 8px;
    height: 24px;
    line-height: 22px;
    border-radius: 4px;
  }

  .action-icon-btn {
    padding: 0 4px !important;
    font-size: 15px;
    height: 24px;
    line-height: 24px;
    color: rgba(255, 255, 255, 0.85);
    transition: all 0.2s;

    &:hover {
      color: #1677ff;
      transform: scale(1.15);
    }

    &--primary {
      color: #1890ff;
    }

    &.ant-btn-dangerous:hover {
      color: #ff4d4f;
    }
  }
}
</style>
