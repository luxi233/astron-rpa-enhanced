"""Enterprise Web Automation extensions: Semantic HTML Table Cell Addressing, Shadow DOM Piercing, SAP Fiori/Salesforce LWC Selectors & Tab Entrancy Guard."""

from __future__ import annotations

import json
import re
import threading
import time
from html.parser import HTMLParser
from typing import Any

from astronverse.actionlib import AtomicLevel
from astronverse.actionlib.atomic import atomicMg


class _GridTableParser(HTMLParser):
    """Stdlib HTML table parser expanding colspan/rowspan into a clean 2D grid per <table>."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._in_table = 0
        self._cur_rows: list[list[tuple[str, int, int, bool]]] = []
        self._cur_row: list[tuple[str, int, int, bool]] | None = None
        self._in_cell = False
        self._cell_buf: list[str] = []
        self._cell_colspan = 1
        self._cell_rowspan = 1
        self._cell_is_th = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "table":
            if self._in_table == 0:
                self._cur_rows = []
            self._in_table += 1
        elif self._in_table == 1 and t == "tr":
            self._cur_row = []
        elif self._in_table == 1 and t in ("td", "th") and self._cur_row is not None:
            amap = {k.lower(): (v or "") for k, v in attrs}
            self._in_cell = True
            self._cell_buf = []
            self._cell_is_th = t == "th"
            try:
                self._cell_colspan = max(1, int(amap.get("colspan", "1") or "1"))
            except ValueError:
                self._cell_colspan = 1
            try:
                self._cell_rowspan = max(1, int(amap.get("rowspan", "1") or "1"))
            except ValueError:
                self._cell_rowspan = 1

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._in_table == 1 and t in ("td", "th") and self._in_cell and self._cur_row is not None:
            text = re.sub(r"\s+", " ", "".join(self._cell_buf)).strip()
            self._cur_row.append((text, self._cell_colspan, self._cell_rowspan, self._cell_is_th))
            self._in_cell = False
        elif self._in_table == 1 and t == "tr" and self._cur_row is not None:
            if self._cur_row:
                self._cur_rows.append(self._cur_row)
            self._cur_row = None
        elif t == "table" and self._in_table > 0:
            self._in_table -= 1
            if self._in_table == 0:
                self.tables.append(self._expand_grid(self._cur_rows))

    @staticmethod
    def _expand_grid(raw_rows: list[list[tuple[str, int, int, bool]]]) -> list[list[str]]:
        grid: list[list[str]] = []
        occupied: dict[tuple[int, int], str] = {}
        for r_idx, row in enumerate(raw_rows):
            c_idx = 0
            out_row: list[str] = []
            for text, cs, rs, _is_th in row:
                while (r_idx, c_idx) in occupied:
                    out_row.append(occupied[(r_idx, c_idx)])
                    c_idx += 1
                for dr in range(rs):
                    for dc in range(cs):
                        if dr == 0:
                            out_row.append(text)
                        else:
                            occupied[(r_idx + dr, c_idx + dc)] = text
                c_idx += cs
            while (r_idx, c_idx) in occupied:
                out_row.append(occupied[(r_idx, c_idx)])
                c_idx += 1
            grid.append(out_row)
        return grid


class TabEntrancyGuard:
    """Thread-safe per-tab non-reentrant mutex with TTL expiry preventing concurrent tab action races."""

    _lock = threading.Lock()
    _held: dict[str, dict[str, Any]] = {}

    @classmethod
    def _purge_expired(cls, now: float) -> None:
        expired = [tid for tid, info in cls._held.items() if now >= float(info["expires_at"])]
        for tid in expired:
            del cls._held[tid]

    @classmethod
    def acquire(cls, tab_id: str, *, owner: str = "rpa", ttl_seconds: float = 30.0) -> dict[str, Any]:
        tid = str(tab_id or "").strip()
        if not tid:
            raise ValueError("tab_id is required")
        now = time.time()
        with cls._lock:
            cls._purge_expired(now)
            cur = cls._held.get(tid)
            if cur is not None:
                return {
                    "acquired": False,
                    "tab_id": tid,
                    "held_by": cur["owner"],
                    "reason": "tab_busy_reentrancy_blocked",
                    "expires_at": cur["expires_at"],
                }
            exp = now + max(0.5, float(ttl_seconds))
            cls._held[tid] = {"owner": owner or "rpa", "acquired_at": now, "expires_at": exp}
            return {"acquired": True, "tab_id": tid, "owner": owner or "rpa", "expires_at": exp}

    @classmethod
    def release(cls, tab_id: str, *, owner: str = "") -> dict[str, Any]:
        tid = str(tab_id or "").strip()
        with cls._lock:
            cur = cls._held.get(tid)
            if cur is None:
                return {"released": False, "tab_id": tid, "reason": "not_held"}
            if owner and cur["owner"] != owner:
                return {"released": False, "tab_id": tid, "reason": f"held_by_other_owner:{cur['owner']}"}
            del cls._held[tid]
            return {"released": True, "tab_id": tid}

    @classmethod
    def status(cls, tab_id: str = "") -> dict[str, Any]:
        now = time.time()
        with cls._lock:
            cls._purge_expired(now)
            if tab_id:
                cur = cls._held.get(tab_id)
                return {"tab_id": tab_id, "locked": cur is not None, "info": dict(cur) if cur else None}
            return {"locked_count": len(cls._held), "locks": {k: dict(v) for k, v in cls._held.items()}}


def _matches_label(candidate: str, needle: str, exact: bool) -> bool:
    c = str(candidate or "").strip().lower()
    n = str(needle or "").strip().lower()
    if not n:
        return False
    return (c == n) if exact else (n in c)


_SAP_VOLATILE_PREFIX_RE = re.compile(r"^(?:__[a-z]+\d+--|application-[a-zA-Z0-9_-]+---)")


class EnterpriseWebExt:
    """Semantic HTML table addressing, Shadow DOM piercing, SAP Fiori / Salesforce LWC selectors & tab entrancy guard."""

    @staticmethod
    @atomicMg.atomic(
        "EnterpriseWebExt",
        inputList=[
            atomicMg.param("html", types="Str"),
            atomicMg.param("row_name", types="Str"),
            atomicMg.param("col_name", types="Str"),
            atomicMg.param("table_index", types="Int", required=False, level=AtomicLevel.NORMAL),
            atomicMg.param("exact_match", types="Bool", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("cell_result", types="Dict")],
    )
    def locate_semantic_table_cell(
        html: str,
        row_name: str,
        col_name: str,
        table_index: int = 0,
        exact_match: bool = False,
    ) -> dict[str, Any]:
        """Locate an HTML table cell semantically by row header name + column header name (colspan/rowspan aware)."""
        parser = _GridTableParser()
        parser.feed(str(html or ""))
        if not parser.tables:
            return {"found": False, "reason": "No <table> element found in HTML"}
        t_idx = int(table_index)
        if t_idx < 0 or t_idx >= len(parser.tables):
            return {"found": False, "reason": f"table_index {t_idx} out of range (0..{len(parser.tables) - 1})"}

        grid = parser.tables[t_idx]
        if len(grid) < 2:
            return {"found": False, "reason": "Table has fewer than 2 rows"}

        headers = grid[0]
        col_idx = next((i for i, h in enumerate(headers) if _matches_label(h, col_name, exact_match)), -1)
        if col_idx < 0:
            return {"found": False, "reason": f"Column '{col_name}' not found", "headers": headers}

        for r_idx in range(1, len(grid)):
            row = grid[r_idx]
            if any(_matches_label(cell, row_name, exact_match) for cell in row):
                val = row[col_idx] if col_idx < len(row) else ""
                return {
                    "found": True,
                    "value": val,
                    "table_index": t_idx,
                    "row_index": r_idx + 1,
                    "col_index": col_idx + 1,
                    "matched_column": headers[col_idx],
                    "row_values": row,
                    "css_selector": f"table:nth-of-type({t_idx + 1}) tr:nth-of-type({r_idx + 1}) td:nth-of-type({col_idx + 1})",
                    "xpath_selector": f"(//table)[{t_idx + 1}]//tr[{r_idx + 1}]/*[{col_idx + 1}]",
                }

        return {"found": False, "reason": f"Row matching '{row_name}' not found", "headers": headers}

    @staticmethod
    @atomicMg.atomic(
        "EnterpriseWebExt",
        inputList=[
            atomicMg.param("selector_chain", types="Any"),
            atomicMg.param("action", types="Str", required=False),
            atomicMg.param("value", types="Str", required=False, level=AtomicLevel.NORMAL),
        ],
        outputList=[atomicMg.param("script_bundle", types="Dict")],
    )
    def build_shadow_piercing_js(
        selector_chain: list[str] | str,
        action: str = "query",
        value: str = "",
    ) -> dict[str, Any]:
        """Generate a self-contained JS snippet that pierces arbitrarily nested Shadow DOM roots."""
        if isinstance(selector_chain, str):
            parts = [p.strip() for p in selector_chain.split(">>>") if p.strip()]
        else:
            parts = [str(p).strip() for p in (selector_chain or []) if str(p).strip()]
        if not parts:
            raise ValueError("selector_chain must contain at least one CSS selector")

        act = str(action or "query").strip().lower()
        chain_json = json.dumps(parts, ensure_ascii=False)
        val_json = json.dumps(str(value or ""), ensure_ascii=False)
        js = (
            "(function(){\n"
            f"  const chain = {chain_json};\n"
            "  let root = document;\n"
            "  let el = null;\n"
            "  for (let i = 0; i < chain.length; i++) {\n"
            "    if (!root || !root.querySelector) return {found: false, failedAt: i, selector: chain[i]};\n"
            "    el = root.querySelector(chain[i]);\n"
            "    if (!el) return {found: false, failedAt: i, selector: chain[i]};\n"
            "    if (i < chain.length - 1) {\n"
            "      root = el.shadowRoot || el;\n"
            "    }\n"
            "  }\n"
            f"  const act = {json.dumps(act)};\n"
            "  if (act === 'click') { el.click(); return {found: true, action: 'click', tag: el.tagName}; }\n"
            f"  if (act === 'set_value') {{ el.value = {val_json}; el.dispatchEvent(new Event('input', {{bubbles: true, composed: true}})); el.dispatchEvent(new Event('change', {{bubbles: true, composed: true}})); return {{found: true, action: 'set_value', value: el.value}}; }}\n"
            "  const r = el.getBoundingClientRect ? el.getBoundingClientRect() : {x:0,y:0,width:0,height:0};\n"
            "  return {found: true, tag: el.tagName, text: (el.innerText || el.textContent || '').trim(), bbox: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]};\n"
            "})()"
        )
        return {"depth": len(parts), "selector_chain": parts, "action": act, "js_code": js}

    @staticmethod
    @atomicMg.atomic(
        "EnterpriseWebExt",
        inputList=[
            atomicMg.param("framework", types="Str"),
            atomicMg.param("element_attrs", types="Any"),
        ],
        outputList=[atomicMg.param("selector_plan", types="Dict")],
    )
    def build_enterprise_selector(
        framework: str,
        element_attrs: dict[str, Any] | str,
    ) -> dict[str, Any]:
        """Build dynamic-ID-resilient selectors for SAP Fiori (SAPUI5) or Salesforce Lightning (LWC) web controls."""
        attrs = json.loads(element_attrs) if isinstance(element_attrs, str) else dict(element_attrs or {})
        fw = str(framework or "sap_fiori").strip().lower()
        selectors: list[dict[str, Any]] = []
        notes: list[str] = []

        if fw in ("sap_fiori", "sapui5", "sap"):
            sap_id = str(attrs.get("data-sap-ui") or attrs.get("id") or "").strip()
            if sap_id:
                stripped = _SAP_VOLATILE_PREFIX_RE.sub("", sap_id)
                if stripped and stripped != sap_id:
                    selectors.append({"priority": 1, "kind": "sap_stable_suffix", "css": f"[data-sap-ui$='--{stripped}'], [id$='--{stripped}']"})
                    notes.append(f"Stripped volatile SAPUI5 view prefix from '{sap_id}' -> suffix '--{stripped}'")
                else:
                    selectors.append({"priority": 1, "kind": "sap_exact", "css": f"[data-sap-ui='{sap_id}']"})
            if attrs.get("aria-label"):
                selectors.append({"priority": 2, "kind": "aria_label", "css": f"[aria-label='{attrs['aria-label']}']"})
            if attrs.get("title"):
                selectors.append({"priority": 3, "kind": "title", "css": f"[title='{attrs['title']}']"})
            probe_js = (
                "(function(el){ if(!window.sap||!sap.ui||!sap.ui.getCore) return null; "
                "const host=el.closest('[data-sap-ui]'); if(!host) return null; "
                "const ctrl=sap.ui.getCore().byId(host.getAttribute('data-sap-ui')); "
                "return ctrl ? {id: ctrl.getId(), type: ctrl.getMetadata().getName()} : null; })"
            )
            return {"framework": "sap_fiori", "selectors": selectors, "notes": notes, "page_world_probe_js": probe_js}

        if fw in ("salesforce", "lwc", "sfdc"):
            tag = str(attrs.get("tag") or "lightning-button").strip().lower()
            if attrs.get("data-target-selection-name"):
                selectors.append(
                    {"priority": 1, "kind": "sfdc_target_selection", "css": f"[data-target-selection-name='{attrs['data-target-selection-name']}']"}
                )
            if attrs.get("name"):
                selectors.append({"priority": 2, "kind": "lwc_name", "css": f"{tag}[name='{attrs['name']}']"})
            if attrs.get("aria-label"):
                selectors.append({"priority": 3, "kind": "aria_label", "css": f"[aria-label='{attrs['aria-label']}']"})
            if attrs.get("label"):
                selectors.append({"priority": 4, "kind": "lwc_label", "css": f"{tag}[label='{attrs['label']}']"})
            notes.append("Avoided volatile LWC scope tokens (lwc-*) and Aura rendered-by IDs")
            return {"framework": "salesforce_lwc", "selectors": selectors, "notes": notes, "shadow_dom_required": tag.startswith("lightning-")}

        raise ValueError(f"Unsupported enterprise web framework: {framework}")

    @staticmethod
    @atomicMg.atomic(
        "EnterpriseWebExt",
        inputList=[
            atomicMg.param("tab_id", types="Str"),
            atomicMg.param("action", types="Str", required=False),
            atomicMg.param("owner", types="Str", required=False),
            atomicMg.param("ttl_seconds", types="Float", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("lock_state", types="Dict")],
    )
    def manage_tab_entrancy_lock(
        tab_id: str,
        action: str = "acquire",
        owner: str = "rpa",
        ttl_seconds: float = 30.0,
    ) -> dict[str, Any]:
        """Acquire, release, or inspect a per-tab non-reentrant mutex to prevent concurrent browser tab races."""
        act = str(action or "acquire").strip().lower()
        if act == "release":
            return TabEntrancyGuard.release(tab_id, owner=owner)
        if act == "status":
            return TabEntrancyGuard.status(tab_id)
        return TabEntrancyGuard.acquire(tab_id, owner=owner, ttl_seconds=ttl_seconds)

    @staticmethod
    @atomicMg.atomic(
        "EnterpriseWebExt",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("selector_chain", types="Any"),
            atomicMg.param("action", types="Str", required=False),
            atomicMg.param("value", types="Str", required=False),
            atomicMg.param("owner", types="Str", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("exec_result", types="Dict")],
    )
    def execute_shadow_piercing_action(
        session_id: str,
        selector_chain: list[str] | str,
        action: str = "query",
        value: str = "",
        owner: str = "rpa",
    ) -> dict[str, Any]:
        """Execute a Shadow DOM piercing action directly on a live ControlledBrowser CDP session with TabEntrancyGuard locking."""
        sid = str(session_id or "").strip()
        if not sid:
            raise ValueError("session_id is required to execute live Shadow DOM piercing")
        bundle = EnterpriseWebExt.build_shadow_piercing_js(selector_chain=selector_chain, action=action, value=value)
        lock_res = TabEntrancyGuard.acquire(sid, owner=owner, ttl_seconds=30.0)
        if not lock_res.get("acquired", False):
            raise RuntimeError(f"Tab '{sid}' is currently locked by another owner: {lock_res.get('holder')}")
        try:
            from astronverse.browser.core.cdp_backend import ControlledBrowser

            eval_res = ControlledBrowser.execute_js(session_id=sid, script=bundle["js_code"])
            return {
                "ok": True,
                "live": True,
                "session_id": sid,
                "action": bundle["action"],
                "depth": bundle["depth"],
                "result": eval_res,
            }
        finally:
            TabEntrancyGuard.release(sid, owner=owner)
