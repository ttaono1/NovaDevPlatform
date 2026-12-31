<script setup lang="ts">
/**
 * 文档受控分享、页面保护锁/私密子树 ACL 与「👁️ 权限模拟器」统一弹窗
 */
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import {
  CopyOutlined,
  DeleteOutlined,
  EyeOutlined,
  LockOutlined,
  PlusOutlined,
  ShareAltOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { userApi, sysAdminApi } from '@/api/index'
import { iamApi } from '@/modules/iam/api/iamApi'
import { useUserStore } from '@/stores/user'
import { knowledgeApi, type KbAclDetail, type KbShareLinkItem } from '../api/knowledgeApi'

const props = defineProps<{
  open: boolean
  spaceId: string
  docId: string
  docTitle: string
  canManageAcl?: boolean
  canSimulate?: boolean
  allowShare?: boolean
}>()

const emit = defineEmits<{
  (e: 'update:open', v: boolean): void
  (e: 'acl-updated'): void
}>()

const userStore = useUserStore()
const canShareExternal = computed(
  () => Boolean(userStore.userInfo?.is_superuser || userStore.hasPermission('kb:doc:share_external')),
)
const activeTab = ref<'share' | 'acl' | 'sim'>('share')

// --- Share ---
const shares = ref<KbShareLinkItem[]>([])
const shareScope = ref<'tenant' | 'public'>('tenant')
const sharePasscode = ref('')
const shareExpireDays = ref<number>(7)
const shareAllowComment = ref(false)
const creatingShare = ref(false)

// --- ACL ---
const aclMode = ref<KbAclDetail['acl_mode']>('inherit')
const aclEntries = ref<KbAclDetail['entries']>([])
const savingAcl = ref(false)
const newSubjType = ref<'user' | 'department' | 'group'>('user')
const newSubjId = ref<string | undefined>(undefined)
const newPermLevel = ref<'view' | 'comment' | 'edit'>('view')
const newIncludeSubDepts = ref(true)

// --- Simulator ---
const simUserId = ref<string | undefined>(undefined)
const simLoading = ref(false)
const simResult = ref<{
  user_name: string
  effective_role: string | null
  can_read: boolean
  can_comment: boolean
  can_edit: boolean
  reasons: string[]
} | null>(null)

const users = ref<Array<{ id: string; username: string; full_name?: string | null }>>([])
const departments = ref<Array<{ id: string; name: string }>>([])
const groups = ref<Array<{ id: string; name: string }>>([])

const subjOptions = computed(() => {
  if (newSubjType.value === 'user') return users.value.map((u) => ({ value: u.id, label: u.full_name || u.username }))
  if (newSubjType.value === 'department') return departments.value.map((d) => ({ value: d.id, label: d.name }))
  return groups.value.map((g) => ({ value: g.id, label: g.name }))
})

async function loadAll() {
  if (!props.docId) return
  const jobs: Promise<any>[] = [
    knowledgeApi.listShares(props.docId).then((r) => (shares.value = r)).catch(() => {}),
    userApi.list().then((r) => (users.value = r || [])).catch(() => {}),
    iamApi.listDepartments().then((r) => (departments.value = r || [])).catch(() => {}),
    sysAdminApi.getGroups().then((r) => (groups.value = (r as any[]) || [])).catch(() => {}),
  ]
  if (props.canManageAcl) {
    jobs.push(
      knowledgeApi.getDocAcl(props.docId).then((d) => {
        aclMode.value = d.acl_mode
        aclEntries.value = d.entries
      }).catch(() => {}),
    )
  }
  await Promise.all(jobs)
}

async function copyInternalLink() {
  const url = `${window.location.origin}/knowledge/docs/${props.docId}`
  await navigator.clipboard.writeText(url)
  message.success('已复制站内文档链接')
}

async function handleCreateShare() {
  creatingShare.value = true
  try {
    const created = await knowledgeApi.createShare(props.docId, {
      share_scope: shareScope.value,
      passcode: sharePasscode.value.trim() || undefined,
      expires_days: shareExpireDays.value || null,
      allow_comment: shareScope.value === 'tenant' ? shareAllowComment.value : false,
    })
    shares.value.unshift(created)
    sharePasscode.value = ''
    await navigator.clipboard.writeText(`${window.location.origin}${created.share_url}`)
    message.success('已创建分享链接并复制到剪贴板')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建分享链接失败')
  } finally {
    creatingShare.value = false
  }
}

async function handleRevokeShare(id: string) {
  try {
    await knowledgeApi.revokeShare(id)
    shares.value = shares.value.filter((s) => s.id !== id)
    message.success('已撤销该分享链接')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '撤销失败')
  }
}

async function copyShareUrl(s: KbShareLinkItem) {
  await navigator.clipboard.writeText(`${window.location.origin}${s.share_url}`)
  message.success('已复制分享链接')
}

function addAclEntry() {
  if (!newSubjId.value) return
  const opt = subjOptions.value.find((o) => o.value === newSubjId.value)
  aclEntries.value = [
    ...aclEntries.value.filter((x) => !(x.subject_type === newSubjType.value && x.subject_id === newSubjId.value)),
    {
      subject_type: newSubjType.value,
      subject_id: newSubjId.value,
      subject_name: opt?.label || newSubjId.value,
      include_sub_depts: newSubjType.value === 'department' ? newIncludeSubDepts.value : true,
      perm_level: newPermLevel.value,
    },
  ]
  newSubjId.value = undefined
}

async function saveAcl() {
  savingAcl.value = true
  try {
    await knowledgeApi.updateDocAcl(props.docId, {
      acl_mode: aclMode.value,
      entries: aclEntries.value,
    })
    message.success('文档权限保护已生效')
    emit('acl-updated')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存失败')
  } finally {
    savingAcl.value = false
  }
}

async function runSimulate() {
  if (!simUserId.value) return
  simLoading.value = true
  try {
    simResult.value = await knowledgeApi.simulatePermission({
      target_user_id: simUserId.value,
      space_id: props.spaceId,
      doc_id: props.docId,
    })
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '模拟计算失败')
  } finally {
    simLoading.value = false
  }
}

watch(
  () => props.open,
  (v) => {
    if (v) {
      simResult.value = null
      void loadAll()
    }
  },
)
</script>

<template>
  <a-modal
    :open="open"
    :title="`权限与分享 · ${docTitle}`"
    width="640px"
    :footer="null"
    @cancel="emit('update:open', false)"
  >
    <a-tabs v-model:activeKey="activeTab">
      <!-- 1. 分享 -->
      <a-tab-pane key="share">
        <template #tab><ShareAltOutlined /> 分享链接</template>
        <div class="sa-box">
          <div class="sa-row">
            <div>
              <strong>站内直达链接（默认推荐）</strong>
              <div class="sa-sub">已有权限成员直接打开，无权限同事可一键发起权限申请</div>
            </div>
            <a-button type="primary" size="small" @click="copyInternalLink">
              <CopyOutlined /> 复制站内链
            </a-button>
          </div>
        </div>

        <div v-if="allowShare !== false" class="sa-box">
          <div class="sa-sub-title">创建受控加密分享链</div>
          <a-space wrap style="margin-bottom: 8px">
            <a-radio-group v-model:value="shareScope" size="small">
              <a-radio-button value="tenant">租户内链接</a-radio-button>
              <a-radio-button v-if="canShareExternal" value="public">外部脱敏公开链</a-radio-button>
            </a-radio-group>
            <a-input v-model:value="sharePasscode" size="small" placeholder="可选访问密码" style="width: 140px" />
            <a-select v-model:value="shareExpireDays" size="small" style="width: 110px">
              <a-select-option :value="7">7 天有效</a-select-option>
              <a-select-option :value="30">30 天有效</a-select-option>
              <a-select-option :value="0">长期有效</a-select-option>
            </a-select>
            <a-button type="primary" size="small" :loading="creatingShare" @click="handleCreateShare">
              生成链接
            </a-button>
          </a-space>
          <div v-if="shareScope === 'tenant'" style="margin-bottom: 6px">
            <a-checkbox v-model:checked="shareAllowComment">允许通过该租户内链接发表评论</a-checkbox>
          </div>

          <div v-if="shares.length" class="sa-list">
            <div v-for="s in shares" :key="s.id" class="sa-item">
              <div>
                <a-tag :color="s.share_scope === 'public' ? 'orange' : 'blue'">
                  {{ s.share_scope === 'public' ? '外部脱敏链' : '租户内链' }}
                </a-tag>
                <a-tag v-if="s.has_passcode">🔒 有密码</a-tag>
                <span class="sa-sub">
                  {{ s.expires_at ? `到期：${dayjs(s.expires_at).format('YYYY-MM-DD')}` : '永久有效' }}
                </span>
              </div>
              <a-space>
                <a-button size="small" @click="copyShareUrl(s)"><CopyOutlined /> 复制</a-button>
                <a-button size="small" danger @click="handleRevokeShare(s.id)">撤销</a-button>
              </a-space>
            </div>
          </div>
        </div>
      </a-tab-pane>

      <!-- 2. 页面保护与私密子树 -->
      <a-tab-pane v-if="canManageAcl" key="acl">
        <template #tab><LockOutlined /> 页面保护与私密</template>
        <a-radio-group v-model:value="aclMode" style="display: flex; flex-direction: column; gap: 10px; margin-bottom: 14px">
          <a-radio value="inherit"><strong>继承空间权限（默认）</strong> — 与所在空间成员规则保持一致</a-radio>
          <a-radio value="edit_restricted"><strong>🔒 页面编辑保护锁</strong> — 空间全员仍可读可评，仅作者/管理员与下方白名单可编辑</a-radio>
          <a-radio value="view_and_edit_restricted"><strong>🛡️ 私密文档/子树</strong> — 仅作者/管理员与下方白名单可见，其下全部子孙文档自动继承隔离</a-radio>
        </a-radio-group>

        <div v-if="aclMode !== 'inherit'" class="sa-box">
          <div class="sa-sub-title">白名单主体</div>
          <div style="display: flex; gap: 8px; margin-bottom: 10px">
            <a-select v-model:value="newSubjType" size="small" style="width: 90px" @change="newSubjId = undefined">
              <a-select-option value="user">成员</a-select-option>
              <a-select-option value="department">部门</a-select-option>
              <a-select-option value="group">职能组</a-select-option>
            </a-select>
            <a-select
              v-model:value="newSubjId"
              size="small"
              show-search
              option-filter-prop="label"
              placeholder="选择白名单对象"
              style="flex: 1"
              :options="subjOptions"
            />
            <a-select v-model:value="newPermLevel" size="small" style="width: 96px">
              <a-select-option value="edit">可编辑</a-select-option>
              <a-select-option value="comment">可评论</a-select-option>
              <a-select-option value="view">仅只读</a-select-option>
            </a-select>
            <a-button size="small" type="primary" @click="addAclEntry"><PlusOutlined /></a-button>
          </div>
          <div v-if="newSubjType === 'department'" style="margin-bottom: 8px">
            <a-checkbox v-model:checked="newIncludeSubDepts">包含该部门的全部下级子部门</a-checkbox>
          </div>
          <div v-for="(e, i) in aclEntries" :key="i" class="sa-item">
            <span><strong>{{ e.subject_name || e.subject_id }}</strong> · {{ e.perm_level }}</span>
            <a-button type="text" danger size="small" @click="aclEntries.splice(i, 1)"><DeleteOutlined /></a-button>
          </div>
        </div>

        <a-button type="primary" :loading="savingAcl" @click="saveAcl">保存保护设置</a-button>
      </a-tab-pane>

      <!-- 3. 权限模拟器 -->
      <a-tab-pane v-if="canSimulate" key="sim">
        <template #tab><EyeOutlined /> 谁能看预览</template>
        <div class="sa-sub" style="margin-bottom: 10px">输入任意同事，1 秒验证其在本文档的实际生效角色及命中规则链。</div>
        <div style="display: flex; gap: 8px; margin-bottom: 14px">
          <a-select
            v-model:value="simUserId"
            show-search
            option-filter-prop="label"
            placeholder="选择任意同事进行权限模拟"
            style="flex: 1"
            :options="users.map((u) => ({ value: u.id, label: u.full_name ? `${u.full_name} (${u.username})` : u.username }))"
          />
          <a-button type="primary" :loading="simLoading" @click="runSimulate">立即演算</a-button>
        </div>

        <div v-if="simResult" class="sa-box">
          <div style="margin-bottom: 8px">
            <strong>{{ simResult.user_name }}</strong> 最终角色：
            <a-tag :color="simResult.effective_role ? 'blue' : 'red'">
              {{ simResult.effective_role || '不可见 (无权)' }}
            </a-tag>
          </div>
          <div class="sa-sub">
            阅读：{{ simResult.can_read ? '✅' : '❌' }} · 评论批注：{{ simResult.can_comment ? '✅' : '❌' }} · 编辑：{{ simResult.can_edit ? '✅' : '❌' }}
          </div>
          <div class="sa-sub-title" style="margin-top: 10px">命中规则链路：</div>
          <ul style="margin: 0; padding-left: 18px; font-size: 12.5px; color: rgba(255, 255, 255, 0.72)">
            <li v-for="(r, idx) in simResult.reasons" :key="idx">{{ r }}</li>
          </ul>
        </div>
      </a-tab-pane>
    </a-tabs>
  </a-modal>
</template>

<style scoped>
.sa-box {
  padding: 12px 14px;
  border: 1px solid #303030;
  border-radius: 8px;
  background: #1a1a1a;
  margin-bottom: 12px;
}
.sa-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.sa-sub-title {
  font-size: 13px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.88);
  margin-bottom: 8px;
}
.sa-sub {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.52);
}
.sa-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 8px;
}
.sa-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 10px;
  background: #262626;
  border: 1px solid #383838;
  border-radius: 6px;
}
</style>
