"""Debounced, SHA-256 content-hash deduplicated modified-file trigger tracker."""

from __future__ import annotations

import fnmatch
import hashlib
import time
from pathlib import Path
from typing import Any

IGNORED_TEMP_SUFFIXES = frozenset({".tmp", ".crdownload", ".part", ".download", ".swp", ".bak"})


class ModifiedFilesTracker:
    """Detect newly created or content-changed files while ignoring temp files and duplicate same-content saves."""

    def __init__(
        self,
        watch_dir: str | Path,
        *,
        pattern: str = "*",
        recursive: bool = False,
        debounce_ms: int = 100,
    ) -> None:
        self.watch_dir = Path(watch_dir).expanduser().resolve()
        self.pattern = pattern or "*"
        self.recursive = bool(recursive)
        self.debounce_sec = max(0.0, int(debounce_ms) / 1000.0)
        # path -> {"sha256": str, "mtime": float, "size": int}
        self._state: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _is_temp_file(p: Path) -> bool:
        name = p.name
        if name.startswith((".", "~$")):
            return True
        return p.suffix.lower() in IGNORED_TEMP_SUFFIXES

    def _scan_files(self) -> list[Path]:
        if not self.watch_dir.is_dir():
            return []
        it = self.watch_dir.rglob("*") if self.recursive else self.watch_dir.iterdir()
        return sorted(
            p
            for p in it
            if p.is_file() and not self._is_temp_file(p) and fnmatch.fnmatch(p.name, self.pattern)
        )

    def poll_changes(self, *, emit_initial: bool = False) -> dict[str, Any]:
        """Scan directory and return debounced, SHA-256 deduplicated create/modify/delete events."""
        now = time.time()
        first_run = len(self._state) == 0
        current_paths: set[str] = set()
        events: list[dict[str, Any]] = []

        for fp in self._scan_files():
            st = fp.stat()
            if self.debounce_sec > 0 and (now - st.st_mtime) < self.debounce_sec and not first_run:
                continue
            key = str(fp)
            current_paths.add(key)
            sha = hashlib.sha256(fp.read_bytes()).hexdigest()
            prev = self._state.get(key)

            if prev is None:
                self._state[key] = {"sha256": sha, "mtime": st.st_mtime, "size": st.st_size}
                if not first_run or emit_initial:
                    events.append({"event": "created", "path": key, "name": fp.name, "bytes": st.st_size, "sha256": sha})
            elif prev["sha256"] != sha:
                self._state[key] = {"sha256": sha, "mtime": st.st_mtime, "size": st.st_size}
                events.append({"event": "modified", "path": key, "name": fp.name, "bytes": st.st_size, "sha256": sha})
            else:
                # Same content hash (e.g. redundant touch/save) -> deduplicated!
                prev["mtime"] = st.st_mtime

        if not first_run:
            for old_key in list(self._state.keys()):
                if old_key not in current_paths and not Path(old_key).is_file():
                    del self._state[old_key]
                    events.append({"event": "deleted", "path": old_key, "name": Path(old_key).name})

        return {
            "watch_dir": str(self.watch_dir),
            "tracked_files": len(self._state),
            "event_count": len(events),
            "events": events,
        }
