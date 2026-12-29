"""Controlled CDP/Playwright browser backend (extension-free, multi-session isolated).

Supports isolated multi-instance Chromium sessions, network response capture & URL
rewrite/mocking, pre-load init-script injection, viewport/GPS device emulation,
human-like jittered mouse clicks, iframe counting, and locator validation.
"""

from __future__ import annotations

import logging
import os
import secrets
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel
from astronverse.actionlib.atomic import atomicMg

logger = logging.getLogger(__name__)


def find_builtin_chromium_exe() -> str | None:
    """Locate the bundled AstronRPA built-in Chromium binary (AstronBrowser)."""
    exe_names = (
        ("AstronBrowser.exe", "chromium.exe", "chrome.exe")
        if sys.platform == "win32"
        else ("AstronBrowser", "chromium", "chrome", "Chromium")
    )
    candidates: list[Path] = []

    env_exe = os.environ.get("ASTRON_BUILTIN_BROWSER_EXE", "").strip()
    if env_exe:
        candidates.append(Path(env_exe).expanduser())

    env_res = os.environ.get("ASTRON_RESOURCE_DIR", "").strip()
    if env_res:
        for name in exe_names:
            candidates.append(Path(env_res).expanduser() / "builtin_browser" / name)

    env_bundle = os.environ.get("ASTRON_FLOW_BUNDLE_DIR", "").strip()
    if env_bundle:
        for name in exe_names:
            candidates.append(Path(env_bundle).expanduser() / "builtin_browser" / name)

    py_dir = Path(sys.executable).resolve().parent
    for base in (py_dir / "builtin_browser", py_dir.parent / "builtin_browser", py_dir.parent / "resources" / "builtin_browser"):
        for name in exe_names:
            candidates.append(base / name)

    here = Path(__file__).resolve()
    for anc in here.parents:
        for name in exe_names:
            candidates.append(anc / "resources" / "builtin_browser" / name)
        if (anc / "engine").is_dir() and (anc / "frontend").is_dir():
            break

    for path in candidates:
        try:
            if path.is_file() and path.stat().st_size > 0:
                return str(path.resolve())
        except OSError:
            continue

    # Check Playwright browser cache directories if present
    pw_roots: list[Path] = []
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        pw_roots.append(Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"]).expanduser())
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        pw_roots.append(Path(os.environ["LOCALAPPDATA"]) / "ms-playwright")
    for root in pw_roots:
        if not root.is_dir():
            continue
        for rev_dir in sorted(root.glob("chromium-*"), reverse=True):
            for sub in ("chrome-win64", "chrome-win", "chrome-linux"):
                for name in exe_names:
                    cand = rev_dir / sub / name
                    if cand.is_file():
                        return str(cand.resolve())
    return None


def find_chromium_extension_dir() -> str | None:
    """Locate the unpacked AstronRPA ``chromium-extension`` directory (Manifest V3)."""
    candidates: list[Path] = []
    try:
        import astronverse.browser_plugin as bp

        bp_root = Path(bp.__file__).resolve().parent
        candidates.append(bp_root / "plugins" / "chromium-extension")
    except Exception:
        pass

    py_dir = Path(sys.executable).resolve().parent
    candidates.append(py_dir / "Lib" / "site-packages" / "astronverse" / "browser_plugin" / "plugins" / "chromium-extension")
    candidates.append(Path.cwd() / "python_core" / "Lib" / "site-packages" / "astronverse" / "browser_plugin" / "plugins" / "chromium-extension")

    here = Path(__file__).resolve()
    for anc in here.parents:
        cand = (
            anc
            / "engine"
            / "shared"
            / "astronverse-browser-plugin"
            / "src"
            / "astronverse"
            / "browser_plugin"
            / "plugins"
            / "chromium-extension"
        )
        candidates.append(cand)
        if (anc / "engine").is_dir() and (anc / "frontend").is_dir():
            break

    for path in candidates:
        try:
            if path.is_dir() and (path / "manifest.json").is_file():
                return str(path.resolve())
        except OSError:
            continue
    return None


def get_builtin_browser_profile_dir() -> str:
    """Return an isolated persistent User Data Dir for the built-in Chromium browser."""
    env_profile = os.environ.get("ASTRON_BUILTIN_BROWSER_PROFILE", "").strip()
    if env_profile:
        p = Path(env_profile).expanduser().resolve()
        p.mkdir(parents=True, exist_ok=True)
        return str(p)

    work = os.environ.get("ASTRON_APP_WORK_PATH", "").strip()
    if work:
        base = Path(work).expanduser().resolve()
    elif sys.platform == "win32" and os.environ.get("APPDATA"):
        base = Path(os.environ["APPDATA"]) / "astron-rpa"
    else:
        base = Path.home() / ".astron-rpa"
    profile_dir = base / "builtin_browser_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    return str(profile_dir)


STEALTH_INIT_SCRIPT: str = (
    "Object.defineProperty(navigator, 'webdriver', { get: () => undefined });"
)


UNATTENDED_CHROMIUM_FLAGS: tuple[str, ...] = (
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
    "--hide-crash-restore-bubble",
    "--disable-popup-blocking",
    "--disable-prompt-on-repost",
    "--disable-component-update",
    "--remote-allow-origins=*",
)


def build_builtin_chromium_args(
    open_args: str = "",
    load_extension: bool = True,
    disable_images: bool = False,
    mute_audio: bool = False,
    ignore_cert_errors: bool = False,
    proxy_server: str = "",
) -> str:
    """Build Windows-safe double-quoted CLI arguments for the built-in Chromium browser."""
    parts: list[str] = [open_args.strip()] if open_args and open_args.strip() else []
    low = open_args.lower() if open_args else ""

    if load_extension and "--load-extension" not in low:
        ext_dir = find_chromium_extension_dir()
        if ext_dir:
            parts.append(f'--disable-extensions-except="{ext_dir}"')
            parts.append(f'--load-extension="{ext_dir}"')

    if "--user-data-dir" not in low:
        profile_dir = get_builtin_browser_profile_dir()
        parts.append(f'--user-data-dir="{profile_dir}"')

    for flag in UNATTENDED_CHROMIUM_FLAGS:
        if flag.lower() not in low:
            parts.append(flag)

    if disable_images and "--blink-settings=imagesenabled=false" not in low:
        parts.append("--blink-settings=imagesEnabled=false")
    if mute_audio and "--mute-audio" not in low:
        parts.append("--mute-audio")
    if ignore_cert_errors and "--ignore-certificate-errors" not in low:
        parts.append("--ignore-certificate-errors")
    if proxy_server and proxy_server.strip() and "--proxy-server" not in low:
        parts.append(f'--proxy-server="{proxy_server.strip()}"')

    return " ".join(p for p in parts if p)


@dataclass
class ControlledBrowserSession:
    session_id: str
    playwright: Any
    context: Any
    page: Any
    user_data_dir: str | None = None
    headless: bool = False
    captured_responses: list[dict[str, Any]] = field(default_factory=list)
    capture_lock: threading.Lock = field(default_factory=threading.Lock)
    last_dialog: dict[str, Any] | None = None
    response_handler: Any = None


class ControlledBrowserManager:
    """Thread-safe registry for isolated CDP/Playwright browser instances."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, ControlledBrowserSession] = {}

    @staticmethod
    def _import_sync_playwright() -> Any:
        try:
            from playwright.sync_api import sync_playwright

            return sync_playwright
        except ImportError as exc:
            raise RuntimeError(
                "受控浏览器引擎 playwright 未安装。请运行 `pip install playwright && playwright install chromium`。"
            ) from exc

    def launch(
        self,
        headless: bool = False,
        user_data_dir: str | None = None,
        proxy: str | None = None,
        disable_images: bool = False,
        mute_audio: bool = False,
        ignore_https_errors: bool = False,
        remote_debugging_port: int | None = None,
        executable_path: str | None = None,
        user_agent: str | None = None,
        viewport: dict[str, int] | None = None,
        has_touch: bool = False,
        geolocation: dict[str, float] | None = None,
        init_script: str | None = None,
        load_extension: bool = False,
        _playwright_factory: Any = None,
    ) -> str:
        factory = _playwright_factory if _playwright_factory is not None else self._import_sync_playwright()
        pw = factory().start()

        launch_args: list[str] = list(UNATTENDED_CHROMIUM_FLAGS)
        if load_extension and not headless:
            ext_dir = find_chromium_extension_dir()
            if ext_dir:
                launch_args.append(f"--disable-extensions-except={ext_dir}")
                launch_args.append(f"--load-extension={ext_dir}")
                if not user_data_dir:
                    user_data_dir = get_builtin_browser_profile_dir()
        if disable_images:
            launch_args.append("--blink-settings=imagesEnabled=false")
        if mute_audio:
            launch_args.append("--mute-audio")
        if ignore_https_errors:
            launch_args.append("--ignore-certificate-errors")
        if remote_debugging_port:
            launch_args.append(f"--remote-debugging-port={int(remote_debugging_port)}")

        resolved_exe = executable_path or find_builtin_chromium_exe()
        kwargs: dict[str, Any] = {
            "headless": headless,
            "args": launch_args,
            "ignore_default_args": ["--enable-automation"],
        }
        if resolved_exe:
            kwargs["executable_path"] = resolved_exe
        if proxy:
            kwargs["proxy"] = {"server": proxy}

        ctx_opts: dict[str, Any] = {"ignore_https_errors": ignore_https_errors}
        if user_agent:
            ctx_opts["user_agent"] = user_agent
        if viewport:
            ctx_opts["viewport"] = viewport
        if has_touch:
            ctx_opts["has_touch"] = True
        if geolocation:
            ctx_opts["geolocation"] = geolocation
            ctx_opts["permissions"] = ["geolocation"]

        if user_data_dir:
            Path(user_data_dir).mkdir(parents=True, exist_ok=True)
            context = pw.chromium.launch_persistent_context(
                user_data_dir=user_data_dir,
                **ctx_opts,
                **kwargs,
            )
            page = context.pages[0] if context.pages else context.new_page()
        else:
            browser = pw.chromium.launch(**kwargs)
            context = browser.new_context(**ctx_opts)
            page = context.new_page()

        if disable_images:
            context.route(
                "**/*", lambda route: route.abort() if route.request.resource_type == "image" else route.continue_()
            )
        if hasattr(context, "add_init_script"):
            context.add_init_script(STEALTH_INIT_SCRIPT)
            if init_script:
                context.add_init_script(init_script)

        sid = uuid.uuid4().hex[:12]
        session = ControlledBrowserSession(
            session_id=sid,
            playwright=pw,
            context=context,
            page=page,
            user_data_dir=user_data_dir,
            headless=headless,
        )
        with self._lock:
            self._sessions[sid] = session
        return sid

    def get(self, session_id: str) -> ControlledBrowserSession:
        with self._lock:
            sess = self._sessions.get(session_id)
        if sess is None:
            raise KeyError(f"Controlled browser session '{session_id}' not found.")
        return sess

    def list_sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "session_id": s.session_id,
                    "url": getattr(s.page, "url", ""),
                    "headless": s.headless,
                    "user_data_dir": s.user_data_dir,
                    "captured_responses": len(s.captured_responses),
                }
                for s in self._sessions.values()
            ]

    def close(self, session_id: str) -> bool:
        with self._lock:
            sess = self._sessions.pop(session_id, None)
        if sess is None:
            return False
        try:
            sess.context.close()
        finally:
            sess.playwright.stop()
        return True

    def enable_response_capture(
        self,
        session_id: str,
        url_pattern: str = "",
        max_items: int = 200,
    ) -> dict[str, Any]:
        sess = self.get(session_id)
        cap = max(1, min(int(max_items), 2000))

        def _on_response(response: Any) -> None:
            url = str(getattr(response, "url", ""))
            if url_pattern and url_pattern not in url:
                return
            try:
                body_text = response.text()
            except Exception:
                body_text = ""
            entry = {
                "url": url,
                "status": int(getattr(response, "status", 0)),
                "timestamp": time.time(),
                "body": body_text[:65536],
            }
            with sess.capture_lock:
                sess.captured_responses.append(entry)
                if len(sess.captured_responses) > cap:
                    del sess.captured_responses[: len(sess.captured_responses) - cap]

        sess.response_handler = _on_response
        sess.page.on("response", _on_response)
        return {"session_id": session_id, "url_pattern": url_pattern, "max_items": cap, "listening": True}

    def disable_response_capture(self, session_id: str) -> dict[str, Any]:
        sess = self.get(session_id)
        handler = sess.response_handler
        removed = False
        if handler is not None:
            if hasattr(sess.page, "remove_listener"):
                sess.page.remove_listener("response", handler)
            sess.response_handler = None
            removed = True
        return {
            "session_id": session_id,
            "listening": False,
            "detached": removed,
            "buffered": len(sess.captured_responses),
        }

    def pop_captured_responses(self, session_id: str, clear: bool = True) -> list[dict[str, Any]]:
        sess = self.get(session_id)
        with sess.capture_lock:
            items = list(sess.captured_responses)
            if clear:
                sess.captured_responses.clear()
        return items

    def add_url_redirect(
        self,
        session_id: str,
        url_pattern: str,
        target_url: str = "",
        mock_body: str | None = None,
        status: int = 200,
        content_type: str = "application/json",
    ) -> dict[str, Any]:
        sess = self.get(session_id)

        def _handler(route: Any) -> None:
            if mock_body is not None:
                route.fulfill(status=int(status), content_type=content_type, body=mock_body)
            elif target_url:
                route.continue_(url=target_url)
            else:
                route.continue_()

        sess.context.route(url_pattern, _handler)
        return {
            "session_id": session_id,
            "url_pattern": url_pattern,
            "mode": "mock" if mock_body is not None else ("redirect" if target_url else "passthrough"),
        }


_DEFAULT_MANAGER = ControlledBrowserManager()


class ControlledBrowser:
    """Extension-free CDP/Playwright atomic browser automation operations."""

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("headless", types="Bool", required=False),
            atomicMg.param("user_data_dir", types="Str", required=False),
            atomicMg.param("proxy", types="Str", required=False),
            atomicMg.param("disable_images", types="Bool", required=False),
            atomicMg.param("mute_audio", types="Bool", required=False),
            atomicMg.param("ignore_https_errors", types="Bool", required=False),
            atomicMg.param("remote_debugging_port", types="Int", required=False),
            atomicMg.param("user_agent", types="Str", required=False),
            atomicMg.param("init_script", types="Str", required=False),
            atomicMg.param("load_extension", types="Bool", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("session_id", types="Str")],
    )
    def launch_browser(
        headless: bool = False,
        user_data_dir: str | None = None,
        proxy: str | None = None,
        disable_images: bool = False,
        mute_audio: bool = False,
        ignore_https_errors: bool = False,
        remote_debugging_port: int | None = None,
        user_agent: str | None = None,
        init_script: str | None = None,
        load_extension: bool = False,
    ) -> str:
        """Launch an isolated controlled Chromium instance without requiring a browser extension."""
        return _DEFAULT_MANAGER.launch(
            headless=headless,
            user_data_dir=user_data_dir,
            proxy=proxy,
            disable_images=disable_images,
            mute_audio=mute_audio,
            ignore_https_errors=ignore_https_errors,
            remote_debugging_port=remote_debugging_port,
            user_agent=user_agent,
            init_script=init_script,
            load_extension=load_extension,
        )

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[],
        outputList=[atomicMg.param("browser_info", types="Dict")],
    )
    def get_builtin_browser_info() -> dict[str, Any]:
        """Inspect readiness and resolved paths of the bundled AstronRPA built-in Chromium browser."""
        chrome_exe = find_builtin_chromium_exe() or ""
        ext_dir = find_chromium_extension_dir() or ""
        profile_dir = get_builtin_browser_profile_dir()
        return {
            "ready": bool(chrome_exe),
            "executable_path": chrome_exe,
            "extension_dir": ext_dir,
            "extension_ready": bool(ext_dir),
            "profile_dir": profile_dir,
        }

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("url", types="Str"),
            atomicMg.param("wait_until", types="Str", required=False),
        ],
        outputList=[atomicMg.param("page_info", types="Dict")],
    )
    def open_url(session_id: str, url: str, wait_until: str = "domcontentloaded") -> dict[str, Any]:
        """Navigate controlled browser session to ``url``."""
        sess = _DEFAULT_MANAGER.get(session_id)
        sess.page.goto(url, wait_until=wait_until)
        return {"url": sess.page.url, "title": sess.page.title()}

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("script", types="Str"),
        ],
        outputList=[atomicMg.param("js_result", types="Any")],
    )
    def execute_js(session_id: str, script: str) -> Any:
        """Execute a JavaScript expression inside the controlled page."""
        sess = _DEFAULT_MANAGER.get(session_id)
        return sess.page.evaluate(script)

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("script", types="Str"),
        ],
        outputList=[atomicMg.param("injected", types="Bool")],
    )
    def inject_init_script(session_id: str, script: str) -> bool:
        """Inject JavaScript that runs before every document script (LoadStartJS / stealth)."""
        sess = _DEFAULT_MANAGER.get(session_id)
        sess.context.add_init_script(script)
        return True

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("url_pattern", types="Str", required=False),
            atomicMg.param("max_items", types="Int", required=False),
        ],
        outputList=[atomicMg.param("capture_status", types="Dict")],
    )
    def enable_response_capture(
        session_id: str,
        url_pattern: str = "",
        max_items: int = 200,
    ) -> dict[str, Any]:
        """Start capturing HTTP/XHR response bodies matching ``url_pattern``."""
        return _DEFAULT_MANAGER.enable_response_capture(
            session_id=session_id,
            url_pattern=url_pattern,
            max_items=max_items,
        )

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("clear", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("responses", types="List")],
    )
    def pop_captured_responses(session_id: str, clear: bool = True) -> list[dict[str, Any]]:
        """Retrieve captured network responses from the controlled browser session."""
        return _DEFAULT_MANAGER.pop_captured_responses(session_id=session_id, clear=clear)

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("url_pattern", types="Str"),
            atomicMg.param("target_url", types="Str", required=False),
            atomicMg.param("mock_body", types="Str", required=False),
            atomicMg.param("status", types="Int", required=False),
            atomicMg.param("content_type", types="Str", required=False),
        ],
        outputList=[atomicMg.param("route_info", types="Dict")],
    )
    def add_url_redirect(
        session_id: str,
        url_pattern: str,
        target_url: str = "",
        mock_body: str | None = None,
        status: int = 200,
        content_type: str = "application/json",
    ) -> dict[str, Any]:
        """Intercept matching URLs and redirect to ``target_url`` or fulfill with ``mock_body``."""
        return _DEFAULT_MANAGER.add_url_redirect(
            session_id=session_id,
            url_pattern=url_pattern,
            target_url=target_url,
            mock_body=mock_body,
            status=status,
            content_type=content_type,
        )

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("width", types="Int"),
            atomicMg.param("height", types="Int"),
            atomicMg.param("latitude", types="Float", required=False),
            atomicMg.param("longitude", types="Float", required=False),
        ],
        outputList=[atomicMg.param("device_state", types="Dict")],
    )
    def emulate_device(
        session_id: str,
        width: int,
        height: int,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> dict[str, Any]:
        """Override viewport dimensions and optional GPS coordinates on a controlled session."""
        sess = _DEFAULT_MANAGER.get(session_id)
        sess.page.set_viewport_size({"width": int(width), "height": int(height)})
        geo: dict[str, float] | None = None
        if latitude is not None and longitude is not None:
            geo = {"latitude": float(latitude), "longitude": float(longitude)}
            sess.context.set_geolocation(geo)
        return {"width": int(width), "height": int(height), "geolocation": geo}

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("jitter_px", types="Int", required=False),
            atomicMg.param("move_steps", types="Int", required=False),
        ],
        outputList=[atomicMg.param("click_point", types="Dict")],
    )
    def human_click(
        session_id: str,
        selector: str,
        jitter_px: int = 4,
        move_steps: int = 12,
        fingerprint: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Move pointer smoothly with bounded random offset and click the matched element (with optional auto-heal)."""
        sess = _DEFAULT_MANAGER.get(session_id)
        used_selector = selector
        healed = False
        bbox = sess.page.locator(used_selector).first.bounding_box()
        if not bbox and fingerprint:
            from astronverse.browser.element_healer import ElementHealer

            heal = ElementHealer.rescan_and_heal_on_page(sess.page, fingerprint=fingerprint, min_score=0.6)
            if heal.get("healed") and heal.get("healed_selector"):
                used_selector = str(heal["healed_selector"])
                bbox = sess.page.locator(used_selector).first.bounding_box()
                healed = True
        if not bbox:
            raise RuntimeError(f"Element '{selector}' has no visible bounding box.")
        cx = float(bbox["x"]) + float(bbox["width"]) / 2.0
        cy = float(bbox["y"]) + float(bbox["height"]) / 2.0
        j = max(0, min(int(jitter_px), int(min(bbox["width"], bbox["height"]) / 2)))
        rng = secrets.SystemRandom()
        tx = cx + (rng.uniform(-j, j) if j > 0 else 0.0)
        ty = cy + (rng.uniform(-j, j) if j > 0 else 0.0)
        sess.page.mouse.move(tx, ty, steps=max(1, int(move_steps)))
        sess.page.mouse.click(tx, ty)
        return {"x": round(tx, 2), "y": round(ty, 2), "selector_used": used_selector, "healed": healed}

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("selector", types="Str"),
        ],
        outputList=[atomicMg.param("locator_report", types="Dict")],
    )
    def validate_locator(session_id: str, selector: str) -> dict[str, Any]:
        """Validate a CSS/XPath selector and return match count and first bounding box."""
        sess = _DEFAULT_MANAGER.get(session_id)
        loc = sess.page.locator(selector)
        count = loc.count()
        bbox = loc.first.bounding_box() if count > 0 else None
        return {"selector": selector, "match_count": count, "unique": count == 1, "first_bbox": bbox}

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[atomicMg.param("session_id", types="Str")],
        outputList=[atomicMg.param("iframe_count", types="Int")],
    )
    def count_iframes(session_id: str) -> int:
        """Return total frame count (excluding main frame) in the current page."""
        sess = _DEFAULT_MANAGER.get(session_id)
        return max(0, len(sess.page.frames) - 1)

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("output_path", types="Str"),
            atomicMg.param("full_page", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("screenshot_path", types="Str")],
    )
    def capture_screenshot(session_id: str, output_path: str, full_page: bool = False) -> str:
        """Capture a screenshot of the current controlled page."""
        sess = _DEFAULT_MANAGER.get(session_id)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        sess.page.screenshot(path=output_path, full_page=full_page)
        return output_path

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("accept", types="Bool", required=False),
            atomicMg.param("prompt_text", types="Str", required=False),
        ],
        outputList=[atomicMg.param("dialog_policy", types="Dict")],
    )
    def handle_js_dialog(session_id: str, accept: bool = True, prompt_text: str = "") -> dict[str, Any]:
        """Automatically accept or dismiss browser JS alert/confirm/prompt dialogs."""
        sess = _DEFAULT_MANAGER.get(session_id)

        def _on_dialog(dialog: Any) -> None:
            sess.last_dialog = {
                "type": str(getattr(dialog, "type", "alert")),
                "message": str(getattr(dialog, "message", "")),
                "default_value": str(getattr(dialog, "default_value", "")),
            }
            if accept:
                if prompt_text:
                    dialog.accept(prompt_text)
                else:
                    dialog.accept()
            else:
                dialog.dismiss()

        sess.page.on("dialog", _on_dialog)
        return {"session_id": session_id, "accept": bool(accept), "prompt_text": prompt_text}

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("allow_popups", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("popup_policy", types="Dict")],
    )
    def set_popup_policy(session_id: str, allow_popups: bool = False) -> dict[str, Any]:
        """Control whether new popup windows are allowed or immediately closed."""
        sess = _DEFAULT_MANAGER.get(session_id)
        if not allow_popups:
            sess.page.on("popup", lambda popup_page: popup_page.close())
        return {"session_id": session_id, "allow_popups": bool(allow_popups)}

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("action", types="Str", required=False),
            atomicMg.param("cookies", types="List", required=False),
        ],
        outputList=[atomicMg.param("cookie_result", types="Any")],
    )
    def manage_cookies(
        session_id: str,
        action: str = "get",
        cookies: list[dict[str, Any]] | None = None,
    ) -> Any:
        """Get, set, or clear cookies for the controlled browser context."""
        sess = _DEFAULT_MANAGER.get(session_id)
        act = action.lower().strip()
        if act == "get":
            return list(sess.context.cookies())
        if act == "set":
            items = list(cookies or [])
            sess.context.add_cookies(items)
            return {"added": len(items)}
        if act == "clear":
            sess.context.clear_cookies()
            return {"cleared": True}
        raise ValueError(f"Unsupported cookie action '{action}'; use 'get', 'set', or 'clear'.")

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("color", types="Str", required=False),
            atomicMg.param("duration_ms", types="Int", required=False),
        ],
        outputList=[atomicMg.param("highlighted_count", types="Int")],
    )
    def highlight_selector(
        session_id: str,
        selector: str,
        color: str = "#ff4d4f",
        duration_ms: int = 1500,
    ) -> int:
        """Visually highlight elements matching ``selector`` inside the live page."""
        sess = _DEFAULT_MANAGER.get(session_id)
        js = (
            "([sel, col, dur]) => {"
            " const els = Array.from(document.querySelectorAll(sel));"
            " els.forEach(el => {"
            "  const prev = el.style.outline;"
            "  el.style.outline = '3px solid ' + col;"
            "  if (dur > 0) setTimeout(() => { el.style.outline = prev; }, dur);"
            " });"
            " return els.length;"
            "}"
        )
        return int(sess.page.evaluate(js, [selector, color, int(duration_ms)]))

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[atomicMg.param("session_id", types="Str")],
        outputList=[atomicMg.param("disabled", types="Bool")],
    )
    def disable_context_menu(session_id: str) -> bool:
        """Disable browser right-click context menu on the controlled page."""
        sess = _DEFAULT_MANAGER.get(session_id)
        sess.page.evaluate("() => { window.addEventListener('contextmenu', e => e.preventDefault(), true); }")
        return True

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("output_path", types="Str"),
        ],
        outputList=[atomicMg.param("saved_path", types="Str")],
    )
    def save_html_page(session_id: str, output_path: str) -> str:
        """Save the full rendered HTML content of the controlled page to disk."""
        sess = _DEFAULT_MANAGER.get(session_id)
        html = str(sess.page.content())
        dst = Path(output_path).resolve()
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(html, encoding="utf-8")
        return str(dst)

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[atomicMg.param("session_id", types="Str")],
        outputList=[atomicMg.param("capture_status", types="Dict")],
    )
    def disable_response_capture(session_id: str) -> dict[str, Any]:
        """Stop capturing HTTP/XHR responses on the controlled browser session."""
        return _DEFAULT_MANAGER.disable_response_capture(session_id=session_id)

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[atomicMg.param("session_id", types="Str")],
        outputList=[atomicMg.param("dialog_info", types="Dict")],
    )
    def get_last_dialog_text(session_id: str) -> dict[str, Any]:
        """Return the most recent JS dialog type and message captured by ``handle_js_dialog``."""
        sess = _DEFAULT_MANAGER.get(session_id)
        if not sess.last_dialog:
            return {"found": False, "type": "", "message": "", "default_value": ""}
        return {"found": True, **sess.last_dialog}

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[atomicMg.param("url_contains", types="Str", required=False)],
        outputList=[atomicMg.param("pages", types="List")],
    )
    def list_open_pages(url_contains: str = "") -> list[dict[str, Any]]:
        """List all currently open controlled browser sessions/pages, optionally filtered by URL."""
        sessions = _DEFAULT_MANAGER.list_sessions()
        if not url_contains.strip():
            return sessions
        needle = url_contains.strip().lower()
        return [s for s in sessions if needle in str(s.get("url", "")).lower()]

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("name", types="Str"),
            atomicMg.param("domain", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("cookie", types="Dict")],
    )
    def get_cookie(session_id: str, name: str, domain: str = "") -> dict[str, Any]:
        """Retrieve a single cookie by ``name`` (and optional ``domain``)."""
        sess = _DEFAULT_MANAGER.get(session_id)
        for ck in list(sess.context.cookies()):
            if str(ck.get("name", "")) != name:
                continue
            if domain and domain.lower() not in str(ck.get("domain", "")).lower():
                continue
            return {"found": True, "cookie": ck}
        return {"found": False, "cookie": None}

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("name", types="Str"),
            atomicMg.param("domain", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("delete_result", types="Dict")],
    )
    def delete_cookie(session_id: str, name: str, domain: str = "") -> dict[str, Any]:
        """Remove only cookies matching ``name`` (and optional ``domain``), preserving all others."""
        sess = _DEFAULT_MANAGER.get(session_id)
        all_cookies = list(sess.context.cookies())
        kept: list[dict[str, Any]] = []
        removed = 0
        for ck in all_cookies:
            name_hit = str(ck.get("name", "")) == name
            domain_hit = (not domain) or (domain.lower() in str(ck.get("domain", "")).lower())
            if name_hit and domain_hit:
                removed += 1
            else:
                kept.append(ck)
        if removed > 0:
            sess.context.clear_cookies()
            if kept:
                sess.context.add_cookies(kept)
        return {"ok": True, "removed": removed, "remaining": len(kept)}

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("source_selector", types="Str"),
            atomicMg.param("target_selector", types="Str", required=False),
            atomicMg.param("offset_x", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("offset_y", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("drag_result", types="Dict")],
    )
    def drag_and_drop(
        session_id: str,
        source_selector: str,
        target_selector: str = "",
        offset_x: float = 0.0,
        offset_y: float = 0.0,
    ) -> dict[str, Any]:
        """Drag a web element onto a target element or by a relative ``(offset_x, offset_y)``."""
        sess = _DEFAULT_MANAGER.get(session_id)
        if target_selector.strip():
            sess.page.drag_and_drop(source_selector, target_selector)
            return {"ok": True, "mode": "element_to_element", "source": source_selector, "target": target_selector}
        bbox = sess.page.locator(source_selector).first.bounding_box()
        if not bbox:
            raise RuntimeError(f"Source element '{source_selector}' has no visible bounding box.")
        sx = float(bbox["x"]) + float(bbox["width"]) / 2.0
        sy = float(bbox["y"]) + float(bbox["height"]) / 2.0
        tx, ty = sx + float(offset_x), sy + float(offset_y)
        sess.page.mouse.move(sx, sy)
        sess.page.mouse.down()
        sess.page.mouse.move(tx, ty, steps=10)
        sess.page.mouse.up()
        return {"ok": True, "mode": "offset", "from": [sx, sy], "to": [tx, ty]}

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("selector", types="Str", required=False),
        ],
        outputList=[atomicMg.param("scroll_pos", types="Dict")],
    )
    def get_scroll_position(session_id: str, selector: str = "") -> dict[str, Any]:
        """Return current ``scrollTop``, ``scrollLeft``, ``scrollHeight``, and ``scrollWidth``."""
        sess = _DEFAULT_MANAGER.get(session_id)
        js = (
            "(sel) => {"
            " const el = sel ? document.querySelector(sel) : (document.scrollingElement || document.documentElement);"
            " if (!el) return null;"
            " return {scroll_top: el.scrollTop, scroll_left: el.scrollLeft,"
            " scroll_height: el.scrollHeight, scroll_width: el.scrollWidth};"
            "}"
        )
        pos = sess.page.evaluate(js, selector)
        if not isinstance(pos, dict):
            return {"found": False, "scroll_top": 0, "scroll_left": 0}
        return {"found": True, **pos}

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[
            atomicMg.param(
                "user_data_dir",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "folder"}
                ),
            ),
            atomicMg.param("profile_name", types="Str", required=False),
        ],
        outputList=[atomicMg.param("profile_info", types="Dict")],
    )
    def select_browser_profile(user_data_dir: str, profile_name: str = "") -> dict[str, Any]:
        """Inspect Chromium/Edge ``Local State`` and resolve a profile directory by display or folder name."""
        import json

        root = Path(user_data_dir)
        local_state = root / "Local State"
        profiles: list[dict[str, str]] = []
        if local_state.is_file():
            data = json.loads(local_state.read_text(encoding="utf-8"))
            info_cache = ((data.get("profile") or {}).get("info_cache")) or {}
            for dir_name, meta in info_cache.items():
                if isinstance(meta, dict):
                    profiles.append(
                        {
                            "profile_dir": dir_name,
                            "display_name": str(meta.get("name") or dir_name),
                            "user_name": str(meta.get("user_name") or ""),
                            "full_path": str(root / dir_name),
                        }
                    )
        selected = None
        if profile_name.strip():
            want = profile_name.strip().lower()
            for p in profiles:
                if want in {p["profile_dir"].lower(), p["display_name"].lower(), p["user_name"].lower()}:
                    selected = p
                    break
        elif profiles:
            selected = profiles[0]
        return {
            "found": selected is not None,
            "selected": selected,
            "profiles": profiles,
            "launch_args": [f"--profile-directory={selected['profile_dir']}"] if selected else [],
        }

    @staticmethod
    @atomicMg.atomic(
        "ControlledBrowser",
        inputList=[atomicMg.param("session_id", types="Str")],
        outputList=[atomicMg.param("closed", types="Bool")],
    )
    def close_browser(session_id: str) -> bool:
        """Close a controlled browser session and release its resources."""
        return _DEFAULT_MANAGER.close(session_id)
