<script setup lang="ts">
import { message } from 'ant-design-vue'
import axios from 'axios'
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

import { getBaseURL } from '@/api/http/env'

const props = defineProps<{ height: number }>()
const route = useRoute()

interface DiagnosticRecord {
  record_id: string
  execution_id?: string
  flow_id?: string
  step_id?: string
  category?: string
  error_message?: string
  resolved?: boolean
  created_at?: string | number
  variables?: Record<string, any>
  suggestion?: string
}

const loading = ref(false)
const translating = ref(false)
const repairing = ref(false)
const records = ref<DiagnosticRecord[]>([])
const filterStatus = ref<'all' | 'open' | 'resolved'>('all')
const selectedId = ref('')
const quickErrorInput = ref('')
const translationResult = ref<Record<string, any> | null>(null)
const repairResult = ref<Record<string, any> | null>(null)

function apiUrl(path: string) {
  return `${getBaseURL()}${path}`
}

const filteredRecords = computed(() => {
  if (filterStatus.value === 'open')
    return records.value.filter(r => !r.resolved)
  if (filterStatus.value === 'resolved')
    return records.value.filter(r => r.resolved)
  return records.value
})

const selectedRecord = computed(() =>
  records.value.find(r => r.record_id === selectedId.value) || null,
)

const bodyHeight = computed(() => Math.max(90, props.height - 48))

async function loadRecords() {
  loading.value = true
  try {
    const res = await axios.get(apiUrl('/scheduler/local-api/v1/diagnostics/list'))
    records.value = res.data?.records || res.data?.items || []
    if (!selectedId.value && records.value.length > 0)
      await selectRecord(records.value[0])
  }
  catch {
    records.value = []
  }
  finally {
    loading.value = false
  }
}

async function selectRecord(rec: DiagnosticRecord) {
  selectedId.value = rec.record_id
  repairResult.value = null
  if (rec.error_message)
    await translateErrorText(rec.error_message)
  else
    translationResult.value = null
}

async function translateErrorText(rawText?: string) {
  const errText = (rawText ?? quickErrorInput.value).trim()
  if (!errText) {
    message.warning('请输入或选择一条异常报错信息')
    return
  }
  translating.value = true
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/diagnostics/translate-error'), {
      error_text: errText,
    })
    translationResult.value = res.data || null
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '中文报错翻译失败')
  }
  finally {
    translating.value = false
  }
}

async function handleAiRepair() {
  const errMsg = selectedRecord.value?.error_message || quickErrorInput.value.trim()
  if (!errMsg) {
    message.warning('请先选择一条失败记录或输入报错内容')
    return
  }
  repairing.value = true
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/copilot/diagnose-repair'), {
      error_message: errMsg,
      failed_step_index: 0,
      nodes: [],
      flow_id: selectedRecord.value?.flow_id || String(route.query.projectId || ''),
    })
    repairResult.value = res.data || null
    message.success('已完成 AI 故障根因分析与修复方案生成')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || 'AI 诊断修复请求失败')
  }
  finally {
    repairing.value = false
  }
}

async function handleResolve(rec: DiagnosticRecord) {
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/diagnostics/resolve'), {
      record_id: rec.record_id,
      resolution_note: '已在编排器底部诊断面板确认修复',
    })
    message.success('已标记为已解决')
    await loadRecords()
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '状态更新失败')
  }
}

async function copyRepairText() {
  if (!repairResult.value)
    return
  const text = typeof repairResult.value === 'string'
    ? repairResult.value
    : JSON.stringify(repairResult.value, null, 2)
  try {
    await navigator.clipboard.writeText(text)
    message.success('已复制 AI 修复方案')
  }
  catch {
    message.warning('剪贴板写入受限，请手动选中复制')
  }
}

function trySampleError() {
  quickErrorInput.value = 'PermissionError: [WinError 5] Access is denied'
  translateErrorText(quickErrorInput.value)
}

onMounted(() => {
  loadRecords()
})
</script>

<template>
  <div class="diag-panel flex flex-col gap-2 px-1" :style="{ height: `${height}px` }">
    <div class="flex items-center justify-between gap-2 px-2 py-1.5 rounded-lg bg-slate-900/[0.03] dark:bg-white/[0.04] border border-slate-900/[0.06] dark:border-white/[0.08]">
      <div class="flex items-center gap-2 flex-1 min-w-0">
        <a-button size="small" :loading="loading" @click="loadRecords">
          刷新 ({{ records.length }})
        </a-button>
        <a-segmented
          v-model:value="filterStatus"
          size="small"
          :options="[
            { label: '全部', value: 'all' },
            { label: '待排查', value: 'open' },
            { label: '已解决', value: 'resolved' },
          ]"
        />
        <a-input
          v-model:value="quickErrorInput"
          size="small"
          class="max-w-[340px]"
          placeholder="粘贴任意 Python / COM / 元素报错一键中文翻译..."
          @press-enter="translateErrorText()"
        />
        <a-button size="small" :loading="translating" @click="translateErrorText()">
          中文归因
        </a-button>
        <a-button size="small" type="primary" :loading="repairing" @click="handleAiRepair">
          ✨ AI 修复建议
        </a-button>
      </div>
    </div>

    <div class="flex gap-2.5 overflow-hidden" :style="{ height: `${bodyHeight}px` }">
      <!-- 左侧：失败快照列表 -->
      <div class="w-[40%] h-full overflow-y-auto border border-slate-200/80 dark:border-white/10 rounded-xl p-1.5 flex flex-col gap-1.5 bg-slate-50/50 dark:bg-white/[0.02]">
        <div v-if="filteredRecords.length === 0" class="h-full flex flex-col items-center justify-center gap-1.5 text-slate-400 text-xs">
          <span>暂无匹配的运行失败诊断记录</span>
          <a-button size="small" type="link" @click="trySampleError">
            试一试报错中文归因翻译
          </a-button>
        </div>
        <div
          v-for="rec in filteredRecords"
          :key="rec.record_id"
          class="relative pl-3 pr-2.5 py-2 rounded-lg cursor-pointer border text-xs transition-all"
          :class="selectedId === rec.record_id
            ? 'border-indigo-400/70 bg-indigo-50/80 dark:bg-indigo-500/15 shadow-xs'
            : 'border-transparent bg-white/80 dark:bg-white/[0.03] hover:border-slate-300/70 dark:hover:border-white/15'"
          @click="selectRecord(rec)"
        >
          <span
            class="absolute left-0 top-2 bottom-2 w-1 rounded-r"
            :class="rec.resolved ? 'bg-emerald-500' : 'bg-rose-500'"
          />
          <div class="flex items-center justify-between gap-1">
            <span class="font-semibold text-slate-800 dark:text-slate-100 truncate">
              {{ rec.step_id || rec.flow_id || rec.record_id }}
            </span>
            <a-tag :color="rec.resolved ? 'green' : 'red'" class="!mr-0 !text-[10px]">
              {{ rec.resolved ? '已解决' : (rec.category || '待排查') }}
            </a-tag>
          </div>
          <div class="text-slate-500 dark:text-slate-300 truncate mt-0.5 font-mono text-[11px]">
            {{ rec.error_message || '无报错摘要' }}
          </div>
        </div>
      </div>

      <!-- 右侧：中文诊断 + AI 修复建议 -->
      <div class="flex-1 h-full overflow-y-auto border border-slate-200/80 dark:border-white/10 rounded-xl p-3 text-xs flex flex-col gap-2.5 bg-white/70 dark:bg-white/[0.02]">
        <div v-if="selectedRecord" class="flex items-center justify-between border-b border-slate-100 dark:border-white/10 pb-2">
          <div class="truncate">
            <span class="font-semibold text-slate-900 dark:text-slate-100">步骤：{{ selectedRecord.step_id || '-' }}</span>
            <span class="ml-2 text-slate-400 font-mono text-[11px]">执行 ID: {{ selectedRecord.execution_id || '-' }}</span>
          </div>
          <a-button
            v-if="!selectedRecord.resolved"
            size="small"
            type="primary"
            ghost
            @click="handleResolve(selectedRecord)"
          >
            标记已解决
          </a-button>
        </div>

        <div v-if="translationResult" class="rounded-xl bg-amber-50/90 dark:bg-amber-500/10 border border-amber-200/80 dark:border-amber-500/30 p-2.5">
          <div class="font-semibold text-amber-800 dark:text-amber-300 mb-1 flex items-center gap-1.5">
            <span>🩺 中文报错归因</span>
            <span class="px-1.5 py-0.5 rounded text-[10px] bg-amber-500/15">
              {{ translationResult.category || translationResult.error_type || '异常分析' }}
            </span>
          </div>
          <div class="text-slate-700 dark:text-slate-200 leading-relaxed">
            {{ translationResult.zh_message || translationResult.summary || translationResult.explanation || JSON.stringify(translationResult) }}
          </div>
          <div
            v-if="translationResult.suggestion || translationResult.action"
            class="mt-1.5 px-2 py-1 rounded-lg bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
          >
            💡 排查建议：{{ translationResult.suggestion || translationResult.action }}
          </div>
        </div>

        <div v-if="repairResult" class="rounded-xl bg-indigo-50/85 dark:bg-indigo-500/10 border border-indigo-200/80 dark:border-indigo-500/30 p-2.5">
          <div class="flex items-center justify-between mb-1.5">
            <span class="font-semibold text-indigo-800 dark:text-indigo-300">✨ AI 闭环修复方案</span>
            <a-button size="small" type="link" @click="copyRepairText">
              复制方案
            </a-button>
          </div>
          <pre class="whitespace-pre-wrap break-all text-[11px] m-0 font-mono text-slate-700 dark:text-slate-200 leading-relaxed">{{ typeof repairResult === 'string' ? repairResult : JSON.stringify(repairResult, null, 2) }}</pre>
        </div>

        <div v-if="selectedRecord?.variables && Object.keys(selectedRecord.variables).length > 0" class="rounded-xl bg-slate-50 dark:bg-white/[0.04] border border-slate-200/70 dark:border-white/10 p-2.5">
          <div class="font-semibold text-slate-700 dark:text-slate-200 mb-1">
            🔍 现场变量快照（敏感密钥已自动脱敏）
          </div>
          <pre class="whitespace-pre-wrap break-all text-[11px] m-0 font-mono text-slate-600 dark:text-slate-300">{{ JSON.stringify(selectedRecord.variables, null, 2) }}</pre>
        </div>

        <div v-if="!selectedRecord && !translationResult && !repairResult" class="h-full flex items-center justify-center text-slate-400">
          点击左侧失败记录查看中文归因与脱敏变量快照，或在顶部粘贴任意异常直接分析。
        </div>
      </div>
    </div>
  </div>
</template>
