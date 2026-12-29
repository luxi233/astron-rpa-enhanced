<script setup lang="ts">
import { useTranslation } from 'i18next-vue'
import type { Ref } from 'vue'
import { computed, inject, onMounted, ref, watch } from 'vue'

import BUS from '@/utils/eventBus'

import { getSmartComponentId, isSmartComponentKey } from '@/components/SmartComponent/utils'
import { SMARTCOMPONENT } from '@/constants/menu'
import { useRoutePush } from '@/hooks/useCommonRoute'
import { useFlowStore } from '@/stores/useFlowStore'
import { useProcessStore } from '@/stores/useProcessStore'
import { renderBaseConfig, useBaseConfig } from '@/views/Arrange/components/atomForm/hooks/useBaseConfig'
import type { AtomTabs } from '@/views/Arrange/types/atomForm'

import AtomFormList from './AtomFormList.vue'

const { i18next, t } = useTranslation()
const isShowFormItem = inject<Ref<boolean>>('showAtomFormItem', ref(true))

const activeKey = ref<number>(0)
const sidebarWide = ref(false)
const flowStore = useFlowStore()
const atomTab = ref<AtomTabs[]>([])
const formattedTabs = computed(() => {
  return atomTab.value.map((item, index) => ({
    title: item.name,
    value: index,
  }))
})

watch(() => flowStore.activeAtom, (newVal) => {
  if (!newVal?.key) {
    BUS.$emit('toggleAtomForm', false)
  }
  renderForm(newVal)
  console.log(atomTab.value)
})

watch(() => flowStore.selectedAtomIds, () => {
  activeKey.value = 0
})

watch(() => isShowFormItem.value, () => {
  atomTab.value = renderBaseConfig(atomTab.value)
})

function renderForm(val) {
  atomTab.value = val ? useBaseConfig(val, t) : []
}

function editSmartComp() {
  const processStore = useProcessStore()
  const smartId = getSmartComponentId(flowStore.activeAtom.key)
  const version = flowStore.activeAtom.version
  useRoutePush({
    name: SMARTCOMPONENT,
    query: {
      projectId: processStore.project.id,
      projectName: processStore.project.name,
      smartId,
      version,
    },
  })
}

onMounted(() => {
  if (flowStore.activeAtom)
    renderForm(flowStore.activeAtom)
})
</script>

<template>
  <section class="atom-config h-full relative bg-[#fff] dark:bg-[#1B1D24]" :class="sidebarWide ? 'w-[620px]' : 'w-80'">
    <section v-if="atomTab.length > 0" class="relative atom-config-container h-full overflow-y-auto py-3.5 px-4">
      <!-- 选中原子能力标题栏（影刀右侧属性检查器风格） -->
      <div
        v-if="flowStore.activeAtom"
        class="flex items-center justify-between gap-2 pb-3 mb-3 border-b border-[#F1F3F6] dark:border-white/[0.08]"
      >
        <div class="flex items-center gap-2 min-w-0">
          <span class="w-6 h-6 rounded-md bg-[#FFF1F0] dark:bg-[#EF4B4B]/[.16] text-[#EF4B4B] inline-flex items-center justify-center shrink-0">
            <rpa-icon :name="flowStore.activeAtom.icon || 'magic-wand'" size="14" />
          </span>
          <span class="text-[13.5px] font-semibold text-[#1D2129] dark:text-[#F1F5F9] truncate" :title="flowStore.activeAtom.alias || flowStore.activeAtom.title">
            {{ flowStore.activeAtom.alias || flowStore.activeAtom.title }}
          </span>
        </div>
        <a-button v-if="isSmartComponentKey(flowStore.activeAtom.key)" size="small" type="primary" @click="editSmartComp">
          {{ $t('edit') }}
        </a-button>
      </div>
      <div class="flex items-center mb-4">
        <a-segmented v-model:value="activeKey" block :options="formattedTabs" class="flex-1">
          <template #label="{ title }">
            <span class="text-[12px]">{{ $t(title) }}</span>
          </template>
        </a-segmented>
        <rpa-hint-icon :name="sidebarWide ? 'sidebar-wide' : 'sidebar-narrow'" :title="sidebarWide ? '切换到窄版' : '切换到宽版'" class="ml-[10px]" width="16px" height="16px" enable-hover-bg @click="() => sidebarWide = !sidebarWide" />
      </div>
      <article
        v-for="item in atomTab[activeKey]?.params" :key="item.key"
        class="tab-container text-[#4E5969] dark:text-[rgba(255,255,255,0.55)]"
      >
        <label v-if="item.name" class="tab-container-label text-[#1D2129] dark:text-[rgba(255,255,255,0.88)] font-semibold flex items-center gap-1.5">
          <span class="w-1 h-3 rounded-full bg-[#EF4B4B]/80 inline-block" />
          {{ item.name[i18next.language] }}
        </label>
        <AtomFormList :atom-form="item.formItems" />
      </article>
    </section>
  </section>
</template>

<style lang="scss" scoped>
.atom-config {
  .atom-config-container {
    opacity: 1;

    .tab-container {
      font-size: 12px;
      margin-bottom: 20px;

      .tab-container-label {
        font-size: 13px;
        margin-bottom: 10px;
      }
    }

    &::-webkit-scrollbar {
      width: 4px;
    }

    // &::-webkit-scrollbar-thumb {
    //   background: #ccc;
    // }

    :deep(.ant-tabs-tab) {
      padding: 8px 16px;
    }

    :deep(.ant-tabs-tabpane) {
      padding: 0 10px 10px;
    }
  }

  .atom-config-rectangle {
    width: 20px;
    height: 50px;
    left: -20px;
    line-height: 50px;
    margin-top: -45px;
    font-size: 20px;
    color: #7d7d7d;
    background: #f2f2f2;
    border-top-left-radius: 5px;
    border-bottom-left-radius: 5px;
    z-index: 3;
  }
}
</style>
