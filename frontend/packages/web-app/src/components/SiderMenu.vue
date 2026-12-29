<script setup lang="ts">
import { useTheme } from '@rpa/components'
import { computed } from 'vue'
import { useRoute } from 'vue-router'

import { COMMON_SIDER_WIDTH } from '@/constants'
import { useRoutePush } from '@/hooks/useCommonRoute'
import { useTopMenu } from '@/hooks/useTopMenu'

import MenuItem from './MenuItem.vue'

defineEmits<{
  (e: 'getCurrentMenuKey', key: string): void
}>()

const { colorTheme } = useTheme()
const siderMenu = useTopMenu() // 顶部菜单
const route = useRoute()

const menuData = computed(() => {
  const menus = siderMenu.find(item => item.name === route.meta?.group)?.children || []
  return menus.filter(mu => !mu.meta.notMenu) // 过滤出非菜单项
})

const currentMenuKey = computed(() => ([route.name as string]))

// 获取菜单key
function menuClick(key: string) {
  useRoutePush({ name: key })
}
</script>

<template>
  <a-menu
    mode="inline"
    trigger-sub-menu-action="click"
    :selected-keys="currentMenuKey"
    :open-keys="menuData.map(item => item.name as string)"
    class="home-menu" :class="[colorTheme]"
    :style="{ width: `${COMMON_SIDER_WIDTH}px` }"
  >
    <MenuItem v-for="menu in menuData" :key="menu.name" :route="menu" @get-current-menu-key="menuClick" />
  </a-menu>
</template>

<style lang="scss" scoped>
.home-menu {
  width: 100%;
  height: 100%;
  background: transparent;
  padding: 24px 20px;

  :deep(.ant-menu-submenu) {
    // 子菜单
    .ant-menu-submenu-title {
      color: rgba(0, 0, 0, 0.8);
      height: auto;
      pointer-events: none;
      padding-left: 0 !important;
      margin-inline: 0;
      margin-block: 0;
      padding-inline: 0;
    }

    .ant-menu-inline {
      background: transparent;
    }
  }

  :deep(.ant-menu-item) {
    border-radius: 8px;
    margin-block: 3px;
    transition: background-color 0.15s ease, color 0.15s ease;
  }

  :deep(.ant-menu-item-selected) {
    position: relative;
    color: #e53935;
    font-weight: 600;
    background: rgba(229, 57, 53, 0.08) !important;
    box-shadow: inset 0 0 0 1px rgba(229, 57, 53, 0.14);

    &::before {
      content: '';
      position: absolute;
      left: 0;
      top: 22%;
      bottom: 22%;
      width: 3px;
      border-radius: 0 3px 3px 0;
      background: #e53935;
    }
  }
}

.dark.home-menu {
  :deep(.ant-menu-submenu) {
    // 子菜单
    .ant-menu-submenu-title {
      color: rgba(255, 255, 255, 0.65);
    }
  }

  :deep(.ant-menu-item-selected) {
    color: #fca5a5;
    background: rgba(240, 82, 82, 0.16) !important;
    box-shadow: inset 0 0 0 1px rgba(248, 113, 113, 0.24);
  }
}
</style>
