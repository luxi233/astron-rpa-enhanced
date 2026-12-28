"""AI Screen Agent, external AI workflow connectors (Dify/Coze/FastGPT), and Magic Step generator.

Clean-room implementation inspired by modern Agent-Native RPA patterns:
- ``ai_operate_screen``: Vision-language multi-step screen operation loop with
  bounded ``max_steps`` guardrails, safe ``dry_run`` default, and full action trace.
- ``run_dify_workflow_v2`` / ``run_coze_workflow`` / ``run_fastgpt_workflow``:
  Multi-parameter external AI workflow runners with structured JSON outputs.
- ``magic_generate_step``: Natural-language single-step helper that generates and
  AST-validates a safe Python transform or Astron DSL snippet.
"""

from __future__ import annotations

import ast
import base64
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg

_ALLOWED_SCREEN_ACTIONS = frozenset(
    {
        "click",
        "double_click",
        "right_click",
        "type_text",
        "hotkey",
        "scroll",
        "wait",
        "done",
        "abort",
    }
)

_FORBIDDEN_AST_CALLS = frozenset({"eval", "exec", "compile", "__import__", "open"})
_FORBIDDEN_IMPORTS = frozenset({"os", "sys", "subprocess", "shutil", "socket", "ctypes", "importlib", "pathlib"})


def _post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout_sec: float = 30.0,
) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = {"Content-Type": "application/json", "Accept": "application/json", **headers}
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=float(timeout_sec)) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            status = getattr(resp, "status", 200)
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        return {"ok": False, "status_code": exc.code, "error": err_body}
    except Exception as exc:
        return {"ok": False, "status_code": 0, "error": str(exc)}

    try:
        data = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        data = {"raw": raw}
    return {"ok": 200 <= int(status) < 300, "status_code": int(status), "data": data}


def _call_openai_vlm_step(
    base_url: str,
    api_key: str,
    model: str,
    instruction: str,
    step_index: int,
    history: list[dict[str, Any]],
    screenshot_b64: str = "",
    timeout_sec: float = 30.0,
) -> dict[str, Any]:
    system_prompt = (
        "You are a GUI automation agent. Return ONLY a compact JSON object with keys: "
        '{"action": "click|double_click|right_click|type_text|hotkey|scroll|wait|done|abort", '
        '"x": int, "y": int, "text": str, "keys": [str], "delta_y": int, "reason": str}. '
        "Return action='done' as soon as the user instruction is satisfied."
    )
    user_content: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": json.dumps(
                {
                    "instruction": instruction,
                    "step": step_index,
                    "recent_history": history[-5:],
                },
                ensure_ascii=False,
            ),
        }
    ]
    if screenshot_b64:
        user_content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{screenshot_b64}"},
            }
        )

    endpoint = f"{base_url.rstrip('/')}/chat/completions"
    resp = _post_json(
        url=endpoint,
        payload={
            "model": model,
            "temperature": 0.0,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        },
        headers={"Authorization": f"Bearer {api_key}"},
        timeout_sec=timeout_sec,
    )
    if not resp.get("ok"):
        return {"action": "abort", "reason": f"VLM request failed: {resp.get('error', '')}"}
    choices = (resp.get("data") or {}).get("choices") or []
    content = str(((choices[0] if choices else {}).get("message") or {}).get("content") or "").strip()
    if content.startswith("```"):
        lines = [ln for ln in content.splitlines() if not ln.strip().startswith("```")]
        content = "\n".join(lines).strip()
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        return {"action": "abort", "reason": f"Invalid VLM JSON output: {content[:200]}"}
    return parsed if isinstance(parsed, dict) else {"action": "abort", "reason": "Non-dict VLM output"}


def validate_magic_code_ast(code: str) -> dict[str, Any]:
    """Statically verify generated Python code against forbidden imports and dangerous builtins."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return {"safe": False, "errors": [f"SyntaxError at line {exc.lineno}: {exc.msg}"]}

    errors: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in _FORBIDDEN_IMPORTS:
                    errors.append(f"Forbidden import: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root in _FORBIDDEN_IMPORTS:
                errors.append(f"Forbidden import from: {node.module}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _FORBIDDEN_AST_CALLS:
                errors.append(f"Forbidden call: {node.func.id}")
            elif isinstance(node.func, ast.Attribute) and node.func.attr in _FORBIDDEN_AST_CALLS:
                errors.append(f"Forbidden attribute call: {node.func.attr}")
    return {"safe": len(errors) == 0, "errors": errors}


def _capture_live_screenshot_b64() -> str:
    """Capture a fresh PNG screenshot of the live desktop encoded as base64."""
    import io

    try:
        import pyautogui  # type: ignore[import-not-found]

        img = pyautogui.screenshot()
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return ""


def _execute_live_screen_action(action: str, decision: dict[str, Any]) -> bool:
    """Execute a concrete GUI action on the active desktop using pyautogui/pyperclip."""
    import time

    if action == "wait":
        time.sleep(max(0.1, float(decision.get("seconds", 1.0))))
        return True

    try:
        import pyautogui  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError("实时屏幕操作需要安装 pyautogui 依赖，请先安装或开启 dry_run 预览模式。") from exc

    x = decision.get("x")
    y = decision.get("y")
    if action == "click":
        if x is None or y is None:
            raise ValueError("click action requires x and y coordinates")
        pyautogui.click(int(x), int(y))
        return True
    if action == "double_click":
        if x is None or y is None:
            raise ValueError("double_click action requires x and y coordinates")
        pyautogui.doubleClick(int(x), int(y))
        return True
    if action == "right_click":
        if x is None or y is None:
            raise ValueError("right_click action requires x and y coordinates")
        pyautogui.rightClick(int(x), int(y))
        return True
    if action == "type_text":
        text = str(decision.get("text") or "")
        if x is not None and y is not None:
            pyautogui.click(int(x), int(y))
        if any(ord(ch) > 127 for ch in text):
            try:
                import pyperclip  # type: ignore[import-not-found]

                pyperclip.copy(text)
                pyautogui.hotkey("ctrl", "v")
                return True
            except Exception:
                pass
        pyautogui.write(text, interval=0.02)
        return True
    if action == "hotkey":
        keys = [str(k).strip().lower() for k in (decision.get("keys") or []) if str(k).strip()]
        if not keys:
            raise ValueError("hotkey action requires non-empty keys list")
        pyautogui.hotkey(*keys)
        return True
    if action == "scroll":
        delta_y = int(decision.get("delta_y", -300))
        if x is not None and y is not None:
            pyautogui.moveTo(int(x), int(y))
        pyautogui.scroll(delta_y)
        return True
    return False


class ScreenAgent:
    """AI screen operation agent, external AI workflow connectors, and magic step generator."""

    @staticmethod
    @atomicMg.atomic(
        "ScreenAgent",
        inputList=[
            atomicMg.param(
                "instruction",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("max_steps", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("vlm_base_url", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "vlm_api_key",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param("vlm_model", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "screenshot_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "file"}
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "dry_run",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param("timeout_sec", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("agent_result", types="Dict")],
    )
    def ai_operate_screen(
        instruction: str,
        max_steps: int = 8,
        vlm_base_url: str = "",
        vlm_api_key: str = "",
        vlm_model: str = "gpt-4o-mini",
        screenshot_path: str = "",
        dry_run: bool = True,
        timeout_sec: float = 30.0,
        planned_actions: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Run a bounded multi-step AI screen operation loop with action-trace logging."""
        if not instruction.strip():
            raise ValueError("instruction must not be empty")
        step_cap = max(1, min(int(max_steps), 30))

        screenshot_b64 = ""
        if screenshot_path:
            p = Path(screenshot_path)
            if p.is_file():
                screenshot_b64 = base64.b64encode(p.read_bytes()).decode("ascii")

        trace: list[dict[str, Any]] = []
        status = "max_steps_reached"

        for idx in range(1, step_cap + 1):
            step_b64 = screenshot_b64
            if not dry_run and vlm_base_url and vlm_api_key and (idx > 1 or not step_b64):
                live_b64 = _capture_live_screenshot_b64()
                if live_b64:
                    step_b64 = live_b64

            if planned_actions is not None:
                if idx - 1 < len(planned_actions):
                    decision = dict(planned_actions[idx - 1])
                else:
                    decision = {"action": "done", "reason": "Planned action queue exhausted"}
            elif vlm_base_url and vlm_api_key:
                decision = _call_openai_vlm_step(
                    base_url=vlm_base_url,
                    api_key=vlm_api_key,
                    model=vlm_model,
                    instruction=instruction,
                    step_index=idx,
                    history=trace,
                    screenshot_b64=step_b64,
                    timeout_sec=timeout_sec,
                )
            else:
                if not dry_run:
                    decision = {
                        "action": "abort",
                        "reason": "未配置视觉大模型端点 (vlm_base_url / vlm_api_key)，无法执行实时屏幕操作。",
                    }
                else:
                    decision = {
                        "action": "done",
                        "reason": "No VLM endpoint configured; dry-run planning completed.",
                    }

            action = str(decision.get("action") or "abort").strip().lower()
            if action not in _ALLOWED_SCREEN_ACTIONS:
                action = "abort"
                decision["reason"] = f"Disallowed action: {decision.get('action')}"

            executed_ok = False
            exec_error = ""
            if not bool(dry_run) and action not in {"done", "abort"}:
                try:
                    executed_ok = _execute_live_screen_action(action, decision)
                except Exception as exc:
                    exec_error = str(exc)
                    action = "abort"
                    decision["reason"] = f"GUI action execution failed: {exec_error}"

            entry = {
                "step": idx,
                "action": action,
                "x": decision.get("x"),
                "y": decision.get("y"),
                "text": decision.get("text", ""),
                "keys": decision.get("keys", []),
                "reason": str(decision.get("reason") or ""),
                "executed": executed_ok,
            }
            if exec_error:
                entry["error"] = exec_error
            trace.append(entry)

            if action == "done":
                status = "completed"
                break
            if action == "abort":
                status = "aborted"
                break

        return {
            "ok": status == "completed",
            "status": status,
            "instruction": instruction,
            "dry_run": bool(dry_run),
            "steps_taken": len(trace),
            "max_steps": step_cap,
            "trace": trace,
        }

    @staticmethod
    @atomicMg.atomic(
        "ScreenAgent",
        inputList=[
            atomicMg.param("api_key", types="Str", formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value)),
            atomicMg.param("inputs", types="Dict"),
            atomicMg.param("user", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("base_url", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "response_mode",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="阻塞等待 (blocking)", value="blocking"),
                    AtomicOption(label="流式响应 (streaming)", value="streaming"),
                ],
            ),
            atomicMg.param("timeout_sec", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("workflow_result", types="Dict")],
    )
    def run_dify_workflow_v2(
        api_key: str,
        inputs: dict[str, Any],
        user: str = "astron-rpa",
        base_url: str = "https://api.dify.ai/v1",
        response_mode: str = "blocking",
        timeout_sec: float = 60.0,
    ) -> dict[str, Any]:
        """Execute a published Dify Workflow with full multi-key ``inputs`` dict support."""
        if not api_key.strip():
            raise ValueError("api_key is required")
        endpoint = f"{base_url.rstrip('/')}/workflows/run"
        resp = _post_json(
            url=endpoint,
            payload={
                "inputs": dict(inputs or {}),
                "response_mode": response_mode,
                "user": user,
            },
            headers={"Authorization": f"Bearer {api_key}"},
            timeout_sec=timeout_sec,
        )
        if not resp.get("ok"):
            return {
                "ok": False,
                "provider": "dify",
                "status_code": resp.get("status_code", 0),
                "error": resp.get("error", ""),
            }
        body = resp.get("data") or {}
        inner = body.get("data") if isinstance(body.get("data"), dict) else body
        return {
            "ok": True,
            "provider": "dify",
            "workflow_run_id": body.get("workflow_run_id") or inner.get("id", ""),
            "task_id": body.get("task_id", ""),
            "status": inner.get("status", "succeeded"),
            "outputs": inner.get("outputs", {}),
            "elapsed_time": inner.get("elapsed_time", 0.0),
            "total_tokens": inner.get("total_tokens", 0),
        }

    @staticmethod
    @atomicMg.atomic(
        "ScreenAgent",
        inputList=[
            atomicMg.param("api_token", types="Str", formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value)),
            atomicMg.param("workflow_id", types="Str"),
            atomicMg.param("parameters", types="Dict", required=False),
            atomicMg.param("bot_id", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("base_url", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "is_async",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param("timeout_sec", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("workflow_result", types="Dict")],
    )
    def run_coze_workflow(
        api_token: str,
        workflow_id: str,
        parameters: dict[str, Any] | None = None,
        bot_id: str = "",
        base_url: str = "https://api.coze.cn",
        is_async: bool = False,
        timeout_sec: float = 60.0,
    ) -> dict[str, Any]:
        """Execute a published Coze Workflow via Coze OpenAPI v1."""
        if not api_token.strip() or not workflow_id.strip():
            raise ValueError("api_token and workflow_id are required")
        endpoint = f"{base_url.rstrip('/')}/v1/workflow/run"
        payload: dict[str, Any] = {
            "workflow_id": workflow_id,
            "parameters": dict(parameters or {}),
            "is_async": bool(is_async),
        }
        if bot_id:
            payload["bot_id"] = bot_id
        resp = _post_json(
            url=endpoint,
            payload=payload,
            headers={"Authorization": f"Bearer {api_token}"},
            timeout_sec=timeout_sec,
        )
        if not resp.get("ok"):
            return {
                "ok": False,
                "provider": "coze",
                "status_code": resp.get("status_code", 0),
                "error": resp.get("error", ""),
            }
        body = resp.get("data") or {}
        raw_out = body.get("data", {})
        if isinstance(raw_out, str):
            try:
                parsed_out = json.loads(raw_out)
            except json.JSONDecodeError:
                parsed_out = {"text": raw_out}
        else:
            parsed_out = raw_out
        return {
            "ok": int(body.get("code", 0)) == 0,
            "provider": "coze",
            "code": body.get("code", 0),
            "msg": body.get("msg", ""),
            "execute_id": body.get("execute_id", ""),
            "outputs": parsed_out,
        }

    @staticmethod
    @atomicMg.atomic(
        "ScreenAgent",
        inputList=[
            atomicMg.param("api_key", types="Str", formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value)),
            atomicMg.param(
                "prompt",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("variables", types="Dict", required=False),
            atomicMg.param("base_url", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("chat_id", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("timeout_sec", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("workflow_result", types="Dict")],
    )
    def run_fastgpt_workflow(
        api_key: str,
        prompt: str,
        variables: dict[str, Any] | None = None,
        base_url: str = "https://api.fastgpt.in/api",
        chat_id: str = "",
        timeout_sec: float = 60.0,
    ) -> dict[str, Any]:
        """Execute a FastGPT / OpenAI-compatible workflow with structured ``variables``."""
        if not api_key.strip():
            raise ValueError("api_key is required")
        endpoint = f"{base_url.rstrip('/')}/v1/chat/completions"
        payload: dict[str, Any] = {
            "stream": False,
            "detail": True,
            "variables": dict(variables or {}),
            "messages": [{"role": "user", "content": prompt}],
        }
        if chat_id:
            payload["chatId"] = chat_id
        resp = _post_json(
            url=endpoint,
            payload=payload,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout_sec=timeout_sec,
        )
        if not resp.get("ok"):
            return {
                "ok": False,
                "provider": "fastgpt",
                "status_code": resp.get("status_code", 0),
                "error": resp.get("error", ""),
            }
        body = resp.get("data") or {}
        choices = body.get("choices") or []
        answer = str(((choices[0] if choices else {}).get("message") or {}).get("content") or "")
        return {
            "ok": True,
            "provider": "fastgpt",
            "answer": answer,
            "usage": body.get("usage", {}),
            "response_data": body.get("responseData", []),
        }

    @staticmethod
    @atomicMg.atomic(
        "ScreenAgent",
        inputList=[
            atomicMg.param(
                "description",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("input_schema", types="Dict", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "custom_code",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param("engine", types="Any", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("model", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("magic_step", types="Dict")],
    )
    def magic_generate_step(
        description: str,
        input_schema: dict[str, Any] | None = None,
        custom_code: str = "",
        engine: Any = None,
        model: str = "",
        _llm_caller: Any = None,
    ) -> dict[str, Any]:
        """Generate (via LLM when configured, with deterministic offline fallback) and AST-validate a Magic Step."""
        desc = description.strip()
        if not desc:
            raise ValueError("description must not be empty")

        code = ""
        template_used = "generic_transform"
        if custom_code.strip():
            code = custom_code.strip()
            template_used = "custom"
        else:
            # Attempt real LLM code synthesis via AIOps engine / local gateway
            try:
                from astronverse.ai.ai_ops import _invoke_llm_text

                sys_prompt = (
                    "You are an expert Python RPA engineer. Write ONLY clean, safe Python 3 code defining "
                    "`def magic_step(...):` that fulfills the user's requirement. "
                    "Do NOT import os, sys, subprocess, shutil, socket, ctypes, importlib, or pathlib. "
                    "Do NOT call eval, exec, compile, __import__, or open. Return ONLY code without markdown fences."
                )
                user_prompt = json.dumps(
                    {"description": desc, "input_schema": input_schema or {}},
                    ensure_ascii=False,
                )
                llm_out = _invoke_llm_text(
                    sys_prompt,
                    user_prompt,
                    engine=engine,
                    model=model,
                    _llm_caller=_llm_caller,
                )
                if llm_out and llm_out.strip():
                    cleaned = llm_out.strip()
                    if cleaned.startswith("```"):
                        lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("```")]
                        cleaned = "\n".join(lines).strip()
                    code = cleaned
                    template_used = "llm_generated"
            except Exception:
                pass

        if not code:
            if any(k in desc.lower() for k in ("去重", "dedup", "unique")):
                code = (
                    "def magic_step(items: list) -> list:\n"
                    "    seen = set()\n"
                    "    result = []\n"
                    "    for item in items:\n"
                    "        key = str(item)\n"
                    "        if key not in seen:\n"
                    "            seen.add(key)\n"
                    "            result.append(item)\n"
                    "    return result\n"
                )
                template_used = "deduplicate_list"
            elif any(k in desc.lower() for k in ("日期", "date", "时间", "format")):
                code = (
                    "import datetime\n\n"
                    "def magic_step(date_str: str, out_fmt: str = '%Y-%m-%d') -> str:\n"
                    "    cleaned = date_str.strip().replace('/', '-').replace('.', '-')\n"
                    "    dt = datetime.datetime.fromisoformat(cleaned)\n"
                    "    return dt.strftime(out_fmt)\n"
                )
                template_used = "normalize_date"
            elif any(k in desc.lower() for k in ("正则", "regex", "提取", "extract")):
                code = (
                    "import re\n\n"
                    "def magic_step(text: str, pattern: str) -> list[str]:\n"
                    "    return re.findall(pattern, text or '')\n"
                )
                template_used = "regex_extract"
            else:
                params = ", ".join(f"{k}=None" for k in (input_schema or {"data": "any"}))
                code = (
                    f"def magic_step({params}):\n    # {desc}\n    return {next(iter(input_schema or {'data': 'any'}))}\n"
                )
                template_used = "generic_transform"

        validation = validate_magic_code_ast(code)
        return {
            "ok": validation["safe"],
            "description": desc,
            "template": template_used,
            "code": code,
            "safety_check": validation,
        }

    @staticmethod
    @atomicMg.atomic(
        "ScreenAgent",
        inputList=[
            atomicMg.param("dropdown_label", types="Str"),
            atomicMg.param("option_text", types="Str"),
            atomicMg.param("options", types="List", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("vlm_base_url", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "vlm_api_key",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param("vlm_model", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "screenshot_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "file"}
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "dry_run",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("select_result", types="Dict")],
    )
    def ai_select_dropdown(
        dropdown_label: str,
        option_text: str,
        options: list[str] | None = None,
        vlm_base_url: str = "",
        vlm_api_key: str = "",
        vlm_model: str = "gpt-4o-mini",
        screenshot_path: str = "",
        dry_run: bool = True,
        _selector: Any = None,
    ) -> dict[str, Any]:
        """AI-assisted dropdown selection matching Yingdao's '选择下拉选项(AI)'."""
        label = dropdown_label.strip()
        target = option_text.strip()
        if not label or not target:
            raise ValueError("dropdown_label and option_text must not be empty")

        if callable(_selector):
            chosen = _selector(label, target, list(options or []))
            return {
                "ok": True,
                "dropdown_label": label,
                "selected_option": str(chosen),
                "matched": True,
                "dry_run": bool(dry_run),
                "mode": "custom_selector",
            }

        cand_list = [str(item) for item in (options or []) if str(item).strip()]
        if cand_list:
            matched_opt = next((c for c in cand_list if c == target), None)
            if matched_opt is None:
                matched_opt = next((c for c in cand_list if target.lower() in c.lower()), None)
            return {
                "ok": matched_opt is not None,
                "dropdown_label": label,
                "selected_option": matched_opt or "",
                "matched": matched_opt is not None,
                "candidates": cand_list,
                "dry_run": bool(dry_run),
                "mode": "option_match",
            }

        plan = ScreenAgent.ai_operate_screen(
            instruction=f"Open dropdown '{label}' and select option '{target}'",
            max_steps=4,
            vlm_base_url=vlm_base_url,
            vlm_api_key=vlm_api_key,
            vlm_model=vlm_model,
            screenshot_path=screenshot_path,
            dry_run=dry_run,
        )
        return {
            "ok": bool(plan.get("ok")),
            "dropdown_label": label,
            "selected_option": target if plan.get("ok") else "",
            "matched": bool(plan.get("ok")),
            "dry_run": bool(dry_run),
            "mode": "screen_agent",
            "trace": plan.get("trace", []),
        }

    @staticmethod
    @atomicMg.atomic(
        "ScreenAgent",
        inputList=[
            atomicMg.param(
                "condition",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param(
                "screen_text",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("vlm_base_url", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "vlm_api_key",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param("vlm_model", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "screenshot_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "file"}
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("condition_result", types="Dict")],
    )
    def ai_screen_condition(
        condition: str,
        screen_text: str = "",
        vlm_base_url: str = "",
        vlm_api_key: str = "",
        vlm_model: str = "gpt-4o-mini",
        screenshot_path: str = "",
        _evaluator: Any = None,
    ) -> dict[str, Any]:
        """Evaluate a natural-language screen condition matching Yingdao's 'IF 屏幕满足条件(AI)'."""
        cond = condition.strip()
        if not cond:
            raise ValueError("condition must not be empty")

        if callable(_evaluator):
            raw = _evaluator(cond, screen_text, screenshot_path)
            if isinstance(raw, dict):
                return {
                    "ok": True,
                    "satisfied": bool(raw.get("satisfied")),
                    "confidence": float(raw.get("confidence", 1.0)),
                    "reason": str(raw.get("reason", "")),
                    "mode": "custom_evaluator",
                }
            return {
                "ok": True,
                "satisfied": bool(raw),
                "confidence": 1.0,
                "reason": "Evaluated by custom evaluator",
                "mode": "custom_evaluator",
            }

        if vlm_base_url and vlm_api_key:
            screenshot_b64 = ""
            if screenshot_path and Path(screenshot_path).is_file():
                screenshot_b64 = base64.b64encode(Path(screenshot_path).read_bytes()).decode("ascii")
            decision = _call_openai_vlm_step(
                base_url=vlm_base_url,
                api_key=vlm_api_key,
                model=vlm_model,
                instruction=f"Check if screen satisfies condition: {cond}. Return action='done' if true else 'abort'.",
                step_index=1,
                history=[],
                screenshot_b64=screenshot_b64,
            )
            satisfied = str(decision.get("action", "")).lower() == "done"
            return {
                "ok": True,
                "satisfied": satisfied,
                "confidence": 0.9 if satisfied else 0.8,
                "reason": str(decision.get("reason", "")),
                "mode": "vlm",
            }

        # Deterministic offline heuristic against screen_text
        haystack = screen_text.lower()
        negated = any(neg in cond for neg in ("不存在", "不包含", "未出现", "not ", "no "))
        tokens = [
            tok.strip(" '\"“”‘’()（）")
            for tok in cond.replace("包含", " ").replace("出现", " ").replace("不存在", " ").split()
            if len(tok.strip(" '\"“”‘’()（）")) >= 2
        ]
        hit = any(tok.lower() in haystack for tok in tokens) if tokens else (cond.lower() in haystack)
        satisfied = (not hit) if negated else hit
        return {
            "ok": True,
            "satisfied": satisfied,
            "confidence": 0.85 if tokens else 0.5,
            "reason": "Matched against screen_text" if satisfied else "Condition not met in screen_text",
            "mode": "offline_heuristic",
        }

    @staticmethod
    @atomicMg.atomic(
        "ScreenAgent",
        inputList=[
            atomicMg.param(
                "instruction",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("fields", types="List", required=False),
            atomicMg.param(
                "screen_text",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("vlm_base_url", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "vlm_api_key",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param("vlm_model", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "screenshot_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "file"}
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("extracted_data", types="Dict")],
    )
    def ai_extract_screen_data(
        instruction: str,
        fields: list[str] | None = None,
        screen_text: str = "",
        vlm_base_url: str = "",
        vlm_api_key: str = "",
        vlm_model: str = "gpt-4o-mini",
        screenshot_path: str = "",
        _extractor: Any = None,
    ) -> dict[str, Any]:
        """Extract structured data from the screen matching Yingdao's '提取屏幕数据(AI)'."""
        inst = instruction.strip()
        if not inst:
            raise ValueError("instruction must not be empty")

        if callable(_extractor):
            data = _extractor(inst, list(fields or []), screen_text, screenshot_path)
            return {"ok": True, "instruction": inst, "data": data, "mode": "custom_extractor"}

        if vlm_base_url and vlm_api_key:
            screenshot_b64 = ""
            if screenshot_path and Path(screenshot_path).is_file():
                screenshot_b64 = base64.b64encode(Path(screenshot_path).read_bytes()).decode("ascii")
            elif not screen_text.strip():
                screenshot_b64 = _capture_live_screenshot_b64()
            user_content: list[dict[str, Any]] = [
                {
                    "type": "text",
                    "text": json.dumps(
                        {
                            "instruction": inst,
                            "fields": list(fields or []),
                            "screen_text": screen_text,
                        },
                        ensure_ascii=False,
                    ),
                }
            ]
            if screenshot_b64:
                user_content.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{screenshot_b64}"},
                    }
                )
            resp = _post_json(
                url=f"{vlm_base_url.rstrip('/')}/chat/completions",
                payload={
                    "model": vlm_model,
                    "temperature": 0.0,
                    "messages": [
                        {"role": "system", "content": "Extract the requested fields as a JSON object."},
                        {"role": "user", "content": user_content},
                    ],
                },
                headers={"Authorization": f"Bearer {vlm_api_key}"},
            )
            if resp.get("ok"):
                choices = (resp.get("data") or {}).get("choices") or []
                raw = str(((choices[0] if choices else {}).get("message") or {}).get("content") or "").strip()
                try:
                    parsed = json.loads(raw)
                except json.JSONDecodeError:
                    parsed = {"raw": raw}
                return {"ok": True, "instruction": inst, "data": parsed, "mode": "vlm"}

        # Deterministic offline key:value extraction from screen_text
        extracted: dict[str, str] = {}
        lines = [ln.strip() for ln in screen_text.splitlines() if ln.strip()]
        target_fields = [str(f).strip() for f in (fields or []) if str(f).strip()]
        for ln in lines:
            for sep in ("：", ":"):
                if sep in ln:
                    k, v = ln.split(sep, 1)
                    key = k.strip()
                    val = v.strip()
                    if not target_fields or key in target_fields:
                        extracted[key] = val
                    break
        return {
            "ok": True,
            "instruction": inst,
            "data": extracted,
            "field_count": len(extracted),
            "mode": "offline_kv",
        }

    @staticmethod
    @atomicMg.atomic(
        "ScreenAgent",
        inputList=[
            atomicMg.param("form_data", types="Dict"),
            atomicMg.param("submit_label", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("vlm_base_url", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "vlm_api_key",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param("vlm_model", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "screenshot_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "file"}
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "dry_run",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("fill_result", types="Dict")],
    )
    def ai_fill_form(
        form_data: dict[str, Any],
        submit_label: str = "",
        vlm_base_url: str = "",
        vlm_api_key: str = "",
        vlm_model: str = "gpt-4o-mini",
        screenshot_path: str = "",
        dry_run: bool = True,
        _field_filler: Any = None,
    ) -> dict[str, Any]:
        """Fill a multi-field form with AI assistance matching Yingdao's '填写表单(AI)'."""
        if not isinstance(form_data, dict) or not form_data:
            raise ValueError("form_data must be a non-empty dict")

        if not dry_run and not callable(_field_filler):
            if vlm_base_url and vlm_api_key:
                fields_desc = ", ".join(f"{k}={v}" for k, v in form_data.items())
                inst = f"Fill the form fields: {fields_desc}"
                if submit_label.strip():
                    inst += f", then click '{submit_label.strip()}'"
                plan = ScreenAgent.ai_operate_screen(
                    instruction=inst,
                    max_steps=max(4, len(form_data) * 2 + 2),
                    vlm_base_url=vlm_base_url,
                    vlm_api_key=vlm_api_key,
                    vlm_model=vlm_model,
                    screenshot_path=screenshot_path,
                    dry_run=False,
                )
                return {
                    "ok": bool(plan.get("ok")),
                    "filled_count": len(form_data) if plan.get("ok") else 0,
                    "fields": [{"field": str(k), "value": v, "executed": bool(plan.get("ok"))} for k, v in form_data.items()],
                    "submit_label": submit_label.strip(),
                    "submitted": bool(submit_label.strip() and plan.get("ok")),
                    "dry_run": False,
                    "vlm_configured": True,
                    "vlm_model": vlm_model,
                    "has_screenshot": bool(screenshot_path and Path(screenshot_path).is_file()),
                    "trace": plan.get("trace", []),
                }
            return {
                "ok": False,
                "error": "未配置视觉大模型端点 (vlm_base_url / vlm_api_key)，无法执行实时表单填写。",
                "filled_count": 0,
                "fields": [{"field": str(k), "value": v, "executed": False} for k, v in form_data.items()],
                "submit_label": submit_label.strip(),
                "submitted": False,
                "dry_run": False,
                "vlm_configured": False,
                "vlm_model": vlm_model,
                "has_screenshot": bool(screenshot_path and Path(screenshot_path).is_file()),
            }

        filled_fields: list[dict[str, Any]] = []
        for field_name, field_value in form_data.items():
            executed = False
            if callable(_field_filler) and not dry_run:
                executed = bool(_field_filler(str(field_name), field_value))
            elif callable(_field_filler) and dry_run:
                _field_filler(str(field_name), field_value)
            filled_fields.append(
                {
                    "field": str(field_name),
                    "value": field_value,
                    "executed": executed,
                }
            )

        submitted = False
        if submit_label.strip() and not dry_run and callable(_field_filler):
            submitted = bool(_field_filler("__submit__", submit_label.strip()))

        return {
            "ok": True,
            "filled_count": len(filled_fields),
            "fields": filled_fields,
            "submit_label": submit_label.strip(),
            "submitted": submitted,
            "dry_run": bool(dry_run),
            "vlm_configured": bool(vlm_base_url and vlm_api_key),
            "vlm_model": vlm_model,
            "has_screenshot": bool(screenshot_path and Path(screenshot_path).is_file()),
        }
