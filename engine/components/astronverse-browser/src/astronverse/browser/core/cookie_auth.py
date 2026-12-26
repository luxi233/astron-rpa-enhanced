"""Cookie 登录操作指令集（CookieAuth）。

提供 3 个原子指令：
1. 保存Cookie（save_cookies）
2. Cookie登录（cookie_login）
3. Cookie退出登录（cookie_logout）
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from astronverse.actionlib.atomic import atomicMg


def _extract_host(url_or_domain: str) -> str:
    raw = str(url_or_domain or "").strip()
    if not raw:
        return ""
    if "://" in raw:
        return (urlparse(raw).hostname or "").lower()
    return raw.split("/")[0].split(":")[0].lstrip(".").lower()


def _domain_matches(cookie_domain: str, target_host: str) -> bool:
    if not target_host:
        return True
    cd = str(cookie_domain or "").lstrip(".").lower()
    if not cd:
        return True
    return target_host == cd or target_host.endswith("." + cd)


def _parse_cookie_string(raw: str, default_domain: str = "") -> list[dict[str, Any]]:
    cookies: list[dict[str, Any]] = []
    for part in str(raw or "").split(";"):
        item = part.strip()
        if not item or "=" not in item:
            continue
        name, value = item.split("=", 1)
        name = name.strip()
        if not name:
            continue
        ck: dict[str, Any] = {"name": name, "value": value.strip(), "path": "/"}
        if default_domain:
            ck["domain"] = default_domain
        cookies.append(ck)
    return cookies


def _normalize_cookie(ck: dict[str, Any], fallback_url: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {
        "name": str(ck.get("name", "")).strip(),
        "value": str(ck.get("value", "")),
    }
    if ck.get("domain"):
        out["domain"] = str(ck["domain"])
        out["path"] = str(ck.get("path") or "/")
    elif ck.get("url"):
        out["url"] = str(ck["url"])
    elif fallback_url:
        out["url"] = fallback_url
    else:
        out["path"] = str(ck.get("path") or "/")

    for key in ("expires", "httpOnly", "secure", "sameSite"):
        if key in ck and ck[key] is not None:
            out[key] = ck[key]
    return out


class _BrowserCookieAdapter:
    """统一封装 CDP 受控浏览器会话、Browser 插件对象及测试替身的 Cookie/Storage 操作。"""

    def __init__(self, browser_obj: Any) -> None:
        self.browser_obj = browser_obj
        self._cdp_sess = None
        if isinstance(browser_obj, str) and browser_obj.strip():
            from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

            self._cdp_sess = _DEFAULT_MANAGER.get(browser_obj.strip())
        elif hasattr(browser_obj, "context") and hasattr(browser_obj, "page"):
            self._cdp_sess = browser_obj

    def current_url(self) -> str:
        if self._cdp_sess is not None:
            return str(getattr(self._cdp_sess.page, "url", "") or "")
        if self.browser_obj is not None and hasattr(self.browser_obj, "get_url"):
            try:
                return str(self.browser_obj.get_url() or "")
            except Exception:
                pass
        return str(getattr(self.browser_obj, "url", "") or "")

    def get_cookies(self, url: str = "") -> list[dict[str, Any]]:
        if self._cdp_sess is not None:
            all_cks = list(self._cdp_sess.context.cookies())
            host = _extract_host(url)
            return [ck for ck in all_cks if _domain_matches(ck.get("domain", ""), host)]

        if self.browser_obj is not None and hasattr(self.browser_obj, "send_browser_extension"):
            target_url = url or self.current_url()
            resp = self.browser_obj.send_browser_extension(
                browser_type=getattr(self.browser_obj, "browser_type", None),
                key="getCookie",
                data={"url": target_url, "name": "", "path": ""},
            )
            data = resp.get("data") if isinstance(resp, dict) else resp
            if isinstance(data, list):
                return [c for c in data if isinstance(c, dict)]
            if isinstance(data, str):
                return _parse_cookie_string(data, _extract_host(target_url))
            return []

        raise ValueError("必须提供有效的 browser_obj 或受控浏览器会话 ID")

    def add_cookies(self, cookies: list[dict[str, Any]], url: str = "") -> int:
        if not cookies:
            return 0
        if self._cdp_sess is not None:
            normalized = [_normalize_cookie(ck, fallback_url=url) for ck in cookies if ck.get("name")]
            if normalized:
                self._cdp_sess.context.add_cookies(normalized)
            return len(normalized)

        if self.browser_obj is not None and hasattr(self.browser_obj, "send_browser_extension"):
            target_url = url or self.current_url()
            count = 0
            for ck in cookies:
                name = str(ck.get("name", "")).strip()
                if not name:
                    continue
                self.browser_obj.send_browser_extension(
                    browser_type=getattr(self.browser_obj, "browser_type", None),
                    key="setCookies",
                    data={
                        "url": target_url,
                        "name": name,
                        "value": str(ck.get("value", "")),
                        "path": str(ck.get("path") or "/"),
                    },
                )
                count += 1
            return count

        raise ValueError("必须提供有效的 browser_obj 或受控浏览器会话 ID")

    def clear_cookies(self, url: str = "") -> int:
        host = _extract_host(url)
        if self._cdp_sess is not None:
            all_cks = list(self._cdp_sess.context.cookies())
            if not host:
                self._cdp_sess.context.clear_cookies()
                return len(all_cks)
            kept = [ck for ck in all_cks if not _domain_matches(ck.get("domain", ""), host)]
            removed = len(all_cks) - len(kept)
            if removed > 0:
                self._cdp_sess.context.clear_cookies()
                if kept:
                    self._cdp_sess.context.add_cookies(kept)
            return removed

        if self.browser_obj is not None and hasattr(self.browser_obj, "send_browser_extension"):
            target_url = url or self.current_url()
            before = len(self.get_cookies(target_url))
            self.browser_obj.send_browser_extension(
                browser_type=getattr(self.browser_obj, "browser_type", None),
                key="emptyCookies",
                data={"url": target_url, "path": ""},
            )
            return before

        raise ValueError("必须提供有效的 browser_obj 或受控浏览器会话 ID")

    def eval_js(self, js_code: str) -> Any:
        if self._cdp_sess is not None:
            return self._cdp_sess.page.evaluate(js_code)
        if self.browser_obj is not None and hasattr(self.browser_obj, "send_browser_extension"):
            resp = self.browser_obj.send_browser_extension(
                browser_type=getattr(self.browser_obj, "browser_type", None),
                key="runJS",
                data={"code": js_code, "url": self.current_url()},
            )
            if isinstance(resp, dict) and isinstance(resp.get("data"), dict) and "result" in resp["data"]:
                return resp["data"]["result"]
            return resp
        return None

    def navigate_or_reload(self, target_url: str = "") -> None:
        if self._cdp_sess is not None:
            if target_url:
                self._cdp_sess.page.goto(target_url)
            else:
                self._cdp_sess.page.reload()
            return
        if self.browser_obj is not None and hasattr(self.browser_obj, "send_browser_extension"):
            if target_url:
                self.eval_js(f"window.location.href = {json.dumps(target_url)};")
            else:
                self.eval_js("window.location.reload();")


class CookieAuth:
    """Cookie 登录操作指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "CookieAuth",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("file_path", types="Str"),
            atomicMg.param("url", types="Str", required=False),
            atomicMg.param("include_storage", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("save_result", types="Dict")],
    )
    def save_cookies(
        browser_obj: Any,
        file_path: str,
        url: str = "",
        include_storage: bool = False,
    ) -> dict[str, Any]:
        """保存Cookie：将当前浏览器登录态 Cookie（及可选 Storage）保存至本地 JSON 文件。"""
        out_str = str(file_path or "").strip()
        if not out_str:
            raise ValueError("file_path 不能为空")

        adapter = _BrowserCookieAdapter(browser_obj)
        effective_url = str(url or "").strip() or adapter.current_url()
        cookies = adapter.get_cookies(url=str(url or "").strip())

        payload: dict[str, Any] = {
            "url": effective_url,
            "saved_at": datetime.now(timezone.utc).isoformat(),
            "cookies": cookies,
        }

        if include_storage:
            storage = adapter.eval_js(
                "(() => {"
                "  const ls = {}, ss = {};"
                "  try { for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); ls[k] = localStorage.getItem(k); } } catch (e) {}"
                "  try { for (let i = 0; i < sessionStorage.length; i++) { const k = sessionStorage.key(i); ss[k] = sessionStorage.getItem(k); } } catch (e) {}"
                "  return { local_storage: ls, session_storage: ss };"
                "})()"
            )
            if isinstance(storage, dict):
                payload["local_storage"] = storage.get("local_storage", {})
                payload["session_storage"] = storage.get("session_storage", {})

        out_path = Path(out_str).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(out_path, 0o600)
        except OSError:
            pass

        return {
            "saved": True,
            "file_path": str(out_path),
            "cookie_count": len(cookies),
            "url": effective_url,
            "include_storage": bool(include_storage),
        }

    @staticmethod
    @atomicMg.atomic(
        "CookieAuth",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("file_path", types="Str"),
            atomicMg.param("target_url", types="Str", required=False),
            atomicMg.param("clear_before_login", types="Bool", required=False),
            atomicMg.param("restore_storage", types="Bool", required=False),
            atomicMg.param("refresh_after", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("login_result", types="Dict")],
    )
    def cookie_login(
        browser_obj: Any,
        file_path: str,
        target_url: str = "",
        clear_before_login: bool = True,
        restore_storage: bool = True,
        refresh_after: bool = True,
    ) -> dict[str, Any]:
        """Cookie登录：从本地文件读取 Cookie 并注入浏览器会话以恢复登录状态。"""
        in_str = str(file_path or "").strip()
        if not in_str:
            raise ValueError("file_path 不能为空")
        in_path = Path(in_str).expanduser().resolve()
        if not in_path.is_file():
            raise FileNotFoundError(f"Cookie 文件不存在: {in_path}")

        raw_text = in_path.read_text(encoding="utf-8").strip()
        stored_url = ""
        local_storage: dict[str, str] = {}
        session_storage: dict[str, str] = {}
        cookies: list[dict[str, Any]] = []

        if raw_text.startswith("{") or raw_text.startswith("["):
            parsed = json.loads(raw_text)
            if isinstance(parsed, dict):
                stored_url = str(parsed.get("url") or "")
                cookies = [c for c in (parsed.get("cookies") or []) if isinstance(c, dict)]
                if isinstance(parsed.get("local_storage"), dict):
                    local_storage = {str(k): str(v) for k, v in parsed["local_storage"].items()}
                if isinstance(parsed.get("session_storage"), dict):
                    session_storage = {str(k): str(v) for k, v in parsed["session_storage"].items()}
            elif isinstance(parsed, list):
                cookies = [c for c in parsed if isinstance(c, dict)]
        else:
            cookies = _parse_cookie_string(raw_text, _extract_host(target_url))

        adapter = _BrowserCookieAdapter(browser_obj)
        effective_url = str(target_url or "").strip() or stored_url or adapter.current_url()

        if clear_before_login:
            adapter.clear_cookies(url=effective_url if effective_url else "")

        injected = adapter.add_cookies(cookies, url=effective_url)

        restored_storage = False
        if restore_storage and (local_storage or session_storage):
            if effective_url and adapter.current_url() != effective_url:
                adapter.navigate_or_reload(effective_url)
            js = (
                "(() => {"
                f"  const ls = {json.dumps(local_storage, ensure_ascii=False)};"
                f"  const ss = {json.dumps(session_storage, ensure_ascii=False)};"
                "  try { for (const [k, v] of Object.entries(ls)) localStorage.setItem(k, v); } catch (e) {}"
                "  try { for (const [k, v] of Object.entries(ss)) sessionStorage.setItem(k, v); } catch (e) {}"
                "  return true;"
                "})()"
            )
            adapter.eval_js(js)
            restored_storage = True

        if refresh_after:
            adapter.navigate_or_reload(effective_url)

        return {
            "logged_in": True,
            "cookie_count": injected,
            "url": effective_url,
            "restored_storage": restored_storage,
        }

    @staticmethod
    @atomicMg.atomic(
        "CookieAuth",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("url", types="Str", required=False),
            atomicMg.param("clear_storage", types="Bool", required=False),
            atomicMg.param("delete_cookie_file", types="Str", required=False),
            atomicMg.param("refresh_after", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("logout_result", types="Dict")],
    )
    def cookie_logout(
        browser_obj: Any,
        url: str = "",
        clear_storage: bool = True,
        delete_cookie_file: str = "",
        refresh_after: bool = True,
    ) -> dict[str, Any]:
        """Cookie退出登录：清除浏览器会话中的登录 Cookie 与可选 Storage，并可删除本地 Cookie 文件。"""
        adapter = _BrowserCookieAdapter(browser_obj)
        removed = adapter.clear_cookies(url=str(url or "").strip())

        cleared_storage = False
        if clear_storage:
            adapter.eval_js(
                "(() => {"
                "  try { localStorage.clear(); } catch (e) {}"
                "  try { sessionStorage.clear(); } catch (e) {}"
                "  return true;"
                "})()"
            )
            cleared_storage = True

        deleted_file = False
        del_str = str(delete_cookie_file or "").strip()
        if del_str:
            p = Path(del_str).expanduser().resolve()
            if p.is_file():
                p.unlink()
                deleted_file = True

        if refresh_after:
            adapter.navigate_or_reload("")

        return {
            "logged_out": True,
            "removed_count": removed,
            "cleared_storage": cleared_storage,
            "deleted_file": deleted_file,
        }
