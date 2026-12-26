<script setup lang="ts">
import { ref, onMounted, watch, computed } from 'vue'
import { message, Modal, theme } from 'ant-design-vue'
import { PlusOutlined, PlayCircleOutlined, EditOutlined, DeleteOutlined, ReloadOutlined, UserOutlined, BlockOutlined, LeftOutlined, RightOutlined, ProjectOutlined, SearchOutlined } from '@ant-design/icons-vue'
import { useUserStore } from '@/stores/user'
import { useProjectStore } from '@/stores/project'
import { suiteApi, caseApi, userApi, versionApi, requirementDocApi, projectApi } from '@/api'
import type { TestSuite, TestCase, User, RequirementDocument, Project } from '@/types'
import SuiteExecution from './SuiteExecution.vue'

const props = withDefaults(
  defineProps<{
    standaloneOnly?: boolean
  }>(),
  { standaloneOnly: false }
)

const { useToken } = theme
const { token } = useToken()

const projectStore = useProjectStore()
const userStore = useUserStore()

// State
const activeSuiteId = ref<string | null>(null)
const loading = ref(false)
const suites = ref<TestSuite[]>([])
const users = ref<User[]>([])
const projects = ref<Project[]>([])
const versions = ref<any[]>([])


// Filters
const searchText = ref('')
const searchStatus = ref<string | undefined>(undefined)
const searchOwner = ref<string | undefined>(undefined)
const searchVersion = ref<string | undefined>(undefined)

// Sidebar State
const sidebarCollapsed = ref(false)
const selectedTaskType = ref<string>('all') // 'all', 'my_todo', 'my_inprogress', 'my_planned'
const pagination = ref({
    current: 1,
    pageSize: 20,
    total: 0,
    showSizeChanger: true,
    showQuickJumper: true,
    position: ['topRight' as const],
})
const toggleSidebar = () => {
    sidebarCollapsed.value = !sidebarCollapsed.value
}

// Initial columns definition - columns will be made reactive to support resizing
const initialColumns = [
  { title: '序号', key: 'index', width: 60, align: 'center' as const },
  { title: '套件ID', dataIndex: 'suite_id', key: 'suite_id', width: 80, align: 'center' as const, resizable: true },
  { title: '套件名称', dataIndex: 'name', key: 'name', resizable: true, width: 220 },
  { title: '状态', key: 'status', width: 100, resizable: true },
  { title: '描述', dataIndex: 'description', key: 'description', ellipsis: true, resizable: true, width: 200 },
  { title: '责任人', key: 'responsible_person', width: 140, resizable: true, ellipsis: true },
  { title: '关联项目', key: 'project', width: 120, resizable: true },
  { title: '关联版本', key: 'versions', width: 200, resizable: true },
  { title: '用例数', dataIndex: ['statistics', 'total'], key: 'case_count', width: 80, resizable: true },
  { title: '执行进度', key: 'execution_stats', width: 220, resizable: true },
  { title: '计划开始时间', key: 'start_at', width: 150, resizable: true },
  { title: '计划结束时间', key: 'end_at', width: 150, resizable: true },
  { title: '实际开始时间', key: 'actual_start_at', width: 150, resizable: true },
  { title: '实际结束时间', key: 'actual_end_at', width: 150, resizable: true },
  { title: '创建人', dataIndex: ['created_by', 'username'], key: 'created_by', width: 120, resizable: true },
  { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 160, resizable: true },
  { title: '操作', key: 'action', width: 220, fixed: 'right' as const },
]

const columns = ref([...initialColumns])

const computedColumns = computed(() => {
    const hasAnyActionPermission = 
        userStore.hasPermission('case:suite:run') || 
        userStore.hasPermission('case:suite:edit') || 
        userStore.hasPermission('case:suite:delete')
    
    if (!hasAnyActionPermission) {
        return columns.value.filter(col => col.key !== 'action')
    }
    return columns.value
})

// Load cached column widths
function loadColumnWidths() {
    const cached = localStorage.getItem('test_suite_column_widths')
    if (cached) {
        try {
            const widths = JSON.parse(cached)
            columns.value = columns.value.map(col => {
                if (widths[col.key as string]) {
                    return { ...col, width: widths[col.key as string] }
                }
                return col
            })
        } catch (e) {
            console.error('Failed to load column widths', e)
        }
    }
}

function handleResizeColumn(w: number, col: any) {
    col.width = w
    // Save to localStorage
    const widths: Record<string, number> = {}
    columns.value.forEach(c => {
        if (c.key && c.width) {
            widths[c.key as string] = c.width as number
        }
    })
    localStorage.setItem('test_suite_column_widths', JSON.stringify(widths))
}

// Fetch Data
async function fetchSuites() {
  loading.value = true
  try {
    const params: any = {
        search: searchText.value,
        status: searchStatus.value,
        version_id: searchVersion.value,
        responsible_person_id: searchOwner.value, // Map owner filter to responsible person for now, or add separate
    }
    if (props.standaloneOnly) {
        params.standalone_only = true
    }

    // Apply sidebar filters
    if (selectedTaskType.value !== 'all') {
        const currentUser = await userApi.me() // Optimization: Cache current user
        if (currentUser) {
             params.responsible_person_id = currentUser.id
             if (selectedTaskType.value === 'my_todo') params.status = 'pending' // Mapping 'todo' to 'pending'
             if (selectedTaskType.value === 'my_inprogress') params.status = 'in_progress'
             if (selectedTaskType.value === 'my_planned') params.status = 'planned'
             if (selectedTaskType.value === 'my_completed') params.status = 'closed'
        }
    }

    // If explicit status is selected in dropdown, override sidebar (or merge logic?)
    if (searchStatus.value) {
        params.status = searchStatus.value
    }
    
    // Explicit owner overrides "My Tasks" implicitly if set? Maybe warn user or just override.
    if (searchOwner.value) {
        params.responsible_person_id = searchOwner.value
    }

    // Pagination
    params.skip = (pagination.value.current - 1) * pagination.value.pageSize
    params.limit = pagination.value.pageSize

    const res: any = await suiteApi.list(params) 
    const items = res.items || (Array.isArray(res) ? res : [])
    suites.value = items
    pagination.value.total = res.total || items.length
  } catch (e) {
    message.error('获取测试套件失败')
  } finally {
    loading.value = false
  }
}

function handleTableChange(pag: any) {
    pagination.value.current = pag.current
    pagination.value.pageSize = pag.pageSize
    fetchSuites()
}

// Reset pagination on filter change
watch([searchText, searchStatus, searchOwner, searchVersion, selectedTaskType], () => {
    pagination.value.current = 1
    fetchSuites()
})

async function fetchUsers() {
    try {
        const res = await userApi.list()
        users.value = res
    } catch (e) {
        console.error('Failed to fetch users', e)
    }
}

async function fetchVersions() {
    if (!projectStore.currentProjectId) return
    try {
        const res: any = await versionApi.list({ project_id: projectStore.currentProjectId })
        const verList = res.items || res || []
        versions.value = Array.isArray(verList) ? verList : []
    } catch (e) {
        console.error('Failed to fetch versions', e)
    }
}

async function fetchProjects() {
    try {
        const res = await projectApi.list({ limit: 1000 })
        projects.value = (res as any).items || res || []
    } catch (e) {
        console.error('Failed to fetch projects', e)
    }
}

// Watchers
watch(() => projectStore.currentProjectId, () => {
    if (projectStore.currentProjectId) {
         fetchVersions()
    }
})

// Debounced Search
let searchTimeout: any;
const onSearch = () => {
    clearTimeout(searchTimeout)
    searchTimeout = setTimeout(() => {
        fetchSuites()
    }, 500)
}

function handleSidebarSelect(type: string) {
    selectedTaskType.value = type
    // creating a mapping for status when clicking sidebar
    if (type === 'all') searchStatus.value = undefined
    else if (type === 'my_todo') searchStatus.value = 'pending'
    else if (type === 'my_inprogress') searchStatus.value = 'in_progress'
    else if (type === 'my_planned') searchStatus.value = 'planned'
    else if (type === 'my_completed') searchStatus.value = 'closed'
    
    fetchSuites()
}

onMounted(() => {
    loadColumnWidths()
    fetchUsers()
    fetchProjects()
    fetchSuites()
    if (projectStore.currentProjectId) {
        fetchVersions()
    }
    fetchAllRequirementDocs()
})


// ============ Create/Edit Modal ============
const modalVisible = ref(false)
const modalTitle = ref('新建测试套件')
const formData = ref<any>({
    name: '',
    description: '',
    project_id: undefined,
    version_ids: [],
    case_ids: [],
    responsible_person_id: undefined,
    status: 'planned'
})
const allCases = ref<TestCase[]>([])
const filteredCases = ref<TestCase[]>([])
const requirementDocs = ref<RequirementDocument[]>([])
const docLoading = ref(false)
const selectedRowKeys = ref<string[]>([])
const filterModule = ref('')
const filterPriority = ref<string | undefined>(undefined)

const selectionColumns = [
    { title: '编号', dataIndex: 'case_number', key: 'case_number', width: 90 },
    { title: '模块', dataIndex: 'module', key: 'module', width: 100, ellipsis: true },
    { title: '用例名称', dataIndex: 'title', key: 'title', ellipsis: true },
    { title: '优先级', dataIndex: 'priority', key: 'priority', width: 70 },
]

const selectionPagination = ref({
    current: 1,
    pageSize: 20,
    size: 'small' as const,
    showSizeChanger: true,
    pageSizeOptions: ['20', '50', '100'],
    showTotal: (total: number) => `共 ${total} 条`,
    hideOnSinglePage: false
})

const selectedDocIds = ref<string[]>([])

async function fetchAllRequirementDocs() {
    try {
        docLoading.value = true
        const docsRes: any = await requirementDocApi.list()
        const docList = (docsRes as any).items || docsRes || []
        // Filter out bad data like "Auth Doc" as requested
        requirementDocs.value = (Array.isArray(docList) ? docList : [])
            .filter((d: any) => d.name && !d.name.includes('Auth Doc'))
    } catch (e) {
        message.warning('获取全部需求文档失败') // Warning instead of error to avoid blocking
    } finally {
        docLoading.value = false
    }
}

async function openCreateModal() {
    modalTitle.value = '新建测试套件'
    selectionPagination.value.current = 1
    formData.value = { 
        name: '', 
        description: '', 
        project_id: projectStore.currentProjectId || undefined,
        version_ids: [],
        status: 'planned'
    }
    selectedDocIds.value = []
    selectedRowKeys.value = []
    allCases.value = []
    filteredCases.value = []
    
    if (formData.value.project_id) {
        await handleProjectChange(formData.value.project_id)
    }
    
    modalVisible.value = true
}

async function handleProjectChange(projectId: string) {
    if (!projectId) return
    formData.value.project_id = projectId
    formData.value.version_ids = []
    
    try {
        const verRes: any = await versionApi.list({ project_id: projectId })
        const verList = (verRes.items || verRes || [])
        versions.value = verList.filter((v: any) => v.status === 'in_progress')
    } catch (e) {
        console.error('Failed to fetch versions', e)
    }
}

async function handleDocChange() {
    const previousCaseIds = new Set(allCases.value.map(c => c.id))

    if (selectedDocIds.value.length > 0) {
        try {
            const allDocCases: any[] = []
            for (const docId of selectedDocIds.value) {
                const res = await caseApi.list({ document_id: docId, limit: 1000 })
                const items = (res as any).items || res || []
                allDocCases.push(...items)
            }
            allCases.value = allDocCases
            
            // Calculate added and removed cases
             const newCaseIds = new Set(allCases.value.map(c => c.id))
            
            // Cases removed (in previous but not in new)
            const removedIds = [...previousCaseIds].filter(id => !newCaseIds.has(id))
            if (removedIds.length > 0) {
                 selectedRowKeys.value = selectedRowKeys.value.filter(id => !removedIds.includes(id))
            }

            // Cases added (in new but not in previous)
            const addedIds = [...newCaseIds].filter(id => !previousCaseIds.has(id))
            if (addedIds.length > 0) {
                // Add new cases to current selection
                selectedRowKeys.value = [...new Set([...selectedRowKeys.value, ...addedIds])]
            }

            filterCases()
        } catch (e) {
            message.error('加载文档关联用例失败')
        }
    } else {
        allCases.value = []
        // Remove all cases from selection if no doc is selected (or just those that were in allCases?)
        // Requirement: "选择文档列表去掉已选择的文档后， 删除已经选择的该文档用例"
        // If all docs removed, all their cases removed.
        const previousIds = [...previousCaseIds]
        selectedRowKeys.value = selectedRowKeys.value.filter(id => !previousIds.includes(id))
        
        filterCases()
    }
}

function handleSelectAll() {
    const keys = filteredCases.value.map(c => c.id)
    selectedRowKeys.value = [...new Set([...selectedRowKeys.value, ...keys])]
}

function handleClearSelection() {
    selectedRowKeys.value = []
}

function filterCases() {
    let filtered = allCases.value
    if (filterModule.value) {
        filtered = filtered.filter(c => c.module?.toLowerCase().includes(filterModule.value.toLowerCase()))
    }
    if (filterPriority.value) {
        filtered = filtered.filter(c => c.priority === filterPriority.value)
    }
    filteredCases.value = filtered
}

async function handleEdit(record: TestSuite) {
    modalTitle.value = '编辑测试套件'
    selectionPagination.value.current = 1
    if (projects.value.length === 0) await fetchProjects()

    const versionIds = record.versions?.map((v: any) => v.id) || []
    
    formData.value = { 
        ...record,
        project_id: record.project_id || (record.project as any)?.id,
        version_ids: versionIds
        // status is already in record
    }

    const projectId = formData.value.project_id
    if (projectId) {
        try {
            const res: any = await versionApi.list({ project_id: projectId })
            const verList = (res.items || res || [])
            versions.value = verList
        } catch (e) {
            console.error('Failed to fetch versions for edit', e)
        }
    }

    try {
        const suiteCases = await suiteApi.getCases(record.id)
        const caseIds = suiteCases.map((sc: any) => sc.case_id)
        selectedRowKeys.value = caseIds

        const docIds = [...new Set(suiteCases.map((sc: any) => sc.case_info?.document_id).filter(id => !!id))]
        selectedDocIds.value = docIds

        if (selectedDocIds.value.length > 0) {
            await handleDocChange()
            selectedRowKeys.value = caseIds
        } else if (caseIds.length > 0) {
            const res = await caseApi.list({ case_ids: caseIds, limit: 1000 })
            const items = (res as any).items || res || []
            allCases.value = Array.isArray(items) ? items : []
            filterCases()
        } else {
            allCases.value = []
            filteredCases.value = []
        }
    } catch (e) {
        message.warning('加载套件已有用例失败')
    }
    
    modalVisible.value = true
}

function handleExecute(record: TestSuite) {
    activeSuiteId.value = record.id
}

function handleBackFromExecution() {
    activeSuiteId.value = null
    fetchSuites()
}

async function handleSave() {
    try {
        const data: any = {
            name: formData.value.name,
            description: formData.value.description,
            status: formData.value.status,
            project_id: formData.value.project_id || (formData.value.project as any)?.id,
            responsible_person_id: formData.value.responsible_person_id,
            owner_id: formData.value.owner_id,
            version_ids: (formData.value.version_ids || []).map((v: any) => typeof v === 'object' ? v.id : v),
            case_ids: selectedRowKeys.value
        }

        if (!data.project_id && projectStore.currentProjectId) {
            data.project_id = projectStore.currentProjectId
        }

        if (formData.value.id) {
            const suiteId = formData.value.id
            await suiteApi.update(suiteId, data)
            
            // Sync cases - simplified for robust update
             const existingCases = await suiteApi.getCases(suiteId)
            const existingIds = existingCases.map((c: any) => c.case_id)
            const newIds = selectedRowKeys.value
            
            const toAdd = newIds.filter(id => !existingIds.includes(id))
            if (toAdd.length) await suiteApi.addCases(suiteId, toAdd)
            
            const toRemove = existingIds.filter((id: string) => !newIds.includes(id))
            for (const id of toRemove) await suiteApi.removeCase(suiteId, id)

            message.success('更新成功')
        } else {
            if (!data.name) {
                message.error('请输入套件名称')
                return
            }
            await suiteApi.create(data)
            message.success('新建成功')
        }
        modalVisible.value = false
        fetchSuites()
    } catch (e: any) {
        const msg = e.response?.data?.detail 
        message.error(Array.isArray(msg) ? msg.map((err: any) => err.msg).join(', ') : (msg || '保存失败'))
    }
}

function handleDelete(record: TestSuite) {
    Modal.confirm({
        title: '确认删除',
        content: `确定删除测试套件 ${record.name} 吗？`,
        okType: 'danger',
        async onOk() {
            try {
                await suiteApi.delete(record.id)
                message.success('删除成功')
                fetchSuites()
            } catch (e: any) {
                message.error(e.response?.data?.detail || '删除失败')
            }
        }
    })
}

// Status Map
const statusMap: Record<string, string> = {
    'waiting_build': 'warning',
    'planned': 'default',
    'pending': 'processing',
    'in_progress': 'warning',
    'running': 'warning',
    'closed': 'success',
    'completed': 'success',
    'archived': 'error'
}
const statusTextMap: Record<string, string> = {
    'waiting_build': '待提测',
    'planned': '计划中',
    'pending': '待执行',
    'in_progress': '进行中',
    'running': '进行中',
    'closed': '已结轮',
    'completed': '已完成',
    'archived': '已归档'
}

</script>

<template>
  <div class="test-suites-page" :style="{ background: token.colorBgContainer }">
    <!-- Execution View -->
    <SuiteExecution 
        v-if="activeSuiteId" 
        :suiteId="activeSuiteId" 
        @back="handleBackFromExecution" 
    />

    <!-- List View -->
    <div v-else class="main-layout">
        <!-- Sidebar -->
        <div class="left-panel" :class="{ collapsed: sidebarCollapsed }" :style="{ background: token.colorBgContainer }">
            <div class="sidebar-content" v-show="!sidebarCollapsed">
                <div class="panel-header">
                    <h3>任务视图</h3>
                </div>
                <div class="task-list">
                    <div class="task-item" :class="{ active: selectedTaskType === 'all' }" @click="handleSidebarSelect('all')">
                        <ProjectOutlined /> <span>全部任务</span>
                    </div>
                    <div class="task-group-title">我的任务</div>
                    <div class="task-item" :class="{ active: selectedTaskType === 'my_todo' }" @click="handleSidebarSelect('my_todo')">
                        <span class="dot pending"></span> <span>待办任务</span>
                    </div>
                    <div class="task-item" :class="{ active: selectedTaskType === 'my_inprogress' }" @click="handleSidebarSelect('my_inprogress')">
                        <span class="dot running"></span> <span>进行中</span>
                    </div>
                    <div class="task-item" :class="{ active: selectedTaskType === 'my_planned' }" @click="handleSidebarSelect('my_planned')">
                         <span class="dot planned"></span> <span>计划中</span>
                    </div>
                    <div class="task-item" :class="{ active: selectedTaskType === 'my_completed' }" @click="handleSidebarSelect('my_completed')">
                         <span class="dot completed"></span> <span>已完成</span>
                    </div>
                </div>
            </div>
            
        </div>
            
        <div class="sidebar-toggle" @click="toggleSidebar" :style="{ left: sidebarCollapsed ? '0' : '240px' }">
            <RightOutlined v-if="sidebarCollapsed" />
            <LeftOutlined v-else />
        </div>

        <!-- Right Content -->
        <div class="right-panel">
            <div class="page-header">
                <div class="header-title">
                    <BlockOutlined class="header-icon" :style="{ background: token.colorWarningBg, color: token.colorWarning }"/>
                    <div>
                    <h2>测试套件</h2>
                    <p class="header-desc">管理和执行测试用例集合</p>
                    </div>
                </div>
                <div class="header-actions">
                    <a-button @click="fetchSuites">
                            <ReloadOutlined /> 刷新
                    </a-button>
                    <a-button type="primary" @click="openCreateModal" v-if="userStore.hasPermission('case:suite:edit')">
                            <PlusOutlined /> 新建套件
                    </a-button>
                </div>
            </div>

            <!-- Search Bar -->
            <div class="search-bar" style="margin-bottom: 16px; display: flex; gap: 12px; flex-wrap: wrap;">
                <a-input 
                    v-model:value="searchText" 
                    placeholder="搜索套件名称/描述" 
                    allowClear 
                    @change="onSearch"
                    style="width: 250px"
                    class="dark-input"
                >
                    <template #prefix><SearchOutlined /></template>
                </a-input>
                
                <a-select 
                    v-model:value="searchStatus" 
                    placeholder="状态筛选" 
                    style="width: 120px" 
                    allowClear 
                    @change="fetchSuites"
                    class="dark-select"
                >
                    <a-select-option value="waiting_build">待提测</a-select-option>
                    <a-select-option value="pending">待执行</a-select-option>
                    <a-select-option value="in_progress">进行中</a-select-option>
                    <a-select-option value="closed">已结轮</a-select-option>
                </a-select>

                <a-select 
                    v-model:value="searchOwner" 
                    placeholder="责任人" 
                    style="width: 120px" 
                    allowClear 
                    @change="fetchSuites"
                    class="dark-select"
                >
                    <a-select-option v-for="u in users" :key="u.id" :value="u.id">{{ u.username }}</a-select-option>
                </a-select>

                <a-select 
                    v-model:value="searchVersion" 
                    placeholder="关联版本" 
                    style="width: 180px" 
                    allowClear 
                    @change="fetchSuites"
                    class="dark-select"
                >
                    <a-select-option value="null" style="font-style: italic; color: #888;">未关联版本</a-select-option>
                    <a-select-option v-for="v in versions" :key="v.id" :value="v.id">
                        {{ v.version_name }} ({{ v.version_number }})
                    </a-select-option>
                </a-select>
            </div>
            
            <div class="table-container">
                <a-table 
                    :columns="computedColumns" 
                    :data-source="suites" 
                    :loading="loading" 
                    row-key="id"
                    v-model:pagination="pagination"
                    @change="handleTableChange"
                    @resizeColumn="handleResizeColumn"
                    :scroll="{ x: 2400, y: 'calc(100vh - 300px)' }"
                    sticky
                >
                    <template #bodyCell="{ column, record, index }">
                        <template v-if="column.key === 'project'">
                            <a-tooltip :title="record.project?.name">
                                <a-tag color="blue" style="max-width: 100px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; margin: 0;">
                                    {{ record.project?.name || '未知项目' }}
                                </a-tag>
                            </a-tooltip>
                        </template>

                        <template v-if="column.key === 'name'">
                            <a-tooltip :title="record.name">
                                <span 
                                    v-if="userStore.hasPermission('case:suite:run')"
                                    style="font-weight: 500; cursor: pointer; color: #177ddc;" 
                                    @click="handleExecute(record)"
                                >
                                    {{ record.name }}
                                </span>
                                <span v-else style="font-weight: 500;">
                                    {{ record.name }}
                                </span>
                            </a-tooltip>
                        </template>
                        <template v-if="column.key === 'index'">
                        {{ (pagination.current - 1) * pagination.pageSize + index + 1 }}
                    </template>
                    <template v-if="column.key === 'status'">
                            <a-badge :status="statusMap[record.status] as any" :text="statusTextMap[record.status] || record.status" />
                        </template>

                        <template v-if="column.key === 'responsible_person'">
                            <div style="display: flex; align-items: center; gap: 8px; width: 100%; overflow: hidden;">
                                <a-avatar :size="24" :src="users.find(u => u.id === record.responsible_person_id)?.avatar" style="flex-shrink: 0;">
                                    <template #icon><UserOutlined /></template>
                                </a-avatar>
                                <span style="overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
                                    {{ users.find(u => u.id === record.responsible_person_id)?.username || '未分配' }}
                                </span>
                            </div>
                        </template>
                        <template v-if="column.key === 'execution_stats'">
                            <div v-if="record.statistics">
                                <a-progress 
                                    :percent="record.statistics.pass_rate" 
                                    size="small" 
                                    :status="record.statistics.pass_rate === 100 ? 'success' : 'active'" 
                                />
                                <div style="font-size: 12px; color: #666; display: flex; justify-content: space-between;">
                                    <span>通: {{ record.statistics.passed || 0 }}</span>
                                    <span>败: {{ record.statistics.failed || 0 }}</span>
                                    <span>阻: {{ record.statistics.blocked || 0 }}</span>
                                    <span>下: {{ record.statistics.next_version || 0 }}</span>
                                    <span>总: {{ record.statistics.total || 0 }}</span>
                                </div>
                            </div>
                            <span v-else style="color: #ccc">暂无数据</span>
                        </template>
                        <template v-if="column.key === 'versions'">
                            <a-space wrap>
                                <a-tag v-for="v in record.versions" :key="v.id" color="cyan">
                                    {{ v.version_name }} ({{ v.version_number }})
                                </a-tag>
                            </a-space>
                        </template>
                        <template v-if="column.key === 'start_at'">
                            {{ record.start_at ? String(record.start_at).slice(0, 16).replace('T', ' ') : '-' }}
                        </template>
                        <template v-if="column.key === 'end_at'">
                            {{ record.end_at ? String(record.end_at).slice(0, 16).replace('T', ' ') : '-' }}
                        </template>
                        <template v-if="column.key === 'actual_start_at'">
                            {{ record.actual_start_at ? String(record.actual_start_at).slice(0, 16).replace('T', ' ') : '-' }}
                        </template>
                        <template v-if="column.key === 'actual_end_at'">
                            {{ record.actual_end_at ? String(record.actual_end_at).slice(0, 16).replace('T', ' ') : '-' }}
                        </template>
                        <template v-if="column.key === 'created_at'">
                            {{ new Date(record.created_at).toLocaleString() }}
                        </template>
                        <template v-if="column.key === 'action'">
                            <a-space>
                                <a-button type="primary" size="small" ghost @click="handleExecute(record)" v-if="userStore.hasPermission('case:suite:run')">
                                    <PlayCircleOutlined /> 执行
                                </a-button>
                                <a-button type="link" size="small" @click="handleEdit(record)" v-if="userStore.hasPermission('case:suite:edit')">
                                    <EditOutlined /> 编辑
                                </a-button>
                                <a-button type="link" danger size="small" @click="handleDelete(record)" v-if="userStore.hasPermission('case:suite:delete')">
                                    <DeleteOutlined /> 删除
                                </a-button>
                            </a-space>
                        </template>
                    </template>
            </a-table>
            </div>
        </div>
    </div>

    <!-- Create/Edit Modal -->
    <a-modal 
        v-model:open="modalVisible" 
        :title="modalTitle" 
        width="1000px" 
        @ok="handleSave"
        style="top: 20px"
    >
        <a-form layout="vertical">
            <a-row :gutter="24">
                <!-- Left Pane: Suite Info -->
                <a-col :span="6" class="modal-left-pane">
                    <div class="pane-content">
                        <h3 style="margin-bottom: 20px;">基本信息</h3>
                        <a-form-item label="套件名称" required>
                            <a-input v-model:value="formData.name" placeholder="请输入套件名称" class="dark-input" />
                        </a-form-item>
                        <a-form-item label="描述">
                            <a-textarea v-model:value="formData.description" :rows="3" placeholder="描述该套件的执行范围或目的" class="dark-input" />
                        </a-form-item>
                         <a-form-item label="状态" required>
                            <a-select v-model:value="formData.status" class="dark-select">
                                <a-select-option value="planned">计划中</a-select-option>
                                <a-select-option value="pending">待执行</a-select-option>
                                <a-select-option value="running">进行中</a-select-option>
                                <a-select-option value="completed">已完成</a-select-option>
                            </a-select>
                        </a-form-item>
                        
                            <a-form-item label="关联项目" required tooltip="仅显示活动中的项目">
                                <a-select 
                                    v-model:value="formData.project_id" 
                                    placeholder="请选择项目"
                                    @change="handleProjectChange"
                                    class="dark-select"
                                    show-search
                                    :filter-option="(input: string, option: any) => (option?.label || '').toLowerCase().includes(input.toLowerCase())"
                                >
                                    <a-select-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name">
                                        {{ p.name }}
                                    </a-select-option>
                                </a-select>
                            </a-form-item>

                        <a-form-item label="责任人" required>
                            <a-select 
                                v-model:value="formData.responsible_person_id" 
                                placeholder="请选择责任人"
                                class="dark-select"
                                show-search
                                :filter-option="(input: string, option: any) => (option?.label || '').toLowerCase().includes(input.toLowerCase())"
                            >
                                <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.username">
                                    <a-space>
                                        <a-avatar :size="20" :src="u.avatar"><template #icon><UserOutlined /></template></a-avatar>
                                        {{ u.username }}
                                    </a-space>
                                </a-select-option>
                            </a-select>
                        </a-form-item>

                        <a-form-item label="关联版本" required tooltip="请选择套件关联的一个或多个版本">
                            <a-select 
                                v-model:value="formData.version_ids" 
                                mode="multiple" 
                                placeholder="请选择版本"
                                style="width: 100%"
                                class="dark-select"
                                show-search
                                :filter-option="(input: string, option: any) => (option?.label || '').toLowerCase().includes(input.toLowerCase())"
                            >
                                <a-select-option v-for="v in versions" :key="v.id" :value="v.id" :label="v.version_name">
                                    {{ v.version_name }} ({{ v.version_number }})
                                </a-select-option>
                            </a-select>
                        </a-form-item>
                    </div>
                </a-col>

                <!-- Right Pane: Case Selection -->
                <a-col :span="18" class="modal-right-pane">
                    <div class="pane-content">
                        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px;">
                            <h3 style="margin: 0;">选择测试用例</h3>
                            <span style="color: #8c8c8c; font-size: 13px;">已选 {{ selectedRowKeys.length }} 条用例</span>
                        </div>
                        
    <div style="display: flex; gap: 8px; margin-bottom: 12px; align-items: start;">
                            <a-select
                                v-model:value="selectedDocIds"
                                mode="multiple"
                                placeholder="按需求文档展示用例"
                                @change="handleDocChange"
                                allowClear
                                style="flex: 1"
                                :loading="docLoading"
                                max-tag-count="responsive"
                                show-search
                                :filter-option="(input: string, option: any) => (option?.label || '').toLowerCase().includes(input.toLowerCase())"
                                class="dark-select"
                                :listHeight="320"
                            >
                                <a-select-option v-for="doc in requirementDocs" :key="doc.id" :value="doc.id" :label="doc.name + ' ' + (doc.code || '')">
                                    {{ doc.name }} <span style="color: #8c8c8c; font-size: 11px">({{ doc.code || 'DOC' }})</span>
                                </a-select-option>
                            </a-select>
                        </div>

                        <div style="display: flex; gap: 8px; margin-bottom: 12px; background: #262626; padding: 8px; border-radius: 4px; border: 1px solid #303030;">
                            <a-input 
                                v-model:value="filterModule" 
                                placeholder="筛选模块" 
                                size="small" 
                                style="width: 140px"
                                allow-clear
                                @change="filterCases"
                                class="dark-input"
                            />
                            <a-select
                                v-model:value="filterPriority"
                                placeholder="筛选优先级"
                                size="small"
                                style="width: 110px"
                                allow-clear
                                @change="filterCases"
                                class="dark-select"
                            >
                                <a-select-option value="P0">P0</a-select-option>
                                <a-select-option value="P1">P1</a-select-option>
                                <a-select-option value="P2">P2</a-select-option>
                                <a-select-option value="P3">P3</a-select-option>
                            </a-select>
                            
                            <div style="flex: 1"></div>
                            <a-button @click="handleSelectAll" size="small">全选</a-button>
                            <a-button @click="handleClearSelection" size="small">清空</a-button>
                        </div>

                        <div class="case-selection-table" style="border: 1px solid #f0f0f0; border-radius: 4px; overflow: hidden;">
                            <a-table
                                :columns="selectionColumns"
                                :data-source="filteredCases"
                                :row-selection="{ selectedRowKeys: selectedRowKeys, onChange: (keys: any) => selectedRowKeys = keys, preserveSelectedRowKeys: true }"
                                row-key="id"
                                size="small"
                                :pagination="selectionPagination"
                                @change="(pag: any) => { selectionPagination.current = pag.current; selectionPagination.pageSize = pag.pageSize; }"
                                :scroll="{ y: 400 }"
                            />
                        </div>
                    </div>
                </a-col>
            </a-row>
        </a-form>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.test-suites-page {
  height: 100%;
  overflow: hidden;
  display: flex;
  flex-direction: column;

  .main-layout {
      flex: 1;
      display: flex;
      min-height: 0; // Prevent flex overflow
      position: relative;
  }

  /* Sidebar Styles */
  .left-panel {
      width: 240px;
      border-right: 1px solid #303030; // Dark border
      display: flex;
      flex-direction: column;
      // position: relative; // Absolute toggle button target
      transition: width 0.3s;
      background: #141414; // Force dark background
      
      &.collapsed {
          width: 0;
          overflow: hidden;
          border: none;
      }
      
      .sidebar-content {
          flex: 1;
          display: flex;
          flex-direction: column;
          padding: 16px;
          overflow-y: auto;
          
          .panel-header {
              margin-bottom: 20px;
              h3 { margin: 0; font-weight: 500; font-size: 16px; color: #fff; }
          }
          
          .task-group-title {
              color: #8c8c8c;
              font-size: 12px;
              margin: 16px 0 8px;
              padding-left: 12px;
              text-transform: uppercase;
              letter-spacing: 0.5px;
          }
          
          .task-list {
              display: flex;
              flex-direction: column;
              gap: 4px;
          }
          
          .task-item {
              padding: 10px 12px;
              cursor: pointer;
              border-radius: 6px;
              display: flex;
              align-items: center;
              gap: 12px;
              color: rgba(255, 255, 255, 0.85);
              font-size: 14px;
              transition: all 0.2s;
              
              &:hover {
                  background: rgba(255, 255, 255, 0.1);
              }
              
              &.active {
                  background: rgba(24, 144, 255, 0.2);
                  color: #40a9ff;
              }
              
              .dot {
                  width: 8px;
                  height: 8px;
                  border-radius: 50%;
                  display: inline-block;
                  
                  &.pending { background: #faad14; }
                  &.running { background: #1890ff; }
                  &.planned { background: #8c8c8c; }
                  &.completed { background: #52c41a; }
              }
          }
      }
  }

  /* Toggle button positioned absolute to the main container wrapper */
  .sidebar-toggle {
          position: absolute; 
          left: 240px;
          top: 50%;
          transform: translateY(-50%);
          width: 20px;
          height: 48px;
          background: #303030;
          border: 1px solid #434343;
          border-radius: 0 4px 4px 0;
          display: flex;
          align-items: center;
          justify-content: center;
          cursor: pointer;
          z-index: 1000;
          color: #a6a6a6;
          transition: all 0.3s cubic-bezier(0.2, 0, 0, 1) 0s;
          box-shadow: 2px 0 8px rgba(0,0,0,0.15);
          
          &:hover {
              color: #fff;
              border-color: #1890ff;
              background: #434343;
          }
      }
      
  &.collapsed .sidebar-toggle {
      left: 0;
  }

  .right-panel {
      flex: 1;
      padding: 24px;
      overflow: auto; // Outer container handles scrolling
      display: flex;
      flex-direction: column;
      min-width: 0;
      
      .page-header {
        display: flex;
        justify-content: space-between;
        align-items: center;
        margin-bottom: 24px;
        flex-shrink: 0;
        
        .header-title {
            display: flex;
            align-items: center;
            gap: 16px;
            
            .header-icon {
                font-size: 32px;
                padding: 8px;
                border-radius: 8px;
            }
            
            h2 { margin: 0; font-size: 20px; font-weight: 500; }
            .header-desc { margin: 4px 0 0; color: #8c8c8c; }
        }
    }
  }

  .table-container {
      flex: 1;
      overflow: hidden; // Prevent outer scroll
      background: #141414;
      border-radius: 8px;
      // Scrollbar customization
      &::-webkit-scrollbar {
          width: 8px;
          height: 8px;
      }
      &::-webkit-scrollbar-thumb {
          background: #434343;
          border-radius: 4px;
      }
      &::-webkit-scrollbar-track {
          background: transparent;
      }
  }

  .dark-input {
      background: #141414 !important;
      border-color: #434343 !important;
      color: #d9d9d9 !important;
      
      &:hover, &:focus {
          border-color: #1890ff !important;
      }
  }

  .dark-select {
      :deep(.ant-select-selector) {
          background-color: #141414 !important;
          border-color: #434343 !important;
          color: #d9d9d9 !important;
      }
      
      &:hover :deep(.ant-select-selector) {
           border-color: #1890ff !important;
      }
  }
}

/* Modal Styles */
:deep(.ant-modal-content) {
    background-color: #1f1f1f !important;
    color: rgba(255, 255, 255, 0.85);
}
:deep(.ant-modal-header) {
    background-color: #1f1f1f !important;
    border-bottom: 1px solid #303030;
    .ant-modal-title { color: #fff; }
}
:deep(.ant-modal-footer) {
    border-top: 1px solid #303030;
    background-color: #1f1f1f !important;
}

.modal-left-pane {
    display: flex;
    flex-direction: column;
    border-right: 1px solid #303030;
    padding-right: 12px;
}

.modal-right-pane {
    display: flex;
    flex-direction: column;
    padding-left: 12px;
}

.pane-content {
    height: 100%;
    display: flex;
    flex-direction: column;
}

.case-selection-table {
    border: 1px solid #303030 !important;
    border-radius: 4px;
    overflow: hidden;
    background: #141414;
}

:deep(.ant-table.ant-table-small) {
    background: transparent;
    .ant-table-thead > tr > th {
        background: #262626 !important;
        color: #8c8c8c;
        border-bottom: 1px solid #303030;
        position: sticky; // CSS sticky header
        top: 0;
        z-index: 10;
    }
    .ant-table-tbody > tr > td {
        border-bottom: 1px solid #303030;
        background: #141414 !important;
        color: rgba(255, 255, 255, 0.85);
    }
    .ant-table-tbody > tr:hover > td {
        background: rgba(255, 255, 255, 0.08) !important;
    }
}

/* Enhanced Internal Scrollbars */
:deep(.ant-table-body), 
:deep(.ant-table-content),
:deep(.ant-table-header) {
    &::-webkit-scrollbar {
        width: 14px !important;
        height: 14px !important;
    }
    &::-webkit-scrollbar-thumb {
        background: #595959 !important;
        border-radius: 7px !important;
        border: 2px solid #1f1f1f !important;
        
        &:hover {
            background: #6e6e6e !important;
        }
    }
    &::-webkit-scrollbar-track {
        background: #1f1f1f !important;
    }
}

/* Ensure horizontal scrollbar is always visible and easy to grab */
:deep(.ant-table-header) {
    background: #1f1f1f !important;
}
</style>
