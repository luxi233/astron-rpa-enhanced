<script setup lang="ts">
import { isEmpty } from 'lodash-es'
import { computed } from 'vue'

import { ATOM_FORM_TYPE, PY_IN_TYPE } from '@/constants/atom'
import { PICK_TYPE_CV } from '@/views/Arrange/config/atom'

import { useFormItemLimitLength, useFormItemRequired, useFormItemSort } from './hooks/useFormItemSort'
import RenderFormType from './RenderFormType.vue'

const { formItem, size = 'default' } = defineProps<{ formItem: RPA.AtomDisplayItem, size?: 'default' | 'small' }>()
const emit = defineEmits(['update'])

// const mainColor = getComputedStyle(document.documentElement).getPropertyValue('--headerFontColorHover')
const iconStyle = { fontSize: '16px', color: 'inherit' }

const { extraItem, editItem } = useFormItemSort()

const renderList = computed(() => {
  const formType = formItem?.formType?.type ?? ''

  if (Array.isArray(formItem.value)) {
    formItem.value.forEach((i) => {
      if (i.type === PY_IN_TYPE)
        formItem.isExpr = true
    })
  }
  let formTypeArr: string[] = []
  if (Object.is(formType, ATOM_FORM_TYPE.RESULT)) {
    formTypeArr = [ATOM_FORM_TYPE.INPUT, ATOM_FORM_TYPE.VARIABLE]
  }
  else if (Object.is(formType, ATOM_FORM_TYPE.PICK)) {
    switch (formItem.formType.params.use) {
      case PICK_TYPE_CV:
        formTypeArr = [ATOM_FORM_TYPE.INPUT, ATOM_FORM_TYPE.CV_IMAGE, ATOM_FORM_TYPE.CVPICK]
        break
      default:
        formTypeArr = [ATOM_FORM_TYPE.INPUT, ATOM_FORM_TYPE.ELEMENT, ATOM_FORM_TYPE.PICK, ATOM_FORM_TYPE.VARIABLE]
        break
    }
  }
  else if (Object.is(formType, ATOM_FORM_TYPE.CONTENTPASTE)) {
    formTypeArr = [ATOM_FORM_TYPE.INPUT, ATOM_FORM_TYPE.PYTHON, ATOM_FORM_TYPE.VARIABLE, ATOM_FORM_TYPE.CONTENTPASTE]
  }
  else {
    formTypeArr = formType.split('_')
  }

  return {
    editList: editItem.filter(item => formTypeArr.includes(item.type)),
    extraList: extraItem.filter(item => formTypeArr.includes(item.type)),
  }
})
</script>

<template>
  <div class="form-item-container w-full flex items-center" :class="[`form-item-container__${size}`]">
    <div
      v-if="!isEmpty(renderList.editList)"
      :style="{ width: `calc(100% - ${renderList.extraList.length * 40}px)` }"
      class="same-container editor-container flex items-center text-[#1D2129] dark:text-[rgba(255,255,255,0.88)] bg-[#F7F8FA] dark:bg-[rgba(255,255,255,0.06)] border border-[#E8EAEE] dark:border-white/[0.1] transition-all"
      :class="[useFormItemRequired(formItem) || !useFormItemLimitLength(formItem) ? 'tip-required' : 'active-container']"
    >
      <RenderFormType
        v-for="item in renderList.editList"
        :key="item.type"
        :item-type="item.type"
        :item-data="formItem"
        :icon-style="iconStyle"
        :var-type="formItem.types"
        @update="emit('update')"
      />
    </div>
    <div
      v-if="!isEmpty(renderList.extraList)"
      class="w-full cursor-pointer flex items-center flex-1"
      :class="[!isEmpty(renderList.editList) ? 'same-container extra-btn justify-center ml-2.5 text-[#4E5969] dark:text-[rgba(255,255,255,0.85)] bg-[#F7F8FA] dark:bg-[rgba(255,255,255,0.06)] border border-[#E8EAEE] dark:border-white/[0.1] hover:border-[#EF4B4B]/40 hover:text-[#EF4B4B] transition-colors' : '']"
    >
      <RenderFormType
        v-for="item in renderList.extraList"
        :key="item.type"
        :item-type="item.type"
        :item-data="formItem"
        :icon-style="iconStyle"
        :var-type="formItem.types"
        @update="emit('update')"
      />
    </div>
  </div>
</template>

<style lang="scss" scoped>
.form-item-container {
  .same-container {
    border-radius: 7px;
  }

  .editor-container {
    position: relative;
    padding: 4px 10px;
    font-size: 13px;
    line-height: 22px;
  }

  .active-container {
    &:hover {
      border-color: #d2d7e2;
      background-color: #ffffff;
    }

    &:focus-within {
      background-color: #ffffff;
      border-color: var(--color-primary, #ef4b4b);
      box-shadow: 0 0 0 2px rgba(239, 75, 75, 0.12);
    }
  }

  .tip-required {
    border-color: #ef4b4b;
    background-color: rgba(239, 75, 75, 0.03);
  }

  .extra-btn {
    padding: 0px;
  }
}

.form-item-container__small {
  .editor-container {
    padding: 1px 7px;
  }
}
</style>
