"""WPS 扩展指令模块（WpsExt）。

覆盖影刀 RPA「WPS 扩展」全部 2 条指令：
- embed_image_in_cell: 单元格嵌入图片
- execute_js_code: 执行 JS 代码
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any, Callable

from astronverse.actionlib.atomic import atomicMg
from astronverse.excel.excel_ops import (
    _get_com_wb,
    _get_com_ws,
    _index_to_col,
    _is_com_excel,
    _load_openpyxl,
    _parse_cell_ref,
)


class WpsExt:
    """WPS 表格扩展原子能力（单元格嵌入图片与执行 JS 宏代码）。"""

    @staticmethod
    @atomicMg.atomic("WpsExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def embed_image_in_cell(
        excel: Any,
        cell: str,
        image_path: str,
        sheet_name: str = "",
        fit_cell: bool = True,
        col_width: float | None = None,
        row_height: float | None = None,
        wps_dispimg_formula: bool = False,
        output_path: str = "",
    ) -> dict[str, Any]:
        """将本地图片嵌入到 WPS/Excel 指定单元格内（支持 COM 嵌入与 openpyxl 跨平台锚定）。"""
        img_file = Path(str(image_path or "")).expanduser().resolve()
        if not img_file.is_file():
            raise FileNotFoundError(f"Image file not found: {img_file}")
        row_idx, col_idx = _parse_cell_ref(cell)
        col_letter = _index_to_col(col_idx)
        norm_cell = f"{col_letter}{row_idx}"

        if _is_com_excel(excel):
            ws = _get_com_ws(_get_com_wb(excel), sheet_name)
            rng = ws.Range(norm_cell)
            if col_width is not None:
                rng.ColumnWidth = float(col_width)
            if row_height is not None:
                rng.RowHeight = float(row_height)
            shape = ws.Shapes.AddPicture(
                Filename=str(img_file),
                LinkToFile=False,
                SaveWithDocument=True,
                Left=rng.Left,
                Top=rng.Top,
                Width=rng.Width if fit_cell else -1,
                Height=rng.Height if fit_cell else -1,
            )
            try:
                shape.Placement = 1  # xlMoveAndSize
            except Exception:
                pass
            embedded_native = False
            if hasattr(shape, "ConvertToCellImage"):
                try:
                    shape.ConvertToCellImage()
                    embedded_native = True
                except Exception:
                    pass
            return {
                "ok": True,
                "mode": "com",
                "cell": norm_cell,
                "sheet_name": str(getattr(ws, "Name", sheet_name)),
                "image_path": str(img_file),
                "native_cell_image": embedded_native,
            }

        src_path = Path(str(excel)).expanduser().resolve()
        if not src_path.is_file():
            raise FileNotFoundError(f"Excel/WPS file not found: {src_path}")
        save_path = Path(output_path).expanduser().resolve() if str(output_path or "").strip() else src_path
        save_path.parent.mkdir(parents=True, exist_ok=True)

        openpyxl = _load_openpyxl()
        from openpyxl.drawing.image import Image as XLImage  # type: ignore

        wb = openpyxl.load_workbook(str(src_path))
        try:
            ws = wb[sheet_name] if sheet_name else wb.active
            if col_width is not None:
                ws.column_dimensions[col_letter].width = float(col_width)
            if row_height is not None:
                ws.row_dimensions[row_idx].height = float(row_height)

            xl_img = XLImage(str(img_file))
            if fit_cell:
                cw = float(ws.column_dimensions[col_letter].width or 14.0)
                rh = float(ws.row_dimensions[row_idx].height or 60.0)
                if ws.row_dimensions[row_idx].height is None:
                    ws.row_dimensions[row_idx].height = rh
                target_w_px = max(24, int(cw * 7.5))
                target_h_px = max(24, int(rh * 1.33))
                xl_img.width = target_w_px
                xl_img.height = target_h_px

            ws.add_image(xl_img, norm_cell)
            dispimg_id = ""
            if wps_dispimg_formula:
                dispimg_id = f"ID_{uuid.uuid4().hex.upper()}"
                ws[norm_cell] = f'=DISPIMG("{dispimg_id}",1)'

            wb.save(str(save_path))
            return {
                "ok": True,
                "mode": "openpyxl",
                "cell": norm_cell,
                "sheet_name": ws.title,
                "image_path": str(img_file),
                "output_path": str(save_path),
                "dispimg_id": dispimg_id,
            }
        finally:
            wb.close()

    @staticmethod
    @atomicMg.atomic("WpsExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def execute_js_code(
        js_code: str,
        excel: Any = "",
        macro_name: str = "",
        args: list[Any] | None = None,
        timeout: int = 30,
        _runner: Callable[..., Any] | None = None,
    ) -> dict[str, Any]:
        """在 WPS 表格环境中执行 JS 代码或调用 WPS JS 宏（支持 COM 宏调用与 Node.js 本地执行）。"""
        code = str(js_code or "").strip()
        m_name = str(macro_name or "").strip()
        if not code and not m_name:
            raise ValueError("Either js_code or macro_name must be provided")

        call_args = list(args or [])

        if _runner is not None:
            ret = _runner(js_code=code, excel=excel, macro_name=m_name, args=call_args)
            return {"ok": True, "mode": "custom", "result": ret, "stdout": "", "stderr": ""}

        if _is_com_excel(excel):
            wb = _get_com_wb(excel)
            app = getattr(wb, "Application", None)
            if app is None:
                raise RuntimeError("WPS/Excel COM Application handle not available")
            if m_name:
                ret = app.Run(m_name, *call_args)
                return {"ok": True, "mode": "wps_com_macro", "macro_name": m_name, "result": ret, "stdout": "", "stderr": ""}
            if hasattr(app, "ExecuteJs"):
                ret = app.ExecuteJs(code)
                return {"ok": True, "mode": "wps_com_js", "result": ret, "stdout": "", "stderr": ""}
            raise RuntimeError("WPS COM Application does not expose ExecuteJs; specify macro_name to invoke via Application.Run")

        node_bin = shutil.which("node")
        if not node_bin:
            raise RuntimeError("Node.js ('node') is required for cross-platform JS code execution")

        context_payload = {
            "excel_path": str(excel) if excel else "",
            "args": call_args,
        }
        wrapper = (
            "const __ctx = JSON.parse(process.env.ASTRON_WPS_CONTEXT || '{}');\n"
            "const args = __ctx.args || [];\n"
            "const excelPath = __ctx.excel_path || '';\n"
            "const __fn = async () => {\n"
            f"{code}\n"
            "};\n"
            "__fn().then((res) => {\n"
            "  if (res !== undefined) {\n"
            "    process.stdout.write('\\n__ASTRON_JS_RESULT__=' + JSON.stringify(res));\n"
            "  }\n"
            "}).catch((err) => {\n"
            "  process.stderr.write(String(err && err.stack ? err.stack : err));\n"
            "  process.exit(1);\n"
            "});\n"
        )
        env = dict(os.environ)
        env["ASTRON_WPS_CONTEXT"] = json.dumps(context_payload, ensure_ascii=False)
        proc = subprocess.run(
            [node_bin, "-e", wrapper],
            capture_output=True,
            text=True,
            timeout=max(1, int(timeout)),
            env=env,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"JS execution failed (exit={proc.returncode}): {(proc.stderr or proc.stdout).strip()}")

        raw_out = proc.stdout or ""
        marker = "__ASTRON_JS_RESULT__="
        parsed_result: Any = None
        clean_stdout = raw_out
        if marker in raw_out:
            clean_stdout, result_json = raw_out.rsplit(marker, 1)
            try:
                parsed_result = json.loads(result_json.strip())
            except Exception:
                parsed_result = result_json.strip()

        return {
            "ok": True,
            "mode": "node",
            "result": parsed_result,
            "stdout": clean_stdout.strip(),
            "stderr": (proc.stderr or "").strip(),
        }
