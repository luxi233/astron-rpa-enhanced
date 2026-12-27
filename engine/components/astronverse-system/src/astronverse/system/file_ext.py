"""文件扩展功能指令集（16 条指令）.

Clean-room cross-platform file & path utility suite covering:
filename validation, file lock check, path joining, creation/modified time,
parent dir, file/folder size, filename extraction, is_dir/is_file,
environment variable expansion, MD5 hashing, nested mkdir, empty dir check,
Base64 encoding, and text file encoding detection.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import mimetypes
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union

from astronverse.actionlib.atomic import atomicMg

_WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *{f"COM{i}" for i in range(1, 10)},
    *{f"LPT{i}" for i in range(1, 10)},
}
_ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class FileExt:
    """文件扩展功能指令集（16 条）."""

    # 1. 文件名是否合规
    @staticmethod
    @atomicMg.atomic("FileExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def is_filename_valid(
        filename: str,
        strict_windows: bool = True,
    ) -> Dict[str, Any]:
        name = str(filename or "")
        reasons: List[str] = []
        if not name or not name.strip():
            reasons.append("empty_filename")
        if len(name) > 255:
            reasons.append("exceeds_255_chars")
        if _ILLEGAL_CHARS_RE.search(name):
            reasons.append("contains_illegal_characters")
        if strict_windows:
            if name.endswith(" ") or name.endswith("."):
                reasons.append("trailing_space_or_dot")
            stem = name.split(".", 1)[0].upper()
            if stem in _WINDOWS_RESERVED_NAMES:
                reasons.append("windows_reserved_name")
        sanitized = _ILLEGAL_CHARS_RE.sub("_", name).strip(" .")[:255] or "unnamed"
        return {
            "valid": len(reasons) == 0,
            "filename": name,
            "reasons": reasons,
            "sanitized": sanitized,
        }

    # 2. 检查文件是否被占用
    @staticmethod
    @atomicMg.atomic("FileExt", inputList=[], outputList=[atomicMg.param("in_use", types="Bool")])
    def is_file_in_use(file_path: str) -> bool:
        p = str(file_path or "").strip()
        if not os.path.exists(p):
            raise FileNotFoundError(f"File not found: {p}")
        if os.path.isdir(p):
            return False

        if sys.platform == "win32":
            try:
                os.rename(p, p)
                return False
            except OSError:
                return True

        try:
            import fcntl

            with open(p, "rb+") as fh:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                    return False
                except BlockingIOError:
                    return True
        except PermissionError:
            return True
        except OSError:
            return False

    # 3. 合成一个路径
    @staticmethod
    @atomicMg.atomic("FileExt", inputList=[], outputList=[atomicMg.param("joined_path", types="Str")])
    def join_path(
        base_path: str,
        parts: Union[str, Sequence[str]],
        normalize: bool = True,
    ) -> str:
        segs = [parts] if isinstance(parts, str) else [str(x) for x in (parts or [])]
        joined = os.path.join(str(base_path), *segs)
        return os.path.normpath(joined) if normalize else joined

    # 4. 获取创建时间
    @staticmethod
    @atomicMg.atomic("FileExt", inputList=[], outputList=[atomicMg.param("creation_time", types="Any")])
    def get_creation_time(
        path: str,
        time_format: str = "%Y-%m-%d %H:%M:%S",
        as_timestamp: bool = False,
    ) -> Union[str, float]:
        if not os.path.exists(path):
            raise FileNotFoundError(f"Path not found: {path}")
        st = os.stat(path)
        ts = getattr(st, "st_birthtime", st.st_ctime)
        if as_timestamp:
            return float(ts)
        return datetime.datetime.fromtimestamp(ts).strftime(time_format)

    # 5. 获取修改时间
    @staticmethod
    @atomicMg.atomic("FileExt", inputList=[], outputList=[atomicMg.param("modified_time", types="Any")])
    def get_modified_time(
        path: str,
        time_format: str = "%Y-%m-%d %H:%M:%S",
        as_timestamp: bool = False,
    ) -> Union[str, float]:
        if not os.path.exists(path):
            raise FileNotFoundError(f"Path not found: {path}")
        ts = os.path.getmtime(path)
        if as_timestamp:
            return float(ts)
        return datetime.datetime.fromtimestamp(ts).strftime(time_format)

    # 6. 获取上一级目录
    @staticmethod
    @atomicMg.atomic("FileExt", inputList=[], outputList=[atomicMg.param("parent_dir", types="Str")])
    def get_parent_dir(path: str, levels: int = 1) -> str:
        cur = Path(os.path.normpath(str(path)))
        for _ in range(max(1, int(levels))):
            cur = cur.parent
        return str(cur)

    # 7. 获取大小
    @staticmethod
    @atomicMg.atomic("FileExt", inputList=[], outputList=[atomicMg.param("size", types="Float")])
    def get_size(
        path: str,
        unit: str = "B",
        decimals: int = 2,
    ) -> Union[int, float]:
        if not os.path.exists(path):
            raise FileNotFoundError(f"Path not found: {path}")
        if os.path.isfile(path):
            total_bytes = os.path.getsize(path)
        else:
            total_bytes = 0
            for root, _, files in os.walk(path):
                for fn in files:
                    fp = os.path.join(root, fn)
                    try:
                        total_bytes += os.path.getsize(fp)
                    except OSError:
                        pass

        u = str(unit or "B").strip().upper()
        divisors = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3, "TB": 1024**4}
        if u not in divisors:
            raise ValueError(f"Unsupported size unit: {unit}")
        if u == "B":
            return int(total_bytes)
        return round(total_bytes / divisors[u], int(decimals))

    # 8. 获取文件名称
    @staticmethod
    @atomicMg.atomic("FileExt", inputList=[], outputList=[atomicMg.param("filename", types="Str")])
    def get_filename(path: str, with_extension: bool = True) -> str:
        p = Path(str(path))
        return p.name if with_extension else p.stem

    # 9. 是否为目录
    @staticmethod
    @atomicMg.atomic("FileExt", inputList=[], outputList=[atomicMg.param("is_dir", types="Bool")])
    def is_directory(path: str) -> bool:
        return os.path.isdir(str(path))

    # 10. 是否为文件
    @staticmethod
    @atomicMg.atomic("FileExt", inputList=[], outputList=[atomicMg.param("is_file", types="Bool")])
    def is_file(path: str) -> bool:
        return os.path.isfile(str(path))

    # 11. 展开路径中的环境变量
    @staticmethod
    @atomicMg.atomic("FileExt", inputList=[], outputList=[atomicMg.param("expanded_path", types="Str")])
    def expand_env_path(path: str, extra_env: Optional[Dict[str, str]] = None) -> str:
        text = str(path or "")
        env = dict(os.environ)
        if extra_env:
            env.update({str(k): str(v) for k, v in extra_env.items()})
        # Support Windows-style %VAR% on all platforms
        text = re.sub(r"%([A-Za-z_][A-Za-z0-9_]*)%", lambda m: env.get(m.group(1), m.group(0)), text)
        # Support POSIX $VAR / ${VAR}
        text = re.sub(
            r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)",
            lambda m: env.get(m.group(1) or m.group(2), m.group(0)),
            text,
        )
        return os.path.expanduser(text)

    # 12. 计算 MD5
    @staticmethod
    @atomicMg.atomic("FileExt", inputList=[], outputList=[atomicMg.param("md5_hash", types="Str")])
    def compute_md5(file_path: str, uppercase: bool = False, chunk_size: int = 65536) -> str:
        if not os.path.isfile(file_path):
            raise FileNotFoundError(f"File not found: {file_path}")
        h = hashlib.md5()
        with open(file_path, "rb") as fh:
            while True:
                chunk = fh.read(max(4096, int(chunk_size)))
                if not chunk:
                    break
                h.update(chunk)
        digest = h.hexdigest()
        return digest.upper() if uppercase else digest

    # 13. 创建多级文件夹
    @staticmethod
    @atomicMg.atomic("FileExt", inputList=[], outputList=[atomicMg.param("dir_path", types="Str")])
    def create_dirs(dir_path: str, exist_ok: bool = True) -> str:
        p = Path(str(dir_path))
        p.mkdir(parents=True, exist_ok=bool(exist_ok))
        return str(p)

    # 14. 是否为空文件夹
    @staticmethod
    @atomicMg.atomic("FileExt", inputList=[], outputList=[atomicMg.param("is_empty", types="Bool")])
    def is_empty_dir(dir_path: str, ignore_hidden: bool = False) -> bool:
        if not os.path.isdir(dir_path):
            raise NotADirectoryError(f"Directory not found: {dir_path}")
        entries = os.listdir(dir_path)
        if ignore_hidden:
            entries = [e for e in entries if not e.startswith(".")]
        return len(entries) == 0

    # 15. Base64 编码文件
    @staticmethod
    @atomicMg.atomic("FileExt", inputList=[], outputList=[atomicMg.param("base64_str", types="Str")])
    def base64_encode_file(file_path: str, data_uri: bool = False) -> str:
        if not os.path.isfile(file_path):
            raise FileNotFoundError(f"File not found: {file_path}")
        raw = Path(file_path).read_bytes()
        b64 = base64.b64encode(raw).decode("ascii")
        if data_uri:
            mime, _ = mimetypes.guess_type(file_path)
            return f"data:{mime or 'application/octet-stream'};base64,{b64}"
        return b64

    # 16. 检测文本文件编码
    @staticmethod
    @atomicMg.atomic("FileExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def detect_text_encoding(
        file_path: str,
        sample_bytes: int = 65536,
    ) -> Dict[str, Any]:
        if not os.path.isfile(file_path):
            raise FileNotFoundError(f"File not found: {file_path}")
        with open(file_path, "rb") as fh:
            raw = fh.read(max(1024, int(sample_bytes)))

        if not raw:
            return {"encoding": "utf-8", "confidence": 1.0, "bom": False}

        # BOM check first
        boms = [
            (b"\xef\xbb\xbf", "utf-8-sig"),
            (b"\xff\xfe\x00\x00", "utf-32-le"),
            (b"\x00\x00\xfe\xff", "utf-32-be"),
            (b"\xff\xfe", "utf-16-le"),
            (b"\xfe\xff", "utf-16-be"),
        ]
        for sig, enc in boms:
            if raw.startswith(sig):
                return {"encoding": enc, "confidence": 1.0, "bom": True}

        # Pure ASCII check
        try:
            raw.decode("ascii")
            return {"encoding": "ascii", "confidence": 1.0, "bom": False}
        except UnicodeDecodeError:
            pass

        # Strict UTF-8 check
        try:
            raw.decode("utf-8")
            return {"encoding": "utf-8", "confidence": 0.99, "bom": False}
        except UnicodeDecodeError:
            pass

        # Optional chardet
        try:
            import chardet  # type: ignore

            det = chardet.detect(raw)
            if det and det.get("encoding"):
                return {
                    "encoding": str(det["encoding"]).lower(),
                    "confidence": float(det.get("confidence", 0.0)),
                    "bom": False,
                }
        except ImportError:
            pass

        # Fallback probe order for CJK & legacy encodings
        for enc, conf in (("gb18030", 0.85), ("gbk", 0.8), ("big5", 0.75), ("shift_jis", 0.7), ("latin-1", 0.5)):
            try:
                raw.decode(enc)
                return {"encoding": enc, "confidence": conf, "bom": False}
            except UnicodeDecodeError:
                continue

        return {"encoding": "unknown", "confidence": 0.0, "bom": False}
