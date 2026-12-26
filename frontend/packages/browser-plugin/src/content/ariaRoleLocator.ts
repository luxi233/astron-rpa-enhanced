/**
 * Lightweight W3C ARIA Role + Accessible Name calculator and Shadow DOM piercing utilities.
 * Provides CDP-free semantic element matching (similar to Playwright's getByRole)
 * and recursive open ShadowRoot traversal/hit-testing.
 */

const IMPLICIT_ROLE_BY_TAG: Record<string, string> = {
  button: 'button',
  summary: 'button',
  textarea: 'textbox',
  select: 'combobox',
  img: 'img',
  table: 'table',
  tr: 'row',
  td: 'cell',
  th: 'columnheader',
  li: 'listitem',
  ul: 'list',
  ol: 'list',
  nav: 'navigation',
  dialog: 'dialog',
  main: 'main',
  form: 'form',
  article: 'article',
  aside: 'complementary',
  h1: 'heading',
  h2: 'heading',
  h3: 'heading',
  h4: 'heading',
  h5: 'heading',
  h6: 'heading',
  option: 'option',
  progress: 'progressbar',
}

const INPUT_ROLE_BY_TYPE: Record<string, string> = {
  button: 'button',
  submit: 'button',
  reset: 'button',
  image: 'button',
  checkbox: 'checkbox',
  radio: 'radio',
  range: 'slider',
  number: 'spinbutton',
  search: 'searchbox',
  text: 'textbox',
  email: 'textbox',
  tel: 'textbox',
  url: 'textbox',
  password: 'textbox',
}

function normalizeAccText(raw: string | null | undefined): string {
  if (!raw)
    return ''
  return raw.replace(/[\x00-\x1F\x7F]+/g, ' ').replace(/\s+/g, ' ').trim()
}

/**
 * Computes the explicit or HTML-AAM implicit ARIA role of an element.
 */
export function computeImplicitRole(el: HTMLElement | null | undefined): string {
  if (!el || !el.tagName)
    return ''
  const explicitRole = (el.getAttribute('role') || '').trim().toLowerCase()
  if (explicitRole) {
    return explicitRole.split(/\s+/)[0]
  }
  const tag = el.tagName.toLowerCase()
  if (tag === 'a' || tag === 'area') {
    return el.hasAttribute('href') ? 'link' : ''
  }
  if (tag === 'input') {
    const type = (el.getAttribute('type') || 'text').toLowerCase()
    return INPUT_ROLE_BY_TYPE[type] || 'textbox'
  }
  return IMPLICIT_ROLE_BY_TAG[tag] || ''
}

/**
 * Computes a lightweight accessible name following W3C AccName precedence:
 * aria-label > aria-labelledby > associated <label> > alt > placeholder/title > visible text.
 */
export function computeAccessibleName(el: HTMLElement | null | undefined): string {
  if (!el || !el.tagName)
    return ''

  // 1. aria-label
  const ariaLabel = normalizeAccText(el.getAttribute('aria-label'))
  if (ariaLabel)
    return ariaLabel

  // 2. aria-labelledby
  const labelledBy = (el.getAttribute('aria-labelledby') || '').trim()
  if (labelledBy) {
    const root = typeof el.getRootNode === 'function' ? el.getRootNode() as Document | ShadowRoot : document
    const parts: string[] = []
    for (const refId of labelledBy.split(/\s+/)) {
      const refEl = (root && 'getElementById' in root ? root.getElementById(refId) : null)
        || (typeof document !== 'undefined' ? document.getElementById(refId) : null)
      if (refEl) {
        const txt = normalizeAccText(refEl.textContent)
        if (txt)
          parts.push(txt)
      }
    }
    if (parts.length > 0)
      return parts.join(' ')
  }

  const tag = el.tagName.toLowerCase()

  // 3. Associated <label> for form controls
  if (tag === 'input' || tag === 'textarea' || tag === 'select') {
    const id = el.getAttribute('id')
    if (id && typeof document !== 'undefined') {
      const root = typeof el.getRootNode === 'function' ? el.getRootNode() as Document | ShadowRoot : document
      try {
        const escaped = id.replace(/["\\]/g, '\\$&')
        const lbl = root.querySelector(`label[for="${escaped}"]`)
        const txt = normalizeAccText(lbl?.textContent)
        if (txt)
          return txt
      }
      catch {
        // ignore invalid selector
      }
    }
    if (typeof el.closest === 'function') {
      const wrappingLabel = el.closest('label')
      if (wrappingLabel) {
        const txt = normalizeAccText(wrappingLabel.textContent)
        if (txt)
          return txt
      }
    }
    if (tag === 'input') {
      const inputType = (el.getAttribute('type') || 'text').toLowerCase()
      if (inputType === 'button' || inputType === 'submit' || inputType === 'reset') {
        const val = normalizeAccText((el as HTMLInputElement).value)
        if (val)
          return val
      }
    }
    const placeholder = normalizeAccText(el.getAttribute('placeholder'))
    if (placeholder)
      return placeholder
  }

  // 4. Image alt
  if (tag === 'img' || (tag === 'input' && (el.getAttribute('type') || '').toLowerCase() === 'image')) {
    const alt = normalizeAccText(el.getAttribute('alt'))
    if (alt)
      return alt
  }

  // 5. title attribute
  const title = normalizeAccText(el.getAttribute('title'))
  if (title)
    return title

  // 6. Visible text content (capped to avoid giant container blobs)
  const text = normalizeAccText(el.textContent)
  if (text && text.length <= 120)
    return text

  return ''
}

/**
 * Recursively collects all elements matching `selector` across Light DOM and open Shadow DOMs.
 */
export function queryAllDeep(
  selector: string,
  root: Document | ShadowRoot = document,
  maxDepth = 8,
): HTMLElement[] {
  const results: HTMLElement[] = []
  const visitedRoots = new Set<Document | ShadowRoot>()

  function walk(currentRoot: Document | ShadowRoot, depth: number) {
    if (!currentRoot || depth > maxDepth || visitedRoots.has(currentRoot))
      return
    visitedRoots.add(currentRoot)

    try {
      const matched = Array.from(currentRoot.querySelectorAll(selector)) as HTMLElement[]
      for (const el of matched) {
        results.push(el)
      }
    }
    catch {
      // ignore invalid selector in this root
    }

    if (depth === maxDepth)
      return

    let allNodes: Element[] = []
    try {
      allNodes = Array.from(currentRoot.querySelectorAll('*'))
    }
    catch {
      return
    }
    for (const node of allNodes) {
      if ((node as HTMLElement).shadowRoot) {
        walk((node as HTMLElement).shadowRoot!, depth + 1)
      }
    }
  }

  walk(root, 0)
  return results
}

/**
 * Pierces nested open ShadowRoots to find the deepest element at viewport coordinates (x, y).
 */
export function deepElementFromPoint(
  x: number,
  y: number,
  root: Document | ShadowRoot = document,
  maxDepth = 10,
): HTMLElement | null {
  let currentRoot: Document | ShadowRoot = root
  let el: HTMLElement | null = null
  let depth = 0

  while (currentRoot && typeof currentRoot.elementFromPoint === 'function' && depth < maxDepth) {
    const hit = currentRoot.elementFromPoint(x, y) as HTMLElement | null
    if (!hit || hit === el)
      break
    el = hit
    if (hit.shadowRoot) {
      currentRoot = hit.shadowRoot
      depth++
    }
    else {
      break
    }
  }
  return el
}

/**
 * Locates visible elements matching a semantic (role, accessibleName) pair across Light & Shadow DOM.
 */
export function findByRoleAndName(
  expectedRole: string,
  expectedName: string,
  root: Document | ShadowRoot = document,
): HTMLElement[] | null {
  const normRole = (expectedRole || '').trim().toLowerCase()
  const normName = normalizeAccText(expectedName).toLowerCase()
  if (!normRole || !normName)
    return null

  const all = queryAllDeep('*', root)
  const exactMatches: HTMLElement[] = []
  const partialMatches: HTMLElement[] = []

  for (const el of all) {
    if (typeof window !== 'undefined' && typeof window.getComputedStyle === 'function') {
      const style = window.getComputedStyle(el)
      if (style.display === 'none' || style.visibility === 'hidden' || style.visibility === 'collapse')
        continue
    }
    if (computeImplicitRole(el) !== normRole)
      continue
    const accName = computeAccessibleName(el).toLowerCase()
    if (!accName)
      continue
    if (accName === normName) {
      exactMatches.push(el)
    }
    else if (accName.includes(normName) || normName.includes(accName)) {
      partialMatches.push(el)
    }
  }

  if (exactMatches.length > 0)
    return exactMatches
  if (partialMatches.length === 1)
    return partialMatches
  return null
}
