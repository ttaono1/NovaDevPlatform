<!--
测试用例库页面

功能：
- 左侧树形面板：测试项目列表
- 右侧用例表格：当前选中项目下的测试用例
- 支持新建、编辑、删除、批量操作
-->

<script setup lang="ts">
import { ref, computed, watch, onMounted, onActivated, reactive } from 'vue'
import { message, Modal, theme } from 'ant-design-vue'
import {
  EditOutlined,
  DeleteOutlined,
  ExportOutlined,
  DownloadOutlined,
  DownOutlined,
  SearchOutlined,
  ImportOutlined,
  PlusOutlined,
  LeftOutlined,
  RightOutlined,
  FileTextOutlined,
  UploadOutlined,
  FolderOutlined
} from '@ant-design/icons-vue'

import { caseApi, requirementDocApi, aiApi } from '@/api'
import type { TestCase, RequirementDocument } from '@/types'
import CaseFormModal from './CaseFormModal.vue'
import { useUserStore } from '@/stores/user'

const userStore = useUserStore()

// const projectStore = useProjectStore()
const { useToken } = theme
const { token } = useToken()

onActivated(async () => {
    fetchDocs()
})

const docs = ref<any[]>([])
const selectedDocId = ref<string | null>(null)
const selectedDocKeys = ref<string[]>([])
const docSearchText = ref('')

const docTreeData = computed(() => {
    const map = new Map()
    const roots: any[] = []
    
    // Create nodes map
    docs.value.forEach(doc => {
        map.set(doc.id, { ...doc, children: [], key: doc.id, title: doc.name })
    })
    
    // Build tree
    docs.value.forEach(doc => {
        const node = map.get(doc.id)
        if (doc.parent_id && map.has(doc.parent_id)) {
            map.get(doc.parent_id).children.push(node)
        } else {
            roots.push(node)
        }
    })
    
    // If search text exists, filter the tree (basic flat view for search is easier, but let's just use tree structure and a-tree will filter somewhat, or we return flat if searching)
    if (docSearchText.value) {
        const lowerSearch = docSearchText.value.toLowerCase()
        return docs.value
            .filter(d => d.name.toLowerCase().includes(lowerSearch) || (d.code && d.code.toLowerCase().includes(lowerSearch)))
            .map(d => ({ ...d, key: d.id, title: d.name }))
    }
    
    return roots
})

const availableParentTreeData = computed(() => {
    const currentId = docForm.value.id
    
    // Check recursively if nodeId is a descendant of targetParentId
    const isDescendant = (nodeId: string, targetParentId: string): boolean => {
        let current = docs.value.find(d => d.id === nodeId)
        while (current && current.parent_id) {
            if (current.parent_id === targetParentId) return true
            current = docs.value.find(d => d.id === current.parent_id)
        }
        return false
    }

    const buildSelectTree = (nodes: any[]): any[] => {
        return nodes
            .filter(node => node.is_folder)
            .map(node => {
                const isSelf = node.id === currentId
                const isChild = currentId ? isDescendant(node.id, currentId) : false
                const disabled = isSelf || isChild
                
                return {
                    id: node.id,
                    title: node.name,
                    value: node.id,
                    disabled: disabled,
                    children: node.children && node.children.length ? buildSelectTree(node.children) : []
                }
            })
    }

    return buildSelectTree(docTreeData.value)
})

watch(selectedDocKeys, (val) => {
    if (val && val.length > 0) {
        selectedDocId.value = val[0]
    } else {
        selectedDocId.value = null
    }
})

watch(selectedDocId, (val) => {
    if (val && (!selectedDocKeys.value.length || selectedDocKeys.value[0] !== val)) {
        selectedDocKeys.value = [val]
    }
})

const onDropDoc = async (info: any) => {
    const dropKey = info.node.key;
    const dragKey = info.dragNode.key;
    const dropPos = info.node.pos.split('-');
    const dropPosition = info.dropPosition - Number(dropPos[dropPos.length - 1]);
    
    const dragObj = docs.value.find(d => d.id === dragKey);
    const dropObj = docs.value.find(d => d.id === dropKey);
    
    if (!dragObj || !dropObj) return;

    let newParentId = null;
    
    // If dropped inside a folder
    if (info.dropToGap === false) {
        if (!dropObj.is_folder) {
            message.warning("只能拖拽到文件夹中");
            return;
        }
        newParentId = dropKey;
    } else {
        // Dropped to gap (sibling)
        newParentId = dropObj.parent_id;
    }
    
    // Prevent dragging a node into itself or its descendants
    const isDescendant = (nodeId: string, targetParentId: string): boolean => {
        let current = docs.value.find(d => d.id === nodeId);
        while (current && current.parent_id) {
            if (current.parent_id === targetParentId) return true;
            current = docs.value.find(d => d.id === current.parent_id);
        }
        return false;
    };
    
    if (dragKey === newParentId || (newParentId && isDescendant(newParentId, dragKey))) {
        message.warning("不能将文件夹移动到自身或其子文件夹中");
        return;
    }
    
    // Get all siblings at the target parent (excluding the dragged item)
    const siblings = docs.value
        .filter(d => d.parent_id === newParentId && d.id !== dragKey)
        .sort((a, b) => {
            if (a.sort_order !== b.sort_order) {
                return a.sort_order - b.sort_order;
            }
            return new Date(b.created_at).getTime() - new Date(a.created_at).getTime();
        });
        
    // Find drop index among siblings
    const dropIndex = siblings.findIndex(s => s.id === dropKey);
    let targetIndex = 0;
    
    if (info.dropToGap === false) {
        // Dropped directly on a folder -> append to end of its children
        targetIndex = siblings.length;
    } else {
        if (dropPosition === -1 || dropPosition === 0) {
            // Dropped in gap above dropObj
            targetIndex = dropIndex >= 0 ? dropIndex : 0;
        } else {
            // Dropped in gap below dropObj
            targetIndex = dropIndex >= 0 ? dropIndex + 1 : siblings.length;
        }
    }
    
    // Insert dragObj into target position
    siblings.splice(targetIndex, 0, dragObj);
    
    // Save new sort order for all affected siblings
    const updatePromises = siblings.map((sibling, idx) => {
        const nextOrder = idx * 10;
        const isDragged = sibling.id === dragKey;
        const parentChanged = sibling.parent_id !== newParentId;
        const orderChanged = sibling.sort_order !== nextOrder;
        
        if (isDragged || parentChanged || orderChanged) {
            return requirementDocApi.update(sibling.id, {
                parent_id: newParentId,
                sort_order: nextOrder
            });
        }
        return Promise.resolve();
    });
    
    try {
        await Promise.all(updatePromises);
        message.success('移动及排序成功');
        fetchDocs();
    } catch (e) {
        message.error('移动及排序失败');
    }
}

const selectedDoc = computed(() => docs.value.find(d => d.id === selectedDocId.value))

// ============ 测试用例 ============

const cases = ref<TestCase[]>([])
const loading = ref(false)
const caseSearchText = ref('')
const selectedRowKeys = ref<string[]>([])

// Table Column Definitions
const allColumns = ref([
  { title: '用例ID', dataIndex: 'case_number', key: 'case_number', width: 120, resizable: true },
  { title: '模块', dataIndex: 'module', key: 'module', width: 140, minWidth: 100, maxWidth: 250, resizable: true, ellipsis: true },
  { title: '用例名称', dataIndex: 'title', key: 'title', width: 320, minWidth: 200, maxWidth: 600, resizable: true, ellipsis: true },
  { title: '优先级', dataIndex: 'priority', key: 'priority', width: 80, resizable: true },
  { title: '前置条件', dataIndex: 'precondition', key: 'precondition', width: 180, minWidth: 100, maxWidth: 400, resizable: true, ellipsis: true },
  { title: '测试步骤', dataIndex: 'steps', key: 'steps', width: 240, minWidth: 150, maxWidth: 500, resizable: true, ellipsis: true },
  { title: '预期结果', dataIndex: 'expected_result', key: 'expected_result', width: 240, minWidth: 150, maxWidth: 500, resizable: true, ellipsis: true },
  { title: '创建人', dataIndex: ['created_by', 'username'], key: 'creator', width: 100, resizable: true },
  { title: '更新时间', dataIndex: 'updated_at', key: 'updated_at', width: 160, resizable: true },
  { title: '状态', dataIndex: 'status', key: 'status', width: 90, resizable: true },
  { title: '用例类型', dataIndex: 'case_type', key: 'case_type', width: 100, resizable: true },
  { title: '操作', key: 'action', width: 100, fixed: 'right' as const },
])

// 可见列管理
const DEFAULT_COLUMNS = ['case_number', 'module', 'title', 'priority', 'status', 'case_type', 'updated_at', 'action']
const STORAGE_KEY = 'case_list_visible_columns'
const visibleColumnsKeys = ref(JSON.parse(localStorage.getItem(STORAGE_KEY) || JSON.stringify(DEFAULT_COLUMNS)))

watch(visibleColumnsKeys, (newKeys) => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(newKeys))
}, { deep: true })

// 列宽持久化管理
const COLUMN_WIDTHS_KEY = 'case_list_column_widths'
const columnWidths = ref<Record<string, number>>(
    JSON.parse(localStorage.getItem(COLUMN_WIDTHS_KEY) || '{}')
)

const sidebarCollapsed = ref(false)
const toggleSidebar = () => {
    sidebarCollapsed.value = !sidebarCollapsed.value
}

const columns = computed(() => {
    const selectedKeys = new Set(visibleColumnsKeys.value)
    
    // Check if user has permission to see action column
    const hasAnyActionPermission = 
        userStore.hasPermission('case:list:edit') || 
        userStore.hasPermission('case:list:delete')
    
    const finalCols = allColumns.value
        .filter(col => selectedKeys.has(col.key || '') && col.key !== 'action')
        .map(col => ({
            ...col,
            width: columnWidths.value[col.key || ''] || col.width,
            ellipsis: false // 禁用 antd 默认单行省略以防和自定义调整列宽冲突
        }))
        
    // 注入避风港填充列，完全吸收剩余宽度以防拉动某列时相邻列变形
    finalCols.push({
        title: '',
        key: 'filler',
        resizable: false,
        className: 'table-filler-col'
    } as any)
    
    // 放置操作列在最右侧
    if (hasAnyActionPermission) {
        const actionCol = allColumns.value.find(c => c.key === 'action')
        if (actionCol) {
            finalCols.push({
                ...actionCol,
                width: columnWidths.value['action'] || actionCol.width,
                ellipsis: actionCol.ellipsis || false
            })
        }
    }
    
    return finalCols
})

const tableScrollX = computed(() => {
    return columns.value.reduce((total, col) => {
        if (col.key === 'filler') return total
        return total + (typeof col.width === 'number' ? col.width : 100)
    }, 0)
})

// ============ 左侧栏拖拽调整宽度 ============
const SIDEBAR_WIDTH_KEY = 'case_list_sidebar_width'
const DEFAULT_SIDEBAR_WIDTH = 260
const sidebarWidth = ref(Number(localStorage.getItem(SIDEBAR_WIDTH_KEY)) || DEFAULT_SIDEBAR_WIDTH)
const isResizingSidebar = ref(false)

function startSidebarResize(e: MouseEvent) {
    isResizingSidebar.value = true
    const startX = e.clientX
    const startWidth = sidebarWidth.value
    
    function onMouseMove(moveEvent: MouseEvent) {
        if (!isResizingSidebar.value) return
        const dx = moveEvent.clientX - startX
        let newWidth = startWidth + dx
        if (newWidth < 200) newWidth = 200
        if (newWidth > 800) newWidth = 800
        sidebarWidth.value = newWidth
    }
    
    function onMouseUp() {
        isResizingSidebar.value = false
        localStorage.setItem(SIDEBAR_WIDTH_KEY, sidebarWidth.value.toString())
        document.removeEventListener('mousemove', onMouseMove)
        document.removeEventListener('mouseup', onMouseUp)
        setTimeout(() => {
            window.dispatchEvent(new Event('resize'))
        }, 100)
    }
    
    document.addEventListener('mousemove', onMouseMove)
    document.addEventListener('mouseup', onMouseUp)
    // Prevent text selection during drag
    e.preventDefault()
}

function handleResizeColumn(w: number, col: any) {
  if (!col || !col.key) return
  
  // 1. 原地更新原始数据以保持状态一致
  const targetCol = allColumns.value.find(c => c.key === col.key)
  if (targetCol) {
    targetCol.width = w
  }
  
  // 2. 更新响应式映射表并进行本地持久化
  columnWidths.value[col.key] = w
  localStorage.setItem(COLUMN_WIDTHS_KEY, JSON.stringify(columnWidths.value))
}

// ============ 需求文档 CRUD ============
const docModalVisible = ref(false)
const docModalTitle = ref('新建需求文档')
const docFormRef = ref()
const docForm = ref({
    id: '',
    name: '',
    link: '',
    code: '',
    project_id: undefined as string | null | undefined,
    is_folder: false,
    parent_id: null as string | null
})
const docRules = {
    name: [{ required: true, message: '请输入文档名称', trigger: 'blur' }],
    code: [{ required: false, message: '请输入文档编码', trigger: 'blur' }] // Optional, auto-generated
}

function handleCreateDoc(parentId?: string) {
    docModalTitle.value = '新建需求文档'
    docForm.value = { id: '', name: '', link: '', code: '', project_id: undefined, is_folder: false, parent_id: parentId || null }
    docModalVisible.value = true
}

function handleCreateFolder(parentId?: string) {
    docModalTitle.value = '新建文件夹'
    docForm.value = { id: '', name: '', link: '', code: '', project_id: undefined, is_folder: true, parent_id: parentId || null }
    docModalVisible.value = true
}

function handleEditDoc(doc: RequirementDocument) {
    docModalTitle.value = '编辑需求文档'
    docForm.value = {
        id: doc.id,
        name: doc.name,
        link: doc.link || '',
        code: doc.code,
        project_id: doc.project_id,
        is_folder: doc.is_folder || false,
        parent_id: doc.parent_id || null
    }
    docModalVisible.value = true
}

async function handleDocSubmit() {
    try {
        await docFormRef.value.validate()
        if (docForm.value.id) {
            await requirementDocApi.update(docForm.value.id, docForm.value)
            message.success('更新成功')
        } else {
            await requirementDocApi.create({
                ...docForm.value
            })
            message.success('创建成功')
        }
        docModalVisible.value = false
        fetchDocs()
    } catch (e: any) {
        if (e.errorFields) return
    }
}

async function fetchDocs() {
     try {
         const res: any = await requirementDocApi.list()
         docs.value = res
         if (docs.value.length > 0 && !selectedDocId.value) {
             selectedDocId.value = docs.value[0].id
         }
     } catch (e) {
         message.error('获取需求文档失败')
     }
 }

// 3-step Delete Confirmation
const deleteDocModalVisible = ref(false)
const deleteDocStep = ref(1) // 1: Confirm, 2: Case Warning, 3: Final Input
const deleteDocTarget = ref<RequirementDocument | null>(null)
const deleteDocInputCode = ref('')

function getRecursiveCaseCount(docId: string): number {
    let total = 0
    const doc = docs.value.find(d => d.id === docId)
    if (!doc) return 0
    
    total += (doc.case_count || 0)
    
    const children = docs.value.filter(d => d.parent_id === docId)
    for (const child of children) {
        total += getRecursiveCaseCount(child.id)
    }
    return total
}

async function handleDeleteDoc(doc: any, e: Event) {
    e.stopPropagation()
    deleteDocTarget.value = doc
    deleteDocStep.value = 1
    deleteDocInputCode.value = ''
    
    // Check if cases exist recursively
    const totalCases = getRecursiveCaseCount(doc.id)
    
    if (totalCases > 0) {
        deleteDocStep.value = 2
    }
    
    deleteDocModalVisible.value = true
}

async function confirmDeleteDoc() {
    if (!deleteDocTarget.value) return
    
    try {
        if (deleteDocStep.value === 1) {
             // If no cases, just delete
             await requirementDocApi.delete(deleteDocTarget.value.id)
             finishDelete()
        } else if (deleteDocStep.value === 2) {
            // Move to step 3 (Final Input)
            deleteDocStep.value = 3
        } else if (deleteDocStep.value === 3) {
            // Verify input code
            if (deleteDocInputCode.value !== deleteDocTarget.value.code) {
                message.error('编码不匹配')
                return
            }
             await requirementDocApi.delete(deleteDocTarget.value.id, true)
             finishDelete()
        }
    } catch (e: any) {
        message.error('删除失败: ' + e.message)
    }
}

function finishDelete() {
    message.success('删除成功')
    deleteDocModalVisible.value = false
    if (selectedDocId.value === deleteDocTarget.value?.id) {
        selectedDocId.value = ''
        cases.value = []
    }
    fetchDocs()
}



const pagination = reactive({
    current: 1,
    pageSize: 20,
    total: 0,
    showSizeChanger: true,
    showTotal: (total: number) => `共 ${total} 条`
})

async function fetchCases() {
  if (!selectedDocId.value) {
      cases.value = []
      return
  }
  loading.value = true
  try {
    const response: any = await caseApi.list({ 
        // project_id: selectedProjectId.value, // Global, so no project filter unless implied by doc
        document_id: selectedDocId.value,
        search: caseSearchText.value,
        skip: (pagination.current - 1) * pagination.pageSize,
        limit: pagination.pageSize
    })
    cases.value = response.items || []
    pagination.total = response.total
  } catch (error: any) {
    message.error('获取用例列表失败')
    cases.value = []
  } finally {
    loading.value = false
  }
}

watch(selectedDocId, () => {
    pagination.current = 1
    fetchCases()
})



// Custom debounce function
function debounce(fn: Function, delay: number) {
    let timeoutId: ReturnType<typeof setTimeout>
    return function (this: any, ...args: any[]) {
        clearTimeout(timeoutId)
        timeoutId = setTimeout(() => {
            fn.apply(this, args)
        }, delay)
    }
}

const debouncedSearch = debounce(() => {
    pagination.current = 1
    fetchCases()
}, 500)

function onSearch() {
    debouncedSearch()
}

function handleTableChange(pag: any) {
    pagination.current = pag.current
    pagination.pageSize = pag.pageSize
    fetchCases()
}

onMounted(async () => {
  fetchDocs()
})



// Remove client-side filtering as backend now handles search
const filteredCases = computed(() => cases.value)

// ============ Case Form Modal ============
const caseModalVisible = ref(false)
const editingCaseId = ref<string | undefined>(undefined)
const initialDocId = ref<string | undefined>(undefined)

function handleCreateCase() {
    // console.log('[CaseList] handleCreateCase clicked, selectedProjectId:', selectedProjectId.value);
    // if (!selectedProjectId.value) {
    //     message.warning('请先选择一个项目')
    //     return
    // }
    if (!selectedDocId.value) {
        message.warning('请先选择一个需求文档')
        return
    }
    editingCaseId.value = undefined
    initialDocId.value = selectedDocId.value
    caseModalVisible.value = true
}

function handleEditCase(record: TestCase) {
    console.log('[CaseList] handleEditCase clicked:', record);
    editingCaseId.value = record.id
    caseModalVisible.value = true
}

function onCaseSaved() {
    fetchCases()
}

// ============ Case View Modal ============
const viewModalVisible = ref(false)
const viewCase = ref<any>({})

function handleViewCase(record: TestCase) {
    console.log('[CaseList] handleViewCase:', record)
    viewCase.value = record
    viewModalVisible.value = true
}

// Batch Status Update
const batchStatusVisible = ref(false)
const targetStatus = ref('待评审')

function handleBatchStatusUpdate() {
  if (!selectedRowKeys.value.length) return
  batchStatusVisible.value = true
}

async function confirmBatchStatusUpdate() {
    try {
        await caseApi.batchUpdateStatus(selectedRowKeys.value, targetStatus.value)
        message.success('批量修改成功')
        batchStatusVisible.value = false
        selectedRowKeys.value = []
        fetchCases()
    } catch (e) {
        message.error('批量操作失败')
    }
}

const customRow = (record: TestCase) => {
    return {
        onDblclick: () => {
            handleViewCase(record)
        }
    }
}

// Batch Delete
async function handleBatchDelete() {
  if (!selectedRowKeys.value.length) return
  Modal.confirm({
    title: '批量删除',
    content: `确定删除选中的 ${selectedRowKeys.value.length} 条用例？`,
    okType: 'danger',
    async onOk() {
      try {
        await caseApi.batchDelete(selectedRowKeys.value)
        selectedRowKeys.value = []
        message.success('批量删除成功')
        fetchCases()
      } catch (error) {
        message.error('删除失败')
      }
    },
  })
}

function handleDelete(record: TestCase) {
    Modal.confirm({
        title: '确认删除',
        content: `确定删除用例 ${record.case_number} 吗？`,
        okType: 'danger',
        async onOk() {
            try {
                await caseApi.delete(record.id)
                message.success('删除成功')
                fetchCases()
            } catch (e) {
                message.error('删除失败')
            }
        }
    })
}

const onSelectChange = (keys: string[]) => {
  selectedRowKeys.value = keys;
};

// Import & Export
async function handleDownloadTemplate() {
    try {
        const blob = await caseApi.downloadTemplate();
        const url = window.URL.createObjectURL(new Blob([blob]));
        const link = document.createElement('a');
        link.href = url;
        link.setAttribute('download', 'test_case_template.xlsx');
        document.body.appendChild(link);
        link.click();
        link.remove();
    } catch (error) {
        message.error('下载模板失败');
    }
}

async function handleExportCases() {
    if (!selectedDocId.value) {
        message.warning('请先选择一个需求文档');
        return;
    }
    try {
        const blob = await caseApi.exportAll(undefined, selectedDocId.value) as any;
        const url = window.URL.createObjectURL(new Blob([blob]));
        const link = document.createElement('a');
        link.href = url;
        link.setAttribute('download', `Cases_Export_${new Date().getTime()}.xlsx`);
        document.body.appendChild(link);
        link.click();
        link.remove();
    } catch (error) {
        message.error('导出失败');
    }
}

/**
 * 下载测试分析文档 (支持 AI 生成和手动上传)
 */
async function downloadAnalysisDoc(doc: any) {
    if (!doc || !doc.link) return;
    
    const hide = message.loading('正在准备下载测试分析文档...', 0);
    try {
        let blob: Blob;
        let filename = `${doc.name}_测试分析.opml`;
        
        if (doc.link.includes('/analysis/download')) {
            if (doc.link.includes('filename=')) {
                try {
                    const urlParams = new URLSearchParams(doc.link.split('?')[1]);
                    const fn = urlParams.get('filename');
                    if (fn) filename = decodeURIComponent(fn);
                } catch (e) {
                    console.error('Failed to parse custom filename', e);
                }
            }
            blob = await requirementDocApi.downloadAnalysis(doc.id, filename);
        } else {
            const parts = doc.link.split('/');
            const recordId = parts[parts.indexOf('records') + 1];
            if (!recordId) {
                message.error('无法解析测试分析文档链接');
                return;
            }
            blob = await aiApi.downloadXMind(recordId);
        }
        
        const url = window.URL.createObjectURL(new Blob([blob]));
        const a = document.createElement('a');
        a.href = url;
        a.setAttribute('download', filename);
        document.body.appendChild(a);
        a.click();
        a.remove();
        window.URL.revokeObjectURL(url);
        message.success('测试分析文档下载成功');
    } catch (error) {
        console.error('Failed to download test analysis doc', error);
        message.error('下载测试分析文档失败，请稍后重试');
    } finally {
        hide();
    }
}

/**
 * 上传/替换本地测试分析文档
 */
async function handleUploadAnalysis(options: any) {
    const { file } = options;
    if (!selectedDoc.value) return;
    
    const hide = message.loading('正在上传测试分析文档...', 0);
    try {
        const res: any = await requirementDocApi.uploadAnalysis(selectedDoc.value.id, file);
        message.success('测试分析文档上传成功');
        
        // 动态更新前端树形节点和 computed selectedDoc 属性，实现实时显示
        const docInList = docs.value.find(d => d.id === selectedDocId.value);
        if (docInList) {
            docInList.link = res.link;
        }
    } catch (error) {
        console.error('Failed to upload test analysis doc', error);
        message.error('上传测试分析文档失败，请稍后重试');
    } finally {
        hide();
    }
}

/**
 * 删除本地测试分析文档
 */
async function handleDeleteAnalysis() {
    if (!selectedDocId.value) return;
    
    const hide = message.loading('正在删除测试分析文档...', 0);
    try {
        await requirementDocApi.deleteAnalysis(selectedDocId.value);
        message.success('测试分析文档删除成功');
        
        // 动态清除 link，实现前端界面实时响应
        const docInList = docs.value.find(d => d.id === selectedDocId.value);
        if (docInList) {
            docInList.link = null;
        }
    } catch (error) {
        console.error('Failed to delete test analysis doc', error);
        message.error('删除测试分析文档失败，请稍后重试');
    } finally {
        hide();
    }
}

async function customImportRequest(options: any) {
    if (!selectedDocId.value) {
        message.warning('请先选择一个需求文档');
        return;
    }
    try {
        const { file } = options;
        await caseApi.importCases(selectedDocId.value, file);
        message.success('导入成功');
        fetchCases();
        options.onSuccess();
    } catch (error: any) {
        console.error('Import failed:', error);
        message.error(error.response?.data?.detail || '导入失败');
        options.onError(error);
    }
}

// 图片放大方案
const previewVisible = ref(false)
const previewImage = ref('')

function handleImageClick(e: MouseEvent) {
    const target = e.target as HTMLElement
    if (target.tagName === 'IMG') {
        previewImage.value = (target as HTMLImageElement).src
        previewVisible.value = true
    }
}
</script>

<template>
  <div class="case-list-page">
    <div class="left-panel" :class="{ collapsed: sidebarCollapsed }" :style="{ 
        background: token.colorBgContainer, 
        width: sidebarCollapsed ? '0px' : sidebarWidth + 'px', 
        minWidth: sidebarCollapsed ? '0px' : sidebarWidth + 'px',
        transition: isResizingSidebar ? 'none' : 'all 0.3s cubic-bezier(0.2, 0, 0, 1)'
    }">
        <div class="sidebar-resizer" @mousedown="startSidebarResize" v-show="!sidebarCollapsed" title="拖拽调整宽度"></div>
        <div class="sidebar-content" v-show="!sidebarCollapsed">
            <div class="panel-header" style="display: flex; justify-content: space-between; align-items: center;">
                <h3 style="margin: 0;">需求文档</h3>
                <a-dropdown v-if="userStore.hasPermission('case:list:edit')">
                    <a-button type="primary" size="small" ghost>
                        <PlusOutlined /> 新建 <DownOutlined style="font-size: 10px;" />
                    </a-button>
                    <template #overlay>
                        <a-menu>
                            <a-menu-item @click="handleCreateDoc()">新建需求文档</a-menu-item>
                            <a-menu-item @click="handleCreateFolder()">新建文件夹</a-menu-item>
                        </a-menu>
                    </template>
                </a-dropdown>
            </div>
            <div class="search-box">
                <a-input v-model:value="docSearchText" placeholder="搜索文档" prefix-icon="search" allowClear>
                     <template #prefix><SearchOutlined /></template>
                </a-input>
            </div>
             <div class="doc-list" style="overflow-x: hidden;">
                 <template v-if="docTreeData.length">
                     <a-tree
                        :tree-data="docTreeData"
                        :field-names="{ title: 'title', key: 'id', children: 'children' }"
                        v-model:selectedKeys="selectedDocKeys"
                        draggable
                        @drop="onDropDoc"
                        blockNode
                        defaultExpandAll
                        :style="{ background: 'transparent' }"
                    >
                        <template #title="{ dataRef }">
                            <div class="tree-node-content project-item doc-item" :class="{ active: selectedDocId === dataRef.id }" :style="selectedDocId === dataRef.id ? { background: token.colorPrimaryBg, color: token.colorPrimary, border: 'none', padding: '0 8px' } : { border: 'none', padding: '0 8px' }">
                                <FolderOutlined v-if="dataRef.is_folder" style="margin-right: 4px;" />
                                <FileTextOutlined v-else style="margin-right: 4px;" />
                                <div class="doc-info" style="flex: 1; min-width: 0; overflow: hidden;">
                                    <span class="name" :title="`${dataRef.name}${dataRef.code && !dataRef.is_folder ? '('+dataRef.code+')' : ''}`" style="display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">
                                        {{ dataRef.name }}<template v-if="dataRef.code && !dataRef.is_folder">({{ dataRef.code }})</template>
                                        <a-tag v-if="dataRef.is_ai" color="purple" style="font-size: 10px; padding: 0 4px; margin-left: 4px; line-height: 14px; border-radius: 2px;">AI</a-tag>
                                    </span>
                                </div>
                                <div class="doc-actions" @click.stop style="display: flex; gap: 4px; margin-left: 4px;">
                                    <PlusOutlined class="action-icon" style="color: #52c41a; font-size: 12px;" @click.stop="handleCreateDoc(dataRef.id)" v-if="dataRef.is_folder && userStore.hasPermission('case:list:edit')" title="在文件夹下新建文档" />
                                    <EditOutlined class="action-icon" style="color: #1890ff; font-size: 12px;" @click.stop="handleEditDoc(dataRef)" v-if="userStore.hasPermission('case:list:edit')" />
                                    <DeleteOutlined class="action-icon" style="color: #ff4d4f; font-size: 12px;" @click.stop="handleDeleteDoc(dataRef, $event)" v-if="userStore.hasPermission('case:list:delete')" />
                                </div>
                            </div>
                        </template>
                    </a-tree>
                 </template>
                 <div class="empty-state" v-else>
                     <a-empty description="暂无内容" />
                 </div>
             </div>
        </div>
        
        <!-- 折叠按钮 -->
        <div class="sidebar-toggle" @click="toggleSidebar" :title="sidebarCollapsed ? '展开列表' : '收起列表'">
            <template v-if="sidebarCollapsed">
                <RightOutlined />
            </template>
            <template v-else>
                <LeftOutlined />
            </template>
        </div>
    </div>
    
    <div class="right-panel" :style="{ background: token.colorBgContainer }">
        <div class="page-header">
            <div class="header-title">
                <FileTextOutlined class="header-icon" :style="{ background: token.colorSuccessBg, color: token.colorSuccess }" />
                <div>
                    <h2>测试用例</h2>
                    <div style="display: flex; align-items: center; gap: 8px; margin-top: 4px;">
                        <p class="header-desc" v-if="selectedDoc" style="margin: 0;">{{ selectedDoc.name }} ({{ selectedDoc.code }})</p>
                        
                        <!-- 测试分析文档管理 -->
                        <template v-if="selectedDoc">
                            <!-- 已有分析文档 -->
                            <template v-if="selectedDoc.link">
                                <a-tag 
                                    color="purple" 
                                    style="cursor: pointer; border-radius: 4px; display: inline-flex; align-items: center; gap: 4px;"
                                    @click="downloadAnalysisDoc(selectedDoc)"
                                    title="点击下载测试分析文档"
                                >
                                    <DownloadOutlined /> 下载测试分析
                                </a-tag>
                                
                                <a-upload
                                    name="file"
                                    :show-upload-list="false"
                                    :customRequest="handleUploadAnalysis"
                                >
                                    <a-button type="link" size="small" style="padding: 0; font-size: 12px;">
                                        <template #icon><UploadOutlined /></template>
                                        手动替换
                                    </a-button>
                                </a-upload>

                                <a-popconfirm
                                    title="确定要删除此测试分析文档吗？删除后将同时清理物理文件。"
                                    ok-text="确认删除"
                                    cancel-text="取消"
                                    @confirm="handleDeleteAnalysis"
                                >
                                    <a-button type="link" danger size="small" style="padding: 0 0 0 8px; font-size: 12px;">
                                        <template #icon><DeleteOutlined /></template>
                                        删除
                                    </a-button>
                                </a-popconfirm>
                            </template>
                            
                            <!-- 无分析文档 -->
                            <template v-else>
                                <a-upload
                                    name="file"
                                    :show-upload-list="false"
                                    :customRequest="handleUploadAnalysis"
                                >
                                    <a-button type="dashed" size="small" style="border-radius: 4px; font-size: 12px;">
                                        <template #icon><UploadOutlined /></template>
                                        上传本地测试分析文档
                                    </a-button>
                                </a-upload>
                            </template>
                        </template>
                    </div>
                </div>
            </div>
             <div class="header-actions">
                <a-space wrap>
                    <a-input-search
                        v-model:value="caseSearchText"
                        placeholder="搜索用例"
                        style="width: 200px"
                        @search="onSearch"
                        @change="onSearch"
                        @pressEnter="onSearch"
                    />
                    <a-button type="primary" @click="handleCreateCase" :disabled="!selectedDocId" v-if="userStore.hasPermission('case:list:edit')">
                        <PlusOutlined /> 新建用例
                    </a-button>
                    <a-popover title="显示字段" trigger="click" placement="bottomRight">
                        <template #content>
                            <a-checkbox-group v-model:value="visibleColumnsKeys" style="display: flex; flex-direction: column; gap: 8px;">
                                <a-checkbox v-for="col in allColumns.filter(c => c.key !== 'action')" :key="col.key" :value="col.key">
                                    {{ col.title }}
                                </a-checkbox>
                            </a-checkbox-group>
                        </template>
                        <a-button>配置列</a-button>
                    </a-popover>
                    <a-button :disabled="!selectedRowKeys.length" @click="handleBatchStatusUpdate" v-if="userStore.hasPermission('case:list:edit')">
                        修改状态
                    </a-button>
                    <a-button danger :disabled="!selectedRowKeys.length" @click="handleBatchDelete" v-if="userStore.hasPermission('case:list:delete')">
                        <DeleteOutlined /> 批量删除
                    </a-button>

                    <a-dropdown v-if="selectedDocId && userStore.hasPermission('case:list:export')">
                        <template #overlay>
                            <a-menu>
                                <a-menu-item key="export" @click="handleExportCases">
                                    <ExportOutlined /> 导出结果 (Excel)
                                </a-menu-item>
                                <a-menu-divider />
                                <a-menu-item key="template" @click="handleDownloadTemplate">
                                    <DownloadOutlined /> 下载导入模板
                                </a-menu-item>
                                <a-menu-item key="import">
                                    <a-upload 
                                        name="file" 
                                        :show-upload-list="false" 
                                        :custom-request="customImportRequest"
                                        accept=".xlsx,.xls"
                                    >
                                        <span><ImportOutlined /> 导入用例</span>
                                    </a-upload>
                                </a-menu-item>
                            </a-menu>
                        </template>
                        <a-button>
                            更多操作 <DownOutlined />
                        </a-button>
                    </a-dropdown>
                </a-space>
             </div>
        </div>
        
        <div class="table-container">
            <a-table 
                :columns="columns" 
                :data-source="filteredCases" 
                :loading="loading" 
                row-key="id"
                :row-selection="{ selectedRowKeys: selectedRowKeys, onChange: onSelectChange }"
                :pagination="pagination"
                :scroll="{ x: tableScrollX, y: true }"
                :style="{ tableLayout: 'fixed' }"
                @resizeColumn="handleResizeColumn"
                @change="handleTableChange"
                :custom-row="customRow"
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
                    <template v-if="column.key === 'priority'">
                        <a-tag :color="record.priority === 'P0' ? 'red' : 'blue'">{{ record.priority }}</a-tag>
                    </template>
                    <template v-if="column.key === 'case_type'">
                        <a-tag color="blue">{{ record.case_type || '-' }}</a-tag>
                    </template>
                    <template v-if="column.key === 'status'">
                        <a-tag :color="record.status === '已评审' ? 'green' : record.status === '无效' ? 'red' : record.status === '草稿' ? 'orange' : 'blue'">
                            {{ record.status }}
                        </a-tag>
                    </template>
                    <template v-if="column.key === 'steps' || column.key === 'expected_result' || column.key === 'precondition'">
                         <div class="rich-content" v-html="record[column.dataIndex]" @click="handleImageClick"></div>
                    </template>
                    <template v-if="column.key === 'updated_at'">
                        {{ record.updated_at ? new Date(record.updated_at).toLocaleString() : '-' }}
                    </template>
                    <template v-if="column.key === 'action'">
                        <a-space>
                            <a-button type="link" size="small" @click="handleEditCase(record)" v-if="userStore.hasPermission('case:list:edit')">
                                <EditOutlined /> 编辑
                            </a-button>
                            <a-button type="link" danger size="small" @click="handleDelete(record)" v-if="userStore.hasPermission('case:list:delete')">
                                <DeleteOutlined /> 删除
                            </a-button>
                        </a-space>
                    </template>
                </template>
            </a-table>
        </div>
    </div>

    <!-- Case Form Modal -->
    <CaseFormModal
        v-model:open="caseModalVisible"
        :caseId="editingCaseId"
        :initialDocId="initialDocId"
        @success="onCaseSaved"
    />

    <!-- 图片预览模态框 (提升层级确保在详情页之上) -->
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

    <!-- 用例详情查看 (只读模式 - 黑色主题) -->
    <a-modal 
        v-model:open="viewModalVisible" 
        title="用例详情" 
        width="900px" 
        :footer="null"
        wrap-class-name="dark-view-modal"
    >
        <div class="view-case-container dark-theme">
            <div class="view-header">
                <div class="view-title-row">
                    <span class="view-id">{{ viewCase.case_number }}</span>
                    <h2 class="view-title">{{ viewCase.title }}</h2>
                </div>
                <div class="view-meta-row">
                    <a-space :size="24">
                        <div class="meta-item">
                            <span class="label">优先级:</span>
                            <a-tag :color="viewCase.priority === 'P0' ? 'red' : 'blue'">{{ viewCase.priority }}</a-tag>
                        </div>
                        <div class="meta-item">
                            <span class="label">状态:</span>
                            <a-tag :color="viewCase.status === '已评审' ? 'green' : viewCase.status === '无效' ? 'red' : viewCase.status === '草稿' ? 'orange' : 'blue'">
                                {{ viewCase.status }}
                            </a-tag>
                        </div>
                        <div class="meta-item">
                            <span class="label">模块:</span>
                            <span class="value">{{ viewCase.module || '-' }}</span>
                        </div>
                    </a-space>
                </div>
            </div>

            <div class="view-body">
                <div class="info-grid" style="grid-template-columns: repeat(2, 1fr); gap: 12px;">
                    <div class="info-item">
                        <span class="label">创建人:</span>
                        <span class="value">{{ viewCase.created_by?.username || '-' }}</span>
                    </div>
                    <div class="info-item">
                        <span class="label">更新人:</span>
                        <span class="value">{{ viewCase.updated_by?.username || '-' }}</span>
                    </div>
                    <div class="info-item">
                        <span class="label">创建时间:</span>
                        <span class="value">{{ viewCase.created_at ? new Date(viewCase.created_at).toLocaleString() : '-' }}</span>
                    </div>
                    <div class="info-item">
                        <span class="label">更新时间:</span>
                        <span class="value">{{ viewCase.updated_at ? new Date(viewCase.updated_at).toLocaleString() : '-' }}</span>
                    </div>
                </div>

                <div class="collapse-section">
                    <div class="section-title">前置条件</div>
                    <div class="section-content read-only">{{ viewCase.precondition || '无' }}</div>
                </div>

                <div class="collapse-section">
                    <div class="section-title">测试步骤</div>
                    <div class="section-content rich-content read-only" v-html="viewCase.steps" @click="handleImageClick"></div>
                </div>

                <div class="collapse-section">
                    <div class="section-title">预期结果</div>
                    <div class="section-content rich-content read-only" v-html="viewCase.expected_result" @click="handleImageClick"></div>
                </div>
            </div>
        </div>
    </a-modal>

    <a-modal v-model:open="batchStatusVisible" title="批量修改状态" @ok="confirmBatchStatusUpdate">
        <a-form layout="vertical">
            <a-form-item label="目标状态">
                <a-select v-model:value="targetStatus">
                    <a-select-option value="草稿">草稿</a-select-option>
                    <a-select-option value="待评审">待评审</a-select-option>
                    <a-select-option value="已评审">已评审</a-select-option>
                    <a-select-option value="无效">无效</a-select-option>
                </a-select>
            </a-form-item>
        </a-form>
    </a-modal>

    <!-- Requirement Document Modal -->
    <a-modal
        v-model:open="docModalVisible"
        :title="docModalTitle"
        @ok="handleDocSubmit"
    >
        <a-form ref="docFormRef" :model="docForm" :rules="docRules" layout="vertical">
            <a-form-item label="名称" name="name">
                <a-input v-model:value="docForm.name" :placeholder="docForm.is_folder ? '请输入文件夹名称' : '请输入文档名称'" />
            </a-form-item>
            <a-form-item label="父级文件夹" name="parent_id">
                <a-tree-select
                    v-model:value="docForm.parent_id"
                    show-search
                    style="width: 100%"
                    :dropdown-style="{ maxHeight: '400px', overflow: 'auto' }"
                    placeholder="选择父级文件夹 (可选)"
                    allow-clear
                    tree-default-expand-all
                    :tree-data="availableParentTreeData"
                    :field-names="{ label: 'title', value: 'id', children: 'children' }"
                />
            </a-form-item>
            <template v-if="!docForm.is_folder">
                <a-form-item label="编码" name="code" extra="4位编码，唯一标识，用于生成用例ID">
                    <a-input v-model:value="docForm.code" placeholder="如 AUTH (留空则自动生成)" :maxlength="4" style="text-transform: uppercase" />
                </a-form-item>
                <a-form-item label="链接" name="link">
                    <a-input v-model:value="docForm.link" placeholder="需求文档链接 (可选)" />
                </a-form-item>
            </template>
        </a-form>
    </a-modal>

    <!-- Delete Document Confirmation Modal -->
    <a-modal
        v-model:open="deleteDocModalVisible"
        :title="deleteDocTarget?.is_folder ? '删除文件夹' : '删除需求文档'"
        :footer="null"
    >
        <div v-if="deleteDocStep === 1">
            <p>确定要删除{{ deleteDocTarget?.is_folder ? '文件夹' : '需求文档' }} <b>{{ deleteDocTarget?.name }}</b> 吗？</p>
            <div style="text-align: right; margin-top: 20px;">
                <a-button @click="deleteDocModalVisible = false" style="margin-right: 8px">取消</a-button>
                <a-button type="primary" danger @click="confirmDeleteDoc">下一步</a-button>
            </div>
        </div>
        <div v-else-if="deleteDocStep === 2">
            <a-alert type="warning" show-icon :message="deleteDocTarget?.is_folder ? '包含关联用例' : '文档包含关联用例'" :description="deleteDocTarget?.is_folder ? '该文件夹及其子文件夹下包含关联的测试用例。删除将同时删除所有关联用例！' : '该文档下包含关联的测试用例。删除文档将同时删除所有关联用例！'" style="margin-bottom: 20px" />
            <p>确定要继续吗？此操作不可恢复。</p>
            <div style="text-align: right; margin-top: 20px;">
                <a-button @click="deleteDocModalVisible = false" style="margin-right: 8px">取消</a-button>
                <a-button type="primary" danger @click="confirmDeleteDoc">我已知晓，继续</a-button>
            </div>
        </div>
        <div v-else-if="deleteDocStep === 3">
            <a-alert type="error" show-icon message="最终确认" :description="`为了防止误操作，请输入${deleteDocTarget?.is_folder ? '文件夹' : '文档'}编码以确认删除。`" style="margin-bottom: 20px" />
            <p>请输入: <b>{{ deleteDocTarget?.code }}</b></p>
            <a-input v-model:value="deleteDocInputCode" :placeholder="`请输入${deleteDocTarget?.is_folder ? '文件夹' : '文档'}编码`" style="margin-bottom: 20px" />
            <div style="text-align: right;">
                <a-button @click="deleteDocModalVisible = false" style="margin-right: 8px">取消</a-button>
                <a-button type="primary" danger :disabled="deleteDocInputCode !== deleteDocTarget?.code" @click="confirmDeleteDoc">确认删除</a-button>
            </div>
        </div>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.case-list-page {
  display: flex;
  height: 100%;
  gap: 16px;
  padding: 16px;

  .left-panel {
      border-radius: 8px;
      display: flex;
      flex-direction: column;
      position: relative;
      // Widths and transitions are now handled inline via Vue style bindings
      
      &.collapsed {
          padding: 0;
          margin: 0;
          overflow: visible;

          .sidebar-toggle {
              right: -24px;
              border-radius: 0 4px 4px 0;
              box-shadow: 2px 0 8px rgba(0,0,0,0.08);
          }
      }

      .sidebar-resizer {
          position: absolute;
          right: -4px;
          top: 0;
          bottom: 0;
          width: 8px;
          cursor: col-resize;
          z-index: 10;
          transition: background 0.2s;
          
          &:hover, &:active {
              background: rgba(24, 144, 255, 0.2);
              border-right: 2px solid #1890ff;
          }
      }

      .sidebar-content {
          height: 100%;
          display: flex;
          flex-direction: column;
          padding: 16px;
          overflow: hidden;
      }

      .sidebar-toggle {
          position: absolute;
          right: -10px; // 稍微向内收缩，更贴合边界
          top: 50%;
          transform: translateY(-50%);
          width: 20px;
          height: 32px; // 减小高度，显得更轻盈
          background: #fff;
          border: 1px solid #d9d9d9;
          border-radius: 4px;
          display: flex;
          align-items: center;
          justify-content: center;
          cursor: pointer;
          z-index: 10;
          color: #000; // 纯黑箭头
          font-size: 12px; // 调小图标大小，显得精致
          transition: all 0.3s;
          box-shadow: 0 2px 8px rgba(0,0,0,0.1);

          &:hover {
              color: #fff;
              border-color: #333;
              background: #333; // 悬浮时变为深色背景，白色箭头
          }
      }
      
      .panel-header {
          margin-bottom: 12px;
          h3 { margin: 0; font-size: 16px; }
      }
      
      .search-box {
          margin-bottom: 12px;
      }
      
       .doc-list {
          flex: 1;
          overflow-y: auto;
          
          :deep(.ant-tree) {
              width: 100%;
              
              .ant-tree-treenode {
                  width: 100%;
                  display: flex;
                  align-items: center;
                  
                  .ant-tree-node-content-wrapper {
                      flex: 1;
                      min-width: 0;
                      display: flex;
                      align-items: center;
                      overflow: hidden;
                      padding: 0;
                      background: transparent !important;
                      
                      .ant-tree-title {
                          flex: 1;
                          min-width: 0;
                          display: block;
                      }
                  }
              }
          }
          
          .project-item {
              width: 100%;
              min-width: 0;
              display: flex;
              align-items: center;
              gap: 8px;
              padding: 8px 12px;
              cursor: pointer;
              border-radius: 4px;
              transition: all 0.2s;
              
              &:hover { background: rgba(0, 0, 0, 0.04); }

              &.doc-item {
                  justify-content: space-between;
                  flex-wrap: nowrap;
                  
                  .doc-info {
                      flex: 1;
                      min-width: 0;
                      margin-right: 8px;
                      
                      .name {
                          display: block;
                          white-space: nowrap;
                          overflow: hidden;
                          text-overflow: ellipsis;
                      }
                  }
                  
                  .doc-actions {
                      flex-shrink: 0;
                      display: flex;
                      gap: 4px;
                      opacity: 1; // Always visible as per user's request for "one line" display
                  }
              }
          }
      }
  }

  .right-panel {
      flex: 1;
      min-width: 0; // 防止内容撑开导致的布局坍塌
      border-radius: 8px;
      padding: 24px;
      display: flex;
      flex-direction: column;
      
      .page-header {
          display: flex;
          justify-content: space-between;
          align-items: flex-start;
          flex-wrap: wrap;
          gap: 16px;
          margin-bottom: 24px;
          flex-shrink: 0;

          @media (max-width: 768px) {
              flex-direction: column;
              align-items: stretch;
              
              .header-title {
                  margin-bottom: 8px;
              }
              
              .header-actions {
                  width: 100%;
                  
                  :deep(.ant-space) {
                      width: 100%;
                      justify-content: flex-start;
                  }
                  
                  :deep(.ant-input-search) {
                      width: 100% !important;
                  }
              }
          }
          
          .header-title {
              display: flex;
              align-items: center;
              gap: 12px;
              
              .header-icon {
                  font-size: 28px;
                  padding: 8px;
                  border-radius: 8px;
              }
              
              h2 { margin: 0; font-size: 20px; font-weight: 600; }
              .header-desc { margin: 0; color: #8c8c8c; font-size: 13px; }
          }
      }
      
      .table-container {
          flex: 1;
          display: flex;
          flex-direction: column;
          overflow: hidden;
          min-height: 0; // 关键：允许 flex 子项缩小，防止溢出

          :deep(.ant-table-wrapper) {
              height: 100%;
              display: flex;
              flex-direction: column;
              overflow: hidden;

              .ant-spin-nested-loading { 
                  flex: 1; 
                  overflow: hidden;
                  .ant-spin-container { 
                      height: 100%; 
                      display: flex; 
                      flex-direction: column; 
                  }
              }

              .ant-table { 
                  flex: 1; 
                  overflow: hidden;
                  
                  .ant-table-container {
                      height: 100%;
                      display: flex;
                      flex-direction: column;
                      
                      .ant-table-body {
                          flex: 1;
                          overflow: auto !important; /* Force scroll */
                          scrollbar-width: thin; /* Firefox */
                          scrollbar-color: #d9d9d9 transparent;
                          
                          &::-webkit-scrollbar {
                              height: 8px; /* Horizontal scrollbar height */
                              width: 8px; /* Vertical scrollbar width */
                          }
                          &::-webkit-scrollbar-track {
                               background: transparent;
                          }
                          &::-webkit-scrollbar-thumb {
                               background-color: #d9d9d9;
                               border-radius: 4px;
                               &:hover { background-color: #bfbfbf; }
                          }
                      }
                  }
              }

              .ant-table-pagination.ant-pagination {
                  margin: 16px 0 0 0;
                  padding: 8px 0;
                  background: transparent;
                  flex-shrink: 0;
              }
          }
      }
  }
}

.markdown-preview {
    padding: 8px 12px;
    border: 1px solid #d9d9d9;
    border-radius: 4px;
    min-height: 80px;
    background: #fafafa;
    overflow-y: auto;
    font-size: 13px;
}
.quick-preview {
    margin-top: 8px;
    .divider {
        color: #8c8c8c;
        font-size: 12px;
        margin-bottom: 4px;
    }
}

:deep(.ql-editor) {
    min-height: 200px;
}
.rich-content {
    img { 
        max-width: 100%; 
        cursor: zoom-in;
    }
}

// 限制列表行高与图片缩略图化
:deep(.ant-table-cell) {
    .rich-content {
        display: -webkit-box;
        -webkit-box-orient: vertical;
        -webkit-line-clamp: 4; // 内容最高显示 4 行
        overflow: hidden;
        word-break: break-all;
        max-height: 5.6em; 
        line-height: 1.4;
        
        img {
            max-width: 60px !important; // 强制缩略图宽度
            max-height: 40px !important; // 强制缩略图高度
            object-fit: cover;
            border-radius: 4px;
            margin: 2px;
            border: 1px solid #f0f0f0;
            display: inline-block;
            vertical-align: middle;
        }
    }
    
    .ant-typography {
        display: -webkit-box;
        -webkit-box-orient: vertical;
        -webkit-line-clamp: 4;
        overflow: hidden;
        word-break: break-all;
        max-height: 5.6em;
        line-height: 1.4;
    }
    
    &.ant-table-cell-ellipsis {
       -webkit-line-clamp: 4;
    }
}

// 详情查看页面样式 (深色模式)
.dark-view-modal {
    :deep(.ant-modal-content) {
        background-color: #141414;
        color: #e8e8e8;
    }
    :deep(.ant-modal-header) {
        background-color: #141414;
        border-bottom: 1px solid #303030;
    }
    :deep(.ant-modal-title) {
        color: #fff;
    }
    :deep(.ant-modal-close) {
        color: #8c8c8c;
        &:hover { color: #fff; }
    }
}

.view-case-container.dark-theme {
    padding: 8px;
    background-color: #141414;
    color: #e8e8e8;
    max-height: 75vh;
    display: flex;
    flex-direction: column;
    
    .view-header {
        border-bottom: 1px solid #303030;
        padding-bottom: 16px;
        margin-bottom: 20px;
        
        .view-title-row {
            display: flex;
            align-items: flex-start;
            gap: 12px;
            margin-bottom: 12px;
            
            .view-id {
                background: #262626;
                color: #aaa;
                padding: 2px 8px;
                border-radius: 4px;
                font-family: monospace;
                font-weight: bold;
                margin-top: 4px;
                border: 1px solid #434343;
            }
            
            .view-title {
                margin: 0;
                font-size: 22px;
                font-weight: 600;
                color: #ffffff;
                line-height: 1.4;
            }
        }
        
        .view-meta-row {
            .label { color: #8c8c8c; margin-right: 8px; font-size: 13px; }
            .value { color: #d9d9d9; font-weight: 500; font-size: 13px; }
        }
    }
    
    .view-body {
        flex: 1;
        overflow-y: auto;
        padding-right: 8px;
        
        /* 滚动条美化 */
        &::-webkit-scrollbar {
            width: 6px;
        }
        &::-webkit-scrollbar-track {
            background: transparent;
        }
        &::-webkit-scrollbar-thumb {
            background: #434343;
            border-radius: 3px;
            &:hover {
                background: #555555;
            }
        }

        .info-grid {
            display: grid;
            grid-template-columns: 1fr 1fr;
            background: #1d1d1d;
            padding: 12px 16px;
            border-radius: 6px;
            margin-bottom: 20px;
            border: 1px solid #303030;
            
            .info-item {
                .label { color: #8c8c8c; margin-right: 8px; font-size: 13px; }
                .value { color: #bfbfbf; font-size: 13px; }
            }
        }
        
        .collapse-section {
            margin-bottom: 24px;
            
            .section-title {
                font-size: 15px;
                font-weight: 600;
                color: #ffffff;
                margin-bottom: 10px;
                padding-left: 10px;
                border-left: 4px solid #177ddc;
                line-height: 1;
            }
            
            .section-content {
                background: #1d1d1d;
                border: 1px solid #303030;
                border-radius: 6px;
                padding: 12px 16px;
                color: #d9d9d9;
                min-height: 48px;
                font-size: 14px;
                line-height: 1.6;
                
                &.read-only {
                    user-select: text;
                }
                
                // 针对富文本内容在深色背景下的表现
                &.rich-content {
                    :deep(*) {
                        background-color: transparent !important;
                        color: inherit !important;
                    }
                    :deep(img) {
                        max-width: 100% !important;
                        height: auto !important;
                        display: block;
                        margin: 8px 0;
                    }
                    :deep(a) { color: #177ddc; }
                    :deep(code) { background: #262626; padding: 2px 4px; border-radius: 3px; }
                    :deep(pre) { background: #262626; border: 1px solid #434343; }
                }
            }
        }
    }
}

// 图片预览弹窗样式优化 (透明背景，聚焦图片)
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

// 列宽调整样式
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
  min-width: 0 !important;
}

.resize-header-inner span {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  flex: 1;
  min-width: 0 !important;
}

/* 隐形避风港列样式 */
:deep(.table-filler-col) {
  padding: 0 !important;
  border-right: none !important;
  background: transparent !important;
  min-width: 0 !important;
}
</style>
