"""Zero-dependency JSONPath query, INI config manager, natural sort (natsort), and Cron schedule previewer."""

from __future__ import annotations

import ast
import configparser
import datetime as _dt
import json
import operator
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import yaml
from astronverse.actionlib.atomic import atomicMg

_NATSORT_RE = re.compile(r"(\d+)")
_FILTER_RE = re.compile(r"^\?\(@\.([a-zA-Z0-9_]+)\s*(==|!=|>=|<=|>|<)\s*(.+)\)$")


def _eval_filter(item: Any, expr: str) -> bool:
    if not isinstance(item, dict):
        return False
    m = _FILTER_RE.match(expr.strip())
    if not m:
        return False
    field, op, raw_rhs = m.group(1), m.group(2), m.group(3).strip()
    if field not in item:
        return False
    lhs = item[field]
    if (raw_rhs.startswith("'") and raw_rhs.endswith("'")) or (raw_rhs.startswith('"') and raw_rhs.endswith('"')):
        rhs: Any = raw_rhs[1:-1]
    else:
        try:
            rhs = float(raw_rhs)
            lhs = float(lhs)
        except Exception:
            rhs = raw_rhs
    if op == "==":
        return lhs == rhs
    if op == "!=":
        return lhs != rhs
    if op == ">":
        return lhs > rhs
    if op == ">=":
        return lhs >= rhs
    if op == "<":
        return lhs < rhs
    if op == "<=":
        return lhs <= rhs
    return False


def _descendants(node: Any) -> list[Any]:
    out = [node]
    if isinstance(node, dict):
        for v in node.values():
            out.extend(_descendants(v))
    elif isinstance(node, list):
        for v in node:
            out.extend(_descendants(v))
    return out


def _eval_jsonpath(data: Any, expression: str) -> list[Any]:
    expr = str(expression or "").strip()
    if not expr or expr == "$":
        return [data]
    if expr.startswith("$"):
        expr = expr[1:]

    # Tokenize into steps: ('..', key), ('.', key), ('[]', inner)
    tokens: list[tuple[str, str]] = []
    i = 0
    n = len(expr)
    while i < n:
        if expr.startswith("..", i):
            i += 2
            j = i
            while j < n and expr[j] not in ".[":
                j += 1
            tokens.append(("..", expr[i:j]))
            i = j
        elif expr[i] == ".":
            i += 1
            j = i
            while j < n and expr[j] not in ".[":
                j += 1
            tokens.append((".", expr[i:j]))
            i = j
        elif expr[i] == "[":
            end = expr.find("]", i + 1)
            if end < 0:
                raise ValueError(f"Unclosed bracket in JSONPath: {expression}")
            tokens.append(("[]", expr[i + 1 : end].strip()))
            i = end + 1
        else:
            j = i
            while j < n and expr[j] not in ".[":
                j += 1
            tokens.append((".", expr[i:j]))
            i = j

    current: list[Any] = [data]
    for kind, val in tokens:
        nxt: list[Any] = []
        if kind == "..":
            for node in current:
                for desc in _descendants(node):
                    if isinstance(desc, dict) and val in desc:
                        nxt.append(desc[val])
        elif kind == ".":
            for node in current:
                if val == "*":
                    if isinstance(node, dict):
                        nxt.extend(node.values())
                    elif isinstance(node, list):
                        nxt.extend(node)
                elif isinstance(node, dict) and val in node:
                    nxt.append(node[val])
        elif kind == "[]":
            for node in current:
                if val == "*":
                    if isinstance(node, list):
                        nxt.extend(node)
                    elif isinstance(node, dict):
                        nxt.extend(node.values())
                elif val.startswith("?("):
                    if isinstance(node, list):
                        nxt.extend(it for it in node if _eval_filter(it, val))
                elif ":" in val and isinstance(node, list):
                    parts = val.split(":")
                    s = int(parts[0]) if parts[0].strip() else None
                    e = int(parts[1]) if len(parts) > 1 and parts[1].strip() else None
                    nxt.extend(node[s:e])
                elif (val.startswith("'") and val.endswith("'")) or (val.startswith('"') and val.endswith('"')):
                    k = val[1:-1]
                    if isinstance(node, dict) and k in node:
                        nxt.append(node[k])
                else:
                    idx = int(val)
                    if isinstance(node, list) and -len(node) <= idx < len(node):
                        nxt.append(node[idx])
        current = nxt
    return current


def _parse_cron_field(field: str, min_v: int, max_v: int) -> set[int]:
    vals: set[int] = set()
    for part in field.split(","):
        p = part.strip()
        step = 1
        if "/" in p:
            p, st = p.split("/", 1)
            step = max(1, int(st))
        if p == "*":
            lo, hi = min_v, max_v
        elif "-" in p:
            a, b = p.split("-", 1)
            lo, hi = int(a), int(b)
        else:
            lo = hi = int(p)
        if lo < min_v or hi > max_v or lo > hi:
            raise ValueError(f"Cron field out of range [{min_v}..{max_v}]: {part}")
        vals.update(range(lo, hi + 1, step))
    return vals


class DataToolsExt:
    """JSONPath extraction, INI configuration management, natural sort, and Cron schedule previewer."""

    @staticmethod
    @atomicMg.atomic(
        "DataToolsExt",
        inputList=[
            atomicMg.param("data", types="Any"),
            atomicMg.param("expression", types="Str"),
        ],
        outputList=[atomicMg.param("matches", types="List")],
    )
    def jsonpath_query(data: Any, expression: str) -> list[Any]:
        """Query nested JSON/dict/list structures using JSONPath expressions (e.g. $.items[?(@.price<100)].name)."""
        obj = json.loads(data) if isinstance(data, str) else data
        return _eval_jsonpath(obj, expression)

    @staticmethod
    @atomicMg.atomic(
        "DataToolsExt",
        inputList=[
            atomicMg.param("file_path", types="Str"),
            atomicMg.param("action", types="Str", required=False),
            atomicMg.param("section", types="Str", required=False),
            atomicMg.param("option_key", types="Str", required=False),
            atomicMg.param("value", types="Str", required=False),
        ],
        outputList=[atomicMg.param("ini_result", types="Dict")],
    )
    def ini_config_manage(
        file_path: str,
        action: str = "read",
        section: str = "",
        option_key: str = "",
        value: str = "",
    ) -> dict[str, Any]:
        """Read, write, list, or delete sections and keys in a standard .ini configuration file."""
        p = Path(file_path).expanduser().resolve()
        cfg = configparser.ConfigParser()
        cfg.optionxform = str  # preserve key casing
        if p.is_file():
            cfg.read(str(p), encoding="utf-8")

        act = str(action or "read").strip().lower()
        if act == "list_sections":
            return {"ok": True, "sections": cfg.sections()}
        if act == "list_keys":
            keys = list(cfg[section].keys()) if section in cfg else []
            return {"ok": True, "section": section, "keys": keys}
        if act == "read":
            val = cfg.get(section, option_key, fallback=None) if (section and option_key) else None
            return {"ok": val is not None, "section": section, "key": option_key, "value": val}
        if act == "write":
            if not section or not option_key:
                raise ValueError("section and option_key are required for write")
            if section not in cfg:
                cfg[section] = {}
            cfg[section][option_key] = str(value)
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("w", encoding="utf-8") as fh:
                cfg.write(fh)
            return {"ok": True, "section": section, "key": option_key, "value": str(value)}
        if act == "delete_key":
            removed = cfg.remove_option(section, option_key) if section in cfg else False
            if removed:
                with p.open("w", encoding="utf-8") as fh:
                    cfg.write(fh)
            return {"ok": True, "removed": removed}
        if act == "delete_section":
            removed = cfg.remove_section(section)
            if removed:
                with p.open("w", encoding="utf-8") as fh:
                    cfg.write(fh)
            return {"ok": True, "removed": removed}
        raise ValueError(f"Unsupported INI action: {action}")

    @staticmethod
    @atomicMg.atomic(
        "DataToolsExt",
        inputList=[
            atomicMg.param("items", types="List"),
            atomicMg.param("reverse", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("sorted_items", types="List")],
    )
    def natural_sort(items: list[Any], reverse: bool = False) -> list[Any]:
        """Sort strings or filenames in human natural order (e.g. 'file2.pdf' before 'file10.pdf')."""
        def _key(val: Any) -> list[tuple[int, Any]]:
            parts = _NATSORT_RE.split(str(val))
            return [(0, int(p)) if p.isdigit() else (1, p.lower()) for p in parts]

        return sorted(list(items or []), key=_key, reverse=bool(reverse))

    @staticmethod
    @atomicMg.atomic(
        "DataToolsExt",
        inputList=[
            atomicMg.param("cron_expr", types="Str"),
            atomicMg.param("count", types="Int", required=False),
            atomicMg.param("start_iso", types="Str", required=False),
        ],
        outputList=[atomicMg.param("schedule_preview", types="Dict")],
    )
    def cron_next_runs(cron_expr: str, count: int = 5, start_iso: str = "") -> dict[str, Any]:
        """Validate a 5-field Cron expression and compute its next N execution timestamps."""
        parts = str(cron_expr or "").strip().split()
        if len(parts) != 5:
            raise ValueError("cron_expr must have exactly 5 fields: min hour dom month dow")
        mins = _parse_cron_field(parts[0], 0, 59)
        hours = _parse_cron_field(parts[1], 0, 23)
        doms = _parse_cron_field(parts[2], 1, 31)
        months = _parse_cron_field(parts[3], 1, 12)
        dows = _parse_cron_field(parts[4], 0, 7)
        if 7 in dows:
            dows.add(0)

        base = (
            _dt.datetime.fromisoformat(start_iso.strip())
            if str(start_iso or "").strip()
            else _dt.datetime.now()
        ).replace(second=0, microsecond=0) + _dt.timedelta(minutes=1)

        target_n = max(1, min(int(count), 50))
        runs: list[str] = []
        cursor = base
        # Bound search to 366 days of minutes
        for _ in range(366 * 24 * 60):
            cron_dow = (cursor.weekday() + 1) % 7  # Sunday=0..Saturday=6
            if (
                cursor.month in months
                and cursor.day in doms
                and cron_dow in dows
                and cursor.hour in hours
                and cursor.minute in mins
            ):
                runs.append(cursor.isoformat(timespec="minutes"))
                if len(runs) >= target_n:
                    break
            cursor += _dt.timedelta(minutes=1)

        return {"ok": True, "cron_expr": cron_expr, "count": len(runs), "next_runs": runs}

    @staticmethod
    @atomicMg.atomic(
        "DataToolsExt",
        inputList=[
            atomicMg.param("xml_input", types="Str"),
            atomicMg.param("xpath", types="Str"),
            atomicMg.param("is_file", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("xml_matches", types="List")],
    )
    def xml_query_xpath(xml_input: str, xpath: str, is_file: bool = False) -> list[dict[str, Any]]:
        """Query an XML string or file with ElementTree XPath and return structured tag/text/attrib dicts."""
        raw = Path(xml_input).expanduser().read_text(encoding="utf-8") if is_file else str(xml_input or "")
        root = ET.fromstring(raw.strip())
        xp = str(xpath or ".").strip()
        if xp.startswith("/"):
            xp = "." + xp
        nodes = root.findall(xp)
        return [
            {
                "tag": el.tag.split("}", 1)[-1] if "}" in el.tag else el.tag,
                "text": (el.text or "").strip(),
                "attrib": dict(el.attrib),
            }
            for el in nodes
        ]

    @staticmethod
    @atomicMg.atomic(
        "DataToolsExt",
        inputList=[
            atomicMg.param("file_path", types="Str"),
            atomicMg.param("action", types="Str", required=False),
            atomicMg.param("data", types="Any", required=False),
        ],
        outputList=[atomicMg.param("yaml_result", types="Dict")],
    )
    def yaml_read_write(file_path: str, action: str = "read", data: Any = None) -> dict[str, Any]:
        """Safely read or write a .yaml / .yml configuration file using yaml.safe_load / safe_dump."""
        p = Path(file_path).expanduser().resolve()
        act = str(action or "read").strip().lower()
        if act == "read":
            if not p.is_file():
                raise FileNotFoundError(f"YAML file not found: {p}")
            loaded = yaml.safe_load(p.read_text(encoding="utf-8"))
            return {"ok": True, "file_path": str(p), "data": loaded}
        if act == "write":
            p.parent.mkdir(parents=True, exist_ok=True)
            dumped = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
            p.write_text(dumped, encoding="utf-8")
            return {"ok": True, "file_path": str(p), "bytes": len(dumped.encode("utf-8"))}
        raise ValueError(f"Unsupported YAML action: {action}")

    @staticmethod
    @atomicMg.atomic(
        "DataToolsExt",
        inputList=[atomicMg.param("expression", types="Str")],
        outputList=[atomicMg.param("calc_result", types="Dict")],
    )
    def eval_safe_math_expression(expression: str) -> dict[str, Any]:
        """Safely evaluate symbolic or Chinese arithmetic expressions (e.g. '12 加 35 乘 2') via AST without eval()."""
        s = str(expression or "").strip()
        for src, dst in (
            ("加上", "+"), ("加", "+"), ("减去", "-"), ("减", "-"),
            ("乘以", "*"), ("乘", "*"), ("×", "*"), ("x", "*"), ("X", "*"),
            ("除以", "/"), ("除", "/"), ("÷", "/"),
            ("（", "("), ("）", ")"),
        ):
            s = s.replace(src, dst)
        s = re.sub(r"(等于|=|\?|？).*$", "", s).strip()
        if not s:
            raise ValueError("Empty arithmetic expression")

        bin_ops = {
            ast.Add: operator.add,
            ast.Sub: operator.sub,
            ast.Mult: operator.mul,
            ast.Div: operator.truediv,
            ast.FloorDiv: operator.floordiv,
            ast.Mod: operator.mod,
        }
        unary_ops = {ast.UAdd: operator.pos, ast.USub: operator.neg}

        def _eval_node(node: ast.AST) -> float:
            if isinstance(node, ast.Expression):
                return _eval_node(node.body)
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
                return float(node.value)
            if isinstance(node, ast.BinOp) and type(node.op) in bin_ops:
                return float(bin_ops[type(node.op)](_eval_node(node.left), _eval_node(node.right)))
            if isinstance(node, ast.UnaryOp) and type(node.op) in unary_ops:
                return float(unary_ops[type(node.op)](_eval_node(node.operand)))
            raise ValueError(f"Disallowed expression node: {type(node).__name__}")

        tree = ast.parse(s, mode="eval")
        val = _eval_node(tree)
        out_val: int | float = int(val) if val.is_integer() else round(val, 6)
        return {"ok": True, "normalized": s, "value": out_val}
