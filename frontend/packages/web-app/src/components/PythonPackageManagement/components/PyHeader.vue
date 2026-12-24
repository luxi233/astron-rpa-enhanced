<script setup lang="ts">
import { message } from 'ant-design-vue'
import { ref } from 'vue'

import { type DepsScanReport, scanDependenciesViaMcp } from '@/api/localApi'
import { useProcessStore } from '@/stores/useProcessStore'

import { useManagePython } from '../hooks/useManagePython'
import { pythonInstallModal } from '../modals'

const sidebarWide = defineModel('sidebarWide')
const processStore = useProcessStore()
const { installPackage } = useManagePython()

const scanning = ref(false)
const scanModalOpen = ref(false)
const scanReport = ref<DepsScanReport | null>(null)
const selectedMissing = ref<string[]>([])
const customScanPath = ref('')

async function runScan() {
  scanning.value = true
  try {
    const payload = customScanPath.value.trim()
      ? { target_path: customScanPath.value.trim() }
      : processStore.pyCodeText?.trim()
        ? { source_code: processStore.pyCodeText }
        : { target_path: '.' }
    const report = await scanDependenciesViaMcp(payload)
    if (!report) {
      message.warning('本地依赖扫描服务未就绪')
      return
    }
    scanReport.value = report
    selectedMissing.value = [...(report.missing_packages || [])]
    scanModalOpen.value = true
    if (report.missing_packages.length === 0) {
      message.success(`已扫描 ${report.scanned_files} 个文件，未发现缺失第三方依赖`)
    }
  }
  catch {
    message.error('自动扫描依赖失败')
  }
  finally {
    scanning.value = false
  }
}

function handleInstallSelected() {
  if (selectedMissing.value.length === 0) {
    message.warning('请先勾选需要安装的依赖包')
    return
  }
  for (const pkg of selectedMissing.value) {
    installPackage({
      packageName: pkg,
      packageVersion: '',
      mirror: '',
      output: '',
    })
  }
  message.success(`已提交 ${selectedMissing.value.length} 个缺失依赖的安装任务`)
  scanModalOpen.value = false
}
</script>

<template>
  <div class="pythonDependence_header flex items-center">
    <span
      class="python-header-title flex-1 text-[rgba(0, 0, 0, 0.85)] dark:text-[rgba(255,255,255,0.85)]"
    >
      Python包管理
    </span>
    <a-button size="small" type="link" :loading="scanning" @click="runScan">
      自动扫描
    </a-button>
    <div class="pythonDependence-right">
      <rpa-hint-icon
        name="python-package-plus"
        class="pythonDependence-plus"
        enable-hover-bg
        @click="pythonInstallModal.show()"
      >
        <template #suffix>
          {{ $t("newPythonPackage") }}
        </template>
      </rpa-hint-icon>
    </div>
    <rpa-hint-icon
      :name="sidebarWide ? 'sidebar-wide' : 'sidebar-narrow'"
      :title="sidebarWide ? '切换到窄版' : '切换到宽版'"
      enable-hover-bg
      width="16px"
      height="16px"
      @click="() => (sidebarWide = !sidebarWide)"
    />
  </div>

  <a-modal
    v-model:open="scanModalOpen"
    title="Python 依赖自动扫描与一键补装"
    :ok-text="selectedMissing.length > 0 ? `一键安装 (${selectedMissing.length})` : '确定'"
    cancel-text="关闭"
    @ok="selectedMissing.length > 0 ? handleInstallSelected() : (scanModalOpen = false)"
  >
    <div class="flex flex-col gap-3 text-xs">
      <div class="flex gap-2">
        <a-input
          v-model:value="customScanPath"
          size="small"
          placeholder="可选：指定扫描目录（留空则优先扫描当前代码模块）"
        />
        <a-button size="small" :loading="scanning" @click="runScan">
          重新扫描
        </a-button>
      </div>
      <div v-if="scanReport" class="flex flex-col gap-2">
        <div class="text-gray-500">
          已扫描 {{ scanReport.scanned_files }} 个源码文件，检测到 {{ scanReport.third_party_packages.length }} 个第三方依赖引用。
        </div>
        <div v-if="scanReport.missing_packages.length === 0" class="text-green-600">
          所有依赖均已安装，无需补装。
        </div>
        <div v-else class="flex flex-col gap-2">
          <div class="font-medium">
            勾选需要一键安装的缺失依赖包：
          </div>
          <a-checkbox-group
            v-model:value="selectedMissing"
            :options="scanReport.missing_packages"
          />
        </div>
      </div>
    </div>
  </a-modal>
</template>

<style lang="scss">
.pythonDependence_header {
  margin-bottom: 10px;
  gap: 10px;

  .python-header-title {
    height: 22px;
    font-size: 16px;
    font-weight: 600;
    line-height: 19px;
  }

  .pythonDependence-right {
    .pythonDependence-plus {
      height: 24px;
      font-size: 12px;
      font-weight: 400;
      line-height: 24px;
    }
  }
}

.ant-select-tree li .ant-select-tree-node-content-wrapper {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowarp;
}

.ant-select-tree li span.ant-select-tree-switcher {
  margin-top: -20px;
}

.ant-select-tree {
  padding: 2px 4px;
}

.ant-select-tree li {
  margin: 2px 0;
}
</style>
