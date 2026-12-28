"""Canvas-based spreadsheet/table automation atomics (CanvasTableExt).

Supports SpreadJS, Handsontable, and generic HTML5 <canvas> grid bridges via
browser JS execution or an injectable table driver for offline testing.
"""

from __future__ import annotations

import json
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg


def parse_tsv_table(tsv_text: str) -> list[list[str]]:
    """Parse clipboard TSV/CSV grid text copied from Canvas spreadsheets into a normalized 2D table."""
    raw = str(tsv_text or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if not raw.strip():
        return []
    rows = [line.split("\t") for line in raw.split("\n")]
    max_cols = max((len(r) for r in rows), default=0)
    return [r + [""] * (max_cols - len(r)) for r in rows]


def cluster_ocr_boxes_to_table(
    ocr_items: list[dict[str, Any]],
    row_tolerance_px: int = 16,
) -> list[list[str]]:
    """Reconstruct a 2D table matrix from OCR text boxes with [x, y, w, h] or center coords."""
    normalized: list[tuple[float, float, str]] = []
    for item in ocr_items or []:
        if not isinstance(item, dict):
            continue
        txt = str(item.get("text") or "").strip()
        if not txt:
            continue
        bbox = item.get("bbox") or item.get("box") or []
        if isinstance(bbox, (list, tuple)) and len(bbox) >= 4:
            if isinstance(bbox[0], (list, tuple)):
                xs = [float(pt[0]) for pt in bbox]
                ys = [float(pt[1]) for pt in bbox]
                x, y = min(xs), sum(ys) / len(ys)
            else:
                x = float(bbox[0])
                y = float(bbox[1]) + float(bbox[3]) / 2.0
        else:
            x = float(item.get("x", 0.0))
            y = float(item.get("y", 0.0))
        normalized.append((y, x, txt))
    if not normalized:
        return []
    normalized.sort(key=lambda t: (t[0], t[1]))
    tol = max(4, int(row_tolerance_px))
    grouped_rows: list[list[tuple[float, float, str]]] = []
    for entry in normalized:
        if not grouped_rows or abs(entry[0] - grouped_rows[-1][0][0]) > tol:
            grouped_rows.append([entry])
        else:
            grouped_rows[-1].append(entry)
    table: list[list[str]] = []
    for grp in grouped_rows:
        grp.sort(key=lambda t: t[1])
        table.append([t[2] for t in grp])
    max_cols = max((len(r) for r in table), default=0)
    return [r + [""] * (max_cols - len(r)) for r in table]


def _build_multi_engine_canvas_js(anchor: str, sheet_index: int) -> str:
    """Tier-1 JS probe supporting SpreadJS, Univer, Luckysheet/FortuneSheet, Handsontable, and ARIA grid overlays."""
    a_json = json.dumps(anchor)
    s_idx = int(sheet_index)
    return (
        f"var el=document.querySelector({a_json});"
        # 1. SpreadJS
        "if(window.GC&&GC.Spread&&GC.Spread.Sheets){"
        f"  var wb=el?GC.Spread.Sheets.findControl(el):null; var sh=wb&&wb.getSheet({s_idx});"
        "  if(sh) return {engine:'spreadjs', rows: sh.getArray(0,0,sh.getRowCount(),sh.getColumnCount())};"
        "}"
        # 2. Univer Spreadsheet API
        "if(window.univerAPI&&typeof window.univerAPI.getActiveWorkbook==='function'){"
        "  var uwb=window.univerAPI.getActiveWorkbook();"
        f"  var ush=uwb&&(uwb.getSheets?uwb.getSheets()[{s_idx}]:uwb.getActiveSheet());"
        "  if(ush&&ush.getDataRange){ return {engine:'univer', rows: ush.getDataRange().getValues()||[]}; }"
        "}"
        # 3. Luckysheet / FortuneSheet
        "if(window.luckysheet&&typeof window.luckysheet.getSheetData==='function'){"
        f"  var ldata=window.luckysheet.getSheetData({s_idx})||[];"
        "  var lrows=ldata.map(function(r){return (r||[]).map(function(c){return c&&(c.m!=null?c.m:(c.v!=null?c.v:''))||'';});});"
        "  if(lrows.length) return {engine:'luckysheet', rows: lrows};"
        "}"
        # 4. Handsontable
        "if(el&&el.__hotInstance&&typeof el.__hotInstance.getData==='function'){"
        "  return {engine:'handsontable', rows: el.__hotInstance.getData()||[]};"
        "}"
        # 5. ARIA / Virtual DOM grid fallback (AG-Grid / Feishu / DingTalk accessibility tree)
        "var grid=document.querySelector('[role=\"grid\"], [role=\"table\"]');"
        "if(grid){"
        "  var rEls=grid.querySelectorAll('[role=\"row\"]');"
        "  if(rEls.length){"
        "    var arows=[];"
        "    rEls.forEach(function(r){"
        "      var cs=Array.from(r.querySelectorAll('[role=\"gridcell\"],[role=\"columnheader\"],[role=\"cell\"]')).map(function(c){return (c.innerText||c.textContent||'').trim();});"
        "      if(cs.length) arows.push(cs);"
        "    });"
        "    if(arows.length) return {engine:'aria_grid', rows: arows};"
        "  }"
        "}"
        "return {engine:'none', rows: []};"
    )


def _run_js(web_page: Any, script: str, *args: Any) -> Any:
    if hasattr(web_page, "send_browser_extension") and hasattr(web_page, "browser_type"):
        btype = getattr(web_page.browser_type, "value", str(web_page.browser_type))
        wrapped = f"return (function() {{ {script} }})();"
        return web_page.send_browser_extension(
            browser_type=btype,
            key="runJS",
            data={"code": wrapped},
        )
    if hasattr(web_page, "execute_script"):
        return web_page.execute_script(script, *args)
    if hasattr(web_page, "eval_js"):
        return web_page.eval_js(script)
    if hasattr(web_page, "evaluate"):
        return web_page.evaluate(f"() => {{ {script} }}")
    raise TypeError("web_page must expose send_browser_extension(), execute_script(), eval_js(), or evaluate().")


class CanvasTableExt:
    """Initialize, read, batch-edit, and update cells in Canvas tables."""

    @staticmethod
    @atomicMg.atomic(
        "CanvasTableExt",
        inputList=[
            atomicMg.param("web_page", types="Any"),
            atomicMg.param("anchor", types="Str", required=False),
            atomicMg.param("canvas_index", types="Int", required=False),
        ],
        outputList=[atomicMg.param("table_handle", types="Dict")],
    )
    def init_table(
        web_page: Any,
        anchor: str = "canvas",
        canvas_index: int = 0,
    ) -> dict[str, Any]:
        """Initialize Canvas table automation hook on the target web page."""
        idx = int(canvas_index)
        if idx < 0:
            raise ValueError("canvas_index must be non-negative.")
        if hasattr(web_page, "init_canvas_table"):
            return dict(web_page.init_canvas_table(anchor=anchor, canvas_index=idx))
        js = (
            f"var els=document.querySelectorAll({json.dumps(anchor)});"
            f"var el=els[{idx}]||null;"
            "return {found: Boolean(el), width: el?el.width:0, height: el?el.height:0};"
        )
        info = _run_js(web_page, js) or {}
        return {
            "anchor": anchor,
            "canvas_index": idx,
            "initialized": bool(info.get("found", True)),
            "width": int(info.get("width", 0)),
            "height": int(info.get("height", 0)),
        }

    @staticmethod
    @atomicMg.atomic(
        "CanvasTableExt",
        inputList=[
            atomicMg.param("web_page", types="Any"),
            atomicMg.param("anchor", types="Str", required=False),
            atomicMg.param("sheet_index", types="Int", required=False),
        ],
        outputList=[atomicMg.param("rows", types="List")],
    )
    def get_table_data(
        web_page: Any,
        anchor: str = "canvas",
        sheet_index: int = 0,
    ) -> list[list[str]]:
        """Read 2D table data from a Canvas table using 3-tier extraction (JS engines -> CDP clipboard -> OCR)."""
        if hasattr(web_page, "get_canvas_table_data"):
            raw = web_page.get_canvas_table_data(anchor=anchor, sheet_index=int(sheet_index))
            return [["" if c is None else str(c) for c in row] for row in (raw or [])]
        res = CanvasTableExt.extract_canvas_table_universal(
            web_page=web_page,
            anchor=anchor,
            sheet_index=int(sheet_index),
        )
        return res["rows"]

    @staticmethod
    @atomicMg.atomic(
        "CanvasTableExt",
        inputList=[
            atomicMg.param("web_page", types="Any"),
            atomicMg.param("anchor", types="Str", required=False),
            atomicMg.param("sheet_index", types="Int", required=False),
            atomicMg.param("enable_clipboard_fallback", types="Bool", required=False),
            atomicMg.param("enable_ocr_fallback", types="Bool", required=False),
            atomicMg.param("row_tolerance_px", types="Int", required=False),
        ],
        outputList=[atomicMg.param("extraction_result", types="Dict")],
    )
    def extract_canvas_table_universal(
        web_page: Any,
        anchor: str = "canvas",
        sheet_index: int = 0,
        enable_clipboard_fallback: bool = True,
        enable_ocr_fallback: bool = True,
        row_tolerance_px: int = 16,
        _ocr_fn: Callable[[str], list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """3-tier Canvas table extraction:
        Tier 1: Multi-engine JS runtime bridge (SpreadJS, Univer, Luckysheet, Handsontable, ARIA grid).
        Tier 2: CDP selection + clipboard TSV extraction (Feishu/DingTalk/WPS/Tencent Canvas sheets).
        Tier 3: Canvas element screenshot + local OCR coordinate-based 2D row/column reconstruction.
        """
        page = web_page
        if isinstance(web_page, str):
            from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

            page = _DEFAULT_MANAGER.get(web_page).page

        # Tier 1: Multi-engine JS probe
        js = _build_multi_engine_canvas_js(anchor=anchor, sheet_index=int(sheet_index))
        raw = _run_js(page, js)
        if isinstance(raw, dict):
            rows = raw.get("rows") or []
            engine = str(raw.get("engine") or "none")
        elif isinstance(raw, list):
            rows = raw
            engine = "js_direct"
        else:
            rows = []
            engine = "none"

        if rows:
            norm = [["" if c is None else str(c) for c in row] for row in rows]
            return {"ok": True, "tier": "tier1_js_runtime", "engine": engine, "row_count": len(norm), "rows": norm}

        # Tier 2: CDP Ctrl/Meta+A + Ctrl/Meta+C clipboard TSV extraction
        if enable_clipboard_fallback and hasattr(page, "locator") and hasattr(page, "keyboard"):
            try:
                loc = page.locator(anchor).first
                bbox = loc.bounding_box()
                if bbox:
                    page.mouse.click(float(bbox["x"]) + float(bbox["width"]) / 2.0, float(bbox["y"]) + float(bbox["height"]) / 2.0)
                mod = "Meta" if sys.platform == "darwin" else "Control"
                page.keyboard.press(f"{mod}+a")
                page.keyboard.press(f"{mod}+c")
                tsv = _run_js(
                    page,
                    "return (navigator.clipboard && navigator.clipboard.readText) ? navigator.clipboard.readText().catch(function(){return '';}) : '';",
                )
                parsed = parse_tsv_table(str(tsv or ""))
                if parsed:
                    return {"ok": True, "tier": "tier2_clipboard_tsv", "engine": "cdp_clipboard", "row_count": len(parsed), "rows": parsed}
            except Exception:
                pass

        # Tier 3: Canvas screenshot + local OCR coordinate clustering
        if enable_ocr_fallback and hasattr(page, "locator"):
            tmp_png = Path(tempfile.gettempdir()) / f"astron_canvas_{abs(hash(anchor)) % 100000}.png"
            try:
                page.locator(anchor).first.screenshot(path=str(tmp_png))
                ocr_boxes: list[dict[str, Any]] = []
                if _ocr_fn is not None:
                    ocr_boxes = _ocr_fn(str(tmp_png)) or []
                else:
                    try:
                        from astronverse.vision.native_ocr_ext import NativeSystemOcrExt

                        res = NativeSystemOcrExt.recognize_image_native(image_path=str(tmp_png))
                        ocr_boxes = list(res.get("blocks") or res.get("lines") or [])
                    except Exception:
                        ocr_boxes = []
                table = cluster_ocr_boxes_to_table(ocr_boxes, row_tolerance_px=row_tolerance_px)
                if table:
                    return {"ok": True, "tier": "tier3_ocr_cluster", "engine": "local_ocr", "row_count": len(table), "rows": table}
            except Exception:
                pass
            finally:
                try:
                    tmp_png.unlink(missing_ok=True)
                except OSError:
                    pass

        return {"ok": False, "tier": "none", "engine": "none", "row_count": 0, "rows": []}

    @staticmethod
    @atomicMg.atomic(
        "CanvasTableExt",
        inputList=[
            atomicMg.param("web_page", types="Any"),
            atomicMg.param("rows", types="List"),
            atomicMg.param("anchor", types="Str", required=False),
            atomicMg.param("start_row", types="Int", required=False),
            atomicMg.param("start_col", types="Int", required=False),
            atomicMg.param("sheet_index", types="Int", required=False),
        ],
        outputList=[atomicMg.param("updated_cells", types="Int")],
    )
    def edit_table_data(
        web_page: Any,
        rows: list[list[Any]],
        anchor: str = "canvas",
        start_row: int = 0,
        start_col: int = 0,
        sheet_index: int = 0,
    ) -> int:
        """Batch-write a 2D list of rows into the Canvas table starting at (start_row, start_col)."""
        sr, sc = int(start_row), int(start_col)
        if sr < 0 or sc < 0:
            raise ValueError("start_row and start_col must be non-negative.")
        if hasattr(web_page, "edit_canvas_table_data"):
            return int(
                web_page.edit_canvas_table_data(
                    rows=rows, anchor=anchor, start_row=sr, start_col=sc, sheet_index=int(sheet_index)
                )
            )
        count = 0
        for r_off, row in enumerate(rows):
            for c_off, val in enumerate(row):
                CanvasTableExt.set_cell_value(
                    web_page=web_page,
                    row=sr + r_off,
                    col=sc + c_off,
                    value=val,
                    anchor=anchor,
                    sheet_index=sheet_index,
                )
                count += 1
        return count

    @staticmethod
    @atomicMg.atomic(
        "CanvasTableExt",
        inputList=[
            atomicMg.param("web_page", types="Any"),
            atomicMg.param("row", types="Int"),
            atomicMg.param("col", types="Int"),
            atomicMg.param("value", types="Any"),
            atomicMg.param("anchor", types="Str", required=False),
            atomicMg.param("sheet_index", types="Int", required=False),
        ],
        outputList=[atomicMg.param("updated", types="Bool")],
    )
    def set_cell_value(
        web_page: Any,
        row: int,
        col: int,
        value: Any,
        anchor: str = "canvas",
        sheet_index: int = 0,
    ) -> bool:
        """Set a single cell value at (row, col) in the Canvas table."""
        r, c = int(row), int(col)
        if r < 0 or c < 0:
            raise ValueError("row and col must be non-negative.")
        if hasattr(web_page, "set_canvas_cell_value"):
            return bool(
                web_page.set_canvas_cell_value(
                    row=r, col=c, value=value, anchor=anchor, sheet_index=int(sheet_index)
                )
            )
        js = (
            "if(window.GC&&GC.Spread&&GC.Spread.Sheets){"
            f"var wb=GC.Spread.Sheets.findControl(document.querySelector({json.dumps(anchor)}));"
            f"var sh=wb&&wb.getSheet({int(sheet_index)});"
            f"if(sh){{sh.setValue({r},{c},{json.dumps(value)});return true;}}"
            "} return false;"
        )
        return bool(_run_js(web_page, js))
