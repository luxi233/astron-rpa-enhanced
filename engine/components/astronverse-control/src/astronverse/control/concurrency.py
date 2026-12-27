"""Bounded thread-pool and parallel task execution atomics for AstronRPA flows."""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from astronverse.actionlib.atomic import atomicMg


class Concurrency:
    """Thread-pool and concurrent batch execution helpers."""

    @staticmethod
    @atomicMg.atomic(
        "Concurrency",
        inputList=[
            atomicMg.param("tasks", types="List"),
            atomicMg.param("max_workers", types="Int", required=False),
            atomicMg.param("timeout_seconds", types="Float", required=False),
        ],
        outputList=[atomicMg.param("task_results", types="List")],
    )
    def run_parallel_tasks(
        tasks: list[Callable[[], Any]],
        max_workers: int = 4,
        timeout_seconds: float | None = None,
    ) -> list[dict[str, Any]]:
        """Execute callables concurrently in a bounded thread pool, preserving index order."""
        workers = max(1, min(int(max_workers), 64))
        results: list[dict[str, Any] | None] = [None] * len(tasks)

        def _invoke(idx: int, fn: Callable[[], Any]) -> dict[str, Any]:
            t0 = time.perf_counter()
            try:
                val = fn()
                return {
                    "index": idx,
                    "ok": True,
                    "result": val,
                    "error": None,
                    "duration_ms": round((time.perf_counter() - t0) * 1000, 2),
                }
            except Exception as exc:
                return {
                    "index": idx,
                    "ok": False,
                    "result": None,
                    "error": str(exc),
                    "duration_ms": round((time.perf_counter() - t0) * 1000, 2),
                }

        with ThreadPoolExecutor(max_workers=workers) as pool:
            future_map = {pool.submit(_invoke, i, fn): i for i, fn in enumerate(tasks)}
            for fut in as_completed(future_map, timeout=timeout_seconds):
                idx = future_map[fut]
                results[idx] = fut.result()

        return [r for r in results if r is not None]

    @staticmethod
    @atomicMg.atomic(
        "Concurrency",
        inputList=[
            atomicMg.param("items", types="List"),
            atomicMg.param("worker", types="Any"),
            atomicMg.param("max_workers", types="Int", required=False),
            atomicMg.param("timeout_seconds", types="Float", required=False),
        ],
        outputList=[atomicMg.param("mapped_results", types="List")],
    )
    def parallel_map(
        items: list[Any],
        worker: Callable[[Any], Any],
        max_workers: int = 4,
        timeout_seconds: float | None = None,
    ) -> list[dict[str, Any]]:
        """Apply ``worker`` to each item in ``items`` using a bounded thread pool."""
        callables = [(lambda item=it: worker(item)) for it in items]
        return Concurrency.run_parallel_tasks(
            tasks=callables,
            max_workers=max_workers,
            timeout_seconds=timeout_seconds,
        )


    @staticmethod
    @atomicMg.atomic(
        "Concurrency",
        inputList=[
            atomicMg.param("flow_name", types="Str"),
            atomicMg.param("flow_params", types="Dict", required=False),
            atomicMg.param("daemon", types="Bool", required=False),
            atomicMg.param("runner", types="Any", required=False),
        ],
        outputList=[atomicMg.param("thread_handle", types="Any")],
    )
    def spawn_subflow(
        flow_name: str,
        flow_params: dict[str, Any] | None = None,
        daemon: bool = True,
        runner: Callable[..., Any] | None = None,
    ) -> dict[str, Any]:
        """Launch a subflow concurrently in a background thread and return its thread handle."""
        import threading

        params = dict(flow_params or {})
        state: dict[str, Any] = {"flow_name": flow_name, "result": None, "error": None, "done": False}

        def _target() -> None:
            try:
                if runner is not None:
                    state["result"] = runner(**params)
                else:
                    from astronverse.control.dynamic_invoke import DynamicInvoke

                    state["result"] = DynamicInvoke.call_subflow(flow_name=flow_name, params=params)
            except Exception as exc:
                state["error"] = str(exc)
            finally:
                state["done"] = True

        t = threading.Thread(target=_target, name=f"subflow-{flow_name}", daemon=bool(daemon))
        t.start()
        state["thread"] = t
        return state
