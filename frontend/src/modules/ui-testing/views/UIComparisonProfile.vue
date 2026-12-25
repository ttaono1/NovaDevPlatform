<template>
  <div class="ui-comparison-profile">
    <div class="page-header">
      <SettingOutlined class="header-icon" />
      <div>
        <h2>容差规则配置</h2>
        <p class="header-desc">UI 比对测试的位置/尺寸/字号/颜色/间距/整体相似度容差阈值,支持公共模板和项目级模板</p>
      </div>
    </div>

    <a-card class="settings-card">
      <a-row :gutter="24">
        <a-col :span="7">
          <div class="toolbar">
            <a-select v-model:value="selectedProjectId" placeholder="按项目筛选(留空看公共模板)" allow-clear style="width: 100%" @change="loadProfiles">
              <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id">{{ p.name }}</a-select-option>
            </a-select>
            <a-button type="dashed" block style="margin-top: 8px" @click="newProfile">+ 新建模板</a-button>
          </div>
          <a-list :data-source="profiles" :loading="loading" size="small" style="margin-top: 12px">
            <template #renderItem="{ item }">
              <a-list-item
                :class="{ active: form.id === item.id }"
                style="cursor: pointer"
                @click="selectProfile(item)"
              >
                <span>{{ item.name }}</span>
                <template #actions>
                  <a-tag v-if="item.is_default" color="blue">默认</a-tag>
                  <a-tag v-if="!item.project_id" color="green">公共</a-tag>
                </template>
              </a-list-item>
            </template>
          </a-list>
        </a-col>

        <a-col :span="17">
          <a-form layout="vertical">
            <a-space style="margin-bottom: 12px">
              <a-input v-model:value="form.name" placeholder="模板名称" style="width: 240px" />
              <a-checkbox v-model:checked="form.is_default">设为默认</a-checkbox>
              <a-button @click="applyPreset('loose')">应用「宽松」预设</a-button>
              <a-button @click="applyPreset('standard')">应用「标准」预设</a-button>
              <a-button @click="applyPreset('strict')">应用「严格」预设</a-button>
            </a-space>

            <a-row :gutter="16">
              <a-col :span="12" v-for="field in numericFields" :key="field.key">
                <a-card size="small" :title="field.label" class="rule-card">
                  <a-form-item label="警告阈值">
                    <a-input-number v-model:value="form.rules[field.key].warn" :min="0" :step="field.step" style="width: 100%" />
                  </a-form-item>
                  <a-form-item label="失败阈值">
                    <a-input-number v-model:value="form.rules[field.key].fail" :min="0" :step="field.step" style="width: 100%" />
                  </a-form-item>
                  <div class="field-desc">{{ field.desc }}</div>
                </a-card>
              </a-col>

              <a-col :span="12">
                <a-card size="small" title="文字内容一致性" class="rule-card">
                  <a-form-item label="相似度警告阈值(%,低于此值直接失败)">
                    <a-input-number v-model:value="form.rules.text.warn" :min="0" :max="100" style="width: 100%" />
                  </a-form-item>
                  <div class="field-desc">100%完全一致=通过,低于阈值=失败,介于两者之间=警告(可能是动态数据/多语言)</div>
                </a-card>
              </a-col>

              <a-col :span="12">
                <a-card size="small" title="整体视觉相似度(SSIM兜底)" class="rule-card">
                  <a-form-item label="警告阈值(%)">
                    <a-input-number v-model:value="form.rules.overall_similarity.warn" :min="0" :max="100" style="width: 100%" />
                  </a-form-item>
                  <a-form-item label="失败阈值(%,低于此值)">
                    <a-input-number v-model:value="form.rules.overall_similarity.fail" :min="0" :max="100" style="width: 100%" />
                  </a-form-item>
                  <div class="field-desc">整体相似度越高越好,低于「失败阈值」判失败,介于两者之间判警告</div>
                </a-card>
              </a-col>

              <a-col :span="12">
                <a-card size="small" title="视觉模式容差倍数" class="rule-card">
                  <a-form-item label="倍数(位置/尺寸/颜色/字号容差 × 该倍数)">
                    <a-input-number v-model:value="form.rules.visual_tolerance_multiplier" :min="1" :max="10" :step="0.5" style="width: 100%" />
                  </a-form-item>
                  <div class="field-desc">
                    仅影响「视觉比对模式」(App手动截图，OCR/CV识别)。OCR/CV识别出的坐标、尺寸、颜色天然比DOM模式粗糙，
                    用同一套容差会把大量识别误差误判成真实差异，需要单独放宽。不影响 DOM 精确比对模式和文字内容匹配。
                  </div>
                </a-card>
              </a-col>

              <a-col :span="12">
                <a-card size="small" title="未匹配节点失败判定占比" class="rule-card">
                  <a-form-item label="未匹配比例阈值(0~1,例如 0.35 = 35%)">
                    <a-input-number v-model:value="form.rules.unmatched_fail_ratio" :min="0" :max="1" :step="0.05" style="width: 100%" />
                  </a-form-item>
                  <div class="field-desc">未匹配的设计节点默认仅记为警告。若未匹配节点占总设计节点的比例超过此阈值，则额外触发整体失败。</div>
                </a-card>
              </a-col>

              <a-col :span="12">
                <a-card size="small" title="整体判定失败点占比容忍上限" class="rule-card">
                  <a-form-item label="失败率容忍阈值(0~1,例如 0.3 = 30%)">
                    <a-input-number v-model:value="form.rules.overall_fail_ratio_threshold" :min="0" :max="1" :step="0.05" style="width: 100%" />
                  </a-form-item>
                  <div class="field-desc">若失败测试点数量占总测试点的比例不超过此阈值，整体比对结论降级为警告（避免少量小误差误判整页失败）。</div>
                </a-card>
              </a-col>
            </a-row>

            <a-form-item style="margin-top: 12px">
              <a-space>
                <a-button type="primary" :loading="saving" @click="saveProfile">保存</a-button>
                <a-popconfirm v-if="form.id" title="确认删除该模板?" @confirm="deleteProfile">
                  <a-button danger>删除</a-button>
                </a-popconfirm>
              </a-space>
            </a-form-item>
          </a-form>
        </a-col>
      </a-row>
    </a-card>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { message } from 'ant-design-vue'
import { SettingOutlined } from '@ant-design/icons-vue'
import { comparisonProfileApi } from '@/modules/ui-testing/api/uiComparisonApi'
import { useProjectStore } from '@/stores/project'

const projectStore = useProjectStore()
const selectedProjectId = ref<string | undefined>(undefined)
const profiles = ref<any[]>([])
const loading = ref(false)
const saving = ref(false)

const DEFAULT_PROFILES: Record<string, any> = {
  loose: {
    position: { warn: 4, fail: 12 }, size: { warn: 4, fail: 12 }, font_size: { warn: 1.0, fail: 3.0 },
    text: { warn: 80 }, color: { warn: 4, fail: 10 }, spacing: { warn: 4, fail: 12 },
    overall_similarity: { warn: 90, fail: 80 }, visual_tolerance_multiplier: 2.5,
    unmatched_fail_ratio: 0.5, overall_fail_ratio_threshold: 0.4,
  },
  standard: {
    position: { warn: 2, fail: 6 }, size: { warn: 2, fail: 6 }, font_size: { warn: 0.5, fail: 1.5 },
    text: { warn: 90 }, color: { warn: 2, fail: 5 }, spacing: { warn: 2, fail: 6 },
    overall_similarity: { warn: 95, fail: 90 }, visual_tolerance_multiplier: 2.0,
    unmatched_fail_ratio: 0.35, overall_fail_ratio_threshold: 0.3,
  },
  strict: {
    position: { warn: 1, fail: 3 }, size: { warn: 1, fail: 3 }, font_size: { warn: 0.25, fail: 0.75 },
    text: { warn: 98 }, color: { warn: 1, fail: 3 }, spacing: { warn: 1, fail: 3 },
    overall_similarity: { warn: 99, fail: 96 }, visual_tolerance_multiplier: 1.5,
    unmatched_fail_ratio: 0.2, overall_fail_ratio_threshold: 0.15,
  },
}

const numericFields = [
  { key: 'position', label: '位置偏移(X/Y, px)', step: 0.5, desc: '实际坐标与设计坐标(已按缩放比例换算)的欧式距离' },
  { key: 'size', label: '尺寸偏差(宽/高, px)', step: 0.5, desc: '取宽高偏差中较大的一个' },
  { key: 'font_size', label: '字号偏差(pt)', step: 0.1, desc: '视觉比对模式下为估算值,报告会标注' },
  { key: 'color', label: '颜色色差(ΔE)', step: 0.5, desc: 'CIEDE2000色差,数值越大人眼越容易察觉出不一样' },
  { key: 'spacing', label: '间距偏差(px)', step: 0.5, desc: '相邻元素间距差值(算法精调中,当前基线版本暂未产出该类测试点)' },
]

function emptyForm() {
  return {
    id: '', name: '', project_id: selectedProjectId.value, is_default: false,
    rules: JSON.parse(JSON.stringify(DEFAULT_PROFILES.standard)),
  }
}
const form = ref<any>(emptyForm())

async function loadProfiles() {
  loading.value = true
  try {
    const res: any = await comparisonProfileApi.list(selectedProjectId.value)
    profiles.value = res || []
  } finally {
    loading.value = false
  }
}

function selectProfile(item: any) {
  form.value = { id: item.id, name: item.name, project_id: item.project_id, is_default: item.is_default, rules: JSON.parse(JSON.stringify(item.rules)) }
}

function newProfile() {
  form.value = emptyForm()
}

function applyPreset(key: string) {
  form.value.rules = JSON.parse(JSON.stringify(DEFAULT_PROFILES[key]))
}

async function saveProfile() {
  if (!form.value.name) {
    message.warning('请填写模板名称')
    return
  }
  saving.value = true
  try {
    if (form.value.id) {
      await comparisonProfileApi.update(form.value.id, { name: form.value.name, project_id: form.value.project_id, is_default: form.value.is_default, rules: form.value.rules })
    } else {
      await comparisonProfileApi.create({ name: form.value.name, project_id: selectedProjectId.value, is_default: form.value.is_default, rules: form.value.rules })
    }
    message.success('已保存')
    await loadProfiles()
  } catch (e: any) {
    message.error('保存失败: ' + (e?.response?.data?.detail || e.message))
  } finally {
    saving.value = false
  }
}

async function deleteProfile() {
  if (!form.value.id) return
  await comparisonProfileApi.delete(form.value.id)
  message.success('已删除')
  newProfile()
  await loadProfiles()
}

onMounted(async () => {
  if (!projectStore.projects.length) await projectStore.fetchProjects()
  await loadProfiles()
})
</script>

<style scoped>
/* 外层 .content(MainLayout.vue)是 overflow:hidden 的固定高度容器,页面自己声明滚动边界,
   写法照抄 ApiTestSettings.vue 的 .api-test-settings,避免规则卡片一多就被裁掉够不着。 */
.ui-comparison-profile {
  height: calc(100vh - 100px);
  overflow-y: auto;
  overflow-x: hidden;
  padding-right: 8px;
  scrollbar-gutter: stable;
}
.page-header { display: flex; align-items: center; gap: 12px; margin-bottom: 16px; }
.header-icon { font-size: 28px; color: #1677ff; }
.header-desc { color: #888; margin: 0; font-size: 13px; }
.rule-card { margin-bottom: 16px; }
.field-desc { color: #999; font-size: 12px; }
.active {
  background: rgba(22, 119, 255, 0.15) !important;
  border-left: 3px solid #1677ff;
  padding-left: 8px !important;
}
.active span {
  color: #1677ff;
  font-weight: 600;
}
</style>
