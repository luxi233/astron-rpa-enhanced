"""Shimo Docs Online Spreadsheet (石墨文档在线表格) automation atomics for AstronRPA.

Architecture (live-calibrated against real Shimo Docs Spreadsheet runtime):
- Lifecycle: ``Browser Web Object / CDP Session`` (or offline in-memory mode when ``web_obj`` is omitted)
  -> ``web_init_sheet`` (初始化石墨在线表格) -> ``sheet_obj`` -> 38 cell/range/row-col/sheet/find-replace/filter/CSV/style commands.
- Page engine (Web API mode): Direct Main World JS bridge (``world="MAIN"`` via browser extension
  ``send_browser_extension(..., key="runJS", data={"code": ..., "world": "MAIN"})`` or CDP
  ``page.evaluate``) running inside the user's already-logged-in Shimo Docs Spreadsheet tab
  (``shimo.im/sheets/...``):
  - Locates Shimo's live editor core instance ``U`` via React Fiber upward traversal from
    ``#sm-sheet-fx-editor`` / ``.sm-sheet-tab-container`` / ``canvas`` (``memoizedProps.U`` with
    ``selectionKeeper`` and ``_AS``).
  - Drives ``as = U._AS`` (``getSheets``, ``getSheetByName``, ``appendSheet``, ``renameSheet``,
    ``removeSheet``, ``_AGAS()``) and ``sh = as._AGAS()`` (``getEditText``, ``setEditText``,
    ``clearRange``, ``setSelectionWithActiveCell``, ``removeRows``, ``removeColumns``,
    ``mergeCells``, ``unMergeCells``, ``hideRowOrCols``, ``setRangeStyles``, ``setFont``,
    ``_AGS.a()`` / ``_AGS.b()``), with automatic DOM fallback (``.sm-sheet-tab-item``,
    ``input.sm-quick-jump-input``, ``#sm-sheet-fx-editor``).
  - Installs ``window.__ASTRON_SHIMO_SHEET_BRIDGE__`` with a unique ``bridge_token`` for disconnect
    detection and optional ``auto_reinit`` recovery.
- Offline / local mode: When ``web_obj`` is ``None``, maintains a full in-memory workbook session
  so workflows and unit tests work without a live browser.
"""

from __future__ import annotations

import copy
import csv
import io
import json
import os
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
_SHIMO_SESSIONS: dict[str, dict[str, Any]] = {}

_DISCONNECT_ERR = (
    "石墨在线表格交互连接已断开（网页可能已刷新、跳转或尚未初始化），"
    "请重新执行「初始化石墨在线表格」指令后再继续操作。"
)


def _col_letter_to_index(col_str: str) -> int:
    """Convert Excel column letter(s) (e.g. 'A' -> 1, 'AA' -> 27) to 1-based index."""
    s = str(col_str or "").strip()
    if s.isdigit():
        val = int(s)
        if val < 1:
            raise ValueError(f"Column index must be >= 1, got {val}")
        return val
    idx = 0
    for ch in s.upper():
        if not ("A" <= ch <= "Z"):
            raise ValueError(f"Invalid column reference: {col_str}")
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    if idx < 1:
        raise ValueError(f"Invalid column reference: {col_str}")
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


def _is_shimo_web_obj(obj: Any) -> bool:
    return (
        isinstance(obj, dict)
        and obj.get("__type__") == "shimo_web_sheet"
        and obj.get("mode") in ("browser_ext", "cdp")
    )


def _is_browser_ext_obj(obj: Any) -> bool:
    return obj is not None and hasattr(obj, "send_browser_extension") and hasattr(obj, "browser_type")


def _is_web_target(obj: Any) -> bool:
    if _is_shimo_web_obj(obj) or _is_browser_ext_obj(obj):
        return True
    if isinstance(obj, str) and obj.strip() and obj not in _SHIMO_SESSIONS:
        return True
    return False


def _unwrap_ext_resp(resp: Any) -> Any:
    if isinstance(resp, dict) and "data" in resp and len(resp) <= 3 and "ok" not in resp:
        return resp["data"]
    return resp


def _eval_js_raw(target: Any, body_js: str, arg: Any = None) -> Any:
    """Execute an async JS function ``async (arg) => { ... }`` in the page's Main World."""
    arg_json = json.dumps(arg, ensure_ascii=False)
    if _is_shimo_web_obj(target):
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
        "无效的网页对象：请传入「初始化石墨在线表格」返回的已初始化对象，"
        "或浏览器指令返回的网页对象 / 受控浏览器会话 ID。"
    )


_SHIMO_BRIDGE_INSTALL_JS = r"""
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

function getShimoRuntime() {
  try {
    const anchors = [
      document.querySelector('#sm-sheet-fx-editor'),
      document.querySelector('.sm-sheet-tab-container'),
      document.querySelector('canvas'),
    ].filter(Boolean);
    for (const el of anchors) {
      const fk = Object.keys(el).find(
        (k) => k.startsWith('__reactInternalInstance') || k.startsWith('__reactFiber')
      );
      if (!fk) continue;
      let f = el[fk];
      for (let i = 0; i < 35 && f; i++) {
        const u = f.memoizedProps && f.memoizedProps.U;
        if (u && u._AS && typeof u._AS._AGAS === 'function') {
          const as = u._AS;
          const sh = as._AGAS();
          if (sh) return { U: u, as, sh, core: sh._AGS || null };
        }
        f = f.return;
      }
    }
  } catch (e) {}
  return null;
}

function fireMouseClick(el) {
  if (!el) return;
  const opts = { bubbles: true, cancelable: true, view: window, button: 0 };
  el.dispatchEvent(new MouseEvent('mousedown', opts));
  el.dispatchEvent(new MouseEvent('mouseup', opts));
  el.dispatchEvent(new MouseEvent('click', opts));
}

function getDomTabs() {
  const els = Array.from(document.querySelectorAll('.sm-sheet-tab-item'));
  return els.map((el, idx) => {
    const label = el.querySelector('.sm-sheet-tab-content') || el;
    const name = (label.innerText || label.textContent || '').trim();
    const active = el.classList.contains('active-tab') || el.getAttribute('aria-selected') === 'true';
    return { el, name, active, index: idx };
  }).filter((t) => t.name);
}

function selectRangeDom(rangeStr) {
  const box = document.querySelector('input.sm-quick-jump-input');
  if (!box) throw new Error('未找到石墨表格名称框 (input.sm-quick-jump-input)。');
  box.focus();
  box.click();
  const proto = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');
  const val = String(rangeStr || '').trim();
  if (proto && proto.set) proto.set.call(box, val);
  else box.value = val;
  box.dispatchEvent(new Event('input', { bubbles: true }));
  box.dispatchEvent(new Event('change', { bubbles: true }));
  box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
  box.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
}

function getFxBarText() {
  const el = document.querySelector('#sm-sheet-fx-editor');
  return el ? String(el.innerText || el.textContent || '').replace(/\n$/, '') : '';
}

function getCoreDims(sh) {
  let rows = 200;
  let cols = 26;
  try {
    if (sh && sh._AGS) {
      if (typeof sh._AGS.a === 'function') rows = Number(sh._AGS.a()) || rows;
      if (typeof sh._AGS.b === 'function') cols = Number(sh._AGS.b()) || cols;
    }
  } catch (e) {}
  return { rows, cols };
}

function readCellFromSheet(sh, r, c) {
  if (!sh) return '';
  try {
    if (typeof sh.getEditText === 'function') {
      const v = sh.getEditText(r, c);
      return v === null || v === undefined ? '' : String(v);
    }
  } catch (e) {}
  return '';
}

function getUsedBounds(sh, maxScanRows = 500, maxScanCols = 100) {
  const dims = getCoreDims(sh);
  const rowLimit = Math.min(dims.rows, maxScanRows);
  const colLimit = Math.min(dims.cols, maxScanCols);
  let maxRow = 0;
  let maxCol = 0;
  let consecutiveEmptyRows = 0;
  for (let r = 0; r < rowLimit; r++) {
    let rowHasVal = false;
    for (let c = 0; c < colLimit; c++) {
      const v = readCellFromSheet(sh, r, c);
      if (v !== '') {
        rowHasVal = true;
        if (r + 1 > maxRow) maxRow = r + 1;
        if (c + 1 > maxCol) maxCol = c + 1;
      }
    }
    if (rowHasVal) {
      consecutiveEmptyRows = 0;
    } else {
      consecutiveEmptyRows++;
      if (maxRow > 0 && consecutiveEmptyRows >= 25) break;
      if (maxRow === 0 && consecutiveEmptyRows >= 50) break;
    }
  }
  return {
    row_count: maxRow,
    col_count: maxCol,
    grid_row_count: dims.rows,
    grid_col_count: dims.cols,
  };
}

const bridge = {
  token: token,
  initializedAt: Date.now(),
  clipboard: [],
  getEngine() {
    return getShimoRuntime() ? 'shimo_web_api' : 'shimo_web_dom';
  },
  listSheetsInfo() {
    const rt = getShimoRuntime();
    if (rt && typeof rt.as.getSheets === 'function') {
      const activeSh = rt.as._AGAS();
      const sheets = rt.as.getSheets() || [];
      return sheets.map((s, idx) => ({
        index: idx,
        sheet_id: String(s.id || ''),
        name: String(s.name || `工作表${idx + 1}`),
        active: Boolean(activeSh && (s.id === activeSh.id || s.name === activeSh.name)),
      }));
    }
    return getDomTabs().map((t) => ({
      index: t.index,
      sheet_id: '',
      name: t.name,
      active: t.active,
    }));
  },
  listSheetNames() {
    return this.listSheetsInfo().map((s) => s.name);
  },
  getActiveSheet() {
    const info = this.listSheetsInfo();
    const active = info.find((s) => s.active) || info[0];
    return active ? active.name : '工作表1';
  },
  async switchSheet(sheetName) {
    const target = String(sheetName || '').trim();
    if (!target) return { ok: true, active_sheet: this.getActiveSheet(), engine: this.getEngine() };
    const tabs = getDomTabs();
    const tab = tabs.find((t) => t.name === target);
    if (tab && tab.el) {
      if (!tab.active) {
        fireMouseClick(tab.el);
        await sleep(200);
      }
      return { ok: true, active_sheet: this.getActiveSheet(), engine: this.getEngine() };
    }
    const rt = getShimoRuntime();
    if (rt && typeof rt.as.getSheetByName === 'function') {
      const sh = rt.as.getSheetByName(target);
      if (!sh) {
        throw new Error(`找不到名为 "${target}" 的工作表（当前可用：${this.listSheetNames().join(', ')}）。`);
      }
      if (rt.U.urlManager && typeof rt.U.urlManager.setCurrentSheetId === 'function' && sh.id) {
        rt.U.urlManager.setCurrentSheetId(sh.id);
        await sleep(200);
      }
      return { ok: true, active_sheet: this.getActiveSheet(), engine: 'shimo_web_api' };
    }
    throw new Error(`找不到名为 "${target}" 的工作表（当前可用：${this.listSheetNames().join(', ')}）。`);
  },
  async _resolveSheet(sheetName) {
    const target = String(sheetName || '').trim();
    const rt = getShimoRuntime();
    if (!rt) return null;
    if (target) {
      const cur = rt.as._AGAS();
      if (!cur || cur.name !== target) {
        const direct = typeof rt.as.getSheetByName === 'function' ? rt.as.getSheetByName(target) : null;
        if (direct) return { ...rt, sh: direct };
        await this.switchSheet(target);
        const rt2 = getShimoRuntime();
        return rt2;
      }
    }
    return rt;
  },
  async selectRange(rangeStr, sheetName) {
    if (sheetName) await this.switchSheet(sheetName);
    const rt = getShimoRuntime();
    const rect = parseA1Range(rangeStr || 'A1');
    if (rt && rect && typeof rt.sh.setSelectionWithActiveCell === 'function') {
      rt.sh.setSelectionWithActiveCell(
        { row: rect.r1, col: rect.c1 },
        {
          row: rect.r1,
          col: rect.c1,
          rowCount: rect.r2 - rect.r1 + 1,
          colCount: rect.c2 - rect.c1 + 1,
        }
      );
      await sleep(50);
      return { ok: true, range: String(rangeStr || 'A1').toUpperCase(), engine: 'shimo_web_api' };
    }
    selectRangeDom(rangeStr || 'A1');
    await sleep(80);
    return { ok: true, range: String(rangeStr || 'A1').toUpperCase(), engine: 'shimo_web_dom' };
  },
  async getRowColCount(sheetName) {
    const rt = await this._resolveSheet(sheetName);
    if (rt) {
      const bounds = getUsedBounds(rt.sh);
      return {
        ok: true,
        sheet_name: rt.sh.name || this.getActiveSheet(),
        row_count: bounds.row_count,
        col_count: bounds.col_count,
        grid_row_count: bounds.grid_row_count,
        grid_col_count: bounds.grid_col_count,
        engine: 'shimo_web_api',
      };
    }
    return { ok: true, sheet_name: sheetName || this.getActiveSheet(), row_count: 0, col_count: 0, engine: 'shimo_web_dom' };
  },
  async readRange(rangeStr, sheetName) {
    const rt = await this._resolveSheet(sheetName);
    if (rt) {
      let rect = parseA1Range(rangeStr);
      if (!rect) {
        const bounds = getUsedBounds(rt.sh);
        if (bounds.row_count === 0 || bounds.col_count === 0) return [];
        rect = { r1: 0, c1: 0, r2: bounds.row_count - 1, c2: bounds.col_count - 1 };
      }
      const out = [];
      for (let r = rect.r1; r <= rect.r2; r++) {
        const row = [];
        for (let c = rect.c1; c <= rect.c2; c++) {
          row.push(readCellFromSheet(rt.sh, r, c));
        }
        out.push(row);
      }
      return out;
    }
    if (sheetName) await this.switchSheet(sheetName);
    const rect = parseA1Range(rangeStr);
    if (!rect) return [];
    const out = [];
    for (let r = rect.r1; r <= rect.r2; r++) {
      const row = [];
      for (let c = rect.c1; c <= rect.c2; c++) {
        selectRangeDom(`${zeroIdxToColLetters(c)}${r + 1}`);
        await sleep(30);
        row.push(getFxBarText());
      }
      out.push(row);
    }
    return out;
  },
  async readCell(cellRef, sheetName) {
    const rows = await this.readRange(cellRef, sheetName);
    return rows && rows[0] ? (rows[0][0] ?? '') : '';
  },
  async writeRange(startCell, matrix, sheetName) {
    if (sheetName) await this.switchSheet(sheetName);
    const rt = getShimoRuntime();
    const rect = parseA1Range(startCell || 'A1');
    let written = 0;
    if (rt && typeof rt.sh.setEditText === 'function') {
      for (let dr = 0; dr < (matrix || []).length; dr++) {
        const row = Array.isArray(matrix[dr]) ? matrix[dr] : [matrix[dr]];
        for (let dc = 0; dc < row.length; dc++) {
          const val = row[dc] === null || row[dc] === undefined ? '' : String(row[dc]);
          rt.sh.setEditText(rect.r1 + dr, rect.c1 + dc, val);
          written++;
        }
      }
      await sleep(80);
      return {
        ok: true,
        sheet_name: rt.sh.name || this.getActiveSheet(),
        rows: (matrix || []).length,
        written_cells: written,
        engine: 'shimo_web_api',
      };
    }
    throw new Error('未检测到石墨表格运行时引擎，无法写入区域数据。');
  },
  async clearRange(rangeStr, sheetName) {
    if (sheetName) await this.switchSheet(sheetName);
    const rt = getShimoRuntime();
    if (rt) {
      let rect = parseA1Range(rangeStr);
      if (!rect) {
        const bounds = getUsedBounds(rt.sh);
        if (bounds.row_count === 0 || bounds.col_count === 0) {
          return { ok: true, sheet_name: rt.sh.name || this.getActiveSheet(), cleared_cells: 0, engine: 'shimo_web_api' };
        }
        rect = { r1: 0, c1: 0, r2: bounds.row_count - 1, c2: bounds.col_count - 1 };
      }
      const rg = {
        row: rect.r1,
        col: rect.c1,
        rowCount: rect.r2 - rect.r1 + 1,
        colCount: rect.c2 - rect.c1 + 1,
      };
      if (typeof rt.sh.setSelectionWithActiveCell === 'function') {
        rt.sh.setSelectionWithActiveCell({ row: rect.r1, col: rect.c1 }, rg);
        await sleep(40);
      }
      let clearedOk = false;
      if (typeof rt.sh.clearRange === 'function') {
        try {
          rt.sh.clearRange(0, [rg]);
          clearedOk = true;
        } catch (e) {}
      }
      if (!clearedOk && typeof rt.sh.setEditText === 'function') {
        for (let r = rect.r1; r <= rect.r2; r++) {
          for (let c = rect.c1; c <= rect.c2; c++) {
            rt.sh.setEditText(r, c, '');
          }
        }
      }
      await sleep(80);
      return {
        ok: true,
        sheet_name: rt.sh.name || this.getActiveSheet(),
        cleared_cells: rg.rowCount * rg.colCount,
        engine: 'shimo_web_api',
      };
    }
    throw new Error('未检测到石墨表格运行时引擎，无法清除区域。');
  },
  async addSheet(sheetName) {
    const rt = getShimoRuntime();
    if (rt && typeof rt.as.appendSheet === 'function') {
      const before = new Set(this.listSheetNames());
      rt.as.appendSheet(sheetName || undefined);
      await sleep(250);
      const after = this.listSheetNames();
      const created = after.find((n) => !before.has(n)) || sheetName || this.getActiveSheet();
      if (sheetName && created && created !== sheetName && typeof rt.as.renameSheet === 'function') {
        rt.as.renameSheet(created, sheetName);
        await sleep(150);
      }
      return {
        ok: true,
        sheet_name: sheetName || created,
        active_sheet: this.getActiveSheet(),
        sheets: this.listSheetNames(),
        engine: 'shimo_web_api',
      };
    }
    const btns = Array.from(document.querySelectorAll('.sm-sheet-tab-buttons .sm-sheet-tab-btn'));
    const addBtn = btns.find((b) => !b.classList.contains('sm-sheet-list-btn')) || btns[btns.length - 1];
    if (!addBtn) throw new Error('未找到石墨表格新增工作表按钮。');
    const before = new Set(this.listSheetNames());
    fireMouseClick(addBtn);
    await sleep(300);
    const created = this.listSheetNames().find((n) => !before.has(n)) || this.getActiveSheet();
    return { ok: true, sheet_name: created, active_sheet: this.getActiveSheet(), sheets: this.listSheetNames(), engine: 'shimo_web_dom' };
  },
  async renameSheet(oldName, newName) {
    const targetNew = String(newName || '').trim();
    if (!targetNew) throw new Error('new_name 不能为空。');
    const src = String(oldName || '').trim() || this.getActiveSheet();
    const rt = getShimoRuntime();
    if (rt && typeof rt.as.renameSheet === 'function') {
      rt.as.renameSheet(src, targetNew);
      await sleep(180);
      return { ok: true, old_name: src, new_name: targetNew, active_sheet: this.getActiveSheet(), engine: 'shimo_web_api' };
    }
    throw new Error('未检测到石墨表格运行时引擎，无法重命名工作表。');
  },
  async deleteSheet(sheetName) {
    const target = String(sheetName || '').trim() || this.getActiveSheet();
    const rt = getShimoRuntime();
    if (rt && typeof rt.as.removeSheet === 'function') {
      rt.as.removeSheet(target);
      await sleep(200);
      return { ok: true, deleted_sheet: target, active_sheet: this.getActiveSheet(), sheets: this.listSheetNames(), engine: 'shimo_web_api' };
    }
    throw new Error('未检测到石墨表格运行时引擎，无法删除工作表。');
  },
  async insertRowCol(kind, index1Based, count, sheetName) {
    if (sheetName) await this.switchSheet(sheetName);
    const rt = getShimoRuntime();
    if (!rt) throw new Error('未检测到石墨表格运行时引擎。');
    const idx = Math.max(0, Number(index1Based || 1) - 1);
    const cnt = Math.max(1, Number(count || 1));
    const dims = getCoreDims(rt.sh);
    if (kind === 'row') {
      const rg = { row: idx, col: 0, rowCount: cnt, colCount: dims.cols };
      rt.sh.setSelectionWithActiveCell?.({ row: idx, col: 0 }, rg);
      await sleep(40);
      if (typeof rt.sh.addCells === 'function') rt.sh.addCells(rg, 'row');
    } else {
      const rg = { row: 0, col: idx, rowCount: dims.rows, colCount: cnt };
      rt.sh.setSelectionWithActiveCell?.({ row: 0, col: idx }, rg);
      await sleep(40);
      if (typeof rt.sh.addCells === 'function') rt.sh.addCells(rg, 'col');
    }
    await sleep(120);
    return { ok: true, kind, index: idx + 1, count: cnt, engine: 'shimo_web_api' };
  },
  async deleteRowCol(kind, index1Based, count, sheetName) {
    if (sheetName) await this.switchSheet(sheetName);
    const rt = getShimoRuntime();
    if (!rt) throw new Error('未检测到石墨表格运行时引擎。');
    const idx = Math.max(0, Number(index1Based || 1) - 1);
    const cnt = Math.max(1, Number(count || 1));
    const dims = getCoreDims(rt.sh);
    if (kind === 'row') {
      rt.sh.setSelectionWithActiveCell?.({ row: idx, col: 0 }, { row: idx, col: 0, rowCount: cnt, colCount: dims.cols });
      await sleep(40);
      if (typeof rt.sh.removeRows === 'function') rt.sh.removeRows();
    } else {
      rt.sh.setSelectionWithActiveCell?.({ row: 0, col: idx }, { row: 0, col: idx, rowCount: dims.rows, colCount: cnt });
      await sleep(40);
      if (typeof rt.sh.removeColumns === 'function') rt.sh.removeColumns();
    }
    await sleep(120);
    return { ok: true, kind, index: idx + 1, count: cnt, engine: 'shimo_web_api' };
  },
  async mergeCells(rangeStr, merge, sheetName) {
    if (sheetName) await this.switchSheet(sheetName);
    const rt = getShimoRuntime();
    if (!rt) throw new Error('未检测到石墨表格运行时引擎。');
    const rect = parseA1Range(rangeStr);
    const rg = { row: rect.r1, col: rect.c1, rowCount: rect.r2 - rect.r1 + 1, colCount: rect.c2 - rect.c1 + 1 };
    rt.sh.setSelectionWithActiveCell?.({ row: rect.r1, col: rect.c1 }, rg);
    await sleep(40);
    if (merge) {
      rt.sh.mergeCells?.(rg);
    } else {
      rt.sh.unMergeCells?.(rg);
    }
    await sleep(100);
    return { ok: true, range: String(rangeStr).toUpperCase(), merged: Boolean(merge), engine: 'shimo_web_api' };
  },
  async hideShowRowCol(kind, index1Based, count, hide, sheetName) {
    if (sheetName) await this.switchSheet(sheetName);
    const rt = getShimoRuntime();
    if (!rt) throw new Error('未检测到石墨表格运行时引擎。');
    const idx = Math.max(0, Number(index1Based || 1) - 1);
    const cnt = Math.max(1, Number(count || 1));
    const dims = getCoreDims(rt.sh);
    if (kind === 'row') {
      rt.sh.setSelectionWithActiveCell?.({ row: idx, col: 0 }, { row: idx, col: 0, rowCount: cnt, colCount: dims.cols });
    } else {
      rt.sh.setSelectionWithActiveCell?.({ row: 0, col: idx }, { row: 0, col: idx, rowCount: dims.rows, colCount: cnt });
    }
    await sleep(40);
    if (typeof rt.sh.hideRowOrCols === 'function') {
      rt.sh.hideRowOrCols(kind === 'row', Boolean(hide));
    }
    await sleep(100);
    return { ok: true, kind, index: idx + 1, count: cnt, hidden: Boolean(hide), engine: 'shimo_web_api' };
  },
  async setCellStyle(rangeStr, styleObj, sheetName) {
    if (sheetName) await this.switchSheet(sheetName);
    const rt = getShimoRuntime();
    if (!rt) throw new Error('未检测到石墨表格运行时引擎。');
    const rect = parseA1Range(rangeStr);
    const rg = { row: rect.r1, col: rect.c1, rowCount: rect.r2 - rect.r1 + 1, colCount: rect.c2 - rect.c1 + 1 };
    rt.sh.setSelectionWithActiveCell?.({ row: rect.r1, col: rect.c1 }, rg);
    await sleep(40);
    if (typeof rt.sh.setRangeStyles === 'function' && styleObj && Object.keys(styleObj).length) {
      rt.sh.setRangeStyles([rg], styleObj);
    }
    await sleep(80);
    return { ok: true, range: String(rangeStr).toUpperCase(), style: styleObj || {}, engine: 'shimo_web_api' };
  },
  async setRowColSize(kind, index1Based, sizePx, sheetName) {
    if (sheetName) await this.switchSheet(sheetName);
    const rt = getShimoRuntime();
    if (!rt) throw new Error('未检测到石墨表格运行时引擎。');
    const idx = Math.max(0, Number(index1Based || 1) - 1);
    const px = Number(sizePx || 24);
    try {
      if (kind === 'row' && typeof rt.sh._AGS?.setRowHeight === 'function') {
        rt.sh._AGS.setRowHeight(idx, px);
      } else if (kind === 'col' && typeof rt.sh._AGS?.setColumnWidth === 'function') {
        rt.sh._AGS.setColumnWidth(idx, px);
      }
    } catch (e) {}
    return { ok: true, kind, index: idx + 1, size: px, engine: 'shimo_web_api' };
  },
};

window.__ASTRON_SHIMO_SHEET_BRIDGE__ = bridge;
return {
  ok: true,
  token: token,
  url: String(window.location ? window.location.href : ''),
  engine: bridge.getEngine(),
  sheets: bridge.listSheetNames(),
  active_sheet: bridge.getActiveSheet(),
};
"""


def _invoke_bridge(
    sheet_obj: Any,
    action: str,
    payload: dict[str, Any] | None = None,
) -> Any:
    """Invoke an action on the Main World Shimo Docs JS bridge with disconnect recovery."""
    if not _is_shimo_web_obj(sheet_obj):
        sheet_obj = ShimoOnlineSheet.web_init_sheet(web_obj=sheet_obj)

    expected_token = sheet_obj.get("bridge_token", "")
    call_js = r"""
const b = window.__ASTRON_SHIMO_SHEET_BRIDGE__;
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
    active_sheet: b.getActiveSheet(),
    sheets: b.listSheetNames(),
  };
}
if (act === 'list_sheets') return { ok: true, data: b.listSheetsInfo() };
if (act === 'select_range') return { ok: true, data: await b.selectRange(p.range, p.sheet_name) };
if (act === 'get_row_col_count') return { ok: true, data: await b.getRowColCount(p.sheet_name) };
if (act === 'read_range') return { ok: true, data: await b.readRange(p.range, p.sheet_name) };
if (act === 'read_cell') return { ok: true, data: await b.readCell(p.cell, p.sheet_name) };
if (act === 'write_range') return { ok: true, data: await b.writeRange(p.start_cell, p.matrix, p.sheet_name) };
if (act === 'switch_sheet') return { ok: true, data: await b.switchSheet(p.sheet_name) };
if (act === 'add_sheet') return { ok: true, data: await b.addSheet(p.sheet_name) };
if (act === 'rename_sheet') return { ok: true, data: await b.renameSheet(p.old_name, p.new_name) };
if (act === 'delete_sheet') return { ok: true, data: await b.deleteSheet(p.sheet_name) };
if (act === 'clear_range') return { ok: true, data: await b.clearRange(p.range, p.sheet_name) };
if (act === 'insert_row_col') return { ok: true, data: await b.insertRowCol(p.kind, p.index, p.count, p.sheet_name) };
if (act === 'delete_row_col') return { ok: true, data: await b.deleteRowCol(p.kind, p.index, p.count, p.sheet_name) };
if (act === 'merge_cells') return { ok: true, data: await b.mergeCells(p.range, p.merge, p.sheet_name) };
if (act === 'hide_show_row_col') return { ok: true, data: await b.hideShowRowCol(p.kind, p.index, p.count, p.hide, p.sheet_name) };
if (act === 'set_cell_style') return { ok: true, data: await b.setCellStyle(p.range, p.style, p.sheet_name) };
if (act === 'set_row_col_size') return { ok: true, data: await b.setRowColSize(p.kind, p.index, p.size, p.sheet_name) };
throw new Error('Unknown Shimo sheet bridge action: ' + act);
"""
    res = _eval_js_raw(
        sheet_obj,
        call_js,
        {"expected_token": expected_token, "action": action, "payload": payload or {}},
    )

    if isinstance(res, dict) and res.get("__disconnected__"):
        if sheet_obj.get("auto_reinit"):
            refreshed = ShimoOnlineSheet.web_init_sheet(
                web_obj=sheet_obj,
                auto_reinit=True,
            )
            sheet_obj.update(refreshed)
            res = _eval_js_raw(
                sheet_obj,
                call_js,
                {
                    "expected_token": sheet_obj["bridge_token"],
                    "action": action,
                    "payload": payload or {},
                },
            )
        else:
            raise RuntimeError(_DISCONNECT_ERR)

    if isinstance(res, dict) and "data" in res and res.get("ok"):
        return res["data"]
    return res


def _resolve_memory_session(sheet_obj: Any) -> dict[str, Any]:
    if isinstance(sheet_obj, dict):
        sid = sheet_obj.get("session_id")
        if sid and sid in _SHIMO_SESSIONS:
            return _SHIMO_SESSIONS[sid]
        if "sheets" in sheet_obj and isinstance(sheet_obj["sheets"], dict):
            return sheet_obj
    if isinstance(sheet_obj, str) and sheet_obj in _SHIMO_SESSIONS:
        return _SHIMO_SESSIONS[sheet_obj]
    raise ValueError("Invalid Shimo online sheet object. Call ShimoOnlineSheet.web_init_sheet first.")


def _get_mem_sheet(state: dict[str, Any], sheet_name: str = "") -> tuple[str, dict[tuple[int, int], Any]]:
    name = str(sheet_name or "").strip() or state["active_sheet"]
    if name not in state["sheets"]:
        raise KeyError(f"Sheet '{name}' does not exist in Shimo workbook.")
    return name, state["sheets"][name]


def _mem_dims(grid: dict[tuple[int, int], Any]) -> tuple[int, int]:
    if not grid:
        return 0, 0
    return max(r for r, _ in grid.keys()), max(c for _, c in grid.keys())


def _match_condition(cell_val: Any, operator: str, target: Any) -> bool:
    s_val = "" if cell_val is None else str(cell_val)
    s_tgt = "" if target is None else str(target)
    op = str(operator or "==").strip().lower()
    if op in ("==", "=", "eq", "equals"):
        return s_val == s_tgt
    if op in ("!=", "<>", "ne", "not_equals"):
        return s_val != s_tgt
    if op in ("contains", "in"):
        return s_tgt in s_val
    if op in ("not_contains", "not_in"):
        return s_tgt not in s_val
    if op == "startswith":
        return s_val.startswith(s_tgt)
    if op == "endswith":
        return s_val.endswith(s_tgt)
    if op in ("empty", "is_empty"):
        return s_val.strip() == ""
    if op in ("not_empty", "is_not_empty"):
        return s_val.strip() != ""
    if op in ("regex", "match"):
        return bool(re.search(s_tgt, s_val))
    try:
        n_val = float(s_val)
        n_tgt = float(s_tgt)
        if op in (">", "gt"):
            return n_val > n_tgt
        if op in (">=", "ge", "gte"):
            return n_val >= n_tgt
        if op in ("<", "lt"):
            return n_val < n_tgt
        if op in ("<=", "le", "lte"):
            return n_val <= n_tgt
    except ValueError:
        return False
    return False


class ShimoOnlineSheet:
    """Shimo Docs Online Spreadsheet (石墨在线表格) 38-command automation suite."""

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("web_obj", types="Any", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "auto_reinit",
                types="Bool",
                required=False,
                formType=_SWITCH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("sheet_obj", types="Dict", formType=_RESULT_FORM)],
    )
    def web_init_sheet(
        web_obj: Any = None,
        sheet_name: str = "工作表1",
        auto_reinit: bool = False,
    ) -> dict[str, Any]:
        """Initialize a Shimo Docs Online Spreadsheet session (Main World bridge or memory fallback)."""
        if web_obj is not None and _is_web_target(web_obj):
            underlying = web_obj
            if _is_shimo_web_obj(web_obj):
                underlying = (
                    web_obj.get("browser_obj")
                    if web_obj.get("mode") == "browser_ext"
                    else web_obj.get("session_id")
                )
            mode = "browser_ext" if _is_browser_ext_obj(underlying) else "cdp"
            token = f"shimo_bridge_{uuid.uuid4().hex[:16]}"
            info = _eval_js_raw(underlying, _SHIMO_BRIDGE_INSTALL_JS, {"token": token})
            if not isinstance(info, dict) or not info.get("ok"):
                raise RuntimeError(
                    "石墨在线表格初始化失败：未能向当前网页注入交互桥接脚本，请确认已打开石墨文档表格页面。"
                )
            return {
                "ok": True,
                "__type__": "shimo_web_sheet",
                "bridge_token": token,
                "mode": mode,
                "browser_obj": underlying if mode == "browser_ext" else None,
                "session_id": str(underlying) if mode == "cdp" else f"shimo_{uuid.uuid4().hex[:12]}",
                "url": str(info.get("url") or "").strip(),
                "engine": str(info.get("engine", "shimo_web_api")),
                "sheets": list(info.get("sheets") or []),
                "active_sheet": str(info.get("active_sheet") or sheet_name or "工作表1"),
                "auto_reinit": bool(auto_reinit),
                "initialized_at": time.time(),
            }

        sid = f"shimo_{uuid.uuid4().hex[:12]}"
        active = str(sheet_name or "工作表1").strip() or "工作表1"
        state: dict[str, Any] = {
            "session_id": sid,
            "mode": "memory",
            "active_sheet": active,
            "sheet_order": [active],
            "sheets": {active: {}},
            "clipboard": [],
            "merged": [],
            "hidden_rows": set(),
            "hidden_cols": set(),
            "styles": {},
            "row_heights": {},
            "col_widths": {},
        }
        _SHIMO_SESSIONS[sid] = state
        return {
            "ok": True,
            "__type__": "shimo_web_sheet",
            "mode": "memory",
            "session_id": sid,
            "active_sheet": active,
            "sheets": [active],
        }

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM)],
        outputList=[atomicMg.param("status", types="Dict", formType=_RESULT_FORM)],
    )
    def web_check_connection(sheet_obj: Any) -> dict[str, Any]:
        """Check whether the Shimo Docs Online Spreadsheet bridge connection is alive."""
        if _is_web_target(sheet_obj):
            return dict(_invoke_bridge(sheet_obj, "ping", {}))
        state = _resolve_memory_session(sheet_obj)
        return {
            "connected": True,
            "engine": "memory",
            "active_sheet": state["active_sheet"],
            "sheets": list(state["sheet_order"]),
        }

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM)],
        outputList=[atomicMg.param("sheets", types="List", formType=_RESULT_FORM)],
    )
    def web_list_sheets(sheet_obj: Any) -> list[dict[str, Any]]:
        """List all worksheets in the Shimo Docs workbook."""
        if _is_web_target(sheet_obj):
            raw = _invoke_bridge(sheet_obj, "list_sheets", {})
            return list(raw) if isinstance(raw, list) else []
        state = _resolve_memory_session(sheet_obj)
        return [
            {"index": i, "sheet_id": f"sh_{i + 1}", "name": n, "active": n == state["active_sheet"]}
            for i, n in enumerate(state["sheet_order"])
        ]

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell", types="Str", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_select_cell(sheet_obj: Any, cell: str, sheet_name: str = "") -> dict[str, Any]:
        """Select a single cell (e.g. ``A1``)."""
        _parse_cell_ref(cell)
        return ShimoOnlineSheet.web_select_range(sheet_obj, cell_range=cell, sheet_name=sheet_name)

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_range", types="Str", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_select_range(sheet_obj: Any, cell_range: str, sheet_name: str = "") -> dict[str, Any]:
        """Select a cell range (e.g. ``A1:C5``)."""
        _parse_range_ref(cell_range)
        if _is_web_target(sheet_obj):
            return dict(
                _invoke_bridge(
                    sheet_obj,
                    "select_range",
                    {"range": str(cell_range).strip().upper(), "sheet_name": str(sheet_name or "").strip()},
                )
            )
        state = _resolve_memory_session(sheet_obj)
        sname, _ = _get_mem_sheet(state, sheet_name)
        state["selection"] = str(cell_range).strip().upper()
        return {"ok": True, "sheet_name": sname, "range": state["selection"]}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("dimensions", types="Dict", formType=_RESULT_FORM)],
    )
    def web_get_row_col_count(sheet_obj: Any, sheet_name: str = "") -> dict[str, Any]:
        """Get used row count and column count of the active or specified Shimo sheet."""
        if _is_web_target(sheet_obj):
            return dict(_invoke_bridge(sheet_obj, "get_row_col_count", {"sheet_name": str(sheet_name or "").strip()}))
        state = _resolve_memory_session(sheet_obj)
        sname, grid = _get_mem_sheet(state, sheet_name)
        r, c = _mem_dims(grid)
        return {"ok": True, "sheet_name": sname, "row_count": r, "col_count": c}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_range", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("data", types="List", formType=_RESULT_FORM)],
    )
    def web_read_range(sheet_obj: Any, cell_range: str = "", sheet_name: str = "") -> list[list[Any]]:
        """Read a 2D matrix from ``cell_range`` or the entire used range."""
        if _is_web_target(sheet_obj):
            raw = _invoke_bridge(
                sheet_obj,
                "read_range",
                {"range": str(cell_range or "").strip(), "sheet_name": str(sheet_name or "").strip()},
            )
            return list(raw) if isinstance(raw, list) else []
        state = _resolve_memory_session(sheet_obj)
        _, grid = _get_mem_sheet(state, sheet_name)
        if str(cell_range or "").strip():
            r1, c1, r2, c2 = _parse_range_ref(cell_range)
        else:
            max_r, max_c = _mem_dims(grid)
            if max_r == 0 or max_c == 0:
                return []
            r1, c1, r2, c2 = 1, 1, max_r, max_c
        return [[grid.get((r, c), "") for c in range(c1, c2 + 1)] for r in range(r1, r2 + 1)]

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell", types="Str", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("value", types="Any", formType=_RESULT_FORM)],
    )
    def web_read_cell(sheet_obj: Any, cell: str, sheet_name: str = "") -> Any:
        """Read a single cell value (e.g. ``A1``)."""
        r, c = _parse_cell_ref(cell)
        if _is_web_target(sheet_obj):
            return _invoke_bridge(
                sheet_obj,
                "read_cell",
                {"cell": str(cell).strip().upper(), "sheet_name": str(sheet_name or "").strip()},
            )
        state = _resolve_memory_session(sheet_obj)
        _, grid = _get_mem_sheet(state, sheet_name)
        return grid.get((r, c), "")

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("data", types="List", formType=_INPUT_FORM),
            atomicMg.param("start_cell", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_write_range(
        sheet_obj: Any,
        data: list[Any],
        start_cell: str = "A1",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Write a 2D matrix starting at ``start_cell``."""
        sr, sc = _parse_cell_ref(start_cell or "A1")
        matrix = data if (data and isinstance(data[0], list)) else ([data] if data else [])
        if _is_web_target(sheet_obj):
            return dict(
                _invoke_bridge(
                    sheet_obj,
                    "write_range",
                    {
                        "start_cell": str(start_cell or "A1").strip().upper(),
                        "matrix": matrix,
                        "sheet_name": str(sheet_name or "").strip(),
                    },
                )
            )
        state = _resolve_memory_session(sheet_obj)
        sname, grid = _get_mem_sheet(state, sheet_name)
        written = 0
        for dr, row in enumerate(matrix):
            for dc, val in enumerate(row):
                pos = (sr + dr, sc + dc)
                if val is None or val == "":
                    grid.pop(pos, None)
                else:
                    grid[pos] = val
                written += 1
        return {"ok": True, "sheet_name": sname, "rows": len(matrix), "written_cells": written}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell", types="Str", formType=_INPUT_FORM),
            atomicMg.param("value", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_write_cell(sheet_obj: Any, cell: str, value: Any, sheet_name: str = "") -> dict[str, Any]:
        """Write a value to a single cell (e.g. ``B2``)."""
        _parse_cell_ref(cell)
        res = ShimoOnlineSheet.web_write_range(sheet_obj, data=[[value]], start_cell=cell, sheet_name=sheet_name)
        res["cell"] = str(cell).strip().upper()
        res["value"] = value
        return res

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_switch_sheet(sheet_obj: Any, sheet_name: str) -> dict[str, Any]:
        """Switch the active worksheet to ``sheet_name``."""
        name = str(sheet_name or "").strip()
        if _is_web_target(sheet_obj):
            return dict(_invoke_bridge(sheet_obj, "switch_sheet", {"sheet_name": name}))
        state = _resolve_memory_session(sheet_obj)
        if name not in state["sheets"]:
            raise KeyError(f"Sheet '{name}' does not exist.")
        state["active_sheet"] = name
        return {"ok": True, "active_sheet": name}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_add_sheet(sheet_obj: Any, sheet_name: str = "") -> dict[str, Any]:
        """Add a new worksheet to the Shimo workbook."""
        name = str(sheet_name or "").strip()
        if _is_web_target(sheet_obj):
            return dict(_invoke_bridge(sheet_obj, "add_sheet", {"sheet_name": name}))
        state = _resolve_memory_session(sheet_obj)
        if not name:
            n = len(state["sheet_order"]) + 1
            while f"工作表{n}" in state["sheets"]:
                n += 1
            name = f"工作表{n}"
        if name in state["sheets"]:
            raise ValueError(f"Sheet '{name}' already exists.")
        state["sheets"][name] = {}
        state["sheet_order"].append(name)
        state["active_sheet"] = name
        return {"ok": True, "sheet_name": name, "active_sheet": name, "sheets": list(state["sheet_order"])}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("new_name", types="Str", formType=_INPUT_FORM),
            atomicMg.param("old_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_rename_sheet(sheet_obj: Any, new_name: str, old_name: str = "") -> dict[str, Any]:
        """Rename the active or specified worksheet."""
        dst = str(new_name or "").strip()
        if not dst:
            raise ValueError("new_name must not be empty.")
        if _is_web_target(sheet_obj):
            return dict(_invoke_bridge(sheet_obj, "rename_sheet", {"old_name": str(old_name or "").strip(), "new_name": dst}))
        state = _resolve_memory_session(sheet_obj)
        src = str(old_name or "").strip() or state["active_sheet"]
        if src not in state["sheets"]:
            raise KeyError(f"Sheet '{src}' does not exist.")
        if dst in state["sheets"] and dst != src:
            raise ValueError(f"Sheet '{dst}' already exists.")
        if dst != src:
            state["sheets"][dst] = state["sheets"].pop(src)
            state["sheet_order"][state["sheet_order"].index(src)] = dst
            if state["active_sheet"] == src:
                state["active_sheet"] = dst
        return {"ok": True, "old_name": src, "new_name": dst, "active_sheet": state["active_sheet"]}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_delete_sheet(sheet_obj: Any, sheet_name: str = "") -> dict[str, Any]:
        """Delete a worksheet by name."""
        if _is_web_target(sheet_obj):
            return dict(_invoke_bridge(sheet_obj, "delete_sheet", {"sheet_name": str(sheet_name or "").strip()}))
        state = _resolve_memory_session(sheet_obj)
        name = str(sheet_name or "").strip() or state["active_sheet"]
        if name not in state["sheets"]:
            raise KeyError(f"Sheet '{name}' does not exist.")
        if len(state["sheet_order"]) <= 1:
            raise ValueError("Cannot delete the last remaining sheet.")
        del state["sheets"][name]
        state["sheet_order"].remove(name)
        if state["active_sheet"] == name:
            state["active_sheet"] = state["sheet_order"][0]
        return {"ok": True, "deleted_sheet": name, "active_sheet": state["active_sheet"], "sheets": list(state["sheet_order"])}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_range", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_clear_range(sheet_obj: Any, cell_range: str = "", sheet_name: str = "") -> dict[str, Any]:
        """Clear a cell range or the entire sheet when ``cell_range`` is empty."""
        if _is_web_target(sheet_obj):
            return dict(
                _invoke_bridge(
                    sheet_obj,
                    "clear_range",
                    {"range": str(cell_range or "").strip(), "sheet_name": str(sheet_name or "").strip()},
                )
            )
        state = _resolve_memory_session(sheet_obj)
        sname, grid = _get_mem_sheet(state, sheet_name)
        if not str(cell_range or "").strip():
            n = len(grid)
            grid.clear()
            return {"ok": True, "sheet_name": sname, "cleared_cells": n}
        r1, c1, r2, c2 = _parse_range_ref(cell_range)
        cleared = 0
        for k in [k for k in grid.keys() if r1 <= k[0] <= r2 and c1 <= k[1] <= c2]:
            del grid[k]
            cleared += 1
        return {"ok": True, "sheet_name": sname, "cleared_cells": cleared}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("kind", types="Str", formType=_INPUT_FORM),
            atomicMg.param("index", types="Any", formType=_INPUT_FORM),
            atomicMg.param("count", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_insert_row_col(
        sheet_obj: Any,
        kind: str = "row",
        index: Any = 1,
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Insert ``count`` blank rows or columns at 1-based ``index``."""
        k = "col" if str(kind or "row").strip().lower() in ("col", "column", "列") else "row"
        idx = _col_letter_to_index(str(index)) if k == "col" else max(1, int(index or 1))
        cnt = max(1, int(count or 1))
        if _is_web_target(sheet_obj):
            return dict(
                _invoke_bridge(
                    sheet_obj,
                    "insert_row_col",
                    {"kind": k, "index": idx, "count": cnt, "sheet_name": str(sheet_name or "").strip()},
                )
            )
        state = _resolve_memory_session(sheet_obj)
        sname, grid = _get_mem_sheet(state, sheet_name)
        new_grid: dict[tuple[int, int], Any] = {}
        for (r, c), v in grid.items():
            if k == "row" and r >= idx:
                new_grid[(r + cnt, c)] = v
            elif k == "col" and c >= idx:
                new_grid[(r, c + cnt)] = v
            else:
                new_grid[(r, c)] = v
        state["sheets"][sname] = new_grid
        return {"ok": True, "sheet_name": sname, "kind": k, "index": idx, "count": cnt}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("kind", types="Str", formType=_INPUT_FORM),
            atomicMg.param("index", types="Any", formType=_INPUT_FORM),
            atomicMg.param("count", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_delete_row_col(
        sheet_obj: Any,
        kind: str = "row",
        index: Any = 1,
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Delete ``count`` rows or columns starting at 1-based ``index``."""
        k = "col" if str(kind or "row").strip().lower() in ("col", "column", "列") else "row"
        idx = _col_letter_to_index(str(index)) if k == "col" else max(1, int(index or 1))
        cnt = max(1, int(count or 1))
        if _is_web_target(sheet_obj):
            return dict(
                _invoke_bridge(
                    sheet_obj,
                    "delete_row_col",
                    {"kind": k, "index": idx, "count": cnt, "sheet_name": str(sheet_name or "").strip()},
                )
            )
        state = _resolve_memory_session(sheet_obj)
        sname, grid = _get_mem_sheet(state, sheet_name)
        new_grid: dict[tuple[int, int], Any] = {}
        for (r, c), v in grid.items():
            if k == "row":
                if idx <= r < idx + cnt:
                    continue
                new_grid[(r - cnt if r >= idx + cnt else r, c)] = v
            else:
                if idx <= c < idx + cnt:
                    continue
                new_grid[(r, c - cnt if c >= idx + cnt else c)] = v
        state["sheets"][sname] = new_grid
        return {"ok": True, "sheet_name": sname, "kind": k, "index": idx, "count": cnt}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("rows", types="List", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_append_data(sheet_obj: Any, rows: list[Any], sheet_name: str = "") -> dict[str, Any]:
        """Append 1D or 2D row data after the last used row."""
        matrix = rows if (rows and isinstance(rows[0], list)) else ([rows] if rows else [])
        dim = ShimoOnlineSheet.web_get_row_col_count(sheet_obj, sheet_name=sheet_name)
        start_row = int(dim.get("row_count", 0)) + 1
        if matrix:
            ShimoOnlineSheet.web_write_range(sheet_obj, data=matrix, start_cell=f"A{start_row}", sheet_name=sheet_name)
        return {
            "ok": True,
            "sheet_name": dim.get("sheet_name", str(sheet_name or "").strip()),
            "start_row": start_row,
            "appended_rows": len(matrix),
        }

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("row_index", types="Int", formType=_INPUT_FORM),
            atomicMg.param("start_col", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("end_col", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("row_data", types="List", formType=_RESULT_FORM)],
    )
    def web_read_row(
        sheet_obj: Any,
        row_index: int,
        start_col: str = "A",
        end_col: str = "",
        sheet_name: str = "",
    ) -> list[Any]:
        """Read a single row (1-based ``row_index``) as a 1D list."""
        r = max(1, int(row_index or 1))
        sc = _index_to_col_letter(_col_letter_to_index(start_col or "A"))
        if str(end_col or "").strip():
            ec = _index_to_col_letter(_col_letter_to_index(end_col))
        else:
            dim = ShimoOnlineSheet.web_get_row_col_count(sheet_obj, sheet_name=sheet_name)
            max_c = int(dim.get("col_count", 0))
            if max_c == 0:
                return []
            ec = _index_to_col_letter(max_c)
        mat = ShimoOnlineSheet.web_read_range(sheet_obj, cell_range=f"{sc}{r}:{ec}{r}", sheet_name=sheet_name)
        return mat[0] if mat else []

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("col", types="Any", formType=_INPUT_FORM),
            atomicMg.param("start_row", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("end_row", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("col_data", types="List", formType=_RESULT_FORM)],
    )
    def web_read_column(
        sheet_obj: Any,
        col: Any,
        start_row: int = 1,
        end_row: int = 0,
        sheet_name: str = "",
    ) -> list[Any]:
        """Read a single column (letter or 1-based index) as a 1D list."""
        col_letter = _index_to_col_letter(_col_letter_to_index(str(col)))
        sr = max(1, int(start_row or 1))
        er = int(end_row or 0)
        if er < sr:
            dim = ShimoOnlineSheet.web_get_row_col_count(sheet_obj, sheet_name=sheet_name)
            er = int(dim.get("row_count", 0))
            if er < sr:
                return []
        mat = ShimoOnlineSheet.web_read_range(sheet_obj, cell_range=f"{col_letter}{sr}:{col_letter}{er}", sheet_name=sheet_name)
        return [row[0] if row else "" for row in mat]

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("row_index", types="Int", formType=_INPUT_FORM),
            atomicMg.param("values", types="List", formType=_INPUT_FORM),
            atomicMg.param("start_col", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_write_row(
        sheet_obj: Any,
        row_index: int,
        values: list[Any],
        start_col: str = "A",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Write a 1D list horizontally into ``row_index`` starting at ``start_col``."""
        r = max(1, int(row_index or 1))
        sc = _index_to_col_letter(_col_letter_to_index(start_col or "A"))
        return ShimoOnlineSheet.web_write_range(sheet_obj, data=[list(values or [])], start_cell=f"{sc}{r}", sheet_name=sheet_name)

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("col", types="Any", formType=_INPUT_FORM),
            atomicMg.param("values", types="List", formType=_INPUT_FORM),
            atomicMg.param("start_row", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_write_column(
        sheet_obj: Any,
        col: Any,
        values: list[Any],
        start_row: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Write a 1D list vertically into ``col`` starting at ``start_row``."""
        col_letter = _index_to_col_letter(_col_letter_to_index(str(col)))
        sr = max(1, int(start_row or 1))
        matrix = [[v] for v in (values or [])]
        return ShimoOnlineSheet.web_write_range(sheet_obj, data=matrix, start_cell=f"{col_letter}{sr}", sheet_name=sheet_name)

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("free_pos", types="Dict", formType=_RESULT_FORM)],
    )
    def web_get_first_free_row_col(sheet_obj: Any, sheet_name: str = "") -> dict[str, Any]:
        """Return the first completely empty 1-based row and column."""
        dim = ShimoOnlineSheet.web_get_row_col_count(sheet_obj, sheet_name=sheet_name)
        fr = int(dim.get("row_count", 0)) + 1
        fc = int(dim.get("col_count", 0)) + 1
        return {
            "ok": True,
            "sheet_name": dim.get("sheet_name", str(sheet_name or "").strip()),
            "first_free_row": fr,
            "first_free_col": fc,
            "first_free_col_letter": _index_to_col_letter(fc),
        }

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("col", types="Any", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("row_index", types="Int", formType=_RESULT_FORM)],
    )
    def web_get_first_free_row(sheet_obj: Any, col: Any = "", sheet_name: str = "") -> int:
        """Return the first free 1-based row (whole sheet or within a specific column)."""
        if str(col or "").strip():
            vals = ShimoOnlineSheet.web_read_column(sheet_obj, col=col, start_row=1, sheet_name=sheet_name)
            last_non_empty = 0
            for idx, v in enumerate(vals, start=1):
                if v is not None and str(v) != "":
                    last_non_empty = idx
            return last_non_empty + 1
        dim = ShimoOnlineSheet.web_get_row_col_count(sheet_obj, sheet_name=sheet_name)
        return int(dim.get("row_count", 0)) + 1

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_range", types="Str", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_copy_range(sheet_obj: Any, cell_range: str, sheet_name: str = "") -> dict[str, Any]:
        """Copy a cell range into the Shimo session clipboard buffer."""
        data = ShimoOnlineSheet.web_read_range(sheet_obj, cell_range=cell_range, sheet_name=sheet_name)
        if isinstance(sheet_obj, dict):
            sheet_obj["_clipboard"] = copy.deepcopy(data)
        if not _is_web_target(sheet_obj):
            state = _resolve_memory_session(sheet_obj)
            state["clipboard"] = copy.deepcopy(data)
        return {"ok": True, "cell_range": cell_range, "data": data}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("target_cell", types="Str", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_paste_range(sheet_obj: Any, target_cell: str, sheet_name: str = "") -> dict[str, Any]:
        """Paste the copied clipboard buffer starting at ``target_cell``."""
        clip: list[list[Any]] = []
        if isinstance(sheet_obj, dict) and sheet_obj.get("_clipboard"):
            clip = sheet_obj["_clipboard"]
        elif not _is_web_target(sheet_obj):
            clip = _resolve_memory_session(sheet_obj).get("clipboard") or []
        if not clip:
            return {"ok": True, "target_cell": target_cell, "pasted_cells": 0}
        res = ShimoOnlineSheet.web_write_range(sheet_obj, data=clip, start_cell=target_cell, sheet_name=sheet_name)
        return {"ok": True, "target_cell": target_cell, "pasted_cells": int(res.get("written_cells", 0))}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("keyword", types="Str", formType=_INPUT_FORM),
            atomicMg.param("cell_range", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("match_case", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param("exact_match", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("matches", types="List", formType=_RESULT_FORM)],
    )
    def web_find_cells(
        sheet_obj: Any,
        keyword: str,
        cell_range: str = "",
        match_case: bool = False,
        exact_match: bool = False,
        sheet_name: str = "",
    ) -> list[dict[str, Any]]:
        """Find all cells matching ``keyword`` and return their coordinates and values."""
        kw = str(keyword or "")
        sr, sc = (1, 1)
        if str(cell_range or "").strip():
            sr, sc, _, _ = _parse_range_ref(cell_range)
        matrix = ShimoOnlineSheet.web_read_range(sheet_obj, cell_range=cell_range, sheet_name=sheet_name)
        matches: list[dict[str, Any]] = []
        cmp_kw = kw if match_case else kw.lower()
        for dr, row in enumerate(matrix):
            for dc, val in enumerate(row):
                s_val = "" if val is None else str(val)
                cmp_val = s_val if match_case else s_val.lower()
                hit = (cmp_val == cmp_kw) if exact_match else (cmp_kw in cmp_val)
                if hit:
                    r, c = sr + dr, sc + dc
                    matches.append({"cell": f"{_index_to_col_letter(c)}{r}", "row": r, "col": c, "value": s_val})
        return matches

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("find_text", types="Str", formType=_INPUT_FORM),
            atomicMg.param("replace_text", types="Str", formType=_INPUT_FORM),
            atomicMg.param("cell_range", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("match_case", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_replace_text(
        sheet_obj: Any,
        find_text: str,
        replace_text: str,
        cell_range: str = "",
        match_case: bool = False,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Find and replace text across the sheet or ``cell_range``."""
        needle = str(find_text or "")
        repl = str(replace_text or "")
        if not needle:
            return {"ok": True, "replaced_count": 0}
        sr, sc = (1, 1)
        if str(cell_range or "").strip():
            sr, sc, _, _ = _parse_range_ref(cell_range)
        matrix = ShimoOnlineSheet.web_read_range(sheet_obj, cell_range=cell_range, sheet_name=sheet_name)
        replaced = 0
        pattern = re.compile(re.escape(needle), 0 if match_case else re.IGNORECASE)
        for dr, row in enumerate(matrix):
            for dc, val in enumerate(row):
                s_val = "" if val is None else str(val)
                new_val, n = pattern.subn(repl, s_val)
                if n > 0:
                    cell_ref = f"{_index_to_col_letter(sc + dc)}{sr + dr}"
                    ShimoOnlineSheet.web_write_cell(sheet_obj, cell=cell_ref, value=new_val, sheet_name=sheet_name)
                    replaced += 1
        return {"ok": True, "replaced_count": replaced}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("col", types="Any", formType=_INPUT_FORM),
            atomicMg.param("operator", types="Str", formType=_INPUT_FORM),
            atomicMg.param("value", types="Any", required=False, formType=_INPUT_FORM),
            atomicMg.param("has_header", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("filtered_rows", types="List", formType=_RESULT_FORM)],
    )
    def web_filter_rows(
        sheet_obj: Any,
        col: Any,
        operator: str = "==",
        value: Any = "",
        has_header: bool = True,
        sheet_name: str = "",
    ) -> list[dict[str, Any]]:
        """Filter rows where column ``col`` satisfies ``operator`` against ``value``."""
        c_idx = _col_letter_to_index(str(col)) - 1
        matrix = ShimoOnlineSheet.web_read_range(sheet_obj, cell_range="", sheet_name=sheet_name)
        start = 1 if has_header else 0
        out: list[dict[str, Any]] = []
        for idx in range(start, len(matrix)):
            row = matrix[idx]
            cell_v = row[c_idx] if c_idx < len(row) else ""
            if _match_condition(cell_v, operator, value):
                out.append({"row_index": idx + 1, "values": row})
        return out

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("col", types="Any", formType=_INPUT_FORM),
            atomicMg.param("operator", types="Str", formType=_INPUT_FORM),
            atomicMg.param("value", types="Any", required=False, formType=_INPUT_FORM),
            atomicMg.param("has_header", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_delete_rows_by_condition(
        sheet_obj: Any,
        col: Any,
        operator: str = "==",
        value: Any = "",
        has_header: bool = True,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Delete all rows matching a column condition (deleted bottom-up to preserve indices)."""
        matched = ShimoOnlineSheet.web_filter_rows(
            sheet_obj, col=col, operator=operator, value=value, has_header=has_header, sheet_name=sheet_name
        )
        deleted_indices = sorted([m["row_index"] for m in matched], reverse=True)
        for r_idx in deleted_indices:
            ShimoOnlineSheet.web_delete_row_col(sheet_obj, kind="row", index=r_idx, count=1, sheet_name=sheet_name)
        return {"ok": True, "deleted_count": len(deleted_indices), "deleted_rows": sorted(deleted_indices)}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("file_path", types="Str", formType=_INPUT_FORM),
            atomicMg.param("cell_range", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_export_csv(
        sheet_obj: Any,
        file_path: str,
        cell_range: str = "",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Export sheet or range data to a local UTF-8 CSV file."""
        rows = ShimoOnlineSheet.web_read_range(sheet_obj, cell_range=cell_range, sheet_name=sheet_name)
        path = os.path.abspath(str(file_path))
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerows(rows)
        return {"ok": True, "file_path": path, "rows": len(rows)}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("file_path", types="Str", formType=_INPUT_FORM),
            atomicMg.param("start_cell", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_import_csv(
        sheet_obj: Any,
        file_path: str,
        start_cell: str = "A1",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Import a local CSV file into the Shimo sheet starting at ``start_cell``."""
        path = os.path.abspath(str(file_path))
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        res = ShimoOnlineSheet.web_write_range(sheet_obj, data=rows, start_cell=start_cell or "A1", sheet_name=sheet_name)
        res["file_path"] = path
        return res

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_range", types="Str", formType=_INPUT_FORM),
            atomicMg.param("bold", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param("italic", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param("font_color", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("bg_color", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("font_size", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_set_cell_style(
        sheet_obj: Any,
        cell_range: str,
        bold: bool | None = None,
        italic: bool | None = None,
        font_color: str = "",
        bg_color: str = "",
        font_size: int = 0,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Apply font/background styles to ``cell_range``."""
        _parse_range_ref(cell_range)
        style: dict[str, Any] = {}
        if bold is not None:
            style["bold"] = bool(bold)
        if italic is not None:
            style["italic"] = bool(italic)
        if str(font_color or "").strip():
            style["foreColor"] = str(font_color).strip()
        if str(bg_color or "").strip():
            style["backColor"] = str(bg_color).strip()
        if int(font_size or 0) > 0:
            style["fontSize"] = int(font_size)
        if _is_web_target(sheet_obj):
            return dict(
                _invoke_bridge(
                    sheet_obj,
                    "set_cell_style",
                    {"range": str(cell_range).strip().upper(), "style": style, "sheet_name": str(sheet_name or "").strip()},
                )
            )
        state = _resolve_memory_session(sheet_obj)
        sname, _ = _get_mem_sheet(state, sheet_name)
        state["styles"][(sname, str(cell_range).strip().upper())] = style
        return {"ok": True, "sheet_name": sname, "range": str(cell_range).strip().upper(), "style": style}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_range", types="Str", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_merge_cells(sheet_obj: Any, cell_range: str, sheet_name: str = "") -> dict[str, Any]:
        """Merge cells in ``cell_range``."""
        _parse_range_ref(cell_range)
        if _is_web_target(sheet_obj):
            return dict(
                _invoke_bridge(
                    sheet_obj,
                    "merge_cells",
                    {"range": str(cell_range).strip().upper(), "merge": True, "sheet_name": str(sheet_name or "").strip()},
                )
            )
        state = _resolve_memory_session(sheet_obj)
        sname, _ = _get_mem_sheet(state, sheet_name)
        rg = str(cell_range).strip().upper()
        if (sname, rg) not in state["merged"]:
            state["merged"].append((sname, rg))
        return {"ok": True, "sheet_name": sname, "range": rg, "merged": True}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_range", types="Str", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_unmerge_cells(sheet_obj: Any, cell_range: str, sheet_name: str = "") -> dict[str, Any]:
        """Unmerge cells in ``cell_range``."""
        _parse_range_ref(cell_range)
        if _is_web_target(sheet_obj):
            return dict(
                _invoke_bridge(
                    sheet_obj,
                    "merge_cells",
                    {"range": str(cell_range).strip().upper(), "merge": False, "sheet_name": str(sheet_name or "").strip()},
                )
            )
        state = _resolve_memory_session(sheet_obj)
        sname, _ = _get_mem_sheet(state, sheet_name)
        rg = str(cell_range).strip().upper()
        state["merged"] = [m for m in state["merged"] if m != (sname, rg)]
        return {"ok": True, "sheet_name": sname, "range": rg, "merged": False}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("kind", types="Str", formType=_INPUT_FORM),
            atomicMg.param("index", types="Any", formType=_INPUT_FORM),
            atomicMg.param("count", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_hide_row_col(
        sheet_obj: Any,
        kind: str = "row",
        index: Any = 1,
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Hide rows or columns starting at 1-based ``index``."""
        k = "col" if str(kind or "row").strip().lower() in ("col", "column", "列") else "row"
        idx = _col_letter_to_index(str(index)) if k == "col" else max(1, int(index or 1))
        cnt = max(1, int(count or 1))
        if _is_web_target(sheet_obj):
            return dict(
                _invoke_bridge(
                    sheet_obj,
                    "hide_show_row_col",
                    {"kind": k, "index": idx, "count": cnt, "hide": True, "sheet_name": str(sheet_name or "").strip()},
                )
            )
        state = _resolve_memory_session(sheet_obj)
        sname, _ = _get_mem_sheet(state, sheet_name)
        bucket = state["hidden_rows"] if k == "row" else state["hidden_cols"]
        for i in range(idx, idx + cnt):
            bucket.add((sname, i))
        return {"ok": True, "sheet_name": sname, "kind": k, "index": idx, "count": cnt, "hidden": True}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("kind", types="Str", formType=_INPUT_FORM),
            atomicMg.param("index", types="Any", formType=_INPUT_FORM),
            atomicMg.param("count", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_show_row_col(
        sheet_obj: Any,
        kind: str = "row",
        index: Any = 1,
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Unhide/show rows or columns starting at 1-based ``index``."""
        k = "col" if str(kind or "row").strip().lower() in ("col", "column", "列") else "row"
        idx = _col_letter_to_index(str(index)) if k == "col" else max(1, int(index or 1))
        cnt = max(1, int(count or 1))
        if _is_web_target(sheet_obj):
            return dict(
                _invoke_bridge(
                    sheet_obj,
                    "hide_show_row_col",
                    {"kind": k, "index": idx, "count": cnt, "hide": False, "sheet_name": str(sheet_name or "").strip()},
                )
            )
        state = _resolve_memory_session(sheet_obj)
        sname, _ = _get_mem_sheet(state, sheet_name)
        bucket = state["hidden_rows"] if k == "row" else state["hidden_cols"]
        for i in range(idx, idx + cnt):
            bucket.discard((sname, i))
        return {"ok": True, "sheet_name": sname, "kind": k, "index": idx, "count": cnt, "hidden": False}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("kind", types="Str", formType=_INPUT_FORM),
            atomicMg.param("index", types="Any", formType=_INPUT_FORM),
            atomicMg.param("size", types="Int", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_set_row_col_size(
        sheet_obj: Any,
        kind: str = "row",
        index: Any = 1,
        size: int = 24,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Set row height or column width (in pixels) at 1-based ``index``."""
        k = "col" if str(kind or "row").strip().lower() in ("col", "column", "列") else "row"
        idx = _col_letter_to_index(str(index)) if k == "col" else max(1, int(index or 1))
        px = max(1, int(size or 24))
        if _is_web_target(sheet_obj):
            return dict(
                _invoke_bridge(
                    sheet_obj,
                    "set_row_col_size",
                    {"kind": k, "index": idx, "size": px, "sheet_name": str(sheet_name or "").strip()},
                )
            )
        state = _resolve_memory_session(sheet_obj)
        sname, _ = _get_mem_sheet(state, sheet_name)
        target_map = state["row_heights"] if k == "row" else state["col_widths"]
        target_map[(sname, idx)] = px
        return {"ok": True, "sheet_name": sname, "kind": k, "index": idx, "size": px}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_values", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_batch_write_cells(
        sheet_obj: Any,
        cell_values: dict[str, Any] | list[dict[str, Any]],
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Batch write multiple non-contiguous cells given a dict or ``[{"cell", "value"}]`` list."""
        pairs: list[tuple[str, Any]] = []
        if isinstance(cell_values, dict):
            pairs = list(cell_values.items())
        elif isinstance(cell_values, list):
            for item in cell_values:
                if isinstance(item, dict) and "cell" in item:
                    pairs.append((str(item["cell"]), item.get("value", "")))
        for ref, val in pairs:
            ShimoOnlineSheet.web_write_cell(sheet_obj, cell=ref, value=val, sheet_name=sheet_name)
        return {"ok": True, "sheet_name": str(sheet_name or "").strip(), "updated_cells": len(pairs)}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("source_sheet", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("new_sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_duplicate_sheet(
        sheet_obj: Any,
        source_sheet: str = "",
        new_sheet_name: str = "",
    ) -> dict[str, Any]:
        """Duplicate an existing Shimo worksheet into a new sheet."""
        src = str(source_sheet or "").strip()
        if not _is_web_target(sheet_obj):
            state = _resolve_memory_session(sheet_obj)
            src_name, src_grid = _get_mem_sheet(state, src)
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
            state["active_sheet"] = dst_name
            return {"ok": True, "source_sheet": src_name, "new_sheet_name": dst_name, "active_sheet": dst_name}
        data = ShimoOnlineSheet.web_read_range(sheet_obj, cell_range="", sheet_name=src)
        dst = str(new_sheet_name or "").strip() or (f"{src}_copy" if src else "")
        created = ShimoOnlineSheet.web_add_sheet(sheet_obj, sheet_name=dst)
        target_name = str(created.get("sheet_name") or created.get("active_sheet") or dst).strip()
        if data:
            ShimoOnlineSheet.web_write_range(sheet_obj, data=data, start_cell="A1", sheet_name=target_name)
        return {"ok": True, "source_sheet": src, "new_sheet_name": target_name, "rows": len(data)}

    @staticmethod
    @atomicMg.atomic(
        "ShimoOnlineSheet",
        inputList=[
            atomicMg.param("sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("source_range", types="Str", formType=_INPUT_FORM),
            atomicMg.param("target_cell", types="Str", formType=_INPUT_FORM),
            atomicMg.param("source_sheet", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("target_sheet", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_copy_and_paste_range(
        sheet_obj: Any,
        source_range: str,
        target_cell: str,
        source_sheet: str = "",
        target_sheet: str = "",
    ) -> dict[str, Any]:
        """Copy ``source_range`` and paste directly into ``target_cell`` (supports cross-sheet copy/paste)."""
        ShimoOnlineSheet.web_copy_range(sheet_obj, cell_range=source_range, sheet_name=source_sheet)
        pasted = ShimoOnlineSheet.web_paste_range(
            sheet_obj,
            target_cell=target_cell,
            sheet_name=target_sheet or source_sheet,
        )
        return {
            "ok": True,
            "source_range": source_range,
            "target_cell": target_cell,
            "pasted_cells": int(pasted.get("pasted_cells", 0)),
        }
