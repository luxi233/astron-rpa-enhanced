"""Web-mode Google Sheets (docs.google.com/spreadsheets) automation with 38-command parity.

Architecture:
- Lifecycle: ``Browser Web Object / CDP Session`` -> ``web_init_sheet`` (Google表格初始化)
  -> ``google_sheet_obj`` (已初始化的Google表格对象) -> read/write/select/sheet/row-col/style commands.
- Page engine: Direct Main World bridge (``world="MAIN"`` via browser-plugin or CDP ``page.evaluate``)
  running inside the user's already-logged-in ``docs.google.com/spreadsheets`` tab (zero OAuth / API key):
  - **Reads & Counts**: Same-origin ``fetch`` against ``/spreadsheets/d/{id}/gviz/tq?tqx=out:json&headers=0``
    (with automatic fallback to ``/export?format=tsv``) reusing browser session cookies — exact raw & formatted
    values regardless of Canvas rendering or virtual scrolling.
  - **Selection & Writes**: Stable Google Sheets Name Box (``input#t-name-box``) + ``ClipboardEvent('paste')``
    TSV batch paste, identical to the Tencent/Feishu/DingTalk/WPS Web bridges.
  - **Sheet / Row-Col / Style / Merge**: Stable Google Sheets tab bar (``.docs-sheet-tab``, ``.docs-sheet-add-button``)
    and bilingual (EN/ZH) menu/toolbar drivers.
"""

from __future__ import annotations

import csv
import io
import json
import re
import time
import uuid
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg
from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

_INPUT_FORM = AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
_RESULT_FORM = AtomicFormTypeMeta(type=AtomicFormType.RESULT.value)

DEFAULT_GSHEET_NAME_BOX_SELECTOR = "input#t-name-box"
DEFAULT_GSHEET_TAB_SELECTOR = ".docs-sheet-tab"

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
    AtomicOption(label="显示文本 (formattedValue)", value="text"),
    AtomicOption(label="原始值 (value)", value="value"),
]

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

_DISCONNECT_ERR = (
    "Google 在线表格交互连接已断开（网页可能已刷新、跳转或尚未初始化），"
    "请重新执行「Google表格初始化」指令后再继续操作。"
)


def _rows_to_tsv(values: list[list[Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter="\t", lineterminator="\n")
    for row in values:
        writer.writerow(["" if cell is None else str(cell) for cell in row])
    return buf.getvalue().rstrip("\n")


def _col_to_index(col: str | int) -> int:
    if isinstance(col, int):
        return max(1, col)
    s = str(col or "").strip().upper()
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
    op = str(operator or "eq").strip().lower()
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


def _is_gsheet_obj(obj: Any) -> bool:
    return isinstance(obj, dict) and obj.get("__type__") == "google_web_sheet"


def _is_browser_ext_obj(obj: Any) -> bool:
    return obj is not None and hasattr(obj, "send_browser_extension") and hasattr(obj, "browser_type")


def _unwrap_ext_resp(resp: Any) -> Any:
    if isinstance(resp, dict) and "data" in resp and len(resp) <= 3 and "ok" not in resp:
        return resp["data"]
    return resp


def _eval_js_raw(target: Any, body_js: str, arg: Any = None) -> Any:
    """Execute an async JS function ``async (arg) => { ... }`` in the page's Main World."""
    arg_json = json.dumps(arg, ensure_ascii=False)
    if _is_gsheet_obj(target):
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
        "无效的网页对象：请传入「Google表格初始化」返回的已初始化对象，"
        "或浏览器指令返回的网页对象 / 受控浏览器会话 ID。"
    )


_GSHEET_BRIDGE_INSTALL_JS = r"""
const token = arg.token;
const nameBoxSel = arg.name_box_selector || 'input#t-name-box';
const tabSel = arg.tab_selector || '.docs-sheet-tab';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function getSpreadsheetBasePath() {
  const path = String(window.location ? window.location.pathname : '');
  const m = path.match(/(\/spreadsheets(?:\/u\/\d+)?\/d\/[a-zA-Z0-9-_]+)/);
  return m ? m[1] : '';
}

function getSpreadsheetId() {
  const m = String(window.location ? window.location.pathname : '').match(/\/spreadsheets(?:\/u\/\d+)?\/d\/([a-zA-Z0-9-_]+)/);
  return m ? m[1] : '';
}

function getHashGid() {
  const m = String(window.location ? window.location.hash : '').match(/gid=(\d+)/);
  if (m) return m[1];
  const q = String(window.location ? window.location.search : '').match(/[?&]gid=(\d+)/);
  return q ? q[1] : '0';
}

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
    startRowIndex: Math.min(p1.row, p2.row),
    startColIndex: Math.min(p1.col, p2.col),
    endRowIndex: Math.max(p1.row, p2.row),
    endColIndex: Math.max(p1.col, p2.col),
  };
}

function getTabEntries(sel) {
  const tabs = Array.from(document.querySelectorAll(sel || tabSel));
  return tabs.map((el, idx) => {
    const nameEl = el.querySelector('.docs-sheet-tab-name');
    const name = ((nameEl ? nameEl.textContent : el.innerText) || '').trim();
    const idMatch = String(el.id || '').match(/sheet-button-(\d+)/);
    const gid = idMatch ? idMatch[1] : (el.getAttribute('data-gid') || '');
    const active = el.classList.contains('docs-sheet-active-tab') || el.getAttribute('aria-selected') === 'true';
    return { el, name, gid, active, index: idx };
  }).filter((t) => t.name);
}

function resolveSheetMeta(sheetName, sel) {
  const entries = getTabEntries(sel);
  const target = String(sheetName || '').trim();
  if (!target) {
    const active = entries.find((e) => e.active) || entries[0];
    return active || { el: null, name: '', gid: getHashGid(), active: true, index: 0 };
  }
  const found = entries.find((e) => e.name === target);
  if (!found) {
    throw new Error(`找不到名为 "${target}" 的 Sheet 页（当前可用：${entries.map((e) => e.name).join(', ')}）。`);
  }
  return found;
}

function fireMouseClick(el) {
  if (!el) return;
  const opts = { bubbles: true, cancelable: true, view: window, button: 0 };
  el.dispatchEvent(new MouseEvent('mousedown', opts));
  el.dispatchEvent(new MouseEvent('mouseup', opts));
  el.dispatchEvent(new MouseEvent('click', opts));
}

function selectRangeDom(cellRange, sel) {
  const box = document.querySelector(sel || nameBoxSel) || document.querySelector('input#t-name-box');
  if (!box) {
    throw new Error('未找到 Google 表格名称框元素 (input#t-name-box)，请确认当前页面已加载完成。');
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

function getEditorTarget() {
  return (
    document.querySelector('.cell-input') ||
    document.querySelector('#waffle-rich-text-editor') ||
    document.activeElement ||
    document.body
  );
}

function parseTsv(rawText) {
  if (!rawText) return [];
  const norm = rawText.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
  if (!norm.length) return [];
  return norm.split('\n').map((line) => line.split('\t'));
}

async function fetchSheetMatrix(basePath, gid, cellRange) {
  if (!basePath) {
    throw new Error('当前页面 URL 不包含有效的 Google 表格路径 (/spreadsheets/d/...)。');
  }
  // Live-verified: credentials='same-origin' sends cookies on first hop (docs.google.com)
  // and drops credentials on 302 redirect to googleusercontent.com where ACAO='*' passes CORS cleanly.
  const tsvUrl = `${window.location.origin}${basePath}/export?format=tsv&gid=${encodeURIComponent(gid || '0')}`;
  const resp = await fetch(tsvUrl, { credentials: 'same-origin' });
  if (!resp.ok) {
    throw new Error(`无法读取 Google 表格数据（HTTP ${resp.status}），请确认已在浏览器中登录且拥有查看权限。`);
  }
  const allRows = parseTsv(await resp.text());
  const rect = parseA1Range(cellRange);
  if (!rect) return { values: allRows, engine: 'google_web_tsv' };
  const sliced = [];
  for (let r = rect.startRowIndex; r <= rect.endRowIndex; r++) {
    const srcRow = allRows[r] || [];
    const outRow = [];
    for (let c = rect.startColIndex; c <= rect.endColIndex; c++) {
      outRow.push(srcRow[c] !== undefined ? String(srcRow[c]) : '');
    }
    sliced.push(outRow);
  }
  return { values: sliced, engine: 'google_web_tsv' };
}

function findMenuItemByPatterns(patterns) {
  const items = Array.from(document.querySelectorAll('.goog-menuitem'));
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

async function openTopMenuAndClick(menuId, itemPatterns, subItemPatterns) {
  const menuBtn = document.getElementById(menuId);
  if (!menuBtn) throw new Error(`未找到 Google 表格顶部菜单按钮 (#${menuId})。`);
  fireMouseClick(menuBtn);
  await sleep(160);
  const item = findMenuItemByPatterns(itemPatterns);
  if (!item) {
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, bubbles: true }));
    throw new Error(`在菜单 #${menuId} 中未找到目标菜单项。`);
  }
  if (subItemPatterns && subItemPatterns.length) {
    item.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    item.dispatchEvent(new MouseEvent('mouseenter', { bubbles: true }));
    await sleep(160);
    const sub = findMenuItemByPatterns(subItemPatterns);
    if (!sub) {
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, bubbles: true }));
      throw new Error(`在子菜单中未找到目标操作项。`);
    }
    fireMouseClick(sub);
  } else {
    fireMouseClick(item);
  }
  await sleep(150);
  return true;
}

const bridge = {
  token: token,
  initializedAt: Date.now(),
  nameBoxSel: nameBoxSel,
  tabSel: tabSel,
  getEngine() {
    return getSpreadsheetBasePath() ? 'google_web_tsv' : 'google_web_dom';
  },
  listSheets(sel) {
    return getTabEntries(sel).map((e) => e.name);
  },
  getActiveSheet(sel) {
    const entries = getTabEntries(sel);
    const active = entries.find((e) => e.active);
    return active ? active.name : (entries[0] ? entries[0].name : '');
  },
  async switchSheet(sheetName, sel) {
    const meta = resolveSheetMeta(sheetName, sel);
    if (!meta.el) throw new Error(`找不到名为 "${sheetName}" 的 Sheet 页。`);
    if (!meta.active) {
      fireMouseClick(meta.el);
      await sleep(220);
    }
    return { sheet_name: meta.name, gid: meta.gid || getHashGid(), activated: true, engine: this.getEngine() };
  },
  async addSheet(sheetName) {
    const addBtn = document.querySelector('.docs-sheet-add-button');
    if (!addBtn) throw new Error('未找到 Google 表格新建工作表按钮 (.docs-sheet-add-button)。');
    const beforeNames = new Set(this.listSheets());
    fireMouseClick(addBtn);
    await sleep(350);
    const afterEntries = getTabEntries();
    const created = afterEntries.find((e) => !beforeNames.has(e.name)) || afterEntries.find((e) => e.active);
    const createdName = created ? created.name : '';
    const targetName = String(sheetName || '').trim();
    if (targetName && createdName && targetName !== createdName) {
      await this.renameSheet(createdName, targetName);
      return { sheet_name: targetName, gid: created ? created.gid : '', created: true, engine: this.getEngine() };
    }
    return { sheet_name: createdName || targetName, gid: created ? created.gid : '', created: true, engine: this.getEngine() };
  },
  async renameSheet(oldName, newName) {
    const targetNew = String(newName || '').trim();
    if (!targetNew) throw new Error('新工作表名称不能为空。');
    const meta = resolveSheetMeta(oldName);
    if (!meta.el) throw new Error('未找到目标工作表标签。');
    if (!meta.active) {
      fireMouseClick(meta.el);
      await sleep(180);
    }
    const drop = meta.el.querySelector('.docs-sheet-tab-dropdown');
    if (drop) {
      fireMouseClick(drop);
      await sleep(160);
      const renameItem = findMenuItemByPatterns([/^Rename$/i, /^重命名$/]);
      if (renameItem) {
        fireMouseClick(renameItem);
        await sleep(140);
      }
    } else {
      const nameEl = meta.el.querySelector('.docs-sheet-tab-name');
      if (nameEl) nameEl.dispatchEvent(new MouseEvent('dblclick', { bubbles: true, cancelable: true }));
      await sleep(140);
    }
    const input = meta.el.querySelector('input') || document.querySelector('.docs-sheet-tab-name-input') || document.activeElement;
    if (input && (input.tagName === 'INPUT' || input.isContentEditable)) {
      if (input.tagName === 'INPUT') {
        const proto = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');
        if (proto && proto.set) proto.set.call(input, targetNew);
        else input.value = targetNew;
        input.dispatchEvent(new Event('input', { bubbles: true }));
      } else {
        input.textContent = targetNew;
      }
      input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
      input.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
      await sleep(180);
    }
    return { old_name: oldName || meta.name, new_name: targetNew, renamed: true, engine: this.getEngine() };
  },
  async deleteSheet(sheetName) {
    const entries = getTabEntries();
    if (entries.length <= 1) throw new Error('无法删除最后一个工作表。');
    const meta = resolveSheetMeta(sheetName);
    if (!meta.el) throw new Error(`找不到名为 "${sheetName}" 的 Sheet 页。`);
    if (!meta.active) {
      fireMouseClick(meta.el);
      await sleep(180);
    }
    const drop = meta.el.querySelector('.docs-sheet-tab-dropdown');
    if (!drop) throw new Error('未找到工作表下拉菜单按钮 (.docs-sheet-tab-dropdown)。');
    fireMouseClick(drop);
    await sleep(160);
    const delItem = findMenuItemByPatterns([/^Delete$/i, /^删除$/]);
    if (!delItem) throw new Error('未找到工作表菜单中的「删除 / Delete」选项。');
    fireMouseClick(delItem);
    await sleep(180);
    const okBtn =
      document.querySelector('.modal-dialog-buttons button[name="ok"]') ||
      Array.from(document.querySelectorAll('button')).find((b) => /^(OK|确定|删除)$/i.test((b.innerText || '').trim()));
    if (okBtn) {
      fireMouseClick(okBtn);
      await sleep(200);
    }
    return { sheet_name: meta.name, deleted: true, engine: this.getEngine() };
  },
  async selectRange(cellRange, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    selectRangeDom(cellRange, sel);
    await sleep(90);
    return true;
  },
  async getRowColCount(sheetName) {
    const basePath = getSpreadsheetBasePath();
    if (sheetName) await this.switchSheet(sheetName);
    const res = await fetchSheetMatrix(basePath, getHashGid(), '');
    const rows = res.values || [];
    let usedRows = 0;
    let usedCols = 0;
    for (let r = 0; r < rows.length; r++) {
      const row = rows[r] || [];
      let rowHasData = false;
      for (let c = 0; c < row.length; c++) {
        if (row[c] !== null && row[c] !== undefined && String(row[c]).trim() !== '') {
          rowHasData = true;
          if (c + 1 > usedCols) usedCols = c + 1;
        }
      }
      if (rowHasData) usedRows = r + 1;
    }
    return {
      row_count: usedRows,
      col_count: usedCols,
      used_row_count: usedRows,
      used_col_count: usedCols,
      first_free_row: usedRows + 1,
      first_free_col: usedCols + 1,
      engine: res.engine,
    };
  },
  async readRange(cellRange, sheetName, valueType) {
    const basePath = getSpreadsheetBasePath();
    if (sheetName) await this.switchSheet(sheetName);
    return await fetchSheetMatrix(basePath, getHashGid(), cellRange || '');
  },
  async writeRange(cellRange, values, tsv, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    selectRangeDom(cellRange, sel);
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
    // Wait for Google Sheets cloud auto-save so an immediate TSV read sees fresh data
    await sleep(350);
    const saveDeadline = Date.now() + 900;
    while (Date.now() < saveDeadline) {
      const badge = document.querySelector('#docs-save-indicator-badge, .docs-save-indicator-caption');
      const txt = badge ? (badge.getAttribute('aria-label') || badge.textContent || '') : '';
      if (!txt || /saved|已保存/i.test(txt)) break;
      await sleep(120);
    }
    return { written_rows: values.length, engine: 'google_web_dom_tsv' };
  },
  async clearRange(cellRange, clearMode, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    if (cellRange) {
      selectRangeDom(cellRange, sel);
      await sleep(90);
    }
    const target = getEditorTarget();
    if (clearMode === 'contents' || clearMode === 'all') {
      target.dispatchEvent(new KeyboardEvent('keydown', { key: 'Delete', code: 'Delete', keyCode: 46, which: 46, bubbles: true }));
      target.dispatchEvent(new KeyboardEvent('keyup', { key: 'Delete', code: 'Delete', keyCode: 46, which: 46, bubbles: true }));
      await sleep(100);
    }
    if (clearMode === 'formats' || clearMode === 'all') {
      try {
        await openTopMenuAndClick('docs-format-menu', [/Clear formatting/i, /清除格式/]);
      } catch (e) {
        target.dispatchEvent(new KeyboardEvent('keydown', { key: '\\', code: 'Backslash', keyCode: 220, ctrlKey: true, bubbles: true }));
      }
      await sleep(100);
    }
    return { range: cellRange || 'selection', clear_mode: clearMode, cleared: true, engine: 'google_web_dom' };
  },
  async insertRowCol(targetType, indexZeroBased, count, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    const n = Math.max(1, Number(count) || 1);
    const rangeStr = targetType === 'col'
      ? `${zeroIdxToColLetters(indexZeroBased)}:${zeroIdxToColLetters(indexZeroBased + n - 1)}`
      : `${indexZeroBased + 1}:${indexZeroBased + n}`;
    selectRangeDom(rangeStr, sel);
    await sleep(100);
    if (targetType === 'col') {
      await openTopMenuAndClick('docs-insert-menu', [/^Columns/i, /^列/], [/Insert.*left/i, /在左侧插入/]);
    } else {
      await openTopMenuAndClick('docs-insert-menu', [/^Rows/i, /^行/], [/Insert.*above/i, /在上方插入/]);
    }
    return { target_type: targetType, index: indexZeroBased + 1, count: n, inserted: true, engine: 'google_web_dom' };
  },
  async deleteRowCol(targetType, indexZeroBased, count, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    const n = Math.max(1, Number(count) || 1);
    const rangeStr = targetType === 'col'
      ? `${zeroIdxToColLetters(indexZeroBased)}:${zeroIdxToColLetters(indexZeroBased + n - 1)}`
      : `${indexZeroBased + 1}:${indexZeroBased + n}`;
    selectRangeDom(rangeStr, sel);
    await sleep(100);
    if (targetType === 'col') {
      await openTopMenuAndClick('docs-edit-menu', [/^Delete/i, /^删除/], [/Column/i, /列/]);
    } else {
      await openTopMenuAndClick('docs-edit-menu', [/^Delete/i, /^删除/], [/Row/i, /行/]);
    }
    return { target_type: targetType, index: indexZeroBased + 1, count: n, deleted: true, engine: 'google_web_dom' };
  },
  async setCellStyle(cellRange, bgColor, fontColor, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    selectRangeDom(cellRange, sel);
    await sleep(100);
    const normalizeHex = (h) => {
      const m = String(h || '').trim().replace(/^#/, '').toUpperCase();
      if (!/^[0-9A-F]{6}$/.test(m)) throw new Error('无效的颜色值 "' + h + '"，请使用 #RRGGBB 格式（如 #FFF2CC）。');
      return '#' + m;
    };
    const applyPickerColor = async (selectors, hexColor) => {
      let btn = null;
      for (const s of selectors) {
        btn = document.querySelector(s);
        if (btn) break;
      }
      if (!btn) throw new Error(`未找到 Google 表格颜色工具栏按钮 (${selectors[0]})。`);
      fireMouseClick(btn);
      await sleep(160);
      const lowerHex = hexColor.toLowerCase();
      const swatch = Array.from(document.querySelectorAll('.docs-material-colorpalette-cell')).find((cell) => {
        const bg = (cell.style && cell.style.backgroundColor) || '';
        const label = (cell.getAttribute('aria-label') || cell.getAttribute('title') || '').toLowerCase();
        return label.includes(lowerHex) || bg.toLowerCase() === lowerHex;
      });
      if (swatch) {
        fireMouseClick(swatch);
        await sleep(120);
        return;
      }
      const addCustom = document.querySelector('.docs-material-colorpalette-add-custom-button');
      if (addCustom) {
        fireMouseClick(addCustom);
        await sleep(160);
        const hexInput = document.querySelector('.docs-material-hsv-color-picker-input') || document.querySelector('input[aria-label*="Hex"], input[aria-label*="十六进制"]');
        if (hexInput) {
          const proto = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');
          if (proto && proto.set) proto.set.call(hexInput, hexColor);
          else hexInput.value = hexColor;
          hexInput.dispatchEvent(new Event('input', { bubbles: true }));
          hexInput.dispatchEvent(new Event('change', { bubbles: true }));
          await sleep(80);
          const okBtn = Array.from(document.querySelectorAll('.docs-material-color-picker-dialog button, button')).find((b) => /^(OK|确定)$/i.test((b.innerText || '').trim()));
          if (okBtn) fireMouseClick(okBtn);
          await sleep(120);
        }
      }
    };
    const bgHex = bgColor ? normalizeHex(bgColor) : '';
    const fontHex = fontColor ? normalizeHex(fontColor) : '';
    if (bgHex) await applyPickerColor(['#t-cell-color', '#t-fill-color', '#t-bg-color', '[aria-label*="Fill color"]', '[aria-label*="填充颜色"]'], bgHex);
    if (fontHex) await applyPickerColor(['#t-text-color', '[aria-label*="Text color"]', '[aria-label*="文本颜色"]'], fontHex);
    return { range: cellRange, bg_color: bgHex, font_color: fontHex, styled: true, engine: 'google_web_dom' };
  },
  async mergeCells(cellRange, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    selectRangeDom(cellRange, sel);
    await sleep(100);
    await openTopMenuAndClick('docs-format-menu', [/Merge cells/i, /合并单元格/], [/Merge all/i, /全部合并/]);
    return { range: cellRange, merged: true, engine: 'google_web_dom' };
  },
  async unmergeCells(cellRange, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    selectRangeDom(cellRange, sel);
    await sleep(100);
    await openTopMenuAndClick('docs-format-menu', [/Merge cells/i, /合并单元格/], [/Unmerge/i, /取消合并/]);
    return { range: cellRange, unmerged: true, engine: 'google_web_dom' };
  },
  async setRowColHidden(targetType, indexZeroBased, count, hidden, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    const n = Math.max(1, Number(count) || 1);
    const rangeStr = targetType === 'col'
      ? `${zeroIdxToColLetters(indexZeroBased)}:${zeroIdxToColLetters(indexZeroBased + n - 1)}`
      : `${indexZeroBased + 1}:${indexZeroBased + n}`;
    selectRangeDom(rangeStr, sel);
    await sleep(100);
    const target = getEditorTarget();
    if (hidden) {
      const key = targetType === 'col' ? '0' : '9';
      const code = targetType === 'col' ? 'Digit0' : 'Digit9';
      const keyCode = targetType === 'col' ? 48 : 57;
      target.dispatchEvent(new KeyboardEvent('keydown', { key, code, keyCode, ctrlKey: true, altKey: true, bubbles: true }));
    } else {
      const key = targetType === 'col' ? '0' : '9';
      const code = targetType === 'col' ? 'Digit0' : 'Digit9';
      const keyCode = targetType === 'col' ? 48 : 57;
      target.dispatchEvent(new KeyboardEvent('keydown', { key, code, keyCode, ctrlKey: true, shiftKey: true, bubbles: true }));
    }
    await sleep(140);
    return { target_type: targetType, index: indexZeroBased + 1, count: n, hidden: !!hidden, engine: 'google_web_dom' };
  },
  async setRowColSize(targetType, indexZeroBased, count, size, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    const n = Math.max(1, Number(count) || 1);
    const rangeStr = targetType === 'col'
      ? `${zeroIdxToColLetters(indexZeroBased)}:${zeroIdxToColLetters(indexZeroBased + n - 1)}`
      : `${indexZeroBased + 1}:${indexZeroBased + n}`;
    selectRangeDom(rangeStr, sel);
    await sleep(100);
    // Open row/col resize dialog via Help/Action search (Alt+/) or context menu fallback
    const target = getEditorTarget();
    target.dispatchEvent(new KeyboardEvent('keydown', { key: '/', code: 'Slash', keyCode: 191, altKey: true, bubbles: true }));
    await sleep(180);
    const searchInput = document.querySelector('#docs-omnibox-input, input[aria-label*="Search the menus"], input[aria-label*="搜索菜单"]');
    if (searchInput) {
      const query = targetType === 'col' ? 'Resize column' : 'Resize row';
      const proto = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');
      if (proto && proto.set) proto.set.call(searchInput, query);
      else searchInput.value = query;
      searchInput.dispatchEvent(new Event('input', { bubbles: true }));
      await sleep(220);
      searchInput.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));
      await sleep(200);
      const numInput = document.querySelector('.modal-dialog input[type="text"], .modal-dialog input[type="number"]');
      if (numInput) {
        if (proto && proto.set) proto.set.call(numInput, String(Math.round(Number(size))));
        else numInput.value = String(Math.round(Number(size)));
        numInput.dispatchEvent(new Event('input', { bubbles: true }));
        numInput.dispatchEvent(new Event('change', { bubbles: true }));
        const okBtn = document.querySelector('.modal-dialog-buttons button[name="ok"]');
        if (okBtn) fireMouseClick(okBtn);
        await sleep(140);
      }
    }
    return { target_type: targetType, index: indexZeroBased + 1, count: n, size: Number(size), engine: 'google_web_dom' };
  },
};

window.__ASTRON_GSHEET_BRIDGE__ = bridge;
return {
  ok: true,
  token: token,
  url: String(window.location ? window.location.href : ''),
  spreadsheet_id: getSpreadsheetId(),
  engine: bridge.getEngine(),
  sheets: bridge.listSheets(tabSel),
  active_sheet: bridge.getActiveSheet(tabSel),
};
"""


def _invoke_bridge(
    google_sheet_obj: Any,
    action: str,
    payload: dict[str, Any] | None = None,
) -> Any:
    if not _is_gsheet_obj(google_sheet_obj):
        google_sheet_obj = GoogleOnlineSheet.web_init_sheet(browser_obj=google_sheet_obj, auto_reinit=True)

    expected_token = google_sheet_obj.get("bridge_token", "")
    call_js = r"""
const b = window.__ASTRON_GSHEET_BRIDGE__;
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
    sheets: b.listSheets(),
  };
}
if (act === 'list_sheets') return { ok: true, data: b.listSheets(p.tab_selector) };
if (act === 'switch_sheet') return { ok: true, data: await b.switchSheet(p.sheet_name, p.tab_selector) };
if (act === 'add_sheet') return { ok: true, data: await b.addSheet(p.sheet_name) };
if (act === 'rename_sheet') return { ok: true, data: await b.renameSheet(p.old_name, p.new_name) };
if (act === 'delete_sheet') return { ok: true, data: await b.deleteSheet(p.sheet_name) };
if (act === 'select_range') return { ok: true, data: await b.selectRange(p.cell_range, p.sheet_name, p.name_box_selector) };
if (act === 'get_row_col_count') return { ok: true, data: await b.getRowColCount(p.sheet_name) };
if (act === 'read_range') return { ok: true, data: await b.readRange(p.cell_range, p.sheet_name, p.value_type) };
if (act === 'write_range') return { ok: true, data: await b.writeRange(p.cell_range, p.values, p.tsv, p.sheet_name, p.name_box_selector) };
if (act === 'clear_range') return { ok: true, data: await b.clearRange(p.cell_range, p.clear_mode, p.sheet_name, p.name_box_selector) };
if (act === 'insert_row_col') return { ok: true, data: await b.insertRowCol(p.target_type, p.index_zero, p.count, p.sheet_name, p.name_box_selector) };
if (act === 'delete_row_col') return { ok: true, data: await b.deleteRowCol(p.target_type, p.index_zero, p.count, p.sheet_name, p.name_box_selector) };
if (act === 'set_cell_style') return { ok: true, data: await b.setCellStyle(p.cell_range, p.bg_color, p.font_color, p.sheet_name, p.name_box_selector) };
if (act === 'merge_cells') return { ok: true, data: await b.mergeCells(p.cell_range, p.sheet_name, p.name_box_selector) };
if (act === 'unmerge_cells') return { ok: true, data: await b.unmergeCells(p.cell_range, p.sheet_name, p.name_box_selector) };
if (act === 'hide_row_col') return { ok: true, data: await b.setRowColHidden(p.target_type, p.index_zero, p.count, true, p.sheet_name, p.name_box_selector) };
if (act === 'show_row_col') return { ok: true, data: await b.setRowColHidden(p.target_type, p.index_zero, p.count, false, p.sheet_name, p.name_box_selector) };
if (act === 'set_row_col_size') return { ok: true, data: await b.setRowColSize(p.target_type, p.index_zero, p.count, p.size, p.sheet_name, p.name_box_selector) };
throw new Error('Unknown Google Sheets bridge action: ' + act);
"""
    res = _eval_js_raw(
        google_sheet_obj,
        call_js,
        {"expected_token": expected_token, "action": action, "payload": payload or {}},
    )

    if isinstance(res, dict) and res.get("__disconnected__"):
        if google_sheet_obj.get("auto_reinit"):
            refreshed = GoogleOnlineSheet.web_init_sheet(
                browser_obj=google_sheet_obj,
                auto_reinit=True,
            )
            google_sheet_obj.update(refreshed)
            res = _eval_js_raw(
                google_sheet_obj,
                call_js,
                {
                    "expected_token": google_sheet_obj["bridge_token"],
                    "action": action,
                    "payload": payload or {},
                },
            )
        else:
            if action == "ping":
                return {
                    "connected": False,
                    "reason": _DISCONNECT_ERR,
                    "url": google_sheet_obj.get("url", ""),
                }
            raise RuntimeError(_DISCONNECT_ERR)

    if isinstance(res, dict) and "data" in res and res.get("ok"):
        return res["data"]
    return res


class GoogleOnlineSheet:
    """Web-mode Google Sheets (docs.google.com/spreadsheets) 38-command atomic operations."""

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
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
        ],
        outputList=[
            atomicMg.param(
                "google_sheet_obj",
                types="Dict",
                formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value),
            )
        ],
    )
    def web_init_sheet(
        browser_obj: Any,
        auto_reinit: bool = False,
        name_box_selector: str = DEFAULT_GSHEET_NAME_BOX_SELECTOR,
        tab_selector: str = DEFAULT_GSHEET_TAB_SELECTOR,
    ) -> dict[str, Any]:
        """Google表格初始化：与已打开的 Google Sheets 页面建立免 OAuth 网页交互连接。"""
        underlying = browser_obj
        if _is_gsheet_obj(browser_obj):
            underlying = (
                browser_obj.get("browser_obj")
                if browser_obj.get("mode") == "browser_ext"
                else browser_obj.get("session_id")
            )

        mode = "browser_ext" if _is_browser_ext_obj(underlying) else "cdp"
        token = f"gsheet_bridge_{uuid.uuid4().hex[:16]}"
        info = _eval_js_raw(
            underlying,
            _GSHEET_BRIDGE_INSTALL_JS,
            {
                "token": token,
                "name_box_selector": name_box_selector or DEFAULT_GSHEET_NAME_BOX_SELECTOR,
                "tab_selector": tab_selector or DEFAULT_GSHEET_TAB_SELECTOR,
            },
        )
        if not isinstance(info, dict) or not info.get("ok"):
            raise RuntimeError(
                "Google 表格初始化失败：未能向当前网页注入交互桥接脚本，请确认已打开 Google Sheets 页面且插件已启用。"
            )

        return {
            "__type__": "google_web_sheet",
            "bridge_token": token,
            "mode": mode,
            "browser_obj": underlying if mode == "browser_ext" else None,
            "session_id": str(underlying) if mode == "cdp" else "",
            "url": str(info.get("url", "")),
            "spreadsheet_id": str(info.get("spreadsheet_id", "")),
            "engine": str(info.get("engine", "google_web_gviz")),
            "sheets": list(info.get("sheets") or []),
            "active_sheet": str(info.get("active_sheet", "")),
            "auto_reinit": bool(auto_reinit),
            "initialized_at": time.time(),
        }

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("status", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_check_connection(google_sheet_obj: Any) -> dict[str, Any]:
        """检查已初始化的 Google 在线表格对象连接是否有效。"""
        return dict(_invoke_bridge(google_sheet_obj, "ping"))

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("sheets", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_list_sheets(google_sheet_obj: Any) -> list[str]:
        """获取 Google 在线表格的所有 Sheet 页名称列表。"""
        names = _invoke_bridge(google_sheet_obj, "list_sheets", {})
        return [str(n) for n in (names or [])]

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
    def web_select_cell(google_sheet_obj: Any, cell: str, sheet_name: str = "") -> bool:
        """选中 Google 在线表格中的指定单元格（如 A1）。"""
        ref = _normalize_cell_ref(cell)
        return bool(
            _invoke_bridge(
                google_sheet_obj,
                "select_range",
                {"cell_range": ref, "sheet_name": str(sheet_name or "").strip()},
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
    def web_select_range(google_sheet_obj: Any, cell_range: str, sheet_name: str = "") -> bool:
        """选中 Google 在线表格中的指定区域（如 A1:D10）。"""
        return bool(
            _invoke_bridge(
                google_sheet_obj,
                "select_range",
                {"cell_range": str(cell_range or "").strip(), "sheet_name": str(sheet_name or "").strip()},
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
    def web_get_row_col_count(google_sheet_obj: Any, sheet_name: str = "") -> dict[str, Any]:
        """读取 Google 在线表格当前或指定 Sheet 页的已使用总行数与总列数。"""
        return dict(
            _invoke_bridge(
                google_sheet_obj,
                "get_row_col_count",
                {"sheet_name": str(sheet_name or "").strip()},
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        cell_range: str = "",
        sheet_name: str = "",
        value_type: str = "text",
    ) -> list[list[str]]:
        """读取 Google 在线表格指定区域（留空则读取整个已使用区域）的二维数据。"""
        raw = _invoke_bridge(
            google_sheet_obj,
            "read_range",
            {
                "cell_range": str(cell_range or "").strip(),
                "sheet_name": str(sheet_name or "").strip(),
                "value_type": value_type or "text",
            },
        )
        rows = raw.get("values") if isinstance(raw, dict) else []
        return [["" if c is None else str(c) for c in r] for r in (rows or [])]

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        cell: str,
        sheet_name: str = "",
        value_type: str = "text",
    ) -> str:
        """读取 Google 在线表格指定单元格的内容。"""
        ref = _normalize_cell_ref(cell)
        rows = GoogleOnlineSheet.web_read_range(
            google_sheet_obj=google_sheet_obj,
            cell_range=ref,
            sheet_name=sheet_name,
            value_type=value_type,
        )
        return str(rows[0][0]) if (rows and rows[0]) else ""

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        cell_range: str,
        values: list[Any],
        sheet_name: str = "",
    ) -> int:
        """向 Google 在线表格指定单元格或区域写入一维或二维数据。"""
        matrix = values if (values and isinstance(values[0], list)) else [list(values)] if values else []
        tsv_text = _rows_to_tsv(matrix)
        res = _invoke_bridge(
            google_sheet_obj,
            "write_range",
            {
                "cell_range": str(cell_range or "").strip(),
                "values": matrix,
                "tsv": tsv_text,
                "sheet_name": str(sheet_name or "").strip(),
            },
        )
        if isinstance(res, dict) and "written_rows" in res:
            return int(res["written_rows"])
        return len(matrix)

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        cell: str,
        value: Any,
        sheet_name: str = "",
    ) -> bool:
        """向 Google 在线表格指定单元格写入内容。"""
        ref = _normalize_cell_ref(cell)
        GoogleOnlineSheet.web_write_range(
            google_sheet_obj=google_sheet_obj,
            cell_range=ref,
            values=[["" if value is None else value]],
            sheet_name=sheet_name,
        )
        return True

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
    def web_switch_sheet(google_sheet_obj: Any, sheet_name: str) -> dict[str, Any]:
        """切换/激活指定名称的 Google 在线表格 Sheet 页。"""
        return dict(_invoke_bridge(google_sheet_obj, "switch_sheet", {"sheet_name": str(sheet_name or "").strip()}))

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
    def web_add_sheet(google_sheet_obj: Any, sheet_name: str = "") -> dict[str, Any]:
        """添加一个新的 Google 在线表格 Sheet 页（可选指定名称）。"""
        return dict(_invoke_bridge(google_sheet_obj, "add_sheet", {"sheet_name": str(sheet_name or "").strip()}))

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
    def web_rename_sheet(google_sheet_obj: Any, new_name: str, old_name: str = "") -> dict[str, Any]:
        """重命名 Google 在线表格 Sheet 页（old_name 留空则重命名当前激活表）。"""
        return dict(
            _invoke_bridge(
                google_sheet_obj,
                "rename_sheet",
                {"old_name": str(old_name or "").strip(), "new_name": str(new_name or "").strip()},
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
    def web_delete_sheet(google_sheet_obj: Any, sheet_name: str) -> dict[str, Any]:
        """删除指定名称的 Google 在线表格 Sheet 页。"""
        return dict(_invoke_bridge(google_sheet_obj, "delete_sheet", {"sheet_name": str(sheet_name or "").strip()}))

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        cell_range: str = "",
        clear_mode: str = "contents",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """清空 Google 在线表格指定区域的内容或格式。"""
        return dict(
            _invoke_bridge(
                google_sheet_obj,
                "clear_range",
                {
                    "cell_range": str(cell_range or "").strip(),
                    "clear_mode": clear_mode or "contents",
                    "sheet_name": str(sheet_name or "").strip(),
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """在 Google 在线表格指定位置插入行或列。"""
        idx_zero = (_col_to_index(index) - 1) if target_type == "col" else max(0, int(str(index or "1").strip()) - 1)
        return dict(
            _invoke_bridge(
                google_sheet_obj,
                "insert_row_col",
                {
                    "target_type": target_type,
                    "index_zero": idx_zero,
                    "count": max(1, int(count)),
                    "sheet_name": str(sheet_name or "").strip(),
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """删除 Google 在线表格指定位置的行或列。"""
        idx_zero = (_col_to_index(index) - 1) if target_type == "col" else max(0, int(str(index or "1").strip()) - 1)
        return dict(
            _invoke_bridge(
                google_sheet_obj,
                "delete_row_col",
                {
                    "target_type": target_type,
                    "index_zero": idx_zero,
                    "count": max(1, int(count)),
                    "sheet_name": str(sheet_name or "").strip(),
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        rows: list[Any],
        start_col: str = "A",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """向 Google 在线表格末尾第一个可用空行追加一行或多行数据。"""
        if not rows:
            return {"appended_rows": 0, "start_row": 0}
        matrix = rows if isinstance(rows[0], list) else [list(rows)]
        counts = GoogleOnlineSheet.web_get_row_col_count(google_sheet_obj=google_sheet_obj, sheet_name=sheet_name)
        start_row = int(counts.get("first_free_row", 1))
        max_cols = max((len(r) for r in matrix), default=1)
        c1_idx = _col_to_index(start_col)
        c1 = _index_to_col(c1_idx)
        c2 = _index_to_col(c1_idx + max_cols - 1)
        end_row = start_row + len(matrix) - 1
        written = GoogleOnlineSheet.web_write_range(
            google_sheet_obj=google_sheet_obj,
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
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        row_index: int,
        start_col: str = "A",
        end_col: str = "Z",
        sheet_name: str = "",
    ) -> list[str]:
        """读取 Google 表格指定行的一维数据列表。"""
        r = max(1, int(row_index))
        c1 = _index_to_col(_col_to_index(start_col))
        c2 = _index_to_col(_col_to_index(end_col))
        rows = GoogleOnlineSheet.web_read_range(
            google_sheet_obj=google_sheet_obj,
            cell_range=f"{c1}{r}:{c2}{r}",
            sheet_name=sheet_name,
        )
        return list(rows[0]) if rows else []

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        col: str,
        start_row: int = 1,
        end_row: int = 100,
        sheet_name: str = "",
    ) -> list[str]:
        """读取 Google 表格指定列的一维数据列表。"""
        c = _index_to_col(_col_to_index(col))
        r1 = max(1, int(start_row))
        r2 = max(r1, int(end_row))
        rows = GoogleOnlineSheet.web_read_range(
            google_sheet_obj=google_sheet_obj,
            cell_range=f"{c}{r1}:{c}{r2}",
            sheet_name=sheet_name,
        )
        return [row[0] if row else "" for row in rows]

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        row_index: int,
        values: list[Any],
        start_col: str = "A",
        sheet_name: str = "",
    ) -> int:
        """向 Google 表格指定行按行写入一维数据列表。"""
        row_data = list(values or [])
        if not row_data:
            return 0
        r = max(1, int(row_index))
        c1_idx = _col_to_index(start_col)
        c1 = _index_to_col(c1_idx)
        c2 = _index_to_col(c1_idx + len(row_data) - 1)
        GoogleOnlineSheet.web_write_range(
            google_sheet_obj=google_sheet_obj,
            cell_range=f"{c1}{r}:{c2}{r}",
            values=[row_data],
            sheet_name=sheet_name,
        )
        return len(row_data)

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        col: str,
        values: list[Any],
        start_row: int = 1,
        sheet_name: str = "",
    ) -> int:
        """向 Google 表格指定列按列写入一维数据列表。"""
        col_data = list(values or [])
        if not col_data:
            return 0
        c = _index_to_col(_col_to_index(col))
        r1 = max(1, int(start_row))
        r2 = r1 + len(col_data) - 1
        GoogleOnlineSheet.web_write_range(
            google_sheet_obj=google_sheet_obj,
            cell_range=f"{c}{r1}:{c}{r2}",
            values=[[v] for v in col_data],
            sheet_name=sheet_name,
        )
        return len(col_data)

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
    def web_get_first_free_row_col(google_sheet_obj: Any, sheet_name: str = "") -> dict[str, Any]:
        """获取 Google 表格工作表第一个可用空行行号和空列列号。"""
        counts = GoogleOnlineSheet.web_get_row_col_count(google_sheet_obj=google_sheet_obj, sheet_name=sheet_name)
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
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
    def web_get_first_free_row(google_sheet_obj: Any, col: str = "", sheet_name: str = "") -> int:
        """获取 Google 表格整个工作表或指定列的第一个可用空行行号（从 1 开始）。"""
        counts = GoogleOnlineSheet.web_get_row_col_count(google_sheet_obj=google_sheet_obj, sheet_name=sheet_name)
        used_rows = int(counts.get("row_count", 0))
        if not str(col or "").strip() or used_rows <= 0:
            return int(counts.get("first_free_row", used_rows + 1))
        col_letter = _index_to_col(_col_to_index(col))
        vals = GoogleOnlineSheet.web_read_column(
            google_sheet_obj=google_sheet_obj,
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
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
    def web_copy_range(google_sheet_obj: Any, cell_range: str = "", sheet_name: str = "") -> dict[str, Any]:
        """拷贝 Google 表格指定区域数据到内置剪切板缓存。"""
        matrix = GoogleOnlineSheet.web_read_range(
            google_sheet_obj=google_sheet_obj,
            cell_range=cell_range,
            sheet_name=sheet_name,
            value_type="value",
        )
        if isinstance(google_sheet_obj, dict):
            google_sheet_obj["_clipboard_matrix"] = matrix
        return {
            "copied": True,
            "rows": len(matrix),
            "cols": len(matrix[0]) if matrix else 0,
            "range": cell_range or "usedRange",
        }

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
    def web_paste_range(google_sheet_obj: Any, target_cell: str, sheet_name: str = "") -> dict[str, Any]:
        """将最近一次拷贝的区域数据粘贴到 Google 表格指定目标起始单元格。"""
        cached = google_sheet_obj.get("_clipboard_matrix") if isinstance(google_sheet_obj, dict) else None
        if not cached:
            raise RuntimeError("内置拷贝缓存为空，请先执行「拷贝区域」指令后再粘贴。")
        ref = _normalize_cell_ref(target_cell)
        m = re.match(r"^([A-Z]+)([0-9]+)$", ref)
        c1_idx = _col_to_index(m.group(1))
        r1 = int(m.group(2))
        max_cols = max((len(r) for r in cached), default=1)
        r2 = r1 + len(cached) - 1
        c2 = _index_to_col(c1_idx + max_cols - 1)
        written = GoogleOnlineSheet.web_write_range(
            google_sheet_obj=google_sheet_obj,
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
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        keyword: str,
        cell_range: str = "",
        match_mode: str = "contains",
        case_sensitive: bool = False,
        sheet_name: str = "",
    ) -> list[dict[str, Any]]:
        """在 Google 表格中按包含/精确/正则查找单元格，返回所有匹配位置与内容列表。"""
        eff_range = str(cell_range or "").strip()
        matrix = GoogleOnlineSheet.web_read_range(
            google_sheet_obj=google_sheet_obj, cell_range=eff_range, sheet_name=sheet_name
        )
        base_r, base_c = _parse_range_origin(eff_range)
        hits: list[dict[str, Any]] = []
        for r_off, row in enumerate(matrix or []):
            for c_off, val in enumerate(row):
                s = "" if val is None else str(val)
                if _match_text(s, keyword, match_mode or "contains", bool(case_sensitive)):
                    r_num = base_r + r_off
                    c_num = base_c + c_off
                    col_l = _index_to_col(c_num)
                    hits.append(
                        {
                            "cell": f"{col_l}{r_num}",
                            "row": r_num,
                            "col": c_num,
                            "col_letter": col_l,
                            "value": s,
                        }
                    )
        return hits

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        find_text: str,
        replace_text: str,
        cell_range: str = "",
        match_mode: str = "contains",
        case_sensitive: bool = False,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """在 Google 表格指定区域或全表中批量查找并替换文本。"""
        eff_range = str(cell_range or "").strip()
        matrix = GoogleOnlineSheet.web_read_range(
            google_sheet_obj=google_sheet_obj, cell_range=eff_range, sheet_name=sheet_name
        )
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
                    GoogleOnlineSheet.web_write_cell(
                        google_sheet_obj=google_sheet_obj, cell=cell_ref, value=new_s, sheet_name=sheet_name
                    )
                    changed_cells.append(cell_ref)
        return {"replaced_count": len(changed_cells), "cells": changed_cells}

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        col: str,
        operator: str = "eq",
        value: str = "",
        has_header: bool = True,
        sheet_name: str = "",
    ) -> list[dict[str, Any]]:
        """按指定列条件筛选 Google 表格行数据，返回匹配的行号与整行内容列表。"""
        matrix = GoogleOnlineSheet.web_read_range(
            google_sheet_obj=google_sheet_obj, cell_range="", sheet_name=sheet_name
        )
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
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        col: str,
        operator: str = "eq",
        value: str = "",
        has_header: bool = True,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """按指定列条件批量删除 Google 表格匹配行（自动倒序删除避免行号错位）。"""
        matched = GoogleOnlineSheet.web_filter_rows(
            google_sheet_obj=google_sheet_obj,
            col=col,
            operator=operator,
            value=value,
            has_header=has_header,
            sheet_name=sheet_name,
        )
        row_indices = sorted((int(item["row_index"]) for item in matched), reverse=True)
        for r_idx in row_indices:
            GoogleOnlineSheet.web_delete_row_col(
                google_sheet_obj=google_sheet_obj,
                target_type="row",
                index=str(r_idx),
                count=1,
                sheet_name=sheet_name,
            )
        return {"deleted_count": len(row_indices), "deleted_rows": sorted(row_indices)}

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        file_path: str,
        cell_range: str = "",
        sheet_name: str = "",
        encoding: str = "utf-8-sig",
    ) -> dict[str, Any]:
        """将 Google 表格指定区域或整个工作表导出为本地 CSV 文件。"""
        import pathlib as _pathlib

        eff_range = str(cell_range or "").strip()
        matrix = GoogleOnlineSheet.web_read_range(
            google_sheet_obj=google_sheet_obj, cell_range=eff_range, sheet_name=sheet_name
        )
        out_path = _pathlib.Path(str(file_path or "").strip())
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding=encoding or "utf-8-sig", newline="") as fp:
            writer = csv.writer(fp)
            for row in matrix or []:
                writer.writerow(["" if c is None else str(c) for c in row])
        return {"file_path": str(out_path), "exported_rows": len(matrix or [])}

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        file_path: str,
        start_cell: str = "A1",
        import_mode: str = "overwrite",
        sheet_name: str = "",
        encoding: str = "utf-8-sig",
    ) -> dict[str, Any]:
        """将本地 CSV 文件批量导入 Google 表格（支持指定起始单元格覆盖写入或末尾追加）。"""
        import pathlib as _pathlib

        in_path = _pathlib.Path(str(file_path or "").strip())
        if not in_path.exists():
            raise FileNotFoundError(f"找不到待导入的 CSV 文件：{in_path}")
        with in_path.open("r", encoding=encoding or "utf-8-sig", newline="") as fp:
            rows = [list(r) for r in csv.reader(fp)]
        if not rows:
            return {"imported_rows": 0, "import_mode": import_mode}
        if str(import_mode or "overwrite").strip().lower() == "append":
            col_m = re.match(r"^([A-Z]+)", str(start_cell or "A1").strip().upper())
            start_col = col_m.group(1) if col_m else "A"
            res = GoogleOnlineSheet.web_append_data(
                google_sheet_obj=google_sheet_obj, rows=rows, start_col=start_col, sheet_name=sheet_name
            )
            return {"imported_rows": len(rows), "import_mode": "append", **res}
        ref = _normalize_cell_ref(start_cell or "A1")
        m = re.match(r"^([A-Z]+)([0-9]+)$", ref)
        c1_idx = _col_to_index(m.group(1))
        r1 = int(m.group(2))
        max_cols = max((len(r) for r in rows), default=1)
        r2 = r1 + len(rows) - 1
        c2 = _index_to_col(c1_idx + max_cols - 1)
        target_range = f"{m.group(1)}{r1}:{c2}{r2}"
        written = GoogleOnlineSheet.web_write_range(
            google_sheet_obj=google_sheet_obj, cell_range=target_range, values=rows, sheet_name=sheet_name
        )
        return {"imported_rows": written, "import_mode": "overwrite", "range": target_range}

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        cell_range: str,
        bg_color: str = "",
        font_color: str = "",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """设置 Google 表格指定区域单元格的背景色与字体颜色（支持 #RRGGBB 十六进制色值）。"""
        return dict(
            _invoke_bridge(
                google_sheet_obj,
                "set_cell_style",
                {
                    "cell_range": str(cell_range or "").strip(),
                    "bg_color": str(bg_color or "").strip(),
                    "font_color": str(font_color or "").strip(),
                    "sheet_name": str(sheet_name or "").strip(),
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
    def web_merge_cells(google_sheet_obj: Any, cell_range: str, sheet_name: str = "") -> dict[str, Any]:
        """合并 Google 表格指定单元格区域（如 A1:C2）。"""
        return dict(
            _invoke_bridge(
                google_sheet_obj,
                "merge_cells",
                {
                    "cell_range": str(cell_range or "").strip(),
                    "sheet_name": str(sheet_name or "").strip(),
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
    def web_unmerge_cells(google_sheet_obj: Any, cell_range: str, sheet_name: str = "") -> dict[str, Any]:
        """取消合并 Google 表格指定单元格区域（如 A1:C2）。"""
        return dict(
            _invoke_bridge(
                google_sheet_obj,
                "unmerge_cells",
                {
                    "cell_range": str(cell_range or "").strip(),
                    "sheet_name": str(sheet_name or "").strip(),
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """隐藏 Google 表格指定的行或列。"""
        n = max(1, int(count))
        idx_zero = (_col_to_index(index) - 1) if target_type == "col" else max(0, int(str(index or "1").strip()) - 1)
        return dict(
            _invoke_bridge(
                google_sheet_obj,
                "hide_row_col",
                {
                    "target_type": target_type,
                    "index_zero": idx_zero,
                    "count": n,
                    "sheet_name": str(sheet_name or "").strip(),
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """取消隐藏（显示）Google 表格指定的行或列。"""
        n = max(1, int(count))
        idx_zero = (_col_to_index(index) - 1) if target_type == "col" else max(0, int(str(index or "1").strip()) - 1)
        return dict(
            _invoke_bridge(
                google_sheet_obj,
                "show_row_col",
                {
                    "target_type": target_type,
                    "index_zero": idx_zero,
                    "count": n,
                    "sheet_name": str(sheet_name or "").strip(),
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param(
                "google_sheet_obj",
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
        google_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        size: float = 30,
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """设置 Google 表格指定行高或列宽（像素）。"""
        n = max(1, int(count))
        idx_zero = (_col_to_index(index) - 1) if target_type == "col" else max(0, int(str(index or "1").strip()) - 1)
        return dict(
            _invoke_bridge(
                google_sheet_obj,
                "set_row_col_size",
                {
                    "target_type": target_type,
                    "index_zero": idx_zero,
                    "count": n,
                    "size": float(size),
                    "sheet_name": str(sheet_name or "").strip(),
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param("google_sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_values", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_batch_write_cells(
        google_sheet_obj: Any,
        cell_values: dict[str, Any] | list[dict[str, Any]],
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """批量写入多个非连续单元格（支持 ``{"A1": val}`` 字典或 ``[{"cell": "A1", "value": val}]`` 列表）。"""
        pairs: list[tuple[str, Any]] = []
        if isinstance(cell_values, dict):
            pairs = list(cell_values.items())
        elif isinstance(cell_values, list):
            for item in cell_values:
                if isinstance(item, dict) and "cell" in item:
                    pairs.append((str(item["cell"]), item.get("value", "")))
        for ref, val in pairs:
            GoogleOnlineSheet.web_write_cell(
                google_sheet_obj=google_sheet_obj,
                cell=ref,
                value=val,
                sheet_name=sheet_name,
            )
        return {"ok": True, "sheet_name": str(sheet_name or "").strip(), "updated_cells": len(pairs)}

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param("google_sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("source_sheet", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("new_sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_duplicate_sheet(
        google_sheet_obj: Any,
        source_sheet: str = "",
        new_sheet_name: str = "",
    ) -> dict[str, Any]:
        """拷贝指定或当前 Google 表格 Sheet 页的数据并新建工作表。"""
        src = str(source_sheet or "").strip()
        data = GoogleOnlineSheet.web_read_range(
            google_sheet_obj=google_sheet_obj,
            cell_range="",
            sheet_name=src,
            value_type="value",
        )
        dst = str(new_sheet_name or "").strip() or (f"{src}_copy" if src else "")
        created = GoogleOnlineSheet.web_add_sheet(google_sheet_obj=google_sheet_obj, sheet_name=dst)
        target_name = str(created.get("sheet_name") or created.get("active_sheet") or dst).strip()
        if data:
            GoogleOnlineSheet.web_write_range(
                google_sheet_obj=google_sheet_obj,
                cell_range="A1",
                values=data,
                sheet_name=target_name,
            )
        return {
            "ok": True,
            "source_sheet": src,
            "new_sheet_name": target_name,
            "rows": len(data),
        }

    @staticmethod
    @atomicMg.atomic(
        "GoogleOnlineSheet",
        inputList=[
            atomicMg.param("google_sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("source_range", types="Str", formType=_INPUT_FORM),
            atomicMg.param("target_cell", types="Str", formType=_INPUT_FORM),
            atomicMg.param("source_sheet", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("target_sheet", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_copy_and_paste_range(
        google_sheet_obj: Any,
        source_range: str,
        target_cell: str,
        source_sheet: str = "",
        target_sheet: str = "",
    ) -> dict[str, Any]:
        """一步将源区域复制并粘贴至目标单元格（支持跨 Sheet 页操作）。"""
        GoogleOnlineSheet.web_copy_range(
            google_sheet_obj=google_sheet_obj,
            cell_range=source_range,
            sheet_name=source_sheet,
        )
        pasted = GoogleOnlineSheet.web_paste_range(
            google_sheet_obj=google_sheet_obj,
            target_cell=target_cell,
            sheet_name=target_sheet or source_sheet,
        )
        return {
            "ok": True,
            "source_range": source_range,
            "target_cell": target_cell,
            "pasted_cells": int(pasted.get("written_cells", pasted.get("pasted_cells", 0))),
        }
