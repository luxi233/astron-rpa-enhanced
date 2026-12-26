"""单元测试：建立钉钉机器人连接 + 机器人发送单聊消息（全消息类型/本地媒体上传/自动分批/令牌刷新）。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

# 最小化 stub（本地无完整 actionlib/requests 安装环境时也可运行）
if "astronverse.actionlib" not in sys.modules:
    actionlib_pkg = types.ModuleType("astronverse.actionlib")

    class _AtomicFormTypeMetaCls(type):
        def __getattr__(cls, name):
            return types.SimpleNamespace(value=name)

    class _AtomicFormType(metaclass=_AtomicFormTypeMetaCls):
        pass

    class _AtomicFormTypeMeta:
        def __init__(self, *args, **kwargs):
            pass

    class _AtomicLevel(metaclass=_AtomicFormTypeMetaCls):
        pass

    class _AtomicOption:
        def __init__(self, *args, **kwargs):
            pass

    actionlib_pkg.AtomicFormType = _AtomicFormType
    actionlib_pkg.AtomicFormTypeMeta = _AtomicFormTypeMeta
    actionlib_pkg.AtomicLevel = _AtomicLevel
    actionlib_pkg.AtomicOption = _AtomicOption

    atomic_mod = types.ModuleType("astronverse.actionlib.atomic")

    class _AtomicMg:
        @staticmethod
        def atomic(*args, **kwargs):
            def _dec(fn):
                return fn

            return _dec

        @staticmethod
        def param(*args, **kwargs):
            return (args, kwargs)

    atomic_mod.atomicMg = _AtomicMg
    sys.modules["astronverse.actionlib"] = actionlib_pkg
    sys.modules["astronverse.actionlib.atomic"] = atomic_mod

if "requests" not in sys.modules:
    req_mod = types.ModuleType("requests")

    class _DummyResponse:
        pass

    req_mod.Response = _DummyResponse
    req_mod.get = lambda *a, **kw: None
    req_mod.post = lambda *a, **kw: None
    req_mod.put = lambda *a, **kw: None
    sys.modules["requests"] = req_mod

if "astronverse.dingtalk.dingtalk_online_sheet" not in sys.modules:
    sheet_stub = types.ModuleType("astronverse.dingtalk.dingtalk_online_sheet")
    sheet_stub.DingTalkOnlineSheet = object
    sys.modules["astronverse.dingtalk.dingtalk_online_sheet"] = sheet_stub

from astronverse.dingtalk.dingtalk import DingTalk, _normalize_user_ids


class _FakeResp:
    def __init__(self, payload: dict, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


class TestDingTalkRobot(unittest.TestCase):
    def test_normalize_user_ids(self):
        self.assertEqual(_normalize_user_ids("u1, u2;\nu3\nu1"), ["u1", "u2", "u3"])
        self.assertEqual(_normalize_user_ids(["u1", "u2,u3", ""]), ["u1", "u2", "u3"])

    def test_connect_robot_new_oauth2_and_fallback(self):
        # 1) 新版 /v1.0/oauth2/accessToken 成功
        with patch("astronverse.dingtalk.dingtalk.requests.post") as mock_post:
            mock_post.return_value = _FakeResp({"accessToken": "tok_new_123", "expireIn": 7200})
            robot = DingTalk.connect_robot("ding_app_001", "sec_001")
            self.assertEqual(robot["access_token"], "tok_new_123")
            self.assertEqual(robot["robot_code"], "ding_app_001")
            self.assertGreater(robot["expires_at"], time.time() + 7000)

        # 2) 新版失败时自动降级旧版 /gettoken
        with (
            patch("astronverse.dingtalk.dingtalk.requests.post", side_effect=RuntimeError("network")),
            patch("astronverse.dingtalk.dingtalk.requests.get") as mock_get,
        ):
            mock_get.return_value = _FakeResp({"errcode": 0, "access_token": "tok_legacy_456", "expires_in": 3600})
            robot = DingTalk.connect_robot("ding_app_002", "sec_002", robot_code="rc_custom")
            self.assertEqual(robot["access_token"], "tok_legacy_456")
            self.assertEqual(robot["robot_code"], "rc_custom")

    def test_send_single_chat_text_and_batch_split(self):
        robot = {
            "app_key": "ding_app_001",
            "app_secret": "sec_001",
            "robot_code": "ding_app_001",
            "access_token": "tok_valid",
            "expires_at": time.time() + 3600,
            "base_url": "https://api.dingtalk.com",
            "oapi_base_url": "https://oapi.dingtalk.com",
        }
        users = [f"u{i}" for i in range(25)]
        posted_batches = []

        def fake_post(url, headers=None, json=None, timeout=15):
            self.assertTrue(url.endswith("/v1.0/robot/oToMessages/batchSend"))
            self.assertEqual(headers["x-acs-dingtalk-access-token"], "tok_valid")
            posted_batches.append(json)
            idx = len(posted_batches)
            return _FakeResp(
                {
                    "processQueryKey": f"pqk_{idx}",
                    "invalidStaffIdList": ["u24"] if idx == 2 else [],
                    "flowControlledStaffIdList": [],
                }
            )

        with patch("astronverse.dingtalk.dingtalk.requests.post", side_effect=fake_post):
            res = DingTalk.send_robot_single_chat(robot, users, msg_type="text", content="你好，审批已通过")

        self.assertEqual(len(posted_batches), 2)
        self.assertEqual(len(posted_batches[0]["userIds"]), 20)
        self.assertEqual(len(posted_batches[1]["userIds"]), 5)
        self.assertEqual(posted_batches[0]["msgKey"], "sampleText")
        self.assertEqual(json.loads(posted_batches[0]["msgParam"]), {"content": "你好，审批已通过"})
        self.assertEqual(res["processQueryKey"], "pqk_1")
        self.assertEqual(res["processQueryKeys"], ["pqk_1", "pqk_2"])
        self.assertEqual(res["invalidStaffIdList"], ["u24"])
        self.assertEqual(res["sentUserCount"], 24)

    def test_send_single_chat_local_image_and_file_upload_and_token_refresh(self):
        robot = {
            "app_key": "ding_app_001",
            "app_secret": "sec_001",
            "robot_code": "ding_app_001",
            "access_token": "tok_expired",
            "expires_at": time.time() - 10,  # 已过期，应触发自动刷新
            "base_url": "https://api.dingtalk.com",
            "oapi_base_url": "https://oapi.dingtalk.com",
        }

        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tf.write(b"\x89PNG\r\n\x1a\n")
            tmp_img = tf.name

        try:
            calls = []

            def fake_post(url, **kwargs):
                calls.append((url, kwargs))
                if url.endswith("/v1.0/oauth2/accessToken"):
                    return _FakeResp({"accessToken": "tok_refreshed", "expireIn": 7200})
                if url.endswith("/media/upload"):
                    return _FakeResp({"errcode": 0, "media_id": "@lADP_media_999"})
                if url.endswith("/v1.0/robot/oToMessages/batchSend"):
                    return _FakeResp({"processQueryKey": "pqk_img"})
                raise AssertionError(f"Unexpected URL: {url}")

            with patch("astronverse.dingtalk.dingtalk.requests.post", side_effect=fake_post):
                res = DingTalk.send_robot_single_chat(robot, "u100", msg_type="image", content=tmp_img)

            self.assertEqual(robot["access_token"], "tok_refreshed")
            self.assertEqual(res["msgKey"], "sampleImageMsg")
            send_body = calls[-1][1]["json"]
            self.assertEqual(json.loads(send_body["msgParam"]), {"photoURL": "@lADP_media_999"})
        finally:
            os.unlink(tmp_img)

    def test_send_single_chat_markdown_link_action_card_raw(self):
        robot = {
            "app_key": "ding_app_001",
            "robot_code": "ding_app_001",
            "access_token": "tok_valid",
            "expires_at": time.time() + 3600,
        }
        captured = []

        def fake_post(url, **kwargs):
            captured.append(kwargs["json"])
            return _FakeResp({"processQueryKey": "pqk"})

        with patch("astronverse.dingtalk.dingtalk.requests.post", side_effect=fake_post):
            DingTalk.send_robot_single_chat(robot, "u1", msg_type="markdown", title="日报", content="### 今日完成")
            DingTalk.send_robot_single_chat(
                robot, "u1", msg_type="link", title="报表", content="点击查看", pic_url="https://a/b.png", message_url="https://a/r"
            )
            DingTalk.send_robot_single_chat(
                robot, "u1", msg_type="action_card", title="审批", content="请确认", single_title="立即处理", message_url="https://a/ok"
            )
            DingTalk.send_robot_single_chat(
                robot, "u1", msg_type="raw", msg_key="sampleText", content='{"content":"raw_ok"}'
            )

        self.assertEqual(captured[0]["msgKey"], "sampleMarkdown")
        self.assertEqual(captured[1]["msgKey"], "sampleLink")
        self.assertEqual(captured[2]["msgKey"], "sampleActionCard")
        self.assertEqual(json.loads(captured[2]["msgParam"])["singleTitle"], "立即处理")
        self.assertEqual(captured[3]["msgKey"], "sampleText")
        self.assertEqual(json.loads(captured[3]["msgParam"]), {"content": "raw_ok"})


if __name__ == "__main__":
    unittest.main()
