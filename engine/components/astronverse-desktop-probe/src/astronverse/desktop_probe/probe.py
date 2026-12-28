"""Java Access Bridge (JAB), Qt Accessibility probes, and standalone UI Explorer atomics."""

from __future__ import annotations

import json
import os
import platform
from collections.abc import Callable
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel
from astronverse.actionlib.atomic import atomicMg

_FOLDER_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"file_type": "folder"},
)
_SNAPSHOT_FILE_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"filters": [".json", ".html"], "file_type": "file"},
)


def _flatten_ui_tree(
    node: dict[str, Any],
    max_depth: int = 6,
    depth: int = 0,
    path_prefix: str = "",
    out: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    acc = out if out is not None else []
    if depth > max_depth:
        return acc
    role = str(node.get("role") or node.get("class_name") or "control")
    name = str(node.get("name") or node.get("text") or "")
    obj_name = str(node.get("object_name") or node.get("resource_id") or "")
    seg = f"{role}#{obj_name}" if obj_name else (f"{role}[name='{name}']" if name else role)
    cur_path = f"{path_prefix} > {seg}" if path_prefix else seg
    acc.append(
        {
            "depth": depth,
            "role": role,
            "name": name,
            "object_name": obj_name,
            "class_name": str(node.get("class_name") or ""),
            "states": list(node.get("states") or []),
            "bbox": node.get("bbox"),
            "selector": cur_path,
        }
    )
    for child in node.get("children") or []:
        if isinstance(child, dict):
            _flatten_ui_tree(child, max_depth=max_depth, depth=depth + 1, path_prefix=cur_path, out=acc)
    return acc


def _find_jab_dll_path() -> str | None:
    """Locate WindowsAccessBridge-64.dll on Windows from JAVA_HOME, System32, or PATH."""
    import shutil

    candidates: list[Path] = []
    jh = os.environ.get("JAVA_HOME", "").strip()
    if jh:
        p = Path(jh)
        candidates.extend([p / "bin" / "WindowsAccessBridge-64.dll", p / "jre" / "bin" / "WindowsAccessBridge-64.dll"])
    sys_root = os.environ.get("SystemRoot", r"C:\Windows")
    candidates.append(Path(sys_root) / "System32" / "WindowsAccessBridge-64.dll")
    for c in candidates:
        if c.is_file():
            return str(c)
    found = shutil.which("WindowsAccessBridge-64.dll")
    return found


def _probe_live_jab_tree(window_title: str = "", max_depth: int = 6) -> dict[str, Any]:
    """Traverse a live Java Swing/AWT accessibility tree on Windows via WindowsAccessBridge-64.dll."""
    if os.name != "nt":
        raise RuntimeError("Live Java Access Bridge inspection requires Windows with jabswitch enabled.")
    dll_path = _find_jab_dll_path()
    if not dll_path:
        raise RuntimeError(
            "未找到 WindowsAccessBridge-64.dll，请先执行 `jabswitch -enable` 并配置 JAVA_HOME。"
        )
    import ctypes
    from ctypes import wintypes

    jab = ctypes.WinDLL(dll_path)
    user32 = ctypes.windll.user32

    class AccessibleContextInfo(ctypes.Structure):
        _fields_ = [
            ("name", ctypes.c_wchar * 1024),
            ("description", ctypes.c_wchar * 1024),
            ("role", ctypes.c_wchar * 256),
            ("role_en_US", ctypes.c_wchar * 256),
            ("states", ctypes.c_wchar * 256),
            ("states_en_US", ctypes.c_wchar * 256),
            ("indexInParent", ctypes.c_int),
            ("childrenCount", ctypes.c_int),
            ("x", ctypes.c_int),
            ("y", ctypes.c_int),
            ("width", ctypes.c_int),
            ("height", ctypes.c_int),
            ("accessibleComponent", ctypes.c_int),
            ("accessibleAction", ctypes.c_int),
            ("accessibleSelection", ctypes.c_int),
            ("accessibleText", ctypes.c_int),
            ("accessibleInterfaces", ctypes.c_int),
        ]

    jab.Windows_run.restype = None
    jab.isJavaWindow.argtypes = [wintypes.HWND]
    jab.isJavaWindow.restype = wintypes.BOOL
    jab.getAccessibleContextFromHWND.argtypes = [wintypes.HWND, ctypes.POINTER(ctypes.c_long), ctypes.POINTER(ctypes.c_int64)]
    jab.getAccessibleContextFromHWND.restype = wintypes.BOOL
    jab.getAccessibleContextInfo.argtypes = [ctypes.c_long, ctypes.c_int64, ctypes.POINTER(AccessibleContextInfo)]
    jab.getAccessibleContextInfo.restype = wintypes.BOOL
    jab.getAccessibleChildFromContext.argtypes = [ctypes.c_long, ctypes.c_int64, ctypes.c_int]
    jab.getAccessibleChildFromContext.restype = ctypes.c_int64
    jab.releaseJavaObject.argtypes = [ctypes.c_long, ctypes.c_int64]
    jab.releaseJavaObject.restype = None

    jab.Windows_run()

    target_hwnd: int | None = None
    query = window_title.strip().lower()
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _find_cb(hwnd: int, _lp: int) -> bool:
        nonlocal target_hwnd
        if not user32.IsWindowVisible(hwnd) or not jab.isJavaWindow(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.lower()
        if not query or query in title:
            target_hwnd = int(hwnd)
            return False
        return True

    user32.EnumWindows(enum_proc(_find_cb), 0)
    if target_hwnd is None:
        raise LookupError(f"未检测到符合条件的 Java Swing/AWT 窗口: {window_title!r}")

    vm_id = ctypes.c_long(0)
    root_ac = ctypes.c_int64(0)
    if not jab.getAccessibleContextFromHWND(target_hwnd, ctypes.byref(vm_id), ctypes.byref(root_ac)):
        raise RuntimeError(f"无法获取 Java 窗口 AccessibleContext (hwnd={target_hwnd})")

    def _walk_ac(ac_val: int, depth: int) -> dict[str, Any]:
        info = AccessibleContextInfo()
        jab.getAccessibleContextInfo(vm_id.value, ac_val, ctypes.byref(info))
        node = {
            "role": info.role_en_US or info.role or "control",
            "name": info.name,
            "text": info.name or info.description,
            "object_name": "",
            "class_name": info.role_en_US or info.role,
            "states": [s.strip() for s in (info.states_en_US or info.states).split(",") if s.strip()],
            "bbox": [info.x, info.y, info.width, info.height],
            "children": [],
        }
        if depth < max(1, int(max_depth)) and info.childrenCount > 0:
            cap = min(info.childrenCount, 120)
            for idx in range(cap):
                child_ac = jab.getAccessibleChildFromContext(vm_id.value, ac_val, idx)
                if child_ac:
                    try:
                        node["children"].append(_walk_ac(child_ac, depth + 1))
                    finally:
                        jab.releaseJavaObject(vm_id.value, child_ac)
        return node

    try:
        return _walk_ac(root_ac.value, 0)
    finally:
        jab.releaseJavaObject(vm_id.value, root_ac.value)


class DesktopProbe:
    """Legacy enterprise desktop accessibility probes (JAB / Qt) and UI Explorer utilities."""

    @staticmethod
    @atomicMg.atomic(
        "DesktopProbe",
        inputList=[
            atomicMg.param(
                "java_home", types="Str", required=False, formType=_FOLDER_FORM, level=AtomicLevel.ADVANCED.value
            )
        ],
        outputList=[
            atomicMg.param("jab_status", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def detect_jab_runtime(java_home: str = "") -> dict[str, Any]:
        """Detect Java Access Bridge (JAB) DLLs and ``accessibility.properties`` readiness."""
        resolved_home = java_home.strip() or os.environ.get("JAVA_HOME", "").strip()
        dll_candidates: list[Path] = []
        props_path: Path | None = None
        if resolved_home:
            jh = Path(resolved_home)
            dll_candidates.extend(
                [
                    jh / "bin" / "WindowsAccessBridge-64.dll",
                    jh / "jre" / "bin" / "WindowsAccessBridge-64.dll",
                    jh / "bin" / "JavaAccessBridge-64.dll",
                ]
            )
            for p in (jh / "conf" / "accessibility.properties", jh / "lib" / "accessibility.properties"):
                if p.is_file():
                    props_path = p
                    break
        found_dlls = [str(p) for p in dll_candidates if p.is_file()]
        assistive_enabled = False
        if props_path is not None:
            txt = props_path.read_text(encoding="utf-8", errors="ignore")
            assistive_enabled = "com.sun.java.accessibility.AccessBridge" in txt and not all(
                ln.strip().startswith("#") for ln in txt.splitlines() if "AccessBridge" in ln
            )
        return {
            "platform": platform.system(),
            "java_home": resolved_home,
            "found_dlls": found_dlls,
            "accessibility_properties": str(props_path) if props_path else "",
            "assistive_enabled": assistive_enabled,
            "ready": bool(found_dlls) and assistive_enabled,
            "remediation": (
                ""
                if (found_dlls and assistive_enabled)
                else "Run `jabswitch -enable` on Windows and ensure JAVA_HOME points to the target JRE/JDK."
            ),
        }

    @staticmethod
    @atomicMg.atomic(
        "DesktopProbe",
        inputList=[
            atomicMg.param(
                "window_title",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "max_depth",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("tree", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def inspect_jab_tree(
        window_title: str = "",
        max_depth: int = 6,
        _bridge: Callable[[str], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Inspect a Java Swing/AWT window hierarchy through Java Access Bridge."""
        if _bridge is not None:
            raw_tree = _bridge(window_title)
        else:
            raw_tree = _probe_live_jab_tree(window_title=window_title, max_depth=max_depth)
        nodes = _flatten_ui_tree(raw_tree, max_depth=max(1, int(max_depth)))
        return {
            "backend": "jab",
            "window_title": window_title,
            "node_count": len(nodes),
            "nodes": nodes,
        }

    @staticmethod
    @atomicMg.atomic(
        "DesktopProbe",
        inputList=[
            atomicMg.param(
                "env_map",
                types="Dict",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            )
        ],
        outputList=[
            atomicMg.param("qt_status", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def detect_qt_accessibility(env_map: dict[str, str] | None = None) -> dict[str, Any]:
        """Check whether Qt4/Qt5/Qt6 accessibility flags are active in the target environment."""
        env = dict(os.environ) if env_map is None else {str(k): str(v) for k, v in env_map.items()}
        qt_acc = env.get("QT_ACCESSIBILITY", "") == "1"
        qt_linux = env.get("QT_LINUX_ACCESSIBILITY_ALWAYS_ON", "") == "1"
        ready = qt_acc or qt_linux
        recommended_env = {
            "QT_ACCESSIBILITY": "1",
            "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1",
        }
        return {
            "platform": platform.system(),
            "qt_accessibility_enabled": qt_acc,
            "qt_linux_always_on": qt_linux,
            "ready": ready,
            "recommended_env": recommended_env,
        }

    @staticmethod
    @atomicMg.atomic(
        "DesktopProbe",
        inputList=[
            atomicMg.param(
                "window_title",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "max_depth",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("tree", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def inspect_qt_tree(
        window_title: str = "",
        max_depth: int = 6,
        _provider: Callable[[str], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Traverse a Qt desktop application's widget tree and build resilient selectors."""
        if _provider is not None:
            raw_tree = _provider(window_title)
        elif os.name == "nt":
            try:
                import uiautomation as auto  # type: ignore[import-not-found]
            except ImportError as exc:
                raise RuntimeError("Windows 实时 Qt 树采集需要安装 uiautomation 依赖。") from exc
            win = (
                auto.WindowControl(searchDepth=2, SubName=window_title.strip())
                if window_title.strip()
                else auto.GetForegroundControl()
            )
            if win is None or (hasattr(win, "Exists") and not win.Exists(1.0)):
                raise LookupError(f"未找到目标 Qt 窗口: {window_title!r}")

            def _to_node(ctrl: Any, depth: int) -> dict[str, Any]:
                br = getattr(ctrl, "BoundingRectangle", None)
                bbox = [br.left, br.top, max(0, br.right - br.left), max(0, br.bottom - br.top)] if br else None
                children = []
                if depth < max(1, int(max_depth)):
                    for ch in ctrl.GetChildren() or []:
                        children.append(_to_node(ch, depth + 1))
                return {
                    "role": str(getattr(ctrl, "ControlTypeName", "control") or "control").replace("Control", "").lower(),
                    "name": str(getattr(ctrl, "Name", "") or ""),
                    "object_name": str(getattr(ctrl, "AutomationId", "") or ""),
                    "class_name": str(getattr(ctrl, "ClassName", "") or ""),
                    "states": ["enabled"] if getattr(ctrl, "IsEnabled", True) else ["disabled"],
                    "bbox": bbox,
                    "children": children,
                }

            raw_tree = _to_node(win, 0)
        else:
            raise RuntimeError(
                "Live Qt accessibility tree inspection requires Windows UIA/MSAA (or an injected _provider)."
            )
        nodes = _flatten_ui_tree(raw_tree, max_depth=max(1, int(max_depth)))
        return {
            "backend": "qt_accessibility",
            "window_title": window_title,
            "node_count": len(nodes),
            "nodes": nodes,
        }

    @staticmethod
    @atomicMg.atomic(
        "DesktopProbe",
        inputList=[
            atomicMg.param(
                "tree_nodes", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "query",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "role",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "exact", types="Bool", required=False, formType=AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value)
            ),
        ],
        outputList=[
            atomicMg.param("matches", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def ui_explorer_search(
        tree_nodes: list[dict[str, Any]],
        query: str = "",
        role: str = "",
        exact: bool = False,
    ) -> list[dict[str, Any]]:
        """Filter flattened UI Explorer nodes by text/object_name/role and return ranked matches."""
        q = query.strip().lower()
        r_filter = role.strip().lower()
        matches: list[dict[str, Any]] = []
        for node in tree_nodes:
            if not isinstance(node, dict):
                continue
            n_role = str(node.get("role") or "").lower()
            if r_filter and n_role != r_filter:
                continue
            if q:
                fields = [
                    str(node.get("name") or "").lower(),
                    str(node.get("object_name") or "").lower(),
                    str(node.get("selector") or "").lower(),
                ]
                if exact:
                    if not any(f == q for f in fields):
                        continue
                elif not any(q in f for f in fields):
                    continue
            matches.append(node)
        return matches

    @staticmethod
    @atomicMg.atomic(
        "DesktopProbe",
        inputList=[
            atomicMg.param(
                "tree_nodes", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param("output_path", types="Str", formType=_SNAPSHOT_FILE_FORM),
            atomicMg.param(
                "title",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("snapshot", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def ui_explorer_export_snapshot(
        tree_nodes: list[dict[str, Any]],
        output_path: str,
        title: str = "UI Explorer Snapshot",
    ) -> dict[str, Any]:
        """Export UI Explorer tree nodes as JSON and a human-readable Markdown hierarchy report."""
        out = Path(output_path).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps({"title": title, "nodes": tree_nodes}, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        md_path = out.with_suffix(".md")
        lines = [f"# {title}", "", f"Total nodes: {len(tree_nodes)}", ""]
        for node in tree_nodes:
            indent = "  " * int(node.get("depth", 0))
            role = node.get("role", "control")
            name = node.get("name", "")
            sel = node.get("selector", "")
            lines.append(f"{indent}- **{role}** `{name}` — `{sel}`")
        md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return {
            "json_path": str(out),
            "markdown_path": str(md_path),
            "node_count": len(tree_nodes),
        }

    @staticmethod
    def _find_jab_table_node(node: dict[str, Any], table_name: str = "") -> dict[str, Any] | None:
        role = str(node.get("role") or node.get("class_name") or "").lower()
        name = str(node.get("name") or node.get("object_name") or "").strip()
        if "table" in role:
            if not table_name or name == table_name or table_name.lower() in name.lower():
                return node
        for child in node.get("children") or []:
            if isinstance(child, dict):
                found = DesktopProbe._find_jab_table_node(child, table_name=table_name)
                if found is not None:
                    return found
        return None

    @staticmethod
    def _extract_table_from_node(table_node: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
        headers: list[str] = [str(h) for h in (table_node.get("headers") or [])]
        rows: list[list[str]] = []

        if isinstance(table_node.get("rows"), list) and table_node["rows"]:
            for r in table_node["rows"]:
                if isinstance(r, (list, tuple)):
                    rows.append([str(c if c is not None else "") for c in r])
            return headers, rows

        flat_cells: list[str] = []
        for child in table_node.get("children") or []:
            if not isinstance(child, dict):
                continue
            c_role = str(child.get("role") or child.get("class_name") or "").lower()
            if "header" in c_role:
                sub_children = child.get("children") or []
                if sub_children:
                    for hc in sub_children:
                        if isinstance(hc, dict):
                            headers.append(str(hc.get("name") or hc.get("text") or ""))
                else:
                    headers.append(str(child.get("name") or child.get("text") or ""))
            elif "row" in c_role:
                row_vals = [
                    str(cell.get("text") if cell.get("text") is not None else cell.get("name", ""))
                    for cell in (child.get("children") or [])
                    if isinstance(cell, dict)
                ]
                rows.append(row_vals)
            elif "cell" in c_role or "label" in c_role:
                val = child.get("text") if child.get("text") is not None else child.get("name", "")
                flat_cells.append(str(val))

        if not rows and flat_cells:
            col_count = int(table_node.get("column_count") or len(headers) or 1)
            for idx in range(0, len(flat_cells), max(1, col_count)):
                rows.append(flat_cells[idx : idx + max(1, col_count)])

        return headers, rows

    @staticmethod
    @atomicMg.atomic(
        "DesktopProbe",
        inputList=[
            atomicMg.param(
                "window_title",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "table_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "include_header",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value),
            ),
            atomicMg.param(
                "output_format",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "max_rows",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("table_data", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def java_scrape_table_once(
        window_title: str = "",
        table_name: str = "",
        include_header: bool = True,
        output_format: str = "rows",
        max_rows: int = 0,
        _bridge: Callable[[str], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Java 单次表格数据抓取：从 Java Swing/AWT JTable 控件抓取当前页表格数据。"""
        fmt = str(output_format or "rows").strip().lower()
        if fmt not in {"rows", "dicts"}:
            raise ValueError("output_format must be 'rows' or 'dicts'")

        if _bridge is not None:
            raw_tree = _bridge(window_title)
        else:
            raw_tree = _probe_live_jab_tree(window_title=window_title, max_depth=8)

        table_node = DesktopProbe._find_jab_table_node(raw_tree, table_name=table_name)
        if table_node is None:
            raise LookupError(f"Java table control not found (table_name={table_name!r})")

        headers, data_rows = DesktopProbe._extract_table_from_node(table_node)
        if max_rows and int(max_rows) > 0:
            data_rows = data_rows[: int(max_rows)]

        col_count = max([len(headers)] + [len(r) for r in data_rows] + [0])
        norm_headers = headers if headers else [f"col_{i + 1}" for i in range(col_count)]

        if fmt == "dicts":
            out_rows: list[Any] = [
                {
                    norm_headers[i] if i < len(norm_headers) else f"col_{i + 1}": (r[i] if i < len(r) else "")
                    for i in range(max(len(norm_headers), len(r)))
                }
                for r in data_rows
            ]
        else:
            out_rows = ([headers] + data_rows) if (include_header and headers) else data_rows

        return {
            "ok": True,
            "window_title": window_title,
            "table_name": str(table_node.get("name") or table_name),
            "headers": headers,
            "rows": out_rows,
            "row_count": len(data_rows),
            "col_count": col_count,
            "output_format": fmt,
        }

    @staticmethod
    @atomicMg.atomic(
        "DesktopProbe",
        inputList=[
            atomicMg.param(
                "window_title",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "table_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "next_button_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "max_pages",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "include_header",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value),
            ),
            atomicMg.param(
                "deduplicate",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "output_format",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "page_delay_seconds",
                types="Float",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("table_data", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def java_scrape_table_multipage(
        window_title: str = "",
        table_name: str = "",
        next_button_name: str = "下一页",
        max_pages: int = 10,
        include_header: bool = True,
        deduplicate: bool = True,
        output_format: str = "rows",
        page_delay_seconds: float = 0.0,
        _page_provider: Callable[[int], dict[str, Any]] | None = None,
        _next_page_fn: Callable[[int, str], bool] | None = None,
    ) -> dict[str, Any]:
        """Java 多页连续表格数据抓取：循环抓取 Java JTable 并自动翻页合并结果。"""
        import time

        fmt = str(output_format or "rows").strip().lower()
        if fmt not in {"rows", "dicts"}:
            raise ValueError("output_format must be 'rows' or 'dicts'")
        limit_pages = max(1, int(max_pages))
        delay = max(0.0, float(page_delay_seconds or 0.0))

        if _page_provider is None:
            if os.name != "nt":
                raise RuntimeError("Live Java multipage table scraping requires Windows with JAB enabled.")
            raise RuntimeError("No active JAB bridge session bound; pass _page_provider or run on Windows JAB host.")

        headers: list[str] = []
        collected: list[list[str]] = []
        seen_rows: set[tuple[str, ...]] = set()
        prev_page_sig: tuple[tuple[str, ...], ...] | None = None
        pages_scraped = 0

        for page_num in range(1, limit_pages + 1):
            raw_tree = _page_provider(page_num)
            table_node = DesktopProbe._find_jab_table_node(raw_tree, table_name=table_name)
            if table_node is None:
                break
            page_headers, page_rows = DesktopProbe._extract_table_from_node(table_node)
            if not headers and page_headers:
                headers = page_headers

            page_sig = tuple(tuple(r) for r in page_rows)
            if not page_rows or (prev_page_sig is not None and page_sig == prev_page_sig):
                break
            prev_page_sig = page_sig
            pages_scraped += 1

            for row in page_rows:
                row_key = tuple(row)
                if deduplicate:
                    if row_key in seen_rows:
                        continue
                    seen_rows.add(row_key)
                collected.append(row)

            if page_num >= limit_pages:
                break
            if _next_page_fn is not None:
                has_next = bool(_next_page_fn(page_num, next_button_name))
                if not has_next:
                    break
            if delay > 0:
                time.sleep(delay)

        col_count = max([len(headers)] + [len(r) for r in collected] + [0])
        norm_headers = headers if headers else [f"col_{i + 1}" for i in range(col_count)]

        if fmt == "dicts":
            out_rows: list[Any] = [
                {
                    norm_headers[i] if i < len(norm_headers) else f"col_{i + 1}": (r[i] if i < len(r) else "")
                    for i in range(max(len(norm_headers), len(r)))
                }
                for r in collected
            ]
        else:
            out_rows = ([headers] + collected) if (include_header and headers) else collected

        return {
            "ok": True,
            "window_title": window_title,
            "table_name": table_name,
            "headers": headers,
            "rows": out_rows,
            "pages_scraped": pages_scraped,
            "row_count": len(collected),
            "col_count": col_count,
            "output_format": fmt,
        }
