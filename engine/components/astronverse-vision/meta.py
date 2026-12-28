import json
import pathlib

from astronverse.actionlib.atomic import atomicMg
from astronverse.actionlib.config import config
from astronverse.actionlib.locale import apply_locale, load_locale
from astronverse.actionlib.tree import treeMg
from astronverse.baseline.config.config import load_config
from astronverse.vision.barcode_ext import BarcodeExt
from astronverse.vision.color import ColorVision
from astronverse.vision.cv import CV
from astronverse.vision.cv_anchor_ext import CvAnchorExt
from astronverse.vision.image_ext import ImageExt
from astronverse.vision.native_ocr_ext import NativeSystemOcrExt
from astronverse.vision.offline_ocr import OfflineOCR
from astronverse.vision.screen_condition_ext import ScreenConditionExt
from astronverse.vision.video_ext import VideoExt

LANGS = ("zh_CN", "en_US")

if __name__ == "__main__":
    version = load_config("pyproject.toml")["project"]["version"]
    config.set_config_file("config.yaml")
    atomicMg.register(CV, version=version)
    atomicMg.register(ColorVision, version=version)
    atomicMg.register(OfflineOCR, version=version)
    atomicMg.register(NativeSystemOcrExt, version=version)
    atomicMg.register(ScreenConditionExt, version=version)
    atomicMg.register(BarcodeExt, version=version)
    atomicMg.register(ImageExt, version=version)
    atomicMg.register(VideoExt, version=version)
    atomicMg.register(CvAnchorExt, version=version)
    atomicMg.meta()

    base_meta: dict = json.loads(pathlib.Path("meta.json").read_text(encoding="utf-8"))
    for lang in LANGS:
        locale = load_locale(lang)
        out_dir = pathlib.Path("resources") / lang
        out_dir.mkdir(parents=True, exist_ok=True)

        # meta.json
        meta_path = out_dir / "meta.json"
        meta_path.write_text(
            json.dumps(apply_locale(base_meta, locale), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        treeMg.root_nodes = {}
        treeMg.load_default_node_config(locale=lang)
        treeMg.build_from_meta_and_config(str(meta_path), "config.yaml")
        tree_path = out_dir / "tree.json"
        treeMg.meta(str(tree_path))
