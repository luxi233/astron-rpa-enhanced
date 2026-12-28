"""Browser tactical automation extensions: overlay blocker guard, nearest scrollable container resolver, Chromium profile catalog, and FeiKua/YunBrowser CDP connectors."""

from __future__ import annotations

import json
import os
import platform
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests
from astronverse.actionlib.atomic import atomicMg
from astronverse.browser.fingerprint_browser import _resolve_page_evaluator

OVERLAY_AND_CLICKABLE_JS = r"""(cfg) => {
  const findEl = (sel, stype) => {
    if (stype === 'xpath') {
      return document.evaluate(sel, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
    }
    return document.querySelector(sel);
  };
  const target = findEl(cfg.selector, cfg.selector_type || 'css');
  if (!target) {
    return { found: false, blocked: false, clickable_point: null, blocking_overlays: [], hidden_count: 0 };
  }
  const rect = target.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) {
    return { found: true, visible: false, blocked: true, clickable_point: null, blocking_overlays: [], hidden_count: 0 };
  }
  const samplePoints = [
    [rect.left + rect.width * 0.5, rect.top + rect.height * 0.5],
    [rect.left + rect.width * 0.25, rect.top + rect.height * 0.25],
    [rect.left + rect.width * 0.75, rect.top + rect.height * 0.25],
    [rect.left + rect.width * 0.25, rect.top + rect.height * 0.75],
    [rect.left + rect.width * 0.75, rect.top + rect.height * 0.75],
  ];
  const overlays = [];
  const overlayNodes = new Set();
  let clickablePoint = null;
  for (const [px, py] of samplePoints) {
    if (px < 0 || py < 0 || px > window.innerWidth || py > window.innerHeight) continue;
    const hit = document.elementFromPoint(px, py);
    if (!hit) continue;
    if (hit === target || target.contains(hit)) {
      if (!clickablePoint) clickablePoint = { x: Math.round(px), y: Math.round(py) };
    } else if (!hit.contains(target) && hit !== document.documentElement && hit !== document.body) {
      if (!overlayNodes.has(hit)) {
        overlayNodes.add(hit);
        const st = window.getComputedStyle(hit);
        overlays.push({
          tag: hit.tagName.toLowerCase(),
          id: hit.id || '',
          class_name: String(hit.className || '').slice(0, 80),
          z_index: st.zIndex || 'auto',
          position: st.position || '',
        });
      }
    }
  }
  let hiddenCount = 0;
  if (cfg.hide_overlays && overlayNodes.size > 0) {
    overlayNodes.forEach((node) => {
      if (!node.contains(target) && node !== document.documentElement && node !== document.body) {
        node.setAttribute('data-astron-hidden-overlay', '1');
        node.style.pointerEvents = 'none';
        node.style.visibility = 'hidden';
        hiddenCount += 1;
      }
    });
    const cx = rect.left + rect.width * 0.5;
    const cy = rect.top + rect.height * 0.5;
    const rehit = document.elementFromPoint(cx, cy);
    if (rehit && (rehit === target || target.contains(rehit))) {
      clickablePoint = { x: Math.round(cx), y: Math.round(cy) };
    }
  }
  return {
    found: true,
    visible: true,
    blocked: !clickablePoint && overlays.length > 0,
    clickable_point: clickablePoint,
    blocking_overlays: overlays,
    hidden_count: hiddenCount,
    rect: { x: Math.round(rect.left), y: Math.round(rect.top), width: Math.round(rect.width), height: Math.round(rect.height) },
  };
}"""

NEAREST_SCROLLABLE_JS = r"""(cfg) => {
  const findEl = (sel, stype) => {
    if (!sel) return document.scrollingElement || document.documentElement;
    if (stype === 'xpath') {
      return document.evaluate(sel, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
    }
    return document.querySelector(sel);
  };
  const buildCss = (el) => {
    if (!el || el === document.documentElement) return 'html';
    if (el === document.body) return 'body';
    if (el.id) return '#' + CSS.escape(el.id);
    const cls = typeof el.className === 'string' ? el.className.trim().split(/\s+/).filter(Boolean).slice(0, 2) : [];
    return el.tagName.toLowerCase() + (cls.length ? '.' + cls.map((c) => CSS.escape(c)).join('.') : '');
  };
  const dir = (cfg.direction || 'vertical').toLowerCase();
  let cur = findEl(cfg.selector, cfg.selector_type || 'css');
  if (!cur) return { found: false, container: null };
  while (cur && cur !== document.documentElement && cur !== document.body) {
    const st = window.getComputedStyle(cur);
    const canY = /(auto|scroll|overlay)/.test(st.overflowY) && cur.scrollHeight > cur.clientHeight + 2;
    const canX = /(auto|scroll|overlay)/.test(st.overflowX) && cur.scrollWidth > cur.clientWidth + 2;
    if ((dir === 'vertical' && canY) || (dir === 'horizontal' && canX) || (dir === 'any' && (canY || canX))) {
      return {
        found: true,
        is_document: false,
        container: {
          tag: cur.tagName.toLowerCase(),
          css_selector: buildCss(cur),
          scroll_top: Math.round(cur.scrollTop),
          scroll_height: Math.round(cur.scrollHeight),
          client_height: Math.round(cur.clientHeight),
          scroll_left: Math.round(cur.scrollLeft),
          scroll_width: Math.round(cur.scrollWidth),
          client_width: Math.round(cur.clientWidth),
          can_scroll_down: cur.scrollTop + cur.clientHeight < cur.scrollHeight - 2,
          can_scroll_right: cur.scrollLeft + cur.clientWidth < cur.scrollWidth - 2,
        },
      };
    }
    cur = cur.parentElement;
  }
  const root = document.scrollingElement || document.documentElement;
  return {
    found: true,
    is_document: true,
    container: {
      tag: root.tagName.toLowerCase(),
      css_selector: buildCss(root),
      scroll_top: Math.round(root.scrollTop),
      scroll_height: Math.round(root.scrollHeight),
      client_height: Math.round(root.clientHeight),
      scroll_left: Math.round(root.scrollLeft),
      scroll_width: Math.round(root.scrollWidth),
      client_width: Math.round(root.clientWidth),
      can_scroll_down: root.scrollTop + root.clientHeight < root.scrollHeight - 2,
      can_scroll_right: root.scrollLeft + root.clientWidth < root.scrollWidth - 2,
    },
  };
}"""


def _default_chromium_user_data_dirs() -> list[tuple[str, Path]]:
    sys_name = platform.system().lower()
    home = Path.home()
    candidates: list[tuple[str, Path]] = []
    if sys_name == "darwin":
        app_sup = home / "Library" / "Application Support"
        candidates = [
            ("chrome", app_sup / "Google" / "Chrome"),
            ("edge", app_sup / "Microsoft Edge"),
            ("brave", app_sup / "BraveSoftware" / "Brave-Browser"),
            ("chromium", app_sup / "Chromium"),
        ]
    elif sys_name == "windows":
        local_app = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
        candidates = [
            ("chrome", local_app / "Google" / "Chrome" / "User Data"),
            ("edge", local_app / "Microsoft" / "Edge" / "User Data"),
            ("brave", local_app / "BraveSoftware" / "Brave-Browser" / "User Data"),
            ("chromium", local_app / "Chromium" / "User Data"),
        ]
    else:
        cfg = home / ".config"
        candidates = [
            ("chrome", cfg / "google-chrome"),
            ("edge", cfg / "microsoft-edge"),
            ("brave", cfg / "BraveSoftware" / "Brave-Browser"),
            ("chromium", cfg / "chromium"),
        ]
    return candidates


def _read_profiles_from_user_data_dir(browser_label: str, user_data_dir: Path) -> list[dict[str, Any]]:
    local_state_file = user_data_dir / "Local State"
    if not local_state_file.exists():
        return []
    try:
        data = json.loads(local_state_file.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return []
    profile_block = data.get("profile") or {}
    info_cache = profile_block.get("info_cache") or {}
    last_used = str(profile_block.get("last_used") or "")
    out: list[dict[str, Any]] = []
    for prof_dir, meta in info_cache.items():
        if not isinstance(meta, dict):
            continue
        out.append(
            {
                "browser": browser_label,
                "profile_directory": str(prof_dir),
                "display_name": str(meta.get("name") or prof_dir),
                "account_name": str(meta.get("user_name") or meta.get("gaia_name") or ""),
                "user_data_dir": str(user_data_dir),
                "is_active": str(prof_dir) == last_used,
                "launch_args": [f"--user-data-dir={user_data_dir}", f"--profile-directory={prof_dir}"],
            }
        )
    return out


class BrowserTacticalExt:
    """Tactical browser helpers: overlay guard, nearest scrollable container, Chromium profile catalog & FeiKua/YunBrowser CDP."""

    @staticmethod
    @atomicMg.atomic("BrowserTacticalExt", outputList=[atomicMg.param("overlay_result", types="Dict")])
    def overlay_guard_and_clickable_point(
        selector: str,
        selector_type: str = "css",
        hide_overlays: bool = False,
        session_id: str = "",
        page_or_evaluator: Any = None,
    ) -> dict[str, Any]:
        """Detect blocking web overlays, optionally hide them temporarily, and compute a guaranteed clickable point."""
        cfg = {"selector": str(selector or ""), "selector_type": str(selector_type or "css"), "hide_overlays": bool(hide_overlays)}
        evaluator = _resolve_page_evaluator(session_id=session_id, page_or_evaluator=page_or_evaluator)
        if evaluator is not None:
            eval_res = evaluator(OVERLAY_AND_CLICKABLE_JS, cfg)
            return {"ok": True, "executed": True, **(eval_res if isinstance(eval_res, dict) else {"result": eval_res})}
        return {"ok": True, "executed": False, "script": OVERLAY_AND_CLICKABLE_JS, "args": cfg}

    @staticmethod
    @atomicMg.atomic("BrowserTacticalExt", outputList=[atomicMg.param("scrollable_result", types="Dict")])
    def resolve_nearest_scrollable(
        selector: str = "",
        selector_type: str = "css",
        direction: str = "vertical",
        session_id: str = "",
        page_or_evaluator: Any = None,
    ) -> dict[str, Any]:
        """Find the nearest scrollable ancestor container for a web element to fix SPA inner-container scrolling."""
        cfg = {"selector": str(selector or ""), "selector_type": str(selector_type or "css"), "direction": str(direction or "vertical")}
        evaluator = _resolve_page_evaluator(session_id=session_id, page_or_evaluator=page_or_evaluator)
        if evaluator is not None:
            eval_res = evaluator(NEAREST_SCROLLABLE_JS, cfg)
            return {"ok": True, "executed": True, **(eval_res if isinstance(eval_res, dict) else {"result": eval_res})}
        return {"ok": True, "executed": False, "script": NEAREST_SCROLLABLE_JS, "args": cfg}

    @staticmethod
    @atomicMg.atomic("BrowserTacticalExt", outputList=[atomicMg.param("profiles_result", types="Dict")])
    def discover_chromium_profiles(
        browser_name: str = "all",
        custom_user_data_dir: str = "",
    ) -> dict[str, Any]:
        """Scan local Chrome/Edge/Brave/Chromium Local State files to list signed-in profiles and launch flags."""
        wanted = str(browser_name or "all").strip().lower()
        profiles: list[dict[str, Any]] = []
        if custom_user_data_dir:
            p = Path(custom_user_data_dir).expanduser().resolve()
            profiles.extend(_read_profiles_from_user_data_dir(wanted if wanted != "all" else "chromium", p))
        else:
            for bname, bdir in _default_chromium_user_data_dirs():
                if wanted != "all" and wanted != bname:
                    continue
                profiles.extend(_read_profiles_from_user_data_dir(bname, bdir))
        return {
            "ok": True,
            "browser_filter": wanted,
            "profile_count": len(profiles),
            "profiles": profiles,
        }

    @staticmethod
    @atomicMg.atomic("BrowserTacticalExt", outputList=[atomicMg.param("browser_session", types="Dict")])
    def open_feikua_browser(
        shop_id: str,
        api_base: str = "http://127.0.0.1:50000",
        attach_cdp: bool = False,
        _http_post: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Launch a FeiKua (飞跨浏览器) shop environment via local API and return its CDP debugging endpoint."""
        url = f"{api_base.rstrip('/')}/api/v1/browser/open"
        payload = {"shop_id": str(shop_id), "id": str(shop_id)}
        if _http_post is not None:
            resp_json = _http_post(url, payload)
        else:
            r = requests.post(url, json=payload, timeout=30)
            r.raise_for_status()
            resp_json = r.json()

        code = resp_json.get("code", 0)
        if resp_json.get("success") is False or (isinstance(code, int) and code not in (0, 200)):
            raise RuntimeError(f"FeiKua browser open failed: {resp_json.get('msg', resp_json)}")
        data = resp_json.get("data") or {}
        ws_url = str(data.get("ws") or data.get("wsUrl") or "")
        debug_port = data.get("debuggingPort") or data.get("debug_port") or ""
        http_addr = str(data.get("http") or (f"127.0.0.1:{debug_port}" if debug_port else ""))
        session_id = ""
        if attach_cdp and (ws_url or http_addr):
            from astronverse.browser.core.cdp_backend import ControlledBrowser

            res = ControlledBrowser.attach_cdp(cdp_url=ws_url or f"http://{http_addr}")
            session_id = str(res.get("session_id") or "")
        return {
            "ok": True,
            "provider": "feikua",
            "shop_id": shop_id,
            "ws_endpoint": ws_url,
            "http_debug_addr": http_addr,
            "session_id": session_id,
        }

    @staticmethod
    @atomicMg.atomic("BrowserTacticalExt", outputList=[atomicMg.param("browser_session", types="Dict")])
    def open_yunbrowser(
        profile_id: str,
        api_base: str = "http://127.0.0.1:50213",
        attach_cdp: bool = False,
        _http_post: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Launch a YunBrowser (云登浏览器) profile via local API and return its CDP debugging endpoint."""
        url = f"{api_base.rstrip('/')}/api/v2/browser/start"
        payload = {"profile_id": str(profile_id), "id": str(profile_id)}
        if _http_post is not None:
            resp_json = _http_post(url, payload)
        else:
            r = requests.post(url, json=payload, timeout=30)
            r.raise_for_status()
            resp_json = r.json()

        code = resp_json.get("code", 0)
        if resp_json.get("success") is False or (isinstance(code, int) and code not in (0, 200)):
            raise RuntimeError(f"YunBrowser open failed: {resp_json.get('msg', resp_json)}")
        data = resp_json.get("data") or {}
        ws_url = str(data.get("ws") or (data.get("ws_endpoint") if isinstance(data.get("ws_endpoint"), str) else "") or "")
        debug_port = data.get("debugging_port") or data.get("port") or ""
        http_addr = str(data.get("http") or (f"127.0.0.1:{debug_port}" if debug_port else ""))
        session_id = ""
        if attach_cdp and (ws_url or http_addr):
            from astronverse.browser.core.cdp_backend import ControlledBrowser

            res = ControlledBrowser.attach_cdp(cdp_url=ws_url or f"http://{http_addr}")
            session_id = str(res.get("session_id") or "")
        return {
            "ok": True,
            "provider": "yunbrowser",
            "profile_id": profile_id,
            "ws_endpoint": ws_url,
            "http_debug_addr": http_addr,
            "session_id": session_id,
        }
