"""Safe large-object truncation/redaction engine (DataTrim) and tabular record batch normalizer."""

from __future__ import annotations

import json
import re
from typing import Any

from astronverse.actionlib.atomic import atomicMg

_SECRET_KEY_RE = re.compile(r"(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|authorization)", re.I)
_CN_PHONE_RE = re.compile(r"\b(1[3-9]\d)(\d{4})(\d{4})\b")
_DATE_SLASH_RE = re.compile(r"^(\d{4})[/.](\d{1,2})[/.](\d{1,2})$")


def _truncate_recursive(
    value: Any,
    *,
    max_str_len: int,
    max_items: int,
    max_depth: int,
    redact_secrets: bool,
    depth: int,
    stats: dict[str, int],
) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, (bytes, bytearray)):
        if len(value) > max_str_len:
            stats["truncated_fields"] += 1
            return f"<bytes len={len(value)} preview={value[:24].hex()}...>"
        return f"<bytes len={len(value)}>"
    if isinstance(value, str):
        if len(value) > max_str_len:
            stats["truncated_fields"] += 1
            omitted = len(value) - max_str_len
            return f"{value[:max_str_len]}... [+{omitted} chars truncated]"
        return value
    if depth >= max_depth:
        stats["truncated_fields"] += 1
        return f"<{type(value).__name__} truncated at depth {max_depth}>"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        items = list(value.items())
        for idx, (k, v) in enumerate(items):
            if idx >= max_items:
                stats["truncated_fields"] += 1
                out["__truncated_keys__"] = f"... (+{len(items) - max_items} keys omitted)"
                break
            ks = str(k)
            if redact_secrets and _SECRET_KEY_RE.search(ks):
                stats["redacted_secrets"] += 1
                out[ks] = "***REDACTED***"
            else:
                out[ks] = _truncate_recursive(
                    v,
                    max_str_len=max_str_len,
                    max_items=max_items,
                    max_depth=max_depth,
                    redact_secrets=redact_secrets,
                    depth=depth + 1,
                    stats=stats,
                )
        return out
    if isinstance(value, (list, tuple, set)):
        seq = list(value)
        trimmed = [
            _truncate_recursive(
                item,
                max_str_len=max_str_len,
                max_items=max_items,
                max_depth=max_depth,
                redact_secrets=redact_secrets,
                depth=depth + 1,
                stats=stats,
            )
            for item in seq[:max_items]
        ]
        if len(seq) > max_items:
            stats["truncated_fields"] += 1
            trimmed.append(f"... (+{len(seq) - max_items} items omitted)")
        return trimmed
    text = str(value)
    if len(text) > max_str_len:
        stats["truncated_fields"] += 1
        return f"{text[:max_str_len]}... [+{len(text) - max_str_len} chars truncated]"
    return text


class DataTrimExt:
    """Protect execution logs & LLM context windows from oversized payloads and normalize records."""

    @staticmethod
    @atomicMg.atomic(
        "DataTrimExt",
        inputList=[
            atomicMg.param("data", types="Any"),
            atomicMg.param("max_str_len", types="Int", required=False),
            atomicMg.param("max_items", types="Int", required=False),
            atomicMg.param("max_depth", types="Int", required=False),
            atomicMg.param("redact_secrets", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("trim_result", types="Dict")],
    )
    def safe_truncate(
        data: Any,
        max_str_len: int = 200,
        max_items: int = 50,
        max_depth: int = 6,
        redact_secrets: bool = True,
    ) -> dict[str, Any]:
        """Recursively truncate huge strings/lists/dicts and redact secret keys for safe logging or LLM input."""
        stats = {"truncated_fields": 0, "redacted_secrets": 0}
        trimmed = _truncate_recursive(
            data,
            max_str_len=max(16, int(max_str_len)),
            max_items=max(1, int(max_items)),
            max_depth=max(1, int(max_depth)),
            redact_secrets=bool(redact_secrets),
            depth=0,
            stats=stats,
        )
        return {
            "ok": True,
            "data": trimmed,
            "truncated_fields": stats["truncated_fields"],
            "redacted_secrets": stats["redacted_secrets"],
        }

    @staticmethod
    @atomicMg.atomic(
        "DataTrimExt",
        inputList=[
            atomicMg.param("records", types="List"),
            atomicMg.param("trim_whitespace", types="Bool", required=False),
            atomicMg.param("deduplicate", types="Bool", required=False),
            atomicMg.param("normalize_dates", types="Bool", required=False),
            atomicMg.param("mask_phones", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("clean_result", types="Dict")],
    )
    def batch_normalize_records(
        records: list[dict[str, Any]],
        trim_whitespace: bool = True,
        deduplicate: bool = False,
        normalize_dates: bool = False,
        mask_phones: bool = False,
    ) -> dict[str, Any]:
        """Batch-clean list-of-dict records (whitespace trim, date ISO normalization, phone masking, deduplication)."""
        cleaned: list[dict[str, Any]] = []
        seen: set[str] = set()
        removed_dupes = 0

        for rec in list(records or []):
            if not isinstance(rec, dict):
                continue
            item: dict[str, Any] = {}
            for k, v in rec.items():
                key = str(k).strip() if trim_whitespace else str(k)
                val = v
                if isinstance(val, str):
                    if trim_whitespace:
                        val = re.sub(r"\s+", " ", val).strip()
                    if normalize_dates:
                        m = _DATE_SLASH_RE.match(val)
                        if m:
                            val = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
                    if mask_phones:
                        val = _CN_PHONE_RE.sub(r"\1****\3", val)
                item[key] = val
            if deduplicate:
                sig = json.dumps(item, ensure_ascii=False, sort_keys=True)
                if sig in seen:
                    removed_dupes += 1
                    continue
                seen.add(sig)
            cleaned.append(item)

        return {
            "ok": True,
            "input_count": len(records or []),
            "output_count": len(cleaned),
            "removed_duplicates": removed_dupes,
            "records": cleaned,
        }
