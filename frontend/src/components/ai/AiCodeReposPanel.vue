<script setup lang="ts">
/**
 * P0-4 只读代码仓库绑定管理 + P1-4 统一项目知识库检索工作面板
 * 支持在「AI 技能与 Agent 管理」和「AI 智能助手」两处直接复用。
 */
import { onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  BranchesOutlined,
  CloudSyncOutlined,
  DeleteOutlined,
  EditOutlined,
  PlusOutlined,
  ReloadOutlined,
  SearchOutlined,
} from '@ant-design/icons-vue'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'
import http from '@/api/index'

const props = defineProps<{
  projectId?: string
}>()

const router = useRouter()

const loadingRepos = ref(false)
const repos = ref<any[]>([])
const projects = ref<any[]>([])
const syncingId = ref<string | null>(null)

const modalOpen = ref(false)
const editingId = ref<string | null>(null)
const saving = ref(false)
const form = ref({
  name: '',
  project_id: undefined as string | undefined,
  git_url: '',
  branch: 'main',
  visibility: 'project' as 'project' | 'tenant' | 'admin',
  auth_username: 'oauth2',
  auth_token: '',
  clear_auth_token: false,
  description: '',
  enabled: true,
})

// P1-4 知识源与试查
const kbSources = ref<any[]>([])
const kbQuery = ref('')
const kbProjectId = ref<string | undefined>(props.projectId || undefined)
const kbSearching = ref(false)
const kbResults = ref<any[]>([])
const kbVectorChunks = ref<any[]>([])
const kbHasSearched = ref(false)

async function loadData() {
  loadingRepos.value = true
  try {
    const [repoRes, srcRes, projRes]: any[] = await Promise.all([
      aiPlatformApi.listCodeRepos({ include_disabled: true, ...(props.projectId ? { project_id: props.projectId } : {}) }),
      aiPlatformApi.listKnowledgeSources().catch(() => ({ sources: [] })),
      http.get('/projects', { params: { page: 1, size: 100 } }).catch(() => ({ items: [] })),
    ])
    const allRepos = Array.isArray(repoRes) ? repoRes : repoRes?.data || []
    repos.value = props.projectId
      ? allRepos.filter((r: any) => !r.project_id || r.project_id === props.projectId)
      : allRepos
    kbSources.value = srcRes?.sources || []
    projects.value = projRes?.items || projRes?.data?.items || (Array.isArray(projRes) ? projRes : [])
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载代码仓库列表失败')
  } finally {
    loadingRepos.value = false
  }
}

function openCreate() {
  editingId.value = null
  form.value = {
    name: '',
    project_id: props.projectId || undefined,
    git_url: '',
    branch: 'main',
    visibility: 'project',
    auth_username: 'oauth2',
    auth_token: '',
    clear_auth_token: false,
    description: '',
    enabled: true,
  }
  modalOpen.value = true
}

function openEdit(r: any) {
  editingId.value = r.id
  form.value = {
    name: r.name,
    project_id: r.project_id || undefined,
    git_url: r.git_url,
    branch: r.branch || 'main',
    visibility: r.visibility || 'project',
    auth_username: r.auth_username || 'oauth2',
    auth_token: '',
    clear_auth_token: false,
    description: r.description || '',
    enabled: r.enabled !== false,
  }
  modalOpen.value = true
}

async function saveRepo() {
  if (!form.value.name.trim() || !form.value.git_url.trim()) {
    message.warning('请填写仓库名称与 HTTP(S) Git 地址')
    return
  }
  saving.value = true
  try {
    const payload: any = {
      name: form.value.name.trim(),
      project_id: form.value.project_id || null,
      git_url: form.value.git_url.trim(),
      branch: form.value.branch.trim() || 'main',
      visibility: form.value.visibility,
      auth_username: form.value.auth_username.trim() || 'oauth2',
      description: form.value.description.trim(),
      enabled: form.value.enabled,
    }
    if (form.value.auth_token.trim()) {
      payload.auth_token = form.value.auth_token.trim()
    }
    if (editingId.value) {
      payload.clear_auth_token = form.value.clear_auth_token
      await aiPlatformApi.updateCodeRepo(editingId.value, payload)
      message.success('代码仓库已更新')
    } else {
      await aiPlatformApi.createCodeRepo(payload)
      message.success('代码仓库已绑定，点击「同步」即可拉取只读镜像')
    }
    modalOpen.value = false
    await loadData()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存失败')
  } finally {
    saving.value = false
  }
}

async function handleSync(r: any) {
  syncingId.value = r.id
  try {
    const res: any = await aiPlatformApi.syncCodeRepo(r.id)
    message.success(`同步完成（最新提交：${res?.last_commit_sha || 'HEAD'}）`)
    await loadData()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '同步失败')
  } finally {
    syncingId.value = null
  }
}

function handleDelete(r: any) {
  Modal.confirm({
    title: `删除只读代码仓「${r.name}」？`,
    content: '将解除绑定并清理平台本地只读缓存镜像，不会影响远端仓库。',
    okType: 'danger',
    onOk: async () => {
      try {
        await aiPlatformApi.deleteCodeRepo(r.id)
        message.success('已删除')
        await loadData()
      } catch (e: any) {
        message.error(e?.response?.data?.detail || '删除失败')
      }
    },
  })
}

async function runKbSearch() {
  if (!kbQuery.value.trim()) return
  kbSearching.value = true
  kbHasSearched.value = true
  try {
    const res: any = await aiPlatformApi.searchKnowledge({
      query: kbQuery.value.trim(),
      project_id: kbProjectId.value || null,
      top_k: 12,
    })
    kbResults.value = res?.items || []
    kbVectorChunks.value = res?.vector_chunks || []
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '知识库检索失败')
  } finally {
    kbSearching.value = false
  }
}

function jumpCitation(urlPath: string) {
  if (!urlPath) return
  router.push(urlPath)
}

function visLabel(v: string) {
  if (v === 'tenant') return '全租户可见'
  if (v === 'admin') return '仅管理员'
  return '关联项目成员'
}

watch(
  () => props.projectId,
  (pid) => {
    kbProjectId.value = pid || undefined
    loadData()
  }
)

onMounted(loadData)
</script>

<template>
  <div class="code-repos-kb-panel">
    <!-- 区域 1：只读代码仓库绑定（P0-4） -->
    <div class="section-head">
      <div>
        <div class="sec-title">
          <BranchesOutlined /> 项目只读代码仓库（内置助手 6 工具数据源）
        </div>
        <div class="sec-sub">
          绑定后，AI 智能助手与缺陷详情 AI 面板无需启动重型 Claude 进程，即可通过
          <code>git_log / git_show / git_diff / grep_code / read_file / list_dir</code> 秒级溯源提交与代码。
        </div>
      </div>
      <a-space>
        <a-button size="small" :loading="loadingRepos" @click="loadData">
          <template #icon><ReloadOutlined /></template>
          刷新
        </a-button>
        <a-button size="small" type="primary" @click="openCreate">
          <template #icon><PlusOutlined /></template>
          绑定代码仓库
        </a-button>
      </a-space>
    </div>

    <a-table
      :data-source="repos"
      :loading="loadingRepos"
      row-key="id"
      size="small"
      :pagination="{ pageSize: 8 }"
      style="margin-top: 10px"
    >
      <a-table-column title="仓库名称" data-index="name" width="160">
        <template #default="{ record }">
          <strong>{{ record.name }}</strong>
          <div v-if="record.description" class="cell-sub">{{ record.description }}</div>
        </template>
      </a-table-column>
      <a-table-column title="所属项目" data-index="project_name" width="130">
        <template #default="{ text }">
          <a-tag color="blue">{{ text || '全租户共享' }}</a-tag>
        </template>
      </a-table-column>
      <a-table-column title="分支 / 地址" ellipsis>
        <template #default="{ record }">
          <a-tag size="small">{{ record.branch }}</a-tag>
          <span class="mono-url" :title="record.git_url">{{ record.git_url }}</span>
        </template>
      </a-table-column>
      <a-table-column title="可见性 / 凭据" width="150">
        <template #default="{ record }">
          <a-tag size="small" :color="record.visibility === 'tenant' ? 'green' : record.visibility === 'admin' ? 'red' : 'geekblue'">
            {{ visLabel(record.visibility) }}
          </a-tag>
          <div class="cell-sub">{{ record.has_token ? `PAT: ${record.auth_token_masked}` : '个人凭证/匿名' }}</div>
        </template>
      </a-table-column>
      <a-table-column title="同步状态" width="155">
        <template #default="{ record }">
          <template v-if="record.last_commit_sha">
            <a-tag color="success" size="small">{{ record.last_commit_sha }}</a-tag>
          </template>
          <a-tag v-else color="default" size="small">未同步</a-tag>
          <div v-if="record.last_sync_error" class="cell-err" :title="record.last_sync_error">
            {{ record.last_sync_error }}
          </div>
        </template>
      </a-table-column>
      <a-table-column title="操作" width="185" fixed="right">
        <template #default="{ record }">
          <a-space size="small">
            <a-button
              size="small"
              type="primary"
              ghost
              :loading="syncingId === record.id"
              @click="handleSync(record)"
            >
              <template #icon><CloudSyncOutlined /></template>
              同步
            </a-button>
            <a-button size="small" @click="openEdit(record)">
              <template #icon><EditOutlined /></template>
            </a-button>
            <a-button size="small" danger @click="handleDelete(record)">
              <template #icon><DeleteOutlined /></template>
            </a-button>
          </a-space>
        </template>
      </a-table-column>
    </a-table>

    <!-- 区域 2：P1-4 统一项目知识库检索（IoC 可插拔，零改动兼容未来项目 Wiki） -->
    <a-divider style="margin: 20px 0 14px" />
    <div class="section-head">
      <div>
        <div class="sec-title"><SearchOutlined /> 统一项目知识库检索（IoC 多源融合）</div>
        <div class="sec-sub">
          当前已注册知识源：
          <a-tag v-for="s in kbSources" :key="s.source_type" color="cyan" size="small" style="margin-right: 4px">
            {{ s.display_label }}
          </a-tag>
          <span style="opacity: 0.72">（后续在项目管理下新增 Wiki 模块后，注册 1 个 <code>wiki</code> 知识源即可零改动自动纳入检索）</span>
        </div>
      </div>
    </div>

    <div class="kb-search-bar">
      <a-select
        v-model:value="kbProjectId"
        allow-clear
        placeholder="限定项目（默认全部可见项目）"
        style="width: 220px"
        size="small"
      >
        <a-select-option v-for="p in projects" :key="p.id" :value="p.id">{{ p.name }}</a-select-option>
      </a-select>
      <a-input-search
        v-model:value="kbQuery"
        size="small"
        placeholder="输入关键词试查需求、缺陷根因、项目记忆与代码仓 README/docs..."
        enter-button="联合检索"
        :loading="kbSearching"
        @search="runKbSearch"
      />
    </div>

    <div v-if="kbHasSearched" class="kb-results">
      <div v-if="!kbResults.length && !kbVectorChunks.length && !kbSearching" class="kb-empty">
        未检索到匹配条目（已按当前账号项目权限自动隔离）。
      </div>
      <div v-for="item in kbResults" :key="`${item.source_type}:${item.entity_id}`" class="kb-hit-card">
        <div class="kb-hit-head">
          <a-space size="small">
            <a-tag color="blue" size="small">{{ item.source_label }}</a-tag>
            <strong class="kb-hit-title">{{ item.title }}</strong>
          </a-space>
          <a-space size="small">
            <span class="kb-score">score {{ item.score }}</span>
            <a-button v-if="item.url_path" size="small" type="link" @click="jumpCitation(item.url_path)">
              查看 →
            </a-button>
          </a-space>
        </div>
        <div class="kb-hit-snippet">{{ item.snippet }}</div>
      </div>
    </div>

    <!-- 新增/编辑代码仓弹窗 -->
    <a-modal
      v-model:open="modalOpen"
      :title="editingId ? '编辑只读代码仓库' : '绑定只读代码仓库'"
      :confirm-loading="saving"
      width="560px"
      @ok="saveRepo"
    >
      <a-form layout="vertical">
        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="仓库别名" required>
              <a-input v-model:value="form.name" placeholder="例如：novadev-backend" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="关联项目（留空表示全租户共享）">
              <a-select v-model:value="form.project_id" allow-clear placeholder="选择所属项目">
                <a-select-option v-for="p in projects" :key="p.id" :value="p.id">{{ p.name }}</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
        </a-row>
        <a-form-item label="Git HTTP(S) 仓库地址" required>
          <a-input v-model:value="form.git_url" placeholder="https://git.example.com/group/repo.git" />
        </a-form-item>
        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="追踪分支">
              <a-input v-model:value="form.branch" placeholder="main" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="可见性控制">
              <a-select v-model:value="form.visibility">
                <a-select-option value="project">关联项目成员可见</a-select-option>
                <a-select-option value="tenant">全租户只读可见</a-select-option>
                <a-select-option value="admin">仅管理员可见</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
        </a-row>
        <a-row :gutter="12">
          <a-col :span="10">
            <a-form-item label="认证用户名（可选）">
              <a-input v-model:value="form.auth_username" placeholder="oauth2" />
            </a-form-item>
          </a-col>
          <a-col :span="14">
            <a-form-item label="只读 PAT Token（可选，留空自动复用个人 Git 凭证）">
              <a-input-password
                v-model:value="form.auth_token"
                :placeholder="editingId ? '留空保持原有 Token 不变' : '私有仓库可填只读 PAT'"
              />
            </a-form-item>
          </a-col>
        </a-row>
        <a-form-item label="仓库说明（帮助 AI 判断该查哪个仓）">
          <a-input v-model:value="form.description" placeholder="例如：核心订单与支付回调后端服务" />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style scoped>
.code-repos-kb-panel {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.section-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
}
.sec-title {
  font-size: 14px;
  font-weight: 600;
}
.sec-sub {
  font-size: 12px;
  opacity: 0.72;
  margin-top: 3px;
}
.cell-sub {
  font-size: 11.5px;
  opacity: 0.65;
  margin-top: 2px;
}
.cell-err {
  font-size: 11px;
  color: #ff7875;
  max-width: 140px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.mono-url {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  opacity: 0.82;
}
.kb-search-bar {
  display: flex;
  gap: 8px;
  margin-top: 6px;
}
.kb-results {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.kb-empty {
  font-size: 12.5px;
  opacity: 0.6;
  padding: 12px 4px;
}
.kb-hit-card {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid rgba(140, 140, 140, 0.22);
  background: rgba(140, 140, 140, 0.06);
}
.kb-hit-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.kb-hit-title {
  font-size: 13px;
}
.kb-score {
  font-size: 11px;
  opacity: 0.55;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.kb-hit-snippet {
  margin-top: 5px;
  font-size: 12px;
  opacity: 0.8;
  line-height: 1.5;
  white-space: pre-wrap;
}
</style>
