import sqlite3
from importlib import import_module

from astronverse.database import DatabaseType
from astronverse.database.core import IDatabaseCore

# try:
#     import ibm_db_dbi
# except Exception as e:
#     logger.error(f"加载ibm_db_dll出错：{str(e)}")


def _load_driver(module: str, package: str, database: str):
    try:
        return import_module(module)
    except ImportError as exc:
        raise RuntimeError(
            f"{database} 驱动 {module} 未安装或无法加载。"
            f"请在执行流程的客户端 Python 环境中安装或修复驱动：python -m pip install {package}。"
            "若已安装，请检查驱动所需的本机数据库客户端/ODBC 库及 Python 位数是否匹配。"
        ) from exc


class DatabaseCore(IDatabaseCore):
    @staticmethod
    def connect(db_info_dict: dict, db_type: DatabaseType = DatabaseType.MySQL):
        timeout = int(db_info_dict.get("timeout", 30) or 30)
        if db_type == DatabaseType.MySQL:
            import pymysql

            port = int(db_info_dict.get("port", db_info_dict.get("PORT", 3306)) or 3306)
            db_conn = pymysql.connect(
                host=db_info_dict["host"],
                port=port,
                user=db_info_dict["user"],
                password=db_info_dict["password"],
                database=db_info_dict["database"],
                charset=db_info_dict.get("charset", "utf8").replace("-", ""),
                connect_timeout=timeout,
            )
        elif db_type == DatabaseType.SQLServer:
            pyodbc = _load_driver("pyodbc", "pyodbc", "SQL Server")

            server = "{},{}".format(db_info_dict.get("host", ""), int(db_info_dict.get("port", 1433)))
            # 连接字符串
            conn_str = (
                r"DRIVER={SQL Server};"
                rf"SERVER={server};"
                rf"DATABASE={db_info_dict.get('database', '')};"
                rf"UID={db_info_dict.get('user', '')};"
                rf"PWD={db_info_dict.get('password', '')};"
            )
            # 连接数据库
            db_conn = pyodbc.connect(conn_str, timeout=timeout)
        elif db_type == DatabaseType.Oracle:
            cx_Oracle = _load_driver("cx_Oracle", "cx_Oracle", "Oracle")

            if db_info_dict.get("service_type", "") == "service":
                service = db_info_dict.get("service", "")
            else:
                service = db_info_dict.get("sid", "")
            db_conn = cx_Oracle.connect(
                user=db_info_dict.get("user", ""),
                password=db_info_dict.get("password", ""),
                dsn=f"{db_info_dict.get('host', '')}:{int(db_info_dict.get('port', 1521))}/{service}",
            )
        elif db_type == DatabaseType.PostgreSQL:
            psycopg2 = _load_driver("psycopg2", "psycopg2-binary", "PostgreSQL")

            db_conn = psycopg2.connect(
                database=db_info_dict.get("database", ""),
                user=db_info_dict.get("user", ""),
                password=db_info_dict.get("password", ""),
                host=db_info_dict.get("host", ""),
                port=int(db_info_dict.get("port", 5432)),
                connect_timeout=timeout,
            )
        elif db_type == DatabaseType.SQLite:
            from pathlib import Path

            sqlite_path = str(db_info_dict.get("sqlite_path", "") or ":memory:")
            if db_info_dict.get("read_only") is True and sqlite_path != ":memory:":
                db_conn = sqlite3.connect(Path(sqlite_path).resolve().as_uri() + "?mode=ro", uri=True, timeout=timeout)
            else:
                if sqlite_path != ":memory:":
                    Path(sqlite_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
                db_conn = sqlite3.connect(sqlite_path, timeout=timeout)
        elif db_type == DatabaseType.Access:
            pyodbc = _load_driver("pyodbc", "pyodbc", "Access")

            conn_str = (
                r"DRIVER={Driver do Microsoft Access (*.mdb)};"
                rf"DBQ={db_info_dict.get('access_path', '')};"
                rf"PWD={db_info_dict.get('password', '')};"
            )
            db_conn = pyodbc.connect(conn_str)
        elif db_type == DatabaseType.DM:
            dmPython = _load_driver("dmPython", "dmPython", "Dameng (达梦)")
            db_conn = dmPython.connect(
                user=db_info_dict.get("user", ""),
                password=db_info_dict.get("password", ""),
                server=db_info_dict.get("host", "127.0.0.1"),
                port=int(db_info_dict.get("port", 5236)),
                autoCommit=bool(db_info_dict.get("auto_commit", False)),
            )
        elif db_type == DatabaseType.DB2:
            raise NotImplementedError("DB2 connections are not implemented")
            # db_conn = ibm_db_dbi.connect(
            #     f"PORT={int(db_info_dict.get('port', 50000))};PROTOCOL=TCPIP;",
            #     database=db_info_dict.get("database", ""),
            #     user=db_info_dict.get("user", ""),
            #     password=db_info_dict.get("password", ""),
            #     host=db_info_dict.get("host", ""),
            # )
        else:
            raise Exception("找不到该数据库类型!")

        return db_conn

    @staticmethod
    def disconnect(db_conn: object):
        db_conn.close()

    @staticmethod
    def execute(db_conn: object, sql_str: str, params=None) -> bool:
        cursor = db_conn.cursor()
        try:
            if params is not None:
                cursor.execute(sql_str, params)
            else:
                cursor.execute(sql_str)
            db_conn.commit()
        except Exception:
            try:
                db_conn.rollback()
            except Exception:
                pass
            return False
        finally:
            cursor.close()
        return True

    @staticmethod
    def query(db_conn: object, sql_str: str, params=None) -> str:
        import base64
        import datetime
        import json
        from decimal import Decimal

        cursor = db_conn.cursor()
        res_list = []

        try:
            if params is not None:
                cursor.execute(sql_str, params)
            else:
                cursor.execute(sql_str)
            key_info = cursor.description
            if not key_info:
                return json.dumps([], ensure_ascii=False)
            key_tup = [key[0] for key in key_info]

            result_arr = cursor.fetchall()

            for results in result_arr:
                new_result = []
                for result in results:
                    if isinstance(result, datetime.datetime):
                        new_result.append(result.strftime("%Y-%m-%d %H:%M:%S"))
                    elif isinstance(result, datetime.date):
                        new_result.append(result.strftime("%Y-%m-%d"))
                    elif isinstance(result, datetime.time):
                        new_result.append(result.strftime("%H:%M:%S"))
                    elif isinstance(result, Decimal):
                        new_result.append(str(result))
                    elif isinstance(result, (bytes, bytearray, memoryview)):
                        new_result.append(base64.b64encode(bytes(result)).decode("ascii"))
                    else:
                        new_result.append(result)
                row_data = dict(zip(key_tup, new_result))
                res_list.append(row_data)
            return json.dumps(res_list, ensure_ascii=False, default=str)
        finally:
            cursor.close()
