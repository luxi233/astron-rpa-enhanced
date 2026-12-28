<script setup lang="ts">
import { message } from 'ant-design-vue'
import axios from 'axios'
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { getBaseURL } from '@/api/http/env'
import { useProcessStore } from '@/stores/useProcessStore'

const open = defineModel<boolean>('open', { default: false })
const route = useRoute()
const processStore = useProcessStore()

const activeTab = ref('copilot')
const loading = ref(false)

// Tab 1: AI Magic Step & Flow Health Check
const magicDesc = ref('')
const magicCode = ref('')
const magicSafe = ref<boolean | null>(null)
const reviewReport = ref('')

// Tab 2: Webhooks & PiP Virtual Desktop
const webhooks = ref<any[]>([])
const newWebhookName = ref('')
const pipStatus = ref<any>(null)

// Tab 3: Built-in Browser & Mobile Visual Element Picker
const browserInfo = ref<any>(null)
const mobileDevices = ref<any[]>([])
const selectedSerial = ref('')
const mobileScreenB64 = ref('')
const mobileNodes = ref<any[]>([])
const pickedNode = ref<any>(null)

// Tab 4: Recycle Bin
const recycledProjects = ref<any[]>([])

function apiUrl(path: string) {
  return `${getBaseURL()}${path}`
}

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
  const pid = String(route.query?.projectId || (processStore as any)?.project?.id || '')
  loading.value = true
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/copilot/review'), {
      project_id: pid,
    })
    reviewReport.value = JSON.stringify(res.data, null, 2)
  }
  catch (e: any) {
    reviewReport.value = e?.response?.data?.detail || '体检服务暂未就绪'
  }
  finally {
    loading.value = false
  }
}

async function loadWebhooksAndPip() {
  try {
    const [whRes, pipRes] = await Promise.all([
      axios.post(apiUrl('/scheduler/local-api/v1/webhooks/list'), {}),
      axios.get(apiUrl('/scheduler/local-api/v1/pip/status')),
    ])
    webhooks.value = whRes.data?.webhooks || []
    pipStatus.value = pipRes.data || null
  }
  catch {
    // ignore
  }
}

async function createWebhook() {
  const pid = String(route.query?.projectId || (processStore as any)?.project?.id || '')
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

async function runInPip() {
  const pid = String(route.query?.projectId || (processStore as any)?.project?.id || '')
  if (!pid) {
    message.warning('未找到当前工程 ID')
    return
  }
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/flows/run'), {
      flow_id: pid,
      use_virtual_desktop: true,
    })
    message.success(`已提交画中画后台执行（ID: ${res.data?.execution_id || 'started'}）`)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '画中画启动失败')
  }
}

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

async function copyText(text: string, label: string) {
  try {
    await navigator.clipboard.writeText(text)
    message.success(`已复制${label}`)
  }
  catch {
    message.warning('复制失败')
  }
}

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

watch(open, (v) => {
  if (v) {
    loadWebhooksAndPip()
    loadBrowserAndMobile()
    loadRecycleBin()
  }
})
</script>

<template>
  <a-modal
    v-model:open="open"
    title="星辰 RPA 高级工具箱"
    width="860px"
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
            <a-textarea v-model:value="magicCode" :rows="7" class="font-mono text-xs" />
          </div>
          <a-divider class="my-2" />
          <div class="flex items-center justify-between">
            <span class="text-xs font-medium">一键流程质量与安全体检（FlowChecker / AppReview）</span>
            <a-button size="small" :loading="loading" @click="handleRunFlowReview">
              运行体检
            </a-button>
          </div>
          <a-textarea v-if="reviewReport" :value="reviewReport" :rows="6" readonly class="font-mono text-xs" />
        </div>
      </a-tab-pane>

      <a-tab-pane key="trigger_pip" tab="Webhook & 画中画">
        <div class="flex flex-col gap-3 text-xs">
          <div class="flex items-center justify-between p-2 border rounded">
            <div>
              <div class="font-medium">Windows 画中画后台运行（Child Session PiP，不抢主桌面键鼠）</div>
              <div class="text-gray-500">
                宿主状态：{{ pipStatus?.host_ready ? `✅ 已就绪 (${pipStatus.host_path})` : '⚠️ 未检测到 Windows PiP 宿主' }}
              </div>
            </div>
            <a-button type="primary" size="small" @click="runInPip">
              画中画运行当前流程
            </a-button>
          </div>

          <div class="flex gap-2">
            <a-input v-model:value="newWebhookName" size="small" placeholder="输入 Webhook 触发器名称" />
            <a-button size="small" type="primary" @click="createWebhook">
              创建 Webhook
            </a-button>
          </div>
          <div class="border rounded p-2" style="max-height: 220px; overflow: auto">
            <div v-if="!webhooks.length" class="text-gray-400">暂无 Webhook 触发器</div>
            <div v-for="wh in webhooks" :key="wh.trigger_id" class="flex items-center justify-between py-1 border-b">
              <div>
                <div class="font-medium">{{ wh.name }} ({{ wh.flow_id }})</div>
                <div class="text-gray-500">/scheduler/local-api/v1/webhooks/trigger/{{ wh.trigger_id }}</div>
              </div>
              <a-button size="small" type="link" @click="copyText(wh.secret || '', 'Webhook 密钥')">
                复制密钥
              </a-button>
            </div>
          </div>
        </div>
      </a-tab-pane>

      <a-tab-pane key="browser_mobile" tab="内置浏览器 & 手机拾取">
        <div class="flex flex-col gap-3 text-xs">
          <div class="p-2 border rounded">
            <div class="font-medium">星辰内置 Chromium 浏览器状态（双轨：静默扩展 + CDP）</div>
            <div class="text-gray-500 mt-1">
              内核：{{ browserInfo?.ready ? `✅ ${browserInfo.executable_path}` : '⚠️ 未检测到内置 Chromium' }}
            </div>
            <div class="text-gray-500">
              内置扩展：{{ browserInfo?.extension_ready ? `✅ ${browserInfo.extension_dir}` : '⚠️ 未检测到扩展目录' }}
            </div>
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
                <div class="font-medium">{{ node.text || node.resource_id || node.class_name }}</div>
                <div class="text-gray-500 truncate">{{ node.xpath }}</div>
              </div>
            </div>
          </div>
          <div v-if="pickedNode" class="p-2 border rounded bg-blue-50/50 flex items-center justify-between">
            <span class="truncate">已选控件 XPath：{{ pickedNode.xpath }}（中心点：{{ pickedNode.center?.x }}, {{ pickedNode.center?.y }}）</span>
            <a-button size="small" type="link" @click="copyText(pickedNode.xpath, 'XPath')">
              复制 XPath
            </a-button>
          </div>
        </div>
      </a-tab-pane>

      <a-tab-pane key="recycle" tab="工程回收站">
        <div class="flex flex-col gap-2 text-xs">
          <div v-if="!recycledProjects.length" class="text-gray-400 p-4 text-center">回收站为空</div>
          <div v-for="p in recycledProjects" :key="p.robotId" class="flex items-center justify-between p-2 border rounded">
            <div>
              <div class="font-medium">{{ p.name }}</div>
              <div class="text-gray-500">ID: {{ p.robotId }}</div>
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
