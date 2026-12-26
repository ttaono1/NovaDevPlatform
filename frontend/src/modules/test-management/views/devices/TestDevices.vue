<script setup lang="ts">
/**
 * 测试设备台账与跨模块统一物理真机锁控制台（/testing/devices）
 * - QA 自主维护（不依赖系统设置权限），支持 Android / iOS / Hardware / Desktop
 * - 顶部宿主机执行能力条（Web Playwright / Chromium / 在线 Host Agent）
 * - 宿主机自动发现（支持 Host Agent 未升级时平滑降级提示）+ 手工登记（含零客户端 ADB/WDA 接入命令指引）
 * - 三跳连通诊断（平台 -> 宿主机 -> 远程端点/设备）+ 跨模块统一锁状态与强制解锁
 */
import { onMounted, reactive, ref } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  PlusOutlined,
  ReloadOutlined,
  ScanOutlined,
  ApiOutlined,
  UnlockOutlined,
  DeleteOutlined,
  EditOutlined,
  CopyOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
} from '@ant-design/icons-vue'
import { projectApi } from '@/api'
import { tmDeviceApi, type TestDeviceItem } from '@/api/testManagementApi'

const loading = ref(false)
const devices = ref<TestDeviceItem[]>([])
const projects = ref<Array<{ id: string; name: string }>>([])
const hostCaps = ref<any>({ servers: [], online_count: 0, web_headless_ready: false, web_headed_ready: false })

const filters = reactive({
  platform: undefined as string | undefined,
  scope: undefined as string | undefined,
  search: '',
})

// 登记/编辑弹窗
const modalOpen = ref(false)
const saving = ref(false)
const editingId = ref<string | null>(null)
const form = reactive({
  alias: '',
  platform: 'android' as 'android' | 'ios' | 'hardware' | 'desktop',
  model: '',
  os_version: '',
  device_uid: '',
  host_server_id: undefined as string | undefined,
  connection_uri: '',
  scope: 'shared' as 'shared' | 'personal',
  project_id: undefined as string | undefined,
  notes: '',
})

// 宿主机自动发现弹窗
const discoverOpen = ref(false)
const discoverHostId = ref<string | undefined>(undefined)
const discoverAutoReg = ref(true)
const discovering = ref(false)
const discoverResult = ref<any>(null)

// 三跳探活结果弹窗
const probeOpen = ref(false)
const probing = ref(false)
const probeResult = ref<any>(null)
const probeTitle = ref('')

const platformLabels: Record<string, string> = {
  android: '🤖 Android',
  ios: '🍎 iOS',
  hardware: '🔌 硬件/IoT',
  desktop: '💻 桌面端',
}

async function fetchAll() {
  loading.value = true
  try {
    const params: Record<string, any> = {}
    if (filters.platform) params.platform = filters.platform
    if (filters.scope) params.scope = filters.scope
    if (filters.search.trim()) params.search = filters.search.trim()
    const [devRes, capsRes, projRes]: any[] = await Promise.all([
      tmDeviceApi.list(params),
      tmDeviceApi.getHostCapabilities().catch(() => ({ servers: [] })),
      projectApi.list({ limit: 200 }).catch(() => []),
    ])
    devices.value = devRes?.items || []
    hostCaps.value = capsRes || { servers: [] }
    projects.value = Array.isArray(projRes) ? projRes : (projRes?.items || [])
    if (!discoverHostId.value && (hostCaps.value.servers || []).length > 0) {
      discoverHostId.value = hostCaps.value.servers[0].id
    }
  } catch {
    message.error('加载测试设备台账失败')
  } finally {
    loading.value = false
  }
}

function openCreate() {
  editingId.value = null
  form.alias = ''
  form.platform = 'android'
  form.model = ''
  form.os_version = ''
  form.device_uid = ''
  form.host_server_id = (hostCaps.value.servers || [])[0]?.id
  form.connection_uri = ''
  form.scope = 'shared'
  form.project_id = undefined
  form.notes = ''
  modalOpen.value = true
}

function openEdit(dev: TestDeviceItem) {
  editingId.value = dev.id
  form.alias = dev.alias
  form.platform = dev.platform
  form.model = dev.model || ''
  form.os_version = dev.os_version || ''
  form.device_uid = dev.device_uid
  form.host_server_id = dev.host_server_id || undefined
  form.connection_uri = dev.connection_uri || ''
  form.scope = dev.scope
  form.project_id = dev.project_id || undefined
  form.notes = dev.notes || ''
  modalOpen.value = true
}

async function handleSave() {
  if (!form.alias.trim() || !form.device_uid.trim()) {
    message.warning('请填写设备别名与设备唯一标识（ADB Serial / iOS UDID）')
    return
  }
  saving.value = true
  try {
    const payload = {
      alias: form.alias.trim(),
      platform: form.platform,
      model: form.model.trim() || null,
      os_version: form.os_version.trim() || null,
      device_uid: form.device_uid.trim(),
      host_server_id: form.host_server_id || null,
      connection_uri: form.connection_uri.trim() || null,
      scope: form.scope,
      project_id: form.project_id || null,
      notes: form.notes.trim() || null,
    }
    if (editingId.value) {
      await tmDeviceApi.update(editingId.value, payload)
      message.success('设备信息已更新')
    } else {
      await tmDeviceApi.create(payload)
      message.success('测试设备已登记')
    }
    modalOpen.value = false
    fetchAll()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存设备失败')
  } finally {
    saving.value = false
  }
}

async function handleDiscover() {
  if (!discoverHostId.value) {
    message.warning('请先选择一台在线宿主机')
    return
  }
  discovering.value = true
  discoverResult.value = null
  try {
    discoverResult.value = await tmDeviceApi.discover({
      server_id: discoverHostId.value,
      auto_register: discoverAutoReg.value,
    })
    if (discoverResult.value?.supported) {
      message.success(`扫描完成：发现 ${discoverResult.value.devices?.length || 0} 台设备`)
      fetchAll()
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '宿主机扫描失败')
  } finally {
    discovering.value = false
  }
}

async function handleProbe(dev: TestDeviceItem) {
  probeTitle.value = `${dev.alias} (${dev.device_uid})`
  probeResult.value = null
  probeOpen.value = true
  probing.value = true
  try {
    probeResult.value = await tmDeviceApi.probeDevice(dev.id)
    fetchAll()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '连通性测试失败')
  } finally {
    probing.value = false
  }
}

async function handleProbeDraft() {
  if (!form.device_uid.trim() && !form.connection_uri.trim() && !form.host_server_id) {
    message.warning('请至少填写设备标识、远程连接地址或绑定执行宿主机后再测试连接')
    return
  }
  probeTitle.value = `${form.alias.trim() || '新建设备'} (${form.device_uid.trim() || form.connection_uri.trim() || '宿主机'})`
  probeResult.value = null
  probeOpen.value = true
  probing.value = true
  try {
    probeResult.value = await tmDeviceApi.probeRaw({
      host_server_id: form.host_server_id || null,
      platform: form.platform,
      device_uid: form.device_uid.trim() || 'draft',
      connection_uri: form.connection_uri.trim() || null,
    })
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '连通性测试失败')
  } finally {
    probing.value = false
  }
}

function openDiscoverModal() {
  discoverResult.value = null
  discoverOpen.value = true
}

function handleForceUnlock(dev: TestDeviceItem) {
  Modal.confirm({
    title: `强制释放设备「${dev.alias}」的跨模块物理锁？`,
    content: `当前占用方：${dev.lock_info?.holder || '未知任务'}。释放后其他测试任务可立即申请该真机。`,
    okType: 'danger',
    okText: '强制解锁',
    onOk: async () => {
      await tmDeviceApi.forceUnlock(dev.id)
      message.success('已释放设备物理锁')
      fetchAll()
    },
  })
}

function handleDelete(dev: TestDeviceItem) {
  Modal.confirm({
    title: `确认删除设备「${dev.alias}」？`,
    okType: 'danger',
    onOk: async () => {
      await tmDeviceApi.delete(dev.id)
      message.success('设备已删除')
      fetchAll()
    },
  })
}

async function copyCmd(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    message.success('已复制命令')
  } catch {
    message.info(text)
  }
}

onMounted(fetchAll)
</script>

<template>
  <div class="tm-devices-page">
    <div class="page-head">
      <div>
        <h2>测试设备台账</h2>
        <p class="sub-desc">QA 自主维护实体真机与远程端点，支持 Android/iOS 三跳连通诊断及跨模块统一物理设备排他锁</p>
      </div>
      <div class="head-actions">
        <a-button @click="fetchAll"><ReloadOutlined /> 刷新</a-button>
        <a-button @click="openDiscoverModal"><ScanOutlined /> 宿主机扫描发现</a-button>
        <a-button type="primary" @click="openCreate"><PlusOutlined /> 手动登记设备</a-button>
      </div>
    </div>

    <!-- 宿主机 Web / 自动化能力栏 -->
    <div class="host-cap-bar">
      <span class="cap-title">🖥️ 执行宿主机能力：</span>
      <a-tag v-if="hostCaps.web_headless_ready" color="green">Web 无头就绪</a-tag>
      <a-tag v-if="hostCaps.web_headed_ready" color="blue">Web 有头可视化</a-tag>
      <span v-if="!(hostCaps.servers || []).length" class="cap-empty">当前暂无已注册 AI 执行宿主机（仍可手工登记个人测试机）</span>
      <div v-else class="host-pills">
        <div v-for="h in hostCaps.servers" :key="h.id" class="host-pill">
          <a-badge :status="h.online ? 'success' : 'error'" />
          <b>{{ h.name }}</b>
          <span class="host-addr">{{ h.host }}</span>
          <a-tag v-if="h.online" color="green">在线</a-tag>
          <a-tag v-else color="default">离线</a-tag>
        </div>
      </div>
    </div>

    <!-- 筛选条 -->
    <div class="filter-bar">
      <a-radio-group v-model:value="filters.platform" button-style="solid" @change="fetchAll">
        <a-radio-button :value="undefined">全部端别</a-radio-button>
        <a-radio-button value="android">🤖 Android</a-radio-button>
        <a-radio-button value="ios">🍎 iOS</a-radio-button>
        <a-radio-button value="hardware">🔌 硬件</a-radio-button>
        <a-radio-button value="desktop">💻 桌面</a-radio-button>
      </a-radio-group>
      <a-select
        v-model:value="filters.scope"
        placeholder="共享范围"
        style="width: 130px"
        allow-clear
        @change="fetchAll"
      >
        <a-select-option value="shared">团队共享</a-select-option>
        <a-select-option value="personal">个人专属</a-select-option>
      </a-select>
      <a-input-search
        v-model:value="filters.search"
        placeholder="搜索设备别名 / 型号 / 序列号"
        style="width: 260px"
        allow-clear
        @search="fetchAll"
      />
    </div>

    <!-- 设备列表 -->
    <a-table
      :data-source="devices"
      :loading="loading"
      row-key="id"
      :pagination="{ pageSize: 20 }"
    >
      <a-table-column title="设备别名 / 型号" :width="220">
        <template #default="{ record }">
          <div class="dev-main">
            <strong>{{ record.alias }}</strong>
            <span class="dev-sub">{{ record.model || '未填型号' }} {{ record.os_version ? `· ${record.os_version}` : '' }}</span>
          </div>
        </template>
      </a-table-column>
      <a-table-column title="平台" data-index="platform" :width="110">
        <template #default="{ text }">
          <a-tag color="blue">{{ platformLabels[text] || text }}</a-tag>
        </template>
      </a-table-column>
      <a-table-column title="设备唯一标识 / 连接地址" :width="240">
        <template #default="{ record }">
          <div class="uid-cell">
            <code>{{ record.device_uid }}</code>
            <span v-if="record.connection_uri" class="uri-txt">{{ record.connection_uri }}</span>
          </div>
        </template>
      </a-table-column>
      <a-table-column title="在线状态" data-index="status" :width="110">
        <template #default="{ text }">
          <a-badge
            :status="text === 'online' ? 'success' : text === 'offline' ? 'error' : 'default'"
            :text="text === 'online' ? '在线' : text === 'offline' ? '离线' : '仅登记'"
          />
        </template>
      </a-table-column>
      <a-table-column title="物理锁占用态" :width="220">
        <template #default="{ record }">
          <div v-if="record.lock_info?.locked" class="lock-cell">
            <a-tag color="red">🔒 占用中</a-tag>
            <span class="lock-holder">{{ record.lock_info.holder }}</span>
          </div>
          <a-tag v-else color="green">空闲可用</a-tag>
        </template>
      </a-table-column>
      <a-table-column title="归属 / 保管人" :width="140">
        <template #default="{ record }">
          <a-tag :color="record.scope === 'shared' ? 'geekblue' : 'purple'">
            {{ record.scope === 'shared' ? '团队共享' : '个人专属' }}
          </a-tag>
          <span v-if="record.custodian" class="cust-name">{{ record.custodian.full_name || record.custodian.username }}</span>
        </template>
      </a-table-column>
      <a-table-column title="操作" :width="230" fixed="right">
        <template #default="{ record }">
          <a-space size="small">
            <a-button size="small" @click="handleProbe(record)"><ApiOutlined /> 探活</a-button>
            <a-button
              v-if="record.lock_info?.locked"
              size="small"
              danger
              @click="handleForceUnlock(record)"
            >
              <UnlockOutlined /> 解锁
            </a-button>
            <a-button size="small" type="text" @click="openEdit(record)"><EditOutlined /></a-button>
            <a-button size="small" type="text" danger @click="handleDelete(record)"><DeleteOutlined /></a-button>
          </a-space>
        </template>
      </a-table-column>
    </a-table>

    <!-- 登记/编辑弹窗 -->
    <a-modal
      v-model:open="modalOpen"
      :title="editingId ? '编辑测试设备' : '手动登记测试设备'"
      width="680px"
      :confirm-loading="saving"
      @ok="handleSave"
    >
      <a-form layout="vertical">
        <div class="form-row-2">
          <a-form-item label="设备别名" required>
            <a-input v-model:value="form.alias" placeholder="例如：小米 14 测试机 #01" />
          </a-form-item>
          <a-form-item label="设备平台" required>
            <a-select v-model:value="form.platform">
              <a-select-option value="android">🤖 Android</a-select-option>
              <a-select-option value="ios">🍎 iOS</a-select-option>
              <a-select-option value="hardware">🔌 硬件 / IoT</a-select-option>
              <a-select-option value="desktop">💻 桌面端</a-select-option>
            </a-select>
          </a-form-item>
        </div>

        <div class="form-row-2">
          <a-form-item label="设备唯一标识 (ADB Serial / iOS UDID)" required>
            <a-input
              v-model:value="form.device_uid"
              :disabled="Boolean(editingId)"
              placeholder="如 192.168.1.50:5555 或 00008110-xxxx"
            />
          </a-form-item>
          <a-form-item label="远程连接地址（可选，零客户端直连）">
            <a-input v-model:value="form.connection_uri" placeholder="如 tcp://192.168.0.120:5037 或 http://192.168.0.120:8100" />
          </a-form-item>
        </div>

        <div class="form-row-3">
          <a-form-item label="机型">
            <a-input v-model:value="form.model" placeholder="iPhone 15 Pro / Pixel 8" />
          </a-form-item>
          <a-form-item label="系统版本">
            <a-input v-model:value="form.os_version" placeholder="iOS 17.5 / Android 14" />
          </a-form-item>
          <a-form-item label="共享范围">
            <a-select v-model:value="form.scope">
              <a-select-option value="shared">团队共享</a-select-option>
              <a-select-option value="personal">个人专属</a-select-option>
            </a-select>
          </a-form-item>
        </div>

        <div class="form-row-2">
          <a-form-item label="绑定执行宿主机（可选）">
            <a-select v-model:value="form.host_server_id" allow-clear placeholder="留空表示仅台账登记">
              <a-select-option v-for="h in (hostCaps.servers || [])" :key="h.id" :value="h.id">
                {{ h.name }} ({{ h.host }})
              </a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="归属项目（可选）">
            <a-select v-model:value="form.project_id" allow-clear placeholder="公共设备可留空">
              <a-select-option v-for="p in projects" :key="p.id" :value="p.id">{{ p.name }}</a-select-option>
            </a-select>
          </a-form-item>
        </div>

        <a-form-item label="备注">
          <a-textarea v-model:value="form.notes" :rows="2" placeholder="分辨率、特殊账号、摆放工位等" />
        </a-form-item>

        <div style="margin-bottom: 12px; display: flex; justify-content: flex-end">
          <a-button :loading="probing" @click="handleProbeDraft">
            <ApiOutlined /> 🩺 测试连接（三跳诊断）
          </a-button>
        </div>

        <!-- 零客户端远程接入指引 -->
        <a-collapse ghost>
          <a-collapse-panel key="guide" header="📖 个人工位零客户端共享真机（ADB / iOS WDA）接入命令">
            <div class="guide-box">
              <div class="cmd-item">
                <span>Android 局域网暴露 ADB Server（工位机插线执行）：</span>
                <div class="cmd-row">
                  <code>adb -a -P 5037 nodaemon server</code>
                  <a-button size="small" type="text" @click="copyCmd('adb -a -P 5037 nodaemon server')"><CopyOutlined /></a-button>
                </div>
              </div>
              <div class="cmd-item">
                <span>iOS 局域网暴露 WDA（安装 tidevice 后执行）：</span>
                <div class="cmd-row">
                  <code>tidevice -u &lt;UDID&gt; wdaproxy -B com.facebook.WebDriverAgentRunner.xctrunner --port 8100</code>
                  <a-button size="small" type="text" @click="copyCmd('tidevice -u <UDID> wdaproxy -B com.facebook.WebDriverAgentRunner.xctrunner --port 8100')"><CopyOutlined /></a-button>
                </div>
              </div>
            </div>
          </a-collapse-panel>
        </a-collapse>
      </a-form>
    </a-modal>

    <!-- 宿主机扫描发现弹窗 -->
    <a-modal
      v-model:open="discoverOpen"
      title="从执行宿主机自动扫描直连真机"
      :confirm-loading="discovering"
      ok-text="立即扫描"
      @ok="handleDiscover"
    >
      <a-form layout="vertical">
        <a-form-item label="选择目标宿主机" required>
          <a-select v-model:value="discoverHostId" placeholder="选择一台在线宿主机">
            <a-select-option v-for="h in (hostCaps.servers || [])" :key="h.id" :value="h.id">
              {{ h.name }} ({{ h.host }}) {{ h.online ? '· 在线' : '· 离线' }}
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item>
          <a-checkbox v-model:checked="discoverAutoReg">扫描到新设备后自动登记至设备台账</a-checkbox>
        </a-form-item>
      </a-form>

      <div v-if="discoverResult" class="discover-res">
        <a-alert
          v-if="!discoverResult.supported"
          type="warning"
          show-icon
          :message="discoverResult.message || '当前宿主机 Agent 暂未启用 devices.list 自动发现，请使用「手动登记设备」录入'"
        />
        <a-alert
          v-else
          type="success"
          show-icon
          :message="`扫描成功：发现 ${discoverResult.devices?.length || 0} 台设备${discoverResult.registered_count ? `，新增登记 ${discoverResult.registered_count} 台` : ''}`"
        />
      </div>
    </a-modal>

    <!-- 三跳连通诊断弹窗 -->
    <a-modal v-model:open="probeOpen" :title="`三跳连通性诊断 · ${probeTitle}`" :footer="null" width="560px">
      <a-spin :spinning="probing">
        <div v-if="probeResult" class="probe-list">
          <div v-for="(hop, idx) in (probeResult.steps || [])" :key="idx" class="hop-row">
            <CheckCircleOutlined v-if="hop.ok" style="color: #52c41a; font-size: 16px" />
            <CloseCircleOutlined v-else style="color: #ff4d4f; font-size: 16px" />
            <div>
              <div class="hop-name">第 {{ Number(idx) + 1 }} 跳 · {{ hop.title }}</div>
              <div class="hop-detail">{{ hop.detail }}</div>
            </div>
          </div>
          <a-alert
            style="margin-top: 12px"
            :type="probeResult.ok ? 'success' : 'warning'"
            show-icon
            :message="probeResult.ok ? '链路诊断通过，可用于 AI 自动执行' : '当前链路未完全就绪，请参考上方失败跳点排查'"
          />
        </div>
      </a-spin>
    </a-modal>
  </div>
</template>

<style scoped>
.tm-devices-page {
  flex: 1;
  min-height: 0;
  height: 100%;
  overflow-y: auto;
  padding: 20px 24px;
}
.page-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 14px;
  gap: 12px;
}
.page-head h2 {
  margin: 0 0 4px;
  font-size: 20px;
}
.sub-desc {
  margin: 0;
  opacity: 0.72;
  font-size: 13px;
}
.head-actions {
  display: flex;
  gap: 8px;
}
.host-cap-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  padding: 10px 14px;
  border-radius: 10px;
  margin-bottom: 14px;
  background: rgba(22, 119, 255, 0.06);
  border: 1px solid rgba(22, 119, 255, 0.22);
}
.cap-title {
  font-weight: 600;
  font-size: 13px;
}
.cap-empty {
  font-size: 12.5px;
  opacity: 0.72;
}
.host-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.host-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 10px;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.05);
  border: 1px solid rgba(140, 149, 159, 0.2);
  font-size: 12.5px;
}
.host-addr {
  opacity: 0.65;
  font-family: monospace;
}
.filter-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 14px;
  align-items: center;
}
.dev-main {
  display: flex;
  flex-direction: column;
}
.dev-sub {
  font-size: 12px;
  opacity: 0.68;
}
.uid-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.uri-txt {
  font-size: 11.5px;
  opacity: 0.7;
  font-family: monospace;
}
.lock-cell {
  display: flex;
  align-items: center;
  gap: 6px;
}
.lock-holder {
  font-size: 12px;
  opacity: 0.8;
}
.cust-name {
  font-size: 12px;
  opacity: 0.78;
}
.form-row-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
.form-row-3 {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  gap: 12px;
}
.guide-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
  font-size: 12.5px;
}
.cmd-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 10px;
  margin-top: 4px;
  border-radius: 6px;
  background: rgba(0, 0, 0, 0.25);
  font-family: monospace;
}
.probe-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.hop-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px;
  border-radius: 8px;
  border: 1px solid rgba(140, 149, 159, 0.22);
}
.hop-name {
  font-weight: 600;
}
.hop-detail {
  font-size: 12.5px;
  opacity: 0.78;
}
</style>
