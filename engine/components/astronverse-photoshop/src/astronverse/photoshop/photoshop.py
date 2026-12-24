"""Adobe Photoshop COM / photoshop-python-api atomic capabilities."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg


def _connect_ps_app() -> Any:
    try:
        from photoshop import Session

        return Session
    except ImportError as exc:
        raise RuntimeError(
            "Photoshop 自动化依赖 photoshop-python-api 未安装。请运行 `pip install photoshop-python-api`。"
        ) from exc


def _find_layer(doc: Any, layer_name: str) -> Any:
    for layer in getattr(doc, "artLayers", []):
        if getattr(layer, "name", "") == layer_name:
            return layer
    for group in getattr(doc, "layerSets", []):
        found = _find_layer(group, layer_name)
        if found is not None:
            return found
    raise KeyError(f"Photoshop layer '{layer_name}' not found.")


class Photoshop:
    """Adobe Photoshop batch editing and export atomics."""

    @staticmethod
    @atomicMg.atomic(
        "Photoshop",
        inputList=[atomicMg.param("file_path", types="Str")],
        outputList=[atomicMg.param("doc", types="Any")],
    )
    def open_document(file_path: str, _app: Any = None) -> Any:
        """Open a PSD/image document in Adobe Photoshop."""
        path = Path(file_path).resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Photoshop document not found: {file_path}")
        if _app is not None:
            return _app.open(str(path))
        session_cls = _connect_ps_app()
        with session_cls(str(path), action="open") as ps:
            return ps.active_document

    @staticmethod
    @atomicMg.atomic(
        "Photoshop",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str"),
            atomicMg.param("new_text", types="Str"),
        ],
        outputList=[atomicMg.param("updated", types="Bool")],
    )
    def replace_text_layer(doc: Any, layer_name: str, new_text: str) -> bool:
        """Replace text content of a named Photoshop text layer."""
        layer = _find_layer(doc, layer_name)
        layer.textItem.contents = str(new_text)
        return True

    @staticmethod
    @atomicMg.atomic(
        "Photoshop",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str"),
            atomicMg.param("visible", types="Bool"),
        ],
        outputList=[atomicMg.param("visible", types="Bool")],
    )
    def toggle_layer_visibility(doc: Any, layer_name: str, visible: bool = True) -> bool:
        """Show or hide a named Photoshop layer."""
        layer = _find_layer(doc, layer_name)
        layer.visible = bool(visible)
        return bool(layer.visible)

    @staticmethod
    @atomicMg.atomic(
        "Photoshop",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("output_path", types="Str"),
            atomicMg.param("image_format", types="Str", required=False),
            atomicMg.param("quality", types="Int", required=False),
        ],
        outputList=[atomicMg.param("exported_path", types="Str")],
    )
    def export_image(
        doc: Any,
        output_path: str,
        image_format: str = "png",
        quality: int = 10,
    ) -> str:
        """Export the active Photoshop document to PNG or JPG."""
        out = Path(output_path).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        fmt = image_format.lower()
        if fmt not in {"png", "jpg", "jpeg"}:
            raise ValueError(f"Unsupported export format '{image_format}'; use 'png' or 'jpg'.")
        doc.saveAs(str(out), {"format": fmt, "quality": int(quality)}, True)
        return str(out)

    @staticmethod
    @atomicMg.atomic(
        "Photoshop",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("save_changes", types="Bool", required=False),
        ],
        outputList=[],
    )
    def close_document(doc: Any, save_changes: bool = False) -> None:
        """Close the Photoshop document."""
        doc.close(save_changes)

    @staticmethod
    @atomicMg.atomic(
        "Photoshop",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("rows", types="List"),
            atomicMg.param("output_dir", types="Str"),
            atomicMg.param("filename_field", types="Str", required=False),
            atomicMg.param("image_format", types="Str", required=False),
        ],
        outputList=[atomicMg.param("exported_files", types="List")],
    )
    def batch_render_templates(
        doc: Any,
        rows: list[dict[str, Any]],
        output_dir: str,
        filename_field: str = "filename",
        image_format: str = "png",
    ) -> list[str]:
        """Batch-replace text layers for each row dict and export one image per row."""
        out_root = Path(output_dir).resolve()
        out_root.mkdir(parents=True, exist_ok=True)
        exported: list[str] = []
        ext = "jpg" if image_format.lower() in {"jpg", "jpeg"} else "png"
        for idx, row in enumerate(rows, start=1):
            for key, val in row.items():
                if key == filename_field:
                    continue
                Photoshop.replace_text_layer(doc=doc, layer_name=str(key), new_text=str(val))
            stem = str(row.get(filename_field) or f"render_{idx:03d}")
            out_path = str(out_root / f"{stem}.{ext}")
            exported.append(Photoshop.export_image(doc=doc, output_path=out_path, image_format=ext))
        return exported
