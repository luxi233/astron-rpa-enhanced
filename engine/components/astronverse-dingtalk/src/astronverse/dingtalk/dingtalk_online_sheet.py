"""Web-mode DingTalk Online Spreadsheet (alidocs.dingtalk.com) automation (zero developer app required).

Works on both portal-embedded DingTalk Sheets (``alidocs.dingtalk.com/i/nodes/...`` via
same-origin ``#wiki-new-sheet-iframe``) and direct SpreadsheetV2 pages
(``alidocs.dingtalk.com/spreadsheetv2/...``).

Architecture:
- Lifecycle: ``Browser Web Object / CDP Session`` -> ``web_init_sheet`` (钉钉表格初始化)
  -> ``dingtalk_sheet_obj`` (已初始化的钉钉表格对象) -> read/write/select/sheet/row-col commands.
- Page engine: Direct Main World bridge onto live-verified SpreadsheetV2 React Fiber ``editor``
  controller (``getSheetsInfo``, ``getCurrentSheetId``, ``setCurrentSheetId``, ``insertSheet``,
  ``renameSheet``, ``deleteSheet``, ``setActiveCell``, ``setActiveCellAndSelections``,
  ``queryActiveCell``, ``queryCells``, ``setCellValue``, ``clearCellValues``, ``clearStyle``,
  ``clearAll``, ``insertRows``, ``deleteRows``, ``insertCols``, ``deleteCols``).
- Dual browser mode: Supports both standard ``astronverse-browser`` ``Browser`` objects
  (via ``runJS`` with ``world="MAIN"``) and ``ControlledBrowser`` CDP ``session_id`` strings.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg
from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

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
    AtomicOption(label="显示文本 (showValue)", value="text"),
    AtomicOption(label="原始值 (value)", value="value"),
]

_DISCONNECT_ERR = (
    "钉钉在线表格交互连接已断开（网页可能已刷新、跳转或尚未初始化），"
    "请重新执行「钉钉表格初始化」指令后再继续操作。"
)


def _col_to_index(col: str | int) -> int:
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


def _is_dingtalk_sheet_obj(obj: Any) -> bool:
    return isinstance(obj, dict) and obj.get("__type__") == "dingtalk_web_sheet"


def _is_browser_ext_obj(obj: Any) -> bool:
    return obj is not None and hasattr(obj, "send_browser_extension") and hasattr(obj, "browser_type")


def _unwrap_ext_resp(resp: Any) -> Any:
    if isinstance(resp, dict) and "data" in resp and len(resp) <= 3 and "ok" not in resp:
        return resp["data"]
    return resp


def _eval_js_raw(target: Any, body_js: str, arg: Any = None) -> Any:
    """Execute an async JS function ``async (arg) => { ... }`` in the page's Main World."""
    arg_json = json.dumps(arg, ensure_ascii=False)
    if _is_dingtalk_sheet_obj(target):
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
        wrapped = f"async (arg) => {{\n{body_js}\n}}"
        return sess.page.evaluate(wrapped, arg)

    raise ValueError(
        "无效的网页对象：请传入「钉钉表格初始化」返回的已初始化对象，"
        "或浏览器指令返回的网页对象 / 受控浏览器会话 ID。"
    )


_DINGTALK_BRIDGE_INSTALL_JS = r"""
const token = arg.token;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function getSheetWindow() {
  const f = document.getElementById('wiki-new-sheet-iframe')
    || document.querySelector('iframe[src*="spreadsheet"]');
  try {
    if (f && f.contentWindow && f.contentWindow.document) return f.contentWindow;
  } catch (e) {}
  return window;
}

function getEditor() {
  const w = getSheetWindow();
  const d = w.document;
  const roots = [
    d.querySelector('.wd3-sheet-tabs'),
    d.querySelector('canvas'),
    d.getElementById('root'),
  ].filter(Boolean);
  for (const el of roots) {
    const fk = Object.keys(el).find(
      (x) => x.startsWith('__reactFiber$') || x.startsWith('__reactInternalInstance$')
    );
    let fib = fk ? el[fk] : null;
    let depth = 0;
    while (fib && depth < 60) {
      const ed = fib.memoizedProps && fib.memoizedProps.editor;
      if (ed && typeof ed.getSheetsInfo === 'function') return ed;
      fib = fib.return;
      depth++;
    }
  }
  return null;
}

function colLettersToZeroIdx(letters) {
  let n = 0;
  for (const ch of String(letters || '').toUpperCase()) {
    n = n * 26 + (ch.charCodeAt(0) - 64);
  }
  return Math.max(0, n - 1);
}

function parseA1Range(rangeStr, defaultEndRow, defaultEndCol) {
  const raw = String(rangeStr || '').trim().toUpperCase();
  if (!raw) {
    return {
      startRow: 0,
      startCol: 0,
      endRow: Math.max(0, defaultEndRow || 0),
      endCol: Math.max(0, defaultEndCol || 0),
    };
  }
  const parts = raw.split(':');
  const parseCell = (c) => {
    const m = c.trim().match(/^([A-Z]+)([0-9]+)$/);
    if (!m) throw new Error('无效的单元格区域地址: ' + rangeStr);
    return { row: Math.max(0, parseInt(m[2], 10) - 1), col: colLettersToZeroIdx(m[1]) };
  };
  const p1 = parseCell(parts[0]);
  const p2 = parts.length > 1 ? parseCell(parts[1]) : p1;
  return {
    startRow: Math.min(p1.row, p2.row),
    startCol: Math.min(p1.col, p2.col),
    endRow: Math.max(p1.row, p2.row),
    endCol: Math.max(p1.col, p2.col),
  };
}

function extractCellVal(cell, valueType) {
  if (!cell) return '';
  const p = cell.payload || cell;
  if (valueType === 'value') {
    if (p.value !== undefined && p.value !== null) return String(p.value);
    if (p.editValue !== undefined && p.editValue !== null) return String(p.editValue);
    if (p.showValue !== undefined && p.showValue !== null) return String(p.showValue);
    return '';
  }
  if (p.showValue !== undefined && p.showValue !== null) return String(p.showValue);
  if (p.value !== undefined && p.value !== null) return String(p.value);
  if (p.editValue !== undefined && p.editValue !== null) return String(p.editValue);
  return '';
}

function resolveSheet(ed, sheetName) {
  const list = ed.getSheetsInfo() || [];
  if (!sheetName) {
    const curId = ed.getCurrentSheetId();
    return list.find((s) => s.id === curId) || list[0] || null;
  }
  const target = String(sheetName).trim();
  const found = list.find((s) => String(s.title || '') === target || String(s.id || '') === target);
  if (!found) {
    throw new Error(`找不到名为 "${target}" 的 Sheet 页（当前可用：${list.map((s) => s.title).join(', ')}）。`);
  }
  return found;
}

function normalizeQueryCellsMatrix(raw, rowCount, colCount, valueType) {
  if (!raw) return null;
  if (Array.isArray(raw)) {
    if (raw.length === rowCount && raw.every((r) => Array.isArray(r))) {
      return raw.map((r) => r.map((c) => extractCellVal(c, valueType)));
    }
    if (raw.length > 0 && typeof raw[0] === 'object' && ('row' in raw[0] || 'r' in raw[0])) {
      const mat = Array.from({ length: rowCount }, () => Array(colCount).fill(''));
      for (const item of raw) {
        const rr = 'row' in item ? item.row : item.r;
        const cc = 'col' in item ? item.col : item.c;
        if (rr >= 0 && rr < rowCount && cc >= 0 && cc < colCount) {
          mat[rr][cc] = extractCellVal(item.cell || item, valueType);
        }
      }
      return mat;
    }
  }
  return null;
}

const bridge = {
  token: token,
  initializedAt: Date.now(),
  getEngine() {
    return getEditor() ? 'dingtalk_spreadsheet_v2' : 'dom_fallback';
  },
  listSheets() {
    const ed = getEditor();
    if (!ed) return [];
    return (ed.getSheetsInfo() || []).map((s) => String(s.title || ''));
  },
  getActiveSheetName() {
    const ed = getEditor();
    if (!ed) return '';
    const s = resolveSheet(ed, '');
    return s ? String(s.title || '') : '';
  },
  async switchSheet(sheetName) {
    const ed = getEditor();
    if (!ed) throw new Error('未检测到钉钉表格 editor 实例。');
    const target = resolveSheet(ed, sheetName);
    if (!target) throw new Error(`找不到名为 "${sheetName}" 的 Sheet 页。`);
    if (ed.getCurrentSheetId() !== target.id) {
      ed.setCurrentSheetId(target.id);
      await sleep(150);
    }
    return { sheet_name: target.title, sheet_id: target.id, activated: true, engine: 'dingtalk_spreadsheet_v2' };
  },
  async addSheet(sheetName) {
    const ed = getEditor();
    if (!ed) throw new Error('未检测到钉钉表格 editor 实例。');
    ed.insertSheet();
    await sleep(200);
    const newId = ed.getCurrentSheetId();
    const target = String(sheetName || '').trim();
    if (target) {
      ed.renameSheet(newId, target);
      await sleep(150);
    }
    const cur = resolveSheet(ed, '');
    return {
      sheet_name: cur ? cur.title : target,
      sheet_id: newId,
      created: true,
      engine: 'dingtalk_spreadsheet_v2',
    };
  },
  async renameSheet(oldName, newName) {
    const ed = getEditor();
    if (!ed) throw new Error('未检测到钉钉表格 editor 实例。');
    const targetNew = String(newName || '').trim();
    if (!targetNew) throw new Error('新工作表名称不能为空。');
    const s = resolveSheet(ed, oldName);
    if (!s) throw new Error('未找到目标工作表。');
    ed.renameSheet(s.id, targetNew);
    await sleep(150);
    return { old_name: s.title, new_name: targetNew, renamed: true, engine: 'dingtalk_spreadsheet_v2' };
  },
  async deleteSheet(sheetName) {
    const ed = getEditor();
    if (!ed) throw new Error('未检测到钉钉表格 editor 实例。');
    const list = ed.getSheetsInfo() || [];
    if (list.length <= 1) throw new Error('无法删除最后一个工作表。');
    const s = resolveSheet(ed, sheetName);
    if (!s) throw new Error(`找不到名为 "${sheetName}" 的 Sheet 页。`);
    ed.deleteSheet(s.id);
    await sleep(150);
    return { sheet_name: s.title, deleted: true, engine: 'dingtalk_spreadsheet_v2' };
  },
  async selectRange(cellRange, sheetName) {
    const ed = getEditor();
    if (!ed) throw new Error('未检测到钉钉表格 editor 实例。');
    if (sheetName) await this.switchSheet(sheetName);
    const sheetId = ed.getCurrentSheetId();
    const rect = parseA1Range(cellRange, 0, 0);
    const rowCount = rect.endRow - rect.startRow + 1;
    const colCount = rect.endCol - rect.startCol + 1;
    const activeCoord = { row: rect.startRow, col: rect.startCol, rowCount: 1, colCount: 1, sheetId };
    const selRange = { row: rect.startRow, col: rect.startCol, rowCount, colCount };
    ed.setActiveCellAndSelections(activeCoord, [selRange]);
    await sleep(60);
    return true;
  },
  async getRowColCount(sheetName) {
    const ed = getEditor();
    if (!ed) throw new Error('未检测到钉钉表格 editor 实例。');
    if (sheetName) await this.switchSheet(sheetName);
    const sheetId = ed.getCurrentSheetId();
    const meta = (typeof ed.getSheetMetaById === 'function' && ed.getSheetMetaById(sheetId))
      || (typeof ed.getCurrentSheetMeta === 'function' && ed.getCurrentSheetMeta())
      || {};
    const totalRows = Number(meta.rowSize || 100);
    const totalCols = Number(meta.colSize || 26);
    const scanRows = Math.min(totalRows, 300);
    const scanCols = Math.min(totalCols, 60);
    let maxR = -1;
    let maxC = -1;
    let scanned = false;
    if (typeof ed.queryCells === 'function') {
      try {
        const raw = ed.queryCells(sheetId, { row: 0, col: 0, rowCount: scanRows, colCount: scanCols });
        const mat = normalizeQueryCellsMatrix(raw, scanRows, scanCols, 'value');
        if (mat) {
          scanned = true;
          for (let r = 0; r < mat.length; r++) {
            for (let c = 0; c < mat[r].length; c++) {
              if (mat[r][c] !== '') {
                if (r > maxR) maxR = r;
                if (c > maxC) maxC = c;
              }
            }
          }
        }
      } catch (e) {}
    }
    const usedRows = scanned ? (maxR + 1) : totalRows;
    const usedCols = scanned ? (maxC + 1) : totalCols;
    return {
      row_count: usedRows,
      col_count: usedCols,
      used_row_count: usedRows,
      used_col_count: usedCols,
      sheet_total_rows: totalRows,
      sheet_total_cols: totalCols,
      first_free_row: usedRows + 1,
      first_free_col: usedCols + 1,
      engine: 'dingtalk_spreadsheet_v2',
    };
  },
  async readRange(cellRange, sheetName, valueType) {
    const ed = getEditor();
    if (!ed) throw new Error('未检测到钉钉表格 editor 实例。');
    if (sheetName) await this.switchSheet(sheetName);
    const sheetId = ed.getCurrentSheetId();
    let endR = 0;
    let endC = 0;
    if (!cellRange) {
      const cnt = await this.getRowColCount('');
      endR = Math.max(0, cnt.used_row_count - 1);
      endC = Math.max(0, cnt.used_col_count - 1);
    }
    const rect = parseA1Range(cellRange, endR, endC);
    const rowCount = rect.endRow - rect.startRow + 1;
    const colCount = rect.endCol - rect.startCol + 1;
    const vType = valueType || 'text';

    if (typeof ed.queryCells === 'function') {
      try {
        const raw = ed.queryCells(sheetId, { row: rect.startRow, col: rect.startCol, rowCount, colCount });
        const mat = normalizeQueryCellsMatrix(raw, rowCount, colCount, vType);
        if (mat) return { values: mat, engine: 'dingtalk_spreadsheet_v2' };
      } catch (e) {}
    }

    // Fallback: move active cell and read via queryActiveCell()
    const rows = [];
    for (let r = rect.startRow; r <= rect.endRow; r++) {
      const rowArr = [];
      for (let c = rect.startCol; c <= rect.endCol; c++) {
        ed.setActiveCell({ row: r, col: c, rowCount: 1, colCount: 1, sheetId });
        const cell = typeof ed.queryActiveCell === 'function' ? ed.queryActiveCell() : null;
        rowArr.push(extractCellVal(cell, vType));
      }
      rows.push(rowArr);
    }
    return { values: rows, engine: 'dingtalk_spreadsheet_v2' };
  },
  async writeRange(cellRange, values, sheetName) {
    const ed = getEditor();
    if (!ed) throw new Error('未检测到钉钉表格 editor 实例。');
    if (sheetName) await this.switchSheet(sheetName);
    const sheetId = ed.getCurrentSheetId();
    const rect = parseA1Range(cellRange, 0, 0);
    for (let i = 0; i < values.length; i++) {
      const row = Array.isArray(values[i]) ? values[i] : [values[i]];
      for (let j = 0; j < row.length; j++) {
        const coord = { row: rect.startRow + i, col: rect.startCol + j, rowCount: 1, colCount: 1, sheetId };
        ed.setActiveCellAndSelections(coord, [{ row: coord.row, col: coord.col, rowCount: 1, colCount: 1 }]);
        ed.setCellValue(row[j] === null || row[j] === undefined ? '' : row[j]);
      }
    }
    await sleep(80);
    return { written_rows: values.length, engine: 'dingtalk_spreadsheet_v2' };
  },
  async clearRange(cellRange, clearMode, sheetName) {
    const ed = getEditor();
    if (!ed) throw new Error('未检测到钉钉表格 editor 实例。');
    if (sheetName) await this.switchSheet(sheetName);
    let endR = 0;
    let endC = 0;
    if (!cellRange) {
      const cnt = await this.getRowColCount('');
      endR = Math.max(0, cnt.used_row_count - 1);
      endC = Math.max(0, cnt.used_col_count - 1);
    }
    const rect = parseA1Range(cellRange, endR, endC);
    const sheetId = ed.getCurrentSheetId();
    const rowCount = rect.endRow - rect.startRow + 1;
    const colCount = rect.endCol - rect.startCol + 1;
    const coord = { row: rect.startRow, col: rect.startCol, rowCount: 1, colCount: 1, sheetId };
    ed.setActiveCellAndSelections(coord, [{ row: rect.startRow, col: rect.startCol, rowCount, colCount }]);
    await sleep(40);
    if (clearMode === 'all' && typeof ed.clearAll === 'function') {
      ed.clearAll();
    } else if (clearMode === 'formats' && typeof ed.clearStyle === 'function') {
      ed.clearStyle();
    } else {
      ed.clearCellValues();
    }
    await sleep(80);
    return { range: cellRange || 'usedRange', clear_mode: clearMode || 'contents', cleared: true, engine: 'dingtalk_spreadsheet_v2' };
  },
  async insertRowCol(targetType, indexZeroBased, count, sheetName) {
    const ed = getEditor();
    if (!ed) throw new Error('未检测到钉钉表格 editor 实例。');
    if (sheetName) await this.switchSheet(sheetName);
    const sheetId = ed.getCurrentSheetId();
    const meta = (typeof ed.getCurrentSheetMeta === 'function' && ed.getCurrentSheetMeta()) || {};
    if (targetType === 'col') {
      const totalRows = Number(meta.rowSize || 100);
      const coord = { row: 0, col: indexZeroBased, rowCount: 1, colCount: 1, sheetId };
      ed.setActiveCellAndSelections(coord, [{ row: 0, col: indexZeroBased, rowCount: totalRows, colCount: 1 }]);
      await sleep(40);
      ed.insertCols(0, count);
    } else {
      const totalCols = Number(meta.colSize || 26);
      const coord = { row: indexZeroBased, col: 0, rowCount: 1, colCount: 1, sheetId };
      ed.setActiveCellAndSelections(coord, [{ row: indexZeroBased, col: 0, rowCount: 1, colCount: totalCols }]);
      await sleep(40);
      ed.insertRows(0, count);
    }
    await sleep(120);
    return { target_type: targetType, index: indexZeroBased + 1, count, inserted: true, engine: 'dingtalk_spreadsheet_v2' };
  },
  async deleteRowCol(targetType, indexZeroBased, count, sheetName) {
    const ed = getEditor();
    if (!ed) throw new Error('未检测到钉钉表格 editor 实例。');
    if (sheetName) await this.switchSheet(sheetName);
    const sheetId = ed.getCurrentSheetId();
    const meta = (typeof ed.getCurrentSheetMeta === 'function' && ed.getCurrentSheetMeta()) || {};
    if (targetType === 'col') {
      const totalRows = Number(meta.rowSize || 100);
      const coord = { row: 0, col: indexZeroBased, rowCount: 1, colCount: 1, sheetId };
      ed.setActiveCellAndSelections(coord, [{ row: 0, col: indexZeroBased, rowCount: totalRows, colCount: count }]);
      await sleep(40);
      ed.deleteCols();
    } else {
      const totalCols = Number(meta.colSize || 26);
      const coord = { row: indexZeroBased, col: 0, rowCount: 1, colCount: 1, sheetId };
      ed.setActiveCellAndSelections(coord, [{ row: indexZeroBased, col: 0, rowCount: count, colCount: totalCols }]);
      await sleep(40);
      ed.deleteRows();
    }
    await sleep(120);
    return { target_type: targetType, index: indexZeroBased + 1, count, deleted: true, engine: 'dingtalk_spreadsheet_v2' };
  },
  async setCellStyle(cellRange, bgColor, fontColor, sheetName) {
    if (sheetName) await this.switchSheet(sheetName, false);
    const ed = getEditor();
    const coord = parseA1Range(cellRange, 0, 0);
    ed.setActiveCellAndSelections(
      { row: coord.startRow, col: coord.startCol },
      [{ row: coord.startRow, col: coord.startCol, rowCount: coord.endRow - coord.startRow + 1, colCount: coord.endCol - coord.startCol + 1 }]
    );
    if (bgColor) ed.setBackgroundColor(String(bgColor).trim());
    if (fontColor) ed.setFontColor(String(fontColor).trim());
    await sleep(80);
    return { range: cellRange, bg_color: bgColor || '', font_color: fontColor || '', styled: true, engine: 'dingtalk_spreadsheet_v2' };
  },
  async mergeCells(cellRange, sheetName) {
    if (sheetName) await this.switchSheet(sheetName, false);
    const ed = getEditor();
    const coord = parseA1Range(cellRange, 0, 0);
    ed.setActiveCellAndSelections(
      { row: coord.startRow, col: coord.startCol },
      [{ row: coord.startRow, col: coord.startCol, rowCount: coord.endRow - coord.startRow + 1, colCount: coord.endCol - coord.startCol + 1 }]
    );
    ed.mergeCells({ hAlignCenter: true });
    await sleep(80);
    return { range: cellRange, merged: true, engine: 'dingtalk_spreadsheet_v2' };
  },
  async unmergeCells(cellRange, sheetName) {
    if (sheetName) await this.switchSheet(sheetName, false);
    const ed = getEditor();
    const coord = parseA1Range(cellRange, 0, 0);
    ed.setActiveCellAndSelections(
      { row: coord.startRow, col: coord.startCol },
      [{ row: coord.startRow, col: coord.startCol, rowCount: coord.endRow - coord.startRow + 1, colCount: coord.endCol - coord.startCol + 1 }]
    );
    ed.splitCells();
    await sleep(80);
    return { range: cellRange, unmerged: true, engine: 'dingtalk_spreadsheet_v2' };
  },
  async setRowColHidden(targetType, indexZeroBased, count, hidden, sheetName) {
    if (sheetName) await this.switchSheet(sheetName, false);
    const ed = getEditor();
    const n = Math.max(1, count);
    if (hidden) {
      for (let i = 0; i < n; i++) {
        if (targetType === 'col') ed.setColWidth(indexZeroBased + i, 0);
        else ed.setRowHeight(indexZeroBased + i, 0);
      }
    } else {
      if (targetType === 'col') ed.showCols(indexZeroBased, n);
      else ed.showRows(indexZeroBased, n);
    }
    await sleep(80);
    return { target_type: targetType, index: indexZeroBased + 1, count: n, hidden: !!hidden, engine: 'dingtalk_spreadsheet_v2' };
  },
  async setRowColSize(targetType, indexZeroBased, count, size, sheetName) {
    if (sheetName) await this.switchSheet(sheetName, false);
    const ed = getEditor();
    const n = Math.max(1, count);
    const px = Number(size);
    for (let i = 0; i < n; i++) {
      if (targetType === 'col') ed.setColWidth(indexZeroBased + i, px);
      else ed.setRowHeight(indexZeroBased + i, px);
    }
    await sleep(80);
    return { target_type: targetType, index: indexZeroBased + 1, count: n, size: px, engine: 'dingtalk_spreadsheet_v2' };
  },
};

window.__ASTRON_DINGTALK_BRIDGE__ = bridge;
return {
  ok: true,
  token: token,
  url: String(window.location ? window.location.href : ''),
  engine: bridge.getEngine(),
  sheets: bridge.listSheets(),
  active_sheet: bridge.getActiveSheetName(),
};
"""


def _invoke_bridge(
    dingtalk_sheet_obj: Any,
    action: str,
    payload: dict[str, Any] | None = None,
) -> Any:
    if not _is_dingtalk_sheet_obj(dingtalk_sheet_obj):
        dingtalk_sheet_obj = DingTalkOnlineSheet.web_init_sheet(browser_obj=dingtalk_sheet_obj, auto_reinit=True)

    expected_token = dingtalk_sheet_obj.get("bridge_token", "")
    call_js = r"""
const b = window.__ASTRON_DINGTALK_BRIDGE__;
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
    active_sheet: b.getActiveSheetName(),
    sheets: b.listSheets(),
  };
}
if (act === 'list_sheets') return { ok: true, data: b.listSheets() };
if (act === 'switch_sheet') return { ok: true, data: await b.switchSheet(p.sheet_name) };
if (act === 'add_sheet') return { ok: true, data: await b.addSheet(p.sheet_name) };
if (act === 'rename_sheet') return { ok: true, data: await b.renameSheet(p.old_name, p.new_name) };
if (act === 'delete_sheet') return { ok: true, data: await b.deleteSheet(p.sheet_name) };
if (act === 'select_range') return { ok: true, data: await b.selectRange(p.cell_range, p.sheet_name) };
if (act === 'get_row_col_count') return { ok: true, data: await b.getRowColCount(p.sheet_name) };
if (act === 'read_range') return { ok: true, data: await b.readRange(p.cell_range, p.sheet_name, p.value_type) };
if (act === 'write_range') return { ok: true, data: await b.writeRange(p.cell_range, p.values, p.sheet_name) };
if (act === 'clear_range') return { ok: true, data: await b.clearRange(p.cell_range, p.clear_mode, p.sheet_name) };
if (act === 'insert_row_col') return { ok: true, data: await b.insertRowCol(p.target_type, p.index_zero, p.count, p.sheet_name) };
if (act === 'delete_row_col') return { ok: true, data: await b.deleteRowCol(p.target_type, p.index_zero, p.count, p.sheet_name) };
if (act === 'set_cell_style') return { ok: true, data: await b.setCellStyle(p.cell_range, p.bg_color, p.font_color, p.sheet_name) };
if (act === 'merge_cells') return { ok: true, data: await b.mergeCells(p.cell_range, p.sheet_name) };
if (act === 'unmerge_cells') return { ok: true, data: await b.unmergeCells(p.cell_range, p.sheet_name) };
if (act === 'hide_row_col') return { ok: true, data: await b.setRowColHidden(p.target_type, p.index_zero, p.count, true, p.sheet_name) };
if (act === 'show_row_col') return { ok: true, data: await b.setRowColHidden(p.target_type, p.index_zero, p.count, false, p.sheet_name) };
if (act === 'set_row_col_size') return { ok: true, data: await b.setRowColSize(p.target_type, p.index_zero, p.count, p.size, p.sheet_name) };
throw new Error('Unknown DingTalk sheet bridge action: ' + act);
"""
    res = _eval_js_raw(
        dingtalk_sheet_obj,
        call_js,
        {"expected_token": expected_token, "action": action, "payload": payload or {}},
    )

    if isinstance(res, dict) and res.get("__disconnected__"):
        if dingtalk_sheet_obj.get("auto_reinit"):
            refreshed = DingTalkOnlineSheet.web_init_sheet(
                browser_obj=dingtalk_sheet_obj,
                auto_reinit=True,
            )
            dingtalk_sheet_obj.update(refreshed)
            res = _eval_js_raw(
                dingtalk_sheet_obj,
                call_js,
                {
                    "expected_token": dingtalk_sheet_obj["bridge_token"],
                    "action": action,
                    "payload": payload or {},
                },
            )
        else:
            if action == "ping":
                return {
                    "connected": False,
                    "reason": _DISCONNECT_ERR,
                    "url": dingtalk_sheet_obj.get("url", ""),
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


class DingTalkOnlineSheet:
    """Web-mode DingTalk Online Spreadsheet atomic operations."""

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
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
        ],
        outputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
                types="Dict",
                formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value),
            )
        ],
    )
    def web_init_sheet(
        browser_obj: Any,
        auto_reinit: bool = False,
    ) -> dict[str, Any]:
        """钉钉表格初始化：与已打开的钉钉在线表格建立交互连接。"""
        underlying = browser_obj
        if _is_dingtalk_sheet_obj(browser_obj):
            underlying = (
                browser_obj.get("browser_obj")
                if browser_obj.get("mode") == "browser_ext"
                else browser_obj.get("session_id")
            )

        mode = "browser_ext" if _is_browser_ext_obj(underlying) else "cdp"
        token = f"dingtalk_bridge_{uuid.uuid4().hex[:16]}"
        info = _eval_js_raw(underlying, _DINGTALK_BRIDGE_INSTALL_JS, {"token": token})
        if not isinstance(info, dict) or not info.get("ok"):
            raise RuntimeError(
                "钉钉表格初始化失败：未能向当前网页注入交互桥接脚本，请确认已打开钉钉在线表格页面且插件已更新启用。"
            )

        return {
            "__type__": "dingtalk_web_sheet",
            "bridge_token": token,
            "mode": mode,
            "browser_obj": underlying if mode == "browser_ext" else None,
            "session_id": str(underlying) if mode == "cdp" else "",
            "url": str(info.get("url", "")),
            "engine": str(info.get("engine", "dom_fallback")),
            "sheets": list(info.get("sheets") or []),
            "active_sheet": str(info.get("active_sheet", "")),
            "auto_reinit": bool(auto_reinit),
            "initialized_at": time.time(),
        }

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
    def web_check_connection(dingtalk_sheet_obj: Any) -> dict[str, Any]:
        """检查已初始化的钉钉在线表格连接是否有效。"""
        return dict(_invoke_bridge(dingtalk_sheet_obj, "ping"))

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("sheets", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_list_sheets(dingtalk_sheet_obj: Any) -> list[str]:
        """获取钉钉在线表格的所有 Sheet 页名称列表。"""
        names = _invoke_bridge(dingtalk_sheet_obj, "list_sheets", {})
        return [str(n) for n in (names or [])]

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        ],
        outputList=[
            atomicMg.param("selected", types="Bool", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_select_cell(dingtalk_sheet_obj: Any, cell: str, sheet_name: str = "") -> bool:
        """选中钉钉在线表格中的指定单元格（如 A1）。"""
        ref = _normalize_cell_ref(cell)
        return bool(
            _invoke_bridge(
                dingtalk_sheet_obj,
                "select_range",
                {"cell_range": ref, "sheet_name": sheet_name.strip() if sheet_name else ""},
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
            atomicMg.param("selected", types="Bool", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_select_range(dingtalk_sheet_obj: Any, cell_range: str, sheet_name: str = "") -> bool:
        """选中钉钉在线表格中的指定区域（如 A1:D10）。"""
        return bool(
            _invoke_bridge(
                dingtalk_sheet_obj,
                "select_range",
                {"cell_range": str(cell_range or "").strip(), "sheet_name": sheet_name.strip() if sheet_name else ""},
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
    def web_get_row_col_count(dingtalk_sheet_obj: Any, sheet_name: str = "") -> dict[str, Any]:
        """读取钉钉在线表格当前或指定 Sheet 页的已使用总行数、总列数及首个可用空行。"""
        return dict(
            _invoke_bridge(
                dingtalk_sheet_obj,
                "get_row_col_count",
                {"sheet_name": sheet_name.strip() if sheet_name else ""},
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
            atomicMg.param("values", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_read_range(
        dingtalk_sheet_obj: Any,
        cell_range: str = "",
        sheet_name: str = "",
        value_type: str = "text",
    ) -> list[list[str]]:
        """读取钉钉在线表格指定区域（留空则读取整个已使用区域）的二维数据。"""
        raw = _invoke_bridge(
            dingtalk_sheet_obj,
            "read_range",
            {
                "cell_range": cell_range.strip() if cell_range else "",
                "sheet_name": sheet_name.strip() if sheet_name else "",
                "value_type": value_type or "text",
            },
        )
        rows = raw.get("values") if isinstance(raw, dict) else []
        return [["" if c is None else str(c) for c in r] for r in (rows or [])]

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        cell: str,
        sheet_name: str = "",
        value_type: str = "text",
    ) -> str:
        """读取钉钉在线表格指定单元格的内容。"""
        ref = _normalize_cell_ref(cell)
        rows = DingTalkOnlineSheet.web_read_range(
            dingtalk_sheet_obj=dingtalk_sheet_obj,
            cell_range=ref,
            sheet_name=sheet_name,
            value_type=value_type,
        )
        return str(rows[0][0]) if (rows and rows[0]) else ""

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        ],
        outputList=[
            atomicMg.param("written_rows", types="Int", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_write_range(
        dingtalk_sheet_obj: Any,
        cell_range: str,
        values: list[Any],
        sheet_name: str = "",
    ) -> int:
        """向钉钉在线表格指定起始单元格或区域写入一维/二维数据。"""
        matrix = values if (values and isinstance(values[0], list)) else [list(values)] if values else []
        res = _invoke_bridge(
            dingtalk_sheet_obj,
            "write_range",
            {
                "cell_range": str(cell_range or "").strip(),
                "values": matrix,
                "sheet_name": sheet_name.strip() if sheet_name else "",
            },
        )
        if isinstance(res, dict) and "written_rows" in res:
            return int(res["written_rows"])
        return len(matrix)

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        cell: str,
        value: Any,
        sheet_name: str = "",
    ) -> bool:
        """向钉钉在线表格指定单元格写入单个值。"""
        ref = _normalize_cell_ref(cell)
        DingTalkOnlineSheet.web_write_range(
            dingtalk_sheet_obj=dingtalk_sheet_obj,
            cell_range=ref,
            values=[["" if value is None else value]],
            sheet_name=sheet_name,
        )
        return True

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_switch_sheet(dingtalk_sheet_obj: Any, sheet_name: str) -> dict[str, Any]:
        """切换/激活指定名称的钉钉在线表格 Sheet 页。"""
        return dict(_invoke_bridge(dingtalk_sheet_obj, "switch_sheet", {"sheet_name": str(sheet_name or "").strip()}))

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
    def web_add_sheet(dingtalk_sheet_obj: Any, sheet_name: str = "") -> dict[str, Any]:
        """新建一个钉钉在线表格 Sheet 页（可选指定名称）。"""
        return dict(_invoke_bridge(dingtalk_sheet_obj, "add_sheet", {"sheet_name": sheet_name.strip() if sheet_name else ""}))

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
    def web_rename_sheet(dingtalk_sheet_obj: Any, new_name: str, old_name: str = "") -> dict[str, Any]:
        """重命名钉钉在线表格 Sheet 页（old_name 留空则重命名当前激活表）。"""
        return dict(
            _invoke_bridge(
                dingtalk_sheet_obj,
                "rename_sheet",
                {"old_name": old_name.strip() if old_name else "", "new_name": str(new_name or "").strip()},
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_delete_sheet(dingtalk_sheet_obj: Any, sheet_name: str) -> dict[str, Any]:
        """删除指定名称的钉钉在线表格 Sheet 页。"""
        return dict(_invoke_bridge(dingtalk_sheet_obj, "delete_sheet", {"sheet_name": str(sheet_name or "").strip()}))

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        cell_range: str = "",
        clear_mode: str = "contents",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """清空钉钉在线表格指定区域的内容或格式（留空则清空整个已使用区域）。"""
        return dict(
            _invoke_bridge(
                dingtalk_sheet_obj,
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
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """在钉钉在线表格指定位置插入行或列。"""
        idx_zero = (_col_to_index(index) - 1) if target_type == "col" else max(0, int(str(index).strip()) - 1)
        return dict(
            _invoke_bridge(
                dingtalk_sheet_obj,
                "insert_row_col",
                {
                    "target_type": target_type,
                    "index_zero": idx_zero,
                    "count": max(1, int(count)),
                    "sheet_name": sheet_name.strip() if sheet_name else "",
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """删除钉钉在线表格指定位置的行或列。"""
        idx_zero = (_col_to_index(index) - 1) if target_type == "col" else max(0, int(str(index).strip()) - 1)
        return dict(
            _invoke_bridge(
                dingtalk_sheet_obj,
                "delete_row_col",
                {
                    "target_type": target_type,
                    "index_zero": idx_zero,
                    "count": max(1, int(count)),
                    "sheet_name": sheet_name.strip() if sheet_name else "",
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        rows: list[Any],
        start_col: str = "A",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """向钉钉在线表格末尾第一个可用空行追加一行或多行数据。"""
        if not rows:
            return {"appended_rows": 0, "start_row": 0}
        matrix = rows if isinstance(rows[0], list) else [list(rows)]
        counts = DingTalkOnlineSheet.web_get_row_col_count(
            dingtalk_sheet_obj=dingtalk_sheet_obj, sheet_name=sheet_name
        )
        start_row = int(counts.get("first_free_row", 1))
        max_cols = max((len(r) for r in matrix), default=1)
        c1_idx = _col_to_index(start_col)
        c1 = _index_to_col(c1_idx)
        c2 = _index_to_col(c1_idx + max_cols - 1)
        end_row = start_row + len(matrix) - 1
        written = DingTalkOnlineSheet.web_write_range(
            dingtalk_sheet_obj=dingtalk_sheet_obj,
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
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        row_index: int,
        start_col: str = "A",
        end_col: str = "Z",
        sheet_name: str = "",
    ) -> list[str]:
        """读取钉钉表格指定行的一维数据列表。"""
        r = max(1, int(row_index))
        c1 = _index_to_col(_col_to_index(start_col))
        c2 = _index_to_col(_col_to_index(end_col))
        rows = DingTalkOnlineSheet.web_read_range(
            dingtalk_sheet_obj=dingtalk_sheet_obj,
            cell_range=f"{c1}{r}:{c2}{r}",
            sheet_name=sheet_name,
        )
        return list(rows[0]) if rows else []

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        col: str,
        start_row: int = 1,
        end_row: int = 100,
        sheet_name: str = "",
    ) -> list[str]:
        """读取钉钉表格指定列的一维数据列表。"""
        c = _index_to_col(_col_to_index(col))
        r1 = max(1, int(start_row))
        r2 = max(r1, int(end_row))
        rows = DingTalkOnlineSheet.web_read_range(
            dingtalk_sheet_obj=dingtalk_sheet_obj,
            cell_range=f"{c}{r1}:{c}{r2}",
            sheet_name=sheet_name,
        )
        return [row[0] if row else "" for row in rows]

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        row_index: int,
        values: list[Any],
        start_col: str = "A",
        sheet_name: str = "",
    ) -> int:
        """向钉钉表格指定行按行写入一维数据列表。"""
        row_data = list(values or [])
        if not row_data:
            return 0
        r = max(1, int(row_index))
        c1_idx = _col_to_index(start_col)
        c1 = _index_to_col(c1_idx)
        c2 = _index_to_col(c1_idx + len(row_data) - 1)
        DingTalkOnlineSheet.web_write_range(
            dingtalk_sheet_obj=dingtalk_sheet_obj,
            cell_range=f"{c1}{r}:{c2}{r}",
            values=[row_data],
            sheet_name=sheet_name,
        )
        return len(row_data)

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        col: str,
        values: list[Any],
        start_row: int = 1,
        sheet_name: str = "",
    ) -> int:
        """向钉钉表格指定列按列写入一维数据列表。"""
        col_data = list(values or [])
        if not col_data:
            return 0
        c = _index_to_col(_col_to_index(col))
        r1 = max(1, int(start_row))
        r2 = r1 + len(col_data) - 1
        DingTalkOnlineSheet.web_write_range(
            dingtalk_sheet_obj=dingtalk_sheet_obj,
            cell_range=f"{c}{r1}:{c}{r2}",
            values=[[v] for v in col_data],
            sheet_name=sheet_name,
        )
        return len(col_data)

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """获取钉钉表格工作表第一个可用空行行号和空列列号。"""
        counts = DingTalkOnlineSheet.web_get_row_col_count(dingtalk_sheet_obj=dingtalk_sheet_obj, sheet_name=sheet_name)
        first_row = int(counts.get("first_free_row", int(counts.get("row_count", 0)) + 1))
        first_col = int(counts.get("first_free_col", int(counts.get("col_count", 0)) + 1))
        return {
            "first_free_row": first_row,
            "first_free_col": first_col,
            "first_free_col_letter": _index_to_col(first_col),
            "row_count": int(counts.get("row_count", 0)),
            "col_count": int(counts.get("col_count", 0)),
            "engine": counts.get("engine", ""),
        }

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        col: str = "",
        sheet_name: str = "",
    ) -> int:
        """获取钉钉表格整个工作表或指定列的第一个可用空行行号（从 1 开始）。"""
        counts = DingTalkOnlineSheet.web_get_row_col_count(dingtalk_sheet_obj=dingtalk_sheet_obj, sheet_name=sheet_name)
        used_rows = int(counts.get("row_count", 0))
        if not str(col or "").strip() or used_rows <= 0:
            return int(counts.get("first_free_row", used_rows + 1))
        col_letter = _index_to_col(_col_to_index(col))
        vals = DingTalkOnlineSheet.web_read_column(
            dingtalk_sheet_obj=dingtalk_sheet_obj,
            col=col_letter,
            start_row=1,
            end_row=used_rows,
            sheet_name=sheet_name,
        )
        last_non_empty = 0
        for idx, v in enumerate(vals, start=1):
            if v is not None and str(v).strip() != "":
                last_non_empty = idx
        return last_non_empty + 1

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        cell_range: str = "",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """拷贝钉钉表格指定区域数据到内置剪切板缓存（可配合粘贴指令跨区域/跨表粘贴）。"""
        matrix = DingTalkOnlineSheet.web_read_range(
            dingtalk_sheet_obj=dingtalk_sheet_obj,
            cell_range=cell_range,
            sheet_name=sheet_name,
            value_type="value",
        )
        if isinstance(dingtalk_sheet_obj, dict):
            dingtalk_sheet_obj["_clipboard_matrix"] = matrix
        return {
            "copied": True,
            "rows": len(matrix),
            "cols": len(matrix[0]) if matrix else 0,
            "range": cell_range or "usedRange",
        }

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "target_cell",
                types="Str",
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
        dingtalk_sheet_obj: Any,
        target_cell: str,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """将最近一次拷贝的区域数据粘贴到钉钉表格指定目标起始单元格（如 E1）。"""
        cached = dingtalk_sheet_obj.get("_clipboard_matrix") if isinstance(dingtalk_sheet_obj, dict) else None
        if not cached:
            raise RuntimeError("内置拷贝缓存为空，请先执行「拷贝区域」指令后再粘贴。")
        ref = _normalize_cell_ref(target_cell)
        m = re.match(r"^([A-Z]+)([0-9]+)$", ref)
        c1_idx = _col_to_index(m.group(1))
        r1 = int(m.group(2))
        max_cols = max((len(r) for r in cached), default=1)
        r2 = r1 + len(cached) - 1
        c2 = _index_to_col(c1_idx + max_cols - 1)
        written = DingTalkOnlineSheet.web_write_range(
            dingtalk_sheet_obj=dingtalk_sheet_obj,
            cell_range=f"{m.group(1)}{r1}:{c2}{r2}",
            values=cached,
            sheet_name=sheet_name,
        )
        return {
            "pasted": True,
            "target_cell": ref,
            "range": f"{m.group(1)}{r1}:{c2}{r2}",
            "written_rows": written,
        }

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        keyword: str,
        cell_range: str = "",
        match_mode: str = "contains",
        case_sensitive: bool = False,
        sheet_name: str = "",
    ) -> list[dict[str, Any]]:
        """在钉钉表格中按包含/精确/正则查找单元格，返回所有匹配位置与内容列表。"""

        eff_range = cell_range.strip() if cell_range else ""
        matrix = DingTalkOnlineSheet.web_read_range(dingtalk_sheet_obj=dingtalk_sheet_obj, cell_range=eff_range, sheet_name=sheet_name)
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
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        find_text: str,
        replace_text: str,
        cell_range: str = "",
        match_mode: str = "contains",
        case_sensitive: bool = False,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """在钉钉表格指定区域或全表中批量查找并替换文本。"""

        eff_range = cell_range.strip() if cell_range else ""
        matrix = DingTalkOnlineSheet.web_read_range(dingtalk_sheet_obj=dingtalk_sheet_obj, cell_range=eff_range, sheet_name=sheet_name)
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
                    DingTalkOnlineSheet.web_write_cell(dingtalk_sheet_obj=dingtalk_sheet_obj, cell=cell_ref, value=new_s, sheet_name=sheet_name)
                    changed_cells.append(cell_ref)
        return {"replaced_count": len(changed_cells), "cells": changed_cells}

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        col: str,
        operator: str = "eq",
        value: str = "",
        has_header: bool = True,
        sheet_name: str = "",
    ) -> list[dict[str, Any]]:
        """按指定列条件筛选钉钉表格行数据，返回匹配的行号与整行内容列表。"""

        matrix = DingTalkOnlineSheet.web_read_range(dingtalk_sheet_obj=dingtalk_sheet_obj, cell_range="", sheet_name=sheet_name)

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
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        col: str,
        operator: str = "eq",
        value: str = "",
        has_header: bool = True,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """按指定列条件批量删除钉钉表格匹配行（自动从下往上倒序删除避免行号错位）。"""
        matched = DingTalkOnlineSheet.web_filter_rows(
            dingtalk_sheet_obj=dingtalk_sheet_obj,
            col=col,
            operator=operator,
            value=value,
            has_header=has_header,
            sheet_name=sheet_name,
        )
        row_indices = sorted((int(item["row_index"]) for item in matched), reverse=True)
        for r_idx in row_indices:
            DingTalkOnlineSheet.web_delete_row_col(
                dingtalk_sheet_obj=dingtalk_sheet_obj,
                target_type="row",
                index=str(r_idx),
                count=1,
                sheet_name=sheet_name,
            )
        return {"deleted_count": len(row_indices), "deleted_rows": sorted(row_indices)}

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        file_path: str,
        cell_range: str = "",
        sheet_name: str = "",
        encoding: str = "utf-8-sig",
    ) -> dict[str, Any]:
        """将钉钉表格指定区域或整个工作表导出为本地 CSV 文件。"""
        import csv as _csv
        import pathlib as _pathlib

        eff_range = cell_range.strip() if cell_range else ""
        matrix = DingTalkOnlineSheet.web_read_range(dingtalk_sheet_obj=dingtalk_sheet_obj, cell_range=eff_range, sheet_name=sheet_name)
        base_r, base_c = _parse_range_origin(eff_range)

        out_path = _pathlib.Path(str(file_path).strip())
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding=encoding or "utf-8-sig", newline="") as fp:
            writer = _csv.writer(fp)
            for row in matrix or []:
                writer.writerow(["" if c is None else str(c) for c in row])
        return {"file_path": str(out_path), "exported_rows": len(matrix or [])}

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        file_path: str,
        start_cell: str = "A1",
        import_mode: str = "overwrite",
        sheet_name: str = "",
        encoding: str = "utf-8-sig",
    ) -> dict[str, Any]:
        """将本地 CSV 文件批量导入钉钉表格（支持指定起始单元格覆盖写入或末尾追加）。"""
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
            res = DingTalkOnlineSheet.web_append_data(dingtalk_sheet_obj=dingtalk_sheet_obj, rows=rows, start_col=start_col, sheet_name=sheet_name)
            return {"imported_rows": len(rows), "import_mode": "append", **res}
        ref = _normalize_cell_ref(start_cell or "A1")
        m = re.match(r"^([A-Z]+)([0-9]+)$", ref)
        c1_idx = _col_to_index(m.group(1))
        r1 = int(m.group(2))
        max_cols = max((len(r) for r in rows), default=1)
        r2 = r1 + len(rows) - 1
        c2 = _index_to_col(c1_idx + max_cols - 1)
        target_range = f"{m.group(1)}{r1}:{c2}{r2}"
        written = DingTalkOnlineSheet.web_write_range(dingtalk_sheet_obj=dingtalk_sheet_obj, cell_range=target_range, values=rows, sheet_name=sheet_name)
        return {"imported_rows": written, "import_mode": "overwrite", "range": target_range}

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        cell_range: str,
        bg_color: str = "",
        font_color: str = "",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """设置钉钉表格指定区域单元格的背景色与字体颜色（支持 #RRGGBB 十六进制色值）。"""
        return dict(
            _invoke_bridge(
                dingtalk_sheet_obj,
                "set_cell_style",
                {
                    "cell_range": str(cell_range or "").strip(),
                    "bg_color": bg_color.strip() if bg_color else "",
                    "font_color": font_color.strip() if font_color else "",
                    "sheet_name": sheet_name.strip() if sheet_name else "",
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        cell_range: str,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """合并钉钉表格指定单元格区域（如 A1:C2）。"""
        return dict(
            _invoke_bridge(
                dingtalk_sheet_obj,
                "merge_cells",
                {
                    "cell_range": str(cell_range or "").strip(),
                    "sheet_name": sheet_name.strip() if sheet_name else "",
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        cell_range: str,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """取消合并钉钉表格指定单元格区域（如 A1:C2）。"""
        return dict(
            _invoke_bridge(
                dingtalk_sheet_obj,
                "unmerge_cells",
                {
                    "cell_range": str(cell_range or "").strip(),
                    "sheet_name": sheet_name.strip() if sheet_name else "",
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """隐藏钉钉表格指定的行或列。"""
        n = max(1, int(count))
        idx_zero = (_col_to_index(index) - 1) if target_type == "col" else max(0, int(str(index).strip()) - 1)
        return dict(_invoke_bridge(dingtalk_sheet_obj, "hide_row_col", {"target_type": target_type, "index_zero": idx_zero, "count": n, "sheet_name": sheet_name.strip() if sheet_name else ""}))

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """取消隐藏（显示）钉钉表格指定的行或列。"""
        n = max(1, int(count))
        idx_zero = (_col_to_index(index) - 1) if target_type == "col" else max(0, int(str(index).strip()) - 1)
        return dict(_invoke_bridge(dingtalk_sheet_obj, "show_row_col", {"target_type": target_type, "index_zero": idx_zero, "count": n, "sheet_name": sheet_name.strip() if sheet_name else ""}))

    @staticmethod
    @atomicMg.atomic(
        "DingTalkOnlineSheet",
        inputList=[
            atomicMg.param(
                "dingtalk_sheet_obj",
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
        dingtalk_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        size: float = 30,
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """设置钉钉表格指定行高或列宽。"""
        n = max(1, int(count))
        idx_zero = (_col_to_index(index) - 1) if target_type == "col" else max(0, int(str(index).strip()) - 1)
        return dict(_invoke_bridge(dingtalk_sheet_obj, "set_row_col_size", {"target_type": target_type, "index_zero": idx_zero, "count": n, "size": float(size), "sheet_name": sheet_name.strip() if sheet_name else ""}))
