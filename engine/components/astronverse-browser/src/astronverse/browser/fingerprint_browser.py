"""Fingerprint browser CDP adapters (BitBrowser, AdsPower, Ziniao/HubStudio), isolated stealth profiles, and XHR listeners."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests
from astronverse.actionlib.atomic import atomicMg


def build_stealth_init_script(
    hardware_concurrency: int = 8,
    platform_str: str = "Win32",
    languages: list[str] | None = None,
    webgl_vendor: str = "Intel Inc.",
    webgl_renderer: str = "Intel Iris OpenGL Engine",
    canvas_noise_seed: int = 0,
) -> str:
    """Generate a JavaScript stealth init script to normalize fingerprint properties."""
    langs = json.dumps(languages or ["zh-CN", "zh", "en"])
    seed = int(canvas_noise_seed) % 7
    return (
        "(() => {\n"
        "  try { Object.defineProperty(navigator, 'webdriver', { get: () => undefined }); } catch (e) {}\n"
        f"  try {{ Object.defineProperty(navigator, 'hardwareConcurrency', {{ get: () => {int(hardware_concurrency)} }}); }} catch (e) {{}}\n"
        f"  try {{ Object.defineProperty(navigator, 'platform', {{ get: () => {json.dumps(platform_str)} }}); }} catch (e) {{}}\n"
        f"  try {{ Object.defineProperty(navigator, 'languages', {{ get: () => {langs} }}); }} catch (e) {{}}\n"
        "  try {\n"
        "    const origGetParam = WebGLRenderingContext.prototype.getParameter;\n"
        "    WebGLRenderingContext.prototype.getParameter = function(param) {\n"
        f"      if (param === 37445) return {json.dumps(webgl_vendor)};\n"
        f"      if (param === 37446) return {json.dumps(webgl_renderer)};\n"
        "      return origGetParam.apply(this, arguments);\n"
        "    };\n"
        "  } catch (e) {}\n"
        f"  if ({seed} > 0) {{\n"
        "    try {\n"
        "      const origToDataURL = HTMLCanvasElement.prototype.toDataURL;\n"
        "      HTMLCanvasElement.prototype.toDataURL = function() {\n"
        "        const ctx = this.getContext('2d');\n"
        f"        if (ctx && this.width > 0 && this.height > 0) {{ ctx.fillStyle = 'rgba(1,1,1,0.001)'; ctx.fillRect(0, 0, {seed}, 1); }}\n"
        "        return origToDataURL.apply(this, arguments);\n"
        "      };\n"
        "    } catch (e) {}\n"
        "  }\n"
        "})();\n"
    )


class FingerprintBrowser:
    """Multi-shop fingerprint browser CDP connectors and real-time XHR/Fetch listeners."""

    @staticmethod
    @atomicMg.atomic(
        "FingerprintBrowser",
        inputList=[
            atomicMg.param("profile_id", types="Str"),
            atomicMg.param("api_base", types="Str", required=False),
            atomicMg.param("args", types="List", required=False),
            atomicMg.param("attach_cdp", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("browser_session", types="Dict")],
    )
    def open_bitbrowser(
        profile_id: str,
        api_base: str = "http://127.0.0.1:54345",
        args: list[str] | None = None,
        attach_cdp: bool = False,
        _http_post: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Launch a BitBrowser (比特浏览器) profile via its local API and return CDP endpoint details."""
        url = f"{api_base.rstrip('/')}/browser/open"
        payload: dict[str, Any] = {"id": profile_id, "args": list(args or []), "loadExtensions": True}
        if _http_post is not None:
            resp_json = _http_post(url, payload)
        else:
            r = requests.post(url, json=payload, timeout=30)
            r.raise_for_status()
            resp_json = r.json()

        if not resp_json.get("success", False):
            raise RuntimeError(f"BitBrowser open failed: {resp_json.get('msg', resp_json)}")
        data = resp_json.get("data") or {}
        ws_url = str(data.get("ws") or "")
        http_addr = str(data.get("http") or "")
        session_id = ""
        if attach_cdp and (ws_url or http_addr):
            from astronverse.browser.core.cdp_backend import ControlledBrowser

            res = ControlledBrowser.attach_cdp(cdp_url=ws_url or f"http://{http_addr}")
            session_id = str(res.get("session_id") or "")
        return {
            "provider": "bitbrowser",
            "profile_id": profile_id,
            "ws_endpoint": ws_url,
            "http_debug_addr": http_addr,
            "pid": data.get("pid"),
            "session_id": session_id,
        }

    @staticmethod
    @atomicMg.atomic(
        "FingerprintBrowser",
        inputList=[
            atomicMg.param("profile_id", types="Str"),
            atomicMg.param("api_base", types="Str", required=False),
        ],
        outputList=[atomicMg.param("closed", types="Bool")],
    )
    def close_bitbrowser(
        profile_id: str,
        api_base: str = "http://127.0.0.1:54345",
        _http_post: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> bool:
        """Close a running BitBrowser profile via local API."""
        url = f"{api_base.rstrip('/')}/browser/close"
        payload = {"id": profile_id}
        if _http_post is not None:
            resp_json = _http_post(url, payload)
        else:
            r = requests.post(url, json=payload, timeout=15)
            r.raise_for_status()
            resp_json = r.json()
        return bool(resp_json.get("success", False))

    @staticmethod
    @atomicMg.atomic(
        "FingerprintBrowser",
        inputList=[
            atomicMg.param("user_id", types="Str"),
            atomicMg.param("api_base", types="Str", required=False),
            atomicMg.param("attach_cdp", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("browser_session", types="Dict")],
    )
    def open_adspower(
        user_id: str,
        api_base: str = "http://local.adspower.net:50325",
        attach_cdp: bool = False,
        _http_get: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Start an AdsPower browser environment and return its Puppeteer/CDP WebSocket endpoint."""
        url = f"{api_base.rstrip('/')}/api/v1/browser/start"
        params = {"user_id": user_id}
        if _http_get is not None:
            resp_json = _http_get(url, params)
        else:
            r = requests.get(url, params=params, timeout=30)
            r.raise_for_status()
            resp_json = r.json()

        if int(resp_json.get("code", -1)) != 0:
            raise RuntimeError(f"AdsPower start failed: {resp_json.get('msg', resp_json)}")
        data = resp_json.get("data") or {}
        ws_obj = data.get("ws") or {}
        ws_url = str(ws_obj.get("puppeteer") or "")
        debug_port = str(data.get("debug_port") or "")
        session_id = ""
        if attach_cdp and (ws_url or debug_port):
            from astronverse.browser.core.cdp_backend import ControlledBrowser

            res = ControlledBrowser.attach_cdp(cdp_url=ws_url or f"http://127.0.0.1:{debug_port}")
            session_id = str(res.get("session_id") or "")
        return {
            "provider": "adspower",
            "user_id": user_id,
            "ws_endpoint": ws_url,
            "debug_port": debug_port,
            "webdriver": str(data.get("webdriver") or ""),
            "session_id": session_id,
        }

    @staticmethod
    @atomicMg.atomic(
        "FingerprintBrowser",
        inputList=[
            atomicMg.param("user_id", types="Str"),
            atomicMg.param("api_base", types="Str", required=False),
        ],
        outputList=[atomicMg.param("closed", types="Bool")],
    )
    def close_adspower(
        user_id: str,
        api_base: str = "http://local.adspower.net:50325",
        _http_get: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> bool:
        """Stop a running AdsPower browser profile."""
        url = f"{api_base.rstrip('/')}/api/v1/browser/stop"
        params = {"user_id": user_id}
        if _http_get is not None:
            resp_json = _http_get(url, params)
        else:
            r = requests.get(url, params=params, timeout=15)
            r.raise_for_status()
            resp_json = r.json()
        return int(resp_json.get("code", -1)) == 0

    @staticmethod
    @atomicMg.atomic(
        "FingerprintBrowser",
        inputList=[
            atomicMg.param("provider", types="Str"),
            atomicMg.param("api_url", types="Str"),
            atomicMg.param("payload", types="Dict", required=False),
            atomicMg.param("headers", types="Dict", required=False),
        ],
        outputList=[atomicMg.param("browser_session", types="Dict")],
    )
    def open_custom_fingerprint_browser(
        provider: str,
        api_url: str,
        payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        _http_post: Callable[[str, dict[str, Any], dict[str, str]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Connect to Ziniao (紫鸟), HubStudio, or any custom fingerprint browser local API returning a CDP endpoint."""
        body = dict(payload or {})
        hdrs = dict(headers or {})
        if _http_post is not None:
            raw = _http_post(api_url, body, hdrs)
        else:
            r = requests.post(api_url, json=body, headers=hdrs, timeout=30)
            r.raise_for_status()
            raw = r.json()
        data = raw.get("data") if isinstance(raw.get("data"), dict) else raw
        ws_val = data.get("ws") or data.get("wsEndpoint") or data.get("cdp_ws") or ""
        if isinstance(ws_val, dict):
            ws_val = ws_val.get("puppeteer") or ws_val.get("selenium") or ""
        debug_port = str(data.get("debuggingPort") or data.get("debug_port") or data.get("port") or "")
        return {
            "provider": provider.strip().lower() or "custom",
            "ws_endpoint": str(ws_val),
            "debug_port": debug_port,
            "raw": raw,
        }

    @staticmethod
    @atomicMg.atomic(
        "FingerprintBrowser",
        inputList=[
            atomicMg.param("profile_name", types="Str"),
            atomicMg.param("profile_root", types="Str", required=False),
            atomicMg.param("proxy_server", types="Str", required=False),
            atomicMg.param("user_agent", types="Str", required=False),
            atomicMg.param("timezone_id", types="Str", required=False),
            atomicMg.param("locale", types="Str", required=False),
            atomicMg.param("viewport_width", types="Int", required=False),
            atomicMg.param("viewport_height", types="Int", required=False),
            atomicMg.param("canvas_noise_seed", types="Int", required=False),
        ],
        outputList=[atomicMg.param("profile_spec", types="Dict")],
    )
    def build_isolated_profile_config(
        profile_name: str,
        profile_root: str = "",
        proxy_server: str = "",
        user_agent: str = "",
        timezone_id: str = "Asia/Shanghai",
        locale: str = "zh-CN",
        viewport_width: int = 1440,
        viewport_height: int = 900,
        canvas_noise_seed: int = 1,
    ) -> dict[str, Any]:
        """Build an isolated multi-shop Chromium profile directory, launch args, and stealth init script."""
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", profile_name.strip()) or "shop_default"
        root = Path(profile_root).expanduser().resolve() if profile_root.strip() else (Path.home() / ".astron-rpa" / "browser_profiles")
        profile_dir = root / safe
        profile_dir.mkdir(parents=True, exist_ok=True)

        launch_args = [
            f"--user-data-dir={profile_dir}",
            "--disable-blink-features=AutomationControlled",
            f"--window-size={int(viewport_width)},{int(viewport_height)}",
            f"--lang={locale}",
        ]
        if proxy_server.strip():
            launch_args.append(f"--proxy-server={proxy_server.strip()}")
        if user_agent.strip():
            launch_args.append(f"--user-agent={user_agent.strip()}")

        stealth_js = build_stealth_init_script(
            languages=[locale, "en-US"],
            canvas_noise_seed=canvas_noise_seed,
        )
        cfg = {
            "profile_name": safe,
            "profile_dir": str(profile_dir),
            "proxy_server": proxy_server.strip(),
            "user_agent": user_agent.strip(),
            "timezone_id": timezone_id,
            "locale": locale,
            "viewport": {"width": int(viewport_width), "height": int(viewport_height)},
            "launch_args": launch_args,
            "stealth_init_script": stealth_js,
        }
        (profile_dir / "profile_fingerprint.json").write_text(
            json.dumps({k: v for k, v in cfg.items() if k != "stealth_init_script"}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return cfg

    @staticmethod
    @atomicMg.atomic(
        "FingerprintBrowser",
        inputList=[
            atomicMg.param("captured_events", types="List"),
            atomicMg.param("url_pattern", types="Str"),
            atomicMg.param("methods", types="List", required=False),
            atomicMg.param("status_codes", types="List", required=False),
            atomicMg.param("parse_json", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("matched_responses", types="List")],
    )
    def filter_network_xhr_responses(
        captured_events: list[dict[str, Any]],
        url_pattern: str,
        methods: list[str] | None = None,
        status_codes: list[int] | None = None,
        parse_json: bool = True,
    ) -> list[dict[str, Any]]:
        """Filter captured XHR/Fetch network responses by URL regex, HTTP method, and status code, auto-parsing JSON."""
        rx = re.compile(url_pattern)
        allowed_methods = {m.upper() for m in (methods or [])}
        allowed_statuses = {int(s) for s in (status_codes or [])}

        matched: list[dict[str, Any]] = []
        for ev in captured_events or []:
            if not isinstance(ev, dict):
                continue
            url = str(ev.get("url") or "")
            if not rx.search(url):
                continue
            method = str(ev.get("method") or "GET").upper()
            if allowed_methods and method not in allowed_methods:
                continue
            status = int(ev.get("status", ev.get("status_code", 200)) or 200)
            if allowed_statuses and status not in allowed_statuses:
                continue
            body = ev.get("body", ev.get("text", ""))
            parsed = None
            if parse_json:
                if isinstance(body, (dict, list)):
                    parsed = body
                elif isinstance(body, str) and body.strip():
                    try:
                        parsed = json.loads(body)
                    except Exception:
                        parsed = None
            matched.append(
                {
                    "url": url,
                    "method": method,
                    "status": status,
                    "headers": ev.get("headers") or {},
                    "json": parsed,
                    "body": body,
                }
            )
        return matched

    @staticmethod
    @atomicMg.atomic(
        "FingerprintBrowser",
        inputList=[
            atomicMg.param("cookies", types="List"),
            atomicMg.param("output_path", types="Str"),
        ],
        outputList=[atomicMg.param("export_result", types="Dict")],
    )
    def export_netscape_cookies(
        cookies: list[dict[str, Any]],
        output_path: str,
    ) -> dict[str, Any]:
        """Export browser/Playwright cookie dicts into standard Netscape HTTP Cookie File (cookies.txt)."""
        out = Path(output_path).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "# Netscape HTTP Cookie File",
            "# Generated by AstronRPA FingerprintBrowser",
            "",
        ]
        count = 0
        for c in cookies or []:
            if not isinstance(c, dict):
                continue
            name = str(c.get("name") or "").strip()
            if not name:
                continue
            domain = str(c.get("domain") or "").strip()
            if not domain:
                continue
            include_subdomains = "TRUE" if domain.startswith(".") else "FALSE"
            path = str(c.get("path") or "/")
            secure = "TRUE" if bool(c.get("secure", False)) else "FALSE"
            raw_exp = c.get("expires", c.get("expirationDate", 0))
            try:
                expires = max(0, int(float(raw_exp)))
            except (TypeError, ValueError):
                expires = 0
            value = str(c.get("value") or "")
            prefix = "#HttpOnly_" if bool(c.get("httpOnly", False)) else ""
            lines.append(f"{prefix}{domain}\t{include_subdomains}\t{path}\t{secure}\t{expires}\t{name}\t{value}")
            count += 1
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return {"ok": True, "path": str(out), "count": count}

    @staticmethod
    @atomicMg.atomic(
        "FingerprintBrowser",
        inputList=[
            atomicMg.param("cookie_file_path", types="Str"),
        ],
        outputList=[atomicMg.param("cookies", types="List")],
    )
    def import_netscape_cookies(
        cookie_file_path: str,
    ) -> list[dict[str, Any]]:
        """Parse a Netscape HTTP Cookie File (cookies.txt) into browser/Playwright cookie dicts."""
        src = Path(cookie_file_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Cookie file not found: {src}")
        cookies: list[dict[str, Any]] = []
        for raw_line in src.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            http_only = False
            if line.startswith("#HttpOnly_"):
                http_only = True
                line = line[len("#HttpOnly_") :]
            elif line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 7:
                continue
            domain, _flag, path, secure_s, exp_s, name = parts[:6]
            value = "\t".join(parts[6:])
            try:
                expires = int(float(exp_s))
            except (TypeError, ValueError):
                expires = 0
            cookies.append(
                {
                    "domain": domain,
                    "path": path or "/",
                    "secure": secure_s.strip().upper() == "TRUE",
                    "httpOnly": http_only,
                    "expires": expires,
                    "name": name,
                    "value": value,
                }
            )
        return cookies

    @staticmethod
    @atomicMg.atomic(
        "FingerprintBrowser",
        inputList=[
            atomicMg.param("proxy_host", types="Str"),
            atomicMg.param("proxy_port", types="Int"),
            atomicMg.param("username", types="Str", required=False),
            atomicMg.param("password", types="Str", required=False),
            atomicMg.param("output_dir", types="Str"),
            atomicMg.param("scheme", types="Str", required=False),
        ],
        outputList=[atomicMg.param("extension_info", types="Dict")],
    )
    def build_proxy_auth_extension(
        proxy_host: str,
        proxy_port: int,
        username: str = "",
        password: str = "",
        output_dir: str = "",
        scheme: str = "http",
    ) -> dict[str, Any]:
        """Generate a Manifest V3 Chromium extension configuring HTTP/HTTPS/SOCKS5 proxy with auto-auth."""
        host = proxy_host.strip()
        if not host:
            raise ValueError("proxy_host is required")
        port = int(proxy_port)
        proto = scheme.strip().lower() or "http"
        if proto not in {"http", "https", "socks4", "socks5"}:
            raise ValueError(f"Unsupported proxy scheme: {proto}")

        ext_dir = Path(output_dir).expanduser().resolve() if output_dir.strip() else (Path.home() / ".astron-rpa" / "proxy_auth_ext")
        ext_dir.mkdir(parents=True, exist_ok=True)

        manifest = {
            "manifest_version": 3,
            "name": "AstronRPA Proxy Auth Helper",
            "version": "1.0.0",
            "permissions": ["proxy", "webRequest", "webRequestAuthProvider"],
            "host_permissions": ["<all_urls>"],
            "background": {"service_worker": "background.js"},
        }
        bg_js = (
            "const proxyConfig = {\n"
            "  mode: 'fixed_servers',\n"
            "  rules: {\n"
            "    singleProxy: {\n"
            f"      scheme: {json.dumps(proto)},\n"
            f"      host: {json.dumps(host)},\n"
            f"      port: {port}\n"
            "    },\n"
            "    bypassList: ['localhost', '127.0.0.1']\n"
            "  }\n"
            "};\n"
            "chrome.proxy.settings.set({ value: proxyConfig, scope: 'regular' }, () => {});\n"
            "chrome.webRequest.onAuthRequired.addListener(\n"
            "  () => ({ authCredentials: {\n"
            f"    username: {json.dumps(username)},\n"
            f"    password: {json.dumps(password)}\n"
            "  } }),\n"
            "  { urls: ['<all_urls>'] },\n"
            "  ['blocking']\n"
            ");\n"
        )
        manifest_path = ext_dir / "manifest.json"
        bg_path = ext_dir / "background.js"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        bg_path.write_text(bg_js, encoding="utf-8")
        return {
            "ok": True,
            "extension_dir": str(ext_dir),
            "manifest_path": str(manifest_path),
            "background_path": str(bg_path),
            "scheme": proto,
            "host": host,
            "port": port,
            "has_auth": bool(username),
            "chromium_flag": f'--load-extension="{ext_dir}"',
        }

    @staticmethod
    @atomicMg.atomic(
        "FingerprintBrowser",
        inputList=[
            atomicMg.param("x", types="Float"),
            atomicMg.param("y", types="Float"),
            atomicMg.param("session_id", types="Str", required=False),
        ],
        outputList=[atomicMg.param("dom_target", types="Dict")],
    )
    def resolve_visual_point_to_dom(
        x: float,
        y: float,
        session_id: str = "",
        page_or_evaluator: Any = None,
    ) -> dict[str, Any]:
        """Resolve a visual viewport coordinate (x, y) into a real DOM CSS/XPath selector, piercing nested iframes."""
        evaluator = _resolve_page_evaluator(session_id=session_id, page_or_evaluator=page_or_evaluator)
        if evaluator is None:
            return {
                "resolved": False,
                "x": float(x),
                "y": float(y),
                "script": VISUAL_TO_DOM_RESOLVER_JS,
                "reason": "No active CDP session or evaluator supplied; returned resolver JS.",
            }
        res = evaluator(VISUAL_TO_DOM_RESOLVER_JS, {"x": float(x), "y": float(y)})
        return res if isinstance(res, dict) else {"resolved": bool(res), "raw": res}

    @staticmethod
    @atomicMg.atomic(
        "FingerprintBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str", required=False),
        ],
        outputList=[atomicMg.param("iframe_info", types="Dict")],
    )
    def count_page_iframes(
        session_id: str = "",
        page_or_evaluator: Any = None,
    ) -> dict[str, Any]:
        """Recursively count and inspect nested iframes on the active page."""
        evaluator = _resolve_page_evaluator(session_id=session_id, page_or_evaluator=page_or_evaluator)
        if evaluator is None:
            return {
                "count": 0,
                "iframes": [],
                "script": IFRAME_COUNT_JS,
                "reason": "No active CDP session or evaluator supplied.",
            }
        res = evaluator(IFRAME_COUNT_JS, None)
        return res if isinstance(res, dict) else {"count": 0, "raw": res}


VISUAL_TO_DOM_RESOLVER_JS = r"""(pt) => {
  const esc = (s) => (typeof CSS !== 'undefined' && CSS.escape) ? CSS.escape(s) : String(s).replace(/([^\w-])/g, '\\$1');
  const buildCss = (el) => {
    if (!el || el.nodeType !== 1) return '';
    if (el.id) return '#' + esc(el.id);
    const parts = [];
    let cur = el;
    while (cur && cur.nodeType === 1 && cur.tagName.toLowerCase() !== 'html') {
      let seg = cur.tagName.toLowerCase();
      if (cur.id) { parts.unshift('#' + esc(cur.id)); break; }
      const nameAttr = cur.getAttribute('name');
      if (nameAttr) { seg += `[name="${nameAttr.replace(/"/g, '\\"')}"]`; parts.unshift(seg); break; }
      const parent = cur.parentElement;
      if (parent) {
        const siblings = Array.from(parent.children).filter((c) => c.tagName === cur.tagName);
        if (siblings.length > 1) {
          seg += `:nth-of-type(${siblings.indexOf(cur) + 1})`;
        }
      }
      parts.unshift(seg);
      cur = parent;
    }
    return parts.join(' > ');
  };
  const buildXPath = (el) => {
    if (!el || el.nodeType !== 1) return '';
    if (el.id) return `//*[@id="${el.id.replace(/"/g, '\\"')}"]`;
    const parts = [];
    let cur = el;
    while (cur && cur.nodeType === 1) {
      let idx = 1;
      let sib = cur.previousElementSibling;
      while (sib) { if (sib.tagName === cur.tagName) idx++; sib = sib.previousElementSibling; }
      parts.unshift(`${cur.tagName.toLowerCase()}[${idx}]`);
      cur = cur.parentElement;
    }
    return '/' + parts.join('/');
  };

  let doc = document;
  let cx = Number(pt && pt.x || 0);
  let cy = Number(pt && pt.y || 0);
  const frameChain = [];
  let el = null;
  for (let depth = 0; depth < 8; depth++) {
    el = doc.elementFromPoint(cx, cy);
    if (!el) break;
    const tag = el.tagName.toLowerCase();
    if (tag === 'iframe' || tag === 'frame') {
      const rect = el.getBoundingClientRect();
      frameChain.push({
        selector: buildCss(el),
        src: el.getAttribute('src') || '',
        name: el.getAttribute('name') || '',
      });
      try {
        const nextDoc = el.contentDocument;
        if (!nextDoc) break;
        cx -= rect.left;
        cy -= rect.top;
        doc = nextDoc;
        continue;
      } catch (e) {
        return {
          resolved: true,
          cross_origin_iframe: true,
          tag,
          css_selector: buildCss(el),
          xpath: buildXPath(el),
          frame_chain: frameChain,
        };
      }
    }
    break;
  }
  if (!el) return { resolved: false, x: pt.x, y: pt.y, frame_chain: frameChain };
  const r = el.getBoundingClientRect();
  return {
    resolved: true,
    cross_origin_iframe: false,
    tag: el.tagName.toLowerCase(),
    id: el.id || '',
    name: el.getAttribute('name') || '',
    text: (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 120),
    css_selector: buildCss(el),
    xpath: buildXPath(el),
    frame_chain: frameChain,
    rect: { x: Math.round(r.left), y: Math.round(r.top), width: Math.round(r.width), height: Math.round(r.height) },
  };
}"""


IFRAME_COUNT_JS = r"""() => {
  const out = [];
  const walk = (doc, depth, path) => {
    const frames = doc.querySelectorAll('iframe, frame');
    frames.forEach((f, idx) => {
      const entry = {
        depth,
        index: idx,
        path: path ? `${path} > iframe[${idx}]` : `iframe[${idx}]`,
        id: f.id || '',
        name: f.getAttribute('name') || '',
        src: f.getAttribute('src') || '',
        cross_origin: false,
      };
      out.push(entry);
      try {
        if (f.contentDocument && depth < 6) {
          walk(f.contentDocument, depth + 1, entry.path);
        }
      } catch (e) {
        entry.cross_origin = true;
      }
    });
  };
  walk(document, 0, '');
  return { count: out.length, cross_origin_count: out.filter((x) => x.cross_origin).length, iframes: out };
}"""


def _resolve_page_evaluator(session_id: str = "", page_or_evaluator: Any = None) -> Callable[[str, Any], Any] | None:
    if callable(page_or_evaluator):
        return page_or_evaluator
    if page_or_evaluator is not None and hasattr(page_or_evaluator, "evaluate"):
        def _eval_page(script: str, arg: Any) -> Any:
            return page_or_evaluator.evaluate(script) if arg is None else page_or_evaluator.evaluate(script, arg)
        return _eval_page
    if session_id.strip():
        from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

        sess = _DEFAULT_MANAGER.get(session_id.strip())
        def _eval_sess(script: str, arg: Any) -> Any:
            return sess.page.evaluate(script) if arg is None else sess.page.evaluate(script, arg)
        return _eval_sess
    return None
