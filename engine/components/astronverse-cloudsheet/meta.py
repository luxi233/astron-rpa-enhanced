import json
import pathlib

from astronverse.actionlib.atomic import atomicMg
from astronverse.actionlib.config import config
from astronverse.actionlib.locale import apply_locale, load_locale
from astronverse.actionlib.tree import treeMg
from astronverse.baseline.config.config import load_config
from astronverse.cloudsheet.cloud_sheet import CloudSheet
from astronverse.cloudsheet.excel_online_sheet import ExcelOnlineSheet
from astronverse.cloudsheet.google_online_sheet import GoogleOnlineSheet
from astronverse.cloudsheet.shimo_online_sheet import ShimoOnlineSheet
from astronverse.cloudsheet.synology_office_sheet import SynologyOfficeSheet
from astronverse.cloudsheet.tencent_online_sheet import TencentOnlineSheet

LANGS = ("zh_CN", "en_US")

if __name__ == "__main__":
    version = load_config("pyproject.toml")["project"]["version"]
    config.set_config_file("config.yaml")
    atomicMg.register(CloudSheet, version=version)
    atomicMg.register(ExcelOnlineSheet, version=version)
    atomicMg.register(GoogleOnlineSheet, version=version)
    atomicMg.register(ShimoOnlineSheet, version=version)
    atomicMg.register(SynologyOfficeSheet, version=version)
    atomicMg.register(TencentOnlineSheet, version=version)
    atomicMg.meta()

    base_meta: dict = json.loads(pathlib.Path("meta.json").read_text(encoding="utf-8"))
    for lang in LANGS:
        locale = load_locale(lang)
        out_dir = pathlib.Path("resources") / lang
        out_dir.mkdir(parents=True, exist_ok=True)

        meta_path = out_dir / "meta.json"
        meta_path.write_text(
            json.dumps(apply_locale(base_meta, locale), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        treeMg.root_nodes = {}
        treeMg.load_default_node_config(locale=lang)
        treeMg.build_from_meta_and_config(str(meta_path), "config.yaml")
        treeMg.meta(str(out_dir / "tree.json"))
