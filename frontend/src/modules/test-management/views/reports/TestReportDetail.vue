<script setup lang="ts">
/**
 * 发布质量报告详情页（/testing/reports/:id）
 * - 草稿态：重刷四维快照、AI 质量官 4 段分析、编辑放行结论/风险/建议、正式发布并冻结
 * - 发布态：不可变审计快照 + 开启/吊销受控脱敏外链（7d/30d/永久 + 口令保护）+ Markdown 导出 / 打印 PDF
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  ArrowLeftOutlined,
  ReloadOutlined,
  RobotOutlined,
  RocketOutlined,
  ShareAltOutlined,
  EditOutlined,
  DownloadOutlined,
  PrinterOutlined,
  CopyOutlined,
} from '@ant-design/icons-vue'
import { userApi } from '@/api'
import { tmReportApi, type TestReportRecord } from '@/api/testManagementApi'
import ReportSnapshotView from '@/modules/test-management/components/ReportSnapshotView.vue'

const route = useRoute()
const router = useRouter()

const reportId = computed(() => String(route.params.id || ''))
const loading = ref(false)
const report = ref<TestReportRecord | null>(null)
const users = ref<any[]>([])

const refreshing = ref(false)
const analyzing = ref(false)

// 草稿文字编辑抽屉
const editOpen = ref(false)
const savingEdit = ref(false)
const editForm = reactive({
  title: '',
  release_decision: 'conditional_go',
  conclusion_md: '',
  risks_md: '',
  next_actions_md: '',
})

// 正式发布弹窗
const publishOpen = ref(false)
const publishing = ref(false)
const notifyUserIds = ref<string[]>([])

// 受控外链分享弹窗
const shareOpen = ref(false)
const sharing = ref(false)
const shareForm = reactive({
  expires_in: '7d' as '7d' | '30d' | 'never',
  passcode: '',
})

const isPublished = computed(() => report.value?.status === 'published')

const fullShareUrl = computed(() => {
  const path = report.value?.share?.share_url
  if (!path) return ''
  return `${window.location.origin}${path}`
})

async function fetchDetail() {
  if (!reportId.value) return
  loading.value = true
  try {
    report.value = await tmReportApi.get(reportId.value)
  } catch {
    message.error('加载测试报告详情失败')
  } finally {
    loading.value = false
  }
}

async function handleRefreshSnapshot() {
  refreshing.value = true
  try {
    report.value = await tmReportApi.refresh(reportId.value)
    message.success('已按最新轮次与缺陷数据刷新快照')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '刷新快照失败')
  } finally {
    refreshing.value = false
  }
}

async function handleAIAnalyze() {
  analyzing.value = true
  try {
    const res = await tmReportApi.aiAnalyze(reportId.value, { overwrite_draft_md: !isPublished.value })
    message.success(
      `AI 质量官分析完成${res.model_name ? ` (${res.model_name})` : ''}：${res.executive_one_liner || '已写入报告结论'}`
    )
    await fetchDetail()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || 'AI 分析失败')
  } finally {
    analyzing.value = false
  }
}

function openEditDrawer() {
  if (!report.value) return
  editForm.title = report.value.title
  editForm.release_decision = report.value.release_decision
  editForm.conclusion_md = report.value.conclusion_md || ''
  editForm.risks_md = report.value.risks_md || ''
  editForm.next_actions_md = report.value.next_actions_md || ''
  editOpen.value = true
}

async function handleSaveEdit() {
  savingEdit.value = true
  try {
    report.value = await tmReportApi.update(reportId.value, { ...editForm })
    message.success('报告内容已保存')
    editOpen.value = false
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存失败')
  } finally {
    savingEdit.value = false
  }
}

async function openPublishModal() {
  if (!users.value.length) {
    const uRes: any = await userApi.list().catch(() => [])
    users.value = Array.isArray(uRes) ? uRes : (uRes?.items || [])
  }
  notifyUserIds.value = []
  publishOpen.value = true
}

async function handlePublish() {
  publishing.value = true
  try {
    report.value = await tmReportApi.publish(reportId.value, {
      notify_user_ids: notifyUserIds.value,
    })
    message.success('报告已正式发布并冻结快照！')
    publishOpen.value = false
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '发布失败')
  } finally {
    publishing.value = false
  }
}

async function handleCreateShare() {
  sharing.value = true
  try {
    await tmReportApi.createShare(reportId.value, {
      expires_in: shareForm.expires_in,
      passcode: shareForm.passcode.trim() || undefined,
    })
    message.success('已生成受控脱敏外链')
    shareForm.passcode = ''
    await fetchDetail()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '开启外链失败')
  } finally {
    sharing.value = false
  }
}

function handleRevokeShare() {
  Modal.confirm({
    title: '立即吊销该外部分享链接？',
    content: '吊销后，外部人员将无法再通过原链接访问本报告。',
    okType: 'danger',
    onOk: async () => {
      await tmReportApi.revokeShare(reportId.value)
      message.success('外链已立即吊销')
      await fetchDetail()
    },
  })
}

async function copyShareUrl() {
  if (!fullShareUrl.value) return
  try {
    await navigator.clipboard.writeText(fullShareUrl.value)
    message.success('已复制分享链接')
  } catch {
    message.info(fullShareUrl.value)
  }
}

function exportMarkdown() {
  if (!report.value) return
  const r = report.value
  const ov = r.snapshot_json?.overview || {}
  const lines = [
    `# [${r.report_code}] ${r.title}`,
    '',
    `- **状态**：${r.status === 'published' ? '已发布冻结' : '草稿'}`,
    `- **放行建议**：${r.release_decision}`,
    `- **核心指标**：用例 ${ov.total_cases || 0} 条 / 执行率 ${ov.execution_rate || 0}% / 通过率 ${ov.pass_rate || 0}% / 未关闭 P0: ${ov.open_p0 || 0}, P1: ${ov.open_p1 || 0}`,
    '',
    '## 一、发布结论',
    r.conclusion_md || '暂无',
    '',
    '## 二、风险与脆弱模块',
    r.risks_md || '暂无',
    '',
    '## 三、下步收口与改进建议',
    r.next_actions_md || '暂无',
  ]
  const blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${r.report_code}-${r.title}.md`
  a.click()
  URL.revokeObjectURL(url)
}

function printPdf() {
  window.print()
}

watch(reportId, () => fetchDetail())

onMounted(fetchDetail)
</script>

<template>
  <div class="report-detail-page">
    <div class="topbar no-print">
      <a-button type="text" @click="router.push('/testing/reports')">
        <ArrowLeftOutlined /> 返回报告列表
      </a-button>

      <div v-if="report" class="actions">
        <a-button v-if="!isPublished" :loading="refreshing" @click="handleRefreshSnapshot">
          <ReloadOutlined /> 刷新快照
        </a-button>
        <a-button v-if="!isPublished" :loading="analyzing" @click="handleAIAnalyze">
          <RobotOutlined /> AI 质量官分析
        </a-button>
        <a-button v-if="!isPublished" @click="openEditDrawer">
          <EditOutlined /> 编辑结论
        </a-button>
        <a-button v-if="!isPublished" type="primary" @click="openPublishModal">
          <RocketOutlined /> 正式发布并冻结
        </a-button>
        <a-button v-if="isPublished" type="primary" ghost @click="shareOpen = true">
          <ShareAltOutlined /> 受控外链分享
        </a-button>
        <a-button @click="exportMarkdown"><DownloadOutlined /> 导出 MD</a-button>
        <a-button @click="printPdf"><PrinterOutlined /> 打印 / PDF</a-button>
      </div>
    </div>

    <a-spin :spinning="loading">
      <ReportSnapshotView v-if="report" :report="report" />
    </a-spin>

    <!-- 编辑结论抽屉 -->
    <a-drawer v-model:open="editOpen" title="编辑报告放行结论与风险建议" width="640px">
      <a-form layout="vertical">
        <a-form-item label="报告标题"><a-input v-model:value="editForm.title" /></a-form-item>
        <a-form-item label="综合放行决定">
          <a-radio-group v-model:value="editForm.release_decision" button-style="solid">
            <a-radio-button value="go">✅ 建议放行</a-radio-button>
            <a-radio-button value="conditional_go">⚠️ 有条件放行</a-radio-button>
            <a-radio-button value="no_go">🛑 不建议放行</a-radio-button>
          </a-radio-group>
        </a-form-item>
        <a-form-item label="发布结论 (Markdown)">
          <a-textarea v-model:value="editForm.conclusion_md" :rows="5" />
        </a-form-item>
        <a-form-item label="风险与脆弱点 (Markdown)">
          <a-textarea v-model:value="editForm.risks_md" :rows="5" />
        </a-form-item>
        <a-form-item label="下步收口与加固建议 (Markdown)">
          <a-textarea v-model:value="editForm.next_actions_md" :rows="5" />
        </a-form-item>
        <a-button type="primary" block :loading="savingEdit" @click="handleSaveEdit">保存草稿</a-button>
      </a-form>
    </a-drawer>

    <!-- 正式发布弹窗 -->
    <a-modal
      v-model:open="publishOpen"
      title="正式发布并冻结发布质量报告"
      :confirm-loading="publishing"
      ok-text="确认发布冻结"
      @ok="handlePublish"
    >
      <a-alert
        type="info"
        show-icon
        style="margin-bottom: 12px"
        message="发布前将最后抓取一次实时四维数据并永久冻结为不可篡改的审计快照；发布后方可开启受控脱敏外链。"
      />
      <a-form layout="vertical">
        <a-form-item label="同时推送站内/飞书通知给以下成员（可选）">
          <a-select v-model:value="notifyUserIds" mode="multiple" show-search option-filter-prop="label" placeholder="选择需要知会的研发/产品/负责人">
            <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
              {{ u.full_name || u.username }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 受控脱敏外链分享弹窗 -->
    <a-modal v-model:open="shareOpen" title="受控脱敏外链分享" :footer="null" width="560px">
      <a-alert
        type="success"
        show-icon
        style="margin-bottom: 14px"
        message="外链采用严格白名单脱敏输出（隐藏内部人员邮箱、内网主机地址与代码提交明细），仅限只读浏览。"
      />

      <div v-if="report?.share?.enabled" class="share-active-box">
        <div class="share-url-row">
          <a-input :value="fullShareUrl" readonly />
          <a-button type="primary" @click="copyShareUrl"><CopyOutlined /> 复制</a-button>
        </div>
        <div class="share-meta">
          <span>到期时间：{{ report.share.expires_at ? report.share.expires_at.slice(0, 19).replace('T', ' ') : '永不过期' }}</span>
          <a-tag :color="report.share.has_passcode ? 'purple' : 'default'">
            {{ report.share.has_passcode ? '🔒 已设口令保护' : '无口令直达' }}
          </a-tag>
        </div>
        <a-button danger size="small" style="margin-top: 10px" @click="handleRevokeShare">立即吊销外链</a-button>
      </div>

      <a-divider>{{ report?.share?.enabled ? '重新签发新外链（将使旧链接失效）' : '开启外部分享链接' }}</a-divider>
      <a-form layout="vertical">
        <a-form-item label="有效期">
          <a-radio-group v-model:value="shareForm.expires_in">
            <a-radio value="7d">7 天（推荐）</a-radio>
            <a-radio value="30d">30 天</a-radio>
            <a-radio value="never">长期有效</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item label="访问口令（可选，错误 5 次自动锁定 15 分钟）">
          <a-input-password v-model:value="shareForm.passcode" placeholder="留空表示免口令访问" />
        </a-form-item>
        <a-button type="primary" block :loading="sharing" @click="handleCreateShare">
          {{ report?.share?.enabled ? '重置并生成新链接' : '生成外链' }}
        </a-button>
      </a-form>
    </a-modal>
  </div>
</template>

<style scoped>
.report-detail-page {
  flex: 1;
  min-height: 0;
  height: 100%;
  overflow-y: auto;
  padding: 20px 24px;
}
.topbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 14px;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.share-active-box {
  padding: 12px;
  border-radius: 8px;
  background: rgba(22, 119, 255, 0.08);
  border: 1px solid rgba(22, 119, 255, 0.3);
}
.share-url-row {
  display: flex;
  gap: 8px;
}
.share-meta {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 8px;
  font-size: 12.5px;
}
@media print {
  .no-print {
    display: none !important;
  }
}
</style>

<style>
@media print {
  html,
  body,
  #app,
  .ant-layout,
  .ant-layout-content,
  .content,
  .report-detail-page {
    height: auto !important;
    min-height: 0 !important;
    max-height: none !important;
    overflow: visible !important;
    background: #ffffff !important;
    color: #111111 !important;
  }
  .ant-layout-sider,
  .ant-layout-header,
  .no-print,
  .persp-bar {
    display: none !important;
  }
  .report-detail-page {
    padding: 0 !important;
  }
}
</style>
