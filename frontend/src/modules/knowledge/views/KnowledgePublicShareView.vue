<script setup lang="ts">
/**
 * 外部受控脱敏分享免登录阅读页（/share/kb/:token）
 * - 自动剥离内部评论、协作者邮箱与草稿
 * - 支持访问密码校验（防爆破限流）、动态防泄密水印与禁止复制开关
 */
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { message } from 'ant-design-vue'
import { LockOutlined } from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { knowledgeApi } from '../api/knowledgeApi'
import KbDocViewer from '../components/KbDocViewer.vue'

const route = useRoute()
const loading = ref(true)
const errorMsg = ref('')
const requiresPasscode = ref(false)
const passcode = ref('')
const verifying = ref(false)
const doc = ref<{
  title: string
  content_md: string
  word_count: number
  published_at?: string | null
  watermark_enabled?: boolean
  allow_copy?: boolean
  space_name?: string
} | null>(null)

async function load() {
  const token = String(route.params.token || '')
  loading.value = true
  errorMsg.value = ''
  try {
    const res = await knowledgeApi.getPublicShare(token)
    if (res.requires_passcode) {
      requiresPasscode.value = true
    } else {
      doc.value = res
    }
  } catch (e: any) {
    errorMsg.value = e?.response?.data?.detail || '该分享链接无效、已过期或已被撤销'
  } finally {
    loading.value = false
  }
}

async function submitPasscode() {
  const token = String(route.params.token || '')
  if (!passcode.value.trim()) return
  verifying.value = true
  try {
    doc.value = await knowledgeApi.verifyPublicShare(token, passcode.value.trim())
    requiresPasscode.value = false
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '访问密码错误')
  } finally {
    verifying.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="pub-wrap" :class="{ 'no-copy': doc && doc.allow_copy === false }">
    <div v-if="doc?.watermark_enabled" class="pub-wm">
      NovaDev 受控分享 · {{ dayjs().format('YYYY-MM-DD HH:mm') }}
    </div>

    <a-spin :spinning="loading">
      <div v-if="errorMsg" class="pub-gate">
        <a-result status="404" :title="errorMsg" />
      </div>

      <div v-else-if="requiresPasscode" class="pub-gate">
        <LockOutlined style="font-size: 36px; color: #2563eb; margin-bottom: 12px" />
        <h2>该知识文档已开启密码保护</h2>
        <p style="color: #64748b; margin-bottom: 16px">请输入分享人提供的访问密码继续阅读</p>
        <div style="display: flex; gap: 8px; max-width: 320px; margin: 0 auto">
          <a-input-password v-model:value="passcode" placeholder="请输入访问密码" @press-enter="submitPasscode" />
          <a-button type="primary" :loading="verifying" @click="submitPasscode">解锁</a-button>
        </div>
      </div>

      <article v-else-if="doc" class="pub-paper">
        <div class="pub-badge">NovaDev 知识库 · 脱敏分享</div>
        <h1 class="pub-title">{{ doc.title }}</h1>
        <div class="pub-meta">
          <span v-if="doc.space_name">{{ doc.space_name }}</span>
          <span>{{ doc.word_count || 0 }} 字</span>
          <span v-if="doc.published_at">发布于 {{ dayjs(doc.published_at).format('YYYY-MM-DD HH:mm') }}</span>
        </div>
        <KbDocViewer :markdown="doc.content_md" />
      </article>
    </a-spin>
  </div>
</template>

<style scoped>
.pub-wrap {
  min-height: 100vh;
  background: #f8fafc;
  padding: 32px 16px 80px;
  position: relative;
}
.pub-wrap.no-copy {
  user-select: none;
}
.pub-wm {
  position: fixed;
  inset: 0;
  pointer-events: none;
  z-index: 50;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 30px;
  font-weight: 700;
  color: rgba(15, 23, 42, 0.06);
  transform: rotate(-22deg);
}
.pub-gate {
  max-width: 480px;
  margin: 80px auto;
  padding: 36px 24px;
  background: #fff;
  border-radius: 12px;
  border: 1px solid #e2e8f0;
  text-align: center;
}
.pub-paper {
  max-width: 920px;
  margin: 0 auto;
  padding: 36px 44px;
  background: #fff;
  border-radius: 14px;
  border: 1px solid #e2e8f0;
  box-shadow: 0 4px 20px rgba(15, 23, 42, 0.05);
}
.pub-badge {
  display: inline-block;
  font-size: 12px;
  padding: 2px 10px;
  border-radius: 12px;
  background: #eff6ff;
  color: #2563eb;
  margin-bottom: 12px;
}
.pub-title {
  font-size: 30px;
  font-weight: 700;
  color: #0f172a;
  margin: 0 0 10px;
}
.pub-meta {
  display: flex;
  gap: 14px;
  font-size: 12.5px;
  color: #64748b;
  padding-bottom: 16px;
  margin-bottom: 20px;
  border-bottom: 1px solid #eef0f4;
}
</style>
