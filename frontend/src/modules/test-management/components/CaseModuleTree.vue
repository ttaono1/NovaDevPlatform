<script setup lang="ts">
/**
 * 用例库左侧双视角目录树（功能模块树 / 需求文档树）
 *
 * - 模块树：支持公共模块与项目模块、递归含子模块用例数、新增子模块/重命名/删除、全部与未分类虚拟节点
 * - 需求文档树：支持按需求筛选，并支持右键/快捷按钮一键直达「AI 用例工坊」生成用例
 */
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  FolderOutlined,
  FolderOpenOutlined,
  FileTextOutlined,
  PlusOutlined,
  EditOutlined,
  DeleteOutlined,
  RobotOutlined,
  AppstoreOutlined,
} from '@ant-design/icons-vue'
import { tmCaseApi, type CaseModuleNode } from '@/api/testManagementApi'

const props = defineProps<{
  mode: 'module' | 'document'
  projectId?: string
  publicOnly?: boolean
  modules: CaseModuleNode[]
  documents: any[]
  selectedModuleId?: string
  unassignedModule?: boolean
  selectedDocumentId?: string
  totalCaseCount: number
  canEdit: boolean
}>()

const emit = defineEmits<{
  (e: 'update:mode', val: 'module' | 'document'): void
  (e: 'select-module', payload: { moduleId?: string; unassigned?: boolean }): void
  (e: 'select-document', docId?: string): void
  (e: 'modules-changed'): void
}>()

const router = useRouter()

// 模块增改弹窗
const modalVisible = ref(false)
const modalSaving = ref(false)
const editingModule = ref<CaseModuleNode | null>(null)
const parentModuleId = ref<string | null>(null)
const moduleNameInput = ref('')

interface TreeItem {
  key: string
  title: string
  node?: CaseModuleNode
  caseCount: number
  children: TreeItem[]
}

const moduleTree = computed<TreeItem[]>(() => {
  const byParent = new Map<string | null, CaseModuleNode[]>()
  for (const m of props.modules) {
    const pid = m.parent_id || null
    const list = byParent.get(pid) || []
    list.push(m)
    byParent.set(pid, list)
  }
  const build = (pid: string | null, depth = 0): TreeItem[] => {
    if (depth > 16) return []
    const list = byParent.get(pid) || []
    return list.map((m) => ({
      key: m.id,
      title: m.module_name,
      node: m,
      caseCount: m.case_count || 0,
      children: build(m.id, depth + 1),
    }))
  }
  return build(null)
})

const flatDocItems = computed(() => {
  return (props.documents || []).filter((d: any) => !d.is_folder)
})

function openCreateModule(parentId: string | null = null) {
  editingModule.value = null
  parentModuleId.value = parentId
  moduleNameInput.value = ''
  modalVisible.value = true
}

function openRenameModule(node: CaseModuleNode) {
  editingModule.value = node
  parentModuleId.value = node.parent_id || null
  moduleNameInput.value = node.module_name
  modalVisible.value = true
}

async function submitModuleModal() {
  const name = moduleNameInput.value.trim()
  if (!name) {
    message.warning('请输入模块名称')
    return
  }
  modalSaving.value = true
  try {
    if (editingModule.value) {
      await tmCaseApi.updateModule(editingModule.value.id, { module_name: name })
      message.success('模块已重命名')
    } else {
      await tmCaseApi.createModule({
        module_name: name,
        project_id: props.publicOnly ? null : props.projectId || null,
        parent_id: parentModuleId.value,
      })
      message.success('模块已创建')
    }
    modalVisible.value = false
    emit('modules-changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存模块失败')
  } finally {
    modalSaving.value = false
  }
}

function confirmDeleteModule(node: CaseModuleNode) {
  Modal.confirm({
    title: `删除模块「${node.module_name}」？`,
    content: '模块删除后，其下用例不会被删除，将自动归入「未分类」。',
    okText: '确认删除',
    okType: 'danger',
    cancelText: '取消',
    onOk: async () => {
      try {
        await tmCaseApi.deleteModule(node.id)
        message.success('模块已删除')
        if (props.selectedModuleId === node.id) {
          emit('select-module', { moduleId: undefined, unassigned: false })
        }
        emit('modules-changed')
      } catch (e: any) {
        message.error(e?.response?.data?.detail || '删除失败')
      }
    },
  })
}

function jumpAiGenerateForDoc(doc: any) {
  router.push({ path: '/testing/ai-studio', query: { tab: 'generate', docId: doc.id } })
}
</script>

<template>
  <div class="case-tree-panel">
    <div class="tree-mode-switch">
      <a-segmented
        :value="mode"
        block
        size="small"
        :options="[
          { label: '功能模块树', value: 'module' },
          { label: '需求文档树', value: 'document' },
        ]"
        @change="(v: any) => emit('update:mode', v)"
      />
    </div>

    <!-- 视角 A：功能模块树 -->
    <template v-if="mode === 'module'">
      <div class="tree-toolbar">
        <span class="tree-hint">{{ publicOnly ? '公共模块树' : '模块目录（含子模块统计）' }}</span>
        <a-tooltip v-if="canEdit" title="新建一级模块">
          <a-button type="text" size="small" @click="openCreateModule(null)">
            <PlusOutlined />
          </a-button>
        </a-tooltip>
      </div>

      <div class="tree-list">
        <div
          class="virtual-node"
          :class="{ active: !selectedModuleId && !unassignedModule }"
          @click="emit('select-module', { moduleId: undefined, unassigned: false })"
        >
          <span><AppstoreOutlined /> 全部用例</span>
          <span class="node-count">{{ totalCaseCount }}</span>
        </div>

        <div
          class="virtual-node"
          :class="{ active: unassignedModule }"
          @click="emit('select-module', { moduleId: undefined, unassigned: true })"
        >
          <span><FolderOutlined /> 未分类</span>
        </div>

        <div class="tree-divider" />

        <template v-if="moduleTree.length">
          <div v-for="item in moduleTree" :key="item.key" class="tree-branch">
            <div
              class="module-row"
              :class="{ active: selectedModuleId === item.key }"
              @click="emit('select-module', { moduleId: item.key, unassigned: false })"
            >
              <span class="row-label">
                <FolderOpenOutlined v-if="selectedModuleId === item.key" />
                <FolderOutlined v-else />
                <span class="truncate">{{ item.title }}</span>
              </span>
              <span class="row-right">
                <span class="node-count">{{ item.caseCount }}</span>
                <span v-if="canEdit && item.node" class="row-ops" @click.stop>
                  <PlusOutlined title="新建子模块" @click="openCreateModule(item.key)" />
                  <EditOutlined title="重命名" @click="openRenameModule(item.node)" />
                  <DeleteOutlined title="删除" @click="confirmDeleteModule(item.node)" />
                </span>
              </span>
            </div>

            <!-- 二级与更深子模块 -->
            <div v-for="child in item.children" :key="child.key" class="child-branch">
              <div
                class="module-row child-row"
                :class="{ active: selectedModuleId === child.key }"
                @click="emit('select-module', { moduleId: child.key, unassigned: false })"
              >
                <span class="row-label">
                  <FolderOutlined />
                  <span class="truncate">{{ child.title }}</span>
                </span>
                <span class="row-right">
                  <span class="node-count">{{ child.caseCount }}</span>
                  <span v-if="canEdit && child.node" class="row-ops" @click.stop>
                    <PlusOutlined title="新建子模块" @click="openCreateModule(child.key)" />
                    <EditOutlined title="重命名" @click="openRenameModule(child.node)" />
                    <DeleteOutlined title="删除" @click="confirmDeleteModule(child.node)" />
                  </span>
                </span>
              </div>
              <div
                v-for="grand in child.children"
                :key="grand.key"
                class="module-row grand-row"
                :class="{ active: selectedModuleId === grand.key }"
                @click="emit('select-module', { moduleId: grand.key, unassigned: false })"
              >
                <span class="row-label">
                  <FolderOutlined />
                  <span class="truncate">{{ grand.title }}</span>
                </span>
                <span class="row-right">
                  <span class="node-count">{{ grand.caseCount }}</span>
                  <span v-if="canEdit && grand.node" class="row-ops" @click.stop>
                    <EditOutlined title="重命名" @click="openRenameModule(grand.node)" />
                    <DeleteOutlined title="删除" @click="confirmDeleteModule(grand.node)" />
                  </span>
                </span>
              </div>
            </div>
          </div>
        </template>
        <div v-else class="empty-tip">暂无模块，点右上角 + 创建</div>
      </div>
    </template>

    <!-- 视角 B：需求文档树 -->
    <template v-else>
      <div class="tree-toolbar">
        <span class="tree-hint">按需求文档浏览（支持一键 AI 生用例）</span>
      </div>
      <div class="tree-list">
        <div
          class="virtual-node"
          :class="{ active: !selectedDocumentId }"
          @click="emit('select-document', undefined)"
        >
          <span><AppstoreOutlined /> 全部需求用例</span>
          <span class="node-count">{{ totalCaseCount }}</span>
        </div>
        <div class="tree-divider" />
        <template v-if="flatDocItems.length">
          <a-dropdown v-for="doc in flatDocItems" :key="doc.id" :trigger="['contextmenu']">
            <div
              class="module-row"
              :class="{ active: selectedDocumentId === doc.id }"
              @click="emit('select-document', doc.id)"
            >
              <span class="row-label">
                <FileTextOutlined />
                <span class="truncate" :title="doc.name">{{ doc.code ? `[${doc.code}] ` : '' }}{{ doc.name }}</span>
              </span>
              <span class="row-right">
                <a-tooltip title="AI 生成用例">
                  <RobotOutlined class="ai-doc-btn" @click.stop="jumpAiGenerateForDoc(doc)" />
                </a-tooltip>
              </span>
            </div>
            <template #overlay>
              <a-menu>
                <a-menu-item key="ai-gen" @click="jumpAiGenerateForDoc(doc)">
                  <RobotOutlined /> AI 为此需求生成用例
                </a-menu-item>
              </a-menu>
            </template>
          </a-dropdown>
        </template>
        <div v-else class="empty-tip">暂无需求文档</div>
      </div>
    </template>

    <!-- 新建 / 重命名模块弹窗 -->
    <a-modal
      v-model:open="modalVisible"
      :title="editingModule ? '重命名模块' : parentModuleId ? '新建子模块' : '新建一级模块'"
      :confirm-loading="modalSaving"
      @ok="submitModuleModal"
    >
      <a-input
        v-model:value="moduleNameInput"
        placeholder="请输入模块名称（如：登录认证、支付结算）"
        @pressEnter="submitModuleModal"
      />
    </a-modal>
  </div>
</template>

<style scoped>
.case-tree-panel {
  display: flex;
  flex-direction: column;
  height: 100%;
  border-right: 1px solid rgba(140, 140, 140, 0.2);
  padding: 10px;
  min-width: 230px;
}
.tree-mode-switch {
  margin-bottom: 10px;
}
.tree-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 6px;
}
.tree-hint {
  font-size: 12px;
  opacity: 0.65;
}
.tree-list {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.virtual-node,
.module-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 6px 8px;
  border-radius: 6px;
  font-size: 13px;
  cursor: pointer;
  transition: background 0.15s ease;
}
.virtual-node:hover,
.module-row:hover {
  background: rgba(140, 140, 140, 0.12);
}
.virtual-node.active,
.module-row.active {
  background: rgba(22, 119, 255, 0.16);
  color: #1677ff;
  font-weight: 600;
}
.child-row {
  padding-left: 22px;
}
.grand-row {
  padding-left: 36px;
}
.row-label {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1;
}
.truncate {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.row-right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.node-count {
  font-size: 11px;
  opacity: 0.65;
  padding: 0 5px;
  border-radius: 10px;
  background: rgba(140, 140, 140, 0.14);
}
.row-ops {
  display: none;
  gap: 6px;
  font-size: 12px;
}
.module-row:hover .row-ops {
  display: inline-flex;
}
.ai-doc-btn {
  opacity: 0.65;
  color: #1677ff;
}
.ai-doc-btn:hover {
  opacity: 1;
}
.tree-divider {
  height: 1px;
  background: rgba(140, 140, 140, 0.16);
  margin: 6px 0;
}
.empty-tip {
  font-size: 12px;
  opacity: 0.55;
  padding: 12px 6px;
  text-align: center;
}
</style>
