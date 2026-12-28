<script setup lang="ts">
import { message } from 'ant-design-vue'
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { useProcessStore } from '@/stores/useProcessStore'

const open = defineModel<boolean>('open', { default: false })
const route = useRoute()
const processStore = useProcessStore()

const columns = ref<string[]>(['列1', '列2', '列3'])
const rows = ref<string[][]>([
  ['', '', ''],
  ['', '', ''],
])
const newColName = ref('')

const storageKey = computed(() => {
  const pid = String(route.query?.projectId || (processStore as any)?.project?.id || 'default')
  return `astron_builtin_datatable_${pid}`
})

function loadTable() {
  try {
    const raw = localStorage.getItem(storageKey.value)
    if (raw) {
      const parsed = JSON.parse(raw)
      if (Array.isArray(parsed?.columns) && parsed.columns.length > 0 && Array.isArray(parsed?.rows)) {
        columns.value = parsed.columns.map(String)
        rows.value = parsed.rows.map((r: any[]) => columns.value.map((_, i) => String(r?.[i] ?? '')))
        return
      }
    }
  }
  catch {
    // ignore storage errors
  }
  columns.value = ['列1', '列2', '列3']
  rows.value = [['', '', ''], ['', '', '']]
}

function saveTable() {
  try {
    localStorage.setItem(storageKey.value, JSON.stringify({ columns: columns.value, rows: rows.value }))
    message.success('内置数据表格已保存')
  }
  catch {
    message.warning('保存失败（本地存储受限）')
  }
}

function addRow() {
  rows.value.push(columns.value.map(() => ''))
}

function deleteRow(idx: number) {
  if (rows.value.length <= 1) {
    rows.value[0] = columns.value.map(() => '')
    return
  }
  rows.value.splice(idx, 1)
}

function addColumn() {
  const name = newColName.value.trim() || `列${columns.value.length + 1}`
  columns.value.push(name)
  rows.value.forEach(r => r.push(''))
  newColName.value = ''
}

function removeColumn(colIdx: number) {
  if (columns.value.length <= 1) {
    message.warning('至少保留 1 列')
    return
  }
  columns.value.splice(colIdx, 1)
  rows.value.forEach(r => r.splice(colIdx, 1))
}

function exportCsv() {
  const esc = (v: string) => (/[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v)
  const lines = [columns.value.map(esc).join(','), ...rows.value.map(r => r.map(esc).join(','))]
  const blob = new Blob([`\uFEFF${lines.join('\r\n')}`], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = 'astron_datatable.csv'
  a.click()
  URL.revokeObjectURL(url)
}

async function copyAsJson() {
  const records = rows.value.map((r) => {
    const obj: Record<string, string> = {}
    columns.value.forEach((c, i) => {
      obj[c] = r[i] ?? ''
    })
    return obj
  })
  try {
    await navigator.clipboard.writeText(JSON.stringify(records, null, 2))
    message.success('已复制 JSON 数据（可直接粘贴给 DataTable / BivarTable 指令）')
  }
  catch {
    message.warning('复制失败')
  }
}

watch(open, (visible) => {
  if (visible)
    loadTable()
})
</script>

<template>
  <a-modal
    v-model:open="open"
    title="内置数据表格（类似影刀数据表格，无需依赖本机 Excel）"
    width="860px"
    :footer="null"
  >
    <div class="flex flex-col gap-3">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex items-center gap-2">
          <a-button size="small" type="primary" @click="addRow">
            + 新增行
          </a-button>
          <a-input
            v-model:value="newColName"
            size="small"
            placeholder="新列名"
            style="width: 120px"
            @press-enter="addColumn"
          />
          <a-button size="small" @click="addColumn">
            + 新增列
          </a-button>
        </div>
        <div class="flex items-center gap-2">
          <a-button size="small" @click="copyAsJson">
            复制为 JSON
          </a-button>
          <a-button size="small" @click="exportCsv">
            导出 CSV
          </a-button>
          <a-button size="small" type="primary" @click="saveTable">
            保存表格
          </a-button>
        </div>
      </div>

      <div class="overflow-auto border rounded" style="max-height: 420px">
        <table class="w-full border-collapse text-xs">
          <thead>
            <tr class="bg-gray-100 dark:bg-white/10">
              <th class="border p-1.5 w-10 text-center">#</th>
              <th v-for="(col, cIdx) in columns" :key="cIdx" class="border p-1 min-w-[120px]">
                <div class="flex items-center gap-1">
                  <a-input v-model:value="columns[cIdx]" size="small" :bordered="false" class="font-medium" />
                  <a-button size="small" type="text" danger @click="removeColumn(cIdx)">
                    ×
                  </a-button>
                </div>
              </th>
              <th class="border p-1.5 w-14 text-center">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, rIdx) in rows" :key="rIdx">
              <td class="border p-1 text-center text-gray-500">{{ rIdx + 1 }}</td>
              <td v-for="(_, cIdx) in columns" :key="cIdx" class="border p-0.5">
                <a-input v-model:value="row[cIdx]" size="small" :bordered="false" />
              </td>
              <td class="border p-1 text-center">
                <a-button size="small" type="link" danger @click="deleteRow(rIdx)">
                  删
                </a-button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="text-xs text-gray-500">
        当前共 {{ rows.length }} 行 × {{ columns.length }} 列，按当前工程自动隔离持久化保存。
      </div>
    </div>
  </a-modal>
</template>
