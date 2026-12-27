"""Unit tests for PrinterExt (8 printer extension instructions)."""

from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any

for _mod_name in ("keyring", "loguru", "dateutil", "dateutil.parser"):
    if _mod_name not in sys.modules:
        try:
            __import__(_mod_name)
        except ModuleNotFoundError:
            _stub = types.ModuleType(_mod_name)
            if _mod_name == "loguru":
                _stub.logger = types.SimpleNamespace(
                    info=lambda *a, **k: None,
                    warning=lambda *a, **k: None,
                    error=lambda *a, **k: None,
                    debug=lambda *a, **k: None,
                )
            sys.modules[_mod_name] = _stub

REPO_ROOT = Path(__file__).resolve().parents[4]
for _rel in (
    "engine/shared/astronverse-baseline/src",
    "engine/shared/astronverse-actionlib/src",
    "engine/components/astronverse-system/src",
):
    _p = str(REPO_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from astronverse.system.printer_ext import PrinterExt  # noqa: E402


class _FakeWin32Print:
    PRINTER_ENUM_LOCAL = 2
    PRINTER_ENUM_CONNECTIONS = 4
    PRINTER_CONTROL_PURGE = 3
    JOB_CONTROL_CANCEL = 5

    def __init__(self) -> None:
        self.default_printer = "HP_LaserJet"
        self.jobs: list[dict[str, Any]] = [
            {
                "JobId": 101,
                "pPrinterName": "HP_LaserJet",
                "pDocument": "report.pdf",
                "pUserName": "alice",
                "Status": 0,
                "PagesPrinted": 1,
                "TotalPages": 5,
                "Submitted": "2026-12-26 10:00:00",
            }
        ]
        self.purged = False
        self.cancelled_job_ids: list[int] = []

    def GetDefaultPrinter(self) -> str:
        return self.default_printer

    def SetDefaultPrinter(self, name: str) -> None:
        self.default_printer = name

    def EnumPrinters(self, flags: int, name: Any = None, level: int = 1) -> list[Any]:
        if level == 2:
            return [
                {
                    "pPrinterName": "HP_LaserJet",
                    "pPortName": "USB001",
                    "pDriverName": "HP Universal",
                    "Status": 0,
                    "cJobs": len(self.jobs),
                },
                {
                    "pPrinterName": "Microsoft Print to PDF",
                    "pPortName": "PORTPROMPT:",
                    "pDriverName": "Microsoft Print To PDF",
                    "Status": 0x00000001,
                    "cJobs": 0,
                },
            ]
        return [(0, "", "HP_LaserJet", ""), (0, "", "Microsoft Print to PDF", "")]

    def OpenPrinter(self, name: str, defaults: Any = None) -> str:
        return name

    def ClosePrinter(self, handle: Any) -> None:
        return None

    def GetPrinter(self, handle: Any, level: int) -> dict[str, Any]:
        return {
            "pPrinterName": handle,
            "Status": 0 if handle == "HP_LaserJet" else 0x00000080,
            "cJobs": len(self.jobs),
            "pPortName": "USB001",
            "pDriverName": "HP Universal",
        }

    def EnumJobs(self, handle: Any, first: int, count: int, level: int) -> list[dict[str, Any]]:
        return list(self.jobs)

    def SetPrinter(self, handle: Any, level: int, data: Any, command: int) -> None:
        if command == self.PRINTER_CONTROL_PURGE:
            self.purged = True
            self.jobs.clear()

    def SetJob(self, handle: Any, job_id: int, level: int, data: Any, command: int) -> None:
        if command == self.JOB_CONTROL_CANCEL:
            self.cancelled_job_ids.append(job_id)
            self.jobs = [j for j in self.jobs if j["JobId"] != job_id]


class TestPrinterExt(unittest.TestCase):
    def test_win32_backend_full_lifecycle(self) -> None:
        wp = _FakeWin32Print()
        self.assertEqual(PrinterExt.get_default_printer(_win32print=wp), "HP_LaserJet")
        self.assertEqual(
            PrinterExt.list_printers(_win32print=wp),
            ["HP_LaserJet", "Microsoft Print to PDF"],
        )
        details = PrinterExt.list_printers(include_details=True, _win32print=wp)
        self.assertEqual(details[1]["status"], "paused")

        st = PrinterExt.get_printer_status(printer_name="HP_LaserJet", _win32print=wp)
        self.assertTrue(st["ok"])
        self.assertTrue(st["is_ready"])
        self.assertEqual(st["jobs_count"], 1)

        q = PrinterExt.get_printer_queue(printer_name="HP_LaserJet", _win32print=wp)
        self.assertEqual(len(q), 1)
        self.assertEqual(q[0]["document"], "report.pdf")

        clr = PrinterExt.clear_printer_queue(printer_name="HP_LaserJet", _win32print=wp)
        self.assertTrue(clr["ok"])
        self.assertEqual(clr["cleared_jobs"], 1)
        self.assertTrue(wp.purged)

        res_set = PrinterExt.set_default_printer(printer_name="Microsoft Print to PDF", _win32print=wp)
        self.assertTrue(res_set["ok"])
        self.assertEqual(wp.default_printer, "Microsoft Print to PDF")

    def test_cups_backend_queries_and_clear(self) -> None:
        calls: list[list[str]] = []

        def fake_run(cmd: list[str]) -> tuple[int, str, str]:
            calls.append(cmd)
            if cmd == ["lpstat", "-d"]:
                return 0, "system default destination: Office_Printer\n", ""
            if cmd == ["lpstat", "-p"]:
                return (
                    0,
                    "printer Office_Printer is idle. enabled since Mon\nprinter Old_Printer disabled since Tue\n",
                    "",
                )
            if cmd == ["lpstat", "-p", "Office_Printer"]:
                return 0, "printer Office_Printer is idle. enabled since Mon\n", ""
            if cmd == ["lpstat", "-o", "Office_Printer"]:
                return 0, "Office_Printer-42 luxi 10240 Sat 26 Dec 2026\n", ""
            if cmd == ["lpoptions", "-d", "Old_Printer"]:
                return 0, "", ""
            if cmd == ["cancel", "-a", "Office_Printer"]:
                return 0, "", ""
            return 1, "", "unexpected"

        self.assertEqual(PrinterExt.get_default_printer(_run_cmd=fake_run), "Office_Printer")
        self.assertEqual(PrinterExt.list_printers(_run_cmd=fake_run), ["Office_Printer", "Old_Printer"])
        st = PrinterExt.get_printer_status(_run_cmd=fake_run)
        self.assertEqual(st["status"], "ready")
        self.assertEqual(st["jobs_count"], 1)

        q = PrinterExt.get_printer_queue(_run_cmd=fake_run)
        self.assertEqual(q[0]["job_id"], "Office_Printer-42")
        self.assertEqual(q[0]["size"], 10240)

        clr = PrinterExt.clear_printer_queue(_run_cmd=fake_run)
        self.assertTrue(clr["ok"])
        self.assertEqual(clr["cleared_jobs"], 1)

        set_res = PrinterExt.set_default_printer(printer_name="Old_Printer", _run_cmd=fake_run)
        self.assertTrue(set_res["ok"])

    def test_print_image_and_document_cups_commands(self) -> None:
        issued: list[list[str]] = []

        def fake_run(cmd: list[str]) -> tuple[int, str, str]:
            issued.append(cmd)
            if cmd == ["lpstat", "-d"]:
                return 0, "system default destination: Office_Printer\n", ""
            if cmd[0] == "lp":
                return 0, "request id is Office_Printer-77 (1 file(s))\n", ""
            return 0, "", ""

        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "photo.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\n")
            res_img = PrinterExt.print_image(
                image_path=str(img),
                copies=2,
                orientation="landscape",
                paper_size="A4",
                fit_to_page=True,
                _run_cmd=fake_run,
            )
            self.assertTrue(res_img["ok"])
            self.assertEqual(res_img["job_id"], "Office_Printer-77")
            self.assertIn("landscape", issued[-1])
            self.assertIn("fit-to-page", issued[-1])

            pdf = Path(tmp) / "contract.pdf"
            pdf.write_bytes(b"%PDF-1.4\n")
            res_doc = PrinterExt.print_document(
                file_path=str(pdf),
                printer_name="Office_Printer",
                copies=3,
                pages="1-3",
                duplex="long_edge",
                _run_cmd=fake_run,
            )
            self.assertTrue(res_doc["ok"])
            self.assertEqual(res_doc["file_type"], "pdf")
            self.assertIn("-P", issued[-1])
            self.assertIn("1-3", issued[-1])
            self.assertIn("sides=two-sided-long-edge", issued[-1])

            bad = Path(tmp) / "file.bin"
            bad.write_bytes(b"123")
            with self.assertRaises(ValueError):
                PrinterExt.print_document(file_path=str(bad), _run_cmd=fake_run)


if __name__ == "__main__":
    unittest.main()
