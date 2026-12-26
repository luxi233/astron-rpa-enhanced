/**
 * Anchor-based Web element capture & recovery.
 * Binds weakly-identified interactive elements (e.g. unlabeled <input>, <select>, <button>)
 * to their nearest static label or table header so runtime lookup survives DOM/class churn.
 */

export type AnchorRelation =
  | 'label-for'
  | 'wrapping-label'
  | 'aria-labelledby'
  | 'table-header'
  | 'left'
  | 'top'

export interface AnchorInfo {
  text: string
  tag: string
  relation: AnchorRelation
  targetTag: string
  targetRole?: string
  targetType?: string
  targetPlaceholder?: string
  targetText?: string
  rowText?: string
  dx?: number
  dy?: number
  containerTag?: string
}

const INTERACTIVE_TAGS = new Set(['input', 'textarea', 'select', 'button', 'a'])
const INTERACTIVE_ROLES = new Set(['textbox', 'combobox', 'listbox', 'checkbox', 'radio', 'switch', 'button', 'spinbutton', 'searchbox'])
const MAX_ANCHOR_TEXT_LEN = 40

function normalizeAnchorText(raw: string | null | undefined): string {
  if (!raw)
    return ''
  return raw
    .replace(/[\x00-\x1F\x7F]/g, ' ')
    .replace(/\s+/g, ' ')
    .replace(/[:：*＊\s]+$/g, '')
    .replace(/^[*＊\s]+/g, '')
    .trim()
}

function isInteractiveTarget(el: HTMLElement): boolean {
  const tag = el.tagName.toLowerCase()
  if (INTERACTIVE_TAGS.has(tag))
    return true
  const role = (el.getAttribute('role') || '').toLowerCase()
  if (INTERACTIVE_ROLES.has(role))
    return true
  if (el.getAttribute('contenteditable') === 'true')
    return true
  return false
}

function isElementVisible(el: HTMLElement): boolean {
  if (typeof window !== 'undefined' && typeof window.getComputedStyle === 'function') {
    const style = window.getComputedStyle(el)
    if (style.display === 'none' || style.visibility === 'hidden' || style.visibility === 'collapse')
      return false
  }
  return true
}

function getDirectOrCleanText(el: HTMLElement): string {
  // Avoid grabbing text from nested inputs/selects
  const clone = el.cloneNode(true) as HTMLElement
  clone.querySelectorAll('input, textarea, select, script, style').forEach(n => n.remove())
  return normalizeAnchorText(clone.textContent)
}

function buildAnchor(
  anchorEl: HTMLElement,
  targetEl: HTMLElement,
  relation: AnchorRelation,
  explicitText?: string,
): AnchorInfo | null {
  const text = explicitText ? normalizeAnchorText(explicitText) : getDirectOrCleanText(anchorEl)
  if (!text || text.length > MAX_ANCHOR_TEXT_LEN)
    return null

  const targetRect = targetEl.getBoundingClientRect()
  const anchorRect = anchorEl.getBoundingClientRect()
  const hasGeometry = (targetRect.width > 0 || targetRect.height > 0) && (anchorRect.width > 0 || anchorRect.height > 0)

  const container = targetEl.closest('form, tr, [role="row"], [role="group"], section, fieldset')
  const info: AnchorInfo = {
    text,
    tag: anchorEl.tagName.toLowerCase(),
    relation,
    targetTag: targetEl.tagName.toLowerCase(),
  }

  const role = targetEl.getAttribute('role')
  if (role)
    info.targetRole = role
  const type = targetEl.getAttribute('type')
  if (type)
    info.targetType = type
  const placeholder = targetEl.getAttribute('placeholder')
  if (placeholder)
    info.targetPlaceholder = placeholder
  const tTag = targetEl.tagName.toLowerCase()
  if (tTag === 'button' || tTag === 'a' || role === 'button') {
    const tText = getDirectOrCleanText(targetEl)
    if (tText && tText.length <= MAX_ANCHOR_TEXT_LEN)
      info.targetText = tText
  }
  if (container)
    info.containerTag = container.tagName.toLowerCase()
  if (hasGeometry) {
    info.dx = Math.round(targetRect.left - anchorRect.left)
    info.dy = Math.round(targetRect.top - anchorRect.top)
  }
  return info
}

/**
 * Captures a static anchor descriptor for an element when helpful.
 * Returns null if no reliable static anchor is found.
 */
export function captureAnchorInfo(element: HTMLElement, root: Document | ShadowRoot = document): AnchorInfo | null {
  if (!element)
    return null

  // 1. aria-labelledby
  const labelledBy = element.getAttribute('aria-labelledby')
  if (labelledBy) {
    const firstId = labelledBy.trim().split(/\s+/)[0]
    const labelEl = firstId && 'getElementById' in root ? (root as Document).getElementById(firstId) : root.querySelector(`#${firstId}`)
    if (labelEl instanceof HTMLElement) {
      const anchor = buildAnchor(labelEl, element, 'aria-labelledby')
      if (anchor)
        return anchor
    }
  }

  // 2. Explicit <label for="id">
  const id = element.getAttribute('id')
  if (id) {
    try {
      const escaped = id.replace(/\\/g, '\\\\').replace(/"/g, '\\"')
      const labelEl = root.querySelector(`label[for="${escaped}"]`)
      if (labelEl instanceof HTMLElement) {
        const anchor = buildAnchor(labelEl, element, 'label-for')
        if (anchor)
          return anchor
      }
    }
    catch {
      // ignore invalid selector
    }
  }

  // 3. Wrapping <label>
  const wrappingLabel = element.closest('label')
  if (wrappingLabel instanceof HTMLElement && wrappingLabel !== element) {
    const anchor = buildAnchor(wrappingLabel, element, 'wrapping-label')
    if (anchor)
      return anchor
  }

  // 4. Table cell -> matching <th> column header + row key text (2D table coordinate)
  const td = element.closest('td')
  if (td instanceof HTMLTableCellElement) {
    const tr = td.parentElement
    const table = td.closest('table')
    if (tr && table) {
      const cells = Array.from(tr.children)
      const colIndex = cells.indexOf(td)
      const headers = table.querySelectorAll('thead th, tr:first-child th')
      const th = headers[colIndex]
      if (th instanceof HTMLElement) {
        const anchor = buildAnchor(th, element, 'table-header')
        if (anchor) {
          for (let ci = 0; ci < cells.length; ci++) {
            if (ci === colIndex)
              continue
            const rowCellText = getDirectOrCleanText(cells[ci] as HTMLElement)
            if (rowCellText && rowCellText.length <= MAX_ANCHOR_TEXT_LEN) {
              anchor.rowText = rowCellText
              break
            }
          }
          return anchor
        }
      }
    }
  }

  // 5. DOM/Spatial sibling label for interactive elements (left or top)
  if (!isInteractiveTarget(element))
    return null

  // Walk up at most 3 levels to find a form-item / row container
  let container: HTMLElement | null = element.parentElement
  for (let depth = 0; depth < 3 && container && container.tagName.toLowerCase() !== 'body'; depth++) {
    const candidates = Array.from(container.querySelectorAll('label, span, dt, th, p, div, strong, b')) as HTMLElement[]
    const targetRect = element.getBoundingClientRect()
    const hasGeometry = targetRect.width > 0 || targetRect.height > 0

    let bestEl: HTMLElement | null = null
    let bestRelation: AnchorRelation = 'left'
    let bestDistance = Number.POSITIVE_INFINITY

    for (const cand of candidates) {
      if (cand === element || cand.contains(element) || element.contains(cand))
        continue
      if (isInteractiveTarget(cand) || !isElementVisible(cand))
        continue

      const text = getDirectOrCleanText(cand)
      if (!text || text.length > MAX_ANCHOR_TEXT_LEN)
        continue

      // Must precede target in DOM order for reliable form-label semantics
      const docPos = cand.compareDocumentPosition(element)
      const precedesInDom = Boolean(docPos & Node.DOCUMENT_POSITION_FOLLOWING)
      if (!precedesInDom)
        continue

      if (hasGeometry) {
        const cRect = cand.getBoundingClientRect()
        if (cRect.width === 0 && cRect.height === 0)
          continue
        const sameRow = Math.abs(cRect.top - targetRect.top) <= Math.max(targetRect.height, 24)
        const isLeft = sameRow && cRect.right <= targetRect.left + 12 && (targetRect.left - cRect.right) <= 260
        const isTop = !isLeft && cRect.bottom <= targetRect.top + 8 && (targetRect.top - cRect.bottom) <= 80 && Math.abs(cRect.left - targetRect.left) <= 160

        if (!isLeft && !isTop)
          continue
        const dist = isLeft
          ? (targetRect.left - cRect.right)
          : (targetRect.top - cRect.bottom) + 50 // slight preference for left label
        if (dist < bestDistance) {
          bestDistance = dist
          bestEl = cand
          bestRelation = isLeft ? 'left' : 'top'
        }
      }
      else {
        // Non-layout environment (e.g. jsdom unit tests): pick the closest preceding label/text node in DOM
        bestEl = cand
        bestRelation = 'left'
      }
    }

    if (bestEl) {
      const anchor = buildAnchor(bestEl, element, bestRelation)
      if (anchor)
        return anchor
    }
    container = container.parentElement
  }

  return null
}

function stripDynamicCount(text: string): string {
  return normalizeAnchorText(text).replace(/\s*[（(]\s*\d+\s*[)）]\s*$/, '').trim()
}

function matchesTargetProfile(el: HTMLElement, anchor: AnchorInfo): boolean {
  if (el.tagName.toLowerCase() !== anchor.targetTag.toLowerCase())
    return false
  if (anchor.targetType && (el.getAttribute('type') || '').toLowerCase() !== anchor.targetType.toLowerCase())
    return false
  if (anchor.targetRole && (el.getAttribute('role') || '').toLowerCase() !== anchor.targetRole.toLowerCase())
    return false
  if (anchor.targetText) {
    const actual = getDirectOrCleanText(el)
    const expected = normalizeAnchorText(anchor.targetText)
    if (actual !== expected && stripDynamicCount(actual) !== stripDynamicCount(expected))
      return false
  }
  return isElementVisible(el)
}

/**
 * Locates target element(s) using a previously captured AnchorInfo.
 */
export function findElementByAnchor(anchor: AnchorInfo | null | undefined, root: Document | ShadowRoot = document): HTMLElement[] | null {
  if (!anchor || !anchor.text || !anchor.targetTag)
    return null

  const targetText = normalizeAnchorText(anchor.text)
  if (!targetText)
    return null

  // 1. Direct label-for / wrapping-label recovery
  if (anchor.relation === 'label-for' || anchor.relation === 'wrapping-label') {
    const labels = Array.from(root.querySelectorAll('label')) as HTMLLabelElement[]
    for (const label of labels) {
      if (getDirectOrCleanText(label) !== targetText)
        continue
      // htmlFor lookup
      const forId = label.getAttribute('for')
      if (forId) {
        const byId = 'getElementById' in root ? (root as Document).getElementById(forId) : root.querySelector(`#${forId}`)
        if (byId instanceof HTMLElement && matchesTargetProfile(byId, anchor))
          return [byId]
      }
      // Wrapped control lookup
      const wrapped = label.querySelector(anchor.targetTag)
      if (wrapped instanceof HTMLElement && matchesTargetProfile(wrapped, anchor))
        return [wrapped]
    }
  }

  // 2. aria-labelledby recovery
  if (anchor.relation === 'aria-labelledby') {
    const allWithId = Array.from(root.querySelectorAll('[id]')) as HTMLElement[]
    for (const el of allWithId) {
      if (getDirectOrCleanText(el) !== targetText)
        continue
      const id = el.getAttribute('id')
      if (!id)
        continue
      const targets = Array.from(root.querySelectorAll(`[aria-labelledby~="${id}"]`)) as HTMLElement[]
      const matched = targets.filter(t => matchesTargetProfile(t, anchor))
      if (matched.length > 0)
        return matched
    }
  }

  // 3. table-header recovery (with optional 2D rowText pinning)
  if (anchor.relation === 'table-header') {
    const tables = Array.from(root.querySelectorAll('table'))
    const normRowKey = anchor.rowText ? normalizeAnchorText(anchor.rowText) : ''
    for (const table of tables) {
      const headers = Array.from(table.querySelectorAll('thead th, tr:first-child th')) as HTMLElement[]
      const colIndex = headers.findIndex(th => getDirectOrCleanText(th) === targetText)
      if (colIndex === -1)
        continue
      const rows = Array.from(table.querySelectorAll('tbody tr, tr'))
      const exactRowMatches: HTMLElement[] = []
      const fallbackMatches: HTMLElement[] = []
      for (const row of rows) {
        const cell = row.children[colIndex] as HTMLElement | undefined
        if (!cell || cell.tagName.toLowerCase() === 'th')
          continue
        let candidate: HTMLElement | null = null
        if (matchesTargetProfile(cell, anchor)) {
          candidate = cell
        }
        else {
          const inner = cell.querySelector(anchor.targetTag)
          if (inner instanceof HTMLElement && matchesTargetProfile(inner, anchor))
            candidate = inner
        }
        if (!candidate)
          continue
        if (normRowKey) {
          const rowMatchesKey = Array.from(row.children).some((c, idx) => idx !== colIndex && getDirectOrCleanText(c as HTMLElement) === normRowKey)
          if (rowMatchesKey) {
            exactRowMatches.push(candidate)
            continue
          }
        }
        fallbackMatches.push(candidate)
      }
      if (exactRowMatches.length > 0)
        return exactRowMatches
      if (!normRowKey && fallbackMatches.length > 0)
        return fallbackMatches
    }
  }

  // 4. Generic DOM/spatial neighbor recovery (works for left/top and as fallback for label-for if markup changed)
  const anchorCandidates = Array.from(root.querySelectorAll('label, span, dt, th, p, div, strong, b')) as HTMLElement[]
  const rawMatchingAnchors = anchorCandidates.filter(el => isElementVisible(el) && getDirectOrCleanText(el) === targetText)
  // Keep only innermost matching anchor nodes so wrapper divs don't inflate ambiguity
  const matchingAnchors = rawMatchingAnchors.filter(el => !rawMatchingAnchors.some(other => other !== el && el.contains(other)))

  const collected = new Set<HTMLElement>()
  for (const anchorEl of matchingAnchors) {
    // Search within nearest shared container up to 3 levels
    let container: HTMLElement | null = anchorEl.parentElement
    for (let depth = 0; depth < 3 && container && container.tagName.toLowerCase() !== 'body'; depth++) {
      const targets = (Array.from(container.querySelectorAll(anchor.targetTag)) as HTMLElement[])
        .filter((t) => {
          if (!matchesTargetProfile(t, anchor))
            return false
          const docPos = anchorEl.compareDocumentPosition(t)
          return Boolean(docPos & Node.DOCUMENT_POSITION_FOLLOWING)
        })

      if (targets.length === 1) {
        collected.add(targets[0])
        break
      }

      if (targets.length > 1) {
        // Prefer placeholder match if available
        if (anchor.targetPlaceholder) {
          const byPlaceholder = targets.filter(t => t.getAttribute('placeholder') === anchor.targetPlaceholder)
          if (byPlaceholder.length > 0) {
            collected.add(byPlaceholder[0])
            break
          }
        }
        // Prefer closest geometry if dx/dy recorded and layout available
        const aRect = anchorEl.getBoundingClientRect()
        if (typeof anchor.dx === 'number' && typeof anchor.dy === 'number' && (aRect.width > 0 || aRect.height > 0)) {
          targets.sort((a, b) => {
            const ra = a.getBoundingClientRect()
            const rb = b.getBoundingClientRect()
            const da = Math.hypot((ra.left - aRect.left) - anchor.dx!, (ra.top - aRect.top) - anchor.dy!)
            const db = Math.hypot((rb.left - aRect.left) - anchor.dx!, (rb.top - aRect.top) - anchor.dy!)
            return da - db
          })
        }
        collected.add(targets[0])
        break
      }
      container = container.parentElement
    }
  }

  return collected.size > 0 ? Array.from(collected) : null
}
