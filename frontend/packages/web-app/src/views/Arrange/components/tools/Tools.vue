<script setup lang="ts">
import { createReusableTemplate } from '@vueuse/core'
import { isFunction } from 'lodash-es'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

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

function onStudioToolbarAction(e: Event) {
  const detail = (e as CustomEvent).detail || {}
  if (detail.action === 'open-ai-canvas')
    aiCanvasModalOpen.value = true
  else if (detail.action === 'open-ai-wizard')
    wizardModalOpen.value = true
  else if (detail.action === 'open-export-exe')
    exportExeModalOpen.value = true
  else if (detail.action === 'open-toolbox')
    openToolboxTab(String(detail.payload?.tab || 'copilot'))
}

onMounted(() => {
  window.addEventListener('astron:studio-action', onStudioToolbarAction)
})

onBeforeUnmount(() => {
  window.removeEventListener('astron:studio-action', onStudioToolbarAction)
})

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

  <nav class="tools flex items-center justify-between px-2 bg-[#FFFFFF]/95 dark:bg-[#FFFFFF]/[.05] rounded-xl border border-slate-900/[0.06] dark:border-white/[0.08] right-tab-close-area">
    <section class="tools-box flex items-center justify-center gap-0.5">
      <ProjectName>
        <template #prefix>
          <ReuseTool :item="toolsBack" class="!mx-0 !p-0" />
        </template>
      </ProjectName>
      <a-divider type="vertical" class="h-4 border-s-[#000000]/[.14] dark:border-s-[#FFFFFF]/[.16]" />
      <ReuseTool :item="toolsUndo" />
      <ReuseTool :item="toolsRedo" />
      <a-divider type="vertical" class="h-4 border-s-[#000000]/[.14] dark:border-s-[#FFFFFF]/[.16]" />
      <ReuseTool :item="toolsMultiSelect" class="editor-tool" />
      <ReuseTool :item="toolsGroup" class="editor-tool" />
      <ReuseTool :item="toolsUnGroup" class="editor-tool" />
      <a-divider type="vertical" class="h-4 border-s-[#000000]/[.14] dark:border-s-[#FFFFFF]/[.16]" />
      <ReuseTool :item="toolsRecorder" />
      <ReuseTool :item="toolsDataPick" />
      <ReuseTool :item="toolsCustomComp" />
      <a-divider type="vertical" class="h-4 border-s-[#000000]/[.14] dark:border-s-[#FFFFFF]/[.16]" />

      <!-- AI 智能能力聚合胶囊 -->
      <a-dropdown placement="bottomLeft" :trigger="['click']">
        <button type="button" class="studio-pill studio-pill-ai mx-1">
          <span>✨ AI 助手</span>
          <span class="text-[10px] opacity-70">▾</span>
        </button>
        <template #overlay>
          <a-menu>
            <a-menu-item key="ai-canvas" @click="aiCanvasModalOpen = true">
              ✨ AI 画布 · 对话生成/修改流程
            </a-menu-item>
            <a-menu-item key="ai-wizard" @click="wizardModalOpen = true">
              🪄 AI 向导 · 一键搭建端到端工程
            </a-menu-item>
            <a-menu-divider />
            <a-menu-item key="ai-copilot" @click="openToolboxTab('copilot')">
              🩺 AI 魔法指令与流程健康体检
            </a-menu-item>
          </a-menu>
        </template>
      </a-dropdown>

      <!-- 工作台拓展高频入口胶囊 -->
      <a-dropdown placement="bottomLeft" :trigger="['click']">
        <button type="button" class="studio-pill studio-pill-neutral mx-0.5">
          <span>工作台扩展</span>
          <span class="text-[10px] opacity-65">▾</span>
        </button>
        <template #overlay>
          <a-menu>
            <a-menu-item key="trigger-pip" @click="openToolboxTab('trigger_pip')">
              ⏰ 触发与调度（热键 / Webhook / 画中画）
            </a-menu-item>
            <a-menu-item key="ops-history" @click="openToolboxTab('ops_history')">
              🚀 轻应用、运行历史与运维中心
            </a-menu-item>
            <a-menu-item key="datatable-modal" @click="dataTableModalOpen = true">
              📊 独立数据表格窗口
            </a-menu-item>
            <a-menu-divider />
            <a-menu-item key="vault-skills" @click="openToolboxTab('vault_skills')">
              🔐 凭据库与 Agent 技能包
            </a-menu-item>
            <a-menu-item key="browser-mobile" @click="openToolboxTab('browser_mobile')">
              📱 内置浏览器与手机拾取
            </a-menu-item>
            <a-menu-item key="recycle" @click="openToolboxTab('recycle')">
              🗑️ 工程回收站
            </a-menu-item>
          </a-menu>
        </template>
      </a-dropdown>
    </section>

    <section class="tools-box flex items-center justify-center gap-0.5">
      <div class="run-pill-group flex items-center px-1 py-0.5 rounded-lg bg-slate-900/[0.035] dark:bg-white/[0.06]">
        <ReuseTool :item="toolDebug" />
        <ReuseTool :item="toolDebugContinue" />
        <ReuseTool :item="toolDebugNextStep" />
        <ReuseTool :item="toolStop" />
        <ReuseTool :item="toolsRun" />
      </div>
      <a-divider type="vertical" class="h-4 border-s-[#000000]/[.14] dark:border-s-[#FFFFFF]/[.16]" />
      <ReuseTool :item="toolsSave" />
      <ReuseTool :item="toolsPublish" />
      <button type="button" class="studio-pill studio-pill-exe ml-1" @click="exportExeModalOpen = true">
        导出 EXE
      </button>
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
  margin-bottom: 4px;
  box-shadow: 0 2px 10px -4px rgba(15, 23, 42, 0.06);
}

.studio-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  padding: 0 11px;
  border-radius: 8px;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  border: 1px solid transparent;
  transition: all 0.16s cubic-bezier(0.22, 1, 0.36, 1);
  white-space: nowrap;
}

.studio-pill-ai {
  background: linear-gradient(135deg, rgba(79, 75, 255, 0.12) 0%, rgba(139, 92, 246, 0.12) 100%);
  color: #4338ca;
  border-color: rgba(79, 75, 255, 0.22);
  &:hover {
    background: linear-gradient(135deg, rgba(79, 75, 255, 0.18) 0%, rgba(139, 92, 246, 0.2) 100%);
    transform: translateY(-0.5px);
  }
}

.studio-pill-neutral {
  background: rgba(15, 23, 42, 0.04);
  color: rgba(15, 23, 42, 0.78);
  border-color: rgba(15, 23, 42, 0.08);
  &:hover {
    background: rgba(15, 23, 42, 0.08);
    color: rgba(15, 23, 42, 0.95);
  }
}

.studio-pill-exe {
  background: rgba(16, 185, 129, 0.1);
  color: #047857;
  border-color: rgba(16, 185, 129, 0.24);
  &:hover {
    background: rgba(16, 185, 129, 0.18);
    transform: translateY(-0.5px);
  }
}

:global(.dark) {
  .studio-pill-ai {
    background: linear-gradient(135deg, rgba(99, 102, 241, 0.24) 0%, rgba(168, 85, 247, 0.22) 100%);
    color: #c7d2fe;
    border-color: rgba(129, 140, 248, 0.34);
  }
  .studio-pill-neutral {
    background: rgba(255, 255, 255, 0.07);
    color: rgba(255, 255, 255, 0.82);
    border-color: rgba(255, 255, 255, 0.12);
    &:hover {
      background: rgba(255, 255, 255, 0.12);
    }
  }
  .studio-pill-exe {
    background: rgba(16, 185, 129, 0.16);
    color: #6ee7b7;
    border-color: rgba(16, 185, 129, 0.32);
  }
}
</style>
