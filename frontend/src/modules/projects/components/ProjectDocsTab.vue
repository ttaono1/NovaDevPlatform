<script setup lang="ts">
/**
 * 项目工作台 · 风险与阻塞跟进、PRD 文档与代码仓活跃快照 Tab（ProjectDocsTab v2.3）
 * - 全面去黑话白话化：风险与阻塞跟进（风险 / 阻塞问题 / 跟进行动 / 关键决策）
 * - 顶部实时内生阻塞自动感知带：自动聚合阻塞中任务、高危未关缺陷、待确认变更与排期挤压，点击原地开抽屉解阻
 * - 响应工作台顶栏 onlyMine 筛选本人负责项
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  AlertOutlined,
  BellOutlined,
  CheckCircleOutlined,
  CodeOutlined,
  DeleteOutlined,
  FileTextOutlined,
  LinkOutlined,
  PlusOutlined,
  WarningOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { projectWorkspaceApi } from '@/modules/projects/api/projectApi'
import AiCodeReposPanel from '@/components/ai/AiCodeReposPanel.vue'
import ProjectCommentList from './ProjectCommentList.vue'
import KbProjectEmbeddedTab from '@/modules/knowledge/components/KbProjectEmbeddedTab.vue'
import { knowledgeApi } from '@/modules/knowledge/api/knowledgeApi'
import { isModuleEnabled } from '@/core/moduleRegistry'

const props = defineProps<{
  projectId: string
  canCollaborate?: boolean
  canManage?: boolean
  isFrozen?: boolean
  onlyMine?: boolean
  users?: Array<{ id: string; username: string; full_name?: string | null }>
}>()

const canEdit = computed(() => props.canCollaborate !== false && !props.isFrozen)

const emit = defineEmits<{
  (e: 'changed'): void
  (e: 'navigate-tab', tab: string, extraQuery?: Record<string, string>): void
  (e: 'open-work-item', type: 'requirement' | 'task' | 'defect', id: string): void
}>()

const route = useRoute()
const router = useRouter()
const loading = ref(false)
const docs = ref<any[]>([])
const kbTabRef = ref<InstanceType<typeof KbProjectEmbeddedTab> | null>(null)
const convertingPrdId = ref<string | null>(null)

async function handleConvertPrdToWiki(d: any) {
  convertingPrdId.value = d.id
  try {
    let spaceId = kbTabRef.value?.getSpaceId()
    if (!spaceId) {
      const sp = await knowledgeApi.getProjectSpace(props.projectId)
      spaceId = sp.id
    }
    const parentId = kbTabRef.value?.getPrdFolderId() || null
    const contentJson = {
      type: 'doc',
      content: [
        {
          type: 'blockquote',
          content: [
            {
              type: 'paragraph',
              content: [
                {
                  type: 'text',
                  text: `来源 PRD：${d.code || ''} ${d.name}（v${d.version || '1'}）${d.filename ? ` · 文件：${d.filename}` : ''}`,
                },
              ],
            },
          ],
        },
        ...(d.link
          ? [
              {
                type: 'paragraph',
                content: [
                  { type: 'text', text: '原始 PRD 链接：' },
                  { type: 'text', text: d.link, marks: [{ type: 'link', attrs: { href: d.link } }] },
                ],
              },
            ]
          : []),
        { type: 'heading', attrs: { level: 2 }, content: [{ type: 'text', text: '需求摘要与补充说明' }] },
        { type: 'paragraph', content: [{ type: 'text', text: '在此补充团队评审结论、技术边界与验收要点…' }] },
      ],
    }
    const created = await knowledgeApi.createDoc({
      space_id: spaceId,
      parent_id: parentId,
      title: `${d.code ? `[${d.code}] ` : ''}${d.name}`,
      doc_type: 'doc',
      content_json: contentJson,
      source_type: 'import',
      source_ref: `prd:${d.id}`,
    })
    message.success('已生成 Wiki 草稿（原 PRD 保持不变）')
    await kbTabRef.value?.openCreatedDoc(created.id)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '转为 Wiki 失败')
  } finally {
    convertingPrdId.value = null
  }
}
const risks = ref<any[]>([])
const codeActivity = ref<any[]>([])
const intrinsic = ref<{
  blocked_tasks: any[]
  high_defects: any[]
  pending_changes: any[]
  collisions: any[]
  total_count: number
}>({
  blocked_tasks: [],
  high_defects: [],
  pending_changes: [],
  collisions: [],
  total_count: 0,
})
const intrinsicCollapsed = ref(false)
const intrinsicShowAll = ref(false)

const flatIntrinsicCards = computed(() => {
  const list: Array<{
    key: string
    kind: 'task' | 'defect' | 'change' | 'collision'
    danger: boolean
    tagColor: string
    tagText: string
    owner?: string
    title: string
    sub: string
    entityId?: string
  }> = []
  for (const bt of intrinsic.value.blocked_tasks || []) {
    list.push({
      key: `bt_${bt.id}`,
      kind: 'task',
      danger: true,
      tagColor: 'red',
      tagText: `🚧 阻塞任务 · ${bt.task_code}`,
      owner: bt.assignee_name,
      title: bt.title,
      sub: `原因：${bt.blocked_reason || '未填写'}`,
      entityId: bt.id,
    })
  }
  for (const df of intrinsic.value.high_defects || []) {
    list.push({
      key: `df_${df.id}`,
      kind: 'defect',
      danger: df.severity === 'P0',
      tagColor: df.severity === 'P0' ? 'red' : 'orange',
      tagText: `${df.severity} 缺陷 · ${df.defect_num}`,
      owner: df.assignee_name,
      title: df.title,
      sub: `状态：${df.status}`,
      entityId: df.id,
    })
  }
  for (const cr of intrinsic.value.pending_changes || []) {
    list.push({
      key: `cr_${cr.id}`,
      kind: 'change',
      danger: false,
      tagColor: 'gold',
      tagText: `待确认变更 · ${cr.req_code}`,
      title: cr.title,
      sub: cr.reason || '待评估确认',
      entityId: cr.requirement_id,
    })
  }
  ;(intrinsic.value.collisions || []).forEach((col: any, idx: number) => {
    list.push({
      key: `col_${idx}`,
      kind: 'collision',
      danger: true,
      tagColor: 'volcano',
      tagText: `排期冲突 · 挤压 ${col.squeeze_days} 天`,
      title: `${col.source_name} ➔ ${col.target_name}`,
      sub: '点击前往计划视图调整窗口',
    })
  })
  return list
})

const visibleIntrinsicCards = computed(() =>
  intrinsicShowAll.value ? flatIntrinsicCards.value : flatIntrinsicCards.value.slice(0, 6)
)

function handleIntrinsicCardClick(c: (typeof flatIntrinsicCards.value)[number]) {
  if (c.kind === 'task' && c.entityId) emit('open-work-item', 'task', c.entityId)
  else if (c.kind === 'defect' && c.entityId) emit('open-work-item', 'defect', c.entityId)
  else if (c.kind === 'change' && c.entityId) emit('open-work-item', 'requirement', c.entityId)
  else if (c.kind === 'collision') emit('navigate-tab', 'plan')
}

const RISK_TYPE_META: Record<string, { label: string; color: string }> = {
  risk: { label: '风险', color: 'orange' },
  blocker: { label: '阻塞问题', color: 'red' },
  action: { label: '跟进行动', color: 'blue' },
  decision: { label: '关键决策', color: 'purple' },
}

// 风险登记弹窗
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
  item_type: 'risk',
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
    const mineParam = props.onlyMine ? { only_mine: true } : undefined
    const [dList, rList, cList, intrRes] = await Promise.all([
      projectWorkspaceApi.listDocuments(props.projectId).catch(() => []),
      projectWorkspaceApi.listRisks(props.projectId, mineParam).catch(() => []),
      projectWorkspaceApi.getCodeActivity(props.projectId).catch(() => []),
      projectWorkspaceApi
        .getIntrinsicBlockers(props.projectId, mineParam)
        .catch(() => ({ blocked_tasks: [], high_defects: [], pending_changes: [], collisions: [], total_count: 0 })),
    ])
    docs.value = dList
    risks.value = rList
    codeActivity.value = cList
    intrinsic.value = intrRes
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
    message.warning('请输入标题')
    return
  }
  try {
    await projectWorkspaceApi.createRisk(props.projectId, {
      ...riskForm.value,
      due_date: riskForm.value.due_date || null,
    })
    message.success('已登记跟进项')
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
    item_type: r.item_type || 'risk',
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
      item_type: riskEditForm.value.item_type,
      level: riskEditForm.value.level,
      status: riskEditForm.value.status,
      owner_id: riskEditForm.value.owner_id || null,
      due_date: riskEditForm.value.due_date || null,
      mitigation_plan: riskEditForm.value.mitigation_plan,
    })
    activeRisk.value = updated
    message.success('已保存更新')
    await loadAll()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新失败')
  } finally {
    savingRiskEdit.value = false
  }
}

watch(() => [props.projectId, props.onlyMine], loadAll)
watch(
  () => route.query.risk,
  (rid) => {
    if (!rid) return
    const hit = risks.value.find((r: any) => String(r.id) === String(rid))
    if (hit) openRiskDrawer(hit)
  }
)
onMounted(loadAll)

defineExpose({ reload: loadAll })
</script>

<template>
  <div class="docs-tab-wrap">
    <!-- 0. 实时内生阻塞自动感知带（默认前 6 条防霸屏，支持一键展开全部或折叠，点击原地滑出抽屉处理） -->
    <div v-if="flatIntrinsicCards.length > 0" class="intrinsic-strip">
      <div class="is-head" :style="{ marginBottom: intrinsicCollapsed ? '0' : '10px' }">
        <span>
          <WarningOutlined style="color: #f87171" /> 实时感知阻塞与高优关注（{{ flatIntrinsicCards.length }} 项 · 点击原地处理）
        </span>
        <a-space :size="8">
          <span class="is-tip">由任务阻塞、未关 P0/P1 缺陷及排期冲突实时汇总</span>
          <a-button
            v-if="!intrinsicCollapsed && flatIntrinsicCards.length > 6"
            type="link"
            size="small"
            style="padding: 0"
            @click="intrinsicShowAll = !intrinsicShowAll"
          >
            {{ intrinsicShowAll ? '收起至前 6 项 ▴' : `展开全部 ${flatIntrinsicCards.length} 项 ▾` }}
          </a-button>
          <a-button type="text" size="small" style="color: rgba(255,255,255,0.65)" @click="intrinsicCollapsed = !intrinsicCollapsed">
            {{ intrinsicCollapsed ? '展开 ▾' : '折叠 ▴' }}
          </a-button>
        </a-space>
      </div>
      <div v-if="!intrinsicCollapsed" class="is-grid">
        <div
          v-for="card in visibleIntrinsicCards"
          :key="card.key"
          class="is-card"
          :class="card.danger ? 'is-danger' : 'is-warn'"
          @click="handleIntrinsicCardClick(card)"
        >
          <div class="isc-top">
            <a-tag :color="card.tagColor" size="small" style="margin: 0">{{ card.tagText }}</a-tag>
            <span v-if="card.owner" class="isc-owner">{{ card.owner }}</span>
          </div>
          <div class="isc-title">{{ card.title }}</div>
          <div class="isc-sub">{{ card.sub }}</div>
        </div>
      </div>
    </div>
    <div v-else class="intrinsic-clean-bar">
      <CheckCircleOutlined style="color: #10b981" />
      <span>当前无阻塞任务、未闭环 P0/P1 高危缺陷或排期挤压冲突</span>
    </div>

    <!-- 1. 风险与阻塞跟进（外部依赖 / 关键决策补充登记） -->
    <div class="panel-card">
      <div class="pc-head">
        <span><AlertOutlined style="color: #f87171" /> 风险与阻塞跟进（{{ risks.length }}）</span>
        <a-button v-if="canEdit" type="primary" size="small" @click="riskModalOpen = true">
          <PlusOutlined /> 登记风险 / 决策
        </a-button>
      </div>
      <a-empty v-if="!risks.length" description="暂无手动登记的外部风险、跟进行动或关键决策" />
      <a-table v-else :data-source="risks" row-key="id" size="small" :pagination="false">
        <a-table-column title="分类 / 级别" width="145">
          <template #default="{ record }">
            <a-tag :color="RISK_TYPE_META[record.item_type]?.color || 'orange'">
              {{ RISK_TYPE_META[record.item_type]?.label || record.item_type }}
            </a-tag>
            <a-tag :color="record.level === 'high' ? 'error' : record.level === 'medium' ? 'warning' : 'default'">
              {{ record.level === 'high' ? '高' : record.level === 'medium' ? '中' : '低' }}
            </a-tag>
          </template>
        </a-table-column>
        <a-table-column title="事项标题与应对方案">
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
            <a-tag v-if="record.overdue_days > 0" color="red" style="margin-left: 4px">逾 {{ record.overdue_days }}天</a-tag>
          </template>
        </a-table-column>
        <a-table-column title="状态" width="115">
          <template #default="{ record }">
            <a-select :value="record.status" size="small" style="width: 102px" :disabled="!canEdit" @change="(v: any) => handleRiskStatus(record, String(v))">
              <a-select-option value="open">待处理</a-select-option>
              <a-select-option value="mitigating">跟进缓解中</a-select-option>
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

    <!-- 1.5 项目知识空间（Wiki，与下方测试管理 PRD 中心并列共存） -->
    <KbProjectEmbeddedTab v-if="isModuleEnabled('knowledge')" ref="kbTabRef" :project-id="projectId" />

    <!-- 2. PRD 需求文档中心 -->
    <div class="panel-card">
      <div class="pc-head">
        <span><FileTextOutlined /> 本项目需求文档 / PRD 中心（{{ docs.length }}）</span>
        <a-button size="small" @click="router.push('/testing/ai-studio?tab=docs')">前往文档中心上传 PRD</a-button>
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
              <a-space size="small">
                <a v-if="d.link" :href="d.link" target="_blank" rel="noopener"><LinkOutlined /> 打开外链</a>
                <a-button
                  v-if="isModuleEnabled('knowledge') && canEdit"
                  type="link"
                  size="small"
                  style="padding: 0"
                  :loading="convertingPrdId === d.id"
                  @click="handleConvertPrdToWiki(d)"
                >
                  转为 Wiki
                </a-button>
              </a-space>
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
    <a-modal v-model:open="riskModalOpen" title="登记风险与阻塞跟进" @ok="handleCreateRisk">
      <a-form layout="vertical">
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px">
          <a-form-item label="事项分类">
            <a-select v-model:value="riskForm.item_type">
              <a-select-option value="risk">风险</a-select-option>
              <a-select-option value="blocker">阻塞问题</a-select-option>
              <a-select-option value="action">跟进行动</a-select-option>
              <a-select-option value="decision">关键决策</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="严重级别">
            <a-select v-model:value="riskForm.level">
              <a-select-option value="high">高优先级</a-select-option>
              <a-select-option value="medium">中优先级</a-select-option>
              <a-select-option value="low">低优先级</a-select-option>
            </a-select>
          </a-form-item>
        </div>
        <a-form-item label="标题" required>
          <a-input v-model:value="riskForm.title" placeholder="简明描述风险、外部阻塞或关键决策" />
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
        <a-form-item label="应对/缓解方案">
          <a-textarea v-model:value="riskForm.mitigation_plan" :rows="2" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 风险详情与 @提及 讨论抽屉 -->
    <a-drawer v-model:open="riskDrawerOpen" :title="activeRisk?.title || '跟进详情'" width="500">
      <template v-if="activeRisk">
        <a-form layout="vertical" size="small">
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px">
            <a-form-item label="分类">
              <a-select v-model:value="riskEditForm.item_type" :disabled="!canEdit">
                <a-select-option value="risk">风险</a-select-option>
                <a-select-option value="blocker">阻塞问题</a-select-option>
                <a-select-option value="action">跟进行动</a-select-option>
                <a-select-option value="decision">关键决策</a-select-option>
              </a-select>
            </a-form-item>
            <a-form-item label="级别">
              <a-select v-model:value="riskEditForm.level" :disabled="!canEdit">
                <a-select-option value="high">高优先级</a-select-option>
                <a-select-option value="medium">中优先级</a-select-option>
                <a-select-option value="low">低优先级</a-select-option>
              </a-select>
            </a-form-item>
            <a-form-item label="状态">
              <a-select v-model:value="riskEditForm.status" :disabled="!canEdit">
                <a-select-option value="open">待处理</a-select-option>
                <a-select-option value="mitigating">跟进缓解中</a-select-option>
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
          </div>
          <a-form-item label="期望解决日">
            <a-input v-model:value="riskEditForm.due_date" type="date" :disabled="!canEdit" />
          </a-form-item>
          <a-form-item label="应对/缓解方案">
            <a-textarea v-model:value="riskEditForm.mitigation_plan" :rows="3" :disabled="!canEdit" />
          </a-form-item>
          <a-button v-if="canEdit" type="primary" size="small" :loading="savingRiskEdit" @click="saveRiskEdit">
            保存更新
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
.intrinsic-strip {
  background: rgba(239, 68, 68, 0.06);
  border: 1px solid rgba(239, 68, 68, 0.32);
  border-radius: 10px;
  padding: 12px 14px;
}
.is-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-weight: 600;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.92);
  margin-bottom: 10px;
}
.is-tip {
  font-size: 12px;
  font-weight: 400;
  color: rgba(255, 255, 255, 0.5);
}
.is-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 10px;
}
.is-card {
  background: #1f1f1f;
  border: 1px solid #303030;
  border-left: 3px solid #f59e0b;
  border-radius: 8px;
  padding: 9px 11px;
  cursor: pointer;
  transition: all 0.15s;
}
.is-card.is-danger {
  border-left-color: #ef4444;
}
.is-card:hover {
  border-color: #3b82f6;
  transform: translateY(-1px);
}
.isc-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
  margin-bottom: 4px;
}
.isc-owner {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.55);
}
.isc-title {
  font-size: 13px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.9);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.isc-sub {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
  margin-top: 2px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.intrinsic-clean-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 14px;
  border-radius: 8px;
  background: rgba(16, 185, 129, 0.08);
  border: 1px solid rgba(16, 185, 129, 0.25);
  font-size: 13px;
  color: rgba(255, 255, 255, 0.85);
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
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 10px;
  margin-bottom: 12px;
}
.repo-card {
  border: 1px solid #303030;
  border-radius: 8px;
  padding: 10px 12px;
  background: rgba(255, 255, 255, 0.04);
}
.rc-head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 4px;
}
.rc-sub {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
}
</style>
