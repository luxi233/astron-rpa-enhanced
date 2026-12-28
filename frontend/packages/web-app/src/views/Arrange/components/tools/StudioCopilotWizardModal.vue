<script setup lang="ts">
import { message } from 'ant-design-vue'
import axios from 'axios'
import { ref } from 'vue'
import { useRoute } from 'vue-router'

import { getBaseURL } from '@/api/http/env'
import { useProcessStore } from '@/stores/useProcessStore'

const open = defineModel<boolean>('open', { default: false })
const route = useRoute()
const processStore = useProcessStore()

const activeTab = ref('copilot_loop')
const loading = ref(false)

// Tab 1: Closed-loop AI Copilot (Plan -> Probe -> Generate -> Diagnose -> Repair)
const chatPrompt = ref('')
const probeExcelPath = ref('')
const chatReply = ref('')
const generatedNodes = ref<any[]>([])
const repairErrorText = ref('')
const repairStepIndex = ref(0)
const repairOutput = ref('')

// Tab 2: Action Recorder (Web / Desktop)
const recorderMode = ref<'web' | 'desktop'>('web')
const recorderUrl = ref('https://example.com')
const recorderSessionId = ref('')
const recorderInjectJs = ref('')
const recorderEventsCount = ref(0)
const compiledRecNodes = ref('')
const simEventAction = ref('click')
const simEventSelector = ref('#btn-submit')
const simEventValue = ref('')

// Tab 3: Octopus-style Visual Web Data Scraper Wizard
const scrapeUrl = ref('https://example.com/list')
const sampleSel1 = ref('ul.items > li:nth-child(1) > a.title')
const sampleSel2 = ref('ul.items > li:nth-child(2) > a.title')
const inferredContainer = ref('')
const inferredFieldSel = ref('')
const nextPageSel = ref('a.next-page')
const maxPages = ref(5)
const scrollLoad = ref(false)
const outputExcel = ref('scraped_data.xlsx')
const generatedScrapeFlow = ref('')

// Tab 4: Visual Custom Dialog Form Designer
const formTitle = ref('财务月报参数确认')
const formDesc = ref('请确认本次运行参数并点击提交')
const formFields = ref<any[]>([
  { name: 'month', label: '账期月份', type: 'text', required: true, placeholder: '2026-12', options: [] },
  { name: 'channel', label: '渠道', type: 'select', required: true, placeholder: '', options: ['淘宝', '抖店', '拼多多'] },
  { name: 'dry_run', label: '仅演练不落库', type: 'checkbox', required: false, placeholder: '', options: [] },
])
const formCompileResult = ref('')
const formValidateResult = ref('')

function apiUrl(path: string) {
  return `${getBaseURL()}${path}`
}

function currentPid(): string {
  return String(route.query?.projectId || (processStore as any)?.project?.id || '')
}

async function copyText(text: string, label: string) {
  try {
    await navigator.clipboard.writeText(text)
    message.success(`已复制${label}`)
  }
  catch {
    message.warning('复制失败')
  }
}

// --- Tab 1 ---
async function runCopilotChatLoop() {
  if (!chatPrompt.value.trim()) {
    message.warning('请输入想要自动化的业务需求')
    return
  }
  loading.value = true
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/copilot/chat-loop'), {
      prompt: chatPrompt.value.trim(),
      project_id: currentPid(),
      probe_excel_path: probeExcelPath.value.trim(),
      current_nodes: generatedNodes.value,
    })
    chatReply.value = res.data?.reply || ''
    generatedNodes.value = res.data?.generated_nodes || []
    message.success(`已生成 ${generatedNodes.value.length} 步流程节点`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || 'AI 闭环生成失败')
  }
  finally {
    loading.value = false
  }
}

async function runDiagnoseRepair() {
  if (!repairErrorText.value.trim()) {
    message.warning('请粘贴报错信息')
    return
  }
  loading.value = true
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/copilot/diagnose-repair'), {
      error_message: repairErrorText.value.trim(),
      failed_step_index: repairStepIndex.value,
      nodes: generatedNodes.value,
      flow_id: currentPid(),
    })
    repairOutput.value = JSON.stringify(res.data, null, 2)
    if (Array.isArray(res.data?.repaired_nodes)) {
      generatedNodes.value = res.data.repaired_nodes
    }
    message.success('已完成失败诊断并生成自动修复补丁')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '诊断修复失败')
  }
  finally {
    loading.value = false
  }
}

// --- Tab 2 ---
async function startRecording() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/recorder/start'), {
      mode: recorderMode.value,
      start_url: recorderUrl.value.trim(),
    })
    recorderSessionId.value = res.data?.session_id || ''
    recorderInjectJs.value = res.data?.browser_inject_js || ''
    recorderEventsCount.value = 0
    compiledRecNodes.value = ''
    message.success(`录制会话已开启：${recorderSessionId.value}`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '开启录制失败')
  }
}

async function pushRecordedEvent() {
  if (!recorderSessionId.value) {
    message.warning('请先开启录制会话')
    return
  }
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/recorder/record-event'), {
      session_id: recorderSessionId.value,
      event: {
        target: recorderMode.value,
        action: simEventAction.value,
        selector: simEventSelector.value,
        value: simEventValue.value,
        url: recorderUrl.value,
      },
    })
    recorderEventsCount.value = res.data?.event_count || 0
    await axios.get(apiUrl(`/scheduler/local-api/v1/recorder/status?session_id=${encodeURIComponent(recorderSessionId.value)}`))
    message.success(`已记录第 ${recorderEventsCount.value} 步操作`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '记录操作失败')
  }
}

async function stopAndCompileRecorder() {
  if (!recorderSessionId.value)
    return
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/recorder/stop-compile'), {
      session_id: recorderSessionId.value,
    })
    compiledRecNodes.value = JSON.stringify(res.data?.nodes || [], null, 2)
    message.success(`录制已编译为 ${res.data?.node_count || 0} 个标准流程节点`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '编译失败')
  }
}

// --- Tab 3 ---
async function inferSimilarSelectors() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/scraper-wizard/infer'), {
      sample_selectors: [sampleSel1.value, sampleSel2.value].filter(Boolean),
    })
    inferredContainer.value = res.data?.container_selector || ''
    inferredFieldSel.value = res.data?.relative_selector || ''
    message.success('已自动推断相似列表容器与字段选择器')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '推断失败')
  }
}

async function generateScrapeFlow() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/scraper-wizard/generate'), {
      url: scrapeUrl.value.trim(),
      container_selector: inferredContainer.value.trim(),
      fields: [{ name: '标题', selector: inferredFieldSel.value.trim() || 'a.title', attr: 'text' }],
      next_page_selector: nextPageSel.value.trim(),
      max_pages: maxPages.value,
      scroll_load: scrollLoad.value,
      output_excel: outputExcel.value.trim() || 'scraped_data.xlsx',
    })
    generatedScrapeFlow.value = JSON.stringify(res.data, null, 2)
    message.success('已生成跨页抓取子流程')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '生成抓取流程失败')
  }
}

// --- Tab 4 ---
function addFormField() {
  formFields.value.push({
    name: `field_${formFields.value.length + 1}`,
    label: `自定义项 ${formFields.value.length + 1}`,
    type: 'text',
    required: false,
    placeholder: '',
    options: [],
  })
}

function removeFormField(idx: number) {
  formFields.value.splice(idx, 1)
}

async function compileCustomForm() {
  const schema = { title: formTitle.value, description: formDesc.value, fields: formFields.value }
  try {
    const [cRes, vRes] = await Promise.all([
      axios.post(apiUrl('/scheduler/local-api/v1/form-designer/compile'), { schema }),
      axios.post(apiUrl('/scheduler/local-api/v1/form-designer/validate'), { schema, values: { month: '2026-12', channel: '淘宝' } }),
    ])
    formCompileResult.value = JSON.stringify(cRes.data?.node || cRes.data, null, 2)
    formValidateResult.value = JSON.stringify(vRes.data, null, 2)
    message.success('自定义弹窗节点已编译并完成校验')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '表单编译失败')
  }
}
</script>

<template>
  <a-modal
    v-model:open="open"
    title="星辰 AI 闭环助手 & 低门槛向导"
    width="920px"
    :footer="null"
  >
    <a-tabs v-model:active-key="activeTab" size="small">
      <a-tab-pane key="copilot_loop" tab="AI 闭环助手（写→测→修）">
        <div class="flex flex-col gap-2.5 text-xs">
          <div class="flex gap-2">
            <a-input
              v-model:value="chatPrompt"
              placeholder="描述业务需求，例如：批量解析目录内 PDF 发票并汇总写入 Excel"
              @press-enter="runCopilotChatLoop"
            />
            <a-input v-model:value="probeExcelPath" style="width: 220px" placeholder="可选：待探测 Excel 路径" />
            <a-button type="primary" :loading="loading" @click="runCopilotChatLoop">
              规划并生成
            </a-button>
          </div>
          <a-alert v-if="chatReply" type="info" show-icon :message="chatReply" />
          <div v-if="generatedNodes.length" class="border rounded p-2">
            <div class="flex items-center justify-between mb-1">
              <b>已生成节点（{{ generatedNodes.length }} 步）</b>
              <a-button size="small" type="link" @click="copyText(JSON.stringify(generatedNodes, null, 2), '流程节点 JSON')">
                复制节点 JSON
              </a-button>
            </div>
            <pre class="m-0 max-h-36 overflow-auto font-mono text-xs">{{ JSON.stringify(generatedNodes, null, 2) }}</pre>
          </div>
          <a-divider class="my-1" />
          <div class="font-medium">
            失败自动诊断与自愈补丁（联动 ExperienceStore 经验库）
          </div>
          <div class="flex gap-2">
            <a-input v-model:value="repairErrorText" placeholder="粘贴失败报错，例如：Element not found: #submit-btn 或 Timeout" />
            <a-input-number v-model:value="repairStepIndex" :min="0" style="width: 100px" placeholder="步骤索引" />
            <a-button :loading="loading" @click="runDiagnoseRepair">
              诊断并自动修复
            </a-button>
          </div>
          <a-textarea v-if="repairOutput" :value="repairOutput" :rows="5" readonly class="font-mono text-xs" />
        </div>
      </a-tab-pane>

      <a-tab-pane key="recorder" tab="一键操作录制器">
        <div class="flex flex-col gap-2.5 text-xs">
          <div class="flex gap-2 items-center">
            <a-select v-model:value="recorderMode" size="small" style="width: 120px">
              <a-select-option value="web">
                网页录制
              </a-select-option>
              <a-select-option value="desktop">
                桌面录制
              </a-select-option>
            </a-select>
            <a-input v-model:value="recorderUrl" size="small" placeholder="起始网址（网页录制）" />
            <a-button size="small" type="primary" @click="startRecording">
              开始录制
            </a-button>
            <a-button size="small" danger :disabled="!recorderSessionId" @click="stopAndCompileRecorder">
              停止并编译为流程
            </a-button>
          </div>
          <div v-if="recorderSessionId" class="p-2 border rounded flex flex-col gap-2">
            <div>活动会话：<code>{{ recorderSessionId }}</code> · 已采集事件：<b>{{ recorderEventsCount }}</b></div>
            <div class="flex gap-1.5">
              <a-select v-model:value="simEventAction" size="small" style="width: 100px">
                <a-select-option value="click">
                  click
                </a-select-option>
                <a-select-option value="input">
                  input
                </a-select-option>
                <a-select-option value="scroll">
                  scroll
                </a-select-option>
                <a-select-option value="hotkey">
                  hotkey
                </a-select-option>
              </a-select>
              <a-input v-model:value="simEventSelector" size="small" placeholder="元素选择器 / 窗口名" />
              <a-input v-model:value="simEventValue" size="small" placeholder="输入值（可选）" />
              <a-button size="small" @click="pushRecordedEvent">
                追加录制步骤
              </a-button>
              <a-button v-if="recorderInjectJs" size="small" type="link" @click="copyText(recorderInjectJs, '浏览器录制注入脚本')">
                复制浏览器录制脚本
              </a-button>
            </div>
          </div>
          <a-textarea v-if="compiledRecNodes" :value="compiledRecNodes" :rows="8" readonly class="font-mono text-xs" />
        </div>
      </a-tab-pane>

      <a-tab-pane key="scraper_wizard" tab="网页数据抓取向导">
        <div class="flex flex-col gap-2.5 text-xs">
          <div class="grid grid-cols-2 gap-2">
            <a-input v-model:value="sampleSel1" size="small" placeholder="示例元素 1 选择器（如 ul > li:nth-child(1) > a）" />
            <a-input v-model:value="sampleSel2" size="small" placeholder="示例元素 2 选择器（如 ul > li:nth-child(2) > a）" />
          </div>
          <div class="flex items-center gap-2">
            <a-button size="small" type="primary" @click="inferSimilarSelectors">
              智能推断相似元素规则
            </a-button>
            <span v-if="inferredContainer">容器：<code>{{ inferredContainer }}</code> · 字段：<code>{{ inferredFieldSel }}</code></span>
          </div>
          <div class="grid grid-cols-4 gap-2">
            <a-input v-model:value="scrapeUrl" size="small" placeholder="目标采集网址" />
            <a-input v-model:value="nextPageSel" size="small" placeholder="下一页按钮选择器" />
            <a-input-number v-model:value="maxPages" size="small" :min="1" :max="500" style="width: 100%" />
            <a-input v-model:value="outputExcel" size="small" placeholder="导出文件名.xlsx" />
          </div>
          <div class="flex items-center gap-3">
            <a-checkbox v-model:checked="scrollLoad">
              使用下拉瀑布流加载
            </a-checkbox>
            <a-button size="small" type="primary" @click="generateScrapeFlow">
              一键生成跨页抓取流程
            </a-button>
          </div>
          <a-textarea v-if="generatedScrapeFlow" :value="generatedScrapeFlow" :rows="7" readonly class="font-mono text-xs" />
        </div>
      </a-tab-pane>

      <a-tab-pane key="form_designer" tab="可视化弹窗表单设计器">
        <div class="flex flex-col gap-2.5 text-xs">
          <div class="grid grid-cols-2 gap-2">
            <a-input v-model:value="formTitle" size="small" placeholder="弹窗标题" />
            <a-input v-model:value="formDesc" size="small" placeholder="弹窗说明" />
          </div>
          <div class="border rounded p-2 flex flex-col gap-1.5" style="max-height: 180px; overflow: auto">
            <div v-for="(f, idx) in formFields" :key="idx" class="grid grid-cols-6 gap-1 items-center">
              <a-input v-model:value="f.name" size="small" placeholder="变量名" />
              <a-input v-model:value="f.label" size="small" placeholder="标签" />
              <a-select v-model:value="f.type" size="small">
                <a-select-option value="text">
                  文本
                </a-select-option>
                <a-select-option value="number">
                  数字
                </a-select-option>
                <a-select-option value="select">
                  下拉
                </a-select-option>
                <a-select-option value="checkbox">
                  复选框
                </a-select-option>
                <a-select-option value="date">
                  日期
                </a-select-option>
                <a-select-option value="file">
                  文件
                </a-select-option>
                <a-select-option value="password">
                  密码
                </a-select-option>
              </a-select>
              <a-input v-model:value="f.placeholder" size="small" placeholder="提示文字" />
              <a-checkbox v-model:checked="f.required">
                必填
              </a-checkbox>
              <a-button size="small" type="link" danger @click="removeFormField(idx)">
                删除
              </a-button>
            </div>
          </div>
          <div class="flex gap-2">
            <a-button size="small" @click="addFormField">
              + 添加字段
            </a-button>
            <a-button size="small" type="primary" @click="compileCustomForm">
              编译为弹窗指令节点并试校验
            </a-button>
          </div>
          <a-textarea v-if="formCompileResult" :value="formCompileResult" :rows="5" readonly class="font-mono text-xs" />
          <a-textarea v-if="formValidateResult" :value="formValidateResult" :rows="2" readonly class="font-mono text-xs" />
        </div>
      </a-tab-pane>
    </a-tabs>
  </a-modal>
</template>
