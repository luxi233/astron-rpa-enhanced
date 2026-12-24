"""Transactional SHA-256 delta auto-updater with atomic backup/rollback for standalone EXE bundles."""

from __future__ import annotations

import hashlib
import logging
import shutil
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger(__name__)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().lower()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


class StandaloneAutoUpdater:
    """Delta updater for packaged AstronRPA standalone apps with `.temp`/`.old` atomic rollback."""

    def __init__(
        self,
        bundle_dir: Path | str,
        http_get: Callable[..., Any] | None = None,
        is_busy_fn: Callable[[], bool] | None = None,
    ):
        self.bundle_dir = Path(bundle_dir).resolve()
        self._http_get = http_get
        self._is_busy_fn = is_busy_fn
        self._lock = threading.Lock()

    def _get(self, url: str, timeout: int = 20) -> Any:
        fn = self._http_get if self._http_get is not None else requests.get
        resp = fn(url, timeout=timeout)
        if hasattr(resp, "raise_for_status"):
            resp.raise_for_status()
        return resp

    def _safe_target(self, rel_path: str) -> Path:
        candidate = (self.bundle_dir / rel_path).resolve()
        try:
            candidate.relative_to(self.bundle_dir)
        except ValueError as exc:
            raise PermissionError(f"Update path escapes bundle root: {rel_path}") from exc
        return candidate

    def check_and_apply(self, manifest_url: str, dry_run: bool = False) -> dict[str, Any]:
        """Fetch update manifest, verify SHA-256 digests, and atomically swap changed files."""
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("resource_busy: another update is already in progress.")
        try:
            if self._is_busy_fn is not None and self._is_busy_fn():
                raise RuntimeError("resource_busy: cannot apply update while a flow execution is active.")

            manifest = self._get(manifest_url).json()
            version = str(manifest.get("version") or "unknown")
            entries = list(manifest.get("files") or [])

            pending: list[dict[str, str]] = []
            for item in entries:
                rel = str(item["path"])
                expected_sha = str(item["sha256"]).lower()
                file_url = str(item["url"])
                target = self._safe_target(rel)
                if target.is_file() and _sha256_file(target) == expected_sha:
                    continue
                pending.append({"path": rel, "sha256": expected_sha, "url": file_url})

            if dry_run or not pending:
                return {
                    "version": version,
                    "update_available": len(pending) > 0,
                    "dry_run": dry_run,
                    "updated_files": [p["path"] for p in pending] if not dry_run else [],
                    "pending_files": [p["path"] for p in pending],
                }

            temp_dir = self.bundle_dir / ".temp_update"
            backup_dir = self.bundle_dir / ".old_backup"
            shutil.rmtree(temp_dir, ignore_errors=True)
            shutil.rmtree(backup_dir, ignore_errors=True)
            temp_dir.mkdir(parents=True, exist_ok=True)
            backup_dir.mkdir(parents=True, exist_ok=True)

            staged: list[tuple[Path, Path, Path]] = []
            try:
                # Phase 1: download and verify SHA-256 into .temp_update
                for item in pending:
                    resp = self._get(item["url"])
                    raw = resp.content if isinstance(resp.content, (bytes, bytearray)) else bytes(resp.content)
                    actual_sha = _sha256_bytes(bytes(raw))
                    if actual_sha != item["sha256"]:
                        raise ValueError(
                            f"SHA-256 mismatch for {item['path']}: expected {item['sha256']}, got {actual_sha}"
                        )
                    tmp_file = temp_dir / item["path"]
                    tmp_file.parent.mkdir(parents=True, exist_ok=True)
                    tmp_file.write_bytes(bytes(raw))
                    dst = self._safe_target(item["path"])
                    bak = backup_dir / item["path"]
                    staged.append((tmp_file, dst, bak))

                # Phase 2: backup originals to .old_backup and swap staged files into place
                swapped: list[tuple[Path, Path, bool]] = []
                try:
                    for tmp_file, dst, bak in staged:
                        existed = dst.is_file()
                        if existed:
                            bak.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(dst, bak)
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(tmp_file), str(dst))
                        swapped.append((dst, bak, existed))
                except Exception:
                    for dst, bak, existed in reversed(swapped):
                        if existed and bak.is_file():
                            shutil.copy2(bak, dst)
                        elif not existed and dst.is_file():
                            dst.unlink()
                    raise

                return {
                    "version": version,
                    "update_available": True,
                    "dry_run": False,
                    "updated_files": [p["path"] for p in pending],
                    "pending_files": [],
                }
            finally:
                shutil.rmtree(temp_dir, ignore_errors=True)
                shutil.rmtree(backup_dir, ignore_errors=True)
        finally:
            self._lock.release()
