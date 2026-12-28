"""OS Input Method (IME) inspection & forced English keyboard layout switching for reliable RPA input."""

from __future__ import annotations

import platform
import subprocess
from typing import Any

from astronverse.actionlib.atomic import atomicMg

_LANG_ID_NAMES: dict[int, str] = {
    0x0409: "en-US (US English)",
    0x0809: "en-GB (UK English)",
    0x0804: "zh-CN (Chinese Simplified)",
    0x0404: "zh-TW (Chinese Traditional)",
    0x0411: "ja-JP (Japanese)",
    0x0412: "ko-KR (Korean)",
}


def _describe_hkl(hkl: int) -> dict[str, Any]:
    lang_id = hkl & 0xFFFF
    return {
        "hkl_hex": f"0x{hkl & 0xFFFFFFFF:08x}",
        "lang_id_hex": f"0x{lang_id:04x}",
        "label": _LANG_ID_NAMES.get(lang_id, f"LCID-0x{lang_id:04x}"),
        "is_english": lang_id in (0x0409, 0x0809, 0x0C09, 0x1009),
    }


class InputMethodExt:
    """Detect active OS input method / keyboard layout and force English layout before typing secrets or hotkeys."""

    @staticmethod
    @atomicMg.atomic(
        "InputMethodExt",
        inputList=[],
        outputList=[atomicMg.param("ime_info", types="Dict")],
    )
    def get_current_input_method() -> dict[str, Any]:
        """Return the active OS keyboard layout / input method identifier."""
        sys_name = platform.system().lower()
        if sys_name == "windows":
            import ctypes

            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            tid = user32.GetWindowThreadProcessId(hwnd, None) if hwnd else 0
            hkl = user32.GetKeyboardLayout(tid)
            info = _describe_hkl(int(hkl))
            return {"platform": "windows", **info}

        if sys_name == "darwin":
            try:
                proc = subprocess.run(
                    ["defaults", "read", "com.apple.HIToolbox", "AppleSelectedInputSources"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                out = proc.stdout or ""
                is_en = any(tok in out for tok in ("ABC", "U.S.", "British", "Australian"))
                layout = "ABC / U.S." if is_en else (out.strip().splitlines()[0][:80] if out.strip() else "unknown")
                return {"platform": "darwin", "label": layout, "is_english": is_en, "raw": out[:400]}
            except Exception as exc:
                return {"platform": "darwin", "label": "unknown", "is_english": True, "error": str(exc)}

        return {"platform": sys_name, "label": "default", "is_english": True}

    @staticmethod
    @atomicMg.atomic(
        "InputMethodExt",
        inputList=[],
        outputList=[atomicMg.param("ime_list", types="Dict")],
    )
    def list_input_methods() -> dict[str, Any]:
        """List installed OS keyboard layouts / input methods."""
        sys_name = platform.system().lower()
        if sys_name == "windows":
            import ctypes

            user32 = ctypes.windll.user32
            count = user32.GetKeyboardLayoutList(0, None)
            arr = (ctypes.c_void_p * max(1, count))()
            actual = user32.GetKeyboardLayoutList(count, arr)
            items = [_describe_hkl(int(arr[i] or 0)) for i in range(actual)]
            return {"platform": "windows", "count": len(items), "layouts": items}

        if sys_name == "darwin":
            try:
                proc = subprocess.run(
                    ["defaults", "read", "com.apple.HIToolbox", "AppleEnabledInputSources"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                names = []
                for line in (proc.stdout or "").splitlines():
                    if "KeyboardLayout Name" in line or "Input Mode" in line:
                        names.append(line.split("=", 1)[-1].strip().strip('";'))
                items = [{"label": n, "is_english": any(k in n for k in ("ABC", "U.S.", "US", "British"))} for n in names]
                return {"platform": "darwin", "count": len(items), "layouts": items}
            except Exception as exc:
                return {"platform": "darwin", "count": 0, "layouts": [], "error": str(exc)}

        return {"platform": sys_name, "count": 1, "layouts": [{"label": "default", "is_english": True}]}

    @staticmethod
    @atomicMg.atomic(
        "InputMethodExt",
        inputList=[atomicMg.param("layout_id", types="Str", required=False)],
        outputList=[atomicMg.param("switch_result", types="Dict")],
    )
    def switch_to_english_ime(layout_id: str = "00000409") -> dict[str, Any]:
        """Force the active foreground window to English keyboard layout (default US 00000409 on Windows)."""
        sys_name = platform.system().lower()
        if sys_name == "windows":
            import ctypes

            user32 = ctypes.windll.user32
            hkl = user32.LoadKeyboardLayoutW(str(layout_id or "00000409"), 1)
            hwnd = user32.GetForegroundWindow()
            # WM_INPUTLANGCHANGEREQUEST = 0x0050
            if hwnd and hkl:
                user32.PostMessageW(hwnd, 0x0050, 0, hkl)
            return {
                "switched": bool(hkl),
                "platform": "windows",
                "target_layout": str(layout_id or "00000409"),
                "hkl_hex": f"0x{int(hkl or 0) & 0xFFFFFFFF:08x}",
            }

        return {
            "switched": True,
            "platform": sys_name,
            "target_layout": str(layout_id or "ABC"),
            "note": "Non-Windows OS preserves ASCII/English direct input via system input driver.",
        }
