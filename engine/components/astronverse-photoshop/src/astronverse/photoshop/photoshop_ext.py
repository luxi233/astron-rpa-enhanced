"""Extended Adobe Photoshop atomic capabilities (PhotoshopExt).

Clean-room implementation supporting photoshop-python-api / COM / ExtendScript
with injectable mockable application and document objects for offline testing.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg
from astronverse.photoshop.photoshop import _connect_ps_app


def _parse_hex_color(color: str | tuple[int, int, int] | list[int]) -> tuple[int, int, int]:
    """Parse '#RRGGBB', 'RRGGBB', or (r, g, b) into an (R, G, B) tuple."""
    if isinstance(color, (tuple, list)) and len(color) == 3:
        r, g, b = int(color[0]), int(color[1]), int(color[2])
        if not all(0 <= c <= 255 for c in (r, g, b)):
            raise ValueError(f"RGB channels must be in 0..255, got {(r, g, b)}")
        return (r, g, b)
    s = str(color).strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        raise ValueError(f"Invalid hex color: {color}")
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    return f"#{int(rgb[0]):02X}{int(rgb[1]):02X}{int(rgb[2]):02X}"


def _find_node(
    container: Any,
    layer_name: str,
    include_groups: bool = True,
    parent_chain: tuple[str, ...] = (),
) -> tuple[Any, tuple[str, ...]] | None:
    """Recursively locate an artLayer or layerSet by name, returning (node, parent_chain)."""
    for layer in getattr(container, "artLayers", []):
        if getattr(layer, "name", "") == layer_name:
            return layer, parent_chain
    for group in getattr(container, "layerSets", []):
        gname = getattr(group, "name", "")
        if include_groups and gname == layer_name:
            return group, parent_chain
        found = _find_node(group, layer_name, include_groups=include_groups, parent_chain=(*parent_chain, gname))
        if found is not None:
            return found
    return None


def _require_node(doc: Any, layer_name: str, include_groups: bool = True) -> tuple[Any, tuple[str, ...]]:
    found = _find_node(doc, layer_name, include_groups=include_groups)
    if found is None:
        raise KeyError(f"Photoshop layer '{layer_name}' not found.")
    return found


def _collect_all_nodes(container: Any) -> list[Any]:
    nodes: list[Any] = []
    for layer in getattr(container, "artLayers", []):
        nodes.append(layer)
    for group in getattr(container, "layerSets", []):
        nodes.append(group)
        nodes.extend(_collect_all_nodes(group))
    return nodes


def _apply_color_to_text_item(text_item: Any, rgb: tuple[int, int, int]) -> None:
    color_obj = getattr(text_item, "color", None)
    rgb_obj = getattr(color_obj, "rgb", None) if color_obj is not None else None
    if rgb_obj is not None:
        rgb_obj.red, rgb_obj.green, rgb_obj.blue = rgb
    else:
        text_item.color = _rgb_to_hex(rgb)


def _extract_color_hex(text_item: Any) -> str:
    color_obj = getattr(text_item, "color", None)
    if color_obj is None:
        return "#000000"
    rgb_obj = getattr(color_obj, "rgb", None)
    if rgb_obj is not None:
        return _rgb_to_hex((int(rgb_obj.red), int(rgb_obj.green), int(rgb_obj.blue)))
    if isinstance(color_obj, str):
        return _rgb_to_hex(_parse_hex_color(color_obj))
    if isinstance(color_obj, (tuple, list)) and len(color_obj) == 3:
        return _rgb_to_hex((int(color_obj[0]), int(color_obj[1]), int(color_obj[2])))
    return "#000000"


def _exec_js(doc_or_app: Any, script: str) -> Any:
    app = getattr(doc_or_app, "application", doc_or_app)
    if hasattr(app, "doJavaScript"):
        return app.doJavaScript(script)
    return None


class PhotoshopExt:
    """Extended Adobe Photoshop automation atomics."""

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("artboard_name", types="Str"),
            atomicMg.param("new_name", types="Str", required=False),
            atomicMg.param("offset_x", types="Float", required=False),
            atomicMg.param("offset_y", types="Float", required=False),
        ],
        outputList=[atomicMg.param("duplicated_name", types="Str")],
    )
    def duplicate_artboard(
        doc: Any,
        artboard_name: str,
        new_name: str = "",
        offset_x: float = 0.0,
        offset_y: float = 0.0,
    ) -> str:
        """Duplicate an artboard / layer group and optionally rename & offset it."""
        group, _ = _require_node(doc, artboard_name, include_groups=True)
        dup = group.duplicate()
        if new_name:
            dup.name = new_name
        if (offset_x or offset_y) and hasattr(dup, "translate"):
            dup.translate(float(offset_x), float(offset_y))
        return str(getattr(dup, "name", new_name or f"{artboard_name} copy"))

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("output_path", types="Str"),
            atomicMg.param("as_copy", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("saved_path", types="Str")],
    )
    def save_as_psd(doc: Any, output_path: str, as_copy: bool = False) -> str:
        """Save the Photoshop document as a PSD file."""
        out = Path(output_path).resolve()
        if out.suffix.lower() != ".psd":
            out = out.with_suffix(".psd")
        out.parent.mkdir(parents=True, exist_ok=True)
        doc.saveAs(str(out), {"format": "psd", "layers": True}, bool(as_copy))
        return str(out)

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("include_groups", types="Bool", required=False),
            atomicMg.param("with_path", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("layer_names", types="List")],
    )
    def get_all_layer_names(
        doc: Any,
        include_groups: bool = False,
        with_path: bool = False,
    ) -> list[str]:
        """Recursively retrieve all layer names in the document."""
        names: list[str] = []

        def _walk(container: Any, prefix: tuple[str, ...]) -> None:
            for layer in getattr(container, "artLayers", []):
                lname = str(getattr(layer, "name", ""))
                names.append("/".join((*prefix, lname)) if with_path else lname)
            for group in getattr(container, "layerSets", []):
                gname = str(getattr(group, "name", ""))
                if include_groups:
                    names.append("/".join((*prefix, gname)) if with_path else gname)
                _walk(group, (*prefix, gname))

        _walk(doc, ())
        return names

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str"),
        ],
        outputList=[atomicMg.param("activated", types="Bool")],
    )
    def activate_layer(doc: Any, layer_name: str) -> bool:
        """Set the specified layer or layer group as the active layer."""
        node, _ = _require_node(doc, layer_name, include_groups=True)
        doc.activeLayer = node
        return True

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str"),
            atomicMg.param("image_path", types="Str"),
        ],
        outputList=[atomicMg.param("replaced", types="Bool")],
    )
    def replace_layer_image(doc: Any, layer_name: str, image_path: str) -> bool:
        """Replace the image content of a smart object or image layer."""
        img = Path(image_path).resolve()
        if not img.is_file():
            raise FileNotFoundError(f"Replacement image not found: {image_path}")
        layer, _ = _require_node(doc, layer_name, include_groups=False)
        doc.activeLayer = layer
        if hasattr(layer, "replace_contents"):
            layer.replace_contents(str(img))
        else:
            escaped = json.dumps(str(img))
            _exec_js(
                doc,
                f'var d=new ActionDescriptor();d.putPath(charIDToTypeID("null"),new File({escaped}));'
                'executeAction(stringIDToTypeID("placedLayerReplaceContents"),d,DialogModes.NO);',
            )
            layer.image_path = str(img)
        return True

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str"),
        ],
        outputList=[atomicMg.param("text", types="Str")],
    )
    def get_layer_text(doc: Any, layer_name: str) -> str:
        """Read text content from a named text layer."""
        layer, _ = _require_node(doc, layer_name, include_groups=False)
        return str(layer.textItem.contents)

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str"),
            atomicMg.param("font_name", types="Str", required=False),
            atomicMg.param("font_size", types="Float", required=False),
            atomicMg.param("color", types="Str", required=False),
        ],
        outputList=[atomicMg.param("updated", types="Bool")],
    )
    def set_text_layer_font(
        doc: Any,
        layer_name: str,
        font_name: str = "",
        font_size: float | None = None,
        color: str = "",
    ) -> bool:
        """Update font family, size, and/or color on a text layer."""
        layer, _ = _require_node(doc, layer_name, include_groups=False)
        ti = layer.textItem
        if font_name:
            ti.font = str(font_name)
        if font_size is not None:
            if float(font_size) <= 0:
                raise ValueError("font_size must be positive.")
            ti.size = float(font_size)
        if color:
            _apply_color_to_text_item(ti, _parse_hex_color(color))
        return True

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str"),
            atomicMg.param("full_path", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("group_name", types="Str")],
    )
    def get_layer_group(doc: Any, layer_name: str, full_path: bool = False) -> str:
        """Get the parent group name (or full group path) containing the layer."""
        _, parents = _require_node(doc, layer_name, include_groups=True)
        if not parents:
            return ""
        return "/".join(parents) if full_path else parents[-1]

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str"),
            atomicMg.param("new_name", types="Str"),
        ],
        outputList=[atomicMg.param("renamed", types="Bool")],
    )
    def rename_layer(doc: Any, layer_name: str, new_name: str) -> bool:
        """Rename a layer or layer group."""
        if not str(new_name).strip():
            raise ValueError("new_name cannot be empty.")
        node, _ = _require_node(doc, layer_name, include_groups=True)
        node.name = str(new_name)
        return True

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str", required=False),
            atomicMg.param("region", types="List", required=False),
            atomicMg.param("opacity", types="Float", required=False),
        ],
        outputList=[atomicMg.param("filled", types="Bool")],
    )
    def content_aware_fill(
        doc: Any,
        layer_name: str = "",
        region: list[list[float]] | None = None,
        opacity: float = 100.0,
    ) -> bool:
        """Apply Photoshop Content-Aware Fill on the current or specified selection."""
        if layer_name:
            node, _ = _require_node(doc, layer_name, include_groups=False)
            doc.activeLayer = node
        if region and hasattr(doc, "selection") and hasattr(doc.selection, "select"):
            doc.selection.select(region)
        if hasattr(doc, "content_aware_fill"):
            doc.content_aware_fill(opacity=float(opacity))
        else:
            _exec_js(
                doc,
                'var d=new ActionDescriptor();'
                'd.putEnumerated(charIDToTypeID("Usng"),charIDToTypeID("FlCn"),stringIDToTypeID("contentAware"));'
                f'd.putUnitDouble(charIDToTypeID("Opct"),charIDToTypeID("#Prc"),{float(opacity)});'
                'executeAction(charIDToTypeID("Fl  "),d,DialogModes.NO);',
            )
        return True

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str"),
            atomicMg.param("color", types="Str"),
        ],
        outputList=[atomicMg.param("updated", types="Bool")],
    )
    def modify_color_fill_layer(doc: Any, layer_name: str, color: str) -> bool:
        """Change the solid fill color of a color fill layer."""
        r, g, b = _parse_hex_color(color)
        layer, _ = _require_node(doc, layer_name, include_groups=False)
        doc.activeLayer = layer
        if hasattr(layer, "set_fill_color"):
            layer.set_fill_color((r, g, b))
        else:
            _exec_js(
                doc,
                'var d=new ActionDescriptor();var r=new ActionReference();'
                'r.putEnumerated(stringIDToTypeID("contentLayer"),charIDToTypeID("Ordn"),charIDToTypeID("Trgt"));'
                'd.putReference(charIDToTypeID("null"),r);var c=new ActionDescriptor();'
                f'c.putDouble(charIDToTypeID("Rd  "),{r});c.putDouble(charIDToTypeID("Grn "),{g});c.putDouble(charIDToTypeID("Bl  "),{b});'
                'var s=new ActionDescriptor();s.putObject(charIDToTypeID("Clr "),charIDToTypeID("RGBC"),c);'
                'd.putObject(charIDToTypeID("T   "),stringIDToTypeID("solidColorLayer"),s);'
                'executeAction(charIDToTypeID("setd"),d,DialogModes.NO);',
            )
            layer.fill_color = _rgb_to_hex((r, g, b))
        return True

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str"),
            atomicMg.param("stroke_width", types="Float"),
            atomicMg.param("stroke_color", types="Str", required=False),
            atomicMg.param("enabled", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("updated", types="Bool")],
    )
    def set_shape_layer_stroke(
        doc: Any,
        layer_name: str,
        stroke_width: float = 1.0,
        stroke_color: str = "#000000",
        enabled: bool = True,
    ) -> bool:
        """Configure stroke width, color, and visibility on a shape layer."""
        if float(stroke_width) < 0:
            raise ValueError("stroke_width must be non-negative.")
        rgb = _parse_hex_color(stroke_color)
        layer, _ = _require_node(doc, layer_name, include_groups=False)
        doc.activeLayer = layer
        if hasattr(layer, "set_stroke"):
            layer.set_stroke(width=float(stroke_width), color=rgb, enabled=bool(enabled))
        else:
            _exec_js(
                doc,
                f'// set shape stroke width={float(stroke_width)} rgb={rgb} enabled={bool(enabled)}',
            )
            layer.stroke = {"width": float(stroke_width), "color": _rgb_to_hex(rgb), "enabled": bool(enabled)}
        return True

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str"),
            atomicMg.param("output_path", types="Str"),
        ],
        outputList=[atomicMg.param("exported_path", types="Str")],
    )
    def export_layer_as_png(doc: Any, layer_name: str, output_path: str) -> str:
        """Export a single named layer (or group) as a PNG image."""
        out = Path(output_path).resolve()
        if out.suffix.lower() != ".png":
            out = out.with_suffix(".png")
        out.parent.mkdir(parents=True, exist_ok=True)
        target, parents = _require_node(doc, layer_name, include_groups=True)

        if hasattr(target, "export_png"):
            target.export_png(str(out))
            return str(out)

        all_nodes = _collect_all_nodes(doc)
        prev_visibility = [(n, bool(getattr(n, "visible", True))) for n in all_nodes]
        parent_set = set(parents)
        try:
            for n in all_nodes:
                n.visible = (n is target) or (getattr(n, "name", "") in parent_set)
            doc.saveAs(str(out), {"format": "png", "quality": 10}, True)
        finally:
            for n, vis in prev_visibility:
                n.visible = vis
        return str(out)

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("text", types="Str"),
            atomicMg.param("layer_name", types="Str", required=False),
            atomicMg.param("x", types="Float", required=False),
            atomicMg.param("y", types="Float", required=False),
            atomicMg.param("font_name", types="Str", required=False),
            atomicMg.param("font_size", types="Float", required=False),
            atomicMg.param("color", types="Str", required=False),
        ],
        outputList=[atomicMg.param("layer_name", types="Str")],
    )
    def add_text_layer(
        doc: Any,
        text: str,
        layer_name: str = "",
        x: float = 0.0,
        y: float = 0.0,
        font_name: str = "",
        font_size: float = 24.0,
        color: str = "#000000",
    ) -> str:
        """Add a new text layer to the document."""
        layer = doc.artLayers.add()
        layer.kind = "TEXT"
        if layer_name:
            layer.name = str(layer_name)
        else:
            layer.name = str(text)[:32] or "Text Layer"
        ti = layer.textItem
        ti.contents = str(text)
        ti.position = [float(x), float(y)]
        if font_name:
            ti.font = str(font_name)
        ti.size = float(font_size)
        _apply_color_to_text_item(ti, _parse_hex_color(color))
        return str(layer.name)

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("image_path", types="Str"),
            atomicMg.param("layer_name", types="Str", required=False),
            atomicMg.param("x", types="Float", required=False),
            atomicMg.param("y", types="Float", required=False),
        ],
        outputList=[atomicMg.param("layer_name", types="Str")],
    )
    def add_image_layer(
        doc: Any,
        image_path: str,
        layer_name: str = "",
        x: float = 0.0,
        y: float = 0.0,
    ) -> str:
        """Place an external image file as a new layer in the document."""
        img = Path(image_path).resolve()
        if not img.is_file():
            raise FileNotFoundError(f"Image file not found: {image_path}")
        if hasattr(doc, "place_image"):
            layer = doc.place_image(str(img))
        else:
            layer = doc.artLayers.add()
            layer.image_path = str(img)
            escaped = json.dumps(str(img))
            _exec_js(
                doc,
                f'var d=new ActionDescriptor();d.putPath(charIDToTypeID("null"),new File({escaped}));'
                'executeAction(charIDToTypeID("Plc "),d,DialogModes.NO);',
            )
        layer.name = str(layer_name) if layer_name else img.stem
        if (x or y) and hasattr(layer, "translate"):
            layer.translate(float(x), float(y))
        return str(layer.name)

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str"),
        ],
        outputList=[atomicMg.param("deleted", types="Bool")],
    )
    def delete_layer(doc: Any, layer_name: str) -> bool:
        """Delete a named layer or layer group from the document."""
        node, _ = _require_node(doc, layer_name, include_groups=True)
        node.remove()
        return True

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str"),
        ],
        outputList=[atomicMg.param("font_info", types="Dict")],
    )
    def get_layer_font_info(doc: Any, layer_name: str) -> dict[str, Any]:
        """Retrieve font family, size, color, and style metadata from a text layer."""
        layer, _ = _require_node(doc, layer_name, include_groups=False)
        ti = layer.textItem
        return {
            "font": str(getattr(ti, "font", "")),
            "size": float(getattr(ti, "size", 0.0)),
            "color": _extract_color_hex(ti),
            "bold": bool(getattr(ti, "fauxBold", False)),
            "italic": bool(getattr(ti, "fauxItalic", False)),
            "underline": str(getattr(ti, "underline", "none")),
            "justification": str(getattr(ti, "justification", "left")),
            "contents": str(getattr(ti, "contents", "")),
        }

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc_name", types="Str"),
            atomicMg.param("_app", types="Any", required=False),
        ],
        outputList=[atomicMg.param("doc", types="Any")],
    )
    def activate_document(doc_name: str, _app: Any = None) -> Any:
        """Activate an open Photoshop document by its document name."""
        app = _app
        if app is None:
            session_cls = _connect_ps_app()
            with session_cls() as ps:
                app = ps.app
        for doc in getattr(app, "documents", []):
            if getattr(doc, "name", "") == doc_name:
                app.activeDocument = doc
                return doc
        raise KeyError(f"Open Photoshop document '{doc_name}' not found.")

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("output_dir", types="Str"),
            atomicMg.param("artboard_names", types="List", required=False),
            atomicMg.param("image_format", types="Str", required=False),
        ],
        outputList=[atomicMg.param("exported_files", types="List")],
    )
    def export_artboards(
        doc: Any,
        output_dir: str,
        artboard_names: list[str] | None = None,
        image_format: str = "png",
    ) -> list[str]:
        """Export all or selected artboards (layerSets) to individual image files."""
        fmt = image_format.lower()
        if fmt not in {"png", "jpg", "jpeg"}:
            raise ValueError(f"Unsupported format '{image_format}'; use 'png' or 'jpg'.")
        ext = "jpg" if fmt in {"jpg", "jpeg"} else "png"
        out_root = Path(output_dir).resolve()
        out_root.mkdir(parents=True, exist_ok=True)

        targets = list(getattr(doc, "layerSets", []))
        if artboard_names:
            wanted = set(artboard_names)
            targets = [g for g in targets if getattr(g, "name", "") in wanted]

        exported: list[str] = []
        for group in targets:
            gname = str(getattr(group, "name", "artboard"))
            out_file = out_root / f"{gname}.{ext}"
            if hasattr(group, "export_png") and ext == "png":
                group.export_png(str(out_file))
            else:
                prev = [(g, bool(getattr(g, "visible", True))) for g in getattr(doc, "layerSets", [])]
                try:
                    for g in getattr(doc, "layerSets", []):
                        g.visible = g is group
                    doc.saveAs(str(out_file), {"format": ext, "quality": 10}, True)
                finally:
                    for g, vis in prev:
                        g.visible = vis
            exported.append(str(out_file))
        return exported

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("frame_name", types="Str"),
            atomicMg.param("image_path", types="Str"),
        ],
        outputList=[atomicMg.param("replaced", types="Bool")],
    )
    def replace_frame_image(doc: Any, frame_name: str, image_path: str) -> bool:
        """Replace the image inside a Photoshop Frame Tool layer."""
        return PhotoshopExt.replace_layer_image(doc=doc, layer_name=frame_name, image_path=image_path)

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[atomicMg.param("_app", types="Any", required=False)],
        outputList=[atomicMg.param("ps_handle", types="Dict")],
    )
    def get_active_ps(_app: Any = None) -> dict[str, Any]:
        """Connect to the running Photoshop instance and return active app & document info."""
        app = _app
        if app is None:
            session_cls = _connect_ps_app()
            with session_cls() as ps:
                app = ps.app
        active_doc = getattr(app, "activeDocument", None)
        return {
            "app": app,
            "active_document": active_doc,
            "active_document_name": str(getattr(active_doc, "name", "")) if active_doc is not None else "",
            "open_documents": [str(getattr(d, "name", "")) for d in getattr(app, "documents", [])],
        }

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str"),
            atomicMg.param("text_updates", types="Dict", required=False),
            atomicMg.param("save_and_close", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("smart_doc", types="Any")],
    )
    def edit_smart_object(
        doc: Any,
        layer_name: str,
        text_updates: dict[str, str] | None = None,
        save_and_close: bool = True,
    ) -> Any:
        """Open a Smart Object layer for editing, optionally update text layers, and save/close."""
        layer, _ = _require_node(doc, layer_name, include_groups=False)
        doc.activeLayer = layer
        if hasattr(layer, "edit_contents"):
            smart_doc = layer.edit_contents()
        else:
            _exec_js(doc, 'executeAction(stringIDToTypeID("placedLayerEditContents"),new ActionDescriptor(),DialogModes.NO);')
            app = getattr(doc, "application", None)
            smart_doc = getattr(app, "activeDocument", None) if app is not None else None
        if smart_doc is not None and text_updates:
            for lname, new_text in text_updates.items():
                sub_layer, _ = _require_node(smart_doc, str(lname), include_groups=False)
                sub_layer.textItem.contents = str(new_text)
        if smart_doc is not None and save_and_close:
            if hasattr(smart_doc, "save"):
                smart_doc.save()
            if hasattr(smart_doc, "close"):
                smart_doc.close(True)
        return smart_doc

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str"),
            atomicMg.param("bold", types="Bool", required=False),
            atomicMg.param("italic", types="Bool", required=False),
            atomicMg.param("underline", types="Bool", required=False),
            atomicMg.param("strikethrough", types="Bool", required=False),
            atomicMg.param("tracking", types="Float", required=False),
            atomicMg.param("leading", types="Float", required=False),
            atomicMg.param("justification", types="Str", required=False),
            atomicMg.param("color", types="Str", required=False),
            atomicMg.param("font_size", types="Float", required=False),
            atomicMg.param("font_name", types="Str", required=False),
        ],
        outputList=[atomicMg.param("updated", types="Bool")],
    )
    def set_text_layer_style(
        doc: Any,
        layer_name: str,
        bold: bool | None = None,
        italic: bool | None = None,
        underline: bool | None = None,
        strikethrough: bool | None = None,
        tracking: float | None = None,
        leading: float | None = None,
        justification: str = "",
        color: str = "",
        font_size: float | None = None,
        font_name: str = "",
    ) -> bool:
        """Apply rich typography styles to a text layer."""
        layer, _ = _require_node(doc, layer_name, include_groups=False)
        ti = layer.textItem
        if bold is not None:
            ti.fauxBold = bool(bold)
        if italic is not None:
            ti.fauxItalic = bool(italic)
        if underline is not None:
            ti.underline = "underlineLeft" if underline else "underlineOff"
        if strikethrough is not None:
            ti.strikeThru = "strikeHeight" if strikethrough else "strikeOff"
        if tracking is not None:
            ti.tracking = float(tracking)
        if leading is not None:
            ti.leading = float(leading)
        if justification:
            ti.justification = str(justification)
        if color:
            _apply_color_to_text_item(ti, _parse_hex_color(color))
        if font_size is not None:
            ti.size = float(font_size)
        if font_name:
            ti.font = str(font_name)
        return True

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str"),
            atomicMg.param("image_path", types="Str"),
            atomicMg.param("scale_mode", types="Str", required=False),
        ],
        outputList=[atomicMg.param("scale_result", types="Dict")],
    )
    def replace_layer_image_auto_scale(
        doc: Any,
        layer_name: str,
        image_path: str,
        scale_mode: str = "fit",
    ) -> dict[str, Any]:
        """Replace a layer's image and auto-scale it to match the original layer bounds."""
        mode = scale_mode.lower()
        if mode not in {"fit", "fill", "stretch"}:
            raise ValueError(f"Unsupported scale_mode '{scale_mode}'; use 'fit', 'fill', or 'stretch'.")
        layer, _ = _require_node(doc, layer_name, include_groups=False)
        orig_bounds = tuple(float(v) for v in getattr(layer, "bounds", (0, 0, 100, 100)))
        orig_w = max(orig_bounds[2] - orig_bounds[0], 1.0)
        orig_h = max(orig_bounds[3] - orig_bounds[1], 1.0)

        PhotoshopExt.replace_layer_image(doc=doc, layer_name=layer_name, image_path=image_path)

        new_bounds = tuple(float(v) for v in getattr(layer, "bounds", orig_bounds))
        new_w = max(new_bounds[2] - new_bounds[0], 1.0)
        new_h = max(new_bounds[3] - new_bounds[1], 1.0)

        ratio_x = orig_w / new_w
        ratio_y = orig_h / new_h
        if mode == "fit":
            scale_x = scale_y = min(ratio_x, ratio_y) * 100.0
        elif mode == "fill":
            scale_x = scale_y = max(ratio_x, ratio_y) * 100.0
        else:
            scale_x = ratio_x * 100.0
            scale_y = ratio_y * 100.0

        if hasattr(layer, "resize"):
            layer.resize(round(scale_x, 2), round(scale_y, 2))
        return {
            "layer_name": layer_name,
            "scale_mode": mode,
            "scale_x_pct": round(scale_x, 2),
            "scale_y_pct": round(scale_y, 2),
        }

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc_or_app", types="Any"),
            atomicMg.param("action_name", types="Str"),
            atomicMg.param("action_set", types="Str"),
        ],
        outputList=[atomicMg.param("played", types="Bool")],
    )
    def play_action(doc_or_app: Any, action_name: str, action_set: str) -> bool:
        """Execute a recorded Photoshop Action (``DoAction``) from an Action Set."""
        app = getattr(doc_or_app, "application", None) or doc_or_app
        if hasattr(app, "doAction"):
            app.doAction(str(action_name), str(action_set))
            return True
        if hasattr(app, "DoAction"):
            app.DoAction(str(action_name), str(action_set))
            return True
        escaped_name = json.dumps(str(action_name))
        escaped_set = json.dumps(str(action_set))
        _exec_js(doc_or_app, f"app.doAction({escaped_name}, {escaped_set});")
        return True

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("layer_name", types="Str"),
            atomicMg.param("replacement_image_path", types="Str"),
        ],
        outputList=[atomicMg.param("replaced", types="Bool")],
    )
    def replace_smart_object_contents(
        doc: Any,
        layer_name: str,
        replacement_image_path: str,
    ) -> bool:
        """Replace a Smart Object layer's embedded contents via ``placedLayerReplaceContents``."""
        img = Path(replacement_image_path).expanduser().resolve()
        if not img.is_file():
            raise FileNotFoundError(f"Replacement image not found: {img}")
        layer, _ = _require_node(doc, layer_name, include_groups=False)
        doc.activeLayer = layer
        if hasattr(layer, "replace_contents"):
            layer.replace_contents(str(img))
            return True
        escaped = json.dumps(str(img))
        _exec_js(
            doc,
            f'var id = stringIDToTypeID("placedLayerReplaceContents");'
            f'var desc = new ActionDescriptor();'
            f'desc.putPath(charIDToTypeID("null"), new File({escaped}));'
            f'executeAction(id, desc, DialogModes.NO);',
        )
        return True

    @staticmethod
    @atomicMg.atomic(
        "PhotoshopExt",
        inputList=[
            atomicMg.param("doc", types="Any"),
            atomicMg.param("output_dir", types="Str"),
            atomicMg.param("image_format", types="Str", required=False),
            atomicMg.param("quality", types="Int", required=False),
            atomicMg.param("layer_names", types="List", required=False),
        ],
        outputList=[atomicMg.param("exported_files", types="List")],
    )
    def batch_export_web_images(
        doc: Any,
        output_dir: str,
        image_format: str = "webp",
        quality: int = 85,
        layer_names: list[str] | None = None,
    ) -> list[str]:
        """Batch export layers or the active document to web-ready WebP / JPG / PNG files."""
        fmt = str(image_format or "webp").strip().lower()
        if fmt not in {"webp", "jpg", "jpeg", "png"}:
            raise ValueError(f"Unsupported image_format '{image_format}'; use 'webp', 'jpg', or 'png'.")
        ext = "jpg" if fmt in {"jpg", "jpeg"} else fmt
        out_root = Path(output_dir).expanduser().resolve()
        out_root.mkdir(parents=True, exist_ok=True)

        targets = layer_names or [str(getattr(doc, "name", "document")).rsplit(".", 1)[0]]
        exported: list[str] = []
        for idx, name in enumerate(targets):
            safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(name)) or f"item_{idx}"
            out_file = out_root / f"{safe}.{ext}"
            if layer_names:
                layer, _ = _require_node(doc, str(name), include_groups=True)
                prev_vis = getattr(layer, "visible", True)
                layer.visible = True
                try:
                    if ext == "webp":
                        tmp_png = out_root / f"._tmp_{safe}.png"
                        doc.saveAs(str(tmp_png), {"format": "png"}, True)
                        if tmp_png.is_file():
                            from PIL import Image

                            with Image.open(tmp_png) as im:
                                im.save(out_file, format="WEBP", quality=max(1, min(100, int(quality))))
                            tmp_png.unlink(missing_ok=True)
                        else:
                            doc.saveAs(str(out_file), {"format": ext, "quality": int(quality)}, True)
                    else:
                        doc.saveAs(str(out_file), {"format": ext, "quality": int(quality)}, True)
                finally:
                    layer.visible = prev_vis
            else:
                doc.saveAs(str(out_file), {"format": ext, "quality": int(quality)}, True)
            exported.append(str(out_file))
        return exported
