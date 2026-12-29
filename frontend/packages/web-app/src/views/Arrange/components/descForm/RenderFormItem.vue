<script setup lang="ts">
import { computed } from 'vue'

import { ATOM_FORM_TYPE } from '@/constants/atom'
import { PICK_TYPE_CV } from '@/views/Arrange/config/atom'

import { useEditFormType } from './hooks/useEditFormType'
import RenderFormTypeFile from './RenderFormTypeFile.vue'
import RenderFormTypePick from './RenderFormTypePick.vue'
import RenderFormTypeRemote from './RenderFormTypeRemote.vue'
import RenderFormTypeRemoteFiles from './RenderFormTypeRemoteFiles.vue'
import RenderFormTypeSelect from './RenderFormTypeSelect.vue'

const props = defineProps<{
  formItem: RPA.AtomDisplayItem
  desc: string
  id: string
  canEdit: boolean
}>()

const { editItem } = useEditFormType()

const SELECT_TYPES = new Set([
  ATOM_FORM_TYPE.RADIO,
  ATOM_FORM_TYPE.SELECT,
  ATOM_FORM_TYPE.SWITCH,
  ATOM_FORM_TYPE.CHECKBOX,
])

const PICK_TYPES = new Set([ATOM_FORM_TYPE.PICK, ATOM_FORM_TYPE.CVPICK])

// 编辑配置
const editList = computed(() => {
  const { type: formType, params } = props.formItem.formType
  let formTypeArr: string[] = []

  if (formType === ATOM_FORM_TYPE.RESULT) {
    formTypeArr = [ATOM_FORM_TYPE.VARIABLE]
  }
  else if (formType === ATOM_FORM_TYPE.PICK) {
    formTypeArr = params.use === PICK_TYPE_CV
      ? [ATOM_FORM_TYPE.CVPICK]
      : [ATOM_FORM_TYPE.PICK]
  }
  else {
    formTypeArr = formType.split('_')
  }

  return editItem.filter(item => formTypeArr.includes(item.type))
})

const hasEditList = computed(() => editList.value.length > 0)
</script>

<template>
  <span v-if="hasEditList">
    <span
      v-for="item in editList"
      :key="item.type"
      :item-type="item.type"
      :desc="desc"
    >
      <RenderFormTypeSelect
        v-if="SELECT_TYPES.has(item.type)"
        :id="id"
        :item-data="formItem"
        :can-edit="canEdit"
        :desc="desc"
        class="inline-atom-chip inline-atom-chip-action"
      />
      <RenderFormTypeRemote
        v-else-if="item.type === ATOM_FORM_TYPE.REMOTEPARAMS"
        :id="id"
        :item-data="formItem"
        :can-edit="canEdit"
        class="inline-atom-chip inline-atom-chip-action"
      />
      <RenderFormTypeRemoteFiles
        v-else-if="item.type === ATOM_FORM_TYPE.REMOTEFOLDERS"
        :id="id"
        :item-data="formItem"
        class="inline-atom-chip inline-atom-chip-action"
      />
      <RenderFormTypeFile
        v-else-if="item.type === ATOM_FORM_TYPE.FILE"
        :id="id"
        :item-type="item.type"
        :item-data="formItem"
        :can-edit="canEdit"
        :desc="desc"
        class="inline-atom-chip inline-atom-chip-action"
      />
      <RenderFormTypePick
        v-else-if="PICK_TYPES.has(item.type)"
        :id="id"
        :item-type="item.type"
        :can-edit="canEdit"
        :item-data="formItem"
        :desc="desc"
      />
    </span>
  </span>

  <a-tooltip v-else :title="desc">
    <span class="inline-atom-chip inline-atom-chip-var">{{ desc }}</span>
  </a-tooltip>
</template>

<style lang="scss" scoped>
.inline-atom-chip {
  display: inline-block;
  margin: 0 3px;
  padding: 0 6px;
  border-radius: 4px;
  white-space: nowrap;
  font-size: 12px;
  line-height: 20px;
  transition: background-color 0.14s ease, color 0.14s ease;
}

.inline-atom-chip-var {
  background: #f0f4fa;
  color: #2b5aed;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.inline-atom-chip-action {
  background: rgba(239, 75, 75, 0.07);
  color: #dc3a3a;
  cursor: pointer;

  &:hover {
    background: rgba(239, 75, 75, 0.14);
  }
}

:global(.dark) {
  .inline-atom-chip-var {
    background: rgba(59, 130, 246, 0.16);
    color: #93c5fd;
  }

  .inline-atom-chip-action {
    background: rgba(242, 99, 99, 0.16);
    color: #fca5a5;

    &:hover {
      background: rgba(242, 99, 99, 0.24);
    }
  }
}
</style>
