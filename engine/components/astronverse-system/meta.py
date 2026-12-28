import json
import pathlib

from astronverse.actionlib.atomic import atomicMg
from astronverse.actionlib.config import config
from astronverse.actionlib.locale import apply_locale, load_locale
from astronverse.actionlib.tree import treeMg
from astronverse.baseline.config.config import load_config
from astronverse.system.app_info_ext import AppInfoExt
from astronverse.system.app_ops import AppOps
from astronverse.system.asset_store import AssetCenter
from astronverse.system.clipboard import Clipboard
from astronverse.system.com_serial_ext import ComSerialExt
from astronverse.system.compress import Compress
from astronverse.system.computer_ext import ComputerExt
from astronverse.system.credential_ext import CredentialExt
from astronverse.system.data_trim_ext import DataTrimExt
from astronverse.system.file import File
from astronverse.system.file_ext import FileExt
from astronverse.system.folder import Folder
from astronverse.system.office_convert_ext import OfficeConvertExt
from astronverse.system.office_sys_ext import OfficeSystemExt
from astronverse.system.printer_ext import PrinterExt
from astronverse.system.process import Process
from astronverse.system.process_manager import ProcessManager
from astronverse.system.screen_keepalive_ext import ScreenKeepAliveExt
from astronverse.system.system import System
from astronverse.system.system_ops import SystemOps
from astronverse.system.usbhub_roi_ext import BusinessMetricsExt, UsbHubExt
from astronverse.system.work_queue import WorkQueue

LANGS = ("zh_CN", "en_US")

if __name__ == "__main__":
    version = load_config("pyproject.toml")["project"]["version"]
    config.set_config_file("config.yaml")
    atomicMg.register(Clipboard, group_key="System", version=version)
    atomicMg.register(Compress, group_key="System", version=version)
    atomicMg.register(ComputerExt, version=version)
    atomicMg.register(File, group_key="File", version=version)
    atomicMg.register(Folder, group_key="Folder", version=version)
    atomicMg.register(Process, group_key="System", version=version)
    atomicMg.register(ProcessManager, version=version)
    atomicMg.register(System, group_key="System", version=version)
    atomicMg.register(SystemOps, group_key="System", version=version)
    atomicMg.register(AppOps, group_key="System", version=version)
    atomicMg.register(WorkQueue, group_key="System", version=version)
    atomicMg.register(AppInfoExt, version=version)
    atomicMg.register(CredentialExt, version=version)
    atomicMg.register(FileExt, version=version)
    atomicMg.register(PrinterExt, version=version)
    atomicMg.register(OfficeSystemExt, version=version)
    atomicMg.register(AssetCenter, version=version)
    atomicMg.register(ComSerialExt, version=version)
    atomicMg.register(DataTrimExt, version=version)
    atomicMg.register(OfficeConvertExt, version=version)
    atomicMg.register(UsbHubExt, version=version)
    atomicMg.register(BusinessMetricsExt, version=version)
    atomicMg.register(ScreenKeepAliveExt, version=version)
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
