<script setup lang="ts">
import { createReusableTemplate } from '@vueuse/core'
import { isFunction } from 'lodash-es'
import { computed, ref } from 'vue'

import useProjectDocStore from '@/stores/useProjectDocStore'
import { useRunningStore } from '@/stores/useRunningStore'
import type { ArrangeTools } from '@/views/Arrange/types/arrangeTools'
import { useAiCanvasBridge } from '@/views/Arrange/utils/aiCanvasPatch'

import ProjectName from '../../components/projectName/Index.vue'

import AiCanvasModal from './AiCanvasModal.vue'
import DataTableModal from './DataTableModal.vue'
import ExportExeModal from './ExportExeModal.vue'
import { useHotkey } from './hooks/useHotkey'
import { useToolsBack } from './hooks/useToolsBack'
import { useToolsCustomComp } from './hooks/useToolsCustomComp'
import { useToolsDataPick } from './hooks/useToolsDataPick'
import { useToolsDebug } from './hooks/useToolsDebug'
import { useToolsDebugContinue } from './hooks/useToolsDebugContinue'
import { useToolsDebugNextStep } from './hooks/useToolsDebugNextStep'
import { useToolsGroup } from './hooks/useToolsGroup'
import { useToolsMultiSelect } from './hooks/useToolsMultiSelect'
import { useToolsPublish } from './hooks/useToolsPublish'
import { useToolsRecorder } from './hooks/useToolsRecorder'
import { useToolsRedo } from './hooks/useToolsRedo'
import { useToolsRun } from './hooks/useToolsRun'
import { useToolsSave } from './hooks/useToolsSave'
import { useToolsStop } from './hooks/useToolsStop'
import { useToolsUndo } from './hooks/useToolsUndo'
import { useToolsUnGroup } from './hooks/useToolsUnGroup'
import StudioCopilotWizardModal from './StudioCopilotWizardModal.vue'
import ToolboxHubModal from './ToolboxHubModal.vue'

type CheckFn = boolean | ((data: { status: string, isBreak?: boolean, canUndo?: boolean, canRestore?: boolean }) => boolean)

function toolBtnFn(fn: CheckFn, data: { status: string, isBreak?: boolean, canUndo?: boolean, canRestore?: boolean }): boolean {
  return typeof fn === 'function' ? fn(data) : fn || false
}

// const toolsSaveTemplate = useToolsSaveTemplate()
// const toolsKeyManagement = useToolsKeyManagement()

const btnList = [
  useToolsSave(),
  useToolsBack(),
  useToolsPublish(),
  useToolsRun(),
  useToolsDebug(),
  useToolsDebugContinue(),
  useToolsDebugNextStep(),
  useToolsStop(),
  useToolsUndo(),
  useToolsRedo(),
  useToolsRecorder(),
  useToolsDataPick(),
  useToolsGroup(),
  useToolsUnGroup(),
  useToolsMultiSelect(),
  useToolsCustomComp(),
]

const [
  toolsSave,
  toolsBack,
  toolsPublish,
  toolsRun,
  toolDebug,
  toolDebugContinue,
  toolDebugNextStep,
  toolStop,
  toolsUndo,
  toolsRedo,
  toolsRecorder,
  toolsDataPick,
  toolsGroup,
  toolsUnGroup,
  toolsMultiSelect,
  toolsCustomComp,
] = btnList.map(tool => getComputedTool(tool))

function getComputedTool(tool: ArrangeTools) {
  return computed(() => {
    const runningStatus = useRunningStore().running
    const isBreak = useRunningStore().debugData?.is_break || false
    const canUndo = useProjectDocStore().canUndo || false
    const canRestore = useProjectDocStore().canRestore || false
    return {
      ...tool,
      show: toolBtnFn(tool.show, { status: runningStatus }),
      disable: toolBtnFn(tool.disable, { status: runningStatus, isBreak, canUndo, canRestore }),
    }
  })
}

function toolItemFn(item: ArrangeTools) {
  const runningStatus = useRunningStore().running
  const isBreak = useRunningStore().debugData?.is_break || false
  const canUndo = useProjectDocStore().canUndo || false
  const canRestore = useProjectDocStore().canRestore || false

  const bol = isFunction(item.validateFn)
    ? item.validateFn({
        disable: toolBtnFn(item.disable, { status: runningStatus, isBreak, canUndo, canRestore }),
        show: toolBtnFn(item.show, { status: runningStatus }),
      })
    : true

  bol && item.clickFn?.()
}

useHotkey(btnList, toolItemFn)
useAiCanvasBridge()
const aiCanvasModalOpen = ref(false)
const dataTableModalOpen = ref(false)
const toolboxHubModalOpen = ref(false)
const toolboxInitialTab = ref('copilot')
const wizardModalOpen = ref(false)
const exportExeModalOpen = ref(false)

function openToolboxTab(tabKey: string) {
  toolboxInitialTab.value = tabKey
  toolboxHubModalOpen.value = true
}

const [DefineTool, ReuseTool] = createReusableTemplate<{ item: ReturnType<typeof getComputedTool>['value'] }>()
</script>

<template>
  <DefineTool v-slot="{ item }">
    <rpa-hint-icon
      v-if="item.show"
      :key="item.key"
      :name="item.icon"
      :title="$t(isFunction(item.title) ? item.title() : item.title)"
      :size="item.fontSize"
      :disabled="item.disable"
      :color="item.color"
      class="mx-1"
      :class="[item.class]"
      enable-hover-bg
      @click="() => !item.disable && toolItemFn(item)"
    >
      <template #suffix>
        <span v-if="item.name" class="ml-1">{{ $t(item.name) }}</span>
      </template>
    </rpa-hint-icon>
  </DefineTool>

  <nav class="tools flex items-center justify-between bg-[#FFFFFF] dark:bg-[#FFFFFF]/[.04] rounded-lg right-tab-close-area">
    <section class="tools-box flex items-center justify-center">
      <ProjectName>
        <template #prefix>
          <ReuseTool :item="toolsBack" class="!mx-0 !p-0" />
        </template>
      </ProjectName>
      <a-divider type="vertical" class="h-4 border-s-[#000000]/[.16] dark:border-s-[#FFFFFF]/[.16]" />
      <ReuseTool :item="toolsUndo" />
      <ReuseTool :item="toolsRedo" />
      <a-divider type="vertical" class="h-4 border-s-[#000000]/[.16] dark:border-s-[#FFFFFF]/[.16]" />
      <ReuseTool :item="toolsMultiSelect" class="editor-tool" />
      <ReuseTool :item="toolsGroup" class="editor-tool" />
      <ReuseTool :item="toolsUnGroup" class="editor-tool" />
      <a-divider type="vertical" class="h-4 border-s-[#000000]/[.16] dark:border-s-[#FFFFFF]/[.16]" />
      <ReuseTool :item="toolsRecorder" />
      <ReuseTool :item="toolsDataPick" />
      <ReuseTool :item="toolsCustomComp" />
      <a-button size="small" type="link" class="mx-1" @click="aiCanvasModalOpen = true">
        AI画布
      </a-button>
      <a-button size="small" type="link" class="mx-1" @click="dataTableModalOpen = true">
        数据表格
      </a-button>
      <a-button size="small" type="link" class="mx-1" @click="openToolboxTab('trigger_pip')">
        触发与调度
      </a-button>
      <a-button size="small" type="link" class="mx-1" @click="openToolboxTab('ops_history')">
        轻应用与运维
      </a-button>
      <a-button size="small" type="link" class="mx-1" @click="openToolboxTab('copilot')">
        工具箱
      </a-button>
      <a-button size="small" type="link" class="mx-1" @click="wizardModalOpen = true">
        AI向导
      </a-button>
    </section>
    <section class="tools-box flex items-center justify-center">
      <ReuseTool :item="toolDebug" />
      <ReuseTool :item="toolDebugContinue" />
      <ReuseTool :item="toolDebugNextStep" />
      <ReuseTool :item="toolStop" />
      <ReuseTool :item="toolsRun" />
      <a-divider type="vertical" class="h-4 border-s-[#000000]/[.16] dark:border-s-[#FFFFFF]/[.16]" />
      <ReuseTool :item="toolsSave" />
      <ReuseTool :item="toolsPublish" />
      <a-button size="small" type="link" class="mx-1" @click="exportExeModalOpen = true">
        导出 EXE
      </a-button>
    </section>
  </nav>
  <AiCanvasModal v-model:open="aiCanvasModalOpen" />
  <DataTableModal v-model:open="dataTableModalOpen" />
  <ToolboxHubModal v-model:open="toolboxHubModalOpen" :initial-tab="toolboxInitialTab" />
  <StudioCopilotWizardModal v-model:open="wizardModalOpen" />
  <ExportExeModal v-model:open="exportExeModalOpen" />
</template>

<style lang="scss" scoped>
.tools {
  height: 48px;
  width: 100%;
  margin-bottom: 2px;
}
</style>
