"""Standalone Windows EXE / self-contained flow bundle packager for AstronRPA.

Supports pre-flight dependency & version-conflict checking, automatic browser usage
detection for bundle trimming, startup/UAC/auto-update manifest generation (`start.ini`),
fast prebuilt host-reuse packaging, and PyInstaller `.spec` / `build_exe.bat` generation.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import py_compile
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

from astronverse.local_mcp.catalog import AtomicCatalog
from astronverse.runner.runtime import pack_standalone_bundle

_BROWSER_HINTS = ("playwright", "ControlledBrowser", "BrowserSoftware", "BrowserElement", "astronverse.browser")
_PINNED_REQ_RE = re.compile(r"^\s*([A-Za-z0-9_.-]+)\s*==\s*([A-Za-z0-9_.*+-]+)")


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
    update_url: str = "",
    include_browser: bool | None = None,
    prebuilt_host_exe: Path | str | None = None,
    catalog: AtomicCatalog | None = None,
) -> dict[str, Any]:
    """Generate a self-contained runnable bundle + start.ini + PyInstaller spec or fast host-reuse EXE."""
    preflight = preflight_package_check(flow_dir)
    info = pack_standalone_bundle(flow_dir=flow_dir, output_dir=output_dir, catalog=catalog)
    out_dir = Path(info["bundle_dir"])
    exe_name = app_name or info["flow_id"]
    bundle_browser = preflight["uses_browser"] if include_browser is None else bool(include_browser)

    # Standalone HTTP entrypoint bound to loopback with built-in /console and /local-api/v1
    entry_script = (
        '"""Standalone executable entrypoint for AstronRPA bundled flow."""\n\n'
        "from __future__ import annotations\n\n"
        "import argparse\n"
        "from pathlib import Path\n\n"
        "import uvicorn\n"
        "from astronverse.runner.api import create_standalone_app\n\n\n"
        "def main() -> None:\n"
        '    parser = argparse.ArgumentParser(description="AstronRPA Standalone Flow Executable")\n'
        '    parser.add_argument("--host", default="127.0.0.1")\n'
        f'    parser.add_argument("--port", type=int, default={int(port)})\n'
        '    parser.add_argument("--token", default="")\n'
        "    args = parser.parse_args()\n"
        "    bundle_root = Path(__file__).resolve().parent\n"
        "    app = create_standalone_app(workspace_dir=bundle_root.parent, api_token=args.token)\n"
        "    uvicorn.run(app, host=args.host, port=args.port, workers=1)\n\n\n"
        'if __name__ == "__main__":\n'
        "    main()\n"
    )
    (out_dir / "serve.py").write_text(entry_script, encoding="utf-8")

    # Write launcher start.ini and package_manifest.json (aligned with standalone EXE startup config)
    start_ini = (
        "[app]\n"
        f"name={exe_name}\n"
        f"flow_id={info['flow_id']}\n"
        f"port={int(port)}\n"
        f"run_as_admin={str(bool(run_as_admin)).lower()}\n"
        f"auto_run={str(bool(auto_run)).lower()}\n"
        f"delay_seconds={max(0, int(delay_seconds))}\n"
        f"finish_exit={str(bool(finish_exit)).lower()}\n"
        f"include_browser={str(bundle_browser).lower()}\n"
        f"update_url={update_url.strip()}\n"
    )
    (out_dir / "start.ini").write_text(start_ini, encoding="utf-8")

    manifest = {
        "exe_name": exe_name,
        "flow_id": info["flow_id"],
        "port": int(port),
        "run_as_admin": bool(run_as_admin),
        "auto_run": bool(auto_run),
        "delay_seconds": max(0, int(delay_seconds)),
        "finish_exit": bool(finish_exit),
        "include_browser": bundle_browser,
        "update_url": update_url.strip(),
        "preflight": preflight,
    }
    (out_dir / "package_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    uac_flag = "True" if run_as_admin else "False"
    data_entries = [
        ("meta.json", "."),
        ("main.py", "."),
        ("requirements.txt", "."),
        ("start.ini", "."),
        ("package_manifest.json", "."),
    ]
    for opt_name in ("project_meta.json", "processes.json", "flow.json"):
        if (out_dir / opt_name).is_file():
            data_entries.append((opt_name, "."))
    if (out_dir / "modules").is_dir():
        data_entries.append(("modules", "modules"))
    spec_text = (
        "# -*- mode: python ; coding: utf-8 -*-\n"
        "block_cipher = None\n\n"
        "a = Analysis(\n"
        "    ['serve.py'],\n"
        "    pathex=['.'],\n"
        "    binaries=[],\n"
        f"    datas={data_entries!r},\n"
        "    hiddenimports=['uvicorn', 'fastapi', 'pydantic'],\n"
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
    (out_dir / "build_exe.bat").write_text(build_bat, encoding="utf-8")

    compiled = False
    compiled_output: str | None = None
    packaging_mode = "pyinstaller_project"
    warning_msg: str | None = None

    # Fast host-reuse mode: copy precompiled standalone runner host directly without PyInstaller
    if prebuilt_host_exe is not None:
        host_src = Path(prebuilt_host_exe).resolve()
        if not host_src.is_file():
            raise FileNotFoundError(f"Prebuilt host executable not found: {host_src}")
        host_dst = out_dir / f"{exe_name}.exe"
        shutil.copy2(host_src, host_dst)
        compiled = True
        compiled_output = str(host_dst)
        packaging_mode = "prebuilt_host_reuse"
    elif compile_exe:
        has_mod = importlib.util.find_spec("PyInstaller") is not None
        pyinstaller_bin = shutil.which("pyinstaller")
        if not has_mod and pyinstaller_bin is None:
            warning_msg = (
                "当前运行环境未安装 PyInstaller，已生成完整独立打包工程与 build_exe.bat；"
                "安装 pyinstaller 后运行 build_exe.bat 即可编译为独立 .exe。"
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

    return {
        **info,
        "files": sorted(p.name for p in out_dir.iterdir() if p.is_file()),
        "exe_name": exe_name,
        "packaging_mode": packaging_mode,
        "start_ini": str(out_dir / "start.ini"),
        "manifest_file": str(out_dir / "package_manifest.json"),
        "spec_file": str(spec_path),
        "build_script": str(out_dir / "build_exe.bat"),
        "include_browser": bundle_browser,
        "preflight": preflight,
        "compiled": compiled,
        "compiled_output": compiled_output,
        "warning": warning_msg,
    }


def export_share_archive(
    flow_dir: Path | str,
    archive_path: Path | str,
    hide_source: bool = False,
) -> dict[str, Any]:
    """Export a flow directory into a single portable ``.astron`` ZIP archive.

    When ``hide_source=True``, compiles ``.py`` files to ``.pyc`` bytecode inside the
    archive and omits raw Python source files (matching share-without-source workflows).
    """
    src_root = Path(flow_dir).resolve()
    if not src_root.is_dir():
        raise FileNotFoundError(f"Flow directory not found: {src_root}")
    dst = Path(archive_path).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)

    archived_files: list[str] = []
    with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in sorted(src_root.rglob("*")):
            if not item.is_file():
                continue
            if any(part in {"__pycache__", ".venv", "venv"} for part in item.parts):
                continue
            rel = item.relative_to(src_root)
            if hide_source and item.suffix == ".py":
                pyc_out = src_root / "__pycache__" / f"{item.stem}.compiled.pyc"
                pyc_out.parent.mkdir(parents=True, exist_ok=True)
                py_compile.compile(str(item), cfile=str(pyc_out), doraise=True)
                arcname = str(rel.with_suffix(".pyc"))
                zf.write(pyc_out, arcname=arcname)
                pyc_out.unlink(missing_ok=True)
                archived_files.append(arcname)
            else:
                zf.write(item, arcname=str(rel))
                archived_files.append(str(rel))

    return {
        "archive_path": str(dst),
        "hide_source": bool(hide_source),
        "file_count": len(archived_files),
        "files": archived_files,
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
