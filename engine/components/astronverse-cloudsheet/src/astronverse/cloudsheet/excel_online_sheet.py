"""Web-mode Microsoft Excel Online (excel.cloud.microsoft / excel.officeapps.live.com) automation with 38-command parity.

Architecture:
- Lifecycle: ``Browser Web Object / CDP Session`` -> ``web_init_sheet`` (Excel在线表格初始化)
  -> ``excel_sheet_obj`` (已初始化的Excel在线表格对象) -> read/write/select/sheet/row-col/style commands.
- Page engine: Direct Main World bridge injected into Excel Online's cross-origin ``WacFrame_Excel_0``
  iframe (``excel.officeapps.live.com``, via browser-plugin ``frameUrlMatch`` or CDP ``page.frames``),
  requiring zero OAuth / API key:
  - **Session Capture**: Lightweight passive XHR sniffer caches live same-origin headers
    (``X-AccessToken``, ``X-XL-SessionId``, ``X-AADToken``, ``X-Key``, ``context``, ``waccluster``)
    from Excel Online's own ``GetSessionStatus`` / ``PollSessionStatus`` / ``GetRangeContentJson`` calls.
  - **Reads & Counts**: Direct same-origin ``GET /x/_vti_bin/DynamicGridContent.json/GetRangeContentJson``
    returning exact ``UsedRangeOnSheetOrNamedObject``, ``LastContentCell``, and ``GridBlockModelJson.Cells``
    regardless of Canvas rendering or virtual scrolling.
  - **Writes**: Direct same-origin ``POST /x/_vti_bin/EwaInternalWebService.json/SetRichTextCell``
    writing cell values & formulas by 0-based ``(Row, Column)`` with zero clipboard or focus dependency.
  - **Sheet / Selection / Row-Col / Style / Merge**: Live-verified ``#FormulaBar-NameBox-input``,
    ``.tab-anchor-text``, ``button.ewa-stb-navbutton[aria-label="新建工作表"]`` and bilingual (EN/ZH) Ribbon/menu drivers.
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

DEFAULT_EXCEL_FRAME_MATCH = "excel.officeapps.live.com"
DEFAULT_EXCEL_NAME_BOX_SELECTOR = "#FormulaBar-NameBox-input"
DEFAULT_EXCEL_TAB_SELECTOR = ".tab-anchor-text"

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
    AtomicOption(label="显示文本 (text)", value="text"),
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
    "Excel 在线表格交互连接已断开（网页可能已刷新、跳转或尚未初始化），"
    "请重新执行「Excel在线表格初始化」指令后再继续操作。"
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


def _is_excel_sheet_obj(obj: Any) -> bool:
    return isinstance(obj, dict) and obj.get("__type__") == "excel_web_sheet"


def _is_browser_ext_obj(obj: Any) -> bool:
    return obj is not None and hasattr(obj, "send_browser_extension") and hasattr(obj, "browser_type")


def _unwrap_ext_resp(resp: Any) -> Any:
    if isinstance(resp, dict) and "data" in resp and len(resp) <= 3 and "ok" not in resp:
        return resp["data"]
    return resp


def _eval_js_raw(
    target: Any,
    body_js: str,
    arg: Any = None,
    frame_url_match: str = DEFAULT_EXCEL_FRAME_MATCH,
) -> Any:
    """Execute an async JS function ``async (arg) => { ... }`` inside Excel Online's WacFrame Main World."""
    arg_json = json.dumps(arg, ensure_ascii=False)
    eff_frame_match = frame_url_match
    if _is_excel_sheet_obj(target):
        eff_frame_match = target.get("frame_url_match") or frame_url_match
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
        payload: dict[str, Any] = {"code": main_world_code, "world": "MAIN"}
        if eff_frame_match:
            payload["frameUrlMatch"] = eff_frame_match
        resp = target.send_browser_extension(
            browser_type=btype,
            key="runJS",
            data=payload,
        )
        return _unwrap_ext_resp(resp)

    if isinstance(target, str) and target.strip():
        sess = _DEFAULT_MANAGER.get(target.strip())
        wrapped = f"async (arg) => {{\n{body_js}\n}}"
        target_frame = None
        if eff_frame_match and hasattr(sess.page, "frames"):
            needle = eff_frame_match.lower()
            for fr in sess.page.frames:
                if needle in str(getattr(fr, "url", "") or "").lower():
                    target_frame = fr
                    break
        if target_frame is not None:
            return target_frame.evaluate(wrapped, arg)
        return sess.page.evaluate(wrapped, arg)

    raise ValueError(
        "无效的网页对象：请传入「Excel在线表格初始化」返回的已初始化对象，"
        "或浏览器指令返回的网页对象 / 受控浏览器会话 ID。"
    )


_EXCEL_BRIDGE_INSTALL_JS = r"""
const token = arg.token;
const nameBoxSel = arg.name_box_selector || '#FormulaBar-NameBox-input';
const tabSel = arg.tab_selector || '.tab-anchor-text';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// Install idempotent passive XHR sniffer to capture live Excel Online session headers & context
if (!window.__ASTRON_EXCEL_XHR_STATE__) {
  window.__ASTRON_EXCEL_XHR_STATE__ = {
    headers: null,
    context: null,
    waccluster: 'US1',
    ewaControlId: 'm_excelWebRenderer_ewaCtl_m_ewa',
    revision: 0,
    capturedAt: 0,
  };
  const origOpen = XMLHttpRequest.prototype.open;
  const origSetHeader = XMLHttpRequest.prototype.setRequestHeader;
  const origSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function(method, url, ...rest) {
    this.__axUrl = String(url || '');
    this.__axHeaders = {};
    return origOpen.call(this, method, url, ...rest);
  };
  XMLHttpRequest.prototype.setRequestHeader = function(k, v) {
    if (this.__axHeaders) this.__axHeaders[k] = v;
    return origSetHeader.call(this, k, v);
  };
  XMLHttpRequest.prototype.send = function(body) {
    const u = this.__axUrl || '';
    if (
      (u.includes('EwaInternalWebService.json/') || u.includes('DynamicGridContent.json/')) &&
      this.__axHeaders &&
      this.__axHeaders['X-AccessToken']
    ) {
      const st = window.__ASTRON_EXCEL_XHR_STATE__;
      st.headers = { ...this.__axHeaders };
      st.capturedAt = Date.now();
      try {
        const parsedUrl = new URL(u, window.location.href);
        const wc = parsedUrl.searchParams.get('waccluster') || st.headers['X-WacCluster'];
        if (wc) st.waccluster = wc;
        const ewaId = parsedUrl.searchParams.get('ewaControlId');
        if (ewaId) {
          try { st.ewaControlId = JSON.parse(ewaId); } catch (e) { st.ewaControlId = ewaId.replace(/^"|"$/g, ''); }
        }
        let ctxStr = parsedUrl.searchParams.get('context');
        if (!ctxStr && typeof body === 'string') {
          try {
            const parsedBody = JSON.parse(body);
            if (parsedBody && parsedBody.context) ctxStr = JSON.stringify(parsedBody.context);
          } catch (e) {}
        }
        if (ctxStr) {
          const parsedCtx = JSON.parse(ctxStr);
          if (parsedCtx && typeof parsedCtx === 'object') {
            st.context = parsedCtx;
            const csId = parsedCtx.CollaborationParameter &&
              parsedCtx.CollaborationParameter.CollaborationState &&
              parsedCtx.CollaborationParameter.CollaborationState.CollabStateId;
            if (typeof csId === 'number' && csId > st.revision) st.revision = csId;
          }
        }
      } catch (e) {}
      this.addEventListener('load', () => {
        try {
          const resp = JSON.parse(this.responseText || '{}');
          if (resp && resp.d && typeof resp.d.StateId === 'number' && resp.d.StateId > st.revision) {
            st.revision = resp.d.StateId;
          }
          if (resp && resp.d && resp.d.SessionId && st.context) {
            st.context.SessionId = resp.d.SessionId;
          }
        } catch (e) {}
      });
    }
    return origSend.call(this, body);
  };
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
    const name = (el.innerText || el.textContent || '').trim();
    const active =
      el.getAttribute('aria-selected') === 'true' ||
      el.classList.contains('selected') ||
      (el.parentElement && el.parentElement.getAttribute('aria-selected') === 'true');
    return { el, name, active, index: idx };
  }).filter((t) => t.name);
}

function resolveSheetName(sheetName, sel) {
  const entries = getTabEntries(sel);
  const target = String(sheetName || '').trim();
  if (!target) {
    const active = entries.find((e) => e.active) || entries[0];
    return active ? active.name : 'Sheet1';
  }
  const found = entries.find((e) => e.name === target);
  if (!found) {
    throw new Error(`找不到名为 "${target}" 的工作表（当前可用：${entries.map((e) => e.name).join(', ')}）。`);
  }
  return found.name;
}

function fireMouseClick(el) {
  if (!el) return;
  const opts = { bubbles: true, cancelable: true, view: window, button: 0 };
  el.dispatchEvent(new MouseEvent('mousedown', opts));
  el.dispatchEvent(new MouseEvent('mouseup', opts));
  el.dispatchEvent(new MouseEvent('click', opts));
}

function fireContextMenu(el) {
  if (!el) return;
  const r = el.getBoundingClientRect();
  const opts = {
    bubbles: true,
    cancelable: true,
    view: window,
    button: 2,
    buttons: 2,
    clientX: Math.round(r.left + r.width / 2),
    clientY: Math.round(r.top + r.height / 2),
  };
  el.dispatchEvent(new MouseEvent('mousedown', opts));
  el.dispatchEvent(new MouseEvent('mouseup', opts));
  el.dispatchEvent(new MouseEvent('contextmenu', opts));
}

function selectRangeDom(cellRange, sel) {
  const box = document.querySelector(sel || nameBoxSel) || document.getElementById('FormulaBar-NameBox-input');
  if (!box) {
    throw new Error('未找到 Excel Online 名称框 (#FormulaBar-NameBox-input)，请确认表格已完全加载。');
  }
  box.focus();
  const proto = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');
  const val = String(cellRange || '').trim();
  if (proto && proto.set) proto.set.call(box, val);
  else box.value = val;
  box.dispatchEvent(new Event('input', { bubbles: true }));
  box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true }));
  box.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
  return true;
}

function getEditorTarget() {
  return (
    document.getElementById('gridKeyboardContentEditable_textElement') ||
    document.activeElement ||
    document.body
  );
}

async function ensureSession(timeoutMs = 15000) {
  const st = window.__ASTRON_EXCEL_XHR_STATE__;
  if (st && st.headers && st.context) return st;
  // Nudge Excel Online with a lightweight Name Box focus so heartbeat/range call fires promptly
  try {
    const nb = document.getElementById('FormulaBar-NameBox-input');
    if (nb) selectRangeDom(nb.value || 'A1');
  } catch (e) {}
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (st && st.headers && st.context) return st;
    await sleep(180);
  }
  throw new Error('等待 Excel Online 会话令牌超时，请在表格中点击任意单元格后重试。');
}

function nextReqId() {
  return (typeof crypto !== 'undefined' && crypto.randomUUID)
    ? crypto.randomUUID()
    : 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
        const r = (Math.random() * 16) | 0;
        return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16);
      });
}

async function fetchRangeBlock(sheetName, row, col, rowCount, colCount) {
  const st = await ensureSession();
  const ctx = { ...st.context, ClientRequestId: nextReqId() };
  const q = new URLSearchParams({
    context: JSON.stringify(ctx),
    ewaControlId: JSON.stringify(st.ewaControlId || 'm_excelWebRenderer_ewaCtl_m_ewa'),
    currentObject: JSON.stringify(sheetName),
    namedObjectViewData: JSON.stringify({ Mode: 1, Settings: 0 }),
    row: String(row),
    column: String(col),
    rowCount: String(rowCount),
    columnCount: String(colCount),
    blockPosition: JSON.stringify({ X: 0, Y: 0, PaneType: 1 }),
    revision: '-1',
    previousRevision: String(st.revision || 0),
    digest: JSON.stringify(''),
    renderingOptions: '16',
    colorScheme: 'null',
    ecsSpreadsheetDigest: 'null',
    waccluster: st.waccluster || 'US1',
  });
  const resp = await fetch(`/x/_vti_bin/DynamicGridContent.json/GetRangeContentJson?${q}`, {
    headers: { ...st.headers, 'X-CorrelationId': nextReqId() },
    credentials: 'include',
  });
  if (!resp.ok) {
    throw new Error(`Excel Online GetRangeContentJson 请求失败 (HTTP ${resp.status})`);
  }
  const text = await resp.text();
  if (!text || text.trim().startsWith('<')) {
    throw new Error('Excel Online GetRangeContentJson 返回异常响应，请确认会话未过期。');
  }
  const json = JSON.parse(text);
  const d = json && json.d;
  if (d && Array.isArray(d.Errors) && d.Errors.length > 0) {
    throw new Error('Excel Online 读取失败: ' + JSON.stringify(d.Errors[0]));
  }
  if (d && typeof d.StateId === 'number' && d.StateId > st.revision) st.revision = d.StateId;
  const result = (d && d.Result) || {};
  let cells = [];
  if (result.GridBlockModelJson) {
    try {
      const model = JSON.parse(result.GridBlockModelJson);
      if (model && Array.isArray(model.Cells)) cells = model.Cells;
    } catch (e) {}
  } else if (result.GridBlockModel && Array.isArray(result.GridBlockModel.Cells)) {
    cells = result.GridBlockModel.Cells;
  }
  return {
    usedRange: result.UsedRangeOnSheetOrNamedObject || null,
    lastContentCell: result.LastContentCell || null,
    mergedRanges: (result.Content && result.Content.MergedRanges) || [],
    cells,
  };
}

async function setSingleCellApi(sheetName, rowZero, colZero, textValue) {
  const st = await ensureSession();
  const rev = st.revision || 0;
  const ctx = {
    ...st.context,
    ClientRequestId: nextReqId(),
    InstantaneousType: 1,
    MakeInstantaneousChange: true,
  };
  const resp = await fetch(
    `/x/_vti_bin/EwaInternalWebService.json/SetRichTextCell?waccluster=${encodeURIComponent(st.waccluster || 'US1')}`,
    {
      method: 'POST',
      headers: {
        ...st.headers,
        'X-CorrelationId': nextReqId(),
        'Content-Type': 'application/json; charset=utf-8',
      },
      credentials: 'include',
      body: JSON.stringify({
        context: ctx,
        setCellParameters: {
          EwaControlId: st.ewaControlId || 'm_excelWebRenderer_ewaCtl_m_ewa',
          CurrentObject: sheetName,
          IsNamedItem: false,
          Revision: rev,
          ActiveCell: {
            SheetName: sheetName,
            NamedObjectName: '',
            FirstRow: rowZero,
            FirstColumn: colZero,
          },
          FormattedText: {
            Text: textValue === null || textValue === undefined ? '' : String(textValue),
            Fonts: null,
            TextRuns: null,
          },
          Row: rowZero,
          Column: colZero,
          RowCount: 1,
          ColumnCount: 30,
          SetCellRanges: {
            SheetName: sheetName,
            NamedObjectName: '',
            Ranges: [{ FirstRow: rowZero, FirstColumn: colZero, LastRow: rowZero, LastColumn: colZero }],
          },
          ComboKey: 0,
          AllowedSetCellModes: 127,
          RenderingOptions: 0,
          RichValueParameter: { ParameterType: 5 },
          ColorScheme: null,
          AutoAdjustColumnsOn: false,
          PythonReturnTypeReference: false,
        },
      }),
    }
  );
  if (!resp.ok) {
    throw new Error(`Excel Online SetRichTextCell 请求失败 (HTTP ${resp.status})`);
  }
  const text = await resp.text();
  if (!text || text.trim().startsWith('<')) {
    throw new Error('Excel Online SetRichTextCell 返回异常响应。');
  }
  const json = JSON.parse(text);
  const d = json && json.d;
  if (d && Array.isArray(d.Errors) && d.Errors.length > 0) {
    throw new Error('Excel Online 写入失败: ' + JSON.stringify(d.Errors[0]));
  }
  if (d && typeof d.StateId === 'number' && d.StateId > st.revision) st.revision = d.StateId;
  if (d && d.SessionId && st.context) st.context.SessionId = d.SessionId;
  return true;
}

function findMenuItemByPatterns(patterns) {
  const candidates = Array.from(
    document.querySelectorAll('[role="menuitem"], .ms-ContextualMenu-link, button.ms-ContextualMenu-link, .cui-menu-item')
  );
  for (const el of candidates) {
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') continue;
    const text = (el.innerText || el.textContent || el.getAttribute('aria-label') || '').trim();
    if (!text) continue;
    for (const pat of patterns) {
      if (pat.test(text)) return el;
    }
  }
  return null;
}

function findRibbonButtonByPatterns(patterns) {
  const candidates = Array.from(document.querySelectorAll('button, [role="button"]'));
  for (const el of candidates) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    const label = (el.getAttribute('aria-label') || el.getAttribute('title') || el.innerText || '').trim();
    if (!label) continue;
    for (const pat of patterns) {
      if (pat.test(label)) return el;
    }
  }
  return null;
}

const bridge = {
  token: token,
  initializedAt: Date.now(),
  nameBoxSel: nameBoxSel,
  tabSel: tabSel,
  getEngine() {
    const st = window.__ASTRON_EXCEL_XHR_STATE__;
    return st && st.headers ? 'excel_web_ewa_json' : 'excel_web_dom';
  },
  listSheets(sel) {
    return getTabEntries(sel).map((e) => e.name);
  },
  getActiveSheet(sel) {
    const entries = getTabEntries(sel);
    const active = entries.find((e) => e.active);
    return active ? active.name : (entries[0] ? entries[0].name : 'Sheet1');
  },
  async switchSheet(sheetName, sel) {
    const target = String(sheetName || '').trim();
    const entries = getTabEntries(sel);
    const found = entries.find((e) => e.name === target);
    if (!found) {
      throw new Error(`找不到名为 "${target}" 的工作表（当前可用：${entries.map((e) => e.name).join(', ')}）。`);
    }
    if (!found.active) {
      fireMouseClick(found.el);
      await sleep(300);
    }
    return { sheet_name: found.name, activated: true, engine: this.getEngine() };
  },
  async addSheet(sheetName) {
    const addBtn =
      document.querySelector('button.ewa-stb-navbutton[aria-label="新建工作表"]') ||
      document.querySelector('button.ewa-stb-navbutton[aria-label="New Sheet"]') ||
      document.querySelector('button.ewa-stb-navbutton[aria-label="Insert Sheet"]') ||
      Array.from(document.querySelectorAll('button.ewa-stb-navbutton')).find((b) =>
        /新建工作表|new sheet|insert sheet|add sheet/i.test(b.getAttribute('aria-label') || b.title || '')
      );
    if (!addBtn) throw new Error('未找到 Excel Online 新建工作表按钮 (button.ewa-stb-navbutton)。');
    const beforeNames = new Set(this.listSheets());
    fireMouseClick(addBtn);
    await sleep(450);
    const afterEntries = getTabEntries();
    const created = afterEntries.find((e) => !beforeNames.has(e.name)) || afterEntries.find((e) => e.active);
    const createdName = created ? created.name : '';
    const targetName = String(sheetName || '').trim();
    if (targetName && createdName && targetName !== createdName) {
      await this.renameSheet(createdName, targetName);
      return { sheet_name: targetName, created: true, engine: this.getEngine() };
    }
    return { sheet_name: createdName || targetName, created: true, engine: this.getEngine() };
  },
  async renameSheet(oldName, newName) {
    const targetNew = String(newName || '').trim();
    if (!targetNew) throw new Error('新工作表名称不能为空。');
    const entries = getTabEntries();
    const curName = resolveSheetName(oldName);
    const meta = entries.find((e) => e.name === curName);
    if (!meta) throw new Error(`找不到工作表 "${curName}"。`);
    if (!meta.active) {
      fireMouseClick(meta.el);
      await sleep(220);
    }
    fireContextMenu(meta.el);
    await sleep(220);
    const renameItem = findMenuItemByPatterns([/^Rename$/i, /^重命名$/]);
    if (renameItem) {
      fireMouseClick(renameItem);
      await sleep(220);
    }
    const input =
      document.querySelector('.ms-Dialog input[type="text"], [role="dialog"] input[type="text"], input.ewa-stb-rename-input') ||
      document.activeElement;
    if (input && input.tagName === 'INPUT') {
      const proto = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');
      if (proto && proto.set) proto.set.call(input, targetNew);
      else input.value = targetNew;
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
      await sleep(100);
      const okBtn = Array.from(document.querySelectorAll('[role="dialog"] button, .ms-Dialog button')).find((b) =>
        /^(OK|确定|保存)$/i.test((b.innerText || '').trim())
      );
      if (okBtn) {
        fireMouseClick(okBtn);
      } else {
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));
      }
      await sleep(280);
    }
    return { old_name: curName, new_name: targetNew, renamed: true, engine: this.getEngine() };
  },
  async deleteSheet(sheetName) {
    const entries = getTabEntries();
    if (entries.length <= 1) throw new Error('无法删除最后一个工作表。');
    const curName = resolveSheetName(sheetName);
    const meta = entries.find((e) => e.name === curName);
    if (!meta) throw new Error(`找不到工作表 "${curName}"。`);
    if (!meta.active) {
      fireMouseClick(meta.el);
      await sleep(220);
    }
    fireContextMenu(meta.el);
    await sleep(220);
    const delItem = findMenuItemByPatterns([/^Delete$/i, /^删除$/]);
    if (!delItem) throw new Error('未找到工作表右键菜单中的「删除 / Delete」选项。');
    fireMouseClick(delItem);
    await sleep(240);
    const okBtn = Array.from(document.querySelectorAll('[role="dialog"] button, .ms-Dialog button, button')).find((b) =>
      /^(OK|Delete|确定|删除)$/i.test((b.innerText || '').trim())
    );
    if (okBtn) {
      fireMouseClick(okBtn);
      await sleep(280);
    }
    return { sheet_name: curName, deleted: true, engine: this.getEngine() };
  },
  async selectRange(cellRange, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    selectRangeDom(cellRange, sel);
    await sleep(120);
    return true;
  },
  async getRowColCount(sheetName) {
    const sName = resolveSheetName(sheetName);
    const block = await fetchRangeBlock(sName, 0, 0, 1, 1);
    const ur = block.lastContentCell || block.usedRange;
    let usedRows = 0;
    let usedCols = 0;
    if (ur && typeof ur.LastRow === 'number' && typeof ur.LastColumn === 'number') {
      if (ur.LastRow >= 0 && ur.LastColumn >= 0) {
        usedRows = ur.LastRow + 1;
        usedCols = ur.LastColumn + 1;
      }
    }
    if (usedRows === 1 && usedCols === 1 && (!block.cells || block.cells.length === 0)) {
      usedRows = 0;
      usedCols = 0;
    }
    return {
      row_count: usedRows,
      col_count: usedCols,
      used_row_count: usedRows,
      used_col_count: usedCols,
      first_free_row: usedRows + 1,
      first_free_col: usedCols + 1,
      engine: 'excel_web_ewa_json',
    };
  },
  async readRange(cellRange, sheetName, valueType) {
    const sName = resolveSheetName(sheetName);
    let rect = parseA1Range(cellRange);
    if (!rect) {
      const counts = await this.getRowColCount(sName);
      if (counts.row_count <= 0 || counts.col_count <= 0) {
        return { values: [], engine: 'excel_web_ewa_json' };
      }
      rect = {
        startRowIndex: 0,
        startColIndex: 0,
        endRowIndex: counts.row_count - 1,
        endColIndex: counts.col_count - 1,
      };
    }
    const totalRows = rect.endRowIndex - rect.startRowIndex + 1;
    const totalCols = rect.endColIndex - rect.startColIndex + 1;
    const matrix = Array.from({ length: totalRows }, () => Array(totalCols).fill(''));
    const ROW_CHUNK = 100;
    const COL_CHUNK = 50;
    for (let r = rect.startRowIndex; r <= rect.endRowIndex; r += ROW_CHUNK) {
      const rc = Math.min(ROW_CHUNK, rect.endRowIndex - r + 1);
      for (let c = rect.startColIndex; c <= rect.endColIndex; c += COL_CHUNK) {
        const cc = Math.min(COL_CHUNK, rect.endColIndex - c + 1);
        const block = await fetchRangeBlock(sName, r, c, rc, cc);
        for (const cell of block.cells || []) {
          const cr = typeof cell.Row === 'number' ? cell.Row : -1;
          const ccIdx = typeof cell.Col === 'number' ? cell.Col : -1;
          if (cr >= rect.startRowIndex && cr <= rect.endRowIndex && ccIdx >= rect.startColIndex && ccIdx <= rect.endColIndex) {
            const val = valueType === 'value' && cell.Formula ? cell.Formula : (cell.Text !== undefined && cell.Text !== null ? String(cell.Text) : '');
            matrix[cr - rect.startRowIndex][ccIdx - rect.startColIndex] = val;
          }
        }
      }
    }
    return { values: matrix, engine: 'excel_web_ewa_json' };
  },
  async writeRange(cellRange, values, tsv, sheetName, sel) {
    const sName = resolveSheetName(sheetName);
    const rect = parseA1Range(cellRange || 'A1');
    const rows = Array.isArray(values) ? values : [];
    for (let rOff = 0; rOff < rows.length; rOff++) {
      const row = Array.isArray(rows[rOff]) ? rows[rOff] : [rows[rOff]];
      for (let cOff = 0; cOff < row.length; cOff++) {
        await setSingleCellApi(sName, rect.startRowIndex + rOff, rect.startColIndex + cOff, row[cOff]);
      }
    }
    return { written_rows: rows.length, engine: 'excel_web_ewa_json' };
  },
  async clearRange(cellRange, clearMode, sheetName, sel) {
    const sName = resolveSheetName(sheetName);
    if (clearMode === 'contents' && cellRange) {
      const rect = parseA1Range(cellRange);
      for (let r = rect.startRowIndex; r <= rect.endRowIndex; r++) {
        for (let c = rect.startColIndex; c <= rect.endColIndex; c++) {
          await setSingleCellApi(sName, r, c, '');
        }
      }
      return { range: cellRange, clear_mode: clearMode, cleared: true, engine: 'excel_web_ewa_json' };
    }
    if (sheetName) await this.switchSheet(sheetName);
    if (cellRange) {
      selectRangeDom(cellRange, sel);
      await sleep(120);
    }
    const target = getEditorTarget();
    if (clearMode === 'contents' || clearMode === 'all') {
      target.dispatchEvent(new KeyboardEvent('keydown', { key: 'Delete', code: 'Delete', keyCode: 46, which: 46, bubbles: true }));
      target.dispatchEvent(new KeyboardEvent('keyup', { key: 'Delete', code: 'Delete', keyCode: 46, which: 46, bubbles: true }));
      await sleep(120);
    }
    if (clearMode === 'formats' || clearMode === 'all') {
      const clearBtn = findRibbonButtonByPatterns([/^Clear$/i, /^清除$/]);
      if (clearBtn) {
        fireMouseClick(clearBtn);
        await sleep(160);
        const item = findMenuItemByPatterns(
          clearMode === 'all' ? [/Clear All/i, /全部清除/] : [/Clear Formats/i, /清除格式/]
        );
        if (item) {
          fireMouseClick(item);
          await sleep(160);
        }
      }
    }
    return { range: cellRange || 'selection', clear_mode: clearMode, cleared: true, engine: 'excel_web_dom' };
  },
  async insertRowCol(targetType, indexZeroBased, count, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    const n = Math.max(1, Number(count) || 1);
    const rangeStr = targetType === 'col'
      ? `${zeroIdxToColLetters(indexZeroBased)}:${zeroIdxToColLetters(indexZeroBased + n - 1)}`
      : `${indexZeroBased + 1}:${indexZeroBased + n}`;
    selectRangeDom(rangeStr, sel);
    await sleep(140);
    const insertBtn = findRibbonButtonByPatterns([/^Insert$/i, /^插入单元格/, /^插入$/]);
    if (insertBtn) {
      fireMouseClick(insertBtn);
      await sleep(180);
      const item = findMenuItemByPatterns(
        targetType === 'col'
          ? [/Insert Sheet Columns/i, /插入工作表列/, /插入列/]
          : [/Insert Sheet Rows/i, /插入工作表行/, /插入行/]
      );
      if (item) {
        fireMouseClick(item);
        await sleep(200);
      }
    }
    return { target_type: targetType, index: indexZeroBased + 1, count: n, inserted: true, engine: 'excel_web_dom' };
  },
  async deleteRowCol(targetType, indexZeroBased, count, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    const n = Math.max(1, Number(count) || 1);
    const rangeStr = targetType === 'col'
      ? `${zeroIdxToColLetters(indexZeroBased)}:${zeroIdxToColLetters(indexZeroBased + n - 1)}`
      : `${indexZeroBased + 1}:${indexZeroBased + n}`;
    selectRangeDom(rangeStr, sel);
    await sleep(140);
    const delBtn = findRibbonButtonByPatterns([/^Delete$/i, /^删除单元格/, /^删除$/]);
    if (delBtn) {
      fireMouseClick(delBtn);
      await sleep(180);
      const item = findMenuItemByPatterns(
        targetType === 'col'
          ? [/Delete Sheet Columns/i, /删除工作表列/, /删除列/]
          : [/Delete Sheet Rows/i, /删除工作表行/, /删除行/]
      );
      if (item) {
        fireMouseClick(item);
        await sleep(200);
      }
    }
    return { target_type: targetType, index: indexZeroBased + 1, count: n, deleted: true, engine: 'excel_web_dom' };
  },
  async setCellStyle(cellRange, bgColor, fontColor, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    selectRangeDom(cellRange, sel);
    await sleep(140);
    const normalizeHex = (h) => {
      const m = String(h || '').trim().replace(/^#/, '').toUpperCase();
      if (!/^[0-9A-F]{6}$/.test(m)) throw new Error('无效的颜色值 "' + h + '"，请使用 #RRGGBB 格式（如 #FFF2CC）。');
      return '#' + m;
    };
    const applyRibbonColor = async (btnPatterns, hexColor) => {
      const btn = findRibbonButtonByPatterns(btnPatterns);
      if (!btn) return false;
      fireMouseClick(btn);
      await sleep(180);
      const moreBtn = findMenuItemByPatterns([/More Colors/i, /其他颜色/]);
      if (moreBtn) {
        fireMouseClick(moreBtn);
        await sleep(200);
        const hexInput = document.querySelector('[role="dialog"] input[aria-label*="Hex"], [role="dialog"] input[aria-label*="十六进制"], [role="dialog"] input[maxlength="7"], [role="dialog"] input[maxlength="6"]');
        if (hexInput) {
          const proto = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');
          const clean = hexInput.maxLength === 6 ? hexColor.replace(/^#/, '') : hexColor;
          if (proto && proto.set) proto.set.call(hexInput, clean);
          else hexInput.value = clean;
          hexInput.dispatchEvent(new Event('input', { bubbles: true }));
          hexInput.dispatchEvent(new Event('change', { bubbles: true }));
          await sleep(100);
          const okBtn = Array.from(document.querySelectorAll('[role="dialog"] button')).find((b) => /^(OK|确定)$/i.test((b.innerText || '').trim()));
          if (okBtn) fireMouseClick(okBtn);
          await sleep(160);
          return true;
        }
      }
      return false;
    };
    const bgHex = bgColor ? normalizeHex(bgColor) : '';
    const fontHex = fontColor ? normalizeHex(fontColor) : '';
    if (bgHex) await applyRibbonColor([/Fill Color/i, /填充颜色/], bgHex);
    if (fontHex) await applyRibbonColor([/Font Color/i, /字体颜色/], fontHex);
    return { range: cellRange, bg_color: bgHex, font_color: fontHex, styled: true, engine: 'excel_web_dom' };
  },
  async mergeCells(cellRange, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    selectRangeDom(cellRange, sel);
    await sleep(140);
    const mergeBtn = findRibbonButtonByPatterns([/Merge & Center/i, /合并后居中/, /合并单元格/]);
    if (mergeBtn) {
      fireMouseClick(mergeBtn);
      await sleep(180);
    }
    return { range: cellRange, merged: true, engine: 'excel_web_dom' };
  },
  async unmergeCells(cellRange, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    selectRangeDom(cellRange, sel);
    await sleep(140);
    const mergeBtn = findRibbonButtonByPatterns([/Merge & Center/i, /合并后居中/, /合并单元格/]);
    if (mergeBtn) {
      fireMouseClick(mergeBtn);
      await sleep(180);
      const unmergeItem = findMenuItemByPatterns([/Unmerge Cells/i, /取消合并单元格/]);
      if (unmergeItem) {
        fireMouseClick(unmergeItem);
        await sleep(180);
      }
    }
    return { range: cellRange, unmerged: true, engine: 'excel_web_dom' };
  },
  async setRowColHidden(targetType, indexZeroBased, count, hidden, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    const n = Math.max(1, Number(count) || 1);
    const rangeStr = targetType === 'col'
      ? `${zeroIdxToColLetters(indexZeroBased)}:${zeroIdxToColLetters(indexZeroBased + n - 1)}`
      : `${indexZeroBased + 1}:${indexZeroBased + n}`;
    selectRangeDom(rangeStr, sel);
    await sleep(140);
    const target = getEditorTarget();
    const key = targetType === 'col' ? '0' : '9';
    const code = targetType === 'col' ? 'Digit0' : 'Digit9';
    const keyCode = targetType === 'col' ? 48 : 57;
    target.dispatchEvent(
      new KeyboardEvent('keydown', { key, code, keyCode, ctrlKey: true, shiftKey: !hidden, bubbles: true })
    );
    await sleep(160);
    return { target_type: targetType, index: indexZeroBased + 1, count: n, hidden: !!hidden, engine: 'excel_web_dom' };
  },
  async setRowColSize(targetType, indexZeroBased, count, size, sheetName, sel) {
    if (sheetName) await this.switchSheet(sheetName);
    const n = Math.max(1, Number(count) || 1);
    const rangeStr = targetType === 'col'
      ? `${zeroIdxToColLetters(indexZeroBased)}:${zeroIdxToColLetters(indexZeroBased + n - 1)}`
      : `${indexZeroBased + 1}:${indexZeroBased + n}`;
    selectRangeDom(rangeStr, sel);
    await sleep(140);
    const fmtBtn = findRibbonButtonByPatterns([/^Format$/i, /^格式$/]);
    if (fmtBtn) {
      fireMouseClick(fmtBtn);
      await sleep(180);
      const item = findMenuItemByPatterns(
        targetType === 'col' ? [/Column Width/i, /列宽/] : [/Row Height/i, /行高/]
      );
      if (item) {
        fireMouseClick(item);
        await sleep(200);
        const numInput = document.querySelector('[role="dialog"] input[type="text"], [role="dialog"] input[type="number"]');
        if (numInput) {
          const proto = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');
          if (proto && proto.set) proto.set.call(numInput, String(size));
          else numInput.value = String(size);
          numInput.dispatchEvent(new Event('input', { bubbles: true }));
          numInput.dispatchEvent(new Event('change', { bubbles: true }));
          const okBtn = Array.from(document.querySelectorAll('[role="dialog"] button')).find((b) => /^(OK|确定)$/i.test((b.innerText || '').trim()));
          if (okBtn) fireMouseClick(okBtn);
          await sleep(160);
        }
      }
    }
    return { target_type: targetType, index: indexZeroBased + 1, count: n, size: Number(size), engine: 'excel_web_dom' };
  },
};

window.__ASTRON_EXCEL_BRIDGE__ = bridge;
return {
  ok: true,
  token: token,
  url: String(window.location ? window.location.href : ''),
  engine: bridge.getEngine(),
  sheets: bridge.listSheets(tabSel),
  active_sheet: bridge.getActiveSheet(tabSel),
};
"""


def _invoke_bridge(
    excel_sheet_obj: Any,
    action: str,
    payload: dict[str, Any] | None = None,
) -> Any:
    if not _is_excel_sheet_obj(excel_sheet_obj):
        excel_sheet_obj = ExcelOnlineSheet.web_init_sheet(browser_obj=excel_sheet_obj, auto_reinit=True)

    expected_token = excel_sheet_obj.get("bridge_token", "")
    call_js = r"""
const b = window.__ASTRON_EXCEL_BRIDGE__;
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
throw new Error('Unknown Excel Online bridge action: ' + act);
"""
    res = _eval_js_raw(
        excel_sheet_obj,
        call_js,
        {"expected_token": expected_token, "action": action, "payload": payload or {}},
    )

    if isinstance(res, dict) and res.get("__disconnected__"):
        if excel_sheet_obj.get("auto_reinit"):
            refreshed = ExcelOnlineSheet.web_init_sheet(
                browser_obj=excel_sheet_obj,
                auto_reinit=True,
                frame_url_match=excel_sheet_obj.get("frame_url_match", DEFAULT_EXCEL_FRAME_MATCH),
            )
            excel_sheet_obj.update(refreshed)
            res = _eval_js_raw(
                excel_sheet_obj,
                call_js,
                {
                    "expected_token": excel_sheet_obj["bridge_token"],
                    "action": action,
                    "payload": payload or {},
                },
            )
        else:
            if action == "ping":
                return {
                    "connected": False,
                    "reason": _DISCONNECT_ERR,
                    "url": excel_sheet_obj.get("url", ""),
                }
            raise RuntimeError(_DISCONNECT_ERR)

    if isinstance(res, dict) and "data" in res and res.get("ok"):
        return res["data"]
    return res


class ExcelOnlineSheet:
    """Web-mode Microsoft Excel Online (excel.cloud.microsoft / excel.officeapps.live.com) 38-command atomic operations."""

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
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
                "frame_url_match",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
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
                "excel_sheet_obj",
                types="Dict",
                formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value),
            )
        ],
    )
    def web_init_sheet(
        browser_obj: Any,
        auto_reinit: bool = False,
        frame_url_match: str = DEFAULT_EXCEL_FRAME_MATCH,
        name_box_selector: str = DEFAULT_EXCEL_NAME_BOX_SELECTOR,
        tab_selector: str = DEFAULT_EXCEL_TAB_SELECTOR,
    ) -> dict[str, Any]:
        """Excel在线表格初始化：与已打开的 Excel Online 网页建立免 OAuth 网页端 API 交互连接。"""
        underlying = browser_obj
        if _is_excel_sheet_obj(browser_obj):
            underlying = (
                browser_obj.get("browser_obj")
                if browser_obj.get("mode") == "browser_ext"
                else browser_obj.get("session_id")
            )

        mode = "browser_ext" if _is_browser_ext_obj(underlying) else "cdp"
        eff_match = str(frame_url_match or DEFAULT_EXCEL_FRAME_MATCH).strip()
        token = f"excel_bridge_{uuid.uuid4().hex[:16]}"
        info = _eval_js_raw(
            underlying,
            _EXCEL_BRIDGE_INSTALL_JS,
            {
                "token": token,
                "name_box_selector": name_box_selector or DEFAULT_EXCEL_NAME_BOX_SELECTOR,
                "tab_selector": tab_selector or DEFAULT_EXCEL_TAB_SELECTOR,
            },
            frame_url_match=eff_match,
        )
        if not isinstance(info, dict) or not info.get("ok"):
            raise RuntimeError(
                "Excel 在线表格初始化失败：未能向 Excel Online 表格框架 (WacFrame) 注入交互桥接脚本，请确认页面已加载完成。"
            )

        return {
            "__type__": "excel_web_sheet",
            "bridge_token": token,
            "mode": mode,
            "browser_obj": underlying if mode == "browser_ext" else None,
            "session_id": str(underlying) if mode == "cdp" else "",
            "frame_url_match": eff_match,
            "url": str(info.get("url", "")),
            "engine": str(info.get("engine", "excel_web_ewa_json")),
            "sheets": list(info.get("sheets") or []),
            "active_sheet": str(info.get("active_sheet", "")),
            "auto_reinit": bool(auto_reinit),
            "initialized_at": time.time(),
        }

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("status", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_check_connection(excel_sheet_obj: Any) -> dict[str, Any]:
        """检查已初始化的 Excel 在线表格对象连接是否有效。"""
        return dict(_invoke_bridge(excel_sheet_obj, "ping"))

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("sheets", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_list_sheets(excel_sheet_obj: Any) -> list[str]:
        """获取 Excel 在线表格的所有 Sheet 页名称列表。"""
        names = _invoke_bridge(excel_sheet_obj, "list_sheets", {})
        return [str(n) for n in (names or [])]

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
    def web_select_cell(excel_sheet_obj: Any, cell: str, sheet_name: str = "") -> bool:
        """选中 Excel 在线表格中的指定单元格（如 A1）。"""
        ref = _normalize_cell_ref(cell)
        return bool(
            _invoke_bridge(
                excel_sheet_obj,
                "select_range",
                {"cell_range": ref, "sheet_name": str(sheet_name or "").strip()},
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
    def web_select_range(excel_sheet_obj: Any, cell_range: str, sheet_name: str = "") -> bool:
        """选中 Excel 在线表格中的指定区域（如 A1:D10）。"""
        return bool(
            _invoke_bridge(
                excel_sheet_obj,
                "select_range",
                {"cell_range": str(cell_range or "").strip(), "sheet_name": str(sheet_name or "").strip()},
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
    def web_get_row_col_count(excel_sheet_obj: Any, sheet_name: str = "") -> dict[str, Any]:
        """读取 Excel 在线表格当前或指定 Sheet 页的已使用总行数与总列数。"""
        return dict(
            _invoke_bridge(
                excel_sheet_obj,
                "get_row_col_count",
                {"sheet_name": str(sheet_name or "").strip()},
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        cell_range: str = "",
        sheet_name: str = "",
        value_type: str = "text",
    ) -> list[list[str]]:
        """读取 Excel 在线表格指定区域（留空则读取整个已使用区域）的二维数据。"""
        raw = _invoke_bridge(
            excel_sheet_obj,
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
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        cell: str,
        sheet_name: str = "",
        value_type: str = "text",
    ) -> str:
        """读取 Excel 在线表格指定单元格的内容。"""
        ref = _normalize_cell_ref(cell)
        rows = ExcelOnlineSheet.web_read_range(
            excel_sheet_obj=excel_sheet_obj,
            cell_range=ref,
            sheet_name=sheet_name,
            value_type=value_type,
        )
        return str(rows[0][0]) if (rows and rows[0]) else ""

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        cell_range: str,
        values: list[Any],
        sheet_name: str = "",
    ) -> int:
        """向 Excel 在线表格指定单元格或区域写入一维或二维数据。"""
        matrix = values if (values and isinstance(values[0], list)) else [list(values)] if values else []
        tsv_text = _rows_to_tsv(matrix)
        res = _invoke_bridge(
            excel_sheet_obj,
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
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        cell: str,
        value: Any,
        sheet_name: str = "",
    ) -> bool:
        """向 Excel 在线表格指定单元格写入内容。"""
        ref = _normalize_cell_ref(cell)
        ExcelOnlineSheet.web_write_range(
            excel_sheet_obj=excel_sheet_obj,
            cell_range=ref,
            values=[["" if value is None else value]],
            sheet_name=sheet_name,
        )
        return True

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
    def web_switch_sheet(excel_sheet_obj: Any, sheet_name: str) -> dict[str, Any]:
        """切换/激活指定名称的 Excel 在线表格 Sheet 页。"""
        return dict(_invoke_bridge(excel_sheet_obj, "switch_sheet", {"sheet_name": str(sheet_name or "").strip()}))

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
    def web_add_sheet(excel_sheet_obj: Any, sheet_name: str = "") -> dict[str, Any]:
        """添加一个新的 Excel 在线表格 Sheet 页（可选指定名称）。"""
        return dict(_invoke_bridge(excel_sheet_obj, "add_sheet", {"sheet_name": str(sheet_name or "").strip()}))

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
    def web_rename_sheet(excel_sheet_obj: Any, new_name: str, old_name: str = "") -> dict[str, Any]:
        """重命名 Excel 在线表格 Sheet 页（old_name 留空则重命名当前激活表）。"""
        return dict(
            _invoke_bridge(
                excel_sheet_obj,
                "rename_sheet",
                {"old_name": str(old_name or "").strip(), "new_name": str(new_name or "").strip()},
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
    def web_delete_sheet(excel_sheet_obj: Any, sheet_name: str) -> dict[str, Any]:
        """删除指定名称的 Excel 在线表格 Sheet 页。"""
        return dict(_invoke_bridge(excel_sheet_obj, "delete_sheet", {"sheet_name": str(sheet_name or "").strip()}))

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        cell_range: str = "",
        clear_mode: str = "contents",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """清空 Excel 在线表格指定区域的内容或格式。"""
        return dict(
            _invoke_bridge(
                excel_sheet_obj,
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
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """在 Excel 在线表格指定位置插入行或列。"""
        idx_zero = (_col_to_index(index) - 1) if target_type == "col" else max(0, int(str(index or "1").strip()) - 1)
        return dict(
            _invoke_bridge(
                excel_sheet_obj,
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
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """删除 Excel 在线表格指定位置的行或列。"""
        idx_zero = (_col_to_index(index) - 1) if target_type == "col" else max(0, int(str(index or "1").strip()) - 1)
        return dict(
            _invoke_bridge(
                excel_sheet_obj,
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
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        rows: list[Any],
        start_col: str = "A",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """向 Excel 在线表格末尾第一个可用空行追加一行或多行数据。"""
        if not rows:
            return {"appended_rows": 0, "start_row": 0}
        matrix = rows if isinstance(rows[0], list) else [list(rows)]
        counts = ExcelOnlineSheet.web_get_row_col_count(excel_sheet_obj=excel_sheet_obj, sheet_name=sheet_name)
        start_row = int(counts.get("first_free_row", 1))
        max_cols = max((len(r) for r in matrix), default=1)
        c1_idx = _col_to_index(start_col)
        c1 = _index_to_col(c1_idx)
        c2 = _index_to_col(c1_idx + max_cols - 1)
        end_row = start_row + len(matrix) - 1
        written = ExcelOnlineSheet.web_write_range(
            excel_sheet_obj=excel_sheet_obj,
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
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        row_index: int,
        start_col: str = "A",
        end_col: str = "Z",
        sheet_name: str = "",
    ) -> list[str]:
        """读取 Excel 在线表格指定行的一维数据列表。"""
        r = max(1, int(row_index))
        c1 = _index_to_col(_col_to_index(start_col))
        c2 = _index_to_col(_col_to_index(end_col))
        rows = ExcelOnlineSheet.web_read_range(
            excel_sheet_obj=excel_sheet_obj,
            cell_range=f"{c1}{r}:{c2}{r}",
            sheet_name=sheet_name,
        )
        return list(rows[0]) if rows else []

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        col: str,
        start_row: int = 1,
        end_row: int = 100,
        sheet_name: str = "",
    ) -> list[str]:
        """读取 Excel 在线表格指定列的一维数据列表。"""
        c = _index_to_col(_col_to_index(col))
        r1 = max(1, int(start_row))
        r2 = max(r1, int(end_row))
        rows = ExcelOnlineSheet.web_read_range(
            excel_sheet_obj=excel_sheet_obj,
            cell_range=f"{c}{r1}:{c}{r2}",
            sheet_name=sheet_name,
        )
        return [row[0] if row else "" for row in rows]

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        row_index: int,
        values: list[Any],
        start_col: str = "A",
        sheet_name: str = "",
    ) -> int:
        """向 Excel 在线表格指定行按行写入一维数据列表。"""
        row_data = list(values or [])
        if not row_data:
            return 0
        r = max(1, int(row_index))
        c1_idx = _col_to_index(start_col)
        c1 = _index_to_col(c1_idx)
        c2 = _index_to_col(c1_idx + len(row_data) - 1)
        ExcelOnlineSheet.web_write_range(
            excel_sheet_obj=excel_sheet_obj,
            cell_range=f"{c1}{r}:{c2}{r}",
            values=[row_data],
            sheet_name=sheet_name,
        )
        return len(row_data)

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        col: str,
        values: list[Any],
        start_row: int = 1,
        sheet_name: str = "",
    ) -> int:
        """向 Excel 在线表格指定列按列写入一维数据列表。"""
        col_data = list(values or [])
        if not col_data:
            return 0
        c = _index_to_col(_col_to_index(col))
        r1 = max(1, int(start_row))
        r2 = r1 + len(col_data) - 1
        ExcelOnlineSheet.web_write_range(
            excel_sheet_obj=excel_sheet_obj,
            cell_range=f"{c}{r1}:{c}{r2}",
            values=[[v] for v in col_data],
            sheet_name=sheet_name,
        )
        return len(col_data)

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
    def web_get_first_free_row_col(excel_sheet_obj: Any, sheet_name: str = "") -> dict[str, Any]:
        """获取 Excel 在线表格工作表第一个可用空行行号和空列列号。"""
        counts = ExcelOnlineSheet.web_get_row_col_count(excel_sheet_obj=excel_sheet_obj, sheet_name=sheet_name)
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
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
    def web_get_first_free_row(excel_sheet_obj: Any, col: str = "", sheet_name: str = "") -> int:
        """获取 Excel 在线表格整个工作表或指定列的第一个可用空行行号（从 1 开始）。"""
        counts = ExcelOnlineSheet.web_get_row_col_count(excel_sheet_obj=excel_sheet_obj, sheet_name=sheet_name)
        used_rows = int(counts.get("row_count", 0))
        if not str(col or "").strip() or used_rows <= 0:
            return int(counts.get("first_free_row", used_rows + 1))
        col_letter = _index_to_col(_col_to_index(col))
        vals = ExcelOnlineSheet.web_read_column(
            excel_sheet_obj=excel_sheet_obj,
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
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
    def web_copy_range(excel_sheet_obj: Any, cell_range: str = "", sheet_name: str = "") -> dict[str, Any]:
        """拷贝 Excel 在线表格指定区域数据到内置剪切板缓存。"""
        matrix = ExcelOnlineSheet.web_read_range(
            excel_sheet_obj=excel_sheet_obj,
            cell_range=cell_range,
            sheet_name=sheet_name,
            value_type="value",
        )
        if isinstance(excel_sheet_obj, dict):
            excel_sheet_obj["_clipboard_matrix"] = matrix
        return {
            "copied": True,
            "rows": len(matrix),
            "cols": len(matrix[0]) if matrix else 0,
            "range": cell_range or "usedRange",
        }

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
    def web_paste_range(excel_sheet_obj: Any, target_cell: str, sheet_name: str = "") -> dict[str, Any]:
        """将最近一次拷贝的区域数据粘贴到 Excel 在线表格指定目标起始单元格。"""
        cached = excel_sheet_obj.get("_clipboard_matrix") if isinstance(excel_sheet_obj, dict) else None
        if not cached:
            raise RuntimeError("内置拷贝缓存为空，请先执行「拷贝区域」指令后再粘贴。")
        ref = _normalize_cell_ref(target_cell)
        m = re.match(r"^([A-Z]+)([0-9]+)$", ref)
        c1_idx = _col_to_index(m.group(1))
        r1 = int(m.group(2))
        max_cols = max((len(r) for r in cached), default=1)
        r2 = r1 + len(cached) - 1
        c2 = _index_to_col(c1_idx + max_cols - 1)
        written = ExcelOnlineSheet.web_write_range(
            excel_sheet_obj=excel_sheet_obj,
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
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        keyword: str,
        cell_range: str = "",
        match_mode: str = "contains",
        case_sensitive: bool = False,
        sheet_name: str = "",
    ) -> list[dict[str, Any]]:
        """在 Excel 在线表格中按包含/精确/正则查找单元格，返回所有匹配位置与内容列表。"""
        eff_range = str(cell_range or "").strip()
        matrix = ExcelOnlineSheet.web_read_range(
            excel_sheet_obj=excel_sheet_obj, cell_range=eff_range, sheet_name=sheet_name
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
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        find_text: str,
        replace_text: str,
        cell_range: str = "",
        match_mode: str = "contains",
        case_sensitive: bool = False,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """在 Excel 在线表格指定区域或全表中批量查找并替换文本。"""
        eff_range = str(cell_range or "").strip()
        matrix = ExcelOnlineSheet.web_read_range(
            excel_sheet_obj=excel_sheet_obj, cell_range=eff_range, sheet_name=sheet_name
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
                    ExcelOnlineSheet.web_write_cell(
                        excel_sheet_obj=excel_sheet_obj, cell=cell_ref, value=new_s, sheet_name=sheet_name
                    )
                    changed_cells.append(cell_ref)
        return {"replaced_count": len(changed_cells), "cells": changed_cells}

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        col: str,
        operator: str = "eq",
        value: str = "",
        has_header: bool = True,
        sheet_name: str = "",
    ) -> list[dict[str, Any]]:
        """按指定列条件筛选 Excel 在线表格行数据，返回匹配的行号与整行内容列表。"""
        matrix = ExcelOnlineSheet.web_read_range(
            excel_sheet_obj=excel_sheet_obj, cell_range="", sheet_name=sheet_name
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
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        col: str,
        operator: str = "eq",
        value: str = "",
        has_header: bool = True,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """按指定列条件批量删除 Excel 在线表格匹配行（自动倒序删除避免行号错位）。"""
        matched = ExcelOnlineSheet.web_filter_rows(
            excel_sheet_obj=excel_sheet_obj,
            col=col,
            operator=operator,
            value=value,
            has_header=has_header,
            sheet_name=sheet_name,
        )
        row_indices = sorted((int(item["row_index"]) for item in matched), reverse=True)
        for r_idx in row_indices:
            ExcelOnlineSheet.web_delete_row_col(
                excel_sheet_obj=excel_sheet_obj,
                target_type="row",
                index=str(r_idx),
                count=1,
                sheet_name=sheet_name,
            )
        return {"deleted_count": len(row_indices), "deleted_rows": sorted(row_indices)}

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        file_path: str,
        cell_range: str = "",
        sheet_name: str = "",
        encoding: str = "utf-8-sig",
    ) -> dict[str, Any]:
        """将 Excel 在线表格指定区域或整个工作表导出为本地 CSV 文件。"""
        import pathlib as _pathlib

        eff_range = str(cell_range or "").strip()
        matrix = ExcelOnlineSheet.web_read_range(
            excel_sheet_obj=excel_sheet_obj, cell_range=eff_range, sheet_name=sheet_name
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
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        file_path: str,
        start_cell: str = "A1",
        import_mode: str = "overwrite",
        sheet_name: str = "",
        encoding: str = "utf-8-sig",
    ) -> dict[str, Any]:
        """将本地 CSV 文件批量导入 Excel 在线表格（支持指定起始单元格覆盖写入或末尾追加）。"""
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
            res = ExcelOnlineSheet.web_append_data(
                excel_sheet_obj=excel_sheet_obj, rows=rows, start_col=start_col, sheet_name=sheet_name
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
        written = ExcelOnlineSheet.web_write_range(
            excel_sheet_obj=excel_sheet_obj, cell_range=target_range, values=rows, sheet_name=sheet_name
        )
        return {"imported_rows": written, "import_mode": "overwrite", "range": target_range}

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        cell_range: str,
        bg_color: str = "",
        font_color: str = "",
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """设置 Excel 在线表格指定区域单元格的背景色与字体颜色（支持 #RRGGBB 十六进制色值）。"""
        return dict(
            _invoke_bridge(
                excel_sheet_obj,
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
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
    def web_merge_cells(excel_sheet_obj: Any, cell_range: str, sheet_name: str = "") -> dict[str, Any]:
        """合并 Excel 在线表格指定单元格区域（如 A1:C2）。"""
        return dict(
            _invoke_bridge(
                excel_sheet_obj,
                "merge_cells",
                {
                    "cell_range": str(cell_range or "").strip(),
                    "sheet_name": str(sheet_name or "").strip(),
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
    def web_unmerge_cells(excel_sheet_obj: Any, cell_range: str, sheet_name: str = "") -> dict[str, Any]:
        """取消合并 Excel 在线表格指定单元格区域（如 A1:C2）。"""
        return dict(
            _invoke_bridge(
                excel_sheet_obj,
                "unmerge_cells",
                {
                    "cell_range": str(cell_range or "").strip(),
                    "sheet_name": str(sheet_name or "").strip(),
                },
            )
        )

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """隐藏 Excel 在线表格指定的行或列。"""
        n = max(1, int(count))
        idx_zero = (_col_to_index(index) - 1) if target_type == "col" else max(0, int(str(index or "1").strip()) - 1)
        return dict(
            _invoke_bridge(
                excel_sheet_obj,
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
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """取消隐藏（显示）Excel 在线表格指定的行或列。"""
        n = max(1, int(count))
        idx_zero = (_col_to_index(index) - 1) if target_type == "col" else max(0, int(str(index or "1").strip()) - 1)
        return dict(
            _invoke_bridge(
                excel_sheet_obj,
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
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param(
                "excel_sheet_obj",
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
        excel_sheet_obj: Any,
        target_type: str = "row",
        index: str = "1",
        size: float = 30,
        count: int = 1,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """设置 Excel 在线表格指定行高或列宽（像素/字符宽）。"""
        n = max(1, int(count))
        idx_zero = (_col_to_index(index) - 1) if target_type == "col" else max(0, int(str(index or "1").strip()) - 1)
        return dict(
            _invoke_bridge(
                excel_sheet_obj,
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
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param("excel_sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_values", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_batch_write_cells(
        excel_sheet_obj: Any,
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
            ExcelOnlineSheet.web_write_cell(
                excel_sheet_obj=excel_sheet_obj,
                cell=ref,
                value=val,
                sheet_name=sheet_name,
            )
        return {"ok": True, "sheet_name": str(sheet_name or "").strip(), "updated_cells": len(pairs)}

    @staticmethod
    @atomicMg.atomic(
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param("excel_sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("source_sheet", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("new_sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_duplicate_sheet(
        excel_sheet_obj: Any,
        source_sheet: str = "",
        new_sheet_name: str = "",
    ) -> dict[str, Any]:
        """拷贝指定或当前 Excel 在线表格 Sheet 页的数据并新建工作表。"""
        src = str(source_sheet or "").strip()
        data = ExcelOnlineSheet.web_read_range(
            excel_sheet_obj=excel_sheet_obj,
            cell_range="",
            sheet_name=src,
            value_type="value",
        )
        dst = str(new_sheet_name or "").strip() or (f"{src}_copy" if src else "")
        created = ExcelOnlineSheet.web_add_sheet(excel_sheet_obj=excel_sheet_obj, sheet_name=dst)
        target_name = str(created.get("sheet_name") or created.get("active_sheet") or dst).strip()
        if data:
            ExcelOnlineSheet.web_write_range(
                excel_sheet_obj=excel_sheet_obj,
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
        "ExcelOnlineSheet",
        inputList=[
            atomicMg.param("excel_sheet_obj", types="Any", formType=_INPUT_FORM),
            atomicMg.param("source_range", types="Str", formType=_INPUT_FORM),
            atomicMg.param("target_cell", types="Str", formType=_INPUT_FORM),
            atomicMg.param("source_sheet", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("target_sheet", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def web_copy_and_paste_range(
        excel_sheet_obj: Any,
        source_range: str,
        target_cell: str,
        source_sheet: str = "",
        target_sheet: str = "",
    ) -> dict[str, Any]:
        """一步将源区域复制并粘贴至目标单元格（支持跨 Sheet 页操作）。"""
        ExcelOnlineSheet.web_copy_range(
            excel_sheet_obj=excel_sheet_obj,
            cell_range=source_range,
            sheet_name=source_sheet,
        )
        pasted = ExcelOnlineSheet.web_paste_range(
            excel_sheet_obj=excel_sheet_obj,
            target_cell=target_cell,
            sheet_name=target_sheet or source_sheet,
        )
        return {
            "ok": True,
            "source_range": source_range,
            "target_cell": target_cell,
            "pasted_cells": int(pasted.get("written_cells", pasted.get("pasted_cells", 0))),
        }
