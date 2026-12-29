<script setup lang="ts">
import { NiceModal } from '@rpa/components'
import { Tooltip } from 'ant-design-vue'
import { storeToRefs } from 'pinia'

import { SettingCenterModal } from '@/components/SettingCenterModal'
import { utilsManager } from '@/platform'
import { useAppConfigStore } from '@/stores/useAppConfig'
import { usePermissionStore } from '@/stores/usePermissionStore'
import useUserSettingStore from '@/stores/useUserSetting.ts'
import { useUserStore } from '@/stores/useUserStore'

import MessageTip from '../MesssageTip/Index.vue'

import ControlButton from './ControlButton.vue'
import Help from './Help.vue'
import OfflineModeCapsule from './OfflineModeCapsule.vue'
import Updater from './Updater.vue'
import UserInfo from './UserInfo.vue'

interface HeaderControlProps {
  setting?: boolean
  control?: boolean
  message?: boolean
  userInfo?: boolean
}

// 控制按钮显示
const props = withDefaults(defineProps<HeaderControlProps>(), ({
  setting: true,
  control: true,
  message: true,
  userInfo: true,
}))

useUserSettingStore()

const appStore = useAppConfigStore()
const userStore = useUserStore()
const permissionStore = usePermissionStore()
const { appInfo } = storeToRefs(appStore)

function handleOpenSetting() {
  NiceModal.show(SettingCenterModal)
}

function handleToControl() {
  utilsManager.openInBrowser(`${appInfo.value.remotePath}admin/`)
}

function openCommandPalette() {
  window.dispatchEvent(new CustomEvent('astron:open-command-palette'))
}
</script>

<template>
  <Tooltip title="快捷命令与全局搜索 (Ctrl+K / ⌘K)">
    <button
      type="button"
      class="cmd-trigger-pill mr-1.5 inline-flex items-center gap-1.5 h-7 px-2.5 rounded-lg text-xs text-slate-500 dark:text-slate-300 bg-slate-900/[0.045] dark:bg-white/[0.07] hover:bg-indigo-500/10 hover:text-indigo-600 dark:hover:text-indigo-300 border border-slate-900/[0.07] dark:border-white/[0.1] transition-colors cursor-pointer"
      @click="openCommandPalette"
    >
      <span class="opacity-80">快捷命令</span>
      <kbd class="px-1 py-0 text-[10px] rounded bg-white/80 dark:bg-black/30 border border-slate-300/70 dark:border-white/15 font-mono">Ctrl+K</kbd>
    </button>
  </Tooltip>

  <OfflineModeCapsule />

  <Updater />

  <Help />

  <Tooltip v-if="props.setting" :title="$t('setting')">
    <ControlButton @click="handleOpenSetting">
      <rpa-icon name="setting" />
    </ControlButton>
  </Tooltip>

  <Tooltip v-if="props.control && userStore.currentTenant?.tenantType !== 'personal' && permissionStore.can('console', 'all')" :title="$t('excellenceCenter')">
    <ControlButton @click="handleToControl">
      <rpa-icon name="desktop" />
    </ControlButton>
  </Tooltip>
  <ControlButton v-if="props.message">
    <MessageTip />
  </ControlButton>
  <ControlButton v-if="props.userInfo">
    <UserInfo />
  </ControlButton>
</template>
