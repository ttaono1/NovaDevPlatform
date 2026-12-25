<script setup lang="ts">
/**
 * 批量执行中心（独立页 `/ai/batch`）
 * 支持选择目标 Claude 会话、批量派发 Defect / TestExecution / TestPlan / ExecutionSuite（merged / per_item）、
 * 实时追踪 BatchWatcher 状态、查看回写结果与单失败项重试。
 */
import { onMounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import { PlusOutlined, ReloadOutlined, RedoOutlined } from '@ant-design/icons-vue'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'

const sessions = ref<any[]>([])
const batchTasks = ref<any[]>([])
const selectedBatch = ref<any>(null)
const loading = ref(false)
const submitting = ref(false)
const createModal = ref(false)

const form = ref({
  session_id: undefined as string | undefined,
  entity_type: 'defect' as 'defect' | 'execution' | 'plan' | 'suite',
  entity_ids_text: '',
  strategy: 'merged' as 'merged' | 'per_item',
  extra_prompt: '',
})

function extractErr(e: any, fallback: string): string {
  return e?.response?.data?.detail || e?.response?.data?.message || e?.message || fallback
}

async function loadAll() {
  loading.value = true
  try {
    const [sessList, batches]: any = await Promise.all([
      aiPlatformApi.listClaudeSessions(true),
      aiPlatformApi.listBatchTasks(),
    ])
    sessions.value = Array.isArray(sessList) ? sessList : []
    batchTasks.value = Array.isArray(batches) ? batches : []
  } catch (e: any) {
    message.error(extractErr(e, '加载批量执行列表失败'))
  } finally {
    loading.value = false
  }
}

async function handleCreateBatch() {
  const ids = form.value.entity_ids_text
    .split(/[\s,，]+/)
    .map((s) => s.trim())
    .filter(Boolean)
  if (!ids.length) {
    message.warning('请输入至少一个待派发实体 UUID')
    return
  }
  submitting.value = true
  try {
    await aiPlatformApi.createBatchTask({
      session_id: form.value.session_id || null,
      entity_type: form.value.entity_type,
      entity_ids: ids,
      strategy: form.value.strategy,
      extra_prompt: form.value.extra_prompt,
    })
    createModal.value = false
    form.value.entity_ids_text = ''
    form.value.extra_prompt = ''
    message.success('批量执行任务已提交，ai-worker BatchWatcher 将自动调度并回写结果')
    await loadAll()
  } catch (e: any) {
    message.error(extractErr(e, '提交批量执行任务失败'))
  } finally {
    submitting.value = false
  }
}

async function inspectBatch(batchId: string) {
  try {
    selectedBatch.value = await aiPlatformApi.getBatchTaskDetail(batchId)
  } catch (e: any) {
    message.error(extractErr(e, '加载批次明细失败'))
  }
}

async function retryFailed(batchId: string, itemId: string) {
  try {
    await aiPlatformApi.retryBatchItem(batchId, itemId)
    message.success('失败项已重新入队')
    await inspectBatch(batchId)
    await loadAll()
  } catch (e: any) {
    message.error(extractErr(e, '重试失败项失败'))
  }
}

onMounted(loadAll)
</script>

<template>
  <div class="batch-page">
    <a-space direction="vertical" style="width: 100%" :size="16">
      <a-card title="Claude 批量执行中心" size="small" class="dark-card">
        <template #extra>
          <a-space>
            <a-button :loading="loading" @click="loadAll"><ReloadOutlined /> 刷新</a-button>
            <a-button type="primary" @click="createModal = true"><PlusOutlined /> 新建批量派发</a-button>
          </a-space>
        </template>
        <a-table :data-source="batchTasks" :loading="loading" size="small" row-key="id">
          <a-table-column title="批次 ID">
            <template #default="{ record }"><code>{{ String(record.id).slice(0, 8) }}</code></template>
          </a-table-column>
          <a-table-column title="派发策略" data-index="strategy">
            <template #default="{ record }">
              <a-tag :color="record.strategy === 'merged' ? 'blue' : 'purple'">{{ record.strategy }}</a-tag>
            </template>
          </a-table-column>
          <a-table-column title="状态">
            <template #default="{ record }">
              <a-tag
                :color="
                  record.status === 'succeeded'
                    ? 'green'
                    : record.status === 'running'
                      ? 'processing'
                      : record.status === 'failed'
                        ? 'red'
                        : 'orange'
                "
              >
                {{ record.status }}
              </a-tag>
            </template>
          </a-table-column>
          <a-table-column title="进度">
            <template #default="{ record }">
              成功 {{ record.succeeded_items }} / 总计 {{ record.total_items }}（失败 {{ record.failed_items }}）
            </template>
          </a-table-column>
          <a-table-column title="创建时间" data-index="created_at" />
          <a-table-column title="操作">
            <template #default="{ record }">
              <a-button type="link" size="small" @click="inspectBatch(record.id)">查看明细与回写</a-button>
            </template>
          </a-table-column>
        </a-table>
      </a-card>

      <a-card
        v-if="selectedBatch"
        :title="`批次明细 · ${String(selectedBatch.id).slice(0, 8)} (${selectedBatch.status})`"
        size="small"
        class="dark-card"
      >
        <a-table :data-source="selectedBatch.items || []" :pagination="false" size="small" row-key="id">
          <a-table-column title="类型" data-index="entity_type" width="100" />
          <a-table-column title="工作项" data-index="entity_title" />
          <a-table-column title="状态" data-index="status" width="100" />
          <a-table-column title="尝试次数" data-index="attempts" width="90" />
          <a-table-column title="已回写评论" width="100">
            <template #default="{ record }">
              <a-tag :color="record.commented ? 'green' : 'default'">{{ record.commented ? '已回写' : '待回写' }}</a-tag>
            </template>
          </a-table-column>
          <a-table-column title="执行摘要">
            <template #default="{ record }">
              <span style="font-size: 12px">{{ (record.result_summary || record.error_message || '-').slice(0, 120) }}</span>
            </template>
          </a-table-column>
          <a-table-column title="操作" width="100">
            <template #default="{ record }">
              <a-button v-if="record.status === 'failed'" size="small" @click="retryFailed(selectedBatch.id, record.id)">
                <RedoOutlined /> 重试
              </a-button>
            </template>
          </a-table-column>
        </a-table>
      </a-card>
    </a-space>

    <a-modal
      v-model:open="createModal"
      title="新建 Claude 批量派发任务"
      :confirm-loading="submitting"
      width="600px"
      ok-text="提交派发"
      cancel-text="取消"
      @ok="handleCreateBatch"
    >
      <a-form layout="vertical">
        <a-form-item label="目标 Claude 会话（可选，留空自动选用最近活跃会话）">
          <a-select v-model:value="form.session_id" allow-clear placeholder="自动选择或指定一个会话">
            <a-select-option v-for="s in sessions" :key="s.id" :value="s.id">
              {{ s.title }} ({{ s.worktree_branch || s.work_dir }} · {{ s.status }})
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="业务实体类型">
          <a-select v-model:value="form.entity_type">
            <a-select-option value="defect">缺陷 (Defect，自动 Fail-Soft 流转至处理中)</a-select-option>
            <a-select-option value="execution">失败测试执行 (TestExecution)</a-select-option>
            <a-select-option value="plan">测试计划 (TestPlan)</a-select-option>
            <a-select-option value="suite">执行套件 (ExecutionSuite)</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="执行策略">
          <a-radio-group v-model:value="form.strategy">
            <a-radio value="merged">merged（默认，合并为 1 轮统一排查修复）</a-radio>
            <a-radio value="per_item">per_item（逐项串行独立 Run）</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item label="实体 UUID 列表（支持逗号或换行分隔）">
          <a-textarea v-model:value="form.entity_ids_text" :rows="4" placeholder="粘贴一个或多个缺陷/执行 UUID" />
        </a-form-item>
        <a-form-item label="补充执行指令">
          <a-textarea v-model:value="form.extra_prompt" :rows="2" placeholder="如：修复后请补充单元测试并运行 pytest 验证" />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style scoped>
.batch-page {
  height: calc(100vh - 104px);
  overflow-y: auto;
  padding: 16px 20px 32px;
  background: #0d1117;
  color: #e6edf3;
}
.dark-card {
  background: #161b22;
  border-color: #30363d;
}
</style>
