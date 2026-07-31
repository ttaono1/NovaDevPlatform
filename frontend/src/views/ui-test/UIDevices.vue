<!--
  设备管理页（审计缺口补充）

  之前 Android UDID / iOS WDA 地址只能写死在 Worker 自己的 .env 里，没有统一管理入口，
  也没法支持"一个 Worker 管理多台设备、按需分配"。这里是纯粹的设备注册表 CRUD——
  跟 UIAgents.vue（管理的是 Worker 进程）是两个不同的东西：这里登记的是物理设备
  （手机/模拟器），每台设备要归属到某个 Agent（这台设备物理上只有那个 Agent 能连到）。

  实时占用状态（现在哪个执行正占着这台设备）不在这个页面展示——那是 Redis 里的瞬时
  状态，见 backend/app/modules/ui_automation/agent_service.py 的设备占用方法，这里
  只管"注册表"这一层。
-->
<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { message, Modal } from 'ant-design-vue'
import { MobileOutlined, PlusOutlined, EditOutlined, DeleteOutlined } from '@ant-design/icons-vue'
import { uiDeviceApi, uiAgentApi } from '@/api'
import { useUserStore } from '@/stores/user'

const userStore = useUserStore()

interface Device {
  id: string
  name: string
  platform: 'android' | 'ios'
  identifier: string
  config: Record<string, any>
  agent_id: string
  concurrency_limit: number
  is_enabled: boolean
}

const platformOptions = [
  { label: 'Android', value: 'android' },
  { label: 'iOS', value: 'ios' },
]

const devices = ref<Device[]>([])
const agentOptions = ref<{ label: string; value: string }[]>([])
const loading = ref(false)

const modalVisible = ref(false)
const isCreating = ref(false)
const saving = ref(false)
const editForm = ref<{
  id: string
  name: string
  platform: 'android' | 'ios'
  agent_id: string | undefined
  udid: string
  wda_host: string
  wda_port: number
  concurrency_limit: number
  is_enabled: boolean
}>({
  id: '', name: '', platform: 'android', agent_id: undefined,
  udid: '', wda_host: '', wda_port: 8100, concurrency_limit: 1, is_enabled: true,
})

function agentLabel(agentId: string): string {
  return agentOptions.value.find(a => a.value === agentId)?.label || agentId.slice(0, 8)
}

async function loadDevices() {
  loading.value = true
  try {
    devices.value = await uiDeviceApi.list()
  } catch {
    message.error('加载设备列表失败')
  } finally {
    loading.value = false
  }
}

async function loadAgentOptions() {
  try {
    // 历史记录（含离线）比只查在线更适合这里——登记设备时 Agent 不一定正好在线，
    // 不应该因为 Worker 这会儿没开着就没法选它
    const agents: any[] = await uiAgentApi.listHistory({ page: 1, page_size: 100 })
    // 优先显示管理员设置的别名（alias）——Worker 自报的 name 很多时候是机器名/默认值，
    // 多台设备摆一起分不清哪个是哪个；没设置别名的才回退显示 name
    agentOptions.value = agents.map((a: any) => ({ label: `${a.alias || a.name} (${a.agent_id.slice(0, 8)}...)`, value: a.agent_id }))
  } catch {
    // Agent 列表加载失败不影响设备列表主流程，静默即可，下拉框会是空的
  }
}

function handleCreate() {
  isCreating.value = true
  editForm.value = {
    id: '', name: '', platform: 'android', agent_id: undefined,
    udid: '', wda_host: '', wda_port: 8100, concurrency_limit: 1, is_enabled: true,
  }
  modalVisible.value = true
}

function handleEdit(device: Device) {
  isCreating.value = false
  editForm.value = {
    id: device.id,
    name: device.name,
    platform: device.platform,
    agent_id: device.agent_id,
    udid: device.config?.udid || '',
    wda_host: device.config?.wda_host || '',
    wda_port: device.config?.wda_port || 8100,
    concurrency_limit: device.concurrency_limit,
    is_enabled: device.is_enabled,
  }
  modalVisible.value = true
}

async function handleSave() {
  if (!editForm.value.name.trim()) { message.warning('请输入设备名称'); return }
  if (!editForm.value.agent_id) { message.warning('请选择这台设备归属哪个 Agent'); return }
  const config = editForm.value.platform === 'android'
    ? { udid: editForm.value.udid.trim() }
    : { wda_host: editForm.value.wda_host.trim(), wda_port: editForm.value.wda_port }
  if (editForm.value.platform === 'android' && !config.udid) { message.warning('请输入 Android 设备 UDID'); return }
  if (editForm.value.platform === 'ios' && !(config as any).wda_host) { message.warning('请输入 iOS WebDriverAgent 地址'); return }

  saving.value = true
  try {
    const payload = {
      name: editForm.value.name,
      platform: editForm.value.platform,
      agent_id: editForm.value.agent_id,
      config,
      concurrency_limit: editForm.value.concurrency_limit,
      is_enabled: editForm.value.is_enabled,
    }
    if (isCreating.value) {
      await uiDeviceApi.create(payload)
      message.success('设备创建成功')
    } else {
      await uiDeviceApi.update(editForm.value.id, payload)
      message.success('设备更新成功')
    }
    modalVisible.value = false
    await loadDevices()
  } catch (e: any) {
    message.error('保存失败: ' + (e?.response?.data?.detail || e?.message || ''))
  } finally {
    saving.value = false
  }
}

function handleDelete(device: Device) {
  Modal.confirm({
    title: '删除设备',
    content: `确定删除设备「${device.name}」？删除后正在跑的执行不受影响，但新执行不会再分配到这台设备。`,
    okType: 'danger',
    async onOk() {
      try {
        await uiDeviceApi.delete(device.id)
        message.success('已删除')
        await loadDevices()
      } catch {
        message.error('删除失败')
      }
    },
  })
}

onMounted(async () => {
  await Promise.all([loadDevices(), loadAgentOptions()])
})
</script>

<template>
  <div class="ui-devices">
    <div class="page-header">
      <div class="header-title">
        <MobileOutlined class="header-icon" />
        <div>
          <h2>设备管理</h2>
          <p class="header-desc">移动端物理设备注册表，Android/iOS 场景执行时按平台 + 归属 Agent 动态分配设备</p>
        </div>
      </div>
      <a-button type="primary" v-if="userStore.hasPermission('ui:device:edit')" @click="handleCreate"><PlusOutlined /> 登记设备</a-button>
    </div>

    <a-spin :spinning="loading">
      <a-empty v-if="!devices.length && !loading" description="暂无设备，点右上角「登记设备」开始" style="margin-top: 60px" />
      <a-table v-else :data-source="devices" :pagination="false" row-key="id" size="middle">
        <a-table-column title="名称" data-index="name" />
        <a-table-column title="平台" data-index="platform" :width="90">
          <template #default="{ record }">
            <a-tag :color="record.platform === 'android' ? 'green' : 'blue'">{{ record.platform }}</a-tag>
          </template>
        </a-table-column>
        <a-table-column title="连接标识" data-index="identifier">
          <template #default="{ record }"><span class="mono">{{ record.identifier }}</span></template>
        </a-table-column>
        <a-table-column title="归属 Agent" :width="220">
          <template #default="{ record }"><span class="mono">{{ agentLabel(record.agent_id) }}</span></template>
        </a-table-column>
        <a-table-column title="并发上限" data-index="concurrency_limit" :width="90" />
        <a-table-column title="状态" :width="90">
          <template #default="{ record }">
            <a-badge :color="record.is_enabled ? '#52c41a' : '#8c8c8c'" :text="record.is_enabled ? '启用' : '禁用'" />
          </template>
        </a-table-column>
        <a-table-column title="操作" :width="120">
          <template #default="{ record }">
            <template v-if="userStore.hasPermission('ui:device:edit')">
              <a-button type="link" size="small" @click="handleEdit(record)"><EditOutlined /></a-button>
              <a-button type="link" size="small" danger @click="handleDelete(record)"><DeleteOutlined /></a-button>
            </template>
          </template>
        </a-table-column>
      </a-table>
    </a-spin>

    <a-modal
      v-model:open="modalVisible"
      :title="isCreating ? '登记设备' : '编辑设备'"
      :confirm-loading="saving"
      @ok="handleSave"
    >
      <a-form layout="vertical">
        <a-row :gutter="16">
          <a-col :span="14">
            <a-form-item label="设备名称" required>
              <a-input v-model:value="editForm.name" placeholder="如：测试机-Pixel7" />
            </a-form-item>
          </a-col>
          <a-col :span="10">
            <a-form-item label="平台" required>
              <a-select v-model:value="editForm.platform" :options="platformOptions" />
            </a-form-item>
          </a-col>
        </a-row>
        <a-form-item label="归属 Agent" required>
          <a-select
            v-model:value="editForm.agent_id"
            :options="agentOptions"
            placeholder="这台设备物理上只有哪个 Agent（Worker 进程）能连到"
            show-search
            :filter-option="(input: string, option: any) => option.label.toLowerCase().includes(input.toLowerCase())"
          />
        </a-form-item>
        <a-form-item v-if="editForm.platform === 'android'" label="UDID" required>
          <a-input v-model:value="editForm.udid" placeholder="adb devices 输出里的设备 ID" style="font-family: monospace" />
        </a-form-item>
        <a-row v-else :gutter="16">
          <a-col :span="16">
            <a-form-item label="WebDriverAgent 地址" required>
              <a-input v-model:value="editForm.wda_host" placeholder="localhost" style="font-family: monospace" />
            </a-form-item>
          </a-col>
          <a-col :span="8">
            <a-form-item label="端口">
              <a-input-number v-model:value="editForm.wda_port" :min="1" :max="65535" style="width: 100%" />
            </a-form-item>
          </a-col>
        </a-row>
        <a-row :gutter="16">
          <a-col :span="12">
            <a-form-item label="并发上限">
              <a-input-number v-model:value="editForm.concurrency_limit" :min="1" style="width: 100%" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="启用状态">
              <a-switch v-model:checked="editForm.is_enabled" />
            </a-form-item>
          </a-col>
        </a-row>
      </a-form>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.ui-devices {
  height: 100%;
  overflow-y: auto;
  padding-bottom: 24px;

  .page-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    margin-bottom: 20px;

    .header-title {
      display: flex;
      align-items: center;
      gap: 12px;

      .header-icon { font-size: 28px; color: #52c41a; background: rgba(82, 196, 26, 0.1); padding: 10px; border-radius: 10px; }
      h2 { margin: 0; font-size: 20px; font-weight: 600; }
      .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
    }
  }

  .mono { font-family: monospace; font-size: 12px; }
}
</style>
