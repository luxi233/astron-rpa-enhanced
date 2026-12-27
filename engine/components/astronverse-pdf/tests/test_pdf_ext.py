"""Unit tests for PdfExt (9 new PDF extension instructions)."""

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[4]
for extra in (
    ROOT / "engine/shared/astronverse-baseline/src",
    ROOT / "engine/shared/astronverse-actionlib/src",
    ROOT / "engine/components/astronverse-pdf/src",
):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

for mod_name in ("keyring", "loguru"):
    if mod_name not in sys.modules:
        stub = types.ModuleType(mod_name)
        if mod_name == "loguru":
            stub.logger = types.SimpleNamespace(
                info=lambda *a, **k: None,
                warning=lambda *a, **k: None,
                error=lambda *a, **k: None,
                debug=lambda *a, **k: None,
            )
        sys.modules[mod_name] = stub

from astronverse.pdf.pdf_ext import PdfExt  # noqa: E402


def _make_sample_pdf(path: str) -> None:
    """Create a valid 3-page PDF with Helvetica text arranged in columns."""
    stream_p1 = (
        "BT /F1 12 Tf "
        "50 750 Td (Name) Tj 120 0 Td (Score) Tj "
        "-120 -20 Td (Alice) Tj 120 0 Td (95) Tj "
        "-120 -20 Td (Bob) Tj 120 0 Td (88) Tj ET"
    ).encode("ascii")
    stream_p2 = b"BT /F1 12 Tf 50 750 Td (PageTwo) Tj ET"
    stream_p3 = b"BT /F1 12 Tf 50 750 Td (PageThree) Tj ET"

    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R 4 0 R 5 0 R] /Count 3 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 6 0 R >> >> /Contents 7 0 R >> endobj\n",
        b"4 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 6 0 R >> >> /Contents 8 0 R >> endobj\n",
        b"5 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 6 0 R >> >> /Contents 9 0 R >> endobj\n",
        b"6 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"7 0 obj << /Length {len(stream_p1)} >> stream\n".encode("ascii") + stream_p1 + b"\nendstream endobj\n",
        f"8 0 obj << /Length {len(stream_p2)} >> stream\n".encode("ascii") + stream_p2 + b"\nendstream endobj\n",
        f"9 0 obj << /Length {len(stream_p3)} >> stream\n".encode("ascii") + stream_p3 + b"\nendstream endobj\n",
    ]
    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    with open(path, "wb") as f:
        f.write(buf)


class TestPdfExt(unittest.TestCase):
    def test_all_9_pdf_ext_instructions(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "sample.pdf")
            _make_sample_pdf(src)

            # 1. extract_table_by_spacing
            spacing_tables = PdfExt.extract_table_by_spacing(pdf_path=src, pages=1)
            self.assertGreaterEqual(len(spacing_tables), 1)
            flat_cells = [c for row in spacing_tables[0]["rows"] for c in row]
            self.assertIn("Alice", flat_cells)

            # 2. encrypt_pdf
            enc_path = os.path.join(tmp, "enc.pdf")
            PdfExt.encrypt_pdf(pdf_path=src, output_path=enc_path, user_password="secret")
            enc_reader = PdfReader(enc_path)
            self.assertTrue(enc_reader.is_encrypted)
            self.assertGreater(enc_reader.decrypt("secret"), 0)

            # 3. get_pdf_tables (runs cleanly on line-less PDF returning list)
            tbls = PdfExt.get_pdf_tables(pdf_path=src, pages=1)
            self.assertIsInstance(tbls, list)

            # 4. extract_region_text
            region_txt = PdfExt.extract_region_text(pdf_path=src, x0=0, top=0, x1=300, bottom=120, page_num=1)
            self.assertIn("Name", region_txt)
            self.assertIn("Alice", region_txt)

            # 5. get_typed_regions
            regs = PdfExt.get_typed_regions(pdf_path=src, region_type="text", page_num=1)
            self.assertTrue(any(r["text"] == "Alice" for r in regs))

            # 6. rotate_pdf
            rot_path = os.path.join(tmp, "rot.pdf")
            PdfExt.rotate_pdf(pdf_path=src, output_path=rot_path, angle=90, pages="1")
            self.assertEqual(PdfReader(rot_path).pages[0].rotation, 90)
            self.assertEqual(PdfReader(rot_path).pages[1].rotation, 0)

            # 7. get_page_size
            sizes = PdfExt.get_page_size(pdf_path=src, pages=1)
            self.assertEqual(sizes[0]["width_pt"], 612.0)
            self.assertEqual(sizes[0]["height_pt"], 792.0)

            # 8. split_pdf
            split_files = PdfExt.split_pdf(pdf_path=src, output_dir=os.path.join(tmp, "parts"), pages_per_file=2)
            self.assertEqual(len(split_files), 2)
            self.assertEqual(len(PdfReader(split_files[0]).pages), 2)
            self.assertEqual(len(PdfReader(split_files[1]).pages), 1)

            # 9. delete_pdf_pages
            del_path = os.path.join(tmp, "deleted.pdf")
            PdfExt.delete_pdf_pages(pdf_path=src, output_path=del_path, pages_to_delete="2")
            self.assertEqual(len(PdfReader(del_path).pages), 2)


if __name__ == "__main__":
    unittest.main()
