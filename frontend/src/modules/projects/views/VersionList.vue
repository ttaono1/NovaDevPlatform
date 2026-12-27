<script setup lang="ts">
/**
 * 全局版本管理与跨项目发版日历（VersionList.vue）
 *
 * 升级：支持「列表视图」与「跨项目月度发版日历视图（Release Calendar）」双切，
 * 一眼防范全平台多项目同日撞车上线，并支持直达版本门禁体检与所属项目工作台。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  CalendarOutlined,
  CopyOutlined,
  DeleteOutlined,
  EditOutlined,
  LeftOutlined,
  PlusOutlined,
  RightOutlined,
  SafetyCertificateOutlined,
  TableOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { useProjectStore } from '@/stores/project'
import { useUserStore } from '@/stores/user'
import type { Version } from '@/types'
import { projectWorkspaceApi } from '@/modules/projects/api/projectApi'

const router = useRouter()
const projectStore = useProjectStore()
const userStore = useUserStore()

const loading = ref(false)
const versions = ref<Version[]>([])
const calendarItems = ref<any[]>([])
const viewMode = ref<'table' | 'calendar'>('table')
const filterProjectId = ref<string | undefined>(undefined)
const calMonth = ref(dayjs().startOf('month'))

// 新建/编辑弹窗
const modalVisible = ref(false)
const isEditing = ref(false)
const editingWasPublished = ref(false)
const formModel = ref<any>({
  id: '',
  version_number: '',
  version_name: '',
  project_id: '',
  product_name: '',
  target_release_date: '',
  git_tag: '',
  pm_id: undefined,
  dev_lead_id: undefined,
  test_lead_id: undefined,
  status: 'new',
})

// 门禁快速体检弹窗
const gateOpen = ref(false)
const gateReport = ref<any>(null)

const activeProjects = computed(() =>
  projectStore.projects.filter((p) => !['archived', 'terminated'].includes(String(p.status || '')))
)

async function fetchAll() {
  loading.value = true
  try {
    const [vers, cal] = await Promise.all([
      projectWorkspaceApi.listVersions(filterProjectId.value),
      projectWorkspaceApi.getReleaseCalendar(filterProjectId.value ? { project_id: filterProjectId.value } : undefined),
    ])
    versions.value = vers
    calendarItems.value = cal
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '获取版本失败')
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  await Promise.all([projectStore.fetchProjects(), projectStore.fetchUsers()])
  await fetchAll()
})

const projectNameMap = computed(() => {
  const m = new Map<string, string>()
  for (const p of projectStore.projects) m.set(p.id, p.name)
  return m
})

// 生成月历 42 格
const calendarCells = computed(() => {
  const firstDay = calMonth.value.startOf('month')
  const startOffset = firstDay.day() // 0=Sun
  const gridStart = firstDay.subtract(startOffset, 'day')
  const byDate = new Map<string, any[]>()
  for (const it of calendarItems.value) {
    const k = it.date
    if (!k) continue
    const arr = byDate.get(k) || []
    arr.push(it)
    byDate.set(k, arr)
  }
  const cells = []
  for (let i = 0; i < 42; i++) {
    const d = gridStart.add(i, 'day')
    const iso = d.format('YYYY-MM-DD')
    cells.push({
      iso,
      dayNum: d.date(),
      inMonth: d.month() === calMonth.value.month(),
      isToday: iso === dayjs().format('YYYY-MM-DD'),
      items: byDate.get(iso) || [],
    })
  }
  return cells
})

function handleCreate() {
  isEditing.value = false
  editingWasPublished.value = false
  formModel.value = {
    id: '',
    version_number: '',
    version_name: '',
    project_id: filterProjectId.value || activeProjects.value[0]?.id || projectStore.projects[0]?.id || '',
    product_name: '',
    target_release_date: dayjs().add(14, 'day').format('YYYY-MM-DD'),
    git_tag: '',
    pm_id: undefined,
    dev_lead_id: undefined,
    test_lead_id: undefined,
    status: 'new',
  }
  modalVisible.value = true
}

function handleEdit(record: Version) {
  isEditing.value = true
  editingWasPublished.value = record.status === 'published'
  formModel.value = {
    id: record.id,
    version_number: record.version_number,
    version_name: record.version_name,
    project_id: record.project_id,
    product_name: record.product_name || '',
    target_release_date: record.target_release_date || '',
    git_tag: record.git_tag || '',
    pm_id: record.pm_id || undefined,
    dev_lead_id: record.dev_lead_id || undefined,
    test_lead_id: record.test_lead_id || undefined,
    status: record.status || 'new',
  }
  modalVisible.value = true
}

async function handleOk() {
  if (!formModel.value.version_number || !formModel.value.version_name || !formModel.value.project_id) {
    message.warning('请填写所属项目、版本号和版本名称')
    return
  }
  try {
    const payload: Record<string, any> = {
      project_id: formModel.value.project_id,
      version_number: formModel.value.version_number.trim(),
      version_name: formModel.value.version_name.trim(),
      product_name: formModel.value.product_name || null,
      target_release_date: formModel.value.target_release_date || null,
      git_tag: formModel.value.git_tag || null,
      pm_id: formModel.value.pm_id || null,
      dev_lead_id: formModel.value.dev_lead_id || null,
      test_lead_id: formModel.value.test_lead_id || null,
    }
    if (!editingWasPublished.value && formModel.value.status !== 'published') {
      payload.status = formModel.value.status
    }
    if (isEditing.value) {
      await projectWorkspaceApi.updateVersion(formModel.value.id, payload)
      message.success('版本已更新')
    } else {
      await projectWorkspaceApi.createVersion(payload)
      message.success('版本已创建')
    }
    modalVisible.value = false
    await fetchAll()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存失败')
  }
}

function handleCalendarItemClick(it: any) {
  if (it.item_type === 'milestone' || it.type === 'submit_test') {
    router.push({ path: `/management/projects/${it.project_id}`, query: { tab: 'plan', milestone: it.id } })
  } else {
    openQuickGate(it.id)
  }
}

async function handleCopy(record: Version) {
  await projectWorkspaceApi.copyVersion(record.id, 1)
  message.success('已复制新版本')
  await fetchAll()
}

function handleDelete(record: Version) {
  Modal.confirm({
    title: `确认软删除版本「${record.version_number}」？`,
    okType: 'danger',
    onOk: async () => {
      await projectWorkspaceApi.deleteVersion(record.id)
      message.success('已软删除版本')
      await fetchAll()
    },
  })
}

async function openQuickGate(versionId: string) {
  gateOpen.value = true
  gateReport.value = null
  try {
    gateReport.value = await projectWorkspaceApi.getVersionQualityGate(versionId)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '体检失败')
  }
}

const columns = [
  { title: '版本号', dataIndex: 'version_number', width: 130 },
  { title: '版本名称', dataIndex: 'version_name', width: 180 },
  { title: '所属项目', key: 'project', width: 180 },
  { title: '状态', dataIndex: 'status', width: 100 },
  { title: '计划 / 实际发版日', key: 'dates', width: 160 },
  { title: 'Git Tag', dataIndex: 'git_tag', width: 130 },
  { title: '负责人 (PM / Dev / QA)', key: 'leads', width: 200 },
  { title: '操作', key: 'action', width: 220, fixed: 'right' as const },
]
</script>

<template>
  <div class="ver-list-root">
    <div class="vl-header">
      <div class="vl-left">
        <h2 style="margin: 0; font-size: 18px; font-weight: 700">版本发布中心</h2>
        <a-select
          v-model:value="filterProjectId"
          allow-clear
          show-search
          option-filter-prop="label"
          placeholder="按项目筛选"
          style="width: 220px"
          @change="fetchAll"
        >
          <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">
            {{ p.name }}
          </a-select-option>
        </a-select>
      </div>
      <div class="vl-right">
        <a-radio-group v-model:value="viewMode" button-style="solid">
          <a-radio-button value="table"><TableOutlined /> 列表</a-radio-button>
          <a-radio-button value="calendar"><CalendarOutlined /> 跨项目发版日历</a-radio-button>
        </a-radio-group>
        <a-button v-if="userStore.hasPermission('mgmt:version:edit')" type="primary" @click="handleCreate">
          <template #icon><PlusOutlined /></template>新建版本
        </a-button>
      </div>
    </div>

    <div class="vl-body">
      <a-table
        v-if="viewMode === 'table'"
        :columns="columns"
        :data-source="versions"
        :loading="loading"
        row-key="id"
        size="middle"
        :scroll="{ x: 1200 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'version_number'">
            <strong style="color: #60a5fa">{{ record.version_number }}</strong>
          </template>
          <template v-else-if="column.key === 'project'">
            <a @click="router.push(`/management/projects/${record.project_id}?tab=releases`)">
              {{ projectNameMap.get(record.project_id) || '-' }}
            </a>
          </template>
          <template v-else-if="column.dataIndex === 'status'">
            <a-tag :color="record.status === 'published' ? 'green' : record.status === 'in_progress' ? 'blue' : 'default'">
              {{ record.status === 'published' ? '已发布' : record.status === 'in_progress' ? '进行中' : '新建' }}
            </a-tag>
            <a-tag v-if="record.gate_override_json" color="orange" size="small">特批</a-tag>
          </template>
          <template v-else-if="column.key === 'dates'">
            <div style="font-size: 12px">
              <div>计划：{{ record.target_release_date || '-' }}</div>
              <div v-if="record.actual_release_date" style="color: #10b981">实际：{{ record.actual_release_date }}</div>
            </div>
          </template>
          <template v-else-if="column.key === 'leads'">
            <span style="font-size: 12px; color: rgba(255,255,255,0.65)">
              {{ record.project_manager || '-' }} / {{ record.dev_manager || '-' }} / {{ record.test_manager || '-' }}
            </span>
          </template>
          <template v-else-if="column.key === 'action'">
            <a-space size="small">
              <a-button type="link" size="small" style="padding: 0" @click="openQuickGate(record.id)">
                <SafetyCertificateOutlined /> 门禁体检
              </a-button>
              <a-button v-if="userStore.hasPermission('mgmt:version:edit')" type="link" size="small" style="padding: 0" @click="handleEdit(record)">
                <EditOutlined />
              </a-button>
              <a-button v-if="userStore.hasPermission('mgmt:version:edit')" type="link" size="small" style="padding: 0" @click="handleCopy(record)">
                <CopyOutlined />
              </a-button>
              <a-button v-if="userStore.hasPermission('mgmt:version:delete')" type="link" size="small" danger style="padding: 0" @click="handleDelete(record)">
                <DeleteOutlined />
              </a-button>
            </a-space>
          </template>
        </template>
      </a-table>

      <!-- 跨项目月度发版日历视图 -->
      <div v-else class="cal-wrap">
        <div class="cal-nav">
          <a-button size="small" @click="calMonth = calMonth.subtract(1, 'month')"><LeftOutlined /></a-button>
          <strong class="cal-title">{{ calMonth.format('YYYY年 M月') }} · 全平台发版日历</strong>
          <a-button size="small" @click="calMonth = calMonth.add(1, 'month')"><RightOutlined /></a-button>
          <a-button size="small" @click="calMonth = dayjs().startOf('month')">本月</a-button>
        </div>
        <div class="cal-weekdays">
          <div v-for="w in ['日', '一', '二', '三', '四', '五', '六']" :key="w" class="cw-cell">周{{ w }}</div>
        </div>
        <div class="cal-grid">
          <div
            v-for="cell in calendarCells"
            :key="cell.iso"
            class="cal-cell"
            :class="{ 'out-month': !cell.inMonth, 'is-today': cell.isToday, 'is-crowded': cell.items.length >= 2 }"
          >
            <div class="cc-head">
              <span>{{ cell.dayNum }}</span>
              <a-tag v-if="cell.items.length >= 2" color="red" size="small" style="margin: 0; font-size: 10px">
                同日 {{ cell.items.length }} 发版
              </a-tag>
            </div>
            <div class="cc-items">
              <div
                v-for="it in cell.items"
                :key="`${it.item_type || 'ver'}_${it.id}`"
                class="cc-pill"
                :class="[
                  `st-${it.status}`,
                  it.item_type === 'milestone' || it.type === 'submit_test' ? 'is-milestone' : '',
                  it.health_badge ? `hb-${it.health_badge}` : '',
                ]"
                @click="handleCalendarItemClick(it)"
              >
                <span>{{ it.item_type === 'milestone' || it.type === 'submit_test' ? '🧪 ' : '' }}{{ it.project_name }} · {{ it.version_number || it.title }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 新建/编辑弹窗 -->
    <a-modal v-model:open="modalVisible" :title="isEditing ? '编辑版本' : '新建版本'" width="580px" @ok="handleOk">
      <a-form layout="vertical">
        <a-form-item label="所属项目" required>
          <a-select v-model:value="formModel.project_id" show-search option-filter-prop="label">
            <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
          </a-select>
        </a-form-item>
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px">
          <a-form-item label="版本号" required><a-input v-model:value="formModel.version_number" placeholder="v1.0.0" /></a-form-item>
          <a-form-item label="版本名称" required><a-input v-model:value="formModel.version_name" placeholder="春季大版本" /></a-form-item>
          <a-form-item label="计划发版日"><a-input v-model:value="formModel.target_release_date" type="date" /></a-form-item>
          <a-form-item label="Git Tag"><a-input v-model:value="formModel.git_tag" placeholder="release/v1.0.0" /></a-form-item>
          <a-form-item label="项目经理">
            <a-select v-model:value="formModel.pm_id" allow-clear show-search option-filter-prop="label">
              <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="研发负责人">
            <a-select v-model:value="formModel.dev_lead_id" allow-clear show-search option-filter-prop="label">
              <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="测试负责人">
            <a-select v-model:value="formModel.test_lead_id" allow-clear show-search option-filter-prop="label">
              <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="状态（发版请走门禁体检）">
            <a-select v-model:value="formModel.status" :disabled="editingWasPublished">
              <a-select-option value="new">新建</a-select-option>
              <a-select-option value="in_progress">进行中</a-select-option>
              <a-select-option v-if="editingWasPublished" value="published">已发布（已锁）</a-select-option>
            </a-select>
          </a-form-item>
        </div>
      </a-form>
    </a-modal>

    <!-- 快捷门禁体检弹窗 -->
    <a-modal v-model:open="gateOpen" title="版本发布质量门禁速览" width="600px" :footer="null">
      <a-spin v-if="!gateReport" style="display: block; margin: 30px auto" />
      <template v-else>
        <a-alert
          :type="gateReport.overall_passed ? 'success' : 'error'"
          show-icon
          style="margin-bottom: 12px"
          :message="`${gateReport.version_number}：${gateReport.overall_passed ? '门禁全绿通过' : `存在 ${gateReport.failed_count} 项门禁未达标`}`"
        />
        <div v-for="c in gateReport.checks" :key="c.key" style="display: flex; justify-content: space-between; padding: 8px 0; border-bottom: 1px solid #303030">
          <span>
            <a-tag :color="c.status === 'pass' ? 'green' : c.status === 'fail' ? 'red' : 'default'">{{ c.status }}</a-tag>
            {{ c.label }}
          </span>
          <strong>{{ c.actual }}</strong>
        </div>
      </template>
    </a-modal>
  </div>
</template>

<style scoped>
.ver-list-root {
  flex: 1;
  min-height: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  padding: 16px 20px;
  background: #141414;
  color: rgba(255, 255, 255, 0.9);
  gap: 12px;
  overflow: hidden;
}
.vl-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
.vl-left,
.vl-right {
  display: flex;
  align-items: center;
  gap: 10px;
}
.vl-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 10px;
  padding: 12px;
}
.cal-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.cal-nav {
  display: flex;
  align-items: center;
  gap: 10px;
}
.cal-title {
  font-size: 15px;
  color: rgba(255, 255, 255, 0.92);
}
.cal-weekdays {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  text-align: center;
  font-size: 12px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.65);
  padding: 6px 0;
  background: #262626;
  border: 1px solid #303030;
  border-radius: 6px 6px 0 0;
}
.cal-grid {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  border-left: 1px solid #303030;
  border-top: 1px solid #303030;
}
.cal-cell {
  min-height: 92px;
  padding: 6px;
  border-right: 1px solid #303030;
  border-bottom: 1px solid #303030;
  background: #1f1f1f;
  color: rgba(255, 255, 255, 0.88);
}
.cal-cell.out-month {
  background: #181818;
  color: rgba(255, 255, 255, 0.3);
}
.cal-cell.is-today {
  background: rgba(22, 119, 255, 0.16);
}
.cal-cell.is-crowded {
  background: rgba(245, 158, 11, 0.14);
}
.cc-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  font-weight: 600;
  margin-bottom: 4px;
}
.cc-items {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.cc-pill {
  font-size: 11px;
  padding: 2px 6px;
  border-radius: 4px;
  background: rgba(59, 130, 246, 0.25);
  color: #bfdbfe;
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.cc-pill.st-published {
  background: rgba(16, 185, 129, 0.25);
  color: #a7f3d0;
}
.cc-pill.is-milestone {
  background: rgba(139, 92, 246, 0.25);
  color: #ddd6fe;
}
.cc-pill.hb-red {
  border-left: 3px solid #ef4444;
}
.cc-pill.hb-yellow {
  border-left: 3px solid #f59e0b;
}
</style>
