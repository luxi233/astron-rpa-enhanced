"""Canvas-based spreadsheet/table automation atomics (CanvasTableExt).

Supports SpreadJS, Handsontable, and generic HTML5 <canvas> grid bridges via
browser JS execution or an injectable table driver for offline testing.
"""

from __future__ import annotations

import json
from typing import Any

from astronverse.actionlib.atomic import atomicMg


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
        """Read 2D table data from an initialized Canvas table."""
        if hasattr(web_page, "get_canvas_table_data"):
            raw = web_page.get_canvas_table_data(anchor=anchor, sheet_index=int(sheet_index))
        else:
            js = (
                "if(window.GC&&GC.Spread&&GC.Spread.Sheets){"
                f"var wb=GC.Spread.Sheets.findControl(document.querySelector({json.dumps(anchor)}));"
                f"var sh=wb&&wb.getSheet({int(sheet_index)});"
                "return sh?sh.getArray(0,0,sh.getRowCount(),sh.getColumnCount()):[];"
                "} return [];"
            )
            raw = _run_js(web_page, js) or []
        return [["" if c is None else str(c) for c in row] for row in raw]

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
