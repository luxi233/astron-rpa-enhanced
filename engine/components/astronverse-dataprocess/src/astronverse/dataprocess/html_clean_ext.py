"""Zero-dependency HTML sanitizer, clean plain-text extractor, and structured HTML table parser."""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from typing import Any

from astronverse.actionlib.atomic import atomicMg

_DROP_CONTENT_TAGS = {"script", "style", "noscript", "iframe", "object", "embed", "svg"}
_VOID_TAGS = {"br", "hr", "img", "input", "meta", "link"}
_BLOCK_TAGS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "section", "article"}
_SAFE_ATTRS = {"href", "src", "alt", "title", "colspan", "rowspan"}


class _SafeHtmlSanitizer(HTMLParser):
    def __init__(self, allowed_tags: set[str], text_only: bool = False) -> None:
        super().__init__(convert_charrefs=True)
        self.allowed_tags = allowed_tags
        self.text_only = text_only
        self.skip_depth = 0
        self.out: list[str] = []
        self.open_stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in _DROP_CONTENT_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth > 0:
            return
        if self.text_only:
            if t in _BLOCK_TAGS:
                self.out.append("\n")
            return
        if t not in self.allowed_tags:
            return
        cleaned_attrs: list[str] = []
        for attr_name, attr_val in attrs:
            an = (attr_name or "").lower()
            if an.startswith("on") or an not in _SAFE_ATTRS:
                continue
            val = (attr_val or "").strip()
            if an in {"href", "src"}:
                low = re.sub(r"\s+", "", val).lower()
                if low.startswith(("javascript:", "vbscript:", "data:text/html")):
                    continue
            cleaned_attrs.append(f' {an}="{html.escape(val, quote=True)}"')
        self.out.append(f"<{t}{''.join(cleaned_attrs)}>")
        if t not in _VOID_TAGS:
            self.open_stack.append(t)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _DROP_CONTENT_TAGS:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if self.skip_depth > 0:
            return
        if self.text_only:
            if t in _BLOCK_TAGS:
                self.out.append("\n")
            return
        if t in self.allowed_tags and t in self.open_stack:
            while self.open_stack:
                top = self.open_stack.pop()
                self.out.append(f"</{top}>")
                if top == t:
                    break

    def handle_data(self, data: str) -> None:
        if self.skip_depth > 0:
            return
        if self.text_only:
            self.out.append(data)
        else:
            self.out.append(html.escape(data, quote=False))

    def result(self) -> str:
        if not self.text_only:
            while self.open_stack:
                self.out.append(f"</{self.open_stack.pop()}>")
            return "".join(self.out).strip()
        raw = "".join(self.out)
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw.splitlines()]
        compact = "\n".join(ln for ln in lines if ln)
        return re.sub(r"\n{3,}", "\n\n", compact).strip()


class _HtmlTableExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[dict[str, Any]] = []
        self._in_table = 0
        self._skip_depth = 0
        self._cur_rows: list[tuple[bool, list[str]]] = []
        self._cur_row: list[str] | None = None
        self._cur_row_is_header = False
        self._in_cell = False
        self._cell_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in _DROP_CONTENT_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "table":
            self._in_table += 1
            if self._in_table == 1:
                self._cur_rows = []
        elif self._in_table == 1 and t == "tr":
            self._cur_row = []
            self._cur_row_is_header = False
        elif self._in_table == 1 and t in {"th", "td"} and self._cur_row is not None:
            self._in_cell = True
            self._cell_buf = []
            if t == "th":
                self._cur_row_is_header = True

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _DROP_CONTENT_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth > 0:
            return
        if self._in_table == 1 and t in {"th", "td"} and self._in_cell and self._cur_row is not None:
            txt = re.sub(r"\s+", " ", "".join(self._cell_buf)).strip()
            self._cur_row.append(txt)
            self._in_cell = False
            self._cell_buf = []
        elif self._in_table == 1 and t == "tr" and self._cur_row is not None:
            if any(c != "" for c in self._cur_row):
                self._cur_rows.append((self._cur_row_is_header, self._cur_row))
            self._cur_row = None
        elif t == "table" and self._in_table > 0:
            if self._in_table == 1 and self._cur_rows:
                first_is_hdr, first_vals = self._cur_rows[0]
                if first_is_hdr:
                    headers = first_vals
                    body_rows = [r for _, r in self._cur_rows[1:]]
                else:
                    headers = first_vals
                    body_rows = [r for _, r in self._cur_rows[1:]]
                self.tables.append({"headers": headers, "rows": body_rows, "row_count": len(body_rows)})
            self._in_table -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_cell:
            self._cell_buf.append(data)


class HtmlCleanExt:
    """Clean-room HTML sanitizer, readable plain-text extractor, and structured table parser."""

    @staticmethod
    @atomicMg.atomic("HtmlCleanExt", outputList=[atomicMg.param("html_result", types="Dict")])
    def clean_html(
        html_content: str,
        mode: str = "sanitize",
        allowed_tags: str = "p,br,b,strong,i,em,ul,ol,li,a,table,thead,tbody,tr,th,td,h1,h2,h3,h4,h5,h6,code,pre,blockquote",
    ) -> dict[str, Any]:
        """Sanitize untrusted HTML by stripping scripts/styles/event handlers, or extract clean plain text."""
        src = str(html_content or "")
        m = str(mode or "sanitize").strip().lower()
        tags = {t.strip().lower() for t in str(allowed_tags or "").split(",") if t.strip()}
        parser = _SafeHtmlSanitizer(allowed_tags=tags, text_only=(m == "text"))
        parser.feed(src)
        parser.close()
        cleaned = parser.result()
        return {
            "ok": True,
            "mode": m,
            "input_length": len(src),
            "output_length": len(cleaned),
            "output": cleaned,
        }

    @staticmethod
    @atomicMg.atomic("HtmlCleanExt", outputList=[atomicMg.param("tables_result", types="Dict")])
    def extract_html_tables(html_content: str) -> dict[str, Any]:
        """Extract all HTML <table> structures into headers and 2D row lists."""
        parser = _HtmlTableExtractor()
        parser.feed(str(html_content or ""))
        parser.close()
        return {
            "ok": True,
            "table_count": len(parser.tables),
            "tables": parser.tables,
        }
