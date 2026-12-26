<script setup lang="ts">
/**
 * 测试概览 —— 角色自适应 QA/DEV/PM 行动指挥台（/testing/overview）
 *
 * 按 3 个独立轻量接口分层加载，杜绝单接口跨表慢查询：
 * - Layer 1: /tm/overview/action-queue   我的行动队列（含缺陷已修待复测 + AI 不可执行转人工接管）
 * - Layer 2: /tm/overview/delivery-radar 活跃版本质量交付雷达
 * - Layer 3: /tm/overview/insights       覆盖率缺口与测试资产健康（可折叠懒加载）
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import {
  FireOutlined,
  PlayCircleOutlined,
  ToolOutlined,
  AuditOutlined,
  ReloadOutlined,
  PlusOutlined,
  BugOutlined,
  ThunderboltOutlined,
  FileTextOutlined,
  WarningOutlined,
} from '@ant-design/icons-vue'
import { projectApi } from '@/api'
import { tmOverviewApi } from '@/api/testManagementApi'

const router = useRouter()

const STORAGE_PROJECT_KEY = 'tm_overview_project_id'
const projects = ref<Array<{ id: string; name: string }>>([])
const selectedProjectId = ref<string | undefined>(localStorage.getItem(STORAGE_PROJECT_KEY) || undefined)
const personaOverride = ref<'auto' | 'qa' | 'dev' | 'pm'>('auto')

const loadingQueue = ref(false)
const loadingRadar = ref(false)
const loadingInsights = ref(false)
const insightsExpanded = ref(false)
const insightsLoaded = ref(false)

const actionQueue = ref<any>({
  persona: 'qa',
  retest_and_manual: { total: 0, defect_fixed_count: 0, ai_unrunnable_count: 0, items: [] },
  pending_execution: { total: 0, items: [] },
  self_tests: { total: 0, items: [] },
  pending_review: { total: 0, items: [] },
  my_defects: { total: 0, items: [] },
})
const deliveryRadar = ref<any>({ cards: [], automation_summary: {} })
const insights = ref<any>({
  uncovered_requirements: { total: 0, items: [] },
  case_health: {
    total: 0,
    pending_review: 0,
    deprecated: 0,
    from_defect: 0,
    p0_p1_total: 0,
    automated_linked: 0,
    automation_rate: 0,
  },
  recent_reports: [],
})

const effectivePersona = computed<'qa' | 'dev' | 'pm'>(() => {
  if (personaOverride.value !== 'auto') return personaOverride.value
  const p = actionQueue.value?.persona
  return p === 'dev' || p === 'pm' ? p : 'qa'
})

async function fetchProjects() {
  try {
    const res: any = await projectApi.list({ limit: 200 })
    projects.value = Array.isArray(res) ? res : (res?.items || [])
  } catch {
    projects.value = []
  }
}

async function fetchActionQueue() {
  loadingQueue.value = true
  try {
    actionQueue.value = await tmOverviewApi.getActionQueue(
      selectedProjectId.value ? { project_id: selectedProjectId.value } : undefined
    )
  } catch {
    message.error('加载我的行动队列失败')
  } finally {
    loadingQueue.value = false
  }
}

async function fetchDeliveryRadar() {
  loadingRadar.value = true
  try {
    deliveryRadar.value = await tmOverviewApi.getDeliveryRadar(
      selectedProjectId.value ? { project_id: selectedProjectId.value } : undefined
    )
  } catch {
    message.error('加载活跃版本质量雷达失败')
  } finally {
    loadingRadar.value = false
  }
}

async function fetchInsights() {
  loadingInsights.value = true
  try {
    insights.value = await tmOverviewApi.getInsights(
      selectedProjectId.value ? { project_id: selectedProjectId.value } : undefined
    )
    insightsLoaded.value = true
  } catch {
    message.error('加载质量覆盖洞察失败')
  } finally {
    loadingInsights.value = false
  }
}

async function refreshAll() {
  insightsLoaded.value = false
  await Promise.all([fetchActionQueue(), fetchDeliveryRadar()])
  if (insightsExpanded.value) {
    await fetchInsights()
  }
}

function toggleInsights() {
  insightsExpanded.value = !insightsExpanded.value
  if (insightsExpanded.value && !insightsLoaded.value) {
    fetchInsights()
  }
}

watch(selectedProjectId, (val) => {
  if (val) localStorage.setItem(STORAGE_PROJECT_KEY, val)
  else localStorage.removeItem(STORAGE_PROJECT_KEY)
  refreshAll()
})

onMounted(async () => {
  await fetchProjects()
  await Promise.all([fetchActionQueue(), fetchDeliveryRadar()])
})

const healthColor: Record<string, string> = {
  green: 'success',
  yellow: 'warning',
  red: 'error',
}
const healthLabel: Record<string, string> = {
  green: '🟢 正常',
  yellow: '🟡 预警',
  red: '🔴 阻塞',
}
const platformLabel: Record<string, string> = {
  web: '🌐 Web',
  android: '🤖 Android',
  ios: '🍎 iOS',
  api: '⚡ API',
  mixed: '🧩 多端',
}
</script>

<template>
  <div class="tm-overview-page">
    <!-- 顶栏上下文与高频快捷操作 -->
    <div class="overview-topbar">
      <div class="topbar-left">
        <h2 class="page-title">测试概览 · 行动指挥台</h2>
        <a-select
          v-model:value="selectedProjectId"
          placeholder="全部可见项目"
          allow-clear
          show-search
          option-filter-prop="label"
          style="width: 210px"
          :options="projects.map((p) => ({ value: p.id, label: p.name }))"
        />
        <a-segmented
          v-model:value="personaOverride"
          size="small"
          :options="[
            { label: '自动视角', value: 'auto' },
            { label: 'QA', value: 'qa' },
            { label: 'DEV', value: 'dev' },
            { label: 'PM', value: 'pm' },
          ]"
        />
      </div>
      <div class="topbar-actions">
        <a-button @click="router.push({ path: '/cases/list', query: { quickCreate: '1' } })">
          <PlusOutlined /> 极速建用例
        </a-button>
        <a-button @click="router.push('/testing/plans')">
          <PlayCircleOutlined /> 测试计划
        </a-button>
        <a-button type="primary" @click="router.push({ path: '/cases/list', query: { reviewMode: '1' } })">
          <AuditOutlined /> 连续评审
        </a-button>
        <a-button :loading="loadingQueue || loadingRadar" @click="refreshAll">
          <ReloadOutlined />
        </a-button>
      </div>
    </div>

    <!-- PM 视角置顶雷达，QA/DEV 视角置顶行动队列 -->
    <div class="overview-sections" :class="{ 'pm-first': effectivePersona === 'pm' }">
      <!-- ==================== Layer 1：我的行动队列 ==================== -->
      <section class="section-block section-queue">
        <div class="section-head">
          <h3>
            我的行动队列
            <a-tag color="blue" style="margin-left: 8px">
              {{ effectivePersona === 'dev' ? '研发聚焦视图' : effectivePersona === 'pm' ? '管理视角' : 'QA 优先行动视图' }}
            </a-tag>
          </h3>
          <span class="section-hint">点击行动卡直达目标工作台并自动预置筛选</span>
        </div>

        <a-spin :spinning="loadingQueue">
          <!-- DEV 视角优先展示自测单 + 指派给我的未关闭缺陷 -->
          <a-row v-if="effectivePersona === 'dev'" :gutter="[14, 14]">
            <a-col :xs="24" :md="12">
              <div class="action-card warn-border" @click="router.push('/testing/self-tests')">
                <div class="card-top">
                  <span class="card-name"><ToolOutlined /> 待我填写 / 被打回的自测单</span>
                  <a-badge :count="actionQueue.self_tests.total" :show-zero="true" />
                </div>
                <div v-if="actionQueue.self_tests.items.length" class="card-list">
                  <div v-for="st in actionQueue.self_tests.items" :key="st.id" class="mini-item">
                    <span>{{ st.code }} · {{ st.name }}</span>
                    <a-tag size="small" :color="st.status === 'rejected' ? 'error' : 'processing'">{{ st.status }}</a-tag>
                  </div>
                </div>
                <div v-else class="card-empty">暂无待填写的自测单</div>
              </div>
            </a-col>
            <a-col :xs="24" :md="12">
              <div class="action-card err-border" @click="router.push('/defects')">
                <div class="card-top">
                  <span class="card-name"><BugOutlined /> 测试发现 · 指派给我的未关闭缺陷</span>
                  <a-badge :count="actionQueue.my_defects.total" :show-zero="true" />
                </div>
                <div v-if="actionQueue.my_defects.items.length" class="card-list">
                  <div
                    v-for="d in actionQueue.my_defects.items"
                    :key="d.id"
                    class="mini-item"
                    @click.stop="router.push(`/defects/${d.id}`)"
                  >
                    <span class="truncate">{{ d.defect_num }} · {{ d.title }}</span>
                    <a-tag size="small" :color="d.severity === 'P0' ? 'error' : 'warning'">{{ d.severity }}</a-tag>
                  </div>
                </div>
                <div v-else class="card-empty">暂无指派给我的未关闭缺陷</div>
              </div>
            </a-col>
          </a-row>

          <!-- QA / PM 四大行动卡 -->
          <a-row v-else :gutter="[14, 14]">
            <a-col :xs="24" :sm="12" :xl="6">
              <div class="action-card err-border" @click="router.push('/testing/plans')">
                <div class="card-top">
                  <span class="card-name"><FireOutlined /> 缺陷已修 & AI转人工待复测</span>
                  <a-badge :count="actionQueue.retest_and_manual.total" :show-zero="true" />
                </div>
                <div class="card-sub-meta">
                  缺陷已修 {{ actionQueue.retest_and_manual.defect_fixed_count }} · AI不可执行转人工
                  {{ actionQueue.retest_and_manual.ai_unrunnable_count }}
                </div>
                <div v-if="actionQueue.retest_and_manual.items.length" class="card-list">
                  <div
                    v-for="it in actionQueue.retest_and_manual.items.slice(0, 3)"
                    :key="it.suite_case_id"
                    class="mini-item"
                    @click.stop="router.push({ path: `/testing/suites/${it.suite_id}`, query: { filter: it.kind === 'unrunnable' ? 'unrunnable' : 'retest', suiteCaseId: it.suite_case_id } })"
                  >
                    <span class="truncate">{{ it.case_number || '用例' }} · {{ it.title }}</span>
                    <a-tag size="small" :color="it.kind === 'unrunnable' ? 'warning' : 'error'">
                      {{ it.kind === 'unrunnable' ? 'AI转人工' : '已修复' }}
                    </a-tag>
                  </div>
                </div>
                <div v-else class="card-empty">全部已闭环，无待复测积压</div>
              </div>
            </a-col>

            <a-col :xs="24" :sm="12" :xl="6">
              <div class="action-card pri-border" @click="router.push('/testing/plans')">
                <div class="card-top">
                  <span class="card-name"><PlayCircleOutlined /> 待我执行的用例</span>
                  <a-badge :count="actionQueue.pending_execution.total" :show-zero="true" color="#1677ff" />
                </div>
                <div class="card-sub-meta">活跃未结轮套件中指派给我或未认领</div>
                <div v-if="actionQueue.pending_execution.items.length" class="card-list">
                  <div
                    v-for="it in actionQueue.pending_execution.items.slice(0, 3)"
                    :key="it.suite_case_id"
                    class="mini-item"
                    @click.stop="router.push({ path: `/testing/suites/${it.suite_id}`, query: { filter: 'not_executed', suiteCaseId: it.suite_case_id } })"
                  >
                    <span class="truncate">{{ it.case_number }} · {{ it.title }}</span>
                    <a-tag size="small">{{ it.priority }}</a-tag>
                  </div>
                </div>
                <div v-else class="card-empty">当前没有待执行用例</div>
              </div>
            </a-col>

            <a-col :xs="24" :sm="12" :xl="6">
              <div class="action-card warn-border" @click="router.push('/testing/self-tests')">
                <div class="card-top">
                  <span class="card-name"><ToolOutlined /> 开发自测待验收</span>
                  <a-badge :count="actionQueue.self_tests.total" :show-zero="true" color="#faad14" />
                </div>
                <div class="card-sub-meta">已提测待验收 / 关联我的自测单</div>
                <div v-if="actionQueue.self_tests.items.length" class="card-list">
                  <div
                    v-for="st in actionQueue.self_tests.items.slice(0, 3)"
                    :key="st.id"
                    class="mini-item"
                    @click.stop="router.push(`/testing/self-tests/${st.id}`)"
                  >
                    <span class="truncate">{{ st.code }} · {{ st.name }}</span>
                    <a-tag size="small" color="processing">{{ st.status }}</a-tag>
                  </div>
                </div>
                <div v-else class="card-empty">暂无待验收提测单</div>
              </div>
            </a-col>

            <a-col :xs="24" :sm="12" :xl="6">
              <div
                class="action-card"
                @click="router.push({ path: '/cases/list', query: { reviewStatus: 'pending', reviewMode: '1' } })"
              >
                <div class="card-top">
                  <span class="card-name"><AuditOutlined /> 待我评审的用例</span>
                  <a-badge :count="actionQueue.pending_review.total" :show-zero="true" color="#722ed1" />
                </div>
                <div class="card-sub-meta">点击直接拉起沉浸式连续评审模式 (A/R/S)</div>
                <div v-if="actionQueue.pending_review.items.length" class="card-list">
                  <div v-for="c in actionQueue.pending_review.items.slice(0, 3)" :key="c.id" class="mini-item">
                    <span class="truncate">{{ c.case_number }} · {{ c.title }}</span>
                    <a-tag size="small">{{ c.priority }}</a-tag>
                  </div>
                </div>
                <div v-else class="card-empty">用例库已全部评审完结</div>
              </div>
            </a-col>
          </a-row>
        </a-spin>
      </section>

      <!-- ==================== Layer 2：活跃版本质量交付雷达 ==================== -->
      <section class="section-block section-radar">
        <div class="section-head">
          <h3>活跃版本质量交付雷达</h3>
          <div class="auto-pills">
            <a-tag v-if="deliveryRadar.automation_summary?.api_testing" color="cyan">
              <ThunderboltOutlined /> 近 7 天接口自动化执行：{{ deliveryRadar.automation_summary.api_testing.total ?? 0 }} 次
            </a-tag>
            <a-tag v-if="deliveryRadar.automation_summary?.ui_testing" color="purple">
              近 7 天 UI 自动化执行：{{ (deliveryRadar.automation_summary.ui_testing.ui_tasks?.total ?? 0) + (deliveryRadar.automation_summary.ui_testing.ui_comparisons?.total ?? 0) }} 次
            </a-tag>
          </div>
        </div>

        <a-spin :spinning="loadingRadar">
          <a-row v-if="deliveryRadar.cards.length" :gutter="[14, 14]">
            <a-col v-for="card in deliveryRadar.cards" :key="`${card.kind}-${card.id}`" :xs="24" :lg="12">
              <div class="radar-card">
                <div class="radar-head">
                  <div class="radar-title-wrap">
                    <a-tag>{{ card.code }}</a-tag>
                    <span class="radar-name">{{ card.name }}</span>
                    <a-tag v-if="card.platform_type" color="blue">{{ platformLabel[card.platform_type] || card.platform_type }}</a-tag>
                  </div>
                  <a-tag :color="healthColor[card.health] || 'default'">{{ healthLabel[card.health] || card.health }}</a-tag>
                </div>
                <div class="radar-meta">
                  <span>所属：{{ card.project_name }}</span>
                  <span>总用例：<b>{{ card.total }}</b></span>
                  <span>失败：<b class="err-num">{{ card.failed }}</b> / 阻塞：<b class="warn-num">{{ card.blocked }}</b></span>
                  <span>项目高危缺陷：P0 <b>{{ card.defects?.p0 ?? 0 }}</b> · P1 <b>{{ card.defects?.p1 ?? 0 }}</b></span>
                </div>
                <div class="radar-bars">
                  <div class="bar-item">
                    <span class="bar-label">执行进度 {{ card.execution_rate }}%</span>
                    <a-progress :percent="card.execution_rate" size="small" :show-info="false" />
                  </div>
                  <div class="bar-item">
                    <span class="bar-label">正式有效通过率 {{ card.pass_rate }}%</span>
                    <a-progress :percent="card.pass_rate" size="small" status="success" :show-info="false" />
                  </div>
                </div>
                <div class="radar-foot">
                  <a-space>
                    <a-button
                      size="small"
                      type="primary"
                      ghost
                      @click="router.push(card.kind === 'suite' ? `/testing/suites/${card.id}` : `/testing/plans/${card.id}`)"
                    >
                      {{ card.kind === 'suite' ? '进入执行台' : '进入计划' }}
                    </a-button>
                    <a-button size="small" @click="router.push('/testing/reports')">质量报告</a-button>
                  </a-space>
                </div>
              </div>
            </a-col>
          </a-row>
          <a-empty v-else description="当前没有进行中的测试计划或活跃测试套件">
            <a-button type="primary" @click="router.push('/testing/plans')">去创建测试套件 / 计划</a-button>
          </a-empty>
        </a-spin>
      </section>

      <!-- ==================== Layer 3：质量覆盖与测试资产健康（折叠懒加载） ==================== -->
      <section class="section-block section-insights">
        <div class="section-head clickable" @click="toggleInsights">
          <h3>质量覆盖与测试资产健康洞察（点击{{ insightsExpanded ? '收起' : '展开懒加载' }}）</h3>
          <a-button type="link" size="small">{{ insightsExpanded ? '收起' : '展开查看' }}</a-button>
        </div>

        <a-spin v-if="insightsExpanded" :spinning="loadingInsights">
          <a-row :gutter="[14, 14]">
            <a-col :xs="24" :md="8">
              <div class="insight-card">
                <div class="insight-title">
                  <span><WarningOutlined style="color: #ff4d4f" /> 0 用例“裸奔”需求</span>
                  <a-tag color="error">{{ insights.uncovered_requirements.total }} 个</a-tag>
                </div>
                <div v-if="insights.uncovered_requirements.items.length" class="card-list">
                  <div v-for="doc in insights.uncovered_requirements.items.slice(0, 5)" :key="doc.id" class="mini-item">
                    <span class="truncate">[{{ doc.code }}] {{ doc.name }}</span>
                    <a-button
                      type="link"
                      size="small"
                      @click="router.push({ path: '/testing/ai-studio', query: { tab: 'generate', docId: doc.id } })"
                    >
                      AI 补例
                    </a-button>
                  </div>
                </div>
                <div v-else class="card-empty">近期需求文档均已覆盖测试用例</div>
              </div>
            </a-col>

            <a-col :xs="24" :md="8">
              <div class="insight-card">
                <div class="insight-title">
                  <span><ThunderboltOutlined style="color: #1677ff" /> 用例库健康与自动化转化</span>
                  <a-tag color="blue">自动化率 {{ insights.case_health.automation_rate }}%</a-tag>
                </div>
                <div class="health-grid">
                  <div>总用例：<b>{{ insights.case_health.total }}</b></div>
                  <div>待评审：<b>{{ insights.case_health.pending_review }}</b></div>
                  <div>缺陷反哺：<b>{{ insights.case_health.from_defect }}</b></div>
                  <div>已废弃：<b>{{ insights.case_health.deprecated }}</b></div>
                  <div>核心 P0/P1：<b>{{ insights.case_health.p0_p1_total }}</b></div>
                  <div>已关联自动化：<b>{{ insights.case_health.automated_linked }}</b></div>
                </div>
              </div>
            </a-col>

            <a-col :xs="24" :md="8">
              <div class="insight-card">
                <div class="insight-title">
                  <span><FileTextOutlined style="color: #52c41a" /> 近期已发布质量报告</span>
                </div>
                <div v-if="insights.recent_reports.length" class="card-list">
                  <div
                    v-for="r in insights.recent_reports"
                    :key="r.id"
                    class="mini-item"
                    style="cursor: pointer"
                    @click="router.push(`/testing/reports/${r.id}`)"
                  >
                    <span class="truncate">{{ r.code }} · {{ r.title }}</span>
                    <a-tag size="small" :color="r.release_decision === 'go' ? 'success' : r.release_decision === 'no_go' ? 'error' : 'warning'">
                      {{ r.release_decision }}
                    </a-tag>
                  </div>
                </div>
                <div v-else class="card-empty">暂无已发布的质量报告，可前往「质量报告」生成</div>
              </div>
            </a-col>
          </a-row>
        </a-spin>
      </section>
    </div>
  </div>
</template>

<style scoped>
.tm-overview-page {
  padding: 16px 20px;
  flex: 1;
  min-height: 0;
  height: 100%;
  overflow-y: auto;
}
.overview-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 16px;
}
.topbar-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}
.page-title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
}
.topbar-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.overview-sections {
  display: flex;
  flex-direction: column;
  gap: 18px;
}
.overview-sections.pm-first .section-radar {
  order: -1;
}
.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
  flex-wrap: wrap;
  gap: 8px;
}
.section-head.clickable {
  cursor: pointer;
}
.section-head h3 {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}
.section-hint {
  font-size: 12px;
  opacity: 0.65;
}
.action-card,
.radar-card,
.insight-card {
  background: var(--ant-color-bg-container, rgba(255, 255, 255, 0.04));
  border: 1px solid rgba(140, 140, 140, 0.22);
  border-radius: 10px;
  padding: 14px;
  transition: border-color 0.2s ease, transform 0.15s ease;
}
.action-card {
  cursor: pointer;
  min-height: 148px;
}
.action-card:hover {
  border-color: #1677ff;
  transform: translateY(-1px);
}
.err-border {
  border-left: 3px solid #ff4d4f;
}
.pri-border {
  border-left: 3px solid #1677ff;
}
.warn-border {
  border-left: 3px solid #faad14;
}
.card-top,
.insight-title,
.radar-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.card-name,
.insight-title {
  font-weight: 600;
  font-size: 13px;
}
.card-sub-meta {
  font-size: 12px;
  opacity: 0.65;
  margin: 6px 0 8px;
}
.card-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 8px;
}
.mini-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  padding: 4px 6px;
  border-radius: 6px;
  background: rgba(140, 140, 140, 0.08);
}
.truncate {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.card-empty {
  font-size: 12px;
  opacity: 0.55;
  margin-top: 12px;
}
.radar-title-wrap {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.radar-name {
  font-weight: 600;
  font-size: 14px;
}
.radar-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 12px;
  opacity: 0.8;
  margin: 10px 0;
}
.err-num {
  color: #ff4d4f;
}
.warn-num {
  color: #faad14;
}
.radar-bars {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  margin-bottom: 10px;
}
.bar-label {
  font-size: 12px;
  opacity: 0.8;
}
.radar-foot {
  display: flex;
  justify-content: flex-end;
  padding-top: 8px;
  border-top: 1px solid rgba(140, 140, 140, 0.15);
}
.health-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  margin-top: 10px;
  font-size: 12px;
}
</style>
