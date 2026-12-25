<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import dayjs from 'dayjs'
import { HistoryOutlined, RollbackOutlined } from '@ant-design/icons-vue'
import { apiSyncApi, type AssetRevisionItem } from '@/modules/api-testing/api/apiSyncApi'

const props = defineProps<{
  open: boolean
  assetId?: string | null
  assetName?: string
}>()

const emit = defineEmits<{
  (e: 'update:open', val: boolean): void
  (e: 'rolled-back'): void
}>()

const visible = computed({
  get: () => props.open,
  set: (v) => emit('update:open', v),
})

const loading = ref(false)
const revisions = ref<AssetRevisionItem[]>([])
const rollingBackId = ref<string | null>(null)

const changeTypeLabel: Record<string, { text: string; color: string }> = {
  imported: { text: '首次导入', color: 'blue' },
  sync_merged: { text: '安全合入', color: 'green' },
  sync_overwritten: { text: '覆盖示例', color: 'orange' },
  rollback: { text: '历史回滚', color: 'purple' },
  deprecated: { text: '标记废弃', color: 'red' },
  manual_edited: { text: '手工修改', color: 'default' },
}

async function loadRevisions() {
  if (!props.assetId) return
  loading.value = true
  try {
    revisions.value = await apiSyncApi.listAssetRevisions(props.assetId)
  } catch (e: any) {
    message.error('加载演进历史失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    loading.value = false
  }
}

function handleRollback(rev: AssetRevisionItem) {
  if (!props.assetId) return
  Modal.confirm({
    title: `回滚到修订 r${rev.revision_no}？`,
    content: '将使用该历史快照恢复接口配置，并追加一条新的回滚修订记录（不会丢失任何历史）。',
    okText: '确认回滚',
    onOk: async () => {
      rollingBackId.value = rev.id
      try {
        await apiSyncApi.rollbackAssetRevision(props.assetId!, rev.id)
        message.success(`已回滚到修订 r${rev.revision_no}`)
        await loadRevisions()
        emit('rolled-back')
      } catch (e: any) {
        message.error('回滚失败: ' + (e.response?.data?.detail || e.message))
      } finally {
        rollingBackId.value = null
      }
    },
  })
}

watch(
  () => [props.open, props.assetId],
  ([open, id]) => {
    if (open && id) loadRevisions()
  }
)
</script>

<template>
  <a-drawer
    v-model:open="visible"
    :title="`接口演进历史 · ${assetName || ''}`"
    width="640"
  >
    <a-spin :spinning="loading">
      <a-empty v-if="!revisions.length" description="该接口暂无同步演进历史记录" />
      <a-timeline v-else>
        <a-timeline-item
          v-for="rev in revisions"
          :key="rev.id"
          :color="changeTypeLabel[rev.change_type]?.color || 'blue'"
        >
          <div style="border: 1px solid rgba(148, 163, 184, 0.25); border-radius: 8px; padding: 10px 12px; background: rgba(148, 163, 184, 0.06)">
            <div style="display: flex; justify-content: space-between; align-items: center; gap: 8px">
              <div style="display: flex; align-items: center; gap: 6px">
                <HistoryOutlined style="color: #64748b" />
                <strong>r{{ rev.revision_no }}</strong>
                <a-tag v-if="rev.sync_version_seq" color="geekblue">v{{ rev.sync_version_seq }}</a-tag>
                <a-tag :color="changeTypeLabel[rev.change_type]?.color || 'default'">
                  {{ changeTypeLabel[rev.change_type]?.text || rev.change_type }}
                </a-tag>
                <span style="font-size: 12px; color: #64748b">{{ dayjs(rev.created_at).format('YYYY-MM-DD HH:mm:ss') }}</span>
              </div>
              <a-button
                size="small"
                type="link"
                :loading="rollingBackId === rev.id"
                @click="handleRollback(rev)"
              >
                <RollbackOutlined /> 回滚到此版本
              </a-button>
            </div>
            <div v-if="rev.change_summary" style="margin-top: 6px; font-size: 12.5px; opacity: 0.9">
              {{ rev.change_summary }}
            </div>
            <a-collapse ghost size="small" style="margin-top: 6px">
              <a-collapse-panel key="snap" header="查看该版本完整请求配置快照">
                <pre style="margin: 0; font-size: 11px; background: #0f172a; color: #e2e8f0; padding: 8px; border-radius: 6px; max-height: 220px; overflow: auto">{{ JSON.stringify(rev.config_snapshot, null, 2) }}</pre>
              </a-collapse-panel>
            </a-collapse>
          </div>
        </a-timeline-item>
      </a-timeline>
    </a-spin>
  </a-drawer>
</template>
