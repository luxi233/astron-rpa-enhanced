"""Android ADB & UIAutomator mobile automation atomics for AstronRPA."""

from __future__ import annotations

import fnmatch
import posixpath
import re
import shlex
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from astronverse.actionlib import (
    AtomicFormType,
    AtomicFormTypeMeta,
    AtomicLevel,
    AtomicOption,
    DynamicsItem,
)
from astronverse.actionlib.atomic import atomicMg

_BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")

_INPUT_FORM = AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
_TEXTAREA_FORM = AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value)
_RESULT_FORM = AtomicFormTypeMeta(type=AtomicFormType.RESULT.value)
_SWITCH_FORM = AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value)
_SELECT_FORM = AtomicFormTypeMeta(type=AtomicFormType.SELECT.value)
_PASSWORD_FORM = AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
_ADB_PATH_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"file_type": "file"},
)
_IMAGE_FILE_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
)
_ANY_FILE_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"file_type": "file"},
)
_APK_FILE_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"file_type": "file", "filters": [".apk"]},
)

_ORIENTATION_OPTIONS = [
    AtomicOption(label="竖屏 (0°)", value="portrait"),
    AtomicOption(label="横屏 (90°)", value="landscape"),
    AtomicOption(label="倒置竖屏 (180°)", value="reverse_portrait"),
    AtomicOption(label="倒置横屏 (270°)", value="reverse_landscape"),
]
_LOCK_ACTION_OPTIONS = [
    AtomicOption(label="锁定屏幕", value="lock"),
    AtomicOption(label="解锁屏幕", value="unlock"),
]
_ELEMENT_ATTR_OPTIONS = [
    AtomicOption(label="全部属性", value=""),
    AtomicOption(label="文本内容 (text)", value="text"),
    AtomicOption(label="无障碍描述 (content_desc)", value="content_desc"),
    AtomicOption(label="资源 ID (resource_id)", value="resource_id"),
    AtomicOption(label="控件类名 (class_name)", value="class_name"),
    AtomicOption(label="边界字符串 (bounds)", value="bounds"),
    AtomicOption(label="边界坐标 (bbox)", value="bbox"),
    AtomicOption(label="中心点坐标 (center)", value="center"),
    AtomicOption(label="是否可点击 (clickable)", value="clickable"),
    AtomicOption(label="是否可用 (enabled)", value="enabled"),
]
_SWIPE_DIRECTION_OPTIONS = [
    AtomicOption(label="向上滑动 (自下而上)", value="up"),
    AtomicOption(label="向下滑动 (自上而下)", value="down"),
    AtomicOption(label="向左滑动 (自右而左)", value="left"),
    AtomicOption(label="向右滑动 (自左而右)", value="right"),
]
_CLICK_TYPE_OPTIONS = [
    AtomicOption(label="单击", value="single"),
    AtomicOption(label="双击", value="double"),
    AtomicOption(label="长按", value="long_press"),
]
_STITCH_ALGORITHM_OPTIONS = [
    AtomicOption(label="智能重叠拼接 (推荐)", value="0"),
    AtomicOption(label="高精度行特征拼接", value="1"),
    AtomicOption(label="固定比例裁剪拼接", value="2"),
]


def _run_adb(
    args: list[str],
    adb_path: str = "adb",
    serial: str = "",
    timeout: int = 30,
    check: bool = True,
) -> subprocess.CompletedProcess:
    cmd = [adb_path]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=check)


def parse_adb_devices(output: str) -> list[dict[str, str]]:
    """Parse ``adb devices -l`` output into structured device records."""
    devices: list[dict[str, str]] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        rec: dict[str, str] = {"serial": parts[0], "state": parts[1]}
        for tok in parts[2:]:
            if ":" in tok:
                k, v = tok.split(":", 1)
                rec[k] = v
        devices.append(rec)
    return devices


def _elem_to_node_dict(elem: Any) -> dict[str, Any]:
    bounds_raw = elem.attrib.get("bounds", "")
    m = _BOUNDS_RE.search(bounds_raw)
    bbox: list[int] | None = None
    center: list[int] | None = None
    if m:
        x1, y1, x2, y2 = (int(m.group(i)) for i in range(1, 5))
        bbox = [x1, y1, x2 - x1, y2 - y1]
        center = [(x1 + x2) // 2, (y1 + y2) // 2]
    return {
        "text": elem.attrib.get("text", ""),
        "content_desc": elem.attrib.get("content-desc", ""),
        "resource_id": elem.attrib.get("resource-id", ""),
        "class_name": elem.attrib.get("class", ""),
        "clickable": elem.attrib.get("clickable", "false") == "true",
        "enabled": elem.attrib.get("enabled", "true") == "true",
        "bounds": bounds_raw,
        "bbox": bbox,
        "center": center,
    }


def parse_ui_hierarchy_xml(xml_text: str) -> list[dict[str, Any]]:
    """Parse Android ``uiautomator dump`` XML into flat UI nodes with bounding-box centers."""
    if not xml_text or not xml_text.strip():
        return []
    root = ET.fromstring(xml_text)
    return [_elem_to_node_dict(elem) for elem in root.iter("node")]


def _dump_ui_hierarchy_xml(serial: str, adb_path: str = "adb") -> str:
    _run_adb(["shell", "uiautomator", "dump", "/sdcard/astron_ui.xml"], adb_path=adb_path, serial=serial)
    proc = _run_adb(["shell", "cat", "/sdcard/astron_ui.xml"], adb_path=adb_path, serial=serial)
    return proc.stdout or ""


def _normalize_swipe_direction(direction: str) -> str:
    raw = str(direction or "up").strip().lower()
    mapping = {
        "up": "up",
        "上": "up",
        "向上": "up",
        "down": "down",
        "下": "down",
        "向下": "down",
        "left": "left",
        "左": "left",
        "向左": "left",
        "right": "right",
        "右": "right",
        "向右": "right",
    }
    if raw not in mapping:
        raise ValueError(f"Unsupported swipe direction '{direction}'. Expected up/down/left/right or 上/下/左/右.")
    return mapping[raw]


def _get_screen_size(serial: str, adb_path: str = "adb") -> tuple[int, int]:
    try:
        wm = _run_adb(["shell", "wm", "size"], adb_path=adb_path, serial=serial)
        m = re.search(r"(\d+)x(\d+)", wm.stdout or "")
        if m:
            return int(m.group(1)), int(m.group(2))
    except Exception:
        pass
    return 1080, 1920


def _extract_occlusion_bboxes(occlusion_elements: list[Any] | None) -> list[tuple[int, int, int, int]]:
    bboxes: list[tuple[int, int, int, int]] = []
    if not occlusion_elements:
        return bboxes
    for item in occlusion_elements:
        if isinstance(item, dict):
            bbox = item.get("bbox")
            if bbox and len(bbox) == 4:
                x, y, w, h = (int(v) for v in bbox)
                bboxes.append((x, y, x + w, y + h))
            elif item.get("bounds"):
                m = _BOUNDS_RE.search(str(item["bounds"]))
                if m:
                    bboxes.append((int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))))
        elif isinstance(item, (list, tuple)) and len(item) == 4:
            x, y, w, h = (int(v) for v in item)
            bboxes.append((x, y, x + w, y + h))
    return bboxes


def _compute_safe_swipe_coords(
    width: int,
    height: int,
    direction: str,
    occlusion_elements: list[Any] | None = None,
) -> tuple[int, int, int, int]:
    """Compute swipe ``(x1, y1, x2, y2)`` avoiding any top/bottom/side occlusion regions."""
    dir_norm = _normalize_swipe_direction(direction)
    min_x, max_x = int(width * 0.15), int(width * 0.85)
    min_y, max_y = int(height * 0.20), int(height * 0.80)

    mid_x = width // 2
    mid_y = height // 2
    for ox1, oy1, ox2, oy2 in _extract_occlusion_bboxes(occlusion_elements):
        if dir_norm in ("up", "down"):
            if oy2 <= mid_y:
                min_y = max(min_y, oy2 + 12)
            elif oy1 >= mid_y:
                max_y = min(max_y, oy1 - 12)
        else:
            if ox2 <= mid_x:
                min_x = max(min_x, ox2 + 12)
            elif ox1 >= mid_x:
                max_x = min(max_x, ox1 - 12)

    if max_y - min_y < 40:
        min_y, max_y = int(height * 0.25), int(height * 0.75)
    if max_x - min_x < 40:
        min_x, max_x = int(width * 0.20), int(width * 0.80)

    if dir_norm == "up":
        return mid_x, max_y, mid_x, min_y
    if dir_norm == "down":
        return mid_x, min_y, mid_x, max_y
    if dir_norm == "left":
        return max_x, mid_y, min_x, mid_y
    return min_x, mid_y, max_x, mid_y


def _match_xpath_predicate_atom(elem: Any, atom: str) -> bool:
    expr = atom.strip()
    if not expr:
        return True
    if expr.startswith("not(") and expr.endswith(")"):
        return not _match_xpath_predicate_atom(elem, expr[4:-1])

    m_contains = re.match(r"^contains\(\s*@([\w\-:]+)\s*,\s*(['\"])(.*?)\2\s*\)$", expr)
    if m_contains:
        attr_val = elem.attrib.get(m_contains.group(1), "")
        return m_contains.group(3) in attr_val

    m_starts = re.match(r"^starts-with\(\s*@([\w\-:]+)\s*,\s*(['\"])(.*?)\2\s*\)$", expr)
    if m_starts:
        attr_val = elem.attrib.get(m_starts.group(1), "")
        return attr_val.startswith(m_starts.group(3))

    m_eq = re.match(r"^@([\w\-:]+)\s*(=|!=)\s*(['\"])(.*?)\3$", expr)
    if m_eq:
        attr_val = elem.attrib.get(m_eq.group(1), "")
        return (attr_val == m_eq.group(4)) if m_eq.group(2) == "=" else (attr_val != m_eq.group(4))

    m_exists = re.match(r"^@([\w\-:]+)$", expr)
    if m_exists:
        return m_exists.group(1) in elem.attrib

    return False


def _match_xpath_predicate(elem: Any, predicate: str) -> bool:
    or_parts = re.split(r"\s+or\s+", predicate.strip())
    for or_part in or_parts:
        and_parts = re.split(r"\s+and\s+", or_part.strip())
        if all(_match_xpath_predicate_atom(elem, atom) for atom in and_parts):
            return True
    return False


def evaluate_ui_xpath(xml_text: str, xpath: str) -> list[dict[str, Any]]:
    """Evaluate an Android UIAutomator XPath expression against hierarchy XML."""
    expr = str(xpath or "").strip()
    if not xml_text or not xml_text.strip() or not expr:
        return []

    try:
        from lxml import etree as lxml_etree  # type: ignore

        root = lxml_etree.fromstring(xml_text.encode("utf-8"))
        # Android UIAutomator XML uses <node class="android.widget.TextView" .../>.
        # If user writes //android.widget.TextView[...], rewrite tag to node[@class='...'].
        normalized_expr = re.sub(
            r"(//|/)([A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)+)",
            lambda m: f"{m.group(1)}node[@class='{m.group(2)}']",
            expr,
        )
        matched = root.xpath(normalized_expr)
        return [_elem_to_node_dict(e) for e in matched if hasattr(e, "attrib")]
    except Exception:
        pass

    root = ET.fromstring(xml_text)
    # Fallback pure-Python evaluator for standard //node[...] / //*[...] / //ClassName[...]
    clean = expr
    if clean.startswith("(") and clean.endswith(")"):
        clean = clean[1:-1].strip()
    m_step = re.match(r"^/{1,2}([\w.*\-]+)((?:\[[^\]]+\])*)$", clean)
    if not m_step:
        return []
    tag_or_class = m_step.group(1)
    pred_block = m_step.group(2) or ""
    predicates = re.findall(r"\[([^\]]+)\]", pred_block)

    candidates: list[Any] = []
    for elem in root.iter("node"):
        if tag_or_class not in ("*", "node"):
            if elem.attrib.get("class", "") != tag_or_class and elem.tag != tag_or_class:
                continue
        candidates.append(elem)

    for pred in predicates:
        pred_s = pred.strip()
        if pred_s.isdigit():
            idx = int(pred_s) - 1
            candidates = [candidates[idx]] if 0 <= idx < len(candidates) else []
        else:
            candidates = [e for e in candidates if _match_xpath_predicate(e, pred_s)]

    return [_elem_to_node_dict(e) for e in candidates]


def _node_fingerprint(node: dict[str, Any]) -> tuple[Any, ...]:
    text = str(node.get("text") or "")
    desc = str(node.get("content_desc") or "")
    rid = str(node.get("resource_id") or "")
    cls = str(node.get("class_name") or "")
    if text or desc or rid:
        return (text, desc, rid, cls)
    return (text, desc, rid, cls, str(node.get("bounds") or ""))


def _stitch_vertical_images(images: list[Any], algorithm: int = 0) -> Any:
    """Stitch sequential vertical mobile screenshots into one long RGB image."""
    from PIL import Image

    if not images:
        raise ValueError("No screenshots captured to stitch.")
    rgb_frames = [img.convert("RGB") for img in images]
    if len(rgb_frames) == 1:
        return rgb_frames[0]

    width = rgb_frames[0].size[0]
    alg = int(algorithm)

    try:
        import numpy as np
    except Exception:
        np = None

    stitched = rgb_frames[0]
    for nxt in rgb_frames[1:]:
        if nxt.size[0] != width:
            nxt = nxt.resize((width, int(nxt.size[1] * width / max(1, nxt.size[0]))))

        prev_h = stitched.size[1]
        nxt_h = nxt.size[1]
        header_skip = max(0, int(nxt_h * 0.10))
        footer_skip = max(0, int(nxt_h * 0.10))

        if alg == 2 or np is None:
            crop_top = min(nxt_h - 1, max(header_skip, int(nxt_h * 0.20)))
            append_part = nxt.crop((0, crop_top, width, nxt_h))
        else:
            # Template-match a horizontal strip near the bottom of `stitched` (above fixed footer)
            # against the upper/middle region of `nxt` (below fixed status/header bar).
            strip_h = max(16, min(48, int(nxt_h * (0.08 if alg == 1 else 0.05))))
            prev_anchor_y = max(0, prev_h - footer_skip - strip_h)
            prev_arr = np.asarray(stitched, dtype=np.int16)
            nxt_arr = np.asarray(nxt, dtype=np.int16)

            step_x = 1 if alg == 1 else max(1, width // 120)
            template = prev_arr[prev_anchor_y : prev_anchor_y + strip_h, ::step_x, :]

            search_start = header_skip
            search_end = max(search_start + 1, nxt_h - footer_skip - strip_h)
            best_y = None
            best_score = float("inf")
            step_y = 1 if alg == 1 else 2

            for cand_y in range(search_start, search_end, step_y):
                window = nxt_arr[cand_y : cand_y + strip_h, ::step_x, :]
                score = float(np.mean(np.abs(window - template)))
                if score < best_score:
                    best_score = score
                    best_y = cand_y

            if best_y is not None and best_score <= (18.0 if alg == 1 else 22.0):
                # Keep `stitched` up to `prev_anchor_y`, then append `nxt` starting from `best_y`
                stitched = stitched.crop((0, 0, width, prev_anchor_y))
                append_part = nxt.crop((0, best_y, width, nxt_h))
            else:
                crop_top = min(nxt_h - 1, max(header_skip, int(nxt_h * 0.15)))
                append_part = nxt.crop((0, crop_top, width, nxt_h))

        combined = Image.new("RGB", (width, stitched.size[1] + append_part.size[1]))
        combined.paste(stitched, (0, 0))
        combined.paste(append_part, (0, stitched.size[1]))
        stitched = combined

    return stitched


class MobileDevice:
    """Android ADB & UIAutomator mobile automation atomics."""

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[atomicMg.param("adb_path", types="Str", required=False)],
        outputList=[atomicMg.param("devices", types="List")],
    )
    def list_devices(adb_path: str = "adb") -> list[dict[str, str]]:
        """List connected Android devices via ``adb devices -l``."""
        proc = _run_adb(["devices", "-l"], adb_path=adb_path)
        return parse_adb_devices(proc.stdout)

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str"),
            atomicMg.param("package_name", types="Str"),
            atomicMg.param("activity", types="Str", required=False),
            atomicMg.param("adb_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("started", types="Bool")],
    )
    def start_app(
        serial: str,
        package_name: str,
        activity: str = "",
        adb_path: str = "adb",
    ) -> bool:
        """Launch an Android application by package name (and optional activity)."""
        if activity:
            _run_adb(["shell", "am", "start", "-n", f"{package_name}/{activity}"], adb_path=adb_path, serial=serial)
        else:
            _run_adb(
                ["shell", "monkey", "-p", package_name, "-c", "android.intent.category.LAUNCHER", "1"],
                adb_path=adb_path,
                serial=serial,
            )
        return True

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str"),
            atomicMg.param("package_name", types="Str"),
            atomicMg.param("adb_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("stopped", types="Bool")],
    )
    def stop_app(serial: str, package_name: str, adb_path: str = "adb") -> bool:
        """Force-stop an Android application."""
        _run_adb(["shell", "am", "force-stop", package_name], adb_path=adb_path, serial=serial)
        return True

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str"),
            atomicMg.param("x", types="Int"),
            atomicMg.param("y", types="Int"),
            atomicMg.param("adb_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("tapped", types="Bool")],
    )
    def tap(serial: str, x: int, y: int, adb_path: str = "adb") -> bool:
        """Tap screen coordinates ``(x, y)`` on an Android device."""
        _run_adb(["shell", "input", "tap", str(int(x)), str(int(y))], adb_path=adb_path, serial=serial)
        return True

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str"),
            atomicMg.param("x1", types="Int"),
            atomicMg.param("y1", types="Int"),
            atomicMg.param("x2", types="Int"),
            atomicMg.param("y2", types="Int"),
            atomicMg.param("duration_ms", types="Int", required=False),
            atomicMg.param("adb_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("swiped", types="Bool")],
    )
    def swipe(
        serial: str,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        duration_ms: int = 300,
        adb_path: str = "adb",
    ) -> bool:
        """Swipe from ``(x1, y1)`` to ``(x2, y2)`` over ``duration_ms`` milliseconds."""
        _run_adb(
            ["shell", "input", "swipe", str(int(x1)), str(int(y1)), str(int(x2)), str(int(y2)), str(int(duration_ms))],
            adb_path=adb_path,
            serial=serial,
        )
        return True

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str"),
            atomicMg.param("text", types="Str"),
            atomicMg.param("adb_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("typed", types="Bool")],
    )
    def input_text(serial: str, text: str, adb_path: str = "adb") -> bool:
        """Type text into the currently focused Android input control."""
        escaped = text.replace(" ", "%s")
        _run_adb(["shell", "input", "text", escaped], adb_path=adb_path, serial=serial)
        return True

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str"),
            atomicMg.param("keycode", types="Str"),
            atomicMg.param("adb_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("sent", types="Bool")],
    )
    def press_key(serial: str, keycode: str, adb_path: str = "adb") -> bool:
        """Send an Android keyevent (e.g. ``KEYCODE_HOME``, ``KEYCODE_BACK``, ``66``)."""
        _run_adb(["shell", "input", "keyevent", str(keycode)], adb_path=adb_path, serial=serial)
        return True

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str"),
            atomicMg.param("output_path", types="Str"),
            atomicMg.param("adb_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("saved_path", types="Str")],
    )
    def take_screenshot(serial: str, output_path: str, adb_path: str = "adb") -> str:
        """Capture a PNG screenshot from the Android device to ``output_path``."""
        target = Path(output_path).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        cmd = [adb_path]
        if serial:
            cmd.extend(["-s", serial])
        cmd.extend(["exec-out", "screencap", "-p"])
        proc = subprocess.run(cmd, capture_output=True, timeout=30, check=True)
        target.write_bytes(proc.stdout)
        return str(target)

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str"),
            atomicMg.param("adb_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("nodes", types="List")],
    )
    def dump_ui_hierarchy(serial: str, adb_path: str = "adb") -> list[dict[str, Any]]:
        """Dump and parse the current Android screen UI hierarchy via ``uiautomator``."""
        _run_adb(["shell", "uiautomator", "dump", "/sdcard/astron_ui.xml"], adb_path=adb_path, serial=serial)
        proc = _run_adb(["shell", "cat", "/sdcard/astron_ui.xml"], adb_path=adb_path, serial=serial)
        return parse_ui_hierarchy_xml(proc.stdout)

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str"),
            atomicMg.param("text", types="Str"),
            atomicMg.param("exact", types="Bool", required=False),
            atomicMg.param("adb_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("match", types="Dict")],
    )
    def tap_element_by_text(
        serial: str,
        text: str,
        exact: bool = False,
        adb_path: str = "adb",
    ) -> dict[str, Any]:
        """Locate an Android UI node by text/content-desc and tap its center coordinates."""
        nodes = MobileDevice.dump_ui_hierarchy(serial=serial, adb_path=adb_path)
        needle = text.strip()
        for node in nodes:
            hay = [str(node.get("text") or ""), str(node.get("content_desc") or "")]
            matched = any((h == needle if exact else needle in h) for h in hay)
            if matched and node.get("center"):
                cx, cy = node["center"]
                MobileDevice.tap(serial=serial, x=cx, y=cy, adb_path=adb_path)
                return {"found": True, "tapped": [cx, cy], "node": node}
        raise LookupError(f"Mobile UI element matching text '{text}' not found on device '{serial}'.")

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str"),
            atomicMg.param("text", types="Str", required=False),
            atomicMg.param("resource_id", types="Str", required=False),
            atomicMg.param("class_name", types="Str", required=False),
            atomicMg.param("exact", types="Bool", required=False),
            atomicMg.param("adb_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("contains_result", types="Dict")],
    )
    def contains_element_or_text(
        serial: str,
        text: str = "",
        resource_id: str = "",
        class_name: str = "",
        exact: bool = False,
        adb_path: str = "adb",
    ) -> dict[str, Any]:
        """Check whether the current Android screen contains a node matching text/resource-id/class."""
        matches = MobileDevice.find_similar_elements(
            serial=serial,
            text=text,
            resource_id=resource_id,
            class_name=class_name,
            exact=exact,
            adb_path=adb_path,
        )
        return {
            "found": len(matches) > 0,
            "count": len(matches),
            "first_match": matches[0] if matches else None,
        }

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str"),
            atomicMg.param("template_path", types="Str"),
            atomicMg.param("tolerance", types="Int", required=False),
            atomicMg.param("adb_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("image_result", types="Dict")],
    )
    def image_exists(
        serial: str,
        template_path: str,
        tolerance: int = 12,
        adb_path: str = "adb",
        _screenshot_path: str = "",
    ) -> dict[str, Any]:
        """Check whether ``template_path`` exists inside the mobile screen screenshot."""
        import tempfile

        from PIL import Image

        tpl = Image.open(template_path).convert("RGB")
        if _screenshot_path:
            screen_file = Path(_screenshot_path)
        else:
            screen_file = Path(tempfile.gettempdir()) / f"astron_mobile_match_{serial}.png"
            MobileDevice.take_screenshot(serial=serial, output_path=str(screen_file), adb_path=adb_path)

        scr = Image.open(screen_file).convert("RGB")
        sw, sh = scr.size
        tw, th = tpl.size
        if tw > sw or th > sh or tw <= 0 or th <= 0:
            return {"found": False, "location": None}

        scr_px = scr.load()
        tpl_px = tpl.load()
        tol = max(0, int(tolerance))
        step_x = max(1, tw // 4)
        step_y = max(1, th // 4)
        sample_pts = [
            (0, 0),
            (tw - 1, 0),
            (0, th - 1),
            (tw - 1, th - 1),
            (tw // 2, th // 2),
        ]

        for y in range(0, sh - th + 1):
            for x in range(0, sw - tw + 1):
                ok = True
                for dx, dy in sample_pts:
                    sr, sg, sb = scr_px[x + dx, y + dy]
                    tr, tg, tb = tpl_px[dx, dy]
                    if abs(sr - tr) > tol or abs(sg - tg) > tol or abs(sb - tb) > tol:
                        ok = False
                        break
                if ok:
                    full_ok = True
                    for dy in range(0, th, step_y):
                        for dx in range(0, tw, step_x):
                            sr, sg, sb = scr_px[x + dx, y + dy]
                            tr, tg, tb = tpl_px[dx, dy]
                            if abs(sr - tr) > tol or abs(sg - tg) > tol or abs(sb - tb) > tol:
                                full_ok = False
                                break
                        if not full_ok:
                            break
                    if full_ok:
                        return {
                            "found": True,
                            "location": {
                                "x": x,
                                "y": y,
                                "width": tw,
                                "height": th,
                                "center": [x + tw // 2, y + th // 2],
                            },
                        }
        return {"found": False, "location": None}

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str"),
            atomicMg.param("resource_id", types="Str", required=False),
            atomicMg.param("class_name", types="Str", required=False),
            atomicMg.param("text", types="Str", required=False),
            atomicMg.param("exact", types="Bool", required=False),
            atomicMg.param("adb_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("elements", types="List")],
    )
    def find_similar_elements(
        serial: str,
        resource_id: str = "",
        class_name: str = "",
        text: str = "",
        exact: bool = False,
        adb_path: str = "adb",
    ) -> list[dict[str, Any]]:
        """Return all Android UI nodes matching the given resource-id, class name, or text filter."""
        nodes = MobileDevice.dump_ui_hierarchy(serial=serial, adb_path=adb_path)
        out: list[dict[str, Any]] = []
        needle = text.strip()
        for node in nodes:
            if resource_id and str(node.get("resource_id") or "") != resource_id:
                continue
            node_class = str(node.get("class_name") or node.get("class") or "")
            if class_name and node_class != class_name:
                continue
            if needle:
                hay = [str(node.get("text") or ""), str(node.get("content_desc") or "")]
                if not any((h == needle if exact else needle in h) for h in hay):
                    continue
            out.append(node)
        return out

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str"),
            atomicMg.param("resource_id", types="Str", required=False),
            atomicMg.param("class_name", types="Str", required=False),
            atomicMg.param("text", types="Str", required=False),
            atomicMg.param("tap_each", types="Bool", required=False),
            atomicMg.param("max_items", types="Int", required=False),
            atomicMg.param("adb_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("loop_result", types="Dict")],
    )
    def loop_similar_elements(
        serial: str,
        resource_id: str = "",
        class_name: str = "",
        text: str = "",
        tap_each: bool = False,
        max_items: int = 100,
        adb_path: str = "adb",
    ) -> dict[str, Any]:
        """Iterate over matching similar Android UI elements and optionally tap each one."""
        elements = MobileDevice.find_similar_elements(
            serial=serial,
            resource_id=resource_id,
            class_name=class_name,
            text=text,
            adb_path=adb_path,
        )[: max(1, int(max_items))]
        visited: list[dict[str, Any]] = []
        for idx, elem in enumerate(elements):
            tapped = False
            if tap_each and elem.get("center"):
                cx, cy = elem["center"]
                MobileDevice.tap(serial=serial, x=cx, y=cy, adb_path=adb_path)
                tapped = True
            visited.append({"index": idx, "text": elem.get("text", ""), "center": elem.get("center"), "tapped": tapped})
        return {"ok": True, "count": len(visited), "items": visited}

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("target", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("connection", types="Dict", formType=_RESULT_FORM)],
    )
    def connect_device(target: str = "", adb_path: str = "adb") -> dict[str, Any]:
        """Connect to a wireless ADB endpoint (``host:port``) or verify a USB device serial."""
        endpoint = str(target or "").strip()
        if ":" in endpoint:
            proc = _run_adb(["connect", endpoint], adb_path=adb_path)
            out = (proc.stdout or "").strip()
            ok = "connected" in out.lower() or "already connected" in out.lower()
            return {"ok": ok, "serial": endpoint, "mode": "wireless", "message": out}
        devices = MobileDevice.list_devices(adb_path=adb_path)
        if endpoint:
            for dev in devices:
                if dev.get("serial") == endpoint and dev.get("state") == "device":
                    return {"ok": True, "serial": endpoint, "mode": "usb", "device": dev}
            return {"ok": False, "serial": endpoint, "mode": "usb", "message": "Device not online"}
        online = [d for d in devices if d.get("state") == "device"]
        if online:
            return {"ok": True, "serial": online[0]["serial"], "mode": "usb", "device": online[0]}
        return {"ok": False, "serial": "", "mode": "usb", "message": "No online devices found"}

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("target", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("disconnected", types="Dict", formType=_RESULT_FORM)],
    )
    def disconnect_device(target: str = "", adb_path: str = "adb") -> dict[str, Any]:
        """Disconnect a wireless ADB device (or all wireless devices when ``target`` is empty)."""
        args = ["disconnect", target.strip()] if str(target or "").strip() else ["disconnect"]
        proc = _run_adb(args, adb_path=adb_path)
        return {"ok": True, "target": target.strip(), "message": (proc.stdout or "").strip()}

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("template_path", types="Str", formType=_IMAGE_FILE_FORM),
            atomicMg.param("expect_exists", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param("timeout_seconds", types="Float", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "poll_interval",
                types="Float",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "tolerance",
                types="Int",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("wait_result", types="Dict", formType=_RESULT_FORM)],
    )
    def wait_image(
        serial: str,
        template_path: str,
        expect_exists: bool = True,
        timeout_seconds: float = 10.0,
        poll_interval: float = 0.25,
        tolerance: int = 12,
        adb_path: str = "adb",
        _screenshot_path: str = "",
    ) -> dict[str, Any]:
        """Wait until ``template_path`` appears or disappears on the mobile screen."""
        import time

        deadline = time.monotonic() + max(0.0, float(timeout_seconds))
        attempts = 0
        last: dict[str, Any] = {"found": False, "location": None}
        while True:
            attempts += 1
            last = MobileDevice.image_exists(
                serial=serial,
                template_path=template_path,
                tolerance=tolerance,
                adb_path=adb_path,
                _screenshot_path=_screenshot_path,
            )
            if bool(last.get("found")) == bool(expect_exists):
                return {"ok": True, "matched": True, "attempts": attempts, **last}
            if time.monotonic() >= deadline:
                return {"ok": False, "matched": False, "attempts": attempts, **last}
            time.sleep(max(0.01, float(poll_interval)))

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("text", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("resource_id", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "class_name",
                types="Str",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param("expect_exists", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param("timeout_seconds", types="Float", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "poll_interval",
                types="Float",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "exact",
                types="Bool",
                required=False,
                formType=_SWITCH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("wait_result", types="Dict", formType=_RESULT_FORM)],
    )
    def wait_element(
        serial: str,
        text: str = "",
        resource_id: str = "",
        class_name: str = "",
        expect_exists: bool = True,
        timeout_seconds: float = 10.0,
        poll_interval: float = 0.25,
        exact: bool = False,
        adb_path: str = "adb",
    ) -> dict[str, Any]:
        """Wait until a matching Android UI element appears or disappears."""
        import time

        deadline = time.monotonic() + max(0.0, float(timeout_seconds))
        attempts = 0
        last: dict[str, Any] = {"found": False, "count": 0, "first_match": None}
        while True:
            attempts += 1
            last = MobileDevice.contains_element_or_text(
                serial=serial,
                text=text,
                resource_id=resource_id,
                class_name=class_name,
                exact=exact,
                adb_path=adb_path,
            )
            if bool(last.get("found")) == bool(expect_exists):
                return {"ok": True, "matched": True, "attempts": attempts, **last}
            if time.monotonic() >= deadline:
                return {"ok": False, "matched": False, "attempts": attempts, **last}
            time.sleep(max(0.01, float(poll_interval)))

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("text", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("resource_id", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "class_name",
                types="Str",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "exact",
                types="Bool",
                required=False,
                formType=_SWITCH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "index",
                types="Int",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("element", types="Dict", formType=_RESULT_FORM)],
    )
    def get_element(
        serial: str,
        text: str = "",
        resource_id: str = "",
        class_name: str = "",
        exact: bool = False,
        index: int = 0,
        adb_path: str = "adb",
    ) -> dict[str, Any]:
        """Return a single Android UI element object matching the selector."""
        matches = MobileDevice.find_similar_elements(
            serial=serial,
            resource_id=resource_id,
            class_name=class_name,
            text=text,
            exact=exact,
            adb_path=adb_path,
        )
        if not matches or index < 0 or index >= len(matches):
            raise LookupError("Matching mobile UI element not found.")
        return matches[index]

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("element", types="Dict", formType=_INPUT_FORM),
            atomicMg.param(
                "attribute",
                types="Str",
                required=False,
                formType=_SELECT_FORM,
                options=_ELEMENT_ATTR_OPTIONS,
            ),
        ],
        outputList=[atomicMg.param("element_info", types="Dict", formType=_RESULT_FORM)],
    )
    def get_element_info(element: dict[str, Any], attribute: str = "") -> dict[str, Any]:
        """Extract structured metadata or a specific attribute from a mobile UI element dict."""
        info = {
            "text": element.get("text", ""),
            "content_desc": element.get("content_desc", ""),
            "resource_id": element.get("resource_id", ""),
            "class_name": element.get("class_name", element.get("class", "")),
            "bounds": element.get("bounds", ""),
            "bbox": element.get("bbox"),
            "center": element.get("center"),
            "clickable": bool(element.get("clickable", False)),
            "enabled": bool(element.get("enabled", True)),
        }
        if attribute:
            return {"attribute": attribute, "value": info.get(attribute)}
        return info

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("element", types="Dict", formType=_INPUT_FORM),
            atomicMg.param("output_path", types="Str", formType=_IMAGE_FILE_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("screenshot_info", types="Dict", formType=_RESULT_FORM)],
    )
    def screenshot_element(
        serial: str,
        element: dict[str, Any],
        output_path: str,
        adb_path: str = "adb",
        _screenshot_path: str = "",
    ) -> dict[str, Any]:
        """Capture the mobile screen and crop it to the target element's bounding box."""
        import tempfile

        from PIL import Image

        bbox = element.get("bbox")
        if not bbox or len(bbox) != 4:
            raise ValueError("element must contain a 4-item 'bbox' [x, y, width, height].")
        x, y, w, h = (int(v) for v in bbox)
        if w <= 0 or h <= 0:
            raise ValueError(f"Invalid element bbox dimensions: {bbox}")

        if _screenshot_path:
            full_path = Path(_screenshot_path)
        else:
            full_path = Path(tempfile.gettempdir()) / f"astron_mobile_elem_full_{serial}.png"
            MobileDevice.take_screenshot(serial=serial, output_path=str(full_path), adb_path=adb_path)

        target = Path(output_path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(full_path) as img:
            cropped = img.crop((x, y, x + w, y + h))
            cropped.save(target)
        return {"ok": True, "path": str(target), "bbox": [x, y, w, h]}

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("users", types="List", formType=_RESULT_FORM)],
    )
    def list_users(serial: str, adb_path: str = "adb") -> list[dict[str, Any]]:
        """List Android device user profiles via ``adb shell pm list users``."""
        proc = _run_adb(["shell", "pm", "list", "users"], adb_path=adb_path, serial=serial)
        user_re = re.compile(r"UserInfo\{(\d+):([^:]+):([^}]+)\}(\s+running)?")
        users: list[dict[str, Any]] = []
        for line in proc.stdout.splitlines():
            m = user_re.search(line)
            if m:
                users.append(
                    {
                        "user_id": int(m.group(1)),
                        "name": m.group(2),
                        "flags": m.group(3),
                        "running": bool(m.group(4)),
                    }
                )
        return users

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("text", types="Str", formType=_RESULT_FORM)],
    )
    def get_clipboard(serial: str, adb_path: str = "adb") -> str:
        """Read text from the Android device clipboard via ``cmd clipboard get``."""
        proc = _run_adb(["shell", "cmd", "clipboard", "get"], adb_path=adb_path, serial=serial)
        return proc.stdout.strip()

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("text", types="Str", formType=_TEXTAREA_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("copied", types="Bool", formType=_RESULT_FORM)],
    )
    def set_clipboard(serial: str, text: str, adb_path: str = "adb") -> bool:
        """Write text to the Android device clipboard via ``cmd clipboard set``."""
        _run_adb(["shell", "cmd", "clipboard", "set", text], adb_path=adb_path, serial=serial)
        return True

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("orientation", types="Dict", formType=_RESULT_FORM)],
    )
    def get_screen_orientation(serial: str, adb_path: str = "adb") -> dict[str, Any]:
        """Query the Android device's current screen orientation and rotation degrees."""
        proc = _run_adb(["shell", "dumpsys", "input"], adb_path=adb_path, serial=serial)
        m = re.search(r"SurfaceOrientation:\s*(\d)", proc.stdout)
        code = int(m.group(1)) if m else 0
        rotation_deg = (code % 4) * 90
        orientation = "portrait" if code in (0, 2) else "landscape"
        return {"orientation": orientation, "surface_orientation": code, "degrees": rotation_deg}

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param(
                "orientation",
                types="Str",
                formType=_SELECT_FORM,
                options=_ORIENTATION_OPTIONS,
            ),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("rotation_result", types="Dict", formType=_RESULT_FORM)],
    )
    def set_screen_orientation(serial: str, orientation: str, adb_path: str = "adb") -> dict[str, Any]:
        """Rotate the Android screen (portrait, landscape, reverse_portrait, reverse_landscape)."""
        mapping = {
            "portrait": 0,
            "0": 0,
            "landscape": 1,
            "90": 1,
            "reverse_portrait": 2,
            "180": 2,
            "reverse_landscape": 3,
            "270": 3,
        }
        norm = str(orientation).strip().lower()
        if norm not in mapping:
            raise ValueError(f"Unsupported orientation '{orientation}'.")
        rot = mapping[norm]
        _run_adb(
            ["shell", "settings", "put", "system", "accelerometer_rotation", "0"],
            adb_path=adb_path,
            serial=serial,
        )
        _run_adb(
            ["shell", "settings", "put", "system", "user_rotation", str(rot)],
            adb_path=adb_path,
            serial=serial,
        )
        return {"ok": True, "orientation": norm, "user_rotation": rot, "degrees": rot * 90}

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param(
                "action",
                types="Str",
                formType=_SELECT_FORM,
                options=_LOCK_ACTION_OPTIONS,
            ),
            atomicMg.param(
                "pin",
                types="Str",
                required=False,
                formType=_PASSWORD_FORM,
                dynamics=[
                    DynamicsItem(
                        key="$this.pin.show",
                        expression="return $this.action.value == 'unlock'",
                    )
                ],
            ),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("lock_result", types="Dict", formType=_RESULT_FORM)],
    )
    def set_screen_lock(serial: str, action: str = "lock", pin: str = "", adb_path: str = "adb") -> dict[str, Any]:
        """Lock or unlock the Android device screen (optionally entering a PIN after wake)."""
        act = str(action or "lock").strip().lower()
        if act == "lock":
            _run_adb(["shell", "input", "keyevent", "KEYCODE_SLEEP"], adb_path=adb_path, serial=serial)
            return {"ok": True, "action": "lock"}
        if act == "unlock":
            _run_adb(["shell", "input", "keyevent", "KEYCODE_WAKEUP"], adb_path=adb_path, serial=serial)
            _run_adb(["shell", "wm", "dismiss-keyguard"], adb_path=adb_path, serial=serial)
            if pin:
                _run_adb(["shell", "input", "text", pin], adb_path=adb_path, serial=serial)
                _run_adb(["shell", "input", "keyevent", "KEYCODE_ENTER"], adb_path=adb_path, serial=serial)
            return {"ok": True, "action": "unlock", "pin_used": bool(pin)}
        raise ValueError(f"Unsupported screen lock action '{action}'. Expected 'lock' or 'unlock'.")

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("local_path", types="Str", formType=_ANY_FILE_FORM),
            atomicMg.param("remote_path", types="Str", formType=_INPUT_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("push_result", types="Dict", formType=_RESULT_FORM)],
    )
    def push_file(serial: str, local_path: str, remote_path: str, adb_path: str = "adb") -> dict[str, Any]:
        """Push a local file to the Android device via ``adb push``."""
        src = Path(local_path).expanduser().resolve()
        if not src.exists():
            raise FileNotFoundError(f"Local file not found: {src}")
        proc = _run_adb(["push", str(src), remote_path], adb_path=adb_path, serial=serial)
        return {"ok": True, "local_path": str(src), "remote_path": remote_path, "message": proc.stdout.strip()}

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("remote_path", types="Str", formType=_INPUT_FORM),
            atomicMg.param("local_path", types="Str", formType=_ANY_FILE_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("pull_result", types="Dict", formType=_RESULT_FORM)],
    )
    def pull_file(serial: str, remote_path: str, local_path: str, adb_path: str = "adb") -> dict[str, Any]:
        """Pull a file from the Android device to ``local_path`` via ``adb pull``."""
        dst = Path(local_path).expanduser().resolve()
        dst.parent.mkdir(parents=True, exist_ok=True)
        proc = _run_adb(["pull", remote_path, str(dst)], adb_path=adb_path, serial=serial)
        return {"ok": True, "remote_path": remote_path, "local_path": str(dst), "message": proc.stdout.strip()}

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("device_info", types="Dict", formType=_RESULT_FORM)],
    )
    def get_device_info(serial: str, adb_path: str = "adb") -> dict[str, Any]:
        """Retrieve Android device model, brand, OS version, SDK level, and screen resolution."""
        props = {
            "model": "ro.product.model",
            "brand": "ro.product.brand",
            "android_version": "ro.build.version.release",
            "sdk_version": "ro.build.version.sdk",
        }
        info: dict[str, Any] = {"serial": serial}
        for field, prop in props.items():
            proc = _run_adb(["shell", "getprop", prop], adb_path=adb_path, serial=serial)
            info[field] = proc.stdout.strip()
        wm = _run_adb(["shell", "wm", "size"], adb_path=adb_path, serial=serial)
        m = re.search(r"(\d+)x(\d+)", wm.stdout)
        info["screen_size"] = [int(m.group(1)), int(m.group(2))] if m else None
        return info

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("apk_path", types="Str", formType=_APK_FILE_FORM),
            atomicMg.param("replace", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param(
                "grant_permissions",
                types="Bool",
                required=False,
                formType=_SWITCH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "allow_downgrade",
                types="Bool",
                required=False,
                formType=_SWITCH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("install_result", types="Dict", formType=_RESULT_FORM)],
    )
    def install_apk(
        serial: str,
        apk_path: str,
        replace: bool = True,
        grant_permissions: bool = True,
        allow_downgrade: bool = False,
        adb_path: str = "adb",
    ) -> dict[str, Any]:
        """Install a local Android APK package onto the device via ``adb install``."""
        src = Path(apk_path).expanduser().resolve()
        if not src.exists():
            raise FileNotFoundError(f"APK file not found: {src}")
        args = ["install"]
        if replace:
            args.append("-r")
        if grant_permissions:
            args.append("-g")
        if allow_downgrade:
            args.append("-d")
        args.append(str(src))
        proc = _run_adb(args, adb_path=adb_path, serial=serial, timeout=180)
        combined = f"{proc.stdout or ''}\n{proc.stderr or ''}".strip()
        ok = "success" in combined.lower()
        return {"ok": ok, "apk_path": str(src), "message": combined}

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("remote_path", types="Str", formType=_INPUT_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("delete_result", types="Dict", formType=_RESULT_FORM)],
    )
    def delete_folder(serial: str, remote_path: str, adb_path: str = "adb") -> dict[str, Any]:
        """Delete a folder recursively on the Android device via ``rm -rf``."""
        target = str(remote_path or "").strip()
        if not target or target == "/":
            raise ValueError("remote_path must be a non-empty non-root directory path.")
        _run_adb(["shell", f"rm -rf {shlex.quote(target)}"], adb_path=adb_path, serial=serial)
        return {"ok": True, "remote_path": target}

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("remote_path", types="Str", formType=_INPUT_FORM),
            atomicMg.param("folder_name", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("create_result", types="Dict", formType=_RESULT_FORM)],
    )
    def create_folder(
        serial: str,
        remote_path: str,
        folder_name: str = "",
        adb_path: str = "adb",
    ) -> dict[str, Any]:
        """Create a folder (and parent directories if needed) on the Android device."""
        base = str(remote_path or "").strip()
        sub = str(folder_name or "").strip().strip("/")
        target = posixpath.join(base.rstrip("/") or "/", sub) if sub else base
        if not target:
            raise ValueError("remote_path must not be empty.")
        _run_adb(["shell", f"mkdir -p {shlex.quote(target)}"], adb_path=adb_path, serial=serial)
        return {"ok": True, "remote_path": target}

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("remote_path", types="Str", formType=_INPUT_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("delete_result", types="Dict", formType=_RESULT_FORM)],
    )
    def delete_file(serial: str, remote_path: str, adb_path: str = "adb") -> dict[str, Any]:
        """Delete a file on the Android device via ``rm -f``."""
        target = str(remote_path or "").strip()
        if not target or target == "/":
            raise ValueError("remote_path must be a non-empty file path.")
        _run_adb(["shell", f"rm -f {shlex.quote(target)}"], adb_path=adb_path, serial=serial)
        return {"ok": True, "remote_path": target}

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("remote_path", types="Str", formType=_INPUT_FORM),
            atomicMg.param("new_name", types="Str", formType=_INPUT_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("rename_result", types="Dict", formType=_RESULT_FORM)],
    )
    def rename_folder(
        serial: str,
        remote_path: str,
        new_name: str,
        adb_path: str = "adb",
    ) -> dict[str, Any]:
        """Rename or move a folder on the Android device via ``mv``."""
        src = str(remote_path or "").strip().rstrip("/")
        name = str(new_name or "").strip()
        if not src or not name:
            raise ValueError("remote_path and new_name must not be empty.")
        dst = name if name.startswith("/") else posixpath.join(posixpath.dirname(src) or "/", name.strip("/"))
        _run_adb(["shell", f"mv {shlex.quote(src)} {shlex.quote(dst)}"], adb_path=adb_path, serial=serial)
        return {"ok": True, "old_path": src, "new_path": dst}

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("remote_path", types="Str", formType=_INPUT_FORM),
            atomicMg.param("new_name", types="Str", formType=_INPUT_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("rename_result", types="Dict", formType=_RESULT_FORM)],
    )
    def rename_file(
        serial: str,
        remote_path: str,
        new_name: str,
        adb_path: str = "adb",
    ) -> dict[str, Any]:
        """Rename or move a file on the Android device via ``mv``."""
        src = str(remote_path or "").strip()
        name = str(new_name or "").strip()
        if not src or not name:
            raise ValueError("remote_path and new_name must not be empty.")
        dst = name if name.startswith("/") else posixpath.join(posixpath.dirname(src) or "/", name.strip("/"))
        _run_adb(["shell", f"mv {shlex.quote(src)} {shlex.quote(dst)}"], adb_path=adb_path, serial=serial)
        return {"ok": True, "old_path": src, "new_path": dst}

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("remote_path", types="Str", formType=_INPUT_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("exists", types="Bool", formType=_RESULT_FORM)],
    )
    def folder_exists(serial: str, remote_path: str, adb_path: str = "adb") -> bool:
        """Check whether a folder exists on the Android device."""
        target = str(remote_path or "").strip()
        if not target:
            return False
        proc = _run_adb(
            ["shell", f"[ -d {shlex.quote(target)} ] && echo 1 || echo 0"],
            adb_path=adb_path,
            serial=serial,
        )
        return proc.stdout.strip().endswith("1")

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("remote_path", types="Str", formType=_INPUT_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("exists", types="Bool", formType=_RESULT_FORM)],
    )
    def file_exists(serial: str, remote_path: str, adb_path: str = "adb") -> bool:
        """Check whether a regular file exists on the Android device."""
        target = str(remote_path or "").strip()
        if not target:
            return False
        proc = _run_adb(
            ["shell", f"[ -f {shlex.quote(target)} ] && echo 1 || echo 0"],
            adb_path=adb_path,
            serial=serial,
        )
        return proc.stdout.strip().endswith("1")

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("remote_path", types="Str", formType=_INPUT_FORM),
            atomicMg.param("recursive", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param(
                "full_path",
                types="Bool",
                required=False,
                formType=_SWITCH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("folders", types="List", formType=_RESULT_FORM)],
    )
    def list_folders(
        serial: str,
        remote_path: str,
        recursive: bool = False,
        full_path: bool = True,
        adb_path: str = "adb",
    ) -> list[str]:
        """List subdirectories under ``remote_path`` on the Android device."""
        base = str(remote_path or "").strip().rstrip("/") or "/"
        depth_flag = "" if recursive else " -maxdepth 1"
        proc = _run_adb(
            ["shell", f"find {shlex.quote(base)} -mindepth 1{depth_flag} -type d"],
            adb_path=adb_path,
            serial=serial,
        )
        items: list[str] = []
        for raw in proc.stdout.splitlines():
            entry = raw.strip()
            if not entry or entry == base:
                continue
            if full_path:
                items.append(entry)
            else:
                items.append(posixpath.relpath(entry, base) if recursive else posixpath.basename(entry))
        return sorted(items)

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("remote_path", types="Str", formType=_INPUT_FORM),
            atomicMg.param("pattern", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("recursive", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param(
                "full_path",
                types="Bool",
                required=False,
                formType=_SWITCH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("files", types="List", formType=_RESULT_FORM)],
    )
    def list_files(
        serial: str,
        remote_path: str,
        pattern: str = "",
        recursive: bool = False,
        full_path: bool = True,
        adb_path: str = "adb",
    ) -> list[str]:
        """List files under ``remote_path`` on the Android device with optional glob filtering."""
        base = str(remote_path or "").strip().rstrip("/") or "/"
        depth_flag = "" if recursive else " -maxdepth 1"
        proc = _run_adb(
            ["shell", f"find {shlex.quote(base)} -mindepth 1{depth_flag} -type f"],
            adb_path=adb_path,
            serial=serial,
        )
        pat = str(pattern or "").strip()
        items: list[str] = []
        for raw in proc.stdout.splitlines():
            entry = raw.strip()
            if not entry:
                continue
            if pat and not fnmatch.fnmatch(posixpath.basename(entry), pat):
                continue
            if full_path:
                items.append(entry)
            else:
                items.append(posixpath.relpath(entry, base) if recursive else posixpath.basename(entry))
        return sorted(items)

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("remote_path", types="Str", formType=_INPUT_FORM),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("refresh_result", types="Dict", formType=_RESULT_FORM)],
    )
    def refresh_media_file(serial: str, remote_path: str, adb_path: str = "adb") -> dict[str, Any]:
        """Trigger Android MediaScanner so a newly pushed or modified file appears in gallery/file managers."""
        target = str(remote_path or "").strip()
        if not target:
            raise ValueError("remote_path must not be empty.")
        normalized = target if target.startswith("/") else f"/{target}"
        uri = f"file://{normalized}"
        proc = _run_adb(
            [
                "shell",
                f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d {shlex.quote(uri)}",
            ],
            adb_path=adb_path,
            serial=serial,
        )
        return {"ok": True, "remote_path": normalized, "uri": uri, "message": proc.stdout.strip()}

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("command", types="Str", formType=_TEXTAREA_FORM),
            atomicMg.param("serial", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "timeout",
                types="Int",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("adb_result", types="Dict", formType=_RESULT_FORM)],
    )
    def run_adb_command(
        command: str,
        serial: str = "",
        timeout: int = 30,
        adb_path: str = "adb",
    ) -> dict[str, Any]:
        """Execute an arbitrary ADB command string and return structured stdout/stderr/returncode."""
        raw = str(command or "").strip()
        if not raw:
            raise ValueError("ADB command must not be empty.")
        tokens = shlex.split(raw)
        if tokens and Path(tokens[0]).name.lower() in ("adb", "adb.exe"):
            tokens = tokens[1:]
        if not tokens:
            raise ValueError("ADB command arguments must not be empty.")
        effective_serial = "" if "-s" in tokens else str(serial or "").strip()
        proc = _run_adb(
            tokens,
            adb_path=adb_path,
            serial=effective_serial,
            timeout=max(1, int(timeout)),
            check=False,
        )
        full_cmd = [adb_path] + (["-s", effective_serial] if effective_serial else []) + tokens
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": (proc.stdout or "").strip(),
            "stderr": (proc.stderr or "").strip(),
            "command": full_cmd,
        }

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("unlock", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param(
                "pin",
                types="Str",
                required=False,
                formType=_PASSWORD_FORM,
                dynamics=[
                    DynamicsItem(
                        key="$this.pin.show",
                        expression="return $this.unlock.value == true",
                    )
                ],
            ),
            atomicMg.param(
                "keep_awake",
                types="Bool",
                required=False,
                formType=_SWITCH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("wake_result", types="Dict", formType=_RESULT_FORM)],
    )
    def wake_screen(
        serial: str,
        unlock: bool = False,
        pin: str = "",
        keep_awake: bool = False,
        adb_path: str = "adb",
    ) -> dict[str, Any]:
        """Wake up the Android device screen, optionally unlocking keyguard and keeping awake."""
        power_proc = _run_adb(["shell", "dumpsys", "power"], adb_path=adb_path, serial=serial, check=False)
        power_out = power_proc.stdout or ""
        was_awake = bool(
            re.search(r"mWakefulness\s*=\s*Awake", power_out, re.IGNORECASE)
            or re.search(r"Display Power:\s*state\s*=\s*ON", power_out, re.IGNORECASE)
        )
        woke_up = False
        if not was_awake:
            _run_adb(["shell", "input", "keyevent", "KEYCODE_WAKEUP"], adb_path=adb_path, serial=serial)
            woke_up = True

        unlocked = False
        if unlock:
            _run_adb(["shell", "wm", "dismiss-keyguard"], adb_path=adb_path, serial=serial)
            if pin:
                _run_adb(["shell", "input", "text", pin], adb_path=adb_path, serial=serial)
                _run_adb(["shell", "input", "keyevent", "KEYCODE_ENTER"], adb_path=adb_path, serial=serial)
            unlocked = True

        if keep_awake:
            _run_adb(["shell", "svc", "power", "stayon", "usb"], adb_path=adb_path, serial=serial)

        return {
            "ok": True,
            "was_awake": was_awake,
            "is_awake": True,
            "woke_up": woke_up,
            "unlocked": unlocked,
            "keep_awake": bool(keep_awake),
        }

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("xpath", types="Str", formType=_INPUT_FORM),
            atomicMg.param(
                "direction",
                types="Str",
                required=False,
                formType=_SELECT_FORM,
                options=_SWIPE_DIRECTION_OPTIONS,
            ),
            atomicMg.param(
                "speed_ms",
                types="Int",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "max_scrolls",
                types="Int",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "occlusion_elements",
                types="List",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "wait_ms",
                types="Int",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("elements", types="List", formType=_RESULT_FORM)],
    )
    def lazy_load_xpath(
        serial: str,
        xpath: str,
        direction: str = "up",
        speed_ms: int = 500,
        max_scrolls: int = 10,
        occlusion_elements: list[Any] | None = None,
        wait_ms: int = 300,
        adb_path: str = "adb",
    ) -> list[dict[str, Any]]:
        """Scroll the mobile screen repeatedly to collect lazy-loaded UI elements matching ``xpath``."""
        import time

        expr = str(xpath or "").strip()
        if not expr:
            raise ValueError("xpath must not be empty.")

        width, height = _get_screen_size(serial=serial, adb_path=adb_path)
        x1, y1, x2, y2 = _compute_safe_swipe_coords(width, height, direction, occlusion_elements)

        collected: list[dict[str, Any]] = []
        seen: set[tuple[Any, ...]] = set()
        prev_xml = ""
        stagnant_rounds = 0
        scroll_limit = max(0, int(max_scrolls))
        dur = max(50, int(speed_ms))
        pause_sec = max(0.0, float(wait_ms) / 1000.0)

        for step in range(scroll_limit + 1):
            xml_text = _dump_ui_hierarchy_xml(serial=serial, adb_path=adb_path)
            matched = evaluate_ui_xpath(xml_text, expr)
            added = 0
            for node in matched:
                fp = _node_fingerprint(node)
                if fp not in seen:
                    seen.add(fp)
                    collected.append(node)
                    added += 1

            if step > 0 and (xml_text == prev_xml or added == 0):
                stagnant_rounds += 1
                if xml_text == prev_xml or stagnant_rounds >= 2:
                    break
            else:
                stagnant_rounds = 0
            prev_xml = xml_text

            if step < scroll_limit:
                MobileDevice.swipe(serial=serial, x1=x1, y1=y1, x2=x2, y2=y2, duration_ms=dur, adb_path=adb_path)
                if pause_sec > 0:
                    time.sleep(pause_sec)

        return collected

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("text", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("resource_id", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("class_name", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "direction",
                types="Str",
                required=False,
                formType=_SELECT_FORM,
                options=_SWIPE_DIRECTION_OPTIONS,
            ),
            atomicMg.param(
                "content_desc",
                types="Str",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "exact",
                types="Bool",
                required=False,
                formType=_SWITCH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "speed_ms",
                types="Int",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "max_scrolls",
                types="Int",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "occlusion_elements",
                types="List",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "wait_ms",
                types="Int",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("elements", types="List", formType=_RESULT_FORM)],
    )
    def lazy_load_elements(
        serial: str,
        text: str = "",
        resource_id: str = "",
        class_name: str = "",
        direction: str = "up",
        content_desc: str = "",
        exact: bool = False,
        speed_ms: int = 500,
        max_scrolls: int = 10,
        occlusion_elements: list[Any] | None = None,
        wait_ms: int = 300,
        adb_path: str = "adb",
    ) -> list[dict[str, Any]]:
        """Scroll the mobile screen repeatedly to collect lazy-loaded UI elements matching attribute filters."""
        import time

        width, height = _get_screen_size(serial=serial, adb_path=adb_path)
        x1, y1, x2, y2 = _compute_safe_swipe_coords(width, height, direction, occlusion_elements)

        collected: list[dict[str, Any]] = []
        seen: set[tuple[Any, ...]] = set()
        prev_xml = ""
        stagnant_rounds = 0
        scroll_limit = max(0, int(max_scrolls))
        dur = max(50, int(speed_ms))
        pause_sec = max(0.0, float(wait_ms) / 1000.0)
        needle_text = str(text or "").strip()
        needle_desc = str(content_desc or "").strip()

        for step in range(scroll_limit + 1):
            xml_text = _dump_ui_hierarchy_xml(serial=serial, adb_path=adb_path)
            nodes = parse_ui_hierarchy_xml(xml_text)
            added = 0
            for node in nodes:
                if resource_id and str(node.get("resource_id") or "") != resource_id:
                    continue
                if class_name and str(node.get("class_name") or "") != class_name:
                    continue
                if needle_text:
                    hay = [str(node.get("text") or ""), str(node.get("content_desc") or "")]
                    if not any((h == needle_text if exact else needle_text in h) for h in hay):
                        continue
                if needle_desc:
                    desc_val = str(node.get("content_desc") or "")
                    if not (desc_val == needle_desc if exact else needle_desc in desc_val):
                        continue
                fp = _node_fingerprint(node)
                if fp not in seen:
                    seen.add(fp)
                    collected.append(node)
                    added += 1

            if step > 0 and (xml_text == prev_xml or added == 0):
                stagnant_rounds += 1
                if xml_text == prev_xml or stagnant_rounds >= 2:
                    break
            else:
                stagnant_rounds = 0
            prev_xml = xml_text

            if step < scroll_limit:
                MobileDevice.swipe(serial=serial, x1=x1, y1=y1, x2=x2, y2=y2, duration_ms=dur, adb_path=adb_path)
                if pause_sec > 0:
                    time.sleep(pause_sec)

        return collected

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param(
                "click_type",
                types="Str",
                required=False,
                formType=_SELECT_FORM,
                options=_CLICK_TYPE_OPTIONS,
            ),
            atomicMg.param("element", types="Dict", required=False, formType=_INPUT_FORM),
            atomicMg.param("text", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("resource_id", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("xpath", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("x", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("y", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "offset_x",
                types="Int",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "offset_y",
                types="Int",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "duration_ms",
                types="Int",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "exact",
                types="Bool",
                required=False,
                formType=_SWITCH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("click_result", types="Dict", formType=_RESULT_FORM)],
    )
    def click(
        serial: str,
        click_type: str = "single",
        element: dict[str, Any] | None = None,
        text: str = "",
        resource_id: str = "",
        xpath: str = "",
        x: int | None = None,
        y: int | None = None,
        offset_x: int = 0,
        offset_y: int = 0,
        duration_ms: int = 800,
        exact: bool = False,
        adb_path: str = "adb",
    ) -> dict[str, Any]:
        """Unified mobile click (single, double, or long press) by element, XPath, selector, or coordinates."""
        import time

        mode = str(click_type or "single").strip().lower()
        if mode not in ("single", "double", "long_press"):
            raise ValueError(f"Unsupported click_type '{click_type}'. Expected single, double, or long_press.")

        matched_node: dict[str, Any] | None = None
        tx: int | None = None
        ty: int | None = None

        if element and isinstance(element, dict):
            matched_node = element
            if element.get("center") and len(element["center"]) == 2:
                tx, ty = int(element["center"][0]), int(element["center"][1])
            elif element.get("bbox") and len(element["bbox"]) == 4:
                bx, by, bw, bh = (int(v) for v in element["bbox"])
                tx, ty = bx + bw // 2, by + bh // 2
        elif xpath and str(xpath).strip():
            xml_text = _dump_ui_hierarchy_xml(serial=serial, adb_path=adb_path)
            matches = evaluate_ui_xpath(xml_text, str(xpath).strip())
            if not matches or not matches[0].get("center"):
                raise LookupError(f"Mobile UI element matching xpath '{xpath}' not found on device '{serial}'.")
            matched_node = matches[0]
            tx, ty = int(matched_node["center"][0]), int(matched_node["center"][1])
        elif text or resource_id:
            matched_node = MobileDevice.get_element(
                serial=serial,
                text=text,
                resource_id=resource_id,
                exact=exact,
                adb_path=adb_path,
            )
            if not matched_node.get("center"):
                raise LookupError("Matched mobile UI element does not have valid center coordinates.")
            tx, ty = int(matched_node["center"][0]), int(matched_node["center"][1])
        elif x is not None and y is not None:
            tx, ty = int(x), int(y)

        if tx is None or ty is None:
            raise ValueError("Provide element, xpath, text/resource_id, or both x and y coordinates to click.")

        tx += int(offset_x)
        ty += int(offset_y)

        if mode == "single":
            MobileDevice.tap(serial=serial, x=tx, y=ty, adb_path=adb_path)
        elif mode == "double":
            MobileDevice.tap(serial=serial, x=tx, y=ty, adb_path=adb_path)
            time.sleep(0.08)
            MobileDevice.tap(serial=serial, x=tx, y=ty, adb_path=adb_path)
        else:
            MobileDevice.swipe(
                serial=serial,
                x1=tx,
                y1=ty,
                x2=tx,
                y2=ty,
                duration_ms=max(200, int(duration_ms)),
                adb_path=adb_path,
            )

        return {"ok": True, "click_type": mode, "point": [tx, ty], "node": matched_node}

    @staticmethod
    @atomicMg.atomic(
        "MobileDevice",
        inputList=[
            atomicMg.param("serial", types="Str", formType=_INPUT_FORM),
            atomicMg.param("output_path", types="Str", formType=_IMAGE_FILE_FORM),
            atomicMg.param("scroll_count", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "stitch_algorithm",
                types="Str",
                required=False,
                formType=_SELECT_FORM,
                options=_STITCH_ALGORITHM_OPTIONS,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "direction",
                types="Str",
                required=False,
                formType=_SELECT_FORM,
                options=_SWIPE_DIRECTION_OPTIONS,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "swipe_duration_ms",
                types="Int",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "wait_ms",
                types="Int",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "max_scrolls",
                types="Int",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "adb_path",
                types="Str",
                required=False,
                formType=_ADB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("screenshot_result", types="Dict", formType=_RESULT_FORM)],
    )
    def scroll_long_screenshot(
        serial: str,
        output_path: str,
        scroll_count: str | int = "",
        stitch_algorithm: int | str = 0,
        direction: str = "up",
        swipe_duration_ms: int = 500,
        wait_ms: int = 300,
        max_scrolls: int = 20,
        adb_path: str = "adb",
    ) -> dict[str, Any]:
        """Scroll the mobile screen via ADB, capture sequential screenshots, and stitch into a long image."""
        import tempfile
        import time

        from PIL import Image, ImageChops

        raw_count = str(scroll_count if scroll_count is not None else "").strip()
        if raw_count == "" or raw_count == "0":
            target_scrolls = max(1, int(max_scrolls))
            stop_when_unchanged = True
        else:
            target_scrolls = max(0, int(raw_count))
            stop_when_unchanged = True

        alg = int(str(stitch_algorithm or "0").strip() or "0")
        width, height = _get_screen_size(serial=serial, adb_path=adb_path)
        x1, y1, x2, y2 = _compute_safe_swipe_coords(width, height, direction)
        dur = max(100, int(swipe_duration_ms))
        pause_sec = max(0.0, float(wait_ms) / 1000.0)

        frames: list[Any] = []
        with tempfile.TemporaryDirectory(prefix="astron_longshot_") as tmpdir:
            for idx in range(target_scrolls + 1):
                frame_path = Path(tmpdir) / f"frame_{idx}.png"
                MobileDevice.take_screenshot(serial=serial, output_path=str(frame_path), adb_path=adb_path)
                with Image.open(frame_path) as im:
                    cur = im.convert("RGB").copy()

                if frames and stop_when_unchanged:
                    prev = frames[-1]
                    if prev.size == cur.size:
                        diff = ImageChops.difference(prev, cur)
                        if diff.getbbox() is None:
                            break
                frames.append(cur)

                if idx < target_scrolls:
                    MobileDevice.swipe(serial=serial, x1=x1, y1=y1, x2=x2, y2=y2, duration_ms=dur, adb_path=adb_path)
                    if pause_sec > 0:
                        time.sleep(pause_sec)

        stitched = _stitch_vertical_images(frames, algorithm=alg)
        target = Path(output_path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        stitched.save(target)
        return {
            "ok": True,
            "output_path": str(target),
            "frames": len(frames),
            "width": stitched.size[0],
            "height": stitched.size[1],
            "stitch_algorithm": alg,
        }
