"""动态调用指令集（动态调用模块、动态调用子流程、动态调用自定义指令）。

包含 3 条原子指令：
1. DynamicInvoke.call_module         — 动态调用模块
2. DynamicInvoke.call_subflow        — 动态调用子流程
3. DynamicInvoke.call_custom_command — 动态调用自定义指令
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import json
import sys
import uuid
from pathlib import Path
from typing import Any, Callable

from astronverse.actionlib.atomic import atomicMg

_SUBFLOW_REGISTRY: dict[str, Callable[..., Any]] = {}
_CUSTOM_COMMAND_REGISTRY: dict[str, Callable[..., Any]] = {}


def _parse_args(args: Any) -> list[Any]:
    if args is None or args == "":
        return []
    if isinstance(args, (list, tuple)):
        return list(args)
    if isinstance(args, str):
        parsed = json.loads(args)
        if not isinstance(parsed, list):
            raise ValueError("args JSON 必须是数组类型")
        return parsed
    raise ValueError(f"不支持的 args 类型: {type(args).__name__}")


def _parse_kwargs(kwargs: Any) -> dict[str, Any]:
    if kwargs is None or kwargs == "":
        return {}
    if isinstance(kwargs, dict):
        return dict(kwargs)
    if isinstance(kwargs, str):
        parsed = json.loads(kwargs)
        if not isinstance(parsed, dict):
            raise ValueError("kwargs/params JSON 必须是对象类型")
        return parsed
    raise ValueError(f"不支持的 kwargs/params 类型: {type(kwargs).__name__}")


def _load_module_from_target(target: str, reload_module: bool = False, search_dirs: list[str] | None = None) -> Any:
    raw = str(target or "").strip()
    if not raw:
        raise ValueError("模块名称或文件路径不能为空")

    added_paths: list[str] = []
    for d in search_dirs or []:
        ds = str(d or "").strip()
        if ds and ds not in sys.path:
            sys.path.insert(0, ds)
            added_paths.append(ds)

    try:
        p = Path(raw).expanduser()
        if raw.endswith(".py") or p.is_file():
            if not p.is_file():
                raise FileNotFoundError(f"Python 模块文件不存在: {raw}")
            mod_name = f"_astron_dyn_{p.stem}_{uuid.uuid4().hex[:8]}"
            spec = importlib.util.spec_from_file_location(mod_name, str(p.resolve()))
            if spec is None or spec.loader is None:
                raise ImportError(f"无法为文件创建模块规范: {raw}")
            module = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = module
            spec.loader.exec_module(module)
            return module

        module = importlib.import_module(raw)
        if reload_module:
            module = importlib.reload(module)
        return module
    finally:
        for ds in added_paths:
            if ds in sys.path:
                sys.path.remove(ds)


def _resolve_dotted_attr(obj: Any, attr_path: str) -> Any:
    cur = obj
    for part in str(attr_path or "").strip().split("."):
        if not part:
            continue
        if not hasattr(cur, part):
            raise AttributeError(f"在对象 {cur!r} 上未找到属性/方法: {attr_path}")
        cur = getattr(cur, part)
    return cur


def _invoke_flexible(fn: Callable[..., Any], pos_args: list[Any], kw_args: dict[str, Any]) -> Any:
    """兼容标准 (**kwargs) 与单参数 dict (如 def main(args)) 两种子流程签名。"""
    if pos_args or not kw_args:
        return fn(*pos_args, **kw_args)
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(**kw_args)

    params = list(sig.parameters.values())
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
    if has_var_kw:
        return fn(**kw_args)

    param_names = {p.name for p in params}
    if all(k in param_names for k in kw_args):
        return fn(**kw_args)

    # 若函数仅接收 1 个位置参数（常见于子流程 def main(args)），自动将 dict 整体传入
    positional = [
        p for p in params if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if len(positional) == 1:
        return fn(kw_args)

    return fn(**kw_args)


class DynamicInvoke:
    """动态调用指令集。"""

    @staticmethod
    def register_subflow(name: str, handler: Callable[..., Any]) -> None:
        """在运行时注册可供动态调用的子流程处理函数。"""
        key = str(name or "").strip()
        if not key or not callable(handler):
            raise ValueError("name 不能为空且 handler 必须可调用")
        _SUBFLOW_REGISTRY[key] = handler

    @staticmethod
    def register_custom_command(name: str, handler: Callable[..., Any]) -> None:
        """在运行时注册可供动态调用的自定义指令函数。"""
        key = str(name or "").strip()
        if not key or not callable(handler):
            raise ValueError("name 不能为空且 handler 必须可调用")
        _CUSTOM_COMMAND_REGISTRY[key] = handler

    @staticmethod
    @atomicMg.atomic(
        "DynamicInvoke",
        inputList=[
            atomicMg.param("module_target", types="Str"),
            atomicMg.param("func_name", types="Str", required=False),
            atomicMg.param("args", types="Any", required=False),
            atomicMg.param("kwargs", types="Any", required=False),
            atomicMg.param("reload_module", types="Bool", required=False),
            atomicMg.param("search_dirs", types="List", required=False),
        ],
        outputList=[atomicMg.param("call_result", types="Any")],
    )
    def call_module(
        module_target: str,
        func_name: str = "main",
        args: Any = None,
        kwargs: Any = None,
        reload_module: bool = False,
        search_dirs: list[str] | None = None,
    ) -> Any:
        """动态加载指定 Python 模块或 .py 文件并调用其中的函数或类方法。"""
        module = _load_module_from_target(module_target, reload_module=reload_module, search_dirs=search_dirs)
        fname = str(func_name or "main").strip() or "main"
        fn = _resolve_dotted_attr(module, fname)
        if not callable(fn):
            raise TypeError(f"目标 {module_target}.{fname} 不可调用")
        return _invoke_flexible(fn, _parse_args(args), _parse_kwargs(kwargs))

    @staticmethod
    @atomicMg.atomic(
        "DynamicInvoke",
        inputList=[
            atomicMg.param("flow_name", types="Str"),
            atomicMg.param("inputs", types="Any", required=False),
            atomicMg.param("flow_dir", types="Str", required=False),
            atomicMg.param("entry_func", types="Str", required=False),
            atomicMg.param("reload_module", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("flow_result", types="Any")],
    )
    def call_subflow(
        flow_name: str,
        inputs: Any = None,
        flow_dir: str = "",
        entry_func: str = "main",
        reload_module: bool = False,
        flow_registry: dict[str, Callable[..., Any]] | None = None,
    ) -> Any:
        """根据子流程名称或路径在运行时动态调度并执行子流程。"""
        name = str(flow_name or "").strip()
        if not name:
            raise ValueError("flow_name 不能为空")

        kw = _parse_kwargs(inputs)
        entry = str(entry_func or "main").strip() or "main"

        # 1. 优先查显式 registry 与全局注册表
        if isinstance(flow_registry, dict) and name in flow_registry:
            return _invoke_flexible(flow_registry[name], [], kw)
        if name in _SUBFLOW_REGISTRY:
            return _invoke_flexible(_SUBFLOW_REGISTRY[name], [], kw)

        # 2. 若提供了 flow_dir，按 <flow_dir>/<flow_name>.py 查找
        fdir = str(flow_dir or "").strip()
        if fdir:
            candidate = Path(fdir).expanduser() / (name if name.endswith(".py") else f"{name}.py")
            if candidate.is_file():
                mod = _load_module_from_target(str(candidate), reload_module=reload_module)
                fn = _resolve_dotted_attr(mod, entry)
                if not callable(fn):
                    raise TypeError(f"子流程入口 {candidate}:{entry} 不可调用")
                return _invoke_flexible(fn, [], kw)

        # 3. 退回到直接按文件路径或模块名加载
        mod = _load_module_from_target(name, reload_module=reload_module, search_dirs=[fdir] if fdir else None)
        fn = _resolve_dotted_attr(mod, entry)
        if not callable(fn):
            raise TypeError(f"子流程入口 {name}.{entry} 不可调用")
        return _invoke_flexible(fn, [], kw)

    @staticmethod
    @atomicMg.atomic(
        "DynamicInvoke",
        inputList=[
            atomicMg.param("command_name", types="Str"),
            atomicMg.param("params", types="Any", required=False),
            atomicMg.param("args", types="Any", required=False),
            atomicMg.param("module_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("command_result", types="Any")],
    )
    def call_custom_command(
        command_name: str,
        params: Any = None,
        args: Any = None,
        module_path: str = "",
        command_registry: dict[str, Callable[..., Any]] | None = None,
    ) -> Any:
        """按指令名称动态调用自定义指令（支持注册表、module:attr 语法或 module_path + command_name）。"""
        cname = str(command_name or "").strip()
        if not cname:
            raise ValueError("command_name 不能为空")

        pos = _parse_args(args)
        kw = _parse_kwargs(params)

        # 1. 显式注册表或全局自定义指令表
        if isinstance(command_registry, dict) and cname in command_registry:
            return _invoke_flexible(command_registry[cname], pos, kw)
        if cname in _CUSTOM_COMMAND_REGISTRY:
            return _invoke_flexible(_CUSTOM_COMMAND_REGISTRY[cname], pos, kw)

        # 2. 支持 "module.path:ClassName.method" 写法
        mpath = str(module_path or "").strip()
        attr_name = cname
        if ":" in cname and not mpath:
            mpath, attr_name = cname.split(":", 1)
            mpath, attr_name = mpath.strip(), attr_name.strip()

        if mpath:
            mod = _load_module_from_target(mpath)
            fn = _resolve_dotted_attr(mod, attr_name)
            if not callable(fn):
                raise TypeError(f"自定义指令 {mpath}:{attr_name} 不可调用")
            return _invoke_flexible(fn, pos, kw)

        raise LookupError(f"未找到自定义指令: {cname}（请先注册或指定 module_path）")
