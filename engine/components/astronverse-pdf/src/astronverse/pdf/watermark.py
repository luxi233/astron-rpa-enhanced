"""Cross-platform PDF watermark generator (standalone watermark PDF or overlay onto source PDF)."""

from __future__ import annotations

import io
import math
import pathlib
from typing import Any


def _parse_hex_color(color: str) -> tuple[float, float, float]:
    raw = (color or "#808080").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    if len(raw) != 6:
        return (0.5, 0.5, 0.5)
    try:
        r = int(raw[0:2], 16) / 255.0
        g = int(raw[2:4], 16) / 255.0
        b = int(raw[4:6], 16) / 255.0
        return (r, g, b)
    except ValueError:
        return (0.5, 0.5, 0.5)


def _find_cjk_font(font_path: str = "") -> str:
    if font_path and pathlib.Path(font_path).expanduser().is_file():
        return str(pathlib.Path(font_path).expanduser().resolve())
    candidates = [
        # macOS
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/Library/Fonts/Arial Unicode.ttf",
        # Windows
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "C:/Windows/Fonts/simsun.ttc",
        # Linux
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for cand in candidates:
        if pathlib.Path(cand).is_file():
            return cand
    return ""


def _build_watermark_pdf_bytes_reportlab(
    text: str,
    page_width: float,
    page_height: float,
    font_size: float,
    color: str,
    opacity: float,
    angle: float,
    tile: bool,
    spacing_x: float,
    spacing_y: float,
    font_path: str,
) -> bytes:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(page_width, page_height))

    font_name = "Helvetica"
    resolved_font = _find_cjk_font(font_path)
    if resolved_font and resolved_font.lower().endswith(".ttf"):
        try:
            reg_name = "AstronWatermarkFont"
            if reg_name not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(reg_name, resolved_font))
            font_name = reg_name
        except Exception:
            font_name = "Helvetica"

    r, g, b = _parse_hex_color(color)
    alpha = max(0.0, min(1.0, float(opacity)))
    c.setFillColorRGB(r, g, b)
    if hasattr(c, "setFillAlpha"):
        c.setFillAlpha(alpha)
    c.setFont(font_name, float(font_size))

    if tile:
        sx = max(40.0, float(spacing_x))
        sy = max(40.0, float(spacing_y))
        x = -page_width * 0.25
        while x <= page_width * 1.25:
            y = -page_height * 0.25
            while y <= page_height * 1.25:
                c.saveState()
                c.translate(x, y)
                c.rotate(float(angle))
                c.drawCentredString(0, 0, text)
                c.restoreState()
                y += sy
            x += sx
    else:
        c.saveState()
        c.translate(page_width / 2.0, page_height / 2.0)
        c.rotate(float(angle))
        c.drawCentredString(0, 0, text)
        c.restoreState()

    c.showPage()
    c.save()
    return buf.getvalue()


def _build_watermark_pdf_bytes_pillow(
    text: str,
    page_width: float,
    page_height: float,
    font_size: float,
    color: str,
    opacity: float,
    angle: float,
    tile: bool,
    spacing_x: float,
    spacing_y: float,
    font_path: str,
) -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    scale = 2
    w_px = max(100, int(round(page_width * scale)))
    h_px = max(100, int(round(page_height * scale)))
    base = Image.new("RGBA", (w_px, h_px), (255, 255, 255, 255))

    r, g, b = _parse_hex_color(color)
    alpha = max(0, min(255, int(round(max(0.0, min(1.0, float(opacity))) * 255))))
    fill = (int(r * 255), int(g * 255), int(b * 255), alpha)

    resolved_font = _find_cjk_font(font_path)
    px_font_size = max(10, int(round(font_size * scale)))
    try:
        font = ImageFont.truetype(resolved_font, px_font_size) if resolved_font else ImageFont.load_default()
    except Exception:
        font = ImageFont.load_default()

    # Render a single rotated text stamp
    probe = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    pdraw = ImageDraw.Draw(probe)
    bbox = pdraw.textbbox((0, 0), text, font=font)
    tw = max(20, bbox[2] - bbox[0] + 16)
    th = max(20, bbox[3] - bbox[1] + 16)
    stamp = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(stamp)
    sdraw.text((8 - bbox[0], 8 - bbox[1]), text, font=font, fill=fill)
    rotated = stamp.rotate(float(angle), expand=True, resample=Image.BICUBIC)

    overlay = Image.new("RGBA", (w_px, h_px), (0, 0, 0, 0))
    if tile:
        sx = max(80, int(round(spacing_x * scale)))
        sy = max(80, int(round(spacing_y * scale)))
        for y in range(-rotated.height // 2, h_px + rotated.height // 2, sy):
            for x in range(-rotated.width // 2, w_px + rotated.width // 2, sx):
                overlay.alpha_composite(rotated, (x, y))
    else:
        cx = (w_px - rotated.width) // 2
        cy = (h_px - rotated.height) // 2
        overlay.alpha_composite(rotated, (cx, cy))

    merged = Image.alpha_composite(base, overlay).convert("RGB")
    buf = io.BytesIO()
    merged.save(buf, format="PDF", resolution=72.0 * scale)
    return buf.getvalue()


def generate_watermark_pdf_file(
    text: str,
    output_path: str,
    source_pdf_path: str = "",
    page_width: float = 595.28,
    page_height: float = 841.89,
    font_size: float = 36.0,
    color: str = "#808080",
    opacity: float = 0.25,
    angle: float = 45.0,
    tile: bool = True,
    spacing_x: float = 220.0,
    spacing_y: float = 160.0,
    font_path: str = "",
) -> str:
    """Generate a standalone watermark PDF or overlay watermark onto every page of ``source_pdf_path``."""
    if not text or not text.strip():
        raise ValueError("Watermark text cannot be empty.")
    if not output_path or not output_path.strip():
        raise ValueError("output_path is required.")

    out_p = pathlib.Path(output_path).expanduser().resolve()
    if out_p.suffix.lower() != ".pdf":
        out_p = out_p.with_suffix(".pdf")
    out_p.parent.mkdir(parents=True, exist_ok=True)

    def _make_wm_bytes(w: float, h: float) -> bytes:
        try:
            return _build_watermark_pdf_bytes_reportlab(
                text=text,
                page_width=w,
                page_height=h,
                font_size=font_size,
                color=color,
                opacity=opacity,
                angle=angle,
                tile=tile,
                spacing_x=spacing_x,
                spacing_y=spacing_y,
                font_path=font_path,
            )
        except ImportError:
            return _build_watermark_pdf_bytes_pillow(
                text=text,
                page_width=w,
                page_height=h,
                font_size=font_size,
                color=color,
                opacity=opacity,
                angle=angle,
                tile=tile,
                spacing_x=spacing_x,
                spacing_y=spacing_y,
                font_path=font_path,
            )

    if source_pdf_path and source_pdf_path.strip():
        src_p = pathlib.Path(source_pdf_path).expanduser().resolve()
        if not src_p.is_file():
            raise FileNotFoundError(f"Source PDF not found: {src_p}")
        from pypdf import PdfReader, PdfWriter

        reader = PdfReader(str(src_p))
        writer = PdfWriter()
        wm_cache: dict[tuple[int, int], Any] = {}
        for src_page in reader.pages:
            page = writer.add_page(src_page)
            pw = float(page.mediabox.width)
            ph = float(page.mediabox.height)
            key = (int(round(pw)), int(round(ph)))
            if key not in wm_cache:
                wm_bytes = _make_wm_bytes(pw, ph)
                wm_cache[key] = PdfReader(io.BytesIO(wm_bytes)).pages[0]
            page.merge_page(wm_cache[key])
        with out_p.open("wb") as fp:
            writer.write(fp)
        return str(out_p)

    wm_bytes = _make_wm_bytes(float(page_width), float(page_height))
    out_p.write_bytes(wm_bytes)
    return str(out_p)
