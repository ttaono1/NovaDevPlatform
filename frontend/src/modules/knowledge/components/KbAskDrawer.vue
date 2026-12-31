<script setup lang="ts">
/**
 * 知识库专属 AI 问答抽屉（Ask Knowledge — Grounded Citations [1][2]）
 * - 支持范围限定（全知识库 / 当前空间）
 * - 点击引用徽章直接跳转对应文档并高亮命中关键词
 * - 未命中知识库时提供「✍️ 一键新建此主题文档草稿」知识补库飞轮
 */
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { FileTextOutlined, PlusOutlined, RobotOutlined, SendOutlined } from '@ant-design/icons-vue'
import { knowledgeApi, type KbAskResponse } from '../api/knowledgeApi'

const props = defineProps<{
  open: boolean
  spaceId?: string | null
  spaceName?: string | null
}>()

const emit = defineEmits<{
  (e: 'update:open', v: boolean): void
}>()

const router = useRouter()
const question = ref('')
const scope = ref<'all' | 'space'>('all')
const loading = ref(false)
const history = ref<Array<{ question: string; response: KbAskResponse }>>([])
const lastQuestion = ref('')

async function handleAsk() {
  const q = question.value.trim()
  if (!q) return
  loading.value = true
  lastQuestion.value = q
  try {
    const res = await knowledgeApi.askKnowledge({
      question: q,
      space_id: scope.value === 'space' && props.spaceId ? props.spaceId : null,
    })
    history.value.unshift({ question: q, response: res })
    question.value = ''
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '知识问答失败')
  } finally {
    loading.value = false
  }
}

async function createGapDraft() {
  try {
    let targetSpaceId = props.spaceId
    if (!targetSpaceId) {
      const spaces = await knowledgeApi.listSpaces()
      targetSpaceId = spaces.find((s) => s.space_type === 'personal')?.id || spaces[0]?.id
    }
    if (!targetSpaceId) return
    const created = await knowledgeApi.createDoc({
      space_id: targetSpaceId,
      title: lastQuestion.value.slice(0, 80) || '新知识补充',
      doc_type: 'doc',
    })
    emit('update:open', false)
    router.push({ path: `/knowledge/docs/${created.id}`, query: { edit: '1', new: '1' } })
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '新建草稿失败')
  }
}

function openCitation(urlPath: string) {
  emit('update:open', false)
  router.push(urlPath)
}
</script>

<template>
  <a-drawer
    :open="open"
    width="480"
    :mask="false"
    @close="emit('update:open', false)"
  >
    <template #title><RobotOutlined style="color: #2563eb" /> 问知识库（Ask Knowledge）</template>

    <div class="ask-controls">
      <a-radio-group v-if="spaceId" v-model:value="scope" size="small" style="margin-bottom: 10px">
        <a-radio-button value="all">全部有权知识空间</a-radio-button>
        <a-radio-button value="space">仅当前空间（{{ spaceName }}）</a-radio-button>
      </a-radio-group>

      <div class="ask-input-row">
        <a-input
          v-model:value="question"
          placeholder="输入技术问题、报错码或业务规范问题…"
          @press-enter="handleAsk"
        />
        <a-button type="primary" :loading="loading" @click="handleAsk">
          <SendOutlined /> 提问
        </a-button>
      </div>
    </div>

    <a-spin :spinning="loading" tip="正在基于权限隔离切片检索与回答…">
      <div v-if="history.length" class="ask-history">
        <div v-for="(turn, tIdx) in history" :key="tIdx" class="ask-result">
          <div class="ask-q-pill">Q：{{ turn.question }}</div>
          <div class="ask-answer">{{ turn.response.answer }}</div>

          <div v-if="turn.response.missing_knowledge" class="ask-gap-box">
            <div style="font-size: 13px; color: #ffc53d; margin-bottom: 8px">
              未命中知识库文档，已记录至「知识缺口」看板。
            </div>
            <a-button type="primary" size="small" @click="lastQuestion = turn.question; createGapDraft()">
              <PlusOutlined /> 一键新建《{{ turn.question.slice(0, 24) }}》草稿补齐知识
            </a-button>
          </div>

          <div v-if="turn.response.citations.length" class="ask-cites">
            <div class="ask-cite-title">引用来源（点击直达高亮段落）：</div>
            <div
              v-for="c in turn.response.citations"
              :key="c.index"
              class="ask-cite-card"
              @click="openCitation(c.url_path)"
            >
              <div class="ask-cc-head">
                <a-tag color="blue">[{{ c.index }}]</a-tag>
                <FileTextOutlined />
                <strong>{{ c.title }}</strong>
                <span class="ask-cc-space">{{ c.space_name }}</span>
              </div>
              <div v-if="c.heading_path" class="ask-cc-path">章节：{{ c.heading_path }}</div>
              <div class="ask-cc-snip">{{ c.snippet }}</div>
            </div>
          </div>
        </div>
      </div>

      <div v-else class="ask-empty">
        严格遵循五层权限隔离，仅基于您有权查看的已发布文档生成可溯源 `[1][2]` 引用回答。
      </div>
    </a-spin>
  </a-drawer>
</template>

<style scoped>
.ask-controls {
  margin-bottom: 16px;
}
.ask-input-row {
  display: flex;
  gap: 8px;
}
.ask-history {
  display: flex;
  flex-direction: column;
  gap: 18px;
}
.ask-q-pill {
  font-size: 13px;
  font-weight: 600;
  color: #69b1ff;
  margin-bottom: 6px;
}
.ask-answer {
  padding: 14px;
  background: #1a1a1a;
  border: 1px solid #303030;
  border-radius: 10px;
  font-size: 14px;
  line-height: 1.7;
  color: rgba(255, 255, 255, 0.88);
  white-space: pre-wrap;
  margin-bottom: 14px;
}
.ask-gap-box {
  padding: 12px;
  background: rgba(250, 173, 20, 0.12);
  border: 1px solid rgba(250, 173, 20, 0.35);
  border-radius: 8px;
  margin-bottom: 14px;
}
.ask-cite-title {
  font-size: 13px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.65);
  margin-bottom: 8px;
}
.ask-cites {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.ask-cite-card {
  padding: 10px 12px;
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 8px;
  cursor: pointer;
  transition: border-color 0.15s;
}
.ask-cite-card:hover {
  border-color: #1890ff;
  background: #262626;
}
.ask-cc-head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.9);
}
.ask-cc-space {
  margin-left: auto;
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.45);
}
.ask-cc-path {
  font-size: 11.5px;
  color: #69b1ff;
  margin-top: 3px;
}
.ask-cc-snip {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
  margin-top: 4px;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.ask-empty {
  padding: 36px 16px;
  text-align: center;
  color: rgba(255, 255, 255, 0.45);
  font-size: 13px;
  line-height: 1.6;
}
</style>
