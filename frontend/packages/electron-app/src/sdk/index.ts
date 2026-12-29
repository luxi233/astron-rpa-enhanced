import './polyfill'
import ClipboardManager from './clipboardManager'
import ShortCutManager from './shortcutManager'
import UpdaterManager from './updaterManager'
import UtilsManager from './utilsManager'
import ElectronWindowManager from './windowManager'

if (typeof window === 'undefined') {
  throw new TypeError('This code must be run in a browser environment.')
}

let maxRetries = 100

function init() {
  if (window.electron) {
    // Synchronously expose Electron managers before <script type="module"> evaluates platform/index.ts
    window.WindowManager = new ElectronWindowManager()
    window.ShortCutManager = new ShortCutManager()
    window.ClipboardManager = ClipboardManager
    window.UtilsManager = UtilsManager
    window.UpdaterManager = UpdaterManager
    console.log('%c Electron SDK initialization is complete', 'color: white; background-color: green;')
  }
  else {
    setTimeout(() => {
      maxRetries-- > 0 ? init() : console.warn('Electron SDK initialization failed: electron not found')
    }, 0)
  }
}

init()
