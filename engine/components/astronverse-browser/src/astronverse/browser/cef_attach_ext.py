"""Embedded CEF / Electron / WebView2 desktop browser CDP discovery and attachment atomics."""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Callable
from typing import Any

from astronverse.actionlib.atomic import atomicMg

_DEFAULT_CEF_PORTS = [9222, 9223, 9229, 9333, 9515, 8088, 19222]


def _default_http_get(url: str, timeout: float = 0.8) -> tuple[int, str]:
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return int(resp.status), resp.read().decode("utf-8", errors="replace")


class CefBridgeExt:
    """Attach to embedded Chromium (CEF / Electron / WebView2) pages inside desktop apps via CDP."""

    @staticmethod
    @atomicMg.atomic(
        "CefBridgeExt",
        inputList=[
            atomicMg.param("ports", types="List", required=False),
            atomicMg.param("host", types="Str", required=False),
            atomicMg.param("timeout", types="Float", required=False),
        ],
        outputList=[atomicMg.param("cef_targets", types="Dict")],
    )
    def discover_cef_targets(
        ports: list[int] | None = None,
        host: str = "127.0.0.1",
        timeout: float = 0.6,
        _http_get: Callable[[str, float], tuple[int, str]] | None = None,
    ) -> dict[str, Any]:
        """Scan candidate local CDP debug ports to discover embedded CEF/Electron/WebView2 targets."""
        getter = _http_get or _default_http_get
        scan_ports = [int(p) for p in (ports or _DEFAULT_CEF_PORTS) if 1 <= int(p) <= 65535]
        discovered: list[dict[str, Any]] = []

        for port in scan_ports:
            base = f"http://{host}:{port}"
            try:
                st_ver, txt_ver = getter(f"{base}/json/version", float(timeout))
                if st_ver != 200:
                    continue
                ver_info = json.loads(txt_ver) if txt_ver.strip() else {}
                st_lst, txt_lst = getter(f"{base}/json/list", float(timeout))
                raw_pages = json.loads(txt_lst) if (st_lst == 200 and txt_lst.strip()) else []
                pages = [
                    {
                        "id": str(pg.get("id", "")),
                        "type": str(pg.get("type", "")),
                        "title": str(pg.get("title", "")),
                        "url": str(pg.get("url", "")),
                        "ws_url": str(pg.get("webSocketDebuggerUrl", "")),
                    }
                    for pg in raw_pages
                    if isinstance(pg, dict)
                ]
                discovered.append({
                    "port": port,
                    "endpoint": base,
                    "browser": str(ver_info.get("Browser", "")),
                    "protocol_version": str(ver_info.get("Protocol-Version", "")),
                    "browser_ws_url": str(ver_info.get("webSocketDebuggerUrl", "")),
                    "page_count": len(pages),
                    "pages": pages,
                })
            except Exception:
                continue

        return {
            "ok": True,
            "scanned_ports": scan_ports,
            "endpoint_count": len(discovered),
            "endpoints": discovered,
        }

    @staticmethod
    @atomicMg.atomic(
        "CefBridgeExt",
        inputList=[
            atomicMg.param("exe_path", types="Str"),
            atomicMg.param("debug_port", types="Int", required=False),
            atomicMg.param("user_data_dir", types="Str", required=False),
            atomicMg.param("extra_args", types="List", required=False),
        ],
        outputList=[atomicMg.param("launch_spec", types="Dict")],
    )
    def build_cef_launch_args(
        exe_path: str,
        debug_port: int = 9222,
        user_data_dir: str = "",
        extra_args: list[str] | None = None,
    ) -> dict[str, Any]:
        """Build a remote-debugging launch specification for Electron/CEF/WebView2 desktop apps."""
        exe = str(exe_path or "").strip()
        if not exe:
            raise ValueError("exe_path is required")
        port = int(debug_port)
        if not (1024 <= port <= 65535):
            raise ValueError("debug_port must be in 1024..65535")
        args = [f"--remote-debugging-port={port}", "--remote-allow-origins=*"]
        if user_data_dir.strip():
            args.append(f"--user-data-dir={user_data_dir.strip()}")
        for item in extra_args or []:
            s = str(item).strip()
            if s:
                args.append(s)
        return {
            "ok": True,
            "exe_path": exe,
            "debug_port": port,
            "cdp_http_url": f"http://127.0.0.1:{port}",
            "args": args,
            "command": [exe, *args],
            "env": {"WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS": f"--remote-debugging-port={port}"},
        }

    @staticmethod
    @atomicMg.atomic(
        "CefBridgeExt",
        inputList=[
            atomicMg.param("debug_port", types="Int"),
            atomicMg.param("url_contains", types="Str", required=False),
            atomicMg.param("title_contains", types="Str", required=False),
            atomicMg.param("host", types="Str", required=False),
        ],
        outputList=[atomicMg.param("attach_result", types="Dict")],
    )
    def attach_cef_page(
        debug_port: int,
        url_contains: str = "",
        title_contains: str = "",
        host: str = "127.0.0.1",
        _http_get: Callable[[str, float], tuple[int, str]] | None = None,
    ) -> dict[str, Any]:
        """Select a matching embedded CEF/Electron page target on a CDP port and return its attach metadata."""
        disc = CefBridgeExt.discover_cef_targets(ports=[int(debug_port)], host=host, _http_get=_http_get)
        if not disc["endpoints"]:
            return {"ok": False, "matched": False, "reason": f"no_cdp_endpoint_on_port_{debug_port}"}
        ep = disc["endpoints"][0]
        url_kw = str(url_contains or "").strip().lower()
        title_kw = str(title_contains or "").strip().lower()

        candidates = [p for p in ep["pages"] if p.get("type") in {"page", "webview", ""}]
        for pg in candidates:
            if url_kw and url_kw not in pg["url"].lower():
                continue
            if title_kw and title_kw not in pg["title"].lower():
                continue
            return {
                "ok": True,
                "matched": True,
                "port": int(debug_port),
                "cdp_http_url": ep["endpoint"],
                "browser": ep["browser"],
                "target": pg,
            }
        return {"ok": False, "matched": False, "reason": "no_matching_page", "available_pages": candidates}
