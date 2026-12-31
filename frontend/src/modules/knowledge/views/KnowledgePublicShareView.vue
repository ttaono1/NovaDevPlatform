<script setup lang="ts">
/**
 * 外部受控脱敏分享免登录阅读页（/share/kb/:token）
 * - 自动剥离内部评论、协作者邮箱与草稿
 * - 支持访问密码校验（防爆破限流）、动态防泄密水印与禁止复制开关
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { message } from 'ant-design-vue'
import { LockOutlined } from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { useUserStore } from '@/stores/user'
import { knowledgeApi } from '../api/knowledgeApi'
import KbDocViewer from '../components/KbDocViewer.vue'

const route = useRoute()
const userStore = useUserStore()
const loading = ref(true)
const errorMsg = ref('')
const requiresPasscode = ref(false)
const passcode = ref('')
const verifying = ref(false)
const isTenantScope = ref(false)
const doc = ref<{
  id?: string
  title: string
  content_md: string
  word_count: number
  published_at?: string | null
  watermark_enabled?: boolean
  allow_copy?: boolean
  space_name?: string
} | null>(null)

const shareWatermarkText = computed(() => {
  if (!doc.value?.watermark_enabled) return null
  const who = userStore.userInfo?.full_name || userStore.userInfo?.username || 'NovaDev 受控分享'
  return `${who} · ${dayjs().format('YYYY-MM-DD HH:mm')}`
})

function blockCopyIfDisabled(e: Event) {
  if (doc.value && doc.value.allow_copy === false) {
    e.preventDefault()
    message.warning('该分享文档已开启防复制保护')
  }
}

async function load() {
  const token = String(route.params.token || '')
  loading.value = true
  errorMsg.value = ''
  isTenantScope.value = false
  try {
    const res = await knowledgeApi.getPublicShare(token)
    if (res.requires_passcode) {
      requiresPasscode.value = true
    } else {
      doc.value = res
    }
  } catch (e: any) {
    // 若用户已登录本租户且公开端点返回 404，自动尝试 L2 租户内受控分享链
    if (userStore.token && e?.response?.status === 404) {
      try {
        const tres = await knowledgeApi.getTenantShare(token)
        isTenantScope.value = true
        if (tres.requires_passcode) {
          requiresPasscode.value = true
        } else {
          doc.value = tres
        }
        return
      } catch (te: any) {
        errorMsg.value = te?.response?.data?.detail || '该分享链接无效、已过期或已被撤销'
        return
      }
    }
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
    doc.value = isTenantScope.value
      ? await knowledgeApi.verifyTenantShare(token, passcode.value.trim())
      : await knowledgeApi.verifyPublicShare(token, passcode.value.trim())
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
  <div
    class="pub-wrap"
    :class="{ 'no-copy': doc && doc.allow_copy === false }"
    @copy="blockCopyIfDisabled"
    @contextmenu="blockCopyIfDisabled"
  >
    <a-spin :spinning="loading">
      <div v-if="errorMsg" class="pub-gate">
        <a-result status="404" :title="errorMsg" />
      </div>

      <div v-else-if="requiresPasscode" class="pub-gate">
        <LockOutlined style="font-size: 36px; color: #69b1ff; margin-bottom: 12px" />
        <h2 style="color: rgba(255, 255, 255, 0.92)">该知识文档已开启密码保护</h2>
        <p style="color: rgba(255, 255, 255, 0.55); margin-bottom: 16px">请输入分享人提供的访问密码继续阅读</p>
        <div style="display: flex; gap: 8px; max-width: 320px; margin: 0 auto">
          <a-input-password v-model:value="passcode" placeholder="请输入访问密码" @press-enter="submitPasscode" />
          <a-button type="primary" :loading="verifying" @click="submitPasscode">解锁</a-button>
        </div>
      </div>

      <article v-else-if="doc" class="pub-paper">
        <div class="pub-badge">NovaDev 知识库 · {{ isTenantScope ? '租户内受控分享' : '外部脱敏分享' }}</div>
        <h1 class="pub-title">{{ doc.title }}</h1>
        <div class="pub-meta">
          <span v-if="doc.space_name">{{ doc.space_name }}</span>
          <span>{{ doc.word_count || 0 }} 字</span>
          <span v-if="doc.published_at">发布于 {{ dayjs(doc.published_at).format('YYYY-MM-DD HH:mm') }}</span>
        </div>
        <KbDocViewer :title="doc.title" :markdown="doc.content_md" :watermark-text="shareWatermarkText" />
      </article>
    </a-spin>
  </div>
</template>

<style scoped>
.pub-wrap {
  min-height: 100vh;
  background: #141414;
  padding: 32px 16px 80px;
  position: relative;
}
.pub-wrap.no-copy {
  user-select: none;
}
.pub-gate {
  max-width: 480px;
  margin: 80px auto;
  padding: 36px 24px;
  background: #1f1f1f;
  border-radius: 12px;
  border: 1px solid #303030;
  text-align: center;
}
.pub-paper {
  max-width: 920px;
  margin: 0 auto;
  padding: 36px 44px;
  background: #1f1f1f;
  border-radius: 14px;
  border: 1px solid #303030;
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.45);
}
.pub-badge {
  display: inline-block;
  font-size: 12px;
  padding: 2px 10px;
  border-radius: 12px;
  background: rgba(24, 144, 255, 0.16);
  color: #69b1ff;
  margin-bottom: 12px;
}
.pub-title {
  font-size: 30px;
  font-weight: 700;
  color: rgba(255, 255, 255, 0.94);
  margin: 0 0 10px;
}
.pub-meta {
  display: flex;
  gap: 14px;
  font-size: 12.5px;
  color: rgba(255, 255, 255, 0.52);
  padding-bottom: 16px;
  margin-bottom: 20px;
  border-bottom: 1px solid #303030;
}
</style>
