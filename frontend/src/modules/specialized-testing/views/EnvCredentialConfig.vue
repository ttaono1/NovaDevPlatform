<!--
专项测试的环境凭证配置

专项测试不自带 env(test/prod)+区域 的硬编码密钥表，签名用的 base_url/app_key/secret_key
都从「接口测试」已经配置好的环境变量里选。不同项目变量命名不一样（比如 secret_key
可能叫 secretKey/sign_secret），所以选完环境后还要让用户手动指定"哪个变量对应哪个角色"，
不能靠固定变量名硬匹配。

E2EE 证书变量同理不能靠固定名字猜——证书内容本身也已经挪进「接口测试 → 环境变量」页面
右侧的"证书变量"区域直接上传管理（一个环境可以配多个证书变量，每个下面能传多份证书、
设默认）。选完证书变量后，若这个变量下不止一份证书，再进一步选具体用哪一份（默认预选
该变量的默认证书，只有一份时也会显式选中并展示出来，而不是隐式生效）。
-->
<template>
  <a-collapse v-model:activeKey="activeKeys" class="env-credential-config">
    <a-collapse-panel key="config">
      <template #header>
        环境凭证配置
        <a-tag v-if="environmentId && envName" color="blue" style="margin-left: 8px">{{ envName }}</a-tag>
        <a-tooltip :title="variableTip">
          <InfoCircleOutlined style="margin-left: 6px; color: #1677ff" />
        </a-tooltip>
      </template>

      <a-form-item label="环境（来自「接口测试 → 环境变量」）">
        <EnvironmentSelector v-model="environmentId" width="100%" @change="handleEnvChange" />
      </a-form-item>

      <a-row v-if="environmentId" :gutter="8">
        <a-col :span="8">
          <a-form-item label="base_url 对应变量">
            <a-select v-model:value="baseUrlVar" placeholder="选择变量" style="width: 100%">
              <a-select-option v-for="k in varKeys" :key="k" :value="k">{{ k }}</a-select-option>
            </a-select>
          </a-form-item>
        </a-col>
        <a-col :span="8">
          <a-form-item label="app_key(签名) 对应变量">
            <a-select v-model:value="appKeyVar" placeholder="选择变量" style="width: 100%">
              <a-select-option v-for="k in varKeys" :key="k" :value="k">{{ k }}</a-select-option>
            </a-select>
          </a-form-item>
        </a-col>
        <a-col :span="8">
          <a-form-item label="secret_key(签名) 对应变量">
            <a-select v-model:value="secretKeyVar" placeholder="选择变量" style="width: 100%">
              <a-select-option v-for="k in varKeys" :key="k" :value="k">{{ k }}</a-select-option>
            </a-select>
          </a-form-item>
        </a-col>
      </a-row>

      <a-row v-if="environmentId && e2ee" :gutter="8">
        <a-col :span="8">
          <a-form-item label="E2EE 证书变量">
            <a-select
              v-model:value="certVariableKey"
              placeholder="选择证书变量"
              style="width: 100%"
              @change="handleCertVariableChange"
            >
              <a-select-option v-for="g in certGroups" :key="g.variable_key" :value="g.variable_key">
                {{ g.variable_key }}（{{ g.certs.length }} 个证书）
              </a-select-option>
            </a-select>
            <a-typography-text v-if="!certGroups.length" type="secondary" style="font-size: 12px">
              该环境还没配置证书变量，请先去「接口测试 → 环境变量」右侧的"证书变量"区域上传
            </a-typography-text>
          </a-form-item>
        </a-col>
        <a-col :span="8" v-if="currentCerts.length">
          <a-form-item label="证书">
            <a-select v-model:value="certId" placeholder="选择证书" style="width: 100%">
              <a-select-option v-for="c in currentCerts" :key="c.id" :value="c.id">
                {{ c.filename }}{{ c.is_default ? '（默认）' : '' }}
              </a-select-option>
            </a-select>
          </a-form-item>
        </a-col>
      </a-row>
    </a-collapse-panel>
  </a-collapse>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { InfoCircleOutlined } from '@ant-design/icons-vue'
import EnvironmentSelector from '@/components/common/EnvironmentSelector.vue'
import { environmentApi } from '@/modules/api-testing/api/apiTestApi'

const props = defineProps<{ e2ee?: boolean }>()

const environmentId = defineModel<string | undefined>('environmentId')
const baseUrlVar = defineModel<string | undefined>('baseUrlVar')
const appKeyVar = defineModel<string | undefined>('appKeyVar')
const secretKeyVar = defineModel<string | undefined>('secretKeyVar')
const certVariableKey = defineModel<string | undefined>('certVariableKey')
const certId = defineModel<string | undefined>('certId')

const emit = defineEmits<{
  variables: [vars: Record<string, string>]
}>()

const activeKeys = ref(['config'])
const envName = ref('')

const variableTip = '专项测试需要从选中环境的变量里读取 3 个值：请求地址(base_url)、签名用的 app_key、'
  + '签名用的 secret_key（这是被测接口网关做 HMAC 签名要用的密钥，不是 NovaDev 自己的账号）。'
  + '选好环境后，请分别指定这三个角色对应你环境里的哪个变量。E2EE 证书变量现在直接在'
  + '「接口测试 → 环境变量」页面右侧为该环境配置。'

const varKeys = ref<string[]>([])

interface CertItem { id: string; filename: string; is_default: boolean; size: number }
interface CertGroup { variable_key: string; certs: CertItem[] }
const certGroups = ref<CertGroup[]>([])

const currentCerts = computed(() => {
  return certGroups.value.find(g => g.variable_key === certVariableKey.value)?.certs || []
})

// 选中一个证书变量后，总是显式选中一份具体证书（优先该变量的默认证书），哪怕这个
// 变量下只有一份证书也要真的选中并展示出来，不能只隐式生效让用户看不出选了哪个。
function handleCertVariableChange(key: string) {
  const g = certGroups.value.find(g => g.variable_key === key)
  certId.value = (g?.certs.find(c => c.is_default) || g?.certs[0])?.id
}

async function fetchCertGroups(envId: string) {
  try {
    const res: any = await environmentApi.listCertVariables(envId)
    certGroups.value = res || []
  } catch {
    certGroups.value = []
  }
  if (!certVariableKey.value && certGroups.value.length === 1) {
    certVariableKey.value = certGroups.value[0].variable_key
  }
  if (certVariableKey.value && !certId.value) {
    handleCertVariableChange(certVariableKey.value)
  }
}

watch(() => props.e2ee, (on) => {
  if (on && environmentId.value) fetchCertGroups(environmentId.value)
  if (!on) certGroups.value = []
})

function handleEnvChange(env: { id: string; name: string; variables: Record<string, string> } | null) {
  if (!env) {
    varKeys.value = []
    certGroups.value = []
    envName.value = ''
    emit('variables', {})
    return
  }
  envName.value = env.name
  varKeys.value = Object.keys(env.variables)
  emit('variables', env.variables)
  // 智能预选：变量列表里刚好有同名的就预选上，没有则留空需要用户手选
  if (!baseUrlVar.value && varKeys.value.includes('base_url')) baseUrlVar.value = 'base_url'
  if (!appKeyVar.value && varKeys.value.includes('app_key')) appKeyVar.value = 'app_key'
  if (!secretKeyVar.value && varKeys.value.includes('secret_key')) secretKeyVar.value = 'secret_key'
  certVariableKey.value = undefined
  certId.value = undefined
  if (props.e2ee) fetchCertGroups(env.id)
}
</script>

<style scoped>
.env-credential-config {
  margin-bottom: 8px;
}
</style>
