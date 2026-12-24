"""Cross-platform Unix/macOS database connector supporting SQLite, MySQL, PostgreSQL, Oracle, and Dameng (DM)."""

from __future__ import annotations

import datetime
import json
import sqlite3
from decimal import Decimal
from importlib import import_module
from pathlib import Path

from astronverse.database import DatabaseType
from astronverse.database.core import IDatabaseCore


def _load_driver(module: str, package: str, database: str):
    try:
        return import_module(module)
    except ImportError as exc:
        raise RuntimeError(
            f"{database} 驱动 {module} 未安装或无法加载。请运行 `python -m pip install {package}` 后重试。"
        ) from exc


class DatabaseCore(IDatabaseCore):
    @staticmethod
    def connect(db_info_dict: dict, db_type: DatabaseType = DatabaseType.MySQL):
        if db_type == DatabaseType.SQLite:
            sqlite_path = db_info_dict.get("sqlite_path", ":memory:")
            if db_info_dict.get("read_only") is True and sqlite_path != ":memory:":
                return sqlite3.connect(Path(sqlite_path).resolve().as_uri() + "?mode=ro", uri=True)
            return sqlite3.connect(str(sqlite_path))
        if db_type == DatabaseType.MySQL:
            pymysql = _load_driver("pymysql", "PyMySQL", "MySQL")
            return pymysql.connect(
                host=db_info_dict["host"],
                port=int(db_info_dict.get("port", db_info_dict.get("PORT", 3306))),
                user=db_info_dict["user"],
                password=db_info_dict["password"],
                database=db_info_dict["database"],
                charset=db_info_dict.get("charset", "utf8").replace("-", ""),
            )
        if db_type == DatabaseType.PostgreSQL:
            psycopg2 = _load_driver("psycopg2", "psycopg2-binary", "PostgreSQL")
            return psycopg2.connect(
                database=db_info_dict.get("database", ""),
                user=db_info_dict.get("user", ""),
                password=db_info_dict.get("password", ""),
                host=db_info_dict.get("host", "127.0.0.1"),
                port=int(db_info_dict.get("port", 5432)),
            )
        if db_type == DatabaseType.DM:
            dmPython = _load_driver("dmPython", "dmPython", "Dameng (达梦)")
            return dmPython.connect(
                user=db_info_dict.get("user", ""),
                password=db_info_dict.get("password", ""),
                server=db_info_dict.get("host", "127.0.0.1"),
                port=int(db_info_dict.get("port", 5236)),
                autoCommit=bool(db_info_dict.get("auto_commit", False)),
            )
        if db_type == DatabaseType.Oracle:
            cx_Oracle = _load_driver("cx_Oracle", "cx_Oracle", "Oracle")
            service = (
                db_info_dict.get("service", "")
                if db_info_dict.get("service_type", "") == "service"
                else db_info_dict.get("sid", "")
            )
            return cx_Oracle.connect(
                user=db_info_dict.get("user", ""),
                password=db_info_dict.get("password", ""),
                dsn=f"{db_info_dict.get('host', '')}:{int(db_info_dict.get('port', 1521))}/{service}",
            )
        raise NotImplementedError(f"Database type {db_type} is not supported on Unix.")

    @staticmethod
    def disconnect(db_conn: object):
        db_conn.close()

    @staticmethod
    def execute(db_conn: object, sql_str: str) -> bool:
        cursor = db_conn.cursor()
        try:
            cursor.execute(sql_str)
            db_conn.commit()
            return True
        except Exception:
            db_conn.rollback()
            return False
        finally:
            cursor.close()

    @staticmethod
    def query(db_conn: object, sql_str: str) -> str:
        cursor = db_conn.cursor()
        try:
            cursor.execute(sql_str)
            key_tup = [col[0] for col in (cursor.description or [])]
            rows = []
            for row in cursor.fetchall():
                converted = []
                for val in row:
                    if isinstance(val, datetime.datetime):
                        converted.append(val.strftime("%Y-%m-%d %H:%M:%S"))
                    elif isinstance(val, datetime.date):
                        converted.append(val.strftime("%Y-%m-%d"))
                    elif isinstance(val, Decimal):
                        converted.append(str(val))
                    else:
                        converted.append(val)
                rows.append(dict(zip(key_tup, converted)))
            return json.dumps(rows, ensure_ascii=False)
        finally:
            cursor.close()
