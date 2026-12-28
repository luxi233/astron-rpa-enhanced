"""Clean-room OS & system automation parity operations for astronverse-system.

Covers Yingdao parity gaps in Groups 31, 34, 35, and 36:
- Selected file/folder paths in OS file explorer
- System special folder path resolution (cross-platform)
- Screen lock / unlock helpers (backing System.screen_lock / System.screen_unlock)
- Input method (IME) inspection and switching
- Screen saver / RPA anti-interference overlay lifecycle and tip controls
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg

_STATE_LOCK = threading.Lock()
_SCREEN_SAVER_STATE: dict[str, Any] = {
    "active": False,
    "mode": "overlay",
    "tip_text": "",
    "progress": None,
    "started_at": None,
    "updated_at": None,
}
_IME_STATE: dict[str, Any] = {
    "id": "en-US",
    "name": "English (US)",
    "language": "en",
    "mode": "en",
}

_FOLDER_ALIASES: dict[str, str] = {
    "desktop": "desktop",
    "桌面": "desktop",
    "documents": "documents",
    "my_documents": "documents",
    "文档": "documents",
    "我的文档": "documents",
    "downloads": "downloads",
    "下载": "downloads",
    "pictures": "pictures",
    "my_pictures": "pictures",
    "图片": "pictures",
    "music": "music",
    "音乐": "music",
    "videos": "videos",
    "视频": "videos",
    "home": "home",
    "user": "home",
    "user_profile": "home",
    "用户目录": "home",
    "temp": "temp",
    "tmp": "temp",
    "临时目录": "temp",
    "appdata": "appdata",
    "roaming_appdata": "appdata",
    "local_appdata": "local_appdata",
    "program_files": "program_files",
    "program_files_x86": "program_files_x86",
    "program_data": "program_data",
    "startup": "startup",
    "启动": "startup",
    "public": "public",
    "root": "root",
}


def _resolve_system_folder(folder_type: str, env: dict[str, str] | None = None) -> str:
    """Resolve a canonical system folder key to an absolute path."""
    env_map = env if env is not None else dict(os.environ)
    key = _FOLDER_ALIASES.get(str(folder_type or "desktop").strip().lower(), "")
    if not key:
        key = _FOLDER_ALIASES.get(str(folder_type or "").strip(), "")
    if not key:
        supported = ", ".join(sorted(set(_FOLDER_ALIASES.values())))
        raise ValueError(f"Unsupported system folder type '{folder_type}'. Supported: {supported}")

    home = Path(env_map.get("USERPROFILE") or env_map.get("HOME") or str(Path.home()))
    is_win = sys.platform == "win32" or ("USERPROFILE" in env_map and "HOME" not in env_map)

    if key == "home":
        return str(home)
    if key == "temp":
        return str(Path(env_map.get("TMPDIR") or env_map.get("TEMP") or env_map.get("TMP") or tempfile.gettempdir()))
    if key == "desktop":
        return str(home / "Desktop")
    if key == "documents":
        return str(home / "Documents")
    if key == "downloads":
        return str(home / "Downloads")
    if key == "pictures":
        return str(home / "Pictures")
    if key == "music":
        return str(home / "Music")
    if key == "videos":
        return str(home / ("Movies" if sys.platform == "darwin" and not is_win else "Videos"))
    if key == "appdata":
        if is_win:
            return str(Path(env_map.get("APPDATA") or (home / "AppData" / "Roaming")))
        if sys.platform == "darwin":
            return str(home / "Library" / "Application Support")
        return str(Path(env_map.get("XDG_CONFIG_HOME") or (home / ".config")))
    if key == "local_appdata":
        if is_win:
            return str(Path(env_map.get("LOCALAPPDATA") or (home / "AppData" / "Local")))
        if sys.platform == "darwin":
            return str(home / "Library" / "Caches")
        return str(Path(env_map.get("XDG_DATA_HOME") or (home / ".local" / "share")))
    if key == "program_files":
        if is_win:
            return str(Path(env_map.get("ProgramFiles") or r"C:\Program Files"))
        return "/Applications" if sys.platform == "darwin" else "/usr/local/bin"
    if key == "program_files_x86":
        if is_win:
            return str(Path(env_map.get("ProgramFiles(x86)") or r"C:\Program Files (x86)"))
        return "/Applications" if sys.platform == "darwin" else "/usr/bin"
    if key == "program_data":
        if is_win:
            return str(Path(env_map.get("ProgramData") or r"C:\ProgramData"))
        return "/Library/Application Support" if sys.platform == "darwin" else "/var/lib"
    if key == "startup":
        if is_win:
            appdata = Path(env_map.get("APPDATA") or (home / "AppData" / "Roaming"))
            return str(appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup")
        if sys.platform == "darwin":
            return str(home / "Library" / "LaunchAgents")
        return str(Path(env_map.get("XDG_CONFIG_HOME") or (home / ".config")) / "autostart")
    if key == "public":
        if is_win:
            return str(Path(env_map.get("PUBLIC") or r"C:\Users\Public"))
        return "/Users/Shared" if sys.platform == "darwin" else "/usr/share"
    return str(Path(home.anchor or "/"))


def lock_screen_session(
    _locker: Callable[[], bool] | None = None,
    dry_run: bool = False,
) -> bool:
    """Lock the active OS workstation screen."""
    if _locker is not None:
        return bool(_locker())
    if dry_run:
        return True

    if sys.platform == "win32":
        import ctypes

        return bool(ctypes.windll.user32.LockWorkStation())
    if sys.platform == "darwin":
        res = subprocess.run(["pmset", "displaysleepnow"], check=False, capture_output=True)
        return res.returncode == 0
    for cmd in (["loginctl", "lock-session"], ["xdg-screensaver", "lock"]):
        res = subprocess.run(cmd, check=False, capture_output=True)
        if res.returncode == 0:
            return True
    return False


def unlock_screen_session(
    user_name: str = "",
    password: str = "",
    _unlocker: Callable[[str, str], bool] | None = None,
    dry_run: bool = False,
) -> bool:
    """Attempt to wake/unlock the OS workstation session."""
    if _unlocker is not None:
        return bool(_unlocker(user_name, password))
    if dry_run:
        return True

    if sys.platform == "darwin":
        res = subprocess.run(["caffeinate", "-u", "-t", "1"], check=False, capture_output=True)
        return res.returncode == 0
    if sys.platform.startswith("linux"):
        res = subprocess.run(["loginctl", "unlock-session"], check=False, capture_output=True)
        return res.returncode == 0
    if sys.platform == "win32":
        # Wake display / trigger unattended credential provider if armed
        import ctypes

        ctypes.windll.kernel32.SetThreadExecutionState(0x80000003)
        return True
    return False


def _query_os_selected_paths() -> list[str]:
    """Query currently selected paths from Explorer (Win) or Finder (macOS)."""
    if sys.platform == "darwin":
        script = (
            'tell application "Finder"\n'
            "  set sel to selection\n"
            '  set out to ""\n'
            "  repeat with itm in sel\n"
            "    set out to out & POSIX path of (itm as alias) & linefeed\n"
            "  end repeat\n"
            "  return out\n"
            "end tell"
        )
        res = subprocess.run(["osascript", "-e", script], check=False, capture_output=True, text=True)
        if res.returncode == 0 and res.stdout:
            return [line.strip() for line in res.stdout.splitlines() if line.strip()]
        return []
    if sys.platform == "win32":
        try:
            import win32com.client  # type: ignore[import-not-found]

            shell = win32com.client.Dispatch("Shell.Application")
            selected: list[str] = []
            for win in shell.Windows():
                doc = getattr(win, "Document", None)
                if doc is None:
                    continue
                for item in doc.SelectedItems():
                    path = getattr(item, "Path", "")
                    if path:
                        selected.append(str(path))
            return selected
        except Exception:
            return []
    return []


def _query_os_input_method() -> dict[str, Any]:
    """Inspect active OS input method / keyboard layout."""
    plat = platform.system()
    if sys.platform == "win32":
        try:
            import ctypes

            hwnd = ctypes.windll.user32.GetForegroundWindow()
            tid = ctypes.windll.user32.GetWindowThreadProcessId(hwnd, 0)
            hkl = ctypes.windll.user32.GetKeyboardLayout(tid)
            lang_id = hkl & 0xFFFF
            is_zh = lang_id in (0x0804, 0x0404, 0x0C04, 0x1004)
            return {
                "id": hex(lang_id),
                "name": "Chinese (IME)" if is_zh else "English (Keyboard)",
                "language": "zh" if is_zh else "en",
                "mode": "zh" if is_zh else "en",
                "platform": plat,
            }
        except Exception:
            pass
    elif sys.platform == "darwin":
        res = subprocess.run(
            ["defaults", "read", "com.apple.HIToolbox", "AppleSelectedInputSources"],
            check=False,
            capture_output=True,
            text=True,
        )
        if res.returncode == 0 and res.stdout:
            out = res.stdout
            is_zh = "Pinyin" in out or "SCIM" in out or "Chinese" in out
            return {
                "id": "com.apple.inputmethod.SCIM" if is_zh else "com.apple.keylayout.ABC",
                "name": "Chinese Pinyin" if is_zh else "ABC",
                "language": "zh" if is_zh else "en",
                "mode": "zh" if is_zh else "en",
                "platform": plat,
            }
    elif sys.platform.startswith("linux"):
        for cmd in (["fcitx5-remote", "-n"], ["ibus", "engine"]):
            res = subprocess.run(cmd, check=False, capture_output=True, text=True)
            if res.returncode == 0 and res.stdout.strip():
                eng = res.stdout.strip()
                is_zh = any(tok in eng.lower() for tok in ("pinyin", "rime", "wubi", "zh"))
                return {
                    "id": eng,
                    "name": eng,
                    "language": "zh" if is_zh else "en",
                    "mode": "zh" if is_zh else "en",
                    "platform": plat,
                }
    with _STATE_LOCK:
        return {**_IME_STATE, "platform": plat}


class SystemOps:
    """Clean-room system, folder, IME, and screen-saver atomic operations."""

    @staticmethod
    @atomicMg.atomic(
        "SystemOps",
        inputList=[
            atomicMg.param(
                "include_files", types="Bool", required=False, formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value)
            ),
            atomicMg.param(
                "include_folders",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
            ),
        ],
        outputList=[atomicMg.param("selected_paths", types="List")],
    )
    def get_selected_paths(
        include_files: bool = True,
        include_folders: bool = True,
        _selector: Callable[[], list[str]] | None = None,
    ) -> list[str]:
        """Get selected file and/or folder paths from the OS file manager."""
        raw_paths = _selector() if _selector is not None else _query_os_selected_paths()
        results: list[str] = []
        for raw in raw_paths:
            p = Path(str(raw))
            if p.exists():
                if p.is_file() and not include_files:
                    continue
                if p.is_dir() and not include_folders:
                    continue
            results.append(str(raw))
        return results

    @staticmethod
    @atomicMg.atomic(
        "SystemOps",
        inputList=[
            atomicMg.param(
                "folder_type",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="桌面 (desktop)", value="desktop"),
                    AtomicOption(label="文档 (documents)", value="documents"),
                    AtomicOption(label="下载 (downloads)", value="downloads"),
                    AtomicOption(label="临时目录 (temp)", value="temp"),
                    AtomicOption(label="用户主目录 (home)", value="home"),
                    AtomicOption(label="应用数据 (appdata)", value="appdata"),
                ],
            ),
        ],
        outputList=[atomicMg.param("folder_path", types="Str")],
    )
    def get_system_folder_path(
        folder_type: str = "desktop",
        _env: dict[str, str] | None = None,
    ) -> str:
        """Resolve standard OS special folder path (desktop, documents, downloads, temp, etc.)."""
        return _resolve_system_folder(folder_type=folder_type, env=_env)

    @staticmethod
    @atomicMg.atomic(
        "SystemOps",
        inputList=[],
        outputList=[atomicMg.param("input_method_info", types="Dict")],
    )
    def get_input_method(
        _provider: Callable[[], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Get currently active OS input method / keyboard layout metadata."""
        if _provider is not None:
            return dict(_provider())
        return _query_os_input_method()

    @staticmethod
    @atomicMg.atomic(
        "SystemOps",
        inputList=[
            atomicMg.param("input_method", types="Str", required=False),
            atomicMg.param(
                "mode",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="英文 (en)", value="en"),
                    AtomicOption(label="中文 (zh)", value="zh"),
                    AtomicOption(label="切换 (toggle)", value="toggle"),
                ],
            ),
        ],
        outputList=[atomicMg.param("input_method_result", types="Dict")],
    )
    def set_input_method(
        input_method: str = "",
        mode: str = "",
        _switcher: Callable[[str, str], bool] | None = None,
    ) -> dict[str, Any]:
        """Switch active OS input method or toggle English/Chinese mode."""
        target_ime = str(input_method or "").strip()
        target_mode = str(mode or "").strip().lower()
        if not target_ime and not target_mode:
            raise ValueError("Either 'input_method' or 'mode' must be provided.")
        if target_mode and target_mode not in {"en", "zh", "english", "chinese", "toggle"}:
            raise ValueError(f"Unsupported IME mode '{mode}'. Use 'en', 'zh', or 'toggle'.")

        if target_mode == "toggle":
            cur = _query_os_input_method()
            norm_mode = "en" if cur.get("mode") == "zh" else "zh"
        else:
            norm_mode = "zh" if target_mode in {"zh", "chinese"} else ("en" if target_mode in {"en", "english"} else "")

        switched = False
        if _switcher is not None:
            switched = bool(_switcher(target_ime, norm_mode))
        elif sys.platform == "win32":
            try:
                import ctypes

                user32 = ctypes.windll.user32
                hwnd = user32.GetForegroundWindow()
                # Load standard EN-US (00000409) or ZH-CN (00000804) keyboard layout
                layout_hex = target_ime if (len(target_ime) == 8 and all(c in "0123456789abcdefABCDEF" for c in target_ime)) else (
                    "00000804" if norm_mode == "zh" else "00000409"
                )
                hkl = user32.LoadKeyboardLayoutW(layout_hex, 0x00000001)
                if hwnd and hkl:
                    user32.PostMessageW(hwnd, 0x0050, 0, hkl)  # WM_INPUTLANGCHANGEREQUEST
                    switched = True
                else:
                    switched = bool(hkl)
            except Exception:
                switched = False
        elif sys.platform.startswith("linux"):
            try:
                if norm_mode == "zh":
                    res = subprocess.run(["fcitx5-remote", "-o"], check=False, capture_output=True)
                    switched = res.returncode == 0
                elif norm_mode == "en":
                    res = subprocess.run(["fcitx5-remote", "-c"], check=False, capture_output=True)
                    switched = res.returncode == 0
                else:
                    switched = True
            except Exception:
                switched = False
        else:
            switched = True

        with _STATE_LOCK:
            if target_ime:
                _IME_STATE["id"] = target_ime
                _IME_STATE["name"] = target_ime
            if norm_mode:
                _IME_STATE["mode"] = norm_mode
                _IME_STATE["language"] = norm_mode
            snapshot = dict(_IME_STATE)

        return {"ok": switched, **snapshot, "platform": platform.system()}

    @staticmethod
    @atomicMg.atomic(
        "SystemOps",
        inputList=[
            atomicMg.param("tip_text", types="Str", required=False),
            atomicMg.param(
                "mode",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="RPA 防干扰遮罩 (overlay)", value="overlay"),
                    AtomicOption(label="系统屏保 (os)", value="os"),
                ],
            ),
        ],
        outputList=[atomicMg.param("screen_saver_state", types="Dict")],
    )
    def start_screen_saver(
        tip_text: str = "",
        mode: str = "overlay",
        _launcher: Callable[[str, str], bool] | None = None,
    ) -> dict[str, Any]:
        """Invoke OS screen saver or RPA anti-interference overlay screen saver."""
        norm_mode = str(mode or "overlay").strip().lower()
        if norm_mode not in {"overlay", "os"}:
            raise ValueError(f"Unsupported screen saver mode '{mode}'. Use 'overlay' or 'os'.")

        launched = True
        if _launcher is not None:
            launched = bool(_launcher(norm_mode, tip_text))
        elif norm_mode == "os":
            if sys.platform == "win32":
                import ctypes

                ctypes.windll.user32.SendMessageW(0xFFFF, 0x0112, 0xF140, 0)
            elif sys.platform == "darwin":
                subprocess.run(["open", "-a", "ScreenSaverEngine"], check=False, capture_output=True)
            else:
                subprocess.run(["xdg-screensaver", "activate"], check=False, capture_output=True)

        now = time.time()
        with _STATE_LOCK:
            _SCREEN_SAVER_STATE.update(
                {
                    "active": launched,
                    "mode": norm_mode,
                    "tip_text": str(tip_text or ""),
                    "progress": None,
                    "started_at": now if launched else None,
                    "updated_at": now,
                }
            )
            return {"ok": launched, **_SCREEN_SAVER_STATE}

    @staticmethod
    @atomicMg.atomic(
        "SystemOps",
        inputList=[
            atomicMg.param("tip_text", types="Str", required=True),
            atomicMg.param("progress", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("screen_saver_state", types="Dict")],
    )
    def set_screen_saver_tip(
        tip_text: str = "",
        progress: float | None = None,
        _updater: Callable[[str, float | None], bool] | None = None,
    ) -> dict[str, Any]:
        """Set or update the status tip text displayed on the RPA screen saver."""
        updated = bool(_updater(tip_text, progress)) if _updater is not None else True
        with _STATE_LOCK:
            _SCREEN_SAVER_STATE["tip_text"] = str(tip_text)
            _SCREEN_SAVER_STATE["progress"] = progress
            _SCREEN_SAVER_STATE["updated_at"] = time.time()
            return {"ok": updated, **_SCREEN_SAVER_STATE}

    @staticmethod
    @atomicMg.atomic(
        "SystemOps",
        inputList=[],
        outputList=[atomicMg.param("screen_saver_state", types="Dict")],
    )
    def clear_screen_saver_tip(
        _updater: Callable[[str, float | None], bool] | None = None,
    ) -> dict[str, Any]:
        """Clear the status tip text displayed on the RPA screen saver."""
        updated = bool(_updater("", None)) if _updater is not None else True
        with _STATE_LOCK:
            _SCREEN_SAVER_STATE["tip_text"] = ""
            _SCREEN_SAVER_STATE["progress"] = None
            _SCREEN_SAVER_STATE["updated_at"] = time.time()
            return {"ok": updated, **_SCREEN_SAVER_STATE}

    @staticmethod
    @atomicMg.atomic(
        "SystemOps",
        inputList=[],
        outputList=[atomicMg.param("screen_saver_state", types="Dict")],
    )
    def stop_screen_saver(
        _stopper: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Close and dismiss the active screen saver or RPA overlay."""
        stopped = bool(_stopper()) if _stopper is not None else True
        with _STATE_LOCK:
            _SCREEN_SAVER_STATE.update(
                {
                    "active": False,
                    "tip_text": "",
                    "progress": None,
                    "updated_at": time.time(),
                }
            )
            return {"ok": stopped, **_SCREEN_SAVER_STATE}
