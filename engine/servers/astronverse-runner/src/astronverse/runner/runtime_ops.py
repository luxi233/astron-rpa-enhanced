"""Runtime closed-loop verification, artifact context summarization, safe pip installation, and log reader."""

from __future__ import annotations

import csv
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

# Strict PEP 508-safe single package specifier (forbids CLI flags, shell chars, URLs, path traversal)
_SAFE_PKG_SPEC_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}(?:\[[A-Za-z0-9._,-]{1,60}\])?(?:(?:==|>=|<=|~=|!=|>|<)[A-Za-z0-9._*+-]{1,40}(?:,(?:==|>=|<=|~=|!=|>|<)[A-Za-z0-9._*+-]{1,40})*)?$"
)


def _extract_field(actual: Any, field: str) -> tuple[bool, Any]:
    if not field:
        return True, actual
    cur = actual
    for part in field.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, (list, tuple)) and part.isdigit() and 0 <= int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return False, None
    return True, cur


def verify_runtime_output(actual_result: Any, assertions: list[dict[str, Any]]) -> dict[str, Any]:
    """Run declarative assertions (equals, contains, gt, lt, exists, regex, file_exists) against flow output."""
    results: list[dict[str, Any]] = []
    passed = 0
    for idx, rule in enumerate(assertions or []):
        if not isinstance(rule, dict):
            continue
        op = str(rule.get("op") or rule.get("type") or "equals").strip().lower()
        field = str(rule.get("field") or rule.get("path") or "").strip()
        expected = rule.get("expected", rule.get("value"))
        found, actual = _extract_field(actual_result, field)
        ok = False
        detail = ""

        if op == "exists":
            ok = found and actual is not None and actual != ""
            detail = f"found={found}, value={actual!r}"
        elif op == "equals":
            ok = found and actual == expected
            detail = f"actual={actual!r} == expected={expected!r}"
        elif op == "contains":
            ok = found and (
                (isinstance(actual, str) and str(expected) in actual)
                or (isinstance(actual, (list, tuple, set, dict)) and expected in actual)
            )
            detail = f"expected {expected!r} in {actual!r}"
        elif op == "gt":
            try:
                ok = found and float(actual) > float(expected)
            except (TypeError, ValueError):
                ok = False
            detail = f"actual={actual!r} > expected={expected!r}"
        elif op == "lt":
            try:
                ok = found and float(actual) < float(expected)
            except (TypeError, ValueError):
                ok = False
            detail = f"actual={actual!r} < expected={expected!r}"
        elif op == "regex":
            ok = found and bool(re.search(str(expected or ""), str(actual or "")))
            detail = f"regex={expected!r} on {actual!r}"
        elif op == "file_exists":
            target = str(expected if expected is not None else (actual or "")).strip()
            ok = bool(target) and Path(target).expanduser().is_file()
            detail = f"file={target!r}"
        else:
            detail = f"unsupported assertion op: {op}"

        if ok:
            passed += 1
        results.append(
            {
                "index": idx,
                "op": op,
                "field": field,
                "passed": ok,
                "detail": detail,
            }
        )

    total = len(results)
    return {
        "ok": passed == total,
        "total": total,
        "passed": passed,
        "failed": total - passed,
        "results": results,
    }


def build_artifact_context(paths: list[str], max_preview_chars: int = 2000) -> dict[str, Any]:
    """Summarize execution output files (Excel, CSV, JSON, images, text) into an LLM-ready context bundle."""
    cap = max(100, min(int(max_preview_chars), 20000))
    items: list[dict[str, Any]] = []
    for raw_p in paths or []:
        p = Path(str(raw_p)).expanduser().resolve()
        if not p.exists():
            items.append({"path": str(p), "exists": False, "kind": "missing"})
            continue
        size = p.stat().st_size if p.is_file() else 0
        suffix = p.suffix.lower()
        entry: dict[str, Any] = {
            "path": str(p),
            "name": p.name,
            "exists": True,
            "size_bytes": size,
            "ext": suffix,
        }
        try:
            if suffix == ".json":
                parsed = json.loads(p.read_text(encoding="utf-8", errors="replace"))
                entry["kind"] = "json"
                if isinstance(parsed, dict):
                    entry["keys"] = list(parsed.keys())[:30]
                elif isinstance(parsed, list):
                    entry["length"] = len(parsed)
                entry["preview"] = json.dumps(parsed, ensure_ascii=False)[:cap]
            elif suffix == ".csv":
                entry["kind"] = "csv"
                with p.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
                    reader = csv.reader(f)
                    rows: list[list[str]] = []
                    total_rows = 0
                    for row in reader:
                        total_rows += 1
                        if len(rows) < 6:
                            rows.append(row)
                entry["headers"] = rows[0] if rows else []
                entry["row_count"] = max(0, total_rows - 1)
                entry["sample_rows"] = rows[1:6]
            elif suffix in {".xlsx", ".xlsm"}:
                entry["kind"] = "excel"
                import openpyxl

                wb = openpyxl.load_workbook(str(p), read_only=True, data_only=True)
                try:
                    sheets = list(wb.sheetnames)
                    ws = wb[sheets[0]] if sheets else None
                    sample: list[list[Any]] = []
                    if ws is not None:
                        for idx, row in enumerate(ws.iter_rows(values_only=True)):
                            if idx >= 6:
                                break
                            sample.append(["" if v is None else v for v in row[:20]])
                    entry["sheets"] = sheets
                    entry["headers"] = sample[0] if sample else []
                    entry["sample_rows"] = sample[1:6]
                finally:
                    wb.close()
            elif suffix in {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif"}:
                entry["kind"] = "image"
                try:
                    from PIL import Image

                    with Image.open(p) as im:
                        entry["width"], entry["height"] = im.size
                        entry["mode"] = im.mode
                except Exception:
                    pass
            else:
                entry["kind"] = "text"
                text = p.read_text(encoding="utf-8", errors="replace")
                entry["preview"] = text[:cap]
                entry["truncated"] = len(text) > cap
        except Exception as exc:
            entry["error"] = str(exc)
        items.append(entry)

    return {"count": len(items), "artifacts": items}


def safe_install_python_package(
    package_spec: str,
    dry_run: bool = False,
    index_url: str = "",
) -> dict[str, Any]:
    """Validate a PEP 508 package specifier and install it safely (no shell, no arbitrary CLI flags)."""
    spec = str(package_spec or "").strip()
    if not spec or not _SAFE_PKG_SPEC_RE.match(spec):
        raise ValueError(
            f"Unsafe or invalid package specifier: {package_spec!r}. Only standard PEP 508 package names/versions are allowed."
        )
    cmd = [sys.executable, "-m", "pip", "install", "--no-input", spec]
    if index_url and index_url.strip():
        idx = index_url.strip()
        if not idx.startswith(("https://", "http://")):
            raise ValueError("index_url must start with http:// or https://")
        cmd.extend(["-i", idx])
    if dry_run:
        return {"ok": True, "dry_run": True, "package": spec, "command": cmd}
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300, check=False)
    return {
        "ok": proc.returncode == 0,
        "dry_run": False,
        "package": spec,
        "returncode": proc.returncode,
        "stdout": proc.stdout[-4000:],
        "stderr": proc.stderr[-2000:],
    }


def read_or_export_execution_logs(
    log_dir: Path | str,
    execution_id: str = "",
    tail_lines: int = 100,
    export_path: str = "",
) -> dict[str, Any]:
    """Read tail lines of execution logs under ``log_dir`` and optionally export them to a file."""
    root = Path(log_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    limit = max(1, min(int(tail_lines), 5000))

    candidates: list[Path] = []
    if execution_id.strip():
        safe_id = Path(execution_id.strip()).name
        for ext in (".log", ".jsonl", ".txt", ".json", ""):
            p = root / f"{safe_id}{ext}"
            if p.is_file():
                candidates.append(p)
        if not candidates:
            candidates = sorted(
                [p for p in root.rglob("*") if p.is_file() and safe_id in p.name],
                key=lambda x: x.stat().st_mtime,
                reverse=True,
            )
    else:
        candidates = sorted(
            [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in {".log", ".jsonl", ".txt", ".json"}],
            key=lambda x: x.stat().st_mtime,
            reverse=True,
        )

    if not candidates:
        return {
            "ok": True,
            "found": False,
            "log_file": "",
            "line_count": 0,
            "lines": [],
            "exported_to": "",
        }

    target = candidates[0]
    all_lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    selected = all_lines[-limit:]

    exported_to = ""
    if export_path.strip():
        out = Path(export_path).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(selected) + ("\n" if selected else ""), encoding="utf-8")
        exported_to = str(out)

    return {
        "ok": True,
        "found": True,
        "log_file": str(target),
        "total_lines": len(all_lines),
        "line_count": len(selected),
        "lines": selected,
        "exported_to": exported_to,
    }
