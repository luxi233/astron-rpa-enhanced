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
const newSheetName = ref('')
const newSheetHeaders = ref('列1,列2,列3')
const appendRowText = ref('')
const exportNotice = ref('')

function apiUrl(path: string) {
  return `${getBaseURL()}${path}`
}

const tableColumns = computed(() => {
  const cols = headers.value.length > 0
    ? headers.value
    : (rows.value[0]?.map((_, idx) => `Col_${idx + 1}`) || [])
  return [
    { title: '#', dataIndex: '__rowIndex', key: '__rowIndex', width: 52, fixed: 'left' as const },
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
    // 后端未启动时静默保持空态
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

async function handleCreateSheet() {
  const sname = newSheetName.value.trim()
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
    message.success(`已创建数据表：${sname}`)
    await loadSheets(sname)
  }
  catch (e: any) {
    message.error(e?.response?.data?.detail || '创建数据表失败')
  }
}

async function handleAppendRow() {
  if (!activeSheet.value) {
    message.warning('请先选择或创建一张数据表')
    return
  }
  const raw = appendRowText.value.trim()
  if (!raw)
    return
  let values: any[]
  try {
    if (raw.startsWith('[')) {
      values = JSON.parse(raw)
    }
    else {
      values = raw.split(/[,，]/).map(s => s.trim())
    }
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
    exportNotice.value = outPath ? `已导出：${outPath}` : 'CSV 导出成功'
    message.success(exportNotice.value)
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
    <div class="flex flex-wrap items-center justify-between gap-2">
      <div class="flex items-center gap-2 flex-wrap">
        <a-select
          v-model:value="activeSheet"
          size="small"
          style="width: 170px"
          placeholder="选择 DataBook 表"
          :options="sheets.map(s => ({ label: s.rows != null ? `${s.name} (${s.rows}行)` : s.name, value: s.name }))"
          @change="(val: any) => readSheet(String(val || ''))"
        />
        <a-button size="small" :loading="loading" @click="loadSheets()">
          刷新
        </a-button>
        <a-button size="small" :disabled="!activeSheet" @click="handleExportCsv">
          导出 CSV
        </a-button>
        <a-divider type="vertical" />
        <a-input
          v-model:value="newSheetName"
          size="small"
          style="width: 110px"
          placeholder="新表名"
          @press-enter="handleCreateSheet"
        />
        <a-input
          v-model:value="newSheetHeaders"
          size="small"
          style="width: 140px"
          placeholder="表头(逗号分隔)"
          @press-enter="handleCreateSheet"
        />
        <a-button size="small" type="primary" ghost @click="handleCreateSheet">
          新建表
        </a-button>
      </div>
      <div class="flex items-center gap-1">
        <a-input
          v-model:value="appendRowText"
          size="small"
          style="width: 180px"
          placeholder="追加行: 值1,值2 或 JSON"
          :disabled="!activeSheet"
          @press-enter="handleAppendRow"
        />
        <a-button size="small" :disabled="!activeSheet || !appendRowText.trim()" @click="handleAppendRow">
          追加
        </a-button>
      </div>
    </div>

    <div class="flex-1 overflow-hidden">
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
      <div v-else class="h-full flex items-center justify-center text-gray-400 text-xs">
        暂无实时数据表，运行流程写入 DataBook 或在上方输入表名新建。
      </div>
    </div>
  </div>
</template>
