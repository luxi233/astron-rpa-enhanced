/**
 * Actionability Guard (inspired by Playwright / T1 RPA engines).
 * Ensures target elements are connected, visible, scrolled into view, geometrically stable
 * (not mid-animation), and unoccluded (including across open Shadow DOMs via 5-point probing)
 * before dispatching clicks or text input.
 */

import { deepElementFromPoint } from './ariaRoleLocator'

export interface ActionabilityOptions {
  timeoutMs?: number
  pollIntervalMs?: number
  stabilityThresholdPx?: number
}

export interface ActionablePoint {
  x: number
  y: number
}

function isInViewport(rect: DOMRect): boolean {
  if (typeof window === 'undefined')
    return true
  const vw = window.innerWidth || document.documentElement.clientWidth
  const vh = window.innerHeight || document.documentElement.clientHeight
  return rect.width > 0 && rect.height > 0 && rect.bottom > 0 && rect.right > 0 && rect.top < vh && rect.left < vw
}

function isVisibleAndInteractive(el: HTMLElement): boolean {
  if (typeof window === 'undefined' || typeof window.getComputedStyle !== 'function')
    return true
  const style = window.getComputedStyle(el)
  if (style.display === 'none' || style.visibility === 'hidden' || style.visibility === 'collapse')
    return false
  if (Number.parseFloat(style.opacity || '1') <= 0.01)
    return false
  if (style.pointerEvents === 'none')
    return false
  return true
}

function hitMatchesElement(hit: HTMLElement | null, el: HTMLElement): boolean {
  if (!hit)
    return true
  if (hit === el || el.contains(hit) || hit.contains(el))
    return true
  // Allow clicking an input whose wrapping <label> receives the hit
  const closestLabel = typeof el.closest === 'function' ? el.closest('label') : null
  if (closestLabel && (hit === closestLabel || closestLabel.contains(hit)))
    return true
  return false
}

/**
 * Finds an unoccluded viewport point on `el` using 5-point probing (center + 4 inset quadrants)
 * with Shadow DOM piercing via `deepElementFromPoint`.
 */
export function getActionablePoint(el: HTMLElement, rect?: DOMRect): ActionablePoint | null {
  const r = rect || el.getBoundingClientRect()
  if (r.width <= 0 || r.height <= 0)
    return null
  if (typeof document === 'undefined' || typeof document.elementFromPoint !== 'function')
    return { x: r.left + r.width / 2, y: r.top + r.height / 2 }

  const vw = typeof window !== 'undefined' ? (window.innerWidth || document.documentElement.clientWidth) : 10000
  const vh = typeof window !== 'undefined' ? (window.innerHeight || document.documentElement.clientHeight) : 10000

  const probes: ActionablePoint[] = [
    { x: r.left + r.width * 0.5, y: r.top + r.height * 0.5 },
    { x: r.left + r.width * 0.25, y: r.top + r.height * 0.5 },
    { x: r.left + r.width * 0.75, y: r.top + r.height * 0.5 },
    { x: r.left + r.width * 0.5, y: r.top + r.height * 0.25 },
    { x: r.left + r.width * 0.5, y: r.top + r.height * 0.75 },
  ]

  for (const pt of probes) {
    if (pt.x < 0 || pt.y < 0 || pt.x >= vw || pt.y >= vh)
      continue
    const hit = deepElementFromPoint(pt.x, pt.y)
    if (hitMatchesElement(hit, el))
      return pt
  }

  return null
}

function isUnoccluded(el: HTMLElement, rect: DOMRect): boolean {
  return getActionablePoint(el, rect) !== null
}

/**
 * Waits briefly until `el` is visible, scrolled into view, stationary, and unoccluded.
 * Zero-delay fast path when the element is already actionable.
 * Always resolves (never throws) so callers can still attempt the action gracefully on timeout.
 */
export async function ensureActionable(el: HTMLElement, options: ActionabilityOptions = {}): Promise<boolean> {
  if (!el || !el.isConnected)
    return false

  const { timeoutMs = 500, pollIntervalMs = 50, stabilityThresholdPx = 2 } = options

  const initialRect = el.getBoundingClientRect()
  // Fast path: already visible, in viewport, and unoccluded
  if (isVisibleAndInteractive(el) && isInViewport(initialRect) && isUnoccluded(el, initialRect)) {
    return true
  }

  // Scroll into center of viewport if off-screen OR occluded by a sticky/fixed header or footer
  if ((!isInViewport(initialRect) || !isUnoccluded(el, initialRect)) && typeof el.scrollIntoView === 'function') {
    try {
      el.scrollIntoView({ behavior: 'instant', block: 'center', inline: 'nearest' })
    }
    catch {
      el.scrollIntoView(false)
    }
  }

  const deadline = Date.now() + timeoutMs
  let prevRect = el.getBoundingClientRect()

  while (Date.now() < deadline) {
    await new Promise(resolve => setTimeout(resolve, pollIntervalMs))
    if (!el.isConnected)
      return false
    const currRect = el.getBoundingClientRect()
    const moved = Math.abs(currRect.left - prevRect.left) > stabilityThresholdPx
      || Math.abs(currRect.top - prevRect.top) > stabilityThresholdPx
    if (!moved && isVisibleAndInteractive(el) && isInViewport(currRect) && isUnoccluded(el, currRect)) {
      return true
    }
    prevRect = currRect
  }

  return isVisibleAndInteractive(el) && isUnoccluded(el, el.getBoundingClientRect())
}
