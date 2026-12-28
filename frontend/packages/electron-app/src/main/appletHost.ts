import fs from 'node:fs'
import path from 'node:path'
import { BrowserWindow, ipcMain } from 'electron'
import logger from './log'
import { getActiveLocalApiPrefix } from './osdBanner'

export interface AppletOpenOptions {
  appletId: string
  title?: string
  entryPath: string
  rootDir?: string
  width?: number
  height?: number
  apiPrefix?: string
}

const appletWindows = new Map<string, BrowserWindow>()
const webContentsToApplet = new Map<number, { appletId: string, apiPrefix: string }>()
let sdkHandlerRegistered = false

function isPathWithin(rootDir: string, targetPath: string): boolean {
  const rel = path.relative(path.resolve(rootDir), path.resolve(targetPath))
  return Boolean(rel) && !rel.startsWith('..') && !path.isAbsolute(rel)
}

export function registerAppletSdkHandlers(): void {
  if (sdkHandlerRegistered)
    return
  sdkHandlerRegistered = true

  ipcMain.handle('applet-sdk-call', async (event, req: { resource: string, action: string, payload?: Record<string, unknown> }) => {
    const bindingInfo = webContentsToApplet.get(event.sender.id)
    if (!bindingInfo) {
      throw new Error('Unauthorized applet SDK call from non-applet window')
    }
    const { appletId, apiPrefix } = bindingInfo
    const resource = String(req?.resource || '').trim().toLowerCase()
    if (!['kv', 'db', 'bucket'].includes(resource)) {
      throw new Error(`Unsupported applet SDK resource: ${resource}`)
    }
    const resp = await fetch(`${apiPrefix}/applets/${resource}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        applet_id: appletId,
        op: String(req?.action || ''),
        ...(req?.payload || {}),
      }),
    })
    const data = await resp.json()
    if (!resp.ok) {
      throw new Error(String((data as { detail?: string })?.detail || `Applet SDK HTTP ${resp.status}`))
    }
    return data
  })
}

export function openSandboxedAppletWindow(options: AppletOpenOptions): { ok: boolean, appletId: string, windowId: number } {
  registerAppletSdkHandlers()
  const appletId = String(options.appletId || '').trim()
  if (!/^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$/.test(appletId)) {
    throw new Error(`Invalid appletId: ${appletId}`)
  }

  const existing = appletWindows.get(appletId)
  if (existing && !existing.isDestroyed()) {
    existing.focus()
    return { ok: true, appletId, windowId: existing.id }
  }

  const resolvedEntry = path.resolve(options.entryPath)
  if (options.rootDir && !isPathWithin(options.rootDir, resolvedEntry)) {
    throw new Error('Blocked applet entry path traversal outside applet root directory')
  }
  if (!fs.existsSync(resolvedEntry)) {
    throw new Error(`Applet entry HTML not found: ${resolvedEntry}`)
  }

  const preloadPath = path.join(__dirname, '../preload/appletPreload.js')
  const apiPrefix = String(options.apiPrefix || getActiveLocalApiPrefix()).replace(/\/+$/, '')

  const win = new BrowserWindow({
    width: Math.max(360, Number(options.width || 900)),
    height: Math.max(260, Number(options.height || 640)),
    title: options.title || `Astron Applet · ${appletId}`,
    autoHideMenuBar: true,
    webPreferences: {
      preload: preloadPath,
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      partition: `persist:applet-${appletId}`,
    },
  })

  // Deny unexpected popup windows & external navigation inside sandboxed applets
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  win.webContents.on('will-navigate', (ev, targetUrl) => {
    if (!targetUrl.startsWith('file://') && !targetUrl.startsWith(apiPrefix)) {
      ev.preventDefault()
      logger.warn(`Blocked external navigation inside sandboxed applet ${appletId}: ${targetUrl}`)
    }
  })

  const wcId = win.webContents.id
  webContentsToApplet.set(wcId, { appletId, apiPrefix })
  appletWindows.set(appletId, win)

  win.on('closed', () => {
    webContentsToApplet.delete(wcId)
    appletWindows.delete(appletId)
  })

  win.loadFile(resolvedEntry).catch((err) => {
    logger.error(`Failed to load applet ${appletId} entry ${resolvedEntry}:`, err)
  })

  return { ok: true, appletId, windowId: win.id }
}

export function closeSandboxedAppletWindow(appletId: string): boolean {
  const win = appletWindows.get(appletId)
  if (!win || win.isDestroyed())
    return false
  win.close()
  return true
}

export function listOpenAppletWindows(): Array<{ appletId: string, windowId: number }> {
  const out: Array<{ appletId: string, windowId: number }> = []
  for (const [appletId, win] of appletWindows.entries()) {
    if (!win.isDestroyed())
      out.push({ appletId, windowId: win.id })
  }
  return out
}
