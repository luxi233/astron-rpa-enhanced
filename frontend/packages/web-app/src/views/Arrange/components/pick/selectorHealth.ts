/**
 * 元素编辑器选择器健康度评估与一键优化工具（参考影刀 RPA 元素优化体验）
 */

export type AttrStabilityLevel = 'stable' | 'dynamic' | 'normal'

const STABLE_ATTR_NAMES = new Set([
  'data-testid',
  'data-test-id',
  'data-test',
  'data-cy',
  'data-qa',
  'data-e2e',
  'data-automation-id',
  'aria-label',
  'name',
  'placeholder',
  'role',
  'automation_id',
])

const DYNAMIC_VALUE_PATTERNS: RegExp[] = [
  /^:[rR][0-9a-zA-Z]+:$/,
  /HwndWrapper\[.*\]/i,
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i,
  /^(?:css|sc|jsx|jss|emotion|styled|data-v|el-id|rc-tabs|rc_select|ant-select|mui|radix|headlessui|ng-tns|ember)[-_][a-zA-Z0-9_-]{3,}$/i,
  /__[a-zA-Z0-9_-]{5,}$/,
  /(?:^|[-_])\d{5,}$/,
  /(?:^|[-_])(temp|dynamic|random|unique|session|token|uuid|hover|hovered|active|focus|focused|selected|open|loading)(?:$|[-_])/i,
]

function extractRawAttrValue(attr: any): string {
  if (!attr)
    return ''
  if (attr.variableValue && typeof attr.variableValue === 'object') {
    const val = attr.variableValue.value
    if (Array.isArray(val)) {
      return val.map(v => (typeof v === 'object' ? v?.value ?? '' : String(v ?? ''))).join('')
    }
    if (val !== undefined && val !== null)
      return String(val)
  }
  return String(attr.value ?? '')
}

export function isDynamicAttrValue(name: string, value: unknown): boolean {
  const lowerName = String(name || '').toLowerCase().trim()
  const str = String(value ?? '').trim()
  if (!str)
    return false
  if (lowerName === 'style' || lowerName === 'tabindex')
    return true
  return DYNAMIC_VALUE_PATTERNS.some(re => re.test(str))
}

export function getAttrStabilityLevel(name: string, value: unknown): AttrStabilityLevel {
  const lowerName = String(name || '').toLowerCase().trim()
  const str = String(value ?? '').trim()
  if (!lowerName || !str)
    return 'normal'
  if (isDynamicAttrValue(lowerName, str))
    return 'dynamic'
  if (lowerName === 'id' || STABLE_ATTR_NAMES.has(lowerName))
    return 'stable'
  return 'normal'
}

export interface OptimizeResult {
  changedCount: number
  droppedDynamic: number
  enabledStable: number
}

/**
 * 一键优化可视化节点树中的属性勾选：
 * 1. 自动勾选高稳定性语义属性（data-testid / aria-label / name / placeholder / 非动态 id）
 * 2. 自动取消勾选动态哈希类名/ID（css-xxx / el-id-xxx / HwndWrapper 等）
 * 3. 若当前节点已具备稳定语义属性，则自动取消勾选易漂移的 index
 */
export function optimizeNodeSource(nodeSource: any[]): OptimizeResult {
  let droppedDynamic = 0
  let enabledStable = 0

  if (!Array.isArray(nodeSource)) {
    return { changedCount: 0, droppedDynamic: 0, enabledStable: 0 }
  }

  for (const node of nodeSource) {
    if (!node || !node.checked || !Array.isArray(node.attrs))
      continue

    let hasStableChecked = false

    // Pass 1: 评估每个属性的稳定性
    for (const attr of node.attrs) {
      if (!attr || attr._checkDisabled)
        continue
      const val = extractRawAttrValue(attr)
      const level = getAttrStabilityLevel(attr.name, val)

      if (level === 'dynamic' && attr.checked) {
        attr.checked = false
        droppedDynamic++
      }
      else if (level === 'stable') {
        if (!attr.checked) {
          attr.checked = true
          enabledStable++
        }
        hasStableChecked = true
      }
      else if (attr.checked && (attr.name === 'text' || attr.name === 'innertext')) {
        hasStableChecked = true
      }
    }

    // Pass 2: 节点已有稳定语义特征时，取消勾选易漂移的 index
    if (hasStableChecked) {
      for (const attr of node.attrs) {
        if (attr && !attr._checkDisabled && attr.name === 'index' && attr.checked) {
          attr.checked = false
          droppedDynamic++
        }
      }
    }
  }

  return {
    changedCount: droppedDynamic + enabledStable,
    droppedDynamic,
    enabledStable,
  }
}
