<script setup lang="ts">
/**
 * 系统知识库门户首页（KnowledgeHome）
 * - 极速搜索（标题前缀优先 + 短中文词直召回）
 * - 一键「随手记」（直接写入个人空间并聚焦标题）
 * - 待我处理卡片（未发布草稿/修改提醒）
 * - 4 类空间广场 + 最近访问 + 星标收藏
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import {
  BarChartOutlined,
  BookOutlined,
  CheckOutlined,
  ClockCircleOutlined,
  CloseOutlined,
  EditOutlined,
  FileTextOutlined,
  FolderOutlined,
  PlusOutlined,
  RobotOutlined,
  SearchOutlined,
  StarFilled,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { iamApi } from '@/modules/iam/api/iamApi'
import { useUserStore } from '@/stores/user'
import {
  knowledgeApi,
  type KbHomeOverview,
  type KbSearchHit,
  type KbSpaceItem,
} from '../api/knowledgeApi'
import KbAskDrawer from '../components/KbAskDrawer.vue'
import KbOpsInsightsModal from '../components/KbOpsInsightsModal.vue'

const router = useRouter()
const userStore = useUserStore()

const loading = ref(false)
const overview = ref<KbHomeOverview>({
  spaces: [],
  recent: [],
  favorites: [],
  my_drafts: [],
  todo_count: 0,
})

const searchQuery = ref('')
const searchSpaceId = ref<string | undefined>(undefined)
const searchInputRef = ref<any>(null)
const searching = ref(false)
const searchHits = ref<KbSearchHit[]>([])
let searchTimer: number | null = null

const createOpen = ref(false)
const creating = ref(false)
const askOpen = ref(false)
const opsOpen = ref(false)
const departments = ref<Array<{ id: string; name: string }>>([])
const spaceForm = ref({
  name: '',
  space_type: 'global' as 'global' | 'department',
  description: '',
  visibility: 'tenant_open',
  department_id: undefined as string | undefined,
  default_publish_mode: 'auto' as 'auto' | 'manual',
})

const canCreateSpace = computed(
  () => userStore.userInfo?.is_superuser || userStore.hasPermission('kb:space:create'),
)

const SPACE_TYPE_META: Record<string, { label: string; color: string }> = {
  personal: { label: '个人', color: 'purple' },
  project: { label: '项目', color: 'blue' },
  department: { label: '部门', color: 'cyan' },
  global: { label: '公共', color: 'green' },
}

const ROLE_LABEL: Record<string, string> = {
  space_admin: '管理员',
  editor: '可编辑',
  commenter: '可评论',
  viewer: '只读',
}

async function loadHome() {
  loading.value = true
  try {
    overview.value = await knowledgeApi.home()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载知识库首页失败')
  } finally {
    loading.value = false
  }
}

function onSearchInput() {
  if (searchTimer) window.clearTimeout(searchTimer)
  const q = searchQuery.value.trim()
  if (!q) {
    searchHits.value = []
    return
  }
  searchTimer = window.setTimeout(async () => {
    searching.value = true
    try {
      searchHits.value = await knowledgeApi.search({
        q,
        space_id: searchSpaceId.value || undefined,
        limit: 15,
      })
    } finally {
      searching.value = false
    }
  }, 240)
}

async function handleQuickNote() {
  const personal = overview.value.spaces.find((s) => s.space_type === 'personal')
  if (!personal) {
    message.warning('正在初始化个人空间，请稍后重试')
    return
  }
  try {
    const doc = await knowledgeApi.createDoc({ space_id: personal.id, title: '无标题随手记', doc_type: 'doc' })
    router.push({ path: `/knowledge/docs/${doc.id}`, query: { edit: '1', new: '1' } })
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建失败')
  }
}

async function openCreateSpace() {
  createOpen.value = true
  if (!departments.value.length) {
    try {
      departments.value = (await iamApi.listDepartments()) || []
    } catch {
      departments.value = []
    }
  }
}

async function handleCreateSpace() {
  if (!spaceForm.value.name.trim()) {
    message.warning('请输入空间名称')
    return
  }
  creating.value = true
  try {
    const sp = await knowledgeApi.createSpace({
      name: spaceForm.value.name.trim(),
      space_type: spaceForm.value.space_type,
      description: spaceForm.value.description.trim() || undefined,
      visibility:
        spaceForm.value.space_type === 'department'
          ? spaceForm.value.visibility === 'tenant_open'
            ? 'tenant_readonly'
            : 'dept_members'
          : spaceForm.value.visibility,
      department_id: spaceForm.value.space_type === 'department' ? spaceForm.value.department_id || null : null,
      default_publish_mode: spaceForm.value.default_publish_mode,
    })
    message.success(`已创建知识空间「${sp.name}」`)
    createOpen.value = false
    spaceForm.value = {
      name: '',
      space_type: 'global',
      description: '',
      visibility: 'tenant_open',
      department_id: undefined,
      default_publish_mode: 'auto',
    }
    router.push(`/knowledge/spaces/${sp.id}`)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建空间失败')
  } finally {
    creating.value = false
  }
}

function openSpace(sp: KbSpaceItem) {
  router.push(`/knowledge/spaces/${sp.id}`)
}

function openDoc(docId: string, edit = false, highlight?: string) {
  const query: Record<string, string> = {}
  if (edit) query.edit = '1'
  if (highlight) query.highlight = highlight
  router.push(Object.keys(query).length ? { path: `/knowledge/docs/${docId}`, query } : `/knowledge/docs/${docId}`)
}

async function handleReviewRequest(reqId: string, approve: boolean) {
  try {
    await knowledgeApi.reviewAccessRequest(reqId, { approve })
    message.success(approve ? '已通过权限申请' : '已拒绝权限申请')
    await loadHome()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '审批操作失败')
  }
}

function onHomeKeydown(e: KeyboardEvent) {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    searchInputRef.value?.focus?.()
  }
}

onMounted(() => {
  window.addEventListener('keydown', onHomeKeydown)
  void loadHome()
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onHomeKeydown)
})
</script>

<template>
  <div class="kb-home">
    <!-- 顶部搜索与高频动作区 -->
    <div class="kb-hero">
      <div class="kb-hero-left">
        <div class="kb-hero-title">
          <BookOutlined /> 系统知识库
        </div>
        <div class="kb-hero-sub">团队规范、技术方案、项目沉淀与个人笔记统一工作区</div>
      </div>
      <div class="kb-hero-actions">
        <a-button @click="askOpen = true"><RobotOutlined /> 问知识库</a-button>
        <a-button @click="opsOpen = true"><BarChartOutlined /> 保鲜与缺口</a-button>
        <a-button type="primary" @click="handleQuickNote"><EditOutlined /> 随手记</a-button>
        <a-button v-if="canCreateSpace" @click="openCreateSpace"><PlusOutlined /> 新建空间</a-button>
      </div>
    </div>

    <!-- 搜索栏（Cmd/Ctrl+K 速搜 + 空间过滤 + 命中词直达高亮） -->
    <div class="kb-search-wrap">
      <div style="display: flex; gap: 8px; align-items: center">
        <a-select
          v-model:value="searchSpaceId"
          size="large"
          allow-clear
          placeholder="全部空间"
          style="width: 190px; flex-shrink: 0"
          @change="onSearchInput"
        >
          <a-select-option v-for="sp in overview.spaces" :key="sp.id" :value="sp.id">
            {{ sp.icon || '📚' }} {{ sp.name }}
          </a-select-option>
        </a-select>
        <a-input
          ref="searchInputRef"
          v-model:value="searchQuery"
          size="large"
          allow-clear
          placeholder="搜索知识库标题或正文关键词（Cmd/Ctrl+K 聚焦，支持短中文词）…"
          @input="onSearchInput"
        >
          <template #prefix><SearchOutlined style="color: #94a3b8" /></template>
        </a-input>
      </div>

      <div v-if="searchQuery.trim()" class="kb-search-results">
        <a-spin :spinning="searching">
          <div v-if="!searchHits.length && !searching" class="kb-sr-empty">
            未找到与「{{ searchQuery }}」匹配的已发布文档
          </div>
          <div
            v-for="hit in searchHits"
            :key="hit.id"
            class="kb-sr-item"
            @click="openDoc(hit.id, false, searchQuery.trim())"
          >
            <div class="kb-sr-title">
              <FileTextOutlined />
              <strong>{{ hit.title }}</strong>
              <a-tag>{{ hit.space_name }}</a-tag>
            </div>
            <div v-if="hit.snippet" class="kb-sr-snippet">{{ hit.snippet }}</div>
          </div>
        </a-spin>
      </div>
    </div>

    <a-spin :spinning="loading">
      <!-- 待我处理（未发布草稿 + 待审批权限申请 + 保鲜到期复核 + @我的批注） -->
      <div
        v-if="
          overview.my_drafts.length ||
          overview.pending_requests?.length ||
          overview.review_due_docs?.length ||
          overview.mentioned_comments?.length
        "
        class="kb-section todo-section"
      >
        <div class="kb-sec-head">
          <span>📝 待我处理（{{ overview.todo_count }}）</span>
          <span class="kb-sec-hint">包含待审批申请、保鲜到期文档、@我的批注与未发布草稿</span>
        </div>
        <div v-if="overview.pending_requests?.length" style="margin-bottom: 12px; display: flex; flex-direction: column; gap: 6px">
          <div v-for="req in overview.pending_requests" :key="req.id" class="kb-draft-chip" style="display: flex; align-items: center; justify-content: space-between">
            <div>
              <strong>{{ req.applicant_name }}</strong> 申请 <code>{{ req.requested_role }}</code> 访问
              <strong>{{ req.document_title || req.space_name }}</strong>
              <span v-if="req.reason" style="color: rgba(255,255,255,0.5); font-size: 12px"> · {{ req.reason }}</span>
            </div>
            <a-space size="small">
              <a-button size="small" type="primary" @click.stop="handleReviewRequest(req.id, true)"><CheckOutlined /> 同意</a-button>
              <a-button size="small" danger @click.stop="handleReviewRequest(req.id, false)"><CloseOutlined /> 拒绝</a-button>
            </a-space>
          </div>
        </div>
        <div v-if="overview.review_due_docs?.length" style="margin-bottom: 12px">
          <div style="font-size: 12px; color: #ffc53d; margin-bottom: 6px">⏰ 待复核（已超保鲜周期）</div>
          <div class="kb-draft-strip">
            <div v-for="rd in overview.review_due_docs" :key="rd.id" class="kb-draft-chip" @click="openDoc(rd.id)">
              <div class="kb-dc-title">{{ rd.title }}</div>
              <div class="kb-dc-sub">
                <span>{{ rd.space_name }}</span>
                <span style="color: #ffc53d">已 {{ rd.days_since }} 天未复核</span>
              </div>
            </div>
          </div>
        </div>
        <div v-if="overview.mentioned_comments?.length" style="margin-bottom: 12px">
          <div style="font-size: 12px; color: #69b1ff; margin-bottom: 6px">💬 @我的未解决批注</div>
          <div class="kb-draft-strip">
            <div
              v-for="mc in overview.mentioned_comments"
              :key="mc.id"
              class="kb-draft-chip"
              @click="router.push({ path: `/knowledge/docs/${mc.document_id}`, query: { comment: mc.id } })"
            >
              <div class="kb-dc-title">{{ mc.document_title }}</div>
              <div class="kb-dc-sub">
                <span>{{ mc.content }}</span>
              </div>
            </div>
          </div>
        </div>
        <div v-if="overview.my_drafts.length">
          <div style="font-size: 12px; color: rgba(255,255,255,0.55); margin-bottom: 6px">📄 未发布草稿</div>
          <div class="kb-draft-strip">
            <div v-for="d in overview.my_drafts" :key="d.id" class="kb-draft-chip" @click="openDoc(d.id, true)">
              <div class="kb-dc-title">{{ d.title }}</div>
              <div class="kb-dc-sub">
                <span>{{ d.space_name }}</span>
                <span>{{ d.updated_at ? dayjs(d.updated_at).format('MM-DD HH:mm') : '' }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 知识空间广场 -->
      <div class="kb-section">
        <div class="kb-sec-head">
          <span><FolderOutlined /> 我的知识空间（{{ overview.spaces.length }}）</span>
        </div>
        <div class="kb-space-grid">
          <div
            v-for="sp in overview.spaces"
            :key="sp.id"
            class="kb-space-card"
            @click="openSpace(sp)"
          >
            <div class="kb-sc-top">
              <span class="kb-sc-icon">{{ sp.icon || '📚' }}</span>
              <div class="kb-sc-info">
                <div class="kb-sc-name">{{ sp.name }}</div>
                <div class="kb-sc-tags">
                  <a-tag :color="SPACE_TYPE_META[sp.space_type]?.color || 'default'">
                    {{ SPACE_TYPE_META[sp.space_type]?.label || sp.space_type }}
                  </a-tag>
                  <span v-if="sp.my_role" class="kb-sc-role">{{ ROLE_LABEL[sp.my_role] || sp.my_role }}</span>
                  <span class="kb-sc-count">{{ sp.doc_count || 0 }} 篇文档</span>
                </div>
              </div>
            </div>
            <div v-if="sp.description" class="kb-sc-desc">{{ sp.description }}</div>
          </div>
        </div>
      </div>

      <!-- 最近访问 & 收藏 -->
      <div class="kb-two-col">
        <div class="kb-section">
          <div class="kb-sec-head">
            <span><ClockCircleOutlined /> 最近访问</span>
          </div>
          <a-empty v-if="!overview.recent.length" :image-style="{ height: '40px' }" description="暂无浏览记录" />
          <div v-else class="kb-brief-list">
            <div v-for="d in overview.recent" :key="d.id" class="kb-brief-row" @click="openDoc(d.id)">
              <div class="kb-br-left">
                <FileTextOutlined class="kb-br-icon" />
                <span class="kb-br-title">{{ d.title }}</span>
              </div>
              <div class="kb-br-right">
                <span class="kb-br-space">{{ d.space_name }}</span>
                <span class="kb-br-time">{{ d.updated_at ? dayjs(d.updated_at).format('MM-DD') : '' }}</span>
              </div>
            </div>
          </div>
        </div>

        <div class="kb-section">
          <div class="kb-sec-head">
            <span><StarFilled style="color: #f59e0b" /> 我的收藏</span>
          </div>
          <a-empty v-if="!overview.favorites.length" :image-style="{ height: '40px' }" description="常用规范可点星标置顶于此" />
          <div v-else class="kb-brief-list">
            <div v-for="d in overview.favorites" :key="d.id" class="kb-brief-row" @click="openDoc(d.id)">
              <div class="kb-br-left">
                <FileTextOutlined class="kb-br-icon" />
                <span class="kb-br-title">{{ d.title }}</span>
              </div>
              <div class="kb-br-right">
                <span class="kb-br-space">{{ d.space_name }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </a-spin>

    <!-- 新建空间弹窗 -->
    <a-modal
      v-model:open="createOpen"
      title="新建知识空间"
      :confirm-loading="creating"
      ok-text="立即创建"
      cancel-text="取消"
      @ok="handleCreateSpace"
    >
      <a-form layout="vertical">
        <a-form-item label="空间名称" required>
          <a-input v-model:value="spaceForm.name" placeholder="例如：研发规范中心、测试职能知识库" maxlength="120" />
        </a-form-item>
        <a-form-item label="空间类型">
          <a-radio-group v-model:value="spaceForm.space_type" button-style="solid">
            <a-radio-button value="global">📚 公共空间</a-radio-button>
            <a-radio-button value="department">🏬 部门空间</a-radio-button>
          </a-radio-group>
        </a-form-item>
        <a-form-item v-if="spaceForm.space_type === 'department'" label="绑定部门（本部门及下级自动可编辑）">
          <a-select
            v-model:value="spaceForm.department_id"
            allow-clear
            show-search
            option-filter-prop="label"
            placeholder="选择归属部门"
            :options="departments.map((d) => ({ value: d.id, label: d.name }))"
          />
        </a-form-item>
        <a-form-item label="可见范围预设">
          <a-radio-group v-model:value="spaceForm.visibility">
            <a-radio value="tenant_open">🌐 全员可读（可评论）</a-radio>
            <a-radio value="space_members">👥 仅空间/部门成员</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item label="默认发布模式">
          <a-radio-group v-model:value="spaceForm.default_publish_mode">
            <a-radio value="auto">⚡ 自动发布（推荐，退出编辑即生效）</a-radio>
            <a-radio value="manual">🛡️ 手动发布（适合规范制度，保留草稿双轨）</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item label="空间简介">
          <a-input v-model:value="spaceForm.description" placeholder="可选：介绍空间定位" />
        </a-form-item>
      </a-form>
    </a-modal>

    <KbAskDrawer v-model:open="askOpen" />
    <KbOpsInsightsModal v-model:open="opsOpen" />
  </div>
</template>

<style scoped>
.kb-home {
  max-width: 1200px;
  height: 100%;
  overflow-y: auto;
  margin: 0 auto;
  padding: 4px 12px 48px;
}
.kb-hero {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 18px;
}
.kb-hero-title {
  font-size: 22px;
  font-weight: 700;
  color: rgba(255, 255, 255, 0.92);
  display: flex;
  align-items: center;
  gap: 8px;
}
.kb-hero-sub {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.55);
  margin-top: 4px;
}
.kb-hero-actions {
  display: flex;
  gap: 10px;
}
.kb-search-wrap {
  position: relative;
  margin-bottom: 22px;
}
.kb-search-results {
  margin-top: 8px;
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 10px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
  max-height: 360px;
  overflow-y: auto;
}
.kb-sr-empty {
  padding: 20px;
  text-align: center;
  color: rgba(255, 255, 255, 0.45);
  font-size: 13px;
}
.kb-sr-item {
  padding: 12px 16px;
  border-bottom: 1px solid #2b2b2b;
  cursor: pointer;
}
.kb-sr-item:last-child { border-bottom: none; }
.kb-sr-item:hover { background: #2a2a2a; }
.kb-sr-title {
  display: flex;
  align-items: center;
  gap: 8px;
  color: rgba(255, 255, 255, 0.9);
  font-size: 14px;
}
.kb-sr-snippet {
  margin-top: 4px;
  font-size: 12.5px;
  color: rgba(255, 255, 255, 0.55);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.kb-section {
  background: #181818;
  border: 1px solid #2f2f2f;
  border-radius: 12px;
  padding: 16px 18px;
  margin-bottom: 18px;
}
.todo-section {
  border-color: rgba(250, 173, 20, 0.45);
  background: rgba(250, 173, 20, 0.08);
}
.kb-sec-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 15px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.9);
  margin-bottom: 14px;
}
.kb-sec-hint {
  font-size: 12px;
  font-weight: 400;
  color: #ffc53d;
}
.kb-draft-strip {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 10px;
}
.kb-draft-chip {
  padding: 10px 12px;
  background: #232323;
  border: 1px solid rgba(250, 173, 20, 0.35);
  border-radius: 8px;
  cursor: pointer;
  transition: transform 0.12s, border-color 0.15s;
}
.kb-draft-chip:hover {
  transform: translateY(-1px);
  border-color: #faad14;
}
.kb-dc-title {
  font-weight: 600;
  color: rgba(255, 255, 255, 0.9);
  font-size: 13.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.kb-dc-sub {
  display: flex;
  justify-content: space-between;
  margin-top: 6px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
}
.kb-space-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 12px;
}
.kb-space-card {
  padding: 14px 16px;
  border: 1px solid #303030;
  border-radius: 10px;
  background: #222;
  cursor: pointer;
  transition: all 0.15s ease;
}
.kb-space-card:hover {
  background: #292929;
  border-color: #1890ff;
  box-shadow: 0 4px 14px rgba(24, 144, 255, 0.16);
}
.kb-sc-top {
  display: flex;
  align-items: center;
  gap: 12px;
}
.kb-sc-icon {
  font-size: 26px;
  line-height: 1;
}
.kb-sc-info {
  min-width: 0;
  flex: 1;
}
.kb-sc-name {
  font-size: 15px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.92);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.kb-sc-tags {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 4px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
}
.kb-sc-desc {
  margin-top: 8px;
  font-size: 12.5px;
  color: rgba(255, 255, 255, 0.52);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.kb-two-col {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}
@media (max-width: 900px) {
  .kb-two-col {
    grid-template-columns: 1fr;
  }
}
.kb-brief-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.kb-brief-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 10px;
  border-radius: 7px;
  cursor: pointer;
}
.kb-brief-row:hover {
  background: #2a2a2a;
}
.kb-br-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1;
}
.kb-br-icon { color: rgba(255, 255, 255, 0.5); }
.kb-br-title {
  font-size: 13.5px;
  color: rgba(255, 255, 255, 0.88);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.kb-br-right {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.45);
  flex-shrink: 0;
}
</style>
