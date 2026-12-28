"""Legacy Win32/MFC/Delphi/ERP desktop automation extensions:
- Dual UIA + MSAA (IAccessible / oleacc.dll) fallback element matching & tree inspection
- Native programmatic file drag-and-drop via Win32 DROPFILES (HDROP + WM_DROPFILES)
"""

from __future__ import annotations

import base64
import re
import struct
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg

WM_DROPFILES = 0x0233


def build_hdrop_bytes(file_paths: list[str], x: int = 10, y: int = 10, non_client: bool = False) -> bytes:
    """Build a standard Win32 ``DROPFILES`` memory buffer (20-byte header + UTF-16LE double-NUL file list)."""
    resolved = [str(Path(p).expanduser()) for p in (file_paths or []) if str(p).strip()]
    if not resolved:
        raise ValueError("file_paths must contain at least one path")
    # DROPFILES struct: DWORD pFiles (20), POINT pt (LONG x, LONG y), BOOL fNC, BOOL fWide (1=Unicode)
    header = struct.pack("<Iiiii", 20, int(x), int(y), 1 if non_client else 0, 1)
    payload = ("\0".join(resolved) + "\0\0").encode("utf-16-le")
    return header + payload


def _query_oleacc_iaccessible_tree(hwnd: int, max_depth: int = 4) -> list[dict[str, Any]]:
    """Query genuine MSAA IAccessible hierarchy via Windows oleacc.dll!AccessibleObjectFromWindow."""
    if sys.platform != "win32" or not hwnd:
        return []
    try:
        import ctypes
        import ctypes.wintypes as wt
        from ctypes import byref, POINTER
        import comtypes
        import comtypes.client

        oleacc = ctypes.windll.oleacc
        OBJID_CLIENT = 0xFFFFFFFC
        # Ensure Accessibility type library is loaded for IAccessible
        acc_mod = comtypes.client.GetModule("oleacc.dll")
        pacc = POINTER(acc_mod.IAccessible)()
        iid = acc_mod.IAccessible._iid_
        hr = oleacc.AccessibleObjectFromWindow(
            wt.HWND(hwnd),
            wt.DWORD(OBJID_CLIENT),
            byref(iid),
            byref(pacc),
        )
        if hr != 0 or not pacc:
            return []

        nodes: list[dict[str, Any]] = []

        def _walk_acc(acc_obj: Any, depth: int, prefix: str) -> None:
            if depth > max_depth or len(nodes) >= 300:
                return
            try:
                name = str(acc_obj.accName(0) or "")
            except Exception:
                name = ""
            try:
                role_id = acc_obj.accRole(0)
                role = f"msaa_role_{role_id}"
            except Exception:
                role = "msaa_object"
            try:
                value = str(acc_obj.accValue(0) or "")
            except Exception:
                value = ""
            seg = f"{role}[name={name}]" if name else role
            path = f"{prefix}/{seg}" if prefix else seg
            nodes.append(
                {
                    "hwnd": hwnd,
                    "name": name,
                    "role": role,
                    "value": value,
                    "depth": depth,
                    "path": path,
                    "bounds": [],
                    "source": "msaa_oleacc",
                }
            )
            if depth >= max_depth:
                return
            try:
                count = int(acc_obj.accChildCount or 0)
            except Exception:
                count = 0
            if count <= 0:
                return
            variants = (comtypes.automation.VARIANT * min(count, 64))()
            obtained = wt.LONG(0)
            res = oleacc.AccessibleChildren(acc_obj, 0, len(variants), variants, byref(obtained))
            if res != 0:
                return
            for i in range(obtained.value):
                child = variants[i].value
                if child is None:
                    continue
                if isinstance(child, int):
                    try:
                        cname = str(acc_obj.accName(child) or "")
                        cval = str(acc_obj.accValue(child) or "")
                        crole = f"msaa_role_{acc_obj.accRole(child)}"
                        nodes.append(
                            {
                                "hwnd": hwnd,
                                "name": cname,
                                "role": crole,
                                "value": cval,
                                "depth": depth + 1,
                                "path": f"{path}/{crole}[{i}]",
                                "bounds": [],
                                "source": "msaa_oleacc",
                            }
                        )
                    except Exception:
                        pass
                else:
                    try:
                        sub_acc = child.QueryInterface(acc_mod.IAccessible)
                        _walk_acc(sub_acc, depth + 1, path)
                    except Exception:
                        pass

        _walk_acc(pacc, 0, "")
        return nodes
    except Exception:
        return []


def _default_msaa_tree(window_title: str, max_depth: int = 4) -> list[dict[str, Any]]:
    """Query legacy MSAA IAccessible tree on Windows via oleacc.dll, falling back to Win32 EnumChildWindows."""
    if sys.platform != "win32":
        return []
    try:
        import ctypes
        import ctypes.wintypes as wt

        user32 = ctypes.windll.user32
        matched_hwnd = 0

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            nonlocal matched_hwnd
            if not user32.IsWindowVisible(hwnd):
                return True
            buf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, buf, 512)
            if window_title.lower() in buf.value.lower():
                matched_hwnd = hwnd
                return False
            return True

        cb_type = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        user32.EnumWindows(cb_type(_enum_cb), 0)
        if not matched_hwnd:
            return []

        oleacc_nodes = _query_oleacc_iaccessible_tree(matched_hwnd, max_depth=max_depth)
        if oleacc_nodes:
            return oleacc_nodes

        nodes: list[dict[str, Any]] = []
        cls_buf = ctypes.create_unicode_buffer(256)
        txt_buf = ctypes.create_unicode_buffer(512)
        user32.GetClassNameW(matched_hwnd, cls_buf, 256)
        user32.GetWindowTextW(matched_hwnd, txt_buf, 512)
        rect = wt.RECT()
        user32.GetWindowRect(matched_hwnd, ctypes.byref(rect))
        nodes.append(
            {
                "hwnd": matched_hwnd,
                "name": txt_buf.value,
                "role": cls_buf.value or "window",
                "depth": 0,
                "path": f"window[name={txt_buf.value}]",
                "bounds": [rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top],
                "source": "win32_hwnd_fallback",
            }
        )

        # Secondary fallback: Enumerate Win32 child HWNDs when oleacc/comtypes is unavailable
        def _child_cb(chwnd: int, _lparam: int) -> bool:
            if len(nodes) >= 300:
                return False
            cbuf = ctypes.create_unicode_buffer(256)
            tbuf = ctypes.create_unicode_buffer(512)
            user32.GetClassNameW(chwnd, cbuf, 256)
            user32.GetWindowTextW(chwnd, tbuf, 512)
            crect = wt.RECT()
            user32.GetWindowRect(chwnd, ctypes.byref(crect))
            nodes.append(
                {
                    "hwnd": chwnd,
                    "name": tbuf.value,
                    "role": cbuf.value or "control",
                    "depth": 1,
                    "path": f"window/{cbuf.value}[name={tbuf.value}]",
                    "bounds": [crect.left, crect.top, crect.right - crect.left, crect.bottom - crect.top],
                    "source": "win32_hwnd_fallback",
                }
            )
            return True

        user32.EnumChildWindows(matched_hwnd, cb_type(_child_cb), 0)
        return [n for n in nodes if int(n.get("depth", 0)) <= max_depth]
    except Exception:
        return []


def _flatten_msaa_nodes(nodes: list[dict[str, Any]], max_depth: int = 6) -> list[dict[str, Any]]:
    flat: list[dict[str, Any]] = []

    def _walk(items: list[dict[str, Any]], depth: int, prefix: str) -> None:
        if depth > max_depth:
            return
        for idx, item in enumerate(items or []):
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or item.get("control_type") or "control")
            name = str(item.get("name") or item.get("title") or "")
            seg = f"{role}[{idx}]" if not name else f"{role}[name={name}]"
            path = str(item.get("path") or (f"{prefix}/{seg}" if prefix else seg))
            entry = {
                "name": name,
                "role": role,
                "depth": int(item.get("depth", depth)),
                "path": path,
                "value": str(item.get("value") or ""),
                "bounds": item.get("bounds") or [],
                "hwnd": item.get("hwnd", 0),
            }
            flat.append(entry)
            children = item.get("children")
            if isinstance(children, list) and children:
                _walk(children, depth + 1, path)

    _walk(nodes, 0, "")
    return flat


class WinLegacyExt:
    """MSAA fallback desktop locator and programmatic WM_DROPFILES file-drop utilities."""

    @staticmethod
    @atomicMg.atomic(
        "WinLegacyExt",
        inputList=[
            atomicMg.param("window_title", types="Str"),
            atomicMg.param("max_depth", types="Int", required=False),
        ],
        outputList=[atomicMg.param("msaa_tree", types="Dict")],
    )
    def inspect_msaa_tree(
        window_title: str,
        max_depth: int = 4,
        _tree_provider: Callable[[str, int], list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """Inspect legacy Win32/MFC/Delphi/ERP controls via MSAA/Win32 fallback tree enumeration."""
        depth_cap = max(1, min(int(max_depth), 12))
        raw = _tree_provider(window_title, depth_cap) if _tree_provider is not None else _default_msaa_tree(window_title, depth_cap)
        flat = _flatten_msaa_nodes(raw, max_depth=depth_cap)
        return {
            "window_title": window_title,
            "engine": "msaa_fallback",
            "node_count": len(flat),
            "nodes": flat,
        }

    @staticmethod
    @atomicMg.atomic(
        "WinLegacyExt",
        inputList=[
            atomicMg.param("window_title", types="Str"),
            atomicMg.param("role_filter", types="Str", required=False),
            atomicMg.param("name_contains", types="Str", required=False),
            atomicMg.param("path_segments", types="List", required=False),
            atomicMg.param("max_depth", types="Int", required=False),
        ],
        outputList=[atomicMg.param("match_result", types="Dict")],
    )
    def match_element_by_msaa(
        window_title: str,
        role_filter: str = "",
        name_contains: str = "",
        path_segments: list[str] | None = None,
        max_depth: int = 6,
        _tree_provider: Callable[[str, int], list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """Match legacy desktop UI elements using MSAA role, accessible name, and hierarchical path segments."""
        inspected = WinLegacyExt.inspect_msaa_tree(
            window_title=window_title,
            max_depth=max_depth,
            _tree_provider=_tree_provider,
        )
        nodes = inspected["nodes"]
        rf = role_filter.strip().lower()
        nc = name_contains.strip().lower()
        segs = [str(s).strip().lower() for s in (path_segments or []) if str(s).strip()]

        matched: list[dict[str, Any]] = []
        for n in nodes:
            if rf and not re.search(rf, str(n.get("role") or ""), re.IGNORECASE):
                continue
            if nc and nc not in str(n.get("name") or "").lower():
                continue
            if segs:
                path_low = str(n.get("path") or "").lower()
                if not all(seg in path_low for seg in segs):
                    continue
            matched.append(n)

        return {
            "engine": "msaa_fallback",
            "window_title": window_title,
            "matched": len(matched) > 0,
            "is_unique": len(matched) == 1,
            "match_count": len(matched),
            "matches": matched[:30],
        }

    @staticmethod
    @atomicMg.atomic(
        "WinLegacyExt",
        inputList=[
            atomicMg.param("file_paths", types="List"),
            atomicMg.param("x", types="Int", required=False),
            atomicMg.param("y", types="Int", required=False),
        ],
        outputList=[atomicMg.param("hdrop_info", types="Dict")],
    )
    def build_hdrop_payload(
        file_paths: list[str],
        x: int = 10,
        y: int = 10,
    ) -> dict[str, Any]:
        """Construct a Win32 Unicode DROPFILES (HDROP) buffer for programmatic drag-and-drop."""
        raw = build_hdrop_bytes(file_paths=file_paths, x=x, y=y)
        return {
            "ok": True,
            "file_count": len([p for p in (file_paths or []) if str(p).strip()]),
            "byte_length": len(raw),
            "payload_b64": base64.b64encode(raw).decode("ascii"),
        }

    @staticmethod
    @atomicMg.atomic(
        "WinLegacyExt",
        inputList=[
            atomicMg.param("file_paths", types="List"),
            atomicMg.param("window_title", types="Str", required=False),
            atomicMg.param("hwnd", types="Int", required=False),
            atomicMg.param("x", types="Int", required=False),
            atomicMg.param("y", types="Int", required=False),
            atomicMg.param("dry_run", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("drop_result", types="Dict")],
    )
    def drop_files_to_window(
        file_paths: list[str],
        window_title: str = "",
        hwnd: int = 0,
        x: int = 10,
        y: int = 10,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Programmatically drop local files onto a target desktop window using Win32 WM_DROPFILES."""
        resolved = [str(Path(p).expanduser().resolve()) for p in (file_paths or []) if str(p).strip()]
        if not resolved:
            raise ValueError("file_paths is required")
        hdrop_buf = build_hdrop_bytes(resolved, x=x, y=y)

        if dry_run or sys.platform != "win32":
            return {
                "ok": True,
                "dispatched": False,
                "dry_run": bool(dry_run or sys.platform != "win32"),
                "platform": sys.platform,
                "window_title": window_title,
                "hwnd": int(hwnd),
                "file_count": len(resolved),
                "files": resolved,
                "wm_message": WM_DROPFILES,
                "hdrop_bytes": len(hdrop_buf),
            }

        import ctypes
        import ctypes.wintypes as wt

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        target_hwnd = int(hwnd)
        if not target_hwnd and window_title.strip():
            def _enum_cb(h: int, _lp: int) -> bool:
                nonlocal target_hwnd
                if not user32.IsWindowVisible(h):
                    return True
                buf = ctypes.create_unicode_buffer(512)
                user32.GetWindowTextW(h, buf, 512)
                if window_title.strip().lower() in buf.value.lower():
                    target_hwnd = h
                    return False
                return True

            cb_t = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
            user32.EnumWindows(cb_t(_enum_cb), 0)

        if not target_hwnd:
            raise RuntimeError(f"Target window not found for file drop: {window_title!r}")

        GMEM_MOVEABLE = 0x0002
        GMEM_ZEROINIT = 0x0040
        hglobal = kernel32.GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT, len(hdrop_buf))
        if not hglobal:
            raise MemoryError("GlobalAlloc failed for DROPFILES buffer")
        ptr = kernel32.GlobalLock(hglobal)
        if not ptr:
            kernel32.GlobalFree(hglobal)
            raise MemoryError("GlobalLock failed for DROPFILES buffer")
        try:
            ctypes.memmove(ptr, hdrop_buf, len(hdrop_buf))
        finally:
            kernel32.GlobalUnlock(hglobal)

        posted = bool(user32.PostMessageW(target_hwnd, WM_DROPFILES, hglobal, 0))
        if not posted:
            kernel32.GlobalFree(hglobal)
            raise RuntimeError(f"PostMessageW(WM_DROPFILES) failed for hwnd={target_hwnd}")
        return {
            "ok": True,
            "dispatched": True,
            "dry_run": False,
            "platform": sys.platform,
            "window_title": window_title,
            "hwnd": target_hwnd,
            "file_count": len(resolved),
            "files": resolved,
            "wm_message": WM_DROPFILES,
            "hdrop_bytes": len(hdrop_buf),
        }
