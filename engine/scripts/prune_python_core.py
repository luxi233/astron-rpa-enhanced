"""Prune non-runtime bloat from bundled Windows ``python_core`` before 7z packaging.

Removes Python HTML docs, stdlib/third-party test suites, cached bytecode,
C/C++ development headers & PDB symbols, Tk/IDLE, ensurepip bundled wheels,
source maps, and accidental installer executables (e.g. ``python-3.13.2-amd64.exe``)
left behind by CI runners.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

# Installer binaries occasionally left in the Python install dir by setup-python
INSTALLER_EXE_RE = re.compile(r"^python-\d+\.\d+.*\.(exe|msi)$", re.IGNORECASE)

# Top-level directories inside python_core that are never needed at runtime
TOP_LEVEL_PRUNE_DIRS = (
    "Doc",
    "Tools",
    "tcl",
    "include",
    "libs",
)

# Standard library sub-directories never needed for headless RPA execution
STDLIB_PRUNE_DIRS = (
    ("Lib", "test"),
    ("Lib", "idlelib"),
    ("Lib", "tkinter"),
    ("Lib", "turtledemo"),
    ("Lib", "unittest", "test"),
    ("Lib", "ensurepip", "_bundled"),
)

# Extensions safe to strip inside Lib/ and DLLs/ (never touches .pyd/.dll/.exe/.py/.onnx/etc.)
DEV_FILE_EXTENSIONS = frozenset(
    {
        ".pyc",
        ".pyo",
        ".pdb",
        ".lib",
        ".a",
        ".h",
        ".hpp",
        ".c",
        ".cpp",
        ".cc",
        ".pxd",
        ".pyx",
        ".map",
    }
)

# Top-level site-packages directories whose internal test folders should be preserved
PROTECTED_SITE_PACKAGES = frozenset({"pytest", "_pytest"})


@dataclass
class PruneReport:
    removed_files: int = 0
    removed_dirs: int = 0
    reclaimed_bytes: int = 0
    categories: dict[str, int] = field(default_factory=dict)

    def add_bytes(self, category: str, size: int) -> None:
        self.reclaimed_bytes += size
        self.categories[category] = self.categories.get(category, 0) + size


def _dir_size(path: Path) -> tuple[int, int]:
    total_bytes = 0
    file_count = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            fp = Path(root) / name
            try:
                if not fp.is_symlink():
                    total_bytes += fp.stat().st_size
                file_count += 1
            except OSError:
                pass
    return total_bytes, file_count


def _remove_dir(path: Path, category: str, report: PruneReport, dry_run: bool) -> None:
    if not path.is_dir():
        return
    size, count = _dir_size(path)
    if not dry_run:
        shutil.rmtree(path, ignore_errors=True)
    report.removed_dirs += 1
    report.removed_files += count
    report.add_bytes(category, size)


def _remove_file(path: Path, category: str, report: PruneReport, dry_run: bool) -> None:
    if not path.is_file():
        return
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    if not dry_run:
        try:
            path.unlink()
        except OSError:
            return
    report.removed_files += 1
    report.add_bytes(category, size)


def prune_python_core(
    target_dir: str | Path,
    *,
    dry_run: bool = False,
    require_python_exe: bool = True,
) -> PruneReport:
    """Prune non-runtime bloat from ``target_dir`` and return a ``PruneReport``."""
    root = Path(target_dir).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"python_core directory does not exist: {root}")

    if require_python_exe:
        has_py = (root / "python.exe").is_file() or (root / "python3").is_file() or (root / "bin" / "python3").is_file()
        if not has_py:
            raise RuntimeError(f"Refusing to prune {root}: no python executable found at root")

    report = PruneReport()

    # 1. Remove accidental Python installer binaries at root (e.g. python-3.13.2-amd64.exe)
    for entry in list(root.iterdir()):
        if entry.is_file() and INSTALLER_EXE_RE.match(entry.name):
            _remove_file(entry, "installer_binaries", report, dry_run)

    # 2. Remove top-level non-runtime directories (Doc, Tools, tcl, include, libs)
    for rel in TOP_LEVEL_PRUNE_DIRS:
        _remove_dir(root / rel, f"top:{rel}", report, dry_run)

    # 3. Remove stdlib non-runtime directories
    for parts in STDLIB_PRUNE_DIRS:
        _remove_dir(root.joinpath(*parts), f"stdlib:{'/'.join(parts)}", report, dry_run)

    # 4. Remove third-party package test suites inside Lib/site-packages/<pkg>/tests
    site_packages = root / "Lib" / "site-packages"
    if site_packages.is_dir():
        for pkg_dir in list(site_packages.iterdir()):
            if not pkg_dir.is_dir():
                continue
            pkg_lower = pkg_dir.name.lower()
            if pkg_lower.startswith("astronverse") or pkg_lower in PROTECTED_SITE_PACKAGES:
                continue
            for test_sub in ("tests", "test"):
                candidate = pkg_dir / test_sub
                if candidate.is_dir():
                    _remove_dir(candidate, "site_packages_tests", report, dry_run)

    # 5. Remove __pycache__ directories and dev/debug/bytecode files recursively
    for cur_root, dirs, files in os.walk(root, topdown=True):
        cur_path = Path(cur_root)
        # Prune __pycache__ directories in-place
        keep_dirs = []
        for d in dirs:
            if d == "__pycache__":
                _remove_dir(cur_path / d, "pycache", report, dry_run)
            else:
                keep_dirs.append(d)
        dirs[:] = keep_dirs

        # Only strip dev/debug/bytecode extensions inside Lib/ or DLLs/ (or .pyc/.pyo/.pdb anywhere)
        rel_parts = cur_path.relative_to(root).parts
        in_lib_or_dlls = bool(rel_parts and rel_parts[0] in ("Lib", "DLLs"))
        for fname in files:
            fp = cur_path / fname
            suffix = fp.suffix.lower()
            if suffix in (".pyc", ".pyo"):
                _remove_file(fp, "bytecode", report, dry_run)
            elif suffix == ".pdb":
                _remove_file(fp, "debug_symbols", report, dry_run)
            elif in_lib_or_dlls and suffix in DEV_FILE_EXTENSIONS:
                _remove_file(fp, "dev_artifacts", report, dry_run)

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prune non-runtime bloat from bundled python_core.")
    parser.add_argument("target_dir", help="Path to build/python_core directory")
    parser.add_argument("--dry-run", action="store_true", help="Calculate savings without deleting files")
    parser.add_argument("--no-exe-check", action="store_true", help="Skip python.exe existence guard")
    args = parser.parse_args(argv)

    report = prune_python_core(
        args.target_dir,
        dry_run=args.dry_run,
        require_python_exe=not args.no_exe_check,
    )
    mb = report.reclaimed_bytes / (1024 * 1024)
    mode = "[DRY-RUN] " if args.dry_run else ""
    print(
        f"{mode}Pruned python_core: removed {report.removed_files} files across "
        f"{report.removed_dirs} dirs, reclaimed {mb:.2f} MB"
    )
    for cat, sz in sorted(report.categories.items(), key=lambda x: -x[1]):
        print(f"  - {cat}: {sz / (1024 * 1024):.2f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
