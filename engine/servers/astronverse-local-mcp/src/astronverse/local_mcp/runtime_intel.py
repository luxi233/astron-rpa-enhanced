"""AI runtime intelligence: host capability discovery, dynamic MCP tool compaction,
LLM argument coercion, Set-of-Marks grid screenshot annotation, and execution diff views.
"""

from __future__ import annotations

import importlib.util
import json
import os
import platform
import re
import shutil
import sys
from pathlib import Path
from typing import Any


def _module_available(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except Exception:
        return False


def probe_runtime_capabilities() -> dict[str, Any]:
    """Inspect the local machine's OS, Office/WPS, browsers, screen, and Python RPA libraries."""
    sys_name = platform.system()
    arch = platform.machine()
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"

    browsers: dict[str, str | None] = {
        "builtin_chromium": None,
        "chrome": shutil.which("google-chrome") or shutil.which("chrome"),
        "edge": shutil.which("msedge") or shutil.which("microsoft-edge"),
        "firefox": shutil.which("firefox"),
    }
    try:
        from astronverse.browser.core.cdp_backend import find_builtin_chromium_exe

        browsers["builtin_chromium"] = find_builtin_chromium_exe()
    except Exception:
        pass

    office_tools = {
        "libreoffice": shutil.which("soffice") or shutil.which("libreoffice"),
        "wps": shutil.which("wps") or shutil.which("et"),
        "ms_excel_com_capable": sys_name == "Windows" and _module_available("win32com"),
    }

    packages = {
        pkg: _module_available(mod)
        for pkg, mod in [
            ("playwright", "playwright"),
            ("openpyxl", "openpyxl"),
            ("pandas", "pandas"),
            ("duckdb", "duckdb"),
            ("pymupdf", "fitz"),
            ("pillow", "PIL"),
            ("ddddocr", "ddddocr"),
            ("rapidocr_onnxruntime", "rapidocr_onnxruntime"),
            ("cryptography", "cryptography"),
            ("websockets", "websockets"),
            ("fastapi", "fastapi"),
            ("pyinstaller", "PyInstaller"),
        ]
    }

    disk = shutil.disk_usage(str(Path.home()))
    return {
        "os": {
            "system": sys_name,
            "release": platform.release(),
            "architecture": arch,
            "cpu_count": os.cpu_count() or 1,
            "free_disk_gb": round(disk.free / (1024**3), 2),
        },
        "python": {
            "version": py_ver,
            "executable": sys.executable,
            "uv_available": bool(shutil.which("uv")),
        },
        "browsers": browsers,
        "office": office_tools,
        "packages": packages,
        "ready_summary": {
            "browser_cdp_ready": bool(packages["playwright"]),
            "offline_ocr_ready": bool(packages["ddddocr"] or packages["rapidocr_onnxruntime"]),
            "excel_ready": bool(packages["openpyxl"]),
            "pdf_ready": bool(packages["pymupdf"]),
            "vault_crypto_ready": bool(packages["cryptography"]),
        },
    }


def compact_tools_for_intent(
    tools: list[dict[str, Any]],
    intent: str = "",
    max_tools: int = 12,
    max_desc_chars: int = 90,
) -> dict[str, Any]:
    """Rank and compact MCP tool schemas for a specific task intent to minimize LLM prompt tokens."""
    cap = max(1, min(int(max_tools), 50))
    desc_cap = max(24, min(int(max_desc_chars), 300))
    raw_tokens = [tok for tok in re.findall(r"[a-zA-Z0-9_\u4e00-\u9fff]+", (intent or "").lower()) if len(tok) >= 2]

    # Map common Chinese intent keywords to English MCP tool keywords
    zh_alias_map = {
        "浏览器": ["browser", "visual", "cdp", "iframe"],
        "网页": ["browser", "visual", "dom"],
        "表格": ["excel", "datatable"],
        "excel": ["excel", "datatable"],
        "变量": ["variable", "rename"],
        "窗口": ["window", "desktop"],
        "桌面": ["window", "desktop"],
        "修复": ["repair", "failure", "patch", "check"],
        "调试": ["failure", "diagnose", "check", "diff"],
        "打包": ["packager", "preflight"],
        "流程": ["flow", "dsl", "canvas", "outline", "segment"],
        "大流程": ["outline", "segment", "search", "patch"],
        "表单": ["ui", "form"],
        "弹窗": ["ui", "dialog"],
        "截图": ["image", "visual", "grid"],
        "技能": ["skills"],
        "经验": ["experience", "wiki"],
    }
    expanded: list[str] = list(raw_tokens)
    for zh, eng_list in zh_alias_map.items():
        if zh in (intent or "").lower():
            expanded.extend(eng_list)

    original_bytes = len(json.dumps(tools, ensure_ascii=False).encode("utf-8"))

    scored: list[tuple[int, dict[str, Any]]] = []
    for t in tools or []:
        name = str(t.get("name") or "")
        desc = str(t.get("description") or "")
        blob = f"{name} {desc}".lower()
        score = 0
        for tok in expanded:
            if tok in name.lower():
                score += 4
            elif tok in blob:
                score += 2
        # Always keep core authoring primitives slightly boosted when intent is broad
        if any(k in name for k in ("flow_outline", "catalog_list", "flow_validate", "patch_preview")):
            score += 1
        scored.append((score, t))

    scored.sort(key=lambda x: (-x[0], str(x[1].get("name") or "")))
    selected = [t for _, t in scored[:cap]]

    compacted: list[dict[str, Any]] = []
    for t in selected:
        schema = t.get("inputSchema") or {}
        props = schema.get("properties") or {}
        req = list(schema.get("required") or [])
        short_desc = str(t.get("description") or "").strip()
        if len(short_desc) > desc_cap:
            short_desc = short_desc[: desc_cap - 1].rstrip() + "…"
        compacted.append(
            {
                "name": t.get("name"),
                "description": short_desc,
                "params": {
                    k: (v.get("type", "any") if isinstance(v, dict) else "any")
                    for k, v in props.items()
                },
                "required": req,
            }
        )

    compact_bytes = len(json.dumps(compacted, ensure_ascii=False).encode("utf-8"))
    savings_pct = round((1.0 - compact_bytes / max(1, original_bytes)) * 100.0, 1)
    return {
        "intent": intent,
        "total_tools": len(tools or []),
        "selected_count": len(compacted),
        "original_bytes": original_bytes,
        "compact_bytes": compact_bytes,
        "token_savings_pct": max(0.0, savings_pct),
        "tools": compacted,
    }


def coerce_tool_arguments(schema: dict[str, Any], raw_args: dict[str, Any]) -> dict[str, Any]:
    """Normalize common LLM argument mistakes according to a JSON Schema object."""
    props = (schema or {}).get("properties") or {}
    coerced: dict[str, Any] = dict(raw_args or {})
    fixes: list[str] = []

    for key, spec in props.items():
        if key not in coerced or not isinstance(spec, dict):
            continue
        val = coerced[key]
        expected_type = spec.get("type")

        if expected_type == "boolean" and isinstance(val, str):
            low = val.strip().lower()
            if low in {"true", "1", "yes", "on"}:
                coerced[key] = True
                fixes.append(f"{key}:str->bool(True)")
            elif low in {"false", "0", "no", "off"}:
                coerced[key] = False
                fixes.append(f"{key}:str->bool(False)")
        elif expected_type == "integer" and isinstance(val, (str, float)) and not isinstance(val, bool):
            try:
                coerced[key] = int(float(str(val).strip()))
                fixes.append(f"{key}->{coerced[key]}")
            except (ValueError, TypeError):
                pass
        elif expected_type == "number" and isinstance(val, str):
            try:
                coerced[key] = float(val.strip())
                fixes.append(f"{key}->{coerced[key]}")
            except (ValueError, TypeError):
                pass
        elif expected_type in {"array", "object"} and isinstance(val, str):
            s = val.strip()
            if (expected_type == "array" and s.startswith("[")) or (expected_type == "object" and s.startswith("{")):
                try:
                    parsed = json.loads(s)
                    if (expected_type == "array" and isinstance(parsed, list)) or (
                        expected_type == "object" and isinstance(parsed, dict)
                    ):
                        coerced[key] = parsed
                        fixes.append(f"{key}:json_str->{expected_type}")
                except Exception:
                    pass
        elif expected_type == "string" and val is not None and not isinstance(val, str):
            coerced[key] = str(val)
            fixes.append(f"{key}:non_str->str")

    return {"arguments": coerced, "coerced_count": len(fixes), "fixes": fixes}


def annotate_screenshot_with_grid(
    image_path: str,
    output_path: str = "",
    grid_step: int = 100,
    markers: list[dict[str, Any]] | None = None,
    max_width: int = 1280,
) -> dict[str, Any]:
    """Overlay a labeled coordinate grid and optional Set-of-Marks boxes onto a screenshot for vision LLMs."""
    from PIL import Image, ImageDraw

    src = Path(image_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Screenshot not found: {src}")

    step = max(25, min(int(grid_step), 500))
    out = (
        Path(output_path).expanduser().resolve()
        if output_path and output_path.strip()
        else src.with_name(f"{src.stem}_grid.png")
    )
    out.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(src) as im:
        rgb = im.convert("RGB")
        orig_w, orig_h = rgb.size
        scale = 1.0
        if max_width > 0 and orig_w > max_width:
            scale = max_width / float(orig_w)
            rgb = rgb.resize((int(round(orig_w * scale)), int(round(orig_h * scale))))

        w, h = rgb.size
        draw = ImageDraw.Draw(rgb)

        # Draw coordinate grid lines & tick labels in original coordinate space
        for ox in range(step, orig_w, step):
            x = int(round(ox * scale))
            if 0 < x < w:
                draw.line([(x, 0), (x, h)], fill=(220, 60, 60), width=1)
                draw.rectangle([(x + 1, 2), (x + 36, 15)], fill=(255, 255, 255))
                draw.text((x + 3, 3), str(ox), fill=(200, 0, 0))
        for oy in range(step, orig_h, step):
            y = int(round(oy * scale))
            if 0 < y < h:
                draw.line([(0, y), (w, y)], fill=(220, 60, 60), width=1)
                draw.rectangle([(2, y + 1), (36, y + 14)], fill=(255, 255, 255))
                draw.text((4, y + 2), str(oy), fill=(200, 0, 0))

        annotated_markers = 0
        for idx, mk in enumerate(markers or [], start=1):
            if not isinstance(mk, dict):
                continue
            label = str(mk.get("label") or f"[{idx}]")
            mx = int(round(float(mk.get("x", 0)) * scale))
            my = int(round(float(mk.get("y", 0)) * scale))
            mw = int(round(float(mk.get("width", 24)) * scale))
            mh = int(round(float(mk.get("height", 24)) * scale))
            draw.rectangle([(mx, my), (mx + max(4, mw), my + max(4, mh))], outline=(0, 110, 255), width=2)
            draw.rectangle([(mx, max(0, my - 14)), (mx + 34, my)], fill=(0, 110, 255))
            draw.text((mx + 2, max(0, my - 13)), label[:8], fill=(255, 255, 255))
            annotated_markers += 1

        rgb.save(str(out), format="PNG", optimize=True)

    return {
        "ok": True,
        "output_path": str(out),
        "original_size": {"width": orig_w, "height": orig_h},
        "annotated_size": {"width": w, "height": h},
        "scale": round(scale, 4),
        "grid_step": step,
        "marker_count": annotated_markers,
    }


def build_execution_diff_view(prev_run: dict[str, Any], curr_run: dict[str, Any]) -> dict[str, Any]:
    """Compare two execution snapshots and produce a compact AI-friendly diff view."""
    p = dict(prev_run or {})
    c = dict(curr_run or {})
    p_state = str(p.get("state") or p.get("status") or "unknown")
    c_state = str(c.get("state") or c.get("status") or "unknown")

    def _dur(rec: dict[str, Any]) -> float | None:
        if rec.get("duration_ms") is not None:
            return float(rec["duration_ms"])
        st, ed = rec.get("started_at"), rec.get("finished_at")
        if st is not None and ed is not None:
            return round((float(ed) - float(st)) * 1000.0, 2)
        return None

    d_prev, d_curr = _dur(p), _dur(c)
    dur_delta = round(d_curr - d_prev, 2) if (d_prev is not None and d_curr is not None) else None

    p_out = p.get("outputs") if isinstance(p.get("outputs"), dict) else {}
    c_out = c.get("outputs") if isinstance(c.get("outputs"), dict) else {}
    changed_outputs: dict[str, dict[str, Any]] = {}
    for k in sorted(set(p_out.keys()) | set(c_out.keys())):
        if p_out.get(k) != c_out.get(k):
            changed_outputs[k] = {"before": p_out.get(k), "after": c_out.get(k)}

    return {
        "state_transition": f"{p_state} -> {c_state}",
        "regressed": p_state in {"succeeded", "success"} and c_state in {"failed", "error"},
        "recovered": p_state in {"failed", "error"} and c_state in {"succeeded", "success"},
        "duration_ms": {"before": d_prev, "after": d_curr, "delta": dur_delta},
        "error_diff": {
            "before": str(p.get("error") or ""),
            "after": str(c.get("error") or ""),
            "changed": str(p.get("error") or "") != str(c.get("error") or ""),
        },
        "changed_outputs": changed_outputs,
    }
