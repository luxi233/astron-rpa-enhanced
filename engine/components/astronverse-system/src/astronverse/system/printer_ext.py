"""打印机扩展指令模块（PrinterExt）。

覆盖影刀 RPA「打印机扩展」全部 8 条指令：
- clear_printer_queue: 清空打印机队列
- set_default_printer: 设置默认打印机
- print_image: 打印图片
- print_document: 打印PDF/EXCEL/WORD/TXT
- get_printer_status: 获取打印机状态
- list_printers: 获取所有打印机列表
- get_printer_queue: 获取打印机工作队列
- get_default_printer: 获取默认打印机

支持 Windows（win32print / win32api / PowerShell）与 macOS/Linux（CUPS: lpstat / lpoptions / lp / cancel）。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from astronverse.actionlib.atomic import atomicMg

_IMAGE_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".bmp",
    ".gif",
    ".tif",
    ".tiff",
    ".webp",
    ".ico",
}

_DOCUMENT_TYPE_MAP = {
    ".pdf": "pdf",
    ".xls": "excel",
    ".xlsx": "excel",
    ".xlsm": "excel",
    ".et": "excel",
    ".doc": "word",
    ".docx": "word",
    ".wps": "word",
    ".rtf": "word",
    ".txt": "txt",
    ".csv": "txt",
    ".log": "txt",
}

_WIN32_PRINTER_STATUS_FLAGS: list[tuple[int, str, str]] = [
    (0x00000001, "paused", "已暂停"),
    (0x00000002, "error", "错误"),
    (0x00000004, "pending_deletion", "等待删除"),
    (0x00000008, "paper_jam", "卡纸"),
    (0x00000010, "paper_out", "缺纸"),
    (0x00000020, "manual_feed", "手动进纸"),
    (0x00000040, "paper_problem", "纸张故障"),
    (0x00000080, "offline", "脱机"),
    (0x00000400, "printing", "正在打印"),
    (0x00000800, "output_bin_full", "出纸槽满"),
    (0x00001000, "not_available", "不可用"),
    (0x00002000, "waiting", "等待中"),
    (0x00004000, "processing", "处理中"),
    (0x00010000, "warming_up", "预热中"),
    (0x00020000, "toner_low", "墨粉不足"),
    (0x00040000, "no_toner", "无墨粉"),
    (0x00400000, "door_open", "机盖打开"),
]


def _default_run_cmd(cmd: list[str], timeout: int = 30) -> tuple[int, str, str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def _import_win32print() -> Any | None:
    if sys.platform != "win32":
        return None
    try:
        import win32print  # type: ignore

        return win32print
    except ImportError:
        return None


def _decode_win32_status(status_code: int) -> tuple[str, str, bool]:
    if status_code == 0:
        return "ready", "就绪", True
    codes: list[str] = []
    labels: list[str] = []
    for bit, code, label in _WIN32_PRINTER_STATUS_FLAGS:
        if status_code & bit:
            codes.append(code)
            labels.append(label)
    if not codes:
        return f"unknown({status_code})", f"状态码 {status_code}", False
    is_ready = set(codes).issubset({"printing", "processing", "waiting", "warming_up"})
    return ",".join(codes), " / ".join(labels), is_ready


def _parse_lp_job_id(stdout: str) -> str:
    m = re.search(r"request id is\s+(\S+)", stdout, flags=re.IGNORECASE)
    return m.group(1) if m else ""


class PrinterExt:
    """打印机扩展原子能力集合（跨平台 Windows + CUPS）。"""

    @staticmethod
    @atomicMg.atomic(
        "PrinterExt",
        inputList=[],
        outputList=[atomicMg.param("default_printer", types="Str")],
    )
    def get_default_printer(
        _win32print: Any = None,
        _run_cmd: Callable[..., tuple[int, str, str]] | None = None,
    ) -> str:
        """获取系统当前默认打印机名称，未设置时返回空字符串。"""
        wp = _win32print if _win32print is not None else _import_win32print()
        if wp is not None:
            try:
                return str(wp.GetDefaultPrinter() or "")
            except Exception:
                return ""

        runner = _run_cmd or _default_run_cmd
        rc, out, _ = runner(["lpstat", "-d"])
        if rc != 0:
            return ""
        for line in out.splitlines():
            m = re.search(r":\s*(.+?)\s*$", line)
            if m and "no system default" not in line.lower():
                return m.group(1).strip()
        return ""

    @staticmethod
    @atomicMg.atomic(
        "PrinterExt",
        inputList=[],
        outputList=[atomicMg.param("printers", types="List")],
    )
    def list_printers(
        include_details: bool = False,
        _win32print: Any = None,
        _run_cmd: Callable[..., tuple[int, str, str]] | None = None,
    ) -> list[Any]:
        """获取系统已安装的所有打印机列表。"""
        wp = _win32print if _win32print is not None else _import_win32print()
        if wp is not None:
            flags = getattr(wp, "PRINTER_ENUM_LOCAL", 2) | getattr(wp, "PRINTER_ENUM_CONNECTIONS", 4)
            raw = wp.EnumPrinters(flags, None, 2) if include_details else wp.EnumPrinters(flags)
            if include_details:
                details: list[dict[str, Any]] = []
                for item in raw:
                    if isinstance(item, dict):
                        name = str(item.get("pPrinterName", ""))
                        if not name:
                            continue
                        code, label, ready = _decode_win32_status(int(item.get("Status", 0)))
                        details.append(
                            {
                                "name": name,
                                "port": str(item.get("pPortName", "")),
                                "driver": str(item.get("pDriverName", "")),
                                "status": code,
                                "status_text": label,
                                "is_ready": ready,
                                "jobs_count": int(item.get("cJobs", 0)),
                            }
                        )
                return details
            names: list[str] = []
            for entry in raw:
                name = str(entry["pPrinterName"]) if isinstance(entry, dict) else str(entry[2])
                if name:
                    names.append(name)
            return names

        runner = _run_cmd or _default_run_cmd
        rc, out, _ = runner(["lpstat", "-p"])
        if rc != 0:
            return []
        default_name = PrinterExt.get_default_printer(_win32print=None, _run_cmd=runner)
        results: list[Any] = []
        for line in out.splitlines():
            m = re.match(r"^printer\s+(\S+)\s+(.*)$", line.strip())
            if not m:
                continue
            pname = m.group(1)
            desc = m.group(2).strip()
            if include_details:
                lower = desc.lower()
                if "disabled" in lower:
                    st, txt, ready = "disabled", "已禁用", False
                elif "printing" in lower:
                    st, txt, ready = "printing", "正在打印", True
                else:
                    st, txt, ready = "ready", "就绪", True
                results.append(
                    {
                        "name": pname,
                        "is_default": pname == default_name,
                        "status": st,
                        "status_text": txt,
                        "is_ready": ready,
                        "raw": desc,
                    }
                )
            else:
                results.append(pname)
        return results

    @staticmethod
    @atomicMg.atomic(
        "PrinterExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def set_default_printer(
        printer_name: str,
        _win32print: Any = None,
        _run_cmd: Callable[..., tuple[int, str, str]] | None = None,
    ) -> dict[str, Any]:
        """设置系统默认打印机。"""
        target = str(printer_name or "").strip()
        if not target:
            raise ValueError("printer_name must not be empty")

        wp = _win32print if _win32print is not None else _import_win32print()
        if wp is not None:
            wp.SetDefaultPrinter(target)
            return {"ok": True, "printer_name": target, "backend": "win32print"}

        runner = _run_cmd or _default_run_cmd
        rc, out, err = runner(["lpoptions", "-d", target])
        if rc != 0:
            raise RuntimeError(f"Failed to set default printer '{target}': {(err or out).strip()}")
        return {"ok": True, "printer_name": target, "backend": "cups"}

    @staticmethod
    @atomicMg.atomic(
        "PrinterExt",
        inputList=[],
        outputList=[atomicMg.param("printer_status", types="Dict")],
    )
    def get_printer_status(
        printer_name: str = "",
        _win32print: Any = None,
        _run_cmd: Callable[..., tuple[int, str, str]] | None = None,
    ) -> dict[str, Any]:
        """获取指定打印机（留空则默认打印机）的当前状态与任务数。"""
        target = str(printer_name or "").strip()
        if not target:
            target = PrinterExt.get_default_printer(_win32print=_win32print, _run_cmd=_run_cmd)
        if not target:
            raise ValueError("No printer_name provided and no default printer configured")

        wp = _win32print if _win32print is not None else _import_win32print()
        if wp is not None:
            handle = wp.OpenPrinter(target)
            try:
                info = wp.GetPrinter(handle, 2)
                raw_code = int(info.get("Status", 0))
                status, status_text, is_ready = _decode_win32_status(raw_code)
                return {
                    "ok": True,
                    "printer_name": target,
                    "status_code": raw_code,
                    "status": status,
                    "status_text": status_text,
                    "is_ready": is_ready,
                    "jobs_count": int(info.get("cJobs", 0)),
                    "port": str(info.get("pPortName", "")),
                    "driver": str(info.get("pDriverName", "")),
                    "backend": "win32print",
                }
            finally:
                wp.ClosePrinter(handle)

        runner = _run_cmd or _default_run_cmd
        rc, out, err = runner(["lpstat", "-p", target])
        if rc != 0:
            raise RuntimeError(f"Failed to query printer status for '{target}': {(err or out).strip()}")
        first_line = (out.strip().splitlines() or [""])[0]
        lower = first_line.lower()
        if "disabled" in lower or "not accepting" in lower:
            status, status_text, is_ready, code = "disabled", "已禁用/脱机", False, 2
        elif "now printing" in lower or "printing" in lower:
            status, status_text, is_ready, code = "printing", "正在打印", True, 1
        elif "idle" in lower:
            status, status_text, is_ready, code = "ready", "就绪", True, 0
        else:
            status, status_text, is_ready, code = "unknown", first_line or "未知", False, -1

        queue_items = PrinterExt.get_printer_queue(printer_name=target, _win32print=None, _run_cmd=runner)
        return {
            "ok": True,
            "printer_name": target,
            "status_code": code,
            "status": status,
            "status_text": status_text,
            "is_ready": is_ready,
            "jobs_count": len(queue_items),
            "raw": first_line,
            "backend": "cups",
        }

    @staticmethod
    @atomicMg.atomic(
        "PrinterExt",
        inputList=[],
        outputList=[atomicMg.param("queue_jobs", types="List")],
    )
    def get_printer_queue(
        printer_name: str = "",
        _win32print: Any = None,
        _run_cmd: Callable[..., tuple[int, str, str]] | None = None,
    ) -> list[dict[str, Any]]:
        """获取指定打印机（留空则默认打印机）的工作队列任务列表。"""
        target = str(printer_name or "").strip()
        if not target:
            target = PrinterExt.get_default_printer(_win32print=_win32print, _run_cmd=_run_cmd)
        if not target:
            return []

        wp = _win32print if _win32print is not None else _import_win32print()
        if wp is not None:
            handle = wp.OpenPrinter(target)
            try:
                jobs = wp.EnumJobs(handle, 0, -1, 1)
                return [
                    {
                        "job_id": j.get("JobId"),
                        "printer_name": str(j.get("pPrinterName", target)),
                        "document": str(j.get("pDocument", "")),
                        "user": str(j.get("pUserName", "")),
                        "status": str(j.get("pStatus") or j.get("Status", "")),
                        "pages_printed": int(j.get("PagesPrinted", 0)),
                        "total_pages": int(j.get("TotalPages", 0)),
                        "submitted": str(j.get("Submitted", "")),
                    }
                    for j in (jobs or [])
                ]
            finally:
                wp.ClosePrinter(handle)

        runner = _run_cmd or _default_run_cmd
        rc, out, _ = runner(["lpstat", "-o", target])
        if rc != 0 or not out.strip():
            return []
        jobs_list: list[dict[str, Any]] = []
        for line in out.splitlines():
            parts = line.strip().split(None, 3)
            if len(parts) < 3:
                continue
            job_token, user, size_str = parts[0], parts[1], parts[2]
            submitted = parts[3] if len(parts) > 3 else ""
            jobs_list.append(
                {
                    "job_id": job_token,
                    "printer_name": target,
                    "user": user,
                    "size": int(size_str) if size_str.isdigit() else size_str,
                    "submitted": submitted,
                }
            )
        return jobs_list

    @staticmethod
    @atomicMg.atomic(
        "PrinterExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def clear_printer_queue(
        printer_name: str = "",
        job_id: int | str | None = None,
        _win32print: Any = None,
        _run_cmd: Callable[..., tuple[int, str, str]] | None = None,
    ) -> dict[str, Any]:
        """清空指定打印机（留空则默认打印机）的工作队列，或取消单个指定任务。"""
        target = str(printer_name or "").strip()
        if not target:
            target = PrinterExt.get_default_printer(_win32print=_win32print, _run_cmd=_run_cmd)
        if not target:
            raise ValueError("No printer_name provided and no default printer configured")

        wp = _win32print if _win32print is not None else _import_win32print()
        if wp is not None:
            access = {"DesiredAccess": getattr(wp, "PRINTER_ALL_ACCESS", 0xF000C)}
            try:
                handle = wp.OpenPrinter(target, access)
            except TypeError:
                handle = wp.OpenPrinter(target)
            try:
                before = len(wp.EnumJobs(handle, 0, -1, 1) or [])
                if job_id is not None and str(job_id).strip() != "":
                    cancel_cmd = getattr(wp, "JOB_CONTROL_CANCEL", 5)
                    wp.SetJob(handle, int(job_id), 0, None, cancel_cmd)
                    cleared = 1
                else:
                    purge_cmd = getattr(wp, "PRINTER_CONTROL_PURGE", 3)
                    wp.SetPrinter(handle, 0, None, purge_cmd)
                    cleared = before
                return {
                    "ok": True,
                    "printer_name": target,
                    "cleared_jobs": cleared,
                    "backend": "win32print",
                }
            finally:
                wp.ClosePrinter(handle)

        runner = _run_cmd or _default_run_cmd
        before_jobs = PrinterExt.get_printer_queue(printer_name=target, _win32print=None, _run_cmd=runner)
        if job_id is not None and str(job_id).strip() != "":
            cmd = ["cancel", str(job_id).strip()]
            cleared = 1
        else:
            cmd = ["cancel", "-a", target]
            cleared = len(before_jobs)
        rc, out, err = runner(cmd)
        if rc != 0:
            raise RuntimeError(f"Failed to clear print queue for '{target}': {(err or out).strip()}")
        return {
            "ok": True,
            "printer_name": target,
            "cleared_jobs": cleared,
            "backend": "cups",
        }

    @staticmethod
    @atomicMg.atomic(
        "PrinterExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def print_image(
        image_path: str,
        printer_name: str = "",
        copies: int = 1,
        orientation: str = "auto",
        paper_size: str = "A4",
        fit_to_page: bool = True,
        _run_cmd: Callable[..., tuple[int, str, str]] | None = None,
        _win32_print_fn: Callable[..., Any] | None = None,
    ) -> dict[str, Any]:
        """打印指定图片文件（支持份数、纸张尺寸、方向与自适应缩放）。"""
        img = Path(str(image_path or "")).expanduser().resolve()
        if not img.is_file():
            raise FileNotFoundError(f"Image file not found: {img}")
        if img.suffix.lower() not in _IMAGE_EXTENSIONS:
            raise ValueError(f"Unsupported image format: {img.suffix}")
        num_copies = max(1, int(copies))
        orient = str(orientation or "auto").strip().lower()
        if orient not in {"auto", "portrait", "landscape"}:
            raise ValueError("orientation must be 'auto', 'portrait', or 'landscape'")

        target = str(printer_name or "").strip()
        if not target:
            target = PrinterExt.get_default_printer(_run_cmd=_run_cmd)

        if _win32_print_fn is not None:
            _win32_print_fn(
                file_path=str(img),
                printer_name=target,
                copies=num_copies,
                orientation=orient,
                paper_size=paper_size,
                fit_to_page=fit_to_page,
            )
            return {
                "ok": True,
                "file_path": str(img),
                "printer_name": target,
                "copies": num_copies,
                "orientation": orient,
                "paper_size": paper_size,
                "backend": "win32_custom",
            }

        if sys.platform == "win32" and _run_cmd is None:
            from astronverse.system.core.printer_core import PrinterCore

            prc = PrinterCore()
            win_orient = "horizontal" if orient == "landscape" else "vertical"
            prc.print_img(
                printer_name=target or PrinterExt.get_default_printer(),
                file_path=str(img),
                printer_type="custom" if (orient != "auto" or num_copies > 1) else "default",
                orientation_type=win_orient,
                paper_size=paper_size,
                print_num=num_copies,
            )
            return {
                "ok": True,
                "file_path": str(img),
                "printer_name": target,
                "copies": num_copies,
                "orientation": orient,
                "paper_size": paper_size,
                "backend": "win32_core",
            }

        runner = _run_cmd or _default_run_cmd
        cmd = ["lp"]
        if target:
            cmd.extend(["-d", target])
        cmd.extend(["-n", str(num_copies)])
        if paper_size:
            cmd.extend(["-o", f"media={paper_size}"])
        if fit_to_page:
            cmd.extend(["-o", "fit-to-page"])
        if orient == "landscape":
            cmd.extend(["-o", "landscape"])
        elif orient == "portrait":
            cmd.extend(["-o", "portrait"])
        cmd.append(str(img))

        rc, out, err = runner(cmd)
        if rc != 0:
            raise RuntimeError(f"Failed to print image '{img}': {(err or out).strip()}")
        return {
            "ok": True,
            "file_path": str(img),
            "printer_name": target,
            "copies": num_copies,
            "orientation": orient,
            "paper_size": paper_size,
            "job_id": _parse_lp_job_id(out),
            "backend": "cups",
        }

    @staticmethod
    @atomicMg.atomic(
        "PrinterExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def print_document(
        file_path: str,
        printer_name: str = "",
        copies: int = 1,
        pages: str = "",
        orientation: str = "portrait",
        paper_size: str = "A4",
        duplex: str = "none",
        _run_cmd: Callable[..., tuple[int, str, str]] | None = None,
        _win32_print_fn: Callable[..., Any] | None = None,
    ) -> dict[str, Any]:
        """打印 PDF / Excel / Word / TXT 文档。"""
        doc = Path(str(file_path or "")).expanduser().resolve()
        if not doc.is_file():
            raise FileNotFoundError(f"Document file not found: {doc}")
        doc_type = _DOCUMENT_TYPE_MAP.get(doc.suffix.lower())
        if not doc_type:
            raise ValueError(f"Unsupported document format: {doc.suffix}")
        num_copies = max(1, int(copies))
        orient = str(orientation or "portrait").strip().lower()
        if orient not in {"portrait", "landscape"}:
            raise ValueError("orientation must be 'portrait' or 'landscape'")
        dup = str(duplex or "none").strip().lower()
        if dup not in {"none", "long_edge", "short_edge"}:
            raise ValueError("duplex must be 'none', 'long_edge', or 'short_edge'")

        target = str(printer_name or "").strip()
        if not target:
            target = PrinterExt.get_default_printer(_run_cmd=_run_cmd)

        if _win32_print_fn is not None:
            _win32_print_fn(
                file_path=str(doc),
                file_type=doc_type,
                printer_name=target,
                copies=num_copies,
                pages=pages,
                orientation=orient,
                paper_size=paper_size,
                duplex=dup,
            )
            return {
                "ok": True,
                "file_path": str(doc),
                "file_type": doc_type,
                "printer_name": target,
                "copies": num_copies,
                "pages": pages,
                "backend": "win32_custom",
            }

        if sys.platform == "win32" and _run_cmd is None:
            from astronverse.system.core.printer_core import PrinterCore

            resolved_printer = target or PrinterExt.get_default_printer()
            if doc_type == "txt":
                import win32api  # type: ignore

                for _ in range(num_copies):
                    win32api.ShellExecute(0, "printto", str(doc), f'"{resolved_printer}"', ".", 0)
            else:
                prc = PrinterCore()
                p_type = "custom" if (pages or num_copies > 1 or orient == "landscape") else "default"
                win_orient = "horizontal" if orient == "landscape" else "vertical"
                fn_map = {
                    "pdf": prc.print_pdf,
                    "word": prc.print_word,
                    "excel": prc.print_excel,
                }
                fn_map[doc_type](
                    printer_name=resolved_printer,
                    file_path=str(doc),
                    printer_type=p_type,
                    paper_size=paper_size,
                    print_num=num_copies,
                    orientation_type=win_orient,
                    pages=pages or None,
                    scale=100,
                )
            return {
                "ok": True,
                "file_path": str(doc),
                "file_type": doc_type,
                "printer_name": resolved_printer,
                "copies": num_copies,
                "pages": pages,
                "backend": "win32_core",
            }

        runner = _run_cmd or _default_run_cmd
        printable_path = doc
        temp_dir_obj: tempfile.TemporaryDirectory[str] | None = None
        try:
            if doc_type in {"word", "excel"}:
                soffice = shutil.which("soffice") or shutil.which("libreoffice")
                if soffice:
                    temp_dir_obj = tempfile.TemporaryDirectory()
                    conv_rc, conv_out, conv_err = runner(
                        [soffice, "--headless", "--convert-to", "pdf", "--outdir", temp_dir_obj.name, str(doc)]
                    )
                    if conv_rc != 0:
                        raise RuntimeError(f"Failed to convert {doc.name} to PDF: {(conv_err or conv_out).strip()}")
                    pdf_candidate = Path(temp_dir_obj.name) / f"{doc.stem}.pdf"
                    if pdf_candidate.is_file():
                        printable_path = pdf_candidate

            cmd = ["lp"]
            if target:
                cmd.extend(["-d", target])
            cmd.extend(["-n", str(num_copies)])
            if pages:
                cmd.extend(["-P", str(pages).strip()])
            if paper_size:
                cmd.extend(["-o", f"media={paper_size}"])
            if orient == "landscape":
                cmd.extend(["-o", "landscape"])
            if dup == "long_edge":
                cmd.extend(["-o", "sides=two-sided-long-edge"])
            elif dup == "short_edge":
                cmd.extend(["-o", "sides=two-sided-short-edge"])
            cmd.append(str(printable_path))

            rc, out, err = runner(cmd)
            if rc != 0:
                raise RuntimeError(f"Failed to print document '{doc}': {(err or out).strip()}")
            return {
                "ok": True,
                "file_path": str(doc),
                "file_type": doc_type,
                "printer_name": target,
                "copies": num_copies,
                "pages": pages,
                "job_id": _parse_lp_job_id(out),
                "backend": "cups",
            }
        finally:
            if temp_dir_obj is not None:
                temp_dir_obj.cleanup()
