"""PDF 扩展指令集（补齐 9 条新增指令，配合已有 PDF.* 完整覆盖 14 条）.

Clean-room implementation in astronverse-pdf using pypdf & pdfplumber:
1. PdfExt.extract_table_by_spacing — 提取表格内容(基于文本间距)
2. PdfExt.encrypt_pdf              — 加密PDF
3. PdfExt.get_pdf_tables           — 获取PDF表格
4. PdfExt.extract_region_text      — 提取PDF指定区域文字
5. PdfExt.get_typed_regions        — 获取指定类型的区域
6. PdfExt.rotate_pdf               — 旋转PDF
7. PdfExt.get_page_size            — 获取页面的高和宽
8. PdfExt.split_pdf                — 分割 PDF
9. PdfExt.delete_pdf_pages         — 删除 PDF 页
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Sequence, Union

import pdfplumber
from pypdf import PdfReader, PdfWriter

from astronverse.actionlib.atomic import atomicMg


def _parse_page_indices(pages: Optional[Union[str, int, Sequence[int]]], total_pages: int) -> List[int]:
    """Convert 1-based page spec (None/'all', int, list[int], '1,3-5') to 0-based indices."""
    if pages is None or (isinstance(pages, str) and pages.strip().lower() in ("", "all")):
        return list(range(total_pages))
    if isinstance(pages, int):
        idx = pages - 1
        return [idx] if 0 <= idx < total_pages else []
    if isinstance(pages, (list, tuple, set)):
        out = []
        for p in pages:
            idx = int(p) - 1
            if 0 <= idx < total_pages:
                out.append(idx)
        return sorted(set(out))
    result: List[int] = []
    for part in str(pages).replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            start = max(1, int(a.strip()))
            end = min(total_pages, int(b.strip()))
            result.extend(range(start - 1, end))
        else:
            idx = int(part) - 1
            if 0 <= idx < total_pages:
                result.append(idx)
    return sorted(set(result))


def _ensure_parent(path: str) -> str:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    return path


class PdfExt:
    """PDF 扩展指令集（9 条新增指令）."""

    # 1. 提取表格内容(基于文本间距)
    @staticmethod
    @atomicMg.atomic("PdfExt", inputList=[], outputList=[atomicMg.param("tables", types="List")])
    def extract_table_by_spacing(
        pdf_path: str,
        pages: Optional[Union[str, int, Sequence[int]]] = None,
        password: Optional[str] = None,
        text_x_tolerance: float = 3.0,
        text_y_tolerance: float = 3.0,
    ) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        settings = {
            "vertical_strategy": "text",
            "horizontal_strategy": "text",
            "text_x_tolerance": float(text_x_tolerance),
            "text_y_tolerance": float(text_y_tolerance),
        }
        with pdfplumber.open(pdf_path, password=password or "") as pdf:
            idxs = _parse_page_indices(pages, len(pdf.pages))
            for idx in idxs:
                page = pdf.pages[idx]
                extracted = page.extract_tables(table_settings=settings) or []
                for t_idx, tbl in enumerate(extracted):
                    cleaned = [[(c or "").strip() for c in row] for row in tbl]
                    results.append({"page": idx + 1, "table_index": t_idx, "rows": cleaned})
        return results

    # 2. 加密PDF
    @staticmethod
    @atomicMg.atomic("PdfExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def encrypt_pdf(
        pdf_path: str,
        output_path: str,
        user_password: str,
        owner_password: Optional[str] = None,
        algorithm: str = "AES-256",
    ) -> str:
        if not user_password and not owner_password:
            raise ValueError("user_password or owner_password must be provided")
        reader = PdfReader(pdf_path)
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
        writer.encrypt(
            user_password=str(user_password or ""),
            owner_password=str(owner_password) if owner_password is not None else None,
            algorithm=str(algorithm or "AES-256"),
        )
        _ensure_parent(output_path)
        with open(output_path, "wb") as f:
            writer.write(f)
        return output_path

    # 3. 获取PDF表格
    @staticmethod
    @atomicMg.atomic("PdfExt", inputList=[], outputList=[atomicMg.param("tables", types="List")])
    def get_pdf_tables(
        pdf_path: str,
        pages: Optional[Union[str, int, Sequence[int]]] = None,
        password: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        with pdfplumber.open(pdf_path, password=password or "") as pdf:
            idxs = _parse_page_indices(pages, len(pdf.pages))
            for idx in idxs:
                extracted = pdf.pages[idx].extract_tables() or []
                for t_idx, tbl in enumerate(extracted):
                    cleaned = [[(c or "").strip() for c in row] for row in tbl]
                    results.append({"page": idx + 1, "table_index": t_idx, "rows": cleaned})
        return results

    # 4. 提取PDF指定区域文字
    @staticmethod
    @atomicMg.atomic("PdfExt", inputList=[], outputList=[atomicMg.param("text", types="Str")])
    def extract_region_text(
        pdf_path: str,
        x0: float,
        top: float,
        x1: float,
        bottom: float,
        page_num: int = 1,
        password: Optional[str] = None,
    ) -> str:
        with pdfplumber.open(pdf_path, password=password or "") as pdf:
            idx = int(page_num) - 1
            if not (0 <= idx < len(pdf.pages)):
                raise IndexError(f"page_num {page_num} out of range (1..{len(pdf.pages)})")
            page = pdf.pages[idx]
            cropped = page.crop((float(x0), float(top), float(x1), float(bottom)))
            return (cropped.extract_text() or "").strip()

    # 5. 获取指定类型的区域
    @staticmethod
    @atomicMg.atomic("PdfExt", inputList=[], outputList=[atomicMg.param("regions", types="List")])
    def get_typed_regions(
        pdf_path: str,
        region_type: str = "text",
        page_num: int = 1,
        password: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        rtype = str(region_type or "text").strip().lower()
        with pdfplumber.open(pdf_path, password=password or "") as pdf:
            idx = int(page_num) - 1
            if not (0 <= idx < len(pdf.pages)):
                raise IndexError(f"page_num {page_num} out of range (1..{len(pdf.pages)})")
            page = pdf.pages[idx]
            regions: List[Dict[str, Any]] = []
            if rtype in ("text", "word", "words", "文本"):
                for w in page.extract_words() or []:
                    regions.append({
                        "type": "text",
                        "text": w.get("text", ""),
                        "bbox": [float(w["x0"]), float(w["top"]), float(w["x1"]), float(w["bottom"])],
                    })
            elif rtype in ("table", "tables", "表格"):
                for tbl in page.find_tables() or []:
                    regions.append({"type": "table", "bbox": [float(v) for v in tbl.bbox]})
            elif rtype in ("image", "images", "图片"):
                for im in page.images or []:
                    regions.append({
                        "type": "image",
                        "bbox": [float(im["x0"]), float(im["top"]), float(im["x1"]), float(im["bottom"])],
                    })
            elif rtype in ("rect", "rects", "矩形"):
                for rc in page.rects or []:
                    regions.append({
                        "type": "rect",
                        "bbox": [float(rc["x0"]), float(rc["top"]), float(rc["x1"]), float(rc["bottom"])],
                    })
            elif rtype in ("line", "lines", "线条"):
                for ln in page.lines or []:
                    regions.append({
                        "type": "line",
                        "bbox": [float(ln["x0"]), float(ln["top"]), float(ln["x1"]), float(ln["bottom"])],
                    })
            else:
                raise ValueError(f"Unsupported region_type: {region_type!r}")
            return regions

    # 6. 旋转PDF
    @staticmethod
    @atomicMg.atomic("PdfExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def rotate_pdf(
        pdf_path: str,
        output_path: str,
        angle: int = 90,
        pages: Optional[Union[str, int, Sequence[int]]] = None,
    ) -> str:
        deg = int(angle) % 360
        if deg not in (0, 90, 180, 270):
            raise ValueError("angle must be a multiple of 90 degrees")
        reader = PdfReader(pdf_path)
        target_idxs = set(_parse_page_indices(pages, len(reader.pages)))
        writer = PdfWriter()
        for idx, page in enumerate(reader.pages):
            if idx in target_idxs and deg != 0:
                page.rotate(deg)
            writer.add_page(page)
        _ensure_parent(output_path)
        with open(output_path, "wb") as f:
            writer.write(f)
        return output_path

    # 7. 获取页面的高和宽
    @staticmethod
    @atomicMg.atomic("PdfExt", inputList=[], outputList=[atomicMg.param("sizes", types="List")])
    def get_page_size(
        pdf_path: str,
        pages: Optional[Union[str, int, Sequence[int]]] = None,
    ) -> List[Dict[str, Any]]:
        reader = PdfReader(pdf_path)
        idxs = _parse_page_indices(pages, len(reader.pages))
        sizes: List[Dict[str, Any]] = []
        for idx in idxs:
            box = reader.pages[idx].mediabox
            w_pt = float(box.width)
            h_pt = float(box.height)
            sizes.append({
                "page": idx + 1,
                "width_pt": round(w_pt, 2),
                "height_pt": round(h_pt, 2),
                "width_mm": round(w_pt * 25.4 / 72.0, 2),
                "height_mm": round(h_pt * 25.4 / 72.0, 2),
            })
        return sizes

    # 8. 分割 PDF
    @staticmethod
    @atomicMg.atomic("PdfExt", inputList=[], outputList=[atomicMg.param("output_files", types="List")])
    def split_pdf(
        pdf_path: str,
        output_dir: str,
        pages_per_file: int = 1,
        prefix: str = "split",
    ) -> List[str]:
        chunk = max(1, int(pages_per_file))
        os.makedirs(output_dir, exist_ok=True)
        reader = PdfReader(pdf_path)
        total = len(reader.pages)
        outputs: List[str] = []
        part_idx = 1
        for start in range(0, total, chunk):
            writer = PdfWriter()
            for p_idx in range(start, min(start + chunk, total)):
                writer.add_page(reader.pages[p_idx])
            out_path = os.path.join(output_dir, f"{prefix}_{part_idx}.pdf")
            with open(out_path, "wb") as f:
                writer.write(f)
            outputs.append(out_path)
            part_idx += 1
        return outputs

    # 9. 删除 PDF 页
    @staticmethod
    @atomicMg.atomic("PdfExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def delete_pdf_pages(
        pdf_path: str,
        output_path: str,
        pages_to_delete: Union[str, int, Sequence[int]],
    ) -> str:
        reader = PdfReader(pdf_path)
        del_idxs = set(_parse_page_indices(pages_to_delete, len(reader.pages)))
        writer = PdfWriter()
        for idx, page in enumerate(reader.pages):
            if idx not in del_idxs:
                writer.add_page(page)
        _ensure_parent(output_path)
        with open(output_path, "wb") as f:
            writer.write(f)
        return output_path


    # 10. 将PDF指定页另存为图片(支持信创)
    @staticmethod
    @atomicMg.atomic(
        "PdfExt",
        inputList=[
            atomicMg.param("pdf_path", types="Str"),
            atomicMg.param("output_dir", types="Str"),
            atomicMg.param("pages", types="Any", required=False),
            atomicMg.param("image_format", types="Str", required=False),
            atomicMg.param("dpi", types="Int", required=False),
        ],
        outputList=[atomicMg.param("image_paths", types="List")],
    )
    def save_pages_as_images(
        pdf_path: str,
        output_dir: str,
        pages: Union[str, int, Sequence[int], None] = None,
        image_format: str = "png",
        dpi: int = 150,
    ) -> list[str]:
        """Render specified PDF pages to images (cross-platform / 信创 Linux supported via pypdfium2)."""
        import os as _os
        import pypdfium2 as pdfium

        fmt = image_format.lower()
        if fmt not in {"png", "jpg", "jpeg"}:
            raise ValueError(f"Unsupported image_format '{image_format}'; use 'png' or 'jpg'.")
        ext = "jpg" if fmt in {"jpg", "jpeg"} else "png"
        pil_fmt = "JPEG" if ext == "jpg" else "PNG"
        scale = max(float(dpi), 36.0) / 72.0

        _os.makedirs(output_dir, exist_ok=True)
        doc = pdfium.PdfDocument(pdf_path)
        try:
            total = len(doc)
            indices = list(range(total)) if pages is None else _parse_page_indices(pages, total)
            stem = _os.path.splitext(_os.path.basename(pdf_path))[0]
            outputs: list[str] = []
            for idx in indices:
                page = doc[idx]
                bitmap = page.render(scale=scale)
                pil_img = bitmap.to_pil()
                if pil_fmt == "JPEG" and pil_img.mode != "RGB":
                    pil_img = pil_img.convert("RGB")
                out_file = _os.path.join(output_dir, f"{stem}_page_{idx + 1}.{ext}")
                pil_img.save(out_file, format=pil_fmt)
                outputs.append(out_file)
            return outputs
        finally:
            doc.close()

    # 11. 解密 PDF
    @staticmethod
    @atomicMg.atomic(
        "PdfExt",
        inputList=[
            atomicMg.param("pdf_path", types="Str"),
            atomicMg.param("output_path", types="Str"),
            atomicMg.param("password", types="Str"),
        ],
        outputList=[atomicMg.param("output_path", types="Str")],
    )
    def decrypt_pdf(pdf_path: str, output_path: str, password: str) -> str:
        """Decrypt a password-protected PDF and save an unlocked copy."""
        _ensure_parent(output_path)
        try:
            import fitz

            doc = fitz.open(pdf_path)
            try:
                if doc.is_encrypted and not doc.authenticate(password):
                    raise PermissionError("PDF 密码错误，无法解密。")
                doc.save(output_path)
            finally:
                doc.close()
            return output_path
        except ImportError:
            from pypdf import PdfReader, PdfWriter

            reader = PdfReader(pdf_path)
            if reader.is_encrypted:
                ok = reader.decrypt(password)
                if not ok:
                    raise PermissionError("PDF 密码错误，无法解密。")
            writer = PdfWriter()
            for page in reader.pages:
                writer.add_page(page)
            with open(output_path, "wb") as fh:
                writer.write(fh)
            return output_path

    # 12. 获取 PDF 书签目录
    @staticmethod
    @atomicMg.atomic(
        "PdfExt",
        inputList=[atomicMg.param("pdf_path", types="Str")],
        outputList=[atomicMg.param("bookmarks", types="List")],
    )
    def get_bookmarks(pdf_path: str) -> list[dict[str, Any]]:
        """Read hierarchical PDF outline bookmarks (level, title, 1-based page)."""
        try:
            import fitz

            doc = fitz.open(pdf_path)
            try:
                toc = doc.get_toc(simple=True)
                return [{"level": int(lvl), "title": str(title), "page": int(pg)} for lvl, title, pg in toc]
            finally:
                doc.close()
        except ImportError:
            from pypdf import PdfReader

            reader = PdfReader(pdf_path)
            result: list[dict[str, Any]] = []

            def _walk(items: list[Any], level: int = 1) -> None:
                for it in items:
                    if isinstance(it, list):
                        _walk(it, level + 1)
                    else:
                        title = str(getattr(it, "title", ""))
                        try:
                            pg = reader.get_destination_page_number(it) + 1
                        except Exception:
                            pg = 1
                        result.append({"level": level, "title": title, "page": pg})

            _walk(list(getattr(reader, "outline", []) or []))
            return result

    # 13. 写入 PDF 书签目录
    @staticmethod
    @atomicMg.atomic(
        "PdfExt",
        inputList=[
            atomicMg.param("pdf_path", types="Str"),
            atomicMg.param("output_path", types="Str"),
            atomicMg.param("bookmarks", types="List"),
        ],
        outputList=[atomicMg.param("output_path", types="Str")],
    )
    def set_bookmarks(
        pdf_path: str,
        output_path: str,
        bookmarks: list[dict[str, Any] | list[Any]],
    ) -> str:
        """Write or replace the PDF table-of-contents bookmarks."""
        _ensure_parent(output_path)
        toc_rows: list[list[Any]] = []
        for item in bookmarks or []:
            if isinstance(item, dict):
                toc_rows.append([int(item.get("level", 1)), str(item.get("title", "")), int(item.get("page", 1))])
            elif isinstance(item, (list, tuple)) and len(item) >= 3:
                toc_rows.append([int(item[0]), str(item[1]), int(item[2])])
        try:
            import fitz

            doc = fitz.open(pdf_path)
            try:
                doc.set_toc(toc_rows)
                doc.save(output_path)
            finally:
                doc.close()
            return output_path
        except ImportError:
            from pypdf import PdfReader, PdfWriter

            reader = PdfReader(pdf_path)
            writer = PdfWriter()
            for page in reader.pages:
                writer.add_page(page)
            for _lvl, title, pg in toc_rows:
                idx = max(0, min(len(reader.pages) - 1, int(pg) - 1))
                writer.add_outline_item(title, idx)
            with open(output_path, "wb") as fh:
                writer.write(fh)
            return output_path

    # 14. PDF 盖章/插入签名图片
    @staticmethod
    @atomicMg.atomic(
        "PdfExt",
        inputList=[
            atomicMg.param("pdf_path", types="Str"),
            atomicMg.param("output_path", types="Str"),
            atomicMg.param("stamp_image_path", types="Str"),
            atomicMg.param("page_numbers", types="Str", required=False),
            atomicMg.param("rect", types="List", required=False),
        ],
        outputList=[atomicMg.param("output_path", types="Str")],
    )
    def add_image_stamp(
        pdf_path: str,
        output_path: str,
        stamp_image_path: str,
        page_numbers: str = "1",
        rect: list[float] | None = None,
    ) -> str:
        """Overlay a seal or handwritten signature image onto specified PDF pages."""
        import os as _os

        _ensure_parent(output_path)
        if not _os.path.isfile(stamp_image_path):
            raise FileNotFoundError(f"Stamp image not found: {stamp_image_path}")
        try:
            import fitz
        except ImportError as exc:
            raise RuntimeError("PDF 盖章需要 PyMuPDF，请执行 `pip install pymupdf`。") from exc

        doc = fitz.open(pdf_path)
        try:
            indices = _parse_page_indices(page_numbers, len(doc))
            for idx in indices:
                page = doc[idx]
                if rect and len(rect) >= 4:
                    box = fitz.Rect(float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3]))
                else:
                    pw, ph = page.rect.width, page.rect.height
                    box = fitz.Rect(pw - 140, ph - 140, pw - 20, ph - 20)
                page.insert_image(box, filename=stamp_image_path, overlay=True)
            doc.save(output_path)
            return output_path
        finally:
            doc.close()
