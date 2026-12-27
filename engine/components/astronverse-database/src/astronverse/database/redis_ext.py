"""Redis 指令集（基于 redis-py，覆盖连接、String、List、Hash、Set 与过期时间共 19 条指令）。

包含 19 条原子指令：
1.  Redis.connect       — 建立Redis连接
2.  Redis.close         — 关闭redis连接
3.  Redis.set_string    — 设置字符串的键值
4.  Redis.get_string    — 获取字符串指定键的值
5.  Redis.list_rpush    — 将值插入到列表尾部
6.  Redis.list_lpush    — 将值插入到列表头部
7.  Redis.list_rpop     — 移除列表的最后一个元素
8.  Redis.list_lpop     — 移除列表的第一个元素
9.  Redis.list_range    — 获取列表指定范围内的元素
10. Redis.list_len      — 获取列表长度
11. Redis.list_index    — 获取列表的值
12. Redis.hash_keys     — 获取哈希表所有的字段
13. Redis.hash_get_all  — 获取哈希表所有的字段和值
14. Redis.hash_get      — 获取哈希表字段的值
15. Redis.hash_set      — 设置哈希表的键值
16. Redis.expire        — 设置键值过期时间
17. Redis.set_members   — 获取集合成员
18. Redis.set_add       — 添加集合成员
19. Redis.set_remove    — 移除集合成员
"""

from __future__ import annotations

import importlib
import json
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg


def _load_redis_module():
    """延迟加载 redis-py 模块。"""
    try:
        return importlib.import_module("redis")
    except ImportError as exc:
        raise ImportError("未安装 Redis Python 驱动，请安装 `redis`（pip install redis）") from exc


def _decode_value(val: Any) -> Any:
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    if isinstance(val, list):
        return [_decode_value(v) for v in val]
    if isinstance(val, tuple):
        return [_decode_value(v) for v in val]
    if isinstance(val, set):
        return [_decode_value(v) for v in val]
    if isinstance(val, dict):
        return {_decode_value(k): _decode_value(v) for k, v in val.items()}
    return val


def _normalize_values(values: Any) -> list[Any]:
    """将单个值、列表或 JSON 数组字符串统一为待写入值列表。"""
    if values is None:
        raise ValueError("值参数不能为空")
    if isinstance(values, (list, tuple, set)):
        out = list(values)
    elif isinstance(values, str):
        s = values.strip()
        if s.startswith("[") and s.endswith("]"):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, list):
                    out = parsed
                else:
                    out = [values]
            except Exception:
                out = [values]
        else:
            out = [values]
    else:
        out = [values]
    if not out:
        raise ValueError("待写入值列表不能为空")
    return out


class RedisConnectionHandle:
    """Redis 客户端连接轻量封装。"""

    def __init__(
        self,
        client: Any,
        host: str,
        port: int,
        db: int,
        ssl: bool = False,
    ):
        self.client = client
        self.host = host
        self.port = port
        self.db = db
        self.ssl = ssl
        self.closed = False

    def get_client(self) -> Any:
        if self.closed:
            raise RuntimeError("Redis 连接已关闭，请重新调用「建立Redis连接」")
        return self.client

    def close(self) -> None:
        if self.closed:
            return
        if hasattr(self.client, "close"):
            self.client.close()
        self.closed = True


def _unwrap_client(redis_conn: Any) -> Any:
    if redis_conn is None:
        raise ValueError("redis_conn 不能为空，请先调用「建立Redis连接」")
    if isinstance(redis_conn, RedisConnectionHandle):
        return redis_conn.get_client()
    if hasattr(redis_conn, "get") and hasattr(redis_conn, "set"):
        return redis_conn
    raise TypeError("redis_conn 必须是「建立Redis连接」返回的 Redis 连接对象")


def _require_key(key: str) -> str:
    clean = str(key or "").strip()
    if not clean:
        raise ValueError("key 不能为空")
    return clean


class Redis:
    """Redis 指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("host", types="Str"),
            atomicMg.param("port", types="Int", required=False),
            atomicMg.param("db", types="Int", required=False),
            atomicMg.param(
                "password",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value),
                required=False,
            ),
            atomicMg.param("username", types="Str", required=False),
            atomicMg.param("ssl", types="Bool", required=False),
            atomicMg.param("socket_timeout", types="Int", required=False),
            atomicMg.param("decode_responses", types="Bool", required=False),
            atomicMg.param("test_connection", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("redis_conn", types="Any")],
    )
    def connect(
        host: str = "127.0.0.1",
        port: int = 6379,
        db: int = 0,
        password: str = "",
        username: str = "",
        ssl: bool = False,
        socket_timeout: int = 10,
        decode_responses: bool = True,
        test_connection: bool = True,
    ) -> RedisConnectionHandle:
        """建立 Redis 连接并返回连接对象。"""
        host_clean = str(host or "").strip()
        if not host_clean:
            raise ValueError("host 不能为空")
        port_int = int(port or 6379)
        db_int = int(db or 0)

        redis_mod = _load_redis_module()
        kwargs: dict[str, Any] = {
            "host": host_clean,
            "port": port_int,
            "db": db_int,
            "socket_timeout": int(socket_timeout or 10),
            "socket_connect_timeout": int(socket_timeout or 10),
            "decode_responses": bool(decode_responses),
            "ssl": bool(ssl),
        }
        if password:
            kwargs["password"] = str(password)
        if username:
            kwargs["username"] = str(username).strip()

        client = redis_mod.Redis(**kwargs)
        if test_connection and hasattr(client, "ping"):
            client.ping()

        return RedisConnectionHandle(
            client=client,
            host=host_clean,
            port=port_int,
            db=db_int,
            ssl=bool(ssl),
        )

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
        ],
        outputList=[atomicMg.param("close_result", types="Dict")],
    )
    def close(redis_conn: Any) -> dict[str, Any]:
        """关闭 Redis 连接并释放资源。"""
        if redis_conn is None:
            return {"closed": True}
        if isinstance(redis_conn, RedisConnectionHandle):
            redis_conn.close()
        elif hasattr(redis_conn, "close"):
            redis_conn.close()
        return {"closed": True}

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
            atomicMg.param("redis_key", types="Str"),
            atomicMg.param("value", types="Any"),
            atomicMg.param("ex", types="Int", required=False),
            atomicMg.param("nx", types="Bool", required=False),
            atomicMg.param("xx", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("set_result", types="Bool")],
    )
    def set_string(
        redis_conn: Any,
        redis_key: str,
        value: Any,
        ex: int = 0,
        nx: bool = False,
        xx: bool = False,
    ) -> bool:
        """设置字符串的键值（支持可选过期秒数 ex、nx、xx）。"""
        client = _unwrap_client(redis_conn)
        k = _require_key(redis_key)
        kwargs: dict[str, Any] = {}
        if ex and int(ex) > 0:
            kwargs["ex"] = int(ex)
        if nx:
            kwargs["nx"] = True
        if xx:
            kwargs["xx"] = True
        return bool(client.set(k, value, **kwargs))

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
            atomicMg.param("redis_key", types="Str"),
        ],
        outputList=[atomicMg.param("value", types="Any")],
    )
    def get_string(redis_conn: Any, redis_key: str) -> Any:
        """获取字符串指定键的值。"""
        client = _unwrap_client(redis_conn)
        k = _require_key(redis_key)
        return _decode_value(client.get(k))

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
            atomicMg.param("redis_key", types="Str"),
            atomicMg.param("values", types="Any"),
        ],
        outputList=[atomicMg.param("list_length", types="Int")],
    )
    def list_rpush(redis_conn: Any, redis_key: str, values: Any) -> int:
        """将一个或多个值插入到列表尾部（RPUSH），返回插入后的列表长度。"""
        client = _unwrap_client(redis_conn)
        k = _require_key(redis_key)
        items = _normalize_values(values)
        return int(client.rpush(k, *items))

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
            atomicMg.param("redis_key", types="Str"),
            atomicMg.param("values", types="Any"),
        ],
        outputList=[atomicMg.param("list_length", types="Int")],
    )
    def list_lpush(redis_conn: Any, redis_key: str, values: Any) -> int:
        """将一个或多个值插入到列表头部（LPUSH），返回插入后的列表长度。"""
        client = _unwrap_client(redis_conn)
        k = _require_key(redis_key)
        items = _normalize_values(values)
        return int(client.lpush(k, *items))

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
            atomicMg.param("redis_key", types="Str"),
        ],
        outputList=[atomicMg.param("removed_value", types="Any")],
    )
    def list_rpop(redis_conn: Any, redis_key: str) -> Any:
        """移除并返回列表的最后一个元素（RPOP）。"""
        client = _unwrap_client(redis_conn)
        k = _require_key(redis_key)
        return _decode_value(client.rpop(k))

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
            atomicMg.param("redis_key", types="Str"),
        ],
        outputList=[atomicMg.param("removed_value", types="Any")],
    )
    def list_lpop(redis_conn: Any, redis_key: str) -> Any:
        """移除并返回列表的第一个元素（LPOP）。"""
        client = _unwrap_client(redis_conn)
        k = _require_key(redis_key)
        return _decode_value(client.lpop(k))

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
            atomicMg.param("redis_key", types="Str"),
            atomicMg.param("start", types="Int", required=False),
            atomicMg.param("end", types="Int", required=False),
        ],
        outputList=[atomicMg.param("items", types="List")],
    )
    def list_range(
        redis_conn: Any,
        redis_key: str,
        start: int = 0,
        end: int = -1,
    ) -> list[Any]:
        """获取列表指定范围内的元素（LRANGE，默认 0 到 -1 返回全部）。"""
        client = _unwrap_client(redis_conn)
        k = _require_key(redis_key)
        return _decode_value(client.lrange(k, int(start), int(end)))

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
            atomicMg.param("redis_key", types="Str"),
        ],
        outputList=[atomicMg.param("list_length", types="Int")],
    )
    def list_len(redis_conn: Any, redis_key: str) -> int:
        """获取列表长度（LLEN）。"""
        client = _unwrap_client(redis_conn)
        k = _require_key(redis_key)
        return int(client.llen(k))

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
            atomicMg.param("redis_key", types="Str"),
            atomicMg.param("index", types="Int", required=False),
        ],
        outputList=[atomicMg.param("value", types="Any")],
    )
    def list_index(
        redis_conn: Any,
        redis_key: str,
        index: int | None = None,
    ) -> Any:
        """获取列表指定索引的元素（LINDEX）；未传 index 时返回列表全部元素。"""
        client = _unwrap_client(redis_conn)
        k = _require_key(redis_key)
        if index is None or index == "":
            return _decode_value(client.lrange(k, 0, -1))
        return _decode_value(client.lindex(k, int(index)))

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
            atomicMg.param("redis_key", types="Str"),
        ],
        outputList=[atomicMg.param("fields", types="List")],
    )
    def hash_keys(redis_conn: Any, redis_key: str) -> list[Any]:
        """获取哈希表中的所有字段名（HKEYS）。"""
        client = _unwrap_client(redis_conn)
        k = _require_key(redis_key)
        return _decode_value(client.hkeys(k))

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
            atomicMg.param("redis_key", types="Str"),
        ],
        outputList=[atomicMg.param("hash_data", types="Dict")],
    )
    def hash_get_all(redis_conn: Any, redis_key: str) -> dict[str, Any]:
        """获取哈希表中的所有字段和值（HGETALL）。"""
        client = _unwrap_client(redis_conn)
        k = _require_key(redis_key)
        return _decode_value(client.hgetall(k))

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
            atomicMg.param("redis_key", types="Str"),
            atomicMg.param("field", types="Str"),
        ],
        outputList=[atomicMg.param("value", types="Any")],
    )
    def hash_get(redis_conn: Any, redis_key: str, field: str) -> Any:
        """获取哈希表指定字段的值（HGET）。"""
        client = _unwrap_client(redis_conn)
        k = _require_key(redis_key)
        f = str(field or "").strip()
        if not f:
            raise ValueError("field 不能为空")
        return _decode_value(client.hget(k, f))

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
            atomicMg.param("redis_key", types="Str"),
            atomicMg.param("field", types="Str", required=False),
            atomicMg.param("value", types="Any", required=False),
            atomicMg.param(
                "mapping",
                types="Dict",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
                required=False,
            ),
        ],
        outputList=[atomicMg.param("added_count", types="Int")],
    )
    def hash_set(
        redis_conn: Any,
        redis_key: str,
        field: str = "",
        value: Any = None,
        mapping: Any = None,
    ) -> int:
        """设置哈希表的单个字段值或批量字段字典（HSET），返回新增字段数。"""
        client = _unwrap_client(redis_conn)
        k = _require_key(redis_key)

        parsed_mapping = mapping
        if isinstance(parsed_mapping, str) and parsed_mapping.strip():
            try:
                parsed_mapping = json.loads(parsed_mapping)
            except Exception as exc:
                raise ValueError("mapping 必须是字典或合法 JSON 对象字符串") from exc

        if isinstance(parsed_mapping, dict) and parsed_mapping:
            return int(client.hset(k, mapping=parsed_mapping))

        f = str(field or "").strip()
        if not f:
            raise ValueError("请提供 field（和 value），或提供非空 mapping 字典")
        return int(client.hset(k, f, value))

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
            atomicMg.param("redis_key", types="Str"),
            atomicMg.param("seconds", types="Int"),
        ],
        outputList=[atomicMg.param("expire_result", types="Bool")],
    )
    def expire(redis_conn: Any, redis_key: str, seconds: int) -> bool:
        """为指定键设置过期时间（秒，EXPIRE）。"""
        client = _unwrap_client(redis_conn)
        k = _require_key(redis_key)
        sec = int(seconds)
        if sec <= 0:
            raise ValueError("seconds 必须为正整数")
        return bool(client.expire(k, sec))

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
            atomicMg.param("redis_key", types="Str"),
        ],
        outputList=[atomicMg.param("members", types="List")],
    )
    def set_members(redis_conn: Any, redis_key: str) -> list[Any]:
        """获取集合中的所有成员（SMEMBERS，返回列表便于流程遍历）。"""
        client = _unwrap_client(redis_conn)
        k = _require_key(redis_key)
        return _decode_value(client.smembers(k))

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
            atomicMg.param("redis_key", types="Str"),
            atomicMg.param("values", types="Any"),
        ],
        outputList=[atomicMg.param("added_count", types="Int")],
    )
    def set_add(redis_conn: Any, redis_key: str, values: Any) -> int:
        """向集合中添加一个或多个成员（SADD），返回成功新增的成员数。"""
        client = _unwrap_client(redis_conn)
        k = _require_key(redis_key)
        items = _normalize_values(values)
        return int(client.sadd(k, *items))

    @staticmethod
    @atomicMg.atomic(
        "Redis",
        inputList=[
            atomicMg.param("redis_conn", types="Any"),
            atomicMg.param("redis_key", types="Str"),
            atomicMg.param("values", types="Any"),
        ],
        outputList=[atomicMg.param("removed_count", types="Int")],
    )
    def set_remove(redis_conn: Any, redis_key: str, values: Any) -> int:
        """从集合中移除一个或多个成员（SREM），返回成功移除的成员数。"""
        client = _unwrap_client(redis_conn)
        k = _require_key(redis_key)
        items = _normalize_values(values)
        return int(client.srem(k, *items))
