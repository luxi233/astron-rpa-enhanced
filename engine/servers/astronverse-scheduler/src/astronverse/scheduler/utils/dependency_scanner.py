"""Pure-AST static dependency scanner for AstronRPA Python flows and projects."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import sys
from pathlib import Path
from typing import Any

# Common import top-level module -> PyPI distribution package mapping
IMPORT_TO_PACKAGE: dict[str, str] = {
    "PIL": "Pillow",
    "PyPDF2": "PyPDF2",
    "bs4": "beautifulsoup4",
    "cv2": "opencv-python",
    "cx_Oracle": "cx_Oracle",
    "dateutil": "python-dateutil",
    "ddddocr": "ddddocr",
    "dingtalk_stream": "dingtalk-stream",
    "dmPython": "dmPython",
    "docx": "python-docx",
    "fitz": "PyMuPDF",
    "lark_oapi": "lark-oapi",
    "openpyxl": "openpyxl",
    "oracledb": "oracledb",
    "photoshop": "photoshop-python-api",
    "playwright": "playwright",
    "pptx": "python-pptx",
    "psycopg2": "psycopg2-binary",
    "pycurl": "pycurl",
    "pymssql": "pymssql",
    "pymysql": "PyMySQL",
    "pyodbc": "pyodbc",
    "qiniu": "qiniu",
    "qrcode": "qrcode",
    "rapidocr_onnxruntime": "rapidocr-onnxruntime",
    "sklearn": "scikit-learn",
    "websockets": "websockets",
    "wechat_ocr": "wechat-ocr",
    "win32api": "pywin32",
    "win32com": "pywin32",
    "win32con": "pywin32",
    "win32gui": "pywin32",
    "yaml": "PyYAML",
}

BUILTIN_PREFIXES = ("astronverse",)
_SCAN_CACHE: dict[tuple[str, str], dict[str, Any]] = {}


def _extract_top_level_imports(source: str, filename: str = "<memory>") -> tuple[set[str], list[str]]:
    modules: set[str] = set()
    errors: list[str] = []
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        errors.append(f"{filename}:{exc.lineno}: {exc.msg}")
        return modules, errors

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                if top:
                    modules.add(top)
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                continue  # relative import inside the project
            if node.module:
                top = node.module.split(".", 1)[0]
                if top:
                    modules.add(top)
    return modules, errors


def _is_stdlib(module_name: str) -> bool:
    if module_name in sys.builtin_module_names:
        return True
    stdlib = getattr(sys, "stdlib_module_names", frozenset())
    return module_name in stdlib


def _is_installed(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError):
        return False


def scan_dependencies(
    source_code: str | None = None,
    target_path: Path | str | None = None,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Scan Python source text or a file/directory for third-party and missing dependencies."""
    all_imports: set[str] = set()
    local_modules: set[str] = set()
    parse_errors: list[str] = []
    scanned_files = 0
    project_hash = ""
    cache_key: tuple[str, str] | None = None

    if target_path is not None and source_code is None:
        p = Path(target_path).resolve()
        if p.is_dir():
            hasher = hashlib.sha256()
            for py_f in sorted(p.rglob("*.py")):
                if any(part in {".venv", "venv", "__pycache__", "node_modules"} for part in py_f.parts):
                    continue
                stat = py_f.stat()
                hasher.update(f"{py_f}:{stat.st_mtime_ns}:{stat.st_size}\n".encode())
            project_hash = hasher.hexdigest()[:16]
            cache_key = (str(p), project_hash)
            if use_cache and cache_key in _SCAN_CACHE:
                return {**_SCAN_CACHE[cache_key], "cache_hit": True}

    if source_code is not None:
        mods, errs = _extract_top_level_imports(source_code, "<source_code>")
        all_imports.update(mods)
        parse_errors.extend(errs)
        scanned_files += 1

    if target_path is not None:
        path = Path(target_path).resolve()
        if path.is_file() and path.suffix == ".py":
            local_modules.add(path.stem)
            mods, errs = _extract_top_level_imports(path.read_text(encoding="utf-8"), str(path))
            all_imports.update(mods)
            parse_errors.extend(errs)
            scanned_files += 1
        elif path.is_dir():
            for child in path.iterdir():
                if child.is_file() and child.suffix == ".py":
                    local_modules.add(child.stem)
                elif child.is_dir() and (child / "__init__.py").is_file():
                    local_modules.add(child.name)
            for py_file in sorted(path.rglob("*.py")):
                if any(part in {".venv", "venv", "__pycache__", "node_modules"} for part in py_file.parts):
                    continue
                mods, errs = _extract_top_level_imports(py_file.read_text(encoding="utf-8"), str(py_file))
                all_imports.update(mods)
                parse_errors.extend(errs)
                scanned_files += 1
        else:
            raise FileNotFoundError(f"Scan target does not exist: {path}")

    stdlib_imports: list[str] = []
    builtin_astron_imports: list[str] = []
    third_party_modules: list[str] = []
    installed_modules: list[str] = []
    missing_modules: list[str] = []
    missing_packages: list[str] = []

    for mod in sorted(all_imports):
        if mod in local_modules:
            continue
        if mod.startswith(BUILTIN_PREFIXES):
            builtin_astron_imports.append(mod)
        elif _is_stdlib(mod):
            stdlib_imports.append(mod)
        else:
            third_party_modules.append(mod)
            if _is_installed(mod):
                installed_modules.append(mod)
            else:
                missing_modules.append(mod)
                pkg = IMPORT_TO_PACKAGE.get(mod, mod)
                if pkg not in missing_packages:
                    missing_packages.append(pkg)

    third_party_packages = sorted({IMPORT_TO_PACKAGE.get(m, m) for m in third_party_modules})
    report = {
        "scanned_files": scanned_files,
        "stdlib_imports": stdlib_imports,
        "astron_imports": builtin_astron_imports,
        "third_party_modules": third_party_modules,
        "third_party_packages": third_party_packages,
        "installed_modules": installed_modules,
        "missing_modules": missing_modules,
        "missing_packages": missing_packages,
        "parse_errors": parse_errors,
        "project_hash": project_hash,
        "cache_hit": False,
    }
    if cache_key is not None and use_cache:
        _SCAN_CACHE[cache_key] = dict(report)
    return report
