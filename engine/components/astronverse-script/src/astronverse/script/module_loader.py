"""引入指定应用/指定路径 Python 模块指令集（PythonModuleLoader）。

提供 2 个原子指令：
1. 引入指定应用Python模块（import_app_module）
2. 引入指定路径Python模块（import_path_module）
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import types
from typing import Any

from astronverse.actionlib.atomic import atomicMg


def _sanitize_ident(name: str) -> str:
    cleaned = re.sub(r"[^0-9a-zA-Z_]", "_", str(name or "").strip())
    if not cleaned:
        return "dynamic_module"
    if cleaned[0].isdigit():
        cleaned = f"m_{cleaned}"
    return cleaned


def _resolve_app_dir(app_name: str, apps_root_dir: str = "") -> Path:
    target = str(app_name or "").strip()
    if not target:
        raise ValueError("app_name 不能为空")

    # 允许直接传入应用目录路径
    direct = Path(target).expanduser()
    if direct.is_dir():
        return direct.resolve()

    search_roots: list[Path] = []
    if str(apps_root_dir or "").strip():
        search_roots.append(Path(str(apps_root_dir).strip()).expanduser())
    env_root = os.environ.get("ASTRON_APPS_DIR", "").strip()
    if env_root:
        search_roots.append(Path(env_root).expanduser())
    cwd = Path.cwd()
    search_roots.extend([cwd / "apps", cwd])

    seen: set[str] = set()
    for root in search_roots:
        if not root.exists() or not root.is_dir():
            continue
        rkey = str(root.resolve())
        if rkey in seen:
            continue
        seen.add(rkey)

        # 1. 精确目录名匹配
        exact = root / target
        if exact.is_dir():
            return exact.resolve()

        # 2. 大小写不敏感目录名或 manifest/app.json/package.json 元数据匹配
        for child in sorted(root.iterdir()):
            if not child.is_dir():
                continue
            if child.name.lower() == target.lower():
                return child.resolve()
            for meta_file in ("app.json", "manifest.json", "package.json"):
                mp = child / meta_file
                if mp.is_file():
                    try:
                        info = json.loads(mp.read_text(encoding="utf-8"))
                        if isinstance(info, dict):
                            for k in ("name", "app_name", "appName", "id", "app_id", "appId"):
                                if str(info.get(k, "")).strip().lower() == target.lower():
                                    return child.resolve()
                    except Exception:
                        pass

    raise FileNotFoundError(f"未找到指定应用目录: {target}")


def _resolve_module_in_app(app_dir: Path, module_name: str) -> Path:
    raw = str(module_name or "").strip()
    if not raw:
        raise ValueError("module_name 不能为空")

    rel = raw[:-3] if raw.endswith(".py") else raw
    rel_parts = [p for p in re.split(r"[./\\]+", rel) if p]
    if not rel_parts:
        raise ValueError(f"无效的模块名: {module_name!r}")

    rel_path = Path(*rel_parts)
    candidate_bases = [app_dir, app_dir / "src", app_dir / "modules", app_dir / "python"]
    for base in candidate_bases:
        py_file = base / f"{rel_path}.py"
        if py_file.is_file():
            return py_file.resolve()
        pkg_dir = base / rel_path
        if pkg_dir.is_dir() and (pkg_dir / "__init__.py").is_file():
            return pkg_dir.resolve()

    raise FileNotFoundError(f"在应用目录 {app_dir} 中未找到 Python 模块: {module_name}")


def _invoke_if_requested(
    mod: types.ModuleType,
    call_function: str = "",
    func_args: list[Any] | None = None,
    func_kwargs: dict[str, Any] | None = None,
) -> Any:
    fn_name = str(call_function or "").strip()
    if not fn_name:
        return mod
    fn = getattr(mod, fn_name, None)
    if not callable(fn):
        raise AttributeError(f"模块 {mod.__name__} 中不存在可调用对象: {fn_name}")
    args = list(func_args) if isinstance(func_args, (list, tuple)) else ([] if func_args is None else [func_args])
    kwargs = dict(func_kwargs) if isinstance(func_kwargs, dict) else {}
    return fn(*args, **kwargs)


class PythonModuleLoader:
    """引入指定应用与指定路径的 Python 模块。"""

    @staticmethod
    @atomicMg.atomic(
        "PythonModuleLoader",
        inputList=[
            atomicMg.param("file_path", types="Str"),
            atomicMg.param("module_name", types="Str", required=False),
            atomicMg.param("add_to_sys_path", types="Bool", required=False),
            atomicMg.param("reload_if_loaded", types="Bool", required=False),
            atomicMg.param("call_function", types="Str", required=False),
            atomicMg.param("func_args", types="List", required=False),
            atomicMg.param("func_kwargs", types="Dict", required=False),
        ],
        outputList=[atomicMg.param("module_result", types="Any")],
    )
    def import_path_module(
        file_path: str,
        module_name: str = "",
        add_to_sys_path: bool = True,
        reload_if_loaded: bool = True,
        call_function: str = "",
        func_args: list[Any] | None = None,
        func_kwargs: dict[str, Any] | None = None,
    ) -> Any:
        """引入指定路径Python模块：动态加载本地 .py 文件或包目录，可选立即调用指定函数。"""
        raw_path = str(file_path or "").strip()
        if not raw_path:
            raise ValueError("file_path 不能为空")
        target = Path(raw_path).expanduser().resolve()
        if not target.exists():
            raise FileNotFoundError(f"指定的 Python 模块路径不存在: {target}")

        is_pkg = False
        if target.is_dir():
            init_file = target / "__init__.py"
            if not init_file.is_file():
                raise FileNotFoundError(f"目录缺少 __init__.py，无法作为 Python 包导入: {target}")
            load_file = init_file
            parent_dir = str(target.parent)
            default_name = _sanitize_ident(target.name)
            is_pkg = True
        else:
            if target.suffix.lower() != ".py":
                raise ValueError(f"仅支持导入 .py 文件或 Python 包目录，当前文件: {target.name}")
            load_file = target
            parent_dir = str(target.parent)
            default_name = _sanitize_ident(target.stem)

        mod_name = str(module_name or "").strip() or default_name

        if add_to_sys_path and parent_dir not in sys.path:
            sys.path.insert(0, parent_dir)

        if not reload_if_loaded and mod_name in sys.modules:
            mod = sys.modules[mod_name]
            return _invoke_if_requested(mod, call_function, func_args, func_kwargs)

        spec = importlib.util.spec_from_file_location(
            mod_name,
            str(load_file),
            submodule_search_locations=[str(target)] if is_pkg else None,
        )
        if spec is None or spec.loader is None:
            raise ImportError(f"无法为路径创建模块加载规范: {load_file}")

        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        try:
            spec.loader.exec_module(mod)
        except Exception:
            sys.modules.pop(mod_name, None)
            raise

        return _invoke_if_requested(mod, call_function, func_args, func_kwargs)

    @staticmethod
    @atomicMg.atomic(
        "PythonModuleLoader",
        inputList=[
            atomicMg.param("app_name", types="Str"),
            atomicMg.param("module_name", types="Str"),
            atomicMg.param("apps_root_dir", types="Str", required=False),
            atomicMg.param("reload_if_loaded", types="Bool", required=False),
            atomicMg.param("call_function", types="Str", required=False),
            atomicMg.param("func_args", types="List", required=False),
            atomicMg.param("func_kwargs", types="Dict", required=False),
        ],
        outputList=[atomicMg.param("module_result", types="Any")],
    )
    def import_app_module(
        app_name: str,
        module_name: str,
        apps_root_dir: str = "",
        reload_if_loaded: bool = True,
        call_function: str = "",
        func_args: list[Any] | None = None,
        func_kwargs: dict[str, Any] | None = None,
    ) -> Any:
        """引入指定应用Python模块：按应用名称定位应用目录并动态导入其中的 Python 模块。"""
        app_dir = _resolve_app_dir(app_name=app_name, apps_root_dir=apps_root_dir)
        target_path = _resolve_module_in_app(app_dir=app_dir, module_name=module_name)

        app_ns = _sanitize_ident(app_dir.name)
        mod_clean = str(module_name).strip()
        if mod_clean.endswith(".py"):
            mod_clean = mod_clean[:-3]
        mod_ns = _sanitize_ident(mod_clean.replace("/", "_").replace("\\", "_").replace(".", "_"))
        qualified_name = f"_astron_app_{app_ns}_{mod_ns}"

        return PythonModuleLoader.import_path_module(
            file_path=str(target_path),
            module_name=qualified_name,
            add_to_sys_path=True,
            reload_if_loaded=reload_if_loaded,
            call_function=call_function,
            func_args=func_args,
            func_kwargs=func_kwargs,
        )
