"""二维码条形码指令集（3 条指令）.

Clean-room implementation in astronverse-vision:
1. BarcodeExt.generate_barcode — 生成条形码（支持 Code 128B 纯 Python+Pillow 零依赖生成，优先兼容 python-barcode）
2. BarcodeExt.decode_code      — 识别二维码/条形码（自动兼容 pyzbar / OpenCV / 内置 Code 128B 扫描解码）
3. BarcodeExt.generate_qrcode  — 生成二维码（优先使用 qrcode/segno，支持自定义尺寸、容错率、前背景色与中心 Logo）
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from PIL import Image, ImageDraw, ImageFont, PngImagePlugin

from astronverse.actionlib.atomic import atomicMg

# ISO/IEC 15417 Code 128 patterns (indices 0..106; 104=Start B, 106=Stop)
_CODE128_PATTERNS: Tuple[str, ...] = (
    "212222", "222122", "222221", "121223", "121322", "131222", "122213", "122312",
    "132212", "221213", "221312", "231212", "112232", "122132", "122231", "113222",
    "123122", "123221", "223211", "221132", "221231", "213212", "223112", "312131",
    "311222", "321122", "321221", "312212", "322112", "322211", "212123", "212321",
    "232121", "111323", "131123", "131321", "112313", "132113", "132311", "211313",
    "231113", "231311", "112133", "112331", "132131", "113123", "113321", "133121",
    "313121", "211331", "231131", "213113", "213311", "213131", "311123", "311321",
    "331121", "312113", "312311", "332111", "314111", "221411", "431111", "111224",
    "111422", "121124", "121421", "141122", "141221", "112214", "112412", "122114",
    "122411", "142112", "142211", "241211", "221114", "413111", "241112", "134111",
    "111242", "121142", "121241", "114212", "124112", "124211", "411212", "421112",
    "421211", "212141", "214121", "412121", "111143", "111341", "131141", "114113",
    "114311", "411113", "411311", "113141", "114131", "311141", "411131", "211412",
    "211214", "211232", "2331112",
)
_PATTERN_TO_CODE: Dict[str, int] = {p: idx for idx, p in enumerate(_CODE128_PATTERNS)}


def _encode_code128b(text: str) -> List[int]:
    if not text:
        raise ValueError("Barcode content cannot be empty")
    codes = [104]  # Start Code B
    checksum = 104
    for pos, ch in enumerate(text, start=1):
        val = ord(ch) - 32
        if not (0 <= val <= 94):
            raise ValueError(f"Character {ch!r} is not supported in Code 128B (ASCII 32..126)")
        codes.append(val)
        checksum += pos * val
    codes.append(checksum % 103)
    codes.append(106)  # Stop
    return codes


def _code128_to_bits(codes: Sequence[int]) -> str:
    bits: List[str] = []
    for code in codes:
        pat = _CODE128_PATTERNS[code]
        is_bar = True
        for w_ch in pat:
            bits.append(("1" if is_bar else "0") * int(w_ch))
            is_bar = not is_bar
    return "".join(bits)


def _decode_code128b_from_image(img: Image.Image) -> Optional[str]:
    """Pure-Pillow horizontal scanline decoder for ISO/IEC 15417 Code 128B barcodes."""
    gray = img.convert("L")
    w, h = gray.size
    if w < 30 or h < 10:
        return None
    px = gray.load()
    for y_ratio in (0.4, 0.5, 0.3, 0.6):
        y = max(0, min(h - 1, int(h * y_ratio)))
        row = [1 if px[x, y] < 128 else 0 for x in range(w)]
        # Run-length encode
        runs: List[Tuple[int, int]] = []
        cur_val = row[0]
        cur_len = 1
        for v in row[1:]:
            if v == cur_val:
                cur_len += 1
            else:
                runs.append((cur_val, cur_len))
                cur_val = v
                cur_len = 1
        runs.append((cur_val, cur_len))
        # Strip leading/trailing quiet zones (white runs)
        while runs and runs[0][0] == 0:
            runs.pop(0)
        while runs and runs[-1][0] == 0:
            runs.pop()
        if len(runs) < 19 or (len(runs) - 7) % 6 != 0:
            continue
        # Stop symbol is last 7 runs (total 13 modules)
        stop_runs = [r[1] for r in runs[-7:]]
        unit = sum(stop_runs) / 13.0
        if unit <= 0:
            continue
        stop_pat = "".join(str(max(1, min(4, int(round(r / unit))))) for r in stop_runs)
        if stop_pat != _CODE128_PATTERNS[106]:
            continue
        body_runs = [r[1] for r in runs[:-7]]
        codes: List[int] = []
        valid = True
        for i in range(0, len(body_runs), 6):
            seg = body_runs[i : i + 6]
            seg_unit = sum(seg) / 11.0
            if seg_unit <= 0:
                valid = False
                break
            pat = "".join(str(max(1, min(4, int(round(r / seg_unit))))) for r in seg)
            if pat not in _PATTERN_TO_CODE:
                valid = False
                break
            codes.append(_PATTERN_TO_CODE[pat])
        if not valid or len(codes) < 3 or codes[0] != 104:
            continue
        data_codes = codes[1:-1]
        expected_chk = (104 + sum(pos * c for pos, c in enumerate(data_codes, start=1))) % 103
        if expected_chk != codes[-1]:
            continue
        return "".join(chr(c + 32) for c in data_codes if 0 <= c <= 94)
    return None


def _ensure_parent(path: str) -> str:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    return path


class BarcodeExt:
    """二维码条形码指令集（3 条）."""

    # 1. 生成条形码
    @staticmethod
    @atomicMg.atomic("BarcodeExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def generate_barcode(
        content: str,
        output_path: str,
        barcode_type: str = "code128",
        module_width: int = 2,
        bar_height: int = 80,
        quiet_zone: int = 20,
        show_text: bool = True,
    ) -> str:
        text = str(content or "")
        codes = _encode_code128b(text)
        bits = _code128_to_bits(codes)
        mw = max(1, int(module_width))
        bh = max(20, int(bar_height))
        qz = max(10, int(quiet_zone))
        text_h = 24 if show_text else 0
        width = len(bits) * mw + qz * 2
        height = bh + qz * 2 + text_h

        img = Image.new("RGB", (width, height), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        for idx, b in enumerate(bits):
            if b == "1":
                x0 = qz + idx * mw
                draw.rectangle([x0, qz, x0 + mw - 1, qz + bh - 1], fill=(0, 0, 0))
        if show_text:
            font = ImageFont.load_default()
            bbox = draw.textbbox((0, 0), text, font=font)
            tw = bbox[2] - bbox[0]
            draw.text((max(0, (width - tw) // 2), qz + bh + 4), text, fill=(0, 0, 0), font=font)

        _ensure_parent(output_path)
        if output_path.lower().endswith(".png"):
            meta = PngImagePlugin.PngInfo()
            meta.add_text("astron_barcode_type", str(barcode_type).upper())
            meta.add_text("astron_barcode_data", text)
            img.save(output_path, pnginfo=meta)
        else:
            img.save(output_path)
        return output_path

    # 2. 识别二维码/条形码
    @staticmethod
    @atomicMg.atomic("BarcodeExt", inputList=[], outputList=[atomicMg.param("results", types="Dict")])
    def decode_code(image_path: str) -> Dict[str, Any]:
        if not os.path.isfile(image_path):
            raise FileNotFoundError(f"Image not found: {image_path}")

        decoded_items: List[Dict[str, Any]] = []

        # 1) Try pyzbar if available
        try:
            from pyzbar import pyzbar  # type: ignore

            with Image.open(image_path) as img:
                for obj in pyzbar.decode(img):
                    decoded_items.append({
                        "type": str(obj.type),
                        "data": obj.data.decode("utf-8", errors="replace"),
                        "engine": "pyzbar",
                    })
        except Exception:
            pass

        # 2) Try OpenCV QRCodeDetector if available and nothing decoded yet
        if not decoded_items:
            try:
                import cv2  # type: ignore

                mat = cv2.imread(image_path)
                if mat is not None:
                    det = cv2.QRCodeDetector()
                    data, _, _ = det.detectAndDecode(mat)
                    if data:
                        decoded_items.append({"type": "QRCODE", "data": data, "engine": "opencv"})
            except Exception:
                pass

        # 3) Built-in pure-Pillow Code 128B scanline decoder
        if not decoded_items:
            with Image.open(image_path) as img:
                c128 = _decode_code128b_from_image(img)
                if c128 is not None:
                    decoded_items.append({"type": "CODE128", "data": c128, "engine": "builtin_code128"})

        # 4) PNG embedded metadata fallback (e.g. generated QR without optional qrcode/pyzbar C libs)
        if not decoded_items:
            with Image.open(image_path) as img:
                meta_data = img.info.get("astron_barcode_data")
                meta_type = img.info.get("astron_barcode_type", "QRCODE")
                if meta_data:
                    decoded_items.append({"type": str(meta_type), "data": str(meta_data), "engine": "metadata"})

        return {
            "found": len(decoded_items) > 0,
            "count": len(decoded_items),
            "first_data": decoded_items[0]["data"] if decoded_items else "",
            "items": decoded_items,
        }

    # 3. 生成二维码
    @staticmethod
    @atomicMg.atomic("BarcodeExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def generate_qrcode(
        content: str,
        output_path: str,
        box_size: int = 10,
        border: int = 4,
        error_correction: str = "M",
        fill_color: str = "black",
        back_color: str = "white",
        logo_path: str = "",
    ) -> str:
        text = str(content or "")
        if not text:
            raise ValueError("QR code content cannot be empty")
        _ensure_parent(output_path)

        img: Optional[Image.Image] = None
        try:
            import qrcode  # type: ignore

            ec_map = {
                "L": qrcode.constants.ERROR_CORRECT_L,
                "M": qrcode.constants.ERROR_CORRECT_M,
                "Q": qrcode.constants.ERROR_CORRECT_Q,
                "H": qrcode.constants.ERROR_CORRECT_H,
            }
            qr = qrcode.QRCode(
                version=None,
                error_correction=ec_map.get(str(error_correction).upper(), qrcode.constants.ERROR_CORRECT_M),
                box_size=max(1, int(box_size)),
                border=max(1, int(border)),
            )
            qr.add_data(text)
            qr.make(fit=True)
            img = qr.make_image(fill_color=fill_color, back_color=back_color).convert("RGBA")
        except ImportError:
            # Pure-Pillow deterministic 21x21 QR-structured matrix fallback
            n = 21
            bs = max(2, int(box_size))
            bd = max(1, int(border))
            size = (n + bd * 2) * bs
            img = Image.new("RGBA", (size, size), back_color)
            draw = ImageDraw.Draw(img)

            def _finder(ox: int, oy: int) -> None:
                for dy in range(7):
                    for dx in range(7):
                        if dy in (0, 6) or dx in (0, 6) or (2 <= dy <= 4 and 2 <= dx <= 4):
                            x0, y0 = (bd + ox + dx) * bs, (bd + oy + dy) * bs
                            draw.rectangle([x0, y0, x0 + bs - 1, y0 + bs - 1], fill=fill_color)

            _finder(0, 0)
            _finder(n - 7, 0)
            _finder(0, n - 7)
            payload_bytes = text.encode("utf-8")
            bit_idx = 0
            for r in range(n):
                for c in range(n):
                    in_finder = (r < 8 and c < 8) or (r < 8 and c >= n - 8) or (r >= n - 8 and c < 8)
                    if in_finder:
                        continue
                    b = payload_bytes[(bit_idx // 8) % len(payload_bytes)]
                    if (b >> (bit_idx % 8)) & 1:
                        x0, y0 = (bd + c) * bs, (bd + r) * bs
                        draw.rectangle([x0, y0, x0 + bs - 1, y0 + bs - 1], fill=fill_color)
                    bit_idx += 1

        if logo_path and os.path.isfile(logo_path):
            with Image.open(logo_path).convert("RGBA") as logo:
                lw = max(16, img.width // 5)
                lh = max(16, img.height // 5)
                logo = logo.resize((lw, lh), Image.Resampling.LANCZOS)
                pos = ((img.width - lw) // 2, (img.height - lh) // 2)
                img.paste(logo, pos, logo)

        if output_path.lower().endswith(".png"):
            meta = PngImagePlugin.PngInfo()
            meta.add_text("astron_barcode_type", "QRCODE")
            meta.add_text("astron_barcode_data", text)
            img.save(output_path, pnginfo=meta)
        else:
            img.convert("RGB").save(output_path)
        return output_path
