<script setup lang="ts">
/**
 * 嵌入项目工作台 ProjectDocsTab 的项目知识空间（KbProjectEmbeddedTab）
 * - 零配置懒初始化该项目专属知识空间（默认带 PRD 需求 / 技术方案 / 测试与复盘 3 个目录）
 * - 与原有「本项目需求文档 / PRD 中心」并列展示，不搬迁不破坏测试管理 PRD 数据
 * - 支持原地查阅、快速新建编辑与「↗ 全屏打开」直达知识库工作区
 */
import { computed, defineAsyncComponent, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import {
  BookOutlined,
  EditOutlined,
  ExpandOutlined,
  FolderAddOutlined,
  PlusOutlined,
} from '@ant-design/icons-vue'
import {
  knowledgeApi,
  type KbDocDetail,
  type KbSpaceItem,
  type KbTreeNode,
} from '../api/knowledgeApi'
import KbDocTree from './KbDocTree.vue'
import KbDocViewer from './KbDocViewer.vue'

const KbEditor = defineAsyncComponent(() => import('./KbEditor.vue'))

const props = defineProps<{
  projectId: string
}>()

const router = useRouter()
const loading = ref(false)
const space = ref<KbSpaceItem | null>(null)
const nodes = ref<KbTreeNode[]>([])
const activeDoc = ref<KbDocDetail | null>(null)
const isEditing = ref(false)
const focusTitle = ref(false)

const canEdit = computed(() => {
  const r = space.value?.my_role
  return (r === 'editor' || r === 'space_admin') && !space.value?.is_archived
})

async function initProjectSpace() {
  if (!props.projectId) return
  loading.value = true
  try {
    space.value = await knowledgeApi.getProjectSpace(props.projectId)
    await reloadTree()
    if (!activeDoc.value) {
      const firstDoc = nodes.value.find((n) => n.doc_type === 'doc')
      if (firstDoc) await openDoc(firstDoc.id, false)
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '初始化项目知识空间失败')
  } finally {
    loading.value = false
  }
}

async function reloadTree() {
  if (!space.value) return
  const res = await knowledgeApi.getTree(space.value.id)
  space.value = res.space
  nodes.value = res.nodes
}

async function openDoc(docId: string, edit = false, focus = false) {
  isEditing.value = false
  try {
    activeDoc.value = await knowledgeApi.getDoc(docId, true)
    if (edit && activeDoc.value.can_edit && activeDoc.value.doc_type === 'doc') {
      focusTitle.value = focus
      isEditing.value = true
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载文档失败')
  }
}

async function handleCreate(parentId: string | null, docType: 'doc' | 'folder') {
  if (!space.value) return
  if (docType === 'folder') {
    const title = window.prompt('请输入目录名称', '新建目录')
    if (!title || !title.trim()) return
    await knowledgeApi.createDoc({ space_id: space.value.id, parent_id: parentId, title: title.trim(), doc_type: 'folder' })
    await reloadTree()
    return
  }
  const created = await knowledgeApi.createDoc({ space_id: space.value.id, parent_id: parentId, title: '无标题文档', doc_type: 'doc' })
  await reloadTree()
  await openDoc(created.id, true, true)
}

async function handleRename(node: KbTreeNode) {
  const next = window.prompt('重命名', node.title)
  if (!next || !next.trim() || next.trim() === node.title) return
  await knowledgeApi.updateDocMeta(node.id, { title: next.trim() })
  await reloadTree()
  if (activeDoc.value?.id === node.id) activeDoc.value.title = next.trim()
}

async function handleDelete(node: KbTreeNode) {
  await knowledgeApi.deleteDoc(node.id)
  message.success('已移入回收站')
  await reloadTree()
  if (activeDoc.value?.id === node.id) {
    activeDoc.value = null
    isEditing.value = false
  }
}

async function handleMove(docId: string, newParentId: string | null, beforeId: string | null) {
  await knowledgeApi.moveDoc(docId, newParentId, beforeId)
  await reloadTree()
}

async function openCreatedDoc(docId: string) {
  await reloadTree()
  await openDoc(docId, true, false)
}

function openFullscreen() {
  if (activeDoc.value) router.push(`/knowledge/docs/${activeDoc.value.id}`)
  else if (space.value) router.push(`/knowledge/spaces/${space.value.id}`)
}

defineExpose({
  getSpaceId: () => space.value?.id || null,
  getPrdFolderId: () => nodes.value.find((n) => n.doc_type === 'folder' && n.title.includes('PRD'))?.id || null,
  openCreatedDoc,
  reloadTree,
})

watch(() => props.projectId, () => {
  activeDoc.value = null
  isEditing.value = false
  void initProjectSpace()
})

onMounted(initProjectSpace)
</script>

<template>
  <div class="kb-embed-card">
    <div class="kb-embed-head">
      <div class="kb-eh-title">
        <BookOutlined style="color: #2563eb" />
        <span>项目知识空间（Wiki）</span>
        <a-tag v-if="space" color="blue">{{ nodes.filter((n) => n.doc_type === 'doc').length }} 篇文档</a-tag>
      </div>
      <a-space size="small">
        <a-button v-if="canEdit" type="primary" size="small" @click="handleCreate(null, 'doc')">
          <PlusOutlined /> 新建文档
        </a-button>
        <a-button v-if="canEdit" size="small" @click="handleCreate(null, 'folder')">
          <FolderAddOutlined /> 新建目录
        </a-button>
        <a-button size="small" @click="openFullscreen">
          <ExpandOutlined /> 全屏知识库
        </a-button>
      </a-space>
    </div>

    <a-spin :spinning="loading">
      <div class="kb-embed-body">
        <div class="kb-embed-tree">
          <KbDocTree
            :nodes="nodes"
            :active-id="activeDoc?.id"
            :can-edit="canEdit"
            :can-admin="space?.my_role === 'space_admin'"
            @select="(n) => openDoc(n.id, false)"
            @create="handleCreate"
            @rename="handleRename"
            @duplicate="async (n) => { const c = await knowledgeApi.duplicateDoc(n.id); await openCreatedDoc(c.id) }"
            @toggle-pin="async (n) => { await knowledgeApi.updateDocMeta(n.id, { is_pinned: !n.is_pinned }); await reloadTree() }"
            @delete="handleDelete"
            @move="handleMove"
          />
        </div>

        <div class="kb-embed-content">
          <template v-if="activeDoc && activeDoc.doc_type === 'doc'">
            <KbEditor
              v-if="isEditing"
              :doc-id="activeDoc.id"
              :space-id="activeDoc.space_id"
              :initial-title="activeDoc.draft?.title || activeDoc.title"
              :initial-content-json="activeDoc.draft?.content_json || activeDoc.content_json"
              :initial-epoch="activeDoc.draft?.collab_epoch || 1"
              :publish-mode="activeDoc.effective_publish_mode"
              :status="activeDoc.status"
              :focus-title-on-mount="focusTitle"
              @title-change="(t) => { if (activeDoc) activeDoc.title = t }"
              @saved="reloadTree"
              @exit-edit="openDoc(activeDoc.id, false)"
              @discarded="openDoc(activeDoc.id, false)"
            />
            <template v-else>
              <div class="kb-ec-header">
                <h3>{{ activeDoc.title }}</h3>
                <a-button v-if="activeDoc.can_edit" type="primary" ghost size="small" @click="isEditing = true">
                  <EditOutlined /> 编辑
                </a-button>
              </div>
              <KbDocViewer
                :markdown="activeDoc.content_md"
                :compact="true"
                :show-outline="false"
                @request-edit="activeDoc.can_edit && (isEditing = true)"
              />
            </template>
          </template>
          <div v-else class="kb-embed-empty">
            <p>从左侧目录选择文档，或点击「新建文档」记录项目技术方案、评审纪要与排障复盘。</p>
            <a-button v-if="canEdit" type="primary" size="small" @click="handleCreate(null, 'doc')">
              <PlusOutlined /> 写第一篇项目 Wiki
            </a-button>
          </div>
        </div>
      </div>
    </a-spin>
  </div>
</template>

<style scoped>
.kb-embed-card {
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 10px;
  padding: 14px 16px;
  margin-bottom: 16px;
}
.kb-embed-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 10px;
  margin-bottom: 12px;
  border-bottom: 1px solid #303030;
}
.kb-eh-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14.5px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.9);
}
.kb-embed-body {
  display: flex;
  gap: 16px;
  min-height: 320px;
  max-height: 540px;
}
.kb-embed-tree {
  width: 240px;
  flex-shrink: 0;
  border-right: 1px solid #303030;
  padding-right: 10px;
  overflow-y: auto;
}
.kb-embed-content {
  flex: 1;
  min-width: 0;
  overflow-y: auto;
  padding-right: 4px;
}
.kb-ec-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
  padding-bottom: 8px;
  border-bottom: 1px solid #303030;
}
.kb-ec-header h3 {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.92);
}
.kb-embed-empty {
  height: 280px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  color: rgba(255, 255, 255, 0.48);
  font-size: 13px;
  text-align: center;
  gap: 10px;
}
</style>
