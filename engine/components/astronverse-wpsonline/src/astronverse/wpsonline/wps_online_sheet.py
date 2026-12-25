"""Web-mode WPS Online Spreadsheet (KDocs) automation (zero enterprise API required).

Design highlights:
1. **Web Mode (Yingdao-style Object Lifecycle, Zero Enterprise Qualification)**:
   - Core flow: ``Browser Web Object / CDP Session`` -> ``web_init_sheet`` (WPS 表格初始化)
     -> ``wps_sheet_obj`` (已初始化的 WPS 网页对象) -> cell/range/row/column read & write
     and Sheet tab management.
   - Supports **both** standard ``astronverse-browser`` ``Browser`` objects (via extension
     ``runJS``) and ``ControlledBrowser`` CDP ``session_id`` strings.
   - Injects a page-level bridge (``window.__ASTRON_WPS_BRIDGE__``) tagged with a unique
     ``bridge_token``. If the webpage is refreshed/reloaded, subsequent commands detect
     the lost connection and raise an explicit re-initialization prompt (or auto-reinit
     when ``auto_reinit=True``).
   - Dual-engine inside the page: prefers WPS internal JS API (``Application`` / ``WPS``)
     when available, and falls back seamlessly to Name Box + TSV Clipboard/DataTransfer
     to bypass Canvas cell-DOM limitations.
2. **AirScript Mode (Personal Free Account)**: Calls KDocs AirScript Webhooks
   with ``AirScript-Token`` + ``Context.argv`` without opening a browser or
   stealing keyboard/mouse focus.
3. **OpenAPI Mode (Enterprise)**: Standard WPS Open Platform REST range read/write.
"""

from __future__ import annotations

import csv
import io
import json
import re
import time
import uuid
from enum import StrEnum
from typing import Any

import requests
from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg

_ROW_COL_TYPE_OPTIONS = [
    AtomicOption(label="行 (row)", value="row"),
    AtomicOption(label="列 (col)", value="col"),
]

_CLEAR_MODE_OPTIONS = [
    AtomicOption(label="仅清空内容 (contents)", value="contents"),
    AtomicOption(label="清空内容与格式 (all)", value="all"),
    AtomicOption(label="仅清空格式 (formats)", value="formats"),
]

_VALUE_TYPE_OPTIONS = [
    AtomicOption(label="原始值 (Value2)", value="value"),
    AtomicOption(label="显示文本 (Text)", value="text"),
]

_WAIT_UNTIL_OPTIONS = [
    AtomicOption(label="页面加载完成 (load)", value="load"),
    AtomicOption(label="DOM 就绪 (domcontentloaded)", value="domcontentloaded"),
    AtomicOption(label="网络空闲 (networkidle)", value="networkidle"),
]

from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

WPS_OPENAPI_BASE = "https://" + "openapi.wps.cn"
DEFAULT_NAME_BOX_SELECTOR = (
    '.name-box input.edit-box, #name-box, input[data-testid="name-box"], '
    '.et-name-box input, .formula-bar-name-box input'
)
DEFAULT_SHEET_TAB_SELECTOR = (
    '.et-status-sheet-item .sheet-name, .et-status-sheet-item, '
    '.sheet-tab-item, [data-testid="sheet-tab"], .et-sheet-tab'
)
DEFAULT_ADD_SHEET_SELECTOR = (
    '.sheets-add-btn-wrapper, .guide-app-panel-add-btn, '
    '.sheet-add-btn, [data-testid="add-sheet-btn"], .et-add-sheet'
)

_DISCONNECT_ERR = (
    "WPS 在线表格交互连接已断开（网页可能已刷新、跳转或尚未初始化），"
    "请重新执行「WPS 表格初始化」指令后再继续操作。"
)


class WpsOnlineMode(StrEnum):
    WEB = "web"
    AIRSCRIPT = "airscript"
    OPENAPI = "openapi"


def rows_to_tsv(values: list[list[Any]]) -> str:
    """Serialize a 2D table into clipboard-ready TSV text."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter="\t", lineterminator="\n")
    for row in values:
        writer.writerow(["" if cell is None else str(cell) for cell in row])
    return buf.getvalue().rstrip("\n")


def tsv_to_rows(tsv_text: str) -> list[list[str]]:
    """Parse clipboard TSV text returned by a web spreadsheet into a 2D list."""
    if not tsv_text:
        return []
    reader = csv.reader(io.StringIO(tsv_text), delimiter="\t")
    return [list(row) for row in reader]


def _col_to_index(col: str | int) -> int:
    """Convert 1-based column index or Excel column letters ('A' -> 1, 'AA' -> 27)."""
    if isinstance(col, int):
        return max(1, col)
    s = str(col).strip().upper()
    if s.isdigit():
        return max(1, int(s))
    idx = 0
    for ch in s:
        if "A" <= ch <= "Z":
            idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(1, idx)


def _index_to_col(idx: int) -> str:
    """Convert 1-based column index to Excel column letters (1 -> 'A', 27 -> 'AA')."""
    n = max(1, int(idx))
    out: list[str] = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out.append(chr(ord("A") + rem))
    return "".join(reversed(out))


def _normalize_cell_ref(cell: str) -> str:
    ref = str(cell or "").strip().upper()
    if not re.match(r"^[A-Z]+[0-9]+$", ref):
        raise ValueError(f"无效的单元格地址 '{cell}'，请使用如 A1、B5 格式。")
    return ref


def _check_json_response(resp: requests.Response, provider: str) -> dict[str, Any]:
    resp.raise_for_status()
    payload = resp.json()
    code = payload.get("code", payload.get("result", 0))
    if isinstance(code, int) and code != 0:
        msg = payload.get("msg") or payload.get("message") or payload.get("error") or "API error"
        raise RuntimeError(f"{provider} error (code={code}): {msg}")
    return payload


# ------------------------------------------------------------------
# Unified Web Bridge Execution (Browser Extension + CDP Dual Support)
# ------------------------------------------------------------------

def _is_wps_sheet_obj(obj: Any) -> bool:
    return isinstance(obj, dict) and obj.get("__type__") == "wps_web_sheet"


def _is_browser_ext_obj(obj: Any) -> bool:
    return obj is not None and hasattr(obj, "send_browser_extension") and hasattr(obj, "browser_type")


def _unwrap_ext_resp(resp: Any) -> Any:
    if isinstance(resp, dict) and "data" in resp and len(resp) <= 3 and "ok" not in resp:
        return resp["data"]
    return resp


def _eval_js_raw(target: Any, body_js: str, arg: Any = None, timeout_sec: float = 20.0) -> Any:
    """Execute an async JS function ``async (arg) => { ... }`` in the page's Main World.

    - For CDP sessions: Playwright ``page.evaluate`` runs directly in Main World and natively awaits Promises.
    - For standard browser extension ``Browser`` objects: ``runJS`` executes synchronously inside
      the extension's Isolated World (``Debugger.evaluate`` wraps code in ``(function() { ... })()``
      without ``awaitPromise: true``). We therefore bridge into the page's **Main World** via an
      injected ``<script>`` tag so ``window.WPSOpenApi.Application`` is directly reachable, and
      synchronously poll a dedicated ``data-astron-wps-r-*`` attribute on ``document.documentElement``
      until the async Promise resolves.
    """
    arg_json = json.dumps(arg, ensure_ascii=False)
    if _is_wps_sheet_obj(target):
        if target.get("mode") == "browser_ext":
            target = target.get("browser_obj")
        else:
            target = target.get("session_id")

    if _is_browser_ext_obj(target):
        btype = getattr(target.browser_type, "value", target.browser_type)
        call_id = uuid.uuid4().hex[:12]
        start_attr = f"data-astron-wps-s-{call_id}"
        res_attr = f"data-astron-wps-r-{call_id}"

        main_world_code = (
            "(() => {\n"
            "  const __root = document.documentElement;\n"
            f"  __root.setAttribute({json.dumps(start_attr)}, '1');\n"
            "  (async () => {\n"
            "    try {\n"
            f"      const __arg = {arg_json};\n"
            f"      const __fn = async (arg) => {{\n{body_js}\n      }};\n"
            "      const __val = await __fn(__arg);\n"
            f"      __root.setAttribute({json.dumps(res_attr)}, JSON.stringify({{ ok: true, value: __val }}));\n"
            "    } catch (e) {\n"
            "      const __msg = e && e.message ? e.message : String(e);\n"
            f"      __root.setAttribute({json.dumps(res_attr)}, JSON.stringify({{ ok: false, error: __msg }}));\n"
            "    }\n"
            "  })();\n"
            "})();"
        )

        kickoff_js = (
            "const __s = document.createElement('script');\n"
            f"__s.textContent = {json.dumps(main_world_code, ensure_ascii=False)};\n"
            "(document.head || document.documentElement).appendChild(__s);\n"
            "__s.remove();\n"
            f"const __started = document.documentElement.getAttribute({json.dumps(start_attr)}) === '1';\n"
            f"document.documentElement.removeAttribute({json.dumps(start_attr)});\n"
            f"const __imm = document.documentElement.getAttribute({json.dumps(res_attr)});\n"
            "if (__imm !== null) {\n"
            f"  document.documentElement.removeAttribute({json.dumps(res_attr)});\n"
            "  return __imm;\n"
            "}\n"
            "return __started ? '__PENDING__' : '__CSP_BLOCKED__';\n"
        )

        raw = _unwrap_ext_resp(
            target.send_browser_extension(
                browser_type=btype,
                key="runJS",
                data={"code": kickoff_js},
            )
        )
        if raw == "__CSP_BLOCKED__":
            raise RuntimeError(
                "当前页面安全策略（CSP）拦截了浏览器扩展的 Main World 脚本注入，"
                "请改用「受控浏览器（CDP）」模式打开 WPS 在线表格。"
            )

        if raw == "__PENDING__":
            poll_js = (
                f"const __v = document.documentElement.getAttribute({json.dumps(res_attr)});\n"
                "if (__v === null) return '__PENDING__';\n"
                f"document.documentElement.removeAttribute({json.dumps(res_attr)});\n"
                "return __v;\n"
            )
            deadline = time.time() + timeout_sec
            while time.time() < deadline:
                time.sleep(0.05)
                raw = _unwrap_ext_resp(
                    target.send_browser_extension(
                        browser_type=btype,
                        key="runJS",
                        data={"code": poll_js},
                    )
                )
                if raw != "__PENDING__":
                    break
            else:
                raise TimeoutError("WPS 在线表格网页脚本执行超时（>20s），请检查页面是否卡顿或已关闭。")

        if isinstance(raw, str):
            try:
                parsed = json.loads(raw)
            except Exception:
                return raw
            if isinstance(parsed, dict) and "ok" in parsed:
                if not parsed["ok"]:
                    raise RuntimeError(parsed.get("error") or "WPS 网页脚本执行失败")
                return parsed.get("value")
            return parsed
        return raw

    if isinstance(target, str) and target.strip():
        sess = _DEFAULT_MANAGER.get(target.strip())
        wrapped = f"async (arg) => {{\n{body_js}\n}}"
        return sess.page.evaluate(wrapped, arg)

    raise ValueError(
        "无效的网页对象：请传入「WPS 表格初始化」返回的已初始化对象，"
        "或浏览器指令返回的网页对象 / 受控浏览器会话 ID。"
    )


_BRIDGE_INSTALL_JS = r"""
const token = arg.token;
const nameBoxSel = arg.name_box_selector;
const tabSel = arg.tab_selector;
const addBtnSel = arg.add_button_selector;

async function findWpsApp() {
  const candidates = [window];
  try {
    const frames = document.querySelectorAll('iframe');
    for (const f of frames) {
      try {
        if (f.contentWindow) candidates.push(f.contentWindow);
      } catch (e) {}
    }
  } catch (e) {}
  for (const w of candidates) {
    try {
      // 1. Live-verified primary engine on kdocs.cn: window.WPSOpenApi.Application / EtApplication
      if (w.WPSOpenApi) {
        if (typeof w.WPSOpenApi.ready === 'function') {
          try { await w.WPSOpenApi.ready(); } catch (e) {}
        }
        const openApp = w.WPSOpenApi.Application || w.WPSOpenApi.EtApplication;
        if (openApp) return { app: openApp, win: w, kind: 'wps_openapi_sdk' };
      }
      // 2. Direct Application / WPS.Application fallback
      if (w.Application && w.Application.Sheets) return { app: w.Application, win: w, kind: 'wps_api' };
      if (w.WPS && w.WPS.Application && w.WPS.Application.Sheets) return { app: w.WPS.Application, win: w, kind: 'wps_api' };
    } catch (e) {}
  }
  return null;
}

async function waitSheetReady(win, minDelayMs = 150, maxWaitMs = 3000) {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const start = Date.now();
  await sleep(minDelayMs);
  const w = win || window;
  while (Date.now() - start < maxWaitMs) {
    try {
      const app = w.APP;
      if (!app) break;
      const loaded = app.sheetLoaded !== false;
      const wb = app.workbook;
      const active = wb && typeof wb.getActiveSheet === 'function' ? wb.getActiveSheet() : null;
      if (loaded && (!wb || active)) break;
    } catch (e) {
      break;
    }
    await sleep(80);
  }
}

function queryAllAcrossFrames(selector) {
  const results = [];
  const docs = [document];
  try {
    for (const f of document.querySelectorAll('iframe')) {
      try {
        if (f.contentDocument) docs.push(f.contentDocument);
      } catch (e) {}
    }
  } catch (e) {}
  for (const d of docs) {
    try {
      const list = d.querySelectorAll(selector);
      for (const el of list) results.push({ el, doc: d });
    } catch (e) {}
  }
  return results;
}

function setInputValue(el, val) {
  el.focus();
  const proto = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');
  if (proto && proto.set) {
    proto.set.call(el, val);
  } else {
    el.value = val;
  }
  el.dispatchEvent(new Event('input', { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
  el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
  el.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
}

function selectRangeDom(cellRange, sel) {
  const hits = queryAllAcrossFrames(sel || nameBoxSel);
  if (!hits.length) {
    throw new Error('未找到 WPS 表格名称框元素，请确认当前页面是 WPS 在线表格且已加载完成。');
  }
  const box = hits[0].el;
  box.click();
  setInputValue(box, String(cellRange || '').trim());
  return true;
}

function listSheetsDom(sel) {
  const hits = queryAllAcrossFrames(sel || tabSel);
  const seen = new Set();
  const names = [];
  for (const h of hits) {
    const txt = (h.el.innerText || h.el.textContent || '').trim();
    if (txt && !seen.has(txt)) {
      seen.add(txt);
      names.push(txt);
    }
  }
  return names;
}

function getActiveSheetDom(sel) {
  const hits = queryAllAcrossFrames(sel || tabSel);
  for (const h of hits) {
    const cls = ((h.el.className || '') + ' ' + (h.el.parentElement ? h.el.parentElement.className : '')).toLowerCase();
    const aria = h.el.getAttribute && h.el.getAttribute('aria-selected');
    if (cls.includes('active') || cls.includes('selected') || aria === 'true') {
      return (h.el.innerText || h.el.textContent || '').trim();
    }
  }
  return hits.length ? (hits[0].el.innerText || hits[0].el.textContent || '').trim() : '';
}

const bridge = {
  token: token,
  initializedAt: Date.now(),
  nameBoxSel: nameBoxSel,
  tabSel: tabSel,
  addBtnSel: addBtnSel,
  async getEngine() {
    const found = await findWpsApp();
    return found ? found.kind : 'dom_tsv';
  },
  async listSheets(sel) {
    const found = await findWpsApp();
    if (found) {
      const sheets = await found.app.Sheets;
      const count = Number(await sheets.Count) || 0;
      const names = [];
      for (let i = 1; i <= count; i++) {
        const s = await sheets.Item(i);
        names.push(String(await s.Name));
      }
      return names;
    }
    return listSheetsDom(sel);
  },
  async getActiveSheet(sel) {
    const found = await findWpsApp();
    if (found) {
      const active = await found.app.ActiveSheet;
      return active ? String(await active.Name || '') : '';
    }
    return getActiveSheetDom(sel);
  },
  async switchSheet(sheetName, createIfMissing, sel, addSel) {
    const target = String(sheetName || '').trim();
    const found = await findWpsApp();
    if (found) {
      const names = await this.listSheets(sel);
      const sheets = await found.app.Sheets;
      if (names.includes(target)) {
        const s = await sheets.Item(target);
        await s.Activate();
        await waitSheetReady(found.win, 150);
        return { sheet_name: target, created: false, activated: true, engine: found.kind };
      }
      if (!createIfMissing) {
        throw new Error(`找不到名为 "${target}" 的 Sheet 页（当前可用：${names.join(', ')}）。`);
      }
      const newSheet = await sheets.Add();
      if (target) newSheet.Name = target;
      await newSheet.Activate();
      await waitSheetReady(found.win, 200);
      const finalName = String((await newSheet.Name) || target);
      return { sheet_name: finalName, created: true, activated: true, engine: found.kind };
    }
    const hits = queryAllAcrossFrames(sel || tabSel);
    for (const h of hits) {
      const txt = (h.el.innerText || h.el.textContent || '').trim();
      if (txt === target) {
        h.el.click();
        return { sheet_name: target, created: false, activated: true, engine: 'dom_tsv' };
      }
    }
    if (!createIfMissing) {
      const names = listSheetsDom(sel);
      throw new Error(`找不到名为 "${target}" 的 Sheet 页（当前可用：${names.join(', ')}）。`);
    }
    const added = await this.addSheet(target, addSel);
    return { sheet_name: added.sheet_name, created: true, activated: true, engine: 'dom_tsv' };
  },
  async addSheet(sheetName, addSel) {
    const target = String(sheetName || '').trim();
    const found = await findWpsApp();
    if (found) {
      const sheets = await found.app.Sheets;
      const newSheet = await sheets.Add();
      if (target) newSheet.Name = target;
      await newSheet.Activate();
      await waitSheetReady(found.win, 200);
      const finalName = String((await newSheet.Name) || target);
      return { sheet_name: finalName, created: true, engine: found.kind };
    }
    const btns = queryAllAcrossFrames(addSel || addBtnSel);
    if (!btns.length) {
      throw new Error('未找到新建工作表按钮，请确认 WPS 表格页面已完全加载。');
    }
    btns[0].el.click();
    return { sheet_name: target || 'Sheet_New', created: true, engine: 'dom_tsv' };
  },
  async deleteSheet(sheetName, sel) {
    const target = String(sheetName || '').trim();
    const found = await findWpsApp();
    if (found) {
      const names = await this.listSheets(sel);
      if (!names.includes(target)) {
        throw new Error(`找不到名为 "${target}" 的 Sheet 页（当前可用：${names.join(', ')}）。`);
      }
      if (names.length <= 1) {
        throw new Error('无法删除最后一个工作表。');
      }
      const sheets = await found.app.Sheets;
      const s = await sheets.Item(target);
      await s.Delete();
      return { sheet_name: target, deleted: true, engine: found.kind };
    }
    const hits = queryAllAcrossFrames(sel || tabSel);
    for (const h of hits) {
      const txt = (h.el.innerText || h.el.textContent || '').trim();
      if (txt === target) {
        h.el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, button: 2 }));
        return { sheet_name: target, deleted: false, context_menu_opened: true, engine: 'dom_tsv' };
      }
    }
    throw new Error(`找不到名为 "${target}" 的 Sheet 页。`);
  },
  async selectRange(cellRange, sel) {
    const found = await findWpsApp();
    if (found) {
      const active = await found.app.ActiveSheet;
      const range = await active.Range(cellRange);
      await range.Select();
      return true;
    }
    return selectRangeDom(cellRange, sel);
  },
  async renameSheet(oldName, newName, sel) {
    const targetOld = String(oldName || '').trim();
    const targetNew = String(newName || '').trim();
    if (!targetNew) throw new Error('新工作表名称不能为空。');
    const found = await findWpsApp();
    if (found) {
      const s = targetOld ? await (await found.app.Sheets).Item(targetOld) : await found.app.ActiveSheet;
      s.Name = targetNew;
      return { old_name: targetOld, new_name: targetNew, renamed: true, engine: found.kind };
    }
    throw new Error('当前页面未检测到 WPSOpenApi.Application，无法直接重命名工作表。');
  },
  async getRowColCount(sheetName) {
    if (sheetName) await this.switchSheet(sheetName, false);
    const found = await findWpsApp();
    if (!found) throw new Error('当前页面未检测到 WPSOpenApi.Application，无法读取总行列数。');
    const active = await found.app.ActiveSheet;
    const used = await active.UsedRange;
    const rowsObj = await used.Rows;
    const colsObj = await used.Columns;
    const rowCount = Number(await rowsObj.Count) || 0;
    const colCount = Number(await colsObj.Count) || 0;
    const startRow = Number(await used.Row) || 1;
    const startCol = Number(await used.Column) || 1;
    return {
      row_count: rowCount,
      col_count: colCount,
      start_row: startRow,
      start_col: startCol,
      last_row: rowCount > 0 ? startRow + rowCount - 1 : 0,
      last_col: colCount > 0 ? startCol + colCount - 1 : 0,
      engine: found.kind,
    };
  },
  async getFirstFreeRowCol(sheetName, colLetter) {
    const stats = await this.getRowColCount(sheetName);
    let firstFreeRow = stats.last_row + 1;
    const firstFreeCol = stats.last_col + 1;
    if (colLetter && stats.last_row > 0) {
      const col = String(colLetter).trim().toUpperCase();
      const res = await this.readRange(`${col}1:${col}${stats.last_row}`, '', null, 'value');
      const vals = res.values || [];
      let lastNonEmpty = 0;
      for (let i = 0; i < vals.length; i++) {
        const v = Array.isArray(vals[i]) ? vals[i][0] : vals[i];
        if (v !== '' && v !== null && v !== undefined && String(v).trim() !== '') {
          lastNonEmpty = i + 1;
        }
      }
      firstFreeRow = lastNonEmpty + 1;
    }
    return {
      first_free_row: firstFreeRow,
      first_free_col: firstFreeCol,
      row_count: stats.row_count,
      col_count: stats.col_count,
      engine: stats.engine,
    };
  },
  async deleteRowCol(targetType, rangeAddr, sheetName) {
    if (sheetName) await this.switchSheet(sheetName, false);
    const found = await findWpsApp();
    if (!found) throw new Error('当前页面未检测到 WPSOpenApi.Application，无法删除行/列。');
    const active = await found.app.ActiveSheet;
    const rng = await active.Range(rangeAddr);
    await rng.Delete();
    return { target_type: targetType, range: rangeAddr, deleted: true, engine: found.kind };
  },
  async insertRowCol(targetType, rangeAddr, sheetName) {
    if (sheetName) await this.switchSheet(sheetName, false);
    const found = await findWpsApp();
    if (!found) throw new Error('当前页面未检测到 WPSOpenApi.Application，无法插入行/列。');
    const active = await found.app.ActiveSheet;
    const rng = await active.Range(rangeAddr);
    await rng.Insert();
    return { target_type: targetType, range: rangeAddr, inserted: true, engine: found.kind };
  },
  async clearRange(cellRange, clearMode, sheetName) {
    if (sheetName) await this.switchSheet(sheetName, false);
    const found = await findWpsApp();
    if (!found) throw new Error('当前页面未检测到 WPSOpenApi.Application，无法清空表格内容。');
    const active = await found.app.ActiveSheet;
    const rng = cellRange ? await active.Range(cellRange) : await active.UsedRange;
    if (clearMode === 'all' && typeof rng.Clear === 'function') {
      await rng.Clear();
    } else if (clearMode === 'formats' && typeof rng.ClearFormats === 'function') {
      await rng.ClearFormats();
    } else {
      await rng.ClearContents();
    }
    return { range: cellRange || 'UsedRange', clear_mode: clearMode, cleared: true, engine: found.kind };
  },
  async copyRange(cellRange, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName, false);
    const found = await findWpsApp();
    if (found) {
      const active = await found.app.ActiveSheet;
      const rng = cellRange ? await active.Range(cellRange) : await found.app.Selection;
      if (cellRange) await rng.Select();
      const val = await rng.Value2;
      const matrix = Array.isArray(val) ? val.map(r => (Array.isArray(r) ? r : [r])) : [[val === undefined || val === null ? '' : val]];
      window.__ASTRON_WPS_CLIPBOARD_MATRIX__ = matrix;
      if (typeof rng.Copy === 'function') {
        try { await rng.Copy(); } catch (e) {}
      }
      return { copied: true, rows: matrix.length, cols: matrix[0] ? matrix[0].length : 0, engine: found.kind };
    }
    if (cellRange) selectRangeDom(cellRange, sel);
    document.execCommand && document.execCommand('copy');
    return { copied: true, engine: 'dom_tsv' };
  },
  async pasteRange(targetCell, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName, false);
    const found = await findWpsApp();
    if (found) {
      const active = await found.app.ActiveSheet;
      if (targetCell) {
        const dst = await active.Range(targetCell);
        await dst.Select();
      }
      let pastedNative = false;
      if (typeof active.Paste === 'function') {
        try { await active.Paste(); pastedNative = true; } catch (e) {}
      }
      const cached = window.__ASTRON_WPS_CLIPBOARD_MATRIX__;
      if (!pastedNative && Array.isArray(cached) && cached.length && targetCell) {
        const m = String(targetCell).trim().toUpperCase().match(/^([A-Z]+)([0-9]+)$/);
        if (m) {
          let cIdx = 0;
          for (const ch of m[1]) cIdx = cIdx * 26 + (ch.charCodeAt(0) - 64);
          const rStart = parseInt(m[2], 10);
          const rEnd = rStart + cached.length - 1;
          const cEndIdx = cIdx + (cached[0] ? cached[0].length : 1) - 1;
          let cEnd = '';
          let n = cEndIdx;
          while (n > 0) { const rem = (n - 1) % 26; cEnd = String.fromCharCode(65 + rem) + cEnd; n = Math.floor((n - 1) / 26); }
          const rng = await active.Range(`${m[1]}${rStart}:${cEnd}${rEnd}`);
          rng.Value2 = cached;
        }
      }
      return { pasted: true, target_cell: targetCell || 'Selection', engine: found.kind };
    }
    if (targetCell) selectRangeDom(targetCell, sel);
    document.execCommand && document.execCommand('paste');
    return { pasted: true, target_cell: targetCell || 'Selection', engine: 'dom_tsv' };
  },
  async readRange(cellRange, sheetName, sel, valueType) {
    if (sheetName) {
      await this.switchSheet(sheetName, false);
    }
    const found = await findWpsApp();
    if (found) {
      const active = await found.app.ActiveSheet;
      const range = await active.Range(cellRange);
      let val;
      if (valueType === 'text') {
        try { val = await range.Text; } catch (e) { val = await range.Value2; }
        if (val === undefined || val === null) val = await range.Value2;
      } else {
        val = await range.Value2;
      }
      if (Array.isArray(val)) {
        return { mode: 'matrix', values: val.map(r => (Array.isArray(r) ? r : [r])) };
      }
      return { mode: 'matrix', values: [[val === undefined || val === null ? '' : val]] };
    }
    selectRangeDom(cellRange, sel);
    document.execCommand && document.execCommand('copy');
    let tsv = '';
    if (navigator.clipboard && navigator.clipboard.readText) {
      try { tsv = await navigator.clipboard.readText(); } catch (e) {}
    }
    if (!tsv) tsv = window.__ASTRON_WPS_CLIPBOARD__ || '';
    return { mode: 'tsv', tsv: String(tsv) };
  },
  async writeRange(cellRange, values, tsv, sheetName, sel) {
    if (sheetName) {
      await this.switchSheet(sheetName, false);
    }
    const found = await findWpsApp();
    if (found) {
      const active = await found.app.ActiveSheet;
      const range = await active.Range(cellRange);
      if (values.length === 1 && values[0].length === 1 && !String(cellRange).includes(':')) {
        range.Value2 = values[0][0];
      } else {
        range.Value2 = values;
      }
      return { written_rows: values.length, engine: found.kind };
    }
    selectRangeDom(cellRange, sel);
    window.__ASTRON_WPS_CLIPBOARD__ = tsv;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      try { await navigator.clipboard.writeText(tsv); } catch (e) {}
    }
    const dt = typeof DataTransfer !== 'undefined' ? new DataTransfer() : null;
    if (dt) {
      dt.setData('text/plain', tsv);
      const ev = new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true });
      (document.activeElement || document.body).dispatchEvent(ev);
    }
    return { written_rows: values.length, engine: 'dom_tsv' };
  },
  async setCellStyle(cellRange, bgColor, fontColor, sheetName) {
    if (sheetName) await this.switchSheet(sheetName, false);
    const found = await findWpsApp();
    if (!found) throw new Error('当前页面未检测到 WPSOpenApi.Application，无法设置单元格样式。');
    const active = await found.app.ActiveSheet;
    const rng = await active.Range(cellRange);
    if (bgColor) {
      const it = await rng.Interior;
      it.Color = String(bgColor).trim();
    }
    if (fontColor) {
      const ft = await rng.Font;
      ft.Color = String(fontColor).trim();
    }
    return { range: cellRange, bg_color: bgColor || '', font_color: fontColor || '', styled: true, engine: found.kind };
  },
  async mergeCells(cellRange, sheetName) {
    if (sheetName) await this.switchSheet(sheetName, false);
    const found = await findWpsApp();
    if (!found) throw new Error('当前页面未检测到 WPSOpenApi.Application，无法合并单元格。');
    const active = await found.app.ActiveSheet;
    const rng = await active.Range(cellRange);
    await rng.Merge();
    return { range: cellRange, merged: true, engine: found.kind };
  },
  async unmergeCells(cellRange, sheetName) {
    if (sheetName) await this.switchSheet(sheetName, false);
    const found = await findWpsApp();
    if (!found) throw new Error('当前页面未检测到 WPSOpenApi.Application，无法取消合并单元格。');
    const active = await found.app.ActiveSheet;
    const rng = await active.Range(cellRange);
    await rng.UnMerge();
    return { range: cellRange, unmerged: true, engine: found.kind };
  },
  async setRowColHidden(targetType, rangeAddr, hidden, sheetName) {
    if (sheetName) await this.switchSheet(sheetName, false);
    const found = await findWpsApp();
    if (!found) throw new Error('当前页面未检测到 WPSOpenApi.Application，无法隐藏/显示行或列。');
    const active = await found.app.ActiveSheet;
    const rng = await active.Range(rangeAddr);
    if (targetType === 'col') {
      const cols = await rng.Columns;
      cols.Hidden = !!hidden;
    } else {
      const rows = await rng.Rows;
      rows.Hidden = !!hidden;
    }
    return { target_type: targetType, range: rangeAddr, hidden: !!hidden, engine: found.kind };
  },
  async setRowColSize(targetType, rangeAddr, size, sheetName) {
    if (sheetName) await this.switchSheet(sheetName, false);
    const found = await findWpsApp();
    if (!found) throw new Error('当前页面未检测到 WPSOpenApi.Application，无法设置行高/列宽。');
    const active = await found.app.ActiveSheet;
    const rng = await active.Range(rangeAddr);
    const num = Number(size);
    if (targetType === 'col') {
      rng.ColumnWidth = num;
    } else {
      rng.RowHeight = num;
    }
    return { target_type: targetType, range: rangeAddr, size: num, engine: found.kind };
  }
};

window.__ASTRON_WPS_BRIDGE__ = bridge;
return {
  ok: true,
  token: token,
  url: String(window.location ? window.location.href : ''),
  engine: await bridge.getEngine(),
  sheets: await bridge.listSheets(tabSel),
  active_sheet: await bridge.getActiveSheet(tabSel),
};
"""


def _invoke_bridge(
    wps_sheet_obj: Any,
    action: str,
    payload: dict[str, Any] | None = None,
) -> Any:
    """Invoke a method on the initialized WPS web bridge with refresh/disconnect detection.

    If a legacy raw CDP ``session_id`` string or raw ``Browser`` object is passed directly,
    we transparently initialize a temporary bridge for backward compatibility.
    If an initialized ``wps_sheet_obj`` is passed, we strictly verify ``bridge_token``
    to detect page reloads (and re-init only when ``auto_reinit=True``).
    """
    if not _is_wps_sheet_obj(wps_sheet_obj):
        wps_sheet_obj = WpsOnlineSheet.web_init_sheet(browser_obj=wps_sheet_obj, auto_reinit=True)

    expected_token = wps_sheet_obj.get("bridge_token", "")
    call_js = r"""
const b = window.__ASTRON_WPS_BRIDGE__;
if (!b || (arg.expected_token && b.token !== arg.expected_token)) {
  return { __disconnected__: true };
}
const p = arg.payload || {};
const act = arg.action;
if (act === 'ping') {
  return {
    connected: true,
    engine: await b.getEngine(),
    url: String(window.location ? window.location.href : ''),
    active_sheet: await b.getActiveSheet(),
    sheets: await b.listSheets(),
  };
}
if (act === 'list_sheets') return { ok: true, data: await b.listSheets(p.tab_selector) };
if (act === 'switch_sheet') return { ok: true, data: await b.switchSheet(p.sheet_name, !!p.create_if_missing, p.tab_selector, p.add_button_selector) };
if (act === 'add_sheet') return { ok: true, data: await b.addSheet(p.sheet_name, p.add_button_selector) };
if (act === 'delete_sheet') return { ok: true, data: await b.deleteSheet(p.sheet_name, p.tab_selector) };
if (act === 'select_range') return { ok: true, data: await b.selectRange(p.cell_range, p.name_box_selector) };
if (act === 'rename_sheet') return { ok: true, data: await b.renameSheet(p.old_name, p.new_name, p.tab_selector) };
if (act === 'get_row_col_count') return { ok: true, data: await b.getRowColCount(p.sheet_name) };
if (act === 'get_first_free_row_col') return { ok: true, data: await b.getFirstFreeRowCol(p.sheet_name, p.col) };
if (act === 'delete_row_col') return { ok: true, data: await b.deleteRowCol(p.target_type, p.range_addr, p.sheet_name) };
if (act === 'insert_row_col') return { ok: true, data: await b.insertRowCol(p.target_type, p.range_addr, p.sheet_name) };
if (act === 'clear_range') return { ok: true, data: await b.clearRange(p.cell_range, p.clear_mode, p.sheet_name) };
if (act === 'copy_range') return { ok: true, data: await b.copyRange(p.cell_range, p.sheet_name, p.name_box_selector) };
if (act === 'paste_range') return { ok: true, data: await b.pasteRange(p.target_cell, p.sheet_name, p.name_box_selector) };
if (act === 'read_range') return { ok: true, data: await b.readRange(p.cell_range, p.sheet_name, p.name_box_selector, p.value_type) };
if (act === 'write_range') return { ok: true, data: await b.writeRange(p.cell_range, p.values, p.tsv, p.sheet_name, p.name_box_selector) };
if (act === 'set_cell_style') return { ok: true, data: await b.setCellStyle(p.cell_range, p.bg_color, p.font_color, p.sheet_name) };
if (act === 'merge_cells') return { ok: true, data: await b.mergeCells(p.cell_range, p.sheet_name) };
if (act === 'unmerge_cells') return { ok: true, data: await b.unmergeCells(p.cell_range, p.sheet_name) };
if (act === 'hide_row_col') return { ok: true, data: await b.setRowColHidden(p.target_type, p.range_addr, true, p.sheet_name) };
if (act === 'show_row_col') return { ok: true, data: await b.setRowColHidden(p.target_type, p.range_addr, false, p.sheet_name) };
if (act === 'set_row_col_size') return { ok: true, data: await b.setRowColSize(p.target_type, p.range_addr, p.size, p.sheet_name) };
throw new Error('Unknown WPS bridge action: ' + act);
"""
    res = _eval_js_raw(
        wps_sheet_obj,
        call_js,
        {"expected_token": expected_token, "action": action, "payload": payload or {}},
    )

    if isinstance(res, dict) and res.get("__disconnected__"):
        if wps_sheet_obj.get("auto_reinit"):
            refreshed = WpsOnlineSheet.web_init_sheet(
                browser_obj=wps_sheet_obj,
                auto_reinit=True,
            )
            wps_sheet_obj.update(refreshed)
            res = _eval_js_raw(
                wps_sheet_obj,
                call_js,
                {
                    "expected_token": wps_sheet_obj["bridge_token"],
                    "action": action,
                    "payload": payload or {},
                },
            )
        else:
            if action == "ping":
                return {
                    "connected": False,
                    "reason": _DISCONNECT_ERR,
                    "url": wps_sheet_obj.get("url", ""),
                }
            raise RuntimeError(_DISCONNECT_ERR)

    if isinstance(res, dict) and "data" in res and res.get("ok"):
        return res["data"]
    return res


_MATCH_MODE_OPTIONS = [
    AtomicOption(label="包含 (contains)", value="contains"),
    AtomicOption(label="精确匹配 (exact)", value="exact"),
    AtomicOption(label="正则匹配 (regex)", value="regex"),
]

_FILTER_OP_OPTIONS = [
    AtomicOption(label="等于 (eq)", value="eq"),
    AtomicOption(label="不等于 (ne)", value="ne"),
    AtomicOption(label="包含 (contains)", value="contains"),
    AtomicOption(label="不包含 (not_contains)", value="not_contains"),
    AtomicOption(label="大于 (gt)", value="gt"),
    AtomicOption(label="小于 (lt)", value="lt"),
    AtomicOption(label="为空 (empty)", value="empty"),
    AtomicOption(label="不为空 (not_empty)", value="not_empty"),
]

_IMPORT_MODE_OPTIONS = [
    AtomicOption(label="覆盖写入 (overwrite)", value="overwrite"),
    AtomicOption(label="末尾追加 (append)", value="append"),
]


def _parse_range_origin(cell_range: str) -> tuple[int, int]:
    """Return 1-based (start_row, start_col) for an A1 range string, or (1, 1) if empty."""
    raw = str(cell_range or "").strip().upper()
    if not raw:
        return (1, 1)
    first = raw.split(":")[0].strip()
    m = re.match(r"^([A-Z]+)([0-9]+)$", first)
    if not m:
        return (1, 1)
    return (max(1, int(m.group(2))), _col_to_index(m.group(1)))


def _match_text(cell_text: str, keyword: str, match_mode: str, case_sensitive: bool) -> bool:
    hay = str(cell_text or "")
    nee = str(keyword or "")
    if match_mode == "regex":
        flags = 0 if case_sensitive else re.IGNORECASE
        return bool(re.search(nee, hay, flags))
    if not case_sensitive:
        hay_cmp, nee_cmp = hay.lower(), nee.lower()
    else:
        hay_cmp, nee_cmp = hay, nee
    if match_mode == "exact":
        return hay_cmp == nee_cmp
    return nee_cmp in hay_cmp


def _eval_filter_op(cell_val: Any, operator: str, target: str) -> bool:
    s = "" if cell_val is None else str(cell_val)
    t = "" if target is None else str(target)
    op = (operator or "eq").strip().lower()
    if op == "empty":
        return s.strip() == ""
    if op == "not_empty":
        return s.strip() != ""
    if op == "eq":
        return s == t
    if op == "ne":
        return s != t
    if op == "contains":
        return t in s
    if op == "not_contains":
        return t not in s
    if op in ("gt", "lt"):
        try:
            a, b = float(s.replace(",", "")), float(t.replace(",", ""))
            return a > b if op == "gt" else a < b
        except Exception:
            return s > t if op == "gt" else s < t
    return s == t


class WpsOnlineSheet:
    """Web-mode WPS Online Spreadsheet / KDocs atomic operations."""

    # ------------------------------------------------------------------
    # Mode 1: Web Browser (Yingdao-Style Lifecycle: Init -> Connect -> Operate)
    # ------------------------------------------------------------------

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "browser_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "auto_reinit",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "name_box_selector",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "tab_selector",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "add_button_selector",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Dict",
                formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value),
            )
        ],
    )
    def web_init_sheet(
        browser_obj: Any,
        auto_reinit: bool = False,
        name_box_selector: str = DEFAULT_NAME_BOX_SELECTOR,
        tab_selector: str = DEFAULT_SHEET_TAB_SELECTOR,
        add_button_selector: str = DEFAULT_ADD_SHEET_SELECTOR,
    ) -> dict[str, Any]:
        """WPS 表格初始化：与已打开的 WPS 在线表格页面建立交互连接并返回已初始化的 WPS 网页对象。"""
        underlying = browser_obj
        if _is_wps_sheet_obj(browser_obj):
            underlying = (
                browser_obj.get("browser_obj")
                if browser_obj.get("mode") == "browser_ext"
                else browser_obj.get("session_id")
            )

        mode = "browser_ext" if _is_browser_ext_obj(underlying) else "cdp"
        token = f"wps_bridge_{uuid.uuid4().hex[:16]}"
        info = _eval_js_raw(
            underlying,
            _BRIDGE_INSTALL_JS,
            {
                "token": token,
                "name_box_selector": name_box_selector or DEFAULT_NAME_BOX_SELECTOR,
                "tab_selector": tab_selector or DEFAULT_SHEET_TAB_SELECTOR,
                "add_button_selector": add_button_selector or DEFAULT_ADD_SHEET_SELECTOR,
            },
        )
        if not isinstance(info, dict) or not info.get("ok"):
            raise RuntimeError(
                "WPS 表格初始化失败：未能向当前网页注入交互桥接脚本，请确认浏览器插件已启用且页面已加载完成。"
            )

        return {
            "__type__": "wps_web_sheet",
            "bridge_token": token,
            "mode": mode,
            "browser_obj": underlying if mode == "browser_ext" else None,
            "session_id": str(underlying) if mode == "cdp" else "",
            "url": str(info.get("url", "")),
            "engine": str(info.get("engine", "dom_tsv")),
            "sheets": list(info.get("sheets") or []),
            "active_sheet": str(info.get("active_sheet", "")),
            "auto_reinit": bool(auto_reinit),
            "initialized_at": time.time(),
        }

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param(
                "status",
                types="Dict",
                formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value),
            )
        ],
    )
    def web_check_connection(wps_sheet_obj: Any) -> dict[str, Any]:
        """检查已初始化的 WPS 网页对象连接是否有效（页面刷新后会返回 connected=False）。"""
        return dict(_invoke_bridge(wps_sheet_obj, "ping"))

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "session_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "sheet_url", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "wait_until",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_WAIT_UNTIL_OPTIONS,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("opened_url", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_open_sheet(
        session_id: str,
        sheet_url: str,
        wait_until: str = "domcontentloaded",
    ) -> str:
        """Open a WPS Online / KDocs spreadsheet URL in a controlled CDP browser session."""
        sess = _DEFAULT_MANAGER.get(session_id)
        sess.page.goto(sheet_url, wait_until=wait_until)
        return str(getattr(sess.page, "url", sheet_url))

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "cell_range", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "name_box_selector",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("selected", types="Bool", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_select_range(
        wps_sheet_obj: Any,
        cell_range: str,
        name_box_selector: str = DEFAULT_NAME_BOX_SELECTOR,
    ) -> bool:
        """Select a cell range (e.g. ``A1:C10``) on an initialized WPS web sheet."""
        return bool(
            _invoke_bridge(
                wps_sheet_obj,
                "select_range",
                {"cell_range": cell_range.strip(), "name_box_selector": name_box_selector},
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "cell", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "value_type",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_VALUE_TYPE_OPTIONS,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("value", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_read_cell(
        wps_sheet_obj: Any,
        cell: str,
        sheet_name: str = "",
        value_type: str = "value",
    ) -> str:
        """读取指定单元格的内容（基于已初始化的 WPS 网页对象）。"""
        ref = _normalize_cell_ref(cell)
        rows = WpsOnlineSheet.web_read_range(
            wps_sheet_obj=wps_sheet_obj,
            cell_range=ref,
            sheet_name=sheet_name,
            value_type=value_type,
        )
        if rows and rows[0]:
            return "" if rows[0][0] is None else str(rows[0][0])
        return ""

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "cell_range", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "value_type",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_VALUE_TYPE_OPTIONS,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "name_box_selector",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("values", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_read_range(
        wps_sheet_obj: Any,
        cell_range: str,
        sheet_name: str = "",
        value_type: str = "value",
        name_box_selector: str = DEFAULT_NAME_BOX_SELECTOR,
    ) -> list[list[str]]:
        """读取指定单元格区域的二维数据（基于已初始化的 WPS 网页对象）。"""
        raw = _invoke_bridge(
            wps_sheet_obj,
            "read_range",
            {
                "cell_range": cell_range.strip(),
                "sheet_name": sheet_name.strip() if sheet_name else "",
                "value_type": value_type or "value",
                "name_box_selector": name_box_selector,
            },
        )
        if isinstance(raw, dict) and raw.get("mode") == "matrix":
            return [["" if c is None else str(c) for c in row] for row in (raw.get("values") or [])]
        raw_tsv = str(raw.get("tsv", "") if isinstance(raw, dict) else (raw or ""))
        return tsv_to_rows(raw_tsv)

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "row_index", types="Int", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "start_col",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "end_col",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("row_values", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_read_row(
        wps_sheet_obj: Any,
        row_index: int,
        start_col: str = "A",
        end_col: str = "Z",
        sheet_name: str = "",
    ) -> list[str]:
        """读取指定行的数据列表（基于已初始化的 WPS 网页对象）。"""
        r = max(1, int(row_index))
        c1 = _index_to_col(_col_to_index(start_col))
        c2 = _index_to_col(_col_to_index(end_col))
        rows = WpsOnlineSheet.web_read_range(
            wps_sheet_obj=wps_sheet_obj,
            cell_range=f"{c1}{r}:{c2}{r}",
            sheet_name=sheet_name,
        )
        return list(rows[0]) if rows else []

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "col", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "start_row",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "end_row",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("col_values", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_read_column(
        wps_sheet_obj: Any,
        col: str,
        start_row: int = 1,
        end_row: int = 100,
        sheet_name: str = "",
    ) -> list[str]:
        """读取指定列的数据列表（基于已初始化的 WPS 网页对象）。"""
        c = _index_to_col(_col_to_index(col))
        r1 = max(1, int(start_row))
        r2 = max(r1, int(end_row))
        rows = WpsOnlineSheet.web_read_range(
            wps_sheet_obj=wps_sheet_obj,
            cell_range=f"{c}{r1}:{c}{r2}",
            sheet_name=sheet_name,
        )
        return [row[0] if row else "" for row in rows]

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "cell", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "value", types="Any", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("written", types="Bool", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_write_cell(
        wps_sheet_obj: Any,
        cell: str,
        value: Any,
        sheet_name: str = "",
    ) -> bool:
        """向指定单元格写入内容（基于已初始化的 WPS 网页对象）。"""
        ref = _normalize_cell_ref(cell)
        WpsOnlineSheet.web_write_range(
            wps_sheet_obj=wps_sheet_obj,
            cell_range=ref,
            values=[["" if value is None else value]],
            sheet_name=sheet_name,
        )
        return True

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "cell_range", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "values", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "name_box_selector",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("written_rows", types="Int", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_write_range(
        wps_sheet_obj: Any,
        cell_range: str,
        values: list[list[Any]],
        sheet_name: str = "",
        name_box_selector: str = DEFAULT_NAME_BOX_SELECTOR,
    ) -> int:
        """向指定单元格区域写入二维数据（基于已初始化的 WPS 网页对象）。"""
        matrix = values if (values and isinstance(values[0], list)) else [list(values)] if values else []
        tsv_text = rows_to_tsv(matrix)
        res = _invoke_bridge(
            wps_sheet_obj,
            "write_range",
            {
                "cell_range": cell_range.strip(),
                "values": matrix,
                "tsv": tsv_text,
                "sheet_name": sheet_name.strip() if sheet_name else "",
                "name_box_selector": name_box_selector,
            },
        )
        if isinstance(res, dict) and "written_rows" in res:
            return int(res["written_rows"])
        return len(matrix)

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "row_index", types="Int", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "values", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "start_col",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("written_cols", types="Int", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_write_row(
        wps_sheet_obj: Any,
        row_index: int,
        values: list[Any],
        start_col: str = "A",
        sheet_name: str = "",
    ) -> int:
        """按行写入一维数据列表到指定行（基于已初始化的 WPS 网页对象）。"""
        row_data = list(values or [])
        if not row_data:
            return 0
        r = max(1, int(row_index))
        c1_idx = _col_to_index(start_col)
        c1 = _index_to_col(c1_idx)
        c2 = _index_to_col(c1_idx + len(row_data) - 1)
        WpsOnlineSheet.web_write_range(
            wps_sheet_obj=wps_sheet_obj,
            cell_range=f"{c1}{r}:{c2}{r}",
            values=[row_data],
            sheet_name=sheet_name,
        )
        return len(row_data)

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "col", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "values", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "start_row",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("written_rows", types="Int", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_write_column(
        wps_sheet_obj: Any,
        col: str,
        values: list[Any],
        start_row: int = 1,
        sheet_name: str = "",
    ) -> int:
        """按列写入一维数据列表到指定列（基于已初始化的 WPS 网页对象）。"""
        col_data = list(values or [])
        if not col_data:
            return 0
        c = _index_to_col(_col_to_index(col))
        r1 = max(1, int(start_row))
        r2 = r1 + len(col_data) - 1
        WpsOnlineSheet.web_write_range(
            wps_sheet_obj=wps_sheet_obj,
            cell_range=f"{c}{r1}:{c}{r2}",
            values=[[v] for v in col_data],
            sheet_name=sheet_name,
        )
        return len(col_data)

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "tab_selector",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("sheets", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_list_sheets(
        wps_sheet_obj: Any,
        tab_selector: str = DEFAULT_SHEET_TAB_SELECTOR,
    ) -> list[str]:
        """获取当前 WPS 在线表格的所有 Sheet 页名称列表。"""
        names = _invoke_bridge(
            wps_sheet_obj,
            "list_sheets",
            {"tab_selector": tab_selector},
        )
        return [str(n) for n in (names or [])]

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "add_button_selector",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_add_sheet(
        wps_sheet_obj: Any,
        sheet_name: str = "",
        add_button_selector: str = DEFAULT_ADD_SHEET_SELECTOR,
    ) -> dict[str, Any]:
        """添加一个新的 WPS Sheet 页并激活（可选指定新工作表名称）。"""
        return dict(
            _invoke_bridge(
                wps_sheet_obj,
                "add_sheet",
                {"sheet_name": sheet_name.strip() if sheet_name else "", "add_button_selector": add_button_selector},
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "create_if_missing",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "tab_selector",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "add_button_selector",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_switch_sheet(
        wps_sheet_obj: Any,
        sheet_name: str,
        create_if_missing: bool = False,
        tab_selector: str = DEFAULT_SHEET_TAB_SELECTOR,
        add_button_selector: str = DEFAULT_ADD_SHEET_SELECTOR,
    ) -> dict[str, Any]:
        """切换到指定名称的 WPS Sheet 页（可选在不存在时自动新建）。"""
        return dict(
            _invoke_bridge(
                wps_sheet_obj,
                "switch_sheet",
                {
                    "sheet_name": sheet_name.strip(),
                    "create_if_missing": bool(create_if_missing),
                    "tab_selector": tab_selector,
                    "add_button_selector": add_button_selector,
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "tab_selector",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_delete_sheet(
        wps_sheet_obj: Any,
        sheet_name: str,
        tab_selector: str = DEFAULT_SHEET_TAB_SELECTOR,
    ) -> dict[str, Any]:
        """删除指定名称的 WPS Sheet 页（基于已初始化的 WPS 网页对象）。"""
        return dict(
            _invoke_bridge(
                wps_sheet_obj,
                "delete_sheet",
                {"sheet_name": sheet_name.strip(), "tab_selector": tab_selector},
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "new_name", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "old_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_rename_sheet(
        wps_sheet_obj: Any,
        new_name: str,
        old_name: str = "",
    ) -> dict[str, Any]:
        """重命名 WPS Sheet 页（old_name 留空则重命名当前激活的 Sheet 页）。"""
        return dict(
            _invoke_bridge(
                wps_sheet_obj,
                "rename_sheet",
                {"old_name": old_name.strip() if old_name else "", "new_name": new_name.strip()},
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("counts", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_get_row_col_count(
        wps_sheet_obj: Any,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """读取当前或指定 WPS Sheet 页的已使用总行数与总列数。"""
        return dict(
            _invoke_bridge(
                wps_sheet_obj,
                "get_row_col_count",
                {"sheet_name": sheet_name.strip() if sheet_name else ""},
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_get_first_free_row_col(
        wps_sheet_obj: Any,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """获取 WPS Sheet 页第一个可用行号和第一个可用列号。"""
        res = dict(
            _invoke_bridge(
                wps_sheet_obj,
                "get_first_free_row_col",
                {"sheet_name": sheet_name.strip() if sheet_name else "", "col": ""},
            )
        )
        res["first_free_col_letter"] = _index_to_col(int(res.get("first_free_col", 1)))
        return res

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "col",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("row_index", types="Int", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_get_first_free_row(
        wps_sheet_obj: Any,
        col: str = "",
        sheet_name: str = "",
    ) -> int:
        """获取整个工作表或指定列的第一个可用空行行号（从 1 开始）。"""
        col_letter = _index_to_col(_col_to_index(col)) if str(col or "").strip() else ""
        res = _invoke_bridge(
            wps_sheet_obj,
            "get_first_free_row_col",
            {"sheet_name": sheet_name.strip() if sheet_name else "", "col": col_letter},
        )
        return int(res.get("first_free_row", 1))

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "target_type",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_ROW_COL_TYPE_OPTIONS,
            ),
            atomicMg.param(
                "index", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "count",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_delete_row_col(
        wps_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """删除 WPS 表格中的指定行或列（支持连续删除多行/多列）。"""
        n = max(1, int(count))
        if target_type == "col":
            c1_idx = _col_to_index(index)
            range_addr = f"{_index_to_col(c1_idx)}:{_index_to_col(c1_idx + n - 1)}"
        else:
            r1 = max(1, int(str(index).strip()))
            range_addr = f"{r1}:{r1 + n - 1}"
        return dict(
            _invoke_bridge(
                wps_sheet_obj,
                "delete_row_col",
                {
                    "target_type": target_type,
                    "range_addr": range_addr,
                    "sheet_name": sheet_name.strip() if sheet_name else "",
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "target_type",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_ROW_COL_TYPE_OPTIONS,
            ),
            atomicMg.param(
                "index", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "count",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_insert_row_col(
        wps_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """在 WPS 表格指定位置插入一行/多行或一列/多列。"""
        n = max(1, int(count))
        if target_type == "col":
            c1_idx = _col_to_index(index)
            range_addr = f"{_index_to_col(c1_idx)}:{_index_to_col(c1_idx + n - 1)}"
        else:
            r1 = max(1, int(str(index).strip()))
            range_addr = f"{r1}:{r1 + n - 1}"
        return dict(
            _invoke_bridge(
                wps_sheet_obj,
                "insert_row_col",
                {
                    "target_type": target_type,
                    "range_addr": range_addr,
                    "sheet_name": sheet_name.strip() if sheet_name else "",
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "cell_range",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_copy_range(
        wps_sheet_obj: Any,
        cell_range: str = "",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """拷贝 WPS 表格指定区域（留空则拷贝当前选中区域）。"""
        return dict(
            _invoke_bridge(
                wps_sheet_obj,
                "copy_range",
                {
                    "cell_range": cell_range.strip() if cell_range else "",
                    "sheet_name": sheet_name.strip() if sheet_name else "",
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "target_cell",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_paste_range(
        wps_sheet_obj: Any,
        target_cell: str = "",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """粘贴到 WPS 表格指定目标单元格（留空则粘贴到当前选中位置）。"""
        return dict(
            _invoke_bridge(
                wps_sheet_obj,
                "paste_range",
                {
                    "target_cell": target_cell.strip() if target_cell else "",
                    "sheet_name": sheet_name.strip() if sheet_name else "",
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "cell_range",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "clear_mode",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_CLEAR_MODE_OPTIONS,
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_clear_range(
        wps_sheet_obj: Any,
        cell_range: str = "",
        clear_mode: str = "contents",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """清空 WPS 表格指定区域的内容或格式（cell_range 留空则清空整个已使用区域）。"""
        return dict(
            _invoke_bridge(
                wps_sheet_obj,
                "clear_range",
                {
                    "cell_range": cell_range.strip() if cell_range else "",
                    "clear_mode": clear_mode or "contents",
                    "sheet_name": sheet_name.strip() if sheet_name else "",
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "rows", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "start_col",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_append_data(
        wps_sheet_obj: Any,
        rows: list[Any],
        start_col: str = "A",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """向 WPS 表格末尾第一个可用空行追加一行或多行数据。"""
        if not rows:
            return {"appended_rows": 0, "start_row": 0}
        matrix = rows if isinstance(rows[0], list) else [list(rows)]
        start_row = WpsOnlineSheet.web_get_first_free_row(
            wps_sheet_obj=wps_sheet_obj,
            col="",
            sheet_name=sheet_name,
        )
        max_cols = max((len(r) for r in matrix), default=1)
        c1_idx = _col_to_index(start_col)
        c1 = _index_to_col(c1_idx)
        c2 = _index_to_col(c1_idx + max_cols - 1)
        end_row = start_row + len(matrix) - 1
        written = WpsOnlineSheet.web_write_range(
            wps_sheet_obj=wps_sheet_obj,
            cell_range=f"{c1}{start_row}:{c2}{end_row}",
            values=matrix,
            sheet_name=sheet_name,
        )
        return {
            "appended_rows": written,
            "start_row": start_row,
            "end_row": end_row,
            "range": f"{c1}{start_row}:{c2}{end_row}",
        }

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "keyword", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "cell_range",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "match_mode",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_MATCH_MODE_OPTIONS,
            ),
            atomicMg.param(
                "case_sensitive",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("matches", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_find_cells(
        wps_sheet_obj: Any,
        keyword: str,
        cell_range: str = "",
        match_mode: str = "contains",
        case_sensitive: bool = False,
        sheet_name: str = "",
    ) -> list[dict[str, Any]]:
        """在WPS表格中按包含/精确/正则查找单元格，返回所有匹配位置与内容列表。"""

        eff_range = cell_range.strip() if cell_range else ""
        if not eff_range:
            cnt = WpsOnlineSheet.web_get_row_col_count(wps_sheet_obj=wps_sheet_obj, sheet_name=sheet_name)
            lr = int(cnt.get("last_row", 0))
            lc = int(cnt.get("last_col", 0))
            if lr <= 0 or lc <= 0:
                return []
            eff_range = f"A1:{_index_to_col(lc)}{lr}"
        matrix = WpsOnlineSheet.web_read_range(wps_sheet_obj=wps_sheet_obj, cell_range=eff_range, sheet_name=sheet_name)
        base_r, base_c = _parse_range_origin(eff_range)

        hits: list[dict[str, Any]] = []
        for r_off, row in enumerate(matrix or []):
            for c_off, val in enumerate(row):
                s = "" if val is None else str(val)
                if _match_text(s, keyword, match_mode or "contains", bool(case_sensitive)):
                    r_num = base_r + r_off
                    c_num = base_c + c_off
                    col_l = _index_to_col(c_num)
                    hits.append({
                        "cell": f"{col_l}{r_num}",
                        "row": r_num,
                        "col": c_num,
                        "col_letter": col_l,
                        "value": s,
                    })
        return hits

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "find_text", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "replace_text",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "cell_range",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "match_mode",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_MATCH_MODE_OPTIONS,
            ),
            atomicMg.param(
                "case_sensitive",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_replace_text(
        wps_sheet_obj: Any,
        find_text: str,
        replace_text: str,
        cell_range: str = "",
        match_mode: str = "contains",
        case_sensitive: bool = False,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """在WPS表格指定区域或全表中批量查找并替换文本。"""

        eff_range = cell_range.strip() if cell_range else ""
        if not eff_range:
            cnt = WpsOnlineSheet.web_get_row_col_count(wps_sheet_obj=wps_sheet_obj, sheet_name=sheet_name)
            lr = int(cnt.get("last_row", 0))
            lc = int(cnt.get("last_col", 0))
            if lr <= 0 or lc <= 0:
                return {"replaced_count": 0, "cells": []}
            eff_range = f"A1:{_index_to_col(lc)}{lr}"
        matrix = WpsOnlineSheet.web_read_range(wps_sheet_obj=wps_sheet_obj, cell_range=eff_range, sheet_name=sheet_name)
        base_r, base_c = _parse_range_origin(eff_range)

        mode = match_mode or "contains"
        changed_cells: list[str] = []
        flags = 0 if case_sensitive else re.IGNORECASE
        for r_off, row in enumerate(matrix or []):
            for c_off, val in enumerate(row):
                s = "" if val is None else str(val)
                if not _match_text(s, find_text, mode, bool(case_sensitive)):
                    continue
                if mode == "exact":
                    new_s = str(replace_text)
                elif mode == "regex":
                    new_s = re.sub(find_text, str(replace_text), s, flags=flags)
                else:
                    new_s = re.sub(re.escape(find_text), lambda _: str(replace_text), s, flags=flags)
                if new_s != s:
                    cell_ref = f"{_index_to_col(base_c + c_off)}{base_r + r_off}"
                    WpsOnlineSheet.web_write_cell(wps_sheet_obj=wps_sheet_obj, cell=cell_ref, value=new_s, sheet_name=sheet_name)
                    changed_cells.append(cell_ref)
        return {"replaced_count": len(changed_cells), "cells": changed_cells}

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "col", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "operator",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_FILTER_OP_OPTIONS,
            ),
            atomicMg.param(
                "value",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "has_header",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("matched_rows", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_filter_rows(
        wps_sheet_obj: Any,
        col: str,
        operator: str = "eq",
        value: str = "",
        has_header: bool = True,
        sheet_name: str = "",
    ) -> list[dict[str, Any]]:
        """按指定列条件筛选WPS表格行数据，返回匹配的行号与整行内容列表。"""

        cnt = WpsOnlineSheet.web_get_row_col_count(wps_sheet_obj=wps_sheet_obj, sheet_name=sheet_name)
        lr = int(cnt.get("last_row", 0))
        lc = int(cnt.get("last_col", 0))
        if lr <= 0 or lc <= 0:
            matrix = []
        else:
            matrix = WpsOnlineSheet.web_read_range(wps_sheet_obj=wps_sheet_obj, cell_range=f"A1:{_index_to_col(lc)}{lr}", sheet_name=sheet_name)

        col_idx = _col_to_index(col) - 1
        start_idx = 1 if has_header else 0
        matched: list[dict[str, Any]] = []
        for idx in range(start_idx, len(matrix)):
            row = matrix[idx]
            cell_v = row[col_idx] if col_idx < len(row) else ""
            if _eval_filter_op(cell_v, operator, value):
                matched.append({"row_index": idx + 1, "values": list(row)})
        return matched

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "col", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "operator",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_FILTER_OP_OPTIONS,
            ),
            atomicMg.param(
                "value",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "has_header",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_delete_rows_by_condition(
        wps_sheet_obj: Any,
        col: str,
        operator: str = "eq",
        value: str = "",
        has_header: bool = True,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """按指定列条件批量删除WPS表格匹配行（自动从下往上倒序删除避免行号错位）。"""
        matched = WpsOnlineSheet.web_filter_rows(
            wps_sheet_obj=wps_sheet_obj,
            col=col,
            operator=operator,
            value=value,
            has_header=has_header,
            sheet_name=sheet_name,
        )
        row_indices = sorted((int(item["row_index"]) for item in matched), reverse=True)
        for r_idx in row_indices:
            WpsOnlineSheet.web_delete_row_col(
                wps_sheet_obj=wps_sheet_obj,
                target_type="row",
                index=str(r_idx),
                count=1,
                sheet_name=sheet_name,
            )
        return {"deleted_count": len(row_indices), "deleted_rows": sorted(row_indices)}

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "file_path", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "cell_range",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "encoding",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_export_csv(
        wps_sheet_obj: Any,
        file_path: str,
        cell_range: str = "",
        sheet_name: str = "",
        encoding: str = "utf-8-sig",
    ) -> dict[str, Any]:
        """将WPS表格指定区域或整个工作表导出为本地 CSV 文件。"""
        import csv as _csv
        import pathlib as _pathlib

        eff_range = cell_range.strip() if cell_range else ""
        if not eff_range:
            cnt = WpsOnlineSheet.web_get_row_col_count(wps_sheet_obj=wps_sheet_obj, sheet_name=sheet_name)
            lr = int(cnt.get("last_row", 0))
            lc = int(cnt.get("last_col", 0))
            if lr <= 0 or lc <= 0:
                matrix = []
            else:
                eff_range = f"A1:{_index_to_col(lc)}{lr}"
                matrix = WpsOnlineSheet.web_read_range(wps_sheet_obj=wps_sheet_obj, cell_range=eff_range, sheet_name=sheet_name)
        else:
            matrix = WpsOnlineSheet.web_read_range(wps_sheet_obj=wps_sheet_obj, cell_range=eff_range, sheet_name=sheet_name)

        out_path = _pathlib.Path(str(file_path).strip())
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding=encoding or "utf-8-sig", newline="") as fp:
            writer = _csv.writer(fp)
            for row in matrix or []:
                writer.writerow(["" if c is None else str(c) for c in row])
        return {"file_path": str(out_path), "exported_rows": len(matrix or [])}

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "file_path", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "start_cell",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "import_mode",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_IMPORT_MODE_OPTIONS,
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "encoding",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_import_csv(
        wps_sheet_obj: Any,
        file_path: str,
        start_cell: str = "A1",
        import_mode: str = "overwrite",
        sheet_name: str = "",
        encoding: str = "utf-8-sig",
    ) -> dict[str, Any]:
        """将本地 CSV 文件批量导入WPS表格（支持指定起始单元格覆盖写入或末尾追加）。"""
        import csv as _csv
        import pathlib as _pathlib

        in_path = _pathlib.Path(str(file_path).strip())
        if not in_path.exists():
            raise FileNotFoundError(f"找不到待导入的 CSV 文件：{in_path}")
        with in_path.open("r", encoding=encoding or "utf-8-sig", newline="") as fp:
            rows = [list(r) for r in _csv.reader(fp)]
        if not rows:
            return {"imported_rows": 0, "import_mode": import_mode}
        if (import_mode or "overwrite").strip().lower() == "append":
            col_m = re.match(r"^([A-Z]+)", str(start_cell or "A1").strip().upper())
            start_col = col_m.group(1) if col_m else "A"
            res = WpsOnlineSheet.web_append_data(wps_sheet_obj=wps_sheet_obj, rows=rows, start_col=start_col, sheet_name=sheet_name)
            return {"imported_rows": len(rows), "import_mode": "append", **res}
        ref = _normalize_cell_ref(start_cell or "A1")
        m = re.match(r"^([A-Z]+)([0-9]+)$", ref)
        c1_idx = _col_to_index(m.group(1))
        r1 = int(m.group(2))
        max_cols = max((len(r) for r in rows), default=1)
        r2 = r1 + len(rows) - 1
        c2 = _index_to_col(c1_idx + max_cols - 1)
        target_range = f"{m.group(1)}{r1}:{c2}{r2}"
        written = WpsOnlineSheet.web_write_range(wps_sheet_obj=wps_sheet_obj, cell_range=target_range, values=rows, sheet_name=sheet_name)
        return {"imported_rows": written, "import_mode": "overwrite", "range": target_range}

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "cell_range", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "bg_color",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "font_color",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_set_cell_style(
        wps_sheet_obj: Any,
        cell_range: str,
        bg_color: str = "",
        font_color: str = "",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """设置WPS 表格指定区域单元格的背景色与字体颜色（支持 #RRGGBB 十六进制色值）。"""
        return dict(
            _invoke_bridge(
                wps_sheet_obj,
                "set_cell_style",
                {
                    "cell_range": cell_range.strip(),
                    "bg_color": bg_color.strip() if bg_color else "",
                    "font_color": font_color.strip() if font_color else "",
                    "sheet_name": sheet_name.strip() if sheet_name else "",
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "cell_range", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_merge_cells(
        wps_sheet_obj: Any,
        cell_range: str,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """合并WPS 表格指定单元格区域（如 A1:C2）。"""
        return dict(
            _invoke_bridge(
                wps_sheet_obj,
                "merge_cells",
                {
                    "cell_range": cell_range.strip(),
                    "sheet_name": sheet_name.strip() if sheet_name else "",
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "cell_range", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_unmerge_cells(
        wps_sheet_obj: Any,
        cell_range: str,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """取消合并WPS 表格指定单元格区域（如 A1:C2）。"""
        return dict(
            _invoke_bridge(
                wps_sheet_obj,
                "unmerge_cells",
                {
                    "cell_range": cell_range.strip(),
                    "sheet_name": sheet_name.strip() if sheet_name else "",
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "target_type",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_ROW_COL_TYPE_OPTIONS,
            ),
            atomicMg.param(
                "index", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "count",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_hide_row_col(
        wps_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """隐藏WPS 表格指定的行或列。"""
        n = max(1, int(count))
        if target_type == "col":
            c1_idx = _col_to_index(index)
            range_addr = f"{_index_to_col(c1_idx)}:{_index_to_col(c1_idx + n - 1)}"
        else:
            r1 = max(1, int(str(index).strip()))
            range_addr = f"{r1}:{r1 + n - 1}"
        return dict(_invoke_bridge(wps_sheet_obj, "hide_row_col", {"target_type": target_type, "range_addr": range_addr, "sheet_name": sheet_name.strip() if sheet_name else ""}))

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "target_type",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_ROW_COL_TYPE_OPTIONS,
            ),
            atomicMg.param(
                "index", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "count",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_show_row_col(
        wps_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """取消隐藏（显示）WPS 表格指定的行或列。"""
        n = max(1, int(count))
        if target_type == "col":
            c1_idx = _col_to_index(index)
            range_addr = f"{_index_to_col(c1_idx)}:{_index_to_col(c1_idx + n - 1)}"
        else:
            r1 = max(1, int(str(index).strip()))
            range_addr = f"{r1}:{r1 + n - 1}"
        return dict(_invoke_bridge(wps_sheet_obj, "show_row_col", {"target_type": target_type, "range_addr": range_addr, "sheet_name": sheet_name.strip() if sheet_name else ""}))

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "wps_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "target_type",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_ROW_COL_TYPE_OPTIONS,
            ),
            atomicMg.param(
                "index", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "size", types="Float", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "count",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_set_row_col_size(
        wps_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        size: float = 30,
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """设置WPS 表格指定行高或列宽。"""
        n = max(1, int(count))
        if target_type == "col":
            c1_idx = _col_to_index(index)
            range_addr = f"{_index_to_col(c1_idx)}:{_index_to_col(c1_idx + n - 1)}"
        else:
            r1 = max(1, int(str(index).strip()))
            range_addr = f"{r1}:{r1 + n - 1}"
        return dict(_invoke_bridge(wps_sheet_obj, "set_row_col_size", {"target_type": target_type, "range_addr": range_addr, "size": float(size), "sheet_name": sheet_name.strip() if sheet_name else ""}))
