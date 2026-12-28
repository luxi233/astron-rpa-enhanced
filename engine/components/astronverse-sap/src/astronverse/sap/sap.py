"""Clean-room SAP GUI Scripting automation atomics for AstronRPA.

Wraps the official SAP GUI Scripting COM object model (``SAPGUI`` /
``GetScriptingEngine``) on Windows while accepting an injectable session object
for cross-platform and offline unit testing.

Atomics:
1. ``select_tree_node`` (选中树节点(sap))
2. ``click_toolbar_button`` (点击工具栏按钮(sap))
3. ``get_table_cell`` (获取单元格(sap))
4. ``get_table_row_count`` (获取表格总行数(sap))
5. ``get_table_column_count`` (获取表格总列数(sap))
6. ``wait_ready`` (等待加载完成(sap))
7. ``start_transaction`` (启动事务(sap))
8. ``get_status_bar_info`` (获取状态栏信息(sap))
9. ``select_menu_item`` (选中菜单项(sap))
10. ``select_calendar_date`` (选中日期(SAP))
11. ``read_table_content`` (读取表格内容(SAP))
"""

from __future__ import annotations

import time
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg

_SAP_TREE_ACTION_OPTIONS = [
    AtomicOption(label="单击选中 (select)", value="select"),
    AtomicOption(label="双击打开 (double_click)", value="double_click"),
    AtomicOption(label="展开节点 (expand)", value="expand"),
    AtomicOption(label="折叠节点 (collapse)", value="collapse"),
    AtomicOption(label="右键菜单 (context_menu)", value="context_menu"),
]


def _resolve_session(session: Any = None, connection_index: int = 0, session_index: int = 0) -> Any:
    if session is not None:
        return session
    try:
        import win32com.client  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "SAP GUI Scripting 需要 Windows 环境与 pywin32（`pip install pywin32`），或传入已连接的 session 对象。"
        ) from exc
    sap_gui = win32com.client.GetObject("SAPGUI")
    application = sap_gui.GetScriptingEngine
    connection = application.Children(int(connection_index))
    return connection.Children(int(session_index))


class SapAutomation:
    """Enterprise SAP GUI Scripting atomic capabilities."""

    @staticmethod
    @atomicMg.atomic(
        "SapAutomation",
        inputList=[
            atomicMg.param(
                "tree_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "node_key", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "action",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_SAP_TREE_ACTION_OPTIONS,
            ),
            atomicMg.param(
                "item_name",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def select_tree_node(
        tree_id: str,
        node_key: str,
        action: str = "select",
        item_name: str = "",
        _session: Any = None,
    ) -> dict[str, Any]:
        """Select, expand, collapse, or double-click a node in a SAP GUI Tree control."""
        sess = _resolve_session(_session)
        tree = sess.findById(tree_id)
        norm = action.strip().lower()
        if norm == "expand":
            tree.expandNode(node_key)
        elif norm == "collapse":
            tree.collapseNode(node_key)
        elif norm == "double_click":
            if item_name:
                tree.doubleClickItem(node_key, item_name)
            else:
                tree.doubleClickNode(node_key)
        elif norm == "select":
            if item_name:
                tree.selectItem(node_key, item_name)
            else:
                tree.selectNode(node_key)
        elif norm == "context_menu":
            if item_name and hasattr(tree, "itemContextMenu"):
                tree.itemContextMenu(node_key, item_name)
            elif hasattr(tree, "nodeContextMenu"):
                tree.nodeContextMenu(node_key)
            else:
                tree.selectNode(node_key)
        else:
            raise ValueError(f"Unsupported tree action: {action}")
        return {"ok": True, "tree_id": tree_id, "node_key": node_key, "action": norm, "item_name": item_name}

    @staticmethod
    @atomicMg.atomic(
        "SapAutomation",
        inputList=[
            atomicMg.param(
                "toolbar_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "button_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "is_context_button",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def click_toolbar_button(
        toolbar_id: str,
        button_id: str,
        is_context_button: bool = False,
        _session: Any = None,
    ) -> dict[str, Any]:
        """Press a button (or context-menu button) on a SAP GUI toolbar / ALV toolbar."""
        sess = _resolve_session(_session)
        toolbar = sess.findById(toolbar_id)
        if is_context_button and hasattr(toolbar, "pressContextButton"):
            toolbar.pressContextButton(button_id)
        elif hasattr(toolbar, "pressToolbarButton"):
            toolbar.pressToolbarButton(button_id)
        elif hasattr(toolbar, "pressButton"):
            toolbar.pressButton(button_id)
        else:
            toolbar.press()
        return {"ok": True, "toolbar_id": toolbar_id, "button_id": button_id}

    @staticmethod
    @atomicMg.atomic(
        "SapAutomation",
        inputList=[
            atomicMg.param(
                "table_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "row", types="Int", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "column", types="Any", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
        ],
        outputList=[
            atomicMg.param("cell_value", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def get_table_cell(
        table_id: str,
        row: int,
        column: str | int,
        _session: Any = None,
    ) -> str:
        """Read a single cell value from a SAP ALV Grid or TableControl."""
        sess = _resolve_session(_session)
        table = sess.findById(table_id)
        if hasattr(table, "GetCellValue"):
            return str(table.GetCellValue(int(row), column))
        cell = table.GetCell(int(row), int(column))
        return str(getattr(cell, "Text", cell))

    @staticmethod
    @atomicMg.atomic(
        "SapAutomation",
        inputList=[
            atomicMg.param(
                "table_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            )
        ],
        outputList=[
            atomicMg.param("row_count", types="Int", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def get_table_row_count(table_id: str, _session: Any = None) -> int:
        """Return total row count of a SAP ALV Grid or TableControl."""
        sess = _resolve_session(_session)
        table = sess.findById(table_id)
        return int(getattr(table, "RowCount", 0))

    @staticmethod
    @atomicMg.atomic(
        "SapAutomation",
        inputList=[
            atomicMg.param(
                "table_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            )
        ],
        outputList=[
            atomicMg.param("column_count", types="Int", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def get_table_column_count(table_id: str, _session: Any = None) -> int:
        """Return total column count of a SAP ALV Grid or TableControl."""
        sess = _resolve_session(_session)
        table = sess.findById(table_id)
        if hasattr(table, "ColumnCount"):
            return int(table.ColumnCount)
        if hasattr(table, "ColumnOrder"):
            return len(table.ColumnOrder)
        return 0

    @staticmethod
    @atomicMg.atomic(
        "SapAutomation",
        inputList=[
            atomicMg.param(
                "timeout_seconds",
                types="Float",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "poll_interval",
                types="Float",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def wait_ready(
        timeout_seconds: float = 30.0,
        poll_interval: float = 0.25,
        _session: Any = None,
    ) -> dict[str, Any]:
        """Poll until the SAP GUI session is no longer busy."""
        sess = _resolve_session(_session)
        deadline = time.monotonic() + max(0.0, float(timeout_seconds))
        attempts = 0
        while True:
            attempts += 1
            busy = bool(getattr(sess, "Busy", False))
            if not busy:
                return {"ok": True, "busy": False, "attempts": attempts}
            if time.monotonic() >= deadline:
                return {"ok": False, "busy": True, "attempts": attempts, "reason": "timeout"}
            time.sleep(max(0.01, float(poll_interval)))

    @staticmethod
    @atomicMg.atomic(
        "SapAutomation",
        inputList=[
            atomicMg.param(
                "transaction_code",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "prefix_slash_n",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def start_transaction(
        transaction_code: str,
        prefix_slash_n: bool = True,
        _session: Any = None,
    ) -> dict[str, Any]:
        """Start a SAP transaction by T-Code (e.g. ``VA01`` or ``/nSE16N``)."""
        code = transaction_code.strip()
        if not code:
            raise ValueError("transaction_code must not be empty")
        sess = _resolve_session(_session)
        if hasattr(sess, "StartTransaction"):
            clean_code = code[2:] if code.lower().startswith("/n") else code
            sess.StartTransaction(clean_code)
            executed = clean_code
        else:
            executed = code if code.startswith("/") else (f"/n{code}" if prefix_slash_n else code)
            sess.findById("wnd[0]/tbar[0]/okcd").Text = executed
            sess.findById("wnd[0]").sendVKey(0)
        return {"ok": True, "transaction_code": executed}

    @staticmethod
    @atomicMg.atomic(
        "SapAutomation",
        inputList=[
            atomicMg.param(
                "status_bar_id",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            )
        ],
        outputList=[
            atomicMg.param("status_info", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def get_status_bar_info(
        status_bar_id: str = "wnd[0]/sbar",
        _session: Any = None,
    ) -> dict[str, Any]:
        """Read SAP status bar text, message type (``S``/``W``/``E``/``A``/``I``), id, and number."""
        sess = _resolve_session(_session)
        sbar = sess.findById(status_bar_id)
        return {
            "text": str(getattr(sbar, "Text", "")),
            "message_type": str(getattr(sbar, "MessageType", "")),
            "message_id": str(getattr(sbar, "MessageId", "")),
            "message_number": str(getattr(sbar, "MessageNumber", "")),
            "status_bar_id": status_bar_id,
        }

    @staticmethod
    @atomicMg.atomic(
        "SapAutomation",
        inputList=[
            atomicMg.param(
                "menu_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            )
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def select_menu_item(menu_id: str, _session: Any = None) -> dict[str, Any]:
        """Select and trigger a SAP GUI menu item by its scripting ID."""
        sess = _resolve_session(_session)
        item = sess.findById(menu_id)
        item.select()
        return {"ok": True, "menu_id": menu_id}

    @staticmethod
    @atomicMg.atomic(
        "SapAutomation",
        inputList=[
            atomicMg.param(
                "calendar_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "start_date", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "end_date",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def select_calendar_date(
        calendar_id: str,
        start_date: str,
        end_date: str = "",
        _session: Any = None,
    ) -> dict[str, Any]:
        """Select a single date (``YYYYMMDD``) or date range in a SAP Calendar control."""
        start_norm = start_date.replace("-", "").replace("/", "").strip()
        end_norm = (end_date or start_date).replace("-", "").replace("/", "").strip()
        if len(start_norm) != 8 or not start_norm.isdigit():
            raise ValueError(f"Invalid SAP start_date: {start_date}. Expected YYYYMMDD or YYYY-MM-DD.")
        if len(end_norm) != 8 or not end_norm.isdigit():
            raise ValueError(f"Invalid SAP end_date: {end_date}. Expected YYYYMMDD or YYYY-MM-DD.")
        sess = _resolve_session(_session)
        cal = sess.findById(calendar_id)
        if hasattr(cal, "selectRange"):
            cal.selectRange(start_norm, end_norm)
        else:
            cal.focusDate = start_norm
        return {"ok": True, "calendar_id": calendar_id, "start_date": start_norm, "end_date": end_norm}

    @staticmethod
    @atomicMg.atomic(
        "SapAutomation",
        inputList=[
            atomicMg.param(
                "table_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "columns",
                types="List",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "start_row",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "max_rows",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("table_data", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def read_table_content(
        table_id: str,
        columns: list[str] | None = None,
        start_row: int = 0,
        max_rows: int = 1000,
        _session: Any = None,
    ) -> dict[str, Any]:
        """Bulk-read rows and columns from a SAP ALV Grid or TableControl."""
        sess = _resolve_session(_session)
        table = sess.findById(table_id)
        total_rows = int(getattr(table, "RowCount", 0))
        col_list = list(columns) if columns else list(getattr(table, "ColumnOrder", []))
        begin = max(0, int(start_row))
        end = min(total_rows, begin + max(0, int(max_rows)))
        rows: list[dict[str, str]] = []
        for r in range(begin, end):
            row_dict: dict[str, str] = {}
            for col in col_list:
                row_dict[str(col)] = SapAutomation.get_table_cell(
                    table_id=table_id,
                    row=r,
                    column=col,
                    _session=sess,
                )
            rows.append(row_dict)
        return {
            "table_id": table_id,
            "total_rows": total_rows,
            "columns": [str(c) for c in col_list],
            "row_count": len(rows),
            "rows": rows,
        }
