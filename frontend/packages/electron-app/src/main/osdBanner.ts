import { BrowserWindow, globalShortcut, screen } from 'electron'
import logger from './log'

export interface OsdBannerPayload {
  visible?: boolean
  title?: string
  subtitle?: string
  level?: 'info' | 'running' | 'success' | 'warning' | 'error' | string
  progress_pct?: number | null
  takeover_session_id?: string
}

let osdWindow: BrowserWindow | null = null
let pollerTimer: NodeJS.Timeout | null = null
let activeBackendBase = 'http://127.0.0.1:18080'
const registeredBackendHotkeys = new Set<string>()

function buildOsdHtml(): string {
  return `<!doctype html>
<html>
<head>
<meta charset="utf-8" />
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; }
  html, body { background: transparent; overflow: hidden; user-select: none; }
  .pill {
    display: flex; align-items: center; gap: 10px;
    background: rgba(15, 23, 42, 0.92); color: #f8fafc;
    border: 1px solid rgba(148, 163, 184, 0.35); border-radius: 12px;
    padding: 10px 16px; min-height: 54px; width: 100%;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
    backdrop-filter: blur(8px);
  }
  .dot { width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0; background: #38bdf8; }
  .dot.running { background: #38bdf8; box-shadow: 0 0 8px #38bdf8; }
  .dot.success { background: #22c55e; }
  .dot.warning { background: #f59e0b; box-shadow: 0 0 8px #f59e0b; }
  .dot.error { background: #ef4444; box-shadow: 0 0 8px #ef4444; }
  .text { flex: 1; min-width: 0; }
  .title { font-size: 13px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .sub { font-size: 11px; color: #cbd5e1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 2px; }
  .bar { height: 3px; background: rgba(255,255,255,0.14); border-radius: 2px; margin-top: 5px; overflow: hidden; display: none; }
  .bar-fill { height: 100%; background: #38bdf8; width: 0%; transition: width 0.2s ease; }
  .btn {
    display: none; flex-shrink: 0; border: none; border-radius: 7px;
    background: #f59e0b; color: #0f172a; font-size: 11px; font-weight: 700;
    padding: 6px 10px; cursor: pointer;
  }
  .btn:hover { background: #fbbf24; }
</style>
</head>
<body>
  <div class="pill">
    <div id="dot" class="dot running"></div>
    <div class="text">
      <div id="title" class="title">AstronRPA 就绪</div>
      <div id="sub" class="sub"></div>
      <div id="bar" class="bar"><div id="bar-fill" class="bar-fill"></div></div>
    </div>
    <button id="resume-btn" class="btn">恢复执行</button>
  </div>
  <script>
    window.__astronUpdateOsd = function(data) {
      const dot = document.getElementById('dot');
      const title = document.getElementById('title');
      const sub = document.getElementById('sub');
      const bar = document.getElementById('bar');
      const fill = document.getElementById('bar-fill');
      const btn = document.getElementById('resume-btn');
      dot.className = 'dot ' + (data.level || 'info');
      title.textContent = data.title || 'AstronRPA';
      sub.textContent = data.subtitle || '';
      if (typeof data.progress_pct === 'number' && !Number.isNaN(data.progress_pct)) {
        bar.style.display = 'block';
        fill.style.width = Math.max(0, Math.min(100, data.progress_pct)) + '%';
      } else {
        bar.style.display = 'none';
      }
      if (data.takeover_session_id) {
        btn.style.display = 'inline-block';
        btn.onclick = () => {
          fetch((data.api_base || 'http://127.0.0.1:18080') + '/local-api/v1/browser/takeover/resume', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session_id: data.takeover_session_id, note: 'resumed_from_osd' })
          }).catch(() => {});
        };
      } else {
        btn.style.display = 'none';
      }
    };
  </script>
</body>
</html>`
}

function ensureOsdWindow(): BrowserWindow {
  if (osdWindow && !osdWindow.isDestroyed())
    return osdWindow

  const workArea = screen.getPrimaryDisplay().workArea
  const width = 460
  const height = 74
  const x = Math.round(workArea.x + (workArea.width - width) / 2)
  const y = Math.round(workArea.y + workArea.height - height - 24)

  osdWindow = new BrowserWindow({
    width,
    height,
    x,
    y,
    frame: false,
    transparent: true,
    alwaysOnTop: true,
    skipTaskbar: true,
    resizable: false,
    movable: true,
    focusable: false,
    show: false,
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true,
    },
  })
  osdWindow.setAlwaysOnTop(true, 'floating')
  osdWindow.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true })
  const htmlDataUrl = `data:text/html;charset=utf-8,${encodeURIComponent(buildOsdHtml())}`
  osdWindow.loadURL(htmlDataUrl).catch((err) => {
    logger.warn('Failed to load OSD banner window HTML:', err)
  })
  osdWindow.on('closed', () => {
    osdWindow = null
  })
  return osdWindow
}

export function updateOsdBanner(payload: OsdBannerPayload, apiBase: string = activeBackendBase): boolean {
  activeBackendBase = apiBase || activeBackendBase
  if (payload.visible === false || (!payload.title && !payload.subtitle)) {
    hideOsdBanner()
    return true
  }
  const win = ensureOsdWindow()
  const interactive = Boolean(payload.takeover_session_id)
  win.setIgnoreMouseEvents(!interactive, { forward: true })
  const data = {
    title: String(payload.title || 'AstronRPA'),
    subtitle: String(payload.subtitle || ''),
    level: String(payload.level || 'info'),
    progress_pct: typeof payload.progress_pct === 'number' ? payload.progress_pct : null,
    takeover_session_id: String(payload.takeover_session_id || ''),
    api_base: activeBackendBase,
  }
  const script = `window.__astronUpdateOsd && window.__astronUpdateOsd(${JSON.stringify(data)});`
  win.webContents.executeJavaScript(script).catch(() => {})
  if (!win.isVisible())
    win.showInactive()
  return true
}

export function hideOsdBanner(): void {
  if (osdWindow && !osdWindow.isDestroyed() && osdWindow.isVisible())
    osdWindow.hide()
}

export function destroyOsdBanner(): void {
  stopOsdBannerPoller()
  if (osdWindow && !osdWindow.isDestroyed()) {
    osdWindow.destroy()
    osdWindow = null
  }
}

export async function syncGlobalHotkeysFromBackend(apiBase: string = activeBackendBase): Promise<{ synced: number, failed: string[] }> {
  activeBackendBase = apiBase || activeBackendBase
  const failed: string[] = []
  let synced = 0
  for (const prev of registeredBackendHotkeys) {
    try {
      globalShortcut.unregister(prev)
    }
    catch {}
  }
  registeredBackendHotkeys.clear()

  try {
    const resp = await fetch(`${activeBackendBase}/local-api/v1/triggers/hotkeys/list`)
    if (!resp.ok)
      return { synced: 0, failed: ['backend_unavailable'] }
    const body = await resp.json() as { hotkeys?: Array<{ hotkey?: string, enabled?: boolean }> }
    for (const item of body.hotkeys || []) {
      if (item.enabled === false)
        continue
      const accel = String(item.hotkey || '').trim()
      if (!accel)
        continue
      try {
        const ok = globalShortcut.register(accel, () => {
          logger.info(`OS GlobalHotkey triggered: ${accel}`)
          fetch(`${activeBackendBase}/local-api/v1/triggers/hotkeys/trigger`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ hotkey: accel }),
          }).catch((err) => logger.warn('Failed to trigger backend hotkey flow:', err))
        })
        if (ok) {
          registeredBackendHotkeys.add(accel)
          synced += 1
        }
        else {
          failed.push(accel)
        }
      }
      catch {
        failed.push(accel)
      }
    }
  }
  catch {
    return { synced: 0, failed: ['fetch_error'] }
  }
  return { synced, failed }
}

export function startOsdBannerPoller(apiBase: string = 'http://127.0.0.1:18080', intervalMs: number = 1500): void {
  activeBackendBase = apiBase
  if (pollerTimer)
    return
  pollerTimer = setInterval(async () => {
    try {
      const [bannerRes, takeoverRes] = await Promise.all([
        fetch(`${activeBackendBase}/local-api/v1/runtime/status-banner`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'get' }),
        }),
        fetch(`${activeBackendBase}/local-api/v1/browser/takeover/list`),
      ])
      let activeTakeoverId = ''
      if (takeoverRes.ok) {
        const tkBody = await takeoverRes.json() as { sessions?: Array<{ session_id?: string, status?: string }> }
        const human = (tkBody.sessions || []).find(s => s.status === 'human_control')
        if (human?.session_id)
          activeTakeoverId = human.session_id
      }
      if (bannerRes.ok) {
        const b = await bannerRes.json() as OsdBannerPayload
        if (b.visible || activeTakeoverId) {
          updateOsdBanner({
            ...b,
            visible: true,
            takeover_session_id: activeTakeoverId || undefined,
          }, activeBackendBase)
        }
        else {
          hideOsdBanner()
        }
      }
    }
    catch {
      // Backend may not be listening yet; keep silent
    }
  }, Math.max(500, intervalMs))
}

export function stopOsdBannerPoller(): void {
  if (pollerTimer) {
    clearInterval(pollerTimer)
    pollerTimer = null
  }
}
