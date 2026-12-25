<script setup lang="ts">
import { message } from 'ant-design-vue'
import axios from 'axios'
import { reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { getBaseURL } from '@/api/http/env'
import { useProcessStore } from '@/stores/useProcessStore'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ (e: 'update:open', v: boolean): void }>()

const route = useRoute()
const processStore = useProcessStore()

const loading = ref(false)
const resultPath = ref('')
const form = reactive({
  appName: '',
  compileExe: true,
  autoRun: true,
  finishExit: false,
  runAsAdmin: false,
  port: 18080,
})

watch(() => props.open, (v) => {
  if (v) {
    resultPath.value = ''
    form.appName = String((processStore as any)?.project?.name || route.query?.projectName || 'AstronFlow')
  }
})

async function handleExport() {
  const projectId = String(route.query?.projectId || (processStore as any)?.project?.id || '')
  if (!projectId) {
    message.warning('未找到当前工程 ID，请先保存流程')
    return
  }
  loading.value = true
  resultPath.value = ''
  try {
    const base = getBaseURL()
    const res = await axios.post(
      `${base}/scheduler/local-api/v1/offline/projects/${encodeURIComponent(projectId)}/package-exe`,
      {
        appName: form.appName.trim() || projectId,
        port: form.port,
        compileExe: form.compileExe,
        runAsAdmin: form.runAsAdmin,
        autoRun: form.autoRun,
        finishExit: form.finishExit,
      },
      { timeout: 120000 },
    )
    const pkg = res.data?.package || res.data?.data || {}
    resultPath.value = pkg.exe_path || pkg.output_dir || pkg.bundle_dir || JSON.stringify(pkg)
    message.success('独立 EXE 导出成功！')
  }
  catch (err: any) {
    const detail = err?.response?.data?.detail || err?.message || '导出失败'
    message.error(`导出失败：${detail}`)
  }
  finally {
    loading.value = false
  }
}
</script>

<template>
  <a-modal
    :open="open"
    title="导出独立 EXE 应用"
    :confirm-loading="loading"
    ok-text="开始导出"
    cancel-text="关闭"
    @ok="handleExport"
    @cancel="emit('update:open', false)"
  >
    <a-form layout="vertical" class="mt-2">
      <a-form-item label="导出应用名称">
        <a-input v-model:value="form.appName" placeholder="例如：日报自动汇总" />
      </a-form-item>
      <div class="grid grid-cols-2 gap-3">
        <a-checkbox v-model:checked="form.compileExe">
          编译为独立 .exe 文件
        </a-checkbox>
        <a-checkbox v-model:checked="form.autoRun">
          双击启动后自动执行
        </a-checkbox>
        <a-checkbox v-model:checked="form.finishExit">
          执行完成后自动退出
        </a-checkbox>
        <a-checkbox v-model:checked="form.runAsAdmin">
          以管理员权限运行
        </a-checkbox>
      </div>
      <a-alert
        v-if="resultPath"
        type="success"
        show-icon
        class="mt-4"
        message="导出完成"
        :description="`输出路径：${resultPath}`"
      />
    </a-form>
  </a-modal>
</template>
