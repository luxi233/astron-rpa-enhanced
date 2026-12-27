"""Unit tests for CredentialExt (Windows Credential Manager add/get/delete)."""

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
for extra in (
    ROOT / "engine/shared/astronverse-baseline/src",
    ROOT / "engine/shared/astronverse-actionlib/src",
    ROOT / "engine/components/astronverse-system/src",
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

from astronverse.system.credential_ext import CredentialExt  # noqa: E402


class TestCredentialExt(unittest.TestCase):
    def test_add_get_delete_windows_credential(self):
        store = {}
        added = CredentialExt.add_windows_credential(
            target_name="ERP_PROD",
            username="admin",
            password="s3cr3t!value",
            comment="Production ERP",
            persist="local_machine",
            _store=store,
        )
        self.assertTrue(added["added"])

        got = CredentialExt.get_windows_credential(target_name="ERP_PROD", _store=store)
        self.assertTrue(got["found"])
        self.assertEqual(got["username"], "admin")
        self.assertEqual(got["password"], "s3cr3t!value")
        self.assertEqual(got["comment"], "Production ERP")

        deleted = CredentialExt.delete_windows_credential(target_name="ERP_PROD", _store=store)
        self.assertTrue(deleted["deleted"])

        missing = CredentialExt.get_windows_credential(target_name="ERP_PROD", _store=store)
        self.assertFalse(missing["found"])

        del_again = CredentialExt.delete_windows_credential(target_name="ERP_PROD", _store=store)
        self.assertFalse(del_again["deleted"])


if __name__ == "__main__":
    unittest.main()
