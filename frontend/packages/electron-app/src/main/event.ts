import { Buffer } from 'node:buffer'
import fs from 'node:fs/promises'
import path, { join } from 'node:path'

import { BrowserWindow } from 'electron'
import { clipboard, dialog, globalShortcut, ipcMain, screen, shell } from 'electron'
import { IPluginConfig } from '@rpa/shared'
import { to } from 'await-to-js'

import logger from './log'
import { openPath } from './path'
import { getMainWindow, getWindowFromLabel } from './window'
import { checkForUpdates, quitAndInstallUpdates } from './updater'
import { closeSandboxedAppletWindow, listOpenAppletWindows, openSandboxedAppletWindow } from './appletHost'
import type { AppletOpenOptions } from './appletHost'
import { config } from './config'
import { loadExtensions } from './extension'
import { hideOsdBanner, syncGlobalHotkeysFromBackend, updateOsdBanner } from './osdBanner'
import type { OsdBannerPayload } from './osdBanner'

const ALLOWED_EXTERNAL_PROTOCOLS = new Set(['http:', 'https:', 'mailto:'])
const BLOCKED_SENSITIVE_PATH_PATTERNS = [
  /^\\\\[.?]\\/i,
  /[\\/]windows[\\/]system32[\\/]config[\\/]/i,
  /^\/etc\/(shadow|passwd|sudoers)/i,
  /[\\/]\.ssh[\\/]/i,
  /[\\/]\.aws[\\/]credentials$/i,
]

function isAllowedExternalUrl(rawUrl: unknown): rawUrl is string {
  if (typeof rawUrl !== 'string' || !rawUrl.trim())
    return false
  try {
    const parsed = new URL(rawUrl.trim())
    return ALLOWED_EXTERNAL_PROTOCOLS.has(parsed.protocol)
  }
  catch {
    return false
  }
}

function validateReadableFilePath(filePath: unknown): string {
  if (typeof filePath !== 'string' || !filePath.trim() || filePath.includes('\0')) {
    throw new Error('Invalid file path')
  }
  const resolved = path.resolve(filePath)
  for (const pattern of BLOCKED_SENSITIVE_PATH_PATTERNS) {
    if (pattern.test(filePath) || pattern.test(resolved)) {
      throw new Error('Access to sensitive system path is blocked')
    }
  }
  return resolved
}

type MainToRender = (channel: string, msg: string, _win?: BrowserWindow, encode?: boolean) => void

function throttleLeading<T extends (...args: any[]) => void>(fn: T, waitMs: number): T {
  let lastInvoke = 0
  return ((...args: Parameters<T>) => {
    const now = Date.now()
    if (now - lastInvoke >= waitMs) {
      lastInvoke = now
      fn(...args)
    }
  }) as T
}

export const mainToRender: MainToRender = throttleLeading<MainToRender>(
  (channel, msg, _win, encode) => {
    const win = _win || getMainWindow()
    const message = encode ? Buffer.from(msg).toString('base64') : msg
    win?.webContents.send(channel, message)
  },
  1000,
)

export function listenRender() {
  // window-show
  ipcMain.on('window-show', (event) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    win?.show()
  })
  // window-hide
  ipcMain.on('window-hide', (event) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    win?.hide()
  })
  // window-close
  ipcMain.on('window-close', (event, data) => {
    const { label, confirm = false } = data
    const win = label ? getWindowFromLabel(label) : BrowserWindow.fromWebContents(event.sender)

    if (confirm) {
      // 如果 confirm 为 true，则不关闭窗口
      // 发送一个事件给渲染进程，通知它窗口关闭需要确认
      win?.webContents.send('window-close-confirm', true)
    }
    else {
      win?.close()
    }
  })
  // window-destroy
  ipcMain.on('window-destroy', (event) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    win?.destroy()
  })
  // window-maximize
  ipcMain.handle('window-maximize', (event) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    win?.maximize()
    return !!win
  })
  // window-minimize
  ipcMain.handle('window-minimize', (event) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    win?.minimize()
    return !!win
  })

  // window-unmaximize
  ipcMain.handle('window-unmaximize', (event) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    win?.unmaximize()
    return !!win
  })
  // window-restore
  ipcMain.handle('window-restore', (event) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    win?.restore()
    win?.focus()
    return !!win
  })

  // window-focus
  ipcMain.handle('window-focus', (event) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    win?.focus()
    return !!win
  })

  // window-set-title
  ipcMain.on('window-set-title', (event, title) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    win?.setTitle(title)
  })

  // window-set-size
  ipcMain.on('window-set-size', (event, width, height) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    win?.setBounds({ width, height })
  })

  // window-set-position
  ipcMain.on('window-set-position', (event, x, y) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    win?.setPosition(Math.floor(x), Math.floor(y))
  })

  // window-set-resizable
  ipcMain.handle('window-set-resizable', (event, resizable) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    win?.setResizable(resizable)
    return !!win
  })

  // window-is-maximized
  ipcMain.handle('window-is-maximized', (event) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    return win ? win.isMaximized() : false
  })

  // window-is-minimized
  ipcMain.handle('window-is-minimized', (event) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    return win ? win.isMinimized() : false
  })

  // window-is-focused
  ipcMain.handle('window-is-focused', (event) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    return win ? win.isFocused() : false
  })

  // window-center
  ipcMain.on('window-center', (event) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    win?.center()
  })

  // window-set-menubar not effective
  ipcMain.on('window-set-titlebar', (event, visible) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    win?.setMenuBarVisibility(visible)
    win?.setAutoHideMenuBar(!visible)
  })

  // window-set-always-on-top
  ipcMain.on('window-set-always-on-top', (event, alwaysOnTop) => {
    const win = BrowserWindow.fromWebContents(event.sender)
    win?.setAlwaysOnTop(alwaysOnTop, 'pop-up-menu')
  })

  // get-workarea
  ipcMain.handle('get-workarea', () => {
    return screen.getPrimaryDisplay().workArea
  })

  ipcMain.on('open-in-browser', (_event, url) => {
    if (!isAllowedExternalUrl(url)) {
      logger.warn('Blocked disallowed external URL protocol in open-in-browser:', String(url))
      return
    }
    shell.openExternal(url.trim()).catch((err: Error) => {
      logger.error('Failed to open URL in browser:', err)
    })
  })

  ipcMain.handle('open-path', (_event, targetPath) => {
    return new Promise((resolve, reject) => {
      openPath(targetPath).then(() => resolve(true)).catch(reject)
    })
  })

  ipcMain.handle('clipboard-write-text', (_event, text) => {
    try {
      clipboard.writeText(text)
      return true
    }
    catch (err) {
      logger.error('Failed to write text to clipboard:', err)
      return false
    }
  })

  ipcMain.handle('clipboard-read-text', (_event) => {
    try {
      const text = clipboard.readText()
      return text
    }
    catch (err) {
      logger.error('Failed to read text from clipboard:', err)
      return ''
    }
  })

  ipcMain.handle('read-file', async (_event, filePath, encoding = 'utf-8') => {
    try {
      const safePath = validateReadableFilePath(filePath)
      return await fs.readFile(safePath, encoding)
    }
    catch (err) {
      logger.error('Failed to read file:', filePath, err)
      throw err
    }
  })

  ipcMain.handle('save-file', async (_event, fileName: string, buffer: Buffer | string): Promise<boolean> => {
    try {
      const { canceled, filePath } = await dialog.showSaveDialog({
        title: '保存文件',
        defaultPath: fileName,
      })

      if (canceled || !filePath)
        return false

      await fs.writeFile(filePath, buffer)
      return true
    }
    catch (err) {
      logger.error('Failed to save file:', fileName, err)
      return false
    }
  })

  ipcMain.handle('path-join', (_event, ...paths) => {
    return new Promise((resolve, reject) => {
      try {
        const joinedPath = join(...paths)
        resolve(joinedPath)
      }
      catch (err) {
        logger.error('Failed to join paths:', paths, err)
        reject(err)
      }
    })
  })

  ipcMain.handle('global-shortcut-register', (event, shortcut: string) => {
    return new Promise((resolve, reject) => {
      try {
        const success = globalShortcut.register(shortcut, () => {
          if (!event.sender.isDestroyed()) {
            event.sender.send('global-shortcut-triggered', shortcut)
          }
        })
        if (success) {
          resolve(true)
        }
        else {
          logger.error(`Failed to register global shortcut: ${shortcut}`)
          resolve(false)
        }
      }
      catch (err) {
        logger.error('Error registering global shortcut:', err)
        reject(err)
      }
    })
  })

  ipcMain.handle('global-hotkey-sync', async (_event, apiBase?: string) => {
    return await syncGlobalHotkeysFromBackend(apiBase)
  })

  ipcMain.handle('osd-banner-update', (_event, payload: OsdBannerPayload, apiBase?: string) => {
    return updateOsdBanner(payload || {}, apiBase)
  })

  ipcMain.handle('osd-banner-hide', () => {
    hideOsdBanner()
    return true
  })

  ipcMain.handle('takeover-resume', async (_event, sessionId: string, note: string = '', apiBase: string = 'http://127.0.0.1:18080') => {
    try {
      const resp = await fetch(`${apiBase}/local-api/v1/browser/takeover/resume`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sessionId, note }),
      })
      return await resp.json()
    }
    catch (err) {
      logger.error('Failed to resume browser takeover:', err)
      return { ok: false, error: String(err) }
    }
  })

  ipcMain.handle('applet-window-open', (_event, options: AppletOpenOptions) => {
    return openSandboxedAppletWindow(options)
  })

  ipcMain.handle('applet-window-close', (_event, appletId: string) => {
    return { ok: closeSandboxedAppletWindow(appletId) }
  })

  ipcMain.handle('applet-window-list', () => {
    return { ok: true, windows: listOpenAppletWindows() }
  })

  ipcMain.handle('global-shortcut-unregister', (_event, shortcut) => {
    return new Promise((resolve, reject) => {
      try {
        globalShortcut.unregister(shortcut)
        resolve(true)
      }
      catch (err) {
        logger.error('Error unregistering global shortcut:', err)
        reject(err)
      }
    })
  })

  ipcMain.handle('global-shortcut-unregister-all', () => {
    return new Promise((resolve, reject) => {
      try {
        globalShortcut.unregisterAll()
        resolve(true)
      }
      catch (err) {
        logger.error('Error unregistering all global shortcuts:', err)
        reject(err)
      }
    })
  })

  ipcMain.handle('open-dialog', async (_event, dialogObj) => {
    const [err, result] = await to(dialog.showOpenDialog(dialogObj))

    if (err) {
      logger.error('Error showing open dialog:', err)
      throw err
    }

    return result.filePaths
  })

  ipcMain.handle('check-for-updates', async () => {
    return await checkForUpdates()
  })

  ipcMain.on('quit-and-install-updates', () => {
    quitAndInstallUpdates()
  })

  ipcMain.handle('get-app-config', () => {
    return config
  })

  ipcMain.handle('get-plugin-list', async (): Promise<IPluginConfig[]> => {
    return loadExtensions()
  })
}
