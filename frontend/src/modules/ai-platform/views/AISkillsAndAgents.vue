<script setup lang="ts">
/**
 * 管理员：主/子 Agent 分层委派编排中心（可视化委派拓扑 + 模型路由下拉 + Skill 绑定）
 * 与 Skill 技能注册表（搜索/启停/L1 字节计数/代码块插件预览/版本回滚）
 */
import { computed, onMounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import {
  ApartmentOutlined,
  CloudSyncOutlined,
  CopyOutlined,
  PlusOutlined,
  ReloadOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons-vue'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'
import AiCodeReposPanel from '@/components/ai/AiCodeReposPanel.vue'

const loading = ref(false)
const savingSkill = ref(false)
const savingAgent = ref(false)
const syncingTerminals = ref(false)
const savingSurfaceKey = ref<string | null>(null)

const SURFACE_OPTIONS = [
  { label: 'AI 智能助手', value: 'assistant' },
  { label: 'Claude 会话台', value: 'claude' },
  { label: 'Web 终端 CLI', value: 'terminal' },
]

const INLINE_SURFACES = [
  { label: '助手', value: 'assistant' },
  { label: '会话台', value: 'claude' },
  { label: '终端', value: 'terminal' },
]

function getEffectiveSurfaces(rec: any, isMain = false): string[] {
  if (isMain) return ['assistant']
  if (Array.isArray(rec?.surfaces)) return rec.surfaces
  return rec?.claude_enabled === false ? ['assistant'] : ['assistant', 'claude', 'terminal']
}

const skills = ref<any[]>([])
const agents = ref<any[]>([])
const toolCatalog = ref<any[]>([])
const gatewayRoutes = ref<any[]>([])
const carrierMode = ref<'main' | 'agent'>('main')
const savingCarrierMode = ref(false)

const skillSearch = ref('')
const skillScopeFilter = ref<'all' | 'system' | 'personal'>('all')

// Skill 表单
const skillModalOpen = ref(false)
const isEditingSkill = ref(false)
const skillForm = ref({
  code: '',
  name: '',
  scope: 'system',
  description: '',
  when_to_use: '',
  priority: 80,
  claude_enabled: true,
  surfaces: ['assistant', 'claude', 'terminal'] as string[],
  triggers: [] as string[],
  gated_tools: [] as string[],
  body_md: '',
  enabled: true,
  change_note: '在线更新',
})

const l1ByteLength = computed(() => {
  const txt = `${skillForm.value.description || ''}${skillForm.value.when_to_use || ''}`
  return new TextEncoder().encode(txt).length
})

const filteredSkills = computed(() => {
  const kw = skillSearch.value.trim().toLowerCase()
  return skills.value.filter((s) => {
    if (skillScopeFilter.value !== 'all' && s.scope !== skillScopeFilter.value) return false
    if (!kw) return true
    return (
      String(s.code || '').toLowerCase().includes(kw) ||
      String(s.name || '').toLowerCase().includes(kw) ||
      String(s.description || '').toLowerCase().includes(kw)
    )
  })
})

// 插件预览弹窗
const previewModalOpen = ref(false)
const previewTitle = ref('')
const previewMarkdown = ref('')

// 版本历史弹窗
const versionsModal = ref(false)
const skillVersions = ref<any[]>([])

// Agent 表单
const agentModalOpen = ref(false)
const isCreatingAgent = ref(false)
const agentForm = ref({
  code: '',
  name: '',
  layer: 'sub' as 'main' | 'sub' | 'leaf',
  route_alias: undefined as string | undefined,
  system_prompt: '',
  tools: [] as string[],
  delegate_roles: [] as string[],
  skills: [] as string[],
  surfaces: ['assistant', 'claude', 'terminal'] as string[],
  max_tool_calls: 6,
  timeout_seconds: 60,
  thinking_budget: 0,
  enabled: true,
})

const delegatableSubAgents = computed(() =>
  agents.value.filter((a) => a.code !== 'main' && a.code !== agentForm.value.code),
)

const mainAgentSpec = computed(() => agents.value.find((a) => a.code === 'main') || null)

const sortedAgents = computed(() => {
  const rank: Record<string, number> = { main: 0, sub: 1, leaf: 2 }
  return [...agents.value].sort((a, b) => {
    const ra = rank[a.layer] ?? 9
    const rb = rank[b.layer] ?? 9
    if (ra !== rb) return ra - rb
    return String(a.code || '').localeCompare(String(b.code || ''))
  })
})

const delegatedAgentCards = computed(() => {
  const roles: string[] = mainAgentSpec.value?.delegate_roles || []
  const byCode = new Map(agents.value.map((a) => [a.code, a]))
  return roles.map((r) => byCode.get(r)).filter(Boolean)
})

function extractErr(e: any, fallback: string): string {
  return e?.response?.data?.detail || e?.response?.data?.message || e?.message || fallback
}

async function copyText(text: string) {
  if (!text) return
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
      message.success('已复制到剪贴板')
      return
    }
  } catch {
    // HTTP 环境降级
  }
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.setAttribute('readonly', 'readonly')
    ta.style.position = 'fixed'
    ta.style.top = '-9999px'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.focus()
    ta.select()
    ta.setSelectionRange(0, text.length)
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    if (ok) message.success('已复制到剪贴板')
    else message.warning('请手动选中按 Ctrl+C / Cmd+C 复制')
  } catch {
    message.warning('复制失败，请手动复制')
  }
}

async function loadAll() {
  loading.value = true
  try {
    const [sk, ag, tools, routes, cm]: any = await Promise.all([
      aiPlatformApi.listSkills({ include_disabled: true }),
      aiPlatformApi.listAgents(),
      aiPlatformApi.listPlatformTools(),
      aiPlatformApi.listGatewayRoutes().catch(() => []),
      aiPlatformApi.getCarrierMode().catch(() => ({ mode: 'main' })),
    ])
    skills.value = Array.isArray(sk) ? sk : []
    agents.value = Array.isArray(ag) ? ag : []
    toolCatalog.value = Array.isArray(tools) ? tools : []
    gatewayRoutes.value = Array.isArray(routes) ? routes : []
    carrierMode.value = cm?.mode === 'agent' ? 'agent' : 'main'
  } catch (e: any) {
    message.error(extractErr(e, '加载 Skill 与 Agent 配置失败'))
  } finally {
    loading.value = false
  }
}

function openCreateSkill() {
  isEditingSkill.value = false
  skillForm.value = {
    code: '',
    name: '',
    scope: 'system',
    description: '',
    when_to_use: '',
    priority: 80,
    claude_enabled: true,
    surfaces: ['assistant', 'claude', 'terminal'],
    triggers: [],
    gated_tools: [],
    body_md: '## 作业规程\n1. ',
    enabled: true,
    change_note: '新建技能',
  }
  skillModalOpen.value = true
}

function openEditSkill(rec: any) {
  isEditingSkill.value = true
  skillForm.value = {
    code: rec.code,
    name: rec.name,
    scope: rec.scope || 'system',
    description: rec.description || '',
    when_to_use: rec.when_to_use || '',
    priority: rec.priority ?? 80,
    claude_enabled: Boolean(rec.claude_enabled),
    surfaces: [...getEffectiveSurfaces(rec)],
    triggers: Array.isArray(rec.triggers) ? [...rec.triggers] : [],
    gated_tools: Array.isArray(rec.gated_tools) ? [...rec.gated_tools] : [],
    body_md: rec.body_md || '',
    enabled: rec.enabled !== false,
    change_note: 'Web 端在线修订',
  }
  skillModalOpen.value = true
}

async function saveSkill() {
  if (!skillForm.value.code.trim() || !skillForm.value.name.trim()) {
    message.warning('请填写技能编码和名称')
    return
  }
  savingSkill.value = true
  try {
    await aiPlatformApi.upsertSkill({
      ...skillForm.value,
      claude_enabled: skillForm.value.surfaces.includes('claude'),
    })
    skillModalOpen.value = false
    message.success('技能已保存并生成新版本快照')
    await loadAll()
  } catch (e: any) {
    message.error(extractErr(e, '保存技能失败'))
  } finally {
    savingSkill.value = false
  }
}

async function quickToggleSkill(rec: any, field: 'enabled' | 'claude_enabled', val: boolean) {
  try {
    const curSurfaces = [...getEffectiveSurfaces(rec)]
    const nextSurfaces =
      field === 'claude_enabled'
        ? val
          ? Array.from(new Set([...curSurfaces, 'claude']))
          : curSurfaces.filter((s) => s !== 'claude')
        : curSurfaces
    await aiPlatformApi.upsertSkill({
      code: rec.code,
      name: rec.name,
      scope: rec.scope || 'system',
      description: rec.description || '',
      when_to_use: rec.when_to_use || '',
      priority: rec.priority ?? 80,
      claude_enabled: nextSurfaces.includes('claude'),
      surfaces: nextSurfaces,
      triggers: Array.isArray(rec.triggers) ? rec.triggers : [],
      gated_tools: Array.isArray(rec.gated_tools) ? rec.gated_tools : [],
      body_md: rec.body_md || '',
      enabled: field === 'enabled' ? val : rec.enabled !== false,
      change_note: `快捷切换 ${field}=${val}`,
    })
    message.success('状态已更新')
    await loadAll()
  } catch (e: any) {
    message.error(extractErr(e, '更新技能状态失败'))
  }
}

async function previewClaudeMd(skill: any) {
  try {
    const res: any = await aiPlatformApi.previewSkillClaudeMd(skill.id)
    previewTitle.value = `Claude 插件渲染预览：novadev:${res.code}`
    previewMarkdown.value = res.markdown || ''
    previewModalOpen.value = true
  } catch (e: any) {
    message.error(extractErr(e, '预览渲染失败'))
  }
}

async function openVersions(skill: any) {
  try {
    const rows: any = await aiPlatformApi.listSkillVersions(skill.id)
    skillVersions.value = (Array.isArray(rows) ? rows : []).map((r: any) => ({ ...r, _skill_id: skill.id }))
    versionsModal.value = true
  } catch (e: any) {
    message.error(extractErr(e, '读取版本历史失败'))
  }
}

async function rollback(skillId: string, ver: number) {
  try {
    await aiPlatformApi.rollbackSkill(skillId, ver)
    versionsModal.value = false
    message.success(`已回滚至版本 v${ver}`)
    await loadAll()
  } catch (e: any) {
    message.error(extractErr(e, '版本回滚失败'))
  }
}

function openCreateAgent() {
  isCreatingAgent.value = true
  agentForm.value = {
    code: '',
    name: '',
    layer: 'sub',
    route_alias: undefined,
    system_prompt: '你是专项测试分析子 Agent，负责精准核查并返回结构化事实结论。',
    tools: [],
    delegate_roles: [],
    skills: [],
    surfaces: ['assistant', 'claude', 'terminal'],
    max_tool_calls: 6,
    timeout_seconds: 60,
    thinking_budget: 0,
    enabled: true,
  }
  agentModalOpen.value = true
}

function openEditAgent(rec: any) {
  isCreatingAgent.value = false
  agentForm.value = {
    code: rec.code,
    name: rec.name,
    layer: rec.layer || 'sub',
    route_alias: rec.route_alias || undefined,
    system_prompt: rec.system_prompt || '',
    tools: Array.isArray(rec.tools) ? [...rec.tools] : [],
    delegate_roles: Array.isArray(rec.delegate_roles) ? [...rec.delegate_roles] : [],
    skills: Array.isArray(rec.skills) ? [...rec.skills] : [],
    surfaces: [...getEffectiveSurfaces(rec, rec.layer === 'main')],
    max_tool_calls: rec.max_tool_calls ?? 6,
    timeout_seconds: rec.timeout_seconds ?? 60,
    thinking_budget: rec.thinking_budget ?? 0,
    enabled: rec.enabled !== false,
  }
  agentModalOpen.value = true
}

async function saveAgent() {
  savingAgent.value = true
  try {
    if (isCreatingAgent.value) {
      if (!agentForm.value.code.trim() || !agentForm.value.name.trim()) {
        message.warning('请填写 Agent 编码与名称')
        return
      }
      await aiPlatformApi.createAgent({
        ...agentForm.value,
        route_alias: agentForm.value.route_alias || null,
      })
      message.success('自定义子 Agent 已创建，可在主 Agent (main) 的委派列表中勾选启用')
    } else {
      const { code, layer: _layer, ...rest } = agentForm.value
      await aiPlatformApi.updateAgent(code, {
        ...rest,
        route_alias: rest.route_alias || null,
      })
      message.success(`Agent [${code}] 配置已更新`)
    }
    agentModalOpen.value = false
    await loadAll()
  } catch (e: any) {
    message.error(extractErr(e, '保存 Agent 失败'))
  } finally {
    savingAgent.value = false
  }
}

async function toggleSkillSurface(rec: any, surface: string, checked: boolean) {
  const key = `skill:${rec.id}:${surface}`
  savingSurfaceKey.value = key
  const cur = getEffectiveSurfaces(rec)
  const next = checked
    ? Array.from(new Set([...cur, surface]))
    : cur.filter((s) => s !== surface)
  try {
    await aiPlatformApi.upsertSkill({
      code: rec.code,
      name: rec.name,
      scope: rec.scope || 'system',
      description: rec.description || '',
      when_to_use: rec.when_to_use || '',
      priority: rec.priority ?? 80,
      claude_enabled: next.includes('claude'),
      surfaces: next,
      triggers: Array.isArray(rec.triggers) ? rec.triggers : [],
      gated_tools: Array.isArray(rec.gated_tools) ? rec.gated_tools : [],
      body_md: rec.body_md || '',
      enabled: rec.enabled !== false,
      change_note: `调整生效端: ${next.join(',') || '无'}`,
    })
    rec.surfaces = next
    rec.claude_enabled = next.includes('claude')
    message.success(`技能「${rec.name}」生效端已更新`)
  } catch (e: any) {
    message.error(extractErr(e, '更新技能生效端失败'))
    await loadAll()
  } finally {
    savingSurfaceKey.value = null
  }
}

async function toggleAgentSurface(rec: any, surface: string, checked: boolean) {
  if (rec.layer === 'main') return
  const key = `agent:${rec.code}:${surface}`
  savingSurfaceKey.value = key
  const cur = getEffectiveSurfaces(rec, false)
  const next = checked
    ? Array.from(new Set([...cur, surface]))
    : cur.filter((s) => s !== surface)
  try {
    await aiPlatformApi.updateAgent(rec.code, { surfaces: next })
    rec.surfaces = next
    message.success(`Agent「${rec.name}」生效端已更新`)
  } catch (e: any) {
    message.error(extractErr(e, '更新 Agent 生效端失败'))
    await loadAll()
  } finally {
    savingSurfaceKey.value = null
  }
}

async function removeAgent(code: string) {
  try {
    await aiPlatformApi.deleteAgent(code)
    message.success(`已删除自定义 Agent: ${code}`)
    await loadAll()
  } catch (e: any) {
    message.error(extractErr(e, '删除 Agent 失败'))
  }
}

async function updateCarrierMode(val: 'main' | 'agent') {
  savingCarrierMode.value = true
  try {
    await aiPlatformApi.setCarrierMode(val)
    carrierMode.value = val
    message.success(`Claude MCP 载体模式已切换为：${val === 'main' ? '主 Agent 直连 (main)' : '内联子 Agent (agent)'}`)
  } catch (e: any) {
    message.error(extractErr(e, '切换载体模式失败'))
  } finally {
    savingCarrierMode.value = false
  }
}

async function syncTerminalHosts() {
  syncingTerminals.value = true
  try {
    const res: any = await aiPlatformApi.syncTerminalPlatformConfigs()
    const errs = Array.isArray(res?.errors) ? res.errors : []
    if (errs.length) {
      message.warning(`已同步 ${res?.synced_servers || 0} 台宿主机 / ${res?.synced_users || 0} 个用户，部分失败：${errs[0]}`)
    } else {
      message.success(`同步完成：${res?.synced_servers || 0} 台在线宿主机 / ${res?.synced_users || 0} 个用户 ~/.claude/ 已更新`)
    }
  } catch (e: any) {
    message.error(extractErr(e, '同步到终端宿主机失败'))
  } finally {
    syncingTerminals.value = false
  }
}

onMounted(loadAll)
</script>

<template>
  <div class="skills-agents-page">
    <div class="page-header">
      <div>
        <div class="page-title">Skill 技能中心与主/子 Agent 编排</div>
        <div class="page-sub">
          统一注册表 + 三端按需生效（AI 智能助手 / Claude 会话台 / Web 终端 CLI），单会话可在设置中二次覆写。
        </div>
      </div>
      <a-space>
        <a-button :loading="syncingTerminals" @click="syncTerminalHosts">
          <template #icon><CloudSyncOutlined /></template>
          同步到在线终端宿主机
        </a-button>
        <a-button :loading="loading" @click="loadAll">
          <template #icon><ReloadOutlined /></template>
          刷新
        </a-button>
      </a-space>
    </div>

    <div class="carrier-bar">
      <div class="carrier-left">
        <span class="carrier-lbl">Claude 会话台全局默认 MCP 载体模式（单会话可独立覆盖）：</span>
        <a-radio-group
          :value="carrierMode"
          :disabled="savingCarrierMode"
          size="small"
          @change="(e: any) => updateCarrierMode(e.target.value)"
        >
          <a-radio value="main">主 Agent 直连（main，默认推荐：响应快、细节完整）</a-radio>
          <a-radio value="agent">内联子 Agent（agent：仅传任务简报、隔离大段原始数据，省主上下文 Token）</a-radio>
        </a-radio-group>
      </div>
    </div>

    <a-card size="small" class="dark-card">
      <a-tabs>
        <a-tab-pane key="agents">
          <template #tab><ApartmentOutlined /> 主/子 Agent 分层委派编排</template>

          <!-- 可视化委派拓扑栏 -->
          <div v-if="mainAgentSpec" class="topology-box">
            <div class="topo-main" @click="openEditAgent(mainAgentSpec)">
              <div class="topo-badge">MAIN 主编排</div>
              <div class="topo-name">{{ mainAgentSpec.name }} ({{ mainAgentSpec.code }})</div>
              <div class="topo-meta">
                模型：{{ mainAgentSpec.route_alias || '默认主模型' }} · 点击编辑委派列表
              </div>
            </div>
            <div class="topo-arrow">━━ 并发委派 ━━▶</div>
            <div class="topo-subs">
              <div
                v-for="sub in delegatedAgentCards"
                :key="sub.code"
                class="topo-sub-card"
                @click="openEditAgent(sub)"
              >
                <div class="topo-sub-head">
                  <a-tag :color="sub.layer === 'leaf' ? 'cyan' : 'purple'" size="small">{{ sub.layer }}</a-tag>
                  <span>{{ sub.name }}</span>
                </div>
                <div class="topo-meta">
                  {{ sub.code }} · 工具 {{ (sub.tools || []).length }} · {{ sub.route_alias || '跟随默认' }}
                </div>
              </div>
              <div v-if="!delegatedAgentCards.length" class="topo-empty">
                尚未给 main 勾选可委派子 Agent（点击左侧主卡片配置）
              </div>
            </div>
          </div>

          <div style="margin-bottom: 12px; display: flex; justify-content: space-between; align-items: center">
            <span style="font-size: 12.5px; color: #8b949e">
              主 Agent 收到复杂跨域问题时会自动并行 delegate 给已勾选子 Agent，共享 JobWorkingMemory 去重缓存。
            </span>
            <a-button type="primary" size="small" @click="openCreateAgent">
              <PlusOutlined /> 新增自定义子 Agent
            </a-button>
          </div>

          <a-table
            :data-source="sortedAgents"
            :loading="loading"
            :pagination="false"
            :scroll="{ x: 1220 }"
            size="small"
            row-key="id"
            class="admin-compact-table"
          >
            <a-table-column title="Agent（名称 / 编码 / 层级）" width="220">
              <template #default="{ record }">
                <div class="agent-ident">
                  <div class="agent-ident-name">{{ record.name }}</div>
                  <div class="agent-ident-sub">
                    <span class="mono-code">{{ record.code }}</span>
                    <a-tag :color="record.layer === 'main' ? 'blue' : record.layer === 'sub' ? 'purple' : 'cyan'" size="small">
                      {{ record.layer }}
                    </a-tag>
                  </div>
                </div>
              </template>
            </a-table-column>
            <a-table-column title="生效端（勾选即生效）" width="225">
              <template #default="{ record }">
                <a-tooltip
                  :title="record.layer === 'main' ? 'main 固定仅作用于 AI 智能助手总编排，不会覆盖 Claude 会话台或终端主脑' : ''"
                >
                  <div class="surface-check-group">
                    <a-checkbox
                      v-for="opt in INLINE_SURFACES"
                      :key="opt.value"
                      :checked="getEffectiveSurfaces(record, record.layer === 'main').includes(opt.value)"
                      :disabled="record.layer === 'main' || savingSurfaceKey === `agent:${record.code}:${opt.value}`"
                      @change="(e: any) => toggleAgentSurface(record, opt.value, e.target.checked)"
                    >
                      {{ opt.label }}
                    </a-checkbox>
                  </div>
                </a-tooltip>
              </template>
            </a-table-column>
            <a-table-column title="委派子 Agent / 绑定 Skill（完整展示）">
              <template #default="{ record }">
                <div v-if="(record.delegate_roles || []).length || (record.skills || []).length" class="bindings-stack">
                  <div v-if="(record.delegate_roles || []).length" class="binding-line">
                    <span class="binding-lbl">委派</span>
                    <div class="binding-tags">
                      <a-tag v-for="r in record.delegate_roles || []" :key="`d-${r}`" color="geekblue">{{ r }}</a-tag>
                    </div>
                  </div>
                  <div v-if="(record.skills || []).length" class="binding-line">
                    <span class="binding-lbl">Skill</span>
                    <div class="binding-tags">
                      <a-tag v-for="sk in record.skills || []" :key="`s-${sk}`" color="green">{{ sk }}</a-tag>
                    </div>
                  </div>
                </div>
                <span v-else style="color: #6e7681">-</span>
              </template>
            </a-table-column>
            <a-table-column title="工具数" width="76" align="center">
              <template #default="{ record }">
                <span class="nowrap-cell">{{ (record.tools || []).length }} 个</span>
              </template>
            </a-table-column>
            <a-table-column title="模型路由" width="115">
              <template #default="{ record }">
                <a-tag v-if="record.route_alias" color="gold">{{ record.route_alias }}</a-tag>
                <span v-else class="nowrap-cell" style="color: #8b949e">跟随默认</span>
              </template>
            </a-table-column>
            <a-table-column title="操作" width="148" fixed="right">
              <template #default="{ record }">
                <a-space size="small">
                  <a-button size="small" type="primary" ghost @click="openEditAgent(record)">编辑编排</a-button>
                  <a-popconfirm v-if="record.code !== 'main'" title="确定删除该自定义 Agent？" @confirm="removeAgent(record.code)">
                    <a-button size="small" danger>删除</a-button>
                  </a-popconfirm>
                </a-space>
              </template>
            </a-table-column>
          </a-table>
        </a-tab-pane>

        <a-tab-pane key="skills">
          <template #tab><ThunderboltOutlined /> Skill 技能注册表（四源披露与版本回滚）</template>

          <div style="margin-bottom: 12px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap">
            <a-space wrap>
              <a-input-search v-model:value="skillSearch" placeholder="按编码、名称、描述搜索..." style="width: 240px" allow-clear size="small" />
              <a-segmented
                v-model:value="skillScopeFilter"
                size="small"
                :options="[
                  { label: '全部', value: 'all' },
                  { label: '全局系统', value: 'system' },
                  { label: '个人私有', value: 'personal' },
                ]"
              />
            </a-space>
            <a-button type="primary" size="small" @click="openCreateSkill">
              <PlusOutlined /> 新建 Skill 技能
            </a-button>
          </div>

          <a-table
            :data-source="filteredSkills"
            :loading="loading"
            :pagination="false"
            :scroll="{ x: 1220 }"
            size="small"
            row-key="id"
            class="admin-compact-table"
          >
            <a-table-column title="技能（名称 / 编码 / 作用域）" width="245">
              <template #default="{ record }">
                <div class="agent-ident">
                  <div class="agent-ident-name">{{ record.name }}</div>
                  <div class="agent-ident-sub">
                    <span class="mono-code">{{ record.code }}</span>
                    <a-tag :color="record.scope === 'system' ? 'blue' : 'purple'" size="small">{{ record.scope }}</a-tag>
                  </div>
                </div>
              </template>
            </a-table-column>
            <a-table-column title="触发词（完整展示）">
              <template #default="{ record }">
                <div v-if="(record.triggers || []).length" class="binding-tags">
                  <a-tag v-for="t in record.triggers || []" :key="t">{{ t }}</a-tag>
                </div>
                <span v-else style="color: #6e7681">-</span>
              </template>
            </a-table-column>
            <a-table-column title="生效端（勾选即生效）" width="225">
              <template #default="{ record }">
                <div class="surface-check-group">
                  <a-checkbox
                    v-for="opt in INLINE_SURFACES"
                    :key="opt.value"
                    :checked="getEffectiveSurfaces(record).includes(opt.value)"
                    :disabled="savingSurfaceKey === `skill:${record.id}:${opt.value}`"
                    @change="(e: any) => toggleSkillSurface(record, opt.value, e.target.checked)"
                  >
                    {{ opt.label }}
                  </a-checkbox>
                </div>
              </template>
            </a-table-column>
            <a-table-column title="启用" width="68" align="center">
              <template #default="{ record }">
                <a-switch
                  size="small"
                  :checked="record.enabled !== false"
                  @change="(v: any) => quickToggleSkill(record, 'enabled', Boolean(v))"
                />
              </template>
            </a-table-column>
            <a-table-column title="版本" data-index="active_version" width="62" align="center">
              <template #default="{ text }"><span class="nowrap-cell">v{{ text || 1 }}</span></template>
            </a-table-column>
            <a-table-column title="操作" width="205" fixed="right">
              <template #default="{ record }">
                <a-space size="small">
                  <a-button size="small" @click="openEditSkill(record)">编辑</a-button>
                  <a-button size="small" @click="previewClaudeMd(record)">插件预览</a-button>
                  <a-button size="small" @click="openVersions(record)">回滚</a-button>
                </a-space>
              </template>
            </a-table-column>
          </a-table>
        </a-tab-pane>

        <a-tab-pane key="repos" tab="代码仓库与知识源">
          <AiCodeReposPanel />
        </a-tab-pane>
      </a-tabs>
    </a-card>

    <!-- 新建/编辑 Agent 弹窗 -->
    <a-modal
      v-model:open="agentModalOpen"
      :title="isCreatingAgent ? '新增自定义子 Agent' : `编辑 Agent 编排：${agentForm.code}`"
      :confirm-loading="savingAgent"
      width="760px"
      ok-text="保存"
      cancel-text="取消"
      @ok="saveAgent"
    >
      <a-form layout="vertical">
        <a-row :gutter="12">
          <a-col :span="8">
            <a-form-item label="编码 (小写字母/下划线)" required>
              <a-input v-model:value="agentForm.code" :disabled="!isCreatingAgent" placeholder="如 perf_analyst" />
            </a-form-item>
          </a-col>
          <a-col :span="8">
            <a-form-item label="显示名称" required><a-input v-model:value="agentForm.name" /></a-form-item>
          </a-col>
          <a-col :span="8">
            <a-form-item label="层级">
              <a-select v-model:value="agentForm.layer" :disabled="!isCreatingAgent">
                <a-select-option value="sub">sub（专项子 Agent）</a-select-option>
                <a-select-option value="leaf">leaf（叶子检索 Agent）</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
        </a-row>

        <a-form-item label="生效端（控制哪些入口可使用该 Agent）">
          <a-checkbox-group
            v-model:value="agentForm.surfaces"
            :options="SURFACE_OPTIONS"
            :disabled="agentForm.layer === 'main'"
          />
          <div v-if="agentForm.layer === 'main'" style="font-size: 11.5px; color: #8b949e; margin-top: 4px">
            main 固定仅作用于「AI 智能助手」总编排，不会覆盖 Claude 会话台或 Web 终端主脑。
          </div>
        </a-form-item>

        <a-form-item v-if="agentForm.layer === 'main'" label="允许并行委派的子 Agent 列表（delegate_roles）">
          <a-select v-model:value="agentForm.delegate_roles" mode="multiple" placeholder="选择允许 main 委派的子 Agent">
            <a-select-option v-for="sa in delegatableSubAgents" :key="sa.code" :value="sa.code">
              {{ sa.code }} - {{ sa.name }} ({{ sa.layer }})
            </a-select-option>
          </a-select>
        </a-form-item>

        <a-form-item label="默认绑定 Skill 技能列表（skills）">
          <a-select v-model:value="agentForm.skills" mode="multiple" allow-clear placeholder="可选：为该 Agent 预绑定专属 Skill">
            <a-select-option v-for="sk in skills" :key="sk.code" :value="sk.code">
              {{ sk.code }} - {{ sk.name }}
            </a-select-option>
          </a-select>
        </a-form-item>

        <a-form-item label="默认挂载平台工具白名单（tools）">
          <a-select v-model:value="agentForm.tools" mode="multiple" placeholder="选择该 Agent 可直接调用的工具">
            <a-select-option v-for="t in toolCatalog" :key="t.name" :value="t.name">
              {{ t.name }} - {{ t.description }}
            </a-select-option>
          </a-select>
        </a-form-item>

        <a-row :gutter="12">
          <a-col :span="8">
            <a-form-item label="绑定模型路由（留空走网关默认）">
              <a-select
                v-model:value="agentForm.route_alias"
                allow-clear
                show-search
                placeholder="跟随默认聊天模型"
              >
                <a-select-option v-for="rt in gatewayRoutes" :key="rt.alias" :value="rt.alias">
                  {{ rt.alias }} ({{ rt.bucket }})
                </a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
          <a-col :span="5">
            <a-form-item label="最大工具步数">
              <a-input-number v-model:value="agentForm.max_tool_calls" :min="1" :max="40" style="width: 100%" />
            </a-form-item>
          </a-col>
          <a-col :span="5">
            <a-form-item label="超时(秒)">
              <a-input-number v-model:value="agentForm.timeout_seconds" :min="10" :max="600" style="width: 100%" />
            </a-form-item>
          </a-col>
          <a-col :span="6">
            <a-form-item label="Thinking 预算">
              <a-input-number v-model:value="agentForm.thinking_budget" :min="0" :max="32768" style="width: 100%" />
            </a-form-item>
          </a-col>
        </a-row>

        <a-form-item label="System Prompt 系统提示词">
          <a-textarea v-model:value="agentForm.system_prompt" :rows="6" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 新建/编辑 Skill 弹窗 -->
    <a-modal
      v-model:open="skillModalOpen"
      :title="isEditingSkill ? `编辑 Skill：${skillForm.code}` : '新建 Skill 技能'"
      :confirm-loading="savingSkill"
      width="780px"
      ok-text="保存并生成版本"
      cancel-text="取消"
      @ok="saveSkill"
    >
      <a-form layout="vertical">
        <a-row :gutter="12">
          <a-col :span="8">
            <a-form-item label="编码" required><a-input v-model:value="skillForm.code" :disabled="isEditingSkill" /></a-form-item>
          </a-col>
          <a-col :span="8">
            <a-form-item label="名称" required><a-input v-model:value="skillForm.name" /></a-form-item>
          </a-col>
          <a-col :span="8">
            <a-form-item label="作用域">
              <a-select v-model:value="skillForm.scope" :disabled="isEditingSkill">
                <a-select-option value="system">system（全局）</a-select-option>
                <a-select-option value="personal">personal（个人）</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
        </a-row>
        <a-form-item>
          <template #label>
            <span>L1 紧凑简介</span>
            <a-tag style="margin-left: 8px" :color="l1ByteLength > 200 ? 'orange' : 'green'" size="small">
              当前 {{ l1ByteLength }} / 200 字节
            </a-tag>
          </template>
          <a-input v-model:value="skillForm.description" placeholder="一句话说明该技能能做什么" />
        </a-form-item>
        <a-form-item label="触发适用说明 (when_to_use)">
          <a-input v-model:value="skillForm.when_to_use" placeholder="什么场景下触发此技能" />
        </a-form-item>
        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="触发关键词 (triggers，回车添加)">
              <a-select v-model:value="skillForm.triggers" mode="tags" placeholder="输入关键词后按回车" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="激活后解锁的工具 (gated_tools)">
              <a-select v-model:value="skillForm.gated_tools" mode="multiple" placeholder="选择激活此 Skill 后解锁的平台工具">
                <a-select-option v-for="t in toolCatalog" :key="t.name" :value="t.name">{{ t.name }}</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
        </a-row>
        <a-form-item label="生效端（按场景独立勾选，互不干扰）">
          <a-checkbox-group v-model:value="skillForm.surfaces" :options="SURFACE_OPTIONS" />
          <div style="font-size: 11.5px; color: #8b949e; margin-top: 4px">
            纯平台查询型建议选「助手 + 会话台」；工程/脚本/代码规范型建议选「会话台 + 终端 CLI」。
          </div>
        </a-form-item>
        <a-row :gutter="12">
          <a-col :span="8">
            <a-form-item label="优先级 (越小越靠前)">
              <a-input-number v-model:value="skillForm.priority" :min="1" :max="999" style="width: 100%" />
            </a-form-item>
          </a-col>
          <a-col :span="6">
            <a-form-item label="启用该技能">
              <a-switch v-model:checked="skillForm.enabled" />
            </a-form-item>
          </a-col>
          <a-col :span="10">
            <a-form-item label="变更备注">
              <a-input v-model:value="skillForm.change_note" />
            </a-form-item>
          </a-col>
        </a-row>
        <a-form-item label="L2 作业规程正文 (Markdown)">
          <a-textarea v-model:value="skillForm.body_md" :rows="8" style="font-family: ui-monospace, Menlo, monospace" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- Claude 插件预览弹窗 -->
    <a-modal v-model:open="previewModalOpen" :title="previewTitle" width="720px" :footer="null">
      <div style="display: flex; justify-content: flex-end; margin-bottom: 8px">
        <a-button size="small" @click="copyText(previewMarkdown)"><CopyOutlined /> 复制 Markdown</a-button>
      </div>
      <pre class="preview-code">{{ previewMarkdown }}</pre>
    </a-modal>

    <!-- 版本回滚弹窗 -->
    <a-modal v-model:open="versionsModal" title="Skill 历史版本与一键回滚" width="680px" :footer="null">
      <a-table :data-source="skillVersions" size="small" row-key="id" :pagination="false">
        <a-table-column title="版本" data-index="version" width="75">
          <template #default="{ text }">v{{ text }}</template>
        </a-table-column>
        <a-table-column title="变更说明" data-index="change_note" />
        <a-table-column title="时间" data-index="created_at" width="175" />
        <a-table-column title="操作" width="90">
          <template #default="{ record }">
            <a-popconfirm :title="`确定回滚至 v${record.version}？`" @confirm="rollback(record._skill_id, record.version)">
              <a-button size="small" type="link">回滚</a-button>
            </a-popconfirm>
          </template>
        </a-table-column>
      </a-table>
    </a-modal>
  </div>
</template>

<style scoped>
.skills-agents-page {
  height: calc(100vh - 104px);
  overflow-y: auto;
  padding: 16px 20px 32px;
  background: #0d1117;
  color: #e6edf3;
}
.page-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  margin-bottom: 16px;
}
.page-title {
  font-size: 18px;
  font-weight: 600;
  color: #f0f6fc;
}
.page-sub {
  margin-top: 4px;
  font-size: 13px;
  color: #8b949e;
}
.dark-card {
  background: #161b22;
  border-color: #30363d;
}
.carrier-bar {
  margin-bottom: 12px;
  padding: 10px 14px;
  background: #161b22;
  border: 1px solid #30363d;
  border-radius: 8px;
}
.carrier-left {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.carrier-lbl {
  font-size: 12.5px;
  font-weight: 500;
  color: #c9d1d9;
}
.topology-box {
  display: flex;
  align-items: center;
  gap: 14px;
  background: #0d1117;
  border: 1px solid #30363d;
  border-radius: 8px;
  padding: 14px;
  margin-bottom: 14px;
  flex-wrap: wrap;
}
.topo-main {
  background: linear-gradient(135deg, #132238, #161b22);
  border: 1px solid #388bfd;
  border-radius: 8px;
  padding: 10px 14px;
  min-width: 220px;
  cursor: pointer;
}
.topo-main:hover {
  border-color: #79c0ff;
}
.topo-badge {
  font-size: 11px;
  font-weight: 600;
  color: #79c0ff;
  margin-bottom: 4px;
}
.topo-name {
  font-size: 14px;
  font-weight: 600;
  color: #f0f6fc;
}
.topo-meta {
  font-size: 11.5px;
  color: #8b949e;
  margin-top: 3px;
}
.topo-arrow {
  color: #58a6ff;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}
.topo-subs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  flex: 1;
}
.topo-sub-card {
  background: #161b22;
  border: 1px solid #30363d;
  border-radius: 6px;
  padding: 8px 12px;
  cursor: pointer;
  min-width: 170px;
}
.topo-sub-card:hover {
  border-color: #bc8cff;
}
.topo-sub-head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 500;
  color: #e6edf3;
}
.topo-empty {
  font-size: 12.5px;
  color: #8b949e;
}
.preview-code {
  margin: 0;
  max-height: 460px;
  overflow: auto;
  background: #0d1117;
  border: 1px solid #30363d;
  border-radius: 6px;
  padding: 12px 14px;
  font-size: 12.5px;
  line-height: 1.6;
  color: #c9d1d9;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.admin-compact-table :deep(.ant-table-thead > tr > th) {
  white-space: nowrap;
}
.agent-ident {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.agent-ident-name {
  font-size: 13px;
  font-weight: 500;
  color: #f0f6fc;
  line-height: 1.35;
}
.agent-ident-sub {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.mono-code {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11.5px;
  color: #8b949e;
}
.surface-check-group {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  white-space: nowrap;
}
.surface-check-group :deep(.ant-checkbox-wrapper) {
  margin-inline-start: 0 !important;
  font-size: 12.5px;
  color: #c9d1d9;
}
.bindings-stack {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.binding-line {
  display: flex;
  align-items: flex-start;
  gap: 6px;
}
.binding-lbl {
  font-size: 11px;
  color: #8b949e;
  background: #21262d;
  border: 1px solid #30363d;
  border-radius: 4px;
  padding: 1px 5px;
  line-height: 18px;
  white-space: nowrap;
  flex-shrink: 0;
}
.binding-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.binding-tags :deep(.ant-tag) {
  margin-inline-end: 0;
}
.nowrap-cell {
  white-space: nowrap;
}
</style>
