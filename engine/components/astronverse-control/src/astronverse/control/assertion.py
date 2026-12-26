"""断言指令集（条件断言、空值断言、文件/文件夹断言、元素断言）。

包含 4 条原子指令：
1. Assertion.assert_condition — 条件断言
2. Assertion.assert_empty     — 空值断言
3. Assertion.assert_path      — 文件/文件夹断言
4. Assertion.assert_element   — 元素断言
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Callable

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg


def _to_number(val: Any) -> float | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _eval_condition(left: Any, operator: str, right: Any, case_sensitive: bool = True) -> bool:
    op = str(operator or "eq").strip().lower()

    if op == "is_true":
        return bool(left)
    if op == "is_false":
        return not bool(left)

    l_cmp, r_cmp = left, right
    if not case_sensitive and isinstance(l_cmp, str) and isinstance(r_cmp, str):
        l_cmp = l_cmp.lower()
        r_cmp = r_cmp.lower()

    if op in ("eq", "=="):
        return l_cmp == r_cmp
    if op in ("ne", "!="):
        return l_cmp != r_cmp

    if op in ("gt", ">", "ge", ">=", "lt", "<", "le", "<="):
        ln, rn = _to_number(left), _to_number(right)
        a, b = (ln, rn) if (ln is not None and rn is not None) else (l_cmp, r_cmp)
        if op in ("gt", ">"):
            return a > b
        if op in ("ge", ">="):
            return a >= b
        if op in ("lt", "<"):
            return a < b
        return a <= b

    if op in ("contains", "not_contains"):
        if isinstance(left, str):
            hay = left if case_sensitive else left.lower()
            needle = str(right) if case_sensitive else str(right).lower()
            found = needle in hay
        else:
            try:
                found = right in left
            except TypeError:
                found = str(right) in str(left)
        return found if op == "contains" else (not found)

    if op in ("startswith", "endswith"):
        s_left = str(left)
        s_right = str(right)
        if not case_sensitive:
            s_left = s_left.lower()
            s_right = s_right.lower()
        return s_left.startswith(s_right) if op == "startswith" else s_left.endswith(s_right)

    if op == "regex":
        flags = 0 if case_sensitive else re.IGNORECASE
        return re.search(str(right), str(left), flags=flags) is not None

    if op in ("in", "not_in"):
        if isinstance(right, str):
            try:
                parsed = json.loads(right)
                container = parsed if isinstance(parsed, (list, tuple, set, dict)) else right
            except Exception:
                container = right
        else:
            container = right
        try:
            member = left in container
        except TypeError:
            member = False
        return member if op == "in" else (not member)

    raise ValueError(f"不支持的条件运算符: {operator}")


def _is_empty_value(value: Any, strip_whitespace: bool = True) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return len(value.strip() if strip_whitespace else value) == 0
    if isinstance(value, (list, tuple, dict, set, bytes, bytearray)):
        return len(value) == 0
    return False


def _probe_dom_element(browser_obj: Any, selector: str, js_executor: Callable[[str], Any] | None = None) -> dict[str, Any]:
    sel = str(selector or "").strip()
    is_xpath = sel.startswith("/") or sel.startswith("(") or sel.startswith("xpath=")
    if sel.startswith("xpath="):
        sel = sel[len("xpath=") :].strip()

    js = (
        "(() => {"
        f"const sel = {json.dumps(sel)};"
        f"const isXp = {'true' if is_xpath else 'false'};"
        "let el = null;"
        "if (isXp) {"
        "  el = document.evaluate(sel, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;"
        "} else {"
        "  el = document.querySelector(sel);"
        "}"
        "if (!el) return { exists: false, visible: false, text: '', attributes: {} };"
        "const st = window.getComputedStyle(el);"
        "const r = el.getBoundingClientRect();"
        "const visible = Boolean(el.isConnected && st && st.display !== 'none' && st.visibility !== 'hidden' && parseFloat(st.opacity) > 0.01 && r.width > 0 && r.height > 0);"
        "const attrs = {};"
        "if (el.attributes) { for (const a of el.attributes) attrs[a.name] = a.value; }"
        "return { exists: true, visible, text: String(el.innerText || el.textContent || '').trim(), value: ('value' in el) ? el.value : null, attributes: attrs };"
        "})()"
    )

    if callable(js_executor):
        raw = js_executor(js)
    elif browser_obj is not None and hasattr(browser_obj, "send_browser_extension"):
        resp = browser_obj.send_browser_extension(
            browser_type=getattr(browser_obj, "browser_type", None),
            key="runJS",
            data={"code": js, "url": getattr(browser_obj, "url", "") or ""},
        )
        if isinstance(resp, dict) and isinstance(resp.get("data"), dict) and "result" in resp["data"]:
            raw = resp["data"]["result"]
        else:
            raw = resp
    elif browser_obj is not None and hasattr(browser_obj, "evaluate"):
        raw = browser_obj.evaluate(js)
    else:
        raise ValueError("元素断言在传入 selector 时必须提供有效的 browser_obj 或 js_executor")

    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = {}
    return raw if isinstance(raw, dict) else {"exists": bool(raw), "visible": bool(raw), "text": "", "attributes": {}}


def _normalize_element_snapshot(element: Any) -> dict[str, Any]:
    if element is None:
        return {"exists": False, "visible": False, "text": "", "attributes": {}}
    if isinstance(element, bool):
        return {"exists": element, "visible": element, "text": "", "attributes": {}}
    if isinstance(element, dict):
        exists = bool(element.get("exists", True)) if element else False
        visible = bool(element.get("visible", exists))
        text = str(element.get("text") if element.get("text") is not None else (element.get("innerText") or ""))
        attrs = element.get("attributes") if isinstance(element.get("attributes"), dict) else {}
        return {"exists": exists, "visible": visible, "text": text, "attributes": attrs}
    # 兼容通用元素对象
    text = str(getattr(element, "text", "") or "")
    vis_attr = getattr(element, "visible", None)
    if callable(getattr(element, "is_visible", None)):
        visible = bool(element.is_visible())
    elif vis_attr is not None:
        visible = bool(vis_attr)
    else:
        visible = True
    attrs = getattr(element, "attributes", {})
    return {"exists": True, "visible": visible, "text": text, "attributes": attrs if isinstance(attrs, dict) else {}}


class Assertion:
    """断言指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "Assertion",
        inputList=[
            atomicMg.param("left_value", types="Any"),
            atomicMg.param(
                "operator",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "等于 (eq)", "value": "eq"},
                            {"label": "不等于 (ne)", "value": "ne"},
                            {"label": "大于 (gt)", "value": "gt"},
                            {"label": "大于等于 (ge)", "value": "ge"},
                            {"label": "小于 (lt)", "value": "lt"},
                            {"label": "小于等于 (le)", "value": "le"},
                            {"label": "包含 (contains)", "value": "contains"},
                            {"label": "不包含 (not_contains)", "value": "not_contains"},
                            {"label": "开头为 (startswith)", "value": "startswith"},
                            {"label": "结尾为 (endswith)", "value": "endswith"},
                            {"label": "正则匹配 (regex)", "value": "regex"},
                            {"label": "属于 (in)", "value": "in"},
                            {"label": "不属于 (not_in)", "value": "not_in"},
                            {"label": "为真 (is_true)", "value": "is_true"},
                            {"label": "为假 (is_false)", "value": "is_false"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("right_value", types="Any", required=False),
            atomicMg.param("case_sensitive", types="Bool", required=False),
            atomicMg.param("message", types="Str", required=False),
            atomicMg.param("raise_on_fail", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("assert_result", types="Dict")],
    )
    def assert_condition(
        left_value: Any,
        operator: str = "eq",
        right_value: Any = None,
        case_sensitive: bool = True,
        message: str = "",
        raise_on_fail: bool = True,
    ) -> dict[str, Any]:
        """条件断言：判断两个值或表达式是否满足指定比较关系，失败时抛出 AssertionError 或返回结果。"""
        passed = _eval_condition(left_value, operator, right_value, case_sensitive=case_sensitive)
        default_msg = f"条件断言失败: {left_value!r} {operator} {right_value!r}"
        final_msg = str(message or "").strip() or ("" if passed else default_msg)
        result = {
            "passed": passed,
            "operator": operator,
            "left_value": left_value,
            "right_value": right_value,
            "message": final_msg,
        }
        if not passed and raise_on_fail:
            raise AssertionError(final_msg)
        return result

    @staticmethod
    @atomicMg.atomic(
        "Assertion",
        inputList=[
            atomicMg.param("value", types="Any"),
            atomicMg.param(
                "expect_mode",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "断言非空 (not_empty)", "value": "not_empty"},
                            {"label": "断言为空 (is_empty)", "value": "is_empty"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("strip_whitespace", types="Bool", required=False),
            atomicMg.param("message", types="Str", required=False),
            atomicMg.param("raise_on_fail", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("assert_result", types="Dict")],
    )
    def assert_empty(
        value: Any,
        expect_mode: str = "not_empty",
        strip_whitespace: bool = True,
        message: str = "",
        raise_on_fail: bool = True,
    ) -> dict[str, Any]:
        """空值断言：断言变量或数据是否为空（支持 None、空字符串、空白串、空列表/字典/集合）。"""
        mode = str(expect_mode or "not_empty").strip().lower()
        if mode not in ("is_empty", "not_empty"):
            raise ValueError(f"不支持的 expect_mode: {expect_mode}（可选 is_empty / not_empty）")

        is_empty = _is_empty_value(value, strip_whitespace=strip_whitespace)
        passed = is_empty if mode == "is_empty" else (not is_empty)
        default_msg = (
            f"空值断言失败: 期望为空，实际为 {value!r}"
            if mode == "is_empty"
            else f"空值断言失败: 期望非空，实际为空值 ({value!r})"
        )
        final_msg = str(message or "").strip() or ("" if passed else default_msg)
        result = {
            "passed": passed,
            "expect_mode": mode,
            "is_empty": is_empty,
            "message": final_msg,
        }
        if not passed and raise_on_fail:
            raise AssertionError(final_msg)
        return result

    @staticmethod
    @atomicMg.atomic(
        "Assertion",
        inputList=[
            atomicMg.param("path", types="Str"),
            atomicMg.param(
                "target_type",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "文件或文件夹 (any)", "value": "any"},
                            {"label": "文件 (file)", "value": "file"},
                            {"label": "文件夹 (folder)", "value": "folder"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param(
                "expect_mode",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "存在 (exists)", "value": "exists"},
                            {"label": "不存在 (not_exists)", "value": "not_exists"},
                            {"label": "非空 (non_empty)", "value": "non_empty"},
                            {"label": "为空 (empty)", "value": "empty"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("message", types="Str", required=False),
            atomicMg.param("raise_on_fail", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("assert_result", types="Dict")],
    )
    def assert_path(
        path: str,
        target_type: str = "any",
        expect_mode: str = "exists",
        message: str = "",
        raise_on_fail: bool = True,
    ) -> dict[str, Any]:
        """文件/文件夹断言：断言指定路径的文件或文件夹是否存在、为空或非空。"""
        raw_path = str(path or "").strip()
        if not raw_path:
            raise ValueError("path 不能为空")
        ttype = str(target_type or "any").strip().lower()
        mode = str(expect_mode or "exists").strip().lower()
        if ttype not in ("any", "file", "folder"):
            raise ValueError(f"不支持的 target_type: {target_type}（可选 any / file / folder）")
        if mode not in ("exists", "not_exists", "non_empty", "empty"):
            raise ValueError(f"不支持的 expect_mode: {expect_mode}（可选 exists / not_exists / non_empty / empty）")

        p = Path(raw_path).expanduser()
        exists = p.exists()
        is_file = p.is_file()
        is_dir = p.is_dir()

        type_ok = (ttype == "any" and exists) or (ttype == "file" and is_file) or (ttype == "folder" and is_dir)

        if mode == "exists":
            passed = type_ok
        elif mode == "not_exists":
            passed = not type_ok
        elif mode == "non_empty":
            if not type_ok:
                passed = False
            elif is_file:
                passed = p.stat().st_size > 0
            else:
                passed = any(p.iterdir())
        else:  # empty
            if not type_ok:
                passed = False
            elif is_file:
                passed = p.stat().st_size == 0
            else:
                passed = not any(p.iterdir())

        default_msg = f"文件/文件夹断言失败: path={raw_path!r}, target_type={ttype}, expect_mode={mode}"
        final_msg = str(message or "").strip() or ("" if passed else default_msg)
        result = {
            "passed": passed,
            "path": str(p),
            "target_type": ttype,
            "expect_mode": mode,
            "exists": exists,
            "is_file": is_file,
            "is_dir": is_dir,
            "message": final_msg,
        }
        if not passed and raise_on_fail:
            raise AssertionError(final_msg)
        return result

    @staticmethod
    @atomicMg.atomic(
        "Assertion",
        inputList=[
            atomicMg.param("element", types="Any", required=False),
            atomicMg.param("browser_obj", types="Any", required=False),
            atomicMg.param("selector", types="Str", required=False),
            atomicMg.param(
                "expect_mode",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "元素存在 (exists)", "value": "exists"},
                            {"label": "元素不存在 (not_exists)", "value": "not_exists"},
                            {"label": "元素可见 (visible)", "value": "visible"},
                            {"label": "元素隐藏/不可见 (hidden)", "value": "hidden"},
                            {"label": "文本等于 (text_equals)", "value": "text_equals"},
                            {"label": "文本包含 (text_contains)", "value": "text_contains"},
                            {"label": "属性等于 (attr_equals)", "value": "attr_equals"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("expected_value", types="Str", required=False),
            atomicMg.param("attr_name", types="Str", required=False),
            atomicMg.param("timeout", types="Float", required=False),
            atomicMg.param("message", types="Str", required=False),
            atomicMg.param("raise_on_fail", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("assert_result", types="Dict")],
    )
    def assert_element(
        element: Any = None,
        browser_obj: Any = None,
        selector: str = "",
        expect_mode: str = "exists",
        expected_value: str = "",
        attr_name: str = "",
        timeout: float = 5.0,
        message: str = "",
        raise_on_fail: bool = True,
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """元素断言：断言网页/界面元素的存在性、可见性、文本内容或属性值。"""
        mode = str(expect_mode or "exists").strip().lower()
        valid_modes = ("exists", "not_exists", "visible", "hidden", "text_equals", "text_contains", "attr_equals")
        if mode not in valid_modes:
            raise ValueError(f"不支持的 expect_mode: {expect_mode}")
        if mode == "attr_equals" and not str(attr_name or "").strip():
            raise ValueError("expect_mode='attr_equals' 时必须提供 attr_name")

        sel = str(selector or "").strip()
        use_dom_probe = bool(sel) and (browser_obj is not None or callable(js_executor))

        def _check_once(snap: dict[str, Any]) -> bool:
            exists = bool(snap.get("exists"))
            visible = bool(snap.get("visible"))
            text = str(snap.get("text") or "")
            attrs = snap.get("attributes") if isinstance(snap.get("attributes"), dict) else {}
            if mode == "exists":
                return exists
            if mode == "not_exists":
                return not exists
            if mode == "visible":
                return exists and visible
            if mode == "hidden":
                return (not exists) or (not visible)
            if mode == "text_equals":
                return exists and text == str(expected_value)
            if mode == "text_contains":
                return exists and (str(expected_value) in text)
            # attr_equals
            return exists and str(attrs.get(str(attr_name), "")) == str(expected_value)

        started = time.time()
        deadline = started + max(0.0, float(timeout or 0.0)) if use_dom_probe else started
        snap: dict[str, Any] = {}
        passed = False

        while True:
            snap = _probe_dom_element(browser_obj, sel, js_executor=js_executor) if use_dom_probe else _normalize_element_snapshot(element)
            passed = _check_once(snap)
            if passed or time.time() >= deadline:
                break
            time.sleep(0.1)

        default_msg = f"元素断言失败: expect_mode={mode}, selector={sel!r}, snapshot={snap!r}"
        final_msg = str(message or "").strip() or ("" if passed else default_msg)
        result = {
            "passed": passed,
            "expect_mode": mode,
            "selector": sel,
            "snapshot": snap,
            "elapsed_seconds": round(time.time() - started, 3),
            "message": final_msg,
        }
        if not passed and raise_on_fail:
            raise AssertionError(final_msg)
        return result
