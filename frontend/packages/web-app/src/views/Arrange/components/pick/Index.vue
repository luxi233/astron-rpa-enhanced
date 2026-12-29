<!-- 元素编辑器 -->
<script lang="ts" setup>
import {
  AimOutlined,
  BorderOuterOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  CloseOutlined,
  CopyOutlined,
  DeleteOutlined,
  ExclamationCircleOutlined,
  RedoOutlined,
  ThunderboltOutlined,
  ToolOutlined,
  UnorderedListOutlined,
} from '@ant-design/icons-vue'
import { NiceModal } from '@rpa/components'
import { Image, message } from 'ant-design-vue'
import { useTranslation } from 'i18next-vue'
import { throttle } from 'lodash-es'
import { computed, h, onBeforeUnmount, onMounted, ref, toRaw, watch } from 'vue'

import { isBase64Image, trimBase64Header } from '@/utils/common'

import { getImageURL } from '@/api/http/env'
import { useElementsStore } from '@/stores/useElementsStore'
import { usePickStore } from '@/stores/usePickStore'
import type { PickElementType } from '@/types/resource.d'
import {
  CUSTOM_OPTIONS,
  CUSTOMIZATION,
  MATCH_OPTIONS,
  VISUALIZATION,
} from '@/views/Arrange/config/pick'
import {
  elementCustomFormat,
  elementCustomFormatRecover,
  elementDirectoryFormat,
  elementDirectoryFormatRecover,
} from '@/views/Arrange/utils/elementsUtils'

import CustomTable from './CustomTable.vue'
import DirectoryTable from './DirectoryTable.vue'
import PickForm from './PickForm.vue'
import { repairElementByDiff } from './diffRepair'
import { evaluateSelectorHealth, optimizeNodeSource } from './selectorHealth'
import { generalizeSimilarElements } from './similarElement'

defineProps({
  isContinue: {
    type: Boolean,
    default: false,
  },
})

const modal = NiceModal.useModal()
const loading = ref('')
const singleLoading = ref('') // 某个按钮loading状态
const useElements = useElementsStore()
const usePick = usePickStore()
const { t } = useTranslation()

const pickerType = ref('') // 拾取类型
const similarButton = ref(false) // 是否可以拾取相似元素
const similarCount = ref(0) // 相似元素数量
const formOption = ref({
  pickName: '', // 拾取元素名称
  editXPathType: VISUALIZATION, // xpath类型，可视化/自定义/ 单选
  customOptions: CUSTOM_OPTIONS, // 编辑类型[可视化/自定义]
  matchTypes: [], // 匹配类型 多选
  matchOptions: MATCH_OPTIONS, // 匹配方式
  pickType: 'web', // 拾取类型
})
const pickFormRef = ref() // 表单ref
const customData = ref([]) // 自定义数据
const nodeSourceData = ref([]) // 可视化数据
const detailElementData = ref<PickElementType>({
  // 元素详情
  app: '',
  version: '',
  type: 'uia',
  path: null,
})
const isShadow = ref(false) // 是否是阴影元素
const validationState = ref<{ status: 'idle' | 'unique' | 'multiple' | 'failed', count?: number, text?: string }>({ status: 'idle' })
const anchorEnabled = ref(true)
const anchorInfo = ref<Record<string, any> | null>(null)
const repairBaselineNodes = ref<any[] | null>(null)
const similarBaselineNodes = ref<any[] | null>(null)

const ANCHOR_RELATION_LABELS: Record<string, string> = {
  'left': '左侧标签',
  'top': '上方标签',
  'right': '右侧标签',
  'bottom': '下方标签',
  'label-for': 'Label 关联',
  'wrapping-label': '包裹 Label',
  'aria-labelledby': 'ARIA 标签',
  'table-header': '表格列头',
}

const selectorHealth = computed(() =>
  evaluateSelectorHealth(
    nodeSourceData.value,
    Boolean(anchorInfo.value && anchorEnabled.value && (String(anchorInfo.value.text || '').trim() || anchorInfo.value.selector)),
  ),
)

function handleAddManualAnchor() {
  const lastNode = nodeSourceData.value[nodeSourceData.value.length - 1]
  const targetTag = lastNode?.tag || lastNode?.value || ''
  anchorInfo.value = {
    text: '',
    relation: 'left',
    captured: false,
    ...(detailElementData.value.type === 'web' ? { targetTag } : { target_tag: targetTag }),
  }
  anchorEnabled.value = true
}

function handleRemoveAnchor() {
  anchorInfo.value = null
  anchorEnabled.value = false
}

const handlePickAnchor = throttle(
  () => {
    const targetElement = getLatestCurrentElementData(false)
    singleLoading.value = 'pickAnchor'
    usePick.pickAnchor(targetElement, (res) => {
      singleLoading.value = ''
      if (res.success && res.anchor) {
        const lastNode = nodeSourceData.value[nodeSourceData.value.length - 1]
        const targetTag = lastNode?.tag || lastNode?.value || ''
        anchorInfo.value = {
          ...res.anchor,
          ...(detailElementData.value.type === 'web' ? { targetTag } : { target_tag: targetTag }),
        }
        anchorEnabled.value = true
        const relLabel = ANCHOR_RELATION_LABELS[res.anchor.relation] || res.anchor.relation || '相对位置'
        message.success(`锚点捕获成功：「${res.anchor.text || '静态锚点'}」（${relLabel}）`)
      }
    })
  },
  1200,
  { leading: true, trailing: false },
)

const liveSelectorPreview = computed(() => {
  const checkedNodes = (nodeSourceData.value || []).filter((n: any) => n && n.checked)
  if (checkedNodes.length === 0)
    return ''
  const isWeb = formOption.value.pickType === 'web'
  const segs = checkedNodes.map((n: any) => {
    const tag = n.tag || n.value || '*'
    const preds = (n.attrs || [])
      .filter((a: any) => a && a.checked)
      .map((a: any) => {
        const rawVal = a.variableValue?.value
        const val = Array.isArray(rawVal)
          ? rawVal.map((v: any) => (typeof v === 'object' ? v?.value ?? '' : String(v ?? ''))).join('')
          : String(rawVal ?? a.value ?? '')
        if (a.name === 'index')
          return isWeb ? `position()=${val}` : `index=${val}`
        if (a.name === 'text' && isWeb)
          return a.type === 1 ? `contains(text(),"${val}")` : `text()="${val}"`
        return isWeb ? `@${a.name}="${val}"` : `${a.name}="${val}"`
      })
    return preds.length > 0 ? `${tag}[${preds.join(isWeb ? ' and ' : ', ')}]` : tag
  })
  return isWeb ? `//${segs.join('/')}` : segs.join(' > ')
})

function handleCopyPreview() {
  if (!liveSelectorPreview.value)
    return
  navigator.clipboard?.writeText(liveSelectorPreview.value).then(() => {
    message.success('已复制选择器路径')
  }).catch(() => {
    message.warning('复制失败，请手动选中复制')
  })
}

function handleEditorKeydown(e: KeyboardEvent) {
  if (usePick.isPicking || usePick.isChecking)
    return
  const mod = e.metaKey || e.ctrlKey
  if (mod && e.key.toLowerCase() === 's') {
    e.preventDefault()
    handleOk(false)
  }
  else if (mod && e.key === 'Enter') {
    e.preventDefault()
    handleValidateElement()
  }
  else if (e.altKey && e.key.toLowerCase() === 'o' && formOption.value.editXPathType === VISUALIZATION && !isShadow.value) {
    e.preventDefault()
    handleOptimizeSelector()
  }
}

onMounted(() => window.addEventListener('keydown', handleEditorKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', handleEditorKeydown))

/**
 * 取消
 */
function handleCancel() {
  // 重新拾取过程中不允许关闭弹窗
  if (usePick.isPicking)
    return

  modal.hide()
  useElements.resetCurrentElement()
}

/**
 * 获取当前元素最新数据
 * 处理部分数据格式
 */
function getLatestCurrentElementData(isSave: boolean) {
  const { version, type } = detailElementData.value
  let elementPathData
  let elementData
  if (type === 'web') {
    const customDataMap = toRaw(
      elementCustomFormatRecover(version, type, customData.value),
    ) // url, xpath, cssSelector
    const pathDirs = toRaw(
      elementDirectoryFormatRecover(version, type, nodeSourceData.value),
    ) // pathDirs
    elementPathData = {
      ...detailElementData.value.path,
      ...customDataMap,
      pathDirs,
      checkType: formOption.value.editXPathType,
      matchTypes: formOption.value.matchTypes,
    }
    const hasValidAnchor = Boolean(
      anchorInfo.value
      && anchorEnabled.value
      && (String(anchorInfo.value.text || '').trim() || anchorInfo.value.selector),
    )
    if (hasValidAnchor && anchorInfo.value) {
      const rawAnchorCopy: Record<string, any> = { ...toRaw(anchorInfo.value), text: String(anchorInfo.value.text || '').trim() }
      if (isSave && rawAnchorCopy.imageUrl && isBase64Image(rawAnchorCopy.imageUrl)) {
        delete rawAnchorCopy.imageUrl
      }
      elementPathData.anchor = rawAnchorCopy
    }
    else {
      delete elementPathData.anchor
    }
    if (isSave) {
      // 删除掉不需要的数据
      'img' in detailElementData.value && delete detailElementData.value.img
      'similarCount' in elementPathData && delete elementPathData.similarCount
      'rect' in elementPathData && delete elementPathData.rect
    }
    elementData = {
      ...detailElementData.value, // 元素外层数据
      path: elementPathData, // 元素路径数据
    }
  }
  else {
    elementPathData = elementDirectoryFormatRecover(
      version,
      type,
      nodeSourceData.value,
    ) // path 数据
    const selfImg = useElements.currentElement.imageUrl
    const parentImg = useElements.currentElement.parentImageUrl
    // 保存时若是base64图片，则不保存base64
    const img = isSave
      ? {
          self: isBase64Image(selfImg) ? '' : selfImg,
          parent: isBase64Image(parentImg) ? '' : parentImg,
        }
      : {
          self: isBase64Image(selfImg) ? trimBase64Header(selfImg) : selfImg,
          parent: isBase64Image(parentImg)
            ? trimBase64Header(parentImg)
            : parentImg,
        }
    elementData = {
      ...detailElementData.value, // 元素数据
      img,
      path: elementPathData,
    }
    const hasValidUiaAnchor = Boolean(
      anchorInfo.value
      && anchorEnabled.value
      && (String(anchorInfo.value.text || '').trim() || anchorInfo.value.selector),
    )
    if (hasValidUiaAnchor && anchorInfo.value) {
      const rawAnchorCopy: Record<string, any> = { ...toRaw(anchorInfo.value), text: String(anchorInfo.value.text || '').trim() }
      if (isSave && rawAnchorCopy.imageUrl && isBase64Image(rawAnchorCopy.imageUrl)) {
        delete rawAnchorCopy.imageUrl
      }
      elementData.anchor = rawAnchorCopy
    }
    else {
      delete elementData.anchor
    }
    if (elementData.picker_type === 'SIMILAR') {
      // uia 相似度元素，保存时变更 字段
      elementData.img = {
        self: isBase64Image(selfImg) ? '' : selfImg,
        parent: isBase64Image(parentImg) ? '' : parentImg,
      }
      elementData.similar_count ? delete elementData.similar_count : ''
    }
  }
  return elementData
}
/**
 * 继续拾取
 */
function pickContinue() {
  usePick.newPick('', () => {
    loading.value = ''
  })
}
function saveBtnLoading(btn: string) {
  return loading.value === btn
}
function saveBtnDisabled() {
  return loading.value !== '' || usePick.isPicking || usePick.isChecking
}

/**
 * 保存元素
 */
const handleOk = throttle(
  async (saveContinue: boolean) => {
    const valid = await pickFormRef.value.validateName()
    if (!valid)
      return

    const elementData = getLatestCurrentElementData(true)
    const name = formOption.value.pickName.trim()
    if (name === '') {
      message.error(t('enterElementName'))
      return
    }

    if (useElements.checkName(name, useElements.currentElement.id)) {
      message.error(t('sameNameExists'))
      return
    }

    loading.value = saveContinue ? 'save_continue' : 'save'
    await useElements.saveElement(elementData, name, !saveContinue)
    loading.value = ''

    modal.hide()
    useElements.resetCurrentElement()
    // 继续开启拾取
    saveContinue && pickContinue()
  },
  1500,
  { leading: true, trailing: false },
)

/**
 * 校验元素
 */
const handleValidateElement = throttle(
  () => {
    const elementData = getLatestCurrentElementData(false)
    const element = JSON.stringify(elementData)
    validationState.value = { status: 'idle' }
    usePick.startCheck(pickerType.value, element, (res: any) => {
      if (res?.success) {
        let payload: any = res?.data?.data ?? res?.data
        if (typeof payload === 'string') {
          try {
            payload = JSON.parse(payload)
          }
          catch {
            // keep raw string
          }
        }
        let matchCount = 1
        if (typeof payload?.count === 'number' && payload.count >= 0) {
          matchCount = payload.count
        }
        else if (Array.isArray(payload?.rect)) {
          matchCount = payload.rect.length
        }
        else if (Array.isArray(res?.data?.rect)) {
          matchCount = res.data.rect.length
        }

        const isSimilarMode = pickerType.value === 'SIMILAR' || similarCount.value > 0
        if (isSimilarMode) {
          similarCount.value = matchCount
          if (matchCount > 1) {
            validationState.value = {
              status: 'unique',
              count: matchCount,
              text: `校验通过（共匹配到 ${matchCount} 个相似元素）`,
            }
          }
          else {
            validationState.value = {
              status: 'multiple',
              count: matchCount,
              text: '仅匹配到 1 个元素（当前为相似元素模式，可放宽条目属性或重新拾取相似元素）',
            }
          }
        }
        else if (matchCount > 1) {
          validationState.value = {
            status: 'multiple',
            count: matchCount,
            text: `匹配到 ${matchCount} 个元素，建议收紧属性或启用锚点`,
          }
        }
        else {
          validationState.value = {
            status: 'unique',
            count: 1,
            text: '校验通过（唯一匹配）',
          }
        }
        message.success(t('validationSuccess'))
      }
      else {
        validationState.value = {
          status: 'failed',
          count: 0,
          text: res?.data?.errorMsg || '未找到元素，建议点击「一键优化」或重新拾取',
        }
      }
    })
  },
  1500,
  { leading: true, trailing: false },
)

/**
 * 一键优化选择器（参考影刀优化元素：自动过滤动态哈希并勾选高稳定语义属性）
 */
function handleOptimizeSelector() {
  const result = optimizeNodeSource(nodeSourceData.value)
  if (result.changedCount === 0) {
    message.info('当前选择器属性已处于较优状态')
  }
  else {
    message.success(`已优化：剔除 ${result.droppedDynamic} 项易变属性，启用 ${result.enabledStable} 项稳定属性`)
  }
}

/**
 * 修复元素（参考影刀双样本 Diff 修复：记录当前旧路径，重指目标后自动求属性交集剔除漂移项）
 */
const handleRepairElement = throttle(
  () => {
    similarBaselineNodes.value = null
    repairBaselineNodes.value = JSON.parse(JSON.stringify(toRaw(nodeSourceData.value)))
    singleLoading.value = 'repair'
    const type = pickerType.value === 'SIMILAR' ? 'ELEMENT' : pickerType.value
    usePick.repick(type, false, '', () => {
      singleLoading.value = ''
    })
  },
  1500,
  { leading: true, trailing: false },
)

/**
 * 相似元素双样本自动泛化：记录第 1 项路径，拾取列表/表格中的第 2 项后自动泛化重复层级的索引与条目属性
 */
const handleGeneralizeSimilar = throttle(
  () => {
    repairBaselineNodes.value = null
    similarBaselineNodes.value = JSON.parse(JSON.stringify(toRaw(nodeSourceData.value)))
    singleLoading.value = 'generalize'
    const type = pickerType.value === 'SIMILAR' ? 'ELEMENT' : pickerType.value
    usePick.repick(type, false, '', () => {
      singleLoading.value = ''
    })
  },
  1500,
  { leading: true, trailing: false },
)

/**
 * 重新拾取
 */
const rePick = throttle(
  () => {
    singleLoading.value = 'rePick'
    const type = pickerType.value === 'SIMILAR' ? 'ELEMENT' : pickerType.value // 相似元素重新拾取，需要切换为 ELEMENT
    usePick.repick(type, false, '', () => {
      singleLoading.value = ''
    }) // 无需弹窗
  },
  1500,
  { leading: true, trailing: false },
)
/**
 * 相似元素拾取
 */
const similarPick = throttle(
  () => {
    singleLoading.value = 'similarPick'
    const elementData = getLatestCurrentElementData(false)
    usePick.similarPick(elementData, () => {
      singleLoading.value = ''
    })
  },
  1500,
  { leading: true, trailing: false },
)

// 监听  useElements.currentElement 的变化更新展示
watch(
  () => useElements.currentElement,
  (newVal) => {
    if (newVal.elementData) {
      const eleData = JSON.parse(newVal.elementData)
      // console.log('eleData: ', eleData)
      const { version, type, path, picker_type, similar_count } = eleData
      // 当前元素名称
      formOption.value.pickName = newVal.name
      // 当前元素数据
      detailElementData.value = eleData
      // 拾取类型
      pickerType.value = picker_type
      // 自定义编辑元素
      customData.value = elementCustomFormat(version, type, path)
      // 设置相似拾取按钮展示
      similarButton.value = ['web', 'uia'].includes(type)
      formOption.value.pickType = type
      // 若是相似元素，获取到相似元素个数
      if (type === 'web') {
        const { checkType, matchTypes, shadowRoot } = path
        // 相似元素个数
        similarCount.value = path.similarCount ? path.similarCount : 0 // 设置相似元素个数
        // 设置元素展示类型, shadowRoot 为 true 时，展示自定义
        formOption.value.editXPathType = checkType || VISUALIZATION
        formOption.value.editXPathType = shadowRoot
          ? CUSTOMIZATION
          : formOption.value.editXPathType
        isShadow.value = shadowRoot
        formOption.value.customOptions = shadowRoot
          ? CUSTOM_OPTIONS.filter(item => item.value === CUSTOMIZATION)
          : CUSTOM_OPTIONS
        // 设置元素匹配类型
        formOption.value.matchTypes = matchTypes || []
      }
      else if (type === 'uia') {
        similarCount.value = picker_type === 'SIMILAR' ? similar_count : 0 // 设置相似元素个数
        formOption.value.customOptions = CUSTOM_OPTIONS.filter(
          item => item.value === VISUALIZATION,
        )
      }
      else {
        formOption.value.customOptions = CUSTOM_OPTIONS.filter(
          item => item.value === VISUALIZATION,
        )
      }
      // 同步锚点信息与重置校验状态
      const rawAnchor = type === 'web' ? path?.anchor : eleData?.anchor
      anchorInfo.value = rawAnchor ? { ...rawAnchor } : null
      anchorEnabled.value = Boolean(rawAnchor)
      validationState.value = { status: 'idle' }
      // 可视化编辑元素（若处于修复模式，则与旧节点树做双样本 Diff 求交集）
      const formattedNodes = elementDirectoryFormat(version, type, path)
      if (repairBaselineNodes.value && repairBaselineNodes.value.length > 0) {
        const diffRes = repairElementByDiff(repairBaselineNodes.value, formattedNodes)
        nodeSourceData.value = diffRes.repairedNodes
        repairBaselineNodes.value = null
        message.success(`元素修复完成：自动剔除 ${diffRes.removedVolatileCount} 项漂移属性，保留 ${diffRes.keptStableCount} 项稳定交集`)
      }
      else if (similarBaselineNodes.value && similarBaselineNodes.value.length > 0) {
        const simRes = generalizeSimilarElements(similarBaselineNodes.value, formattedNodes)
        nodeSourceData.value = simRes.generalizedNodes
        similarBaselineNodes.value = null
        if (simRes.isValidSimilar) {
          message.success(`相似元素泛化完成：已放松 ${simRes.generalizedLevels.length} 个重复层级的 ${simRes.relaxedAttrCount} 项条目属性`)
        }
        else {
          message.warning(simRes.reason || '未检测到可泛化的相似层级')
        }
      }
      else {
        nodeSourceData.value = formattedNodes
      }
    }
  },
  { immediate: true, deep: true },
)
</script>

<template>
  <a-modal
    v-bind="NiceModal.antdModal(modal)"
    destroy-on-close
    centered
    :width="780"
    :z-index="10"
    :title="$t('elementPicking')"
    class="pickModal"
    :keyboard="false"
    :mask-closable="false"
  >
    <template #closeIcon>
      <CloseOutlined
        :class="saveBtnDisabled() ? 'not-allowed' : ''"
        @click.stop="handleCancel"
      />
    </template>
    <template #footer>
      <a-button key="back" :disabled="saveBtnDisabled()" @click="handleCancel">
        {{ $t("cancel") }}
      </a-button>
      <a-button
        v-if="isContinue"
        key="save_continue"
        type="primary"
        :loading="saveBtnLoading('save_continue')"
        :disabled="saveBtnDisabled()"
        @click="
          () => {
            handleOk(true);
          }
        "
      >
        {{ $t("saveAndContinue") }}
      </a-button>
      <a-button
        key="save"
        type="primary"
        :loading="saveBtnLoading('save')"
        :disabled="saveBtnDisabled()"
        @click="handleOk(false)"
      >
        {{ $t("done") }}
      </a-button>
    </template>
    <div class="pickWrapper">
      <a-row class="pickWrapper-option" :gutter="12">
        <a-col :span="5">
          <div
            class="pickWrapper-img border border-border mt-4 flex justify-center align-center"
          >
            <Image
              v-if="useElements.currentElement.imageUrl"
              :title="$t('fullSizeImage')"
              :src="getImageURL(useElements.currentElement.imageUrl)"
            />
          </div>
        </a-col>
        <a-col :span="8" class="pl-2">
          <div class="pickWrapper-buttons mt-4">
            <a-button
              size="small"
              :icon="h(RedoOutlined)"
              :loading="singleLoading === 'rePick' && usePick.isPicking"
              :disabled="usePick.isPicking || usePick.isChecking"
              class="font-size-12 inline-flex-center"
              @click="rePick"
            >
              {{ $t("rePickupElement") }}
            </a-button>
          </div>
          <div class="pickWrapper-buttons mt-2">
            <a-button
              class="font-size-12 inline-flex-center"
              :icon="h(BorderOuterOutlined)"
              size="small"
              :loading="usePick.isChecking"
              :disabled="usePick.isPicking"
              @click="handleValidateElement"
            >
              {{ $t("validateElement") }}
            </a-button>
          </div>
          <div class="pickWrapper-buttons mt-2">
            <a-button
              v-if="similarButton"
              size="small"
              :icon="h(UnorderedListOutlined)"
              :loading="singleLoading === 'similarPick' && usePick.isPicking"
              :disabled="usePick.isPicking || usePick.isChecking"
              class="font-size-12 inline-flex-center"
              @click="similarPick"
            >
              {{ $t("similarElementsPickup") }}
            </a-button>
          </div>
          <div v-if="formOption.editXPathType === VISUALIZATION && !isShadow" class="pickWrapper-buttons mt-2 flex flex-wrap gap-1.5">
            <a-button
              size="small"
              :icon="h(ToolOutlined)"
              :loading="singleLoading === 'repair' && usePick.isPicking"
              :disabled="usePick.isPicking || usePick.isChecking"
              class="font-size-12 inline-flex-center"
              @click="handleRepairElement"
            >
              修复元素
            </a-button>
            <a-button
              size="small"
              :icon="h(ThunderboltOutlined)"
              :disabled="usePick.isPicking || usePick.isChecking"
              class="font-size-12 inline-flex-center"
              @click="handleOptimizeSelector"
            >
              优化
            </a-button>
            <a-button
              size="small"
              :loading="singleLoading === 'generalize' && usePick.isPicking"
              :disabled="usePick.isPicking || usePick.isChecking"
              class="font-size-12 inline-flex-center"
              @click="handleGeneralizeSimilar"
            >
              泛化
            </a-button>
          </div>
          <div v-if="similarCount" class="mt-1">
            <span class="similar-counts"><CheckCircleOutlined
              class="mr-2"
              style="color: #52c41a"
            />{{ $t('pickTips.foundSimilarCount', { count: similarCount }) }}</span>
          </div>
        </a-col>
        <a-col :span="11">
          <div class="pickWrapper-form mt-4">
            <PickForm ref="pickFormRef" :form-option="formOption" />
          </div>
        </a-col>
      </a-row>
      <div v-if="validationState.status !== 'idle'" class="validation-banner mt-2" :class="`validation-banner--${validationState.status}`">
        <CheckCircleOutlined v-if="validationState.status === 'unique'" class="mr-1" />
        <ExclamationCircleOutlined v-else-if="validationState.status === 'multiple'" class="mr-1" />
        <CloseCircleOutlined v-else class="mr-1" />
        <span>{{ validationState.text }}</span>
      </div>
      <div class="anchor-bar mt-2">
        <div class="anchor-bar__left">
          <a-tooltip :title="selectorHealth.suggestion">
            <a-tag
              :color="selectorHealth.grade === 'excellent' ? 'green' : selectorHealth.grade === 'good' ? 'blue' : 'orange'"
              class="font-size-12 mr-2"
            >
              稳定性 {{ selectorHealth.score }}分 · {{ selectorHealth.label }}
            </a-tag>
          </a-tooltip>
          <template v-if="anchorInfo">
            <AimOutlined class="mr-1" style="color: #4E68F6" />
            <span class="anchor-bar__title">{{ anchorInfo.captured ? '已捕获锚点' : '静态锚点' }}</span>
            <a-select
              v-model:value="anchorInfo.relation"
              size="small"
              :disabled="!anchorEnabled"
              class="ml-1 font-size-12"
              style="width: 92px"
            >
              <a-select-option v-for="(lbl, key) in ANCHOR_RELATION_LABELS" :key="key" :value="key" class="font-size-12">
                {{ lbl }}
              </a-select-option>
            </a-select>
            <a-input
              v-model:value="anchorInfo.text"
              size="small"
              :disabled="!anchorEnabled"
              placeholder="静态锚点文本"
              class="anchor-bar__input font-size-12"
              :maxlength="60"
            />
            <a-tag v-if="anchorInfo.dist" color="geekblue" class="font-size-12 ml-1.5 mr-0">
              {{ Math.round(anchorInfo.dist) }}px
            </a-tag>
          </template>
          <template v-else>
            <a-button
              size="small"
              type="primary"
              ghost
              :icon="h(AimOutlined)"
              :loading="singleLoading === 'pickAnchor' && usePick.isPicking"
              :disabled="usePick.isPicking || usePick.isChecking"
              class="font-size-12 inline-flex-center"
              @click="handlePickAnchor"
            >
              捕获锚点
            </a-button>
            <a-button
              size="small"
              type="link"
              :disabled="usePick.isPicking || usePick.isChecking"
              class="font-size-12 px-1.5"
              @click="handleAddManualAnchor"
            >
              手动输入
            </a-button>
          </template>
        </div>
        <div v-if="anchorInfo" class="anchor-bar__actions">
          <a-tooltip title="重新捕获锚点元素">
            <a-button
              size="small"
              type="text"
              :icon="h(AimOutlined)"
              :loading="singleLoading === 'pickAnchor' && usePick.isPicking"
              :disabled="usePick.isPicking || usePick.isChecking"
              class="font-size-12 px-1"
              @click="handlePickAnchor"
            >
              重捕
            </a-button>
          </a-tooltip>
          <a-tooltip title="删除锚点">
            <a-button
              size="small"
              type="text"
              danger
              :icon="h(DeleteOutlined)"
              :disabled="usePick.isPicking || usePick.isChecking"
              class="font-size-12 px-1"
              @click="handleRemoveAnchor"
            />
          </a-tooltip>
          <a-switch v-model:checked="anchorEnabled" size="small" checked-children="开" un-checked-children="关" />
        </div>
      </div>
      <div v-if="formOption.editXPathType === VISUALIZATION && !isShadow && liveSelectorPreview" class="selector-preview-bar mt-2">
        <span class="selector-preview-bar__label">实时路径</span>
        <code class="selector-preview-bar__code" :title="liveSelectorPreview">{{ liveSelectorPreview }}</code>
        <a-tooltip title="复制当前路径（快捷键：⌘/Ctrl+S 保存 · ⌘/Ctrl+Enter 校验 · Alt+O 优化）">
          <a-button size="small" type="text" :icon="h(CopyOutlined)" class="font-size-12 px-1" @click="handleCopyPreview" />
        </a-tooltip>
      </div>
      <div class="pickWrapper-table border-t border-b border-border mt-2" :class="{ 'pickWrapper-table--custom': formOption.editXPathType === CUSTOMIZATION }">
        <div class="table-wapper">
          <div
            v-if="formOption.editXPathType === CUSTOMIZATION"
            :key="CUSTOMIZATION"
            class="px-2 fade-in"
          >
            <CustomTable :custom-data="customData" />
          </div>
          <div
            v-if="formOption.editXPathType === VISUALIZATION && !isShadow"
            :key="VISUALIZATION"
            class="px-2 fade-in"
          >
            <DirectoryTable :node-source="nodeSourceData" />
          </div>
        </div>
      </div>
    </div>
  </a-modal>
</template>

<style scoped lang="scss">
.font-size-12 {
  font-size: 12px;
}
.inline-flex-center {
  display: inline-flex;
  align-items: center;
}

.selector-preview-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 3px 8px;
  border-radius: 4px;
  background: rgba(0, 0, 0, 0.03);
  border: 1px solid rgba(0, 0, 0, 0.08);
  font-size: 12px;
}

.selector-preview-bar__label {
  color: #666;
  white-space: nowrap;
}

.selector-preview-bar__code {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 11px;
  color: #1f2937;
}

.pickWrapper-table {
  height: 280px;
  overflow: hidden;
}

.pickWrapper-table--custom {
  overflow-y: auto;
}

.pickWrapper-table::-webkit-scrollbar {
  width: 6px;
  background-color: #f5f5f5;
}

.pickWrapper-table::-webkit-scrollbar-thumb {
  background-color: #cecece;
}

.pickWrapper-img {
  width: 120px;
  height: 120px;
  margin-left: 10px;
}

.similar-counts {
  font-size: 12px;
}

.validation-banner {
  display: flex;
  align-items: center;
  padding: 4px 10px;
  border-radius: 4px;
  font-size: 12px;
}

.validation-banner--unique {
  background: #f6ffed;
  border: 1px solid #b7eb8f;
  color: #389e0d;
}

.validation-banner--multiple {
  background: #fffbe6;
  border: 1px solid #ffe58f;
  color: #d48806;
}

.validation-banner--failed {
  background: #fff2f0;
  border: 1px solid #ffccc7;
  color: #cf1322;
}

.anchor-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px;
  padding: 5px 10px;
  border-radius: 4px;
  background: rgba(78, 104, 246, 0.05);
  border: 1px solid rgba(78, 104, 246, 0.18);
  font-size: 12px;
}

.anchor-bar__left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
  flex: 1;
  min-width: 0;
}

.anchor-bar__actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.anchor-bar__title {
  font-weight: 500;
  white-space: nowrap;
}

.anchor-bar__input {
  width: 170px;
  margin-left: 4px;
}

.not-allowed {
  cursor: not-allowed;
}

:deep(.ant-modal .ant-modal-content) {
  padding: 20px 12px;
}

:deep(.ant-image-preview-operations) {
  background: rgb(0 0 0 / 44%);
}

:deep(.ant-image-preview-root .ant-image-preview-mask) {
  background: rgb(255 255 255);
}

:deep(.pickWrapper-img .ant-image) {
  width: 100%;
  height: 100%;
  display: flex;
  justify-content: center;
  align-items: center;
}

:deep(.pickWrapper-img .ant-image .ant-image-img) {
  // max-width: 100%;
  width: auto;
  height: auto;
  max-height: 100px;
  max-width: 118px;
}
</style>
