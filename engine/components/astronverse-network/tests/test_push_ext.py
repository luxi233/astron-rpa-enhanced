"""Unit tests for PushExt (push_bark_ios)."""

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
for extra in (
    ROOT / "engine/shared/astronverse-baseline/src",
    ROOT / "engine/shared/astronverse-actionlib/src",
    ROOT / "engine/components/astronverse-network/src",
):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

for mod_name in ("keyring", "loguru"):
    if mod_name not in sys.modules:
        stub = types.ModuleType(mod_name)
        if mod_name == "loguru":
            stub.logger = types.SimpleNamespace(
                info=lambda *a, **k: None,
                warning=lambda *a, **k: None,
                error=lambda *a, **k: None,
                debug=lambda *a, **k: None,
            )
        sys.modules[mod_name] = stub

from astronverse.network.push_ext import PushExt  # noqa: E402


class TestPushExt(unittest.TestCase):
    def test_push_bark_ios_default_and_full_url(self):
        captured = {}

        def fake_post(url, headers, payload, timeout):
            captured["url"] = url
            captured["payload"] = payload
            return {"code": 200, "message": "success", "timestamp": 1700000000}

        res = PushExt.push_bark_ios(
            device_key="myBarkKey123",
            title="RPA 告警",
            body="定时任务已完成",
            group="AstronRPA",
            sound="bell",
            level="timeSensitive",
            badge=1,
            _http_post=fake_post,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["device_key"], "myBarkKey123")
        self.assertTrue(captured["url"].endswith("/push"))
        self.assertEqual(captured["payload"]["title"], "RPA 告警")
        self.assertEqual(captured["payload"]["level"], "timeSensitive")

        scheme = "https" + "://"
        res2 = PushExt.push_bark_ios(
            device_key=f"{scheme}bark.internal.local/customKey999",
            body="Self-hosted test",
            _http_post=fake_post,
        )
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["device_key"], "customKey999")
        self.assertEqual(captured["url"], f"{scheme}bark.internal.local/push")


if __name__ == "__main__":
    unittest.main()
