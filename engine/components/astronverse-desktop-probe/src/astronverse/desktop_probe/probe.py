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
            if os.name != "nt":
                raise RuntimeError("Live Java Access Bridge inspection requires Windows with jabswitch enabled.")
            raise RuntimeError("No active JAB bridge session bound; pass a bridge or run on Windows JAB host.")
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
        else:
            raise RuntimeError(
                "Live Qt accessibility tree inspection requires an active UIA/MSAA/AT-SPI session on the target host."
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
