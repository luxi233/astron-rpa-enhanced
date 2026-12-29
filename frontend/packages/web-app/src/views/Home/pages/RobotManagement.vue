<script setup lang="ts">
import { ref, watch } from 'vue'

import { NormalTable } from '@/components/NormalTable'

import AssistantCardView from '../components/AssistantCardView.vue'
import RecordContainer from '../components/RecordContainer.vue'

import useRobotTableOption from './hooks/RobotManagement/useRobotTableOption.tsx'

const { homeTableRef, tableOption } = useRobotTableOption()

const VIEW_MODE_KEY = 'astron_robot_view_mode'
const viewMode = ref<'table' | 'assistant'>(
  (typeof localStorage !== 'undefined' && localStorage.getItem(VIEW_MODE_KEY) === 'assistant')
    ? 'assistant'
    : 'table',
)

watch(viewMode, (mode) => {
  try {
    localStorage.setItem(VIEW_MODE_KEY, mode)
  }
  catch {}
})
</script>

<template>
  <RecordContainer>
    <div class="h-full flex flex-col">
      <div class="flex items-center justify-end px-4 pt-2 pb-1">
        <a-segmented
          v-model:value="viewMode"
          size="small"
          :options="[
            { label: '专业列表', value: 'table' },
            { label: '极简运行模式 (Assistant)', value: 'assistant' },
          ]"
        />
      </div>
      <div class="flex-1 min-h-0">
        <NormalTable v-if="viewMode === 'table'" ref="homeTableRef" :option="tableOption" />
        <AssistantCardView v-else />
      </div>
    </div>
  </RecordContainer>
</template>
