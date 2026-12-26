import { directoryXpath, getElementByXPath, getElementDirectory, getIFramesElements, getIframeTransform } from './element'
import { requestFrame } from './message'

const currentFrameInfo = {
  frameId: 0,
  iframeXpath: '',
  iframePathDirs: [] as ElementDirectory[],
  iframeSrc: '',
  iframeName: '',
  iframeTransform: {
    scaleX: 1,
    scaleY: 1,
  },
}

const boundFrames = new WeakSet<Element>()
let iframeObserver: MutationObserver | null = null

function postToIframe(frameDom: Element) {
  const iframe = frameDom as HTMLIFrameElement
  try {
    iframe.contentWindow?.postMessage({
      key: 'setCurrentWindowIframeInfo',
      data: {
        iframeXpath: directoryXpath(iframe),
        iframeTransform: getIframeTransform(iframe),
        iframePathDirs: getElementDirectory(iframe),
        iframeSrc: iframe.getAttribute('src') || '',
        iframeName: iframe.getAttribute('name') || '',
      },
    }, '*')
  }
  catch {
    // Cross-origin frame access or detached frame; ignore safely
  }
}

function postToParent() {
  try {
    window.parent.postMessage({
      key: 'getCurrentWindowIframeInfo',
    }, '*')
    window.parent.postMessage({
      key: 'bindCurrentWindowIframeInfo',
      data: currentFrameInfo,
    }, '*')
  }
  catch {
    // Ignore detached parent window errors
  }
}

function bindSingleFrame(frame: Element) {
  if (!boundFrames.has(frame)) {
    boundFrames.add(frame)
    frame.addEventListener('load', () => {
      postToIframe(frame)
    })
  }
  postToIframe(frame)
}

function tagFrames() {
  const frames = getIFramesElements()
  frames.forEach((frame) => {
    bindSingleFrame(frame)
  })
  if (window.parent !== window) {
    postToParent()
  }
}

function findIframeElement(frameInfo: typeof currentFrameInfo): HTMLElement | null {
  if (frameInfo.iframeXpath) {
    const byXpath = getElementByXPath(frameInfo.iframeXpath)
    if (byXpath)
      return byXpath
  }
  // Fallback: match by stable name or src when dynamic id/index shifted
  const frames = getIFramesElements() as HTMLElement[]
  if (frameInfo.iframeName) {
    const byName = frames.find(f => f.getAttribute('name') === frameInfo.iframeName)
    if (byName)
      return byName
  }
  if (frameInfo.iframeSrc) {
    const bySrc = frames.find(f => (f.getAttribute('src') || '') === frameInfo.iframeSrc)
    if (bySrc)
      return bySrc
  }
  return null
}

function tagFrameId(frameInfo: typeof currentFrameInfo) {
  const iframeEle = findIframeElement(frameInfo)
  if (iframeEle) {
    iframeEle.dataset.astronFrameId = String(frameInfo.frameId)
  }
}

function requestFrameId() {
  requestFrame().then((frameId) => {
    currentFrameInfo.frameId = frameId as number
    if (frameId !== 0) {
      window.parent.postMessage({
        key: 'bindCurrentWindowIframeInfo',
        data: currentFrameInfo,
      }, '*')
    }
  })
}

function listenMessage(ev: MessageEvent) {
  // Guard against non-object / null postMessage payloads from third-party scripts
  if (!ev.data || typeof ev.data !== 'object')
    return
  const { key, data } = ev.data
  if (data && key === 'setCurrentWindowIframeInfo') {
    currentFrameInfo.iframeXpath = data.iframeXpath || ''
    currentFrameInfo.iframeTransform = data.iframeTransform || { scaleX: 1, scaleY: 1 }
    currentFrameInfo.iframePathDirs = data.iframePathDirs || []
    currentFrameInfo.iframeSrc = data.iframeSrc || ''
    currentFrameInfo.iframeName = data.iframeName || ''
  }
  if (key === 'getCurrentWindowIframeInfo') {
    tagFrames()
  }
  if (data && key === 'bindCurrentWindowIframeInfo') {
    tagFrameId(data)
  }
}

function observeDynamicIframes() {
  if (iframeObserver || typeof MutationObserver === 'undefined' || !document.documentElement)
    return
  iframeObserver = new MutationObserver((mutations) => {
    let foundNewFrame = false
    for (const m of mutations) {
      for (const node of Array.from(m.addedNodes)) {
        if (!(node instanceof HTMLElement))
          continue
        const tag = node.tagName.toLowerCase()
        if (tag === 'iframe' || tag === 'frame') {
          bindSingleFrame(node)
          foundNewFrame = true
        }
        else if (node.querySelector && node.querySelector('iframe, frame')) {
          foundNewFrame = true
        }
      }
    }
    if (foundNewFrame) {
      tagFrames()
    }
  })
  iframeObserver.observe(document.documentElement, { childList: true, subtree: true })
}

function loadIframe() {
  window.removeEventListener('message', listenMessage)
  window.addEventListener('message', listenMessage)
  requestFrameId()
  tagFrames()
  observeDynamicIframes()
}

export { currentFrameInfo, loadIframe, tagFrameId, tagFrames }
