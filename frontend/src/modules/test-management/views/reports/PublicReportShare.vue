<script setup lang="ts">
/**
 * 受控脱敏发布质量报告公开只读访问页（/share/report/:token）
 * - 免登录访问；若设置了口令则先呈现口令解锁页（含 5 次失败锁 15 分钟错误提示）
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { LockOutlined } from '@ant-design/icons-vue'
import { tmPublicReportApi } from '@/api/testManagementApi'
import ReportSnapshotView from '@/modules/test-management/components/ReportSnapshotView.vue'

const route = useRoute()
const token = computed(() => String(route.params.token || ''))

const loading = ref(true)
const errorMsg = ref('')
const report = ref<any>(null)
const requiresPasscode = ref(false)
const metaTitle = ref('')
const metaCode = ref('')
const passcode = ref('')
const verifying = ref(false)
const verifyError = ref('')

async function loadPublicReport() {
  loading.value = true
  errorMsg.value = ''
  try {
    const res = await tmPublicReportApi.get(token.value)
    if (res?.requires_passcode) {
      requiresPasscode.value = true
      metaTitle.value = res.title || '发布质量报告'
      metaCode.value = res.report_code || ''
    } else {
      requiresPasscode.value = false
      report.value = res
    }
  } catch (e: any) {
    errorMsg.value = e?.response?.data?.detail || '分享链接不存在、已过期或已被吊销'
  } finally {
    loading.value = false
  }
}

async function handleVerify() {
  if (!passcode.value.trim()) return
  verifying.value = true
  verifyError.value = ''
  try {
    report.value = await tmPublicReportApi.verify(token.value, passcode.value.trim())
    requiresPasscode.value = false
  } catch (e: any) {
    verifyError.value = e?.response?.data?.detail || '口令验证失败'
  } finally {
    verifying.value = false
  }
}

watch(token, () => {
  report.value = null
  passcode.value = ''
  verifyError.value = ''
  loadPublicReport()
})

onMounted(loadPublicReport)
</script>

<template>
  <div class="public-share-shell">
    <div class="share-container">
      <a-spin :spinning="loading">
        <a-result v-if="errorMsg" status="warning" title="无法访问该质量报告" :sub-title="errorMsg" />

        <div v-else-if="requiresPasscode" class="passcode-card">
          <LockOutlined class="lock-icon" />
          <a-tag v-if="metaCode" color="geekblue">{{ metaCode }}</a-tag>
          <h2>{{ metaTitle }}</h2>
          <p class="sub">该发布质量报告受访问口令保护，请输入分享口令以查看脱敏报告</p>
          <a-input-password
            v-model:value="passcode"
            size="large"
            placeholder="请输入访问口令"
            style="max-width: 320px; margin-bottom: 12px"
            @pressEnter="handleVerify"
          />
          <div>
            <a-button type="primary" size="large" :loading="verifying" @click="handleVerify">解锁查看报告</a-button>
          </div>
          <a-alert v-if="verifyError" type="error" show-icon :message="verifyError" style="margin-top: 14px; max-width: 360px" />
        </div>

        <template v-else-if="report">
          <ReportSnapshotView :report="report" :public-mode="true" />
          <div class="share-footer">
            由 NovaDev 智能研发平台 · 发布质量报告中心生成（只读脱敏外链快照）
          </div>
        </template>
      </a-spin>
    </div>
  </div>
</template>

<style scoped>
.public-share-shell {
  height: 100vh;
  overflow-y: auto;
  background: #0d1117;
  color: #e6edf3;
  padding: 28px 16px;
}
.share-container {
  max-width: 1120px;
  margin: 0 auto;
}
.passcode-card {
  max-width: 460px;
  margin: 80px auto;
  padding: 36px 28px;
  border-radius: 14px;
  border: 1px solid rgba(140, 149, 159, 0.28);
  background: rgba(255, 255, 255, 0.03);
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 8px;
}
.lock-icon {
  font-size: 36px;
  color: #4096ff;
  margin-bottom: 4px;
}
.sub {
  opacity: 0.72;
  font-size: 13px;
  margin-bottom: 12px;
}
.share-footer {
  margin-top: 28px;
  padding-top: 16px;
  border-top: 1px solid rgba(140, 149, 159, 0.2);
  text-align: center;
  font-size: 12px;
  opacity: 0.6;
}
</style>
