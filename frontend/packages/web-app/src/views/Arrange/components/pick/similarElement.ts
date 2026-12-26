/**
 * 相似元素自动泛化算法（列表 / 表格批量提取）
 * 用户先后拾取列表或表格中的第 1 项与第 2 项，本模块自动对比两条路径：
 * 1. 找到第一个发生索引（index）或内容差异的重复容器层级（repeating level）
 * 2. 取消勾选该层级及子层级上随条目变化的 index、text、id、href、src 等属性
 * 3. 保留共享的结构标签、静态 class 与语义属性，使生成的选择器能够一次性命中整列/整组相似元素
 */

import { getAttrStabilityLevel } from './selectorHealth'

export interface SimilarElementResult {
  generalizedNodes: any[]
  generalizedLevels: number[]
  relaxedAttrCount: number
  isValidSimilar: boolean
  reason?: string
}

const ITEM_SPECIFIC_ATTRS = new Set([
  'index',
  'text',
  'innertext',
  'id',
  'href',
  'src',
  'value',
  'title',
  'alt',
  'aria-label',
])

function getAttrValueText(attr: any): string {
  if (!attr)
    return ''
  if (attr.variableValue && typeof attr.variableValue === 'object') {
    const val = attr.variableValue.value
    if (Array.isArray(val)) {
      return val.map((v: any) => (typeof v === 'object' ? v?.value ?? '' : String(v ?? ''))).join('').trim()
    }
    if (val !== undefined && val !== null)
      return String(val).trim()
  }
  return String(attr.value ?? '').trim()
}

function getNodeTag(node: any): string {
  return String(node?.tag || node?.value || '').toLowerCase().trim()
}

/**
 * 基于两条相似样本路径生成可批量匹配同类元素的泛化节点树。
 */
export function generalizeSimilarElements(firstNodes: any[], secondNodes: any[]): SimilarElementResult {
  if (!Array.isArray(firstNodes) || firstNodes.length === 0 || !Array.isArray(secondNodes) || secondNodes.length === 0) {
    return {
      generalizedNodes: Array.isArray(firstNodes) ? firstNodes : [],
      generalizedLevels: [],
      relaxedAttrCount: 0,
      isValidSimilar: false,
      reason: '缺少有效的双样本元素路径',
    }
  }

  const leafTag1 = getNodeTag(firstNodes[firstNodes.length - 1])
  const leafTag2 = getNodeTag(secondNodes[secondNodes.length - 1])
  if (leafTag1 && leafTag2 && leafTag1 !== leafTag2) {
    return {
      generalizedNodes: firstNodes,
      generalizedLevels: [],
      relaxedAttrCount: 0,
      isValidSimilar: false,
      reason: `两次拾取的目标标签不一致（${leafTag1} vs ${leafTag2}），无法归为相似元素`,
    }
  }

  const generalized = JSON.parse(JSON.stringify(firstNodes))
  const generalizedLevels: number[] = []
  let relaxedAttrCount = 0

  // 从叶子节点向上逐层对齐比较
  let i1 = generalized.length - 1
  let i2 = secondNodes.length - 1

  while (i1 >= 0 && i2 >= 0) {
    const n1 = generalized[i1]
    const n2 = secondNodes[i2]
    const t1 = getNodeTag(n1)
    const t2 = getNodeTag(n2)

    if (t1 !== t2) {
      // 中间包裹层不一致：取消勾选该层以允许跨层匹配
      if (i1 < generalized.length - 1 && !n1._checkDisabled && n1.checked) {
        n1.checked = false
        relaxedAttrCount++
        generalizedLevels.push(i1)
      }
      i1--
      continue
    }

    const attrs2Map = new Map<string, string>()
    if (Array.isArray(n2?.attrs)) {
      for (const a2 of n2.attrs) {
        const name = String(a2?.name || '').toLowerCase()
        if (name) {
          attrs2Map.set(name, getAttrValueText(a2))
        }
      }
    }

    let levelDiverged = false
    if (Array.isArray(n1?.attrs)) {
      for (const a1 of n1.attrs) {
        if (!a1 || a1._checkDisabled)
          continue
        const name = String(a1.name || '').toLowerCase()
        const v1 = getAttrValueText(a1)
        const v2 = attrs2Map.get(name)

        // 1. 两个样本属性值不同（如 index: 1 vs 2，或 text/id/href 不同）-> 取消勾选实现泛化
        if (v2 !== undefined && v1 !== v2) {
          if (a1.checked) {
            a1.checked = false
            relaxedAttrCount++
          }
          levelDiverged = true
          continue
        }

        // 2. 即使同值，若是动态哈希也顺手取消勾选
        if (a1.checked && getAttrStabilityLevel(name, v1) === 'dynamic') {
          a1.checked = false
          relaxedAttrCount++
        }
      }
    }

    if (levelDiverged) {
      generalizedLevels.push(i1)
    }

    i1--
    i2--
  }

  // 如果两条路径完全一致但用户明确触发相似元素，尝试仅放松叶子或最近含 index 层的 index 与条目特定属性
  if (generalizedLevels.length === 0) {
    for (let idx = generalized.length - 1; idx >= 0; idx--) {
      const node = generalized[idx]
      if (!node?.checked || !Array.isArray(node.attrs))
        continue
      const indexAttr = node.attrs.find((a: any) => String(a?.name || '').toLowerCase() === 'index' && a.checked && !a._checkDisabled)
      if (indexAttr) {
        indexAttr.checked = false
        relaxedAttrCount++
        generalizedLevels.push(idx)
        // 同时放松叶子节点的条目文本，避免只命中单条
        const leaf = generalized[generalized.length - 1]
        if (Array.isArray(leaf?.attrs)) {
          for (const la of leaf.attrs) {
            const lname = String(la?.name || '').toLowerCase()
            if (la.checked && !la._checkDisabled && ITEM_SPECIFIC_ATTRS.has(lname)) {
              la.checked = false
              relaxedAttrCount++
            }
          }
        }
        break
      }
    }
  }

  return {
    generalizedNodes: generalized,
    generalizedLevels: generalizedLevels.reverse(),
    relaxedAttrCount,
    isValidSimilar: relaxedAttrCount > 0,
    reason: relaxedAttrCount > 0 ? undefined : '未检测到可泛化的索引或条目差异属性',
  }
}
