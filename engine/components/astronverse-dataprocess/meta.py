import json
import pathlib

from astronverse.actionlib.atomic import atomicMg
from astronverse.actionlib.config import config
from astronverse.actionlib.locale import apply_locale, load_locale
from astronverse.actionlib.tree import treeMg
from astronverse.baseline.config.config import load_config
from astronverse.dataprocess.bloom_extract_ext import BloomExtractExt
from astronverse.dataprocess.data import DataProcess
from astronverse.dataprocess.dataconvert import DataConvertProcess
from astronverse.dataprocess.dataframe_ext import DataFrameExt
from astronverse.dataprocess.datetime_ext import DateTimeExt
from astronverse.dataprocess.dict import DictProcess
from astronverse.dataprocess.dict_ext import DictExt
from astronverse.dataprocess.html_clean_ext import HtmlCleanExt
from astronverse.dataprocess.list import ListProcess
from astronverse.dataprocess.list_ext import ListExt
from astronverse.dataprocess.math import MathProcess
from astronverse.dataprocess.math_ext import MathExt
from astronverse.dataprocess.ooxml_validator_ext import OoxmlValidatorExt
from astronverse.dataprocess.query_ini_cron_ext import DataToolsExt
from astronverse.dataprocess.string import StringProcess
from astronverse.dataprocess.text_ext import TextExt
from astronverse.dataprocess.time import TimeProcess
from astronverse.dataprocess.trading_calendar_ext import TradingCalendarExt
from astronverse.dataprocess.translate_ext import TranslateExt

LANGS = ("zh_CN", "en_US")

if __name__ == "__main__":
    version = load_config("pyproject.toml")["project"]["version"]
    config.set_config_file("config.yaml")
    atomicMg.register(DataProcess, version=version)
    atomicMg.register(StringProcess, version=version)
    atomicMg.register(ListProcess, version=version)
    atomicMg.register(DictProcess, version=version)
    atomicMg.register(MathProcess, version=version)
    atomicMg.register(MathExt, version=version)
    atomicMg.register(DataConvertProcess, version=version)
    atomicMg.register(TimeProcess, version=version)
    atomicMg.register(DataFrameExt, version=version)
    atomicMg.register(DateTimeExt, version=version)
    atomicMg.register(TradingCalendarExt, version=version)
    atomicMg.register(DictExt, version=version)
    atomicMg.register(ListExt, version=version)
    atomicMg.register(TextExt, version=version)
    atomicMg.register(TranslateExt, version=version)
    atomicMg.register(BloomExtractExt, version=version)
    atomicMg.register(HtmlCleanExt, version=version)
    atomicMg.register(DataToolsExt, version=version)
    atomicMg.register(OoxmlValidatorExt, version=version)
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
