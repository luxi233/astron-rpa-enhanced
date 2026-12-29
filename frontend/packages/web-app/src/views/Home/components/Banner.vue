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
    class="banner w-full h-[84px] short:h-[74px] flex justify-between items-center pr-5"
  >
    <div class="flex flex-col items-start justify-center pl-5">
      <div class="banner-title">
        {{ props.title }}
      </div>
      <div class="banner-sub-title text-[#86909c] dark:text-white/55">
        {{ props.subTitle }}
      </div>
    </div>

    <a-button
      v-if="actionText"
      type="primary"
      class="banner-button"
      @click="emit('action')"
    >
      + {{ actionText }}
    </a-button>
  </div>
</template>

<style lang="scss" scoped>
.banner {
  .banner-title {
    font-size: 20px;
    font-weight: 600;
    letter-spacing: -0.01em;
    line-height: 1.35;
    color: #1d2129;
  }

  .banner-sub-title {
    font-size: 12.5px;
    line-height: 1.5;
    margin-top: 2px;
  }

  .banner-button {
    height: 36px;
    padding: 0 18px;
    border: none;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 500;
    background: #ef4b4b;
    box-shadow: 0 3px 10px -2px rgba(239, 75, 75, 0.34);
    transition: transform 0.15s ease, box-shadow 0.15s ease, background-color 0.15s ease;

    &:hover {
      background: #f46464;
      transform: translateY(-0.5px);
      box-shadow: 0 6px 14px -3px rgba(239, 75, 75, 0.4);
    }

    &:active {
      background: #dc3a3a;
      transform: translateY(0);
    }
  }
}

:global(.dark) .banner {
  .banner-title {
    color: #f3f4f6;
  }
}
</style>
