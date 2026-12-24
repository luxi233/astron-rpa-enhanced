"""Local pixel color picking, multi-point color matching, and color region detection."""

from __future__ import annotations

import operator
from collections import deque
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel
from astronverse.actionlib.atomic import atomicMg


def parse_hex_color(hex_color: str) -> tuple[int, int, int]:
    """Convert ``#RRGGBB`` or ``RRGGBB`` to an ``(R, G, B)`` tuple."""
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) != 6:
        raise ValueError(f"Invalid hex color '{hex_color}'; expected '#RRGGBB'.")
    return int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)


def format_hex_color(rgb: tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def _load_rgb_pixels(image_path: str) -> tuple[int, int, Any]:
    """Load an image as RGB pixel matrix using Pillow (or OpenCV fallback)."""
    path = Path(image_path)
    if not path.is_file():
        raise FileNotFoundError(f"Image file not found: {image_path}")
    from PIL import Image

    with Image.open(path) as img:
        rgb = img.convert("RGB")
        return rgb.width, rgb.height, rgb.load()


def _color_matches(actual: tuple[int, int, int], target: tuple[int, int, int], tolerance: int) -> bool:
    return (
        abs(actual[0] - target[0]) <= tolerance
        and abs(actual[1] - target[1]) <= tolerance
        and abs(actual[2] - target[2]) <= tolerance
    )


def _clamp_region(
    width: int,
    height: int,
    region: tuple[int, int, int, int] | list[int] | None,
) -> tuple[int, int, int, int]:
    if not region:
        return 0, 0, width, height
    x, y, w, h = (int(region[0]), int(region[1]), int(region[2]), int(region[3]))
    x0 = max(0, min(x, width))
    y0 = max(0, min(y, height))
    x1 = max(x0, min(x + w, width))
    y1 = max(y0, min(y + h, height))
    return x0, y0, x1, y1


class ColorVision:
    """Atomic color-based visual automation operations (offline, cross-platform)."""

    @staticmethod
    @atomicMg.atomic(
        "ColorVision",
        inputList=[
            atomicMg.param(
                "image_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
            ),
            atomicMg.param("x", types="Int"),
            atomicMg.param("y", types="Int"),
        ],
        outputList=[atomicMg.param("pixel_color", types="Dict")],
    )
    def get_pixel_color(image_path: str, x: int, y: int) -> dict[str, Any]:
        """Read RGB and hex color value at coordinate ``(x, y)``."""
        width, height, pixels = _load_rgb_pixels(image_path)
        if not (0 <= x < width and 0 <= y < height):
            raise ValueError(f"Coordinate ({x}, {y}) out of bounds for {width}x{height} image.")
        r, g, b = pixels[x, y][:3]
        return {"x": x, "y": y, "rgb": [r, g, b], "hex": format_hex_color((r, g, b))}

    @staticmethod
    @atomicMg.atomic(
        "ColorVision",
        inputList=[
            atomicMg.param(
                "image_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
            ),
            atomicMg.param(
                "target_hex", types="Str", formType=AtomicFormTypeMeta(AtomicFormType.INPUT_VARIABLE_COLOR.value)
            ),
            atomicMg.param("tolerance", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("region", types="List", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("found_point", types="Dict")],
    )
    def find_color(
        image_path: str,
        target_hex: str,
        tolerance: int = 10,
        region: list[int] | None = None,
    ) -> dict[str, Any] | None:
        """Find the first pixel matching ``target_hex`` within ``tolerance``."""
        width, height, pixels = _load_rgb_pixels(image_path)
        target = parse_hex_color(target_hex)
        x0, y0, x1, y1 = _clamp_region(width, height, region)
        for py in range(y0, y1):
            for px in range(x0, x1):
                actual = pixels[px, py][:3]
                if _color_matches(actual, target, tolerance):
                    return {"x": px, "y": py, "rgb": list(actual), "hex": format_hex_color(actual)}
        return None

    @staticmethod
    @atomicMg.atomic(
        "ColorVision",
        inputList=[
            atomicMg.param(
                "image_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
            ),
            atomicMg.param(
                "first_hex", types="Str", formType=AtomicFormTypeMeta(AtomicFormType.INPUT_VARIABLE_COLOR.value)
            ),
            atomicMg.param("offsets", types="List"),
            atomicMg.param("tolerance", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("region", types="List", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("found_anchor", types="Dict")],
    )
    def find_multi_color(
        image_path: str,
        first_hex: str,
        offsets: list[list[Any]],
        tolerance: int = 10,
        region: list[int] | None = None,
    ) -> dict[str, Any] | None:
        """Match an anchor color plus relative ``[dx, dy, hex]`` feature offsets."""
        width, height, pixels = _load_rgb_pixels(image_path)
        first_rgb = parse_hex_color(first_hex)
        parsed_offsets = [(int(item[0]), int(item[1]), parse_hex_color(str(item[2]))) for item in offsets]
        x0, y0, x1, y1 = _clamp_region(width, height, region)

        for py in range(y0, y1):
            for px in range(x0, x1):
                if not _color_matches(pixels[px, py][:3], first_rgb, tolerance):
                    continue
                matched_all = True
                for dx, dy, exp_rgb in parsed_offsets:
                    nx, ny = px + dx, py + dy
                    if not (0 <= nx < width and 0 <= ny < height):
                        matched_all = False
                        break
                    if not _color_matches(pixels[nx, ny][:3], exp_rgb, tolerance):
                        matched_all = False
                        break
                if matched_all:
                    return {"x": px, "y": py, "hex": format_hex_color(pixels[px, py][:3])}
        return None

    @staticmethod
    @atomicMg.atomic(
        "ColorVision",
        inputList=[
            atomicMg.param(
                "image_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
            ),
            atomicMg.param(
                "target_hex", types="Str", formType=AtomicFormTypeMeta(AtomicFormType.INPUT_VARIABLE_COLOR.value)
            ),
            atomicMg.param("tolerance", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("min_area", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("region", types="List", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("color_regions", types="List")],
    )
    def find_color_regions(
        image_path: str,
        target_hex: str,
        tolerance: int = 15,
        min_area: int = 20,
        region: list[int] | None = None,
    ) -> list[dict[str, Any]]:
        """Detect connected rectangular color blobs above ``min_area`` pixels."""
        width, height, pixels = _load_rgb_pixels(image_path)
        target = parse_hex_color(target_hex)
        x0, y0, x1, y1 = _clamp_region(width, height, region)

        visited = bytearray((x1 - x0) * (y1 - y0))
        rw = x1 - x0
        regions: list[dict[str, Any]] = []

        for py in range(y0, y1):
            for px in range(x0, x1):
                idx = (py - y0) * rw + (px - x0)
                if visited[idx]:
                    continue
                if not _color_matches(pixels[px, py][:3], target, tolerance):
                    continue
                # Flood fill 4-connected region
                queue: deque[tuple[int, int]] = deque([(px, py)])
                visited[idx] = 1
                min_x = max_x = px
                min_y = max_y = py
                area = 0
                while queue:
                    cx, cy = queue.popleft()
                    area += 1
                    if cx < min_x:
                        min_x = cx
                    if cx > max_x:
                        max_x = cx
                    if cy < min_y:
                        min_y = cy
                    if cy > max_y:
                        max_y = cy
                    for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                        if x0 <= nx < x1 and y0 <= ny < y1:
                            nidx = (ny - y0) * rw + (nx - x0)
                            if not visited[nidx] and _color_matches(pixels[nx, ny][:3], target, tolerance):
                                visited[nidx] = 1
                                queue.append((nx, ny))
                if area >= min_area:
                    bw = max_x - min_x + 1
                    bh = max_y - min_y + 1
                    regions.append(
                        {
                            "x": min_x,
                            "y": min_y,
                            "width": bw,
                            "height": bh,
                            "area": area,
                            "center_x": min_x + bw // 2,
                            "center_y": min_y + bh // 2,
                        }
                    )
        regions.sort(key=operator.itemgetter("area"), reverse=True)
        return regions
