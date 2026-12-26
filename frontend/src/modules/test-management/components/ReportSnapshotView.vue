<script setup lang="ts">
/**
 * 发布质量报告三视角复用渲染组件（供站内报告详情页 + 受控脱敏外链页共享）
 * - 视角 1：放行决策视角（PM / 管理层：结论卡、三端放行矩阵、质量门禁、文字结论与风险）
 * - 视角 2：研测追溯视角（QA / 研发：多轮收敛曲线、模块失败热力图、两轮 Diff、开发自测与全量缺陷表）
 * - 视角 3：脱敏外链视角（对外只读精简版）
 */
import { computed, ref } from 'vue'
import { sanitizeHtml } from '@/utils/safeHtml'

const props = withDefaults(
  defineProps<{
    report: Record<string, any>
    publicMode?: boolean
  }>(),
  {
    publicMode: false,
  }
)

const perspective = ref<'executive' | 'engineering' | 'sanitized'>(props.publicMode ? 'sanitized' : 'executive')

const snap = computed(() => props.report?.snapshot_json || {})
const overview = computed(() => snap.value?.overview || {})
const gates = computed<any[]>(() => props.report?.gate_results_json || [])
const platDecisions = computed<any[]>(() => Object.values(props.report?.platform_decisions_json || {}))
const roundsTrend = computed<any[]>(() => snap.value?.rounds_trend || [])
const heatmap = computed<any[]>(() => snap.value?.module_heatmap || [])
const defects = computed<any[]>(() => (snap.value?.defects?.defects || []))
const highDefects = computed<any[]>(() => (snap.value?.defects?.open_high_defects || []))
const selfTests = computed(() => snap.value?.self_tests || {})
const selfTestItems = computed<any[]>(() => selfTests.value?.items || [])
const roundCompare = computed(() => snap.value?.round_compare || null)
const automation = computed(() => snap.value?.automation || {})
const hasAutomation = computed(() => Object.keys(automation.value).length > 0)

const decisionMeta = computed(() => {
  const d = props.report?.release_decision
  if (d === 'go') return { cls: 'go', icon: '✅', label: '建议放行 (GO)', color: '#52c41a' }
  if (d === 'no_go') return { cls: 'nogo', icon: '🛑', label: '不建议放行 (NO-GO)', color: '#ff4d4f' }
  return { cls: 'cond', icon: '⚠️', label: '有条件放行 (CONDITIONAL GO)', color: '#faad14' }
})

function mdToSafeHtml(md: string | undefined | null): string {
  if (!md) return '<p style="opacity:0.6">暂无内容</p>'
  const escaped = String(md)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/^### (.+)$/gm, '<h4>$1</h4>')
    .replace(/^## (.+)$/gm, '<h3>$1</h3>')
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/^- (.+)$/gm, '<li>$1</li>')
    .replace(/\n/g, '<br/>')
  return sanitizeHtml(escaped)
}

const platLabels: Record<string, string> = {
  web: '🌐 Web 端',
  android: '🤖 Android 端',
  ios: '🍎 iOS 端',
  api: '⚡ API 接口',
  mixed: '🧩 多端混合',
}
</script>

<template>
  <div class="report-view">
    <div v-if="!publicMode" class="persp-bar">
      <span>阅读视角：</span>
      <a-segmented
        v-model:value="perspective"
        :options="[
          { label: '放行决策视角 (PM)', value: 'executive' },
          { label: '研测追溯视角 (QA/DEV)', value: 'engineering' },
          { label: '脱敏外链预览', value: 'sanitized' },
        ]"
      />
    </div>

    <!-- 1. 核心放行决策 Banner -->
    <div class="decision-hero" :class="decisionMeta.cls">
      <div class="dh-left">
        <div class="dh-code">
          <a-tag color="geekblue">{{ report.report_code }}</a-tag>
          <a-tag :color="report.status === 'published' ? 'green' : 'default'">
            {{ report.status === 'published' ? '已发布冻结快照' : '草稿态（实时可刷新）' }}
          </a-tag>
          <span v-if="snap.scope?.project_name">{{ snap.scope.project_name }}</span>
          <span v-if="snap.scope?.version_name">· {{ snap.scope.version_name }}</span>
        </div>
        <h2>{{ report.title }}</h2>
      </div>
      <div class="dh-badge">
        <span class="dh-icon">{{ decisionMeta.icon }}</span>
        <span class="dh-label">{{ decisionMeta.label }}</span>
      </div>
    </div>

    <!-- 2. 关键 KPI 指标带 -->
    <div class="kpi-grid">
      <div class="kpi-card">
        <span>总执行用例</span>
        <strong>{{ overview.total_cases || 0 }}</strong>
      </div>
      <div class="kpi-card">
        <span>执行完成率</span>
        <strong>{{ overview.execution_rate || 0 }}%</strong>
      </div>
      <div class="kpi-card green">
        <span>已确认通过率</span>
        <strong>{{ overview.pass_rate || 0 }}%</strong>
      </div>
      <div class="kpi-card red">
        <span>未关闭 P0 / P1</span>
        <strong>{{ overview.open_p0 || 0 }} / {{ overview.open_p1 || 0 }}</strong>
      </div>
      <div class="kpi-card">
        <span>总缺陷 / 重开率</span>
        <strong>{{ overview.total_defects || 0 }} · {{ overview.reopen_rate || 0 }}%</strong>
      </div>
      <div class="kpi-card">
        <span>自测一次通过率</span>
        <strong>{{ selfTests.first_pass_rate ?? 100 }}%</strong>
      </div>
    </div>

    <!-- 3. 三端分端放行卡片 -->
    <section v-if="platDecisions.length > 0" class="rep-section">
      <h3>📱 分端质量与放行矩阵</h3>
      <div class="plat-grid">
        <div v-for="p in platDecisions" :key="p.platform" class="plat-card">
          <div class="plat-head">
            <strong>{{ platLabels[p.platform] || p.platform }}</strong>
            <a-tag :color="p.decision === 'go' ? 'green' : p.decision === 'no_go' ? 'red' : 'orange'">
              {{ p.decision === 'go' ? '建议放行' : p.decision === 'no_go' ? '阻断' : '有条件放行' }}
            </a-tag>
          </div>
          <div class="plat-nums">
            <span>轮次 {{ p.rounds_count }}</span>
            <span>用例 {{ p.total }}</span>
            <span style="color: #52c41a">通过 {{ p.pass_rate }}%</span>
            <span style="color: #ff4d4f">失败 {{ p.failed }}</span>
          </div>
          <a-progress :percent="p.pass_rate" size="small" :stroke-color="p.pass_rate >= 95 ? '#52c41a' : '#faad14'" />
        </div>
      </div>
    </section>

    <!-- 4. 单一真源质量门禁逐项体检 -->
    <section v-if="gates.length > 0" class="rep-section">
      <h3>🛡️ 质量门禁体检表</h3>
      <div class="gate-grid">
        <div v-for="g in gates" :key="g.key" class="gate-row" :class="{ failed: !g.passed }">
          <div>
            <strong>{{ g.label }}</strong>
            <span class="gate-thresh">基线要求：{{ g.threshold }}</span>
          </div>
          <div class="gate-right">
            <span class="gate-actual">实际：<b>{{ g.actual }}</b></span>
            <a-tag :color="g.passed ? 'green' : 'red'">{{ g.passed ? '通过' : '未达标' }}</a-tag>
          </div>
        </div>
      </div>
    </section>

    <!-- 5. 结论、风险与行动建议 -->
    <div class="md-grid">
      <section class="rep-section">
        <h3>📝 发布结论</h3>
        <div class="md-body" v-html="mdToSafeHtml(report.conclusion_md)" />
      </section>
      <section class="rep-section">
        <h3>⚠️ 风险与脆弱点</h3>
        <div class="md-body" v-html="mdToSafeHtml(report.risks_md)" />
      </section>
      <section class="rep-section">
        <h3>🎯 下步收口与加固建议</h3>
        <div class="md-body" v-html="mdToSafeHtml(report.next_actions_md)" />
      </section>
    </div>

    <!-- 6. 自动化回归摘要（按已启用模块展示） -->
    <section v-if="hasAutomation" class="rep-section">
      <h3>🤖 自动化回归质量摘要（近 14 天）</h3>
      <div class="auto-pills">
        <a-tag v-if="automation.api_testing" color="blue">
          接口自动化：执行 {{ automation.api_testing.total ?? 0 }} 次 · 通过率 {{ automation.api_testing.pass_rate ?? 0 }}%
        </a-tag>
        <a-tag v-if="automation.ui_testing" color="cyan">
          UI 自动化：任务 {{ automation.ui_testing.ui_tasks?.total ?? 0 }} 次 · 视觉比对 {{ automation.ui_testing.ui_comparisons?.total ?? 0 }} 次
        </a-tag>
        <a-tag v-if="automation.specialized_testing" color="purple">
          专项测试：运行 {{ automation.specialized_testing.total ?? 0 }} 次 · 通过 {{ automation.specialized_testing.passed ?? 0 }}
        </a-tag>
      </div>
    </section>

    <!-- 7. 遗留高危缺陷 -->
    <section v-if="highDefects.length > 0" class="rep-section">
      <h3>🔥 未关闭高危缺陷（P0 / P1）</h3>
      <a-table :data-source="highDefects" row-key="defect_num" size="small" :pagination="false">
        <a-table-column title="编号" data-index="defect_num" :width="120" />
        <a-table-column title="严重程度" data-index="severity" :width="95">
          <template #default="{ text }"><a-tag color="red">{{ text }}</a-tag></template>
        </a-table-column>
        <a-table-column title="标题" data-index="title" />
        <a-table-column title="当前状态" data-index="status" :width="110" />
      </a-table>
    </section>

    <!-- 7. 研测追溯详情（工程视角或全量展示） -->
    <template v-if="perspective !== 'executive'">
      <section v-if="roundsTrend.length > 0" class="rep-section">
        <h3>📈 多轮次执行收敛趋势</h3>
        <a-table :data-source="roundsTrend" row-key="suite_id" size="small" :pagination="false">
          <a-table-column title="轮次" :width="70">
            <template #default="{ record }">R{{ record.round_no }}</template>
          </a-table-column>
          <a-table-column title="端别" data-index="platform_type" :width="95" />
          <a-table-column title="轮次名称" data-index="name" />
          <a-table-column title="执行率" :width="95">
            <template #default="{ record }">{{ record.execution_rate }}%</template>
          </a-table-column>
          <a-table-column title="已确认通过率" :width="115">
            <template #default="{ record }"><b style="color: #52c41a">{{ record.pass_rate }}%</b></template>
          </a-table-column>
          <a-table-column title="失败 / 阻塞" :width="105">
            <template #default="{ record }">{{ record.failed }} / {{ record.blocked }}</template>
          </a-table-column>
        </a-table>
      </section>

      <section v-if="heatmap.length > 0" class="rep-section">
        <h3>🗺️ 模块质量热力分布</h3>
        <div class="heatmap-grid">
          <div v-for="m in heatmap.slice(0, 16)" :key="m.module" class="hm-tile" :class="{ hot: m.failed > 0 }">
            <div class="hm-name">{{ m.module }}</div>
            <div class="hm-nums">通过率 {{ m.pass_rate }}% · 失 {{ m.failed }} / 阻 {{ m.blocked }} / 总 {{ m.total }}</div>
          </div>
        </div>
      </section>

      <section v-if="roundCompare?.base_suite" class="rep-section">
        <h3>🔄 最近两轮精准 Diff 变化（{{ roundCompare.current_suite?.name || '本轮' }} vs {{ roundCompare.base_suite?.name || '上轮' }}）</h3>
        <div class="auto-pills">
          <a-tag color="red">🔥 回归失败：{{ roundCompare.summary?.regression ?? 0 }}</a-tag>
          <a-tag color="green">✅ 已修复：{{ roundCompare.summary?.fixed ?? 0 }}</a-tag>
          <a-tag color="purple">📝 用例改版：{{ roundCompare.summary?.snapshot_changed ?? 0 }}</a-tag>
          <a-tag color="blue">➕ 新增：{{ roundCompare.summary?.new ?? 0 }}</a-tag>
          <a-tag>➖ 移除：{{ roundCompare.summary?.removed ?? 0 }}</a-tag>
          <a-tag v-if="(roundCompare.summary?.incomparable ?? 0) > 0" color="gold">⚠ 不可比：{{ roundCompare.summary.incomparable }}</a-tag>
        </div>
      </section>

      <section v-if="selfTestItems.length > 0 && perspective === 'engineering' && !publicMode" class="rep-section">
        <h3>✅ 开发自测提测门禁明细 ({{ selfTestItems.length }})</h3>
        <a-table :data-source="selfTestItems" row-key="code" size="small" :pagination="false">
          <a-table-column title="编号" data-index="code" :width="110" />
          <a-table-column title="自测单名称" data-index="name" />
          <a-table-column title="端别" data-index="platform_type" :width="90" />
          <a-table-column title="提测构建" data-index="build_ref" :width="150" />
          <a-table-column title="状态" data-index="status" :width="105" />
          <a-table-column title="打回次数" data-index="reject_count" :width="90" />
        </a-table>
      </section>

      <section v-if="defects.length > 0 && perspective === 'engineering' && !publicMode" class="rep-section">
        <h3>🐛 关联缺陷明细 ({{ defects.length }})</h3>
        <a-table :data-source="defects" row-key="defect_num" size="small" :pagination="{ pageSize: 10 }">
          <a-table-column title="编号" data-index="defect_num" :width="120" />
          <a-table-column title="级别" data-index="severity" :width="85" />
          <a-table-column title="标题" data-index="title" />
          <a-table-column title="状态" data-index="status" :width="100" />
          <a-table-column title="重开" data-index="reopen_count" :width="70" />
          <a-table-column title="提交关联" :width="140">
            <template #default="{ record }">
              <span v-if="Array.isArray(record.commit_records) && record.commit_records.length > 0">
                {{ record.commit_records.length }} 条提交
              </span>
              <span v-else style="opacity: 0.45">-</span>
            </template>
          </a-table-column>
        </a-table>
      </section>
    </template>
  </div>
</template>

<style scoped>
.report-view {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.persp-bar {
  display: flex;
  align-items: center;
  gap: 10px;
}
.decision-hero {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 14px;
  padding: 18px 20px;
  border-radius: 12px;
  border: 1px solid rgba(140, 149, 159, 0.28);
}
.decision-hero.go {
  background: linear-gradient(90deg, rgba(82, 196, 26, 0.14), rgba(82, 196, 26, 0.03));
  border-color: rgba(82, 196, 26, 0.45);
}
.decision-hero.cond {
  background: linear-gradient(90deg, rgba(250, 173, 20, 0.14), rgba(250, 173, 20, 0.03));
  border-color: rgba(250, 173, 20, 0.45);
}
.decision-hero.nogo {
  background: linear-gradient(90deg, rgba(255, 77, 79, 0.14), rgba(255, 77, 79, 0.03));
  border-color: rgba(255, 77, 79, 0.45);
}
.dh-code {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  margin-bottom: 6px;
}
.decision-hero h2 { margin: 0; font-size: 20px; }
.dh-badge {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 18px;
  font-weight: 700;
}
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 12px;
}
.kpi-card {
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid rgba(140, 149, 159, 0.24);
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.kpi-card span { font-size: 12px; opacity: 0.72; }
.kpi-card strong { font-size: 20px; }
.kpi-card.green strong { color: #52c41a; }
.kpi-card.red strong { color: #ff4d4f; }
.rep-section {
  padding: 16px;
  border-radius: 12px;
  border: 1px solid rgba(140, 149, 159, 0.22);
  background: rgba(255, 255, 255, 0.02);
}
.rep-section h3 { margin: 0 0 12px; font-size: 15.5px; }
.plat-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 12px;
}
.plat-card {
  padding: 12px;
  border-radius: 10px;
  border: 1px solid rgba(140, 149, 159, 0.22);
}
.plat-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
.plat-nums { display: flex; flex-wrap: wrap; gap: 10px; font-size: 12px; margin-bottom: 6px; }
.gate-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 10px;
}
.gate-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid rgba(82, 196, 26, 0.35);
  background: rgba(82, 196, 26, 0.05);
}
.gate-row.failed {
  border-color: rgba(255, 77, 79, 0.45);
  background: rgba(255, 77, 79, 0.06);
}
.gate-thresh { display: block; font-size: 12px; opacity: 0.7; }
.gate-right { display: flex; align-items: center; gap: 8px; }
.md-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 14px;
}
.md-body { font-size: 13.5px; line-height: 1.7; }
.heatmap-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 10px;
}
.hm-tile {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid rgba(82, 196, 26, 0.3);
  background: rgba(82, 196, 26, 0.05);
}
.hm-tile.hot {
  border-color: rgba(255, 77, 79, 0.45);
  background: rgba(255, 77, 79, 0.08);
}
.hm-name { font-weight: 600; margin-bottom: 4px; }
.hm-nums { font-size: 12px; opacity: 0.78; }
.auto-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
</style>
