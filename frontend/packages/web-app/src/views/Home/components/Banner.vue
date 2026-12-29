<script setup lang="ts">
const props = defineProps<{
  title: string
  subTitle: string
  actionText?: string
}>()

const emit = defineEmits<{
  (e: 'action'): void
}>()
</script>

<template>
  <div
    class="banner w-full h-[212px] short:h-[168px] flex justify-between items-center"
  >
    <div class="flex flex-col items-start justify-center pl-5">
      <div class="banner-badge mb-2.5 inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-medium">
        <span class="w-1.5 h-1.5 rounded-full bg-indigo-500 animate-pulse" />
        <span>星辰 RPA 智能自动化工作台</span>
      </div>

      <div class="banner-title">
        {{ props.title }}
      </div>

      <div class="banner-sub-title text-[rgba(15,23,42,0.62)] dark:text-white/75">
        {{ props.subTitle }}
      </div>

      <a-button
        v-if="actionText"
        type="primary"
        size="large"
        class="banner-button"
        @click="emit('action')"
      >
        {{ actionText }}
      </a-button>
    </div>
  </div>
</template>

<style lang="scss" scoped>
.banner {
  .banner-badge {
    background: rgba(79, 75, 255, 0.09);
    color: #4338ca;
    border: 1px solid rgba(79, 75, 255, 0.18);
    backdrop-filter: blur(8px);
  }

  .banner-title {
    font-size: 30px;
    font-weight: 700;
    letter-spacing: -0.02em;
    line-height: 1.3;
    margin-bottom: 6px;
    background: linear-gradient(95deg, #0f172a 0%, #3730a3 60%, #2563eb 100%);
    -webkit-background-clip: text;
    background-clip: text;
    color: transparent;
  }

  .banner-sub-title {
    font-size: 14px;
    line-height: 1.5;
  }

  .banner-button {
    margin-top: 18px;
    height: 40px;
    padding: 0 22px;
    border: none;
    border-radius: 10px;
    font-weight: 600;
    background: linear-gradient(135deg, #4f4bff 0%, #3b82f6 100%);
    box-shadow: 0 10px 24px -8px rgba(79, 75, 255, 0.55);
    transition: transform 0.18s cubic-bezier(0.22, 1, 0.36, 1), box-shadow 0.18s ease, filter 0.18s ease;

    &:hover {
      transform: translateY(-1px);
      box-shadow: 0 14px 28px -8px rgba(79, 75, 255, 0.65);
      filter: brightness(1.04);
    }

    &:active {
      transform: translateY(0);
    }
  }
}

:global(.dark) .banner {
  .banner-badge {
    background: rgba(129, 140, 248, 0.16);
    color: #c7d2fe;
    border-color: rgba(129, 140, 248, 0.28);
  }

  .banner-title {
    background: linear-gradient(95deg, #f8fafc 0%, #c7d2fe 65%, #93c5fd 100%);
    -webkit-background-clip: text;
    background-clip: text;
    color: transparent;
  }
}
</style>
