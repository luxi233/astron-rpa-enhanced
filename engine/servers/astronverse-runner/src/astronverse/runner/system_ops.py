"""System-level ops: Global Hotkey Trigger registry, Cross-platform AutoRun & boot recovery,
hash-cached Project Dependency Manager, and lightweight DataTable preview/edit helper.
"""

from __future__ import annotations

import ast
import csv
import hashlib
import importlib.metadata
import json
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

PIP_MIRROR_PRESETS: dict[str, str] = {
    "official": "https://pypi.org/simple",
    "tsinghua": "https://pypi.tuna.tsinghua.edu.cn/simple",
    "aliyun": "https://mirrors.aliyun.com/pypi/simple/",
    "tencent": "https://mirrors.cloud.tencent.com/pypi/simple",
    "ustc": "https://pypi.mirrors.ustc.edu.cn/simple/",
}

_REQ_LINE_RE = re.compile(
    r"^([A-Za-z0-9][A-Za-z0-9._-]{0,80})(?:\[[A-Za-z0-9._,-]+\])?\s*((?:==|>=|<=|~=|!=|>|<)[^;#\s]+)?$"
)

_MODIFIER_ORDER = ("Ctrl", "Alt", "Shift", "Meta")
_MODIFIER_ALIASES = {
    "control": "Ctrl",
    "ctrl": "Ctrl",
    "alt": "Alt",
    "option": "Alt",
    "shift": "Shift",
    "win": "Meta",
    "cmd": "Meta",
    "command": "Meta",
    "meta": "Meta",
    "super": "Meta",
}


def normalize_hotkey(hotkey: str) -> str:
    """Normalize a hotkey string such as ``ctrl + shift + f9`` into canonical ``Ctrl+Shift+F9``."""
    parts = [p.strip() for p in re.split(r"[+\s]+", str(hotkey or "").strip()) if p.strip()]
    if not parts:
        raise ValueError("hotkey cannot be empty")
    mods: set[str] = set()
    keys: list[str] = []
    for p in parts:
        low = p.lower()
        if low in _MODIFIER_ALIASES:
            mods.add(_MODIFIER_ALIASES[low])
        else:
            keys.append(p.upper() if len(p) <= 3 else p.capitalize())
    if not keys:
        raise ValueError(f"hotkey '{hotkey}' must contain a trigger key")
    ordered_mods = [m for m in _MODIFIER_ORDER if m in mods]
    return "+".join(ordered_mods + keys)


class GlobalHotkeyManager:
    """SQLite-persisted OS global hotkey -> RPA flow trigger registry with conflict detection."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS global_hotkeys (
                    hotkey TEXT PRIMARY KEY,
                    flow_id TEXT NOT NULL,
                    name TEXT NOT NULL DEFAULT '',
                    action TEXT NOT NULL DEFAULT 'run_flow',
                    init_params_json TEXT NOT NULL DEFAULT '{}',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    updated_at REAL NOT NULL
                )
                """
            )

    def bind_hotkey(
        self,
        hotkey: str,
        flow_id: str,
        name: str = "",
        action: str = "run_flow",
        init_params: dict[str, Any] | None = None,
        enabled: bool = True,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        canon = normalize_hotkey(hotkey)
        act = str(action or "run_flow").strip().lower()
        if act not in {"run_flow", "pause_all", "stop_all"}:
            raise ValueError(f"Unsupported hotkey action: {action}")
        now = time.time()
        with self._connect() as conn:
            existing = conn.execute("SELECT flow_id, name FROM global_hotkeys WHERE hotkey = ?", (canon,)).fetchone()
            if existing is not None and not overwrite:
                raise ValueError(
                    f"Hotkey '{canon}' is already bound to '{existing['flow_id']}' ({existing['name']}). Set overwrite=True to replace."
                )
            conn.execute(
                """
                INSERT INTO global_hotkeys (hotkey, flow_id, name, action, init_params_json, enabled, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(hotkey) DO UPDATE SET
                    flow_id = excluded.flow_id,
                    name = excluded.name,
                    action = excluded.action,
                    init_params_json = excluded.init_params_json,
                    enabled = excluded.enabled,
                    updated_at = excluded.updated_at
                """,
                (
                    canon,
                    str(flow_id or "").strip(),
                    str(name or flow_id or canon).strip(),
                    act,
                    json.dumps(dict(init_params or {}), ensure_ascii=False),
                    1 if enabled else 0,
                    now,
                ),
            )
        return self.get_hotkey(canon)

    def get_hotkey(self, hotkey: str) -> dict[str, Any]:
        canon = normalize_hotkey(hotkey)
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM global_hotkeys WHERE hotkey = ?", (canon,)).fetchone()
        if row is None:
            raise KeyError(f"Hotkey '{canon}' not found.")
        return {
            "hotkey": str(row["hotkey"]),
            "flow_id": str(row["flow_id"]),
            "name": str(row["name"]),
            "action": str(row["action"]),
            "init_params": json.loads(row["init_params_json"] or "{}"),
            "enabled": bool(row["enabled"]),
            "updated_at": float(row["updated_at"]),
        }

    def list_hotkeys(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM global_hotkeys ORDER BY updated_at DESC").fetchall()
        return [
            {
                "hotkey": str(r["hotkey"]),
                "flow_id": str(r["flow_id"]),
                "name": str(r["name"]),
                "action": str(r["action"]),
                "init_params": json.loads(r["init_params_json"] or "{}"),
                "enabled": bool(r["enabled"]),
                "updated_at": float(r["updated_at"]),
            }
            for r in rows
        ]

    def delete_hotkey(self, hotkey: str) -> bool:
        canon = normalize_hotkey(hotkey)
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM global_hotkeys WHERE hotkey = ?", (canon,))
        return cur.rowcount > 0

    def resolve_trigger(self, hotkey: str) -> dict[str, Any]:
        canon = normalize_hotkey(hotkey)
        try:
            binding = self.get_hotkey(canon)
        except KeyError:
            return {"matched": False, "hotkey": canon, "binding": None}
        if not binding["enabled"]:
            return {"matched": False, "hotkey": canon, "binding": binding, "reason": "disabled"}
        return {"matched": True, "hotkey": canon, "binding": binding}


class AutoRunManager:
    """Cross-platform OS startup registration and unattended boot-recovery flow queue."""

    def __init__(self, state_file: Path | str, app_name: str = "AstronRPA"):
        self.state_file = Path(state_file).resolve()
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.app_name = app_name

    def _load(self) -> dict[str, Any]:
        if not self.state_file.is_file():
            return {"enabled": False, "executable": sys.executable, "boot_flows": [], "updated_at": 0.0}
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except Exception:
            return {"enabled": False, "executable": sys.executable, "boot_flows": [], "updated_at": 0.0}

    def _save(self, data: dict[str, Any]) -> None:
        data["updated_at"] = time.time()
        self.state_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def get_status(self) -> dict[str, Any]:
        st = self._load()
        return {
            "app_name": self.app_name,
            "platform": sys.platform,
            "enabled": bool(st.get("enabled", False)),
            "executable": str(st.get("executable") or sys.executable),
            "command": f'"{st.get("executable") or sys.executable}" --autorun',
            "boot_flows": list(st.get("boot_flows") or []),
            "updated_at": float(st.get("updated_at") or 0.0),
        }

    def configure(
        self,
        enabled: bool,
        boot_flows: list[str] | None = None,
        executable: str = "",
        apply_os_registration: bool = False,
        autostart_dir: Path | str | None = None,
    ) -> dict[str, Any]:
        st = self._load()
        exe = str(executable or st.get("executable") or sys.executable).strip()
        flows = [str(f).strip() for f in (boot_flows if boot_flows is not None else st.get("boot_flows", [])) if str(f).strip()]
        st["enabled"] = bool(enabled)
        st["executable"] = exe
        st["boot_flows"] = flows
        self._save(st)

        os_artifact = ""
        if apply_os_registration:
            os_artifact = self._sync_os_startup(enabled=bool(enabled), executable=exe, autostart_dir=autostart_dir)

        res = self.get_status()
        res["os_registered"] = bool(apply_os_registration)
        res["os_artifact"] = os_artifact
        return res

    def _sync_os_startup(self, enabled: bool, executable: str, autostart_dir: Path | str | None = None) -> str:
        cmd_line = f'"{executable}" --autorun'
        if sys.platform == "win32" and autostart_dir is None:
            import winreg  # type: ignore[import-not-found]

            key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                if enabled:
                    winreg.SetValueEx(key, self.app_name, 0, winreg.REG_SZ, cmd_line)
                else:
                    try:
                        winreg.DeleteValue(key, self.app_name)
                    except FileNotFoundError:
                        pass
            return f"HKCU\\{key_path}\\{self.app_name}"

        if sys.platform == "darwin" or (autostart_dir is not None and sys.platform == "darwin"):
            base = Path(autostart_dir).expanduser().resolve() if autostart_dir else (Path.home() / "Library" / "LaunchAgents")
            base.mkdir(parents=True, exist_ok=True)
            plist = base / f"com.astron.{self.app_name.lower()}.autorun.plist"
            if enabled:
                plist.write_text(
                    '<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                    '<plist version="1.0"><dict>\n'
                    f"  <key>Label</key><string>com.astron.{self.app_name.lower()}.autorun</string>\n"
                    f"  <key>ProgramArguments</key><array><string>{executable}</string><string>--autorun</string></array>\n"
                    "  <key>RunAtLoad</key><true/>\n"
                    "</dict></plist>\n",
                    encoding="utf-8",
                )
            elif plist.exists():
                plist.unlink()
            return str(plist)

        base = Path(autostart_dir).expanduser().resolve() if autostart_dir else (Path.home() / ".config" / "autostart")
        base.mkdir(parents=True, exist_ok=True)
        desktop = base / f"{self.app_name.lower()}-autorun.desktop"
        if enabled:
            desktop.write_text(
                f"[Desktop Entry]\nType=Application\nName={self.app_name}\nExec={cmd_line}\nX-GNOME-Autostart-enabled=true\n",
                encoding="utf-8",
            )
        elif desktop.exists():
            desktop.unlink()
        return str(desktop)


class ProjectDependencyManager:
    """File-hash cached per-project AST dependency scanner, requirements validator, and pip mirror manager."""

    _IMPORT_TO_PIP = {
        "cv2": "opencv-python",
        "PIL": "Pillow",
        "yaml": "PyYAML",
        "fitz": "PyMuPDF",
        "bs4": "beautifulsoup4",
        "sklearn": "scikit-learn",
        "win32com": "pywin32",
        "win32gui": "pywin32",
        "win32api": "pywin32",
        "Crypto": "pycryptodome",
    }

    def __init__(self, cache_db: Path | str):
        self.cache_db = Path(cache_db).resolve()
        self.cache_db.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.cache_db))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS dep_scan_cache (
                    project_key TEXT PRIMARY KEY,
                    tree_hash TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )

    @staticmethod
    def _hash_project_tree(project_dir: Path) -> tuple[str, list[Path]]:
        py_files = sorted(
            p for p in project_dir.rglob("*.py") if p.is_file() and "__pycache__" not in p.parts and ".venv" not in p.parts
        )
        h = hashlib.sha256()
        for f in py_files:
            rel = str(f.relative_to(project_dir))
            h.update(rel.encode("utf-8"))
            h.update(b"\0")
            h.update(f.read_bytes())
            h.update(b"\0")
        return f"dependency-v4:{h.hexdigest()}", py_files

    def analyze_project(self, project_dir: Path | str, force_refresh: bool = False) -> dict[str, Any]:
        root = Path(project_dir).expanduser().resolve()
        if not root.is_dir():
            raise FileNotFoundError(f"Project directory not found: {root}")

        tree_hash, py_files = self._hash_project_tree(root)
        pkey = str(root)
        if not force_refresh:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT tree_hash, result_json FROM dep_scan_cache WHERE project_key = ?", (pkey,)
                ).fetchone()
            if row is not None and str(row["tree_hash"]) == tree_hash:
                cached = json.loads(row["result_json"])
                cached["cache_hit"] = True
                return cached

        stdlib = set(getattr(sys, "stdlib_module_names", set()))
        local_mods = {f.stem for f in py_files}
        imports: set[str] = set()
        parse_errors: list[str] = []

        for f in py_files:
            try:
                tree = ast.parse(f.read_text(encoding="utf-8", errors="replace"), filename=str(f))
            except SyntaxError as exc:
                parse_errors.append(f"{f.name}: {exc.msg}")
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        imports.add(alias.name.split(".")[0])
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    imports.add(node.module.split(".")[0])

        third_party = sorted(m for m in imports if m and m not in stdlib and m not in local_mods and not m.startswith("astronverse"))
        installed: list[str] = []
        missing: list[str] = []
        for mod in third_party:
            pkg = self._IMPORT_TO_PIP.get(mod, mod)
            try:
                importlib.metadata.version(pkg)
                installed.append(pkg)
            except importlib.metadata.PackageNotFoundError:
                if importlib.util.find_spec(mod) is not None:
                    installed.append(pkg)
                else:
                    missing.append(pkg)

        result = {
            "project_dir": pkey,
            "cache_key": tree_hash,
            "cache_hit": False,
            "file_count": len(py_files),
            "third_party_packages": sorted(set(installed + missing)),
            "installed": sorted(set(installed)),
            "missing": sorted(set(missing)),
            "parse_errors": parse_errors,
            "mirrors": PIP_MIRROR_PRESETS,
        }
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO dep_scan_cache (project_key, tree_hash, result_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(project_key) DO UPDATE SET
                    tree_hash = excluded.tree_hash,
                    result_json = excluded.result_json,
                    updated_at = excluded.updated_at
                """,
                (pkey, tree_hash, json.dumps(result, ensure_ascii=False), time.time()),
            )
        return result

    @staticmethod
    def validate_requirements(requirements_text: str, mirror: str = "tsinghua") -> dict[str, Any]:
        """Validate ``requirements.txt`` lines for PEP 508 safety, duplicates, version conflicts, and install status."""
        seen: dict[str, list[str]] = {}
        invalid_lines: list[dict[str, Any]] = []
        valid_specs: list[dict[str, Any]] = []
        conflicts: list[dict[str, Any]] = []

        for lineno, raw in enumerate((requirements_text or "").splitlines(), start=1):
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            m = _REQ_LINE_RE.match(line)
            if not m:
                invalid_lines.append({"line": lineno, "text": raw, "reason": "invalid or unsafe requirement syntax"})
                continue
            pkg_name = m.group(1)
            norm = pkg_name.lower().replace("_", "-")
            spec = m.group(2) or ""
            seen.setdefault(norm, []).append(spec or "*")
            try:
                inst_ver = importlib.metadata.version(pkg_name)
            except importlib.metadata.PackageNotFoundError:
                inst_ver = None
            valid_specs.append({"package": pkg_name, "constraint": spec, "installed_version": inst_ver})

        for norm, specs in seen.items():
            if len(specs) > 1:
                conflicts.append({"package": norm, "constraints": specs})

        mirror_url = PIP_MIRROR_PRESETS.get(mirror, mirror if mirror.startswith(("http://", "https://")) else PIP_MIRROR_PRESETS["official"])
        return {
            "valid": len(invalid_lines) == 0 and len(conflicts) == 0,
            "package_count": len(valid_specs),
            "packages": valid_specs,
            "invalid_lines": invalid_lines,
            "conflicts": conflicts,
            "recommended_mirror": mirror_url,
            "available_mirrors": PIP_MIRROR_PRESETS,
        }


def preview_or_edit_datatable(
    file_path: str,
    edits: list[dict[str, Any]] | None = None,
    max_rows: int = 50,
    save: bool = False,
) -> dict[str, Any]:
    """Load, preview, apply cell edits, and optionally save a CSV/JSON/Excel table for in-Studio debugging."""
    p = Path(file_path).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Table file not found: {p}")
    ext = p.suffix.lower()
    headers: list[str] = []
    rows: list[list[Any]] = []

    if ext == ".csv":
        with p.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
            all_rows = list(csv.reader(f))
        if all_rows:
            headers = all_rows[0]
            rows = [list(r) for r in all_rows[1:]]
    elif ext == ".json":
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, list) and raw and isinstance(raw[0], dict):
            headers = list(raw[0].keys())
            rows = [[item.get(h, "") for h in headers] for item in raw]
        elif isinstance(raw, list):
            rows = [list(r) if isinstance(r, list) else [r] for r in raw]
            headers = [f"col_{i}" for i in range(len(rows[0]))] if rows else []
    elif ext in {".xlsx", ".xlsm"}:
        import openpyxl

        wb = openpyxl.load_workbook(str(p))
        try:
            ws = wb.active
            all_rows = [list(r) for r in ws.iter_rows(values_only=True)]
            if all_rows:
                headers = ["" if v is None else str(v) for v in all_rows[0]]
                rows = [["" if v is None else v for v in r] for r in all_rows[1:]]
        finally:
            wb.close()
    else:
        raise ValueError(f"Unsupported table format: {ext} (supported: .csv, .json, .xlsx)")

    applied_edits = 0
    for ed in edits or []:
        if not isinstance(ed, dict):
            continue
        r_idx = int(ed.get("row", -1))
        c_idx = int(ed.get("col", -1))
        if 0 <= r_idx < len(rows) and c_idx >= 0:
            while len(rows[r_idx]) <= c_idx:
                rows[r_idx].append("")
            rows[r_idx][c_idx] = ed.get("value", "")
            applied_edits += 1

    saved = False
    if save and applied_edits > 0:
        if ext == ".csv":
            with p.open("w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                if headers:
                    w.writerow(headers)
                w.writerows(rows)
            saved = True
        elif ext == ".json":
            objs = [{headers[i]: (r[i] if i < len(r) else "") for i in range(len(headers))} for r in rows]
            p.write_text(json.dumps(objs, ensure_ascii=False, indent=2), encoding="utf-8")
            saved = True
        elif ext in {".xlsx", ".xlsm"}:
            import openpyxl

            wb = openpyxl.Workbook()
            ws = wb.active
            if headers:
                ws.append(headers)
            for r in rows:
                ws.append(r)
            wb.save(str(p))
            saved = True

    cap = max(1, min(int(max_rows), 500))
    return {
        "ok": True,
        "path": str(p),
        "format": ext.lstrip("."),
        "headers": headers,
        "total_rows": len(rows),
        "rows": rows[:cap],
        "applied_edits": applied_edits,
        "saved": saved,
    }
