<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'

import { useRoutePush } from '@/hooks/useCommonRoute'
import { useTopMenu } from '@/hooks/useTopMenu'

const siderMenu = useTopMenu() // 顶部菜单
const route = useRoute()

const currentKey = computed(() => route.matched[0].name)

function pushMenu(name: string, group: string) {
  if (group === currentKey.value)
    return
  useRoutePush({ name })
}
</script>

<template>
  <div data-tauri-drag-region class="flex items-center gap-1 no-drag">
    <span
      v-for="menu in siderMenu"
      :key="menu.group"
      class="menu_tab"
      :class="[{ menu_tab_active: currentKey === menu.group }]"
      @click="pushMenu(menu.name, menu.group)"
    >
      {{ $t(menu.group) }}
    </span>
  </div>
</template>

<style lang="scss" scoped>
.menu_tab {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  min-width: 78px;
  padding: 0 12px;
  height: 30px;
  border-radius: 8px;
  font-size: 13.5px;
  font-weight: 500;
  white-space: nowrap;
  color: rgba(15, 23, 42, 0.72);
  transition: all 0.18s cubic-bezier(0.22, 1, 0.36, 1);

  &_active {
    font-weight: 600;
    color: #e53935;
    background-color: rgba(229, 57, 53, 0.08);
    box-shadow: inset 0 0 0 1px rgba(229, 57, 53, 0.16);
  }

  &:not(&_active):hover {
    color: rgba(15, 23, 42, 0.95);
    background-color: rgba(15, 23, 42, 0.045);
  }
}

:global(.dark) .menu_tab {
  color: rgba(255, 255, 255, 0.72);
  &_active {
    color: #fca5a5;
    background-color: rgba(240, 82, 82, 0.18);
    box-shadow: inset 0 0 0 1px rgba(248, 113, 113, 0.28);
  }
  &:not(&_active):hover {
    color: rgba(255, 255, 255, 0.95);
  }
}
</style>
