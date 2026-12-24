"""Archive compression, safe extraction, inspection, and integrity verification."""

from __future__ import annotations

import fnmatch
import hashlib
import pathlib
import tarfile
import zipfile
from typing import Any

from astronverse.actionlib import (
    AtomicFormType,
    AtomicFormTypeMeta,
    AtomicLevel,
    AtomicOption,
)
from astronverse.actionlib.atomic import atomicMg

_ZIP_FILE_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"filters": [".zip"], "file_type": "file"},
)
_TAR_FILE_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"filters": [".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz"], "file_type": "file"},
)
_ARCHIVE_FILE_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"filters": [".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz"], "file_type": "file"},
)
_FOLDER_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"file_type": "folder"},
)
_TAR_COMPRESSION_OPTIONS = [
    AtomicOption(label="GZIP (.tar.gz)", value="gz"),
    AtomicOption(label="BZIP2 (.tar.bz2)", value="bz2"),
    AtomicOption(label="XZ (.tar.xz)", value="xz"),
    AtomicOption(label="不压缩 (.tar)", value="none"),
]


def _is_excluded(rel_posix: str, exclude_patterns: list[str]) -> bool:
    for pat in exclude_patterns:
        if fnmatch.fnmatch(rel_posix, pat) or fnmatch.fnmatch(pathlib.PurePosixPath(rel_posix).name, pat):
            return True
    return False


def _ensure_safe_destination(dest_root: pathlib.Path, member_name: str) -> pathlib.Path:
    resolved_root = dest_root.resolve()
    target = (resolved_root / member_name).resolve()
    try:
        target.relative_to(resolved_root)
    except ValueError as exc:
        raise ValueError(f"Unsafe archive entry path traversal detected: {member_name!r}") from exc
    return target


def _sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _tar_write_mode(compression: str) -> str:
    comp = compression.strip().lower()
    mapping = {
        "": "w",
        "none": "w",
        "gz": "w:gz",
        "gzip": "w:gz",
        "bz2": "w:bz2",
        "xz": "w:xz",
    }
    if comp not in mapping:
        raise ValueError(f"Unsupported TAR compression '{compression}'. Expected none, gz, bz2, or xz.")
    return mapping[comp]


class Archive:
    """Atomic ZIP/TAR archive operations with path-traversal protection."""

    @staticmethod
    @atomicMg.atomic(
        "Archive",
        inputList=[
            atomicMg.param(
                "source_paths",
                types="List",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param("output_zip", types="Str", formType=_ZIP_FILE_FORM),
            atomicMg.param(
                "exclude_patterns",
                types="List",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
            atomicMg.param(
                "compress_level",
                types="Int",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def compress_zip(
        source_paths: list[str],
        output_zip: str,
        exclude_patterns: list[str] | None = None,
        compress_level: int = 6,
    ) -> dict[str, Any]:
        """Compress one or more files/directories into a ZIP archive."""
        patterns = [str(p) for p in (exclude_patterns or [])]
        out_path = pathlib.Path(output_zip).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)

        added_files = 0
        with zipfile.ZipFile(
            out_path,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=max(0, min(9, int(compress_level))),
        ) as zf:
            for src_str in source_paths:
                src = pathlib.Path(src_str).expanduser().resolve()
                if not src.exists():
                    raise FileNotFoundError(f"Source path not found: {src}")
                if src.is_file():
                    if not _is_excluded(src.name, patterns):
                        zf.write(src, arcname=src.name)
                        added_files += 1
                else:
                    for item in sorted(src.rglob("*")):
                        if item.is_dir():
                            continue
                        rel = item.relative_to(src.parent).as_posix()
                        if _is_excluded(rel, patterns):
                            continue
                        zf.write(item, arcname=rel)
                        added_files += 1

        return {
            "output_zip": str(out_path),
            "file_count": added_files,
            "size_bytes": out_path.stat().st_size,
        }

    @staticmethod
    @atomicMg.atomic(
        "Archive",
        inputList=[
            atomicMg.param("zip_path", types="Str", formType=_ZIP_FILE_FORM),
            atomicMg.param("extract_dir", types="Str", formType=_FOLDER_FORM),
            atomicMg.param(
                "password",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def extract_zip(
        zip_path: str,
        extract_dir: str,
        password: str = "",
    ) -> dict[str, Any]:
        """Safely extract a ZIP archive with Zip Slip path-traversal protection."""
        src = pathlib.Path(zip_path).expanduser().resolve()
        dest = pathlib.Path(extract_dir).expanduser().resolve()
        dest.mkdir(parents=True, exist_ok=True)
        pwd_bytes = password.encode("utf-8") if password else None

        extracted: list[str] = []
        with zipfile.ZipFile(src, "r") as zf:
            for info in zf.infolist():
                target = _ensure_safe_destination(dest, info.filename)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, pwd=pwd_bytes) as member_fp:
                    target.write_bytes(member_fp.read())
                extracted.append(str(target))

        return {
            "extract_dir": str(dest),
            "extracted_count": len(extracted),
            "files": extracted,
        }

    @staticmethod
    @atomicMg.atomic(
        "Archive",
        inputList=[
            atomicMg.param(
                "source_paths",
                types="List",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param("output_tar", types="Str", formType=_TAR_FILE_FORM),
            atomicMg.param(
                "compression",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_TAR_COMPRESSION_OPTIONS,
                required=False,
            ),
            atomicMg.param(
                "exclude_patterns",
                types="List",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def compress_tar(
        source_paths: list[str],
        output_tar: str,
        compression: str = "gz",
        exclude_patterns: list[str] | None = None,
    ) -> dict[str, Any]:
        """Create a TAR archive (.tar, .tar.gz, .tar.bz2, .tar.xz)."""
        mode = _tar_write_mode(compression)
        patterns = [str(p) for p in (exclude_patterns or [])]
        out_path = pathlib.Path(output_tar).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)

        added_files = 0
        with tarfile.open(out_path, mode=mode) as tf:
            for src_str in source_paths:
                src = pathlib.Path(src_str).expanduser().resolve()
                if not src.exists():
                    raise FileNotFoundError(f"Source path not found: {src}")
                if src.is_file():
                    if not _is_excluded(src.name, patterns):
                        tf.add(src, arcname=src.name)
                        added_files += 1
                else:
                    for item in sorted(src.rglob("*")):
                        if item.is_dir():
                            continue
                        rel = item.relative_to(src.parent).as_posix()
                        if _is_excluded(rel, patterns):
                            continue
                        tf.add(item, arcname=rel)
                        added_files += 1

        return {
            "output_tar": str(out_path),
            "compression": compression,
            "file_count": added_files,
            "size_bytes": out_path.stat().st_size,
        }

    @staticmethod
    @atomicMg.atomic(
        "Archive",
        inputList=[
            atomicMg.param("tar_path", types="Str", formType=_TAR_FILE_FORM),
            atomicMg.param("extract_dir", types="Str", formType=_FOLDER_FORM),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def extract_tar(tar_path: str, extract_dir: str) -> dict[str, Any]:
        """Safely extract a TAR archive with path-traversal and symlink guards."""
        src = pathlib.Path(tar_path).expanduser().resolve()
        dest = pathlib.Path(extract_dir).expanduser().resolve()
        dest.mkdir(parents=True, exist_ok=True)

        extracted: list[str] = []
        with tarfile.open(src, "r:*") as tf:
            for member in tf.getmembers():
                if member.issym() or member.islnk():
                    raise ValueError(f"Refusing to extract symlink/hardlink entry: {member.name!r}")
                target = _ensure_safe_destination(dest, member.name)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if member.isfile():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    file_obj = tf.extractfile(member)
                    if file_obj is not None:
                        target.write_bytes(file_obj.read())
                        extracted.append(str(target))

        return {
            "extract_dir": str(dest),
            "extracted_count": len(extracted),
            "files": extracted,
        }

    @staticmethod
    @atomicMg.atomic(
        "Archive",
        inputList=[atomicMg.param("archive_path", types="Str", formType=_ARCHIVE_FILE_FORM)],
        outputList=[
            atomicMg.param("entries", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def list_archive(archive_path: str) -> list[dict[str, Any]]:
        """List entries inside a ZIP or TAR archive."""
        src = pathlib.Path(archive_path).expanduser().resolve()
        if zipfile.is_zipfile(src):
            with zipfile.ZipFile(src, "r") as zf:
                return [
                    {
                        "name": info.filename,
                        "size": info.file_size,
                        "compressed_size": info.compress_size,
                        "is_dir": info.is_dir(),
                    }
                    for info in zf.infolist()
                ]
        if tarfile.is_tarfile(src):
            with tarfile.open(src, "r:*") as tf:
                return [
                    {
                        "name": m.name,
                        "size": m.size,
                        "compressed_size": m.size,
                        "is_dir": m.isdir(),
                    }
                    for m in tf.getmembers()
                ]
        raise ValueError(f"Unsupported or corrupted archive format: {src}")

    @staticmethod
    @atomicMg.atomic(
        "Archive",
        inputList=[atomicMg.param("archive_path", types="Str", formType=_ARCHIVE_FILE_FORM)],
        outputList=[
            atomicMg.param("report", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def verify_archive_integrity(archive_path: str) -> dict[str, Any]:
        """Verify ZIP/TAR archive readability/CRC and return SHA-256 digest."""
        src = pathlib.Path(archive_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Archive not found: {src}")

        digest = _sha256_file(src)
        if zipfile.is_zipfile(src):
            with zipfile.ZipFile(src, "r") as zf:
                bad_file = zf.testzip()
                return {
                    "archive_path": str(src),
                    "format": "zip",
                    "valid": bad_file is None,
                    "bad_entry": bad_file,
                    "entry_count": len(zf.namelist()),
                    "sha256": digest,
                }
        if tarfile.is_tarfile(src):
            with tarfile.open(src, "r:*") as tf:
                members = tf.getmembers()
                return {
                    "archive_path": str(src),
                    "format": "tar",
                    "valid": True,
                    "bad_entry": None,
                    "entry_count": len(members),
                    "sha256": digest,
                }
        return {
            "archive_path": str(src),
            "format": "unknown",
            "valid": False,
            "bad_entry": str(src.name),
            "entry_count": 0,
            "sha256": digest,
        }
