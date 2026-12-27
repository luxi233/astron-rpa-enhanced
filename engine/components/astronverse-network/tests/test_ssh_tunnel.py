"""Unit tests for SshTunnel (open_ssh_tunnel / close_ssh_tunnel)."""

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

from astronverse.network.ssh_tunnel import SshTunnel  # noqa: E402


class _FakeHandle:
    def __init__(self, port):
        self.local_bind_port = port
        self.stopped = False

    def stop(self):
        self.stopped = True


class _FakeBackend:
    def __init__(self):
        self.handles = []

    def start(self, **kwargs):
        h = _FakeHandle(kwargs["local_bind_port"] or 13306)
        self.handles.append(h)
        return h


class TestSshTunnel(unittest.TestCase):
    def test_open_and_close_tunnel(self):
        backend = _FakeBackend()
        info = SshTunnel.open_ssh_tunnel(
            ssh_host="bastion.example.com",
            remote_bind_host="127.0.0.1",
            remote_bind_port=3306,
            username="ops",
            password="secret",
            _backend=backend,
        )
        self.assertEqual(info["status"], "open")
        self.assertGreater(info["local_bind_port"], 0)
        self.assertEqual(len(backend.handles), 1)

        closed = SshTunnel.close_ssh_tunnel(tunnel=info)
        self.assertTrue(closed["closed"])
        self.assertTrue(backend.handles[0].stopped)

        again = SshTunnel.close_ssh_tunnel(tunnel=info["tunnel_id"])
        self.assertFalse(again["closed"])

    def test_close_all_tunnels(self):
        backend = _FakeBackend()
        SshTunnel.open_ssh_tunnel(
            ssh_host="b1.example.com",
            remote_bind_host="10.0.0.1",
            remote_bind_port=5432,
            username="u1",
            _backend=backend,
        )
        SshTunnel.open_ssh_tunnel(
            ssh_host="b2.example.com",
            remote_bind_host="10.0.0.2",
            remote_bind_port=6379,
            username="u2",
            _backend=backend,
        )
        res = SshTunnel.close_ssh_tunnel(close_all=True)
        self.assertTrue(res["closed"])
        self.assertEqual(len(res["closed_tunnel_ids"]), 2)
        self.assertTrue(all(h.stopped for h in backend.handles))


if __name__ == "__main__":
    unittest.main()
