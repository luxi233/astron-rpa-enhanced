/**
 * Actionability Guard (inspired by Playwright / T1 RPA engines).
 * Ensures target elements are connected, scrolled into view, geometrically stable (not mid-animation),
 * and unoccluded before dispatching clicks or text input.
 */

export interface ActionabilityOptions {
  timeoutMs?: number
  pollIntervalMs?: number
  stabilityThresholdPx?: number
}

function isInViewport(rect: DOMRect): boolean {
  if (typeof window === 'undefined')
    return true
  const vw = window.innerWidth || document.documentElement.clientWidth
  const vh = window.innerHeight || document.documentElement.clientHeight
  return rect.width > 0 && rect.height > 0 && rect.bottom > 0 && rect.right > 0 && rect.top < vh && rect.left < vw
}

function isUnoccluded(el: HTMLElement, rect: DOMRect): boolean {
  if (typeof document === 'undefined' || typeof document.elementFromPoint !== 'function')
    return true
  if (rect.width <= 0 || rect.height <= 0)
    return false
  const cx = rect.left + rect.width / 2
  const cy = rect.top + rect.height / 2
  const hit = document.elementFromPoint(cx, cy)
  if (!hit)
    return true
  if (hit === el || el.contains(hit) || hit.contains(el))
    return true
  // Allow clicking an input whose wrapping <label> receives the hit
  const closestLabel = el.closest('label')
  if (closestLabel && (hit === closestLabel || closestLabel.contains(hit)))
    return true
  return false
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
  // Fast path: already in viewport and unoccluded
  if (isInViewport(initialRect) && isUnoccluded(el, initialRect)) {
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
    if (!moved && isInViewport(currRect) && isUnoccluded(el, currRect)) {
      return true
    }
    prevRect = currRect
  }

  return isUnoccluded(el, el.getBoundingClientRect())
}
