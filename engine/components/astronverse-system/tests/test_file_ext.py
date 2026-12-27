"""Unit tests for FileExt (16 file extension utility instructions)."""

import base64
import hashlib
import os
import sys
import tempfile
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

from astronverse.system.file_ext import FileExt  # noqa: E402


class TestFileExt(unittest.TestCase):
    def test_all_16_file_ext_commands(self):
        # 1. is_filename_valid
        self.assertTrue(FileExt.is_filename_valid(filename="report_2026.xlsx")["valid"])
        self.assertFalse(FileExt.is_filename_valid(filename="bad:name?.txt")["valid"])
        self.assertFalse(FileExt.is_filename_valid(filename="CON.txt")["valid"])

        with tempfile.TemporaryDirectory() as tmp:
            # 13. create_dirs & 14. is_empty_dir
            nested = FileExt.join_path(base_path=tmp, parts=["a", "b", "c"])
            FileExt.create_dirs(dir_path=nested)
            self.assertTrue(FileExt.is_directory(path=nested))
            self.assertFalse(FileExt.is_file(path=nested))
            self.assertTrue(FileExt.is_empty_dir(dir_path=nested))

            # 6. get_parent_dir
            self.assertEqual(FileExt.get_parent_dir(path=nested, levels=2), os.path.join(tmp, "a"))

            # Create sample UTF-8 file
            fpath = FileExt.join_path(base_path=nested, parts="hello.txt")
            content = "你好，星辰RPA！".encode("utf-8")
            Path(fpath).write_bytes(content)

            # 8, 9, 10: filename / is_file / is_empty_dir
            self.assertEqual(FileExt.get_filename(path=fpath, with_extension=True), "hello.txt")
            self.assertEqual(FileExt.get_filename(path=fpath, with_extension=False), "hello")
            self.assertTrue(FileExt.is_file(path=fpath))
            self.assertFalse(FileExt.is_empty_dir(dir_path=nested))

            # 2. is_file_in_use
            self.assertFalse(FileExt.is_file_in_use(file_path=fpath))

            # 4, 5, 7: creation_time, modified_time, size
            ct = FileExt.get_creation_time(path=fpath)
            mt = FileExt.get_modified_time(path=fpath)
            self.assertEqual(len(ct), 19)
            self.assertEqual(len(mt), 19)
            self.assertEqual(FileExt.get_size(path=fpath, unit="B"), len(content))

            # 11. expand_env_path
            expanded = FileExt.expand_env_path(
                path="%MY_ROOT%/sub/$LEAF",
                extra_env={"MY_ROOT": "/data", "LEAF": "file.csv"},
            )
            self.assertEqual(expanded, "/data/sub/file.csv")

            # 12. compute_md5
            expected_md5 = hashlib.md5(content).hexdigest()
            self.assertEqual(FileExt.compute_md5(file_path=fpath), expected_md5)
            self.assertEqual(FileExt.compute_md5(file_path=fpath, uppercase=True), expected_md5.upper())

            # 15. base64_encode_file
            b64 = FileExt.base64_encode_file(file_path=fpath)
            self.assertEqual(b64, base64.b64encode(content).decode("ascii"))
            uri = FileExt.base64_encode_file(file_path=fpath, data_uri=True)
            self.assertTrue(uri.startswith("data:text/plain;base64,"))

            # 16. detect_text_encoding (utf-8, utf-8-sig, gbk)
            det_utf8 = FileExt.detect_text_encoding(file_path=fpath)
            self.assertEqual(det_utf8["encoding"], "utf-8")

            bom_path = FileExt.join_path(base_path=nested, parts="bom.txt")
            Path(bom_path).write_bytes(b"\xef\xbb\xbf" + content)
            det_bom = FileExt.detect_text_encoding(file_path=bom_path)
            self.assertEqual(det_bom["encoding"], "utf-8-sig")
            self.assertTrue(det_bom["bom"])

            gbk_path = FileExt.join_path(base_path=nested, parts="gbk.txt")
            Path(gbk_path).write_bytes("中文GBK编码测试".encode("gbk"))
            det_gbk = FileExt.detect_text_encoding(file_path=gbk_path)
            self.assertIn(det_gbk["encoding"], ("gb18030", "gbk", "gb2312"))


if __name__ == "__main__":
    unittest.main()
