import locale
import os
import platform
import shlex
import subprocess
import sys
import time
import warnings

import psutil
from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel
from astronverse.actionlib.atomic import atomicMg
from astronverse.actionlib.logger import logger
from astronverse.software.core import ISoftwareCore
from astronverse.software.error import *
from astronverse.software.error import (
    BaseException as SoftwareBaseException,
)

if sys.platform == "win32":
    from astronverse.software.core_win import SoftwareCore
elif platform.system() == "Linux":
    from astronverse.software.core_unix import SoftwareCore
else:
    raise NotImplementedError(f"Your platform ({platform.system()}) is not supported by (software).")

SoftwareCore: ISoftwareCore = SoftwareCore()
system_encoding = locale.getpreferredencoding()


class Software:
    @staticmethod
    @atomicMg.atomic(
        "Software",
        inputList=[
            atomicMg.param(
                "app_absolute_path",
                formType=AtomicFormTypeMeta(
                    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"filters": []},
                ),
            ),
            atomicMg.param("app_arguments", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("software_open", types="Str")],
    )
    def open(app_absolute_path: str = "", app_arguments: str = "") -> str:
        """
        打开软件（Windows 下按非 POSIX 规则拆分参数，避免吞掉路径反斜杠）
        """
        if not os.path.exists(app_absolute_path):
            raise SoftwareBaseException(
                INVALID_APP_PATH_ERROR_CODE.format(app_absolute_path),
                "填写的应用程序路径有误，请输入正确的路径！",
            )

        warnings.filterwarnings("ignore", category=ResourceWarning)
        args = shlex.split(app_arguments, posix=(sys.platform != "win32")) if app_arguments else []
        process = subprocess.Popen(
            [app_absolute_path] + args,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
        deadline = time.monotonic() + 3.0
        while not process.pid and time.monotonic() < deadline:
            time.sleep(0.1)
        return app_absolute_path

    @staticmethod
    @atomicMg.atomic(
        "Software",
        inputList=[
            atomicMg.param(
                "app_absolute_path",
                formType=AtomicFormTypeMeta(
                    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"filters": []},
                ),
            )
        ],
    )
    def close(app_absolute_path: str):
        """关闭软件"""
        if not os.path.exists(app_absolute_path):
            raise SoftwareBaseException(
                INVALID_APP_PATH_ERROR_CODE.format(app_absolute_path),
                "填写的应用程序路径有误，请输入正确的路径！",
            )

        exe_name = os.path.split(app_absolute_path)[1]
        try:
            if sys.platform == "win32":
                target_exe = "Thunder.exe" if exe_name.lower() == "thunderstart.exe" else exe_name
                subprocess.run(
                    ["taskkill", "/F", "/IM", target_exe],
                    check=False,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=15,
                )
            else:
                subprocess.run(
                    ["pkill", exe_name],
                    check=False,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=15,
                )
        except (subprocess.SubprocessError, OSError) as error:
            logger.error(f"error: Software close {error}")
            return

    @staticmethod
    def exists(app_name: str = "", parent_name: str = "") -> bool:
        """exists 软件是否存在"""
        return Software.pid(app_name, parent_name) >= 0

    @staticmethod
    def pid(app_name: str = "", parent_name: str = "") -> int:
        """pid 获取正在执行的软件 pid（Windows 下进程名大小写不敏感匹配）"""
        case_insensitive = sys.platform == "win32"
        target_app = app_name.lower() if case_insensitive else app_name
        target_parent = parent_name.lower() if case_insensitive else parent_name

        for process in psutil.process_iter():
            try:
                pname = process.name()
                if (pname.lower() if case_insensitive else pname) != target_app:
                    continue

                if not parent_name:
                    return process.pid

                for parent in process.parents():
                    par_name = parent.name()
                    if (par_name.lower() if case_insensitive else par_name) == target_parent:
                        return process.pid
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass
        return -1

    @staticmethod
    def get_app_path(app_name: str = "") -> str:
        """获取软件地址"""
        return SoftwareCore.get_app_path(app_name)

    @staticmethod
    @atomicMg.atomic("Software", outputList=[atomicMg.param("exec_cmd", types="Dict")])
    def cmd(cmd: str, timeout: int = 300) -> dict:
        timeout = timeout or 300
        with subprocess.Popen(
            cmd,
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding=system_encoding,
            errors="replace",
        ) as process:
            try:
                stdout, stderr = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                stdout, stderr = process.communicate()
                return {
                    "status": -1,
                    "stdout": stdout,
                    "stderr": (stderr or "") + f"\n命令执行超时（>{timeout}s）",
                }
            return {
                "status": process.returncode,
                "stdout": stdout,
                "stderr": stderr,
            }
