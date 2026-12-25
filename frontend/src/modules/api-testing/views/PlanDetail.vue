<!--
接口测试 - 测试计划详情
提供计划项的编排能力
-->
<script setup lang="ts">
import { ref, reactive, onMounted, computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import { 
  ArrowLeftOutlined, 
  PlusOutlined, 
  MenuOutlined,
  PlayCircleOutlined,
  LockOutlined,
  RobotOutlined
} from '@ant-design/icons-vue'
import { planApi, planItemApi, scenarioApi, apiAssetApi } from '@/modules/api-testing/api/apiTestApi'
import draggable from 'vuedraggable'
import EnvironmentSelector from '@/components/common/EnvironmentSelector.vue'
import EnvTokenControl, { type EnvTokenInfo } from '@/components/common/EnvTokenControl.vue'
import EntityAiPanel from '@/components/ai/EntityAiPanel.vue'
import DispatchToClaudeButton from '@/components/ai/DispatchToClaudeButton.vue'
import { useUserStore } from '@/stores/user'

const aiPanelOpen = ref(false)

const userStore = useUserStore()
const currentUserId = computed(() => userStore.userInfo?.id)

const route = useRoute()
const router = useRouter()
const planId = route.params.id as string

const plan = ref<any>({})
const canEdit = computed(() => plan.value?.can_edit !== false)
const items = ref<any[]>([])
const loading = ref(false)
const selectedEnvId = ref<string | undefined>(undefined)
const selectedEnvInfo = ref<EnvTokenInfo | null>(null)
const refreshTokenBeforeRun = ref(false)
const tempToken = ref('')

// 弹窗状态
const addModalVisible = ref(false)
const assetType = ref('scenario') // 'scenario' | 'single_api'
const selectableList = ref<any[]>([]) // 待选列表
const selectedRowKeys = ref<string[]>([])



const modalColumns = computed(() => {
  if (assetType.value === 'scenario') {
    return [
      { title: '名称', dataIndex: 'name', key: 'name' }
    ]
  } else {
    return [
      { title: '接口名称', dataIndex: 'name', key: 'name' },
      // 同一个接口名称下常有多条 case_name 不同的资产记录(区分不同用例)，
      // 光显示接口名称容易分不清是哪一条，加上用例名称一起显示
      { title: '用例名称', dataIndex: 'case_name', key: 'case_name', ellipsis: true },
      { title: '协议', dataIndex: 'protocol_type', key: 'protocol_type', width: 120 }
    ]
  }
})

// 真实bug复盘(跟 ApiProjectManager.vue/ScenarioEditor.vue 资产表格同样的坑)：
// :pagination 之前直接传字面量对象 { pageSize: 5 }，每次父组件重新渲染(比如勾选行
// 触发 row-selection 的 onChange)都会生成一个全新对象，把用户刚选好的"每页条数"
// 冲掉，表现为"选了没反应"。改成绑定这个稳定的响应式对象，配合 @change 写回即可保留选择
const selectableListPagination = reactive({
  current: 1,
  pageSize: 10,
  showSizeChanger: true,
  pageSizeOptions: ['10', '20', '50'],
  showTotal: (total: number) => `共 ${total} 条`,
})
function handleSelectableListTableChange(pag: { current?: number; pageSize?: number }) {
  if (pag.current) selectableListPagination.current = pag.current
  if (pag.pageSize) selectableListPagination.pageSize = pag.pageSize
}

const getProtocolColor = (proto?: string) => {
  const p = (proto || 'http').toLowerCase()
  if (p === 'http') return 'blue'
  if (p === 'mqtt') return 'orange'
  if (p === 'websocket') return 'green'
  return 'default'
}

onMounted(async () => {
  await fetchPlanDetails()
})

const handleEnvChange = (env: EnvTokenInfo | null) => {
  selectedEnvInfo.value = env
}

// 记住上次选的环境,切换页面再回来不用重新选(EnvironmentSelector 收到已有的
// modelValue 后会自动重新拉取一遍变量并 emit change,不需要在这里手动再拉一次)
const ENV_CACHE_PREFIX = 'plan_detail_env_cache'
function loadCachedEnvForSpace(space?: string) {
  try {
    const key = `${ENV_CACHE_PREFIX}_${space || 'baseline'}`
    const cachedEnvId = localStorage.getItem(key)
    selectedEnvId.value = cachedEnvId || undefined
  } catch (e) {
    console.error('加载环境变量缓存失败', e)
  }
}
watch(selectedEnvId, (val) => {
  const key = `${ENV_CACHE_PREFIX}_${plan.value?.space || 'baseline'}`
  if (val) localStorage.setItem(key, val)
  else localStorage.removeItem(key)
})

const fetchPlanDetails = async () => {
  loading.value = true
  try {
    plan.value = await planApi.get(planId)
    loadCachedEnvForSpace(plan.value?.space)
    // 根据 item_id 补充名称
    const richItems = []
    if (plan.value.items) {
       for (const item of plan.value.items) {
           let name = '未知'
           let protocol_type = undefined
           if (item.item_type === 'scenario') {
               try {
                   const s = await scenarioApi.get(item.item_id)
                   name = (s as any).name
               } catch (e) {}
           } else if (item.item_type === 'single_api') {
               try {
                   const a = await apiAssetApi.getAsset(item.item_id)
                   name = (a as any).name
                   protocol_type = (a as any).protocol_type
               } catch (e) {}
           }
           richItems.push({ ...item, name, protocol_type })
       }
    }
    // 排序
    items.value = richItems.sort((a, b) => a.order_index - b.order_index)
  } catch (e: any) {
    message.error('加载计划详情失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    loading.value = false
  }
}

const openAddModal = async () => {
    addModalVisible.value = true
    selectedRowKeys.value = []
    await loadSelectable()
}

const loadSelectable = async () => {
    try {
        const targetOwner = plan.value.owner_id || currentUserId.value
        const isMyOwnDev = plan.value.space === 'dev' && targetOwner === currentUserId.value
        if (assetType.value === 'scenario') {
            const data: any = await scenarioApi.list({
                space: plan.value.space,
                owner: isMyOwnDev ? 'my' : undefined,
                limit: 200,
            })
            const list = data || []
            selectableList.value = plan.value.space === 'dev'
                ? list.filter((s: any) => s.owner_id === targetOwner)
                : list
        } else {
            const data: any = await apiAssetApi.listAssets({ project_id: 'all', space: plan.value.space })
            const list = data || []
            selectableList.value = plan.value.space === 'dev'
                ? list.filter((a: any) => a.owner_id === targetOwner)
                : list
        }
    } catch (e) {
        message.error('加载待选项失败')
    }
}

const handleAddItems = async () => {
    if (selectedRowKeys.value.length === 0) {
        message.warning('请选择要添加的项')
        return
    }
    
    // 找出当前最大排序值
    let maxOrder = items.value.length > 0 ? Math.max(...items.value.map(i => i.order_index || 0)) : 0
    
    let addedCount = 0
    for (const id of selectedRowKeys.value) {
        maxOrder += 1
        try {
            await planItemApi.create(planId, {
                item_type: assetType.value,
                item_id: id,
                order_index: maxOrder,
                is_enabled: true
            })
            addedCount++
        } catch (e: any) {
            console.error('Add item failed', e)
        }
    }
    
    message.success(`成功添加 ${addedCount} 个计划项`)
    addModalVisible.value = false
    fetchPlanDetails()
}

const handleRemoveItem = (item: any) => {
    Modal.confirm({
        title: '确认移除',
        content: `确认从测试计划中移除「${item.name}」吗？`,
        async onOk() {
            try {
                await planItemApi.delete(planId, item.id)
                message.success('移除成功')
                fetchPlanDetails()
            } catch (e: any) {
                message.error('移除失败: ' + (e.response?.data?.detail || e.message))
            }
        }
    })
}

const handleDragEnd = async () => {
    // 重新分配 order_index
    items.value.forEach((item, idx) => {
        item.order_index = idx + 1
    })
    
    const itemIds = items.value.map(i => i.id)
    try {
        await planItemApi.reorder(planId, itemIds)
        message.success('排序已保存')
    } catch (e) {
        message.error('保存排序失败')
        fetchPlanDetails() // 回滚
    }
}

const executePlan = async () => {
    if (items.value.length === 0) {
        message.warning('测试计划中没有可执行的项')
        return
    }
    try {
        const isOtherDev = plan.value.space === 'dev' && !!plan.value.owner_id && plan.value.owner_id !== currentUserId.value
        const envId = plan.value.environment_id || (isOtherDev ? undefined : selectedEnvId.value)
        const trimmedTok = tempToken.value.trim()
        const matchSelectedEnv = !isOtherDev && (!plan.value.environment_id || plan.value.environment_id === selectedEnvId.value)
        const vars = (matchSelectedEnv && trimmedTok) ? { token: trimmedTok, auth_token: trimmedTok } : {}
        const res: any = await planApi.execute(planId, envId, vars, refreshTokenBeforeRun.value)
        message.success(`已发起执行, execution_id: ${res.execution_id}`)
        router.push(`/api-test/executions?id=${res.execution_id}`)
    } catch (e: any) {
        message.error('执行失败: ' + (e.response?.data?.detail || e.message))
    }
}

</script>

<template>
  <div class="plan-detail">
    <div class="page-header">
      <div class="header-title">
        <a-button type="link" @click="router.back()"><ArrowLeftOutlined /> 返回</a-button>
        <h2>{{ plan.name || '计划详情' }}</h2>
        <a-tag :color="plan.space === 'dev' ? 'orange' : plan.space === 'test' ? 'green' : 'blue'">
          {{ plan.space === 'dev' ? '开发空间' : plan.space === 'test' ? '测试空间' : '基线空间' }}
        </a-tag>
        <a-tag v-if="plan.space === 'dev' && plan.owner_name" color="default">归属人: {{ plan.owner_name }}</a-tag>
        <a-tag v-if="!canEdit" color="warning"><LockOutlined /> 只读查看</a-tag>
        <a-tag :color="plan.status === 'running' ? 'blue' : 'default'">{{ plan.status }}</a-tag>
      </div>
      <a-space>
        <EnvironmentSelector
          v-if="!(plan.space === 'dev' && plan.owner_id && plan.owner_id !== currentUserId)"
          v-model="selectedEnvId"
          :space="plan.space"
          size="middle"
          width="200px"
          @change="handleEnvChange"
        />
        <EnvTokenControl
          v-if="!(plan.space === 'dev' && plan.owner_id && plan.owner_id !== currentUserId)"
          :env-info="selectedEnvInfo"
          v-model:refresh-token="refreshTokenBeforeRun"
          v-model:temp-token="tempToken"
        />
        <a-button type="primary" ghost @click="aiPanelOpen = true"><RobotOutlined /> AI 分析</a-button>
        <DispatchToClaudeButton
          v-if="planId"
          entity-type="test_plan"
          :entity-ids="[planId]"
          :entity-title="plan.name"
        />
        <a-button v-if="canEdit" type="primary" ghost @click="openAddModal"><PlusOutlined /> 添加测试项</a-button>
        <a-button type="primary" @click="executePlan"><PlayCircleOutlined /> 执行计划</a-button>
      </a-space>
    </div>

    <a-card class="content-card">
      <div v-loading="loading">
        <table class="plan-items-table">
          <thead>
            <tr style="background: rgba(255, 255, 255, 0.02); border-bottom: 1px solid rgba(255, 255, 255, 0.06);">
              <th style="text-align: center; width: 80px;">排序</th>
              <th style="width: 180px;">类型</th>
              <th>名称</th>
              <th style="width: 100px;">启用状态</th>
              <th v-if="canEdit" style="text-align: center; width: 100px;">操作</th>
            </tr>
          </thead>
          <draggable
            v-model="items"
            item-key="id"
            handle=".drag-handle"
            tag="tbody"
            :disabled="!canEdit"
            @end="handleDragEnd"
          >
            <template #item="{ element, index }">
              <tr class="plan-item-row">
                <td style="padding: 12px 16px; text-align: center; vertical-align: middle;">
                  <MenuOutlined v-if="canEdit" style="cursor: grab; color: rgba(255, 255, 255, 0.35);" class="drag-handle" />
                  <span v-else style="color: rgba(255, 255, 255, 0.45);">{{ index + 1 }}</span>
                </td>
                <td style="padding: 12px 16px; vertical-align: middle;">
                  <div style="display: flex; gap: 6px; align-items: center;">
                    <a-tag :color="element.item_type === 'scenario' ? 'purple' : 'cyan'">
                      {{ element.item_type === 'scenario' ? '场景' : '单接口' }}
                    </a-tag>
                    <a-tag v-if="element.item_type === 'single_api'" :color="getProtocolColor(element.protocol_type)">
                      {{ (element.protocol_type || 'http').toUpperCase() }}
                    </a-tag>
                  </div>
                </td>
                <td style="padding: 12px 16px; vertical-align: middle; color: rgba(255, 255, 255, 0.85); font-size: 14px;">
                  {{ element.name }}
                </td>
                <td style="padding: 12px 16px; vertical-align: middle;">
                  <a-switch v-model:checked="element.is_enabled" size="small" disabled />
                </td>
                <td v-if="canEdit" style="padding: 12px 16px; text-align: center; vertical-align: middle;">
                  <a-button danger type="link" size="small" @click="handleRemoveItem(element)">移除</a-button>
                </td>
              </tr>
            </template>
          </draggable>
        </table>
        <div v-if="items.length === 0" style="text-align: center; padding: 40px; color: rgba(255, 255, 255, 0.35);">
          暂无计划项，请添加测试场景或单接口
        </div>
      </div>
    </a-card>

    <a-drawer
      v-model:open="aiPanelOpen"
      title="测试计划 AI 分析助手"
      :width="540"
      destroy-on-close
    >
      <EntityAiPanel
        v-if="aiPanelOpen && planId"
        entity-type="test_plan"
        :entity-id="planId"
        :entity-title="plan.name"
        @draft-executed="fetchPlanDetails"
        @close-requested="aiPanelOpen = false"
      />
    </a-drawer>

    <!-- 添加计划项弹窗 -->
    <a-modal v-model:open="addModalVisible" title="选择关联项" width="600px" @ok="handleAddItems">
        <div style="margin-bottom: 16px;">
            <a-radio-group v-model:value="assetType" button-style="solid" @change="loadSelectable">
                <a-radio-button value="scenario">测试场景</a-radio-button>
                <a-radio-button value="single_api">单接口资产</a-radio-button>
            </a-radio-group>
        </div>
        
        <a-table
            :columns="modalColumns"
            :data-source="selectableList"
            row-key="id"
            size="small"
            :row-selection="{ selectedRowKeys: selectedRowKeys, onChange: (keys: any) => selectedRowKeys = keys }"
            :pagination="selectableListPagination"
            @change="handleSelectableListTableChange"
            :scroll="{ y: 360 }"
        >
            <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'protocol_type'">
                    <a-tag :color="getProtocolColor(record.protocol_type)">
                        {{ (record.protocol_type || 'http').toUpperCase() }}
                    </a-tag>
                </template>
            </template>
        </a-table>
    </a-modal>

  </div>
</template>

<style lang="less" scoped>
.plan-detail {
  height: 100%;
  overflow-y: auto;
  overflow-x: hidden;
  padding-right: 6px;
  display: flex;
  flex-direction: column;

  &::-webkit-scrollbar {
    width: 6px;
    height: 6px;
  }
  &::-webkit-scrollbar-thumb {
    background: rgba(255, 255, 255, 0.18);
    border-radius: 3px;
    &:hover {
      background: rgba(255, 255, 255, 0.32);
    }
  }
  &::-webkit-scrollbar-track {
    background: transparent;
  }

  .page-header {
    position: sticky;
    top: 0;
    z-index: 20;
    background: #1f1f1f;
    padding-bottom: 16px;
    margin-bottom: 16px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.06);
    display: flex;
    justify-content: space-between;
    align-items: center;

    .header-title {
      display: flex;
      align-items: center;
      gap: 12px;
      h2 {
        margin: 0;
        font-size: 20px;
        font-weight: 600;
      }
    }
  }
  .content-card {
    border-radius: 8px;
    background: #1f1f1f;
    border: 1px solid rgba(255, 255, 255, 0.06);
  }

  .plan-items-table {
    width: 100%;
    border-collapse: collapse;

    th {
      padding: 12px 16px;
      text-align: left;
      color: rgba(255, 255, 255, 0.45);
      font-weight: 500;
      border-bottom: 1px solid rgba(255, 255, 255, 0.06);
    }

    .plan-item-row {
      border-bottom: 1px solid rgba(255, 255, 255, 0.06);
      transition: background-color 0.2s;

      &:hover {
        background: rgba(255, 255, 255, 0.02);
      }
    }
  }
}
</style>
