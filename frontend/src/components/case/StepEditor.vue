<!--
测试步骤编辑器

复杂的表单组件：
- 左侧：步骤列表（可拖拽排序）
- 右侧：属性编辑区（根据 step_type 动态切换表单）

使用方式：
<StepEditor v-model:steps="scenario.steps" />
-->

<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import draggable from 'vuedraggable'
import MonacoEditor from '@/components/common/MonacoEditor.vue'
import type { TestStep, StepType } from '@/types'
import {
  PlusOutlined,
  DeleteOutlined,
  CopyOutlined,
  HolderOutlined,
  ApiOutlined,
  CloudServerOutlined,
  ClockCircleOutlined,
  CodeOutlined,
  DesktopOutlined,
} from '@ant-design/icons-vue'

// ============== Props ==============
const props = defineProps<{
  steps: TestStep[]
}>()

// ============== Emits ==============
const emit = defineEmits<{
  'update:steps': [steps: TestStep[]]
}>()

// ============== State ==============
const selectedStepIndex = ref<number>(-1)
const localSteps = ref<TestStep[]>([...props.steps])

// ============== Computed ==============
const selectedStep = computed(() => {
  if (selectedStepIndex.value >= 0 && selectedStepIndex.value < localSteps.value.length) {
    return localSteps.value[selectedStepIndex.value]
  }
  return null
})

// 步骤类型选项
const stepTypeOptions = [
  { value: 'http', label: 'HTTP 请求', icon: ApiOutlined, color: '#1890ff' },
  { value: 'mqtt_publish', label: 'MQTT 发布', icon: CloudServerOutlined, color: '#52c41a' },
  { value: 'mqtt_wait', label: 'MQTT 等待', icon: ClockCircleOutlined, color: '#faad14' },
  { value: 'wait', label: '等待', icon: ClockCircleOutlined, color: '#8c8c8c' },
  { value: 'script', label: '脚本', icon: CodeOutlined, color: '#722ed1' },
  { value: 'ui', label: 'UI 操作', icon: DesktopOutlined, color: '#eb2f96' },
]

// HTTP 方法选项
const httpMethods = ['GET', 'POST', 'PUT', 'DELETE', 'PATCH']

// ============== Watchers ==============
watch(() => props.steps, (newSteps) => {
  localSteps.value = [...newSteps]
}, { deep: true })

watch(localSteps, (newSteps) => {
  emit('update:steps', newSteps)
}, { deep: true })

// ============== Methods ==============
function getStepTypeInfo(type: StepType) {
  return stepTypeOptions.find(opt => opt.value === type) || stepTypeOptions[0]
}

function selectStep(index: number) {
  selectedStepIndex.value = index
}

function addStep() {
  const newStep: TestStep = {
    id: `temp-${Date.now()}`,
    scenario_id: '',
    name: `步骤 ${localSteps.value.length + 1}`,
    step_type: 'http' as StepType,
    step_config: {
      method: 'GET',
      url: '',
      headers: {},
    },
    order_index: localSteps.value.length,
    enabled: true,
    extractors: [],
    assertions: [],
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  }
  
  localSteps.value.push(newStep)
  selectedStepIndex.value = localSteps.value.length - 1
}

function deleteStep(index: number) {
  localSteps.value.splice(index, 1)
  
  if (selectedStepIndex.value >= localSteps.value.length) {
    selectedStepIndex.value = localSteps.value.length - 1
  }
}

function duplicateStep(index: number) {
  const step = localSteps.value[index]
  const newStep = {
    ...JSON.parse(JSON.stringify(step)),
    id: `temp-${Date.now()}`,
    name: `${step.name} (副本)`,
    order_index: localSteps.value.length,
  }
  
  localSteps.value.splice(index + 1, 0, newStep)
  selectedStepIndex.value = index + 1
}

function onDragEnd() {
  // 更新 order_index
  localSteps.value.forEach((step, index) => {
    step.order_index = index
  })
}

function updateStepConfig(key: string, value: any) {
  if (selectedStep.value) {
    (selectedStep.value.step_config as any)[key] = value
  }
}

// JSON 编辑辅助
function getConfigJson(key: string): string {
  if (!selectedStep.value) return '{}'
  const config = selectedStep.value.step_config as any
  const value = config[key]
  return value ? JSON.stringify(value, null, 2) : '{}'
}

function setConfigJson(key: string, jsonStr: string) {
  try {
    const value = JSON.parse(jsonStr)
    updateStepConfig(key, value)
  } catch {
    // 解析失败，保持原值
  }
}
</script>

<template>
  <div class="step-editor">
    <!-- 左侧：步骤列表 -->
    <div class="step-list">
      <div class="list-header">
        <span>测试步骤</span>
        <a-button type="primary" size="small" @click="addStep">
          <PlusOutlined />
          添加
        </a-button>
      </div>
      
      <draggable
        v-model="localSteps"
        item-key="id"
        handle=".drag-handle"
        ghost-class="ghost"
        @end="onDragEnd"
      >
        <template #item="{ element, index }">
          <div 
            class="step-item"
            :class="{ active: selectedStepIndex === index, disabled: !element.enabled }"
            @click="selectStep(index)"
          >
            <div class="drag-handle">
              <HolderOutlined />
            </div>
            
            <div class="step-icon" :style="{ color: getStepTypeInfo(element.step_type).color }">
              <component :is="getStepTypeInfo(element.step_type).icon" />
            </div>
            
            <div class="step-info">
              <div class="step-name">{{ element.name }}</div>
              <div class="step-type">{{ getStepTypeInfo(element.step_type).label }}</div>
            </div>
            
            <div class="step-actions" @click.stop>
              <a-tooltip title="复制">
                <a-button type="text" size="small" @click="duplicateStep(index)">
                  <CopyOutlined />
                </a-button>
              </a-tooltip>
              <a-tooltip title="删除">
                <a-button type="text" size="small" danger @click="deleteStep(index)">
                  <DeleteOutlined />
                </a-button>
              </a-tooltip>
            </div>
          </div>
        </template>
      </draggable>
      
      <!-- 空状态 -->
      <div v-if="localSteps.length === 0" class="empty-list">
        <p>暂无步骤</p>
        <a-button type="dashed" @click="addStep">
          <PlusOutlined />
          添加第一个步骤
        </a-button>
      </div>
    </div>
    
    <!-- 右侧：属性编辑区 -->
    <div class="step-detail">
      <template v-if="selectedStep">
        <a-form layout="vertical" class="step-form">
          <!-- 基本信息 -->
          <a-card title="基本信息" :bordered="false" size="small">
            <a-row :gutter="16">
              <a-col :span="12">
                <a-form-item label="步骤名称">
                  <a-input v-model:value="selectedStep.name" placeholder="输入步骤名称" />
                </a-form-item>
              </a-col>
              <a-col :span="12">
                <a-form-item label="步骤类型">
                  <a-select v-model:value="selectedStep.step_type">
                    <a-select-option v-for="opt in stepTypeOptions" :key="opt.value" :value="opt.value">
                      <component :is="opt.icon" :style="{ color: opt.color, marginRight: '8px' }" />
                      {{ opt.label }}
                    </a-select-option>
                  </a-select>
                </a-form-item>
              </a-col>
            </a-row>
            
            <a-form-item label="描述">
              <a-textarea 
                v-model:value="selectedStep.description" 
                placeholder="步骤描述（可选）"
                :rows="2"
              />
            </a-form-item>
            
            <a-form-item>
              <a-checkbox v-model:checked="selectedStep.enabled">启用此步骤</a-checkbox>
            </a-form-item>
          </a-card>
          
          <!-- HTTP 配置 -->
          <a-card 
            v-if="selectedStep.step_type === 'http'" 
            title="HTTP 请求配置" 
            :bordered="false" 
            size="small"
          >
            <a-row :gutter="16">
              <a-col :span="6">
                <a-form-item label="方法">
                  <a-select 
                    :value="(selectedStep.step_config as any).method" 
                    @change="(v: string) => updateStepConfig('method', v)"
                  >
                    <a-select-option v-for="m in httpMethods" :key="m" :value="m">
                      {{ m }}
                    </a-select-option>
                  </a-select>
                </a-form-item>
              </a-col>
              <a-col :span="18">
                <a-form-item label="URL">
                  <a-input 
                    :value="(selectedStep.step_config as any).url"
                    @change="(e: Event) => updateStepConfig('url', (e.target as HTMLInputElement).value)"
                    placeholder="https://api.example.com/users"
                  />
                </a-form-item>
              </a-col>
            </a-row>
            
            <a-form-item label="Headers (JSON)">
              <MonacoEditor
                :model-value="getConfigJson('headers')"
                language="json"
                :height="120"
                @change="(v: string) => setConfigJson('headers', v)"
              />
            </a-form-item>
            
            <a-form-item label="Body (JSON)">
              <MonacoEditor
                :model-value="getConfigJson('body')"
                language="json"
                :height="200"
                @change="(v: string) => setConfigJson('body', v)"
              />
            </a-form-item>
          </a-card>
          
          <!-- MQTT Publish 配置 -->
          <a-card 
            v-if="selectedStep.step_type === 'mqtt_publish'" 
            title="MQTT 发布配置" 
            :bordered="false"
            size="small"
          >
            <a-form-item label="Broker">
              <a-input 
                :value="(selectedStep.step_config as any).broker"
                @change="(e: Event) => updateStepConfig('broker', (e.target as HTMLInputElement).value)"
                placeholder="mqtt://broker.example.com:1883"
              />
            </a-form-item>
            
            <a-row :gutter="16">
              <a-col :span="18">
                <a-form-item label="Topic">
                  <a-input 
                    :value="(selectedStep.step_config as any).topic"
                    @change="(e: Event) => updateStepConfig('topic', (e.target as HTMLInputElement).value)"
                    placeholder="device/{{device_id}}/command"
                  />
                </a-form-item>
              </a-col>
              <a-col :span="6">
                <a-form-item label="QoS">
                  <a-select 
                    :value="(selectedStep.step_config as any).qos || 1"
                    @change="(v: number) => updateStepConfig('qos', v)"
                  >
                    <a-select-option :value="0">0 - 最多一次</a-select-option>
                    <a-select-option :value="1">1 - 至少一次</a-select-option>
                    <a-select-option :value="2">2 - 恰好一次</a-select-option>
                  </a-select>
                </a-form-item>
              </a-col>
            </a-row>
            
            <a-form-item label="Payload (JSON)">
              <MonacoEditor
                :model-value="getConfigJson('payload')"
                language="json"
                :height="200"
                @change="(v: string) => setConfigJson('payload', v)"
              />
            </a-form-item>
          </a-card>
          
          <!-- MQTT Wait 配置 -->
          <a-card 
            v-if="selectedStep.step_type === 'mqtt_wait'" 
            title="MQTT 等待配置" 
            :bordered="false"
            size="small"
          >
            <a-form-item label="Topic">
              <a-input 
                :value="(selectedStep.step_config as any).topic"
                @change="(e: Event) => updateStepConfig('topic', (e.target as HTMLInputElement).value)"
                placeholder="device/{{device_id}}/status"
              />
            </a-form-item>
            
            <a-form-item label="超时时间（秒）">
              <a-input-number 
                :value="(selectedStep.step_config as any).timeout_seconds || 30"
                :min="1"
                :max="300"
                style="width: 100%"
                @change="(v: number) => updateStepConfig('timeout_seconds', v)"
              />
            </a-form-item>
            
            <a-form-item label="匹配条件 (JSON)">
              <MonacoEditor
                :model-value="getConfigJson('match_condition')"
                language="json"
                :height="150"
                @change="(v: string) => setConfigJson('match_condition', v)"
              />
              <div class="form-hint">
                示例: {"$.status": "on", "$.power": 100}
              </div>
            </a-form-item>
          </a-card>
          
          <!-- Wait 配置 -->
          <a-card 
            v-if="selectedStep.step_type === 'wait'" 
            title="等待配置" 
            :bordered="false"
            size="small"
          >
            <a-form-item label="等待时间（秒）">
              <a-input-number 
                :value="(selectedStep.step_config as any).duration_seconds || 1"
                :min="0.1"
                :max="300"
                :step="0.1"
                style="width: 100%"
                @change="(v: number) => updateStepConfig('duration_seconds', v)"
              />
            </a-form-item>
          </a-card>
          
          <!-- UI 配置 -->
          <a-card 
            v-if="selectedStep.step_type === 'ui'" 
            title="UI 操作配置" 
            :bordered="false"
            size="small"
          >
            <a-form-item label="动作类型">
              <a-select 
                :value="(selectedStep.step_config as any).action"
                @change="(v: string) => updateStepConfig('action', v)"
              >
                <a-select-option value="navigate">导航到 URL</a-select-option>
                <a-select-option value="click">点击</a-select-option>
                <a-select-option value="fill">输入文本</a-select-option>
                <a-select-option value="select">选择下拉框</a-select-option>
                <a-select-option value="assert_visible">断言可见</a-select-option>
                <a-select-option value="assert_text">断言文本</a-select-option>
                <a-select-option value="screenshot">截图</a-select-option>
              </a-select>
            </a-form-item>
            
            <a-form-item label="选择器">
              <a-input 
                :value="(selectedStep.step_config as any).selector"
                @change="(e: Event) => updateStepConfig('selector', (e.target as HTMLInputElement).value)"
                placeholder="#username 或 @loginPage.usernameInput"
              />
            </a-form-item>
            
            <a-form-item 
              v-if="['fill', 'navigate', 'select'].includes((selectedStep.step_config as any).action)"
              label="值"
            >
              <a-input 
                :value="(selectedStep.step_config as any).value"
                @change="(e: Event) => updateStepConfig('value', (e.target as HTMLInputElement).value)"
                placeholder="输入值或 URL"
              />
            </a-form-item>
            
            <a-form-item 
              v-if="['assert_text', 'assert_value'].includes((selectedStep.step_config as any).action)"
              label="期望值"
            >
              <a-input 
                :value="(selectedStep.step_config as any).expected"
                @change="(e: Event) => updateStepConfig('expected', (e.target as HTMLInputElement).value)"
                placeholder="期望的文本内容"
              />
            </a-form-item>
          </a-card>
        </a-form>
      </template>
      
      <!-- 未选中步骤 -->
      <div v-else class="no-selection">
        <p>请在左侧选择一个步骤进行编辑</p>
        <p class="hint">或点击"添加"按钮创建新步骤</p>
      </div>
    </div>
  </div>
</template>

<style lang="less" scoped>
.step-editor {
  display: flex;
  height: 100%;
  min-height: 500px;
  background: #1f1f1f;
  border-radius: 8px;
  overflow: hidden;
}

.step-list {
  width: 300px;
  flex-shrink: 0;
  border-right: 1px solid #303030;
  display: flex;
  flex-direction: column;
  
  .list-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 16px;
    border-bottom: 1px solid #303030;
    font-weight: 500;
  }
  
  .step-item {
    display: flex;
    align-items: center;
    padding: 12px 16px;
    cursor: pointer;
    border-bottom: 1px solid #303030;
    transition: background 0.2s;
    
    &:hover {
      background: rgba(255, 255, 255, 0.05);
    }
    
    &.active {
      background: rgba(24, 144, 255, 0.15);
      border-left: 3px solid #1890ff;
      padding-left: 13px;
    }
    
    &.disabled {
      opacity: 0.5;
    }
    
    .drag-handle {
      cursor: grab;
      color: #595959;
      margin-right: 8px;
      
      &:active {
        cursor: grabbing;
      }
    }
    
    .step-icon {
      font-size: 18px;
      margin-right: 12px;
    }
    
    .step-info {
      flex: 1;
      min-width: 0;
      
      .step-name {
        font-weight: 500;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }
      
      .step-type {
        font-size: 12px;
        color: #8c8c8c;
      }
    }
    
    .step-actions {
      opacity: 0;
      transition: opacity 0.2s;
    }
    
    &:hover .step-actions {
      opacity: 1;
    }
  }
  
  .ghost {
    opacity: 0.5;
    background: #303030;
  }
  
  .empty-list {
    flex: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    color: #595959;
    
    p {
      margin-bottom: 16px;
    }
  }
}

.step-detail {
  flex: 1;
  padding: 16px;
  overflow-y: auto;
  
  .step-form {
    :deep(.ant-card) {
      background: #141414;
      margin-bottom: 16px;
      
      .ant-card-head {
        border-bottom-color: #303030;
      }
    }
  }
  
  .form-hint {
    font-size: 12px;
    color: #8c8c8c;
    margin-top: 4px;
  }
  
  .no-selection {
    height: 100%;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    color: #595959;
    
    .hint {
      font-size: 12px;
      margin-top: 8px;
    }
  }
}
</style>
