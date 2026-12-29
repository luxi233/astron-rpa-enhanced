<script setup lang="ts">
import { useTheme } from '@rpa/components'
import { onClickOutside } from '@vueuse/core'
import { message } from 'ant-design-vue'
import { ref, useTemplateRef } from 'vue'

import i18next from '@/plugins/i18next'

import BUS from '@/utils/eventBus'

import PythonPackageManagement from '@/components/PythonPackageManagement/Index.vue'
import { useFlowStore } from '@/stores/useFlowStore'
import AtomForm from '@/views/Arrange/components/atomForm/AtomForm.vue'
import ProcessManage from '@/views/Arrange/components/process/ProcessManage.vue'
import CustomTabItem from '@/views/Arrange/components/rightTab/CustomTabItem.vue'
import CustomTabs from '@/views/Arrange/components/rightTab/CustomTabs.vue'
import VariableManage from '@/views/Arrange/components/variableManage/Index.vue'

const { colorTheme } = useTheme()
const flowStore = useFlowStore()
const activeTab = ref('')
const tabsRef = useTemplateRef('tabsRef')

onClickOutside(tabsRef, (e) => {
  // 点击 "顶部工具栏/底部tab栏/流程切换栏/原子能力编辑页" 空白处关闭右侧tab
  const closeList = ['right-tab-close-area', 'ant-tabs-nav-wrap', 'virtual-scroll__wrapper']
  const target = e.target as HTMLElement
  const close = closeList.some(item => target.classList.contains(item)) && !!target.closest('.right-tab-close-area')
  if (close) {
    activeTab.value = ''
  }
})

BUS.$on('toggleAtomForm', (visible: boolean) => {
  if (!visible && activeTab.value === 'node') {
    activeTab.value = ''
  }
  else {
    activeTab.value = 'node'
  }
})

function beforeSelectChange(tab) {
  if (tab === 'node' && !flowStore.activeAtom) {
    message.warning(i18next.t('arrange.selectAtomFirst'))
    return false
  }
}
</script>

<template>
  <CustomTabs ref="tabsRef" v-model="activeTab" position="right" :before-select-change="beforeSelectChange" class="custom-tabs dark:text-[rgba(255,255,255,0.65)]]" :class="[colorTheme]" double-click-clear>
    <CustomTabItem :name="$t('nodeParams')" value="node" size="320">
      <AtomForm />
    </CustomTabItem>
    <CustomTabItem :name="$t('processManagement')" value="process" size="320">
      <ProcessManage />
    </CustomTabItem>
    <CustomTabItem :name="$t('variableManagement')" value="variable" size="620">
      <VariableManage />
    </CustomTabItem>
    <CustomTabItem :name="$t('pythonPackageManagement')" value="python" size="620">
      <PythonPackageManagement />
    </CustomTabItem>
  </CustomTabs>
</template>

<style lang="scss" scoped>
.custom-tabs {
  --tab-padding-main: 0px;
  --tab-padding-cross: 10px;
  --text-color: #646a73;
  --active-text-color: #ef4b4b;
  --divider-color: #eceef2;
  --tab-bar-gap: 24px;

  width: 38px;
  overflow: visible;
  z-index: 1;

  :deep(.tabs-header) {
    padding-top: 20px;
    border-left: 1px solid #eceef2;
    border-radius: 0 10px 10px 0;
    background-color: #ffffff;

    .tab-bar {
      width: 36px;
    }
  }

  :deep(.custom-tab-panel) {
    box-shadow: -8px 0 24px -6px rgba(15, 23, 42, 0.08);
    border-left: 1px solid #eceef2;
    border-radius: 10px 0 0 10px;
    overflow: hidden;
  }
}

.dark.custom-tabs {
  --text-color: rgba(255, 255, 255, 0.65);
  --active-text-color: #fca5a5;
  --divider-color: rgba(255, 255, 255, 0.08);

  :deep(.tabs-header) {
    background-color: #1b1d24;
    border-left: 1px solid rgba(255, 255, 255, 0.08);
  }

  :deep(.custom-tab-panel) {
    border-left: 1px solid rgba(255, 255, 255, 0.08);
  }
}
</style>
