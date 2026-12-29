<script setup lang="ts">
import { message } from 'ant-design-vue'
import axios from 'axios'
import { computed, onMounted, ref } from 'vue'

import { getBaseURL } from '@/api/http/env'

const props = defineProps<{ height: number }>()

interface SheetMeta {
  name: string
  rows?: number
  columns?: number
  headers?: string[]
}

const loading = ref(false)
const sheets = ref<SheetMeta[]>([])
const activeSheet = ref('')
const headers = ref<string[]>([])
const rows = ref<any[][]>([])
const createPopoverOpen = ref(false)
const newSheetName = ref('')
const newSheetHeaders = ref('序号,名称,状态')
const appendRowText = ref('')

function apiUrl(path: string) {
  return `${getBaseURL()}${path}`
}

const tableColumns = computed(() => {
  const cols = headers.value.length > 0
    ? headers.value
    : (rows.value[0]?.map((_, idx) => `Col_${idx + 1}`) || [])
  return [
    { title: '#', dataIndex: '__rowIndex', key: '__rowIndex', width: 48, fixed: 'left' as const },
    ...cols.map((h, idx) => ({
      title: String(h || `Col_${idx + 1}`),
      dataIndex: `c_${idx}`,
      key: `c_${idx}`,
      ellipsis: true,
    })),
  ]
})

const tableData = computed(() =>
  rows.value.map((r, rIdx) => {
    const rec: Record<string, any> = { key: rIdx, __rowIndex: rIdx + 1 }
    const arr = Array.isArray(r) ? r : [r]
    arr.forEach((cell, cIdx) => {
      rec[`c_${cIdx}`] = cell === null || cell === undefined ? '' : String(cell)
    })
    return rec
  }),
)

const scrollY = computed(() => Math.max(90, props.height - 96))

async function loadSheets(selectName?: string) {
  loading.value = true
  try {
    const res = await axios.get(apiUrl('/scheduler/local-api/v1/databook/sheets'))
    const raw = res.data?.sheets || []
    sheets.value = raw.map((item: any) =>
      typeof item === 'string'
        ? { name: item }
        : {
            name: item.name || item.sheet_name || String(item),
            rows: item.rows ?? item.row_count,
            columns: item.columns ?? item.col_count,
            headers: item.headers,
          },
    )
    const target = selectName || activeSheet.value || sheets.value[0]?.name || ''
    if (target && sheets.value.some(s => s.name === target)) {
      activeSheet.value = target
      await readSheet(target)
    }
    else {
      activeSheet.value = ''
      headers.value = []
      rows.value = []
    }
  }
  catch {
    sheets.value = []
  }
  finally {
    loading.value = false
  }
}

async function readSheet(sheetName: string) {
  if (!sheetName)
    return
  loading.value = true
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/databook/read'), {
      sheet_name: sheetName,
      limit: 200,
    })
    const data = res.data || {}
    headers.value = Array.isArray(data.headers) ? data.headers : []
    rows.value = Array.isArray(data.rows) ? data.rows : []
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || `读取数据表 ${sheetName} 失败`)
  }
  finally {
    loading.value = false
  }
}

async function handleCreateSheet(presetName?: string) {
  const sname = (presetName ?? newSheetName.value).trim()
  if (!sname) {
    message.warning('请输入新表名称')
    return
  }
  const hdrs = newSheetHeaders.value
    .split(/[,，]/)
    .map(s => s.trim())
    .filter(Boolean)
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/databook/create'), {
      sheet_name: sname,
      headers: hdrs.length ? hdrs : ['字段1', '字段2'],
    })
    newSheetName.value = ''
    createPopoverOpen.value = false
    message.success(`已创建数据表：${sname}`)
    await loadSheets(sname)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '创建数据表失败')
  }
}

async function handleAppendRow() {
  if (!activeSheet.value)
    return
  const raw = appendRowText.value.trim()
  if (!raw)
    return
  let values: any[]
  try {
    values = raw.startsWith('[') ? JSON.parse(raw) : raw.split(/[,，]/).map(s => s.trim())
  }
  catch {
    message.warning('行数据格式无效，请输入逗号分隔文本或 JSON 数组')
    return
  }
  try {
    await axios.post(apiUrl('/scheduler/local-api/v1/databook/append'), {
      sheet_name: activeSheet.value,
      values,
    })
    appendRowText.value = ''
    await readSheet(activeSheet.value)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '追加行失败')
  }
}

async function handleExportCsv() {
  if (!activeSheet.value)
    return
  try {
    const res = await axios.post(apiUrl('/scheduler/local-api/v1/databook/export'), {
      sheet_name: activeSheet.value,
      fmt: 'csv',
    })
    const outPath = res.data?.path || res.data?.output_path || ''
    message.success(outPath ? `已导出至：${outPath}` : 'CSV 导出成功')
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '导出 CSV 失败')
  }
}

onMounted(() => {
  loadSheets()
})
</script>

<template>
  <div class="databook-panel flex flex-col gap-2 px-1" :style="{ height: `${height}px` }">
    <div class="flex flex-wrap items-center justify-between gap-2 px-2 py-1.5 rounded-lg bg-slate-900/[0.03] dark:bg-white/[0.04] border border-slate-900/[0.06] dark:border-white/[0.08]">
      <div class="flex items-center gap-2 flex-wrap">
        <a-select
          v-model:value="activeSheet"
          size="small"
          style="width: 180px"
          placeholder="选择 DataBook 数据表"
          :options="sheets.map(s => ({ label: s.rows != null ? `${s.name} (${s.rows}行)` : s.name, value: s.name }))"
          @change="(val: any) => readSheet(String(val || ''))"
        />
        <span
          v-if="activeSheet"
          class="px-2 py-0.5 rounded-md text-[11px] bg-indigo-500/10 text-indigo-600 dark:text-indigo-300 font-medium"
        >
          {{ rows.length }} 行 × {{ headers.length || rows[0]?.length || 0 }} 列
        </span>
        <a-button size="small" :loading="loading" @click="loadSheets()">
          刷新
        </a-button>
        <a-popover v-model:open="createPopoverOpen" trigger="click" placement="bottomLeft" title="新建实时数据表">
          <template #content>
            <div class="flex flex-col gap-2 w-[230px]">
              <a-input v-model:value="newSheetName" size="small" placeholder="表名，如：Orders" @press-enter="handleCreateSheet()" />
              <a-input v-model:value="newSheetHeaders" size="small" placeholder="表头（逗号分隔）" @press-enter="handleCreateSheet()" />
              <a-button size="small" type="primary" block @click="handleCreateSheet()">
                确认创建
              </a-button>
            </div>
          </template>
          <a-button size="small" type="primary" ghost>
            + 新建表
          </a-button>
        </a-popover>
        <a-button size="small" :disabled="!activeSheet" @click="handleExportCsv">
          导出 CSV
        </a-button>
      </div>

      <div class="flex items-center gap-1.5">
        <a-input
          v-model:value="appendRowText"
          size="small"
          style="width: 210px"
          placeholder="快速追加行：值1,值2 或 JSON"
          :disabled="!activeSheet"
          @press-enter="handleAppendRow"
        />
        <a-button size="small" type="primary" :disabled="!activeSheet || !appendRowText.trim()" @click="handleAppendRow">
          追加
        </a-button>
      </div>
    </div>

    <div class="flex-1 overflow-hidden rounded-lg">
      <a-table
        v-if="activeSheet"
        size="small"
        bordered
        :loading="loading"
        :columns="tableColumns"
        :data-source="tableData"
        :pagination="false"
        :scroll="{ y: scrollY, x: 'max-content' }"
      />
      <div
        v-else
        class="h-full flex flex-col items-center justify-center gap-2 text-slate-400 text-xs rounded-xl border border-dashed border-slate-200 dark:border-white/10"
      >
        <div>暂无实时数据表，流程执行写入 DataBook 后将自动实时展示在此处</div>
        <a-button size="small" type="primary" ghost @click="handleCreateSheet('Sheet1')">
          + 立即创建默认表 Sheet1
        </a-button>
      </div>
    </div>
  </div>
</template>
