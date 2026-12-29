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
    color: var(--color-primary, #4f4bff);
    background-color: rgba(79, 75, 255, 0.1);
    box-shadow: inset 0 0 0 1px rgba(79, 75, 255, 0.16);
  }

  &:not(&_active):hover {
    color: rgba(15, 23, 42, 0.95);
    background-color: $color-fill-secondary;
  }
}

:global(.dark) .menu_tab {
  color: rgba(255, 255, 255, 0.7);
  &_active {
    color: #a5b4fc;
    background-color: rgba(99, 102, 241, 0.18);
    box-shadow: inset 0 0 0 1px rgba(129, 140, 248, 0.25);
  }
  &:not(&_active):hover {
    color: rgba(255, 255, 255, 0.95);
  }
}
</style>
