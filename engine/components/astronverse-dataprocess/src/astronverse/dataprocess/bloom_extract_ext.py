"""Clean-room high-throughput BloomFilter dedup, extraction field pipeline, smart entity extractor, and Markdown converter."""

from __future__ import annotations

import base64
import datetime as _dt
import gzip
import hashlib
import html
import json
import math
import re
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg


class _LocalBloomFilter:
    """Memory-efficient Bloom Filter using Kirsch-Mitzenmacher double hashing."""

    def __init__(
        self,
        capacity: int = 100_000,
        error_rate: float = 0.001,
        bit_size: int | None = None,
        hash_count: int | None = None,
        bits: bytearray | None = None,
        item_count: int = 0,
    ) -> None:
        self.capacity = max(16, int(capacity))
        self.error_rate = min(0.5, max(1e-7, float(error_rate)))
        if bit_size is None:
            m = int(math.ceil(-(self.capacity * math.log(self.error_rate)) / (math.log(2) ** 2)))
            self.bit_size = max(64, m)
        else:
            self.bit_size = max(64, int(bit_size))
        if hash_count is None:
            k = int(round((self.bit_size / self.capacity) * math.log(2)))
            self.hash_count = max(1, min(32, k))
        else:
            self.hash_count = max(1, min(32, int(hash_count)))
        byte_len = (self.bit_size + 7) // 8
        self.bits = bytearray(bits) if bits is not None else bytearray(byte_len)
        if len(self.bits) < byte_len:
            self.bits.extend(bytearray(byte_len - len(self.bits)))
        self.item_count = max(0, int(item_count))

    def _positions(self, value: str) -> list[int]:
        raw = value.encode("utf-8")
        h1 = int.from_bytes(hashlib.sha256(raw).digest()[:8], "big")
        h2 = int.from_bytes(hashlib.blake2b(raw, digest_size=8).digest(), "big") or 0x9E3779B97F4A7C15
        m = self.bit_size
        return [(h1 + i * h2) % m for i in range(self.hash_count)]

    def contains(self, value: str) -> bool:
        for pos in self._positions(value):
            if not (self.bits[pos >> 3] & (1 << (pos & 7))):
                return False
        return True

    def add(self, value: str) -> bool:
        """Add value; returns True if probably newly inserted, False if already present."""
        positions = self._positions(value)
        already = True
        for pos in positions:
            mask = 1 << (pos & 7)
            idx = pos >> 3
            if not (self.bits[idx] & mask):
                already = False
                self.bits[idx] |= mask
        if not already:
            self.item_count += 1
        return not already

    def estimated_fill_ratio(self) -> float:
        set_bits = sum(bin(b).count("1") for b in self.bits)
        return round(set_bits / max(1, self.bit_size), 6)

    def save(self, store_path: Path) -> None:
        store_path.parent.mkdir(parents=True, exist_ok=True)
        compressed = gzip.compress(bytes(self.bits), compresslevel=6)
        payload = {
            "version": 1,
            "capacity": self.capacity,
            "error_rate": self.error_rate,
            "bit_size": self.bit_size,
            "hash_count": self.hash_count,
            "item_count": self.item_count,
            "bits_gz_b64": base64.b64encode(compressed).decode("ascii"),
        }
        store_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, store_path: Path, default_capacity: int = 100_000, default_error_rate: float = 0.001) -> "_LocalBloomFilter":
        if not store_path.exists():
            return cls(capacity=default_capacity, error_rate=default_error_rate)
        data = json.loads(store_path.read_text(encoding="utf-8"))
        raw_bits = gzip.decompress(base64.b64decode(data["bits_gz_b64"]))
        return cls(
            capacity=int(data.get("capacity", default_capacity)),
            error_rate=float(data.get("error_rate", default_error_rate)),
            bit_size=int(data["bit_size"]),
            hash_count=int(data["hash_count"]),
            bits=bytearray(raw_bits),
            item_count=int(data.get("item_count", 0)),
        )


def _normalize_items(raw_items: Any) -> list[str]:
    if raw_items is None or raw_items == "":
        return []
    if isinstance(raw_items, str):
        s = raw_items.strip()
        if not s:
            return []
        if s.startswith("["):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, list):
                    return [str(x) for x in parsed]
            except Exception:
                pass
        return [line.strip() for line in s.splitlines() if line.strip()]
    if isinstance(raw_items, (list, tuple, set)):
        return [str(x) for x in raw_items]
    return [str(raw_items)]


_DATE_PATTERNS = [
    (re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日?(?:\s+(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?"), True),
    (re.compile(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[T\s]+(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?"), True),
    (re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})"), False),  # MM/DD/YYYY
]


def _normalize_date_text(text: str, output_format: str = "%Y-%m-%d") -> str:
    s = str(text or "").strip()
    if not s:
        return s
    for pat, ymd_order in _DATE_PATTERNS:
        m = pat.search(s)
        if not m:
            continue
        groups = m.groups()
        try:
            if ymd_order:
                y, mo, d = int(groups[0]), int(groups[1]), int(groups[2])
                hh = int(groups[3]) if len(groups) > 3 and groups[3] else 0
                mm = int(groups[4]) if len(groups) > 4 and groups[4] else 0
                ss = int(groups[5]) if len(groups) > 5 and groups[5] else 0
            else:
                mo, d, y = int(groups[0]), int(groups[1]), int(groups[2])
                hh = mm = ss = 0
            dt = _dt.datetime(y, mo, d, hh, mm, ss)
            return dt.strftime(output_format)
        except Exception:
            continue
    return s


def _mask_text(value: str, mask_kind: str = "auto") -> str:
    s = str(value or "")
    if not s:
        return s
    if mask_kind == "email" or (mask_kind == "auto" and "@" in s):
        parts = s.split("@", 1)
        user = parts[0]
        head = user[:2] if len(user) > 2 else user[:1]
        return f"{head}***@{parts[1]}"
    if mask_kind == "phone" or (mask_kind == "auto" and re.fullmatch(r"\+?[\d\-\s]{7,18}", s)):
        digits = re.sub(r"\D", "", s)
        if len(digits) >= 7:
            return f"{digits[:3]}****{digits[-4:]}"
    if mask_kind == "id_card" or (mask_kind == "auto" and re.fullmatch(r"\d{17}[\dXx]", s)):
        return f"{s[:6]}********{s[-4:]}"
    if len(s) <= 4:
        return "*" * len(s)
    return f"{s[:2]}{'*' * max(3, len(s) - 4)}{s[-2:]}"


def _valid_cn_id_card(code: str) -> bool:
    if not re.fullmatch(r"\d{17}[\dXx]", code):
        return False
    weights = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]
    check_map = "10X98765432"
    total = sum(int(code[i]) * weights[i] for i in range(17))
    return check_map[total % 11] == code[-1].upper()


def _inline_md_to_html(text: str) -> str:
    escaped = html.escape(text, quote=False)
    # Inline code first using placeholder tokens
    code_tokens: list[str] = []

    def _store_code(match: re.Match[str]) -> str:
        code_tokens.append(f"<code>{match.group(1)}</code>")
        return f"@@CODE{len(code_tokens) - 1}@@"

    escaped = re.sub(r"`([^`]+)`", _store_code, escaped)
    escaped = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)\)", r'<img alt="\1" src="\2" />', escaped)
    escaped = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r'<a href="\2">\1</a>', escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"__([^_]+)__", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", escaped)
    escaped = re.sub(r"~~([^~]+)~~", r"<del>\1</del>", escaped)
    for idx, tok in enumerate(code_tokens):
        escaped = escaped.replace(f"@@CODE{idx}@@", tok)
    return escaped


def _parse_gfm_tables(lines: list[str]) -> list[dict[str, Any]]:
    tables: list[dict[str, Any]] = []
    i = 0
    n = len(lines)
    sep_re = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$")
    while i + 1 < n:
        if "|" in lines[i] and sep_re.match(lines[i + 1]):
            headers = [c.strip() for c in lines[i].strip().strip("|").split("|")]
            i += 2
            rows: list[list[str]] = []
            while i < n and "|" in lines[i] and lines[i].strip():
                row = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                rows.append(row)
                i += 1
            tables.append({"headers": headers, "rows": rows, "row_count": len(rows)})
        else:
            i += 1
    return tables


def _markdown_to_html(content: str) -> str:
    lines = str(content or "").replace("\r\n", "\n").split("\n")
    out: list[str] = []
    in_code = False
    code_lang = ""
    code_buf: list[str] = []
    in_ul = False
    in_ol = False
    i = 0
    n = len(lines)
    sep_re = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$")

    def _close_lists() -> None:
        nonlocal in_ul, in_ol
        if in_ul:
            out.append("</ul>")
            in_ul = False
        if in_ol:
            out.append("</ol>")
            in_ol = False

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if stripped.startswith("```"):
            _close_lists()
            if not in_code:
                in_code = True
                code_lang = html.escape(stripped[3:].strip())
                code_buf = []
            else:
                cls_attr = f' class="language-{code_lang}"' if code_lang else ""
                body = html.escape("\n".join(code_buf))
                out.append(f"<pre><code{cls_attr}>{body}</code></pre>")
                in_code = False
                code_lang = ""
                code_buf = []
            i += 1
            continue

        if in_code:
            code_buf.append(line)
            i += 1
            continue

        # GFM table
        if i + 1 < n and "|" in line and sep_re.match(lines[i + 1]):
            _close_lists()
            headers = [c.strip() for c in line.strip().strip("|").split("|")]
            out.append("<table><thead><tr>" + "".join(f"<th>{_inline_md_to_html(h)}</th>" for h in headers) + "</tr></thead><tbody>")
            i += 2
            while i < n and "|" in lines[i] and lines[i].strip():
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                out.append("<tr>" + "".join(f"<td>{_inline_md_to_html(c)}</td>" for c in cells) + "</tr>")
                i += 1
            out.append("</tbody></table>")
            continue

        if not stripped:
            _close_lists()
            i += 1
            continue

        if re.fullmatch(r"([-*_])\1{2,}", stripped):
            _close_lists()
            out.append("<hr />")
            i += 1
            continue

        hm = re.match(r"^(#{1,6})\s+(.+)$", stripped)
        if hm:
            _close_lists()
            lvl = len(hm.group(1))
            out.append(f"<h{lvl}>{_inline_md_to_html(hm.group(2))}</h{lvl}>")
            i += 1
            continue

        if stripped.startswith(">"):
            _close_lists()
            out.append(f"<blockquote>{_inline_md_to_html(stripped.lstrip('>').strip())}</blockquote>")
            i += 1
            continue

        ulm = re.match(r"^[-*+]\s+(.+)$", stripped)
        if ulm:
            if in_ol:
                out.append("</ol>")
                in_ol = False
            if not in_ul:
                out.append("<ul>")
                in_ul = True
            out.append(f"<li>{_inline_md_to_html(ulm.group(1))}</li>")
            i += 1
            continue

        olm = re.match(r"^\d+\.\s+(.+)$", stripped)
        if olm:
            if in_ul:
                out.append("</ul>")
                in_ul = False
            if not in_ol:
                out.append("<ol>")
                in_ol = True
            out.append(f"<li>{_inline_md_to_html(olm.group(1))}</li>")
            i += 1
            continue

        _close_lists()
        out.append(f"<p>{_inline_md_to_html(stripped)}</p>")
        i += 1

    if in_code:
        out.append(f"<pre><code>{html.escape(chr(10).join(code_buf))}</code></pre>")
    _close_lists()
    return "\n".join(out)


class BloomExtractExt:
    """High-throughput BloomFilter dedup, declarative extraction field pipeline, smart entity extractor, and Markdown toolkit."""

    @staticmethod
    @atomicMg.atomic("BloomExtractExt", outputList=[atomicMg.param("bloom_result", types="Dict")])
    def bloom_filter_manage(
        store_path: str,
        action: str = "add_and_check",
        items: list[str] | str = "",
        capacity: int = 100_000,
        error_rate: float = 0.001,
    ) -> dict[str, Any]:
        """Manage a persistent low-memory BloomFilter for large-scale URL/order/row deduplication."""
        p = Path(store_path).expanduser().resolve()
        act = str(action or "add_and_check").strip().lower()
        item_list = _normalize_items(items)

        if act == "clear":
            if p.exists():
                p.unlink()
            return {"ok": True, "action": "clear", "store_path": str(p), "cleared": True}

        if act == "init":
            bf = _LocalBloomFilter(capacity=capacity, error_rate=error_rate)
            bf.save(p)
            return {
                "ok": True,
                "action": "init",
                "store_path": str(p),
                "capacity": bf.capacity,
                "error_rate": bf.error_rate,
                "bit_size": bf.bit_size,
                "hash_count": bf.hash_count,
                "memory_bytes": len(bf.bits),
            }

        bf = _LocalBloomFilter.load(p, default_capacity=capacity, default_error_rate=error_rate)

        if act == "stats":
            return {
                "ok": True,
                "action": "stats",
                "store_path": str(p),
                "exists": p.exists(),
                "capacity": bf.capacity,
                "error_rate": bf.error_rate,
                "bit_size": bf.bit_size,
                "hash_count": bf.hash_count,
                "item_count": bf.item_count,
                "memory_bytes": len(bf.bits),
                "fill_ratio": bf.estimated_fill_ratio(),
            }

        if act == "check":
            present: list[str] = []
            missing: list[str] = []
            for it in item_list:
                if bf.contains(it):
                    present.append(it)
                else:
                    missing.append(it)
            return {
                "ok": True,
                "action": "check",
                "checked_count": len(item_list),
                "present_items": present,
                "missing_items": missing,
                "present_count": len(present),
                "missing_count": len(missing),
                "item_count": bf.item_count,
            }

        if act in {"add", "add_and_check"}:
            new_items: list[str] = []
            duplicate_items: list[str] = []
            for it in item_list:
                if bf.add(it):
                    new_items.append(it)
                else:
                    duplicate_items.append(it)
            bf.save(p)
            return {
                "ok": True,
                "action": act,
                "store_path": str(p),
                "processed_count": len(item_list),
                "new_items": new_items,
                "duplicate_items": duplicate_items,
                "new_count": len(new_items),
                "duplicate_count": len(duplicate_items),
                "item_count": bf.item_count,
                "memory_bytes": len(bf.bits),
            }

        raise ValueError(f"Unsupported bloom filter action: {action}")

    @staticmethod
    @atomicMg.atomic("BloomExtractExt", outputList=[atomicMg.param("pipeline_result", types="Dict")])
    def field_clean_pipeline(
        values: list[Any] | str,
        rules: list[dict[str, Any]] | str,
    ) -> dict[str, Any]:
        """Apply an ordered declarative post-processing pipeline to extracted web/table field values."""
        if isinstance(values, str):
            raw = values.strip()
            if raw.startswith("["):
                try:
                    parsed_vals = json.loads(raw)
                    item_list = parsed_vals if isinstance(parsed_vals, list) else [values]
                except Exception:
                    item_list = [values]
            else:
                item_list = [values]
        elif isinstance(values, list):
            item_list = list(values)
        else:
            item_list = [values]

        if isinstance(rules, str):
            parsed_rules = json.loads(rules) if rules.strip() else []
        else:
            parsed_rules = list(rules or [])

        current: list[Any] = [("" if v is None else str(v)) for v in item_list]
        applied_steps: list[str] = []

        for rule in parsed_rules:
            if not isinstance(rule, dict):
                continue
            op = str(rule.get("op") or rule.get("type") or "").strip().lower()
            if not op:
                continue
            applied_steps.append(op)

            if op == "trim":
                chars = rule.get("chars")
                current = [str(v).strip(chars) for v in current]
            elif op == "collapse_whitespace":
                current = [re.sub(r"\s+", " ", str(v)).strip() for v in current]
            elif op == "regex_extract":
                pat = re.compile(str(rule.get("pattern") or ""))
                grp = int(rule.get("group", 0))
                default_val = str(rule.get("default", ""))
                next_vals = []
                for v in current:
                    m = pat.search(str(v))
                    next_vals.append(m.group(grp) if m else default_val)
                current = next_vals
            elif op == "regex_replace":
                pat = re.compile(str(rule.get("pattern") or ""))
                repl = str(rule.get("replacement", ""))
                current = [pat.sub(repl, str(v)) for v in current]
            elif op == "prefix":
                px = str(rule.get("value") or "")
                current = [f"{px}{v}" for v in current]
            elif op == "suffix":
                sx = str(rule.get("value") or "")
                current = [f"{v}{sx}" for v in current]
            elif op == "date_normalize":
                fmt = str(rule.get("format") or "%Y-%m-%d")
                current = [_normalize_date_text(str(v), fmt) for v in current]
            elif op == "number_parse":
                next_vals = []
                for v in current:
                    cleaned = re.sub(r"[,，\s¥￥$€£]", "", str(v))
                    m = re.search(r"-?\d+(?:\.\d+)?", cleaned)
                    if not m:
                        next_vals.append(rule.get("default", None))
                    else:
                        num = float(m.group(0))
                        if "万" in str(v):
                            num *= 10_000
                        elif "亿" in str(v):
                            num *= 100_000_000
                        next_vals.append(int(num) if num.is_integer() else round(num, 6))
                current = next_vals
            elif op == "mask_sensitive":
                mk = str(rule.get("kind") or "auto")
                current = [_mask_text(str(v), mk) for v in current]
            elif op == "case":
                mode = str(rule.get("mode") or "lower").lower()
                if mode == "upper":
                    current = [str(v).upper() for v in current]
                elif mode == "title":
                    current = [str(v).title() for v in current]
                else:
                    current = [str(v).lower() for v in current]
            elif op == "default_if_empty":
                dv = rule.get("value", "")
                current = [dv if (v is None or str(v).strip() == "") else v for v in current]
            elif op == "deduplicate":
                seen: set[str] = set()
                deduped = []
                for v in current:
                    sig = json.dumps(v, ensure_ascii=False, sort_keys=True)
                    if sig not in seen:
                        seen.add(sig)
                        deduped.append(v)
                current = deduped
            else:
                raise ValueError(f"Unsupported pipeline op: {op}")

        return {
            "ok": True,
            "input_count": len(item_list),
            "output_count": len(current),
            "applied_steps": applied_steps,
            "values": current,
        }

    @staticmethod
    @atomicMg.atomic("BloomExtractExt", outputList=[atomicMg.param("entities_result", types="Dict")])
    def extract_smart_entities(
        text: str,
        entity_types: str = "phone,email,url,amount,id_card",
    ) -> dict[str, Any]:
        """Extract structured phones, emails, URLs, currency amounts, and valid CN ID cards with overlap disambiguation."""
        src = str(text or "")
        wanted = {t.strip().lower() for t in str(entity_types or "").split(",") if t.strip()}
        if not wanted:
            wanted = {"phone", "email", "url", "amount", "id_card"}

        results: dict[str, list[str]] = {}
        spans: list[dict[str, Any]] = []
        occupied: list[tuple[int, int]] = []

        def _overlaps(start: int, end: int) -> bool:
            return any(not (end <= s or start >= e) for s, e in occupied)

        def _record(kind: str, val: str, start: int, end: int) -> None:
            occupied.append((start, end))
            bucket = results.setdefault(kind, [])
            if val not in bucket:
                bucket.append(val)
            spans.append({"type": kind, "value": val, "start": start, "end": end})

        # Order from highest structural specificity to lowest to prevent overlaps
        if "url" in wanted:
            results["url"] = []
            for m in re.finditer(r"https?://[^\s<>'\"，。；、）】]+", src):
                if not _overlaps(m.start(), m.end()):
                    _record("url", m.group(0).rstrip(".,;:!?)"), m.start(), m.end())

        if "email" in wanted:
            results["email"] = []
            for m in re.finditer(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", src):
                if not _overlaps(m.start(), m.end()):
                    _record("email", m.group(0), m.start(), m.end())

        if "id_card" in wanted:
            results["id_card"] = []
            for m in re.finditer(r"(?<!\d)(\d{17}[\dXx])(?!\d)", src):
                cand = m.group(1)
                if not _overlaps(m.start(), m.end()) and _valid_cn_id_card(cand):
                    _record("id_card", cand.upper(), m.start(), m.end())

        if "phone" in wanted:
            results["phone"] = []
            phone_pat = re.compile(
                r"(?<!\d)(?:(?:\+?86[\s-]?)?1[3-9]\d[\s-]?\d{4}[\s-]?\d{4}|(?:\(0\d{2,3}\)|0\d{2,3})[\s-]?\d{7,8}|\+\d{1,3}[\s-]?\(?\d{1,4}\)?(?:[\s-]?\d{2,4}){2,4})(?!\d)"
            )
            for m in phone_pat.finditer(src):
                cand = m.group(0).strip()
                if cand.count("(") != cand.count(")"):
                    continue
                digits = re.sub(r"\D", "", cand)
                if 7 <= len(digits) <= 15 and not _overlaps(m.start(), m.end()):
                    _record("phone", cand, m.start(), m.end())

        if "amount" in wanted:
            results["amount"] = []
            amt_pat = re.compile(
                r"(?:[¥￥$€£]|RMB\s*|USD\s*|CNY\s*)\d{1,3}(?:,\d{3})*(?:\.\d+)?(?:\s*[万亿])?|\d+(?:\.\d+)?\s*(?:万元|亿元|元|美元|人民币)"
            )
            for m in amt_pat.finditer(src):
                if not _overlaps(m.start(), m.end()):
                    _record("amount", m.group(0).strip(), m.start(), m.end())

        total = sum(len(v) for v in results.values())
        return {
            "ok": True,
            "total_entities": total,
            "entities": results,
            "spans": sorted(spans, key=lambda x: x["start"]),
        }

    @staticmethod
    @atomicMg.atomic("BloomExtractExt", outputList=[atomicMg.param("markdown_result", types="Dict")])
    def markdown_convert(
        content: str,
        mode: str = "to_html",
    ) -> dict[str, Any]:
        """Convert Markdown to HTML/plain text or extract GFM tables & links cleanly with zero external deps."""
        src = str(content or "")
        m = str(mode or "to_html").strip().lower()

        if m == "to_html":
            rendered = _markdown_to_html(src)
            return {"ok": True, "mode": "to_html", "html": rendered, "length": len(rendered)}

        if m == "to_text":
            txt = re.sub(r"```[\s\S]*?```", lambda mo: re.sub(r"^```[^\n]*\n?|\n?```$", "", mo.group(0)), src)
            txt = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", txt)
            txt = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", txt)
            txt = re.sub(r"^#{1,6}\s+", "", txt, flags=re.MULTILINE)
            txt = re.sub(r"[*_~`>]+", "", txt)
            txt = re.sub(r"\n{3,}", "\n\n", txt).strip()
            return {"ok": True, "mode": "to_text", "text": txt, "length": len(txt)}

        if m == "extract_tables":
            tables = _parse_gfm_tables(src.replace("\r\n", "\n").split("\n"))
            return {"ok": True, "mode": "extract_tables", "table_count": len(tables), "tables": tables}

        if m == "extract_links":
            links: list[dict[str, str]] = []
            seen: set[str] = set()
            for mo in re.finditer(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", src):
                url = mo.group(2)
                if url not in seen:
                    seen.add(url)
                    links.append({"label": mo.group(1), "url": url})
            for mo in re.finditer(r"(?<!\()(https?://[^\s<>'\"）\]]+)", src):
                url = mo.group(1).rstrip(".,;:!?)")
                if url not in seen:
                    seen.add(url)
                    links.append({"label": url, "url": url})
            return {"ok": True, "mode": "extract_links", "link_count": len(links), "links": links}

        raise ValueError(f"Unsupported markdown mode: {mode}")
