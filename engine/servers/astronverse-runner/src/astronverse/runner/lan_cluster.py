"""Lightweight LAN multi-machine RPA cluster dispatcher & worker health board."""

from __future__ import annotations

import json
import time
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ClusterWorker:
    worker_id: str
    name: str
    base_url: str
    tags: list[str] = field(default_factory=list)
    max_concurrency: int = 2
    active_jobs: int = 0
    cpu_pct: float = 0.0
    mem_pct: float = 0.0
    last_heartbeat: float = field(default_factory=time.time)

    def is_online(self, now: float | None = None, ttl_seconds: float = 90.0) -> bool:
        t = time.time() if now is None else now
        return (t - self.last_heartbeat) <= ttl_seconds

    def to_dict(self) -> dict[str, Any]:
        return {
            "worker_id": self.worker_id,
            "name": self.name,
            "base_url": self.base_url,
            "tags": list(self.tags),
            "max_concurrency": self.max_concurrency,
            "active_jobs": self.active_jobs,
            "cpu_pct": self.cpu_pct,
            "mem_pct": self.mem_pct,
            "online": self.is_online(),
            "last_heartbeat": round(self.last_heartbeat, 2),
        }


class LanClusterHub:
    """Zero-broker LAN master/worker registry and least-loaded task dispatcher."""

    def __init__(self) -> None:
        self._workers: dict[str, ClusterWorker] = {}
        self._jobs: list[dict[str, Any]] = []

    def register_worker(
        self,
        worker_id: str,
        name: str,
        base_url: str,
        tags: list[str] | None = None,
        max_concurrency: int = 2,
    ) -> dict[str, Any]:
        wid = worker_id.strip() or f"wk_{uuid.uuid4().hex[:8]}"
        url = base_url.strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        worker = ClusterWorker(
            worker_id=wid,
            name=name.strip() or wid,
            base_url=url,
            tags=[str(t).strip() for t in (tags or []) if str(t).strip()],
            max_concurrency=max(1, int(max_concurrency)),
        )
        self._workers[wid] = worker
        return worker.to_dict()

    def heartbeat(
        self,
        worker_id: str,
        active_jobs: int = 0,
        cpu_pct: float = 0.0,
        mem_pct: float = 0.0,
    ) -> dict[str, Any]:
        w = self._workers.get(worker_id)
        if w is None:
            raise KeyError(f"Cluster worker '{worker_id}' not found")
        w.active_jobs = max(0, int(active_jobs))
        w.cpu_pct = float(cpu_pct)
        w.mem_pct = float(mem_pct)
        w.last_heartbeat = time.time()
        return w.to_dict()

    def remove_worker(self, worker_id: str) -> bool:
        return self._workers.pop(worker_id, None) is not None

    def list_workers(self) -> list[dict[str, Any]]:
        return [w.to_dict() for w in self._workers.values()]

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        return list(reversed(self._jobs[-max(1, int(limit)) :]))

    def _pick_worker(self, target_tag: str = "") -> ClusterWorker | None:
        tag = target_tag.strip()
        candidates = [
            w
            for w in self._workers.values()
            if w.is_online()
            and w.active_jobs < w.max_concurrency
            and (not tag or tag in w.tags)
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda w: (w.active_jobs / max(1, w.max_concurrency), w.cpu_pct, w.worker_id))
        return candidates[0]

    def dispatch_task(
        self,
        flow_id: str,
        init_params: dict[str, Any] | None = None,
        target_tag: str = "",
        dry_run: bool = False,
        token: str = "",
    ) -> dict[str, Any]:
        if not flow_id.strip():
            raise ValueError("flow_id is required")
        worker = self._pick_worker(target_tag=target_tag)
        if worker is None:
            raise RuntimeError(f"没有可用的在线执行机（标签过滤: {target_tag or '不限'}）")

        job_id = f"job_{uuid.uuid4().hex[:10]}"
        job_rec: dict[str, Any] = {
            "job_id": job_id,
            "flow_id": flow_id.strip(),
            "worker_id": worker.worker_id,
            "worker_name": worker.name,
            "worker_url": worker.base_url,
            "target_tag": target_tag,
            "init_params": dict(init_params or {}),
            "status": "dispatched",
            "created_at": round(time.time(), 2),
            "remote_response": None,
        }

        if not dry_run:
            endpoint = f"{worker.base_url}/local-api/v1/flows/run"
            body = json.dumps(
                {"flow_id": flow_id.strip(), "init_params": dict(init_params or {}), "token": token or None},
                ensure_ascii=False,
            ).encode("utf-8")
            req = urllib.request.Request(
                endpoint,
                data=body,
                headers={"Content-Type": "application/json; charset=utf-8"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    job_rec["remote_response"] = json.loads(resp.read().decode("utf-8", errors="replace"))
            except Exception as exc:
                job_rec["status"] = "dispatch_error"
                job_rec["error"] = str(exc)
        else:
            job_rec["status"] = "dry_run_dispatched"

        worker.active_jobs += 1
        self._jobs.append(job_rec)
        return job_rec
