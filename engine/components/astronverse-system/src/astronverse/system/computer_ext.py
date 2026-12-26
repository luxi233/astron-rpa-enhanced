"""计算机扩展指令集（ComputerExt）。

提供 8 个原子指令：
1. 设置屏幕缩放（set_screen_scale）
2. 获取本地计算机的IP地址（get_local_ip）
3. 显示桌面（show_desktop）
4. 播放声音（play_sound）
5. 清空回收站（empty_recycle_bin）
6. 获取屏幕分辨率（get_screen_resolution）
7. 设置屏幕分辨率（set_screen_resolution）
8. 获取计算机信息（get_computer_info）
"""

from __future__ import annotations

import ctypes
import getpass
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess
import sys
from typing import Any
import uuid

from astronverse.actionlib.atomic import atomicMg

_VALID_SCALES = (100, 125, 150, 175, 200, 225, 250, 300)


def _get_memory_info() -> dict[str, int]:
    """跨平台获取物理内存总量与可用量（字节），无需第三方依赖。"""
    try:
        import psutil  # type: ignore

        vm = psutil.virtual_memory()
        return {"total_bytes": int(vm.total), "available_bytes": int(vm.available)}
    except Exception:
        pass

    if sys.platform == "win32":
        try:
            class _MEMSTAT(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MEMSTAT()
            stat.dwLength = ctypes.sizeof(_MEMSTAT)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return {"total_bytes": int(stat.ullTotalPhys), "available_bytes": int(stat.ullAvailPhys)}
        except Exception:
            pass
    elif sys.platform == "darwin":
        try:
            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=3).strip()
            total = int(out)
            return {"total_bytes": total, "available_bytes": 0}
        except Exception:
            pass
    else:
        try:
            meminfo = Path("/proc/meminfo").read_text(encoding="utf-8", errors="replace")
            total_m = re.search(r"MemTotal:\s+(\d+)\s+kB", meminfo)
            avail_m = re.search(r"MemAvailable:\s+(\d+)\s+kB", meminfo)
            return {
                "total_bytes": int(total_m.group(1)) * 1024 if total_m else 0,
                "available_bytes": int(avail_m.group(1)) * 1024 if avail_m else 0,
            }
        except Exception:
            pass
    return {"total_bytes": 0, "available_bytes": 0}


class ComputerExt:
    """计算机扩展指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "ComputerExt",
        inputList=[
            atomicMg.param("scale_percent", types="Int"),
            atomicMg.param("display_index", types="Int", required=False),
        ],
        outputList=[atomicMg.param("scale_result", types="Dict")],
    )
    def set_screen_scale(scale_percent: int = 100, display_index: int = 0) -> dict[str, Any]:
        """设置屏幕缩放：设置 Windows 主显示器 DPI 缩放比例（如 100、125、150、200）。"""
        pct = int(scale_percent)
        if pct not in _VALID_SCALES:
            raise ValueError(f"不支持的缩放比例 {pct}%，允许值: {list(_VALID_SCALES)}")
        if sys.platform != "win32":
            raise NotImplementedError("设置屏幕缩放仅支持 Windows 操作系统")

        dpi_val = int(round(96 * pct / 100))
        ps_cmd = (
            f"Set-ItemProperty -Path 'HKCU:\\Control Panel\\Desktop' -Name LogPixels -Value {dpi_val} -Type DWord;"
            "Set-ItemProperty -Path 'HKCU:\\Control Panel\\Desktop' -Name Win8DpiScaling -Value 1 -Type DWord;"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"设置屏幕缩放失败: {proc.stderr.strip()}")
        try:
            # 广播 WM_SETTINGCHANGE 通知系统刷新
            ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 2000, None)
        except Exception:
            pass
        return {"success": True, "scale_percent": pct, "dpi": dpi_val, "display_index": int(display_index)}

    @staticmethod
    @atomicMg.atomic(
        "ComputerExt",
        inputList=[atomicMg.param("include_all", types="Bool", required=False)],
        outputList=[atomicMg.param("ip_info", types="Dict")],
    )
    def get_local_ip(include_all: bool = False) -> dict[str, Any]:
        """获取本地计算机的IP地址：返回主网卡局域网 IPv4 地址及可选全部本机地址列表。"""
        hostname = socket.gethostname()
        primary_ip = ""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("8.8.8.8", 80))
                primary_ip = s.getsockname()[0]
        except Exception:
            try:
                primary_ip = socket.gethostbyname(hostname)
            except Exception:
                primary_ip = "127.0.0.1"

        all_ips: list[str] = []
        if include_all:
            seen: set[str] = set()
            if primary_ip:
                seen.add(primary_ip)
                all_ips.append(primary_ip)
            try:
                for info in socket.getaddrinfo(hostname, None):
                    addr = info[4][0]
                    if addr and addr not in seen:
                        seen.add(addr)
                        all_ips.append(addr)
            except Exception:
                pass

        return {
            "ip": primary_ip,
            "hostname": hostname,
            "all_ips": all_ips if include_all else [primary_ip],
        }

    @staticmethod
    @atomicMg.atomic(
        "ComputerExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def show_desktop() -> dict[str, Any]:
        """显示桌面：最小化所有窗口并切换到系统桌面。"""
        if sys.platform == "win32":
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "(New-Object -ComObject Shell.Application).ToggleDesktop()"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"显示桌面失败: {proc.stderr.strip()}")
            return {"shown": True, "platform": "win32"}

        if sys.platform == "darwin":
            subprocess.run(
                ["osascript", "-e", 'tell application "System Events" to key code 103'],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            return {"shown": True, "platform": "darwin"}

        if shutil.which("wmctrl"):
            subprocess.run(["wmctrl", "-k", "on"], capture_output=True, text=True, timeout=5, check=False)
            return {"shown": True, "platform": sys.platform}
        raise NotImplementedError(f"当前平台 {sys.platform} 缺少显示桌面支持工具")

    @staticmethod
    @atomicMg.atomic(
        "ComputerExt",
        inputList=[
            atomicMg.param("audio_path", types="Str", required=False),
            atomicMg.param("frequency", types="Int", required=False),
            atomicMg.param("duration_ms", types="Int", required=False),
            atomicMg.param("async_play", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("play_result", types="Dict")],
    )
    def play_sound(
        audio_path: str = "",
        frequency: int = 800,
        duration_ms: int = 300,
        async_play: bool = False,
    ) -> dict[str, Any]:
        """播放声音：播放指定本地音频文件（WAV/MP3），或留空时播放系统提示音。"""
        path_str = str(audio_path or "").strip()
        if path_str:
            p = Path(path_str).expanduser().resolve()
            if not p.is_file():
                raise FileNotFoundError(f"音频文件不存在: {p}")

            if sys.platform == "win32":
                if p.suffix.lower() == ".wav":
                    import winsound  # type: ignore

                    flags = winsound.SND_FILENAME | (winsound.SND_ASYNC if async_play else 0)
                    winsound.PlaySound(str(p), flags)
                else:
                    ps = (
                        "Add-Type -AssemblyName presentationCore;"
                        "$p = New-Object System.Windows.Media.MediaPlayer;"
                        f"$p.Open([Uri]::new('{str(p)}')); $p.Play();"
                        + ("" if async_play else " Start-Sleep -Seconds 2;")
                    )
                    if async_play:
                        subprocess.Popen(["powershell", "-NoProfile", "-Command", ps])
                    else:
                        subprocess.run(["powershell", "-NoProfile", "-Command", ps], timeout=30, check=False)
                return {"played": True, "mode": "file", "audio_path": str(p), "async": bool(async_play)}

            if sys.platform == "darwin":
                cmd = ["afplay", str(p)]
            else:
                player = shutil.which("paplay") or shutil.which("aplay") or shutil.which("ffplay")
                if not player:
                    raise RuntimeError("未找到可用的音频播放器（paplay/aplay/ffplay）")
                cmd = [player, "-nodisp", "-autoexit", str(p)] if player.endswith("ffplay") else [player, str(p)]

            if async_play:
                subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, check=False)
            return {"played": True, "mode": "file", "audio_path": str(p), "async": bool(async_play)}

        # 系统提示音模式
        freq = max(37, min(32767, int(frequency or 800)))
        dur = max(10, int(duration_ms or 300))
        if sys.platform == "win32":
            import winsound  # type: ignore

            winsound.Beep(freq, dur)
        elif sys.platform == "darwin" and Path("/System/Library/Sounds/Ping.aiff").is_file():
            subprocess.run(["afplay", "/System/Library/Sounds/Ping.aiff"], timeout=5, check=False)
        else:
            sys.stdout.write("\a")
            sys.stdout.flush()
        return {"played": True, "mode": "beep", "frequency": freq, "duration_ms": dur}

    @staticmethod
    @atomicMg.atomic(
        "ComputerExt",
        inputList=[
            atomicMg.param("no_confirmation", types="Bool", required=False),
            atomicMg.param("no_sound", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("empty_result", types="Dict")],
    )
    def empty_recycle_bin(no_confirmation: bool = True, no_sound: bool = True) -> dict[str, Any]:
        """清空回收站：清空当前操作系统的回收站 / 废纸篓。"""
        if sys.platform == "win32":
            flags = 0x00000002  # SHERB_NOPROGRESSUI
            if no_confirmation:
                flags |= 0x00000001  # SHERB_NOCONFIRMATION
            if no_sound:
                flags |= 0x00000004  # SHERB_NOSOUND
            hr = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, flags)
            # 0 = S_OK, -2147418113 (0x8000FFFF) = 回收站本来就是空的
            return {"emptied": True, "hresult": int(hr), "platform": "win32"}

        trash_dir = Path.home() / (".Trash" if sys.platform == "darwin" else ".local/share/Trash/files")
        removed = 0
        if trash_dir.is_dir():
            for child in list(trash_dir.iterdir()):
                try:
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
                    removed += 1
                except OSError:
                    pass
        return {"emptied": True, "removed_items": removed, "platform": sys.platform}

    @staticmethod
    @atomicMg.atomic(
        "ComputerExt",
        inputList=[],
        outputList=[atomicMg.param("resolution", types="Dict")],
    )
    def get_screen_resolution() -> dict[str, Any]:
        """获取屏幕分辨率：返回主显示器的宽、高与缩放比例。"""
        width, height, scale = 0, 0, 100
        if sys.platform == "win32":
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                try:
                    ctypes.windll.user32.SetProcessDPIAware()
                except Exception:
                    pass
            user32 = ctypes.windll.user32
            width = int(user32.GetSystemMetrics(0))
            height = int(user32.GetSystemMetrics(1))
            try:
                hdc = user32.GetDC(0)
                dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)
                user32.ReleaseDC(0, hdc)
                if dpi:
                    scale = int(round(dpi / 96.0 * 100))
            except Exception:
                pass
        elif sys.platform == "darwin":
            try:
                out = subprocess.check_output(["system_profiler", "SPDisplaysDataType"], text=True, timeout=5)
                m = re.search(r"Resolution:\s*(\d+)\s*x\s*(\d+)", out)
                if m:
                    width, height = int(m.group(1)), int(m.group(2))
            except Exception:
                pass
        else:
            if shutil.which("xrandr"):
                try:
                    out = subprocess.check_output(["xrandr", "--current"], text=True, timeout=5)
                    m = re.search(r"current\s+(\d+)\s*x\s*(\d+)", out)
                    if m:
                        width, height = int(m.group(1)), int(m.group(2))
                except Exception:
                    pass

        return {"width": width, "height": height, "scale_percent": scale, "platform": sys.platform}

    @staticmethod
    @atomicMg.atomic(
        "ComputerExt",
        inputList=[
            atomicMg.param("width", types="Int"),
            atomicMg.param("height", types="Int"),
            atomicMg.param("refresh_rate", types="Int", required=False),
        ],
        outputList=[atomicMg.param("resolution_result", types="Dict")],
    )
    def set_screen_resolution(width: int, height: int, refresh_rate: int = 0) -> dict[str, Any]:
        """设置屏幕分辨率：修改 Windows 主显示器分辨率（宽 × 高，可选刷新率）。"""
        w = int(width)
        h = int(height)
        if w < 640 or h < 480:
            raise ValueError(f"无效的分辨率参数: {w}x{h}（最小 640x480）")
        if sys.platform != "win32":
            raise NotImplementedError("设置屏幕分辨率仅支持 Windows 操作系统")

        class _DEVMODEW(ctypes.Structure):
            _fields_ = [
                ("dmDeviceName", ctypes.c_wchar * 32),
                ("dmSpecVersion", ctypes.c_ushort),
                ("dmDriverVersion", ctypes.c_ushort),
                ("dmSize", ctypes.c_ushort),
                ("dmDriverExtra", ctypes.c_ushort),
                ("dmFields", ctypes.c_ulong),
                ("dmPositionX", ctypes.c_long),
                ("dmPositionY", ctypes.c_long),
                ("dmDisplayOrientation", ctypes.c_ulong),
                ("dmDisplayFixedOutput", ctypes.c_ulong),
                ("dmColor", ctypes.c_short),
                ("dmDuplex", ctypes.c_short),
                ("dmYResolution", ctypes.c_short),
                ("dmTTOption", ctypes.c_short),
                ("dmCollate", ctypes.c_short),
                ("dmFormName", ctypes.c_wchar * 32),
                ("dmLogPixels", ctypes.c_ushort),
                ("dmBitsPerPel", ctypes.c_ulong),
                ("dmPelsWidth", ctypes.c_ulong),
                ("dmPelsHeight", ctypes.c_ulong),
                ("dmDisplayFlags", ctypes.c_ulong),
                ("dmDisplayFrequency", ctypes.c_ulong),
                ("dmICMMethod", ctypes.c_ulong),
                ("dmICMIntent", ctypes.c_ulong),
                ("dmMediaType", ctypes.c_ulong),
                ("dmDitherType", ctypes.c_ulong),
                ("dmReserved1", ctypes.c_ulong),
                ("dmReserved2", ctypes.c_ulong),
                ("dmPanningWidth", ctypes.c_ulong),
                ("dmPanningHeight", ctypes.c_ulong),
            ]

        dm = _DEVMODEW()
        dm.dmSize = ctypes.sizeof(_DEVMODEW)
        dm.dmPelsWidth = w
        dm.dmPelsHeight = h
        dm.dmFields = 0x00080000 | 0x00100000  # DM_PELSWIDTH | DM_PELSHEIGHT
        hz = int(refresh_rate or 0)
        if hz > 0:
            dm.dmDisplayFrequency = hz
            dm.dmFields |= 0x00400000  # DM_DISPLAYFREQUENCY

        res = ctypes.windll.user32.ChangeDisplaySettingsW(ctypes.byref(dm), 0x00000001)
        if res != 0:
            raise RuntimeError(f"设置屏幕分辨率失败，Windows 返回码: {res}")
        return {"success": True, "width": w, "height": h, "refresh_rate": hz}

    @staticmethod
    @atomicMg.atomic(
        "ComputerExt",
        inputList=[],
        outputList=[atomicMg.param("computer_info", types="Dict")],
    )
    def get_computer_info() -> dict[str, Any]:
        """获取计算机信息：返回主机名、用户名、操作系统、CPU、内存、磁盘、MAC 与本机 IP。"""
        mem = _get_memory_info()
        ip_info = ComputerExt.get_local_ip(include_all=False)
        mac_int = uuid.getnode()
        mac_addr = ":".join(f"{(mac_int >> shift) & 0xFF:02x}" for shift in range(40, -1, -8))

        try:
            disk = shutil.disk_usage(Path.home())
            disk_total_gb = round(disk.total / (1024**3), 2)
            disk_free_gb = round(disk.free / (1024**3), 2)
        except Exception:
            disk_total_gb, disk_free_gb = 0.0, 0.0

        return {
            "hostname": socket.gethostname(),
            "username": getpass.getuser(),
            "os": platform.system(),
            "os_release": platform.release(),
            "os_version": platform.version(),
            "architecture": platform.machine(),
            "processor": platform.processor(),
            "cpu_count": os.cpu_count() or 0,
            "memory_total_gb": round(mem["total_bytes"] / (1024**3), 2) if mem["total_bytes"] else 0.0,
            "memory_available_gb": round(mem["available_bytes"] / (1024**3), 2) if mem["available_bytes"] else 0.0,
            "disk_total_gb": disk_total_gb,
            "disk_free_gb": disk_free_gb,
            "local_ip": ip_info["ip"],
            "mac_address": mac_addr,
            "python_version": platform.python_version(),
        }
