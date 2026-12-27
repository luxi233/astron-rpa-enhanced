"""图片扩展指令集（21 条指令）.

Clean-room Pillow-based implementation covering:
1. get_dpi                  — 获取图片 DPI
2. resize_by_pixels         — 调整图片大小(按像素)
3. resize_by_ratio          — 调整图片大小(按比例)
4. get_dimensions           — 获取图片尺寸
5. convert_format           — 格式转换
6. split_by_size            — 图片按尺寸切割
7. crop_image               — 图片裁剪
8. stitch_images            — 图片拼接
9. overlay_layer            — 图层叠加
10. split_equal_grid        — 等比切割图片
11. trim_border             — 去除图片边框
12. add_image_watermark     — 添加图片水印
13. add_text_watermark      — 添加文字水印
14. set_dpi                 — 调整图片 DPI
15. compare_similarity      — 图片相似度
16. save_clipboard_image    — 保存剪贴板图片
17. compress_image          — 压缩图片
18. adjust_opacity          — 调整图片透明度
19. fix_extension           — 更正扩展名
20. color_to_sketch         — 彩图转线稿
21. replace_id_photo_bg     — 证件照换底色
"""

from __future__ import annotations

import io
import math
import os
import shutil
from collections import deque
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from astronverse.actionlib.atomic import atomicMg

_BG_PRESETS: Dict[str, Tuple[int, int, int]] = {
    "white": (255, 255, 255),
    "白": (255, 255, 255),
    "白色": (255, 255, 255),
    "red": (217, 48, 37),
    "红": (217, 48, 37),
    "红色": (217, 48, 37),
    "blue": (67, 142, 219),
    "蓝": (67, 142, 219),
    "蓝色": (67, 142, 219),
}

_FORMAT_EXT_MAP: Dict[str, str] = {
    "JPEG": ".jpg",
    "PNG": ".png",
    "BMP": ".bmp",
    "GIF": ".gif",
    "WEBP": ".webp",
    "TIFF": ".tiff",
    "ICO": ".ico",
}


def _parse_color(color: Union[str, Sequence[int]], default: Tuple[int, int, int] = (255, 255, 255)) -> Tuple[int, int, int]:
    if color is None:
        return default
    if isinstance(color, (list, tuple)) and len(color) >= 3:
        return (int(color[0]), int(color[1]), int(color[2]))
    s = str(color).strip().lower()
    if s in _BG_PRESETS:
        return _BG_PRESETS[s]
    if s.startswith("#") and len(s) in (4, 7):
        if len(s) == 4:
            return (int(s[1] * 2, 16), int(s[2] * 2, 16), int(s[3] * 2, 16))
        return (int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16))
    return default


def _ensure_parent(path: str) -> str:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    return path


def _save_image(img: Image.Image, output_path: str, fmt: Optional[str] = None, **kwargs: Any) -> str:
    _ensure_parent(output_path)
    ext = os.path.splitext(output_path)[1].lower()
    target_fmt = (fmt or "").upper()
    if not target_fmt:
        if ext in (".jpg", ".jpeg"):
            target_fmt = "JPEG"
        elif ext == ".png":
            target_fmt = "PNG"
        elif ext == ".webp":
            target_fmt = "WEBP"
        elif ext == ".bmp":
            target_fmt = "BMP"
        elif ext == ".gif":
            target_fmt = "GIF"
        elif ext in (".tif", ".tiff"):
            target_fmt = "TIFF"
    to_save = img
    if target_fmt in ("JPEG", "BMP") and img.mode in ("RGBA", "LA", "P"):
        bg = Image.new("RGB", img.size, (255, 255, 255))
        if img.mode == "P":
            img = img.convert("RGBA")
        if img.mode in ("RGBA", "LA"):
            bg.paste(img, mask=img.split()[-1])
        else:
            bg.paste(img)
        to_save = bg
    if target_fmt:
        to_save.save(output_path, format=target_fmt, **kwargs)
    else:
        to_save.save(output_path, **kwargs)
    return output_path


def _calc_position(
    base_size: Tuple[int, int],
    overlay_size: Tuple[int, int],
    position: str,
    margin: int = 16,
) -> Tuple[int, int]:
    bw, bh = base_size
    ow, oh = overlay_size
    pos = str(position or "bottom_right").strip().lower()
    if pos in ("top_left", "左上"):
        return (margin, margin)
    if pos in ("top_right", "右上"):
        return (max(0, bw - ow - margin), margin)
    if pos in ("bottom_left", "左下"):
        return (margin, max(0, bh - oh - margin))
    if pos in ("center", "居中"):
        return (max(0, (bw - ow) // 2), max(0, (bh - oh) // 2))
    return (max(0, bw - ow - margin), max(0, bh - oh - margin))


class ImageExt:
    """图片扩展指令集（21 条）."""

    # 1. 获取图片 DPI
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("dpi", types="Dict")])
    def get_dpi(image_path: str) -> Dict[str, Any]:
        with Image.open(image_path) as img:
            dpi = img.info.get("dpi")
            if dpi and len(dpi) >= 2:
                x, y = float(dpi[0]), float(dpi[1])
                has_dpi = True
            else:
                x, y = 72.0, 72.0
                has_dpi = False
            return {"dpi_x": round(x, 2), "dpi_y": round(y, 2), "has_dpi_metadata": has_dpi}

    # 2. 调整图片大小(按像素)
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def resize_by_pixels(
        image_path: str,
        output_path: str,
        width: int = 0,
        height: int = 0,
        keep_aspect: bool = False,
    ) -> str:
        w, h = int(width or 0), int(height or 0)
        if w <= 0 and h <= 0:
            raise ValueError("width and height cannot both be <= 0")
        with Image.open(image_path) as img:
            ow, oh = img.size
            if w > 0 and h <= 0:
                h = max(1, round(oh * (w / ow)))
            elif h > 0 and w <= 0:
                w = max(1, round(ow * (h / oh)))
            elif keep_aspect:
                ratio = min(w / ow, h / oh)
                w = max(1, round(ow * ratio))
                h = max(1, round(oh * ratio))
            resized = img.resize((w, h), Image.Resampling.LANCZOS)
            return _save_image(resized, output_path)

    # 3. 调整图片大小(按比例)
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def resize_by_ratio(
        image_path: str,
        output_path: str,
        scale: float = 0.5,
        scale_y: Optional[float] = None,
    ) -> str:
        sx = float(scale)
        sy = float(scale_y) if scale_y is not None else sx
        if sx <= 0 or sy <= 0:
            raise ValueError("scale must be > 0")
        with Image.open(image_path) as img:
            nw = max(1, round(img.width * sx))
            nh = max(1, round(img.height * sy))
            resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
            return _save_image(resized, output_path)

    # 4. 获取图片尺寸
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("dimensions", types="Dict")])
    def get_dimensions(image_path: str) -> Dict[str, Any]:
        with Image.open(image_path) as img:
            return {
                "width": img.width,
                "height": img.height,
                "mode": img.mode,
                "format": img.format or "",
            }

    # 5. 格式转换
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def convert_format(
        image_path: str,
        output_path: str,
        target_format: str = "",
        quality: int = 90,
    ) -> str:
        with Image.open(image_path) as img:
            fmt = str(target_format or "").strip().upper()
            if fmt == "JPG":
                fmt = "JPEG"
            kwargs: Dict[str, Any] = {}
            if fmt in ("JPEG", "WEBP") or os.path.splitext(output_path)[1].lower() in (".jpg", ".jpeg", ".webp"):
                kwargs["quality"] = max(1, min(100, int(quality)))
            return _save_image(img, output_path, fmt=fmt or None, **kwargs)

    # 6. 图片按尺寸切割
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("output_files", types="List")])
    def split_by_size(
        image_path: str,
        output_dir: str,
        tile_width: int,
        tile_height: int,
        prefix: str = "tile",
        ext: str = ".png",
    ) -> List[str]:
        tw, th = int(tile_width), int(tile_height)
        if tw <= 0 or th <= 0:
            raise ValueError("tile_width and tile_height must be positive")
        os.makedirs(output_dir, exist_ok=True)
        suffix = ext if ext.startswith(".") else f".{ext}"
        outputs: List[str] = []
        with Image.open(image_path) as img:
            row_idx = 0
            for y in range(0, img.height, th):
                col_idx = 0
                for x in range(0, img.width, tw):
                    box = (x, y, min(x + tw, img.width), min(y + th, img.height))
                    tile = img.crop(box)
                    out_file = os.path.join(output_dir, f"{prefix}_{row_idx}_{col_idx}{suffix}")
                    _save_image(tile, out_file)
                    outputs.append(out_file)
                    col_idx += 1
                row_idx += 1
        return outputs

    # 7. 图片裁剪
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def crop_image(
        image_path: str,
        output_path: str,
        left: int = 0,
        top: int = 0,
        right: Optional[int] = None,
        bottom: Optional[int] = None,
        width: Optional[int] = None,
        height: Optional[int] = None,
    ) -> str:
        with Image.open(image_path) as img:
            l = max(0, int(left))
            t = max(0, int(top))
            r = int(right) if right is not None else (l + int(width) if width is not None else img.width)
            b = int(bottom) if bottom is not None else (t + int(height) if height is not None else img.height)
            r = min(img.width, r)
            b = min(img.height, b)
            if r <= l or b <= t:
                raise ValueError(f"Invalid crop box: {(l, t, r, b)}")
            cropped = img.crop((l, t, r, b))
            return _save_image(cropped, output_path)

    # 8. 图片拼接
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def stitch_images(
        image_paths: Sequence[str],
        output_path: str,
        direction: str = "horizontal",
        spacing: int = 0,
        bg_color: Union[str, Sequence[int]] = "white",
    ) -> str:
        paths = list(image_paths or [])
        if not paths:
            raise ValueError("image_paths cannot be empty")
        imgs = [Image.open(p).convert("RGBA") for p in paths]
        try:
            sp = max(0, int(spacing))
            bg = _parse_color(bg_color) + (255,)
            vertical = str(direction or "horizontal").strip().lower() in ("vertical", "v", "纵向", "垂直")
            if vertical:
                w = max(i.width for i in imgs)
                h = sum(i.height for i in imgs) + sp * (len(imgs) - 1)
                canvas = Image.new("RGBA", (w, h), bg)
                y = 0
                for i in imgs:
                    canvas.paste(i, (0, y), i)
                    y += i.height + sp
            else:
                w = sum(i.width for i in imgs) + sp * (len(imgs) - 1)
                h = max(i.height for i in imgs)
                canvas = Image.new("RGBA", (w, h), bg)
                x = 0
                for i in imgs:
                    canvas.paste(i, (x, 0), i)
                    x += i.width + sp
            return _save_image(canvas, output_path)
        finally:
            for i in imgs:
                i.close()

    # 9. 图层叠加
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def overlay_layer(
        base_image_path: str,
        overlay_image_path: str,
        output_path: str,
        x: int = 0,
        y: int = 0,
        opacity: float = 1.0,
        scale: float = 1.0,
    ) -> str:
        with Image.open(base_image_path).convert("RGBA") as base, Image.open(overlay_image_path).convert("RGBA") as ov:
            if scale != 1.0 and scale > 0:
                ov = ov.resize((max(1, round(ov.width * scale)), max(1, round(ov.height * scale))), Image.Resampling.LANCZOS)
            op = max(0.0, min(1.0, float(opacity)))
            if op < 1.0:
                alpha = ov.split()[3].point(lambda p: int(p * op))
                ov.putalpha(alpha)
            layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
            layer.paste(ov, (int(x), int(y)), ov)
            merged = Image.alpha_composite(base, layer)
            return _save_image(merged, output_path)

    # 10. 等比切割图片
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("output_files", types="List")])
    def split_equal_grid(
        image_path: str,
        output_dir: str,
        rows: int = 2,
        cols: int = 2,
        prefix: str = "grid",
        ext: str = ".png",
    ) -> List[str]:
        r_cnt, c_cnt = int(rows), int(cols)
        if r_cnt <= 0 or c_cnt <= 0:
            raise ValueError("rows and cols must be positive")
        os.makedirs(output_dir, exist_ok=True)
        suffix = ext if ext.startswith(".") else f".{ext}"
        outputs: List[str] = []
        with Image.open(image_path) as img:
            for r in range(r_cnt):
                y0 = round(img.height * r / r_cnt)
                y1 = round(img.height * (r + 1) / r_cnt)
                for c in range(c_cnt):
                    x0 = round(img.width * c / c_cnt)
                    x1 = round(img.width * (c + 1) / c_cnt)
                    tile = img.crop((x0, y0, x1, y1))
                    out_file = os.path.join(output_dir, f"{prefix}_{r}_{c}{suffix}")
                    _save_image(tile, out_file)
                    outputs.append(out_file)
        return outputs

    # 11. 去除图片边框
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def trim_border(
        image_path: str,
        output_path: str,
        tolerance: int = 10,
        border_color: Optional[Union[str, Sequence[int]]] = None,
    ) -> str:
        with Image.open(image_path) as img:
            rgb = img.convert("RGB")
            ref_color = _parse_color(border_color) if border_color is not None else rgb.getpixel((0, 0))
            bg = Image.new("RGB", rgb.size, ref_color)
            diff = ImageChops.difference(rgb, bg).convert("L")
            tol = max(0, int(tolerance))
            mask = diff.point(lambda p: 255 if p > tol else 0)
            bbox = mask.getbbox()
            trimmed = img.crop(bbox) if bbox else img.copy()
            return _save_image(trimmed, output_path)

    # 12. 添加图片水印
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def add_image_watermark(
        image_path: str,
        watermark_path: str,
        output_path: str,
        position: str = "bottom_right",
        opacity: float = 0.5,
        scale: float = 0.25,
        margin: int = 16,
    ) -> str:
        with Image.open(image_path).convert("RGBA") as base, Image.open(watermark_path).convert("RGBA") as wm:
            if scale and float(scale) > 0:
                target_w = max(1, round(base.width * float(scale)))
                target_h = max(1, round(wm.height * (target_w / max(1, wm.width))))
                wm = wm.resize((target_w, target_h), Image.Resampling.LANCZOS)
            op = max(0.0, min(1.0, float(opacity)))
            alpha = wm.split()[3].point(lambda p: int(p * op))
            wm.putalpha(alpha)
            x, y = _calc_position(base.size, wm.size, position, margin=int(margin))
            layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
            layer.paste(wm, (x, y), wm)
            return _save_image(Image.alpha_composite(base, layer), output_path)

    # 13. 添加文字水印
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def add_text_watermark(
        image_path: str,
        text: str,
        output_path: str,
        position: str = "bottom_right",
        font_size: int = 24,
        color: Union[str, Sequence[int]] = "white",
        opacity: float = 0.6,
        margin: int = 16,
        font_path: str = "",
    ) -> str:
        with Image.open(image_path).convert("RGBA") as base:
            overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)
            font: Any
            if font_path and os.path.isfile(font_path):
                font = ImageFont.truetype(font_path, size=int(font_size))
            else:
                font = ImageFont.load_default()
            bbox = draw.textbbox((0, 0), str(text), font=font)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            x, y = _calc_position(base.size, (tw, th), position, margin=int(margin))
            rgb = _parse_color(color)
            a = int(max(0.0, min(1.0, float(opacity))) * 255)
            draw.text((x, y), str(text), fill=rgb + (a,), font=font)
            return _save_image(Image.alpha_composite(base, overlay), output_path)

    # 14. 调整图片 DPI
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def set_dpi(
        image_path: str,
        output_path: str,
        dpi_x: int = 300,
        dpi_y: Optional[int] = None,
    ) -> str:
        dx = max(1, int(dpi_x))
        dy = max(1, int(dpi_y)) if dpi_y is not None else dx
        with Image.open(image_path) as img:
            return _save_image(img, output_path, dpi=(dx, dy))

    # 15. 图片相似度
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def compare_similarity(
        image_path_a: str,
        image_path_b: str,
    ) -> Dict[str, Any]:
        with Image.open(image_path_a).convert("RGB") as a, Image.open(image_path_b).convert("RGB") as b:
            # 1) Average hash (8x8)
            ga = list(a.convert("L").resize((8, 8), Image.Resampling.LANCZOS).getdata())
            gb = list(b.convert("L").resize((8, 8), Image.Resampling.LANCZOS).getdata())
            ma, mb = sum(ga) / len(ga), sum(gb) / len(gb)
            ha = [1 if p >= ma else 0 for p in ga]
            hb = [1 if p >= mb else 0 for p in gb]
            ahash_sim = sum(1 for x, y in zip(ha, hb) if x == y) / len(ha)

            # 2) Normalized pixel RMSE on 64x64 thumbnails
            ta = list(a.resize((64, 64), Image.Resampling.LANCZOS).getdata())
            tb = list(b.resize((64, 64), Image.Resampling.LANCZOS).getdata())
            sq_err = 0.0
            for pa, pb in zip(ta, tb):
                sq_err += (pa[0] - pb[0]) ** 2 + (pa[1] - pb[1]) ** 2 + (pa[2] - pb[2]) ** 2
            rmse = math.sqrt(sq_err / (len(ta) * 3))
            pixel_sim = max(0.0, 1.0 - rmse / 255.0)

            combined = round(0.4 * ahash_sim + 0.6 * pixel_sim, 6)
            return {
                "similarity": combined,
                "ahash_similarity": round(ahash_sim, 6),
                "pixel_similarity": round(pixel_sim, 6),
            }

    # 16. 保存剪贴板图片
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def save_clipboard_image(
        output_path: str,
        _clipboard_grabber: Optional[Callable[[], Any]] = None,
    ) -> str:
        if _clipboard_grabber is not None:
            grabbed = _clipboard_grabber()
        else:
            from PIL import ImageGrab

            grabbed = ImageGrab.grabclipboard()
        if isinstance(grabbed, Image.Image):
            return _save_image(grabbed, output_path)
        if isinstance(grabbed, list) and grabbed and isinstance(grabbed[0], str) and os.path.isfile(grabbed[0]):
            with Image.open(grabbed[0]) as img:
                return _save_image(img, output_path)
        raise RuntimeError("No image found in clipboard")

    # 17. 压缩图片
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def compress_image(
        image_path: str,
        output_path: str,
        quality: int = 75,
        max_size_kb: int = 0,
    ) -> Dict[str, Any]:
        orig_size = os.path.getsize(image_path)
        with Image.open(image_path) as img:
            ext = os.path.splitext(output_path)[1].lower()
            fmt = "JPEG" if ext in (".jpg", ".jpeg") else ("WEBP" if ext == ".webp" else "PNG")
            q = max(10, min(95, int(quality)))
            if max_size_kb and int(max_size_kb) > 0 and fmt in ("JPEG", "WEBP"):
                target_bytes = int(max_size_kb) * 1024
                rgb = img.convert("RGB") if fmt == "JPEG" else img
                best_bytes: Optional[bytes] = None
                while q >= 10:
                    buf = io.BytesIO()
                    rgb.save(buf, format=fmt, quality=q, optimize=True)
                    data = buf.getvalue()
                    best_bytes = data
                    if len(data) <= target_bytes:
                        break
                    q -= 10
                _ensure_parent(output_path)
                with open(output_path, "wb") as f:
                    f.write(best_bytes or b"")
            else:
                save_kwargs: Dict[str, Any] = {"optimize": True}
                if fmt in ("JPEG", "WEBP"):
                    save_kwargs["quality"] = q
                _save_image(img, output_path, fmt=fmt, **save_kwargs)
        new_size = os.path.getsize(output_path)
        return {
            "output_path": output_path,
            "original_bytes": orig_size,
            "compressed_bytes": new_size,
            "ratio": round(new_size / max(1, orig_size), 4),
        }

    # 18. 调整图片透明度
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def adjust_opacity(
        image_path: str,
        output_path: str,
        opacity: float = 0.5,
    ) -> str:
        op = max(0.0, min(1.0, float(opacity)))
        with Image.open(image_path).convert("RGBA") as img:
            alpha = img.split()[3].point(lambda p: int(p * op))
            img.putalpha(alpha)
            return _save_image(img, output_path, fmt="PNG")

    # 19. 更正扩展名
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def fix_extension(
        image_path: str,
        in_place: bool = True,
        output_dir: str = "",
    ) -> Dict[str, Any]:
        with Image.open(image_path) as img:
            real_fmt = (img.format or "").upper()
        expected_ext = _FORMAT_EXT_MAP.get(real_fmt, f".{real_fmt.lower()}" if real_fmt else "")
        if not expected_ext:
            raise ValueError(f"Unable to detect image format for: {image_path}")
        root, cur_ext = os.path.splitext(image_path)
        if cur_ext.lower() == expected_ext or (real_fmt == "JPEG" and cur_ext.lower() in (".jpg", ".jpeg")):
            return {"changed": False, "path": image_path, "format": real_fmt}
        if output_dir:
            os.makedirs(output_dir, exist_ok=True)
            new_path = os.path.join(output_dir, os.path.splitext(os.path.basename(image_path))[0] + expected_ext)
        else:
            new_path = root + expected_ext
        if in_place and not output_dir:
            os.replace(image_path, new_path)
        else:
            shutil.copy2(image_path, new_path)
        return {"changed": True, "path": new_path, "format": real_fmt}

    # 20. 彩图转线稿
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def color_to_sketch(
        image_path: str,
        output_path: str,
        blur_radius: float = 5.0,
    ) -> str:
        with Image.open(image_path) as img:
            gray = img.convert("L")
            inverted = ImageOps.invert(gray)
            blurred = inverted.filter(ImageFilter.GaussianBlur(radius=max(0.5, float(blur_radius))))
            # Color dodge: min(255, gray * 255 / max(1, 255 - blurred))
            g_data = list(gray.getdata())
            b_data = list(blurred.getdata())
            out_data = [
                255 if bv >= 255 else min(255, int(gv * 255 / max(1, 255 - bv)))
                for gv, bv in zip(g_data, b_data)
            ]
            sketch = Image.new("L", gray.size)
            sketch.putdata(out_data)
            return _save_image(sketch, output_path)

    # 21. 证件照换底色
    @staticmethod
    @atomicMg.atomic("ImageExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def replace_id_photo_bg(
        image_path: str,
        output_path: str,
        new_bg_color: Union[str, Sequence[int]] = "blue",
        tolerance: int = 45,
        source_bg_color: Optional[Union[str, Sequence[int]]] = None,
    ) -> str:
        target_rgb = _parse_color(new_bg_color, default=(67, 142, 219))
        tol = max(0, int(tolerance))
        with Image.open(image_path).convert("RGB") as img:
            w, h = img.size
            px = img.load()
            ref = _parse_color(source_bg_color) if source_bg_color is not None else px[0, 0]

            def _is_bg(rgb: Tuple[int, int, int]) -> bool:
                return (
                    abs(rgb[0] - ref[0]) <= tol
                    and abs(rgb[1] - ref[1]) <= tol
                    and abs(rgb[2] - ref[2]) <= tol
                )

            # Flood-fill from all 4 edges so interior foreground pixels of similar color stay intact
            visited = [[False] * w for _ in range(h)]
            q: deque[Tuple[int, int]] = deque()
            for x in range(w):
                for y in (0, h - 1):
                    if not visited[y][x] and _is_bg(px[x, y]):
                        visited[y][x] = True
                        q.append((x, y))
            for y in range(h):
                for x in (0, w - 1):
                    if not visited[y][x] and _is_bg(px[x, y]):
                        visited[y][x] = True
                        q.append((x, y))

            while q:
                cx, cy = q.popleft()
                px[cx, cy] = target_rgb
                for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
                    if 0 <= nx < w and 0 <= ny < h and not visited[ny][nx] and _is_bg(px[nx, ny]):
                        visited[ny][nx] = True
                        q.append((nx, ny))

            return _save_image(img, output_path)
