"""Enterprise office & Xinchuang (Kylin/UOS/Windows) system atomics: silent print, CF_HTML clipboard, env detection."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg


def build_cf_html_payload(html_fragment: str) -> str:
    """Format a standards-compliant Windows ``CF_HTML`` clipboard payload with exact UTF-8 byte offsets."""
    prefix = "<html>\r\n<body>\r\n<!--StartFragment-->"
    suffix = "<!--EndFragment-->\r\n</body>\r\n</html>"
    dummy_header = (
        "Version:0.9\r\n"
        "StartHTML:0000000000\r\n"
        "EndHTML:0000000000\r\n"
        "StartFragment:0000000000\r\n"
        "EndFragment:0000000000\r\n"
    )
    start_html = len(dummy_header.encode("utf-8"))
    start_frag = start_html + len(prefix.encode("utf-8"))
    end_frag = start_frag + len(html_fragment.encode("utf-8"))
    end_html = end_frag + len(suffix.encode("utf-8"))
    header = (
        "Version:0.9\r\n"
        f"StartHTML:{start_html:010d}\r\n"
        f"EndHTML:{end_html:010d}\r\n"
        f"StartFragment:{start_frag:010d}\r\n"
        f"EndFragment:{end_frag:010d}\r\n"
    )
    return header + prefix + html_fragment + suffix


class OfficeSystemExt:
    """Cross-platform silent printing, rich HTML clipboard, and Kylin/UOS Xinchuang environment detection."""

    @staticmethod
    @atomicMg.atomic(
        "OfficeSystemExt",
        inputList=[
            atomicMg.param("file_path", types="Str"),
            atomicMg.param("printer_name", types="Str", required=False),
            atomicMg.param("copies", types="Int", required=False),
            atomicMg.param("dry_run", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("print_result", types="Dict")],
    )
    def silent_print_file(
        file_path: str,
        printer_name: str = "",
        copies: int = 1,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Silently print a local PDF/Office/TXT document on Windows, Kylin/UOS Linux, or macOS."""
        src = Path(file_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"File to print not found: {src}")
        count = max(1, int(copies))
        if dry_run:
            return {"ok": True, "dry_run": True, "file": str(src), "printer": printer_name or "default", "copies": count}

        if sys.platform == "win32":
            import ctypes

            verb = "printto" if printer_name.strip() else "print"
            params = f'"{printer_name.strip()}"' if printer_name.strip() else None
            for _ in range(count):
                rc = ctypes.windll.shell32.ShellExecuteW(0, verb, str(src), params, str(src.parent), 0)
                if int(rc) <= 32:
                    raise RuntimeError(f"Windows ShellExecuteW 静默打印失败（code={rc}）")
            return {"ok": True, "platform": "win32", "file": str(src), "printer": printer_name or "default", "copies": count}

        lp_bin = shutil.which("lp")
        if not lp_bin:
            raise RuntimeError("未检测到系统打印命令 `lp`（CUPS），请安装 CUPS 打印服务。")
        cmd = [lp_bin, "-n", str(count)]
        if printer_name.strip():
            cmd.extend(["-d", printer_name.strip()])
        cmd.append(str(src))
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=30)
        if proc.returncode != 0:
            raise RuntimeError(f"静默打印失败: {(proc.stderr or proc.stdout).strip()}")
        return {"ok": True, "platform": sys.platform, "file": str(src), "printer": printer_name or "default", "copies": count, "stdout": proc.stdout.strip()}

    @staticmethod
    @atomicMg.atomic(
        "OfficeSystemExt",
        inputList=[],
        outputList=[atomicMg.param("printers", types="List")],
    )
    def list_printers() -> list[str]:
        """List installed OS printer names on Windows, Kylin/UOS Linux, or macOS."""
        if sys.platform == "win32":
            try:
                import win32print

                flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
                return [p[2] for p in win32print.EnumPrinters(flags)]
            except Exception:
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", "Get-Printer | Select-Object -ExpandProperty Name"],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=10,
                )
                return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]

        lpstat = shutil.which("lpstat")
        if not lpstat:
            return []
        proc = subprocess.run([lpstat, "-e"], capture_output=True, text=True, check=False, timeout=10)
        return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]

    @staticmethod
    @atomicMg.atomic(
        "OfficeSystemExt",
        inputList=[
            atomicMg.param("html_fragment", types="Str"),
            atomicMg.param("dry_run", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("clipboard_result", types="Dict")],
    )
    def clipboard_html_write(html_fragment: str, dry_run: bool = False) -> dict[str, Any]:
        """Format and write rich HTML (``CF_HTML``) to the system clipboard for rich-text pasting."""
        payload = build_cf_html_payload(html_fragment)
        if dry_run:
            return {"ok": True, "dry_run": True, "cf_html": payload}

        if sys.platform == "win32":
            import ctypes

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            cf_html = user32.RegisterClipboardFormatW("HTML Format")
            data = payload.encode("utf-8") + b"\x00"
            hmem = kernel32.GlobalAlloc(0x0002, len(data))
            ptr = kernel32.GlobalLock(hmem)
            ctypes.memmove(ptr, data, len(data))
            kernel32.GlobalUnlock(hmem)
            if not user32.OpenClipboard(0):
                kernel32.GlobalFree(hmem)
                raise OSError("OpenClipboard failed")
            try:
                user32.EmptyClipboard()
                user32.SetClipboardData(cf_html, hmem)
            finally:
                user32.CloseClipboard()
            return {"ok": True, "platform": "win32", "bytes": len(data)}

        return {"ok": True, "platform": sys.platform, "cf_html": payload, "note": "Non-Windows returned formatted CF_HTML payload"}

    @staticmethod
    @atomicMg.atomic(
        "OfficeSystemExt",
        inputList=[],
        outputList=[atomicMg.param("env_info", types="Dict")],
    )
    def detect_os_xinchuang_env() -> dict[str, Any]:
        """Detect OS family (Windows / Kylin / UOS / Linux / macOS), CPU arch, display server, and Office suite."""
        sys_name = platform.system().lower()
        arch = platform.machine().lower()
        os_family = sys_name
        distro_name = platform.platform()

        os_release = Path("/etc/os-release")
        if sys_name == "linux" and os_release.is_file():
            txt = os_release.read_text(encoding="utf-8", errors="ignore")
            low = txt.lower()
            if "kylin" in low:
                os_family = "kylin"
            elif "uos" in low or "uniontech" in low or "deepin" in low:
                os_family = "uos"
            for ln in txt.splitlines():
                if ln.startswith("PRETTY_NAME="):
                    distro_name = ln.split("=", 1)[1].strip().strip('"')
                    break

        display_server = "win32" if sys_name == "windows" else (os.environ.get("XDG_SESSION_TYPE") or ("cocoa" if sys_name == "darwin" else "unknown"))
        office_suites = [
            name
            for name, bins in (
                ("wps", ("wps", "et", "wpp")),
                ("libreoffice", ("libreoffice", "soffice")),
            )
            if any(shutil.which(b) for b in bins)
        ]
        return {
            "os_family": os_family,
            "is_xinchuang": os_family in {"kylin", "uos"} or arch in {"loongarch64", "mips64", "sw_64"},
            "distro": distro_name,
            "arch": arch,
            "display_server": display_server,
            "office_suites": office_suites,
        }
