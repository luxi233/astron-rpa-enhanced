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
    class="banner w-full h-[112px] short:h-[96px] flex justify-between items-center pr-5"
  >
    <div class="flex flex-col items-start justify-center pl-5">
      <div class="flex items-center gap-2.5">
        <div class="banner-title">
          {{ props.title }}
        </div>
        <span class="banner-badge inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[11px] font-medium">
          <span class="w-1.5 h-1.5 rounded-full bg-[#e53935]" />
          <span>AstronRPA Studio</span>
        </span>
      </div>

      <div class="banner-sub-title text-[#646a73] dark:text-white/65">
        {{ props.subTitle }}
      </div>
    </div>

    <a-button
      v-if="actionText"
      type="primary"
      size="large"
      class="banner-button"
      @click="emit('action')"
    >
      + {{ actionText }}
    </a-button>
  </div>
</template>

<style lang="scss" scoped>
.banner {
  .banner-badge {
    background: rgba(229, 57, 53, 0.08);
    color: #d92d20;
    border: 1px solid rgba(229, 57, 53, 0.18);
  }

  .banner-title {
    font-size: 22px;
    font-weight: 700;
    letter-spacing: -0.015em;
    line-height: 1.3;
    color: #1f2329;
  }

  .banner-sub-title {
    font-size: 13px;
    line-height: 1.5;
    margin-top: 4px;
  }

  .banner-button {
    height: 38px;
    padding: 0 20px;
    border: none;
    border-radius: 8px;
    font-size: 13.5px;
    font-weight: 600;
    background: #e53935;
    box-shadow: 0 4px 12px -2px rgba(229, 57, 53, 0.36);
    transition: transform 0.16s ease, box-shadow 0.16s ease, background-color 0.16s ease;

    &:hover {
      background: #ef4444;
      transform: translateY(-1px);
      box-shadow: 0 8px 18px -4px rgba(229, 57, 53, 0.45);
    }

    &:active {
      background: #c62828;
      transform: translateY(0);
    }
  }
}

:global(.dark) .banner {
  .banner-badge {
    background: rgba(240, 82, 82, 0.16);
    color: #fca5a5;
    border-color: rgba(248, 113, 113, 0.28);
  }

  .banner-title {
    color: #f8fafc;
  }
}
</style>
