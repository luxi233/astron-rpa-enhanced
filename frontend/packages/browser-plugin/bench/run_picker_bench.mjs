#!/usr/bin/env node
/**
 * Real-Chromium E2E Picker Benchmark & DOM Mutation Fuzzing Runner (Zero npm dependencies).
 *
 * Compiles astron-rpa's actual browser-plugin TypeScript modules in-memory, injects them into
 * a real headless Chromium instance via CDP WebSocket, and benchmarks:
 *   1. Astron-RPA Upgraded Picker (Phases 1-6: Scoring + Relaxed + Anchor + Fuzzy + ARIA + Shadow DOM)
 *   2. Naive Legacy Selector (raw id / first class / positional XPath — pre-upgrade baseline)
 *   3. Playwright-style Semantic Locator (data-testid / role+name / label)
 * across 4 real-world DOM mutation scenarios + Actionability Guard verification.
 *
 * Usage:
 *   node frontend/packages/browser-plugin/bench/run_picker_bench.mjs
 */

import { spawn } from 'node:child_process'
import fs from 'node:fs'
import { stripTypeScriptTypes } from 'node:module'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const SRC_DIR = path.resolve(__dirname, '../src')
const TORTURE_HTML = path.resolve(__dirname, 'torture-test.html')

function findChromeBinary() {
  const candidates = [
    process.env.CHROME_PATH,
    '/usr/bin/chromium',
    '/usr/bin/google-chrome',
    '/usr/bin/chromium-browser',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  ].filter(Boolean)
  for (const p of candidates) {
    if (fs.existsSync(p))
      return p
  }
  throw new Error('No Chromium/Chrome binary found. Set CHROME_PATH env var.')
}

/**
 * Strips TypeScript syntax and module import/export wrappers so our actual browser-plugin
 * source files run natively inside Chromium as a single IIFE exposing window.__AstronPicker.
 */
function buildBrowserPluginBundle() {
  const files = [
    'common/constant.ts',
    'common/utils.ts',
    'content/selectorScoring.ts',
    'content/ariaRoleLocator.ts',
    'content/anchorLocator.ts',
    'content/fuzzyLocator.ts',
    'content/actionabilityGuard.ts',
    'content/element.ts',
  ]

  const parts = [
    'window.currentFrameInfo = window.currentFrameInfo || { iframeTransform: { scaleX: 1, scaleY: 1 } };',
    'function highLight() {} function highLightRects() {}',
  ]

  for (const rel of files) {
    const full = path.join(SRC_DIR, rel)
    let raw = fs.readFileSync(full, 'utf8')
    // Convert TS string/number enums to plain JS objects before stripTypeScriptTypes
    raw = raw.replace(/(?:export\s+)?enum\s+(\w+)\s*\{([\s\S]*?)\}/g, (_, name, body) => {
      const entries = body.split(',').map(line => line.trim()).filter(Boolean).map((line, idx) => {
        const eq = line.indexOf('=')
        if (eq !== -1) {
          return `${line.slice(0, eq).trim()}: ${line.slice(eq + 1).trim()}`
        }
        return `${line}: ${idx}`
      })
      return `const ${name} = { ${entries.join(', ')} };`
    })
    let code = stripTypeScriptTypes(raw)
    // Strip ES imports & exports (all symbols share the IIFE scope in dependency order)
    code = code.replace(/^import\s+[\s\S]*?from\s+['"][^'"]+['"];?\s*$/gm, '')
    code = code.replace(/^export\s+default\s+/gm, '')
    code = code.replace(/^export\s+(?=(?:async\s+)?(?:function|const|let|var|class)\b)/gm, '')
    parts.push(`// === ${rel} ===\n${code}`)
  }

  parts.push(`
    window.__AstronPicker = {
      getElementDirectory,
      getXpath,
      getNthCssSelector,
      getElementByElementInfo,
      captureAnchorInfo,
      findElementByAnchor,
      fuzzyFindElement,
      ensureActionable,
      deepElementFromPoint,
      computeImplicitRole,
      computeAccessibleName,
      findByRoleAndName,
      Utils,
    };
  `)

  return `(function(){\n${parts.join('\n')}\n})();`
}

async function launchChromium(chromeBin) {
  const proc = spawn(chromeBin, [
    '--headless=new',
    '--no-sandbox',
    '--disable-gpu',
    '--disable-dev-shm-usage',
    '--remote-debugging-port=0',
    '--window-size=1280,800',
    'about:blank',
  ], { stdio: ['ignore', 'pipe', 'pipe'] })

  const wsUrl = await new Promise((resolve, reject) => {
    let stderr = ''
    const timer = setTimeout(() => reject(new Error(`Timed out waiting for Chromium CDP: ${stderr}`)), 15000)
    proc.stderr.on('data', (chunk) => {
      stderr += chunk.toString()
      const m = stderr.match(/DevTools listening on (ws:\/\/[^\s]+)/)
      if (m) {
        clearTimeout(timer)
        resolve(m[1])
      }
    })
    proc.on('exit', (code) => {
      clearTimeout(timer)
      reject(new Error(`Chromium exited early (${code}): ${stderr}`))
    })
  })

  // Discover page target via HTTP /json/list
  const httpBase = wsUrl.replace(/^ws:\/\//, 'http://').replace(/\/devtools\/.*$/, '')
  const pages = await (await fetch(`${httpBase}/json/list`)).json()
  const pageTarget = pages.find(t => t.type === 'page')
  if (!pageTarget?.webSocketDebuggerUrl)
    throw new Error('No page target found in Chromium')

  return { proc, pageWsUrl: pageTarget.webSocketDebuggerUrl }
}

class CDPClient {
  constructor(wsUrl) {
    this.wsUrl = wsUrl
    this.nextId = 1
    this.pending = new Map()
  }

  async connect() {
    this.ws = new WebSocket(this.wsUrl)
    await new Promise((resolve, reject) => {
      this.ws.addEventListener('open', resolve, { once: true })
      this.ws.addEventListener('error', reject, { once: true })
    })
    this.ws.addEventListener('message', (ev) => {
      const msg = JSON.parse(ev.data)
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id)
        this.pending.delete(msg.id)
        if (msg.error)
          reject(new Error(msg.error.message))
        else resolve(msg.result)
      }
    })
  }

  send(method, params = {}) {
    const id = this.nextId++
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject })
      this.ws.send(JSON.stringify({ id, method, params }))
    })
  }

  async eval(expression) {
    const res = await this.send('Runtime.evaluate', {
      expression,
      awaitPromise: true,
      returnByValue: true,
    })
    if (res.exceptionDetails) {
      const desc = res.exceptionDetails.exception?.description || res.exceptionDetails.text
      throw new Error(`Browser eval error: ${desc}`)
    }
    return res.result?.value
  }

  close() {
    try { this.ws?.close() }
    catch {}
  }
}

async function runScenario(cdp, bundleJs, scenarioName, mutations) {
  const fileUrl = `file://${TORTURE_HTML}`
  await cdp.send('Page.navigate', { url: fileUrl })
  await new Promise(r => setTimeout(r, 350))
  await cdp.eval(bundleJs)

  const report = await cdp.eval(`(async () => {
    const P = window.__AstronPicker;
    const ids = ['A1', 'A2', 'A3', 'B1', 'B2', 'B3', 'B4', 'C1', 'C2', 'D1', 'E1', 'F1', 'G1', 'H1', 'I1', 'J1', 'K1'];

    function findBenchTarget(bid) {
      if (bid === 'D1') return window.__shadowTarget;
      if (bid === 'I1') return window.__iframeDoc ? window.__iframeDoc.querySelector('[data-bench-id="I1"]') : null;
      return document.querySelector('[data-bench-id="' + bid + '"]');
    }

    // Naive legacy baseline: raw id or absolute positional XPath
    function captureNaive(el, isShadow, isIframe) {
      if (isShadow || isIframe) return { mode: 'css', val: '#' + el.id };
      if (el.id) return { mode: 'xpath', val: '//*[@id="' + el.id + '"]' };
      return { mode: 'xpath', val: P.getXpath(el, true) };
    }
    function replayNaive(spec) {
      try {
        if (spec.mode === 'css') return Array.from(document.querySelectorAll(spec.val));
        const r = document.evaluate(spec.val, document, null, XPathResult.ANY_TYPE, null);
        const out = []; let n = r.iterateNext();
        while (n) { out.push(n); n = r.iterateNext(); }
        return out;
      } catch { return []; }
    }

    // Playwright-style semantic baseline: data-testid > role+accName
    function capturePlaywrightStyle(el) {
      const tid = el.getAttribute('data-testid');
      if (tid) return { mode: 'testid', val: tid };
      const role = P.computeImplicitRole(el);
      const name = P.computeAccessibleName(el);
      return { mode: 'role', role, name };
    }
    function replayPlaywrightStyle(spec, rootDoc) {
      const r = rootDoc || document;
      if (spec.mode === 'testid') {
        return Array.from(r.querySelectorAll('[data-testid="' + spec.val + '"]'));
      }
      if (spec.role && spec.name) {
        return P.findByRoleAndName(spec.role, spec.name, r) || [];
      }
      return [];
    }

    // 1. Capture all targets BEFORE mutation
    const captured = {};
    for (const bid of ids) {
      const el = findBenchTarget(bid);
      const isShadow = bid === 'D1';
      const isIframe = bid === 'I1';
      const pathDirs = (isShadow || isIframe) ? [{ tag: el.tagName.toLowerCase(), checked: true, attrs: [
        ...(el.getAttribute('data-testid') ? [{ name: 'data-testid', value: el.getAttribute('data-testid'), checked: true, type: 0 }] : []),
        ...(el.getAttribute('aria-label') ? [{ name: 'aria-label', value: el.getAttribute('aria-label'), checked: true, type: 0 }] : []),
        { name: 'text', value: el.textContent || '', checked: true, type: 1 },
      ]}] : P.getElementDirectory(el, true);
      const xpath = (isShadow || isIframe) ? '' : P.Utils.generateXPath(pathDirs);
      const cssSelector = isShadow ? 'x-toolbar>$shadow$>x-action-card>$shadow$>#' + el.id : (isIframe ? '#' + el.id : P.getNthCssSelector(el));
      const anchor = (isShadow || isIframe) ? null : P.captureAnchorInfo(el);
      const rect = el.getBoundingClientRect().toJSON();
      captured[bid] = {
        astron: {
          xpath,
          cssSelector,
          pathDirs,
          shadowRoot: isShadow,
          isIframe,
          checkType: 'visualization',
          matchTypes: [],
          anchor,
          tag: el.tagName.toLowerCase(),
          text: (el.textContent || '').trim(),
          rect,
        },
        naive: captureNaive(el, isShadow, isIframe),
        pw: capturePlaywrightStyle(el),
      };
    }

    // 2. Apply DOM mutations (including inside nested iframe)
    const muts = ${JSON.stringify(mutations)};
    for (const m of muts) {
      window.__mutateDOM(m);
      if (m === 'refresh_hashes' && window.__iframeTarget) {
        window.__iframeTarget.id = 'el-id-ifr-' + Math.floor(Math.random() * 90000 + 10000);
        window.__iframeTarget.className = 'css-ifr-' + Math.random().toString(16).slice(2, 8);
      }
    }

    // 3. Replay and score
    const results = [];
    for (const bid of ids) {
      const expected = findBenchTarget(bid);
      const isIframe = bid === 'I1';
      const aFound = isIframe
        ? (P.fuzzyFindElement(captured[bid].astron, window.__iframeDoc) || [])
        : (P.getElementByElementInfo(captured[bid].astron) || []);
      const nFound = replayNaive(captured[bid].naive) || [];
      const pFound = replayPlaywrightStyle(captured[bid].pw, isIframe ? window.__iframeDoc : document) || [];

      const aOk = aFound.length === 1 && aFound[0] === expected;
      const nOk = nFound.length === 1 && nFound[0] === expected;
      const pOk = pFound.length === 1 && pFound[0] === expected;

      results.push({
        bid,
        astron: aOk,
        naive: nOk,
        pw: pOk,
        aCount: aFound.length,
        anchor: captured[bid].astron.anchor ? captured[bid].astron.anchor.relation + ':' + captured[bid].astron.anchor.text : '-',
      });
    }

    // 4. Test Actionability Guard on off-screen target F1
    window.scrollTo(0, 0);
    const f1 = findBenchTarget('F1');
    const beforeTop = Math.round(f1.getBoundingClientRect().top);
    const actionable = await P.ensureActionable(f1, 600);
    const afterTop = Math.round(f1.getBoundingClientRect().top);

    // 5. Test Sticky-Header Occlusion on A1 (scroll A1 directly behind sticky #bench-toolbar)
    const a1 = findBenchTarget('A1');
    const a1AbsTop = a1.getBoundingClientRect().top + window.scrollY;
    window.scrollTo(0, Math.max(0, a1AbsTop - 10));
    await new Promise(r => setTimeout(r, 80));
    const occRect = a1.getBoundingClientRect();
    const hitBefore = document.elementFromPoint(occRect.left + occRect.width / 2, occRect.top + occRect.height / 2);
    const occludedBefore = !!hitBefore && hitBefore !== a1 && !a1.contains(hitBefore);
    const actionableAfter = await P.ensureActionable(a1, 600);

    return {
      scenario: ${JSON.stringify(scenarioName)},
      results,
      actionability: { beforeTop, afterTop, actionable, scrolledIntoView: afterTop >= 0 && afterTop <= window.innerHeight },
      stickyOcclusion: { occludedBefore, actionableAfter },
    };
  })()`)

  return report
}

async function main() {
  const chromeBin = findChromeBinary()
  const bundleJs = buildBrowserPluginBundle()
  const { proc, pageWsUrl } = await launchChromium(chromeBin)
  const cdp = new CDPClient(pageWsUrl)

  try {
    await cdp.connect()
    await cdp.send('Page.enable')
    await cdp.send('Runtime.enable')

    const scenarios = [
      ['Baseline (No Mutation)', []],
      ['M1: Refresh Dynamic IDs & CSS-in-JS Hashes', ['refresh_hashes']],
      ['M2: Sibling Noise Injection (Index Shift)', ['sibling_noise']],
      ['M3: Extra Wrapper Divs + Hash Refresh', ['refresh_hashes', 'wrap_divs']],
      ['M4: Combined Chaos (Hashes + Noise + Wrappers + Tag Refactor)', ['refresh_hashes', 'sibling_noise', 'wrap_divs', 'refactor_tag']],
    ]

    let totalA = 0; let totalN = 0; let totalP = 0; let totalCases = 0
    const failures = []

    for (const [name, muts] of scenarios) {
      const rep = await runScenario(cdp, bundleJs, name, muts)
      const aPass = rep.results.filter(r => r.astron).length
      const nPass = rep.results.filter(r => r.naive).length
      const pPass = rep.results.filter(r => r.pw).length
      const count = rep.results.length
      totalA += aPass; totalN += nPass; totalP += pPass; totalCases += count

      console.log(`\n[${name}]`)
      console.log(`  Astron-RPA (Upgraded): ${aPass}/${count} | Playwright-Style: ${pPass}/${count} | Legacy Naive: ${nPass}/${count}`)
      console.log(`  Actionability Guard (F1 off-screen): beforeTop=${rep.actionability.beforeTop}px -> afterTop=${rep.actionability.afterTop}px, actionable=${rep.actionability.actionable}`)
      console.log(`  Sticky-Header Guard (A1 occluded)  : occludedBefore=${rep.stickyOcclusion.occludedBefore} -> actionableAfter=${rep.stickyOcclusion.actionableAfter}`)

      for (const r of rep.results) {
        if (!r.astron) {
          failures.push({ scenario: name, ...r })
          console.log(`    [MISS] ${r.bid} (astronCount=${r.aCount}, anchor=${r.anchor}, pw=${r.pw}, naive=${r.naive})`)
        }
      }
    }

    console.log('\n=== OVERALL REAL-CHROMIUM BENCHMARK SUMMARY ===')
    console.log(`Astron-RPA (Upgraded): ${totalA}/${totalCases} (${((totalA / totalCases) * 100).toFixed(1)}%)`)
    console.log(`Playwright-Style Ref : ${totalP}/${totalCases} (${((totalP / totalCases) * 100).toFixed(1)}%)`)
    console.log(`Legacy Naive Baseline: ${totalN}/${totalCases} (${((totalN / totalCases) * 100).toFixed(1)}%)`)
    console.log(`Total Astron Misses  : ${failures.length}`)
  }
  finally {
    cdp.close()
    proc.kill('SIGTERM')
  }
}

main().catch((err) => {
  console.error(err)
  process.exit(1)
})
