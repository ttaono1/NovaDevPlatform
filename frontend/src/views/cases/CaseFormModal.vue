<script setup lang="ts">
import { ref, watch, computed } from 'vue'
import { message } from 'ant-design-vue'
import { QuillEditor } from '@vueup/vue-quill'
import '@vueup/vue-quill/dist/vue-quill.snow.css'
import { caseApi, requirementDocApi } from '@/api'
import type { TestCase, RequirementDocument } from '@/types'

const props = defineProps<{
    open: boolean
    caseId?: string // If present, edit mode
    initialProjectId?: string
    initialFilterModule?: string // Auto-fill module if creating new case
    initialDocId?: string // Context document
}>()

const emit = defineEmits<{
    (e: 'update:open', val: boolean): void
    (e: 'success'): void
}>()


const title = computed(() => props.caseId ? '编辑测试用例' : '新建测试用例')
const confirmLoading = ref(false)
const docs = ref<RequirementDocument[]>([])

// Form State
const formRef = ref()
const formState = ref<Partial<TestCase>>({
    project_id: undefined,
    document_id: undefined,
    case_number: '',
    title: '',
    description: '',
    precondition: '',
    steps: '',
    expected_result: '',
    priority: 'P2',
    status: 'draft', // default
    module: '',
    case_type: '功能测试',
    tags: []
})

const rules = {
    title: [{ required: true, message: '请输入用例名称', trigger: 'blur' }],
    priority: [{ required: true, message: '请选择优先级', trigger: 'change' }],
}

// Editor Configuration
const editorOptions = {
    modules: {
        toolbar: [
            ['bold', 'italic', 'underline', 'strike'],
            [{ 'list': 'ordered'}, { 'list': 'bullet' }],
            [{ 'color': [] }, { 'background': [] }],
            ['link', 'image'],
            ['clean']
        ]
    },
    placeholder: '请输入内容...',
    theme: 'snow'
}

// Fetch Data
async function fetchDocs() {
    try {
        const res = await requirementDocApi.list()
        docs.value = (res as any).items || res || []
    } catch (e) {
        console.error('Failed to fetch docs', e)
    }
}

async function fetchCaseDetails(id: string) {
    try {
        const res = await caseApi.get(id)
        formState.value = { ...res }
    } catch (e) {
        message.error('获取用例详情失败')
        emit('update:open', false)
    }
}

// Watchers
watch(() => props.open, async (val) => {
    if (val) {
        
        if (props.caseId) {
            await fetchCaseDetails(props.caseId)
        } else {
            // Reset form for create
            formState.value = {
                project_id: undefined,
                document_id: props.initialDocId,
                title: '',
                description: '',
                precondition: '',
                steps: '',
                expected_result: '',
                priority: 'P2',
                status: 'draft',
                module: props.initialFilterModule || '',
                case_type: '功能测试',
                tags: []
            }
            await fetchDocs()
        }
    }
})

// Submit
async function handleOk() {
    try {
        await formRef.value.validate()
        confirmLoading.value = true
        
        const data = { ...formState.value }
        
        if (props.caseId) {
            await caseApi.update(props.caseId, data)
            message.success('更新成功')
        } else {
            await caseApi.create(data)
            message.success('创建成功')
        }
        
        emit('success')
        emit('update:open', false)
    } catch (e: any) {
        console.error(e)
        if (e.errorFields) return // Validation failed
        message.error(e.response?.data?.detail || (props.caseId ? '更新失败' : '创建失败'))
    } finally {
        confirmLoading.value = false
    }
}

function handleCancel() {
    emit('update:open', false)
}
</script>

<template>
    <a-modal
        :open="open"
        :title="title"
        :confirm-loading="confirmLoading"
        width="900px"
        destroyOnClose
        @ok="handleOk"
        @cancel="handleCancel"
        :bodyStyle="{ padding: '24px', maxHeight: '70vh', overflowY: 'auto' }"
        style="top: 20px"
    >
        <a-form v-if="open" ref="formRef" :model="formState" :rules="rules" layout="vertical">
            <a-row :gutter="24">
                <a-col :span="24">
                     <a-form-item label="需求文档" name="document_id">
                        <a-select v-model:value="formState.document_id" placeholder="关联需求文档 (可选)" allowClear show-search option-filter-prop="children">
                             <a-select-option v-for="d in docs" :key="d.id" :value="d.id">
                                {{ d.name }} ({{ d.code }})
                            </a-select-option>
                        </a-select>
                    </a-form-item>
                </a-col>
            </a-row>

            <a-row :gutter="24">
                <a-col :span="24">
                     <a-form-item label="用例名称" name="title">
                        <a-input v-model:value="formState.title" placeholder="请输入测试用例标题" />
                    </a-form-item>
                </a-col>
            </a-row>

            <a-row :gutter="24">
                 <a-col :span="12">
                    <a-form-item label="模块" name="module">
                        <a-input v-model:value="formState.module" placeholder="例如: 用户管理/登录" />
                    </a-form-item>
                </a-col>
                <a-col :span="12">
                    <a-form-item label="用例类型" name="case_type">
                        <a-select v-model:value="formState.case_type">
                            <a-select-option value="功能测试">功能测试</a-select-option>
                            <a-select-option value="异常测试">异常测试</a-select-option>
                            <a-select-option value="安全测试">安全测试</a-select-option>
                            <a-select-option value="性能测试">性能测试</a-select-option>
                        </a-select>
                    </a-form-item>
                </a-col>
            </a-row>
            <a-row :gutter="24">
                <a-col :span="12">
                    <a-form-item label="优先级" name="priority">
                        <a-select v-model:value="formState.priority">
                            <a-select-option value="P0">P0 (最高)</a-select-option>
                            <a-select-option value="P1">P1 (高)</a-select-option>
                            <a-select-option value="P2">P2 (中)</a-select-option>
                            <a-select-option value="P3">P3 (低)</a-select-option>
                        </a-select>
                    </a-form-item>
                </a-col>
                 <a-col :span="12">
                    <a-form-item label="状态" name="status">
                        <a-select v-model:value="formState.status">
                            <a-select-option value="draft">草稿</a-select-option>
                            <a-select-option value="to_review">待评审</a-select-option>
                            <a-select-option value="reviewed">已评审</a-select-option>
                            <a-select-option value="invalid">无效</a-select-option>
                        </a-select>
                    </a-form-item>
                </a-col>
            </a-row>

            <a-form-item label="前置条件" name="precondition">
                <a-textarea v-model:value="formState.precondition" :rows="2" placeholder="执行该用例所需的前置条件" />
            </a-form-item>

            <a-row :gutter="24">
                <a-col :span="12">
                    <a-form-item label="测试步骤" name="steps" class="rich-text-item">
                         <div class="editor-container">
                            <QuillEditor theme="snow" v-model:content="formState.steps" contentType="html" :toolbar="editorOptions.modules.toolbar" />
                        </div>
                    </a-form-item>
                </a-col>
                <a-col :span="12">
                    <a-form-item label="预期结果" name="expected_result" class="rich-text-item">
                        <div class="editor-container">
                            <QuillEditor theme="snow" v-model:content="formState.expected_result" contentType="html" :toolbar="editorOptions.modules.toolbar" />
                        </div>
                    </a-form-item>
                </a-col>
            </a-row>
        </a-form>
    </a-modal>
</template>

<style scoped>
/* Dark Mode Support when used in SuiteExecution */
:global(.ant-modal-content) {
    background-color: #1f1f1f;
    color: #d9d9d9;
}
:global(.ant-modal-header) {
    background-color: #1f1f1f;
    border-bottom: 1px solid #303030;
}
:global(.ant-modal-title) {
    color: #fff;
}
:global(.ant-modal-close) {
    color: #8c8c8c;
}
:global(.ant-modal-close:hover) {
    color: #fff;
}
:global(.ant-form-item-label > label) {
    color: #d9d9d9;
}
:global(.ant-input), :global(.ant-input-affix-wrapper) {
    background-color: #141414;
    border-color: #434343;
    color: #d9d9d9;
}
:global(.ant-select:not(.ant-select-customize-input) .ant-select-selector) {
    background-color: #141414;
    border-color: #434343;
    color: #d9d9d9;
}
:global(.ant-select-arrow) {
    color: #8c8c8c;
}

/* Rich Text Editor Dark Mode */
.rich-text-item :deep(.ant-form-item-control-input-content) {
    line-height: normal; /* Fix editor layout issues */
}
.editor-container {
    border: 1px solid #434343;
    border-radius: 4px;
    overflow: hidden;
    background-color: #141414;
}
:deep(.ql-toolbar) {
    background-color: #262626;
    border-color: #434343 !important;
}
:deep(.ql-container) {
    border-color: #434343 !important;
    background-color: #141414;
    color: #d9d9d9;
}
:deep(.ql-stroke) {
    stroke: #d9d9d9 !important;
}
:deep(.ql-fill) {
    fill: #d9d9d9 !important;
}
:deep(.ql-picker) {
    color: #d9d9d9 !important;
}
:deep(.ql-editor) {
    min-height: 200px;
}
</style>
