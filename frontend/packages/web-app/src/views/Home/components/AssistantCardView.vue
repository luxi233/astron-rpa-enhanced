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

const AVATAR_GRADIENTS = [
  'linear-gradient(135deg, #e53935 0%, #f97316 100%)',
  'linear-gradient(135deg, #2563eb 0%, #0ea5e9 100%)',
  'linear-gradient(135deg, #16a34a 0%, #10b981 100%)',
  'linear-gradient(135deg, #ea580c 0%, #f59e0b 100%)',
  'linear-gradient(135deg, #db2777 0%, #e11d48 100%)',
  'linear-gradient(135deg, #475569 0%, #1e293b 100%)',
]

const loading = ref(false)
const keyword = ref('')
const filterMode = ref<'all' | 'running' | 'hotkey'>('all')
const items = ref<AssistantCardItem[]>([])
const hotkeyMap = ref<Record<string, string>>({})
const runningExecs = ref<LocalExecutionSnapshot[]>([])
const launchingId = ref('')
let pollTimer: ReturnType<typeof setInterval> | null = null

function getAvatarGradient(name: string) {
  let hash = 0
  for (let i = 0; i < name.length; i++)
    hash = (hash * 31 + name.charCodeAt(i)) >>> 0
  return AVATAR_GRADIENTS[hash % AVATAR_GRADIENTS.length]
}

function getAvatarInitial(name: string) {
  return (name || 'R').trim().slice(0, 1).toUpperCase()
}

function findRunningExec(flowId: string) {
  return runningExecs.value.find(
    e => !e.terminal && (e.flow_id === flowId || e.execution_id === flowId),
  )
}

const stats = computed(() => ({
  total: items.value.length,
  running: items.value.filter(it => Boolean(findRunningExec(it.id))).length,
  hotkeys: items.value.filter(it => Boolean(it.hotkey)).length,
}))

const filteredItems = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  return items.value.filter((it) => {
    if (filterMode.value === 'running' && !findRunningExec(it.id))
      return false
    if (filterMode.value === 'hotkey' && !it.hotkey)
      return false
    if (!kw)
      return true
    return (
      it.name.toLowerCase().includes(kw)
      || it.description.toLowerCase().includes(kw)
      || (it.hotkey || '').toLowerCase().includes(kw)
    )
  })
})

async function fetchHotkeys() {
  const map: Record<string, string> = {}
  const base = getBaseURL()
  try {
    const res = await axios.get(`${base}/scheduler/local-api/v1/triggers/hotkeys/list`)
    for (const hk of res.data?.hotkeys || []) {
      if (hk.enabled !== false && hk.flow_id && hk.hotkey)
        map[String(hk.flow_id)] = String(hk.hotkey)
    }
  }
  catch {}
  try {
    const res = await axios.post(`${base}/scheduler/local-api/v1/hotkeys/list`, {})
    for (const hk of res.data?.hotkeys || []) {
      if (hk.enabled !== false && hk.flow_id && hk.hotkey && !map[String(hk.flow_id)])
        map[String(hk.flow_id)] = String(hk.hotkey)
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
          description: rec.description || rec.remark || '点击下方按钮立即运行此自动化机器人',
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
          description: fl.description || '本地引擎自动化流程',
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
  <div class="assistant-view flex flex-col gap-3.5 h-full overflow-hidden px-3 pb-2">
    <!-- 顶部搜索、筛选与实时状态汇总栏 -->
    <div class="flex flex-wrap items-center justify-between gap-2.5">
      <div class="flex flex-wrap items-center gap-2">
        <a-input-search
          v-model:value="keyword"
          allow-clear
          size="middle"
          class="assistant-search"
          style="width: 260px"
          placeholder="搜索应用名称、描述或热键..."
        />
        <div class="inline-flex items-center p-0.5 rounded-lg bg-slate-900/[0.045] dark:bg-white/[0.06] text-xs">
          <button
            type="button"
            class="filter-chip"
            :class="filterMode === 'all' ? 'filter-chip-active' : ''"
            @click="filterMode = 'all'"
          >
            全部 <span class="opacity-65 ml-0.5">{{ stats.total }}</span>
          </button>
          <button
            type="button"
            class="filter-chip"
            :class="filterMode === 'running' ? 'filter-chip-active' : ''"
            @click="filterMode = 'running'"
          >
            运行中 <span class="opacity-65 ml-0.5">{{ stats.running }}</span>
          </button>
          <button
            type="button"
            class="filter-chip"
            :class="filterMode === 'hotkey' ? 'filter-chip-active' : ''"
            @click="filterMode = 'hotkey'"
          >
            有热键 <span class="opacity-65 ml-0.5">{{ stats.hotkeys }}</span>
          </button>
        </div>
        <a-button size="small" :loading="loading" @click="loadCards">
          刷新
        </a-button>
      </div>

      <!-- 全局运行中实时控制胶囊 -->
      <div
        v-if="runningExecs.length > 0"
        class="flex items-center gap-2 rounded-lg px-3 py-1.5 text-xs bg-emerald-50/90 dark:bg-emerald-500/15 border border-emerald-200/80 dark:border-emerald-400/30"
      >
        <span
          class="inline-block w-2 h-2 rounded-full"
          :class="runningExecs[0].state === 'paused' ? 'bg-amber-500' : 'bg-emerald-500 animate-pulse'"
        />
        <span class="font-medium text-emerald-950 dark:text-emerald-100 max-w-[200px] truncate">
          {{ runningExecs[0].flow_id }} · {{ runningExecs[0].state === 'paused' ? '已暂停' : '执行中' }}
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

    <!-- 卡片网格 -->
    <div class="flex-1 overflow-y-auto pr-1">
      <div
        v-if="!loading && filteredItems.length === 0"
        class="h-56 flex flex-col items-center justify-center gap-2 text-slate-400 text-sm rounded-2xl border border-dashed border-slate-200 dark:border-white/10"
      >
        <div class="text-2xl opacity-60">
          ⚡
        </div>
        <div>{{ keyword || filterMode !== 'all' ? '未找到符合条件的自动化应用' : '暂无可一键运行的机器人应用' }}</div>
        <a-button
          v-if="keyword || filterMode !== 'all'"
          size="small"
          type="link"
          @click="() => { keyword = ''; filterMode = 'all' }"
        >
          重置筛选条件
        </a-button>
      </div>

      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-3.5 pb-2">
        <div
          v-for="item in filteredItems"
          :key="item.id"
          class="assistant-card astron-glass-card rounded-2xl p-4 flex flex-col justify-between gap-3.5"
          :class="findRunningExec(item.id) ? 'assistant-card-running' : ''"
        >
          <div>
            <div class="flex items-start gap-3">
              <div
                class="w-10 h-10 rounded-xl shrink-0 flex items-center justify-center text-white font-bold text-base shadow-sm select-none"
                :style="{ background: getAvatarGradient(item.name) }"
              >
                {{ getAvatarInitial(item.name) }}
              </div>
              <div class="min-w-0 flex-1">
                <div class="flex items-center justify-between gap-1.5">
                  <div class="font-semibold text-[14px] text-slate-900 dark:text-slate-100 truncate" :title="item.name">
                    {{ item.name }}
                  </div>
                  <span
                    v-if="item.version"
                    class="shrink-0 px-1.5 py-0.5 rounded text-[10px] font-semibold bg-slate-100 text-slate-600 dark:bg-white/10 dark:text-slate-300"
                  >
                    {{ item.version }}
                  </span>
                </div>
                <div class="text-xs text-slate-500 dark:text-slate-400 mt-1 line-clamp-2 min-h-[32px] leading-relaxed">
                  {{ item.description }}
                </div>
              </div>
            </div>

            <!-- 状态与热键元信息 -->
            <div class="flex items-center flex-wrap gap-1.5 mt-3">
              <span
                v-if="item.hotkey"
                class="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] font-medium bg-red-50 text-[#d92d20] dark:bg-red-500/15 dark:text-red-300 border border-red-200/70 dark:border-red-500/25"
              >
                ⌨ {{ item.hotkey }}
              </span>
              <span
                v-if="findRunningExec(item.id)"
                class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[11px] font-medium"
                :class="findRunningExec(item.id)?.state === 'paused'
                  ? 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
                  : 'bg-sky-500/15 text-sky-700 dark:text-sky-300'"
              >
                <span
                  class="w-1.5 h-1.5 rounded-full"
                  :class="findRunningExec(item.id)?.state === 'paused' ? 'bg-amber-500' : 'bg-sky-500 animate-ping'"
                />
                {{ findRunningExec(item.id)?.state === 'paused' ? '已暂停' : (findRunningExec(item.id)?.current_step || '运行中') }}
              </span>
              <span v-else-if="item.updateTime" class="text-[11px] text-slate-400 ml-auto">
                {{ item.updateTime }}
              </span>
            </div>
          </div>

          <!-- 卡片操作区：运行态直接原位控制，空闲态一键运行 -->
          <div class="flex items-center gap-2 pt-2.5 border-t border-slate-100 dark:border-white/10">
            <template v-if="findRunningExec(item.id)">
              <a-button
                class="flex-1 !rounded-lg"
                @click="onControlExec(findRunningExec(item.id)!.execution_id, findRunningExec(item.id)!.state === 'paused' ? 'resume' : 'pause')"
              >
                {{ findRunningExec(item.id)?.state === 'paused' ? '▶ 继续执行' : '⏸ 暂停' }}
              </a-button>
              <a-button
                danger
                class="!rounded-lg"
                @click="onControlExec(findRunningExec(item.id)!.execution_id, 'stop')"
              >
                ⏹ 停止
              </a-button>
            </template>
            <template v-else>
              <a-button
                type="primary"
                class="flex-1 run-cta-btn !rounded-lg"
                :loading="launchingId === item.id"
                @click="onQuickRun(item, false)"
              >
                ▶ 立即运行
              </a-button>
              <a-tooltip v-if="item.source === 'robot'" title="在画中画 / 独立虚拟桌面静默运行，不干扰当前键鼠">
                <a-button class="!rounded-lg" @click="onQuickRun(item, true)">
                  画中画
                </a-button>
              </a-tooltip>
            </template>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style lang="scss" scoped>
.filter-chip {
  border: none;
  background: transparent;
  padding: 4px 10px;
  border-radius: 6px;
  color: rgba(15, 23, 42, 0.65);
  cursor: pointer;
  font-weight: 500;
  transition: all 0.16s ease;
}

.filter-chip-active {
  background: #ffffff;
  color: #e53935;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.08);
}

:global(.dark) .filter-chip {
  color: rgba(255, 255, 255, 0.65);
}

:global(.dark) .filter-chip-active {
  background: rgba(240, 82, 82, 0.2);
  color: #fecaca;
}

.assistant-card {
  &:hover {
    transform: translateY(-2px);
    border-color: rgba(229, 57, 53, 0.35);
    box-shadow: 0 10px 24px -10px rgba(229, 57, 53, 0.16), 0 2px 6px rgba(15, 23, 42, 0.04);
  }
}

.assistant-card-running {
  border-color: rgba(22, 163, 74, 0.55) !important;
  box-shadow: 0 0 0 2px rgba(22, 163, 74, 0.12), 0 8px 20px -10px rgba(22, 163, 74, 0.25);
}

.run-cta-btn {
  border: none;
  background: #16a34a;
  box-shadow: 0 2px 8px -2px rgba(22, 163, 74, 0.42);
  &:hover {
    background: #15803d !important;
  }
}
</style>
