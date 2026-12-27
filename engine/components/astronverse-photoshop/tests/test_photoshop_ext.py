"""Unit tests for PhotoshopExt (24 new) + reused Photoshop (5) = 29 instructions."""

from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any

def _ensure_actionlib_stub() -> None:
    if "astronverse.actionlib.atomic" in sys.modules:
        return
    try:
        import astronverse.actionlib.atomic  # noqa: F401
        return
    except Exception:
        pass
    actionlib_mod = sys.modules.setdefault("astronverse.actionlib", types.ModuleType("astronverse.actionlib"))
    atomic_mod = types.ModuleType("astronverse.actionlib.atomic")

    class _StubAtomicMg:
        @staticmethod
        def atomic(*_a: Any, **_kw: Any) -> Any:
            def _dec(fn: Any) -> Any:
                return fn

            return _dec

        @staticmethod
        def param(*_a: Any, **_kw: Any) -> dict[str, Any]:
            return {}

    atomic_mod.atomicMg = _StubAtomicMg  # type: ignore[attr-defined]
    actionlib_mod.atomic = atomic_mod  # type: ignore[attr-defined]
    sys.modules["astronverse.actionlib.atomic"] = atomic_mod


_ensure_actionlib_stub()

from astronverse.photoshop.photoshop import Photoshop
from astronverse.photoshop.photoshop_ext import PhotoshopExt


class _FakeRGB:
    def __init__(self, r: int = 0, g: int = 0, b: int = 0) -> None:
        self.red = r
        self.green = g
        self.blue = b


class _FakeColor:
    def __init__(self, r: int = 0, g: int = 0, b: int = 0) -> None:
        self.rgb = _FakeRGB(r, g, b)


class _FakeTextItem:
    def __init__(self, contents: str = "", font: str = "Arial", size: float = 16.0) -> None:
        self.contents = contents
        self.font = font
        self.size = size
        self.color = _FakeColor(17, 34, 51)
        self.position = [0.0, 0.0]
        self.fauxBold = False
        self.fauxItalic = False
        self.underline = "underlineOff"
        self.strikeThru = "strikeOff"
        self.tracking = 0.0
        self.leading = 20.0
        self.justification = "left"


class _FakeLayerList(list):
    def __init__(self, parent: Any, items: list[Any] | None = None) -> None:
        super().__init__(items or [])
        self._parent = parent

    def add(self) -> "_FakeLayer":
        layer = _FakeLayer(name="New Layer", parent_list=self)
        self.append(layer)
        return layer


class _FakeLayer:
    def __init__(
        self,
        name: str,
        parent_list: _FakeLayerList | None = None,
        text: str = "",
        bounds: tuple[float, float, float, float] = (0, 0, 200, 100),
        smart_doc: Any = None,
    ) -> None:
        self.name = name
        self._parent_list = parent_list
        self.visible = True
        self.kind = "NORMAL"
        self.textItem = _FakeTextItem(contents=text)
        self.bounds = bounds
        self.image_path = ""
        self.fill_color = None
        self.stroke = None
        self.resized_to: tuple[float, float] | None = None
        self.offset = [0.0, 0.0]
        self._smart_doc = smart_doc

    def remove(self) -> None:
        if self._parent_list is not None and self in self._parent_list:
            self._parent_list.remove(self)

    def translate(self, dx: float, dy: float) -> None:
        self.offset[0] += dx
        self.offset[1] += dy

    def replace_contents(self, image_path: str) -> None:
        self.image_path = image_path
        # Simulate new image having different dimensions (400x100)
        self.bounds = (0, 0, 400, 100)

    def resize(self, scale_x_pct: float, scale_y_pct: float) -> None:
        self.resized_to = (scale_x_pct, scale_y_pct)

    def set_fill_color(self, rgb: tuple[int, int, int]) -> None:
        self.fill_color = rgb

    def set_stroke(self, width: float, color: tuple[int, int, int], enabled: bool = True) -> None:
        self.stroke = {"width": width, "color": color, "enabled": enabled}

    def edit_contents(self) -> Any:
        return self._smart_doc


class _FakeLayerSet:
    def __init__(self, name: str, parent_list: list[Any] | None = None) -> None:
        self.name = name
        self._parent_list = parent_list
        self.visible = True
        self.artLayers = _FakeLayerList(self)
        self.layerSets: list[_FakeLayerSet] = []
        self.offset = [0.0, 0.0]

    def duplicate(self) -> "_FakeLayerSet":
        clone = _FakeLayerSet(name=f"{self.name} copy", parent_list=self._parent_list)
        if self._parent_list is not None:
            self._parent_list.append(clone)
        return clone

    def translate(self, dx: float, dy: float) -> None:
        self.offset[0] += dx
        self.offset[1] += dy

    def remove(self) -> None:
        if self._parent_list is not None and self in self._parent_list:
            self._parent_list.remove(self)


class _FakeSelection:
    def __init__(self) -> None:
        self.last_region = None

    def select(self, region: Any) -> None:
        self.last_region = region


class _FakeDoc:
    def __init__(self, name: str, app: Any = None) -> None:
        self.name = name
        self.application = app
        self.artLayers = _FakeLayerList(self)
        self.layerSets: list[_FakeLayerSet] = []
        self.activeLayer: Any = None
        self.selection = _FakeSelection()
        self.saved_paths: list[tuple[str, dict[str, Any], bool]] = []
        self.closed = False
        self.saved = False
        self.caf_calls: list[float] = []

    def saveAs(self, path: str, options: dict[str, Any], as_copy: bool = False) -> None:
        Path(path).write_bytes(b"FAKE_PS_OUT")
        self.saved_paths.append((path, options, as_copy))

    def save(self) -> None:
        self.saved = True

    def close(self, save_changes: bool = False) -> None:
        self.closed = True

    def content_aware_fill(self, opacity: float = 100.0) -> None:
        self.caf_calls.append(opacity)


class _FakeApp:
    def __init__(self) -> None:
        self.documents: list[_FakeDoc] = []
        self.activeDocument: _FakeDoc | None = None
        self.js_scripts: list[str] = []

    def open(self, path: str) -> _FakeDoc:
        doc = _FakeDoc(name=Path(path).name, app=self)
        self.documents.append(doc)
        self.activeDocument = doc
        return doc

    def doJavaScript(self, script: str) -> str:
        self.js_scripts.append(script)
        return "ok"


class TestPhotoshopExt(unittest.TestCase):
    def test_all_29_photoshop_instructions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            psd_path = root / "poster.psd"
            psd_path.write_bytes(b"8BPS")
            img_path = root / "banner.png"
            img_path.write_bytes(b"PNGDATA")

            app = _FakeApp()
            # Reused 1: open_document
            doc = Photoshop.open_document(file_path=str(psd_path), _app=app)
            doc2 = _FakeDoc(name="second.psd", app=app)
            app.documents.append(doc2)

            # Build layer tree: top-level + Artboard 1 + Artboard 2
            title = _FakeLayer(name="Title", parent_list=doc.artLayers, text="Hello")
            photo = _FakeLayer(name="HeroImg", parent_list=doc.artLayers, bounds=(0, 0, 200, 100))
            bg_fill = _FakeLayer(name="BgFill", parent_list=doc.artLayers)
            shape = _FakeLayer(name="BorderBox", parent_list=doc.artLayers)
            frame = _FakeLayer(name="PhotoFrame", parent_list=doc.artLayers)

            smart_inner = _FakeDoc(name="smart.psb", app=app)
            smart_text = _FakeLayer(name="InnerTitle", parent_list=smart_inner.artLayers, text="Old")
            smart_inner.artLayers.append(smart_text)
            smart_layer = _FakeLayer(name="SmartCard", parent_list=doc.artLayers, smart_doc=smart_inner)

            doc.artLayers.extend([title, photo, bg_fill, shape, frame, smart_layer])

            ab1 = _FakeLayerSet(name="Artboard 1", parent_list=doc.layerSets)
            sub_lbl = _FakeLayer(name="SubLabel", parent_list=ab1.artLayers, text="Sub")
            ab1.artLayers.append(sub_lbl)
            ab2 = _FakeLayerSet(name="Artboard 2", parent_list=doc.layerSets)
            doc.layerSets.extend([ab1, ab2])

            # 1. duplicate_artboard
            dup_name = PhotoshopExt.duplicate_artboard(
                doc=doc, artboard_name="Artboard 1", new_name="Artboard 3", offset_x=50.0, offset_y=20.0
            )
            self.assertEqual(dup_name, "Artboard 3")
            self.assertEqual(len(doc.layerSets), 3)

            # 2. save_as_psd
            saved_psd = PhotoshopExt.save_as_psd(doc=doc, output_path=str(root / "out_copy"), as_copy=True)
            self.assertTrue(saved_psd.endswith(".psd"))
            self.assertTrue(Path(saved_psd).is_file())

            # 3. get_all_layer_names
            names = PhotoshopExt.get_all_layer_names(doc=doc, include_groups=True, with_path=True)
            self.assertIn("Artboard 1/SubLabel", names)
            self.assertIn("Artboard 3", names)

            # 4. activate_layer
            self.assertTrue(PhotoshopExt.activate_layer(doc=doc, layer_name="Title"))
            self.assertIs(doc.activeLayer, title)

            # Reused 2 & 3: toggle_layer_visibility & replace_text_layer
            self.assertFalse(Photoshop.toggle_layer_visibility(doc=doc, layer_name="Title", visible=False))
            self.assertTrue(Photoshop.replace_text_layer(doc=doc, layer_name="Title", new_text="Updated"))

            # 5. get_layer_text
            self.assertEqual(PhotoshopExt.get_layer_text(doc=doc, layer_name="Title"), "Updated")

            # 6. set_text_layer_font
            self.assertTrue(
                PhotoshopExt.set_text_layer_font(
                    doc=doc, layer_name="Title", font_name="PingFangSC-Regular", font_size=32.0, color="#FF5500"
                )
            )

            # 7. get_layer_font_info
            info = PhotoshopExt.get_layer_font_info(doc=doc, layer_name="Title")
            self.assertEqual(info["font"], "PingFangSC-Regular")
            self.assertEqual(info["size"], 32.0)
            self.assertEqual(info["color"], "#FF5500")

            # 8. set_text_layer_style
            self.assertTrue(
                PhotoshopExt.set_text_layer_style(
                    doc=doc,
                    layer_name="Title",
                    bold=True,
                    italic=True,
                    underline=True,
                    strikethrough=True,
                    tracking=50.0,
                    leading=36.0,
                    justification="center",
                )
            )
            self.assertTrue(title.textItem.fauxBold)
            self.assertEqual(title.textItem.justification, "center")

            # 9. get_layer_group
            self.assertEqual(PhotoshopExt.get_layer_group(doc=doc, layer_name="SubLabel"), "Artboard 1")
            self.assertEqual(PhotoshopExt.get_layer_group(doc=doc, layer_name="Title"), "")

            # 10. rename_layer
            self.assertTrue(PhotoshopExt.rename_layer(doc=doc, layer_name="SubLabel", new_name="SubTitle"))
            self.assertEqual(sub_lbl.name, "SubTitle")

            # 11. replace_layer_image
            self.assertTrue(
                PhotoshopExt.replace_layer_image(doc=doc, layer_name="HeroImg", image_path=str(img_path))
            )
            self.assertEqual(photo.image_path, str(img_path.resolve()))

            # 12. replace_layer_image_auto_scale
            photo.bounds = (0, 0, 200, 100)
            scale_res = PhotoshopExt.replace_layer_image_auto_scale(
                doc=doc, layer_name="HeroImg", image_path=str(img_path), scale_mode="fit"
            )
            self.assertEqual(scale_res["scale_x_pct"], 50.0)
            self.assertEqual(photo.resized_to, (50.0, 50.0))

            # 13. replace_frame_image
            self.assertTrue(
                PhotoshopExt.replace_frame_image(doc=doc, frame_name="PhotoFrame", image_path=str(img_path))
            )
            self.assertEqual(frame.image_path, str(img_path.resolve()))

            # 14. content_aware_fill
            self.assertTrue(
                PhotoshopExt.content_aware_fill(
                    doc=doc, layer_name="HeroImg", region=[[0, 0], [10, 0], [10, 10], [0, 10]], opacity=90.0
                )
            )
            self.assertEqual(doc.caf_calls, [90.0])

            # 15. modify_color_fill_layer
            self.assertTrue(PhotoshopExt.modify_color_fill_layer(doc=doc, layer_name="BgFill", color="#00AAFF"))
            self.assertEqual(bg_fill.fill_color, (0, 170, 255))

            # 16. set_shape_layer_stroke
            self.assertTrue(
                PhotoshopExt.set_shape_layer_stroke(
                    doc=doc, layer_name="BorderBox", stroke_width=3.5, stroke_color="#222222", enabled=True
                )
            )
            self.assertEqual(shape.stroke["width"], 3.5)

            # 17. export_layer_as_png
            layer_png = PhotoshopExt.export_layer_as_png(
                doc=doc, layer_name="Title", output_path=str(root / "title_only.png")
            )
            self.assertTrue(Path(layer_png).is_file())
            self.assertFalse(title.visible)  # Restored previous visibility

            # 18. add_text_layer
            added_text = PhotoshopExt.add_text_layer(
                doc=doc, text="Watermark", layer_name="WM", x=10, y=20, font_name="Helvetica", font_size=18, color="#FFFFFF"
            )
            self.assertEqual(added_text, "WM")

            # 19. add_image_layer
            added_img = PhotoshopExt.add_image_layer(
                doc=doc, image_path=str(img_path), layer_name="Logo", x=5, y=5
            )
            self.assertEqual(added_img, "Logo")

            # 20. delete_layer
            self.assertTrue(PhotoshopExt.delete_layer(doc=doc, layer_name="WM"))
            self.assertNotIn("WM", PhotoshopExt.get_all_layer_names(doc=doc))

            # 21. activate_document
            switched = PhotoshopExt.activate_document(doc_name="second.psd", _app=app)
            self.assertIs(switched, doc2)
            self.assertIs(app.activeDocument, doc2)

            # 22. get_active_ps
            ps_info = PhotoshopExt.get_active_ps(_app=app)
            self.assertEqual(ps_info["active_document_name"], "second.psd")
            self.assertEqual(ps_info["open_documents"], ["poster.psd", "second.psd"])

            # 23. export_artboards
            ab_files = PhotoshopExt.export_artboards(
                doc=doc, output_dir=str(root / "artboards"), artboard_names=["Artboard 1", "Artboard 2"], image_format="png"
            )
            self.assertEqual(len(ab_files), 2)
            self.assertTrue(all(Path(p).is_file() for p in ab_files))

            # 24. edit_smart_object
            edited = PhotoshopExt.edit_smart_object(
                doc=doc, layer_name="SmartCard", text_updates={"InnerTitle": "NewSmart"}, save_and_close=True
            )
            self.assertIs(edited, smart_inner)
            self.assertEqual(smart_text.textItem.contents, "NewSmart")
            self.assertTrue(smart_inner.saved)
            self.assertTrue(smart_inner.closed)

            # Reused 4 & 5: export_image & close_document
            exp_img = Photoshop.export_image(doc=doc, output_path=str(root / "full.jpg"), image_format="jpg")
            self.assertTrue(Path(exp_img).is_file())
            Photoshop.close_document(doc=doc, save_changes=False)
            self.assertTrue(doc.closed)


if __name__ == "__main__":
    unittest.main()
