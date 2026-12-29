<script setup lang="ts">
import { message } from 'ant-design-vue'
import axios from 'axios'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { getBaseURL } from '@/api/http/env'
import type { LocalExecutionSnapshot } from '@/api/localApi'
import { controlLocalExecution, listLocalFlows, listRunningLocalExecutions, runLocalFlow } from '@/api/localApi'
import { getRobotLst } from '@/api/robot'
import { handleRun } from '@/views/Home/pages/hooks/useCommonOperate.tsx'

interface AssistantCardItem {
  id: string
  name: string
  description: string
  version?: string
  updateTime?: string
  source: 'robot' | 'local'
  rawRecord?: any
  hotkey?: string
}

const loading = ref(false)
const keyword = ref('')
const items = ref<AssistantCardItem[]>([])
const hotkeyMap = ref<Record<string, string>>({})
const runningExecs = ref<LocalExecutionSnapshot[]>([])
const launchingId = ref('')
let pollTimer: ReturnType<typeof setInterval> | null = null

const filteredItems = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  if (!kw)
    return items.value
  return items.value.filter(it =>
    it.name.toLowerCase().includes(kw)
    || it.description.toLowerCase().includes(kw)
    || (it.hotkey || '').toLowerCase().includes(kw),
  )
})

function findRunningExec(flowId: string) {
  return runningExecs.value.find(
    e => !e.terminal && (e.flow_id === flowId || e.execution_id === flowId),
  )
}

async function fetchHotkeys() {
  const map: Record<string, string> = {}
  const base = getBaseURL()
  try {
    const res = await axios.get(`${base}/scheduler/local-api/v1/triggers/hotkeys/list`)
    for (const hk of res.data?.hotkeys || []) {
      if (hk.enabled !== false && hk.flow_id && hk.hotkey) {
        map[String(hk.flow_id)] = String(hk.hotkey)
      }
    }
  }
  catch {}
  try {
    const res = await axios.post(`${base}/scheduler/local-api/v1/hotkeys/list`, {})
    for (const hk of res.data?.hotkeys || []) {
      if (hk.enabled !== false && hk.flow_id && hk.hotkey && !map[String(hk.flow_id)]) {
        map[String(hk.flow_id)] = String(hk.hotkey)
      }
    }
  }
  catch {}
  hotkeyMap.value = map
}

async function refreshRunningState() {
  try {
    const res: any = await listRunningLocalExecutions()
    const list = res?.data?.executions ?? res?.executions ?? []
    runningExecs.value = Array.isArray(list) ? list : []
  }
  catch {
    runningExecs.value = []
  }
}

async function loadCards() {
  loading.value = true
  try {
    await Promise.all([fetchHotkeys(), refreshRunningState()])
    const merged: AssistantCardItem[] = []
    const seenIds = new Set<string>()

    try {
      const robotRes: any = await getRobotLst({ pageNo: 1, pageSize: 100 })
      const records = robotRes?.records || robotRes?.data?.records || []
      for (const rec of records) {
        const id = String(rec.robotId || rec.id || '')
        if (!id || seenIds.has(id))
          continue
        seenIds.add(id)
        merged.push({
          id,
          name: rec.robotName || rec.name || id,
          description: rec.description || rec.remark || '点击立即一键运行此自动化应用',
          version: rec.version ? `v${rec.version}` : undefined,
          updateTime: rec.updateTime || '',
          source: 'robot',
          rawRecord: rec,
          hotkey: hotkeyMap.value[id],
        })
      }
    }
    catch {}

    try {
      const localRes: any = await listLocalFlows()
      const flows = localRes?.data?.flows ?? localRes?.flows ?? []
      for (const fl of flows) {
        const id = String(fl.id || '')
        if (!id || seenIds.has(id))
          continue
        seenIds.add(id)
        merged.push({
          id,
          name: fl.name || id,
          description: fl.description || '本地引擎流程',
          version: fl.step_count ? `${fl.step_count} 步` : '本地',
          source: 'local',
          hotkey: hotkeyMap.value[id],
        })
      }
    }
    catch {}

    items.value = merged
  }
  finally {
    loading.value = false
  }
}

async function onQuickRun(item: AssistantCardItem, virtualDesk = false) {
  launchingId.value = item.id
  try {
    if (item.source === 'robot' && item.rawRecord) {
      if (item.rawRecord.usePermission === 0) {
        message.warning('当前应用无运行权限或已过期')
        return
      }
      await handleRun({
        ...item.rawRecord,
        exec_position: 'EXECUTOR',
        ...(virtualDesk ? { open_virtual_desk: true } : {}),
      })
    }
    else {
      await runLocalFlow({ flow_id: item.id, wait: false })
      message.success(`已启动流程：${item.name}`)
      await refreshRunningState()
    }
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || `启动 ${item.name} 失败`)
  }
  finally {
    launchingId.value = ''
  }
}

async function onControlExec(execId: string, action: 'pause' | 'resume' | 'stop') {
  try {
    await controlLocalExecution(execId, action)
    await refreshRunningState()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '流程控制失败')
  }
}

onMounted(() => {
  loadCards()
  pollTimer = setInterval(refreshRunningState, 2500)
})

onBeforeUnmount(() => {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
})
</script>

<template>
  <div class="assistant-view flex flex-col gap-3 h-full overflow-hidden p-1">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <div class="flex items-center gap-2">
        <a-input-search
          v-model:value="keyword"
          allow-clear
          size="middle"
          style="width: 280px"
          placeholder="搜索应用名称、简介或快捷键..."
        />
        <a-button :loading="loading" @click="loadCards">
          刷新
        </a-button>
      </div>
      <div v-if="runningExecs.length > 0" class="flex items-center gap-2 bg-blue-50 dark:bg-blue-500/15 border border-blue-200 dark:border-blue-500/30 rounded-lg px-3 py-1.5 text-xs">
        <span class="inline-block w-2 h-2 rounded-full bg-blue-500 animate-pulse" />
        <span class="font-medium">
          运行中：{{ runningExecs[0].flow_id }} ({{ runningExecs[0].state === 'paused' ? '已暂停' : '执行中' }})
        </span>
        <a-button
          size="small"
          @click="onControlExec(runningExecs[0].execution_id, runningExecs[0].state === 'paused' ? 'resume' : 'pause')"
        >
          {{ runningExecs[0].state === 'paused' ? '继续' : '暂停' }}
        </a-button>
        <a-button
          size="small"
          danger
          @click="onControlExec(runningExecs[0].execution_id, 'stop')"
        >
          停止
        </a-button>
      </div>
    </div>

    <div class="flex-1 overflow-y-auto pr-1">
      <div v-if="!loading && filteredItems.length === 0" class="h-48 flex items-center justify-center text-gray-400 text-sm">
        暂无可一键运行的机器人应用
      </div>
      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-3">
        <div
          v-for="item in filteredItems"
          :key="item.id"
          class="rounded-xl border border-gray-200 dark:border-white/10 bg-white dark:bg-white/[0.04] p-4 flex flex-col justify-between gap-3 hover:shadow-md hover:border-blue-400/60 transition-all"
        >
          <div>
            <div class="flex items-start justify-between gap-2">
              <div class="font-semibold text-sm text-gray-900 dark:text-gray-100 truncate" :title="item.name">
                {{ item.name }}
              </div>
              <a-tag v-if="item.version" class="!mr-0 !text-[11px]" color="blue">
                {{ item.version }}
              </a-tag>
            </div>
            <div class="text-xs text-gray-500 dark:text-gray-400 mt-1.5 line-clamp-2 min-h-[32px]">
              {{ item.description }}
            </div>
            <div class="flex items-center flex-wrap gap-1.5 mt-2">
              <a-tag v-if="item.hotkey" color="purple" class="!mr-0 !text-[11px]">
                ⌨ {{ item.hotkey }}
              </a-tag>
              <a-tag
                v-if="findRunningExec(item.id)"
                :color="findRunningExec(item.id)?.state === 'paused' ? 'orange' : 'processing'"
                class="!mr-0 !text-[11px]"
              >
                {{ findRunningExec(item.id)?.state === 'paused' ? '已暂停' : '运行中' }}
              </a-tag>
              <span v-if="item.updateTime" class="text-[11px] text-gray-400">
                {{ item.updateTime }}
              </span>
            </div>
          </div>

          <div class="flex items-center gap-2 pt-2 border-t border-gray-100 dark:border-white/10">
            <a-button
              type="primary"
              class="flex-1"
              :loading="launchingId === item.id"
              @click="onQuickRun(item, false)"
            >
              ▶ 立即运行
            </a-button>
            <a-tooltip v-if="item.source === 'robot'" title="在画中画 / 虚拟桌面中静默运行">
              <a-button @click="onQuickRun(item, true)">
                画中画
              </a-button>
            </a-tooltip>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
