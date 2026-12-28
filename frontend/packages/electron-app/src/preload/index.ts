import { contextBridge, ipcRenderer } from 'electron'

const ALLOWED_IPC_CHANNELS = new Set<string>([
  'applet-window-close',
  'applet-window-list',
  'applet-window-open',
  'check-for-updates',
  'clipboard-read-text',
  'clipboard-write-text',
  'electron-info',
  'exit_scheduling_mode',
  'get-app-config',
  'get-plugin-list',
  'get-workarea',
  'global-hotkey-sync',
  'global-shortcut-register',
  'global-shortcut-triggered',
  'global-shortcut-unregister',
  'global-shortcut-unregister-all',
  'ipcCreateWindow',
  'main_window_onload',
  'open-dialog',
  'open-in-browser',
  'open-path',
  'osd-banner-hide',
  'osd-banner-update',
  'path-join',
  'power-resume',
  'quit-and-install-updates',
  'read-file',
  'save-file',
  'scheduler-event',
  'stop_task',
  'takeover-resume',
  'tray_change',
  'update-downloaded',
  'w2w',
  'window-center',
  'window-close',
  'window-close-confirm',
  'window-destroy',
  'window-focus',
  'window-hide',
  'window-is-focused',
  'window-is-maximized',
  'window-is-minimized',
  'window-maximize',
  'window-minimize',
  'window-restore',
  'window-set-always-on-top',
  'window-set-menubar',
  'window-set-position',
  'window-set-resizable',
  'window-set-size',
  'window-set-title',
  'window-set-titlebar',
  'window-show',
  'window-unmaximize',
])

function assertAllowedChannel(channel: string): void {
  if (!ALLOWED_IPC_CHANNELS.has(channel)) {
    throw new Error(`Blocked unauthorized IPC channel: ${channel}`)
  }
}

ipcRenderer.on('electron-info', (_ev, data) => {
  localStorage.setItem('electron', data)
})

contextBridge.exposeInMainWorld('electron', {
  ipcRenderer: {
    invoke: (channel: string, ...args: unknown[]) => {
      assertAllowedChannel(channel)
      return ipcRenderer.invoke(channel, ...args)
    },
    send: (channel: string, ...args: unknown[]) => {
      assertAllowedChannel(channel)
      return ipcRenderer.send(channel, ...args)
    },
    sendTo: (webContentsId: number, channel: string, ...args: unknown[]) => {
      assertAllowedChannel(channel)
      return ipcRenderer.sendTo(webContentsId, channel, ...args)
    },
    on: (channel: string, listener: Parameters<typeof ipcRenderer.on>[1]) => {
      assertAllowedChannel(channel)
      return ipcRenderer.on(channel, listener)
    },
    off: (channel: string, listener: Parameters<typeof ipcRenderer.off>[1]) => {
      assertAllowedChannel(channel)
      return ipcRenderer.off(channel, listener)
    },
  },
  globalShortcut: {
    register: (shortcut: string, callback: () => void) => {
      const listener = (_event: unknown, triggered: string) => {
        if (triggered === shortcut) {
          callback()
        }
      }
      ipcRenderer.on('global-shortcut-triggered', listener)
      return ipcRenderer
        .invoke('global-shortcut-register', shortcut)
        .then((ok: boolean) => {
          if (!ok) {
            ipcRenderer.off('global-shortcut-triggered', listener)
          }
          return Boolean(ok)
        })
        .catch((err: Error) => {
          ipcRenderer.off('global-shortcut-triggered', listener)
          console.error('Failed to register global shortcut:', err)
          return false
        })
    },
    unregister: (shortcut: string) => {
      return ipcRenderer
        .invoke('global-shortcut-unregister', shortcut)
        .then(() => true)
        .catch((err: Error) => {
          console.error('Failed to unregister global shortcut:', err)
          return false
        })
    },
    unregisterAll: () => {
      return ipcRenderer
        .invoke('global-shortcut-unregister-all')
        .then(() => true)
        .catch((err: Error) => {
          console.error('Failed to unregister all global shortcuts:', err)
          return false
        })
    },
  },
  clipboard: {
    readText: async () => {
      const text = await ipcRenderer.invoke('clipboard-read-text')
      return text
    },
    writeText: (text: string) => {
      return ipcRenderer
        .invoke('clipboard-write-text', text)
        .then(() => true)
        .catch((err: Error) => {
          console.error('Failed to write text to clipboard:', err)
          return false
        })
    },
  },
})
