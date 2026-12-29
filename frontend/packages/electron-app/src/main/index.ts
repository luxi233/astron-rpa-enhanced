import { app, BrowserWindow, ipcMain, powerMonitor, protocol, session } from 'electron'
import path from 'node:path'

import type { W2WType } from '../types'

import { config, isEngineStartSkipped } from './config'
import logger from './log'
import { envJson } from './env'
import { listenRender } from './event'
import { destroyOsdBanner, startOsdBannerPoller, syncGlobalHotkeysFromBackend } from './osdBanner'
import { checkPythonRpaProcess, closeSubProcess, startBackend } from './server'
import { changeTray, createTray } from './tray'
import { createSubWindow, createMainWindow as createWindow, electronInfo, getWindowFromLabel, getMainWindow, WindowStack } from './window'
import { rendererPath, windowBaseUrl, extensionHost } from './path'
import { getExtensionResourcePath } from './extension'

const startTime = Date.now()
globalThis.MainWindowLoaded = false

app.disableHardwareAcceleration()
/**
 * 把 rpa 协议注册为“特权协议”，赋予 standard 和 secure 等权限
 * 使其拥有完整的浏览器上下文（localStorage、fetch、ServiceWorker 等）。
 */
protocol.registerSchemesAsPrivileged([
  {
    scheme: 'rpa',
    privileges: {
      secure: true,
      standard: true,
      supportFetchAPI: true,
      corsEnabled: true,
      allowServiceWorkers: true,
    },
  },
])

function createMainWindow() {
  const mainWindow = createWindow()
  const url = windowBaseUrl + 'boot.html'
  const maxRetryCount = 5
  let retryCount = 0
  logger.info(`app load url: ${url}`)

  function loadMainWindow() {
    if (mainWindow.isDestroyed()) return

    mainWindow.loadURL(url).then(() => electronInfo(mainWindow)).catch(() => {
      if (app.isPackaged || retryCount >= maxRetryCount) {
        logger.error('Failed to load URL')
        return
      }

      retryCount++
      logger.error(`Failed to load URL, retrying in 10 seconds (${retryCount}/${maxRetryCount})`)
      setTimeout(loadMainWindow, 10 * 1000)
    })
  }

  mainWindow.webContents.on('preload-error', (_event, preloadPath, error) => {
    logger.error(`[preload-error] ${preloadPath}: ${error?.stack || error?.message || String(error)}`)
  })
  mainWindow.webContents.on('console-message', (_event, level, message, line, sourceId) => {
    if (level >= 2) {
      logger.warn(`[renderer:${level}] ${message} (${sourceId}:${line})`)
    }
  })
  mainWindow.webContents.once('did-finish-load', () => {
    setTimeout(() => {
      if (!globalThis.MainWindowLoaded) {
        logger.warn('main_window_onload did not fire within 1500ms after did-finish-load; starting backend from main process fallback')
        globalThis.MainWindowLoaded = true
        startBackend()
      }
    }, 1500)
  })

  loadMainWindow()
  mainWindow.once('ready-to-show', () => {
    WindowStack.set('main', mainWindow)
    mainWindow.show()
    logger.info(`app show: ${`${Date.now() - startTime}ms`}`)
  })
  createTray(mainWindow)
}

function buildCorsWhiteUrls(): string[] {
  const urls = new Set<string>([
    ...envJson.REQUEST_WHITE_URL,
    'http://127.0.0.1:*/*',
    'http://localhost:*/*',
  ])
  if (config?.remote_addr) {
    try {
      const parsed = new URL(config.remote_addr)
      if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
        urls.add(`${parsed.origin}/*`)
      }
    }
    catch {
      // Ignore malformed remote_addr
    }
  }
  return Array.from(urls)
}

function sessionHanlder() {
  let setCookieKey = ''
  let jsessionIdValue = ''
  const pattern = /jwt=(.*?);/i
  const whiteUrls = buildCorsWhiteUrls()
  session.defaultSession.webRequest.onHeadersReceived(
    {
      urls: whiteUrls,
    },
    (details, callback) => {
      const responseHeaders = details.responseHeaders || {}
      if (responseHeaders['Set-Cookie']) {
        setCookieKey = 'Set-Cookie'
      }
      else {
        setCookieKey = 'set-cookie'
      }
      if (responseHeaders[setCookieKey] && responseHeaders[setCookieKey].length) {
        for (let i = 0; i < responseHeaders[setCookieKey].length; i++) {
          responseHeaders[setCookieKey][i] += '; SameSite=None; Secure'
          const match = responseHeaders[setCookieKey][i].match(pattern)
          const val = match && match[1]
          jsessionIdValue = val || ''
        }
      }

      // Apply scoped CORS headers for trusted local/configured backend origins instead of disabling webSecurity globally
      const hasAcao = Object.keys(responseHeaders).some(k => k.toLowerCase() === 'access-control-allow-origin')
      if (!hasAcao) {
        responseHeaders['Access-Control-Allow-Origin'] = [app.isPackaged ? 'rpa://localhost' : 'http://localhost:1420']
        responseHeaders['Access-Control-Allow-Credentials'] = ['true']
        responseHeaders['Access-Control-Allow-Headers'] = ['Content-Type, Authorization, X-Requested-With, Accept, Origin, Cache-Control, Pragma, X-Astron-Token, terminal_id']
        responseHeaders['Access-Control-Allow-Methods'] = ['GET,POST,PUT,DELETE,PATCH,OPTIONS']
      }
      callback({ responseHeaders })
    },
  )
  session.defaultSession.webRequest.onBeforeSendHeaders(
    {
      urls: whiteUrls,
    },
    (details, callback) => {
      const headers = details.requestHeaders
      if (jsessionIdValue) {
        headers.Cookie = `jwt=${jsessionIdValue};`
      }
      callback({ cancel: false, requestHeaders: headers })
    },
  )
}

function resolveContainedPath(baseDir: string, relativeParts: string[]): string | null {
  if (!baseDir)
    return null
  const normalizedBase = path.resolve(baseDir)
  const decodedParts = relativeParts.map((part) => {
    const decoded = decodeURIComponent(part)
    if (decoded.includes('\0')) {
      throw new Error('Null byte in rpa:// path')
    }
    return decoded
  })
  const resolved = path.resolve(normalizedBase, ...decodedParts)
  const rel = path.relative(normalizedBase, resolved)
  if (rel.startsWith('..') || path.isAbsolute(rel)) {
    return null
  }
  return resolved
}

function registerRpaProtocol() {
  // 注册自定义协议 rpa://localhost/boot.html 映射到本地 rendererPath/boot.html
  protocol.registerFileProtocol('rpa', (request, callback) => {
    try {
      const u = new URL(request.url)
      if (u.hostname === extensionHost) {
        const paths = u.pathname.split('/').filter(Boolean)
        const extensionName = paths[0]
        if (!extensionName) {
          callback({ error: -10 })
          return
        }
        const extResourcePath = getExtensionResourcePath(extensionName)
        const filePath = resolveContainedPath(extResourcePath, paths.slice(1))
        if (!filePath) {
          logger.warn('Blocked path traversal in rpa:// extension request:', request.url)
          callback({ error: -10 })
          return
        }
        callback({ path: filePath })
      }
      else {
        const relPath = u.pathname.replace(/^\/+/, '')
        const filePath = resolveContainedPath(rendererPath, [relPath])
        if (!filePath) {
          logger.warn('Blocked path traversal in rpa:// renderer request:', request.url)
          callback({ error: -10 })
          return
        }
        callback({ path: filePath })
      }
    }
    catch (err) {
      logger.error('rpa protocol file resolve error:', err)
      callback({ error: -10 })
    }
  })
}

async function ready() {
  logger.info('app ready')
  await checkProcess()
  sessionHanlder()
  registerRpaProtocol()
  listenRender()
  createMainWindow()
}

async function checkProcess() {
  if (isEngineStartSkipped()) {
    logger.info('Skipping Engine process check because Engine start is disabled')
    return
  }

  const isRunning = await checkPythonRpaProcess()
  if (isRunning) {
    logger.warn(`Another python setup is already running.`)
    app.quit()
  }
  else {
    logger.info(`No other python setup found.`)
  }
}

const gotTheLock = app.requestSingleInstanceLock()
if (!gotTheLock) {
  app.quit()
}
else {
  app.on('second-instance', () => {
    // 聚焦到已有窗口
    const mainWindow = getMainWindow()
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore()
      mainWindow.focus()
    }
  });
  // 在Electron完成初始化时被触发
  app.whenReady().then(async () => {
    await ready()
    const notifyPowerResume = (eventName: string) => {
      logger.info(`Power monitor event received: ${eventName}; notifying open windows to recover connections`)
      for (const win of BrowserWindow.getAllWindows()) {
        if (!win.isDestroyed()) {
          win.webContents.send('power-resume', { event: eventName, timestamp: Date.now() })
        }
      }
    }
    powerMonitor.on('resume', () => notifyPowerResume('resume'))
    powerMonitor.on('unlock-screen', () => notifyPowerResume('unlock-screen'))
    startOsdBannerPoller()
    syncGlobalHotkeysFromBackend().catch(() => {})
  }).catch((err) => {
    logger.error('app ready error', err.toString())
  })
}

app.on('window-all-closed', () => {
  app.quit()
})

let isQuitting = false
app.on('before-quit', async (e) => {
  if (isQuitting) return
  e.preventDefault()
  isQuitting = true
  destroyOsdBanner()
  if (isEngineStartSkipped()) {
    logger.info('Skipping Engine cleanup because Engine start is disabled')
    app.exit()
    return
  }
  await closeSubProcess()
  app.exit()
})

ipcMain.handle('ipcCreateWindow', (_event, options) => {
  const local_win = createSubWindow(options)
  const id = local_win.id
  const mainWindow = getMainWindow()
  local_win.once('close', () => {
    mainWindow?.webContents.send('window-close', id)
    options.label && WindowStack.delete(options.label)
  })
  return id
})

ipcMain.handle('w2w', (_event, arg: W2WType) => {
  logger.info('w2w', JSON.stringify(arg))
  const targetWin = getWindowFromLabel(arg.target) || getMainWindow()
  targetWin?.webContents.send('w2w', arg)
  return true
})

ipcMain.handle('main_window_onload', (_event) => {
  logger.info(`main_window_onload invoked (alreadyLoaded=${globalThis.MainWindowLoaded})`)
  if (globalThis.MainWindowLoaded)
    return true
  startBackend()
  globalThis.MainWindowLoaded = true
  return true
})

ipcMain.handle('tray_change', (_event, { mode, status }) => {
  const mainWindow = getMainWindow()
  mainWindow && changeTray(mainWindow, mode, status)
})
