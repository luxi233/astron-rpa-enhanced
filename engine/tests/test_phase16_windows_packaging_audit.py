"""Phase 16: Windows desktop packaging, Electron security hardening, and meta.py coverage audit tests."""

from __future__ import annotations

import ast
import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ENGINE_DIR = REPO_ROOT / "engine"
COMPONENTS_DIR = ENGINE_DIR / "components"
ELECTRON_APP_DIR = REPO_ROOT / "frontend" / "packages" / "electron-app"


def _load_prune_module():
    script_path = ENGINE_DIR / "scripts" / "prune_python_core.py"
    spec = importlib.util.spec_from_file_location("prune_python_core", script_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    import sys

    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_all_atomic_classes_registered_in_meta_py():
    """Every @atomicMg.atomic class across all 41 components must be registered in meta.py."""
    missing: list[tuple[str, str, int]] = []
    total_classes = 0
    total_methods = 0

    for comp_dir in sorted(COMPONENTS_DIR.iterdir()):
        if not comp_dir.is_dir() or comp_dir.name.startswith("."):
            continue
        meta_py = comp_dir / "meta.py"
        meta_text = meta_py.read_text(encoding="utf-8") if meta_py.is_file() else ""
        src_dir = comp_dir / "src"
        if not src_dir.is_dir():
            continue
        for py_file in src_dir.rglob("*.py"):
            src = py_file.read_text(encoding="utf-8", errors="replace")
            if "atomicMg.atomic" not in src:
                continue
            tree = ast.parse(src)
            for node in tree.body:
                if not isinstance(node, ast.ClassDef):
                    continue
                atomic_methods = [
                    b.name
                    for b in node.body
                    if isinstance(b, ast.FunctionDef)
                    and any("atomic" in ast.unparse(dec) for dec in b.decorator_list)
                ]
                if not atomic_methods:
                    continue
                total_classes += 1
                total_methods += len(atomic_methods)
                if not re.search(rf"\b{re.escape(node.name)}\b", meta_text):
                    missing.append((comp_dir.name, node.name, len(atomic_methods)))

    assert total_classes >= 180
    assert total_methods >= 1600
    assert not missing, f"Atomic classes missing from meta.py: {missing}"


def test_build_meta_fails_fast_on_component_error():
    """build_meta.py must exit non-zero when any component meta.py fails."""
    build_meta_src = (ENGINE_DIR / "scripts" / "build_meta.py").read_text(encoding="utf-8")
    assert "if self.local_manager.failed_folders:" in build_meta_src
    assert "sys.exit(1)" in build_meta_src


def test_prune_python_core_reclaims_bloat_and_preserves_runtime(tmp_path: Path):
    """prune_python_core must remove installers/docs/tests/pyc/pdb while keeping runtime files intact."""
    mod = _load_prune_module()
    core = tmp_path / "python_core"
    core.mkdir()

    # Safety guard: refuses to prune if python.exe is absent
    with pytest.raises(RuntimeError, match="no python executable"):
        mod.prune_python_core(core)

    # Create runtime files that MUST survive
    (core / "python.exe").write_bytes(b"MZ" + b"\x00" * 128)
    (core / "python313.dll").write_bytes(b"MZ" + b"\x00" * 128)
    (core / "astron_flow_host.exe").write_bytes(b"MZ" + b"\x00" * 64)
    (core / "DLLs").mkdir()
    (core / "DLLs" / "_ssl.pyd").write_bytes(b"pyd-bytes")
    astron_tests = core / "Lib" / "site-packages" / "astronverse_demo" / "tests"
    astron_tests.mkdir(parents=True)
    (astron_tests / "helper.py").write_text("x = 1\n", encoding="utf-8")
    runtime_py = core / "Lib" / "site-packages" / "numpy" / "__init__.py"
    runtime_py.parent.mkdir(parents=True, exist_ok=True)
    runtime_py.write_text("__version__ = '2.0'\n", encoding="utf-8")

    # Create bloat files that MUST be removed
    (core / "python-3.13.2-amd64.exe").write_bytes(b"installer" * 1024)
    (core / "Doc").mkdir()
    (core / "Doc" / "index.html").write_text("<html>docs</html>", encoding="utf-8")
    (core / "include").mkdir()
    (core / "include" / "Python.h").write_text("#define PY 1\n", encoding="utf-8")
    (core / "libs").mkdir()
    (core / "libs" / "python313.lib").write_bytes(b"lib" * 512)
    (core / "tcl").mkdir()
    (core / "tcl" / "init.tcl").write_text("puts hi\n", encoding="utf-8")
    (core / "Lib" / "test").mkdir(parents=True, exist_ok=True)
    (core / "Lib" / "test" / "test_all.py").write_text("pass\n", encoding="utf-8")
    (core / "Lib" / "idlelib").mkdir(parents=True, exist_ok=True)
    (core / "Lib" / "idlelib" / "idle.py").write_text("pass\n", encoding="utf-8")
    numpy_tests = core / "Lib" / "site-packages" / "numpy" / "tests"
    numpy_tests.mkdir(parents=True, exist_ok=True)
    (numpy_tests / "test_core.py").write_text("assert True\n", encoding="utf-8")
    pycache = core / "Lib" / "site-packages" / "numpy" / "__pycache__"
    pycache.mkdir(parents=True, exist_ok=True)
    (pycache / "__init__.cpython-313.pyc").write_bytes(b"pyc" * 200)
    (core / "DLLs" / "_ssl.pdb").write_bytes(b"pdb" * 200)

    report = mod.prune_python_core(core)
    assert report.removed_files >= 10
    assert report.reclaimed_bytes > 0

    # Bloat removed
    assert not (core / "python-3.13.2-amd64.exe").exists()
    assert not (core / "Doc").exists()
    assert not (core / "include").exists()
    assert not (core / "libs").exists()
    assert not (core / "tcl").exists()
    assert not (core / "Lib" / "test").exists()
    assert not (core / "Lib" / "idlelib").exists()
    assert not numpy_tests.exists()
    assert not pycache.exists()
    assert not (core / "DLLs" / "_ssl.pdb").exists()

    # Runtime preserved
    assert (core / "python.exe").is_file()
    assert (core / "python313.dll").is_file()
    assert (core / "astron_flow_host.exe").is_file()
    assert (core / "DLLs" / "_ssl.pyd").is_file()
    assert runtime_py.is_file()
    assert (astron_tests / "helper.py").is_file()


def test_after_pack_fuses_patches_electron_v1_wire(tmp_path: Path):
    """after-pack-fuses.js must flip RunAsNode/NodeOptions/CliInspect=0 and OnlyLoadAppFromAsar=1."""
    sentinel = b"dL7pKGdnNz796PbbjQWNKmHXBZaB9tsX"
    mock_exe = tmp_path / "astron-rpa.exe"
    mock_exe.write_bytes(b"MZ" + b"\x00" * 64 + sentinel + bytes([1, 7]) + b"1011000" + b"\xff" * 32)

    script = ELECTRON_APP_DIR / "scripts" / "after-pack-fuses.js"
    proc = subprocess.run(
        [
            "node",
            "-e",
            f"const fn = require({json.dumps(str(script))}); "
            f"console.log(JSON.stringify(fn.patchElectronFuses({json.dumps(str(mock_exe))})));",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    res = json.loads(proc.stdout.strip())
    assert res["before"] == "1011000"
    assert res["after"] == "0000010"

    patched = mock_exe.read_bytes()
    idx = patched.index(sentinel)
    assert patched[idx + len(sentinel) + 2 : idx + len(sentinel) + 9] == b"0000010"


def test_electron_packaging_and_security_hardening_invariants():
    """Verify Electron packaging, security boundaries, Windows runtime fixes, and version lock."""
    builder = json.loads((ELECTRON_APP_DIR / "electron-builder.json").read_text(encoding="utf-8"))
    assert builder["asar"] is True
    assert builder["afterPack"] == "./scripts/after-pack-fuses.js"
    assert "!out/**/*.map" in builder["files"]

    pkg = json.loads((ELECTRON_APP_DIR / "package.json").read_text(encoding="utf-8"))
    assert pkg["version"] == "2.0.0"
    assert all(v != "catalog:" for v in pkg["dependencies"].values())

    main_index = (ELECTRON_APP_DIR / "src" / "main" / "index.ts").read_text(encoding="utf-8")
    assert "disable-web-security" not in main_index
    assert "resolveContainedPath" in main_index

    main_path = (ELECTRON_APP_DIR / "src" / "main" / "path.ts").read_text(encoding="utf-8")
    assert "shell.openPath" in main_path
    assert "exec(" not in main_path

    main_event = (ELECTRON_APP_DIR / "src" / "main" / "event.ts").read_text(encoding="utf-8")
    assert "ALLOWED_EXTERNAL_PROTOCOLS" in main_event
    assert "validateReadableFilePath" in main_event

    main_window = (ELECTRON_APP_DIR / "src" / "main" / "window.ts").read_text(encoding="utf-8")
    assert "nodeIntegration: false" in main_window
    assert "webSecurity: true" in main_window
    assert "isAllowedWindowUrl" in main_window

    preload = (ELECTRON_APP_DIR / "src" / "preload" / "index.ts").read_text(encoding="utf-8")
    assert "ALLOWED_IPC_CHANNELS" in preload
    assert "assertAllowedChannel" in preload

    server_ts = (ELECTRON_APP_DIR / "src" / "main" / "server.ts").read_text(encoding="utf-8")
    assert "exec('tasklist" not in server_ts
    assert "Win32_Process" in server_ts
    assert "backupOutputDir" in server_ts

    updater_ts = (ELECTRON_APP_DIR / "src" / "main" / "updater.ts").read_text(encoding="utf-8")
    assert "offline_standalone_mode" in updater_ts

    build_bat = (REPO_ROOT / "build.bat").read_text(encoding="utf-8")
    assert "prune_python_core.py" in build_bat
    for pkg_name in ("playwright", "rapidocr-onnxruntime", "jieba", "rarfile"):
        assert pkg_name in build_bat

    env_js = (REPO_ROOT / "frontend" / "packages" / "web-app" / "env.js").read_text(encoding="utf-8")
    assert "delete existingConf[legacyKey]" in env_js

    installer_nsh = (ELECTRON_APP_DIR / "installer.nsh").read_text(encoding="utf-8")
    assert "astron_flow_host.exe" in installer_nsh
    assert "astronverse.scheduler" in installer_nsh


def test_phase17_native_tooling_staging_url_and_dep_cleanup(tmp_path: Path, monkeypatch):
    """Phase 17: VC++ NSIS check, internal URL removal, dead Electron dep cleanup, and ffmpeg resolver."""
    # 1. VC++ Runtime check moved to NSIS + dead try:pass removed from init.py
    installer_nsh = (ELECTRON_APP_DIR / "installer.nsh").read_text(encoding="utf-8")
    assert r"SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" in installer_nsh
    assert "/install /quiet /norestart" in installer_nsh
    assert 'Delete "$INSTDIR\\resources\\VC_redist.x64.exe"' in installer_nsh

    init_py = (
        ENGINE_DIR / "servers" / "astronverse-scheduler" / "src" / "astronverse" / "scheduler" / "core" / "schduler" / "init.py"
    ).read_text(encoding="utf-8")
    assert "_has_vc_runtime_x64" in init_py
    assert "try:\n        pass" not in init_py

    # 2. Internal staging/pretest URLs removed
    env_ts = (ELECTRON_APP_DIR / "src" / "main" / "env.ts").read_text(encoding="utf-8")
    assert "iflyrpa.private" not in env_ts
    assert "newapi.iflyrpa.com" not in env_ts

    notify_ts = (
        REPO_ROOT / "frontend" / "packages" / "web-app" / "src" / "components" / "SettingCenterModal" / "hooks" / "useMsgNotify.ts"
    ).read_text(encoding="utf-8")
    assert "pretest.xfpaas.com" not in notify_ts

    # 3. Dead/redundant Electron dependencies removed, version bumped to 2.0.0 on New branch
    pkg = json.loads((ELECTRON_APP_DIR / "package.json").read_text(encoding="utf-8"))
    assert pkg["version"] == "2.0.0"
    for removed_dep in ("axios", "builder-util-runtime", "crypto-js", "tree-kill", "lodash"):
        assert removed_dep not in pkg["dependencies"], f"Dead dependency still listed: {removed_dep}"

    # 4. RecordingTool ffmpeg resolver supports ASTRON_FFMPEG_EXE env + resource_dir + PATH
    from astronverse.executor.debug.recording import resolve_ffmpeg_executable

    custom_ff = tmp_path / "custom_ffmpeg"
    custom_ff.write_bytes(b"bin")
    monkeypatch.setenv("ASTRON_FFMPEG_EXE", str(custom_ff))
    assert resolve_ffmpeg_executable(str(tmp_path)) == str(custom_ff)

    monkeypatch.delenv("ASTRON_FFMPEG_EXE", raising=False)
    res_dir = tmp_path / "res"
    res_dir.mkdir()
    exe_name = "ffmpeg.exe" if __import__("sys").platform == "win32" else "ffmpeg"
    bundled_ff = res_dir / exe_name
    bundled_ff.write_bytes(b"bin")
    assert resolve_ffmpeg_executable(str(res_dir)) == str(bundled_ff)

    # 5. CI workflow refreshes 7zr.exe and ffmpeg.exe
    workflow = (REPO_ROOT / ".github" / "workflows" / "release-desktop.yml").read_text(encoding="utf-8")
    assert "https://www.7-zip.org/a/7zr.exe" in workflow
    assert "ffmpeg-release-essentials.zip" in workflow


def test_phase18_python_dep_slimming_and_cpp_host_hardening():
    """Phase 18: unused bloat removal, pycryptodome unification, 127.0.0.1 default, C++ host hardening."""
    # 1. astronverse-control stripped of 11 unused heavy dependencies; genuine deps relocated
    control_toml = (COMPONENTS_DIR / "astronverse-control" / "pyproject.toml").read_text(encoding="utf-8")
    for bloat in (
        "matplotlib",
        "seaborn",
        "skia-pathops",
        "uharfbuzz",
        "svglib",
        "mammoth",
        "markdownify",
        "ebooklib",
        "nbconvert",
        "google-genai",
        "curl_cffi",
    ):
        assert bloat not in control_toml, f"Unused dependency still in astronverse-control: {bloat}"

    pdf_toml = (COMPONENTS_DIR / "astronverse-pdf" / "pyproject.toml").read_text(encoding="utf-8")
    assert "PyMuPDF" in pdf_toml and "reportlab" in pdf_toml
    ai_toml = (COMPONENTS_DIR / "astronverse-ai" / "pyproject.toml").read_text(encoding="utf-8")
    assert "edge-tts" in ai_toml

    # 2. Crypto deduplication: pycryptodomex -> pycryptodome, AES round-trip still passes
    encrypt_toml = (COMPONENTS_DIR / "astronverse-encrypt" / "pyproject.toml").read_text(encoding="utf-8")
    assert "pycryptodomex" not in encrypt_toml
    assert "pycryptodome" in encrypt_toml

    from astronverse.encrypt.core import EncryptCore

    cipher = EncryptCore.symmetric_encrypt("astron-phase18-secret", "1234567890abcdef")
    assert EncryptCore.symmetric_decrypt(cipher, "1234567890abcdef") == "astron-phase18-secret"

    # 3. Exported standalone EXE HTTP server defaults to loopback 127.0.0.1
    packager_src = (
        ENGINE_DIR / "servers" / "astronverse-runner" / "src" / "astronverse" / "runner" / "packager.py"
    ).read_text(encoding="utf-8")
    assert 'default_host = ini.get("host", "127.0.0.1")' in packager_src
    assert 'default="0.0.0.0"' not in packager_src

    # 4. C++ native hosts hardened with CFG/ASLR/DEP/CET, Job Object, and local-only Named Pipe + join
    build_bat = (REPO_ROOT / "build.bat").read_text(encoding="utf-8")
    assert "/GS /guard:cf /sdl" in build_bat
    assert "/DYNAMICBASE /HIGHENTROPYVA /NXCOMPAT /CETCOMPAT" in build_bat

    flow_host = (ENGINE_DIR / "servers" / "astronverse-runner" / "host" / "astron_flow_host.cpp").read_text(
        encoding="utf-8"
    )
    assert "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE" in flow_host
    assert "AssignProcessToJobObject" in flow_host

    pip_host = (ENGINE_DIR / "native" / "win-virtual-desktop" / "src" / "child_session_host.cpp").read_text(
        encoding="utf-8"
    )
    assert "PIPE_REJECT_REMOTE_CLIENTS" in pip_host
    assert "pipeThread.join()" in pip_host
    assert "pipeThread.detach()" not in pip_host


def test_phase19_locale_json_schema_and_meta_generation_invariants():
    """Phase 19: all 41 components' locale/*.json are schema-valid, apply_locale handles shorthands, and meta.py builds."""
    # 1. Zero bare-string entries across all 41 components' locale/*.json
    malformed: list[tuple[str, str, str]] = []
    for comp_dir in sorted(COMPONENTS_DIR.iterdir()):
        if not comp_dir.is_dir() or comp_dir.name.startswith("."):
            continue
        for lp in sorted(comp_dir.glob("locale/*.json")):
            data = json.loads(lp.read_text(encoding="utf-8"))
            for key, val in data.items():
                if not isinstance(val, dict):
                    malformed.append((comp_dir.name, lp.name, key))
                else:
                    for subk in ("inputList", "outputList"):
                        sub = val.get(subk)
                        if sub is not None and not isinstance(sub, dict):
                            malformed.append((comp_dir.name, lp.name, f"{key}.{subk}"))
    assert not malformed, f"Malformed locale/*.json entries: {malformed[:10]}"

    # 2. apply_locale defensively accepts string shorthands without raising AttributeError
    from astronverse.actionlib.locale import apply_locale

    sample_meta = {
        "Demo.run": {
            "title": "orig",
            "inputList": [{"key": "x", "title": "x"}],
            "outputList": [],
        }
    }
    applied = apply_locale(sample_meta, {"Demo.run": "Shorthand Title"})
    assert applied["Demo.run"]["title"] == "Shorthand Title"

    # 3. atomic.py validates comment @{param} against Python inputList/outputList as well as config.yaml
    atomic_src = (
        ENGINE_DIR / "shared" / "astronverse-actionlib" / "src" / "astronverse" / "actionlib" / "atomic.py"
    ).read_text(encoding="utf-8")
    assert "declared_keys" in atomic_src

    # 4. desktop-probe/meta.py writes bilingual resources/{zh_CN,en_US}/{meta,tree}.json
    dp_meta = (COMPONENTS_DIR / "astronverse-desktop-probe" / "meta.py").read_text(encoding="utf-8")
    assert 'LANGS = ("zh_CN", "en_US")' in dp_meta
    assert "treeMg.build_from_meta_and_config" in dp_meta



