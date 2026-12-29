<script setup lang="ts">
import { onBeforeUnmount, onMounted } from 'vue'
import { RouterView } from 'vue-router'

import { getBaseURL } from '@/api/http/env'
import BackendReaction from '@/components/BackendReaction/Index.vue'
import CommandPalette from '@/components/CommandPalette/CommandPalette.vue'
import ConfigProvider from '@/components/ConfigProvider/index.vue'
import GlobalRegister from '@/components/GlobalRegister/Index.vue'
import Loading from '@/components/Loading.vue'
import { useAppConfigStore } from '@/stores/useAppConfig'

const appStore = useAppConfigStore()

function handlePowerResume(_event: unknown, payload: { event?: string, timestamp?: number }) {
  const apiPrefix = `${getBaseURL()}/scheduler/local-api/v1`
  window.dispatchEvent(new CustomEvent('astron:power-resume', { detail: payload || {} }))
  fetch(`${apiPrefix}/daemon/scheduler/status`).catch(() => {})
  ;(window as any).electron?.ipcRenderer?.invoke('global-hotkey-sync', apiPrefix).catch(() => {})
}

onMounted(() => {
  appStore.checkUpdate()
  const ipc = (window as any).electron?.ipcRenderer
  if (ipc?.on) {
    ipc.on('power-resume', handlePowerResume)
  }
})

onBeforeUnmount(() => {
  const ipc = (window as any).electron?.ipcRenderer
  if (ipc?.off) {
    ipc.off('power-resume', handlePowerResume)
  }
})
</script>

<template>
  <ConfigProvider>
    <BackendReaction />
    <RouterView />
    <Loading />
    <GlobalRegister />
    <CommandPalette />
  </ConfigProvider>
</template>
