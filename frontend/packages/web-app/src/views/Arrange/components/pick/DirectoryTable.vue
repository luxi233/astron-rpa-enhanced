<!-- @format -->
<script lang="tsx" setup>
import { MinusCircleOutlined, PlusCircleOutlined, PlusOutlined } from '@ant-design/icons-vue'
import type { ColumnsType } from 'ant-design-vue/es/table'
import { useTranslation } from 'i18next-vue'
import { h, nextTick, provide, reactive, ref, watch } from 'vue'

import type { FormRules } from '@/types/common'
import type { AttrFieldsType, NodeFieldsType } from '@/views/Arrange/types/arrangeTools'
import type { VariableTypes } from '@/views/Arrange/types/atomForm'
import { addAttr, addNode } from '@/views/Arrange/utils/elementsUtils'

import AtomConfig from '../atomForm/AtomConfig.vue'
import { getAttrStabilityLevel } from './selectorHealth'

const props = defineProps({
  nodeSource: {
    type: Array<{
      _version?: string
      _checkDisabled?: boolean
      _addDisabled?: boolean
      _deleteDisabled?: boolean
      value: string
      checked: boolean
      tag: string
      attrs?: any[]
    }>,
    default: () => [],
  },
  nodeFields: {
    type: Object as () => NodeFieldsType,
    default: () => ({
      name: 'name',
      value: 'value',
      checked: 'checked',
    }),
  },
  attrFields: {
    type: Object as () => AttrFieldsType,
    default: () => ({
      name: 'name',
      type: 'type',
      value: 'value',
      checked: 'checked',
    }),
  },
})

const currentNodeIndex = ref(0) // 当前节点索引
const openAddNode = ref(false) // 是否打开添加节点弹窗
const addNodeFormRef = ref(null) // 添加节点表单引用
const addNodeForm = reactive({ name: '' })
const currentKey = ref('') // 当前选中的节点key
const { t } = useTranslation()

const rules = reactive<FormRules>({
  name: [{
    required: true,
    message: t('enter'),
    trigger: 'change',
    validator: async (_rule, value) => {
      if (!value.replace(/\s+/g, '')) {
        return Promise.reject(new Error(t('enter')))
      }
      else {
        return Promise.resolve()
      }
    },
  }],
})
provide<VariableTypes>('variableType', 'globalVariables')
// 节点行点击事件
function nodeRowClick(record, index) {
  currentNodeIndex.value = index
  props.nodeSource[currentNodeIndex.value].attrs = record.attrs
}
// 添加属性
function addAttrNode() {
  const node = props.nodeSource[currentNodeIndex.value]
  const index = props.nodeSource[currentNodeIndex.value].attrs.length
  const attr = addAttr(node._version, index)
  props.nodeSource[currentNodeIndex.value].attrs.push(attr)
  nextTick(() => {
    // 滚动到最后一行
    const dom = document.querySelector('#attrTable table tbody tr:last-child')
    dom?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  })
}
// 删除属性
function deleteNode(index) {
  props.nodeSource[currentNodeIndex.value].attrs.splice(index, 1)
}
// 属性列
function customRowFn(record, index) {
  return {
    onClick: () => {
      nodeRowClick(record, index)
    },
  }
}
// 节点class
function rowClassNameFn(record, index) {
  return index === currentNodeIndex.value ? 'bg-[#4E68F6]/[0.1]' : ''
}
// 删除属性
function confirmDeleteAttr(index) {
  deleteNode(index)
}
// 删除节点
function confirmDeleteNode(index) {
  props.nodeSource.splice(index, 1)
}
function addNodeSource(index) {
  currentNodeIndex.value = index
  openAddNode.value = true
}
function okAddNode() {
  addNodeFormRef.value.validateFields(['name']).then((valid: any) => {
    if (valid) {
      openAddNode.value = false
      const originNode = JSON.parse(JSON.stringify(props.nodeSource[currentNodeIndex.value]))
      originNode.tag = addNodeForm.name
      originNode.value = addNodeForm.name
      const node = addNode(originNode._version, originNode)
      props.nodeSource.splice(currentNodeIndex.value + 1, 0, node)
      nodeRowClick(node, currentNodeIndex.value + 1)
    }
  })
}
function cancelAddNode() {
  openAddNode.value = false
  addNodeFormRef.value.resetFields()
}
// 节点列
const nodeColumns = reactive<ColumnsType>([
  {
    title: t('elementNode'),
    align: 'left',
    children: [
      {
        title: t('enable'),
        dataIndex: 'checked',
        key: props.nodeFields.checked,
        width: 15,
        align: 'center',
      },
      {
        title: t('node'),
        dataIndex: 'value',
        key: 'value',
        width: 30,
        ellipsis: true,
      },
      {
        title: t('operate'),
        dataIndex: 'operation',
        key: 'operation',
        width: 20,
        align: 'center',
      },
    ],
  },
])
// 属性列
const attrColumns = reactive<ColumnsType>([
  {
    title: t('attributeNode'),
    align: 'left',
    children: [
      {
        title: t('enable'),
        dataIndex: 'checked',
        key: props.attrFields.checked,
        width: 15,
        align: 'center',
      },
      {
        title: t('attributeName'),
        dataIndex: 'name',
        key: props.attrFields.name,
        width: 30,
        ellipsis: true,
      },
      {
        title: t('matchingMethod'),
        dataIndex: 'type',
        key: props.attrFields.type,
        width: 40,
      },
      {
        title: t('value'),
        dataIndex: 'value',
        key: props.attrFields.value,
        width: 70,
        ellipsis: true,
      },
      {
        title: t('operate'),
        dataIndex: 'attrOper',
        key: 'attrOper',
        width: 20,
        align: 'center',
      },
    ],
  },
])

function getRecordStability(record: any) {
  const rawVal = record?.variableValue?.value
  const textVal = Array.isArray(rawVal)
    ? rawVal.map((v: any) => (typeof v === 'object' ? v?.value ?? '' : String(v ?? ''))).join('')
    : String(rawVal ?? record?.value ?? '')
  return getAttrStabilityLevel(record?.name, textVal)
}

watch(() => props.nodeSource, () => {
  currentNodeIndex.value = 0 // 重置当前节点索引
  currentKey.value = Math.random().toString(36).substring(2, 15) // 更新当前key以触发attrTable重新渲染
}, { immediate: true })
</script>

<template>
  <div class="directory-table normal-border">
    <a-row>
      <a-col :span="7" class="nodeCol font-size-12 border-right">
        <a-table
          class="node-table"
          table-layout="fixed"
          :columns="nodeColumns"
          :data-source="nodeSource"
          :pagination="false"
          :custom-row="customRowFn"
          :scroll="{ y: 185 }"
          :row-class-name="rowClassNameFn"
        >
          <template #bodyCell="{ column, record, index }">
            <template v-if="column.key === 'checked'">
              <a-checkbox v-model:checked="record.checked" :disabled="record._checkDisabled" />
            </template>
            <template v-else-if="column.key === 'operation'">
              <a-tooltip :title="$t('addNode')">
                <PlusCircleOutlined class="text-blue-500" @click="addNodeSource(index)" />
              </a-tooltip>
              <a-popconfirm
                :title="$t('deleteNodeConfirm')"
                :ok-text="$t('yes')"
                :cancel-text="$t('no')"
                @confirm="confirmDeleteNode(index)"
              >
                <MinusCircleOutlined class="text-blue-500 ml-2" />
              </a-popconfirm>
            </template>
            <template v-else>
              <input v-model="record.value" type="text" class="node-input font-size-12" :disabled="record._valueDisabled" :maxlength="32">
              <!-- <span contenteditable="true">{{ record.value }}</span> -->
            </template>
          </template>
        </a-table>
      </a-col>
      <a-col :span="17" class="nodeCol font-size-12">
        <a-table id="attrTable" :key="currentKey" class="attr-table" table-layout="fixed" :columns="attrColumns" :data-source="nodeSource[currentNodeIndex]?.attrs" :pagination="false" :scroll="{ y: 155 }">
          <template #bodyCell="{ column, record, index }">
            <template v-if="column.key === 'checked'">
              <a-checkbox v-model:checked="record.checked" :disabled="record._checkDisabled" />
            </template>
            <template v-else-if="column.key === 'name'">
              <div class="attr-name-cell">
                <a-tooltip
                  v-if="getRecordStability(record) === 'stable'"
                  title="高稳定性语义属性（推荐勾选）"
                >
                  <span class="stability-dot stability-dot--stable" />
                </a-tooltip>
                <a-tooltip
                  v-else-if="getRecordStability(record) === 'dynamic'"
                  title="疑似动态哈希或瞬态属性，页面更新后可能失效"
                >
                  <span class="stability-dot stability-dot--dynamic" />
                </a-tooltip>
                <a-input v-model:value="record.name" class="attr-input font-size-12" :disabled="record._nameDisabled" :maxlength="64" />
              </div>
            </template>
            <template v-else-if="column.key === 'type'">
              <a-select v-model:value="record.type" class="attr-select  font-size-12" :disabled="record._typeDisabled">
                <a-select-option v-for="item in record._typesPattern" :key="item.value" class="font-size-12" :value="item.value">
                  {{ $t(item.label) }}
                </a-select-option>
              </a-select>
            </template>
            <template v-else-if="column.key === 'value'">
              <a-tooltip v-if="record.type === 2" :title="$t('regexTooltip')">
                <AtomConfig :key="`${currentNodeIndex}${index}`" class="font-size-12" :form-item="record.variableValue" />
              </a-tooltip>
              <AtomConfig v-else :key="`${currentNodeIndex}${index}`" class="font-size-12" :form-item="record.variableValue" />
            </template>
            <template v-else-if="column.key === 'attrOper'">
              <a-popconfirm
                :title="$t('pick.deleteCurrentNodeConfirm')"
                :ok-text="$t('yes')"
                :cancel-text="$t('no')"
                @confirm="confirmDeleteAttr(index)"
              >
                <MinusCircleOutlined style="color: #4E68F6;" />
              </a-popconfirm>
            </template>
            <template v-else>
              <span>{{ record.value }}</span>
            </template>
          </template>
        </a-table>
        <div class="add-attr-bar">
          <a-button type="text" class="add-attr flex items-center justify-center font-size-12" size="small" :icon="h(PlusOutlined)" @click="addAttrNode">
            {{ $t('addAttribute') }}
          </a-button>
        </div>
      </a-col>
    </a-row>
    <a-modal v-model:open="openAddNode" :width="400" :title="$t('addNode')" :ok-text="$t('confirm')" :cancel-text="$t('cancel')" @ok="okAddNode" @cancel="cancelAddNode">
      <a-form ref="addNodeFormRef" :model="addNodeForm" :rules="rules">
        <a-form-item :label="$t('elementNode')" :label-col="{ span: 6 }" :wrapper-col="{ span: 18 }" name="name">
          <a-input v-model:value="addNodeForm.name" :placeholder="$t('enter')" :maxlength="64" />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style lang="scss" scoped>
.directory-table {
  :deep(.ant-table-wrapper .ant-table-container .ant-table-body::-webkit-scrollbar) {
    width: 6px;
    background-color: #f5f5f5;
  }

  :deep(.ant-table-wrapper .ant-table-container .ant-table-body::-webkit-scrollbar-thumb) {
    background-color: #cecece;
  }

  :deep(.form-item-container .editor-container) {
    margin: 2px 0px;
    padding: 4px;
  }

  :deep(.editor) {
    max-height: 88px;
    overflow-y: auto;
  }

  :deep(.ant-select-single .ant-select-selector .ant-select-selection-item) {
    font-size: 12px;
  }
}

.font-size-12 {
  font-size: 12px;
}

.directory-table :deep(.ant-table-body) {
  padding-bottom: 12px;
  box-sizing: border-box;
}

.nodeCol {
  display: flex;
  flex-direction: column;
  max-height: 276px;
  height: 276px;
  overflow: hidden;
}
.node-table,
.attr-table {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.border-right {
  border-right: 1px solid $color-border;
}

.node-input {
  width: 100%;
  display: inline-block;
  height: 28px;
  outline: none;
  padding: 0px 4px;
  background: transparent;
}

.node-input:focus {
  border-bottom: 1px solid #4e68f6;
}

.attr-name-cell {
  display: flex;
  align-items: center;
  gap: 4px;
}

.stability-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
  cursor: help;
}

.stability-dot--stable {
  background-color: #52c41a;
}

.stability-dot--dynamic {
  background-color: #fa8c16;
}

.attr-input {
  height: 28px;
}

.attr-select {
  height: 28px;
  width: 90%;

  :deep(.ant-select-selector) {
    height: 28px;
  }
}

.add-attr-bar {
  flex-shrink: 0;
  padding: 4px 10px;
  border-top: 1px solid $color-border;
}

.add-attr {
  padding: 0 4px;
}

:deep(.ant-table-wrapper .ant-table-thead > tr > th),
:deep(.ant-table-thead > tr > th) {
  font-weight: 600;
}

:deep(.ant-table-wrapper .ant-table-thead > tr > th),
:deep(.ant-table-thead > tr > th),
:deep(.ant-table-tbody > tr > td) {
  padding: 5px 3px;
  font-size: 12px;
  // color: rgb(29, 29, 29);
}

:deep(.ant-table-row-cell-hover) {
  background: rgb(78, 104, 246, 0.05);
}

:deep(.ant-table-wrapper .ant-table-tbody > tr.ant-table-row:hover > td) {
  background: rgb(78, 104, 246, 0.05);
}
</style>
