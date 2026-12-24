<script setup lang="ts">
import { message } from 'ant-design-vue'
import { computed, onMounted, ref } from 'vue'

import { getBaseURL } from '@/api/http/env'
import {
  bindLocalHotkey,
  controlLocalExecution,
  createLocalSchedule,
  deleteLocalHotkey,
  deleteLocalSchedule,
  getLocalAutostart,
  getLocalMcpHealth,
  listLocalFlows,
  listLocalHotkeys,
  listLocalSchedules,
  listRunningLocalExecutions,
  type LocalExecutionSnapshot,
  type LocalFlowSummary,
  type LocalHotkeyItem,
  type LocalScheduleItem,
  packageLocalFlowExe,
  preflightLocalFlowPackage,
  runLocalFlow,
  setLocalAutostart,
} from '@/api/localApi'
import { isOfflineStandaloneMode, setOfflineStandaloneMode } from '@/api/offlineAdapter'

const loading = ref(false)
const offlineMode = ref(isOfflineStandaloneMode())
const mcpStatus = ref<'unknown' | 'online' | 'offline'>('unknown')
const atomicCount = ref(0)
const localFlows = ref<LocalFlowSummary[]>([])
const runningExecutions = ref<LocalExecutionSnapshot[]>([])
const localSchedules = ref<LocalScheduleItem[]>([])
const localHotkeys = ref<LocalHotkeyItem[]>([])
const autostartEnabled = ref(false)

const newScheduleFlowId = ref('')
const newScheduleName = ref('')
const newScheduleInterval = ref(60)
const newHotkeyCombo = ref('')
const newHotkeyFlowId = ref('')

const localApiBase = computed(() => `${getBaseURL()}/scheduler/local-api/v1`)
const localMcpEndpoint = computed(() => `${getBaseURL()}/scheduler/mcp/`)
const mcpClientConfigJson = computed(() => JSON.stringify({
  mcpServers: {
    'astron-rpa-local': {
      url: localMcpEndpoint.value,
    },
  },
}, null, 2))

async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    message.success('已复制到剪贴板')
  }
  catch {
    message.warning('复制失败，请手动复制')
  }
}

async function refreshStatus() {
  loading.value = true
  try {
    const health: any = await getLocalMcpHealth()
    const payload = health?.data ?? health
    if (payload?.status === 'ok') {
      mcpStatus.value = 'online'
      atomicCount.value = Number(payload.atomic_count || 0)
    }
    else {
      mcpStatus.value = 'offline'
    }
  }
  catch {
    mcpStatus.value = 'offline'
  }

  try {
    const [flowsRes, runningRes, schedRes, hotkeyRes, autoRes]: any = await Promise.all([
      listLocalFlows(),
      listRunningLocalExecutions(),
      listLocalSchedules(),
      listLocalHotkeys(),
      getLocalAutostart(),
    ])
    localFlows.value = flowsRes?.data?.flows ?? flowsRes?.flows ?? []
    runningExecutions.value = runningRes?.data?.executions ?? runningRes?.executions ?? []
    localSchedules.value = schedRes?.data?.schedules ?? schedRes?.schedules ?? []
    localHotkeys.value = hotkeyRes?.data?.hotkeys ?? hotkeyRes?.hotkeys ?? []
    autostartEnabled.value = Boolean(autoRes?.data?.autostart?.enabled ?? autoRes?.autostart?.enabled)
  }
  catch {
    localFlows.value = []
    runningExecutions.value = []
    localSchedules.value = []
    localHotkeys.value = []
  }
  finally {
    loading.value = false
  }
}

async function handleControl(executionId: string, action: 'pause' | 'resume' | 'stop') {
  try {
    await controlLocalExecution(executionId, action)
    message.success(`已发送 ${action} 指令`)
    await refreshStatus()
  }
  catch {
    message.error('控制执行失败')
  }
}

async function handleRunFlow(flowId: string) {
  try {
    await runLocalFlow({ flow_id: flowId, wait: false })
    message.success(`已异步启动流程 ${flowId}`)
    await refreshStatus()
  }
  catch {
    message.error('启动本地流程失败')
  }
}

async function handlePackageExe(flowId: string) {
  try {
    const pre: any = await preflightLocalFlowPackage(flowId)
    const report = pre?.data?.preflight ?? pre?.preflight
    if (report && report.missing_packages?.length > 0) {
      message.warning(`检测到缺失依赖：${report.missing_packages.join(', ')}，仍将生成打包工程`)
    }
    const res: any = await packageLocalFlowExe({ flow_id: flowId, compile_exe: false })
    const pkg = res?.data?.package ?? res?.package
    message.success(`已生成独立 EXE 打包工程（含 start.ini）：${pkg?.bundle_dir || flowId}`)
  }
  catch {
    message.error('导出独立 EXE 打包工程失败')
  }
}

async function handleToggleAutostart(checked: boolean) {
  try {
    await setLocalAutostart(checked, 0)
    autostartEnabled.value = checked
    message.success(checked ? '已开启单机开机自启' : '已关闭单机开机自启')
  }
  catch {
    message.error('更新开机自启设置失败')
  }
}

async function handleBindHotkey() {
  if (!newHotkeyCombo.value.trim() || !newHotkeyFlowId.value.trim()) {
    message.warning('请填写快捷键组合（如 ALT+F5）与流程 ID')
    return
  }
  try {
    await bindLocalHotkey({ hotkey: newHotkeyCombo.value.trim(), flow_id: newHotkeyFlowId.value.trim() })
    newHotkeyCombo.value = ''
    message.success('已绑定本地全局快捷键')
    await refreshStatus()
  }
  catch {
    message.error('绑定快捷键失败')
  }
}

async function handleDeleteHotkey(hotkey: string) {
  try {
    await deleteLocalHotkey(hotkey)
    message.success('已移除快捷键')
    await refreshStatus()
  }
  catch {
    message.error('移除快捷键失败')
  }
}

async function handleCreateSchedule() {
  if (!newScheduleFlowId.value.trim() || !newScheduleName.value.trim()) {
    message.warning('请填写流程 ID 与定时任务名称')
    return
  }
  try {
    await createLocalSchedule({
      flow_id: newScheduleFlowId.value.trim(),
      name: newScheduleName.value.trim(),
      interval_seconds: Math.max(5, Number(newScheduleInterval.value) || 60),
    })
    newScheduleName.value = ''
    message.success('已创建本地离线定时任务')
    await refreshStatus()
  }
  catch {
    message.error('创建定时任务失败')
  }
}

async function handleDeleteSchedule(scheduleId: string) {
  try {
    await deleteLocalSchedule(scheduleId)
    message.success('已删除定时任务')
    await refreshStatus()
  }
  catch {
    message.error('删除定时任务失败')
  }
}

function handleToggleOfflineMode(checked: boolean) {
  offlineMode.value = checked
  setOfflineStandaloneMode(checked)
  message.success(checked ? '已开启零 Docker 单机离线模式（免登录本地 SQLite 存储）' : '已切换回标准服务端模式')
}

onMounted(() => {
  refreshStatus()
})
</script>

<template>
  <div class="local-api-mcp-panel flex flex-col gap-4 p-2">
    <div class="flex items-center justify-between">
      <div>
        <div class="text-base font-semibold">
          本地 OpenAPI &amp; AI MCP 服务
        </div>
        <div class="text-xs text-gray-500">
          无需 Docker 服务端，支持第三方系统 HTTP 调度、独立 EXE 打包与 AI Agent 直连编排
        </div>
      </div>
      <a-button size="small" :loading="loading" @click="refreshStatus">
        刷新状态
      </a-button>
    </div>

    <div class="rounded border border-gray-200 dark:border-gray-700 p-3 flex flex-col gap-2 text-xs">
      <div class="flex items-center justify-between">
        <span class="font-medium">零 Docker 单机离线模式（免 Casdoor 登录）</span>
        <a-switch :checked="offlineMode" size="small" @change="handleToggleOfflineMode" />
      </div>
      <div class="flex items-center justify-between">
        <span class="font-medium">单机开机自启动</span>
        <a-switch :checked="autostartEnabled" size="small" @change="handleToggleAutostart" />
      </div>
      <div class="flex items-center justify-between">
        <span class="font-medium">本地 MCP 状态</span>
        <a-tag :color="mcpStatus === 'online' ? 'green' : 'default'">
          {{ mcpStatus === 'online' ? `运行中（已索引 ${atomicCount} 个原子能力）` : '未连接' }}
        </a-tag>
      </div>
      <div class="flex items-center justify-between gap-2">
        <span class="text-gray-500">MCP Streamable HTTP：</span>
        <code class="flex-1 truncate">{{ localMcpEndpoint }}</code>
        <a-button size="small" type="link" @click="copyText(localMcpEndpoint)">
          复制
        </a-button>
        <a-button size="small" type="link" @click="copyText(mcpClientConfigJson)">
          复制配置JSON
        </a-button>
      </div>
      <div class="flex items-center justify-between gap-2">
        <span class="text-gray-500">本地 OpenAPI 前缀：</span>
        <code class="flex-1 truncate">{{ localApiBase }}</code>
        <a-button size="small" type="link" @click="copyText(localApiBase)">
          复制
        </a-button>
      </div>
    </div>

    <div class="rounded border border-gray-200 dark:border-gray-700 p-3 flex flex-col gap-2">
      <div class="text-xs font-medium">
        运行中的本地任务（{{ runningExecutions.length }}）
      </div>
      <div v-if="runningExecutions.length === 0" class="text-xs text-gray-400">
        当前无正在执行的本地任务
      </div>
      <div
        v-for="item in runningExecutions"
        :key="item.execution_id"
        class="flex items-center justify-between text-xs py-1 border-b border-gray-100 dark:border-gray-800 last:border-0"
      >
        <span>{{ item.flow_id }} · {{ item.state }}</span>
        <div class="flex gap-1">
          <a-button v-if="item.state === 'running'" size="small" @click="handleControl(item.execution_id, 'pause')">
            暂停
          </a-button>
          <a-button v-if="item.state === 'paused'" size="small" @click="handleControl(item.execution_id, 'resume')">
            继续
          </a-button>
          <a-button size="small" danger @click="handleControl(item.execution_id, 'stop')">
            停止
          </a-button>
        </div>
      </div>
    </div>

    <div class="rounded border border-gray-200 dark:border-gray-700 p-3 flex flex-col gap-1">
      <div class="text-xs font-medium">
        本地工作流仓库与独立 EXE 打包（{{ localFlows.length }}）
      </div>
      <div v-if="localFlows.length === 0" class="text-xs text-gray-400">
        暂无本地工作流，可通过 POST /flows/import 或 astron-runner 导入
      </div>
      <div
        v-for="flow in localFlows"
        :key="flow.id"
        class="text-xs flex items-center justify-between py-1 border-b border-gray-100 dark:border-gray-800 last:border-0"
      >
        <span>{{ flow.name }} ({{ flow.id }}) · {{ flow.kind }}</span>
        <div class="flex gap-1">
          <a-button size="small" type="link" @click="handleRunFlow(flow.id)">
            运行
          </a-button>
          <a-button size="small" type="link" @click="handlePackageExe(flow.id)">
            导出EXE包
          </a-button>
        </div>
      </div>
    </div>

    <div class="rounded border border-gray-200 dark:border-gray-700 p-3 flex flex-col gap-2">
      <div class="text-xs font-medium">
        本地离线定时任务（SQLite · {{ localSchedules.length }}）
      </div>
      <div class="flex gap-2">
        <a-input v-model:value="newScheduleFlowId" size="small" placeholder="流程 ID" />
        <a-input v-model:value="newScheduleName" size="small" placeholder="任务名称" />
        <a-input-number v-model:value="newScheduleInterval" size="small" :min="5" placeholder="间隔(秒)" />
        <a-button size="small" type="primary" @click="handleCreateSchedule">
          新增
        </a-button>
      </div>
      <div
        v-for="sched in localSchedules"
        :key="sched.schedule_id"
        class="text-xs flex items-center justify-between py-0.5"
      >
        <span>{{ sched.name }} · {{ sched.flow_id }} (每 {{ sched.interval_seconds }}s)</span>
        <a-button size="small" type="link" danger @click="handleDeleteSchedule(sched.schedule_id)">
          删除
        </a-button>
      </div>
    </div>

    <div class="rounded border border-gray-200 dark:border-gray-700 p-3 flex flex-col gap-2">
      <div class="text-xs font-medium">
        本地全局快捷键触发（{{ localHotkeys.length }}）
      </div>
      <div class="flex gap-2">
        <a-input v-model:value="newHotkeyCombo" size="small" placeholder="快捷键（如 ALT+F5）" />
        <a-input v-model:value="newHotkeyFlowId" size="small" placeholder="流程 ID" />
        <a-button size="small" type="primary" @click="handleBindHotkey">
          绑定
        </a-button>
      </div>
      <div
        v-for="hk in localHotkeys"
        :key="hk.hotkey"
        class="text-xs flex items-center justify-between py-0.5"
      >
        <span><code>{{ hk.hotkey }}</code> → {{ hk.flow_id }}</span>
        <a-button size="small" type="link" danger @click="handleDeleteHotkey(hk.hotkey)">
          解绑
        </a-button>
      </div>
    </div>
  </div>
</template>
