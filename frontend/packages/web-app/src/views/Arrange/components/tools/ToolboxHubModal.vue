<script setup lang="ts">
import { message } from 'ant-design-vue'
import axios from 'axios'
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { getBaseURL } from '@/api/http/env'
import { useProcessStore } from '@/stores/useProcessStore'

const props = defineProps<{ initialTab?: string }>()
const open = defineModel<boolean>('open', { default: false })
const route = useRoute()
const processStore = useProcessStore()

const activeTab = ref(props.initialTab || 'copilot')
watch(() => [open.value, props.initialTab] as const, ([isOpen, nextTab]) => {
  if (isOpen && nextTab) {
    activeTab.value = nextTab
  }
})
const loading = ref(false)

// Tab 1: AI Magic Step & Flow Health Check
const magicDesc = ref('')
const magicCode = ref('')
const magicSafe = ref<boolean | null>(null)
const reviewReport = ref('')
const flowSchemaJson = ref('')
const customInstrName = ref('normalize_cn_phone')
const customInstrTitle = ref('规范化中国手机号')
const customInstrBody = ref('return str(text).strip().replace("-", "").replace(" ", "")')
const customInstructions = ref<any[]>([])
const pendingPerm = ref<any>(null)
const phase7Output = ref('')
const llmTestBaseUrl = ref('https://api.openai.com/v1')
const tokenSampleText = ref('用星辰 RPA 自动化处理每日发票对账与邮件汇报')
const aiSessions = ref<any[]>([])
const newSessionTitle = ref('')
const wsSettings = ref<any>({ auto_save_enabled: true, auto_save_interval_sec: 60, debug_minimize_window: true, app_data_path: '' })

// Tab 2: Triggers (IM Long-Connection, File Watch, Email Arrival, Webhook) & PiP
const webhooks = ref<any[]>([])
const webhookAudits = ref<any[]>([])
const newWebhookName = ref('')
const pipStatus = ref<any>(null)
const imBots = ref<any[]>([])
const newBotPlatform = ref('wecom')
const newBotName = ref('')
const newBotAppId = ref('')
const newBotSecret = ref('')
const newBotPrefix = ref('/run')
const eventTriggers = ref<any[]>([])
const newFileWatchDir = ref('')
const newFilePattern = ref('*')
const newEmailSender = ref('')
const newEmailSubject = ref('')
const hotkeys = ref<any[]>([])
const newHotkeyCombo = ref('Ctrl+Shift+F9')
const newHotkeyName = ref('')

// Tab 3: iPaaS Credential Vault & Agent Skills
const connectors = ref<any[]>([])
const newConnId = ref('')
const newConnProvider = ref('database')
const newConnName = ref('')
const newConnConfig = ref('{"host":"127.0.0.1"}')
const skills = ref<any[]>([])
const skillDirInput = ref('')
const skillCheckOutput = ref('')

// Tab 4: Execution History, HITL Approval, UV/MCP Config & Ops
const execHistory = ref<any[]>([])
const hitlExecId = ref('')
const hitlPayloadJson = ref('{"approved": true}')
const uvStatus = ref<any>(null)
const mcpPkgName = ref('astronverse-local-mcp')
const mcpCmdOutput = ref('')
const updateManifestUrl = ref('')
const updateResult = ref('')
const captureOutput = ref('')
const deleteFilePath = ref('')
const deleteFlowId = ref('')
const opsPkgSpec = ref('')
const opsArtifactPath = ref('')
const opsLogExecId = ref('')
const opsVerifyJson = ref('{"actual":{"status":"ok","rows":10},"assertions":[{"op":"equals","field":"status","expected":"ok"}]}')
const opsDiagnosticOutput = ref('')
const autorunStatus = ref<any>(null)
const autorunBootFlows = ref('')
const depsProjectDir = ref('')
const depsReqText = ref('openpyxl>=3.1.0\nrequests>=2.31.0')
const depsMirror = ref('tsinghua')
const dtFilePath = ref('')
const dtPreviewData = ref<any>(null)
const dtEditRow = ref(0)
const dtEditCol = ref(0)
const dtEditVal = ref('')
const activeLocks = ref<any[]>([])
const lockKeyInput = ref('excel_daily_report')
const lockOwnerInput = ref('flow_main')
const mustRunSchedId = ref('daily_finance_0800')
const subflowTargetId = ref('')
const thinkingMsg = ref('')
const workQueues = ref<any[]>([])
const newQueueName = ref('finance_invoices')
const newQueuePayload = ref('{"invoice_no":"INV-2026-001"}')
const logSearchQuery = ref('')
const healthTelemetry = ref<any>(null)
const browserSnapshotOutput = ref('')
const globalAssets = ref<any[]>([])
const newAssetEnv = ref('prod')
const newAssetName = ref('')
const newAssetType = ref('str')
const newAssetValue = ref('')
const deepLinkUrl = ref('')
const videoExecId = ref('demo_exec')
const copilotSpecReq = ref('')
const copilotSpecOutput = ref('')
const databookSheets = ref<any[]>([])
const newSheetName = ref('Orders')
const newSheetRowJson = ref('["ORD-001", 199.0]')
const watchdogInfo = ref<any>(null)
const diagRecords = ref<any[]>([])
const flowVersions = ref<any[]>([])
const flowSearchQuery = ref('')
const flowRefSymbol = ref('')
const versionChangelog = ref('日常稳定版本快照')
const cacheKeepDays = ref(7)
const kbQuery = ref('')
const kbDocContent = ref('')
const roiSummary = ref<any>(null)
const pauseStates = ref<any[]>([])
const winTriggers = ref<any[]>([])
const newWinTitle = ref('')
const alarmRules = ref<any[]>([])
const alarmHistory = ref<any[]>([])
const newAlarmName = ref('流程失败告警')
const proxyTargetUrl = ref('https://api.example.com')
const proxyServerUrl = ref('http://127.0.0.1:7890')
const guardCmdInput = ref('rm -rf /')
const apiKeysList = ref<any[]>([])
const mcpFlowTools = ref<any[]>([])
const newApiKeyName = ref('外部集成令牌')
const devRegexPattern = ref('1[3-9]\\d{9}')
const devRegexSample = ref('联系电话 13800138000，备用 13912345678')
const devCookieInput = ref('session_id=abc123xyz; theme=dark')
const lastMigrationBackup = ref('')
const authoringSessionState = ref<any>(null)
const studioFavorites = ref<any[]>([])
const studioPrompts = ref<any[]>([])
const paramPresetsList = ref<any[]>([])
const newFavAtomic = ref('Browser.open_web')
const newPromptTitle = ref('财务发票核对流程生成')
const newPresetName = ref('华东月报默认参数')

// Tab 5: Built-in Browser & Mobile Visual Element Picker
const browserInfo = ref<any>(null)
const mobileDevices = ref<any[]>([])
const selectedSerial = ref('')
const mobileScreenB64 = ref('')
const mobileNodes = ref<any[]>([])
const pickedNode = ref<any>(null)

// Tab 6: Recycle Bin
const recycledProjects = ref<any[]>([])

// Tab 7: LAN Multi-Machine Cluster & 20 Scenario Templates
const clusterWorkers = ref<any[]>([])
const clusterJobs = ref<any[]>([])
const newWorkerName = ref('')
const newWorkerUrl = ref('http://192.168.1.100:18080')
const newWorkerTag = ref('win-finance')
const scenarioTemplates = ref<any[]>([])
const templateCategory = ref('')
const templateOutput = ref('')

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
async function handleGenerateMagic() {
  if (!magicDesc.value.trim()) {
    message.warning('请输入想要生成的魔法指令需求描述')
    return
  }
  loading.value = true
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/copilot/magic-step'), {
      description: magicDesc.value.trim(),
    })
    const data = res.data?.magic_step || res.data || {}
    magicCode.value = data.code || ''
    magicSafe.value = Boolean(data.ok)
    message.success(`魔法指令已生成（模式：${data.template || 'auto'}）`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '生成魔法指令失败')
  }
  finally {
    loading.value = false
  }
}

async function handleRunFlowReview() {
  loading.value = true
  try {
    const [revRes, schemaRes, ciRes, sessRes] = await Promise.allSettled([
      axios.post(apiUrl('/scheduler/local-api/v1/copilot/review'), { project_id: currentPid() }),
      axios.post(apiUrl('/scheduler/local-api/v1/flows/schema'), {}),
      axios.get(apiUrl('/scheduler/local-api/v1/custom-instructions/list')),
      axios.get(apiUrl('/scheduler/local-api/v1/ai/sessions/list')),
    ])
    if (revRes.status === 'fulfilled') {
      reviewReport.value = JSON.stringify(revRes.value.data, null, 2)
    }
    if (schemaRes.status === 'fulfilled') {
      flowSchemaJson.value = JSON.stringify(schemaRes.value.data?.schema || schemaRes.value.data, null, 2).slice(0, 600)
    }
    if (ciRes.status === 'fulfilled') {
      customInstructions.value = ciRes.value.data?.instructions || []
    }
    if (sessRes.status === 'fulfilled') {
      aiSessions.value = sessRes.value.data?.sessions || []
    }
  }
  catch (e: any) {
    reviewReport.value = e?.response?.data?.detail || '体检服务暂未就绪'
  }
  finally {
    loading.value = false
  }
}

async function handleCopilotSpec() {
  if (!copilotSpecReq.value.trim()) {
    message.warning('请输入业务自动化需求描述')
    return
  }
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/copilot/spec'), {
      requirement_text: copilotSpecReq.value.trim(),
    })
    copilotSpecOutput.value = res.data?.markdown || JSON.stringify(res.data, null, 2)
    message.success('已生成结构化 RPA 需求规格书（/spec）')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '生成需求规格失败')
  }
}

async function handleCopilotExplain() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/copilot/explain'), {
      flow_spec: { name: currentPid() || '当前流程', steps: [] },
    })
    copilotSpecOutput.value = res.data?.markdown || JSON.stringify(res.data, null, 2)
    message.success('已生成流程业务说明书（/explain）')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '流程解释失败')
  }
}

async function handleCreateCustomInstruction() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/custom-instructions/create'), {
      name: customInstrName.value.trim(),
      title: customInstrTitle.value.trim() || customInstrName.value.trim(),
      description: customInstrTitle.value.trim(),
      params: [{ name: 'text', type: 'Str', required: true }],
      body_code: customInstrBody.value,
    })
    phase7Output.value = JSON.stringify(res.data?.instruction || res.data, null, 2)
    message.success('自定义 Python 原子指令已通过 AST 审计并热注册')
    const listRes = await axios.get(apiUrl('/scheduler/local-api/v1/custom-instructions/list'))
    customInstructions.value = listRes.data?.instructions || []
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '生成自定义指令失败')
  }
}

async function handleDemoPermissionAndCompact() {
  try {
    const reqRes = await axios.post(apiUrl('/scheduler/local-api/v1/agent/permission/request'), {
      session_id: 'studio_ui',
      tool_name: 'astron_local_run',
      action: 'execute',
      risk_level: 'high',
      description: '运行高风险财务提交脚本',
    })
    pendingPerm.value = reqRes.data
    const compRes = await axios.post(apiUrl('/scheduler/local-api/v1/agent/history/compact'), {
      messages: [
        { role: 'user', content: '执行 invoice_flow 处理 {{order_list}}' },
        { role: 'assistant', content: '已完成初始化' },
      ],
      keep_recent: 1,
    })
    phase7Output.value = JSON.stringify({ permission: reqRes.data, compacted: compRes.data }, null, 2)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '权限/摘要演练失败')
  }
}

async function handleDecidePermission(decision: string) {
  if (!pendingPerm.value?.permission_id)
    return
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/agent/permission/decide'), {
      permission_id: pendingPerm.value.permission_id,
      decision,
    })
    pendingPerm.value = null
    phase7Output.value = JSON.stringify(res.data, null, 2)
    message.success(`已执行审批决策：${decision}`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '审批提交失败')
  }
}

async function handleTestElementHeal() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/elements/heal'), {
      element_info: { tag: 'button', text: '提交订单', role: 'button', classes: 'btn-primary' },
      candidates: [
        { tag: 'button', text: '取消', role: 'button', css_selector: '#cancel' },
        { tag: 'button', text: '提交订单', role: 'button', classes: 'btn-primary new-v2', css_selector: '#submit-v2' },
      ],
    })
    phase7Output.value = JSON.stringify(res.data, null, 2)
    message.success(`元素自愈匹配：${res.data?.healed_selector || '未命中'} (${res.data?.best_score})`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '元素自愈测试失败')
  }
}

async function handleModelTestAndTokens() {
  try {
    const [mRes, tRes] = await Promise.all([
      axios.post(apiUrl('/scheduler/local-api/v1/llm/model-test'), { base_url: llmTestBaseUrl.value.trim(), dry_run: true }),
      axios.post(apiUrl('/scheduler/local-api/v1/llm/text/count'), { text: tokenSampleText.value }),
    ])
    phase7Output.value = JSON.stringify({ model_test: mRes.data, tokens: tRes.data }, null, 2)
    message.success(`预估 Token：${tRes.data?.estimated_tokens || 0}`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '测速/计数失败')
  }
}

async function handleCreateAiSession() {
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/ai/sessions/create'), {
      title: newSessionTitle.value.trim() || '新 RPA 会话',
    })
    newSessionTitle.value = ''
    const res = await axios.get(apiUrl('/scheduler/local-api/v1/ai/sessions/list'))
    aiSessions.value = res.data?.sessions || []
    message.success('已创建 AI 会话')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '创建会话失败')
  }
}

async function handleRenameAiSession(sid: string, oldTitle: string) {
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/ai/sessions/rename'), {
      session_id: sid,
      title: `${oldTitle}_已归档`,
    })
    const res = await axios.get(apiUrl('/scheduler/local-api/v1/ai/sessions/list'))
    aiSessions.value = res.data?.sessions || []
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '重命名失败')
  }
}

async function handleDeleteAiSession(sid: string) {
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/ai/sessions/delete'), { session_id: sid })
    const res = await axios.get(apiUrl('/scheduler/local-api/v1/ai/sessions/list'))
    aiSessions.value = res.data?.sessions || []
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '删除会话失败')
  }
}

// --- Tab 2 ---
async function loadWebhooksAndPip() {
  try {
    const [whRes, audRes, pipRes, imRes, trigRes, hkRes] = await Promise.allSettled([
      axios.post(apiUrl('/scheduler/local-api/v1/webhooks/list'), {}),
      axios.post(apiUrl('/scheduler/local-api/v1/webhooks/audits'), { limit: 20 }),
      axios.get(apiUrl('/scheduler/local-api/v1/pip/status')),
      axios.get(apiUrl('/scheduler/local-api/v1/triggers/im-bots/list')),
      axios.get(apiUrl('/scheduler/local-api/v1/triggers/list')),
      axios.get(apiUrl('/scheduler/local-api/v1/triggers/hotkeys/list')),
    ])
    if (whRes.status === 'fulfilled')
      webhooks.value = whRes.value.data?.webhooks || []
    if (audRes.status === 'fulfilled')
      webhookAudits.value = audRes.value.data?.audits || []
    if (pipRes.status === 'fulfilled')
      pipStatus.value = pipRes.value.data || null
    if (imRes.status === 'fulfilled')
      imBots.value = imRes.value.data?.bots || []
    if (trigRes.status === 'fulfilled')
      eventTriggers.value = trigRes.value.data?.triggers || []
    if (hkRes.status === 'fulfilled')
      hotkeys.value = hkRes.value.data?.hotkeys || []
  }
  catch {
    // ignore
  }
}

async function createImBot() {
  const pid = currentPid()
  if (!pid) {
    message.warning('未找到当前工程 ID')
    return
  }
  if (!newBotAppId.value.trim() || !newBotSecret.value.trim()) {
    message.warning('请填写 Bot/App ID 与 Secret')
    return
  }
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/triggers/im-bots/create'), {
      platform: newBotPlatform.value,
      name: newBotName.value.trim() || `${newBotPlatform.value}_bot`,
      flow_id: pid,
      app_id: newBotAppId.value.trim(),
      app_secret: newBotSecret.value.trim(),
      keyword_prefix: newBotPrefix.value.trim(),
    })
    newBotName.value = ''
    newBotAppId.value = ''
    newBotSecret.value = ''
    message.success('IM 长连接机器人已创建（免公网 IP）')
    await loadWebhooksAndPip()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '创建 IM 机器人失败')
  }
}

async function toggleImBot(bot: any) {
  const endpoint = bot.status === 'running' ? '/scheduler/local-api/v1/triggers/im-bots/stop' : '/scheduler/local-api/v1/triggers/im-bots/start'
  try {
    await axios.post(apiUrl(endpoint), { bot_trigger_id: bot.bot_trigger_id })
    message.success(bot.status === 'running' ? '已停止长连接' : '已启动长连接监听')
    await loadWebhooksAndPip()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '操作失败')
  }
}

async function testImBot(bot: any) {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/triggers/im-bots/test'), {
      bot_trigger_id: bot.bot_trigger_id,
      text: `${bot.keyword_prefix || ''} test_ping`.trim(),
    })
    message.success(`模拟触发完成：matched=${Boolean(res.data?.dispatch?.matched)}`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '模拟测试失败')
  }
}

async function deleteImBot(botId: string) {
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/triggers/im-bots/delete'), { bot_trigger_id: botId })
    message.success('已删除 IM 机器人')
    await loadWebhooksAndPip()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '删除失败')
  }
}

async function createWebhook() {
  const pid = currentPid()
  if (!pid) {
    message.warning('未找到当前工程 ID')
    return
  }
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/webhooks/create'), {
      flow_id: pid,
      name: newWebhookName.value.trim() || `${pid}_webhook`,
    })
    newWebhookName.value = ''
    message.success('Webhook 触发器已创建')
    await loadWebhooksAndPip()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '创建 Webhook 失败')
  }
}

async function deleteWebhook(triggerId: string) {
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/webhooks/delete'), { trigger_id: triggerId })
    message.success('已删除 Webhook')
    await loadWebhooksAndPip()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '删除失败')
  }
}

async function createFileTrigger() {
  const pid = currentPid()
  if (!pid || !newFileWatchDir.value.trim()) {
    message.warning('请填写监听目录路径')
    return
  }
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/triggers/file/create'), {
      flow_id: pid,
      name: `文件监听_${newFilePattern.value || '*'}`,
      watch_dir: newFileWatchDir.value.trim(),
      pattern: newFilePattern.value.trim() || '*',
    })
    newFileWatchDir.value = ''
    message.success('文件监控触发器已创建')
    await loadWebhooksAndPip()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '创建文件监听失败')
  }
}

async function pollFileTriggers() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/triggers/file/poll'), {})
    message.success(`扫描完成，命中 ${res.data?.fired_count || 0} 个文件变更事件`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '文件扫描失败')
  }
}

async function createEmailTrigger() {
  const pid = currentPid()
  if (!pid) {
    message.warning('未找到当前工程 ID')
    return
  }
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/triggers/email/create'), {
      flow_id: pid,
      name: `邮件触发_${newEmailSubject.value || '全部'}`,
      sender_contains: newEmailSender.value.trim(),
      subject_contains: newEmailSubject.value.trim(),
    })
    newEmailSender.value = ''
    newEmailSubject.value = ''
    message.success('邮件到达触发器已创建')
    await loadWebhooksAndPip()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '创建邮件触发器失败')
  }
}

async function evaluateEmailSample() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/triggers/email/evaluate'), {
      message: {
        sender: newEmailSender.value.trim() || 'finance@example.com',
        subject: newEmailSubject.value.trim() || '日报汇总',
        has_attachment: true,
      },
    })
    message.success(`模拟邮件匹配命中 ${res.data?.matched_count || 0} 条规则`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '测试邮件触发失败')
  }
}

async function deleteEventTrigger(triggerId: string) {
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/triggers/delete'), { trigger_id: triggerId })
    message.success('已删除事件触发器')
    await loadWebhooksAndPip()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '删除失败')
  }
}

async function bindGlobalHotkey() {
  const pid = currentPid() || 'demo_flow'
  if (!newHotkeyCombo.value.trim()) {
    message.warning('请输入全局快捷键组合，例如 Ctrl+Shift+F9')
    return
  }
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/triggers/hotkeys/bind'), {
      hotkey: newHotkeyCombo.value.trim(),
      flow_id: pid,
      name: newHotkeyName.value.trim() || `${pid}_hotkey`,
      overwrite: true,
    })
    newHotkeyName.value = ''
    try {
      await (window as any).electron?.ipcRenderer?.invoke('global-hotkey-sync', apiUrl('/scheduler/local-api/v1'))
    }
    catch {}
    message.success('全局热键已绑定并同步至系统快捷键')
    await loadWebhooksAndPip()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '绑定热键失败')
  }
}

async function testGlobalHotkey(hotkey: string) {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/triggers/hotkeys/trigger'), {
      hotkey,
      dry_run: true,
    })
    message.success(`热键命中：${res.data?.binding?.flow_id || hotkey}`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '触发测试失败')
  }
}

async function deleteGlobalHotkey(hotkey: string) {
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/triggers/hotkeys/delete'), { hotkey })
    try {
      await (window as any).electron?.ipcRenderer?.invoke('global-hotkey-sync', apiUrl('/scheduler/local-api/v1'))
    }
    catch {}
    message.success('已解绑全局热键并同步至系统')
    await loadWebhooksAndPip()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '解绑失败')
  }
}

async function runInPip() {
  const pid = currentPid()
  if (!pid) {
    message.warning('未找到当前工程 ID')
    return
  }
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/flows/run'), {
      flow_id: pid,
      use_virtual_desktop: true,
    })
    message.success(`已提交画中画后台执行（ID: ${res.data?.execution_id || res.data?.execution?.execution_id || 'started'}）`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '画中画启动失败')
  }
}

// --- Tab 3: Vault & Skills ---
async function loadVaultAndSkills() {
  try {
    const [cRes, sRes, aRes] = await Promise.allSettled([
      axios.get(apiUrl('/scheduler/local-api/v1/ipaas/connectors/list')),
      axios.get(apiUrl('/scheduler/local-api/v1/skills/list')),
      axios.get(apiUrl('/scheduler/local-api/v1/assets/list')),
    ])
    if (cRes.status === 'fulfilled')
      connectors.value = cRes.value.data?.connectors || []
    if (sRes.status === 'fulfilled')
      skills.value = sRes.value.data?.skills || []
    if (aRes.status === 'fulfilled')
      globalAssets.value = aRes.value.data?.assets || []
  }
  catch {
    // ignore
  }
}

async function saveGlobalAsset() {
  if (!newAssetName.value.trim()) {
    message.warning('请填写全局资产名称')
    return
  }
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/assets/set'), {
      name: newAssetName.value.trim(),
      value: newAssetValue.value,
      value_type: newAssetType.value,
      env: newAssetEnv.value,
    })
    newAssetName.value = ''
    newAssetValue.value = ''
    message.success('全局资产已保存')
    await loadVaultAndSkills()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '保存全局资产失败')
  }
}

async function inspectGlobalAsset(name: string, env: string) {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/assets/get'), { name, env, mask_secret: true })
    message.info(`${env}/${name} = ${JSON.stringify(res.data?.asset?.value)}`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '读取资产失败')
  }
}

async function deleteGlobalAsset(name: string, env: string) {
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/assets/delete'), { name, env })
    message.success('已删除全局资产')
    await loadVaultAndSkills()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '删除资产失败')
  }
}

async function upsertConnector() {
  if (!newConnId.value.trim() || !newConnName.value.trim()) {
    message.warning('请填写凭据 ID 与名称')
    return
  }
  try {
    const cfg = JSON.parse(newConnConfig.value || '{}')
    await axios.post(apiUrl('/scheduler/local-api/v1/ipaas/connectors/upsert'), {
      connector_id: newConnId.value.trim(),
      provider: newConnProvider.value.trim() || 'custom',
      name: newConnName.value.trim(),
      config: cfg,
    })
    newConnId.value = ''
    newConnName.value = ''
    message.success('加密凭据已保存至本地 Vault')
    await loadVaultAndSkills()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '保存凭据失败（请检查 JSON 格式）')
  }
}

async function deleteConnector(cid: string) {
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/ipaas/connectors/delete'), { connector_id: cid })
    message.success('已删除凭据')
    await loadVaultAndSkills()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '删除失败')
  }
}

async function validateOrImportSkill(doImport: boolean) {
  if (!skillDirInput.value.trim()) {
    message.warning('请输入本地 SKILL 目录路径')
    return
  }
  const ep = doImport ? '/scheduler/local-api/v1/skills/import' : '/scheduler/local-api/v1/skills/validate'
  try {
    const res = await axios.post(apiUrl(ep), { skill_dir: skillDirInput.value.trim(), overwrite: true })
    skillCheckOutput.value = JSON.stringify(res.data, null, 2)
    message.success(doImport ? '技能包已导入' : '技能包校验完成')
    if (doImport)
      await loadVaultAndSkills()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '技能包操作失败')
  }
}

async function exportBuiltinSkills() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/skills/export-builtin'), {})
    skillCheckOutput.value = JSON.stringify(res.data, null, 2)
    message.success('内置 SKILL.md 技能包已导出')
    await loadVaultAndSkills()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '导出失败')
  }
}

// --- Tab 4: History, HITL, UV/MCP, Ops ---
async function loadHistoryAndOps() {
  try {
    const [hRes, uvRes, arRes, lkRes, wsRes, qRes, htRes, dbRes, wdRes, dgRes, vrRes, roiRes, psRes, wtRes, alRes, ahRes, akRes, mfRes, jrRes, auRes, pcRes, ppRes, favRes, prmRes] = await Promise.allSettled([
      axios.post(apiUrl('/scheduler/local-api/v1/executions/history'), { limit: 30 }),
      axios.get(apiUrl('/scheduler/local-api/v1/runtime/uv/status')),
      axios.get(apiUrl('/scheduler/local-api/v1/system/autorun/status')),
      axios.get(apiUrl('/scheduler/local-api/v1/locks/list')),
      axios.get(apiUrl('/scheduler/local-api/v1/settings/workspace')),
      axios.get(apiUrl('/scheduler/local-api/v1/queues/list')),
      axios.get(apiUrl('/scheduler/local-api/v1/system/health/telemetry')),
      axios.get(apiUrl('/scheduler/local-api/v1/databook/sheets')),
      axios.get(apiUrl('/scheduler/local-api/v1/watchdog/status')),
      axios.get(apiUrl('/scheduler/local-api/v1/diagnostics/list')),
      axios.get(apiUrl('/scheduler/local-api/v1/versions/list')),
      axios.get(apiUrl('/scheduler/local-api/v1/roi/summary')),
      axios.get(apiUrl('/scheduler/local-api/v1/executions/pause-states')),
      axios.get(apiUrl('/scheduler/local-api/v1/triggers/window/list')),
      axios.get(apiUrl('/scheduler/local-api/v1/alarms/rules/list')),
      axios.get(apiUrl('/scheduler/local-api/v1/alarms/history')),
      axios.get(apiUrl('/scheduler/local-api/v1/integrations/api-keys/list')),
      axios.get(apiUrl('/scheduler/local-api/v1/integrations/mcp-flows/list')),
      axios.get(apiUrl('/scheduler/local-api/v1/agent/journal/project'), { params: { session_id: 'default' } }),
      axios.get(apiUrl('/scheduler/local-api/v1/authoring/session/state'), { params: { flow_id: currentPid() || 'demo_flow' } }),
      axios.get(apiUrl('/scheduler/local-api/v1/flows/params/cache/get'), { params: { flow_id: currentPid() || 'demo_flow' } }),
      axios.get(apiUrl('/scheduler/local-api/v1/flows/params/presets/list'), { params: { flow_id: currentPid() || 'demo_flow' } }),
      axios.get(apiUrl('/scheduler/local-api/v1/studio/favorites/list')),
      axios.get(apiUrl('/scheduler/local-api/v1/studio/prompts/list')),
    ])
    if (hRes.status === 'fulfilled')
      execHistory.value = hRes.value.data?.executions || []
    if (uvRes.status === 'fulfilled')
      uvStatus.value = uvRes.value.data?.runtime || uvRes.value.data || null
    if (arRes.status === 'fulfilled') {
      autorunStatus.value = arRes.value.data || null
      autorunBootFlows.value = (arRes.value.data?.boot_flows || []).join(',')
    }
    if (lkRes.status === 'fulfilled')
      activeLocks.value = lkRes.value.data?.locks || []
    if (wsRes.status === 'fulfilled' && wsRes.value.data?.settings)
      wsSettings.value = wsRes.value.data.settings
    if (qRes.status === 'fulfilled')
      workQueues.value = qRes.value.data?.queues || []
    if (htRes.status === 'fulfilled')
      healthTelemetry.value = htRes.value.data || null
    if (dbRes.status === 'fulfilled')
      databookSheets.value = dbRes.value.data?.sheets || []
    if (wdRes.status === 'fulfilled')
      watchdogInfo.value = wdRes.value.data || null
    if (dgRes.status === 'fulfilled')
      diagRecords.value = dgRes.value.data?.records || []
    if (vrRes.status === 'fulfilled')
      flowVersions.value = vrRes.value.data?.versions || []
    if (roiRes.status === 'fulfilled')
      roiSummary.value = roiRes.value.data || null
    if (psRes.status === 'fulfilled')
      pauseStates.value = psRes.value.data?.states || []
    if (wtRes.status === 'fulfilled')
      winTriggers.value = wtRes.value.data?.triggers || []
    if (alRes.status === 'fulfilled')
      alarmRules.value = alRes.value.data?.rules || []
    if (ahRes.status === 'fulfilled')
      alarmHistory.value = ahRes.value.data?.history || []
    if (akRes.status === 'fulfilled')
      apiKeysList.value = akRes.value.data?.keys || []
    if (mfRes.status === 'fulfilled')
      mcpFlowTools.value = mfRes.value.data?.tools || []
    if (jrRes.status === 'fulfilled' && jrRes.value.data?.corrupt_line_count > 0)
      opsDiagnosticOutput.value = JSON.stringify(jrRes.value.data, null, 2)
    if (auRes.status === 'fulfilled')
      authoringSessionState.value = auRes.value.data || null
    if (pcRes.status === 'fulfilled' && pcRes.value.data?.presets)
      paramPresetsList.value = pcRes.value.data.presets
    if (ppRes.status === 'fulfilled')
      paramPresetsList.value = ppRes.value.data?.presets || paramPresetsList.value
    if (favRes.status === 'fulfilled')
      studioFavorites.value = favRes.value.data?.favorites || []
    if (prmRes.status === 'fulfilled')
      studioPrompts.value = prmRes.value.data?.presets || []
  }
  catch {
    // ignore
  }
}

async function checkExecStatus(execId: string) {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/executions/status'), { execution_id: execId })
    message.info(`状态：${res.data?.execution?.state || res.data?.execution?.status || 'unknown'}`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '查询状态失败')
  }
}

async function submitHitlForm() {
  if (!hitlExecId.value.trim()) {
    message.warning('请输入挂起等待人工输入的 Execution ID')
    return
  }
  try {
    const body = JSON.parse(hitlPayloadJson.value || '{}')
    await axios.post(apiUrl('/scheduler/local-api/v1/executions/form-submit'), {
      execution_id: hitlExecId.value.trim(),
      input_json: body,
    })
    message.success('人工审批/表单参数已提交，流程已恢复运行')
    await loadHistoryAndOps()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '提交失败')
  }
}

async function buildUvMcpCommand() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/runtime/uv/mcp-command'), {
      package_name: mcpPkgName.value.trim() || 'astronverse-local-mcp',
    })
    mcpCmdOutput.value = JSON.stringify(res.data, null, 2)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '生成 MCP 启动配置失败')
  }
}

async function checkHotUpdate() {
  if (!updateManifestUrl.value.trim()) {
    message.warning('请输入更新 Manifest JSON URL')
    return
  }
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/system/check-update'), {
      manifest_url: updateManifestUrl.value.trim(),
      dry_run: true,
    })
    updateResult.value = JSON.stringify(res.data?.update || res.data, null, 2)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '检查更新失败')
  }
}

async function exportTaskCapture() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/capture/export'), {
      title: `任务录屏采集_${currentPid() || 'demo'}`,
      steps: [],
    })
    captureOutput.value = JSON.stringify(res.data, null, 2)
    message.success('已导出任务步骤文档')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '导出失败')
  }
}

async function handleDeleteUploadedFile() {
  if (!deleteFilePath.value.trim())
    return
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/files/delete'), { path: deleteFilePath.value.trim() })
    deleteFilePath.value = ''
    message.success('已删除沙箱上传文件')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '删除文件失败')
  }
}

async function handleDeleteRunnerFlow() {
  if (!deleteFlowId.value.trim())
    return
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/flows/delete'), { flow_id: deleteFlowId.value.trim() })
    deleteFlowId.value = ''
    message.success('已从本地运行库删除流程')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '删除流程失败')
  }
}

async function handleVerifyRuntime() {
  try {
    const parsed = JSON.parse(opsVerifyJson.value || '{}')
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/runtime/verify'), parsed)
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    message.success(res.data?.ok ? '运行结果断言全部通过' : '部分断言未通过')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '断言校验失败')
  }
}

async function handleInspectArtifact() {
  if (!opsArtifactPath.value.trim()) {
    message.warning('请输入产物文件路径（Excel/CSV/JSON/图片）')
    return
  }
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/runtime/artifact-context'), {
      paths: [opsArtifactPath.value.trim()],
    })
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '产物摘要提取失败')
  }
}

async function handleSafeInstallPackage() {
  if (!opsPkgSpec.value.trim()) {
    message.warning('请输入安全包名，例如 openpyxl>=3.1')
    return
  }
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/runtime/packages/install'), {
      package_spec: opsPkgSpec.value.trim(),
      dry_run: true,
    })
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    message.success('已完成包规范安全校验与安装预演')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '包安装校验失败')
  }
}

async function handleReadExecutionLogs() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/apps/log/read'), {
      execution_id: opsLogExecId.value.trim(),
      tail_lines: 100,
    })
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '读取执行日志失败')
  }
}

async function handleSaveAutoRun(enableFlag: boolean) {
  try {
    const flows = autorunBootFlows.value.split(',').map(s => s.trim()).filter(Boolean)
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/system/autorun/configure'), {
      enabled: enableFlag,
      boot_flows: flows,
      apply_os_registration: false,
    })
    autorunStatus.value = res.data
    message.success(enableFlag ? '已启用开机自启与断电重启自恢复队列' : '已关闭开机自启')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '保存开机自启配置失败')
  }
}

async function handleAnalyzeProjectDeps() {
  if (!depsProjectDir.value.trim()) {
    message.warning('请输入本地工程目录路径')
    return
  }
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/project/deps/analyze'), {
      project_dir: depsProjectDir.value.trim(),
    })
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    message.success(`依赖分析完成（缓存命中: ${res.data?.cache_hit ? '是' : '否'}）`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '工程依赖分析失败')
  }
}

async function handleValidateRequirements() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/project/deps/validate-requirements'), {
      requirements_text: depsReqText.value,
      mirror: depsMirror.value,
    })
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    message.success(res.data?.valid ? 'requirements.txt 校验通过' : '发现冲突或非法依赖行')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '依赖校验失败')
  }
}

async function handlePreviewOrEditTable(doSave: boolean) {
  if (!dtFilePath.value.trim()) {
    message.warning('请输入 CSV / JSON / Excel 表格文件路径')
    return
  }
  try {
    const edits = doSave ? [{ row: Number(dtEditRow.value), col: Number(dtEditCol.value), value: dtEditVal.value }] : []
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/datatable/preview-edit'), {
      file_path: dtFilePath.value.trim(),
      edits,
      save: doSave,
      max_rows: 30,
    })
    dtPreviewData.value = res.data
    message.success(doSave ? '已保存单元格修改' : `已加载 ${res.data?.total_rows || 0} 行数据`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '数据表加载/编辑失败')
  }
}

async function handleLockAction(acquireFlag: boolean) {
  const ep = acquireFlag ? '/scheduler/local-api/v1/locks/acquire' : '/scheduler/local-api/v1/locks/unlock'
  try {
    const res = await axios.post(apiUrl(ep), {
      resource_key: lockKeyInput.value.trim(),
      owner_id: lockOwnerInput.value.trim() || 'studio',
      ttl_seconds: 120,
    })
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    await loadHistoryAndOps()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '资源锁操作失败')
  }
}

async function handleMustRunCatchup() {
  const pid = currentPid() || 'demo_flow'
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/schedules/must-run/upsert'), {
      schedule_id: mustRunSchedId.value.trim() || 'must_run_default',
      flow_id: pid,
      must_run: true,
      next_due_at: Math.floor(Date.now() / 1000) - 120,
    })
    const evalRes = await axios.post(apiUrl('/scheduler/local-api/v1/schedules/must-run/evaluate'), {
      mark_dispatched: false,
    })
    opsDiagnosticOutput.value = JSON.stringify(evalRes.data, null, 2)
    message.success(`检出 ${evalRes.data?.catchup_count || 0} 条错过必跑任务`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '错过必跑评估失败')
  }
}

async function handleSubWorkflowAndThinking() {
  const target = subflowTargetId.value.trim() || currentPid() || 'demo_subflow'
  try {
    const [wfRes, _push] = await Promise.all([
      axios.post(apiUrl('/scheduler/local-api/v1/workflows/call'), { flow_id: target, dry_run: true }),
      axios.post(apiUrl('/scheduler/local-api/v1/executions/thinking/push'), {
        execution_id: target,
        stage: 'subflow',
        message: thinkingMsg.value.trim() || `调用子流程 ${target}`,
        progress_pct: 80,
      }),
    ])
    const readRes = await axios.post(apiUrl('/scheduler/local-api/v1/executions/thinking/read'), { execution_id: target })
    opsDiagnosticOutput.value = JSON.stringify({ workflow_call: wfRes.data, thinking: readRes.data }, null, 2)
    message.success('子流程预演与实时思考流已更新')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '子流程调用失败')
  }
}

async function handleSaveWorkspaceSettings() {
  try {
    const [sRes, pRes] = await Promise.all([
      axios.post(apiUrl('/scheduler/local-api/v1/settings/workspace'), wsSettings.value),
      axios.post(apiUrl('/scheduler/local-api/v1/settings/data-path/preflight'), { target_path: wsSettings.value.app_data_path || '.' }),
    ])
    opsDiagnosticOutput.value = JSON.stringify({ saved: sRes.data?.settings, preflight: pRes.data }, null, 2)
    message.success('工作区自动保存与防遮挡偏好已保存')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '保存工作区设置失败')
  }
}

async function handleResourceTxDemo(doRollback: boolean) {
  try {
    const b = await axios.post(apiUrl('/scheduler/local-api/v1/resources/tx/begin'), { label: 'studio_demo' })
    const txId = b.data?.transaction_id
    await axios.post(apiUrl('/scheduler/local-api/v1/resources/tx/stage'), {
      transaction_id: txId,
      relative_path: 'demo_dialog.html',
      content: '<div>AstronRPA Safe Tx</div>',
    })
    const fin = await axios.post(
      apiUrl(doRollback ? '/scheduler/local-api/v1/resources/tx/rollback' : '/scheduler/local-api/v1/resources/tx/commit'),
      { transaction_id: txId },
    )
    opsDiagnosticOutput.value = JSON.stringify(fin.data, null, 2)
    message.success(doRollback ? '资源事务已安全回滚' : '资源事务已原子提交')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '资源事务演练失败')
  }
}

async function handleQueueAction(act: 'enqueue' | 'dequeue' | 'reenqueue') {
  const qn = newQueueName.value.trim() || 'default'
  try {
    let res: any
    if (act === 'enqueue') {
      res = await axios.post(apiUrl('/scheduler/local-api/v1/queues/enqueue'), {
        queue_name: qn,
        payload: JSON.parse(newQueuePayload.value || '{}'),
      })
    }
    else if (act === 'dequeue') {
      res = await axios.post(apiUrl('/scheduler/local-api/v1/queues/dequeue'), { queue_name: qn })
    }
    else {
      res = await axios.post(apiUrl('/scheduler/local-api/v1/queues/reenqueue'), { queue_name: qn })
    }
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    await loadHistoryAndOps()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '队列操作失败')
  }
}

async function handleSearchLogs() {
  if (!logSearchQuery.value.trim())
    return
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/apps/log/search'), {
      query: logSearchQuery.value.trim(),
      max_hits: 50,
    })
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '日志检索失败')
  }
}

async function handleExportPddDocx() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/capture/export-docx'), {
      title: `PDD_${currentPid() || 'demo'}`,
      events: [{ action: 'open_url', title: '打开业务系统', url: 'https://example.com' }],
    })
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    message.success(`已导出 Word PDD：${res.data?.output_path || ''}`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '导出 Word PDD 失败')
  }
}

async function handleExportCrashBundle() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/system/diagnostics/crash-bundle'), {
      error_message: 'manual_health_snapshot',
    })
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    message.success(`诊断快照已生成：${res.data?.bundle_path || ''}`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '生成诊断快照失败')
  }
}

async function handleSignDeepLink() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/url-protocol/sign'), {
      flow_id: currentPid() || 'demo_flow',
      params: { source: 'toolbox' },
    })
    deepLinkUrl.value = res.data?.url || ''
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    message.success('已签发 astronrpa:// 深度链接')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '签发深度链接失败')
  }
}

async function handleVerifyDeepLink() {
  if (!deepLinkUrl.value.trim())
    return
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/url-protocol/verify'), {
      url: deepLinkUrl.value.trim(),
    })
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    message.info(res.data?.allowed ? '深度链接验签通过' : `验签拒绝：${res.data?.reason}`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '深度链接验签失败')
  }
}

async function handleVideoReplayAction(exportGif: boolean) {
  try {
    const eid = videoExecId.value.trim() || 'demo_exec'
    if (!exportGif) {
      const tinyPngB64 = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/executions/video/push-frame'), {
        execution_id: eid,
        image_b64: tinyPngB64,
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success(`已写入回放帧（共 ${res.data?.buffered_frames || 0} 帧）`)
    }
    else {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/executions/video/export-gif'), {
        execution_id: eid,
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success(res.data?.ok ? `故障回放 GIF 已导出：${res.data.output_path}` : '当前尚无缓存帧')
    }
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '故障录像回放操作失败')
  }
}

async function handleDataBookAction(action: 'create' | 'append' | 'read' | 'export') {
  const sname = newSheetName.value.trim() || 'Orders'
  try {
    let res: any
    if (action === 'create') {
      res = await axios.post(apiUrl('/scheduler/local-api/v1/databook/create'), {
        sheet_name: sname,
        headers: ['OrderNo', 'Amount'],
      })
    }
    else if (action === 'append') {
      res = await axios.post(apiUrl('/scheduler/local-api/v1/databook/append'), {
        sheet_name: sname,
        values: JSON.parse(newSheetRowJson.value || '[]'),
      })
    }
    else if (action === 'read') {
      res = await axios.post(apiUrl('/scheduler/local-api/v1/databook/read'), { sheet_name: sname, limit: 50 })
    }
    else {
      res = await axios.post(apiUrl('/scheduler/local-api/v1/databook/export'), { sheet_name: sname, fmt: 'csv' })
    }
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    await loadHistoryAndOps()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || 'DataBook 操作失败')
  }
}

async function handleWatchdogAction(scan: boolean) {
  try {
    if (!scan) {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/watchdog/heartbeat'), {
        execution_id: videoExecId.value.trim() || 'demo_exec',
        step_name: 'HeartbeatCheck',
        threshold_sec: 120,
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success('已上报执行心跳')
    }
    else {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/watchdog/scan'), { save_dump: true })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.info(`卡死巡检完成：命中 ${res.data?.stuck_count || 0} 个挂起任务`)
    }
    await loadHistoryAndOps()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '看门狗操作失败')
  }
}

async function handleDiagnosticsAction(action: 'capture' | 'resolve', recordId = '') {
  try {
    if (action === 'capture') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/diagnostics/capture'), {
        execution_id: videoExecId.value.trim() || 'demo_exec',
        flow_id: currentPid() || 'demo_flow',
        step_id: 'step_1',
        error_message: 'ElementNotFound: button#submit',
        variables: { order_no: 'ORD-2026', api_token: 'secret-token' },
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success(`已捕获错误快照并归因：${res.data?.category || 'unknown'}`)
    }
    else {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/diagnostics/resolve'), {
        record_id: recordId || diagRecords.value[0]?.record_id || '',
        resolution_note: '已在工具箱确认修复',
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success('已标记诊断记录为已解决')
    }
    await loadHistoryAndOps()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || 'AI 报错诊断操作失败')
  }
}

async function handleFlowGovernance(action: 'search' | 'references' | 'orphans') {
  const sampleFlow = {
    variables: { order_no: 'ORD-1', unused_var: 0 },
    steps: [{ id: 's1', atomic: 'DataBookExt.append_row', inputs: { val: '{{order_no}}' } }],
  }
  try {
    let res: any
    if (action === 'search') {
      res = await axios.post(apiUrl('/scheduler/local-api/v1/flow-tools/search'), {
        flow_spec: sampleFlow,
        query: flowSearchQuery.value.trim() || 'order_no',
      })
    }
    else if (action === 'references') {
      res = await axios.post(apiUrl('/scheduler/local-api/v1/flow-tools/references'), {
        flow_spec: sampleFlow,
        symbol_name: flowRefSymbol.value.trim() || 'order_no',
      })
    }
    else {
      res = await axios.post(apiUrl('/scheduler/local-api/v1/flow-tools/orphans'), {
        flow_spec: sampleFlow,
        clean: false,
      })
    }
    copilotSpecOutput.value = JSON.stringify(res.data, null, 2)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '工程检索/引用分析失败')
  }
}

async function handleFlowVersionAction(action: 'publish' | 'diff') {
  const fid = currentPid() || 'demo_flow'
  try {
    if (action === 'publish') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/versions/publish'), {
        flow_id: fid,
        flow_spec: { steps: [{ id: 's1', atomic: 'DataBookExt.create_sheet' }] },
        changelog: versionChangelog.value.trim() || 'snapshot',
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success(`已发布本地版本快照 v${res.data?.version}`)
      await loadHistoryAndOps()
    }
    else {
      const vList = flowVersions.value.filter(v => v.flow_id === fid)
      if (vList.length < 2) {
        message.warning('当前流程至少需要 2 个版本快照才能执行 Diff')
        return
      }
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/versions/diff'), {
        flow_id: fid,
        from_version: vList[1].version,
        to_version: vList[0].version,
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    }
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '版本快照/对比失败')
  }
}

async function handleDiskCacheClean(dryRun: boolean) {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/system/cache/clean'), {
      keep_days: cacheKeepDays.value,
      dry_run: dryRun,
    })
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    message.success(
      dryRun
        ? `扫描完成：总计 ${res.data?.total_size_mb} MB，可释放 ${res.data?.reclaimable_mb} MB`
        : `已安全清理 ${res.data?.deleted_files} 个过期缓存文件`,
    )
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '磁盘缓存治理失败')
  }
}

async function handleVerifyPackageSigstore() {
  if (!depsProjectDir.value.trim()) {
    message.warning('请在上方输入工程或打包目录路径')
    return
  }
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/flows/share/verify-sigstore'), {
      package_dir: depsProjectDir.value.trim(),
    })
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    message.info(res.data?.verified ? '流程包 SHA-256 签章完整性校验通过' : `校验未通过：${res.data?.reason}`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '签章校验失败')
  }
}

async function handleLocalKbAction(ingest: boolean) {
  try {
    if (ingest) {
      if (!kbDocContent.value.trim()) {
        message.warning('请输入要入库的知识文本')
        return
      }
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/kb/ingest'), {
        kb_name: 'default',
        doc_id: `doc_${Date.now()}`,
        content: kbDocContent.value.trim(),
      })
      copilotSpecOutput.value = JSON.stringify(res.data, null, 2)
      message.success(`文档已切片入库（${res.data?.chunk_count || 0} 段）`)
    }
    else {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/kb/search'), {
        kb_name: 'default',
        query: kbQuery.value.trim() || '报销',
        top_k: 5,
      })
      copilotSpecOutput.value = JSON.stringify(res.data, null, 2)
    }
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '本地 RAG 知识库操作失败')
  }
}

async function handleRecordBusinessRoi() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/roi/record'), {
      flow_id: currentPid() || 'demo_flow',
      order_count: 10,
      manual_minutes_per_order: 6,
    })
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    message.success('已记录 10 笔业务单量至 ROI 统计库')
    await loadHistoryAndOps()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '上报 ROI 单量失败')
  }
}

async function handlePauseOrResume(doPause: boolean) {
  try {
    const ep = doPause ? '/scheduler/local-api/v1/executions/pause' : '/scheduler/local-api/v1/executions/resume'
    const res = await axios.post(apiUrl(ep), {
      execution_id: videoExecId.value.trim() || 'demo_exec',
      reason: 'operator_takeover',
    })
    opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    message.success(doPause ? '已协作挂起该执行任务' : '已恢复该执行任务继续运行')
    await loadHistoryAndOps()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '挂起/恢复操作失败')
  }
}

async function handleWindowTrigger(evaluate: boolean) {
  try {
    if (!evaluate) {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/triggers/window/create'), {
        flow_id: currentPid() || 'demo_flow',
        event_type: 'window_created',
        title_contains: newWinTitle.value.trim() || '财务系统',
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success('已注册窗口生命周期触发器')
      await loadHistoryAndOps()
    }
    else {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/triggers/window/evaluate'), {
        event_type: 'window_created',
        window_title: newWinTitle.value.trim() || '财务系统 - 审批弹窗',
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.info(`窗口事件匹配命中 ${res.data?.matched_count || 0} 条规则`)
    }
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '窗口触发器操作失败')
  }
}

async function handleOpsAlarmAction(mode: 'create' | 'eval' | 'delete') {
  try {
    if (mode === 'create') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/alarms/rules/upsert'), {
        name: newAlarmName.value.trim() || '流程失败告警',
        event_types: ['flow_failed', 'execution_timeout'],
        threshold: 1,
        cooldown_seconds: 60,
        channels: [{ type: 'log', target: 'local_ledger' }],
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success('已保存多渠道运维告警规则')
    }
    else if (mode === 'eval') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/alarms/evaluate'), {
        event_type: 'flow_failed',
        flow_id: currentPid() || 'demo_flow',
        message: '演练触发：页面加载超时',
        dispatch: false,
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.info(`告警评估完成：命中 ${res.data?.fired_count || 0} 条，抑制 ${res.data?.suppressed_count || 0} 条`)
    }
    else {
      const rid = alarmRules.value[0]?.rule_id || ''
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/alarms/rules/delete'), { rule_id: rid })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success('已删除首条告警规则')
    }
    await loadHistoryAndOps()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '运维告警操作失败')
  }
}

async function handleProxyAndMigrate(mode: 'proxy' | 'pool' | 'analyze' | 'apply' | 'rollback') {
  try {
    const sampleLegacy = {
      schema_version: '1.0',
      nodes: [{ key: 'Browser.open_url', inputs: { url: 'https://example.com', timeout_ms: 5000 } }],
    }
    if (mode === 'proxy') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/proxy/policy/evaluate'), {
        proxy_url: proxyServerUrl.value.trim(),
        target_url: proxyTargetUrl.value.trim(),
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (mode === 'pool') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/proxy/pool/manage'), {
        action: 'add',
        proxy_entries: [proxyServerUrl.value.trim() || 'http://127.0.0.1:7890'],
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (mode === 'analyze') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/flows/migrate/analyze'), { flow_payload: sampleLegacy })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (mode === 'apply') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/flows/migrate/apply'), {
        flow_id: currentPid() || 'legacy_demo',
        flow_payload: sampleLegacy,
      })
      lastMigrationBackup.value = res.data?.backup_path || ''
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success(`流程已迁移至 v${res.data?.target_version || '1.2'}`)
    }
    else {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/flows/migrate/rollback'), {
        backup_path: lastMigrationBackup.value,
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success('已从备份回滚流程 Schema')
    }
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '代理/迁移操作失败')
  }
}

async function handleGuardAndJournal(mode: 'guard' | 'append' | 'repair') {
  try {
    if (mode === 'guard') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/agent/guard/evaluate'), {
        kind: 'command',
        command: guardCmdInput.value.trim(),
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.info(`护栏判定：${res.data?.decision || 'unknown'} (${res.data?.category || ''})`)
    }
    else if (mode === 'append') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/agent/journal/append'), {
        session_id: 'default',
        event_type: 'message_appended',
        payload: { role: 'user', content: guardCmdInput.value.trim() || 'checkpoint' },
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success('已追加事件溯源会话日志')
    }
    else {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/agent/journal/repair'), { session_id: 'default' })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success(`日志自愈扫描完成（有效 ${res.data?.valid_lines || 0} 行）`)
    }
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '安全护栏/会话日志操作失败')
  }
}

async function handleIntegrationAndDevkit(mode: 'create_key' | 'verify_key' | 'revoke_key' | 'reg_mcp' | 'unreg_mcp' | 'regex' | 'cookie' | 'bloom') {
  try {
    if (mode === 'create_key') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/integrations/api-keys/create'), {
        name: newApiKeyName.value.trim() || '外部集成令牌',
        scopes: ['flows:run', 'flows:read'],
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success('已签发本地 API Key（明文仅展示一次）')
      await loadHistoryAndOps()
    }
    else if (mode === 'verify_key') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/integrations/api-keys/verify'), {
        raw_token: newApiKeyName.value.trim(),
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (mode === 'revoke_key') {
      const kid = apiKeysList.value[0]?.key_id || ''
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/integrations/api-keys/revoke'), { key_id: kid })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      await loadHistoryAndOps()
    }
    else if (mode === 'reg_mcp') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/integrations/mcp-flows/register'), {
        flow_id: currentPid() || 'demo_flow',
        description: '将当前本地流程发布为外部可调用 MCP Tool',
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success('已将流程注册为动态 MCP Tool')
      await loadHistoryAndOps()
    }
    else if (mode === 'unreg_mcp') {
      const tn = mcpFlowTools.value[0]?.tool_name || ''
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/integrations/mcp-flows/unregister'), { tool_name: tn })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      await loadHistoryAndOps()
    }
    else if (mode === 'regex') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/devkit/regex/test'), {
        pattern: devRegexPattern.value,
        text: devRegexSample.value,
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (mode === 'cookie') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/devkit/cookies/convert'), {
        raw_cookies: devCookieInput.value,
        output_format: 'netscape',
        redact_values: true,
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    }
    else {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/devkit/bloom/manage'), {
        action: 'add_and_check',
        items: ['https://example.com/1', 'https://example.com/2', 'https://example.com/1'],
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    }
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '集成治理/开发工具操作失败')
  }
}

async function handleAuthoringAndPackages(mode: 'open' | 'commit' | 'review' | 'undo' | 'redo' | 'extract' | 'resolve_pkg') {
  try {
    const fid = currentPid() || 'demo_flow'
    if (mode === 'open') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/authoring/session/open'), {
        flow_id: fid,
        flow_payload: {
          id: fid,
          steps: [
            { id: 's1', atomic: 'Browser.open_web', params: { url: 'https://example.com' }, output: 'page' },
            { id: 's2', atomic: 'DataProcess.parse_json', params: { text: '{{page}}' }, output: 'parsed' },
          ],
        },
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success('已开启人机协同事务编辑会话（v1）')
      await loadHistoryAndOps()
    }
    else if (mode === 'commit') {
      const ver = authoringSessionState.value?.version || 1
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/authoring/session/commit'), {
        flow_id: fid,
        base_version: ver,
        origin: 'agent',
        summary: 'AI 提议追加数据清洗步骤',
        require_review: true,
        edits: [{ op: 'insert_step', step: { atomic: 'BloomExtractExt.field_clean_pipeline', params: {} } }],
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.info(`协同提交状态：${res.data?.status || 'ok'}`)
      await loadHistoryAndOps()
    }
    else if (mode === 'review') {
      const rid = authoringSessionState.value?.pending_reviews?.[0]?.review_id || ''
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/authoring/session/review'), {
        flow_id: fid,
        review_id: rid,
        decision: 'accept',
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success('已采纳 AI 变更审阅补丁')
      await loadHistoryAndOps()
    }
    else if (mode === 'undo' || mode === 'redo') {
      const ep = mode === 'undo' ? '/scheduler/local-api/v1/authoring/session/undo' : '/scheduler/local-api/v1/authoring/session/redo'
      const res = await axios.post(apiUrl(ep), { flow_id: fid })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      await loadHistoryAndOps()
    }
    else if (mode === 'extract') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/authoring/subflow/extract'), {
        flow_payload: authoringSessionState.value?.flow || {
          id: fid,
          steps: [
            { id: 's1', atomic: 'System.env', params: {}, output: 'url' },
            { id: 's2', atomic: 'Browser.open_web', params: { url: '{{url}}' }, output: 'html' },
          ],
        },
        start_index: 1,
        end_index: 1,
        subflow_name: '抓取网页子流程',
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success('已一键抽取子流程并自动推导出入参')
    }
    else {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/packages/dependencies/resolve'), {
        root_dependencies: { 'finance-kit': '^1.0.0' },
        registry_packages: [
          { name: 'finance-kit', version: '1.2.0', min_client_version: '1.1.0', dependencies: { 'excel-utils': '>=2.0.0' } },
          { name: 'excel-utils', version: '2.1.0', min_client_version: '1.0.0', dependencies: {} },
        ],
        client_version: '1.1.8',
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success(`依赖图求解完成（${res.data?.resolved_count || 0} 个包）`)
    }
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '协同编辑/依赖求解操作失败')
  }
}

async function handleProductivityAndSqlHtml(mode: 'save_cache' | 'save_preset' | 'fav' | 'prompt' | 'sql' | 'html') {
  try {
    const fid = currentPid() || 'demo_flow'
    if (mode === 'save_cache') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/flows/params/cache/save'), {
        flow_id: fid,
        params: { region: '华东', month: '2026-12', api_secret: 'hidden' },
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success('已缓存上次运行入参（已自动剔除敏感字段）')
      await loadHistoryAndOps()
    }
    else if (mode === 'save_preset') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/flows/params/presets/save'), {
        flow_id: fid,
        preset_name: newPresetName.value.trim() || '默认参数预设',
        params: { region: '华东', export_pdf: true },
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success('已保存命名参数预设')
      await loadHistoryAndOps()
    }
    else if (mode === 'fav') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/studio/favorites/toggle'), {
        atomic_key: newFavAtomic.value.trim() || 'Browser.open_web',
        group: '高频指令',
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success(res.data?.favorited ? '已收藏该原子指令' : '已取消收藏')
      await loadHistoryAndOps()
    }
    else if (mode === 'prompt') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/studio/prompts/upsert'), {
        title: newPromptTitle.value.trim() || '通用流程生成模板',
        prompt_template: '请生成用于处理 {biz_name} 报表的自动化流程，并包含异常告警与结果导出。',
        category: 'finance',
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
      message.success('已保存 Copilot Prompt 预设模板')
      await loadHistoryAndOps()
    }
    else if (mode === 'sql') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/devkit/sql/build'), {
        kind: 'select',
        table_name: 'orders',
        columns: ['id', 'amount', 'status'],
        conditions: [{ column: 'status', op: '=', value: 'PAID' }],
        limit: 50,
        dialect: 'mysql',
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    }
    else {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/devkit/html/clean'), {
        action: 'clean',
        mode: 'sanitize',
        html_content: `<div><${'script'}>alert(1)</${'script'}><p onclick="bad()">干净<b>正文</b></p></div>`,
      })
      opsDiagnosticOutput.value = JSON.stringify(res.data, null, 2)
    }
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '参数预设/SQL/HTML 工具操作失败')
  }
}

// --- Phase 20: Cowork-inspired APA / Doctor / OOXML / Browser Batch / Virtual Desktop / Digest Plugins ---
const coworkOutput = ref('')
const coworkOoxmlPath = ref('')
const coworkPluginId = ref('demo-plugin')
const coworkPluginSource = ref('')

async function handleCoworkAction(action: 'apa_inspect' | 'apa_scaffold' | 'apa_validate' | 'doctor' | 'redact' | 'ooxml' | 'batch_plan' | 'vd_strategy' | 'plugin_index' | 'plugin_install' | 'plugin_verify' | 'plugin_uninstall') {
  try {
    const sampleHar = {
      log: {
        entries: [
          {
            request: {
              method: 'POST',
              url: 'https://api.example.com/v1/orders/12345/sync?env=prod',
              headers: [{ name: 'Authorization', value: 'Bearer sample-secret-token' }],
              postData: { text: JSON.stringify({ order_no: 'ORD-001', priority: 1 }) },
            },
            response: { status: 200, content: { mimeType: 'application/json', text: '{"ok":true,"id":"12345"}' } },
          },
        ],
      },
    }
    if (action === 'apa_inspect') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/apa/inspect-har'), { har: sampleHar })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'apa_scaffold') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/apa/scaffold'), { har: sampleHar, flow_name: 'order_sync_apa' })
      coworkOutput.value = JSON.stringify({ flow_name: res.data?.flow_name, step_count: res.data?.step_count, manifest: res.data?.manifest }, null, 2)
    }
    else if (action === 'apa_validate') {
      const scRes = await axios.post(apiUrl('/scheduler/local-api/v1/apa/scaffold'), { har: sampleHar, flow_name: 'order_sync_apa' })
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/apa/validate'), { manifest: scRes.data?.manifest })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'doctor') {
      const res = await axios.get(apiUrl('/scheduler/local-api/v1/doctor/diagnose?scenario=current&since_minutes=30'))
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'redact') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/doctor/redact'), {
        text: 'Authorization: Bearer secret_token_1234567890 mobile=13812345678',
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'ooxml') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/ooxml/validate'), {
        file_path: coworkOoxmlPath.value.trim(),
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'batch_plan') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/browser/batch-plan'), {
        backend: 'builtin',
        steps: [
          { action: 'navigate', url: 'https://example.com' },
          { action: 'extract_text', selector: 'h1', save_as: 'heading' },
        ],
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'vd_strategy') {
      const res = await axios.get(apiUrl('/scheduler/local-api/v1/virtual-desktop/strategy?prefer_mode=auto'))
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'plugin_index') {
      const res = await axios.get(apiUrl('/scheduler/local-api/v1/plugins/digest-index'))
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'plugin_install') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/plugins/digest-install'), {
        plugin_id: coworkPluginId.value.trim(),
        source_path: coworkPluginSource.value.trim(),
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'plugin_verify') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/plugins/digest-verify'), {})
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else {
      const pid = encodeURIComponent(coworkPluginId.value.trim() || 'demo-plugin')
      const res = await axios.delete(apiUrl(`/scheduler/local-api/v1/plugins/digest/${pid}`))
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || 'Cowork 进阶工具调用失败')
  }
}

// --- Phase 21: Excel Audit / Email Safety / Humanizer-ZH / Analytics / Applets / Skill Stage-Promote ---
const phase21ExcelPath = ref('')
const phase21AppletId = ref('approval-board')
const phase21SkillWorkDir = ref('')

const visualFormTitle = ref('审批确认对话框')
const visualFormFields = ref<Array<{ name: string, label: string, type: string, required: boolean, placeholder: string, optionsText: string }>>([
  { name: 'order_no', label: '订单编号', type: 'text', required: true, placeholder: '请输入订单号', optionsText: '' },
  { name: 'action', label: '审批结果', type: 'select', required: true, placeholder: '', optionsText: '同意,驳回,转交' },
])
const visualFormPreviewHtml = ref('')

function addVisualFormField() {
  visualFormFields.value.push({
    name: `field_${visualFormFields.value.length + 1}`,
    label: `字段 ${visualFormFields.value.length + 1}`,
    type: 'text',
    required: false,
    placeholder: '',
    optionsText: '',
  })
}

function removeVisualFormField(idx: number) {
  visualFormFields.value.splice(idx, 1)
}

function moveVisualFormField(idx: number, delta: number) {
  const next = idx + delta
  if (next < 0 || next >= visualFormFields.value.length)
    return
  const [item] = visualFormFields.value.splice(idx, 1)
  visualFormFields.value.splice(next, 0, item)
}

async function compileVisualForm() {
  try {
    const schema = {
      title: visualFormTitle.value.trim() || '自定义表单',
      fields: visualFormFields.value.map(f => ({
        name: f.name.trim() || 'field',
        label: f.label.trim() || f.name,
        type: f.type,
        required: f.required,
        placeholder: f.placeholder,
        options: f.optionsText ? f.optionsText.split(/[,，]/).map(s => s.trim()).filter(Boolean) : undefined,
      })),
    }
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/form-designer/compile'), { schema, output_var: 'form_data' })
    visualFormPreviewHtml.value = String(res.data?.html_preview || '')
    coworkOutput.value = JSON.stringify(res.data, null, 2)
    message.success('表单已编译为 RPA 对话框节点并生成实时预览')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '表单编译失败')
  }
}

async function openAppletSandboxWindow() {
  const aid = phase21AppletId.value.trim() || 'approval-board'
  const elec = (window as any).electron?.ipcRenderer
  if (!elec) {
    message.warning('请在 Electron 桌面端内打开独立沙箱微应用窗口')
    return
  }
  try {
    const listRes = await axios.get(apiUrl('/scheduler/local-api/v1/applets/list'))
    let item = (listRes.data?.applets || []).find((a: any) => a.appletId === aid)
    if (!item) {
      const regRes = await axios.post(apiUrl('/scheduler/local-api/v1/applets/register'), {
        manifest: {
          appletId: aid,
          name: '审批数据看板',
          entry: 'index.html',
          resources: {
            items: { type: 'kv', access: ['read', 'write'] },
            records: { type: 'db', access: ['read', 'write'] },
          },
        },
      })
      item = regRes.data?.applet || regRes.data
    }
    const res = await elec.invoke('applet-window-open', {
      appletId: aid,
      title: `Astron Applet · ${item?.name || aid}`,
      entryPath: item?.entry_path || `${aid}/index.html`,
      rootDir: item?.app_dir,
      apiPrefix: apiUrl('/scheduler/local-api/v1'),
    })
    coworkOutput.value = JSON.stringify(res, null, 2)
    message.success(`已在沙箱窗口启动微应用: ${aid}`)
  }
  catch (e: any) {
    message.error(e?.message || '打开沙箱微应用失败')
  }
}

async function handlePhase21Action(action: 'excel_audit' | 'email_draft' | 'humanize' | 'analytics' | 'applet_list' | 'applet_register' | 'applet_kv' | 'applet_db' | 'applet_delete' | 'skill_promote') {
  try {
    if (action === 'excel_audit') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/excel/audit-formulas'), {
        action: 'audit',
        file_path: phase21ExcelPath.value.trim(),
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'email_draft') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/email/safe-draft'), {
        action: 'prepare',
        to_list: ['partner@external.com'],
        internal_domains: 'company.com',
        subject: '月度财务报表（见附件）',
        body: '请查收附件中的对账单。',
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'humanize') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/ai/humanize-zh'), {
        mode: 'humanize',
        text: '在当今数字化转型的时代，值得注意的是，RPA全方位赋能企业构建新生态。综上所述，它扮演着至关重要的角色。',
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'analytics') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/analytics/run'), {
        kind: 'funnel',
        steps: ['visit', 'signup', 'pay'],
        events: [
          { user_id: 'u1', step: 'visit' },
          { user_id: 'u1', step: 'signup' },
          { user_id: 'u1', step: 'pay' },
          { user_id: 'u2', step: 'visit' },
          { user_id: 'u2', step: 'signup' },
        ],
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'applet_list') {
      const res = await axios.get(apiUrl('/scheduler/local-api/v1/applets/list'))
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'applet_register') {
      const aid = phase21AppletId.value.trim() || 'approval-board'
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/applets/register'), {
        manifest: {
          appletId: aid,
          name: '审批数据看板',
          entry: 'index.html',
          resources: {
            items: { type: 'kv', access: ['read', 'write'] },
            records: { type: 'db', access: ['read', 'write'] },
          },
        },
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'applet_kv') {
      const aid = phase21AppletId.value.trim() || 'approval-board'
      await axios.post(apiUrl('/scheduler/local-api/v1/applets/kv'), { op: 'set', applet_id: aid, binding: 'items', key: 'theme', value: 'light' })
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/applets/kv'), { op: 'list', applet_id: aid, binding: 'items' })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'applet_db') {
      const aid = phase21AppletId.value.trim() || 'approval-board'
      await axios.post(apiUrl('/scheduler/local-api/v1/applets/db'), { op: 'insert', applet_id: aid, binding: 'records', doc: { status: 'approved', amount: 1280 } })
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/applets/db'), { op: 'query', applet_id: aid, binding: 'records' })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'applet_delete') {
      const aid = encodeURIComponent(phase21AppletId.value.trim() || 'approval-board')
      const res = await axios.delete(apiUrl(`/scheduler/local-api/v1/applets/${aid}`))
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/skills/stage-promote'), {
        working_dir: phase21SkillWorkDir.value.trim(),
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '质检 / 轻应用 / 分析工具调用失败')
  }
}

// --- Phase 22: Browser Human Takeover, PPTX Template & Report Exporter ---
const phase22SessionId = ref('builtin-1')
const phase22PptPath = ref('')
const phase22ReportOut = ref('')

async function handlePhase22Action(action: 'takeover_req' | 'takeover_resume' | 'takeover_list' | 'ppt_extract' | 'report_html') {
  try {
    if (action === 'takeover_req') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/browser/takeover/request'), {
        session_id: phase22SessionId.value.trim() || 'builtin-1',
        reason: '等待人工完成登录或二次确认',
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'takeover_resume') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/browser/takeover/resume'), {
        session_id: phase22SessionId.value.trim() || 'builtin-1',
        note: '人工操作已完成',
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'takeover_list') {
      const res = await axios.get(apiUrl('/scheduler/local-api/v1/browser/takeover/list'))
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'ppt_extract') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/ppt/template'), {
        action: 'extract',
        file_path: phase22PptPath.value.trim(),
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/report/export'), {
        format: 'html',
        title: 'AstronRPA 自动化运行交付报告',
        output_path: phase22ReportOut.value.trim(),
        kpis: [{ label: '成功执行', value: '100%', delta: '+12%' }],
        sections: [{ heading: '执行摘要', body: '全部流程节点已完成自动化处理与校验。' }],
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '接管 / PPT 模板 / 报告导出失败')
  }
}

// --- Phase 23: Keyring Diagnostics, Desktop Readiness, Native OCR, Excel Session, Memory/Review & WorkScope ---
const phase23OcrImage = ref('')
const phase23ScopeInput = ref('')

async function handlePhase23Action(
  action: 'keyring' | 'desktop_ready' | 'native_ocr' | 'excel_sessions' | 'memory_profile' | 'auto_review' | 'work_record' | 'scope_check',
) {
  try {
    if (action === 'keyring') {
      const res = await axios.get(apiUrl('/scheduler/local-api/v1/credentials/diagnose'))
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'desktop_ready') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/desktop/readiness'), { min_non_black_pct: 1.5 })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'native_ocr') {
      const img = phase23OcrImage.value.trim()
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/vision/native-ocr'), img ? { action: 'recognize', image_path: img } : { action: 'languages' })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'excel_sessions') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/excel/session'), { action: 'list' })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'memory_profile') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/agent/memory'), { action: 'profile' })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'auto_review') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/agent/auto-review'), { task_goal: '交付物完整性复盘', expected_artifacts: [], actual_artifacts: [] })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'work_record') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/agent/work-record'), { action: 'summary', days: 7 })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else {
      const val = phase23ScopeInput.value.trim()
      const isUrl = /^https?:\/\//i.test(val)
      const res = await axios.post(
        apiUrl('/scheduler/local-api/v1/governance/scope-check'),
        isUrl ? { kind: 'http', url: val } : { kind: 'path', target_path: val || '.' },
      )
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '底层引擎诊断与治理调用失败')
  }
}

// --- Phase 24: Local Knowledge Base Citations, Turn Ledger, File Watch Trigger, Screen Condition & Keep-Alive ---
const phase24KbQuery = ref('')
const phase24WatchDir = ref('')
const phase24ScreenImg = ref('')
const phase25PdfPath = ref('')

async function handlePhase24Action(action: 'kb_search' | 'kb_list' | 'turns_list' | 'file_poll' | 'screen_cond' | 'keepalive_on' | 'keepalive_off' | 'lock_state' | 'pdf_audit') {
  try {
    if (action === 'pdf_audit') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/pdf/redact'), {
        action: 'audit',
        pdf_path: phase25PdfPath.value.trim(),
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'kb_search') {
      const q = phase24KbQuery.value.trim()
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/knowledge/ops'), q ? { action: 'search', query: q } : { action: 'list' })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'kb_list') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/knowledge/ops'), { action: 'list' })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'turns_list') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/agent/turns'), { action: 'list' })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'file_poll') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/triggers/files/poll'), {
        watch_dir: phase24WatchDir.value.trim() || '.',
        emit_initial: true,
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'screen_cond') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/vision/screen-condition'), {
        action: 'check',
        image_path: phase24ScreenImg.value.trim(),
        condition_type: 'non_black',
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else {
      const kaAct = action === 'keepalive_on' ? 'enable' : action === 'keepalive_off' ? 'disable' : 'lock_state'
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/system/keepalive'), { action: kaAct })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '知识库 / 轮次账本 / 视觉与防息屏调用失败')
  }
}

// --- Phase 26: Financial Trading Calendar, SM2 Crypto, IME Switcher, Error Translator & OSD Banner ---
const phase26TradeDate = ref('2026-02-14')
const phase26ErrText = ref('')

async function handlePhase26Action(action: 'trade_check' | 'sm2_keygen' | 'ime_current' | 'translate_err' | 'banner_get' | 'ent_web_locks' | 'daemon_status' | 'daemon_tick') {
  try {
    if (action === 'daemon_status') {
      const res = await axios.get(apiUrl('/scheduler/local-api/v1/daemon/scheduler/status'))
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'daemon_tick') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/daemon/scheduler/tick'), {})
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'ent_web_locks') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/browser/enterprise-web'), {
        action: 'tab_lock',
        lock_action: 'status',
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'trade_check') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/finance/trading-calendar'), {
        action: 'is_trading_day',
        date_value: phase26TradeDate.value.trim(),
        market: 'CN_A',
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'sm2_keygen') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/crypto/sm2'), { action: 'keygen' })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'ime_current') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/input/ime'), { action: 'current' })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else if (action === 'translate_err') {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/diagnostics/translate-error'), {
        error_text: phase26ErrText.value.trim() || 'PermissionError: [WinError 5] Access is denied',
      })
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
    else {
      const res = await axios.post(apiUrl('/scheduler/local-api/v1/runtime/status-banner'), { action: 'get' })
      try {
        await (window as any).electron?.ipcRenderer?.invoke('osd-banner-update', res.data, apiUrl('/scheduler/local-api/v1'))
      }
      catch {}
      coworkOutput.value = JSON.stringify(res.data, null, 2)
    }
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '金融交易日/国密/输入法/异常翻译调用失败')
  }
}

async function handleBrowserUseSnapshot() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/browser/use/snapshot'), { max_elements: 100 })
    browserSnapshotOutput.value = JSON.stringify(res.data, null, 2)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '获取无障碍快照失败')
  }
}

async function handleMobileTapNode(node: any) {
  if (!selectedSerial.value || !node?.center)
    return
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/mobile/control'), {
      serial: selectedSerial.value,
      action: 'tap',
      x: node.center.x,
      y: node.center.y,
    })
    message.success(`已发送点击 (${node.center.x}, ${node.center.y})`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '手机触控发送失败')
  }
}

// --- Tab 5: Browser & Mobile ---
async function loadBrowserAndMobile() {
  try {
    const [bRes, mRes] = await Promise.all([
      axios.get(apiUrl('/scheduler/local-api/v1/browser/builtin-status')),
      axios.get(apiUrl('/scheduler/local-api/v1/mobile/devices')),
    ])
    browserInfo.value = bRes.data || null
    mobileDevices.value = mRes.data?.devices || []
    if (!selectedSerial.value && mobileDevices.value.length > 0) {
      selectedSerial.value = mobileDevices.value[0].serial || mobileDevices.value[0]
    }
  }
  catch {
    // ignore
  }
}

async function inspectMobileScreen() {
  if (!selectedSerial.value) {
    message.warning('请先连接 Android 设备并开启 USB 调试')
    return
  }
  loading.value = true
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/mobile/inspect'), {
      serial: selectedSerial.value,
    })
    mobileScreenB64.value = res.data?.screenshot_b64 || ''
    mobileNodes.value = res.data?.nodes || []
    pickedNode.value = null
    message.success(`已捕获手机画面与 ${mobileNodes.value.length} 个可交互控件`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '采集手机界面失败')
  }
  finally {
    loading.value = false
  }
}

// --- Tab 6: Recycle Bin ---
async function loadRecycleBin() {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/offline/projects/recycle/list'), {})
    recycledProjects.value = res.data?.data || []
  }
  catch {
    recycledProjects.value = []
  }
}

async function restoreProject(robotId: string) {
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/offline/projects/recycle/restore'), { robotId })
    message.success('已从回收站恢复工程')
    await loadRecycleBin()
  }
  catch {
    message.error('恢复失败')
  }
}

async function loadClusterAndTemplates() {
  try {
    const [wRes, jRes, tRes] = await Promise.allSettled([
      axios.get(apiUrl('/scheduler/local-api/v1/cluster/workers')),
      axios.get(apiUrl('/scheduler/local-api/v1/cluster/jobs')),
      axios.get(apiUrl(`/scheduler/local-api/v1/templates/list?category=${encodeURIComponent(templateCategory.value)}`)),
    ])
    if (wRes.status === 'fulfilled')
      clusterWorkers.value = wRes.value.data?.workers || []
    if (jRes.status === 'fulfilled')
      clusterJobs.value = jRes.value.data?.jobs || []
    if (tRes.status === 'fulfilled')
      scenarioTemplates.value = tRes.value.data?.templates || []
  }
  catch {
    // ignore
  }
}

async function registerWorker() {
  if (!newWorkerUrl.value.trim())
    return
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/cluster/workers/register'), {
      name: newWorkerName.value.trim() || '执行机',
      base_url: newWorkerUrl.value.trim(),
      tags: newWorkerTag.value.trim() ? [newWorkerTag.value.trim()] : [],
    })
    newWorkerName.value = ''
    message.success('局域网执行机已注册')
    await loadClusterAndTemplates()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '注册执行机失败')
  }
}

async function pingWorker(wid: string) {
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/cluster/workers/heartbeat'), { worker_id: wid })
    await loadClusterAndTemplates()
  }
  catch {
    // ignore
  }
}

async function removeWorker(wid: string) {
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/cluster/workers/remove'), { worker_id: wid })
    await loadClusterAndTemplates()
  }
  catch {
    // ignore
  }
}

async function dispatchToLan() {
  const pid = currentPid() || 'demo_flow'
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/cluster/dispatch'), {
      flow_id: pid,
      target_tag: newWorkerTag.value.trim(),
      dry_run: true,
    })
    message.success(`已派发至 ${res.data?.job?.worker_name || '执行机'}`)
    await loadClusterAndTemplates()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '派发失败')
  }
}

async function instantiateTemplate(tplId: string) {
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/templates/instantiate'), {
      template_id: tplId,
      params: {},
    })
    templateOutput.value = JSON.stringify(res.data, null, 2)
    message.success(`已实例化模板：${res.data?.name}`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '实例化失败')
  }
}

watch(open, (v) => {
  if (v) {
    loadWebhooksAndPip()
    loadVaultAndSkills()
    loadHistoryAndOps()
    loadBrowserAndMobile()
    loadRecycleBin()
    loadClusterAndTemplates()
  }
})
</script>

<template>
  <a-modal
    v-model:open="open"
    title="星辰 RPA 高级工具箱"
    width="920px"
    :footer="null"
  >
    <a-tabs v-model:active-key="activeTab" size="small">
      <a-tab-pane key="copilot" tab="AI 魔法指令 & 体检">
        <div class="flex flex-col gap-3">
          <div class="flex gap-2">
            <a-input
              v-model:value="magicDesc"
              placeholder="用自然语言描述数据处理逻辑，例如：按手机号去重并格式化日期为 YYYY-MM-DD"
              @press-enter="handleGenerateMagic"
            />
            <a-button type="primary" :loading="loading" @click="handleGenerateMagic">
              生成魔法指令
            </a-button>
          </div>
          <div v-if="magicCode" class="flex flex-col gap-1">
            <div class="flex items-center justify-between text-xs">
              <span>AST 安全校验：{{ magicSafe ? '✅ 安全通过' : '⚠️ 检测到受限调用' }}</span>
              <a-button size="small" type="link" @click="copyText(magicCode, '魔法指令代码')">
                复制代码
              </a-button>
            </div>
            <a-textarea v-model:value="magicCode" :rows="6" class="font-mono text-xs" />
          </div>
          <a-divider class="my-2" />
          <div class="flex items-center justify-between">
            <span class="text-xs font-medium">一键流程质量与安全体检（FlowChecker / AppReview + Flow Schema）</span>
            <div class="flex gap-1">
              <a-button size="small" @click="handleCopilotExplain">
                流程解释 /explain
              </a-button>
              <a-button size="small" :loading="loading" @click="handleRunFlowReview">
                运行体检
              </a-button>
            </div>
          </div>
          <div class="flex gap-1.5">
            <a-input v-model:value="copilotSpecReq" size="small" placeholder="输入业务需求拆解为 RPA 规格书（/spec），例如：每日抓取千牛订单写入数据表并发邮件" />
            <a-button size="small" type="primary" @click="handleCopilotSpec">
              需求梳理 /spec
            </a-button>
          </div>
          <a-textarea v-if="copilotSpecOutput" :value="copilotSpecOutput" :rows="5" readonly class="font-mono text-xs" />
          <div class="p-2 border rounded flex flex-col gap-1.5 text-xs">
            <div class="font-medium">
              全局指令检索 · 引用追踪 · 孤儿资源体检
            </div>
            <div class="flex gap-1.5">
              <a-input v-model:value="flowSearchQuery" size="small" placeholder="全局检索指令/参数关键词" />
              <a-button size="small" @click="handleFlowGovernance('search')">
                全局搜索
              </a-button>
              <a-input v-model:value="flowRefSymbol" size="small" placeholder="变量/元素名" />
              <a-button size="small" @click="handleFlowGovernance('references')">
                查引用
              </a-button>
              <a-button size="small" @click="handleFlowGovernance('orphans')">
                查孤儿资源
              </a-button>
            </div>
            <div class="flex gap-1.5 pt-1 border-t">
              <a-input v-model:value="kbDocContent" size="small" placeholder="本地离线 RAG 知识文本入库" />
              <a-button size="small" @click="handleLocalKbAction(true)">
                切片入库
              </a-button>
              <a-input v-model:value="kbQuery" size="small" placeholder="RAG 检索提问" />
              <a-button size="small" type="primary" @click="handleLocalKbAction(false)">
                本地检索
              </a-button>
            </div>
          </div>
          <a-textarea v-if="reviewReport" :value="reviewReport" :rows="6" readonly class="font-mono text-xs" />
          <a-textarea v-if="flowSchemaJson" :value="flowSchemaJson" :rows="3" readonly class="font-mono text-xs" />

          <a-divider class="my-1" />
          <div class="p-2 border rounded flex flex-col gap-1.5 text-xs">
            <div class="font-medium">
              AI 自定义指令热注册 / 分级权限审批 / 元素指纹自愈（已注册 {{ customInstructions.length }} 条）
            </div>
            <div class="grid grid-cols-3 gap-1.5">
              <a-input v-model:value="customInstrName" size="small" placeholder="函数名 snake_case" />
              <a-input v-model:value="customInstrTitle" size="small" placeholder="中文指令标题" />
              <a-button size="small" type="primary" @click="handleCreateCustomInstruction">
                生成并热注册指令
              </a-button>
            </div>
            <a-input v-model:value="customInstrBody" size="small" placeholder="Python 函数体（经 AST 安全审计）" />
            <div class="flex gap-1.5">
              <a-button size="small" @click="handleDemoPermissionAndCompact">
                权限审批 & 对话压缩演练
              </a-button>
              <a-button size="small" @click="handleTestElementHeal">
                测试元素指纹自愈
              </a-button>
              <template v-if="pendingPerm?.permission_id">
                <a-button size="small" type="primary" @click="handleDecidePermission('allow_session')">
                  本会话放行
                </a-button>
                <a-button size="small" danger @click="handleDecidePermission('deny')">
                  拒绝
                </a-button>
              </template>
            </div>
            <a-textarea v-if="phase7Output" :value="phase7Output" :rows="3" readonly class="font-mono text-xs" />
            <div class="flex gap-1.5 pt-1 border-t">
              <a-input v-model:value="llmTestBaseUrl" size="small" placeholder="模型 Base URL" />
              <a-input v-model:value="tokenSampleText" size="small" placeholder="Token 预估文本" />
              <a-button size="small" @click="handleModelTestAndTokens">
                测速 & 计 Token
              </a-button>
            </div>
            <div class="flex gap-1.5">
              <a-input v-model:value="newSessionTitle" size="small" placeholder="新建 AI 会话名称" />
              <a-button size="small" @click="handleCreateAiSession">
                新建会话
              </a-button>
            </div>
            <div v-if="aiSessions.length" class="flex flex-col gap-0.5" style="max-height: 70px; overflow: auto">
              <div v-for="s in aiSessions" :key="s.session_id" class="flex items-center justify-between border-b">
                <span>{{ s.title }} ({{ s.session_id }})</span>
                <div class="flex gap-1">
                  <a-button size="small" type="link" @click="handleRenameAiSession(s.session_id, s.title)">
                    归档改名
                  </a-button>
                  <a-button size="small" type="link" danger @click="handleDeleteAiSession(s.session_id)">
                    删除
                  </a-button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </a-tab-pane>

      <a-tab-pane key="trigger_pip" tab="触发器 & 画中画">
        <div class="flex flex-col gap-3 text-xs">
          <div class="flex items-center justify-between p-2 border rounded">
            <div>
              <div class="font-medium">
                Windows 画中画后台运行（Child Session PiP，不抢主桌面键鼠）
              </div>
              <div class="text-gray-500">
                宿主状态：{{ pipStatus?.host_ready ? `✅ 已就绪 (${pipStatus.host_path})` : '⚠️ 未检测到 Windows PiP 宿主' }}
              </div>
            </div>
            <a-button type="primary" size="small" @click="runInPip">
              画中画运行当前流程
            </a-button>
          </div>

          <div class="p-2 border rounded flex flex-col gap-2">
            <div class="font-medium">
              IM 免公网长连接机器人（企微智能机器人 / 钉钉 Stream / 飞书长连接）
            </div>
            <div class="grid grid-cols-5 gap-1.5">
              <a-select v-model:value="newBotPlatform" size="small">
                <a-select-option value="wecom">
                  企业微信
                </a-select-option>
                <a-select-option value="dingtalk">
                  钉钉 Stream
                </a-select-option>
                <a-select-option value="feishu">
                  飞书长连接
                </a-select-option>
              </a-select>
              <a-input v-model:value="newBotName" size="small" placeholder="机器人名称" />
              <a-input v-model:value="newBotAppId" size="small" placeholder="Bot ID / App ID" />
              <a-input-password v-model:value="newBotSecret" size="small" placeholder="Secret" />
              <div class="flex gap-1">
                <a-input v-model:value="newBotPrefix" size="small" placeholder="前缀 /run" />
                <a-button size="small" type="primary" @click="createImBot">
                  添加
                </a-button>
              </div>
            </div>
            <div v-if="imBots.length" class="border-t pt-1.5 flex flex-col gap-1" style="max-height: 110px; overflow: auto">
              <div v-for="b in imBots" :key="b.bot_trigger_id" class="flex items-center justify-between py-0.5 border-b">
                <span>
                  [{{ b.platform }}] <b>{{ b.name }}</b> ({{ b.flow_id }}) · 前缀 <code>{{ b.keyword_prefix || '任意' }}</code> · 状态: {{ b.status }}
                </span>
                <div class="flex gap-1">
                  <a-button size="small" type="link" @click="testImBot(b)">
                    测试
                  </a-button>
                  <a-button size="small" type="link" @click="toggleImBot(b)">
                    {{ b.status === 'running' ? '停止' : '启动' }}
                  </a-button>
                  <a-button size="small" type="link" danger @click="deleteImBot(b.bot_trigger_id)">
                    删除
                  </a-button>
                </div>
              </div>
            </div>
          </div>

          <div class="grid grid-cols-2 gap-2">
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                目录文件监控触发器
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="newFileWatchDir" size="small" placeholder="监听目录路径" />
                <a-input v-model:value="newFilePattern" size="small" style="width: 90px" placeholder="*.xlsx" />
                <a-button size="small" type="primary" @click="createFileTrigger">
                  添加
                </a-button>
                <a-button size="small" @click="pollFileTriggers">
                  立即扫描
                </a-button>
              </div>
            </div>
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                邮件到达规则触发器
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="newEmailSender" size="small" placeholder="发件人包含" />
                <a-input v-model:value="newEmailSubject" size="small" placeholder="主题包含" />
                <a-button size="small" type="primary" @click="createEmailTrigger">
                  添加
                </a-button>
                <a-button size="small" @click="evaluateEmailSample">
                  试算
                </a-button>
              </div>
            </div>
          </div>

          <div v-if="eventTriggers.length" class="border rounded p-2" style="max-height: 90px; overflow: auto">
            <div v-for="t in eventTriggers" :key="t.trigger_id" class="flex items-center justify-between py-0.5 border-b">
              <span>[{{ t.type }}] {{ t.name }} ({{ t.flow_id }})</span>
              <a-button size="small" type="link" danger @click="deleteEventTrigger(t.trigger_id)">
                删除
              </a-button>
            </div>
          </div>

          <div class="p-2 border rounded flex flex-col gap-1.5">
            <div class="font-medium">
              全局快捷键触发器（任意界面按组合键一键启动流程）
            </div>
            <div class="flex gap-1.5">
              <a-input v-model:value="newHotkeyCombo" size="small" style="width: 160px" placeholder="Ctrl+Shift+F9" />
              <a-input v-model:value="newHotkeyName" size="small" placeholder="快捷键备注名" />
              <a-button size="small" type="primary" @click="bindGlobalHotkey">
                绑定当前流程
              </a-button>
            </div>
            <div v-if="hotkeys.length" class="border-t pt-1" style="max-height: 80px; overflow: auto">
              <div v-for="hk in hotkeys" :key="hk.hotkey" class="flex items-center justify-between py-0.5 border-b">
                <span><code>{{ hk.hotkey }}</code> → <b>{{ hk.name }}</b> ({{ hk.flow_id }})</span>
                <div class="flex gap-1">
                  <a-button size="small" type="link" @click="testGlobalHotkey(hk.hotkey)">
                    测试
                  </a-button>
                  <a-button size="small" type="link" danger @click="deleteGlobalHotkey(hk.hotkey)">
                    解绑
                  </a-button>
                </div>
              </div>
            </div>
          </div>

          <div class="flex gap-2">
            <a-input v-model:value="newWebhookName" size="small" placeholder="输入 Webhook 触发器名称" />
            <a-button size="small" type="primary" @click="createWebhook">
              创建 Webhook
            </a-button>
          </div>
          <div class="border rounded p-2" style="max-height: 130px; overflow: auto">
            <div v-if="!webhooks.length" class="text-gray-400">
              暂无 Webhook 触发器（审计日志：{{ webhookAudits.length }} 条）
            </div>
            <div v-for="wh in webhooks" :key="wh.trigger_id" class="flex items-center justify-between py-1 border-b">
              <div>
                <div class="font-medium">
                  {{ wh.name }} ({{ wh.flow_id }})
                </div>
                <div class="text-gray-500">
                  /scheduler/local-api/v1/webhooks/trigger/{{ wh.trigger_id }}
                </div>
              </div>
              <div class="flex gap-1">
                <a-button size="small" type="link" @click="copyText(wh.secret || '', 'Webhook 密钥')">
                  复制密钥
                </a-button>
                <a-button size="small" type="link" danger @click="deleteWebhook(wh.trigger_id)">
                  删除
                </a-button>
              </div>
            </div>
          </div>
        </div>
      </a-tab-pane>

      <a-tab-pane key="vault_skills" tab="凭据库 & 技能包">
        <div class="flex flex-col gap-3 text-xs">
          <div class="p-2 border rounded flex flex-col gap-2">
            <div class="font-medium">
              iPaaS 加密凭据/连接器安全库（数据库、邮箱、API 密钥集中托管）
            </div>
            <div class="grid grid-cols-4 gap-1.5">
              <a-input v-model:value="newConnId" size="small" placeholder="凭据 ID (如 erp_db)" />
              <a-input v-model:value="newConnProvider" size="small" placeholder="类型 (database/feishu/s3)" />
              <a-input v-model:value="newConnName" size="small" placeholder="显示名称" />
              <a-button size="small" type="primary" @click="upsertConnector">
                保存凭据
              </a-button>
            </div>
            <a-input v-model:value="newConnConfig" size="small" placeholder="配置 JSON，例如 {&quot;host&quot;:&quot;127.0.0.1&quot;,&quot;token&quot;:&quot;***&quot;}" />
            <div class="border-t pt-1" style="max-height: 120px; overflow: auto">
              <div v-if="!connectors.length" class="text-gray-400">
                暂无已保存凭据
              </div>
              <div v-for="c in connectors" :key="c.connector_id" class="flex items-center justify-between py-0.5 border-b">
                <span>[{{ c.provider }}] <b>{{ c.name }}</b> ({{ c.connector_id }})</span>
                <a-button size="small" type="link" danger @click="deleteConnector(c.connector_id)">
                  删除
                </a-button>
              </div>
            </div>
          </div>

          <div class="p-2 border rounded flex flex-col gap-2">
            <div class="font-medium">
              企业多环境全局资产中心（dev / staging / prod · 支持 AES-256-GCM 密文）
            </div>
            <div class="grid grid-cols-5 gap-1.5">
              <a-select v-model:value="newAssetEnv" size="small">
                <a-select-option value="prod">
                  prod
                </a-select-option>
                <a-select-option value="staging">
                  staging
                </a-select-option>
                <a-select-option value="dev">
                  dev
                </a-select-option>
                <a-select-option value="default">
                  default
                </a-select-option>
              </a-select>
              <a-input v-model:value="newAssetName" size="small" placeholder="资产键名" />
              <a-select v-model:value="newAssetType" size="small">
                <a-select-option value="str">
                  str
                </a-select-option>
                <a-select-option value="int">
                  int
                </a-select-option>
                <a-select-option value="float">
                  float
                </a-select-option>
                <a-select-option value="bool">
                  bool
                </a-select-option>
                <a-select-option value="json">
                  json
                </a-select-option>
                <a-select-option value="secret">
                  secret
                </a-select-option>
              </a-select>
              <a-input v-model:value="newAssetValue" size="small" placeholder="资产值" />
              <a-button size="small" type="primary" @click="saveGlobalAsset">
                保存资产
              </a-button>
            </div>
            <div class="border-t pt-1" style="max-height: 110px; overflow: auto">
              <div v-if="!globalAssets.length" class="text-gray-400">
                暂无全局资产
              </div>
              <div v-for="a in globalAssets" :key="`${a.env}_${a.name}`" class="flex items-center justify-between py-0.5 border-b">
                <span>[{{ a.env }}/{{ a.value_type }}] <b>{{ a.name }}</b> = {{ a.value }}</span>
                <div class="flex gap-1">
                  <a-button size="small" type="link" @click="inspectGlobalAsset(a.name, a.env)">
                    读取
                  </a-button>
                  <a-button size="small" type="link" danger @click="deleteGlobalAsset(a.name, a.env)">
                    删除
                  </a-button>
                </div>
              </div>
            </div>
          </div>

          <div class="p-2 border rounded flex flex-col gap-2">
            <div class="flex items-center justify-between">
              <span class="font-medium">Agent 技能包管理（SKILL.md 标准，已安装 {{ skills.length }} 个）</span>
              <a-button size="small" @click="exportBuiltinSkills">
                导出内置技能包
              </a-button>
            </div>
            <div class="flex gap-1.5">
              <a-input v-model:value="skillDirInput" size="small" placeholder="输入本地 SKILL.md 所在目录路径" />
              <a-button size="small" @click="validateOrImportSkill(false)">
                校验
              </a-button>
              <a-button size="small" type="primary" @click="validateOrImportSkill(true)">
                导入
              </a-button>
            </div>
            <a-textarea v-if="skillCheckOutput" :value="skillCheckOutput" :rows="4" readonly class="font-mono text-xs" />
          </div>
        </div>
      </a-tab-pane>

      <a-tab-pane key="ops_history" tab="运行历史 & 运维">
        <div class="flex flex-col gap-3 text-xs">
          <div class="p-2 border rounded flex flex-col gap-1.5">
            <div class="flex items-center justify-between">
              <span class="font-medium">本地执行历史（最近 {{ execHistory.length }} 条）</span>
              <a-button size="small" @click="loadHistoryAndOps">
                刷新
              </a-button>
            </div>
            <div style="max-height: 110px; overflow: auto">
              <div v-if="!execHistory.length" class="text-gray-400">
                暂无执行历史记录
              </div>
              <div v-for="ex in execHistory" :key="ex.execution_id" class="flex items-center justify-between py-0.5 border-b">
                <span>{{ ex.flow_id }} · {{ ex.execution_id }} · 状态: {{ ex.state || ex.status }}</span>
                <a-button size="small" type="link" @click="checkExecStatus(ex.execution_id)">
                  查详情
                </a-button>
              </div>
            </div>
            <div class="flex gap-1.5 pt-1 border-t">
              <a-input v-model:value="hitlExecId" size="small" style="width: 190px" placeholder="HITL 挂起 Execution ID" />
              <a-input v-model:value="hitlPayloadJson" size="small" placeholder="表单 JSON {&quot;approved&quot;:true}" />
              <a-button size="small" type="primary" @click="submitHitlForm">
                提交人工审批
              </a-button>
            </div>
          </div>

          <div class="p-2 border rounded flex flex-col gap-1.5">
            <div class="font-medium">
              UV 运行时与外部 AI IDE（Claude / Cursor / OpenCode）MCP 接入配置
              <span class="text-gray-500 ml-2">uv: {{ uvStatus?.uv_available ? '✅ 可用' : '内置 Python' }}</span>
            </div>
            <div class="flex gap-1.5">
              <a-input v-model:value="mcpPkgName" size="small" placeholder="包名 astronverse-local-mcp" />
              <a-button size="small" type="primary" @click="buildUvMcpCommand">
                生成 MCP 启动命令
              </a-button>
              <a-button size="small" @click="exportTaskCapture">
                导出步骤采集文档
              </a-button>
            </div>
            <a-textarea v-if="mcpCmdOutput" :value="mcpCmdOutput" :rows="3" readonly class="font-mono text-xs" />
            <a-textarea v-if="captureOutput" :value="captureOutput" :rows="2" readonly class="font-mono text-xs" />
          </div>

          <div class="grid grid-cols-2 gap-2">
            <div class="p-2 border rounded flex flex-col gap-1">
              <div class="font-medium">
                检查独立版热更新
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="updateManifestUrl" size="small" placeholder="Manifest JSON URL" />
                <a-button size="small" @click="checkHotUpdate">
                  检查
                </a-button>
              </div>
              <pre v-if="updateResult" class="text-xs m-0 max-h-16 overflow-auto">{{ updateResult }}</pre>
            </div>
            <div class="p-2 border rounded flex flex-col gap-1">
              <div class="font-medium">
                沙箱文件 / 运行库清理
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="deleteFilePath" size="small" placeholder="上传文件名" />
                <a-button size="small" danger @click="handleDeleteUploadedFile">
                  删文件
                </a-button>
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="deleteFlowId" size="small" placeholder="Runner Flow ID" />
                <a-button size="small" danger @click="handleDeleteRunnerFlow">
                  删流程
                </a-button>
              </div>
            </div>
          </div>

          <div class="p-2 border rounded flex flex-col gap-1.5">
            <div class="font-medium">
              运行时闭环诊断（结果断言 / 产物摘要 / 安全装包 / 日志读取）
            </div>
            <div class="grid grid-cols-3 gap-1.5">
              <div class="flex gap-1">
                <a-input v-model:value="opsArtifactPath" size="small" placeholder="产物路径 (.xlsx/.csv/.json)" />
                <a-button size="small" @click="handleInspectArtifact">
                  摘要
                </a-button>
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="opsPkgSpec" size="small" placeholder="包名 (如 pandas>=2.0)" />
                <a-button size="small" @click="handleSafeInstallPackage">
                  安全装包
                </a-button>
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="opsLogExecId" size="small" placeholder="Execution ID (可留空)" />
                <a-button size="small" @click="handleReadExecutionLogs">
                  读日志
                </a-button>
              </div>
            </div>
            <div class="flex gap-1">
              <a-input v-model:value="opsVerifyJson" size="small" placeholder="断言 JSON" />
              <a-button size="small" type="primary" @click="handleVerifyRuntime">
                运行断言校验
              </a-button>
            </div>
            <a-textarea v-if="opsDiagnosticOutput" :value="opsDiagnosticOutput" :rows="4" readonly class="font-mono text-xs" />
          </div>

          <div class="grid grid-cols-2 gap-2">
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                开机自启与断电重启自恢复
                <span class="text-gray-500 ml-1">({{ autorunStatus?.enabled ? '✅ 已开启' : '未开启' }})</span>
              </div>
              <a-input v-model:value="autorunBootFlows" size="small" placeholder="开机自启流程 ID 列表（逗号分隔）" />
              <div class="flex gap-1">
                <a-button size="small" type="primary" @click="handleSaveAutoRun(true)">
                  开启自启
                </a-button>
                <a-button size="small" @click="handleSaveAutoRun(false)">
                  关闭自启
                </a-button>
              </div>
            </div>
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                工程依赖增量缓存与镜像校验
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="depsProjectDir" size="small" placeholder="工程目录路径" />
                <a-button size="small" @click="handleAnalyzeProjectDeps">
                  增量扫描
                </a-button>
              </div>
              <div class="flex gap-1">
                <a-select v-model:value="depsMirror" size="small" style="width: 110px">
                  <a-select-option value="tsinghua">
                    清华源
                  </a-select-option>
                  <a-select-option value="aliyun">
                    阿里源
                  </a-select-option>
                  <a-select-option value="tencent">
                    腾讯源
                  </a-select-option>
                  <a-select-option value="official">
                    PyPI官方
                  </a-select-option>
                </a-select>
                <a-button size="small" type="primary" @click="handleValidateRequirements">
                  校验 requirements
                </a-button>
              </div>
            </div>
          </div>

          <div class="p-2 border rounded flex flex-col gap-1.5">
            <div class="font-medium">
              内置轻量数据表预览/调试器（CSV / JSON / Excel）
            </div>
            <div class="flex gap-1">
              <a-input v-model:value="dtFilePath" size="small" placeholder="本地表格文件路径 (.csv / .json / .xlsx)" />
              <a-button size="small" type="primary" @click="handlePreviewOrEditTable(false)">
                加载预览
              </a-button>
            </div>
            <div v-if="dtPreviewData" class="flex flex-col gap-1">
              <div class="flex gap-1 items-center">
                <span>行:</span><a-input-number v-model:value="dtEditRow" size="small" :min="0" style="width: 60px" />
                <span>列:</span><a-input-number v-model:value="dtEditCol" size="small" :min="0" style="width: 60px" />
                <a-input v-model:value="dtEditVal" size="small" placeholder="新单元格值" />
                <a-button size="small" @click="handlePreviewOrEditTable(true)">
                  修改并保存
                </a-button>
              </div>
              <div class="text-gray-500">
                表头：{{ (dtPreviewData.headers || []).join(' | ') }}（共 {{ dtPreviewData.total_rows }} 行）
              </div>
            </div>
          </div>

          <div class="grid grid-cols-2 gap-2">
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                并发独占资源互斥锁（活跃锁 {{ activeLocks.length }} 个）
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="lockKeyInput" size="small" placeholder="资源键 (如 excel_report)" />
                <a-input v-model:value="lockOwnerInput" size="small" style="width: 90px" placeholder="持有者" />
                <a-button size="small" type="primary" @click="handleLockAction(true)">
                  加锁
                </a-button>
                <a-button size="small" @click="handleLockAction(false)">
                  解锁
                </a-button>
              </div>
            </div>
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                错过必跑补跑 / 子流程调用 & 思考流
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="mustRunSchedId" size="small" placeholder="计划 ID" />
                <a-button size="small" @click="handleMustRunCatchup">
                  补跑巡检
                </a-button>
                <a-input v-model:value="subflowTargetId" size="small" placeholder="子流程 ID" />
                <a-button size="small" type="primary" @click="handleSubWorkflowAndThinking">
                  子流程/思考流
                </a-button>
              </div>
            </div>
          </div>

          <div class="p-2 border rounded flex flex-col gap-1.5">
            <div class="font-medium">
              工作区自动保存 / 防遮挡偏好 & 事务性资源快照
            </div>
            <div class="flex items-center gap-2 flex-wrap">
              <a-checkbox v-model:checked="wsSettings.auto_save_enabled">
                自动保存
              </a-checkbox>
              <a-input-number v-model:value="wsSettings.auto_save_interval_sec" size="small" :min="10" :max="3600" style="width: 72px" />
              <span>秒</span>
              <a-checkbox v-model:checked="wsSettings.debug_minimize_window">
                调试自动最小化主窗
              </a-checkbox>
              <a-button size="small" type="primary" @click="handleSaveWorkspaceSettings">
                保存偏好
              </a-button>
              <a-button size="small" @click="handleResourceTxDemo(false)">
                事务提交演练
              </a-button>
              <a-button size="small" @click="handleResourceTxDemo(true)">
                事务回滚演练
              </a-button>
            </div>
          </div>

          <div class="grid grid-cols-2 gap-2">
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                企业任务工作队列（Work Queue · {{ workQueues.length }} 个队列）
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="newQueueName" size="small" style="width: 120px" placeholder="队列名" />
                <a-input v-model:value="newQueuePayload" size="small" placeholder="任务 JSON" />
              </div>
              <div class="flex gap-1">
                <a-button size="small" type="primary" @click="handleQueueAction('enqueue')">
                  入队
                </a-button>
                <a-button size="small" @click="handleQueueAction('dequeue')">
                  出队消费
                </a-button>
                <a-button size="small" @click="handleQueueAction('reenqueue')">
                  死信重入队
                </a-button>
              </div>
            </div>
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                7×24 健康遥测（RSS {{ healthTelemetry?.process_rss_mb ?? '-' }} MB / 磁盘 {{ healthTelemetry?.disk_free_gb ?? '-' }} GB）
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="logSearchQuery" size="small" placeholder="全局检索日志关键词" />
                <a-button size="small" @click="handleSearchLogs">
                  搜日志
                </a-button>
              </div>
              <div class="flex gap-1">
                <a-button size="small" @click="handleExportPddDocx">
                  导出 Word PDD
                </a-button>
                <a-button size="small" @click="handleExportCrashBundle">
                  生成崩溃诊断包
                </a-button>
              </div>
            </div>
          </div>

          <div class="grid grid-cols-2 gap-2">
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                自定义 URL 协议深链（astronrpa:// HMAC 验签）
              </div>
              <a-input v-model:value="deepLinkUrl" size="small" placeholder="astronrpa://run?flow_id=..." />
              <div class="flex gap-1">
                <a-button size="small" type="primary" @click="handleSignDeepLink">
                  生成签名深链
                </a-button>
                <a-button size="small" @click="handleVerifyDeepLink">
                  安全门验签
                </a-button>
              </div>
            </div>
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                报错前环形缓冲录像回放（导出动画 GIF）
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="videoExecId" size="small" placeholder="Execution ID" />
                <a-button size="small" @click="handleVideoReplayAction(false)">
                  记一帧
                </a-button>
                <a-button size="small" type="primary" @click="handleVideoReplayAction(true)">
                  导出回放 GIF
                </a-button>
              </div>
            </div>
          </div>

          <div class="grid grid-cols-2 gap-2">
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                内置多 Sheet 数据表格（DataBook · {{ databookSheets.length }} 张表）
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="newSheetName" size="small" style="width: 100px" placeholder="表名" />
                <a-input v-model:value="newSheetRowJson" size="small" placeholder="行数据 JSON" />
              </div>
              <div class="flex gap-1">
                <a-button size="small" @click="handleDataBookAction('create')">
                  建表
                </a-button>
                <a-button size="small" type="primary" @click="handleDataBookAction('append')">
                  追加行
                </a-button>
                <a-button size="small" @click="handleDataBookAction('read')">
                  读取
                </a-button>
                <a-button size="small" @click="handleDataBookAction('export')">
                  导出 CSV
                </a-button>
              </div>
            </div>
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                卡死看门狗与全线程栈抓取（监控中 {{ watchdogInfo?.tracked?.length ?? 0 }} / 告警 {{ watchdogInfo?.recent_incidents?.length ?? 0 }}）
              </div>
              <div class="flex gap-1">
                <a-button size="small" @click="handleWatchdogAction(false)">
                  上报心跳
                </a-button>
                <a-button size="small" type="primary" @click="handleWatchdogAction(true)">
                  执行卡死巡检 & 抓栈
                </a-button>
              </div>
            </div>
          </div>

          <div class="grid grid-cols-2 gap-2">
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                AI 报错快照 & 根因诊断（{{ diagRecords.length }} 条记录）
              </div>
              <div class="flex gap-1">
                <a-button size="small" type="primary" @click="handleDiagnosticsAction('capture')">
                  捕获并归因演练
                </a-button>
                <a-button size="small" :disabled="!diagRecords.length" @click="handleDiagnosticsAction('resolve')">
                  标记最新已解决
                </a-button>
              </div>
            </div>
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                本地流程版本快照（{{ flowVersions.length }} 个）& 磁盘缓存清理
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="versionChangelog" size="small" placeholder="版本变更说明" />
                <a-button size="small" @click="handleFlowVersionAction('publish')">
                  打快照
                </a-button>
                <a-button size="small" @click="handleFlowVersionAction('diff')">
                  版本 Diff
                </a-button>
              </div>
              <div class="flex gap-1 items-center">
                <span>保留</span>
                <a-input-number v-model:value="cacheKeepDays" size="small" :min="0" :max="365" style="width: 60px" />
                <span>天</span>
                <a-button size="small" @click="handleDiskCacheClean(true)">
                  扫描占用
                </a-button>
                <a-button size="small" danger @click="handleDiskCacheClean(false)">
                  安全清理
                </a-button>
                <a-button size="small" @click="handleVerifyPackageSigstore">
                  验签包
                </a-button>
              </div>
            </div>
          </div>

          <div class="grid grid-cols-2 gap-2">
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                业务办理单量 & ROI 看板（累计 {{ roiSummary?.total_orders ?? 0 }} 笔 · 节省 {{ roiSummary?.saved_person_days ?? 0 }} 人天）
              </div>
              <div class="flex gap-1">
                <a-button size="small" type="primary" @click="handleRecordBusinessRoi">
                  演练上报 +10 笔
                </a-button>
                <a-button size="small" @click="handlePauseOrResume(true)">
                  挂起运行 ({{ pauseStates.length }})
                </a-button>
                <a-button size="small" @click="handlePauseOrResume(false)">
                  恢复运行
                </a-button>
              </div>
            </div>
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                窗口生命周期触发器（已注册 {{ winTriggers.length }} 条）
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="newWinTitle" size="small" placeholder="窗口标题关键词（如 财务系统）" />
                <a-button size="small" type="primary" @click="handleWindowTrigger(false)">
                  注册
                </a-button>
                <a-button size="small" @click="handleWindowTrigger(true)">
                  模拟命中
                </a-button>
              </div>
            </div>
          </div>

          <div class="grid grid-cols-2 gap-2">
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                多渠道运维告警引擎（规则 {{ alarmRules.length }} · 历史 {{ alarmHistory.length }}）
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="newAlarmName" size="small" placeholder="告警规则名称" />
                <a-button size="small" type="primary" @click="handleOpsAlarmAction('create')">
                  保存
                </a-button>
                <a-button size="small" @click="handleOpsAlarmAction('eval')">
                  演练触发
                </a-button>
                <a-button size="small" @click="handleOpsAlarmAction('delete')">
                  删首条
                </a-button>
              </div>
            </div>
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                网络代理策略 & 流程 Schema 自动迁移器
              </div>
              <div class="flex gap-1 flex-wrap">
                <a-input v-model:value="proxyServerUrl" size="small" style="width: 140px" placeholder="代理地址" />
                <a-input v-model:value="proxyTargetUrl" size="small" style="width: 140px" placeholder="目标 URL" />
                <a-button size="small" @click="handleProxyAndMigrate('proxy')">
                  导出代理
                </a-button>
                <a-button size="small" @click="handleProxyAndMigrate('pool')">
                  入代理池
                </a-button>
                <a-button size="small" @click="handleProxyAndMigrate('analyze')">
                  迁移预检
                </a-button>
                <a-button size="small" type="primary" @click="handleProxyAndMigrate('apply')">
                  执行迁移
                </a-button>
                <a-button size="small" @click="handleProxyAndMigrate('rollback')">
                  回滚
                </a-button>
              </div>
            </div>
          </div>

          <div class="grid grid-cols-2 gap-2">
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                Agent 硬拒绝安全护栏 & 事件溯源日志
              </div>
              <div class="flex gap-1">
                <a-input v-model:value="guardCmdInput" size="small" placeholder="待检测命令（如 rm -rf /）" />
                <a-button size="small" type="primary" @click="handleGuardAndJournal('guard')">
                  安全检测
                </a-button>
                <a-button size="small" @click="handleGuardAndJournal('append')">
                  写日志
                </a-button>
                <a-button size="small" @click="handleGuardAndJournal('repair')">
                  自愈修复
                </a-button>
              </div>
            </div>
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                API Key 令牌 ({{ apiKeysList.length }}) · MCP 流程工具 ({{ mcpFlowTools.length }}) · 开发箱
              </div>
              <div class="flex gap-1 flex-wrap">
                <a-input v-model:value="newApiKeyName" size="small" style="width: 120px" placeholder="Key 名称/令牌" />
                <a-button size="small" type="primary" @click="handleIntegrationAndDevkit('create_key')">
                  签发 Key
                </a-button>
                <a-button size="small" @click="handleIntegrationAndDevkit('verify_key')">
                  验签
                </a-button>
                <a-button size="small" @click="handleIntegrationAndDevkit('revoke_key')">
                  吊销
                </a-button>
                <a-button size="small" @click="handleIntegrationAndDevkit('reg_mcp')">
                  发布 MCP
                </a-button>
                <a-button size="small" @click="handleIntegrationAndDevkit('unreg_mcp')">
                  卸载
                </a-button>
                <a-button size="small" @click="handleIntegrationAndDevkit('regex')">
                  测正则
                </a-button>
                <a-button size="small" @click="handleIntegrationAndDevkit('cookie')">
                  转 Cookie
                </a-button>
                <a-button size="small" @click="handleIntegrationAndDevkit('bloom')">
                  布隆去重
                </a-button>
              </div>
            </div>
          </div>

          <div class="grid grid-cols-2 gap-2">
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                人机协同事务编辑（v{{ authoringSessionState?.version ?? 0 }} · 待审阅 {{ authoringSessionState?.pending_review_count ?? 0 }}）& 依赖图求解
              </div>
              <div class="flex gap-1 flex-wrap">
                <a-button size="small" type="primary" @click="handleAuthoringAndPackages('open')">
                  开启会话
                </a-button>
                <a-button size="small" @click="handleAuthoringAndPackages('commit')">
                  AI 提议
                </a-button>
                <a-button size="small" @click="handleAuthoringAndPackages('review')">
                  采纳审阅
                </a-button>
                <a-button size="small" @click="handleAuthoringAndPackages('undo')">
                  撤销
                </a-button>
                <a-button size="small" @click="handleAuthoringAndPackages('redo')">
                  重做
                </a-button>
                <a-button size="small" @click="handleAuthoringAndPackages('extract')">
                  抽子流程
                </a-button>
                <a-button size="small" @click="handleAuthoringAndPackages('resolve_pkg')">
                  包依赖求解
                </a-button>
              </div>
            </div>
            <div class="p-2 border rounded flex flex-col gap-1.5">
              <div class="font-medium">
                参数预设 ({{ paramPresetsList.length }}) · 收藏 ({{ studioFavorites.length }}) · Prompt ({{ studioPrompts.length }}) · SQL/HTML
              </div>
              <div class="flex gap-1 flex-wrap">
                <a-input v-model:value="newPresetName" size="small" style="width: 110px" placeholder="参数预设名" />
                <a-button size="small" @click="handleProductivityAndSqlHtml('save_cache')">
                  记入参
                </a-button>
                <a-button size="small" type="primary" @click="handleProductivityAndSqlHtml('save_preset')">
                  存预设
                </a-button>
                <a-input v-model:value="newFavAtomic" size="small" style="width: 110px" placeholder="收藏指令键" />
                <a-button size="small" @click="handleProductivityAndSqlHtml('fav')">
                  收藏
                </a-button>
                <a-input v-model:value="newPromptTitle" size="small" style="width: 110px" placeholder="Prompt 标题" />
                <a-button size="small" @click="handleProductivityAndSqlHtml('prompt')">
                  存 Prompt
                </a-button>
                <a-button size="small" @click="handleProductivityAndSqlHtml('sql')">
                  构 SQL
                </a-button>
                <a-button size="small" @click="handleProductivityAndSqlHtml('html')">
                  洗 HTML
                </a-button>
              </div>
            </div>
          </div>
        </div>
      </a-tab-pane>

      <a-tab-pane key="browser_mobile" tab="内置浏览器 & 手机拾取">
        <div class="flex flex-col gap-3 text-xs">
          <div class="p-2 border rounded">
            <div class="font-medium">
              星辰内置 Chromium 浏览器状态（双轨：静默扩展 + CDP）
            </div>
            <div class="text-gray-500 mt-1">
              内核：{{ browserInfo?.ready ? `✅ ${browserInfo.executable_path}` : '⚠️ 未检测到内置 Chromium' }}
            </div>
            <div class="text-gray-500">
              内置扩展：{{ browserInfo?.extension_ready ? `✅ ${browserInfo.extension_dir}` : '⚠️ 未检测到扩展目录' }}
            </div>
            <div class="flex gap-2 mt-1.5">
              <a-button size="small" @click="handleBrowserUseSnapshot">
                获取 Browser-Use 无障碍快照 ([e1]...)
              </a-button>
            </div>
            <a-textarea v-if="browserSnapshotOutput" :value="browserSnapshotOutput" :rows="3" readonly class="font-mono text-xs mt-1.5" />
          </div>

          <div class="flex items-center gap-2">
            <a-select v-model:value="selectedSerial" size="small" style="width: 240px" placeholder="选择已连接的 Android 设备">
              <a-select-option v-for="d in mobileDevices" :key="d.serial || d" :value="d.serial || d">
                {{ d.serial || d }} {{ d.model ? `(${d.model})` : '' }}
              </a-select-option>
            </a-select>
            <a-button size="small" @click="loadBrowserAndMobile">
              刷新设备
            </a-button>
            <a-button size="small" type="primary" :loading="loading" @click="inspectMobileScreen">
              截屏并捕获控件树
            </a-button>
          </div>

          <div v-if="mobileScreenB64 || mobileNodes.length" class="grid grid-cols-2 gap-3">
            <div class="border rounded p-2 flex justify-center bg-black/5">
              <img
                v-if="mobileScreenB64"
                :src="`data:image/png;base64,${mobileScreenB64}`"
                class="max-h-[300px] object-contain"
                alt="Mobile Screen"
              >
            </div>
            <div class="border rounded p-2 overflow-auto" style="max-height: 316px">
              <div
                v-for="(node, idx) in mobileNodes"
                :key="idx"
                class="p-1.5 border-b cursor-pointer hover:bg-blue-50"
                @click="pickedNode = node"
              >
                <div class="font-medium">
                  {{ node.text || node.resource_id || node.class_name }}
                </div>
                <div class="text-gray-500 truncate">
                  {{ node.xpath }}
                </div>
              </div>
            </div>
          </div>
          <div v-if="pickedNode" class="p-2 border rounded bg-blue-50/50 flex items-center justify-between">
            <span class="truncate">已选控件 XPath：{{ pickedNode.xpath }}（中心点：{{ pickedNode.center?.x }}, {{ pickedNode.center?.y }}）</span>
            <div class="flex gap-1">
              <a-button size="small" type="link" @click="handleMobileTapNode(pickedNode)">
                远程点击
              </a-button>
              <a-button size="small" type="link" @click="copyText(pickedNode.xpath, 'XPath')">
                复制 XPath
              </a-button>
            </div>
          </div>
        </div>
      </a-tab-pane>

      <a-tab-pane key="cluster_templates" tab="多机调度 & 场景模板">
        <div class="flex flex-col gap-3 text-xs">
          <div class="p-2 border rounded flex flex-col gap-2">
            <div class="flex items-center justify-between">
              <span class="font-medium">局域网轻量多机调度看板（在线执行机 {{ clusterWorkers.length }} 台 / 派发记录 {{ clusterJobs.length }} 条）</span>
              <a-button size="small" type="primary" @click="dispatchToLan">
                派发当前流程至空闲机
              </a-button>
            </div>
            <div class="grid grid-cols-4 gap-1.5">
              <a-input v-model:value="newWorkerName" size="small" placeholder="执行机名称" />
              <a-input v-model:value="newWorkerUrl" size="small" placeholder="http://192.168.1.100:18080" />
              <a-input v-model:value="newWorkerTag" size="small" placeholder="标签 (如 win-finance)" />
              <a-button size="small" @click="registerWorker">
                注册执行机
              </a-button>
            </div>
            <div v-if="clusterWorkers.length" class="border-t pt-1" style="max-height: 100px; overflow: auto">
              <div v-for="w in clusterWorkers" :key="w.worker_id" class="flex items-center justify-between py-0.5 border-b">
                <span>{{ w.online ? '🟢' : '🔴' }} <b>{{ w.name }}</b> ({{ w.base_url }}) · 负载 {{ w.active_jobs }}/{{ w.max_concurrency }}</span>
                <div class="flex gap-1">
                  <a-button size="small" type="link" @click="pingWorker(w.worker_id)">
                    心跳
                  </a-button>
                  <a-button size="small" type="link" danger @click="removeWorker(w.worker_id)">
                    移除
                  </a-button>
                </div>
              </div>
            </div>
          </div>

          <div class="p-2 border rounded flex flex-col gap-2">
            <div class="flex items-center justify-between">
              <span class="font-medium">开箱即用业务场景模板库（20 套，含财务/电商/人事/客服/销售/大数据）</span>
              <a-select v-model:value="templateCategory" size="small" style="width: 130px" @change="loadClusterAndTemplates">
                <a-select-option value="">
                  全部分类
                </a-select-option>
                <a-select-option value="财务税务">
                  财务税务
                </a-select-option>
                <a-select-option value="电商运营">
                  电商运营
                </a-select-option>
                <a-select-option value="人事行政">
                  人事行政
                </a-select-option>
                <a-select-option value="客户服务">
                  客户服务
                </a-select-option>
                <a-select-option value="销售营销">
                  销售营销
                </a-select-option>
                <a-select-option value="数据报表">
                  数据报表
                </a-select-option>
              </a-select>
            </div>
            <div style="max-height: 160px; overflow: auto">
              <div v-for="tpl in scenarioTemplates" :key="tpl.template_id" class="flex items-center justify-between py-1 border-b">
                <div class="pr-2">
                  <b>[{{ tpl.category }}] {{ tpl.name }}</b>
                  <div class="text-gray-500">
                    {{ tpl.description }}
                  </div>
                </div>
                <a-button size="small" type="link" @click="instantiateTemplate(tpl.template_id)">
                  一键套用
                </a-button>
              </div>
            </div>
            <a-textarea v-if="templateOutput" :value="templateOutput" :rows="4" readonly class="font-mono text-xs" />
          </div>
        </div>
      </a-tab-pane>

      <a-tab-pane key="cowork_suite" tab="APA / 诊断医生 / 插件事务">
        <div class="flex flex-col gap-3 text-xs">
          <div class="p-3 border rounded bg-gray-50 flex flex-col gap-2">
            <div class="font-medium">
              APA 抓包转接口自动化 · 运行诊断医生 · 双模浏览器批处理 · 虚拟桌面策略
            </div>
            <div class="flex flex-wrap gap-2">
              <a-button size="small" type="primary" @click="handleCoworkAction('apa_inspect')">
                HAR 解析发现接口
              </a-button>
              <a-button size="small" @click="handleCoworkAction('apa_scaffold')">
                生成 APA 流程脚本
              </a-button>
              <a-button size="small" @click="handleCoworkAction('apa_validate')">
                校验 APA 契约
              </a-button>
              <a-button size="small" @click="handleCoworkAction('doctor')">
                一键脱敏运行诊断 (Doctor)
              </a-button>
              <a-button size="small" @click="handleCoworkAction('redact')">
                敏感日志脱敏预览
              </a-button>
              <a-button size="small" @click="handleCoworkAction('batch_plan')">
                校验双模浏览器批处理计划
              </a-button>
              <a-button size="small" @click="handleCoworkAction('vd_strategy')">
                探测虚拟桌面隔离策略
              </a-button>
            </div>
          </div>

          <div class="p-3 border rounded flex flex-col gap-2">
            <div class="font-medium">
              OOXML 文档质检 (docx/xlsx/pptx) &amp; SHA-256 摘要插件事务
            </div>
            <div class="flex gap-2">
              <a-input v-model:value="coworkOoxmlPath" size="small" placeholder="输入待校验 .docx / .xlsx / .pptx 文件路径" />
              <a-button size="small" @click="handleCoworkAction('ooxml')">
                校验 OOXML
              </a-button>
            </div>
            <div class="flex gap-2">
              <a-input v-model:value="coworkPluginId" size="small" placeholder="插件 ID" style="max-width: 160px" />
              <a-input v-model:value="coworkPluginSource" size="small" placeholder="插件目录或 .zip 路径" />
              <a-button size="small" @click="handleCoworkAction('plugin_install')">
                事务安装/升级
              </a-button>
              <a-button size="small" @click="handleCoworkAction('plugin_index')">
                摘要清单
              </a-button>
              <a-button size="small" @click="handleCoworkAction('plugin_verify')">
                全量完整性核验
              </a-button>
              <a-button size="small" danger @click="handleCoworkAction('plugin_uninstall')">
                卸载
              </a-button>
            </div>
          </div>

          <div class="p-3 border rounded flex flex-col gap-2">
            <div class="font-medium">
              Excel 公式质检 · 邮件防误发 · 中文去 AI 味 · 漏斗分析 · Applet 轻应用宿主 · Skill 原子发布
            </div>
            <div class="flex gap-2">
              <a-input v-model:value="phase21ExcelPath" size="small" placeholder="待质检 .xlsx 文件路径" />
              <a-button size="small" @click="handlePhase21Action('excel_audit')">
                审计公式错误
              </a-button>
              <a-button size="small" @click="handlePhase21Action('email_draft')">
                邮件防误发预检
              </a-button>
              <a-button size="small" @click="handlePhase21Action('humanize')">
                去 AI 味改写
              </a-button>
              <a-button size="small" @click="handlePhase21Action('analytics')">
                漏斗/留存分析
              </a-button>
            </div>
            <div class="flex flex-wrap gap-2 items-center">
              <a-input v-model:value="phase21AppletId" size="small" placeholder="Applet ID" style="max-width: 150px" />
              <a-button size="small" @click="handlePhase21Action('applet_register')">
                注册轻应用
              </a-button>
              <a-button size="small" @click="handlePhase21Action('applet_list')">
                轻应用列表
              </a-button>
              <a-button size="small" @click="handlePhase21Action('applet_kv')">
                KV 读写
              </a-button>
              <a-button size="small" @click="handlePhase21Action('applet_db')">
                DB 读写
              </a-button>
              <a-button size="small" type="primary" @click="openAppletSandboxWindow()">
                沙箱窗打开
              </a-button>
              <a-button size="small" danger @click="handlePhase21Action('applet_delete')">
                删除应用
              </a-button>
            </div>
            <div class="p-2 border rounded flex flex-col gap-2">
              <div class="flex items-center justify-between">
                <span class="font-medium text-xs">可视化交互表单设计器（实时预览 &amp; 一键编译对话节点）</span>
                <div class="flex gap-1">
                  <a-button size="small" @click="addVisualFormField">
                    + 新增字段
                  </a-button>
                  <a-button size="small" type="primary" @click="compileVisualForm">
                    编译并预览
                  </a-button>
                </div>
              </div>
              <a-input v-model:value="visualFormTitle" size="small" placeholder="对话框标题" />
              <div v-for="(fld, idx) in visualFormFields" :key="idx" class="flex flex-wrap gap-1 items-center">
                <a-input v-model:value="fld.name" size="small" placeholder="字段名" style="width: 90px" />
                <a-input v-model:value="fld.label" size="small" placeholder="显示标签" style="width: 100px" />
                <a-select v-model:value="fld.type" size="small" style="width: 92px">
                  <a-select-option value="text">文本</a-select-option>
                  <a-select-option value="number">数字</a-select-option>
                  <a-select-option value="select">下拉</a-select-option>
                  <a-select-option value="date">日期</a-select-option>
                  <a-select-option value="checkbox">勾选</a-select-option>
                  <a-select-option value="textarea">多行</a-select-option>
                </a-select>
                <a-input v-if="fld.type === 'select'" v-model:value="fld.optionsText" size="small" placeholder="选项(逗号分隔)" style="width: 120px" />
                <a-checkbox v-model:checked="fld.required">必填</a-checkbox>
                <a-button size="small" @click="moveVisualFormField(idx, -1)">↑</a-button>
                <a-button size="small" @click="moveVisualFormField(idx, 1)">↓</a-button>
                <a-button size="small" danger @click="removeVisualFormField(idx)">删</a-button>
              </div>
              <iframe v-if="visualFormPreviewHtml" :srcdoc="visualFormPreviewHtml" sandbox="" class="w-full h-36 border rounded bg-white" />
            </div>
            <div class="flex gap-2">
              <a-input v-model:value="phase21SkillWorkDir" size="small" placeholder="Skill 工作副本目录路径" />
              <a-button size="small" @click="handlePhase21Action('skill_promote')">
                校验并原子发布 Skill
              </a-button>
            </div>
          </div>

          <div class="p-3 border rounded flex flex-col gap-2">
            <div class="font-medium">
              内置浏览器人机接管 · PPTX 原生模板 · 自动化交付报告
            </div>
            <div class="flex flex-wrap gap-2 items-center">
              <a-input v-model:value="phase22SessionId" size="small" placeholder="浏览器会话 ID" style="max-width: 140px" />
              <a-button size="small" @click="handlePhase22Action('takeover_req')">
                移交人工接管
              </a-button>
              <a-button size="small" type="primary" @click="handlePhase22Action('takeover_resume')">
                恢复自动控制
              </a-button>
              <a-button size="small" @click="handlePhase22Action('takeover_list')">
                接管队列
              </a-button>
            </div>
            <div class="flex gap-2">
              <a-input v-model:value="phase22PptPath" size="small" placeholder="PPTX 文件路径" />
              <a-button size="small" @click="handlePhase22Action('ppt_extract')">
                提取 PPT 结构
              </a-button>
              <a-input v-model:value="phase22ReportOut" size="small" placeholder="报告输出路径 (.html/.docx)" />
              <a-button size="small" @click="handlePhase22Action('report_html')">
                导出交付报告
              </a-button>
            </div>
          </div>

          <div class="p-3 border rounded flex flex-col gap-2">
            <div class="font-medium">
              密钥环诊断 · 虚拟桌面探针 · 原生 OCR · 大表格会话 · 长期记忆/台账 · 作用域沙箱
            </div>
            <div class="flex flex-wrap gap-2">
              <a-button size="small" @click="handlePhase23Action('keyring')">
                OS 密钥环诊断
              </a-button>
              <a-button size="small" @click="handlePhase23Action('desktop_ready')">
                桌面就绪探针
              </a-button>
              <a-button size="small" @click="handlePhase23Action('excel_sessions')">
                大表格会话
              </a-button>
              <a-button size="small" @click="handlePhase23Action('memory_profile')">
                长期记忆画像
              </a-button>
              <a-button size="small" @click="handlePhase23Action('auto_review')">
                交付自动复盘
              </a-button>
              <a-button size="small" @click="handlePhase23Action('work_record')">
                工作台账汇总
              </a-button>
            </div>
            <div class="flex gap-2">
              <a-input v-model:value="phase23OcrImage" size="small" placeholder="图片路径（留空查系统 OCR 语言）" />
              <a-button size="small" @click="handlePhase23Action('native_ocr')">
                系统原生 OCR
              </a-button>
              <a-input v-model:value="phase23ScopeInput" size="small" placeholder="校验路径或 URL（防越权/SSRF）" />
              <a-button size="small" @click="handlePhase23Action('scope_check')">
                作用域校验
              </a-button>
            </div>
          </div>

          <div class="p-3 border rounded flex flex-col gap-2">
            <div class="font-medium">
              本地知识库引用溯源 · 轮次账本 · 哈希去重文件监控 · 视觉条件与防息屏保活
            </div>
            <div class="flex flex-wrap gap-2">
              <a-input v-model:value="phase24KbQuery" size="small" placeholder="知识库检索关键词（留空列文档）" style="max-width: 220px" />
              <a-button size="small" @click="handlePhase24Action('kb_search')">
                知识库检索
              </a-button>
              <a-button size="small" @click="handlePhase24Action('turns_list')">
                轮次时间线账本
              </a-button>
              <a-button size="small" @click="handlePhase24Action('keepalive_on')">
                开启防息屏保活
              </a-button>
              <a-button size="small" @click="handlePhase24Action('keepalive_off')">
                恢复电源策略
              </a-button>
              <a-button size="small" @click="handlePhase24Action('lock_state')">
                锁屏状态检测
              </a-button>
            </div>
            <div class="flex gap-2">
              <a-input v-model:value="phase24WatchDir" size="small" placeholder="监控目录路径（哈希去重防重复触发）" />
              <a-button size="small" @click="handlePhase24Action('file_poll')">
                轮询文件变更
              </a-button>
              <a-input v-model:value="phase24ScreenImg" size="small" placeholder="截图路径（IF 屏幕视觉条件）" />
              <a-button size="small" @click="handlePhase24Action('screen_cond')">
                视觉条件断言
              </a-button>
            </div>
            <div class="flex gap-2">
              <a-input v-model:value="phase25PdfPath" size="small" placeholder="PDF 文件路径（物理脱敏预检）" />
              <a-button size="small" @click="handlePhase24Action('pdf_audit')">
                PDF 敏感信息预检
              </a-button>
            </div>
          </div>

          <div class="p-3 border rounded flex flex-col gap-2">
            <div class="font-medium">
              金融证券交易日历 · 国密 SM2 · 输入法切换 · 异常人话翻译与字幕条
            </div>
            <div class="flex flex-wrap gap-2 items-center">
              <a-input v-model:value="phase26TradeDate" size="small" placeholder="日期 YYYY-MM-DD" style="max-width: 140px" />
              <a-button size="small" @click="handlePhase26Action('trade_check')">
                查 A 股交易日
              </a-button>
              <a-button size="small" @click="handlePhase26Action('sm2_keygen')">
                生成国密 SM2 密钥
              </a-button>
              <a-button size="small" @click="handlePhase26Action('ime_current')">
                查当前输入法
              </a-button>
              <a-button size="small" @click="handlePhase26Action('banner_get')">
                运行态字幕状态
              </a-button>
              <a-button size="small" @click="handlePhase26Action('ent_web_locks')">
                企业Web重入锁状态
              </a-button>
            </div>
            <div class="flex gap-2">
              <a-input v-model:value="phase26ErrText" size="small" placeholder="粘贴底层异常报错文本（自动翻译成中文排障建议）" />
              <a-button size="small" @click="handlePhase26Action('translate_err')">
                异常人话翻译
              </a-button>
            </div>
          </div>

          <a-textarea v-if="coworkOutput" :value="coworkOutput" :rows="10" readonly class="font-mono text-xs" />
        </div>
      </a-tab-pane>

      <a-tab-pane key="recycle" tab="工程回收站">
        <div class="flex flex-col gap-2 text-xs">
          <div v-if="!recycledProjects.length" class="text-gray-400 p-4 text-center">
            回收站为空
          </div>
          <div v-for="p in recycledProjects" :key="p.robotId" class="flex items-center justify-between p-2 border rounded">
            <div>
              <div class="font-medium">
                {{ p.name }}
              </div>
              <div class="text-gray-500">
                ID: {{ p.robotId }}
              </div>
            </div>
            <a-button size="small" type="link" @click="restoreProject(p.robotId)">
              恢复工程
            </a-button>
          </div>
        </div>
      </a-tab-pane>
    </a-tabs>
  </a-modal>
</template>
