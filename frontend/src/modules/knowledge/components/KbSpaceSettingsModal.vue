<script setup lang="ts">
/**
 * 知识空间权限与设置弹窗（v3.6 预设化收口：3 预设 + 折叠高级授权）
 */
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { DeleteOutlined, PlusOutlined } from '@ant-design/icons-vue'
import { userApi, sysAdminApi } from '@/api/index'
import { iamApi } from '@/modules/iam/api/iamApi'
import { knowledgeApi, type KbSpaceItem, type KbSpaceMemberItem } from '../api/knowledgeApi'

const props = defineProps<{
  open: boolean
  space: KbSpaceItem | null
}>()

const emit = defineEmits<{
  (e: 'update:open', v: boolean): void
  (e: 'updated', space: KbSpaceItem): void
}>()

const saving = ref(false)
const preset = ref<'open' | 'members' | 'private' | 'archived'>('open')
const name = ref('')
const description = ref('')
const defaultPublishMode = ref<'auto' | 'manual'>('auto')
const watermarkEnabled = ref(false)
const allowExport = ref(true)
const allowShare = ref(true)
const showAdvanced = ref(false)

const members = ref<KbSpaceMemberItem[]>([])
const users = ref<Array<{ id: string; username: string; full_name?: string | null }>>([])
const departments = ref<Array<{ id: string; name: string }>>([])
const groups = ref<Array<{ id: string; name: string }>>([])

const newSubjectType = ref<'user' | 'department' | 'group'>('user')
const newSubjectId = ref<string | undefined>(undefined)
const newRole = ref<'space_admin' | 'editor' | 'commenter' | 'viewer'>('editor')
const newIncludeSubDepts = ref(true)

const subjectOptions = computed(() => {
  if (newSubjectType.value === 'user') {
    return users.value.map((u) => ({ value: u.id, label: u.full_name ? `${u.full_name} (${u.username})` : u.username }))
  }
  if (newSubjectType.value === 'department') {
    return departments.value.map((d) => ({ value: d.id, label: d.name }))
  }
  return groups.value.map((g) => ({ value: g.id, label: g.name }))
})

const ROLE_LABELS: Record<string, string> = {
  space_admin: '空间管理员',
  editor: '可编辑',
  commenter: '可评论',
  viewer: '仅只读',
}

const SUBJECT_LABELS: Record<string, string> = {
  user: '成员',
  department: '部门',
  group: '职能组',
}

async function initData() {
  const sp = props.space
  if (!sp) return
  name.value = sp.name
  description.value = sp.description || ''
  defaultPublishMode.value = sp.default_publish_mode || 'auto'
  watermarkEnabled.value = Boolean(sp.watermark_enabled)
  allowExport.value = sp.allow_export !== false
  allowShare.value = sp.allow_share !== false
  if (sp.is_archived) preset.value = 'archived'
  else if (sp.visibility === 'private') preset.value = 'private'
  else if (sp.visibility === 'tenant_open' || sp.visibility === 'tenant_readonly') preset.value = 'open'
  else preset.value = 'members'

  if (sp.space_type !== 'personal') {
    const [mRes, uRes, dRes, gRes] = await Promise.allSettled([
      knowledgeApi.listMembers(sp.id),
      userApi.list(),
      iamApi.listDepartments(),
      sysAdminApi.getGroups(),
    ])
    if (mRes.status === 'fulfilled') members.value = mRes.value
    if (uRes.status === 'fulfilled') users.value = uRes.value || []
    if (dRes.status === 'fulfilled') departments.value = dRes.value || []
    if (gRes.status === 'fulfilled') groups.value = (gRes.value as any[]) || []
  }
}

async function handleSave() {
  if (!props.space) return
  saving.value = true
  try {
    const patch: Partial<KbSpaceItem> = {
      name: name.value.trim() || props.space.name,
      description: description.value,
      default_publish_mode: defaultPublishMode.value,
      watermark_enabled: watermarkEnabled.value,
      allow_export: allowExport.value,
      allow_share: allowShare.value,
      is_archived: preset.value === 'archived',
    }
    if (props.space.space_type === 'global' || props.space.space_type === 'department') {
      if (preset.value === 'open') {
        patch.visibility = props.space.space_type === 'department' ? 'tenant_readonly' : 'tenant_open'
        patch.default_tenant_role = 'commenter'
      } else if (preset.value === 'members') {
        patch.visibility = props.space.space_type === 'department' ? 'dept_members' : 'space_members'
        patch.default_tenant_role = 'none'
      } else if (preset.value === 'private') {
        patch.visibility = 'space_members'
        patch.default_tenant_role = 'none'
      }
    }
    const updated = await knowledgeApi.updateSpace(props.space.id, patch)
    message.success('空间设置已保存')
    emit('updated', updated)
    emit('update:open', false)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存失败')
  } finally {
    saving.value = false
  }
}

async function handleAddMember() {
  if (!props.space || !newSubjectId.value) {
    message.warning('请选择要授权的对象')
    return
  }
  try {
    await knowledgeApi.setMember(props.space.id, {
      subject_type: newSubjectType.value,
      subject_id: newSubjectId.value,
      role: newRole.value,
      include_sub_depts: newIncludeSubDepts.value,
    })
    newSubjectId.value = undefined
    members.value = await knowledgeApi.listMembers(props.space.id)
    message.success('已添加授权')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '授权失败')
  }
}

async function handleRemoveMember(id: string) {
  if (!props.space) return
  try {
    await knowledgeApi.removeMember(props.space.id, id)
    members.value = members.value.filter((m) => m.id !== id)
    message.success('已移除授权')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '移除授权失败')
  }
}

watch(
  () => props.open,
  (val) => {
    if (val) void initData()
  },
)
</script>

<template>
  <a-modal
    :open="open"
    title="空间权限与设置"
    width="620px"
    :confirm-loading="saving"
    ok-text="保存设置"
    cancel-text="取消"
    @ok="handleSave"
    @cancel="emit('update:open', false)"
  >
    <a-form layout="vertical" v-if="space">
      <a-form-item label="空间名称">
        <a-input v-model:value="name" maxlength="120" />
      </a-form-item>
      <a-form-item label="空间简介">
        <a-input v-model:value="description" placeholder="一句话说明这个空间沉淀什么内容" />
      </a-form-item>

      <!-- 3 预设权限选择（项目空间由项目成员自动联动） -->
      <a-form-item v-if="space.space_type !== 'personal'" label="访问权限预设">
        <div v-if="space.space_type === 'project'" class="preset-tip">
          项目空间默认实时联动项目成员与项目可见性；您也可以在下方「高级」中追加跨组协作者，或将空间归档只读。
        </div>
        <a-radio-group v-model:value="preset" button-style="solid">
          <a-radio-button v-if="space.space_type !== 'project'" value="open">🌐 全员可读</a-radio-button>
          <a-radio-button value="members">👥 仅成员</a-radio-button>
          <a-radio-button v-if="space.space_type !== 'project'" value="private">🔒 私密</a-radio-button>
          <a-radio-button value="archived">📦 归档只读</a-radio-button>
        </a-radio-group>
      </a-form-item>

      <a-form-item label="默认发布方式">
        <a-radio-group v-model:value="defaultPublishMode">
          <a-radio value="auto">自动发布（推荐：退出编辑自动同步给读者与搜索）</a-radio>
          <a-radio value="manual">手动发布（适合制度规范：保存为草稿，需点发布才上线）</a-radio>
        </a-radio-group>
      </a-form-item>

      <!-- 高级选项折叠 -->
      <div class="adv-toggle" @click="showAdvanced = !showAdvanced">
        <span>{{ showAdvanced ? '▾ 收起' : '▸ 展开' }}高级设置（按人 / 部门 / 职能组细分授权与导出控制）</span>
      </div>

      <div v-if="showAdvanced" class="adv-box">
        <div class="adv-switches">
          <a-checkbox v-model:checked="watermarkEnabled">开启防泄密网页动态水印</a-checkbox>
          <a-checkbox v-model:checked="allowExport">允许成员导出文档</a-checkbox>
          <a-checkbox v-model:checked="allowShare">允许创建分享链接</a-checkbox>
        </div>

        <template v-if="space.space_type !== 'personal'">
          <div class="adv-sub-title">多主体批量授权（同一用户命中多条时按最高角色生效）</div>
          <div class="grant-row">
            <a-select v-model:value="newSubjectType" style="width: 96px" @change="newSubjectId = undefined">
              <a-select-option value="user">成员</a-select-option>
              <a-select-option value="department">部门</a-select-option>
              <a-select-option value="group">职能组</a-select-option>
            </a-select>
            <a-select
              v-model:value="newSubjectId"
              show-search
              option-filter-prop="label"
              placeholder="选择对象"
              style="flex: 1"
              :options="subjectOptions"
            />
            <a-select v-model:value="newRole" style="width: 112px">
              <a-select-option value="space_admin">空间管理员</a-select-option>
              <a-select-option value="editor">可编辑</a-select-option>
              <a-select-option value="commenter">可评论</a-select-option>
              <a-select-option value="viewer">仅只读</a-select-option>
            </a-select>
            <a-button type="primary" @click="handleAddMember"><PlusOutlined /></a-button>
          </div>
          <div v-if="newSubjectType === 'department'" style="margin: 6px 0 10px">
            <a-checkbox v-model:checked="newIncludeSubDepts">自动包含全部下级子部门</a-checkbox>
          </div>

          <div class="member-list">
            <div v-if="!members.length" class="member-empty">暂未添加额外授权条目</div>
            <div v-for="m in members" :key="m.id" class="member-row">
              <div>
                <a-tag>{{ SUBJECT_LABELS[m.subject_type] || m.subject_type }}</a-tag>
                <strong>{{ m.subject_name || m.subject_id }}</strong>
                <span v-if="m.subject_type === 'department' && m.include_sub_depts" class="sub-hint">（含子部门）</span>
              </div>
              <a-space>
                <a-tag color="blue">{{ ROLE_LABELS[m.role] || m.role }}</a-tag>
                <a-button type="text" danger size="small" @click="handleRemoveMember(m.id)"><DeleteOutlined /></a-button>
              </a-space>
            </div>
          </div>
        </template>
      </div>
    </a-form>
  </a-modal>
</template>

<style scoped>
.preset-tip {
  font-size: 12.5px;
  color: rgba(255, 255, 255, 0.55);
  margin-bottom: 8px;
}
.adv-toggle {
  color: #69b1ff;
  font-size: 13px;
  cursor: pointer;
  user-select: none;
  margin: 6px 0 10px;
}
.adv-box {
  padding: 12px;
  background: #1a1a1a;
  border: 1px solid #303030;
  border-radius: 8px;
}
.adv-switches {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  margin-bottom: 12px;
}
.adv-sub-title {
  font-size: 12.5px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.85);
  margin-bottom: 8px;
}
.grant-row {
  display: flex;
  gap: 8px;
  align-items: center;
}
.member-list {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 200px;
  overflow-y: auto;
}
.member-empty {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.45);
  text-align: center;
  padding: 10px;
}
.member-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 10px;
  background: #262626;
  border: 1px solid #383838;
  border-radius: 6px;
}
.sub-hint {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.48);
}
</style>
