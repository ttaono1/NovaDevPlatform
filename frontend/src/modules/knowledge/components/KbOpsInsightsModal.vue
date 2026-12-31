<script setup lang="ts">
/**
 * 知识保鲜与反腐烂运营看板弹窗（K3）
 * - 索引健康度、孤儿附件占用
 * - 保鲜到期文档列表（一键「内容仍有效」续期）
 * - 高频无结果搜索词 Top 10（知识缺口洞察，一键新建补齐）
 */
import { ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { CheckCircleOutlined, PlusOutlined } from '@ant-design/icons-vue'
import { knowledgeApi, type KbOpsInsights } from '../api/knowledgeApi'

const props = defineProps<{
  open: boolean
  spaceId?: string | null
}>()

const emit = defineEmits<{
  (e: 'update:open', v: boolean): void
}>()

const router = useRouter()
const loading = ref(false)
const data = ref<KbOpsInsights | null>(null)

function fmtBytes(b: number): string {
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`
  return `${(b / 1024 / 1024).toFixed(2)} MB`
}

async function load() {
  loading.value = true
  try {
    data.value = await knowledgeApi.getOpsInsights(props.spaceId || undefined)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载运营看板失败')
  } finally {
    loading.value = false
  }
}

async function handleRenew(docId: string) {
  try {
    await knowledgeApi.reviewDoc(docId)
    message.success('已续期（内容确认有效）')
    await load()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '续期失败')
  }
}

async function handleArchiveStale(docId: string) {
  try {
    await knowledgeApi.supersedeDoc(docId, null)
    message.success('已标记为过时归档')
    await load()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '归档失败')
  }
}

async function createForGap(query: string) {
  try {
    let spId = props.spaceId
    if (!spId) {
      const list = await knowledgeApi.listSpaces()
      spId = list.find((s) => s.space_type === 'global')?.id || list[0]?.id
    }
    if (!spId) return
    const doc = await knowledgeApi.createDoc({ space_id: spId, title: query, doc_type: 'doc' })
    emit('update:open', false)
    router.push({ path: `/knowledge/docs/${doc.id}`, query: { edit: '1', new: '1' } })
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建文档失败')
  }
}

watch(
  () => props.open,
  (v) => {
    if (v) void load()
  },
)
</script>

<template>
  <a-modal
    :open="open"
    title="📊 知识库保鲜与缺口运营看板"
    width="720px"
    :footer="null"
    @cancel="emit('update:open', false)"
  >
    <a-spin :spinning="loading">
      <template v-if="data">
        <div class="ops-kpis">
          <div class="ops-kpi">
            <div class="ops-val">{{ data.published_docs }} / {{ data.total_docs }}</div>
            <div class="ops-lbl">已发布 / 文档总数</div>
          </div>
          <div class="ops-kpi">
            <div class="ops-val">{{ data.indexed_docs }}</div>
            <div class="ops-lbl">已入检索索引</div>
          </div>
          <div class="ops-kpi">
            <div class="ops-val">{{ data.stale_docs.length }}</div>
            <div class="ops-lbl">到期需保鲜复核</div>
          </div>
          <div class="ops-kpi">
            <div class="ops-val">{{ data.orphan_assets_count }} ({{ fmtBytes(data.total_assets_bytes) }})</div>
            <div class="ops-lbl">孤儿附件 / 总附件量</div>
          </div>
        </div>

        <div class="ops-sec">
          <h4>⏰ 到期需复核文档（防文档腐烂）</h4>
          <a-empty v-if="!data.stale_docs.length" :image-style="{ height: '32px' }" description="暂无超期未复核文档" />
          <div v-else class="ops-list">
            <div v-for="d in data.stale_docs" :key="d.id" class="ops-row">
              <div>
                <a @click.prevent="emit('update:open', false); router.push(`/knowledge/docs/${d.id}`)">{{ d.title }}</a>
                <span class="ops-sub"> 已 {{ d.days_since_review }} 天未复核（周期 {{ d.review_cycle_days }} 天）</span>
              </div>
              <a-space size="small">
                <a-button size="small" type="primary" ghost @click="handleRenew(d.id)">
                  <CheckCircleOutlined /> 内容仍有效
                </a-button>
                <a-button size="small" danger ghost @click="handleArchiveStale(d.id)">
                  标过时归档
                </a-button>
              </a-space>
            </div>
          </div>
        </div>

        <div v-if="data.broken_links?.length" class="ops-sec">
          <h4>🔗 损坏引用巡检（{{ data.broken_links_count }} 处双链目标已删除）</h4>
          <div class="ops-list">
            <div v-for="(bl, idx) in data.broken_links" :key="idx" class="ops-row">
              <div>
                <a @click.prevent="emit('update:open', false); router.push(`/knowledge/docs/${bl.source_doc_id}`)">{{ bl.source_title }}</a>
                <span class="ops-sub"> 引用了已移入回收站的文档</span>
              </div>
              <a-tag color="red">失效双链</a-tag>
            </div>
          </div>
        </div>

        <div class="ops-sec">
          <h4>🔍 高频无结果搜索词 Top 10（Knowledge Gaps 知识缺口）</h4>
          <a-empty v-if="!data.zero_hit_queries.length" :image-style="{ height: '32px' }" description="暂无无命中搜索缺口" />
          <div v-else class="ops-list">
            <div v-for="g in data.zero_hit_queries" :key="g.query" class="ops-row">
              <div>
                <strong>{{ g.query }}</strong>
                <a-tag color="orange" style="margin-left: 8px">搜空 {{ g.count }} 次</a-tag>
              </div>
              <a-button size="small" @click="createForGap(g.query)">
                <PlusOutlined /> 补齐文档
              </a-button>
            </div>
          </div>
        </div>
      </template>
    </a-spin>
  </a-modal>
</template>

<style scoped>
.ops-kpis {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 10px;
  margin-bottom: 18px;
}
.ops-kpi {
  padding: 12px;
  background: #1a1a1a;
  border: 1px solid #303030;
  border-radius: 8px;
  text-align: center;
}
.ops-val {
  font-size: 18px;
  font-weight: 700;
  color: rgba(255, 255, 255, 0.92);
}
.ops-lbl {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.52);
  margin-top: 3px;
}
.ops-sec {
  margin-bottom: 16px;
}
.ops-sec h4 {
  font-size: 14px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.88);
  margin-bottom: 8px;
}
.ops-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 200px;
  overflow-y: auto;
}
.ops-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 10px;
  background: #1a1a1a;
  border: 1px solid #303030;
  border-radius: 7px;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.85);
}
.ops-sub {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.48);
}
</style>
