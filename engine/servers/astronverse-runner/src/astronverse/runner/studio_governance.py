"""Phase 12 Studio & Ops Governance:
- RuntimeDiagnosticsEngine: error variable snapshot capture (DataTrim redacted) + root-cause classifier + fix diff
- FlowVersionStore: semantic local flow snapshots, node-level structural Diff & one-click rollback
- DiskCacheGovernance: inventory & retention-based cleanup for logs, GIF replays, stuck dumps, crash bundles & uploads
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from astronverse.system.data_trim_ext import DataTrimExt

_ROOT_CAUSE_RULES: list[tuple[str, re.Pattern[str], str, list[str]]] = [
    (
        "missing_package",
        re.compile(r"(?:No module named ['\"]?([a-zA-Z0-9_.-]+)['\"]?|ModuleNotFoundError)", re.I),
        "Python 运行环境缺少依赖包",
        ["在工具箱「运行历史 & 运维 -> 安全装包」中安装缺失模块", "检查工程 requirements.txt 并刷新增量依赖缓存"],
    ),
    (
        "element_not_found",
        re.compile(r"(ElementNotFound|TimeoutError.*locator|no element matching|无法找到元素|未找到控件)", re.I),
        "目标网页或桌面 UI 元素定位失效（可能页面改版、未加载完成或处于 iframe 内）",
        ["启用 SmartLocator / ElementHealer 元素指纹自愈重定位", "使用关联锚点定位（get_associated_elements）替代动态 ID", "检查是否需要先切换 iframe 或增加显式等待"],
    ),
    (
        "extension_disconnected",
        re.compile(r"(extension.*disconnect|native messaging|CDP.*closed|Target closed|browser.*closed)", re.I),
        "浏览器扩展或 CDP 调试通道已断开",
        ["检查星辰内置 Chromium 是否正常运行", "重新初始化浏览器会话或改用内置浏览器隔离 Profile"],
    ),
    (
        "network_timeout",
        re.compile(r"(ReadTimeout|ConnectTimeout|ConnectionRefused|ECONNREFUSED|timed out|502|503|504)", re.I),
        "网络请求超时或上游服务不可达",
        ["检查代理配置与目标服务连通性", "为该步骤开启指数退避重试（exponential_backoff）"],
    ),
    (
        "auth_expired",
        re.compile(r"(401|403|Unauthorized|Forbidden|token.*expired|登录.*失效|会话过期)", re.I),
        "鉴权凭据或登录态 Cookie 已过期",
        ["刷新全局资产中心（AssetCenter）中的密文 Token 或重新导入 Netscape cookies.txt", "在流程入口增加登录态探测与自动重登分支"],
    ),
    (
        "file_locked",
        re.compile(r"(PermissionError|WinError 32|being used by another process|文件被占用)", re.I),
        "目标文件（如 Excel/CSV）正被其他进程占用或权限不足",
        ["在写入前通过并发互斥锁（ResourceMutexManager）保护共享文件", "改用内置多 Sheet DataBook 替代频繁读写本地 Excel 文件"],
    ),
]


def classify_error_root_cause(error_message: str) -> dict[str, Any]:
    msg = str(error_message or "")
    for category, pattern, summary, suggestions in _ROOT_CAUSE_RULES:
        m = pattern.search(msg)
        if m:
            pkg_m = re.search(r"No module named ['\"]?([a-zA-Z0-9_.-]+)['\"]?", msg, re.I) if category == "missing_package" else None
            pkg_hint = pkg_m.group(1) if pkg_m else ""
            diff_preview = (
                f"+ pip install {pkg_hint}"
                if pkg_hint
                else (f"~ 建议在当前步骤启用自愈/重试策略 ({category})")
            )
            return {
                "category": category,
                "summary": summary,
                "suggestions": suggestions,
                "suggestion_diff": diff_preview,
                "extracted_hint": pkg_hint,
            }
    return {
        "category": "unknown",
        "summary": "未匹配已知常见错误模式，建议结合变量快照与失败回放 GIF 排查",
        "suggestions": ["检查变量快照中的入参类型与空值", "查看故障前录像回放 GIF 与全线程调用栈"],
        "suggestion_diff": "~ 检查异常节点入参并添加 try/except 容错分支",
        "extracted_hint": "",
    }


class RuntimeDiagnosticsEngine:
    """Persist error-time variable snapshots (trimmed/redacted) and AI root-cause fix suggestions."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS error_diagnostics (
                    record_id TEXT PRIMARY KEY,
                    execution_id TEXT NOT NULL,
                    flow_id TEXT NOT NULL,
                    step_id TEXT NOT NULL,
                    error_message TEXT NOT NULL,
                    category TEXT NOT NULL,
                    diagnosis_json TEXT NOT NULL,
                    variables_json TEXT NOT NULL,
                    dom_context TEXT NOT NULL DEFAULT '',
                    resolved INTEGER NOT NULL DEFAULT 0,
                    resolution_note TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def capture_error_snapshot(
        self,
        *,
        execution_id: str,
        flow_id: str,
        step_id: str,
        error_message: str,
        variables: dict[str, Any] | None = None,
        dom_context: str = "",
    ) -> dict[str, Any]:
        trimmed = DataTrimExt.safe_truncate(
            data=dict(variables or {}),
            max_str_len=240,
            max_items=40,
            max_depth=5,
            redact_secrets=True,
        )
        diag = classify_error_root_cause(error_message)
        rid = f"diag_{uuid.uuid4().hex[:12]}"
        now = time.time()
        dom_snip = str(dom_context or "")[:4000]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO error_diagnostics
                (record_id, execution_id, flow_id, step_id, error_message, category, diagnosis_json, variables_json, dom_context, resolved, resolution_note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', ?)
                """,
                (
                    rid,
                    str(execution_id or ""),
                    str(flow_id or ""),
                    str(step_id or ""),
                    str(error_message or ""),
                    diag["category"],
                    json.dumps(diag, ensure_ascii=False),
                    json.dumps(trimmed["data"], ensure_ascii=False),
                    dom_snip,
                    now,
                ),
            )
        return {
            "ok": True,
            "record_id": rid,
            "execution_id": execution_id,
            "flow_id": flow_id,
            "step_id": step_id,
            "category": diag["category"],
            "diagnosis": diag,
            "variables_snapshot": trimmed["data"],
            "redacted_secrets": trimmed["redacted_secrets"],
            "created_at": now,
        }

    def list_records(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM error_diagnostics ORDER BY created_at DESC LIMIT ?",
                (max(1, min(int(limit), 200)),),
            ).fetchall()
        return [
            {
                "record_id": str(r["record_id"]),
                "execution_id": str(r["execution_id"]),
                "flow_id": str(r["flow_id"]),
                "step_id": str(r["step_id"]),
                "error_message": str(r["error_message"]),
                "category": str(r["category"]),
                "diagnosis": json.loads(r["diagnosis_json"]),
                "variables_snapshot": json.loads(r["variables_json"]),
                "resolved": bool(r["resolved"]),
                "resolution_note": str(r["resolution_note"]),
                "created_at": float(r["created_at"]),
            }
            for r in rows
        ]

    def mark_resolved(self, record_id: str, resolution_note: str = "") -> dict[str, Any]:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE error_diagnostics SET resolved = 1, resolution_note = ? WHERE record_id = ?",
                (str(resolution_note or ""), str(record_id or "").strip()),
            )
        return {"ok": cur.rowcount > 0, "record_id": record_id, "resolved": cur.rowcount > 0}


class FlowVersionStore:
    """Local semantic versioning, node-level structural diff, and rollback for offline flows."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS flow_versions (
                    flow_id TEXT NOT NULL,
                    version TEXT NOT NULL,
                    changelog TEXT NOT NULL DEFAULT '',
                    sha256 TEXT NOT NULL,
                    spec_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (flow_id, version)
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _next_semver(self, conn: sqlite3.Connection, flow_id: str) -> str:
        rows = conn.execute(
            "SELECT version FROM flow_versions WHERE flow_id = ? ORDER BY created_at DESC LIMIT 1",
            (flow_id,),
        ).fetchall()
        if not rows:
            return "1.0.0"
        last = str(rows[0]["version"]).lstrip("v")
        m = re.match(r"^(\d+)\.(\d+)\.(\d+)$", last)
        if not m:
            return f"1.0.{int(time.time()) % 10000}"
        return f"{int(m.group(1))}.{int(m.group(2))}.{int(m.group(3)) + 1}"

    def publish_snapshot(
        self,
        flow_id: str,
        flow_spec: dict[str, Any],
        version: str = "",
        changelog: str = "",
    ) -> dict[str, Any]:
        fid = str(flow_id or "").strip()
        if not fid:
            raise ValueError("flow_id is required")
        canonical = json.dumps(dict(flow_spec or {}), ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        now = time.time()
        with self._connect() as conn:
            ver = str(version or "").strip() or self._next_semver(conn, fid)
            conn.execute(
                """
                INSERT INTO flow_versions (flow_id, version, changelog, sha256, spec_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(flow_id, version) DO UPDATE SET
                    changelog = excluded.changelog,
                    sha256 = excluded.sha256,
                    spec_json = excluded.spec_json,
                    created_at = excluded.created_at
                """,
                (fid, ver, str(changelog or ""), digest, canonical, now),
            )
        return {"ok": True, "flow_id": fid, "version": ver, "sha256": digest, "changelog": changelog, "created_at": now}

    def list_versions(self, flow_id: str = "") -> list[dict[str, Any]]:
        with self._connect() as conn:
            if flow_id.strip():
                rows = conn.execute(
                    "SELECT flow_id, version, changelog, sha256, created_at FROM flow_versions WHERE flow_id = ? ORDER BY created_at DESC",
                    (flow_id.strip(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT flow_id, version, changelog, sha256, created_at FROM flow_versions ORDER BY created_at DESC LIMIT 100"
                ).fetchall()
        return [dict(r) for r in rows]

    def get_version(self, flow_id: str, version: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM flow_versions WHERE flow_id = ? AND version = ?",
                (str(flow_id).strip(), str(version).strip()),
            ).fetchone()
        if row is None:
            raise KeyError(f"Flow version not found: {flow_id}@{version}")
        return {
            "flow_id": str(row["flow_id"]),
            "version": str(row["version"]),
            "changelog": str(row["changelog"]),
            "sha256": str(row["sha256"]),
            "spec": json.loads(row["spec_json"]),
            "created_at": float(row["created_at"]),
        }

    def diff_versions(self, flow_id: str, from_version: str, to_version: str) -> dict[str, Any]:
        a = self.get_version(flow_id, from_version)["spec"]
        b = self.get_version(flow_id, to_version)["spec"]

        def _index_steps(spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
            steps = list(spec.get("steps") or spec.get("nodes") or [])
            return {str(s.get("id") or f"idx_{i}"): s for i, s in enumerate(steps) if isinstance(s, dict)}

        sa, sb = _index_steps(a), _index_steps(b)
        added = [sb[k] for k in sb if k not in sa]
        removed = [sa[k] for k in sa if k not in sb]
        modified = [
            {"id": k, "before": sa[k], "after": sb[k]}
            for k in sa
            if k in sb and json.dumps(sa[k], sort_keys=True) != json.dumps(sb[k], sort_keys=True)
        ]

        va, vb = dict(a.get("variables") or {}), dict(b.get("variables") or {})
        var_changes = {
            "added": sorted(k for k in vb if k not in va),
            "removed": sorted(k for k in va if k not in vb),
            "modified": sorted(k for k in va if k in vb and va[k] != vb[k]),
        }
        return {
            "ok": True,
            "flow_id": flow_id,
            "from_version": from_version,
            "to_version": to_version,
            "summary": {
                "added_steps": len(added),
                "removed_steps": len(removed),
                "modified_steps": len(modified),
            },
            "added_steps": added,
            "removed_steps": removed,
            "modified_steps": modified,
            "variable_changes": var_changes,
        }

    def rollback_version(self, flow_id: str, target_version: str) -> dict[str, Any]:
        target = self.get_version(flow_id, target_version)
        pub = self.publish_snapshot(
            flow_id=flow_id,
            flow_spec=target["spec"],
            changelog=f"Rollback to {target_version}",
        )
        return {**pub, "rolled_back_from": target_version, "spec": target["spec"]}


class DiskCacheGovernance:
    """Audit and safely prune aged logs, GIF replays, stuck dumps, crash bundles, and temp uploads."""

    CATEGORY_DIRS: dict[str, str] = {
        "logs": "executions",
        "video_replays": "video_replays",
        "stuck_dumps": "stuck_dumps",
        "crash_bundles": "crash_bundles",
        "uploads": "uploads",
        "exports": "pdd_exports",
    }

    @classmethod
    def scan_and_clean(
        cls,
        workspace_root: Path | str,
        categories: list[str] | None = None,
        keep_days: float = 7.0,
        dry_run: bool = True,
        now: float | None = None,
    ) -> dict[str, Any]:
        root = Path(workspace_root).expanduser().resolve()
        cur = float(now) if now is not None else time.time()
        cutoff = cur - max(0.0, float(keep_days)) * 86400.0
        selected = [c for c in (categories or list(cls.CATEGORY_DIRS.keys())) if c in cls.CATEGORY_DIRS]

        breakdown: dict[str, dict[str, Any]] = {}
        total_bytes = 0
        reclaimable_bytes = 0
        deleted_files = 0

        for cat in selected:
            d = root / cls.CATEGORY_DIRS[cat]
            cat_files = 0
            cat_bytes = 0
            cat_reclaim = 0
            cat_deleted = 0
            if d.is_dir():
                for p in d.rglob("*"):
                    if not p.is_file():
                        continue
                    st = p.stat()
                    cat_files += 1
                    cat_bytes += st.st_size
                    if st.st_mtime <= cutoff:
                        cat_reclaim += st.st_size
                        if not dry_run:
                            try:
                                p.unlink()
                                cat_deleted += 1
                            except OSError:
                                pass
            total_bytes += cat_bytes
            reclaimable_bytes += cat_reclaim
            deleted_files += cat_deleted
            breakdown[cat] = {
                "path": str(d),
                "file_count": cat_files,
                "size_mb": round(cat_bytes / (1024 * 1024), 3),
                "reclaimable_mb": round(cat_reclaim / (1024 * 1024), 3),
                "deleted_files": cat_deleted,
            }

        return {
            "ok": True,
            "dry_run": bool(dry_run),
            "keep_days": float(keep_days),
            "total_size_mb": round(total_bytes / (1024 * 1024), 3),
            "reclaimable_mb": round(reclaimable_bytes / (1024 * 1024), 3),
            "deleted_files": deleted_files,
            "categories": breakdown,
        }
