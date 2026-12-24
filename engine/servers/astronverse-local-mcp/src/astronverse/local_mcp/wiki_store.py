"""Local SQLite FTS5 knowledge base (wiki.db) for AstronRPA Copilot & AI Agents.

Indexes all discovered atomic operations together with curated AstronRPA
engineering guides (kwargs-only rule, Workflow DSL, browser CDP, error recovery,
and secret management) for instant offline RAG lookup.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from astronverse.local_mcp.catalog import AtomicCatalog

_BUILTIN_GUIDES: list[dict[str, Any]] = [
    {
        "slug": "guide/kwargs-only-atomic-rule",
        "title": "AstronRPA @atomicMg.atomic 强制关键字参数规范",
        "category": "guide",
        "tags": ["atomic", "kwargs", "BizException", "rule"],
        "body": (
            "所有带有 @atomicMg.atomic 装饰器的原子方法均强制使用关键字参数（key=value）调用。"
            "传入位置参数（args）会在运行期抛出 BizException: 参数不支持args。"
            "在 Workflow DSL 中请始终在 `with:` 映射下按参数名传参。"
        ),
    },
    {
        "slug": "guide/workflow-dsl-authoring",
        "title": "AstronRPA Workflow DSL 编写与静态校验指南",
        "category": "guide",
        "tags": ["dsl", "flow_check", "copilot", "yaml"],
        "body": (
            "推荐流程开发闭环：1) astron_wiki_search / astron_dsl_guide 查原子签名；"
            "2) 编写紧凑 YAML Workflow DSL；3) 调用 astron_dsl_compile 编译；"
            "4) 调用 astron_copilot_appreview 检查硬编码密钥、未定义变量与重试策略。"
        ),
    },
    {
        "slug": "guide/cdp-browser-automation",
        "title": "免插件 CDP 受控浏览器自动化最佳实践",
        "category": "guide",
        "tags": ["browser", "cdp", "playwright", "cookie", "locator"],
        "body": (
            "ControlledBrowser 提供 19 个免扩展 CDP 原子：支持独立用户目录多开、禁图/代理启动、"
            "加载前注入 InitJS、拦截响应体、URL Mock、Cookie 读写与拟人点击。"
            "所有网络/浏览器步骤建议配置 on_error: retry, retries: 2。"
        ),
    },
    {
        "slug": "guide/secrets-and-approval-safety",
        "title": "凭据安全与分级审批护栏规范",
        "category": "guide",
        "tags": ["security", "secret", "token", "approval"],
        "body": (
            "严禁在流程步骤或变量默认值中硬编码密码、API Key、Tenant Access Token 或 Cookie。"
            "敏感参数应声明为 `secret: true` 的变量并在运行时由 init_params 或系统钥匙串注入。"
        ),
    },
]


@dataclass
class WikiSearchHit:
    slug: str
    title: str
    category: str
    snippet: str
    tags: list[str]
    score: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _fts_query_escape(raw: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+", raw.strip())
    if not tokens:
        return ""
    return " OR ".join(f'"{tok}"' for tok in tokens[:12])


class LocalWikiStore:
    """Offline SQLite FTS5 (with LIKE fallback) knowledge base for AstronRPA."""

    def __init__(self, db_path: Path | str | None = None):
        if db_path is None:
            default_dir = Path.home() / ".astron-rpa"
            default_dir.mkdir(parents=True, exist_ok=True)
            self.db_path = default_dir / "wiki.db"
        else:
            self.db_path = Path(db_path)
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._fts_enabled = False
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS wiki_docs (
                    slug TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL,
                    body TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            try:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS wiki_fts
                    USING fts5(slug UNINDEXED, title, category, body, tags)
                    """
                )
                self._fts_enabled = True
            except sqlite3.OperationalError:
                self._fts_enabled = False
            conn.commit()

    def upsert_article(
        self,
        slug: str,
        title: str,
        category: str,
        body: str,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        clean_tags = [str(t) for t in (tags or [])]
        tags_json = json.dumps(clean_tags, ensure_ascii=False)
        tags_str = " ".join(clean_tags)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO wiki_docs (slug, title, category, body, tags_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    title = excluded.title,
                    category = excluded.category,
                    body = excluded.body,
                    tags_json = excluded.tags_json,
                    updated_at = excluded.updated_at
                """,
                (slug, title, category, body, tags_json, now),
            )
            if self._fts_enabled:
                conn.execute("DELETE FROM wiki_fts WHERE slug = ?", (slug,))
                conn.execute(
                    "INSERT INTO wiki_fts (slug, title, category, body, tags) VALUES (?, ?, ?, ?, ?)",
                    (slug, title, category, body, tags_str),
                )
            conn.commit()
        return {"slug": slug, "title": title, "category": category, "tags": clean_tags}

    def sync_from_catalog(self, catalog: AtomicCatalog) -> dict[str, int]:
        """Populate wiki.db with built-in engineering guides and all catalog atomics."""
        guide_count = 0
        for g in _BUILTIN_GUIDES:
            self.upsert_article(
                slug=g["slug"],
                title=g["title"],
                category=g["category"],
                body=g["body"],
                tags=g["tags"],
            )
            guide_count += 1

        atomic_count = 0
        now = time.time()
        with self._connect() as conn:
            for item in catalog.to_json_dict()["atomics"]:
                atomic_id = item["atomic_id"]
                slug = f"atomic/{atomic_id}"
                title = f"{atomic_id} — {item['title']}" if item["title"] else atomic_id
                in_sig = ", ".join(
                    f"{p['name']}: {p['annotation']}" + (" (required)" if p["required"] else "") for p in item["inputs"]
                )
                out_sig = ", ".join(o["name"] for o in item["outputs"])
                body = (
                    f"Component: {item['component']}\n"
                    f"Signature: {atomic_id}({in_sig})" + (f" -> ({out_sig})" if out_sig else "") + "\n"
                    f"Title: {item['title']}\n"
                    f"Doc: {item['docstring']}"
                )
                tags = [item["component"], item["group"], item["method"]]
                tags_json = json.dumps(tags, ensure_ascii=False)
                conn.execute(
                    """
                    INSERT INTO wiki_docs (slug, title, category, body, tags_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(slug) DO UPDATE SET
                        title = excluded.title,
                        category = excluded.category,
                        body = excluded.body,
                        tags_json = excluded.tags_json,
                        updated_at = excluded.updated_at
                    """,
                    (slug, title, "atomic", body, tags_json, now),
                )
                if self._fts_enabled:
                    conn.execute("DELETE FROM wiki_fts WHERE slug = ?", (slug,))
                    conn.execute(
                        "INSERT INTO wiki_fts (slug, title, category, body, tags) VALUES (?, ?, ?, ?, ?)",
                        (slug, title, "atomic", body, " ".join(tags)),
                    )
                atomic_count += 1
            conn.commit()
        return {"guides": guide_count, "atomics": atomic_count, "fts_enabled": int(self._fts_enabled)}

    def search(
        self,
        query: str,
        category: str | None = None,
        limit: int = 8,
    ) -> list[WikiSearchHit]:
        lim = max(1, min(int(limit), 50))
        q = query.strip()
        if not q:
            return self._list_recent(category=category, limit=lim)

        hits: list[WikiSearchHit] = []
        fts_expr = _fts_query_escape(q)
        if self._fts_enabled and fts_expr:
            with self._connect() as conn:
                sql = (
                    "SELECT d.slug, d.title, d.category, d.body, d.tags_json, bm25(wiki_fts) AS rank "
                    "FROM wiki_fts JOIN wiki_docs d ON wiki_fts.slug = d.slug "
                    "WHERE wiki_fts MATCH ?"
                )
                params: list[Any] = [fts_expr]
                if category:
                    sql += " AND d.category = ?"
                    params.append(category)
                sql += " ORDER BY rank ASC LIMIT ?"
                params.append(lim)
                rows = conn.execute(sql, params).fetchall()
            for r in rows:
                hits.append(
                    WikiSearchHit(
                        slug=r["slug"],
                        title=r["title"],
                        category=r["category"],
                        snippet=str(r["body"])[:260],
                        tags=json.loads(r["tags_json"]),
                        score=round(abs(float(r["rank"])), 4),
                    )
                )

        if hits:
            return hits

        # Fallback substring search (especially useful for short CJK fragments)
        tokens = [t.lower() for t in re.split(r"\s+", q) if t]
        with self._connect() as conn:
            sql = "SELECT slug, title, category, body, tags_json FROM wiki_docs"
            params = []
            if category:
                sql += " WHERE category = ?"
                params.append(category)
            rows = conn.execute(sql, params).fetchall()

        scored: list[tuple[int, sqlite3.Row]] = []
        for r in rows:
            hay = f"{r['slug']} {r['title']} {r['body']} {r['tags_json']}".lower()
            matches = sum(1 for tok in tokens if tok in hay)
            if matches > 0:
                scored.append((matches, r))
        scored.sort(key=lambda item: (-item[0], item[1]["slug"]))
        for matches, r in scored[:lim]:
            hits.append(
                WikiSearchHit(
                    slug=r["slug"],
                    title=r["title"],
                    category=r["category"],
                    snippet=str(r["body"])[:260],
                    tags=json.loads(r["tags_json"]),
                    score=float(matches),
                )
            )
        return hits

    def _list_recent(self, category: str | None = None, limit: int = 8) -> list[WikiSearchHit]:
        with self._connect() as conn:
            if category:
                rows = conn.execute(
                    "SELECT slug, title, category, body, tags_json FROM wiki_docs "
                    "WHERE category = ? ORDER BY updated_at DESC LIMIT ?",
                    (category, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT slug, title, category, body, tags_json FROM wiki_docs ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [
            WikiSearchHit(
                slug=r["slug"],
                title=r["title"],
                category=r["category"],
                snippet=str(r["body"])[:260],
                tags=json.loads(r["tags_json"]),
                score=1.0,
            )
            for r in rows
        ]

    def stats(self) -> dict[str, Any]:
        with self._connect() as conn:
            rows = conn.execute("SELECT category, COUNT(*) AS cnt FROM wiki_docs GROUP BY category").fetchall()
        by_cat = {str(r["category"]): int(r["cnt"]) for r in rows}
        return {
            "db_path": str(self.db_path),
            "fts_enabled": self._fts_enabled,
            "total_docs": sum(by_cat.values()),
            "by_category": by_cat,
        }
