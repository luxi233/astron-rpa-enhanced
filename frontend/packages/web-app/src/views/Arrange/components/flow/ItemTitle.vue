<script setup lang="ts">
import { computed } from 'vue'

import { Group, GroupEnd } from '@/views/Arrange/config/atomKeyMap'

const { item } = defineProps<{ item: RPA.Atom }>()

const iconName = computed(() => {
  switch (item.key) {
    case Group:
      return 'group-start'
    case GroupEnd:
      return 'group-end'
    default:
      return item.icon
  }
})
</script>

<template>
  <div class="inline font-medium text-[#1D2129] dark:text-[#F1F5F9]">
    <rpa-hint-icon
      :name="iconName"
      class="inline-block mr-1.5 text-[#4E5969] dark:text-[#CBD5E1] relative top-[2px]"
    />
    <span v-if="item.key === Group || item.key === GroupEnd">
      <span class="text-[#EF4B4B] dark:text-[#FCA5A5]">{{ item.alias || item.title }}</span>
      <template v-if="item.key === Group"> {{ $t('groupStart') }}</template>
      <template v-else> {{ $t('groupEnd') }}</template>
    </span>
    <span v-else>{{ item.alias || item.title }}</span>
  </div>
</template>
