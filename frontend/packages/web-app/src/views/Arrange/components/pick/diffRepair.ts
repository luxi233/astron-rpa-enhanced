/**
 * 双样本 Diff 元素修复算法（参考影刀「修复元素」设计）
 * 当元素因页面改版失效后，用户重新点选目标元素，本模块自动对比旧节点树与新节点树：
 * 1. 从叶子节点向上按 tag 对齐（忽略中间新增/变更的 wrapper 容器）
 * 2. 对齐的节点仅保留新旧两次值完全一致的属性，自动取消勾选发生漂移的易变属性（如动态 id/class/index）
 */

import { getAttrStabilityLevel } from './selectorHealth'

export interface DiffRepairResult {
  repairedNodes: any[]
  removedVolatileCount: number
  keptStableCount: number
}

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
 * 对比旧元素节点树与新元素节点树，输出自动去噪后的修复节点树。
 */
export function repairElementByDiff(oldNodes: any[], newNodes: any[]): DiffRepairResult {
  if (!Array.isArray(newNodes) || newNodes.length === 0) {
    return { repairedNodes: Array.isArray(oldNodes) ? oldNodes : [], removedVolatileCount: 0, keptStableCount: 0 }
  }
  if (!Array.isArray(oldNodes) || oldNodes.length === 0) {
    return { repairedNodes: newNodes, removedVolatileCount: 0, keptStableCount: 0 }
  }

  const repaired = JSON.parse(JSON.stringify(newNodes))
  let removedVolatileCount = 0
  let keptStableCount = 0

  // 从目标叶子节点向上双指针按 tag 对齐
  let oldIdx = oldNodes.length - 1
  let newIdx = repaired.length - 1

  while (newIdx >= 0) {
    const newNode = repaired[newIdx]
    const newTag = getNodeTag(newNode)

    // 在旧树中向上寻找最近的同 tag 节点（最多跨 3 层容忍 wrapper 增删）
    let matchedOldIdx = -1
    for (let k = oldIdx; k >= Math.max(0, oldIdx - 3); k--) {
      if (getNodeTag(oldNodes[k]) === newTag) {
        matchedOldIdx = k
        break
      }
    }

    if (matchedOldIdx === -1) {
      // 该层是新增或改动的中间容器，取消勾选以启用 // 跨层匹配（目标叶子节点除外）
      if (newIdx < repaired.length - 1 && !newNode._checkDisabled && newNode.checked) {
        newNode.checked = false
        removedVolatileCount++
      }
      newIdx--
      continue
    }

    const oldNode = oldNodes[matchedOldIdx]
    const oldAttrMap = new Map<string, string>()
    if (Array.isArray(oldNode?.attrs)) {
      for (const oa of oldNode.attrs) {
        const name = String(oa?.name || '').toLowerCase()
        if (name) {
          oldAttrMap.set(name, getAttrValueText(oa))
        }
      }
    }

    if (Array.isArray(newNode?.attrs)) {
      for (const na of newNode.attrs) {
        if (!na || na._checkDisabled)
          continue
        const name = String(na.name || '').toLowerCase()
        const newVal = getAttrValueText(na)
        const oldVal = oldAttrMap.get(name)

        // 如果该属性在两次捕获之间值发生变化，说明它是漂移/动态属性 -> 取消勾选
        if (oldVal !== undefined && oldVal !== newVal) {
          if (na.checked) {
            na.checked = false
            removedVolatileCount++
          }
          continue
        }

        // 如果两次值完全一致且不是动态哈希，保留/启用
        if (oldVal !== undefined && oldVal === newVal && newVal !== '') {
          const stability = getAttrStabilityLevel(name, newVal)
          if (stability === 'dynamic') {
            if (na.checked) {
              na.checked = false
              removedVolatileCount++
            }
          }
          else if (na.checked || stability === 'stable') {
            na.checked = true
            keptStableCount++
          }
        }
      }
    }

    oldIdx = matchedOldIdx - 1
    newIdx--
  }

  return {
    repairedNodes: repaired,
    removedVolatileCount,
    keptStableCount,
  }
}
