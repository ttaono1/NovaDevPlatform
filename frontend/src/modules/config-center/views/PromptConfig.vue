<!--
提示词管理页面 - 完整实现 (对接后端持久化 + 设置默认功能)
-->

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  FileTextOutlined,
  PlusOutlined,
  EditOutlined,
  DeleteOutlined,
  LockOutlined,
  CopyOutlined,
  StarOutlined,
  StarFilled,
} from '@ant-design/icons-vue'
import { settingsApi } from '@/api'
import { useUserStore } from '@/stores/user'

const userStore = useUserStore()

interface PromptTemplate {
  id: string
  name: string
  type: string
  category?: string | null
  content: string
  is_system: boolean
  is_default: boolean
  updated_at: string
}

const prompts = ref<PromptTemplate[]>([])
const loading = ref(false)
const selectedId = ref('')
const selectedPrompt = computed(() => prompts.value.find(p => p.id === selectedId.value))
const categoryFilter = ref<string | undefined>(undefined)
const filteredPrompts = computed(() =>
  categoryFilter.value ? prompts.value.filter(p => (p.category || 'other') === categoryFilter.value) : prompts.value
)

const modalVisible = ref(false)
const isCreating = ref(false)
const editForm = ref({ id: '', name: '', type: 'generate', category: 'other', content: '' })

// 分类是浏览/管理用的,不影响代码里按 type 过滤的运行时逻辑(那些地方不动,避免影响
// 现有AI生成效果)——分类和 type 的对应关系跟 seed_all_prompts.py 里的 CLASSIFY 表保持一致。
// 分类key/名称要精确到"具体用途",不能用"文档解析"这种模糊到看不出是解析整篇文档提取接口
// 列表、还是提取项目级公共规范的笼统说法——这两个是完全不同的东西,拆成两个分类。
const categoryLabels: Record<string, { color: string; text: string }> = {
  api_self_healing: { color: 'volcano', text: '接口执行自愈' },
  api_report: { color: 'cyan', text: '接口测试报告' },
  api_spec_parse: { color: 'blue', text: '接口列表解析' },
  project_spec_parse: { color: 'geekblue', text: '接口规范解析' },
  api_case_generation: { color: 'green', text: '接口用例生成' },
  api_scenario_generation: { color: 'purple', text: '接口场景生成' },
  // generate/review/ui_automation 是跟接口测试完全无关的通用用例生成/评审+UI自动化体系,
  // 之前跟"数据依赖场景建议"这种真正的杂项一起塞进"其他",不够精确,单独拆出来
  case_generation_review: { color: 'gold', text: '通用用例生成与评审' },
  ui_automation: { color: 'magenta', text: 'UI自动化' },
  specialized_test: { color: 'orange', text: '专项测试' },
  other: { color: 'default', text: '其他' },
}

// type 下拉按分类分组,新建自定义提示词时才可选;编辑已有系统提示词时 type 禁止改动
// (代码里各处按精确 type 字符串查询,改了会让现有功能查不到)
const TYPE_OPTIONS: Record<string, { value: string; label: string }[]> = {
  api_self_healing: [
    { value: 'self_healing_diagnose', label: '执行自愈诊断(失败分类+补丁建议联合诊断)' },
    { value: 'api_self_healing_analyze', label: '执行失败根因分类' },
    { value: 'api_self_healing_suggest_fix', label: '自愈补丁建议' },
  ],
  api_report: [
    { value: 'report_ai_analysis', label: '测试报告AI分析(生成HTML报告)' },
    { value: 'api_generate_report', label: '测试报告生成' },
  ],
  api_spec_parse: [
    { value: 'api_ai_parse_interface_list', label: 'AI接口列表解析(从整篇文档提取接口列表,规则解析失败兜底)' },
    { value: 'api_extract_spec', label: '从杂乱文档抽取单个接口的结构化规范' },
  ],
  project_spec_parse: [
    { value: 'api_extract_common_rules', label: '项目公共规范抽取(统一响应格式/公共请求头/签名算法等)' },
  ],
  api_case_generation: [
    { value: 'api_generate_single', label: '接口单接口用例生成' },
    { value: 'api_generate_single_positive', label: '单接口基础正向用例生成' },
    { value: 'api_generate_assertion', label: '接口断言规则生成' },
    { value: 'api_generate_auth_cases', label: '鉴权越权场景生成' },
  ],
  api_scenario_generation: [
    { value: 'api_classify_dependency', label: '接口场景依赖判断' },
    { value: 'api_suggest_chains', label: '场景链路变量推断' },
    { value: 'api_generate_scenario', label: '多接口场景生成' },
    { value: 'api_generate_scenario_from_intent', label: '自然语言生成接口场景(AI快速新建场景)' },
  ],
  case_generation_review: [
    { value: 'generate', label: '测试用例生成(CoT,通用)' },
    { value: 'review', label: '测试用例评审(专家级,通用)' },
  ],
  ui_automation: [
    { value: 'ui_automation', label: '驱动浏览器自动化(旧版,元素ID驱动)' },
    { value: 'ui_generate_steps', label: 'UI 自动化步骤生成(AI 生成 ui_action 步骤)' },
    { value: 'ui_comparison_analysis', label: 'UI 视觉比对 AI 复核' },
  ],
  specialized_test: [
    { value: 'specialized_sse_prompt', label: '会议纪要摘要(SSE压测customPrompt参考默认模板)' },
    { value: 'specialized_sse_advice', label: 'SSE压测AI性能建议' },
    { value: 'specialized_asr_advice', label: 'ASR压测AI性能建议' },
  ],
  other: [
    { value: 'api_suggest_data_setup', label: '数据依赖场景建议' },
    { value: 'api_risk_scan', label: '接口风险扫描' },
    { value: 'api_generate_defect', label: '失败用例缺陷报告生成' },
    { value: 'api_suggest_suite', label: 'AI推荐测试套件' },
    { value: 'custom', label: '自定义' },
  ],
}

const variables = [
  { name: '{{requirement_text}}', desc: '用户输入的需求文档内容（生成类提示词使用）' },
  { name: '{{document_content}}', desc: '需求文档内容（与 requirement_text 等效 of 别名）' },
  { name: '{{test_cases}}', desc: '待评审的测试用例内容（评审类提示词使用）' },
]

const selectOptions = computed(() => {
  return Object.entries(TYPE_OPTIONS).map(([cat, opts]) => ({
    label: categoryLabels[cat]?.text || cat,
    options: opts.map(o => ({
      value: o.value,
      label: o.label,
      title: o.label
    }))
  }))
})

async function fetchPrompts() {
  loading.value = true
  try {
    const res = await settingsApi.listPrompts()
    prompts.value = res as any
    if (prompts.value.length > 0 && !selectedId.value) {
      selectedId.value = prompts.value[0].id
    }
  } catch (err) {
    console.error('Fetch prompts failed:', err)
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  fetchPrompts()
})

function handleCreate() {
  isCreating.value = true
  editForm.value = { id: '', name: '', type: 'generate', category: 'other', content: '' }
  modalVisible.value = true
}

// 系统提示词现在也能编辑名称/内容/分类了(之前完全禁止,用户没法在界面上改这些接口测试
// 相关的提示词,只能靠人手动跑脚本改库)。type 在编辑已有系统提示词时保持禁用(见模板里
// :disabled 绑定),不能通过这里改动,因为代码各处是按精确 type 字符串查询的。
function handleEdit() {
  if (!selectedPrompt.value) return
  isCreating.value = false
  editForm.value = {
    id: selectedPrompt.value.id,
    name: selectedPrompt.value.name,
    type: selectedPrompt.value.type,
    category: selectedPrompt.value.category || 'other',
    content: selectedPrompt.value.content
  }
  modalVisible.value = true
}

async function handleSave() {
  if (!editForm.value.name.trim()) { message.warning('请输入提示词名称'); return }
  
  try {
    if (isCreating.value) {
      await settingsApi.createPrompt(editForm.value)
      message.success('提示词创建成功')
    } else {
      await settingsApi.updatePrompt(editForm.value.id, editForm.value)
      message.success('提示词更新成功')
    }
    modalVisible.value = false
    await fetchPrompts()
  } catch (err) {}
}

// 系统提示词现在也能删了(后端不再硬拦截),但风险比删自定义提示词大得多——删掉之后
// 对应功能(自愈诊断/报告分析/用例生成等)会退回代码里硬编码的兜底文案,效果会跟当前
// 这条精心调过的提示词不一样。用"输入type字符串确认"这种强二次确认兜底,不能只是点一下
// "确定"这么轻——避免手滑删错。自定义提示词维持原来的普通确认框,不用这么重。
const deleteConfirmVisible = ref(false)
const deleteConfirmInput = ref('')

function handleDelete() {
  if (!selectedPrompt.value) return
  if (selectedPrompt.value.is_system) {
    deleteConfirmInput.value = ''
    deleteConfirmVisible.value = true
    return
  }
  Modal.confirm({
    title: '删除提示词',
    content: `确定删除「${selectedPrompt.value.name}」？`,
    okType: 'danger',
    async onOk() {
      try {
        await settingsApi.deletePrompt(selectedPrompt.value!.id)
        message.success('删除成功')
        selectedId.value = ''
        await fetchPrompts()
      } catch (err) {}
    },
  })
}

async function confirmSystemDelete() {
  if (!selectedPrompt.value || deleteConfirmInput.value !== selectedPrompt.value.type) return
  try {
    await settingsApi.deletePrompt(selectedPrompt.value.id)
    message.success('删除成功')
    deleteConfirmVisible.value = false
    selectedId.value = ''
    await fetchPrompts()
  } catch (err) {}
}

async function handleSetDefault(prompt: PromptTemplate) {
  try {
    await settingsApi.setDefaultPrompt(prompt.id)
    const categoryText = categoryLabels[prompt.category || 'other']?.text || prompt.type
    message.success(`已将「${prompt.name}」设为默认${categoryText}提示词`)
    await fetchPrompts()
  } catch (err) {}
}

function handleCopy() {
  if (!selectedPrompt.value) return
  navigator.clipboard.writeText(selectedPrompt.value.content)
  message.success('已复制到剪贴板')
}

function formatDate(dateStr: string) {
  if (!dateStr) return '-'
  return new Date(dateStr).toLocaleString()
}
</script>

<template>
  <div class="prompt-config">
    <div class="page-header">
      <div class="header-title">
        <FileTextOutlined class="header-icon" />
        <div>
          <h2>提示词管理</h2>
          <p class="header-desc">管理 AI 生成和评审使用的提示词模板</p>
        </div>
      </div>
      <a-button type="primary" @click="handleCreate" v-if="userStore.hasPermission('config:prompt:edit')"><PlusOutlined /> 新建提示词</a-button>
    </div>

    <a-spin :spinning="loading">
      <a-row :gutter="16">
        <!-- 左侧列表 -->
        <a-col :span="8">
          <a-card title="📝 提示词列表" size="small" class="list-card">
            <template #extra>
              <a-select
                v-model:value="categoryFilter"
                size="small"
                allow-clear
                placeholder="按分类筛选"
                style="width: 120px"
              >
                <a-select-option v-for="(v, k) in categoryLabels" :key="k" :value="k">{{ v.text }}</a-select-option>
              </a-select>
            </template>
            <div class="prompt-list" v-if="filteredPrompts.length > 0">
              <div
                v-for="p in filteredPrompts"
                :key="p.id"
                class="prompt-item"
                :class="{ active: selectedId === p.id }"
                @click="selectedId = p.id"
              >
                <div class="prompt-name">
                  <LockOutlined v-if="p.is_system" style="color: #faad14; font-size: 12px" />
                  <component :is="p.is_default ? StarFilled : null" v-if="p.is_default" style="color: #52c41a; font-size: 12px" />
                  <span>{{ p.name }}</span>
                </div>
                <a-tag :color="categoryLabels[p.category || 'other']?.color" size="small">{{ categoryLabels[p.category || 'other']?.text }}</a-tag>
              </div>
            </div>
            <a-empty v-else description="暂无提示词" />
          </a-card>

          <!-- 变量说明 -->
          <a-card title="💡 可用变量" size="small" class="list-card" style="margin-top: 16px">
            <div class="var-list">
              <div v-for="v in variables" :key="v.name" class="var-item">
                <code>{{ v.name }}</code>
                <span class="var-desc">{{ v.desc }}</span>
              </div>
            </div>
          </a-card>
        </a-col>

        <!-- 右侧详情 -->
        <a-col :span="16">
          <a-card v-if="selectedPrompt" class="detail-card">
            <template #title>
              <div class="detail-title">
                <span>{{ selectedPrompt.name }}</span>
                <a-space>
                  <a-tag :color="categoryLabels[selectedPrompt.category || 'other']?.color">{{ categoryLabels[selectedPrompt.category || 'other']?.text }}</a-tag>
                  <a-tag v-if="selectedPrompt.is_system" color="default"><LockOutlined /> 系统默认</a-tag>
                  <a-tag v-if="selectedPrompt.is_default" color="success"><StarFilled /> 当前默认</a-tag>
                </a-space>
              </div>
            </template>
            <template #extra>
              <a-space>
                <a-tooltip :title="selectedPrompt.is_default ? '已是默认' : '设为默认'">
                  <a-button size="small" @click="handleSetDefault(selectedPrompt)" :disabled="selectedPrompt.is_default">
                    <component :is="selectedPrompt.is_default ? StarFilled : StarOutlined" /> 设为默认
                  </a-button>
                </a-tooltip>
                <a-button size="small" @click="handleCopy"><CopyOutlined /> 复制</a-button>
                <!-- 编辑/删除都不再对系统提示词整体禁用了(之前用户在界面上完全够不着这些
                接口测试相关的提示词)。系统提示词删除走 confirmSystemDelete 那个强二次确认,
                不是这里直接调,自定义提示词才是 handleDelete 里普通 Modal.confirm 那条路径。 -->
                <a-button v-if="userStore.hasPermission('config:prompt:edit')" size="small" @click="handleEdit"><EditOutlined /> 编辑</a-button>
                <a-button
                  v-if="userStore.hasPermission('config:prompt:edit')"
                  size="small" danger @click="handleDelete"
                ><DeleteOutlined /> 删除</a-button>
              </a-space>
            </template>

            <div class="prompt-content">
              <pre>{{ selectedPrompt.content }}</pre>
            </div>

            <div class="prompt-meta">
              类型标识(代码里查询用,不可修改)：<code>{{ selectedPrompt.type }}</code> ・ 更新时间：{{ formatDate(selectedPrompt.updated_at) }}
            </div>
          </a-card>
          <a-card v-else class="detail-card">
            <a-empty description="选择一个提示词查看详情" style="margin-top: 60px" />
          </a-card>
        </a-col>
      </a-row>
    </a-spin>

    <a-modal v-model:open="modalVisible" :title="isCreating ? '新建提示词' : '编辑提示词'" width="700px" @ok="handleSave">
      <a-form layout="vertical">
        <a-row :gutter="16">
          <a-col :span="18">
            <a-form-item label="提示词名称" required>
              <a-input v-model:value="editForm.name" placeholder="输入名称" />
            </a-form-item>
          </a-col>
          <a-col :span="6">
            <a-form-item label="分类">
              <a-select v-model:value="editForm.category">
                <a-select-option v-for="(v, k) in categoryLabels" :key="k" :value="k">{{ v.text }}</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
        </a-row>
        <a-form-item label="类型标识">
          <!-- 编辑已有系统提示词时type禁止改动:代码里各处按精确type字符串查询,
          改了会让对应功能查不到、影响现有AI生成效果。只有新建时才能选。
          之前这里跟"提示词名称"/"分类"挤在同一行只分到 span=6(700px 弹窗里不到
          150px)，选项文字本来就长，窄宽度下全部被截断成看起来一样的省略号，
          单独占一整行才放得下。 -->
          <a-select
            v-model:value="editForm.type"
            :disabled="!isCreating && !!selectedPrompt?.is_system"
            show-search
            option-filter-prop="label"
            :options="selectOptions"
            style="width: 100%"
            popup-class-name="prompt-type-select-dropdown"
          />
        </a-form-item>
        <a-form-item label="提示词内容">
          <a-textarea v-model:value="editForm.content" :rows="12" placeholder="输入提示词内容，支持 {{变量名}} 占位符" style="font-family: monospace; font-size: 13px;" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 系统提示词删除的强二次确认:普通"确定"按钮太轻,要求输入type字符串才能删,
    防止手滑删掉正被功能实际使用的默认提示词 -->
    <a-modal
      v-model:open="deleteConfirmVisible"
      title="删除系统提示词"
      :ok-button-props="{ danger: true, disabled: !selectedPrompt || deleteConfirmInput !== selectedPrompt.type }"
      ok-text="确认删除"
      @ok="confirmSystemDelete"
    >
      <a-alert
        v-if="selectedPrompt"
        type="error"
        show-icon
        style="margin-bottom: 16px"
        message="这是系统提示词,删除有真实影响"
        :description="`删除后,代码里按 type='${selectedPrompt.type}' 查询默认提示词的功能会退回硬编码兜底文案,AI效果会跟当前这条不一样。` + (selectedPrompt.is_default ? ' 这条还是当前默认模板,影响会立即生效。' : '')"
      />
      <p v-if="selectedPrompt">
        请输入类型标识 <code>{{ selectedPrompt.type }}</code> 以确认删除：
      </p>
      <a-input v-model:value="deleteConfirmInput" :placeholder="selectedPrompt?.type" />
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.prompt-config {
  height: 100%;
  overflow-y: auto;
  padding-bottom: 24px;

  .page-header {
    display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 20px;
    .header-title {
      display: flex; align-items: center; gap: 12px;
      .header-icon { font-size: 28px; color: #1890ff; background: rgba(24,144,255,0.1); padding: 10px; border-radius: 10px; }
      h2 { margin: 0; font-size: 20px; font-weight: 600; }
      .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
    }
  }

  .list-card { border-radius: 8px; }

  .prompt-list {
    .prompt-item {
      display: flex; justify-content: space-between; align-items: center;
      padding: 10px 12px; border-radius: 6px; cursor: pointer; margin-bottom: 4px; transition: all 0.2s;
      &:hover { background: rgba(255,255,255,0.04); }
      &.active { background: rgba(24,144,255,0.1); border-left: 3px solid #1890ff; }
      .prompt-name { display: flex; align-items: center; gap: 6px; font-size: 13px; font-weight: 500; }
    }
  }

  .var-list {
    display: table; width: 100%;
  }
  .var-item {
    display: table-row; font-size: 12px;
    code {
      display: table-cell; white-space: nowrap; padding: 6px 12px 6px 0; vertical-align: top;
      color: #1890ff; font-size: 11px;
    }
    .var-desc {
      display: table-cell; padding: 6px 0; vertical-align: top;
      color: rgba(255,255,255,0.65);
      word-break: break-word;
    }
  }

  .detail-card { border-radius: 8px; min-height: 400px; }
  .detail-title { display: flex; align-items: center; gap: 12px; }

  .prompt-content {
    background: #141414; border-radius: 8px; padding: 16px;
    pre { margin: 0; white-space: pre-wrap; font-family: monospace; font-size: 13px; line-height: 1.8; color: rgba(255,255,255,0.85); }
  }

  .prompt-meta { margin-top: 12px; font-size: 12px; color: #595959; }
}
</style>

<style lang="less">
// a-select 下拉面板是 teleport 到 body 的，不在这个组件的 scoped 作用域内。
// 选项文字比较长（完整描述这个类型是干什么用的），不让它换行挤成好几行，
// 靠加宽面板本身让长文字能在一行内尽量展开
.prompt-type-select-dropdown {
  min-width: 420px !important;

  .ant-select-item-option-content {
    white-space: normal;
    line-height: 1.4;
  }
}
</style>
