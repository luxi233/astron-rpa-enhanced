<script setup lang="ts">
import { message } from 'ant-design-vue'
import axios from 'axios'
import { reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { getBaseURL } from '@/api/http/env'
import { utilsManager } from '@/platform'
import { useProcessStore } from '@/stores/useProcessStore'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ (e: 'update:open', v: boolean): void }>()

const route = useRoute()
const processStore = useProcessStore()

const loading = ref(false)
const resultPath = ref('')
const resultWarning = ref('')
const resultMode = ref('')
const form = reactive({
  appName: '',
  outputDir: '',
  compileExe: true,
  bundleRuntime: false,
  autoRun: true,
  finishExit: false,
  runAsAdmin: false,
  port: 18080,
})

watch(() => props.open, (v) => {
  if (v) {
    resultPath.value = ''
    resultWarning.value = ''
    resultMode.value = ''
    form.appName = String((processStore as any)?.project?.name || route.query?.projectName || 'AstronFlow')
  }
})

async function handleSelectOutputDir() {
  try {
    const res = await utilsManager.showDialog({ file_type: 'folder' })
    if (Array.isArray(res) && res[0]) {
      form.outputDir = String(res[0])
    }
    else if (typeof res === 'string' && res) {
      form.outputDir = res
    }
  }
  catch {
    message.info('当前环境不支持系统文件夹弹窗，可直接手动输入保存路径（留空则使用默认目录）')
  }
}

async function handleExport() {
  const projectId = String(route.query?.projectId || (processStore as any)?.project?.id || '')
  if (!projectId) {
    message.warning('未找到当前工程 ID，请先保存流程')
    return
  }
  loading.value = true
  resultPath.value = ''
  resultWarning.value = ''
  try {
    const base = getBaseURL()
    const res = await axios.post(
      `${base}/scheduler/local-api/v1/offline/projects/${encodeURIComponent(projectId)}/package-exe`,
      {
        appName: form.appName.trim() || projectId,
        outputDir: form.outputDir.trim() || undefined,
        port: form.port,
        compileExe: form.compileExe,
        bundleRuntime: form.bundleRuntime,
        runAsAdmin: form.runAsAdmin,
        autoRun: form.autoRun,
        finishExit: form.finishExit,
      },
      { timeout: 300000 },
    )
    const pkg = res.data?.package || res.data?.data || {}
    resultPath.value = pkg.compiled_output || pkg.exe_path || pkg.bundle_dir || pkg.output_dir || JSON.stringify(pkg)
    resultWarning.value = pkg.warning || ''
    resultMode.value = pkg.packaging_mode || ''
    if (pkg.warning) {
      message.warning('已生成独立打包工程')
    }
    else {
      message.success(pkg.packaging_mode === 'prebuilt_host_reuse' ? '独立 EXE 极速导出成功！' : '独立 EXE 导出成功！')
    }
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
      <a-form-item label="保存位置（留空则保存到默认 packages 目录）">
        <a-input-group compact class="flex">
          <a-input
            v-model:value="form.outputDir"
            placeholder="点击右侧选择保存文件夹，或手动输入路径"
            allow-clear
          />
          <a-button @click="handleSelectOutputDir">
            选择文件夹
          </a-button>
        </a-input-group>
      </a-form-item>
      <div class="grid grid-cols-2 gap-3">
        <a-checkbox v-model:checked="form.compileExe">
          生成可直接双击运行的 .exe
        </a-checkbox>
        <a-checkbox v-model:checked="form.bundleRuntime">
          携带独立运行环境（跨电脑离线运行）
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
        :type="resultWarning ? 'warning' : 'success'"
        show-icon
        class="mt-4"
        :message="resultWarning ? '已生成独立打包工程' : (resultMode === 'prebuilt_host_reuse' ? '导出完成（预编译宿主极速封装）' : '导出完成')"
        :description="resultWarning ? `${resultWarning} 输出路径：${resultPath}` : `输出路径：${resultPath}`"
      />
    </a-form>
  </a-modal>
</template>
