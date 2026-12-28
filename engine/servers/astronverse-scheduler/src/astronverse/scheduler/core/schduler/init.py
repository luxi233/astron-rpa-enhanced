import ctypes
import os
import subprocess
import sys

from astronverse.scheduler.utils.utils import EmitType, emit_to_front


def _has_vc_runtime_x64() -> bool:
    """Return True if MSVC 2015-2022 x64 runtime (vcruntime140_1.dll) is loadable."""
    if sys.platform != "win32":
        return True
    try:
        ctypes.WinDLL("vcruntime140_1.dll")
        return True
    except OSError:
        return False


def win_env_check(svc):
    if sys.platform != "win32":
        return

    if _has_vc_runtime_x64():
        return

    resource_dir = os.path.dirname(svc.config.conf_file)
    vc_redist_exe = os.path.join(resource_dir, "VC_redist.x64.exe")
    if not os.path.exists(vc_redist_exe):
        return

    emit_to_front(EmitType.ALERT, msg={"msg": "系统运行库缺失，正在自动修复...", "type": "normal"})
    try:
        subprocess.run([vc_redist_exe, "/install", "/quiet", "/norestart"], check=True)
    except Exception:
        pass


def linux_env_check():
    """linux环境检测"""
    if sys.platform == "win32":
        return

    try:
        result = subprocess.run(
            [
                "gsettings",
                "get",
                "org.gnome.desktop.interface",
                "toolkit-accessibility",
            ],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if result.stdout.strip() != "true":
            emit_to_front(EmitType.ALERT, msg={"msg": "首次安装，请手动重启电脑后重启打开", "type": "normal"})

            # 环境写入
            subprocess.run(
                [
                    "gsettings",
                    "set",
                    "org.gnome.desktop.interface",
                    "toolkit-accessibility",
                    "true",
                ],
                check=True,
                encoding="utf-8",
                errors="replace",
            )
            # qt写入
            result = subprocess.run(
                ["grep", "^export QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1", "/etc/profile"],
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if not result.stdout:
                subprocess.run(
                    [
                        "sudo",
                        "sh",
                        "-c",
                        'echo "export QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1" >> /etc/profile',
                    ],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
    except subprocess.CalledProcessError:
        pass
