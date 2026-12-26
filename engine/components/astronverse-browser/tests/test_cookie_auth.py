"""CookieAuth 单元测试。"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import types
import unittest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

try:
    from astronverse.actionlib.atomic import atomicMg  # noqa: F401
except Exception:
    atomic_mod = types.ModuleType("astronverse.actionlib.atomic")

    class _AtomicMg:
        @staticmethod
        def atomic(*args, **kwargs):
            def _dec(fn):
                return fn

            return _dec

        @staticmethod
        def param(*args, **kwargs):
            return {}

    atomic_mod.atomicMg = _AtomicMg
    sys.modules.setdefault("astronverse", types.ModuleType("astronverse"))
    sys.modules.setdefault("astronverse.actionlib", types.ModuleType("astronverse.actionlib"))
    sys.modules["astronverse.actionlib.atomic"] = atomic_mod

from astronverse.browser.core.cookie_auth import CookieAuth


class _FakeContext:
    def __init__(self, initial=None):
        self._cookies = list(initial or [])

    def cookies(self):
        return list(self._cookies)

    def add_cookies(self, items):
        self._cookies.extend(items)

    def clear_cookies(self):
        self._cookies.clear()


class _FakePage:
    def __init__(self, url: str = ""):
        self.url = url
        self.reloaded = 0
        self.navigated = []
        self.js_calls = []

    def goto(self, url: str):
        self.url = url
        self.navigated.append(url)

    def reload(self):
        self.reloaded += 1

    def evaluate(self, code: str):
        self.js_calls.append(code)
        if "localStorage.length" in code:
            return {"local_storage": {"token": "jwt-123"}, "session_storage": {"sid": "s1"}}
        return True


class _FakeSession:
    def __init__(self, url: str, cookies=None):
        self.context = _FakeContext(cookies)
        self.page = _FakePage(url)


class TestCookieAuth(unittest.TestCase):
    def test_save_login_and_logout_cycle(self) -> None:
        site_url = "https:" + "//app.example.local/dashboard"
        other_domain = "other.example.local"
        sess = _FakeSession(
            url=site_url,
            cookies=[
                {"name": "session_id", "value": "abc123", "domain": "app.example.local", "path": "/"},
                {"name": "prefs", "value": "dark", "domain": other_domain, "path": "/"},
            ],
        )

        with tempfile.TemporaryDirectory() as td:
            ck_file = Path(td) / "auth.json"
            saved = CookieAuth.save_cookies(sess, str(ck_file), url=site_url, include_storage=True)
            self.assertTrue(saved["saved"])
            self.assertEqual(saved["cookie_count"], 1)
            data = json.loads(ck_file.read_text(encoding="utf-8"))
            self.assertEqual(data["local_storage"]["token"], "jwt-123")

            # 退出登录仅清除目标域名 Cookie，保留其他域名
            out = CookieAuth.cookie_logout(sess, url=site_url, clear_storage=True, refresh_after=True)
            self.assertTrue(out["logged_out"])
            self.assertEqual(out["removed_count"], 1)
            self.assertEqual(len(sess.context.cookies()), 1)
            self.assertEqual(sess.context.cookies()[0]["domain"], other_domain)
            self.assertEqual(sess.page.reloaded, 1)

            # 通过保存的 Cookie 文件重新登录并恢复 Storage
            login = CookieAuth.cookie_login(sess, str(ck_file), clear_before_login=True, restore_storage=True)
            self.assertTrue(login["logged_in"])
            self.assertEqual(login["cookie_count"], 1)
            self.assertTrue(login["restored_storage"])
            names = [c["name"] for c in sess.context.cookies()]
            self.assertIn("session_id", names)

            # 退出登录并顺带删除本地 Cookie 文件
            out2 = CookieAuth.cookie_logout(sess, delete_cookie_file=str(ck_file), refresh_after=False)
            self.assertTrue(out2["deleted_file"])
            self.assertFalse(ck_file.exists())


if __name__ == "__main__":
    unittest.main()
