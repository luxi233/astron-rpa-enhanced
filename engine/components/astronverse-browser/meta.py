import json
import pathlib

from astronverse.actionlib.atomic import atomicMg
from astronverse.actionlib.config import config
from astronverse.actionlib.locale import apply_locale, apply_types_locale, load_locale
from astronverse.actionlib.tree import treeMg
from astronverse.actionlib.types import typesMg
from astronverse.baseline.config.config import load_config
from astronverse.browser.ai_judgment_assoc_ext import AiJudgmentAssocExt
from astronverse.browser.browser import Browser
from astronverse.browser.browser_dialog import BrowserDialog
from astronverse.browser.browser_element import BrowserElement
from astronverse.browser.browser_script import BrowserScript
from astronverse.browser.browser_software import BrowserSoftware
from astronverse.browser.browser_batch_ext import UnifiedBrowserBatchExt
from astronverse.browser.browser_tactical_ext import BrowserTacticalExt
from astronverse.browser.browser_takeover_ext import BrowserTakeoverExt
from astronverse.browser.browser_use_snapshot import BrowserUseBridge
from astronverse.browser.browser_window_ext import BrowserWindowExt
from astronverse.browser.canvas_table_ext import CanvasTableExt
from astronverse.browser.cef_attach_ext import CefBridgeExt
from astronverse.browser.core.cdp_backend import ControlledBrowser
from astronverse.browser.core.chart_extractor import ChartDataExtractor
from astronverse.browser.core.cookie_auth import CookieAuth
from astronverse.browser.core.cross_origin_xpath import CrossOriginXPath
from astronverse.browser.core.lazy_load_web import LazyLoadWeb
from astronverse.browser.core.pagination_ext import PaginationExt
from astronverse.browser.core.smart_locator import SmartLocator
from astronverse.browser.core.smart_popup_guard import SmartPopupGuard
from astronverse.browser.core.wait_any_web import WaitAnyWeb
from astronverse.browser.core.web_ext import WebExt
from astronverse.browser.core.web_scraper import WebScraper
from astronverse.browser.date_picker_ext import DatePickerExt
from astronverse.browser.element_healer import ElementHealer
from astronverse.browser.enterprise_web_ext import EnterpriseWebExt
from astronverse.browser.fingerprint_browser import FingerprintBrowser
from astronverse.browser.ie_browser_ext import IeBrowserExt
from astronverse.browser.smart_datepicker_ext import SmartDatePickerExt

LANGS = ("zh_CN", "en_US")


if __name__ == "__main__":
    version = load_config("pyproject.toml")["project"]["version"]

    config.set_config_file("config.yaml")
    atomicMg.register(BrowserElement, version=version)
    atomicMg.register(BrowserSoftware, version=version)
    atomicMg.register(BrowserScript, version=version)
    atomicMg.register(BrowserDialog, version=version)
    atomicMg.register(ControlledBrowser, version=version)
    atomicMg.register(ChartDataExtractor, version=version)
    atomicMg.register(CookieAuth, version=version)
    atomicMg.register(CrossOriginXPath, version=version)
    atomicMg.register(LazyLoadWeb, version=version)
    atomicMg.register(PaginationExt, version=version)
    atomicMg.register(SmartLocator, version=version)
    atomicMg.register(SmartPopupGuard, version=version)
    atomicMg.register(WaitAnyWeb, version=version)
    atomicMg.register(WebExt, version=version)
    atomicMg.register(WebScraper, version=version)
    atomicMg.register(BrowserWindowExt, version=version)
    atomicMg.register(CanvasTableExt, version=version)
    atomicMg.register(DatePickerExt, version=version)
    atomicMg.register(FingerprintBrowser, version=version)
    atomicMg.register(AiJudgmentAssocExt, version=version)
    atomicMg.register(BrowserTacticalExt, version=version)
    atomicMg.register(BrowserUseBridge, version=version)
    atomicMg.register(CefBridgeExt, version=version)
    atomicMg.register(ElementHealer, version=version)
    atomicMg.register(SmartDatePickerExt, version=version)
    atomicMg.register(IeBrowserExt, version=version)
    atomicMg.register(UnifiedBrowserBatchExt, version=version)
    atomicMg.register(BrowserTakeoverExt, version=version)
    atomicMg.register(EnterpriseWebExt, version=version)
    atomicMg.meta("meta.json")
    base_meta: dict = json.loads(pathlib.Path("meta.json").read_text(encoding="utf-8"))

    typesMg.register_types(Browser, version=version, channel="global", template="Browser对象")
    raw_types: dict = json.loads(typesMg.json())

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

        # meta_type.json
        type_path = out_dir / "meta_type.json"
        type_path.write_text(
            json.dumps(apply_types_locale(raw_types, locale), ensure_ascii=False),
            encoding="utf-8",
        )
