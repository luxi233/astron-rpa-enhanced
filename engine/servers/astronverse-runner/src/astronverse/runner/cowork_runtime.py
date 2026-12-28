"""Cowork-inspired runtime modules: Dual-mode Virtual Desktop Selector & Digest-Verified Plugin Registry."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any


class VirtualDesktopStrategySelector:
    """Selects optimal desktop isolation backend with automatic Windows Home fallback.

    - Windows Pro/Enterprise/Server with Child Sessions supported -> ``child_session``
    - Windows Home Edition (lacks RDP Child Session) -> ``offscreen_desktop`` (Win32 CreateDesktopW)
      with secondary fallback ``isolated_browser``
    - Linux -> ``xvfb_virtual_display`` / ``isolated_browser``
    - macOS -> ``isolated_browser``
    """

    @staticmethod
    def detect_strategy(
        *,
        os_name: str | None = None,
        windows_edition: str | None = None,
        child_session_supported: bool | None = None,
        has_pip_host_exe: bool | None = None,
        prefer_mode: str = "auto",
    ) -> dict[str, Any]:
        sys_name = (os_name or platform.system()).lower()
        edition = (windows_edition or os.environ.get("ASTRON_WINDOWS_EDITION", "")).strip()
        edition_lower = edition.lower()

        if has_pip_host_exe is None:
            pip_env = os.environ.get("ASTRON_PIP_HOST_EXE", "").strip()
            has_pip_host_exe = bool(pip_env and Path(pip_env).is_file())

        is_win_home = "home" in edition_lower or "core" in edition_lower
        if child_session_supported is None:
            child_session_supported = (sys_name == "windows") and (not is_win_home)

        fallback_chain: list[str] = []
        if sys_name == "windows":
            if child_session_supported and has_pip_host_exe:
                fallback_chain = ["child_session", "offscreen_desktop", "isolated_browser"]
            elif child_session_supported:
                fallback_chain = ["offscreen_desktop", "isolated_browser", "child_session"]
            else:
                fallback_chain = ["offscreen_desktop", "isolated_browser"]
        elif sys_name == "linux":
            fallback_chain = ["xvfb_virtual_display", "isolated_browser"]
        else:
            fallback_chain = ["isolated_browser"]

        selected = fallback_chain[0]
        if prefer_mode != "auto" and prefer_mode in fallback_chain:
            selected = prefer_mode

        return {
            "os": sys_name,
            "windows_edition": edition or "unknown",
            "child_session_supported": bool(child_session_supported),
            "has_pip_host_exe": bool(has_pip_host_exe),
            "selected_mode": selected,
            "fallback_chain": fallback_chain,
            "non_intrusive_input": selected in ("child_session", "offscreen_desktop", "xvfb_virtual_display", "isolated_browser"),
        }


class DesktopReadinessProbe:
    """Multi-dimensional virtual desktop / Child Session readiness probe (shell, DWM, non-black ratio, pwsh)."""

    @staticmethod
    def compute_non_black_pct(image_bytes: bytes, *, black_threshold: int = 12) -> float:
        """Compute percentage (0..100) of non-black pixels from PNG/JPEG/BMP bytes."""
        if not image_bytes:
            return 0.0
        import io
        from PIL import Image

        with Image.open(io.BytesIO(image_bytes)) as img:
            rgb = img.convert("RGB")
            # Downsample for fast probe on 4K displays
            rgb.thumbnail((160, 90))
            raw = rgb.tobytes()
            total_pixels = len(raw) // 3
            if total_pixels == 0:
                return 0.0
            non_black = sum(
                1
                for i in range(0, len(raw), 3)
                if raw[i] > black_threshold or raw[i + 1] > black_threshold or raw[i + 2] > black_threshold
            )
            return round((non_black / total_pixels) * 100.0, 2)

    @classmethod
    def probe_once(
        cls,
        *,
        image_bytes: bytes | None = None,
        min_non_black_pct: float = 1.5,
    ) -> dict[str, Any]:
        """Run a single desktop readiness check across desktop handle, Explorer shell, DWM, and pixel content."""
        t0 = time.monotonic()
        sys_name = platform.system().lower()
        desktop_opened = True
        shell_ready = True
        dwm_enabled: bool | None = None
        pwsh_path = shutil.which("pwsh") or shutil.which("pwsh.exe") or shutil.which("powershell.exe") or ""
        warnings: list[str] = []

        if sys_name == "windows":
            try:
                import ctypes

                user32 = ctypes.windll.user32
                hdesk = user32.OpenInputDesktop(0, False, 0x0001)
                desktop_opened = bool(hdesk)
                if hdesk:
                    user32.CloseDesktop(hdesk)
                progman = user32.FindWindowW("Progman", None)
                tray = user32.FindWindowW("Shell_TrayWnd", None)
                shell_ready = bool(progman or tray)
                if not shell_ready:
                    warnings.append("Explorer shell windows (Progman/Shell_TrayWnd) not found yet")
                try:
                    enabled = ctypes.c_int(0)
                    ctypes.windll.dwmapi.DwmIsCompositionEnabled(ctypes.byref(enabled))
                    dwm_enabled = bool(enabled.value)
                except Exception:
                    dwm_enabled = None
            except Exception as exc:
                desktop_opened = False
                shell_ready = False
                warnings.append(f"Win32 desktop probe error: {exc}")

        non_black_pct: float | None = None
        if image_bytes is not None:
            non_black_pct = cls.compute_non_black_pct(image_bytes)
            if non_black_pct < float(min_non_black_pct):
                warnings.append(f"Screen appears black/blank (non_black_pct={non_black_pct}% < {min_non_black_pct}%)")

        ready = desktop_opened and shell_ready and (non_black_pct is None or non_black_pct >= float(min_non_black_pct))
        return {
            "ready": ready,
            "platform": sys_name,
            "desktop_opened": desktop_opened,
            "shell_ready": shell_ready,
            "dwm_enabled": dwm_enabled,
            "non_black_pct": non_black_pct,
            "pwsh_available": bool(pwsh_path),
            "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 2),
            "warnings": warnings,
        }

    @classmethod
    def wait_until_ready(
        cls,
        *,
        timeout_seconds: float = 10.0,
        poll_interval: float = 0.25,
        min_non_black_pct: float = 1.5,
        frame_provider: Any | None = None,
    ) -> dict[str, Any]:
        """Poll desktop readiness until ready or timeout_seconds elapses."""
        deadline = time.monotonic() + max(0.1, float(timeout_seconds))
        probes = 0
        last: dict[str, Any] = {}
        while True:
            probes += 1
            frame = frame_provider() if callable(frame_provider) else None
            last = cls.probe_once(image_bytes=frame, min_non_black_pct=min_non_black_pct)
            if last["ready"] or time.monotonic() >= deadline:
                last["probes"] = probes
                return last
            time.sleep(max(0.02, float(poll_interval)))


def compute_directory_digest(directory: str | Path) -> str:
    """Compute a deterministic SHA-256 contentDigest over all files in a plugin directory."""
    root = Path(directory).resolve()
    h = hashlib.sha256()
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.name != ".DS_Store")
    for fp in files:
        rel = fp.relative_to(root).as_posix().encode("utf-8")
        h.update(rel + b"\x00")
        h.update(fp.read_bytes())
        h.update(b"\x00")
    return h.hexdigest()


class DigestPluginRegistry:
    """Transactional plugin installer/upgrader backed by SHA-256 contentDigest index.json.

    Guarantees:
    - Deterministic SHA-256 content verification before activating a plugin.
    - Atomic staging -> backup -> swap upgrade preserving stable ``pluginId``.
    - Automatic rollback if any validation or swap step fails (never degrades into duplicate installs).
    """

    def __init__(self, root_dir: str | Path) -> None:
        self.root_dir = Path(root_dir)
        self.plugins_dir = self.root_dir / "installed"
        self.staging_dir = self.root_dir / ".staging"
        self.index_path = self.root_dir / "index.json"
        self.plugins_dir.mkdir(parents=True, exist_ok=True)

    def load_index(self) -> dict[str, Any]:
        if not self.index_path.is_file():
            return {"schemaVersion": 1, "plugins": []}
        return json.loads(self.index_path.read_text(encoding="utf-8"))

    def _save_index(self, index_data: dict[str, Any]) -> None:
        self.root_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.index_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(index_data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.index_path)

    def _safe_extract_zip(self, zip_path: Path, dest: Path) -> None:
        dest_resolved = dest.resolve()
        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.infolist():
                target = (dest_resolved / member.filename).resolve()
                if not str(target).startswith(str(dest_resolved) + os.sep) and target != dest_resolved:
                    raise ValueError(f"Blocked zip-slip entry in plugin archive: {member.filename}")
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(zf.read(member.filename))

    def install_or_upgrade(
        self,
        plugin_id: str,
        source_path: str | Path,
        *,
        version: str = "1.0.0",
        expected_digest: str | None = None,
    ) -> dict[str, Any]:
        if not plugin_id or "/" in plugin_id or "\\" in plugin_id or ".." in plugin_id:
            raise ValueError(f"Invalid plugin_id: {plugin_id!r}")

        src = Path(source_path)
        if not src.exists():
            raise FileNotFoundError(f"Plugin source does not exist: {src}")

        stage = self.staging_dir / f"{plugin_id}_{int(time.time() * 1000)}"
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
        stage.mkdir(parents=True, exist_ok=True)

        target = self.plugins_dir / plugin_id
        backup = self.plugins_dir / f".{plugin_id}.bak"

        try:
            if src.is_file() and src.suffix.lower() == ".zip":
                self._safe_extract_zip(src, stage)
            elif src.is_dir():
                shutil.copytree(src, stage, dirs_exist_ok=True)
            else:
                raise ValueError("Plugin source must be a directory or .zip archive")

            actual_digest = compute_directory_digest(stage)
            if expected_digest and actual_digest.lower() != expected_digest.strip().lower():
                raise ValueError(
                    f"Plugin contentDigest mismatch for '{plugin_id}': expected {expected_digest}, got {actual_digest}"
                )

            had_existing = target.exists()
            if backup.exists():
                shutil.rmtree(backup, ignore_errors=True)
            if had_existing:
                target.rename(backup)

            try:
                stage.rename(target)
            except Exception:
                if had_existing and backup.exists():
                    backup.rename(target)
                raise

            if backup.exists():
                shutil.rmtree(backup, ignore_errors=True)

            index = self.load_index()
            plugins = [p for p in index.get("plugins", []) if p.get("pluginId") != plugin_id]
            record = {
                "pluginId": plugin_id,
                "version": version,
                "contentDigest": actual_digest,
                "installedAt": int(time.time()),
                "action": "upgraded" if had_existing else "installed",
            }
            plugins.append(record)
            plugins.sort(key=lambda x: x["pluginId"])
            index["plugins"] = plugins
            self._save_index(index)
            return record
        finally:
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)

    def uninstall(self, plugin_id: str) -> dict[str, Any]:
        target = self.plugins_dir / plugin_id
        existed = target.exists()
        if existed:
            shutil.rmtree(target, ignore_errors=True)
        index = self.load_index()
        before = len(index.get("plugins", []))
        index["plugins"] = [p for p in index.get("plugins", []) if p.get("pluginId") != plugin_id]
        self._save_index(index)
        return {"pluginId": plugin_id, "removed": existed or len(index["plugins"]) < before}

    def verify_all_installed(self) -> dict[str, Any]:
        index = self.load_index()
        results: list[dict[str, Any]] = []
        all_ok = True
        for item in index.get("plugins", []):
            pid = item.get("pluginId", "")
            expected = item.get("contentDigest", "")
            target = self.plugins_dir / pid
            if not target.is_dir():
                all_ok = False
                results.append({"pluginId": pid, "status": "missing", "expected": expected, "actual": None})
                continue
            actual = compute_directory_digest(target)
            ok = actual == expected
            if not ok:
                all_ok = False
            results.append(
                {
                    "pluginId": pid,
                    "version": item.get("version"),
                    "status": "ok" if ok else "tampered",
                    "expected": expected,
                    "actual": actual,
                }
            )
        return {"all_valid": all_ok, "total": len(results), "results": results}
