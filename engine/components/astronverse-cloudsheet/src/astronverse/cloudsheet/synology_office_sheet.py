"""Synology Office Spreadsheet (群晖文档扩展) automation atomics for AstronRPA.

Architecture:
- Lifecycle: ``Browser Web Object / CDP Session`` (or offline in-memory mode when ``browser_obj`` is omitted)
  -> ``init_office`` (初始化 Synology Office) -> ``office_session`` -> 18 cell/range/sheet/clipboard commands.
- Page engine (Web API mode): Direct Main World JS bridge (``world="MAIN"`` via browser extension
  ``send_browser_extension(..., key="runJS", data={"code": ..., "world": "MAIN"})`` or CDP
  ``page.evaluate``) running inside the user's already-logged-in Synology Office Spreadsheet tab:
  - Installs ``window.__ASTRON_SYNO_SHEET_BRIDGE__`` with a unique ``bridge_token`` for disconnect
    detection and optional ``auto_reinit`` recovery.
  - Uses Synology Office's runtime spreadsheet model when available (``synology_web_api``), with
    automatic fallback to Synology Office DOM drivers (Name Box, Formula Bar, ``ClipboardEvent('paste')``
    TSV batch paste, and Sheet Tab Bar / bilingual EN+ZH context-menu drivers).
- Offline / local mode: When ``browser_obj`` is ``None``, maintains a full in-memory workbook session
  so workflows and unit tests work without a live browser.
"""

from __future__ import annotations

import copy
import csv
import io
import json
import re
import time
import uuid
from typing import Any

from astronverse.actionlib import (
    AtomicFormType,
    AtomicFormTypeMeta,
    AtomicLevel,
)
from astronverse.actionlib.atomic import atomicMg
from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

_INPUT_FORM = AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
_RESULT_FORM = AtomicFormTypeMeta(type=AtomicFormType.RESULT.value)
_SWITCH_FORM = AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value)

_CELL_RE = re.compile(r"^([A-Za-z]+)(\d+)$")
_SYNOLOGY_SESSIONS: dict[str, dict[str, Any]] = {}

_DISCONNECT_ERR = (
    "Synology Office 在线表格交互连接已断开（网页可能已刷新、跳转或尚未初始化），"
    "请重新执行「初始化 Synology Office」指令后再继续操作。"
)


def _col_letter_to_index(col_str: str) -> int:
    """Convert Excel column letter(s) (e.g. 'A' -> 1, 'AA' -> 27) to 1-based index."""
    idx = 0
    for ch in col_str.strip().upper():
        if not ("A" <= ch <= "Z"):
            raise ValueError(f"Invalid column reference: {col_str}")
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx


def _index_to_col_letter(col_idx: int) -> str:
    """Convert 1-based column index to Excel column letter(s)."""
    if col_idx < 1:
        raise ValueError(f"Column index must be >= 1, got {col_idx}")
    chars: list[str] = []
    n = col_idx
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


def _parse_cell_ref(cell_ref: str) -> tuple[int, int]:
    """Parse an A1 cell reference into 1-based ``(row, col)``."""
    m = _CELL_RE.match(str(cell_ref or "").strip())
    if not m:
        raise ValueError(f"Invalid cell reference '{cell_ref}'. Expected A1 notation like 'A1' or 'C5'.")
    return int(m.group(2)), _col_letter_to_index(m.group(1))


def _parse_range_ref(range_ref: str) -> tuple[int, int, int, int]:
    """Parse ``A1`` or ``A1:C5`` into 1-based inclusive ``(r1, c1, r2, c2)``."""
    text = str(range_ref or "").strip()
    if ":" in text:
        left, right = text.split(":", 1)
        r1, c1 = _parse_cell_ref(left)
        r2, c2 = _parse_cell_ref(right)
        return min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)
    r, c = _parse_cell_ref(text)
    return r, c, r, c


def _rows_to_tsv(values: list[list[Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter="\t", lineterminator="\n")
    for row in values:
        writer.writerow(["" if cell is None else str(cell) for cell in row])
    return buf.getvalue().rstrip("\n")


def _is_syno_web_obj(obj: Any) -> bool:
    return (
        isinstance(obj, dict)
        and obj.get("__type__") == "synology_web_sheet"
        and obj.get("mode") in ("browser_ext", "cdp")
    )


def _is_browser_ext_obj(obj: Any) -> bool:
    return obj is not None and hasattr(obj, "send_browser_extension") and hasattr(obj, "browser_type")


def _unwrap_ext_resp(resp: Any) -> Any:
    if isinstance(resp, dict) and "data" in resp and len(resp) <= 3 and "ok" not in resp:
        return resp["data"]
    return resp


def _eval_js_raw(target: Any, body_js: str, arg: Any = None) -> Any:
    """Execute an async JS function ``async (arg) => { ... }`` in the page's Main World."""
    arg_json = json.dumps(arg, ensure_ascii=False)
    if _is_syno_web_obj(target):
        if target.get("mode") == "browser_ext":
            target = target.get("browser_obj")
        else:
            target = target.get("session_id")

    if _is_browser_ext_obj(target):
        btype = getattr(target.browser_type, "value", target.browser_type)
        main_world_code = (
            f"const __arg = {arg_json};\n"
            f"const __fn = async (arg) => {{\n{body_js}\n}};\n"
            "return await __fn(__arg);\n"
        )
        resp = target.send_browser_extension(
            browser_type=btype,
            key="runJS",
            data={"code": main_world_code, "world": "MAIN"},
        )
        return _unwrap_ext_resp(resp)

    if isinstance(target, str) and target.strip():
        sess = _DEFAULT_MANAGER.get(target.strip())
        if sess is None:
            raise RuntimeError(f"找不到受控浏览器会话 ID: {target}")
        wrapped = f"async (arg) => {{\n{body_js}\n}}"
        return sess.page.evaluate(wrapped, arg)

    raise ValueError(
        "无效的网页对象：请传入「初始化 Synology Office」返回的已初始化对象，"
        "或浏览器指令返回的网页对象 / 受控浏览器会话 ID。"
    )


_SYNO_BRIDGE_INSTALL_JS = r"""
const token = arg.token;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function colLettersToZeroIdx(letters) {
  let n = 0;
  for (const ch of String(letters || '').toUpperCase()) {
    n = n * 26 + (ch.charCodeAt(0) - 64);
  }
  return Math.max(0, n - 1);
}

function zeroIdxToColLetters(idx) {
  let n = Math.max(0, Number(idx)) + 1;
  let out = '';
  while (n > 0) {
    const rem = (n - 1) % 26;
    out = String.fromCharCode(65 + rem) + out;
    n = Math.floor((n - 1) / 26);
  }
  return out;
}

function parseA1Range(rangeStr) {
  const raw = String(rangeStr || '').trim().toUpperCase();
  if (!raw) return null;
  const parts = raw.split(':');
  const parseCell = (c) => {
    const m = c.trim().match(/^([A-Z]+)([0-9]+)$/);
    if (!m) throw new Error('无效的单元格区域地址: ' + rangeStr);
    return { row: Math.max(0, parseInt(m[2], 10) - 1), col: colLettersToZeroIdx(m[1]) };
  };
  const p1 = parseCell(parts[0]);
  const p2 = parts.length > 1 ? parseCell(parts[1]) : p1;
  return {
    r1: Math.min(p1.row, p2.row),
    c1: Math.min(p1.col, p2.col),
    r2: Math.max(p1.row, p2.row),
    c2: Math.max(p1.col, p2.col),
  };
}

function getSynoRuntime() {
  try {
    const office = window.SYNO && window.SYNO.SDS && window.SYNO.SDS.Office;
    const win = office && typeof office.GetWindow === 'function' ? office.GetWindow() : null;
    const mgr = win && win.sheetmgr ? win.sheetmgr : null;
    const hot = mgr && mgr.hot ? mgr.hot : null;
    const db = hot && typeof hot.getDataBridge === 'function' ? hot.getDataBridge() : null;
    if (win && mgr && hot && db) {
      return { win, mgr, hot, db };
    }
  } catch (e) {}
  return null;
}

async function resolveSheetMeta(rt, sheetName) {
  const wb = await rt.db.getWorkbookDataView();
  const sheetsMap = (wb && wb.sheets) || {};
  const order = Array.isArray(wb && wb.order) && wb.order.length ? wb.order : Object.keys(sheetsMap);
  const target = String(sheetName || '').trim();
  if (!target) {
    const curId = (wb && wb.current) || rt.hot.sheetId || order[0] || 'sh_1';
    const curMeta = sheetsMap[curId] || {};
    return {
      sheetId: curId,
      title: String(curMeta.title || curId),
      wb,
      order,
      sheetsMap,
    };
  }
  let matchedId = null;
  for (const sid of order) {
    const meta = sheetsMap[sid] || {};
    if (String(meta.title || '') === target || sid === target) {
      matchedId = sid;
      break;
    }
  }
  if (!matchedId) {
    const names = order.map((sid) => String((sheetsMap[sid] && sheetsMap[sid].title) || sid));
    throw new Error(`找不到名为 "${target}" 的 Sheet 页（当前可用：${names.join(', ')}）。`);
  }
  return {
    sheetId: matchedId,
    title: String((sheetsMap[matchedId] && sheetsMap[matchedId].title) || matchedId),
    wb,
    order,
    sheetsMap,
  };
}

async function getUsedBounds(rt, sheetId) {
  const view = await rt.db.getSheetDataView(sheetId);
  const ws = (view && view.worksheet) || {};
  const cells = ws.cells || {};
  let maxRow = 0;
  let maxCol = 0;
  for (const rKey of Object.keys(cells)) {
    const rIdx = parseInt(rKey, 10);
    if (Number.isNaN(rIdx)) continue;
    const rowObj = cells[rKey];
    if (!rowObj || typeof rowObj !== 'object') continue;
    for (const cKey of Object.keys(rowObj)) {
      const cIdx = parseInt(cKey, 10);
      if (Number.isNaN(cIdx)) continue;
      const cell = rowObj[cKey];
      if (!cell) continue;
      const rawVal = cell.v;
      const rendered = cell.renderDesc && cell.renderDesc.v !== undefined ? String(cell.renderDesc.v) : '';
      const hasVal =
        (rawVal !== null && rawVal !== undefined && String(rawVal) !== '') ||
        rendered !== '';
      if (hasVal) {
        if (rIdx + 1 > maxRow) maxRow = rIdx + 1;
        if (cIdx + 1 > maxCol) maxCol = cIdx + 1;
      }
    }
  }
  return {
    row_count: maxRow,
    col_count: maxCol,
    grid_row_count: Number(ws.rowCount || 0),
    grid_col_count: Number(ws.colCount || 0),
  };
}

function fireMouseClick(el) {
  if (!el) return;
  const opts = { bubbles: true, cancelable: true, view: window, button: 0 };
  el.dispatchEvent(new MouseEvent('mousedown', opts));
  el.dispatchEvent(new MouseEvent('mouseup', opts));
  el.dispatchEvent(new MouseEvent('click', opts));
}

function getTabEntries() {
  const selectors = [
    '[class*="SimpleTabBar_tab-item-wrapper"]',
    '.syno-sheet-tab',
    '.sheet-tab-item',
    '[class*="sheet-tab"][role="tab"]',
    '[class*="tab-bar"] [role="tab"]',
  ];
  let tabs = [];
  for (const sel of selectors) {
    const found = Array.from(document.querySelectorAll(sel));
    if (found.length) { tabs = found; break; }
  }
  return tabs.map((el, idx) => {
    const name = (el.innerText || el.textContent || '').trim();
    const cls = String(el.className || '');
    const active =
      el.classList.contains('active') ||
      el.classList.contains('selected') ||
      el.classList.contains('x-tab-active') ||
      /active|selected/i.test(cls) ||
      el.getAttribute('aria-selected') === 'true';
    return { el, name, active, index: idx };
  }).filter((t) => t.name);
}

function resolveSheetTab(sheetName) {
  const entries = getTabEntries();
  const target = String(sheetName || '').trim();
  if (!target) {
    return entries.find((e) => e.active) || entries[0] || { el: null, name: 'Sheet1', active: true, index: 0 };
  }
  const found = entries.find((e) => e.name === target);
  if (!found) {
    throw new Error(`找不到名为 "${target}" 的 Sheet 页（当前可用：${entries.map((e) => e.name).join(', ')}）。`);
  }
  return found;
}

function selectRangeDom(cellRange) {
  const box =
    document.querySelector('input.syno-sheet-name-box') ||
    document.querySelector('input[class*="name-box"]') ||
    document.querySelector('input[aria-label*="Name Box"]') ||
    document.querySelector('input[data-testid*="name-box"]');
  if (!box) {
    throw new Error('未找到 Synology Office 名称框元素，请确认已打开 Synology Office 电子表格页面。');
  }
  box.focus();
  box.click();
  const proto = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');
  const val = String(cellRange || '').trim();
  if (proto && proto.set) proto.set.call(box, val);
  else box.value = val;
  box.dispatchEvent(new Event('input', { bubbles: true }));
  box.dispatchEvent(new Event('change', { bubbles: true }));
  box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
  box.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
  return true;
}

function getFormulaBarValue() {
  const el =
    document.querySelector('.syno-sheet-formula-input') ||
    document.querySelector('[class*="formula-bar"] input') ||
    document.querySelector('[class*="formula-bar"] textarea') ||
    document.querySelector('[class*="formula-bar"] [contenteditable="true"]');
  if (!el) return '';
  return el.tagName === 'INPUT' || el.tagName === 'TEXTAREA'
    ? String(el.value || '')
    : String(el.innerText || el.textContent || '');
}

function getEditorTarget() {
  return (
    document.querySelector('.syno-sh-copy-paste') ||
    document.querySelector('.syno-sheet-cell-editor') ||
    document.querySelector('[class*="cell-editor"]') ||
    document.querySelector('[contenteditable="true"]') ||
    document.activeElement ||
    document.body
  );
}

function findMenuItemByPatterns(patterns) {
  const items = Array.from(document.querySelectorAll('.x-menu-item, [role="menuitem"], .syno-menu-item, li'));
  for (const item of items) {
    const style = window.getComputedStyle(item);
    if (style.display === 'none' || style.visibility === 'hidden') continue;
    const text = (item.innerText || item.textContent || '').trim();
    if (!text) continue;
    for (const pat of patterns) {
      if (pat.test(text)) return item;
    }
  }
  return null;
}

function findAddSheetButton() {
  const direct =
    document.querySelector('.syno-sheet-add-btn') ||
    document.querySelector('[class*="add-sheet"]') ||
    document.querySelector('button[aria-label*="Add sheet"], button[title*="新增"], button[title*="Add"]');
  if (direct) return direct;
  const bar =
    document.querySelector('[class*="SimpleTabBar_tab-bar"]') ||
    document.querySelector('[class*="HandsonPanel_tab-bar"]') ||
    document.body;
  const candidates = Array.from(bar.querySelectorAll('button, em, span, div'));
  for (const el of candidates) {
    const txt = (el.innerText || el.textContent || '').trim();
    if (/^(新增|添加|\+|Add)$/i.test(txt)) {
      return el.closest('button') || el;
    }
  }
  return null;
}

const bridge = {
  token: token,
  initializedAt: Date.now(),
  clipboard: [],
  getEngine() {
    return getSynoRuntime() ? 'synology_web_api' : 'synology_web_dom';
  },
  async listSheetsInfo() {
    const rt = getSynoRuntime();
    if (rt) {
      const wb = await rt.db.getWorkbookDataView();
      const sheetsMap = (wb && wb.sheets) || {};
      const order = Array.isArray(wb && wb.order) && wb.order.length ? wb.order : Object.keys(sheetsMap);
      return order.map((sid, idx) => {
        const s = sheetsMap[sid] || {};
        return {
          index: idx,
          sheet_id: sid,
          name: String(s.title || sid),
          active: sid === (wb && wb.current),
          row_count: Number(s.rowCount || 0),
          col_count: Number(s.colCount || 0),
        };
      });
    }
    return getTabEntries().map((t) => ({
      index: t.index,
      name: t.name,
      active: t.active,
      row_count: 0,
      col_count: 0,
    }));
  },
  async listSheetNames() {
    const info = await this.listSheetsInfo();
    return info.map((s) => s.name);
  },
  async getActiveSheet() {
    const info = await this.listSheetsInfo();
    const active = info.find((s) => s.active) || info[0];
    return active ? active.name : 'Sheet1';
  },
  async switchSheet(sheetName) {
    const target = String(sheetName || '').trim();
    if (!target) return { ok: true, active_sheet: await this.getActiveSheet(), engine: this.getEngine() };
    const rt = getSynoRuntime();
    if (rt && typeof rt.mgr.setActiveSheet === 'function') {
      const meta = await resolveSheetMeta(rt, target);
      if (rt.hot.sheetId !== meta.sheetId) {
        await rt.mgr.setActiveSheet(meta.sheetId);
        await sleep(120);
      }
      return { ok: true, active_sheet: meta.title, sheet_id: meta.sheetId, engine: 'synology_web_api' };
    }
    const tab = resolveSheetTab(target);
    if (tab.el && !tab.active) {
      fireMouseClick(tab.el);
      await sleep(200);
    }
    return { ok: true, active_sheet: tab.name, engine: 'synology_web_dom' };
  },
  async readCell(cell, sheetName) {
    const rt = getSynoRuntime();
    if (rt) {
      const meta = await resolveSheetMeta(rt, sheetName);
      const rect = parseA1Range(cell);
      const rows = await rt.db.getRangeRenderedTexts(
        meta.sheetId,
        { row: rect.r1, col: rect.c1 },
        { row: rect.r1, col: rect.c1 }
      );
      const val = rows && rows[0] ? rows[0][0] : '';
      return val === null || val === undefined ? '' : val;
    }
    if (sheetName) await this.switchSheet(sheetName);
    selectRangeDom(cell);
    await sleep(90);
    return getFormulaBarValue();
  },
  async writeCell(cell, value, sheetName) {
    const tsv = value === null || value === undefined ? '' : String(value);
    const res = await this.writeRange(cell, [[value]], tsv, sheetName);
    return {
      ok: true,
      sheet_name: res.sheet_name,
      cell: String(cell || '').trim().toUpperCase(),
      value,
      engine: res.engine,
    };
  },
  async clearCells(cellRange, sheetName) {
    const rt = getSynoRuntime();
    if (rt) {
      const meta = await resolveSheetMeta(rt, sheetName);
      if (rt.hot.sheetId !== meta.sheetId && typeof rt.mgr.setActiveSheet === 'function') {
        await rt.mgr.setActiveSheet(meta.sheetId);
        await sleep(100);
      }
      let rect = parseA1Range(cellRange);
      if (!rect) {
        const bounds = await getUsedBounds(rt, meta.sheetId);
        if (bounds.row_count === 0 || bounds.col_count === 0) {
          return { ok: true, sheet_name: meta.title, cleared_cells: 0, engine: 'synology_web_api' };
        }
        rect = { r1: 0, c1: 0, r2: bounds.row_count - 1, c2: bounds.col_count - 1 };
      }
      rt.hot.selectCell(rect.r1, rect.c1, rect.r2, rect.c2);
      await sleep(50);
      if (typeof rt.mgr.removeValue === 'function') {
        await rt.mgr.removeValue();
      } else {
        const target = getEditorTarget();
        target.dispatchEvent(new KeyboardEvent('keydown', { key: 'Delete', code: 'Delete', keyCode: 46, which: 46, bubbles: true }));
      }
      if (typeof rt.mgr.scheduleSave === 'function') rt.mgr.scheduleSave();
      await sleep(100);
      const cleared = (rect.r2 - rect.r1 + 1) * (rect.c2 - rect.c1 + 1);
      return { ok: true, sheet_name: meta.title, cleared_cells: cleared, engine: 'synology_web_api' };
    }
    if (sheetName) await this.switchSheet(sheetName);
    if (cellRange) {
      selectRangeDom(cellRange);
      await sleep(90);
    }
    const target = getEditorTarget();
    target.dispatchEvent(new KeyboardEvent('keydown', { key: 'Delete', code: 'Delete', keyCode: 46, which: 46, bubbles: true }));
    target.dispatchEvent(new KeyboardEvent('keyup', { key: 'Delete', code: 'Delete', keyCode: 46, which: 46, bubbles: true }));
    await sleep(120);
    return { ok: true, sheet_name: sheetName || (await this.getActiveSheet()), cleared_cells: 0, engine: 'synology_web_dom' };
  },
  async getSheetData(cellRange, sheetName) {
    const rt = getSynoRuntime();
    if (rt) {
      const meta = await resolveSheetMeta(rt, sheetName);
      let rect = parseA1Range(cellRange);
      if (!rect) {
        const bounds = await getUsedBounds(rt, meta.sheetId);
        if (bounds.row_count === 0 || bounds.col_count === 0) return [];
        rect = { r1: 0, c1: 0, r2: bounds.row_count - 1, c2: bounds.col_count - 1 };
      }
      const rows = await rt.db.getRangeRenderedTexts(
        meta.sheetId,
        { row: rect.r1, col: rect.c1 },
        { row: rect.r2, col: rect.c2 }
      );
      return Array.isArray(rows) ? rows : [];
    }
    if (sheetName) await this.switchSheet(sheetName);
    const rect = parseA1Range(cellRange);
    if (!rect) return [];
    const out = [];
    for (let r = rect.r1; r <= rect.r2; r++) {
      const row = [];
      for (let c = rect.c1; c <= rect.c2; c++) {
        const ref = `${zeroIdxToColLetters(c)}${r + 1}`;
        selectRangeDom(ref);
        await sleep(30);
        row.push(getFormulaBarValue());
      }
      out.push(row);
    }
    return out;
  },
  async writeRange(startCell, matrix, tsv, sheetName) {
    const rt = getSynoRuntime();
    let written = 0;
    for (const r of matrix || []) written += Array.isArray(r) ? r.length : 0;
    if (rt) {
      const meta = await resolveSheetMeta(rt, sheetName);
      if (rt.hot.sheetId !== meta.sheetId && typeof rt.mgr.setActiveSheet === 'function') {
        await rt.mgr.setActiveSheet(meta.sheetId);
        await sleep(100);
      }
      const rect = parseA1Range(startCell || 'A1');
      rt.hot.selectCell(rect.r1, rect.c1, rect.r1, rect.c1);
      await sleep(50);
      const dt = typeof DataTransfer !== 'undefined' ? new DataTransfer() : null;
      if (dt) dt.setData('text/plain', String(tsv ?? ''));
      let pasted = false;
      try {
        const cp = typeof rt.hot.getPlugin === 'function' ? rt.hot.getPlugin('synoCopyPaste') : null;
        const proxy = cp && typeof cp.getProxy === 'function' ? cp.getProxy() : null;
        if (proxy && typeof proxy.handleDataTransfer === 'function' && dt) {
          await proxy.handleDataTransfer(dt);
          pasted = true;
        }
      } catch (e) {}
      if (!pasted && dt) {
        const target = getEditorTarget();
        const ev = new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true });
        target.dispatchEvent(ev);
      }
      if (typeof rt.mgr.scheduleSave === 'function') rt.mgr.scheduleSave();
      await sleep(120);
      return {
        ok: true,
        sheet_name: meta.title,
        rows: (matrix || []).length,
        written_cells: written,
        engine: 'synology_web_api',
      };
    }
    if (sheetName) await this.switchSheet(sheetName);
    selectRangeDom(startCell || 'A1');
    await sleep(100);
    if (navigator.clipboard && navigator.clipboard.writeText) {
      try { await navigator.clipboard.writeText(tsv); } catch (e) {}
    }
    const target = getEditorTarget();
    const dt = typeof DataTransfer !== 'undefined' ? new DataTransfer() : null;
    if (dt) {
      dt.setData('text/plain', tsv);
      const ev = new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true });
      target.dispatchEvent(ev);
    }
    await sleep(250);
    return {
      ok: true,
      sheet_name: sheetName || (await this.getActiveSheet()),
      rows: (matrix || []).length,
      written_cells: written,
      engine: 'synology_web_dom',
    };
  },
  async getRowColCount(sheetName) {
    const rt = getSynoRuntime();
    if (rt) {
      const meta = await resolveSheetMeta(rt, sheetName);
      const bounds = await getUsedBounds(rt, meta.sheetId);
      return {
        ok: true,
        sheet_name: meta.title,
        row_count: bounds.row_count,
        col_count: bounds.col_count,
        grid_row_count: bounds.grid_row_count,
        grid_col_count: bounds.grid_col_count,
        engine: 'synology_web_api',
      };
    }
    if (sheetName) await this.switchSheet(sheetName);
    const sname = sheetName || (await this.getActiveSheet());
    const info = (await this.listSheetsInfo()).find((s) => s.name === sname);
    return {
      ok: true,
      sheet_name: sname,
      row_count: Number((info && info.row_count) || 0),
      col_count: Number((info && info.col_count) || 0),
      engine: 'synology_web_dom',
    };
  },
  async addSheet(sheetName, activate) {
    const addBtn = findAddSheetButton();
    if (!addBtn) throw new Error('未找到 Synology Office 新增工作表按钮。');
    const before = new Set(await this.listSheetNames());
    fireMouseClick(addBtn);
    await sleep(300);
    const afterNames = await this.listSheetNames();
    const created = afterNames.find((n) => !before.has(n)) || (await this.getActiveSheet());
    if (sheetName && created && sheetName !== created) {
      await this.renameSheet(created, sheetName);
      return {
        ok: true,
        sheet_name: sheetName,
        active_sheet: await this.getActiveSheet(),
        sheets: await this.listSheetNames(),
        engine: this.getEngine(),
      };
    }
    return {
      ok: true,
      sheet_name: created || sheetName,
      active_sheet: await this.getActiveSheet(),
      sheets: await this.listSheetNames(),
      engine: this.getEngine(),
    };
  },
  async renameSheet(oldName, newName) {
    const targetNew = String(newName || '').trim();
    if (!targetNew) throw new Error('new_name must not be empty.');
    const tab = resolveSheetTab(oldName);
    if (tab.el) {
      tab.el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, button: 2 }));
      await sleep(160);
      const item = findMenuItemByPatterns([/^Rename$/i, /^重命名$/]);
      if (item) { fireMouseClick(item); await sleep(140); }
      const input = tab.el.querySelector('input') || document.activeElement;
      if (input && input.tagName === 'INPUT') {
        const proto = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');
        if (proto && proto.set) proto.set.call(input, targetNew);
        else input.value = targetNew;
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));
        await sleep(180);
      }
    }
    return {
      ok: true,
      old_name: oldName || tab.name,
      new_name: targetNew,
      active_sheet: await this.getActiveSheet(),
      engine: this.getEngine(),
    };
  },
  async deleteSheet(sheetName) {
    const tab = resolveSheetTab(sheetName);
    if (tab.el) {
      tab.el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, button: 2 }));
      await sleep(160);
      const item = findMenuItemByPatterns([/^Delete$/i, /^删除$/]);
      if (item) { fireMouseClick(item); await sleep(180); }
      const okBtn = Array.from(document.querySelectorAll('button')).find((b) => /^(OK|确定|删除)$/i.test((b.innerText || '').trim()));
      if (okBtn) { fireMouseClick(okBtn); await sleep(180); }
    }
    return {
      ok: true,
      deleted_sheet: tab.name,
      active_sheet: await this.getActiveSheet(),
      sheets: await this.listSheetNames(),
      engine: this.getEngine(),
    };
  },
  async duplicateSheet(sourceSheet, newSheetName, activate) {
    const src = sourceSheet || (await this.getActiveSheet());
    const tab = resolveSheetTab(src);
    const before = new Set(await this.listSheetNames());
    if (tab.el) {
      tab.el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, button: 2 }));
      await sleep(160);
      const item = findMenuItemByPatterns([/^Duplicate$/i, /^Copy/i, /^复制/, /^拷贝/]);
      if (item) { fireMouseClick(item); await sleep(260); }
    }
    const created = (await this.listSheetNames()).find((n) => !before.has(n)) || `${src}_copy`;
    if (newSheetName && created && newSheetName !== created) {
      await this.renameSheet(created, newSheetName);
      return {
        ok: true,
        source_sheet: src,
        new_sheet_name: newSheetName,
        active_sheet: await this.getActiveSheet(),
        engine: this.getEngine(),
      };
    }
    return {
      ok: true,
      source_sheet: src,
      new_sheet_name: created,
      active_sheet: await this.getActiveSheet(),
      engine: this.getEngine(),
    };
  },
};

window.__ASTRON_SYNO_SHEET_BRIDGE__ = bridge;
return {
  ok: true,
  token: token,
  url: String(window.location ? window.location.href : ''),
  engine: bridge.getEngine(),
  sheets: await bridge.listSheetNames(),
  active_sheet: await bridge.getActiveSheet(),
};
"""


def _invoke_bridge(
    office_session: Any,
    action: str,
    payload: dict[str, Any] | None = None,
) -> Any:
    """Invoke an action on the Main World Synology Office JS bridge with disconnect recovery."""
    if not _is_syno_web_obj(office_session):
        office_session = SynologyOfficeSheet.init_office(browser_obj=office_session)

    expected_token = office_session.get("bridge_token", "")
    call_js = r"""
const b = window.__ASTRON_SYNO_SHEET_BRIDGE__;
if (!b || (arg.expected_token && b.token !== arg.expected_token)) {
  return { __disconnected__: true };
}
const p = arg.payload || {};
const act = arg.action;
if (act === 'ping') {
  return {
    connected: true,
    engine: b.getEngine(),
    url: String(window.location ? window.location.href : ''),
    active_sheet: await b.getActiveSheet(),
    sheets: await b.listSheetNames(),
  };
}
if (act === 'read_cell') return { ok: true, data: await b.readCell(p.cell, p.sheet_name) };
if (act === 'write_cell') return { ok: true, data: await b.writeCell(p.cell, p.value, p.sheet_name) };
if (act === 'clear_cells') return { ok: true, data: await b.clearCells(p.cell_range, p.sheet_name) };
if (act === 'get_sheet_data') return { ok: true, data: await b.getSheetData(p.cell_range, p.sheet_name) };
if (act === 'set_sheet_data') return { ok: true, data: await b.writeRange(p.start_cell, p.matrix, p.tsv, p.sheet_name) };
if (act === 'get_row_col_count') return { ok: true, data: await b.getRowColCount(p.sheet_name) };
if (act === 'list_sheets') return { ok: true, data: await b.listSheetsInfo() };
if (act === 'add_sheet') return { ok: true, data: await b.addSheet(p.sheet_name, p.activate) };
if (act === 'switch_sheet') return { ok: true, data: await b.switchSheet(p.sheet_name) };
if (act === 'delete_sheet') return { ok: true, data: await b.deleteSheet(p.sheet_name) };
if (act === 'rename_sheet') return { ok: true, data: await b.renameSheet(p.old_name, p.new_name) };
if (act === 'duplicate_sheet') return { ok: true, data: await b.duplicateSheet(p.source_sheet, p.new_sheet_name, p.activate) };
throw new Error('Unknown Synology Office bridge action: ' + act);
"""
    res = _eval_js_raw(
        office_session,
        call_js,
        {"expected_token": expected_token, "action": action, "payload": payload or {}},
    )

    if isinstance(res, dict) and res.get("__disconnected__"):
        if office_session.get("auto_reinit"):
            refreshed = SynologyOfficeSheet.init_office(
                url=office_session.get("url", ""),
                sheet_name=office_session.get("active_sheet", "Sheet1"),
                browser_obj=office_session,
            )
            office_session.update(refreshed)
            res = _eval_js_raw(
                office_session,
                call_js,
                {
                    "expected_token": office_session["bridge_token"],
                    "action": action,
                    "payload": payload or {},
                },
            )
        else:
            raise RuntimeError(_DISCONNECT_ERR)

    if isinstance(res, dict) and "data" in res and res.get("ok"):
        return res["data"]
    return res


def _is_web_target(session: Any) -> bool:
    if _is_syno_web_obj(session) or _is_browser_ext_obj(session):
        return True
    if isinstance(session, str) and session.strip() and session not in _SYNOLOGY_SESSIONS:
        return True
    return False


def _resolve_memory_session(session: Any) -> dict[str, Any]:
    """Resolve an in-memory Synology Office session dict or session_id string."""
    if isinstance(session, dict):
        sid = session.get("session_id")
        if sid and sid in _SYNOLOGY_SESSIONS:
            return _SYNOLOGY_SESSIONS[sid]
        if "sheets" in session and isinstance(session["sheets"], dict):
            return session
    if isinstance(session, str) and session in _SYNOLOGY_SESSIONS:
        return _SYNOLOGY_SESSIONS[session]
    raise ValueError("Invalid Synology Office session. Call SynologyOfficeSheet.init_office first.")


def _get_sheet_grid(state: dict[str, Any], sheet_name: str = "") -> tuple[str, dict[tuple[int, int], Any]]:
    name = str(sheet_name or "").strip() or state["active_sheet"]
    if name not in state["sheets"]:
        raise KeyError(f"Sheet '{name}' does not exist in Synology Office workbook.")
    return name, state["sheets"][name]


def _grid_dimensions(grid: dict[tuple[int, int], Any]) -> tuple[int, int]:
    if not grid:
        return 0, 0
    max_r = max(r for r, _ in grid.keys())
    max_c = max(c for _, c in grid.keys())
    return max_r, max_c


class SynologyOfficeSheet:
    """Synology Office Spreadsheet (群晖文档扩展) atomics."""

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("url", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "browser_obj",
                types="Any",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "initial_data",
                types="List",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("office_session", types="Dict", formType=_RESULT_FORM)],
    )
    def init_office(
        url: str = "",
        sheet_name: str = "Sheet1",
        browser_obj: Any = None,
        initial_data: list[list[Any]] | None = None,
        auto_reinit: bool = False,
    ) -> dict[str, Any]:
        """Initialize a Synology Office Spreadsheet session (Web API Main World bridge or in-memory fallback)."""
        # Web API mode: browser extension object, CDP session_id string, or existing web session
        if browser_obj is not None and (
            _is_syno_web_obj(browser_obj)
            or _is_browser_ext_obj(browser_obj)
            or (isinstance(browser_obj, str) and browser_obj.strip())
        ):
            underlying = browser_obj
            if _is_syno_web_obj(browser_obj):
                underlying = (
                    browser_obj.get("browser_obj")
                    if browser_obj.get("mode") == "browser_ext"
                    else browser_obj.get("session_id")
                )
            mode = "browser_ext" if _is_browser_ext_obj(underlying) else "cdp"
            token = f"syno_bridge_{uuid.uuid4().hex[:16]}"
            info = _eval_js_raw(underlying, _SYNO_BRIDGE_INSTALL_JS, {"token": token})
            if not isinstance(info, dict) or not info.get("ok"):
                raise RuntimeError(
                    "Synology Office 初始化失败：未能向当前网页注入交互桥接脚本，请确认已打开 Synology Office 表格页面。"
                )
            return {
                "ok": True,
                "__type__": "synology_web_sheet",
                "bridge_token": token,
                "mode": mode,
                "browser_obj": underlying if mode == "browser_ext" else None,
                "session_id": str(underlying) if mode == "cdp" else f"syno_{uuid.uuid4().hex[:12]}",
                "url": str(info.get("url") or url or "").strip(),
                "engine": str(info.get("engine", "synology_web_dom")),
                "sheets": list(info.get("sheets") or []),
                "active_sheet": str(info.get("active_sheet") or sheet_name or "Sheet1"),
                "auto_reinit": bool(auto_reinit),
                "initialized_at": time.time(),
            }

        # Offline / in-memory fallback mode
        sid = f"syno_{uuid.uuid4().hex[:12]}"
        active = str(sheet_name or "Sheet1").strip() or "Sheet1"
        grid: dict[tuple[int, int], Any] = {}
        if initial_data:
            for r_idx, row in enumerate(initial_data, start=1):
                if isinstance(row, list):
                    for c_idx, val in enumerate(row, start=1):
                        if val is not None and val != "":
                            grid[(r_idx, c_idx)] = val
        state: dict[str, Any] = {
            "session_id": sid,
            "mode": "memory",
            "url": str(url or "").strip(),
            "browser_obj": None,
            "active_sheet": active,
            "sheet_order": [active],
            "sheets": {active: grid},
            "clipboard": [],
        }
        _SYNOLOGY_SESSIONS[sid] = state
        return {
            "ok": True,
            "__type__": "synology_web_sheet",
            "mode": "memory",
            "session_id": sid,
            "url": state["url"],
            "active_sheet": active,
            "sheets": list(state["sheet_order"]),
        }

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell", types="Str", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("value", types="Any", formType=_RESULT_FORM)],
    )
    def read_cell(office_session: Any, cell: str, sheet_name: str = "") -> Any:
        """Read a single cell value (e.g. ``A1``) from a Synology Office sheet."""
        r, c = _parse_cell_ref(cell)
        if _is_web_target(office_session):
            return _invoke_bridge(
                office_session,
                "read_cell",
                {"cell": str(cell).strip().upper(), "sheet_name": str(sheet_name or "").strip()},
            )
        state = _resolve_memory_session(office_session)
        _, grid = _get_sheet_grid(state, sheet_name)
        return grid.get((r, c), "")

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell", types="Str", formType=_INPUT_FORM),
            atomicMg.param("value", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def write_cell(office_session: Any, cell: str, value: Any, sheet_name: str = "") -> dict[str, Any]:
        """Write a value to a single cell (e.g. ``B2``) in a Synology Office sheet."""
        r, c = _parse_cell_ref(cell)
        if _is_web_target(office_session):
            return dict(
                _invoke_bridge(
                    office_session,
                    "write_cell",
                    {
                        "cell": str(cell).strip().upper(),
                        "value": value,
                        "sheet_name": str(sheet_name or "").strip(),
                    },
                )
            )
        state = _resolve_memory_session(office_session)
        sname, grid = _get_sheet_grid(state, sheet_name)
        if value is None or value == "":
            grid.pop((r, c), None)
        else:
            grid[(r, c)] = value
        return {"ok": True, "sheet_name": sname, "cell": cell.upper(), "value": value}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_range", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def clear_cells(office_session: Any, cell_range: str = "", sheet_name: str = "") -> dict[str, Any]:
        """Clear a single cell, A1 range (e.g. ``A1:C5``), or entire sheet when ``cell_range`` is empty."""
        if _is_web_target(office_session):
            return dict(
                _invoke_bridge(
                    office_session,
                    "clear_cells",
                    {"cell_range": str(cell_range or "").strip(), "sheet_name": str(sheet_name or "").strip()},
                )
            )
        state = _resolve_memory_session(office_session)
        sname, grid = _get_sheet_grid(state, sheet_name)
        cleared = 0
        if not str(cell_range or "").strip():
            cleared = len(grid)
            grid.clear()
        else:
            r1, c1, r2, c2 = _parse_range_ref(cell_range)
            for key in [k for k in grid.keys() if r1 <= k[0] <= r2 and c1 <= k[1] <= c2]:
                del grid[key]
                cleared += 1
        return {"ok": True, "sheet_name": sname, "cleared_cells": cleared}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_range", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("data", types="List", formType=_RESULT_FORM)],
    )
    def get_sheet_data(office_session: Any, cell_range: str = "", sheet_name: str = "") -> list[list[Any]]:
        """Read a 2D matrix from ``cell_range`` or the entire used range of a Synology Office sheet."""
        if _is_web_target(office_session):
            raw = _invoke_bridge(
                office_session,
                "get_sheet_data",
                {"cell_range": str(cell_range or "").strip(), "sheet_name": str(sheet_name or "").strip()},
            )
            return list(raw) if isinstance(raw, list) else []
        state = _resolve_memory_session(office_session)
        _, grid = _get_sheet_grid(state, sheet_name)
        if str(cell_range or "").strip():
            r1, c1, r2, c2 = _parse_range_ref(cell_range)
        else:
            max_r, max_c = _grid_dimensions(grid)
            if max_r == 0 or max_c == 0:
                return []
            r1, c1, r2, c2 = 1, 1, max_r, max_c
        return [[grid.get((r, c), "") for c in range(c1, c2 + 1)] for r in range(r1, r2 + 1)]

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("data", types="List", formType=_INPUT_FORM),
            atomicMg.param("start_cell", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("clear_existing", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def set_sheet_data(
        office_session: Any,
        data: list[Any],
        start_cell: str = "A1",
        clear_existing: bool = False,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Write a 2D table matrix starting at ``start_cell`` (optionally clearing existing data first)."""
        sr, sc = _parse_cell_ref(start_cell or "A1")
        matrix = data if (data and isinstance(data[0], list)) else ([data] if data else [])
        if _is_web_target(office_session):
            if clear_existing:
                SynologyOfficeSheet.clear_cells(office_session, cell_range="", sheet_name=sheet_name)
            return dict(
                _invoke_bridge(
                    office_session,
                    "set_sheet_data",
                    {
                        "start_cell": str(start_cell or "A1").strip().upper(),
                        "matrix": matrix,
                        "tsv": _rows_to_tsv(matrix),
                        "sheet_name": str(sheet_name or "").strip(),
                    },
                )
            )
        state = _resolve_memory_session(office_session)
        sname, grid = _get_sheet_grid(state, sheet_name)
        if clear_existing:
            grid.clear()
        written = 0
        for r_off, row in enumerate(matrix):
            for c_off, val in enumerate(row):
                pos = (sr + r_off, sc + c_off)
                if val is None or val == "":
                    grid.pop(pos, None)
                else:
                    grid[pos] = val
                written += 1
        return {"ok": True, "sheet_name": sname, "rows": len(matrix), "written_cells": written}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_values", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def batch_write_cells(
        office_session: Any,
        cell_values: dict[str, Any] | list[dict[str, Any]],
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Batch write multiple cells given a ``{"A1": val, ...}`` dict or ``[{"cell": "A1", "value": val}]`` list."""
        pairs: list[tuple[str, Any]] = []
        if isinstance(cell_values, dict):
            pairs = list(cell_values.items())
        elif isinstance(cell_values, list):
            for item in cell_values:
                if isinstance(item, dict) and "cell" in item:
                    pairs.append((str(item["cell"]), item.get("value", "")))
        if _is_web_target(office_session):
            for ref, val in pairs:
                SynologyOfficeSheet.write_cell(office_session, cell=ref, value=val, sheet_name=sheet_name)
            return {"ok": True, "sheet_name": str(sheet_name or "").strip(), "updated_cells": len(pairs)}
        state = _resolve_memory_session(office_session)
        sname, grid = _get_sheet_grid(state, sheet_name)
        for ref, val in pairs:
            r, c = _parse_cell_ref(ref)
            if val is None or val == "":
                grid.pop((r, c), None)
            else:
                grid[(r, c)] = val
        return {"ok": True, "sheet_name": sname, "updated_cells": len(pairs)}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("dimensions", types="Dict", formType=_RESULT_FORM)],
    )
    def get_row_col_count(office_session: Any, sheet_name: str = "") -> dict[str, Any]:
        """Return total used rows and columns of the active or specified Synology Office sheet."""
        if _is_web_target(office_session):
            return dict(
                _invoke_bridge(
                    office_session,
                    "get_row_col_count",
                    {"sheet_name": str(sheet_name or "").strip()},
                )
            )
        state = _resolve_memory_session(office_session)
        sname, grid = _get_sheet_grid(state, sheet_name)
        rows, cols = _grid_dimensions(grid)
        return {"ok": True, "sheet_name": sname, "row_count": rows, "col_count": cols}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[atomicMg.param("office_session", types="Any", formType=_INPUT_FORM)],
        outputList=[atomicMg.param("sheets_info", types="List", formType=_RESULT_FORM)],
    )
    def list_sheets(office_session: Any) -> list[dict[str, Any]]:
        """List metadata (index, name, active flag, row_count, col_count) for all sheets."""
        if _is_web_target(office_session):
            raw = _invoke_bridge(office_session, "list_sheets", {})
            return list(raw) if isinstance(raw, list) else []
        state = _resolve_memory_session(office_session)
        out: list[dict[str, Any]] = []
        for idx, name in enumerate(state["sheet_order"]):
            rows, cols = _grid_dimensions(state["sheets"][name])
            out.append(
                {
                    "index": idx,
                    "name": name,
                    "active": name == state["active_sheet"],
                    "row_count": rows,
                    "col_count": cols,
                }
            )
        return out

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("rows_data", types="List", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def append_rows(office_session: Any, rows_data: list[Any], sheet_name: str = "") -> dict[str, Any]:
        """Append one row (1D list) or multiple rows (2D list) after the last used row."""
        matrix = rows_data if (rows_data and isinstance(rows_data[0], list)) else ([rows_data] if rows_data else [])
        if _is_web_target(office_session):
            dim = SynologyOfficeSheet.get_row_col_count(office_session, sheet_name=sheet_name)
            start_row = int(dim.get("row_count", 0)) + 1
            if matrix:
                SynologyOfficeSheet.set_sheet_data(
                    office_session,
                    data=matrix,
                    start_cell=f"A{start_row}",
                    clear_existing=False,
                    sheet_name=sheet_name,
                )
            return {
                "ok": True,
                "sheet_name": dim.get("sheet_name", str(sheet_name or "").strip()),
                "start_row": start_row,
                "appended_rows": len(matrix),
            }
        state = _resolve_memory_session(office_session)
        sname, grid = _get_sheet_grid(state, sheet_name)
        max_r, _ = _grid_dimensions(grid)
        start_row = max_r + 1
        for r_off, row in enumerate(matrix):
            for c_idx, val in enumerate(row, start=1):
                if val is not None and val != "":
                    grid[(start_row + r_off, c_idx)] = val
        return {
            "ok": True,
            "sheet_name": sname,
            "start_row": start_row,
            "appended_rows": len(matrix),
        }

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("activate", types="Bool", required=False, formType=_SWITCH_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def add_sheet(
        office_session: Any,
        sheet_name: str = "",
        activate: bool = True,
    ) -> dict[str, Any]:
        """Add a new worksheet to the Synology Office workbook."""
        if _is_web_target(office_session):
            return dict(
                _invoke_bridge(
                    office_session,
                    "add_sheet",
                    {"sheet_name": str(sheet_name or "").strip(), "activate": bool(activate)},
                )
            )
        state = _resolve_memory_session(office_session)
        name = str(sheet_name or "").strip()
        if not name:
            n = len(state["sheet_order"]) + 1
            while f"Sheet{n}" in state["sheets"]:
                n += 1
            name = f"Sheet{n}"
        if name in state["sheets"]:
            raise ValueError(f"Sheet '{name}' already exists.")
        state["sheets"][name] = {}
        state["sheet_order"].append(name)
        if activate:
            state["active_sheet"] = name
        return {
            "ok": True,
            "sheet_name": name,
            "active_sheet": state["active_sheet"],
            "sheets": list(state["sheet_order"]),
        }

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def switch_sheet(office_session: Any, sheet_name: str) -> dict[str, Any]:
        """Switch the active worksheet to ``sheet_name``."""
        if _is_web_target(office_session):
            return dict(
                _invoke_bridge(
                    office_session,
                    "switch_sheet",
                    {"sheet_name": str(sheet_name or "").strip()},
                )
            )
        state = _resolve_memory_session(office_session)
        name = str(sheet_name or "").strip()
        if name not in state["sheets"]:
            raise KeyError(f"Sheet '{name}' does not exist.")
        state["active_sheet"] = name
        return {"ok": True, "active_sheet": name}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def delete_sheet(office_session: Any, sheet_name: str) -> dict[str, Any]:
        """Delete a worksheet by name (cannot delete the last remaining sheet)."""
        if _is_web_target(office_session):
            return dict(
                _invoke_bridge(
                    office_session,
                    "delete_sheet",
                    {"sheet_name": str(sheet_name or "").strip()},
                )
            )
        state = _resolve_memory_session(office_session)
        name = str(sheet_name or "").strip()
        if name not in state["sheets"]:
            raise KeyError(f"Sheet '{name}' does not exist.")
        if len(state["sheet_order"]) <= 1:
            raise ValueError("Cannot delete the last remaining sheet in a workbook.")
        del state["sheets"][name]
        state["sheet_order"].remove(name)
        if state["active_sheet"] == name:
            state["active_sheet"] = state["sheet_order"][0]
        return {
            "ok": True,
            "deleted_sheet": name,
            "active_sheet": state["active_sheet"],
            "sheets": list(state["sheet_order"]),
        }

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("new_name", types="Str", formType=_INPUT_FORM),
            atomicMg.param("old_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def rename_sheet(office_session: Any, new_name: str, old_name: str = "") -> dict[str, Any]:
        """Rename the active or specified worksheet to ``new_name``."""
        if _is_web_target(office_session):
            return dict(
                _invoke_bridge(
                    office_session,
                    "rename_sheet",
                    {"old_name": str(old_name or "").strip(), "new_name": str(new_name or "").strip()},
                )
            )
        state = _resolve_memory_session(office_session)
        src = str(old_name or "").strip() or state["active_sheet"]
        dst = str(new_name or "").strip()
        if not dst:
            raise ValueError("new_name must not be empty.")
        if src not in state["sheets"]:
            raise KeyError(f"Sheet '{src}' does not exist.")
        if dst in state["sheets"] and dst != src:
            raise ValueError(f"Sheet '{dst}' already exists.")
        if dst != src:
            state["sheets"][dst] = state["sheets"].pop(src)
            idx = state["sheet_order"].index(src)
            state["sheet_order"][idx] = dst
            if state["active_sheet"] == src:
                state["active_sheet"] = dst
        return {"ok": True, "old_name": src, "new_name": dst, "active_sheet": state["active_sheet"]}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("source_sheet", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("new_sheet_name", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("activate", types="Bool", required=False, formType=_SWITCH_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def duplicate_sheet(
        office_session: Any,
        source_sheet: str = "",
        new_sheet_name: str = "",
        activate: bool = True,
    ) -> dict[str, Any]:
        """Duplicate an existing worksheet into a new sheet."""
        if _is_web_target(office_session):
            return dict(
                _invoke_bridge(
                    office_session,
                    "duplicate_sheet",
                    {
                        "source_sheet": str(source_sheet or "").strip(),
                        "new_sheet_name": str(new_sheet_name or "").strip(),
                        "activate": bool(activate),
                    },
                )
            )
        state = _resolve_memory_session(office_session)
        src_name, src_grid = _get_sheet_grid(state, source_sheet)
        dst_name = str(new_sheet_name or "").strip()
        if not dst_name:
            base = f"{src_name}_copy"
            dst_name = base
            i = 2
            while dst_name in state["sheets"]:
                dst_name = f"{base}_{i}"
                i += 1
        if dst_name in state["sheets"]:
            raise ValueError(f"Sheet '{dst_name}' already exists.")
        state["sheets"][dst_name] = copy.deepcopy(src_grid)
        state["sheet_order"].append(dst_name)
        if activate:
            state["active_sheet"] = dst_name
        return {
            "ok": True,
            "source_sheet": src_name,
            "new_sheet_name": dst_name,
            "active_sheet": state["active_sheet"],
        }

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_range", types="Str", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def copy_cells(office_session: Any, cell_range: str, sheet_name: str = "") -> dict[str, Any]:
        """Copy cell range values into the Synology Office session clipboard buffer."""
        if _is_web_target(office_session):
            data = SynologyOfficeSheet.get_sheet_data(office_session, cell_range=cell_range, sheet_name=sheet_name)
            if isinstance(office_session, dict):
                office_session["_clipboard"] = copy.deepcopy(data)
            return {
                "ok": True,
                "sheet_name": str(sheet_name or "").strip(),
                "cell_range": cell_range,
                "data": data,
            }
        state = _resolve_memory_session(office_session)
        sname, _ = _get_sheet_grid(state, sheet_name)
        data = SynologyOfficeSheet.get_sheet_data(state, cell_range=cell_range, sheet_name=sname)
        state["clipboard"] = copy.deepcopy(data)
        return {"ok": True, "sheet_name": sname, "cell_range": cell_range, "data": data}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("target_cell", types="Str", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def paste_cells(office_session: Any, target_cell: str, sheet_name: str = "") -> dict[str, Any]:
        """Paste previously copied cell range data starting at ``target_cell``."""
        if _is_web_target(office_session):
            clip = office_session.get("_clipboard") if isinstance(office_session, dict) else []
            if not clip:
                return {
                    "ok": True,
                    "sheet_name": str(sheet_name or "").strip(),
                    "target_cell": target_cell,
                    "pasted_cells": 0,
                }
            res = SynologyOfficeSheet.set_sheet_data(
                office_session,
                data=clip,
                start_cell=target_cell,
                clear_existing=False,
                sheet_name=sheet_name,
            )
            return {
                "ok": True,
                "sheet_name": str(sheet_name or "").strip(),
                "target_cell": target_cell,
                "pasted_cells": int(res.get("written_cells", 0)),
            }
        state = _resolve_memory_session(office_session)
        sname, _ = _get_sheet_grid(state, sheet_name)
        clip = state.get("clipboard") or []
        if not clip:
            return {"ok": True, "sheet_name": sname, "target_cell": target_cell, "pasted_cells": 0}
        res = SynologyOfficeSheet.set_sheet_data(
            state,
            data=clip,
            start_cell=target_cell,
            clear_existing=False,
            sheet_name=sname,
        )
        return {"ok": True, "sheet_name": sname, "target_cell": target_cell, "pasted_cells": res["written_cells"]}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("source_range", types="Str", formType=_INPUT_FORM),
            atomicMg.param("target_cell", types="Str", formType=_INPUT_FORM),
            atomicMg.param("source_sheet", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("target_sheet", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def copy_and_paste_cells(
        office_session: Any,
        source_range: str,
        target_cell: str,
        source_sheet: str = "",
        target_sheet: str = "",
    ) -> dict[str, Any]:
        """Copy ``source_range`` and paste directly into ``target_cell`` (supports cross-sheet copy/paste)."""
        if _is_web_target(office_session):
            SynologyOfficeSheet.copy_cells(office_session, cell_range=source_range, sheet_name=source_sheet)
            pasted = SynologyOfficeSheet.paste_cells(
                office_session,
                target_cell=target_cell,
                sheet_name=target_sheet or source_sheet,
            )
            return {
                "ok": True,
                "source_range": source_range,
                "target_cell": target_cell,
                "pasted_cells": pasted["pasted_cells"],
            }
        state = _resolve_memory_session(office_session)
        SynologyOfficeSheet.copy_cells(state, cell_range=source_range, sheet_name=source_sheet)
        pasted = SynologyOfficeSheet.paste_cells(
            state,
            target_cell=target_cell,
            sheet_name=target_sheet or source_sheet,
        )
        return {
            "ok": True,
            "source_range": source_range,
            "target_cell": target_cell,
            "pasted_cells": pasted["pasted_cells"],
        }
