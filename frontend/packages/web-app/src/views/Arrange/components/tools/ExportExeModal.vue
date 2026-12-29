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
const preflightLoading = ref(false)
const shareLoading = ref(false)
const resultPath = ref('')
const resultWarning = ref('')
const resultMode = ref('')
const preflightReport = ref<any>(null)
const form = reactive({
  appName: '',
  outputDir: '',
  compileExe: true,
  singleFile: true,
  hideExeSource: false,
  bundleRuntime: false,
  autoRun: true,
  finishExit: false,
  closeAsk: false,
  runAsAdmin: false,
  port: 18080,
  delaySeconds: 0,
  updateUrl: '',
  hideShareSource: true,
})

watch(() => props.open, (v) => {
  if (v) {
    resultPath.value = ''
    resultWarning.value = ''
    resultMode.value = ''
    preflightReport.value = null
    form.appName = String((processStore as any)?.project?.name || route.query?.projectName || 'AstronFlow')
  }
})

function currentProjectId(): string {
  return String(route.query?.projectId || (processStore as any)?.project?.id || '')
}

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

async function handlePreflight() {
  const projectId = currentProjectId()
  if (!projectId) {
    message.warning('未找到当前工程 ID，请先保存流程')
    return
  }
  preflightLoading.value = true
  try {
    const res = await axios.post(`${getBaseURL()}/scheduler/local-api/v1/flows/package/preflight`, {
      flow_id: projectId,
    })
    preflightReport.value = res.data?.preflight || res.data || null
    message.success('依赖预检完成')
  }
  catch (err: any) {
    message.warning(err?.response?.data?.detail || '离线工程未导入 Runner 仓库，将在导出时自动执行依赖扫描')
  }
  finally {
    preflightLoading.value = false
  }
}

async function handleExportShare() {
  const projectId = currentProjectId()
  if (!projectId) {
    message.warning('未找到当前工程 ID，请先保存流程')
    return
  }
  shareLoading.value = true
  try {
    const res = await axios.post(`${getBaseURL()}/scheduler/local-api/v1/flows/share/export`, {
      flow_id: projectId,
      hide_source: form.hideShareSource,
    })
    const out = res.data?.share?.archive_path || res.data?.share?.path || JSON.stringify(res.data?.share || {})
    resultPath.value = String(out)
    resultWarning.value = ''
    resultMode.value = 'share_archive'
    message.success('已导出 .astron 便携分享包')
  }
  catch (err: any) {
    message.error(err?.response?.data?.detail || '导出分享包失败')
  }
  finally {
    shareLoading.value = false
  }
}

async function handleExport() {
  const projectId = currentProjectId()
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
        delaySeconds: form.delaySeconds,
        updateUrl: form.updateUrl.trim() || '',
        compileExe: form.compileExe,
        singleFile: form.singleFile,
        hideSource: form.hideExeSource,
        bundleRuntime: form.bundleRuntime,
        runAsAdmin: form.runAsAdmin,
        autoRun: form.autoRun,
        finishExit: form.finishExit,
        closeAsk: form.closeAsk,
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
      const okTip = pkg.packaging_mode === 'single_file_pe_overlay'
        ? '单文件独立 EXE 导出成功！'
        : (pkg.packaging_mode === 'prebuilt_host_reuse' ? '独立 EXE 极速导出成功！' : '独立 EXE 导出成功！')
      message.success(okTip)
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
    title="导出独立 EXE / 加密分享包"
    width="640px"
    :confirm-loading="loading"
    ok-text="开始导出 EXE"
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
      <div class="grid grid-cols-3 gap-2 mb-3">
        <a-form-item label="内置 HTTP 服务端口" class="mb-0">
          <a-input-number v-model:value="form.port" :min="1024" :max="65535" style="width: 100%" />
        </a-form-item>
        <a-form-item label="启动延时（秒）" class="mb-0">
          <a-input-number v-model:value="form.delaySeconds" :min="0" :max="3600" style="width: 100%" />
        </a-form-item>
        <a-form-item label="热更新 Manifest URL" class="mb-0">
          <a-input v-model:value="form.updateUrl" placeholder="可选：https://.../manifest.json" />
        </a-form-item>
      </div>
      <div class="grid grid-cols-2 gap-2.5">
        <a-checkbox v-model:checked="form.compileExe">
          生成可直接双击运行的 .exe（内置本地 HTTP API）
        </a-checkbox>
        <a-checkbox v-model:checked="form.singleFile" :disabled="!form.compileExe">
          打包为单一 .exe 文件（不散落多余文件）
        </a-checkbox>
        <a-checkbox v-model:checked="form.hideExeSource" :disabled="!form.compileExe || !form.singleFile">
          EXE 内嵌隐藏源码（编译为 .pyc 字节码）
        </a-checkbox>
        <a-checkbox v-model:checked="form.bundleRuntime">
          携带独立运行环境（AST 智能裁剪，跨机离线运行）
        </a-checkbox>
        <a-checkbox v-model:checked="form.autoRun">
          双击启动后自动执行
        </a-checkbox>
        <a-checkbox v-model:checked="form.finishExit">
          执行完成后自动退出
        </a-checkbox>
        <a-checkbox v-model:checked="form.runAsAdmin">
          以管理员权限运行（自动生成 UAC 清单）
        </a-checkbox>
        <a-checkbox v-model:checked="form.closeAsk">
          关闭窗口前二次确认（防误关值守任务）
        </a-checkbox>
        <a-checkbox v-model:checked="form.hideShareSource">
          分享包隐藏源码（编译为 .pyc）
        </a-checkbox>
      </div>
      <div class="flex items-center gap-2 mt-3 pt-2 border-t">
        <a-button size="small" :loading="preflightLoading" @click="handlePreflight">
          依赖预检
        </a-button>
        <a-button size="small" :loading="shareLoading" @click="handleExportShare">
          导出 .astron 分享包
        </a-button>
        <span v-if="preflightReport" class="text-xs text-gray-500">
          浏览器：{{ preflightReport.uses_browser ? '需要' : '无需' }} · 缺失包：{{ (preflightReport.missing_packages || []).length }}
        </span>
      </div>
      <a-alert
        v-if="resultPath"
        :type="resultWarning ? 'warning' : 'success'"
        show-icon
        class="mt-4"
        :message="resultWarning ? '已生成独立打包工程' : (resultMode === 'share_archive' ? '分享包导出完成' : (resultMode === 'single_file_pe_overlay' ? '导出完成（单文件独立 EXE，双击即用）' : (resultMode === 'prebuilt_host_reuse' ? '导出完成（预编译宿主极速封装 + 内置 HTTP API）' : '导出完成')))"
        :description="resultWarning ? `${resultWarning} 输出路径：${resultPath}` : `输出路径：${resultPath}`"
      />
    </a-form>
  </a-modal>
</template>
