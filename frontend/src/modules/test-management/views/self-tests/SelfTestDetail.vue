<script setup lang="ts">
/**
 * 开发自测单详情与协同打勾验收页（/testing/self-tests/:id）
 * - 三端交付物编辑区（Web / Android / iOS / API）
 * - 逐项打勾（Pass / Fail / NA + 备注 + Ctrl+V 截图证据），自动将 pending 推进为 in_progress
 * - 开发提交提测 -> QA 一键验收通过（可选同时自动创建对应平台测试轮次并继承交付物与用例）或打回整改
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  ArrowLeftOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  PlusOutlined,
  ReloadOutlined,
  SendOutlined,
  ThunderboltOutlined,
  PlayCircleOutlined,
  PaperClipOutlined,
  DeleteOutlined,
} from '@ant-design/icons-vue'
import { tmEvidenceApi, tmSelfTestApi, type SelfTestItemRow, type SelfTestRecord } from '@/api/testManagementApi'
import { useUserStore } from '@/stores/user'
import CasePickerModal from '@/modules/test-management/components/CasePickerModal.vue'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

const fromProjectId = computed(() => (route.query.from_project ? String(route.query.from_project) : ''))
function handleBack() {
  if (fromProjectId.value) {
    const tab = route.query.tab ? String(route.query.tab) : 'plan'
    router.push({ path: `/management/projects/${fromProjectId.value}`, query: { tab } })
  } else {
    router.push('/testing/self-tests')
  }
}

const selfTestId = computed(() => String(route.params.id || ''))
const loading = ref(false)
const detail = ref<SelfTestRecord | null>(null)
const savingArtifact = ref(false)
const savedRemarks = reactive<Record<string, string>>({})

// 交付物表单
const artifactForm = reactive({
  build_ref: '',
  url: '',
  branch: '',
  package_name: '',
  bundle_id: '',
  app_version: '',
  submit_note: '',
})

// 追加项弹窗
const pickerOpen = ref(false)
const manualModalOpen = ref(false)
const manualForm = reactive({ title: '', steps: '', expected: '', priority: 'P1' })
const aiModalOpen = ref(false)
const aiText = ref('')
const aiLoading = ref(false)

// 提测 / 验收 / 打回弹窗
const submitModalOpen = ref(false)
const allowPartialSubmit = ref(false)
const submitting = ref(false)

const acceptModalOpen = ref(false)
const acceptCreateSuite = ref(true)
const acceptSuiteName = ref('')
const accepting = ref(false)

const rejectModalOpen = ref(false)
const rejectReason = ref('')
const rejecting = ref(false)

const isLocked = computed(() => detail.value?.status === 'accepted' || detail.value?.status === 'abandoned')
const isSubmitted = computed(() => detail.value?.status === 'submitted')
const canEditItems = computed(() => !isLocked.value && !isSubmitted.value)
const canReview = computed(
  () =>
    Boolean(userStore.userInfo?.is_superuser) ||
    userStore.hasPermission('case:self_test:review') ||
    userStore.hasPermission('case:suite:edit')
)

const statusMeta: Record<string, { color: string; label: string }> = {
  pending: { color: 'default', label: '待自测' },
  in_progress: { color: 'processing', label: '自测中' },
  submitted: { color: 'gold', label: '已提测待验收' },
  accepted: { color: 'success', label: '已验收通过' },
  rejected: { color: 'error', label: '已打回整改' },
  abandoned: { color: 'default', label: '已废弃' },
}

async function fetchDetail(syncArtifact = true) {
  if (!selfTestId.value) return
  loading.value = true
  try {
    const res = await tmSelfTestApi.get(selfTestId.value)
    detail.value = res
    for (const it of res.items || []) {
      savedRemarks[it.id] = it.remarks || ''
    }
    if (syncArtifact) {
      const art = res.delivery_artifact_json || {}
      artifactForm.build_ref = res.build_ref || art.build_ref || ''
      artifactForm.url = art.url || ''
      artifactForm.branch = art.branch || ''
      artifactForm.package_name = art.package_name || ''
      artifactForm.bundle_id = art.bundle_id || ''
      artifactForm.app_version = art.app_version || ''
      artifactForm.submit_note = res.submit_note || ''
    }
  } catch {
    message.error('加载自测单详情失败')
  } finally {
    loading.value = false
  }
}

function buildArtifactPayload() {
  const obj: Record<string, any> = {}
  if (artifactForm.url.trim()) obj.url = artifactForm.url.trim()
  if (artifactForm.branch.trim()) obj.branch = artifactForm.branch.trim()
  if (artifactForm.package_name.trim()) obj.package_name = artifactForm.package_name.trim()
  if (artifactForm.bundle_id.trim()) obj.bundle_id = artifactForm.bundle_id.trim()
  if (artifactForm.app_version.trim()) obj.app_version = artifactForm.app_version.trim()
  if (artifactForm.build_ref.trim()) obj.build_ref = artifactForm.build_ref.trim()
  return obj
}

async function saveDeliveryArtifact() {
  savingArtifact.value = true
  try {
    await tmSelfTestApi.update(selfTestId.value, {
      build_ref: artifactForm.build_ref.trim() || null,
      delivery_artifact_json: buildArtifactPayload(),
      submit_note: artifactForm.submit_note,
    })
    message.success('提测交付物已保存')
    fetchDetail()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存失败')
  } finally {
    savingArtifact.value = false
  }
}

async function updateItemResult(item: SelfTestItemRow, result: 'pass' | 'fail' | 'na' | 'untested') {
  if (!canEditItems.value) return
  try {
    const res = await tmSelfTestApi.updateItem(selfTestId.value, item.id, {
      result,
      remarks: item.remarks || '',
      attachments: item.attachments || [],
    })
    item.result = res.item.result
    savedRemarks[item.id] = item.remarks || ''
    if (detail.value) {
      detail.value.status = res.self_test_status as any
    }
    fetchDetail(false)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新自测项失败')
  }
}

async function saveItemRemarks(item: SelfTestItemRow) {
  if (!canEditItems.value) return
  const next = item.remarks || ''
  if (next === (savedRemarks[item.id] ?? '')) return
  try {
    await tmSelfTestApi.updateItem(selfTestId.value, item.id, {
      remarks: next,
      attachments: item.attachments || [],
    })
    savedRemarks[item.id] = next
    message.success('已保存备注')
  } catch {
    message.error('保存备注失败')
  }
}

async function handlePasteItemImage(e: ClipboardEvent, item: SelfTestItemRow) {
  if (!canEditItems.value) return
  const clip = e.clipboardData?.items
  if (!clip) return
  for (const ci of Array.from(clip)) {
    if (ci.type.startsWith('image/')) {
      const f = ci.getAsFile()
      if (!f) continue
      try {
        const up = await tmEvidenceApi.upload(f)
        if (up?.url) {
          item.attachments = [...(item.attachments || []), up.url]
          await tmSelfTestApi.updateItem(selfTestId.value, item.id, { attachments: item.attachments })
          message.success('自测截图已上传')
        }
      } catch {
        message.error('上传截图失败')
      }
    }
  }
}

async function handlePickedCases(payload: { mode: 'cases' | 'case_set'; caseIds: string[]; caseSetId?: string }) {
  try {
    const res = await tmSelfTestApi.addItems(selfTestId.value, {
      case_ids: payload.mode === 'cases' ? payload.caseIds : [],
      case_set_id: payload.mode === 'case_set' ? payload.caseSetId : null,
    })
    message.success(`已追加 ${res.added_count} 条检查项`)
    fetchDetail()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '追加失败')
  }
}

async function handleAddManual() {
  if (!manualForm.title.trim()) return
  try {
    await tmSelfTestApi.addItems(selfTestId.value, {
      manual_items: [{ ...manualForm, title: manualForm.title.trim() }],
    })
    manualForm.title = ''
    manualForm.steps = ''
    manualForm.expected = ''
    manualModalOpen.value = false
    message.success('已添加手工检查项')
    fetchDetail()
  } catch {
    message.error('添加失败')
  }
}

async function handleAIAddItems() {
  if (!aiText.value.trim()) {
    message.warning('请输入需求或代码改动描述')
    return
  }
  aiLoading.value = true
  try {
    const gen = await tmSelfTestApi.aiGenerateChecklist({
      requirement_text: aiText.value.trim(),
      platform_type: detail.value?.platform_type || 'web',
      count: 10,
    })
    if (gen.items?.length) {
      await tmSelfTestApi.addItems(selfTestId.value, { manual_items: gen.items })
      message.success(`AI 已生成并追加 ${gen.items.length} 条自测项`)
      aiModalOpen.value = false
      aiText.value = ''
      fetchDetail()
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || 'AI 生成失败')
  } finally {
    aiLoading.value = false
  }
}

function handleDeleteItem(itemId: string) {
  Modal.confirm({
    title: '确认移除该自测检查项？',
    okText: '确认移除',
    okType: 'danger',
    cancelText: '取消',
    onOk: async () => {
      try {
        await tmSelfTestApi.deleteItem(selfTestId.value, itemId)
        message.success('已移除')
        fetchDetail(false)
      } catch (e: any) {
        message.error(e?.response?.data?.detail || '移除检查项失败')
      }
    },
  })
}

async function handleSubmitSelfTest() {
  submitting.value = true
  try {
    await tmSelfTestApi.submit(selfTestId.value, {
      build_ref: artifactForm.build_ref.trim() || undefined,
      delivery_artifact_json: buildArtifactPayload(),
      submit_note: artifactForm.submit_note,
      allow_partial: allowPartialSubmit.value,
    })
    message.success('已提交提测，并通知测试负责人验收')
    submitModalOpen.value = false
    fetchDetail()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '提交提测失败')
  } finally {
    submitting.value = false
  }
}

async function handleAccept() {
  accepting.value = true
  try {
    const res = await tmSelfTestApi.accept(selfTestId.value, {
      create_suite: acceptCreateSuite.value,
      suite_name: acceptSuiteName.value.trim() || undefined,
    })
    message.success(res.created_suite_id ? '验收通过，并已自动创建测试轮次！' : '验收通过！')
    acceptModalOpen.value = false
    if (res.created_suite_id) {
      router.push(`/testing/suites/${res.created_suite_id}`)
    } else {
      fetchDetail()
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '验收失败')
  } finally {
    accepting.value = false
  }
}

async function handleReject() {
  if (!rejectReason.value.trim()) {
    message.warning('请填写清晰的打回原因')
    return
  }
  rejecting.value = true
  try {
    await tmSelfTestApi.reject(selfTestId.value, { reject_reason: rejectReason.value.trim() })
    message.success('已打回该提测单，并通知开发整改')
    rejectModalOpen.value = false
    rejectReason.value = ''
    fetchDetail()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '打回失败')
  } finally {
    rejecting.value = false
  }
}

watch(selfTestId, () => fetchDetail(true))

onMounted(() => fetchDetail(true))
</script>

<template>
  <div class="st-detail-page">
    <a-spin :spinning="loading">
      <template v-if="detail">
        <div class="detail-head">
          <div>
            <a-button type="text" @click="handleBack">
              <ArrowLeftOutlined /> {{ fromProjectId ? '返回项目工作台' : '返回开发自测列表' }}
            </a-button>
            <div class="title-row">
              <a-tag color="purple">{{ detail.self_test_code }}</a-tag>
              <a-tag color="blue">{{ detail.platform_type }}</a-tag>
              <h2>{{ detail.name }}</h2>
              <a-badge :status="(statusMeta[detail.status]?.color || 'default') as any" :text="statusMeta[detail.status]?.label || detail.status" />
              <a-tag v-if="detail.reject_count > 0" color="red">历史打回 {{ detail.reject_count }} 次</a-tag>
            </div>
          </div>

          <div class="head-actions">
            <a-button @click="fetchDetail(true)"><ReloadOutlined /></a-button>
            <a-button v-if="detail.suite_id" type="primary" ghost @click="router.push(`/testing/suites/${detail.suite_id}`)">
              <PlayCircleOutlined /> 进入已生成的测试轮次
            </a-button>
            <a-button v-if="canEditItems" type="primary" @click="submitModalOpen = true">
              <SendOutlined /> 开发提交提测
            </a-button>
            <a-button v-if="!isLocked && canReview" style="border-color: #52c41a; color: #52c41a" @click="acceptModalOpen = true">
              <CheckCircleOutlined /> QA 验收通过
            </a-button>
            <a-button v-if="!isLocked && canReview" danger @click="rejectModalOpen = true">
              <CloseCircleOutlined /> 打回整改
            </a-button>
          </div>
        </div>

        <a-alert
          v-if="detail.status === 'rejected' && detail.reject_reason"
          type="error"
          show-icon
          style="margin-top: 12px"
          :message="`上次打回原因：${detail.reject_reason}`"
        />

        <!-- 三端交付物区 -->
        <section class="card-box">
          <div class="card-head">
            <h3>📦 提测交付物信息（{{ detail.platform_type.toUpperCase() }}）</h3>
            <a-button v-if="!isLocked" size="small" :loading="savingArtifact" @click="saveDeliveryArtifact">保存交付物</a-button>
          </div>
          <div class="artifact-grid">
            <a-input v-model:value="artifactForm.build_ref" :disabled="isLocked" addon-before="分支 / 构建号" placeholder="release/v2.6 #128" />
            <a-input v-model:value="artifactForm.url" :disabled="isLocked" :addon-before="detail.platform_type === 'android' ? 'APK 地址' : detail.platform_type === 'ios' ? 'IPA/TF 地址' : '环境 URL'" placeholder="https://..." />
            <a-input v-if="detail.platform_type === 'android'" v-model:value="artifactForm.package_name" :disabled="isLocked" addon-before="Android 包名" placeholder="com.demo.app" />
            <a-input v-if="detail.platform_type === 'ios'" v-model:value="artifactForm.bundle_id" :disabled="isLocked" addon-before="Bundle ID" placeholder="com.demo.ios" />
            <a-input v-model:value="artifactForm.app_version" :disabled="isLocked" addon-before="版本号" placeholder="v2.6.0" />
          </div>
          <a-textarea
            v-model:value="artifactForm.submit_note"
            :disabled="isLocked"
            :rows="2"
            style="margin-top: 10px"
            placeholder="提测说明（改动点、影响范围、联调注意事项、测试账号等）"
          />
        </section>

        <!-- 检查项清单 -->
        <section class="card-box">
          <div class="card-head">
            <div>
              <h3>✅ 冒烟自测清单（完成率 {{ detail.statistics.completion_rate }}% · 通过 {{ detail.statistics.passed }} / 失败 {{ detail.statistics.failed }} / 共 {{ detail.statistics.total }}）</h3>
            </div>
            <div v-if="canEditItems" class="item-tools">
              <a-button size="small" @click="pickerOpen = true"><PlusOutlined /> 从用例库选入</a-button>
              <a-button size="small" @click="aiModalOpen = true"><ThunderboltOutlined /> AI 生成清单</a-button>
              <a-button size="small" @click="manualModalOpen = true"><PlusOutlined /> 手工新增</a-button>
            </div>
          </div>

          <a-empty v-if="!(detail.items || []).length" description="暂无检查项，请从用例库选入或让 AI 一键生成" />
          <div v-else class="items-list">
            <div
              v-for="(it, idx) in detail.items"
              :key="it.id"
              class="check-row"
              :class="`res-${it.result}`"
              @paste="(e) => handlePasteItemImage(e, it)"
            >
              <div class="cr-left">
                <div class="cr-title-line">
                  <span class="cr-idx">#{{ idx + 1 }}</span>
                  <a-tag :color="it.snap_priority === 'P0' ? 'red' : 'blue'">{{ it.snap_priority || 'P1' }}</a-tag>
                  <strong>{{ it.snap_title }}</strong>
                </div>
                <div v-if="it.snap_steps" class="cr-sub">步骤：{{ it.snap_steps }}</div>
                <div v-if="it.snap_expected" class="cr-sub">预期：{{ it.snap_expected }}</div>
                <div class="cr-remarks">
                  <a-input
                    v-model:value="it.remarks"
                    size="small"
                    :disabled="!canEditItems"
                    placeholder="自测备注（可 Ctrl+V 直接粘贴截图证据）..."
                    @blur="saveItemRemarks(it)"
                  />
                </div>
                <div v-if="(it.attachments || []).length > 0" class="att-row">
                  <a v-for="(u, i) in it.attachments" :key="i" :href="u" target="_blank" rel="noopener noreferrer" class="att-link">
                    <PaperClipOutlined /> 截图证据 {{ i + 1 }}
                  </a>
                </div>
              </div>

              <div class="cr-actions">
                <a-button
                  size="small"
                  :type="it.result === 'pass' ? 'primary' : 'default'"
                  :disabled="!canEditItems"
                  @click="updateItemResult(it, 'pass')"
                >
                  通过
                </a-button>
                <a-button
                  size="small"
                  danger
                  :type="it.result === 'fail' ? 'primary' : 'default'"
                  :disabled="!canEditItems"
                  @click="updateItemResult(it, 'fail')"
                >
                  失败
                </a-button>
                <a-button
                  size="small"
                  :type="it.result === 'na' ? 'primary' : 'default'"
                  :disabled="!canEditItems"
                  @click="updateItemResult(it, 'na')"
                >
                  不涉及
                </a-button>
                <a-button v-if="canEditItems" size="small" type="text" danger @click="handleDeleteItem(it.id)">
                  <DeleteOutlined />
                </a-button>
              </div>
            </div>
          </div>
        </section>
      </template>
    </a-spin>

    <!-- 手工新增项 -->
    <a-modal v-model:open="manualModalOpen" title="手工添加自测项" @ok="handleAddManual">
      <a-form layout="vertical">
        <a-form-item label="检查项标题" required><a-input v-model:value="manualForm.title" /></a-form-item>
        <a-form-item label="操作步骤"><a-textarea v-model:value="manualForm.steps" :rows="2" /></a-form-item>
        <a-form-item label="预期结果"><a-textarea v-model:value="manualForm.expected" :rows="2" /></a-form-item>
        <a-form-item label="优先级">
          <a-select v-model:value="manualForm.priority">
            <a-select-option value="P0">P0</a-select-option>
            <a-select-option value="P1">P1</a-select-option>
            <a-select-option value="P2">P2</a-select-option>
          </a-select>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- AI 追加冒烟清单 -->
    <a-modal v-model:open="aiModalOpen" title="AI 生成并追加冒烟自测清单" :confirm-loading="aiLoading" @ok="handleAIAddItems">
      <a-textarea v-model:value="aiText" :rows="5" placeholder="粘贴本次需求要点、接口改动或 MR 变更摘要..." />
    </a-modal>

    <!-- 提交提测弹窗 -->
    <a-modal v-model:open="submitModalOpen" title="确认提交提测" :confirm-loading="submitting" ok-text="正式提测" @ok="handleSubmitSelfTest">
      <p>提交后将立即通知测试负责人进行提测验收。</p>
      <a-checkbox v-model:checked="allowPartialSubmit">允许在尚有未勾选自测项的情况下带说明提测</a-checkbox>
    </a-modal>

    <!-- QA 验收通过弹窗 -->
    <a-modal v-model:open="acceptModalOpen" title="QA 验收通过" :confirm-loading="accepting" ok-text="确认验收通过" @ok="handleAccept">
      <a-form layout="vertical">
        <a-form-item>
          <a-checkbox v-model:checked="acceptCreateSuite">
            <strong>同时自动创建对应平台测试轮次（完整继承提测交付物与本清单用例）</strong>
          </a-checkbox>
        </a-form-item>
        <a-form-item v-if="acceptCreateSuite" label="新建测试轮次名称（留空自动生成）">
          <a-input v-model:value="acceptSuiteName" placeholder="例如：v2.6 首轮冒烟验证" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 打回弹窗 -->
    <a-modal v-model:open="rejectModalOpen" title="打回提测单" :confirm-loading="rejecting" ok-text="确认打回" ok-type="danger" @ok="handleReject">
      <a-textarea v-model:value="rejectReason" :rows="4" placeholder="请说明打回原因（如主流程崩溃、缺少交付物、核心自测未通过等）..." />
    </a-modal>

    <CasePickerModal
      v-model:open="pickerOpen"
      :project-id="detail?.project_id"
      :target-platform="detail?.platform_type || 'web'"
      title="从用例库 / 回归集追加自测检查项"
      @confirm="handlePickedCases"
    />
  </div>
</template>

<style scoped>
.st-detail-page {
  flex: 1;
  min-height: 0;
  height: 100%;
  overflow-y: auto;
  padding: 20px 24px;
}
.detail-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  flex-wrap: wrap;
  gap: 12px;
}
.title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 6px;
}
.title-row h2 { margin: 0; font-size: 20px; }
.head-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.card-box {
  margin-top: 16px;
  padding: 16px;
  border-radius: 12px;
  border: 1px solid rgba(140, 149, 159, 0.25);
  background: rgba(255, 255, 255, 0.02);
}
.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 12px;
}
.card-head h3 { margin: 0; font-size: 15.5px; }
.artifact-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 10px;
}
.item-tools { display: flex; gap: 8px; flex-wrap: wrap; }
.items-list { display: flex; flex-direction: column; gap: 10px; }
.check-row {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 14px;
  padding: 12px;
  border-radius: 10px;
  border: 1px solid rgba(140, 149, 159, 0.22);
}
.check-row.res-pass { border-left: 4px solid #52c41a; }
.check-row.res-fail { border-left: 4px solid #ff4d4f; background: rgba(255, 77, 79, 0.05); }
.check-row.res-na { opacity: 0.72; }
.cr-left { flex: 1; min-width: 0; }
.cr-title-line { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
.cr-idx { opacity: 0.6; font-weight: 600; }
.cr-sub { font-size: 12.5px; opacity: 0.75; margin-bottom: 2px; }
.cr-remarks { margin-top: 8px; }
.att-row { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 6px; font-size: 12px; }
.att-link { color: #4096ff; }
.cr-actions { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }
</style>
