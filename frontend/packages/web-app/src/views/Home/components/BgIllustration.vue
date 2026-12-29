<script setup lang="ts">
import { useTheme } from '@rpa/components'

import DiffuseDark from '@/components/Illustration/DiffuseDark.vue'
import DiffuseLight from '@/components/Illustration/DiffuseLight.vue'
import RobotIll1ustration from '@/components/Illustration/Robot1.vue'
import RobotIll2ustration from '@/components/Illustration/Robot2.vue'

const props = defineProps<{
  illustration?: Illustration
}>()

const { isDark } = useTheme()

export type Illustration = 'robot1' | 'robot2'
</script>

<template>
  <div class="bg-illustration h-[240px] opacity-20 dark:opacity-15 pointer-events-none">
    <DiffuseDark v-if="isDark" height="100%" class="absolute right-0" />
    <DiffuseLight v-else height="100%" class="absolute right-0" />
  </div>
</template>

<style scoped>
.bg-illustration {
  position: absolute;
  top: 0;
  right: 0;
  width: 100%;
}
</style>
