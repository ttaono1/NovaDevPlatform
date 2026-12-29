/**
 * NovaDev 业务宿主侧 AI 适配器统一注册（IoC 启动装配）
 *
 * 在 frontend/src/main.ts 启动时调用一次，向纯 AI 中台注册 NovaDev 默认的业务域预设与草稿元数据。
 * 未来重构或新增业务模块（如 Wiki、项目计划）时，只需在此追加注册，无需改动 AI 中台核心组件。
 */
import { registerDomainPreset, setDefaultQuickPrompts } from '@/components/ai/domainAiPresets'
import { registerDraftType } from '@/components/ai/draftSchemas'

let initialized = false

export function registerNovadevAi(): void {
  if (initialized) return
  initialized = true

  setDefaultQuickPrompts([
    {
      label: '缺陷与执行态势',
      desc: '汇总我负责项目的缺陷及近 7 天通过率',
      prompt: '汇总我负责的所有项目当前缺陷态势和近7天执行通过率',
    },
    {
      label: '生成今日研发日报',
      desc: '自动汇总当日进展与风险项',
      prompt: '生成我今天的测试与研发日报（精简版+详细版）',
    },
    {
      label: '未闭环 P0/P1 缺陷',
      desc: '快速排查名下高优先级缺陷清单',
      prompt: '查一下我名下未关闭的高优 P0/P1 缺陷',
    },
    {
      label: '失败执行根因诊断',
      desc: '分析最近一次自动化失败记录',
      prompt: '帮我排查最近一次失败的接口测试执行记录并给出可能原因',
    },
  ])

  // 1. 注册 NovaDev 业务域 AI 快捷提示词预设
  registerDomainPreset({
    entityType: 'defect',
    displayLabel: '缺陷',
    prompts: [
      {
        label: '分析根因与排查方向',
        desc: '结合描述与历史记录定位可能根因',
        prompt: '结合当前缺陷的描述、严重程度与流转记录，分析最可能的根因并给出具体的代码/日志排查建议。',
      },
      {
        label: '生成回归测试用例',
        desc: '输出前置条件、步骤与预期结果',
        prompt: '针对当前缺陷，设计一组可直接执行的回归测试用例（含正常路径与边界场景）。',
      },
      {
        label: '总结缺陷要点',
        desc: '提炼复现条件与当前阻塞状态',
        prompt: '用精简结构总结当前缺陷的核心问题、复现要点和目前的处理进展。',
      },
      {
        label: '起草状态流转草稿',
        desc: '生成待确认的状态变更草稿卡',
        prompt: '请帮我评估当前缺陷状态，并起草一条状态流转草稿（先不要直接落库，生成确认草稿即可）。',
      },
    ],
  })

  registerDomainPreset({
    entityType: 'test_plan',
    displayLabel: '测试计划',
    aliases: ['plan'],
    prompts: [
      {
        label: '分析最近失败原因',
        desc: '排查最近执行失败步骤与自愈结果',
        prompt: '查询当前测试计划最近几次执行记录，归纳失败原因与不稳定场景，并区分服务端缺陷与脚本环境问题。',
      },
      {
        label: '汇总近 7 天通过率',
        desc: '生成测试执行态势简报',
        prompt: '汇总当前测试计划近 7 天的执行次数、通过率趋势和主要风险点。',
      },
      {
        label: '起草重跑计划草稿',
        desc: '生成待确认的触发执行草稿卡',
        prompt: '请为当前测试计划生成一条重新触发执行的确认草稿。',
      },
    ],
  })

  registerDomainPreset({
    entityType: 'project',
    displayLabel: '项目',
    prompts: [
      {
        label: '项目质量态势总览',
        desc: '汇总未闭环缺陷与 7 天执行通过率',
        prompt: '汇总当前项目的未闭环缺陷分布（重点标注 P0/P1）与近 7 天测试执行通过率。',
      },
      {
        label: '排查高优未闭环缺陷',
        desc: '列出重点关注的高危 Bug',
        prompt: '列出当前项目所有未关闭的 P0/P1 缺陷及对应责任人，给出优先推动建议。',
      },
      {
        label: '生成今日项目日报',
        desc: '精简版 + 详细版双格式',
        prompt: '基于当前项目今日的缺陷与执行数据，生成一份测试/研发日报（含精简版与详细版）。',
      },
    ],
  })

  registerDomainPreset({
    entityType: 'requirement',
    displayLabel: '需求文档',
    prompts: [
      {
        label: '评审需求边界与漏洞',
        desc: '识别模糊口径、异常分支与遗漏场景',
        prompt: '评审当前需求文档，指出潜在的需求模糊点、异常边界条件和跨模块影响风险。',
      },
      {
        label: '拆解核心测试点',
        desc: '按功能/异常/兼容维度梳理测试清单',
        prompt: '根据当前需求文档，按功能主流程、异常分支、权限与数据一致性维度梳理核心测试点清单。',
      },
      {
        label: '拆解研发任务清单',
        desc: '拆分前后端与测试可执行子任务',
        prompt: '把当前需求拆解为清晰的研发与测试任务清单，并标注依赖关系与风险项。',
      },
    ],
  })

  registerDomainPreset({
    entityType: 'wi_requirement',
    displayLabel: '需求工作项',
    prompts: [
      {
        label: '评审边界与漏洞',
        desc: '识别需求模糊口径、异常分支与变更风险',
        prompt: '请评审当前需求工作项的说明与验收标准，指出潜在的口径模糊点、异常边界条件、多端适配遗漏和跨模块影响风险。',
      },
      {
        label: '生成验收标准 (DoD)',
        desc: '输出可直接勾选的验收条目清单',
        prompt: '请为当前需求补充一组清晰、可验证的验收标准（DoD），涵盖主流程、异常兜底与性能/安全底线。',
      },
      {
        label: '拆解多端研测子任务',
        desc: '按后端/前端/端侧/测试给出任务与工时估算',
        prompt: '请将当前需求拆解为可执行的研发与测试子任务清单，注明建议端侧、预估工时（小时）及前置依赖顺序。',
      },
      {
        label: '提炼核心测试点',
        desc: '梳理功能主路径与高风险回归场景',
        prompt: '基于当前需求工作项，提炼核心测试点清单（功能正常流、边界与异常流、权限与并发一致性）。',
      },
    ],
  })

  registerDomainPreset({
    entityType: 'wi_task',
    displayLabel: '研发/测试任务',
    prompts: [
      {
        label: '拆解实现步骤清单',
        desc: '生成可直接勾选的 Checklist 与 L2 子任务建议',
        prompt: '请针对当前任务拆解具体的技术实现步骤检查清单（Checklist），标注关键改动点与注意事项。',
      },
      {
        label: '排查阻塞与风险',
        desc: '分析阻塞原因、上下游依赖与解阻方案',
        prompt: '结合当前任务描述、阻塞信息与关联需求，分析主要技术/协作风险并给出具体的解阻应对建议。',
      },
      {
        label: '生成自测验收清单',
        desc: '提测前必查的自测验证项',
        prompt: '为当前任务生成一份开发提测前自测检查清单（含联调点、回归影响面与边界数据验证）。',
      },
    ],
  })

  registerDomainPreset({
    entityType: 'project_plan',
    displayLabel: '项目计划',
    prompts: [
      {
        label: '识别延期与阻塞风险',
        prompt: '分析当前项目计划中的关键里程碑与延期风险项，给出纠偏建议。',
      },
      {
        label: '生成阶段进度汇报',
        prompt: '基于当前项目计划进展，生成一份面向管理层的精简阶段汇报。',
      },
    ],
  })

  registerDomainPreset({
    entityType: 'wiki',
    displayLabel: 'Wiki 文档',
    prompts: [
      {
        label: 'AI 润色与结构优化',
        prompt: '结合当前 Wiki 文档主题，给出结构优化建议与润色版本（Markdown 格式）。',
      },
      {
        label: '提炼行动项与摘要',
        prompt: '提炼当前文档的核心结论、关键约定以及待跟进的行动项清单。',
      },
    ],
  })

  registerDomainPreset({
    entityType: 'test_case',
    displayLabel: '测试用例',
    prompts: [
      {
        label: '审查步骤与边界覆盖',
        desc: '找出前置条件漏洞、模糊预期结果与漏测边界',
        prompt: '请评审当前测试用例的前置条件、操作步骤与预期结果，指出模糊表述、隐含依赖和遗漏的异常/多端边界场景，并给出优化后的步骤建议。',
      },
      {
        label: '补充多端适配检查点',
        desc: '针对 Web / Android / iOS 给出差异化验证要点',
        prompt: '请基于当前测试用例，补充在 Web、Android、iOS 不同端上的关键兼容与弱网/权限检查点。',
      },
      {
        label: '转为自动化实现思路',
        desc: '评估可自动化程度与接口/UI 断言建议',
        prompt: '请评估当前用例是否适合接口自动化或 UI 自动化，给出关键请求/页面断言点与测试数据准备方案。',
      },
    ],
  })

  registerDomainPreset({
    entityType: 'suite',
    displayLabel: '测试轮次/套件',
    aliases: ['execution_suite'],
    prompts: [
      {
        label: '汇总当前轮次阻塞与风险',
        desc: '梳理失败与阻塞用例，定位优先修复项',
        prompt: '请汇总当前测试轮次的执行率、通过率、主要失败与阻塞原因，给出是否具备放行条件的初步建议。',
      },
      {
        label: '整理待人工复核清单',
        desc: '聚焦 AI 执行冲突、缺证据与未执行用例',
        prompt: '请列出当前测试轮次中需要测试人员优先人工复核的高风险用例（失败/冲突/缺少证据/无法执行）。',
      },
    ],
  })

  registerDomainPreset({
    entityType: 'tm_plan',
    displayLabel: '手工测试计划',
    prompts: [
      {
        label: '评估发版质量门禁',
        desc: '按端核查执行率、通过率与高优缺陷',
        prompt: '请综合当前测试计划下各端（Web/Android/iOS）的测试轮次结果，评估是否满足发版质量门禁并列出剩余风险。',
      },
      {
        label: '生成阶段测试进展简报',
        desc: '输出可直接同步项目群的精简播报',
        prompt: '请基于当前测试计划各轮次进展，生成一份可直接发到飞书群的测试进度简报（含总体数据、已完成端、待跟进风险）。',
      },
    ],
  })

  // 2. 注册 NovaDev 默认草稿展示元数据
  registerDraftType({
    intentType: 'create_defect',
    actionLabel: '新建',
    actionColor: 'cyan',
    typeText: '缺陷 (defect)',
    adoptedLabel: '已导入',
  })
  registerDraftType({
    intentType: 'transition_defect',
    actionLabel: '流转',
    actionColor: 'blue',
    typeText: '缺陷状态流转',
    adoptedLabel: '已执行',
  })
  registerDraftType({
    intentType: 'trigger_test_plan',
    actionLabel: '触发',
    actionColor: 'purple',
    typeText: '测试计划执行',
    adoptedLabel: '已触发',
  })
  registerDraftType({
    intentType: 'dispatch_claude_batch',
    actionLabel: '派发',
    actionColor: 'geekblue',
    typeText: 'Claude 批量任务',
    adoptedLabel: '已派发',
  })
  registerDraftType({
    intentType: 'propose_scope_memory',
    actionLabel: '记忆',
    actionColor: 'gold',
    typeText: '项目长期记忆',
    adoptedLabel: '已入库',
  })
}
