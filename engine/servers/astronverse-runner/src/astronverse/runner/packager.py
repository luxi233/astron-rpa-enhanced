"""Standalone Windows EXE / self-contained flow bundle packager for AstronRPA.

Supports pre-flight dependency & version-conflict checking, automatic browser usage
detection for bundle trimming, startup/UAC/auto-update manifest generation (`start.ini`),
fast prebuilt host-reuse packaging, and PyInstaller `.spec` / `build_exe.bat` generation.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib.metadata
import importlib.util
import json
import os
import py_compile
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

from astronverse.local_mcp.catalog import AtomicCatalog
from astronverse.runner.runtime import pack_standalone_bundle
from astronverse.runner.standalone_http import render_standalone_api_doc_html

_BROWSER_HINTS = ("playwright", "ControlledBrowser", "BrowserSoftware", "BrowserElement", "astronverse.browser")
_PINNED_REQ_RE = re.compile(r"^\s*([A-Za-z0-9_.-]+)\s*==\s*([A-Za-z0-9_.*+-]+)")
_HOST_EXE_NAME = "astron_flow_host.exe"
_ASTRON_IMPORT_RE = re.compile(r"\b(?:from|import)\s+(astronverse\.[A-Za-z0-9_.]+)")
BUNDLE_OVERLAY_MAGIC = b"ASTRON_BUNDLE_V1"
BUNDLE_FOOTER_STRUCT = struct.Struct("<16sQQ64s")
BUNDLE_FOOTER_SIZE = BUNDLE_FOOTER_STRUCT.size  # 96 bytes


def find_prebuilt_host_exe() -> Path | None:
    """Locate the precompiled native Windows flow host launcher (`astron_flow_host.exe`)."""
    candidates: list[Path] = []

    env_host = os.environ.get("ASTRON_FLOW_HOST_EXE", "").strip()
    if env_host:
        candidates.append(Path(env_host).expanduser())

    env_res = os.environ.get("ASTRON_RESOURCE_DIR", "").strip()
    if env_res:
        candidates.append(Path(env_res).expanduser() / _HOST_EXE_NAME)

    py_dir = Path(sys.executable).resolve().parent
    candidates.append(py_dir / _HOST_EXE_NAME)
    candidates.append(py_dir.parent / "resources" / _HOST_EXE_NAME)
    candidates.append(py_dir.parent / _HOST_EXE_NAME)

    here = Path(__file__).resolve()
    candidates.append(here.parent / "host" / _HOST_EXE_NAME)
    for anc in here.parents:
        cand = anc / "resources" / _HOST_EXE_NAME
        if cand not in candidates:
            candidates.append(cand)
        if (anc / "engine").is_dir() and (anc / "frontend").is_dir():
            break

    for path in candidates:
        try:
            if path.is_file() and path.stat().st_size > 0:
                return path.resolve()
        except OSError:
            continue
    return None


_CORE_ASTRON_SUBPKGS = frozenset(
    {
        "actionlib",
        "baseline",
        "browser_bridge",
        "browser_plugin",
        "executor",
        "local_mcp",
        "locator",
        "picker",
        "runner",
        "scheduler",
        "trigger",
        "vision_picker",
        "websocket_client",
        "websocket_server",
        "workflowlib",
    }
)


def _detect_used_astron_subpkgs(out_dir: Path) -> set[str]:
    """Detect which ``astronverse.<subpkg>`` component namespaces are referenced by the exported flow."""
    used: set[str] = set(_CORE_ASTRON_SUBPKGS)
    for f in out_dir.rglob("*"):
        if not f.is_file() or f.suffix not in {".py", ".json"}:
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for match in _ASTRON_IMPORT_RE.findall(text):
            parts = match.split(".")
            if len(parts) >= 2:
                used.add(parts[1])
        # Also map well-known atomic class prefixes in processes.json / flow.json
        for hint, subpkg in (
            ("Browser", "browser"),
            ("ControlledBrowser", "browser"),
            ("Excel", "excel"),
            ("WpsOnline", "wpsonline"),
            ("CloudSheet", "cloudsheet"),
            ("Database", "database"),
            ("OfflineOCR", "vision"),
            ("ImageExt", "vision"),
            ("VideoExt", "vision"),
            ("Word", "word"),
            ("Pdf", "pdf"),
            ("PowerPoint", "ppt"),
            ("PptExt", "ppt"),
            ("MobileDevice", "mobile"),
            ("Feishu", "feishu"),
            ("DingTalk", "dingtalk"),
            ("WeCom", "wecom"),
            ("FinanceOps", "finance"),
            ("EcommerceOps", "ecommerce"),
            ("Photoshop", "photoshop"),
            ("SapAutomation", "sap"),
            ("DesktopProbe", "desktop_probe"),
            ("System", "system"),
            ("Window", "window"),
            ("WinEle", "winelement"),
            ("Dialog", "dialog"),
            ("Archive", "archive"),
            ("Encrypt", "encrypt"),
            ("DataProcess", "dataprocess"),
            ("DataTable", "datatable"),
            ("AIOps", "ai"),
            ("OfflineNLP", "ai"),
            ("ScreenAgent", "ai"),
        ):
            if hint in text:
                used.add(subpkg)
    return used


_HEAVY_OPTIONAL_DIST_RULES: dict[str, tuple[set[str], set[str]]] = {
    # dist_prefix_lower -> (astron subpkgs that need it, third-party module hints that need it)
    "playwright": ({"browser"}, {"playwright"}),
    "cv2": ({"vision", "verifycode", "ai"}, {"cv2", "opencv-python"}),
    "opencv_python": ({"vision", "verifycode", "ai"}, {"cv2", "opencv-python"}),
    "onnxruntime": ({"vision", "verifycode"}, {"onnxruntime", "rapidocr_onnxruntime", "rapidocr-onnxruntime", "ddddocr"}),
    "rapidocr_onnxruntime": ({"vision"}, {"rapidocr_onnxruntime", "rapidocr-onnxruntime"}),
    "ddddocr": ({"vision", "verifycode"}, {"ddddocr"}),
    "fitz": ({"pdf"}, {"fitz", "PyMuPDF", "pymupdf"}),
    "pymupdf": ({"pdf"}, {"fitz", "PyMuPDF", "pymupdf"}),
    "pypdf": ({"pdf"}, {"pypdf", "PyPDF2"}),
    "openpyxl": ({"excel", "datatable", "vision"}, {"openpyxl"}),
    "docx": ({"word"}, {"docx", "python-docx"}),
    "pptx": ({"ppt"}, {"pptx", "python-pptx"}),
    "lark_oapi": ({"feishu"}, {"lark_oapi", "lark-oapi"}),
    "dingtalk_stream": ({"dingtalk"}, {"dingtalk_stream", "dingtalk-stream"}),
    "photoshop": ({"photoshop"}, {"photoshop", "photoshop-python-api"}),
    "qiniu": ({"network"}, {"qiniu"}),
}


def compute_prunable_third_party_dirs(
    used_astron_subpkgs: set[str],
    third_party_packages: list[str] | set[str],
) -> set[str]:
    """Return heavy optional ``site-packages`` directory prefixes safe to prune for this flow."""
    used_tp = {str(p).strip().lower().replace("-", "_") for p in third_party_packages}
    prunable: set[str] = set()
    for prefix, (req_subpkgs, req_tp) in _HEAVY_OPTIONAL_DIST_RULES.items():
        norm_req_tp = {t.lower().replace("-", "_") for t in req_tp}
        if not (used_astron_subpkgs & req_subpkgs) and not (used_tp & norm_req_tp):
            prunable.add(prefix)
    return prunable


def build_locked_requirements(third_party_packages: list[str]) -> str:
    """Resolve currently installed versions for AST-detected third-party packages."""
    lines = ["# Auto-generated by AstronRPA AST dependency scanner"]
    for pkg in sorted({str(p).strip() for p in third_party_packages if str(p).strip()}):
        try:
            ver = importlib.metadata.version(pkg)
            lines.append(f"{pkg}=={ver}")
        except importlib.metadata.PackageNotFoundError:
            lines.append(pkg)
    return "\n".join(lines) + "\n"


def _copy_portable_runtime(
    dst_dir: Path,
    keep_astron_subpkgs: set[str] | None = None,
    prune_third_party_prefixes: set[str] | None = None,
) -> Path:
    """Copy the current Python runtime into `<dst_dir>/runtime`, pruning caches, tests, and unused components."""
    src_root = Path(sys.executable).resolve().parent
    runtime_dst = dst_dir / "runtime"
    if runtime_dst.exists():
        shutil.rmtree(runtime_dst)

    prune_prefixes = {p.lower().replace("-", "_") for p in (prune_third_party_prefixes or set())}

    def _ignore(directory: str, names: list[str]) -> set[str]:
        skip = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "pip", "tests"}
        ignored: set[str] = set()
        dir_path = Path(directory)
        is_astron_ns = dir_path.name == "astronverse" and dir_path.parent.name == "site-packages"
        is_site_packages = dir_path.name == "site-packages"
        for name in names:
            if name in skip or name.endswith((".pyc", ".pyo", ".pdb")):
                ignored.add(name)
            elif is_astron_ns and keep_astron_subpkgs is not None:
                if not name.startswith("_") and (dir_path / name).is_dir() and name not in keep_astron_subpkgs:
                    ignored.add(name)
            elif is_site_packages and prune_prefixes:
                norm_name = name.lower().replace("-", "_")
                base_mod = norm_name.split(".", 1)[0]
                if base_mod in prune_prefixes or any(norm_name.startswith(f"{pref}-") or norm_name.startswith(f"{pref}_") for pref in prune_prefixes):
                    ignored.add(name)
        return ignored

    shutil.copytree(src_root, runtime_dst, ignore=_ignore, dirs_exist_ok=True)
    return runtime_dst


def _detect_hidden_imports(out_dir: Path) -> list[str]:
    """Collect uvicorn + astronverse dynamic imports needed by PyInstaller specs."""
    hidden = {
        "uvicorn",
        "uvicorn.logging",
        "uvicorn.loops",
        "uvicorn.loops.auto",
        "uvicorn.protocols",
        "uvicorn.protocols.http",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan",
        "uvicorn.lifespan.on",
        "fastapi",
        "pydantic",
        "astronverse.runner",
        "astronverse.runner.api",
        "astronverse.runner.runtime",
    }
    for py_file in out_dir.rglob("*.py"):
        try:
            text = py_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for match in _ASTRON_IMPORT_RE.findall(text):
            parts = match.split(".")
            if len(parts) >= 2:
                hidden.add(".".join(parts[:2]))
            hidden.add(match)
    return sorted(hidden)


def preflight_package_check(flow_dir: Path | str) -> dict[str, Any]:
    """Scan a flow directory before packaging for missing deps, version conflicts, and browser usage."""
    root = Path(flow_dir).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Flow directory not found: {root}")

    from astronverse.scheduler.utils.dependency_scanner import scan_dependencies

    dep_report = scan_dependencies(target_path=root, use_cache=False)

    uses_browser = False
    for f in root.rglob("*"):
        if f.is_file() and f.suffix in {".py", ".json"}:
            text = f.read_text(encoding="utf-8", errors="ignore")
            if any(hint in text for hint in _BROWSER_HINTS):
                uses_browser = True
                break

    version_conflicts: list[dict[str, str]] = []
    req_file = root / "requirements.txt"
    if req_file.is_file():
        for line in req_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            m = _PINNED_REQ_RE.match(line)
            if not m:
                continue
            pkg_name, required_ver = m.group(1), m.group(2)
            try:
                installed_ver = importlib.metadata.version(pkg_name)
                if installed_ver != required_ver:
                    version_conflicts.append(
                        {"package": pkg_name, "required": required_ver, "installed": installed_ver}
                    )
            except importlib.metadata.PackageNotFoundError:
                pass

    return {
        "flow_dir": str(root),
        "uses_browser": uses_browser,
        "missing_packages": dep_report["missing_packages"],
        "third_party_packages": dep_report["third_party_packages"],
        "version_conflicts": version_conflicts,
        "parse_errors": dep_report["parse_errors"],
        "ready_to_package": len(dep_report["missing_packages"]) == 0 and len(version_conflicts) == 0,
    }


def append_pe_overlay_bundle(
    host_exe: Path | str,
    stage_dir: Path | str,
    out_exe: Path | str,
    hide_source: bool = False,
) -> dict[str, Any]:
    """Pack ``stage_dir`` into a ZIP payload appended to ``host_exe`` with a 96-byte ``ASTRON_BUNDLE_V1`` footer."""
    host_path = Path(host_exe).resolve()
    src_root = Path(stage_dir).resolve()
    dst_exe = Path(out_exe).resolve()
    dst_exe.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(prefix="astron_overlay_", suffix=".zip", delete=False) as tmp_zip:
        tmp_zip_path = Path(tmp_zip.name)

    archived_count = 0
    try:
        with zipfile.ZipFile(tmp_zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for item in sorted(src_root.rglob("*")):
                if not item.is_file():
                    continue
                if any(part == "__pycache__" for part in item.parts):
                    continue
                rel = item.relative_to(src_root)
                rel_posix = rel.as_posix()
                if rel_posix.endswith((".spec", "build_exe.bat")):
                    continue
                if len(rel.parts) == 1 and item.suffix.lower() == ".exe":
                    continue
                if hide_source and item.suffix == ".py" and "runtime" not in rel.parts and "builtin_browser" not in rel.parts:
                    pyc_tmp = src_root / "__pycache__" / f"{item.stem}.overlay.pyc"
                    pyc_tmp.parent.mkdir(parents=True, exist_ok=True)
                    py_compile.compile(str(item), cfile=str(pyc_tmp), doraise=True)
                    zf.writestr(rel.with_suffix(".pyc").as_posix(), pyc_tmp.read_bytes())
                    pyc_tmp.unlink(missing_ok=True)
                else:
                    zf.write(item, arcname=rel_posix)
                archived_count += 1

        hasher = hashlib.sha256()
        payload_size = tmp_zip_path.stat().st_size
        with tmp_zip_path.open("rb") as zf_in:
            while True:
                chunk = zf_in.read(1024 * 1024)
                if not chunk:
                    break
                hasher.update(chunk)
        sha256_hex = hasher.hexdigest().lower()

        payload_offset = host_path.stat().st_size
        footer = BUNDLE_FOOTER_STRUCT.pack(
            BUNDLE_OVERLAY_MAGIC,
            payload_offset,
            payload_size,
            sha256_hex.encode("ascii"),
        )
        with dst_exe.open("wb") as out_f:
            with host_path.open("rb") as host_f:
                shutil.copyfileobj(host_f, out_f, length=1024 * 1024)
            with tmp_zip_path.open("rb") as zip_f:
                shutil.copyfileobj(zip_f, out_f, length=1024 * 1024)
            out_f.write(footer)
    finally:
        tmp_zip_path.unlink(missing_ok=True)

    return {
        "exe_path": str(dst_exe),
        "payload_offset": payload_offset,
        "payload_size": payload_size,
        "sha256": sha256_hex,
        "file_count": archived_count,
        "total_size": dst_exe.stat().st_size,
    }


def inspect_pe_overlay_bundle(exe_path: Path | str) -> dict[str, Any] | None:
    """Inspect and validate a 96-byte ``ASTRON_BUNDLE_V1`` PE overlay footer on an EXE."""
    p = Path(exe_path).resolve()
    if not p.is_file():
        return None
    total_size = p.stat().st_size
    if total_size < BUNDLE_FOOTER_SIZE:
        return None
    with p.open("rb") as f:
        f.seek(total_size - BUNDLE_FOOTER_SIZE)
        raw = f.read(BUNDLE_FOOTER_SIZE)
    magic, offset, size, sha_bytes = BUNDLE_FOOTER_STRUCT.unpack(raw)
    if magic != BUNDLE_OVERLAY_MAGIC:
        return None
    if offset == 0 or size == 0 or offset + size + BUNDLE_FOOTER_SIZE != total_size:
        return None
    sha_hex = sha_bytes.decode("ascii", errors="ignore").lower()
    if len(sha_hex) != 64:
        return None
    return {
        "magic": magic.decode("ascii"),
        "payload_offset": offset,
        "payload_size": size,
        "sha256": sha_hex,
        "total_size": total_size,
    }


def _render_entry_script(
    exe_name: str,
    port: int,
    auto_run: bool,
    delay_seconds: int,
    finish_exit: bool,
) -> str:
    return (
        '"""Standalone executable entrypoint for AstronRPA bundled flow."""\n\n'
        "from __future__ import annotations\n\n"
        "import argparse\n"
        "import configparser\n"
        "import importlib.util\n"
        "import json\n"
        "import os\n"
        "import runpy\n"
        "import shutil\n"
        "import socket\n"
        "import subprocess\n"
        "import sys\n"
        "import tempfile\n"
        "import threading\n"
        "import time\n"
        "import webbrowser\n"
        "from pathlib import Path\n\n\n"
        "def _resolve_bundle_root() -> Path:\n"
        '    env_dir = os.environ.get("ASTRON_FLOW_BUNDLE_DIR", "").strip()\n'
        "    if env_dir:\n"
        "        p = Path(env_dir).resolve()\n"
        "        if p.is_dir():\n"
        "            return p\n"
        '    meipass = getattr(sys, "_MEIPASS", None)\n'
        "    if meipass:\n"
        "        return Path(meipass).resolve()\n"
        "    return Path(__file__).resolve().parent\n\n\n"
        "def _load_start_ini(bundle_root: Path) -> dict[str, str]:\n"
        '    ini_path = bundle_root / "start.ini"\n'
        "    if not ini_path.is_file():\n"
        "        return {}\n"
        "    parser = configparser.ConfigParser()\n"
        '    parser.read(ini_path, encoding="utf-8")\n'
        '    if parser.has_section("app"):\n'
        '        return dict(parser.items("app"))\n'
        "    return {}\n\n\n"
        "def _as_bool(val: str | None, default: bool = False) -> bool:\n"
        "    if val is None:\n"
        "        return default\n"
        '    return str(val).strip().lower() in {"1", "true", "yes", "on"}\n\n\n'
        "def _execute_bundled_main(bundle_root: Path) -> int:\n"
        '    main_py = bundle_root / "main.py"\n'
        '    main_pyc = bundle_root / "main.pyc"\n'
        "    if not main_py.is_file() and not main_pyc.is_file():\n"
        '        print(f"[AstronRPA] 未找到流程入口文件: {main_py}", file=sys.stderr)\n'
        "        return 1\n"
        "    if str(bundle_root) not in sys.path:\n"
        "        sys.path.insert(0, str(bundle_root))\n"
        '    mod_dir = bundle_root / "modules"\n'
        "    if mod_dir.is_dir() and str(mod_dir) not in sys.path:\n"
        "        sys.path.insert(0, str(mod_dir))\n"
        "    try:\n"
        "        if main_py.is_file():\n"
        '            ns = runpy.run_path(str(main_py), run_name="__astron_bundle__")\n'
        '            fn = ns.get("main") or ns.get("run_flow")\n'
        "        else:\n"
        '            spec = importlib.util.spec_from_file_location("__astron_bundle__", str(main_pyc))\n'
        "            if spec is None or spec.loader is None:\n"
        '                raise RuntimeError("无法加载编译后的 main.pyc")\n'
        "            mod = importlib.util.module_from_spec(spec)\n"
        "            spec.loader.exec_module(mod)\n"
        '            fn = getattr(mod, "main", None) or getattr(mod, "run_flow", None)\n'
        "        if callable(fn):\n"
        "            res = fn()\n"
        "            if res is not None:\n"
        "                print(json.dumps(res, ensure_ascii=False, default=str))\n"
        "        return 0\n"
        "    except Exception as exc:\n"
        '        print(f"[AstronRPA] 流程执行失败: {exc}", file=sys.stderr)\n'
        "        return 1\n\n\n"
        "def _maybe_apply_hot_update(bundle_root: Path, ini: dict[str, str]) -> bool:\n"
        '    update_url = str(ini.get("update_url") or "").strip()\n'
        "    if not update_url:\n"
        "        return False\n"
        "    import hashlib, io, urllib.request, zipfile\n"
        "    try:\n"
        '        manifest_url = update_url if update_url.endswith(".json") else (update_url.rstrip("/") + "/manifest.json")\n'
        "        with urllib.request.urlopen(manifest_url, timeout=5) as resp:\n"
        '            remote = json.loads(resp.read().decode("utf-8", errors="replace"))\n'
        '        local_mf = bundle_root / "package_manifest.json"\n'
        '        local = json.loads(local_mf.read_text(encoding="utf-8")) if local_mf.is_file() else {}\n'
        '        remote_ver = str(remote.get("version") or "")\n'
        '        local_ver = str(local.get("version") or "")\n'
        '        pkg_url = str(remote.get("download_url") or remote.get("url") or "").strip()\n'
        "        if not pkg_url or (remote_ver and remote_ver == local_ver):\n"
        "            return False\n"
        "        with urllib.request.urlopen(pkg_url, timeout=30) as zresp:\n"
        "            blob = zresp.read()\n"
        '        want_sha = str(remote.get("sha256") or "").strip().lower()\n'
        "        if want_sha and hashlib.sha256(blob).hexdigest().lower() != want_sha:\n"
        '            print("[AstronRPA] 热更新包校验失败，已跳过。", file=sys.stderr)\n'
        "            return False\n"
        "        with zipfile.ZipFile(io.BytesIO(blob)) as zf:\n"
        "            for info in zf.infolist():\n"
        "                dest = (bundle_root / info.filename).resolve()\n"
        "                if bundle_root.resolve() not in dest.parents and dest != bundle_root.resolve():\n"
        "                    continue\n"
        "                if info.is_dir():\n"
        "                    dest.mkdir(parents=True, exist_ok=True)\n"
        "                else:\n"
        "                    dest.parent.mkdir(parents=True, exist_ok=True)\n"
        "                    dest.write_bytes(zf.read(info.filename))\n"
        '        local["version"] = remote_ver or local_ver\n'
        '        local_mf.write_text(json.dumps(local, ensure_ascii=False, indent=2), encoding="utf-8")\n'
        '        print(f"[AstronRPA] 已自动完成热更新 -> {remote_ver}")\n'
        "        return True\n"
        "    except Exception:\n"
        "        return False\n\n\n"
        f"""def _pick_available_port(host: str, preferred_port: int) -> int:
    for cand in range(int(preferred_port), int(preferred_port) + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, cand))
                return cand
            except OSError:
                continue
    return int(preferred_port)


def _hide_windows_console() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)
    except Exception:
        pass


def _ensure_stdio(bundle_root: Path) -> None:
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        log_fp = open(bundle_root / "runtime.log", "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_fp
        if sys.stderr is None:
            sys.stderr = log_fp
    except Exception:
        pass


def _find_app_mode_browser(bundle_root: Path) -> str | None:
    py_parent = Path(sys.executable).resolve().parent
    candidates: list[Path] = [
        bundle_root / "builtin_browser" / "AstronBrowser.exe",
        bundle_root / "builtin_browser" / "chrome.exe",
        py_parent.parent / "builtin_browser" / "AstronBrowser.exe",
        py_parent.parent / "builtin_browser" / "chrome.exe",
    ]
    if sys.platform == "win32":
        for env_key in ("LOCALAPPDATA", "APPDATA", "ProgramFiles", "ProgramFiles(x86)"):
            base = os.environ.get(env_key, "").strip()
            if not base:
                continue
            bp = Path(base)
            candidates.extend(
                [
                    bp / "astron-rpa" / "resources" / "builtin_browser" / "AstronBrowser.exe",
                    bp / "Programs" / "astron-rpa" / "resources" / "builtin_browser" / "AstronBrowser.exe",
                    bp / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                    bp / "Google" / "Chrome" / "Application" / "chrome.exe",
                ]
            )
    for c in candidates:
        try:
            if c.is_file():
                return str(c)
        except OSError:
            continue
    for exe_name in ("msedge", "chrome", "chromium", "google-chrome"):
        found = shutil.which(exe_name)
        if found:
            return found
    return None


def _launch_desktop_gui(url: str, bundle_root: Path, httpd: object, keep_alive: bool) -> None:
    browser_exe = _find_app_mode_browser(bundle_root)
    if browser_exe:
        profile_dir = tempfile.mkdtemp(prefix="astron_app_ui_")
        try:
            proc = subprocess.Popen(
                [
                    browser_exe,
                    f"--app={{url}}",
                    "--window-size=960,660",
                    f"--user-data-dir={{profile_dir}}",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-extensions",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            _hide_windows_console()
            if not keep_alive:
                def _watch_ui() -> None:
                    try:
                        proc.wait()
                    finally:
                        shutil.rmtree(profile_dir, ignore_errors=True)
                        try:
                            httpd.shutdown()
                        except Exception:
                            pass

                threading.Thread(target=_watch_ui, daemon=True).start()
            return
        except Exception:
            shutil.rmtree(profile_dir, ignore_errors=True)
    try:
        webbrowser.open(url)
        _hide_windows_console()
    except Exception:
        pass


def main() -> None:
    bundle_root = _resolve_bundle_root()
    _ensure_stdio(bundle_root)
    ini = _load_start_ini(bundle_root)
    _maybe_apply_hot_update(bundle_root, ini)
    default_host = ini.get("host", "127.0.0.1")
    default_port = int(ini.get("port", {int(port)}))
    default_auto_run = _as_bool(ini.get("auto_run"), {bool(auto_run)!r})
    default_delay = int(ini.get("delay_seconds", {max(0, int(delay_seconds))}))
    default_finish_exit = _as_bool(ini.get("finish_exit"), {bool(finish_exit)!r})

    parser = argparse.ArgumentParser(description="AstronRPA Standalone Flow Executable")
    parser.add_argument("--host", default=default_host)
    parser.add_argument("--port", type=int, default=default_port)
    parser.add_argument("--token", default="")
    parser.add_argument("--serve", action="store_true", help="Start lightweight local HTTP microservice")
    parser.add_argument("--no-auto-run", action="store_true")
    parser.add_argument("--no-ui", action="store_true", help="Run headless without opening desktop GUI window")
    parser.add_argument("--console", action="store_true", help="Keep console window visible")
    args = parser.parse_args()

    should_auto_run = default_auto_run and not args.no_auto_run and not args.serve
    if should_auto_run and default_finish_exit and args.no_ui:
        if default_delay > 0:
            time.sleep(default_delay)
        sys.exit(_execute_bundled_main(bundle_root))

    if str(bundle_root) not in sys.path:
        sys.path.insert(0, str(bundle_root))
    try:
        from standalone_http import StandaloneExecutionService, create_standalone_http_server
    except ImportError:
        from astronverse.runner.standalone_http import StandaloneExecutionService, create_standalone_http_server

    actual_port = _pick_available_port(args.host, args.port)
    svc = StandaloneExecutionService(bundle_root=bundle_root, app_name=ini.get("name", {exe_name!r}), token=args.token or ini.get("token", ""))
    httpd = create_standalone_http_server(svc, host=args.host, port=actual_port)
    ui_url = f"http://{{args.host}}:{{actual_port}}/"
    print(f"[AstronRPA] 独立应用已启动: {{ui_url}} (API 文档: {{ui_url}}api_document.html)", flush=True)

    if should_auto_run:
        def _delayed_auto_run() -> None:
            if default_delay > 0:
                time.sleep(default_delay)
            res = svc.start_run(wait_finish=default_finish_exit)
            if default_finish_exit:
                time.sleep(1.5)
                try:
                    httpd.shutdown()
                except Exception:
                    pass

        threading.Thread(target=_delayed_auto_run, daemon=True).start()

    if not args.no_ui and not args.serve:
        threading.Timer(0.35, _launch_desktop_gui, args=(ui_url, bundle_root, httpd, bool(args.serve))).start()
        if not args.console:
            threading.Timer(0.8, _hide_windows_console).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        httpd.shutdown()


if __name__ == "__main__":
    main()
"""
    )


def _populate_stage_bundle(
    stage_dir: Path,
    info: dict[str, Any],
    preflight: dict[str, Any],
    exe_name: str,
    port: int,
    run_as_admin: bool,
    auto_run: bool,
    delay_seconds: int,
    finish_exit: bool,
    close_ask: bool,
    update_url: str,
    bundle_browser: bool,
    bundle_runtime: bool,
    emit_uac_sidecar: bool,
) -> tuple[str, str | None]:
    """Populate serve.py, standalone_http, start.ini, manifest, and optional runtime/browser inside ``stage_dir``."""
    (stage_dir / "serve.py").write_text(
        _render_entry_script(exe_name, port, auto_run, delay_seconds, finish_exit),
        encoding="utf-8",
    )

    standalone_http_src = Path(__file__).resolve().parent / "standalone_http.py"
    if standalone_http_src.is_file():
        shutil.copy2(standalone_http_src, stage_dir / "standalone_http.py")
    (stage_dir / "api_document.html").write_text(
        render_standalone_api_doc_html(app_name=exe_name, default_port=int(port)),
        encoding="utf-8",
    )
    (stage_dir / "requirements.lock").write_text(
        build_locked_requirements(preflight.get("third_party_packages") or []),
        encoding="utf-8",
    )

    runtime_dir_val = "runtime" if bundle_runtime else ""
    start_ini_lines = [
        "[app]",
        f"name={exe_name}",
        f"flow_id={info['flow_id']}",
        f"port={int(port)}",
        f"run_as_admin={str(bool(run_as_admin)).lower()}",
        f"auto_run={str(bool(auto_run)).lower()}",
        f"delay_seconds={max(0, int(delay_seconds))}",
        f"finish_exit={str(bool(finish_exit)).lower()}",
        f"close_ask={str(bool(close_ask)).lower()}",
        f"include_browser={str(bundle_browser).lower()}",
        f"update_url={update_url.strip()}",
        f"runtime_dir={runtime_dir_val}",
        f"python_exe={'' if bundle_runtime else sys.executable}",
    ]
    (stage_dir / "start.ini").write_text("\n".join(start_ini_lines) + "\n", encoding="utf-8")

    uac_manifest_path = ""
    if run_as_admin and emit_uac_sidecar:
        uac_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">\n'
            '  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3">\n'
            "    <security>\n"
            "      <requestedPrivileges>\n"
            '        <requestedExecutionLevel level="requireAdministrator" uiAccess="false"/>\n'
            "      </requestedPrivileges>\n"
            "    </security>\n"
            "  </trustInfo>\n"
            "</assembly>\n"
        )
        mpath = stage_dir / f"{exe_name}.exe.manifest"
        mpath.write_text(uac_xml, encoding="utf-8")
        uac_manifest_path = str(mpath)

    manifest = {
        "exe_name": exe_name,
        "flow_id": info["flow_id"],
        "port": int(port),
        "run_as_admin": bool(run_as_admin),
        "uac_manifest_path": uac_manifest_path,
        "auto_run": bool(auto_run),
        "delay_seconds": max(0, int(delay_seconds)),
        "finish_exit": bool(finish_exit),
        "close_ask": bool(close_ask),
        "include_browser": bundle_browser,
        "bundle_runtime": bool(bundle_runtime),
        "update_url": update_url.strip(),
        "preflight": preflight,
    }
    (stage_dir / "package_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    runtime_bundled_dir: str | None = None
    if bundle_runtime:
        used_subpkgs = _detect_used_astron_subpkgs(stage_dir)
        prunable_tp = compute_prunable_third_party_dirs(
            used_subpkgs,
            preflight.get("third_party_packages") or [],
        )
        runtime_bundled_dir = str(
            _copy_portable_runtime(
                stage_dir,
                keep_astron_subpkgs=used_subpkgs,
                prune_third_party_prefixes=prunable_tp,
            )
        )
        if bundle_browser:
            try:
                from astronverse.browser.core.cdp_backend import find_builtin_chromium_exe

                builtin_chrome = find_builtin_chromium_exe()
                if builtin_chrome:
                    browser_src = Path(builtin_chrome).resolve().parent
                    browser_dst = stage_dir / "builtin_browser"
                    if browser_dst.exists():
                        shutil.rmtree(browser_dst)
                    shutil.copytree(browser_src, browser_dst, dirs_exist_ok=True)
            except Exception:
                pass
    return uac_manifest_path, runtime_bundled_dir


def build_standalone_exe_bundle(
    flow_dir: Path | str,
    output_dir: Path | str,
    app_name: str | None = None,
    port: int = 18080,
    compile_exe: bool = False,
    run_as_admin: bool = False,
    auto_run: bool = False,
    delay_seconds: int = 0,
    finish_exit: bool = False,
    close_ask: bool = False,
    update_url: str = "",
    include_browser: bool | None = None,
    prebuilt_host_exe: Path | str | None = None,
    bundle_runtime: bool = False,
    single_file: bool = True,
    hide_source: bool = False,
    catalog: AtomicCatalog | None = None,
) -> dict[str, Any]:
    """Generate a standalone EXE (single-file PE overlay by default) or runnable bundle."""
    preflight = preflight_package_check(flow_dir)
    bundle_browser = preflight["uses_browser"] if include_browser is None else bool(include_browser)

    resolved_host: Path | None = None
    if prebuilt_host_exe is not None:
        resolved_host = Path(prebuilt_host_exe).resolve()
        if not resolved_host.is_file():
            raise FileNotFoundError(f"Prebuilt host executable not found: {resolved_host}")
    elif compile_exe:
        resolved_host = find_prebuilt_host_exe()

    # ── Fast Path 1: Single-File PE Overlay EXE (one clean <AppName>.exe) ──
    if resolved_host is not None and single_file:
        with tempfile.TemporaryDirectory(prefix="astron_exe_stage_") as tmp_dir:
            stage_dir = Path(tmp_dir)
            info = pack_standalone_bundle(flow_dir=flow_dir, output_dir=stage_dir, catalog=catalog)
            exe_name = app_name or info["flow_id"]
            _populate_stage_bundle(
                stage_dir=stage_dir,
                info=info,
                preflight=preflight,
                exe_name=exe_name,
                port=port,
                run_as_admin=run_as_admin,
                auto_run=auto_run,
                delay_seconds=delay_seconds,
                finish_exit=finish_exit,
                close_ask=close_ask,
                update_url=update_url,
                bundle_browser=bundle_browser,
                bundle_runtime=bundle_runtime,
                emit_uac_sidecar=False,
            )
            generate_package_sigstore(stage_dir)

            out_path = Path(output_dir).expanduser().resolve()
            if out_path.suffix.lower() == ".exe":
                host_dst = out_path
                host_dst.parent.mkdir(parents=True, exist_ok=True)
            else:
                out_path.mkdir(parents=True, exist_ok=True)
                host_dst = out_path / f"{exe_name}.exe"

            overlay_info = append_pe_overlay_bundle(
                host_exe=resolved_host,
                stage_dir=stage_dir,
                out_exe=host_dst,
                hide_source=hide_source,
            )

        return {
            **info,
            "bundle_dir": str(host_dst.parent),
            "files": [host_dst.name],
            "exe_name": exe_name,
            "exe_path": str(host_dst),
            "packaging_mode": "single_file_pe_overlay",
            "single_file": True,
            "hide_source": bool(hide_source),
            "overlay_sha256": overlay_info["sha256"],
            "overlay_size": overlay_info["payload_size"],
            "overlay_file_count": overlay_info["file_count"],
            "include_browser": bundle_browser,
            "bundle_runtime": bool(bundle_runtime),
            "runtime_dir": None,
            "compiled": True,
            "compiled_output": str(host_dst),
            "warning": None,
        }

    # ── Path 2: Directory bundle (prebuilt host folder or PyInstaller fallback) ──
    info = pack_standalone_bundle(flow_dir=flow_dir, output_dir=output_dir, catalog=catalog)
    out_dir = Path(info["bundle_dir"])
    exe_name = app_name or info["flow_id"]
    _, runtime_bundled_dir = _populate_stage_bundle(
        stage_dir=out_dir,
        info=info,
        preflight=preflight,
        exe_name=exe_name,
        port=port,
        run_as_admin=run_as_admin,
        auto_run=auto_run,
        delay_seconds=delay_seconds,
        finish_exit=finish_exit,
        close_ask=close_ask,
        update_url=update_url,
        bundle_browser=bundle_browser,
        bundle_runtime=bundle_runtime,
        emit_uac_sidecar=True,
    )

    compiled = False
    compiled_output: str | None = None
    packaging_mode = "pyinstaller_project"
    warning_msg: str | None = None
    spec_path: Path | None = None
    build_bat_path: Path | None = None

    if resolved_host is not None:
        host_dst = out_dir / f"{exe_name}.exe"
        shutil.copy2(resolved_host, host_dst)
        compiled = True
        compiled_output = str(host_dst)
        packaging_mode = "prebuilt_host_reuse"
    else:
        uac_flag = "True" if run_as_admin else "False"
        data_entries = [
            ("meta.json", "."),
            ("main.py", "."),
            ("standalone_http.py", "."),
            ("api_document.html", "."),
            ("requirements.txt", "."),
            ("start.ini", "."),
            ("package_manifest.json", "."),
        ]
        for opt_name in ("project_meta.json", "processes.json", "atomic_map.json", "elements.json", "flow.json"):
            if (out_dir / opt_name).is_file():
                data_entries.append((opt_name, "."))
        if (out_dir / "modules").is_dir():
            data_entries.append(("modules", "modules"))
        hidden_imports = _detect_hidden_imports(out_dir)
        spec_text = (
            "# -*- mode: python ; coding: utf-8 -*-\n"
            "block_cipher = None\n\n"
            "a = Analysis(\n"
            "    ['serve.py'],\n"
            "    pathex=['.'],\n"
            "    binaries=[],\n"
            f"    datas={data_entries!r},\n"
            f"    hiddenimports={hidden_imports!r},\n"
            "    hookspath=[],\n"
            "    runtime_hooks=[],\n"
            "    excludes=[],\n"
            "    cipher=block_cipher,\n"
            ")\n"
            "pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)\n"
            "exe = EXE(\n"
            "    pyz,\n"
            "    a.scripts,\n"
            "    [],\n"
            "    exclude_binaries=True,\n"
            f"    name={exe_name!r},\n"
            "    debug=False,\n"
            "    strip=False,\n"
            "    upx=False,\n"
            "    console=True,\n"
            f"    uac_admin={uac_flag},\n"
            ")\n"
            "coll = COLLECT(\n"
            "    exe,\n"
            "    a.binaries,\n"
            "    a.zipfiles,\n"
            "    a.datas,\n"
            "    strip=False,\n"
            "    upx=False,\n"
            f"    name={exe_name!r},\n"
            ")\n"
        )
        spec_path = out_dir / f"{exe_name}.spec"
        spec_path.write_text(spec_text, encoding="utf-8")

        build_bat = (
            "@echo off\r\n"
            "setlocal\r\n"
            "python -m pip install -r requirements.txt pyinstaller\r\n"
            f'python -m PyInstaller --clean --noconfirm "{exe_name}.spec"\r\n'
            f"echo Built standalone executable in dist\\{exe_name}\\{exe_name}.exe\r\n"
        )
        build_bat_path = out_dir / "build_exe.bat"
        build_bat_path.write_text(build_bat, encoding="utf-8")

        if compile_exe:
            has_mod = importlib.util.find_spec("PyInstaller") is not None
            pyinstaller_bin = shutil.which("pyinstaller")
            if not has_mod and pyinstaller_bin is None:
                warning_msg = (
                    "未检测到预编译宿主程序 astron_flow_host.exe 或 PyInstaller，已生成完整独立打包工程与 build_exe.bat；"
                    "在正式 Windows 安装包内会自动启用单文件宿主封装，无需安装 PyInstaller。"
                )
            else:
                cmd = (
                    [sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm", str(spec_path)]
                    if has_mod
                    else [pyinstaller_bin, "--clean", "--noconfirm", str(spec_path)]
                )
                proc = subprocess.run(cmd, cwd=str(out_dir), capture_output=True, text=True)
                if proc.returncode != 0:
                    err_tail = (proc.stderr or proc.stdout or "").strip()[-600:]
                    raise RuntimeError(f"PyInstaller 编译失败（退出码 {proc.returncode}）: {err_tail}")
                compiled = True
                compiled_output = str(out_dir / "dist" / exe_name)
                packaging_mode = "pyinstaller_compiled"

    sigstore_info = generate_package_sigstore(out_dir)

    return {
        **info,
        "files": sorted(p.name for p in out_dir.iterdir() if p.is_file()),
        "exe_name": exe_name,
        "exe_path": compiled_output,
        "packaging_mode": packaging_mode,
        "single_file": False,
        "hide_source": bool(hide_source),
        "start_ini": str(out_dir / "start.ini"),
        "manifest_file": str(out_dir / "package_manifest.json"),
        "sigstore_file": sigstore_info["sigstore_path"],
        "spec_file": str(spec_path) if spec_path else None,
        "build_script": str(build_bat_path) if build_bat_path else None,
        "include_browser": bundle_browser,
        "bundle_runtime": bool(bundle_runtime),
        "runtime_dir": runtime_bundled_dir,
        "compiled": compiled,
        "compiled_output": compiled_output,
        "warning": warning_msg,
    }


def generate_package_sigstore(
    package_dir: Path | str,
    signing_key: str = "",
) -> dict[str, Any]:
    """Generate a tamper-evident ``package.sigstore.json`` SHA-256 manifest + optional HMAC-SHA256 seal."""
    root = Path(package_dir).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Package directory not found: {root}")
    entries: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if rel == "package.sigstore.json" or "__pycache__" in p.parts:
            continue
        entries[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    canonical = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode("utf-8")
    manifest_digest = hashlib.sha256(canonical).hexdigest()
    sig = hmac.new(signing_key.encode("utf-8"), canonical, hashlib.sha256).hexdigest() if signing_key else ""
    payload = {
        "schema": "astron.sigstore.v1",
        "generated_at": time.time(),
        "file_count": len(entries),
        "manifest_sha256": manifest_digest,
        "hmac_sha256": sig,
        "files": entries,
    }
    out_file = root / "package.sigstore.json"
    out_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "sigstore_path": str(out_file), "file_count": len(entries), "manifest_sha256": manifest_digest}


def verify_package_sigstore(
    package_dir: Path | str,
    signing_key: str = "",
) -> dict[str, Any]:
    """Verify every file hash and optional HMAC signature in ``package.sigstore.json``."""
    root = Path(package_dir).expanduser().resolve()
    sig_file = root / "package.sigstore.json"
    if not sig_file.is_file():
        return {"ok": False, "verified": False, "reason": "missing_sigstore", "tampered": [], "missing": []}
    data = json.loads(sig_file.read_text(encoding="utf-8"))
    expected_files: dict[str, str] = dict(data.get("files") or {})
    canonical = json.dumps(expected_files, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if hashlib.sha256(canonical).hexdigest() != str(data.get("manifest_sha256") or ""):
        return {"ok": False, "verified": False, "reason": "manifest_digest_mismatch", "tampered": [], "missing": []}
    if signing_key:
        expected_hmac = hmac.new(signing_key.encode("utf-8"), canonical, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected_hmac, str(data.get("hmac_sha256") or "")):
            return {"ok": False, "verified": False, "reason": "hmac_mismatch", "tampered": [], "missing": []}

    missing: list[str] = []
    tampered: list[str] = []
    for rel, expected_hash in expected_files.items():
        fp = (root / rel).resolve()
        if not fp.is_file():
            missing.append(rel)
            continue
        actual_hash = hashlib.sha256(fp.read_bytes()).hexdigest()
        if actual_hash != expected_hash:
            tampered.append(rel)
    verified = not missing and not tampered
    return {
        "ok": verified,
        "verified": verified,
        "reason": "ok" if verified else ("tampered_files" if tampered else "missing_files"),
        "checked_files": len(expected_files),
        "tampered": tampered,
        "missing": missing,
    }


def export_share_archive(
    flow_dir: Path | str,
    archive_path: Path | str,
    hide_source: bool = False,
    signing_key: str = "",
) -> dict[str, Any]:
    """Export a flow directory into a single portable ``.astron`` ZIP archive with ``package.sigstore.json``.

    When ``hide_source=True``, compiles ``.py`` files to ``.pyc`` bytecode inside the
    archive and omits raw Python source files (matching share-without-source workflows).
    """
    src_root = Path(flow_dir).resolve()
    if not src_root.is_dir():
        raise FileNotFoundError(f"Flow directory not found: {src_root}")
    dst = Path(archive_path).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)

    archived_files: list[str] = []
    file_hashes: dict[str, str] = {}
    with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in sorted(src_root.rglob("*")):
            if not item.is_file():
                continue
            if any(part in {"__pycache__", ".venv", "venv"} for part in item.parts):
                continue
            rel = item.relative_to(src_root)
            if rel.as_posix() == "package.sigstore.json":
                continue
            if hide_source and item.suffix == ".py":
                pyc_out = src_root / "__pycache__" / f"{item.stem}.compiled.pyc"
                pyc_out.parent.mkdir(parents=True, exist_ok=True)
                py_compile.compile(str(item), cfile=str(pyc_out), doraise=True)
                arcname = rel.with_suffix(".pyc").as_posix()
                raw_bytes = pyc_out.read_bytes()
                zf.writestr(arcname, raw_bytes)
                pyc_out.unlink(missing_ok=True)
                archived_files.append(arcname)
                file_hashes[arcname] = hashlib.sha256(raw_bytes).hexdigest()
            else:
                arcname = rel.as_posix()
                raw_bytes = item.read_bytes()
                zf.writestr(arcname, raw_bytes)
                archived_files.append(arcname)
                file_hashes[arcname] = hashlib.sha256(raw_bytes).hexdigest()

        canonical = json.dumps(file_hashes, sort_keys=True, separators=(",", ":")).encode("utf-8")
        sigstore_payload = {
            "schema": "astron.sigstore.v1",
            "generated_at": time.time(),
            "file_count": len(file_hashes),
            "manifest_sha256": hashlib.sha256(canonical).hexdigest(),
            "hmac_sha256": hmac.new(signing_key.encode("utf-8"), canonical, hashlib.sha256).hexdigest() if signing_key else "",
            "files": file_hashes,
        }
        zf.writestr("package.sigstore.json", json.dumps(sigstore_payload, ensure_ascii=False, indent=2))
        archived_files.append("package.sigstore.json")

    return {
        "archive_path": str(dst),
        "hide_source": bool(hide_source),
        "file_count": len(archived_files),
        "files": archived_files,
        "manifest_sha256": sigstore_payload["manifest_sha256"],
    }


def import_share_archive(archive_path: Path | str, target_dir: Path | str) -> dict[str, Any]:
    """Safely extract a portable ``.astron`` ZIP archive into ``target_dir`` (ZipSlip-safe)."""
    src = Path(archive_path).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Archive not found: {src}")
    dst_root = Path(target_dir).resolve()
    dst_root.mkdir(parents=True, exist_ok=True)

    extracted: list[str] = []
    with zipfile.ZipFile(src, "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            out_path = (dst_root / member.filename).resolve()
            try:
                out_path.relative_to(dst_root)
            except ValueError as exc:
                raise PermissionError(f"Unsafe path in share archive: {member.filename}") from exc
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(zf.read(member.filename))
            extracted.append(member.filename)

    return {"target_dir": str(dst_root), "file_count": len(extracted), "files": extracted}
