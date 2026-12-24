"""
封装对执行过程中的用户级别日志输出。提供一个原子能力 `Report.print`，
根据 `ReportLevelType` 分发到 info / warning / error 通道。
"""

import csv
import json
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any  # PEP 585: use built-in generics for dict

from astronverse.actionlib import (
    AtomicFormType,
    AtomicFormTypeMeta,
    AtomicLevel,
    AtomicOption,
    ReportType,
    ReportUser,
)
from astronverse.actionlib.atomic import atomicMg
from astronverse.actionlib.report import report
from astronverse.report import ReportLevelType

__all__ = ["Report"]

_LOG_BUFFER: list[dict[str, Any]] = []


class Report:  # pylint: disable=too-few-public-methods
    """Report 原子能力容器。

    提供日志打印 (`print`) 与日志导出 (`export_logs`) 能力。
    """

    @staticmethod
    def record_log_entry(level: str, message: str, process_id: Any = "", line: Any = 0) -> dict[str, Any]:
        """Append a structured log record to the in-process report buffer."""
        entry = {
            "timestamp": datetime.now(tz=timezone.utc).isoformat(),
            "level": str(level).upper(),
            "process_id": str(process_id or ""),
            "line": int(line) if isinstance(line, int) else 0,
            "message": str(message),
        }
        _LOG_BUFFER.append(entry)
        return entry

    @staticmethod
    def clear_log_buffer() -> None:
        """Clear the in-process report log buffer."""
        _LOG_BUFFER.clear()

    @staticmethod
    @atomicMg.atomic(
        "Report",
        inputList=[
            atomicMg.param(
                key="report_type",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
            ),
        ],
    )
    def print(  # pylint: disable=redefined-builtin
        report_type: ReportLevelType = ReportLevelType.INFO,
        msg: Any = "",
        **kwargs: Any,
    ) -> None:
        """输出一条日志。

        参数:
            report_type: 日志级别，缺省为 INFO。
            msg: 任意可转换为字符串的消息对象。
            **kwargs: 执行框架注入的上下文字段，如 `__line__`, `__process_name__` 等。
        """
        msg = str(msg)
        info = kwargs.get("__info__", [0, ""])
        line = info[0] if len(info) > 0 else 0
        process_id = info[1] if len(info) > 1 else ""

        level_name = report_type.value if isinstance(report_type, ReportLevelType) else str(report_type)
        Report.record_log_entry(level=level_name, message=msg, process_id=process_id, line=line)

        user_obj = ReportUser(
            log_type=ReportType.User,
            process_id=process_id,
            line=line,
            msg_str=msg,
        )
        dispatcher: dict[ReportLevelType, Callable[[ReportUser], Any]] = {
            ReportLevelType.INFO: report.info,
            ReportLevelType.WARNING: report.warning,
            ReportLevelType.ERROR: report.error,
        }
        dispatch = dispatcher.get(report_type, report.info)
        dispatch(user_obj)
        # no explicit return needed (implicit None)

    @staticmethod
    @atomicMg.atomic(
        "Report",
        inputList=[
            atomicMg.param(
                "output_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"filters": [".txt", ".csv", ".json"], "file_type": "file", "defaultPath": "rpa_logs.txt"},
                ),
                required=True,
            ),
            atomicMg.param(
                "export_format",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="文本 (.txt)", value="txt"),
                    AtomicOption(label="表格 (.csv)", value="csv"),
                    AtomicOption(label="JSON (.json)", value="json"),
                ],
                required=False,
            ),
            atomicMg.param(
                "level_filter",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="全部级别", value=""),
                    AtomicOption(label="仅信息 (INFO)", value="INFO"),
                    AtomicOption(label="仅警告 (WARNING)", value="WARNING"),
                    AtomicOption(label="仅错误 (ERROR)", value="ERROR"),
                    AtomicOption(label="警告与错误", value="WARNING,ERROR"),
                ],
                required=False,
            ),
            atomicMg.param(
                "records",
                types="List",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param(
                "export_result",
                types="Dict",
                formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value),
            )
        ],
    )
    def export_logs(
        output_path: str,
        export_format: str = "txt",
        level_filter: str = "",
        records: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Export buffered or supplied RPA execution logs to txt, csv, or json."""
        source = list(records) if records is not None else list(_LOG_BUFFER)
        if level_filter:
            allowed = {lv.strip().upper() for lv in level_filter.split(",") if lv.strip()}
            source = [r for r in source if str(r.get("level", "")).upper() in allowed]

        target = Path(output_path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        fmt = str(export_format or "txt").strip().lower()

        if fmt == "json":
            target.write_text(json.dumps(source, ensure_ascii=False, indent=2), encoding="utf-8")
        elif fmt == "csv":
            fieldnames = ["timestamp", "level", "process_id", "line", "message"]
            with target.open("w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=fieldnames)
                writer.writeheader()
                for row in source:
                    writer.writerow({k: row.get(k, "") for k in fieldnames})
        elif fmt == "txt":
            lines = [
                f"[{row.get('timestamp', '')}] [{row.get('level', 'INFO')}] "
                f"(proc={row.get('process_id', '')}, line={row.get('line', 0)}) {row.get('message', '')}"
                for row in source
            ]
            target.write_text("\n".join(lines), encoding="utf-8")
        else:
            raise ValueError(f"Unsupported export_format '{export_format}'. Expected txt, csv, or json.")

        return {
            "ok": True,
            "path": str(target),
            "format": fmt,
            "count": len(source),
        }
