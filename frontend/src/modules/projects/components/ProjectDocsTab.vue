<script setup lang="ts">
/**
 * 项目工作台 · RAID 风险台账、PRD 文档与代码仓活跃快照 Tab（ProjectDocsTab v2.4）
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  AlertOutlined,
  BellOutlined,
  CodeOutlined,
  DeleteOutlined,
  FileTextOutlined,
  LinkOutlined,
  PlusOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { projectWorkspaceApi } from '@/modules/projects/api/projectApi'
import AiCodeReposPanel from '@/components/ai/AiCodeReposPanel.vue'
import ProjectCommentList from './ProjectCommentList.vue'
import { isModuleEnabled } from '@/core/moduleRegistry'

const props = defineProps<{
  projectId: string
  canCollaborate?: boolean
  canManage?: boolean
  isFrozen?: boolean
  users?: Array<{ id: string; username: string; full_name?: string | null }>
}>()

const canEdit = computed(() => props.canCollaborate !== false && !props.isFrozen)

const emit = defineEmits<{ (e: 'changed'): void }>()

const route = useRoute()
const router = useRouter()
const loading = ref(false)
const docs = ref<any[]>([])
const risks = ref<any[]>([])
const codeActivity = ref<any[]>([])

// RAID 登记弹窗
const riskModalOpen = ref(false)
const riskForm = ref({
  item_type: 'risk',
  level: 'high',
  title: '',
  description: '',
  owner_id: undefined as string | undefined,
  due_date: '',
  mitigation_plan: '',
})

// 风险详情与评论抽屉
const riskDrawerOpen = ref(false)
const activeRisk = ref<any | null>(null)
const savingRiskEdit = ref(false)
const riskEditForm = ref({
  level: 'high',
  status: 'open',
  owner_id: undefined as string | undefined,
  due_date: '',
  mitigation_plan: '',
})

async function loadAll() {
  if (!props.projectId) return
  loading.value = true
  try {
    const [dList, rList, cList] = await Promise.all([
      projectWorkspaceApi.listDocuments(props.projectId).catch(() => []),
      projectWorkspaceApi.listRisks(props.projectId).catch(() => []),
      projectWorkspaceApi.getCodeActivity(props.projectId).catch(() => []),
    ])
    docs.value = dList
    risks.value = rList
    codeActivity.value = cList
    if (route.query.risk) {
      const hit = rList.find((r: any) => String(r.id) === String(route.query.risk))
      if (hit) openRiskDrawer(hit)
    }
  } finally {
    loading.value = false
  }
}

async function handleCreateRisk() {
  if (!riskForm.value.title.trim()) {
    message.warning('请输入风险/阻塞标题')
    return
  }
  try {
    await projectWorkspaceApi.createRisk(props.projectId, {
      ...riskForm.value,
      due_date: riskForm.value.due_date || null,
    })
    message.success('已登记 RAID 风险/阻塞')
    riskModalOpen.value = false
    riskForm.value = { item_type: 'risk', level: 'high', title: '', description: '', owner_id: undefined, due_date: '', mitigation_plan: '' }
    await loadAll()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '登记失败')
  }
}

async function handleRiskStatus(r: any, status: string) {
  try {
    await projectWorkspaceApi.updateRisk(props.projectId, r.id, { status })
    r.status = status
    message.success('状态已更新')
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新失败')
  }
}

async function handleNudgeRisk(r: any) {
  try {
    await projectWorkspaceApi.nudgeRisk(props.projectId, r.id)
    message.success('已发送飞书与站内催办通知（4 小时防骚扰冷却生效）')
  } catch (e: any) {
    message.warning(e?.response?.data?.detail || '催办失败')
  }
}

function handleDeleteRisk(r: any) {
  Modal.confirm({
    title: `删除「${r.title}」？`,
    okType: 'danger',
    onOk: async () => {
      await projectWorkspaceApi.deleteRisk(props.projectId, r.id)
      message.success('已删除')
      await loadAll()
      emit('changed')
    },
  })
}

function openRiskDrawer(r: any) {
  activeRisk.value = r
  riskEditForm.value = {
    level: r.level || 'high',
    status: r.status || 'open',
    owner_id: r.owner_id || undefined,
    due_date: r.due_date || '',
    mitigation_plan: r.mitigation_plan || '',
  }
  riskDrawerOpen.value = true
}

async function saveRiskEdit() {
  if (!activeRisk.value) return
  savingRiskEdit.value = true
  try {
    const updated = await projectWorkspaceApi.updateRisk(props.projectId, activeRisk.value.id, {
      level: riskEditForm.value.level,
      status: riskEditForm.value.status,
      owner_id: riskEditForm.value.owner_id || null,
      due_date: riskEditForm.value.due_date || null,
      mitigation_plan: riskEditForm.value.mitigation_plan,
    })
    activeRisk.value = updated
    message.success('风险条目已更新')
    await loadAll()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新失败')
  } finally {
    savingRiskEdit.value = false
  }
}

watch(() => props.projectId, loadAll)
watch(
  () => route.query.risk,
  (rid) => {
    if (!rid) return
    const hit = risks.value.find((r: any) => String(r.id) === String(rid))
    if (hit) openRiskDrawer(hit)
  }
)
onMounted(loadAll)
</script>

<template>
  <div class="docs-tab-wrap">
    <!-- 1. RAID 风险 / 阻塞 / 决策台账 -->
    <div class="panel-card">
      <div class="pc-head">
        <span><AlertOutlined style="color: #f87171" /> RAID 风险 / 阻塞 / 决策台账（{{ risks.length }}）</span>
        <a-button v-if="canEdit" type="primary" size="small" @click="riskModalOpen = true">
          <PlusOutlined /> 登记风险 / 阻塞
        </a-button>
      </div>
      <a-empty v-if="!risks.length" description="当前项目暂无登记的风险或阻塞项" />
      <a-table v-else :data-source="risks" row-key="id" size="small" :pagination="false">
        <a-table-column title="类型 / 级别" width="130">
          <template #default="{ record }">
            <a-tag :color="record.item_type === 'blocker' ? 'red' : record.item_type === 'decision' ? 'purple' : 'orange'">
              {{ record.item_type === 'blocker' ? '阻塞' : record.item_type === 'decision' ? '决策' : '风险' }}
            </a-tag>
            <a-tag :color="record.level === 'high' ? 'error' : record.level === 'medium' ? 'warning' : 'default'">
              {{ record.level.toUpperCase() }}
            </a-tag>
          </template>
        </a-table-column>
        <a-table-column title="标题与应对措施">
          <template #default="{ record }">
            <a class="risk-title-link" @click="openRiskDrawer(record)">{{ record.title }}</a>
            <div v-if="record.mitigation_plan" class="risk-mit-sub">应对：{{ record.mitigation_plan }}</div>
          </template>
        </a-table-column>
        <a-table-column title="责任人" width="100">
          <template #default="{ record }">{{ record.owner?.full_name || record.owner?.username || '-' }}</template>
        </a-table-column>
        <a-table-column title="停留 / 逾期" width="125">
          <template #default="{ record }">
            <span class="risk-stay">停留 {{ record.stay_days }} 天</span>
            <a-tag v-if="record.overdue_days > 0" color="red" style="margin-left: 4px">逾 {{ record.overdue_days }}d</a-tag>
          </template>
        </a-table-column>
        <a-table-column title="状态" width="115">
          <template #default="{ record }">
            <a-select :value="record.status" size="small" style="width: 102px" :disabled="!canEdit" @change="(v: any) => handleRiskStatus(record, String(v))">
              <a-select-option value="open">待处理</a-select-option>
              <a-select-option value="mitigating">缓解中</a-select-option>
              <a-select-option value="resolved">已解决</a-select-option>
              <a-select-option value="closed">已关闭</a-select-option>
            </a-select>
          </template>
        </a-table-column>
        <a-table-column title="操作" width="130">
          <template #default="{ record }">
            <a-space size="small">
              <a-button v-if="canEdit && record.status !== 'resolved' && record.status !== 'closed'" type="link" size="small" @click="handleNudgeRisk(record)">
                <BellOutlined /> 催办
              </a-button>
              <a-button v-if="canEdit" type="link" size="small" danger @click="handleDeleteRisk(record)"><DeleteOutlined /></a-button>
            </a-space>
          </template>
        </a-table-column>
      </a-table>
    </div>

    <!-- 2. PRD 需求文档中心 -->
    <div class="panel-card">
      <div class="pc-head">
        <span><FileTextOutlined /> 本项目需求文档 / PRD 中心（{{ docs.length }}）</span>
        <a-button size="small" @click="router.push('/testing/ai-studio')">前往文档中心上传 PRD</a-button>
      </div>
      <a-spin :spinning="loading">
        <a-empty v-if="!docs.length" description="本项目暂未关联 PRD 文档" />
        <div v-else class="doc-grid">
          <div v-for="d in docs" :key="d.id" class="doc-item">
            <div class="di-top">
              <a-tag color="blue">{{ d.code }}</a-tag>
              <strong class="di-name">{{ d.name }}</strong>
              <span class="di-ver">v{{ d.version }}</span>
            </div>
            <div class="di-foot">
              <span>{{ d.filename || '外部文档链接' }} · {{ d.updated_at ? dayjs(d.updated_at).format('YYYY-MM-DD') : '' }}</span>
              <a v-if="d.link" :href="d.link" target="_blank" rel="noopener"><LinkOutlined /> 打开外链</a>
            </div>
          </div>
        </div>
      </a-spin>
    </div>

    <!-- 3. 关联代码仓异步活跃度与管理 -->
    <div v-if="isModuleEnabled('ai_platform')" class="panel-card">
      <div class="pc-head">
        <span><CodeOutlined /> 绑定代码仓库与近 7 日活跃快照</span>
      </div>
      <div v-if="codeActivity.length" class="repo-strip">
        <div v-for="rp in codeActivity" :key="rp.id" class="repo-card">
          <div class="rc-head">
            <strong>{{ rp.name }}</strong>
            <a-tag color="blue">{{ rp.branch }}</a-tag>
            <a-tag :color="(rp.activity_snapshot?.commits_7d || 0) > 0 ? 'green' : 'default'">
              近 7 日 {{ rp.activity_snapshot?.commits_7d || 0 }} 提交
            </a-tag>
          </div>
          <div class="rc-sub">
            最新 SHA: <code>{{ rp.last_commit_sha || '-' }}</code> ·
            活跃贡献者: {{ (rp.activity_snapshot?.active_authors_7d || []).join('、') || '暂无快照' }}
          </div>
        </div>
      </div>
      <AiCodeReposPanel :project-id="projectId" />
    </div>

    <!-- 登记风险弹窗 -->
    <a-modal v-model:open="riskModalOpen" title="登记 RAID 风险 / 阻塞 / 决策" @ok="handleCreateRisk">
      <a-form layout="vertical">
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px">
          <a-form-item label="条目类型">
            <a-select v-model:value="riskForm.item_type">
              <a-select-option value="risk">风险 (Risk)</a-select-option>
              <a-select-option value="blocker">阻塞 (Blocker)</a-select-option>
              <a-select-option value="decision">决策 (Decision)</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="严重级别">
            <a-select v-model:value="riskForm.level">
              <a-select-option value="high">高 (HIGH)</a-select-option>
              <a-select-option value="medium">中 (MEDIUM)</a-select-option>
              <a-select-option value="low">低 (LOW)</a-select-option>
            </a-select>
          </a-form-item>
        </div>
        <a-form-item label="标题" required>
          <a-input v-model:value="riskForm.title" placeholder="简明描述风险或阻塞卡点" />
        </a-form-item>
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px">
          <a-form-item label="责任人">
            <a-select v-model:value="riskForm.owner_id" allow-clear show-search option-filter-prop="label" placeholder="默认当前操作人">
              <a-select-option v-for="u in users || []" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                {{ u.full_name || u.username }}
              </a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="期望解决日">
            <a-input v-model:value="riskForm.due_date" type="date" />
          </a-form-item>
        </div>
        <a-form-item label="缓解/应对方案">
          <a-textarea v-model:value="riskForm.mitigation_plan" :rows="2" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 风险详情与 @提及 讨论抽屉 -->
    <a-drawer v-model:open="riskDrawerOpen" :title="activeRisk?.title || '风险详情'" width="500">
      <template v-if="activeRisk">
        <a-form layout="vertical" size="small">
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px">
            <a-form-item label="级别">
              <a-select v-model:value="riskEditForm.level" :disabled="!canEdit">
                <a-select-option value="high">高 (HIGH)</a-select-option>
                <a-select-option value="medium">中 (MEDIUM)</a-select-option>
                <a-select-option value="low">低 (LOW)</a-select-option>
              </a-select>
            </a-form-item>
            <a-form-item label="状态">
              <a-select v-model:value="riskEditForm.status" :disabled="!canEdit">
                <a-select-option value="open">待处理</a-select-option>
                <a-select-option value="mitigating">缓解中</a-select-option>
                <a-select-option value="resolved">已解决</a-select-option>
                <a-select-option value="closed">已关闭</a-select-option>
              </a-select>
            </a-form-item>
            <a-form-item label="责任人">
              <a-select v-model:value="riskEditForm.owner_id" allow-clear show-search option-filter-prop="label" :disabled="!canEdit">
                <a-select-option v-for="u in users || []" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                  {{ u.full_name || u.username }}
                </a-select-option>
              </a-select>
            </a-form-item>
            <a-form-item label="期望解决日">
              <a-input v-model:value="riskEditForm.due_date" type="date" :disabled="!canEdit" />
            </a-form-item>
          </div>
          <a-form-item label="应对/缓解方案">
            <a-textarea v-model:value="riskEditForm.mitigation_plan" :rows="3" :disabled="!canEdit" />
          </a-form-item>
          <a-button v-if="canEdit" type="primary" size="small" :loading="savingRiskEdit" @click="saveRiskEdit">
            保存风险更新
          </a-button>
        </a-form>
        <a-divider>讨论与跟进（@提及同步飞书）</a-divider>
        <ProjectCommentList
          :project-id="projectId"
          entity-type="risk"
          :entity-id="activeRisk.id"
          :users="users || []"
          :disabled="isFrozen"
        />
      </template>
    </a-drawer>
  </div>
</template>

<style scoped>
.docs-tab-wrap {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding-bottom: 16px;
}
.panel-card {
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 10px;
  padding: 16px;
  color: rgba(255, 255, 255, 0.88);
}
.pc-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-weight: 600;
  font-size: 14px;
  margin-bottom: 12px;
  color: rgba(255, 255, 255, 0.92);
}
.risk-title-link {
  font-weight: 600;
  color: rgba(255, 255, 255, 0.92);
}
.risk-title-link:hover {
  color: #60a5fa;
}
.risk-mit-sub,
.risk-stay {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
}
.doc-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 10px;
}
.doc-item {
  border: 1px solid #303030;
  border-radius: 8px;
  padding: 10px 12px;
  background: rgba(255, 255, 255, 0.04);
}
.di-top {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
}
.di-name {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: rgba(255, 255, 255, 0.9);
}
.di-ver {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.5);
}
.di-foot {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
}
.repo-strip {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 10px;
  margin-bottom: 12px;
}
.repo-card {
  border: 1px solid #303030;
  background: rgba(255, 255, 255, 0.04);
  border-radius: 8px;
  padding: 10px 12px;
}
.rc-head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 4px;
  color: rgba(255, 255, 255, 0.92);
}
.rc-sub {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
}
</style>
