"""FTP, FTPS, and SFTP file transfer & directory synchronization atomics."""

from __future__ import annotations

import ftplib
import posixpath
from contextlib import contextmanager
from enum import StrEnum
from pathlib import Path
from typing import Any

from astronverse.actionlib import (
    AtomicFormType,
    AtomicFormTypeMeta,
    AtomicLevel,
    AtomicOption,
    DynamicsItem,
)
from astronverse.actionlib.atomic import atomicMg

_FTP_PROTOCOL_OPTIONS = [
    AtomicOption(label="FTP", value="ftp"),
    AtomicOption(label="FTPS (TLS)", value="ftps"),
    AtomicOption(label="SFTP (SSH)", value="sftp"),
]
_KEY_FILE_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"filters": [".pem", ".key", ".ppk"], "file_type": "file"},
)
_LOCAL_FILE_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"file_type": "file"},
)
_LOCAL_FOLDER_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"file_type": "folder"},
)
_SFTP_KEY_DYNAMICS = [
    DynamicsItem(
        key="$this.private_key_path.show",
        expression="return $this.protocol.value == 'sftp'",
    )
]


class FtpProtocol(StrEnum):
    FTP = "ftp"
    FTPS = "ftps"
    SFTP = "sftp"


@contextmanager
def _open_ftp_session(
    host: str,
    port: int,
    username: str,
    password: str,
    protocol: str = "ftp",
    private_key_path: str = "",
    timeout: int = 20,
):
    proto = FtpProtocol(protocol.strip().lower())
    if proto in {FtpProtocol.FTP, FtpProtocol.FTPS}:
        ftp_cls = ftplib.FTP_TLS if proto == FtpProtocol.FTPS else ftplib.FTP
        client = ftp_cls()
        client.connect(host=host, port=int(port), timeout=timeout)
        client.login(user=username, passwd=password)
        if proto == FtpProtocol.FTPS and isinstance(client, ftplib.FTP_TLS):
            client.prot_p()
        try:
            yield proto, client
        finally:
            try:
                client.quit()
            except Exception:
                client.close()
    else:
        try:
            import paramiko
        except ImportError as exc:
            raise RuntimeError("SFTP requires the optional 'paramiko' package (`pip install paramiko`).") from exc
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        connect_kwargs: dict[str, Any] = {
            "hostname": host,
            "port": int(port),
            "username": username,
            "timeout": timeout,
        }
        if private_key_path:
            connect_kwargs["key_filename"] = private_key_path
        else:
            connect_kwargs["password"] = password
        ssh.connect(**connect_kwargs)
        sftp = ssh.open_sftp()
        try:
            yield proto, sftp
        finally:
            sftp.close()
            ssh.close()


class FtpTransfer:
    """FTP, FTPS, and SFTP file transfer and directory sync atomics."""

    @staticmethod
    @atomicMg.atomic(
        "FtpTransfer",
        inputList=[
            atomicMg.param(
                "host", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "username", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "password",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value),
                required=False,
            ),
            atomicMg.param(
                "remote_dir",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                required=False,
            ),
            atomicMg.param(
                "protocol",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_FTP_PROTOCOL_OPTIONS,
                required=False,
            ),
            atomicMg.param(
                "port",
                types="Int",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
            atomicMg.param(
                "private_key_path",
                types="Str",
                formType=_KEY_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
                dynamics=_SFTP_KEY_DYNAMICS,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("files", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def list_files(
        host: str,
        username: str,
        password: str = "",
        remote_dir: str = ".",
        port: int = 21,
        protocol: str = "ftp",
        private_key_path: str = "",
    ) -> list[str]:
        """List file names in a remote FTP/FTPS/SFTP directory."""
        with _open_ftp_session(host, port, username, password, protocol, private_key_path) as (proto, conn):
            if proto == FtpProtocol.SFTP:
                return sorted(conn.listdir(remote_dir))
            return sorted(conn.nlst(remote_dir))

    @staticmethod
    @atomicMg.atomic(
        "FtpTransfer",
        inputList=[
            atomicMg.param(
                "host", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "username", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param("local_path", types="Str", formType=_LOCAL_FILE_FORM),
            atomicMg.param(
                "remote_path", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "password",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value),
                required=False,
            ),
            atomicMg.param(
                "protocol",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_FTP_PROTOCOL_OPTIONS,
                required=False,
            ),
            atomicMg.param(
                "port",
                types="Int",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
            atomicMg.param(
                "private_key_path",
                types="Str",
                formType=_KEY_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
                dynamics=_SFTP_KEY_DYNAMICS,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("uploaded", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def upload_file(
        host: str,
        username: str,
        local_path: str,
        remote_path: str,
        password: str = "",
        port: int = 21,
        protocol: str = "ftp",
        private_key_path: str = "",
    ) -> dict[str, Any]:
        """Upload a local file to a remote FTP/FTPS/SFTP server."""
        src = Path(local_path).resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Local file not found: {src}")
        with _open_ftp_session(host, port, username, password, protocol, private_key_path) as (proto, conn):
            if proto == FtpProtocol.SFTP:
                conn.put(str(src), remote_path)
            else:
                with src.open("rb") as fh:
                    conn.storbinary(f"STOR {remote_path}", fh)
        return {"ok": True, "local_path": str(src), "remote_path": remote_path, "size": src.stat().st_size}

    @staticmethod
    @atomicMg.atomic(
        "FtpTransfer",
        inputList=[
            atomicMg.param(
                "host", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "username", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "remote_path", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param("local_path", types="Str", formType=_LOCAL_FILE_FORM),
            atomicMg.param(
                "password",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value),
                required=False,
            ),
            atomicMg.param(
                "protocol",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_FTP_PROTOCOL_OPTIONS,
                required=False,
            ),
            atomicMg.param(
                "port",
                types="Int",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
            atomicMg.param(
                "private_key_path",
                types="Str",
                formType=_KEY_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
                dynamics=_SFTP_KEY_DYNAMICS,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("downloaded", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def download_file(
        host: str,
        username: str,
        remote_path: str,
        local_path: str,
        password: str = "",
        port: int = 21,
        protocol: str = "ftp",
        private_key_path: str = "",
    ) -> dict[str, Any]:
        """Download a remote FTP/FTPS/SFTP file to ``local_path``."""
        dst = Path(local_path).resolve()
        dst.parent.mkdir(parents=True, exist_ok=True)
        with _open_ftp_session(host, port, username, password, protocol, private_key_path) as (proto, conn):
            if proto == FtpProtocol.SFTP:
                conn.get(remote_path, str(dst))
            else:
                with dst.open("wb") as fh:
                    conn.retrbinary(f"RETR {remote_path}", fh.write)
        return {"ok": True, "remote_path": remote_path, "local_path": str(dst), "size": dst.stat().st_size}

    @staticmethod
    @atomicMg.atomic(
        "FtpTransfer",
        inputList=[
            atomicMg.param(
                "host", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "username", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "remote_path", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "password",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value),
                required=False,
            ),
            atomicMg.param(
                "protocol",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_FTP_PROTOCOL_OPTIONS,
                required=False,
            ),
            atomicMg.param(
                "port",
                types="Int",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
            atomicMg.param(
                "private_key_path",
                types="Str",
                formType=_KEY_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
                dynamics=_SFTP_KEY_DYNAMICS,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("deleted", types="Bool", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def delete_file(
        host: str,
        username: str,
        remote_path: str,
        password: str = "",
        port: int = 21,
        protocol: str = "ftp",
        private_key_path: str = "",
    ) -> bool:
        """Delete a remote file on an FTP/FTPS/SFTP server."""
        with _open_ftp_session(host, port, username, password, protocol, private_key_path) as (proto, conn):
            if proto == FtpProtocol.SFTP:
                conn.remove(remote_path)
            else:
                conn.delete(remote_path)
        return True

    @staticmethod
    @atomicMg.atomic(
        "FtpTransfer",
        inputList=[
            atomicMg.param(
                "host", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "username", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "remote_dir", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "password",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value),
                required=False,
            ),
            atomicMg.param(
                "protocol",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_FTP_PROTOCOL_OPTIONS,
                required=False,
            ),
            atomicMg.param(
                "port",
                types="Int",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
            atomicMg.param(
                "private_key_path",
                types="Str",
                formType=_KEY_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
                dynamics=_SFTP_KEY_DYNAMICS,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("created", types="Bool", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def make_dir(
        host: str,
        username: str,
        remote_dir: str,
        password: str = "",
        port: int = 21,
        protocol: str = "ftp",
        private_key_path: str = "",
    ) -> bool:
        """Create a directory on a remote FTP/FTPS/SFTP server."""
        with _open_ftp_session(host, port, username, password, protocol, private_key_path) as (proto, conn):
            if proto == FtpProtocol.SFTP:
                conn.mkdir(remote_dir)
            else:
                conn.mkd(remote_dir)
        return True

    @staticmethod
    @atomicMg.atomic(
        "FtpTransfer",
        inputList=[
            atomicMg.param(
                "host", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "username", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param("local_dir", types="Str", formType=_LOCAL_FOLDER_FORM),
            atomicMg.param(
                "remote_dir", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "password",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value),
                required=False,
            ),
            atomicMg.param(
                "protocol",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_FTP_PROTOCOL_OPTIONS,
                required=False,
            ),
            atomicMg.param(
                "port",
                types="Int",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
            atomicMg.param(
                "private_key_path",
                types="Str",
                formType=_KEY_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
                dynamics=_SFTP_KEY_DYNAMICS,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("sync_result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def sync_directory(
        host: str,
        username: str,
        local_dir: str,
        remote_dir: str,
        password: str = "",
        port: int = 21,
        protocol: str = "ftp",
        private_key_path: str = "",
    ) -> dict[str, Any]:
        """Upload all files in ``local_dir`` to ``remote_dir`` in one session."""
        src_root = Path(local_dir).resolve()
        if not src_root.is_dir():
            raise FileNotFoundError(f"Local directory not found: {src_root}")
        uploaded: list[str] = []
        with _open_ftp_session(host, port, username, password, protocol, private_key_path) as (proto, conn):
            for file_path in sorted(p for p in src_root.iterdir() if p.is_file()):
                target_remote = posixpath.join(remote_dir.rstrip("/"), file_path.name)
                if proto == FtpProtocol.SFTP:
                    conn.put(str(file_path), target_remote)
                else:
                    with file_path.open("rb") as fh:
                        conn.storbinary(f"STOR {target_remote}", fh)
                uploaded.append(target_remote)
        return {"ok": True, "count": len(uploaded), "uploaded_files": uploaded}
