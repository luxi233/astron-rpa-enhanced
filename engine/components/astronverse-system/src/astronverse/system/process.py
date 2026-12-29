import os
import re
import sys

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, DynamicsItem
from astronverse.actionlib.atomic import atomicMg
from astronverse.system import *
from astronverse.system.error import *

if sys.platform == "win32":
    from astronverse.system.core.process_core import ProcessCoreWin

    ProcessCore = ProcessCoreWin
else:
    from astronverse.system.core.process_core import ProcessCoreLinux

    ProcessCore = ProcessCoreLinux


class Process:
    @staticmethod
    @atomicMg.atomic(
        "System",
        inputList=[
            atomicMg.param(
                "command",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"filters": [], "file_type": "file"},
                ),
                required=True,
            ),
            atomicMg.param("params", types="Str", level=AtomicLevel.ADVANCED.value, required=False),
            atomicMg.param("cmd_type", required=False),
            atomicMg.param(
                "work_dir",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"filters": [], "file_type": "folder"},
                ),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
            atomicMg.param(
                "wait_time",
                types="Int",
                dynamics=[
                    DynamicsItem(
                        key="$this.wait_time.show",
                        expression="return $this.run_type.value == '{}'".format(RunType.COMPLETE.value),
                    )
                ],
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("process_out", types="Any"),
        ],
    )
    def run_command(
        command: str = "",
        cmd_type: CmdType = CmdType.NORMAL,
        run_type: RunType = RunType.CONTINUE,
        params: str = None,
        work_dir: str = "",
        wait_time: int = 60,
    ):
        """
        运行cmd命令或执行.exe文件
        """
        # 仅当 command 本身指向存在的可执行/脚本文件且含空格时才加引号，避免把带参数的完整命令行错误整体包裹
        if os.path.isfile(command) and " " in command and not command.startswith('"'):
            command = f'"{command}"'

        if params:
            command = f"{command} {''.join(params)}"
        try:
            if cmd_type == CmdType.NORMAL:
                process = ProcessCore.run_cmd(command, cwd=work_dir)
            elif cmd_type == CmdType.ADMIN:
                process = ProcessCore.run_cmd_admin(command, cwd=work_dir)
            else:
                raise NotImplementedError()

            if run_type == RunType.CONTINUE:
                return True
            elif run_type == RunType.COMPLETE:
                try:
                    process.wait(wait_time)
                except Exception:
                    try:
                        process.kill()
                        process.wait(timeout=2)
                    except Exception:
                        pass
                    raise
            else:
                raise NotImplementedError()
        except Exception as e:
            raise BaseException(CMD_ERROR_FORMAT.format(command, e), "CMD命令执行失败")
        return True

    @staticmethod
    @atomicMg.atomic(
        "System",
        inputList=[
            atomicMg.param(
                "process_name",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                required=True,
            ),
            atomicMg.param("search_type", required=False),
            atomicMg.param("pid_type", required=False),
        ],
        outputList=[
            atomicMg.param("match_proces_pid", types="Any"),
        ],
    )
    def get_pid(
        process_name: str = "",
        search_type: SearchType = SearchType.EXACT,
        pid_type: PidType = PidType.ALL,
    ):
        """
        获取与输入名称匹配的进程PID,并保存至输出变量
        """
        import psutil

        if not process_name:
            raise BaseException(
                MSG_EMPTY_FORMAT.format(process_name),
                "待匹配名称输入为空，请检查输入信息！",
            )
        match_proces_pid = []
        for proc in ProcessCore.get_pid_list():
            try:
                name = proc.info["name"]
                if (
                    search_type == SearchType.EXACT
                    and process_name == name
                    or search_type == SearchType.FUZZY
                    and process_name in name
                    or search_type == SearchType.REGEX
                    and re.search(process_name, name)
                ):
                    matched = True
                else:
                    matched = False

                if matched:
                    if pid_type == PidType.ONE:
                        return proc.pid
                    elif pid_type == PidType.ALL:
                        match_proces_pid.append(proc.pid)
                    else:
                        raise NotImplementedError()
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue

        return match_proces_pid

    @staticmethod
    @atomicMg.atomic(
        "System",
        inputList=[
            atomicMg.param("termination_type", required=False),
            atomicMg.param(
                "pid",
                types="Any",
                dynamics=[
                    DynamicsItem(
                        key="$this.pid.show",
                        expression="return $this.termination_type.value == '{}'".format(TerminationType.PID.value),
                    )
                ],
                required=True,
            ),
            atomicMg.param(
                "process_name",
                types="Str",
                dynamics=[
                    DynamicsItem(
                        key="$this.process_name.show",
                        expression="return $this.termination_type.value == '{}'".format(TerminationType.NAME.value),
                    )
                ],
                required=True,
            ),
            atomicMg.param(
                "time_out",
                types="Int",
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[atomicMg.param("termination_process", types="Bool")],
    )
    def terminate_process(
        termination_type: TerminationType = TerminationType.PID,
        pid=None,
        process_name: str = "",
        time_out: int = 5,
    ):
        import psutil

        termination_process = False
        if termination_type == TerminationType.PID:
            if isinstance(pid, list):
                for p in pid:
                    ProcessCore.terminate_pid(int(p), wait_time=time_out)
            elif isinstance(pid, (int, str)) and str(pid).strip().isdigit():
                ProcessCore.terminate_pid(int(str(pid).strip()), wait_time=time_out)
            else:
                raise NotImplementedError("输入PID值错误，请检查输入类型")
            termination_process = True
        elif termination_type == TerminationType.NAME:
            target_name = process_name.lower() if sys.platform == "win32" else process_name
            for proc in ProcessCore.get_pid_list():
                try:
                    proc_name = proc.info.get("name") or ""
                    cmp_name = proc_name.lower() if sys.platform == "win32" else proc_name
                    if cmp_name == target_name:
                        ProcessCore.terminate_pid(proc.pid, wait_time=time_out)
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue
            termination_process = True
        return termination_process
