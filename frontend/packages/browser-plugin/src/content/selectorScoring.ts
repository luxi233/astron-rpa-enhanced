/**
 * Selector stability scoring & dynamic token filtering for Web element picking.
 * Clean-room implementation for astron-rpa browser-plugin.
 */

export interface ScoredAttribute {
  name: string
  value: string
  score: number
}

/**
 * Attribute stability weights (higher = more resilient to frontend deploys).
 */
export const STABLE_ATTR_WEIGHTS: Record<string, number> = {
  'data-testid': 100,
  'data-test-id': 100,
  'data-test': 98,
  'data-cy': 98,
  'data-qa': 96,
  'data-e2e': 96,
  'data-automation-id': 96,
  'data-automation': 94,
  'id': 88,
  'name': 82,
  'aria-label': 80,
  'for': 76,
  'placeholder': 72,
  'role': 66,
  'title': 64,
  'alt': 64,
  'data-key': 62,
  'data-name': 62,
  'data-action': 60,
  'data-field': 60,
  'type': 56,
}

/**
 * Volatile attributes that should never be auto-checked as stable locators.
 */
const VOLATILE_ATTRS = new Set([
  'style',
  'tabindex',
  'value',
  'aria-expanded',
  'aria-selected',
  'aria-checked',
  'aria-pressed',
  'aria-activedescendant',
  'aria-controls',
  'aria-owns',
  'aria-describedby',
  'aria-hidden',
  'aria-busy',
  'aria-invalid',
  'draggable',
  'contenteditable',
])

const UUID_REGEX = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i
const FRAMEWORK_DYNAMIC_PATTERNS: RegExp[] = [
  // React useId (:r0:, :r1a:, :R12m:)
  /^:[rR][0-9a-zA-Z]+:$/,
  // Ant Design v5 CSS-in-JS & CSS variable hashes
  /^css-dev-only-do-not-override-[a-zA-Z0-9_-]+$/,
  /^css-var-r[0-9a-zA-Z]+$/,
  // Emotion / Styled-Components / Linaria / JSS / CSS Modules hashes
  /^(?:css|sc|jsx|jss|emotion|styled|go|tw)-[a-zA-Z0-9_-]{4,}$/,
  // Vue scoped style hashes
  /^data-v-[0-9a-f]{6,}$/i,
  // Element Plus / Ant Design / Arco / Semi / Naive UI / Layui / TDesign / Radix / HeadlessUI / MUI / Angular auto IDs
  /^(?:el-id|el-popper-container|rc-tabs|rc_select|ant-select|arco-select-popup|semi-portal|n-popover|layui-layer|t-popup|mui|radix|headlessui|ng-tns|ember|react-select|select2|downshift|tippy|popper)[-_]?[a-zA-Z0-9_-]*\d+[a-zA-Z0-9_-]*$/i,
  // CSS Modules suffix hash: Component_class__a1B2c or name___2k3j1
  /__[a-zA-Z0-9_-]{5,}$/,
  // Long pure numeric or timestamp-like suffix (e.g. item-1703123456789 or row_982341)
  /(?:^|[-_])\d{5,}$/,
  // Pure numeric token
  /^\d+$/,
]

const EPHEMERAL_STATE_TOKENS = new Set([
  'active',
  'hover',
  'hovered',
  'focus',
  'focused',
  'focus-visible',
  'selected',
  'checked',
  'open',
  'opened',
  'closed',
  'show',
  'showing',
  'hide',
  'hidden',
  'visible',
  'disabled',
  'enabled',
  'loading',
  'pending',
  'error',
  'invalid',
  'valid',
  'dirty',
  'touched',
  'dragging',
  'dragover',
  'collapsed',
  'expanded',
  'current',
])

const EPHEMERAL_STATE_REGEX = /(?:^|[-_])(temp|dynamic|random|unique|session|token|uuid|rand|hover|hovered|active|focus|focused|selected|checked|open|opened|show|hide|hidden|loading|dragging|ng-dirty|ng-touched|ng-pristine|ng-valid|ng-invalid)(?:$|[-_])/i

/**
 * Checks whether a single token (an ID or a single CSS class name) looks
 * auto-generated, hashed, or tied to transient UI state.
 */
export function isDynamicToken(token: string): boolean {
  if (!token)
    return true
  const trimmed = token.trim()
  if (!trimmed || trimmed.length > 80)
    return true

  const lower = trimmed.toLowerCase()
  if (EPHEMERAL_STATE_TOKENS.has(lower))
    return true
  if (UUID_REGEX.test(trimmed))
    return true
  if (EPHEMERAL_STATE_REGEX.test(lower))
    return true

  for (const pattern of FRAMEWORK_DYNAMIC_PATTERNS) {
    if (pattern.test(trimmed))
      return true
  }

  // Detect high-entropy random/hashed tokens: >= 6 chars with mixed letters+digits
  // and abnormal digit ratio or camel/hex entropy (e.g. "a1b2c3d4", "x9K2mP7q")
  if (trimmed.length >= 6 && /^[a-zA-Z0-9]+$/.test(trimmed)) {
    const digits = (trimmed.match(/\d/g) || []).length
    const uppers = (trimmed.match(/[A-Z]/g) || []).length
    const lowers = (trimmed.match(/[a-z]/g) || []).length
    // Pure hex-like hash with both digits and letters (len >= 6)
    if (digits >= 2 && (lowers + uppers) >= 2 && /^[0-9a-f]+$/i.test(trimmed))
      return true
    // Mixed upper + lower + digits in a single unseparated token (e.g. "aB3xY9z")
    if (digits >= 2 && uppers >= 1 && lowers >= 1 && trimmed.length >= 7)
      return true
  }

  // Long unseparated alphanumeric string (>= 20 chars without hyphens/underscores)
  if (trimmed.length >= 20 && !trimmed.includes('-') && !trimmed.includes('_'))
    return true

  return false
}

/**
 * Safe CSS identifier escape that works in both browser and jsdom environments.
 */
export function escapeCssIdentifier(value: string): string {
  if (typeof CSS !== 'undefined' && typeof CSS.escape === 'function') {
    return CSS.escape(value)
  }
  return value.replace(/([^\w-])/g, '\\$1')
}

/**
 * Checks if an ID is stable (non-dynamic) and unique within the given root.
 */
export function isStableUniqueId(id: string | null | undefined, root: Document | ShadowRoot = document): boolean {
  if (!id || isDynamicToken(id))
    return false
  try {
    return root.querySelectorAll(`#${escapeCssIdentifier(id)}`).length === 1
  }
  catch {
    return false
  }
}

/**
 * Scores an attribute name/value pair for selector stability.
 * Returns 0 if the attribute is volatile, empty, overly long, or dynamic.
 */
export function scoreAttribute(attrName: string, attrValue: string): number {
  if (!attrName || !attrValue)
    return 0
  const trimmed = attrValue.trim()
  if (!trimmed || trimmed.length > 100)
    return 0

  const lowerName = attrName.toLowerCase()
  if (VOLATILE_ATTRS.has(lowerName))
    return 0

  const baseWeight = STABLE_ATTR_WEIGHTS[lowerName] ?? 0
  if (baseWeight === 0) {
    // Allow custom data-* attributes that look semantic and non-dynamic
    if (lowerName.startsWith('data-') && !lowerName.startsWith('data-v-') && !isDynamicToken(trimmed)) {
      return 52
    }
    return 0
  }

  // For id / data-key / name, reject dynamic tokens
  if ((lowerName === 'id' || lowerName === 'name' || lowerName === 'data-key' || lowerName === 'for') && isDynamicToken(trimmed)) {
    return 0
  }

  return baseWeight
}

/**
 * Scores a single CSS class name. Returns 0 for dynamic, state, or utility classes.
 */
export function scoreClassName(cls: string): number {
  if (!cls || isDynamicToken(cls))
    return 0
  // Reject Tailwind/utility-like classes with colons, brackets, slashes, or numeric fractions
  if (/[:[\]/!%]/.test(cls))
    return 0
  // Reject single-char or common Tailwind/utility classes (spacing, layout, typography, shadows, z-index, transitions)
  if (
    cls.length <= 2
    || /^(?:m|p|mt|mb|ml|mr|mx|my|pt|pb|pl|pr|px|py|w|h|min-w|max-w|min-h|max-h|gap|gap-x|gap-y|space-x|space-y|text|font|leading|tracking|bg|border|rounded|shadow|opacity|z|inset|top|bottom|left|right|flex|grid|col-span|row-span|items|justify|self|content|place|block|inline|inline-block|inline-flex|hidden|relative|absolute|fixed|sticky|overflow|overflow-x|overflow-y|cursor|pointer-events|select|transition|duration|ease|delay|animate|whitespace|truncate|shrink|grow|box|sr-only)(?:-[a-z0-9.]+)?$/i.test(cls)
  )
    return 5

  // Semantic BEM or component classes (e.g. "submit-btn", "login-form__input") score highest
  if (cls.includes('-') || cls.includes('_'))
    return 45
  return 35
}

/**
 * Picks the highest-scoring stable CSS class on an element, preferring classes
 * not shared by sibling elements.
 */
export function pickBestClass(element: HTMLElement): string {
  const classList = Array.from(element.classList || [])
  if (classList.length === 0)
    return ''

  const siblings = element.parentElement
    ? Array.from(element.parentElement.children).filter(s => s !== element)
    : []

  let bestClass = ''
  let bestScore = 0

  for (const cls of classList) {
    const baseScore = scoreClassName(cls)
    if (baseScore <= 0)
      continue
    const sharedWithSibling = siblings.some(s => s.classList.contains(cls))
    const finalScore = sharedWithSibling ? baseScore - 20 : baseScore + 20
    if (finalScore > bestScore) {
      bestScore = finalScore
      bestClass = cls
    }
  }

  // Only return genuinely stable classes (skip pure utility classes when better options don't exist)
  return bestScore >= 25 ? bestClass : ''
}

/**
 * Checks whether a given attribute on an element is unique within the root document/shadowRoot.
 */
export function isUniqueAttrInRoot(
  tagName: string,
  attrName: string,
  attrValue: string,
  root: Document | ShadowRoot = document,
): boolean {
  if (!attrName || !attrValue)
    return false
  try {
    const escapedVal = attrValue.replace(/\\/g, '\\\\').replace(/"/g, '\\"')
    const selector = `${tagName}[${attrName}="${escapedVal}"]`
    return root.querySelectorAll(selector).length === 1
  }
  catch {
    return false
  }
}

/**
 * Extracts and ranks stable non-special attributes from an element.
 */
export function extractStableAttrs(element: HTMLElement): ScoredAttribute[] {
  const results: ScoredAttribute[] = []
  const skip = new Set(['id', 'class', 'type', 'text', 'index', 'local-name'])

  for (let i = 0; i < element.attributes.length; i++) {
    const attr = element.attributes[i]
    if (!attr || skip.has(attr.name))
      continue
    const score = scoreAttribute(attr.name, attr.value)
    if (score >= 60) {
      results.push({ name: attr.name, value: attr.value.trim(), score })
    }
  }

  results.sort((a, b) => b.score - a.score)
  return results
}
