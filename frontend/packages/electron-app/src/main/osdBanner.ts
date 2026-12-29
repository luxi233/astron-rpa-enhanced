import { BrowserWindow, globalShortcut, screen } from 'electron'
import { getSkippedEngineRoutePort } from './config'
import logger from './log'

export interface OsdBannerPayload {
  visible?: boolean
  title?: string
  subtitle?: string
  level?: 'info' | 'running' | 'success' | 'warning' | 'error' | string
  progress_pct?: number | null
  takeover_session_id?: string
  execution_id?: string
  execution_state?: 'pending' | 'running' | 'paused' | 'succeeded' | 'failed' | 'stopped' | string
}

let osdWindow: BrowserWindow | null = null
let pollerTimer: NodeJS.Timeout | null = null
let activeApiPrefix = ''
const registeredBackendHotkeys = new Set<string>()

function getCandidateApiPrefixes(explicitPrefix?: string): string[] {
  const candidates: string[] = []
  if (explicitPrefix && explicitPrefix.trim()) {
    const clean = explicitPrefix.trim().replace(/\/+$/, '')
    candidates.push(clean.includes('/local-api/v1') ? clean : `${clean}/local-api/v1`)
  }
  if (activeApiPrefix)
    candidates.push(activeApiPrefix)
  let desktopPort = 13159
  try {
    desktopPort = getSkippedEngineRoutePort()
  }
  catch {}
  candidates.push(`http://127.0.0.1:${desktopPort}/scheduler/local-api/v1`)
  candidates.push('http://127.0.0.1:18080/local-api/v1')
  return Array.from(new Set(candidates))
}

async function fetchLocalApi(path: string, init?: RequestInit, explicitPrefix?: string): Promise<{ resp: Response, prefix: string } | null> {
  const rel = path.startsWith('/') ? path : `/${path}`
  for (const prefix of getCandidateApiPrefixes(explicitPrefix)) {
    try {
      const resp = await fetch(`${prefix}${rel}`, init)
      if (resp.ok) {
        activeApiPrefix = prefix
        return { resp, prefix }
      }
    }
    catch {}
  }
  return null
}

export function getActiveLocalApiPrefix(): string {
  return activeApiPrefix || getCandidateApiPrefixes()[0]
}

function buildOsdHtml(): string {
  return `<!doctype html>
<html>
<head>
<meta charset="utf-8" />
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; }
  html, body { background: transparent; overflow: hidden; user-select: none; }
  .pill {
    position: relative; overflow: hidden;
    display: flex; align-items: center; gap: 11px;
    background: rgba(24, 26, 32, 0.96);
    color: #f8fafc;
    border: 1px solid rgba(255, 255, 255, 0.12); border-radius: 12px;
    padding: 10px 14px; min-height: 58px; width: 100%;
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.44), inset 0 1px 0 rgba(255, 255, 255, 0.08);
    backdrop-filter: blur(12px);
    -webkit-app-region: drag;
  }
  .pill::before {
    content: ''; position: absolute; left: 0; right: 0; top: 0; height: 2px;
    background: linear-gradient(90deg, #e53935 0%, #f97316 55%, #16a34a 100%);
  }
  @keyframes pulse-ring {
    0% { box-shadow: 0 0 0 0 rgba(22, 163, 74, 0.65); }
    70% { box-shadow: 0 0 0 7px rgba(22, 163, 74, 0); }
    100% { box-shadow: 0 0 0 0 rgba(22, 163, 74, 0); }
  }
  .dot { width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0; background: #16a34a; }
  .dot.running { background: #22c55e; animation: pulse-ring 1.8s infinite; }
  .dot.success { background: #22c55e; box-shadow: 0 0 8px rgba(34, 197, 94, 0.55); }
  .dot.warning { background: #f59e0b; box-shadow: 0 0 8px rgba(245, 158, 11, 0.6); }
  .dot.error { background: #e53935; box-shadow: 0 0 8px rgba(229, 57, 53, 0.65); }
  .text { flex: 1; min-width: 0; }
  .title-row { display: flex; align-items: center; gap: 6px; }
  .title { font-size: 13px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; letter-spacing: -0.01em; }
  .timer { display: none; font-size: 10px; font-variant-numeric: tabular-nums; color: #cbd5e1; background: rgba(255,255,255,0.09); padding: 1px 6px; border-radius: 999px; flex-shrink: 0; }
  .sub { font-size: 11px; color: #9ca3af; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 2px; }
  .bar { height: 3px; background: rgba(255,255,255,0.12); border-radius: 999px; margin-top: 5px; overflow: hidden; display: none; }
  .bar-fill { height: 100%; background: linear-gradient(90deg, #e53935 0%, #f97316 100%); width: 0%; transition: width 0.25s ease; }
  .actions { display: flex; align-items: center; gap: 6px; flex-shrink: 0; -webkit-app-region: no-drag; }
  .btn {
    display: none; flex-shrink: 0; border: none; border-radius: 7px;
    background: #f59e0b; color: #111827; font-size: 11px; font-weight: 700;
    padding: 5px 10px; cursor: pointer; transition: transform 0.12s ease, opacity 0.15s ease, background 0.15s ease;
    -webkit-app-region: no-drag;
  }
  .btn:hover { opacity: 0.94; transform: translateY(-0.5px); }
  .btn:active { transform: translateY(0); }
  .btn-pause { background: rgba(255, 255, 255, 0.1); color: #f3f4f6; border: 1px solid rgba(255, 255, 255, 0.18); }
  .btn-pause:hover { background: rgba(255, 255, 255, 0.18); }
  .btn-resume-exec { background: #16a34a; color: #ffffff; }
  .btn-stop { background: #e53935; color: #ffffff; }
  .btn-stop:hover { background: #dc2626; }
</style>
</head>
<body>
  <div class="pill">
    <div id="dot" class="dot running"></div>
    <div class="text">
      <div class="title-row">
        <div id="title" class="title">AstronRPA 就绪</div>
        <span id="timer" class="timer">00:00</span>
      </div>
      <div id="sub" class="sub"></div>
      <div id="bar" class="bar"><div id="bar-fill" class="bar-fill"></div></div>
    </div>
    <div class="actions">
      <button id="exec-toggle-btn" class="btn btn-pause" title="暂停或恢复当前流程">⏸ 暂停</button>
      <button id="exec-stop-btn" class="btn btn-stop" title="终止当前流程">⏹ 停止</button>
      <button id="resume-btn" class="btn">接管完成·继续</button>
    </div>
  </div>
  <script>
    let __activeExecId = '';
    let __execStartAt = 0;
    let __timerHandle = null;
    function __renderTimer() {
      const el = document.getElementById('timer');
      if (!__activeExecId || !__execStartAt) { el.style.display = 'none'; return; }
      const sec = Math.max(0, Math.floor((Date.now() - __execStartAt) / 1000));
      const mm = String(Math.floor(sec / 60)).padStart(2, '0');
      const ss = String(sec % 60).padStart(2, '0');
      el.textContent = mm + ':' + ss;
      el.style.display = 'inline-block';
    }
    window.__astronUpdateOsd = function(data) {
      const dot = document.getElementById('dot');
      const title = document.getElementById('title');
      const sub = document.getElementById('sub');
      const bar = document.getElementById('bar');
      const fill = document.getElementById('bar-fill');
      const btn = document.getElementById('resume-btn');
      const toggleBtn = document.getElementById('exec-toggle-btn');
      const stopBtn = document.getElementById('exec-stop-btn');
      const apiPrefix = data.api_prefix || 'http://127.0.0.1:13159/scheduler/local-api/v1';

      if (data.execution_id) {
        if (__activeExecId !== data.execution_id) {
          __activeExecId = data.execution_id;
          __execStartAt = Date.now();
          if (__timerHandle) clearInterval(__timerHandle);
          __timerHandle = setInterval(__renderTimer, 1000);
        }
        __renderTimer();
      } else {
        __activeExecId = '';
        __execStartAt = 0;
        if (__timerHandle) { clearInterval(__timerHandle); __timerHandle = null; }
        __renderTimer();
      }

      dot.className = 'dot ' + (data.level || 'info');
      title.textContent = data.title || 'AstronRPA';
      sub.textContent = data.subtitle || '';
      if (typeof data.progress_pct === 'number' && !Number.isNaN(data.progress_pct)) {
        bar.style.display = 'block';
        fill.style.width = Math.max(0, Math.min(100, data.progress_pct)) + '%';
      } else {
        bar.style.display = 'none';
      }

      if (data.execution_id) {
        const isPaused = data.execution_state === 'paused';
        toggleBtn.style.display = 'inline-block';
        toggleBtn.className = isPaused ? 'btn btn-resume-exec' : 'btn btn-pause';
        toggleBtn.textContent = isPaused ? '▶ 继续' : '⏸ 暂停';
        toggleBtn.onclick = () => {
          toggleBtn.disabled = true;
          fetch(apiPrefix + '/executions/control', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ execution_id: data.execution_id, action: isPaused ? 'resume' : 'pause' })
          }).finally(() => { toggleBtn.disabled = false; });
        };

        stopBtn.style.display = 'inline-block';
        stopBtn.onclick = () => {
          stopBtn.disabled = true;
          fetch(apiPrefix + '/executions/control', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ execution_id: data.execution_id, action: 'stop' })
          }).finally(() => { stopBtn.disabled = false; });
        };
      } else {
        toggleBtn.style.display = 'none';
        stopBtn.style.display = 'none';
      }

      if (data.takeover_session_id) {
        btn.style.display = 'inline-block';
        btn.onclick = () => {
          fetch(apiPrefix + '/browser/takeover/resume', {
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
  const width = 520
  const height = 76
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

export function updateOsdBanner(payload: OsdBannerPayload, apiPrefix?: string): boolean {
  if (apiPrefix)
    activeApiPrefix = apiPrefix.replace(/\/+$/, '')
  if (payload.visible === false || (!payload.title && !payload.subtitle)) {
    hideOsdBanner()
    return true
  }
  const win = ensureOsdWindow()
  const interactive = Boolean(payload.takeover_session_id || payload.execution_id)
  win.setIgnoreMouseEvents(!interactive, { forward: true })
  const data = {
    title: String(payload.title || 'AstronRPA'),
    subtitle: String(payload.subtitle || ''),
    level: String(payload.level || 'info'),
    progress_pct: typeof payload.progress_pct === 'number' ? payload.progress_pct : null,
    takeover_session_id: String(payload.takeover_session_id || ''),
    execution_id: String(payload.execution_id || ''),
    execution_state: String(payload.execution_state || ''),
    api_prefix: getActiveLocalApiPrefix(),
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

export async function syncGlobalHotkeysFromBackend(apiPrefix?: string): Promise<{ synced: number, failed: string[] }> {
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
    const hit = await fetchLocalApi('/triggers/hotkeys/list', undefined, apiPrefix)
    if (!hit)
      return { synced: 0, failed: ['backend_unavailable'] }
    const resolvedPrefix = hit.prefix
    const body = await hit.resp.json() as { hotkeys?: Array<{ hotkey?: string, enabled?: boolean }> }
    for (const item of body.hotkeys || []) {
      if (item.enabled === false)
        continue
      const accel = String(item.hotkey || '').trim()
      if (!accel)
        continue
      try {
        const ok = globalShortcut.register(accel, () => {
          logger.info(`OS GlobalHotkey triggered: ${accel}`)
          fetch(`${resolvedPrefix}/triggers/hotkeys/trigger`, {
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

export function startOsdBannerPoller(apiPrefix?: string, intervalMs: number = 1500): void {
  if (apiPrefix)
    activeApiPrefix = apiPrefix.replace(/\/+$/, '')
  if (pollerTimer)
    return
  pollerTimer = setInterval(async () => {
    try {
      const [bannerHit, takeoverHit, runningHit] = await Promise.all([
        fetchLocalApi('/runtime/status-banner', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'get' }),
        }),
        fetchLocalApi('/browser/takeover/list'),
        fetchLocalApi('/executions/running', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: '{}',
        }),
      ])
      let activeTakeoverId = ''
      if (takeoverHit) {
        const tkBody = await takeoverHit.resp.json() as { sessions?: Array<{ session_id?: string, status?: string }> }
        const human = (tkBody.sessions || []).find(s => s.status === 'human_control')
        if (human?.session_id)
          activeTakeoverId = human.session_id
      }
      let activeExec: { execution_id?: string, flow_id?: string, state?: string, current_step?: string, current_atomic?: string, terminal?: boolean } | undefined
      if (runningHit) {
        const runBody = await runningHit.resp.json() as { executions?: Array<any> }
        activeExec = (runBody.executions || []).find(e => e && !e.terminal && ['running', 'paused', 'pending'].includes(e.state))
      }
      const b: OsdBannerPayload = bannerHit ? await bannerHit.resp.json() as OsdBannerPayload : {}
      const resolvedPrefix = bannerHit?.prefix || runningHit?.prefix || takeoverHit?.prefix
      if (b.visible || activeTakeoverId || activeExec) {
        const defaultTitle = activeExec
          ? (activeExec.state === 'paused' ? `已暂停：${activeExec.flow_id || activeExec.execution_id}` : `运行中：${activeExec.flow_id || activeExec.execution_id}`)
          : 'AstronRPA'
        const defaultSub = activeExec
          ? (activeExec.current_step || activeExec.current_atomic ? `当前步骤：${activeExec.current_step || activeExec.current_atomic}` : `执行 ID: ${activeExec.execution_id}`)
          : ''
        const resolvedLevel = activeTakeoverId || activeExec?.state === 'paused'
          ? 'warning'
          : (b.level || (activeExec ? 'running' : 'info'))
        updateOsdBanner({
          ...b,
          visible: true,
          title: b.title || defaultTitle,
          subtitle: b.subtitle || defaultSub,
          level: resolvedLevel,
          takeover_session_id: activeTakeoverId || undefined,
          execution_id: activeExec?.execution_id || undefined,
          execution_state: activeExec?.state || undefined,
        }, resolvedPrefix)
      }
      else {
        hideOsdBanner()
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
