<script setup lang="ts">
import { Button, Checkbox, Dropdown, Modal, Spin, Tag, message } from 'ant-design-vue'
import { computed, ref } from 'vue'

import { isOfflineStandaloneMode, setOfflineStandaloneMode } from '@/api/offlineAdapter'
import type { SyncProjectItem } from '@/api/offlineSync'
import {
  downloadCloudProjectsToLocal,
  listCloudDesignProjects,
  listLocalOfflineProjects,
  syncLocalProjectsToCloud,
} from '@/api/offlineSync'

const isOffline = computed(() => isOfflineStandaloneMode())

const syncModalOpen = ref(false)
const syncDirection = ref<'localToCloud' | 'cloudToLocal'>('localToCloud')
const loadingList = ref(false)
const syncing = ref(false)
const projectList = ref<SyncProjectItem[]>([])
const selectedIds = ref<string[]>([])

const modalTitle = computed(() =>
  syncDirection.value === 'localToCloud'
    ? '同步本地离线流程到云端'
    : '下载云端流程到本地离线使用',
)

const allSelected = computed(() =>
  projectList.value.length > 0 && selectedIds.value.length === projectList.value.length,
)

function toggleSelectAll(checked: boolean) {
  selectedIds.value = checked ? projectList.value.map(p => p.robotId) : []
}

function toggleItem(robotId: string, checked: boolean) {
  if (checked) {
    if (!selectedIds.value.includes(robotId)) {
      selectedIds.value = [...selectedIds.value, robotId]
    }
  }
  else {
    selectedIds.value = selectedIds.value.filter(id => id !== robotId)
  }
}

function switchToCloudLogin() {
  setOfflineStandaloneMode(false)
  location.replace('/boot.html?code=logout')
}

function switchToOfflineMode() {
  setOfflineStandaloneMode(true)
  location.replace('/index.html')
}

async function openSyncModal(direction: 'localToCloud' | 'cloudToLocal') {
  syncDirection.value = direction
  syncModalOpen.value = true
  loadingList.value = true
  projectList.value = []
  selectedIds.value = []
  try {
    const items = direction === 'localToCloud'
      ? await listLocalOfflineProjects()
      : await listCloudDesignProjects()
    projectList.value = items
    selectedIds.value = items.map(i => i.robotId)
  }
  catch (err: any) {
    message.error(err?.message || '获取流程列表失败')
  }
  finally {
    loadingList.value = false
  }
}

async function handleConfirmSync() {
  if (selectedIds.value.length === 0) {
    message.warning('请至少选择一个流程')
    return
  }
  const chosen = projectList.value.filter(p => selectedIds.value.includes(p.robotId))
  syncing.value = true
  try {
    const res = syncDirection.value === 'localToCloud'
      ? await syncLocalProjectsToCloud(chosen)
      : await downloadCloudProjectsToLocal(chosen)

    if (res.failed.length === 0) {
      message.success(
        syncDirection.value === 'localToCloud'
          ? `已成功同步 ${res.succeeded} 个本地流程到云端`
          : `已成功下载 ${res.succeeded} 个云端流程到本地离线空间`,
      )
      syncModalOpen.value = false
    }
    else {
      message.warning(`成功 ${res.succeeded} 个，失败 ${res.failed.length} 个：${res.failed[0].name}（${res.failed[0].reason}）`)
    }
  }
  finally {
    syncing.value = false
  }
}

function handleOnlineMenuClick(info: { key: string | number }) {
  if (info.key === 'syncToCloud') {
    openSyncModal('localToCloud')
  }
  else if (info.key === 'downloadToLocal') {
    openSyncModal('cloudToLocal')
  }
  else if (info.key === 'toOffline') {
    switchToOfflineMode()
  }
}
</script>

<template>
  <div class="inline-flex items-center gap-1 mr-1 app-region-no-drag">
    <template v-if="isOffline">
      <Tag color="geekblue" class="!m-0 !text-xs !leading-5 select-none">
        本地单机
      </Tag>
      <Button
        type="link"
        size="small"
        class="!px-1.5 !text-xs"
        @click="switchToCloudLogin"
      >
        登录云端
      </Button>
    </template>

    <template v-else>
      <Dropdown placement="bottomRight" :trigger="['click']">
        <Tag color="green" class="!m-0 !text-xs !leading-5 cursor-pointer select-none">
          在线模式 ▾
        </Tag>
        <template #overlay>
          <a-menu @click="handleOnlineMenuClick">
            <a-menu-item key="syncToCloud">
              上传本地离线流程到云端
            </a-menu-item>
            <a-menu-item key="downloadToLocal">
              下载云端流程到本地离线使用
            </a-menu-item>
            <a-menu-divider />
            <a-menu-item key="toOffline">
              切换到本地单机模式（免 Docker）
            </a-menu-item>
          </a-menu>
        </template>
      </Dropdown>
    </template>

    <Modal
      v-model:open="syncModalOpen"
      :title="modalTitle"
      :confirm-loading="syncing"
      ok-text="开始同步"
      cancel-text="取消"
      width="480px"
      @ok="handleConfirmSync"
    >
      <Spin :spinning="loadingList">
        <div v-if="projectList.length === 0 && !loadingList" class="py-6 text-center text-xs opacity-65">
          {{ syncDirection === 'localToCloud' ? '暂无本地离线流程可上传' : '暂无云端流程可下载' }}
        </div>
        <div v-else class="flex flex-col gap-2 max-h-[300px] overflow-y-auto py-1">
          <div class="pb-2 border-b border-black/10 dark:border-white/10">
            <Checkbox
              :checked="allSelected"
              @change="(e: any) => toggleSelectAll(e.target.checked)"
            >
              全选（已选 {{ selectedIds.length }} / {{ projectList.length }}）
            </Checkbox>
          </div>
          <div
            v-for="item in projectList"
            :key="item.robotId"
            class="flex items-center justify-between px-2 py-1.5 rounded hover:bg-black/5 dark:hover:bg-white/5"
          >
            <Checkbox
              :checked="selectedIds.includes(item.robotId)"
              @change="(e: any) => toggleItem(item.robotId, e.target.checked)"
            >
              <span class="font-medium">{{ item.name }}</span>
            </Checkbox>
            <span class="text-xs opacity-50">{{ item.robotId }}</span>
          </div>
        </div>
      </Spin>
    </Modal>
  </div>
</template>
