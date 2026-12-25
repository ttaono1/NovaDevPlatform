<template>
  <div class="ui-comparison-workbench">
    <div class="page-header">
      <DiffOutlined class="header-icon" />
      <div>
        <h2>UI 比对测试</h2>
        <p class="header-desc">左侧选 Figma 设计稿，右侧放实际截图，一键比对出字号/像素/位置等测试点结果</p>
      </div>
    </div>

    <a-tabs v-model:activeKey="activeTab">
      <a-tab-pane key="compare" tab="对比">
        <!-- 第一行：配置区域 -->
        <a-row :gutter="16">
          <!-- 左：设计稿源配置 -->
          <a-col :span="12">
            <a-card size="small" title="Figma 设计稿源" style="min-height: 120px; display: flex; flex-direction: column; justify-content: space-between">
              <template #extra>
                <a-button size="small" type="link" @click="openFigmaModal">
                  <template #icon><setting-outlined /></template>新建/管理来源
                </a-button>
              </template>
              <div style="display: flex; flex-direction: column; gap: 8px">
                <a-select
                  v-model:value="selectedFrameId"
                  placeholder="选择已同步的 Figma 画板"
                  style="width: 100%"
                  show-search
                  :filter-option="filterFrameOption"
                  @change="onFrameChange"
                >
                  <a-select-option v-for="f in frames" :key="f.id" :value="f.id" :label="f.frame_name">
                    {{ f.frame_name }} <span v-if="f.theme_label">({{ f.theme_label }})</span> · v{{ f.version }}
                  </a-select-option>
                </a-select>

                <div v-if="themeSiblings.length > 1" class="theme-chips">
                  <a-tag
                    v-for="s in themeSiblings"
                    :key="s.id"
                    :color="s.id === selectedFrameId ? 'blue' : 'default'"
                    style="cursor: pointer"
                    @click="selectedFrameId = s.id; onFrameChange()"
                  >
                    {{ s.theme_label || '默认' }}
                  </a-tag>
                </div>
              </div>
            </a-card>
          </a-col>

          <!-- 右：实际截图源配置 -->
          <a-col :span="12">
            <a-card size="small" title="实际截图来源" style="min-height: 120px; display: flex; flex-direction: column; justify-content: space-between">
              <template #extra>
                <a-button v-if="screenshotPreviewUrl && screenshotSource === 'upload'" size="small" type="link" @click="triggerFileInput">
                  <template #icon><upload-outlined /></template>重新上传
                </a-button>
              </template>
              
              <div style="display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; width: 100%">
                <a-radio-group v-model:value="screenshotSource" size="small">
                  <a-radio-button value="upload">上传/粘贴</a-radio-button>
                  <a-radio-button value="scenario">关联 UI 场景</a-radio-button>
                </a-radio-group>
                
                <span v-if="screenshotPreviewUrl && screenshotSource === 'upload'" style="font-size: 12px; color: rgba(255, 255, 255, 0.45); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 240px" :title="screenshotFile?.name">
                  已载入: {{ screenshotFile?.name || '剪贴板粘贴截图' }}
                </span>
              </div>

              <div v-if="screenshotSource === 'scenario'">
                <a-select v-model:value="selectedScenarioId" placeholder="选择 UI 场景" style="width: 100%" show-search>
                  <a-select-option v-for="s in scenarios" :key="s.id" :value="s.id">{{ s.name }}</a-select-option>
                </a-select>
              </div>

              <div
                v-if="!screenshotPreviewUrl && screenshotSource === 'upload'"
                class="paste-zone"
                style="min-height: 40px; border: 1px dashed rgba(255, 255, 255, 0.15); border-radius: 6px; display: flex; align-items: center; justify-content: center; cursor: pointer; background: rgba(255, 255, 255, 0.02)"
                @click="triggerFileInput"
              >
                <div style="display: flex; align-items: center; gap: 8px; color: rgba(255, 255, 255, 0.65)">
                  <upload-outlined style="font-size: 16px" />
                  <span style="font-size: 13px">点击上传，或 Ctrl+V 粘贴剪贴板截图</span>
                </div>
                <input ref="fileInputRef" type="file" accept="image/*" style="display: none" @change="onFileSelected" />
              </div>
              <input v-else-if="screenshotSource === 'upload'" ref="fileInputRef" type="file" accept="image/*" style="display: none" @change="onFileSelected" />
            </a-card>
          </a-col>
        </a-row>

        <!-- 第二行：画布区域（上下完全对齐） -->
        <a-row :gutter="16" style="margin-top: 12px">
          <!-- 左：设计稿画布 -->
          <a-col :span="12">
            <a-card size="small" title="设计稿对比区域" body-style="flex: 1; display: flex; flex-direction: column" style="min-height: 460px; display: flex; flex-direction: column">
              <div v-if="selectedFrame" style="flex: 1">
                <ImageRegionSelector
                  :image-url="designFrameApi.referenceImageUrl(selectedFrame.id)"
                  v-model="designRegion"
                />
              </div>
              <a-empty v-else description="请在上方选择 Figma 画板" style="margin: auto" />
            </a-card>
          </a-col>

          <!-- 右：实际截图画布 -->
          <a-col :span="12">
            <a-card size="small" title="实际截图对比区域" body-style="flex: 1; display: flex; flex-direction: column" style="min-height: 460px; display: flex; flex-direction: column">
              <div v-if="screenshotPreviewUrl && screenshotSource === 'upload'" style="flex: 1">
                <ImageRegionSelector :image-url="screenshotPreviewUrl" v-model="actualRegion" />
              </div>
              <div v-else-if="screenshotSource === 'scenario' && selectedScenarioId" style="margin: auto; width: 100%; text-align: center; padding: 24px">
                <a-alert
                  type="info"
                  show-icon
                  message="已关联 UI 场景，点击下方「开始比对」将拉取该场景最新执行的截图进行比对"
                />
              </div>
              <a-empty v-else description="请在上方上传实际截图或关联 UI 场景" style="margin: auto" />
            </a-card>
          </a-col>
        </a-row>

        <a-card size="small" style="margin-top: 12px">
          <a-space wrap>
            <span>比对模式:</span>
            <a-radio-group v-model:value="compareEngine" button-style="solid" size="small">
              <a-radio-button value="algorithm">算法比对 (混合模式)</a-radio-button>
              <a-radio-button value="ai_direct">大模型直接对比 🤖</a-radio-button>
            </a-radio-group>
            <span>比对名称:</span>
            <a-input v-model:value="compareName" :placeholder="defaultCompareName || '不填则用画板名+时间'" style="width: 180px" />

            <template v-if="compareEngine === 'algorithm'">
              <span>容差规则:</span>
              <a-select v-model:value="selectedProfileId" style="width: 180px" placeholder="选择容差规则模板">
                <a-select-option v-for="p in profiles" :key="p.id" :value="p.id">{{ p.name }}</a-select-option>
              </a-select>
              <a-tooltip :title="aiModels.length === 0 ? '未配置可用的AI视觉模型，请先在系统设置里添加一个模型' : ''">
                <a-checkbox v-model:checked="autoAiRecheckEnabled" :disabled="aiModels.length === 0">完成后自动AI复核</a-checkbox>
              </a-tooltip>
              <a-select
                v-if="autoAiRecheckEnabled"
                v-model:value="aiAnalyzeModelId"
                style="width: 180px"
                placeholder="选择支持视觉的AI模型"
              >
                <a-select-option v-for="m in aiModels" :key="m.id" :value="m.id">{{ m.name }}</a-select-option>
              </a-select>
            </template>

            <template v-else>
              <span>视觉大模型:</span>
              <a-select v-model:value="aiAnalyzeModelId" style="width: 200px" placeholder="选择支持视觉的AI模型" allow-clear>
                <a-select-option v-for="m in aiModels" :key="m.id" :value="m.id">{{ m.name }}（{{ m.provider }}）</a-select-option>
              </a-select>
              <span>提示词模板:</span>
              <a-select v-model:value="aiAnalyzePromptId" style="width: 200px" placeholder="提示词模板(默认标准比对)" allow-clear>
                <a-select-option v-for="p in aiComparisonPrompts" :key="p.id" :value="p.id">{{ p.name }}</a-select-option>
              </a-select>
            </template>

            <a-button type="primary" :loading="running" :disabled="!canRun" @click="startCompare">开始比对</a-button>
          </a-space>
        </a-card>

        <!-- 结果区 -->
        <a-card v-if="execution" size="small" title="比对结果" style="margin-top: 12px">
          <a-spin :spinning="polling">
            <!-- 标准报告结论:应用AI矫正前是算法原始判定,应用后这里就是最终结论(status/summary
                 在应用时已在后端按AI矫正结果重算过),不用另开一个"最终报告"区块重复展示。 -->
            <div class="final-report-banner" :class="'report-' + execution.status">
              <div class="report-verdict">
                <component :is="execution.status === 'passed' ? CheckCircleFilled : (execution.status === 'warning' ? ExclamationCircleFilled : CloseCircleFilled)" />
                {{ execution.status === 'passed' ? '符合UI预期' : (execution.status === 'warning' ? '存在轻微差异' : '不符合UI预期') }}
              </div>
              <div class="report-meta">
                <a-tag v-if="execution.comparison_mode === 'ai_direct'" color="purple" style="font-size: 13px; padding: 2px 10px; margin-left: 0">
                  <robot-outlined /> 大模型直接对比结论
                </a-tag>
                <a-tag v-else-if="execution.ai_correction_applied" color="purple" style="font-size: 13px; padding: 2px 10px; margin-left: 0">
                  <robot-outlined /> 结论已按 AI 复核矫正
                </a-tag>
                <span v-else>算法原始判定{{ execution.ai_analysis_status === 'completed' ? '（AI 复核意见见下方，尚未应用）' : '' }}</span>
              </div>
            </div>

            <a-space style="margin: 12px 0">
              <a-tag :color="verdictColor(execution.status)" style="font-size: 14px; padding: 4px 12px">
                {{ verdictLabel(execution.status) }}
              </a-tag>
              <a-tag v-if="execution.comparison_mode === 'ai_direct'" color="purple">大模型直接对比</a-tag>
              <span v-if="execution.overall_similarity != null">整体相似度: {{ execution.overall_similarity }}%</span>
              <span v-if="execution.profile_name && execution.comparison_mode !== 'ai_direct'">容差规则: <a-tag color="blue">{{ execution.profile_name }}</a-tag></span>
              <span v-if="execution.summary">
                通过 {{ execution.summary.passed || 0 }} / 警告 {{ execution.summary.warning || 0 }} / 失败 {{ execution.summary.failed || 0 }}
              </span>
              <span v-if="designRegion || actualRegion" style="color: #d46b08">本次仅比对框选区域,非整页</span>
            </a-space>

            <!-- AI 分析矫正:算法(尤其视觉模式)精度有限,容易把没问题的地方判成失败/警告,
                 这里让视觉大模型结合两张图对每个失败/警告点做一次人工走走式复核。 -->
            <a-card size="small" class="ai-analysis-card" v-if="execution.status !== 'pending' && execution.status !== 'running'">
              <template #title>
                <div style="display: flex; align-items: center; gap: 8px; font-size: 14px; font-weight: 600; color: #1890ff">
                  <robot-outlined style="font-size: 16px" />
                  <span>AI 视觉大模型比对复核与矫正</span>
                </div>
              </template>
              <div style="padding: 4px 8px">
                <template v-if="execution.ai_analysis_status === 'none' || !execution.ai_analysis_status">
                  <a-space wrap :size="16">
                    <span style="color: rgba(255, 255, 255, 0.65)">自动识别算法可能存在误差，可通过智能视觉大模型对偏差进行二次复核判定：</span>
                    <a-space>
                      <a-select v-model:value="aiAnalyzeModelId" placeholder="选择视觉模型(建议 GPT-4o)" style="width: 240px" allow-clear>
                        <template #prefix><robot-outlined style="color: rgba(255,255,255,0.45)" /></template>
                        <a-select-option v-for="m in aiModels" :key="m.id" :value="m.id">{{ m.name }}（{{ m.provider }}）</a-select-option>
                      </a-select>
                      <a-select v-model:value="aiAnalyzePromptId" placeholder="提示词模板(默认标准比对)" style="width: 240px" allow-clear>
                        <template #prefix><info-circle-outlined style="color: rgba(255,255,255,0.45)" /></template>
                        <a-select-option v-for="p in aiComparisonPrompts" :key="p.id" :value="p.id">{{ p.name }}</a-select-option>
                      </a-select>
                      <a-button type="primary" @click="startAiAnalyze()">
                        <template #icon><play-circle-outlined /></template>发起 AI 复核
                      </a-button>
                    </a-space>
                  </a-space>
                </template>
                <template v-else-if="execution.ai_analysis_status === 'running'">
                  <div style="display: flex; align-items: center; gap: 12px; padding: 8px 0">
                    <a-spin size="small" />
                    <span style="color: #1890ff">AI 正在结合两张图逐条分析复核中，请稍候...</span>
                  </div>
                </template>
                <template v-else-if="execution.ai_analysis_status === 'failed'">
                  <div style="margin-bottom: 12px; color: #ff4d4f">
                    <exclamation-circle-outlined style="margin-right: 6px" />
                    AI 分析失败: {{ execution.ai_analysis || '未知错误' }}
                  </div>
                  <!-- 失败大概率是模型选错了(比如选了个不支持看图的纯文本模型),重试前必须能
                       重新选模型,不能只给个"重新发起"傻乎乎地拿同一个必挂的模型再试一次。 -->
                  <a-space wrap :size="16">
                    <span style="color: rgba(255, 255, 255, 0.65)">换一个视觉模型再试（比如 GPT-4o 等支持看图的模型）：</span>
                    <a-space>
                      <a-select v-model:value="aiAnalyzeModelId" placeholder="选择视觉模型(建议 GPT-4o)" style="width: 240px" allow-clear>
                        <template #prefix><robot-outlined style="color: rgba(255,255,255,0.45)" /></template>
                        <a-select-option v-for="m in aiModels" :key="m.id" :value="m.id">{{ m.name }}（{{ m.provider }}）</a-select-option>
                      </a-select>
                      <a-select v-model:value="aiAnalyzePromptId" placeholder="提示词模板(默认标准比对)" style="width: 240px" allow-clear>
                        <template #prefix><info-circle-outlined style="color: rgba(255,255,255,0.45)" /></template>
                        <a-select-option v-for="p in aiComparisonPrompts" :key="p.id" :value="p.id">{{ p.name }}</a-select-option>
                      </a-select>
                      <a-button type="primary" size="small" @click="startAiAnalyze()">
                        <template #icon><reload-outlined /></template>重新发起
                      </a-button>
                    </a-space>
                  </a-space>
                </template>
                <template v-else-if="execution.ai_analysis_status === 'completed'">
                  <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; flex-wrap: wrap; gap: 8px">
                    <div style="display: flex; align-items: center; gap: 8px">
                      <span style="color: rgba(255, 255, 255, 0.65)">AI 复核结论：</span>
                      <a-tag v-if="execution.ai_corrected_status" :color="verdictColor(execution.ai_corrected_status)" style="font-size: 13px; font-weight: 500">
                        {{ verdictLabel(execution.ai_corrected_status) }}
                      </a-tag>
                      <a-tag v-if="execution.ai_correction_applied" color="purple">已应用为正式结论</a-tag>
                    </div>
                    <a-space>
                      <a-popconfirm
                        v-if="!execution.ai_correction_applied"
                        title="确认应用 AI 矫正结果？每个测试点会用 AI 复核判定(没被AI复核过的点保留算法原判)重新计算最终结论，算法原始判定不会丢失，仍可在下方测试点表格里查看。"
                        @confirm="applyAiCorrection"
                      >
                        <a-button size="small" type="primary">
                          <template #icon><check-circle-filled /></template>应用矫正结果
                        </a-button>
                      </a-popconfirm>
                      <a-select v-model:value="aiAnalyzeModelId" placeholder="换个模型" size="small" style="width: 200px" allow-clear>
                        <a-select-option v-for="m in aiModels" :key="m.id" :value="m.id">{{ m.name }}（{{ m.provider }}）</a-select-option>
                      </a-select>
                      <a-button size="small" type="link" @click="startAiAnalyze()">
                        <template #icon><reload-outlined /></template>重新复核
                      </a-button>
                    </a-space>
                  </div>
                  <div class="ai-report-text">{{ execution.ai_analysis }}</div>
                </template>
              </div>
            </a-card>

            <a-tabs v-model:activeKey="resultViewMode" size="small">
              <a-tab-pane key="overlay" tab="叠加高亮">
                <img v-if="execution.status !== 'pending' && execution.status !== 'running'" :src="overlayImageUrl" class="result-img" />
              </a-tab-pane>
              <a-tab-pane key="sideBySide" tab="左右对照">
                <a-row :gutter="8">
                  <a-col :span="12"><img v-if="selectedFrame" :src="designFrameApi.referenceImageUrl(selectedFrame.id)" class="result-img" /></a-col>
                  <a-col :span="12"><img :src="comparisonExecutionApi.screenshotUrl(execution.id)" class="result-img" /></a-col>
                </a-row>
              </a-tab-pane>
              <a-tab-pane key="slider" tab="滑块对比">
                <div class="slider-compare" v-if="selectedFrame">
                  <img :src="comparisonExecutionApi.screenshotUrl(execution.id)" class="slider-base" />
                  <div class="slider-overlay" :style="{ clipPath: `inset(0 ${100 - sliderPos}% 0 0)` }">
                    <img :src="designFrameApi.referenceImageUrl(selectedFrame.id)" class="slider-base" />
                  </div>
                  <a-slider v-model:value="sliderPos" :min="0" :max="100" style="margin-top: 8px" />
                </div>
              </a-tab-pane>
            </a-tabs>

            <a-table
              :data-source="points"
              :columns="pointColumns"
              size="small"
              row-key="id"
              style="margin-top: 12px"
              :pagination="pointPagination"
              @change="(pag: any) => { pointPagination.current = pag.current; pointPagination.pageSize = pag.pageSize; }"
              :custom-row="(record: any) => ({ style: 'cursor: pointer', onClick: () => openPointDetail(record) })"
            >
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'verdict'">
                  <a-tag :color="verdictColor(record.verdict)">{{ verdictLabel(record.verdict) }}</a-tag>
                  <a-tooltip v-if="record.ai_verdict && record.ai_verdict !== record.verdict" :title="'AI复核理由：' + (record.ai_reason || '无')">
                    <a-tag :color="verdictColor(record.ai_verdict)" class="ai-verdict-tag">AI: {{ verdictLabel(record.ai_verdict) }}</a-tag>
                  </a-tooltip>
                  <a-tooltip v-else-if="record.ai_verdict" title="AI 复核结论与算法一致">
                    <span class="ai-verdict-same">✓ AI同意</span>
                  </a-tooltip>
                </template>
                <template v-else-if="column.key === 'point_type'">
                  {{ pointTypeLabel(record.point_type) }}
                  <a-tooltip v-if="record.is_estimated" title="该数值为图像识别估算,非精确测量,建议人工复核后再判定为缺陷">
                    <span class="estimated-badge">ⓘ 估算值</span>
                  </a-tooltip>
                </template>
                <template v-else-if="column.key === 'expected_value'">{{ formatValue(record.expected_value) }}</template>
                <template v-else-if="column.key === 'actual_value'">{{ formatValue(record.actual_value) }}</template>
                <template v-else-if="column.key === 'diff_value'">{{ record.diff_value != null ? record.diff_value.toFixed(2) : '-' }}</template>
              </template>
            </a-table>

            <!-- 「保存为比对测试」暂时隐藏 -->
            <a-button
              v-if="false && execution.status !== 'pending' && execution.status !== 'running'"
              style="margin-top: 12px"
              @click="openSaveAsTestModal"
            >
              保存为比对测试
            </a-button>
          </a-spin>
        </a-card>
      </a-tab-pane>

      <a-tab-pane key="history" tab="历史记录">
        <a-table :data-source="historyList" :loading="historyLoading" row-key="id" size="small" :pagination="historyPagination" @change="(pag: any) => { historyPagination.current = pag.current; historyPagination.pageSize = pag.pageSize; }">
          <a-table-column title="比对名称">
            <template #default="{ record }">{{ historyItemName(record) }}</template>
          </a-table-column>
          <a-table-column title="状态" data-index="status">
            <template #default="{ record }">
              <a-tag :color="verdictColor(record.status)">{{ verdictLabel(record.status) }}</a-tag>
              <a-tag v-if="record.ai_correction_applied" color="purple">已应用AI矫正</a-tag>
            </template>
          </a-table-column>
          <a-table-column title="比对模式" data-index="comparison_mode" />
          <a-table-column title="容差规则">
            <template #default="{ record }">
              <a-tag color="blue">{{ record.profile_name || '标准' }}</a-tag>
            </template>
          </a-table-column>
          <a-table-column title="整体相似度" data-index="overall_similarity" />
          <a-table-column title="触发方式" data-index="trigger_type" />
          <a-table-column title="创建时间" data-index="created_at" />
          <a-table-column title="操作">
            <template #default="{ record }">
              <a @click="viewHistoryExecution(record)">查看</a>
            </template>
          </a-table-column>
        </a-table>
      </a-tab-pane>
    </a-tabs>

    <!-- Figma 新建/管理设计稿来源 弹窗 -->
    <a-modal v-model:open="figmaModalVisible" title="新建/管理设计稿来源" width="640px" :footer="null" class="figma-modal">
      <a-tabs v-model:activeKey="figmaModalTab" type="card">
        <a-tab-pane key="token" tab="Figma Token 设置">
          <template #tab>
            <span><setting-outlined />Figma Token 设置</span>
          </template>
          <div class="modal-tab-body">
            <a-alert
              :type="figmaConfig.status === 'connected' ? 'success' : (figmaConfig.configured ? 'warning' : 'info')"
              show-icon
              style="margin-bottom: 20px"
              :message="figmaTokenStatusText"
            />
            <a-form layout="vertical" style="background: rgba(255,255,255,0.01); padding: 20px; border-radius: 8px; border: 1px solid rgba(255,255,255,0.05)">
              <a-form-item label="Figma Personal Access Token" required>
                <a-input-password
                  v-model:value="figmaTokenInput"
                  style="width: 100%"
                  size="large"
                  placeholder="figd_ 开头的字符串"
                >
                  <template #prefix><key-outlined style="color: rgba(255,255,255,0.45)" /></template>
                </a-input-password>
              </a-form-item>
              <a-space :size="12">
                <a-button type="primary" :loading="savingToken" @click="saveFigmaToken">
                  <template #icon><save-outlined /></template>保存配置
                </a-button>
                <a-button :loading="testingToken" @click="testFigmaToken">
                  <template #icon><sync-outlined /></template>测试连接
                </a-button>
              </a-space>
            </a-form>
            
            <a-alert type="info" show-icon style="margin-top: 16px" class="token-hint-alert">
              <template #description>
                <div style="font-size: 12px; line-height: 1.6">
                  <strong>全平台共享一个 Token（不区分项目/用户）</strong>，只需配置一次。为了安全性，建议仅勾选以下<strong>只读权限</strong>：
                  <ul style="margin: 4px 0 0 16px; padding: 0">
                    <li><code>Files</code>: <code>Read the contents of and render images from files</code> / <code>Read metadata of files</code></li>
                    <li><code>Users</code>: <code>Read the current user's name, email, and profile image</code></li>
                  </ul>
                  请不要勾选任何写权限（Write Permissions）。
                </div>
              </template>
            </a-alert>
          </div>
        </a-tab-pane>

        <a-tab-pane key="new" tab="新建导入">
          <template #tab>
            <span><cloud-upload-outlined />新建导入</span>
          </template>
          <div class="modal-tab-body">
            <a-form layout="vertical" style="background: rgba(255,255,255,0.01); padding: 20px; border-radius: 8px; border: 1px solid rgba(255,255,255,0.05); margin-bottom: 20px">
              <a-form-item label="设计稿名称" required>
                <a-input v-model:value="newSource.name" style="width: 100%" placeholder="如：XX App 首页设计" />
              </a-form-item>
              <a-form-item label="Figma 文件链接" required>
                <a-input v-model:value="newSource.figma_file_url" style="width: 100%" placeholder="https://www.figma.com/design/..." >
                  <template #prefix><link-outlined style="color: rgba(255,255,255,0.45)" /></template>
                </a-input>
              </a-form-item>
              <a-button type="primary" :loading="creatingSource" @click="createSourceAndPreview">
                <template #icon><sync-outlined /></template>拉取 Frame 列表
              </a-button>
            </a-form>

            <div v-if="previewFrameList.length" class="frame-preview-block">
              <div class="frame-preview-toolbar">
                <a-checkbox :checked="allFramesChecked" :indeterminate="someFramesChecked" @change="toggleSelectAll" style="font-weight: 500">
                  全选（共 {{ previewFrameList.length }} 个 Frame）
                </a-checkbox>
                <span class="checked-count">已选择 <strong style="font-size: 15px">{{ checkedFrameCount }}</strong> 个</span>
              </div>
              <div class="frame-preview-list">
                <div v-for="item in previewFrameList" :key="item.figma_node_id" class="frame-preview-item">
                  <a-checkbox v-model:checked="item._checked">
                    <span class="frame-name-text">{{ item.frame_name }}</span>
                    <a-tag class="frame-size-tag">{{ Math.round(item.width) }} × {{ Math.round(item.height) }}</a-tag>
                  </a-checkbox>
                </div>
              </div>
              <div style="margin-top: 16px">
                <a-button type="primary" size="large" :loading="syncing" :disabled="!checkedFrameCount" @click="doSync" style="min-width: 180px">
                  <template #icon><cloud-upload-outlined /></template>同步选中的 {{ checkedFrameCount }} 个 Frame
                </a-button>
                <a-alert v-if="syncing" style="margin-top: 12px" type="info" message="同步中，解析图层并下载大图资源可能需要一定时间，请耐心等待..." show-icon />
              </div>
            </div>
          </div>
        </a-tab-pane>

        <a-tab-pane key="manage" tab="已接入的设计稿">
          <template #tab>
            <span><diff-outlined />已接入的设计稿</span>
          </template>
          <div class="modal-tab-body">
            <a-empty v-if="!designSources.length" description="还没有接入任何设计稿" style="margin: 40px 0" />
            <a-list v-else :data-source="designSources" size="small" style="background: rgba(255,255,255,0.01); border: 1px solid rgba(255,255,255,0.05); border-radius: 8px; padding: 0 12px">
              <template #renderItem="{ item }">
                <a-list-item class="source-list-item">
                  <div class="source-info">
                    <span class="source-name">{{ item.name }}</span>
                    <a-tag :color="sourceStatusColor(item.sync_status)" style="font-weight: 500">{{ sourceStatusLabel(item.sync_status) }}</a-tag>
                    <a-tooltip v-if="item.sync_error" :title="item.sync_error">
                      <span class="source-error-hint"><exclamation-circle-outlined /> 查看失败原因</span>
                    </a-tooltip>
                  </div>
                  <template #actions>
                    <a-popconfirm title="确定删除该设计稿来源及同步的所有图层数据吗？此操作不可逆。" @confirm="deleteSource(item.id)">
                      <a-button type="text" danger size="small">
                        <template #icon><delete-outlined /></template>删除
                      </a-button>
                    </a-popconfirm>
                  </template>
                </a-list-item>
              </template>
            </a-list>
          </div>
        </a-tab-pane>
      </a-tabs>
    </a-modal>

    <!-- 保存为比对测试 弹窗 -->
    <a-modal v-model:open="saveModalVisible" title="保存为比对测试" @ok="doSaveAsTest" :confirm-loading="saving">
      <a-form layout="vertical">
        <a-form-item label="测试名称"><a-input v-model:value="saveForm.name" /></a-form-item>
        <a-form-item label="描述(可选)"><a-textarea v-model:value="saveForm.description" /></a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch, h } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  DiffOutlined,
  UploadOutlined,
  RobotOutlined,
  InfoCircleOutlined,
  PlayCircleOutlined,
  ReloadOutlined,
  ExclamationCircleOutlined,
  SettingOutlined,
  KeyOutlined,
  SaveOutlined,
  SyncOutlined,
  LinkOutlined,
  CloudUploadOutlined,
  DeleteOutlined,
  CheckCircleFilled,
  ExclamationCircleFilled,
  CloseCircleFilled,
} from '@ant-design/icons-vue'
import ImageRegionSelector from '@/components/ImageRegionSelector.vue'
import {
  designSourceApi, designFrameApi, comparisonProfileApi, comparisonApi,
  comparisonExecutionApi, figmaConfigApi,
} from '@/modules/ui-testing/api/uiComparisonApi'
import { scenarioApi } from '@/modules/api-testing/api/apiTestApi'
import { settingsApi } from '@/api'

const activeTab = ref('compare')

// ------- 设计稿 -------
const frames = ref<any[]>([])
const selectedFrameId = ref<string>()
const selectedFrame = computed(() => frames.value.find(f => f.id === selectedFrameId.value))
const themeSiblings = ref<any[]>([])
const designRegion = ref<any>(null)

function filterFrameOption(input: string, option: any) {
  return (option.label || '').toLowerCase().includes(input.toLowerCase())
}

async function loadFrames() {
  frames.value = (await designFrameApi.list({ only_latest: true })) as any
}

async function onFrameChange() {
  designRegion.value = null
  if (!selectedFrameId.value) {
    themeSiblings.value = []
    return
  }
  themeSiblings.value = (await designFrameApi.themeSiblings(selectedFrameId.value)) as any
}

// ------- 实际截图 -------
const screenshotSource = ref<'upload' | 'scenario'>('upload')
const scenarios = ref<any[]>([])
const selectedScenarioId = ref<string>()
const screenshotFile = ref<File>()
const screenshotPreviewUrl = ref<string>()
const actualRegion = ref<any>(null)
const fileInputRef = ref<HTMLInputElement>()

function triggerFileInput() {
  // "重新选择"链接场景下即使已经有图也要能重新触发选择框,不再限定"必须还没选过图"
  if (screenshotSource.value === 'upload') fileInputRef.value?.click()
}

function setScreenshotFile(file: File) {
  screenshotFile.value = file
  actualRegion.value = null
  if (screenshotPreviewUrl.value) URL.revokeObjectURL(screenshotPreviewUrl.value)
  screenshotPreviewUrl.value = URL.createObjectURL(file)
}

function onFileSelected(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (file) setScreenshotFile(file)
}

function handlePaste(e: ClipboardEvent) {
  // 挂在 document 上而不是某个 div 上,这样不管当前有没有已选图片(选完之后粘贴区那个
  // div 就被"已选择"提示条替掉了),Ctrl+V 随时都能用来替换当前截图,不需要先点回那个
  // 特定区域才有焦点。弹窗打开时(比如 Figma 弹窗里正在粘贴别的东西)不要跟着抢。
  if (activeTab.value !== 'compare' || screenshotSource.value !== 'upload' || figmaModalVisible.value) return
  const items = e.clipboardData?.items
  if (!items) return
  for (let i = 0; i < items.length; i++) {
    if (items[i].kind === 'file') {
      const file = items[i].getAsFile()
      if (file) {
        e.preventDefault()
        setScreenshotFile(file)
      }
      break
    }
  }
}

// ------- 容差规则 -------
const profiles = ref<any[]>([])
const selectedProfileId = ref<string>()
const compareEngine = ref<'algorithm' | 'ai_direct'>('algorithm')

const canRun = computed(() => {
  if (!selectedFrameId.value) return false
  if (compareEngine.value === 'algorithm' && !selectedProfileId.value) return false
  if (screenshotSource.value === 'scenario') return !!selectedScenarioId.value
  return !!screenshotFile.value
})

// ------- 执行比对 -------
const running = ref(false)
const polling = ref(false)
const execution = ref<any>(null)
const points = ref<any[]>([])
const resultViewMode = ref('overlay')
const sliderPos = ref(50)
const compareName = ref('')
const autoAiRecheckEnabled = ref(false)

const pointPagination = ref({
  current: 1,
  pageSize: 20,
  showSizeChanger: true,
  pageSizeOptions: ['20', '50', '100', '200'],
  showTotal: (total: number) => `共 ${total} 条测试点`,
})

const historyPagination = ref({
  current: 1,
  pageSize: 20,
  showSizeChanger: true,
  pageSizeOptions: ['20', '50', '100'],
  showTotal: (total: number) => `共 ${total} 条记录`,
})

const defaultCompareName = computed(() => {
  if (!selectedFrame.value) return ''
  const now = new Date()
  const stamp = `${now.getMonth() + 1}/${now.getDate()} ${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`
  return `${selectedFrame.value.frame_name} ${stamp}`
})

const overlayImageUrl = computed(() => execution.value ? comparisonExecutionApi.overlayImageUrl(execution.value.id) + `&t=${Date.now()}` : '')

// 每次开始新比对/切换到历史记录都自增，poll 循环用它判断"我是不是已经过期了"——
// 防止旧截图重跑一次比对后、上一轮的轮询(比对本身的轮询或AI复核的轮询)还没退出，
// 新一轮的结果被旧轮询迟到的响应覆盖回去，页面显示的又是上一张截图的旧数据。
let resultGeneration = 0

async function startCompare() {
  const myGeneration = ++resultGeneration
  running.value = true
  execution.value = null
  points.value = []
  pointPagination.value.current = 1
  try {
    const res: any = await comparisonApi.quickRun({
      design_frame_id: selectedFrameId.value!,
      profile_id: selectedProfileId.value || profiles.value[0]?.id,
      design_region: designRegion.value,
      actual_region: actualRegion.value,
      ui_scenario_id: screenshotSource.value === 'scenario' ? selectedScenarioId.value : undefined,
      name: compareName.value.trim() || defaultCompareName.value,
      file: screenshotSource.value === 'upload' ? screenshotFile.value : undefined,
      compare_engine: compareEngine.value,
      model_id: compareEngine.value === 'ai_direct' ? aiAnalyzeModelId.value : undefined,
      prompt_id: compareEngine.value === 'ai_direct' ? aiAnalyzePromptId.value : undefined,
    })
    await pollExecution(res.execution_id, myGeneration)
  } catch (e: any) {
    message.error('发起比对失败: ' + (e?.response?.data?.detail || e.message))
  } finally {
    running.value = false
  }
}

async function pollExecution(id: string, generation: number) {
  polling.value = true
  try {
    for (let i = 0; i < 60; i++) {
      if (generation !== resultGeneration) return // 已经有更新的比对/历史记录切进来了，这轮轮询作废
      const res: any = await comparisonExecutionApi.get(id)
      if (generation !== resultGeneration) return // 请求这段时间里又有新比对开始了，丢弃这次响应
      execution.value = res
      if (!['pending', 'running'].includes(res.status)) {
        points.value = (await comparisonExecutionApi.points(id)) as any
        if (generation !== resultGeneration) return
        pointPagination.value.current = 1
        // 勾选了"完成后自动AI复核"且这次结果里还有模糊(warning/failed)的点，自动发起
        // 一次 ROI 裁剪版复核；全通过就不用叫大模型。手动"发起AI复核"按钮完全不受影响，
        // 还是整图模式，两条路径互不覆盖。
        const unresolvedCount = (res.summary?.warning || 0) + (res.summary?.failed || 0)
        if (autoAiRecheckEnabled.value && unresolvedCount > 0 && res.comparison_mode !== 'ai_direct') {
          if (!aiAnalyzeModelId.value) {
            message.warning('还没选择AI视觉模型，跳过本次自动复核。请在"完成后自动AI复核"旁边的下拉框里选一个模型')
          } else {
            await startAiAnalyze(true, generation)
          }
        }
        break
      }
      await new Promise(r => setTimeout(r, 2000))
    }
  } finally {
    polling.value = false
  }
}

// ------- AI 分析矫正 -------
const aiModels = ref<any[]>([])
const aiComparisonPrompts = ref<any[]>([])
const aiAnalyzeModelId = ref<string>()
const aiAnalyzePromptId = ref<string>()

async function startAiAnalyze(roiCrop = false, generation: number = resultGeneration) {
  if (!execution.value) return
  const targetId = execution.value.id
  try {
    await comparisonExecutionApi.aiAnalyze(targetId, aiAnalyzeModelId.value, aiAnalyzePromptId.value, roiCrop)
    message.success(roiCrop ? '已自动发起 AI 复核（局部裁剪版），稍后自动刷新结果' : '已发起 AI 复核，稍后自动刷新结果')
    await pollAiAnalysis(targetId, generation)
  } catch (e: any) {
    message.error('发起失败: ' + (e?.response?.data?.detail || e.message))
  }
}

async function pollAiAnalysis(id: string, generation: number = resultGeneration) {
  for (let i = 0; i < 60; i++) {
    if (generation !== resultGeneration) return
    const res: any = await comparisonExecutionApi.get(id)
    if (generation !== resultGeneration) return
    execution.value = res
    if (!['running'].includes(res.ai_analysis_status)) {
      points.value = (await comparisonExecutionApi.points(id)) as any
      break
    }
    await new Promise(r => setTimeout(r, 3000))
  }
}

async function applyAiCorrection() {
  if (!execution.value) return
  try {
    const res: any = await comparisonExecutionApi.applyAiCorrection(execution.value.id)
    execution.value = res
    points.value = (await comparisonExecutionApi.points(execution.value.id)) as any
    message.success('已应用 AI 矫正结果，上方结论已更新为最终报告')
  } catch (e: any) {
    message.error('应用失败: ' + (e?.response?.data?.detail || e.message))
  }
}

async function viewHistoryExecution(record: any) {
  resultGeneration++ // 让还在跑的旧轮询(如果有)失效，避免它稍后把这条历史记录覆盖回去
  activeTab.value = 'compare'
  execution.value = record
  selectedFrameId.value = record.design_frame_id
  if (record.profile_id) {
    selectedProfileId.value = record.profile_id
  }
  designRegion.value = record.design_region
  actualRegion.value = record.actual_region
  points.value = (await comparisonExecutionApi.points(record.id)) as any
  pointPagination.value.current = 1
}

// ------- 历史记录 -------
const historyList = ref<any[]>([])
const historyLoading = ref(false)
watch(activeTab, async (v) => {
  if (v === 'history') {
    historyLoading.value = true
    historyPagination.value.current = 1
    try {
      historyList.value = (await comparisonExecutionApi.list()) as any
    } finally {
      historyLoading.value = false
    }
  }
})

// ------- Figma 弹窗 -------
const figmaModalVisible = ref(false)
const figmaModalTab = ref('token')
const designSources = ref<any[]>([])
const newSource = ref({ name: '', figma_file_url: '' })
const creatingSource = ref(false)
const previewFrameList = ref<any[]>([])
const currentSourceId = ref<string>()
const syncing = ref(false)

const allFramesChecked = computed(() => previewFrameList.value.length > 0 && previewFrameList.value.every(f => f._checked))
const someFramesChecked = computed(() => previewFrameList.value.some(f => f._checked) && !allFramesChecked.value)
const checkedFrameCount = computed(() => previewFrameList.value.filter(f => f._checked).length)

function toggleSelectAll(e: any) {
  previewFrameList.value.forEach(f => (f._checked = e.target.checked))
}

// ------- Figma Token 设置 -------
const figmaConfig = ref<{ configured: boolean; status: string }>({ configured: false, status: 'unknown' })
const figmaTokenInput = ref('')
const savingToken = ref(false)
const testingToken = ref(false)

const figmaTokenStatusText = computed(() => {
  if (figmaConfig.value.status === 'connected') return '已配置且连接正常'
  if (!figmaConfig.value.configured) return '尚未配置 Token，请先在下方填入后保存'
  return figmaConfig.value.status === 'invalid' ? 'Token 已配置，但测试连接失败(可能已失效)，建议重新生成并保存' : '已配置，但还没测试过连接，建议点一下「测试连接」'
})

async function loadFigmaConfig() {
  figmaConfig.value = (await figmaConfigApi.get()) as any
}

async function saveFigmaToken() {
  if (!figmaTokenInput.value.trim()) {
    message.warning('请填写 Token')
    return
  }
  savingToken.value = true
  try {
    await figmaConfigApi.set(figmaTokenInput.value.trim())
    message.success('已保存，建议点「测试连接」确认一下')
    figmaTokenInput.value = ''
    await loadFigmaConfig()
  } catch (e: any) {
    message.error('保存失败: ' + (e?.response?.data?.detail || e.message))
  } finally {
    savingToken.value = false
  }
}

async function testFigmaToken() {
  testingToken.value = true
  try {
    await figmaConfigApi.test()
    message.success('连接正常')
  } catch (e: any) {
    message.error('连接失败: ' + (e?.response?.data?.detail || e.message))
  } finally {
    await loadFigmaConfig()
    testingToken.value = false
  }
}

async function openFigmaModal() {
  figmaModalVisible.value = true
  figmaModalTab.value = figmaConfig.value.configured ? 'new' : 'token'
  await loadFigmaConfig()
  designSources.value = (await designSourceApi.list()) as any
}

async function createSourceAndPreview() {
  if (!newSource.value.name || !newSource.value.figma_file_url) {
    message.warning('请填写名称和链接')
    return
  }
  creatingSource.value = true
  try {
    const source: any = await designSourceApi.create(newSource.value)
    currentSourceId.value = source.id
    const list: any[] = (await designSourceApi.previewFrames(source.id)) as any
    previewFrameList.value = list.map(f => ({ ...f, _checked: false }))
  } catch (e: any) {
    message.error('拉取失败: ' + (e?.response?.data?.detail || e.message))
  } finally {
    creatingSource.value = false
  }
}

async function doSync() {
  if (!currentSourceId.value) return
  const ids = previewFrameList.value.filter(f => f._checked).map(f => f.figma_node_id)
  if (!ids.length) {
    message.warning('请至少勾选一个 Frame')
    return
  }
  syncing.value = true
  try {
    await designSourceApi.sync(currentSourceId.value, ids)
    for (let i = 0; i < 60; i++) {
      const src: any = await designSourceApi.get(currentSourceId.value)
      if (src.sync_status !== 'syncing') {
        if (src.sync_status === 'error') message.error('同步失败: ' + src.sync_error)
        else message.success('同步完成')
        break
      }
      await new Promise(r => setTimeout(r, 2000))
    }
    await loadFrames()
    figmaModalVisible.value = false
  } finally {
    syncing.value = false
  }
}

async function deleteSource(id: string) {
  await designSourceApi.delete(id)
  designSources.value = (await designSourceApi.list()) as any
}

// ------- 保存为比对测试 -------
const saveModalVisible = ref(false)
const saving = ref(false)
const saveForm = ref({ name: '', description: '' })

function openSaveAsTestModal() {
  saveForm.value = { name: '', description: '' }
  saveModalVisible.value = true
}

async function doSaveAsTest() {
  if (!saveForm.value.name || !execution.value || !selectedProfileId.value) {
    message.warning('请填写名称')
    return
  }
  saving.value = true
  try {
    await comparisonApi.saveAsTest(execution.value.id, saveForm.value.name, selectedProfileId.value, saveForm.value.description)
    message.success('已保存')
    saveModalVisible.value = false
  } finally {
    saving.value = false
  }
}

// ------- 表格与格式化 -------
const pointColumns = [
  { title: '图层名称', dataIndex: 'design_layer_name', key: 'design_layer_name' },
  { title: '测试点类型', key: 'point_type' },
  { title: '期望值', key: 'expected_value' },
  { title: '实际值', key: 'actual_value' },
  { title: '偏差', key: 'diff_value' },
  { title: '判定', key: 'verdict' },
]
function openPointDetail(record: any) {
  Modal.info({
    title: `测试点明细 - ${record.design_layer_name || '未命名图层'}`,
    content: h('div', { style: 'line-height: 1.8; margin-top: 12px' }, [
      h('p', `测试点类型: ${pointTypeLabel(record.point_type)}`),
      h('p', `期望值: ${formatValue(record.expected_value)}`),
      h('p', `实际值: ${formatValue(record.actual_value)}`),
      h('p', `偏差: ${record.diff_value != null ? record.diff_value.toFixed(2) : '-'}`),
      h('p', `算法判定: ${verdictLabel(record.verdict)}`),
      record.ai_verdict ? h('p', `AI 复核判定: ${verdictLabel(record.ai_verdict)} (理由: ${record.ai_reason || '无'})`) : null,
    ].filter(Boolean)),
    maskClosable: true,
  })
}
function historyItemName(record: any): string {
  if (record.name) return record.name
  // 老数据没有name字段(功能上线前创建的),从已加载的画板列表里按design_frame_id兜底找名字
  const frame = frames.value.find((f: any) => f.id === record.design_frame_id)
  return frame ? frame.frame_name : '(未命名比对)'
}

function verdictColor(v: string) {
  return { passed: 'green', warning: 'orange', failed: 'red', error: 'red', running: 'blue', pending: 'default' }[v] || 'default'
}
function verdictLabel(v: string) {
  return { passed: '通过', warning: '警告', failed: '失败', error: '异常', running: '执行中', pending: '等待中' }[v] || v
}
function pointTypeLabel(t: string) {
  return { position: '位置', size: '尺寸', font_size: '字号', text: '文字内容', color: '颜色', spacing: '间距', overall: '整体', font_style: '字体样式', visual_content: '视觉内容', unmatched_ratio: '未匹配比例', extra_content: '设计稿外内容', divider_presence: '分隔线' }[t] || t
}
function sourceStatusColor(s: string) {
  return { pending: 'default', syncing: 'blue', synced: 'green', error: 'red' }[s] || 'default'
}
function sourceStatusLabel(s: string) {
  return { pending: '待同步', syncing: '同步中', synced: '已同步', error: '同步失败' }[s] || s
}
function formatValue(v: any) {
  if (v == null) return '-'
  if (typeof v === 'object') return Object.entries(v).map(([k, val]) => `${k}: ${typeof val === 'number' ? (val as number).toFixed(1) : val}`).join(', ')
  return String(v)
}

onMounted(async () => {
  await loadFrames()
  profiles.value = (await comparisonProfileApi.list()) as any
  const defaultProfile = profiles.value.find((p: any) => p.is_default)
  if (defaultProfile) selectedProfileId.value = defaultProfile.id
  scenarios.value = (await scenarioApi.list()) as any
  document.addEventListener('paste', handlePaste)

  aiModels.value = (await settingsApi.listAiModels()) as any
  // 只信任 is_default_ui_automation 这个专门标记——不退化到"生成默认模型"或"随便选第一个"，
  // 因为普通默认模型不一定支持多模态(传图片)，AI 视觉复核这个场景瞎选一个不支持视觉的模型
  // 比直接报错更隐蔽（模型收到图片但看不懂，可能瞎编一个"复核结果"）。没有这个标记时
  // aiAnalyzeModelId 保持不选，用户必须自己在下拉框里显式选一个支持视觉的模型。
  const defaultModel = aiModels.value.find((m: any) => m.is_default_ui_automation)
  if (defaultModel) aiAnalyzeModelId.value = defaultModel.id

  rawAllPrompts.value = (await settingsApi.listPrompts()) as any[]
  updatePromptListByEngine()
})

const rawAllPrompts = ref<any[]>([])

function updatePromptListByEngine() {
  if (compareEngine.value === 'ai_direct') {
    aiComparisonPrompts.value = rawAllPrompts.value.filter(
      p => p.type === 'ui_comparison_direct_vlm' || (p.category === 'ui_comparison' && p.type !== 'ui_comparison_analysis')
    )
  } else {
    aiComparisonPrompts.value = rawAllPrompts.value.filter(p => p.type === 'ui_comparison_analysis')
  }
  const defaultPrompt = aiComparisonPrompts.value.find((p: any) => p.is_default) ?? aiComparisonPrompts.value[0]
  if (defaultPrompt) aiAnalyzePromptId.value = defaultPrompt.id
}

watch(compareEngine, () => {
  updatePromptListByEngine()
})

onUnmounted(() => {
  document.removeEventListener('paste', handlePaste)
})
</script>

<style scoped>
/* 外层 .content(MainLayout.vue)是 overflow:hidden 的固定高度容器,页面自己必须声明滚动边界,
   否则内容一超出可视区域就直接被裁掉、没有滚动条摸不到——这也是"浏览器放大后图片显示不全"
   的根因:窗口变宽后图片跟着等比放大变高,超出部分因为不能滚动直接不可见,并不是没有自适应缩放。
   做法照抄 ApiTestSettings.vue 的 .api-test-settings。 */
.ui-comparison-workbench {
  height: calc(100vh - 100px);
  overflow-y: auto;
  overflow-x: hidden;
  padding-right: 8px;
  scrollbar-gutter: stable;
}
.page-header { display: flex; align-items: center; gap: 12px; margin-bottom: 16px; }
.header-icon { font-size: 28px; color: #1677ff; }
.header-desc { color: #888; margin: 0; font-size: 13px; }
.theme-chips { margin-top: 8px; }
.paste-zone {
  border: 1px dashed #d9d9d9; border-radius: 4px; min-height: 160px;
  display: flex; align-items: center; justify-content: center; cursor: pointer;
}
.paste-hint { text-align: center; color: #999; }
.selected-file-bar {
  display: flex; align-items: center; gap: 12px;
  padding: 8px 12px; border: 1px solid #d9d9d9; border-radius: 4px;
  background: #fafafa; font-size: 13px;
}
.paste-hint-inline { color: #999; font-size: 12px; }
.preview-img { max-width: 100%; max-height: 300px; }
/* 结果区图片同样要限高,不然一张很高的手机截图放大后能把整块结果区顶得老长 */
.result-img { max-width: 100%; max-height: 60vh; object-fit: contain; border: 1px solid #eee; }
.estimated-badge { color: #d46b08; font-size: 12px; margin-left: 4px; }
.final-report-banner {
  display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px;
  padding: 14px 20px; border-radius: 8px; margin-top: 8px;
}
.final-report-banner.report-passed { background: rgba(82, 196, 26, 0.12); border: 1px solid rgba(82, 196, 26, 0.35); }
.final-report-banner.report-warning { background: rgba(250, 173, 20, 0.12); border: 1px solid rgba(250, 173, 20, 0.35); }
.final-report-banner.report-failed,
.final-report-banner.report-error { background: rgba(255, 77, 79, 0.12); border: 1px solid rgba(255, 77, 79, 0.35); }
.report-verdict { font-size: 20px; font-weight: 700; display: flex; align-items: center; gap: 8px; }
.report-passed .report-verdict { color: #52c41a; }
.report-warning .report-verdict { color: #faad14; }
.report-failed .report-verdict,
.report-error .report-verdict { color: #ff4d4f; }
.report-meta { font-size: 13px; color: rgba(255, 255, 255, 0.65); }
.report-ai-badge { color: #722ed1; font-weight: 500; }
.ai-analysis-card {
  margin-bottom: 12px;
  background: rgba(22, 119, 255, 0.04) !important;
  border: 1px solid rgba(22, 119, 255, 0.2) !important;
  border-radius: 8px;
}
.ai-report-text {
  white-space: pre-wrap;
  font-size: 13px;
  line-height: 1.8;
  color: rgba(255, 255, 255, 0.85);
  background: rgba(0, 0, 0, 0.2);
  border: 1px solid rgba(255, 255, 255, 0.06);
  border-radius: 6px;
  padding: 12px 16px;
  margin-top: 10px;
}
.ai-verdict-tag { margin-left: 4px; cursor: help; }
.ai-verdict-same { margin-left: 6px; color: #52c41a; font-size: 12px; }
.slider-compare { position: relative; max-height: 60vh; overflow: hidden; }
.slider-base { display: block; max-width: 100%; max-height: 60vh; object-fit: contain; }
.slider-overlay { position: absolute; top: 0; left: 0; overflow: hidden; }

/* Figma 弹窗:统一内边距+更清晰的列表项样式,避免"看起来很窄/很挤"的问题 */
.modal-tab-body { padding: 20px 4px 4px; }
.token-hint-alert { border: 1px solid rgba(22, 119, 255, 0.2); background: rgba(22, 119, 255, 0.02); }
.frame-preview-block { margin-top: 20px; border-top: 1px solid rgba(255, 255, 255, 0.08); padding-top: 16px; }
.frame-preview-toolbar { display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; }
.checked-count { color: #1890ff; font-size: 13px; font-weight: 500; }
.frame-preview-list {
  max-height: 320px;
  overflow-y: auto;
  border: 1px solid rgba(255, 255, 255, 0.08);
  background: rgba(0, 0, 0, 0.15);
  border-radius: 6px;
  padding: 4px 12px;
}
.frame-preview-item { padding: 10px 0; border-bottom: 1px solid rgba(255, 255, 255, 0.04); }
.frame-preview-item:last-child { border-bottom: none; }
.frame-name-text { font-size: 13px; font-weight: 500; color: rgba(255, 255, 255, 0.85); }
.frame-size-tag { margin-left: 8px; font-size: 11px; color: rgba(255, 255, 255, 0.45); background: rgba(255, 255, 255, 0.05); border: 1px solid rgba(255, 255, 255, 0.08); }
.source-list-item { padding: 12px 8px; border-bottom: 1px solid rgba(255, 255, 255, 0.04); }
.source-list-item:last-child { border-bottom: none; }
.source-info { display: flex; align-items: center; gap: 12px; }
.source-name { font-weight: 500; font-size: 14px; color: rgba(255, 255, 255, 0.85); }
.source-error-hint { font-size: 12px; color: #ff4d4f; cursor: help; text-decoration: underline dotted; }
</style>
