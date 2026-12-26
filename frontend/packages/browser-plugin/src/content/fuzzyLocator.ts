/**
 * Weighted Fuzzy Element Locator for Web self-healing.
 * When exact XPath / CSS / relaxed pathDirs / anchor all fail due to partial DOM refactors,
 * scores visible same-tag candidates across semantic attributes, text, parent context, and geometry,
 * returning a match only when the top candidate clears both score and ambiguity-margin thresholds.
 */

import { computeAccessibleName, computeImplicitRole, findByRoleAndName, queryAllDeep } from './ariaRoleLocator'
import { isDynamicToken } from './selectorScoring'

export interface TargetFingerprint {
  tag: string
  testId?: string
  ariaLabel?: string
  name?: string
  placeholder?: string
  role?: string
  type?: string
  text?: string
  parentTag?: string
  rect?: { left: number, top: number, width: number, height: number }
}

const TEST_ID_ATTRS = new Set([
  'data-testid',
  'data-test-id',
  'data-test',
  'data-cy',
  'data-qa',
  'data-e2e',
  'data-automation-id',
])

function normalizeText(raw: string | null | undefined): string {
  if (!raw)
    return ''
  return raw.replace(/[\x00-\x1F\x7F]+/g, ' ').replace(/\s+/g, ' ').trim().toLowerCase()
}

/**
 * Strips dynamic trailing badge counts/numbers like "提交订单 (3)" -> "提交订单", "消息 99+" -> "消息".
 */
function stripDynamicCounts(text: string): string {
  return text
    .replace(/[（(]\s*\d+\+?\s*[)）]/g, ' ')
    .replace(/\s+\d+\+?$/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}

function tokenJaccard(a: string, b: string): number {
  const ta = new Set(a.split(/[\s\-_/|,，。:：]+/).filter(Boolean))
  const tb = new Set(b.split(/[\s\-_/|,，。:：]+/).filter(Boolean))
  if (ta.size === 0 || tb.size === 0)
    return 0
  let inter = 0
  for (const t of ta) {
    if (tb.has(t))
      inter++
  }
  return inter / (ta.size + tb.size - inter)
}

function getCandidateText(el: HTMLElement): string {
  const tag = el.tagName.toLowerCase()
  if (tag === 'input' || tag === 'textarea' || tag === 'select') {
    return normalizeText(el.getAttribute('placeholder') || (el as HTMLInputElement).value)
  }
  if (tag === 'img') {
    return normalizeText(el.getAttribute('alt') || el.getAttribute('title'))
  }
  return normalizeText(el.textContent)
}

function isCandidateVisible(el: HTMLElement): boolean {
  if (typeof window !== 'undefined' && typeof window.getComputedStyle === 'function') {
    const style = window.getComputedStyle(el)
    if (style.display === 'none' || style.visibility === 'hidden' || style.visibility === 'collapse')
      return false
  }
  return true
}

/**
 * Extracts a compact semantic fingerprint from ElementInfo for fuzzy recovery.
 */
export function extractTargetFingerprint(params: ElementInfo): TargetFingerprint | null {
  const dirs = params?.pathDirs
  let targetDir: ElementDirectory | undefined
  let parentDir: ElementDirectory | undefined

  if (Array.isArray(dirs) && dirs.length > 0) {
    for (let i = dirs.length - 1; i >= 0; i--) {
      if (dirs[i]?.tag && dirs[i].tag !== '$shadow$') {
        targetDir = dirs[i]
        parentDir = i > 0 ? dirs[i - 1] : undefined
        break
      }
    }
  }

  const tag = (targetDir?.tag || params?.tag || '').toLowerCase()
  if (!tag || tag === 'unknown')
    return null

  const fp: TargetFingerprint = { tag }
  if (parentDir?.tag && parentDir.tag !== '$shadow$') {
    fp.parentTag = parentDir.tag.toLowerCase()
  }

  if (targetDir && Array.isArray(targetDir.attrs)) {
    for (const attr of targetDir.attrs) {
      const k = String(attr.name || '').toLowerCase()
      const v = String(attr.value || '').trim()
      if (!v)
        continue
      if (TEST_ID_ATTRS.has(k) && !isDynamicToken(v))
        fp.testId = v
      else if (k === 'aria-label')
        fp.ariaLabel = v
      else if (k === 'name' && !isDynamicToken(v))
        fp.name = v
      else if (k === 'placeholder')
        fp.placeholder = v
      else if (k === 'role')
        fp.role = v
      else if (k === 'type')
        fp.type = v
      else if ((k === 'text' || k === 'innertext') && !fp.text)
        fp.text = v
    }
  }

  if (!fp.text && params?.text && params.text !== 'unknown') {
    fp.text = params.text
  }
  if (params?.rect && (params.rect.width > 0 || params.rect.height > 0)) {
    fp.rect = {
      left: params.rect.left,
      top: params.rect.top,
      width: params.rect.width,
      height: params.rect.height,
    }
  }

  // Must have at least one meaningful semantic cue to avoid blind guessing
  const hasSignal = Boolean(fp.testId || fp.ariaLabel || fp.name || fp.placeholder || fp.text || fp.role)
  return hasSignal ? fp : null
}

/**
 * Scores a DOM candidate against the target fingerprint (0-100+ scale).
 */
export function scoreCandidateElement(el: HTMLElement, fp: TargetFingerprint): number {
  let score = 0

  // 1. Test ID (strongest signal)
  if (fp.testId) {
    for (const attrName of TEST_ID_ATTRS) {
      if (el.getAttribute(attrName) === fp.testId) {
        score += 45
        break
      }
    }
  }

  // 2. aria-label / name / placeholder
  if (fp.ariaLabel) {
    const val = normalizeText(el.getAttribute('aria-label'))
    const exp = normalizeText(fp.ariaLabel)
    if (val && val === exp)
      score += 32
    else if (val && (val.includes(exp) || exp.includes(val)))
      score += 18
  }
  if (fp.name) {
    const val = el.getAttribute('name') || ''
    if (val === fp.name)
      score += 30
  }
  if (fp.placeholder) {
    const val = normalizeText(el.getAttribute('placeholder'))
    const exp = normalizeText(fp.placeholder)
    if (val && val === exp)
      score += 28
    else if (val && (val.includes(exp) || exp.includes(val)))
      score += 15
  }

  // 3. Semantic text match (with dynamic badge/count stripping & token Jaccard)
  if (fp.text) {
    const candText = getCandidateText(el)
    const expText = normalizeText(fp.text)
    if (candText && expText) {
      if (candText === expText) {
        score += 30
      }
      else {
        const candBase = stripDynamicCounts(candText)
        const expBase = stripDynamicCounts(expText)
        if (candBase && expBase && candBase === expBase)
          score += 26
        else if (candText.includes(expText) || expText.includes(candText))
          score += 16
        else if (candBase && expBase && tokenJaccard(candBase, expBase) >= 0.6)
          score += 14
      }
    }
  }

  // 4. Role (explicit or HTML-AAM implicit) & type consistency
  const candRole = computeImplicitRole(el)
  if (fp.role && candRole === fp.role.toLowerCase()) {
    score += 12
  }
  if (fp.type && (el.getAttribute('type') || '').toLowerCase() === fp.type.toLowerCase()) {
    score += 10
  }

  // 4b. Computed accessible name boost (covers aria-labelledby / <label for> / alt)
  const expectedAccName = normalizeText(fp.ariaLabel || fp.text || fp.placeholder)
  if (expectedAccName) {
    const candAccName = normalizeText(computeAccessibleName(el))
    if (candAccName && candAccName === expectedAccName)
      score += 14
    else if (candAccName && (candAccName.includes(expectedAccName) || expectedAccName.includes(candAccName)))
      score += 7
  }

  // 5. Parent tag match
  if (fp.parentTag && el.parentElement && el.parentElement.tagName.toLowerCase() === fp.parentTag) {
    score += 8
  }

  // 6. Geometry proximity bonus (when layout info is available)
  if (fp.rect) {
    const r = el.getBoundingClientRect()
    if (r.width > 0 || r.height > 0) {
      const dpr = typeof window !== 'undefined' ? (window.devicePixelRatio || 1) : 1
      const dist = Math.hypot(r.left * dpr - fp.rect.left, r.top * dpr - fp.rect.top)
      if (dist <= 40)
        score += 10
      else if (dist <= 150)
        score += 6
      else if (dist <= 400)
        score += 2
    }
  }

  return score
}

/**
 * Attempts weighted fuzzy recovery of a target element across Light DOM and open Shadow DOM.
 * Returns [bestElement] only when top score >= minScore and clearly beats the runner-up.
 * Falls back to semantic (ARIA role, accessible name) lookup if tag-scoped matching fails.
 */
export function fuzzyFindElement(
  params: ElementInfo,
  root: Document | ShadowRoot = document,
  minScore = 40,
  minMargin = 10,
): HTMLElement[] | null {
  const fp = extractTargetFingerprint(params)
  if (!fp)
    return null

  const selector = fp.tag === '*' ? '*' : fp.tag
  let candidates: HTMLElement[]
  try {
    candidates = queryAllDeep(selector, root)
  }
  catch {
    return null
  }

  let bestEl: HTMLElement | null = null
  let bestScore = -1
  let secondScore = -1

  for (const el of candidates) {
    if (!isCandidateVisible(el))
      continue
    const score = scoreCandidateElement(el, fp)
    if (score > bestScore) {
      secondScore = bestScore
      bestScore = score
      bestEl = el
    }
    else if (score > secondScore) {
      secondScore = score
    }
  }

  if (bestEl && bestScore >= minScore && (secondScore < 0 || bestScore - secondScore >= minMargin))
    return [bestEl]

  // Cross-tag semantic fallback: e.g. <div role="button"> refactored to <button>
  const semanticRole = fp.role || (fp.tag === 'button' ? 'button' : fp.tag === 'a' ? 'link' : fp.tag === 'input' ? 'textbox' : '')
  const semanticName = fp.ariaLabel || fp.text || fp.placeholder || ''
  if (semanticRole && semanticName) {
    const roleMatches = findByRoleAndName(semanticRole, semanticName, root)
    if (roleMatches && roleMatches.length === 1)
      return roleMatches
  }

  return null
}
