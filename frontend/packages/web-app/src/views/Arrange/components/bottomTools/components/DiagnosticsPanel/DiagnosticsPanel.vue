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
const selectedId = ref('')
const quickErrorInput = ref('')
const translationResult = ref<Record<string, any> | null>(null)
const repairResult = ref<Record<string, any> | null>(null)

function apiUrl(path: string) {
  return `${getBaseURL()}${path}`
}

const selectedRecord = computed(() =>
  records.value.find(r => r.record_id === selectedId.value) || null,
)

const bodyHeight = computed(() => Math.max(90, props.height - 44))

async function loadRecords() {
  loading.value = true
  try {
    const res = await axios.get(apiUrl('/scheduler/local-api/v1/diagnostics/list'))
    records.value = res.data?.records || res.data?.items || []
    if (!selectedId.value && records.value.length > 0) {
      await selectRecord(records.value[0])
    }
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
  if (rec.error_message) {
    await translateErrorText(rec.error_message)
  }
  else {
    translationResult.value = null
  }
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

onMounted(() => {
  loadRecords()
})
</script>

<template>
  <div class="diag-panel flex flex-col gap-2 px-1" :style="{ height: `${height}px` }">
    <div class="flex items-center justify-between gap-2">
      <div class="flex items-center gap-2 flex-1 min-w-0">
        <a-button size="small" :loading="loading" @click="loadRecords">
          刷新诊断 ({{ records.length }})
        </a-button>
        <a-input
          v-model:value="quickErrorInput"
          size="small"
          class="max-w-[380px]"
          placeholder="粘贴任意 Python/COM/元素报错，一键中文归因..."
          @press-enter="translateErrorText()"
        />
        <a-button size="small" :loading="translating" @click="translateErrorText()">
          中文归因
        </a-button>
        <a-button size="small" type="primary" :loading="repairing" @click="handleAiRepair">
          一键 AI 修复建议
        </a-button>
      </div>
    </div>

    <div class="flex gap-2 overflow-hidden" :style="{ height: `${bodyHeight}px` }">
      <!-- 左侧：失败快照列表 -->
      <div class="w-[42%] h-full overflow-y-auto border border-gray-200 dark:border-white/10 rounded p-1.5 flex flex-col gap-1">
        <div v-if="records.length === 0" class="h-full flex items-center justify-center text-gray-400 text-xs">
          暂无运行失败诊断记录
        </div>
        <div
          v-for="rec in records"
          :key="rec.record_id"
          class="p-2 rounded cursor-pointer border text-xs transition-colors"
          :class="selectedId === rec.record_id
            ? 'border-blue-500 bg-blue-50/70 dark:bg-blue-500/15'
            : 'border-transparent hover:bg-gray-100 dark:hover:bg-white/5'"
          @click="selectRecord(rec)"
        >
          <div class="flex items-center justify-between gap-1">
            <span class="font-medium truncate">{{ rec.step_id || rec.flow_id || rec.record_id }}</span>
            <a-tag :color="rec.resolved ? 'green' : 'red'" class="!mr-0 !text-[10px]">
              {{ rec.resolved ? '已解决' : (rec.category || '待排查') }}
            </a-tag>
          </div>
          <div class="text-gray-500 dark:text-gray-300 truncate mt-0.5">
            {{ rec.error_message || '无报错摘要' }}
          </div>
        </div>
      </div>

      <!-- 右侧：中文诊断 + AI 修复建议 -->
      <div class="flex-1 h-full overflow-y-auto border border-gray-200 dark:border-white/10 rounded p-2 text-xs flex flex-col gap-2">
        <div v-if="selectedRecord" class="flex items-center justify-between border-b border-gray-100 dark:border-white/10 pb-1.5">
          <div class="truncate">
            <span class="font-semibold">步骤：{{ selectedRecord.step_id || '-' }}</span>
            <span class="ml-2 text-gray-400">执行 ID: {{ selectedRecord.execution_id || '-' }}</span>
          </div>
          <a-button
            v-if="!selectedRecord.resolved"
            size="small"
            type="link"
            @click="handleResolve(selectedRecord)"
          >
            标记已解决
          </a-button>
        </div>

        <div v-if="translationResult" class="rounded bg-amber-50/80 dark:bg-amber-500/10 border border-amber-200 dark:border-amber-500/30 p-2">
          <div class="font-semibold text-amber-800 dark:text-amber-300 mb-1">
            中文诊断翻译 · {{ translationResult.category || translationResult.error_type || '异常归因' }}
          </div>
          <div class="text-gray-700 dark:text-gray-200">
            {{ translationResult.zh_message || translationResult.summary || translationResult.explanation || JSON.stringify(translationResult) }}
          </div>
          <div v-if="translationResult.suggestion || translationResult.action" class="mt-1 text-emerald-700 dark:text-emerald-300">
            建议：{{ translationResult.suggestion || translationResult.action }}
          </div>
        </div>

        <div v-if="repairResult" class="rounded bg-blue-50/80 dark:bg-blue-500/10 border border-blue-200 dark:border-blue-500/30 p-2">
          <div class="font-semibold text-blue-800 dark:text-blue-300 mb-1">
            AI 闭环修复建议
          </div>
          <pre class="whitespace-pre-wrap break-all text-[11px] m-0 font-mono">{{ typeof repairResult === 'string' ? repairResult : JSON.stringify(repairResult, null, 2) }}</pre>
        </div>

        <div v-if="selectedRecord?.variables && Object.keys(selectedRecord.variables).length > 0" class="rounded bg-gray-50 dark:bg-white/5 p-2">
          <div class="font-semibold mb-1">
            现场变量快照（敏感值已脱敏）
          </div>
          <pre class="whitespace-pre-wrap break-all text-[11px] m-0 font-mono">{{ JSON.stringify(selectedRecord.variables, null, 2) }}</pre>
        </div>

        <div v-if="!selectedRecord && !translationResult && !repairResult" class="h-full flex items-center justify-center text-gray-400">
          点击左侧失败记录查看中文诊断与脱敏现场变量，或粘贴报错直接分析。
        </div>
      </div>
    </div>
  </div>
</template>
